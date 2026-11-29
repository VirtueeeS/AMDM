from pathlib import Path

path = Path('/opt/applemusicdecrypt/extras/telegram_bot/src/duplicate_album_guard.py')
text = path.read_text()

if 'def _unique_album_match(' not in text:
    helper = r'''
def _unique_album_match(matches: list[DuplicateAlbumMatch]) -> DuplicateAlbumMatch | None:
    unique = {}
    for match in matches:
        key = normalize_album_key(match.album)
        if key:
            unique[key] = match
    return next(iter(unique.values())) if len(unique) == 1 else None

'''
    text = text.replace('\ndef _match_rows(artist: str, album: str) -> DuplicateAlbumMatch | None:\n', '\n' + helper + 'def _match_rows(artist: str, album: str) -> DuplicateAlbumMatch | None:\n', 1)

old_rows = r'''def _match_rows(artist: str, album: str) -> DuplicateAlbumMatch | None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT storefront, artist, album, title, status
            FROM task_runs
            WHERE album IS NOT NULL
            ORDER BY updated_at DESC
            LIMIT 1000
            """
        )
        for row in cursor.fetchall():
            if not _is_completed_status(row["status"]):
                continue
            row_artist = row["artist"]
            row_album = row["album"] or row["title"]
            if _same_album_artist(artist, row_artist) and _same_album_title(album, row_album):
                return DuplicateAlbumMatch(row["storefront"] or "下载库", row_artist or artist, row_album or album)
    return None
'''
new_rows = r'''def _match_rows(artist: str, album: str) -> DuplicateAlbumMatch | None:
    album_only_matches = []
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT storefront, artist, album, title, status
            FROM task_runs
            WHERE album IS NOT NULL
            ORDER BY updated_at DESC
            LIMIT 1000
            """
        )
        for row in cursor.fetchall():
            if not _is_completed_status(row["status"]):
                continue
            row_artist = row["artist"]
            row_album = row["album"] or row["title"]
            if not _same_album_title(album, row_album):
                continue
            match = DuplicateAlbumMatch(row["storefront"] or "下载库", row_artist or artist, row_album or album)
            if _same_album_artist(artist, row_artist):
                return match
            album_only_matches.append(match)
    return _unique_album_match(album_only_matches)
'''
if old_rows not in text:
    raise SystemExit('_match_rows block not found')
text = text.replace(old_rows, new_rows, 1)

old_lib = r'''def _match_library_dirs(artist: str, album: str) -> DuplicateAlbumMatch | None:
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
'''
new_lib = r'''def _match_library_dirs(artist: str, album: str) -> DuplicateAlbumMatch | None:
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
    return _unique_album_match(album_only_matches)
'''
if old_lib not in text:
    raise SystemExit('_match_library_dirs block not found')
text = text.replace(old_lib, new_lib, 1)

old_nav = r'''    for payload in payloads:
        for item in _navidrome_album_candidates(payload):
            item_artist = item.get("artist") or item.get("displayArtist")
            item_album = item.get("name") or item.get("title")
            if _same_album_artist(artist, item_artist) and _same_album_title(album, item_album):
                return DuplicateAlbumMatch("FutureEcho/Navidrome", item_artist or artist, item_album or album)
    return None
'''
new_nav = r'''    album_only_matches = []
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
    return _unique_album_match(album_only_matches)
'''
if old_nav not in text:
    raise SystemExit('_match_navidrome tail block not found')
text = text.replace(old_nav, new_nav, 1)

path.write_text(text)
print('duplicate album unique-title fallback patched')
