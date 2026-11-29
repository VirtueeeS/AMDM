import asyncio
import logging
import re

from creart import it
from telegram import Update
from telegram.error import BadRequest, TelegramError
from telegram.ext import ContextTypes, ConversationHandler, MessageHandler, filters, CommandHandler

from extras.telegram_bot.src.auth import require_admin
from src.config import Config
from src.grpc.manager import WrapperManager

logger = logging.getLogger(__name__)
WAIT_USERNAME = 1
WAIT_PASSWORD = 2
WAIT_2FA = 3
WAIT_VERIFY = 4
LOGIN_TIMEOUT_SECONDS = 300


async def _edit_login_message(message, text: str):
    try:
        await message.edit_text(text)
        return
    except BadRequest as exc:
        if 'message is not modified' in str(exc).lower():
            return
    except TelegramError as exc:
        logger.warning('登录提示编辑失败：%s', type(exc).__name__)
    try:
        await message.reply_text(text)
    except TelegramError as exc:
        logger.warning('登录结果发送失败，可通过 /status 查询：%s', type(exc).__name__)


async def cancel_login_session(user_data: dict):
    session = user_data.pop('login_session', None)
    if not session:
        return
    task = session.get('task')
    if task and not task.done():
        task.cancel()
    if task:
        await asyncio.gather(task, return_exceptions=True)
    future = session.pop('future', None)
    if future and not future.done():
        future.cancel()
    manager = session.pop('manager', None)
    if manager:
        await manager.close()
    session.pop('username', None)


async def _login_result_message(manager) -> str:
    last_status = None
    for _ in range(3):
        manager.status.cache_invalidate()
        try:
            last_status = await asyncio.wait_for(manager.status(), timeout=5)
        except Exception as exc:
            logger.warning('登录后状态确认失败：%s', type(exc).__name__)
        if last_status and last_status.status and last_status.ready:
            regions = ', '.join(last_status.regions) or '未知区服'
            return f'登录成功，Apple Music 本地实例已就绪。\n可用区服：{regions}'
        await asyncio.sleep(1)
    client_count = getattr(last_status, 'client_count', None)
    if client_count == 0:
        detail = 'wrapper 尚未创建登录客户端'
    elif client_count:
        detail = f'检测到 {client_count} 个客户端，但尚未就绪'
    else:
        detail = '暂时无法确认客户端状态'
    return f'登录流程已完成，但 Apple Music 本地实例尚未就绪：{detail}。\n请稍后用 /gstatus 检查；若仍异常，请重新执行 /login。'


async def _run_login(message, session, username: str, password: str):
    manager = session['manager']

    async def on_2fa(_username: str, _password: str):
        future = asyncio.get_running_loop().create_future()
        session['future'] = future
        session['phase'] = '2fa'
        logger.info('Apple Music 登录进入双重验证')
        await _edit_login_message(message, '需要双重验证，请发送设备收到的 6 位验证码；可用 /cancel 取消。')
        try:
            return await future
        finally:
            session.pop('future', None)
            session['phase'] = 'verifying'

    try:
        await asyncio.wait_for(manager.login(username, password, on_2fa), timeout=LOGIN_TIMEOUT_SECONDS)
        result = await _login_result_message(manager)
        it(WrapperManager).status.cache_invalidate()
        logger.info('Apple Music 登录流程完成，已检查实例状态')
    except asyncio.CancelledError:
        logger.info('Apple Music 登录已取消')
        raise
    except asyncio.TimeoutError:
        result = '登录等待超时，已停止本次验证。请重新发送 /login。'
        logger.warning('Apple Music 登录超时')
    except Exception as exc:
        result = f'登录失败（{type(exc).__name__}），请检查账号、验证码及本地 wrapper 状态后重新执行 /login。'
        logger.warning('Apple Music 登录失败：%s', type(exc).__name__)
    finally:
        future = session.pop('future', None)
        if future and not future.done():
            future.cancel()
        await manager.close()
        session.pop('manager', None)
    session['phase'] = 'finished'
    session['result'] = result
    await _edit_login_message(message, result)


@require_admin
async def login_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type != 'private':
        await update.message.reply_text('请在与机器人的私聊中使用 /login，勿在群组发送密码或验证码。')
        return ConversationHandler.END
    await cancel_login_session(context.user_data)
    await update.message.reply_text('正在检查 Apple Music 本地登录端，请稍等…')
    manager = WrapperManager()
    try:
        cfg = it(Config)
        await asyncio.wait_for(manager.init(cfg.instance.url, cfg.instance.secure), timeout=5)
        await asyncio.wait_for(manager.status(), timeout=8)
        await update.message.reply_text('开始登录 Apple Music。\n请发送 Apple ID 账号；如需取消，发送 /cancel。')
    except Exception as exc:
        await manager.close()
        logger.warning('Apple Music 登录端检查失败：%s', type(exc).__name__)
        await update.message.reply_text(f'Apple Music 本地登录端暂时不可用（{type(exc).__name__}）。请检查 wrapper 服务后重试。')
        return ConversationHandler.END
    context.user_data['login_session'] = {'manager': manager, 'phase': 'username'}
    logger.info('Apple Music 登录会话已开始')
    return WAIT_USERNAME


async def login_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = context.user_data.get('login_session')
    if not session:
        return await login_waiting_status(update, context)
    username = update.message.text.strip()
    if not username:
        await update.message.reply_text('账号不能为空，请重新发送 Apple ID 账号。')
        return WAIT_USERNAME
    session['username'] = username
    session['phase'] = 'password'
    await update.message.reply_text('请输入密码；如需取消，发送 /cancel。')
    return WAIT_PASSWORD


async def login_pass(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = context.user_data.get('login_session')
    if not session or not session.get('username'):
        await update.message.reply_text('登录会话已失效，请重新发送 /login。')
        return ConversationHandler.END
    message = await update.message.reply_text('正在验证账号，结果会自动通知；可用 /status 查询或 /cancel 取消。')
    username = session.pop('username')
    session['phase'] = 'verifying'
    session['task'] = asyncio.create_task(_run_login(message, session, username, update.message.text))
    return WAIT_VERIFY


async def login_waiting_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = context.user_data.get('login_session')
    if not session:
        await update.message.reply_text('当前没有进行中的登录验证，请重新发送 /login。')
        return ConversationHandler.END
    phase = session['phase']
    if phase == 'finished':
        await update.message.reply_text(session['result'])
        await cancel_login_session(context.user_data)
        return ConversationHandler.END
    prompts = {
        'username': ('请发送 Apple ID 账号，或用 /cancel 取消。', WAIT_USERNAME),
        'password': ('请发送密码，或用 /cancel 取消。', WAIT_PASSWORD),
        '2fa': ('当前等待设备收到的 6 位验证码，或用 /cancel 取消。', WAIT_2FA),
        'verifying': ('账号仍在验证中，结果会自动通知；可用 /cancel 取消。', WAIT_VERIFY),
    }
    text, state = prompts[phase]
    await update.message.reply_text(text)
    return state


async def login_waiting(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = context.user_data.get('login_session')
    if session and session['phase'] == '2fa':
        return await login_2fa_receive(update, context)
    return await login_waiting_status(update, context)


async def login_2fa_receive(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = context.user_data.get('login_session')
    future = session.get('future') if session else None
    if not future or future.done():
        return await login_waiting_status(update, context)
    code = update.message.text.strip()
    if not re.fullmatch(r'[0-9]{6}', code):
        await update.message.reply_text('验证码应为 6 位数字，请重新发送；或用 /cancel 取消。')
        return WAIT_2FA
    session['phase'] = 'verifying'
    future.set_result(code)
    await update.message.reply_text('验证码已发送，正在验证；结果会自动通知。')
    return WAIT_VERIFY


async def login_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await cancel_login_session(context.user_data)
    await update.message.reply_text('这次登录流程已取消。')
    return ConversationHandler.END


async def shutdown_login_sessions(app):
    for user_data in app.user_data.values():
        await cancel_login_session(user_data)


def get_login_handler():
    return ConversationHandler(
        entry_points=[CommandHandler('login', login_start)],
        states={
            WAIT_USERNAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, login_user)],
            WAIT_PASSWORD: [MessageHandler(filters.TEXT & ~filters.COMMAND, login_pass)],
            WAIT_VERIFY: [MessageHandler(filters.TEXT & ~filters.COMMAND, login_waiting)],
            WAIT_2FA: [MessageHandler(filters.TEXT & ~filters.COMMAND, login_waiting)],
        },
        fallbacks=[
            CommandHandler('cancel', login_cancel),
            CommandHandler('status', login_waiting_status),
            CommandHandler('help', login_waiting_status),
        ],
        allow_reentry=True,
    )
