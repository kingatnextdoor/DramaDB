# 更新日志

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

### 新增

- `/api/health`：存活探针，返回 `{"app":"dramadb","version":"…"}`。不读数据库，
  剧库缺失或正在被增量替换时也能答话

### 修复

- **绿色包的 `启动.bat` 认不出已在运行的实例**：原来探活是 curl 首页数据再找
  示例版独有的封面路径 `covers/sample/`，导入真实剧库后这个特征消失，重复双击
  会在 8099 再起一个实例。改问 `/api/health`

### 计划中

- Docker 镜像、ruff/black + pre-commit

## [0.2.0] — 2026-12-12

### 变更

- **关键词搜索改走 FTS5**：标题/简介切成重叠二字片段建索引，查询用短语还原
  「连续子串」语义（FTS5 内置的 unicode61 把连续汉字当一个词、trigram 又要求
  查询 ≥3 字，中文两个字的主流搜法全落空）。命中数与 `LIKE` 逐条一致
- **标签过滤不再扫大表**：`dramas` 平均 6 KB/行，任何 `tags LIKE` 都会强制全表
  扫描（实测 47 ms），连不带关键词、只叠屏蔽标签的列表请求都在付这个钱。索引里
  存一份 `tagtext(uid, tags)` 小表（0.7 MB），改在小表上扫（3 ms）
- 接口响应启用 gzip（`/api/tags` 约 250 KB → 35 KB）
- CORS 从 `*` 收紧到回环源（`127.0.0.1` / `localhost`）：任意网页不能再对本机
  的收藏 / 屏蔽 / ED2K 写接口发起带预检的请求
- **站点清单收敛到单一来源** `sites.py`：前端 `frontend/sites.js` 由它生成，
  `comments.py` 与 `app.js` 不再各抄一份顺序。加站点只改一处
- **依赖锁定**：新增 `requirements.txt` / `requirements-dev.txt`（由
  `pyproject.toml` 生成，含跨平台环境标记）。CI 与发布包都从锁文件取版本，
  `tools/build_demo_release.py` 不再手抄依赖版本
- **前端纯函数抽到 `frontend/pure.js`**：URL 状态解析/回写、标签墙挑选、格式化
  从 `app.js` 移出，可在 node 里直接测（19 个用例）
- 覆盖率基线：产品代码 66%，`fail_under = 60`
- 构建脚本 `--version` 默认取 `pyproject.toml` 的 `version`，显式指定时必须与之
  相同，否则直接失败——避免「包叫 0.2.0、代码说 0.1.0」

### 修复

- `sync.py` 重写 `manifest.json` 时保留 `applied_seq` / `adopted_at`，
  热同步与跨机增量可以混用（原来热同步一次就会让下一批增量被判“跳批”）
- 发布包构建的 wheel 缓存按依赖清单校验：锁文件升版后不再静默复用旧 wheel
- 裸跑 `pytest` 不再递归进 `_build/`（此前报 17 个 import file mismatch）

### 新增

- **`search_index.py`：全文检索的派生物**。`dramas.db` 是只读输入，索引只能另存：
  `data/cache/search/search-v2-<mtime>-<size>.db`，源库换了就是新文件名（天然
  失效），删掉整个 `data/cache/` 也不坏，启动时后台重建（39k 行约 3 秒）。索引
  没建好时接口回落 `LIKE`，结果完全一致，不会「搜不到」
- `tests/test_search_index.py`：切片、短语表达式、索引生命周期、`tagtext` 与原始
  列的命中一致性，以及「建索引前后接口答案必须一样」的对照（45 个用例）
- 启动时若 `dramas_db` 被配置覆盖，打印警告并说明“导入/增量不会影响页面数据”
- `tests/test_sites.py`：站点清单与生成物的一致性校验
- `tests/test_requirements.py`：锁文件是否跟得上 `pyproject.toml`
- `tests/test_frontend_js.py`：前端脚本语法检查 + 纯函数用例（调 `node`，缺失时跳过）
- `tools/gen_sites_js.py`、`tools/gen_requirements.py`：两个生成脚本
- `tests/test_legacy_columns.py`：历史列 `channels` 不再泄漏进接口的守卫
- **发布自动化**：打 tag（`v1.2.3`）即由 CI 构建并发布。`.github/workflows/release.yml`
  依次跑 pytest → 校验 tag / `pyproject` 版本 / CHANGELOG 段落三处一致 → 在
  windows-latest 构建 → **把 zip 解到临时目录真启动一次服务** → `gh release create`
  挂上 zip 与 `.sha256`
- `tools/release_notes.py`：Release 正文从 CHANGELOG 对应段落生成，末尾附下载说明
  与 SHA256（不从 git log 生成）
- 构建产物附带 `<zip>.sha256`；`--no-boot-check` 可跳过启动验证

### 移除

- **`channels` 字段与 `drama_channels` 表**：一条完整的死链路——真实库 38,957 行
  全是 `'[]'`、频道表 0 行、前端从来没读过。现在接口响应不再带这个键，
  跨机增量不再写它、也不再删频道表（不是所有输入包都建了这张表，跟着删会抛
  `no such table`），示例包与测试夹具同步去掉。**输入库里这两样还在，本站只是
  不读**，不影响老数据。评论归属不做迁移，`term` 保持原样。

## [0.1.0] — 2026-12-04

首个公开版本。只读展示层，跑得起来的最小形态。

### 新增

- **浏览**：多站合并的卡片墙，按播放量 / 发布时间 / 集数 / 标题 / 最近收藏排序
- **筛选**：站点、关键词搜索、多标签取交集、收藏 / ED2K / 新上架 / 有封面 / 有详情
- **详情**：简介、分集列表、猜你喜欢、ED2K 资源；同剧跨站副本共享一条评论讨论
- **人工数据**：收藏、屏蔽标签（列表与搜索都过滤）、标签人工校对，存在
  `data/user/`，重新导入不覆盖
- **播放**：本地视频直接播；在线点播依赖可选协议层包，缺包时只有点播端点返回 503
- **ED2K**：链接库导入、匹配、绑定，与剧库物理隔离
- **三种更新方式**：
  - `import_site_data.py` 版本化导入（停服、保留 `previous/` 可回退、SHA256 + schema 校验）
  - `sync.py` 热同步（不停服，只换剧库与 manifest）
  - `apply_delta.py` 跨机增量（不停服，只写变化的行，批次号幂等 + 逐文件校验）
- **示例数据** `demo_package/`：40 部虚构剧 / 1055 集 / 7 个虚构站，全部脱敏，
  克隆下来即可运行
- **开箱即用包**：`tools/build_demo_release.py` 打出 `DramaDB-v*-win64.zip`
  （官方 embeddable Python 3.13 + 依赖 + 示例数据，零安装）
- **界面**：深色单页，零构建、零 npm；站点图标、可点 logo、移动端适配
- **可选评论**：giscus，**默认打开**（内置指向本项目的讨论仓库）；配置在
  `data/config.toml` 的 `[giscus]` 段，`enabled = false` 可关闭

### 变更

- 依赖精简到三个必需项（`fastapi` / `uvicorn` / `pydantic`），测试依赖移入 `dev` extras
- giscus 配置从代码常量改为配置文件 / 环境变量（`XDJ_GISCUS_*`），缺省值指向
  项目自带讨论仓库，可用 `enabled = false` 关闭
- 发布包产物名去掉 `-demo`

### 文档

- README 第一屏重写：是什么、能干什么、30 秒跑起来（含截图）
- `docs/user/user-guide.zh-CN.md` 面向非技术使用者；`docs/developer/DEVELOPER_GUIDE.md` 面向开发者
- `docs/developer/DATA_CONTRACT.md` 数据契约、`docs/user/DATA_IMPORT_UPGRADE.md` 导入与回退、
  `docs/decisions/DELTA_SYNC_PLAN.md` 跨公网增量、`docs/decisions/PACKAGING_PLAN.md` 打包方案
- 新增 `CONTRIBUTING.md` / `SECURITY.md` / `CODE_OF_CONDUCT.md` / issue 与 PR 模板

### 工程

- 171 个 pytest 用例，全部离线，5 秒跑完
- `tools/smoke_site.py`：导入示例数据 → 起真服务 → 打 HTTP 验数据面与静态面
- CI：ubuntu/windows × Python 3.13/3.14 跑测试，另跑示例数据冒烟
- Linux 兼容：`os.path.isjunction` 只有 Windows 有，POSIX 上取不到时按「非联接」处理
- `.gitattributes`：仓库统一 LF，`*.bat` 强制 CRLF（否则 cmd 解析会出错）

### 已知限制

- **Windows 优先**：一键脚本、目录联接、打包版都是 Windows 实现；其他平台手动起
  `api.py` 可用
- 没有鉴权、默认只监听 `127.0.0.1`；暴露到局域网需自行加反向代理与认证
- 在线点播依赖未分发的协议层包，开源版开箱只有本地播放
- 回退只能退一步（`previous/` 只存一份）

[Unreleased]: https://github.com/kingatnextdoor/DramaDB/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/kingatnextdoor/DramaDB/releases/tag/v0.2.0
[0.1.0]: https://github.com/kingatnextdoor/DramaDB/releases/tag/v0.1.0

