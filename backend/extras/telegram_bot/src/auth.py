from functools import wraps

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatMemberStatus
from telegram.ext import ContextTypes

from extras.telegram_bot.src.config import bot_config
from extras.telegram_bot.src.db import user_db


def is_admin(user_id: int) -> bool:
    return user_id in bot_config.system.admin_ids


def require_admin(func):
    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE, *args, **kwargs):
        user_id = update.effective_user.id
        if not is_admin(user_id):
            await update.message.reply_text("这个命令只有管理员可以使用。")
            return None
        return await func(update, context, *args, **kwargs)

    return wrapper



async def is_required_group_member(context: ContextTypes.DEFAULT_TYPE, user_id: int) -> bool:
    required_group = (bot_config.system.required_group or "").strip()
    if not required_group:
        return True
    try:
        member = await context.bot.get_chat_member(required_group, user_id)
    except Exception:
        return False
    return member.status in {
        ChatMemberStatus.MEMBER,
        ChatMemberStatus.ADMINISTRATOR,
        ChatMemberStatus.OWNER,
    }


def required_group_reply() -> tuple[str, dict]:
    link = (bot_config.system.required_group_link or "").strip()
    if not link:
        return "请先加入指定群组后再使用机器人。", {}
    markup = InlineKeyboardMarkup([[InlineKeyboardButton("加入群组", url=link)]])
    return "请先加入指定群组后再使用机器人。", {"reply_markup": markup}


def check_auth(func):
    """
    Checks if a user can use normal commands based on whitelist/blacklist.
    """

    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE, *args, **kwargs):
        user_id = update.effective_user.id

        if is_admin(user_id):
            return await func(update, context, *args, **kwargs)

        if user_db.is_blacklisted(user_id):
            await update.message.reply_text("你已被加入黑名单，暂时不能使用这个机器人。")
            return None

        if bot_config.system.whitelist_mode and not user_db.is_whitelisted(user_id):
            await update.message.reply_text("当前开启了白名单模式，你暂时没有使用权限。")
            return None

        if not await is_required_group_member(context, user_id):
            text, kwargs = required_group_reply()
            await update.message.reply_text(text, **kwargs)
            return None

        return await func(update, context, *args, **kwargs)

    return wrapper
