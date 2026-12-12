# -*- coding: utf-8 -*-
"""首页标签筛选（GET /api/dramas?tag=a&tag=b）测试。

使用 conftest 的临时样本库（不依赖真实导入数据）；屏蔽清单 / 标签覆盖表
都指到临时目录，不碰本站 data/user/ 下的人工数据。
"""
import json
import sqlite3
from collections import Counter

import pytest

import api
import db as dbmod
import tag_edits as tagedits
import hidden_tags as tagblock
from conftest import SAMPLE_DB as DB

pytestmark = pytest.mark.usefixtures("sample_catalog")


@pytest.fixture
def tmp_stores(tmp_path, monkeypatch):
    """屏蔽清单 / 标签覆盖表都指到临时目录，并让标签统计缓存重新算。"""
    monkeypatch.setattr(tagedits, "DEFAULT_PATH", tmp_path / "tag_edits.json")
    monkeypatch.setattr(tagblock, "DEFAULT_PATH", tmp_path / "hidden_tags.json")
    dbmod.invalidate_tags_cache()
    yield
    dbmod.invalidate_tags_cache()


def list_dramas(**kw):
    """直接调端点函数时 Query 默认值不生效，显式给全参数。"""
    d = dict(page=1, page_size=100, site=None, q=None, tag=None, has_detail=None,
             fav=None, only=None, sort="views", order="desc")
    d.update(kw)
    return api.list_dramas(**d)


def uids_of(**kw):
    return {it["uid"] for it in list_dramas(**kw)["items"]}


def tag_counts_raw() -> Counter:
    """原始标签分布（不含人工覆盖，测试里覆盖表是空的）。"""
    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    c: Counter[str] = Counter()
    try:
        for (raw,) in con.execute(
                "SELECT tags FROM dramas WHERE tags IS NOT NULL AND tags != ''"):
            c.update(t for t in json.loads(raw) if isinstance(t, str) and t.strip())
    finally:
        con.close()
    return c


def top_tags(n=2) -> list[str]:
    tags = [t for t, _ in tag_counts_raw().most_common(n)]
    if len(tags) < n:
        pytest.skip("库里标签太少")
    return tags


def pick_drama():
    """挑一部有标签的剧（用于验证人工覆盖对筛选的影响）。"""
    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    try:
        for uid, title, raw in con.execute(
                "SELECT uid, title, tags FROM dramas "
                "WHERE tags IS NOT NULL AND tags != '' AND title IS NOT NULL "
                "AND title != '' LIMIT 200"):
            tags = [t for t in json.loads(raw) if isinstance(t, str)]
            if tags:
                return uid, title, tags
    finally:
        con.close()
    pytest.skip("库里没有带标签的剧")


class TestTagFilter:
    def test_single_tag(self, tmp_stores):
        counts = tag_counts_raw()
        tag = top_tags(1)[0]
        data = list_dramas(tag=[tag], page_size=100)
        assert data["total"] == counts[tag]
        assert all(tag in it["tags"] for it in data["items"])

    def test_multi_tag_is_intersection(self, tmp_stores):
        t1, t2 = top_tags(2)
        both = list_dramas(tag=[t1, t2], page_size=100)
        # 交集 ≤ 任一单标签结果，且每部剧两个标签都带
        assert both["total"] <= list_dramas(tag=[t1], page_size=1)["total"]
        assert both["total"] <= list_dramas(tag=[t2], page_size=1)["total"]
        for it in both["items"]:
            assert t1 in it["tags"] and t2 in it["tags"]

    def test_unknown_tag_is_empty(self, tmp_stores):
        assert list_dramas(tag=["绝对不存在的标签xyz"])["total"] == 0

    def test_with_site(self, tmp_stores):
        tag = top_tags(1)[0]
        data = list_dramas(tag=[tag], site="xduanju")
        assert all(it["site"] == "xduanju" for it in data["items"])
        assert data["total"] <= list_dramas(tag=[tag], page_size=1)["total"]

    def test_with_q(self, tmp_stores):
        tag = top_tags(1)[0]
        first = list_dramas(tag=[tag], page_size=1)["items"][0]
        # 关键词 + 标签是交集：用这部剧里唯一的标题片段搜，它必须还在
        data = list_dramas(tag=[tag], q=first["title"][:6])
        assert first["uid"] in {it["uid"] for it in data["items"]}

    def test_with_only(self, tmp_stores):
        tag = top_tags(1)[0]
        data = list_dramas(tag=[tag], only="detail")
        assert all(it["has_detail"] for it in data["items"])

    def test_like_wildcards_escaped(self, tmp_stores):
        # 没有标签叫 "%"：转义后按字面匹配 → 0 条；不转义会变成"匹配全部"
        assert list_dramas(tag=["%"])["total"] == 0
        assert list_dramas(tag=["100%甜"])["total"] == 0

    def test_param_cleaning(self, tmp_stores):
        tag = top_tags(1)[0]
        base = list_dramas(tag=[tag], page_size=1)["total"]
        # 空白 / 空串 / 重复都被忽略，结果与单标签一致
        assert list_dramas(tag=["  ", tag, tag, ""], page_size=1)["total"] == base
        # 超过 20 个：多余的被截断（20 个不存在的标签 + 真标签放最后 → 0 条）
        bogus = [f"不存在{i}" for i in range(20)]
        assert list_dramas(tag=bogus + [tag])["total"] == 0

    def test_edited_tags_are_filterable(self, tmp_stores):
        uid, title, original = pick_drama()
        api.drama_tags_save(uid, api.TagEditBody(tags=["筛选覆盖标签"]))

        assert uid in uids_of(tag=["筛选覆盖标签"])
        # 被人工去掉的原始标签，筛不到这部剧（按生效标签判定）
        assert list_dramas(q=title, tag=[original[0]])["total"] == 0
        # 恢复原始后又能按原始标签筛到
        api.drama_tags_reset(uid)
        assert uid in uids_of(q=title, tag=[original[0]])

    def test_blocked_tag_filter_yields_nothing(self, tmp_stores):
        tag = top_tags(1)[0]
        api.hidden_tag_add(api.HiddenTagBody(tag=tag))
        # 屏蔽在前、筛选在后：两者冲突，结果必然为空（不 500 即可）
        assert list_dramas(tag=[tag])["total"] == 0


class TestTagsCache:
    def test_counts_cached_and_invalidated_on_save(self, tmp_stores):
        uid, _title, _original = pick_drama()
        api.all_tags(q=None)                       # 预热缓存
        api.drama_tags_save(uid, api.TagEditBody(tags=["缓存测试标签"]))

        data = api.all_tags(q="缓存测试标签")
        assert data["total"] == 1
        assert data["items"][0]["count"] == 1

        api.drama_tags_reset(uid)
        assert api.all_tags(q="缓存测试标签")["total"] == 0

    def test_blocked_flag_is_live(self, tmp_stores):
        tag = top_tags(1)[0]
        api.all_tags(q=None)                       # 先让计数进缓存
        api.hidden_tag_add(api.HiddenTagBody(tag=tag))
        item = next(it for it in api.all_tags(q=tag)["items"] if it["tag"] == tag)
        assert item["blocked"] is True
        # 计数缓存不影响 blocked 实时性：解除屏蔽立刻为 False
        tagblock.remove_hidden_tag(tag)
        item = next(it for it in api.all_tags(q=tag)["items"] if it["tag"] == tag)
        assert item["blocked"] is False


def test_tag_counts_scoped_to_site(tmp_stores):
    """传 site 时只统计该站的标签（首页选中站点后标签墙收窄）。"""
    all_items = {it["tag"]: it["count"] for it in api.all_tags(q=None, site=None)["items"]}
    hg = {it["tag"]: it["count"] for it in api.all_tags(q=None, site="huangguoai")["items"]}
    assert hg == {"甜宠": 1, "逆袭": 1}
    assert all_items == {"都市": 2, "甜宠": 2, "逆袭": 2, "悬疑": 1}
    # 两个口径分开缓存，互相不污染
    again = {it["tag"]: it["count"] for it in api.all_tags(q=None, site=None)["items"]}
    assert again == all_items


def test_tag_counts_unknown_site_is_empty(tmp_stores):
    assert api.all_tags(q=None, site="no-such-site")["items"] == []


def test_tag_counts_site_cache_invalidates_on_edit(tmp_stores):
    """站点口径也吃 mtime 失效：改了标签后重算，不会拿到旧的站内计数。"""
    assert {it["tag"]: it["count"] for it in api.all_tags(q=None, site="xduanju")["items"]} \
        == {"都市": 2, "甜宠": 1, "悬疑": 1}
    api.drama_tags_save("xduanju:a1", api.TagEditBody(tags=["都市", "新标签"]))
    got = {it["tag"]: it["count"] for it in api.all_tags(q=None, site="xduanju")["items"]}
    assert got == {"都市": 2, "悬疑": 1, "新标签": 1}
    api.drama_tags_reset("xduanju:a1")


def test_tag_counts_scoped_to_site(tmp_stores):
    """传 site 时只统计该站的标签（首页选中站点后标签墙收窄）。"""
    all_items = {it["tag"]: it["count"] for it in api.all_tags(q=None, site=None)["items"]}
    hg = {it["tag"]: it["count"] for it in api.all_tags(q=None, site="huangguoai")["items"]}
    assert hg == {"甜宠": 1, "逆袭": 1}
    assert all_items == {"都市": 2, "甜宠": 2, "逆袭": 2, "悬疑": 1}
    # 两个口径分开缓存，互相不污染
    again = {it["tag"]: it["count"] for it in api.all_tags(q=None, site=None)["items"]}
    assert again == all_items


def test_tag_counts_unknown_site_is_empty(tmp_stores):
    assert api.all_tags(q=None, site="no-such-site")["items"] == []


def test_tag_counts_site_cache_invalidates_on_edit(tmp_stores):
    """站点口径也吃 mtime 失效：改了标签后重算，不会拿到旧的站内计数。"""
    assert {it["tag"]: it["count"] for it in api.all_tags(q=None, site="xduanju")["items"]} \
        == {"都市": 2, "甜宠": 1, "悬疑": 1}
    api.drama_tags_save("xduanju:a1", api.TagEditBody(tags=["都市", "新标签"]))
    got = {it["tag"]: it["count"] for it in api.all_tags(q=None, site="xduanju")["items"]}
    assert got == {"都市": 2, "悬疑": 1, "新标签": 1}
    api.drama_tags_reset("xduanju:a1")
