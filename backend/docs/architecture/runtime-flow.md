# 运行流程概览

## Apple Music `/dl`

```text
Telegram /dl
  -> extras/telegram_bot/src/handlers/download.py
  -> src/url.py 解析链接
  -> src/api.py 拉取 Apple Music 信息
  -> src/rip.py 下载/解密/保存
  -> src/metadata_mapping.py 可选跨区元数据映射
  -> extras/telegram_bot/src/upload.py 上传到服务器或回传 Telegram
  -> extras/telegram_bot/src/db.py 写入任务状态
```

## Qobuz `/qdl`

```text
Telegram /qdl
  -> extras/telegram_bot/src/handlers/qobuz.py
  -> qobuz-dl dl 直接下载
  -> 如果原链接不可用，qobuz-dl lucky 自动匹配
  -> qobuz-dl lyrics 补全歌词
  -> stage_qobuz_upload_files 整理为 歌手/专辑/文件
  -> extras/telegram_bot/src/upload.py 上传到服务器
  -> extras/telegram_bot/src/db.py 写入任务状态
```

## 管理员 `/tasks`

```text
Telegram /tasks
  -> extras/telegram_bot/src/handlers/admin.py
  -> extras/telegram_bot/src/db.py 查询 task_runs/task_events
  -> 展示 Apple Music 和 Qobuz 任务
```

## 部署迁移

```text
deploy/migration/backup.sh
  -> 打包当前源码、配置、数据库、服务、wrapper/qobuz 依赖清单

deploy/migration/restore.sh
  -> 安装系统依赖
  -> 恢复 /opt/applemusicdecrypt
  -> 重建 Python venv
  -> 恢复 systemd 启动
```
