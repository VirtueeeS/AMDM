# Admin Task View Design

## Goal
让管理员通过 Telegram bot 查看所有当前进行中的任务，以及最近失败/完成任务的详细信息。

## Decision
采用现有 `extras/telegram_bot/bot_database.db` 扩表方案，不新增内存注册表作为真相源。任务状态以 SQLite 为准，`/tasks` 查询数据库展示。

## Data model
新增：
- `task_runs`：每首歌一个逻辑任务快照
- `task_events`：状态变更历史

每个任务包含：`task_id/request_id/song_id/user_id/chat_id/message_id/source_url/source_type/storefront/codec/language/instance_alias/title/artist/album/status/status_detail/error/from_cache/queued_at/download_started_at/decrypt_started_at/upload_started_at/finished_at/updated_at`

## Command design
- `/tasks`：展示所有活跃任务 + 最近失败/完成任务
- `/tasks <task_id>`：展示单个任务详情与事件时间线

## Status flow
`queued -> downloading -> decrypting -> waiting_upload -> uploading -> uploaded|done`

异常：
- 缓存命中：`cached -> done`
- 任意阶段错误：`failed`

## Integration points
- `download.py`：创建任务、更新下载/解密状态
- `notifications.py`：标记等待上传/失败
- `upload.py` 回调：标记上传中/完成/失败
- `admin.py`：新增 `/tasks`
