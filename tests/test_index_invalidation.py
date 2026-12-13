# -*- coding: utf-8 -*-
"""换库之后搜索索引必须作废。

索引文件名是 `search-v2-<mode>-<mtime_ns>-<size>.db`——版本键只有「时间戳 + 大小」。
换库时如果用 `shutil.copy2`（保留源库时间戳），而新旧库**大小恰好相同**，key
就一模一样，索引不会重建：搜索和标签筛选会静默停在旧库上，不报错、不提示。
这类 bug 比报错难查得多——用户只会觉得"我明明换了数据，搜出来的还是旧的"。

两道防线，这里逐条测：

1. 换库的三条路径（投递箱全量、增量、`import_site_data`）都改用 `copyfile`，
   换上去的库 mtime 一定是「现在」
2. 换库后显式 `search_index.drop_all()`，索引立刻作废、下次请求重建
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
from pathlib import Path

import pytest

import inbox
import search_index
from test_inbox_full import _full_pkg, _sha, fresh  # noqa: F401

pytestmark = pytest.mark.usefixtures("fresh")


# ---------------------------------------------------------------------------
# drop_all
# ---------------------------------------------------------------------------

def test_drop_all_removes_every_index():
    d = search_index.cache_dir()
    for name in ("search-v2-fts-1-2.db", "search-v2-tags-3-4.db",
                 "search-v2-fts-5-6.tmp"):
        (d / name).write_bytes(b"x")

    assert search_index.drop_all() == 3
    assert not list(d.glob("search-*"))


def test_drop_all_survives_locked_file(monkeypatch):
    """删不掉的（Windows 上有读句柄正 attach 着）不能抛——调用方在换库流程里。"""
    (search_index.cache_dir() / "search-v2-fts-1-2.db").write_bytes(b"x")

    def boom(self, *a, **k):
        raise PermissionError(13, "拒绝访问", str(self))

    monkeypatch.setattr(Path, "unlink", boom)
    assert search_index.drop_all() == 0


# ---------------------------------------------------------------------------
# 换库即作废
# ---------------------------------------------------------------------------

def test_full_pkg_drops_index(fresh):
    _full_pkg(fresh["box"], ["甲", "乙", "丙", "丁"])
    assert inbox.scan()["applied"]

    idx = search_index.ensure(fresh["db"])
    assert idx.is_file()

    _full_pkg(fresh["box"], ["戊", "乙", "丙", "丁"],
              name="package-20261213-seq2", seq=2)
    assert inbox.scan()["applied"]
    assert not idx.exists(), "换库后旧索引必须删掉，不能等 mtime 自己变"


def test_same_size_same_mtime_still_changes_key(fresh):
    """新库大小、时间戳都和旧库一样时，换完 key 也必须变。

    这个组合是 `_key` 唯一会撞车的形状。投递箱全量路径本来还有个隐含保险——
    换库前会在新库上做 v1→v2 迁移和 `applied_batches` 记账，写入会刷新 mtime；
    但那是「碰巧」，不是契约。改成 `copyfile` 之后 mtime 天然是「现在」，不依赖
    后面有没有写。

    第二版直接从当前库复制再改一个同长度的标题，这样结构和大小天然一致，
    正是"爬虫侧改了一部剧、打包交付"的真实形态。
    """
    _full_pkg(fresh["box"], ["甲", "乙", "丙", "丁"])
    assert inbox.scan()["applied"]

    db = fresh["db"]
    before = search_index._key(db)
    size = db.stat().st_size

    pkg2 = fresh["box"] / "package-20261213-seq2"
    pkg2.mkdir()
    src = pkg2 / "dramas.db"
    shutil.copyfile(db, src)
    con = sqlite3.connect(src)
    try:
        con.execute("UPDATE dramas SET title='戊' WHERE uid='demo:1'")
        con.commit()
        counts = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in ("dramas", "episodes", "related", "merge_log")}
    finally:
        con.close()
    (pkg2 / "manifest.json").write_text(json.dumps({
        "schema_version": "2", "imported_at": "2026-12-13T01:00:00+08:00",
        "db_sha256": _sha(src), "counts": counts,
        "tables": ["dramas", "episodes", "related", "merge_log"],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    (pkg2 / "seq.txt").write_text("2", encoding="utf-8")

    assert src.stat().st_size == size, "前提没造出来：两个库大小应当相同"
    st = db.stat()
    os.utime(src, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert search_index._key(src) == before, "前提没造出来：换库前 key 应当完全相同"

    assert inbox.scan()["applied"]
    assert search_index._key(db) != before, (
        "换库后 key 没变——copyfile 没生效，索引会继续用旧库的内容")
    assert not list(search_index.cache_dir().glob("search-*.db"))


def test_copy2_keeps_mtime_copyfile_does_not(tmp_path):
    """为什么三个换库路径都要用 `copyfile`：`copy2` 会把旧时间戳带过去。

    `import_site_data` 那条路径复制完**不写库**、直接 rename 成 active，
    所以它没有"后续写入刷新 mtime"这层保险，`copy2` 会真的把 key 撞上。
    投递箱和增量路径后面要迁移/合并，碰巧会刷新 mtime——但那是碰巧。
    """
    src = tmp_path / "a.db"
    dst = tmp_path / "b.db"
    con = sqlite3.connect(src)
    try:
        con.execute("CREATE TABLE t (a)")
        con.commit()
    finally:
        con.close()
    old = 1_700_000_000_000_000_000
    os.utime(src, ns=(old, old))

    shutil.copy2(src, dst)
    assert dst.stat().st_mtime_ns == old

    dst.unlink()
    shutil.copyfile(src, dst)
    assert dst.stat().st_mtime_ns != old
