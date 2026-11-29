#!/usr/bin/env python3
import argparse
import asyncio
import json
import re
import sqlite3
import sys
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from extras.telegram_bot.src.db import DB_PATH
from extras.telegram_bot.src.duplicate_album_guard import _ensure_isrc_index
from tools import dashboard_album_api as api

ISRC_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{3}\d{7}$")


def hira_to_kata(value):
    return "".join(chr(ord(ch) + 0x60) if "ぁ" <= ch <= "ゖ" else ch for ch in value)


def key(value):
    text = hira_to_kata(unicodedata.normalize("NFKC", value or "").casefold())
    text = re.sub(r"\.[a-z0-9]{2,5}$", "", text)
    text = re.sub(r"^\s*\d+\s*[-_. ]+", "", text)
    text = re.sub(r"\s*\([^)]*(?:instrumental|karaoke|off vocal|伴奏)[^)]*\)\s*$", "", text, flags=re.I)
    text = re.sub(r"[\s\-_–—:：·・/\\|,，.。'\"‘’“”()[\]{}!！?？]+", "", text)
    return text


def same(left, right):
    return bool(key(left) and key(left) == key(right))


def artist_match(left, right):
    lk = key(left)
    rk = key(right)
    return bool(lk and rk and (lk == rk or lk in rk or rk in lk))


def clean_isrc(value):
    text = str(value or "").strip().upper()
    return text if ISRC_RE.match(text) else None


def query_text(row):
    return " ".join(part for part in [row.get("artist"), row.get("title")] if part)


def clean_track_number(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def leading_track_number(value):
    text = unicodedata.normalize("NFKC", str(value or "")).strip()
    text = re.sub(r"\.[a-z0-9]{2,5}$", "", text, flags=re.I)
    match = re.match(r"^(\d{1,3})\s*[-_. ]+", text)
    return clean_track_number(match.group(1)) if match else None


def row_track_number(row):
    return leading_track_number(row.get("title")) or leading_track_number(Path(row.get("path") or "").name)


def ensure_backfill_table(conn):
    _ensure_isrc_index(conn)


def missing_rows(limit):
    where = "(idx.isrc IS NULL OR length(trim(idx.isrc))=0) AND bf.path IS NULL"
    sql = f"""
        SELECT idx.*
        FROM library_isrc_index idx
        LEFT JOIN library_isrc_backfill bf ON bf.path=idx.path
        WHERE {where}
        ORDER BY idx.indexed_at DESC
        LIMIT ?
    """
    with sqlite3.connect(DB_PATH, timeout=30) as conn:
        conn.row_factory = sqlite3.Row
        ensure_backfill_table(conn)
        return [dict(row) for row in conn.execute(sql, (int(limit),)).fetchall()]


def score_track(row, track):
    if not clean_isrc(track.get("isrc")):
        return 0.0, []
    reasons = []
    score = 0.0
    row_track = row_track_number(row)
    track_number = clean_track_number(track.get("track"))
    title_matches = same(row.get("title"), track.get("title"))
    artist_matches = artist_match(row.get("artist"), track.get("artist"))
    album_matches = same(row.get("album"), track.get("album"))
    track_matches = bool(row_track and track_number and row_track == track_number)
    if title_matches:
        score += 0.55
        reasons.append("title")
    if artist_matches:
        score += 0.25
        reasons.append("artist")
    if album_matches:
        score += 0.20
        reasons.append("album")
    if track_matches and artist_matches and album_matches:
        score += 0.55
        reasons.append("track")
    return min(score, 1.0), reasons


def best_from_detail(row, detail, provider):
    candidates = []
    for track in detail.get("songs") or []:
        score, reasons = score_track(row, track)
        if score >= 0.80:
            candidates.append((score, track, reasons))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    top_score = candidates[0][0]
    top = [item for item in candidates if item[0] == top_score]
    isrcs = {clean_isrc(item[1].get("isrc")) for item in top}
    if len(isrcs) != 1:
        return None
    score, track, reasons = candidates[0]
    return {
        "path": row["path"],
        "isrc": clean_isrc(track.get("isrc")),
        "provider": provider,
        "confidence": score,
        "evidence": {
            "matched": reasons,
            "query": query_text(row),
            "row": {"artist": row.get("artist"), "album": row.get("album"), "title": row.get("title")},
            "track": {k: track.get(k) for k in ["source", "id", "artist", "album", "title", "isrc", "track", "disc"]},
            "album": {k: (detail.get("album") or {}).get(k) for k in ["source", "id", "artist", "title", "barcode"]},
        },
    }


async def try_apple(row, storefront, language, search_limit):
    for album in await api.search_am_exact(query_text(row), search_limit, storefront, language):
        album_id = album.get("id")
        if not album_id:
            continue
        detail = await api.am_detail(album_id, storefront, language)
        match = best_from_detail(row, detail, "apple_music")
        if match:
            return match
    return None


async def try_qobuz(row, search_limit):
    for album in await api.search_qobuz_exact(query_text(row), search_limit):
        album_id = album.get("id")
        if not album_id:
            continue
        detail = await api.qobuz_detail(album_id)
        match = best_from_detail(row, detail, "qobuz")
        if match:
            return match
    return None


async def try_deezer(row, search_limit):
    for album in await api.search_deezer_exact(query_text(row), search_limit):
        album_id = album.get("id")
        if not album_id:
            continue
        detail = await api.deezer_detail(album_id)
        match = best_from_detail(row, detail, "deezer")
        if match:
            return match
    return None


async def find_match(row, providers, storefront, language, search_limit):
    for provider in providers:
        try:
            if provider == "apple_music":
                match = await try_apple(row, storefront, language, search_limit)
            elif provider == "qobuz":
                match = await try_qobuz(row, search_limit)
            elif provider == "deezer":
                match = await try_deezer(row, search_limit)
            else:
                raise ValueError(f"unsupported provider: {provider}")
        except Exception as exc:
            print(json.dumps({"event": "provider_error", "provider": provider, "path": row.get("path"), "error": str(exc)[:200]}, ensure_ascii=False))
            continue
        if match:
            return match
    return None


def write_matches(matches):
    now = int(time.time())
    with sqlite3.connect(DB_PATH, timeout=30) as conn:
        ensure_backfill_table(conn)
        conn.executemany(
            """
            INSERT INTO library_isrc_backfill(path,isrc,provider,confidence,matched_at,evidence_json)
            VALUES(?,?,?,?,?,?)
            ON CONFLICT(path) DO UPDATE SET
                isrc=excluded.isrc, provider=excluded.provider, confidence=excluded.confidence,
                matched_at=excluded.matched_at, evidence_json=excluded.evidence_json
            """,
            [(m["path"], m["isrc"], m["provider"], float(m["confidence"]), now, json.dumps(m["evidence"], ensure_ascii=False, separators=(",", ":"))) for m in matches],
        )
        conn.executemany("UPDATE library_isrc_index SET isrc=? WHERE path=? AND (isrc IS NULL OR length(trim(isrc))=0)", [(m["isrc"], m["path"]) for m in matches])
        conn.execute("UPDATE library_isrc_index_meta SET value=? WHERE key=?", (str(now), "refreshed_at"))


async def run(args):
    rows = missing_rows(args.limit)
    providers = [part.strip() for part in args.providers.split(",") if part.strip()]
    matches = []
    reviewed = 0
    for row in rows:
        reviewed += 1
        match = await find_match(row, providers, args.storefront, args.language, args.search_limit)
        if match:
            matches.append(match)
            print(json.dumps({"event": "match", "dry_run": args.dry_run, "path": row["path"], "provider": match["provider"], "isrc": match["isrc"], "confidence": match["confidence"], "evidence": match["evidence"]}, ensure_ascii=False))
        else:
            print(json.dumps({"event": "no_match", "path": row["path"], "artist": row.get("artist"), "album": row.get("album"), "title": row.get("title")}, ensure_ascii=False))
    if matches and not args.dry_run:
        write_matches(matches)
    print(json.dumps({"ok": True, "dry_run": args.dry_run, "reviewed": reviewed, "matched": len(matches), "written": 0 if args.dry_run else len(matches)}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description="Backfill missing ISRC values for library duplicate index")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--search-limit", type=int, default=5)
    parser.add_argument("--providers", default="apple_music,qobuz,deezer")
    parser.add_argument("--storefront", default="jp")
    parser.add_argument("--language", default="ja-JP")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    args.dry_run = not args.write
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
