# -*- coding: utf-8 -*-
"""FTS5 中文全文检索：二字切片、短语表达式、索引生命周期、与 LIKE 结果一致。

改这里之前先读 `search_index.py` 顶部。三条不能破的约束：

1. **索引里存的是二字切片，不是原文**。FTS5 的 unicode61 把连续汉字当一个 token，
   trigram 又要求查询 ≥3 字，两个都不能用（实测 SQLite 3.54）。切片之后必须用
   **短语查询**（整串加双引号）才能还原「连续子串」语义。
2. **索引是派生物**，源库换了就失效，缺了就回落 LIKE，结果必须**完全一致**——
   所以下面有一组「建索引 / 不建索引，答案必须一样」的对照测试。
3. **标签不过 FTS**：人工改过的标签（`tag_edits.json`）在库里还是旧值，混进索引
   会让「搜已经删掉的标签还能搜到」。标签走原来的 LIKE 分支。
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
import time
from pathlib import Path

import pytest

import api
import db as dbmod
import hidden_tags as tagblock
import search_index
import xdj_config
import tag_edits as tagedits
from conftest import SAMPLE_DB as DB

pytestmark = pytest.mark.usefixtures("sample_catalog")

# 下面有个 autouse fixture 把 kick_background 换成空操作（不跑真线程），
# 专门测它的两条用例得拿这份原件。
_REAL_KICK = search_index.kick_background
# 同理：sample_catalog 会把 cache_dir 指到临时目录，测「目录建不出来」时要拿原件
_REAL_CACHE_DIR = search_index.cache_dir


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def no_bg_build(monkeypatch):
    """后台建索引是真线程，测试里一律不跑：否则会和断言抢时间、互相删索引。"""
    monkeypatch.setattr(search_index, "kick_background", lambda *a, **k: None)


@pytest.fixture
def tmp_stores(tmp_path, monkeypatch):
    monkeypatch.setattr(tagedits, "DEFAULT_PATH", tmp_path / "tag_edits.json")
    monkeypatch.setattr(tagblock, "DEFAULT_PATH", tmp_path / "hidden_tags.json")
    dbmod.invalidate_tags_cache()
    yield tmp_path
    dbmod.invalidate_tags_cache()


def _drop_index() -> None:
    for p in search_index.cache_dir().glob("search-*.db"):
        p.unlink()


def _like_hits(db_path: Path, term: str) -> set[str]:
    """`LIKE '%term%'` 在标题 / 简介上的命中（FTS 要对齐的基准）。"""
    like = f"%{term}%"
    con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        return {r[0] for r in con.execute(
            "SELECT uid FROM dramas WHERE title LIKE ? "
            "OR IFNULL(description,'') LIKE ?", (like, like))}
    finally:
        con.close()


def list_dramas(**kw):
    """直接调端点函数时 Query 默认值不生效，显式给全参数。"""
    d = dict(page=1, page_size=100, site=None, q=None, has_detail=None,
             fav=None, only=None, sort="views", order="desc")
    d.update(kw)
    return api.list_dramas(**d)


def _uids(**kw) -> list[str]:
    return [it["uid"] for it in list_dramas(**kw)["items"]]


# ---------------------------------------------------------------------------
# 1. 切片
# ---------------------------------------------------------------------------

def test_bigrams_are_overlapping_pairs():
    assert search_index.bigrams("重生复仇") == ["重生", "生复", "复仇"]


def test_bigrams_break_on_punctuation():
    """标点处必须断开：跨词拼出来的片段会让「搜不到的词」也能命中。"""
    assert search_index.bigrams("总裁，替嫁") == ["总裁", "替嫁"]
    assert "裁替" not in search_index.bigrams("总裁，替嫁")


def test_bigrams_lowercase_ascii():
    assert search_index.bigrams("LOVE") == ["lo", "ov", "ve"]
    assert search_index.bigrams("Love story") == [
        "lo", "ov", "ve", "st", "to", "or", "ry"]


def test_bigrams_keep_digits_mixed():
    """"第2季" 里数字是字母数字，不该断开（否则「2季」搜不到）。"""
    assert search_index.bigrams("第2季") == ["第2", "2季"]


def test_bigrams_single_char_is_empty():
    """单字切不出片段 —— 这是「回落 LIKE」的信号，不是 bug。"""
    assert search_index.bigrams("剧") == []
    assert search_index.bigrams("a") == []


def test_bigrams_empty_input():
    assert search_index.bigrams("") == []
    assert search_index.bigrams(None) == []
    assert search_index.bigrams("   ") == []


# ---------------------------------------------------------------------------
# 2. 查询表达式
# ---------------------------------------------------------------------------

def test_match_expr_is_a_quoted_phrase():
    assert search_index.match_expr("重生") == '"重生"'
    assert search_index.match_expr("重生复仇") == '"重生 生复 复仇"'


def test_match_expr_none_for_unsplittable_term():
    assert search_index.match_expr("剧") is None
    assert search_index.match_expr("*") is None
    assert search_index.match_expr("") is None


def test_match_expr_neutralizes_fts_operators():
    """整串被双引号包住，AND / OR / NEAR / * 都只是普通文字。"""
    for term in ["AND", "OR", "NOT", "NEAR(重生, 复仇)", '重生" OR "复仇', "重生*"]:
        expr = search_index.match_expr(term)
        assert expr is not None
        assert expr.startswith('"') and expr.endswith('"')
        assert expr.count('"') == 2, f"{term} 的表达式破了引号：{expr}"


def test_match_expr_operators_do_not_error_in_fts():
    """拼出来的表达式真能执行（不是语法错），只是搜不到东西。"""
    search_index.ensure(DB)
    for term in ["AND", "OR", "NOT", "NEAR(重生, 复仇)", "重生*"]:
        assert search_index.search(DB, term) == []


# ---------------------------------------------------------------------------
# 3. 索引构建
# ---------------------------------------------------------------------------

def test_build_writes_index_and_meta():
    path = search_index.ensure(DB)
    assert path.is_file()
    assert path.parent == search_index.cache_dir()

    con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        meta = dict(con.execute("SELECT k, v FROM meta"))
        n = con.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
    finally:
        con.close()
    assert meta["source"] == str(DB)
    assert int(meta["rows"]) == n
    assert n == 4, "样本库 4 部剧，每部一行"
    assert meta["source_mtime_ns"].isdigit()


def test_build_is_idempotent():
    first = search_index.ensure(DB)
    mtime = first.stat().st_mtime_ns
    second = search_index.ensure(DB)
    assert second == first
    assert second.stat().st_mtime_ns == mtime, "已有索引不该被重建"


def test_build_failure_leaves_no_partial_index(tmp_path):
    """半截索引比没有索引更危险（会被当成可用），所以先写 .tmp 再 replace。"""
    bad = tmp_path / "bad.db"
    sqlite3.connect(bad).close()          # 空库，没有 dramas 表

    with pytest.raises(sqlite3.Error):
        search_index.build(bad)

    assert not search_index.index_path(bad).exists()
    assert not list(search_index.cache_dir().glob("*.tmp"))


def test_prune_drops_old_versions(tmp_path):
    """版本化快照会不断产生新 key，旧索引必须清掉，否则缓存目录无限长。"""
    stale = search_index.cache_dir() / "search-1-1.db"
    stale.write_bytes(b"stale")
    other = tmp_path / "other.db"
    shutil.copyfile(DB, other)

    keep = search_index.build(other)

    assert keep.is_file()
    assert not stale.exists()
    assert [p.name for p in search_index.cache_dir().glob("search-*.db")] == [keep.name]


def test_prune_keeps_fresh_tmp_but_drops_stale(tmp_path):
    """建到一半进程被杀会留下 .tmp：放久了清掉，但正在写的那份不能动。"""
    d = search_index.cache_dir()
    fresh = d / "search-9-9.tmp"
    fresh.write_bytes(b"building")
    stale = d / "search-8-8.tmp"
    stale.write_bytes(b"crashed")
    old = time.time() - search_index._STALE_TMP_SECONDS - 60
    os.utime(stale, (old, old))

    other = tmp_path / "other.db"
    shutil.copyfile(DB, other)
    keep = search_index.build(other)

    assert keep.is_file()
    assert fresh.exists(), "正在建的 .tmp 被删了"
    assert not stale.exists()


def test_index_path_for_missing_source(tmp_path):
    """源库不在了也返回一个确定的名字，不抛异常（启动时库可能还没就位）。"""
    assert (search_index.index_path(tmp_path / "nope.db").name
            == f"search-v2-{search_index.MODE_FTS}-missing.db")


def test_index_path_changes_with_source_mtime(tmp_path):
    """源库一换（mtime 变），索引文件名就变 —— 天然失效，不需要失效逻辑。"""
    other = tmp_path / "other.db"
    shutil.copyfile(DB, other)
    a = search_index.index_path(other)
    st = other.stat()
    os.utime(other, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    b = search_index.index_path(other)
    assert a != b


# ---------------------------------------------------------------------------
# 4. 索引缺失时的行为
# ---------------------------------------------------------------------------

def test_attach_without_index_returns_false():
    _drop_index()
    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    try:
        assert search_index.attach(con, DB) is None
    finally:
        con.close()


def test_subquery_without_index_returns_none_and_asks_for_build(monkeypatch):
    _drop_index()
    asked: list[Path] = []
    monkeypatch.setattr(search_index, "kick_background", asked.append)

    assert search_index.subquery(DB) is None
    assert asked == [DB]


def test_attach_with_index_works():
    search_index.ensure(DB)
    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    try:
        assert search_index.attach(con, DB) == search_index.MODE_FTS
        rows = con.execute(
            "SELECT uid FROM fts.docs WHERE docs MATCH ?",
            (search_index.match_expr("测试"),)).fetchall()
    finally:
        con.close()
    assert {r[0] for r in rows} == {"xduanju:a1", "xduanju:a2", "huangguoai:b1"}


def test_subquery_with_index_returns_sql():
    search_index.ensure(DB)
    sql = search_index.subquery(DB)
    assert sql and "MATCH" in sql
    # 不带 schema 前缀（`fts.docs MATCH ?` 会报 no such column: fts.docs）
    assert sql.strip().endswith("WHERE docs MATCH ?")


def test_attach_with_broken_index_returns_false():
    """索引文件坏了（磁盘半截、被别的东西覆盖）就当没有，回落 LIKE 而不是 500。"""
    search_index.cache_dir().mkdir(parents=True, exist_ok=True)
    search_index.index_path(DB).write_bytes(b"not a database" * 100)

    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    try:
        assert search_index.attach(con, DB) is None
    finally:
        con.close()


def test_attach_survives_unwritable_cache_dir(tmp_path, monkeypatch):
    """缓存目录建不出来（只读安装、路径被文件占了）也要回落 LIKE，不能 500。

    索引是可选加速：这里一抛 OSError，每个带 q 的请求都会挂。
    """
    monkeypatch.setattr(search_index, "cache_dir", _REAL_CACHE_DIR)
    blocker = tmp_path / "blocked"
    blocker.write_text("我是个文件，不是目录", encoding="utf-8")
    monkeypatch.setattr(xdj_config, "data_dir", lambda: blocker)

    assert search_index.cache_dir() == blocker / "cache" / "search"
    assert search_index.is_ready(DB) is False

    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    try:
        assert search_index.attach(con, DB) is None
    finally:
        con.close()


def test_kick_background_swallows_build_error(monkeypatch):
    """建索引失败不影响功能（一直走 LIKE），线程里不能把异常抛出去。"""
    monkeypatch.setattr(search_index, "kick_background", _REAL_KICK)
    _drop_index()
    raised = threading.Event()

    def boom(p):
        raised.set()
        raise RuntimeError("磁盘满了")

    monkeypatch.setattr(search_index, "ensure", boom)
    search_index.kick_background(DB)
    assert raised.wait(5)
    for _ in range(500):
        if not search_index._BUILDING:
            break
        threading.Event().wait(0.01)
    assert not search_index._BUILDING, "_BUILDING 没清掉，之后再也不重建了"


def test_kick_background_skips_when_ready(monkeypatch):
    monkeypatch.setattr(search_index, "kick_background", _REAL_KICK)
    search_index.ensure(DB)
    called: list[int] = []
    real = search_index.ensure
    search_index.ensure = lambda p: called.append(1) or real(p)
    try:
        search_index.kick_background(DB)
    finally:
        search_index.ensure = real
    assert called == [], "索引已就绪还去后台重建，纯浪费 3 秒"


def test_kick_background_builds_once(monkeypatch):
    """缺索引时起一个后台线程；同一版本并发调用只起一个。"""
    monkeypatch.setattr(search_index, "kick_background", _REAL_KICK)
    _drop_index()
    started = threading.Event()
    release = threading.Event()
    calls: list[Path] = []

    def fake_ensure(p):
        calls.append(p)
        started.set()
        release.wait(5)          # 卡住线程，好让第二次 kick 落在「正在建」的窗口里
        return search_index.index_path(p)

    monkeypatch.setattr(search_index, "ensure", fake_ensure)
    search_index.kick_background(DB)
    assert started.wait(5), "后台线程没跑起来"
    search_index.kick_background(DB)      # 这次应该被 _BUILDING 挡住
    release.set()
    # 等线程收尾（finally 里才清 _BUILDING）
    for _ in range(500):
        if not search_index._BUILDING:
            break
        threading.Event().wait(0.01)
    assert calls == [DB]


# ---------------------------------------------------------------------------
# 5. tags 副本小表
# ---------------------------------------------------------------------------

def test_build_copies_tags_verbatim():
    """tagtext 里是**原样的** tags JSON 文本，不做分词——语义必须和原表一致。"""
    path = search_index.ensure(DB)
    con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        got = dict(con.execute("SELECT uid, tags FROM tagtext"))
    finally:
        con.close()

    src = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    try:
        want = {r[0]: r[1] or "" for r in
                src.execute("SELECT uid, tags FROM dramas")}
    finally:
        src.close()
    assert got == want


def test_tags_cond_shape():
    """两套写法参数个数都是 1，调用方不用分支传参。"""
    assert search_index.tags_cond(False) == "IFNULL(tags,'') LIKE ? ESCAPE '\\'"
    assert search_index.tags_cond(False, negate=True) == \
        "IFNULL(tags,'') NOT LIKE ? ESCAPE '\\'"
    assert "fts.tagtext" in search_index.tags_cond(True)
    assert search_index.tags_cond(True).startswith("uid IN")
    assert search_index.tags_cond(True, negate=True).startswith("uid NOT IN")


def test_tags_cond_on_small_table_matches_raw_column():
    """小表上的 LIKE 与原表上的 LIKE 命中完全相同（含屏蔽的 NOT LIKE）。"""
    search_index.ensure(DB)
    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    con.execute("ATTACH DATABASE ? AS fts",
                (f"file:{search_index.index_path(DB).as_posix()}?mode=ro",))
    try:
        for pattern in ['%"甜宠"%', '%"都市"%', '%"不存在"%']:
            raw = {r[0] for r in con.execute(
                "SELECT uid FROM dramas WHERE IFNULL(tags,'') LIKE ? ESCAPE '\\'",
                (pattern,))}
            small = {r[0] for r in con.execute(
                "SELECT uid FROM fts.tagtext WHERE tags LIKE ? ESCAPE '\\'",
                (pattern,))}
            assert small == raw, pattern

            raw_not = {r[0] for r in con.execute(
                "SELECT uid FROM dramas WHERE IFNULL(tags,'') NOT LIKE ? ESCAPE '\\'",
                (pattern,))}
            small_not = {r[0] for r in con.execute(
                "SELECT uid FROM fts.tagtext WHERE tags NOT LIKE ? ESCAPE '\\'",
                (pattern,))}
            assert small_not == raw_not, pattern
    finally:
        con.close()


# ---------------------------------------------------------------------------
# 6. 检索结果必须和 LIKE 一致
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("term", ["测试", "剧集", "简介", "试看", "剧集甲", "试看剧集"])
def test_search_matches_like(term):
    search_index.ensure(DB)
    assert set(search_index.search(DB, term)) == _like_hits(DB, term)
    assert _like_hits(DB, term), "样本库里该有命中，否则这条测试是空转"


def test_search_does_not_cross_field_boundary():
    """标题和简介是拼接后切片的，中间必须有分隔：否则「甲简」这种跨字段
    假片段会命中，而 LIKE 不会。"""
    search_index.ensure(DB)
    assert search_index.bigrams("测试剧集甲 简介甲").count("甲简") == 0
    assert search_index.search(DB, "甲简") == []
    assert _like_hits(DB, "甲简") == set()


def test_search_limit():
    search_index.ensure(DB)
    assert len(search_index.search(DB, "剧集", limit=2)) == 2


def test_search_returns_none_without_index():
    _drop_index()
    assert search_index.search(DB, "测试") is None


def test_search_returns_none_for_single_char():
    search_index.ensure(DB)
    assert search_index.search(DB, "剧") is None


# ---------------------------------------------------------------------------
# 7. 接口层：走不走 FTS，答案都一样
# ---------------------------------------------------------------------------

def test_q_results_identical_with_and_without_index():
    terms = ["测试", "剧集", "简介", "试看", "剧集甲", "试看剧集", "剧"]

    _drop_index()
    without = {t: _uids(q=t) for t in terms}
    assert without["测试"], "样本库里该有命中，否则这条测试是空转"

    search_index.ensure(DB)
    assert search_index.is_ready(DB)
    with_index = {t: _uids(q=t) for t in terms}

    for t in terms:
        assert with_index[t] == without[t], f"q={t} 建索引前后结果不同"


def test_q_uses_fts_when_index_ready(monkeypatch):
    search_index.ensure(DB)
    used: list = []
    real = search_index.attach

    def spy(con, db_path):
        ok = real(con, db_path)
        used.append(ok)
        return ok

    monkeypatch.setattr(search_index, "attach", spy)
    assert _uids(q="测试")
    assert used == [search_index.MODE_FTS], "索引就绪时不该回落 LIKE"


def test_q_falls_back_to_like_without_index(monkeypatch):
    _drop_index()
    used: list[bool] = []

    def fake_attach(con, db_path):
        used.append(False)
        return False

    monkeypatch.setattr(search_index, "attach", fake_attach)
    assert _uids(q="测试") == ["xduanju:a1", "xduanju:a2", "huangguoai:b1"]
    assert used == [False]


def test_q_tag_matches_though_tags_are_not_indexed():
    """标签不走 FTS，但搜索必须照样命中 —— 这是「不索引 tags」的前提。"""
    search_index.ensure(DB)
    assert search_index.search(DB, "甜宠") == [], "标签不该进 FTS 索引"
    assert _uids(q="甜宠") == ["xduanju:a1", "huangguoai:b1"]


def test_q_single_char_still_works():
    search_index.ensure(DB)
    assert search_index.match_expr("剧") is None
    assert len(_uids(q="剧")) == 4


def test_q_matches_edited_tag(tmp_stores):
    """人工加的标签库里没有，靠 `uid IN (命中列表)` 补上 —— 别被 FTS 分支吃掉。"""
    search_index.ensure(DB)
    (tmp_stores / "tag_edits.json").write_text(
        json.dumps({"xduanju:a2": ["重生"]}, ensure_ascii=False), encoding="utf-8")

    assert _uids(q="重生") == ["xduanju:a2"]
    assert search_index.search(DB, "重生") == []


def test_q_with_other_filters():
    """q 与 site 是 AND 关系，换到连接内部拼条件不能把它拼丢。"""
    search_index.ensure(DB)
    got = _uids(q="剧集", site="xduanju")
    assert got == ["xduanju:a1", "xduanju:a2"]
    assert list_dramas(q="剧集", site="xduanju")["total"] == 2
