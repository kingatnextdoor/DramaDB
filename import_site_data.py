#!/usr/bin/env python3
"""把「输入包」导入展示站自有数据根，生成可回退的版本化快照。

输入包是一个只读目录，至少包含 ``dramas.db``，可选 ``manifest.json``、
``covers/`` 与 ``videos/wugua/``。本项目不会修改输入包，也不会在运行时读它
——导入完成后展示站只访问 data/catalog/active/。

导入流程：
  1. 校验 dramas.db（表、行数、SHA256）与 schema 版本，不支持的版本直接拒绝；
  2. 若输入包自带 manifest.json，比对 schema_version 与 db_sha256（防损坏/篡改）；
  3. 在 data/catalog/versions/<时间戳>/ 下准备 dramas.db + 媒体；
  4. 写 manifest.json 与 media_links.json（link 模式下记录联接目标）；
  5. 原子切换：active -> previous，新版本 -> active；
  6. 按 --keep 清理过旧快照；
  7. 把人工数据（收藏/标签/ED2K/清单）与敏感配置从输入包补齐到 data/user/、
     data/config.toml —— 已存在的文件一律不覆盖。

导入前请停止展示站服务（Windows 下正在使用的 SQLite 文件无法替换）。

用法：
    .venv/Scripts/python.exe import_site_data.py --source <输入包目录> --media-mode link
    .venv/Scripts/python.exe import_site_data.py --source <输入包目录> --media-mode copy
    .venv/Scripts/python.exe import_site_data.py --source <输入包目录> --no-user-data
    .venv/Scripts/python.exe import_site_data.py --relink      # 修复失效的媒体联接
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import tomllib
from datetime import datetime, timezone
from pathlib import Path

import search_index
import xdj_config

SCHEMA_VERSION = "2"
# 本站认识的契约版本。爬虫侧提升版本后，必须先升级本站查询代码再改这里，
# 不认识的版本一律拒绝导入 —— 不做兼容猜测。
#   v1  基础契约，没有行级版本
#   v2  dramas 多一列 rev，配套 graves / applied_batches 两张表（增量按 rev 比较，
#       顺序不再重要）。v1 的库仍然能读，只是不能按 rev 合并。
SUPPORTED_SCHEMA_VERSIONS = {"1", "2"}
REQUIRED_TABLES = ("dramas", "episodes", "related", "merge_log")
USER_FILES = ("favorites.json", "hidden_tags.json", "tag_edits.json", "ed2k.sqlite3")
CONFIG_KEYS = ("wugua_key", "wugua_clash")
MEDIA_LINKS = "media_links.json"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _inspect_db(path: Path) -> dict:
    if not path.is_file():
        raise ValueError(f"输入包缺少 dramas.db: {path}")
    con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        missing = [t for t in REQUIRED_TABLES if t not in tables]
        if missing:
            raise ValueError(f"dramas.db 缺少表: {', '.join(missing)}")
        counts = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in REQUIRED_TABLES}
        version = SCHEMA_VERSION
        if "schema_version" in tables:
            row = con.execute("SELECT version FROM schema_version LIMIT 1").fetchone()
            if row and row[0]:
                version = str(row[0])
        elif "rev" not in {r[1] for r in con.execute("PRAGMA table_info(dramas)")}:
            # 没有版本表的老库：靠 dramas.rev 是否存在反推。库里没有 rev 就是 v1，
            # 不能再套默认值 v2 —— 否则会把一个没有 rev 的库当 v2 用。
            version = "1"
        return {"schema_version": version, "counts": counts, "sha256": _sha256(path)}
    finally:
        con.close()


def _check_version(info: dict) -> None:
    """版本不匹配直接拒绝，不做兼容猜测。"""
    v = str(info["schema_version"])
    if v not in SUPPORTED_SCHEMA_VERSIONS:
        raise ValueError(
            f"输入包 schema 版本为 {v}，本站只支持 "
            f"{'/'.join(sorted(SUPPORTED_SCHEMA_VERSIONS))}。"
            "请先升级本站查询代码与 SUPPORTED_SCHEMA_VERSIONS，再重新导入。"
        )


def _check_package_manifest(source: Path, info: dict) -> dict | None:
    """输入包自带 manifest.json 时校验版本与校验和。

    爬虫产出输入包时会写 manifest；手搓的包可能没有，此时跳过（仅本地自算）。
    """
    path = source / "manifest.json"
    if not path.is_file():
        return None
    try:
        m = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"输入包 manifest.json 无法解析: {exc}") from exc
    mv = str(m.get("schema_version") or "")
    if mv and mv not in SUPPORTED_SCHEMA_VERSIONS:
        raise ValueError(
            f"输入包 manifest 声明 schema 版本 {mv}，本站不支持。请先升级本站。"
        )
    expected = str(m.get("db_sha256") or "")
    if expected and expected != info["sha256"]:
        raise ValueError(
            "dramas.db 的 SHA256 与 manifest 记录不一致：输入包可能损坏或被改写，"
            f"拒绝导入（manifest={expected[:12]}… 实测={info['sha256'][:12]}…）"
        )
    return m


def _is_junction(path: Path) -> bool:
    return os.path.isjunction(path) if hasattr(os.path, "isjunction") else False


def _remove(path: Path) -> None:
    """删除旧版本/旧 active。目录联接只删联接本身，绝不删目标内容。"""
    if _is_junction(path):
        path.rmdir()
    elif path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def _rename_with_retry(src: Path, dst: Path) -> None:
    """Windows 大目录切换偶发 WinError 5（索引/杀软短暂占用），重试若干次。"""
    for attempt in range(20):
        try:
            src.rename(dst)
            return
        except OSError:
            if attempt == 19:
                raise
            time.sleep(0.5)


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    """跑外部命令，输出按系统编码容错解码。

    Windows 下 cmd/robocopy 输出是 GBK，用 text=True 会按 UTF-8 解码抛
    UnicodeDecodeError —— 这里收原始字节再自行解码。
    """
    return subprocess.run(cmd, capture_output=True, check=False)


def _decode(proc: subprocess.CompletedProcess) -> str:
    raw = (proc.stdout or b"") + (proc.stderr or b"")
    for enc in ("utf-8", "mbcs", "gbk"):
        try:
            return raw.decode(enc).strip()
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace").strip()


def _junction(link: Path, target: Path) -> None:
    """Windows 目录联接（无需管理员）。link 必须不存在。"""
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.exists() or _is_junction(link):
        _remove(link)
    proc = _run(["cmd", "/c", "mklink", "/J", str(link), str(target)])
    if proc.returncode != 0:
        raise RuntimeError(f"创建目录联接失败: {link} -> {target}: {_decode(proc)}")


def _copytree(src: Path, dst: Path) -> None:
    """Windows 下用 robocopy 多线程复制大媒体目录，其他平台退回 shutil。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        proc = _run(["robocopy", str(src), str(dst), "/E", "/MT:16", "/R:1", "/W:1",
                     "/NFL", "/NDL", "/NJH", "/NJS", "/NP"])
        if proc.returncode >= 8:
            raise RuntimeError(f"robocopy 失败（{src}）: {_decode(proc)[-500:]}")
    else:
        shutil.copytree(src, dst)


def _media(src: Path, dst: Path, mode: str) -> Path | None:
    """准备媒体目录。link 模式返回联接目标（供记录到 media_links.json）。

    源目录本身可能就是联接（爬虫的 package/covers 就是），这里先解析到真实
    目标再建联接，避免 active -> package -> output 的双层联接链。
    """
    if not src.is_dir():
        return None
    if mode == "link":
        target = Path(os.path.realpath(src))
        _junction(dst, target)
        return target
    if mode == "copy":
        if dst.exists() or _is_junction(dst):
            _remove(dst)
        _copytree(src, dst)
    # none：只导入数据库，不导入媒体
    return None


def _prune_versions(keep: int) -> list[str]:
    """保留最近 keep 个历史快照，删除更早的。active/previous 不在此列。"""
    if keep <= 0:
        return []
    versions = sorted((p for p in xdj_config.versions_dir().iterdir()
                       if p.is_dir() and not _is_junction(p)),
                      key=lambda p: p.name)
    removed = []
    while len(versions) > keep:
        old = versions.pop(0)
        _remove(old)
        removed.append(old.name)
    return removed


def _import_user_data(source: Path) -> list[str]:
    copied = []
    for name in USER_FILES:
        src, dst = source / name, xdj_config.user_path(name)
        if src.is_file() and not dst.exists():
            shutil.copy2(src, dst)
            copied.append(name)
    return copied


def _import_config(source: Path) -> list[str]:
    src = source / "config.toml"
    if not src.is_file():
        return []
    incoming = tomllib.loads(src.read_text(encoding="utf-8"))
    dst = xdj_config.config_file()
    existing = tomllib.loads(dst.read_text(encoding="utf-8")) if dst.is_file() else {}
    missing = [k for k in CONFIG_KEYS if k in incoming and k not in existing]
    if not missing:
        return []
    if dst.is_file():
        body = dst.read_text(encoding="utf-8").rstrip() + "\n\n"
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)
        body = "# 展示站本站配置（不入库）\n"
    for key in missing:
        body += f"{key} = {json.dumps(incoming[key], ensure_ascii=False)}\n"
    dst.write_text(body, encoding="utf-8")
    return missing


def import_package(source: Path, media_mode: str, with_user: bool,
                   keep: int = 2) -> dict:
    source = source.expanduser().resolve()
    if not source.is_dir():
        raise ValueError(f"输入包目录不存在: {source}")

    info = _inspect_db(source / "dramas.db")
    _check_version(info)
    _check_package_manifest(source, info)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = xdj_config.versions_dir() / stamp
    version = base
    n = 1
    while version.exists() or _is_junction(version):
        version = xdj_config.versions_dir() / f"{stamp}-{n}"
        n += 1
    version.mkdir(parents=True)
    print(f"[导入] 版本目录: {version}")

    try:
        # copyfile 而不是 copy2：搜索索引的文件名用 `(mtime_ns, size)` 做版本键，
        # copy2 会把源库的时间戳带进新快照。新旧库大小相同、时间戳又相同时，
        # 索引会认为"库没变"而继续用旧的——搜索静默停在旧内容上。
        shutil.copyfile(source / "dramas.db", version / "dramas.db")

        links: dict[str, str] = {}
        for rel in ("covers", "videos/wugua"):
            target = _media(source / rel, version / rel, media_mode)
            if target is not None:
                links[rel] = str(target)
        if links:
            (version / MEDIA_LINKS).write_text(
                json.dumps(links, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8")

        manifest = {
            "schema_version": info["schema_version"],
            "imported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "media_mode": media_mode,
            "db_sha256": info["sha256"],
            "counts": info["counts"],
            "tables": list(REQUIRED_TABLES),
        }
        (version / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        catalog = xdj_config.catalog_dir()
        active, previous = catalog / "active", catalog / "previous"
        if previous.exists() or _is_junction(previous):
            _remove(previous)
        if active.exists() or _is_junction(active):
            _rename_with_retry(active, previous)
        _rename_with_retry(version, active)
        # 快照换了，搜索索引作废（与上面的 copyfile 双保险）
        search_index.drop_all()
    except Exception:
        # 保留已经准备好的版本目录：切换偶发 WinError 5 时可以手工换名，不必重复制媒体
        print(f"[提示] 版本目录已保留，可手工切换: {version}", file=sys.stderr)
        raise

    result = {
        "version": stamp,
        "schema_version": info["schema_version"],
        "counts": info["counts"],
        "active": str(xdj_config.active_dir()),
        "media_links": links,
        "pruned": _prune_versions(keep),
    }
    if with_user:
        result["user_files_copied"] = _import_user_data(source)
        result["config_keys_copied"] = _import_config(source)
    return result


def relink() -> dict:
    """按 active/media_links.json 重建失效的媒体目录联接。

    爬虫产出目录改名/搬盘后，联接会失效（媒体 404）。修好目标路径后跑一次
    本命令即可恢复，不需要重新导入 189MB 的数据库。
    """
    active = xdj_config.active_dir()
    path = active / MEDIA_LINKS
    if not path.is_file():
        raise ValueError(f"没有 {MEDIA_LINKS}：本次导入未使用 link 模式，无需 relink")
    links = json.loads(path.read_text(encoding="utf-8"))
    if not links:
        raise ValueError(f"{MEDIA_LINKS} 为空：本次导入未使用 link 模式")
    fixed = {}
    for rel, target in links.items():
        t = Path(target)
        if not t.is_dir():
            raise ValueError(f"联接目标不存在: {t}（请先修正 {MEDIA_LINKS} 或重新导入）")
        _junction(active / rel, t)
        fixed[rel] = str(t)
    return fixed


def launcher_hint(root=None):
    """该提示用户点哪个启动脚本。

    绿色包（解压即用）里脚本名是「启动.bat」，源码树里是 start_site.bat。
    按实际存在哪个来答，免得用户照着提示去找一个不存在的文件。
    """
    if root is None:
        here = Path(__file__).resolve().parent
        # 绿色包：<包>/app/import_site_data.py，包根在上一层
        root = here.parent if here.name == "app" else here
    root = Path(root)
    if (root / "启动.bat").exists():
        return "启动.bat"
    return "start_site.bat"


def main() -> int:
    p = argparse.ArgumentParser(description="导入版本化数据快照到展示站自有数据根")
    p.add_argument("--source", default=os.environ.get("XDJ_IMPORT_SOURCE", ""),
                   help="输入包目录（含 dramas.db；也可设 XDJ_IMPORT_SOURCE）")
    p.add_argument("--media-mode", choices=("link", "copy", "none"), default="copy",
                   help="媒体导入方式：copy=完全独立（默认）；link=目录联接（零复制）；none=不导入")
    p.add_argument("--no-user-data", action="store_true",
                   help="不复制人工数据与敏感配置（仅导入 catalog）")
    p.add_argument("--keep", type=int, default=2,
                   help="保留最近 N 个历史快照（默认 2；0 表示不清理）")
    p.add_argument("--relink", action="store_true",
                   help="只重建媒体目录联接（不导入数据库），用于爬虫目录改名/搬盘后修复")
    args = p.parse_args()

    if args.relink:
        try:
            fixed = relink()
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"[relink 失败] {exc}", file=sys.stderr)
            return 1
        print(f"[relink 完成] 已重建 {len(fixed)} 个媒体联接")
        for rel, target in fixed.items():
            print(f"  {rel} -> {target}")
        return 0

    if not args.source:
        p.error("必须用 --source 指定输入包目录（或设置 XDJ_IMPORT_SOURCE）")

    try:
        result = import_package(Path(args.source), args.media_mode,
                                not args.no_user_data, args.keep)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        print(f"[导入失败] {exc}", file=sys.stderr)
        return 1

    print(f"[完成] 版本 {result['version']} 已生效（schema {result['schema_version']}）")
    for table, count in result["counts"].items():
        print(f"  {table}: {count}")
    print(f"  生效目录: {result['active']}")
    print(f"  媒体联接: {result['media_links'] or '（未使用 link 模式）'}")
    if result["pruned"]:
        print(f"  清理旧快照: {', '.join(result['pruned'])}")
    if "user_files_copied" in result:
        print(f"  人工数据补齐: {result['user_files_copied'] or '（已存在，未覆盖）'}")
        print(f"  本站配置补齐: {result['config_keys_copied'] or '（已存在，未覆盖）'}")
    # 绿色包里的启动脚本叫「启动.bat」，源码树里叫 start_site.bat。
    print(f"  可启动服务：{launcher_hint()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
