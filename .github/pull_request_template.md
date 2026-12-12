## 改了什么

<!-- 一两句话。涉及具体文件/函数就点出来。 -->

## 为什么

<!-- 解决什么问题。如果是 bug，写清触发条件与影响范围。 -->

## 怎么验证的

<!-- 贴命令与输出，或截图。至少包含： -->

- [ ] `python -m pytest tests/ -q` 全绿（新增/修改的用例：）
- [ ] `python tools/smoke_site.py` 通过（改了接口/数据/静态资源时必跑）

## 影响面

- [ ] 改了 API 行为或返回结构 → 已同步 `docs/developer/DATA_CONTRACT.md`
- [ ] 改了导入/同步/增量逻辑 → 已同步 `docs/user/DATA_IMPORT_UPGRADE.md` / `docs/decisions/DELTA_SYNC_PLAN.md`
- [ ] 改了配置项 → 已同步 `config.example.toml` 与 README
- [ ] 新增第三方依赖（**默认不接受**，需要先讨论）

## 检查清单

- [ ] 没有提交 `data/`、`config.toml`、密钥、日志、`_build/`
- [ ] 没有引入本机绝对路径
- [ ] 剧库仍然只读（写操作只进 `data/user/`）
- [ ] 提交信息是 `type(scope): 中文摘要`，一个提交只做一件事
