# -*- coding: utf-8 -*-
"""锁文件守卫：requirements*.txt 是否还跟得上 pyproject.toml。

不做「重新解析一遍」那种校验 —— 那需要联网和 uv，CI 里又慢又容易假红。
这里只查三件离线就能发现的事：

1. pyproject 里声明的直接依赖，锁文件里都有对应 pin；
2. 锁文件里全是 `==`，没有漏网的 `>=`（有的话锁了等于没锁）；
3. dev 锁是运行时锁的超集。

漏改的典型场景：给 pyproject 加了个依赖，忘了跑 gen_requirements.py。
"""
from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REQ = ROOT / "requirements.txt"
REQ_DEV = ROOT / "requirements-dev.txt"

_NAME = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)")


def _norm(name: str) -> str:
    """PEP 503 归一化：大小写、`.`/`_`/`-` 视为同一个字符。"""
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_lock(path: Path) -> dict[str, str]:
    """锁文件 → {归一化包名: 版本}。带环境标记的行也算（标记不影响「有没有」）。"""
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        line = line.split(";", 1)[0].strip()
        name, sep, version = line.partition("==")
        assert sep, f"{path.name} 里有非 == 的依赖行：{line}"
        out[_norm(name.strip())] = version.strip()
    return out


def _declared(extra: str | None) -> set[str]:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = data["project"]
    specs = list(project["dependencies"])
    if extra:
        specs += project["optional-dependencies"][extra]
    names = set()
    for spec in specs:
        m = _NAME.match(spec)
        assert m, f"看不懂的依赖声明：{spec}"
        names.add(_norm(m.group(1)))
    return names


LOCK = parse_lock(REQ)
LOCK_DEV = parse_lock(REQ_DEV)


def test_lock_files_are_all_pinned():
    """`>=` 混进锁文件是最隐蔽的失效方式：看着有锁，其实每次装的不一样。"""
    for path in (REQ, REQ_DEV):
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            assert "==" in line, f"{path.name} 有未锁定的行：{line}"
            assert ">=" not in line and "~=" not in line, f"{path.name} 有范围约束：{line}"


def test_runtime_deps_are_locked():
    missing = _declared(None) - set(LOCK)
    assert not missing, f"requirements.txt 缺少 {sorted(missing)}，请运行 tools/gen_requirements.py"


def test_dev_deps_are_locked():
    missing = _declared("dev") - set(LOCK_DEV)
    assert not missing, (f"requirements-dev.txt 缺少 {sorted(missing)}，"
                         f"请运行 tools/gen_requirements.py")


def test_dev_lock_is_superset_of_runtime():
    missing = set(LOCK) - set(LOCK_DEV)
    assert not missing, f"requirements-dev.txt 应包含运行时依赖，缺少 {sorted(missing)}"


def test_dev_lock_agrees_with_runtime_versions():
    """两个文件里同一个包的版本必须一致，否则测试环境和线上环境不是一套。"""
    for name, version in LOCK.items():
        assert LOCK_DEV[name] == version, f"{name} 版本不一致：{version} vs {LOCK_DEV[name]}"


def test_release_deps_come_from_the_lock():
    """发布包不手抄版本，必须能全部从 requirements.txt 取到。"""
    from tools.build_demo_release import RELEASE_DEPS, release_deps

    pins = release_deps()
    assert len(pins) == len(RELEASE_DEPS)
    for pin in pins:
        name, _, version = pin.partition("==")
        assert LOCK[_norm(name)] == version, f"{pin} 与 requirements.txt 不一致"


@pytest.mark.parametrize("name", ["fastapi", "uvicorn", "pydantic", "starlette"])
def test_release_critical_packages_are_pinned(name: str):
    """这几个是发布包实际跑起来的全部依赖，任何一个漂移都会让示例版行为变。"""
    assert name in LOCK, f"{name} 不在 requirements.txt 里"
