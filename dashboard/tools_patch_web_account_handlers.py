from pathlib import Path

path = Path('/opt/applemusicdecrypt/extras/telegram_bot/main.py')
text = path.read_text()
if 'CommandHandler("web_register"' not in text:
    marker = '    app.add_handler(CommandHandler("qdl", qdl_handler, block=False))\n'
    insert = marker + '    app.add_handler(CommandHandler("web_register", web_register_handler))\n    app.add_handler(CommandHandler("web_password", web_password_handler))\n    app.add_handler(CommandHandler("web_account", web_account_handler))\n'
    if marker not in text:
        raise SystemExit('qdl handler marker not found')
    text = text.replace(marker, insert, 1)
path.write_text(text)
print('web command handlers registered')
