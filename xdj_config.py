#!/usr/bin/env python3
"""展示站自有数据目录配置（与爬虫项目完全独立）。

爬虫仓库有它自己的 `xdj_paths.py`，语义与本模块**不同**：那边找不到数据根
就报错、绝不创建目录；本模块则保证本站数据根始终存在。两者不共享代码、
不需要保持内容一致，也不要互相 import。

本站数据根默认项目内 data/；封面与视频读取目录、数据库文件路径可由本站
data/config.toml 显式指定（covers_dir / videos_dir / dramas_db / ed2k_db），
也可以继续用导入快照里的默认路径。站点只读取配置指向的目录与文件，缓存写入
永远落在本站 data/catalog/active/ 下。

    data/
      config.toml              # 本站配置（敏感项 / 媒体与数据库路径）
      user/                    # 本站人工数据（收藏/标签/ED2K/清单）
      catalog/
        versions/<版本>/        # 历次导入的只读快照
        active/                 # 当前生效快照（dramas.db / covers / videos）
        previous/               # 上一次快照（可选保留，便于回退）

数据根解析优先级：
  1. 环境变量 XDJ_SITE_DATA_DIR（显式指定本站数据根）
  2. 项目根 data/（默认，始终存在）

 catalog 的数据由 import_site_data.py 从「输入包」导入；默认只读访问 active/ 下的
 dramas.db 与封面/视频。user/ 与 catalog/ 物理隔离，导入永不覆盖人工数据。
"""
from __future__ import annotations

import os
import tomllib
from pathlib import Path

ENV_DATA_DIR = "XDJ_SITE_DATA_DIR"
ENV_COVERS_DIR = "XDJ_COVERS_DIR"
ENV_VIDEOS_DIR = "XDJ_VIDEOS_DIR"
ENV_DRAMAS_DB = "XDJ_DRAMAS_DB"
ENV_ED2K_DB = "XDJ_ED2K_DB"
ENV_WUGUA_KEY = "XDJ_WUGUA_KEY"
ENV_GISCUS_PREFIX = "XDJ_GISCUS_"
ENV_SEARCH_FTS = "XDJ_SEARCH_FTS"
# 评论区字段（与 giscus.py 的 settings() 返回键一一对应）
GISCUS_FIELDS = ("repo", "repo_id", "category", "category_id",
                 "theme", "lang", "mapping")
_PROJECT_ROOT = Path(__file__).resolve().parent
_DEFAULT_DATA_DIR = _PROJECT_ROOT / "data"


def _read_toml(path: Path) -> dict:
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def data_dir() -> Path:
    """展示站自有数据根（不存在就创建，绝不指向外部项目）。"""
    env = os.environ.get(ENV_DATA_DIR, "").strip()
    p = Path(env).expanduser() if env else _DEFAULT_DATA_DIR
    p.mkdir(parents=True, exist_ok=True)
    return p


def catalog_dir() -> Path:
    p = data_dir() / "catalog"
    p.mkdir(parents=True, exist_ok=True)
    return p


def versions_dir() -> Path:
    p = catalog_dir() / "versions"
    p.mkdir(parents=True, exist_ok=True)
    return p


def active_dir() -> Path:
    p = catalog_dir() / "active"
    p.mkdir(parents=True, exist_ok=True)
    return p


def manifest_path() -> Path:
    return active_dir() / "manifest.json"


def _configured_path(key: str, env_name: str) -> Path | None:
    """解析配置路径：环境变量 > config.toml > 默认值。

    绝对路径直接使用；相对路径按本站数据根解析。未配置时返回 None。
    """
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        raw = str(_read_toml(config_file()).get(key) or "").strip()
    if not raw:
        return None
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = data_dir() / p
    return p.resolve()


def _configured_dir(key: str, env_name: str, default: Path) -> Path:
    """读取媒体目录配置；未配置时用导入快照默认目录并创建。

    配置指向的目录不会被创建，避免误写外部目录。
    """
    p = _configured_path(key, env_name)
    if p is None:
        default.mkdir(parents=True, exist_ok=True)
        return default
    return p


def _configured_file(key: str, env_name: str, default: Path) -> Path:
    """读取数据库文件配置；未配置时用本站默认路径并创建其父目录。"""
    p = _configured_path(key, env_name)
    if p is None:
        default.parent.mkdir(parents=True, exist_ok=True)
        return default
    return p


def db_path() -> Path:
    """当前生效的剧库：优先 data/config.toml 的 dramas_db。"""
    return _configured_file("dramas_db", ENV_DRAMAS_DB,
                            active_dir() / "dramas.db")


def db_path_override() -> Path | None:
    """显式配置的剧库路径；没配（或配成默认快照）时返回 None。

    启动时用它提示「页面读的不是 catalog/active/」，避免导入了新包却看不到变化。
    """
    p = _configured_path("dramas_db", ENV_DRAMAS_DB)
    if p is None or p == (active_dir() / "dramas.db").resolve():
        return None
    return p


def covers_dir() -> Path:
    """封面静态目录：优先 data/config.toml 的 covers_dir。"""
    return _configured_dir("covers_dir", ENV_COVERS_DIR, active_dir() / "covers")


def videos_dir() -> Path:
    """wugua 试看集读取目录：优先 data/config.toml 的 videos_dir。"""
    return _configured_dir("videos_dir", ENV_VIDEOS_DIR,
                           active_dir() / "videos" / "wugua")


def video_cache_dir() -> Path:
    """点播缓存写入目录：始终本站自有，绝不写配置指向的外部目录。"""
    p = active_dir() / "videos" / "wugua"
    p.mkdir(parents=True, exist_ok=True)
    return p


def user_path(name: str) -> Path:
    """展示站人工数据（导入永不触碰）。"""
    p = data_dir() / "user"
    p.mkdir(parents=True, exist_ok=True)
    return p / name


def ed2k_db() -> Path:
    """ED2K/本地媒体库：优先 data/config.toml 的 ed2k_db。"""
    return _configured_file("ed2k_db", ENV_ED2K_DB,
                            user_path("ed2k.sqlite3"))


def config_file() -> Path:
    return data_dir() / "config.toml"


def wugua_key() -> str:
    """wugua Supabase anon JWT。

    优先环境变量 XDJ_WUGUA_KEY，其次本站数据根 config.toml。缺失返回空串，
    由 xdj_wugua 在真正调用源站 API 时给出可操作的报错。
    """
    env = os.environ.get(ENV_WUGUA_KEY, "").strip()
    if env:
        return env
    return str(_read_toml(config_file()).get("wugua_key") or "").strip()


def wugua_clash() -> str:
    """wugua CDN 备用线路（本机 Clash 代理），默认 127.0.0.1:7897。"""
    env = os.environ.get("XDJ_WUGUA_CLASH", "").strip()
    if env:
        return env
    return str(_read_toml(config_file()).get("wugua_clash")
               or "http://127.0.0.1:7897").strip()


def search_fts() -> bool:
    """标题/简介的 FTS5 全文检索开关，**默认开**。

    `[search] fts = false`，或环境变量 `XDJ_SEARCH_FTS=0`。关掉后搜索回落
    `LIKE`：结果一模一样，只是慢 4~30 倍；索引文件从 65 MB 降到 3.7 MB。

    注意关掉 FTS **不等于关掉索引**：`tagtext` 小表照建，它不依赖 FTS5，省的是
    每个列表请求上 `tags LIKE` 对 236 MB 大表的全表扫描（40 ms → 10 ms），
    连不带关键词的请求都在付这笔钱。

    SQLite 没编 FTS5 时不需要在这里配置，`search_index` 会自己探测并降级。
    """
    raw = os.environ.get(ENV_SEARCH_FTS, "").strip()
    if not raw:
        section = _read_toml(config_file()).get("search")
        section = section if isinstance(section, dict) else {}
        raw = section.get("fts", True)
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() not in ("0", "false", "no", "off", "")


def giscus_config() -> dict:
    """评论区（giscus）配置：环境变量 XDJ_GISCUS_* > config.toml [giscus] > 空。

    七个字段都可选，缺省留空串；空串由 giscus.settings() 用内置默认值补上
    （默认值指向项目自带的讨论仓库，所以克隆下来评论区是开着的）。
    关掉评论区：`[giscus] enabled = false`，或环境变量 XDJ_GISCUS_ENABLED=0。
    `enabled` 不是下发字段，单独取，不参与 FIELDS。

    环境变量名是字段名大写加前缀，例如 XDJ_GISCUS_REPO_ID。
    """
    section = _read_toml(config_file()).get("giscus")
    section = section if isinstance(section, dict) else {}
    out = {}
    for field in GISCUS_FIELDS:
        raw = os.environ.get(ENV_GISCUS_PREFIX + field.upper(), "").strip()
        if not raw:
            raw = str(section.get(field) or "").strip()
        out[field] = raw
    # TOML 里 enabled 可能写成 true/false，统一转成小写字符串交给 giscus.py 判断。
    # 不能写 str(section.get("enabled") or "")：False or "" 得到 ""，false 会被当成没写。
    raw_enabled = section.get("enabled", "")
    if isinstance(raw_enabled, bool):
        raw_enabled = "true" if raw_enabled else "false"
    out["enabled"] = (os.environ.get(ENV_GISCUS_PREFIX + "ENABLED", "").strip()
                      or str(raw_enabled).strip())
    return out
