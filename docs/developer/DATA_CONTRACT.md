# 数据契约（展示站输入包 v1）

> 本规范由展示站单方维护，不与任何其他项目同步。
> 展示站运行时只访问本站 `data/catalog/active/`；外部数据必须先通过
> `import_site_data.py` 转成版本化快照。本项目不修改任何外部项目文件。

## 1. 输入包格式

输入包是一个**只读目录**，`dramas.db` 必需，其余可选。爬虫项目的标准产出是
`output/package/`：

```
<package>/
  dramas.db              # 统一剧库（SQLite，schema v1）
  manifest.json          # 爬虫写入：版本 / 行数 / SHA256，导入前据此校验
  covers/                # 封面（爬虫侧是指向 covers/ 的目录联接）
  videos/wugua/          # 试看集（同上）
  seed/                  # 可选：人工数据种子
    favorites.json  hidden_tags.json  tag_edits.json  ed2k.sqlite3  ss.txt
```

手搓的包可以只有 `dramas.db`（最小可运行集），但建议带 `manifest.json`——
导入器会拿它校验校验和，避免导入了写了一半的库。

导入完成后展示站不再访问 `<package>`（link 模式下媒体联接除外）。

## 2. 本站数据根

解析优先级：`XDJ_SITE_DATA_DIR` → 项目根 `data/`。目录结构：

```
data/
  config.toml                  # 本站配置（敏感项），不入库
  user/                        # 本站人工数据，导入永不覆盖
  catalog/
    versions/<版本>/            # 历次导入快照（--keep 控制保留数量）
    active/                     # 当前生效
      dramas.db                 #   剧库副本（站点独占，与爬虫解耦）
      manifest.json             #   本次导入的校验信息
      media_links.json          #   link 模式的联接目标（--relink 用）
      covers/                   #   封面（copy=实体目录 / link=目录联接）
      videos/wugua/             #   视频（同上）
    previous/                   # 上一次快照，供回退
```

环境变量：`XDJ_SITE_DATA_DIR`、`XDJ_WUGUA_KEY`、`XDJ_WUGUA_CLASH`、
`XDJ_IMPORT_SOURCE`（导入器默认输入包）。
`XDJ_COVERS_DIR` / `XDJ_VIDEOS_DIR` / `XDJ_DRAMAS_DB` / `XDJ_ED2K_DB` 仍可用，
但**推荐不要配**：它们会把站点重新指回外部目录，绕过快照隔离。
旧 `XDJ_DATA_DIR` / `config.local.toml` 已废弃。

## 3. manifest.json（两侧各一份，含义不同）

**爬虫产出**（`<package>/manifest.json`）：声明这份数据是什么。

```json
{
  "schema_version": "1",
  "built_at": "2026-12-03T09:12:00+08:00",
  "db_sha256": "<64 位十六进制>",
  "counts": {"dramas": 0, "episodes": 0, "related": 0, "merge_log": 0},
  "tables": ["dramas", "episodes", "related", "merge_log"]
}
```

**本站导入生成**（`data/catalog/active/manifest.json`）：记录这次导入做了什么。

```json
{
  "schema_version": "1",
  "imported_at": "2026-12-03T09:13:00+00:00",
  "media_mode": "link",
  "db_sha256": "<64 位十六进制>",
  "counts": {"dramas": 0, "episodes": 0, "related": 0, "merge_log": 0},
  "tables": ["dramas", "episodes", "related", "merge_log"]
}
```

导入器按以下顺序校验，任一项不过就**拒绝导入**（不写入、不切换）：

1. `dramas.db` 存在且能只读打开；
2. 必需表 `dramas / episodes / related / merge_log` 齐全；
3. `schema_version` 在 `SUPPORTED_SCHEMA_VERSIONS` 内（当前只有 `"1"`）；
4. 若输入包带 `manifest.json`：其 `schema_version` 同样受支持，且
   `db_sha256` 与实测一致（防损坏 / 防改写）。

版本不匹配时不做兼容猜测——先升级本站查询代码与 `SUPPORTED_SCHEMA_VERSIONS`。

## 4. dramas.db schema（展示站只读）

当前版本 **v2**。v1 的库仍然能读（`SUPPORTED_SCHEMA_VERSIONS = {"1","2"}`），
第一次收到 v2 增量包时会就地补列补表，不需要重装。

**v2 相对 v1 的差别**（只有增量同步用得着，查询侧完全不感知）：

| 对象 | 说明 |
|---|---|
| `dramas.rev` | 行级版本，INTEGER NOT NULL DEFAULT 1。内容每变一次 +1 |
| `graves(uid, rev, gone_at)` | 下架墓碑。旧包后到时靠它挡住"复活" |
| `applied_batches(batch, seq, applied_at)` | 已应用的批次名集合，用于判重 |

`rev` 的权威在 A 侧账本（`sync_ledger.ledger.rev`），不在库里——`merge.py` 每次
全量重建表，库里的 rev 是出包时回填的快照。B 侧只按 `rev` 比较，不推断它怎么来的。

接口响应里**不会**出现 `rev` 键（`row_to_drama` 里 pop 掉了）。

- 全局主键 `uid = "{site}:{site_drama_id}"`，如 `xduanju:4b08namz`、`wugua:2684765e`。
  人工数据以此为键，UID 规则变更属破坏性变更。
- 必需表：`dramas`、`episodes`、`related`、`merge_log`。
  `dramas` 关键列：`uid / site / title / url / description / category / tags /
  cover_local / cover_url / views_text / views_count / score_text / badge /
  episode_count / episode_count_text / author / publish_time / language /
  update_status_text / has_detail / site_extras`。
- `tags` 是 JSON 数组文本；`site_extras` 是 JSON 对象；
  `has_detail=0` 表示只有列表数据，前端降级渲染。
- **`channels` 列与 `drama_channels` 表本站不读**（2026-12 删除）。爬虫侧目前
  还在产出，取值恒为 `'[]'`、表恒为空，所以留在输入库里不影响使用；展示站既不
  读也不写，接口响应里不会出现 `channels` 键。上游以后真要做频道功能，需要重新
  约定，不能指望这里已经接好了。
- 输入包里多余的列/表一律忽略，展示站只按上面这份清单取数。
- `episodes` 列：`seq / label / title / src / duration_text / duration_seconds /
  video_id`；`related` 以 `src_uid / dst_uid / seq / title / url` 表达推荐边。
- 展示站以 `file:...?mode=ro` 打开，误写 SQL 直接报错。

## 5. 媒体路径契约

- `cover_local` 形如 `covers/huangguoai/13770.jpg`，相对输入包根；导入后相对
  `data/catalog/active/`，由 API 挂到 `/covers`。
- 视频：`videos/wugua/{bundle_id 前 8 位}/{seq:02d}.mp4|.ts`；时长元数据为同目录
  `{seq:02d}.json` 的 `duration` 字段（播放页三级兜底：元数据 → `episodes.duration_seconds` → 120s）。
- 三种媒体模式：

  | 模式 | 行为 | 适用 |
  |---|---|---|
  | `copy` | 复制进 `active/`，完全物理独立 | 发布、归档 |
  | `link` | Windows 目录联接，零复制 | 日常（默认推荐） |
  | `none` | 只导入数据库 | 无媒体或临时排查 |

- **link 模式的代价与修复**：联接记录在 `active/media_links.json`，指向爬虫产出
  目录的**绝对路径**。爬虫目录改名 / 搬盘后联接失效（媒体 404，其余功能正常），
  跑一次 `import_site_data.py --relink` 即可重建，不需要重新导入数据库。
  导入时若源目录本身是联接（爬虫的 `package/covers` 就是），会先解析到真实目标
  再建联接，避免多层联接链。
- **不要用 `covers_dir` / `videos_dir` / `dramas_db` 覆盖读取路径**。这些配置项
  仍然有效，但会把站点重新指回外部目录，绕过快照隔离——`link` 模式已经用联接
  解决了零复制问题，没有必要再写死绝对路径。
- 点播缓存始终写本站 `active/videos/wugua`，不写联接指向的外部目录。
- 前端只用 `/api/...` 与 `/covers/...` 相对路径，不含主机名或端口。
- **备份 / 统计注意**：递归工具（`du`、robocopy、备份软件）会穿透目录联接，
  把整个媒体库重复计算甚至复制一份。统计站点自身占用时要排除联接。

## 6. 人工数据保证

`data/user/` 下的 `favorites.json` / `hidden_tags.json` / `tag_edits.json` /
`ed2k.sqlite3` 由展示站独占写入，导入器**只补缺失、不覆盖已有**。
文件损坏 / 结构不对自动当空；写入用临时文件 + `replace` 原子替换并加锁。
`ed2k.sqlite3` 内同时含 `local_file / local_match / local_drama` 三张本地媒体表。

## 7. 站点标识

展示站接受输入包里的任意 `site` 字符串；`uid` 与站点元信息随数据库一起导入。
前端展示名在 `frontend/app.js` 的站点表里维护，与本规范解耦：
未知站点按原样显示站点 ID，不阻塞列表与详情。

## 8. 变更规则

- 改 `dramas.db` schema → 提升 `schema_version`，同步 `api.py` 查询与本规范。
- **版本对齐是两边唯一的硬约定**：本站当前只接受 `schema_version = 1`。
  爬虫侧提升版本后，本站必须先升级查询代码、再导入新包；`import_site_data.py`
  遇到不认识的版本直接拒绝，不做兼容猜测。
- 本规范与爬虫仓库的 `DATA_CONTRACT.md` **各写各的读者**，只共享版本号；
  不要试图同步两份正文，也不要引入"两份内容必须一致"的文件。
- 新增人工数据文件 → 加入 `USER_FILES`，确认导入只补缺失。
- 改 uid 规则 → 属破坏性变更，人工数据需迁移，单独评估。
- 回退：把 `data/catalog/previous/` 换回 `active/`（先移走当前 `active/`）。
  操作细节与失败中间态的恢复见 [DATA_IMPORT_UPGRADE.md](../user/DATA_IMPORT_UPGRADE.md)。
