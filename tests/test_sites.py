# -*- coding: utf-8 -*-
"""站点清单的单一来源校验。

sites.py 是唯一来源，frontend/sites.js 是它的生成物。这组用例保证两件事：
生成物没有过期，以及注册表本身没有重复/空值这类低级错误。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import sites  # noqa: E402
from tools import gen_sites_js  # noqa: E402


def test_sites_js_is_up_to_date():
    """改了 sites.py 却忘了重跑生成脚本时，这里会红。"""
    want = gen_sites_js.render()
    have = gen_sites_js.TARGET.read_text(encoding="utf-8")
    assert have == want, (
        "frontend/sites.js 与 sites.py 不一致，请运行 "
        "python tools/gen_sites_js.py"
    )


def test_generated_js_declares_expected_globals():
    js = gen_sites_js.render()
    assert "window.SITE_NAMES" in js
    assert "window.SITE_ORDER" in js
    # 站点键要按顺序出现在 SITE_ORDER 里，前端筛选条的顺序靠它
    order = re.search(r"window\.SITE_ORDER = \[(.*?)\];", js, re.S).group(1)
    assert [k.strip().strip('"') for k in order.split(",") if k.strip()] == list(sites.SITE_PRIORITY)


def test_no_duplicate_or_empty_entries():
    keys = [k for k, _ in sites.SITES]
    names = [n for _, n in sites.SITES]
    assert len(keys) == len(set(keys)), f"站点键重复：{keys}"
    assert len(names) == len(set(names)), f"展示名重复：{names}"
    assert all(k and n for k, n in sites.SITES), "站点键或展示名不能为空"
    assert all(k == k.strip() and n == n.strip() for k, n in sites.SITES), "首尾不能有空格"


def test_rank_follows_declaration_order():
    for i, key in enumerate(sites.SITE_PRIORITY):
        assert sites.site_rank(key) == i
    # 未注册站点排在所有已注册站点之后
    assert sites.site_rank("brandnew") == len(sites.SITE_PRIORITY)


def test_site_name_falls_back_to_key():
    assert sites.site_name("xduanju") == "X短剧"
    assert sites.site_name("brandnew") == "brandnew"
    assert sites.site_name("") == ""


def test_comments_uses_the_shared_registry():
    """comments.py 不应该再自带一份顺序。"""
    import comments

    assert comments.SITE_PRIORITY == sites.SITE_PRIORITY
    src = (ROOT / "comments.py").read_text(encoding="utf-8")
    assert "huangguoai" not in src, "comments.py 里还有硬编码的站点键"


@pytest.mark.parametrize("site", sites.SITE_PRIORITY)
def test_every_site_has_a_display_name(site: str):
    assert sites.site_name(site) not in ("", site) or site == sites.SITE_NAMES[site]
