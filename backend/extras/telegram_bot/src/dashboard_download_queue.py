import asyncio
import json
import logging
import shutil
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from extras.telegram_bot.src.instance_switch import probe_instance

from extras.telegram_bot.src.config import bot_config
from extras.telegram_bot.src.handlers.download import dl_handler
from extras.telegram_bot.src.handlers.qobuz import qdl_handler
from extras.telegram_bot.src.handlers.deezer import ddl_handler
from extras.telegram_bot.src.auth import is_admin
from extras.telegram_bot.src.maintenance_gate import maintenance_enabled

QUEUE_ROOT = Path("extras/telegram_bot/dashboard_queue")
PENDING_DIR = QUEUE_ROOT / "pending"
PROCESSING_DIR = QUEUE_ROOT / "processing"
DONE_DIR = QUEUE_ROOT / "done"
FAILED_DIR = QUEUE_ROOT / "failed"

logger = logging.getLogger(__name__)


class DashboardMessage:
    def __init__(self, bot, chat_id: int, text: str):
        self.bot = bot
        self.chat_id = chat_id
        self.text = text
        self.message_id = None

    async def reply_text(self, text: str, **kwargs):
        msg = await self.bot.send_message(chat_id=self.chat_id, text=text, **kwargs)
        return msg


class DashboardUpdate:
    def __init__(self, bot, chat_id: int, text: str, user_id: int | None = None):
        effective_user_id = user_id if user_id is not None else chat_id
        self.effective_user = SimpleNamespace(id=effective_user_id, language_code="zh-hans")
        self.effective_chat = SimpleNamespace(id=chat_id)
        self.message = DashboardMessage(bot, chat_id, text)


class DashboardContext:
    def __init__(self, application, args: list[str], text: str):
        self.application = application
        self.bot = application.bot
        self.bot_data = application.bot_data
        self.args = args
        self._text = text
        self.from_dashboard = True
        self.dashboard_album = None
        self.dashboard_album_artist = None
        self.dashboard_album_id = None


def _job_effective_user_id(job: dict) -> int:
    try:
        return int(job.get("effective_user_id") or job.get("chat_id") or job.get("telegram_user_id") or 0)
    except Exception:
        return 0


def _maintenance_blocks_job(job: dict) -> bool:
    user_id = _job_effective_user_id(job)
    return maintenance_enabled() and not is_admin(user_id)


def _rewrite_apple_music_storefront(url: str, storefront: str | None, language: str | None = None) -> str:
    target = (storefront or '').strip().lower()
    if not target:
        return url
    parts = urlsplit(url)
    segs = list(parts.path.split('/'))
    # Apple Music URL path is /{storefront}/{type}/... ; the storefront is the
    # first path segment (segs[1]). The old code looked for a 'music' segment
    # in the path, but 'music' is the hostname (music.apple.com), so it never
    # rewrote anything and US links were rejected by the CN-only instance.
    if len(segs) < 2 or not segs[1]:
        return url
    segs[1] = target
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    lang = (language or '').strip()
    if lang:
        query['l'] = lang
    return urlunsplit((parts.scheme, parts.netloc, '/'.join(segs), urlencode(query), parts.fragment))


async def _local_supported_storefront() -> str | None:
    try:
        local = await probe_instance('local')
    except Exception:
        return None
    if not local.get('status'):
        return None
    regions = [str(item).strip().lower() for item in (local.get('regions') or []) if str(item).strip()]
    return regions[0] if regions else None


async def process_dashboard_job(application, job_path: Path):
    job = json.loads(job_path.read_text())
    try:
        chat_id = int(job.get("chat_id") or job.get("telegram_user_id") or 0)
    except Exception:
        chat_id = 0
    if chat_id <= 0:
        raise RuntimeError("dashboard job missing telegram user id")
    source = (job.get("source") or "").strip()
    url = (job.get("url") or "").strip()
    if source not in {"apple_music", "qobuz", "deezer"} or not url:
        raise RuntimeError("invalid dashboard download job")
    effective_user_id = int(job.get("effective_user_id") or chat_id)
    force_flag = bool(job.get("force_download"))
    if source == "qobuz":
        text = f"/qdl {'--no-db ' if force_flag else ''}{url}"
        update = DashboardUpdate(application.bot, chat_id, text, effective_user_id)
        context = DashboardContext(application, ["--no-db", url] if force_flag else [url], text)
        context.dashboard_album = job.get("album")
        context.dashboard_album_artist = job.get("album_artist")
        context.dashboard_album_id = job.get("album_id")
        await qdl_handler(update, context)
    elif source == "deezer":
        text = f"/ddl {url}"
        update = DashboardUpdate(application.bot, chat_id, text, effective_user_id)
        context = DashboardContext(application, [url], text)
        context.deezer_title = job.get("title")
        context.deezer_artist = job.get("artist")
        context.dashboard_album = job.get("album")
        context.dashboard_album_artist = job.get("album_artist")
        context.dashboard_album_id = job.get("album_id")
        await ddl_handler(update, context)
    else:
        codec = (job.get("codec") or "").strip().lower()
        storefront = (job.get("storefront") or '').strip().lower()
        language = (job.get("language") or '').strip()
        local_storefront = await _local_supported_storefront()
        effective_storefront = local_storefront or storefront
        effective_url = _rewrite_apple_music_storefront(url, effective_storefront, language)
        args = [effective_url]
        text = f"/dl {effective_url}"
        if force_flag:
            args.append("-f")
            text += " -f"
        if codec:
            args.extend(["-c", codec])
            text += f" -c {codec}"
        update = DashboardUpdate(application.bot, chat_id, text, effective_user_id)
        context = DashboardContext(application, args, text)
        context.dashboard_album = job.get("album")
        context.dashboard_album_artist = job.get("album_artist")
        context.dashboard_album_id = job.get("album_id")
        await dl_handler(update, context)
    outcome = getattr(context, 'dashboard_outcome', None)
    if isinstance(outcome, dict) and outcome.get('ok') is False:
        reason = str(outcome.get('reason') or 'dashboard download produced no tasks')
        logger.warning('dashboard job produced no tasks: %s', reason[:300])
        raise RuntimeError(reason)


def ensure_queue_dirs():
    for directory in (PENDING_DIR, PROCESSING_DIR, DONE_DIR, FAILED_DIR):
        directory.mkdir(parents=True, exist_ok=True)


def _write_failed_job(path: Path, payload: dict):
    payload["queue_status"] = "failed"
    payload["failed_at"] = int(time.time())
    path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def _mark_job_submitted(path: Path):
    payload = json.loads(path.read_text())
    payload["queue_status"] = "submitted"
    payload["submitted_at"] = int(time.time())
    payload["queue_detail"] = "已提交到下载系统，真实进度以任务记录为准"
    path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def recover_processing_jobs():
    for path in sorted(PROCESSING_DIR.glob("*.json"), key=lambda item: item.stat().st_mtime):
        target = PENDING_DIR / path.name
        if target.exists():
            try:
                payload = json.loads(path.read_text())
            except Exception:
                payload = {"job": path.name}
            payload["error"] = "dashboard queue duplicate processing job recovered"
            _write_failed_job(FAILED_DIR / path.name, payload)
            path.unlink(missing_ok=True)
        else:
            path.replace(target)


async def _process_pending_jobs(application):
    pending = sorted(PENDING_DIR.glob("*.json"), key=lambda path: path.stat().st_mtime)
    for path in pending:
        try:
            queued_job = json.loads(path.read_text())
        except Exception:
            queued_job = None
        if queued_job and _maintenance_blocks_job(queued_job):
            continue
        processing = PROCESSING_DIR / path.name
        try:
            path.replace(processing)
        except FileNotFoundError:
            continue
        try:
            await process_dashboard_job(application, processing)
        except Exception as exc:
            logger.warning('dashboard job %s failed: %s', path.name, str(exc)[:300])
            failed = FAILED_DIR / path.name
            try:
                payload = json.loads(processing.read_text())
            except Exception:
                payload = {}
            payload["error"] = str(exc)[:4000]
            _write_failed_job(failed, payload)
            processing.unlink(missing_ok=True)
        else:
            done = DONE_DIR / path.name
            try:
                _mark_job_submitted(processing)
                shutil.move(str(processing), str(done))
            except FileNotFoundError:
                pass
            except Exception as exc:
                try:
                    payload = json.loads(processing.read_text())
                except Exception:
                    payload = {"job": path.name}
                payload["error"] = f"dashboard queue submitted move failed: {str(exc)[:400]}"
                _write_failed_job(FAILED_DIR / path.name, payload)
                processing.unlink(missing_ok=True)


async def dashboard_queue_worker(application):
    ensure_queue_dirs()
    recover_processing_jobs()
    while True:
        try:
            await _process_pending_jobs(application)
        except Exception as exc:
            payload = {"error": f"dashboard queue worker loop failed: {str(exc)[:500]}"}
            _write_failed_job(FAILED_DIR / f"worker-{int(time.time())}.json", payload)
        await asyncio.sleep(2)
