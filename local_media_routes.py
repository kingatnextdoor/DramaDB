"""本地视频库（ED2K 下载目录）端点：配置目录、后台扫描、文件播放。

扫描是后台线程 + 前端轮询进度（/api/local-media/status），接口本身秒回。
数据落在 ed2k.sqlite3 的 local_* 表里（人工数据，导入永不覆盖）。
"""
from __future__ import annotations

import threading

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

import app_config
import local_media
from playback import file_range_response

router = APIRouter()

_LOCAL_REPO: local_media.LocalMediaRepo | None = None
_LOCAL_SCAN = {"running": False, "pct": 0, "done": 0, "total": 0,
               "error": "", "result": None}


def get_local_repo() -> local_media.LocalMediaRepo:
    global _LOCAL_REPO
    if _LOCAL_REPO is None:
        _LOCAL_REPO = local_media.LocalMediaRepo(app_config.ED2K_DB)
    return _LOCAL_REPO


def reset_repo() -> None:
    """命令行覆盖 ED2K 库路径后重建连接。"""
    global _LOCAL_REPO
    _LOCAL_REPO = None


def _scan_worker(root: str) -> None:
    """后台扫描：状态写进 _LOCAL_SCAN，前端轮询 /api/local-media/status 看进度。"""
    def progress(pct, done, total):
        _LOCAL_SCAN.update(pct=pct, done=done, total=total)
    try:
        result = get_local_repo().scan(root, progress=progress,
                                       dramas_db=app_config.DB_PATH)
        _LOCAL_SCAN["result"] = result
        _LOCAL_SCAN["error"] = ""
    except Exception as e:  # noqa: BLE001  扫描失败要把原因传回前端
        _LOCAL_SCAN["error"] = str(e)
    finally:
        _LOCAL_SCAN["running"] = False


def start_scan(root: str) -> None:
    if _LOCAL_SCAN["running"]:
        raise HTTPException(409, "正在扫描中，请稍候")
    _LOCAL_SCAN.update(running=True, pct=0, done=0, total=0, error="", result=None)
    threading.Thread(target=_scan_worker, args=(root,), daemon=True).start()


class LocalMediaConfigBody(BaseModel):
    root: str


class LocalDramaIgnoreBody(BaseModel):
    file_id: int


@router.post("/api/local-media/drama-ignore")
def local_drama_ignore(body: LocalDramaIgnoreBody):
    """忽略一条反向匹配（文件名自动猜的剧不对，从详情页就地摘掉）。"""
    get_local_repo().ignore_drama(body.file_id)
    return {"ok": True, "file_id": body.file_id}


@router.get("/api/local-media/status")
def local_media_status():
    return {
        **get_local_repo().status(),
        "scan": dict(_LOCAL_SCAN),
    }


@router.post("/api/local-media/config")
def local_media_config(body: LocalMediaConfigBody):
    """填写/修改本地视频目录并立即重扫（后台线程，接口秒回）。"""
    root = (body.root or "").strip()
    if not root:
        raise HTTPException(400, "目录不能为空")
    get_local_repo().set_config("media_dir", root)
    start_scan(root)
    return {"ok": True, "root": root, "scanning": True}


@router.post("/api/local-media/rescan")
def local_media_rescan():
    """用已保存的目录重新扫描（下载完新文件后点一下）。"""
    root = get_local_repo().media_dir
    if not root:
        raise HTTPException(400, "还没设置本地视频目录")
    start_scan(root)
    return {"ok": True, "root": root, "scanning": True}


@router.get("/media/{file_id}")
def media_play(file_id: int, request: Request):
    """本地 ED2K 视频流：Range 206，浏览器可拖进度条。"""
    found = get_local_repo().path_for(file_id)
    if found is None:
        raise HTTPException(404, "本地文件不存在或路径不安全")
    path, mime = found
    return file_range_response(path, mime, request)


@router.get("/media/{file_id}/download")
def media_download(file_id: int):
    """浏览器不支持的格式（mkv/rmvb 等）走下载链接（格式问题选 A：不转码）。"""
    found = get_local_repo().path_for(file_id)
    if found is None:
        raise HTTPException(404, "本地文件不存在或路径不安全")
    path, mime = found
    return FileResponse(path, media_type=mime, filename=path.name)
