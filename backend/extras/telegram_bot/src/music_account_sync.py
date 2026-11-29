import configparser
from pathlib import Path

MUSIC_ACCOUNTS_PATH = Path('/opt/applemusicdecrypt/extras/telegram_bot/music_accounts.toml')
QOBUZ_CONFIG_PATH = Path('/opt/amd-dashboard/qobuz.ini')
STREAMRIP_CONFIG_PATH = Path('/root/.config/streamrip/config.toml')


def load_music_accounts() -> dict:
    try:
        import tomllib
        return tomllib.loads(MUSIC_ACCOUNTS_PATH.read_text(encoding='utf-8'))
    except Exception:
        return {}


def sync_qobuz_config_from_unified_source(config_path: Path = QOBUZ_CONFIG_PATH) -> configparser.ConfigParser:
    accounts = load_music_accounts()
    qobuz = accounts.get('qobuz') or {}
    cfg = configparser.ConfigParser(interpolation=None)
    if config_path.exists():
        cfg.read(config_path)
    section = 'qobuz'
    if not cfg.has_section(section):
        cfg.add_section(section)
    for key in ('email', 'auth_token', 'user_auth_token', 'password', 'app_id', 'secrets'):
        value = qobuz.get(key)
        if value is None:
            continue
        cfg.set(section, key, str(value))
    config_path.parent.mkdir(parents=True, exist_ok=True)
    with config_path.open('w', encoding='utf-8') as fh:
        cfg.write(fh)
    return cfg


def sync_streamrip_deezer_arl_from_unified_source(config_path: Path = STREAMRIP_CONFIG_PATH) -> bool:
    accounts = load_music_accounts()
    arl = str((accounts.get('deezer') or {}).get('arl') or '').strip()
    if not arl:
        return False
    lines = config_path.read_text(encoding='utf-8').splitlines() if config_path.exists() else []
    out = []
    in_deezer = False
    inserted = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith('[') and stripped.endswith(']'):
            if in_deezer and not inserted:
                out.append(f'arl = "{arl}"')
                inserted = True
            in_deezer = stripped == '[deezer]'
            out.append(line)
            continue
        if in_deezer and stripped.startswith('arl ='):
            out.append(f'arl = "{arl}"')
            inserted = True
            continue
        out.append(line)
    if not inserted:
        if out and out[-1].strip():
            out.append('')
        out.append('[deezer]')
        out.append(f'arl = "{arl}"')
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text('\n'.join(out).rstrip() + '\n', encoding='utf-8')
    return True
