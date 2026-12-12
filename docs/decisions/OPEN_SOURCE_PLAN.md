# 开源发布评估与改进方案

> 目标：把 DramaDB 作为独立开源项目发布到 GitHub。
> 本文只做评估与规划，不含代码改动。
>
> 结论先说：**代码质量够（162 个测试、模块清晰、文档齐全），但"开源就绪度"
> 还差 5 个阻塞项**。其中 2 个是法律/隐私问题，必须改；3 个是"别人 clone 下来
> 跑不起来"的问题。
>
> **实施状态（2026-12-04）**：第 1 批五项**已完成**——MIT LICENSE + 数据许可声明、
> giscus 配置外置到 `data/config.toml`（默认关闭）、README 第一屏重写并补截图、
> 硬编码路径清空、依赖精简到 3 个必需 + `dev` extras。第 2、3 批未开工。

---

## 1. 现状体检

### 1.1 已经很好的部分

| 项 | 现状 |
|---|---|
| 测试 | **162 个用例，全部离线**，5 秒跑完，覆盖数据层/API/前端逻辑边界 |
| 模块拆分 | 装配层 / 数据层 / 播放 / ED2K / 人工数据分层清楚，无循环依赖 |
| 文档 | 7 份，覆盖使用者、开发者、数据契约、导入升级、增量同步、打包 |
| 示例数据 | `demo_package/` 已提交（463 KB），40 部剧全部虚构、脱敏 |
| 提交历史 | 23 个提交，**无大文件**（>500 KB 的一个都没有），无密钥泄露 |
| 代码规模 | 4,709 行 Python + 2,617 行前端，单人可通读 |
| 依赖 | 少而主流（FastAPI / uvicorn / pydantic），无冷门包 |

这个底子比大多数个人开源项目好——**问题不在代码，在"包装"**。

### 1.2 缺什么

| 类别 | 缺 |
|---|---|
| 法律 | **LICENSE**、数据许可声明 |
| 治理 | CONTRIBUTING、CODE_OF_CONDUCT、SECURITY |
| 工程 | CI、`.gitattributes`、CHANGELOG、Issue/PR 模板、版本标签 |
| 上手 | README 第一屏、截图、一键跑起来 |
| 可移植 | 硬编码路径、giscus 写死作者仓库、多余依赖 |

---

## 2. P0：五个阻塞项（不改不建议开源）

### 2.1 没有 LICENSE —— 法律上别人不能用

**现状**：仓库根目录无 `LICENSE`。

**后果**：没有许可证的公开仓库，默认是"保留所有权利"。别人**不能合法地**
clone 后修改、分发、甚至在公司内部使用。这不是"不够友好"，是法律上不成立。

**建议**（三选一，见第 9 节决策）：

| 许可证 | 适合 | 代价 |
|---|---|---|
| **MIT** | 想让人随便用、随便改 | 别人可以拿去商用、闭源，你无法阻止 |
| **Apache-2.0** | 同上，但带专利授权条款 | 文件长，需要在每个文件加声明（可选） |
| **AGPL-3.0** | 不想被白嫖：别人改了必须开源 | 部分公司禁止使用 AGPL 依赖 |

**数据要单独声明**：`demo_package/` 是数据不是代码，代码许可证不自动覆盖它。
建议在 `demo_package/README.md` 里加一句"本目录数据为虚构演示数据，随项目
以相同许可证提供"或单独标 CC0/CC BY 4.0。

### 2.2 giscus 评论区写死了你的 GitHub 仓库

**现状**：`app_config.py` 里

```
GISCUS_REPO = "kingatnextdoor/comments"
GISCUS_REPO_ID = "R_kgDOVdKt0Q"
GISCUS_CATEGORY_ID = "DIC_kwDOVdKt0c4DKAfg"
```

**后果**（两个，都很实际）：

1. **任何人 clone 部署后，评论都会发到你的仓库**。你的 Discussions 会被陌生人
   灌内容，你还得去清理。
2. **你的 GitHub 账号直接暴露在源码里**，任何人 `grep` 一下就知道。

**改法**：把 `GISCUS_*` 从模块常量改为从 `data/config.toml` 的 `[giscus]` 段
或环境变量读取，**默认留空 = 关闭评论区**。`giscus.py` 里"三项缺一就返回
None、前端不加载"的逻辑已经写好了，只需要把配置来源换掉。

改完后 `config.example.toml` 里加一段注释说明怎么配（用户自己建一个
Discussions 仓库，填自己的 id）。

### 2.3 README 第一屏假设读者有爬虫项目

**现状**：README 开头是

> 没有爬虫项目的开发者请先看 DEVELOPER_GUIDE.md（自带示例包）。

**后果**：开源读者 95% 没有你的爬虫项目。第一屏就告诉他"你得先有个别的东西"，
大部分人直接关页面。

**现在的 README 是"内部开发者文档"，需要变成"项目主页"**。建议结构：

```
# DramaDB
一句话定位（自托管的短剧资料浏览器，只读 API + 单页前端）

[截图：首页 + 详情页 + ED2K 面板]

## 它能做什么
5~6 条功能（筛选/标签/收藏/ED2K/本地播放/评论）

## 30 秒跑起来
git clone → 建 venv → pip install -e . → 导入 demo_package → 起服务
（全部用相对路径，不出现 D:\wkbd）

## 数据从哪来
一句话 + 指向 DATA_CONTRACT.md；强调"项目本身不含任何抓取内容"

## 架构
一张模块图（现在 README 里那张可以复用）

## 文档
指向 7 份文档

## 合规与免责
爬虫数据由使用者自行负责；示例数据全部虚构

## License
```

**关键是加截图**。现在 README 195 行全是文字和表格，开源项目没有截图基本没人看。

### 2.4 安装命令写死了你的本机路径

**现状**：

| 位置 | 内容 |
|---|---|
| README 快速开始 | `cd D:\wkbd\DramaDB` |
| README 快速开始 | `pip install -e D:/wkbd/xdj_wugua` |
| `pyproject.toml` | `wugua = ["xdj-wugua @ file:///D:/wkbd/xdj_wugua"]` |

**后果**：

- 别人照抄 `cd D:\wkbd\DramaDB` 直接失败（路径不存在）
- `pip install -e .[wugua]` 会报 `file:///D:/wkbd/xdj_wugua` 找不到
- `xdj_wugua` 是你另一个私有包，开源后它不存在，这条 extras 就是死链

**改法**：

1. README 全部改成相对路径（`cd DramaDB`），安装用 `pip install -e .`
2. `pyproject.toml` 的 `wugua` extras **删掉**，改成文档里一句话：
   "在线点播需要额外的协议层包（未随本项目发布），缺失时该功能返回 503，
   其余功能不受影响"
3. 把"可选依赖缺失也能跑"这件事在 README 里明确写出来——这是设计优点，
   现在藏在 DEVELOPER_GUIDE 里

### 2.5 依赖列表与实际使用不符

**现状**：`pyproject.toml` 的必需依赖有 8 个，其中 3 个**源码里一次都没引用**：

| 包 | 体积 | 实际用途 |
|---|---|---|
| `imageio-ffmpeg` | **101 MB**（自带 ffmpeg.exe） | 只有在线点播的转码用，走外部包 |
| `cryptography` | 12 MB | 同上（分片解密） |
| `requests` | 1 MB | 同上 |

**后果**：`pip install -e .` 会多下 114 MB，且让人误以为这是必需功能。开源项目
的依赖列表是"承诺"，写了就要能解释。

**改法**：必需依赖只留

```
fastapi, uvicorn, pydantic
```

`pytest` / `pytest-asyncio` 移到 `[project.optional-dependencies] dev`。
`uvicorn` 也不用 `[standard]`（websockets/watchfiles/httptools 都用不上，
基础版 h11 足够）——这一点在打包示例版时已经验证过。

---

## 3. P1：决定"像不像正经项目"的八项

### 3.1 CI（最该补的一项）

162 个测试现在只能手动跑。建议 GitHub Actions 两个 job：

| job | 内容 |
|---|---|
| `test` | 矩阵 `ubuntu-latest` × `windows-latest`，Python 3.13，`pytest -q` |
| `smoke` | Windows：导入 `demo_package` → 起服务 → `curl /api/stats` 断言 40 部剧 → 退出 |

**好消息**：我确认过测试**不依赖 Windows**（没有 junction/mklink/taskkill 的
断言，之前 grep 到的 `.bat` 是 `batches()` 方法的误匹配）。所以 Linux 上能跑。

`smoke` job 尤其有价值——它验证的是"别人 clone 下来到底能不能用"，比单元测试
更接近开源用户的真实路径。

### 3.2 `.gitattributes`

**这一项不做会出真 bug**：`start_site.bat` 必须保持 CRLF。如果贡献者在 Linux/macOS
上提交，Git 可能把行尾转成 LF，Windows 用户 clone 后 cmd 解析 `.bat` 会出错
（脚本自己的注释里已经警告过这个坑）。

建议规则：

```
* text=auto eol=lf
*.bat text eol=crlf
*.cmd text eol=crlf
*.db binary
*.sqlite3 binary
*.png binary
*.ico binary
*.svg text eol=lf
```

### 3.3 三份社区文件

| 文件 | 内容要点 |
|---|---|
| `CONTRIBUTING.md` | 怎么跑测试、代码风格、PR 要求、提交信息格式、**不要提交真实密钥与真实剧库** |
| `SECURITY.md` | 漏洞怎么私密上报；明确"本项目不处理用户数据、不联网（除 giscus）" |
| `CODE_OF_CONDUCT.md` | 直接用 Contributor Covenant 2.1 中文版即可，别自己写 |

### 3.4 Issue / PR 模板

`.github/ISSUE_TEMPLATE/bug_report.yml`（要问：系统版本、Python 版本、是否用
demo 数据、报错截图）、`feature_request.yml`、`PULL_REQUEST_TEMPLATE.md`。

模板里加一条"请勿粘贴真实剧库内容或密钥"——这个项目天然容易让人贴数据。

### 3.5 CHANGELOG 与版本标签

- `CHANGELOG.md`（Keep a Changelog 格式），把已有 23 个提交归纳成 `0.1.0`
- `git tag v0.1.0`，GitHub Release 对应
- `pyproject.toml` 的 `version` 与 tag 保持一致

### 3.6 README 截图

至少三张：首页列表、详情页、ED2K 管理面板。存 `docs/screenshots/`（或
`assets/`），README 里引用。

有条件的话录一段 10 秒 GIF：点标签 → 筛选 → 开详情 → 收藏。这比十行文字有效。

### 3.7 数据合规声明（这个项目特别需要）

DramaDB 是爬虫项目的**下游**。开源展示站本身风险低（不含内容、只读、示例数据
虚构），但必须在 README 里写清楚三件事：

1. **本项目不包含任何抓取内容**，只提供展示与检索能力
2. **示例数据 `demo_package/` 全部虚构**，与任何真实站点无关
3. **数据来源由使用者自行负责**，请遵守目标站点条款与当地法律

**关于爬虫项目是否一起开源**：建议**不要**。展示站是"浏览器"，爬虫是"采集器"，
后者的法律风险高一个量级，而且会把整个仓库的定位从"工具"变成"内容获取方案"。
如果一定要开源爬虫，至少单独建仓库、单独声明、不互相引用。

### 3.8 平台支持声明

现状是 Windows 优先（`mklink` / `robocopy` / `taskkill` / `.bat`），但核心 Python
有 fallback（`shutil.copytree`、`os.path.isjunction` 有 hasattr 保护）。

建议 README 明确写：

> Windows 10+ 为主要支持平台。Linux / macOS 下核心功能（API、前端、导入）
> 可用，但目录联接与启动脚本未做适配。

不要假装跨平台——说清楚比让 Linux 用户踩坑好。

---

## 4. P2：加分项（有余力再做）

| 项 | 价值 | 成本 |
|---|---|---|
| 英文 README（或双语摘要） | 扩大受众 | 中（正文可保留中文，加英文 TL;DR） |
| Docker 镜像 | NAS/服务器部署友好 | 中（只读 API + 挂载 data，很干净） |
| Release 附示例版 zip | **普通用户零安装**，直接下载就能用 | 低（已做好，14.5 MB） |
| Dependabot | 依赖安全更新 | 低（一个 yml） |
| ruff / black + pre-commit | 统一风格，减少无意义 diff | 低（一次格式化会改动很多行） |
| pytest-cov | 知道哪里没测 | 低 |
| GitHub Pages 展示页 | 放截图 + 功能说明 | 低（纯静态） |
| 项目 logo | 视觉识别 | 低（`tools/make_favicon.py` 已有图标处理逻辑，可复用） |

**最划算的是 Release 附示例版 zip**：你已经有一个 14.5 MB、双击即用的包，
把它作为 GitHub Release 的资产，等于同时服务两类用户——开发者 clone 源码，
普通用户下 zip。这一条能显著提高项目的"完成度感知"。

---

## 5. 开源前的安全扫描（必做，半小时）

虽然我已经查过历史是干净的，正式公开前还是走一遍：

| 检查 | 方法 | 我的预检结果 |
|---|---|---|
| 历史里有没有 `config.toml` | `git log --all --name-only \| sort -u` | **无** |
| 历史里有没有 `.venv` / `data/` | 同上 | **无** |
| 历史里有没有大文件 | `git rev-list --objects --all` 排序 | **无 >500 KB** |
| 代码里有没有密钥 | `gitleaks detect` 或 grep `wugua_key\|token\|password` | 仅 `config.example.toml` 的注释占位 |
| 示例数据有没有真实站名 | 搜 7 个真实站名 | **无**（`demo_package` 全是虚构站） |
| giscus 仓库 id | 人工确认 | **有**（2.2 节，要改成可配置） |
| 注释里的私人路径 | grep `D:/wkbd`、`C:/Users` | `pyproject.toml` 与 README 各一处（2.4 节） |

建议用 `gitleaks`（一条命令扫全历史），比手工 grep 可靠。

---

## 6. 仓库设置

| 项 | 建议 |
|---|---|
| About | `自托管的短剧资料浏览器：FastAPI + SQLite + 原生前端，只读 API，支持标签筛选/收藏/ED2K` |
| Topics | `fastapi` `sqlite` `self-hosted` `short-drama` `pydantic` `vanilla-js` `chinese` |
| 分支保护 | `main` 要求 PR + CI 通过（自己一个人开发时可先只要求 CI） |
| Discussions | 可选；如果保留 giscus，建议关掉 Discussions 避免两套评论 |
| Release | `v0.1.0`，附示例版 zip + CHANGELOG 摘要 |

**项目名**：我搜了一下，GitHub 上的短剧类开源项目（dramai、short-drama、火宝短剧等）
都是"AI 生成短剧"方向，没有叫 DramaDB 的，重名风险低。如果只做应用不发 PyPI，
`dramadb` 这个包名不用纠结。

---

## 7. 执行顺序（建议分三批）

### 第 1 批：开源前必须（1~2 天）

1. 加 `LICENSE`
2. 把 giscus 配置从常量改成 `config.toml` / 环境变量，默认关闭
3. 重写 README 第一屏 + 加截图
4. 清掉硬编码路径（README、pyproject 的 `file://` extras）
5. 精简依赖到 3 个必需 + 1 个 dev extras

做完这五条，项目**可以公开了**。

### 第 2 批：首次发布（1 天）

6. CI（test 矩阵 + smoke）
7. `.gitattributes`
8. CONTRIBUTING / SECURITY / CODE_OF_CONDUCT
9. Issue/PR 模板
10. CHANGELOG + `v0.1.0` tag + Release（附示例版 zip）

### 第 3 批：运营（按需）

11. 英文 README
12. Docker
13. ruff/black + pre-commit
14. Dependabot、覆盖率

---

## 8. 一个容易被忽略的点：文档的"入口拥堵"

现在仓库根目录有 **8 份 Markdown**：

```
README.md  DEVELOPER_GUIDE.md  DATA_CONTRACT.md  DATA_IMPORT_UPGRADE.md
DELTA_SYNC_PLAN.md  PACKAGING_PLAN.md  CRAWLER_DATA_FILES.md  使用指南.md
```

对内部开发这没问题（各写各的读者）。但开源后，新人点进仓库看到 8 个 md 会懵。

建议：根目录只留 `README.md` + `使用指南.md`（面向普通用户），其余移到
`docs/` 目录，README 里给一张索引表。这纯粹是信息架构调整，不改内容。

---

## 9. 需要你定的四件事

1. **LICENSE 选哪个**
   - MIT：最省事，别人能商用闭源
   - Apache-2.0：同上 + 专利条款，企业更愿意用
   - AGPL-3.0：防白嫖，但部分公司禁用
   —— 我的建议：如果只是"想让人用"，MIT；如果担心被拿去搭商业站点，AGPL-3.0。

2. **爬虫项目是否一起开源**
   —— 建议不开。展示站是工具，爬虫是采集器，法律风险不在一个量级。

3. **是否接受"Windows 优先"**
   —— 建议接受并写清楚，不要为了"看起来跨平台"去补 Linux 的启动脚本。

4. **是否做英文 README**
   —— 建议做一段英文 TL;DR 放在最前面，正文保留中文。短剧这个题材的受众
   主要在中文社区，全英文收益有限。

定了之后我按第 7 批的顺序动手，第 1 批那五条我可以一次做完。
