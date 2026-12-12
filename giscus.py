#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""giscus 评论配置（评论实体在 GitHub Discussions）。

取值优先级：环境变量 `XDJ_GISCUS_*` > `data/config.toml` 的 `[giscus]` >
本文件里的 `DEFAULTS`。默认值指向项目自带的讨论仓库，所以**开箱即用、
评论区默认打开**；配置文件写了哪几项就覆盖哪几项，其余继续用默认值。

想关掉评论区：`[giscus] enabled = false`（或环境变量 `XDJ_GISCUS_ENABLED=0`），
此时 settings() 返回 None，前端不加载任何外部脚本。

term 由前端拼：`drama:<comment_key>`，comment_key 由 comments.py 按归一化剧名
选出的稳定主 uid 提供（同剧跨站副本共享一条讨论，同名不同剧互相独立）。
"""
from __future__ import annotations

import xdj_config

FIELDS = xdj_config.GISCUS_FIELDS
REQUIRED = ("repo", "repo_id", "category_id")
DEFAULT_THEME = "dark_dimmed"   # 本站深底风格
DEFAULT_LANG = "zh-CN"
DEFAULT_MAPPING = "specific"    # 弹层 URL 不变，只有 specific 能按剧区分讨论
TERM_PREFIX = "drama"

# 内置默认：配置里没写就用这里的值（仓库是本项目的讨论区，不是别人的）
DEFAULTS = {
    "repo": "kingatnextdoor/comments",
    "repo_id": "R_kgDOVdKt0Q",
    "category": "General",
    "category_id": "DIC_kwDOVdKt0c4DKAfg",
}
# 这些写法视为"关闭"（TOML 的 false 经 str() 变成 "False"）
DISABLE_WORDS = {"0", "false", "no", "off", "none"}


def _from_config() -> dict:
    """从 config.toml / 环境变量取配置（settings(env) 给定时不走这里）。"""
    return xdj_config.giscus_config()


def settings(env=None) -> dict | None:
    """合并默认值与配置；显式关闭或缺必填项时返回 None。

    env 给定时只用它（测试隔离），不再读配置文件。
    """
    values = dict(env) if env is not None else _from_config()
    # 注意别写成 str(values.get("enabled") or "")：False or "" 会得到 ""，开关就失效了
    flag = values.get("enabled")
    if isinstance(flag, bool):
        flag = "true" if flag else "false"
    if str(flag or "").strip().lower() in DISABLE_WORDS:
        return None

    conf = {name: str(values.get(name) or "").strip() or DEFAULTS.get(name, "")
            for name in FIELDS}
    if not all(conf[name] for name in REQUIRED):
        return None
    conf["theme"] = conf["theme"] or DEFAULT_THEME
    conf["lang"] = conf["lang"] or DEFAULT_LANG
    conf["mapping"] = conf["mapping"] or DEFAULT_MAPPING
    conf["term_prefix"] = TERM_PREFIX
    return conf


def term_for(comment_key) -> str:
    """一部剧（同剧跨站副本共用 comment_key）一条讨论。"""
    value = str(comment_key if comment_key is not None else "").strip()
    return f"{TERM_PREFIX}:{value}" if value else ""
