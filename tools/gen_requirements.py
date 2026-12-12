#!/usr/bin/env python3
"""从 pyproject.toml 生成两个锁文件。

    requirements.txt        运行时依赖（含 uvicorn[standard] 的 extras）
    requirements-dev.txt    运行时 + 测试依赖

为什么需要锁文件：pyproject 里只有 `>=` 下限，上游发一个破坏性小版本就会让
CI 和发布包莫名其妙变红。锁文件把解析结果固定下来，升级变成一次显式动作。

为什么用 uv 而不是 pip freeze：
1. pip freeze 只能描述「本机装了什么」，Windows 上生成的清单缺 uvloop 这类
   只在 POSIX 存在的包，Linux CI 直接装不起来；
2. `uv pip compile --universal` 会为每个平台相关的包写出环境标记，
   一份文件同时适配 win32 / linux / mac。

重新生成（改完 pyproject 的依赖后）：

    pip install uv
    python tools/gen_requirements.py

升级到最新版（不推荐随手做，先在分支上跑通 CI）：

    python tools/gen_requirements.py --upgrade

校验锁文件是否仍与 pyproject 一致（CI 用，不一致时退出码 1）：

    python tools/gen_requirements.py --check
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# (输出文件, 额外参数, 说明)
TARGETS = [
    ("requirements.txt", [], "运行时依赖"),
    ("requirements-dev.txt", ["--extra", "dev"], "运行时 + 测试依赖"),
]

HEADER = """\
# 自动生成，请勿手改 —— 来源 pyproject.toml。
# 重新生成：python tools/gen_requirements.py
# 升级依赖：python tools/gen_requirements.py --upgrade
#
# {desc}。环境标记（如 uvloop 的 sys_platform）由 uv --universal 写出，
# 同一份文件在 Windows / Linux / macOS 上都可安装。
"""


def _uv() -> list[str]:
    """优先用当前解释器里装的 uv 模块，退回 PATH 里的 uv 可执行文件。"""
    try:
        subprocess.run([sys.executable, "-m", "uv", "--version"],
                       capture_output=True, check=True)
        return [sys.executable, "-m", "uv"]
    except (subprocess.CalledProcessError, OSError):
        exe = shutil.which("uv")
        if not exe:
            raise SystemExit(
                "找不到 uv。先安装：pip install uv（或见 https://docs.astral.sh/uv/）")
        return [exe]


def declared_deps(extra: str | None = None) -> list[str]:
    """pyproject 里声明的依赖（未锁版本）。"""
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    specs = list(data["project"]["dependencies"])
    if extra:
        specs += data["project"]["optional-dependencies"][extra]
    return specs


def dep_names(extra: str | None = None) -> list[str]:
    """只留包名（带 extras，去掉版本约束）。

    CI 的「跟上游最新」那一格用它装依赖：那格存在的意义就是不等锁文件，
    但要装的包集合必须和 pyproject 一致，否则漏装某个依赖会以「测试失败」
    的面目出现，很难查。

    刻意不带 `>=`：这串东西要进 shell，`fastapi>=0.110` 会被 bash 当成
    `> =0.110` 重定向，凭空多出一个文件而参数没了。
    """
    names = []
    for spec in declared_deps(extra):
        # 截到第一个版本约束符号之前，保留 [extra]
        cut = min((i for i in (spec.find(c) for c in "<>=!~; ") if i >= 0),
                  default=len(spec))
        names.append(spec[:cut].strip())
    return names


def compile_one(out: Path, extra: list[str], desc: str, upgrade: bool) -> str:
    """解析一次依赖，返回该写进锁文件的完整文本（含头部注释）。

    out 只是 uv 的写入目标：--check 时传临时文件，别动仓库里那份。
    """
    cmd = [
        *_uv(), "pip", "compile",
        "--universal",              # 跨平台：写出 sys_platform 等标记
        "--python-version", "3.13",  # 打包版用的运行时，也是 CI 的主版本
        "--no-header", "--no-annotate", "--quiet",
        *(["--upgrade"] if upgrade else []),
        *extra,
        "pyproject.toml",
        "-o", str(out),
    ]
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise SystemExit(f"生成 {out.name} 失败：\n{proc.stdout}\n{proc.stderr}")
    body = out.read_text(encoding="utf-8")
    return HEADER.format(desc=desc) + body


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="生成依赖锁文件")
    ap.add_argument("--upgrade", action="store_true", help="重新解析到最新版本")
    ap.add_argument("--check", action="store_true",
                    help="只校验锁文件是否与 pyproject 一致，不写文件")
    ap.add_argument("--print-deps", choices=["runtime", "dev"], metavar="SET",
                    help="每行打印一个 pyproject 里声明的包名（带 extras、不带"
                         "版本约束），给 CI 的「跟上游最新」那一格用")
    args = ap.parse_args(argv)

    if args.print_deps:
        for name in dep_names("dev" if args.print_deps == "dev" else None):
            print(name)
        return 0

    # --check 不能碰仓库里的锁文件：校验过程中把文件改掉，等于「检查即修复」，
    # 而且改完还返回失败，下次跑就绿了 —— 谁也不知道中间发生了什么。
    tmpdir = tempfile.mkdtemp(prefix="dramadb_req_")
    try:
        for name, extra, desc in TARGETS:
            path = ROOT / name
            before = path.read_text(encoding="utf-8") if path.exists() else ""
            scratch = Path(tmpdir) / name
            rendered = compile_one(scratch, extra, desc, args.upgrade)

            if args.check:
                if before != rendered:
                    print(f"{name} 与 pyproject.toml 不一致，请运行 "
                          f"python tools/gen_requirements.py", file=sys.stderr)
                    return 1
                print(f"{name} 与 pyproject.toml 一致")
            elif before == rendered:
                print(f"{name} 无需更新")
            else:
                path.write_text(rendered, encoding="utf-8", newline="\n")
                print(f"已写入 {name}")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
