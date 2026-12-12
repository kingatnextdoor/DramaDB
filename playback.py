"""本地视频与在线点播：Range 流、本地 TS 合成 m3u8、HLS 透明反代、点播缓存。

三种播放路径（按优先级）：
  1. 本地 MP4  -> /api/dramas/{uid}/video/{seq}        原生 <video>
  2. 本地 TS   -> /api/dramas/{uid}/local-hls/...      合成 m3u8 交 hls.js
  3. 远端 HLS  -> /api/hls/{uid}/{seq}/...             反代 + 后台整集落盘

协议层（签名 / 分片解密 / 转封装 / 单集下载）在外部包 xdj_wugua，惰性导入：
缺失时只有点播不可用，其余功能不受影响。
"""
from __future__ import annotations

import base64
import json
import re
import threading
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

import xdj_config
from db import db

router = APIRouter()

# ------------------------------ 本地视频文件定位 ------------------------------


def _video_dirs() -> tuple[Path, ...]:
    """读取顺序：配置目录（videos_dir）优先，其次本站缓存目录。"""
    return tuple(dict.fromkeys((xdj_config.videos_dir(), xdj_config.video_cache_dir())))


def local_video_path(uid: str, seq: int) -> Path | None:
    """wugua:xxx + 集号 -> MP4 路径（配置目录与本站缓存依次查找）。"""
    site, _, sid = uid.partition(":")
    if site != "wugua" or not sid or seq <= 0:
        return None
    name = f"{seq:02d}.mp4"
    for base in _video_dirs():
        p = base / sid[:8] / name
        if p.exists() and p.stat().st_size > 0:
            return p
    return None


def local_ts_path(uid: str, seq: int) -> Path | None:
    """wugua:xxx + 集号 -> TS 路径（配置目录与本站缓存依次查找）。"""
    site, _, sid = uid.partition(":")
    if site != "wugua" or not sid or seq <= 0:
        return None
    name = f"{seq:02d}.ts"
    for base in _video_dirs():
        p = base / sid[:8] / name
        if p.exists() and p.stat().st_size > 0:
            return p
    return None


def _local_ts_duration(uid: str, seq: int) -> float:
    """本地 TS 的播放时长（秒），给合成 m3u8 的 EXTINF 用。

    三级来源：下载时落盘的 {seq}.json 元数据（最准）->
    dramas.db 的 duration_seconds -> 120s 保守兜底。
    hls.js 用 EXTINF 建时间轴，误差只影响进度条刻度，不影响播放。
    """
    site, _, sid = uid.partition(":")
    if site == "wugua" and sid:
        name = f"{seq:02d}.json"
        for base in _video_dirs():
            meta = base / sid[:8] / name
            try:
                d = json.loads(meta.read_text(encoding="utf-8")).get("duration")
                if d and float(d) > 0:
                    return float(d)
            except (OSError, ValueError, AttributeError):
                pass
    try:
        with db() as con:
            row = con.execute(
                "SELECT duration_seconds FROM episodes WHERE uid = ? AND seq = ?",
                (uid, seq),
            ).fetchone()
            if row and row[0] and float(row[0]) > 0:
                return float(row[0])
    except Exception:  # noqa: BLE001   db 不存在等：不影响播放，走兜底
        pass
    return 120.0


def file_range_response(path: Path, media_type: str, request: Request):
    """本地文件 Range 206 流式响应（浏览器拖动进度条必需）。"""
    size = path.stat().st_size
    range_header = request.headers.get("range") or ""
    m = re.match(r"bytes=(\d*)-(\d*)", range_header)
    if m and (m.group(1) or m.group(2)):
        start = int(m.group(1) or 0)
        end = int(m.group(2)) if m.group(2) else min(start + 4 * 1024 * 1024, size) - 1
        end = min(end, size - 1)
        if start > end or start >= size:
            raise HTTPException(416, "Range 越界")
    else:
        start, end = 0, size - 1

    def _iter():
        with path.open("rb") as f:
            f.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                chunk = f.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    return StreamingResponse(
        _iter(), status_code=206 if (start, end) != (0, size - 1) else 200,
        media_type=media_type,
        headers={
            "Content-Range": f"bytes {start}-{end}/{size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(end - start + 1),
        },
    )


def mark_local_videos(uid: str, episodes: list[dict]) -> None:
    """给分集列表打 local 标记（本地有 MP4 或 TS 都可在线播放）。"""
    for ep in episodes:
        seq = int(ep.get("seq") or 0)
        ep["local"] = (local_video_path(uid, seq) is not None
                       or local_ts_path(uid, seq) is not None)


# ------------------------------ 本地播放端点 ------------------------------


@router.get("/api/dramas/{uid}/video/{seq}")
def drama_video(uid: str, seq: int, request: Request):
    """本地视频流：支持 Range（浏览器拖动进度条必需）。仅 wugua 已下载剧集。"""
    path = local_video_path(uid, seq)
    if path is None:
        raise HTTPException(404, "该集没有本地视频（未下载或不可访问）")
    return file_range_response(path, "video/mp4", request)


@router.get("/api/dramas/{uid}/local-hls/{seq}/playlist.m3u8")
def local_hls_playlist(uid: str, seq: int):
    """本地 TS 合成 m3u8：整个 TS 当一个 VOD 分片，交给 hls.js 播。

    本地 TS 是 HLS 分片解密后的明文合并产物，内容与源站完全一致；
    不需要重新切分片（18MB 量级一次拉取在本地毫秒级），也不需要密钥重写。
    前端 hls.js 与远端 HLS 走同一套代码，零改动。
    """
    ts = local_ts_path(uid, seq)
    if ts is None:
        raise HTTPException(404, "该集没有本地 TS（未下载或不可访问）")
    dur = _local_ts_duration(uid, seq)
    from urllib.parse import quote
    u = quote(uid, safe="")
    body = (
        "#EXTM3U\n"
        "#EXT-X-VERSION:3\n"
        f"#EXT-X-TARGETDURATION:{max(1, int(dur) + 1)}\n"
        f"#EXTINF:{dur:.3f},\n"
        f"/api/dramas/{u}/local-hls/{seq}/seg.ts\n"
        "#EXT-X-ENDLIST\n"
    )
    return Response(body, media_type="application/vnd.apple.mpegurl")


@router.get("/api/dramas/{uid}/local-hls/{seq}/seg.ts")
def local_hls_segment(uid: str, seq: int, request: Request):
    """本地 TS 分片流（Range 206）。明文 TS，直接 video/MP2T 返回。"""
    ts = local_ts_path(uid, seq)
    if ts is None:
        raise HTTPException(404, "该集没有本地 TS（未下载或不可访问）")
    return file_range_response(ts, "video/MP2T", request)


# --------------------- HLS 在线点播（未下载分集边下边播） ---------------------
#
# 点击未本地化的 wugua 分集时：
#   1. /stream/{seq} 实时取签名（约 2h TTL），返回反代入口 master.m3u8；
#   2. /hls/... 透明转发 m3u8/TS 分片/密钥——分片相对路径拼回签名前缀，
#      绝对 URL（hls-key 密钥）重写成 k/<base64url> 走本代理并补 apikey 头；
#   3. 前端 hls.js 边下边解密播放，首帧 1~3 秒；
#   4. 首次点播同时后台整集下载+转封装落盘，下次同集走本地 MP4 秒开。

_HLS_TTL = 6000                     # 签名有效期约 2h，留余量提前刷新
_hls_state: dict[tuple[str, int], dict] = {}
_hls_lock = threading.Lock()
_hls_caching: set[tuple[str, int]] = set()
_wugua_dl = None                    # 惰性导入 xdj_wugua（复用会话/下载器）


def _dl():
    """惰性导入协议层并按本站配置注入密钥。

    只播本地文件、从不点播的部署不会走到这里，因此不需要 wugua_key；
    缺少密钥时在真正请求源站 API 处报错，不影响站点启动。
    协议层包缺失时转成 503，避免端点直接抛 500 堆栈。
    """
    global _wugua_dl
    if _wugua_dl is None:
        try:
            import xdj_wugua as _m
        except ImportError as exc:
            raise HTTPException(
                503,
                "在线点播依赖缺失：请先安装协议层包 xdj_wugua"
                "（pip install -e <xdj_wugua 所在目录>，见 README）。"
                "本地已下载的视频不受影响。",
            ) from exc
        _m.configure(api_key=xdj_config.wugua_key(),
                     clash=xdj_config.wugua_clash())
        _wugua_dl = _m
    return _wugua_dl


def _episode_order(sid: str, seq: int) -> int | None:
    """display_no(seq) -> item_order（series-media-url 要的是后者）。"""
    d = _dl().api_get(f"/functions/v1/bundle-detail?bundle_id={sid}").json()
    items = [i for i in (d.get("items") or [])
             if (i.get("type") or "video") == "video"]
    for it in items:
        try:
            if int(it.get("display_no") or 0) == seq:
                return int(it.get("item_order") or 0)
        except (TypeError, ValueError):
            continue
    for it in items:
        try:
            if int(it.get("item_order") or 0) == seq:
                return seq
        except (TypeError, ValueError):
            continue
    return None


def _fresh_signature(sid: str, seq: int, order: int) -> dict:
    m = _dl().api_get(
        f"/functions/v1/series-media-url?bundle_id={sid}&episode_order={order}"
    ).json()
    url = m.get("url") or ""
    if not url:
        raise HTTPException(404, "源站未返回播放地址（该集可能不可访问）")
    return {"base": url, "expires": time.time() + _HLS_TTL}


def _hls_signature(uid: str, sid: str, seq: int) -> dict:
    """取当前有效签名，过期自动刷新。"""
    with _hls_lock:
        st = _hls_state.get((uid, seq))
    if st and st["expires"] > time.time():
        return st
    order = _episode_order(sid, seq)
    if order is None:
        raise HTTPException(404, "分集不存在")
    st = _fresh_signature(sid, seq, order)
    with _hls_lock:
        _hls_state[(uid, seq)] = st
    return st


def _cache_worker(uid: str, sid: str, order: int, seq: int) -> None:
    try:
        if not local_video_path(uid, seq):
            dest = xdj_config.video_cache_dir() / sid[:8]
            dest.mkdir(parents=True, exist_ok=True)
            if local_ts_path(uid, seq):
                # 只有旧版 TS（没转封装）：补一次 remux，升级为 MP4 优先路径
                _dl().remux_to_mp4(local_ts_path(uid, seq))
            else:
                _dl().download_episode(sid, order, seq, dest)
    except Exception as exc:
        print(f"[点播缓存] {uid} #{seq} 后台下载失败: {type(exc).__name__}: {str(exc)[:120]}", flush=True)
    finally:
        with _hls_lock:
            _hls_caching.discard((uid, seq))


@router.get("/api/dramas/{uid}/stream/{seq}")
def drama_stream(uid: str, seq: int):
    """点播入口，三级选择：
    本地 MP4 -> 原生直播；本地 TS -> 合成 m3u8 交 hls.js 播本地；
    都没有 -> 远端 HLS 反代 + 后台整集落盘缓存。"""
    site, _, sid = uid.partition(":")
    if site != "wugua" or not sid or seq <= 0:
        raise HTTPException(404, "仅 wugua 支持在线点播")
    if local_video_path(uid, seq):
        return {"type": "local", "url": f"/api/dramas/{uid}/video/{seq}"}
    if local_ts_path(uid, seq):
        return {"type": "hls", "local_ts": True,
                "url": f"/api/dramas/{uid}/local-hls/{seq}/playlist.m3u8"}
    st = _hls_signature(uid, sid, seq)
    # 顺手后台落盘缓存：首次点播时整集下载+转封装，与批量下载共用 state/文件
    with _hls_lock:
        if (uid, seq) not in _hls_caching and not local_ts_path(uid, seq):
            _hls_caching.add((uid, seq))
            order = _episode_order(sid, seq)
            if order is not None:
                threading.Thread(
                    target=_cache_worker, args=(uid, sid, order, seq),
                    daemon=True,
                ).start()
    return {"type": "hls", "url": f"/api/hls/{uid}/{seq}/master.m3u8"}


_ABS_URL = re.compile(r'https?://[^\s",]+')


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _b64u_decode(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


@router.get("/api/hls/{uid}/{seq}/{path:path}")
def hls_proxy(uid: str, seq: int, path: str):
    """HLS 透明反代：master/变体清单、TS 分片、AES 密钥统一走这里。"""
    site, _, sid = uid.partition(":")
    if site != "wugua" or not sid or seq <= 0:
        raise HTTPException(404, "仅 wugua 支持在线点播")
    st = _hls_signature(uid, sid, seq)
    base = st["base"]

    if path == "master.m3u8":
        url = base
    elif path.startswith("k/"):                     # 清单里重写过的绝对 URL
        url = _b64u_decode(path[2:]).decode("utf-8", "replace")
    else:                                           # 相对路径：拼回签名前缀
        url = urljoin(base, path)

    if ".m3u8" in urlsplit(url).path:               # 清单：文本重写
        r = _dl().cdn_get(url, timeout=30)
        if r.status_code == 403:
            raise HTTPException(403, "签名失效，请重新点击分集")
        r.raise_for_status()
        text = _ABS_URL.sub(
            lambda mo: f"k/{_b64u(mo.group(0).encode())}", r.text)
        return Response(text, media_type="application/vnd.apple.mpegurl")

    if "/functions/v1/hls-key" in url:              # AES 密钥：走 API 会话补头
        p = urlsplit(url)
        r = _dl().api_get(p.path + ("?" + p.query if p.query else ""))
    else:                                           # TS 分片：走 CDN 会话
        r = _dl().cdn_get(url, timeout=90)
        if r.status_code == 403:
            raise HTTPException(403, "签名失效，请重新点击分集")
        r.raise_for_status()
    mime = r.headers.get("content-type") or "application/octet-stream"
    return Response(r.content, media_type=mime)
