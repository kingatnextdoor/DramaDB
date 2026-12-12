# -*- coding: utf-8 -*-
"""历史列 channels / drama_channels 的「已删除」守卫。

背景：channels 是爬虫早期给「黄果频道结构」预留的字段，实测真实库 38,957 行
全是 `'[]'`，配套的 drama_channels 表 0 行，前端从来没读过——一条完整的死链路。
2026-12 决定删掉，但**爬虫侧没动，输入库里这两样还在**，所以这里守的是：

1. 老库带着 channels 列进来，接口响应里不能出现这个键（不能是 `[]`，也不能是
   原始字符串 `'[]'`——只从 `json.loads` 的元组里摘掉会退化成后者）；
2. 本站自己产出的东西（示例包）不再有这两样；
3. 导出器的 DDL 与已提交的示例库结构一致：改了导出器却忘记重新生成示例包，这里会红。
"""
import sqlite3
import sys
import tempfile
from pathlib import Path

import pytest

import api
import db as dbmod
import hidden_tags as tagblock
import tag_edits as tagedits
from conftest import SAMPLE_DB as DB

ROOT = Path(__file__).resolve().parent.parent
DEMO_DB = ROOT / "demo_package" / "dramas.db"

pytestmark = pytest.mark.usefixtures("sample_catalog")


@pytest.fixture
def tmp_stores(tmp_path, monkeypatch):
    monkeypatch.setattr(tagedits, "DEFAULT_PATH", tmp_path / "tag_edits.json")
    monkeypatch.setattr(tagblock, "DEFAULT_PATH", tmp_path / "hidden_tags.json")
    dbmod.invalidate_tags_cache()
    yield
    dbmod.invalidate_tags_cache()


def list_dramas(**kw):
    """直接调端点函数时 Query 默认值不生效，显式给全参数。"""
    d = dict(page=1, page_size=100, site=None, q=None, has_detail=None,
             fav=None, only=None, sort="views", order="desc")
    d.update(kw)
    return api.list_dramas(**d)


# ---------------------------------------------------------------------------
# 1. 输入库还带着 channels，接口不能带出去
# ---------------------------------------------------------------------------

def test_row_to_drama_drops_channels():
    """老库的行里有 channels，转出来不能有这个键。"""
    row = {
        "uid": "legacy:1", "title": "老剧", "tags": '["都市"]',
        "channels": "[]", "has_detail": 1, "site_extras": "{}",
    }
    d = dbmod.row_to_drama(row, edits={})
    assert "channels" not in d
    assert d["tags"] == ["都市"], "tags 的 JSON 解析不能被顺手删掉"


def test_row_to_drama_drops_non_empty_channels():
    """就算哪天爬虫真填了频道，本站也不透传（不显示的东西不该出现在响应里）。"""
    row = {
        "uid": "legacy:2", "title": "老剧", "tags": "[]",
        "channels": '["推荐", "精选"]', "has_detail": 0, "site_extras": None,
    }
    assert "channels" not in dbmod.row_to_drama(row, edits={})


def test_list_response_has_no_channels(tmp_stores):
    items = list_dramas()["items"]
    assert items
    for it in items:
        assert "channels" not in it, f"{it['uid']} 的响应里还有 channels"


def test_detail_response_has_no_channels(tmp_stores):
    uid = list_dramas(page_size=1)["items"][0]["uid"]
    assert "channels" not in api.get_drama(uid)


def test_apply_delta_does_not_write_channels():
    """跨机增量写入的列清单里不该再有 channels。"""
    import apply_delta

    assert "channels" not in apply_delta.DRAMA_COLS


# ---------------------------------------------------------------------------
# 2. 示例包不再有这两样
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not DEMO_DB.is_file(), reason="示例包未生成")
def test_demo_package_has_no_channels():
    con = sqlite3.connect(f"file:{DEMO_DB.as_posix()}?mode=ro", uri=True)
    try:
        cols = [r[1] for r in con.execute("PRAGMA table_info(dramas)")]
        tables = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")]
        assert "channels" not in cols, "示例包的 dramas 表还有 channels 列"
        assert "drama_channels" not in tables, "示例包还有 drama_channels 表"
        assert con.execute("SELECT COUNT(*) FROM dramas").fetchone()[0] > 0
    finally:
        con.close()


# ---------------------------------------------------------------------------
# 3. 导出器与示例包结构一致
# ---------------------------------------------------------------------------

def _exporter_ddl() -> str:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "_export_demo_package", ROOT / "tools" / "export_demo_package.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.DDL


def _schema_of(path: Path) -> tuple[list[str], list[str]]:
    con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        cols = [r[1] for r in con.execute("PRAGMA table_info(dramas)")]
        tables = sorted(r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"))
    finally:
        con.close()
    return cols, tables


@pytest.mark.skipif(not DEMO_DB.is_file(), reason="示例包未生成")
def test_exporter_ddl_matches_demo_package():
    """导出器的 DDL 必须和已提交的示例库结构一致。

    改了 DDL 却没重新生成示例包时，这份文件会和导出器悄悄分叉：下次谁跑一次
    导出，仓库里就多出一堆无关 diff，或者反过来——示例包缺了新增的列。
    """
    tmp = Path(tempfile.mkdtemp()) / "ddl.db"
    con = sqlite3.connect(tmp)
    try:
        con.executescript(_exporter_ddl())
    finally:
        con.close()

    assert _schema_of(tmp) == _schema_of(DEMO_DB)
