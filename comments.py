"""评论区归属：同一部剧跨站有多个 uid，按归一化剧名归组选一个稳定主 uid。

让所有副本共享一条讨论；同名不同剧仍各自独立。
mtime 变化（导入新版本）才重建映射。
"""
from __future__ import annotations

import threading

import app_config
from db import db, file_mtime

_COMMENT_CACHE = {"token": None, "map": {}, "lock": threading.Lock()}

# 主 uid 的站点优先级：列表顺序即优先级，没列到的站排最后。
# 与 frontend/app.js 的 SITE_NAMES 声明顺序保持一致（那边决定筛选条的顺序）。
SITE_PRIORITY = ("huangguoai", "banana", "yeguo", "jiuyi",
                 "wugua", "hub51", "huangdou", "xduanju")
_SITE_RANK = {site: i for i, site in enumerate(SITE_PRIORITY)}


def _build_comment_keys() -> dict:
    from ed2k import normalize_title
    with db() as con:
        rows = con.execute("SELECT uid, title, site, episode_count FROM dramas").fetchall()
    groups: dict[str, list] = {}
    for r in rows:
        key = normalize_title(r["title"] or "")
        if key:
            groups.setdefault(key, []).append(r)
    mapping: dict[str, str] = {}
    for items in groups.values():
        # 同名但集数差很大 = 同名不同剧（库里有上千组），按集数聚类拆开，
        # 否则「捉妖师 12 集」和「捉妖师 96 集」会共用一条讨论
        known = sorted((r for r in items if r["episode_count"]),
                       key=lambda r: r["episode_count"])
        unknown = [r for r in items if not r["episode_count"]]
        clusters: list[list] = []
        cur: list = []
        for r in known:
            if cur:
                base = max(x["episode_count"] for x in cur)
                if r["episode_count"] - base > max(5, base * 0.3):
                    clusters.append(cur)
                    cur = []
            cur.append(r)
        if cur:
            clusters.append(cur)
        if unknown:
            if len(clusters) == 1:
                clusters[0].extend(unknown)  # 只有一组已知剧，无集数项并入
            else:
                clusters.extend([[r] for r in unknown])  # 多剧并存时保守独立
        for cluster in clusters:
            # 主 uid：站点优先级 > 集数最全 > uid 字典序。
            # 站点优先是为了稳定：黄果有就用黄果，讨论不会因为别的站补全了集数而换地址。
            best = sorted(cluster, key=lambda r: (_SITE_RANK.get(r["site"], len(SITE_PRIORITY)),
                                                  -(r["episode_count"] or 0),
                                                  r["uid"]))[0]["uid"]
            for r in cluster:
                mapping[r["uid"]] = best
    return mapping


def comment_key_for(uid: str) -> str:
    """某个 uid 的评论归属 key（同剧跨站副本返回同一个 uid）。"""
    db_path = app_config.DB_PATH
    token = (str(db_path), file_mtime(db_path))
    cache = _COMMENT_CACHE
    if cache["token"] != token:
        with cache["lock"]:
            if cache["token"] != token:
                cache["map"] = _build_comment_keys()
                cache["token"] = token
    return cache["map"].get(uid, uid)
