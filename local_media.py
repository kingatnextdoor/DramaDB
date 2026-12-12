#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地视频库：把「ed2k 链接库」和「本地下载目录」对上，让详情页能播。

设计（参考 hgdb 的 video.py / httpd.py）：
- 索引写在 ed2k.sqlite3 里（人工数据，跟链接/绑定同库；dramas.db 仍然只读）；
- 配置（媒体根目录、上次扫描时间）也存库里，前端填一次重开服务还在；
- 扫描：递归列视频文件（按扩展名），增量更新（mtime+size 没变就跳过）；
  扫完把没再出现的本地文件标 missing=1（不物理删，保留人工绑定）；
- 匹配：ed2k name 与本地文件名精确匹配（忽略大小写/水印前缀），
  同名不同目录用 ed2k 的 size 消歧；人工绑定的 local_match 不被覆盖；
- 定位：播放时按 file_id 取路径，resolve 后必须仍在根目录内（防目录穿越），
  文件存在且扩展名是浏览器能播的才算 playable，其余给 reason 让前端解释。

表（都在 ed2k.sqlite3）
----------------------
local_config    key -> value（media_dir / scanned_at 等）
local_file      一个本地视频一行：root + rel_path 唯一
local_match     ed2k hash -> 本地 file_id（method=exact/stem/manual）
local_drama     本地文件 -> 剧（链接库里没这条链接时的反向匹配兜底）
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from ed2k import SITE_PREFIX, VIDEO_EXT, split_name, title_compounds
from match_ed2k import (
    AMBIG_MARGIN, build_index, load_dramas, normalize_title,
    _fold, _score_title,
)
import xdj_config

DEFAULT_DB = xdj_config.ed2k_db()

# 浏览器原生 <video> 能解码的容器（格式问题选 A：其余只提示+下载，不转码）
BROWSER_PLAYABLE = frozenset({".mp4", ".m4v", ".webm", ".ogg", ".ogv", ".mov", ".3gp"})
VIDEO_EXTS = frozenset({
    ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v",
    ".mpg", ".mpeg", ".ts", ".m2ts", ".vob", ".rmvb", ".rm", ".3gp",
})
MIME = {
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm",
    ".ogg": "video/ogg", ".ogv": "video/ogg", ".mov": "video/quicktime",
    ".3gp": "video/3gpp", ".mkv": "video/x-matroska", ".avi": "video/x-msvideo",
    ".wmv": "video/x-ms-wmv", ".flv": "video/x-flv", ".mpg": "video/mpeg",
    ".mpeg": "video/mpeg", ".ts": "video/mp2t", ".m2ts": "video/mp2t",
    ".rmvb": "application/vnd.rn-realmedia-vbr", ".rm": "application/vnd.rn-realmedia",
    ".vob": "video/mpeg",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS local_config (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS local_file (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    root      TEXT NOT NULL,
    rel_path  TEXT NOT NULL,
    name      TEXT NOT NULL,
    stem      TEXT NOT NULL,
    ext       TEXT NOT NULL,
    size      BIGINT NOT NULL DEFAULT 0,
    mtime     REAL NOT NULL DEFAULT 0,
    missing   INTEGER NOT NULL DEFAULT 0,
    UNIQUE(root, rel_path)
);
CREATE INDEX IF NOT EXISTS idx_local_file_name ON local_file(name COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_local_file_stem ON local_file(stem COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS local_match (
    hash       TEXT PRIMARY KEY,       -- ed2k_link.hash
    file_id    INTEGER NOT NULL,
    method     TEXT NOT NULL DEFAULT 'exact',  -- exact/stem/manual
    matched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS local_drama (
    file_id    INTEGER PRIMARY KEY,    -- local_file.id
    matched_uid TEXT NOT NULL,         -- dramas.db 的 uid（pending 时是最佳猜测）
    method     TEXT NOT NULL,          -- exact/compound/auto/manual
    status     TEXT NOT NULL DEFAULT 'ok',  -- ok/pending/ignored
    note       TEXT NOT NULL DEFAULT '',
    candidates TEXT NOT NULL DEFAULT '[]',
    matched_at TEXT NOT NULL
);
"""

# 播放定位 reason（前端直接显示文案）
R_OK = "ok"
R_NO_CONFIG = "no_config"
R_NO_MATCH = "no_match"
R_MISSING = "missing"
R_UNSAFE = "unsafe"
R_UNSUPPORTED = "unsupported"
R_BAD = "bad"


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def stem_of(name: str) -> str:
    """去掉站点水印前缀 + 扩展名，得到可比对的裸文件名。"""
    s = SITE_PREFIX.sub("", str(name or "").strip())
    return VIDEO_EXT.sub("", s).strip().lower()


class LocalMediaRepo:
    """本地视频库的唯一读写入口；对 ed2k.sqlite3 加表，不改 ed2kdb 的 schema。"""

    def __init__(self, db_path=DEFAULT_DB):
        self.db_path = Path(db_path)
        self._lock = threading.Lock()
        self._schema_ready = False

    def _connect(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        if not self._schema_ready:
            conn.executescript(SCHEMA)
            conn.commit()
            self._schema_ready = True
        return conn

    # ---------- 配置 ----------

    def get_config(self, key: str, default: str = "") -> str:
        with self._lock:
            with self._connect() as con:
                row = con.execute("SELECT value FROM local_config WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_config(self, key: str, value: str) -> None:
        with self._lock:
            with self._connect() as con:
                con.execute(
                    "INSERT INTO local_config(key,value) VALUES(?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, str(value)),
                )

    @property
    def media_dir(self) -> str:
        return self.get_config("media_dir", "")

    # ---------- 扫描 ----------

    def scan(self, root: str, progress=None, dramas_db=None) -> dict:
        """递归扫描 root，增量更新 local_file，返回统计。

        progress(pct, done, total) 可选：给前端显示进度（每 200 个文件回调一次）。
        """
        root_p = Path(root).expanduser().resolve()
        if not root_p.is_dir():
            raise ValueError(f"目录不存在或不是文件夹：{root_p}")

        # 先把整棵目录树列出来，才能算总数/进度（文件多时这步也快）
        found: list[tuple[str, str, str, int, float]] = []
        for dirpath, dirnames, filenames in os.walk(root_p):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for fn in filenames:
                ext = Path(fn).suffix.lower()
                if ext not in VIDEO_EXTS:
                    continue
                full = Path(dirpath) / fn
                try:
                    st = full.stat()
                except OSError:
                    continue
                if st.st_size <= 0:
                    continue
                rel = full.relative_to(root_p).as_posix()
                found.append((rel, fn, ext, st.st_size, st.st_mtime))

        total = len(found)
        if progress:
            progress(0, 0, total)

        root_s = str(root_p)
        seen: set[str] = set()
        added = updated = unchanged = 0
        with self._lock:
            with self._connect() as con:
                # 一次性读出该 root 下的旧记录做对比，避免每文件一次 SELECT
                old = {r["rel_path"]: r for r in con.execute(
                    "SELECT id, rel_path, size, mtime, missing FROM local_file WHERE root=?",
                    (root_s,),
                )}
                for i, (rel, name, ext, size, mtime) in enumerate(found):
                    seen.add(rel)
                    prev = old.get(rel)
                    if prev and prev["size"] == size and abs(prev["mtime"] - mtime) < 1 and not prev["missing"]:
                        unchanged += 1
                    elif prev:
                        con.execute(
                            "UPDATE local_file SET name=?,stem=?,ext=?,size=?,mtime=?,missing=0 WHERE id=?",
                            (name, stem_of(name), ext, size, mtime, prev["id"]),
                        )
                        updated += 1
                    else:
                        con.execute(
                            "INSERT INTO local_file(root,rel_path,name,stem,ext,size,mtime,missing) "
                            "VALUES(?,?,?,?,?,?,?,0)",
                            (root_s, rel, name, stem_of(name), ext, size, mtime),
                        )
                        added += 1
                    if progress and i % 200 == 0:
                        progress(int((i + 1) * 100 / total) if total else 100, i + 1, total)

                # 上次扫到、这次没扫到的：标 missing（保留 id 与人工绑定）
                gone = [r["id"] for r in old.values() if r["rel_path"] not in seen]
                if gone:
                    con.executemany("UPDATE local_file SET missing=1 WHERE id=?",
                                    [(i,) for i in gone])
                con.execute(
                    "INSERT INTO local_config(key,value) VALUES('media_dir',?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (root_s,))
                con.execute(
                    "INSERT INTO local_config(key,value) VALUES('scanned_at',?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (_now(),))
        if progress:
            progress(100, total, total)

        matched = self.match_all()
        drama = self.match_dramas(dramas_db) if dramas_db else None
        return {
            "root": root_s, "files": total, "added": added, "updated": updated,
            "unchanged": unchanged, "missing": len(gone), "matched": matched,
            "drama_matched": drama,
            "scanned_at": self.get_config("scanned_at", ""),
        }

    # ---------- 匹配 ----------

    def match_all(self) -> dict:
        """按文件名把 ed2k_link 与 local_file 对上；manual 绑定不覆盖。"""
        added = updated = exact = stem_hit = 0
        with self._lock:
            with self._connect() as con:
                links = con.execute(
                    "SELECT hash,name,size FROM ed2k_link WHERE match_status<>'ignored'").fetchall()
                files = con.execute(
                    "SELECT id,name,stem,size FROM local_file WHERE missing=0").fetchall()
                by_name: dict[str, list] = {}
                by_stem: dict[str, list] = {}
                for f in files:
                    by_name.setdefault(f["name"].lower(), []).append(f)
                    by_stem.setdefault(f["stem"], []).append(f)

                manual = {r["hash"]: r["file_id"] for r in con.execute(
                    "SELECT hash,file_id FROM local_match WHERE method='manual'")}

                for link in links:
                    if link["hash"] in manual:
                        continue
                    cands = by_name.get(link["name"].lower()) or by_stem.get(stem_of(link["name"]))
                    if not cands:
                        continue
                    # 同名多目录：优先 size 一致，其次路径短（这里只有 name，够用）
                    best = min(cands, key=lambda f: (0 if f["size"] == link["size"] else 1,
                                                     len(f["name"]), f["id"]))
                    method = "exact" if best["name"].lower() == link["name"].lower() else "stem"
                    exact += method == "exact"
                    stem_hit += method == "stem"
                    prev = con.execute("SELECT file_id FROM local_match WHERE hash=?",
                                       (link["hash"],)).fetchone()
                    if prev and prev["file_id"] == best["id"]:
                        continue
                    if prev:
                        updated += 1
                    else:
                        added += 1
                    con.execute(
                        "INSERT INTO local_match(hash,file_id,method,matched_at) VALUES(?,?,?,?) "
                        "ON CONFLICT(hash) DO UPDATE SET file_id=excluded.file_id,"
                        "method=excluded.method,matched_at=excluded.matched_at",
                        (link["hash"], best["id"], method, _now()))
        return {"added": added, "updated": updated, "exact": exact, "stem": stem_hit}

    # ---------- 反向匹配：本地文件 -> 剧（链接库里没这条链接的兜底） ----------

    def match_dramas(self, dramas_db) -> dict:
        """对「既没被 local_match 用到、又没进过 local_drama」的本地文件，
        把文件名当 ED2K 文件名解析出剧名，再去 dramas.db 里搜剧。

        判定（比链接匹配收紧，文件名误报率高）：
        - exact(1.0)/compound(0.95) 且无歧义 → 直接绑（method 记档位）；
        - 其余命中（fragment/contains/fuzzy）→ 只标 pending，详情页不展示，
          candidates 存下来供人工复核；
        - manual / ignored 的 local_drama 记录引擎永不覆盖。
        """
        try:
            index = build_index(load_dramas(dramas_db))
        except FileNotFoundError:
            return {"error": "短剧库不存在"}

        bound = pending = skipped = 0
        with self._lock:
            with self._connect() as con:
                # 已被链接匹配占用的文件不再反向匹配（链接条目信息更全，本地条目让位）
                used = {r["file_id"] for r in con.execute("SELECT file_id FROM local_match")}
                decided = {r["file_id"]: r["status"] for r in con.execute(
                    "SELECT file_id,status FROM local_drama")}
                files = con.execute(
                    "SELECT id,name FROM local_file WHERE missing=0").fetchall()
                for f in files:
                    fid = f["id"]
                    if fid in used or (fid in decided and decided[fid] != "pending"):
                        skipped += 1
                        continue
                    title, _ep, _label = split_name(f["name"])
                    if not title or len(title) < 2:
                        continue
                    key = _fold(normalize_title(title))
                    if len(key) < 2:
                        continue
                    part_keys = [_fold(normalize_title(p))
                                 for p in title_compounds(title)[1]]
                    cands = []
                    for dkey, entries in index.items():
                        hit = _score_title(key, part_keys, dkey)
                        if not hit:
                            continue
                        ts, method = hit
                        for d in entries:
                            cands.append({"uid": d["uid"], "title": d["title"],
                                          "site": d["site"], "score": ts,
                                          "method": method, "key": dkey})
                    if not cands:
                        continue
                    cands.sort(key=lambda c: -c["score"])
                    top = cands[0]
                    others = [c for c in cands if c["key"] != top["key"]]
                    unambiguous = not others or others[0]["score"] < top["score"] * AMBIG_MARGIN
                    if top["score"] >= 0.95 and unambiguous:
                        status, method = "ok", top["method"]
                        bound += 1
                    else:
                        status, method = "pending", "auto"
                        pending += 1
                    payload = [{k: c[k] for k in ("uid", "site", "title", "score",
                                                  "method")} for c in cands[:20]]
                    note = (f"反向匹配：{top['method']} 分 {top['score']:.2f}，"
                            f"候选 {len(cands)} 个")
                    con.execute(
                        "INSERT INTO local_drama(file_id,matched_uid,method,status,"
                        "note,candidates,matched_at) VALUES(?,?,?,?,?,?,?) "
                        "ON CONFLICT(file_id) DO UPDATE SET matched_uid=excluded.matched_uid,"
                        "method=excluded.method,status=excluded.status,note=excluded.note,"
                        "candidates=excluded.candidates,matched_at=excluded.matched_at",
                        (fid, top["uid"], method, status, note,
                         json.dumps(payload, ensure_ascii=False,
                                    separators=(",", ":")), _now()))
        return {"bound": bound, "pending": pending, "skipped": skipped}

    def set_drama_manual(self, file_id: int, uid: str) -> None:
        with self._lock:
            with self._connect() as con:
                con.execute(
                    "INSERT INTO local_drama(file_id,matched_uid,method,status,note,"
                    "candidates,matched_at) VALUES(?,?,'manual','ok','',  '[]',?) "
                    "ON CONFLICT(file_id) DO UPDATE SET matched_uid=excluded.matched_uid,"
                    "method='manual',status='ok',matched_at=excluded.matched_at",
                    (file_id, uid, _now()))

    def ignore_drama(self, file_id: int) -> None:
        with self._lock:
            with self._connect() as con:
                con.execute("UPDATE local_drama SET status='ignored' WHERE file_id=?",
                            (file_id,))

    def drama_items(self, uids, exclude_file_ids: set[int] = ()) -> list[dict]:
        """「仅本地」条目（链接库里没链接、靠文件名反查上来的）。

        uids 可以是单个 uid 或一批——同一部剧跨站有多个副本（多个 uid），
        本地文件只绑在其中一个上，详情页要按归一化剧名把同剧条目都找出来。
        """
        if isinstance(uids, str):
            uids = [uids]
        uids = [u for u in uids if u]
        if not uids:
            return []
        with self._connect() as con:
            rows = con.execute(
                "SELECT d.file_id, d.method, d.note, d.matched_uid, "
                "f.name, f.size, f.ext, f.missing "
                "FROM local_drama d JOIN local_file f ON f.id=d.file_id "
                f"WHERE d.matched_uid IN ({','.join('?' * len(uids))}) "
                "AND d.status='ok'", uids).fetchall()
        out = []
        for r in rows:
            if r["file_id"] in exclude_file_ids or r["missing"]:
                continue
            _title, ep, label = split_name(r["name"])
            out.append({
                "hash": "", "url": "", "source": "local",
                "name": r["name"], "size": r["size"],
                "episode": ep, "episode_label": label or "",
                "title": "", "match_status": "local",
                "match_method": r["method"], "note": r["note"],
                "stale": 0, "candidates": "[]", "matched_uid": r["matched_uid"],
                "local": self.locate_file(r["file_id"]),
            })
        return out

    def local_uids(self) -> set[str]:
        """本地目录有文件的剧 uid 集合（筛选「有文件」用）。

        两个来源：反向匹配成功的 local_drama，以及链接匹配到本地文件的
        local_match；两种都要文件还在（missing=0），ignored 的链接不算。
        """
        with self._connect() as con:
            rows = con.execute(
                "SELECT d.matched_uid uid FROM local_drama d "
                "JOIN local_file f ON f.id=d.file_id "
                "WHERE d.status='ok' AND f.missing=0 AND d.matched_uid<>'' "
                "UNION "
                "SELECT l.matched_uid uid FROM local_match m "
                "JOIN local_file f ON f.id=m.file_id "
                "JOIN ed2k_link l ON l.hash=m.hash "
                "WHERE f.missing=0 AND IFNULL(l.matched_uid,'')<>'' "
                "AND l.match_status<>'ignored'"
            ).fetchall()
        return {r["uid"] for r in rows}

    def locate_file(self, file_id: int) -> dict:
        """按 file_id 给播放信息（drama_items 的虚拟条目没有 hash，走这里）。"""
        root_s = self.media_dir
        if not root_s:
            return {"playable": False, "reason": R_NO_CONFIG}
        with self._connect() as con:
            m = con.execute("SELECT * FROM local_file WHERE id=?", (file_id,)).fetchone()
        if not m:
            return {"playable": False, "reason": R_NO_MATCH}
        if m["missing"]:
            return {"playable": False, "reason": R_MISSING, "name": m["name"]}
        root = Path(root_s).resolve()
        try:
            path = (root / m["rel_path"]).resolve()
            path.relative_to(root)
        except (ValueError, OSError):
            return {"playable": False, "reason": R_UNSAFE, "name": m["name"]}
        if not path.is_file():
            return {"playable": False, "reason": R_MISSING, "name": m["name"]}
        ext = m["ext"] or path.suffix.lower()
        return {
            "playable": ext in BROWSER_PLAYABLE,
            "reason": R_OK if ext in BROWSER_PLAYABLE else R_UNSUPPORTED,
            "name": m["name"], "ext": ext, "size": m["size"],
            "file_id": m["id"], "mime": MIME.get(ext, "application/octet-stream"),
            "download_url": f"/media/{m['id']}/download",
            "play_url": f"/media/{m['id']}",
        }

    def set_manual(self, hash_: str, file_id: int) -> None:
        with self._lock:
            with self._connect() as con:
                con.execute(
                    "INSERT INTO local_match(hash,file_id,method,matched_at) VALUES(?,?,'manual',?) "
                    "ON CONFLICT(hash) DO UPDATE SET file_id=excluded.file_id,"
                    "method='manual',matched_at=excluded.matched_at",
                    (hash_, file_id, _now()))

    def clear_match(self, hash_: str) -> None:
        with self._lock:
            with self._connect() as con:
                con.execute("DELETE FROM local_match WHERE hash=?", (hash_,))

    # ---------- 定位 / 播放 ----------

    def locate(self, hash_: str) -> dict:
        """给详情页/播放器用：某条 ed2k 链接对应的本地文件能不能播。"""
        root_s = self.media_dir
        if not root_s:
            return {"playable": False, "reason": R_NO_CONFIG}
        with self._connect() as con:
            m = con.execute(
                "SELECT f.* FROM local_match m JOIN local_file f ON f.id=m.file_id "
                "WHERE m.hash=?", (hash_,)).fetchone()
        if not m:
            return {"playable": False, "reason": R_NO_MATCH}
        if m["missing"]:
            return {"playable": False, "reason": R_MISSING, "name": m["name"]}
        root = Path(root_s).resolve()
        try:
            path = (root / m["rel_path"]).resolve()
            path.relative_to(root)  # 目录穿越 / 软链跳出根目录都在这里被挡住
        except (ValueError, OSError):
            return {"playable": False, "reason": R_UNSAFE, "name": m["name"]}
        if not path.is_file():
            return {"playable": False, "reason": R_MISSING, "name": m["name"]}
        ext = m["ext"] or path.suffix.lower()
        out = {
            "playable": ext in BROWSER_PLAYABLE,
            "reason": R_OK if ext in BROWSER_PLAYABLE else R_UNSUPPORTED,
            "name": m["name"], "ext": ext, "size": m["size"],
            "file_id": m["id"], "mime": MIME.get(ext, "application/octet-stream"),
            "download_url": f"/media/{m['id']}/download",
            "play_url": f"/media/{m['id']}",
        }
        return out

    def path_for(self, file_id: int) -> tuple[Path, str] | None:
        """播放接口用：file_id -> (绝对路径, MIME)；越界/缺失返回 None。"""
        root_s = self.media_dir
        if not root_s:
            return None
        with self._connect() as con:
            row = con.execute("SELECT rel_path,ext FROM local_file WHERE id=? AND missing=0",
                              (file_id,)).fetchone()
        if not row:
            return None
        root = Path(root_s).resolve()
        try:
            path = (root / row["rel_path"]).resolve()
            path.relative_to(root)
        except (ValueError, OSError):
            return None
        if not path.is_file():
            return None
        return path, MIME.get(row["ext"] or path.suffix.lower(), "application/octet-stream")

    # ---------- 状态 ----------

    def status(self) -> dict:
        root_s = self.media_dir
        with self._connect() as con:
            files = con.execute("SELECT COUNT(*) n FROM local_file WHERE missing=0").fetchone()["n"]
            missing = con.execute("SELECT COUNT(*) n FROM local_file WHERE missing=1").fetchone()["n"]
            matched = con.execute("SELECT COUNT(*) n FROM local_match").fetchone()["n"]
            drama_ok = con.execute(
                "SELECT COUNT(*) n FROM local_drama WHERE status='ok'").fetchone()["n"]
            drama_pending = con.execute(
                "SELECT COUNT(*) n FROM local_drama WHERE status='pending'").fetchone()["n"]
        return {
            "configured": bool(root_s), "root": root_s,
            "files": files, "missing": missing, "matched": matched,
            "drama_ok": drama_ok, "drama_pending": drama_pending,
            "scanned_at": self.get_config("scanned_at", ""),
        }
