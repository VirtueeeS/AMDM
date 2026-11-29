#!/usr/bin/env python3
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, urlencode, parse_qs
from collections import OrderedDict
from email.utils import formatdate
import json, os, sqlite3, subprocess, time, threading, hashlib, secrets, urllib.request, urllib.error, base64, hmac, configparser, sys, gzip, socket
import re
from mutagen import File as MutagenFile
from search import album_search as local_album_search, album_detail as local_album_detail, artist_search as local_artist_search, track_search as local_track_search, sync_library_index as local_sync_library_index

BASE = Path('/opt/amd-dashboard')
STATIC = BASE / 'static'
CACHE = BASE / 'cache' / 'status.json'
ACCOUNT_HEALTH_CACHE = BASE / 'cache' / 'account_health.json'
NAVIDROME_STATS_CACHE = BASE / 'cache' / 'navidrome_stats.json'
SSE_PING_SEC = 10
SSE_STATUS_SEC = 2
SSE_ACCOUNT_HEALTH_SEC = 15
SSE_LIVE_SEC = 2
SSE_MAX_SEC = 300
KEY = BASE / 'keys' / 'monitor_ed25519'
KNOWN = BASE / 'keys' / 'known_hosts'
TARGET = os.environ.get('AMD_DASHBOARD_TARGET', 'root@167.71.16.104')
DOWNLOAD_TARGET = os.environ.get('AMD_DASHBOARD_DOWNLOAD_TARGET', TARGET)
DOWNLOAD_MODE = os.environ.get('AMD_DASHBOARD_DOWNLOAD_MODE', 'ssh').strip().lower()
DOWNLOAD_ROOT = os.environ.get('AMD_DASHBOARD_DOWNLOAD_ROOT', '/opt/applemusicdecrypt')
LISTEN = os.environ.get('AMD_DASHBOARD_LISTEN', '0.0.0.0')
PORT = int(os.environ.get('AMD_DASHBOARD_PORT', '8088'))
TTL = int(os.environ.get('AMD_DASHBOARD_TTL', '8'))
ACCOUNT_HEALTH_TTL = int(os.environ.get('AMD_DASHBOARD_ACCOUNT_HEALTH_TTL', '60'))
BESZEL_URL = os.environ.get('BESZEL_URL', 'http://64.23.157.40:8090')
BESZEL_LOCAL = os.environ.get('BESZEL_LOCAL', 'http://127.0.0.1:8090')
BESZEL_LOGIN = Path('/root/beszel-login.txt')
BESZEL_DB = Path('/opt/beszel/beszel_data/data.db')
NAVIDROME_CONFIG = BASE / 'navidrome.json'
NAVIDROME_TTL = int(os.environ.get('AMD_DASHBOARD_NAVIDROME_TTL', '90'))
NAVIDROME_STATS_TTL = int(os.environ.get('AMD_DASHBOARD_NAVIDROME_STATS_TTL', '86400'))
MUSIC_ACCOUNTS_PATH = Path('/opt/applemusicdecrypt/extras/telegram_bot/music_accounts.toml')
SESSION_COOKIE = 'amd_dashboard_session'
SESSION_TTL = int(os.environ.get('AMD_DASHBOARD_SESSION_TTL', str(180 * 86400)))
SESSION_SECRET_FILE = BASE / 'keys' / 'session_secret'
LOGIN_LIMIT = {'window': 0, 'count': 0}
_login_limits = {}
_login_limits_lock = threading.Lock()
_cached_hostname = None
_beszel_cache = {'ts': 0.0, 'data': None}
_beszel_cache_lock = threading.Lock()
BESZEL_TTL = int(os.environ.get('AMD_DASHBOARD_BESZEL_TTL', '30'))
_maintenance_cache = {'ts': 0.0, 'data': None}
_maintenance_cache_lock = threading.Lock()
MAINTENANCE_TTL = int(os.environ.get('AMD_DASHBOARD_MAINTENANCE_TTL', '15'))
_live_cache = {'ts': 0.0, 'data': None}
_live_cache_lock = threading.Lock()
LIVE_CACHE_TTL = 1.5
_cover_cache = OrderedDict()
_cover_cache_lock = threading.Lock()
_COVER_CACHE_MAX = 128
_COVER_CACHE_TTL = 3600
_static_cache = {}
_static_cache_lock = threading.Lock()
_COMPRESSIBLE_PREFIXES = ('text/', 'application/javascript', 'application/json', 'image/svg+xml')
DOWNLOAD_BASE = Path(DOWNLOAD_ROOT)
DOWNLOAD_LIBRARY_ROOT = Path(os.environ.get('AMD_DOWNLOAD_LIBRARY_ROOT', '/mnt/webdav'))
if DOWNLOAD_MODE == 'local' and str(DOWNLOAD_BASE) not in sys.path:
    sys.path.insert(0, str(DOWNLOAD_BASE))


MIMES = {'.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8', '.js': 'application/javascript; charset=utf-8', '.json': 'application/json; charset=utf-8', '.svg': 'image/svg+xml', '.mp4': 'video/mp4', '.webm': 'video/webm', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png'}

_cache = {'ts': 0, 'data': None, 'error': None}
_status_refresh = {'running': False, 'last_error': None, 'last_started': 0}
_status_refresh_lock = threading.Lock()
_account_health_cache = {'ts': 0, 'data': None, 'error': None}
_account_health_refresh = {'running': False, 'last_error': None, 'last_started': 0}
_account_health_refresh_lock = threading.Lock()
_live_sample_lock = threading.Lock()
_live_sample = {'ts': 0.0, 'cpu': None, 'net': None}
_navidrome_cache = {'ts': 0.0, 'data': None, 'error': None}
_STATUS_STUCK_THRESHOLD_SEC = 1800
_FAST_TASKS_WATCH_SEC = 60
SSE_FAST_TASKS_SEC = 1.5
_fast_tasks_until = 0.0
_recent_submitted_jobs = OrderedDict()
_recent_submitted_lock = threading.Lock()


_session_secret_cached = None


def _session_secret():
    global _session_secret_cached
    if _session_secret_cached is not None:
        return _session_secret_cached
    SESSION_SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
    if SESSION_SECRET_FILE.exists():
        secret = SESSION_SECRET_FILE.read_text().strip()
    else:
        secret = secrets.token_urlsafe(48)
        SESSION_SECRET_FILE.write_text(secret)
        os.chmod(SESSION_SECRET_FILE, 0o600)
    _session_secret_cached = secret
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


def _login_rate_limited(client_ip='global'):
    now = int(time.time())
    key = str(client_ip or 'global')
    with _login_limits_lock:
        if len(_login_limits) > 512:
            expired = [k for k, v in _login_limits.items() if now - int(v.get('window') or 0) > 60]
            for k in expired:
                _login_limits.pop(k, None)
        entry = _login_limits.get(key)
        if not entry or now - int(entry.get('window') or 0) > 60:
            entry = {'window': now, 'count': 0}
            _login_limits[key] = entry
        entry['count'] = int(entry.get('count') or 0) + 1
        return entry['count'] > 20


def _format_proc_uptime():
    try:
        secs = int(float(Path('/proc/uptime').read_text().split()[0]))
        days, rem = divmod(secs, 86400)
        hours, rem = divmod(rem, 3600)
        mins = rem // 60
        parts = []
        if days:
            parts.append(f'{days} day' + ('s' if days != 1 else ''))
        if hours:
            parts.append(f'{hours} hour' + ('s' if hours != 1 else ''))
        if mins or not parts:
            parts.append(f'{mins} minute' + ('s' if mins != 1 else ''))
        return 'up ' + ', '.join(parts)
    except Exception:
        return ''


def _get_hostname():
    global _cached_hostname
    if _cached_hostname:
        return _cached_hostname
    try:
        name = socket.gethostname().strip()
        if name:
            _cached_hostname = name
            return name
    except Exception:
        pass
    return ''


def local_resources():
    def mem():
        try:
            data = {}
            for line in Path('/proc/meminfo').read_text().splitlines():
                k, rest = line.split(':', 1)
                data[k] = int(rest.strip().split()[0]) * 1024
            total = data.get('MemTotal', 0); avail = data.get('MemAvailable', 0)
            return {'total': total, 'available': avail, 'used': max(total-avail, 0), 'used_pct': round((total-avail)*100/total,1) if total else 0}
        except Exception as e:
            return {'error': str(e)}
    def disk(path):
        try:
            st = os.statvfs(path); total = st.f_blocks*st.f_frsize; free = st.f_bavail*st.f_frsize; used = total-free
            return {'path': path, 'total': total, 'free': free, 'used': used, 'used_pct': round(used*100/total,1) if total else 0}
        except Exception as e:
            return {'path': path, 'error': str(e)}
    try:
        load = [round(x,2) for x in os.getloadavg()]
    except Exception:
        load = [0,0,0]
    return {'hostname': _get_hostname(), 'uptime': _format_proc_uptime(), 'loadavg': load, 'cores': os.cpu_count() or 1, 'memory': mem(), 'disk_root': disk('/')}


def public_server_alias(raw: dict, index: int = 0) -> str:
    text = ' '.join(str(raw.get(k) or '') for k in ('name', 'host', 'hostname', 'os_name')).lower()
    if '167.71.16.104' in text or 'debian-s-1vcpu' in text:
        return '业务端'
    if '64.23.157.40' in text or '172.18.0.1' in text or raw.get('hostname') == 'vpn' or raw.get('name') in {'vpn', '监控'}:
        return '监控端'
    return '业务端' if index == 0 else ('监控端' if index == 1 else f'服务器 {index + 1}')


def sanitize_public_system(raw: dict, index: int = 0) -> dict:
    item = dict(raw)
    alias = public_server_alias(item, index)
    item['name'] = alias
    item['hostname'] = alias
    item['display_role'] = item.get('os_name') or ''
    item.pop('host', None)
    item.pop('port', None)
    item['containers'] = []
    return item

def beszel_summary():
    """Return public, sanitized Beszel server resource data.

    Reads local Beszel PocketBase sqlite database when available so ordinary
    users can see server resource usage without receiving a Beszel token.
    """
    now = time.time()
    with _beszel_cache_lock:
        if _beszel_cache['data'] is not None and now - _beszel_cache['ts'] < BESZEL_TTL:
            return _beszel_cache['data']
    info = {'url': BESZEL_URL, 'available': False, 'systems': []}
    try:
        if BESZEL_DB.exists():
            con = sqlite3.connect(f'file:{BESZEL_DB}?mode=ro', uri=True, timeout=3)
            con.row_factory = sqlite3.Row
            systems = {r['id']: dict(r) for r in con.execute('select id,name,host,status,updated from systems order by name')}
            details = {r['system']: dict(r) for r in con.execute('select system,hostname,cpu,cores,memory,os_name,kernel,updated from system_details')}
            latest = {}
            for sid in systems:
                r = con.execute(
                    "select system,type,created,updated,stats from system_stats where system=? and type='1m' order by created desc limit 1",
                    (sid,),
                ).fetchone()
                if r:
                    try:
                        stats = json.loads(r['stats'] or '{}')
                    except Exception:
                        stats = {}
                    latest[sid] = {'created': r['created'], 'updated': r['updated'], 'stats': stats}
            containers = {}
            for r in con.execute('select system,name,image,status,cpu,memory,updated from containers order by system,name'):
                containers.setdefault(r['system'], []).append({
                    'name': r['name'], 'image': r['image'], 'status': r['status'],
                    'cpu': r['cpu'], 'memory_mb': r['memory'], 'updated': r['updated']
                })
            out=[]
            for sid, sys in systems.items():
                st = latest.get(sid, {}).get('stats', {})
                det = details.get(sid, {})
                out.append({
                    'id': sid,
                    'name': sys.get('name') or det.get('hostname') or sys.get('host'),
                    'hostname': det.get('hostname') or sys.get('name'),
                    'host': sys.get('host'),
                    'status': sys.get('status'),
                    'updated': sys.get('updated'),
                    'os_name': det.get('os_name'),
                    'kernel': det.get('kernel'),
                    'cpu_name': det.get('cpu'),
                    'cores': det.get('cores'),
                    'memory_total': det.get('memory'),
                    'stats_updated': latest.get(sid, {}).get('created'),
                    'stats': {
                        'cpu_pct': st.get('cpu'),
                        'mem_total_gb': st.get('m'),
                        'mem_used_gb': st.get('mu'),
                        'mem_pct': st.get('mp'),
                        'swap_total_gb': st.get('s'),
                        'swap_used_gb': st.get('su'),
                        'disk_total_gb': st.get('d'),
                        'disk_used_gb': st.get('du'),
                        'disk_pct': st.get('dp'),
                        'disk_read_mb_s': st.get('dr'),
                        'disk_write_mb_s': st.get('dw'),
                        'bandwidth_b_s': st.get('b'),
                        'loadavg': st.get('la'),
                        'extra_filesystems': st.get('efs'),
                    },
                    'containers': containers.get(sid, [])[:12],
                })
            con.close()
            info['available'] = True
            info['systems'] = [sanitize_public_system(item, idx) for idx, item in enumerate(out)]
            with _beszel_cache_lock:
                _beszel_cache.update(ts=now, data=info)
            return info

        password = ''
        if BESZEL_LOGIN.exists():
            for line in BESZEL_LOGIN.read_text().splitlines():
                if line.startswith('Password:'):
                    password = line.split(':',1)[1].strip()
        if not password:
            info['error'] = 'beszel password not found'
            with _beszel_cache_lock:
                _beszel_cache.update(ts=now, data=info)
            return info
        body = json.dumps({'identity': 'admin@example.com', 'password': password}).encode()
        req = urllib.request.Request(BESZEL_LOCAL + '/api/collections/users/auth-with-password', data=body, headers={'content-type': 'application/json'})
        with urllib.request.urlopen(req, timeout=4) as r:
            token = json.loads(r.read().decode())['token']
        req = urllib.request.Request(BESZEL_LOCAL + '/api/collections/systems/records?perPage=50', headers={'Authorization': 'Bearer ' + token})
        with urllib.request.urlopen(req, timeout=4) as r:
            systems = json.loads(r.read().decode()).get('items', [])
        info['available'] = True
        info['systems'] = [sanitize_public_system({'name': s.get('name'), 'host': s.get('host'), 'port': s.get('port'), 'status': s.get('status'), 'updated': s.get('updated')}, idx) for idx, s in enumerate(systems)]
    except Exception as e:
        info['error'] = str(e)[:180]
    with _beszel_cache_lock:
        _beszel_cache.update(ts=now, data=info)
    return info


def _read_net_bytes():
    total_rx = total_tx = 0
    try:
        for line in Path('/proc/net/dev').read_text().splitlines()[2:]:
            name, rest = line.split(':', 1)
            if name.strip() == 'lo':
                continue
            vals = rest.split()
            total_rx += int(vals[0])
            total_tx += int(vals[8])
    except Exception:
        pass
    return total_rx, total_tx


def _cpu_times():
    try:
        vals = [int(x) for x in Path('/proc/stat').read_text().splitlines()[0].split()[1:]]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        return sum(vals), idle
    except Exception:
        return 0, 0


def live_local_resources():
    """Lightweight live stats using deltas since the previous request.

    The old 0.25s instant sample often returned 0% on an idle 1-core VPS
    because no non-idle jiffy occurred inside that tiny window. Using the
    delta between dashboard refreshes produces a smoother and more truthful
    2s-ish average, matching the frontend refresh cadence.
    """
    now = time.monotonic()
    cpu_now = _cpu_times()
    net_now = _read_net_bytes()
    with _live_sample_lock:
        prev_ts = _live_sample.get('ts') or 0.0
        prev_cpu = _live_sample.get('cpu')
        prev_net = _live_sample.get('net')
        _live_sample.update(ts=now, cpu=cpu_now, net=net_now)
    if prev_cpu and cpu_now[0] > prev_cpu[0]:
        total_delta = max(cpu_now[0] - prev_cpu[0], 1)
        idle_delta = max(cpu_now[1] - prev_cpu[1], 0)
        cpu_pct = round(max(0, min(100, (1 - (idle_delta / total_delta)) * 100)), 1)
    else:
        cpu_pct = None
    elapsed = max(now - prev_ts, 0.001) if prev_ts else None
    if prev_net and elapsed:
        rx_bps = max(0, int((net_now[0] - prev_net[0]) / elapsed))
        tx_bps = max(0, int((net_now[1] - prev_net[1]) / elapsed))
    else:
        rx_bps = tx_bps = 0
    base = local_resources()
    base['cpu_pct'] = cpu_pct
    base['net'] = {'rx_bps': rx_bps, 'tx_bps': tx_bps}
    return base


def _merge_local_resource_view(payload, live=None):
    if not isinstance(payload, dict):
        return payload
    live = live or live_local_resources()
    merged = dict(payload)
    resources = dict(merged.get('resources') or {})
    if live.get('memory'):
        resources['memory'] = live.get('memory')
    if live.get('disk_root'):
        resources['disk_root'] = live.get('disk_root')
    if live.get('loadavg') is not None:
        resources['loadavg'] = live.get('loadavg')
    resources['cpu_pct'] = live.get('cpu_pct')
    resources['net'] = live.get('net') or {'rx_bps': 0, 'tx_bps': 0}
    merged['resources'] = resources
    host = dict(merged.get('host') or {})
    if live.get('hostname') and not host.get('hostname'):
        host['hostname'] = live.get('hostname')
    if live.get('uptime') and not host.get('uptime'):
        host['uptime'] = live.get('uptime')
    if live.get('cores') and not host.get('cores'):
        host['cores'] = live.get('cores')
    merged['host'] = host
    return merged


def _system_from_live(name, live, role=''):
    res = live.get('resources') or {}
    mem = res.get('memory') or {}
    disk = res.get('disk_root') or {}
    net = res.get('net') or {}
    return {
        'name': name,
        'hostname': (live.get('host') or {}).get('hostname') or name,
        'status': 'up',
        'updated': live.get('generated_at'),
        'os_name': role,
        'stats_updated': live.get('generated_at'),
        'stats': {
            'cpu_pct': res.get('cpu_pct'),
            'mem_total_gb': (mem.get('total') or 0) / 1024 / 1024 / 1024,
            'mem_used_gb': (mem.get('used') or 0) / 1024 / 1024 / 1024,
            'mem_pct': mem.get('used_pct'),
            'disk_total_gb': (disk.get('total') or 0) / 1024 / 1024 / 1024,
            'disk_used_gb': (disk.get('used') or 0) / 1024 / 1024 / 1024,
            'disk_pct': disk.get('used_pct'),
            'bandwidth_b_s': [net.get('rx_bps') or 0, net.get('tx_bps') or 0],
            'loadavg': res.get('loadavg'),
        },
        'containers': [],
    }



_navidrome_cfg_cache = {'mtime': 0, 'data': None}


def _load_navidrome_config():
    if not NAVIDROME_CONFIG.exists():
        return {'enabled': False, 'error': 'navidrome config not found'}
    try:
        mtime = NAVIDROME_CONFIG.stat().st_mtime
        if _navidrome_cfg_cache['data'] is not None and _navidrome_cfg_cache['mtime'] == mtime:
            return dict(_navidrome_cfg_cache['data'])
        cfg = json.loads(NAVIDROME_CONFIG.read_text())
        cfg.setdefault('api_version', '1.16.1')
        cfg.setdefault('client', 'amd-dashboard')
        cfg['url'] = (cfg.get('url') or '').rstrip('/')
        if not cfg.get('enabled', True):
            return {'enabled': False, 'error': 'navidrome disabled'}
        for key in ('url', 'username', 'password'):
            if not cfg.get(key):
                return {'enabled': False, 'error': f'navidrome {key} missing'}
        _navidrome_cfg_cache['mtime'] = mtime
        _navidrome_cfg_cache['data'] = dict(cfg)
        return cfg
    except Exception as e:
        return {'enabled': False, 'error': str(e)[:180]}


def _navidrome_params(cfg, extra=None):
    salt = secrets.token_hex(6)
    params = {
        'u': cfg['username'],
        't': hashlib.md5((cfg['password'] + salt).encode()).hexdigest(),
        's': salt,
        'v': cfg.get('api_version', '1.16.1'),
        'c': cfg.get('client', 'amd-dashboard'),
        'f': 'json',
    }
    if extra:
        params.update(extra)
    return params


def _navidrome_call(cfg, method, params=None, timeout=20):
    url = cfg['url'] + f'/rest/{method}.view?' + urlencode(_navidrome_params(cfg, params or {}))
    # A browser-like UA avoids Cloudflare 1010 blocks on some API paths while
    # keeping credentials server-side only.
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (compatible; amd-dashboard/1.0)'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode())
    sub = data.get('subsonic-response') or {}
    if sub.get('status') != 'ok':
        err = sub.get('error') or {}
        raise RuntimeError(err.get('message') or f'Navidrome {method} failed')
    return sub


def _flatten_artists(artists_payload):
    out = []
    for idx in (artists_payload.get('index') or []):
        out.extend(idx.get('artist') or [])
    return out


def _normal_album(a):
    return {
        'id': a.get('id'),
        'name': a.get('name'),
        'artist': a.get('artist') or a.get('displayArtist'),
        'artist_id': a.get('artistId'),
        'song_count': a.get('songCount'),
        'duration': a.get('duration'),
        'year': a.get('year'),
        'genre': a.get('genre'),
        'created': a.get('created'),
        'played': a.get('played'),
        'cover_art': a.get('coverArt'),
        'source': 'navidrome',
    }


def _normal_song(s):
    return {
        'id': s.get('id'),
        'title': s.get('title'),
        'artist': s.get('artist'),
        'album': s.get('album'),
        'duration': s.get('duration'),
        'track': s.get('track'),
        'year': s.get('year'),
        'genre': s.get('genre'),
        'created': s.get('created'),
        'cover_art': s.get('coverArt'),
        'source': 'navidrome',
    }


def _normal_artist(a):
    return {
        'id': a.get('id'),
        'name': a.get('name'),
        'album_count': a.get('albumCount'),
        'cover_art': a.get('coverArt'),
        'source': 'navidrome',
    }



def _search_norm(value):
    return ''.join(ch for ch in (value or '').casefold() if ch.isalnum())


def _contains_collab_name(value):
    text = (value or '').casefold()
    markers = [' & ', ' feat', ' ft.', ' x ', ',', '、', '，', '/', ' with ', '＋', '+', ' vs ']
    return any(m in text for m in markers)


def _is_short_latin_query(query):
    q = _search_norm(query)
    return 0 < len(q) <= 4 and q.isascii() and q.isalpha()


def _rank_text(value, query):
    name = value or ''
    n = _search_norm(name)
    q = _search_norm(query)
    if not q:
        return 1000
    short_latin = _is_short_latin_query(query)
    if n == q:
        score = 0
    elif n.startswith(q):
        score = (65 if short_latin else 10) + max(0, len(n) - len(q)) / 100
    elif q in n:
        score = (160 if short_latin else 40) + n.find(q) / 10
    else:
        score = 300
    if _contains_collab_name(name):
        score += 35
    return score


def _rank_artist(a, query):
    return (_rank_text(a.get('name'), query), -(a.get('albumCount') or 0), (a.get('name') or '').casefold())


def _rank_album(a, query):
    return (min(_rank_text(a.get('name'), query), _rank_text(a.get('artist') or a.get('displayArtist'), query) + 5), -(a.get('songCount') or 0), (a.get('name') or '').casefold())


def _rank_song(s, query):
    return (min(_rank_text(s.get('title'), query), _rank_text(s.get('artist'), query) + 5, _rank_text(s.get('album'), query) + 8), (s.get('album') or '').casefold(), s.get('track') or 9999)


_navidrome_artists_cache = {'ts': 0.0, 'artists': None, 'server': None}
_navidrome_artists_lock = threading.Lock()
NAVIDROME_ARTISTS_TTL = int(os.environ.get('AMD_DASHBOARD_NAVIDROME_ARTISTS_TTL', '300'))
_suggest_cache = OrderedDict()
_suggest_cache_lock = threading.Lock()
SUGGEST_CACHE_TTL = 60


def _get_navidrome_artists(cfg, force=False):
    now = time.time()
    with _navidrome_artists_lock:
        if not force and _navidrome_artists_cache['artists'] is not None and now - _navidrome_artists_cache['ts'] < NAVIDROME_ARTISTS_TTL:
            return _navidrome_artists_cache['artists'], _navidrome_artists_cache['server'] or {}
    ping = _navidrome_call(cfg, 'ping')
    server = {'type': ping.get('type'), 'version': ping.get('version'), 'server_version': ping.get('serverVersion')}
    artists_payload = _navidrome_call(cfg, 'getArtists').get('artists') or {}
    artists_all = _flatten_artists(artists_payload)
    for a in artists_all:
        a['_norm'] = _search_norm(a.get('name'))
    with _navidrome_artists_lock:
        _navidrome_artists_cache.update(ts=time.time(), artists=artists_all, server=server)
    return artists_all, server


def _rerank_search_results(query, artists, albums, songs, artists_all):
    qn = _search_norm(query)
    # Navidrome may miss exact artist hits for romanized/international names.
    # Merge a cached getArtists scan, then rank exact/prefix matches first.
    artist_by_id = {a.get('id'): a for a in artists if a.get('id')}
    if qn:
        for a in artists_all:
            an = a.get('_norm')
            if an is None:
                an = _search_norm(a.get('name') or '')
            if qn in an and a.get('id') not in artist_by_id:
                artist_by_id[a.get('id')] = a
    ranked_artists = sorted(artist_by_id.values(), key=lambda a: _rank_artist(a, query))
    # Keep direct matches first and hide loose substring noise. For short
    # Latin artist names such as Ado, exact artist matches should not be mixed
    # with unrelated prefix/substring hits like Adomiori, Madonna or Shadowgram.
    primary = [a for a in ranked_artists if _rank_text(a.get('name'), query) < 35]
    direct = [a for a in ranked_artists if _rank_text(a.get('name'), query) < 80]
    if _is_short_latin_query(query) and primary:
        ranked_artists = [a for a in ranked_artists if _rank_text(a.get('name'), query) < 60]
    else:
        ranked_artists = primary or direct or ranked_artists[:20]
    ranked_albums = sorted(albums, key=lambda a: _rank_album(a, query))
    ranked_songs = sorted(songs, key=lambda s: _rank_song(s, query))
    return ranked_artists, ranked_albums, ranked_songs


def navidrome_cached_totals(artist_count=None, force=False):
    now = time.time()
    if not force and NAVIDROME_STATS_CACHE.exists():
        try:
            cached = json.loads(NAVIDROME_STATS_CACHE.read_text())
            if now - float(cached.get('generated_at') or 0) < NAVIDROME_STATS_TTL:
                return cached
        except Exception:
            pass
    # Avoid blocking public page loads with a 3-minute full-library count.
    # Return stale/manual cache if present; otherwise report unknown totals.
    if NAVIDROME_STATS_CACHE.exists():
        try:
            cached = json.loads(NAVIDROME_STATS_CACHE.read_text())
            cached['stale'] = True
            return cached
        except Exception:
            pass
    return {
        'generated_at': int(time.time()),
        'artists': artist_count,
        'albums': None,
        'songs': None,
        'source': 'not_counted',
    }

def navidrome_status(force=False, query=''):
    now = time.time()
    query = (query or '').strip()
    use_cache = not force and not query
    if use_cache and _navidrome_cache['data'] is not None and now - _navidrome_cache['ts'] < NAVIDROME_TTL:
        return _navidrome_cache['data']
    cfg = _load_navidrome_config()
    if not cfg.get('enabled', True):
        return {'ok': False, 'generated_at': int(time.time()), 'configured': False, 'error': cfg.get('error') or 'disabled'}
    try:
        artists_all, server_info = _get_navidrome_artists(cfg, force=bool(force and not query))
        totals = navidrome_cached_totals(artist_count=len(artists_all), force=False)
        if query:
            search = _navidrome_call(cfg, 'search3', {'query': query, 'artistCount': 120, 'albumCount': 120, 'songCount': 200}).get('searchResult3') or {}
            albums = search.get('album') or []
            songs = search.get('song') or []
            artists = search.get('artist') or []
            artists, albums, songs = _rerank_search_results(query, artists, albums, songs, artists_all)
            mode = 'search'
        else:
            albums = (_navidrome_call(cfg, 'getAlbumList2', {'type': 'newest', 'size': 80, 'offset': 0}).get('albumList2') or {}).get('album') or []
            songs = (_navidrome_call(cfg, 'search3', {'query': '', 'artistCount': 0, 'albumCount': 0, 'songCount': 80}).get('searchResult3') or {}).get('song') or []
            artists = sorted(artists_all, key=lambda x: (-(x.get('albumCount') or 0), (x.get('name') or '').lower()))[:80]
            mode = 'overview'
        payload = {
            'ok': True,
            'configured': True,
            'generated_at': int(time.time()),
            'mode': mode,
            'server': server_info,
            'summary': {
                'artists': totals.get('artists') if totals.get('artists') is not None else len(artists_all),
                'albums': totals.get('albums'),
                'songs': totals.get('songs'),
                'stats_generated_at': totals.get('generated_at'),
                'stats_source': totals.get('source'),
                'stats_stale': bool(totals.get('stale')),
                'albums_shown': len(albums),
                'songs_shown': len(songs),
                'artist_sample': len(artists),
            },
            'artists': [_normal_artist(a) for a in artists[:120]],
            'albums': [_normal_album(a) for a in albums[:120]],
            'songs': [_normal_song(s) for s in songs[:200]],
        }
        if use_cache:
            _navidrome_cache.update(ts=now, data=payload, error=None)
        return payload
    except Exception as e:
        fallback = _navidrome_cache.get('data') if not query else None
        if fallback:
            out = dict(fallback)
            out['ok'] = False
            out['stale'] = True
            out['error'] = str(e)[:300]
            return out
        return {'ok': False, 'configured': True, 'generated_at': int(time.time()), 'error': str(e)[:300]}


def navidrome_artist_detail(artist_id):
    cfg = _load_navidrome_config()
    if not cfg.get('enabled', True):
        return {'ok': False, 'configured': False, 'error': cfg.get('error') or 'disabled'}
    artist_id = (artist_id or '').strip()
    if not artist_id:
        return {'ok': False, 'configured': True, 'error': 'artist id missing'}
    try:
        data = _navidrome_call(cfg, 'getArtist', {'id': artist_id}).get('artist') or {}
        albums = data.get('album') or []
        return {
            'ok': True,
            'type': 'artist',
            'generated_at': int(time.time()),
            'artist': _normal_artist(data),
            'albums': [_normal_album(a) for a in albums],
            'summary': {'albums': len(albums)},
        }
    except Exception as e:
        return {'ok': False, 'configured': True, 'type': 'artist', 'generated_at': int(time.time()), 'error': str(e)[:300]}



def _b64url(value):
    raw = value if isinstance(value, bytes) else str(value).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip('=')


def _local_user_db():
    from extras.telegram_bot.src.db import user_db
    return user_db


def _local_maintenance_module():
    from extras.telegram_bot.src.maintenance_gate import maintenance_state, set_maintenance_enabled
    return maintenance_state, set_maintenance_enabled


def _download_library_path(path_hint):
    text = (path_hint or '').strip()
    root = DOWNLOAD_LIBRARY_ROOT.resolve()
    target = Path(text).expanduser()
    resolved = target.resolve() if target.is_absolute() else (root / target).resolve()
    if resolved != root and root not in resolved.parents:
        raise ValueError('path outside download library')
    return resolved


def _audio_track_rows(path_hint):
    root = _download_library_path(path_hint)
    if not root.exists():
        return []
    tracks = []
    for path in sorted(root.rglob('*')):
        if not path.is_file() or path.suffix.lower() not in {'.m4a', '.mp4', '.flac', '.mp3', '.ogg', '.opus', '.wav', '.aac', '.alac'}:
            continue
        title = path.stem
        track_no = None
        disc_no = None
        fmt = path.suffix.lstrip('.').upper() or 'Audio'
        try:
            media = MutagenFile(str(path), easy=True)
            if media:
                title = ((media.get('title') or [title])[0] or title).strip()
                track_raw = (media.get('tracknumber') or media.get('track') or [None])[0]
                disc_raw = (media.get('discnumber') or media.get('disc') or [None])[0]
                if track_raw:
                    match = __import__('re').search(r'\d+', str(track_raw))
                    if match:
                        track_no = int(match.group(0))
                if disc_raw:
                    match = __import__('re').search(r'\d+', str(disc_raw))
                    if match:
                        disc_no = int(match.group(0))
        except Exception:
            pass
        tracks.append({
            'title': title,
            'track': track_no,
            'disc': disc_no,
            'file': path.name,
            'bytes': int(path.stat().st_size),
            'format': fmt,
        })
    tracks.sort(key=lambda item: ((item.get('disc') or 0), (item.get('track') or 10**9), item.get('file') or ''))
    return tracks


def _local_download_cover_bytes(path_hint):
    root = _download_library_path(path_hint)
    if not root.exists():
        raise FileNotFoundError('path not found')
    names = {'cover', 'folder', 'front', 'album', 'artwork'}
    covers = []
    for path in root.rglob('*'):
        if not path.is_file() or path.suffix.lower() not in {'.jpg', '.jpeg', '.png', '.webp'}:
            continue
        stem = path.stem.lower()
        if stem in names or 'cover' in stem:
            covers.append(path)
    if not covers:
        raise FileNotFoundError('cover not found')
    target = sorted(covers, key=lambda p: (p.name.lower() != 'cover.jpg', p.name.lower()))[0]
    suffix = target.suffix.lower()
    ctype = 'image/jpeg' if suffix in {'.jpg', '.jpeg'} else 'image/png' if suffix == '.png' else 'image/webp'
    return target.read_bytes(), ctype


def _local_download_json(args, timeout=180):
    if not args:
        raise RuntimeError('missing local download action')
    action = args[0]
    if action == 'dashboard-album-api':
        action = args[1] if len(args) > 1 else ''
        args = args[1:]
    if action == 'web-auth':
        if len(args) < 2:
            raise RuntimeError('missing web-auth payload')
        payload = json.loads(base64.urlsafe_b64decode((args[1] + '=' * (-len(args[1]) % 4)).encode()).decode())
        return _local_user_db().verify_web_account_sync(str(payload.get('username') or '').strip(), str(payload.get('password') or ''))
    if action == 'maintenance-status':
        maintenance_state, _ = _local_maintenance_module()
        state = maintenance_state()
        state.setdefault('ok', True)
        return state
    if action == 'maintenance-set':
        if len(args) < 2:
            raise RuntimeError('missing maintenance payload')
        payload = json.loads(base64.urlsafe_b64decode((args[1] + '=' * (-len(args[1]) % 4)).encode()).decode())
        _, set_maintenance_enabled = _local_maintenance_module()
        state = set_maintenance_enabled(bool(payload.get('enabled')), payload.get('reason'), payload.get('updated_by'))
        state.setdefault('ok', True)
        return state
    if action == 'download':
        if len(args) < 2:
            raise RuntimeError('missing download payload')
        payload = json.loads(base64.urlsafe_b64decode((args[1] + '=' * (-len(args[1]) % 4)).encode()).decode())
        from tools.dashboard_album_server import queue_download
        return queue_download(payload)
    if action == 'tracks':
        if len(args) < 2:
            raise RuntimeError('missing tracks path')
        path_hint = base64.urlsafe_b64decode((args[1] + '=' * (-len(args[1]) % 4)).encode()).decode()
        return {'ok': True, 'tracks': _audio_track_rows(path_hint)}
    raise RuntimeError(f'unsupported local action: {action}')


def _local_download_raw(args, timeout=180):
    if not args:
        raise RuntimeError('missing local download action')
    action = args[0]
    if action == 'dashboard-album-api':
        action = args[1] if len(args) > 1 else ''
        args = args[1:]
    if action == 'cover':
        if len(args) < 2:
            raise RuntimeError('missing cover path')
        path_hint = base64.urlsafe_b64decode((args[1] + '=' * (-len(args[1]) % 4)).encode()).decode()
        body, ctype = _local_download_cover_bytes(path_hint)
        return f'content-type: {ctype}\n\n'.encode() + body
    raise RuntimeError(f'unsupported local raw action: {action}')


def _ssh_base_cmd(target, connect_timeout=8):
    return [
        'ssh', '-i', str(KEY),
        '-o', 'BatchMode=yes',
        '-o', 'StrictHostKeyChecking=yes',
        '-o', f'UserKnownHostsFile={KNOWN}',
        '-o', f'ConnectTimeout={int(connect_timeout)}',
        '-o', 'ControlMaster=auto',
        '-o', 'ControlPersist=120',
        '-o', f'ControlPath={BASE}/keys/ssh_mux_%r_%h_%p',
        target,
    ]


def _download_command(args):
    if DOWNLOAD_MODE == 'local':
        return [str(Path(DOWNLOAD_ROOT) / '.venv/bin/python'), str(Path(DOWNLOAD_ROOT) / 'tools/dashboard_album_server.py'), *args]
    return [*_ssh_base_cmd(DOWNLOAD_TARGET, 8), *args]


def _ssh_download_raw(args, timeout=180):
    if DOWNLOAD_MODE == 'local':
        return _local_download_raw(args, timeout=timeout)
    p = subprocess.run(_download_command(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout or f'download command exited {p.returncode}'.encode())[-500:].decode(errors='ignore'))
    return p.stdout


def _ssh_download_json(args, timeout=180):
    if DOWNLOAD_MODE == 'local':
        return _local_download_json(args, timeout=timeout)
    p = subprocess.run(_download_command(args), text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout or f'download command exited {p.returncode}')[-500:])
    lines = [line for line in (p.stdout or '').splitlines() if line.strip()]
    if not lines:
        raise RuntimeError('empty download api response')
    return json.loads(lines[-1])


def album_search(query, limit=8, source='apple_music', exact=False, storefront='us', language='zh-Hans-CN'):
    return local_album_search(query, limit, source, exact, storefront, language)

def artist_search(query, limit=5, source='apple_music', storefront='us', language='zh-Hans-CN'):
    return local_artist_search(query, limit, source, storefront, language)

def track_search(query, limit=10, source='apple_music', storefront='us', language='zh-Hans-CN'):
    return local_track_search(query, limit, source, storefront, language)


def album_detail(source, album_id, storefront='us'):
    return local_album_detail(source, album_id, storefront)


def sync_library_index():
    return local_sync_library_index()


def is_admin_user(user):
    return (user or {}).get('role') == 'admin'


def _cached_maintenance_snapshot():
    now = time.time()
    with _maintenance_cache_lock:
        if _maintenance_cache['data'] is not None and now - _maintenance_cache['ts'] < MAINTENANCE_TTL:
            return dict(_maintenance_cache['data'])
    return None


def maintenance_status(force=False):
    if not force:
        cached = _cached_maintenance_snapshot()
        if cached is not None:
            return cached
    try:
        state = _ssh_download_json(["dashboard-album-api", "maintenance-status"], timeout=30)
        state.setdefault("ok", True)
        with _maintenance_cache_lock:
            _maintenance_cache.update(ts=time.time(), data=dict(state))
        return state
    except Exception:
        with _maintenance_cache_lock:
            if _maintenance_cache['data'] is not None:
                return dict(_maintenance_cache['data'])
        return {"ok": True, "enabled": False, "reason": ""}


def set_maintenance_status(enabled, reason='', user=None):
    payload = {
        'enabled': bool(enabled),
        'reason': (reason or '').strip(),
        'updated_by': (user or {}).get('username') or 'dashboard',
    }
    state = _ssh_download_json(['dashboard-album-api', 'maintenance-set', _b64url(json.dumps(payload, ensure_ascii=False, separators=(',', ':')))], timeout=30)
    state.setdefault('ok', True)
    with _maintenance_cache_lock:
        _maintenance_cache.update(ts=time.time(), data=dict(state))
    return state


def download_album_tracks(path_hint, source=''):
    path_hint = (path_hint or '').strip()
    if not path_hint:
        return {'ok': False, 'error': 'path missing', 'tracks': []}
    return _ssh_download_json(['dashboard-album-api', 'tracks', _b64url(path_hint), (source or '').strip().lower()], timeout=45)


# ---------------------------------------------------------------------------
# FIX-A2: Pre-submit "already uploaded" detection
# ---------------------------------------------------------------------------
import unicodedata as _ud

_APPLE_RESOURCE_TYPES = {'album', 'song', 'artist', 'playlist', 'music-video', 'curator', 'station'}
_APPLE_NON_ALBUM_TYPES = {'song', 'artist', 'playlist', 'music-video', 'curator', 'station'}
_APPLE_NON_ALBUM_ROW_TYPES = ('song', 'playlist')


def _bot_db_paths():
    """Yield candidate paths for bot_database.db, most-specific first."""
    seen = set()
    for candidate in (
        Path(DOWNLOAD_BASE) / 'extras/telegram_bot/bot_database.db',
        Path('/opt/applemusicdecrypt/extras/telegram_bot/bot_database.db'),
    ):
        key = str(candidate)
        if key not in seen:
            seen.add(key)
            yield candidate


def _safe_check_str(value):
    """Coerce an arbitrary payload/DB value into a clean UTF-8 stripped string."""
    if value is None:
        return ''
    if isinstance(value, bytes):
        text = value.decode('utf-8', errors='replace')
    elif isinstance(value, str):
        text = value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        text = str(value)
    else:
        return ''
    # Scrub any lone surrogates so sqlite3 parameter binding / urllib never raise
    return text.encode('utf-8', errors='replace').decode('utf-8').strip()


def _normalize_upload_check_key(value):
    """Normalize a string for loose matching (casefold, strip punctuation/spaces).
    Mirrors bot's normalize_album_key logic character-for-character."""
    raw = _safe_check_str(value)
    if not raw:
        return ''
    text = _ud.normalize('NFKC', raw).casefold()
    text = re.sub(r"[\s\-_–—:：·・/\\|,，.。'\"‘’“”()[\]{}]+", '', text)
    return text


def _strip_url_locale(url):
    """Remove volatile query params (e.g. l=zh-Hans-CN) from an Apple Music URL
    so that locale-variant URLs compare equal to the stored source_url."""
    try:
        raw = _safe_check_str(url)
        if not raw:
            return ''
        from urllib.parse import urlparse, urlencode, parse_qs as _pqs
        parsed = urlparse(raw)
        qs = _pqs(parsed.query, keep_blank_values=False)
        volatile = {'l', 'uo', 'app', 'at', 'ct', 'ls', 'itscg', 'itsct'}
        cleaned_qs = {
            k: v[0] for k, v in sorted(qs.items())
            if v and k.lower() not in volatile
        }
        new_query = urlencode(cleaned_qs)
        path = parsed.path.rstrip('/') if len(parsed.path) > 1 else parsed.path
        return parsed._replace(
            scheme=(parsed.scheme or '').lower(),
            netloc=(parsed.netloc or '').lower(),
            path=path,
            params='',
            query=new_query,
            fragment='',
        ).geturl()
    except Exception:
        return _safe_check_str(url)


def _extract_apple_url_type(url):
    """Return the Apple Music resource type ('album', 'song', 'artist', 'playlist', ...)
    from the URL path, accounting for optional storefront prefix."""
    try:
        segs = [s for s in urlparse(_safe_check_str(url)).path.split('/') if s]
        if not segs:
            return ''
        first = segs[0].lower()
        if first in _APPLE_RESOURCE_TYPES:
            return first
        if len(segs) >= 2:
            return segs[1].lower()
    except Exception:
        pass
    return ''


def _extract_apple_id_from_url(url):
    """Extract the numeric Apple Music album ID from the URL path.
    e.g. https://music.apple.com/cn/album/lostandfound/1869542654 → '1869542654'
    Supports legacy id<digits> suffix and storefront-less /album/song/<id>.
    Returns None for non-album URLs (song/artist/playlist) or if not found."""
    try:
        segs = [s for s in urlparse(_safe_check_str(url)).path.split('/') if s]
        if not segs:
            return None
        url_type = _extract_apple_url_type(url)
        if url_type in _APPLE_NON_ALBUM_TYPES:
            return None
        last = segs[-1]
        if re.fullmatch(r'[0-9]+', last):
            return last
        if url_type == 'album':
            m = re.fullmatch(r'id([0-9]+)', last, re.IGNORECASE)
            if m:
                return m.group(1)
    except Exception:
        pass
    return None


def _extract_song_id_from_url(url):
    """Extract the track-level ID from a single-track Apple Music URL.
    Supports both:
      - https://music.apple.com/cn/album/song/1869542654?i=376542123 → '376542123'
      - https://music.apple.com/cn/song/song-name/376542123 → '376542123'
    Returns None if not a single-track URL."""
    try:
        parsed = urlparse(_safe_check_str(url))
        qs = parse_qs(parsed.query, keep_blank_values=False)
        for k, vals in qs.items():
            if k.lower() == 'i' and vals:
                cand = vals[0].strip()
                if re.fullmatch(r'[0-9]+', cand):
                    return cand
        if _extract_apple_url_type(url) == 'song':
            segs = [s for s in parsed.path.split('/') if s]
            if segs:
                m = re.fullmatch(r'(?:id)?([0-9]+)', segs[-1], re.IGNORECASE)
                if m:
                    return m.group(1)
    except Exception:
        pass
    return None


def _escape_like(value):
    return value.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


def _is_track_or_playlist_row(row, has_source_type, has_source_url):
    """Return True if a task_runs row represents a single-track or playlist
    submission (which must never mark an entire album as uploaded)."""
    if has_source_type and _safe_check_str(row['source_type']).lower() in _APPLE_NON_ALBUM_ROW_TYPES:
        return True
    if has_source_url:
        stored_url = _safe_check_str(row['source_url'])
        if stored_url:
            if _extract_song_id_from_url(stored_url):
                return True
            if _extract_apple_url_type(stored_url) in _APPLE_NON_ALBUM_ROW_TYPES:
                return True
    return False


def _open_bot_db_ro(db_path):
    """Open bot_database.db strictly read-only with zero sidecar writes."""
    from urllib.parse import quote as _quote
    if not db_path.is_file() or db_path.stat().st_size == 0:
        return None
    use_immutable = False
    try:
        with db_path.open('rb') as fh:
            hdr = fh.read(20)
        # Cleanly-closed WAL DB with no -wal/-shm sidecars: immutable=1 prevents
        # SQLite from creating -wal/-shm files on read.  If -wal/-shm exist, do
        # NOT set immutable=1 so live WAL frames and locks are respected.
        if len(hdr) == 20 and hdr[18:20] == b'\x02\x02':
            wal_file = db_path.parent / (db_path.name + '-wal')
            shm_file = db_path.parent / (db_path.name + '-shm')
            if not wal_file.exists() and not shm_file.exists():
                use_immutable = True
    except Exception:
        use_immutable = False
    db_uri = 'file:' + _quote(str(db_path)) + ('?mode=ro&immutable=1' if use_immutable else '?mode=ro')
    conn = sqlite3.connect(db_uri, uri=True, timeout=1.5)
    conn.row_factory = sqlite3.Row
    conn.text_factory = lambda b: b.decode('utf-8', 'replace') if isinstance(b, bytes) else str(b)
    return conn


# Statuses the bot considers "completed" — see duplicate_album_guard.py line 23:
#   COMPLETED_TASK_STATUSES = {"cached", "uploaded", "done"}
_UPLOADED_STATUSES = ('uploaded', 'cached', 'done')
_UPLOADED_STATUS_LIST_SQL = "(" + ",".join(f"'{s}'" for s in _UPLOADED_STATUSES) + ")"
_UPLOADED_STATUS_SQL = f"status IN {_UPLOADED_STATUS_LIST_SQL}"


def _request_has_incomplete_tracks(conn, row, cols):
    """Return True if the matched album request still has unrecovered failed or
    incomplete tracks, so re-submitting the album is not blocked."""
    if 'request_id' not in cols:
        return False
    req_id = _safe_check_str(row['request_id'])
    if not req_id:
        return False
    clauses = ["request_id = ?"]
    params = [req_id]
    if 'source_url' in cols:
        row_url = _safe_check_str(row['source_url'])
        if row_url:
            clauses.append("source_url = ?")
            params.append(row_url)
    is_artist_batch = ('source_type' in cols and _safe_check_str(row['source_type']).lower() == 'artist')
    if ('source_url' not in cols or not _safe_check_str(row['source_url']) or is_artist_batch) and 'album' in cols:
        row_album = _safe_check_str(row['album'])
        if row_album:
            clauses.append("album = ?")
            params.append(row_album)
    where_sql = " AND ".join(clauses)
    if 'song_id' in cols:
        bad = conn.execute(
            f"SELECT 1 FROM task_runs t1 WHERE {where_sql} "
            f"AND COALESCE(t1.status, '') NOT IN {_UPLOADED_STATUS_LIST_SQL} "
            f"AND NOT ("
            f"  COALESCE(t1.song_id, '') != '' AND EXISTS ("
            f"    SELECT 1 FROM task_runs t2 "
            f"    WHERE t2.song_id = t1.song_id AND t2." + _UPLOADED_STATUS_SQL +
            f"  )"
            f") LIMIT 1",
            tuple(params),
        ).fetchone()
    else:
        bad = conn.execute(
            f"SELECT 1 FROM task_runs t1 WHERE {where_sql} "
            f"AND COALESCE(t1.status, '') NOT IN {_UPLOADED_STATUS_LIST_SQL} LIMIT 1",
            tuple(params),
        ).fetchone()
    return bool(bad)


def _expand_localized_artist_candidates(artist_cands):
    """Expand artist candidates with raw/localized aliases when available.

    Fail-open: if the localization module is not loaded or raises, returns the
    deduplicated original candidates unchanged.
    """
    out = []
    seen = set()

    def _add(val):
        s = _safe_check_str(val)
        if s and s not in seen:
            seen.add(s)
            out.append(s)

    for cand in artist_cands:
        _add(cand)

    try:
        import sys as _sys
        am_mod = _sys.modules.get('search.providers.apple_music')
        expand_fn = getattr(am_mod, 'expand_artist_aliases', None) if am_mod is not None else None
        if callable(expand_fn):
            for cand in list(out):
                for alias in (expand_fn(cand) or ()):
                    _add(alias)
    except Exception:
        pass
    return out


def _check_already_uploaded(payload):
    """Return True if task_runs contains a completed record matching the
    submitted album/track/URL.  Fail-open: any error → returns False
    (allow queue).

    Matching strategy (in priority order, consistent with bot dedup):
      0. If the URL is a single-track link (?i=<song_id> or /song/<id>), match
         task_runs.song_id (and track URL fallback) first — prevents false
         positives where only *some* tracks of an album were uploaded.
         (Mirrors bot's _match_recent_task_submission which queries by song_id.)
         For single-track links, Strategy 1/2 (album ID) is skipped, and
         Strategy 3 requires (artist/album_artist, album, title) track-level match.
      1. For album-level links, match the Apple Music numeric album ID extracted
         from the URL path against task_runs (excluding single-track/playlist
         rows and partially failed album requests).
      2. payload.album_id matched against album-level task_runs records.
      3. Normalized (artist/album_artist, album) pair matched against album-level
         records (excluding single-track and playlist rows).

    Completed statuses checked: 'uploaded', 'cached', 'done' — consistent
    with the bot's COMPLETED_TASK_STATUSES set in duplicate_album_guard.py.
    """
    conn = None
    try:
        if not isinstance(payload, dict):
            return False

        url = _safe_check_str(payload.get('url'))
        artist_field = _safe_check_str(payload.get('artist'))
        album_artist_field = _safe_check_str(payload.get('album_artist'))
        raw_artist_field = _safe_check_str(payload.get('raw_artist'))
        raw_album_artist_field = _safe_check_str(payload.get('raw_album_artist'))
        album_raw = _safe_check_str(payload.get('album'))
        title_raw = _safe_check_str(payload.get('title'))
        album_id_payload = _safe_check_str(payload.get('album_id'))

        # Detect single-track link: ?i=<song_id> or /song/.../<song_id>
        song_id = _extract_song_id_from_url(url)
        is_single_track = bool(song_id)
        url_type = _extract_apple_url_type(url)

        # Multi-album / non-track URLs (artist, playlist, music-video, ...) are
        # resolved per-item by the bot; never pre-block them as a single album.
        if not is_single_track and url_type in _APPLE_NON_ALBUM_TYPES:
            return False

        # Collect candidate Apple Music numeric album IDs (only for non-track links)
        candidate_ids = []
        if not is_single_track:
            url_id = _extract_apple_id_from_url(url)
            if url_id:
                candidate_ids.append(url_id)
            if album_id_payload and album_id_payload not in candidate_ids:
                candidate_ids.append(album_id_payload)

        artist_cands = _expand_localized_artist_candidates([
            artist_field, album_artist_field, raw_artist_field, raw_album_artist_field
        ])
        artist_keys = {k for k in (_normalize_upload_check_key(c) for c in artist_cands) if k}
        album_key = _normalize_upload_check_key(album_raw)
        title_key = _normalize_upload_check_key(title_raw)

        # Nothing useful to match on → skip detection
        if not song_id and not candidate_ids and not (artist_keys and album_key):
            return False

        db_path = None
        for p in _bot_db_paths():
            if p.is_file():
                db_path = p
                break
        if db_path is None:
            return False

        conn = _open_bot_db_ro(db_path)
        if conn is None:
            return False

        cols = {row[1] for row in conn.execute("PRAGMA table_info(task_runs)").fetchall()}
        if 'status' not in cols:
            return False

        has_rowid = True
        try:
            conn.execute("SELECT rowid FROM task_runs LIMIT 0")
        except sqlite3.Error:
            has_rowid = False

        has_song_id = 'song_id' in cols
        has_source_url = 'source_url' in cols
        has_source_type = 'source_type' in cols
        has_request_id = 'request_id' in cols
        has_album = 'album' in cols

        norm_cache = {}
        def _norm_cached(value):
            s = _safe_check_str(value)
            if not s:
                return ''
            cached = norm_cache.get(s)
            if cached is None:
                cached = _normalize_upload_check_key(s)
                if len(norm_cache) < 20000:
                    norm_cache[s] = cached
            return cached

        incomplete_cache = {}
        def _is_incomplete_cached(row):
            if not has_request_id:
                return False
            req_id = _safe_check_str(row['request_id'])
            if not req_id:
                return False
            row_url = _safe_check_str(row['source_url']) if has_source_url else ''
            row_album = _safe_check_str(row['album']) if has_album else ''
            is_artist = (has_source_type and _safe_check_str(row['source_type']).lower() == 'artist')
            key = (req_id, row_url, row_album if (is_artist or not row_url) else '')
            cached = incomplete_cache.get(key)
            if cached is None:
                cached = _request_has_incomplete_tracks(conn, row, cols)
                if len(incomplete_cache) < 5000:
                    incomplete_cache[key] = cached
            return cached

        # --- Strategy 0: single-track (song_id) precision ---
        if is_single_track:
            if has_song_id:
                row = conn.execute(
                    "SELECT 1 FROM task_runs "
                    "WHERE song_id=? AND " + _UPLOADED_STATUS_SQL + " LIMIT 1",
                    (song_id,)
                ).fetchone()
                if row:
                    return True

            if has_source_url:
                if len(song_id) <= 1000:
                    esc_sid = _escape_like(song_id)
                    like_patterns = (
                        f'%?i={esc_sid}',
                        f'%?i={esc_sid}&%',
                        f'%?i={esc_sid}#%',
                        f'%&i={esc_sid}',
                        f'%&i={esc_sid}&%',
                        f'%&i={esc_sid}#%',
                        f'%/{esc_sid}',
                        f'%/{esc_sid}/%',
                        f'%/{esc_sid}?%',
                        f'%/{esc_sid}#%',
                        f'%/id{esc_sid}',
                        f'%/id{esc_sid}/%',
                        f'%/id{esc_sid}?%',
                        f'%/id{esc_sid}#%',
                    )
                    where_like = " OR ".join("source_url LIKE ? ESCAPE '\\'" for _ in like_patterns)
                    rows = conn.execute(
                        "SELECT source_url FROM task_runs "
                        "WHERE " + _UPLOADED_STATUS_SQL + f" AND ({where_like}) "
                        + ("ORDER BY rowid DESC " if has_rowid else "") + "LIMIT 50",
                        like_patterns,
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT source_url FROM task_runs "
                        "WHERE " + _UPLOADED_STATUS_SQL + " "
                        "AND (INSTR(source_url, ?) > 0 OR INSTR(source_url, ?) > 0) "
                        + ("ORDER BY rowid DESC " if has_rowid else "") + "LIMIT 50",
                        (f'i={song_id}', f'/{song_id}'),
                    ).fetchall()
                for row in rows:
                    if _extract_song_id_from_url(row['source_url']) == song_id:
                        return True

            # Single-track fallback: require track-level (artist + album + title)
            # so a single uploaded track in an album never blocks other tracks.
            if artist_keys and album_key and title_key and {'artist', 'album', 'title'}.issubset(cols):
                if artist_cands:
                    artist_sql = ' OR '.join('artist = ? COLLATE NOCASE' for _ in artist_cands)
                    fast_row = conn.execute(
                        f"SELECT 1 FROM task_runs WHERE {_UPLOADED_STATUS_SQL} "
                        f"AND title = ? COLLATE NOCASE AND album = ? COLLATE NOCASE "
                        f"AND ({artist_sql}) LIMIT 1",
                        (title_raw, album_raw, *artist_cands),
                    ).fetchone()
                    if fast_row:
                        return True
                cur = conn.execute(
                    "SELECT artist, album, title FROM task_runs "
                    "WHERE " + _UPLOADED_STATUS_SQL + " "
                    "AND artist IS NOT NULL AND artist != '' "
                    "AND album IS NOT NULL AND album != '' "
                    "AND title IS NOT NULL AND title != ''"
                )
                while True:
                    batch = cur.fetchmany(1000)
                    if not batch:
                        break
                    for row in batch:
                        if _norm_cached(row['title']) != title_key:
                            continue
                        if _norm_cached(row['album']) != album_key:
                            continue
                        if _norm_cached(row['artist']) in artist_keys:
                            return True

            return False

        # --- Strategy 1 & 2: album-level match by Apple Music numeric ID ---
        url_no_locale = _strip_url_locale(url)
        meta_cols = [c for c in ('source_url', 'source_type', 'request_id', 'album') if c in cols]
        select_meta = ', '.join(meta_cols) if meta_cols else '1'

        for apple_id in candidate_ids:
            if has_song_id:
                sql_1a = (
                    f"SELECT {select_meta} FROM task_runs "
                    f"WHERE song_id=? AND " + _UPLOADED_STATUS_SQL
                )
                if has_source_type:
                    sql_1a += " AND LOWER(COALESCE(source_type,'')) NOT IN ('song','playlist')"
                if has_rowid:
                    sql_1a += " ORDER BY rowid DESC"
                sql_1a += " LIMIT 20"
                for row in conn.execute(sql_1a, (apple_id,)).fetchall():
                    if _is_track_or_playlist_row(row, has_source_type, has_source_url):
                        continue
                    if not _is_incomplete_cached(row):
                        return True

            if has_source_url:
                order_sql = "ORDER BY rowid DESC " if has_rowid else ""
                if len(apple_id) <= 1000:
                    esc_id = _escape_like(apple_id)
                    like_patterns = (
                        f'%/{esc_id}', f'%/{esc_id}/%', f'%/{esc_id}?%', f'%/{esc_id}#%',
                        f'%/id{esc_id}', f'%/id{esc_id}/%', f'%/id{esc_id}?%', f'%/id{esc_id}#%',
                    )
                    where_like = " OR ".join("source_url LIKE ? ESCAPE '\\'" for _ in like_patterns)
                    rows = conn.execute(
                        f"SELECT {select_meta} FROM task_runs "
                        f"WHERE " + _UPLOADED_STATUS_SQL + f" AND ({where_like}) "
                        + order_sql + "LIMIT 200",
                        like_patterns,
                    ).fetchall()
                else:
                    rows = conn.execute(
                        f"SELECT {select_meta} FROM task_runs "
                        f"WHERE " + _UPLOADED_STATUS_SQL + " AND INSTR(source_url, ?) > 0 "
                        + order_sql + "LIMIT 200",
                        (f'/{apple_id}',),
                    ).fetchall()
                for row in rows:
                    if _is_track_or_playlist_row(row, has_source_type, has_source_url):
                        continue
                    stored_url = _safe_check_str(row['source_url'])
                    stored_id = _extract_apple_id_from_url(stored_url)
                    if stored_id == apple_id or (url_no_locale and _strip_url_locale(stored_url) == url_no_locale):
                        if not _is_incomplete_cached(row):
                            return True

        # --- Strategy 3: normalized artist + album match (album-level rows only) ---
        if artist_keys and album_key and {'artist', 'album'}.issubset(cols):
            where_extra = "AND LOWER(COALESCE(source_type,'')) NOT IN ('song','playlist') " if has_source_type else ""
            strat3_cols = list(dict.fromkeys(['artist', 'album', *meta_cols]))
            strat3_sql = ', '.join(strat3_cols)
            if artist_cands:
                artist_sql = ' OR '.join('artist = ? COLLATE NOCASE' for _ in artist_cands)
                fast_rows = conn.execute(
                    f"SELECT {strat3_sql} FROM task_runs "
                    f"WHERE {_UPLOADED_STATUS_SQL} "
                    f"{where_extra}"
                    f"AND album = ? COLLATE NOCASE AND ({artist_sql})",
                    (album_raw, *artist_cands),
                ).fetchall()
                for row in fast_rows:
                    if _is_track_or_playlist_row(row, has_source_type, has_source_url):
                        continue
                    if not _is_incomplete_cached(row):
                        return True
            cur = conn.execute(
                f"SELECT {strat3_sql} FROM task_runs "
                f"WHERE " + _UPLOADED_STATUS_SQL + " "
                f"AND artist IS NOT NULL AND artist != '' "
                f"AND album IS NOT NULL AND album != '' "
                f"{where_extra}"
            )
            while True:
                batch = cur.fetchmany(1000)
                if not batch:
                    break
                for row in batch:
                    if _is_track_or_playlist_row(row, has_source_type, has_source_url):
                        continue
                    if _norm_cached(row['album']) != album_key:
                        continue
                    if _norm_cached(row['artist']) not in artist_keys:
                        continue
                    if not _is_incomplete_cached(row):
                        return True

        return False
    except Exception:
        # Fail open: detection errors must never block a legitimate download
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def submit_album_download(payload, user=None):
    if not isinstance(payload, dict):
        return {'ok': False, 'error': 'invalid download request'}
    source = _safe_check_str(payload.get('source'))
    url = _safe_check_str(payload.get('url'))
    if source not in {'apple_music', 'qobuz', 'deezer'} or not url.startswith('http'):
        return {'ok': False, 'error': 'invalid download request'}
    if source in {'qobuz', 'deezer'}:
        return {'ok': False, 'error': 'Qobuz/Deezer 下载已关闭，仅支持 Apple Music'}
    if not is_admin_user(user):
        state = maintenance_status()
        if state.get('enabled'):
            return {'ok': False, 'error': state.get('reason') or '服务维护中，普通用户下载入口暂时关闭', 'maintenance': state}
    # FIX-A2: Check local task_runs DB before queuing remotely.
    # Admins explicitly clicking "强制重新下载" (force_download=True) bypass
    # pre-submit dedup, matching bot's force_download behavior in handlers-download.py.
    # Fail-open: errors in detection never block the download.
    if not (is_admin_user(user) and bool(payload.get('force_download'))):
        try:
            already_uploaded = bool(_check_already_uploaded(payload))
        except Exception:
            already_uploaded = False
        if already_uploaded:
            return {'ok': True, 'status': 'already_uploaded', 'already_uploaded': True}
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
        'created_at': int(time.time()),
    }
    if user and user.get('telegram_user_id'):
        job['chat_id'] = int(user.get('telegram_user_id'))
        job['telegram_user_id'] = int(user.get('telegram_user_id'))
        job['requested_by'] = user.get('username')
        job['request_role'] = user.get('role') or 'user'
        if is_admin_user(user):
            job['force_download'] = True
    raw = _ssh_download_json(['dashboard-album-api', 'download', _b64url(json.dumps(job, ensure_ascii=False, separators=(',', ':')))], timeout=60)
    # Normalize the response to add a 'status' field so the frontend can distinguish
    # between a newly-created task and content that was deduplicated (already uploaded).
    # We do NOT change any download/dedup logic here — only the feedback field.
    if raw.get('ok'):
        if not raw.get('status'):
            # Remote may signal dedup via 'already_uploaded', 'enqueued'==False, or absent 'job'.
            already = (
                raw.get('already_uploaded')
                or raw.get('already_in_library')
                or (raw.get('enqueued') is False)
                or (raw.get('queue_result') in ('duplicate', 'already_uploaded', 'skipped'))
            )
            if already:
                raw['status'] = 'already_uploaded'
            elif raw.get('job'):
                raw['status'] = 'queued'
            else:
                # No job created and no explicit dedup flag — treat conservatively as already uploaded.
                raw['status'] = 'already_uploaded'
    if raw.get('ok') and raw.get('status') == 'queued':
        _on_queued = globals().get('_on_download_queued')
        if callable(_on_queued):
            try:
                _on_queued(raw.get('job'), payload, user)
            except Exception:
                pass
    # Optimistic row: let the frontend show the new task the moment the submit
    # returns. Otherwise the task list only learns about it after the next
    # probe cycle (~1 min), because the task_runs row does not exist yet and
    # the fast path depends on the bot DB / queue dir being readable.
    # Built only from the submit payload + job name; never blocks the response.
    if raw.get('ok') and raw.get('status') == 'queued' and raw.get('job'):
        try:
            job_name = str(raw.get('job'))
            pending_src = {
                'state': 'pending',
                'stem': job_name[:-5] if job_name.endswith('.json') else job_name,
                'job': job_name,
                'created_at': job.get('created_at') or int(time.time()),
                'mtime': int(time.time()),
                'song_id': _extract_song_id_from_url(url) or '',
                'title': payload.get('title'),
                'artist': payload.get('artist'),
                'album': payload.get('album'),
                'album_artist': payload.get('album_artist'),
                'storefront': payload.get('storefront'),
                'language': payload.get('language'),
                'requester': (user or {}).get('username') or '',
            }
            raw['pending_task'] = _pending_job_to_task_row(pending_src, int(time.time()))
        except Exception:
            pass
    return raw


def download_job_status(job_name):
    name = (job_name or '').strip()
    if not re.fullmatch(r'[0-9]+-[0-9a-f]{12}\.json', name):
        return {'ok': False, 'error': 'invalid job'}
    root = DOWNLOAD_BASE / 'extras/telegram_bot/dashboard_queue'
    for status in ('pending', 'processing', 'done', 'failed'):
        path = root / status / name
        if path.is_file():
            if status == 'failed':
                try:
                    error = (json.loads(path.read_text()).get('error') or '').strip()
                except Exception:
                    error = ''
                return {'ok': True, 'status': 'failed', 'error': error or '下载未生成任务'}
            return {'ok': True, 'status': status}
    return {'ok': True, 'status': 'unknown'}


def _mark_fast_tasks_watch(seconds=_FAST_TASKS_WATCH_SEC):
    global _fast_tasks_until
    try:
        until = time.time() + max(5.0, float(seconds or _FAST_TASKS_WATCH_SEC))
        if until > _fast_tasks_until:
            _fast_tasks_until = until
    except Exception:
        pass


def _strip_url_storefront_and_locale(url):
    cleaned = _strip_url_locale(url)
    if not cleaned:
        return ''
    try:
        parsed = urlparse(cleaned)
        segs = [s for s in parsed.path.split('/') if s]
        if segs and segs[0].lower() not in _APPLE_RESOURCE_TYPES and len(segs[0]) in (2, 3):
            segs = segs[1:]
        return parsed._replace(path='/' + '/'.join(segs)).geturl()
    except Exception:
        return cleaned


def _record_recent_submission(job_name, payload, user=None):
    if not isinstance(payload, dict):
        return
    now = time.time()
    url = _safe_check_str(payload.get('url'))
    song_id = _extract_song_id_from_url(url) or ''
    apple_id = _extract_apple_id_from_url(url) or ''
    album_id = _safe_check_str(payload.get('album_id'))
    req_user = ''
    if isinstance(user, dict) and user.get('username'):
        req_user = _safe_check_str(user.get('username'))
    entry = {
        'job': _safe_check_str(job_name),
        'url': url,
        'url_key': _strip_url_storefront_and_locale(url),
        'song_id': song_id,
        'apple_id': apple_id,
        'album_id': album_id,
        'title': _safe_check_str(payload.get('title')),
        'artist': _safe_check_str(payload.get('artist')),
        'album': _safe_check_str(payload.get('album')),
        'album_artist': _safe_check_str(payload.get('album_artist')),
        'storefront': _safe_check_str(payload.get('storefront')).upper(),
        'language': _safe_check_str(payload.get('language')),
        'requester': req_user,
        'created_at': int(now),
        'ts': now,
    }
    key = entry['job'] or f"{int(now * 1000)}:{song_id or apple_id or album_id or url}"
    with _recent_submitted_lock:
        cutoff = now - 300.0
        for k in [k for k, v in _recent_submitted_jobs.items() if float(v.get('ts') or 0) < cutoff]:
            _recent_submitted_jobs.pop(k, None)
        _recent_submitted_jobs[key] = entry
        _recent_submitted_jobs.move_to_end(key)
        while len(_recent_submitted_jobs) > 64:
            _recent_submitted_jobs.popitem(last=False)


def _on_download_queued(job_name, payload, user=None):
    _record_recent_submission(job_name, payload, user)
    _mark_fast_tasks_watch(_FAST_TASKS_WATCH_SEC)
    queue_status_refresh(requeue=True)


def _match_recent_submission(song_id='', source_url='', extra_entries=None):
    sid = _safe_check_str(song_id)
    surl = _safe_check_str(source_url)
    url_sid = _extract_song_id_from_url(surl) if surl else ''
    url_aid = _extract_apple_id_from_url(surl) if surl else ''
    url_key = _strip_url_storefront_and_locale(surl) if surl else ''
    now = time.time()
    candidates = []
    if extra_entries:
        candidates.extend(extra_entries)
    with _recent_submitted_lock:
        candidates.extend(reversed(list(_recent_submitted_jobs.values())))
    for item in candidates:
        if float(item.get('ts') or item.get('created_at') or 0) < now - 300.0:
            continue
        item_sid = _safe_check_str(item.get('song_id'))
        item_aid = _safe_check_str(item.get('apple_id'))
        item_albid = _safe_check_str(item.get('album_id'))
        item_ukey = _safe_check_str(item.get('url_key')) or _strip_url_storefront_and_locale(item.get('url'))
        if sid and sid in (item_sid, item_aid, item_albid):
            return item
        if url_sid and url_sid == item_sid:
            return item
        if url_aid and url_aid in (item_aid, item_albid):
            return item
        if url_key and item_ukey and url_key == item_ukey:
            return item
    return None


def _derive_task_source(source_type='', source_url='', task_id='', explicit_source=''):
    exp = _safe_check_str(explicit_source)
    if exp:
        return exp
    hay = ' '.join(p for p in (_safe_check_str(source_type), _safe_check_str(source_url), _safe_check_str(task_id)) if p).lower()
    if 'qobuz' in hay:
        return 'Qobuz'
    return 'Apple Music'


def _lookup_bot_requesters(conn, user_ids):
    out = {}
    clean_ids = []
    for uid in user_ids:
        if uid is None or isinstance(uid, bool):
            continue
        try:
            clean_ids.append(int(uid))
        except Exception:
            pass
    if not clean_ids:
        return out
    uniq_ids = list(dict.fromkeys(clean_ids))
    try:
        tbl = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='users'").fetchone()
        if tbl:
            ucols = {r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
            id_col = 'user_id' if 'user_id' in ucols else ('telegram_user_id' if 'telegram_user_id' in ucols else ('id' if 'id' in ucols else None))
            name_cols = [c for c in ('username', 'full_name', 'first_name') if c in ucols]
            if id_col and name_cols:
                placeholders = ','.join('?' for _ in uniq_ids)
                sel = ', '.join([id_col, *name_cols])
                for r in conn.execute(f"SELECT {sel} FROM users WHERE {id_col} IN ({placeholders})", tuple(uniq_ids)).fetchall():
                    uid_val = r[id_col]
                    uname = _safe_check_str(r['username']) if 'username' in name_cols else ''
                    if uname:
                        out[str(uid_val)] = uname if uname.startswith('@') else f'@{uname}'
                    else:
                        for c in name_cols:
                            val = _safe_check_str(r[c])
                            if val:
                                out[str(uid_val)] = val
                                break
    except Exception:
        pass
    for uid in uniq_ids:
        key = str(uid)
        if key not in out:
            out[key] = f'用户 {key[-4:]}'
    return out


def _read_local_queue_jobs(now=None):
    now = now or time.time()
    queue_root = DOWNLOAD_BASE / 'extras/telegram_bot/dashboard_queue'
    if not queue_root.is_dir():
        return []
    jobs = []
    for state, max_age in (('processing', 180), ('pending', 600)):
        sub = queue_root / state
        if not sub.is_dir():
            continue
        try:
            paths = sorted(sub.glob('*.json'), key=lambda p: p.stat().st_mtime, reverse=True)[:20]
        except Exception:
            continue
        for p in paths:
            try:
                st = p.stat()
                if now - st.st_mtime > max_age:
                    continue
                data = json.loads(p.read_text(encoding='utf-8', errors='replace'))
                if not isinstance(data, dict):
                    continue
                url = _safe_check_str(data.get('url'))
                created_at = int(data.get('created_at') or st.st_mtime or now)
                jobs.append({
                    'state': state,
                    'stem': p.stem,
                    'job': p.name,
                    'mtime': int(st.st_mtime),
                    'created_at': created_at,
                    'ts': float(created_at),
                    'url': url,
                    'url_key': _strip_url_storefront_and_locale(url),
                    'song_id': _extract_song_id_from_url(url) or '',
                    'apple_id': _extract_apple_id_from_url(url) or '',
                    'album_id': _safe_check_str(data.get('album_id')),
                    'title': _safe_check_str(data.get('title')),
                    'artist': _safe_check_str(data.get('artist')),
                    'album': _safe_check_str(data.get('album')),
                    'album_artist': _safe_check_str(data.get('album_artist')),
                    'storefront': _safe_check_str(data.get('storefront')).upper(),
                    'language': _safe_check_str(data.get('language')),
                    'requester': _safe_check_str(data.get('requested_by')),
                })
            except Exception:
                continue
    return jobs


def _job_already_in_task_runs(job, db_rows):
    created_at = int(job.get('created_at') or 0)
    min_ts = max(0, created_at - 10)
    j_sid = job.get('song_id') or ''
    j_aid = job.get('apple_id') or ''
    j_albid = job.get('album_id') or ''
    j_ukey = job.get('url_key') or ''
    j_album_key = _normalize_upload_check_key(job.get('album'))
    j_title_key = _normalize_upload_check_key(job.get('title'))
    j_artist_cands = _expand_localized_artist_candidates([
        job.get('artist'), job.get('album_artist'), job.get('raw_artist'), job.get('raw_album_artist')
    ])
    j_artist_keys = {k for k in (_normalize_upload_check_key(c) for c in j_artist_cands) if k}
    for row in db_rows:
        row_ts = int(row.get('queued_at') or row.get('updated_at') or 0)
        if row_ts < min_ts:
            continue
        r_sid = _safe_check_str(row.get('_raw_song_id') or row.get('song_id'))
        r_url = _safe_check_str(row.get('_raw_source_url') or row.get('source_url'))
        if j_sid and r_sid == j_sid:
            return True
        if j_sid and r_url and _extract_song_id_from_url(r_url) == j_sid:
            return True
        if (j_aid or j_albid) and r_url:
            r_aid = _extract_apple_id_from_url(r_url) or ''
            if r_aid and r_aid in (j_aid, j_albid):
                return True
        if (j_aid or j_albid) and r_sid and r_sid in (j_aid, j_albid):
            return True
        if j_ukey and r_url and _strip_url_storefront_and_locale(r_url) == j_ukey:
            return True
        r_artist_key = _normalize_upload_check_key(row.get('artist'))
        r_album_key = _normalize_upload_check_key(row.get('album'))
        r_title_key = _normalize_upload_check_key(row.get('title'))
        if j_artist_keys and r_artist_key in j_artist_keys:
            if j_album_key and r_album_key == j_album_key:
                return True
            if j_title_key and r_title_key == j_title_key:
                return True
    return False


def _pending_job_to_task_row(job, now_ts):
    is_proc = job.get('state') == 'processing'
    created_at = int(job.get('created_at') or now_ts)
    updated_at = max(created_at, int(job.get('mtime') or created_at))
    is_song = bool(job.get('song_id'))
    artist = job.get('artist') or job.get('album_artist') or ''
    album = job.get('album') or ''
    title = job.get('title') or ''
    row = {
        'task_id': f"queue-{job['stem']}",
        'request_id': f"queue-{job['stem']}",
        'requester': job.get('requester') or '',
        'display_name': None,
        'display_type': None,
        'source_url': '',
        'source_type': 'song' if is_song else 'album',
        'source': 'Apple Music',
        'storefront': job.get('storefront') or 'US',
        'codec': 'alac',
        'language': job.get('language') or 'zh-Hans-CN',
        'instance_alias': 'local',
        'title': title,
        'artist': artist,
        'album': album,
        'status': 'processing' if is_proc else 'queued',
        'status_detail': '正在解析曲目信息 ⏳' if is_proc else '等待队列处理 ⏳',
        'error': '',
        'progress_percent': None,
        'progress_label': '',
        'downloaded_bytes': None,
        'total_bytes': None,
        'queued_at': created_at,
        'finished_at': None,
        'updated_at': updated_at,
        'age_sec': max(0, int(now_ts - updated_at)),
    }
    return _slim_task_row(row)


def _pending_only_tasks(queue_jobs, now_ts=None, recent_limit=50):
    """Tasks payload built only from pending/processing job files.

    Used when the bot DB cannot be read (missing/locked by the bot's frequent
    writes): a newly queued job must still show up within seconds, even
    though no task_runs row exists yet. Returns None when there is no pending
    job, so callers keep their normal stale-cache fallback.
    """
    if not queue_jobs:
        return None
    now_ts = int(now_ts or time.time())
    rows = []
    for job in queue_jobs:
        try:
            rows.append(_pending_job_to_task_row(job, now_ts))
        except Exception:
            continue
    if not rows:
        return None
    return {'available': True, 'active': list(rows), 'recent': rows[:int(recent_limit)], 'failed': [], 'stuck': []}


def _read_tasks_from_bot_db(recent_limit=50, failed_limit=20):
    conn = None
    now_ts = int(time.time())
    try:
        queue_jobs = _read_local_queue_jobs(now_ts)
    except Exception:
        queue_jobs = []
    try:
        db_path = None
        for p in _bot_db_paths():
            if p.is_file():
                db_path = p
                break
        if db_path is None:
            return _pending_only_tasks(queue_jobs, now_ts, recent_limit)
        conn = _open_bot_db_ro(db_path)
        if conn is None:
            return _pending_only_tasks(queue_jobs, now_ts, recent_limit)
        cols = {row[1] for row in conn.execute("PRAGMA table_info(task_runs)").fetchall()}
        if not {'task_id', 'status'}.issubset(cols):
            return _pending_only_tasks(queue_jobs, now_ts, recent_limit)
        has_rowid = True
        try:
            conn.execute("SELECT rowid FROM task_runs LIMIT 0")
        except sqlite3.Error:
            has_rowid = False

        wanted = (
            'task_id', 'request_id', 'song_id', 'user_id', 'source_url', 'source_type',
            'source', 'storefront', 'codec', 'language', 'instance_alias',
            'title', 'artist', 'album', 'status', 'status_detail', 'error',
            'progress_percent', 'progress_label', 'downloaded_bytes', 'total_bytes',
            'queued_at', 'finished_at', 'updated_at', 'requester', 'display_name', 'display_type',
        )
        select_cols = [c for c in wanted if c in cols]
        select_sql = ', '.join(select_cols)
        if 'updated_at' in cols and 'queued_at' in cols:
            ts_expr = 'COALESCE(updated_at, queued_at, 0)'
        elif 'updated_at' in cols:
            ts_expr = 'COALESCE(updated_at, 0)'
        elif 'queued_at' in cols:
            ts_expr = 'COALESCE(queued_at, 0)'
        else:
            ts_expr = '0'
        order_expr = f'{ts_expr} DESC' + (', rowid DESC' if has_rowid else '')

        non_term_raw = conn.execute(
            f"SELECT {select_sql} FROM task_runs "
            "WHERE COALESCE(TRIM(status), '') != '' "
            "AND LOWER(status) NOT IN ('uploaded','completed','done','success','cached','failed','error') "
            f"ORDER BY {order_expr} LIMIT 120"
        ).fetchall()
        recent_raw = conn.execute(
            f"SELECT {select_sql} FROM task_runs ORDER BY {order_expr} LIMIT 80"
        ).fetchall()
        failed_raw = conn.execute(
            f"SELECT {select_sql} FROM task_runs "
            "WHERE LOWER(COALESCE(status, '')) IN ('failed','error') "
            f"ORDER BY {order_expr} LIMIT ?",
            (int(failed_limit),),
        ).fetchall()

        user_ids = []
        if 'user_id' in cols:
            for r in (*non_term_raw, *recent_raw, *failed_raw):
                if r['user_id'] is not None:
                    user_ids.append(r['user_id'])
        requester_map = _lookup_bot_requesters(conn, user_ids)
        # now_ts / queue_jobs were computed at the top so the pending-only
        # fallback below can use them even when the DB read fails.

        def _num_or_none(val, as_int=False):
            if val is None or val == '' or isinstance(val, bool):
                return None
            try:
                return int(val) if as_int else float(val)
            except Exception:
                return None

        def _fmt_row(r):
            d = {k: r[k] for k in select_cols}
            task_id = _safe_check_str(d.get('task_id'))
            request_id = _safe_check_str(d.get('request_id')) or task_id
            raw_song_id = _safe_check_str(d.get('song_id'))
            raw_url = _safe_check_str(d.get('source_url'))
            source_type = _safe_check_str(d.get('source_type'))
            source = _derive_task_source(source_type, raw_url, task_id, d.get('source'))
            title = _safe_check_str(d.get('title'))
            artist = _safe_check_str(d.get('artist'))
            album = _safe_check_str(d.get('album'))
            display_name = _safe_check_str(d.get('display_name')) or None
            display_type = _safe_check_str(d.get('display_type')) or None
            requester = _safe_check_str(d.get('requester'))
            if not requester and d.get('user_id') is not None:
                requester = requester_map.get(str(d.get('user_id')), '')

            if source == 'Apple Music' and not (title or artist or album or display_name):
                matched = _match_recent_submission(song_id=raw_song_id, source_url=raw_url, extra_entries=queue_jobs)
                if matched:
                    title = matched.get('title') or title
                    artist = matched.get('artist') or matched.get('album_artist') or artist
                    album = matched.get('album') or album
                    if not requester and matched.get('requester'):
                        requester = matched.get('requester')

            queued_at = _num_or_none(d.get('queued_at'), as_int=True)
            finished_at = _num_or_none(d.get('finished_at'), as_int=True)
            updated_at = _num_or_none(d.get('updated_at'), as_int=True) or queued_at or finished_at
            eff_ts = updated_at or queued_at or finished_at or now_ts
            age_sec = max(0, int(now_ts - eff_ts))
            status_val = _safe_check_str(d.get('status'))
            item = {
                'task_id': task_id,
                'request_id': request_id,
                'song_id': raw_song_id,
                'requester': requester,
                'display_name': display_name,
                'display_type': display_type,
                'source_url': raw_url if source == 'Qobuz' or not (title or artist or album or display_name) else '',
                'source_type': source_type,
                'source': source,
                'storefront': _safe_check_str(d.get('storefront')).upper(),
                'codec': _safe_check_str(d.get('codec')),
                'language': _safe_check_str(d.get('language')),
                'instance_alias': _safe_check_str(d.get('instance_alias')),
                'title': title,
                'artist': artist,
                'album': album,
                'status': status_val,
                'status_detail': _safe_check_str(d.get('status_detail')),
                'error': _safe_check_str(d.get('error')),
                'progress_percent': _num_or_none(d.get('progress_percent')),
                'progress_label': _safe_check_str(d.get('progress_label')),
                'downloaded_bytes': _num_or_none(d.get('downloaded_bytes'), as_int=True),
                'total_bytes': _num_or_none(d.get('total_bytes'), as_int=True),
                'queued_at': queued_at,
                'finished_at': finished_at,
                'updated_at': updated_at,
                'age_sec': age_sec,
                '_raw_song_id': raw_song_id,
                '_raw_source_url': raw_url,
            }
            return item

        raw_seen_for_match = []
        active = []
        stuck = []
        for r in non_term_raw:
            item = _fmt_row(r)
            raw_seen_for_match.append(item)
            clean = _slim_task_row({k: v for k, v in item.items() if not k.startswith('_raw_')})
            if item['age_sec'] > _STATUS_STUCK_THRESHOLD_SEC:
                if len(stuck) < 20:
                    stuck.append(clean)
            else:
                active.append(clean)

        recent = []
        for r in recent_raw:
            item = _fmt_row(r)
            raw_seen_for_match.append(item)
            st_low = (item.get('status') or '').lower()
            is_non_term = bool(st_low) and st_low not in {'uploaded', 'completed', 'done', 'success', 'cached', 'failed', 'error'}
            if is_non_term and item['age_sec'] > _STATUS_STUCK_THRESHOLD_SEC:
                continue
            recent.append(_slim_task_row({k: v for k, v in item.items() if not k.startswith('_raw_')}))
            if len(recent) >= int(recent_limit):
                break

        failed = []
        for r in failed_raw[:int(failed_limit)]:
            item = _fmt_row(r)
            failed.append(_slim_task_row({k: v for k, v in item.items() if not k.startswith('_raw_')}))

        if queue_jobs:
            pending_rows = []
            for job in queue_jobs:
                if not _job_already_in_task_runs(job, raw_seen_for_match):
                    pending_rows.append(_pending_job_to_task_row(job, now_ts))
            if pending_rows:
                active = pending_rows + active
                recent = (pending_rows + recent)[:int(recent_limit)]

        return {
            'available': True,
            'active': active,
            'recent': recent,
            'failed': failed,
            'stuck': stuck,
        }
    except Exception:
        # DB read failed (locked/missing): still surface pending jobs so a
        # newly queued task is visible within seconds instead of ~1 minute.
        try:
            return _pending_only_tasks(queue_jobs, now_ts, recent_limit)
        except Exception:
            return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _overlay_fast_tasks_on_status(payload):
    if not isinstance(payload, dict):
        return payload
    biz = payload.get('business')
    if not isinstance(biz, dict):
        return payload
    fast_tasks = _read_tasks_from_bot_db()
    if fast_tasks is None:
        return payload
    out = dict(payload)
    biz_copy = dict(biz)
    prev_tasks = dict(biz.get('tasks') or {}) if isinstance(biz.get('tasks'), dict) else {}
    prev_tasks.update(fast_tasks)
    biz_copy['tasks'] = prev_tasks
    out['business'] = biz_copy
    return out


def get_fast_tasks(include_cached_fallback=True):
    tasks = _read_tasks_from_bot_db()
    if tasks is not None:
        return {
            'ok': True,
            'generated_at': int(time.time()),
            'source': 'bot_db',
            'tasks': tasks,
        }
    if include_cached_fallback:
        now = time.time()
        mem = _cache.get('data')
        mem_ts = float(_cache.get('ts') or 0)
        if mem is not None and now - mem_ts >= TTL:
            queue_status_refresh()
        cached = mem or read_status_disk_cache()
        if isinstance(cached, dict) and isinstance((cached.get('business') or {}).get('tasks'), dict):
            return {
                'ok': True,
                'generated_at': cached.get('generated_at') or int(now),
                'source': 'cache',
                'stale': True,
                'tasks': cached['business']['tasks'],
            }
        queue_status_refresh()
    return {
        'ok': False,
        'generated_at': int(time.time()),
        'source': 'unavailable',
        'error': 'task database unavailable',
    }


def _cover_cache_get(key):
    now = time.time()
    with _cover_cache_lock:
        entry = _cover_cache.get(key)
        if not entry:
            return None
        ts, data, ctype, etag = entry
        if now - ts > _COVER_CACHE_TTL:
            _cover_cache.pop(key, None)
            return None
        _cover_cache.move_to_end(key)
        return data, ctype, etag


def _cover_cache_put(key, data, ctype):
    etag = f'"{hashlib.md5(data).hexdigest()[:16]}"'
    with _cover_cache_lock:
        _cover_cache[key] = (time.time(), data, ctype, etag)
        _cover_cache.move_to_end(key)
        while len(_cover_cache) > _COVER_CACHE_MAX:
            _cover_cache.popitem(last=False)
    return etag


def _send_navidrome_cover(handler, cover_art, size='320'):
    cfg = _load_navidrome_config()
    if not cfg.get('enabled', True) or not cover_art:
        handler.send_bytes(b'Not Found', 404, 'text/plain; charset=utf-8')
        return
    cache_key = ('nav', str(cover_art), str(size or '320'))
    cached = _cover_cache_get(cache_key)
    if cached is not None:
        data, ctype, etag = cached
        handler.send_bytes(data, 200, ctype, cache_control='public, max-age=86400', etag=etag)
        return
    try:
        params = _navidrome_params(cfg, {'id': cover_art, 'size': str(size or '320')})
        url = cfg['url'] + '/rest/getCoverArt.view?' + urlencode(params)
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (compatible; amd-dashboard/1.0)'})
        with urllib.request.urlopen(req, timeout=20) as r:
            data = r.read()
            ctype = r.headers.get('content-type') or 'image/jpeg'
        etag = _cover_cache_put(cache_key, data, ctype)
        handler.send_bytes(data, 200, ctype, cache_control='public, max-age=86400', etag=etag)
    except Exception:
        handler.send_bytes(b'Not Found', 404, 'text/plain; charset=utf-8')


def _send_download_cover(handler, path_hint):
    path_hint = (path_hint or '').strip()
    if not path_hint:
        handler.send_bytes(b'Not Found', 404, 'text/plain; charset=utf-8')
        return
    cache_key = ('dl', path_hint)
    cached = _cover_cache_get(cache_key)
    if cached is not None:
        body, ctype, etag = cached
        handler.send_bytes(body, 200, ctype, cache_control='public, max-age=86400', etag=etag)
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
        etag = _cover_cache_put(cache_key, body, ctype)
        handler.send_bytes(body, 200, ctype, cache_control='public, max-age=86400', etag=etag)
    except Exception:
        handler.send_bytes(b'Not Found', 404, 'text/plain; charset=utf-8')

def navidrome_album_detail(album_id):
    cfg = _load_navidrome_config()
    if not cfg.get('enabled', True):
        return {'ok': False, 'configured': False, 'error': cfg.get('error') or 'disabled'}
    album_id = (album_id or '').strip()
    if not album_id:
        return {'ok': False, 'configured': True, 'error': 'album id missing'}
    try:
        data = _navidrome_call(cfg, 'getAlbum', {'id': album_id}).get('album') or {}
        songs = data.get('song') or []
        return {
            'ok': True,
            'type': 'album',
            'generated_at': int(time.time()),
            'album': _normal_album(data),
            'songs': [_normal_song(s) for s in songs],
            'summary': {'songs': len(songs)},
        }
    except Exception as e:
        return {'ok': False, 'configured': True, 'type': 'album', 'generated_at': int(time.time()), 'error': str(e)[:300]}

def _local_business_probe():
    cmd = ['/usr/local/bin/amd-monitor-probe']
    p = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout or f'probe exited {p.returncode}')[-500:])
    return _merge_local_resource_view(json.loads(p.stdout))


def live_status():
    now = time.monotonic()
    with _live_cache_lock:
        if _live_cache['data'] is not None and now - _live_cache['ts'] < LIVE_CACHE_TTL:
            return _live_cache['data']
        monitor = live_local_resources()
        remote = _local_business_probe() if DOWNLOAD_MODE == 'local' else collect_remote_live()
        gen = int(time.time())
        payload = {
            'ok': True,
            'generated_at': gen,
            'monitor': monitor,
            'business': remote,
            'systems': [
                sanitize_public_system(_system_from_live('业务端', remote, 'Apple Music / Qobuz bot'), 0),
                sanitize_public_system(_system_from_live('监控端', {'generated_at': gen, 'host': {'hostname': monitor.get('hostname'), 'uptime': monitor.get('uptime')}, 'resources': monitor}, 'Dashboard / Beszel'), 1),
            ],
        }
        _live_cache.update(ts=time.monotonic(), data=payload)
        return payload


_qobuz_region_cache = {'region': None, 'ts': 0}
_QOBUZ_REGION_TTL = 3600
_UNIFIED_MUSIC_ACCOUNTS = MUSIC_ACCOUNTS_PATH

def _load_unified_music_accounts():
    try:
        import tomllib
        return tomllib.loads(_UNIFIED_MUSIC_ACCOUNTS.read_text(encoding='utf-8'))
    except Exception:
        return {}


def _qobuz_credentials_from_unified_source():
    qobuz = (_load_unified_music_accounts().get('qobuz') or {})
    return {
        'app_id': str(qobuz.get('app_id') or ''),
        'token': str(qobuz.get('user_auth_token') or qobuz.get('auth_token') or ''),
    }


def _get_qobuz_region():
    now = time.time()
    if _qobuz_region_cache['region'] and now - _qobuz_region_cache['ts'] < _QOBUZ_REGION_TTL:
        return _qobuz_region_cache['region']
    try:
        creds = _qobuz_credentials_from_unified_source()
        app_id = creds['app_id']
        token = creds['token']
        headers = {'User-Agent': 'Mozilla/5.0', 'X-App-Id': app_id}
        if token:
            headers['X-User-Auth-Token'] = token
        url = 'https://www.qobuz.com/api.json/0.2/user/get?app_id=' + app_id
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode())
        region = (data.get('country') or data.get('zone') or '').upper()
        if region:
            _qobuz_region_cache['region'] = region
            _qobuz_region_cache['ts'] = now
            return region
    except Exception:
        pass
    return _qobuz_region_cache.get('region') or 'GLOBAL'

def public_account_error(value, limit=160):
    text = str(value or '')
    for word in ('auth_token', 'user_auth_token', 'token', 'password', 'email', 'user_id'):
        text = text.replace(word, 'credential')
        text = text.replace(word.upper(), 'CREDENTIAL')
        text = text.replace(word.title(), 'Credential')
    return text[:limit]


def _mask_secret(value: str, left: int = 6, right: int = 4) -> str:
    text = str(value or '').strip()
    if not text:
        return ''
    if len(text) <= left + right:
        return '已配置'
    return f"{text[:left]}…{text[-right:]}"


def _load_music_accounts() -> dict:
    try:
        import tomllib
        return tomllib.loads(MUSIC_ACCOUNTS_PATH.read_text(encoding='utf-8'))
    except Exception:
        return {}


def _toml_string(value) -> str:
    return json.dumps(str(value or ''), ensure_ascii=False)


def _dump_music_accounts(data: dict) -> str:
    qobuz = data.get('qobuz') or {}
    deezer = data.get('deezer') or {}
    return (
        '[qobuz]\n'
        f"email = {_toml_string(qobuz.get('email'))}\n"
        f"auth_token = {_toml_string(qobuz.get('auth_token'))}\n"
        f"user_auth_token = {_toml_string(qobuz.get('user_auth_token'))}\n"
        f"password = {_toml_string(qobuz.get('password'))}\n"
        f"app_id = {_toml_string(qobuz.get('app_id'))}\n"
        f"secrets = {_toml_string(qobuz.get('secrets'))}\n\n"
        '[deezer]\n'
        f"arl = {_toml_string(deezer.get('arl'))}\n"
    )


def _music_accounts_public_view() -> dict:
    data = _load_music_accounts()
    qobuz = data.get('qobuz') or {}
    deezer = data.get('deezer') or {}
    return {
        'ok': True,
        'qobuz': {
            'email': str(qobuz.get('email') or ''),
            'app_id': str(qobuz.get('app_id') or ''),
            'secrets_masked': _mask_secret(str(qobuz.get('secrets') or ''), 8, 8),
            'auth_token_masked': _mask_secret(str(qobuz.get('auth_token') or qobuz.get('user_auth_token') or ''), 6, 4),
            'has_auth_token': bool(str(qobuz.get('auth_token') or qobuz.get('user_auth_token') or '').strip()),
        },
        'deezer': {
            'arl_masked': _mask_secret(str(deezer.get('arl') or ''), 8, 8),
            'has_arl': bool(str(deezer.get('arl') or '').strip()),
        },
    }


def _sync_music_account_configs() -> dict:
    if str(DOWNLOAD_BASE) not in sys.path:
        sys.path.insert(0, str(DOWNLOAD_BASE))
    from extras.telegram_bot.src.music_account_sync import sync_qobuz_config_from_unified_source, sync_streamrip_deezer_arl_from_unified_source
    qcfg = sync_qobuz_config_from_unified_source()
    dsynced = sync_streamrip_deezer_arl_from_unified_source()
    qsection = 'qobuz' if qcfg.has_section('qobuz') else 'DEFAULT'
    return {
        'synced_qobuz': bool(qcfg.get(qsection, 'app_id', fallback='') and (qcfg.get(qsection, 'auth_token', fallback='') or qcfg.get(qsection, 'user_auth_token', fallback=''))),
        'synced_deezer': bool(dsynced),
    }


def get_music_accounts(user: dict | None) -> dict:
    if not is_admin_user(user):
        return {'ok': False, 'error': 'forbidden'}
    return _music_accounts_public_view()


def _probe_qobuz_credentials() -> dict:
    try:
        creds = _qobuz_credentials_from_unified_source()
        app_id = creds['app_id'].strip()
        token = creds['token'].strip()
        if not app_id or not token:
            return {'ok': False, 'status': '异常', 'detail': 'Qobuz App ID 或 Token 未配置'}
        req = urllib.request.Request(
            'https://www.qobuz.com/api.json/0.2/user/get?' + urllib.parse.urlencode({'app_id': app_id}),
            headers={'User-Agent': 'Mozilla/5.0', 'X-App-Id': app_id, 'X-User-Auth-Token': token},
        )
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = json.loads(resp.read().decode())
        region = (data.get('country') or data.get('zone') or (data.get('user') or {}).get('country') or (data.get('user') or {}).get('zone') or 'GLOBAL').upper()
        _qobuz_region_cache.update(region=region, ts=time.time())
        return {'ok': True, 'status': '可用', 'detail': f'区域 {region}'}
    except Exception as exc:
        return {'ok': False, 'status': '异常', 'detail': public_account_error(exc)}


def _probe_deezer_credentials() -> dict:
    config_path = Path('/root/.config/streamrip/config.toml')
    rip_bin = Path('/opt/deezer-download-venv/bin/rip')
    if not rip_bin.exists():
        return {'ok': False, 'status': '异常', 'detail': 'streamrip 不存在'}
    try:
        probe = subprocess.run(
            [str(rip_bin), '--config-path', str(config_path), 'url', 'https://www.deezer.com/track/2122739'],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=30,
            env=dict(os.environ),
        )
        output = probe.stdout or ''
        auth_failed = 'AuthenticationError' in output or 'MissingCredentialsError' in output
        ok = probe.returncode == 0 and not auth_failed
        return {'ok': ok, 'status': '可用' if ok else '异常', 'detail': 'ARL 登录成功' if ok else public_account_error(output or f'exit {probe.returncode}')}
    except Exception as exc:
        return {'ok': False, 'status': '异常', 'detail': public_account_error(exc)}


def save_music_accounts(payload: dict, user: dict | None) -> dict:
    if not is_admin_user(user):
        return {'ok': False, 'error': 'forbidden'}
    data = _load_music_accounts()
    qobuz = dict(data.get('qobuz') or {})
    deezer = dict(data.get('deezer') or {})
    incoming_qobuz = dict(payload.get('qobuz') or {})
    incoming_deezer = dict(payload.get('deezer') or {})

    qobuz['email'] = str(incoming_qobuz.get('email') or qobuz.get('email') or '').strip()
    qobuz['app_id'] = str(incoming_qobuz.get('app_id') or qobuz.get('app_id') or '').strip()
    if incoming_qobuz.get('replace_auth_token'):
        qobuz['auth_token'] = str(incoming_qobuz.get('auth_token') or '').strip()
        qobuz['user_auth_token'] = ''
    if incoming_qobuz.get('replace_password'):
        qobuz['password'] = str(incoming_qobuz.get('password') or '').strip()
    if incoming_qobuz.get('replace_secrets'):
        qobuz['secrets'] = str(incoming_qobuz.get('secrets') or '').strip()
    if incoming_deezer.get('replace_arl'):
        deezer['arl'] = str(incoming_deezer.get('arl') or '').strip()

    data['qobuz'] = qobuz
    data['deezer'] = deezer
    MUSIC_ACCOUNTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    MUSIC_ACCOUNTS_PATH.write_text(_dump_music_accounts(data), encoding='utf-8')
    os.chmod(MUSIC_ACCOUNTS_PATH, 0o600)
    sync = _sync_music_account_configs()
    validation = {
        'qobuz': _probe_qobuz_credentials(),
        'deezer': _probe_deezer_credentials(),
    }
    return {
        'ok': True,
        'saved': True,
        **sync,
        'validation': validation,
        **_music_accounts_public_view(),
    }


def sanitize_account_health(payload: dict) -> dict:
    """Remove sensitive account identifiers from public health payloads."""
    out = dict(payload or {})
    accounts = dict(out.get('accounts') or {})
    am = dict(accounts.get('apple_music') or {})
    if am:
        items = []
        raw_items = am.get('items') or []
        if not raw_items and am.get('regions'):
            raw_items = [{'region': region, 'ok': bool(am.get('ok')), 'status': am.get('status') or ('可用' if am.get('ok') else '异常'), 'expires_at': am.get('expires_at') or '过期未知'} for region in am.get('regions') or []]
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            region = str(item.get('region') or item.get('label') or '').upper() or '未知区服'
            ok = bool(item.get('ok', am.get('ok')))
            status = item.get('status') or ('可用' if ok else '异常')
            clean = {'region': region, 'label': region, 'ok': ok, 'status': status, 'expires_at': str(item.get('expires_at') or am.get('expires_at') or '过期未知')[:32]}
            if item.get('error'):
                clean['error'] = public_account_error(item.get('error'))
            items.append(clean)
        am = {
            'service': 'Apple Music',
            'ok': bool(am.get('ok')),
            'status': am.get('status') or ('可用' if am.get('ok') else '异常'),
            'mode': am.get('mode') or 'manual',
            'instance': am.get('instance') or 'local',
            'connected': bool(am.get('connected', am.get('ready') or am.get('client_count') is not None)),
            'ready': bool(am.get('ready')),
            'client_count': am.get('client_count'),
            'regions': [item['region'] for item in items],
            'items': items,
            'detail': public_account_error(am.get('detail') or (f"{len(items)} 个区服" if items else 'Apple Music 实例不可用')),
        }
        accounts['apple_music'] = am
    accounts.pop('qobuz', None)
    accounts.pop('deezer', None)
    out['accounts'] = accounts
    return out

def collect_account_health():
    cmd = ['/usr/local/bin/amd-account-health'] if DOWNLOAD_MODE == 'local' else [*_ssh_base_cmd(TARGET, 8), 'amd-account-health']
    p = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=45)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout or f'ssh exited {p.returncode}')[-500:])
    payload = json.loads(p.stdout)
    payload.setdefault('generated_at', int(time.time()))
    accounts = payload.get('accounts') or {}
    if 'ok' not in payload:
        payload['ok'] = bool(accounts) and all(bool(item.get('ok')) for item in accounts.values() if isinstance(item, dict))
    return sanitize_account_health(payload)


def collect_remote_live():
    if DOWNLOAD_MODE == 'local':
        return _local_business_probe()
    cmd = [*_ssh_base_cmd(TARGET, 5), 'live']
    p = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=12)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout or f'ssh exited {p.returncode}')[-500:])
    return json.loads(p.stdout)



def collect_remote():
    if DOWNLOAD_MODE == 'local':
        return _local_business_probe()
    cmd = [*_ssh_base_cmd(TARGET, 8), 'amd-monitor-probe']
    p = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=35)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout or f'ssh exited {p.returncode}')[-500:])
    return json.loads(p.stdout)

def read_account_health_disk_cache():
    if not ACCOUNT_HEALTH_CACHE.exists():
        return None
    try:
        payload = json.loads(ACCOUNT_HEALTH_CACHE.read_text())
        return sanitize_account_health(payload)
    except Exception:
        return None

def store_account_health(payload: dict):
    payload = sanitize_account_health(payload)
    payload.setdefault('generated_at', int(time.time()))
    payload['ok'] = bool(payload.get('ok'))
    _account_health_cache.update(ts=time.time(), data=payload, error=None)
    ACCOUNT_HEALTH_CACHE.parent.mkdir(parents=True, exist_ok=True)
    ACCOUNT_HEALTH_CACHE.write_text(json.dumps(payload, ensure_ascii=False, separators=(',', ':')))
    return payload

def refresh_account_health_once():
    return store_account_health(collect_account_health())

def _account_health_refresh_worker():
    try:
        refresh_account_health_once()
        _account_health_refresh['last_error'] = None
    except Exception as e:
        _account_health_cache['error'] = str(e)
        _account_health_refresh['last_error'] = str(e)[:500]
    finally:
        with _account_health_refresh_lock:
            _account_health_refresh['running'] = False

def queue_account_health_refresh():
    with _account_health_refresh_lock:
        if _account_health_refresh.get('running'):
            return True
        _account_health_refresh['running'] = True
        _account_health_refresh['last_started'] = time.time()
        t = threading.Thread(target=_account_health_refresh_worker, name='account-health-refresh', daemon=True)
        t.start()
        return True

def cached_account_health_response(payload, *, stale=False, refresh_queued=False, collector_error=None, cache_ts=None):
    out = sanitize_account_health(payload or {'ok': False, 'generated_at': int(time.time()), 'accounts': {}})
    out.setdefault('generated_at', int(time.time()))
    if stale:
        out['stale'] = True
        if cache_ts:
            out['cache_age_sec'] = max(0, int(time.time() - cache_ts))
    if refresh_queued:
        out['refresh_queued'] = True
    if collector_error:
        out['collector_error'] = str(collector_error)[:500]
    return out

def get_account_health(force=False):
    now = time.time()
    if force:
        try:
            return refresh_account_health_once()
        except Exception as e:
            fallback = _account_health_cache.get('data') or read_account_health_disk_cache()
            payload = cached_account_health_response(fallback, stale=bool(fallback), collector_error=e)
            payload['ok'] = False
            _account_health_cache.update(ts=now, data=payload, error=str(e))
            return payload

    memory_payload = _account_health_cache.get('data')
    memory_ts = float(_account_health_cache.get('ts') or 0)
    if memory_payload is not None:
        if now - memory_ts < ACCOUNT_HEALTH_TTL:
            return memory_payload
        queued = queue_account_health_refresh()
        return cached_account_health_response(memory_payload, stale=True, refresh_queued=queued, cache_ts=memory_ts)

    disk_payload = read_account_health_disk_cache()
    if disk_payload is not None:
        try:
            disk_ts = ACCOUNT_HEALTH_CACHE.stat().st_mtime
        except Exception:
            disk_ts = 0
        _account_health_cache.update(ts=disk_ts or now, data=disk_payload, error=None)
        queued = queue_account_health_refresh()
        return cached_account_health_response(disk_payload, stale=True, refresh_queued=queued, cache_ts=disk_ts)

    queued = queue_account_health_refresh()
    return cached_account_health_response(
        {'ok': False, 'generated_at': int(now), 'accounts': {}},
        stale=True,
        refresh_queued=queued,
        collector_error='账号状态缓存生成中',
    )

_TERMINAL_SUCCESS_TASKS = {'uploaded', 'completed', 'done', 'success', 'cached'}
_STRIP_TASK_FIELDS = ('progress_source', 'started_at', 'stuck_threshold_sec')
_STRIP_SUCCESS_TASK_FIELDS = ('error', 'progress_label', 'downloaded_bytes', 'total_bytes')
_SPA_ROUTES = {'/', '/login', '/overview', '/tasks', '/discover', '/albums', '/futureecho', '/servers', '/admin'}


def _slim_task_row(row):
    if not isinstance(row, dict):
        return row
    item = dict(row)
    for k in _STRIP_TASK_FIELDS:
        item.pop(k, None)
    status = str(item.get('status') or '').lower()
    if status in _TERMINAL_SUCCESS_TASKS:
        for k in _STRIP_SUCCESS_TASK_FIELDS:
            item.pop(k, None)
    return item


def _slim_status_payload(payload):
    if not isinstance(payload, dict):
        return payload
    out = dict(payload)
    biz = out.get('business')
    if isinstance(biz, dict) and isinstance(biz.get('tasks'), dict) and biz['tasks']:
        biz_copy = dict(biz)
        tasks = dict(biz['tasks'])
        tasks.pop('albums_from_db', None)
        tasks.pop('summary', None)
        if isinstance(tasks.get('active'), list):
            tasks['active'] = [_slim_task_row(r) for r in tasks['active']]
        if isinstance(tasks.get('recent'), list):
            tasks['recent'] = [_slim_task_row(r) for r in tasks['recent'][:50]]
        if isinstance(tasks.get('failed'), list):
            tasks['failed'] = [_slim_task_row(r) for r in tasks['failed'][:20]]
        if isinstance(tasks.get('stuck'), list):
            tasks['stuck'] = [_slim_task_row(r) for r in tasks['stuck']]
        biz_copy['tasks'] = tasks
        out['business'] = biz_copy
    return out


def read_status_disk_cache():
    if not CACHE.exists():
        return None
    try:
        return _slim_status_payload(json.loads(CACHE.read_text()))
    except Exception:
        return None


def _build_status_payload():
    remote = collect_remote()
    return _slim_status_payload({'ok': True, 'generated_at': int(time.time()), 'monitor': local_resources(), 'business': remote, 'beszel': beszel_summary()})


def refresh_status_once():
    now = time.time()
    payload = _build_status_payload()
    _cache.update(ts=now, data=payload, error=None)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(payload, ensure_ascii=False, separators=(',', ':')))
    return payload


def _status_refresh_worker():
    while True:
        try:
            refresh_status_once()
            _status_refresh['last_error'] = None
        except Exception as e:
            _cache['error'] = str(e)
            _status_refresh['last_error'] = str(e)[:500]
        with _status_refresh_lock:
            if _status_refresh.get('requeue'):
                _status_refresh['requeue'] = False
                _status_refresh['last_started'] = time.time()
                continue
            _status_refresh['running'] = False
            break


def queue_status_refresh(requeue=False):
    with _status_refresh_lock:
        if _status_refresh.get('running'):
            if requeue:
                _status_refresh['requeue'] = True
            return True
        _status_refresh['running'] = True
        _status_refresh['requeue'] = False
        _status_refresh['last_started'] = time.time()
        t = threading.Thread(target=_status_refresh_worker, name='status-refresh', daemon=True)
        t.start()
        return True


def cached_status_response(payload, *, stale=False, refresh_queued=False, collector_error=None, cache_ts=None):
    out = dict(payload or {'ok': False, 'generated_at': int(time.time()), 'monitor': local_resources(), 'business': None, 'beszel': beszel_summary()})
    out.setdefault('generated_at', int(time.time()))
    if stale:
        out['stale'] = True
        if cache_ts:
            out['cache_age_sec'] = max(0, int(time.time() - cache_ts))
    if refresh_queued:
        out['refresh_queued'] = True
    if collector_error:
        out['collector_error'] = str(collector_error)[:500]
    return out


def get_status(force=False):
    now = time.time()
    if force:
        try:
            return _overlay_fast_tasks_on_status(refresh_status_once())
        except Exception as e:
            fallback = _cache.get('data') or read_status_disk_cache()
            payload = cached_status_response(fallback, stale=bool(fallback), collector_error=e)
            payload['ok'] = False
            _cache.update(ts=now, data=payload, error=str(e))
            return _overlay_fast_tasks_on_status(payload)

    memory_payload = _cache.get('data')
    memory_ts = float(_cache.get('ts') or 0)
    if memory_payload is not None:
        if now - memory_ts < TTL:
            return _overlay_fast_tasks_on_status(memory_payload)
        queued = queue_status_refresh()
        return _overlay_fast_tasks_on_status(cached_status_response(memory_payload, stale=True, refresh_queued=queued, cache_ts=memory_ts, collector_error=_status_refresh.get('last_error')))

    disk_payload = read_status_disk_cache()
    if disk_payload is not None:
        try:
            disk_ts = CACHE.stat().st_mtime
        except Exception:
            disk_ts = 0
        _cache.update(ts=disk_ts or now, data=disk_payload, error=None)
        queued = queue_status_refresh()
        return _overlay_fast_tasks_on_status(cached_status_response(disk_payload, stale=True, refresh_queued=queued, cache_ts=disk_ts, collector_error=_status_refresh.get('last_error')))

    queued = queue_status_refresh()
    return cached_status_response(
        {'ok': False, 'generated_at': int(now), 'monitor': local_resources(), 'business': None, 'beszel': beszel_summary()},
        stale=True,
        refresh_queued=queued,
        collector_error='任务状态缓存生成中',
    )


def _sse_tasks_sig(tasks):
    if not isinstance(tasks, dict):
        return None
    active = tasks.get('active') or []
    recent = tasks.get('recent') or []
    failed = tasks.get('failed') or []
    stuck = tasks.get('stuck') or []
    return (
        len(active),
        tuple((t.get('task_id'), t.get('status'), t.get('progress_percent'), t.get('updated_at'), t.get('title'), t.get('status_detail')) for t in active[:20] if isinstance(t, dict)),
        len(recent),
        tuple((t.get('task_id'), t.get('status'), t.get('updated_at'), t.get('title')) for t in recent[:5] if isinstance(t, dict)),
        len(failed),
        failed[0].get('task_id') if failed and isinstance(failed[0], dict) else None,
        len(stuck),
    )


def _sse_status_sig(payload):
    if not isinstance(payload, dict):
        return None
    tasks = ((payload.get('business') or {}).get('tasks') or {})
    active = tasks.get('active') or []
    recent = tasks.get('recent') or []
    return (
        payload.get('generated_at'),
        payload.get('ok'),
        payload.get('stale'),
        payload.get('collector_error'),
        len(active),
        tuple((t.get('task_id'), t.get('status'), t.get('progress_percent'), t.get('updated_at'), t.get('title'), t.get('status_detail')) for t in active[:12] if isinstance(t, dict)),
        len(recent),
        recent[0].get('task_id') if recent and isinstance(recent[0], dict) else None,
        recent[0].get('status') if recent and isinstance(recent[0], dict) else None,
        recent[0].get('updated_at') if recent and isinstance(recent[0], dict) else None,
    )


def _sse_account_sig(payload):
    if not isinstance(payload, dict):
        return None
    return (payload.get('generated_at'), payload.get('ok'), payload.get('stale'), payload.get('collector_error'))


def _parse_range_header(header_val, total_size):
    if not header_val or not header_val.startswith('bytes='):
        return None
    spec = header_val[6:].strip()
    if ',' in spec or '-' not in spec:
        return 'invalid'
    start_s, end_s = spec.split('-', 1)
    try:
        if not start_s:
            suffix = int(end_s)
            if suffix <= 0:
                return 'invalid'
            start = max(0, total_size - suffix)
            end = total_size - 1
        else:
            start = int(start_s)
            end = int(end_s) if end_s else total_size - 1
    except ValueError:
        return 'invalid'
    if start < 0 or end < start or start >= total_size:
        return 'invalid'
    return start, min(end, total_size - 1)


def _get_static_cached(file_path, st, ctype):
    key = (str(file_path), st.st_mtime_ns, st.st_size)
    with _static_cache_lock:
        entry = _static_cache.get(key)
        if entry is not None:
            return entry
    raw = file_path.read_bytes()
    gz = gzip.compress(raw, compresslevel=6) if (len(raw) >= 512 and ctype.startswith(_COMPRESSIBLE_PREFIXES)) else None
    entry = (raw, gz)
    with _static_cache_lock:
        if len(_static_cache) > 64:
            _static_cache.clear()
        _static_cache[key] = entry
    return entry


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'AMDDashboard/0.2'

    def log_message(self, fmt, *args):
        print('%s - %s' % (self.address_string(), fmt % args))

    def _accepts_gzip(self):
        return 'gzip' in (self.headers.get('accept-encoding') or '').lower()

    def _etag_matches(self, etag):
        if not etag:
            return False
        inm = (self.headers.get('if-none-match') or '').strip()
        if not inm:
            return False
        if inm == '*':
            return True
        clean = etag.strip()
        return any(part.strip().removeprefix('W/') == clean for part in inm.split(','))

    def send_bytes(self, data, code=200, ctype='application/octet-stream', cache_control=None, etag=None, last_modified=None, gz_data=None, is_head=False):
        if cache_control is None:
            if ctype.startswith('application/json') or ctype.startswith('text/html'):
                cache_control = 'no-store'
            else:
                cache_control = 'public, max-age=60'
        if code == 200 and etag and cache_control != 'no-store' and self._etag_matches(etag):
            self.send_response(304)
            self.send_header('etag', etag)
            if last_modified:
                self.send_header('last-modified', last_modified)
            self.send_header('cache-control', cache_control)
            self.send_header('content-length', '0')
            self.end_headers()
            return
        body = data
        encoded_gzip = False
        compressible = ctype.startswith(_COMPRESSIBLE_PREFIXES)
        if code == 200 and compressible and self._accepts_gzip():
            if gz_data is not None:
                body = gz_data
                encoded_gzip = True
            elif len(data) >= 512:
                body = gzip.compress(data, compresslevel=6)
                encoded_gzip = True
        self.send_response(code)
        self.send_header('content-type', ctype)
        self.send_header('cache-control', cache_control)
        if etag:
            self.send_header('etag', etag)
        if last_modified:
            self.send_header('last-modified', last_modified)
        if compressible:
            self.send_header('vary', 'Accept-Encoding')
        if encoded_gzip:
            self.send_header('content-encoding', 'gzip')
        self.send_header('content-length', str(len(body)))
        self.end_headers()
        if not is_head and body:
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def send_static_file(self, file_path, is_head=False, has_version=False):
        st = file_path.stat()
        ctype = MIMES.get(file_path.suffix.lower(), 'application/octet-stream')
        etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
        last_mod = formatdate(st.st_mtime, usegmt=True)
        is_html = ctype.startswith('text/html')
        is_media = file_path.suffix.lower() in {'.mp4', '.webm', '.jpg', '.jpeg', '.png', '.svg'}
        if is_html:
            cache_control = 'no-store'
        elif has_version or is_media:
            cache_control = 'public, max-age=2592000'
        else:
            cache_control = 'public, max-age=300'

        if not is_html and self._etag_matches(etag):
            self.send_response(304)
            self.send_header('etag', etag)
            self.send_header('last-modified', last_mod)
            self.send_header('cache-control', cache_control)
            self.send_header('content-length', '0')
            self.end_headers()
            return

        total = st.st_size
        range_hdr = self.headers.get('range')
        if range_hdr and total > 0:
            parsed_range = _parse_range_header(range_hdr, total)
            if parsed_range == 'invalid':
                self.send_response(416)
                self.send_header('content-range', f'bytes */{total}')
                self.send_header('content-length', '0')
                self.end_headers()
                return
            if parsed_range is not None:
                start, end = parsed_range
                length = end - start + 1
                self.send_response(206)
                self.send_header('content-type', ctype)
                self.send_header('cache-control', cache_control)
                self.send_header('etag', etag)
                self.send_header('last-modified', last_mod)
                self.send_header('accept-ranges', 'bytes')
                self.send_header('content-range', f'bytes {start}-{end}/{total}')
                self.send_header('content-length', str(length))
                self.end_headers()
                if not is_head:
                    self._stream_file_range(file_path, start, length)
                return

        if ctype.startswith(_COMPRESSIBLE_PREFIXES) and total <= 2 * 1024 * 1024:
            raw, gz = _get_static_cached(file_path, st, ctype)
            self.send_bytes(raw, 200, ctype, cache_control=cache_control, etag=None if is_html else etag, last_modified=last_mod, gz_data=gz, is_head=is_head)
            return

        self.send_response(200)
        self.send_header('content-type', ctype)
        self.send_header('cache-control', cache_control)
        self.send_header('etag', etag)
        self.send_header('last-modified', last_mod)
        self.send_header('accept-ranges', 'bytes')
        self.send_header('content-length', str(total))
        self.end_headers()
        if not is_head and total > 0:
            self._stream_file_range(file_path, 0, total)

    def _stream_file_range(self, file_path, offset, length):
        chunk_size = 65536
        remaining = length
        try:
            with open(file_path, 'rb') as fp:
                if offset:
                    fp.seek(offset)
                while remaining > 0:
                    chunk = fp.read(min(chunk_size, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_json(self, obj, code=200):
        self.send_bytes(json.dumps(obj, ensure_ascii=False, separators=(',', ':')).encode(), code, 'application/json; charset=utf-8')

    def send_sse_event(self, event, data):
        payload = json.dumps(data, ensure_ascii=False, separators=(',', ':'))
        self.wfile.write(f"event: {event}\n".encode())
        for line in payload.splitlines() or ['{}']:
            self.wfile.write(f"data: {line}\n".encode())
        self.wfile.write(b"\n")
        self.wfile.flush()

    def stream_updates(self):
        self.close_connection = True
        self.send_response(200)
        self.send_header('content-type', 'text/event-stream; charset=utf-8')
        self.send_header('cache-control', 'no-store')
        self.send_header('connection', 'close')
        self.end_headers()
        start = time.time()
        next_status = 0.0
        next_tasks = 0.0
        next_live = 0.0
        next_account = 0.0
        next_ping = 0.0
        last_status_sig = None
        last_tasks_sig = None
        last_account_sig = None
        has_active_tasks = False
        while time.time() - start < SSE_MAX_SEC:
            now = time.time()
            try:
                if now >= next_status:
                    status_data = get_status(force=False)
                    tasks_obj = ((status_data.get('business') or {}).get('tasks') or {})
                    active_list = tasks_obj.get('active') or []
                    has_active_tasks = bool(active_list)
                    sig = _sse_status_sig(status_data)
                    if sig != last_status_sig:
                        self.send_sse_event('status', status_data)
                        last_status_sig = sig
                    if last_tasks_sig is None and isinstance(tasks_obj, dict) and tasks_obj:
                        last_tasks_sig = _sse_tasks_sig(tasks_obj)
                    in_fast_window = has_active_tasks or (now < _fast_tasks_until)
                    next_status = now + (SSE_STATUS_SEC if in_fast_window else max(SSE_STATUS_SEC, 10))
                if now >= next_tasks:
                    fast = get_fast_tasks(include_cached_fallback=False)
                    if fast.get('ok'):
                        tsig = _sse_tasks_sig(fast.get('tasks'))
                        has_active_tasks = bool((fast.get('tasks') or {}).get('active'))
                        if tsig != last_tasks_sig:
                            self.send_sse_event('tasks', fast)
                            last_tasks_sig = tsig
                    in_fast_window = has_active_tasks or (now < _fast_tasks_until)
                    next_tasks = now + (SSE_FAST_TASKS_SEC if in_fast_window else 4.0)
                if now >= next_live:
                    self.send_sse_event('live', live_status())
                    next_live = now + (SSE_LIVE_SEC if has_active_tasks else max(SSE_LIVE_SEC, 4))
                if now >= next_account:
                    ah_data = get_account_health(force=False)
                    ah_sig = _sse_account_sig(ah_data)
                    if ah_sig != last_account_sig:
                        self.send_sse_event('account_health', ah_data)
                        last_account_sig = ah_sig
                    next_account = now + SSE_ACCOUNT_HEALTH_SEC
                if now >= next_ping:
                    self.wfile.write(b': ping\n\n')
                    self.wfile.flush()
                    next_ping = now + SSE_PING_SEC
                time.sleep(0.5)
            except (BrokenPipeError, ConnectionResetError):
                break

    def current_user(self):
        cookies = _parse_cookies(self.headers.get('cookie'))
        return _read_session_token(cookies.get(SESSION_COOKIE))

    def require_auth(self):
        if self.current_user():
            return True
        self.send_json({'ok': False, 'error': 'unauthorized'}, 401)
        return False

    def set_session_cookie(self, user):
        now = int(time.time())
        payload = {'username': user.get('username'), 'telegram_user_id': user.get('telegram_user_id'), 'role': user.get('role') or 'user', 'iat': now, 'exp': now + SESSION_TTL}
        token = _sign_session(payload)
        body = json.dumps({'ok': True, 'user': {'username': payload['username'], 'telegram_user_id': payload['telegram_user_id'], 'role': payload['role']}}, ensure_ascii=False, separators=(',', ':')).encode()
        self.send_response(200)
        self.send_header('content-type', 'application/json; charset=utf-8')
        self.send_header('cache-control', 'no-store')
        self.send_header('set-cookie', f'{SESSION_COOKIE}={token}; Path=/; Max-Age={SESSION_TTL}; HttpOnly; SameSite=Lax')
        self.send_header('content-length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def clear_session_cookie(self):
        body = b'{"ok":true}'
        self.send_response(200)
        self.send_header('content-type', 'application/json; charset=utf-8')
        self.send_header('cache-control', 'no-store')
        self.send_header('set-cookie', f'{SESSION_COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax')
        self.send_header('content-length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_HEAD(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        if path in _SPA_ROUTES:
            path = '/index.html'
        if path in ['/api/status', '/api/tasks', '/api/health', '/api/live', '/api/account-health', '/api/stream', '/api/navidrome', '/api/navidrome/artist', '/api/navidrome/album', '/api/futureecho', '/api/futureecho/artist', '/api/futureecho/album', '/api/futureecho/cover', '/api/navidrome/cover', '/api/download-cover', '/api/download-tracks', '/api/album-search', '/api/album-detail', '/api/artist-search', '/api/track-search', '/api/search-suggest', '/api/album-download', '/api/album-download-status', '/api/maintenance', '/api/music-accounts', '/api/login', '/api/logout']:
            ctype = 'application/json; charset=utf-8'
            code = 200
            if path in ['/api/album-download', '/api/maintenance', '/api/login', '/api/logout']:
                self.send_response(code)
                self.send_header('content-type', ctype)
                self.send_header('allow', 'POST, OPTIONS, HEAD')
                self.send_header('content-length', '0')
                self.end_headers()
                return
            if path == '/api/music-accounts':
                self.send_response(code)
                self.send_header('content-type', ctype)
                self.send_header('allow', 'GET, POST, OPTIONS, HEAD')
                self.send_header('content-length', '0')
                self.end_headers()
                return
            self.send_response(code)
            self.send_header('content-type', ctype)
            self.send_header('content-length', '0')
            self.end_headers()
            return
        if path in ['/monitor', '/monitor/', '/beszel', '/beszel/']:
            self.send_response(302)
            self.send_header('Location', BESZEL_URL)
            self.send_header('content-length', '0')
            self.end_headers()
            return
        static_root = STATIC.resolve()
        file = (STATIC / path.lstrip('/')).resolve()
        if not (file == static_root or static_root in file.parents) or not file.exists() or not file.is_file():
            self.send_bytes(b'Not Found', 404, 'text/plain; charset=utf-8', is_head=True)
            return
        self.send_static_file(file, is_head=True, has_version=bool(query.get('v')))

    def do_OPTIONS(self):
        parsed = urlparse(self.path)
        if parsed.path in ['/api/album-download', '/api/maintenance', '/api/login', '/api/logout']:
            self.send_response(204)
            self.send_header('allow', 'POST, OPTIONS, HEAD')
            self.send_header('content-length', '0')
            self.end_headers()
            return
        if parsed.path == '/api/music-accounts':
            self.send_response(204)
            self.send_header('allow', 'GET, POST, OPTIONS, HEAD')
            self.send_header('content-length', '0')
            self.end_headers()
            return
        if parsed.path in ['/api/status', '/api/tasks', '/api/health', '/api/live', '/api/account-health', '/api/stream', '/api/navidrome', '/api/navidrome/artist', '/api/navidrome/album', '/api/futureecho', '/api/futureecho/artist', '/api/futureecho/album', '/api/futureecho/cover', '/api/navidrome/cover', '/api/download-cover', '/api/download-tracks', '/api/album-search', '/api/album-detail', '/api/artist-search', '/api/track-search', '/api/search-suggest']:
            self.send_response(204)
            self.send_header('allow', 'GET, OPTIONS, HEAD')
            self.send_header('content-length', '0')
            self.end_headers()
            return
        self.send_bytes(b'Not Found', 404, 'text/plain; charset=utf-8')

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == '/api/login':
            client_ip = (self.headers.get('x-forwarded-for') or '').split(',')[0].strip() or (self.client_address[0] if self.client_address else 'global')
            if _login_rate_limited(client_ip):
                self.send_json({'ok': False, 'error': '登录尝试过多，请稍后再试'}, 429); return
            try:
                length = int(self.headers.get('content-length') or '0')
                if length <= 0 or length > 20000:
                    self.send_json({'ok': False, 'error': 'invalid body'}, 400); return
                payload = json.loads(self.rfile.read(length).decode())
                result = verify_web_login(payload.get('username', ''), payload.get('password', ''))
                if not result.get('ok'):
                    self.send_json({'ok': False, 'error': result.get('error') or '登录失败'}, 401); return
                self.set_session_cookie(result); return
            except Exception as e:
                self.send_json({'ok': False, 'error': str(e)[:500]}, 502); return
        if parsed.path == '/api/logout':
            self.clear_session_cookie(); return
        if parsed.path == '/api/album-download':
            if not self.require_auth(): return
            try:
                length = int(self.headers.get('content-length') or '0')
                if length <= 0 or length > 20000:
                    self.send_json({'ok': False, 'error': 'invalid body'}, 400); return
                payload = json.loads(self.rfile.read(length).decode())
                self.send_json(submit_album_download(payload, self.current_user())); return
            except Exception as e:
                self.send_json({'ok': False, 'error': str(e)[:500]}, 502); return
        if parsed.path == '/api/maintenance':
            if not self.require_auth(): return
            if not is_admin_user(self.current_user()):
                self.send_json({'ok': False, 'error': 'forbidden'}, 403); return
            try:
                length = int(self.headers.get('content-length') or '0')
                if length <= 0 or length > 20000:
                    self.send_json({'ok': False, 'error': 'invalid body'}, 400); return
                payload = json.loads(self.rfile.read(length).decode())
                self.send_json(set_maintenance_status(payload.get('enabled'), payload.get('reason'), self.current_user())); return
            except Exception as e:
                self.send_json({'ok': False, 'error': str(e)[:500]}, 502); return
        if parsed.path == '/api/music-accounts':
            if not self.require_auth(): return
            if not is_admin_user(self.current_user()):
                self.send_json({'ok': False, 'error': 'forbidden'}, 403); return
            try:
                length = int(self.headers.get('content-length') or '0')
                if length <= 0 or length > 40000:
                    self.send_json({'ok': False, 'error': 'invalid body'}, 400); return
                payload = json.loads(self.rfile.read(length).decode())
                self.send_json(save_music_accounts(payload, self.current_user())); return
            except Exception as e:
                self.send_json({'ok': False, 'error': str(e)[:500]}, 502); return
        self.send_bytes(b'Not Found', 404, 'text/plain; charset=utf-8')

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        force_refresh = (query.get('force') or [''])[0] == '1'
        if path == '/api/me':
            user = self.current_user()
            resp = {'ok': bool(user), 'user': {'username': user.get('username'), 'telegram_user_id': user.get('telegram_user_id'), 'role': user.get('role')} if user else None}
            if user:
                cached_maint = _cached_maintenance_snapshot()
                if cached_maint is not None:
                    resp['maintenance'] = cached_maint
            self.send_json(resp); return
        if path.startswith('/api/') and path not in ['/api/me'] and not self.current_user():
            self.send_json({'ok': False, 'error': 'unauthorized'}, 401); return
        if path == '/api/status':
            self.send_json(get_status(force=force_refresh)); return
        if path == '/api/tasks':
            try:
                self.send_json(get_fast_tasks()); return
            except Exception as e:
                self.send_json({'ok': False, 'generated_at': int(time.time()), 'error': str(e)[:500]}, 502); return
        if path == '/api/stream':
            self.stream_updates(); return
        if path == '/api/live':
            try:
                self.send_json(live_status())
            except BrokenPipeError:
                pass
            except Exception as e:
                try:
                    self.send_json({'ok': False, 'generated_at': int(time.time()), 'error': str(e)[:500]}, 502)
                except BrokenPipeError:
                    pass
            return
        if path == '/api/health':
            data = get_status(); self.send_json({'ok': bool(data.get('ok')), 'generated_at': data.get('generated_at'), 'collector_error': data.get('collector_error')}); return
        if path == '/api/account-health':
            self.send_json(get_account_health(force=force_refresh)); return
        if path == '/api/maintenance':
            try:
                self.send_json(maintenance_status(force=force_refresh)); return
            except Exception as e:
                self.send_json({'ok': False, 'error': str(e)[:500]}, 502); return
        if path == '/api/album-download-status':
            try:
                job = (query.get('job') or [''])[0]
                self.send_json(download_job_status(job)); return
            except Exception as e:
                self.send_json({'ok': False, 'error': str(e)[:500]}, 502); return
        if path == '/api/music-accounts':
            if not is_admin_user(self.current_user()):
                self.send_json({'ok': False, 'error': 'forbidden'}, 403); return
            try:
                self.send_json(get_music_accounts(self.current_user())); return
            except Exception as e:
                self.send_json({'ok': False, 'error': str(e)[:500]}, 502); return
        if path in ['/api/futureecho/cover', '/api/navidrome/cover']:
            qs = dict((k, v[0] if v else '') for k, v in query.items())
            _send_navidrome_cover(self, qs.get('id', ''), qs.get('size', '320')); return
        if path == '/api/download-cover':
            qs = dict((k, v[0] if v else '') for k, v in query.items())
            _send_download_cover(self, qs.get('path', '')); return
        if path == '/api/download-tracks':
            qs = dict((k, v[0] if v else '') for k, v in query.items())
            try:
                self.send_json(download_album_tracks(qs.get('path', ''), qs.get('source', ''))); return
            except Exception as e:
                self.send_json({'ok': False, 'error': str(e)[:500], 'tracks': []}, 502); return
        if path == '/api/library-index-sync':
            try:
                self.send_json(sync_library_index()); return
            except Exception as e:
                self.send_json({'ok': False, 'error': str(e)[:500]}, 502); return
        if path in ['/api/album-search', '/api/album-detail', '/api/artist-search', '/api/track-search', '/api/search-suggest']:
            qs = dict((k, v[0] if v else '') for k, v in query.items())
            try:
                if path == '/api/search-suggest':
                    q = (qs.get('q', '') or '').strip()
                    if len(q) < 1:
                        self.send_json({'ok': True, 'suggestions': []}); return
                    self.send_json(_search_suggest(q, int(qs.get('limit', 5)))); return
                if path == '/api/track-search':
                    self.send_json(local_track_search(qs.get('q', ''), qs.get('limit', 10), qs.get('source', 'apple_music'), qs.get('storefront', 'us'), qs.get('language', 'zh-Hans-CN'))); return
                if path == '/api/artist-search':
                    self.send_json(local_artist_search(qs.get('q', ''), qs.get('limit', 5), qs.get('source', 'apple_music'), qs.get('storefront', 'us'), qs.get('language', 'zh-Hans-CN'))); return
                if path == '/api/album-search':
                    exact = str(qs.get('exact') or '').lower() in {'1', 'true', 'yes', 'on'}
                    self.send_json(album_search(
                        qs.get('q', ''),
                        qs.get('limit', 6),
                        qs.get('source', 'apple_music'),
                        exact,
                        qs.get('storefront', 'us'),
                        qs.get('language', 'zh-Hans-CN'),
                    )); return
                self.send_json(album_detail(qs.get('source', ''), qs.get('id', ''), qs.get('storefront', 'us'))); return
            except Exception as e:
                self.send_json({'ok': False, 'error': str(e)[:500]}, 502); return
        if path in ['/api/navidrome', '/api/navidrome/artist', '/api/navidrome/album', '/api/futureecho', '/api/futureecho/artist', '/api/futureecho/album']:
            qs = dict((k, v[0] if v else '') for k, v in query.items())
            if path in ['/api/navidrome/artist', '/api/futureecho/artist']:
                self.send_json(navidrome_artist_detail(qs.get('id', ''))); return
            if path in ['/api/navidrome/album', '/api/futureecho/album']:
                self.send_json(navidrome_album_detail(qs.get('id', ''))); return
            self.send_json(navidrome_status(force=qs.get('force') == '1', query=qs.get('q', ''))); return
        if path in ['/monitor', '/monitor/', '/beszel', '/beszel/']:
            self.send_response(302); self.send_header('Location', BESZEL_URL); self.send_header('content-length', '0'); self.end_headers(); return
        if path in _SPA_ROUTES:
            path = '/index.html'
        static_root = STATIC.resolve()
        file = (STATIC / path.lstrip('/')).resolve()
        if not (file == static_root or static_root in file.parents) or not file.exists() or not file.is_file():
            self.send_bytes(b'Not Found', 404, 'text/plain; charset=utf-8'); return
        self.send_static_file(file, is_head=False, has_version=bool(query.get('v')))


def _search_suggest(query, limit=5):
    """Fast autocomplete suggestions from Navidrome with short TTL cache."""
    cfg = _load_navidrome_config()
    if not cfg.get('enabled', True):
        return {'ok': True, 'suggestions': []}
    cache_key = (query.strip().lower(), int(limit or 5))
    now = time.time()
    with _suggest_cache_lock:
        entry = _suggest_cache.get(cache_key)
        if entry and now - entry[0] < SUGGEST_CACHE_TTL:
            _suggest_cache.move_to_end(cache_key)
            return entry[1]
    try:
        search = _navidrome_call(cfg, 'search3', {
            'query': query, 'artistCount': limit, 'albumCount': limit, 'songCount': limit
        }).get('searchResult3') or {}
        suggestions = []
        for a in (search.get('artist') or [])[:limit]:
            suggestions.append({'type': 'artist', 'id': a.get('id'), 'name': a.get('name'), 'source': 'navidrome'})
        for a in (search.get('album') or [])[:limit]:
            suggestions.append({'type': 'album', 'id': a.get('id'), 'name': a.get('name'), 'artist': a.get('artist'), 'source': 'navidrome'})
        for s in (search.get('song') or [])[:limit]:
            suggestions.append({'type': 'track', 'id': s.get('id'), 'name': s.get('title'), 'artist': s.get('artist'), 'album': s.get('album'), 'source': 'navidrome'})
        out = {'ok': True, 'suggestions': suggestions}
        with _suggest_cache_lock:
            _suggest_cache[cache_key] = (now, out)
            _suggest_cache.move_to_end(cache_key)
            while len(_suggest_cache) > 200:
                _suggest_cache.popitem(last=False)
        return out
    except Exception:
        return {'ok': True, 'suggestions': []}


class DashboardHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


if __name__ == '__main__':
    print(f'AM/Qobuz Dashboard listening on {LISTEN}:{PORT}, target={TARGET}')
    DashboardHTTPServer((LISTEN, PORT), Handler).serve_forever()

