from pathlib import Path

path = Path('/opt/amd-dashboard/app.py')
text = path.read_text()

if 'def _send_navidrome_cover' not in text:
    insert = r'''
def _send_navidrome_cover(handler, cover_art, size='320'):
    cfg = _load_navidrome_config()
    if not cfg.get('enabled', True) or not cover_art:
        handler.send_bytes(b'Not Found', 404, 'text/plain; charset=utf-8')
        return
    try:
        params = _navidrome_params(cfg, {'id': cover_art, 'size': str(size or '320')})
        url = cfg['url'] + '/rest/getCoverArt.view?' + urlencode(params)
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (compatible; amd-dashboard/1.0)'})
        with urllib.request.urlopen(req, timeout=20) as r:
            data = r.read()
            ctype = r.headers.get('content-type') or 'image/jpeg'
        handler.send_bytes(data, 200, ctype)
    except Exception:
        handler.send_bytes(b'Not Found', 404, 'text/plain; charset=utf-8')


def _send_download_cover(handler, path_hint):
    path_hint = (path_hint or '').strip()
    if not path_hint:
        handler.send_bytes(b'Not Found', 404, 'text/plain; charset=utf-8')
        return
    try:
        data = _ssh_download_raw(['dashboard-album-api', 'cover', _b64url(path_hint)], timeout=30)
        header, _, body = data.partition(b'\n\n')
        ctype = 'image/jpeg'
        for line in header.decode(errors='ignore').splitlines():
            if line.lower().startswith('content-type:'):
                ctype = line.split(':', 1)[1].strip() or ctype
        if not body:
            raise RuntimeError('empty cover body')
        handler.send_bytes(body, 200, ctype)
    except Exception:
        handler.send_bytes(b'Not Found', 404, 'text/plain; charset=utf-8')

'''
    marker = 'def navidrome_album_detail(album_id):\n'
    if marker not in text:
        raise SystemExit('navidrome_album_detail marker not found')
    text = text.replace(marker, insert + marker, 1)

if 'def _ssh_download_raw' not in text:
    marker = 'def _ssh_download_json(args, timeout=180):\n'
    replacement = "def _ssh_download_raw(args, timeout=180):\n    cmd = ['ssh', '-i', str(KEY), '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes', '-o', f'UserKnownHostsFile={KNOWN}', '-o', 'ConnectTimeout=8', DOWNLOAD_TARGET, *args]\n    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)\n    if p.returncode != 0:\n        raise RuntimeError((p.stderr or p.stdout or f'ssh exited {p.returncode}'.encode())[-500:].decode(errors='ignore'))\n    return p.stdout\n\n\ndef _ssh_download_json(args, timeout=180):\n"
    if marker not in text:
        raise SystemExit('_ssh_download_json marker not found')
    text = text.replace(marker, replacement, 1)

old_head = "if path in ['/api/status', '/api/health', '/api/live', '/api/account-health', '/api/navidrome', '/api/navidrome/artist', '/api/navidrome/album', '/api/futureecho', '/api/futureecho/artist', '/api/futureecho/album', '/api/album-search', '/api/album-detail']:"
new_head = "if path in ['/api/status', '/api/health', '/api/live', '/api/account-health', '/api/navidrome', '/api/navidrome/artist', '/api/navidrome/album', '/api/futureecho', '/api/futureecho/artist', '/api/futureecho/album', '/api/futureecho/cover', '/api/navidrome/cover', '/api/download-cover', '/api/album-search', '/api/album-detail']:"
if old_head in text:
    text = text.replace(old_head, new_head, 1)

route_marker = "        if path in ['/api/album-search', '/api/album-detail']:\n"
route_insert = "        if path in ['/api/futureecho/cover', '/api/navidrome/cover']:\n            qs = dict((k, v[0] if v else '') for k, v in parse_qs(parsed.query).items())\n            _send_navidrome_cover(self, qs.get('id', ''), qs.get('size', '320')); return\n        if path == '/api/download-cover':\n            qs = dict((k, v[0] if v else '') for k, v in parse_qs(parsed.query).items())\n            _send_download_cover(self, qs.get('path', '')); return\n        if path in ['/api/album-search', '/api/album-detail']:\n"
if "if path == '/api/download-cover':" not in text:
    if route_marker not in text:
        raise SystemExit('album route marker not found')
    text = text.replace(route_marker, route_insert, 1)

path.write_text(text)
print('cover proxy routes patched')
