# 项目结构说明

本仓库在不破坏上游 `WorldObservationLog/AppleMusicDecrypt` 主体结构的前提下，按“核心下载器 + Telegram Bot + 部署迁移 + 测试文档”来管理。

## 顶层目录

| 路径 | 责任 | 维护建议 |
| --- | --- | --- |
| `src/` | Apple Music 解密、API、元数据、保存逻辑等核心代码 | 尽量保持与上游结构兼容；新增通用逻辑优先放这里 |
| `extras/telegram_bot/` | Telegram Bot 入口、指令、权限、数据库、上传队列 | Bot 功能改动集中在这里，避免把 bot 专用逻辑写入核心下载器 |
| `tests/` | 单元测试和回归测试 | 每个修复/功能至少补一个 helper 或行为测试 |
| `deploy/` | systemd、迁移、恢复脚本 | 只放可复用部署资产，不放真实密钥和运行时压缩包 |
| `docs/` | 运维、设计、迁移和协作说明 | 多人协作时先更新相关文档再大改结构 |
| `tools/` | 手动运维工具，例如登录/退出等辅助脚本 | 保持脚本单一职责，避免依赖交互式隐藏状态 |
| `assets/` | storefront、device 等项目静态资产 | 不放用户私有账号凭据 |
| `downloads/` | 运行时下载目录 | 已忽略，不提交 |

## 当前主要入口

- CLI 入口：`main.py`
- 核心命令调度：`src/cmd.py`
- Telegram Bot 入口：`extras/telegram_bot/main.py`
- Telegram Bot systemd：`deploy/systemd/applemusicdecrypt-bot.service`
- VPS 迁移备份：`deploy/migration/backup.sh`
- VPS 迁移恢复：`deploy/migration/restore.sh`

## Bot 模块边界

| 路径 | 责任 |
| --- | --- |
| `extras/telegram_bot/src/handlers/download.py` | Apple Music `/dl`、进度、限制、任务入队 |
| `extras/telegram_bot/src/handlers/qobuz.py` | Qobuz `/qdl`、自动匹配、歌词补全、上传入队 |
| `extras/telegram_bot/src/handlers/admin.py` | 管理员命令，例如 `/tasks`、实例切换 |
| `extras/telegram_bot/src/upload.py` | Telegram/WebDAV 上传队列和上传回调 |
| `extras/telegram_bot/src/db.py` | 用户、限额、任务状态数据库 |
| `extras/telegram_bot/src/metadata_progress.py` | 元数据映射进度文案 |

## 核心模块边界

| 路径 | 责任 |
| --- | --- |
| `src/api.py` | Apple Music API 请求封装 |
| `src/rip.py` | 下载、解密、保存的核心流程 |
| `src/metadata.py` | 元数据解析和写入模型 |
| `src/metadata_mapping.py` | 跨区元数据映射策略 |
| `src/task.py` | 下载任务状态和任务对象 |
| `src/config.py` | 主配置模型 |
| `src/flags.py` | CLI/bot 可传递的运行参数 |

## 多人协作原则

1. **不要提交真实配置**：`config.toml`、`extras/telegram_bot/config.toml`、数据库、迁移压缩包都不进 Git。
2. **不要提交运行产物**：`downloads/`、`.venv/`、`__pycache__/`、`.before-*` 本地备份不进 Git。
3. **不轻易移动上游核心文件**：大规模移动 `src/` 会增加合并上游的成本。需要移动时先写迁移说明和兼容入口。
4. **按功能分支提交**：Bot、Qobuz、元数据映射、部署迁移分别提交，方便回滚。
5. **每次提交前跑最小验证**：
   ```bash
   .venv/bin/python -m unittest tests.telegram_bot.test_qobuz_handler tests.telegram_bot.test_metadata_progress_summary tests.test_metadata_mapping -v
   .venv/bin/python -m compileall extras/telegram_bot/src src
   ```

## 建议后续重构方向

当前先采用低风险整理：补齐文档、测试和部署边界，不移动运行代码。后续如果要做更深层重构，建议分阶段：

1. 把 `extras/telegram_bot/src/handlers/download.py` 拆成 Apple Music 解析、限额、进度、入队四个模块。
2. 把 `extras/telegram_bot/src/handlers/qobuz.py` 拆成 CLI 包装、匹配策略、上传 staging、handler 四个模块。
3. 把 WebDAV/OpenList/Telegram 上传抽象成 provider 接口。
4. 给配置和迁移脚本增加 CI 检查，避免密钥误提交。

