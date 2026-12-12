# -*- coding: utf-8 -*-
"""前端脚本的守卫：语法能不能过、纯函数用例能不能过。

前端是零构建的静态页，改错一个括号只有打开浏览器才会发现。CI 的三个平台
runner 都自带 node，所以这里直接调 node，让 `pytest` 仍然是唯一的测试入口：
本机没装 node 时整组 skip，不会因为缺工具而变红。
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="未安装 node，跳过前端检查")

JS_FILES = ["sites.js", "pure.js", "app.js", "ed2k.js", "tags.js", "comments.js"]


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [NODE, *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )


@pytest.mark.parametrize("name", JS_FILES)
def test_js_syntax(name: str):
    """node --check 只解析不执行，能抓住语法错误但不需要 DOM。"""
    proc = _run("--check", str(FRONTEND / name))
    assert proc.returncode == 0, f"{name} 语法错误：\n{proc.stderr}"


def test_pure_functions():
    """pure.js 的用例（tests/js/pure.test.js）。"""
    proc = _run("--test", "tests/js/pure.test.js")
    assert proc.returncode == 0, f"前端用例失败：\n{proc.stdout}\n{proc.stderr}"


def test_index_loads_scripts_in_order():
    """sites.js / pure.js 必须在 app.js 之前，否则 app.js 一加载就 ReferenceError。"""
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    order = [html.index(f'src="{n}"') for n in ("sites.js", "pure.js", "app.js")]
    assert order == sorted(order), "index.html 里 sites.js → pure.js → app.js 顺序被改了"


def test_app_js_has_no_leftover_definitions():
    """纯函数只应存在于 pure.js，避免两份实现慢慢跑偏。"""
    app = (FRONTEND / "app.js").read_text(encoding="utf-8")
    for name in ("function escapeHtml", "function fmtViews", "function fmtDuration",
                 "function coverSrc", "const SITE_NAMES", "const DEFAULTS"):
        assert name not in app, f"app.js 里又出现了 {name}，应该只在 pure.js"
