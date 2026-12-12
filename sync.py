#!/usr/bin/env python3
"""热同步：把爬虫新产出的输入包换进本站快照，**不停服务**。

与 import_site_data.py 的分工：

    import_site_data.py   完整导入：建版本目录、原子切换 active/、可回退到 previous/
    sync.py               热同步：只替换 dramas.db + manifest.json，不建版本、不回退

适用场景：爬虫跑完 `merge.py --sites huangguoai`，想让站点立刻看到新数据，
又不想停服务、也不想每同步一次就多一份 190MB 的快照。

为什么可以不停服务
------------------
站点每请求新建一个 SQLite 连接、用完即关（见 db.py 的 `db()`），空闲时
不占用文件。所以：

  1. 复制到 `dramas.db.sync.tmp`（此时读方仍看旧库，不受影响）；
  2. `os.replace` 原子替换（读方要么看到完整旧库，要么看到完整新库，
     不会读到写了一半的文件）；
  3. 请求处理中替换偶发 `PermissionError`（Windows 文件占用），自动重试。

媒体不需要同步：link 模式下 `active/covers` 就是爬虫目录的联接，爬虫新增的
封面/视频立刻可见。

缓存会自动失效：标签统计、评论归属都按库文件 mtime 失效；只有「有 ED2K」
筛选缓存的失效条件是 ed2k 库的 mtime，剧库更新后它不会重建——影响是筛选
结果可能包含已删除的剧（多几部），不影响正确性。要彻底刷新重启一次服务即可。

用法：
    .venv\\Scripts\\python.exe sync.py
    .venv\\Scripts\\python.exe sync.py --source <输入包目录>
    .venv\\Scripts\\python.exe sync.py --dry-run     # 只看会不会变
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import xdj_config
from import_site_data import (REQUIRED_TABLES, _check_package_manifest,
                              _check_version, _inspect_db)


def sync(source: Path, dry_run: bool = False, retries: int = 20) -> dict:
    source = source.expanduser().resolve()
    if not source.is_dir():
        raise ValueError(f"输入包目录不存在: {source}")

    pkg_db = source / "dramas.db"
    info = _inspect_db(pkg_db)
    _check_version(info)
    _check_package_manifest(source, info)

    active = xdj_config.active_dir()
    active_db = active / "dramas.db"
    manifest_path = active / "manifest.json"
    current: dict = {}
    if manifest_path.is_file():
        try:
            current = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            current = {}

    result = {
        "source": str(source),
        "schema_version": info["schema_version"],
        "counts": info["counts"],
        "sha256": info["sha256"],
        "previous_sha256": current.get("db_sha256"),
    }

    if current.get("db_sha256") == info["sha256"]:
        result["changed"] = False
        result["reason"] = "数据未变（SHA256 与 active 一致）"
        return result

    if dry_run:
        result["changed"] = True
        result["dry_run"] = True
        return result

    # 复制到临时文件，再原子替换。复制期间读方仍看旧库。
    tmp = active_db.with_name(active_db.name + ".sync.tmp")
    try:
        shutil.copy2(pkg_db, tmp)
        for attempt in range(retries):
            try:
                os.replace(tmp, active_db)
                break
            except PermissionError:
                # 请求处理中恰好打开着库文件；等一拍重试
                if attempt == retries - 1:
                    raise
                time.sleep(0.25)
    finally:
        tmp.unlink(missing_ok=True)

    # 先继承旧 manifest 再覆盖本次字段：applied_seq / adopted_at 这些增量状态
    # 不归热同步管，丢了会让下一批增量被判“跳批”（B 侧拒收）。
    manifest = {
        **current,
        "schema_version": info["schema_version"],
        "imported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "media_mode": current.get("media_mode", "link"),
        "db_sha256": info["sha256"],
        "counts": info["counts"],
        "tables": list(REQUIRED_TABLES),
        "synced_from": str(source),
    }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    result["changed"] = True
    return result


def main() -> int:
    p = argparse.ArgumentParser(description="把输入包热同步到本站快照（不停服务）")
    p.add_argument("--source", default=os.environ.get("XDJ_IMPORT_SOURCE", ""),
                   help="输入包目录（含 dramas.db 与 manifest.json）")
    p.add_argument("--dry-run", action="store_true", help="只检查是否会变，不写文件")
    args = p.parse_args()
    if not args.source:
        p.error("必须用 --source 指定输入包目录（或设置 XDJ_IMPORT_SOURCE）")

    try:
        r = sync(Path(args.source), dry_run=args.dry_run)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        print(f"[同步失败] {exc}", file=sys.stderr)
        return 1

    if not r["changed"]:
        print(f"[跳过] {r['reason']}")
        return 0
    if r.get("dry_run"):
        print("[预演] 数据有变化，可同步：")
    else:
        print("[完成] 已热同步，下一次请求即生效（服务未停）")
    print(f"  来源: {r['source']}")
    print(f"  schema {r['schema_version']} | SHA256 {r['sha256'][:16]}…")
    for table, count in r["counts"].items():
        print(f"  {table}: {count}")
    if r.get("previous_sha256"):
        print(f"  替换前: {r['previous_sha256'][:16]}…")
    return 0


if __name__ == "__main__":
    sys.exit(main())
