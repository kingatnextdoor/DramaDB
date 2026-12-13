#!/usr/bin/env python3
"""展示站后端：只读 API，查询本站导入后的 data/catalog/active/dramas.db。

启动（项目根目录下）：

    .venv/Scripts/python.exe api.py                    # 默认 http://127.0.0.1:8000
    .venv/Scripts/python.exe api.py --port 8080        # 换端口
    .venv/Scripts/python.exe api.py --db other.db      # 指定数据库文件

模块划分（本文件只做装配 + 剧库/标签/收藏端点）：

    app_config.py            路径与 giscus 配置
    db.py                    只读连接、行转换、排序筛选常量、两个 mtime 缓存
    playback.py              本地视频 / 合成 m3u8 / HLS 反代 / 点播缓存
    local_media_routes.py    本地视频库扫描与播放
    ed2k_routes.py           ED2K 链接库增删改查与匹配
    comments.py              评论区归属（同剧跨站共享一条讨论）

端点（交互式文档在 /docs，由 FastAPI 自动生成）：

    GET /api/dramas                剧列表：分页 + 站点筛选 + 关键词搜索 + 标签筛选
        （自动叠加屏蔽标签过滤，见 /api/hidden-tags；标签为人工编辑后的生效值）
    GET /api/dramas/{uid}          剧详情，连带全部分集与猜你喜欢
    GET /api/stats                 数据库概况
    GET /api/tags                  全量标签 + 各自剧数
    POST/DELETE /api/dramas/{uid}/tags    整份覆盖 / 恢复原始标签
    GET/POST/DELETE /api/hidden-tags      屏蔽清单
    POST/DELETE /api/dramas/{uid}/favorite  收藏
    GET /api/config                前端配置（giscus）
    /covers/{path}                 封面静态文件（映射 active/covers/）
    /favicon.ico                   站点图标（frontend/favicon/favicon.ico）

其余端点见 playback / ed2k_routes / local_media_routes 三个模块。

设计约定：
- dramas.db 只读，来自 import_site_data.py 导入的版本化快照；本服务不读写任何
  外部项目目录，挂掉也不影响数据链。
- 人工数据（收藏 / 屏蔽标签 / 标签编辑 / ED2K）在 data/user/，写操作只进这些文件，
  绝不碰 dramas.db。
- uid 形如 "xduanju:4b08namz"，全局唯一，是人工数据的关联键。
- site_extras 原样 JSON 透传，前端按需取用，后端不做字段裁剪。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import app_config
import comments
import ed2k_routes
import favorites as favstore
import giscus
import hidden_tags as tagblock
import inbox
import local_media_routes
import playback
import search_index
import tag_edits as tagedits
import xdj_config
from db import (FAV_SORT, ONLY_KEYS, SORTS, clean_wanted_tags, db, ed2k_uid_set,
                invalidate_tags_cache, kick_ed2k_rebuild, like_escape,
                row_to_drama, tag_counts)
from local_media_routes import get_local_repo


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """启动预热：ED2K 筛选缓存、评论归属映射、本地视频库重扫。

    全部后台进行，不让首个请求付重建代价。
    """
    import threading

    # 配置里写死了 dramas_db 时，页面读的不是 catalog/active/：导入、热同步、
    # 增量批次都不会改变页面数据。这是最容易让人误判“同步没生效”的坑，启动时点名。
    override = xdj_config.db_path_override()
    if override is not None:
        print(
            f"[警告] 剧库路径被 data/config.toml（或 XDJ_DRAMAS_DB）覆盖：{override}\n"
            "        导入 / 热同步 / 增量批次只改 catalog/active/，页面读的是上面这个文件。\n"
            "        想回到快照，删掉配置里的 dramas_db 那一行后重启。",
            file=sys.stderr, flush=True,
        )

    # 投递箱要最先处理：下面几个预热线程一上来就开事务读库，库不在会 503，
    # 日志里先刷一串"数据库不存在"，用户以为装坏了。
    if xdj_config.db_path().is_file():
        # 已有库：后台扫，别让首个请求等解压
        inbox.scan_async()
    else:
        # 首次启动：库还没有，先把投递箱里的全量包装上再开门。
        # 同步做——包有 50 MB，解压换库几秒，比首页 503 好。
        inbox.scan()
    # 间隔由 XDJ_INBOX_INTERVAL 控制，设 0 就只扫启动那一次。
    inbox.start_watcher()

    kick_ed2k_rebuild()
    threading.Thread(target=comments.comment_key_for, args=("",), daemon=True,
                     name="comment-key-prewarm").start()
    # 全文检索索引是派生物，39k 行要 1.5 秒左右；放后台建，建好之前搜索走 LIKE。
    #
    # 延迟 3 秒再开始：建索引那 1.5 秒是纯 Python 切片 + FTS5 插入，一直占着
    # GIL，正好和用户打开首页的几个请求撞在一起（实测首次 /api/dramas 从
    # 150 ms 涨到 1.2 秒）。晚几秒建，首屏就完全不受影响；用户真在 3 秒内
    # 就搜索，subquery() 里的 kick_background 会立刻补上。
    threading.Timer(
        3.0, search_index.kick_background, args=(app_config.DB_PATH,)
    ).start()
    root = get_local_repo().media_dir
    if root and Path(root).is_dir():
        local_media_routes.start_scan(root)
    yield


app = FastAPI(
    title="短剧数据 API",
    description="只读查询本站导入的统一 SQLite 数据库",
    version="0.2.0",
    lifespan=lifespan,
)

# 接口返回的 JSON 体积不小（/api/tags 未压缩约 250 KB），gzip 后约 35 KB。
app.add_middleware(GZipMiddleware, minimum_size=1024)

# 本地前后端分离开发时前端常跑在另一个端口，所以放开回环地址的跨源；
# 但**不要**用 "*"：本站只听 127.0.0.1，通配源意味着任意网页都能对你本机的
# 收藏 / 屏蔽 / ED2K 写接口发起带预检的请求（本地 CSRF）。
# POST/PATCH/DELETE 仅用于人工数据（ED2K 链接库、收藏文件），dramas.db 仍然只读。
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$",
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# 剧列表
# ---------------------------------------------------------------------------

def _apply_only_filters(only: str, where: list, params: list) -> dict | None:
    """only=fav,ed2k,... 逐项 AND 进 WHERE（交集）。返回 None 表示可以继续，
    返回 dict 表示直接短路返回空结果（比如收藏集合为空，拼不出 IN）。"""
    for key in (o.strip() for o in only.split(",") if o.strip()):
        if key == "fav":
            favs = favstore.read_favorites()
            if not favs:
                return {"total": 0, "pages": 0, "items": []}
            placeholders = ",".join("?" * len(favs))
            where.append(f"uid IN ({placeholders})")
            params.extend(favs)
        elif key == "ed2k":
            uids = ed2k_uid_set()
            if not uids:
                return {"total": 0, "pages": 0, "items": []}
            placeholders = ",".join("?" * len(uids))
            where.append(f"uid IN ({placeholders})")
            params.extend(uids)
        elif key == "local":
            from ed2k import normalize_title
            # 本地文件只绑一个 uid，但跨站同剧副本也要能筛出来（与详情接口同口径）
            bound = get_local_repo().local_uids()
            if not bound:
                return {"total": 0, "pages": 0, "items": []}
            with db() as con:
                rows = con.execute("SELECT uid, title FROM dramas").fetchall()
            titles = {r["uid"]: normalize_title(r["title"] or "") for r in rows}
            keys = {titles[u] for u in bound if titles.get(u)}
            uids = bound | {r["uid"] for r in rows
                            if titles.get(r["uid"]) and titles[r["uid"]] in keys}
            placeholders = ",".join("?" * len(uids))
            where.append(f"uid IN ({placeholders})")
            params.extend(uids)
        elif key == "cover":
            where.append("(IFNULL(cover_local,'')<>'' OR IFNULL(cover_url,'')<>'')")
        elif key == "detail":
            where.append("has_detail = 1")
        elif key == "new":
            # publish_time 是 ISO 文本，取日期前 10 位与 SQLite date() 比较（±时区误差可忽略）
            where.append("substr(publish_time,1,10) >= date('now','-30 day')")
        # 未知取值忽略：老链接/手改 URL 不会 500（hgdb 同款容错）
    return None


def _append_q_condition(q: str, where: list[str], params: list,
                        edits: dict, edited_uids: list[str],
                        edited_ph: str, idx_mode: str | None) -> None:
    """拼关键词条件：标题 / 简介走 FTS5，标签走 LIKE。

    标签为什么不进 FTS：人工改过的标签（`tag_edits.json`）在库里还是旧值，混进
    索引会让「搜已经删掉的标签还能搜到」。但标签也**不能**在 `dramas` 上直接
    LIKE——那会强制全表扫描（47 ms），把 FTS 省下的简介扫描全吃掉。所以标签的
    LIKE 跑在索引里的 `tagtext` 小表上（见 `search_index.tags_cond`）。

    `idx_mode` 是 `search_index.attach()` 的返回值：`"fts"` 才走 `MATCH`，
    `"tags"` 或 None 都回落 LIKE（结果完全一致）。
    """
    like = f"%{q}%"
    conds: list[str] = []

    expr = (search_index.match_expr(q)
            if idx_mode == search_index.MODE_FTS else None)
    if expr:
        conds.append("uid IN (SELECT uid FROM fts.docs WHERE docs MATCH ?)")
        params.append(expr)
    else:
        # 单字查询（"剧"）切不出二字片段，只能 LIKE；`fts = false` 也是这条路
        conds.append("title LIKE ?")
        params.append(like)
        conds.append("IFNULL(description,'') LIKE ?")
        params.append(like)

    # 标签要不要走小表，取决于上面有没有省掉全表扫描：切不出片段时标题/简介
    # 的 LIKE 已经把 39,163 行整行读了一遍，这时再去小表查一遍反而更慢
    # （实测 155 ms vs 132 ms —— 多建一次临时索引，换不来任何扫描量的减少）。
    tags_small = bool(expr)

    if edits:
        # 编辑过的剧：标签要按生效值搜（原始 tags 已不代表展示内容）
        hit = [u for u, tags in edits.items()
               if any(q.lower() in t.lower() for t in tags)]
        conds.append(f"(uid NOT IN ({edited_ph}) AND "
                     f"{search_index.tags_cond(tags_small)})")
        params.extend([*edited_uids, like])
        if hit:
            conds.append(f"uid IN ({','.join('?' * len(hit))})")
            params.extend(hit)
    else:
        conds.append(search_index.tags_cond(tags_small))
        params.append(like)

    where.append("(" + " OR ".join(conds) + ")")


@app.get("/api/dramas")
def list_dramas(
    page: int = Query(1, ge=1),
    page_size: int = Query(30, ge=1, le=100),
    site: str | None = Query(None, description="按站点筛选：xduanju / huangguoai"),
    q: str | None = Query(None, max_length=100, description="关键词，搜标题/简介/标签"),
    tag: Annotated[list[str] | None, Query(
        description="按标签筛选，可重复：?tag=都市&tag=甜宠，多标签取交集（上限 20）"
    )] = None,
    has_detail: bool | None = Query(None, description="是否已抓到详情"),
    fav: bool | None = Query(None, description="只看收藏（等价 only=fav，向后兼容）"),
    only: str | None = Query(None, description=f"快捷筛选，逗号分隔多选交集：{','.join(ONLY_KEYS)}"),
    sort: str = Query("views", description="排序：views / publish / episode / title / fav（最近收藏优先）"),
    order: str = Query("desc", description="排序方向：desc / asc"),
):
    """剧列表。返回 {total, page, page_size, items}。"""
    if sort not in SORTS and sort != FAV_SORT:
        raise HTTPException(400, f"sort 只支持 {[*SORTS, FAV_SORT]}")
    if order not in ("asc", "desc"):
        raise HTTPException(400, "order 只支持 asc / desc")

    where, params = ["1=1"], []
    # 人工标签覆盖表：本次请求内只读一次（空表时下面所有分支都走原来的快路径）
    edits = tagedits.read_tag_edits()
    edited_uids = list(edits)
    edited_ph = ",".join("?" * len(edited_uids))

    if site:
        where.append("site = ?")
        params.append(site)


    if has_detail is not None:
        where.append("has_detail = ?")
        params.append(int(has_detail))

    if fav:  # 旧参数，等价 only=fav
        only = f"{only or ''},fav"

    if only:
        short = _apply_only_filters(only, where, params)
        if short is not None:
            return {"total": 0, "page": page, "page_size": page_size,
                    "pages": 0, "items": []}

    with db() as con:
        # 标签相关条件都在这里拼：tags 住在一张平均 6 KB/行的大表里，任何
        # `tags LIKE` 都会强制整表扫描（实测 40 ms，连不带 q 的请求都在付），
        # 索引里有 3.7 MB 的 tagtext 副本，改在小表上扫只要 10 ms。
        # 挂库只做一次，之后所有条件都按 idx_mode 拼——不存在「判断时有、
        # 用时没有」的空窗，也不需要为了回落重拼一遍 WHERE。
        # 返回 "fts"（docs + tagtext）/ "tags"（只有 tagtext）/ None（没索引）。
        idx_mode = search_index.attach(con, app_config.DB_PATH)

        # 标签筛选（?tag= 可重复，多标签 AND 交集）：与屏蔽过滤、关键词搜索同一口径，
        # 按"生效标签"判定。未编辑过的剧直接 LIKE 原始 tags——引号定界即精确匹配
        # （"逆袭" 不会误伤 "古代逆袭"）；编辑过的剧原始列已不代表展示内容，从 LIKE
        # 分支里摘出来按覆盖后标签单独放行（改名去掉的标签筛不到，新加的标签能筛到）。
        for wanted in clean_wanted_tags(tag):
            pattern = f'%"{like_escape(wanted)}"%'
            tags_like = search_index.tags_cond(idx_mode)
            if edits:
                hit = [u for u in edited_uids if wanted in edits[u]]
                cond = f"((uid NOT IN ({edited_ph}) AND {tags_like})"
                cond_params = [*edited_uids, pattern]   # 顺序：uid NOT IN → 再 LIKE
                if hit:
                    cond += f" OR uid IN ({','.join('?' * len(hit))})"
                    cond_params.extend(hit)
                where.append(cond + ")")
                params.extend(cond_params)
            else:
                where.append(tags_like)
                params.append(pattern)

        # 屏蔽标签（人工清单 data/user/hidden_tags.json）：带这些标签的剧不进列表。
        # tags 是 JSON 数组文本，用引号定界做精确匹配（"逆袭" 不会误伤 "古代逆袭"，
        # 与 q= 搜标签的 LIKE 同一思路）；LIKE 通配符做转义，手工改清单里出现的
        # %/_/\ 不会被当成通配符。屏蔽清单为空时零开销，不追加任何条件。
        #
        # 与标签编辑并存：编辑过的剧原始 tags 已不代表展示内容，屏蔽按"生效标签"
        # 判定——先把编辑过的剧从 LIKE 分支摘出去，再单独放行生效标签里不含
        # 屏蔽词的（改名去掉屏蔽词后，剧应当重新出现）。
        hidden = list(tagblock.read_hidden_tags())
        if hidden and edits:
            for blocked_tag in hidden:
                escaped = like_escape(blocked_tag)
                allowed = [u for u in edited_uids if blocked_tag not in edits[u]]
                cond = (f"((uid NOT IN ({edited_ph}) "
                        f"AND {search_index.tags_cond(idx_mode, negate=True)})")
                cond_params = [*edited_uids, f'%"{escaped}"%']
                if allowed:
                    cond += f" OR uid IN ({','.join('?' * len(allowed))})"
                    cond_params.extend(allowed)
                where.append(cond + ")")
                params.extend(cond_params)
        else:
            for blocked_tag in hidden:
                where.append(search_index.tags_cond(idx_mode, negate=True))
                params.append(f'%"{like_escape(blocked_tag)}"%')

        # 关键词条件：标题/简介优先走 FTS5（二字切片，见 search_index.py），
        # 索引没建好或挂不上就回落到 LIKE——结果一致，只是慢一个量级。
        if q:
            _append_q_condition(q, where, params, edits, edited_uids, edited_ph,
                                idx_mode)

        where_sql = " AND ".join(where)

        if sort == FAV_SORT:
            # 按收藏时间排序：收藏时间在人工文件里，整表取出后在 Python 侧排
            rows = con.execute(
                f"SELECT * FROM dramas WHERE {where_sql}", params
            ).fetchall()
        else:
            total = con.execute(
                f"SELECT COUNT(*) FROM dramas WHERE {where_sql}", params
            ).fetchone()[0]
            rows = con.execute(
                f"SELECT * FROM dramas WHERE {where_sql} "
                f"ORDER BY {SORTS[sort]} {order.upper()} LIMIT ? OFFSET ?",
                [*params, page_size, (page - 1) * page_size],
            ).fetchall()

    items = [row_to_drama(r, with_extras=False, edits=edits) for r in rows]
    favstore.mark_favorites(items)   # 打 favorite / faved_at 标

    if sort == FAV_SORT:
        items.sort(key=lambda d: d["faved_at"], reverse=(order != "asc"))
        total = len(items)
        items = items[(page - 1) * page_size: page * page_size]

    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size,
        "items": items,
    }


# ---------------------------------------------------------------------------
# 剧详情
# ---------------------------------------------------------------------------

@app.get("/api/dramas/{uid}")
def get_drama(uid: str):
    """单部剧详情：全部字段 + extras + 分集 + 相关推荐。uid 如 xduanju:4b08namz。"""
    with db() as con:
        row = con.execute("SELECT * FROM dramas WHERE uid = ?", (uid,)).fetchone()
        if row is None:
            raise HTTPException(404, f"未找到剧: {uid}")
        episodes = con.execute(
            "SELECT seq, label, title, src, duration_text, duration_seconds, video_id "
            "FROM episodes WHERE uid = ? ORDER BY seq",
            (uid,),
        ).fetchall()
        # 源站详情页“相关推荐/猜你喜欢”区：按页面顺序返回，LEFT JOIN dramas
        # 拿目标剧的卡片信息；目标剧还没入库时用推荐边上的标题兜底
        related = con.execute(
            "SELECT r.seq, r.dst_uid, r.title AS edge_title, r.url AS edge_url, "
            "       d.uid IS NOT NULL AS in_library, d.title, d.site, "
            "       d.cover_local, d.cover_url, d.views_count, "
            "       d.episode_count, d.episode_count_text, d.score_text "
            "FROM related r LEFT JOIN dramas d ON d.uid = r.dst_uid "
            "WHERE r.src_uid = ? ORDER BY r.seq",
            (uid,),
        ).fetchall()

    drama = row_to_drama(row)
    favstore.mark_favorites([drama])
    if drama["tags_edited"]:
        # 编辑过时带上原始标签，前端「恢复原始标签」可以直接预览/回滚
        try:
            drama["tags_original"] = json.loads(row["tags"]) if row["tags"] else []
        except ValueError:
            drama["tags_original"] = []
    drama["episodes"] = [dict(e) for e in episodes]
    drama["comment_key"] = comments.comment_key_for(uid)  # 同剧跨站副本共享一条讨论
    # 本地视频标记：download_wugua.py 下载的 MP4 才可在线播放
    playback.mark_local_videos(uid, drama["episodes"])
    drama["related"] = [
        {
            "uid": r["dst_uid"] if r["in_library"] else None,
            "site": r["site"],  # 目标剧未入库时为 None，前端用来源链接兜底
            "title": r["title"] or r["edge_title"],
            "url": r["edge_url"],
            "cover_local": r["cover_local"],
            "cover_url": r["cover_url"],
            "views_count": r["views_count"],
            "episode_count": r["episode_count"],
            "episode_count_text": r["episode_count_text"],
            "score_text": r["score_text"],
            "in_library": bool(r["in_library"]),
        }
        for r in related
    ]
    return drama


# ---------------------------------------------------------------------------
# 收藏（人工数据 favorites.json）
# ---------------------------------------------------------------------------

def _favorite_toggle(uid: str, on: bool) -> dict:
    """收藏/取消收藏的公共实现。统一返回：按钮状态 + 收藏总数。

    带上 total 是为了让顶栏「收藏 N」不用再拉一次 /api/stats。
    """
    with db() as con:
        if con.execute("SELECT 1 FROM dramas WHERE uid = ?", (uid,)).fetchone() is None:
            raise HTTPException(404, f"未找到剧: {uid}")
    fav, at = favstore.save_favorite(uid, on)
    return {"ok": True, "favorite": fav, "faved_at": at,
            "total": favstore.favorite_count()}


@app.post("/api/dramas/{uid}/favorite")
def favorite_add(uid: str):
    """收藏一部剧。幂等：已收藏时保留原来的收藏时间。"""
    return _favorite_toggle(uid, True)


@app.delete("/api/dramas/{uid}/favorite")
def favorite_remove(uid: str):
    """取消收藏。本来就没收藏也算成功（前端连点两下不会报错）。"""
    return _favorite_toggle(uid, False)


# ---------------------------------------------------------------------------
# 标签：全量统计 + 屏蔽清单 + 单剧覆盖
# ---------------------------------------------------------------------------

class HiddenTagBody(BaseModel):
    tag: str


@app.get("/api/tags")
def all_tags(
    q: str | None = Query(None, max_length=50, description="按标签名包含过滤"),
    site: Annotated[str | None, Query(
        max_length=50, description="只统计该站的标签（首页选中站点时用）"
    )] = None,
):
    """全量标签 + 各自剧数（按生效标签聚合），供标签墙 / 屏蔽选择器 / 编辑联想。

    site 非空时计数只算该站的行，标签墙据此收窄；屏蔽选择器与编辑联想
    不传 site，仍然拿全量。
    blocked 每次请求现读屏蔽清单（文件很小），屏蔽状态立即反映；
    计数部分带 mtime 缓存，31k 行全表扫描不必每次进页面都付一遍。
    返回 {total, items: [{tag, count, blocked}]}，按剧数降序、同数按名升序。
    """
    blocked = tagblock.read_hidden_tags()
    items = [{"tag": t, "count": n, "blocked": t in blocked}
             for t, n in tag_counts(site)]
    if q:
        ql = q.lower()
        items = [it for it in items if ql in it["tag"].lower()]
    return {"total": len(items), "items": items}


@app.get("/api/hidden-tags")
def hidden_tags_list():
    """当前屏蔽清单（标签 -> 加入时间），按加入时间倒序。"""
    tags = tagblock.read_hidden_tags()
    items = [{"tag": t, "added_at": at}
             for t, at in sorted(tags.items(), key=lambda kv: kv[1], reverse=True)]
    return {"total": len(items), "items": items}


@app.post("/api/hidden-tags")
def hidden_tag_add(body: HiddenTagBody):
    """把标签加入屏蔽清单（幂等）。列表请求立即生效。"""
    tag = body.tag.strip()
    if not tag:
        raise HTTPException(400, "标签不能为空")
    if len(tag) > 50:
        raise HTTPException(400, "标签过长（上限 50 字符）")
    _, at = tagblock.add_hidden_tag(tag)
    return {"ok": True, "tag": tag, "added_at": at,
            "count": tagblock.hidden_tag_count()}


@app.delete("/api/hidden-tags/{tag}")
def hidden_tag_remove(tag: str):
    """把标签移出屏蔽清单。本来就没屏蔽也算成功（前端连点两下不会报错）。"""
    tagblock.remove_hidden_tag(tag)
    return {"ok": True, "count": tagblock.hidden_tag_count()}


class TagEditBody(BaseModel):
    tags: list[str] = []


def _drama_row_or_404(uid: str) -> sqlite3.Row:
    with db() as con:
        row = con.execute("SELECT uid, tags FROM dramas WHERE uid = ?",
                          (uid,)).fetchone()
    if row is None:
        raise HTTPException(404, f"未找到剧: {uid}")
    return row


@app.post("/api/dramas/{uid}/tags")
def drama_tags_save(uid: str, body: TagEditBody):
    """整份覆盖这部剧的标签（人工覆盖层，dramas.db 不动）。

    hgdb 同款"保存整份列表"语义：前端把最终列表提交上来，后端只负责清洗
    （去空白 / 去重 / 单标签 ≤30 字 / 最多 100 个，超限 400 不静默截断）。
    改名只影响这部剧，不联动其他剧的同名标签。
    """
    _drama_row_or_404(uid)
    try:
        tags = tagedits.save_tags(uid, body.tags)
    except ValueError as e:
        raise HTTPException(400, str(e))
    invalidate_tags_cache()      # 标签池/计数变了，标签墙下次进页面即刷新
    return {"ok": True, "uid": uid, "tags": tags, "edited": True}


@app.delete("/api/dramas/{uid}/tags")
def drama_tags_reset(uid: str):
    """恢复原始标签：删掉这部剧的覆盖记录。没编辑过也算成功（幂等）。"""
    row = _drama_row_or_404(uid)
    tagedits.reset_tags(uid)
    invalidate_tags_cache()
    try:
        original = json.loads(row["tags"]) if row["tags"] else []
    except ValueError:
        original = []
    return {"ok": True, "uid": uid, "tags": original, "edited": False}


# ---------------------------------------------------------------------------
# 统计与前端配置
# ---------------------------------------------------------------------------

@app.get("/api/health")
def health():
    """存活探针：回答"这个端口上跑的是不是本站"。

    启动脚本（绿色包的 `启动.bat`）靠它判断是否已有实例在跑。**不能拿数据内容
    当特征**——早期用「首页数据里有没有 `covers/sample/`」判断，导入真实剧库后
    这个示例路径就消失了，于是重复双击会再起一个实例。

    也**不碰数据库**：库正在被 `apply_delta.py` 替换、或者根本不存在时，探针
    仍应回答"我是 DramaDB"。返回体保持纯 ASCII 且很小，方便 cmd 里 findstr。
    """
    return {"app": "dramadb", "version": app.version}


@app.get("/api/data-status")
def data_status():
    """数据版本与投递箱状态：回答"我的数据到底更新到哪一批了"。

    只读 manifest 和目录，不查剧库——数据正在被替换时也要能回答。
    用户排错时最常见的问题是"包放进去了但页面没变"，这里能直接看出是
    「还在排队」「应用失败」还是「批次不连续等着补齐」。
    """
    return inbox.status()


@app.get("/api/stats")
def stats():
    """数据库概况：各站剧数、总集数、最近一次合并时间。"""
    with db() as con:
        by_site = {
            r["site"]: r["n"]
            for r in con.execute(
                "SELECT site, COUNT(*) AS n FROM dramas GROUP BY site"
            ).fetchall()
        }
        episodes = con.execute("SELECT COUNT(*) FROM episodes").fetchone()[0]
        last_merge = con.execute(
            "SELECT run_at FROM merge_log ORDER BY run_at DESC LIMIT 1"
        ).fetchone()
    return {
        "dramas_by_site": by_site,
        "dramas_total": sum(by_site.values()),
        "episodes_total": episodes,
        "last_merge": last_merge["run_at"] if last_merge else None,
        "favorite": favstore.favorite_count(),
    }


@app.get("/api/config")
def site_config():
    """前端只读配置：giscus 默认打开（内置默认值），显式关闭时给 null。"""
    return {"giscus": giscus.settings()}


# ---------------------------------------------------------------------------
# 子路由装配（顺序与拆分前保持一致）
# ---------------------------------------------------------------------------

app.include_router(playback.router)
app.include_router(local_media_routes.router)
app.include_router(ed2k_routes.router)

# 封面静态目录：/covers/{site子目录}/{文件}。放最后，避免吃掉 /api 路由
app.mount("/covers", StaticFiles(directory=xdj_config.covers_dir()), name="covers")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    """兜底：不看 <link rel="icon"> 的客户端会直接探根路径的 /favicon.ico。

    正常浏览器走 index.html 里声明的 /favicon/... 那几条，这里只是让老客户端
    和抓取工具不再吃 404。必须定义在下面的 "/" 静态挂载之前。
    """
    return FileResponse(app_config.ROOT / "frontend" / "favicon" / "favicon.ico",
                        media_type="image/x-icon")


# 前端单页（frontend/index.html）：访问 http://host:port/ 直接打开展示站
app.mount("/", StaticFiles(directory=app_config.ROOT / "frontend", html=True),
          name="frontend")


def main() -> None:
    parser = argparse.ArgumentParser(description="短剧数据只读 API")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--db", default=str(app_config.DB_PATH), help="dramas.db 路径")
    parser.add_argument("--ed2k-db", default=str(app_config.ED2K_DB), help="ed2k.sqlite3 路径")
    parser.add_argument("--media-dir", default="", help="本地 ED2K 视频目录（也可在前端 ED2K 弹层里填）")
    args = parser.parse_args()

    app_config.set_paths(args.db, args.ed2k_db)
    # 参数生效：重建两个库连接（同库不同表，都要重建）
    ed2k_routes.reset_repo()
    local_media_routes.reset_repo()
    if args.media_dir:
        get_local_repo().set_config("media_dir", args.media_dir)

    import uvicorn
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
