# 文档索引

仓库根目录只保留项目门面文件（README / LICENSE / CHANGELOG / CONTRIBUTING /
SECURITY / CODE_OF_CONDUCT）。其余文档按读者分成三类放在 `docs/` 下。

## 用户文档 · `user/`

给部署和使用站点的人看，不涉及代码。

| 文档 | 内容 |
|---|---|
| [使用指南](user/user-guide.zh-CN.md) | 面向非技术使用者的界面操作、常见问题与日常维护 |
| [数据导入与升级](user/DATA_IMPORT_UPGRADE.md) | 停站导入、媒体模式、schema 升级顺序、回退与故障处理 |
| [上游数据文件说明](user/CRAWLER_DATA_FILES.md) | 输入包里每个文件与目录的含义 |

## 开发者文档 · `developer/`

给改代码、接数据的人看。

| 文档 | 内容 |
|---|---|
| [数据契约](developer/DATA_CONTRACT.md) | 输入包格式、数据库 schema v1、导入校验规则 |
| [开发者指南](developer/DEVELOPER_GUIDE.md) | 环境搭建、模块关系、测试、从零跑起来 |

## 设计决策 · `decisions/`

记录方案取舍与设计过程。这几份是**当时的快照**，文中的文件名与目录描述可能
反映旧结构，一律以当前仓库实际结构为准。

| 文档 | 内容 |
|---|---|
| [跨机增量同步方案](decisions/DELTA_SYNC_PLAN.md) | 增量批次的设计、实测体积、连续性校验 |
| [数据交付 v2：投递即用](decisions/DATA_DELIVERY_V2.md) | 取消位置/批次/动作三个契约，改成 `data\inbox\` 自动扫描（**第 1 步已实现**） |
| [打包方案](decisions/PACKAGING_PLAN.md) | 开箱即用 zip 的构建约束与产物清单 |
| [开源发布评估](decisions/OPEN_SOURCE_PLAN.md) | 2026-12-04 的开源就绪度评估（历史归档） |

## 其他

- [界面截图](screenshot.png)（README 与发布说明引用）

Release 正文由 `tools/release_notes.py` 从 `CHANGELOG.md` 对应段落生成，
不再单独维护发布说明文件。
