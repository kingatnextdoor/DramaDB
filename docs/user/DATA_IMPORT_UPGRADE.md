# 数据导入与升级

> 本文讲**怎么把数据换进来、怎么把站点升上去、出问题怎么退回来**。
> 数据格式契约见 [DATA_CONTRACT.md](../developer/DATA_CONTRACT.md)；
> 日常同机热同步与跨机增量各有专文（见第 9.5 节）。

---

## 1. 先搞清楚：你有三种更新方式

站点只读 `data/catalog/active/`，但这个目录怎么被更新，有三条路：

| | `import_site_data.py` | `sync.py` | `apply_delta.py` |
|---|---|---|---|
| 干什么 | 整包导入，建版本快照 | 只换剧库，不建版本 | 只合并变化的行 |
| 要停站 | **要** | 不要 | 不要 |
| 传输量 | 整包（200 MB+） | 整库（206 MB） | 几十 KB ~ 几 MB |
| 能回退 | **能**（`previous/`） | 不能 | 不能 |
| 校验 | 表结构 + SHA256 + schema 版本 | 同左 | 逐文件 SHA256 + 批次连续性 |
| 什么时候用 | 首次部署、换数据源、大版本升级、**任何"要留退路"的操作** | 同机、爬虫刚 merge 完想立刻看到 | 跨机、每天增量 |

**决策很简单**：

```
要换一份完整的新数据，或者要留回退点？ ──是──▶ import_site_data.py（停站）
        │否
        ├─ 数据在另一台电脑，每天只传变化？ ──是──▶ apply_delta.py
        │
        └─ 数据就在本机，只想让新库生效？ ────▶ sync.py
```

后两条都不建快照，**没有 `previous/`**，出问题只能重新导一次全量。所以任何
"我不确定这版数据行不行"的场合，都走第一条。

---

## 2. 输入包要求

导入器的输入是一个**只读目录**，最少只要一个 `dramas.db`：

```
<输入包>/
  dramas.db          # 必需，SQLite
  manifest.json      # 可选，有就校验版本与 SHA256
  covers/            # 可选，封面
  videos/wugua/      # 可选，点播用的试看集
  favorites.json     # 可选，首次部署时补齐人工数据
  hidden_tags.json   # 可选
  tag_edits.json     # 可选
  ed2k.sqlite3       # 可选
  config.toml        # 可选，只补 wugua_key / wugua_clash
```

### 2.1 硬性校验（不通过直接拒绝）

| 检查 | 不通过时的报错 |
|---|---|
| `dramas.db` 存在 | `输入包缺少 dramas.db: ...` |
| 四张必需表齐全：`dramas` `episodes` `related` `merge_log` | `dramas.db 缺少表: xxx` |
| schema 版本被本站认识 | `输入包 schema 版本为 N，本站只支持 1` |
| 有 `manifest.json` 时：其 `schema_version` 也要被认识 | `输入包 manifest 声明 schema 版本 N，本站不支持` |
| 有 `manifest.json` 时：`db_sha256` 必须与实测一致 | `dramas.db 的 SHA256 与 manifest 记录不一致` |

版本判定读 `dramas.db` 里的 `schema_version` 表；没有这张表时按 `1` 处理。
**不认识就拒绝，不做兼容猜测**——这是有意的，见第 8.1 节。

### 2.2 `manifest.json` 没有也行

手搓的包、自己拼的包可以不带 `manifest.json`，导入器只做本地自算校验。
但爬虫产出的包一定带，别删——它是"这份数据没被中途改过"的唯一凭据。

---

## 3. 导入前检查（三件事，别跳）

### 3.1 确认当前生效的库到底是哪个

这一步最容易被忽略，也最容易导致"导入成功但站点没变"：

```powershell
.venv\Scripts\python.exe -c "import xdj_config; print('库:', xdj_config.db_path()); print('封面:', xdj_config.covers_dir())"
```

正常应输出：

```
库: ...\data\catalog\active\dramas.db
封面: ...\data\catalog\active\covers
```

**如果输出的是别处的路径**（比如爬虫的 `output/package/dramas.db`），说明
`data/config.toml` 里有 `dramas_db` / `covers_dir`，或者设了 `XDJ_DRAMAS_DB` /
`XDJ_COVERS_DIR` 环境变量——**它们优先级高于快照，导入的 active 库根本不会被读到**。

要特别小心**混合状态**：库被覆盖成爬虫路径、封面却还是 `active/covers`。这种
配置能跑，但导入新包后页面数据不变、封面变了，很容易误判成"导入失败"。

处理：删掉 `config.toml` 里那几行覆盖项，或清掉对应环境变量，再重新确认。
（`../../config.example.toml` 里已标注这几项"不推荐使用"。）

### 3.2 停站

Windows 下正在被占用的 SQLite 文件无法替换。先关掉 `start_site.bat` 的窗口，
或确认 8098 端口没有监听：

```powershell
netstat -ano | findstr ":8098"
```

有输出就说明还在跑，先停。

### 3.3 看磁盘

导入会新建一份快照。**copy 模式下媒体是实体复制**，所以一次导入的增量空间
≈ 库大小 + 媒体大小：

| 媒体模式 | 单次导入新增占用 | 稳态总占用（keep=2） |
|---|---|---|
| `link` | 几乎为 0（只有联接） | 约 1 份库 + 联接 |
| `copy` | 库 206 MB + 封面 9.9 GB | **最多 4 份**（versions×2 + active + previous） |
| `none` | 库 206 MB | 约 3 份库 |

**这是本文最需要记住的数字**：`copy` 模式 + 默认 `--keep 2`，磁盘上最多同时
存在 4 份封面副本。9.9 GB 的封面会变成约 40 GB。空间不够就改用 `link`，
或把 `--keep` 调小（比如 `--keep 1`）。

> 注意 `--keep 0` 是**不清理**（保留全部历史快照），不是"不留"，用它反而更占空间。

---

## 4. 媒体模式怎么选

| 模式 | 做法 | 优点 | 代价 |
|---|---|---|---|
| `copy`（默认） | 实体复制 `covers/`、`videos/wugua/` | 完全独立，爬虫目录改名/搬盘都不影响 | 占空间、每次导入都要复制（大目录几分钟） |
| `link` | Windows 目录联接（`mklink /J`，无需管理员） | 零复制、秒完成、爬虫新增封面立刻可见 | 依赖爬虫目录路径；跨盘可以，跨机不行 |
| `none` | 只导库 | 最快、最省 | 没有封面，列表全是占位图 |

### 4.1 什么时候用 link

- 爬虫和站点在**同一台机器**（最常见）
- 爬虫的 `output/covers` 会持续增长，你希望新封面不用再导一次
- 磁盘不宽裕

link 模式会把联接目标记进 `active/media_links.json`。爬虫目录改名、搬盘、
或者你把爬虫项目挪了位置之后，封面会 404 —— 这时**不要重新导入 206 MB 的库**，
跑一次修复：

```powershell
.venv\Scripts\python.exe import_site_data.py --relink
```

它会按 `media_links.json` 里记的目标重建联接；目标真没了才会报错，那时才需要
改 `media_links.json` 或重新导入。

### 4.2 什么时候必须 copy

- 站点在**另一台机器**（联接跨不了机器）
- 你要把整个 `data/` 目录打包搬走
- 爬虫目录随时会被清理

### 4.3 link 的一个副作用

`covers/` 是联接时，`apply_delta.py` **拒绝**往里面写封面（会污染爬虫源目录），
直接报错让你改 copy 模式。跨机增量场景天然是 copy，一般不会撞上。

---

## 5. 完整导入流程

```powershell
# 1. 停站（关掉 start_site.bat 窗口）
# 2. 导入（在项目根目录，也就是 start_site.bat 所在目录）
.venv\Scripts\python.exe import_site_data.py --source <输入包目录> --media-mode link

# 3. 起站
start_site.bat
```

### 5.1 输出怎么读

```
[导入] 版本目录: ...\data\catalog\versions\20261204T001234Z
[完成] 版本 20261204T001234Z 已生效（schema 1）
  dramas: 31947
  episodes: 850050
  related: 158420
  merge_log: 1
  生效目录: ...\data\catalog\active
  媒体联接: {'covers': '...\\output\\covers', 'videos/wugua': '...'}
  清理旧快照: 20261201T090000Z
  人工数据补齐: （已存在，未覆盖）
  本站配置补齐: （已存在，未覆盖）
  可启动服务：start_site.bat
```

| 行 | 含义 |
|---|---|
| `版本目录` | 本次快照在 `versions/` 下的名字（UTC 时间戳） |
| `dramas / episodes / related` | 从新库里数出来的行数，和预期对一下 |
| `媒体联接` | link 模式会列出目标路径；copy/none 显示"未使用 link 模式" |
| `清理旧快照` | 被 `--keep` 删掉的更早版本（删的是 `versions/` 里的，不动 `previous/`） |
| `人工数据补齐` | 输入包里带了 `favorites.json` 等、且本站**还没有**时才会复制 |
| `本站配置补齐` | 只补 `wugua_key` / `wugua_clash` 里本站缺的键 |

### 5.2 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--source` | 环境变量 `XDJ_IMPORT_SOURCE` | 输入包目录 |
| `--media-mode` | `copy` | `link` / `copy` / `none` |
| `--no-user-data` | 关 | 不复制人工数据与敏感配置，只导 catalog |
| `--keep` | `2` | 保留最近 N 个历史快照；`0` = 不清理 |
| `--relink` | — | 只重建媒体联接，不导库 |

`--no-user-data` 的用途：把站点交给别人部署时，别把自己的收藏、标签编辑和
wugua 密钥一起打包过去。

### 5.3 导入后验证四项

```powershell
# ① 库路径确实指向快照
.venv\Scripts\python.exe -c "import xdj_config; print(xdj_config.db_path())"

# ② 行数
.venv\Scripts\python.exe -c "import sqlite3,xdj_config; c=sqlite3.connect('file:'+str(xdj_config.db_path())+'?mode=ro',uri=True); print('dramas',c.execute('select count(*) from dramas').fetchone()[0],'episodes',c.execute('select count(*) from episodes').fetchone()[0])"
```

③ 起站后看首页：能出列表、封面不是一片灰、翻页正常。

④ 看一部你收藏过的剧：**收藏还在**（人工数据按 `uid` 关联，不随快照丢失）。
如果收藏全空了，说明 `uid` 变了——那是数据侧的问题，不是导入的问题。

---

## 6. 人工数据为什么不会丢

`data/user/` 与 `data/catalog/` 物理隔离，导入只写 catalog：

| 文件 | 内容 |
|---|---|
| `data/user/favorites.json` | 收藏 |
| `data/user/hidden_tags.json` | 屏蔽的标签 |
| `data/user/tag_edits.json` | 人工改过的标签 |
| `data/user/ed2k.sqlite3` | ED2K 链接库与绑定关系 |

导入器对这几个文件**只补不改**：输入包里带了、本站还没有，才复制；已存在一律跳过。
所以反复导入不会覆盖你攒了半年的收藏。

`data/config.toml` 同理：只补缺失的 `wugua_key` / `wugua_clash`，已有值不动。

> 反过来说：**想重置人工数据，得自己删 `data/user/` 里的文件**，导入做不到。

---

## 7. 快照与磁盘

```
data/catalog/
  versions/
    20261201T090000Z/     # 历史快照（--keep 控制数量，默认留 2 个）
    20261204T001234Z/
  active/                 # 当前生效（站点只读这里）
    dramas.db
    manifest.json         # schema / 导入时间 / media_mode / db_sha256 / counts
    media_links.json      # link 模式的联接目标
    covers/ videos/wugua/
  previous/               # 上一次的 active，供回退（只有一份）
```

切换是三步改名：`previous` 先删掉 → `active` 改名 `previous` → 新版本改名 `active`。

**这三步之间 `active` 会短暂不存在**，所以导入必须停站——站点在跑就可能撞上
"目录没了"的瞬间。工具对每一步都做了重试（20 次 × 0.5 秒）应对 Windows 的
文件占用。

所以：

- **只能回退一步**（`previous` 只存一份）
- `versions/` 里留 2 个历史快照，但它们是"更早的版本"，回退不用它们，
  只在手工抢救时有用
- `--keep 0` 只关掉 `versions/` 的清理，`previous/` 照样保留

### 7.1 导入失败时的中间态

切换过程中如果改名失败（Windows 偶发文件占用，工具已重试 20 次 × 0.5 秒），
可能出现"`active` 已经变成 `previous`、新版本还没改名"的中间态，站点会打不开。

工具会打印：

```
[提示] 版本目录已保留，可手工切换: ...\versions\20261204T001234Z
```

按提示修：

```powershell
# 看现在有什么
dir data\catalog

# 情况 A：active 不存在、previous 在 → 把新版本顶上去
move data\catalog\versions\20261204T001234Z data\catalog\active

# 情况 B：想直接放弃这次导入、回到旧版
move data\catalog\previous data\catalog\active
```

不需要重新复制媒体——版本目录已经准备好了。

---

## 8. 升级

"升级"在这套系统里有四种，处理方式完全不同。

### 8.1 数据格式升级（schema 版本提升）

**这是唯一需要改代码的升级，顺序不能反。**

爬虫侧改了表结构（加列、改语义、加表）并提升 `schema_version` 后，本站必须：

1. **先改本站代码**，让查询能处理新格式：
   - `db.py` 的 `row_to_drama()`（新字段怎么映射）
   - `api.py` 里相关的 `SELECT *` 之后的取值
   - 前端如果要显示新字段，改 `frontend/app.js`
2. **再把新版本号加进白名单**：
   ```python
   # import_site_data.py
   SUPPORTED_SCHEMA_VERSIONS = {"1", "2"}   # 注意 apply_delta.py 也从这里导入
   ```
3. 跑测试：`.venv\Scripts\python.exe -m pytest tests/ -q`
4. 停站 → 导入 → 起站 → 验证

**为什么顺序不能反**：导入器看到不认识的版本会直接拒绝（`请先升级本站查询代码
与 SUPPORTED_SCHEMA_VERSIONS`）。这是刻意的——宁可拒绝，也不要读进来一半
字段对不上、页面上悄悄显示错数据。

**如果只是加了一个字段**：本站用 `SELECT *`，新字段会自动出现在行数据里，
页面不会崩，但也不会显示。`SUPPORTED_SCHEMA_VERSIONS` 仍然要加——白名单是
显式声明"我知道这个版本长什么样"，不是自动探测。

**跨机增量也要同步**：`apply_delta.py` 从 `import_site_data` 导入同一个白名单，
所以改一处两边都生效。但增量包的 `schema_version` 由爬虫的 `build_delta.py`
写入，两侧版本必须一致，否则 B 侧会拒绝批次。

### 8.2 站点代码升级

不涉及数据格式时（改前端、修 bug、加接口）：

```powershell
# 1. 停站
# 2. 更新代码（git pull，或覆盖 .py / frontend/ 文件）
git pull

# 3. 依赖有变化时才装
.venv\Scripts\python.exe -m pip install -e .

# 4. 跑测试
.venv\Scripts\python.exe -m pytest tests/ -q

# 5. 起站
start_site.bat
```

要点：

- **数据不用动**。代码升级不碰 `data/`，`active/` 原样可用。
- `frontend/` 是零构建的原生 JS，改完刷新浏览器即可，没有 npm build。
- 浏览器缓存可能让你以为没生效：`Ctrl+F5` 硬刷新。
- 依赖装不上时先看 `pyproject.toml` 的 `requires-python = ">=3.13"`。

### 8.3 媒体模式切换

`link` ↔ `copy` 不能原地改，**必须重新导入**（媒体目录的形态不同）：

```powershell
.venv\Scripts\python.exe import_site_data.py --source <同一个包> --media-mode copy
```

重新导入会建新快照、切换 active，人工数据不受影响。切换前确认磁盘够
（copy 会真的复制一份封面）。

### 8.4 数据根迁移（换盘 / 换目录）

```powershell
# 方式 A：环境变量（临时、可回退）
$env:XDJ_SITE_DATA_DIR = "E:\dramadb_data"

# 方式 B：永久（写进启动脚本，或系统环境变量）
```

迁移步骤：

1. 停站
2. 整个 `data\` 目录复制到新位置（`robocopy data E:\dramadb_data /E /MT:16`）
3. 设 `XDJ_SITE_DATA_DIR` 指向新位置
4. 起站，用 3.1 节的命令确认 `db_path()` 落在新位置
5. 确认无误后再删旧目录

**不要只搬 `catalog/` 不搬 `user/`**——收藏和标签都在 `user/` 里。
link 模式下 `covers/` 是联接，`robocopy /E` 默认会跟随联接把目标内容也复制一份，
要么加 `/XJ` 跳过联接，要么搬完用 `--relink` 重建。

### 8.5 跨机增量（每天只传变化）

不在这份文档的范围内，见：

- [DELTA_SYNC_PLAN.md](../decisions/DELTA_SYNC_PLAN.md) —— 原理、实测体积、包结构
- 爬虫仓库的 `docs/DELTA_SYNC.md` —— 部署、传输、排错、回退

要点只有一句：增量应用**不建快照**，所以它不能替代本文的导入流程；首次部署
仍然要走一次全量导入，然后用 `apply_delta.py --adopt-seq` 对齐批次号。

---

## 9. 升级检查清单

### 升级前

- [ ] 确认 `db_path()` 指向 `data\catalog\active\`（3.1 节）
- [ ] 磁盘够（copy 模式按 4 份媒体算）
- [ ] 停站，8098 无监听
- [ ] 新包能通过校验（先 `--dry-run` 不适用导入器，可直接跑一次看报错）
- [ ] 涉及 schema 变更时，代码与白名单**已经**改好
- [ ] 记下当前 `active\manifest.json` 的 `db_sha256`，便于事后确认换了没

### 升级后

- [ ] `db_path()` 仍指向 active，`manifest.json` 的 `db_sha256` 变了
- [ ] 行数与预期一致（dramas / episodes / related）
- [ ] 首页能出列表，封面正常，翻页正常
- [ ] 收藏、屏蔽标签、标签编辑都还在
- [ ] 详情页能打开，分集列表正常
- [ ] ED2K 面板能打开（`data/user/ed2k.sqlite3` 没被动过）

---

## 10. 常见故障

| 现象 | 原因 | 处理 |
|---|---|---|
| `输入包缺少 dramas.db` | `--source` 指错目录，或包不完整 | 确认目录里有 `dramas.db` |
| `dramas.db 缺少表: xxx` | 包是半成品 / 不是本项目的库 | 重新导出；必需表见 2.1 |
| `输入包 schema 版本为 2，本站只支持 1` | 数据比代码新 | 按 8.1 先升级代码与白名单，再导入 |
| `SHA256 与 manifest 记录不一致` | 包损坏 / 被改过 / 传输截断 | 重新传或重新导出，别手工改包 |
| 导入成功但站点没变化 | `config.toml` 有 `dramas_db` 覆盖 | 按 3.1 检查并删掉覆盖项 |
| 站点打不开，`catalog` 下没有 `active` | 切换中断 | 按 7.1 手工改名 |
| 封面全 404 | link 联接失效（爬虫目录搬了） | `import_site_data.py --relink` |
| `relink 失败：联接目标不存在` | 爬虫目录真没了 | 改 `media_links.json` 或改用 copy 重新导入 |
| 导入报 `PermissionError` | 站点还在跑，文件被占用 | 停站重试 |
| 收藏全没了 | 新库的 `uid` 变了 | 数据侧问题；`uid` 必须稳定为 `{site}:{id}` |
| 导入很慢（几分钟） | copy 模式在复制 9.9 GB 封面 | 正常；同机场景改用 `link` |
| 磁盘突然少了几十 GB | copy + keep 2 存了 4 份媒体 | 见第 3.3 节，改 link 或调小 `--keep` |

---

## 11. 附录

### 11.1 `active/manifest.json` 字段

导入器写的：

| 字段 | 含义 |
|---|---|
| `schema_version` | 数据格式版本 |
| `imported_at` | 导入时间（UTC，带时区） |
| `media_mode` | `link` / `copy` / `none` |
| `db_sha256` | 导入时库的 SHA256（事后核对"到底换没换"就看它） |
| `counts` | 四张表行数 |
| `tables` | 必需表清单 |

`sync.py` 热同步后额外有 `synced_from`；`apply_delta.py` 应用后额外有
`applied_seq` / `applied_batch` / `applied_at`。

### 11.2 目录与环境变量

| 项 | 默认 | 说明 |
|---|---|---|
| 数据根 | 项目根 `data/` | 可用 `XDJ_SITE_DATA_DIR` 改 |
| 剧库 | `catalog/active/dramas.db` | 可用 `XDJ_DRAMAS_DB` / `config.toml` 的 `dramas_db` 覆盖（**不推荐**） |
| 封面 | `catalog/active/covers` | 可用 `XDJ_COVERS_DIR` / `covers_dir` 覆盖（**不推荐**） |
| 视频 | `catalog/active/videos/wugua` | 可用 `XDJ_VIDEOS_DIR` / `videos_dir` 覆盖（**不推荐**） |
| ED2K 库 | `data/user/ed2k.sqlite3` | 可用 `XDJ_ED2K_DB` / `ed2k_db` 指定别处 |
| 输入包 | 无 | `XDJ_IMPORT_SOURCE` 可作为 `--source` 的默认值 |

### 11.3 命令速查

```powershell
# 诊断：当前到底在读哪个库
.venv\Scripts\python.exe -c "import xdj_config; print(xdj_config.db_path())"

# 全量导入（停站）
.venv\Scripts\python.exe import_site_data.py --source <包> --media-mode link
.venv\Scripts\python.exe import_site_data.py --source <包> --media-mode copy --keep 1
.venv\Scripts\python.exe import_site_data.py --source <包> --no-user-data

# 修复失效的媒体联接（不停站）
.venv\Scripts\python.exe import_site_data.py --relink

# 热同步（不停站，不建版本）
.venv\Scripts\python.exe sync.py --source <包>
.venv\Scripts\python.exe sync.py --source <包> --dry-run

# 跨机增量（不停站，不建版本）
.venv\Scripts\python.exe apply_delta.py --source <delta 目录>
.venv\Scripts\python.exe apply_delta.py --adopt-seq 1

# 测试
.venv\Scripts\python.exe -m pytest tests/ -q
```

### 11.4 相关文档

| 文档 | 内容 |
|---|---|
| [README.md](../../README.md) | 项目概览、三种更新方式对比、快速开始 |
| [DATA_CONTRACT.md](../developer/DATA_CONTRACT.md) | 输入包格式、schema v1、媒体路径契约 |
| [DEVELOPER_GUIDE.md](../developer/DEVELOPER_GUIDE.md) | 从零跑起来、换数据、开发入口 |
| [CRAWLER_DATA_FILES.md](CRAWLER_DATA_FILES.md) | 爬虫产物里每个文件的含义 |
| [DELTA_SYNC_PLAN.md](../decisions/DELTA_SYNC_PLAN.md) | 跨机增量同步方案 |
| [使用指南](user-guide.zh-CN.md) | 面向非技术使用者的界面操作说明 |
