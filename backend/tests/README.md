# tests 目录

当前测试重点：

- `tests/test_metadata_mapping.py`：Apple Music 跨区元数据映射。
- `tests/telegram_bot/test_metadata_progress_summary.py`：Bot 进度文案里的映射区服展示。
- `tests/telegram_bot/test_qobuz_handler.py`：Qobuz 链接解析、自动匹配、上传路径整理。

常用命令：

```bash
.venv/bin/python -m unittest tests.telegram_bot.test_qobuz_handler tests.telegram_bot.test_metadata_progress_summary tests.test_metadata_mapping -v
.venv/bin/python -m compileall extras/telegram_bot/src src
```

