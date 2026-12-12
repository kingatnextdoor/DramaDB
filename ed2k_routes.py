"""ED2K 链接库端点（独立 data/user/ed2k.sqlite3）。

约定：写操作只允许进链接库，dramas.db 始终只读。
人工绑定 / 忽略标记（method=manual）匹配引擎永不覆盖。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

import app_config
from db import db, invalidate_ed2k_uid_cache
from ed2kdb import Ed2kRepo
from local_media_routes import get_local_repo

router = APIRouter()

_ED2K_REPO: Ed2kRepo | None = None


def get_ed2k_repo() -> Ed2kRepo:
    global _ED2K_REPO
    if _ED2K_REPO is None:
        _ED2K_REPO = Ed2kRepo(app_config.ED2K_DB)
    return _ED2K_REPO


def reset_repo() -> None:
    """命令行覆盖 ED2K 库路径后重建连接。"""
    global _ED2K_REPO
    _ED2K_REPO = None


def _run_match() -> dict | None:
    """对链接库重跑匹配引擎（人工决策不受影响），返回按组状态汇总。"""
    try:
        from match_ed2k import run as match_run
        out = match_run(get_ed2k_repo(), app_config.DB_PATH)
    except (FileNotFoundError, ImportError):
        return None
    invalidate_ed2k_uid_cache()
    counts: dict[str, int] = {}
    for r in out["results"].values():
        counts[r["status"]] = counts.get(r["status"], 0) + 1
        if r.get("method") == "auto":
            counts["auto"] = counts.get("auto", 0) + 1
    return counts


class Ed2kImportBody(BaseModel):
    text: str
    filename: str = ""


class Ed2kMatchBody(BaseModel):
    uid: str | None = None      # 传 uid = 人工绑定到该剧（method=manual）
    status: str | None = None   # 或直接改状态：ignored
    note: str = ""


@router.get("/api/dramas/{uid}/ed2k")
def drama_ed2k(uid: str):
    """这部剧的 ED2K 资源：绑定优先（含跨站同剧），否则剧名逐档降级搜索。"""
    repo = get_ed2k_repo()
    if not repo.exists():
        return {"available": False, "error": "链接库不存在，先导入 ED2K 清单"}
    with db() as con:
        row = con.execute("SELECT title FROM dramas WHERE uid = ?", (uid,)).fetchone()
    if row is None:
        raise HTTPException(404, f"未找到剧: {uid}")
    result = repo.search_for_drama(uid, row["title"] or "")
    result["available"] = True
    # 每条 ED2K 资源附加「本地文件能不能播」的信息（没配目录/没匹配到就给 reason）
    local_repo = get_local_repo()
    result["local"] = local_repo.status()
    for it in result["items"]:
        it["local"] = local_repo.locate(it["hash"])
    # 反向匹配兜底：链接库里没这条链接、但本地文件名能反查到本剧的文件，
    # 合成 source=local 的虚拟条目混排进来（同一文件已被链接条目占用的让位）。
    # 本地文件只绑在反向匹配时的一个 uid 上；同一部剧跨站有多个副本（uid），
    # 按归一化剧名把同剧兄弟 uid 的条目也一并找出，否则别的副本页看不到。
    used_files = {(it.get("local") or {}).get("file_id")
                  for it in result["items"] if it.get("local")}
    from ed2k import normalize_title
    key = normalize_title(row["title"] or "")
    with db() as con:
        sibling_uids = [r["uid"] for r in con.execute("SELECT uid, title FROM dramas").fetchall()
                        if r["uid"] != uid and normalize_title(r["title"] or "") == key]
    extra = local_repo.drama_items([uid, *sibling_uids], exclude_file_ids=used_files)
    if extra:
        result["items"] = sorted(
            result["items"] + extra,
            key=lambda it: (it.get("episode") is None, it.get("episode") or 0))
        result["local_only"] = len(extra)
    return result


@router.get("/api/ed2k")
def ed2k_list(
    q: str | None = Query(None, max_length=100, description="搜剧名/文件名/HASH"),
    status: str | None = Query(None, description="matched/auto/unmatched/ignored/pending"),
    stale: bool | None = Query(None, description="只看来源里已消失的"),
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=500),
):
    """链接库管理列表（按剧名/集数排序）。"""
    payload = get_ed2k_repo().list_links(q=q or "", status=status,
                                         stale=stale, page=page, size=size)
    payload["stats"] = get_ed2k_repo().stats()
    return payload


@router.get("/api/ed2k/groups")
def ed2k_groups():
    """按剧名分组的概览（组内条数/集号范围/体积/状态分布）。"""
    return {"groups": get_ed2k_repo().title_groups()}


@router.get("/api/ed2k/stats")
def ed2k_stats():
    return get_ed2k_repo().stats()


@router.get("/api/ed2k/batches")
def ed2k_batches():
    return {"batches": get_ed2k_repo().batches()}


@router.post("/api/ed2k/import")
def ed2k_import(body: Ed2kImportBody):
    """导入一段 ED2K 文本（粘贴或前端读好的文件内容），导入后自动重跑匹配。"""
    if not body.text.strip():
        raise HTTPException(400, "内容为空")
    try:
        result = get_ed2k_repo().import_text(
            body.text, filename=body.filename or "粘贴导入")
    except ValueError as e:
        raise HTTPException(400, str(e))
    result["match"] = _run_match()
    invalidate_ed2k_uid_cache()
    return result


@router.post("/api/ed2k/rematch")
def ed2k_rematch():
    """手动重跑匹配引擎（导入新快照之后用）。"""
    summary = _run_match()
    if summary is None:
        raise HTTPException(503, "dramas.db 不存在，先运行 import_site_data.py")
    return {"ok": True, "match": summary, "stats": get_ed2k_repo().stats()}


@router.post("/api/ed2k/{digest}/match")
def ed2k_set_match(digest: str, body: Ed2kMatchBody):
    """人工纠错：绑定到某部剧，或标记忽略。写 method=manual，匹配引擎不覆盖。"""
    repo = get_ed2k_repo()
    if body.uid:
        with db() as con:
            row = con.execute("SELECT title FROM dramas WHERE uid = ?",
                              (body.uid,)).fetchone()
        if row is None:
            raise HTTPException(404, f"未找到剧: {body.uid}")
        changed = repo.set_match(
            digest, status="matched", uid=body.uid, method="manual", score=1.0,
            candidates=[{"uid": body.uid, "title": row["title"],
                         "score": 1.0, "method": "manual"}],
            note=body.note)
    elif body.status == "ignored":
        changed = repo.set_match(digest, status="ignored", method="manual",
                                 note=body.note)
    else:
        raise HTTPException(400, "需要 uid（人工绑定）或 status=ignored")
    if not changed:
        invalidate_ed2k_uid_cache()
        raise HTTPException(404, f"未找到链接: {digest}")
    invalidate_ed2k_uid_cache()
    return {"ok": True, "stats": repo.stats()}


@router.delete("/api/ed2k/batch/{batch_id}")
def ed2k_delete_batch(batch_id: int):
    """整批撤销（批次记录保留）。"""
    deleted = get_ed2k_repo().delete_batch(batch_id)
    if not deleted:
        raise HTTPException(404, f"批次无链接或不存在: {batch_id}")
    invalidate_ed2k_uid_cache()
    return {"ok": True, "deleted": deleted, "stats": get_ed2k_repo().stats()}


@router.delete("/api/ed2k/{digest}")
def ed2k_delete_link(digest: str):
    deleted = get_ed2k_repo().delete_link(digest)
    invalidate_ed2k_uid_cache()
    if not deleted:
        raise HTTPException(404, f"未找到链接: {digest}")
    return {"ok": True, "deleted": deleted, "stats": get_ed2k_repo().stats()}


@router.get("/api/ed2k/export")
def ed2k_export(q: str | None = None, status: str | None = None):
    """导出纯文本（一行一条），可直接喂下载器。"""
    text = get_ed2k_repo().export_text(q=q or "", status=status)
    return PlainTextResponse(text, media_type="text/plain; charset=utf-8")
