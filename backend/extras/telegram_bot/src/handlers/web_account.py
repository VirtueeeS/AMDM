import re

from telegram import Update
from telegram.ext import ContextTypes

from extras.telegram_bot.src.auth import check_auth
from extras.telegram_bot.src.db import user_db

USERNAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{2,31}$")


@check_auth
async def web_register_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if len(context.args or []) < 2:
        await update.message.reply_text(
            "用法：/sign 用户名 密码 或 /web_register 用户名 密码\n"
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
        await update.message.reply_text("用法：/password 新密码")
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
        await update.message.reply_text("你还没有 Web 账号。使用 /sign 用户名 密码 创建。")
        return
    status = "启用" if account.get("enabled") else "禁用"
    await update.message.reply_text(
        f"Web 账号：{account.get('username')}\n"
        f"状态：{status}\n"
        f"角色：{account.get('role') or 'user'}"
    )
