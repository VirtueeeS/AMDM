from pathlib import Path

path = Path('/opt/amd-dashboard/app.py')
text = path.read_text()
text = text.replace('import json, os, sqlite3, subprocess, time, threading, hashlib, secrets, urllib.request, urllib.error, base64\n', 'import json, os, sqlite3, subprocess, time, threading, hashlib, secrets, urllib.request, urllib.error, base64, hmac\n')

if 'SESSION_COOKIE =' not in text:
    text = text.replace("NAVIDROME_STATS_TTL = int(os.environ.get('AMD_DASHBOARD_NAVIDROME_STATS_TTL', '86400'))\n", "NAVIDROME_STATS_TTL = int(os.environ.get('AMD_DASHBOARD_NAVIDROME_STATS_TTL', '86400'))\nSESSION_COOKIE = 'amd_dashboard_session'\nSESSION_TTL = int(os.environ.get('AMD_DASHBOARD_SESSION_TTL', str(180 * 86400)))\nSESSION_SECRET_FILE = BASE / 'keys' / 'session_secret'\nLOGIN_LIMIT = {'window': 0, 'count': 0}\n\n", 1)

if 'def _session_secret(' not in text:
    insert = r'''
def _session_secret():
    SESSION_SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
    if SESSION_SECRET_FILE.exists():
        return SESSION_SECRET_FILE.read_text().strip()
    secret = secrets.token_urlsafe(48)
    SESSION_SECRET_FILE.write_text(secret)
    os.chmod(SESSION_SECRET_FILE, 0o600)
    return secret


def _sign_session(payload):
    raw = base64.urlsafe_b64encode(json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode()).decode().rstrip('=')
    sig = hmac.new(_session_secret().encode(), raw.encode(), hashlib.sha256).hexdigest()
    return raw + '.' + sig


def _read_session_token(token):
    try:
        raw, sig = (token or '').split('.', 1)
        expected = hmac.new(_session_secret().encode(), raw.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        data = json.loads(base64.urlsafe_b64decode((raw + '=' * (-len(raw) % 4)).encode()).decode())
        if int(data.get('exp') or 0) < int(time.time()):
            return None
        return data
    except Exception:
        return None


def _parse_cookies(header):
    out = {}
    for item in (header or '').split(';'):
        if '=' in item:
            k, v = item.split('=', 1)
            out[k.strip()] = v.strip()
    return out


def verify_web_login(username, password):
    username = (username or '').strip()
    if not username or not password:
        return {'ok': False, 'error': '用户名或密码为空'}
    return _ssh_download_json(['dashboard-album-api', 'web-auth', _b64url(json.dumps({'username': username, 'password': password}, ensure_ascii=False, separators=(',', ':')))], timeout=30)


def _login_rate_limited():
    now = int(time.time())
    if now - int(LOGIN_LIMIT.get('window') or 0) > 60:
        LOGIN_LIMIT.update(window=now, count=0)
    LOGIN_LIMIT['count'] = int(LOGIN_LIMIT.get('count') or 0) + 1
    return LOGIN_LIMIT['count'] > 20

'''
    text = text.replace('\ndef local_resources():\n', '\n' + insert + 'def local_resources():\n', 1)

if 'def current_user(self):' not in text:
    text = text.replace("    def send_json(self, obj, code=200):\n        self.send_bytes(json.dumps(obj, ensure_ascii=False, separators=(',',':')).encode(), code, 'application/json; charset=utf-8')\n", "    def send_json(self, obj, code=200):\n        self.send_bytes(json.dumps(obj, ensure_ascii=False, separators=(',',':')).encode(), code, 'application/json; charset=utf-8')\n    def current_user(self):\n        cookies = _parse_cookies(self.headers.get('cookie'))\n        return _read_session_token(cookies.get(SESSION_COOKIE))\n    def require_auth(self):\n        if self.current_user():\n            return True\n        self.send_json({'ok': False, 'error': 'unauthorized'}, 401)\n        return False\n    def set_session_cookie(self, user):\n        now = int(time.time())\n        payload = {'username': user.get('username'), 'telegram_user_id': user.get('telegram_user_id'), 'role': user.get('role') or 'user', 'iat': now, 'exp': now + SESSION_TTL}\n        token = _sign_session(payload)\n        self.send_response(200)\n        self.send_header('content-type', 'application/json; charset=utf-8')\n        self.send_header('cache-control', 'no-store')\n        self.send_header('set-cookie', f'{SESSION_COOKIE}={token}; Path=/; Max-Age={SESSION_TTL}; HttpOnly; SameSite=Lax')\n        self.end_headers(); self.wfile.write(json.dumps({'ok': True, 'user': {'username': payload['username'], 'telegram_user_id': payload['telegram_user_id'], 'role': payload['role']}}, ensure_ascii=False, separators=(',', ':')).encode())\n    def clear_session_cookie(self):\n        self.send_response(200)\n        self.send_header('content-type', 'application/json; charset=utf-8')\n        self.send_header('cache-control', 'no-store')\n        self.send_header('set-cookie', f'{SESSION_COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax')\n        self.end_headers(); self.wfile.write(b'{\"ok\":true}')\n", 1)

old_post = """    def do_POST(self):\n        parsed = urlparse(self.path)\n        if parsed.path == '/api/album-download':\n"""
new_post = """    def do_POST(self):\n        parsed = urlparse(self.path)\n        if parsed.path == '/api/login':\n            if _login_rate_limited():\n                self.send_json({'ok': False, 'error': '登录尝试过多，请稍后再试'}, 429); return\n            try:\n                length = int(self.headers.get('content-length') or '0')\n                if length <= 0 or length > 20000:\n                    self.send_json({'ok': False, 'error': 'invalid body'}, 400); return\n                payload = json.loads(self.rfile.read(length).decode())\n                result = verify_web_login(payload.get('username', ''), payload.get('password', ''))\n                if not result.get('ok'):\n                    self.send_json({'ok': False, 'error': result.get('error') or '登录失败'}, 401); return\n                self.set_session_cookie(result); return\n            except Exception as e:\n                self.send_json({'ok': False, 'error': str(e)[:500]}, 502); return\n        if parsed.path == '/api/logout':\n            self.clear_session_cookie(); return\n        if parsed.path == '/api/album-download':\n            if not self.require_auth(): return\n"""
if old_post not in text:
    raise SystemExit('do_POST marker not found')
text = text.replace(old_post, new_post, 1)

if "if path == '/api/me':" not in text:
    text = text.replace("        if path == '/api/status':\n", "        if path == '/api/me':\n            user = self.current_user()\n            self.send_json({'ok': bool(user), 'user': {'username': user.get('username'), 'telegram_user_id': user.get('telegram_user_id'), 'role': user.get('role')} if user else None}); return\n        if path.startswith('/api/') and path not in ['/api/me'] and not self.current_user():\n            self.send_json({'ok': False, 'error': 'unauthorized'}, 401); return\n        if path == '/api/status':\n", 1)

if "if path in ['/', '/tasks'" in text:
    text = text.replace("if path in ['/', '/tasks', '/albums', '/servers', '/admin']:\n            path = '/index.html'", "if path in ['/', '/login', '/tasks', '/albums', '/servers', '/admin']:\n            path = '/index.html'", 1)
    text = text.replace("if path in ['/', '/tasks', '/albums', '/servers', '/admin']:\n            path = '/index.html'", "if path in ['/', '/login', '/tasks', '/albums', '/servers', '/admin']:\n            path = '/index.html'", 1)

path.write_text(text)
print('dashboard auth backend patched')
