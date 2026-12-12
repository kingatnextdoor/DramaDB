#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""屏蔽标签的存取层（复刻 favorites.py 的人工数据模式）。

屏蔽清单是展示站自己的人工数据，与收藏 / ED2K 链接库同性质：
- 存本站 data/user/hidden_tags.json（标签 -> 加入时间），剧库重新导入
  永远不会碰它；
- 屏蔽只是"列表里眼不见"：dramas.db 不动，详情页直链、猜你喜欢照常；
- 文件坏掉 / 结构不对就当没有屏蔽，不因为一个手滑的 JSON 让列表挂掉；
- 加入幂等：重复加入同一个标签，保留原来的加入时间；
- 原子写（临时文件 + replace），多线程下用锁串行化。
"""
import json
import threading
from datetime import datetime, timezone, timedelta
from pathlib import Path

import xdj_config

DEFAULT_PATH = xdj_config.user_path("hidden_tags.json")

_LOCK = threading.Lock()

# 东八区 ISO 时间，与 favorites.json 的时间风格一致
_TZ = timezone(timedelta(hours=8))


def _now() -> str:
    return datetime.now(_TZ).isoformat(timespec="seconds")


def _resolve(path) -> Path:
    """路径参数为 None 时取模块级 DEFAULT_PATH（测试里可 monkeypatch）。"""
    return DEFAULT_PATH if path is None else Path(path)


def read_hidden_tags(path=None) -> dict[str, str]:
    """读屏蔽清单（标签 -> 加入时间 ISO 字符串）。坏文件 / 结构不对返回空。"""
    path = _resolve(path)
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
        tag = str(key).strip()
        if tag:
            out[tag] = str(value or "")
    return out


def write_hidden_tags(tags: dict[str, str], path=None) -> None:
    """原子写屏蔽清单。"""
    path = _resolve(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(tags, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    tmp.replace(path)


def add_hidden_tag(tag: str, path=None) -> tuple[bool, str]:
    """把标签加入屏蔽清单。返回 (是否屏蔽, 加入时间)。

    幂等：已屏蔽的再屏蔽一次，保留原加入时间（「什么时候开始不想看到的」
    不该被一次误点改掉）。空白标签直接拒绝。
    """
    tag = (tag or "").strip()
    if not tag:
        return False, ""
    with _LOCK:
        tags = read_hidden_tags(path)
        at = tags.get(tag) or _now()
        tags[tag] = at
        write_hidden_tags(tags, path)
    return True, at


def remove_hidden_tag(tag: str, path=None) -> bool:
    """把标签移出屏蔽清单。返回本次是否真的删了东西（没屏蔽过也算成功）。"""
    tag = (tag or "").strip()
    with _LOCK:
        tags = read_hidden_tags(path)
        at = tags.pop(tag, "")
        if at:
            write_hidden_tags(tags, path)
    return bool(at)


def hidden_tag_count(path=None) -> int:
    return len(read_hidden_tags(path))
