# -*- coding: utf-8 -*-
"""`/api/health`：给启动脚本判断「这个端口上跑的是不是本站」。

这条接口是**运维接口**，不是给前端用的。它的两个约束都来自实际踩过的坑：

1. 不能靠数据内容（早期用示例版独有的封面路径，导入真实剧库后特征消失，
   启动脚本认不出已在跑的实例，重复双击会在 8099 再起一个）；
2. 不能碰数据库（`apply_delta.py` 正在原子替换剧库时、或者库还没导入时，
   探针仍要能答话——否则启动脚本会误判"没在跑"再起一个）。
"""
from __future__ import annotations

import api
import app_config


def test_health_identifies_this_app():
    body = api.health()
    assert body["app"] == "dramadb"
    assert body["version"] == api.app.version


def test_health_version_is_not_empty():
    assert api.health()["version"].strip()


def test_health_does_not_touch_database(tmp_path, monkeypatch):
    """把库指到一个不存在的路径，探针照样要能答话。"""
    monkeypatch.setattr(app_config, "DB_PATH", tmp_path / "not-imported-yet.db")
    body = api.health()
    assert body["app"] == "dramadb"


def test_health_payload_is_ascii():
    """启动脚本用 cmd 的 findstr 匹配，GBK 代码页里比中文会失配。"""
    body = api.health()
    for value in body.values():
        assert str(value).isascii(), f"探针返回值含非 ASCII：{value!r}"
