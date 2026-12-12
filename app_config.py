"""站点运行时配置：路径与外部服务参数。

`DB_PATH` / `ED2K_DB` 是可变全局，`main()` 解析完命令行参数后用 `set_paths()`
覆盖。其他模块**必须** `import app_config` 再访问 `app_config.DB_PATH`，
不要 `from app_config import DB_PATH` —— 后者拿到的是导入时的快照值，参数覆盖
后不会更新。
"""
from __future__ import annotations

from pathlib import Path

import xdj_config

ROOT = Path(__file__).resolve().parent

# 数据目录只从本站数据根解析（见 docs/developer/DATA_CONTRACT.md）；--db / --ed2k-db 在 main() 覆盖
DB_PATH: Path = xdj_config.db_path()
# ED2K 链接库独立于 dramas.db（本站人工数据，导入永不触碰）；--ed2k-db 覆盖
ED2K_DB: Path = xdj_config.ed2k_db()

# 评论区（giscus）配置不在这里：读 data/config.toml 的 [giscus] 段或环境变量
# XDJ_GISCUS_*（见 xdj_config.giscus_config() 与 config.example.toml）。
# 默认全空 = 评论区关闭，克隆下来不会往别人的 GitHub Discussions 写评论。


def set_paths(db: str | Path, ed2k_db: str | Path) -> None:
    """命令行覆盖剧库与链接库路径（只在 uvicorn.run 之前调用）。"""
    global DB_PATH, ED2K_DB
    DB_PATH = Path(db)
    ED2K_DB = Path(ed2k_db)
