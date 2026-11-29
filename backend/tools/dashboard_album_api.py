#!/usr/bin/env python3
import argparse
import asyncio
import configparser
import httpx
import json
import m3u8
import regex
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from extras.telegram_bot.src.duplicate_album_guard import find_duplicate_album, find_duplicate_candidate, find_duplicate_track_candidate, normalize_album_key

AM_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Origin": "https://music.apple.com",
}


def emit(data):
    print(json.dumps(data, ensure_ascii=False, separators=(",", ":")))


def artwork_url(artwork, size=600):
    url = (artwork or {}).get("url") or ""
    return url.replace("{w}x{h}", f"{size}x{size}") if url else ""


def am_token():
    with httpx.Client(timeout=20, follow_redirects=True) as client:
        html = client.get("https://music.apple.com").text
        js = regex.findall(r"/assets/index~[^/]+\.js", html)[0]
        return regex.search(r"eyJh([^\"]*)", client.get("https://music.apple.com" + js).text)[0]


async def duplicate_state(artist, album):
    match = await find_duplicate_album(artist, album)
    if not match:
        return {"exists": False, "existsSource": None}
    return {"exists": True, "existsSource": match.source, "existsArtist": match.artist, "existsAlbum": match.album}


async def duplicate_state_layered(artist, album, songs=None, barcode=None, source=None, source_album_id=None):
    match = await find_duplicate_candidate(artist, album, songs or [], barcode, source, source_album_id)
    if not match:
        return {"exists": False, "existsSource": None}
    state = {"exists": True, "existsSource": match.source, "existsArtist": match.artist, "existsAlbum": match.album}
    if match.match:
        state["existsMatch"] = match.match
    return state


async def duplicate_track_state(track):
    match = await find_duplicate_track_candidate(track or {})
    if not match:
        return {"exists": False, "existsSource": None}
    state = {"exists": True, "existsSource": match.source, "existsArtist": match.artist, "existsAlbum": match.album}
    if match.match:
        state["existsMatch"] = match.match
    return state


def am_quality_label(traits):
    traits = set(traits or [])
    parts = []
    if "lossless" in traits:
        parts.append("Lossless / ALAC")
    if "hi-res-lossless" in traits:
        parts.append("Hi-Res Lossless")
    if "atmos" in traits or "spatial" in traits:
        parts.append("Dolby Atmos / Spatial")
    if "lossy-stereo" in traits:
        parts.append("AAC")
    return " · ".join(parts) or "待详情确认"


def matches_exact_query(query, artist, title):
    query_key = normalize_album_key(query)
    artist_key = normalize_album_key(artist)
    title_key = normalize_album_key(title)
    if not query_key or not artist_key or not title_key:
        return False
    if query_key in {artist_key + title_key, title_key + artist_key}:
        return True
    if query_key.startswith(artist_key):
        rest = query_key[len(artist_key):]
        return bool(rest and (rest == title_key or rest in title_key or title_key in rest))
    if query_key.endswith(artist_key):
        rest = query_key[:-len(artist_key)]
        return bool(rest and (rest == title_key or rest in title_key or title_key in rest))
    return artist_key in query_key and title_key in query_key


def dedupe_albums(albums, limit):
    seen = set()
    out = []
    for album in albums:
        key = f"{album.get('source')}:{album.get('id')}"
        if not album.get('id') or key in seen:
            continue
        seen.add(key)
        out.append(album)
        if len(out) >= limit:
            break
    return out


def normalize_am_album(item, storefront):
    attrs = item.get("attributes") or {}
    return {
        "source": "apple_music",
        "id": item.get("id"),
        "storefront": storefront,
        "title": attrs.get("name"),
        "artist": attrs.get("artistName"),
        "url": attrs.get("url"),
        "coverUrl": artwork_url(attrs.get("artwork")),
        "year": (attrs.get("releaseDate") or "")[:4],
        "releaseDate": attrs.get("releaseDate"),
        "trackCount": attrs.get("trackCount"),
        "audioTraits": attrs.get("audioTraits") or [],
        "copyright": attrs.get("copyright"),
        "barcode": attrs.get("upc"),
        "quality": am_quality_label(attrs.get("audioTraits") or []),
    }


async def hydrate_am_album(album, storefront, language):
    if (album.get("trackCount") or 0) == 1 and album.get("id"):
        try:
            detail = await am_detail(album.get("id"), storefront, language)
            album.update(detail.get("album") or {})
        except Exception:
            album.update(await duplicate_state_layered(album.get("artist"), album.get("title"), barcode=album.get("barcode"), source=album.get("source"), source_album_id=album.get("id")))
    else:
        album.update(await duplicate_state_layered(album.get("artist"), album.get("title"), barcode=album.get("barcode"), source=album.get("source"), source_album_id=album.get("id")))
    return album


async def search_am(query, limit, storefront, language):
    headers = dict(AM_HEADERS)
    headers["Authorization"] = "Bearer " + am_token()
    params = {"term": query, "types": "albums", "limit": str(limit), "l": language}
    async with httpx.AsyncClient(timeout=25, follow_redirects=True, headers=headers) as client:
        resp = await client.get(f"https://amp-api-edge.music.apple.com/v1/catalog/{storefront}/search", params=params)
        resp.raise_for_status()
        rows = (resp.json().get("results") or {}).get("albums", {}).get("data") or []
    out = []
    for item in rows:
        out.append(await hydrate_am_album(normalize_am_album(item, storefront), storefront, language))
    return out


async def search_am_songs(query, limit, storefront, language):
    headers = dict(AM_HEADERS)
    headers["Authorization"] = "Bearer " + am_token()
    params = {"term": query, "types": "songs", "limit": str(limit), "l": language}
    async with httpx.AsyncClient(timeout=25, follow_redirects=True, headers=headers) as client:
        resp = await client.get(f"https://amp-api-edge.music.apple.com/v1/catalog/{storefront}/search", params=params)
        resp.raise_for_status()
        rows = (resp.json().get("results") or {}).get("songs", {}).get("data") or []
    out = []
    for item in rows:
        attrs = item.get("attributes") or {}
        if not matches_exact_query(query, attrs.get("artistName"), attrs.get("name")):
            continue
        album_id = attrs.get("albumId")
        if not album_id:
            continue
        try:
            detail = await am_detail(album_id, storefront, language)
            album = detail.get("album") or {}
            if album:
                out.append(album)
        except Exception:
            continue
    return out


async def search_am_exact(query, limit, storefront, language):
    albums = await search_am(query, limit, storefront, language)
    exact_albums = [album for album in albums if matches_exact_query(query, album.get("artist"), album.get("title"))]
    return dedupe_albums(exact_albums or albums, limit)


QOBUZ_BOOTSTRAP = r'''
import json, sys
from pathlib import Path
from qobuz_dl.qopy import Client
import tomllib
accounts = tomllib.loads(Path('/opt/applemusicdecrypt/extras/telegram_bot/music_accounts.toml').read_text(encoding='utf-8'))
qobuz = accounts.get('qobuz') or {}
email = str(qobuz.get('email') or '')
token = str(qobuz.get('auth_token') or qobuz.get('user_auth_token') or '')
password = token if token else str(qobuz.get('password') or '')
app_id = str(qobuz.get('app_id') or '')
secrets = [s for s in str(qobuz.get('secrets') or '').split(',') if s]
client=Client(email,password,app_id,secrets,user_auth_token=token,force_english=False)
'''


def run_qobuz_python(code, *args):
    proc = subprocess.run(
        ["/opt/qobuz-dl-venv/bin/python", "-c", code, *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=90,
        check=False,
    )
    marker = "__DASHBOARD_QOBUZ__"
    for line in reversed((proc.stdout or "").splitlines()):
        if line.startswith(marker):
            return json.loads(line.removeprefix(marker))
    raise RuntimeError("qobuz metadata unavailable")


def normalize_qobuz_album(item):
    artist = item.get("artist") or {}
    image = item.get("image") or {}
    bit = item.get("maximum_bit_depth")
    rate = item.get("maximum_sampling_rate")
    return {
        "source": "qobuz",
        "id": str(item.get("id") or item.get("qobuz_id") or ""),
        "qobuzId": item.get("qobuz_id"),
        "title": item.get("title") or item.get("name"),
        "artist": artist.get("name") if isinstance(artist, dict) else item.get("artist_name"),
        "url": item.get("url") or (f"https://open.qobuz.com/album/{item.get('id')}" if item.get("id") else ""),
        "coverUrl": image.get("large") or image.get("small") or image.get("thumbnail"),
        "year": (item.get("release_date_original") or "")[:4],
        "releaseDate": item.get("release_date_original") or item.get("release_date_download"),
        "trackCount": item.get("tracks_count"),
        "quality": f"{bit or '?'}-bit / {rate or '?'} kHz",
        "maximumBitDepth": bit,
        "maximumSamplingRate": rate,
        "hires": bool(item.get("hires") or item.get("hires_streamable")),
        "label": (item.get("label") or {}).get("name") if isinstance(item.get("label"), dict) else None,
        "barcode": item.get("upc") or item.get("barcode"),
    }


def qobuz_quality_rank(album):
    return (album.get("maximumBitDepth") or 0, album.get("maximumSamplingRate") or 0, album.get("trackCount") or 0)


async def hydrate_qobuz_album(album):
    if (album.get("trackCount") or 0) == 1 and album.get("id"):
        try:
            detail = await qobuz_detail(album.get("id"))
            album.update(detail.get("album") or {})
        except Exception:
            album.update(await duplicate_state_layered(album.get("artist"), album.get("title"), barcode=album.get("barcode"), source=album.get("source"), source_album_id=album.get("id")))
    else:
        album.update(await duplicate_state_layered(album.get("artist"), album.get("title"), barcode=album.get("barcode"), source=album.get("source"), source_album_id=album.get("id")))
    return album


async def search_qobuz(query, limit):
    code = QOBUZ_BOOTSTRAP + """
res=client.search_albums(sys.argv[1], limit=int(sys.argv[2]))
print('__DASHBOARD_QOBUZ__' + json.dumps(res, ensure_ascii=False))
"""
    data = run_qobuz_python(code, query, str(limit))
    rows = ((data or {}).get("albums") or {}).get("items") or []
    albums = [normalize_qobuz_album(item) for item in rows]
    albums.sort(key=qobuz_quality_rank, reverse=True)
    out = []
    for album in albums[:limit]:
        out.append(await hydrate_qobuz_album(album))
    return out


async def search_qobuz_tracks(query, limit):
    code = QOBUZ_BOOTSTRAP + """
res=client.search_tracks(sys.argv[1], limit=int(sys.argv[2]))
print('__DASHBOARD_QOBUZ__' + json.dumps(res, ensure_ascii=False))
"""
    data = run_qobuz_python(code, query, str(limit))
    rows = ((data or {}).get("tracks") or {}).get("items") or []
    out = []
    for item in rows:
        perf = item.get("performer") or item.get("artist") or {}
        artist = perf.get("name") if isinstance(perf, dict) else item.get("artist_name")
        if not matches_exact_query(query, artist, item.get("title")):
            continue
        album_obj = item.get("album") or {}
        if isinstance(album_obj, dict) and album_obj.get("id"):
            out.append(await hydrate_qobuz_album(normalize_qobuz_album(album_obj)))
    return out


async def search_qobuz_exact(query, limit):
    albums = await search_qobuz(query, limit)
    exact_albums = [album for album in albums if matches_exact_query(query, album.get("artist"), album.get("title"))]
    return dedupe_albums(exact_albums or albums, limit)


DEEZER_BASE_URL = "https://api.deezer.com"


async def deezer_api(path, params=None):
    async with httpx.AsyncClient(timeout=15, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"}) as client:
        resp = await client.get(f"{DEEZER_BASE_URL}/{path.lstrip('/')}", params=params or {})
        resp.raise_for_status()
        payload = resp.json()
    if isinstance(payload, dict) and payload.get("error"):
        err = payload.get("error") or {}
        raise RuntimeError(str(err.get("message") or err)[:180])
    return payload


def deezer_image(item):
    return item.get("cover_xl") or item.get("cover_big") or item.get("cover_medium") or item.get("picture_xl") or item.get("picture_big") or item.get("picture_medium") or ""


def normalize_deezer_album(item):
    artist = item.get("artist") or {}
    release_date = item.get("release_date") or ""
    return {
        "source": "deezer",
        "id": str(item.get("id") or ""),
        "title": item.get("title") or item.get("title_short") or item.get("name"),
        "artist": artist.get("name") if isinstance(artist, dict) else item.get("artist_name"),
        "url": item.get("link") or (f"https://www.deezer.com/album/{item.get('id')}" if item.get("id") else ""),
        "coverUrl": deezer_image(item),
        "year": release_date[:4],
        "releaseDate": release_date,
        "trackCount": item.get("nb_tracks") or item.get("trackCount"),
        "quality": "Deezer FLAC",
        "barcode": item.get("upc"),
        "label": item.get("label"),
    }


async def hydrate_deezer_album(album):
    album.update(await duplicate_state_layered(album.get("artist"), album.get("title"), barcode=album.get("barcode"), source=album.get("source"), source_album_id=album.get("id")))
    return album


async def search_deezer(query, limit):
    data = await deezer_api("search/album", {"q": query, "limit": str(limit)})
    out = []
    for item in (data.get("data") or [])[:limit]:
        out.append(await hydrate_deezer_album(normalize_deezer_album(item)))
    return out


async def search_deezer_exact(query, limit):
    albums = await search_deezer(query, max(int(limit), 30))
    exact_albums = [album for album in albums if matches_exact_query(query, album.get("artist"), album.get("title"))]
    return dedupe_albums(exact_albums or albums, limit)


async def deezer_detail(album_id):
    payload = await deezer_api(f"album/{album_id}")
    album = normalize_deezer_album(payload)
    songs = []
    for item in ((payload.get("tracks") or {}).get("data") or []):
        artist = (item.get("artist") or {}).get("name") or album.get("artist")
        score = metadata_score([item.get("title"), artist, album.get("title"), item.get("isrc"), item.get("track_position"), item.get("disk_number"), album.get("coverUrl")])
        song = {
            "source": "deezer",
            "id": str(item.get("id") or ""),
            "title": item.get("title"),
            "artist": artist,
            "album": album.get("title"),
            "duration": item.get("duration"),
            "track": item.get("track_position"),
            "disc": item.get("disk_number"),
            "isrc": item.get("isrc"),
            "releaseDate": album.get("releaseDate"),
            "explicit": bool(item.get("explicit_lyrics")),
            "quality": album.get("quality"),
            "metadataScore": score,
            "url": item.get("link") or (f"https://www.deezer.com/track/{item.get('id')}" if item.get("id") else ""),
        }
        song.update(await duplicate_track_state(song))
        songs.append(song)
    album.update(await duplicate_state_layered(album.get("artist"), album.get("title"), songs, album.get("barcode"), album.get("source"), album.get("id")))
    return {"ok": True, "album": album, "songs": songs}


def metadata_score(fields):
    total = len(fields)
    ok = sum(1 for value in fields if value not in (None, "", [], {}))
    return {"filled": ok, "total": total, "percent": round(ok * 100 / total) if total else 0}


async def am_detail(album_id, storefront, language):
    headers = dict(AM_HEADERS)
    headers["Authorization"] = "Bearer " + am_token()
    params = {"include": "tracks,artists,record-labels", "l": language}
    async with httpx.AsyncClient(timeout=25, follow_redirects=True, headers=headers) as client:
        resp = await client.get(f"https://amp-api-edge.music.apple.com/v1/catalog/{storefront}/albums/{album_id}", params=params)
        resp.raise_for_status()
        album_data = (resp.json().get("data") or [{}])[0]
    album = normalize_am_album(album_data, storefront)
    tracks = (((album_data.get("relationships") or {}).get("tracks") or {}).get("data") or [])
    songs = []
    for track in tracks:
        attrs = track.get("attributes") or {}
        traits = attrs.get("audioTraits") or album.get("audioTraits") or []
        score = metadata_score([attrs.get("name"), attrs.get("artistName"), attrs.get("albumName") or album.get("title"), attrs.get("isrc"), attrs.get("trackNumber"), attrs.get("discNumber"), attrs.get("artwork") or album.get("coverUrl")])
        song = {
            "id": track.get("id"),
            "source": "apple_music",
            "title": attrs.get("name"),
            "artist": attrs.get("artistName"),
            "album": attrs.get("albumName") or album.get("title"),
            "duration": attrs.get("durationInMillis"),
            "track": attrs.get("trackNumber"),
            "disc": attrs.get("discNumber"),
            "isrc": attrs.get("isrc"),
            "releaseDate": attrs.get("releaseDate") or album.get("releaseDate"),
            "explicit": attrs.get("contentRating") == "explicit",
            "quality": am_quality_label(traits),
            "metadataScore": score,
            "url": attrs.get("url") or "",
        }
        song.update(await duplicate_track_state(song))
        songs.append(song)
    album.update(await duplicate_state_layered(album.get("artist"), album.get("title"), songs, album.get("barcode"), album.get("source"), album.get("id")))
    return {"ok": True, "album": album, "songs": songs}


async def qobuz_detail(album_id):
    code = QOBUZ_BOOTSTRAP + """
payload=client.get_album_meta(sys.argv[1])
print('__DASHBOARD_QOBUZ__' + json.dumps(payload, ensure_ascii=False))
"""
    payload = run_qobuz_python(code, album_id)
    album = normalize_qobuz_album(payload)
    tracks_obj = payload.get("tracks") or {}
    rows = tracks_obj.get("items") if isinstance(tracks_obj, dict) else []
    songs = []
    for item in rows or []:
        perf = item.get("performer") or item.get("artist") or {}
        artist = perf.get("name") if isinstance(perf, dict) else item.get("artist_name")
        score = metadata_score([item.get("title"), artist, album.get("title"), item.get("isrc"), item.get("track_number"), item.get("media_number"), album.get("coverUrl")])
        bit = item.get("maximum_bit_depth") or album.get("maximumBitDepth")
        rate = item.get("maximum_sampling_rate") or album.get("maximumSamplingRate")
        song = {
            "id": item.get("id"),
            "source": "qobuz",
            "title": item.get("title"),
            "artist": artist or album.get("artist"),
            "album": album.get("title"),
            "duration": item.get("duration"),
            "track": item.get("track_number"),
            "disc": item.get("media_number"),
            "isrc": item.get("isrc"),
            "releaseDate": album.get("releaseDate"),
            "explicit": bool(item.get("parental_warning") or payload.get("parental_warning")),
            "quality": f"{bit or '?'}-bit / {rate or '?'} kHz",
            "metadataScore": score,
            "url": item.get("url") or (f"https://open.qobuz.com/track/{item.get('id')}" if item.get("id") else ""),
        }
        song.update(await duplicate_track_state(song))
        songs.append(song)
    album.update(await duplicate_state_layered(album.get("artist"), album.get("title"), songs, album.get("barcode"), album.get("source"), album.get("id")))
    return {"ok": True, "album": album, "songs": songs}


async def search_combined(args):
    am_search = search_am_exact if args.exact else search_am
    qobuz_search = search_qobuz_exact if args.exact else search_qobuz
    deezer_search = search_deezer_exact if args.exact else search_deezer
    if args.source == "apple_music":
        am = await am_search(args.query, args.limit, args.storefront, args.language)
        emit({"ok": True, "query": args.query, "exact": args.exact, "appleMusic": am, "qobuz": [], "deezer": []})
        return
    if args.source == "qobuz":
        qobuz = await qobuz_search(args.query, args.limit)
        emit({"ok": True, "query": args.query, "exact": args.exact, "appleMusic": [], "qobuz": qobuz, "deezer": []})
        return
    if args.source == "deezer":
        deezer = await deezer_search(args.query, args.limit)
        emit({"ok": True, "query": args.query, "exact": args.exact, "appleMusic": [], "qobuz": [], "deezer": deezer})
        return
    am_task = am_search(args.query, args.limit, args.storefront, args.language)
    qobuz_task = qobuz_search(args.query, args.limit)
    deezer_task = deezer_search(args.query, args.limit)
    am, qobuz, deezer = await asyncio.gather(am_task, qobuz_task, deezer_task)
    emit({"ok": True, "query": args.query, "exact": args.exact, "appleMusic": am, "qobuz": qobuz, "deezer": deezer})


async def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search")
    s.add_argument("--query", required=True)
    s.add_argument("--limit", type=int, default=12)
    s.add_argument("--source", choices=["all", "apple_music", "qobuz", "deezer"], default="all")
    s.add_argument("--exact", action="store_true")
    s.add_argument("--storefront", default="us")
    s.add_argument("--language", default="zh-Hans-CN")
    d = sub.add_parser("detail")
    d.add_argument("--source", required=True, choices=["apple_music", "qobuz", "deezer"])
    d.add_argument("--id", required=True)
    d.add_argument("--storefront", default="us")
    d.add_argument("--language", default="zh-Hans-CN")
    args = parser.parse_args()
    if args.cmd == "search":
        await search_combined(args)
    elif args.source == "apple_music":
        emit(await am_detail(args.id, args.storefront, args.language))
    elif args.source == "deezer":
        emit(await deezer_detail(args.id))
    else:
        emit(await qobuz_detail(args.id))


if __name__ == "__main__":
    asyncio.run(main())
