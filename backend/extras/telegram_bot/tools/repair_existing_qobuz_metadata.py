from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mutagen import File as MutagenFile

from extras.telegram_bot.src.ai_metadata_decider import (
    ai_metadata_enabled,
    call_anthropic_metadata_decider,
    filter_changed_fields_with_ai,
    parse_ai_metadata_decisions,
)
from extras.telegram_bot.src.handlers.qobuz import AUDIO_EXTS, COVER_EXTS, apply_qobuz_metadata_directory_path, qobuz_metadata_relative_path, qobuz_tag_directory_relative_path
from extras.telegram_bot.src.qobuz_metadata_mapping import (
    MusicBrainzRecording,
    _album_candidate_from_release_titles,
    _looks_same_romanized_identity,
    ai_album_metadata_decision,
    enrich_recordings_with_search,
    fetch_musicbrainz_release_candidates_for_artist,
    _as_text,
    _first_tag,
    _norm_text,
    _save_easy_tags,
    _set_easy_tag,
    _target_native_count,
    build_changed_fields,
    choose_musicbrainz_recording,
    derive_target_region_from_isrc,
    extract_isrc,
    fetch_musicbrainz_recordings,
    has_qobuz_marker,
    is_latin_only_text,
    is_protected_latin_artist_name,
)

AUDIO_EXTS_LOCAL = AUDIO_EXTS
COVER_NAMES = {"cover", "folder", "front", "album", "artwork"}


def collect_tags(path: Path):
    tags = {}
    easy = MutagenFile(str(path), easy=True)
    if easy:
        for k, v in (easy.tags or {}).items():
            tags[str(k)] = v
    raw = MutagenFile(str(path), easy=False)
    if raw:
        for k, v in (getattr(raw, "tags", None) or {}).items():
            tags[str(k)] = v
    duration_ms = None
    info = getattr(raw or easy, "info", None)
    if info and getattr(info, "length", None) is not None:
        duration_ms = int(float(info.length) * 1000)
    return tags, easy, duration_ms


def first_tag(tags, *keys):
    return _first_tag(tags, *keys)


def is_target_audio(path: Path) -> bool:
    if path.suffix.lower() not in AUDIO_EXTS_LOCAL:
        return False
    try:
        tags, _, _ = collect_tags(path)
    except Exception:
        return False
    return has_qobuz_marker(tags)


def group_key(path: Path, tags: dict) -> str:
    album_id = first_tag(tags, "qobuzalbumid", "qobuz_album_id")
    if album_id:
        return f"qobuz:{album_id}"
    return f"path:{path.parent}"


def target_region(tags: dict) -> str:
    return derive_target_region_from_isrc(extract_isrc(tags))


def safe_current_map(tags: dict) -> dict[str, str | None]:
    return {
        "title": first_tag(tags, "title", "\xa9nam"),
        "artist": first_tag(tags, "artist", "\xa9ART"),
        "albumartist": first_tag(tags, "albumartist", "album_artist", "aART"),
        "album": first_tag(tags, "album"),
        "isrc": extract_isrc(tags),
        "region": target_region(tags),
    }


def get_recording_for_file(path: Path, tags: dict, duration_ms: int | None, cache: dict[str, list[MusicBrainzRecording]]):
    isrc = extract_isrc(tags)
    if not isrc:
        return None, "missing_isrc"
    if isrc not in cache:
        cache[isrc] = enrich_recordings_with_search(isrc, fetch_musicbrainz_recordings(isrc))
    return choose_musicbrainz_recording(cache[isrc], duration_ms=duration_ms)


def proposed_changes_for_file(path: Path, tags: dict, duration_ms: int | None, cache: dict[str, list[MusicBrainzRecording]]):
    region = target_region(tags)
    if not region:
        return {}, "non_target_region"
    recording, reason = get_recording_for_file(path, tags, duration_ms, cache)
    if not recording:
        return {}, reason
    current = safe_current_map(tags)
    proposed = build_changed_fields(
        current_title=current["title"],
        current_artist=current["artist"],
        current_album_artist=current["albumartist"],
        current_album=current["album"],
        recording=recording,
        region=region,
    )
    if proposed and ai_metadata_enabled():
        proposed = filter_changed_fields_with_ai(
            current,
            proposed,
            context={"file": path.name, "matched_reason": reason, "recording_id": recording.recording_id},
        )
    return proposed, reason


def protected_artist_repairs(root: Path, path: Path, tags: dict) -> dict[str, tuple[str | None, str]]:
    rel = path.relative_to(root)
    if not rel.parts:
        return {}
    top = rel.parts[0]
    if not is_protected_latin_artist_name(top):
        return {}
    changes = {}
    for field, keys in {
        "artist": ("artist", "\xa9ART"),
        "albumartist": ("albumartist", "album_artist", "aART"),
    }.items():
        current = first_tag(tags, *keys)
        if current and _norm_text(current) != top and not is_latin_only_text(current):
            changes[field] = (current, top)
    return changes





def ai_group_metadata_decision(current: dict, track_titles: list[str], context: dict | None = None) -> dict[str, tuple[str | None, str]]:
    return ai_album_metadata_decision(current, track_titles, context=context)

def set_tags(path: Path, easy, changes: dict[str, tuple[str | None, str]], dry_run: bool):
    if not changes or dry_run:
        return
    for key, (_, new_value) in changes.items():
        _set_easy_tag(easy, key, new_value)
    _save_easy_tags(easy, path, changes)


def cover_files_for_dir(directory: Path):
    out = []
    if not directory.exists():
        return out
    for p in directory.iterdir():
        if p.is_file() and p.suffix.lower() in COVER_EXTS and (p.stem.lower() in COVER_NAMES or "cover" in p.stem.lower()):
            out.append(p)
    return out


def desired_path(root: Path, file_path: Path) -> Path:
    rel = file_path.relative_to(root)
    metadata_rel = qobuz_metadata_relative_path(file_path) or qobuz_tag_directory_relative_path(file_path, rel)
    mapped = apply_qobuz_metadata_directory_path(rel, metadata_rel) if metadata_rel else rel
    return root / mapped


def move_path(src: Path, dst: Path, dry_run: bool, conflicts: list[str]):
    if src == dst:
        return False
    if dst.exists():
        conflicts.append(f"exists: {src} -> {dst}")
        return False
    if not dry_run:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default="/mnt/webdav")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--sleep", type=float, default=1.05)
    parser.add_argument("--only", action="append", default=[], help="substring filter for paths")
    parser.add_argument("--path", action="append", default=[], help="specific file or directory to scan; relative to root unless absolute")
    args = parser.parse_args()

    root = Path(args.root)
    scan_roots = []
    if args.path:
        for item in args.path:
            path = Path(item)
            scan_roots.append(path if path.is_absolute() else root / path)
    else:
        scan_roots = [root]
    all_audio = []
    scanned_audio = 0
    for scan_root in scan_roots:
        print(f"scan_root={scan_root}", flush=True)
        candidates = [scan_root] if scan_root.is_file() else scan_root.rglob("*")
        for p in candidates:
            if not p.is_file() or p.suffix.lower() not in AUDIO_EXTS_LOCAL:
                continue
            if args.only and not any(s in str(p) for s in args.only):
                continue
            scanned_audio += 1
            if scanned_audio == 1 or scanned_audio % 25 == 0:
                print(f"scan_audio_checked={scanned_audio} qobuz_audio={len(all_audio)} current={p}", flush=True)
            if is_target_audio(p):
                all_audio.append(p)
    groups = defaultdict(list)
    tag_cache = {}
    for p in all_audio:
        tags, easy, duration_ms = collect_tags(p)
        tag_cache[p] = (tags, easy, duration_ms)
        groups[group_key(p, tags)].append(p)

    print(f"mode={'dry-run' if args.dry_run else 'apply'} root={root} audio={len(all_audio)} groups={len(groups)} ai={ai_metadata_enabled()}", flush=True)
    mb_cache = {}
    total_tag_files = 0
    total_moves = 0
    conflicts = []
    examples = []
    last_fetch = 0.0

    # Album/group-level repairs: one MusicBrainz+AI call per group first file when album looks romanized or protected artist tag needs restore.
    group_changes = {}
    for index, (key, files) in enumerate(sorted(groups.items(), key=lambda item: str(item[0])), 1):
        if index == 1 or index % 10 == 0:
            print(f"group_progress={index}/{len(groups)} key={key} files={len(files)}", flush=True)
        first = sorted(files)[0]
        tags, easy, duration_ms = tag_cache[first]
        current_album = first_tag(tags, "album")
        protected_changes = protected_artist_repairs(root, first, tags)
        needs_album = bool(current_album and is_latin_only_text(current_album) and target_region(tags))
        if not protected_changes and not needs_album:
            continue
        try:
            elapsed = time.monotonic() - last_fetch
            if last_fetch and elapsed < args.sleep:
                time.sleep(args.sleep - elapsed)
            proposed, reason = proposed_changes_for_file(first, tags, duration_ms, mb_cache)
            last_fetch = time.monotonic()
        except Exception as exc:
            print(f"WARN group metadata failed {first}: {type(exc).__name__}: {str(exc)[:160]}", flush=True)
            proposed = {}
        merged = dict(protected_changes)
        if "album" in proposed:
            merged["album"] = proposed["album"]
        # AI fallback can propose an official original album title when MusicBrainz releases do not provide one.
        if needs_album and "album" not in merged:
            try:
                track_titles = []
                for sample in sorted(files)[:30]:
                    sample_tags, _, _ = tag_cache.get(sample) or collect_tags(sample)
                    title = first_tag(sample_tags, "title", "\xa9nam")
                    if title:
                        track_titles.append(title)
                current = safe_current_map(tags)
                release_candidate = None
                native_unique_titles = []
                seen_native_titles = set()
                for title in track_titles:
                    if title and _target_native_count(title, target_region(tags)) > 0:
                        key_title = _norm_text(title).casefold()
                        if key_title not in seen_native_titles:
                            seen_native_titles.add(key_title)
                            native_unique_titles.append(_norm_text(title))
                if len(files) == 1 and len(native_unique_titles) == 1 and _looks_same_romanized_identity(current_album, native_unique_titles[0]):
                    release_candidate = native_unique_titles[0]
                release_candidates = fetch_musicbrainz_release_candidates_for_artist(current.get("albumartist") or current.get("artist"), limit=120)
                if not release_candidate:
                    release_candidate = _album_candidate_from_release_titles(current_album, release_candidates, target_region(tags))
                if release_candidate:
                    merged["album"] = (current_album, release_candidate)
                else:
                    ctx = {
                        "region": target_region(tags),
                        "qobuz_album_id": first_tag(tags, "qobuzalbumid", "qobuz_album_id") or "",
                        "isrc": extract_isrc(tags) or "",
                        "file_count": str(len(files)),
                        "release_candidates": release_candidates,
                    }
                    ai_changes = ai_group_metadata_decision(current, track_titles, context=ctx)
                    if "album" in ai_changes:
                        merged["album"] = ai_changes["album"]
                    for field in ("artist", "albumartist"):
                        if field in ai_changes:
                            merged[field] = ai_changes[field]
            except Exception as exc:
                print(f"WARN ai group decision failed {first}: {type(exc).__name__}: {str(exc)[:160]}", flush=True)
        # If AI explicitly allowed artist reverse/international repair, keep it too.
        for field in ("artist", "albumartist"):
            if field in proposed:
                merged[field] = proposed[field]
        if merged:
            group_changes[key] = merged
            if len(examples) < 30:
                examples.append(("GROUP", str(first), merged))

    for key, files in sorted(groups.items(), key=lambda item: str(item[0])):
        changes = group_changes.get(key, {})
        for p in sorted(files):
            tags, easy, duration_ms = collect_tags(p)
            file_changes = {}
            for field, (old, new) in changes.items():
                keys = {
                    "artist": ("artist", "\xa9ART"),
                    "albumartist": ("albumartist", "album_artist", "aART"),
                    "album": ("album",),
                }.get(field)
                if not keys:
                    continue
                current = first_tag(tags, *keys)
                if old is None or _norm_text(current) == _norm_text(old):
                    file_changes[field] = (current, new)
            if file_changes:
                set_tags(p, easy, file_changes, args.dry_run)
                total_tag_files += 1
                if len(examples) < 30:
                    examples.append(("TAG", str(p), file_changes))

    # Re-scan only selected roots after tag edits and move audio + covers according to current tags.
    audio_after = []
    for scan_root in scan_roots:
        candidates = [scan_root] if scan_root.is_file() else scan_root.rglob("*")
        for p in candidates:
            if p.is_file() and p.suffix.lower() in AUDIO_EXTS_LOCAL and (not args.only or any(s in str(p) for s in args.only)):
                audio_after.append(p)
    moved_dirs = set()
    for p in sorted(audio_after):
        try:
            if not is_target_audio(p):
                continue
            dst = desired_path(root, p)
        except Exception as exc:
            print(f"WARN desired path failed {p}: {type(exc).__name__}: {str(exc)[:160]}")
            continue
        if dst != p:
            old_parent = p.parent
            new_parent = dst.parent
            if move_path(p, dst, args.dry_run, conflicts):
                total_moves += 1
                moved_dirs.add((old_parent, new_parent))
                if len(examples) < 30:
                    examples.append(("MOVE", str(p), {"to": str(dst)}))
    for old_parent, new_parent in sorted(moved_dirs, key=lambda item: str(item[0])):
        for cover in cover_files_for_dir(old_parent):
            dst = new_parent / cover.name
            if move_path(cover, dst, args.dry_run, conflicts):
                total_moves += 1
                if len(examples) < 30:
                    examples.append(("COVER", str(cover), {"to": str(dst)}))
        if not args.dry_run:
            try:
                old_parent.rmdir()
            except Exception:
                pass

    print(f"summary tag_files={total_tag_files} moved={total_moves} conflicts={len(conflicts)} group_changes={len(group_changes)}", flush=True)
    print("examples:", flush=True)
    for kind, path, data in examples:
        print(kind, path, data, flush=True)
    if conflicts:
        print("conflicts:", flush=True)
        for item in conflicts[:80]:
            print(item, flush=True)


if __name__ == "__main__":
    main()
