import asyncio
import hashlib
import json
import os
import secrets
import urllib.parse
import urllib.request
import re
import sqlite3
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from mutagen import File as MutagenFile

from extras.telegram_bot.src.db import DB_PATH
from extras.telegram_bot.src.ai_metadata_decider import ai_metadata_enabled, call_anthropic_metadata_decider

LIBRARY_ROOT = Path("downloads")
NAVIDROME_CONFIG_PATH = Path("extras/telegram_bot/navidrome.json")
COMPLETED_TASK_STATUSES = {"cached", "uploaded", "done"}
RECENT_TASK_STATUSES = {"queued", "downloading", "decrypting", "waiting_upload", "uploading", "cached", "uploaded", "done"}
RECENT_TASK_DUPLICATE_WINDOW_SEC = int(os.getenv("DUPLICATE_TASK_WINDOW_SEC", "43200") or 43200)
ISRC_INDEX_TTL_SEC = int(os.getenv("DUPLICATE_ISRC_INDEX_TTL_SEC", "900") or 900)


@dataclass(frozen=True)
class DuplicateAlbumMatch:
    source: str
    artist: str
    album: str
    match: str | None = None


def _tag_text(value) -> str | None:
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    if hasattr(value, "decode"):
        value = value.decode("utf-8", errors="ignore")
    elif hasattr(value, "data"):
        value = value.data.decode("utf-8", errors="ignore")
    text = str(value or "").strip()
    return text or None


def _extract_file_identity(path: Path) -> dict[str, str | None]:
    identity = {
        "isrc": None,
        "apple_track_id": None,
        "apple_album_id": None,
        "qobuz_track_id": None,
        "qobuz_album_id": None,
        "barcode": None,
        "tag_artist": None,
        "tag_album": None,
        "tag_title": None,
    }
    try:
        audio = MutagenFile(str(path), easy=False)
        if not audio or not audio.tags:
            return identity
        for key, value in audio.tags.items():
            key_text = str(key)
            key_lower = key_text.lower().replace("-", "").replace("_", "")
            text = _tag_text(value)
            if not text:
                continue
            if "isrc" in key_lower and not identity["isrc"]:
                identity["isrc"] = text.upper()
            elif ("barcode" in key_lower or "upc" in key_lower) and not identity["barcode"]:
                identity["barcode"] = text
            elif key_text == "cnID" and not identity["apple_track_id"]:
                identity["apple_track_id"] = text
            elif key_text == "plID" and not identity["apple_album_id"]:
                identity["apple_album_id"] = text
            elif "qobuztrackid" in key_lower and not identity["qobuz_track_id"]:
                identity["qobuz_track_id"] = text
            elif "qobuzalbumid" in key_lower and not identity["qobuz_album_id"]:
                identity["qobuz_album_id"] = text
            elif key_text in {"aART", "albumartist", "album artist"} and not identity["tag_artist"]:
                identity["tag_artist"] = text
            elif key_text in {"©ART", "artist"} and not identity["tag_artist"]:
                identity["tag_artist"] = text
            elif key_text in {"©alb", "album"} and not identity["tag_album"]:
                identity["tag_album"] = text
            elif key_text in {"©nam", "title"} and not identity["tag_title"]:
                identity["tag_title"] = text
    except Exception:
        return identity
    return identity


def _extract_file_isrc(path: Path) -> str | None:
    return _extract_file_identity(path).get("isrc")


def normalize_album_key(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", value or "").casefold()
    text = re.sub(r"[\s\-_–—:：·・/\\|,，.。'\"‘’“”()[\]{}]+", "", text)
    return text


def _same_album_artist(left: str | None, right: str | None) -> bool:
    left_key = normalize_album_key(left)
    right_key = normalize_album_key(right)
    return bool(left_key and right_key and (left_key == right_key or left_key in right_key or right_key in left_key))


def _same_album_title(left: str | None, right: str | None) -> bool:
    return bool(normalize_album_key(left) and normalize_album_key(left) == normalize_album_key(right))


def _ai_duplicate_enabled() -> bool:
    value = os.getenv("DUPLICATE_ALBUM_AI_ENABLE")
    if value is not None:
        return value.lower() in {"1", "true", "yes", "on"}
    return ai_metadata_enabled()


def _ai_duplicate_min_confidence() -> float:
    return float(os.getenv("DUPLICATE_ALBUM_AI_MIN_CONFIDENCE", "0.90") or 0.90)


def _parse_ai_duplicate_response(raw: str) -> tuple[bool, float, str]:
    cleaned = (raw or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        data = json.loads(cleaned)
    except Exception:
        match = re.search(r"\{.*\}", cleaned, re.S)
        if not match:
            return False, 0.0, "AI 返回不是 JSON"
        data = json.loads(match.group(0))
    same = bool(data.get("same_album"))
    confidence = float(data.get("confidence", 0) or 0)
    reason = str(data.get("reason", "") or "")
    return same, confidence, reason


def _ai_confirm_duplicate_album(request_artist: str, request_album: str, candidate: DuplicateAlbumMatch) -> bool | None:
    if not _ai_duplicate_enabled():
        return None
    prompt = (
        "你是音乐资料库重复专辑判定器。判断用户请求的专辑和资料库候选是否是同一张专辑。\n"
        "只输出 JSON：{\"same_album\":true|false,\"confidence\":0.0,\"reason\":\"...\"}\n"
        "判定规则：\n"
        "- 专辑标题相同或只是语言/标点/全半角/罗马字差异，且艺人是主艺人、官方别名、组合成员、合作艺人或同一项目时，可判 true。\n"
        "- 如果只是同名单曲/不同版本/不同艺人无明确关系，判 false。\n"
        "- 不确定时判 false。\n"
        "数据：\n"
        + json.dumps({
            "request": {"artist": request_artist, "album": request_album},
            "candidate": {"source": candidate.source, "artist": candidate.artist, "album": candidate.album},
        }, ensure_ascii=False)
    )
    try:
        same, confidence, _reason = _parse_ai_duplicate_response(call_anthropic_metadata_decider(prompt))
    except Exception:
        return None
    return bool(same and confidence >= _ai_duplicate_min_confidence())


def _ai_confirm_unique_album_match(artist: str, album: str, matches: list[DuplicateAlbumMatch]) -> DuplicateAlbumMatch | None:
    match = _unique_album_match(matches)
    if not match:
        return None
    ai_decision = _ai_confirm_duplicate_album(artist, album, match)
    if ai_decision is False:
        return None
    return match

def _unique_album_match(matches: list[DuplicateAlbumMatch]) -> DuplicateAlbumMatch | None:
    unique = {}
    for match in matches:
        key = normalize_album_key(match.album)
        if key:
            unique[key] = match
    return next(iter(unique.values())) if len(unique) == 1 else None

def _candidate_library_roots() -> Iterable[Path]:
    yield LIBRARY_ROOT
    mounted = Path("/mnt/webdav")
    if mounted.exists():
        yield mounted


def _audio_files(root: Path) -> Iterable[Path]:
    for suffix in ("*.m4a", "*.mp4", "*.flac", "*.mp3", "*.ogg", "*.opus"):
        yield from root.rglob(suffix)


def _ensure_reservation_index(conn: sqlite3.Connection):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS library_isrc_reservations (
            key TEXT PRIMARY KEY,
            request_id TEXT NOT NULL,
            task_id TEXT,
            source TEXT NOT NULL,
            artist TEXT,
            album TEXT,
            title TEXT,
            isrc TEXT,
            barcode TEXT,
            source_track_id TEXT,
            source_album_id TEXT,
            status TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            expires_at INTEGER NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_isrc_reservations_isrc ON library_isrc_reservations(isrc)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_isrc_reservations_barcode ON library_isrc_reservations(barcode)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_isrc_reservations_request ON library_isrc_reservations(request_id)")


def _reservation_key(source: str, isrc: str | None, barcode: str | None, source_track_id: str | None) -> str | None:
    if (isrc or '').strip():
        return 'isrc:' + (isrc or '').strip().upper()
    if (barcode or '').strip():
        return 'barcode:' + (barcode or '').strip()
    if (source_track_id or '').strip():
        return f"track:{source}:{source_track_id}"
    return None


def _cleanup_expired_reservations(conn: sqlite3.Connection):
    conn.execute(
        "DELETE FROM library_isrc_reservations WHERE status='reserved' AND expires_at < ?",
        (int(time.time()),),
    )


def reserve_download_identities(request_id: str, source: str, tracks: list[dict], ttl_sec: int = 43200):
    now = int(time.time())
    expires_at = now + int(ttl_sec)
    rows = []
    for track in tracks or []:
        key = _reservation_key(source, track.get('isrc'), track.get('barcode'), track.get('id'))
        if not key:
            continue
        rows.append((
            key, request_id, track.get('task_id'), source, track.get('artist'), track.get('album'), track.get('title'),
            (track.get('isrc') or '').strip().upper() or None, track.get('barcode'), track.get('id'), track.get('album_id'),
            'reserved', now, now, expires_at,
        ))
    if not rows:
        return
    with sqlite3.connect(DB_PATH, timeout=30) as conn:
        _ensure_reservation_index(conn)
        _cleanup_expired_reservations(conn)
        conn.executemany(
            """
            INSERT INTO library_isrc_reservations(
                key,request_id,task_id,source,artist,album,title,isrc,barcode,source_track_id,source_album_id,status,created_at,updated_at,expires_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(key) DO UPDATE SET
                request_id=excluded.request_id, task_id=excluded.task_id, source=excluded.source, artist=excluded.artist,
                album=excluded.album, title=excluded.title, isrc=excluded.isrc, barcode=excluded.barcode,
                source_track_id=excluded.source_track_id, source_album_id=excluded.source_album_id, status='reserved',
                updated_at=excluded.updated_at, expires_at=excluded.expires_at
            """,
            rows,
        )


def release_download_reservations(request_id: str):
    with sqlite3.connect(DB_PATH, timeout=30) as conn:
        _ensure_reservation_index(conn)
        conn.execute("DELETE FROM library_isrc_reservations WHERE request_id=?", (request_id,))


def complete_download_reservation(task_id: str):
    now = int(time.time())
    with sqlite3.connect(DB_PATH, timeout=30) as conn:
        _ensure_reservation_index(conn)
        conn.execute(
            "UPDATE library_isrc_reservations SET status='completed', updated_at=? WHERE task_id=?",
            (now, task_id),
        )


def fail_download_reservation(task_id: str):
    with sqlite3.connect(DB_PATH, timeout=30) as conn:
        _ensure_reservation_index(conn)
        conn.execute("DELETE FROM library_isrc_reservations WHERE task_id=?", (task_id,))


def _match_reservations(artist: str, tracks: list[dict] | None, barcode: str | None) -> DuplicateAlbumMatch | None:
    now = int(time.time())
    keys = []
    for track in tracks or []:
        if (track.get('isrc') or '').strip():
            keys.append(('isrc', (track.get('isrc') or '').strip().upper()))
    if (barcode or '').strip():
        keys.append(('barcode', (barcode or '').strip()))
    if not keys:
        return None
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        _ensure_reservation_index(conn)
        _cleanup_expired_reservations(conn)
        for column, value in keys:
            rows = conn.execute(
                f"SELECT source,artist,album,title FROM library_isrc_reservations WHERE status='reserved' AND {column}=? AND expires_at>=? ORDER BY updated_at DESC LIMIT 20",
                (value, now),
            ).fetchall()
            fallback = None
            for row in rows:
                match = DuplicateAlbumMatch(row['source'] + '/reserved', row['artist'] or artist, row['album'] or row['title'] or '', column)
                if _same_album_artist(artist, row['artist']):
                    return match
                if fallback is None:
                    fallback = match
            if fallback:
                return fallback
    return None


def _ensure_isrc_index(conn: sqlite3.Connection):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS library_isrc_index (
            path TEXT PRIMARY KEY,
            root TEXT NOT NULL,
            source TEXT NOT NULL,
            artist TEXT NOT NULL,
            album TEXT NOT NULL,
            title TEXT,
            isrc TEXT,
            apple_track_id TEXT,
            apple_album_id TEXT,
            qobuz_track_id TEXT,
            qobuz_album_id TEXT,
            barcode TEXT,
            mtime INTEGER NOT NULL,
            size INTEGER NOT NULL,
            indexed_at INTEGER NOT NULL
        )
        """
    )
    existing_columns = {row[1] for row in conn.execute("PRAGMA table_info(library_isrc_index)").fetchall()}
    for column in ("apple_track_id", "apple_album_id", "qobuz_track_id", "qobuz_album_id", "barcode"):
        if column not in existing_columns:
            conn.execute(f"ALTER TABLE library_isrc_index ADD COLUMN {column} TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_isrc_index_isrc ON library_isrc_index(isrc)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_isrc_index_artist ON library_isrc_index(artist)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_isrc_index_apple_track_id ON library_isrc_index(apple_track_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_isrc_index_apple_album_id ON library_isrc_index(apple_album_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_isrc_index_qobuz_track_id ON library_isrc_index(qobuz_track_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_isrc_index_qobuz_album_id ON library_isrc_index(qobuz_album_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_isrc_index_barcode ON library_isrc_index(barcode)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS library_isrc_backfill (
            path TEXT PRIMARY KEY,
            isrc TEXT NOT NULL,
            provider TEXT NOT NULL,
            confidence REAL NOT NULL,
            matched_at INTEGER NOT NULL,
            evidence_json TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_isrc_backfill_isrc ON library_isrc_backfill(isrc)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS library_isrc_index_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )


def _index_meta_int(conn: sqlite3.Connection, key: str) -> int:
    row = conn.execute("SELECT value FROM library_isrc_index_meta WHERE key=?", (key,)).fetchone()
    try:
        return int(row[0]) if row else 0
    except Exception:
        return 0


def _set_index_meta(conn: sqlite3.Connection, key: str, value: int):
    conn.execute(
        "INSERT INTO library_isrc_index_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(int(value))),
    )


def _refresh_isrc_index(force: bool = False):
    now = int(time.time())
    with sqlite3.connect(DB_PATH, timeout=30) as conn:
        _ensure_isrc_index(conn)
        if not force and now - _index_meta_int(conn, "refreshed_at") < ISRC_INDEX_TTL_SEC:
            return
        indexed = {
            row[0]: (int(row[1]), int(row[2]))
            for row in conn.execute("SELECT path,mtime,size FROM library_isrc_index").fetchall()
        }
        backfilled_isrc = {
            row[0]: row[1]
            for row in conn.execute("SELECT path,isrc FROM library_isrc_backfill").fetchall()
        }

    seen = set()
    updates = []
    for root in _candidate_library_roots():
        if not root.exists():
            continue
        source = "FutureEcho" if str(root).startswith("/mnt/webdav") else "下载库"
        for file_path in _audio_files(root):
            try:
                stat = file_path.stat()
            except FileNotFoundError:
                continue
            path_text = str(file_path)
            seen.add(path_text)
            mtime = int(stat.st_mtime)
            size = int(stat.st_size)
            if not force and indexed.get(path_text) == (mtime, size):
                continue
            rel = file_path.relative_to(root)
            parts = rel.parts
            identity = _extract_file_identity(file_path)
            artist = identity.get("tag_artist") or (parts[0] if len(parts) >= 3 else "")
            album = identity.get("tag_album") or (parts[1] if len(parts) >= 3 else file_path.parent.name)
            title = identity.get("tag_title") or file_path.stem
            isrc = identity.get("isrc") or backfilled_isrc.get(path_text)
            updates.append((
                path_text, str(root), source, artist, album, title,
                isrc, identity.get("apple_track_id"), identity.get("apple_album_id"),
                identity.get("qobuz_track_id"), identity.get("qobuz_album_id"), identity.get("barcode"),
                mtime, size, now,
            ))

    stale_paths = [path for path in indexed if path not in seen]
    with sqlite3.connect(DB_PATH, timeout=30) as conn:
        _ensure_isrc_index(conn)
        conn.executemany(
            """
            INSERT INTO library_isrc_index(
                path,root,source,artist,album,title,isrc,apple_track_id,apple_album_id,
                qobuz_track_id,qobuz_album_id,barcode,mtime,size,indexed_at
            )
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(path) DO UPDATE SET
                root=excluded.root, source=excluded.source, artist=excluded.artist, album=excluded.album,
                title=excluded.title, isrc=excluded.isrc, apple_track_id=excluded.apple_track_id,
                apple_album_id=excluded.apple_album_id, qobuz_track_id=excluded.qobuz_track_id,
                qobuz_album_id=excluded.qobuz_album_id, barcode=excluded.barcode,
                mtime=excluded.mtime, size=excluded.size, indexed_at=excluded.indexed_at
            """,
            updates,
        )
        conn.executemany("DELETE FROM library_isrc_index WHERE path=?", ((path,) for path in stale_paths))
        _set_index_meta(conn, "refreshed_at", now)


def rebuild_isrc_index():
    _refresh_isrc_index(force=True)


def _match_library_identity(artist: str, column: str, value: str, match_name: str, *, require_artist: bool = False) -> DuplicateAlbumMatch | None:
    target = str(value or "").strip()
    if not target:
        return None
    _refresh_isrc_index()
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        _ensure_isrc_index(conn)
        rows = conn.execute(
            f"SELECT source,artist,album FROM library_isrc_index WHERE {column}=? ORDER BY indexed_at DESC LIMIT 50",
            (target,),
        ).fetchall()
    fallback = None
    for row in rows:
        match = DuplicateAlbumMatch(row["source"], row["artist"], row["album"], match_name)
        if _same_album_artist(artist, row["artist"]):
            return match
        if fallback is None:
            fallback = match
    if require_artist and len(rows) != 1:
        return None
    return fallback


def _match_library_isrc(artist: str, isrc: str) -> DuplicateAlbumMatch | None:
    match = _match_library_identity(artist, "isrc", (isrc or "").strip().upper(), "isrc")
    return match


def _track_values(tracks: list[dict] | None, key: str) -> list[tuple[str, str]]:
    values = []
    for track in tracks or []:
        value = str(track.get(key) or "").strip()
        if value:
            values.append((str(track.get("artist") or "").strip(), value))
    return values


def _match_library_track_ids(artist: str, tracks: list[dict] | None) -> DuplicateAlbumMatch | None:
    for track_artist, track_id in _track_values(tracks, "id"):
        source = next((str(track.get("source") or "") for track in tracks or [] if str(track.get("id") or "").strip() == track_id), "")
        if source == "apple_music":
            match = _match_library_identity(track_artist or artist, "apple_track_id", track_id, "apple_track_id")
        elif source == "qobuz":
            match = _match_library_identity(track_artist or artist, "qobuz_track_id", track_id, "qobuz_track_id")
        else:
            match = None
        if match:
            return match
    return None


def _match_library_isrcs(artist: str, tracks: list[dict] | None) -> DuplicateAlbumMatch | None:
    for track_artist, isrc in _track_values(tracks, "isrc"):
        match = _match_library_isrc(track_artist or artist, isrc)
        if match:
            return match
    return None


def _match_library_barcode(artist: str, barcode: str | None) -> DuplicateAlbumMatch | None:
    return _match_library_identity(artist, "barcode", barcode or "", "barcode", require_artist=True)


def _match_library_album_id(artist: str, source: str | None, source_album_id: str | None) -> DuplicateAlbumMatch | None:
    album_id = str(source_album_id or "").strip()
    if not album_id:
        return None
    column = "apple_album_id" if source == "apple_music" else "qobuz_album_id" if source == "qobuz" else ""
    if not column:
        return None
    return _match_library_identity(artist, column, album_id, column)


def _with_match(match: DuplicateAlbumMatch | None, match_name: str) -> DuplicateAlbumMatch | None:
    if not match or match.match:
        return match
    return DuplicateAlbumMatch(match.source, match.artist, match.album, match_name)


def _match_library_dirs(artist: str, album: str) -> DuplicateAlbumMatch | None:
    artist_key = normalize_album_key(artist)
    album_key = normalize_album_key(album)
    if not artist_key or not album_key:
        return None
    album_only_matches = []
    for root in _candidate_library_roots():
        if not root.exists():
            continue
        for artist_dir in root.iterdir():
            if not artist_dir.is_dir():
                continue
            for album_dir in artist_dir.iterdir():
                if not album_dir.is_dir() or not _same_album_title(album, album_dir.name):
                    continue
                source = "FutureEcho" if str(root).startswith("/mnt/webdav") else "下载库"
                match = DuplicateAlbumMatch(source, artist_dir.name, album_dir.name)
                if _same_album_artist(artist, artist_dir.name):
                    return match
                album_only_matches.append(match)
    return _ai_confirm_unique_album_match(artist, album, album_only_matches)


def _load_navidrome_config() -> dict | None:
    if not NAVIDROME_CONFIG_PATH.exists():
        return None
    try:
        cfg = json.loads(NAVIDROME_CONFIG_PATH.read_text())
    except Exception:
        return None
    if not cfg.get("enabled", True):
        return None
    cfg["url"] = (cfg.get("url") or "").rstrip("/")
    if not all(cfg.get(key) for key in ("url", "username", "password")):
        return None
    cfg.setdefault("api_version", "1.16.1")
    cfg.setdefault("client", "applemusicdecrypt-bot")
    return cfg


def _navidrome_params(cfg: dict, extra: dict | None = None) -> dict:
    salt = secrets.token_hex(6)
    token = hashlib.md5((cfg["password"] + salt).encode()).hexdigest()
    params = {
        "u": cfg["username"],
        "t": token,
        "s": salt,
        "v": cfg.get("api_version", "1.16.1"),
        "c": cfg.get("client", "applemusicdecrypt-bot"),
        "f": "json",
    }
    if extra:
        params.update(extra)
    return params


def _navidrome_call(cfg: dict, method: str, params: dict | None = None) -> dict:
    query = urllib.parse.urlencode(_navidrome_params(cfg, params or {}))
    req = urllib.request.Request(
        f"{cfg['url']}/rest/{method}.view?{query}",
        headers={"User-Agent": "Mozilla/5.0"},
    )
    with urllib.request.urlopen(req, timeout=20) as response:
        data = json.loads(response.read().decode())
    sub = data.get("subsonic-response") or {}
    if sub.get("status") != "ok":
        return {}
    return sub


def _navidrome_album_candidates(payload: dict) -> Iterable[dict]:
    for key in ("album", "albumList", "albumList2", "searchResult3"):
        value = payload.get(key)
        if isinstance(value, dict):
            albums = value.get("album")
            if isinstance(albums, list):
                yield from (item for item in albums if isinstance(item, dict))
        elif isinstance(value, list):
            yield from (item for item in value if isinstance(item, dict))


def _match_navidrome(artist: str, album: str) -> DuplicateAlbumMatch | None:
    cfg = _load_navidrome_config()
    if not cfg:
        return None
    try:
        payloads = [
            _navidrome_call(cfg, "search3", {"query": album, "artistCount": 0, "albumCount": 50, "songCount": 0}),
            _navidrome_call(cfg, "getAlbumList2", {"type": "alphabeticalByName", "size": 500}),
        ]
    except Exception:
        return None
    album_only_matches = []
    for payload in payloads:
        for item in _navidrome_album_candidates(payload):
            item_artist = item.get("artist") or item.get("displayArtist")
            item_album = item.get("name") or item.get("title")
            if not _same_album_title(album, item_album):
                continue
            match = DuplicateAlbumMatch("FutureEcho/Navidrome", item_artist or artist, item_album or album)
            if _same_album_artist(artist, item_artist):
                return match
            album_only_matches.append(match)
    return _ai_confirm_unique_album_match(artist, album, album_only_matches)


async def find_duplicate_album(artist: str | None, album: str | None) -> DuplicateAlbumMatch | None:
    if not normalize_album_key(artist) or not normalize_album_key(album):
        return None
    library_match = await asyncio.to_thread(_match_library_dirs, artist or "", album or "")
    if library_match:
        return library_match
    return await asyncio.to_thread(_match_navidrome, artist or "", album or "")


async def find_duplicate_recording(artist: str | None, isrc: str | None) -> DuplicateAlbumMatch | None:
    if not normalize_album_key(artist) or not (isrc or "").strip():
        return None
    return await asyncio.to_thread(_match_library_isrc, artist or "", isrc or "")


def _match_recent_task_submission(track: dict | None) -> DuplicateAlbumMatch | None:
    track = track or {}
    song_id = str(track.get("id") or "").strip()
    if not song_id:
        return None
    now = int(time.time())
    min_updated_at = now - RECENT_TASK_DUPLICATE_WINDOW_SEC
    placeholders = ",".join("?" for _ in RECENT_TASK_STATUSES)
    try:
        with sqlite3.connect(DB_PATH) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                f"SELECT artist, album, title FROM task_runs WHERE song_id=? AND updated_at>=? AND status IN ({placeholders}) ORDER BY updated_at DESC LIMIT 1",
                (song_id, min_updated_at, *RECENT_TASK_STATUSES),
            ).fetchall()
    except sqlite3.Error:
        return None
    if not rows:
        return None
    row = rows[0]
    artist = row["artist"] or str(track.get("artist") or "")
    album = row["album"] or row["title"] or str(track.get("album") or track.get("title") or "")
    return DuplicateAlbumMatch("近期任务", artist, album, "recent_task")


async def find_duplicate_track_candidate(track: dict | None) -> DuplicateAlbumMatch | None:
    track = track or {}
    artist_text = str(track.get("artist") or "")
    reservation_match = await asyncio.to_thread(_match_reservations, artist_text, [track], None)
    if reservation_match:
        return _with_match(reservation_match, "reservation")
    recent_task_match = await asyncio.to_thread(_match_recent_task_submission, track)
    if recent_task_match:
        return recent_task_match
    track_match = await asyncio.to_thread(_match_library_track_ids, artist_text, [track])
    if track_match:
        return track_match
    return await asyncio.to_thread(_match_library_isrcs, artist_text, [track])


async def find_duplicate_candidate(
    artist: str | None,
    album: str | None,
    tracks: list[dict] | None = None,
    barcode: str | None = None,
    source: str | None = None,
    source_album_id: str | None = None,
) -> DuplicateAlbumMatch | None:
    artist_text = artist or ""
    if normalize_album_key(artist_text):
        reservation_match = await asyncio.to_thread(_match_reservations, artist_text, tracks or [], barcode)
        if reservation_match:
            return reservation_match
        isrc_match = await asyncio.to_thread(_match_library_isrcs, artist_text, tracks or [])
        if isrc_match:
            return isrc_match
        album_id_match = await asyncio.to_thread(_match_library_album_id, artist_text, source, source_album_id)
        if album_id_match:
            return album_id_match
        track_id_match = await asyncio.to_thread(_match_library_track_ids, artist_text, tracks or [])
        if track_id_match:
            return track_id_match
        barcode_match = await asyncio.to_thread(_match_library_barcode, artist_text, barcode)
        if barcode_match:
            return barcode_match
    album_match = await find_duplicate_album(artist, album)
    return _with_match(album_match, "album_artist")


def format_duplicate_album_message(match: DuplicateAlbumMatch) -> str:
    return (
        "已拒绝下载：资料库里已经有匹配的艺人和专辑。\n"
        f"来源：{match.source}\n"
        f"艺人：{match.artist}\n"
        f"专辑：{match.album}\n\n"
        "如果确认需要重新下载，请先手动清理已有版本或联系管理员处理。"
    )
