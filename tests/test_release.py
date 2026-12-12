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
