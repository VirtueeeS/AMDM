# 音乐下载管理系统

个人项目：一个 Apple Music 下载系统，包含 Telegram Bot 与 Web 管理面板，部署在自己的 Linux 服务器上，下载完成后自动上传到云盘。

## 系统组成

| 部分 | 说明 |
| --- | --- |
| `backend/` | 下载引擎与 Telegram Bot。下载引擎基于开源项目 [AppleMusicDecrypt](https://github.com/zhaarey/apple-music-alac-atmos-downloader)（AGPLv3，见 `backend/LICENSE.txt`）， 在此基础上做了配置、修复与扩展；Bot 提供 `/dl` 下载、`/login` 登录等命令 |
| `dashboard/` | Web 管理面板：搜索、歌曲 / 专辑 / 歌手详情页、一键下载、下载队列与实时状态；纯 Python 标准库 `http.server` + 原生 JS 实现，无前端框架 |

## 功能

- Apple Music 下载（ALAC / AAC），支持歌曲、专辑、歌手、歌单链接
- Telegram Bot 下载：发送链接即可下载，完成后自动上传 WebDAV 云盘并删除本地文件
- Web 面板：搜索、详情页、一键下载歌手、下载队列实时刷新（1–2 秒可见新任务）
- 任务去重：提交时即判断是否已在库中，避免重复下载
- 日语艺人名本地化显示：显示汉字 / 假名原名而非罗马音（如川上洋平）
- 逐字歌词：下载时保存带逐字时间戳的 `.ttml` 歌词
- 部署与监控：Docker、nginx 反代、rclone WebDAV 上传、node_exporter 指标

## AI 辅助开发

这是我用 AI 编程助手（Muse）辅助开发和维护的个人项目，我的工作方式是：

- **我负责需求、验收和决策**：每个功能先想清楚要什么、长什么样、怎么验证；AI 负责实现
- **功能迭代**：面板从搜索页做起，逐步加上详情页、歌手页、一键下载、队列实时刷新、艺人名本地化；每次改动先本地测试，再部署，再用浏览器实测验证
- **调试排障**：和 AI 一起定位过下载完整性告警的真正原因（前 30 秒音频用了错误的解密 key）、歌手重名导致下错专辑的问题、浏览器缓存导致点击无响应等
- **部署运维**：服务器配置、Docker、nginx、证书续期、监控面板，都是在这个项目里一点点搭起来的

这个项目展示的不是“我手写了多少行代码”，而是“我会用 AI 工具把一个想法变成能稳定运行的系统”：提需求、做取舍、验结果、管线上。

## 技术栈

- 后端：Python、FastAPI、uvicorn、Poetry、gRPC（wrapper-lite / Temari）
- 面板：Python 标准库 `http.server`、原生 JavaScript、SQLite
- 部署：Debian、Docker、nginx、rclone（WebDAV）、node_exporter、Let's Encrypt

## 目录结构

```
.
├── backend/                 # 下载引擎 + Telegram Bot
│   ├── src/                 # 下载核心（api / grpc / lyrics / config）
│   ├── extras/telegram_bot/ # Telegram Bot（下载、登录、上传、去重）
│   ├── config.example.toml  # 配置模板（复制为 config.toml 后填写）
│   ├── pyproject.toml       # 依赖（Poetry）
│   └── tests/               # 测试
├── dashboard/               # Web 管理面板
│   ├── app.py               # 面板服务（Python 标准库）
│   ├── search/              # 搜索与本地曲库索引
│   ├── static/              # 前端（index.html / app.js / style.css）
│   └── tests/               # 测试
└── LICENSE                  # AGPLv3
```

## 快速开始

```bash
# 1. 准备配置（不要把真实凭据提交进仓库）
cp backend/config.example.toml backend/config.toml
# 编辑 config.toml，填写 Bot Token、Apple Music 登录信息、WebDAV 地址等

# 2. 安装依赖并启动下载服务
cd backend && poetry install && poetry run python main.py

# 3. 启动面板（默认 8088 端口）
cd dashboard && python app.py
```

也可以用 `backend/deploy/docker/` 与 `dashboard/deploy/docker/` 下的 Docker 配置部署。

## 说明

- 下载的音乐文件、缓存、日志、数据库与备份文件不进仓库（见 `.gitignore`）
- 面板的视频背景素材（`dashboard/static/` 下的 `.mp4` / `.jpg`）未包含在仓库中，需要时自行放入 `static/` 即可
- 凭据一律放在 `config.toml` / `.env` 中，不要提交；仓库里只有 `.example` 模板
- 下载引擎遵循上游 AppleMusicDecrypt 的 AGPLv3 协议；本仓库整体采用 AGPLv3
