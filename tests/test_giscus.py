# -*- coding: utf-8 -*-
"""评论区测试：giscus 配置读取 / term 规则 / comment_key 同剧归属。"""
import sqlite3
from unittest import mock

import api
import app_config
import comments
import giscus

ENV = {
    "repo": "owner/repo",
    "repo_id": "R_kgDOxxxxxx",
    "category": "Comments",
    "category_id": "DIC_kwDOxxxxxx",
}
MINIMAL = {k: ENV[k] for k in ("repo", "repo_id", "category_id")}


class TestSettings:
    def test_default_on_without_any_config(self):
        """没配 config.toml 也要能用：内置默认值直接生效。"""
        conf = giscus.settings({})
        assert conf is not None
        assert conf["repo"] == giscus.DEFAULTS["repo"]
        assert conf["repo_id"] == giscus.DEFAULTS["repo_id"]
        assert conf["category"] == giscus.DEFAULTS["category"]
        assert conf["category_id"] == giscus.DEFAULTS["category_id"]

    def test_config_overrides_defaults_per_field(self):
        """写了哪几项覆盖哪几项，没写的继续用默认值。"""
        conf = giscus.settings({"repo": "owner/repo"})
        assert conf["repo"] == "owner/repo"
        assert conf["repo_id"] == giscus.DEFAULTS["repo_id"]

    def test_enabled_false_turns_off(self):
        for off in (False, "false", "0", "off", "no", "FALSE"):
            assert giscus.settings({"enabled": off}) is None, off

    def test_enabled_true_keeps_on(self):
        for on in (True, "true", "1", "", None):
            assert giscus.settings({"enabled": on}) is not None, on

    def test_defaults_and_overrides(self):
        conf = giscus.settings({})
        assert conf["theme"] == giscus.DEFAULT_THEME
        assert conf["lang"] == "zh-CN"
        assert conf["mapping"] == "specific"
        assert conf["term_prefix"] == "drama"
        override = giscus.settings(dict(ENV, theme="dark", lang="en"))
        assert override["theme"] == "dark" and override["lang"] == "en"

    def test_env_does_not_read_config(self):
        with mock.patch.object(giscus, "_from_config",
                               side_effect=AssertionError("不该读配置")):
            assert giscus.settings({})["repo"] == giscus.DEFAULTS["repo"]
            assert giscus.settings(ENV)["repo"] == "owner/repo"

    def test_blank_required_field_falls_back_to_default(self):
        """空串等于没写 → 用默认值，不会因为留空就整块失效。"""
        conf = giscus.settings({"repo": "   ", "repo_id": ""})
        assert conf["repo"] == giscus.DEFAULTS["repo"]
        assert conf["repo_id"] == giscus.DEFAULTS["repo_id"]


class TestTerm:
    def test_term(self):
        assert giscus.term_for("uid-1") == "drama:uid-1"
        assert giscus.term_for("  xduanju:abc ") == "drama:xduanju:abc"
        assert giscus.term_for(0) == "drama:0"

    def test_empty(self):
        assert giscus.term_for("") == ""
        assert giscus.term_for(None) == ""
        assert giscus.term_for("  ") == ""


class TestCommentKey:
    def test_cross_site_copies_share_key(self, tmp_path):
        """同剧跨站副本（含括号备注变体）归到同一主 uid。"""
        db = tmp_path / "dramas.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE dramas(uid TEXT, title TEXT, site TEXT, "
                    "episode_count INTEGER)")
        con.executemany("INSERT INTO dramas VALUES(?,?,?,?)", [
            ("xduanju:1", "高三爱情故事", "xduanju", 80),
            ("hub51:2", "高三爱情故事", "hub51", 90),
            ("huangguoai:3", "高三爱情故事(合并版)", "huangguoai", 80),  # 黄果优先 → 胜出
        ])
        con.commit()
        con.close()
        with mock.patch.object(app_config, "DB_PATH", db), mock.patch.dict(comments._COMMENT_CACHE,
                                                                     {"token": None, "map": {}}):
            keys = {uid: comments.comment_key_for(uid)
                    for uid in ("xduanju:1", "hub51:2", "huangguoai:3")}
        assert keys == {"xduanju:1": "huangguoai:3", "hub51:2": "huangguoai:3",
                        "huangguoai:3": "huangguoai:3"}

    def test_same_title_different_drama_stays_separate(self, tmp_path):
        """同名不同剧（集数差很多）不能共享评论讨论。"""
        db = tmp_path / "dramas.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE dramas(uid TEXT, title TEXT, site TEXT, "
                    "episode_count INTEGER)")
        con.executemany("INSERT INTO dramas VALUES(?,?,?,?)", [
            ("site:short", "捉妖师", "xduanju", 12),
            ("site:long", "捉妖师", "huangguoai", 96),
        ])
        con.commit()
        con.close()
        with mock.patch.object(app_config, "DB_PATH", db), mock.patch.dict(comments._COMMENT_CACHE,
                                                                     {"token": None, "map": {}}):
            a, b = comments.comment_key_for("site:short"), comments.comment_key_for("site:long")
        assert a == "site:short" and b == "site:long"

    def test_unknown_uid_falls_back_to_self(self, tmp_path):
        db = tmp_path / "dramas.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE dramas(uid TEXT, title TEXT, site TEXT, "
                    "episode_count INTEGER)")
        con.commit()
        con.close()
        with mock.patch.object(app_config, "DB_PATH", db), mock.patch.dict(comments._COMMENT_CACHE,
                                                                     {"token": None, "map": {}}):
            assert comments.comment_key_for("unknown") == "unknown"


class TestConfigRoute:
    def test_config_endpoint(self):
        conf = giscus.settings(ENV)
        with mock.patch.object(giscus, "settings", return_value=conf):
            assert api.site_config()["giscus"]["repo"] == "owner/repo"
        with mock.patch.object(giscus, "settings", return_value=None):
            assert api.site_config()["giscus"] is None
