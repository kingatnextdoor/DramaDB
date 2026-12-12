#!/usr/bin/env python3
"""生成 GitHub Release 的正文。

正文 = CHANGELOG 里该版本的段落 + 一段固定的「下载 / 校验 / 怎么跑」。

刻意不从 git log 自动生成：这个仓库的提交信息是给维护者看的（`refactor: 第 2 批
—— 站点顺序单一来源…`），直接扔进 Release 页面对使用者没有意义。CHANGELOG 才是
面向使用者的那份文案，两处都写等于迟早不一致，所以这里只认 CHANGELOG。

用法
----
    python tools/release_notes.py --version 0.1.0 --zip _build/DramaDB-v0.1.0-win64.zip
    python tools/release_notes.py --version 0.1.0 --zip ... --out notes.md
"""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHANGELOG = ROOT / "CHANGELOG.md"

# `## [0.1.0] — 2026-12-04` / `## [Unreleased]`
_HEADING = re.compile(r"^##\s+\[([^\]]+)\]", re.M)

FOOTER = """\
---

**下载**：`{zip_name}`（{size:.1f} MB，Windows 10/11 x64，解压即用）
**SHA256**：`{sha256}`

解压后双击 `启动.bat`，浏览器会自动打开 <http://127.0.0.1:8098/>。
包内自带 Python 3.13 运行时和 40 部虚构短剧，不需要装任何东西；
换成自己的数据见 `使用说明.txt`。
"""


def section(changelog: str, version: str) -> str:
    """取出 CHANGELOG 里某个版本的正文（不含标题行本身）。

    找不到就抛 ValueError —— 宁可让发布失败，也不要发一个正文空白的 Release。
    """
    heads = list(_HEADING.finditer(changelog))
    for i, m in enumerate(heads):
        if m.group(1).strip() != version:
            continue
        # 从标题行的行尾开始：`## [0.1.0] — 2026-12-04` 里 `— 2026-12-04` 属于标题，
        # 不该混进正文第一行
        nl = changelog.find("\n", m.end())
        start = len(changelog) if nl < 0 else nl + 1
        end = heads[i + 1].start() if i + 1 < len(heads) else len(changelog)
        body = changelog[start:end].strip("\n")
        # 去掉段落末尾的分隔线（`---`），免得和 FOOTER 里那条撞在一起
        body = body.rstrip().rstrip("-").rstrip()
        # 文件末尾的链接定义（`[0.1.0]: https://...`）属于 Keep a Changelog 的
        # 排版附属物，最后一个版本的段落会把它们一起吞进来，这里剔掉
        return re.sub(r"\n(?:\[[^\]]+\]:\s*\S+\n?)+\s*$", "", body)
    raise ValueError(
        f"CHANGELOG.md 里没有 [ {version} ] 这一段。发布前先把 [Unreleased] 的内容"
        f"整理成 `## [{version}] — YYYY-MM-DD`。")


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def render(version: str, changelog: str, zip_path: Path) -> str:
    body = section(changelog, version).rstrip()
    footer = FOOTER.format(
        zip_name=zip_path.name,
        size=zip_path.stat().st_size / 1048576,
        sha256=sha256_of(zip_path),
    )
    return f"{body}\n\n{footer}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="生成 Release 正文")
    ap.add_argument("--version", required=True, help="x.y.z（与 pyproject 一致）")
    ap.add_argument("--zip", required=True, type=Path, help="构建产出的 zip")
    ap.add_argument("--out", type=Path, default=None,
                    help="写到文件；默认打到 stdout")
    args = ap.parse_args(argv)

    if not args.zip.is_file():
        print(f"找不到 {args.zip}", file=sys.stderr)
        return 1
    try:
        notes = render(args.version, CHANGELOG.read_text(encoding="utf-8"), args.zip)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.out:
        args.out.write_text(notes, encoding="utf-8", newline="\n")
        print(f"已写入 {args.out}（{len(notes)} 字符）")
    else:
        print(notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
