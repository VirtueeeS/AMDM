#!/usr/bin/env bash
set -euo pipefail
if [ "$(id -u)" != "0" ]; then echo "Run as root" >&2; exit 1; fi
ARCHIVE="${1:-}"
if [ -z "$ARCHIVE" ] || [ ! -f "$ARCHIVE" ]; then
  echo "Usage: bash restore.sh /path/applemusicdecrypt-full-YYYYmmdd-HHMMSS.tar.gz" >&2
  exit 1
fi
WORK="/tmp/amd-restore-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$WORK"
tar -C "$WORK" -xzf "$ARCHIVE"

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y git curl ca-certificates rsync python3 python3-venv python3-pip ffmpeg sqlite3 rclone docker.io docker-compose-plugin
systemctl enable --now docker

systemctl stop applemusicdecrypt-bot.service 2>/dev/null || true
mkdir -p /opt /root/.config/rclone
rsync -aHAX --numeric-ids "$WORK/rootfs/opt/" /opt/
rsync -aHAX --numeric-ids "$WORK/rootfs/etc/systemd/system/" /etc/systemd/system/ 2>/dev/null || true
rsync -aHAX --numeric-ids "$WORK/rootfs/usr/local/bin/" /usr/local/bin/ 2>/dev/null || true
rsync -aHAX --numeric-ids "$WORK/rootfs/root/" /root/ 2>/dev/null || true
chmod 600 /root/.config/rclone/rclone.conf 2>/dev/null || true
chmod +x /usr/local/bin/applemusicdecrypt-bot /usr/local/bin/qobuz-dl 2>/dev/null || true

cd /opt/applemusicdecrypt
python3 -m venv .venv
.venv/bin/python -m pip install -U pip wheel setuptools
if [ -f "$WORK/meta/applemusicdecrypt-pip-freeze.txt" ]; then
  .venv/bin/python -m pip install -r "$WORK/meta/applemusicdecrypt-pip-freeze.txt" || true
fi
if ! .venv/bin/python - <<'PY'
import telegram, httpx, mutagen, pydantic, regex, creart
PY
then
  if [ -f requirements.txt ]; then
    .venv/bin/python -m pip install -r requirements.txt
  elif [ -f pyproject.toml ]; then
    .venv/bin/python -m pip install poetry
    .venv/bin/python -m poetry install --no-interaction --with telegram_bot || true
  fi
  .venv/bin/python -m pip install python-telegram-bot mutagen httpx tenacity tomlkit pydantic regex creart loguru grpcio grpcio-tools hishel anysqlite pillow || true
fi

python3 -m venv /opt/qobuz-dl-venv
/opt/qobuz-dl-venv/bin/python -m pip install -U pip wheel setuptools
if [ -f "$WORK/meta/qobuz-dl-pip-freeze.txt" ]; then
  /opt/qobuz-dl-venv/bin/python -m pip install -r "$WORK/meta/qobuz-dl-pip-freeze.txt" || /opt/qobuz-dl-venv/bin/python -m pip install qobuz-dl
else
  /opt/qobuz-dl-venv/bin/python -m pip install qobuz-dl
fi
cat > /usr/local/bin/qobuz-dl <<'SH'
#!/usr/bin/env bash
exec /opt/qobuz-dl-venv/bin/qobuz-dl "$@"
SH
chmod +x /usr/local/bin/qobuz-dl

cat > /usr/local/bin/applemusicdecrypt-bot <<'SH'
#!/usr/bin/env bash
cd /opt/applemusicdecrypt
exec /opt/applemusicdecrypt/.venv/bin/python extras/telegram_bot/main.py
SH
chmod +x /usr/local/bin/applemusicdecrypt-bot

# Recreate wrapper-manager if compose exists.
if [ -d /opt/wrapper-manager ]; then
  cd /opt/wrapper-manager
  if [ -f docker-compose.yml ] || [ -f compose.yml ] || [ -f docker-compose.yaml ]; then
    docker compose up -d || true
  fi
fi

systemctl daemon-reload
systemctl enable applemusicdecrypt-bot.service
systemctl restart applemusicdecrypt-bot.service
bash "$WORK/post-restore-check.sh" || true
echo "Restore finished. If WebDAV/rclone requires host-specific credentials, configure /root/amd-migration.env or rclone config, then restart services."
