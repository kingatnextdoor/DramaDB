#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""剧标签的人工修改（覆盖层，复刻 favorites.py 的人工数据模式）。

标签编辑是"覆盖"而不是"改写"：
- 爬来的原始标签留在 dramas.db 里不动，人工修改存本站
  data/user/tag_edits.json（uid -> [标签...]），剧库重新导入后 uid
  不变、人工标签依然生效；
- 整份覆盖语义（hgdb 同款）：保存时把这部剧的标签列表整体替换；
- 只影响这部剧本身：改名不联动其他剧的同名标签（避免批量误改）；
- 与屏蔽标签并存：API 返回生效标签后，屏蔽按生效标签判定；
- 文件坏掉 / 结构不对就当没有编辑，不因为一个手滑的 JSON 让整站挂掉；
- 原子写（临时文件 + replace），多线程下用锁串行化。
"""
import json
import threading
from pathlib import Path

import xdj_config

DEFAULT_PATH = xdj_config.user_path("tag_edits.json")

# 与前端提示保持一致的上限（前端拦一道，后端兜底）
MAX_TAGS = 100        # 单部剧最多标签数
MAX_TAG_LEN = 30      # 单个标签最多字符数

_LOCK = threading.Lock()


def _normalize(raw, *, strict: bool) -> list[str]:
    """去空白、去空串、去重（保留首次出现顺序）。

    strict=True（保存时）：超限直接报错，不静默截断，避免用户以为存进去了；
    strict=False（读文件时）：手改的脏数据尽量救回来，超长截断、超量丢弃。
    """
    out: list[str] = []
    seen: set[str] = set()
    for item in raw or []:
        if not isinstance(item, str):
            continue
        tag = item.strip()
        if not tag or tag in seen:
            continue
        seen.add(tag)
        out.append(tag)

    if strict:
        if len(out) > MAX_TAGS:
            raise ValueError(f"标签最多 {MAX_TAGS} 个")
        too_long = [t for t in out if len(t) > MAX_TAG_LEN]
        if too_long:
            raise ValueError(f"单个标签最多 {MAX_TAG_LEN} 字：{too_long[0]}")
        return out

    # 宽松模式：先截断再按截断后的值去重
    trimmed: list[str] = []
    seen.clear()
    for tag in out[:MAX_TAGS]:
        tag = tag[:MAX_TAG_LEN]
        if tag not in seen:
            seen.add(tag)
            trimmed.append(tag)
    return trimmed


def _resolve(path) -> Path:
    """路径参数为 None 时取模块级 DEFAULT_PATH（测试里可 monkeypatch）。"""
    return DEFAULT_PATH if path is None else Path(path)


def read_tag_edits(path=None) -> dict[str, list[str]]:
    """读标签覆盖表（uid -> 标签列表）。坏文件 / 结构不对返回空表。"""
    path = _resolve(path)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, list[str]] = {}
    for uid, tags in data.items():
        uid = str(uid).strip()
        if not uid or not isinstance(tags, list):
            continue
        out[uid] = _normalize(tags, strict=False)
    return out


def write_tag_edits(edits: dict[str, list[str]], path=None) -> None:
    """原子写覆盖表。"""
    path = _resolve(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(edits, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    tmp.replace(path)


def save_tags(uid: str, tags, path=None) -> list[str]:
    """整份覆盖某部剧的标签。返回清洗后真正存下的列表。

    空白标签被丢弃；超过上限抛 ValueError（由 API 转 400）。
    允许存空列表——那是"人工把标签清空了"，与"从未编辑"不同。
    """
    uid = (uid or "").strip()
    if not uid:
        raise ValueError("uid 不能为空")
    clean = _normalize(tags, strict=True)
    with _LOCK:
        edits = read_tag_edits(path)
        edits[uid] = clean
        write_tag_edits(edits, path)
    return clean


def reset_tags(uid: str, path=None) -> bool:
    """恢复原始标签（删掉这部剧的覆盖记录）。返回是否真的删了东西。"""
    uid = (uid or "").strip()
    with _LOCK:
        edits = read_tag_edits(path)
        existed = uid in edits
        if existed:
            edits.pop(uid)
            write_tag_edits(edits, path)
    return existed


def edited_count(path=None) -> int:
    return len(read_tag_edits(path))
