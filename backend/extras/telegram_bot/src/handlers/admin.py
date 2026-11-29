from datetime import datetime
import time
from zoneinfo import ZoneInfo

from telegram import Update
from telegram.ext import ContextTypes

from extras.telegram_bot.src.auth import require_admin
from extras.telegram_bot.src.tg_download_gate import set_tg_download_enabled, tg_download_enabled
from extras.telegram_bot.src.config import bot_config
from extras.telegram_bot.src.db import user_db
from extras.telegram_bot.src.task_monitor import (
    build_task_groups,
    filter_task_groups,
    filter_task_rows,
    format_filtered_task_panel,
    format_task_groups_panel,
    format_task_panel,
)
from extras.telegram_bot.src.instance_switch import (
    get_instance_catalog,
    get_runtime_instance_meta,
    get_runtime_instance_mode,
    probe_instance,
    set_runtime_instance_mode,
    switch_instance,
    load_disabled_aliases,
    set_alias_disabled,
)
from src.grpc.manager import WrapperManager
from src.task import Status
from creart import it


@require_admin
async def tg_download_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args or context.args[0].lower() in {"status", "state"}:
        state = "开启" if tg_download_enabled() else "关闭"
        await update.message.reply_text(f"TG 下载当前：{state}。用法：/tg_download on|off|status")
        return
    action = context.args[0].lower()
    if action in {"on", "enable", "enabled", "1", "true"}:
        set_tg_download_enabled(True)
        await update.message.reply_text("已开启 TG 内下载。")
        return
    if action in {"off", "disable", "disabled", "0", "false"}:
        set_tg_download_enabled(False)
        await update.message.reply_text("已关闭 TG 内下载。用户请改用 Web 页面提交下载任务。")
        return
    await update.message.reply_text("参数不对，用法：/tg_download on|off|status")


def _fmt_ts(timestamp: int | None) -> str:
    if not timestamp:
        return '-'
    return datetime.fromtimestamp(timestamp, ZoneInfo('Asia/Hong_Kong')).strftime('%m-%d %H:%M:%S')


def _task_title(row: dict) -> str:
    artist = row.get('artist') or '未知歌手'
    title = row.get('title') or row.get('song_id') or '未命名任务'
    return f"{artist} - {title}"


def _format_task_line(row: dict) -> str:
    detail = row.get('status_detail') or row.get('status') or '未知状态'
    base = (
        f"- {row['task_id']} | {detail}\n"
        f"  {_task_title(row)}\n"
        f"  用户 {row['user_id']} | 区 {row['storefront']} | 音质 {row['codec']} | 实例 {row['instance_alias']} | 更新 {_fmt_ts(row.get('updated_at'))}"
    )
    if row.get('error'):
        base += f"\n  原因：{row['error']}"
    return base


def _format_task_events(events: list[dict]) -> str:
    if not events:
        return '无事件记录'
    return '\n'.join(
        f"- {_fmt_ts(event.get('created_at'))} | {event.get('event')} | {event.get('detail') or '-'}"
        for event in events
    )


@require_admin
async def logout_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("用法：/logout <Apple ID 邮箱或账号>")
        return

    username = context.args[0]
    try:
        await it(WrapperManager).logout(username)
        await update.message.reply_text(f"已退出账号：{username}")
        it(WrapperManager).status.cache_invalidate()
    except Exception as e:
        await update.message.reply_text(f"退出登录失败：{e}")


@require_admin
async def whitelist_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("用法：/whitelist <add/remove> <user_id>")
        return
    action = context.args[0]
    try:
        target_id = int(context.args[1])
        if action == "add":
            await user_db.add_whitelist(target_id)
            await update.message.reply_text(f"已把 {target_id} 加入白名单。")
        elif action == "remove":
            await user_db.remove_whitelist(target_id)
            await update.message.reply_text(f"已把 {target_id} 从白名单移除。")
        else:
            await update.message.reply_text("参数不对，用法：/whitelist <add/remove> <user_id>")
    except Exception:
        await update.message.reply_text("参数不对，用法：/whitelist <add/remove> <user_id>")


@require_admin
async def blacklist_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("用法：/blacklist <add/remove> <user_id>")
        return
    action = context.args[0]
    try:
        target_id = int(context.args[1])
        if action == "add":
            await user_db.add_blacklist(target_id)
            await update.message.reply_text(f"已把 {target_id} 加入黑名单。")
        elif action == "remove":
            await user_db.remove_blacklist(target_id)
            await update.message.reply_text(f"已把 {target_id} 从黑名单移除。")
        else:
            await update.message.reply_text("参数不对，用法：/blacklist <add/remove> <user_id>")
    except Exception:
        await update.message.reply_text("参数不对，用法：/blacklist <add/remove> <user_id>")


@require_admin
async def tasks_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    def upload_queue_size() -> int:
        worker = context.bot_data.get("upload_worker")
        return worker.queue.qsize() if worker else 0

    async def recent_rows(limit: int = 500) -> list[dict]:
        return await user_db.list_task_runs(limit=limit)

    if not context.args:
        rows = await recent_rows()
        if not rows:
            await update.message.reply_text('当前数据库里还没有任务记录。')
            return
        await update.message.reply_text(format_task_panel(rows, [], upload_queue_size=upload_queue_size()))
        return

    action = context.args[0].strip().lower()
    if action in {"active", "recent", "failed", "am", "qobuz", "stale"}:
        rows = await recent_rows()
        title = {
            "active": "进行中任务",
            "recent": "最近完成/失败任务",
            "failed": "失败任务",
            "am": "Apple Music 任务",
            "qobuz": "Qobuz 任务",
            "stale": "疑似卡住任务",
        }[action]
        groups = build_task_groups(rows)
        if action == "active":
            groups = filter_task_groups(groups, status="active")
        elif action == "recent":
            groups = filter_task_groups(groups, status="recent")
        elif action == "failed":
            groups = filter_task_groups(groups, status="failed")
        elif action == "am":
            groups = filter_task_groups(groups, source="am")
        elif action == "qobuz":
            groups = filter_task_groups(groups, source="qobuz")
        elif action == "stale":
            cutoff = int(time.time()) - 30 * 60
            groups = [
                group for group in filter_task_groups(groups, status="active")
                if (group.updated_at or 0) < cutoff
            ]
        await update.message.reply_text(format_task_groups_panel(title, groups, upload_queue_size=upload_queue_size()))
        return

    if action in {"user", "req"}:
        if len(context.args) < 2:
            await update.message.reply_text(f"用法：/tasks {action} <{'user_id' if action == 'user' else 'request_id'}>")
            return
        rows = await recent_rows()
        target = context.args[1].strip()
        if action == "user":
            rows = filter_task_rows(rows, user_id=target)
            title = f"用户 {target} 的任务"
        else:
            rows = filter_task_rows(rows, request_id=target)
            title = f"请求分组 {target} 的任务"
        await update.message.reply_text(format_filtered_task_panel(title, rows, upload_queue_size=upload_queue_size()))
        return

    task_id = context.args[0].strip()
    row, events = await user_db.get_task_run_detail(task_id)
    if not row:
        await update.message.reply_text(f'没有找到任务：{task_id}')
        return

    lines = [
        f"任务详情：{row['task_id']}",
        '',
        f"标题：{_task_title(row)}",
        f"当前状态：{row.get('status_detail') or row.get('status') or '-'}",
        f"请求用户：{row['user_id']}",
        f"聊天：{row['chat_id']} | 消息：{row['message_id']}",
        f"链接类型：{row['source_type']} | 来源区：{row['storefront']}",
        f"音质：{row['codec']} | 语言：{row['language']} | 实例：{row['instance_alias']}",
        f"请求分组：{row['request_id']}",
        f"缓存命中：{'是' if row.get('from_cache') else '否'}",
        f"排队时间：{_fmt_ts(row.get('queued_at'))}",
        f"开始下载：{_fmt_ts(row.get('download_started_at'))}",
        f"开始解密：{_fmt_ts(row.get('decrypt_started_at'))}",
        f"开始上传：{_fmt_ts(row.get('upload_started_at'))}",
        f"完成时间：{_fmt_ts(row.get('finished_at'))}",
        f"最后更新：{_fmt_ts(row.get('updated_at'))}",
    ]
    if row.get('error'):
        lines.append(f"错误原因：{row['error']}")
    lines.append('')
    lines.append('事件时间线：')
    lines.append(_format_task_events(events))
    await update.message.reply_text('\n'.join(lines)[:4000])

@require_admin
async def instance_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            "用法：\n"
            "/instance current  查看当前实例\n"
            "/instance list  查看可选实例\n"
            "/instance test [alias]  测试实例状态\n"
            "/instance use <alias>  手动切换实例\n"
            "/instance mode current  查看当前模式\n"
            "/instance mode auto  按链接地区自动选实例\n"
            "/instance mode manual  固定使用当前实例\n"
            "/instance disable <alias>  禁用某个实例参与自动选路\n"
            "/instance enable <alias>  恢复某个实例参与自动选路"
        )
        return

    action = context.args[0].lower()
    catalog = get_instance_catalog()

    if action == "list":
        lines = ["可选实例："]
        for alias, meta in catalog.items():
            proto = "https" if meta["secure"] else "http"
            lines.append(f"- {alias} : {meta['name']} ({proto}://{meta['url']})")
        disabled_aliases = set(load_disabled_aliases())
        rendered = []
        for line in lines:
            if line.startswith("- "):
                alias_name = line.split()[1]
                if alias_name in disabled_aliases:
                    line += " [已禁用]"
            rendered.append(line)
        lines = rendered
        lines.append(f"\n当前模式：{get_runtime_instance_mode(context.application)}")
        lines.append(f"已禁用：{', '.join(load_disabled_aliases()) if load_disabled_aliases() else '无'}")
        await update.message.reply_text("\n".join(lines))
        return

    if action == "current":
        meta = get_runtime_instance_meta(context.application)
        mode = get_runtime_instance_mode(context.application)
        proto = "https" if meta["secure"] else "http"
        try:
            it(WrapperManager).status.cache_invalidate()
            st = await it(WrapperManager).status()
            lines = [
                f"当前模式：{mode}",
                f"当前实例：{meta['alias']}",
                f"地址：{proto}://{meta['url']}",
                f"在线：{'是' if st.status else '否'}",
                f"就绪：{'是' if st.ready else '否'}",
                f"区域：{', '.join(st.regions) if st.regions else '无'}",
                f"客户端数：{getattr(st, 'client_count', '未知')}",
            ]
        except Exception as e:
            lines = [
                f"当前模式：{mode}",
                f"当前实例：{meta['alias']}",
                f"地址：{proto}://{meta['url']}",
                f"状态查询失败：{e}",
            ]
        await update.message.reply_text("\n".join(lines))
        return

    if action == "mode":
        if len(context.args) < 2 or context.args[1].lower() == "current":
            await update.message.reply_text(
                f"当前实例模式：{get_runtime_instance_mode(context.application)}\n"
                "可用值：auto / manual"
            )
            return

        mode = context.args[1].lower()
        if mode not in ("auto", "manual"):
            await update.message.reply_text("不支持的模式。可用值：auto / manual")
            return

        set_runtime_instance_mode(context.application, mode)
        if mode == "auto":
            await update.message.reply_text(
                "已切到自动模式。\n后续会根据链接地区自动选择本地实例或公共实例。"
            )
        else:
            current = get_runtime_instance_meta(context.application)
            await update.message.reply_text(
                f"已切到手动模式。\n后续会固定使用当前实例：{current['alias']}"
            )
        return


    if action in ("disable", "enable"):
        if len(context.args) < 2:
            await update.message.reply_text(f"用法：/instance {action} <alias>")
            return
        alias = context.args[1].lower()
        if alias not in catalog:
            await update.message.reply_text(f"未知实例：{alias}。可用值：{', '.join(catalog.keys())}")
            return
        disabled_aliases = set_alias_disabled(alias, disabled=(action == "disable"))
        await update.message.reply_text(
            (f"已禁用实例：{alias}" if action == "disable" else f"已恢复实例：{alias}")
            + f"\n当前禁用列表：{', '.join(disabled_aliases) if disabled_aliases else '无'}"
        )
        return

    if action == "test":
        aliases = [context.args[1].lower()] if len(context.args) > 1 else list(catalog.keys())
        msg = await update.message.reply_text("正在测试实例状态，请稍等…")
        lines = []
        for alias in aliases:
            if alias not in catalog:
                lines.append(f"- {alias}：未知实例")
                continue
            meta = await probe_instance(alias)
            if meta.get("error"):
                lines.append(f"- {alias}：不可用\n  地址：{meta['url']}\n  错误：{meta['error']}")
            else:
                lines.append(
                    f"- {alias}：在线={'是' if meta['status'] else '否'}，就绪={'是' if meta['ready'] else '否'}，"
                    f"区域={', '.join(meta['regions']) if meta['regions'] else '无'}，客户端数={meta['client_count']}"
                )
        await msg.edit_text("实例测试结果：\n" + "\n\n".join(lines))
        return

    if action == "use":
        if len(context.args) < 2:
            await update.message.reply_text("用法：/instance use <alias>")
            return
        alias = context.args[1].lower()
        if alias not in catalog:
            await update.message.reply_text(f"未知实例：{alias}。可用值：{', '.join(catalog.keys())}")
            return

        msg = await update.message.reply_text(f"正在切换到实例 {alias}，请稍等…")
        probe = await probe_instance(alias)
        if probe.get("error"):
            await msg.edit_text(f"切换失败：实例 {alias} 当前不可用。\n错误：{probe['error']}")
            return

        meta = await switch_instance(context.application, alias)
        it(WrapperManager).status.cache_invalidate()
        st = await it(WrapperManager).status()
        mode = get_runtime_instance_mode(context.application)
        tips = []
        if not st.ready:
            tips.append("注意：这个实例当前还没完全就绪，可能会出现“no available instance”之类的提示。")
        if mode == "auto":
            tips.append("当前仍是 auto 模式，后续任务可能会按链接地区自动切到别的实例。")
        await msg.edit_text(
            "切换成功。\n"
            f"当前模式：{mode}\n"
            f"当前实例：{meta['alias']}\n"
            f"地址：{'https' if meta['secure'] else 'http'}://{meta['url']}\n"
            f"区域：{', '.join(st.regions) if st.regions else '无'}\n"
            f"客户端数：{getattr(st, 'client_count', '未知')}"
            + (f"\n\n{' '.join(tips)}" if tips else "")
        )
        return

    await update.message.reply_text("不支持的子命令。可用：current / list / test / use / mode / disable / enable")


from extras.telegram_bot.src.auth import check_auth


@check_auth
async def gstatus_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    ripper = context.bot_data.get("ripper")
    if not ripper:
        return

    instance_meta = get_runtime_instance_meta(context.application)
    mode = get_runtime_instance_mode(context.application)
    regions = (await it(WrapperManager).status()).regions
    active_tasks = sum(1 for t in ripper.download_manager.adam_id_task_mapping.values() if t.status not in (Status.DONE, Status.FAILED))
    queued_uploads = context.bot_data.get("upload_worker").queue.qsize() if context.bot_data.get("upload_worker") else 0
    total_tasks = len(ripper.download_manager.adam_id_task_mapping)

    text = (
        "**当前全局状态**\n\n"
        f"**实例模式：** `{mode}`\n"
        f"**当前实例：** `{instance_meta['alias']}`\n"
        f"**实例地址：** `{'https' if instance_meta['secure'] else 'http'}://{instance_meta['url']}`\n"
        f"**实例区域：** `{' '.join(regions)}`\n"
        f"**正在处理的下载：** `{active_tasks}`\n"
        f"**上传队列：** `{queued_uploads}`\n"
        f"**当前记录中的任务数：** `{total_tasks}`"
    )
    await update.message.reply_text(text, parse_mode="Markdown")
