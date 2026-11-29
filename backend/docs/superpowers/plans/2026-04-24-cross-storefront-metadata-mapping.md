# Cross-Storefront Metadata Mapping Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (- [ ]) syntax for tracking.

**Goal:** 让下载仍按源区执行，但标题、歌手、专辑名、专辑歌手可优先映射到目标区（当前主要是 JP）。

**Architecture:** 在 src/metadata_mapping.py 中实现独立的跨区映射解析器；src/rip.py 在构建 SongMetadata 前调用解析器，先生成源区元数据，再按配置覆盖显示字段。配置默认提供 prefer-target 模式和 JP 目标区，失败时回退源区，不影响下载与解密链路。

**Tech Stack:** Python 3.13, unittest, Pydantic models, existing WebAPI helpers.

---

### Task 1: 建立映射器测试骨架

**Files:**
- Create: 	ests/test_metadata_mapping.py
- Modify: none
- Test: 	ests/test_metadata_mapping.py

- [ ] 写失败测试，覆盖：同 song id 命中、UPC+ISRC 命中、disc/track 回退、duration 回退、失败回退。
- [ ] 运行 python -m unittest tests/test_metadata_mapping.py -v，确认先失败。
- [ ] 仅实现让这些测试转绿所需的最小解析逻辑。
- [ ] 再次运行同一命令，确认通过。

### Task 2: 接入配置与元数据覆盖

**Files:**
- Create: src/metadata_mapping.py
- Modify: src/config.py, config.toml, config.example.toml, src/metadata.py, src/rip.py
- Test: 	ests/test_metadata_mapping.py

- [ ] 新增 metadataMapping 配置段与默认值。
- [ ] 在 SongMetadata 增加 仅覆盖显示字段的方法。
- [ ] 在 ip_song() 中接入映射解析，保持下载区不变、仅覆盖显示字段。
- [ ] 运行单测确认不回归。

### Task 3: 做真实验证

**Files:**
- Modify: none
- Test: runtime verification only

- [ ] 用现网 song id 验证 cn -> jp 标题/歌手覆盖结果。
- [ ] 验证映射失败时仍回退源区，不阻塞下载。
- [ ] 需要上线时再重启 pplemusicdecrypt-bot.service 并查看日志。
