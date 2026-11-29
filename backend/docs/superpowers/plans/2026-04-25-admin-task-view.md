# Admin Task View Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为管理员新增 `/tasks` 命令，基于 SQLite 查看所有任务和单任务详情。

**Architecture:** 在 `UserDB` 扩展 `task_runs/task_events` 两张表，下载/上传流程在状态变化处写入数据库；管理员命令直接查库展示活跃与最近任务。

**Tech Stack:** Python 3.13, sqlite3, python-telegram-bot, unittest.

---

### Task 1: 为任务表写失败测试
- `extras/telegram_bot/tests/test_task_runs.py`
- 覆盖建表、创建任务、状态更新、事件记录、活跃/最近查询、详情查询。

### Task 2: 扩展 SQLite 任务表接口
- `extras/telegram_bot/src/db.py`
- 新增 `task_runs/task_events` 表与 CRUD/查询方法。

### Task 3: 将下载/上传状态写入数据库
- `extras/telegram_bot/src/handlers/download.py`
- `extras/telegram_bot/src/handlers/notifications.py`
- `extras/telegram_bot/src/upload.py`

### Task 4: 新增管理员 `/tasks`
- `extras/telegram_bot/src/handlers/admin.py`
- `extras/telegram_bot/main.py`

### Task 5: 验证
- 跑 `unittest`
- 重启 bot
- 用日志和命令输出确认管理员可见任务。
