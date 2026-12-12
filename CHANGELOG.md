# 更新日志

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

### 变更

- 接口响应启用 gzip（`/api/tags` 约 250 KB → 35 KB）
- CORS 从 `*` 收紧到回环源（`127.0.0.1` / `localhost`）：任意网页不能再对本机
  的收藏 / 屏蔽 / ED2K 写接口发起带预检的请求

### 修复

- `sync.py` 重写 `manifest.json` 时保留 `applied_seq` / `adopted_at`，
  热同步与跨机增量可以混用（原来热同步一次就会让下一批增量被判“跳批”）

### 新增

- 启动时若 `dramas_db` 被配置覆盖，打印警告并说明“导入/增量不会影响页面数据”

### 计划中

- Docker 镜像、ruff/black + pre-commit、覆盖率报告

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

[Unreleased]: https://github.com/kingatnextdoor/DramaDB/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/kingatnextdoor/DramaDB/releases/tag/v0.1.0

