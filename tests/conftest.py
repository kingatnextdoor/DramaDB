# -*- coding: utf-8 -*-
"""本站测试专用 fixture：临时 dramas.db，不依赖任何真实导入数据。

测试通过 sample_catalog fixture 把 app_config.DB_PATH / ED2K_DB 指到临时库；
人工数据文件在各测试里另行 monkeypatch 到 tmp_path。
"""
from __future__ import annotations

import atexit
import json
import shutil
import sqlite3
import tempfile
from pathlib import Path

import pytest

import app_config
import comments
import db as dbmod
import search_index

_ROOT = Path(tempfile.mkdtemp(prefix="dramadb_test_"))
atexit.register(shutil.rmtree, _ROOT, True)
SAMPLE_DB = _ROOT / "dramas.db"


def _j(value) -> str:
    """样本库里的 JSON 列必须保留中文原文（API 的 LIKE 筛选按字面匹配）。"""
    return json.dumps(value, ensure_ascii=False)

COLUMNS = (
    "uid", "site", "title", "url", "description", "category", "tags",
    "cover_local", "cover_url", "views_text", "views_count", "score_text",
    "badge", "episode_count", "episode_count_text", "author", "publish_time",
    "language", "update_status_text", "has_detail", "site_extras",
)

DRAMAS = [
    ("xduanju:a1", "xduanju", "测试剧集甲", "https://example.test/a1", "简介甲", "短剧",
     _j(["都市", "甜宠"]), "covers/xduanju/a1.jpg", "", "100次", 100, "8.5",
     "", 12, "12集", "作者甲", "2026-01-01", "普通话", "完结",
     1, _j([])),
    ("xduanju:a2", "xduanju", "测试剧集乙", "https://example.test/a2", "简介乙", "短剧",
     _j(["都市", "悬疑"]), "", "https://example.test/a2.jpg", "90次", 90, "8.0",
     "", 24, "24集", "作者乙", "2026-01-02", "普通话", "连载",
     1, _j({})),
    ("huangguoai:b1", "huangguoai", "测试剧集丙", "https://example.test/b1", "简介丙", "短剧",
     _j(["甜宠", "逆袭"]), "covers/huangguoai/b1.jpg", "", "80次", 80, "7.9",
     "", 8, "8集", "作者丙", "2026-01-03", "普通话", "完结",
     1, _j({})),
    ("wugua:c1", "wugua", "试看剧集丁", "https://example.test/c1", "简介丁", "短剧",
     _j(["逆袭"]), "", "", "70次", 70, "7.5", "", 6, "6集", "作者丁",
     "2026-01-04", "普通话", "完结", 0, _j({})),
]

EPISODES = [
    ("xduanju:a1", 1, "01", "第1集", "https://example.test/a1/1", "02:00", 120, "v1"),
    ("xduanju:a2", 1, "01", "第1集", "https://example.test/a2/1", "03:00", 180, "v2"),
]


def _build_sample_db() -> None:
    con = sqlite3.connect(SAMPLE_DB)
    try:
        con.execute(
            "CREATE TABLE dramas (%s, PRIMARY KEY (uid))"
            % ", ".join(f"{c} TEXT" if c not in
                        ("views_count", "episode_count", "has_detail") else f"{c} INTEGER"
                        for c in COLUMNS)
        )
        con.executemany(
            f"INSERT INTO dramas ({', '.join(COLUMNS)}) "
            f"VALUES ({', '.join('?' * len(COLUMNS))})", DRAMAS)
        con.execute(
            "CREATE TABLE episodes (uid TEXT, seq INTEGER, label TEXT, title TEXT, "
            "src TEXT, duration_text TEXT, duration_seconds INTEGER, video_id TEXT, "
            "PRIMARY KEY (uid, seq))")
        con.executemany("INSERT INTO episodes VALUES (?,?,?,?,?,?,?,?)", EPISODES)
        con.execute(
            "CREATE TABLE related (src_uid TEXT, dst_uid TEXT, seq INTEGER, "
            "title TEXT, url TEXT)")
        con.execute(
            "CREATE TABLE merge_log (run_at TEXT, mode TEXT, inserted INTEGER)")
        con.execute("INSERT INTO merge_log VALUES ('2026-01-01T00:00:00', 'full', 4)")
        con.commit()
    finally:
        con.close()


_build_sample_db()


def _search_cache_dir() -> Path:
    """search_index.cache_dir 的临时替身（保持 mkdir 语义）。"""
    p = _ROOT / "search_cache"
    p.mkdir(parents=True, exist_ok=True)
    return p


@pytest.fixture
def sample_catalog(monkeypatch):
    """把 API 指向样本库，并清空与 mtime/DB_PATH 绑定的缓存。"""
    monkeypatch.setattr(app_config, "DB_PATH", SAMPLE_DB)
    monkeypatch.setattr(app_config, "ED2K_DB", _ROOT / "ed2k.sqlite3")
    # 全文索引是派生物，落到临时目录：不能让测试往真实 data/cache/ 里写
    monkeypatch.setattr(search_index, "cache_dir", _search_cache_dir)
    monkeypatch.setitem(comments._COMMENT_CACHE, "token", None)
    monkeypatch.setitem(comments._COMMENT_CACHE, "map", {})
    dbmod.invalidate_tags_cache()
    dbmod.invalidate_ed2k_uid_cache()
    yield SAMPLE_DB
    dbmod.invalidate_tags_cache()
    dbmod.invalidate_ed2k_uid_cache()
