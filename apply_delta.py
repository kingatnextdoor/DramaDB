#!/usr/bin/env python3
"""应用增量批次包：把 A 侧传来的 delta-* 合并进本站快照，**不停服务**。

与另外两个脚本的分工
--------------------
    import_site_data.py   全量导入，建版本快照，可回退到 previous/  （首次）
    sync.py               整库热替换，不停服务                       （同机、数据量小）
    apply_delta.py        行级增量合并，不停服务                     （跨机、每天）

为什么可以不停服务
------------------
站点每个请求新建只读连接、用完即关（`db.py` 的 `db()`），空闲时不占用文件。
所以先复制到 `<db>.delta.tmp`、在上面合并，最后 `os.replace` 原子替换：
读方要么看到完整旧库，要么看到完整新库，不会读到写了一半的状态。
这个机制 `sync.py` 已经验证过。

顺序上**先换库、后写 manifest**：万一 manifest 写失败，下次会重复应用同一批，
而合并本身是幂等的（按 uid 全删全插 + upsert），重复执行结果一致。

用法
----
    # 首次：全量导入后，把基线批次号对齐到 A 侧（A: sync_ledger.py --stats 看 seq）
    python apply_delta.py --adopt-seq 1

    # 日常：应用一个批次目录
    python apply_delta.py --source D:/inbox/delta-000123

    # 只看会做什么
    python apply_delta.py --source ... --dry-run
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import xdj_config
from import_site_data import REQUIRED_TABLES, SUPPORTED_SCHEMA_VERSIONS

DRAMA_COLS = [
    "uid", "site", "site_drama_id", "title", "url", "description", "category",
    "tags", "cover_local", "cover_url", "views_text", "views_count",
    "score_text", "badge", "episode_count", "episode_count_text", "author",
    "publish_time", "language", "update_status_text",
    "has_detail", "site_extras",
]
EP_COLS = ["uid", "site", "seq", "label", "title", "src", "duration_text",
           "duration_seconds", "video_id"]
REL_COLS = ["src_uid", "seq", "dst_uid", "dst_site", "dst_site_drama_id",
            "title", "url"]


class DeltaError(RuntimeError):
    """批次包不合法 / 与本地状态不匹配。"""


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------

def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DeltaError(f"无法读取 {path.name}: {exc}") from exc


def _load_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    rows = []
    with path.open(encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError as exc:
                raise DeltaError(f"{path.name} 第 {lineno} 行不是合法 JSON: {exc}") from exc
    return rows


def _local_manifest() -> dict:
    path = xdj_config.manifest_path()
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_local_manifest(data: dict) -> None:
    path = xdj_config.manifest_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------

def check_package(pkg: Path) -> dict:
    """校验批次包结构、版本、逐文件校验和。返回 manifest。"""
    if not pkg.is_dir():
        raise DeltaError(f"批次目录不存在: {pkg}")
    manifest = _read_json(pkg / "manifest.json")
    if manifest.get("kind") != "delta":
        raise DeltaError("这不是增量批次包（manifest.kind 不是 delta）")
    version = str(manifest.get("schema_version") or "")
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        raise DeltaError(
            f"批次 schema 版本 {version}，本站只支持 "
            f"{'/'.join(sorted(SUPPORTED_SCHEMA_VERSIONS))}，请先升级本站")

    files = manifest.get("files") or {}
    if not files:
        raise DeltaError("manifest.files 为空，包可能不完整")
    for rel, meta in files.items():
        path = pkg / rel
        if not path.is_file():
            raise DeltaError(f"包内缺少文件: {rel}")
        size = path.stat().st_size
        if size != meta.get("bytes"):
            raise DeltaError(
                f"{rel} 大小不符（期望 {meta.get('bytes')}，实际 {size}），包可能损坏")
        actual = _sha256(path)
        if actual != meta.get("sha256"):
            raise DeltaError(
                f"{rel} 校验和不符（期望 {str(meta.get('sha256'))[:12]}…，"
                f"实际 {actual[:12]}…），包可能被改写或传输损坏")
    return manifest


# ---------------------------------------------------------------------------
# 合并
# ---------------------------------------------------------------------------

def _merge_into(tmp_db: Path, pkg: Path, manifest: dict) -> dict:
    """在 tmp_db 上单事务合并。返回应用后的实际行数。"""
    drama_rows = _load_jsonl(pkg / "dramas.jsonl")
    ep_rows = _load_jsonl(pkg / "episodes.jsonl")
    rel_rows = _load_jsonl(pkg / "related.jsonl")

    upserts: list[dict] = []
    deletes: list[str] = []
    for r in drama_rows:
        op = r.get("op")
        uid = r.get("uid")
        if not uid:
            raise DeltaError("dramas.jsonl 有一行缺 uid")
        if op == "del":
            deletes.append(uid)
        elif op in ("add", "update"):
            row = r.get("row") or {}
            row.setdefault("uid", uid)
            upserts.append(row)
        else:
            raise DeltaError(f"未知 op: {op!r}（uid={uid}）")

    affected = set(deletes) | {r["uid"] for r in upserts}

    con = sqlite3.connect(tmp_db)
    try:
        with con:
            # 先删子表再删主表，顺序与 merge.py 一致。
            # 不碰 drama_channels：本站从不读它（实测 0 行），而且不是所有输入包
            # 都建了这张表，跟着删反而会在老包上抛 no such table。
            for uid in affected:
                con.execute("DELETE FROM episodes WHERE uid = ?", (uid,))
                con.execute("DELETE FROM related WHERE src_uid = ?", (uid,))
            if affected:
                marks = ",".join("?" * len(affected))
                con.execute(f"DELETE FROM dramas WHERE uid IN ({marks})",
                            tuple(affected))

            if upserts:
                con.executemany(
                    "INSERT OR REPLACE INTO dramas (%s) VALUES (%s)"
                    % (", ".join(DRAMA_COLS), ", ".join("?" * len(DRAMA_COLS))),
                    [tuple(r.get(c) for c in DRAMA_COLS) for r in upserts])

            if ep_rows:
                con.executemany(
                    "INSERT OR REPLACE INTO episodes (%s) VALUES (%s)"
                    % (", ".join(EP_COLS), ", ".join("?" * len(EP_COLS))),
                    [tuple(r.get(c) for c in EP_COLS) for r in ep_rows])

            if rel_rows:
                con.executemany(
                    "INSERT OR REPLACE INTO related (%s) VALUES (%s)"
                    % (", ".join(REL_COLS), ", ".join("?" * len(REL_COLS))),
                    [tuple(r.get(c) for c in REL_COLS) for r in rel_rows])

        counts = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in REQUIRED_TABLES}
    finally:
        con.close()
    return counts


def _is_junction(path: Path) -> bool:
    """目录联接（Windows 专有）。POSIX 的 os.path 根本没有 isjunction（3.13 实测），
    直接调会 AttributeError —— Linux 上 apply_delta 就挂在这里。"""
    fn = getattr(os.path, "isjunction", None)
    return bool(fn(path)) if fn else False


def _copy_covers(pkg: Path, covers: Path) -> int:
    """把包内 covers/ 覆盖到本站封面目录。返回复制的文件数。"""
    src_root = pkg / "covers"
    if not src_root.is_dir():
        return 0
    if covers.exists() and (covers.is_symlink() or _is_junction(covers)):
        raise DeltaError(
            f"封面目录是目录联接（{covers}），写入会污染源目录。\n"
            "跨机部署请用 copy 模式：import_site_data.py --media-mode copy")
    n = 0
    for src in src_root.rglob("*"):
        if not src.is_file():
            continue
        rel = src.relative_to(src_root)
        dst = covers / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        n += 1
    return n


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def apply(source: Path, *, dry_run: bool = False, force: bool = False,
          retries: int = 20) -> dict:
    pkg = source.expanduser().resolve()
    manifest = check_package(pkg)

    seq = int(manifest.get("seq") or 0)
    base_seq = int(manifest.get("base_seq") or 0)
    if seq <= 0:
        raise DeltaError("manifest.seq 无效")

    local = _local_manifest()
    applied = int(local.get("applied_seq") or 0)

    result = {
        "source": str(pkg),
        "seq": seq,
        "base_seq": base_seq,
        "applied_seq": applied,
        "counts": manifest.get("counts") or {},
        "bytes": manifest.get("total_bytes") or 0,
    }

    db = xdj_config.db_path()
    if not db.is_file():
        raise DeltaError(
            f"剧库不存在: {db}\n首次部署请先跑 import_site_data.py 导入全量包")

    if seq <= applied:
        result["changed"] = False
        result["reason"] = f"该批次已应用过（本地 applied_seq={applied}）"
        return result
    if not force and seq != applied + 1:
        raise DeltaError(
            f"批次不连续：本批 seq={seq}，本地 applied_seq={applied}。"
            f"缺少 seq={applied + 1}…{seq - 1}，请先补齐（或用 --force 强跳）")

    if dry_run:
        result["changed"] = True
        result["dry_run"] = True
        return result

    tmp = db.with_name(db.name + ".delta.tmp")
    try:
        shutil.copy2(db, tmp)
        counts = _merge_into(tmp, pkg, manifest)

        # 封面
        n_covers = _copy_covers(pkg, xdj_config.covers_dir())

        # 换库（请求处理中偶发占用，重试）
        for attempt in range(retries):
            try:
                os.replace(tmp, db)
                break
            except PermissionError:
                if attempt == retries - 1:
                    raise
                time.sleep(0.25)

        new_sha = _sha256(db)
        new_manifest = dict(local)
        new_manifest.update({
            "schema_version": manifest.get("schema_version"),
            "media_mode": local.get("media_mode", "copy"),
            "db_sha256": new_sha,
            "counts": counts,
            "tables": list(REQUIRED_TABLES),
            "applied_seq": seq,
            "applied_batch": pkg.name,
            "applied_at": datetime.now(timezone.utc).astimezone()
                                  .isoformat(timespec="seconds"),
        })
        _write_local_manifest(new_manifest)

        result.update({
            "changed": True,
            # 应用成功后本地 applied_seq 就等于本批 seq。单列一个字段而不是改
            # applied_seq——那个字段是"应用前"的值，dry-run 的提示要用它。
            "applied_seq_after": seq,
            "covers": n_covers,
            "counts_after": counts,
            "db_sha256": new_sha,
        })
        return result
    finally:
        tmp.unlink(missing_ok=True)


def adopt(seq: int) -> dict:
    """首次全量导入后，把基线批次号对齐到 A 侧（不碰库）。"""
    local = _local_manifest()
    if not local:
        raise DeltaError(
            "本站还没有 manifest.json，请先跑一次 import_site_data.py 导入全量包")
    local["applied_seq"] = int(seq)
    local["adopted_at"] = datetime.now(timezone.utc).astimezone() \
                                   .isoformat(timespec="seconds")
    _write_local_manifest(local)
    return {"applied_seq": int(seq), "manifest": str(xdj_config.manifest_path())}


def main() -> int:
    ap = argparse.ArgumentParser(description="应用增量批次包（不停服务）")
    ap.add_argument("--source", default="", help="批次目录（含 manifest.json）")
    ap.add_argument("--adopt-seq", type=int, default=None,
                    help="只记录基线批次号，不应用数据（首次全量导入后用）")
    ap.add_argument("--force", action="store_true",
                    help="允许跳批（本地状态可能已不一致，慎用）")
    ap.add_argument("--dry-run", action="store_true", help="只校验，不写文件")
    args = ap.parse_args()

    try:
        if args.adopt_seq is not None:
            r = adopt(args.adopt_seq)
            print(f"[完成] 基线已对齐：applied_seq={r['applied_seq']}")
            print(f"  manifest: {r['manifest']}")
            return 0

        if not args.source:
            ap.error("必须用 --source 指定批次目录（或用 --adopt-seq 对齐基线）")

        r = apply(Path(args.source), dry_run=args.dry_run, force=args.force)
    except (OSError, ValueError, DeltaError, sqlite3.Error) as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 1

    if not r["changed"]:
        print(f"[跳过] {r['reason']}")
        return 0

    if r.get("dry_run"):
        print(f"[预演] 批次 seq={r['seq']} 可应用"
              f"（本地 applied_seq={r['applied_seq']}）")
        c = r["counts"]
        print(f"  新增 {c.get('add', 0)} | 更新 {c.get('update', 0)}"
              f" | 下架 {c.get('del', 0)} | 封面 {c.get('covers', 0)}")
        print(f"  包体积 {r['bytes'] / 1024 / 1024:.2f} MB")
        return 0

    print(f"[完成] 批次 seq={r['seq']} 已应用，下一次请求即生效（服务未停）")
    print(f"  新增 {r['counts'].get('add', 0)} | 更新 {r['counts'].get('update', 0)}"
          f" | 下架 {r['counts'].get('del', 0)} | 封面 {r['covers']} 张")
    for table, n in r["counts_after"].items():
        print(f"  {table}: {n}")
    print(f"  db SHA256 {r['db_sha256'][:16]}…")
    return 0


if __name__ == "__main__":
    sys.exit(main())
