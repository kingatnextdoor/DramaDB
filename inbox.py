#!/usr/bin/env python3
"""data/inbox 投递箱：把批次包放进去，站点自己应用。

分工
----
    apply_delta.py   合并一个批次。逻辑正确，但要人解压到对的位置、敲对那行命令
    inbox.py         扫描文件夹 → 解压 → 按序应用 → 归档。站点在后台自己跑

这一层存在的唯一理由：把「用户动作」换成「丢一个文件进文件夹」。位置、顺序、
归档、报错全部由程序承担，用户不需要知道 `apply_delta.py` 的存在。

只吃 `kind == "delta"` 的包
--------------------------
全量包仍然走 `import_site_data.py`：它要换整个 active 目录（rename 目录时
Windows 不允许有打开的文件句柄），必须停站，不在这一层的职责里。识别到全量包
会明确报错并挪到 `failed/`，免得用户以为已经导进去了。

失败不碰当前库
--------------
合并走 `<db>.delta.tmp` + `os.replace`（沿用 apply_delta 的机制），所以任何一步
失败时 `active/` 一个字节都不变。唯一例外是「批次不连续」——那不算失败，包
**留在 inbox** 里，等缺的那批到了下一轮扫描自动重试。
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path

import apply_delta
import xdj_config

DONE = "done"
FAILED = "failed"
WORK = ".work"

# 解压炸弹兜底：正常批次包解开也就几十 MB，2 GB 已经是三个数量级的余量
MAX_UNCOMPRESSED = 2 * 1024 ** 3
# 包里 manifest.json 最多允许出现在一层子目录下（delta-000123/manifest.json）
MAX_DEPTH = 2

ENV_INTERVAL = "XDJ_INBOX_INTERVAL"

_lock = threading.Lock()
_state: dict = {"scanning": False, "last_error": None, "last_result": None}


class InboxError(Exception):
    """这个包不该被自动应用：格式不对、位置不对、内容不对。"""


# ---------------------------------------------------------------------------
# 路径与配置

def inbox_dir(create: bool = False) -> Path:
    """投递箱目录：`<data>/inbox`。

    默认不创建——站点每次启动都建一个空文件夹没必要，而且测试里会污染仓库。
    只有真的要往里放东西（打包时）或写归档时才建。
    """
    p = xdj_config.data_dir() / "inbox"
    if create:
        p.mkdir(parents=True, exist_ok=True)
    return p


def interval() -> float:
    """自动扫描间隔（秒）。0 表示关掉后台扫描，只保留启动时扫一次。"""
    raw = os.environ.get(ENV_INTERVAL, "").strip()
    if not raw:
        return 60.0
    try:
        return max(0.0, float(raw))
    except ValueError:
        return 60.0


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# 找到包里的 manifest

def _manifest_in(root: Path) -> Path | None:
    """在 root 下找 manifest.json，最多下探一层。"""
    direct = root / "manifest.json"
    if direct.is_file():
        return direct
    for child in sorted(root.iterdir()):
        if child.is_dir() and child.name not in (DONE, FAILED, WORK):
            p = child / "manifest.json"
            if p.is_file():
                return p
    return None


def _entries(root: Path) -> list[Path]:
    """待处理的条目：zip 或目录。done/failed/.work 和点开头的都跳过。"""
    out = []
    for p in sorted(root.iterdir()):
        if p.name in (DONE, FAILED, WORK) or p.name.startswith("."):
            continue
        if p.is_file() and p.suffix.lower() == ".zip":
            out.append(p)
        elif p.is_dir():
            out.append(p)
    return out


def _check_members(zf: zipfile.ZipFile) -> None:
    """挡路径穿越与解压炸弹。

    zip 里的文件名是攻击面：`../../app/api.py` 这种能写到数据根外面去。
    """
    total = 0
    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        parts = Path(name).parts
        if name.startswith("/") or ".." in parts:
            raise InboxError(f"包里有越界路径，拒绝解压：{info.filename}")
        if parts and parts[0].endswith(":"):
            raise InboxError(f"包里有绝对路径，拒绝解压：{info.filename}")
        total += info.file_size
    if total > MAX_UNCOMPRESSED:
        raise InboxError(
            f"包解开后 {total / 1024 ** 3:.1f} GB，超过 {MAX_UNCOMPRESSED / 1024 ** 3:.0f} GB 上限，"
            "疑似损坏或不是数据包")


def _extract(entry: Path, root: Path) -> Path:
    """把 zip 解到 `<inbox>/.work/<名字>/`，返回解出来的根目录。"""
    dest = root / WORK / entry.stem
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(entry) as zf:
            _check_members(zf)
            zf.extractall(dest)
    except zipfile.BadZipFile as exc:
        raise InboxError(f"压缩包损坏：{exc}") from exc
    return dest


def _locate(entry: Path, root: Path) -> tuple[Path, dict]:
    """定位包目录与 manifest。返回 (含 manifest 的目录, manifest 内容)。"""
    base = entry if entry.is_dir() else _extract(entry, root)
    mf = _manifest_in(base)
    if mf is None:
        raise InboxError("这个文件夹里没有 manifest.json，不是批次包")
    try:
        manifest = json.loads(mf.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise InboxError(f"manifest.json 读不出来：{exc}") from exc
    if not isinstance(manifest, dict):
        raise InboxError("manifest.json 不是对象")
    return mf.parent, manifest


# ---------------------------------------------------------------------------
# 应用

def _apply(pkg: Path, manifest: dict) -> dict:
    kind = str(manifest.get("kind") or "").strip()
    if kind != "delta":
        raise InboxError(
            "这不是增量批次包（manifest.kind 不是 delta）。"
            "全量包请用 DramaDB 文件夹里的「导入数据.bat」——它要换整个 active 目录，必须停站")
    return apply_delta.apply(pkg)


def _summary(entry: Path, result: dict, seq_after) -> str:
    if not result.get("changed", True):
        return f"[{_now()}] SKIP {entry.name}\n{result.get('reason') or '已应用过'}"
    counts = result.get("counts") or {}
    detail = "  ".join(f"{k}={v}" for k, v in counts.items() if v)
    return (
        f"[{_now()}] OK {entry.name}\n"
        f"seq={result.get('seq')} base_seq={result.get('base_seq')} "
        f"applied_seq={seq_after}\n"
        f"{detail or '无变化'}"
    )


def _archive(root: Path, entry: Path, ok: bool, text: str) -> None:
    """把处理完的条目挪进 done/ 或 failed/，旁边写一份同名 .log。"""
    target = root / (DONE if ok else FAILED)
    target.mkdir(parents=True, exist_ok=True)
    dest = target / entry.name
    if dest.exists():
        stamp = datetime.now().strftime("%H%M%S")
        dest = target / f"{entry.stem}-{stamp}{entry.suffix}"
    try:
        shutil.move(str(entry), str(dest))
    except OSError:
        # 挪不动（被占用）就只留日志，包还在 inbox 里，下一轮会再试一次
        pass
    try:
        (target / f"{entry.name}.log").write_text(text + "\n", encoding="utf-8")
    except OSError:
        pass


def _drop_work(root: Path, entry: Path) -> None:
    shutil.rmtree(root / WORK / entry.stem, ignore_errors=True)


def scan() -> dict:
    """扫一遍投递箱，能应用的全部应用。返回本轮汇总。

    并发保护：正在扫的时候第二次调用直接返回 busy，不排队也不重复应用。
    """
    if not _lock.acquire(blocking=False):
        return {"busy": True, "applied": [], "failed": [], "pending": []}
    _state["scanning"] = True
    applied: list[dict] = []
    failed: list[dict] = []
    pending: list[dict] = []
    try:
        root = inbox_dir()
        if not root.is_dir():
            return {"busy": False, "applied": [], "failed": [], "pending": []}

        for entry in _entries(root):
            try:
                pkg, manifest = _locate(entry, root)
            except InboxError as exc:
                _archive(root, entry, False, f"[{_now()}] FAILED {entry.name}\n{exc}")
                failed.append({"name": entry.name, "error": str(exc)})
                continue

            try:
                result = _apply(pkg, manifest)
            except InboxError as exc:
                _archive(root, entry, False, f"[{_now()}] FAILED {entry.name}\n{exc}")
                failed.append({"name": entry.name, "error": str(exc)})
                _drop_work(root, entry)
                continue
            except apply_delta.DeltaError as exc:
                msg = str(exc)
                if "批次不连续" in msg:
                    # 不是失败：缺的那批到了会自动重试，所以包留在原地
                    _state["last_error"] = msg
                    pending.append({"name": entry.name, "reason": msg})
                    _drop_work(root, entry)
                    continue
                _archive(root, entry, False, f"[{_now()}] FAILED {entry.name}\n{msg}")
                failed.append({"name": entry.name, "error": msg})
                _drop_work(root, entry)
                continue
            except (OSError, ValueError, sqlite3.Error) as exc:
                msg = f"{type(exc).__name__}: {exc}"
                _archive(root, entry, False, f"[{_now()}] FAILED {entry.name}\n{msg}")
                failed.append({"name": entry.name, "error": msg})
                _drop_work(root, entry)
                continue

            # 应用成功后本地 applied_seq 就是本批 seq；跳过的包保持原值。
            # apply_delta 的 `applied_seq` 是"应用前"的值，别拿它当结果。
            if result.get("changed", True):
                seq_after = result.get("applied_seq_after") or result.get("seq")
            else:
                seq_after = result.get("applied_seq")
            _archive(root, entry, True, _summary(entry, result, seq_after))
            applied.append({"name": entry.name,
                            "applied_seq": seq_after,
                            "counts": result.get("counts") or {}})
            _state["last_error"] = None
            _drop_work(root, entry)

        result = {"busy": False, "applied": applied, "failed": failed, "pending": pending}
        _state["last_result"] = result
        return result
    finally:
        _state["scanning"] = False
        _lock.release()


def scan_async() -> None:
    """后台扫一遍（启动钩子里用，别让首个请求等解压）。"""

    def run():
        try:
            scan()
        except Exception as exc:  # 后台线程不能把异常抛给解释器
            print(f"[inbox] 扫描异常：{type(exc).__name__}: {exc}", flush=True)

    threading.Thread(target=run, daemon=True, name="inbox-scan").start()


def start_watcher(seconds: float | None = None) -> threading.Thread | None:
    """后台定时扫描。seconds <= 0 时不起线程（测试和离线排查用）。"""
    wait = interval() if seconds is None else seconds
    if wait <= 0:
        return None

    def loop():
        while True:
            time.sleep(wait)
            try:
                scan()
            except Exception as exc:
                print(f"[inbox] 扫描异常：{type(exc).__name__}: {exc}", flush=True)

    t = threading.Thread(target=loop, daemon=True, name="inbox-watcher")
    t.start()
    return t


# ---------------------------------------------------------------------------
# 状态

def _history(root: Path, sub: str) -> int:
    d = root / sub
    if not d.is_dir():
        return 0
    return sum(1 for p in d.iterdir() if p.suffix.lower() == ".log")


def _latest_failed(root: Path) -> str | None:
    d = root / FAILED
    if not d.is_dir():
        return None
    logs = sorted((p for p in d.iterdir() if p.suffix.lower() == ".log"),
                  key=lambda p: p.stat().st_mtime, reverse=True)
    if not logs:
        return None
    try:
        text = logs[0].read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return lines[-1][:300] if lines else None


def status() -> dict:
    """给 /api/data-status 用的快照。不碰剧库，只读 manifest 和目录。"""
    root = inbox_dir()
    manifest: dict = {}
    try:
        manifest = json.loads(xdj_config.manifest_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        manifest = {}
    counts = manifest.get("counts") or {}
    db = xdj_config.db_path()
    return {
        "database": {
            "path": str(db),
            "exists": db.is_file(),
            "dramas": counts.get("dramas"),
            "episodes": counts.get("episodes"),
            "applied_seq": manifest.get("applied_seq"),
            "applied_batch": manifest.get("applied_batch"),
            "applied_at": manifest.get("applied_at"),
            "imported_at": manifest.get("imported_at"),
        },
        "inbox": {
            "dir": str(root),
            "enabled": interval() > 0,
            "pending": [p.name for p in _entries(root)] if root.is_dir() else [],
            "done": _history(root, DONE),
            "failed": _history(root, FAILED),
            "scanning": _state["scanning"],
            "last_error": _state["last_error"] or _latest_failed(root),
        },
    }
