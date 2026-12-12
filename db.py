"""数据库访问、行转换与查询辅助。

只读约定：`dramas.db` 以 `mode=ro` 打开，误写 SQL 直接报错。
两个带 mtime 失效的缓存（ED2K uid 集合、标签计数）也在这里，因为它们的
失效条件都是"库文件变了"。
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException

import app_config
import hotswap
import tag_edits as tagedits


@contextmanager
def db():
    """每请求一个只读连接。

    进门先跟换库方登记（`hotswap.reading`）：SQLite 在 Windows 上不给库文件
    `FILE_SHARE_DELETE`，有人在读时 `os.replace` 必然失败，详见 hotswap.py。
    """
    path = app_config.DB_PATH
    if not path.exists():
        raise HTTPException(
            status_code=503,
            detail=f"数据库不存在: {path}。先运行 import_site_data.py 导入数据。",
        )
    with hotswap.reading():
        con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        try:
            yield con
        finally:
            con.close()


def file_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return -1.0


def row_to_drama(row: sqlite3.Row, *, with_extras: bool = True,
                 edits: dict[str, list[str]] | None = None) -> dict:
    """行 -> 剧 dict。人工编辑过的剧用生效标签替换原始标签。

    edits 由调用方传入（列表场景一次读文件，避免每行都读一遍磁盘）。
    """
    d = dict(row)
    # channels 是爬虫早期给「黄果频道结构」留的字段，实测全库 38,957 行都是 '[]'，
    # 前端从来没读过，配套的 drama_channels 表也是空的。留着只会让每个剧对象
    # 白白多一个恒为空数组的键，还要每行多跑一次 json.loads。
    # 输入库里这一列还在，本站只是不读——见 docs/developer/DATA_CONTRACT.md。
    d.pop("channels", None)
    # rev 是增量合并用的行级版本（schema v2），只对同步链路有意义，
    # 前端拿到只会多一个没人读的键，还让每个剧对象大几个字节。
    d.pop("rev", None)
    if d.get("tags"):
        try:
            d["tags"] = json.loads(d["tags"])
        except ValueError:
            d["tags"] = []           # 脏数据不让整条记录挂掉
    d["has_detail"] = bool(d["has_detail"])
    if with_extras:
        d["extras"] = json.loads(d.pop("site_extras")) if d.get("site_extras") else {}
    else:
        d.pop("site_extras", None)

    edits = tagedits.read_tag_edits() if edits is None else edits
    uid = d.get("uid")
    if uid in edits:
        d["tags"] = list(edits[uid])
        d["tags_edited"] = True
    else:
        d["tags_edited"] = False
    return d


# ---------------------------------------------------------------------------
# 列表查询的排序与筛选常量
# ---------------------------------------------------------------------------

SORTS = {
    # 排序列表达式（方向由 order=asc|desc 参数拼接，hgdb 同款模型）
    "views": "views_count",
    "publish": "publish_time",
    "title": "title COLLATE NOCASE",
    "episode": "episode_count",
}
# 「最近收藏优先」：收藏时间不在 dramas.db 里（人工 favorites.json），
# SQL 排不了，单独走 Python 侧排序分页
FAV_SORT = "fav"
# only=... 快捷筛选（参考 hgdb ONLY_FILTERS）：逗号分隔多选，交集；未知值静默忽略
ONLY_KEYS = ("fav", "ed2k", "local", "cover", "detail", "new")

# ?tag= 可重复参数的上限：再多就没有筛选意义，也避免超长 URL 拖慢查询
TAG_FILTER_MAX = 20
TAG_FILTER_MAX_LEN = 50


def like_escape(text: str) -> str:
    """转义 LIKE 通配符（%/_/\\），配合 ESCAPE '\\' 使用。

    标签是人工可编辑的，手改数据里出现 % 时不能当通配符（否则屏蔽/筛选会误伤）。
    """
    return (text.replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_"))


def clean_wanted_tags(tags) -> list[str]:
    """规范化标签筛选参数：去空白 / 丢弃空与过长项 / 去重（保序）/ 最多 20 个。

    手改 URL、老链接里出现重复或垃圾值时静默忽略，不报 400（与 only= 同款容错）。
    """
    out: list[str] = []
    for raw in tags or []:
        tag = raw.strip() if isinstance(raw, str) else ""
        if not tag or len(tag) > TAG_FILTER_MAX_LEN or tag in out:
            continue
        out.append(tag)
        if len(out) >= TAG_FILTER_MAX:
            break
    return out


# ---------------------------------------------------------------------------
# 「有 ED2K」筛选的 uid 集合缓存
# ---------------------------------------------------------------------------
#
# 集合 = 绑定到剧的链接（含自动匹配）+ 剧名归一化后与链接标题互为包含的剧
# （详情页降级搜索的轻量近似）。
#
# 失效策略（三层，保证请求路径上几乎从不出现 ~1s 的重建）：
#   1. ed2k.sqlite3 的 mtime 没变 → 直接用缓存（stat 微秒级，替代 TTL：
#      CLI 跑 match_ed2k.py 改库也能立刻感知，库没变就永不重建）；
#   2. mtime 变了但已有旧集合 → stale-while-revalidate：先把旧集合返回给
#      请求，后台线程重建（筛选场景可接受几秒新鲜度差）；
#   3. 服务启动时后台预热，首个请求也不慢。
# ED2K 写端点仍主动 invalidate（mtime 粒度粗时的兜底）。
_ed2k_uid_cache: dict = {"uids": None, "mtime": -1.0, "building": False,
                         "lock": threading.Lock()}


def _ed2k_db_mtime() -> float:
    return file_mtime(app_config.ED2K_DB)


def _build_ed2k_uids() -> set[str]:
    """完整构建 uid 集合（读两个库 + 标题匹配，~1s）。只应在缓存线程里跑。"""
    uids: set[str] = set()
    ed2k_db = app_config.ED2K_DB
    if not ed2k_db.exists():
        return uids

    con = sqlite3.connect(f"file:{ed2k_db.as_posix()}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT DISTINCT matched_uid FROM ed2k_link "
            "WHERE matched_uid IS NOT NULL AND matched_uid != ''"
        ).fetchall()
        uids |= {r[0] for r in rows}
        link_titles = [r[0] for r in
                       con.execute("SELECT DISTINCT title FROM ed2k_link "
                                   "WHERE title != ''").fetchall()]
    finally:
        con.close()

    # 未绑定的链接按标题反查：剧名归一化后与链接标题互为包含即算命中
    # （与详情页 title_keywords 降级搜索同一思路的轻量版）。
    # 包含匹配要求两侧 ≥3 字：两字键（借种/合租/阳光…）双向包含会大量误报。
    # k in nt 方向用 alternation 正则一次扫完（723 键 × 1.6 万剧的纯 Python
    # 循环要 ~900ms，正则降一个数量级）；nt in k 方向保留循环。
    from ed2k import normalize_title
    keys = {normalize_title(t) for t in link_titles} - {""}
    keys3 = [k for k in keys if len(k) >= 3]
    rx = re.compile("|".join(sorted(re.escape(k) for k in keys3))) if keys3 else None
    if keys:
        with db() as con:
            for uid, title in con.execute("SELECT uid, title FROM dramas"):
                nt = normalize_title(title or "")
                if len(nt) < 3:
                    continue
                if nt in keys:
                    uids.add(uid)              # 剧名精确命中
                elif (rx and rx.search(nt)) or \
                        any(len(k) >= 3 and nt in k for k in keys):
                    uids.add(uid)              # 双向包含（两侧 ≥3 字）
    return uids


def ed2k_uid_set() -> set[str]:
    """能搜到 ED2K 资源的剧的 uid 集合（筛选「有 ED2K」用）。永不阻塞太久：
    有旧值时立刻返回旧值，重建在后台进行。"""
    cache = _ed2k_uid_cache
    mtime = _ed2k_db_mtime()
    if cache["uids"] is not None and cache["mtime"] == mtime:
        return cache["uids"]

    if cache["uids"] is None:
        # 首次构建：同步（启动预热线程让这里几乎不会被请求碰到）
        with cache["lock"]:
            if cache["uids"] is None:
                cache["uids"] = _build_ed2k_uids()
                cache["mtime"] = _ed2k_db_mtime()
        return cache["uids"]

    # 有旧值但库变了（或被 invalidate）：先给旧值，后台重建
    kick_ed2k_rebuild()
    return cache["uids"]


def kick_ed2k_rebuild() -> None:
    """后台重建缓存（幂等：进行中不重复起线程）。"""
    if _ed2k_uid_cache["building"]:
        return
    with _ed2k_uid_cache["lock"]:
        if _ed2k_uid_cache["building"]:
            return
        _ed2k_uid_cache["building"] = True

    def worker():
        try:
            uids = _build_ed2k_uids()
            with _ed2k_uid_cache["lock"]:
                _ed2k_uid_cache["uids"] = uids
                _ed2k_uid_cache["mtime"] = _ed2k_db_mtime()
        finally:
            _ed2k_uid_cache["building"] = False

    threading.Thread(target=worker, daemon=True, name="ed2k-uid-cache").start()


def invalidate_ed2k_uid_cache() -> None:
    """ED2K 写端点调用：让下一次请求感知到缓存过期（旧值仍可用）。"""
    _ed2k_uid_cache["mtime"] = -2.0


# ---------------------------------------------------------------------------
# /api/tags 的计数缓存
# ---------------------------------------------------------------------------
#
# 标签墙 / 屏蔽选择器 / 编辑联想三个消费方共用一份统计。31k 行全表扫描约
# 100ms，按 (库路径 + mtime, 覆盖表路径 + mtime) 失效：导入新快照、人工改标签
# 都会让 mtime 变；写端点还会主动 invalidate 兜底。
_tags_cache: dict = {"key": None, "items": None, "by_site": {}, "lock": threading.Lock()}


def _tags_cache_key() -> tuple:
    edits_path = tagedits.DEFAULT_PATH
    db_path = app_config.DB_PATH
    return (str(db_path), file_mtime(db_path),
            str(edits_path), file_mtime(edits_path))


def invalidate_tags_cache() -> None:
    """标签统计缓存立刻失效（写标签后调用；mtime 变化时也会自动失效）。"""
    _tags_cache["key"] = None
    _tags_cache["items"] = None
    _tags_cache["by_site"] = {}


def tag_counts(site: str | None = None) -> list[tuple[str, int]]:
    """生效标签 -> 剧数，按剧数降序、同数按名升序。带 mtime 缓存。

    site 非空时只统计该站的行：首页选中某个站后，标签墙跟着收窄，
    不会出现"点了香蕉却看到别的站才有的标签"。全站统计与各站统计分开缓存。
    """
    site = (site or "").strip()
    key = _tags_cache_key()
    with _tags_cache["lock"]:
        if _tags_cache["key"] != key:
            _tags_cache["key"] = key
            _tags_cache["items"] = None
            _tags_cache["by_site"] = {}
        hit = _tags_cache["by_site"].get(site) if site else _tags_cache["items"]
        if hit is not None:
            return hit

    edits = tagedits.read_tag_edits()
    counts: Counter[str] = Counter()
    sql = "SELECT uid, tags FROM dramas"
    params: tuple = ()
    if site:
        sql += " WHERE site = ?"
        params = (site,)
    with db() as con:
        for uid, raw in con.execute(sql, params):
            if uid in edits:
                parsed = edits[uid]
            else:
                if not raw:
                    continue
                try:
                    parsed = json.loads(raw)
                except ValueError:
                    continue  # 个别行 tags 不是合法 JSON 就跳过，不让整个端点挂掉
            for t in parsed:
                if isinstance(t, str) and t.strip():
                    counts[t.strip()] += 1

    items = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    with _tags_cache["lock"]:
        if _tags_cache["key"] == key:
            if site:
                _tags_cache["by_site"][site] = items
            else:
                _tags_cache["items"] = items
    return items
