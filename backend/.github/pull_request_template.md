## 变更内容

- 

## 影响范围

- [ ] Apple Music 核心下载/解密
- [ ] Telegram Bot
- [ ] Qobuz
- [ ] 上传/WebDAV/OpenList
- [ ] 部署/迁移
- [ ] 文档/测试

## 验证

请贴出实际执行结果：

```bash
.venv/bin/python -m unittest tests.telegram_bot.test_qobuz_handler tests.telegram_bot.test_metadata_progress_summary tests.test_metadata_mapping -v
.venv/bin/python -m compileall extras/telegram_bot/src src
```

## 敏感信息检查

- [ ] 没有提交 `config.toml`
- [ ] 没有提交 `extras/telegram_bot/config.toml`
- [ ] 没有提交数据库、下载文件、迁移压缩包
- [ ] 没有提交 token、密码、账号凭据
