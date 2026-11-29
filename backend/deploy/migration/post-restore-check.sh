#!/usr/bin/env bash
set -euo pipefail
cd /opt/applemusicdecrypt
printf '== service ==\n'
systemctl is-active applemusicdecrypt-bot.service || true
systemctl --no-pager --full status applemusicdecrypt-bot.service | sed -n '1,18p' || true
printf '\n== python compile ==\n'
/opt/applemusicdecrypt/.venv/bin/python -m compileall extras/telegram_bot/src src >/tmp/amd-compile-check.log && tail -5 /tmp/amd-compile-check.log || cat /tmp/amd-compile-check.log
printf '\n== qobuz ==\n'
command -v qobuz-dl || true
qobuz-dl --help | head -5 || true
printf '\n== config/db ==\n'
ls -l config.toml extras/telegram_bot/config.toml extras/telegram_bot/bot_database.db 2>/dev/null || true
sqlite3 extras/telegram_bot/bot_database.db '.tables' 2>/dev/null || true
printf '\n== recent logs ==\n'
journalctl -u applemusicdecrypt-bot.service -n 30 --no-pager || true
