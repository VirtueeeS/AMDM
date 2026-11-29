import asyncio
import secrets
from tabulate import tabulate

from telegram import Update
from telegram.ext import ContextTypes

import m3u8
from creart import it

from extras.telegram_bot.src.auth import check_auth, is_admin
from extras.telegram_bot.src.tg_download_gate import tg_download_disabled_message, tg_download_enabled
from extras.telegram_bot.src.maintenance_gate import maintenance_enabled, maintenance_message
from extras.telegram_bot.src.config import bot_config
from extras.telegram_bot.src.db import user_db
from extras.telegram_bot.src.handlers.notifications import telegram_tasks_listeners
from extras.telegram_bot.src.instance_switch import (
    choose_instance_for_storefront,
    get_runtime_instance_meta,
    get_runtime_instance_mode,
    probe_instance,
    switch_instance,
)
from extras.telegram_bot.src.upload import UploadTask, check_disk_space
from extras.telegram_bot.src.metadata_progress import append_metadata_summary, format_metadata_mapping_summary
from extras.telegram_bot.src.handlers.deezer_metadata import AUDIO_SUFFIXES
from extras.telegram_bot.src.artist_link_filter import (
    format_skipped_artist_albums,
    should_download_am_artist_album,
)
from extras.telegram_bot.src.duplicate_album_guard import (
    find_duplicate_album,
    find_duplicate_candidate,
    find_duplicate_track_candidate,
    reserve_download_identities,
    release_download_reservations,
    complete_download_reservation,
    fail_download_reservation,
    format_duplicate_album_message,
)

from src.api import WebAPI
from src.config import Config
from src.flags import Flags
from src.grpc.manager import WrapperManager
from src.metadata import SongMetadata
from src.task import Status
from src.types import ParentDoneHandler, Codec
from src.url import AppleMusicURL, URLType, Song
from src.utils import check_song_exists, get_codec_from_codec_id, safely_create_task, playlist_write_song_index

SUPPORTED_CODECS = ["alac", "ec3", "aac", "aac-binaural", "aac-downmix", "aac-legacy", "ac3"]

STATUS_TEXT = {
    Status.WAITING: "排队中 ⏳",
    Status.DOWNLOADING: "下载中 ⬇️",
    Status.DECRYPTING: "解密中 🔓",
    Status.DONE: "已完成 ✅",
    Status.FAILED: "处理失败 ❌",
}

TYPE_TEXT = {
    URLType.Song: "单曲",
    URLType.Album: "专辑",
    URLType.Playlist: "歌单",
    URLType.Artist: "艺人",
}


def status_to_text(status: Status) -> str:
    return STATUS_TEXT.get(status, str(status))


def type_to_text(url_type) -> str:
    return TYPE_TEXT.get(url_type, str(url_type))


def error_to_text(error) -> str:
    if not error:
        return "未知原因"
    text = str(error).strip()
    return text or "未知原因"



def parse_meta_override(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip().lower()
    if cleaned in ("auto", "off"):
        return cleaned
    if 2 <= len(cleaned) <= 5 and cleaned.replace("-", "").isalnum():
        return cleaned.upper()
    return None

def format_dl_limit_message(quota_state: dict) -> str:
    daily_limit = quota_state.get("daily_limit", 0)
    weekly_limit = quota_state.get("weekly_limit", 0)
    if quota_state.get("reason") == "daily":
        return (
            f"你今天的 /dl 次数已经用完了（{quota_state['daily_count']}/{daily_limit}）。\n"
            f"普通用户限制：每日 {daily_limit} 次 / 每周 {weekly_limit} 次。"
        )
    if quota_state.get("reason") == "weekly":
        return (
            f"你本周的 /dl 次数已经用完了（{quota_state['weekly_count']}/{weekly_limit}）。\n"
            f"普通用户限制：每日 {daily_limit} 次 / 每周 {weekly_limit} 次。"
        )
    return f"普通用户限制：每日 {daily_limit} 次 / 每周 {weekly_limit} 次。"


def format_quota_status_message(quota_state: dict) -> str:
    daily_limit = quota_state.get("daily_limit", 0)
    weekly_limit = quota_state.get("weekly_limit", 0)
    daily_count = quota_state.get("daily_count", 0)
    weekly_count = quota_state.get("weekly_count", 0)
    daily_remaining = quota_state.get("daily_remaining")
    weekly_remaining = quota_state.get("weekly_remaining")

    if daily_limit > 0:
        daily_text = f"今日：已用 {daily_count}/{daily_limit}，剩余 {daily_remaining} 次"
    else:
        daily_text = f"今日：已用 {daily_count} 次，当前不限次数"

    if weekly_limit > 0:
        weekly_text = f"本周：已用 {weekly_count}/{weekly_limit}，剩余 {weekly_remaining} 次"
    else:
        weekly_text = f"本周：已用 {weekly_count} 次，当前不限次数"

    return "你的 /dl 配额情况：\n" + daily_text + "\n" + weekly_text


def resolve_language(user_settings: dict, tg_language_code: str | None) -> str:
    language = user_settings.get("language", bot_config.user_default.language)
    if language != "follow-user":
        return language

    lang_map = {
        "zh-hans": "zh-Hans-CN",
        "zh-hant": "zh-Hant-TW",
        "en": "en-US",
    }
    if tg_language_code:
        return lang_map.get(tg_language_code.lower(), tg_language_code)
    return it(Config).region.language


def summarize_checked_instances(checked: list[dict]) -> str:
    parts = []
    for meta in checked:
        if meta.get("error"):
            parts.append(f"{meta['alias']}：不可用")
        else:
            region_text = ", ".join(meta.get("regions") or []) or "无"
            parts.append(f"{meta['alias']}：在线={'是' if meta.get('status') else '否'}，区域={region_text}")
    return "；".join(parts)


async def reject_duplicate_album(msg, artist: str | None, album: str | None) -> bool:
    duplicate_match = await find_duplicate_album(artist, album)
    if not duplicate_match:
        return False
    await msg.edit_text(format_duplicate_album_message(duplicate_match))
    return True


def apple_track_duplicate_payload(track, task_id: str | None = None, album_id: str | None = None, album_title: str | None = None, codec: str | None = None) -> dict:
    attrs = getattr(track, 'attributes', None)
    return {
        'id': getattr(track, 'id', None),
        'source': 'apple_music',
        'artist': getattr(attrs, 'artistName', None),
        'album': album_title or getattr(attrs, 'albumName', None),
        'title': getattr(attrs, 'name', None),
        'isrc': getattr(attrs, 'isrc', None),
        'barcode': None,
        'album_id': album_id,
        'task_id': task_id,
        'codec': codec,
    }


async def reject_duplicate_apple_release(msg, album_data) -> bool:
    attrs = getattr(album_data, 'attributes', None)
    tracks = getattr(getattr(album_data, 'relationships', None), 'tracks', None)
    track_rows = [apple_track_duplicate_payload(track) for track in (getattr(tracks, 'data', []) or [])]
    duplicate_match = await find_duplicate_candidate(
        getattr(attrs, 'artistName', None),
        getattr(attrs, 'name', None),
        track_rows,
        getattr(attrs, 'upc', None),
        source='apple_music',
        source_album_id=getattr(album_data, 'id', None),
    )
    if not duplicate_match:
        return False
    await msg.edit_text(format_duplicate_album_message(duplicate_match))
    return True


def duplicate_artist_album_skip(album_data, match) -> dict:
    album_attrs = getattr(album_data, 'attributes', None)
    return {
        "id": getattr(album_data, 'id', None),
        "title": getattr(album_attrs, 'name', None) or match.album,
        "artist": getattr(album_attrs, 'artistName', None) or match.artist,
        "reason": f"资料库已存在匹配专辑：{match.source}",
    }


async def prepare_instance_for_storefront(application, storefront: str) -> dict:
    storefront = storefront.upper()
    mode = get_runtime_instance_mode(application)
    current_meta = get_runtime_instance_meta(application)

    if mode != "auto":
        current_meta = await probe_instance(current_meta["alias"])
        application.bot_data["instance_meta"] = current_meta
        if not current_meta.get("connected"):
            return {
                "ok": False,
                "mode": mode,
                "instance": current_meta,
                "message": f"Apple Music 实例 {current_meta['alias']} 当前无法连接，请稍后重试或重新检查本地实例。",
            }
        if not current_meta.get("status"):
            client_count = current_meta.get("client_count")
            detail = "当前没有已登录客户端" if client_count == 0 else "实例未报告可用状态"
            return {
                "ok": False,
                "mode": mode,
                "instance": current_meta,
                "message": f"Apple Music 实例 {current_meta['alias']} 暂不可用：{detail}。请管理员重新执行 /login。",
            }
        if not current_meta.get("ready"):
            client_count = current_meta.get("client_count")
            detail = "当前没有已登录客户端" if client_count == 0 else "客户端尚未就绪"
            return {
                "ok": False,
                "mode": mode,
                "instance": current_meta,
                "message": f"Apple Music 实例 {current_meta['alias']} 暂不可用：{detail}。请管理员重新执行 /login。",
            }
        supported = {str(region).upper() for region in current_meta.get("regions") or []}
        if supported and storefront not in supported:
            return {
                "ok": False,
                "mode": mode,
                "instance": current_meta,
                "message": f"当前实例只支持 {', '.join(sorted(supported))} 区，不能处理 {storefront} 区链接。",
            }
        return {
            "ok": True,
            "mode": mode,
            "instance": current_meta,
            "message": f"当前为手动模式，将使用实例 {current_meta['alias']} 处理。",
        }

    route = await choose_instance_for_storefront(storefront)
    selected = route["selected"]
    if not selected:
        return {
            "ok": False,
            "mode": mode,
            "instance": current_meta,
            "message": (
                f"已识别链接地区：{storefront}，但当前没有可用实例支持这个区。\n"
                f"已检查：{summarize_checked_instances(route['checked'])}"
            ),
        }

    switched = current_meta["alias"] != selected["alias"]
    if switched:
        await switch_instance(application, selected["alias"])
        current_meta = get_runtime_instance_meta(application)

    if selected["kind"] == "local":
        message = f"已识别链接地区：{storefront}，自动选择本地实例 {selected['alias']}。"
    else:
        message = f"已识别链接地区：{storefront}，自动选择公共实例 {selected['alias']}。"
        if not selected.get("ready"):
            message += "\n注意：这个公共实例当前还没完全就绪，可能偶尔会忙。"

    if switched:
        message = "已自动切换实例。\n" + message

    return {
        "ok": True,
        "mode": mode,
        "instance": current_meta,
        "message": message,
    }


@check_auth
async def status_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    ripper = context.bot_data.get("ripper")
    if not ripper:
        return

    chat_id = update.effective_chat.id
    active_ids = []
    for k, v in telegram_tasks_listeners.items():
        if any(listener["chat_id"] == chat_id for listener in v):
            active_ids.append(k)

    tasks_str = []
    for track_id in active_ids:
        t = ripper.download_manager.get_task(track_id)
        if t:
            title = t.metadata.title if t.metadata else "未命名任务"
            tasks_str.append(f"- [{track_id[-4:]}] {title} : {status_to_text(t.status)}")

    if not tasks_str:
        await update.message.reply_text("你这边暂时没有正在处理的任务。")
        return

    text = "你当前的任务：\n" + "\n".join(tasks_str)
    await update.message.reply_text(text)


@check_auth
async def quota_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if is_admin(update.effective_user.id):
        await update.message.reply_text(
            f"你是管理员，不受普通用户 /dl 次数限制。\n当前普通用户规则：每日 {bot_config.limits.daily_dl_limit} 次 / 每周 {bot_config.limits.weekly_dl_limit} 次。"
        )
        return

    quota_state = await user_db.get_dl_quota_status(
        update.effective_user.id,
        daily_limit=bot_config.limits.daily_dl_limit,
        weekly_limit=bot_config.limits.weekly_dl_limit,
    )
    await update.message.reply_text(format_quota_status_message(quota_state))


@check_auth
async def quality_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        codecs = it(Config).download.codecPriority
        await update.message.reply_text(
            f"当前可用的音质类型：{', '.join(codecs)}\n\n查看某首歌可用音轨：/quality <链接>"
        )
        return

    raw_url = context.args[0]
    url_obj = AppleMusicURL.parse_url(raw_url)
    if not url_obj or url_obj.type != URLType.Song:
        await update.message.reply_text("请发一个有效的 Apple Music 单曲链接。")
        return

    msg = await update.message.reply_text("正在查询这首歌可用的音质，请稍等…")
    request_lock = context.application.bot_data["request_lock"]
    if request_lock.locked():
        await msg.edit_text("前面还有其他任务正在占用实例线路，正在排队查询音质…")

    async with request_lock:
        route_info = await prepare_instance_for_storefront(context.application, url_obj.storefront)
        if not route_info["ok"]:
            await msg.edit_text(route_info["message"])
            return

        await msg.edit_text(route_info["message"] + "\n\n正在查询这首歌可用的音质，请稍等…")
        try:
            user_settings = await user_db.get_user_settings(update.effective_user.id)
            language = resolve_language(user_settings, update.effective_user.language_code)

            m3u8_url = await it(WrapperManager).m3u8(url_obj.id)
            if not m3u8_url:
                await msg.edit_text("没有拿到这首歌的播放信息，暂时查不到可用音轨。")
                return

            raw_metadata = await it(WebAPI).get_song_info(url_obj.id, url_obj.storefront, language)
            if not raw_metadata:
                await msg.edit_text("这首歌的信息没有拉取成功，稍后再试试。")
                return

            metadata = SongMetadata.parse_from_song_data(raw_metadata)
            parsed_m3u8 = m3u8.loads(await it(WebAPI).download_m3u8(m3u8_url), uri=m3u8_url)

            headers = ["Codec ID", "Codec", "Bitrate", "Average Bitrate", "Channels", "Sample Rate", "Bit Depth"]
            table_data = []
            for playlist in parsed_m3u8.playlists:
                codec = get_codec_from_codec_id(playlist.stream_info.audio)
                if codec:
                    codec_id = playlist.stream_info.audio
                    bitrate = playlist.stream_info.bandwidth
                    average_bitrate = getattr(playlist.stream_info, "average_bandwidth", None)
                    channels = playlist.media[0].channels if playlist.media else None
                    sample_rate = playlist.media[0].extras.get("sample_rate", None) if playlist.media else None
                    bit_depth = playlist.media[0].extras.get("bit_depth", None) if playlist.media else None
                    table_data.append([codec_id, codec, bitrate, average_bitrate, channels, sample_rate, bit_depth])

            if not table_data:
                await msg.edit_text("这首歌没有找到可用音轨。")
                return

            table_str = tabulate(table_data, headers=headers, tablefmt="presto")
            title_text = f"{metadata.artist} - {metadata.title}\n可用音轨如下：\n"
            await msg.edit_text(f"{title_text}```text\n{table_str}\n```", parse_mode="Markdown")

        except Exception as e:
            await msg.edit_text(f"查询音质失败：{str(e)}")


@check_auth
async def dl_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not getattr(context, 'from_dashboard', False) and maintenance_enabled() and not is_admin(update.effective_user.id):
        await update.message.reply_text(maintenance_message())
        return
    if not getattr(context, 'from_dashboard', False) and not tg_download_enabled() and not is_admin(update.effective_user.id):
        await update.message.reply_text(tg_download_disabled_message())
        return
    args = context.args
    if not args:
        await update.message.reply_text("用法：/dl <链接> [-f] [-c codec]")
        return

    force_download = False
    codec_override = None
    meta_override = "auto"
    url_str = None

    i = 0
    while i < len(args):
        if args[i] == '-f':
            force_download = True
            i += 1
        elif args[i] == '-c':
            if i + 1 < len(args):
                codec_override = args[i + 1]
                i += 2
            else:
                await update.message.reply_text("`-c` 后面还需要跟一个 codec 值。", parse_mode="Markdown")
                return
        else:
            url_str = args[i]
            i += 1

    if not url_str:
        await update.message.reply_text("你还没发 Apple Music 链接。")
        return

    raw_url = url_str
    url_obj = AppleMusicURL.parse_url(raw_url)
    if not url_obj:
        await update.message.reply_text("这个链接我没识别出来，请确认它是有效的 Apple Music 链接。")
        return

    if url_obj.type.lower() not in bot_config.limits.allowed_types:
        await update.message.reply_text(
            f"这个机器人暂时不支持处理{type_to_text(url_obj.type)}链接。"
        )
        return

    msg = await update.message.reply_text(f"正在获取{type_to_text(url_obj.type)}信息，请稍等…")

    user_settings = await user_db.get_user_settings(update.effective_user.id)
    codec = codec_override if codec_override else user_settings.get(
        "default_codec", bot_config.user_default.default_codec
    )
    if codec.lower() not in SUPPORTED_CODECS:
        await update.message.reply_text(
            f"不支持的音质类型：{codec}。可用值：{', '.join(SUPPORTED_CODECS)}"
        )
        return
    codec = codec.lower()

    language = resolve_language(user_settings, update.effective_user.language_code)
    loose_cache = bot_config.system.loose_cache
    upload_enabled = it(Config).upload.enable

    def progress_prefix(track_id: str, title: str = "\u672a\u547d\u540d\u4efb\u52a1", task=None) -> str:
        sources = getattr(task, "metadata_mapping_sources", None) if task else None
        requested = getattr(task, "metadata_mapping_requested", meta_override) if task else meta_override
        summary = format_metadata_mapping_summary(sources, requested)
        return append_metadata_summary(f"[{track_id[-4:]}] {title}", summary)

    if not check_disk_space(5 * 1024 * 1024 * 1024):
        await update.message.reply_text("服务器可用空间不足 5GB，这次任务先不接了。")
        for admin_id in bot_config.system.admin_ids:
            try:
                await context.bot.send_message(
                    chat_id=admin_id,
                    text="告警：服务器可用空间已经低于 5GB，请尽快清理。",
                )
            except Exception:
                pass
        return

    request_lock = context.application.bot_data["request_lock"]
    if request_lock.locked():
        await msg.edit_text("已加入请求队列，前面还有其他任务正在处理。轮到你时会自动开始。")

    async with request_lock:
        route_info = await prepare_instance_for_storefront(context.application, url_obj.storefront)
        if not route_info["ok"]:
            await msg.edit_text(route_info["message"])
            return

        # Check Global and User Quotas
        current_global_tasks = 0
        current_user_tasks = 0
        for song_id, listeners in telegram_tasks_listeners.items():
            if listeners:
                current_global_tasks += 1
                if any(l["chat_id"] == update.effective_chat.id for l in listeners):
                    current_user_tasks += 1

        if current_global_tasks >= bot_config.limits.max_tasks_global:
            await msg.edit_text(
                f"现在排队的人有点多，已经到全局上限（{bot_config.limits.max_tasks_global}）了，稍后再试试。"
            )
            return

        if current_user_tasks >= bot_config.limits.max_tasks_per_user:
            await msg.edit_text(
                f"你当前正在处理的任务已经到上限（{bot_config.limits.max_tasks_per_user}）了，等前面的任务跑完再发就行。"
            )
            return

        songs_to_rip = []
        skipped_artist_albums = []
        track_duplicate_payloads = {}

        def remember_apple_track(track, album_id: str | None = None, album_title: str | None = None):
            payload = apple_track_duplicate_payload(track, album_id=album_id, album_title=album_title, codec=codec)
            track_id = payload.get('id')
            if track_id:
                track_duplicate_payloads[str(track_id)] = payload
            return payload

        # Pre-flight Check Length & Size Limits
        if url_obj.type == URLType.Song:
            try:
                song_info = await it(WebAPI).get_song_info(url_obj.id, url_obj.storefront, language)
                if song_info:
                    duration_ms = song_info.attributes.durationInMillis
                    duration_sec = duration_ms / 1000
                    if duration_sec > bot_config.limits.max_song_duration_sec:
                        await msg.edit_text(
                            f"这首歌时长约 {duration_sec:.0f} 秒，超过当前限制（{bot_config.limits.max_song_duration_sec} 秒）。"
                        )
                        return

                    estimated_bytes = duration_sec * 375 * 1024
                    if estimated_bytes > 1.95 * 1024 ** 3:
                        await msg.edit_text(
                            f"按当前条件估算，文件体积大约 {estimated_bytes / 1024 ** 3:.2f} GB，超过 1.95 GB 限制，这次先不处理。"
                        )
                        return
            except Exception as e:
                await msg.edit_text(f"这首歌的信息暂时不可用，当前无法下载：{e}")
                return
            album_override = None
            dashboard_album = (getattr(context, 'dashboard_album', None) or '').strip() if getattr(context, 'from_dashboard', False) else ''
            dashboard_album_artist = (getattr(context, 'dashboard_album_artist', None) or '').strip() if getattr(context, 'from_dashboard', False) else ''
            dashboard_album_id = (getattr(context, 'dashboard_album_id', None) or '').strip() if getattr(context, 'from_dashboard', False) else ''
            if dashboard_album or dashboard_album_artist or dashboard_album_id:
                album_override = {
                    'album': dashboard_album or None,
                    'album_artist': dashboard_album_artist or None,
                    'album_id': dashboard_album_id or None,
                }
            if song_info:
                remember_apple_track(song_info)
            songs_to_rip.append((Song(id=url_obj.id, storefront=url_obj.storefront, url="", type=URLType.Song), None, album_override))

        elif url_obj.type == URLType.Album:
            album_info = await it(WebAPI).get_album_info(url_obj.id, url_obj.storefront, language)
            if album_info and album_info.data:
                album_attrs = album_info.data[0].attributes
                tracks = album_info.data[0].relationships.tracks.data
                if len(tracks) > bot_config.limits.max_tracks:
                    await msg.edit_text(
                        f"这张专辑共有 {len(tracks)} 首，超过当前限制（{bot_config.limits.max_tracks} 首）。"
                    )
                    return

                total_duration_sec = sum(
                    [t.attributes.durationInMillis / 1000 for t in tracks if getattr(t.attributes, 'durationInMillis', 0)]
                )
                if total_duration_sec > bot_config.limits.max_total_duration_sec:
                    await msg.edit_text(
                        f"这张专辑总时长约 {total_duration_sec:.0f} 秒，超过当前限制（{bot_config.limits.max_total_duration_sec} 秒）。"
                    )
                    return

                dashboard_album = (getattr(context, 'dashboard_album', None) or '').strip() if getattr(context, 'from_dashboard', False) else ''
                dashboard_album_artist = (getattr(context, 'dashboard_album_artist', None) or '').strip() if getattr(context, 'from_dashboard', False) else ''
                dashboard_album_id = (getattr(context, 'dashboard_album_id', None) or '').strip() if getattr(context, 'from_dashboard', False) else ''
                album_override = {
                    "album": dashboard_album or getattr(album_attrs, "name", None),
                    "album_artist": dashboard_album_artist or getattr(album_attrs, "artistName", None),
                    "album_id": dashboard_album_id or getattr(album_info.data[0], 'id', None),
                }
                album_title_for_cache = dashboard_album or getattr(album_attrs, 'name', None)
                album_id_for_cache = dashboard_album_id or getattr(album_info.data[0], 'id', None)
                for track in tracks:
                    remember_apple_track(track, album_id=album_id_for_cache, album_title=album_title_for_cache)
                    songs_to_rip.append((Song(id=track.id, storefront=url_obj.storefront, url="", type=URLType.Song), None, album_override))

        elif url_obj.type == URLType.Playlist:
            playlist_info = await it(WebAPI).get_playlist_info_and_tracks(url_obj.id, url_obj.storefront, language)
            if playlist_info and playlist_info.data:
                tracks = playlist_info.data[0].relationships.tracks.data
                if len(tracks) > bot_config.limits.max_tracks:
                    await msg.edit_text(
                        f"这个歌单共有 {len(tracks)} 首，超过当前限制（{bot_config.limits.max_tracks} 首）。"
                    )
                    return

                total_duration_sec = sum(
                    [t.attributes.durationInMillis / 1000 for t in tracks if getattr(t.attributes, 'durationInMillis', 0)]
                )
                if total_duration_sec > bot_config.limits.max_total_duration_sec:
                    await msg.edit_text(
                        f"这个歌单总时长约 {total_duration_sec:.0f} 秒，超过当前限制（{bot_config.limits.max_total_duration_sec} 秒）。"
                    )
                    return

                playlist_info = playlist_write_song_index(playlist_info)
                for track in playlist_info.data[0].relationships.tracks.data:
                    remember_apple_track(track)
                    songs_to_rip.append(
                        (Song(id=track.id, storefront=url_obj.storefront, url="", type=URLType.Song), playlist_info, None)
                    )

        elif url_obj.type == URLType.Artist:
            artist_info = await it(WebAPI).get_artist_info(url_obj.id, url_obj.storefront, language)
            if artist_info and artist_info.data:
                artist_data = artist_info.data[0]
                artist_attrs = getattr(artist_data, 'attributes', None)
                target_artist_name = getattr(artist_attrs, 'name', None) or url_obj.id
                target_artist_id = getattr(artist_data, 'id', None) or url_obj.id
                albums = getattr(artist_data.relationships.albums, 'data', []) if getattr(
                    artist_data.relationships, 'albums', None) else []
                all_tracks = []
                for album in albums:
                    album_info = await it(WebAPI).get_album_info(album.id, url_obj.storefront, language)
                    if not (album_info and album_info.data):
                        continue
                    ok, reason = should_download_am_artist_album(
                        target_artist_name=target_artist_name,
                        album_info=album_info,
                        target_artist_id=target_artist_id,
                    )
                    album_data = album_info.data[0]
                    album_attrs = getattr(album_data, 'attributes', None)
                    if not ok:
                        skipped_artist_albums.append({
                            "id": getattr(album_data, 'id', getattr(album, 'id', None)),
                            "title": getattr(album_attrs, 'name', None),
                            "artist": getattr(album_attrs, 'artistName', None),
                            "reason": reason,
                        })
                        continue
                    duplicate_match = None
                    if not force_download:
                        duplicate_match = await find_duplicate_candidate(
                            getattr(album_attrs, 'artistName', None),
                            getattr(album_attrs, 'name', None),
                            [apple_track_duplicate_payload(track) for track in getattr(album_data.relationships.tracks, 'data', [])],
                            getattr(album_attrs, 'upc', None),
                            source='apple_music',
                            source_album_id=getattr(album_data, 'id', None),
                        )
                    if duplicate_match:
                        skipped_artist_albums.append(duplicate_artist_album_skip(album_data, duplicate_match))
                        continue
                    all_tracks.extend(
                        (track, {
                            "album": getattr(album_attrs, "name", None),
                            "album_artist": getattr(album_attrs, "artistName", None),
                        })
                        for track in album_info.data[0].relationships.tracks.data
                    )

                for track, album_override in all_tracks:
                    remember_apple_track(track, album_title=album_override.get('album'))
                    songs_to_rip.append((Song(id=track.id, storefront=url_obj.storefront, url="", type=URLType.Song), None, album_override))

        if not songs_to_rip:
            skipped_note = format_skipped_artist_albums(skipped_artist_albums)
            if skipped_note:
                no_tasks_text = (
                    "艺人链接解析完成，但没有可下载的目标艺人主专辑。\n\n"
                    f"{skipped_note}\n\n"
                    "如需处理其中某张合作者专辑，请单独发送那张专辑或单曲链接。"
                )
            else:
                no_tasks_text = "这个链接里没有拿到可处理的曲目，可能是链接结构暂不支持。"
            try:
                context.dashboard_outcome = {'ok': False, 'reason': no_tasks_text}
            except Exception:
                pass
            await msg.edit_text(no_tasks_text)
            return

        state = {
            "tasks": {},
            "last_text": "",
            "done": False
        }
        request_id = secrets.token_hex(4)
        skipped_existing_tracks = []

        async def track_file_exists(song_obj, playlist_info) -> bool:
            if force_download:
                return False
            try:
                raw_metadata = await it(WebAPI).get_song_info(song_obj.id, song_obj.storefront, language)
                if not raw_metadata:
                    return False
                metadata = SongMetadata.parse_from_song_data(raw_metadata)
                album_id = getattr(metadata, 'album_id', None)
                if album_id:
                    album_data = await it(WebAPI).get_album_info(album_id, song_obj.storefront, language)
                    if album_data:
                        metadata.parse_from_album_data(album_data)
                if playlist_info is not None:
                    metadata.set_playlist_index(playlist_info.songIdIndexMapping.get(song_obj.id))
                return check_song_exists(metadata, codec, playlist_info)
            except Exception:
                return False

        async def mark_track_skipped(task_id: str, song_obj, payload: dict, detail: str):
            title = payload.get('title')
            artist = payload.get('artist')
            album = payload.get('album')
            state["tasks"][song_obj.id] = f"[{song_obj.id[-4:]}] {title or '未命名任务'} : {detail}"
            await user_db.create_task_run(
                task_id=task_id,
                request_id=request_id,
                song_id=song_obj.id,
                user_id=update.effective_user.id,
                chat_id=update.effective_chat.id,
                message_id=msg.message_id,
                source_url=raw_url,
                source_type=url_obj.type,
                storefront=song_obj.storefront.upper(),
                codec=codec,
                language=language,
                instance_alias=route_info["instance"]["alias"],
                title=title,
                artist=artist,
                album=album,
                status="cached",
                status_detail=detail,
                from_cache=True,
            )

        filtered_songs_to_rip = []
        seen_song_ids = set()
        for idx, (song_obj, p_index, album_override) in enumerate(songs_to_rip, start=1):
            song_id = str(song_obj.id)
            payload = track_duplicate_payloads.get(song_id) or {
                'id': song_id,
                'source': 'apple_music',
                'codec': codec,
            }
            if song_id in seen_song_ids:
                detail = "本次请求里已有相同曲目，已跳过"
                skipped_existing_tracks.append(payload)
                await mark_track_skipped(f"{request_id}-skip-{idx:02d}", song_obj, payload, detail)
                continue
            seen_song_ids.add(song_id)

            duplicate_match = None
            if not force_download:
                duplicate_match = await find_duplicate_track_candidate(payload)
            file_exists = False if duplicate_match else await track_file_exists(song_obj, p_index)
            if duplicate_match or file_exists:
                if duplicate_match and duplicate_match.match == "recent_task":
                    detail = "近期已提交过同曲任务，已跳过"
                elif duplicate_match and duplicate_match.match == "reservation":
                    detail = "已有同曲任务正在处理中，已跳过"
                else:
                    detail = "资料库已有无损，已跳过" if codec == "alac" else f"资料库已有 {codec.upper()}，已跳过"
                skipped_existing_tracks.append(payload)
                await mark_track_skipped(f"{request_id}-skip-{idx:02d}", song_obj, payload, detail)
                continue
            filtered_songs_to_rip.append((song_obj, p_index, album_override))
        songs_to_rip = filtered_songs_to_rip

        if not songs_to_rip:
            text = f"全部 {len(skipped_existing_tracks)} 首曲目已存在，无需重复下载。"
            if state["tasks"]:
                text += "\n\n结果如下：\n" + "\n".join(state["tasks"].values())
            await msg.edit_text(text[:4000])
            return

        req_delta = len(songs_to_rip)
        if url_obj.type != URLType.Artist and current_global_tasks + req_delta > bot_config.limits.max_tasks_global:
            await msg.edit_text(
                f"这次一共要处理 {req_delta} 首，加进去后会超过全局上限（{bot_config.limits.max_tasks_global}），先等等再发吧。"
            )
            return

        if url_obj.type != URLType.Artist and current_user_tasks + req_delta > bot_config.limits.max_tasks_per_user:
            await msg.edit_text(
                f"这次一共要处理 {req_delta} 首，会超过你的个人任务上限（{bot_config.limits.max_tasks_per_user}）。"
            )
            return

        if not is_admin(update.effective_user.id):
            quota_state = await user_db.try_consume_dl_quota(
                update.effective_user.id,
                daily_limit=bot_config.limits.daily_dl_limit,
                weekly_limit=bot_config.limits.weekly_dl_limit,
            )
            if not quota_state["allowed"]:
                await msg.edit_text(format_dl_limit_message(quota_state))
                return

        skipped_note = format_skipped_artist_albums(skipped_artist_albums)
        queue_text = route_info["message"] + f"\n\n已跳过 {len(skipped_existing_tracks)} 首，开始补齐 {req_delta} 首。" if skipped_existing_tracks else route_info["message"] + f"\n\n已加入队列，本次共 {req_delta} 首，开始处理。"
        if skipped_note:
            queue_text += f"\n\n{skipped_note}\n\n这些内容不会下载，避免把非目标艺人内容混进曲库。"
        await msg.edit_text(queue_text[:4000])

        ripper = context.bot_data["ripper"]
        upload_worker = context.bot_data["upload_worker"]

        async def sync_admin_listener(listener: dict, status: str, detail: str, task=None, error=None, from_cache=None):
            title = listener.get("title")
            artist = listener.get("artist")
            album = listener.get("album")
            progress = {}
            if task and task.metadata:
                title = task.metadata.title or title
                artist = task.metadata.artist or artist
                album = task.metadata.album or album
                progress = task.progress_dict()

            error_text = error_to_text(error) if error else None
            snapshot = (status, detail, title, artist, album, error_text, from_cache, progress.get('progress_percent'), progress.get('progress_label'), progress.get('downloaded_bytes'), progress.get('total_bytes'), progress.get('progress_source'))
            if listener.get("admin_snapshot") == snapshot:
                return

            listener["admin_snapshot"] = snapshot
            listener["title"] = title
            listener["artist"] = artist
            listener["album"] = album
            await user_db.mark_task_status(
                listener["task_id"],
                status=status,
                status_detail=detail,
                error=error_text,
                title=title,
                artist=artist,
                album=album,
                from_cache=from_cache,
                progress_percent=progress.get('progress_percent'),
                progress_label=progress.get('progress_label'),
                downloaded_bytes=progress.get('downloaded_bytes'),
                total_bytes=progress.get('total_bytes'),
                progress_source=progress.get('progress_source'),
            )

        async def sync_song_admin_status(song_id: str, status: str, detail: str, task=None, error=None, from_cache=None):
            for listener in list(telegram_tasks_listeners.get(song_id, [])):
                await sync_admin_listener(listener, status, detail, task=task, error=error, from_cache=from_cache)

        async def update_loop():
            try:
                while not state["done"]:
                    await asyncio.sleep(4)
                    if not state["tasks"]:
                        continue

                    for track_id in list(state["tasks"].keys()):
                        current_line = state["tasks"][track_id]
                        if any(marker in current_line for marker in ("⚡", "⬆", "☁", "❌", "✅")) or "已完成" in current_line or "处理失败" in current_line:
                            continue

                        t = ripper.download_manager.get_task(track_id)
                        if t:
                            if t.status == Status.FAILED:
                                detail = f"处理失败 ❌（{error_to_text(t.error)}）" if t.error else "处理失败 ❌"
                                fallback_title = "\u672a\u547d\u540d\u4efb\u52a1"
                                new_val = f"{progress_prefix(track_id, fallback_title, t)} : {detail}"
                                await sync_song_admin_status(track_id, "failed", detail, task=t, error=t.error)
                            else:
                                title = t.metadata.title if t.metadata else '未命名任务'
                                detail = status_to_text(t.status)
                                new_val = f"{progress_prefix(track_id, title, t)} : {detail}"
                                db_status = {
                                    Status.WAITING: "queued",
                                    Status.DOWNLOADING: "downloading",
                                    Status.DECRYPTING: "decrypting",
                                }.get(t.status, "queued")
                                await sync_song_admin_status(track_id, db_status, detail, task=t)

                            if state["tasks"].get(track_id) != new_val:
                                state["tasks"][track_id] = new_val
                        else:
                            current_status = state["tasks"].get(track_id, "")
                            if "排队中" not in current_status:
                                parts = current_status.rsplit(":", 1)
                                prefix = parts[0].strip() if len(parts) > 1 else f"[{track_id[-4:]}] 未命名任务"
                                new_val = f"{prefix} : 等待回传结果 ⏳"
                                if state["tasks"].get(track_id) != new_val:
                                    state["tasks"][track_id] = new_val
                                await sync_song_admin_status(track_id, "waiting_upload", "等待回传结果 ⏳")
                                for listener in list(telegram_tasks_listeners.get(track_id, [])):
                                    await user_db.mark_task_status(
                                        listener["task_id"],
                                        status="waiting_upload",
                                        status_detail="等待回传结果 ⏳",
                                        progress_percent=96,
                                        progress_label="等待上传",
                                        progress_source="apple-stage",
                                    )

                    text = "当前进度：\n" + "\n".join(state["tasks"].values())
                    if text != state["last_text"]:
                        try:
                            await context.bot.edit_message_text(text[:4000], chat_id=msg.chat_id, message_id=msg.message_id)
                            state["last_text"] = text
                        except Exception:
                            pass
            finally:
                pass

        loop_task = asyncio.create_task(update_loop())

        flags = Flags(force_save=force_download, language=language, meta_storefront=meta_override)

        completed_event = asyncio.Event()

        async def on_all_done():
            completed_event.set()

        upload_event = asyncio.Event()
        pending_uploads = 0

        def make_on_start(s_id, task_id, cached=False):
            async def on_s():
                current = state["tasks"].get(s_id, "")
                parts = current.rsplit(":", 1)
                prefix = parts[0].strip() if len(parts) > 1 else f"[{s_id[-4:]}] 未命名任务"
                detail = "上传到服务器中 ☁️" if upload_enabled else "回传中 ⬆️"
                state["tasks"][s_id] = f"{prefix} : {detail}"
                await user_db.mark_task_status(
                    task_id,
                    status="uploading",
                    status_detail=detail,
                    from_cache=True if cached else None,
                    progress_percent=98,
                    progress_label="上传中",
                    progress_source="apple-stage",
                )

            return on_s

        def make_on_done(s_id, task_id, cached=False):
            async def on_d(success: bool, warning=None):
                nonlocal pending_uploads
                current = state["tasks"].get(s_id, "")
                parts = current.rsplit(":", 1)
                prefix = parts[0].strip() if len(parts) > 1 else f"[{s_id[-4:]}] 未命名任务"
                warning_text = error_to_text(warning) if warning else None
                if success:
                    detail = "已上传 ✅" if upload_enabled else "已完成 ✅"
                    if warning_text:
                        detail = f"{detail}（{warning_text}）"
                    state["tasks"][s_id] = f"{prefix} : {detail}"
                    await user_db.mark_task_status(
                        task_id,
                        status="uploaded" if upload_enabled else "done",
                        status_detail=detail,
                        error=warning_text,
                        from_cache=True if cached else None,
                        progress_percent=100,
                        progress_label="已完成",
                        progress_source="apple-stage",
                    )
                    await asyncio.to_thread(complete_download_reservation, task_id)
                else:
                    detail = f"处理失败 ❌（{warning_text}）" if warning_text else "处理失败 ❌"
                    state["tasks"][s_id] = f"{prefix} : {detail}"
                    await user_db.mark_task_status(
                        task_id,
                        status="failed",
                        status_detail=detail,
                        error=warning_text,
                        from_cache=True if cached else None,
                    )
                    await asyncio.to_thread(fail_download_reservation, task_id)

                pending_uploads -= 1
                if pending_uploads <= 0:
                    upload_event.set()

            return on_d

        async def process_song(song_id: str, storefront: str, task_id: str, p_index=None):
            await user_db.create_task_run(
                task_id=task_id,
                request_id=request_id,
                song_id=song_id,
                user_id=update.effective_user.id,
                chat_id=update.effective_chat.id,
                message_id=msg.message_id,
                source_url=raw_url,
                source_type=url_obj.type,
                storefront=storefront.upper(),
                codec=codec,
                language=language,
                instance_alias=route_info["instance"]["alias"],
                title=None,
                artist=None,
                album=None,
                status="queued",
                status_detail="排队中 ⏳",
            )

            if not force_download and not upload_enabled:
                file_id = await user_db.get_cache(song_id, codec, language, loose_cache)
                if file_id:
                    state["tasks"][song_id] = f"[{song_id[-4:]}] 已命中缓存 ⚡"
                    await user_db.mark_task_status(task_id, status="cached", status_detail="已命中缓存 ⚡", from_cache=True)
                    await upload_worker.enqueue(UploadTask(
                        chat_id=msg.chat_id,
                        filename=None,
                        message_id=msg.message_id,
                        cached_file_id=file_id,
                        on_upload_start=make_on_start(song_id, task_id, True),
                        on_upload_done=make_on_done(song_id, task_id, True)
                    ))
                    return True

            state["tasks"][song_id] = f"[{song_id[-4:]}] 排队中 ⏳"
            telegram_tasks_listeners[song_id].append({
                "task_id": task_id,
                "chat_id": update.effective_chat.id,
                "message_id": msg.message_id,
                "codec": codec,
                "language": language,
                "title": None,
                "artist": None,
                "album": None,
                "source_url": raw_url,
                "admin_snapshot": None,
                "on_upload_start": make_on_start(song_id, task_id),
                "on_upload_done": make_on_done(song_id, task_id)
            })
            return False

        reservation_tracks = []
        track_lookup = {getattr(song_obj, 'id', None): (song_obj, p_index, album_override) for song_obj, p_index, album_override in songs_to_rip}
        if url_obj.type == URLType.Song and song_info:
            reservation_tracks = [apple_track_duplicate_payload(song_info, f"{request_id}-01", None, None, codec=codec)]
        elif url_obj.type == URLType.Album and album_info and album_info.data:
            album_data = album_info.data[0]
            album_attrs = getattr(album_data, 'attributes', None)
            reservation_tracks = [
                apple_track_duplicate_payload(track, f"{request_id}-{idx:02d}", getattr(album_data, 'id', None), getattr(album_attrs, 'name', None), codec=codec)
                for idx, track in enumerate(getattr(album_data.relationships.tracks, 'data', []), start=1)
                if getattr(track, 'id', None) in track_lookup
            ]
        if reservation_tracks:
            await asyncio.to_thread(reserve_download_identities, request_id, 'apple_music', reservation_tracks)

        actual_songs_to_rip = []
        for idx, (song_obj, p_index, album_override) in enumerate(songs_to_rip, start=1):
            task_id = f"{request_id}-{idx:02d}"
            is_cached = await process_song(song_obj.id, song_obj.storefront, task_id, p_index)
            if is_cached:
                await asyncio.to_thread(complete_download_reservation, task_id)
            else:
                actual_songs_to_rip.append((song_obj, p_index, album_override))

        parent_done = ParentDoneHandler(len(actual_songs_to_rip) if actual_songs_to_rip else 1, on_all_done)

        pending_uploads = len(songs_to_rip)
        if pending_uploads == 0:
            upload_event.set()

        if actual_songs_to_rip:
            for song_obj, p_index, album_override in actual_songs_to_rip:
                safely_create_task(
                    ripper.rip_song(
                        song_obj,
                        codec,
                        flags,
                        parent_done=parent_done,
                        playlist=p_index,
                        timeout_sec=bot_config.limits.task_timeout_sec,
                        album_override=album_override,
                    )
                )
        else:
            completed_event.set()
        # Wait for completion
        try:
            await completed_event.wait()
            await upload_event.wait()
        finally:
            state["done"] = True
            loop_task.cancel()
            await asyncio.to_thread(release_download_reservations, request_id)

        # Final Update
        text = "这次任务处理完了。\n\n结果如下：\n" + "\n".join(state["tasks"].values())
        skipped_note = format_skipped_artist_albums(skipped_artist_albums)
        if skipped_note:
            text += f"\n\n{skipped_note}"
        try:
            await context.bot.edit_message_text(text[:4000], chat_id=msg.chat_id, message_id=msg.message_id)
        except Exception:
            pass
