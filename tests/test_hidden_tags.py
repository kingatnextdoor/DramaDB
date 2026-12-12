# -*- coding: utf-8 -*-
"""屏蔽标签存取层测试（hidden_tags.py）：读写、幂等、坏文件兜底、原子性、空白标签拒绝。"""
import json

from hidden_tags import (add_hidden_tag, hidden_tag_count, read_hidden_tags,
                         remove_hidden_tag, write_hidden_tags)


class TestRead:
    def test_missing_file_is_empty(self, tmp_path):
        assert read_hidden_tags(tmp_path / "nope.json") == {}

    def test_roundtrip(self, tmp_path):
        p = tmp_path / "hidden_tags.json"
        write_hidden_tags({"逆袭": "2026-11-29T10:00:00+08:00"}, p)
        assert read_hidden_tags(p) == {"逆袭": "2026-11-29T10:00:00+08:00"}

    def test_corrupt_file_returns_empty(self, tmp_path):
        p = tmp_path / "hidden_tags.json"
        p.write_text("{不是 JSON", encoding="utf-8")
        assert read_hidden_tags(p) == {}

    def test_non_dict_returns_empty(self, tmp_path):
        p = tmp_path / "hidden_tags.json"
        p.write_text("[1, 2]", encoding="utf-8")
        assert read_hidden_tags(p) == {}

    def test_dirty_keys_and_values_normalized(self, tmp_path):
        p = tmp_path / "hidden_tags.json"
        p.write_text(json.dumps({" 逆袭 ": 123, "": "skip", None: "x"}),
                     encoding="utf-8")
        # None 键 json.dumps 会变 "null"；空键被剔除
        out = read_hidden_tags(p)
        assert "逆袭" in out
        assert "" not in out


class TestAddRemove:
    def test_add_then_remove(self, tmp_path):
        p = tmp_path / "hidden_tags.json"
        ok, at = add_hidden_tag("逆袭", p)
        assert ok and at
        assert read_hidden_tags(p) == {"逆袭": at}
        removed = remove_hidden_tag("逆袭", p)
        assert removed
        assert read_hidden_tags(p) == {}

    def test_re_add_keeps_original_time(self, tmp_path):
        p = tmp_path / "hidden_tags.json"
        _, at1 = add_hidden_tag("逆袭", p)
        _, at2 = add_hidden_tag("逆袭", p)   # 重复加入
        assert at1 == at2                     # 加入时间不被改掉

    def test_remove_when_not_blocked_is_ok(self, tmp_path):
        assert remove_hidden_tag("没屏蔽过", tmp_path / "h.json") is False

    def test_blank_tag_rejected(self, tmp_path):
        p = tmp_path / "hidden_tags.json"
        ok, at = add_hidden_tag("   ", p)
        assert not ok and at == ""
        assert read_hidden_tags(p) == {}

    def test_tag_with_spaces_stripped(self, tmp_path):
        p = tmp_path / "hidden_tags.json"
        ok, at = add_hidden_tag("  逆袭  ", p)
        assert ok and read_hidden_tags(p) == {"逆袭": at}

    def test_count(self, tmp_path):
        p = tmp_path / "hidden_tags.json"
        assert hidden_tag_count(p) == 0
        add_hidden_tag("逆袭", p)
        add_hidden_tag("甜宠", p)
        assert hidden_tag_count(p) == 2

    def test_write_is_atomic_json(self, tmp_path):
        # 写完不留 .tmp，且文件是合法 JSON
        p = tmp_path / "hidden_tags.json"
        add_hidden_tag("逆袭", p)
        assert not (tmp_path / "hidden_tags.json.tmp").exists()
        assert isinstance(json.loads(p.read_text(encoding="utf-8")), dict)
