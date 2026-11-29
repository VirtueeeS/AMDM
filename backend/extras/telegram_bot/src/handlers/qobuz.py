import asyncio
import configparser
import html
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import httpx
from urllib.parse import urlparse, unquote
from typing import Iterable, NamedTuple

from mutagen import File as MutagenFile
from telegram import Update
from telegram.ext import ContextTypes

from extras.telegram_bot.src.auth import check_auth, is_admin
from extras.telegram_bot.src.tg_download_gate import tg_download_disabled_message, tg_download_enabled
from extras.telegram_bot.src.maintenance_gate import maintenance_enabled, maintenance_message
from extras.telegram_bot.src.upload import UploadTask
from extras.telegram_bot.src.db import user_db
from extras.telegram_bot.src.artist_link_filter import (
    filter_qobuz_artist_albums,
    format_skipped_artist_albums,
    qobuz_album_url,
)
from extras.telegram_bot.src.duplicate_album_guard import (
    find_duplicate_album,
    find_duplicate_candidate,
    reserve_download_identities,
    release_download_reservations,
    complete_download_reservation,
    format_duplicate_album_message,
)
from extras.telegram_bot.src.qobuz_metadata_mapping import (
    apply_musicbrainz_mapping_to_files,
    build_qobuz_mapping_summary,
    format_qobuz_mapping_detail,
    is_protected_latin_artist_name,
    is_latin_only_text,
)
from src.config import Config
from creart import it

AUDIO_EXTS = {".flac", ".m4a", ".mp3", ".ogg", ".opus", ".wav", ".aac"}
COVER_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
COVER_NAMES = {"cover", "folder", "front", "album", "artwork"}
QOBUZ_DOWNLOAD_ROOT = Path("downloads") / "Qobuz"
QOBUZ_TASK_ROOT = Path("downloads") / "qobuz_tasks"
QOBUZ_CLEAN_ROOT = Path("downloads")
QOBUZ_TIMEOUT_SEC = 3600
QOBUZ_ARTIST_TIMEOUT_SEC = 14400
QOBUZ_UPLOAD_TIMEOUT_SEC = 3600
TELEGRAM_TEXT_SAFE_LIMIT = 3900
QOBUZ_MAX_WORKERS = 2
QOBUZ_QUALITY = 27
QOBUZ_CONFIG_DEFAULT = "/opt/amd-dashboard/qobuz.ini"
QOBUZ_DL_BIN = os.getenv("QOBUZ_DL_BIN", "/opt/qobuz-dl-venv/bin/qobuz-dl")
QOBUZ_CLI_HOME_DEFAULT = "/opt/applemusicdecrypt/data/qobuz-dl-home"

from extras.telegram_bot.src.music_account_sync import sync_qobuz_config_from_unified_source, sync_streamrip_deezer_arl_from_unified_source


class QdlArgs(NamedTuple):
    url: str | None
    no_db: bool = False


def _clean_qobuz_arg(arg: str) -> str:
    return arg.strip().strip("\'\"<>，。,.、；;）)]}")


def _normalize_qobuz_url(url: str) -> str:
    cleaned = _clean_qobuz_arg(url)
    if cleaned.startswith("//"):
        cleaned = "https:" + cleaned
    elif cleaned.startswith(("open.qobuz.com/", "www.qobuz.com/", "play.qobuz.com/")) or cleaned.startswith("qobuz.com/"):
        cleaned = "https://" + cleaned
    return cleaned


def parse_qdl_text(text: str) -> QdlArgs:
    no_db = "--no-db" in (text or "")
    pattern = r"(?i)(https?://(?:open\.|www\.|play\.)?qobuz\.com/[^\s\"'<>，。；;）)\]}]+|(?:open\.|www\.|play\.)?qobuz\.com/[^\s\"'<>，。；;）)\]}]+)"
    match = re.search(pattern, text or "")
    url = _normalize_qobuz_url(match.group(1)) if match else None
    return QdlArgs(url=url, no_db=no_db)


def parse_qdl_args(args: list[str]) -> QdlArgs:
    return parse_qdl_text(" ".join(args))


def is_supported_qobuz_url(url: str) -> bool:
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return False
    host = parsed.netloc.lower()
    return parsed.scheme in {"http", "https"} and (host == "open.qobuz.com" or host.endswith(".qobuz.com"))


def qobuz_source_type_from_url(url: str) -> str:
    try:
        parts = {unquote(p).lower() for p in urlparse(url).path.split("/") if p}
    except Exception:
        return "qobuz_album"
    if "artist" in parts or "interpreter" in parts:
        return "qobuz_artist"
    if "track" in parts:
        return "qobuz_track"
    if "playlist" in parts:
        return "qobuz_playlist"
    if "label" in parts:
        return "qobuz_label"
    return "qobuz_album"



def qobuz_artist_id_from_url(url: str) -> str | None:
    try:
        parts = [unquote(p) for p in urlparse(url).path.split("/") if p]
    except Exception:
        return None
    lowered = [p.lower() for p in parts]
    if "artist" in lowered:
        idx = lowered.index("artist")
        if idx + 1 < len(parts):
            return parts[idx + 1]
    if "interpreter" in lowered:
        # Qobuz web URLs often end in /interpreter/name/download-streaming-albums/<id>.
        for part in reversed(parts):
            if re.fullmatch(r"\d+", part):
                return part
    return None


def qobuz_download_timeout_for_url(url: str) -> int:
    source_type = qobuz_source_type_from_url(url)
    if source_type == "qobuz_artist":
        return QOBUZ_ARTIST_TIMEOUT_SEC
    if source_type in {"qobuz_playlist", "qobuz_label"}:
        return QOBUZ_ARTIST_TIMEOUT_SEC
    return QOBUZ_TIMEOUT_SEC


def build_qobuz_command(task_dir: str | os.PathLike, url: str | Iterable[str], no_db: bool = False) -> list[str]:
    urls = [url] if isinstance(url, str) else list(url)
    cmd = [
        QOBUZ_DL_BIN,
        "dl",
        "--no-m3u",
        "--native-lang",
        "-q",
        str(QOBUZ_QUALITY),
        "--max-workers",
        str(QOBUZ_MAX_WORKERS),
        "-d",
        str(task_dir),
    ]
    cmd.extend(urls)
    if no_db:
        cmd.insert(3, "--no-db")
    return cmd


def build_qobuz_task_payload(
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
    source_type: str | None = None,
) -> dict:
    return {
        "task_id": task_id,
        "request_id": request_id,
        "song_id": source_url,
        "user_id": user_id,
        "chat_id": chat_id,
        "message_id": message_id,
        "source_url": source_url,
        "source_type": source_type or qobuz_source_type_from_url(source_url),
        "storefront": "QOBUZ",
        "codec": f"FLAC-{QOBUZ_QUALITY}",
        "language": "native",
        "instance_alias": "qobuz-dl",
        "title": title,
        "artist": artist,
        "album": album,
        "status": status,
        "status_detail": status_detail,
        "error": error,
    }


def build_qobuz_lucky_command(task_dir: str | os.PathLike, query: str, no_db: bool = False) -> list[str]:
    cmd = [
        QOBUZ_DL_BIN,
        "lucky",
        "-t",
        "album",
        "-n",
        "1",
        "--no-m3u",
        "--native-lang",
        "--no-fallback",
        "-q",
        str(QOBUZ_QUALITY),
        "--max-workers",
        str(QOBUZ_MAX_WORKERS),
        "-d",
        str(task_dir),
        query,
    ]
    if no_db:
        cmd.insert(6, "--no-db")
    return cmd


def _clean_qobuz_query(text: str) -> str:
    text = html.unescape(text or "")
    text = re.sub(r"\s*-\s*Qobuz\s*$", "", text, flags=re.I)
    text = text.replace(",", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _is_generic_qobuz_query(query: str) -> bool:
    normalized = re.sub(r"\s+", " ", (query or "").strip()).lower()
    return normalized in {"open qobuz", "qobuz", "listen on qobuz"}


def qobuz_album_artist_title(album: dict) -> tuple[str | None, str | None]:
    artist_obj = album.get("artist") or album.get("album_artist") or album.get("performer")
    artist = None
    if isinstance(artist_obj, dict):
        artist = artist_obj.get("name") or artist_obj.get("display_name")
    elif isinstance(artist_obj, str):
        artist = artist_obj
    artist = artist or album.get("artist_name") or album.get("album_artist_name")
    return artist, album.get("title") or album.get("name")


def qobuz_query_artist_album(query: str | None) -> tuple[str | None, str | None]:
    if not query:
        return None, None
    parts = [part.strip() for part in re.split(r"\s+[–—-]\s+", query, maxsplit=1) if part.strip()]
    if len(parts) == 2:
        return parts[0], parts[1]
    return None, query.strip() or None


async def reject_duplicate_qobuz_url(report_msg, url: str) -> bool:
    artist, album = await asyncio.to_thread(fetch_qobuz_release_identity, url)
    if not artist or not album:
        query = await asyncio.to_thread(fetch_qobuz_search_query, url)
        if not query:
            query = qobuz_search_query_from_url(url)
        artist, album = qobuz_query_artist_album(query)
    payload, payload_source_type = await asyncio.to_thread(fetch_qobuz_release_payload, url)
    tracks = qobuz_reservation_tracks_from_payload(payload, payload_source_type, 'preflight') if payload and payload_source_type else []
    barcode = (payload.get('upc') or payload.get('barcode')) if payload else None
    duplicate_match = await find_duplicate_candidate(
        artist,
        album,
        tracks,
        barcode,
        source='qobuz',
        source_album_id=str(payload.get('id') or payload.get('album_id') or '') if payload else None,
    )
    if not duplicate_match:
        return False
    await report_msg.edit_text(format_duplicate_album_message(duplicate_match))
    return True


def qobuz_duplicate_artist_album_skip(album: dict, match) -> dict:
    artist, title = qobuz_album_artist_title(album)
    return {
        "id": album.get("id") or album.get("album_id"),
        "title": title or match.album,
        "artist": artist or match.artist,
        "reason": f"资料库已存在匹配专辑：{match.source}",
        "classification": "duplicate",
    }


def qobuz_content_id_from_url(url: str, source_type: str) -> str | None:
    try:
        parsed = urlparse(url)
        parts = [unquote(p) for p in parsed.path.split("/") if p]
    except Exception:
        return None
    marker = "track" if source_type == "qobuz_track" else "album"
    lowered = [p.lower() for p in parts]
    if parsed.netloc.lower() == "open.qobuz.com" and marker in lowered:
        idx = lowered.index(marker)
        if idx + 1 < len(parts):
            return parts[idx + 1]
    if parts:
        return parts[-1]
    return None


def qobuz_artist_name_from_value(value) -> str | None:
    if isinstance(value, dict):
        return value.get("name") or value.get("display_name")
    if isinstance(value, str):
        return value
    return None


def qobuz_release_identity_from_payload(payload: dict, source_type: str) -> tuple[str | None, str | None]:
    if source_type == "qobuz_track":
        album_obj = payload.get("album") if isinstance(payload.get("album"), dict) else {}
        album = album_obj.get("title") or album_obj.get("name") or payload.get("album_title")
        artist = (
            qobuz_artist_name_from_value(album_obj.get("artist"))
            or qobuz_artist_name_from_value(payload.get("performer"))
            or qobuz_artist_name_from_value(payload.get("artist"))
            or payload.get("artist_name")
        )
        return artist, album
    return qobuz_album_artist_title(payload)


def fetch_qobuz_release_identity(url: str) -> tuple[str | None, str | None]:
    source_type = qobuz_source_type_from_url(url)
    if source_type not in {"qobuz_album", "qobuz_track"}:
        return None, None
    content_id = qobuz_content_id_from_url(url, source_type)
    if not content_id:
        return None, None
    qobuz_python = os.getenv("QOBUZ_DL_PYTHON", "/opt/qobuz-dl-venv/bin/python")
    if not Path(qobuz_python).exists():
        qobuz_python = shutil.which("python3") or qobuz_python
    method = "get_track_meta" if source_type == "qobuz_track" else "get_album_meta"
    script = """
import configparser
import json
import sys
from qobuz_dl.cli import CONFIG_FILE
from qobuz_dl.qopy import Client
cfg = configparser.ConfigParser(interpolation=None)
cfg.read(CONFIG_FILE)
section = \"qobuz\" if cfg.has_section(\"qobuz\") else \"DEFAULT\"
email = cfg.get(section, \"email\", fallback=\"\")
token = cfg.get(section, \"auth_token\", fallback=\"\") or cfg.get(section, \"user_auth_token\", fallback=\"\")
password = token if token else cfg.get(section, \"password\", fallback=\"\")
app_id = cfg.get(section, \"app_id\", fallback=\"\")
secrets = [s for s in cfg.get(section, \"secrets\", fallback=\"\").split(\",\") if s]
client = Client(email, password, app_id, secrets, user_auth_token=token, force_english=False)
payload = getattr(client, sys.argv[1])(sys.argv[2])
print(\"__QOBUZ_RELEASE_META__\" + json.dumps(payload, ensure_ascii=False))
"""
    try:
        proc = subprocess.run(
            [qobuz_python, "-c", script, method, str(content_id)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=60,
            check=False,
        )
    except Exception:
        return None, None
    for line in reversed((proc.stdout or "").splitlines()):
        if line.startswith("__QOBUZ_RELEASE_META__"):
            payload = json.loads(line.removeprefix("__QOBUZ_RELEASE_META__"))
            if isinstance(payload, dict):
                return qobuz_release_identity_from_payload(payload, source_type)
    return None, None


def qobuz_search_query_from_html(page_html: str) -> str | None:
    patterns = (
        r'<meta\s+property=["\']og:title["\']\s+content=["\'](.*?)["\']',
        r'<title>(.*?)</title>',
        r'id&quot;:&quot;[^&]+&quot;,&quot;name&quot;:&quot;(.*?)&quot;',
    )
    for pattern in patterns:
        match = re.search(pattern, page_html or "", re.I | re.S)
        if match:
            query = _clean_qobuz_query(match.group(1))
            if query and not _is_generic_qobuz_query(query):
                return query
    return None




def fetch_qobuz_release_payload(url: str) -> tuple[dict | None, str | None]:
    source_type = qobuz_source_type_from_url(url)
    if source_type not in {"qobuz_album", "qobuz_track"}:
        return None, source_type
    content_id = qobuz_content_id_from_url(url, source_type)
    if not content_id:
        return None, source_type
    qobuz_python = os.getenv("QOBUZ_DL_PYTHON", "/opt/qobuz-dl-venv/bin/python")
    if not Path(qobuz_python).exists():
        qobuz_python = shutil.which("python3") or qobuz_python
    method = "get_track_meta" if source_type == "qobuz_track" else "get_album_meta"
    script = """
import configparser
import json
import sys
from qobuz_dl.cli import CONFIG_FILE
from qobuz_dl.qopy import Client
cfg = configparser.ConfigParser(interpolation=None)
cfg.read(CONFIG_FILE)
section = "qobuz" if cfg.has_section("qobuz") else "DEFAULT"
email = cfg.get(section, "email", fallback="")
token = cfg.get(section, "auth_token", fallback="") or cfg.get(section, "user_auth_token", fallback="")
password = token if token else cfg.get(section, "password", fallback="")
app_id = cfg.get(section, "app_id", fallback="")
secrets = [s for s in cfg.get(section, "secrets", fallback="").split(",") if s]
client = Client(email, password, app_id, secrets, user_auth_token=token, force_english=False)
payload = getattr(client, sys.argv[1])(sys.argv[2])
print("__QOBUZ_RELEASE_META__" + json.dumps(payload, ensure_ascii=False))
"""
    try:
        proc = subprocess.run(
            [qobuz_python, "-c", script, method, str(content_id)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=60,
            check=False,
        )
    except Exception:
        return None, source_type
    for line in reversed((proc.stdout or "").splitlines()):
        if line.startswith("__QOBUZ_RELEASE_META__"):
            payload = json.loads(line.removeprefix("__QOBUZ_RELEASE_META__"))
            if isinstance(payload, dict):
                return payload, source_type
    return None, source_type


def qobuz_reservation_tracks_from_payload(payload: dict, source_type: str, request_id: str) -> list[dict]:
    artist, album = qobuz_release_identity_from_payload(payload, source_type)
    barcode = payload.get('upc') or payload.get('barcode')
    if source_type == 'qobuz_track':
        tracks = [payload]
    else:
        tracks = payload.get('tracks') or payload.get('items') or []
        if isinstance(tracks, dict):
            tracks = tracks.get('items') or tracks.get('tracks') or []
    rows = []
    for track in tracks or [payload]:
        if not isinstance(track, dict):
            continue
        track_id = str(track.get('id') or track.get('track_id') or '')
        track_artist = qobuz_artist_name_from_value(track.get('performer')) or qobuz_artist_name_from_value(track.get('artist')) or artist
        rows.append({
            'id': track_id,
            'source': 'qobuz',
            'artist': track_artist,
            'album': album,
            'title': track.get('title') or track.get('name'),
            'isrc': track.get('isrc'),
            'barcode': barcode,
            'album_id': str(payload.get('id') or payload.get('album_id') or ''),
            'task_id': request_id,
        })
    return rows


def fetch_qobuz_search_query(url: str) -> str | None:
    try:
        with httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"}) as client:
            resp = client.get(url)
            if resp.status_code >= 400:
                return None
            return qobuz_search_query_from_html(resp.text)
    except Exception:
        return None



def fetch_qobuz_artist_plan(artist_id: str) -> dict:
    qobuz_python = os.getenv("QOBUZ_DL_PYTHON", "/opt/qobuz-dl-venv/bin/python")
    if not Path(qobuz_python).exists():
        qobuz_python = shutil.which("python3") or qobuz_python
    script = """
import configparser
import json
import sys
from qobuz_dl.cli import CONFIG_FILE
from qobuz_dl.qopy import Client
cfg = configparser.ConfigParser(interpolation=None)
cfg.read(CONFIG_FILE)
section = "qobuz" if cfg.has_section("qobuz") else "DEFAULT"
email = cfg.get(section, "email", fallback="")
token = cfg.get(section, "auth_token", fallback="") or cfg.get(section, "user_auth_token", fallback="")
password = token if token else cfg.get(section, "password", fallback="")
app_id = cfg.get(section, "app_id", fallback="")
secrets = [s for s in cfg.get(section, "secrets", fallback="").split(",") if s]
client = Client(email, password, app_id, secrets, user_auth_token=token, force_english=False)
chunks = list(client.get_artist_meta(sys.argv[1]))
if not chunks:
    raise SystemExit("empty artist metadata")
first = chunks[0]
albums = []
for chunk in chunks:
    albums.extend((chunk.get("albums") or {}).get("items") or [])
plan = {
    "artist": {"id": first.get("id") or sys.argv[1], "name": first.get("name")},
    "albums": albums,
}
print("__QOBUZ_ARTIST_PLAN__" + json.dumps(plan, ensure_ascii=False))
"""
    proc = subprocess.run(
        [qobuz_python, "-c", script, str(artist_id)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=180,
        check=False,
    )
    output = proc.stdout or ""
    for line in reversed(output.splitlines()):
        if line.startswith("__QOBUZ_ARTIST_PLAN__"):
            return json.loads(line.removeprefix("__QOBUZ_ARTIST_PLAN__"))
    raise RuntimeError(_shorten_log(output or f"qobuz artist metadata command exited {proc.returncode}", 900))


def build_qobuz_progress_snapshot(task_dir: Path, stage: str, query: str | None = None) -> str:
    audio_count = len(find_audio_files(task_dir))
    cover_count = len(find_cover_files(task_dir))
    size_text = "0B"
    if task_dir.exists():
        total = sum(p.stat().st_size for p in task_dir.rglob("*") if p.is_file())
        for unit in ("B", "KB", "MB", "GB"):
            if total < 1024 or unit == "GB":
                size_text = f"{total:.1f}{unit}" if unit != "B" else f"{total}B"
                break
            total /= 1024
    lines = ["Qobuz 任务处理中。", f"阶段：{stage}"]
    if query:
        lines.append(f"搜索词：{query}")
    lines.append(f"已发现：音频：{audio_count}，封面：{cover_count}，临时大小：{size_text}")
    return "\n".join(lines)


def qobuz_search_query_from_url(url: str) -> str | None:
    try:
        parsed = urlparse(url)
    except Exception:
        return None
    parts = [unquote(p) for p in parsed.path.split("/") if p]
    if "album" not in parts:
        return None
    idx = parts.index("album")
    if idx + 1 >= len(parts):
        return None
    slug = parts[idx + 1]
    slug = re.sub(r"[^0-9A-Za-z぀-ヿ㐀-鿿]+", " ", slug).strip()
    return slug or None


def should_try_qobuz_fallback(code: int, output: str, audio_files: list[Path]) -> bool:
    if audio_files:
        return False
    text = output or ""
    markers = (
        "404 Client Error",
        "Error getting release",
        "already downloaded according to the local database",
        "release ID was already downloaded",
        "Use the '--no-db' flag",
    )
    return code != 0 or any(marker in text for marker in markers)


def build_qobuz_lyrics_command(task_dir: str | os.PathLike) -> list[str]:
    return ["qobuz-dl", "lyrics", str(task_dir)]


def find_audio_files(root: Path) -> list[Path]:
    if not root.exists():
        return []
    return sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in AUDIO_EXTS)


def find_cover_files(root: Path) -> list[Path]:
    if not root.exists():
        return []
    covers = []
    for p in root.rglob("*"):
        if not p.is_file() or p.suffix.lower() not in COVER_EXTS:
            continue
        stem = p.stem.lower()
        if stem in COVER_NAMES or "cover" in stem:
            covers.append(p)
    return sorted(covers)



def _safe_path_part(text: str | None, fallback: str = "Unknown") -> str:
    value = _safe_name(text) or fallback
    value = re.sub(r'[\\/:*?"<>|]+', '_', value)
    value = re.sub(r"\s+", " ", value).strip(" .")
    return value or fallback


def _first_media_tag(media, *keys: str) -> str | None:
    for key in keys:
        try:
            value = media.get(key)
        except Exception:
            value = None
        value = _safe_name((value or [None])[0])
        if value:
            return value
    return None


def _number_text(value: str | None, *, width: int = 2) -> str:
    if not value:
        return ""
    match = re.search(r"\d+", str(value))
    if not match:
        return ""
    number = int(match.group(0))
    return f"{number:0{width}d}" if width > 1 else str(number)


def _track_number_text(value: str | None) -> str:
    return _number_text(value, width=2)


def _disc_number_text(value: str | None) -> str:
    return _number_text(value, width=1)


def _navidrome_track_prefix(track: str, disc: str) -> str:
    if track and disc and disc != "1":
        return f"{disc}-{track}"
    return track


def qobuz_metadata_relative_path(file_path: Path) -> Path | None:
    try:
        media = MutagenFile(str(file_path), easy=True)
    except Exception:
        return None
    if not media:
        return None
    title = _first_media_tag(media, "title")
    artist = _first_media_tag(media, "albumartist", "artist")
    album = _first_media_tag(media, "album")
    track = _track_number_text(_first_media_tag(media, "tracknumber", "track"))
    disc = _disc_number_text(_first_media_tag(media, "discnumber", "disc"))
    if not title or not artist or not album:
        return None
    prefix = _navidrome_track_prefix(track, disc)
    filename = f"{prefix} - {title}{file_path.suffix}" if prefix else f"{title}{file_path.suffix}"
    return Path(_safe_path_part(artist)) / _safe_path_part(album) / _safe_path_part(filename, file_path.name)


def collapse_duplicate_artist_layer(rel: Path) -> Path:
    parts = rel.parts
    if len(parts) >= 4 and parts[0] == parts[1]:
        return Path(parts[0], *parts[2:])
    return rel


def _has_native_script(text: str | None) -> bool:
    for ch in text or "":
        code = ord(ch)
        if 0x3040 <= code <= 0x30FF or 0x3400 <= code <= 0x9FFF or 0xAC00 <= code <= 0xD7AF:
            return True
    return False


def _is_romanized_dir_part(text: str | None) -> bool:
    return is_latin_only_text(text)


def _should_rename_dir_part(current: str | None, candidate: str | None, *, is_artist: bool = False) -> bool:
    current = _safe_name(current)
    candidate = _safe_name(candidate)
    if not current or not candidate or current == candidate:
        return False
    if is_artist and is_protected_latin_artist_name(current):
        return False
    return _is_romanized_dir_part(current) and _has_native_script(candidate)


def apply_qobuz_metadata_directory_path(original_rel: Path, metadata_rel: Path | None) -> Path:
    rel = collapse_duplicate_artist_layer(original_rel)
    if not metadata_rel:
        return rel
    parts = rel.parts
    metadata_parts = metadata_rel.parts
    if len(parts) != 3 or len(metadata_parts) < 3:
        return rel
    artist_dir, album_dir, filename = parts
    metadata_artist, metadata_album = metadata_parts[0], metadata_parts[1]
    metadata_filename = metadata_parts[-1]
    if _should_rename_dir_part(artist_dir, metadata_artist, is_artist=True):
        artist_dir = _safe_path_part(metadata_artist, artist_dir)
    if _should_rename_dir_part(album_dir, metadata_album):
        album_dir = _safe_path_part(metadata_album, album_dir)
    if metadata_filename:
        filename = _safe_path_part(metadata_filename, filename)
    return Path(artist_dir) / album_dir / filename


def qobuz_tag_directory_relative_path(file_path: Path, original_rel: Path) -> Path | None:
    try:
        media = MutagenFile(str(file_path), easy=True)
    except Exception:
        return None
    if not media:
        return None
    artist = _first_media_tag(media, "albumartist", "artist")
    album = _first_media_tag(media, "album")
    if not artist or not album:
        return None
    return apply_qobuz_metadata_directory_path(
        original_rel,
        Path(_safe_path_part(artist)) / _safe_path_part(album) / original_rel.name,
    )


def qobuz_dashboard_target_parent(album_artist: str | None, album: str | None) -> Path | None:
    artist_part = _safe_path_part(album_artist, "").strip()
    album_part = _safe_path_part(album, "").strip()
    if not artist_part or not album_part:
        return None
    return Path(artist_part) / album_part


def _with_target_parent(target_parent: Path | None, rel: Path | None, fallback_name: str) -> Path | None:
    if not target_parent:
        return rel
    return Path(target_parent) / ((rel.name if rel else fallback_name) or fallback_name)


def build_qobuz_upload_metadata_paths(
    task_dir: Path,
    audio_files: list[Path],
    cover_files: list[Path],
    target_parent: Path | None = None,
) -> dict[Path, Path]:
    metadata_paths: dict[Path, Path] = {}
    parent_dirs: dict[Path, Path] = {}
    for audio in audio_files:
        original_rel = collapse_duplicate_artist_layer(audio.relative_to(task_dir))
        mapped_rel = qobuz_metadata_relative_path(audio) or qobuz_tag_directory_relative_path(audio, original_rel)
        mapped_rel = _with_target_parent(target_parent, mapped_rel, original_rel.name)
        if mapped_rel and mapped_rel != original_rel:
            metadata_paths[audio] = mapped_rel
            parent_dirs[audio.parent] = mapped_rel.parent
    for cover in cover_files:
        mapped_parent = parent_dirs.get(cover.parent)
        if mapped_parent:
            metadata_paths[cover] = mapped_parent / cover.name
    return metadata_paths


def stage_qobuz_upload_files(
    task_dir: Path,
    clean_root: Path,
    files: list[Path],
    use_metadata_paths: bool = False,
    metadata_paths: dict[Path, Path] | None = None,
    target_parent: Path | None = None,
) -> list[Path]:
    staged: list[Path] = []
    metadata_paths = metadata_paths or {}
    for src in files:
        original_rel = collapse_duplicate_artist_layer(src.relative_to(task_dir))
        metadata_rel = metadata_paths.get(src)
        if use_metadata_paths and metadata_rel is None and src.suffix.lower() in AUDIO_EXTS:
            metadata_rel = qobuz_metadata_relative_path(src)
        if target_parent and metadata_rel is None:
            metadata_rel = Path(target_parent) / original_rel.name
        rel = metadata_rel if target_parent and metadata_rel else apply_qobuz_metadata_directory_path(original_rel, metadata_rel)
        dst = clean_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            dst.unlink()
        shutil.move(str(src), str(dst))
        staged.append(dst)
    return staged


def _shorten_log(text: str, limit: int = 1200) -> str:
    cleaned = "\n".join(line.rstrip() for line in text.splitlines() if line.strip())
    if len(cleaned) <= limit:
        return cleaned or "无详细输出"
    return cleaned[-limit:]


def format_qobuz_result_lines(names: list[str], prefix: str, max_items: int = 30, max_chars: int = 2400) -> str:
    if not names:
        return "无"
    lines: list[str] = []
    used = 0
    for name in names[:max_items]:
        line = f"{prefix} {name}"
        if lines and used + len(line) + 1 > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
    omitted = len(names) - len(lines)
    if omitted > 0:
        lines.append(f"…另有 {omitted} 项未在消息中展开，可用 /tasks 查看任务摘要。")
    return "\n".join(lines)


def _safe_telegram_text(text: str, limit: int = TELEGRAM_TEXT_SAFE_LIMIT) -> str:
    if len(text) <= limit:
        return text
    suffix = "\n\n…消息过长，已自动截断；完整结果以服务器文件为准。"
    return text[: max(0, limit - len(suffix))].rstrip() + suffix


async def _edit_report_text(report_msg, text: str, limit: int = TELEGRAM_TEXT_SAFE_LIMIT) -> bool:
    try:
        await report_msg.edit_text(_safe_telegram_text(text, limit=limit))
        return True
    except Exception:
        try:
            await report_msg.edit_text("任务状态已更新，但状态消息无法完整更新。请用 /tasks 查看结果摘要。")
        except Exception:
            pass
        return False


def _safe_name(text: str | None) -> str | None:
    if not text:
        return None
    return str(text).strip() or None


def extract_audio_metadata(filename: Path) -> tuple[str | None, str | None]:
    try:
        media = MutagenFile(str(filename), easy=True)
        if not media:
            return filename.stem, None
        title = _safe_name((media.get("title") or [None])[0])
        artist = _safe_name((media.get("artist") or media.get("albumartist") or [None])[0])
        return title or filename.stem, artist
    except Exception:
        return filename.stem, None


async def _run_command(cmd: list[str], timeout: int) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, f"命令超时（{timeout} 秒）"
    return proc.returncode, stdout.decode(errors="replace")


def _extract_percent_from_output(output: str) -> float | None:
    matches = re.findall(r"(?<!\d)(\d{1,3}(?:\.\d+)?)\s*%", output or "")
    for value in reversed(matches):
        try:
            percent = float(value)
        except ValueError:
            continue
        if 0 <= percent <= 100:
            return percent
    return None


async def _run_command_streaming(cmd: list[str], timeout: int, on_output=None) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    output_parts: list[str] = []

    async def read_output():
        if not proc.stdout:
            return
        while True:
            chunk = await proc.stdout.readline()
            if not chunk:
                break
            line = chunk.decode(errors="replace")
            output_parts.append(line)
            if on_output:
                result = on_output(line, "".join(output_parts))
                if asyncio.iscoroutine(result):
                    await result

    try:
        await asyncio.wait_for(read_output(), timeout=timeout)
        return await proc.wait(), "".join(output_parts)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, "".join(output_parts) + f"\n命令超时（{timeout} 秒）"


async def _cleanup_task_dir(task_dir: Path):
    def cleanup():
        if task_dir.exists():
            shutil.rmtree(task_dir, ignore_errors=True)
    await asyncio.to_thread(cleanup)


async def _progress_updater(report_msg, task_dir: Path, stage_ref: dict, stop_event: asyncio.Event):
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=20)
            break
        except asyncio.TimeoutError:
            try:
                await _edit_report_text(report_msg,
                    build_qobuz_progress_snapshot(
                        task_dir,
                        stage_ref.get("stage", "处理中 ⏳"),
                        stage_ref.get("query"),
                    )
                )
            except Exception:
                pass


async def _run_command_with_progress(cmd: list[str], timeout: int, report_msg, task_dir: Path, stage_ref: dict) -> tuple[int, str]:
    stop_event = asyncio.Event()
    updater = asyncio.create_task(_progress_updater(report_msg, task_dir, stage_ref, stop_event))
    try:
        return await _run_command(cmd, timeout)
    finally:
        stop_event.set()
        try:
            await updater
        except Exception:
            pass


async def _create_qobuz_task_run(task_id: str, payload: dict):
    await user_db.create_task_run(**payload)


async def _mark_qobuz_task(task_id: str, status: str, detail: str | None = None, error: str | None = None, title: str | None = None, artist: str | None = None, album: str | None = None):
    await user_db.mark_task_status(
        task_id,
        status=status,
        status_detail=detail,
        error=error,
        title=title,
        artist=artist,
        album=album,
    )


@check_auth
async def qdl_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message:
        return
    # Qobuz 已关闭：仅保留 Apple Music 下载
    await update.message.reply_text("Qobuz 下载已关闭，仅支持 Apple Music 下载。")
    return
    if not getattr(context, 'from_dashboard', False) and maintenance_enabled() and not is_admin(update.effective_user.id):
        await update.message.reply_text(maintenance_message())
        return
    if not getattr(context, 'from_dashboard', False) and not tg_download_enabled() and not is_admin(update.effective_user.id):
        await update.message.reply_text(tg_download_disabled_message())
        return

    parsed_args = parse_qdl_text(update.message.text or "")
    raw_url = (parsed_args.url or "").strip()
    if not raw_url:
        await update.message.reply_text(
            "请这样发送：\n/qdl <Qobuz歌曲或专辑链接>\n\n"
            "如果提示已经下载过，可以用：\n/qdl --no-db <Qobuz链接>\n\n"
            "示例：/qdl https://open.qobuz.com/album/xxxx"
        )
        return

    if not is_supported_qobuz_url(raw_url):
        await update.message.reply_text(
            "这看起来不是 Qobuz 链接，请发送 open.qobuz.com 或 qobuz.com 的歌曲/专辑链接。\n"
            "如果你是复制粘贴，请确认链接里没有被插入空格。"
        )
        return

    qobuz_lock = context.bot_data.setdefault("qobuz_lock", asyncio.Lock())
    if qobuz_lock.locked():
        await update.message.reply_text("当前已有 Qobuz 任务在处理，请稍后再试。")
        return

    try:
        await asyncio.to_thread(sync_qobuz_config_from_unified_source)
        await asyncio.to_thread(sync_streamrip_deezer_arl_from_unified_source)
    except Exception as exc:
        await update.message.reply_text(f"Qobuz/Deezer 配置同步失败：{exc}")
        return

    report_msg = await update.message.reply_text(
        "已收到 Qobuz 链接。\n"
        "正在准备下载，默认使用最高质量，并会尝试补全歌词。"
    )

    async with qobuz_lock:
        request_id = f"qobuz-{int(time.time())}-{update.effective_user.id}"
        task_id = request_id
        task_dir = QOBUZ_TASK_ROOT / request_id
        download_timeout = qobuz_download_timeout_for_url(raw_url)
        task_dir.mkdir(parents=True, exist_ok=True)
        await _create_qobuz_task_run(task_id, build_qobuz_task_payload(
            task_id=task_id,
            request_id=request_id,
            user_id=update.effective_user.id,
            chat_id=update.effective_chat.id,
            message_id=report_msg.message_id,
            source_url=raw_url,
            status="queued",
            status_detail="Qobuz 排队中 ⏳",
        ))
        upload_worker = context.bot_data.get("upload_worker")
        upload_enabled = bool(it(Config).upload.enable)
        uploaded: list[str] = []
        failed: list[str] = []
        skipped_artist_albums: list[dict] = []
        download_sources: str | list[str] = raw_url
        source_type = qobuz_source_type_from_url(raw_url)

        try:
            reservation_tracks = []
            if source_type != "qobuz_artist":
                reservation_payload, reservation_source_type = await asyncio.to_thread(fetch_qobuz_release_payload, raw_url)
                if reservation_payload and reservation_source_type:
                    reservation_tracks = qobuz_reservation_tracks_from_payload(reservation_payload, reservation_source_type, request_id)
            if source_type != "qobuz_artist" and await reject_duplicate_qobuz_url(report_msg, raw_url):
                await _mark_qobuz_task(task_id, "done", "Qobuz 任务因资料库重复被拒绝")
                return
            if reservation_tracks:
                await asyncio.to_thread(reserve_download_identities, request_id, 'qobuz', reservation_tracks)

            if source_type == "qobuz_artist":
                await _edit_report_text(report_msg,
                    "Qobuz 艺人链接已收到。\n"
                    "阶段：读取专辑列表并过滤非目标艺人内容 🔎\n"
                    "规则：只下载目标艺人的主专辑；合作者/feat/非目标艺人专辑会跳过。"
                )
                await _mark_qobuz_task(task_id, "downloading", "Qobuz 解析艺人链接并过滤专辑中 🔎")
                artist_id = qobuz_artist_id_from_url(raw_url)
                if not artist_id:
                    await _edit_report_text(report_msg, "Qobuz 艺人链接解析失败 ❌\n原因：没有从链接中识别到艺人 ID。")
                    await _mark_qobuz_task(task_id, "failed", "Qobuz 艺人链接解析失败 ❌", error="没有从链接中识别到艺人 ID")
                    return
                plan = await asyncio.to_thread(fetch_qobuz_artist_plan, artist_id)
                accepted_albums, skipped_artist_albums = filter_qobuz_artist_albums(plan)
                if not accepted_albums:
                    skipped_note = format_skipped_artist_albums(skipped_artist_albums)
                    await _edit_report_text(report_msg,
                        "Qobuz 艺人链接解析完成，但没有可下载的目标艺人主专辑。\n\n"
                        f"{skipped_note}\n\n"
                        "如需处理其中某张合作者专辑，请单独发送那张专辑或单曲链接。"
                    )
                    await _mark_qobuz_task(task_id, "done", "Qobuz 艺人链接无目标主专辑，已跳过")
                    return
                deduped_albums = []
                for album in accepted_albums:
                    artist, title = qobuz_album_artist_title(album)
                    duplicate_match = await find_duplicate_album(artist, title)
                    if duplicate_match:
                        skipped_artist_albums.append(qobuz_duplicate_artist_album_skip(album, duplicate_match))
                        continue
                    deduped_albums.append(album)
                if not deduped_albums:
                    skipped_note = format_skipped_artist_albums(skipped_artist_albums)
                    await _edit_report_text(report_msg,
                        "Qobuz 艺人链接解析完成，但可下载的目标艺人主专辑已全部在资料库中存在。\n\n"
                        f"{skipped_note}"
                    )
                    await _mark_qobuz_task(task_id, "done", "Qobuz 艺人链接全部因资料库重复被跳过")
                    return
                download_sources = [qobuz_album_url(album) for album in deduped_albums]
                await _edit_report_text(report_msg,
                    f"Qobuz 艺人链接过滤完成：将下载 {len(deduped_albums)} 张目标艺人主专辑，跳过 {len(skipped_artist_albums)} 张非目标/合作者/已存在专辑。\n"
                    "阶段：下载音频中 ⬇️\n"
                    "质量：最高质量 27\n"
                    "歌词：会尝试写入音频标签"
                )
            else:
                await _edit_report_text(report_msg,
                    "Qobuz 任务开始处理。\n"
                    "阶段：下载音频中 ⬇️\n"
                    "质量：最高质量 27\n"
                    "歌词：会尝试写入音频标签"
                )
            await _mark_qobuz_task(task_id, "downloading", "Qobuz 下载音频中 ⬇️")

            stage_ref = {"stage": "下载音频中 ⬇️"}
            code, output = await _run_command_with_progress(
                build_qobuz_command(task_dir, download_sources, no_db=parsed_args.no_db),
                download_timeout,
                report_msg,
                task_dir,
                stage_ref,
            )
            audio_files = find_audio_files(task_dir)
            cover_files = find_cover_files(task_dir)

            if should_try_qobuz_fallback(code, output, audio_files):
                query = await asyncio.to_thread(fetch_qobuz_search_query, raw_url)
                if not query:
                    query = qobuz_search_query_from_url(raw_url)
                if query:
                    await _edit_report_text(report_msg,
                        "原链接暂时无法直接下载，正在自动搜索其他可用版本。\n"
                        f"搜索词：{query}\n"
                        "阶段：自动匹配并下载中 🔎⬇️\n"
                        "提示：如果已经发现音频，说明不是卡住，是正在下载匹配到的专辑。"
                    )
                    await _mark_qobuz_task(task_id, "downloading", f"Qobuz 自动匹配并下载中 🔎：{query}")
                    await _cleanup_task_dir(task_dir)
                    task_dir.mkdir(parents=True, exist_ok=True)
                    stage_ref = {"stage": "自动匹配并下载中 🔎⬇️", "query": query}
                    fallback_code, fallback_output = await _run_command_with_progress(
                        build_qobuz_lucky_command(task_dir, query, no_db=True),
                        QOBUZ_TIMEOUT_SEC,
                        report_msg,
                        task_dir,
                        stage_ref,
                    )
                    fallback_audio_files = find_audio_files(task_dir)
                    if fallback_audio_files:
                        code = fallback_code
                        output = output + "\n\n[自动搜索备用版本]\n" + fallback_output
                        audio_files = fallback_audio_files
                        cover_files = find_cover_files(task_dir)
                    else:
                        await _edit_report_text(report_msg,
                            "Qobuz 下载失败 ❌\n"
                            "原链接不可用，自动搜索备用版本也没有找到可下载音频。\n\n"
                            f"原链接日志摘要：\n{_shorten_log(output, 700)}\n\n"
                            f"搜索日志摘要：\n{_shorten_log(fallback_output, 700)}"
                        )
                        await asyncio.to_thread(release_download_reservations, request_id)
                        await _mark_qobuz_task(task_id, "failed", "Qobuz 自动匹配失败 ❌", error=_shorten_log(fallback_output, 700))
                        return
                else:
                    await _edit_report_text(report_msg,
                        "Qobuz 下载失败 ❌\n"
                        f"原因：qobuz-dl 退出码 {code}，且无法从链接生成搜索词。\n\n"
                        f"日志摘要：\n{_shorten_log(output)}"
                    )
                    await asyncio.to_thread(release_download_reservations, request_id)
                    await _mark_qobuz_task(task_id, "failed", "Qobuz 下载失败 ❌", error=_shorten_log(output))
                    return

            if code != 0 and not audio_files:
                await _edit_report_text(report_msg,
                    "Qobuz 下载失败 ❌\n"
                    f"原因：qobuz-dl 退出码 {code}\n\n"
                    f"日志摘要：\n{_shorten_log(output)}"
                )
                await asyncio.to_thread(release_download_reservations, request_id)
                await _mark_qobuz_task(task_id, "failed", "Qobuz 下载失败 ❌", error=_shorten_log(output))
                return

            if not audio_files:
                await _edit_report_text(report_msg,
                    "Qobuz 下载结束，但没有找到音频文件 ❌\n"
                    "可能原因：链接不可用、账号权限不足，或该内容暂不支持下载。\n\n"
                    f"日志摘要：\n{_shorten_log(output)}"
                )
                await asyncio.to_thread(release_download_reservations, request_id)
                await _mark_qobuz_task(task_id, "failed", "Qobuz 没有找到音频 ❌", error=_shorten_log(output))
                return

            await _edit_report_text(report_msg,
                f"Qobuz 下载完成，找到 {len(audio_files)} 个音频文件、{len(cover_files)} 张封面图。\n"
                "阶段：补全歌词中 🎵"
            )
            await _mark_qobuz_task(task_id, "decrypting", "Qobuz 补全歌词中 🎵")
            lyrics_code, lyrics_output = await _run_command(build_qobuz_lyrics_command(task_dir), QOBUZ_TIMEOUT_SEC)
            lyrics_note = "歌词补全已执行。" if lyrics_code == 0 else f"歌词补全失败或部分失败：{_shorten_log(lyrics_output, 400)}"

            await _edit_report_text(report_msg,
                f"Qobuz 下载完成，找到 {len(audio_files)} 个音频文件、{len(cover_files)} 张封面图。\n"
                f"{lyrics_note}\n"
                "阶段：优化元数据中 🏷️\n"
                "规则：优先用 ISRC 从 MusicBrainz 补原语言歌名/歌手"
            )
            await _mark_qobuz_task(task_id, "decrypting", "Qobuz 优化元数据中 🏷️")
            mapping_results = await asyncio.to_thread(apply_musicbrainz_mapping_to_files, audio_files)
            metadata_note = build_qobuz_mapping_summary(mapping_results)
            metadata_detail = format_qobuz_mapping_detail(mapping_results, limit=5)

            if not upload_worker:
                await _edit_report_text(report_msg, "Qobuz 下载完成，但上传组件未初始化，无法上传到服务器。")
                await asyncio.to_thread(release_download_reservations, request_id)
                await _mark_qobuz_task(task_id, "failed", "Qobuz 上传组件未初始化 ❌")
                return

            await _edit_report_text(report_msg,
                f"Qobuz 下载完成，找到 {len(audio_files)} 个音频文件、{len(cover_files)} 张封面图。\n"
                f"{lyrics_note}\n"
                f"{metadata_note}\n"
                f"阶段：{'上传到服务器中 ☁️' if upload_enabled else '回传中 ⬆️'}"
            )
            await _mark_qobuz_task(task_id, "uploading", "Qobuz 上传到服务器中 ☁️" if upload_enabled else "Qobuz 回传中 ⬆️")

            done_event = asyncio.Event()
            metadata_paths = build_qobuz_upload_metadata_paths(task_dir, audio_files, cover_files)
            upload_files = stage_qobuz_upload_files(task_dir, QOBUZ_CLEAN_ROOT, audio_files + cover_files, use_metadata_paths=True, metadata_paths=metadata_paths)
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
                    title, artist = extract_audio_metadata(media_file)
                    display_name = f"{artist} - {title}" if artist and title else media_file.name
                else:
                    title, artist = media_file.name, None
                    display_name = f"封面图：{media_file.name}"
                await upload_worker.enqueue(UploadTask(
                    chat_id=update.effective_chat.id,
                    filename=str(media_file),
                    message_id=report_msg.message_id,
                    title=title,
                    performer=artist,
                    on_upload_done=make_done_callback(display_name),
                ))

            try:
                await asyncio.wait_for(done_event.wait(), timeout=QOBUZ_UPLOAD_TIMEOUT_SEC)
            except asyncio.TimeoutError:
                failed.append("上传等待超时：服务器上传队列长时间没有返回结果")

            ok_lines = format_qobuz_result_lines(uploaded, "✅")
            fail_lines = format_qobuz_result_lines(failed, "❌", max_items=15, max_chars=1000)
            final_status = "uploaded" if not failed else ("failed" if not uploaded else "done")
            final_detail = f"Qobuz 处理完成：成功 {len(uploaded)}，失败 {len(failed)}"
            await _mark_qobuz_task(task_id, final_status, final_detail, error="\n".join(failed[:5]) if failed else None)
            if final_status in {"uploaded", "done"}:
                await asyncio.to_thread(complete_download_reservation, task_id)
            else:
                await asyncio.to_thread(release_download_reservations, request_id)
            final_text = (
                "Qobuz 任务处理完成。\n\n"
                f"{metadata_note}\n"
            )
            if metadata_detail:
                final_text += f"{metadata_detail}\n"
            skipped_note = format_skipped_artist_albums(skipped_artist_albums)
            if skipped_note:
                final_text += f"{skipped_note}\n"
            final_text += (
                f"\n成功：{len(uploaded)} 首\n{ok_lines}\n\n"
                f"失败：{len(failed)} 首\n{fail_lines}"
            )
            await _edit_report_text(report_msg, final_text)
        except Exception as e:
            await asyncio.to_thread(release_download_reservations, request_id)
            await _mark_qobuz_task(task_id, "failed", "Qobuz 任务异常中断 ❌", error=str(e))
            await _edit_report_text(report_msg, f"Qobuz 任务异常中断 ❌\n原因：{e}")
        finally:
            await _cleanup_task_dir(task_dir)
