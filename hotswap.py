#!/usr/bin/env python3
"""换库时跟读方握个手：别在有人读的时候换。

为什么需要这一层
----------------
Windows 上 SQLite 打开库文件用 `FILE_SHARE_READ | FILE_SHARE_WRITE`，
**不带 `FILE_SHARE_DELETE`**。只要还有一个读句柄在，`os.replace` 就报
`WinError 5 拒绝访问`（不是 32 共享冲突，重试循环很容易误判成"偶发占用"）。

实测：150 并发持续读，`os.replace` 重试 20 次 × 0.25 秒全部落空——150 个线程
轮流开连接，几乎不存在"零句柄"的瞬间。所以"不停站换库"靠重试是等不到窗口的。

做法
----
读多写少的一把闸：

- 读方（`db()`）进门前登记一下，只加一个计数，开销可以忽略
- 换库方先把闸关上（新读方在门外等），再等登记数归零，然后 `os.replace`，
  最后开门。独占时间就是一次 `os.replace`，毫秒级
- 先关闸再等，是关键：新请求不会源源不断进来把计数撑住，排空时间约等于
  一次查询的时长

跨进程不管（另一个进程跑 `import_site_data.py` 时仍要停站），那种场景保留
调用方的重试循环兜底。
"""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager

_cond = threading.Condition()
_readers = 0
_swapping = False

# 排空等待上限。读方最长的一次查询是全文检索/标签统计，量级是秒，60 秒足够；
# 超时说明有连接泄漏，这时宁可让换库失败（包进 failed/）也不要无限等下去。
DRAIN_TIMEOUT = 60.0


def readers() -> int:
    """当前登记的读连接数（排错用）。"""
    with _cond:
        return _readers


@contextmanager
def reading():
    """读方：持有期间不许换库。"""
    global _readers
    with _cond:
        while _swapping:
            _cond.wait(0.05)
        _readers += 1
    try:
        yield
    finally:
        with _cond:
            _readers -= 1
            if _readers == 0:
                _cond.notify_all()


@contextmanager
def swapping(timeout: float = DRAIN_TIMEOUT):
    """换库方：独占期间没有读连接。

    拿不到就抛 `TimeoutError`——调用方据此把包留在 inbox 里重试，
    而不是当成数据错误归档掉。
    """
    global _swapping
    with _cond:
        _swapping = True
        deadline = time.monotonic() + timeout
        while _readers:
            left = deadline - time.monotonic()
            if left <= 0:
                n = _readers
                _swapping = False
                _cond.notify_all()
                raise TimeoutError(
                    f"等了 {timeout:.0f} 秒仍有 {n} 个读连接没释放，本轮不换库")
            _cond.wait(min(left, 0.05))
    try:
        yield
    finally:
        with _cond:
            _swapping = False
            _cond.notify_all()
