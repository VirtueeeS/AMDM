from __future__ import annotations

import argparse
import re
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mutagen import File as MutagenFile

from extras.telegram_bot.src.handlers.qobuz import AUDIO_EXTS, COVER_EXTS, _safe_path_part, _track_number_text, _disc_number_text, _navidrome_track_prefix
from extras.telegram_bot.src.qobuz_metadata_mapping import (
    _as_text,
    _first_tag,
    _int_tag_value,
    _kana_fold,
    _norm_text,
    _save_easy_tags,
    _set_easy_tag,
    _target_native_count,
    choose_musicbrainz_release_track,
    fetch_musicbrainz_release_tracks_for_album,
)

COVER_NAMES = {"cover", "folder", "front", "album", "artwork"}


def collect(path: Path):
    tags = {}
    easy = MutagenFile(str(path), easy=True)
    if easy:
        for key, value in (easy.tags or {}).items():
            tags[str(key)] = value
    raw = MutagenFile(str(path), easy=False)
    if raw:
        for key, value in (getattr(raw, "tags", None) or {}).items():
            tags[str(key)] = value
    return tags, easy


def audio_files(album_dir: Path) -> list[Path]:
    return sorted(p for p in album_dir.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXTS)


def cover_files(album_dir: Path) -> list[Path]:
    out = []
    for p in album_dir.iterdir():
        if not p.is_file() or p.suffix.lower() not in COVER_EXTS:
            continue
        if p.stem.lower() in COVER_NAMES or "cover" in p.stem.lower():
            out.append(p)
    return sorted(out)


def first(tags: dict, *keys: str) -> str | None:
    return _first_tag(tags, *keys)


def should_use_release_album(current: str | None, candidate: str | None, region: str = "JP") -> bool:
    current = _norm_text(current)
    candidate = _norm_text(candidate)
    if not candidate or candidate == current:
        return False
    if _target_native_count(candidate, region) <= 0:
        return False
    if _target_native_count(current, region) <= 0:
        return True
    if region == "JP" and _kana_fold(current) == _kana_fold(candidate):
        return True
    return False



def should_use_release_title(current: str | None, candidate: str | None, region: str = "JP") -> bool:
    current = _norm_text(current)
    candidate = _norm_text(candidate)
    if not candidate or candidate == current:
        return False
    # Only repair romanized/transliterated titles to official native-script titles.
    # Never replace a native title with another Latin/romanized MusicBrainz variant.
    return _target_native_count(candidate, region) > 0 and _target_native_count(current, region) <= 0

def safe_filename(prefix: str, title: str, suffix: str) -> str:
    base = f"{prefix} - {title}{suffix}" if prefix else f"{title}{suffix}"
    return _safe_path_part(base, f"track{suffix}")


def target_prefix(tags: dict) -> str:
    track = _track_number_text(first(tags, "tracknumber", "track"))
    disc = _disc_number_text(first(tags, "discnumber", "disc"))
    return _navidrome_track_prefix(track, disc)


def repair_album(root: Path, album_dir: Path, dry_run: bool, sleep: float) -> dict:
    files = audio_files(album_dir)
    result = {"album": album_dir.name, "files": len(files), "changed_tags": 0, "moved": 0, "status": "ok", "notes": []}
    if not files:
        result["status"] = "no_audio"
        return result
    first_tags, _ = collect(files[0])
    album_tag = first(first_tags, "album") or album_dir.name
    queries = []
    for q in [album_dir.name, album_tag]:
        if q and q not in queries:
            queries.append(q)
    tracks = []
    used_query = None
    for q in queries:
        try:
            tracks = fetch_musicbrainz_release_tracks_for_album("Spitz", q, expected_track_count=len(files))
        except Exception as exc:
            result["notes"].append(f"fetch_failed:{q}:{type(exc).__name__}:{str(exc)[:120]}")
            tracks = []
        if tracks:
            used_query = q
            break
        if sleep:
            time.sleep(sleep)
    if not tracks:
        result["status"] = "no_release_tracks"
        return result
    release_album = _norm_text(tracks[0].album)
    target_album_dir_name = album_dir.name
    if should_use_release_album(album_dir.name, release_album):
        target_album_dir_name = release_album
    target_dir = root / _safe_path_part(target_album_dir_name, album_dir.name)
    result["notes"].append(f"query={used_query} release_album={release_album} tracks={len(tracks)}")

    moved_any = False
    for src in files:
        tags, easy = collect(src)
        if not easy:
            result["notes"].append(f"unsupported:{src.name}")
            continue
        track, reason = choose_musicbrainz_release_track(
            tracks,
            track_number=_int_tag_value(first(tags, "tracknumber", "track")),
            disc_number=_int_tag_value(first(tags, "discnumber", "disc")),
        )
        if not track:
            result["notes"].append(f"no_track_match:{src.name}:{reason}")
            continue
        changes = {}
        current_title = first(tags, "title", "\xa9nam")
        if should_use_release_title(current_title, track.title):
            changes["title"] = (current_title, _norm_text(track.title))
        current_album = first(tags, "album")
        if should_use_release_album(current_album, release_album):
            changes["album"] = (current_album, release_album)
        current_artist = first(tags, "artist", "\xa9ART")
        current_albumartist = first(tags, "albumartist", "album_artist", "aART")
        if _norm_text(current_artist) != "Spitz":
            changes["artist"] = (current_artist, "Spitz")
        if _norm_text(current_albumartist) != "Spitz":
            changes["albumartist"] = (current_albumartist, "Spitz")
        if changes:
            result["changed_tags"] += 1
            if not dry_run:
                for key, (_, value) in changes.items():
                    _set_easy_tag(easy, key, value)
                _save_easy_tags(easy, src, changes)
        new_title = changes.get("title", (None, current_title))[1] or _norm_text(current_title) or src.stem
        dst = target_dir / safe_filename(target_prefix(tags), new_title, src.suffix)
        if dst != src:
            result["moved"] += 1
            moved_any = True
            if not dry_run:
                dst.parent.mkdir(parents=True, exist_ok=True)
                if dst.exists():
                    result["notes"].append(f"conflict:{src}->{dst}")
                else:
                    shutil.move(str(src), str(dst))
    if target_dir != album_dir:
        for cover in cover_files(album_dir):
            dst = target_dir / cover.name
            if dst != cover:
                result["moved"] += 1
                moved_any = True
                if not dry_run:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    if not dst.exists():
                        shutil.move(str(cover), str(dst))
        if not dry_run:
            try:
                album_dir.rmdir()
            except Exception:
                pass
    return result


def main():
    parser = argparse.ArgumentParser(description="Repair Spitz Qobuz albums using MusicBrainz release tracklists.")
    parser.add_argument("--root", default="/mnt/webdav/Spitz")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--sleep", type=float, default=0.2)
    parser.add_argument("--only", action="append", default=[])
    args = parser.parse_args()
    root = Path(args.root)
    albums = sorted([p for p in root.iterdir() if p.is_dir()], key=lambda p: p.name)
    if args.only:
        albums = [p for p in albums if any(token in p.name for token in args.only)]
    print(f"mode={'dry-run' if args.dry_run else 'apply'} root={root} albums={len(albums)}", flush=True)
    totals = {"changed_tags": 0, "moved": 0, "failed": 0}
    for idx, album in enumerate(albums, 1):
        print(f"album_progress={idx}/{len(albums)} {album.name}", flush=True)
        try:
            res = repair_album(root, album, args.dry_run, args.sleep)
        except Exception as exc:
            res = {"album": album.name, "files": 0, "changed_tags": 0, "moved": 0, "status": "failed", "notes": [f"{type(exc).__name__}:{str(exc)[:160]}"]}
        totals["changed_tags"] += int(res.get("changed_tags") or 0)
        totals["moved"] += int(res.get("moved") or 0)
        if res.get("status") not in {"ok", "no_audio"}:
            totals["failed"] += 1
        print(f"RESULT album={res['album']} status={res['status']} files={res['files']} changed_tags={res['changed_tags']} moved={res['moved']} notes={' | '.join(res['notes'][:4])}", flush=True)
    print(f"summary changed_tags={totals['changed_tags']} moved={totals['moved']} failed_albums={totals['failed']}", flush=True)


if __name__ == "__main__":
    main()
