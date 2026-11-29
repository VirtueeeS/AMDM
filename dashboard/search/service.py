import json
import subprocess
import threading
from pathlib import Path
from . import cache
from .index import import_rows
from .providers import apple_music, deezer, qobuz

BASE = Path('/opt/amd-dashboard')
KEY = BASE / 'keys' / 'monitor_ed25519'
KNOWN = BASE / 'keys' / 'known_hosts'
DOWNLOAD_TARGET = __import__('os').environ.get('AMD_DASHBOARD_DOWNLOAD_TARGET', __import__('os').environ.get('AMD_DASHBOARD_TARGET', 'root@167.71.16.104'))
SOURCES = {'all', 'apple_music'}  # Qobuz/Deezer removed 2026-11-26: Apple Music only
_CACHE_VER_LOCK = threading.Lock()
_CACHE_LOCALIZE_VER = {}


def _current_localize_version():
    ver_fn = getattr(apple_music, 'get_localize_version', None)
    return ver_fn() if callable(ver_fn) else None


def _cache_get_fresh(key):
    cached = cache.get(key)
    if not cached:
        return None
    try:
        cur_ver = _current_localize_version()
        if cur_ver is None:
            return cached
        with _CACHE_VER_LOCK:
            stored_ver = _CACHE_LOCALIZE_VER.get(key)
        if stored_ver == cur_ver:
            return cached
        items = cached.get('appleMusic')
        refresh_fn = getattr(apple_music, 'refresh_cached_items', None)
        if callable(refresh_fn) and isinstance(items, list):
            refreshed = refresh_fn(items)
            if refreshed is not None:
                return dict(cached, appleMusic=refreshed)
        with _CACHE_VER_LOCK:
            _CACHE_LOCALIZE_VER[key] = cur_ver
    except Exception:
        pass
    return cached


def _cache_set_with_ver(key, result, ttl):
    try:
        cur_ver = _current_localize_version()
        if cur_ver is not None:
            with _CACHE_VER_LOCK:
                if len(_CACHE_LOCALIZE_VER) > 5000:
                    _CACHE_LOCALIZE_VER.clear()
                _CACHE_LOCALIZE_VER[key] = cur_ver
    except Exception:
        pass
    return cache.set(key, result, ttl=ttl)


def _cache_key(*parts):
    return ':'.join(str(p) for p in parts)


def _source(source):
    return source if source in SOURCES else 'apple_music'


def _base_error():
    return {'appleMusic': [], 'qobuz': [], 'deezer': []}


def _attach_errors(result, errors, source):
    if errors.get('qobuz') and source != 'apple_music':
        result['qobuz_error'] = errors['qobuz']
    if errors.get('deezer') and source != 'apple_music' and source != 'qobuz':
        result['deezer_error'] = errors['deezer']
    return result


def artist_search(query, limit=5, source='all', storefront='us', language='zh-Hans-CN'):
    query = (query or '').strip()
    if len(query) < 2:
        return {'ok': False, 'error': 'query too short', **_base_error()}
    limit = max(3, min(int(limit or 5), 10))
    source = _source(source)
    key = _cache_key('artist-search', query, limit, source, storefront, language)
    cached = _cache_get_fresh(key)
    if cached:
        return cached
    am, qz, dz = [], [], []
    errors = {}
    try:
        if source in {'all', 'apple_music'}:
            am = apple_music.search_artists(query, limit, storefront, language)
    except Exception:
        pass
    try:
        if False:  # Qobuz 已关闭，仅 Apple Music
            qz = qobuz.search_artists(query, limit)
    except Exception as e:
        errors['qobuz'] = str(e)[:200]
    try:
        if False:  # Deezer 已关闭，仅 Apple Music
            dz = deezer.search_artists(query, limit)
    except Exception as e:
        errors['deezer'] = str(e)[:200]
    for artist_list, fetch_fn, src in [(am, apple_music.artist_albums, 'apple_music'), (qz, qobuz.artist_albums, 'qobuz'), (dz, deezer.artist_albums, 'deezer')]:
        for artist in artist_list:
            try:
                if src == 'apple_music':
                    artist['albums'] = fetch_fn(artist['id'], 6, storefront, language)
                else:
                    artist['albums'] = fetch_fn(artist['id'], 6)
            except Exception:
                artist['albums'] = []
    result = _attach_errors({'ok': True, 'query': query, 'appleMusic': am, 'qobuz': qz, 'deezer': dz}, errors, source)
    return _cache_set_with_ver(key, result, ttl=60 if errors else 600)


def album_search(query, limit=6, source='all', exact=False, storefront='us', language='zh-Hans-CN'):
    query = (query or '').strip()
    if len(query) < 2:
        return {'ok': False, 'error': 'query too short', **_base_error()}
    limit = max(6, min(int(limit or 30), 100))
    source = _source(source)
    exact = bool(exact)
    key = _cache_key('album-search', query, limit, source, int(exact), storefront, language)
    cached = _cache_get_fresh(key)
    if cached:
        return cached
    am, qz, dz = [], [], []
    errors = {}
    try:
        if source in {'all', 'apple_music'}:
            am = apple_music.exact_search(query, limit, storefront, language) if exact else apple_music.search_albums(query, limit, storefront, language)
    except Exception:
        pass
    try:
        if False:  # Qobuz 已关闭，仅 Apple Music
            qz = qobuz.exact_search(query, limit) if exact else qobuz.search_albums(query, limit)
    except Exception as e:
        errors['qobuz'] = str(e)[:200]
    try:
        if False:  # Deezer 已关闭，仅 Apple Music
            dz = deezer.exact_search(query, limit) if exact else deezer.search_albums(query, limit)
    except Exception as e:
        errors['deezer'] = str(e)[:200]
    result = _attach_errors({'ok': True, 'query': query, 'exact': exact, 'appleMusic': am, 'qobuz': qz, 'deezer': dz}, errors, source)
    return _cache_set_with_ver(key, result, ttl=60 if errors else 600)


def track_search(query, limit=10, source='all', storefront='us', language='zh-Hans-CN'):
    query = (query or '').strip()
    if len(query) < 2:
        return {'ok': False, 'error': 'query too short', **_base_error()}
    limit = max(6, min(int(limit or 10), 30))
    source = _source(source)
    key = _cache_key('track-search', query, limit, source, storefront, language)
    cached = _cache_get_fresh(key)
    if cached:
        return cached
    am, qz, dz = [], [], []
    errors = {}
    try:
        if source in {'all', 'apple_music'}:
            am = apple_music.search_tracks(query, limit, storefront, language)
    except Exception:
        pass
    try:
        if False:  # Qobuz 已关闭，仅 Apple Music
            qz = qobuz.search_tracks_normalized(query, limit)
    except Exception as e:
        errors['qobuz'] = str(e)[:200]
    try:
        if False:  # Deezer 已关闭，仅 Apple Music
            dz = deezer.search_tracks_normalized(query, limit)
    except Exception as e:
        errors['deezer'] = str(e)[:200]
    result = _attach_errors({'ok': True, 'query': query, 'appleMusic': am, 'qobuz': qz, 'deezer': dz}, errors, source)
    return _cache_set_with_ver(key, result, ttl=60 if errors else 600)


def album_detail(source, album_id, storefront='us'):
    source = (source or '').strip()
    album_id = (album_id or '').strip()
    if source == 'apple_music' and album_id:
        return apple_music.detail(album_id, storefront or 'us')
    if source == 'qobuz' and album_id:
        return {'ok': False, 'error': 'Qobuz 已关闭，仅支持 Apple Music'}
    if source == 'deezer' and album_id:
        return {'ok': False, 'error': 'Deezer 已关闭，仅支持 Apple Music'}
    return {'ok': False, 'error': 'invalid album detail request'}


def _ssh_json(args, timeout=240):
    cmd = [
        'ssh', '-i', str(KEY), '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
        '-o', f'UserKnownHostsFile={KNOWN}', '-o', 'ConnectTimeout=8',
        '-o', 'ControlMaster=auto', '-o', 'ControlPersist=120',
        '-o', f'ControlPath={BASE}/keys/ssh_mux_%r_%h_%p',
        DOWNLOAD_TARGET, *args,
    ]
    p = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout or f'ssh exited {p.returncode}')[-500:])
    lines = [line for line in (p.stdout or '').splitlines() if line.strip()]
    if not lines:
        raise RuntimeError('empty index export response')
    return json.loads(lines[-1])


def sync_library_index():
    data = _ssh_json(['dashboard-album-api', 'index-export'], timeout=600)
    if not data.get('ok'):
        raise RuntimeError(data.get('error') or 'index export failed')
    result = import_rows(data.get('rows') or [], data.get('generatedAt'))
    cache.clear()
    with _CACHE_VER_LOCK:
        _CACHE_LOCALIZE_VER.clear()
    return result
