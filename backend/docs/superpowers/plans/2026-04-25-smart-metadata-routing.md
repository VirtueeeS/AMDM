# Smart Metadata Routing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace fixed JP-only metadata mapping with auto multi-storefront metadata selection and `/dl --meta` manual override.

**Architecture:** Keep download/decrypt storefront unchanged. Add a focused metadata routing module that evaluates candidate storefront metadata and returns field-level display overrides. Extend `/dl` parsing to accept `--meta <region|auto|off>`, pass this override through `Flags`, and let `rip_song` use it when resolving display metadata.

**Tech Stack:** Python 3.13, pydantic config models, existing WebAPI/creart dependency injection, Telegram bot command handlers.

---

### Task 1: Config and Type Surface

**Files:**
- Modify: `src/config.py`
- Modify: `config.example.toml`
- Modify: `config.toml`
- Modify: `src/types.py`

- [ ] Add metadata mapping config fields: `mode`, `candidateStorefronts`, `fallbackStorefront`, `titleMode`, `albumMode`, `artistMode`, `albumArtistMode`.
- [ ] Add optional `meta_storefront` field to `Flags`.
- [ ] Keep backwards compatibility with existing `targetStorefront` and `overrideFields`.

### Task 2: Metadata Routing Module

**Files:**
- Create/replace: `src/metadata_mapping.py`

- [ ] Implement `resolve_display_metadata(...)` so it supports:
  - fixed mode: existing single target storefront behavior.
  - auto mode: candidates from config, source storefront last.
  - manual override: specific storefront or off.
- [ ] Implement conservative field selection:
  - title/album can use target candidate when useful.
  - artist/album_artist use smart logic.
  - smart logic avoids Japanese katakana transliteration for international artists when a Latin candidate exists.
  - uncertain smart result keeps source field.

### Task 3: `/dl --meta` Parser

**Files:**
- Modify: `extras/telegram_bot/src/handlers/download.py`

- [ ] Parse `--meta jp`, `--meta=jp`, `--meta off`, `--meta auto`.
- [ ] Remove the option tokens before URL parsing.
- [ ] Validate region tokens loosely as alphanumeric 2-5 chars plus `auto/off`.
- [ ] Pass override into `Flags(meta_storefront=...)`.

### Task 4: Rip Integration and Logging

**Files:**
- Modify: `src/rip.py`

- [ ] Use `flags.meta_storefront` to override mapping behavior.
- [ ] Log selected mapping storefront and field decisions.
- [ ] Preserve existing behavior if config is `fixed` or old config only has `targetStorefront`.

### Task 5: Verification

**Commands:**
- `python -m compileall src extras/telegram_bot/src`
- Run small script comparing decisions for known examples:
  - `1889992113`: should not use JP katakana artist when US/CN Latin is available.
  - `1718055808`: should remain unchanged.
- Restart `applemusicdecrypt-bot.service`.
