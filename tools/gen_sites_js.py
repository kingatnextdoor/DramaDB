#!/usr/bin/env python3
"""把 sites.py 的站点清单生成为 frontend/sites.js。

前端是零构建的静态页，不能直接 import Python，所以站点数据落成一个普通
<script> 文件。它和 sites.py 之间只有这一个方向的数据流：改 sites.py →
重跑本脚本。反向手改 sites.js 会被 tests/test_sites.py 判为不一致。

用法：
    python tools/gen_sites_js.py            # 写入 frontend/sites.js
    python tools/gen_sites_js.py --check    # 只校验，不一致则退出码 1
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import sites  # noqa: E402

TARGET = ROOT / "frontend" / "sites.js"

HEADER = """\
/* 自动生成，请勿手改 —— 数据来源 sites.py。
   改站点后重新生成：python tools/gen_sites_js.py
   tests/test_sites.py 会校验本文件与 sites.py 是否一致。 */
"""


def render() -> str:
    """返回 sites.js 的完整文本（含末尾换行）。"""
    names = json.dumps(sites.SITE_NAMES, ensure_ascii=False, indent=2)
    order = json.dumps(list(sites.SITE_PRIORITY), ensure_ascii=False, indent=2)
    return (
        HEADER
        + "\n\"use strict\";\n\n"
        + "/* 站点键 → 展示名 */\n"
        + f"window.SITE_NAMES = {names};\n\n"
        + "/* 顺序即优先级：站点筛选条按此排列，评论主 uid 也按此挑选 */\n"
        + f"window.SITE_ORDER = {order};\n"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="生成 frontend/sites.js")
    ap.add_argument("--check", action="store_true",
                    help="只校验，不写文件；不一致时退出码 1")
    args = ap.parse_args(argv)

    want = render()
    have = TARGET.read_text(encoding="utf-8") if TARGET.exists() else ""

    if args.check:
        if want != have:
            print(f"{TARGET} 与 sites.py 不一致，请运行 "
                  f"python tools/gen_sites_js.py", file=sys.stderr)
            return 1
        print(f"{TARGET} 与 sites.py 一致")
        return 0

    if want == have:
        print(f"{TARGET} 无需更新")
        return 0
    TARGET.write_text(want, encoding="utf-8", newline="\n")
    print(f"已写入 {TARGET}（{len(sites.SITES)} 个站点）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
