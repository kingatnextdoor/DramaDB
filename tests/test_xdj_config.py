# -*- coding: utf-8 -*-
"""本站数据根与媒体路径配置测试（不依赖任何真实数据）。"""
from pathlib import Path

import xdj_config


def test_media_dirs_from_config(tmp_path, monkeypatch):
    data = tmp_path / "data"
    (data / "user").mkdir(parents=True)
    # 绝对路径要用当前平台认的写法：Windows 上 "C:/media/covers" 是绝对的，
    # 到了 POSIX 就变成相对路径（会被拼到数据根下），跨平台用例不能用写死的盘符
    abs_covers = (tmp_path / "elsewhere" / "covers").as_posix()
    (data / "config.toml").write_text(
        f'covers_dir = "{abs_covers}"\n'
        'videos_dir = "media/videos/wugua"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("XDJ_SITE_DATA_DIR", str(data))
    monkeypatch.delenv("XDJ_COVERS_DIR", raising=False)
    monkeypatch.delenv("XDJ_VIDEOS_DIR", raising=False)

    assert xdj_config.covers_dir() == Path(abs_covers).resolve()
    assert xdj_config.videos_dir() == (data / "media/videos/wugua").resolve()
    # 缓存写入目录始终本站自有，不受配置影响
    assert xdj_config.video_cache_dir() == (
        data / "catalog/active/videos/wugua")


def test_env_overrides_config(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir(parents=True)
    (data / "config.toml").write_text(
        'covers_dir = "C:/from/config"\nvideos_dir = "C:/from/config/v"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("XDJ_SITE_DATA_DIR", str(data))
    monkeypatch.setenv("XDJ_COVERS_DIR", str(tmp_path / "env-covers"))
    monkeypatch.setenv("XDJ_VIDEOS_DIR", str(tmp_path / "env-videos"))

    assert xdj_config.covers_dir() == (tmp_path / "env-covers").resolve()
    assert xdj_config.videos_dir() == (tmp_path / "env-videos").resolve()


def test_default_media_dirs_are_inside_site(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir(parents=True)
    monkeypatch.setenv("XDJ_SITE_DATA_DIR", str(data))
    monkeypatch.delenv("XDJ_COVERS_DIR", raising=False)
    monkeypatch.delenv("XDJ_VIDEOS_DIR", raising=False)

    assert xdj_config.covers_dir() == data / "catalog/active/covers"
    assert xdj_config.videos_dir() == data / "catalog/active/videos/wugua"


def test_db_paths_from_config(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir(parents=True)
    abs_db = (tmp_path / "elsewhere" / "dramas.db").as_posix()
    (data / "config.toml").write_text(
        f'dramas_db = "{abs_db}"\n'
        'ed2k_db = "user/other.sqlite3"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("XDJ_SITE_DATA_DIR", str(data))
    monkeypatch.delenv("XDJ_DRAMAS_DB", raising=False)
    monkeypatch.delenv("XDJ_ED2K_DB", raising=False)

    assert xdj_config.db_path() == Path(abs_db).resolve()
    assert xdj_config.ed2k_db() == (data / "user/other.sqlite3").resolve()


def test_env_overrides_db_config(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir(parents=True)
    (data / "config.toml").write_text(
        'dramas_db = "D:/from/config.db"\ned2k_db = "D:/from/config.sqlite3"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("XDJ_SITE_DATA_DIR", str(data))
    monkeypatch.setenv("XDJ_DRAMAS_DB", str(tmp_path / "env-dramas.db"))
    monkeypatch.setenv("XDJ_ED2K_DB", str(tmp_path / "env-ed2k.sqlite3"))

    assert xdj_config.db_path() == (tmp_path / "env-dramas.db").resolve()
    assert xdj_config.ed2k_db() == (tmp_path / "env-ed2k.sqlite3").resolve()


def test_default_db_paths_are_inside_site(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir(parents=True)
    monkeypatch.setenv("XDJ_SITE_DATA_DIR", str(data))
    monkeypatch.delenv("XDJ_DRAMAS_DB", raising=False)
    monkeypatch.delenv("XDJ_ED2K_DB", raising=False)

    assert xdj_config.db_path() == data / "catalog/active/dramas.db"
    assert xdj_config.ed2k_db() == data / "user/ed2k.sqlite3"


def test_giscus_defaults_to_blank(tmp_path, monkeypatch):
    """没有 [giscus] 段、也没有环境变量时，七项留空 —— 由 giscus.py 补内置默认值。"""
    data = tmp_path / "data"
    data.mkdir(parents=True)
    monkeypatch.setenv("XDJ_SITE_DATA_DIR", str(data))
    for field in xdj_config.GISCUS_FIELDS:
        monkeypatch.delenv("XDJ_GISCUS_" + field.upper(), raising=False)
    monkeypatch.delenv("XDJ_GISCUS_ENABLED", raising=False)

    conf = xdj_config.giscus_config()
    assert set(conf) == set(xdj_config.GISCUS_FIELDS) | {"enabled"}
    assert all(conf[field] == "" for field in xdj_config.GISCUS_FIELDS)
    assert conf["enabled"] == ""


def test_giscus_enabled_flag(tmp_path, monkeypatch):
    """TOML 里的 enabled 是 bool，转成字符串交给 giscus.py 判断。"""
    data = tmp_path / "data"
    data.mkdir(parents=True)
    (data / "config.toml").write_text("[giscus]\nenabled = false\n", encoding="utf-8")
    monkeypatch.setenv("XDJ_SITE_DATA_DIR", str(data))
    monkeypatch.delenv("XDJ_GISCUS_ENABLED", raising=False)
    assert xdj_config.giscus_config()["enabled"].lower() == "false"

    monkeypatch.setenv("XDJ_GISCUS_ENABLED", "0")   # 环境变量优先
    assert xdj_config.giscus_config()["enabled"] == "0"


def test_giscus_from_config_section(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir(parents=True)
    (data / "config.toml").write_text(
        '[giscus]\n'
        'repo = "owner/repo"\n'
        'repo_id = "R_kgDOxxxx"\n'
        'category_id = "DIC_kwDOxxxx"\n'
        'theme = "light"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("XDJ_SITE_DATA_DIR", str(data))
    for field in xdj_config.GISCUS_FIELDS:
        monkeypatch.delenv("XDJ_GISCUS_" + field.upper(), raising=False)

    conf = xdj_config.giscus_config()
    assert conf["repo"] == "owner/repo"
    assert conf["repo_id"] == "R_kgDOxxxx"
    assert conf["category_id"] == "DIC_kwDOxxxx"
    assert conf["theme"] == "light"
    assert conf["lang"] == ""          # 没写的项留空，由 giscus.py 补默认值


def test_giscus_env_overrides_config(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir(parents=True)
    (data / "config.toml").write_text(
        '[giscus]\nrepo = "from/config"\nrepo_id = "R_from_config"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("XDJ_SITE_DATA_DIR", str(data))
    monkeypatch.setenv("XDJ_GISCUS_REPO", "from/env")
    monkeypatch.delenv("XDJ_GISCUS_REPO_ID", raising=False)

    conf = xdj_config.giscus_config()
    assert conf["repo"] == "from/env"          # 环境变量优先
    assert conf["repo_id"] == "R_from_config"  # 没设的那项仍走配置文件


def test_db_path_override_none_without_config(tmp_path, monkeypatch):
    """没配 dramas_db 时返回 None（启动提示不该误报）。"""
    data = tmp_path / "data"
    data.mkdir(parents=True)
    monkeypatch.setenv("XDJ_SITE_DATA_DIR", str(data))
    monkeypatch.delenv("XDJ_DRAMAS_DB", raising=False)
    assert xdj_config.db_path_override() is None


def test_db_path_override_detects_explicit_path(tmp_path, monkeypatch):
    """显式指向别的库时返回该路径，供启动时提示“页面读的不是快照”。"""
    data = tmp_path / "data"
    data.mkdir(parents=True)
    other = tmp_path / "elsewhere" / "dramas.db"
    monkeypatch.setenv("XDJ_SITE_DATA_DIR", str(data))
    monkeypatch.setenv("XDJ_DRAMAS_DB", str(other))
    assert xdj_config.db_path_override() == other.resolve()


def test_db_path_override_ignores_default_snapshot(tmp_path, monkeypatch):
    """配成默认快照路径等同于没配，不该触发告警。"""
    data = tmp_path / "data"
    data.mkdir(parents=True)
    default = data / "catalog" / "active" / "dramas.db"
    monkeypatch.setenv("XDJ_SITE_DATA_DIR", str(data))
    monkeypatch.setenv("XDJ_DRAMAS_DB", str(default))
    assert xdj_config.db_path_override() is None
