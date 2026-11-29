import asyncio
import sys
from pathlib import Path

# Add project root to sys.path to allow execution via `poetry run python extras/telegram_bot/main.py`
project_root = Path(__file__).resolve().parent.parent.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

from creart import it, add_creator

from src.logger import LoggerCreator

add_creator(LoggerCreator)
from src.config import ConfigCreator

add_creator(ConfigCreator)
from src.api import APICreator

add_creator(APICreator)
from src.grpc.manager import WMCreator

add_creator(WMCreator)
from src.measurer import MeasurerCreator

add_creator(MeasurerCreator)

from telegram.ext import ApplicationBuilder, CommandHandler, CallbackQueryHandler
from telegram import Update, BotCommand, BotCommandScopeAllPrivateChats, BotCommandScopeChat
from extras.telegram_bot.src.config import bot_config
from extras.telegram_bot.src.handlers.download import dl_handler, status_handler, quality_handler, quota_handler
from extras.telegram_bot.src.handlers.qobuz import qdl_handler
from extras.telegram_bot.src.handlers.deezer import ddl_handler
from extras.telegram_bot.src.handlers.web_account import web_register_handler, web_password_handler, web_account_handler
from extras.telegram_bot.src.handlers.login import get_login_handler, shutdown_login_sessions
from extras.telegram_bot.src.handlers.admin import (
    logout_handler,
    whitelist_handler,
    blacklist_handler,
    gstatus_handler,
    instance_handler,
    tasks_handler,
    tg_download_handler,
)
from extras.telegram_bot.src.handlers.settings import settings_handler, settings_callback
from extras.telegram_bot.src.instance_switch import load_instance_mode, load_selected_alias, set_runtime_instance_mode, switch_instance


async def start_handler(update: Update, context):
    user_id = update.effective_user.id
    await update.message.reply_text(
        f"你好，欢迎使用 Apple Music 下载机器人。\n"
        f"你的 Telegram ID：{user_id}\n\n"
        "常用命令：\n"
        "/dl <链接>  下载歌曲 / 专辑 / 歌单\n"
        "/status  查看当前任务进度\n"
        "/quota  查看今日和本周剩余次数\n"
        "/quality <链接>  查看某首歌可用的音质\n"
        "/settings  打开个人设置\n"
        "/sign 或 /web_register 用户名 密码  创建或更新 Web 登录账号\n"
        "/password 新密码  修改 Web 登录密码\n"
        "/account  查看 Web 账号状态"
    )


async def sync_bot_commands(app):
    user_commands = [
        BotCommand("start", "查看欢迎说明和常用功能"),
        BotCommand("dl", "下载 Apple Music 歌曲、专辑或歌单"),
        BotCommand("status", "查看当前任务进度"),
        BotCommand("quota", "查看今日和本周剩余次数"),
        BotCommand("quality", "查看歌曲可用音质"),
        BotCommand("settings", "打开个人设置"),
        BotCommand("sign", "用法：/sign 用户名 密码"),
        BotCommand("web_register", "创建或更新 Web 登录账号"),
        BotCommand("register", "创建或更新 Web 登录账号"),
        BotCommand("password", "用法：/password 新密码"),
        BotCommand("account", "查看 Web 账号状态"),
    ]

    admin_commands = user_commands + [
        BotCommand("login", "登录 Apple Music 账号"),
        BotCommand("logout", "退出指定 Apple Music 账号"),
        BotCommand("gstatus", "查看机器人全局状态"),
        BotCommand("instance", "切换、测试或设置实例模式"),
        BotCommand("whitelist", "管理白名单用户"),
        BotCommand("blacklist", "管理黑名单用户"),
        BotCommand("tasks", "查看所有任务和单任务详情"),
        BotCommand("tg_download", "开启或关闭 TG 内下载"),
    ]

    await app.bot.set_my_commands(user_commands, scope=BotCommandScopeAllPrivateChats())
    for admin_id in bot_config.system.admin_ids:
        try:
            await app.bot.set_my_commands(admin_commands, scope=BotCommandScopeChat(chat_id=admin_id))
        except Exception as e:
            print(f"Failed to sync admin commands for {admin_id}: {e}")


from src.api import WebAPI
from src.config import Config
from src.rip import Ripper
from src.utils import run_sync
from extras.telegram_bot.src.db import user_db
from extras.telegram_bot.src.upload import UploadWorker
from extras.telegram_bot.src.dashboard_download_queue import dashboard_queue_worker


async def post_init(app):
    try:
        await run_sync(it(WebAPI).init)
        app.bot_data['webapi_init_error'] = None
    except Exception as e:
        app.bot_data['webapi_init_error'] = str(e)
        print(f"Apple Music WebAPI init failed; bot will continue for non-AM handlers: {e}")
    await user_db.load_initial()
    await sync_bot_commands(app)

    # Keep cover images so uploads include album artwork files; still skip standalone lyric files to avoid clutter.
    it(Config).download.saveCover = True
    it(Config).download.saveLyrics = False

    ripper = Ripper()
    app.bot_data['ripper'] = ripper
    app.bot_data['request_lock'] = asyncio.Lock()
    set_runtime_instance_mode(app, load_instance_mode(), persist=False)

    upload_worker = UploadWorker(app.bot)
    upload_worker.start()
    app.bot_data['upload_worker'] = upload_worker

    dashboard_queue_task = asyncio.create_task(dashboard_queue_worker(app))
    app.bot_data['dashboard_queue_task'] = dashboard_queue_task

    startup_alias = load_selected_alias()
    try:
        instance_meta = await switch_instance(app, startup_alias)
        if instance_meta.get('ready'):
            app.bot_data['instance_init_error'] = None
            print(f"Instance initialized: {startup_alias}")
        else:
            client_count = instance_meta.get('client_count')
            detail = 'no logged-in client' if client_count == 0 else 'instance not ready'
            app.bot_data['instance_init_error'] = detail
            print(f"Apple Music instance connected but unavailable: {detail}")
    except Exception as e:
        app.bot_data['instance_init_error'] = str(e)
        print(f"Failed to init saved instance {startup_alias}; non-AM handlers will remain available: {e}")

    from src.rip import DownloadManager
    from extras.telegram_bot.src.handlers.notifications import handle_task_complete

    original_unregister = DownloadManager.unregister_task

    async def hooked_unregister(self, task):
        try:
            await handle_task_complete(task, upload_worker)
            try:
                from src.task import Status
                if task.status == Status.DONE:
                    import subprocess
                    subprocess.Popen(['/opt/applemusicdecrypt/.venv/bin/python', '/opt/applemusicdecrypt/tools/notify_dashboard_index_sync.py'])
            except Exception as sync_error:
                print(f"Dashboard index sync hook error: {sync_error}")
        except Exception as e:
            print(f"Hook error: {e}")
        await original_unregister(self, task)

    DownloadManager.unregister_task = hooked_unregister

    print("Bot Services Initialized.")


async def post_shutdown(app):
    await shutdown_login_sessions(app)
    upload_worker = app.bot_data.get('upload_worker')
    if upload_worker:
        upload_worker.stop()

    dashboard_queue_task = app.bot_data.get('dashboard_queue_task')
    if dashboard_queue_task and not dashboard_queue_task.done():
        dashboard_queue_task.cancel()
        try:
            await dashboard_queue_task
        except asyncio.CancelledError:
            pass
        except Exception:
            pass

    decrypt_task = app.bot_data.get('decrypt_task')
    if decrypt_task and not decrypt_task.done():
        decrypt_task.cancel()
        try:
            await decrypt_task
        except asyncio.CancelledError:
            pass
        except Exception:
            pass


def main():
    builder = ApplicationBuilder().concurrent_updates(False).post_init(post_init).post_shutdown(post_shutdown)
    if bot_config.bot.token:
        builder = builder.token(bot_config.bot.token)
    if bot_config.bot.base_url:
        builder = builder.base_url(bot_config.bot.base_url)

    app = builder.build()

    app.add_handler(CommandHandler("start", start_handler, block=False))
    app.add_handler(CommandHandler("dl", dl_handler, block=False))
    app.add_handler(CommandHandler("qdl", qdl_handler, block=False))
    app.add_handler(CommandHandler("ddl", ddl_handler, block=False))
    app.add_handler(CommandHandler("sign", web_register_handler, block=False))
    app.add_handler(CommandHandler("web_register", web_register_handler, block=False))
    app.add_handler(CommandHandler("register", web_register_handler, block=False))
    app.add_handler(CommandHandler("password", web_password_handler, block=False))
    app.add_handler(CommandHandler("account", web_account_handler, block=False))
    app.add_handler(get_login_handler())
    app.add_handler(CommandHandler("logout", logout_handler, block=False))
    app.add_handler(CommandHandler("status", status_handler, block=False))
    app.add_handler(CommandHandler("quota", quota_handler, block=False))
    app.add_handler(CommandHandler("quality", quality_handler, block=False))
    app.add_handler(CommandHandler("whitelist", whitelist_handler, block=False))
    app.add_handler(CommandHandler("blacklist", blacklist_handler, block=False))
    app.add_handler(CommandHandler("gstatus", gstatus_handler, block=False))
    app.add_handler(CommandHandler("instance", instance_handler, block=False))
    app.add_handler(CommandHandler("tasks", tasks_handler, block=False))
    app.add_handler(CommandHandler("tg_download", tg_download_handler, block=False))
    app.add_handler(CommandHandler("settings", settings_handler, block=False))
    app.add_handler(CallbackQueryHandler(settings_callback))

    print("Bot application built successfully. Starting polling...")
    app.run_polling()


if __name__ == '__main__':
    main()
