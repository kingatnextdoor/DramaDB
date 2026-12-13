# 更新日志

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [0.2.0] — 2026-12-14

### 新增

- **FTS5 开关**：`[search] fts = false`（或环境变量 `XDJ_SEARCH_FTS=0`）关掉
  标题/简介的全文检索，搜索回落 `LIKE`——命中完全一致，只是慢 4~30 倍；索引
  从 65 MB / 建 3 秒降到 3.7 MB / 建 0.4 秒。**`tagtext` 小表不受影响**：它不依赖
  FTS5，省的是每个列表请求上 `tags LIKE` 对 236 MB 大表的全表扫描（40 ms → 10 ms），
  跟着 FTS 一起关等于让所有请求都变慢
- `search_index.fts5_available()`：探测 SQLite 是否编了 FTS5 并记住结果。原先没有
  这个探测，在没编 FTS5 的机器上每个带 `q` 的请求都会起一个线程去建索引、在建表处
  失败、被 `kick_background` 吞掉，永远静默重试

### 变更

- 索引文件名带模式：`search-v2-fts-<key>.db` / `search-v2-tags-<key>.db`。
  `attach()` 只判断「文件在不在」，两种模式共用一个名字会张冠李戴（该有 `docs`
  的没有 → 查询 `no such table` → 500）。换模式就是换文件，旧的由 `_prune()` 清掉
- `search_index.attach()` 返回值从 `bool` 改为模式字符串（`"fts"` / `"tags"` /
  `None`）；`tags_cond()` 仍接受布尔值，旧调用不受影响
- `attach()` 会校验索引里真有 `docs` / `tagtext`：文件名说了有、实际没有（拷错、
  旧文件）时降级到 tags 模式，而不是让查询 500
- `build()` 在 tags 模式下不再读标题和简介，只查 `uid, tags`

### 修复

- **换库后搜索索引可能不重建**。索引文件名是
  `search-v2-<mode>-<mtime_ns>-<size>.db`，版本键只有「时间戳 + 大小」。
  三条换库路径里，投递箱全量和增量后面都要在新库上迁移/合并，写入会刷新
  mtime 所以碰不到；但 `import_site_data.py` 复制完**不写库**、直接 rename 成
  `active`，`copy2` 保留的旧时间戳会原样带过去——新旧库同 size 时 key 一模
  一样，索引永远不重建，搜索和标签筛选静默停在旧库上（不报错、不提示）
- 三条路径的复制统一改用 `copyfile`，mtime 一定是「现在」，不再依赖「后面
  碰巧有写入」；换库/换快照后显式 `search_index.drop_all()`，索引立刻作废、
  下次请求重建，同时释放 65 MB
- **首次打开页面要等 3~10 秒**（39k 部的正式库实测 8.8 秒）。慢的不是查询，
  是建索引把 CPU 饿死了：`bigrams()` 是纯 Python 切片，FTS5 的 `INSERT` 又是
  不释放 GIL 的 C 代码，这期间并发的请求线程完全拿不到 CPU。四处改动：
  - `attach()` 不再触发建索引。它在每个列表请求里都调用，索引不在就立刻起
    线程，第一个请求把自己卡死——这是 8.8 秒的主因。列表请求先走 `LIKE`，
    代价只有几十毫秒
  - 启动后延迟 3 秒再建（`threading.Timer`），首屏那几个请求先跑完；3 秒内
    就搜索的话 `subquery()` 会立刻补上
  - 索引库 `PRAGMA journal_mode=OFF` + `synchronous=OFF`。它是派生物，崩了
    删掉重建即可，不需要崩溃安全；原来每批 commit 都 fsync，机械盘上每次上
    百毫秒。建索引 3s → 1.5s
  - 每批 2,000 行之后 `sleep(0.03)` 让出 GIL，代价是建索引总时长 +0.6 秒
  - 实测：首次 `/api/dramas` 8,830 ms → 154 ms；`/api/tags` 596 ms → 377~536 ms
- 建索引失败不再 `except Exception: pass` 静默吞掉，改 `logger.warning`——
  否则「索引怎么一直不出现」无从排查

## [0.1.0] — 2026-12-13

首个公开版本：把一份 SQLite 剧库变成能浏览、筛选、收藏的本地网站。零构建、零前端
依赖、单进程；包里自带 40 部虚构示例剧，解压就能看。

### 新增

**浏览与检索**

- 多站合并的卡片墙，按播放量 / 发布时间 / 集数 / 标题 / 最近收藏排序
- 筛选：站点、关键词搜索、多标签取交集、收藏 / ED2K / 新上架 / 有封面 / 有详情
- **关键词搜索走 FTS5**：标题/简介切成重叠二字片段建索引，查询用短语还原「连续
  子串」语义（FTS5 内置的 unicode61 把连续汉字当一个词、trigram 又要求查询 ≥3 字，
  中文两个字的主流搜法全落空）。命中数与 `LIKE` 逐条一致
- `search_index.py`：索引是派生物——`dramas.db` 是只读输入，所以另存
  `data/cache/search/search-v2-<mtime>-<size>.db`，源库换了就是新文件名（天然
  失效），删掉整个 `data/cache/` 也不坏，启动时后台重建（39k 行约 3 秒）。索引
  没建好时接口回落 `LIKE`，结果完全一致，不会「搜不到」
- `/api/health` 存活探针：返回 `{"app":"dramadb","version":"…"}`。不读数据库，
  剧库缺失或正在被增量替换时也能答话

**详情与人工数据**

- 详情：简介、分集列表、猜你喜欢、ED2K 资源；同剧跨站副本共享一条评论讨论
- 收藏、屏蔽标签（列表与搜索都过滤）、标签人工校对，存在 `data/user/`，
  重新导入不覆盖
- 播放：本地视频直接播；在线点播依赖可选协议层包，缺包时只有点播端点返回 503
- ED2K：链接库导入、匹配、绑定，与剧库物理隔离

**数据更新**

- `import_site_data.py` 版本化导入（停服、保留 `previous/` 可回退、
  SHA256 + schema 校验）
- `sync.py` 热同步（不停服，只换剧库与 manifest）
- `apply_delta.py` 跨机增量（不停服，只写变化的行，批次号幂等 + 逐文件校验）
- **发布自动化**：打 tag（`v1.2.3`）即由 CI 构建并发布。`.github/workflows/release.yml`
  依次跑 pytest → 校验 tag / `pyproject` 版本 / CHANGELOG 段落三处一致 → 在
  windows-latest 构建 → **把 zip 解到临时目录真启动一次服务** → `gh release create`
  挂上 zip 与 `.sha256`
- `tools/release_notes.py`：Release 正文从 CHANGELOG 对应段落生成，末尾附下载说明
  与 SHA256（不从 git log 生成）
- **投递箱 `data/inbox/`**：把批次包丢进去，站点自己应用，全程不停站。用户不再
  需要解压到指定位置、不用双击导入 bat、也不用敲 `apply_delta.py`
- **全量包也走投递箱**：`package-*-seqN.zip`（里面是 `dramas.db`）同样丢进
  `data/inbox/`，站点自己换库。换库只 `os.replace` 一个文件、不 rename 目录，
  所以**首次安装和换基线也不用停站**；覆盖前留 `dramas.db.bak` 可回退
- 站点首次启动、还没有剧库时**同步**扫一遍投递箱再开门——解压到 `data/` 双击启动，
  首页直接有数据
- `GET /api/data-status`：当前批次、剧数、投递箱里排队/成功/失败的数量、最近一次
  错误。只读 manifest 和目录，数据正在替换时也能答话
- **行级版本（schema v2）**：`dramas` 加 `rev` 列，增量按 rev 逐行比较，旧包后到
  覆盖不了新内容；配套 `graves` 墓碑表挡住"下架被旧包复活"，`applied_batches`
  记录已应用批次。**乱序、重复投递都不再需要人工干预**
- v1 的库第一次收到 v2 包时就地 `ALTER TABLE` 补列建表，不需要重装；
  v1 的包仍按老规则（批次必须连续）处理，两条路径并存
- 绿色包预置 `app/data/inbox/放这里.txt`，让「把包放哪」看得见

**开箱即用**

- 示例数据 `demo_package/`：40 部虚构剧 / 1055 集 / 7 个虚构站，全部脱敏，
  克隆下来即可运行
- 开箱即用包：`tools/build_demo_release.py` 打出 `DramaDB-v*-win64.zip`
  （官方 embeddable Python 3.13 + 依赖 + 示例数据，零安装），并附 `<zip>.sha256`
- 界面：深色单页，零构建、零 npm；站点图标、可点 logo、移动端适配
- 可选评论：giscus，**默认打开**（内置指向本项目的讨论仓库）；配置在
  `data/config.toml` 的 `[giscus]` 段，`enabled = false` 可关闭

### 变更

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
- 构建脚本 `--version` 默认取 `pyproject.toml` 的 `version`，显式指定时必须与之
  相同，否则直接失败——避免「包名一个版本、代码说另一个版本」
- 依赖精简到三个必需项（`fastapi` / `uvicorn` / `pydantic`），测试依赖移入 `dev` extras
- giscus 配置从代码常量改为配置文件 / 环境变量（`XDJ_GISCUS_*`），缺省值指向
  项目自带讨论仓库，可用 `enabled = false` 关闭
- 发布包产物名去掉 `-demo`
- **换库闸门 `hotswap.py`**：Windows 上 SQLite 打开库文件不带 `FILE_SHARE_DELETE`，
  只要有一个读句柄在，`os.replace` 就报 `WinError 5 拒绝访问`。150 并发持续读时
  几乎不存在"零句柄"的瞬间（实测重试 20 次 × 0.25 秒全部落空）。现在读方在 `db()`
  里登记，换库方先关闸再等登记归零，独占时间只有一次 `os.replace`
- `apply_delta.apply()` 返回值新增 `applied_seq_after`。原来的 `applied_seq` 是
  **应用前**的值（dry-run 提示要用它），成功时并没有回写，调用方容易误当结果
- v2 批次的判重从「`seq <= applied_seq`」改成「批次名在 `applied_batches` 里」——
  乱序时 seq 已经不是水位。`applied_seq` 改为 `MAX(seq)`，只用于显示
- `apply_delta.apply()` 返回值新增 `skipped`：包里有多少行因为 rev 更旧被跳过
- `inbox.scan()` 的返回值把「真的换了库」和「已应用过、本轮无操作」分开：
  `applied` 只放前者，后者进新增的 `skipped`（原先混在 `applied` 里且
  `applied_seq` 是 None）
- `import_site_data.py` 从用户入口降级为本地打包/排错工具；提示语按绿色包实际的
  启动脚本名（`启动.bat` / `start_site.bat`）给

### 修复

- **绿色包的 `启动.bat` 认不出已在运行的实例**：原来探活是 curl 首页数据再找
  示例版独有的封面路径 `covers/sample/`，导入真实剧库后这个特征消失，重复双击
  会在 8099 再起一个实例。改问 `/api/health`
- **导入完成的提示指向不存在的文件**：`import_site_data.py` 结尾写死
  `可启动服务：start_site.bat`，而绿色包里叫「启动.bat」，解压即用的用户照着
  提示找不到文件。改为按实际存在哪个来提示
- `sync.py` 重写 `manifest.json` 时保留 `applied_seq` / `adopted_at`，
  热同步与跨机增量可以混用（原来热同步一次就会让下一批增量被判「跳批」）
- 发布包构建的 wheel 缓存按依赖清单校验：锁文件升版后不再静默复用旧 wheel
- 裸跑 `pytest` 不再递归进 `_build/`（此前报 17 个 import file mismatch）

### 移除

- **`channels` 字段与 `drama_channels` 表**：一条完整的死链路——真实库 38,957 行
  全是 `'[]'`、频道表 0 行、前端从来没读过。现在接口响应不再带这个键，
  跨机增量不再写它、也不再删频道表（不是所有输入包都建了这张表，跟着删会抛
  `no such table`），示例包与测试夹具同步去掉。**输入库里这两样还在，本站只是
  不读**，不影响老数据。评论归属不做迁移，`term` 保持原样。

### 文档

- README 第一屏重写：是什么、能干什么、30 秒跑起来（含截图）
- `docs/user/user-guide.zh-CN.md` 面向非技术使用者；`docs/developer/DEVELOPER_GUIDE.md` 面向开发者
- `docs/developer/DATA_CONTRACT.md` 数据契约、`docs/user/DATA_IMPORT_UPGRADE.md` 导入与回退、
  `docs/decisions/DELTA_SYNC_PLAN.md` 跨公网增量、`docs/decisions/PACKAGING_PLAN.md` 打包方案
- 新增 `CONTRIBUTING.md` / `SECURITY.md` / `CODE_OF_CONDUCT.md` / issue 与 PR 模板

### 工程

- 297 个 pytest 用例，全部离线，8 秒跑完；覆盖率 68%，门槛 `fail_under = 60`
- `tools/smoke_site.py`：导入示例数据 → 起真服务 → 打 HTTP 验数据面与静态面
- CI：ubuntu/windows × Python 3.13/3.14 跑测试，另跑示例数据冒烟
- Linux 兼容：`os.path.isjunction` 只有 Windows 有，POSIX 上取不到时按「非联接」处理
- `.gitattributes`：仓库统一 LF，`*.bat` 强制 CRLF（否则 cmd 解析会出错）
- 测试：`test_search_index.py`（45 例，含「建索引前后接口答案必须一样」的对照）、
  `test_sites.py`、`test_requirements.py`、`test_frontend_js.py`、
  `test_legacy_columns.py`、`test_health.py`、`test_release.py`
- `tools/gen_sites_js.py`、`tools/gen_requirements.py`：两个生成脚本，CI 里校验生成物是否最新

### 已知限制

- **Windows 优先**：一键脚本、目录联接、打包版都是 Windows 实现；其他平台手动起
  `api.py` 可用
- 没有鉴权、默认只监听 `127.0.0.1`；暴露到局域网需自行加反向代理与认证
- 在线点播依赖未分发的协议层包，开源版开箱只有本地播放
- 回退只能退一步：手工跑 `import_site_data.py` 时留 `previous/` 一份，走投递箱
  换库时留 `dramas.db.bak` 一份

[0.2.0]: https://github.com/kingatnextdoor/DramaDB/releases/tag/v0.2.0
[0.1.0]: https://github.com/kingatnextdoor/DramaDB/releases/tag/v0.1.0
