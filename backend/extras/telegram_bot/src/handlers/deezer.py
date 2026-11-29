import asyncio
import os
import shlex
import shutil
import time
from pathlib import Path
from string import Formatter
from urllib.parse import urlparse

from telegram import Update
from telegram.ext import ContextTypes

from extras.telegram_bot.src.auth import check_auth, is_admin
from extras.telegram_bot.src.maintenance_gate import maintenance_enabled, maintenance_message
from extras.telegram_bot.src.tg_download_gate import tg_download_disabled_message, tg_download_enabled
from extras.telegram_bot.src.upload import UploadTask
from extras.telegram_bot.src.db import user_db
from extras.telegram_bot.src.handlers.deezer_metadata import postprocess_deezer_files
from extras.telegram_bot.src.music_account_sync import sync_streamrip_deezer_arl_from_unified_source
from extras.telegram_bot.src.handlers.qobuz import (
    AUDIO_EXTS,
    COVER_EXTS,
    QOBUZ_CLEAN_ROOT,
    _edit_report_text,
    _extract_percent_from_output,
    _run_command,
    _run_command_streaming,
    build_qobuz_upload_metadata_paths,
    extract_audio_metadata,
    format_qobuz_result_lines,
    qobuz_dashboard_target_parent,
    stage_qobuz_upload_files,
)
from src.config import Config
from creart import it

DEEZER_TASK_ROOT = Path("downloads") / "deezer_tasks"
DEEZER_TIMEOUT_SEC = int(os.getenv("DEEZER_DOWNLOAD_TIMEOUT_SEC", "3600") or 3600)
DEEZER_UPLOAD_TIMEOUT_SEC = int(os.getenv("DEEZER_UPLOAD_TIMEOUT_SEC", "3600") or 3600)
DEEZER_COMMAND_ENV = "DEEZER_DOWNLOAD_COMMAND"


class SafeFormatDict(dict):
    def __missing__(self, key):
        raise KeyError(f"unsupported placeholder: {key}")


def is_supported_deezer_url(url: str) -> bool:
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return False
    host = parsed.netloc.lower()
    return parsed.scheme in {"http", "https"} and (host == "deezer.page.link" or host == "deezer.com" or host.endswith(".deezer.com"))


def deezer_source_type_from_url(url: str) -> str:
    try:
        parts = {p.lower() for p in urlparse(url).path.split("/") if p}
    except Exception:
        return "deezer_album"
    if "artist" in parts:
        return "deezer_artist"
    if "track" in parts:
        return "deezer_track"
    if "playlist" in parts:
        return "deezer_playlist"
    return "deezer_album"


def _format_command_part(part: str, values: dict[str, str]) -> str:
    fields = [name for _, name, _, _ in Formatter().parse(part) if name]
    if not fields:
        return part
    return part.format_map(SafeFormatDict(values))


def build_deezer_command(task_dir: Path, url: str, title: str | None = None, artist: str | None = None) -> list[str]:
    template = (os.getenv(DEEZER_COMMAND_ENV) or "").strip()
    if not template:
        template = "/opt/applemusicdecrypt/tools/deezer_download_streamrip.sh {url} {task_dir}"
    values = {
        "url": url,
        "task_dir": str(task_dir),
        "title": title or "",
        "artist": artist or "",
    }
    cmd = [_format_command_part(part, values) for part in shlex.split(template)]
    if not cmd:
        raise RuntimeError(f"Deezer 下载命令未配置：请在下载端设置 {DEEZER_COMMAND_ENV}")
    return cmd


def _find_files(root: Path, suffixes: set[str]) -> list[Path]:
    if not root.exists():
        return []
    return sorted(
        [p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in suffixes],
        key=lambda item: item.as_posix().lower(),
    )


def build_deezer_task_payload(
    task_id: str,
    request_id: str,
    user_id: int,
    chat_id: int,
    message_id: int,
    source_url: str,
    status: str,
    status_detail: str | None = None,
    title: str | None = None,
    artist: str | None = None,
    album: str | None = None,
    error: str | None = None,
) -> dict:
    return {
        "task_id": task_id,
        "request_id": request_id,
        "song_id": source_url,
        "user_id": user_id,
        "chat_id": chat_id,
        "message_id": message_id,
        "source_url": source_url,
        "source_type": deezer_source_type_from_url(source_url),
        "storefront": "DEEZER",
        "codec": "FLAC",
        "language": "native",
        "instance_alias": "deezer-adapter",
        "title": title,
        "artist": artist,
        "album": album or title,
        "status": status,
        "status_detail": status_detail,
        "error": error,
    }


async def _create_deezer_task_run(task_id: str, payload: dict):
    await user_db.create_task_run(**payload)


async def _mark_deezer_task(task_id: str, status: str, detail: str | None = None, error: str | None = None, title: str | None = None, artist: str | None = None, album: str | None = None, progress_percent: float | None = None, progress_label: str | None = None, downloaded_bytes: int | None = None, total_bytes: int | None = None, progress_source: str | None = None):
    await user_db.mark_task_status(
        task_id,
        status=status,
        status_detail=detail,
        error=error,
        title=title,
        artist=artist,
        album=album,
        progress_percent=progress_percent,
        progress_label=progress_label,
        downloaded_bytes=downloaded_bytes,
        total_bytes=total_bytes,
        progress_source=progress_source,
    )


async def _cleanup_task_dir(task_dir: Path):
    await asyncio.to_thread(lambda: shutil.rmtree(task_dir, ignore_errors=True))


@check_auth
async def ddl_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message:
        return
    # Deezer 已关闭：仅保留 Apple Music 下载
    await update.message.reply_text("Deezer 下载已关闭，仅支持 Apple Music 下载。")
    return
    if not getattr(context, "from_dashboard", False) and maintenance_enabled() and not is_admin(update.effective_user.id):
        await update.message.reply_text(maintenance_message())
        return
    if not getattr(context, "from_dashboard", False) and not tg_download_enabled() and not is_admin(update.effective_user.id):
        await update.message.reply_text(tg_download_disabled_message())
        return

    raw_url = " ".join(getattr(context, "args", []) or []).strip()
    if not raw_url:
        raw_url = (update.message.text or "").replace("/ddl", "", 1).strip()
    if not raw_url:
        await update.message.reply_text("请这样发送：\n/ddl <Deezer 专辑、歌曲或歌单链接>")
        return
    if not is_supported_deezer_url(raw_url):
        await update.message.reply_text("这看起来不是 Deezer 链接，请发送 deezer.com 或 deezer.page.link 链接。")
        return

    deezer_lock = context.bot_data.setdefault("deezer_lock", asyncio.Lock())
    if deezer_lock.locked():
        await update.message.reply_text("当前已有 Deezer 任务在处理，请稍后再试。")
        return

    title = getattr(context, "deezer_title", None)
    artist = getattr(context, "deezer_artist", None)
    try:
        await asyncio.to_thread(sync_streamrip_deezer_arl_from_unified_source)
    except Exception as exc:
        await update.message.reply_text(f"Deezer 配置同步失败：{exc}")
        return

    report_msg = await update.message.reply_text("已收到 Deezer 链接。\n正在交给下载端适配器处理。")

    async with deezer_lock:
        request_id = f"deezer-{int(time.time())}-{update.effective_user.id}"
        task_id = request_id
        task_dir = DEEZER_TASK_ROOT / request_id
        task_dir.mkdir(parents=True, exist_ok=True)
        await _create_deezer_task_run(task_id, build_deezer_task_payload(
            task_id=task_id,
            request_id=request_id,
            user_id=update.effective_user.id,
            chat_id=update.effective_chat.id,
            message_id=report_msg.message_id,
            source_url=raw_url,
            status="queued",
            status_detail="Deezer 排队中 ⏳",
            title=title,
            artist=artist,
            album=title,
        ))

        upload_worker = context.bot_data.get("upload_worker")
        upload_enabled = bool(it(Config).upload.enable)
        uploaded: list[str] = []
        failed: list[str] = []

        try:
            cmd = build_deezer_command(task_dir, raw_url, title=title, artist=artist)
            await _edit_report_text(report_msg, "Deezer 任务开始下载。\n阶段：下载端适配器运行中 ⬇️")
            await _mark_deezer_task(task_id, "downloading", "Deezer 下载端适配器运行中 ⬇️", title=title, artist=artist, album=title, progress_percent=8, progress_label='下载端适配器运行中', progress_source='deezer-stage')
            async def _on_output(_line: str, output: str):
                percent = _extract_percent_from_output(output)
                if percent is None:
                    return
                await _mark_deezer_task(
                    task_id,
                    'downloading',
                    f'Deezer 下载中 {int(percent)}%',
                    title=title,
                    artist=artist,
                    album=title,
                    progress_percent=max(8.0, min(70.0, percent * 0.7)),
                    progress_label=f'Deezer 下载中 {int(percent)}%',
                    progress_source='deezer-cli',
                )
            code, output = await _run_command_streaming(cmd, DEEZER_TIMEOUT_SEC, _on_output)
            if code != 0:
                tail = output[-1200:]
                if "AuthenticationError" in output or "MissingCredentialsError" in output or "Deezer ARL 未配置" in output:
                    raise RuntimeError("Deezer 下载端认证失败：streamrip 的 Deezer 登录态已失效或未配置 ARL")
                raise RuntimeError(f"Deezer 下载命令失败：{tail}")

            audio_files = _find_files(task_dir, AUDIO_EXTS)
            cover_files = _find_files(task_dir, COVER_EXTS)
            if not audio_files:
                raise RuntimeError("Deezer 下载命令已结束，但没有找到音频文件")
            await _edit_report_text(report_msg, f"Deezer 下载完成，找到 {len(audio_files)} 个音频文件、{len(cover_files)} 张封面图。\n阶段：元数据与歌词优化中 🏷️")
            await _mark_deezer_task(task_id, "processing", "Deezer 元数据与歌词优化中 🏷️", progress_percent=78, progress_label='元数据与歌词优化中', progress_source='deezer-stage')
            postprocess_summary = await asyncio.to_thread(postprocess_deezer_files, audio_files, task_dir, raw_url)
            cover_files = _find_files(task_dir, COVER_EXTS)

            if not upload_worker:
                await _mark_deezer_task(task_id, "failed", "Deezer 上传组件未初始化 ❌")
                await _edit_report_text(report_msg, f"Deezer 下载完成，但上传组件未初始化，无法上传到服务器。\n{postprocess_summary}")
                return

            await _edit_report_text(report_msg, f"Deezer 下载完成，找到 {len(audio_files)} 个音频文件、{len(cover_files)} 张封面图。\n{postprocess_summary}\n阶段：{'上传到服务器中 ☁️' if upload_enabled else '回传中 ⬆️'}")
            await _mark_deezer_task(task_id, "uploading", "Deezer 上传到服务器中 ☁️" if upload_enabled else "Deezer 回传中 ⬆️", progress_percent=92, progress_label='上传中', progress_source='deezer-stage')

            dashboard_album = (getattr(context, 'dashboard_album', None) or '').strip() if getattr(context, 'from_dashboard', False) else ''
            dashboard_album_artist = (getattr(context, 'dashboard_album_artist', None) or '').strip() if getattr(context, 'from_dashboard', False) else ''
            target_parent = qobuz_dashboard_target_parent(dashboard_album_artist, dashboard_album)
            metadata_paths = build_qobuz_upload_metadata_paths(task_dir, audio_files, cover_files, target_parent=target_parent)

            done_event = asyncio.Event()
            upload_files = stage_qobuz_upload_files(
                task_dir,
                QOBUZ_CLEAN_ROOT,
                audio_files + cover_files,
                use_metadata_paths=True,
                metadata_paths=metadata_paths,
                target_parent=target_parent,
            )
            remaining = len(upload_files)

            def make_done_callback(display_name: str):
                async def on_done(success: bool, error: Exception | None):
                    nonlocal remaining
                    if success:
                        uploaded.append(display_name)
                    else:
                        reason = str(error).strip() if error else "未知原因"
                        failed.append(f"{display_name}：{reason}")
                    remaining -= 1
                    if remaining <= 0:
                        done_event.set()
                return on_done

            for media_file in upload_files:
                if media_file.suffix.lower() in AUDIO_EXTS:
                    item_title, item_artist = extract_audio_metadata(media_file)
                    display_name = f"{item_artist} - {item_title}" if item_artist and item_title else media_file.name
                else:
                    item_title, item_artist = media_file.name, None
                    display_name = f"封面图：{media_file.name}"
                await upload_worker.enqueue(UploadTask(
                    chat_id=update.effective_chat.id,
                    filename=str(media_file),
                    message_id=report_msg.message_id,
                    title=item_title,
                    performer=item_artist,
                    on_upload_done=make_done_callback(display_name),
                ))

            try:
                await asyncio.wait_for(done_event.wait(), timeout=DEEZER_UPLOAD_TIMEOUT_SEC)
            except asyncio.TimeoutError:
                failed.append("上传等待超时：服务器上传队列长时间没有返回结果")

            ok_lines = format_qobuz_result_lines(uploaded, "✅")
            fail_lines = format_qobuz_result_lines(failed, "❌", max_items=15, max_chars=1000)
            final_status = "uploaded" if not failed else ("failed" if not uploaded else "done")
            await _mark_deezer_task(task_id, final_status, f"Deezer 处理完成：成功 {len(uploaded)}，失败 {len(failed)}", error="\n".join(failed[:5]) if failed else None)
            await _edit_report_text(report_msg, f"Deezer 任务处理完成。\n\n成功：{len(uploaded)} 首\n{ok_lines}\n\n失败：{len(failed)} 首\n{fail_lines}")
        except Exception as exc:
            await _mark_deezer_task(task_id, "failed", "Deezer 任务异常中断 ❌", error=str(exc), title=title, artist=artist, album=title)
            await _edit_report_text(report_msg, f"Deezer 任务异常中断 ❌\n原因：{exc}")
        finally:
            await _cleanup_task_dir(task_dir)
