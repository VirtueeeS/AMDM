from __future__ import annotations

import asyncio
import re
from pathlib import Path
from urllib.parse import urlparse
import shutil


from mutagen import File as MutagenFile

from src.lyrics_fallback import fetch_fallback_lyrics_any, match_track_metadata
from extras.telegram_bot.src.qobuz_metadata_mapping import (
    extract_isrc,
    apply_musicbrainz_mapping_to_files,
    build_qobuz_mapping_summary,
)

ALBUM_TAGS = {
    "album",
    "albumartist",
    "date",
    "releasedate",
    "originaldate",
    "barcode",
    "upc",
    "label",
    "totaltracks",
    "tracktotal",
    "totaldiscs",
    "disctotal",
}
AUDIO_SUFFIXES = {".flac", ".m4a", ".mp3", ".ogg", ".opus", ".wav", ".aac"}
LYRIC_SUFFIXES = (".lrc", ".txt")
TIMED_LINE_RE = re.compile(r"^\s*\[\d{1,2}:\d{2}(?:[.:]\d{1,3})?\]")
LRC_TIMESTAMP_RE = re.compile(r"\[[^\]]*\]")


def postprocess_downloaded_audio(
    audio_files: list[Path],
    task_dir: Path,
    source_url: str | None = None,
    require_qobuz_marker: bool = False,
) -> dict[str, object]:
    files = [Path(item) for item in audio_files if Path(item).exists()]
    if not files:
        return {
            "summary": "元数据优化：未找到音频文件",
            "files": [],
            "mapping_results": [],
            "metadata_summary": "元数据优化：未找到音频文件",
            "qq_updated": 0,
            "qq_skipped": 0,
            "qq_moved": 0,
            "cohesion_changed": 0,
            "embedded": 0,
            "preserved": 0,
            "removed": 0,
            "fetched": 0,
        }

    try:
        mapping_results = apply_musicbrainz_mapping_to_files(files, require_qobuz_marker=require_qobuz_marker)
        metadata_summary = build_qobuz_mapping_summary(mapping_results)
    except Exception as exc:
        mapping_results = []
        metadata_summary = f"元数据优化：MusicBrainz 修正跳过（{type(exc).__name__}）"

    qq_updated, qq_skipped, qq_moved, files = asyncio.run(apply_qq_unification(files, task_dir))
    cohesion_changed = apply_album_cohesion(files, source_url)
    embedded, preserved, removed, fetched = asyncio.run(ensure_embedded_lyrics(files, task_dir))
    summary = (
        f"{metadata_summary}；QQ 曲目统一：更新 {qq_updated}，跳过 {qq_skipped}；"
        f"QQ 目录统一：移动 {qq_moved}；专辑归并字段：已统一 {cohesion_changed}；"
        f"歌词：内嵌 {embedded}，保留已有 {preserved}，联网补抓 {fetched}，清理外置 {removed}"
    )
    return {
        "summary": summary,
        "files": files,
        "mapping_results": mapping_results,
        "metadata_summary": metadata_summary,
        "qq_updated": qq_updated,
        "qq_skipped": qq_skipped,
        "qq_moved": qq_moved,
        "cohesion_changed": cohesion_changed,
        "embedded": embedded,
        "preserved": preserved,
        "removed": removed,
        "fetched": fetched,
    }


def postprocess_deezer_files(audio_files: list[Path], task_dir: Path, source_url: str | None = None) -> str:
    return str(postprocess_downloaded_audio(audio_files, task_dir, source_url, require_qobuz_marker=False)["summary"])


def apply_album_cohesion(files: list[Path], source_url: str | None = None) -> int:
    groups: dict[tuple[str, str], list[Path]] = {}
    collection_url = _is_collection_url(source_url)
    for path in files:
        tags = _read_tags(path)
        if not tags:
            continue
        if collection_url:
            album = _first(tags.get("album")) or path.parent.name
            albumartist = _first(tags.get("albumartist")) or _first(tags.get("album_artist")) or _first(tags.get("artist")) or ""
            key = (album.casefold(), albumartist.casefold())
        else:
            key = ("deezer_request_album", str(Path(path).parent))
        groups.setdefault(key, []).append(path)

    changed = 0
    for group_files in groups.values():
        if len(group_files) < 2:
            continue
        canonical = _canonical_album_tags(group_files)
        if not canonical:
            continue
        totaltracks = str(len(group_files))
        canonical.setdefault("totaltracks", [totaltracks])
        canonical.setdefault("tracktotal", [totaltracks])
        for path in group_files:
            if _write_easy_tags(path, canonical):
                changed += 1
    return changed


def embed_and_remove_sidecar_lyrics(files: list[Path], task_dir: Path) -> tuple[int, int, int]:
    embedded = 0
    preserved = 0
    removed_paths: set[Path] = set()
    task_dir = Path(task_dir).resolve()

    for audio in files:
        audio = Path(audio)
        sidecar = _find_sidecar_lyrics(audio, task_dir)
        if _has_embedded_lyrics(audio):
            preserved += 1
            if sidecar:
                removed_paths.add(sidecar)
            continue
        if not sidecar:
            continue
        lyric_text = _read_text(sidecar)
        if lyric_text and _write_lyrics(audio, lyric_text):
            embedded += 1
        removed_paths.add(sidecar)

    removed = 0
    for path in removed_paths:
        try:
            resolved = path.resolve()
            if resolved.exists() and resolved.is_file() and resolved.is_relative_to(task_dir):
                resolved.unlink()
                removed += 1
        except Exception:
            pass
    return embedded, preserved, removed


async def apply_qq_unification(files: list[Path], task_dir: Path) -> tuple[int, int, int, list[Path]]:
    contexts: list[dict[str, object]] = []
    for audio in files:
        title, artist, album, duration_ms = _audio_lyric_context(audio)
        contexts.append({
            'path': Path(audio),
            'title': title,
            'artist': artist,
            'album': album,
            'duration_ms': duration_ms,
        })

    updated = 0
    skipped = 0
    for item in contexts:
        path = Path(item['path'])
        title = item.get('title')
        artist = item.get('artist')
        if not title or not artist:
            skipped += 1
            continue
        try:
            match = await match_track_metadata(str(title), str(artist), str(item.get('album') or ''), item.get('duration_ms') if isinstance(item.get('duration_ms'), int) else None)
        except Exception:
            skipped += 1
            continue
        item['match'] = match
        if not match:
            skipped += 1
            continue
        updates = _build_qq_tag_updates(path, match)
        if not updates:
            skipped += 1
            continue
        if _write_easy_tags(path, updates):
            updated += 1
        else:
            skipped += 1

    moved = _apply_qq_directory_unification(contexts, task_dir)
    refreshed = sorted(
        {Path(item['path']) for item in contexts if Path(item['path']).exists() and Path(item['path']).suffix.lower() in AUDIO_SUFFIXES},
        key=lambda item: item.as_posix().lower(),
    )
    return updated, skipped, moved, refreshed


async def ensure_embedded_lyrics(files: list[Path], task_dir: Path) -> tuple[int, int, int, int]:
    embedded, preserved, removed = embed_and_remove_sidecar_lyrics(files, task_dir)
    fetched = 0
    for audio in files:
        audio = Path(audio)
        if _has_embedded_lyrics(audio):
            continue
        if _should_skip_fallback_lyrics(audio):
            continue
        title, artist, album, duration_ms = _audio_lyric_context(audio)
        if not title or not artist:
            continue
        try:
            isrc = extract_isrc(_read_tags(audio))
            lyric_text, _source = await fetch_fallback_lyrics_any(isrc, title, artist, album, duration_ms)
        except Exception:
            continue
        if lyric_text and _write_lyrics(audio, lyric_text):
            fetched += 1
    return embedded, preserved, removed, fetched


def _is_collection_url(source_url: str | None) -> bool:
    if not source_url:
        return False
    try:
        parts = {part.lower() for part in urlparse(source_url).path.split("/") if part}
    except Exception:
        return False
    return bool(parts & {"artist", "playlist"})


def _canonical_album_tags(files: list[Path]) -> dict[str, list[str]]:
    values: dict[str, list[str]] = {}
    for path in files:
        tags = _read_tags(path)
        for key in ALBUM_TAGS:
            value = _first(tags.get(key)) if tags else None
            if value and key not in values:
                values[key] = [value]
    return values


def _find_sidecar_lyrics(audio: Path, task_dir: Path) -> Path | None:
    candidates: list[Path] = []
    for suffix in LYRIC_SUFFIXES:
        candidates.append(audio.with_suffix(suffix))
    candidates.extend(audio.parent.glob(f"{audio.stem}*.lrc"))
    candidates.extend(audio.parent.glob(f"{audio.stem}*.txt"))
    try:
        relative = audio.resolve().relative_to(task_dir)
        candidates.extend((task_dir / relative.with_suffix(suffix)) for suffix in LYRIC_SUFFIXES)
    except ValueError:
        pass
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
            if resolved.exists() and resolved.is_file() and resolved.is_relative_to(task_dir):
                return resolved
        except Exception:
            continue
    return None


def _read_tags(path: Path) -> dict:
    try:
        media = MutagenFile(str(path), easy=True)
        return dict(media or {})
    except Exception:
        return {}


def _write_lyrics(path: Path, lyric_text: str) -> bool:
    text = lyric_text.strip()
    if not text:
        return False
    plain = _plain_lyrics(text)
    updates = {"LYRICS": [plain or text]}
    if _looks_timed_lyrics(text):
        updates["SYNCEDLYRICS"] = [text]
    else:
        updates["UNSYNCEDLYRICS"] = [text]
    return _write_native_tags(path, updates)


def _write_easy_tags(path: Path, updates: dict[str, list[str]]) -> bool:
    try:
        media = MutagenFile(str(path), easy=True)
        if media is None:
            return False
        changed = False
        for key, value in updates.items():
            if not value:
                continue
            current = media.get(key)
            if current != value:
                media[key] = value
                changed = True
        if changed:
            media.save()
        return changed
    except Exception:
        return False


def _write_native_tags(path: Path, updates: dict[str, list[str]]) -> bool:
    try:
        media = MutagenFile(str(path))
        if media is None:
            return False
        if getattr(media, "tags", None) is None and hasattr(media, "add_tags"):
            media.add_tags()
        changed = False
        for key, value in updates.items():
            if not value:
                continue
            current = media.get(key)
            if current != value:
                media[key] = value
                changed = True
        if changed:
            media.save()
        return changed
    except Exception:
        return False


def _has_embedded_lyrics(path: Path) -> bool:
    try:
        media = MutagenFile(str(path))
        if not media:
            return False
        keys = {str(key).casefold() for key in media.keys()}
        return bool(keys & {"lyrics", "unsyncedlyrics", "syncedlyrics"})
    except Exception:
        return False


def _looks_timed_lyrics(text: str) -> bool:
    return any(TIMED_LINE_RE.match(line) for line in text.splitlines()[:20])


def _plain_lyrics(text: str) -> str:
    lines = []
    for line in text.splitlines():
        stripped = LRC_TIMESTAMP_RE.sub("", line).strip()
        if stripped:
            lines.append(stripped)
    return "\n".join(lines)


def _read_text(path: Path) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "shift_jis", "cp949"):
        try:
            return path.read_text(encoding=encoding).strip()
        except UnicodeDecodeError:
            continue
        except Exception:
            return ""
    return ""


def _build_qq_tag_updates(path: Path, match: dict[str, str]) -> dict[str, list[str]]:
    tags = _read_tags(path)
    updates: dict[str, list[str]] = {}
    title = _first(tags.get('title'))
    artist = _first(tags.get('artist'))
    album = _first(tags.get('album'))
    matched_title = _first(match.get('title'))
    matched_artist = _first(match.get('artist'))
    matched_album = _first(match.get('album'))
    if matched_title and matched_title != title:
        updates['title'] = [matched_title]
    if matched_artist and matched_artist != artist:
        updates['artist'] = [matched_artist]
    if matched_album and matched_album != album:
        updates['album'] = [matched_album]
    return updates


def _apply_qq_directory_unification(contexts: list[dict[str, object]], task_dir: Path) -> int:
    groups: dict[Path, list[dict[str, object]]] = {}
    for item in contexts:
        path = Path(item['path'])
        groups.setdefault(path.parent, []).append(item)

    moved = 0
    for source_parent, items in groups.items():
        matches = [item.get('match') for item in items if item.get('match')]
        if not matches:
            continue
        target_artist = _single_value([_first(match.get('artist')) for match in matches])
        target_album = _single_value([_first(match.get('album')) for match in matches])
        if not target_artist:
            continue
        for item in items:
            path = Path(item['path'])
            match = item.get('match')
            if not path.exists() or not match:
                continue
            destination = _qq_directory_destination(path, task_dir, target_artist, target_album, _first(match.get('title')))
            if not destination or destination == path:
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                continue
            shutil.move(str(path), str(destination))
            item['path'] = destination
            moved += 1
        _move_directory_sidecars(source_parent, task_dir, target_artist, target_album)
    return moved



def _qq_directory_destination(path: Path, task_dir: Path, artist: str | None, album: str | None, title: str | None) -> Path | None:
    artist_name = _safe_dir_name(artist)
    if not artist_name:
        return None
    current_parent = path.parent
    album_name = _safe_dir_name(album) or _safe_dir_name(current_parent.name)
    if not album_name:
        return None
    filename = _qq_target_filename(path, title)
    return task_dir / artist_name / album_name / filename



def _qq_target_filename(path: Path, title: str | None) -> str:
    matched_title = _safe_dir_name(title) or path.stem
    prefix_match = re.match(r'^(\d+(?:[.-]\d+)?\s*-\s*)', path.stem)
    prefix = prefix_match.group(1) if prefix_match else ''
    return f"{prefix}{matched_title}{path.suffix}"



def _move_directory_sidecars(source_parent: Path, task_dir: Path, artist: str | None, album: str | None):
    artist_name = _safe_dir_name(artist)
    album_name = _safe_dir_name(album) or _safe_dir_name(source_parent.name)
    if not artist_name or not album_name or not source_parent.exists():
        return
    target_parent = task_dir / artist_name / album_name
    target_parent.mkdir(parents=True, exist_ok=True)
    for item in source_parent.iterdir():
        if not item.is_file() or item.suffix.lower() not in {'.jpg', '.jpeg', '.png', '.webp', '.txt'}:
            continue
        target = target_parent / item.name
        if target.exists():
            continue
        shutil.move(str(item), str(target))



def _safe_dir_name(value: str | None) -> str | None:
    text = _first(value)
    if not text:
        return None
    text = re.sub(r'[\\/:*?"<>|]+', '_', text)
    text = re.sub(r'\s+', ' ', text).strip(' .')
    return text or None



def _single_value(values: list[str | None]) -> str | None:
    normalized = [item for item in (_first(v) for v in values) if item]
    if not normalized:
        return None
    head = normalized[0]
    if all(item == head for item in normalized):
        return head
    return None



def _audio_lyric_context(path: Path) -> tuple[str | None, str | None, str | None, int | None]:
    try:
        easy = MutagenFile(str(path), easy=True)
        raw = MutagenFile(str(path))
    except Exception:
        return None, None, None, None
    title = _first((easy or {}).get('title')) if easy else None
    artist = _first((easy or {}).get('artist')) if easy else None
    album = _first((easy or {}).get('album')) if easy else None
    duration_ms = None
    info = getattr(raw or easy, 'info', None)
    if info and getattr(info, 'length', None) is not None:
        duration_ms = int(float(info.length) * 1000)
    return title, artist, album, duration_ms


def _should_skip_fallback_lyrics(path: Path) -> bool:
    title, artist, album, _duration_ms = _audio_lyric_context(path)
    hay = ' '.join(x for x in [title, artist, album, path.name] if x).casefold()
    skip_markers = (
        'instrumental', 'inst.', ' inst ', 'karaoke', 'off vocal', 'backing track',
        '纯音乐', '伴奏', '演奏版', 'inst', 'music box', 'original soundtrack', 'ost', 'bgm'
    )
    return any(marker in hay for marker in skip_markers)


def _first(values) -> str | None:
    if isinstance(values, (list, tuple)):
        return str(values[0]).strip() if values and values[0] is not None else None
    if values is None:
        return None
    return str(values).strip() or None
