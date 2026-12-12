#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""冒烟测试：把 demo_package 导入临时目录、起一个真服务、用 HTTP 验几个关键面。

为什么单独一个脚本而不是 pytest 用例：它要起子进程、占端口、跑几秒，放进
pytest 会让「5 秒离线跑完」这个前提失效。CI 里当独立一步跑，本地想验证
"打包/示例数据有没有坏"时也可以直接跑：

    .venv\\Scripts\\python.exe tools\\smoke_site.py
    .venv\\Scripts\\python.exe tools\\smoke_site.py --keep   # 保留临时数据目录

只依赖标准库 + 项目自身依赖（fastapi / uvicorn / pydantic），不联网。
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
READY_TIMEOUT = 90          # 冷启动含导入，给足时间；CI 上第一次跑会慢
EXPECT_DRAMAS = 40          # demo_package 的剧数（见 demo_package/README.md）
EXPECT_EPISODES = 1055

# Windows 上 stdout 走本地代码页（cp936 / cp1252），管道里一 print 中文就
# UnicodeEncodeError —— CI 的 windows 冒烟就是这么挂的。统一按 UTF-8 输出。
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get(url: str, timeout: float = 10.0) -> tuple[int, bytes, str]:
    """返回 (status, body, content-type)；HTTP 错误也当正常结果返回。"""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status, resp.read(), resp.headers.get("content-type", "")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), exc.headers.get("content-type", "")


def wait_ready(base: str, proc: subprocess.Popen) -> None:
    deadline = time.time() + READY_TIMEOUT
    while time.time() < deadline:
        if proc.poll() is not None:
            raise SystemExit(f"服务进程提前退出（code={proc.returncode}），见上面的日志")
        try:
            status, _body, _ctype = get(f"{base}/api/stats", timeout=2)
            if status == 200:
                return
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(0.4)
    raise SystemExit(f"{READY_TIMEOUT}s 内没起来：{base}")


def check(ok: bool, label: str, detail: str = "") -> None:
    mark = "OK  " if ok else "FAIL"
    print(f"[{mark}] {label}{(' — ' + detail) if detail else ''}")
    if not ok:
        raise SystemExit(1)


def main() -> int:
    ap = argparse.ArgumentParser(description="示例数据冒烟测试")
    ap.add_argument("--keep", action="store_true", help="保留临时数据目录，便于排查")
    ap.add_argument("--source", default="demo_package", help="输入包目录（默认 demo_package）")
    args = ap.parse_args()

    data_dir = Path(tempfile.mkdtemp(prefix="dramadb_smoke_"))
    # 子进程的输出统一按 UTF-8 写：Windows 上默认走本地代码页（cp936/cp1252），
    # 中文日志在 CI 里会变成乱码，出错时看不出原因。
    env = dict(os.environ, XDJ_SITE_DATA_DIR=str(data_dir),
               PYTHONIOENCODING="utf-8")
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    print(f"临时数据根: {data_dir}")
    print(f"服务地址:   {base}")

    server: subprocess.Popen | None = None
    try:
        print("\n== 1/4 导入示例数据 ==")
        import_run = subprocess.run(
            [sys.executable, "import_site_data.py", "--source", args.source,
             "--media-mode", "copy"],
            cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8",
            errors="replace",
        )
        if import_run.returncode != 0:
            print(import_run.stdout)
            print(import_run.stderr, file=sys.stderr)
            raise SystemExit(f"导入失败（code={import_run.returncode}）")
        check((data_dir / "catalog" / "active" / "dramas.db").is_file(),
              "快照已生效", str(data_dir / "catalog" / "active"))

        print("\n== 2/4 起服务 ==")
        server = subprocess.Popen(
            [sys.executable, "api.py", "--port", str(port)],
            cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
        )
        wait_ready(base, server)
        check(True, "服务就绪", f"{port} 端口")

        print("\n== 3/4 数据面 ==")
        status, body, _ = get(f"{base}/api/stats")
        stats = json.loads(body)
        check(status == 200, "GET /api/stats", f"HTTP {status}")
        check(stats.get("dramas_total") == EXPECT_DRAMAS,
              "剧数", f"{stats.get('dramas_total')}（期望 {EXPECT_DRAMAS}）")
        check(stats.get("episodes_total") == EXPECT_EPISODES,
              "集数", f"{stats.get('episodes_total')}（期望 {EXPECT_EPISODES}）")

        status, body, _ = get(f"{base}/api/dramas?page=1&page_size=3")
        page = json.loads(body)
        check(status == 200 and page["items"], "GET /api/dramas", f"共 {page.get('total')} 部")
        # 示例数据预置了屏蔽标签，列表应少于 stats 的总数
        check(page["total"] < stats["dramas_total"], "屏蔽标签生效",
              f"列表 {page['total']} < 总数 {stats['dramas_total']}")

        uid = page["items"][0]["uid"]
        status, body, _ = get(f"{base}/api/dramas/{urllib.parse.quote(uid)}")
        detail = json.loads(body)
        check(status == 200 and detail.get("episodes"), "GET /api/dramas/{uid}",
              f"{uid} 有 {len(detail.get('episodes') or [])} 集")

        cover = page["items"][0].get("cover_local") or ""
        if cover:
            status, body, ctype = get(f"{base}/{cover.lstrip('/')}")
            check(status == 200 and body, "封面可访问", f"/{cover} {ctype}")

        print("\n== 4/4 静态面 ==")
        status, body, ctype = get(f"{base}/")
        check(status == 200 and "短剧库" in body.decode("utf-8", "replace"),
              "GET / 首页", f"HTTP {status}")
        status, body, ctype = get(f"{base}/favicon.ico")
        check(status == 200 and body and "icon" in ctype, "GET /favicon.ico", ctype)

        # 这两个是 app.js 的硬依赖：404 的话页面能打开但列表永远空着，
        # 而且不报错 —— 只看首页 HTML 是查不出来的
        for asset in ("sites.js", "pure.js"):
            status, body, ctype = get(f"{base}/{asset}")
            check(status == 200 and body, f"GET /{asset}", ctype)

        status, body, _ = get(f"{base}/api/config")
        conf = json.loads(body)
        # 示例数据根下没有 config.toml：评论区走内置默认值，必须是打开状态
        g = conf.get("giscus") or {}
        check(bool(g.get("repo")) and bool(g.get("repo_id")),
              "无配置时评论区默认打开", g.get("repo"))

        print("\n全部通过。")
        return 0
    finally:
        if server is not None:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
            if server.stdout is not None:
                tail = server.stdout.read()
                if tail.strip():
                    print("\n--- 服务日志 ---")
                    print(tail.strip()[-2000:])
        if not args.keep:
            import shutil
            shutil.rmtree(data_dir, ignore_errors=True)
        else:
            print(f"保留数据目录: {data_dir}")


if __name__ == "__main__":
    raise SystemExit(main())
