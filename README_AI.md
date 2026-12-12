# DramaDB · 短剧库展示站

[![CI](https://github.com/kingatnextdoor/DramaDB/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/kingatnextdoor/DramaDB/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.13+](https://img.shields.io/badge/python-3.13%2B-3776ab.svg)](pyproject.toml)

把一份 SQLite 剧库（`dramas.db`）变成**能浏览、能筛选、能收藏的本地网站**。
FastAPI 只读 API + 原生单页前端，零构建、零前端依赖、单进程，双击
`start_site.bat` 就能用。

![界面截图](docs/screenshot.png)

> 截图用的是仓库自带的脱敏示例数据（`demo_package/`），不含任何真实站点内容。

## 它是什么

一个**只读的展示层**。数据由外部采集流程产出，本站只负责读、不负责写：

- **只读**：剧库以 `mode=ro` 打开，站点从不回写；收藏、屏蔽标签、人工校对存在
  独立的 `data/user/`，重新导入数据不会丢。
- **自带数据**：`demo_package/` 有 40 部虚构剧 / 1055 集 / 7 个虚构站，克隆下来
  立刻能跑，不需要先有爬虫。
- **不需要爬虫也能用**：只要你有符合 [DATA_CONTRACT.md](docs/developer/DATA_CONTRACT.md) 的
  `dramas.db`，就能导入展示。

能做什么：

| | |
|---|---|
| 浏览 | 多站合并、卡片墙、按播放量/发布时间/集数/标题排序 |
| 筛选 | 站点、关键词搜索、多标签**取交集**、收藏 / ED2K / 新上架 / 有封面 / 有详情 |
| 详情 | 简介、分集列表、猜你喜欢、ED2K 资源、评论（可选） |
| 人工数据 | 收藏、屏蔽标签（列表与搜索都过滤）、标签人工校对 |
| 播放 | 本地视频直接播；在线点播依赖可选协议层包，缺了只影响点播 |
| 更新 | 停站导入（可回退）／热同步（不停服）／跨机增量（只传变化的行） |

## 30 秒跑起来（用自带示例数据）

需要 Windows + Python 3.13（其他系统也能跑，见下方说明）。

```powershell
git clone https://github.com/kingatnextdoor/DramaDB.git DramaDB
cd DramaDB

python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

# 导入示例数据（建快照，不碰任何现有数据）
.venv\Scripts\python.exe import_site_data.py --source demo_package --media-mode copy

# 起站并自动打开 http://127.0.0.1:8098/
start_site.bat
```

**不想装 Python？** 下载 [Release](https://github.com/kingatnextdoor/DramaDB/releases/latest)
里的 `DramaDB-v0.1.0-win64.zip`，解压后双击 `启动.bat`（不是仓库里那个
`start_site.bat`），里面自带 Python 运行时和示例数据。

**不想用命令行？** 打包版使用者看 [使用指南](docs/user/user-guide.zh-CN.md)——面向非技术使用者的
功能说明与操作步骤。

**macOS / Linux**：没有 `start_site.bat`，手动起：

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python import_site_data.py --source demo_package --media-mode copy
.venv/bin/python api.py --port 8098
```

## 换成自己的数据

```powershell
# 首次部署：从输入包导入（建快照、可回退；需停服务）
.venv\Scripts\python.exe import_site_data.py --source <输入包目录> --media-mode link

# 日常同步：上游刚产出新数据，想立刻看到（不停服务，只换剧库）
.venv\Scripts\python.exe sync.py --source <输入包目录>

# 跨机增量：把另一台机器传来的 delta-* 批次合并进现有库（不停服务）
.venv\Scripts\python.exe apply_delta.py --source <delta-xxx 目录>
```

`link` 模式用目录联接（Windows junction）零复制挂载封面与视频；需要完全物理
独立时用 `copy`。媒体 404 用 `import_site_data.py --relink` 修复。

## 数据流转

```
输入包（只读，上游产出）
      │
      ├── import_site_data.py ──▶ 版本化导入：建 versions/<ts>、原子切换 active/、
      │                            保留 previous/ 可回退。需停服务。
      │
      ├── sync.py ─────────────▶ 热同步：只替换 dramas.db + manifest.json，
      │                            不建版本、不回退。**不停服务**，下一次请求生效。
      │
      └── apply_delta.py ──────▶ 跨机增量：合并 delta-* 批次，不建版本。
                                   **不停服务**，只写变化的行。
                                   │
                                   ▼
                           data/catalog/active/  ◀── 站点只读
                             ├─ dramas.db        剧库副本（本站独占）
                             ├─ manifest.json    校验信息（含 synced_from / applied_seq）
                             ├─ media_links.json link 模式的联接目标
                             └─ covers/ videos/  copy=实体 / link=联接
data/user/         本站人工数据（收藏 / 屏蔽 / 标签 / ED2K），导入永不覆盖
data/config.toml   本站配置（wugua_key / giscus），不入库
```

**三种更新方式怎么选**

| | `import_site_data.py` | `sync.py` | `apply_delta.py` |
|---|---|---|---|
| 停机 | 需要 | **不需要** | **不需要** |
| 传输量 | 整包（200 MB+） | 整库（200 MB） | **只传变化的行**（几十 KB~几 MB） |
| 版本历史 | 保留 `previous/` 可回退 | 无（直接覆盖） | 无（覆盖，manifest 记 `applied_seq`） |
| 校验 | 版本 + SHA256 + 表结构 | 同样校验 | 逐文件 SHA256 + 批次连续性 |
| 适用 | 首次部署、大版本升级 | 同机、上游刚产出 | **跨机、每天增量** |
| 媒体 | 可 copy / link / none | 不动（link 联接天然跟随） | 包内封面覆盖到 `covers/` |

为什么后两个可以不停服务：站点每请求新建 SQLite 连接、用完即关，空闲时不占用
文件；复制到 `.tmp` 后 `os.replace` 原子替换，读方要么看到完整旧库、要么看到
完整新库。`apply_delta.py` 在这个基础上只合并变化的行，所以跨公网也不用手搬
整库。详见 [DELTA_SYNC_PLAN.md](docs/decisions/DELTA_SYNC_PLAN.md)。

**具体怎么操作**（停站导入、媒体模式选择、schema 升级顺序、回退步骤、故障处理）
见 [DATA_IMPORT_UPGRADE.md](docs/user/DATA_IMPORT_UPGRADE.md)。

缓存会自动失效：标签统计、评论归属按库文件 mtime 失效。「有 ED2K」筛选缓存的
失效条件是 ed2k 库的 mtime，剧库更新后不会重建——只影响筛选结果可能多出几部
已删除的剧，要彻底刷新重启一次即可。

## 配置

| 项 | 位置 | 说明 |
|---|---|---|
| 数据根 | `XDJ_SITE_DATA_DIR` 或默认 `data/` | 本站全部数据的唯一根 |
| 本站配置 | `data/config.toml` | `wugua_key` / `wugua_clash` / `[giscus]`，不入库 |
| 人工数据 | `data/user/` | 收藏 / 屏蔽标签 / 标签编辑 / ED2K 库 / `ss.txt` |
| 剧库与媒体 | `data/catalog/active/` | 由导入器 / `sync.py` 维护，正常不要手工改 |

模板见 [config.example.toml](config.example.toml)；环境变量（优先级更高）：
`XDJ_SITE_DATA_DIR`、`XDJ_WUGUA_KEY`、`XDJ_WUGUA_CLASH`、`XDJ_GISCUS_*`。

### 评论区（giscus，默认打开）

评论存在 GitHub Discussions 里。内置默认值指向本项目的讨论仓库，所以克隆下来
详情页就有评论区，不用配置。

换成自己的仓库，在 `data/config.toml` 里写（写了哪几项就覆盖哪几项，取值方法见
[config.example.toml](config.example.toml)）：

```toml
[giscus]
repo = "your-name/your-comments-repo"
repo_id = "R_kgDOxxxxxxx"
category_id = "DIC_kwDOxxxxxxx"
```

彻底关掉：`enabled = false`（或环境变量 `XDJ_GISCUS_ENABLED=0`）。关闭后前端不
加载任何外部脚本，详情页只显示一行提示。

### 能不能直接指向上游的剧库？

能，改 `data/config.toml`：

```toml
dramas_db = "*/output/package/dramas.db"
```

或者设 `XDJ_DRAMAS_DB`。效果是上游一产出，站点**下一次请求**就读到新数据，
零延迟、零操作。

技术上安全：上游用 `.tmp` + `os.replace` 原子替换，读方永远看到完整的旧库或
新库，不会读到写了一半的文件。

**代价**是放弃快照隔离：

| 失去的 | 说明 |
|---|---|
| 版本回退 | 没有 `previous/`，上游数据坏了就跟着坏 |
| schema 校验 | 导入器的版本与 SHA256 检查不生效 |
| 元数据校验 | `manifest.json` 那套不参与 |
| 数据归属 | 站点重新依赖外部工作区（回到重构前的状态） |

**折中**：日常用 `sync.py`（不停服务、保留校验、保留快照结构），只在图省事时
考虑直连。`XDJ_COVERS_DIR` / `XDJ_VIDEOS_DIR` 同理——仍然可用，但零复制的需求
已经由 link 模式的联接解决了。

点播缓存始终写入本站 `data/catalog/active/videos/`，不会写回联接指向的目录。
旧配置 `config.local.toml`、`XDJ_DATA_DIR` 已废弃，本站不再读取。

## 目录

| 文件 | 职责 |
|---|---|
| `api.py` | 装配层 + 剧列表/详情/收藏/标签/统计/配置 + 入口 |
| `app_config.py` | 运行时路径（`DB_PATH` 可被命令行覆盖） |
| `db.py` | 只读连接、行转换、排序筛选常量、两个 mtime 缓存 |
| `playback.py` | 本地视频 / 合成 m3u8 / HLS 反代 / 点播缓存 |
| `ed2k_routes.py` | ED2K 链接库增删改查与匹配 |
| `local_media_routes.py` | 本地视频库扫描与播放 |
| `comments.py` | 评论归属（同剧跨站共享一条讨论） |
| `ed2k.py` / `ed2kdb.py` / `import_ed2k.py` / `match_ed2k.py` | ED2K 数据层与匹配引擎 |
| `favorites.py` / `hidden_tags.py` / `tag_edits.py` / `local_media.py` | 人工数据层 |
| `giscus.py` | 评论区配置（读 `data/config.toml` 的 `[giscus]`） |
| `xdj_config.py` | 本站数据根与配置解析（路径 / wugua / giscus） |
| `frontend/` | 原生单页（零构建，全部 `/api/...` 相对路径）；`favicon/` 放站点图标与 webmanifest |
| `import_site_data.py` | 输入包 → 版本化本站快照的导入器（需停服务，可回退） |
| `sync.py` | 热同步：只换剧库与 manifest，不停服务（日常用） |
| `apply_delta.py` | 跨机增量：合并 `delta-*` 批次，不停服务（两台机器用） |
| `sites.py` | 站点清单与顺序的**唯一来源**（生成 `frontend/sites.js`） |
| `frontend/pure.js` | 前端纯函数：URL 状态解析、标签墙挑选、格式化（可在 node 里直测） |
| `tools/export_demo_package.py` | 从真实库抽样、脱敏，生成 `demo_package/` |
| `tools/build_demo_release.py` | 构建开箱即用 zip（embeddable Python + 示例数据） |
| `tools/smoke_site.py` | 冒烟：导入示例数据 → 起真服务 → 打 HTTP 验数据面与静态面（CI 也跑） |
| `tools/make_favicon.py` | 把白底方形母版重做成透明的一套 favicon（纯标准库） |
| `tools/gen_sites_js.py` | 由 `sites.py` 生成 `frontend/sites.js` |
| `tools/gen_requirements.py` | 由 `pyproject.toml` 生成两个锁文件 |
| `tools/release_notes.py` | 由 CHANGELOG 段落生成 Release 正文（发布工作流用） |
| `demo_package/` | 已提交的脱敏演示数据（40 部剧 / 7 个虚构站），见其 README |
| `docs/screenshot.png` | README 用的界面截图（示例数据） |
| `tests/` | pytest，220 个用例全部离线，见 [tests/README.md](tests/README.md) |
| `start_site.bat` | 启动脚本（8098 端口，端口就绪后自动打开首页；`nobrowser` 参数可关闭） |

## 模块关系

```
api.py ──装配──┬─ playback.py ──────────┐
               ├─ ed2k_routes.py ───────┤
               ├─ local_media_routes.py ┤──▶ db.py ──▶ app_config.py
               └─ comments.py ──────────┘        │
                                                 └──▶ xdj_config.py
```

改东西时去哪找：

| 想改的 | 改这里 |
|---|---|
| 列表筛选 / 排序 / 搜索 | `api.py` 的 `list_dramas` + `db.py` 的 `SORTS`/`ONLY_KEYS` |
| 播放 / HLS / 点播缓存 | `playback.py` |
| ED2K 导入 / 匹配 / 绑定 | `ed2k_routes.py`（存储层在 `ed2kdb.py`） |
| 本地视频扫描 | `local_media_routes.py`（扫描逻辑在 `local_media.py`） |
| 标签统计 / 屏蔽 | `api.py` 的标签端点 + `db.py` 的 `tag_counts` |
| 评论归属 | `comments.py` |
| 站点清单 / 顺序 / 展示名 | `sites.py`（改完跑 `tools/gen_sites_js.py`） |
| 路径 / 密钥 / 配置 | `xdj_config.py`（运行时快照在 `app_config.py`） |

完整接口清单：启动后访问 <http://127.0.0.1:8098/docs>（FastAPI 自动生成的
交互式文档，可直接试请求）。

## 开发

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest tests/ -q --cov   # 220 个用例，7 秒，全部离线
```

依赖版本锁在 `requirements.txt` / `requirements-dev.txt` 里，由 `pyproject.toml`
生成（`tools/gen_requirements.py`），不要手改。

测试不依赖 Windows、不读真实数据、不联网。更细的约定见
[DEVELOPER_GUIDE.md](docs/developer/DEVELOPER_GUIDE.md)。

## 数据只读约定

`dramas.db` 以 `mode=ro` 打开；写操作只进 `data/user/` 的人工数据文件。
快照重新导入不会丢失收藏、标签编辑与 ED2K 绑定（`uid` 稳定）。
点播缓存写入 `data/catalog/active/videos/`，不写任何外部目录。

## 回退

导入后如发现问题，把 `data/catalog/previous/` 改名回 `data/catalog/active/`
（先移走当前 `active/`）即可回到上一版；数据库与媒体均在同一快照目录内。

只能退一步（`previous/` 只存一份）；`sync.py` 与 `apply_delta.py` 不建快照，
它们的更新无法回退。完整步骤与失败中间态的恢复见
[DATA_IMPORT_UPGRADE.md](docs/user/DATA_IMPORT_UPGRADE.md) 第 7 节。

## 参与

| | |
|---|---|
| 贡献代码 / 提 PR | [CONTRIBUTING.md](CONTRIBUTING.md) |
| 报告安全问题 | [SECURITY.md](SECURITY.md)（走私密渠道，不要开公开 issue） |
| 版本变更 | [CHANGELOG.md](CHANGELOG.md) |
| 行为准则 | [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) |
| 文档索引 | [docs/](docs/README.md)：用户 / 开发者 / 设计决策三类文档 |

CI 在 ubuntu / windows 上各跑一遍：Python 3.13 与 3.14 的 166 个离线用例，外加
用 `demo_package` 起真服务的冒烟测试（`tools/smoke_site.py`）。

## 边界

- **不含爬虫，也不含任何真实站点数据。** 本仓库只做展示层，数据由使用者自行
  提供；`demo_package/` 全部虚构。
- **不提供任何下载/绕过能力。** 在线点播只对接使用者自己配置的密钥；缺密钥时
  点播端点返回 503，其余功能不受影响。
- **Windows 优先。** 一键脚本、目录联接、打包版都是 Windows 实现；其他平台
  手动起 `api.py` 一样能跑，只是没有 `start_site.bat`。

## 许可证

[MIT](LICENSE)。`demo_package/` 里的演示数据同许可，可自由使用。
