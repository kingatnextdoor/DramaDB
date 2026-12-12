# 演示数据包（demo_package）

这是一份**可以直接用来演示/开发**的剧库数据包：版式、筛选手感、数据密度都
和真实站一致，但**没有任何一条内容来自真实库**。

## 它从哪来

由 `tools/export_demo_package.py` 从真实剧库抽样生成。抽样只看**结构完整度**
（有详情、有封面、有分集），然后整份重写文案：

| 保留（真实库的统计特征） | 重写（全部虚构） |
|---|---|
| 站点数量、各站占比 | 站点名（星河/橘子/青山/长风/云朵/灯花/南枝） |
| 每部剧的集数、单集时长 | 剧名、简介、标签、作者、角标 |
| 播放量、评分、发布时间 | 来源 URL、封面图（生成的 SVG） |
| 推荐位数量与指向关系 | ED2K 文件名、hash、链接 |
| 表结构与行数关系 | 每集标题、video_id、播放地址（已清空） |

## 包里有什么

- `dramas.db` — 40 部剧 / 1055 集 / 120 条推荐位
- `ed2k.sqlite3` — 27 条链接（已绑定 12 部剧，另有未入库、已忽略各 1 条）
- `covers/sample/*.svg` — 每部剧一张生成的占位封面（纯文本，可入库）
- `favorites.json` / `hidden_tags.json` / `tag_edits.json` — 预置的收藏、屏蔽标签、标签修改各一份

## 怎么用

```powershell
cd DramaDB
.venv\Scripts\python.exe import_site_data.py --source demo_package --media-mode copy
start_site.bat
```

导入到临时目录试玩（不碰现有数据）：

```powershell
$env:XDJ_SITE_DATA_DIR = "D:\tmp\demo_data"
.venv\Scripts\python.exe import_site_data.py --source demo_package --media-mode copy
.venv\Scripts\python.exe api.py --port 8099
```

## 演示时可以试这些

| 想演示 | 怎么做 |
|---|---|
| 站点筛选 | 顶栏 7 个虚构站，条数各不相同（最多 9 部） |
| 标签交集 | 同时点「都市」「甜宠」，结果变少（多标签取交集） |
| 快捷筛选 | 「★ 收藏」3 部；「ED2K」12 部；「新上架」看 30 天内；「有封面」「有详情」全都有 |
| 排序 | 集数排序能看出长短剧差距（6 集到 90 多集） |
| 详情页 | 每部剧都有简介、分集、猜你喜欢、ED2K 资源 |
| 标签编辑 | 《先婚后爱》带「人工校对」标签，标着「已人工编辑」 |
| 屏蔽标签 | 「复仇」已被屏蔽：列表从 40 部变成 37 部，搜索也搜不到那 3 部 |

## 注意

- 演示包**不含**视频文件，分集点不动是正常的（`--media-mode copy` 只拷封面）
- 不含 wugua 密钥，在线点播不可用，这是预期行为
- 重新生成会覆盖 `dramas.db`、`covers/sample/`、`ed2k.sqlite3` 和三个 JSON

## 许可

本目录是**虚构的演示数据**，不含任何真实站点的内容、链接或图片，随项目以
[MIT 许可证](../LICENSE)提供，可自由复制、修改、再分发。
