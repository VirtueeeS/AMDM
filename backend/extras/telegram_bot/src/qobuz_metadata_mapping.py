
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional
import json
import sqlite3
import shutil
import tempfile
import os
import re
import time
import unicodedata
from html import unescape
from urllib.parse import quote
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from mutagen import File as MutagenFile

from extras.telegram_bot.src.ai_metadata_decider import (
    ai_metadata_enabled,
    call_anthropic_metadata_decider,
    filter_changed_fields_with_ai,
    parse_ai_metadata_decisions,
)

AUDIO_EXTS = {".flac", ".m4a", ".mp3", ".ogg", ".opus", ".wav", ".aac"}
TARGET_ISRC_REGIONS = {"JP", "KR", "CN", "HK", "TW"}
PROTECTED_LATIN_ARTIST_NAMES = {
    item.strip().lower()
    for item in os.getenv("QOBUZ_PROTECTED_LATIN_ARTIST_NAMES", "Spitz").split(",")
    if item.strip()
}
MUSICBRAINZ_USER_AGENT = os.getenv(
    "MUSICBRAINZ_USER_AGENT",
    "AppleMusicDecryptBot/0.1 (qobuz metadata mapping)",
)


def musicbrainz_cache_db_path(db_path: str | Path | None = None) -> Path:
    configured = db_path or os.getenv("MUSICBRAINZ_CACHE_DB") or "/opt/applemusicdecrypt/data/musicbrainz_cache.sqlite3"
    return Path(configured)


def musicbrainz_cache_ttl_seconds(ttl_seconds: int | float | None = None) -> float:
    if ttl_seconds is not None:
        return float(ttl_seconds)
    return float(os.getenv("MUSICBRAINZ_CACHE_TTL_SECONDS", str(30 * 24 * 3600)) or (30 * 24 * 3600))


def _ensure_musicbrainz_cache_schema(db_path: Path):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS musicbrainz_cache ("
            "kind TEXT NOT NULL, "
            "cache_key TEXT NOT NULL, "
            "payload TEXT NOT NULL, "
            "fetched_at REAL NOT NULL, "
            "PRIMARY KEY(kind, cache_key))"
        )
        conn.commit()


def _load_musicbrainz_cache(kind: str, cache_key: str, db_path: str | Path | None = None, ttl_seconds: int | float | None = None):
    path = musicbrainz_cache_db_path(db_path)
    if not path.exists():
        return None
    ttl = musicbrainz_cache_ttl_seconds(ttl_seconds)
    try:
        with closing(sqlite3.connect(path)) as conn:
            row = conn.execute(
                "SELECT payload, fetched_at FROM musicbrainz_cache WHERE kind=? AND cache_key=?",
                (kind, cache_key),
            ).fetchone()
    except Exception:
        return None
    if not row:
        return None
    payload, fetched_at = row
    if ttl > 0 and time.time() - float(fetched_at) > ttl:
        return None
    try:
        return json.loads(payload)
    except Exception:
        return None


def _store_musicbrainz_cache(kind: str, cache_key: str, payload, db_path: str | Path | None = None):
    path = musicbrainz_cache_db_path(db_path)
    try:
        _ensure_musicbrainz_cache_schema(path)
        with closing(sqlite3.connect(path)) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO musicbrainz_cache(kind, cache_key, payload, fetched_at) VALUES(?,?,?,?)",
                (kind, cache_key, json.dumps(payload, ensure_ascii=False), time.time()),
            )
            conn.commit()
    except Exception:
        # Metadata cache is an optimization only; never fail downloads because cache I/O failed.
        pass


@dataclass
class MusicBrainzRecording:
    title: str | None = None
    artist: str | None = None
    artist_sort: str | None = None
    album: str | None = None
    length_ms: int | None = None
    recording_id: str | None = None


@dataclass
class MusicBrainzReleaseTrack:
    title: str | None = None
    album: str | None = None
    artist: str | None = None
    artist_sort: str | None = None
    track_number: int | None = None
    disc_number: int | None = None
    length_ms: int | None = None
    release_id: str | None = None


@dataclass
class QobuzMetadataMappingResult:
    file: Path
    isrc: str | None = None
    region: str = ""
    changed: bool = False
    failed: bool = False
    skipped_reason: str | None = None
    error: str | None = None
    matched_reason: str | None = None
    changed_fields: dict[str, tuple[str | None, str]] = field(default_factory=dict)


def _as_text(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        if not value:
            return None
        return _as_text(value[0])
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="ignore").strip() or None
    try:
        if isinstance(value, bytearray):
            return bytes(value).decode("utf-8", errors="ignore").strip() or None
    except Exception:
        pass
    text = str(value).strip()
    return text or None


def _norm_text(value: str | None) -> str:
    return re.sub(r"\s+", " ", (value or "").strip())


def is_latin_only_text(value: str | None) -> bool:
    counts = _script_counts(value)
    return counts["latin"] > 0 and counts["hiragana"] == counts["katakana"] == counts["han"] == counts["hangul"] == 0


def is_protected_latin_artist_name(value: str | None) -> bool:
    return _norm_text(value).lower() in PROTECTED_LATIN_ARTIST_NAMES


def has_qobuz_marker(tags: dict) -> bool:
    for key, value in (tags or {}).items():
        key_text = str(key).lower()
        if key_text in {"qobuztrackid", "qobuzalbumid"} or key_text.startswith("qobuz"):
            if _as_text(value):
                return True
    return False


def extract_isrc(tags: dict) -> str | None:
    candidates: list[str] = []
    for key, value in (tags or {}).items():
        key_text = str(key).lower()
        if "isrc" not in key_text:
            continue
        text = _as_text(value)
        if text:
            candidates.append(text)
    for value in candidates:
        compact = re.sub(r"[^0-9A-Za-z]", "", value).upper()
        match = re.search(r"[A-Z]{2}[A-Z0-9]{3}\d{7}", compact)
        if match:
            return match.group(0)
    return None


def derive_target_region_from_isrc(isrc: str | None) -> str:
    region = (isrc or "")[:2].upper()
    return region if region in TARGET_ISRC_REGIONS else ""


def _script_counts(text: str | None) -> dict[str, int]:
    counts = {"latin": 0, "hiragana": 0, "katakana": 0, "han": 0, "hangul": 0, "other": 0}
    for ch in text or "":
        if not ch.isalpha():
            continue
        code = ord(ch)
        name = unicodedata.name(ch, "")
        if "LATIN" in name or "FULLWIDTH LATIN" in name:
            counts["latin"] += 1
        elif 0x3040 <= code <= 0x309F:
            counts["hiragana"] += 1
        elif 0x30A0 <= code <= 0x30FF or 0xFF66 <= code <= 0xFF9D:
            counts["katakana"] += 1
        elif 0x4E00 <= code <= 0x9FFF or 0x3400 <= code <= 0x4DBF:
            counts["han"] += 1
        elif 0xAC00 <= code <= 0xD7AF or 0x1100 <= code <= 0x11FF:
            counts["hangul"] += 1
        else:
            counts["other"] += 1
    return counts


def _target_native_count(value: str | None, region: str) -> int:
    counts = _script_counts(value)
    if region == "JP":
        return counts["hiragana"] + counts["katakana"] + counts["han"]
    if region == "KR":
        return counts["hangul"]
    if region in {"CN", "HK", "TW"}:
        return counts["han"]
    return 0


def preferred_artist_text(value: str | None, region: str) -> str:
    # Return the official source text unchanged except for whitespace normalization.
    # Do not transliterate between scripts; metadata fixes only replace romanized
    # fields with official native fields returned by Qobuz/MusicBrainz.
    return _norm_text(value)


def should_apply_musicbrainz_value(field_name: str, current: str | None, candidate: str | None, region: str) -> bool:
    current_norm = _norm_text(current)
    candidate_norm = _norm_text(candidate)
    if not candidate_norm or candidate_norm == current_norm:
        return False
    if field_name in {"artist", "albumartist", "album_artist"} and is_protected_latin_artist_name(current_norm):
        return False
    region = (region or "").upper()
    if region not in TARGET_ISRC_REGIONS:
        return False
    candidate_native = _target_native_count(candidate_norm, region)
    current_native = _target_native_count(current_norm, region)
    if candidate_native <= 0:
        return False
    # 保守策略：只在 MusicBrainz 明显提供目标语种、而当前值缺少目标语种时覆盖。
    # 避免把已经是日文/韩文/中文的 Qobuz 标签改成另一个不确定版本。
    return current_native <= 0


def _identity_key(value: str | None) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(ch for ch in text if ord(ch) < 128)
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def _kana_fold(value: str | None) -> str:
    chars: list[str] = []
    for ch in _norm_text(value):
        code = ord(ch)
        if 0x3041 <= code <= 0x3096:
            chars.append(chr(code + 0x60))
        else:
            chars.append(ch)
    return "".join(chars).casefold()


def _same_album_title_query(current: str | None, candidate: str | None) -> bool:
    current_norm = _norm_text(current)
    candidate_norm = _norm_text(candidate)
    if not current_norm or not candidate_norm:
        return False
    if current_norm.casefold() == candidate_norm.casefold():
        return True
    current_key = _identity_key(current_norm)
    candidate_key = _identity_key(candidate_norm)
    if current_key and candidate_key and current_key == candidate_key:
        return True
    return _kana_fold(current_norm) == _kana_fold(candidate_norm)


def should_apply_musicbrainz_artist(current: str | None, recording: MusicBrainzRecording, region: str) -> bool:
    region = (region or "").upper()
    current_norm = _norm_text(current)
    candidate_norm = _norm_text(recording.artist)
    desired = preferred_artist_text(candidate_norm, region)
    if not desired or desired == current_norm:
        return False
    if is_protected_latin_artist_name(current_norm):
        return False
    if region not in TARGET_ISRC_REGIONS or _target_native_count(candidate_norm, region) <= 0:
        return False

    current_key = _identity_key(current_norm)
    sort_key = _identity_key(recording.artist_sort)
    if current_key:
        if sort_key and sort_key != current_key:
            return False
        return True

    # Current value is already non-roman/native; do not change it.
    return False




def _sort_key_parts(value: str | None) -> list[str]:
    return [part for part in re.split(r"[^a-z0-9]+", _identity_key(value)) if part]


def _current_artist_matches_primary_sort(current: str | None, artist_sort: str | None) -> bool:
    current_key = _identity_key(current)
    sort_key = _identity_key(artist_sort)
    if not current_key or not sort_key:
        return False
    if current_key == sort_key:
        return True
    # MusicBrainz joins collaborator sort names, e.g.
    # "Yonezu, Kenshi, Utada, Hikaru". Qobuz may keep the main album artist as
    # "Kenshi Yonezu". Treat this as a high-confidence track-artist replacement
    # only when every current-name token is present in the recording sort key.
    current_tokens = [part for part in re.split(r"[^a-z0-9]+", unicodedata.normalize("NFKD", current or "").lower()) if part]
    sort_tokens = set(part for part in re.split(r"[^a-z0-9]+", unicodedata.normalize("NFKD", artist_sort or "").lower()) if part)
    return bool(current_tokens) and all(token in sort_tokens for token in current_tokens)


def musicbrainz_collaborator_artist_replacement(current: str | None, current_album_artist: str | None, recording: MusicBrainzRecording, region: str) -> str | None:
    region = (region or "").upper()
    current_norm = _norm_text(current)
    candidate_norm = _norm_text(recording.artist)
    if not current_norm or not candidate_norm or is_protected_latin_artist_name(current_norm):
        return None
    if region not in TARGET_ISRC_REGIONS or _target_native_count(candidate_norm, region) <= 0:
        return None
    if _target_native_count(current_norm, region) > 0:
        return None
    if not _current_artist_matches_primary_sort(current_norm, recording.artist_sort):
        return None
    if current_album_artist and _norm_text(current_album_artist) != current_norm:
        # If albumartist is already distinct, avoid changing track artist based on
        # a collaborator credit unless a more explicit rule is added.
        return None
    if "," not in candidate_norm and "、" not in candidate_norm and "&" not in candidate_norm and " and " not in candidate_norm.lower():
        return None
    return preferred_artist_text(candidate_norm, region)

def musicbrainz_artist_replacement(current: str | None, recording: MusicBrainzRecording, region: str) -> str | None:
    if should_apply_musicbrainz_artist(current, recording, region):
        return preferred_artist_text(recording.artist, (region or "").upper())
    return None


def build_cached_artist_alias_changed_fields(
    current_artist: str | None,
    current_album_artist: str | None,
    region: str,
    artist_alias_cache: dict[tuple[str, str], str | None],
) -> dict[str, tuple[str | None, str]]:
    changed: dict[str, tuple[str | None, str]] = {}
    cache_key = (region, _norm_text(current_artist)) if current_artist else None
    cached_artist = artist_alias_cache.get(cache_key) if cache_key else None
    desired = preferred_artist_text(cached_artist, region)
    if cached_artist and desired and _norm_text(current_artist) != desired and should_apply_musicbrainz_value("artist", current_artist, cached_artist, region):
        changed["artist"] = (current_artist, desired)
        if current_album_artist and _norm_text(current_album_artist) == _norm_text(current_artist):
            changed["albumartist"] = (current_album_artist, desired)
    return changed


def build_album_context_changed_fields(
    current_artist: str | None,
    current_album_artist: str | None,
    native_album_artist: str | None,
    region: str,
) -> dict[str, tuple[str | None, str]]:
    changed: dict[str, tuple[str | None, str]] = {}
    native_album_artist = _norm_text(native_album_artist)
    desired = preferred_artist_text(native_album_artist, region)
    if not native_album_artist or not desired or _target_native_count(native_album_artist, region) <= 0:
        return changed
    if _norm_text(current_artist) != desired and should_apply_musicbrainz_value("artist", current_artist, native_album_artist, region):
        changed["artist"] = (current_artist, desired)
    if (
        current_album_artist
        and _norm_text(current_album_artist) != desired
        and should_apply_musicbrainz_value("albumartist", current_album_artist, native_album_artist, region)
        and (not current_artist or _norm_text(current_album_artist) == _norm_text(current_artist) or preferred_artist_text(current_artist, region) == desired)
    ):
        changed["albumartist"] = (current_album_artist, desired)
    return changed



def build_changed_fields(
    current_title: str | None,
    current_artist: str | None,
    current_album_artist: str | None,
    recording: MusicBrainzRecording,
    region: str,
    current_album: str | None = None,
) -> dict[str, tuple[str | None, str]]:
    changed: dict[str, tuple[str | None, str]] = {}
    if should_apply_musicbrainz_value("title", current_title, recording.title, region):
        changed["title"] = (current_title, _norm_text(recording.title))
    if should_apply_musicbrainz_value("album", current_album, recording.album, region):
        changed["album"] = (current_album, _norm_text(recording.album))
    new_artist = musicbrainz_artist_replacement(current_artist, recording, region)
    if new_artist:
        changed["artist"] = (current_artist, new_artist)
        if current_album_artist and (
            _norm_text(current_album_artist) == _norm_text(current_artist)
            or should_apply_musicbrainz_artist(current_album_artist, recording, region)
        ):
            changed["albumartist"] = (current_album_artist, new_artist)
    else:
        collaborator_artist = musicbrainz_collaborator_artist_replacement(current_artist, current_album_artist, recording, region)
        if collaborator_artist:
            changed["artist"] = (current_artist, collaborator_artist)
            return changed
        preferred_recording_artist = preferred_artist_text(recording.artist, (region or "").upper())
        if (
            current_album_artist
            and preferred_recording_artist
            and preferred_artist_text(current_artist, (region or "").upper()) == preferred_recording_artist
            and _norm_text(current_album_artist) != preferred_recording_artist
            and should_apply_musicbrainz_artist(current_album_artist, MusicBrainzRecording(artist=recording.artist, artist_sort=recording.artist_sort), region)
        ):
            changed["albumartist"] = (current_album_artist, preferred_recording_artist)
    return changed





def fetch_musicbrainz_release_candidates_for_artist(artist: str | None, limit: int = 100) -> list[str]:
    artist = _norm_text(artist)
    if not artist:
        return []
    titles: list[str] = []
    seen: set[str] = set()
    queries = [
        f'artist:"{artist}"',
    ]
    # For protected international names like Spitz, MusicBrainz often stores the
    # native artist name with latin sort-name. Searching aliases directly is not
    # complete, but it improves candidate coverage without trusting AI alone.
    if is_protected_latin_artist_name(artist):
        # Keep this generic enough for env-configured protected names; only Spitz
        # has a known built-in native alias right now.
        if _norm_text(artist).lower() == "spitz":
            queries.append('artist:"スピッツ"')
    for query in queries:
        offset = 0
        while len(titles) < limit and offset < 200:
            url = f"https://musicbrainz.org/ws/2/release?query={quote(query)}&fmt=json&limit=100&offset={offset}"
            req = Request(url, headers={"User-Agent": MUSICBRAINZ_USER_AGENT})
            try:
                with urlopen(req, timeout=25) as response:
                    payload = json.loads(response.read().decode("utf-8"))
            except Exception:
                break
            releases = payload.get("releases") or []
            if not releases:
                break
            for release in releases:
                title = _norm_text(release.get("title"))
                if not title:
                    continue
                key = title.casefold()
                if key not in seen:
                    seen.add(key)
                    titles.append(title)
                    if len(titles) >= limit:
                        break
            if len(releases) < 100:
                break
            offset += 100
    return titles


def _album_candidate_from_release_titles(current_album: str | None, release_titles: Iterable[str], region: str) -> str | None:
    current_key = _identity_key(current_album)
    if not current_key:
        return None
    matches: list[str] = []
    for title in release_titles:
        text = _norm_text(title)
        if not text or _target_native_count(text, region) <= 0:
            continue
        if _identity_key(text) == current_key:
            matches.append(text)
    unique = []
    seen = set()
    for item in matches:
        key = item.casefold()
        if key not in seen:
            seen.add(key)
            unique.append(item)
    if len(unique) == 1:
        return unique[0]
    return None



def _looks_same_romanized_identity(latin_text: str | None, native_text: str | None) -> bool:
    latin_key = _identity_key(latin_text)
    if not latin_key:
        return False
    # Common kana/kanji title exceptions observed in Japanese music metadata.
    known = {
        "beautifulfin": {"美しい鰭"},
        "mikke": {"見っけ"},
        "samenai": {"醒めない"},
    }
    if native_text in known.get(latin_key, set()):
        return True
    return False

def ai_album_metadata_decision(
    current: dict[str, str | None],
    track_titles: list[str],
    context: dict[str, str | None] | None = None,
) -> dict[str, tuple[str | None, str]]:
    """Let AI propose a native album title for romanized Qobuz album groups.

    This is intentionally conservative: AI may only replace romanized album values
    with a native-script value for the target ISRC region. Protected official Latin
    artist names such as Spitz are kept.
    """
    if not ai_metadata_enabled():
        return {}
    current_album = _norm_text(current.get("album"))
    region = (current.get("region") or (context or {}).get("region") or "").upper()
    if not current_album or not region or not is_latin_only_text(current_album):
        return {}
    context = dict(context or {})
    release_candidates = context.get("release_candidates") or []
    if isinstance(release_candidates, str):
        release_candidates = [item.strip() for item in release_candidates.split("|") if item.strip()]
    payload = {
        "current": current,
        "track_titles": track_titles[:40],
        "release_candidates": list(release_candidates)[:80],
        "context": context,
    }
    prompt = (
        "你是音乐曲库元数据校对器。请判断 Qobuz 专辑名是否只是罗马音，是否应改成官方原文标题。\n"
        "可以结合待判断数据、ISRC 区域、曲目名、Qobuz 专辑 ID 与你已知的公开音乐知识，但不要编造翻译名。\n"
        "规则：\n"
        "- album：只有在当前值是日语/韩语/中文专辑标题的罗马音，且你高度确信官方原文标题时才 replace。\n"
        "- 如果 release_candidates 提供了候选，album 的替换值必须严格选自候选；不要输出候选以外的值。\n"
        "- album 的替换值必须是官方原文写法，不要翻译，不要把英文官方标题硬改成本地语言。\n"
        "- artist/albumartist：如果当前是官方国际化拉丁名则 keep；如果只是罗马音且原文艺人名明确才 replace。\n"
        "- 对 Spitz 这类官方国际化艺人名，不要把 artist/albumartist 改成スピッツ，但 album 可以按官方原文改。\n"
        "- 不确定时 keep。\n"
        "只输出 JSON，不要解释。格式：\n"
        '{"decisions":{"album":{"action":"keep|replace","value":"...","confidence":0.0,"reason":"..."},'
        '"artist":{"action":"keep|replace","value":"...","confidence":0.0,"reason":"..."},'
        '"albumartist":{"action":"keep|replace","value":"...","confidence":0.0,"reason":"..."}}}\n'
        "待判断数据：\n"
        + json.dumps(payload, ensure_ascii=False)
    )
    decisions = parse_ai_metadata_decisions(call_anthropic_metadata_decider(prompt))
    threshold = float(os.getenv("AI_METADATA_MIN_CONFIDENCE", "0.85") or 0.85)
    changes: dict[str, tuple[str | None, str]] = {}
    for field in ("album", "artist", "albumartist"):
        decision = decisions.get(field)
        current_value = _norm_text(current.get(field))
        if not decision or decision.action != "replace" or decision.confidence < threshold:
            continue
        new_value = _norm_text(decision.value)
        if not new_value or new_value == current_value:
            continue
        if field == "album":
            if not is_latin_only_text(current_value):
                continue
            if is_latin_only_text(new_value):
                continue
            if _target_native_count(new_value, region) <= 0:
                continue
            if release_candidates and new_value.casefold() not in {str(item).casefold() for item in release_candidates}:
                continue
        else:
            if not is_latin_only_text(current_value):
                continue
            if is_latin_only_text(new_value):
                continue
            if is_protected_latin_artist_name(current_value):
                continue
            if _target_native_count(new_value, region) <= 0:
                continue
        changes[field] = (current_value, new_value)
    return changes

def _artist_credit(recording: dict) -> str | None:
    parts: list[str] = []
    for credit in recording.get("artist-credit") or []:
        name = credit.get("name") or (credit.get("artist") or {}).get("name")
        if name:
            parts.append(str(name))
        joinphrase = credit.get("joinphrase")
        if joinphrase:
            parts.append(str(joinphrase))
    return "".join(parts).strip() or None


def _artist_sort_credit(recording: dict) -> str | None:
    parts: list[str] = []
    for credit in recording.get("artist-credit") or []:
        artist = credit.get("artist") or {}
        name = artist.get("sort-name") or artist.get("name") or credit.get("name")
        if name:
            parts.append(str(name))
        joinphrase = credit.get("joinphrase")
        if joinphrase:
            parts.append(str(joinphrase))
    return "".join(parts).strip() or None


def _native_release_title(recording: dict) -> str | None:
    for release in recording.get("releases") or recording.get("release-list") or []:
        title = _as_text(release.get("title"))
        if title and any(_target_native_count(title, region) > 0 for region in TARGET_ISRC_REGIONS):
            return title
    return None


def parse_musicbrainz_recordings(payload: dict) -> list[MusicBrainzRecording]:
    recordings: list[MusicBrainzRecording] = []
    for item in payload.get("recordings") or []:
        recordings.append(MusicBrainzRecording(
            title=_as_text(item.get("title")),
            artist=_artist_credit(item),
            artist_sort=_artist_sort_credit(item),
            album=_native_release_title(item),
            length_ms=item.get("length"),
            recording_id=item.get("id"),
        ))
    return recordings


def _recordings_to_cache_payload(recordings: list[MusicBrainzRecording]) -> list[dict]:
    return [item.__dict__ for item in recordings or []]


def _recordings_from_cache_payload(payload) -> list[MusicBrainzRecording]:
    if not isinstance(payload, list):
        return []
    out: list[MusicBrainzRecording] = []
    for item in payload:
        if isinstance(item, dict):
            out.append(MusicBrainzRecording(
                title=item.get("title"),
                artist=item.get("artist"),
                artist_sort=item.get("artist_sort"),
                album=item.get("album"),
                length_ms=item.get("length_ms"),
                recording_id=item.get("recording_id"),
            ))
    return out


def load_musicbrainz_recordings_from_cache(isrc: str, db_path: str | Path | None = None, ttl_seconds: int | float | None = None) -> list[MusicBrainzRecording] | None:
    payload = _load_musicbrainz_cache("recordings", (isrc or "").upper(), db_path=db_path, ttl_seconds=ttl_seconds)
    if payload is None:
        return None
    return _recordings_from_cache_payload(payload)


def store_musicbrainz_recordings_in_cache(isrc: str, recordings: list[MusicBrainzRecording], db_path: str | Path | None = None, ttl_seconds: int | float | None = None):
    _store_musicbrainz_cache("recordings", (isrc or "").upper(), _recordings_to_cache_payload(recordings), db_path=db_path)


def parse_qobuz_main_artists_from_html(page_html: str | None) -> str | None:
    """Extract Qobuz album-level main artists from a localized album page."""
    text = page_html or ""
    labels = (
        "メインアーティスト",
        "Main artists",
        "Main artist",
        "Artistes principaux",
        "Artiste principal",
        "Künstler",
        "Artista principal",
    )
    snippet = ""
    lower_text = text.lower()
    for label in labels:
        idx = lower_text.find(label.lower())
        if idx < 0:
            continue
        start = text.rfind("<li", 0, idx)
        end = text.find("</li>", idx)
        if start >= 0 and end >= 0:
            snippet = text[start:end]
            break
    if not snippet:
        return None

    artists: list[str] = []
    seen: set[str] = set()
    for match in re.finditer(r"<a\b([^>]*)>(.*?)</a>", snippet, re.I | re.S):
        attrs, body = match.groups()
        title_match = re.search(r"\btitle=[\"'](.*?)[\"']", attrs or "", re.I | re.S)
        value = title_match.group(1) if title_match else re.sub(r"<[^>]+>", " ", body or "")
        value = _norm_text(unescape(value))
        if not value:
            continue
        key = value.casefold()
        if key in seen:
            continue
        seen.add(key)
        artists.append(value)
    return ", ".join(artists) if artists else None


def load_qobuz_album_main_artists_from_cache(album_id: str, db_path: str | Path | None = None, ttl_seconds: int | float | None = None) -> str | None:
    payload = _load_musicbrainz_cache("qobuz_album_main_artists", _norm_text(album_id), db_path=db_path, ttl_seconds=ttl_seconds)
    if isinstance(payload, dict):
        value = payload.get("value")
        return _norm_text(value) or None
    return None


def store_qobuz_album_main_artists_in_cache(album_id: str, artists: str | None, db_path: str | Path | None = None):
    _store_musicbrainz_cache("qobuz_album_main_artists", _norm_text(album_id), {"value": _norm_text(artists)}, db_path=db_path)


def fetch_qobuz_album_main_artists(album_id: str | None, region: str = "") -> str | None:
    album_id = _norm_text(album_id)
    if not album_id:
        return None
    cached = load_qobuz_album_main_artists_from_cache(album_id)
    if cached:
        return cached
    region = (region or "").upper()
    locales = []
    if region == "JP":
        locales.append("jp-ja")
    locales.extend(["us-en", "fr-fr"])
    seen_locales = []
    for locale in locales:
        if locale not in seen_locales:
            seen_locales.append(locale)
    for locale in seen_locales:
        url = f"https://www.qobuz.com/{locale}/album/x/{quote(album_id)}"
        req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urlopen(req, timeout=20) as response:
                html = response.read().decode("utf-8", errors="ignore")
        except Exception:
            continue
        artists = parse_qobuz_main_artists_from_html(html)
        if artists:
            store_qobuz_album_main_artists_in_cache(album_id, artists)
            return artists
    return None



def fetch_musicbrainz_recordings(isrc: str) -> list[MusicBrainzRecording]:
    url = f"https://musicbrainz.org/ws/2/isrc/{quote(isrc)}?fmt=json&inc=artists+releases"
    req = Request(url, headers={"User-Agent": MUSICBRAINZ_USER_AGENT})
    try:
        with urlopen(req, timeout=25) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        if exc.code == 404:
            return []
        raise
    return parse_musicbrainz_recordings(payload)




def fetch_musicbrainz_recordings_by_isrc_search(isrc: str) -> list[MusicBrainzRecording]:
    """Fallback MusicBrainz lookup.

    The /isrc/{isrc} endpoint sometimes omits releases. The recording search API
    often returns release titles for the same ISRC, which are useful for album
    directory normalization.
    """
    url = f"https://musicbrainz.org/ws/2/recording?query=isrc:{quote(isrc)}&fmt=json&inc=artists+releases"
    req = Request(url, headers={"User-Agent": MUSICBRAINZ_USER_AGENT})
    try:
        with urlopen(req, timeout=25) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        if exc.code == 404:
            return []
        raise
    return parse_musicbrainz_recordings(payload)


def enrich_recordings_with_search(isrc: str, recordings: list[MusicBrainzRecording]) -> list[MusicBrainzRecording]:
    if any(_norm_text(item.album) for item in recordings or []):
        return recordings
    try:
        searched = fetch_musicbrainz_recordings_by_isrc_search(isrc)
    except Exception:
        return recordings
    if not recordings:
        return searched
    if not searched:
        return recordings
    enriched: list[MusicBrainzRecording] = []
    used_search = set()
    for rec in recordings:
        replacement = None
        for idx, candidate in enumerate(searched):
            if idx in used_search:
                continue
            title_match = _norm_text(candidate.title) == _norm_text(rec.title) if rec.title or candidate.title else True
            artist_match = _identity_key(candidate.artist_sort or candidate.artist) == _identity_key(rec.artist_sort or rec.artist)
            if title_match and artist_match:
                replacement = candidate
                used_search.add(idx)
                break
        if replacement and replacement.album and not rec.album:
            enriched.append(MusicBrainzRecording(
                title=rec.title,
                artist=rec.artist,
                artist_sort=rec.artist_sort,
                album=replacement.album,
                length_ms=rec.length_ms,
                recording_id=rec.recording_id,
            ))
        else:
            enriched.append(rec)
    return enriched

def choose_musicbrainz_recording(
    recordings: list[MusicBrainzRecording],
    duration_ms: int | None = None,
    tolerance_ms: int = 5000,
) -> tuple[MusicBrainzRecording | None, str]:
    if not recordings:
        return None, "no_recording"
    if len(recordings) == 1:
        rec = recordings[0]
        if duration_ms and rec.length_ms and abs(rec.length_ms - duration_ms) <= tolerance_ms:
            return rec, "single_recording_duration_match"
        if not duration_ms or not rec.length_ms:
            return rec, "single_recording"
        return None, "single_recording_duration_mismatch"

    if duration_ms:
        ranked = []
        for rec in recordings:
            if rec.length_ms is None:
                continue
            diff = abs(rec.length_ms - duration_ms)
            if diff <= tolerance_ms:
                ranked.append((diff, rec))
        ranked.sort(key=lambda item: item[0])
        if len(ranked) == 1 or (len(ranked) > 1 and ranked[0][0] < ranked[1][0]):
            return ranked[0][1], "duration_best_match"
    return None, "ambiguous_recording"



def _int_tag_value(value: str | None) -> int | None:
    text = _as_text(value)
    if not text:
        return None
    match = re.search(r"\d+", text)
    if not match:
        return None
    try:
        return int(match.group(0))
    except Exception:
        return None


def _track_number_from_text(value: str | None) -> int | None:
    return _int_tag_value(value)


def _release_artist_credit(release: dict) -> str | None:
    return _artist_credit(release)


def _release_artist_sort_credit(release: dict) -> str | None:
    return _artist_sort_credit(release)


def parse_musicbrainz_release_tracks(payload: dict) -> list[MusicBrainzReleaseTrack]:
    album = _as_text(payload.get("title"))
    artist = _release_artist_credit(payload)
    artist_sort = _release_artist_sort_credit(payload)
    release_id = _as_text(payload.get("id"))
    tracks: list[MusicBrainzReleaseTrack] = []
    for media in payload.get("media") or []:
        disc_number = _track_number_from_text(media.get("position"))
        for track in media.get("tracks") or []:
            title = _as_text(track.get("title")) or _as_text((track.get("recording") or {}).get("title"))
            tracks.append(MusicBrainzReleaseTrack(
                title=title,
                album=album,
                artist=artist,
                artist_sort=artist_sort,
                track_number=_track_number_from_text(track.get("number") or track.get("position")),
                disc_number=disc_number,
                length_ms=track.get("length") or (track.get("recording") or {}).get("length"),
                release_id=release_id,
            ))
    return tracks


def _release_tracks_to_cache_payload(tracks: list[MusicBrainzReleaseTrack]) -> list[dict]:
    return [item.__dict__ for item in tracks or []]


def _release_tracks_from_cache_payload(payload) -> list[MusicBrainzReleaseTrack]:
    if not isinstance(payload, list):
        return []
    out: list[MusicBrainzReleaseTrack] = []
    for item in payload:
        if isinstance(item, dict):
            out.append(MusicBrainzReleaseTrack(
                title=item.get("title"),
                album=item.get("album"),
                artist=item.get("artist"),
                artist_sort=item.get("artist_sort"),
                track_number=item.get("track_number"),
                disc_number=item.get("disc_number"),
                length_ms=item.get("length_ms"),
                release_id=item.get("release_id"),
            ))
    return out


def _release_tracks_cache_key(artist: str | None, album: str | None, expected_track_count: int | None = None) -> str:
    return "|".join([_norm_text(artist).casefold(), _norm_text(album).casefold(), str(expected_track_count or "")])


def load_musicbrainz_release_tracks_from_cache(artist: str | None, album: str | None, expected_track_count: int | None = None, db_path: str | Path | None = None, ttl_seconds: int | float | None = None) -> list[MusicBrainzReleaseTrack] | None:
    payload = _load_musicbrainz_cache("release_tracks", _release_tracks_cache_key(artist, album, expected_track_count), db_path=db_path, ttl_seconds=ttl_seconds)
    if payload is None:
        return None
    return _release_tracks_from_cache_payload(payload)


def store_musicbrainz_release_tracks_in_cache(artist: str | None, album: str | None, tracks: list[MusicBrainzReleaseTrack], expected_track_count: int | None = None, db_path: str | Path | None = None):
    _store_musicbrainz_cache("release_tracks", _release_tracks_cache_key(artist, album, expected_track_count), _release_tracks_to_cache_payload(tracks), db_path=db_path)


def fetch_musicbrainz_release_tracks_for_album(
    artist: str | None,
    album: str | None,
    expected_track_count: int | None = None,
    limit: int = 8,
) -> list[MusicBrainzReleaseTrack]:
    artist = _norm_text(artist)
    album = _norm_text(album)
    if not artist or not album:
        return []
    cached = load_musicbrainz_release_tracks_from_cache(artist, album, expected_track_count=expected_track_count)
    if cached is not None:
        return cached
    artist_queries = [artist]
    if is_protected_latin_artist_name(artist) and artist.lower() == "spitz":
        artist_queries.append("スピッツ")
    seen_releases: set[str] = set()
    best: tuple[int, int, int, list[MusicBrainzReleaseTrack]] | None = None
    for artist_query in artist_queries:
        query = f'release:"{album}" AND artist:"{artist_query}"'
        url = f"https://musicbrainz.org/ws/2/release?query={quote(query)}&fmt=json&limit={limit}"
        req = Request(url, headers={"User-Agent": MUSICBRAINZ_USER_AGENT})
        try:
            with urlopen(req, timeout=25) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            if exc.code == 404:
                continue
            raise
        releases = payload.get("releases") or []
        for idx, release in enumerate(releases):
            rid = _as_text(release.get("id"))
            if not rid or rid in seen_releases:
                continue
            seen_releases.add(rid)
            release_title = _as_text(release.get("title"))
            if not release_title:
                continue
            same_title = _same_album_title_query(album, release_title)
            if not same_title:
                continue
            detail_url = f"https://musicbrainz.org/ws/2/release/{quote(rid)}?fmt=json&inc=recordings+media+artist-credits"
            detail_req = Request(detail_url, headers={"User-Agent": MUSICBRAINZ_USER_AGENT})
            try:
                with urlopen(detail_req, timeout=25) as response:
                    detail = json.loads(response.read().decode("utf-8"))
            except HTTPError as exc:
                if exc.code == 404:
                    continue
                raise
            tracks = parse_musicbrainz_release_tracks(detail)
            if not tracks:
                continue
            count = len(tracks)
            count_score = 0 if expected_track_count and count == expected_track_count else abs((expected_track_count or count) - count)
            native_title_count = sum(1 for item in tracks if _target_native_count(item.title, "JP") > 0)
            status_score = 0 if release.get("status") == "Official" else 1
            score = (count_score, -native_title_count, status_score + idx)
            if best is None or score < (best[0], best[1], best[2]):
                best = (score[0], score[1], score[2], tracks)
    result = best[3] if best else []
    store_musicbrainz_release_tracks_in_cache(artist, album, result, expected_track_count=expected_track_count)
    return result


def _release_track_to_recording(track: MusicBrainzReleaseTrack) -> MusicBrainzRecording:
    return MusicBrainzRecording(
        title=track.title,
        artist=track.artist,
        artist_sort=track.artist_sort,
        album=track.album,
        length_ms=track.length_ms,
        recording_id=track.release_id,
    )


def choose_musicbrainz_release_track(
    tracks: list[MusicBrainzReleaseTrack],
    track_number: int | None = None,
    disc_number: int | None = None,
    duration_ms: int | None = None,
    tolerance_ms: int = 5000,
) -> tuple[MusicBrainzReleaseTrack | None, str]:
    if not tracks:
        return None, "no_release_tracks"
    candidates = tracks
    if disc_number is not None:
        disc_matches = [item for item in candidates if item.disc_number in (None, disc_number)]
        if disc_matches:
            candidates = disc_matches
    if track_number is not None:
        number_matches = [item for item in candidates if item.track_number == track_number]
        if len(number_matches) == 1:
            item = number_matches[0]
            if duration_ms and item.length_ms and abs(item.length_ms - duration_ms) > tolerance_ms:
                # Keep track-number match authoritative for release tracklists; Qobuz/MB durations may differ by edition.
                return item, "release_track_number_duration_mismatch"
            return item, "release_track_number"
        if len(number_matches) > 1:
            candidates = number_matches
    if duration_ms:
        ranked = []
        for item in candidates:
            if item.length_ms is None:
                continue
            diff = abs(item.length_ms - duration_ms)
            if diff <= tolerance_ms:
                ranked.append((diff, item))
        ranked.sort(key=lambda item: item[0])
        if len(ranked) == 1 or (len(ranked) > 1 and ranked[0][0] < ranked[1][0]):
            return ranked[0][1], "release_track_duration"
    if len(candidates) == 1:
        return candidates[0], "single_release_track"
    return None, "ambiguous_release_track"

def _collect_tags(path: Path) -> tuple[dict, object | None, int | None]:
    tags: dict = {}
    easy = MutagenFile(str(path), easy=True)
    if easy:
        for key, value in (easy.tags or {}).items():
            tags[str(key)] = value
    raw = MutagenFile(str(path), easy=False)
    if raw:
        for key, value in (getattr(raw, "tags", None) or {}).items():
            tags[str(key)] = value
    duration_ms = None
    info = getattr(raw or easy, "info", None)
    if info and getattr(info, "length", None) is not None:
        duration_ms = int(float(info.length) * 1000)
    return tags, easy, duration_ms


def _first_tag(tags: dict, *keys: str) -> str | None:
    lowered = {str(k).lower(): v for k, v in tags.items()}
    for key in keys:
        if key.lower() in lowered:
            return _as_text(lowered[key.lower()])
    return None


def _set_easy_tag(easy, key: str, value: str):
    easy[key] = [value]


def _save_easy_tags(easy, file_path: Path, changed_fields: dict[str, tuple[str | None, str]]):
    try:
        easy.save()
        return
    except Exception:
        # rclone/WebDAV FUSE mounts may reject mutagen's in-place rewrite/rename.
        # Fall back to editing a local temporary copy, then overwrite the remote file.
        pass

    suffix = file_path.suffix
    with tempfile.NamedTemporaryFile(prefix="qobuz-meta-", suffix=suffix, delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        shutil.copyfile(file_path, tmp_path)
        tmp_easy = MutagenFile(str(tmp_path), easy=True)
        if not tmp_easy:
            raise RuntimeError("temporary_audio_tags_unavailable")
        for key, (_, new_value) in changed_fields.items():
            _set_easy_tag(tmp_easy, key, new_value)
        tmp_easy.save()
        shutil.copyfile(tmp_path, file_path)
    finally:
        try:
            tmp_path.unlink()
        except Exception:
            pass


def apply_musicbrainz_mapping_to_file(
    path: str | Path,
    fetcher: Callable[[str], list[MusicBrainzRecording]] = fetch_musicbrainz_recordings,
    cache: Optional[dict[str, list[MusicBrainzRecording]]] = None,
    dry_run: bool = False,
    require_qobuz_marker: bool = False,
    artist_alias_cache: Optional[dict[tuple[str, str], str | None]] = None,
) -> QobuzMetadataMappingResult:
    file_path = Path(path)
    result = QobuzMetadataMappingResult(file=file_path)
    try:
        tags, easy, duration_ms = _collect_tags(file_path)
        if not easy:
            result.skipped_reason = "unsupported_audio_tags"
            return result
        if require_qobuz_marker and not has_qobuz_marker(tags):
            result.skipped_reason = "missing_qobuz_marker"
            return result

        isrc = extract_isrc(tags)
        result.isrc = isrc
        region = derive_target_region_from_isrc(isrc)
        result.region = region
        if not isrc:
            result.skipped_reason = "missing_isrc"
            return result
        if not region:
            result.skipped_reason = "non_target_isrc_region"
            return result

        current_title = _first_tag(tags, "title", "\xa9nam")
        current_artist = _first_tag(tags, "artist", "\xa9ART")
        current_album_artist = _first_tag(tags, "albumartist", "album_artist", "aART")
        current_album = _first_tag(tags, "album")
        current_track_number = _int_tag_value(_first_tag(tags, "tracknumber", "track"))
        current_disc_number = _int_tag_value(_first_tag(tags, "discnumber", "disc"))

        needs_title = _target_native_count(current_title, region) <= 0
        needs_artist = _target_native_count(current_artist, region) <= 0
        needs_album_artist = bool(current_album_artist) and _target_native_count(current_artist, region) > 0 and _target_native_count(current_album_artist, region) <= 0
        if not (needs_title or needs_artist or needs_album_artist):
            result.skipped_reason = "already_native"
            return result

        artist_alias_cache = artist_alias_cache if artist_alias_cache is not None else {}
        artist_cache_key = (region, _norm_text(current_artist)) if current_artist else None
        if needs_artist and not needs_title and artist_cache_key in artist_alias_cache:
            result.changed_fields.update(build_cached_artist_alias_changed_fields(
                current_artist=current_artist,
                current_album_artist=current_album_artist,
                region=region,
                artist_alias_cache=artist_alias_cache,
            ))
            if result.changed_fields:
                result.changed = True
                if not dry_run:
                    for key, (_, new_value) in result.changed_fields.items():
                        _set_easy_tag(easy, key, new_value)
                    _save_easy_tags(easy, file_path, result.changed_fields)
                return result

        cache = cache if cache is not None else {}
        if isrc not in cache:
            cached_recordings = load_musicbrainz_recordings_from_cache(isrc)
            if cached_recordings is not None:
                cache[isrc] = cached_recordings
            else:
                fetched_recordings = enrich_recordings_with_search(isrc, fetcher(isrc))
                cache[isrc] = fetched_recordings
                store_musicbrainz_recordings_in_cache(isrc, fetched_recordings)
        recording, reason = choose_musicbrainz_recording(cache[isrc], duration_ms=duration_ms)
        result.matched_reason = reason
        if not recording:
            release_tracks = []
            try:
                release_tracks = fetch_musicbrainz_release_tracks_for_album(
                    current_album_artist or current_artist,
                    current_album,
                )
            except Exception:
                release_tracks = []
            release_track, release_reason = choose_musicbrainz_release_track(
                release_tracks,
                track_number=current_track_number,
                disc_number=current_disc_number,
                duration_ms=duration_ms,
            )
            if release_track:
                recording = _release_track_to_recording(release_track)
                reason = release_reason
                result.matched_reason = reason
            else:
                result.skipped_reason = reason
                return result

        if artist_cache_key:
            artist_alias_cache[artist_cache_key] = None
        proposed_fields = build_changed_fields(
            current_title=current_title,
            current_artist=current_artist,
            current_album_artist=current_album_artist,
            recording=recording,
            region=region,
            current_album=current_album,
        )
        qobuz_album_id = _first_tag(tags, "qobuzalbumid", "qobuz_album_id")
        if "artist" in proposed_fields and "albumartist" not in proposed_fields and qobuz_album_id and current_album_artist:
            qobuz_main_artists = fetch_qobuz_album_main_artists(qobuz_album_id, region)
            proposed_artist = proposed_fields["artist"][1]
            if (
                qobuz_main_artists
                and _norm_text(qobuz_main_artists) == _norm_text(proposed_artist)
                and _norm_text(current_album_artist) != _norm_text(qobuz_main_artists)
            ):
                proposed_fields["albumartist"] = (current_album_artist, _norm_text(qobuz_main_artists))

        collaborator_artist = musicbrainz_collaborator_artist_replacement(
            current_artist,
            current_album_artist,
            recording,
            region,
        )
        high_confidence_collaborator_only = (
            bool(collaborator_artist)
            and set(proposed_fields.keys()).issubset({"artist", "albumartist"})
            and proposed_fields.get("artist") == (current_artist, collaborator_artist)
        )
        if high_confidence_collaborator_only:
            result.matched_reason = f"{reason}+collaborator"

        if proposed_fields and ai_metadata_enabled() and not high_confidence_collaborator_only:
            try:
                proposed_fields = filter_changed_fields_with_ai(
                    {
                        "title": current_title,
                        "artist": current_artist,
                        "albumartist": current_album_artist,
                        "album": current_album,
                        "isrc": isrc,
                        "region": region,
                    },
                    proposed_fields,
                    context={
                        "file": str(file_path.name),
                        "matched_reason": reason,
                        "recording_id": recording.recording_id,
                    },
                )
                result.matched_reason = f"{reason}+ai"
            except Exception as exc:
                result.matched_reason = f"{reason}+ai_failed:{type(exc).__name__}"
        result.changed_fields.update(proposed_fields)
        if artist_cache_key and "artist" in result.changed_fields:
            artist_alias_cache[artist_cache_key] = result.changed_fields["artist"][1]

        if not result.changed_fields:
            result.skipped_reason = "no_better_musicbrainz_value"
            return result

        result.changed = True
        if not dry_run:
            for key, (_, new_value) in result.changed_fields.items():
                _set_easy_tag(easy, key, new_value)
            _save_easy_tags(easy, file_path, result.changed_fields)
        return result
    except Exception as exc:
        result.failed = True
        result.error = str(exc)
        return result


def _album_context_key(file_path: Path, tags: dict, region: str) -> tuple[str, str] | None:
    album_id = _first_tag(tags, "qobuzalbumid", "qobuz_album_id")
    if album_id:
        return (region, f"qobuz:{album_id}")
    album = _first_tag(tags, "album")
    if album:
        return (region, f"path:{file_path.parent.resolve()}:{_norm_text(album)}")
    return None


def _apply_changed_fields_to_result(
    result: QobuzMetadataMappingResult,
    easy,
    file_path: Path,
    changed_fields: dict[str, tuple[str | None, str]],
    dry_run: bool,
) -> QobuzMetadataMappingResult:
    if not changed_fields:
        return result
    result.changed_fields.update(changed_fields)
    result.changed = True
    result.skipped_reason = None
    if not dry_run:
        for key, (_, new_value) in changed_fields.items():
            _set_easy_tag(easy, key, new_value)
        _save_easy_tags(easy, file_path, changed_fields)
    return result


def _result_field_value(result: QobuzMetadataMappingResult | None, field: str) -> str | None:
    if result and field in result.changed_fields:
        return result.changed_fields[field][1]
    return None




def _result_or_tag_value(result: QobuzMetadataMappingResult | None, tags: dict, field: str, *keys: str) -> str | None:
    if result and field in result.changed_fields:
        return result.changed_fields[field][1]
    return _first_tag(tags, *keys)


def _native_candidate(values: Iterable[str | None], region: str) -> str | None:
    counts: dict[str, int] = {}
    originals: dict[str, str] = {}
    for value in values:
        text = _norm_text(value)
        if not text or is_latin_only_text(text) or _target_native_count(text, region) <= 0:
            continue
        key = text.casefold()
        counts[key] = counts.get(key, 0) + 1
        originals.setdefault(key, text)
    if not counts:
        return None
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    if len(ordered) > 1 and ordered[0][1] == ordered[1][1] and ordered[0][0] != ordered[1][0]:
        return None
    return originals[ordered[0][0]]


def apply_ai_album_group_mapping_to_results(
    files: Iterable[str | Path],
    results: list[QobuzMetadataMappingResult],
    dry_run: bool = False,
    require_qobuz_marker: bool = False,
) -> list[QobuzMetadataMappingResult]:
    """Propagate native album titles inside Qobuz album groups, using AI as fallback.

    MusicBrainz often returns native track/artist information for Japanese/Korean/Chinese
    recordings but leaves release title empty. Without this pass, romanized Qobuz album
    directories such as Spitz/Hachimitsu remain unchanged. This pass first reuses any
    native album title found in the group; if none exists, it asks AI to propose one from
    the album/track evidence and applies it only when validation is conservative.
    """
    file_paths = [Path(p) for p in files]
    result_by_path = {Path(item.file): item for item in results}
    snapshots: dict[Path, tuple[dict, object | None, str, tuple[str, str] | None]] = {}
    groups: dict[tuple[str, str], list[Path]] = {}

    for file_path in file_paths:
        try:
            tags, easy, _ = _collect_tags(file_path)
        except Exception:
            continue
        if not easy:
            continue
        if require_qobuz_marker and not has_qobuz_marker(tags):
            continue
        region = derive_target_region_from_isrc(extract_isrc(tags))
        if not region:
            continue
        key = _album_context_key(file_path, tags, region)
        snapshots[file_path] = (tags, easy, region, key)
        if key:
            groups.setdefault(key, []).append(file_path)

    for key, group_files in sorted(groups.items(), key=lambda item: str(item[0])):
        first = sorted(group_files)[0]
        first_tags, _, region, _ = snapshots[first]
        first_result = result_by_path.get(first)
        current_album = _result_or_tag_value(first_result, first_tags, "album", "album")
        album_values_for_group = [
            _result_or_tag_value(result_by_path.get(path), snapshots[path][0], "album", "album")
            for path in sorted(group_files)
            if path in snapshots
        ]
        native_group_album = _native_candidate(album_values_for_group, region)
        current_album_norm = _norm_text(current_album)
        if native_group_album:
            current_album_norm = _norm_text(native_group_album)
        if not current_album_norm or (not native_group_album and not is_latin_only_text(current_album_norm)):
            continue

        album_values: list[str | None] = []
        track_titles: list[str] = []
        isrcs: list[str] = []
        for file_path in sorted(group_files):
            tags, _, _, _ = snapshots[file_path]
            result = result_by_path.get(file_path)
            album_values.append(_result_or_tag_value(result, tags, "album", "album"))
            title = _result_or_tag_value(result, tags, "title", "title", "\xa9nam")
            if title:
                track_titles.append(title)
            isrc = extract_isrc(tags)
            if isrc and isrc not in isrcs:
                isrcs.append(isrc)

        candidate_album = native_group_album or _native_candidate(album_values, region)
        if not candidate_album:
            native_title_values = [title for title in track_titles if _target_native_count(title, region) > 0]
            unique_native_titles = []
            seen_native_titles = set()
            for title in native_title_values:
                key_title = _norm_text(title).casefold()
                if key_title and key_title not in seen_native_titles:
                    seen_native_titles.add(key_title)
                    unique_native_titles.append(_norm_text(title))
            if len(group_files) == 1 and len(unique_native_titles) == 1 and _looks_same_romanized_identity(current_album_norm, unique_native_titles[0]):
                candidate_album = unique_native_titles[0]
        release_candidates: list[str] = []
        if not candidate_album:
            artist_for_candidates = _result_or_tag_value(first_result, first_tags, "albumartist", "albumartist", "album_artist", "aART") or _result_or_tag_value(first_result, first_tags, "artist", "artist", "\xa9ART")
            release_candidates = fetch_musicbrainz_release_candidates_for_artist(artist_for_candidates, limit=120)
            candidate_album = _album_candidate_from_release_titles(current_album_norm, release_candidates, region)
        if not candidate_album and ai_metadata_enabled():
            qobuz_album_id = key[1].removeprefix("qobuz:") if key[1].startswith("qobuz:") else ""
            current = {
                "title": track_titles[0] if track_titles else None,
                "artist": _result_or_tag_value(first_result, first_tags, "artist", "artist", "\xa9ART"),
                "albumartist": _result_or_tag_value(first_result, first_tags, "albumartist", "albumartist", "album_artist", "aART"),
                "album": current_album_norm,
                "isrc": isrcs[0] if isrcs else None,
                "region": region,
            }
            context = {
                "region": region,
                "qobuz_album_id": qobuz_album_id,
                "album_group_key": key[1],
                "isrcs": ", ".join(isrcs[:20]),
                "file_count": str(len(group_files)),
                "release_candidates": release_candidates,
            }
            try:
                ai_changes = ai_album_metadata_decision(current, track_titles, context=context)
                if "album" in ai_changes:
                    candidate_album = ai_changes["album"][1]
            except Exception:
                candidate_album = None

        release_tracks: list[MusicBrainzReleaseTrack] = []
        group_needs_titles = False
        for file_path in sorted(group_files):
            tags, _, _, _ = snapshots[file_path]
            title = _first_tag(tags, "title", "\xa9nam")
            if _target_native_count(title, region) <= 0:
                group_needs_titles = True
                break
        if group_needs_titles:
            artist_for_tracks = _result_or_tag_value(first_result, first_tags, "albumartist", "albumartist", "album_artist", "aART") or _result_or_tag_value(first_result, first_tags, "artist", "artist", "\xa9ART")
            for album_query in [candidate_album, current_album_norm]:
                if not album_query:
                    continue
                try:
                    release_tracks = fetch_musicbrainz_release_tracks_for_album(
                        artist_for_tracks,
                        album_query,
                        expected_track_count=len(group_files),
                    )
                except Exception:
                    release_tracks = []
                if release_tracks:
                    break

        for file_path in sorted(group_files):
            result = result_by_path.get(file_path)
            if not result or result.failed:
                continue
            tags, easy, file_region, _ = snapshots[file_path]
            current_file_album = _first_tag(tags, "album")
            changed_fields: dict[str, tuple[str | None, str]] = {}
            if candidate_album and should_apply_musicbrainz_value("album", current_file_album, candidate_album, file_region):
                changed_fields["album"] = (current_file_album, candidate_album)
            if release_tracks:
                release_track, release_reason = choose_musicbrainz_release_track(
                    release_tracks,
                    track_number=_int_tag_value(_first_tag(tags, "tracknumber", "track")),
                    disc_number=_int_tag_value(_first_tag(tags, "discnumber", "disc")),
                )
                if release_track:
                    current_title = _first_tag(tags, "title", "\xa9nam")
                    current_artist = _first_tag(tags, "artist", "\xa9ART")
                    current_album_artist = _first_tag(tags, "albumartist", "album_artist", "aART")
                    track_fields = build_changed_fields(
                        current_title=current_title,
                        current_artist=current_artist,
                        current_album_artist=current_album_artist,
                        current_album=current_file_album,
                        recording=MusicBrainzRecording(
                            title=release_track.title,
                            artist=release_track.artist,
                            artist_sort=release_track.artist_sort,
                            album=candidate_album or current_album_norm,
                            length_ms=release_track.length_ms,
                            recording_id=release_track.release_id,
                        ),
                        region=file_region,
                    )
                    changed_fields.update(track_fields)
                    result.matched_reason = result.matched_reason or release_reason
            if changed_fields:
                result.matched_reason = result.matched_reason or "album_group_native_title"
                _apply_changed_fields_to_result(
                    result,
                    easy,
                    file_path,
                    changed_fields,
                    dry_run,
                )
    return results

def apply_album_context_mapping_to_results(
    files: Iterable[str | Path],
    results: list[QobuzMetadataMappingResult],
    dry_run: bool = False,
    require_qobuz_marker: bool = False,
) -> list[QobuzMetadataMappingResult]:
    file_paths = [Path(p) for p in files]
    result_by_path = {Path(item.file): item for item in results}
    contexts: dict[tuple[str, str], str] = {}
    snapshots: dict[Path, tuple[dict, object | None, str, tuple[str, str] | None]] = {}

    for file_path in file_paths:
        try:
            tags, easy, _ = _collect_tags(file_path)
        except Exception:
            continue
        if not easy:
            continue
        if require_qobuz_marker and not has_qobuz_marker(tags):
            continue
        region = derive_target_region_from_isrc(extract_isrc(tags))
        if not region:
            continue
        key = _album_context_key(file_path, tags, region)
        snapshots[file_path] = (tags, easy, region, key)
        if not key:
            continue
        result = result_by_path.get(file_path)
        candidates = [
            _result_field_value(result, "albumartist"),
            _first_tag(tags, "albumartist", "album_artist", "aART"),
        ]
        raw_album_artist = _first_tag(tags, "albumartist", "album_artist", "aART")
        raw_artist = _first_tag(tags, "artist", "\xa9ART")
        if raw_artist and raw_album_artist and _norm_text(raw_artist) == _norm_text(raw_album_artist):
            candidates.append(_result_field_value(result, "artist"))
            candidates.append(raw_artist)
        for candidate in candidates:
            candidate = _norm_text(candidate)
            if candidate and _target_native_count(candidate, region) > 0:
                contexts.setdefault(key, candidate)
                break

    for result in results:
        if result.failed or result.changed:
            continue
        file_path = Path(result.file)
        snapshot = snapshots.get(file_path)
        if not snapshot:
            continue
        tags, easy, region, key = snapshot
        native_album_artist = contexts.get(key) if key else None
        if not native_album_artist:
            continue
        current_artist = _first_tag(tags, "artist", "\xa9ART")
        current_album_artist = _first_tag(tags, "albumartist", "album_artist", "aART")
        changed_fields = build_album_context_changed_fields(
            current_artist=current_artist,
            current_album_artist=current_album_artist,
            native_album_artist=native_album_artist,
            region=region,
        )
        if changed_fields:
            result.matched_reason = result.matched_reason or "album_context_native_artist"
            _apply_changed_fields_to_result(result, easy, file_path, changed_fields, dry_run)
    return results


def iter_audio_files(root: str | Path) -> list[Path]:
    base = Path(root)
    if not base.exists():
        return []
    return sorted(p for p in base.rglob("*") if p.is_file() and p.suffix.lower() in AUDIO_EXTS)


def apply_musicbrainz_mapping_to_files(
    files: Iterable[str | Path],
    dry_run: bool = False,
    sleep_seconds: float = 1.05,
    require_qobuz_marker: bool = False,
) -> list[QobuzMetadataMappingResult]:
    results: list[QobuzMetadataMappingResult] = []
    cache: dict[str, list[MusicBrainzRecording]] = {}
    artist_alias_cache: dict[tuple[str, str], str | None] = {}
    last_fetch_at = 0.0

    def cached_fetch(isrc: str) -> list[MusicBrainzRecording]:
        nonlocal last_fetch_at
        if isrc in cache:
            return cache[isrc]
        cached_recordings = load_musicbrainz_recordings_from_cache(isrc)
        if cached_recordings is not None:
            cache[isrc] = cached_recordings
            return cached_recordings
        elapsed = time.monotonic() - last_fetch_at
        if last_fetch_at and elapsed < sleep_seconds:
            time.sleep(sleep_seconds - elapsed)
        recordings = enrich_recordings_with_search(isrc, fetch_musicbrainz_recordings(isrc))
        cache[isrc] = recordings
        store_musicbrainz_recordings_in_cache(isrc, recordings)
        last_fetch_at = time.monotonic()
        return recordings

    file_list = list(files)
    for file_path in file_list:
        results.append(apply_musicbrainz_mapping_to_file(
            file_path,
            fetcher=cached_fetch,
            cache=cache,
            dry_run=dry_run,
            require_qobuz_marker=require_qobuz_marker,
            artist_alias_cache=artist_alias_cache,
        ))
    results = apply_album_context_mapping_to_results(
        file_list,
        results,
        dry_run=dry_run,
        require_qobuz_marker=require_qobuz_marker,
    )
    return apply_ai_album_group_mapping_to_results(
        file_list,
        results,
        dry_run=dry_run,
        require_qobuz_marker=require_qobuz_marker,
    )



def build_qobuz_mapping_summary(results: Iterable[QobuzMetadataMappingResult]) -> str:
    items = list(results or [])
    changed = sum(1 for item in items if item.changed and not item.failed)
    failed = sum(1 for item in items if item.failed)
    skipped = max(0, len(items) - changed - failed)
    return f"元数据优化：已修改 {changed}，跳过 {skipped}，失败 {failed}"


def format_qobuz_mapping_detail(results: Iterable[QobuzMetadataMappingResult], limit: int = 8) -> str:
    lines: list[str] = []
    for item in list(results or [])[:limit]:
        if item.failed:
            fields = ""
            if item.changed_fields:
                fields = "；" + "、".join(f"{k}: {old or '空'} → {new}" for k, (old, new) in item.changed_fields.items())
            lines.append(f"❌ {item.file.name}：{item.error or '未知错误'}{fields}")
        elif item.changed_fields:
            fields = "、".join(f"{k}: {old or '空'} → {new}" for k, (old, new) in item.changed_fields.items())
            lines.append(f"✅ {item.file.name}：{fields}")
    return "\n".join(lines)
