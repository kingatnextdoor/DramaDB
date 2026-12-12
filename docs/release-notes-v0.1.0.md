<!-- 用法：
     gh release create v0.1.0 _build/DramaDB-v0.1.0-win64.zip --notes-file docs/release-notes-v0.1.0.md
     或直接把本文件内容粘到 GitHub 的 Release 描述里。 -->

# DramaDB v0.1.0

短剧库展示站的首个公开版本：把一份 SQLite 剧库变成能浏览、筛选、收藏的本地网站。
零构建、零前端依赖、单进程。

**不需要先有爬虫**——包里自带 40 部虚构剧的示例数据，解压就能看。

![界面](https://raw.githubusercontent.com/kingatnextdoor/DramaDB/v0.1.0/docs/screenshot.png)

## 下载

| 文件 | 说明 |
|---|---|
| `DramaDB-v0.1.0-win64.zip` | **推荐**。自带 Python 3.13 运行时与示例数据，解压后双击 `start_site.bat` |
| Source code (zip / tar.gz) | 只有源码。需要自己装 Python 3.13+，见 README_AI.md 的「30 秒跑起来」 |

打包版不需要装 Python、不需要联网、不需要命令行，Windows 10/11 x64 可用。

## 这个版本能做什么

- 多站合并浏览，按播放量 / 发布时间 / 集数 / 标题排序，关键词搜索
- 多标签**取交集**筛选；收藏、ED2K、新上架、有封面、有详情等快捷筛选
- 详情页：简介、分集、猜你喜欢、ED2K 资源
- 收藏、屏蔽标签（列表与搜索都过滤）、标签人工校对——存在本地，重新导入数据不丢
- 三种数据更新方式：版本化导入（可回退）／热同步（不停服）／跨机增量（只传变化的行）
- giscus 评论**默认打开**（内置指向本项目的讨论仓库）；想换成自己的仓库或关掉，
  见 `config.example.toml` 的 `[giscus]` 段（`enabled = false` 即关闭）

## 已知限制

- **Windows 优先**：一键脚本、目录联接、打包版都是 Windows 实现
- 没有鉴权，默认只监听 `127.0.0.1`；要局域网访问请自己加反向代理与认证
- 开源版不含在线点播所需的协议层包，开箱只有本地视频播放
- 回退只能退一步（`previous/` 只存一份）

## 说明

本项目是**只读展示层**：不含采集器，不含任何真实站点数据，不提供绕过付费/版权
的能力。`demo_package/` 里的 40 部剧、7 个站点全部虚构，链接用保留域名
`example.invalid`，不会真的发出请求。

许可证 [MIT](https://github.com/kingatnextdoor/DramaDB/blob/v0.1.0/LICENSE)，示例数据同许可。

完整变更见 [CHANGELOG](https://github.com/kingatnextdoor/DramaDB/blob/v0.1.0/CHANGELOG.md)。
