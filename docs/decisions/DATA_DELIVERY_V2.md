# 数据交付 v2：投递即用（drop-in inbox）

> 状态：**三步全部已实现**（2026-12-12）。
> 目标：把「解压到某处 + 双击某个 bat + 批次号必须对齐」三件事压成一件——
> **把包放进一个文件夹，剩下的机器自己搞定**。
> 前提：`DELTA_SYNC_PLAN.md` 里已确认的决策不变（A 侧内容指纹账本、整剧全删全插、
> 封面随包传原图、脚本不管传输通道）。

## 实现进度

| 步骤 | 内容 | 状态 |
|---|---|---|
| 1 | `inbox.py` 扫描/解压/按序应用/归档 + `/api/data-status`，仍吃 `delta-*` 格式 | **已完成** |
| 2 | `rev` 列 + `graves` 表（schema v2），去掉顺序约束 | **已完成** |
| 3 | 全量包统一 + v1 就地迁移（全量走 inbox） | **已完成** |

第 3 步落地后的行为：

- 全量包（`package-*-seqN.zip`，里面是 `dramas.db`）也投进 `data/inbox/`，
  站点自己换库，**不用停站、不用双击 bat**
- 换库不 rename 目录：只把 `dramas.db` 用 `os.replace` 换掉，读方要么看到完整旧库、
  要么看到完整新库，不存在中间态（实测直接 `cp` 覆盖会出
  `database disk image is malformed`）
- 覆盖前留 `dramas.db.bak` 一份，坏了复制回来
- 源库是 v1 时就地补 `rev` / `graves` / `applied_batches`，manifest 记升完的版本
- 换基线后 `applied_batches` 清空只留本包，否则判重会误伤后续增量
- 没有 `kind` 但有 `dramas.db` 的老交付包按全量处理——用户手里的包不用重做
- 站点首次启动（还没有库）时**同步**扫一遍再开门，避免首页 404；这一步要放在
  后台预热线程之前，否则预热线程先撞上"数据库不存在"，日志里刷一片 503

### 实测：不停站换库靠重试是不行的

第一次跑端到端（150 并发持续读，边压边投全量包）就翻车了：`os.replace` 报
`PermissionError: [WinError 5] 拒绝访问`，20 次重试 × 0.25 秒全部落空，包被挪进
`failed/`。

原因是 Windows 上 SQLite 打开库文件用 `FILE_SHARE_READ | FILE_SHARE_WRITE`，
**不带 `FILE_SHARE_DELETE`**——只要还有一个读句柄在，替换就被拒。150 个线程轮流
开连接，几乎不存在"零句柄"的瞬间，所以重试等不到窗口。

修法是加一把读多写少的闸（`hotswap.py`）：`db()` 进门登记，换库方**先关闸**
（新读方在门外等）再等登记归零，然后 `os.replace`，最后开门。先关闸是关键——
新请求不会源源不断进来把计数撑住，排空时间约等于一次查询的时长。

修完实测：236 MB 全量包，150 并发持续读，换库 16.2 秒完成，期间 1072 个请求
**没有一条非 200**，换完立刻能搜到新数据。

第 2 步落地后的行为：

- 增量包按 `rev` 逐行比较。旧包后到、重复投递、乱序到达都不会让旧内容覆盖新内容
- 下架写墓碑 `graves`，旧包里的 `add` 复活不了；真重新上架（rev 更大）才让路
- 判重从「`seq <= applied_seq`」改成「批次名是否在 `applied_batches` 里」——
  乱序时 seq 已经不是水位了
- `applied_seq` 变成 `MAX(seq)`，只用于显示和"你可能漏了哪批"的提示
- v1 的库第一次收到 v2 包时就地 `ALTER TABLE` 补 `rev`，并建两张新表，不需要重装
- v1 的包仍然走老规则（批次必须连续），两条路径并存

还没做的：`导入数据.bat`（`import_site_data.py`）仍保留，但只作为**本地打包/排错**的
工具，不再是用户入口。用户侧统一走 inbox。

已实现的部分与本文原方案的三处偏差：

- 没有引入 `applied.json`。已应用的批次名记在库里的 `applied_batches` 表——
  状态跟数据走，`os.replace` 换库时原子生效，不会出现"库换了但账没记"。
- 没有引入 `package_id`。仍用批次名（`delta-000002` / `package-20261212-seq1`）
  做标识，它本身已经单调且可读；`base` 字段暂未使用。
- 全量包也不 rename 目录，所以 `previous/` 整目录快照在 inbox 路径上不存在，
  回退靠 `dramas.db.bak` 一份。`import_site_data.py` 手工跑时仍然建快照。

---

## 一、结论

现在这套交付之所以让人觉得复杂，不是脚本写得差，而是它要求用户同时满足**三个契约**：

| 契约 | 具体要求 | 违反的后果 |
|---|---|---|
| 位置 | 必须解压到 `app\data\`，和 `catalog`/`user` 并排 | 脚本找不到程序，报错退出 |
| 状态 | `applied_seq` 必须严格等于 A 侧的 `seq` | 增量被拒（跳批），或静默回退（手抄库） |
| 动作 | 必须双击对的那个 bat，或敲对那行命令 | 什么都不发生 |

任何一个不满足就失败，而且**失败方式不直观**——用户看到的是「批次不连续」或
「页面还是旧数据」，跟"我明明复制了文件"对不上。

v2 的做法是**只保留一个契约：把包放进 `data\inbox\`**。位置、状态、动作三件事
全部由程序承担。为此需要四个改动：

1. **包自描述**：包里带 `package_id` 和 `base`，B 侧不再靠计数器对齐
2. **行级版本 `rev`**：每部剧自带内容版本，旧包后到也覆盖不了新数据（解决乱序/重复）
3. **墓碑表 `graves`**：下架的剧记一条 `(uid, rev)`，旧包后到不会把它复活
4. **站点自扫**：启动时 + 定时扫描 `data\inbox\`，发现包就应用，应用完归档

代价是 `dramas.db` 要升到 schema v2（加 `rev` 列），A 侧 `merge.py` / `build_delta.py`
要跟着改。这是这个方案唯一的实质成本，见第十一节。

---

## 二、现在为什么复杂

### 2.1 三个契约是叠加的

用户要做对三步：放对位置 → 双击 → 批次号自然对齐（因为 bat 会读 `seq.txt` 自动
`--adopt-seq`）。前两步靠人，第三步靠脚本。人一偷懒（直接复制 `dramas.db`），
第三步就断了，而断掉的表现要等到**下一次更新**才出现——延迟爆炸。

### 2.2 批次号是个全局计数器，它假设了太多

`apply_delta.py` 的判定是：

```python
if seq <= applied:     跳过
elif seq != applied+1: 拒绝（跳批）
```

这假设了：包按顺序到达、一个都不缺、`applied_seq` 永远反映真实库内容。
三个假设只要破一个：

- 手抄库（内容新、计数旧）→ 下一批把旧内容**删了重插** = 静默回退
- 漏一个包 → 后面全部拒绝，用户必须找 A 侧补
- 重装系统 → `applied_seq` 归零，只能重发全量

### 2.3 全量和增量是两条完全不同的路径

首次走 `import_site_data.py`（建版本快照、可回退、要停站），日常走 `apply_delta.py`
（原地合并、不停站）。两条路径两套参数、两套错误信息、两套文档。用户要学会两种。

**v2 把这两条路径合成一条**：都是"把一个包投进 inbox"。

---

## 三、核心设计

### 3.1 单一投递点：`data\inbox\`

```text
<绿色包>\
  python\
  app\
  data\
    inbox\                    ← 唯一入口，用户只往这里放东西
      pkg-20261212T031500Z.zip
      pkg-20261220T031500Z.zip
      done\                   ← 应用成功后自动挪进来
        20261212T031500Z.log
      failed\                 ← 应用失败，包留着，等人工看
        20261220T031500Z.log
    catalog\
    user\
```

规则：

- 用户把 zip **直接丢进** `data\inbox\`，不需要解压（程序自己解）
- 也接受已经解压好的目录（`pkg-xxx\manifest.json`），两种形态都认
- 扫描器在 `data\` 下递归找 `manifest.json`（最多 3 层），所以解压到
  `data\`、`data\inbox\`、`data\任何名字\` 都能认——**位置不再是契约**
- 应用成功 → 包挪到 `done\`，写日志；失败 → 挪到 `failed\`，当前库一个字节不动

### 3.2 包自描述：用 `package_id` 取代 `seq`

```json
{
  "kind": "delta",
  "package_id": "20261220T031500Z",
  "base": "20261212T031500Z",
  "schema_version": "2",
  "built_at": "2026-12-20T03:15:00+00:00",
  "counts": {"dramas": 412, "episodes": 11038, "related": 2011, "covers": 388},
  "files": {"dramas.jsonl": {"sha256": "...", "bytes": 512340}, ...}
}
```

- `package_id`：出包时间戳，天然单调、可读、不依赖计数器
- `base`：本包基于哪个全量包。**只用来判断"能不能直接叠"**，不用于阻断——
  `base` 对不上只警告（"你的库不是这个基线，请先装最新全量包"），不静默执行
- B 侧记录已应用的 `package_id` 集合（`data\catalog\applied.json`），重复投递直接跳过

**为什么不用 seq**：`seq` 是 A 侧账本的内部计数器，一旦 A 侧重置账本（这个项目已经
重置过一次），数字就和 B 侧的记忆脱钩。`package_id` 是内容自带的，重置账本也不影响。

`seq` 保留在包里做参考（`"seq": 7`），但 B 侧不再拿它做准入判断。

### 3.3 行级版本 `rev`：让"顺序"不再是前提

这是整个方案的地基。`dramas` 加一列：

```sql
ALTER TABLE dramas ADD COLUMN rev INTEGER NOT NULL DEFAULT 1;
```

- `rev` 单调递增，**权威在 A 侧账本**（`sync_ledger.rev`），不靠 `merge.py` 猜
- 内容变了的剧：`rev = 账本里的 rev + 1`
- 出包时把 `rev` 写进 `dramas.jsonl` 的每一行
- B 侧合并时逐行比较：

```sql
INSERT INTO dramas (...) VALUES (...)
ON CONFLICT(uid) DO UPDATE SET ... WHERE excluded.rev >= dramas.rev;
```

效果：

| 场景 | 现在的行为 | v2 的行为 |
|---|---|---|
| 重复投同一个包 | 靠 `applied_seq` 判重 | 每行 `rev` 相等，`>=` 命中但内容相同，等价幂等 |
| 旧包后到（乱序） | 旧内容覆盖新内容 = **回退** | 旧 `rev` 更小，`WHERE` 不成立，**被忽略** |
| 中间漏了一个包 | 全部拒绝 | 后面的包照常应用，漏掉的那批在下一批里若该剧又变会带上；一直不变则丢失，靠告警提示 |

**这就是"把东西全放进文件夹，自动扫描"能成立的原因**：不再要求顺序，
扫描器按 `package_id` 排序只是为了让结果更可预测，不是正确性前提。

### 3.4 墓碑表 `graves`：删除也要有版本

`op=del` 如果物理删行，`rev` 就跟着没了，旧包后到会把下架的剧**复活**。

```sql
CREATE TABLE graves (
  uid TEXT PRIMARY KEY,
  rev INTEGER NOT NULL,
  gone_at TEXT NOT NULL
);
```

合并时：

- `op=del` → `INSERT OR REPLACE INTO graves(uid, rev)` + 删 `dramas` 行
- `op=add/update` → 先查 `graves`，若 `graves.rev > 包里的 rev` 则跳过（这条更旧）
- 查询侧不需要改：`dramas` 里已经没有这行了

`graves` 会缓慢增长（下架剧），保留 180 天后清理——清理前必须保证 A 侧不会再发出
更早的包，实际靠"只保留最近 N 个包"就能保证。

### 3.5 站点自扫：把"导入"变成站点行为

两个触发点：

1. **启动时**：`api.py` 的 startup 钩子里扫一次
2. **定时**：后台线程每 60 秒扫一次（只 `listdir` 看有没有新文件，开销可忽略）

扫描到包就串行应用，同一时刻只应用一个（进程内锁）。应用期间站点**照常服务**：

- 合并走 `tmp` + `os.replace`（沿用现有 `apply_delta.py` 的机制，已验证不停站）
- 全量包也一样：不再 rename 整个 `active` 目录（那是必须停站的原因），
  改成在 `active\dramas.db.new` 上准备好再 `os.replace`
- 回退点改为 `active\dramas.db.bak`（应用前复制一份，保留最近 1 份）

> 这是 v2 相对现在唯一"功能降级"的地方：`previous\` 整目录快照没了。
> 换来的是**全量也能不停站**，以及不再有"必须关窗口"这个步骤。
> 需要多版本回退时，仍可手动用 A 侧的全量包重装。

### 3.6 全量与增量统一

```json
{"kind": "full", ...}    // 包里是一个完整 dramas.db（+ 可选 covers）
{"kind": "delta", ...}   // 包里是 jsonl 行级变化
```

- 首次安装：投一个 `kind=full` 的包，站点发现没有库就直接装
- 日常更新：投 `kind=delta`
- 换基线：投一个 `kind=full`，站点识别为"新基线" → 覆盖库、重置 `applied.json`
- 升级 schema：`kind=full` 且 `schema_version` 更高 → 覆盖 + 迁移

**两条路径一套代码**，错误信息也只有一套。

---

## 四、包格式

```text
pkg-20261220T031500Z.zip
  manifest.json
  dramas.jsonl       每行 {"op":"add|update|del","uid":...,"rev":7,"row":{...}}
  episodes.jsonl     只含变更剧的全部集（整剧全删全插，不变）
  related.jsonl      只含变更剧的全部边
  covers\            新增/封面变了的原图
```

全量包：

```text
pkg-20261212T031500Z.zip
  manifest.json      {"kind":"full","package_id":...,"schema_version":"2"}
  dramas.db          完整库（含 rev 列）
  covers\            可选
```

体积参考（当前 39,163 部）：

| 包 | 压缩后 | 频率 |
|---|---|---|
| 全量 | 约 49 MB | 首次 / 每季度换基线 |
| 日增量（约 60 部剧） | 数据约 35 KB + 封面约 6 MB | 每天 |

---

## 五、应用流程（状态机）

```text
发现包
  │
  ├─ 读 manifest，校验 schema_version 与文件 sha256 ──失败──> failed\
  │
  ├─ package_id 已在 applied.json 里 ─────────────────────> done\（跳过）
  │
  ├─ kind=full
  │    ├─ 备份 active\dramas.db → .bak
  │    ├─ 解到 active\dramas.db.new（含 rev）
  │    ├─ os.replace 换库
  │    └─ 重置 applied.json（清空旧 package_id）
  │
  └─ kind=delta
       ├─ base 与当前基线不符 ──> 只警告，继续（rev 保证不回退）
       ├─ 复制 active\dramas.db → .delta.tmp
       ├─ 单事务合并（按 rev 比较）
       ├─ os.replace 换库
       └─ 追加 package_id 到 applied.json
  │
  └─ 写 done\<package_id>.log，包挪到 done\
```

**任何一步失败 → 丢弃 tmp，`active\` 一个字节不动，包挪到 `failed\` 并留日志。**

---

## 六、用户视角：从 5 步到 2 步

| | 现在 | v2 |
|---|---|---|
| 首次 | ① 解压到 `app\data\`（位置要对）② 双击 `导入数据.bat` ③ 等 2 分钟 ④ 看窗口提示 ⑤ 双击 `启动.bat` | ① 解压包到 `data\inbox\` ② 启动站点（数据自动装好，首页直接可用） |
| 日常 | ① 解压 delta 到 `app\data\` ② 在地址栏敲 `cmd` ③ 敲一长串 `apply_delta.py --source ...` ④ 看输出 | ① 把 zip 丢进 `data\inbox\` ② 刷新页面 |

首次那一步甚至可以不提"inbox"——把包直接解压到 `data\` 下任意位置都认。
文档只需要一句话：**「把压缩包里的东西解压到 data 目录，然后启动」**。

---

## 七、状态可见性

新增 `GET /api/data-status`：

```json
{
  "package_id": "20261220T031500Z",
  "kind": "delta",
  "applied_at": "2026-12-20T09:12:03+08:00",
  "counts": {"dramas": 39163, "episodes": 929544},
  "pending": ["pkg-20261221T031500Z.zip"],
  "last_error": null
}
```

用途：
- 前端页脚显示「数据：12-20 批次 · 39,163 部」
- 排错时一眼看出"包里还在排队"还是"应用失败了"
- 用户不用再问"到底导进去了没"

建议同时加一个 `GET /api/data-status?recheck=1` 强制立即扫一次，方便远程排查。

---

## 八、失败与回退

| 情况 | 处理 |
|---|---|
| 包损坏 / sha256 不符 | 挪 `failed\`，当前库不动，`last_error` 记录原因 |
| 磁盘不够 | 应用前检查剩余空间（需要 `2 × 库大小 + 包解压后大小`），不够就不动手 |
| 应用到一半断电 | `tmp` 残留，`active\` 未受影响；重启后重新应用（幂等） |
| 应用后数据不对 | `active\dramas.db.bak` 复制回来即可（一份，覆盖前生成） |
| 基线错了（`base` 不符） | 只警告继续；若结果异常，投一个最新全量包即可纠正 |
| A 侧误发空包 | manifest 的 `counts` 做合理性检查：单批 `del` 超过现有库 20% 时要求人工确认（`data\inbox\HOLD` 文件存在则只报告不应用） |

---

## 九、迁移：现有那个用户怎么办

他现在的状态：库是 seq1 内容，`manifest.json` 里**没有 `applied_seq`**（手抄的），
`counts` 还写着示例的 40 部。

v2 上线后第一次启动：

1. 检测到 `active\manifest.json` 没有 `package_id` → 判定为 v1 状态
2. 就地迁移：把当前库当作基线，`rev` 统一置 1，生成
   `package_id = "legacy-<库的 mtime>"`，写进 `applied.json`
3. 从此以后他收到的增量包，`rev` 从 2 起，正常应用

**用户什么都不用做，也不用重装。** 这是 v2 相对现在最大的好处：
状态是数据自带的，不是外部计数器，所以"之前发生过什么"不重要。

---

## 十、A 侧要跟着改什么

`rev` 的权威在账本，不在库——因为 `merge.py` 每次 `DELETE` + `INSERT` 全量重建，
库里留不住历史。

1. `sync_ledger` 加一列 `rev INTEGER`，初始化时全置 1
2. `merge.py` 重建库后，从账本 `LEFT JOIN` 回填 `rev`（31,947 行，秒级）
3. `build_delta.py`：
   - 算指纹 → 与账本比 → 变更行的 `rev = 账本 rev + 1`
   - 写进 `dramas.jsonl`，同时回写账本和库
   - 出包名改成 `pkg-<时间戳>.zip`，manifest 换成 `package_id` / `base`
   - 下架剧写 `graves` 记录，一并打进包
4. 新增 `build_full.py`（或 `build_delta.py --full`）：出 `kind=full` 的包
5. `dramas.db` schema 升 v2

`check_package.py` 相应改成校验新 manifest 结构。

---

## 十一、B 侧要改的代码清单

| 文件 | 改动 |
|---|---|
| `apply_delta.py` | 合并逻辑改成按 `rev` 比较；支持 `graves`；读新 manifest |
| 新增 `inbox.py` | 扫描 / 解压 / 排序 / 串行应用 / 归档 / 日志 |
| 新增 `hotswap.py` | 读多写少闸门：换库前排空读连接（Windows 文件句柄限制，见上文实测） |
| 新增 `apply_package.py` | 统一 full 与 delta 两条路径（复用 `import_site_data` 的校验函数） |
| `import_site_data.py` | 保留（A 侧本地打包仍用它），但不再作为用户入口 |
| `api.py` | startup 钩子调 `inbox.scan()`；加后台定时线程；加 `/api/data-status` |
| `db.py` | 查询不需要改（`graves` 是物理删行，`dramas` 里没有下架剧） |
| `xdj_config.py` | 加 `inbox_dir()` / `applied_json_path()` / `bak_path()` |
| 前端 | 页脚加一行数据版本（可选，不阻塞） |
| `SUPPORTED_SCHEMA_VERSIONS` | 加 `"2"`，保留 `"1"` 以便读旧库 |

---

## 十二、取舍与不做什么

**做**：
- 单一投递点 + 站点自扫
- 行级 `rev` + 墓碑 `graves`
- 全量/增量统一成"包"
- `/api/data-status`

**不做**：
- **不做自动下载**。通道仍是人工传文件（U 盘 / 网盘 / 微信），程序只认本地目录。
  自动下载要处理鉴权、断点、代理，收益小风险大。
- **不做反向补丁**。回退靠 `.bak` 一份 + A 侧全量包。
- **不做逐集 diff**。整剧全删全插的成本可以忽略（5.5 KB/部），换来的是边界 bug 归零。
- **不做多基线并行**。一个 B 侧只服务一个基线，换基线 = 投一个 full 包。
- **不保留 `previous\` 多版本快照**。这是明确的降级，换来"全量也能不停站"。
  需要多版本时，A 侧留 30 个包，随时可重放。

---

## 十三、风险

| 风险 | 缓解 |
|---|---|
| `rev` 回填错了 → 变更被静默忽略 | 出包前校验：包里所有 `rev` 必须 > 0 且不超过账本最大值；`build_delta.py --dry-run` 报告"rev 未推进"的行数 |
| 自动应用无人值守 → 坏包被吃进去 | sha256 校验 + `counts` 合理性检查 + `.bak` 一份 + `failed\` 隔离 |
| `graves` 无限增长 | 保留 180 天，出包时顺带清理 |
| 扫描器与站点请求抢文件 | 合并走 tmp + `os.replace`，已验证；`inbox` 加进程内锁防并发应用 |
| schema v2 让旧包全部失效 | `SUPPORTED_SCHEMA_VERSIONS` 同时支持 1/2；v1 库首次启动自动迁移到 v2 |
| 用户把包解压到 `catalog\` 里 | 扫描器只认 `manifest.json`，且在 `data\` 下最多 3 层，不会误扫 `catalog` 内的文件（`catalog` 下没有 `manifest.json` 这个文件名，`active\manifest.json` 例外——需显式排除 `catalog\active`、`catalog\versions`） |

---

## 十四、落地顺序建议

分三步，每步都能单独上线、单独回滚：

1. **先做 B 侧接收端**（`inbox.py` + `/api/data-status`），仍只吃现有的
   `delta-*` 目录格式。用户就能"丢进文件夹自动导入"，但批次号约束还在。
   这一步不改 schema，风险最低，能立刻解决"要敲命令"的痛点。
2. **再加 `rev` 与 `graves`**（schema v2），把顺序约束去掉。A 侧同步改。
   这一步之后才真正实现"乱序无害"。
3. **最后做全量包统一 + 迁移逻辑**，把首次安装也收进 inbox。

如果只做第 1 步，用户视角已经从「5 步」变成「2 步」；第 2 步是给未来兜底，
不做也能用，只是漏批仍然会拒绝。
