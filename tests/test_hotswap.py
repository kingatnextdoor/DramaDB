# -*- coding: utf-8 -*-
"""换库闸门（hotswap）的回归测试。

背景：Windows 上 SQLite 打开库文件不带 `FILE_SHARE_DELETE`，只要有读句柄在，
`os.replace` 就报 `WinError 5 拒绝访问`。150 并发持续读时几乎不存在"零句柄"的
瞬间，重试 20 次 × 0.25 秒全部落空——所以必须靠闸门排空，不能靠等。

这里测闸门本身，以及 `db()` 确实会登记。
"""
from __future__ import annotations

import threading
import time

import pytest

import app_config
import db as dbmod
import hotswap


@pytest.fixture(autouse=True)
def _no_leak():
    """任何一个用例把读计数弄脏了，后面的用例会莫名其妙超时。"""
    yield
    assert hotswap.readers() == 0, "读计数没归零，说明有用例漏了 finally"


def test_swap_waits_for_reader():
    """读着的时候换库必须等，不能硬来。"""
    order: list[str] = []
    gate = threading.Event()

    def reader():
        with hotswap.reading():
            gate.set()
            time.sleep(0.3)
            order.append("reader")

    def swapper():
        gate.wait(2)
        with hotswap.swapping():
            order.append("swap")

    t1 = threading.Thread(target=reader)
    t2 = threading.Thread(target=swapper)
    t1.start()
    t2.start()
    t1.join(5)
    t2.join(5)

    assert order == ["reader", "swap"], "换库抢在读前面了"


def test_new_reader_waits_during_swap():
    """换库期间新读方要在门外等，否则计数永远排不空。"""
    inside = threading.Event()
    done = threading.Event()

    def swapper():
        with hotswap.swapping():
            inside.set()
            time.sleep(0.3)
        done.set()

    t = threading.Thread(target=swapper)
    t.start()
    assert inside.wait(2)

    t0 = time.monotonic()
    with hotswap.reading():
        waited = time.monotonic() - t0
    assert done.is_set(), "读方不该在换库结束前进来"
    assert waited > 0.1, f"读方没等，只用了 {waited:.3f}s"
    t.join(5)


def test_swap_times_out_when_reader_stuck():
    """排不空就报超时，而不是无限等——包会留在 inbox 下一轮重试。"""
    with hotswap.reading():
        with pytest.raises(TimeoutError) as exc:
            with hotswap.swapping(timeout=0.2):
                pass
    assert "读连接" in str(exc.value)
    # 超时后闸门必须复位，否则整个站点读不了库
    with hotswap.swapping(timeout=0.5):
        pass


def test_swapping_is_reentrant_safe_after_exception():
    """换库体里抛异常也要开门。"""
    with pytest.raises(ValueError):
        with hotswap.swapping():
            raise ValueError("模拟换库失败")
    with hotswap.reading():
        pass


def test_db_registers_reader(tmp_path, monkeypatch):
    """`db()` 期间读计数是 1，退出后归零。"""
    import sqlite3

    path = tmp_path / "dramas.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE t (x)")
    con.commit()
    con.close()
    monkeypatch.setattr(app_config, "DB_PATH", path)

    assert hotswap.readers() == 0
    with dbmod.db() as con:
        assert hotswap.readers() == 1
        assert con.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 0
    assert hotswap.readers() == 0


def test_db_reader_blocks_swap(tmp_path, monkeypatch):
    """有人正在读库时，换库拿不到独占。"""
    import sqlite3

    path = tmp_path / "dramas.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE t (x)")
    con.commit()
    con.close()
    monkeypatch.setattr(app_config, "DB_PATH", path)

    with dbmod.db():
        with pytest.raises(TimeoutError):
            with hotswap.swapping(timeout=0.2):
                pass
