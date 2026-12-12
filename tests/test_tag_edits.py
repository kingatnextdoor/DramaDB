# -*- coding: utf-8 -*-
"""标签编辑（tag_edits.py）测试：存取层 + API 函数级覆盖/搜索/屏蔽联动。

API 测试使用 conftest 的临时样本库，编辑写入临时文件，不碰本站
data/user/tag_edits.json 与真实导入数据。
"""
import json
import sqlite3

import pytest
from fastapi import HTTPException

import api
import tag_edits as tagedits
import hidden_tags as tagblock
from conftest import SAMPLE_DB as DB
from tag_edits import (MAX_TAGS, MAX_TAG_LEN, edited_count, read_tag_edits,
                       reset_tags, save_tags, write_tag_edits)

pytestmark = pytest.mark.usefixtures("sample_catalog")


# ------------------------------ 存取层 ------------------------------

class TestStorage:
    def test_missing_file_is_empty(self, tmp_path):
        assert read_tag_edits(tmp_path / "nope.json") == {}

    def test_roundtrip_and_atomic(self, tmp_path):
        p = tmp_path / "tag_edits.json"
        write_tag_edits({"xduanju:abc": ["逆袭", "甜宠"]}, p)
        assert read_tag_edits(p) == {"xduanju:abc": ["逆袭", "甜宠"]}
        assert not (tmp_path / "tag_edits.json.tmp").exists()

    def test_corrupt_file_returns_empty(self, tmp_path):
        p = tmp_path / "tag_edits.json"
        p.write_text("{不是 JSON", encoding="utf-8")
        assert read_tag_edits(p) == {}

    def test_non_dict_returns_empty(self, tmp_path):
        p = tmp_path / "tag_edits.json"
        p.write_text('["x"]', encoding="utf-8")
        assert read_tag_edits(p) == {}

    def test_dirty_values_normalized_leniently(self, tmp_path):
        # 手改的文件：非字符串元素丢弃、空白/重复去掉、超长截断、超量截掉
        p = tmp_path / "tag_edits.json"
        p.write_text(json.dumps({
            " u1 ": [" 逆袭 ", "逆袭", "", None, "x" * 40] + [f"t{i}" for i in range(300)],
            "u2": "不是数组",
        }, ensure_ascii=False), encoding="utf-8")
        out = read_tag_edits(p)
        assert list(out) == ["u1"]
        tags = out["u1"]
        assert tags[0] == "逆袭"
        assert len([t for t in tags if t == "逆袭"]) == 1
        assert all(len(t) <= MAX_TAG_LEN for t in tags)
        assert len(tags) == MAX_TAGS

    def test_save_overwrites_and_dedupes(self, tmp_path):
        p = tmp_path / "tag_edits.json"
        save_tags("u1", ["逆袭", " 逆袭 ", "甜宠"], p)
        save_tags("u1", ["爽剧"], p)          # 整份覆盖
        assert read_tag_edits(p) == {"u1": ["爽剧"]}

    def test_save_allows_empty_list(self, tmp_path):
        p = tmp_path / "tag_edits.json"
        assert save_tags("u1", [], p) == []
        assert read_tag_edits(p) == {"u1": []}   # 空 ≠ 没编辑过
        assert edited_count(p) == 1

    def test_save_rejects_too_many(self, tmp_path):
        with pytest.raises(ValueError):
            save_tags("u1", [f"t{i}" for i in range(MAX_TAGS + 1)], tmp_path / "t.json")

    def test_save_rejects_too_long(self, tmp_path):
        with pytest.raises(ValueError):
            save_tags("u1", ["x" * (MAX_TAG_LEN + 1)], tmp_path / "t.json")

    def test_save_rejects_blank_uid(self, tmp_path):
        with pytest.raises(ValueError):
            save_tags("  ", ["逆袭"], tmp_path / "t.json")

    def test_reset(self, tmp_path):
        p = tmp_path / "tag_edits.json"
        save_tags("u1", ["逆袭"], p)
        save_tags("u2", ["甜宠"], p)
        assert reset_tags("u1", p) is True
        assert read_tag_edits(p) == {"u2": ["甜宠"]}
        assert reset_tags("不存在", p) is False


# ------------------------------ API 函数级 ------------------------------

@pytest.fixture
def tmp_stores(tmp_path, monkeypatch):
    """把两个人工数据文件都指到临时目录（不碰 data/user/ 下的真实文件）。"""
    monkeypatch.setattr(tagedits, "DEFAULT_PATH", tmp_path / "tag_edits.json")
    monkeypatch.setattr(tagblock, "DEFAULT_PATH", tmp_path / "hidden_tags.json")


def list_dramas(**kw):
    """直接调端点函数时 Query 默认值不生效，显式给全参数。"""
    d = dict(page=1, page_size=100, site=None, q=None, has_detail=None,
             fav=None, only=None, sort="views", order="desc")
    d.update(kw)
    return api.list_dramas(**d)


def pick_drama():
    """挑一部有标签、有标题的剧。"""
    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    try:
        for uid, title, raw in con.execute(
                "SELECT uid, title, tags FROM dramas "
                "WHERE tags IS NOT NULL AND tags != '' AND title IS NOT NULL "
                "AND title != '' LIMIT 200"):
            tags = json.loads(raw)
            if tags:
                return uid, title, [t for t in tags if isinstance(t, str)]
    finally:
        con.close()
    pytest.skip("库里没有带标签的剧")


def uids_of(**kw):
    return {it["uid"] for it in list_dramas(**kw)["items"]}


class TestApi:
    def test_save_makes_effective_tags_visible_everywhere(self, tmp_stores):
        uid, title, original = pick_drama()
        r = api.drama_tags_save(uid, api.TagEditBody(tags=["测试标签A", "测试标签B"]))
        assert r["tags"] == ["测试标签A", "测试标签B"] and r["edited"]

        # 详情：生效标签 + 原始标签（供恢复）
        d = api.get_drama(uid)
        assert d["tags"] == ["测试标签A", "测试标签B"]
        assert d["tags_edited"] is True
        assert d["tags_original"] == original

        # 列表里同一部剧也是生效标签
        me = next(it for it in list_dramas(q=title)["items"] if it["uid"] == uid)
        assert me["tags"] == ["测试标签A", "测试标签B"] and me["tags_edited"]

    def test_q_search_uses_effective_tags(self, tmp_stores):
        uid, title, original = pick_drama()
        api.drama_tags_save(uid, api.TagEditBody(tags=["测试独有标签"]))

        assert uid in uids_of(q="测试独有标签")
        # 删掉的原始标签不再能搜到这部剧（生效标签口径）
        assert uid not in uids_of(q=original[0])

    def test_blocked_tag_uses_effective_tags(self, tmp_stores):
        uid, title, original = pick_drama()
        api.drama_tags_save(uid, api.TagEditBody(tags=["暑期限定"]))
        tagblock.add_hidden_tag("暑期限定")

        assert uid not in uids_of(q=title)          # 生效标签命中屏蔽
        api.drama_tags_save(uid, api.TagEditBody(tags=["清爽"]))
        assert uid in uids_of(q=title)              # 改名去掉屏蔽词后回来

    def test_blocked_original_tag_ignored_after_edit(self, tmp_stores):
        # 原始标签在屏蔽清单里，但人工编辑把它去掉了 → 这部剧应当能出现
        uid, title, original = pick_drama()
        tagblock.add_hidden_tag(original[0])
        assert uid not in uids_of(q=title)

        api.drama_tags_save(uid, api.TagEditBody(tags=["新标签"]))
        assert uid in uids_of(q=title)

    def test_all_tags_counts_reflect_edits(self, tmp_stores):
        uid, _title, _original = pick_drama()
        api.drama_tags_save(uid, api.TagEditBody(tags=["计数测试标签"]))
        data = api.all_tags(q="计数测试标签")
        assert data["total"] == 1
        assert data["items"][0]["tag"] == "计数测试标签"
        assert data["items"][0]["count"] >= 1

    def test_reset_restores_original(self, tmp_stores):
        uid, title, original = pick_drama()
        api.drama_tags_save(uid, api.TagEditBody(tags=["临时标签"]))
        r = api.drama_tags_reset(uid)
        assert r["edited"] is False and r["tags"] == original

        d = api.get_drama(uid)
        assert d["tags_edited"] is False
        assert d["tags"] == original
        assert "tags_original" not in d

    def test_validation_400(self, tmp_stores):
        uid, _title, _original = pick_drama()
        with pytest.raises(HTTPException) as e1:
            api.drama_tags_save(uid, api.TagEditBody(tags=["x" * (MAX_TAG_LEN + 1)]))
        assert e1.value.status_code == 400

        with pytest.raises(HTTPException) as e2:
            api.drama_tags_save(uid, api.TagEditBody(
                tags=[f"t{i}" for i in range(MAX_TAGS + 1)]))
        assert e2.value.status_code == 400

    def test_unknown_uid_404(self, tmp_stores):
        with pytest.raises(HTTPException) as e:
            api.drama_tags_save("nope:none", api.TagEditBody(tags=["x"]))
        assert e.value.status_code == 404

    def test_page_total_unchanged_without_blocked(self, tmp_stores):
        # 标签编辑不增删剧，列表总数只受屏蔽影响
        before = list_dramas(page_size=1)["total"]
        uid, _title, _original = pick_drama()
        api.drama_tags_save(uid, api.TagEditBody(tags=["无关标签"]))
        assert list_dramas(page_size=1)["total"] == before
