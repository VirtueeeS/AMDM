from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional
import unicodedata

try:
    from extras.telegram_bot.src.ai_metadata_decider import ai_metadata_enabled, filter_changed_fields_with_ai
except Exception:  # keep core downloader usable without telegram extras
    def ai_metadata_enabled() -> bool:
        return False

    def filter_changed_fields_with_ai(current, changed_fields, context=None):
        return dict(changed_fields)


@dataclass
class ResolvedMetadata:
    storefront: str
    strategy: str
    track_match: str
    song: Any
    album: Any
    field_values: dict[str, str] = field(default_factory=dict)
    field_sources: dict[str, str] = field(default_factory=dict)
    field_reasons: dict[str, str] = field(default_factory=dict)


def _song_attr(song: Any, name: str, default=None):
    return getattr(getattr(song, 'attributes', None), name, default)


def _album_root(album: Any):
    data = getattr(album, 'data', None)
    if data:
        return data[0]
    return None


def _album_attr(album: Any, name: str, default=None):
    root = _album_root(album)
    return getattr(getattr(root, 'attributes', None), name, default)


def _song_album_id(song: Any):
    try:
        return song.relationships.albums.data[0].id
    except Exception:
        return None


def _song_album_upc(song: Any):
    try:
        return song.relationships.albums.data[0].attributes.upc
    except Exception:
        return None


def _album_tracks(album: Any) -> list[Any]:
    try:
        return list(album.data[0].relationships.tracks.data or [])
    except Exception:
        return []


def _find_track_match(source_song: Any, target_album: Any, duration_tolerance_ms: int = 2000) -> tuple[Optional[Any], Optional[str]]:
    tracks = _album_tracks(target_album)
    if not tracks:
        return None, None

    source_song_id = getattr(source_song, 'id', None)
    if source_song_id:
        for track in tracks:
            if getattr(track, 'id', None) == source_song_id:
                return track, 'song_id'

    source_isrc = _song_attr(source_song, 'isrc')
    if source_isrc:
        for track in tracks:
            if _song_attr(track, 'isrc') == source_isrc:
                return track, 'isrc'

    source_disc = _song_attr(source_song, 'discNumber')
    source_track = _song_attr(source_song, 'trackNumber')
    if source_disc is not None and source_track is not None:
        for track in tracks:
            if _song_attr(track, 'discNumber') == source_disc and _song_attr(track, 'trackNumber') == source_track:
                return track, 'disc_track'

    source_duration = _song_attr(source_song, 'durationInMillis')
    if source_duration is not None:
        best_track = None
        best_diff = None
        for track in tracks:
            target_duration = _song_attr(track, 'durationInMillis')
            if target_duration is None:
                continue
            diff = abs(target_duration - source_duration)
            if diff <= duration_tolerance_ms and (best_diff is None or diff < best_diff):
                best_track = track
                best_diff = diff
        if best_track:
            return best_track, 'duration'

    return None, None


def _script_counts(text: str) -> dict[str, int]:
    counts = {'latin': 0, 'hiragana': 0, 'katakana': 0, 'han': 0, 'hangul': 0, 'other_letters': 0}
    for ch in text or '':
        if not ch.isalpha():
            continue
        code = ord(ch)
        name = unicodedata.name(ch, '')
        if ('LATIN' in name) or ('FULLWIDTH LATIN' in name):
            counts['latin'] += 1
        elif 0x3040 <= code <= 0x309F:
            counts['hiragana'] += 1
        elif 0x30A0 <= code <= 0x30FF or 0xFF66 <= code <= 0xFF9D:
            counts['katakana'] += 1
        elif 0x4E00 <= code <= 0x9FFF or 0x3400 <= code <= 0x4DBF:
            counts['han'] += 1
        elif 0xAC00 <= code <= 0xD7AF or 0x1100 <= code <= 0x11FF:
            counts['hangul'] += 1
        else:
            counts['other_letters'] += 1
    return counts


def _letters(counts: dict[str, int]) -> int:
    return sum(counts.values())


def _is_latin_name(text: str) -> bool:
    counts = _script_counts(text)
    total = _letters(counts)
    return total > 0 and counts['latin'] / total >= 0.75


def _is_katakana_transliteration_like(text: str) -> bool:
    counts = _script_counts(text)
    total = _letters(counts)
    if total == 0:
        return False
    return counts['katakana'] / total >= 0.55 and counts['han'] == 0 and counts['hangul'] == 0


def _has_native_cjk(text: str) -> bool:
    counts = _script_counts(text)
    return counts['hiragana'] + counts['han'] + counts['hangul'] > 0


def _norm_region(region: str) -> str:
    return (region or '').strip().upper()


def _get_title(song: Any) -> Optional[str]:
    return _song_attr(song, 'name')


def _get_artist(song: Any) -> Optional[str]:
    return _song_attr(song, 'artistName')


def _get_album_name(song: Any, album: Any) -> Optional[str]:
    return _album_attr(album, 'name') or _song_attr(song, 'albumName')


def _get_album_artist(song: Any, album: Any) -> Optional[str]:
    val = _album_attr(album, 'artistName')
    if val:
        return val
    try:
        return song.relationships.albums.data[0].attributes.artistName
    except Exception:
        return None


def _field_value(field_name: str, song: Any, album: Any) -> Optional[str]:
    if field_name == 'title':
        return _get_title(song)
    if field_name == 'artist':
        return _get_artist(song)
    if field_name == 'album':
        return _get_album_name(song, album)
    if field_name == 'album_artist':
        return _get_album_artist(song, album)
    return None


def _mode_for_field(cfg: Any, field_name: str) -> str:
    mapping = {
        'title': 'titleMode',
        'album': 'albumMode',
        'artist': 'artistMode',
        'album_artist': 'albumArtistMode',
    }
    return str(getattr(cfg, mapping[field_name], 'smart') or 'smart').lower().strip()


def _choose_smart_text(field_name: str, source_val: Optional[str], candidates: list[tuple[str, Optional[str]]]) -> tuple[Optional[str], str, str]:
    candidates = [(r, v) for r, v in candidates if v]
    source_val = source_val or (candidates[0][1] if candidates else None)
    if not candidates:
        return source_val, 'source', 'no_candidate'

    # Artist fields are conservative: avoid JP katakana names when a Latin reference exists.
    if field_name in ('artist', 'album_artist'):
        latin_refs = [(r, v) for r, v in candidates if _is_latin_name(v)]
        native_refs = [(r, v) for r, v in candidates if _has_native_cjk(v) and not _is_katakana_transliteration_like(v)]
        source_is_native = bool(source_val and _has_native_cjk(source_val) and not _is_katakana_transliteration_like(source_val))
        if source_is_native and not any(v == source_val for _, v in native_refs):
            native_refs.append(('source', source_val))
        jp_refs = [(r, v) for r, v in candidates if r == 'JP']
        jp_val = jp_refs[0][1] if jp_refs else None

        if native_refs:
            # For artists, prefer official native CJK names before falling back to
            # Latin references. This prevents Chinese artists from being mapped to
            # English names just because the JP candidate is a katakana transliteration.
            for preferred in ('CN', 'TW', 'HK', 'source', 'JP', 'KR'):
                for r, v in native_refs:
                    if r == preferred:
                        reason = 'native_source_artist' if r == 'source' else 'native_cjk_artist'
                        return v, r, reason
            return native_refs[0][1], native_refs[0][0], 'native_artist'

        if jp_val and _is_katakana_transliteration_like(jp_val) and latin_refs:
            # Prefer source if it is already Latin, otherwise a US/GB Latin reference, otherwise first Latin ref.
            if source_val and _is_latin_name(source_val):
                return source_val, 'source', 'avoid_jp_katakana_transliteration'
            for preferred in ('US', 'GB'):
                for r, v in latin_refs:
                    if r == preferred:
                        return v, r, 'latin_reference_over_jp_katakana'
            return latin_refs[0][1], latin_refs[0][0], 'latin_reference_over_jp_katakana'

        if source_val:
            return source_val, 'source', 'artist_uncertain_keep_source'
        return candidates[0][1], candidates[0][0], 'artist_fallback'

    # Title/album: prefer a non-Latin native CJK candidate, otherwise prefer source/fallback Latin.
    native_refs = [(r, v) for r, v in candidates if _has_native_cjk(v)]
    if native_refs:
        for preferred in ('JP', 'KR', 'TW', 'HK', 'CN'):
            for r, v in native_refs:
                if r == preferred:
                    return v, r, 'native_title_or_album'
        return native_refs[0][1], native_refs[0][0], 'native_title_or_album'

    if source_val:
        return source_val, 'source', 'no_better_candidate'
    return candidates[0][1], candidates[0][0], 'fallback_candidate'


def _choose_field(field_name: str, source_song: Any, source_album: Any, cfg: Any, candidates: list['ResolvedMetadata']) -> tuple[Optional[str], str, str]:
    source_val = _field_value(field_name, source_song, source_album)
    mode = _mode_for_field(cfg, field_name)
    candidate_values = [(c.storefront, _field_value(field_name, c.song, c.album)) for c in candidates]

    if mode in ('source', 'off', 'none'):
        return source_val, 'source', f'{mode}_mode'
    if mode in ('target', 'fixed'):
        for region, val in candidate_values:
            if val:
                return val, region, f'{mode}_mode'
        return source_val, 'source', f'{mode}_fallback_source'
    return _choose_smart_text(field_name, source_val, candidate_values)


AI_FIELD_MAP = {
    'title': 'title',
    'artist': 'artist',
    'album': 'album',
    'album_artist': 'albumartist',
}
AI_FIELD_REVERSE_MAP = {v: k for k, v in AI_FIELD_MAP.items()}


def apply_ai_metadata_filter(
    source_song: Any,
    source_album: Any,
    values: dict[str, str],
    sources: dict[str, str],
    reasons: dict[str, str],
    context: Optional[dict[str, str]] = None,
) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """Use AI as a conservative reviewer for AM cross-region metadata candidates.

    The deterministic mapper still generates every candidate. AI may only accept or
    reject those candidates; it cannot invent new metadata. Rejected fields are
    omitted so SongMetadata keeps the original source value for that field.
    """
    if not values or not ai_metadata_enabled():
        return values, sources, reasons

    current_by_field = {field: _field_value(field, source_song, source_album) for field in values}
    changed_for_ai: dict[str, tuple[str | None, str]] = {}
    for field, candidate in values.items():
        ai_field = AI_FIELD_MAP.get(field)
        if not ai_field or not candidate:
            continue
        current_value = current_by_field.get(field)
        if candidate != current_value:
            changed_for_ai[ai_field] = (current_value, candidate)

    if not changed_for_ai:
        return values, sources, reasons

    current_for_ai = {
        'title': _field_value('title', source_song, source_album),
        'artist': _field_value('artist', source_song, source_album),
        'album': _field_value('album', source_song, source_album),
        'albumartist': _field_value('album_artist', source_song, source_album),
        'isrc': _song_attr(source_song, 'isrc'),
    }
    try:
        accepted_ai = filter_changed_fields_with_ai(current_for_ai, changed_for_ai, context=context or {})
    except Exception as exc:
        failed_reasons = dict(reasons)
        for field in values:
            if field in current_by_field and values[field] != current_by_field.get(field):
                failed_reasons[field] = f"{reasons.get(field, '')}+ai_failed:{type(exc).__name__}".strip('+')
        return values, sources, failed_reasons

    filtered_values: dict[str, str] = {}
    filtered_sources: dict[str, str] = {}
    filtered_reasons: dict[str, str] = {}
    for field, candidate in values.items():
        ai_field = AI_FIELD_MAP.get(field)
        differs = candidate != current_by_field.get(field)
        if differs and ai_field in changed_for_ai:
            if ai_field not in accepted_ai:
                continue
            filtered_values[field] = candidate
            filtered_sources[field] = f"{sources.get(field, 'unknown')}+AI"
            filtered_reasons[field] = f"{reasons.get(field, '')}+ai".strip('+')
        else:
            filtered_values[field] = candidate
            filtered_sources[field] = sources.get(field, 'source')
            filtered_reasons[field] = reasons.get(field, 'unchanged')
    return filtered_values, filtered_sources, filtered_reasons


async def _resolve_one(api: Any, source_song: Any, source_album: Any, source_storefront: str, target_storefront: str,
                       target_language: str, duration_tolerance_ms: int = 2000) -> Optional[ResolvedMetadata]:
    target_storefront = target_storefront.strip().lower()
    source_storefront = source_storefront.strip().lower()
    source_song_id = getattr(source_song, 'id', None)

    if source_song_id and await api.song_exist(source_song_id, target_storefront):
        target_song = await api.get_song_info(source_song_id, target_storefront, target_language)
        if target_song:
            target_album_id = _song_album_id(target_song) or _song_album_id(source_song)
            if target_album_id:
                target_album = await api.get_album_info(target_album_id, target_storefront, target_language)
                if target_album:
                    return ResolvedMetadata(
                        storefront=_norm_region(target_storefront),
                        strategy='song_id',
                        track_match='song_id',
                        song=target_song,
                        album=target_album,
                    )

    target_album_id = None
    strategy = None
    source_album_id = _song_album_id(source_song) or getattr(_album_root(source_album), 'id', None)
    if source_album_id and await api.album_exist(source_album_id, target_storefront):
        target_album_id = source_album_id
        strategy = 'album_id'
    else:
        upc = _song_album_upc(source_song) or _album_attr(source_album, 'upc')
        if upc:
            target_album_resp = await api.get_album_by_upc(upc, target_storefront)
            if target_album_resp and target_album_resp.get('data'):
                target_album_id = target_album_resp['data'][0]['id']
                strategy = 'album_upc'

    if not target_album_id or not strategy:
        return None

    target_album = await api.get_album_info(target_album_id, target_storefront, target_language)
    if not target_album:
        return None
    target_track, match_reason = _find_track_match(source_song, target_album, duration_tolerance_ms=duration_tolerance_ms)
    if not target_track:
        return None
    return ResolvedMetadata(
        storefront=_norm_region(target_storefront),
        strategy=strategy,
        track_match=match_reason,
        song=target_track,
        album=target_album,
    )


async def resolve_display_metadata(
    api: Any,
    source_song: Any,
    source_album: Any,
    source_storefront: str,
    target_storefront: str,
    target_language: str,
    duration_tolerance_ms: int = 2000,
    mapping_cfg: Any = None,
    meta_override: str = 'auto',
    language_resolver=None,
) -> Optional[ResolvedMetadata]:
    if mapping_cfg is None:
        class _Compat:
            mode = 'fixed'
            targetStorefront = target_storefront
            targetLanguage = target_language
            candidateStorefronts = [target_storefront]
            fallbackStorefront = ''
            titleMode = 'target'
            albumMode = 'target'
            artistMode = 'target'
            albumArtistMode = 'target'
            overrideFields = ['title', 'artist', 'album', 'album_artist']
        mapping_cfg = _Compat()

    override = (meta_override or 'auto').strip().lower()
    if override in ('off', 'none', 'source'):
        return None

    source_region = _norm_region(source_storefront)
    mode = str(getattr(mapping_cfg, 'mode', 'fixed') or 'fixed').lower().strip()
    if override not in ('', 'auto'):
        mode = 'fixed'
        regions = [_norm_region(override)]
    elif mode == 'auto':
        regions = [_norm_region(r) for r in getattr(mapping_cfg, 'candidateStorefronts', [])]
        fallback = _norm_region(getattr(mapping_cfg, 'fallbackStorefront', ''))
        if fallback:
            regions.append(fallback)
    else:
        regions = [_norm_region(getattr(mapping_cfg, 'targetStorefront', target_storefront) or target_storefront)]

    deduped = []
    for r in regions:
        if r and r not in deduped:
            deduped.append(r)
    regions = deduped
    if not regions:
        return None

    candidates: list[ResolvedMetadata] = []
    for region in regions:
        if region == source_region:
            candidates.append(ResolvedMetadata(region, 'source', 'source', source_song, source_album))
            continue
        language = target_language
        if language_resolver:
            try:
                info = language_resolver(region.lower())
                language = info[0] if info and info[0] else target_language
            except Exception:
                language = target_language
        try:
            resolved = await _resolve_one(api, source_song, source_album, source_storefront, region, language, duration_tolerance_ms)
            if resolved:
                candidates.append(resolved)
        except Exception:
            continue

    if not candidates:
        return None

    fields = list(getattr(mapping_cfg, 'overrideFields', ['title', 'artist', 'album', 'album_artist']))
    if mode == 'fixed' and override in ('', 'auto'):
        # Preserve legacy fixed mode: configured fields use first target exactly.
        first = candidates[0]
        first.field_values = {f: _field_value(f, first.song, first.album) for f in fields if _field_value(f, first.song, first.album)}
        first.field_sources = {f: first.storefront for f in first.field_values}
        first.field_reasons = {f: 'legacy_fixed' for f in first.field_values}
        first.field_values, first.field_sources, first.field_reasons = apply_ai_metadata_filter(
            source_song,
            source_album,
            first.field_values,
            first.field_sources,
            first.field_reasons,
            context={
                'source_storefront': source_region,
                'candidate_storefronts': ','.join(regions),
                'mode': mode,
                'strategy': first.strategy,
            },
        )
        return first

    values = {}
    sources = {}
    reasons = {}
    for field_name in ('title', 'artist', 'album', 'album_artist'):
        if field_name not in fields:
            continue
        val, source, reason = _choose_field(field_name, source_song, source_album, mapping_cfg, candidates)
        if val:
            values[field_name] = val
            sources[field_name] = source
            reasons[field_name] = reason

    values, sources, reasons = apply_ai_metadata_filter(
        source_song,
        source_album,
        values,
        sources,
        reasons,
        context={
            'source_storefront': source_region,
            'candidate_storefronts': ','.join(regions),
            'mode': mode,
        },
    )

    representative = next((c for c in candidates if c.storefront != source_region), candidates[0])
    representative.field_values = values
    representative.field_sources = sources
    representative.field_reasons = reasons
    representative.strategy = 'auto' if mode == 'auto' else representative.strategy
    representative.track_match = ','.join(f'{k}:{sources.get(k)}' for k in values) or representative.track_match
    return representative
