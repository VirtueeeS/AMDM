import json
import time
import urllib.error
import urllib.parse
import urllib.request
from ..exact import matches_exact_query, normalize_album_key
from ..index import apply_duplicate_state, apply_track_duplicate_state, duplicate_state

BASE_URL = 'https://api.deezer.com/'
_CACHE = {}
_CACHE_TTL = 600
_TIMEOUT = 15



def _title_matches_query(query, title):
    query_key = normalize_album_key(query)
    title_key = normalize_album_key(title)
    return bool(query_key and title_key and (query_key == title_key or query_key in title_key or title_key in query_key))


def _cache_key(path, params):
    return path + '?' + urllib.parse.urlencode(sorted((str(k), str(v)) for k, v in params.items()))


def _cache_get(key):
    item = _CACHE.get(key)
    if not item:
        return None
    expires_at, value = item
    if expires_at < time.time():
        _CACHE.pop(key, None)
        return None
    return value


def _cache_set(key, value, ttl=_CACHE_TTL):
    _CACHE[key] = (time.time() + ttl, value)
    return value


def _api(path, params=None):
    params = dict(params or {})
    key = _cache_key(path, params)
    cached = _cache_get(key)
    if cached is not None:
        return cached
    url = BASE_URL + path.lstrip('/')
    if params:
        url += '?' + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            payload = json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f'Deezer API HTTP {e.code}: {e.reason}')
    except (urllib.error.URLError, TimeoutError) as e:
        raise RuntimeError(f'Deezer API 网络错误: {str(e)[:180]}')
    if isinstance(payload, dict) and payload.get('error'):
        err = payload.get('error') or {}
        raise RuntimeError(str(err.get('message') or err)[:180])
    return _cache_set(key, payload)


def _image(item):
    return item.get('cover_xl') or item.get('cover_big') or item.get('cover_medium') or item.get('picture_xl') or item.get('picture_big') or item.get('picture_medium') or ''


def normalize_album(item):
    artist = item.get('artist') or {}
    release_date = item.get('release_date') or ''
    return {
        'source': 'deezer', 'id': str(item.get('id') or ''),
        'title': item.get('title') or item.get('title_short') or item.get('name'),
        'artist': artist.get('name') if isinstance(artist, dict) else item.get('artist_name'),
        'url': item.get('link') or (f"https://www.deezer.com/album/{item.get('id')}" if item.get('id') else ''),
        'coverUrl': _image(item), 'year': release_date[:4], 'releaseDate': release_date,
        'trackCount': item.get('nb_tracks') or item.get('trackCount'),
        'quality': 'Deezer FLAC', 'barcode': item.get('upc'), 'label': item.get('label'),
    }


def _track_album(item):
    album = item.get('album') or {}
    artist = item.get('artist') or {}
    if isinstance(album, dict) and album.get('id'):
        row = dict(album)
        row.setdefault('artist', artist)
        return normalize_album(row)
    return None


def _deezer_track_song(item, album=None):
    artist = item.get('artist') or {}
    album = album or {}
    return {
        'source': 'deezer', 'id': str(item.get('id') or ''), 'title': item.get('title'),
        'artist': artist.get('name') if isinstance(artist, dict) else album.get('artist'),
        'album': album.get('title'), 'isrc': item.get('isrc'), 'track': item.get('track_position'),
        'disc': item.get('disk_number'), 'duration': item.get('duration'), 'releaseDate': album.get('releaseDate'),
        'quality': album.get('quality'), 'explicit': bool(item.get('explicit_lyrics')),
    }


def _deezer_album_songs(album_id, album=None):
    data = _api(f'album/{album_id}/tracks')
    return [_deezer_track_song(item, album) for item in data.get('data') or []]


def search_albums(query, limit=6):
    data = _api('search/album', {'q': query, 'limit': int(limit)})
    albums = []
    for item in data.get('data') or []:
        album = normalize_album(item)
        if (album.get('trackCount') or 0) == 1 and album.get('id'):
            try:
                apply_duplicate_state(album, _deezer_album_songs(album.get('id'), album))
            except Exception:
                apply_duplicate_state(album)
        else:
            apply_duplicate_state(album)
        albums.append(album)
    return albums


def search_tracks(query, limit=30):
    data = _api('search/track', {'q': query, 'limit': int(limit)})
    out = []
    for item in data.get('data') or []:
        artist = (item.get('artist') or {}).get('name')
        if not matches_exact_query(query, artist, item.get('title')):
            continue
        album = _track_album(item)
        if album:
            apply_duplicate_state(album, [_deezer_track_song(item, album)])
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
    data = _api('search/artist', {'q': query, 'limit': int(limit)})
    artists = []
    for item in data.get('data') or []:
        artists.append({
            'source': 'deezer', 'id': str(item.get('id') or ''), 'name': item.get('name'),
            'url': item.get('link') or '', 'genre': '', 'coverUrl': _image(item),
            'albumCount': item.get('nb_album'),
        })
    return artists


def artist_albums(artist_id, limit=8):
    data = _api(f'artist/{artist_id}/albums', {'limit': int(limit)})
    return [normalize_album(item) for item in (data.get('data') or [])[:limit]]


def detail(album_id):
    payload = _api(f'album/{album_id}')
    album = normalize_album(payload)
    songs = []
    for item in ((payload.get('tracks') or {}).get('data') or []):
        song = _deezer_track_song(item, album)
        song['url'] = item.get('link') or (f"https://www.deezer.com/track/{item.get('id')}" if item.get('id') else '')
        apply_track_duplicate_state(song, album)
        songs.append(song)
    apply_duplicate_state(album, songs)
    return {'ok': True, 'album': album, 'songs': songs}


def search_tracks_normalized(query, limit=10):
    data = _api('search/track', {'q': query, 'limit': int(limit)})
    tracks = []
    for item in data.get('data') or []:
        if not _title_matches_query(query, item.get('title')):
            continue
        artist = item.get('artist') or {}
        album = item.get('album') or {}
        track = {
            'source': 'deezer', 'id': str(item.get('id') or ''),
            'title': item.get('title'), 'artist': artist.get('name') if isinstance(artist, dict) else '',
            'album': album.get('title') if isinstance(album, dict) else '',
            'albumId': str(album.get('id') or '') if isinstance(album, dict) else '',
            'duration': item.get('duration'), 'track': item.get('track_position'), 'disc': item.get('disk_number'),
            'isrc': item.get('isrc'), 'explicit': bool(item.get('explicit_lyrics')),
            'coverUrl': _image(album) if isinstance(album, dict) else '',
            'url': item.get('link') or '', 'quality': 'Deezer FLAC',
        }
        album_state = _track_album(item) or {'source': 'deezer', 'artist': track.get('artist'), 'title': track.get('album')}
        track.update(duplicate_state(album_state, [_deezer_track_song(item, album_state)]))
        tracks.append(track)
    return tracks
