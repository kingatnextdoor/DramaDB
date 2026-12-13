# -*- coding: utf-8 -*-
"""FTS5 开关：`[search] fts = false` 只关标题/简介的 MATCH，**不关 tagtext**。

改这里之前先读 `search_index.py` 顶部的「能不能关掉 FTS5」。三条约束：

1. 关掉后搜索命中必须和 `LIKE` **完全一致**（只是慢 4~30 倍），标签筛选照走小表。
   索引是派生物，开关只影响快慢，不能影响结果。
2. 模式写进**索引文件名**。`attach()` 只认路径，两种模式共用一个名字会张冠李戴：
   该有 `docs` 的没有 → 查询 `no such table` → 500。
3. SQLite 没编 FTS5 时自动降级。不探测的话每个请求都会起一个线程去建索引、
   在建表处失败、被 `kick_background` 吞掉，永远静默重试。
"""
from __future__ import annotations

import sqlite3

import pytest

import api
import db as dbmod
import search_index
import xdj_config
import tag_edits as tagedits
import hidden_tags as tagblock
from conftest import SAMPLE_DB as DB

pytestmark = pytest.mark.usefixtures("sample_catalog")


@pytest.fixture(autouse=True)
def no_bg_build(monkeypatch):
    """后台建索引是真线程，测试里一律不跑。"""
    monkeypatch.setattr(search_index, "kick_background", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def fresh_index(monkeypatch):
    """每个用例从「没有索引」开始，并保证 FTS5 探测结果不被上一个用例污染。"""
    monkeypatch.setattr(search_index, "_FTS5_OK", None)
    _drop_index()
    yield
    _drop_index()


@pytest.fixture
def stores(tmp_path, monkeypatch):
    monkeypatch.setattr(tagedits, "DEFAULT_PATH", tmp_path / "tag_edits.json")
    monkeypatch.setattr(tagblock, "DEFAULT_PATH", tmp_path / "hidden_tags.json")
    dbmod.invalidate_tags_cache()
    yield tmp_path
    dbmod.invalidate_tags_cache()


def _drop_index() -> None:
    for p in search_index.cache_dir().glob("search-*"):
        p.unlink(missing_ok=True)


def _like_hits(term: str) -> set[str]:
    """`LIKE '%term%'` 在标题 / 简介 / 标签上的命中（tags 模式要对齐的基准）。

    关掉 FTS 后关键词走的就是这个三列 OR，标签也在其中；打开 FTS 时标签另走
    小表，命中集合一样（见 `test_q_uses_fts_when_index_ready` 那一组）。
    """
    like = f"%{term}%"
    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    try:
        return {r[0] for r in con.execute(
            "SELECT uid FROM dramas WHERE title LIKE ? "
            "OR IFNULL(description,'') LIKE ? OR IFNULL(tags,'') LIKE ?",
            (like, like, like))}
    finally:
        con.close()


def list_dramas(**kw):
    """直接调端点函数时 Query 默认值不生效，显式给全参数。"""
    d = dict(page=1, page_size=100, site=None, q=None, has_detail=None,
             fav=None, only=None, sort="views", order="desc")
    d.update(kw)
    return api.list_dramas(**d)


def _uids(**kw) -> set[str]:
    return {it["uid"] for it in list_dramas(**kw)["items"]}


def _tables(path) -> set[str]:
    con = sqlite3.connect(path)
    try:
        return {r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
    finally:
        con.close()


# ---------------------------------------------------------------------------
# 1. 配置解析
# ---------------------------------------------------------------------------

def test_default_is_on(monkeypatch):
    monkeypatch.delenv(xdj_config.ENV_SEARCH_FTS, raising=False)
    assert xdj_config.search_fts() is True


@pytest.mark.parametrize("raw,expected", [
    ("0", False), ("false", False), ("FALSE", False), ("no", False),
    ("off", False), ("1", True), ("true", True), ("yes", True),
])
def test_env_values(monkeypatch, raw, expected):
    monkeypatch.setenv(xdj_config.ENV_SEARCH_FTS, raw)
    assert xdj_config.search_fts() is expected


def test_toml_section(tmp_path, monkeypatch):
    monkeypatch.delenv(xdj_config.ENV_SEARCH_FTS, raising=False)
    cfg = tmp_path / "config.toml"
    monkeypatch.setattr(xdj_config, "config_file", lambda: cfg)

    cfg.write_text("[search]\nfts = false\n", encoding="utf-8")
    assert xdj_config.search_fts() is False

    # 环境变量优先于文件
    monkeypatch.setenv(xdj_config.ENV_SEARCH_FTS, "1")
    assert xdj_config.search_fts() is True


def test_toml_other_keys_do_not_break(tmp_path, monkeypatch):
    """`[search]` 段存在但没有 fts 键，或者段写成了非表，都按默认开。"""
    monkeypatch.delenv(xdj_config.ENV_SEARCH_FTS, raising=False)
    cfg = tmp_path / "config.toml"
    monkeypatch.setattr(xdj_config, "config_file", lambda: cfg)

    cfg.write_text("[search]\nsomething = 1\n", encoding="utf-8")
    assert xdj_config.search_fts() is True

    cfg.write_text("search = 3\n", encoding="utf-8")
    assert xdj_config.search_fts() is True


# ---------------------------------------------------------------------------
# 2. 模式与索引文件名
# ---------------------------------------------------------------------------

def test_index_name_carries_mode(monkeypatch):
    monkeypatch.delenv(xdj_config.ENV_SEARCH_FTS, raising=False)
    assert search_index.mode() == search_index.MODE_FTS
    fts_name = search_index.index_path(DB).name
    assert "-fts-" in fts_name

    monkeypatch.setenv(xdj_config.ENV_SEARCH_FTS, "0")
    assert search_index.mode() == search_index.MODE_TAGS
    tags_name = search_index.index_path(DB).name
    assert "-tags-" in tags_name
    assert fts_name != tags_name


def test_switch_mode_prunes_the_other_index(monkeypatch):
    """切开关后旧模式的索引要清掉，不然白占 65 MB。"""
    monkeypatch.delenv(xdj_config.ENV_SEARCH_FTS, raising=False)
    fts = search_index.ensure(DB)
    assert fts.is_file()

    monkeypatch.setenv(xdj_config.ENV_SEARCH_FTS, "0")
    tags = search_index.ensure(DB)

    assert tags.is_file()
    assert not fts.exists(), "切到 tags 后 fts 那份应当被清掉"
    assert {p.name for p in search_index.cache_dir().glob("search-*.db")} == {tags.name}


# ---------------------------------------------------------------------------
# 3. tags 模式：没有 docs，但 tagtext 齐全
# ---------------------------------------------------------------------------

def test_tags_mode_builds_only_tagtext(monkeypatch):
    monkeypatch.setenv(xdj_config.ENV_SEARCH_FTS, "0")
    path = search_index.ensure(DB)

    tables = _tables(path)
    assert "tagtext" in tables
    assert "docs" not in tables, "关掉 FTS 就不该建 docs"

    con = sqlite3.connect(path)
    try:
        assert con.execute("SELECT COUNT(*) FROM tagtext").fetchone()[0] == 4
        mode = con.execute("SELECT v FROM meta WHERE k='mode'").fetchone()[0]
    finally:
        con.close()
    assert mode == search_index.MODE_TAGS


def test_tags_mode_attach_returns_tags(monkeypatch):
    monkeypatch.setenv(xdj_config.ENV_SEARCH_FTS, "0")
    search_index.ensure(DB)

    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    try:
        assert search_index.attach(con, DB) == search_index.MODE_TAGS
    finally:
        con.close()


def test_tags_mode_search_matches_like(monkeypatch):
    """关掉 FTS 只是慢，命中必须和 LIKE 一模一样。"""
    monkeypatch.setenv(xdj_config.ENV_SEARCH_FTS, "0")
    search_index.ensure(DB)

    for term in ("测试", "甜宠", "总裁"):
        assert _uids(q=term) == _like_hits(term), term


def test_tags_mode_tag_filter_still_uses_small_table(monkeypatch):
    """`?tag=` 和屏蔽标签都靠 tagtext，关 FTS 之后它们照旧生效。"""
    monkeypatch.setenv(xdj_config.ENV_SEARCH_FTS, "0")
    search_index.ensure(DB)

    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    try:
        attached = search_index.attach(con, DB)
        # 小表上的 LIKE 与大表上的 LIKE 结果一致
        small = {r[0] for r in con.execute(
            "SELECT uid FROM fts.tagtext WHERE tags LIKE ?", ('%"甜宠"%',))}
        big = {r[0] for r in con.execute(
            "SELECT uid FROM dramas WHERE IFNULL(tags,'') LIKE ?", ('%"甜宠"%',))}
    finally:
        con.close()
    assert attached == search_index.MODE_TAGS
    assert small == big and small


def test_subquery_and_search_return_none_in_tags_mode(monkeypatch):
    monkeypatch.setenv(xdj_config.ENV_SEARCH_FTS, "0")
    search_index.ensure(DB)

    assert search_index.subquery(DB) is None
    assert search_index.search(DB, "测试") is None


# ---------------------------------------------------------------------------
# 4. 降级与防呆
# ---------------------------------------------------------------------------

def test_no_fts5_falls_back_to_tags(monkeypatch):
    """SQLite 没编 FTS5：配置开着也退到 tags，建索引不能抛。"""
    monkeypatch.delenv(xdj_config.ENV_SEARCH_FTS, raising=False)
    monkeypatch.setattr(search_index, "_FTS5_OK", False)

    assert search_index.fts5_available() is False
    assert search_index.mode() == search_index.MODE_TAGS
    path = search_index.ensure(DB)
    assert "docs" not in _tables(path)
    assert _uids(q="测试") == _like_hits("测试")


def test_attach_downgrades_when_file_has_no_docs(monkeypatch):
    """文件名说是 fts、里面却没有 docs（拷错/旧文件）：降级，不能 500。"""
    monkeypatch.delenv(xdj_config.ENV_SEARCH_FTS, raising=False)
    monkeypatch.setenv(xdj_config.ENV_SEARCH_FTS, "0")
    tags_path = search_index.ensure(DB)

    # 把 tags 模式的索引挪到 fts 模式期望的路径上
    monkeypatch.delenv(xdj_config.ENV_SEARCH_FTS, raising=False)
    tags_path.replace(search_index.index_path(DB))

    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    try:
        assert search_index.attach(con, DB) == search_index.MODE_TAGS
    finally:
        con.close()
    # 标签仍走小表，搜索回落 LIKE，结果不变
    assert _uids(q="测试") == _like_hits("测试")


def test_broken_index_returns_none_in_tags_mode(monkeypatch):
    monkeypatch.setenv(xdj_config.ENV_SEARCH_FTS, "0")
    search_index.cache_dir().mkdir(parents=True, exist_ok=True)
    search_index.index_path(DB).write_bytes(b"not a database" * 100)

    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    try:
        assert search_index.attach(con, DB) is None
    finally:
        con.close()
