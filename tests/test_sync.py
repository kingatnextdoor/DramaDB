# -*- coding: utf-8 -*-
"""热同步（sync.py）不改动增量状态。

`sync.py` 只换剧库与 manifest，但 manifest 里可能带着跨机增量的
`applied_seq` / `adopted_at`。重建时若丢掉它们，下一批增量会被判“跳批”。
"""
from __future__ import annotations

import json
import shutil
import sqlite3

import sync
from conftest import SAMPLE_DB


def _add_row(db, uid: str) -> None:
    """改一行，让 db_sha256 变化（否则 sync 判定“数据未变”直接跳过）。"""
    con = sqlite3.connect(db)
    try:
        con.execute(
            "INSERT INTO dramas (uid, site, title, episode_count)"
            " VALUES (?, 'xduanju', '同步测试剧', 1)", (uid,))
        con.commit()
    finally:
        con.close()


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_sync_preserves_applied_seq(tmp_path, monkeypatch):
    data = tmp_path / "data"
    active = data / "catalog" / "active"
    active.mkdir(parents=True)
    monkeypatch.setenv("XDJ_SITE_DATA_DIR", str(data))

    pkg = tmp_path / "pkg"
    pkg.mkdir()
    shutil.copy2(SAMPLE_DB, pkg / "dramas.db")

    sync.sync(pkg)                                  # 首次：生成 manifest
    manifest = _read(active / "manifest.json")
    manifest["applied_seq"] = 7
    manifest["adopted_at"] = "2026-12-12T00:00:00+08:00"
    (active / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    _add_row(pkg / "dramas.db", "xduanju:sync-new")
    result = sync.sync(pkg)
    assert result["changed"] is True

    after = _read(active / "manifest.json")
    assert after["applied_seq"] == 7
    assert after["adopted_at"] == "2026-12-12T00:00:00+08:00"
    assert after["db_sha256"] == result["sha256"]
    assert after["counts"]["dramas"] == result["counts"]["dramas"]


def test_sync_without_incremental_state_stays_clean(tmp_path, monkeypatch):
    """没用过增量的站点，manifest 里不会凭空多出 applied_seq。"""
    data = tmp_path / "data"
    active = data / "catalog" / "active"
    active.mkdir(parents=True)
    monkeypatch.setenv("XDJ_SITE_DATA_DIR", str(data))

    pkg = tmp_path / "pkg"
    pkg.mkdir()
    shutil.copy2(SAMPLE_DB, pkg / "dramas.db")

    sync.sync(pkg)
    assert "applied_seq" not in _read(active / "manifest.json")
