# 协作指南

## 分支建议

- `migration-current-vps`：当前 VPS 可运行状态同步分支。
- `feature/<name>`：新功能。
- `fix/<name>`：线上问题修复。
- `ops/<name>`：部署、迁移、服务脚本。

## 提交前检查

```bash
git status --short
.venv/bin/python -m unittest tests.telegram_bot.test_qobuz_handler tests.telegram_bot.test_metadata_progress_summary tests.test_metadata_mapping -v
.venv/bin/python -m compileall extras/telegram_bot/src src
```

如果只改文档，可以至少运行：

```bash
git diff --check
```

## 敏感信息规则

禁止提交：

- Telegram Bot token
- GitHub token
- Qobuz token
- WebDAV/OpenList 密码
- `config.toml`
- `extras/telegram_bot/config.toml`
- `extras/telegram_bot/bot_database.db`
- `/root/migration-packages/*.tar.gz`

示例配置放在：

- `config.example.toml`
- `deploy/migration/env.template`

## 代码归属

- Apple Music 核心下载/解密：`src/`
- Telegram Bot：`extras/telegram_bot/`
- Qobuz Bot 接入：`extras/telegram_bot/src/handlers/qobuz.py`
- 上传队列/WebDAV：`extras/telegram_bot/src/upload.py`
- 部署和迁移：`deploy/`
- 测试：`tests/`

## Review 重点

1. 是否影响线上 systemd 启动入口。
2. 是否改变真实配置格式，需要同步 `config.example.toml`。
3. 是否会把下载文件、数据库或密钥提交进仓库。
4. 是否补了测试或至少说明了手动验证步骤。
5. 是否会影响上游合并成本。

