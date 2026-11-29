# 运维手册

## 服务

```bash
systemctl status applemusicdecrypt-bot.service --no-pager
journalctl -u applemusicdecrypt-bot.service -n 80 --no-pager
systemctl restart applemusicdecrypt-bot.service
```

## 常用验证

```bash
cd /opt/applemusicdecrypt
.venv/bin/python -m unittest tests.telegram_bot.test_qobuz_handler tests.telegram_bot.test_metadata_progress_summary tests.test_metadata_mapping -v
.venv/bin/python -m compileall extras/telegram_bot/src src
```

## 迁移备份

生成迁移包：

```bash
cd /opt/applemusicdecrypt
./deploy/migration/backup.sh
```

产物目录：

```text
/root/migration-packages/
```

迁移恢复：

```bash
tar -xzf /root/applemusicdecrypt-full-xxxx.tar.gz -C /root/amd-restore
bash /root/amd-restore/restore.sh /root/applemusicdecrypt-full-xxxx.tar.gz
```

## Git 推送

推送前确认没有敏感文件：

```bash
git status --short
git diff --cached --name-only
```

推荐只提交源码、测试、文档、部署脚本，不提交运行时配置和数据库。

## 目录清理

这些文件只应留在服务器本地，不要提交：

```text
*.before-*
*.tar.gz
*.sha256
config.toml
extras/telegram_bot/config.toml
extras/telegram_bot/bot_database.db
downloads/
```

