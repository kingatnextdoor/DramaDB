# -*- coding: utf-8 -*-
"""发布链路的两块纯逻辑：版本号校验、Release 正文生成。

构建本身（下载 embeddable Python、打 zip、解压后真启动）只在 Windows 上跑，
CI 的 release 工作流负责；这里测的是「不需要网络也不需要 Windows」的部分，
也是发布时最容易出错的判断：版本号对不上、CHANGELOG 没整理。
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tools.build_demo_release as build  # noqa: E402
import tools.release_notes as notes  # noqa: E402

CHANGELOG = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 版本号
# ---------------------------------------------------------------------------

def test_project_version_is_semver():
    v = build.project_version()
    assert build.VERSION_RE.match(v), f"pyproject 的 version 不是 x.y.z：{v}"


def test_api_version_matches_pyproject():
    """FastAPI 的 `version` 也得跟着改。

    `/openapi.json` 里那个 version 是给使用者看的，和包名对不上时没人会发现
    —— 它不会让任何东西坏掉，只会让「我装的是哪个版本」变成猜谜。
    """
    import api

    assert api.app.version == build.project_version()


def test_changelog_has_section_for_current_version():
    """当前版本在 CHANGELOG 里必须有一段——发布时 guard 会查这个。

    提前在测试里查，是为了让「忘了整理 CHANGELOG」在提交时就红，
    而不是等到打了 tag、release 工作流跑到一半才失败。
    """
    body = notes.section(CHANGELOG, build.project_version())
    assert body.strip(), f"CHANGELOG 里 [{build.project_version()}] 这一段是空的"


def test_check_version_accepts_matching():
    v = build.project_version()
    assert build.check_version(v) == v


@pytest.mark.parametrize("bad", ["v0.1.0", "0.1", "1", "0.1.0-rc1", ""])
def test_check_version_rejects_bad_format(bad):
    """带 v 前缀会拼出 DramaDB-vv0.1.0，带后缀会拼出 DramaDB-v0.1.0-rc1-win64。"""
    with pytest.raises(SystemExit):
        build.check_version(bad)


def test_check_version_rejects_mismatch_with_pyproject():
    """tag 说 9.9.9、代码说 0.1.0 —— 这种包发出去用户根本分不清版本。"""
    with pytest.raises(SystemExit) as exc:
        build.check_version("9.9.9")
    assert "pyproject" in str(exc.value)


# ---------------------------------------------------------------------------
# CHANGELOG 段落抽取
# ---------------------------------------------------------------------------

def test_section_does_not_leak_heading_date():
    """`## [0.1.0] — 2026-12-04` 里的日期属于标题，不该跑到正文第一行。"""
    body = notes.section(CHANGELOG, "0.1.0")
    assert not body.startswith("—")
    assert body.startswith("首个公开版本")


def test_section_does_not_leak_link_definitions():
    """文件末尾的 `[0.1.0]: https://...` 是排版附属物，最后一个段落会把它吞进来。"""
    body = notes.section(CHANGELOG, "0.1.0")
    assert "[0.1.0]: http" not in body
    assert "[Unreleased]: http" not in body


def test_section_stops_at_next_heading():
    text = (
        "## [Unreleased]\n\n- 还没发的东西\n\n"
        "## [1.2.3] — 2026-01-01\n\n- 已发的东西\n\n"
        "## [1.2.2] — 2025-12-01\n\n- 更早的东西\n"
    )
    assert notes.section(text, "1.2.3").strip() == "- 已发的东西"
    assert notes.section(text, "Unreleased").strip() == "- 还没发的东西"


def test_section_raises_when_version_missing():
    """宁可发布失败，也不要发一个正文空白的 Release。"""
    with pytest.raises(ValueError) as exc:
        notes.section(CHANGELOG, "99.99.99")
    assert "Unreleased" in str(exc.value), "报错要告诉人下一步怎么做"


# ---------------------------------------------------------------------------
# 正文拼装
# ---------------------------------------------------------------------------

def _fake_zip(tmp_path: Path, size: int = 12345) -> Path:
    p = tmp_path / "DramaDB-v0.1.0-win64.zip"
    p.write_bytes(b"x" * size)
    return p


def test_render_contains_body_and_footer(tmp_path):
    z = _fake_zip(tmp_path)
    text = notes.render("0.1.0", CHANGELOG, z)

    assert "首个公开版本" in text
    assert z.name in text
    assert hashlib.sha256(b"x" * 12345).hexdigest() in text
    assert "12.0 MB" in text or "0.0 MB" in text     # 大小按 MB 保留一位


def test_render_has_no_leading_blank_line(tmp_path):
    text = notes.render("0.1.0", CHANGELOG, _fake_zip(tmp_path))
    assert text.splitlines()[0].strip(), "正文第一行不能是空行"


def test_sha256_of_matches_hashlib(tmp_path):
    z = _fake_zip(tmp_path, size=1000)
    assert notes.sha256_of(z) == hashlib.sha256(z.read_bytes()).hexdigest()


def test_release_notes_cli_fails_without_section(tmp_path, capsys):
    z = _fake_zip(tmp_path)
    rc = notes.main(["--version", "99.99.99", "--zip", str(z)])
    assert rc == 1
    assert "CHANGELOG" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# 启动脚本：判断「已经有实例在跑」的依据
# ---------------------------------------------------------------------------

def _launcher_code() -> str:
    """启动脚本的可执行行（去掉 REM 注释）。

    注释里会提到旧写法和它为什么失效，那是文档，不是行为——守卫只该盯真正
    会被 cmd 执行的命令行。
    """
    lines = build.LAUNCHER.splitlines()
    return "\n".join(l for l in lines if not l.strip().lower().startswith("rem"))


def test_launcher_detects_by_health_not_by_data():
    """探活不能依赖剧库内容。

    早期写法是 curl `/api/dramas?page_size=1` 再 findstr `covers/sample/`
    —— 那是示例版独有的封面路径。导入真实剧库后这个特征消失，启动脚本就认不出
    已在跑的实例，重复双击会在 8099 再起一个。
    """
    code = _launcher_code()
    assert "/api/health" in code
    assert "covers/sample/" not in code, (
        "又拿示例数据当探活特征了：导入真实剧库后它会失效")
    assert "/api/dramas" not in code, "探活不该去读剧库（库缺失或正在替换时会误判）"


def test_launcher_health_marker_is_ascii():
    """findstr 在 cmd 的 GBK 代码页里比中文会失配，标记必须是纯 ASCII。"""
    marker = "dramadb"
    assert marker in build.LAUNCHER.lower()
    assert all(ord(c) < 128 for c in marker)


def test_launcher_hint_follows_packaged_name(tmp_path):
    """导入结束后的提示要指向真实存在的启动脚本。

    绿色包里叫「启动.bat」，源码树里叫 start_site.bat。写死其中一个，
    总有一边的用户照着提示找不到文件。
    """
    import import_site_data

    assert import_site_data.launcher_hint(tmp_path) == "start_site.bat"

    (tmp_path / "启动.bat").write_text("@echo off\n", encoding="gbk")
    assert import_site_data.launcher_hint(tmp_path) == "启动.bat"


def test_launcher_hint_resolves_package_root(tmp_path, monkeypatch):
    """不传 root 时要从 __file__ 认出包根。

    绿色包里模块在 <包>/app/ 下，包根得往上找一层；源码树里就在仓库根，
    不能再往上（否则会去查仓库的父目录，撞见同名文件就误报）。
    """
    import import_site_data

    pkg = tmp_path / "DramaDB-v0.1.0-win64"
    (pkg / "app").mkdir(parents=True)
    (pkg / "启动.bat").write_text("@echo off\n", encoding="gbk")

    monkeypatch.setattr(import_site_data, "__file__", str(pkg / "app" / "import_site_data.py"))
    assert import_site_data.launcher_hint() == "启动.bat"

    src = tmp_path / "DramaDB"
    src.mkdir()
    (src / "start_site.bat").write_text("@echo off\n", encoding="gbk")
    monkeypatch.setattr(import_site_data, "__file__", str(src / "import_site_data.py"))
    assert import_site_data.launcher_hint() == "start_site.bat"


def test_launcher_hint_not_hardcoded():
    """提示语不能是写死的字符串，否则绿色包用户会被指去 start_site.bat。"""
    code = (ROOT / "import_site_data.py").read_text(encoding="utf-8")
    assert 'print("  可启动服务：start_site.bat")' not in code
