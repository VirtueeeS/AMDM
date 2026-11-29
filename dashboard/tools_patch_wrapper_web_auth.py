from pathlib import Path

path = Path('/usr/local/bin/dashboard-album-api-wrapper')
text = path.read_text()
if 'def verify_web_auth(' not in text:
    insert = r'''
def verify_web_auth(payload_value):
    payload = json.loads(b64decode(payload_value))
    username = str(payload.get('username') or '').strip()
    password = str(payload.get('password') or '')
    if not username or not password:
        print_json({'ok': False, 'error': '用户名或密码为空'})
        return
    import importlib.util
    import sys as _sys
    root = Path('/opt/applemusicdecrypt')
    if str(root) not in _sys.path:
        _sys.path.insert(0, str(root))
    from extras.telegram_bot.src.db import user_db
    print_json(user_db.verify_web_account_sync(username, password))

'''
    text = text.replace('\ndef main():\n', insert + '\ndef main():\n', 1)
if "if action == 'web-auth'" not in text:
    text = text.replace("    if action == 'download' and len(parts) >= 3:\n        payload = json.loads(b64decode(parts[2]))\n        print_json(fetch_json(API + '/download', payload))\n        return\n", "    if action == 'download' and len(parts) >= 3:\n        payload = json.loads(b64decode(parts[2]))\n        print_json(fetch_json(API + '/download', payload))\n        return\n    if action == 'web-auth' and len(parts) >= 3:\n        verify_web_auth(parts[2])\n        return\n", 1)
path.write_text(text)
print('dashboard wrapper web-auth patched')
