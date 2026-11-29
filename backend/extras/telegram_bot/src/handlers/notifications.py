import asyncio
import os
from collections import defaultdict
from pathlib import Path

from creart import it

from extras.telegram_bot.src.db import user_db
from extras.telegram_bot.src.duplicate_album_guard import fail_download_reservation
from extras.telegram_bot.src.handlers.deezer_metadata import AUDIO_SUFFIXES, postprocess_downloaded_audio
from extras.telegram_bot.src.upload import UploadTask
from src.config import Config
from src.task import Status

COVER_SUFFIXES = ("jpg", "jpeg", "png", "webp")


def _safe_name_part(value: str | None) -> str | None:
    text = str(value or '').strip()
    if not text:
        return None
    text = text.replace('\\', '_').replace('/', '_')
    text = ' '.join(text.split()).strip(' .')
    return text or None


def _am_target_parent(album_artist: str | None, album: str | None) -> Path | None:
    artist_part = _safe_name_part(album_artist)
    album_part = _safe_name_part(album)
    if not artist_part or not album_part:
        return None
    return Path(artist_part) / album_part


def _am_postprocess_task_dir(path: Path) -> Path:
    parent = path.parent
    grandparent = parent.parent
    great_grandparent = grandparent.parent
    try:
        from mutagen import File as MutagenFile
        media = MutagenFile(str(path), easy=True)
    except Exception:
        media = None
    if media:
        target_artist = _safe_name_part(((media.get('albumartist') or media.get('artist') or [None])[0]))
        grandparent_name = _safe_name_part(grandparent.name)
        if target_artist and grandparent_name and target_artist == grandparent_name:
            return great_grandparent
    return grandparent


def _cover_candidates(filename: str) -> list[Path]:
    path = Path(filename)
    candidates: list[Path] = []
    try:
        configured = getattr(it(Config).download, 'coverFormat', None)
    except Exception:
        configured = None
    if configured:
        candidates.append(path.with_name(f'cover.{configured}'))
    for suffix in COVER_SUFFIXES:
        candidate = path.with_name(f'cover.{suffix}')
        if candidate not in candidates:
            candidates.append(candidate)
    return candidates


async def _postprocess_am_file(filename: str, source_url: str | None = None) -> tuple[str, str | None, str | None, str | None, bytes | None]:
    path = Path(filename)
    if not path.exists() or path.suffix.lower() not in AUDIO_SUFFIXES:
        return filename, None, None, None, None
    task_dir = _am_postprocess_task_dir(path)
    result = await asyncio.to_thread(postprocess_downloaded_audio, [path], task_dir, source_url, False)
    files = result.get('files') or []
    processed_path = Path(files[0]) if files else path
    title = artist = album = None
    cover = None
    try:
        from mutagen import File as MutagenFile
        media = MutagenFile(str(processed_path), easy=True)
        if media:
            title = ((media.get('title') or [None])[0] or None)
            artist = ((media.get('artist') or media.get('albumartist') or [None])[0] or None)
            album = ((media.get('album') or [None])[0] or None)
    except Exception:
        pass
    for cover_path in _cover_candidates(str(processed_path)):
        if not cover_path.exists():
            continue
        try:
            cover = cover_path.read_bytes()
            break
        except Exception:
            cover = None
    return str(processed_path), title, artist, album, cover


async def _safe_postprocess_am_file(filename: str, source_url: str | None = None) -> tuple[str, str | None, str | None, str | None, bytes | None]:
    try:
        return await _postprocess_am_file(filename, source_url)
    except Exception:
        return filename, None, None, None, None


async def _safe_cover_bytes(filename: str) -> bytes | None:
    for cover_path in _cover_candidates(filename):
        if not cover_path.exists():
            continue
        try:
            return await asyncio.to_thread(cover_path.read_bytes)
        except Exception:
            continue
    return None


def _am_retarget_uploaded_file(filename: str, album_artist: str | None, album: str | None) -> str:
    target_parent = _am_target_parent(album_artist, album)
    if not target_parent:
        return filename
    path = Path(filename)
    try:
        current_rel = path.resolve().relative_to(Path('downloads').resolve())
    except Exception:
        return filename
    if len(current_rel.parts) < 3:
        return filename
    target = Path('downloads').resolve() / target_parent / current_rel.name
    if target == path.resolve():
        return filename
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    path.replace(target)
    return str(target)


async def _read_audio_tag_triplet(filename: str) -> tuple[str | None, str | None, str | None]:
    try:
        from mutagen import File as MutagenFile
        media = await asyncio.to_thread(MutagenFile, filename, True)
        if not media:
            return None, None, None
        title = ((media.get('title') or [None])[0] or None)
        artist = ((media.get('artist') or media.get('albumartist') or [None])[0] or None)
        album = ((media.get('album') or [None])[0] or None)
        return title, artist, album
    except Exception:
        return None, None, None


async def _update_listener_metadata(listener: dict, filename: str, title: str | None, artist: str | None, album: str | None):
    task_id = listener.get('task_id')
    if task_id:
        await user_db.mark_task_status(
            task_id,
            status='waiting_upload',
            status_detail='等待回传结果 ⏳',
            title=title,
            artist=artist,
            album=album,
            progress_percent=96,
            progress_label='等待上传',
            progress_source='apple-stage',
        )
    listener['title'] = title
    listener['artist'] = artist
    listener['album'] = album
    listener['filename'] = filename


async def _enqueue_am_upload(upload_worker, listener: dict, filename: str, title: str | None, artist: str | None, cover: bytes | None, warning):
    await upload_worker.enqueue(UploadTask(
        chat_id=listener['chat_id'],
        filename=filename,
        message_id=listener['message_id'],
        title=title,
        performer=artist,
        cover=cover,
        cache_metadata={
            'adam_id': listener['song_id'],
            'codec': listener['codec'],
            'language': listener['language'],
        },
        on_upload_start=listener.get('on_upload_start'),
        on_upload_done=listener.get('on_upload_done'),
        warning=warning,
    ))


async def _handle_done_task_upload(task, upload_worker, listeners: list[dict], filename: str):
    processed_filename, title, artist, album, cover = await _safe_postprocess_am_file(
        filename,
        listeners[0].get('source_url') if listeners else None,
    )
    if processed_filename != filename and processed_filename:
        filename = processed_filename
    if title is None and artist is None and album is None:
        title, artist, album = await _read_audio_tag_triplet(filename)
    target_album = getattr(getattr(task, 'metadata', None), 'album', None) or album
    target_album_artist = getattr(getattr(task, 'metadata', None), 'album_artist', None) or artist
    filename = _am_retarget_uploaded_file(filename, target_album_artist, target_album)
    if cover is None:
        cover = await _safe_cover_bytes(filename)

    for listener in listeners:
        task_id = listener.get('task_id')
        if task_id:
            await _update_listener_metadata(listener, filename, title, target_album_artist or artist, target_album)
        await _enqueue_am_upload(upload_worker, listener, filename, title, target_album_artist or artist, cover, task.error)
        await enqueue_cover_upload(upload_worker, listener, filename)


def _attach_listener_runtime_fields(task, listeners: list[dict]):
    for listener in listeners:
        listener['song_id'] = task.adamId
    return listeners


telegram_tasks_listeners = defaultdict(list)


async def enqueue_cover_upload(upload_worker, listener, filename: str):
    if not upload_worker:
        return
    try:
        if not it(Config).upload.enable:
            return
    except Exception:
        return
    for cover_path in _cover_candidates(filename):
        if not cover_path.exists():
            continue
        await upload_worker.enqueue(UploadTask(
            chat_id=listener['chat_id'],
            filename=str(cover_path),
            message_id=listener['message_id'],
            title=cover_path.name,
        ))
        return


async def handle_task_complete(task, upload_worker):
    listeners = _attach_listener_runtime_fields(task, telegram_tasks_listeners.pop(task.adamId, []))
    if not listeners:
        return

    if task.status == Status.DONE:
        try:
            filename = getattr(task, 'local_filename', None)
            if filename and os.path.exists(filename):
                await _handle_done_task_upload(task, upload_worker, listeners, filename)
                return
        except Exception:
            pass

    for listener in listeners:
        if listener.get('task_id'):
            await asyncio.to_thread(fail_download_reservation, listener['task_id'])
        cb = listener.get('on_upload_done')
        if cb:
            await cb(False, task.error)
