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
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

macOS / Linux 把 `.venv\Scripts\python.exe` 换成 `.venv/bin/python`。

**依赖是锁死的**。`requirements.txt` / `requirements-dev.txt` 由
`pyproject.toml` 生成，不要手改；要加依赖就改 `pyproject.toml`，然后

```powershell
.venv\Scripts\python.exe -m pip install uv
.venv\Scripts\python.exe tools\gen_requirements.py
```

`tests/test_requirements.py` 会在「pyproject 加了依赖但忘了重新生成」时变红。

## 跑测试

```powershell
.venv\Scripts\python.exe -m pytest tests/ -q --cov
```

**220 个用例，7 秒跑完，全部离线**：不联网、不读真实数据、不碰 `data/`。新增功能
请保持这个前提——要验证真实服务行为，用冒烟脚本，不要往 pytest 里塞子进程。

覆盖率基线 66%，门槛 60%（`pyproject.toml` 的 `fail_under`）。它防的是「整体
塌掉」，不是要求每个函数都配用例；想找该补的地方看 `--cov-report=term-missing`
里 `playback.py`、`ed2k_routes.py`、`sync.py` 这几个短板。

前端的纯函数用例也挂在 pytest 下（`tests/test_frontend_js.py` 调 `node`），本机
没装 node 会自动跳过。想单独跑：

```powershell
node --test "tests/js/*.test.js"
```

```powershell
# 导入 demo_package → 起真服务 → 打 HTTP 验数据面/静态面（约 5 秒）
.venv\Scripts\python.exe tools\smoke_site.py
```

## 提交前自检

- [ ] `python -m pytest tests/ -q --cov` 全绿（覆盖率不低于 60%）
- [ ] 改了接口/数据行为 → 同步改文档（README / DATA_CONTRACT / DEVELOPER_GUIDE）
- [ ] 没有新增第三方依赖（确实需要就在 PR 里说明理由，见下）
- [ ] 没有把 `data/`、`config.toml`、`wugua_key`、日志、`_build/` 加进暂存区
- [ ] 中文标点、注释、文档风格与现有代码一致

## 代码约定

| 约定 | 说明 |
|---|---|
| 数据只读 | 剧库以 `mode=ro` 打开；写操作只能进 `data/user/`。任何「顺手更新剧库」的改动都不接受 |
| 依赖克制 | 运行时只允许 `fastapi` / `uvicorn` / `pydantic` 三个必需依赖；前端零构建、零 npm（`frontend/*.js` 是手写静态文件，不引入打包器）。加依赖前先在 issue 里讨论 |
| 单一来源 | 站点清单只在 `sites.py`，前端 `sites.js` 是它的生成物；前端纯逻辑只在 `pure.js`。改完跑生成脚本，别手抄第二份 |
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
3. CI 会跑 `pytest`（ubuntu/windows × 3.13 + ubuntu × 3.14 跟上游最新）、锁文件
   一致性校验、示例数据冒烟，全绿才合
4. 涉及接口变更的，在 PR 里标出来，我会同步更新 `docs/developer/DATA_CONTRACT.md`

提 PR 前不需要额外开 issue，但**接口变更、新增依赖、改动导入/同步语义**这三类请
先开 issue 讨论，避免白写。

## 发布（维护者）

发布包是「Windows 解压即用」版，打 tag 由 CI 自动构建并挂到 Release。

发布前必须做完两件事，做漏了工作流会直接失败（不会发出空 Release）：

1. `pyproject.toml` 的 `version` 改成目标版本
2. `CHANGELOG.md` 把 `[Unreleased]` 整理成 `## [x.y.z] — YYYY-MM-DD`

```bash
git tag v0.2.0
git push origin v0.2.0
```

`.github/workflows/release.yml` 会依次跑：pytest → 校验 tag / version / CHANGELOG
三处一致 → 在 windows-latest 上构建 → **把 zip 解到临时目录真启动一次服务** →
`gh release create` 挂上 zip 与 `.sha256`。

Release 正文由 `tools/release_notes.py` 从 CHANGELOG 对应段落生成，末尾附下载说明
与 SHA256。不从 git log 生成——提交信息是给维护者看的，使用者看的是 CHANGELOG。

同一个 tag 要重发（比如构建脚本修了），用 Actions 里的 workflow_dispatch 填上 tag：
已存在的 Release 会被覆盖资产与正文，不新建。

本地想先看一眼包长什么样：

```powershell
.venv\Scripts\python.exe tools\build_demo_release.py   # 会做同样的启动验证
```

脚本会先删 `_build/release/<名字>/` 再重建，别把要留的东西放在那儿。
