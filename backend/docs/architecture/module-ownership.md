# 模块归属建议

| 模块 | 主要负责人类型 | 改动前需要关注 |
| --- | --- | --- |
| `src/rip.py` | 核心下载/解密 | 是否影响 Apple Music 成功率、缓存、封面、歌词 |
| `src/api.py` | API/网络 | 代理、地区、Apple API 返回结构 |
| `src/metadata_mapping.py` | 元数据 | 跨区匹配准确性、字段覆盖策略 |
| `extras/telegram_bot/src/handlers/download.py` | Bot/Apple Music | 限额、队列、进度、管理员任务状态 |
| `extras/telegram_bot/src/handlers/qobuz.py` | Bot/Qobuz | 自动匹配、歌词补全、上传路径 |
| `extras/telegram_bot/src/upload.py` | 上传/存储 | WebDAV/OpenList/TG 回传行为 |
| `extras/telegram_bot/src/db.py` | 数据库/权限 | 表结构兼容、用户限额、任务状态 |
| `deploy/` | 运维 | systemd、恢复脚本、迁移包内容 |
| `tests/` | 测试 | 回归覆盖和最小可复现用例 |

## 协作约定

- 同一次 PR 尽量只改一个模块边界。
- 如果必须跨模块，例如 Qobuz + upload，PR 描述里列出数据流。
- 线上热修复产生的 `.before-*` 文件只留在 VPS 本地，不进仓库。
