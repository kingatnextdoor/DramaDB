# 爬虫需提供给展示站的数据文件清单

> 本清单描述「爬虫产出什么、展示站消费什么」。
> 爬虫的标准产出是一个**输入包目录** `output/package/`；展示站导入成自己的
> 版本化快照，运行时不读爬虫工作区（link 模式下媒体联接除外）。
> 展示站不修改输入包；爬虫也无需为展示站改动代码。
> 数据格式细节见 [DATA_CONTRACT.md](../developer/DATA_CONTRACT.md)。

## 1. 总览

爬虫产出（`merge.py` 自动生成）：

```
output/package/
  dramas.db           必需  统一剧库（SQLite，schema v1）
  manifest.json       必需  schema 版本 / 行数 / SHA256 / 构建时间
  covers/             可选  封面，目录联接 -> ../../covers
  videos/wugua/       可选  试看集，目录联接 -> ../../videos/wugua
```

展示站侧动作：

| 项 | 必需性 | 展示站怎么用 |
|---|---|---|
| `dramas.db` | **必需** | 导入时复制进快照，之后只读本站副本 |
| `manifest.json` | **必需** | 导入前校验版本与 SHA256，不匹配拒绝导入 |
| `covers/` | 可选 | 导入时建目录联接指向同一批文件；缺失则封面走 `cover_url` |
| `videos/wugua/` | 可选 | 同上；缺失则只能在线点播，不能本地秒开 |

**最小可运行集**：只有 `dramas.db` 也能跑（无封面、无视频）。
**推荐**：跑完整 `merge.py`，四个产出齐全。

> **人工数据不在这里**。收藏 / 屏蔽标签 / 标签编辑 / ED2K 链接库已归展示站
> `data/user/` 独占维护，爬虫不再持有、不再产出。只有迁移站点到新机器时，
> 才需要临时把这些文件放进输入包根目录让导入器补齐（见第 2 节末尾）。

## 2. 文件契约

### `dramas.db`

- SQLite 数据库，schema 版本 1；若含 `schema_version` 表则读取其 `version`。
- 必需表：`dramas`、`episodes`、`related`、`merge_log`。
- 关键列：
  - `dramas`：`uid / site / title / url / description / category / tags /
    cover_local / cover_url / views_text / views_count / score_text / badge /
    episode_count / episode_count_text / author / publish_time / language /
    update_status_text / has_detail / site_extras`
  - `episodes`：`uid / seq / label / title / src / duration_text / duration_seconds / video_id`
  - `related`：`src_uid / dst_uid / seq / title / url`
- `uid = "{site}:{site_drama_id}"`，是人工数据的关联键，**必须稳定**。
  改 uid 规则属破坏性变更，展示站的收藏与 ED2K 绑定会全部失联。
- `tags` 为 JSON 数组文本；`site_extras` 为 JSON 对象；
  `has_detail=0` 表示只有列表数据。
- 爬虫仍在写 `channels` 列和 `drama_channels` 表，但展示站**不读**（取值恒为
  `'[]'`、表恒为空）。留着不影响使用，展示站只是忽略它们。
- 爬虫写入用 `.tmp` + `os.replace` 原子替换，读方不会看到半成品或空库。

### `manifest.json`

- 爬虫在 `merge.py` 末尾写入，声明这份数据是什么：

```json
{
  "schema_version": "1",
  "built_at": "2026-12-03T09:12:00+08:00",
  "db_sha256": "<64 位十六进制>",
  "counts": {"dramas": 0, "episodes": 0, "related": 0, "merge_log": 0},
  "tables": ["dramas", "episodes", "related", "merge_log"]
}
```

- 展示站导入前会比对 `schema_version` 与 `db_sha256`，不一致**直接拒绝导入**
  （防止导入了写了一半的库，或被改写的库）。
- 展示站导入后会在自己的 `active/` 里生成一份**内容不同**的 manifest（多了
  `imported_at`、`media_mode`），记录这次导入做了什么。

### `covers/`

- 封面目录；`dramas.cover_local` 形如 `covers/huangguoai/13770.jpg`，
  相对输入包根。
- 在 `package/` 里它是**目录联接**，指向爬虫数据根的 `covers/`（媒体原件所在）。
  这样输入包本身不复制一份 1.6GB 的封面。
- 展示站导入时（`--media-mode link`）再建一层联接指向真实目录，
  最终 `active/covers` 与爬虫 `covers/` 是同一批文件，磁盘不翻倍。
- 站点只读这些文件，不会写入。

### `videos/wugua/`

- 试看集目录，命名规则：
  - `videos/wugua/{bundle_id 前 8 位}/{seq:02d}.mp4`
  - 或旧格式 `.ts`，时长元数据为同目录 `{seq:02d}.json` 的 `duration` 字段。
- 同样是目录联接，指向爬虫数据根的 `videos/wugua/`。
- 点播缓存始终写入展示站 `data/catalog/active/videos/wugua/`，
  不写回联接指向的爬虫目录。

### 迁移时临时提供的人工数据（可选）

换机器或重建站点时，可以把下列文件放进输入包**根目录**（不是 `covers/` 里），
导入器会补齐到展示站 `data/user/`——**已存在的文件绝不覆盖**：

| 文件 | 格式 |
|---|---|
| `favorites.json` | `{"<uid>": "<东八区 ISO 时间>"}` |
| `hidden_tags.json` | `{"<标签名>": "<东八区 ISO 时间>"}` |
| `tag_edits.json` | `{"<uid>": ["<标签1>", "<标签2>"]}`，整份覆盖语义 |
| `ed2k.sqlite3` | SQLite；链接库表 `ed2k_batch`/`ed2k_link`，本地媒体表 `local_config`/`local_file`/`local_match`/`local_drama` |
| `ss.txt` | ED2K 清单文本，需再手工运行展示站的 `import_ed2k.py` |

日常不需要提供这些——它们已经由展示站独占维护。

## 3. 不需要提供的数据

展示站**不读取**以下文件，爬虫无需为它们做任何准备：

- 爬虫 raw 产物：`*.jsonl`、`*_state.json`、`*_keys.json`、日志。
- 爬虫的 `config.toml`（`wugua_key` / `wugua_clash`）：展示站有自己的
  `data/config.toml`，两边各管各的密钥。
- `covers/`、`videos/` 的**副本**：通过目录联接共享同一批文件，不做复制。

## 4. 交付检查清单

爬虫侧跑完 `merge.py` 后，按顺序确认：

1. `check_package.py` 自检通过（表/列/uid/JSON/校验和/媒体联接）。
2. `package/dramas.db` 能被 sqlite3 打开，四张必需表存在。
3. `package/manifest.json` 的 `db_sha256` 与剧库实测一致。
4. `package/covers`、`package/videos/wugua` 联接有效（能读到文件）。

展示站侧导入：

```powershell
.venv\Scripts\python.exe import_site_data.py --source <爬虫目录>\output\package --media-mode link
start_site.bat
```

验证：`/api/stats` 的 `dramas_total` 与 manifest 的 `counts.dramas` 一致，
任意 `/covers/...` 返回 200。媒体 404 时跑 `--relink` 修复。
