# -*- coding: utf-8 -*-
"""评论区主 uid 的选择规则。

优先级：站点（comments.SITE_PRIORITY 的顺序）> 集数 > uid 字典序。
同名不同剧仍按集数聚类拆开（与改动前一致）。
"""
from __future__ import annotations

import sqlite3

import pytest

import app_config
import comments


def _make_db(path, rows):
    con = sqlite3.connect(path)
    try:
        con.execute(
            "CREATE TABLE dramas (uid TEXT PRIMARY KEY, site TEXT,"
            " title TEXT, episode_count INTEGER)")
        con.executemany("INSERT INTO dramas VALUES (?, ?, ?, ?)", rows)
        con.commit()
    finally:
        con.close()
    return path


@pytest.fixture
def mapping(tmp_path, monkeypatch):
    """建一个只有评论所需列的临时库，返回「算映射」的函数。"""
    counter = {"n": 0}

    def build(rows):
        counter["n"] += 1
        db = _make_db(tmp_path / f"dramas{counter['n']}.db", rows)
        monkeypatch.setattr(app_config, "DB_PATH", db)
        monkeypatch.setitem(comments._COMMENT_CACHE, "token", None)
        monkeypatch.setitem(comments._COMMENT_CACHE, "map", {})
        return comments._build_comment_keys()

    return build


def test_huangguoai_wins_even_with_fewer_episodes(mapping):
    """黄果有就用黄果的 id，哪怕别的站集数更多（同一簇内）。"""
    m = mapping([
        ("xduanju:x1", "xduanju", "同名剧", 14),
        ("huangguoai:h1", "huangguoai", "同名剧", 12),
    ])
    assert m["xduanju:x1"] == "huangguoai:h1"
    assert m["huangguoai:h1"] == "huangguoai:h1"


def test_site_order_without_huangguoai(mapping):
    """没有黄果时按 SITE_PRIORITY 顺序：香蕉 > 野果 > 91 > 51pa > 51hub > 黄豆 > X短剧。"""
    m = mapping([
        ("xduanju:x1", "xduanju", "同名剧", 12),
        ("huangdou:d1", "huangdou", "同名剧", 12),
        ("hub51:h1", "hub51", "同名剧", 12),
        ("wugua:w1", "wugua", "同名剧", 12),
        ("jiuyi:j1", "jiuyi", "同名剧", 12),
        ("yeguo:y1", "yeguo", "同名剧", 12),
        ("banana:b1", "banana", "同名剧", 12),
    ])
    assert m["xduanju:x1"] == "banana:b1"
    assert set(m.values()) == {"banana:b1"}


def test_order_falls_through_one_by_one(mapping):
    """逐个去掉靠前的站，主 uid 依次后移。"""
    pairs = [
        ("banana", "yeguo"),
        ("yeguo", "jiuyi"),
        ("jiuyi", "wugua"),
        ("wugua", "hub51"),
        ("hub51", "huangdou"),
        ("huangdou", "xduanju"),
    ]
    for winner, runner in pairs:
        m = mapping([
            (f"{winner}:a", winner, "同名剧", 12),
            (f"{runner}:b", runner, "同名剧", 12),
        ])
        assert m[f"{runner}:b"] == f"{winner}:a", (winner, runner)


def test_unknown_site_ranks_last(mapping):
    """不在优先级表里的站排最后，哪怕它集数更多。"""
    m = mapping([
        ("newsite:n1", "newsite", "同名剧", 14),
        ("xduanju:x1", "xduanju", "同名剧", 12),
    ])
    assert m["newsite:n1"] == "xduanju:x1"


def test_same_site_picks_more_episodes_then_uid(mapping):
    """同站多个副本：先比集数，再比 uid 字典序。"""
    m = mapping([
        ("banana:b1", "banana", "同名剧", 12),
        ("banana:b2", "banana", "同名剧", 15),
        ("banana:b3", "banana", "同名剧", 15),
    ])
    assert m["banana:b1"] == "banana:b2"
    assert m["banana:b3"] == "banana:b2"


def test_episode_clustering_still_splits_same_title(mapping):
    """同名但集数差很大仍是两部剧：各自成簇，不共享讨论。"""
    m = mapping([
        ("huangguoai:h1", "huangguoai", "捉妖师", 12),
        ("banana:b1", "banana", "捉妖师", 96),
    ])
    assert m["huangguoai:h1"] == "huangguoai:h1"
    assert m["banana:b1"] == "banana:b1"


def test_unknown_episode_merges_into_single_cluster(mapping):
    """没有集数的副本：该标题只有一簇时并入，跟随主 uid。"""
    m = mapping([
        ("huangguoai:h1", "huangguoai", "同名剧", 12),
        ("banana:b1", "banana", "同名剧", None),
    ])
    assert m["banana:b1"] == "huangguoai:h1"


def test_comment_key_for_returns_uid_when_absent(tmp_path, monkeypatch):
    """映射里没有的 uid（例如刚入库）原样返回，不抛异常。"""
    db = _make_db(tmp_path / "d.db", [("huangguoai:h1", "huangguoai", "某剧", 12)])
    monkeypatch.setattr(app_config, "DB_PATH", db)
    monkeypatch.setitem(comments._COMMENT_CACHE, "token", None)
    monkeypatch.setitem(comments._COMMENT_CACHE, "map", {})
    assert comments.comment_key_for("huangguoai:not-in-db") == "huangguoai:not-in-db"
