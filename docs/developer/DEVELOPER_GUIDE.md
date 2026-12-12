# 无爬虫项目开发者指南

> 适用对象：只拿到了 `DramaDB` 这个仓库，没有爬虫项目、没有真实剧库、也不想接触爬虫代码。
> 目标：从零开始把展示站跑起来，并能用自己的数据替换示例数据。

本项目是一个**纯消费方**：它只需要一个符合约定的输入包，不依赖爬虫项目运行。
仓库自带一份可直接使用的示例数据：**`demo_package/`**（已随仓库提交），
40 部剧 / 1055 集 / 7 个虚构站 / 27 条 ED2K，是从真实库抽样后**彻底脱敏**的版本，
数据密度、筛选效果、标签分布都和真实站一致，见 [demo_package/README.md](../../demo_package/README.md)。
它可以直接导入使用，也可以由 `tools/export_demo_package.py` 重新生成。

## 1. 环境准备

- Python 3.13 或更高版本（仓库当前使用 3.14）。
- Windows：可用 `start_site.bat` 一键启动；其他系统直接运行 `python api.py --port 8098`。
- 不需要数据库服务，不需要 Docker，不需要爬虫项目。

在项目根目录执行：

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install "fastapi>=0.110" "uvicorn[standard]>=0.29" "pydantic>=2" "requests>=2.31" "cryptography>=42" "imageio-ffmpeg>=0.4" "pytest>=7" "pytest-asyncio>=0.23"
```

## 2. 五分钟跑起来

### 第 1 步：拿到示例输入包

直接用仓库里的 `demo_package/`，不需要生成任何东西。

```text
demo_package/
  dramas.db            # 40 部剧、1055 集、120 条关联、7 个虚构站
  ed2k.sqlite3         # 27 条链接（已绑定 12 部剧）
  covers/sample/*.svg  # 40 张生成的占位封面（纯文本 SVG，无需联网）
  favorites.json       # 预置收藏
  hidden_tags.json     # 预置屏蔽标签
  tag_edits.json       # 预置标签修改
  README.md            # 这份数据怎么来的、能演示什么
```

它由 `tools/export_demo_package.py` 从真实剧库抽样生成：只保留结构与统计特征
（站点占比、集数分布、播放量、推荐关系），剧名/简介/标签/封面/链接全部重写，
所以**可以安全提交、可以随便给别人**。要自己重新生成一份：

```powershell
.venv\Scripts\python.exe tools/export_demo_package.py --db data/catalog/active/dramas.db
```

没有真实剧库也没关系 —— `demo_package/` 已经提交在仓库里，直接用即可。

### 第 2 步：导入到展示站自有数据根

```powershell
.venv\Scripts\python.exe import_site_data.py --source demo_package --media-mode copy
```

这里用 `copy` 是为了把示例 SVG 封面一起复制进本站，这样首页就能看到图片。
导入器会：

1. 校验 `dramas.db` 的必需表与行数，计算 SHA256；
2. 生成 `data/catalog/versions/<时间戳>/` 快照；
3. 原子切换为 `data/catalog/active/`；
4. 补齐 `data/user/` 下缺失的人工数据文件；
5. 写入 `data/catalog/active/manifest.json`（schema 版本、校验和、统计）。

上一版数据会保留在 `data/catalog/previous/`，可回退。

> 如果你的 `data/config.toml` 里还留着 `covers_dir` / `videos_dir` / `dramas_db`
> （例如从旧版部署复制过来），**删掉这几行**。它们会把站点指回外部目录，
> 挡住刚导入的快照。媒体零复制的需求已经由 link 模式的目录联接解决。

### 第 3 步：启动站点

```powershell
start_site.bat
```

浏览器打开 <http://127.0.0.1:8098/>。关闭窗口即停止服务。

非 Windows 或想直接运行：

```powershell
.venv\Scripts\python.exe api.py --port 8098
```

### 第 4 步：确认可用

```powershell
Invoke-RestMethod http://127.0.0.1:8098/api/stats
```

应看到 `dramas_total: 6`、`episodes_total: 18`。页面上的封面是本地 SVG，
示例剧的详情页、标签筛选、收藏、标签编辑、屏蔽标签都可以正常操作。

### 第 5 步：跑测试

```powershell
.venv\Scripts\python.exe -m pytest tests/ -q
```

测试使用临时 fixture，不依赖示例包，也不依赖真实数据。

## 3. 数据与配置放在哪里

导入完成后，展示站只访问自己的 `data/` 目录：

```text
data/
  config.toml                  # 本站配置（不入库）
  user/                        # 人工数据，导入永不覆盖
    favorites.json
    hidden_tags.json
    tag_edits.json
    ed2k.sqlite3
  catalog/
    versions/<版本>/            # 历次快照
    active/                     # 当前生效快照
      dramas.db
      manifest.json
      covers/
      videos/wugua/
    previous/                   # 上一版快照
```

配置位置：

| 项 | 位置 | 说明 |
|---|---|---|
| 数据根 | `XDJ_SITE_DATA_DIR` 或默认 `data/` | 改成别的目录即可多套数据并存 |
| 剧库与媒体 | `data/catalog/active/` | 由导入器生成，**不要用配置项覆盖** |
| ED2K 库 | `data/user/ed2k.sqlite3` | 人工数据，可写 |
| wugua 密钥 | `data/config.toml` 或 `XDJ_WUGUA_KEY` | 示例包不含密钥 |

配置模板见 `../../config.example.toml`。点播缓存始终写回本站 `active/videos/wugua/`。

> **不要用 `covers_dir` / `videos_dir` / `dramas_db` 覆盖读取路径。**
> 这几个配置项仍然有效，但会把站点重新指回外部目录、绕过快照隔离。
> 零复制的需求已经由 link 模式的目录联接解决（`active/covers` 直接指向
> 爬虫产出目录），不需要再写死绝对路径。媒体 404 时跑 `--relink` 修复。

## 4. 换成自己的数据

只要有一个符合格式的输入包，就能替换示例数据。最少只需 `dramas.db`。

1. 准备一个目录，放入 `dramas.db`（SQLite，schema v1）。
2. 需要收藏/标签/ED2K 数据时，再放入对应的 JSON 与 `ed2k.sqlite3`。
   具体文件与格式见 [CRAWLER_DATA_FILES.md](../user/CRAWLER_DATA_FILES.md)。
3. 重新导入：
   ```powershell
   .venv\Scripts\python.exe import_site_data.py --source <你的目录> --media-mode copy
   ```
4. 重启 `start_site.bat`。

重新导入不会覆盖 `data/user/` 里已有的人工数据；只要 `uid` 保持一致，
收藏、标签编辑、ED2K 绑定都继续有效。

### 最小 `dramas.db` 要求

- 必需表：`dramas`、`episodes`、`related`、`merge_log`。
- `dramas` 至少要有 `uid / site / title / tags / cover_local / cover_url /
  episode_count / episode_count_text / has_detail / site_extras` 等列；
  完整列清单见 [DATA_CONTRACT.md](DATA_CONTRACT.md)。
- `uid` 格式为 `{site}:{id}`，必须稳定。
- `tags` 存 JSON 数组文本，`site_extras` 存 JSON 对象。
- `channels` 列与 `drama_channels` 表本站**不读**（死链路，2026-12 删除）；输入库
  里留着不影响，接口响应不会带这个键。详见 [DATA_CONTRACT.md](DATA_CONTRACT.md)。
- `dramas.db` 以只读方式打开；不要指望通过网页直接改剧库。

媒体模式怎么选、schema 版本升级的顺序、回退与故障处理，见
[DATA_IMPORT_UPGRADE.md](../user/DATA_IMPORT_UPGRADE.md)。

## 5. 跨机增量同步（站点在另一台电脑）

如果爬虫在 A 电脑、站点部署在 B 电脑，每天把 200 MB 的整库搬过去太浪费。
用 `apply_delta.py` 只接收"变了的那几十部剧"，日常几 MB、数据本身几十 KB。

**首次**（只需一次，仍是全量）：

```powershell
# A 侧：生成全量包并传过来，B 侧导入
.venv\Scripts\python.exe import_site_data.py --source <全量包> --media-mode copy

# B 侧：把基线批次号对齐到 A 侧（A 上跑 sync_ledger.py --stats 看 seq）
.venv\Scripts\python.exe apply_delta.py --adopt-seq 1
```

**之后每天**：

```powershell
# A 侧：merge 完自动出包（daily_update.py 已内置这一步）
.venv\Scripts\python.exe build_delta.py
# → data/delta/delta-000123/，用 rsync / scp 传到 B

# B 侧：应用
.venv\Scripts\python.exe apply_delta.py --source D:\inbox\delta-000123
```

要点：

- **不用停服务**，应用后下一次请求即生效。
- 批次号必须连续（`seq = 本地 applied_seq + 1`）；漏了就补拉，或用 `--force` 强跳。
- 重复应用同一批会被自动跳过，不会重复插入。
- 包内每个文件都带 SHA256，传输损坏会被拒绝，`active/` 一个字节都不会动。
- `covers/` 不能是目录联接（link 模式），否则写入会污染源目录——跨机部署请用 `copy` 模式。
- 完整设计（指纹算法、为什么整剧全删全插、体积实测）见 [DELTA_SYNC_PLAN.md](../decisions/DELTA_SYNC_PLAN.md)。

## 6. 开发时常用的入口

| 入口 | 作用 |
|---|---|
| `api.py` | 装配 + 剧列表/详情/收藏/标签/统计（557 行） |
| `playback.py` | 播放与 HLS——改点播逻辑看这里 |
| `ed2k_routes.py` | ED2K 链接库端点 |
| `local_media_routes.py` | 本地视频库扫描与播放 |
| `db.py` | 数据库访问、行转换、排序筛选常量、两个 mtime 缓存 |
| `app_config.py` | 路径与 giscus 配置 |
| `comments.py` | 评论归属 |
| `frontend/` | 原生单页前端，零构建，直接改 `app.js` / `style.css` 后刷新 |
| `import_site_data.py` | 输入包导入器（版本化快照） |
| `sync.py` | 整库热替换（同机日常） |
| `apply_delta.py` | 增量批次应用（跨机日常） |
| `tools/export_demo_package.py` | 从真实库抽样脱敏，重新生成 `demo_package/` |
| `tests/` | pytest 测试，全部使用临时数据 |
| `start_site.bat` | Windows 启动脚本，固定端口 8098，起服务后自动打开首页 |

改东西时去哪找、模块之间谁依赖谁，见 [README.md](../../README.md) 的「模块关系」。
完整接口清单在服务启动后访问 <http://127.0.0.1:8098/docs>。

常用 API：

- `GET /api/dramas?q=&site=&tag=&sort=&page=`：剧集列表
- `GET /api/dramas/{uid}`：详情与分集
- `GET /api/stats`：统计
- `GET /api/tags`：生效标签
- `GET /covers/...`：封面静态文件
- `GET /api/config`：前端配置（giscus）

## 7. 常见问题

**Q：爬虫那边 merge 了新数据，怎么让站点立刻看到？**

不用停服务：

```powershell
.venv\Scripts\python.exe sync.py --source <爬虫目录>\output\package
```

只替换 `active/dramas.db` 与 manifest，下一次请求即生效。媒体不用管——
link 模式下 `active/covers` 就是爬虫目录的联接。

需要留回退点、或改了 schema 版本时，才用 `import_site_data.py`（需停服务）。

**Q：能不能让站点直接读爬虫的剧库，省掉同步这一步？**

能，`data/config.toml` 写 `dramas_db = "<爬虫>/output/package/dramas.db"` 即可。
爬虫用原子替换写库，所以不会读到半成品。代价是失去版本回退与导入校验，
详见 README 的「能不能直接指向爬虫的剧库」。

**Q：点击 `start_site.bat` 没反应 / 报端口占用。**
说明 8098 已被占用。脚本会自动杀掉旧服务；如仍失败，手动执行：

```powershell
netstat -ano | findstr ":8098"
taskkill /PID <PID> /F
```

**Q：封面、视频全部 404，但列表和详情正常。**
link 模式的目录联接失效了——通常是爬虫产出目录改名、搬盘，或输入包被删。
一条命令修复，不用重新导入数据库：

```powershell
.venv\Scripts\python.exe import_site_data.py --relink
```

联接目标记录在 `data/catalog/active/media_links.json`，`--relink` 按它重建。

**Q：点播返回 503「在线点播依赖缺失」。**
没装协议层包。装一下即可，不影响列表/详情/标签/收藏：

```powershell
.venv\Scripts\python.exe -m pip install -e <xdj_wugua 所在目录>
```

该包不在 PyPI 上，也不随本仓库分发；没有它站点照常可用，只是点播端点返回 503。

**Q：导入被拒，提示 schema 版本不匹配或 SHA256 不一致。**
两种原因：

- 版本不匹配：输入包是更新的 schema，本站还不认识。先升级本站查询代码与
  `import_site_data.py` 里的 `SUPPORTED_SCHEMA_VERSIONS`，再导入。
- SHA256 不一致：输入包的 `dramas.db` 与它自带的 `manifest.json` 对不上，
  说明文件损坏或被改写。重新跑一次爬虫的 `merge.py` 生成新的输入包。

**Q：接口全部返回 503「数据库不存在」。**
还没导入数据，或导入失败。先跑 `import_site_data.py --source <输入包> --media-mode link`。

**Q：首页没有图片（示例包场景）。**
示例包用 `--media-mode copy` 导入会带本地 SVG 封面。如果之前手工配过
`covers_dir` 指向别的目录，删掉那一行——它会把快照里的封面挡住。
真实数据没有本地封面时，前端会自动回退到 `cover_url`。

**Q：点播不能播放（示例包场景）。**
示例包没有视频文件，也没有 wugua 密钥，因此点播不可用。这是预期行为；
列表、详情、标签、收藏等功能不受影响。

**Q：测试需要真实数据库吗？**
不需要。`tests/conftest.py` 会自建临时 `dramas.db`，220 个用例全部离线。
直接 `.venv\Scripts\python.exe -m pytest tests/ -q`。

**Q：可以把 `data/` 整个删掉重来吗？**
可以。删除后重新运行导入命令即可。人工数据会重新从输入包补齐；
如果输入包也没有，系统会新建空文件。**注意人工数据只有站点这一份**，
删之前先备份 `data/user/`。

## 8. 相关文档

- [README.md](../../README.md)：项目总览、数据流转、模块关系
- [DATA_CONTRACT.md](DATA_CONTRACT.md)：输入包与数据库 schema v1 契约、导入校验规则
- [DATA_IMPORT_UPGRADE.md](../user/DATA_IMPORT_UPGRADE.md)：导入操作、媒体模式、schema 升级顺序、回退与故障处理
- [CRAWLER_DATA_FILES.md](../user/CRAWLER_DATA_FILES.md)：爬虫产出什么、展示站怎么消费
- [tests/README.md](../../tests/README.md)：测试怎么跑、隔离设计、覆盖缺口
- [config.example.toml](../../config.example.toml)：配置项与环境变量说明
