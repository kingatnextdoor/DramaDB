# -*- coding: utf-8 -*-
"""投递箱（`inbox.py`）：扫描、解压、按序应用、归档。

这里测的是「编排」——找包、认格式、失败归类、归档位置。真正的合并逻辑在
`test_apply_delta.py`，两边不重复测同一件事。
"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

import inbox
import xdj_config
from test_apply_delta import _drama_row, _pkg, env  # noqa: F401  复用批次包构造器


@pytest.fixture
def box(tmp_path, monkeypatch):
    """把 data 根指到 tmp，投递箱就是 tmp/inbox。"""
    monkeypatch.setattr(xdj_config, "data_dir", lambda: tmp_path)
    monkeypatch.delenv(inbox.ENV_INTERVAL, raising=False)
    return tmp_path / "inbox"


def _zip_pkg(pkg: Path, dest: Path) -> Path:
    """把批次目录打成 zip，模拟用户从聊天工具收到的压缩包。"""
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(pkg.rglob("*")):
            if p.is_file():
                zf.write(p, f"{pkg.name}/{p.relative_to(pkg).as_posix()}")
    return dest


# ---------------------------------------------------------------------------

def test_no_inbox_dir_is_noop(box):
    """没有投递箱目录不该报错，也不该顺手建一个空的。"""
    result = inbox.scan()
    assert result["applied"] == []
    assert result["failed"] == []
    assert not box.exists(), "扫描不该创建目录（启动时每个站都建一个空文件夹没意义）"


def test_zip_delta_is_applied_and_archived(env, box):  # noqa: F811
    """最常见的路径：收到 zip → 丢进 inbox → 自动应用 → 归档。"""
    pkg = _pkg(env["root"], 2, 1, upserts=[("add", _drama_row("demo:4", "剧四"))])
    box.mkdir(parents=True)
    _zip_pkg(pkg, box / "delta-000002.zip")

    result = inbox.scan()

    assert result["applied"], result
    assert result["applied"][0]["applied_seq"] == 2
    assert not (box / "delta-000002.zip").exists(), "处理完的包要从 inbox 挪走"
    assert (box / "done" / "delta-000002.zip").exists()
    log = (box / "done" / "delta-000002.zip.log").read_text(encoding="utf-8")
    assert "OK" in log and "applied_seq=2" in log
    assert not (box / ".work").exists() or not list((box / ".work").iterdir())


def test_unzipped_dir_also_works(env, box):  # noqa: F811
    """用户直接解压好再丢进来，也该认。"""
    _pkg(env["root"], 2, 1, upserts=[("add", _drama_row("demo:4", "剧四"))])
    box.mkdir(parents=True)
    import shutil
    shutil.move(str(env["root"] / "delta-000002"), str(box / "delta-000002"))

    result = inbox.scan()
    assert result["applied"] and result["applied"][0]["applied_seq"] == 2
    assert (box / "done" / "delta-000002").is_dir()


def test_gap_stays_in_inbox_for_retry(env, box):  # noqa: F811
    """跳批不是失败：包留在原地，缺的那批到了自动重试。

    这是这套设计的关键行为——用户可能一次丢进来好几个包，顺序不一定对。
    如果跳批就挪进 failed/，用户得手工搬回来，等于又回到"要懂原理"。
    """
    _pkg(env["root"], 3, 2, upserts=[("add", _drama_row("demo:9", "剧九"))])
    box.mkdir(parents=True)
    import shutil
    shutil.move(str(env["root"] / "delta-000003"), str(box / "delta-000003"))

    result = inbox.scan()

    assert result["pending"] and "批次不连续" in result["pending"][0]["reason"]
    assert (box / "delta-000003").is_dir(), "跳批的包必须留在 inbox 里等下一轮"
    assert not (box / "failed").exists() or not list((box / "failed").iterdir())
    assert "批次不连续" in inbox.status()["inbox"]["last_error"]


def test_full_package_without_db_is_refused(env, box):  # noqa: F811
    """声明了全量却没有 dramas.db：要说清楚缺什么，不能当成空包应用。"""
    pkg = box / "package-20261212-seq1"
    pkg.mkdir(parents=True)
    (pkg / "manifest.json").write_text(json.dumps({"kind": "full", "seq": 1}),
                                       encoding="utf-8")

    result = inbox.scan()

    assert result["failed"], result
    assert "没有 dramas.db" in result["failed"][0]["error"]
    assert (box / "failed" / "package-20261212-seq1").is_dir()


def test_zip_path_traversal_rejected(env, box):  # noqa: F811
    """zip 里的 `../` 能写到数据根外面，必须挡在解压之前。"""
    box.mkdir(parents=True)
    with zipfile.ZipFile(box / "evil.zip", "w") as zf:
        zf.writestr("../../app/api.py", "pwned")
        zf.writestr("delta-000002/manifest.json", "{}")

    result = inbox.scan()

    assert result["failed"]
    assert "越界路径" in result["failed"][0]["error"]
    assert not (env["root"].parent / "app").exists(), "绝不能真的写出去"


def test_broken_zip_reported(env, box):  # noqa: F811
    box.mkdir(parents=True)
    (box / "delta-000002.zip").write_bytes(b"not a zip at all")

    result = inbox.scan()
    assert result["failed"] and "压缩包损坏" in result["failed"][0]["error"]


def test_scan_twice_does_not_reapply(env, box):  # noqa: F811
    pkg = _pkg(env["root"], 2, 1, upserts=[("add", _drama_row("demo:4", "剧四"))])
    box.mkdir(parents=True)
    _zip_pkg(pkg, box / "delta-000002.zip")

    assert inbox.scan()["applied"]
    second = inbox.scan()
    assert second["applied"] == [] and second["failed"] == []
    assert inbox.status()["database"]["applied_seq"] == 2


def test_status_shape(env, box):  # noqa: F811
    box.mkdir(parents=True)
    (box / "delta-000002.zip").write_bytes(b"placeholder")

    s = inbox.status()

    assert set(s) == {"database", "inbox"}
    assert s["database"]["applied_seq"] == 1
    assert s["database"]["dramas"] == 3
    assert s["database"]["exists"] is True
    assert s["inbox"]["dir"] == str(box)
    assert s["inbox"]["pending"] == ["delta-000002.zip"]
    assert s["inbox"]["enabled"] is True


def test_interval_env(monkeypatch):
    monkeypatch.delenv(inbox.ENV_INTERVAL, raising=False)
    assert inbox.interval() == 60.0
    monkeypatch.setenv(inbox.ENV_INTERVAL, "0")
    assert inbox.interval() == 0.0
    monkeypatch.setenv(inbox.ENV_INTERVAL, "abc")
    assert inbox.interval() == 60.0
