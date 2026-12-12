# 测试说明

220 个用例，全部离线运行，不依赖真实导入数据、不连网络、不碰 `data/`。

其中 23 个是「非 pytest 本体」的守卫：站点清单一致性（`test_sites.py`）、
锁文件与 pyproject 是否对得上（`test_requirements.py`）、前端脚本语法与纯函数
用例（`test_frontend_js.py`，内部调 `node`，本机没装 node 会整组跳过）。

## 怎么跑

```powershell
# 全部（带覆盖率）
.venv\Scripts\python.exe -m pytest tests/ -q --cov

# 全部
.venv\Scripts\python.exe -m pytest tests/ -q

# 单个文件
.venv\Scripts\python.exe -m pytest tests/test_ed2k.py -q

# 单个用例（-k 按名字匹配）
.venv\Scripts\python.exe -m pytest tests/ -k "blocked" -q

# 只看失败详情（-x 首个失败即停）
.venv\Scripts\python.exe -m pytest tests/ -x
```

## 隔离设计

测试能反复跑、不污染真实数据，靠三件事：

**1. 临时样本库（`conftest.py`）**

模块加载时在系统临时目录建一个 `dramas.db`，4 部剧、2 集、1 条合并记录，
覆盖了各种边界：有封面/无封面、有详情/无详情、有标签/无标签。

```python
SAMPLE_DB = _ROOT / "dramas.db"     # tempfile.mkdtemp()
atexit.register(shutil.rmtree, _ROOT, True)
```

**2. `sample_catalog` fixture**

把站点的数据库路径指到临时库，并清掉与路径/mtime 绑定的缓存：

```python
@pytest.fixture
def sample_catalog(monkeypatch):
    monkeypatch.setattr(app_config, "DB_PATH", SAMPLE_DB)
    monkeypatch.setattr(app_config, "ED2K_DB", _ROOT / "ed2k.sqlite3")
    monkeypatch.setitem(comments._COMMENT_CACHE, "token", None)
    dbmod.invalidate_tags_cache()
    dbmod.invalidate_ed2k_uid_cache()
    ...
```

> **注意 monkeypatch 的目标是 `app_config`，不是 `api`。**
> S5 拆分后 `DB_PATH` 归 `app_config` 管，`api` 模块不再持有它。
> 补丁打错地方测试会"通过"但实际连的是真实库——这是拆分后最容易踩的坑。

**3. 人工数据文件各自临时化**

收藏 / 屏蔽标签 / 标签编辑 / ED2K 库都在各测试里 `monkeypatch` 到 `tmp_path`，
没有一个用例会读写本站 `data/user/`。

## 文件清单

| 文件 | 用例 | 覆盖什么 |
|---|---|---|
| `test_ed2k.py` | 24 | ED2K 链接解析纯函数：水印剥离、集数提取、编码、标题归一化、复合标题 |
| `test_local_media.py` | 22 | 本地视频库：目录扫描 → 文件名匹配 → 播放定位；目录穿越与格式限制 |
| `test_tag_edits.py` | 20 | 标签覆盖层：存取 + API 函数级覆盖/搜索/屏蔽联动 |
| `test_match_ed2k.py` | 19 | 匹配引擎：打分/判定逻辑 + 端到端（临时 dramas.db + ed2k.sqlite3） |
| `test_ed2kdb.py` | 16 | ED2K 存储层：入库 → UPSERT/stale → 匹配列 → 列表/删除/导出 |
| `test_tag_filter.py` | 12 | `GET /api/dramas?tag=a&tag=b` 多标签交集、LIKE 转义、参数清洗、缓存失效 |
| `test_hidden_tags.py` | 12 | 屏蔽标签存取：读写、幂等、坏文件兜底、原子性、空白标签拒绝 |
| `test_favorites.py` | 12 | 收藏存取：读写、幂等、坏文件兜底、原子性、打标 |
| `test_giscus.py` | 10 | giscus 配置读取、term 规则、`comment_key` 同剧跨站归属 |
| `test_apply_delta.py` | 9 | 增量批次应用：三态合并、幂等、跳批、篡改拒绝、dry-run、基线对齐 |
| `test_xdj_config.py` | 6 | 本站数据根与媒体路径解析 |

样本全部是**合成数据**——文件名、hash、剧名都是虚构的。真实样本有版权问题，
不进仓库。

## 新增测试的约定

1. **要查库的用例**：加 `@pytest.mark.usefixtures("sample_catalog")` 或把
   `sample_catalog` 写进参数，别自己连真实库。
2. **要写人工数据的用例**：`monkeypatch.setattr(模块, "DEFAULT_PATH", tmp_path / "x.json")`。
3. **样本库不够用时**：在 `conftest.py` 的 `DRAMAS` / `EPISODES` 里加行，
   不要新建库——多个 fixture 会让"这个用例连的是哪个库"变模糊。
4. **不连网络**。需要外部数据的场景，用 `unittest.mock` 打桩。

## 覆盖缺口

诚实说明：下面这些目前**没有**测试，改动时要靠手工验证或 API 基线比对。

| 模块 | 情况 |
|---|---|
| `playback.py` | 视频 Range 流、HLS 反代、点播缓存全无覆盖——它依赖 `xdj_wugua` 与真实 CDN，离线难测 |
| `import_site_data.py` | 版本校验、SHA256 比对、原子切换、`--relink`、`--keep` 均无覆盖 |
| `sync.py` | 热同步的 SHA 比对与原子替换无覆盖（逻辑同导入器，风险更低） |
| `api.py` 的列表主路径 | 排序、`only=` 快捷筛选、关键词搜索只有部分被 `test_tag_filter` 覆盖 |
| `ed2k_routes.py` 的写端点 | 导入、绑定、删除、整批撤销无覆盖（存储层有测，路由层没有） |
| `local_media_routes.py` | 路由层无覆盖（扫描/播放逻辑在 `local_media.py`，有 22 个用例） |
| `frontend/` | 纯前端，无自动化测试 |

改这些地方时，建议配合工作区的 `capture_baseline.py` 做响应比对：
先录基线，改完 `--compare`，逐字节确认没漂。
