#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""人工收藏的存取层（参考 hgdb 的 favorites.json 设计）。

收藏是展示站自己的人工数据，与 ED2K 链接库同性质：
- 存本站 data/user/favorites.json（uid -> 收藏时间），剧库重新导入
  永远不会碰它；uid 稳定（xduanju:xxxx 格式），导入后收藏依然有效；
- 文件坏掉 / 结构不对就当没有收藏，不因为一个手滑的 JSON 让整站数据出不来；
- 收藏幂等：已收藏过的剧再收藏一次，保留原来的收藏时间（「什么时候开始追的」
  不该被一次误点改掉）；
- 原子写（临时文件 + replace），多线程下用锁串行化。
"""
import json
import threading
from datetime import datetime, timezone, timedelta
from pathlib import Path

import xdj_config

DEFAULT_PATH = xdj_config.user_path("favorites.json")

_LOCK = threading.Lock()

# 东八区 ISO 时间，与库内 last_merge 等字段风格一致
_TZ = timezone(timedelta(hours=8))


def _now() -> str:
    return datetime.now(_TZ).isoformat(timespec="seconds")


def read_favorites(path=DEFAULT_PATH) -> dict[str, str]:
    """读收藏（uid -> 收藏时间 ISO 字符串）。坏文件 / 结构不对返回空。"""
    path = Path(path)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    for key, value in data.items():
        uid = str(key).strip()
        if uid:
            out[uid] = str(value or "")
    return out


def write_favorites(favorites: dict[str, str], path=DEFAULT_PATH) -> None:
    """原子写收藏文件。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(favorites, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    tmp.replace(path)


def save_favorite(uid: str, on: bool = True, path=DEFAULT_PATH) -> tuple[bool, str]:
    """收藏 / 取消收藏。返回 (是否收藏, 收藏时间)；取消时时间为空字符串。

    幂等：已收藏过的再收藏，保留原收藏时间。
    """
    with _LOCK:
        favorites = read_favorites(path)
        if on:
            at = favorites.get(uid) or _now()
            favorites[uid] = at
        else:
            at = favorites.pop(uid, "")
        write_favorites(favorites, path)
    return bool(on), (at if on else "")


def favorite_count(path=DEFAULT_PATH) -> int:
    return len(read_favorites(path))


def mark_favorites(items: list[dict], path=DEFAULT_PATH) -> list[dict]:
    """把收藏状态合并进剧条目列表（就地打 favorite / faved_at 标）。

    只认收藏文件里有的 uid；没收藏的剧补默认值，前端不用判空。
    """
    favorites = read_favorites(path)
    for item in items:
        at = favorites.get(item.get("uid") or "")
        item["favorite"] = at is not None
        item["faved_at"] = at or ""
    return items
