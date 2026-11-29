import hashlib
import json
import secrets
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from .exact import normalize_album_key

INDEX_DB = Path('/opt/amd-dashboard/cache/library_index.sqlite3')
NAVIDROME_CONFIG = Path('/opt/amd-dashboard/navidrome.json')
_navidrome_cache = {'ts': 0, 'albums': None, 'by_album': None}
NAVIDROME_CACHE_TTL = 300
_mem_index = {'key': None, 'data': None}
_mem_index_lock = threading.Lock()
_navidrome_cache_lock = threading.Lock()


def _invalidate_mem_index():
    with _mem_index_lock:
        _mem_index['key'] = None
        _mem_index['data'] = None


def ensure_index(conn):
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
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_isrc_index_isrc ON library_isrc_index(isrc)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_isrc_index_barcode ON library_isrc_index(barcode)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_isrc_index_apple_track_id ON library_isrc_index(apple_track_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_isrc_index_qobuz_track_id ON library_isrc_index(qobuz_track_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_library_isrc_index_artist_album ON library_isrc_index(artist, album)")
    conn.execute("CREATE TABLE IF NOT EXISTS library_index_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)")


def import_rows(rows, generated_at=None):
    INDEX_DB.parent.mkdir(parents=True, exist_ok=True)
    now = int(time.time())
    with sqlite3.connect(INDEX_DB, timeout=30) as conn:
        ensure_index(conn)
        conn.execute("DELETE FROM library_isrc_index")
        conn.executemany(
            """
            INSERT OR REPLACE INTO library_isrc_index(
                path,root,source,artist,album,title,isrc,apple_track_id,apple_album_id,
                qobuz_track_id,qobuz_album_id,barcode,mtime,size,indexed_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            [(
                row.get('path') or '', row.get('root') or '', row.get('source') or '', row.get('artist') or '', row.get('album') or '', row.get('title'),
                row.get('isrc'), row.get('apple_track_id'), row.get('apple_album_id'), row.get('qobuz_track_id'), row.get('qobuz_album_id'), row.get('barcode'),
                int(row.get('mtime') or 0), int(row.get('size') or 0), int(row.get('indexed_at') or now),
            ) for row in rows if row.get('path')]
        )
        conn.execute("INSERT OR REPLACE INTO library_index_meta(key,value) VALUES('synced_at',?)", (str(now),))
        conn.execute("INSERT OR REPLACE INTO library_index_meta(key,value) VALUES('generated_at',?)", (str(int(generated_at or now)),))
    _invalidate_mem_index()
    return {'ok': True, 'rows': len(rows), 'syncedAt': now}


def _get_mem_index():
    if not INDEX_DB.exists():
        return None
    try:
        st = INDEX_DB.stat()
    except OSError:
        return None
    cache_key = (str(INDEX_DB), st.st_mtime_ns, st.st_size)
    with _mem_index_lock:
        if _mem_index['key'] == cache_key and _mem_index['data'] is not None:
            return _mem_index['data']
    by_col = {'isrc': {}, 'apple_track_id': {}, 'qobuz_track_id': {}, 'barcode': {}}
    by_album_key = {}
    try:
        with sqlite3.connect(f'file:{INDEX_DB}?mode=ro', uri=True, timeout=5) as conn:
            cur = conn.execute(
                "SELECT source,artist,album,isrc,apple_track_id,qobuz_track_id,barcode "
                "FROM library_isrc_index ORDER BY indexed_at DESC LIMIT 50000"
            )
            for idx, (source, artist, album, isrc, apple_id, qobuz_id, barcode) in enumerate(cur):
                norm_artist = normalize_album_key(artist)
                info = (source or '', artist or '', album or '', norm_artist)
                if isrc:
                    lst = by_col['isrc'].setdefault(str(isrc).strip(), [])
                    if len(lst) < 50:
                        lst.append(info)
                if apple_id:
                    lst = by_col['apple_track_id'].setdefault(str(apple_id).strip(), [])
                    if len(lst) < 50:
                        lst.append(info)
                if qobuz_id:
                    lst = by_col['qobuz_track_id'].setdefault(str(qobuz_id).strip(), [])
                    if len(lst) < 50:
                        lst.append(info)
                if barcode:
                    lst = by_col['barcode'].setdefault(str(barcode).strip(), [])
                    if len(lst) < 50:
                        lst.append(info)
                if idx < 20000 and norm_artist:
                    norm_album = normalize_album_key(album)
                    if norm_album:
                        by_album_key.setdefault(norm_album, []).append(info)
    except Exception:
        return None
    data = {'by_col': by_col, 'by_album_key': by_album_key}
    with _mem_index_lock:
        _mem_index['key'] = cache_key
        _mem_index['data'] = data
    return data


def _same_artist(left, right):
    left_key = normalize_album_key(left)
    right_key = normalize_album_key(right)
    return bool(left_key and right_key and (left_key == right_key or left_key in right_key or right_key in left_key))


def _same_artist_key(left_key, right_key):
    return bool(left_key and right_key and (left_key == right_key or left_key in right_key or right_key in left_key))


def _match_identity(artist, column, value, match_name, require_artist=False):
    target = str(value or '').strip()
    if not target:
        return None
    idx = _get_mem_index()
    if idx is None:
        return None
    rows = (idx['by_col'].get(column) or {}).get(target) or []
    if not rows:
        return None
    artist_key = normalize_album_key(artist)
    fallback = None
    for source, row_artist, row_album, row_artist_key in rows:
        match = {'exists': True, 'existsSource': source, 'existsArtist': row_artist, 'existsAlbum': row_album, 'existsMatch': match_name}
        if _same_artist_key(artist_key, row_artist_key):
            return match
        if fallback is None:
            fallback = match
    if require_artist and len(rows) != 1:
        return None
    return fallback


def _match_album_artist(artist, album):
    artist_key = normalize_album_key(artist)
    album_key = normalize_album_key(album)
    if not artist_key or not album_key:
        return None
    idx = _get_mem_index()
    if idx is None:
        return None
    for source, row_artist, row_album, row_artist_key in idx['by_album_key'].get(album_key) or ():
        if _same_artist_key(artist_key, row_artist_key):
            return {'exists': True, 'existsSource': source, 'existsArtist': row_artist, 'existsAlbum': row_album, 'existsMatch': 'album_artist'}
    return None


def _load_navidrome_config():
    if not NAVIDROME_CONFIG.exists():
        return None
    try:
        cfg = json.loads(NAVIDROME_CONFIG.read_text())
    except Exception:
        return None
    if not cfg.get('enabled', True):
        return None
    cfg['url'] = (cfg.get('url') or '').rstrip('/')
    if not all(cfg.get(key) for key in ('url', 'username', 'password')):
        return None
    cfg.setdefault('api_version', '1.16.1')
    cfg.setdefault('client', 'amd-dashboard')
    return cfg


def _navidrome_params(cfg, extra=None):
    salt = secrets.token_hex(6)
    token = hashlib.md5((cfg['password'] + salt).encode()).hexdigest()
    params = {
        'u': cfg['username'],
        't': token,
        's': salt,
        'v': cfg.get('api_version', '1.16.1'),
        'c': cfg.get('client', 'amd-dashboard'),
        'f': 'json',
    }
    if extra:
        params.update(extra)
    return params


def _navidrome_call(cfg, method, params=None):
    query = urllib.parse.urlencode(_navidrome_params(cfg, params or {}))
    url = f"{cfg['url']}/rest/{method}.view?{query}"
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=15) as response:
        data = json.loads(response.read().decode())
    sub = data.get('subsonic-response') or {}
    if sub.get('status') != 'ok':
        return {}
    return sub


def _build_navidrome_album_map(albums):
    by_album = {}
    for item in albums:
        album_key = normalize_album_key(item.get('album'))
        artist_key = normalize_album_key(item.get('artist'))
        if album_key and artist_key:
            by_album.setdefault(album_key, []).append((artist_key, item))
    return by_album


def _get_navidrome_albums():
    now = time.time()
    with _navidrome_cache_lock:
        if _navidrome_cache['albums'] and now - _navidrome_cache['ts'] < NAVIDROME_CACHE_TTL:
            return _navidrome_cache['albums']

    cfg = _load_navidrome_config()
    if not cfg:
        return []

    try:
        albums = []
        seen = set()
        for method, params in [
            ('getAlbumList2', {'type': 'newest', 'size': 500}),
            ('getAlbumList2', {'type': 'recent', 'size': 500}),
            ('getAlbumList2', {'type': 'alphabeticalByName', 'size': 500}),
        ]:
            try:
                result = _navidrome_call(cfg, method, params)
                items = (result.get('albumList2') or {}).get('album') or []
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    aid = item.get('id') or ''
                    if aid in seen:
                        continue
                    seen.add(aid)
                    albums.append({
                        'artist': item.get('artist') or item.get('displayArtist') or '',
                        'album': item.get('name') or item.get('title') or '',
                        'id': aid,
                    })
            except Exception:
                continue

        by_album = _build_navidrome_album_map(albums)
        with _navidrome_cache_lock:
            _navidrome_cache['ts'] = now
            _navidrome_cache['albums'] = albums
            _navidrome_cache['by_album'] = by_album
        return albums
    except Exception:
        with _navidrome_cache_lock:
            return _navidrome_cache['albums'] or []


def _match_navidrome(artist, album):
    artist_key = normalize_album_key(artist)
    album_key = normalize_album_key(album)
    if not artist_key or not album_key:
        return None

    navidrome_albums = _get_navidrome_albums()
    with _navidrome_cache_lock:
        by_album = _navidrome_cache.get('by_album')
    if by_album is None and navidrome_albums:
        by_album = _build_navidrome_album_map(navidrome_albums)
        with _navidrome_cache_lock:
            _navidrome_cache['by_album'] = by_album
    for item_artist_key, item in (by_album or {}).get(album_key) or ():
        if _same_artist_key(artist_key, item_artist_key):
            return {'exists': True, 'existsSource': 'Navidrome', 'existsArtist': item['artist'], 'existsAlbum': item['album'], 'existsMatch': 'navidrome'}
    return None


def duplicate_state(album, songs=None):
    artist = album.get('artist') or ''
    for song in songs or []:
        isrc = str(song.get('isrc') or '').strip().upper()
        match = _match_identity(song.get('artist') or artist, 'isrc', isrc, 'isrc')
        if match:
            return match
        source = song.get('source') or album.get('source')
        if source == 'apple_music':
            match = _match_identity(song.get('artist') or artist, 'apple_track_id', song.get('id'), 'apple_track_id')
        elif source == 'qobuz':
            match = _match_identity(song.get('artist') or artist, 'qobuz_track_id', song.get('id'), 'qobuz_track_id')
        else:
            match = None
        if match:
            return match
    match = _match_identity(artist, 'barcode', album.get('barcode'), 'barcode', require_artist=True)
    if match:
        return match
    match = _match_album_artist(artist, album.get('title'))
    if match:
        return match
    match = _match_navidrome(artist, album.get('title'))
    if match:
        return match
    return {'exists': False, 'existsSource': None}


def track_duplicate_state(song, album=None):
    song = song or {}
    album = album or {}
    artist = song.get('artist') or album.get('artist') or ''
    isrc = str(song.get('isrc') or '').strip().upper()
    match = _match_identity(artist, 'isrc', isrc, 'isrc')
    if match:
        return match
    source = song.get('source') or album.get('source')
    if source == 'apple_music':
        match = _match_identity(artist, 'apple_track_id', song.get('id'), 'apple_track_id')
    elif source == 'qobuz':
        match = _match_identity(artist, 'qobuz_track_id', song.get('id'), 'qobuz_track_id')
    else:
        match = None
    if match:
        return match
    return {'exists': False, 'existsSource': None}


def apply_track_duplicate_state(song, album=None):
    song.update(track_duplicate_state(song, album))
    return song


def apply_duplicate_state(album, songs=None):
    album.update(duplicate_state(album, songs))
    return album
