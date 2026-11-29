#!/usr/bin/env python3
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs
import json
import os
import subprocess
import sys
import time

BASE = Path('/opt/applemusicdecrypt')
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))
from extras.telegram_bot.src.auth import is_admin
from extras.telegram_bot.src.maintenance_gate import maintenance_enabled, maintenance_message, maintenance_state, set_maintenance_enabled

LISTEN = os.environ.get('DASHBOARD_ALBUM_API_LISTEN', '127.0.0.1')
PORT = int(os.environ.get('DASHBOARD_ALBUM_API_PORT', '8097'))


def run_json(args, timeout=150):
    p = subprocess.run(args, cwd=BASE, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout or f'exited {p.returncode}')[-500:])
    lines = [line for line in (p.stdout or '').splitlines() if line.strip()]
    if not lines:
        raise RuntimeError('empty api response')
    return json.loads(lines[-1])


def _admin_payload(payload, chat_id=0):
    return (payload.get('request_role') or '').strip().lower() == 'admin' or is_admin(int(chat_id or 0))


def queue_download(payload):
    source = (payload.get('source') or '').strip()
    url = (payload.get('url') or '').strip()
    if source not in {'apple_music', 'qobuz', 'deezer'} or not url.startswith('http'):
        return {'ok': False, 'error': 'invalid download request'}
    try:
        chat_id = int(payload.get('chat_id') or payload.get('telegram_user_id') or 0)
    except Exception:
        chat_id = 0
    if chat_id <= 0:
        return {'ok': False, 'error': 'missing web user telegram id'}
    if maintenance_enabled() and not _admin_payload(payload, chat_id):
        return {'ok': False, 'error': maintenance_message(), 'maintenance': maintenance_state()}
    job = {
        'source': source,
        'url': url,
        'title': payload.get('title'),
        'artist': payload.get('artist'),
        'album': payload.get('album'),
        'album_artist': payload.get('album_artist'),
        'album_id': payload.get('album_id'),
        'storefront': payload.get('storefront'),
        'language': payload.get('language'),
        'chat_id': chat_id,
        'telegram_user_id': chat_id,
        'requested_by': payload.get('requested_by'),
        'request_role': payload.get('request_role') or 'user',
        'created_at': int(time.time()),
    }
    if _admin_payload(payload, chat_id) and bool(payload.get('force_download')):
        job['force_download'] = True
    raw = json.dumps(job, ensure_ascii=False, separators=(',', ':'))
    queue = BASE / 'extras/telegram_bot/dashboard_queue/pending'
    queue.mkdir(parents=True, exist_ok=True)
    import hashlib
    name = f"{int(time.time())}-{hashlib.sha1(raw.encode()).hexdigest()[:12]}.json"
    (queue / name).write_text(raw)
    return {'ok': True, 'job': name}


class Handler(BaseHTTPRequestHandler):
    server_version = 'DashboardAlbumAPI/0.1'

    def log_message(self, fmt, *args):
        print('%s - %s' % (self.address_string(), fmt % args))

    def send_json(self, obj, code=200):
        self.send_response(code)
        self.send_header('content-type', 'application/json; charset=utf-8')
        self.send_header('cache-control', 'no-store')
        self.end_headers()
        self.wfile.write(json.dumps(obj, ensure_ascii=False, separators=(',', ':')).encode())

    def do_HEAD(self):
        parsed = urlparse(self.path)
        if parsed.path in {'/search', '/detail', '/health', '/maintenance'}:
            self.send_response(200)
            self.send_header('content-type', 'application/json; charset=utf-8')
            self.send_header('allow', 'GET, HEAD, OPTIONS')
            self.end_headers()
            return
        if parsed.path == '/download':
            self.send_response(200)
            self.send_header('content-type', 'application/json; charset=utf-8')
            self.send_header('allow', 'POST, HEAD, OPTIONS')
            self.end_headers()
            return
        self.send_response(404)
        self.send_header('content-type', 'application/json; charset=utf-8')
        self.end_headers()

    def do_OPTIONS(self):
        parsed = urlparse(self.path)
        if parsed.path in {'/search', '/detail', '/health', '/maintenance'}:
            self.send_response(204)
            self.send_header('allow', 'GET, HEAD, OPTIONS')
            self.send_header('content-length', '0')
            self.end_headers()
            return
        if parsed.path == '/download':
            self.send_response(204)
            self.send_header('allow', 'POST, HEAD, OPTIONS')
            self.send_header('content-length', '0')
            self.end_headers()
            return
        self.send_response(404)
        self.send_header('content-type', 'application/json; charset=utf-8')
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        qs = dict((k, v[0] if v else '') for k, v in parse_qs(parsed.query).items())
        try:
            if parsed.path == '/search':
                q = (qs.get('q') or '').strip()
                limit = str(max(6, min(int(qs.get('limit') or 12), 30)))
                source = qs.get('source') or 'all'
                if source not in {'all', 'apple_music', 'qobuz', 'deezer'}:
                    source = 'all'
                args = [str(BASE / '.venv/bin/python'), str(BASE / 'tools/dashboard_album_api.py'), 'search', '--query', q, '--limit', limit, '--source', source]
                if str(qs.get('exact') or '').lower() in {'1', 'true', 'yes', 'on'}:
                    args.append('--exact')
                self.send_json(run_json(args))
                return
            if parsed.path == '/detail':
                source = qs.get('source') or ''
                album_id = qs.get('id') or ''
                args = [str(BASE / '.venv/bin/python'), str(BASE / 'tools/dashboard_album_api.py'), 'detail', '--source', source, '--id', album_id]
                if source == 'apple_music':
                    args.extend(['--storefront', qs.get('storefront') or 'us'])
                self.send_json(run_json(args))
                return
            if parsed.path == '/health':
                self.send_json({'ok': True, 'generated_at': int(time.time())})
                return
            if parsed.path == '/maintenance':
                state = maintenance_state()
                state['ok'] = True
                self.send_json(state)
                return
            self.send_json({'ok': False, 'error': 'not found'}, 404)
        except Exception as exc:
            self.send_json({'ok': False, 'error': str(exc)[:500]}, 502)

    def do_POST(self):
        path = urlparse(self.path).path
        if path not in {'/download', '/maintenance'}:
            self.send_json({'ok': False, 'error': 'not found'}, 404)
            return
        try:
            length = int(self.headers.get('content-length') or '0')
            if length <= 0 or length > 20000:
                self.send_json({'ok': False, 'error': 'invalid body'}, 400)
                return
            payload = json.loads(self.rfile.read(length).decode())
            if path == '/maintenance':
                state = set_maintenance_enabled(bool(payload.get('enabled')), payload.get('reason'), payload.get('updated_by'))
                state['ok'] = True
                self.send_json(state)
                return
            self.send_json(queue_download(payload))
        except Exception as exc:
            self.send_json({'ok': False, 'error': str(exc)[:500]}, 502)


if __name__ == '__main__':
    print(f'Dashboard album API listening on {LISTEN}:{PORT}')
    ThreadingHTTPServer((LISTEN, PORT), Handler).serve_forever()
