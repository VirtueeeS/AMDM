#!/usr/bin/env bash
set -euo pipefail
umask 077
STAMP="${1:-$(date +%Y%m%d-%H%M%S)}"
OUT_DIR="/root/migration-packages"
WORK="/tmp/amd-migration-${STAMP}"
ARCHIVE="${OUT_DIR}/applemusicdecrypt-full-${STAMP}.tar.gz"
SHA="${ARCHIVE}.sha256"
mkdir -p "$OUT_DIR"
rm -rf "$WORK"
mkdir -p "$WORK/rootfs/opt" "$WORK/rootfs/etc/systemd/system" "$WORK/rootfs/usr/local/bin" "$WORK/meta"

copy_path() {
  local src="$1" dst="$2"
  if [ -e "$src" ]; then
    mkdir -p "$(dirname "$dst")"
    cp -a "$src" "$dst"
  fi
}

# Project source + live config/state, excluding disposable/heavy dirs.
rsync -aHAX --numeric-ids \
  --exclude='.git/' \
  --exclude='.venv/' \
  --exclude='__pycache__/' \
  --exclude='*.pyc' \
  --exclude='downloads/' \
  --exclude='tmp_upload/' \
  --exclude='.cache/hishel/' \
  /opt/applemusicdecrypt/ "$WORK/rootfs/opt/applemusicdecrypt/"

# Companion source/config.
for d in wrapper wrapper-manager; do
  if [ -d "/opt/$d" ]; then
    rsync -aHAX --numeric-ids \
      --exclude='.git/' --exclude='node_modules/' --exclude='dist/' --exclude='build/' \
      --exclude='target/' --exclude='__pycache__/' --exclude='*.pyc' \
      "/opt/$d/" "$WORK/rootfs/opt/$d/"
  fi
done

# Small Python venv is not copied wholesale; requirements/freeze is captured for rebuild.
if [ -x /opt/qobuz-dl-venv/bin/python ]; then
  /opt/qobuz-dl-venv/bin/python -m pip freeze > "$WORK/meta/qobuz-dl-pip-freeze.txt" || true
fi
if [ -x /opt/applemusicdecrypt/.venv/bin/python ]; then
  /opt/applemusicdecrypt/.venv/bin/python -m pip freeze > "$WORK/meta/applemusicdecrypt-pip-freeze.txt" || true
fi

# Service units and launchers.
for unit in applemusicdecrypt-bot.service wrapper-manager.service rclone-webdavdisk.service; do
  copy_path "/etc/systemd/system/$unit" "$WORK/rootfs/etc/systemd/system/$unit"
done
# Preserve rclone config for WebDAV mount migration when present. Archive permissions are 0600.
copy_path /root/.config/rclone/rclone.conf "$WORK/rootfs/root/.config/rclone/rclone.conf"
copy_path /usr/local/bin/applemusicdecrypt-bot "$WORK/rootfs/usr/local/bin/applemusicdecrypt-bot"
copy_path /usr/local/bin/qobuz-dl "$WORK/rootfs/usr/local/bin/qobuz-dl"

# Docker/openlist/wrapper runtime metadata.
docker ps -a --format '{{json .}}' > "$WORK/meta/docker-ps.jsonl" 2>/dev/null || true
if command -v docker >/dev/null 2>&1; then
  docker inspect openlist wrapper-manager > "$WORK/meta/docker-inspect.json" 2>/dev/null || true
fi
copy_path /etc/openlist "$WORK/rootfs/etc/openlist"

# System inventory.
{
  echo '== date =='; date -Is
  echo '== uname =='; uname -a
  echo '== os-release =='; cat /etc/os-release || true
  echo '== ip =='; hostname -I || true
  echo '== systemctl =='; systemctl is-active applemusicdecrypt-bot.service || true
  echo '== mounts =='; findmnt -R /mnt /opt || true
  echo '== df =='; df -h / /opt /mnt/webdav 2>/dev/null || true
  echo '== commands =='; command -v python3; python3 --version; command -v docker || true; command -v rclone || true; command -v qobuz-dl || true
} > "$WORK/meta/inventory.txt"

# Redacted quick preview for safe sharing.
mkdir -p "$WORK/redacted"
for f in /opt/applemusicdecrypt/config.toml /opt/applemusicdecrypt/extras/telegram_bot/config.toml; do
  if [ -f "$f" ]; then
    sed -E 's/(token|password|authToken|username|BOT_TOKEN)([[:space:]]*=)[[:space:]]*"?[^"]+"?/\1\2 "REDACTED"/Ig' "$f" > "$WORK/redacted/$(basename $(dirname "$f"))-$(basename "$f")" || true
  fi
done
cp -a /opt/applemusicdecrypt/deploy/migration/manifest.txt "$WORK/manifest.txt" 2>/dev/null || true
cp -a /opt/applemusicdecrypt/deploy/migration/env.template "$WORK/env.template" 2>/dev/null || true

# Restore scripts are included inside package.
cp -a /opt/applemusicdecrypt/deploy/migration/restore.sh "$WORK/restore.sh"
cp -a /opt/applemusicdecrypt/deploy/migration/post-restore-check.sh "$WORK/post-restore-check.sh"
chmod +x "$WORK/restore.sh" "$WORK/post-restore-check.sh"

tar -C "$WORK" -czf "$ARCHIVE" .
sha256sum "$ARCHIVE" > "$SHA"
chmod 600 "$ARCHIVE" "$SHA"
rm -rf "$WORK"
echo "$ARCHIVE"
cat "$SHA"
