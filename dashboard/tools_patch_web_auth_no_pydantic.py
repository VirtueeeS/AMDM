from pathlib import Path

path = Path('/opt/applemusicdecrypt/extras/telegram_bot/src/db.py')
text = path.read_text()
old = '''    def verify_web_account_sync(self, username: str, password: str) -> dict:
        from extras.telegram_bot.src.config import bot_config
        with sqlite3.connect(self.path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM web_accounts WHERE username=?", (username,)).fetchone()
            if not row or not row["enabled"]:
                return {"ok": False, "error": "账号不存在或已禁用"}
            if not self._verify_web_password(password, row["password_hash"]):
                return {"ok": False, "error": "用户名或密码错误"}
            tg_id = int(row["telegram_user_id"])
            if tg_id not in bot_config.system.admin_ids:
                blacklisted = conn.execute("SELECT 1 FROM lists WHERE user_id=? AND list_type='blacklist'", (tg_id,)).fetchone()
                if blacklisted:
                    return {"ok": False, "error": "Telegram 用户已被禁用"}
                if bot_config.system.whitelist_mode:
                    whitelisted = conn.execute("SELECT 1 FROM lists WHERE user_id=? AND list_type='whitelist'", (tg_id,)).fetchone()
                    if not whitelisted:
                        return {"ok": False, "error": "Telegram 用户不在白名单"}
            conn.execute("UPDATE web_accounts SET last_login_at=? WHERE id=?", (int(time.time()), row["id"]))
            conn.commit()
            return {"ok": True, "telegram_user_id": row["telegram_user_id"], "username": row["username"], "role": row["role"]}
'''
new = '''    def verify_web_account_sync(self, username: str, password: str) -> dict:
        admin_ids = set()
        whitelist_mode = False
        try:
            import tomllib
            config_path = os.path.join(CURRENT_DIR, "config.toml")
            with open(config_path, "rb") as f:
                config = tomllib.load(f)
            system = config.get("system") or {}
            admin_ids = {int(item) for item in system.get("admin_ids") or []}
            whitelist_mode = bool(system.get("whitelist_mode"))
        except Exception:
            pass
        with sqlite3.connect(self.path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM web_accounts WHERE username=?", (username,)).fetchone()
            if not row or not row["enabled"]:
                return {"ok": False, "error": "账号不存在或已禁用"}
            if not self._verify_web_password(password, row["password_hash"]):
                return {"ok": False, "error": "用户名或密码错误"}
            tg_id = int(row["telegram_user_id"])
            if tg_id not in admin_ids:
                blacklisted = conn.execute("SELECT 1 FROM lists WHERE user_id=? AND list_type='blacklist'", (tg_id,)).fetchone()
                if blacklisted:
                    return {"ok": False, "error": "Telegram 用户已被禁用"}
                if whitelist_mode:
                    whitelisted = conn.execute("SELECT 1 FROM lists WHERE user_id=? AND list_type='whitelist'", (tg_id,)).fetchone()
                    if not whitelisted:
                        return {"ok": False, "error": "Telegram 用户不在白名单"}
            conn.execute("UPDATE web_accounts SET last_login_at=? WHERE id=?", (int(time.time()), row["id"]))
            conn.commit()
            return {"ok": True, "telegram_user_id": row["telegram_user_id"], "username": row["username"], "role": row["role"]}
'''
if old not in text:
    raise SystemExit('verify block not found')
path.write_text(text.replace(old, new, 1))
print('web auth pydantic-free permission check patched')
