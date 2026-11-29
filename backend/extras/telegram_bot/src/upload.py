import asyncio
import os
import shutil
from pathlib import Path
from typing import NamedTuple, Optional, Callable, Awaitable
from urllib.parse import quote

import httpx
from mutagen import File as MutagenFile
from telegram.error import NetworkError, TimedOut
from tenacity import retry, wait_exponential, stop_after_attempt, retry_if_exception_type
from creart import it

from extras.telegram_bot.src.config import bot_config
from extras.telegram_bot.src.db import user_db
from src.config import Config


class UploadTask(NamedTuple):
    chat_id: int
    filename: Optional[str]
    message_id: int
    title: Optional[str] = None
    performer: Optional[str] = None
    cover: Optional[bytes] = None
    cache_metadata: dict = None
    cached_file_id: Optional[str] = None
    on_upload_start: Optional[Callable[[], Awaitable[None]]] = None
    on_upload_done: Optional[Callable[[bool, Optional[Exception]], Awaitable[None]]] = None
    warning: Optional[Exception] = None


class UploadWorker:
    def __init__(self, bot):
        self.queue = asyncio.Queue()
        self.bot = bot
        self._worker_task = None
        self._webdav_mount_root = Path('/mnt/webdav')

    def start(self):
        if not self._worker_task:
            self._worker_task = asyncio.create_task(self._process_queue())

    def stop(self):
        if self._worker_task:
            self._worker_task.cancel()
            self._worker_task = None

    async def enqueue(self, task: UploadTask):
        await self.queue.put(task)

    def _storage_enabled(self) -> bool:
        return bool(it(Config).upload.enable)

    def _local_delete_enabled(self) -> bool:
        if self._storage_enabled():
            return bool(it(Config).upload.deleteLocalAfterUpload)
        return not bot_config.system.keep_file

    def _relative_media_path(self, filename: str) -> str:
        file_path = Path(filename).resolve()
        downloads_root = Path("downloads").resolve()
        try:
            return file_path.relative_to(downloads_root).as_posix()
        except ValueError:
            inferred = self._infer_media_path_from_tags(file_path)
            return inferred or file_path.name

    def _infer_media_path_from_tags(self, file_path: Path) -> str | None:
        try:
            media = MutagenFile(str(file_path), easy=True)
        except Exception:
            return None
        if not media:
            return None
        artist = self._safe_path_part((media.get("albumartist") or media.get("artist") or [None])[0])
        album = self._safe_path_part((media.get("album") or [None])[0])
        title = self._safe_path_part((media.get("title") or [None])[0])
        track = self._track_prefix((media.get("tracknumber") or media.get("track") or [None])[0])
        if not artist or not album:
            return None
        filename = file_path.name
        if title:
            stem = f"{track} - {title}" if track else title
            filename = f"{stem}{file_path.suffix}"
        return f"{artist}/{album}/{filename}"

    def _safe_path_part(self, value) -> str | None:
        text = str(value or '').strip()
        if not text:
            return None
        text = text.replace('\\', '_').replace('/', '_')
        text = ' '.join(text.split()).strip(' .')
        return text or None

    def _track_prefix(self, value) -> str:
        text = str(value or '').strip()
        if not text:
            return ''
        digits = ''.join(ch for ch in text if ch.isdigit())
        if not digits:
            return ''
        try:
            return f"{int(digits):02d}"
        except Exception:
            return ''






























































    def _join_remote_path(self, base_path: str, relative_path: str) -> str:
        clean_base = "/" + base_path.strip("/") if base_path.strip("/") else ""
        return f"{clean_base}/{relative_path.lstrip('/')}"

    def _remote_url(self, base_url: str, remote_path: str) -> str:
        parts = [quote(p, safe="") for p in remote_path.split("/") if p]
        if not parts:
            return base_url.rstrip("/") + "/"
        return base_url.rstrip("/") + "/" + "/".join(parts)

    def _mount_target_path(self, remote_path: str) -> Path:
        return self._webdav_mount_root / remote_path.lstrip('/')

    def _can_use_webdav_mount(self) -> bool:
        try:
            return self._webdav_mount_root.exists() and self._webdav_mount_root.is_dir() and os.access(self._webdav_mount_root, os.W_OK)
        except Exception:
            return False

    def _upload_webdav_via_mount_sync(self, filename: str, remote_path: str) -> str:
        if not self._can_use_webdav_mount():
            raise RuntimeError('WebDAV mount unavailable')
        target = self._mount_target_path(remote_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(filename, target)
        return remote_path

    def _ensure_webdav_dirs_sync(self, client: httpx.Client, base_url: str, remote_dir: str):
        parts = [p for p in remote_dir.split("/") if p]
        current = ""
        for part in parts:
            current += "/" + part
            url = self._remote_url(base_url, current)
            resp = client.request("MKCOL", url)
            if resp.status_code not in (200, 201, 204, 301, 405):
                raise RuntimeError(f"MKCOL {current} 失败: HTTP {resp.status_code} {resp.text[:200]}")

    def _upload_webdav_sync(self, filename: str) -> str:
        cfg = it(Config).upload.webdav
        relative_path = self._relative_media_path(filename)
        remote_path = self._join_remote_path(cfg.basePath, relative_path)
        remote_dir = str(Path(remote_path).parent).replace("\\", "/")
        base_url = cfg.url.rstrip("/")

        try:
            with httpx.Client(
                auth=(cfg.username, cfg.password),
                timeout=cfg.timeout,
                follow_redirects=True,
            ) as client:
                if remote_dir not in ("", ".", "/"):
                    self._ensure_webdav_dirs_sync(client, base_url, remote_dir)
                with open(filename, "rb") as f:
                    resp = client.put(self._remote_url(base_url, remote_path), content=f)
                if resp.status_code not in (200, 201, 204):
                    raise RuntimeError(f"PUT {remote_path} 失败: HTTP {resp.status_code} {resp.text[:200]}")
            return remote_path
        except Exception as exc:
            if 'HTTP 405' not in str(exc):
                raise
            return self._upload_webdav_via_mount_sync(filename, remote_path)

    async def _upload_to_storage(self, task: UploadTask) -> str:
        provider = it(Config).upload.provider.lower().strip()
        if provider != "webdav":
            raise RuntimeError(f"暂不支持的上传 provider: {provider}")
        return await asyncio.to_thread(self._upload_webdav_sync, task.filename)

    @retry(
        retry=retry_if_exception_type((NetworkError, TimedOut)),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        stop=stop_after_attempt(5)
    )
    async def _send_file_with_retry(self, task: UploadTask):
        try:
            duration = 0
            if task.filename:
                try:
                    m_file = MutagenFile(task.filename)
                    if m_file and m_file.info:
                        duration = int(m_file.info.length)
                except Exception:
                    pass

            thumb_bytes = None
            if task.cover:
                def resize_cover(cover_bytes):
                    from io import BytesIO
                    from PIL import Image
                    try:
                        img = Image.open(BytesIO(cover_bytes))
                        img.thumbnail((320, 320), Image.Resampling.LANCZOS)
                        if img.mode != "RGB":
                            img = img.convert("RGB")
                        out = BytesIO()
                        img.save(out, format="JPEG", quality=85)
                        t_bytes = out.getvalue()

                        if len(t_bytes) > 200 * 1024:
                            out = BytesIO()
                            img.save(out, format="JPEG", quality=60)
                            t_bytes = out.getvalue()
                        return t_bytes
                    except Exception as e:
                        print(f"Thumbnail resize failed: {e}")
                        return None

                try:
                    thumb_bytes = await asyncio.to_thread(resize_cover, task.cover)
                except Exception as e:
                    print(f"Async thumbnail resize failed: {e}")

            return await self.bot.send_audio(
                chat_id=task.chat_id,
                audio=task.filename,
                title=task.title,
                performer=task.performer,
                duration=duration,
                thumbnail=thumb_bytes,
                write_timeout=300,
                read_timeout=300,
                reply_to_message_id=task.message_id
            )
        except Exception as e:
            await self.bot.send_message(
                chat_id=task.chat_id,
                text=f"回传音频失败：{os.path.basename(task.filename)}\n原因：{e}",
                reply_to_message_id=task.message_id,
            )
            raise e

    @retry(
        retry=retry_if_exception_type((NetworkError, TimedOut)),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        stop=stop_after_attempt(5)
    )
    async def _send_cached_file_with_retry(self, chat_id: int, file_id: str, report_msg_id: int):
        try:
            await self.bot.send_audio(chat_id=chat_id, audio=file_id, reply_to_message_id=report_msg_id)
        except Exception as e:
            await self.bot.send_message(
                chat_id=chat_id,
                text=f"缓存回传失败：{e}",
                reply_to_message_id=report_msg_id,
            )
            raise e

    async def _process_queue(self):
        while True:
            try:
                task: UploadTask = await self.queue.get()
                final_warning = task.warning

                if self._storage_enabled():
                    if not task.filename or not os.path.exists(task.filename):
                        missing_warning = task.warning or FileNotFoundError(f"上传文件不存在：{task.filename or '未提供文件路径'}")
                        if task.on_upload_done:
                            await task.on_upload_done(False, missing_warning)
                        self.queue.task_done()
                        continue

                    success = False
                    try:
                        if task.on_upload_start:
                            await task.on_upload_start()
                        remote_path = await self._upload_to_storage(task)
                        success = True
                        _ = remote_path
                    except Exception as e:
                        final_warning = e
                        try:
                            await self.bot.send_message(
                                chat_id=task.chat_id,
                                text=f"上传到服务器失败：{os.path.basename(task.filename)}\n原因：{e}",
                                reply_to_message_id=task.message_id,
                            )
                        except Exception:
                            pass
                    finally:
                        try:
                            if task.on_upload_done:
                                await task.on_upload_done(success, final_warning)
                        except Exception as callback_error:
                            print(f"Upload done callback failed: {callback_error}")
                        if success and self._local_delete_enabled():
                            try:
                                os.remove(task.filename)
                            except OSError:
                                pass
                        self.queue.task_done()
                    continue

                if task.cached_file_id:
                    try:
                        if task.on_upload_start:
                            await task.on_upload_start()
                        await self._send_cached_file_with_retry(task.chat_id, task.cached_file_id, task.message_id)
                    except Exception as e:
                        final_warning = e
                    finally:
                        if task.on_upload_done:
                            await task.on_upload_done(True if final_warning == task.warning else False, final_warning)
                        self.queue.task_done()
                    continue

                if not task.filename or not os.path.exists(task.filename):
                    missing_warning = task.warning or FileNotFoundError(f"上传文件不存在：{task.filename or '未提供文件路径'}")
                    if task.on_upload_done:
                        await task.on_upload_done(False, missing_warning)
                    self.queue.task_done()
                    continue

                success = False
                try:
                    if task.on_upload_start:
                        await task.on_upload_start()
                    msg = await self._send_file_with_retry(task)
                    if msg and getattr(msg, 'audio', None) and task.cache_metadata:
                        await user_db.set_cache(
                            adam_id=task.cache_metadata["adam_id"],
                            codec=task.cache_metadata["codec"],
                            language=task.cache_metadata["language"],
                            file_id=msg.audio.file_id
                        )
                    success = True
                except Exception as e:
                    final_warning = e
                    success = False
                finally:
                    try:
                        if task.on_upload_done:
                            await task.on_upload_done(success, final_warning)
                    except Exception as callback_error:
                        print(f"Upload done callback failed: {callback_error}")
                    if success and self._local_delete_enabled():
                        try:
                            os.remove(task.filename)
                        except OSError:
                            pass
                    self.queue.task_done()
            except asyncio.CancelledError:
                break
            except Exception as e:
                text = str(e)
                if "bound to a different event loop" in text or "Event loop is closed" in text:
                    break
                print(f"UploadWorker unexpected error: {e}")


def check_disk_space(required_bytes: int = 5 * 1024 * 1024 * 1024) -> bool:
    """Check if there is at least `required_bytes` of free disk space in the downloads directory."""
    target_dir = os.path.abspath("downloads")
    if not os.path.exists(target_dir):
        os.makedirs(target_dir, exist_ok=True)
    total, used, free = shutil.disk_usage(target_dir)
    return free > required_bytes
