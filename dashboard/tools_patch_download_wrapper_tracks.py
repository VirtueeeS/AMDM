from pathlib import Path

path = Path('/usr/local/bin/dashboard-album-api-wrapper')
text = path.read_text()
text = text.replace("import json\n", "import json\nimport re\n")

if 'AUDIO_SUFFIXES' not in text:
    text = text.replace("COVER_NAMES = {'cover', 'folder', 'front', 'album', 'artwork'}\n", "COVER_NAMES = {'cover', 'folder', 'front', 'album', 'artwork'}\nAUDIO_SUFFIXES = {'.m4a', '.mp4', '.flac', '.alac', '.mp3', '.wav', '.aiff', '.aif', '.ogg', '.opus'}\n\n")

insert = r'''
def _safe_album_dir(path_hint):
    raw = b64decode(path_hint)
    base = (WEB / raw).resolve()
    try:
        base.relative_to(WEB.resolve())
    except Exception:
        raise SystemExit('invalid path')
    if not base.exists() or not base.is_dir():
        raise SystemExit('album not found')
    return raw, base


def _clean_track_name(stem):
    name = re.sub(r'^\s*(?:\d+[-_.])?\d+\s*[-_. ]\s*', '', stem).strip()
    return name or stem.strip()


def _track_number(stem):
    match = re.match(r'^\s*(?:(\d+)[-_.])?(\d+)\s*[-_. ]', stem)
    if not match:
        return None
    disc = int(match.group(1) or 1)
    track = int(match.group(2))
    return disc, track


def _audio_priority(path, source):
    suffix = path.suffix.lower()
    if source == 'qobuz':
        order = ['.flac', '.alac', '.m4a', '.mp4', '.wav', '.aiff', '.aif', '.mp3', '.ogg', '.opus']
    elif source == 'am':
        order = ['.m4a', '.mp4', '.alac', '.flac', '.wav', '.aiff', '.aif', '.mp3', '.ogg', '.opus']
    else:
        order = ['.flac', '.m4a', '.mp4', '.alac', '.wav', '.aiff', '.aif', '.mp3', '.ogg', '.opus']
    return order.index(suffix) if suffix in order else 99


def output_tracks(path_hint, source=''):
    raw, base = _safe_album_dir(path_hint)
    source = (source or '').strip().lower()
    candidates = []
    for item in base.rglob('*'):
        if item.is_file() and item.suffix.lower() in AUDIO_SUFFIXES:
            num = _track_number(item.stem)
            title = _clean_track_name(item.stem)
            candidates.append({
                'title': title,
                'disc': num[0] if num else 1,
                'track': num[1] if num else None,
                'file': str(item.relative_to(base)),
                'format': item.suffix.lower().lstrip('.').upper(),
                'bytes': item.stat().st_size,
                '_priority': _audio_priority(item, source),
            })
    chosen = {}
    for item in sorted(candidates, key=lambda x: (x['disc'], x['track'] or 9999, x['_priority'], x['file'].casefold())):
        key = (item['disc'], item['track'], re.sub(r'\W+', '', item['title']).casefold())
        if key not in chosen:
            chosen[key] = item
    tracks = sorted(chosen.values(), key=lambda x: (x['disc'], x['track'] or 9999, x['title'].casefold()))
    for item in tracks:
        item.pop('_priority', None)
    print_json({'ok': True, 'path': raw, 'source': source, 'tracks': tracks, 'summary': {'tracks': len(tracks)}})

'''
if 'def output_tracks(' not in text:
    text = text.replace('\ndef main():\n', insert + '\ndef main():\n')

if "if action == 'tracks'" not in text:
    text = text.replace("    if action == 'cover' and len(parts) >= 3:\n        output_cover(parts[2])\n        return\n", "    if action == 'cover' and len(parts) >= 3:\n        output_cover(parts[2])\n        return\n    if action == 'tracks' and len(parts) >= 3:\n        output_tracks(parts[2], parts[3] if len(parts) >= 4 else '')\n        return\n")

path.write_text(text)
print('download wrapper tracks patched')
