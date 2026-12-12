# -*- coding: utf-8 -*-
"""收藏存取层测试（favorites.py）：读写、幂等、坏文件兜底、原子性、打标。"""
import json

from favorites import (favorite_count, mark_favorites, read_favorites,
                       save_favorite, write_favorites)


class TestRead:
    def test_missing_file_is_empty(self, tmp_path):
        assert read_favorites(tmp_path / "nope.json") == {}

    def test_roundtrip(self, tmp_path):
        p = tmp_path / "favorites.json"
        write_favorites({"xduanju:a": "2026-11-27T22:00:00+08:00"}, p)
        assert read_favorites(p) == {"xduanju:a": "2026-11-27T22:00:00+08:00"}

    def test_corrupt_file_returns_empty(self, tmp_path):
        p = tmp_path / "favorites.json"
        p.write_text("{不是 JSON", encoding="utf-8")
        assert read_favorites(p) == {}

    def test_non_dict_returns_empty(self, tmp_path):
        p = tmp_path / "favorites.json"
        p.write_text("[1, 2]", encoding="utf-8")
        assert read_favorites(p) == {}

    def test_dirty_keys_and_values_normalized(self, tmp_path):
        p = tmp_path / "favorites.json"
        p.write_text(json.dumps({" xduanju:a ": 123, "": "skip", None: "x"}),
                     encoding="utf-8")
        # None 键 json.dumps 会变 "null"；空键被剔除
        out = read_favorites(p)
        assert "xduanju:a" in out
        assert "" not in out


class TestSave:
    def test_add_then_remove(self, tmp_path):
        p = tmp_path / "favorites.json"
        fav, at = save_favorite("xduanju:a", True, p)
        assert fav and at
        assert read_favorites(p) == {"xduanju:a": at}
        fav, at = save_favorite("xduanju:a", False, p)
        assert not fav and at == ""
        assert read_favorites(p) == {}

    def test_re_fav_keeps_original_time(self, tmp_path):
        p = tmp_path / "favorites.json"
        _, at1 = save_favorite("xduanju:a", True, p)
        _, at2 = save_favorite("xduanju:a", True, p)   # 误点第二次
        assert at1 == at2                              # 收藏时间不被改掉

    def test_unfav_when_not_faved_is_ok(self, tmp_path):
        fav, at = save_favorite("xduanju:none", False, tmp_path / "f.json")
        assert not fav and at == ""

    def test_count(self, tmp_path):
        p = tmp_path / "favorites.json"
        assert favorite_count(p) == 0
        save_favorite("xduanju:a", True, p)
        save_favorite("xduanju:b", True, p)
        assert favorite_count(p) == 2

    def test_write_is_atomic_json(self, tmp_path):
        # 写完不留 .tmp，且文件是合法 JSON
        p = tmp_path / "favorites.json"
        save_favorite("xduanju:a", True, p)
        assert not (tmp_path / "favorites.json.tmp").exists()
        assert isinstance(json.loads(p.read_text(encoding="utf-8")), dict)


class TestMark:
    def test_mark_items(self, tmp_path):
        p = tmp_path / "favorites.json"
        save_favorite("x:a", True, p)
        items = [{"uid": "x:a", "title": "A"}, {"uid": "x:b", "title": "B"}]
        mark_favorites(items, p)
        assert items[0]["favorite"] is True and items[0]["faved_at"]
        assert items[1]["favorite"] is False and items[1]["faved_at"] == ""

    def test_unknown_uid_untouched(self, tmp_path):
        p = tmp_path / "favorites.json"
        save_favorite("x:a", True, p)
        items = [{"uid": "y:gone"}]
        mark_favorites(items, p)
        assert items[0]["favorite"] is False
