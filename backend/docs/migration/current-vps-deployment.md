# Current VPS deployment notes

This document records the deployment-specific pieces that are useful when migrating the current AppleMusicDecrypt bot setup.

## Runtime paths

- Project: `/opt/applemusicdecrypt`
- Bot systemd unit: `/etc/systemd/system/applemusicdecrypt-bot.service`
- Bot service name: `applemusicdecrypt-bot.service`
- Telegram bot database: `/opt/applemusicdecrypt/extras/telegram_bot/bot_database.db` (runtime data, intentionally not committed)
- Instance runtime state: `/opt/applemusicdecrypt/extras/telegram_bot/instance_state.json` (runtime data, intentionally not committed)
- WebDAV mount point: `/mnt/webdav`
- WebDAV rclone remote name: `webdavdisk:`
- WebDAV systemd unit: `/etc/systemd/system/rclone-webdavdisk.service`

## Current behavior expected after migration

- Telegram bot uses a normal FIFO queue.
- Regular users have `/dl` limits: daily `5`, weekly `20`.
- Admin can inspect tasks with `/tasks` and `/tasks <task_id>`.
- Public wrapper instances should stay disabled for normal operation.
- Instance mode should be manual/local by default; see `extras/telegram_bot/instance_state.example.json`.
- Cross-storefront metadata mapping is enabled in config examples and maps display metadata to JP where possible.

## Files intentionally not committed

The following files contain runtime state or secrets and must be recreated on the target VPS:

- `config.toml`
- `extras/telegram_bot/config.toml`
- `extras/telegram_bot/bot_database.db`
- `extras/telegram_bot/instance_state.json`
- `/root/.config/rclone/rclone.conf`

## Migration checklist

1. Clone this repository on the new VPS.
2. Create `config.toml` and `extras/telegram_bot/config.toml` from local private backups or examples.
3. Put Telegram bot token/admin IDs only into the private bot config, not into Git.
4. Install and configure wrapper/wrapper-manager as before.
5. If WebDAV is needed, configure `rclone` remote `webdavdisk:` and install `deploy/systemd/rclone-webdavdisk.service.template` as `/etc/systemd/system/rclone-webdavdisk.service`.
6. Install `deploy/systemd/applemusicdecrypt-bot.service` as `/etc/systemd/system/applemusicdecrypt-bot.service`.
7. Run:

```bash
systemctl daemon-reload
systemctl enable --now rclone-webdavdisk.service
systemctl enable --now applemusicdecrypt-bot.service
```

8. Verify:

```bash
systemctl status applemusicdecrypt-bot.service --no-pager
systemctl status rclone-webdavdisk.service --no-pager
journalctl -u applemusicdecrypt-bot.service -n 80 --no-pager
mount | grep /mnt/webdav
```
