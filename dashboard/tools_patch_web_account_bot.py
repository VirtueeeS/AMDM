from pathlib import Path

handler = Path('/opt/applemusicdecrypt/extras/telegram_bot/src/handlers/web_account.py')
handler.write_text(r'''import re

from telegram import Update
from telegram.ext import ContextTypes

from extras.telegram_bot.src.auth import check_auth
from extras.telegram_bot.src.db import user_db

USERNAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{2,31}$")


@check_auth
async def web_register_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if len(context.args or []) < 2:
        await update.message.reply_text(
            "用法：/web_register 用户名 密码\n"
            "用户名 3-32 位，可用字母、数字、下划线、点和横线。\n"
            "密码至少 8 位。Web 只允许已通过 bot 注册的账号登录。"
        )
        return
    username = context.args[0].strip()
    password = " ".join(context.args[1:]).strip()
    if not USERNAME_RE.match(username):
        await update.message.reply_text("用户名格式不正确。请使用 3-32 位字母、数字、下划线、点或横线。")
        return
    if len(password) < 8:
        await update.message.reply_text("密码至少需要 8 位。")
        return
    ok, message = await user_db.create_or_update_web_account(
        telegram_user_id=update.effective_user.id,
        username=username,
        password=password,
        role="admin" if update.effective_user.id in __import__('extras.telegram_bot.src.auth', fromlist=['is_admin']).is_admin.__globals__['bot_config'].system.admin_ids else "user",
    )
    await update.message.reply_text(message)


@check_auth
async def web_password_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("用法：/web_password 新密码")
        return
    password = " ".join(context.args).strip()
    if len(password) < 8:
        await update.message.reply_text("密码至少需要 8 位。")
        return
    ok, message = await user_db.update_web_password(update.effective_user.id, password)
    await update.message.reply_text(message)


@check_auth
async def web_account_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    account = await user_db.get_web_account_by_tg(update.effective_user.id)
    if not account:
        await update.message.reply_text("你还没有 Web 账号。使用 /web_register 用户名 密码 创建。")
        return
    status = "启用" if account.get("enabled") else "禁用"
    await update.message.reply_text(
        f"Web 账号：{account.get('username')}\n"
        f"状态：{status}\n"
        f"角色：{account.get('role') or 'user'}"
    )
''')

path = Path('/opt/applemusicdecrypt/extras/telegram_bot/src/db.py')
text = path.read_text()
if 'import hashlib' not in text:
    text = text.replace('import asyncio\n', 'import asyncio\nimport hashlib\nimport hmac\nimport secrets\nimport time\n', 1)

if 'CREATE TABLE IF NOT EXISTS web_accounts' not in text:
    marker = '            cursor.execute(\n                """\n                CREATE TABLE IF NOT EXISTS task_events ('
    insert = '''            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS web_accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    telegram_user_id INTEGER NOT NULL UNIQUE,
                    username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'user',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    last_login_at INTEGER
                )
                """
            )
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_web_accounts_username ON web_accounts(username)")
'''
    text = text.replace(marker, insert + marker, 1)

methods = r'''
    @staticmethod
    def _hash_web_password(password: str, *, salt: str | None = None) -> str:
        salt = salt or secrets.token_hex(16)
        rounds = 200_000
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), rounds).hex()
        return f"pbkdf2_sha256${rounds}${salt}${digest}"

    @staticmethod
    def _verify_web_password(password: str, encoded: str) -> bool:
        try:
            scheme, rounds, salt, digest = encoded.split("$", 3)
            if scheme != "pbkdf2_sha256":
                return False
            check = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(rounds)).hex()
            return hmac.compare_digest(check, digest)
        except Exception:
            return False

    async def create_or_update_web_account(self, telegram_user_id: int, username: str, password: str, role: str = "user") -> tuple[bool, str]:
        now = int(time.time())
        password_hash = self._hash_web_password(password)
        async with self.lock:
            try:
                with sqlite3.connect(self.path) as conn:
                    conn.row_factory = sqlite3.Row
                    existing = conn.execute("SELECT telegram_user_id FROM web_accounts WHERE username=? AND telegram_user_id<>?", (username, telegram_user_id)).fetchone()
                    if existing:
                        return False, "这个用户名已被其他用户使用。"
                    conn.execute(
                        """
                        INSERT INTO web_accounts (telegram_user_id, username, password_hash, role, enabled, created_at, updated_at)
                        VALUES (?, ?, ?, ?, 1, ?, ?)
                        ON CONFLICT(telegram_user_id) DO UPDATE SET
                            username=excluded.username,
                            password_hash=excluded.password_hash,
                            role=excluded.role,
                            enabled=1,
                            updated_at=excluded.updated_at
                        """,
                        (telegram_user_id, username, password_hash, role or "user", now, now),
                    )
                    conn.commit()
                return True, f"Web 账号已创建/更新：{username}。现在可以在网页用用户名和密码登录。"
            except sqlite3.OperationalError as exc:
                return False, f"Web 账号表尚未初始化，请稍后重试：{exc}"

    async def update_web_password(self, telegram_user_id: int, password: str) -> tuple[bool, str]:
        now = int(time.time())
        password_hash = self._hash_web_password(password)
        async with self.lock:
            with sqlite3.connect(self.path) as conn:
                cur = conn.execute(
                    "UPDATE web_accounts SET password_hash=?, updated_at=? WHERE telegram_user_id=? AND enabled=1",
                    (password_hash, now, telegram_user_id),
                )
                conn.commit()
                if cur.rowcount <= 0:
                    return False, "你还没有启用的 Web 账号。先使用 /web_register 用户名 密码。"
        return True, "Web 登录密码已更新。"

    async def get_web_account_by_tg(self, telegram_user_id: int) -> dict | None:
        async with self.lock:
            with sqlite3.connect(self.path) as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute("SELECT telegram_user_id, username, role, enabled, created_at, updated_at, last_login_at FROM web_accounts WHERE telegram_user_id=?", (telegram_user_id,)).fetchone()
                return self._row_to_dict(row)

    def verify_web_account_sync(self, username: str, password: str) -> dict:
        with sqlite3.connect(self.path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM web_accounts WHERE username=?", (username,)).fetchone()
            if not row or not row["enabled"]:
                return {"ok": False, "error": "账号不存在或已禁用"}
            if not self._verify_web_password(password, row["password_hash"]):
                return {"ok": False, "error": "用户名或密码错误"}
            conn.execute("UPDATE web_accounts SET last_login_at=? WHERE id=?", (int(time.time()), row["id"]))
            conn.commit()
            return {"ok": True, "telegram_user_id": row["telegram_user_id"], "username": row["username"], "role": row["role"]}

'''
if 'def verify_web_account_sync' not in text:
    idx = text.rfind('\n\nuser_db = UserDB()')
    text = text[:idx] + '\n' + methods + text[idx:]
path.write_text(text)

main = Path('/opt/applemusicdecrypt/extras/telegram_bot/main.py')
mt = main.read_text()
if 'web_register_handler' not in mt:
    mt = mt.replace('from extras.telegram_bot.src.handlers.qobuz import qdl_handler\n', 'from extras.telegram_bot.src.handlers.qobuz import qdl_handler\nfrom extras.telegram_bot.src.handlers.web_account import web_register_handler, web_password_handler, web_account_handler\n', 1)
    mt = mt.replace('        BotCommand("settings", "打开个人设置"),\n', '        BotCommand("settings", "打开个人设置"),\n        BotCommand("web_register", "创建或更新 Web 登录账号"),\n        BotCommand("web_password", "修改 Web 登录密码"),\n        BotCommand("web_account", "查看 Web 账号状态"),\n', 1)
    mt = mt.replace('    app.add_handler(CommandHandler("qdl", qdl_handler))\n', '    app.add_handler(CommandHandler("qdl", qdl_handler))\n    app.add_handler(CommandHandler("web_register", web_register_handler))\n    app.add_handler(CommandHandler("web_password", web_password_handler))\n    app.add_handler(CommandHandler("web_account", web_account_handler))\n', 1)
main.write_text(mt)
print('web account bot side patched')
