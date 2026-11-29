#!/usr/bin/env bash
set -euo pipefail

cd /opt/applemusicdecrypt

mkdir -p downloads data logs extras/telegram_bot/dashboard_queue/pending extras/telegram_bot/dashboard_queue/processing extras/telegram_bot/dashboard_queue/done extras/telegram_bot/dashboard_queue/failed

case bot in
  bot)
    exec python extras/telegram_bot/main.py
    ;;
  dashboard-api)
    export DASHBOARD_ALBUM_API_LISTEN=0.0.0.0
    export DASHBOARD_ALBUM_API_PORT=8097
    exec python tools/dashboard_album_server.py
    ;;
  shell)
    exec bash
    ;;
  *)
    exec 
    ;;
esac
