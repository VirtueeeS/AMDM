from pathlib import Path

path = Path('/opt/amd-dashboard/app.py')
text = path.read_text()

if 'def download_album_tracks(' not in text:
    insert = r'''
def download_album_tracks(path_hint, source=''):
    path_hint = (path_hint or '').strip()
    if not path_hint:
        return {'ok': False, 'error': 'path missing', 'tracks': []}
    return _ssh_download_json(['dashboard-album-api', 'tracks', _b64url(path_hint), (source or '').strip().lower()], timeout=45)

'''
    marker = 'def submit_album_download(payload):\n'
    if marker not in text:
        raise SystemExit('submit_album_download marker not found')
    text = text.replace(marker, insert + marker, 1)

old_head = "'/api/download-cover', '/api/album-search'"
if old_head in text:
    text = text.replace(old_head, "'/api/download-cover', '/api/download-tracks', '/api/album-search'", 1)

route_marker = "        if path == '/api/download-cover':\n            qs = dict((k, v[0] if v else '') for k, v in parse_qs(parsed.query).items())\n            _send_download_cover(self, qs.get('path', '')); return\n"
route_insert = route_marker + "        if path == '/api/download-tracks':\n            qs = dict((k, v[0] if v else '') for k, v in parse_qs(parsed.query).items())\n            try:\n                self.send_json(download_album_tracks(qs.get('path', ''), qs.get('source', ''))); return\n            except Exception as e:\n                self.send_json({'ok': False, 'error': str(e)[:500], 'tracks': []}, 502); return\n"
if "if path == '/api/download-tracks':" not in text:
    if route_marker not in text:
        raise SystemExit('download cover route marker not found')
    text = text.replace(route_marker, route_insert, 1)

path.write_text(text)
print('dashboard download tracks api patched')
