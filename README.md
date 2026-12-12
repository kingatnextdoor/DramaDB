# DramaDB · 短剧数据库，本地AI短剧视频刮削管理

[![CI](https://github.com/kingatnextdoor/DramaDB/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/kingatnextdoor/DramaDB/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.13+](https://img.shields.io/badge/python-3.13%2B-3776ab.svg)](pyproject.toml)

本地版*果，你可以自建元数据库，刮削管理 CloudDrive2 本地挂载的网盘短剧视频文件。
数据全在本地，源站失效也不影响使用。8 个站的元数据约 180MB（导入新版本时会多留一份旧快照，合计约 360MB），封面约 12GB。

![界面截图](docs/screenshot.png)

> 截图用的是仓库自带的脱敏示例数据（`demo_package/`），不含任何真实站点内容。

详细介绍看这份 AI 写的 [README](README_AI.md) 和 [使用指南](docs/user/user-guide.zh-CN.md)，仅供参考。遇到问题优先找能白嫖积分的AI agent 咨询再提交 issue。

根据平台规则和AI agent 限制，我无法提供给你完整的全部元数据库.

你需要根据 [DATA_CONTRACT.md](docs/developer/DATA_CONTRACT.md) 自己构建元数据库  `dramas.db`，替换data\catalog\active\dramas.db就能展示。

或者在GitHub搜索  `dramas.db` 使用其他人分享的元数据库。

目前各个*果站之间互相抄袭加水印，视频质量堪忧。我接下来要做的是：合并重复的元数据，到每部剧的源头获取高清无水印文件提取ed2k。这需要大量token和VIP账号。希望大家能够支持我一下：[爱发电](https://afdian.com/a/kingatnextdoor)。

