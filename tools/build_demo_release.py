#!/usr/bin/env python3
"""构建「开箱即用示例版」压缩包。

产物：_build/DramaDB-v<版本>-win64.zip
内容：官方 embeddable Python + 必需依赖 + 项目源码 + 预置示例数据 + 启动脚本。

设计约束（见 docs/decisions/PACKAGING_PLAN.md）
------------------------------
- 不带在线点播：imageio_ffmpeg / cryptography / xdj_wugua 都不装。
  示例数据的 episodes.src 全为空，点播链路不会触发。
- Python 固定 3.13.14（3.13 系列最后一个提供 Windows 二进制的版本）。
- 依赖用 `pip download --platform win_amd64 --abi cp313` 取 wheel 再解压，
  不运行 embeddable 的 pip，也不需要联网装 pip。
- 预置 data/（copy 模式导入 demo_package），用户解压即用，首次启动无需等待。
- 绝不打包 data/config.toml（含真实 wugua_key 与爬虫库路径）。

用法
----
    .venv\\Scripts\\python.exe tools\\build_demo_release.py
    .venv\\Scripts\\python.exe tools\\build_demo_release.py --version 0.2.0
    .venv\\Scripts\\python.exe tools\\build_demo_release.py --skip-zip   # 只组装目录
    .venv\\Scripts\\python.exe tools\\build_demo_release.py --no-boot-check

版本号默认取 pyproject.toml 的 version，避免"包叫 0.2.0、代码说 0.1.0"。

首次运行会自动下载 embeddable 包与依赖 wheel（约 15 MB），之后走缓存。
打完 zip 会把 zip 解到临时目录真启动一次服务再打接口（--no-boot-check 可跳过）：
只检查文件存在是不够的，路径写错、_pth 少了 site-packages 这类问题只有跑起来才暴露。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "_build"
RELEASE = BUILD / "release"

PY_VERSION = "3.13.14"
PY_ZIP_NAME = f"python-{PY_VERSION}-embed-amd64.zip"
PY_URL = f"https://www.python.org/ftp/python/{PY_VERSION}/{PY_ZIP_NAME}"

# 进包的依赖：版本从 requirements.txt 读，不在这里手抄。
# 只取运行时必需的几个，不带 uvicorn[standard] 的 extras
# （websockets/watchfiles/httptools/yaml 示例版都用不上，白占 8 MB）。
# starlette 单独列出来是为了锁住它——它是 fastapi 的传递依赖，也是最容易
# 被上游小版本改坏的那个，交给 pip 自由解析等于没锁。
RELEASE_DEPS = ("fastapi", "uvicorn", "pydantic", "starlette")


def release_deps() -> list[str]:
    """从锁文件里取出发布包要装的依赖（带精确版本）。"""
    lock = ROOT / "requirements.txt"
    if not lock.is_file():
        raise SystemExit(
            "缺少 requirements.txt，先运行 python tools/gen_requirements.py")

    pinned: dict[str, str] = {}
    for line in lock.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # 带环境标记的行（如 uvloop ; sys_platform != 'win32'）不要：
        # 发布包只面向 win_amd64，这类包本来就不该进包
        if ";" in line:
            continue
        name, _, version = line.partition("==")
        if version:
            pinned[name.strip().lower()] = version.strip()

    missing = [n for n in RELEASE_DEPS if n not in pinned]
    if missing:
        raise SystemExit(
            f"requirements.txt 里缺少 {missing}，锁文件可能已过期，"
            f"先运行 python tools/gen_requirements.py")
    return [f"{n}=={pinned[n]}" for n in RELEASE_DEPS]

# 进包的项目文件。根目录的 .py 全带（总共 200 KB），避免漏掉间接依赖。
EXCLUDE_PY = {"setup.py"}

LAUNCHER = r"""@echo off
setlocal enabledelayedexpansion
title DramaDB 示例版 - 关闭此窗口即停止服务
set "ROOT=%~dp0"

REM ---------- 已经在运行？直接开浏览器 ----------
REM 问 /api/health 要身份标识，**不能靠数据内容**：早期用示例版独有的
REM covers/sample/ 判断，导入真实剧库后这个路径就没了，重复双击会再起一个
REM 实例。health 不碰数据库，库正在被增量替换时也能答话。
for %%P in (8098 8099 8100) do (
    curl -s --max-time 1 "http://127.0.0.1:%%P/api/health" 2>nul | findstr /C:"dramadb" >nul
    if not errorlevel 1 (
        echo.
        echo DramaDB 已经在 %%P 端口运行，正在打开浏览器……
        explorer "http://127.0.0.1:%%P/"
        ping -n 3 127.0.0.1 >nul
        exit /b 0
    )
)

REM ---------- 选一个空闲端口 ----------
set "PORT="
for %%P in (8098 8099 8100) do (
    if not defined PORT (
        netstat -ano | findstr /C:":%%P " | findstr /C:"LISTENING" >nul
        if errorlevel 1 set "PORT=%%P"
    )
)
if not defined PORT (
    echo.
    echo 端口 8098、8099、8100 都被其他程序占用了。
    echo 请先关闭占用这些端口的程序，再重新双击本文件。
    echo.
    pause
    exit /b 1
)

cd /d "%ROOT%app"
echo.
echo ============================================================
echo   DramaDB 示例版
echo.
echo   地址：http://127.0.0.1:%PORT%/
echo   关闭这个窗口 = 停止服务
echo.
echo   这是示例数据，共 40 部虚构短剧，不含真实内容。
echo ============================================================
echo.

REM 服务起来后再开浏览器（ping 延时 3 秒，不依赖 timeout 命令）
start "" /min cmd /c "ping -n 4 127.0.0.1 >nul & explorer http://127.0.0.1:%PORT%/"

"%ROOT%python\python.exe" "%ROOT%app\api.py" --port %PORT%

echo.
echo 服务已停止。按任意键关闭窗口。
pause >nul
"""

README_TXT = """DramaDB 示例版 —— 使用说明
================================================

这是什么
--------
一个在本机运行的短剧资料浏览器。自带 40 部虚构示例剧（约 1000 集），
用来演示筛选、标签、收藏、ED2K 链接等功能。全部数据都是虚构的，
不含任何真实内容，可以随便删改。

怎么用
------
1. 把整个文件夹解压到你有写权限的位置（桌面、D 盘都行）。
   不要放在 C:\\Program Files 下面，那里程序存不了收藏。
2. 双击「启动.bat」。
3. 稍等 2~3 秒，浏览器会自动打开。没打开就手动访问窗口里显示的地址。

关闭黑色窗口 = 停止服务。下次用再双击一次即可，收藏和标签都还在。

常见问题
--------
问：双击后弹「Windows 已保护你的电脑」？
答：右键这个 zip 文件 → 属性 → 勾选「解除锁定」→ 确定，然后重新解压。

问：杀毒软件报警？
答：包里的 python.exe 是 Python 官方的原版文件，没有加壳、没有改过。
   如果被拦，把它加入信任即可。

问：提示端口被占用？
答：启动脚本会自动换用 8099 或 8100。三个都被占用时，会提示你关闭
   占用端口的程序。

问：浏览器打开是空白 / 打不开？
答：先看黑色窗口里有没有红色的报错。如果没有报错，等 5 秒刷新一次。

问：能看视频吗？
答：不能。示例版只带文字和封面，没有视频文件；详情页的分集是灰色的，
   点了不会有反应。这是正常的。

问：我的收藏存在哪？
答：app\\data\\user\\ 目录下。想重置就删掉这个目录里的文件。
   换新版本时注意：数据就在 app 目录里面，整个换 app 会一起没掉。
   所以先把 app\\data\\user\\ 复制出来，新版装好再放回去。

问：能换成自己的数据吗？
答：能。把数据提供方给你的数据包（形如 package-20261212-seq1.zip）
   原样放进 app\\data\\inbox\\，然后双击「启动.bat」即可——不用解压、
   不用敲命令、也不用停服。装没装上看 done\\ 里的日志。
   以后更新数据同理：新包丢进同一个文件夹，站点自己发现并应用。

问：搜索有点慢，或者想少占点磁盘？
答：站点会在后台建一份搜索缓存（app\\data\\cache\\search\\，约 65 MB），
   让搜索快几倍。不想用就在 app\\data\\ 下新建一个文本文件 config.toml，
   内容写：

       [search]
       fts = false

   保存后重启「启动.bat」。搜索会慢一些（结果完全一样），缓存降到 4 MB。
   想恢复就把 false 改成 true，或者删掉这个文件。

技术信息
--------
Python 3.13.14（官方 embeddable 包）+ FastAPI + 原生前端。
服务只监听 127.0.0.1，不对局域网或公网开放。
"""

INBOX_TXT = """数据更新 —— 放这里
================================================

收到的数据包直接丢进这个文件夹就行，不用解压、不用改名。

认两种包：
  delta-000002.zip            增量更新（只有变化的剧）
  package-20261212-seq1.zip   整库（里面是一个完整的 dramas.db）

站点会在启动时、以及运行中每 60 秒自动扫一次：
  发现新包 → 校验 → 应用 → 把包挪到 done\\ 并写一份日志。

应用期间站点照常能看，不用关窗口、不用停服，刷新页面就是新数据。
整库包也一样：第一次装数据、以后换基线，都是往这里放。

怎么确认生效了
--------------
浏览器打开：  http://127.0.0.1:8098/api/data-status

看到 applied_seq 变成新的批次号、dramas 变成新的剧数，就是成功了。
done\\ 里同名的 .log 也写着这次换了多少。

出问题了
--------
- 包出现在 failed\\ 里  → 包坏了或者格式不对，看同名的 .log
- 包还留在这个文件夹里 → 缺了前置批次，last_error 里会写明缺哪几批，
                         补齐后自动继续
- 什么都不动          → 检查这个文件夹的路径是不是 app\\data\\inbox

别往里放的东西
--------------
单独一个 dramas.db 文件，或者把 manifest.json 拆出来放。
要整库替换就给整个包（dramas.db + manifest.json 装在一个文件夹里再压成
zip），站点会自己完成换库；直接覆盖 dramas.db 会把它写坏。
"""


def log(msg: str) -> None:
    print(f"[构建] {msg}")


VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


def project_version() -> str:
    """pyproject.toml 里的版本号——全仓库唯一的版本来源。"""
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def check_version(version: str) -> str:
    """版本号必须和 pyproject 一致，且是纯 x.y.z。

    允许不一致会让 tag、包名、CHANGELOG 三处各说各话；带 v 前缀或 -rc 后缀则
    会让 `DramaDB-v{version}` 拼出 `DramaDB-vv0.2.0` 这种包名。
    """
    if not VERSION_RE.match(version):
        raise SystemExit(f"版本号格式不对：{version!r}（要 x.y.z，不带 v 前缀）")
    declared = project_version()
    if version != declared:
        raise SystemExit(
            f"版本号与 pyproject.toml 不一致：--version {version} vs {declared}。"
            f"发布前先把 pyproject 的 version 改掉。")
    return version


def ensure_python_zip() -> Path:
    path = BUILD / PY_ZIP_NAME
    if path.is_file() and path.stat().st_size > 1_000_000:
        return path
    BUILD.mkdir(parents=True, exist_ok=True)
    log(f"下载 embeddable 包：{PY_URL}")
    with urllib.request.urlopen(PY_URL, timeout=120) as resp, path.open("wb") as f:
        shutil.copyfileobj(resp, f)
    if path.stat().st_size < 1_000_000:
        raise RuntimeError(f"下载失败（{path.stat().st_size} 字节），请检查网络")
    return path


def prepare_python(target: Path) -> None:
    """解压 embeddable 并装依赖 wheel。"""
    if target.exists():
        shutil.rmtree(target)
    log("解压 Python 运行时")
    with zipfile.ZipFile(ensure_python_zip()) as z:
        z.extractall(target)

    # ._pth 决定 sys.path，且会屏蔽脚本目录与 PYTHONPATH：
    # - Lib\site-packages 用于 import fastapi
    # - ..\app 用于 import app_config / db 等项目模块
    tag = "".join(PY_VERSION.split(".")[:2])
    pth = target / f"python{tag}._pth"
    pth.write_text(
        f"python{tag}.zip\n.\nLib\\site-packages\n..\\app\n", encoding="utf-8")

    wheels = download_wheels()
    sp = target / "Lib" / "site-packages"
    sp.mkdir(parents=True, exist_ok=True)
    n = 0
    for whl in sorted(wheels.glob("*.whl")):
        with zipfile.ZipFile(whl) as z:
            for item in z.namelist():
                if ".data/" in item:      # console_scripts 等，用不上
                    continue
                z.extract(item, sp)
        n += 1
    log(f"安装依赖 {n} 个 wheel（{sum(p.stat().st_size for p in wheels.glob('*.whl')) / 1048576:.1f} MB 压缩）")


def download_wheels() -> Path:
    """下载 cp313/win_amd64 的 wheel；依赖清单没变才复用缓存。"""
    dest = BUILD / "wheels"
    deps = release_deps()
    stamp = dest / ".deps"

    # 缓存必须按依赖清单校验：锁文件里升了版本却复用旧 wheel，
    # 打出来的包会静默用回老版本，而日志还写着「复用已有 wheel」。
    if dest.is_dir() and list(dest.glob("*.whl")):
        if stamp.is_file() and stamp.read_text(encoding="utf-8").split() == deps:
            log(f"复用已有 wheel：{len(list(dest.glob('*.whl')))} 个（{', '.join(deps)}）")
            return dest
        log("依赖清单变了，清空 wheel 缓存")
        for whl in dest.glob("*.whl"):
            whl.unlink()

    dest.mkdir(parents=True, exist_ok=True)
    log(f"下载依赖 wheel（cp313 / win_amd64）：{', '.join(deps)}")
    cmd = [sys.executable, "-m", "pip", "download", "-q", "-d", str(dest),
           "--only-binary=:all:", "--platform", "win_amd64",
           "--python-version", "3.13", "--implementation", "cp",
           "--abi", "cp313", *deps]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError("pip download 失败：\n" + proc.stderr.decode("utf-8", "replace"))
    stamp.write_text(" ".join(deps), encoding="utf-8")
    return dest


def copy_app(target: Path) -> None:
    """复制源码与前端。"""
    target.mkdir(parents=True, exist_ok=True)
    for py in sorted(ROOT.glob("*.py")):
        if py.name in EXCLUDE_PY:
            continue
        shutil.copy2(py, target / py.name)
    fe_src, fe_dst = ROOT / "frontend", target / "frontend"
    fe_dst.mkdir()
    # 整目录照搬：vendor/hls.min.js（index.html 无条件引用）与 favicon/（图标、
    # webmanifest）都在子目录里，漏掉就是 404 / 500。
    for item in fe_src.iterdir():
        if item.name == "__pycache__":
            continue
        if item.is_dir():
            shutil.copytree(item, fe_dst / item.name,
                            ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copy2(item, fe_dst / item.name)
    log(f"复制源码 {len(list(target.glob('*.py')))} 个 .py + frontend/"
        f"（{len([p for p in fe_dst.iterdir()])} 个条目）")


def build_data(target: Path) -> None:
    """用 demo_package 生成预置数据（copy 模式，只留 active 与 user）。"""
    tmp = BUILD / "_data_tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    env = os.environ.copy()
    env["XDJ_SITE_DATA_DIR"] = str(tmp)
    log("导入示例数据（copy 模式）")
    proc = subprocess.run(
        [sys.executable, "import_site_data.py", "--source", "demo_package",
         "--media-mode", "copy"],
        cwd=ROOT, env=env, capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError("示例数据导入失败：\n"
                           + proc.stdout.decode("utf-8", "replace")
                           + proc.stderr.decode("utf-8", "replace"))

    data = target / "data"
    (data / "catalog").mkdir(parents=True)
    shutil.copytree(tmp / "catalog" / "active", data / "catalog" / "active")
    if (tmp / "user").is_dir():
        shutil.copytree(tmp / "user", data / "user")

    # 安全检查：绝不能把真实配置带进包
    leaked = data / "config.toml"
    if leaked.exists():
        leaked.unlink()
        log("已移除 data/config.toml（含敏感配置）")
    shutil.rmtree(tmp)
    size = sum(p.stat().st_size for p in data.rglob("*") if p.is_file())
    log(f"预置示例数据 {size / 1024:.0f} KB")


def write_launcher(target: Path) -> None:
    # cmd 默认代码页 936，UTF-8 写中文会乱码 → 用 GBK
    (target / "启动.bat").write_bytes(LAUNCHER.replace("\n", "\r\n").encode("gbk"))
    # 记事本对 UTF-8 无 BOM 在旧系统会乱码 → 带 BOM
    (target / "使用说明.txt").write_text(
        README_TXT.replace("\n", "\r\n"), encoding="utf-8-sig")
    log("写入 启动.bat（GBK）与 使用说明.txt（UTF-8 BOM）")


def write_inbox(target: Path) -> None:
    """预置一个空的投递箱，让「把包丢进去」这件事看得见。

    不预置的话 `data/inbox` 要等第一次扫描才会出现，用户不知道该把包放哪。
    """
    box = target / "app" / "data" / "inbox"
    box.mkdir(parents=True, exist_ok=True)
    (box / "放这里.txt").write_text(
        INBOX_TXT.replace("\n", "\r\n"), encoding="utf-8-sig")
    log("预置投递箱 app/data/inbox")


def copy_license(target: Path) -> None:
    """MIT 要求随分发附带版权与许可声明，压缩包里必须有一份。"""
    src = ROOT / "LICENSE"
    if not src.is_file():
        raise RuntimeError("仓库根目录缺少 LICENSE，不能发布")
    shutil.copy2(src, target / "LICENSE.txt")
    log("写入 LICENSE.txt")


def verify(target: Path) -> None:
    """构建产物自检。"""
    problems = []
    must = ["python/python.exe", "app/api.py", "app/frontend/index.html",
            "app/frontend/favicon/favicon.ico", "app/frontend/vendor/hls.min.js",
            "app/data/catalog/active/dramas.db", "启动.bat", "使用说明.txt",
            "app/data/inbox/放这里.txt", "LICENSE.txt"]
    for rel in must:
        if not (target / rel).exists():
            problems.append(f"缺少 {rel}")
    if (target / "app" / "data" / "config.toml").exists():
        problems.append("data/config.toml 混入包内（含密钥，必须移除）")
    if (target / "app" / "data" / "catalog" / "versions").exists():
        problems.append("data/catalog/versions 不该出现在示例版")
    if (target / "app" / ".venv").exists():
        problems.append(".venv 混入包内")
    for junk in target.rglob("__pycache__"):
        shutil.rmtree(junk)
    if problems:
        raise RuntimeError("自检失败：\n  " + "\n  ".join(problems))
    size = sum(p.stat().st_size for p in target.rglob("*") if p.is_file())
    log(f"自检通过，解压后 {size / 1048576:.1f} MB / "
        f"{sum(1 for _ in target.rglob('*') if _.is_file())} 个文件")


def make_zip(target: Path, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    log(f"打包 {out.name}")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(target.rglob("*")):
            if p.is_file():
                z.write(p, p.relative_to(target.parent))
    log(f"完成：{out}（{out.stat().st_size / 1048576:.1f} MB）")


def write_checksum(zip_path: Path) -> Path:
    """写 `<zip>.sha256`（sha256sum 格式），Release 里一并给出。"""
    h = hashlib.sha256()
    with zip_path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    out = zip_path.with_suffix(zip_path.suffix + ".sha256")
    out.write_text(f"{h.hexdigest()}  {zip_path.name}\n", encoding="utf-8", newline="\n")
    log(f"SHA256 {h.hexdigest()}")
    return out


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_http(url: str, timeout: float) -> tuple[int, bytes]:
    """轮询到服务能响应为止；超时抛错。"""
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:
                return resp.status, resp.read()
        except Exception as exc:      # 连不上是常态（服务还在启动）
            last = exc
            time.sleep(0.5)
    raise RuntimeError(f"等了 {timeout:.0f} 秒服务仍不可用：{url}（最后一次：{last}）")


def boot_check(zip_path: Path) -> None:
    """把刚打好的 zip 解到临时目录，真启动一次服务再打接口。

    verify() 只检查文件在不在。路径写错、`_pth` 少了 site-packages、依赖漏装
    这些，只有「解压 → 启动 → 打接口」才会暴露——而那正是用户第一次双击
    `启动.bat` 时会遇到的事。
    """
    if os.name != "nt":
        log("非 Windows，跳过启动验证（发布包只面向 win_amd64）")
        return

    tmp = Path(tempfile.mkdtemp(prefix="dramadb_boot_"))
    proc = None
    try:
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(tmp)
        tops = [p for p in tmp.iterdir() if p.is_dir()]
        if len(tops) != 1:
            raise RuntimeError(f"zip 顶层应该只有一个目录，实际 {len(tops)} 个")
        root = tops[0]
        app = root / "app"
        py = root / "python" / "python.exe"
        for need in (app / "api.py", py):
            if not need.exists():
                raise RuntimeError(f"解压后缺少 {need.relative_to(root)}")

        port = _free_port()
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
        log(f"启动验证：{root.name} 端口 {port}")
        proc = subprocess.Popen(
            [str(py), str(app / "api.py"), "--port", str(port)],
            cwd=str(app), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )

        base = f"http://127.0.0.1:{port}"
        status, body = _wait_http(f"{base}/api/stats", timeout=90)
        import json
        stats = json.loads(body)
        total = stats.get("dramas_total") or 0
        if status != 200 or total <= 0:
            raise RuntimeError(f"/api/stats 异常：HTTP {status}，剧数 {total}")

        status, body = _wait_http(f"{base}/", timeout=30)
        if status != 200 or "短剧库" not in body.decode("utf-8", "replace"):
            raise RuntimeError(f"首页异常：HTTP {status}")

        status, body = _wait_http(f"{base}/api/dramas?page_size=3", timeout=30)
        if status != 200 or not json.loads(body).get("items"):
            raise RuntimeError("列表接口没有返回数据")

        log(f"启动验证通过：{total} 部剧，首页与列表接口正常")
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="构建开箱即用示例版压缩包")
    ap.add_argument("--version", default=None,
                    help="版本号；默认取 pyproject.toml 的 version，指定时必须与之相同")
    ap.add_argument("--skip-zip", action="store_true", help="只组装目录，不打 zip")
    ap.add_argument("--no-boot-check", action="store_true",
                    help="跳过「解压 zip 后真启动一次」的验证")
    args = ap.parse_args()

    version = check_version(args.version or project_version())
    name = f"DramaDB-v{version}-win64"
    target = RELEASE / name
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)

    prepare_python(target / "python")
    copy_app(target / "app")
    build_data(target / "app")
    write_launcher(target)
    write_inbox(target)
    copy_license(target)
    verify(target)

    if args.skip_zip:
        log(f"目录已就绪：{target}")
        return 0

    zip_path = BUILD / f"{name}.zip"
    make_zip(target, zip_path)
    write_checksum(zip_path)
    if not args.no_boot_check:
        boot_check(zip_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
