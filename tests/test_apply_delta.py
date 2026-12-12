# -*- coding: utf-8 -*-
"""增量批次应用（apply_delta.py）的回归测试。

覆盖：正常合并三态、幂等、跳批保护、包损坏拒绝、封面写入、
以及"先换库后写 manifest"导致的重复应用不会出问题。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

import apply_delta
import xdj_config

SCHEMA = """
CREATE TABLE dramas (
    uid TEXT PRIMARY KEY, site TEXT NOT NULL, site_drama_id TEXT NOT NULL,
    title TEXT, url TEXT, description TEXT, category TEXT, tags TEXT,
    cover_local TEXT, cover_url TEXT, views_text TEXT, views_count INTEGER,
    score_text TEXT, badge TEXT, episode_count INTEGER, episode_count_text TEXT,
    author TEXT, publish_time TEXT, language TEXT, update_status_text TEXT,
    channels TEXT, has_detail INTEGER NOT NULL DEFAULT 0, site_extras TEXT,
    UNIQUE (site, site_drama_id)
);
CREATE TABLE episodes (
    uid TEXT NOT NULL, site TEXT NOT NULL, seq INTEGER, label TEXT, title TEXT,
    src TEXT, duration_text TEXT, duration_seconds INTEGER, video_id TEXT,
    PRIMARY KEY (uid, seq)
);
CREATE TABLE drama_channels (uid TEXT NOT NULL, channel TEXT NOT NULL,
    PRIMARY KEY (uid, channel));
CREATE TABLE related (
    src_uid TEXT NOT NULL, seq INTEGER NOT NULL, dst_uid TEXT, dst_site TEXT NOT NULL,
    dst_site_drama_id TEXT NOT NULL, title TEXT, url TEXT,
    PRIMARY KEY (src_uid, seq)
);
CREATE TABLE merge_log (run_at TEXT PRIMARY KEY, sites TEXT, total_dramas INTEGER,
    total_episodes INTEGER, mode TEXT);
"""


def _insert_drama(con, uid, title, episodes=2):
    site, did = uid.split(":", 1)
    con.execute(
        "INSERT INTO dramas (uid, site, site_drama_id, title, url, description,"
        " category, tags, cover_local, cover_url, views_text, views_count,"
        " score_text, badge, episode_count, episode_count_text, author,"
        " publish_time, language, update_status_text, channels, has_detail,"
        " site_extras) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (uid, site, did, title, f"https://example.invalid/{did}", "简介",
         "都市", '["都市"]', f"covers/{site}/{did}.jpg", "", "1万", 10000,
         "", "", episodes, f"{episodes}集", "作者",
         "2026-12-01T10:00:00+08:00", "zh-CN", "更新中", "[]", 1, "{}"))
    for s in range(1, episodes + 1):
        con.execute(
            "INSERT INTO episodes (uid, site, seq, label, title, src,"
            " duration_text, duration_seconds, video_id)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (uid, site, s, f"第{s}集", f"第{s}集", None, "1:00", 60, None))


@pytest.fixture
def env(tmp_path, monkeypatch):
    active = tmp_path / "catalog" / "active"
    active.mkdir(parents=True)
    db = active / "dramas.db"
    con = sqlite3.connect(db)
    con.executescript(SCHEMA)
    _insert_drama(con, "demo:1", "剧一")
    _insert_drama(con, "demo:2", "剧二")
    _insert_drama(con, "demo:3", "剧三")
    con.commit()
    con.close()

    covers = active / "covers"
    covers.mkdir()
    (covers / "demo").mkdir()
    (covers / "demo" / "1.jpg").write_text("old", encoding="utf-8")

    manifest = active / "manifest.json"
    manifest.write_text(json.dumps({
        "schema_version": "1", "media_mode": "copy",
        "db_sha256": hashlib.sha256(db.read_bytes()).hexdigest(),
        "counts": {"dramas": 3, "episodes": 6, "related": 0, "merge_log": 0},
        "applied_seq": 1,
    }, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setattr(xdj_config, "db_path", lambda: db)
    monkeypatch.setattr(xdj_config, "covers_dir", lambda: covers)
    monkeypatch.setattr(xdj_config, "manifest_path", lambda: manifest)
    monkeypatch.setattr(xdj_config, "active_dir", lambda: active)
    return {"db": db, "covers": covers, "manifest": manifest, "root": tmp_path}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _pkg(root: Path, seq: int, base_seq: int, *, upserts=(), deletes=(),
         episodes=(), related=(), covers=()) -> Path:
    """手工造一个合法批次包（结构与 build_delta.py 产出一致）。"""
    pkg = root / f"delta-{seq:06d}"
    pkg.mkdir(parents=True)
    files: dict[str, dict] = {}

    lines = [json.dumps({"op": "del", "uid": u}, ensure_ascii=False) for u in deletes]
    lines += [json.dumps({"op": op, "uid": row["uid"], "row": row},
                         ensure_ascii=False) for op, row in upserts]
    (pkg / "dramas.jsonl").write_text("\n".join(lines) + ("\n" if lines else ""),
                                      encoding="utf-8", newline="\n")
    (pkg / "episodes.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in episodes) + ("\n" if episodes else ""),
        encoding="utf-8", newline="\n")
    (pkg / "related.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in related) + ("\n" if related else ""),
        encoding="utf-8", newline="\n")

    for rel in covers:
        p = pkg / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"cover-{rel}", encoding="utf-8")

    for p in sorted(pkg.rglob("*")):
        if p.is_file():
            files[p.relative_to(pkg).as_posix()] = {
                "bytes": p.stat().st_size, "sha256": _sha(p)}

    (pkg / "manifest.json").write_text(json.dumps({
        "schema_version": "1", "kind": "delta", "seq": seq, "base_seq": base_seq,
        "counts": {"add": sum(1 for o, _ in upserts if o == "add"),
                   "update": sum(1 for o, _ in upserts if o == "update"),
                   "del": len(deletes), "episodes": len(episodes),
                   "related": len(related), "covers": len(covers)},
        "files": files,
        "total_bytes": sum(f["bytes"] for f in files.values()),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return pkg


def _drama_row(uid, title, episodes=2):
    site, did = uid.split(":", 1)
    return {"uid": uid, "site": site, "site_drama_id": did, "title": title,
            "url": f"https://example.invalid/{did}", "description": "简介",
            "category": "都市", "tags": '["都市"]',
            "cover_local": f"covers/{site}/{did}.jpg", "cover_url": "",
            "views_text": "1万", "views_count": 10000, "score_text": "",
            "badge": "", "episode_count": episodes,
            "episode_count_text": f"{episodes}集", "author": "作者",
            "publish_time": "2026-12-01T10:00:00+08:00", "language": "zh-CN",
            "update_status_text": "更新中", "channels": "[]", "has_detail": 1,
            "site_extras": "{}"}


# ---------------------------------------------------------------------------

def test_applies_three_states(env):
    pkg = _pkg(
        env["root"], 2, 1,
        upserts=[("update", _drama_row("demo:1", "剧一改", 3)),
                 ("add", _drama_row("demo:9", "新剧", 1))],
        deletes=["demo:2"],
        episodes=[{"uid": "demo:1", "site": "demo", "seq": s, "label": f"第{s}集",
                   "title": f"第{s}集", "src": None, "duration_text": "1:00",
                   "duration_seconds": 60, "video_id": None} for s in (1, 2, 3)]
        + [{"uid": "demo:9", "site": "demo", "seq": 1, "label": "第1集",
            "title": "第1集", "src": None, "duration_text": "1:00",
            "duration_seconds": 60, "video_id": None}],
        covers=["covers/demo/9.jpg"],
    )
    r = apply_delta.apply(pkg)
    assert r["changed"] is True

    con = sqlite3.connect(env["db"])
    assert con.execute("SELECT COUNT(*) FROM dramas").fetchone()[0] == 3
    assert con.execute("SELECT title FROM dramas WHERE uid='demo:1'").fetchone()[0] == "剧一改"
    assert con.execute("SELECT COUNT(*) FROM episodes WHERE uid='demo:1'").fetchone()[0] == 3
    assert con.execute("SELECT COUNT(*) FROM dramas WHERE uid='demo:2'").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM episodes WHERE uid='demo:2'").fetchone()[0] == 0
    assert con.execute("SELECT title FROM dramas WHERE uid='demo:9'").fetchone()[0] == "新剧"
    con.close()

    assert (env["covers"] / "demo" / "9.jpg").is_file()

    m = json.loads(env["manifest"].read_text(encoding="utf-8"))
    assert m["applied_seq"] == 2
    assert m["counts"]["dramas"] == 3


def test_reapply_same_batch_is_noop(env):
    pkg = _pkg(env["root"], 2, 1,
               upserts=[("update", _drama_row("demo:1", "剧一改"))],
               episodes=[])
    apply_delta.apply(pkg)

    before = env["db"].read_bytes()
    r = apply_delta.apply(pkg)
    assert r["changed"] is False
    assert "已应用过" in r["reason"]
    assert env["db"].read_bytes() == before


def test_gap_rejected_without_force(env):
    pkg = _pkg(env["root"], 5, 4, upserts=[("update", _drama_row("demo:1", "跳批"))])
    with pytest.raises(apply_delta.DeltaError, match="批次不连续"):
        apply_delta.apply(pkg)


def test_gap_allowed_with_force(env):
    pkg = _pkg(env["root"], 5, 4, upserts=[("update", _drama_row("demo:1", "跳批"))])
    r = apply_delta.apply(pkg, force=True)
    assert r["changed"] is True
    con = sqlite3.connect(env["db"])
    assert con.execute("SELECT title FROM dramas WHERE uid='demo:1'").fetchone()[0] == "跳批"
    con.close()


def test_tampered_file_rejected(env):
    pkg = _pkg(env["root"], 2, 1, upserts=[("update", _drama_row("demo:1", "改"))])
    target = pkg / "dramas.jsonl"
    target.write_text(target.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(apply_delta.DeltaError, match="大小不符|校验和不符"):
        apply_delta.apply(pkg)
    # 库必须没被碰过
    con = sqlite3.connect(env["db"])
    assert con.execute("SELECT title FROM dramas WHERE uid='demo:1'").fetchone()[0] == "剧一"
    con.close()


def test_wrong_kind_rejected(env):
    pkg = _pkg(env["root"], 2, 1, upserts=[("update", _drama_row("demo:1", "x"))])
    m = json.loads((pkg / "manifest.json").read_text(encoding="utf-8"))
    m["kind"] = "full"
    (pkg / "manifest.json").write_text(json.dumps(m, ensure_ascii=False),
                                       encoding="utf-8")
    with pytest.raises(apply_delta.DeltaError, match="不是增量批次包"):
        apply_delta.apply(pkg)


def test_dry_run_does_not_touch_db(env):
    pkg = _pkg(env["root"], 2, 1, upserts=[("update", _drama_row("demo:1", "预演"))])
    before = env["db"].read_bytes()
    r = apply_delta.apply(pkg, dry_run=True)
    assert r["changed"] is True and r.get("dry_run") is True
    assert env["db"].read_bytes() == before


def test_adopt_sets_applied_seq(env):
    r = apply_delta.adopt(7)
    assert r["applied_seq"] == 7
    m = json.loads(env["manifest"].read_text(encoding="utf-8"))
    assert m["applied_seq"] == 7
    # 原有字段不能丢
    assert m["db_sha256"]


def test_missing_db_raises(tmp_path, monkeypatch):
    active = tmp_path / "active"
    active.mkdir()
    monkeypatch.setattr(xdj_config, "db_path", lambda: active / "nope.db")
    monkeypatch.setattr(xdj_config, "covers_dir", lambda: active / "covers")
    monkeypatch.setattr(xdj_config, "manifest_path", lambda: active / "manifest.json")
    pkg = _pkg(tmp_path, 2, 1, upserts=[("update", _drama_row("demo:1", "x"))])
    with pytest.raises(apply_delta.DeltaError, match="剧库不存在"):
        apply_delta.apply(pkg)


def test_junction_check_survives_posix(monkeypatch):
    """POSIX 的 os.path 没有 isjunction（3.13 实测），不能因此抛 AttributeError。

    CI 上 ubuntu 两个版本都挂在这里：Windows 有 os.path.isjunction，
    本地跑不出来，只有 Linux 才会炸。

    注意只能替换 apply_delta 模块里的 os 引用，不能改全局 os.path ——
    否则 pytest 自己的临时目录清理（os.path.realpath）会跟着炸。
    """
    import types

    monkeypatch.setattr(apply_delta, "os",
                        types.SimpleNamespace(path=types.SimpleNamespace()))
    assert apply_delta._is_junction(Path("whatever")) is False


def test_copy_covers_works_without_junction_support(tmp_path, monkeypatch):
    """包里有封面、本站封面目录已存在时，也不能因为缺 isjunction 而失败。"""
    import types

    covers = tmp_path / "covers"
    covers.mkdir()
    pkg = tmp_path / "delta-000001"
    (pkg / "covers" / "sample").mkdir(parents=True)
    (pkg / "covers" / "sample" / "1.jpg").write_bytes(b"img")

    monkeypatch.setattr(apply_delta, "os",
                        types.SimpleNamespace(path=types.SimpleNamespace()))
    assert apply_delta._copy_covers(pkg, covers) == 1
    assert (covers / "sample" / "1.jpg").read_bytes() == b"img"
