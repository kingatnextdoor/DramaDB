# 参与开发

欢迎提 issue 和 PR。这个项目是**单进程的只读展示层**，边界很清楚：不含采集器、
不含真实数据、不碰任何第三方站点的鉴权。改动前先确认你要改的东西在这个边界内。

- 想先跑起来看效果：看 [README_AI.md](README_AI.md) 的「30 秒跑起来」
- 想知道数据从哪来、格式是什么：看 [DATA_CONTRACT.md](docs/developer/DATA_CONTRACT.md)
- 想改播放 / ED2K / 导入逻辑：先看 [DEVELOPER_GUIDE.md](docs/developer/DEVELOPER_GUIDE.md)
- 全部文档的分类索引：见 [docs/README.md](docs/README.md)

## 环境

需要 Python **3.13+**（3.13 是打包版运行时，CI 同时跑 3.13 和 3.14）。

```powershell
git clone https://github.com/kingatnextdoor/DramaDB.git DramaDB
cd DramaDB
python -m venv .venv
.venv\Scripts\python.exe -m pip install fastapi "uvicorn[standard]" pydantic pytest pytest-asyncio
```

macOS / Linux 把 `.venv\Scripts\python.exe` 换成 `.venv/bin/python`。

## 跑测试

```powershell
.venv\Scripts\python.exe -m pytest tests/ -q
```

**166 个用例，5 秒跑完，全部离线**：不联网、不读真实数据、不碰 `data/`。新增功能
请保持这个前提——要验证真实服务行为，用冒烟脚本，不要往 pytest 里塞子进程。

```powershell
# 导入 demo_package → 起真服务 → 打 HTTP 验数据面/静态面（约 5 秒）
.venv\Scripts\python.exe tools\smoke_site.py
```

## 提交前自检

- [ ] `python -m pytest tests/ -q` 全绿
- [ ] 改了接口/数据行为 → 同步改文档（README / DATA_CONTRACT / DEVELOPER_GUIDE）
- [ ] 没有新增第三方依赖（确实需要就在 PR 里说明理由，见下）
- [ ] 没有把 `data/`、`config.toml`、`wugua_key`、日志、`_build/` 加进暂存区
- [ ] 中文标点、注释、文档风格与现有代码一致

## 代码约定

| 约定 | 说明 |
|---|---|
| 数据只读 | 剧库以 `mode=ro` 打开；写操作只能进 `data/user/`。任何「顺手更新剧库」的改动都不接受 |
| 依赖克制 | 目前只允许 `fastapi` / `uvicorn` / `pydantic` 三个必需依赖；前端零构建、零 npm。加依赖前先在 issue 里讨论 |
| 测试离线 | 不联网、不依赖 Windows、不读真实库；用 `tests/conftest.py` 的临时库 |
| 模块边界 | 装配层（`api.py`）/ 数据层（`db.py`）/ 功能路由（`playback.py` 等）/ 人工数据层分开，别把 SQL 散到路由里 |
| 中文注释 | 注释解释「为什么」，不是「做了什么」；不写 changelog 式注释 |
| 路径 | 代码里不要出现任何本机绝对路径 |

## 提交信息

用 `type(scope): 中文摘要` 的形式，与现有历史保持一致：

```
feat(frontend): 站点图标与可点 logo
fix(db): 标签统计缓存按库 mtime 失效
refactor(config): giscus 配置外置到 config.toml，默认值仍指向项目讨论仓库
docs: README 第一屏重写，补界面截图
chore(deps): 依赖精简到 3 个必需 + dev extras
```

一个提交只做一件事；顺手改的格式问题单独一个 `chore` 提交。

## PR 流程

1. Fork → 开分支（`fix/xxx`、`feat/xxx`）
2. 改完在 PR 描述里写清：**改了什么、为什么、怎么验证的**（贴测试或截图）
3. CI 会跑 `pytest`（ubuntu/windows × 3.13/3.14）和示例数据冒烟，两个都绿才合
4. 涉及接口变更的，在 PR 里标出来，我会同步更新 `docs/developer/DATA_CONTRACT.md`

提 PR 前不需要额外开 issue，但**接口变更、新增依赖、改动导入/同步语义**这三类请
先开 issue 讨论，避免白写。
