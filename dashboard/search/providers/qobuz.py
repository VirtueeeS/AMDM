import configparser
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from ..exact import matches_exact_query, normalize_album_key
from ..index import apply_duplicate_state, apply_track_duplicate_state, duplicate_state

CONFIG = Path(os.environ.get('QOBUZ_CONFIG', '/opt/amd-dashboard/qobuz.ini'))
BASE_URL = 'https://www.qobuz.com/api.json/0.2/'
_CACHE = {}
_CACHE_TTL = 600
_AUTH_ERROR_TTL = 45
_TIMEOUT = 12


class QobuzAuthError(RuntimeError):
    pass



def _title_matches_query(query, title):
    query_key = normalize_album_key(query)
    title_key = normalize_album_key(title)
    return bool(query_key and title_key and (query_key == title_key or query_key in title_key or title_key in query_key))


def _config():
    cfg = configparser.ConfigParser()
    if not CONFIG.exists():
        raise RuntimeError(f'Qobuz config missing: {CONFIG}')
    cfg.read(CONFIG)
    section = 'qobuz' if cfg.has_section('qobuz') else 'DEFAULT'
    return cfg[section]


def _token_candidates(c):
    values = [
        os.environ.get('QOBUZ_AUTH_TOKEN'),
        c.get('auth_token'),
        os.environ.get('QOBUZ_USER_AUTH_TOKEN'),
        c.get('user_auth_token'),
    ]
    out = []
    for value in values:
        value = (value or '').strip()
        if value and value not in out:
            out.append(value)
    return out or ['']


def _cache_key(path, params):
    return path + '?' + urllib.parse.urlencode(sorted((str(k), str(v)) for k, v in params.items()))


def _cache_get(key):
    item = _CACHE.get(key)
    if not item:
        return None
    expires_at, ok, value = item
    if expires_at < time.time():
        _CACHE.pop(key, None)
        return None
    if ok:
        return value
    raise value


def _cache_set(key, value, ttl=_CACHE_TTL, ok=True):
    _CACHE[key] = (time.time() + ttl, ok, value)
    if ok:
        return value
    raise value


def _read_error_body(error):
    try:
        data = error.read().decode(errors='ignore')
    except Exception:
        return ''
    try:
        payload = json.loads(data)
        return str(payload.get('message') or payload.get('error') or '')[:180]
    except Exception:
        return data[:180]


def _api(path, params):
    c = _config()
    params = dict(params)
    app_id = (os.environ.get('QOBUZ_APP_ID') or c.get('app_id') or '').strip()
    if not app_id:
        raise QobuzAuthError('Qobuz 认证配置缺少 app_id')
    params.setdefault('app_id', app_id)
    params.setdefault('lang', 'en')
    params.setdefault('locale', 'en_US')
    key = _cache_key(path, params)
    cached = _cache_get(key)
    if cached is not None:
        return cached

    auth_errors = []
    for token in _token_candidates(c):
        headers = {'User-Agent': 'Mozilla/5.0', 'X-App-Id': app_id}
        if token:
            headers['X-User-Auth-Token'] = token
        url = BASE_URL + path + '?' + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers=headers)
        for attempt in range(2):
            try:
                with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
                    return _cache_set(key, json.loads(resp.read().decode()))
            except urllib.error.HTTPError as e:
                body = _read_error_body(e)
                if e.code == 401:
                    auth_errors.append(body or 'Unauthorized')
                    break
                if e.code < 500 or attempt:
                    raise RuntimeError(f'Qobuz API HTTP {e.code}: {body or e.reason}')
                time.sleep(0.2)
            except (urllib.error.URLError, TimeoutError) as e:
                if attempt:
                    raise RuntimeError(f'Qobuz API 网络错误: {str(e)[:180]}')
                time.sleep(0.2)
    error = QobuzAuthError('Qobuz 认证失败：请更新 qobuz.ini 的 auth_token')
    return _cache_set(key, error, ttl=_AUTH_ERROR_TTL, ok=False)


def normalize_album(item):
    artist = item.get('artist') or {}
    image = item.get('image') or {}
    bit = item.get('maximum_bit_depth')
    rate = item.get('maximum_sampling_rate')
    return {
        'source': 'qobuz', 'id': str(item.get('id') or item.get('qobuz_id') or ''), 'qobuzId': item.get('qobuz_id'),
        'title': item.get('title') or item.get('name'), 'artist': artist.get('name') if isinstance(artist, dict) else item.get('artist_name'),
        'url': item.get('url') or (f"https://open.qobuz.com/album/{item.get('id')}" if item.get('id') else ''),
        'coverUrl': image.get('large') or image.get('small') or image.get('thumbnail'), 'year': (item.get('release_date_original') or '')[:4],
        'releaseDate': item.get('release_date_original') or item.get('release_date_download'), 'trackCount': item.get('tracks_count'),
        'quality': f"{bit or '?'}-bit / {rate or '?'} kHz", 'maximumBitDepth': bit, 'maximumSamplingRate': rate,
        'hires': bool(item.get('hires') or item.get('hires_streamable')), 'label': (item.get('label') or {}).get('name') if isinstance(item.get('label'), dict) else None,
        'barcode': item.get('upc') or item.get('barcode'),
    }


def detail(album_id):
    payload = _api('album/get', {'album_id': album_id})
    album = normalize_album(payload)
    rows = ((payload.get('tracks') or {}).get('items') or [])
    songs = []
    for item in rows:
        song = _qobuz_track_song(item, album)
        song['url'] = item.get('url') or (f"https://open.qobuz.com/track/{item.get('id')}" if item.get('id') else '')
        apply_track_duplicate_state(song, album)
        songs.append(song)
    apply_duplicate_state(album, songs)
    return {'ok': True, 'album': album, 'songs': songs}


def _qobuz_track_song(item, album=None):
    perf = item.get('performer') or item.get('artist') or {}
    artist = perf.get('name') if isinstance(perf, dict) else item.get('artist_name')
    album = album or {}
    bit = item.get('maximum_bit_depth') or album.get('maximumBitDepth')
    rate = item.get('maximum_sampling_rate') or album.get('maximumSamplingRate')
    return {
        'source': 'qobuz', 'id': str(item.get('id') or ''), 'title': item.get('title'), 'artist': artist or album.get('artist'),
        'album': album.get('title'), 'isrc': item.get('isrc'), 'track': item.get('track_number'), 'disc': item.get('media_number'),
        'duration': item.get('duration'), 'releaseDate': album.get('releaseDate'), 'quality': f"{bit or '?'}-bit / {rate or '?'} kHz", 'explicit': bool(item.get('parental_warning')),
    }


def search_albums(query, limit=6):
    data = _api('catalog/search', {'query': query, 'type': 'albums', 'limit': int(limit)})
    rows = ((data.get('albums') or {}).get('items') or [])
    albums = [normalize_album(item) for item in rows]
    albums.sort(key=lambda a: (a.get('maximumBitDepth') or 0, a.get('maximumSamplingRate') or 0, a.get('trackCount') or 0), reverse=True)
    out = []
    for album in albums[:limit]:
        if (album.get('trackCount') or 0) == 1 and album.get('id'):
            try:
                album = detail(album.get('id'))['album']
            except Exception:
                apply_duplicate_state(album)
        else:
            apply_duplicate_state(album)
        out.append(album)
    return out


def search_tracks(query, limit=30):
    data = _api('catalog/search', {'query': query, 'type': 'tracks', 'limit': int(limit)})
    rows = ((data.get('tracks') or {}).get('items') or [])
    out = []
    for item in rows:
        perf = item.get('performer') or item.get('artist') or {}
        artist = perf.get('name') if isinstance(perf, dict) else item.get('artist_name')
        if not matches_exact_query(query, artist, item.get('title')):
            continue
        album_obj = item.get('album') or {}
        if isinstance(album_obj, dict) and album_obj.get('id'):
            album = normalize_album(album_obj)
            apply_duplicate_state(album, [_qobuz_track_song(item, album)])
            out.append(album)
    return out


def exact_search(query, limit=6):
    albums = search_albums(query, max(int(limit), 30))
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


def search_artists(query, limit=5):
    data = _api('catalog/search', {'query': query, 'type': 'artists', 'limit': int(limit)})
    rows = (data.get('artists') or {}).get('items') or []
    artists = []
    for item in rows:
        image = item.get('image') or {}
        artists.append({
            'source': 'qobuz', 'id': str(item.get('id') or ''), 'name': item.get('name'),
            'url': item.get('url') or '', 'genre': '',
            'coverUrl': image.get('large') or image.get('small') or image.get('thumbnail'),
            'albumCount': item.get('albums_count'),
        })
    return artists


def artist_albums(artist_id, limit=8):
    data = _api('artist/get', {'artist_id': artist_id, 'extra': 'albums', 'limit': int(limit)})
    rows = (data.get('albums') or {}).get('items') or []
    return [normalize_album(item) for item in rows[:limit]]


def search_tracks_normalized(query, limit=10):
    data = _api('catalog/search', {'query': query, 'type': 'tracks', 'limit': int(limit)})
    rows = ((data.get('tracks') or {}).get('items') or [])
    tracks = []
    for item in rows:
        perf = item.get('performer') or item.get('artist') or {}
        artist = perf.get('name') if isinstance(perf, dict) else item.get('artist_name')
        if not _title_matches_query(query, item.get('title')):
            continue
        album_obj = item.get('album') or {}
        image = item.get('image') or album_obj.get('image') or {}
        bit = item.get('maximum_bit_depth')
        rate = item.get('maximum_sampling_rate')
        track = {
            'source': 'qobuz', 'id': str(item.get('id') or ''),
            'title': item.get('title'), 'artist': artist,
            'album': album_obj.get('title') if isinstance(album_obj, dict) else '',
            'albumId': str(album_obj.get('id') or '') if isinstance(album_obj, dict) else '',
            'duration': item.get('duration'), 'track': item.get('track_number'),
            'disc': item.get('media_number'), 'isrc': item.get('isrc'),
            'explicit': bool(item.get('parental_warning')),
            'coverUrl': image.get('large') or image.get('small') or image.get('thumbnail'),
            'url': item.get('url') or '',
            'quality': f"{bit or '?'}-bit / {rate or '?'} kHz",
        }
        album = normalize_album(album_obj) if isinstance(album_obj, dict) else {'source': 'qobuz', 'artist': artist, 'title': track.get('album')}
        track.update(duplicate_state(album, [_qobuz_track_song(item, album)]))
        tracks.append(track)
    return tracks
