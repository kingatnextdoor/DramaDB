# -*- coding: utf-8 -*-
"""schema v2 的行级版本语义：顺序不再重要。

v1 靠「批次号必须连续」保证正确；v2 改成每行带 `rev`，逐行比较。这里锁住
四件事：旧包不覆盖新内容、重复投递幂等、下架不会被旧包复活、v1 库能就地升级。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

import apply_delta
import xdj_config
from test_apply_delta import _drama_row, env  # noqa: F401  复用 v1 库与样本行


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _pkg2(root: Path, seq: int, base_seq: int, rows, *,
          episodes=(), related=()) -> Path:
    """造一个 schema v2 批次包。rows 里每项要自带 rev。"""
    pkg = root / f"delta-{seq:06d}"
    pkg.mkdir(parents=True)

    lines = []
    for r in rows:
        item = {"op": r["op"], "uid": r["uid"], "rev": r["rev"]}
        if r["op"] != "del":
            item["row"] = r["row"]
        lines.append(json.dumps(item, ensure_ascii=False))
    (pkg / "dramas.jsonl").write_text(
        "\n".join(lines) + ("\n" if lines else ""), encoding="utf-8", newline="\n")
    (pkg / "episodes.jsonl").write_text(
        "\n".join(json.dumps(e, ensure_ascii=False) for e in episodes)
        + ("\n" if episodes else ""), encoding="utf-8", newline="\n")
    (pkg / "related.jsonl").write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in related)
        + ("\n" if related else ""), encoding="utf-8", newline="\n")

    files = {p.relative_to(pkg).as_posix(): {"bytes": p.stat().st_size,
             "sha256": _sha(p)} for p in sorted(pkg.rglob("*")) if p.is_file()}
    (pkg / "manifest.json").write_text(json.dumps({
        "schema_version": "2", "kind": "delta", "seq": seq, "base_seq": base_seq,
        "counts": {"add": sum(1 for r in rows if r["op"] == "add"),
                   "update": sum(1 for r in rows if r["op"] == "update"),
                   "del": sum(1 for r in rows if r["op"] == "del"),
                   "episodes": len(episodes), "related": len(related),
                   "covers": 0},
        "files": files, "total_bytes": sum(f["bytes"] for f in files.values()),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return pkg


def _title(db: Path, uid: str) -> str | None:
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        row = con.execute("SELECT title FROM dramas WHERE uid=?", (uid,)).fetchone()
        return row[0] if row else None
    finally:
        con.close()


def _rows(db: Path, sql: str, args=()) -> list:
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


# ---------------------------------------------------------------------------

def test_v2_package_migrates_v1_db_in_place(env):
    """v1 的库第一次收到 v2 包，就地补列补表，不需要重装。"""
    cols = {r[1] for r in _rows(env["db"], "PRAGMA table_info(dramas)")}
    assert "rev" not in cols, "前提：fixture 给的是 v1 库"

    _pkg2(env["root"], 2, 1, [
        {"op": "update", "uid": "demo:1", "rev": 2,
         "row": _drama_row("demo:1", "剧一改")}])
    r = apply_delta.apply(env["root"] / "delta-000002")

    assert r["changed"] is True
    cols = {x[1] for x in _rows(env["db"], "PRAGMA table_info(dramas)")}
    assert "rev" in cols
    assert _rows(env["db"], "SELECT COUNT(*) FROM graves")[0][0] == 0
    assert _rows(env["db"], "SELECT batch FROM applied_batches") == [("delta-000002",)]
    assert _title(env["db"], "demo:1") == "剧一改"
    assert _rows(env["db"], "SELECT rev FROM dramas WHERE uid='demo:1'")[0][0] == 2


def test_older_rev_is_ignored(env):
    """旧包后到：rev 更小，整行跳过，不覆盖新内容。"""
    _pkg2(env["root"], 2, 1, [
        {"op": "update", "uid": "demo:1", "rev": 5,
         "row": _drama_row("demo:1", "第五版")}])
    apply_delta.apply(env["root"] / "delta-000002")

    _pkg2(env["root"], 3, 2, [
        {"op": "update", "uid": "demo:1", "rev": 3,
         "row": _drama_row("demo:1", "第三版")}])
    r = apply_delta.apply(env["root"] / "delta-000003")

    assert r["changed"] is True
    assert r["skipped"] == 1
    assert _title(env["db"], "demo:1") == "第五版", "旧包不能把新内容盖回去"
    assert _rows(env["db"], "SELECT rev FROM dramas WHERE uid='demo:1'")[0][0] == 5


def test_skipped_drama_does_not_touch_its_episodes(env):
    """跳过的剧，连它的 episodes 也不能动——否则会出现"标题旧、集数新"。"""
    _pkg2(env["root"], 2, 1, [
        {"op": "update", "uid": "demo:1", "rev": 5,
         "row": _drama_row("demo:1", "第五版", episodes=4)},
    ], episodes=[{"uid": "demo:1", "site": "demo", "seq": i, "label": f"第{i}集",
                  "title": "", "src": "", "duration_text": "",
                  "duration_seconds": 0, "video_id": ""} for i in (1, 2, 3, 4)])
    apply_delta.apply(env["root"] / "delta-000002")

    _pkg2(env["root"], 3, 2, [
        {"op": "update", "uid": "demo:1", "rev": 3,
         "row": _drama_row("demo:1", "第三版", episodes=2)},
    ], episodes=[{"uid": "demo:1", "site": "demo", "seq": i, "label": f"旧{i}",
                  "title": "", "src": "", "duration_text": "",
                  "duration_seconds": 0, "video_id": ""} for i in (1, 2)])
    apply_delta.apply(env["root"] / "delta-000003")

    assert _rows(env["db"], "SELECT COUNT(*) FROM episodes WHERE uid='demo:1'")[0][0] == 4
    assert _rows(env["db"],
                 "SELECT label FROM episodes WHERE uid='demo:1' ORDER BY seq")[0][0] == "第1集"


def test_out_of_order_batches_both_apply(env):
    """先到 3 再到 2：两批都应用，水位停在 3。"""
    _pkg2(env["root"], 3, 2, [
        {"op": "update", "uid": "demo:1", "rev": 3,
         "row": _drama_row("demo:1", "第三版")}])
    r3 = apply_delta.apply(env["root"] / "delta-000003")
    assert r3["changed"] is True, "v2 不该因为跳批就拒绝"
    assert r3["applied_seq_after"] == 3

    _pkg2(env["root"], 2, 1, [
        {"op": "update", "uid": "demo:2", "rev": 2,
         "row": _drama_row("demo:2", "剧二改")}])
    r2 = apply_delta.apply(env["root"] / "delta-000002")

    assert r2["changed"] is True
    assert _title(env["db"], "demo:2") == "剧二改"
    assert r2["applied_seq_after"] == 3, "水位不能退回 2"
    batches = {b for (b,) in _rows(env["db"], "SELECT batch FROM applied_batches")}
    assert batches == {"delta-000002", "delta-000003"}


def test_same_batch_name_is_not_reapplied(env):
    """按批次名判重，不看 seq —— 乱序时 seq 已经不是水位了。"""
    _pkg2(env["root"], 2, 1, [
        {"op": "update", "uid": "demo:1", "rev": 2,
         "row": _drama_row("demo:1", "第二版")}])
    apply_delta.apply(env["root"] / "delta-000002")

    again = apply_delta.apply(env["root"] / "delta-000002")

    assert again["changed"] is False
    assert "applied_batches" in again["reason"]


def test_delete_then_older_add_does_not_resurrect(env):
    """下架之后，更旧的 add 包不能把剧复活。"""
    _pkg2(env["root"], 2, 1, [{"op": "del", "uid": "demo:1", "rev": 5}])
    apply_delta.apply(env["root"] / "delta-000002")
    assert _title(env["db"], "demo:1") is None

    _pkg2(env["root"], 3, 2, [
        {"op": "add", "uid": "demo:1", "rev": 3,
         "row": _drama_row("demo:1", "旧版本")}])
    r = apply_delta.apply(env["root"] / "delta-000003")

    assert r["skipped"] == 1
    assert _title(env["db"], "demo:1") is None, "墓碑要挡住旧包"
    assert _rows(env["db"], "SELECT rev FROM graves WHERE uid='demo:1'")[0][0] == 5


def test_newer_rev_resurrects(env):
    """真正重新上架（rev 更大）时，墓碑要让路。"""
    _pkg2(env["root"], 2, 1, [{"op": "del", "uid": "demo:1", "rev": 5}])
    apply_delta.apply(env["root"] / "delta-000002")

    _pkg2(env["root"], 3, 2, [
        {"op": "add", "uid": "demo:1", "rev": 6,
         "row": _drama_row("demo:1", "重新上架")}])
    apply_delta.apply(env["root"] / "delta-000003")

    assert _title(env["db"], "demo:1") == "重新上架"
    assert _rows(env["db"], "SELECT COUNT(*) FROM graves WHERE uid='demo:1'")[0][0] == 0


def test_v2_row_without_rev_is_rejected(env):
    """A 侧忘了带 rev 时要立刻报错，不能默默当成"永远最新"。"""
    pkg = _pkg2(env["root"], 2, 1, [
        {"op": "update", "uid": "demo:1", "rev": 2,
         "row": _drama_row("demo:1", "第二版")}])
    (pkg / "dramas.jsonl").write_text(
        json.dumps({"op": "update", "uid": "demo:1",
                    "row": _drama_row("demo:1", "没 rev")}, ensure_ascii=False) + "\n",
        encoding="utf-8", newline="\n")
    files = {p.relative_to(pkg).as_posix(): {"bytes": p.stat().st_size,
             "sha256": _sha(p)}
             for p in sorted(pkg.rglob("*"))
             if p.is_file() and p.name != "manifest.json"}
    man = json.loads((pkg / "manifest.json").read_text(encoding="utf-8"))
    man["files"] = files
    man["total_bytes"] = sum(f["bytes"] for f in files.values())
    (pkg / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=2),
                                       encoding="utf-8")

    with pytest.raises(apply_delta.DeltaError, match="rev"):
        apply_delta.apply(pkg)


def test_v1_package_still_needs_continuity(env):
    """v1 的包没有 rev，只能维持老规则：跳批拒绝。"""
    from test_apply_delta import _pkg
    _pkg(env["root"], 3, 2, upserts=[("add", _drama_row("demo:9", "剧九"))])

    with pytest.raises(apply_delta.DeltaError, match="批次不连续"):
        apply_delta.apply(env["root"] / "delta-000003")
