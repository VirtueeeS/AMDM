from pathlib import Path

path = Path('/opt/applemusicdecrypt/extras/telegram_bot/src/duplicate_album_guard.py')
text = path.read_text()

text = text.replace('import re\nimport sqlite3\nimport unicodedata\n', 'import hashlib\nimport json\nimport secrets\nimport urllib.parse\nimport urllib.request\nimport re\nimport sqlite3\nimport unicodedata\n')
text = text.replace('from extras.telegram_bot.src.db import DB_PATH\n\nLIBRARY_ROOT = Path("downloads")\n', 'from extras.telegram_bot.src.db import DB_PATH\n\nLIBRARY_ROOT = Path("downloads")\nNAVIDROME_CONFIG_PATH = Path("extras/telegram_bot/navidrome.json")\n')

anchor = '''def _match_library_dirs(artist: str, album: str) -> DuplicateAlbumMatch | None:
    artist_key = normalize_album_key(artist)
    album_key = normalize_album_key(album)
    if not artist_key or not album_key:
        return None
    for root in _candidate_library_roots():
        if not root.exists():
            continue
        for artist_dir in root.iterdir():
            if not artist_dir.is_dir() or not _same_album_artist(artist, artist_dir.name):
                continue
            for album_dir in artist_dir.iterdir():
                if album_dir.is_dir() and _same_album_title(album, album_dir.name):
                    source = "FutureEcho" if str(root).startswith("/mnt/webdav") else "下载库"
                    return DuplicateAlbumMatch(source, artist_dir.name, album_dir.name)
    return None


async def find_duplicate_album(artist: str | None, album: str | None) -> DuplicateAlbumMatch | None:
'''
insert = '''def _match_library_dirs(artist: str, album: str) -> DuplicateAlbumMatch | None:
    artist_key = normalize_album_key(artist)
    album_key = normalize_album_key(album)
    if not artist_key or not album_key:
        return None
    for root in _candidate_library_roots():
        if not root.exists():
            continue
        for artist_dir in root.iterdir():
            if not artist_dir.is_dir() or not _same_album_artist(artist, artist_dir.name):
                continue
            for album_dir in artist_dir.iterdir():
                if album_dir.is_dir() and _same_album_title(album, album_dir.name):
                    source = "FutureEcho" if str(root).startswith("/mnt/webdav") else "下载库"
                    return DuplicateAlbumMatch(source, artist_dir.name, album_dir.name)
    return None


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
    for payload in payloads:
        for item in _navidrome_album_candidates(payload):
            item_artist = item.get("artist") or item.get("displayArtist")
            item_album = item.get("name") or item.get("title")
            if _same_album_artist(artist, item_artist) and _same_album_title(album, item_album):
                return DuplicateAlbumMatch("FutureEcho/Navidrome", item_artist or artist, item_album or album)
    return None


async def find_duplicate_album(artist: str | None, album: str | None) -> DuplicateAlbumMatch | None:
'''
if anchor not in text:
    raise SystemExit('anchor not found')
text = text.replace(anchor, insert, 1)

old = '''    db_match = await asyncio.to_thread(_match_rows, artist or "", album or "")
    if db_match:
        return db_match
    return await asyncio.to_thread(_match_library_dirs, artist or "", album or "")
'''
new = '''    db_match = await asyncio.to_thread(_match_rows, artist or "", album or "")
    if db_match:
        return db_match
    library_match = await asyncio.to_thread(_match_library_dirs, artist or "", album or "")
    if library_match:
        return library_match
    return await asyncio.to_thread(_match_navidrome, artist or "", album or "")
'''
if old not in text:
    raise SystemExit('find_duplicate_album anchor not found')
text = text.replace(old, new, 1)

path.write_text(text)
print('navidrome duplicate source added')
