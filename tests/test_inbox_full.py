# -*- coding: utf-8 -*-
"""全量包走投递箱：换库但不 rename 目录，所以站点不用停。

`import_site_data.py` 的做法是 active→previous、version→active 两次目录改名，
Windows 下目录里有打开的文件就失败，这是"导入前请停止服务"的由来。这里改成
只换 `dramas.db` 一个文件（tmp + os.replace），和增量同一条路。
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import zipfile
from pathlib import Path

import pytest

import inbox
import xdj_config
from test_apply_delta import SCHEMA, _insert_drama, env  # noqa: F401


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    """一个还没有剧库的数据根——模拟"解压到 data 目录，还没导入"。"""
    active = tmp_path / "catalog" / "active"
    active.mkdir(parents=True)
    covers = active / "covers"
    covers.mkdir()
    monkeypatch.setattr(xdj_config, "db_path", lambda: active / "dramas.db")
    monkeypatch.setattr(xdj_config, "covers_dir", lambda: covers)
    monkeypatch.setattr(xdj_config, "manifest_path", lambda: active / "manifest.json")
    monkeypatch.setattr(xdj_config, "active_dir", lambda: active)
    monkeypatch.setattr(xdj_config, "data_dir", lambda: tmp_path)
    monkeypatch.delenv(inbox.ENV_INTERVAL, raising=False)
    box = tmp_path / "inbox"
    box.mkdir()
    return {"db": active / "dramas.db", "covers": covers, "active": active,
            "manifest": active / "manifest.json", "root": tmp_path, "box": box}


@pytest.fixture
def box(env, monkeypatch):
    """env 只接管了库路径，投递箱走 data_dir，得单独指过去。"""
    monkeypatch.setattr(xdj_config, "data_dir", lambda: env["root"])
    monkeypatch.delenv(inbox.ENV_INTERVAL, raising=False)
    b = env["root"] / "inbox"
    b.mkdir(exist_ok=True)
    return b


# ---------------------------------------------------------------------------
# 造包

def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_db(path: Path, titles, *, version: str | None = None) -> None:
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    if version:
        con.execute("CREATE TABLE schema_version (version TEXT)")
        con.execute("INSERT INTO schema_version VALUES (?)", (version,))
    for i, t in enumerate(titles, 1):
        _insert_drama(con, f"demo:{i}", t)
    con.commit()
    con.close()


def _full_pkg(root: Path, titles, *, name="package-20261212-seq1", seq=1,
              version=None, sha=None, kind=None) -> Path:
    """按交付包的结构造一个全量包（dramas.db + manifest.json + seq.txt）。"""
    pkg = root / name
    pkg.mkdir(parents=True)
    db = pkg / "dramas.db"
    _make_db(db, titles, version=version)
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        counts = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in ("dramas", "episodes", "related", "merge_log")}
    finally:
        con.close()
    man = {"schema_version": version or "1",
           "imported_at": "2026-12-13T00:00:00+08:00",
           "db_sha256": sha or _sha(db), "counts": counts,
           "tables": ["dramas", "episodes", "related", "merge_log"]}
    if kind:
        man["kind"] = kind
    (pkg / "manifest.json").write_text(
        json.dumps(man, ensure_ascii=False, indent=2), encoding="utf-8")
    if seq is not None:
        (pkg / "seq.txt").write_text(str(seq), encoding="utf-8")
    return pkg


def _count(db: Path, table="dramas") -> int:
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        return con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        con.close()


# ---------------------------------------------------------------------------
# 首次安装

def test_installs_into_empty_data_dir(fresh):
    """首次：解压到 data 目录、双击启动，库自己就有了。"""
    _full_pkg(fresh["box"], ["甲", "乙", "丙", "丁", "戊"])

    result = inbox.scan()

    assert result["applied"], result
    assert fresh["db"].is_file()
    assert _count(fresh["db"]) == 5
    man = json.loads(fresh["manifest"].read_text(encoding="utf-8"))
    assert man["counts"]["dramas"] == 5
    assert man["applied_seq"] == 1
    assert man["applied_batch"] == "package-20261212-seq1"
    assert man["source"] == "inbox"


def test_creates_missing_active_dir(tmp_path, monkeypatch):
    """连 catalog/active 都不存在时也要装得上（用户可能整个删了）。"""
    monkeypatch.setattr(xdj_config, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(xdj_config, "active_dir", lambda: tmp_path / "catalog" / "active")
    monkeypatch.setattr(xdj_config, "db_path",
                        lambda: tmp_path / "catalog" / "active" / "dramas.db")
    monkeypatch.setattr(xdj_config, "covers_dir",
                        lambda: tmp_path / "catalog" / "active" / "covers")
    monkeypatch.setattr(xdj_config, "manifest_path",
                        lambda: tmp_path / "catalog" / "active" / "manifest.json")
    monkeypatch.delenv(inbox.ENV_INTERVAL, raising=False)
    box = tmp_path / "inbox"
    box.mkdir()
    _full_pkg(box, ["甲", "乙"])

    result = inbox.scan()

    assert result["applied"], result
    assert _count(tmp_path / "catalog" / "active" / "dramas.db") == 2


def test_manifest_records_schema_v2_after_migration(fresh):
    """包里的库是 v1，换上去之后就地补了列，manifest 不能再写 1。"""
    _full_pkg(fresh["box"], ["甲", "乙"])

    inbox.scan()

    man = json.loads(fresh["manifest"].read_text(encoding="utf-8"))
    assert man["schema_version"] == "2"
    assert man["db_sha256"] == _sha(fresh["db"]), "manifest 里的校验和要指回新库"


# ---------------------------------------------------------------------------
# 覆盖已有库

def test_replaces_existing_db_and_keeps_backup(env, box):
    """覆盖已有库时留一份 .bak，坏了能直接换回来。"""
    assert _count(env["db"]) == 3
    _full_pkg(box, ["新甲", "新乙", "新丙", "新丁", "新戊"])

    result = inbox.scan()

    assert result["applied"], result
    assert _count(env["db"]) == 5
    bak = env["db"].with_name(env["db"].name + ".bak")
    assert bak.is_file(), "覆盖前必须留回退点"
    assert _count(bak) == 3, "备份的应该是旧库"


def test_full_apply_does_not_create_versions_dir(env, box):
    """不停站的关键：不 rename 目录，所以也不该产生 versions/ 快照。"""
    _full_pkg(box, ["甲", "乙", "丙", "丁"])

    inbox.scan()

    assert not (env["root"] / "catalog" / "versions").exists()
    assert not (env["root"] / "catalog" / "previous").exists()


def test_migrates_v1_package_db_to_v2(env, box):
    """交付包里的库是 v1（没有 rev），应用后就地补上。"""
    _full_pkg(box, ["甲", "乙", "丙", "丁"])

    inbox.scan()

    con = sqlite3.connect(f"file:{env['db'].as_posix()}?mode=ro", uri=True)
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(dramas)")}
        assert "rev" in cols
        assert con.execute("SELECT COUNT(*) FROM graves").fetchone()[0] == 0
        batches = con.execute(
            "SELECT batch, seq FROM applied_batches").fetchall()
    finally:
        con.close()
    assert batches == [("package-20261212-seq1", 1)], \
        "换基线后旧批次记录必须清掉，只留本包"


# ---------------------------------------------------------------------------
# 拒绝

def test_checksum_mismatch_rejected(env, box):
    """manifest 里的 db_sha256 对不上就不许覆盖。"""
    _full_pkg(box, ["甲", "乙", "丙"], sha="0" * 64)

    result = inbox.scan()

    assert result["failed"] and "校验和不符" in result["failed"][0]["error"]
    assert _count(env["db"]) == 3, "拒绝时不能动现有库"
    assert (box / "failed" / "package-20261212-seq1.log").is_file()


def test_unsupported_schema_rejected(env, box):
    """库里写着不认识的 schema 版本，直接拒，不做兼容猜测。"""
    _full_pkg(box, ["甲", "乙", "丙"], version="9")

    result = inbox.scan()

    assert result["failed"] and "只支持" in result["failed"][0]["error"]
    assert _count(env["db"]) == 3


def test_empty_package_rejected(env, box):
    """一部剧都没有的包，不能拿来把库清空。"""
    _full_pkg(box, [])

    result = inbox.scan()

    assert result["failed"] and "一部剧都没有" in result["failed"][0]["error"]
    assert _count(env["db"]) == 3


def test_package_without_db_or_kind_rejected(env, box):
    """既没 kind 也没 dramas.db，认不出来，别猜。"""
    pkg = box / "whatever"
    pkg.mkdir()
    (pkg / "manifest.json").write_text(
        json.dumps({"schema_version": "2"}), encoding="utf-8")

    result = inbox.scan()

    assert result["failed"] and "认不出" in result["failed"][0]["error"]
    assert _count(env["db"]) == 3


# ---------------------------------------------------------------------------
# 幂等与兼容

def test_same_package_not_reapplied(env, box):
    """同一个全量包重复投递不该再抄一遍 248 MB。"""
    pkg = _full_pkg(box, ["甲", "乙", "丙", "丁"])

    assert inbox.scan()["applied"]
    assert _count(env["db"]) == 4

    # 模拟用户把包又丢了一次
    shutil.copytree(box / "done" / pkg.name, box / pkg.name)
    again = inbox.scan()

    assert again["applied"] == [], "重复包不该再应用"
    assert again["failed"] == [], "重复投递不算失败"
    assert again["skipped"] and "已应用过" in again["skipped"][0]["reason"]
    assert again["skipped"][0]["applied_seq"] == 1, "跳过时批次号不能丢"
    assert _count(env["db"]) == 4
    log = (box / "done" / f"{pkg.name}.log").read_text(encoding="utf-8")
    assert "SKIP" in log


def test_legacy_delivery_layout_is_treated_as_full(env, box):
    """老的交付包（manifest 里没有 kind）也要能直接投递，不用重做。"""
    _full_pkg(box, ["甲", "乙", "丙", "丁", "戊", "己"], seq=7)

    result = inbox.scan()

    assert result["applied"], result
    man = json.loads(env["manifest"].read_text(encoding="utf-8"))
    assert man["applied_seq"] == 7, "seq.txt 里的批次号要带上"
    assert _count(env["db"]) == 6


def test_explicit_full_kind_works(env, box):
    """新包带 kind=full 时走同一条路。"""
    _full_pkg(box, ["甲", "乙"], kind="full", seq=3)

    result = inbox.scan()

    assert result["applied"], result
    assert result["applied"][0]["applied_seq"] == 3
    assert _count(env["db"]) == 2


def test_zip_full_package_works(env, box):
    """整包是 zip 也要能装（用户拿到的就是压缩包）。"""
    pkg = _full_pkg(env["root"], ["甲", "乙", "丙", "丁"])
    with zipfile.ZipFile(box / "package.zip", "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(pkg.rglob("*")):
            if p.is_file():
                zf.write(p, f"{pkg.name}/{p.relative_to(pkg).as_posix()}")

    result = inbox.scan()

    assert result["applied"], result
    assert _count(env["db"]) == 4
    assert (box / "done" / "package.zip").is_file()


def test_status_reports_after_full_apply(fresh):
    """/api/data-status 要能看到全量包装完的批次号。"""
    _full_pkg(fresh["box"], ["甲", "乙", "丙"])

    inbox.scan()
    st = inbox.status()

    assert st["database"]["exists"] is True
    assert st["database"]["dramas"] == 3
    assert st["database"]["applied_seq"] == 1
    assert st["database"]["applied_batch"] == "package-20261212-seq1"
    assert st["inbox"]["pending"] == []
