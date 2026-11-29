from collections import OrderedDict
import json
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from ..exact import matches_exact_query, normalize_album_key
from ..index import apply_duplicate_state, apply_track_duplicate_state

AM_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
    'Origin': 'https://music.apple.com',
}
_TOKEN = {'value': None, 'ts': 0}

# ---------------------------------------------------------------------------
# Artist name localization: prefer JP-storefront name when original is Latin-only
# ---------------------------------------------------------------------------
_LOCALIZE_CACHE: OrderedDict = OrderedDict()  # artist_id -> (jp_name_or_None, expiry_ts)
_RAW_TO_LOCALIZED: OrderedDict = OrderedDict()  # raw_name -> (artist_id, localized_name)
_LOCALIZED_TO_RAW: OrderedDict = OrderedDict()  # localized_name -> list[raw_name]
_LOCALIZE_LOCK = threading.Lock()
_LOCALIZE_INFLIGHT: dict = {}  # artist_id -> threading.Event
_LOCALIZE_VERSION = 0
_LOCALIZE_TTL = 86400  # 24 hours
_LOCALIZE_CACHE_MAX = 10000
_PLACEHOLDER_ARTISTS = frozenset({'various artists', 'various'})
_ARTIST_PRE_RE = (
    r'(?P<pre>^|[,&/、;＋+×·・(\[，＆／]\s*|'
    r'(?:\b(?i:feat\.?|ft\.?|featuring|with|vs\.?|and)|(?<=\s)[xX]|(?<=\s)[-–—])\s+)'
)
_ARTIST_SUF_RE = (
    r'(?=$|\s*[,&/、;＋+×·・)\]，＆／]|'
    r'\s+(?:(?i:feat|ft|vs)\.(?=\s|$|\W)|(?i:feat|ft|featuring|with|vs|and)\b|[xX×]\b|[-–—](?=\s)))'
)
_MULTI_ARTIST_RE = re.compile(
    r'[,&/、;＋+×·・，＆／]|\b(?i:feat\.?|ft\.?|featuring|with|vs\.?|and)\b|\s[xX]\s|\s[-–—]\s'
)


def _has_non_latin(text: str) -> bool:
    """Return True if *text* contains any non-Latin alphabetic character (CJK, kana, hangul, etc.)."""
    for ch in (text or ''):
        if ord(ch) < 128:
            continue
        if unicodedata.category(ch).startswith('L') and 'LATIN' not in unicodedata.name(ch, ''):
            return True
    return False


def _has_cjk_or_hiragana(text: str) -> bool:
    """Return True if *text* contains at least one CJK ideograph or Hiragana character.

    Katakana-only transliterations (e.g. 'テイラー・スウィフト') return False so
    Western artists retain their original Latin names.
    """
    for ch in (text or ''):
        cp = ord(ch)
        if (
            0x4E00 <= cp <= 0x9FFF        # CJK Unified Ideographs
            or 0x3400 <= cp <= 0x4DBF     # CJK Unified Ideographs Extension A
            or 0xF900 <= cp <= 0xFAFF     # CJK Compatibility Ideographs
            or 0x20000 <= cp <= 0x323AF   # CJK Ideographs Ext B..H & Compat Supplement
            or 0x3041 <= cp <= 0x3096     # Hiragana letters
            or 0x309D <= cp <= 0x309F     # Hiragana iteration marks & digraph
            or 0x1B001 <= cp <= 0x1B11F   # Hentaigana / archaic Hiragana
            or cp in (0x1B132, 0x1B150, 0x1B151, 0x1B152)  # Small Hiragana extensions
        ):
            return True
    return False


_has_cjk = _has_cjk_or_hiragana


def _needs_jp_localization(name: str) -> bool:
    """Return True if *name* is a pure-Latin artist name worth querying JP storefront for."""
    s = (name or '').strip()
    if not s or s.casefold() in _PLACEHOLDER_ARTISTS:
        return False
    if _has_non_latin(s):
        return False
    return any(ch.isalpha() for ch in s)


def _is_multi_artist_credit(name: str) -> bool:
    """Return True if *name* appears to contain multiple credited artists."""
    s = (name or '').strip()
    return bool(s and _MULTI_ARTIST_RE.search(s))


def _has_localizable_artist_segment(name: str) -> bool:
    """Return True if *name* or any segmented token in a multi-artist credit needs JP lookup."""
    s = (name or '').strip()
    if not s or s.casefold() in _PLACEHOLDER_ARTISTS:
        return False
    if _needs_jp_localization(s):
        return True
    if not _is_multi_artist_credit(s):
        return False
    for part in _MULTI_ARTIST_RE.split(s):
        tok = (part or '').strip().strip('()[]')
        if _needs_jp_localization(tok):
            return True
    return False


def _replace_artist_token(text: str, target: str, replacement: str) -> str:
    """Replace *target* with *replacement* only on whole artist-segment boundaries."""
    if not text or not target or not replacement or target == replacement:
        return text
    if text == target:
        return replacement
    pat = re.compile(_ARTIST_PRE_RE + re.escape(target) + _ARTIST_SUF_RE)
    return pat.sub(lambda m: m.group('pre') + replacement, text)


def _record_localized_mapping_locked(aid: str, raw_name: str, loc_name: str):
    """Record bidirectional raw <-> localized artist mappings (caller holds _LOCALIZE_LOCK)."""
    global _LOCALIZE_VERSION
    raw_clean = (raw_name or '').strip()
    loc_clean = (loc_name or '').strip()
    if not aid or not raw_clean or not loc_clean or raw_clean == loc_clean:
        return
    if not _needs_jp_localization(raw_clean) or not _has_cjk_or_hiragana(loc_clean):
        return
    prev_raw = _RAW_TO_LOCALIZED.get(raw_clean)
    if prev_raw != (aid, loc_clean):
        _LOCALIZE_VERSION += 1
    _RAW_TO_LOCALIZED[raw_clean] = (aid, loc_clean)
    _RAW_TO_LOCALIZED.move_to_end(raw_clean)
    while len(_RAW_TO_LOCALIZED) > _LOCALIZE_CACHE_MAX:
        _RAW_TO_LOCALIZED.popitem(last=False)

    raw_list = _LOCALIZED_TO_RAW.get(loc_clean)
    if raw_list is None:
        raw_list = []
        _LOCALIZED_TO_RAW[loc_clean] = raw_list
    if raw_clean not in raw_list:
        raw_list.append(raw_clean)
        if len(raw_list) > 16:
            del raw_list[0]
    _LOCALIZED_TO_RAW.move_to_end(loc_clean)
    while len(_LOCALIZED_TO_RAW) > _LOCALIZE_CACHE_MAX:
        _LOCALIZED_TO_RAW.popitem(last=False)


def _evict_invalid_cached_artist_locked(aid: str, bad_jp: str):
    """Remove stale invalid (e.g. katakana-only) cached artist entries (caller holds _LOCALIZE_LOCK)."""
    global _LOCALIZE_VERSION
    removed = _LOCALIZE_CACHE.pop(aid, None) is not None
    bad_clean = (bad_jp or '').strip()
    if bad_clean and _LOCALIZED_TO_RAW.pop(bad_clean, None) is not None:
        removed = True
    stale_raws = [k for k, (mapped_aid, mapped_loc) in _RAW_TO_LOCALIZED.items() if mapped_aid == aid or mapped_loc == bad_clean]
    for k in stale_raws:
        _RAW_TO_LOCALIZED.pop(k, None)
        removed = True
    if removed:
        _LOCALIZE_VERSION += 1


def get_localize_version() -> int:
    """Return a monotonic counter incremented when active localization mappings change."""
    with _LOCALIZE_LOCK:
        return _LOCALIZE_VERSION


def _get_active_localized_map() -> dict:
    """Return {raw_name: localized_name} for currently active, valid localized cache entries."""
    now = time.time()
    out = {}
    with _LOCALIZE_LOCK:
        for raw_name, (aid, loc_name) in _RAW_TO_LOCALIZED.items():
            entry = _LOCALIZE_CACHE.get(aid)
            if entry is not None and now < entry[1] and entry[0] == loc_name and _has_cjk_or_hiragana(loc_name):
                out[raw_name] = loc_name
    return out


def expand_artist_aliases(name: str) -> list:
    """Return [name, ...unlocalized/localized variants] using recorded artist mappings.

    Used by pre-submit deduplication so localized names (e.g. '川上洋平' or
    '川上洋平, SennaRin & 泽野弘之') still match historical romanized records
    (e.g. 'Yoohei Kawakami').
    """
    s = (name or '').strip()
    if not s:
        return []
    out = [s]
    seen = {s}

    def _add(val: str):
        v = (val or '').strip()
        if v and v not in seen:
            seen.add(v)
            out.append(v)

    with _LOCALIZE_LOCK:
        loc_to_raw = {k: list(v) for k, v in _LOCALIZED_TO_RAW.items() if _has_cjk_or_hiragana(k)}
        raw_to_loc = {k: v[1] for k, v in _RAW_TO_LOCALIZED.items() if _has_cjk_or_hiragana(v[1])}

    for raw in loc_to_raw.get(s, ()):
        _add(raw)
    if s in raw_to_loc:
        _add(raw_to_loc[s])

    matched_loc_keys = [k for k in sorted(loc_to_raw, key=len, reverse=True) if k in s]
    if matched_loc_keys:
        cur = s
        for k in matched_loc_keys:
            raws = loc_to_raw[k]
            if raws:
                for r in raws:
                    _add(_replace_artist_token(s, k, r))
                cur = _replace_artist_token(cur, k, raws[0])
        _add(cur)

    matched_raw_keys = [k for k in sorted(raw_to_loc, key=len, reverse=True) if k in s]
    if matched_raw_keys:
        cur = s
        for k in matched_raw_keys:
            loc = raw_to_loc[k]
            _add(_replace_artist_token(s, k, loc))
            cur = _replace_artist_token(cur, k, loc)
        _add(cur)

    return out


def _extract_single_artist_id(item) -> str:
    """Return a single artist id from an Apple Music item if present without extra API calls."""
    if not isinstance(item, dict):
        return ''
    rels = (((item.get('relationships') or {}).get('artists') or {}).get('data') or [])
    if len(rels) == 1 and isinstance(rels[0], dict):
        aid = str(rels[0].get('id') or '').strip()
        if aid:
            return aid
    attrs = item.get('attributes') or {}
    if isinstance(attrs, dict) and attrs.get('artistId'):
        return str(attrs.get('artistId')).strip()
    return ''


def localize_artist_name(artist_id: str, name: str) -> str:
    """Return the localized artist name, querying JP storefront when needed.

    Rules:
    - If name is empty, placeholder ('Various Artists'), or already contains
      non-Latin characters (CJK/kana/hangul/etc.), return name unchanged.
    - If artist_id is falsy, return name unchanged.
    - Otherwise query the JP storefront for this artist (l=ja-JP); only adopt
      the returned name when it contains CJK ideographs or Hiragana (katakana-only
      transliterations keep original Latin name).
    - Valid responses (hit or rejected/404) are cached for 24 hours by artist_id;
      stale katakana-only cache entries are invalidated on read.
    - Any failure (network, timeout, parse error, 404) silently returns original.
    """
    raw_name = name if isinstance(name, str) else ('' if name is None else str(name))
    aid = str(artist_id or '').strip()
    if not aid or not _needs_jp_localization(raw_name):
        return raw_name

    now = time.time()
    wait_event = None
    with _LOCALIZE_LOCK:
        entry = _LOCALIZE_CACHE.get(aid)
        if entry is not None:
            cached_jp, expiry = entry
            if now < expiry:
                if cached_jp and not _has_cjk_or_hiragana(cached_jp):
                    _evict_invalid_cached_artist_locked(aid, cached_jp)
                else:
                    _LOCALIZE_CACHE.move_to_end(aid)
                    if cached_jp:
                        _record_localized_mapping_locked(aid, raw_name, cached_jp)
                        return cached_jp
                    return raw_name
            else:
                _LOCALIZE_CACHE.pop(aid, None)
        wait_event = _LOCALIZE_INFLIGHT.get(aid)
        if wait_event is None:
            my_event = threading.Event()
            _LOCALIZE_INFLIGHT[aid] = my_event
        else:
            my_event = None

    if wait_event is not None:
        wait_event.wait(timeout=35)
        with _LOCALIZE_LOCK:
            entry = _LOCALIZE_CACHE.get(aid)
            if entry is not None and time.time() < entry[1]:
                cached_jp = entry[0]
                if cached_jp and not _has_cjk_or_hiragana(cached_jp):
                    _evict_invalid_cached_artist_locked(aid, cached_jp)
                    return raw_name
                _LOCALIZE_CACHE.move_to_end(aid)
                if cached_jp:
                    _record_localized_mapping_locked(aid, raw_name, cached_jp)
                    return cached_jp
                return raw_name
        return raw_name

    # Fetch JP storefront artist record
    cached_val = None
    should_cache = False
    try:
        data = _request_json(f'artists/{aid}', {'l': 'ja-JP'}, storefront='jp')
        if isinstance(data, dict):
            rows = data.get('data')
            if isinstance(rows, list):
                should_cache = True
                if rows and isinstance(rows[0], dict):
                    attrs = rows[0].get('attributes')
                    if isinstance(attrs, dict):
                        jp_name = attrs.get('name') or ''
                        if isinstance(jp_name, str) and jp_name.strip() and _has_cjk_or_hiragana(jp_name):
                            cached_val = jp_name.strip()
            elif rows is None and not data:
                should_cache = True
            elif isinstance(data.get('errors'), list):
                if any(str(err.get('status') or '') == '404' for err in data['errors'] if isinstance(err, dict)):
                    should_cache = True
    except urllib.error.HTTPError as exc:
        if getattr(exc, 'code', None) == 404:
            should_cache = True
    except Exception:
        pass
    finally:
        with _LOCALIZE_LOCK:
            if should_cache:
                _LOCALIZE_CACHE[aid] = (cached_val, time.time() + _LOCALIZE_TTL)
                _LOCALIZE_CACHE.move_to_end(aid)
                if cached_val:
                    _record_localized_mapping_locked(aid, raw_name, cached_val)
                while len(_LOCALIZE_CACHE) > _LOCALIZE_CACHE_MAX:
                    _LOCALIZE_CACHE.popitem(last=False)
            _LOCALIZE_INFLIGHT.pop(aid, None)
            my_event.set()
    return cached_val if cached_val else raw_name


def _fetch_text(url, headers=None, timeout=25):
    req = urllib.request.Request(url, headers=headers or AM_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode('utf-8', errors='replace')


def am_token():
    import base64
    import json
    import time
    if _TOKEN['value'] and time.time() - _TOKEN['ts'] < 1800:
        return _TOKEN['value']
    html = _fetch_text('https://music.apple.com')
    match = re.search(r'/assets/index~[^/]+\.js', html)
    if not match:
        raise RuntimeError('Apple Music token script not found')
    js = _fetch_text('https://music.apple.com' + match.group(0))
    # Apple Music web player token is a JWT; prefer the WebPlayKid one.
    candidates = re.findall(r'eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+', js)
    if not candidates:
        raise RuntimeError('Apple Music token not found')
    chosen = None
    for cand in candidates:
        try:
            header_b64 = cand.split('.')[0]
            header_b64 += '=' * (-len(header_b64) % 4)
            header = json.loads(base64.urlsafe_b64decode(header_b64))
            if header.get('kid') == 'WebPlayKid':
                chosen = cand
                break
        except Exception:
            continue
    if chosen is None:
        chosen = candidates[0]
    _TOKEN.update(value=chosen, ts=time.time())
    return chosen
def _request_json(path, params, storefront='us'):
    headers = dict(AM_HEADERS)
    headers['Authorization'] = 'Bearer ' + am_token()
    url = f'https://amp-api-edge.music.apple.com/v1/catalog/{storefront}/{path}?' + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def artwork_url(artwork, size=600):
    url = (artwork or {}).get('url') or ''
    return url.replace('{w}x{h}', f'{size}x{size}') if url else ''


def am_quality_label(traits):
    traits = set(traits or [])
    parts = []
    if 'lossless' in traits:
        parts.append('Lossless / ALAC')
    if 'hi-res-lossless' in traits:
        parts.append('Hi-Res Lossless')
    if 'atmos' in traits or 'spatial' in traits:
        parts.append('Dolby Atmos / Spatial')
    if 'lossy-stereo' in traits:
        parts.append('AAC')
    return ' · '.join(parts) or '待详情确认'


def normalize_album(item, storefront='us'):
    attrs = item.get('attributes') or {}
    return {
        'source': 'apple_music', 'id': item.get('id'), 'storefront': storefront,
        'title': attrs.get('name'), 'artist': attrs.get('artistName'), 'url': attrs.get('url'),
        'coverUrl': artwork_url(attrs.get('artwork')), 'year': (attrs.get('releaseDate') or '')[:4],
        'releaseDate': attrs.get('releaseDate'), 'trackCount': attrs.get('trackCount'),
        'audioTraits': attrs.get('audioTraits') or [], 'copyright': attrs.get('copyright'),
        'barcode': attrs.get('upc'), 'quality': am_quality_label(attrs.get('audioTraits') or []),
    }


def _localize_pairs_concurrent(targets):
    """Localize [(key, artist_id, raw_name), ...] concurrently, returning {key: localized_name}."""
    filtered = [(k, aid, name) for k, aid, name in targets if aid and _needs_jp_localization(name)]
    if not filtered:
        return {}
    if len(filtered) == 1:
        k, aid, name = filtered[0]
        try:
            return {k: localize_artist_name(aid, name)}
        except Exception:
            return {k: name}

    def _run(entry):
        k, aid, name = entry
        try:
            return k, localize_artist_name(aid, name)
        except Exception:
            return k, name

    with ThreadPoolExecutor(max_workers=min(4, len(filtered))) as pool:
        return dict(pool.map(_run, filtered))


def _apply_artist_map(raw_name: str, artist_map: dict) -> str:
    if not raw_name or not artist_map:
        return raw_name
    if raw_name in artist_map:
        return artist_map[raw_name]
    if raw_name.strip().casefold() in _PLACEHOLDER_ARTISTS:
        return raw_name
    out = raw_name
    for src_name in sorted(artist_map, key=len, reverse=True):
        out = _replace_artist_token(out, src_name, artist_map[src_name])
    return out


def _get_cached_raw_for_aid(aid: str) -> tuple:
    """Return (raw_name, localized_name) if *aid* has an active valid localized entry."""
    if not aid:
        return None, None
    now = time.time()
    with _LOCALIZE_LOCK:
        entry = _LOCALIZE_CACHE.get(aid)
        if entry is None or now >= entry[1] or not entry[0] or not _has_cjk_or_hiragana(entry[0]):
            return None, None
        loc_name = entry[0]
        for raw_name, (mapped_aid, mapped_loc) in _RAW_TO_LOCALIZED.items():
            if mapped_aid == aid and mapped_loc == loc_name:
                return raw_name, loc_name
    return None, None


def _extract_rel_artist_targets(item, raw_artist: str) -> list:
    """Extract [(token_name, artist_id)] safely from an item's artist relationships/artistId."""
    if not isinstance(item, dict) or not raw_artist:
        return []
    if raw_artist.strip().casefold() in _PLACEHOLDER_ARTISTS:
        return []
    rels = [r for r in (((item.get('relationships') or {}).get('artists') or {}).get('data') or []) if isinstance(r, dict) and r.get('id')]
    targets = []
    if len(rels) == 1:
        aid = str(rels[0].get('id')).strip()
        rel_name = ((rels[0].get('attributes') or {}).get('name') or '').strip()
        if rel_name:
            if rel_name == raw_artist or rel_name in raw_artist:
                targets.append((rel_name, aid))
        elif not _is_multi_artist_credit(raw_artist):
            targets.append((raw_artist, aid))
        else:
            cached_raw, _ = _get_cached_raw_for_aid(aid)
            if cached_raw and cached_raw in raw_artist:
                targets.append((cached_raw, aid))
        return targets
    if len(rels) > 1:
        for rel in rels:
            aid = str(rel.get('id')).strip()
            if not aid:
                continue
            rel_name = ((rel.get('attributes') or {}).get('name') or '').strip()
            if rel_name:
                if rel_name == raw_artist or rel_name in raw_artist:
                    targets.append((rel_name, aid))
            else:
                cached_raw, _ = _get_cached_raw_for_aid(aid)
                if cached_raw and cached_raw in raw_artist:
                    targets.append((cached_raw, aid))
        return targets
    attrs = item.get('attributes') or {}
    if isinstance(attrs, dict) and attrs.get('artistId'):
        aid = str(attrs.get('artistId')).strip()
        if aid:
            if not _is_multi_artist_credit(raw_artist):
                targets.append((raw_artist, aid))
            else:
                cached_raw, _ = _get_cached_raw_for_aid(aid)
                if cached_raw and cached_raw in raw_artist:
                    targets.append((cached_raw, aid))
    return targets


def _localize_items_with_rels(
    items: list,
    raw_rows: list,
    artist_key: str = 'artist',
    raw_key: str = 'rawArtist',
    use_cached_map: bool = False,
):
    """Concurrently localize artist strings for items with artist ids (and optional cached map)."""
    if not items:
        return
    per_item_targets = {}
    unique_pairs = {}
    for idx, obj in enumerate(items):
        raw_artist = obj.get(artist_key) or ''
        if not raw_artist or raw_artist.strip().casefold() in _PLACEHOLDER_ARTISTS:
            continue
        raw_item = raw_rows[idx] if idx < len(raw_rows) else None
        t_list = _extract_rel_artist_targets(raw_item, raw_artist)
        if not t_list:
            continue
        per_item_targets[idx] = t_list
        for tok, aid in t_list:
            if (tok, aid) not in unique_pairs and _needs_jp_localization(tok):
                unique_pairs[(tok, aid)] = tok
    pair_to_loc = {}
    if unique_pairs:
        batch = [(pair, pair[1], pair[0]) for pair in unique_pairs]
        resolved = _localize_pairs_concurrent(batch)
        pair_to_loc = {pair: loc for pair, loc in resolved.items() if loc and loc != pair[0]}

    cached_map = _get_active_localized_map() if use_cached_map else {}
    if not pair_to_loc and not cached_map:
        return

    for idx, obj in enumerate(items):
        raw_artist = obj.get(artist_key) or ''
        if not raw_artist or raw_artist.strip().casefold() in _PLACEHOLDER_ARTISTS:
            continue
        item_map = dict(cached_map) if cached_map else {}
        for tok, aid in per_item_targets.get(idx, ()):
            if (tok, aid) in pair_to_loc:
                item_map[tok] = pair_to_loc[(tok, aid)]
        if not item_map:
            continue
        loc_artist = _apply_artist_map(raw_artist, item_map)
        if loc_artist and loc_artist != raw_artist:
            if raw_key not in obj:
                obj[raw_key] = raw_artist
            obj[artist_key] = loc_artist


def refresh_cached_items(items) -> list:
    """Return a shallow-copied list with active cached artist localizations applied, or None if unchanged."""
    if not items or not isinstance(items, list):
        return None
    cached_map = _get_active_localized_map()
    if not cached_map:
        return None
    any_changed = False
    out = []
    for obj in items:
        if not isinstance(obj, dict):
            out.append(obj)
            continue
        updated = None
        for key, raw_key in (('artist', 'rawArtist'), ('name', 'rawName')):
            val = obj.get(key)
            if isinstance(val, str) and val and val.strip().casefold() not in _PLACEHOLDER_ARTISTS:
                loc = _apply_artist_map(val, cached_map)
                if loc and loc != val:
                    if updated is None:
                        updated = dict(obj)
                    if raw_key not in updated:
                        updated[raw_key] = val
                    updated[key] = loc
                    any_changed = True
        sub_albums = obj.get('albums')
        if isinstance(sub_albums, list):
            refreshed_albums = refresh_cached_items(sub_albums)
            if refreshed_albums is not None:
                if updated is None:
                    updated = dict(obj)
                updated['albums'] = refreshed_albums
                any_changed = True
        out.append(updated if updated is not None else obj)
    return out if any_changed else None


def _resolve_album_artist_localization(raw_album_artist: str, artist_rels: list):
    """Return (localized_album_artist, {raw_name: localized_name}) using album artist relationships."""
    if not raw_album_artist or raw_album_artist.strip().casefold() in _PLACEHOLDER_ARTISTS:
        return raw_album_artist, {}
    rels = [r for r in (artist_rels or []) if isinstance(r, dict) and r.get('id')]
    if not rels:
        return raw_album_artist, {}
    if len(rels) == 1:
        aid = str(rels[0].get('id')).strip()
        rel_name = ((rels[0].get('attributes') or {}).get('name') or '').strip()
        if rel_name:
            target_name = rel_name if (rel_name == raw_album_artist or rel_name in raw_album_artist) else ''
        elif not _is_multi_artist_credit(raw_album_artist):
            target_name = raw_album_artist
        else:
            cached_raw, _ = _get_cached_raw_for_aid(aid)
            target_name = cached_raw if (cached_raw and cached_raw in raw_album_artist) else ''
        if not target_name:
            return raw_album_artist, {}
        loc = localize_artist_name(aid, target_name)
        if loc != target_name:
            artist_map = {target_name: loc}
            return _apply_artist_map(raw_album_artist, artist_map), artist_map
        return raw_album_artist, {}
    targets = []
    for rel in rels:
        rel_name = ((rel.get('attributes') or {}).get('name') or '').strip()
        if rel_name:
            targets.append((rel_name, str(rel.get('id')).strip(), rel_name))
    if not targets:
        return raw_album_artist, {}
    resolved = _localize_pairs_concurrent(targets)
    artist_map = {name: loc for name, loc in resolved.items() if loc and loc != name}
    return _apply_artist_map(raw_album_artist, artist_map), artist_map


def _build_track_artist_map(tracks: list, album_artist_map: dict) -> dict:
    """Build combined {raw_name: localized_name} map for album tracks without guessing."""
    merged = _get_active_localized_map()
    if album_artist_map:
        merged.update(album_artist_map)
    track_pairs = {}
    for track in (tracks or []):
        attrs = track.get('attributes') or {}
        raw_track_artist = attrs.get('artistName') or ''
        for tok, aid in _extract_rel_artist_targets(track, raw_track_artist):
            if tok not in merged and (tok, aid) not in track_pairs and _needs_jp_localization(tok):
                track_pairs[(tok, aid)] = tok
    if track_pairs:
        resolved = _localize_pairs_concurrent([(pair, pair[1], pair[0]) for pair in track_pairs])
        for (tok, _aid), loc in resolved.items():
            if loc and loc != tok:
                merged[tok] = loc
    if album_artist_map:
        merged.update(album_artist_map)
    return merged


def detail(album_id, storefront='us', language='zh-Hans-CN'):
    try:
        data = _request_json(
            f'albums/{album_id}',
            {'include': 'tracks,artists,record-labels', 'include[songs]': 'artists', 'l': language},
            storefront,
        )
    except urllib.error.HTTPError as exc:
        if getattr(exc, 'code', None) == 400:
            data = _request_json(f'albums/{album_id}', {'include': 'tracks,artists,record-labels', 'l': language}, storefront)
        else:
            raise
    album_data = data.get('data', [{}])[0]
    album = normalize_album(album_data, storefront)
    raw_album_artist = album.get('artist') or ''
    artist_rels = (((album_data.get('relationships') or {}).get('artists') or {}).get('data') or [])
    localized_album_artist, artist_map = _resolve_album_artist_localization(raw_album_artist, artist_rels)
    tracks = (((album_data.get('relationships') or {}).get('tracks') or {}).get('data') or [])
    try:
        track_artist_map = _build_track_artist_map(tracks, artist_map)
    except Exception:
        track_artist_map = dict(artist_map or {})
    songs = []
    localized_track_artists = []
    for track in tracks:
        attrs = track.get('attributes') or {}
        raw_track_artist = attrs.get('artistName') or ''
        song = {
            'source': 'apple_music', 'id': track.get('id'), 'title': attrs.get('name'), 'artist': raw_track_artist,
            'album': attrs.get('albumName') or album.get('title'), 'isrc': attrs.get('isrc'), 'track': attrs.get('trackNumber'),
            'disc': attrs.get('discNumber'), 'duration': attrs.get('durationInMillis'), 'releaseDate': attrs.get('releaseDate'),
            'quality': am_quality_label(attrs.get('audioTraits') or album.get('audioTraits') or []), 'explicit': attrs.get('contentRating') == 'explicit',
            'storefront': storefront, 'url': attrs.get('url') or f'https://music.apple.com/{storefront}/song/{track.get("id")}',
        }
        apply_track_duplicate_state(song, album)
        songs.append(song)
        try:
            localized_track_artists.append(_apply_artist_map(raw_track_artist, track_artist_map))
        except Exception:
            localized_track_artists.append(raw_track_artist)
    # Run duplicate check with original US storefront names before swapping display names
    apply_duplicate_state(album, songs)
    if localized_album_artist != raw_album_artist:
        album['rawArtist'] = raw_album_artist
    album['artist'] = localized_album_artist
    for song, loc_artist in zip(songs, localized_track_artists):
        raw_song_artist = song.get('artist') or ''
        if loc_artist and loc_artist != raw_song_artist:
            song['rawArtist'] = raw_song_artist
            song['artist'] = loc_artist
    return {'ok': True, 'album': album, 'songs': songs}


def search_albums(query, limit=6, storefront='us', language='zh-Hans-CN'):
    try:
        data = _request_json(
            'search',
            {'term': query, 'types': 'albums', 'limit': str(limit), 'l': language, 'include[albums]': 'artists'},
            storefront,
        )
    except urllib.error.HTTPError as exc:
        if getattr(exc, 'code', None) == 400:
            data = _request_json('search', {'term': query, 'types': 'albums', 'limit': str(limit), 'l': language}, storefront)
        else:
            raise
    rows = (((data.get('results') or {}).get('albums') or {}).get('data') or [])
    albums = [normalize_album(item, storefront) for item in rows]
    single_indices = [i for i, a in enumerate(albums) if (a.get('trackCount') or 0) == 1 and a.get('id')]
    if len(single_indices) > 1:
        def _fetch_single(idx):
            alb = albums[idx]
            try:
                return idx, detail(alb.get('id'), storefront, language)['album']
            except Exception:
                apply_duplicate_state(alb)
                return idx, alb
        with ThreadPoolExecutor(max_workers=min(4, len(single_indices))) as pool:
            for idx, resolved in pool.map(_fetch_single, single_indices):
                albums[idx] = resolved
    elif len(single_indices) == 1:
        idx = single_indices[0]
        try:
            albums[idx] = detail(albums[idx].get('id'), storefront, language)['album']
        except Exception:
            apply_duplicate_state(albums[idx])
    non_single_indices = [i for i in range(len(albums)) if i not in single_indices]
    for i in non_single_indices:
        apply_duplicate_state(albums[i])
    _localize_items_with_rels(
        [albums[i] for i in non_single_indices],
        [rows[i] if i < len(rows) else None for i in non_single_indices],
    )
    return albums


def search_songs(query, limit=30, storefront='us', language='zh-Hans-CN'):
    data = _request_json('search', {'term': query, 'types': 'songs', 'limit': str(limit), 'l': language}, storefront)
    rows = (((data.get('results') or {}).get('songs') or {}).get('data') or [])
    albums = []
    for item in rows:
        attrs = item.get('attributes') or {}
        if not matches_exact_query(query, attrs.get('artistName'), attrs.get('name')):
            continue
        album_id = attrs.get('albumId')
        if not album_id:
            continue
        try:
            albums.append(detail(album_id, storefront, language)['album'])
        except Exception:
            continue
    return albums


def exact_search(query, limit=6, storefront='us', language='zh-Hans-CN'):
    albums = search_albums(query, limit, storefront, language)
    exact = [a for a in albums if matches_exact_query(query, a.get('artist'), a.get('title'))]
    return dedupe(exact or albums, limit)


def dedupe(albums, limit):
    seen = set(); out = []
    for album in albums:
        key = f"{album.get('source')}:{album.get('id')}"
        if album.get('id') and key not in seen:
            seen.add(key); out.append(album)
        if len(out) >= limit:
            break
    return out


def search_artists(query, limit=5, storefront='us', language='zh-Hans-CN'):
    data = _request_json('search', {'term': query, 'types': 'artists', 'limit': str(limit), 'l': language}, storefront)
    rows = (((data.get('results') or {}).get('artists') or {}).get('data') or [])
    artists = []
    for item in rows:
        attrs = item.get('attributes') or {}
        genres = attrs.get('genreNames') or []
        artists.append({
            'source': 'apple_music', 'id': item.get('id'), 'name': attrs.get('name'),
            'url': attrs.get('url'), 'genre': genres[0] if genres else '',
            'coverUrl': artwork_url(attrs.get('artwork')), 'storefront': storefront,
        })
    targets = [(i, str(a.get('id') or '').strip(), a.get('name') or '') for i, a in enumerate(artists)]
    for idx, loc_name in _localize_pairs_concurrent(targets).items():
        raw_name = artists[idx].get('name') or ''
        if loc_name and loc_name != raw_name:
            artists[idx]['rawName'] = raw_name
            artists[idx]['name'] = loc_name
    return artists


def artist_albums(artist_id, limit=8, storefront='us', language='zh-Hans-CN'):
    data = _request_json(f'artists/{artist_id}/albums', {'limit': str(limit), 'l': language}, storefront)
    rows = data.get('data') or []
    albums = [normalize_album(item, storefront) for item in rows if item.get('type') == 'albums']
    # Localize the primary artist name on albums belonging to artist_id (skipping 'Various Artists')
    aid = str(artist_id or '').strip()
    if albums and aid:
        artist_map = _get_active_localized_map()
        cached_raw, cached_loc = _get_cached_raw_for_aid(aid)
        if cached_raw and cached_loc:
            artist_map[cached_raw] = cached_loc
        counts = {}
        for alb in albums:
            art = (alb.get('artist') or '').strip()
            if _needs_jp_localization(art) and not _is_multi_artist_credit(art):
                counts[art] = counts.get(art, 0) + 1
        if counts:
            primary_raw = min(counts.keys(), key=lambda k: (-counts[k], len(k)))
            localized = localize_artist_name(aid, primary_raw)
            if localized != primary_raw:
                artist_map[primary_raw] = localized
        if artist_map:
            for alb in albums:
                raw_art = alb.get('artist') or ''
                if raw_art:
                    loc_art = _apply_artist_map(raw_art, artist_map)
                    if loc_art and loc_art != raw_art:
                        alb['rawArtist'] = raw_art
                        alb['artist'] = loc_art
    return albums


def _normalized_track_row(item, storefront='us'):
    attrs = item.get('attributes') or {}
    album_rel = (item.get('relationships') or {}).get('albums') or {}
    album_data = (album_rel.get('data') or [{}])[0] if album_rel.get('data') else {}
    return {
        'source': 'apple_music', 'id': item.get('id'),
        'title': attrs.get('name'), 'artist': attrs.get('artistName'),
        'album': attrs.get('albumName'), 'albumId': album_data.get('id') or attrs.get('albumId'),
        'duration': int(attrs.get('durationInMillis') or 0) // 1000,
        'track': attrs.get('trackNumber'), 'disc': attrs.get('discNumber'),
        'isrc': attrs.get('isrc'), 'explicit': attrs.get('contentRating') == 'explicit',
        'coverUrl': artwork_url(attrs.get('artwork'), 300),
        'url': attrs.get('url'), 'storefront': storefront,
        'quality': am_quality_label(attrs.get('audioTraits') or []),
    }


def _title_matches_query(query, title):
    query_key = normalize_album_key(query)
    title_key = normalize_album_key(title)
    return bool(query_key and title_key and (query_key == title_key or query_key in title_key or title_key in query_key))


def _detail_track_rows(album_detail, query, storefront='us'):
    songs = (album_detail or {}).get('songs') or []
    rows = []
    for song in songs:
        if not _title_matches_query(query, song.get('title')):
            continue
        row = {
            'source': 'apple_music',
            'id': song.get('id'),
            'title': song.get('title'),
            'artist': song.get('artist'),
            'album': song.get('album'),
            'albumId': (album_detail.get('album') or {}).get('id'),
            'duration': int(song.get('duration') or 0) // 1000 if int(song.get('duration') or 0) > 10000 else int(song.get('duration') or 0),
            'track': song.get('track'),
            'disc': song.get('disc'),
            'isrc': song.get('isrc'),
            'explicit': song.get('explicit'),
            'coverUrl': (album_detail.get('album') or {}).get('coverUrl') or '',
            'url': song.get('url'),
            'storefront': storefront,
            'quality': song.get('quality'),
            'exists': song.get('exists'),
            'existsSource': song.get('existsSource'),
            'existsMatch': song.get('existsMatch'),
        }
        if song.get('rawArtist'):
            row['rawArtist'] = song.get('rawArtist')
        rows.append(row)
    return rows


def _enrich_track_rows_rels(matched_rows: list, tracks: list, storefront: str, language: str):
    """Batch-fetch artist/album relationships for track search rows missing them.

    Apple Music's `search?types=songs` endpoint omits `relationships` unless
    tracks are fetched via `/songs?ids=...&include=artists,albums`.
    Fail-open: any network/API error silently leaves matched_rows untouched.
    """
    need_indices = []
    need_ids = []
    seen_ids = set()
    for idx, raw_item in enumerate(matched_rows):
        if not isinstance(raw_item, dict):
            continue
        rels = raw_item.get('relationships') or {}
        artist_rels = ((rels.get('artists') or {}).get('data') or [])
        if artist_rels:
            continue
        attrs = raw_item.get('attributes') or {}
        if attrs.get('artistId'):
            continue
        raw_artist = (tracks[idx].get('artist') if idx < len(tracks) else attrs.get('artistName')) or ''
        if not _has_localizable_artist_segment(raw_artist):
            continue
        sid = str(raw_item.get('id') or '').strip()
        if not sid:
            continue
        need_indices.append(idx)
        if sid not in seen_ids:
            seen_ids.add(sid)
            need_ids.append(sid)
    if not need_ids:
        return
    try:
        batch = _request_json(
            'songs',
            {'ids': ','.join(need_ids), 'include': 'artists,albums', 'l': language},
            storefront,
        )
    except Exception:
        return
    if not isinstance(batch, dict):
        return
    by_id = {}
    for item in (batch.get('data') or []):
        if isinstance(item, dict) and item.get('id'):
            by_id[str(item.get('id')).strip()] = item
    if not by_id:
        return
    for idx in need_indices:
        sid = str(matched_rows[idx].get('id') or '').strip()
        enriched = by_id.get(sid)
        if not enriched:
            continue
        e_rels = enriched.get('relationships')
        if isinstance(e_rels, dict):
            existing_rels = matched_rows[idx].get('relationships')
            merged_rels = dict(existing_rels) if isinstance(existing_rels, dict) else {}
            for rel_key in ('artists', 'albums'):
                if e_rels.get(rel_key) and not merged_rels.get(rel_key):
                    merged_rels[rel_key] = e_rels[rel_key]
            matched_rows[idx] = dict(matched_rows[idx], relationships=merged_rels)
            if idx < len(tracks) and not tracks[idx].get('albumId'):
                alb_data = ((merged_rels.get('albums') or {}).get('data') or [])
                if alb_data and isinstance(alb_data[0], dict) and alb_data[0].get('id'):
                    tracks[idx]['albumId'] = alb_data[0].get('id')


def search_tracks(query, limit=10, storefront='us', language='zh-Hans-CN'):
    data = _request_json('search', {'term': query, 'types': 'songs', 'limit': str(limit), 'l': language}, storefront)
    rows = (((data.get('results') or {}).get('songs') or {}).get('data') or [])
    tracks = []
    matched_rows = []
    seen = set()
    for item in rows:
        track = _normalized_track_row(item, storefront)
        if not _title_matches_query(query, track.get('title')):
            continue
        key = (track.get('id') or '', track.get('albumId') or '')
        if key in seen:
            continue
        seen.add(key)
        tracks.append(track)
        matched_rows.append(item)
    if tracks:
        _enrich_track_rows_rels(matched_rows, tracks, storefront, language)
        _localize_items_with_rels(tracks, matched_rows, use_cached_map=True)
        return tracks

    fallback_albums = search_albums(query, limit, storefront, language)
    for album in fallback_albums:
        album_id = album.get('id')
        if not album_id:
            continue
        try:
            detail_data = detail(album_id, storefront, language)
        except Exception:
            continue
        for track in _detail_track_rows(detail_data, query, storefront):
            key = (track.get('id') or '', track.get('albumId') or '')
            if key in seen:
                continue
            seen.add(key)
            tracks.append(track)
        if len(tracks) >= int(limit):
            break
    return tracks[:int(limit)]
