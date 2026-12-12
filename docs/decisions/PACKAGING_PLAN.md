# 开箱即用示例版打包方案

> 目标：给**不懂编程的普通用户**一个 Windows 压缩包，解压双击就能看，只带
> 40 部虚构示例剧，不接真实数据、不需要装 Python。
>
> 状态：**已实现**。构建脚本 `tools/build_demo_release.py`，产物
> `_build/DramaDB-v0.1.0-win64.zip`。本文保留方案论证与实施记录。

---

## 1. 先说结论

| 项 | 结论 |
|---|---|
| 推荐方案 | **官方 embeddable Python + 预置 data/ + 启动脚本** |
| 包体积 | 实测解压后 **32.3 MB**，zip **14.5 MB** |
| 用户操作 | 解压 → 双击「启动.bat」→ 浏览器自动打开 |
| 关键取舍 | **不带在线点播**（省 113 MB，示例数据本来也没有视频） |
| 必须改的现有行为 | `start_site.bat` 现在会 taskkill 占用 8098 的进程，对普通用户太危险 |

---

## 2. 先算清楚体积（实测）

### 2.1 项目里什么是必需的

| 部分 | 体积 | 进包 |
|---|---|---|
| 源码（20 个 .py） | 220 KB | ✅ |
| `frontend/` | 532 KB | ✅（其中 `vendor/hls.min.js` 408 KB 可选删） |
| 预置示例数据（导入后） | **338 KB** / 46 个文件 | ✅ |
| `demo_package/` | 463 KB | ❌ 已导入 data/，不用带 |
| `tests/` | 600 KB | ❌ |
| `tools/` | 72 KB | ❌ |
| `.venv/` | 172 MB | ❌ 绝对不能带（见 6.2） |
| `data/`（当前真实数据） | 365 MB | ❌ 换成示例数据 |

### 2.2 运行必需的依赖（实测目录大小）

| 包 | 体积 | 为什么需要 |
|---|---|---|
| `pydantic_core` | 6.0 MB | FastAPI 的 C 扩展 |
| `pydantic` | 4.4 MB | 请求模型 |
| `anyio` | 2.3 MB | starlette 的异步抽象 |
| `fastapi` | 1.9 MB | 框架 |
| `click` | 1.1 MB | uvicorn 的命令行 |
| `uvicorn` | 896 KB | ASGI 服务器 |
| `starlette` | 870 KB | FastAPI 底座 |
| `opentelemetry-api` | 563 KB | fastapi 0.165 的新依赖 |
| `h11` | 247 KB | uvicorn 的 HTTP 解析 |
| `colorama` | 208 KB | Windows 彩色输出 |
| 其余零碎（typing_extensions 等） | 约 340 KB | |
| **合计** | **约 19 MB** | |

### 2.3 可以完全砍掉的依赖（关键）

| 包 | 体积 | 现状 |
|---|---|---|
| `imageio_ffmpeg` | **101 MB** | 自带 ffmpeg.exe，**项目源码零引用** |
| `cryptography` | **12 MB** | **项目源码零引用**（点播协议层才用） |
| `requests` / `PyYAML` / `websockets` / `watchfiles` / `httptools` | 约 6 MB | 源码零引用，是 `uvicorn[standard]` 的附加件 |
| `pytest` / `pygments` / `pip` | 约 24 MB | 开发与安装工具，运行不需要 |

我逐个 grep 过 `--include="*.py"`，`cryptography`、`imageio_ffmpeg`、`requests`
在本项目里**一次都没出现**。它们只服务于在线点播（走外部包 `xdj_wugua`，
而且是惰性导入）。

**示例数据没有视频**（`demo_package` 的 `episodes.src` / `video_id` 全为空），
详情页分集全是灰色不可点，点播链路根本不会触发。所以：

> 砍掉点播 = 省 **113 MB**，功能上零损失。

### 2.4 Python 运行时

用官方 **Windows embeddable package (64-bit)**，不装完整 Python：

| | 大小 |
|---|---|
| zip | 约 12 MB |
| 解压后 | 约 28 MB（`python.exe` + `python3xx.dll` + 标准库 zip + VC 运行库） |

### 2.5 最终体积（实测）

| | 解压后 | zip |
|---|---|---|
| Python 运行时（3.13.14 embeddable） | 约 23 MB | 11 MB |
| 依赖（14 个 wheel） | 约 8 MB | 3.4 MB |
| 源码 + 前端 | 0.75 MB | 0.25 MB |
| 示例数据 | 0.34 MB | 0.25 MB |
| **合计** | **32.3 MB / 578 个文件** | **14.5 MB** |

比方案阶段的估算（48 MB / 22 MB）小不少，原因是 embeddable 包解压后只有
约 23 MB（估算按 28 MB），且 wheel 解压后也比预估紧凑。

对比一下：如果保留点播，解压后约 145 MB、zip 约 110 MB（ffmpeg.exe 压不动）。
**这是本方案最大的一个决定，见第 7 节。**

---

## 3. 四个可选方案

| | **A. embeddable Python**（推荐） | B. PyInstaller 目录版 | C. PyInstaller 单文件 | D. 纯静态 + SQLite WASM |
|---|---|---|---|---|
| 用户看到 | 文件夹 + `启动.bat` | 文件夹 + `DramaDB.exe` | 一个 `DramaDB.exe` | 一个 `index.html` |
| zip 体积 | ~22 MB | ~30 MB | ~28 MB | ~3 MB |
| 解压后 | ~48 MB | ~60 MB | 运行时解压到临时目录 | ~5 MB |
| 启动耗时 | 1~2 秒 | 1~2 秒 | 5~15 秒 | 即时 |
| 杀软误报 | **低**（官方签名的 python.exe） | 中（PyInstaller bootloader 常被误报） | **高** | 无 |
| 构建复杂度 | 中（要改 `._pth`、`pip --target`） | 低 | 低 | **高** |
| 代码改动 | 只改启动脚本 | 无 | 无 | **要重写整个后端** |
| 可调试性 | 好（能看到 Python 报错） | 差（打包后难查） | 差 | 中 |

### 为什么不推荐 B/C

PyInstaller 的 bootloader 是自解压式可执行文件，**国内杀软误报率很高**，普通
用户看到"已阻止此威胁"就直接放弃了。而且它把 Python 打进去了，体积反而比
embeddable 大，还丢失了可调试性。

如果一定要"双击 exe"的体验，B 比 C 好（C 每次启动都要解压到 `%TEMP%`，
慢且占空间）。

### 为什么不推荐 D

纯静态方案（把 40 部剧导成 JSON，前端用 sql.js 查）确实能做到 3 MB、零后端。
但代价是**要把 `api.py` 的筛选/排序/标签/收藏/ED2K 逻辑用 JS 重写一遍**，
从此两套代码分叉，示例版和正式版功能会越差越远。40 部剧的示例不值得这个代价。

除非目标是"1 MB 以内的网页 demo"，否则不做。

---

## 4. 推荐方案的包结构

```
DramaDB-v0.1.0-win64/
  python/                       # 官方 embeddable 解压 + 依赖
    python.exe
    python314.dll
    python314.zip               # 标准库
    python314._pth              # 改过：加入 Lib\site-packages
    Lib/site-packages/          # pip --target 装进来的必需依赖
  app/                          # 项目源码
    api.py  db.py  playback.py  ...
    frontend/                   # 整目录照搬：favicon/、vendor/hls.min.js 都在子目录里
    data/                       # 预置示例数据（338 KB）
      catalog/active/
        dramas.db
        manifest.json
        covers/sample/*.svg
      user/
        favorites.json  hidden_tags.json  tag_edits.json  ed2k.sqlite3
  启动.bat                       # 用户唯一要点的东西
  使用说明.txt                    # 纯文本，双击能看
  LICENSE.txt                   # MIT 要求随分发附带许可声明
```

**为什么把 python 和 app 分开**：`app/` 就是仓库的镜像，将来更新代码只需替换
这个目录，`python/` 不用动。启动脚本里 `cd app` 再调 `..\python\python.exe api.py`。

**复制 frontend 要整目录**：只拷顶层文件会漏掉 `favicon/` 与 `vendor/` 两个子目录，
前者让 `/favicon.ico` 直接 500、index.html 四条 icon link 全 404。`verify()` 把
`frontend/favicon/favicon.ico`、`frontend/vendor/hls.min.js`、`LICENSE.txt` 列为
必需项，漏了在构建阶段就报错。

### 4.1 预置 data 还是首次导入

| | 预置（推荐） | 首次启动自动导入 |
|---|---|---|
| 启动速度 | 1~2 秒 | 首次 5~10 秒 |
| 实现 | 构建时跑一次 `import_site_data.py` | 要加启动逻辑 |
| 风险 | 无 | 导入失败用户看不懂 |

预置更简单可靠。构建时用 `XDJ_SITE_DATA_DIR` 指向临时目录导入一份，再把
整个 `data/` 拷进包里（实测 338 KB）。

要注意：**`media_mode` 必须用 `copy`**。`link` 会生成指向构建机路径的目录联接，
到用户机器上全是 404。

---

## 5. 用户看到什么

### 5.1 三步

1. 解压到任意文件夹（**不能是 `C:\Program Files`**，那里没有写权限）
2. 双击 `启动.bat`
3. 浏览器自动打开 `http://127.0.0.1:8098/`

关掉黑色窗口 = 停止服务。

### 5.2 启动脚本要处理的四件事

| 场景 | 现在的 `start_site.bat` | 示例版应该改成 |
|---|---|---|
| 端口已被占用 | `taskkill /F` **杀掉占用进程** | 先探测：是本程序就提示"已在运行"并开浏览器；不是就换 8099/8100 |
| 浏览器 | 不自动打开 | 启动后 `start "" http://127.0.0.1:8098/` |
| 首次启动 | 无提示 | 显示"正在启动，请稍候…" |
| 关闭窗口 | 直接停 | 停之前不用清理（数据都在磁盘） |

**`taskkill` 必须改**。普通用户电脑上 8098 可能被别的东西占着，直接杀掉是
不可接受的行为。

### 5.3 要不要隐藏黑窗口

| 方式 | 体验 | 代价 |
|---|---|---|
| 保留控制台（推荐） | 能看到"服务已启动"和报错 | 有点吓人，但可解释 |
| `pythonw.exe` 无窗口 | 像原生应用 | 用户不知道怎么停，要额外做「停止.bat」或托盘 |
| 自写 launcher.exe | 最像应用 | 要写代码、要签名，收益不大 |

建议保留控制台，但把窗口标题改成 `DramaDB 示例版 - 关闭此窗口即停止`，并在
脚本里 `echo` 一行大字提示。**报错能看见**对普通用户其实更重要——否则出问题
只会看到"网页打不开"。

---

## 6. 必须注意的五个坑

### 6.1 Python 版本必须三处一致（最容易翻车）

`pydantic_core` 是 C 扩展，文件名带 `cp314-win_amd64.pyd` 这种标签。如果：

- embeddable 是 3.13
- 但依赖是用本机 3.14 的 `.venv` 装的

→ 到用户机器上直接 `ImportError: DLL load failed`。

**正确做法**：把 embeddable 解压出来，用它自己的 `python.exe` 装依赖
（`get-pip.py` 或 `ensurepip`），装到它自己的 `Lib\site-packages`。构建环境
就是运行环境，天然一致。

另外 `pyproject.toml` 写的是 `requires-python = ">=3.13"`，但本机 `.venv`
是 **3.14.10**。建议固定用 **3.13.x** 构建（生态更成熟，3.14 太新），
并同步把 `pyproject.toml` 的 `requires-python` 改成 `>=3.13,<3.15` 之类，
避免以后又漂移。

### 6.2 `.venv` 绝对不能打包

venv 里的 `python.exe` 指向构建机的基础安装，`pyvenv.cfg` 和 `Scripts\*.exe`
里的路径全是绝对路径。拷到别人机器上必炸。

### 6.3 不能带真实的 `data/config.toml`

当前 `data/config.toml` 里有**真实的 wugua_key**（Supabase JWT）和一条指向
爬虫库的 `dramas_db`。这两样都不能进包：

- wugua_key 是密钥，泄露等于送人
- `dramas_db` 会让站点绕过示例数据、去读一个不存在的路径 → 启动即 500

示例版要么不带 `config.toml`（推荐，全部走默认），要么带一个只有注释的空模板。

### 6.4 解压路径不能有写权限问题

站点运行时会往 `data/` 里写收藏、标签、ED2K、点播缓存。解压到
`C:\Program Files` 会因 UAC 虚拟化或权限拒绝而出各种诡异问题。

`使用说明.txt` 第一句就要写："请解压到桌面或 D 盘等你有权限的文件夹"。

### 6.5 中文与空格路径

`启动.bat` 里必须全程给路径加引号（现有脚本已经用了 `"%ROOT%..."`，保持）。
`python314._pth` 里用相对路径，不受影响。

---

## 7. 要不要带在线点播（已定：不带）

| | 带 | 不带（推荐） |
|---|---|---|
| 包体积 | 解压 161 MB / zip 110 MB | 解压 48 MB / zip 22 MB |
| 示例数据能不能用 | 用不上（没有视频文件） | 完全够 |
| 额外依赖 | `cryptography` + `imageio_ffmpeg` + `xdj_wugua` | 无 |
| 用户误解风险 | 会点分集 → 报"依赖缺失" | 分集本来就是灰的，不会点 |

`playback.py` 是**惰性导入** `xdj_wugua` 的，缺失时只有点播端点返回 503，
列表、详情、标签、收藏、ED2K 全部正常。所以不带点播**不会让程序报错**。

我的建议：**示例版不带点播**。真要看视频的用户，本来就得自己配爬虫和视频源，
不是这个包的目标用户。

---

## 8. 精简清单（构建时排除）

```
排除：
  .venv/  __pycache__/  .git/
  tests/  tools/  demo_package/
  data/catalog/versions/            # 只留 active
  data/config.toml                  # 含真实密钥
  *.md                              # 除使用说明.txt
  pyproject.toml                    # 可选：留着无害，但会暴露 file:// 本地依赖
  data/catalog/active/media_links.json  # copy 模式下本来就不生成

保留：
  20 个运行用 .py
  frontend/（index.html app.js style.css comments.js tags.js ed2k.js）
  frontend/vendor/hls.min.js        # 保留：index.html 无条件引用，删了会 404
  data/catalog/active/{dramas.db, manifest.json, covers/}
  data/user/{favorites.json, hidden_tags.json, tag_edits.json, ed2k.sqlite3}
  启动.bat  使用说明.txt
```

`frontend/vendor/hls.min.js` 是 408 KB，占整个包不到 1%。`index.html` 里是
无条件 `<script src="vendor/hls.min.js">`，删文件会留下一个 404（功能不受影响，
但控制台有红字）。**建议保留**，除非愿意同时改前端。

`data/catalog/active/videos/` 空目录可以留（`xdj_config` 会自己 mkdir），也可以删。

---

## 9. 构建脚本

已实现：`tools/build_demo_release.py`（约 330 行，可重复执行）。

```powershell
.venv\Scripts\python.exe tools\build_demo_release.py            # 出 zip
.venv\Scripts\python.exe tools\build_demo_release.py --skip-zip  # 只组装目录
.venv\Scripts\python.exe tools\build_demo_release.py --version 0.2.0
.venv\Scripts\python.exe tools\build_demo_release.py --no-boot-check  # 跳过启动验证
```

版本号默认取 `pyproject.toml` 的 `version`；显式指定时必须与之相同，否则直接失败
（否则会出现「包叫 0.2.0、代码说 0.1.0」）。

它做九件事：

1. 下载并解压 `python-3.13.14-embed-amd64.zip` 到 `_build/`（已缓存则跳过）
2. 改 `python313._pth`：加入 `Lib\site-packages` 与 `..\app`
3. `pip download --platform win_amd64 --abi cp313` 取 wheel，解压进 site-packages
4. 复制根目录全部 `.py` 与 `frontend/`
5. 用 `demo_package` 导入预置数据（copy 模式，只留 active 与 user）
6. 写 `启动.bat`（GBK）与 `使用说明.txt`（UTF-8 BOM）
7. 自检（关键文件、敏感文件、`__pycache__`）
8. 打 zip，并写 `<zip>.sha256`
9. **把 zip 解到临时目录，用包内 embeddable Python 真启动一次服务**，打
   `/api/stats`、`/`、`/api/dramas` —— 第 7 步只检查文件在不在，路径写错、
   `_pth` 少了 site-packages 这类问题只有跑起来才暴露

产物在 `_build/`（已 gitignore），不污染仓库。

### 9.1 发布自动化

打 tag 即发布，`.github/workflows/release.yml`：

```
test（pytest）→ guard（tag / pyproject / CHANGELOG 三处一致）
              → build（windows-latest 构建 + 上面第 9 步的启动验证）
              → publish（gh release create，挂 zip + sha256）
```

发布前必须做完两件事，做漏了工作流会直接失败：

1. `pyproject.toml` 的 `version` 改成目标版本
2. `CHANGELOG.md` 把 `[Unreleased]` 整理成 `## [x.y.z] — YYYY-MM-DD`

然后 `git tag v0.2.0 && git push origin v0.2.0`。Release 正文由
`tools/release_notes.py` 从 CHANGELOG 对应段落生成，末尾附下载说明与 SHA256
——**不从 git log 生成**，这个仓库的提交信息是给维护者看的。

同一个 tag 要重发（比如构建脚本修了），用 workflow_dispatch 填上 tag：已存在的
Release 会被覆盖资产与正文，不新建。

---

## 10. 验证清单

在**干净环境**里逐条过（最好是一台没装过 Python 的电脑，或用全新用户账户）：

- [ ] 解压到含中文和空格的路径（如 `D:\我的 短剧\`），能启动
- [ ] 断网启动：列表、详情、标签、收藏正常；评论区显示"加载失败"但不影响其他
- [ ] 双击两次：第二次不杀进程，提示"已在运行"并打开浏览器
- [ ] 手动占住 8098 再启动：能自动换端口，且提示实际地址
- [ ] 收藏一部剧 → 关窗口 → 重启 → 收藏还在
- [ ] 改标签 → 重启 → 修改还在
- [ ] 详情页分集全灰、点了没反应（不是报错）
- [ ] 封面全部能显示（SVG，不依赖网络）
- [ ] 任务管理器里只有一个 python 进程，关窗口后归零
- [ ] 杀软（火绒/360/Defender）不拦截

---

## 11. 风险与对策

| 风险 | 影响 | 对策 |
|---|---|---|
| 杀软误报 `python.exe` | 用户不敢用 | 用官方 embeddable，不重命名、不加壳；说明里写"若被拦截请添加信任" |
| 下载的 zip 带"来自 Internet"标记 | 双击 bat 弹警告 | 说明里写"右键 zip → 属性 → 解除锁定，再解压" |
| 用户解压到 Program Files | 收藏写不进去 | 说明第一句强调；启动脚本检测目录可写性并提示 |
| Windows 版本太老 | 起不来 | Python 3.13 要求 Win 8.1+，实际按 Win10 64 位声明 |
| 端口 8098 被占 | 打不开 | 自动换端口 + 提示 |
| 用户以为能看真实剧 | 失望/差评 | 包名与首屏都写明"示例数据，仅 40 部虚构剧" |
| 后续升级覆盖 `data/` | 用户收藏丢失 | 升级包只替换 `app/` 与 `python/`，保留 `data/`；说明里写清 |
| `wugua_key` 误入包 | 密钥泄露 | 构建脚本显式排除 `data/config.toml`，并加一步"扫包"检查 |

---

## 12. 已确认的四项决策

| 项 | 决策 | 影响 |
|---|---|---|
| 在线点播 | **不带** | 体积从约 145 MB 降到 32 MB；示例数据无视频，无感 |
| Python 版本 | **固定 3.13.14** | 3.13 系列最后一个提供 Windows 二进制的版本 |
| 评论区 | **保留 giscus** | 需联网 + GitHub 登录；断网时评论区空白，不影响其他功能 |
| 发布形态 | **只给 zip** | 不做免解压目录版，避免网盘/微信压坏目录结构 |

---

## 13. 实施记录（踩到的坑）

构建与验证过程中遇到六个值得记下来的问题。

### 13.1 `._pth` 必须加 `..\app`

embeddable 模式下 `._pth` 完全接管 `sys.path`，**脚本所在目录不会自动加入**，
`PYTHONPATH` 也会被忽略。只写 `Lib\site-packages` 时，`import fastapi` 成功但
`import app_config` 直接 `ModuleNotFoundError`。

最终 `._pth` 四行：

```
python313.zip
.
Lib\site-packages
..\app
```

### 13.2 3.13.18 没有 Windows 二进制

Python 进入 security-only 阶段后只发源码包。3.13.14（2026-06）是最后一个带
`embed-amd64.zip` 的版本，之后到 3.13.18 都只有 tarball。所以固定 3.13.14。

### 13.3 `timeout` 在重定向 stdin 时会报错

`timeout /t 3 /nobreak >nul` 在被父进程接管 stdin 时可能报
`invalid time interval`，导致启动脚本中断。改用 `ping -n 4 127.0.0.1 >nul`
做延时（经典做法，无依赖、无 stdin 要求）。

### 13.4 "已在运行"的判断不能用 `"total"`

最初用 `curl /api/stats | findstr "total"` 判断，结果在本机测试时把**真实站点**
（同样返回 `{"total":...}`）误认成示例版，直接开浏览器退出，示例版根本没启动。

改用示例版独有的封面路径 `covers/sample/`（纯 ASCII，无中文编码问题），并且
依次检查 8098/8099/8100 三个端口——这样示例版被挤到 8099 时，重复双击也能认出来。

> **后续修正（2026-12）**：这个依据只在示例数据下成立。用户把真实剧库导进去之后
> `covers/sample/` 就没了，启动脚本于是认不出已在跑的实例，重复双击会在 8099
> 再起一个。改成问 `/api/health`（返回 `{"app":"dramadb"}`，不读数据库，库正在
> 被增量替换时也能答话）。教训是**探活特征不能来自数据**——数据是会变的。

### 13.5 bat 必须用 GBK 写

cmd 默认代码页 936。`启动.bat` 用 UTF-8 保存会让所有中文 `echo` 变成乱码。
构建脚本用 `encoding="gbk"` 写 bat，用 `utf-8-sig`（带 BOM）写 `使用说明.txt`
（记事本对无 BOM 的 UTF-8 在旧系统会乱码）。

### 13.6 实测体积比估算小

解压 32.3 MB / zip 14.5 MB，比方案阶段的 48 / 22 MB 小约三分之一。原因是
embeddable 解压后只有约 23 MB，wheel 解压后也比预估紧凑。

### 13.7 验证结果

| 项 | 结果 |
|---|---|
| 解压到 `D:\tmp\测试 目录\`（含中文与空格） | 正常启动 |
| 首页 | 37 部剧（40 减 3 部被屏蔽标签过滤）、19 个标签、封面全部显示 |
| 详情页 | 11 集，`src` 全为空，分集灰色不可点（符合预期） |
| 收藏 | 3 部预置；新增 1 部后 total=4，写入 `data/user/favorites.json` |
| 关窗口重启 | 收藏仍为 4 部 |
| 重复双击 | 提示"已经在 8098 端口运行"，不起第二个实例 |
| 8098 被无关服务占用 | 自动换到 8099，8098 上的服务未受影响 |
| 敏感文件 | 包内无 `config.toml`、无 `versions/`、无 `.venv`、无 `__pycache__` |

未验证的两项：杀软拦截行为、真正的断网环境（只确认了外部依赖仅有 giscus
一个异步脚本，失败不影响页面主体）。
