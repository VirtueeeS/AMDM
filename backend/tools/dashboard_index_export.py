#!/usr/bin/env python3
import json
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from extras.telegram_bot.src.db import DB_PATH
from extras.telegram_bot.src.duplicate_album_guard import _ensure_isrc_index


def main():
    with sqlite3.connect(DB_PATH, timeout=30) as conn:
        conn.row_factory = sqlite3.Row
        _ensure_isrc_index(conn)
        rows = [dict(row) for row in conn.execute('SELECT * FROM library_isrc_index ORDER BY indexed_at DESC').fetchall()]
        meta = conn.execute("SELECT value FROM library_isrc_index_meta WHERE key='refreshed_at'").fetchone()
    generated_at = int(meta[0]) if meta else int(time.time())
    print(json.dumps({'ok': True, 'generatedAt': generated_at, 'rows': rows}, ensure_ascii=False, separators=(',', ':')))


if __name__ == '__main__':
    main()
