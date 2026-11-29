import asyncio
import hashlib
import hmac
import secrets
import time
import json
import os
import sqlite3
from datetime import datetime, timedelta
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

CURRENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEGACY_DB_PATH = os.path.join(CURRENT_DIR, "users.json")
DB_PATH = os.path.join(CURRENT_DIR, "bot_database.db")

ACTIVE_TASK_STATUSES = ("queued", "downloading", "decrypting", "waiting_upload", "uploading")
TERMINAL_TASK_STATUSES = ("cached", "uploaded", "done", "failed")
STALE_ACTIVE_TASK_SECONDS = 6 * 60 * 60


class UserDB:
    def __init__(self, path: str = DB_PATH):
        self.path = path
        self.lock = asyncio.Lock()
        self.data: Dict[str, Any] = {"whitelist": [], "blacklist": []}

    @staticmethod
    def _row_to_dict(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
        if row is None:
            return None
        return {key: row[key] for key in row.keys()}

    def _sync_init_db(self):
        with sqlite3.connect(self.path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    settings TEXT
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS lists (
                    user_id INTEGER,
                    list_type TEXT,
                    PRIMARY KEY (user_id, list_type)
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS cache (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    adam_id TEXT,
                    codec TEXT,
                    language TEXT,
                    file_id TEXT,
                    UNIQUE(file_id)
                )
                """
            )
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_cache_adam ON cache(adam_id)")
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS usage_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                )
                """
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_usage_logs_user_action_created ON usage_logs(user_id, action, created_at)"
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS task_runs (
                    task_id TEXT PRIMARY KEY,
                    request_id TEXT NOT NULL,
                    song_id TEXT NOT NULL,
                    user_id INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    source_url TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    storefront TEXT NOT NULL,
                    codec TEXT NOT NULL,
                    language TEXT NOT NULL,
                    instance_alias TEXT NOT NULL,
                    title TEXT,
                    artist TEXT,
                    album TEXT,
                    status TEXT NOT NULL,
                    status_detail TEXT,
                    error TEXT,
                    from_cache INTEGER NOT NULL DEFAULT 0,
                    progress_percent REAL,
                    progress_label TEXT,
                    downloaded_bytes INTEGER,
                    total_bytes INTEGER,
                    progress_source TEXT,
                    queued_at INTEGER NOT NULL,
                    download_started_at INTEGER,
                    decrypt_started_at INTEGER,
                    upload_started_at INTEGER,
                    finished_at INTEGER,
                    updated_at INTEGER NOT NULL
                )
                """
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_task_runs_status_updated ON task_runs(status, updated_at DESC)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_task_runs_request_id ON task_runs(request_id)"
            )
            task_run_columns = {row[1] for row in cursor.execute("PRAGMA table_info(task_runs)").fetchall()}
            for ddl in (
                ("progress_percent", "ALTER TABLE task_runs ADD COLUMN progress_percent REAL"),
                ("progress_label", "ALTER TABLE task_runs ADD COLUMN progress_label TEXT"),
                ("downloaded_bytes", "ALTER TABLE task_runs ADD COLUMN downloaded_bytes INTEGER"),
                ("total_bytes", "ALTER TABLE task_runs ADD COLUMN total_bytes INTEGER"),
                ("progress_source", "ALTER TABLE task_runs ADD COLUMN progress_source TEXT"),
            ):
                if ddl[0] not in task_run_columns:
                    cursor.execute(ddl[1])
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS web_accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    telegram_user_id INTEGER NOT NULL UNIQUE,
                    username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'user',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    last_login_at INTEGER
                )
                """
            )
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_web_accounts_username ON web_accounts(username)")
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS task_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    event TEXT NOT NULL,
                    detail TEXT,
                    created_at INTEGER NOT NULL
                )
                """
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_task_events_task_created ON task_events(task_id, created_at ASC)"
            )
            conn.commit()

            cursor.execute("SELECT user_id, list_type FROM lists")
            rows = cursor.fetchall()
            for uid, ltype in rows:
                if ltype in ("whitelist", "blacklist") and uid not in self.data[ltype]:
                    self.data[ltype].append(uid)

            if os.path.exists(LEGACY_DB_PATH):
                self._sync_migrate_legacy(conn, cursor)

    def _sync_migrate_legacy(self, conn, cursor):
        try:
            with open(LEGACY_DB_PATH, "r", encoding="utf-8") as f:
                legacy_data = json.load(f)

            if "users" in legacy_data:
                for uid, settings in legacy_data["users"].items():
                    cursor.execute(
                        "INSERT OR IGNORE INTO users (user_id, settings) VALUES (?, ?)",
                        (uid, json.dumps(settings)),
                    )

            for ltype in ("whitelist", "blacklist"):
                if ltype in legacy_data:
                    for uid in legacy_data[ltype]:
                        cursor.execute(
                            "INSERT OR IGNORE INTO lists (user_id, list_type) VALUES (?, ?)",
                            (uid, ltype),
                        )
                        if uid not in self.data[ltype]:
                            self.data[ltype].append(uid)

            if "cache" in legacy_data:
                for adam_id, entries in legacy_data["cache"].items():
                    for entry in entries:
                        cursor.execute(
                            """
                            INSERT OR IGNORE INTO cache (adam_id, codec, language, file_id)
                            VALUES (?, ?, ?, ?)
                            """,
                            (adam_id, entry.get("codec"), entry.get("language"), entry.get("file_id")),
                        )

            conn.commit()
            os.rename(LEGACY_DB_PATH, LEGACY_DB_PATH + ".migrated")
            print("Successfully migrated users.json to sqlite.")
        except Exception as e:
            print(f"Failed to migrate legacy db: {e}")

    async def load_initial(self):
        await asyncio.to_thread(self._sync_init_db)

    def _sync_get_settings(self, uid: str) -> Dict[str, Any]:
        with sqlite3.connect(self.path) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT settings FROM users WHERE user_id = ?", (uid,))
            row = cursor.fetchone()
            if row:
                return json.loads(row[0])
            cursor.execute("INSERT INTO users (user_id, settings) VALUES (?, ?)", (uid, "{}"))
            conn.commit()
            return {}

    async def get_user_settings(self, user_id: int) -> Dict[str, Any]:
        return await asyncio.to_thread(self._sync_get_settings, str(user_id))

    def _sync_update_settings(self, uid: str, new_settings: Dict[str, Any]):
        with sqlite3.connect(self.path) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT settings FROM users WHERE user_id = ?", (uid,))
            row = cursor.fetchone()
            settings = json.loads(row[0]) if row else {}
            settings.update(new_settings)
            cursor.execute(
                "INSERT OR REPLACE INTO users (user_id, settings) VALUES (?, ?)",
                (uid, json.dumps(settings)),
            )
            conn.commit()

    async def update_user_settings(self, user_id: int, settings: Dict[str, Any]):
        await asyncio.to_thread(self._sync_update_settings, str(user_id), settings)

    def is_whitelisted(self, user_id: int) -> bool:
        return user_id in self.data["whitelist"]

    def _sync_add_list(self, user_id: int, list_type: str):
        with sqlite3.connect(self.path) as conn:
            cursor = conn.cursor()
            cursor.execute("INSERT OR IGNORE INTO lists (user_id, list_type) VALUES (?, ?)", (user_id, list_type))
            conn.commit()

    async def add_whitelist(self, user_id: int):
        if user_id not in self.data["whitelist"]:
            self.data["whitelist"].append(user_id)
            await asyncio.to_thread(self._sync_add_list, user_id, "whitelist")

    def _sync_remove_list(self, user_id: int, list_type: str):
        with sqlite3.connect(self.path) as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM lists WHERE user_id = ? AND list_type = ?", (user_id, list_type))
            conn.commit()

    async def remove_whitelist(self, user_id: int):
        if user_id in self.data["whitelist"]:
            self.data["whitelist"].remove(user_id)
            await asyncio.to_thread(self._sync_remove_list, user_id, "whitelist")

    def is_blacklisted(self, user_id: int) -> bool:
        return user_id in self.data["blacklist"]

    async def add_blacklist(self, user_id: int):
        if user_id not in self.data["blacklist"]:
            self.data["blacklist"].append(user_id)
            await asyncio.to_thread(self._sync_add_list, user_id, "blacklist")

    async def remove_blacklist(self, user_id: int):
        if user_id in self.data["blacklist"]:
            self.data["blacklist"].remove(user_id)
            await asyncio.to_thread(self._sync_remove_list, user_id, "blacklist")

    def _sync_get_cache(self, adam_id: str, codec: str, language: str, loose: bool) -> Optional[str]:
        with sqlite3.connect(self.path) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT file_id, codec, language FROM cache WHERE adam_id = ?", (adam_id,))
            rows = cursor.fetchall()
            for fid, c, lang in rows:
                if c == codec and (loose or lang == language):
                    return fid
            return None

    async def get_cache(self, adam_id: str, codec: str, language: str, loose: bool) -> Optional[str]:
        return await asyncio.to_thread(self._sync_get_cache, adam_id, codec, language, loose)

    def _sync_set_cache(self, adam_id: str, codec: str, language: str, file_id: str):
        with sqlite3.connect(self.path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT OR IGNORE INTO cache (adam_id, codec, language, file_id)
                VALUES (?, ?, ?, ?)
                """,
                (adam_id, codec, language, file_id),
            )
            conn.commit()

    async def set_cache(self, adam_id: str, codec: str, language: str, file_id: str):
        await asyncio.to_thread(self._sync_set_cache, adam_id, codec, language, file_id)

    def _sync_add_task_event(self, task_id: str, event: str, detail: Optional[str], created_at: int):
        with sqlite3.connect(self.path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO task_events (task_id, event, detail, created_at) VALUES (?, ?, ?, ?)",
                (task_id, event, detail, created_at),
            )
            conn.commit()

    async def add_task_event(
        self,
        task_id: str,
        event: str,
        detail: Optional[str] = None,
        current_ts: Optional[int] = None,
    ):
        current_ts = current_ts if current_ts is not None else int(datetime.now().timestamp())
        async with self.lock:
            await asyncio.to_thread(self._sync_add_task_event, task_id, event, detail, current_ts)

    def _sync_create_task_run(self, payload: Dict[str, Any], current_ts: int):
        finished_at = current_ts if payload["status"] in TERMINAL_TASK_STATUSES else None
        download_started_at = current_ts if payload["status"] == "downloading" else None
        decrypt_started_at = current_ts if payload["status"] == "decrypting" else None
        upload_started_at = current_ts if payload["status"] == "uploading" else None
        with sqlite3.connect(self.path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT OR REPLACE INTO task_runs (
                    task_id, request_id, song_id, user_id, chat_id, message_id,
                    source_url, source_type, storefront, codec, language, instance_alias,
                    title, artist, album, status, status_detail, error, from_cache,
                    progress_percent, progress_label, downloaded_bytes, total_bytes, progress_source,
                    queued_at, download_started_at, decrypt_started_at, upload_started_at,
                    finished_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payload["task_id"], payload["request_id"], payload["song_id"], payload["user_id"], payload["chat_id"], payload["message_id"],
                    payload["source_url"], payload["source_type"], payload["storefront"], payload["codec"], payload["language"], payload["instance_alias"],
                    payload.get("title"), payload.get("artist"), payload.get("album"), payload["status"], payload.get("status_detail"), payload.get("error"), 1 if payload.get("from_cache") else 0,
                    payload.get("progress_percent"), payload.get("progress_label"), payload.get("downloaded_bytes"), payload.get("total_bytes"), payload.get("progress_source"),
                    current_ts, download_started_at, decrypt_started_at, upload_started_at, finished_at, current_ts,
                ),
            )
            cursor.execute(
                "INSERT INTO task_events (task_id, event, detail, created_at) VALUES (?, ?, ?, ?)",
                (payload["task_id"], "created", payload.get("status_detail"), current_ts),
            )
            conn.commit()

    async def create_task_run(
        self,
        task_id: str,
        request_id: str,
        song_id: str,
        user_id: int,
        chat_id: int,
        message_id: int,
        source_url: str,
        source_type: str,
        storefront: str,
        codec: str,
        language: str,
        instance_alias: str,
        title: Optional[str],
        artist: Optional[str],
        album: Optional[str],
        status: str,
        status_detail: Optional[str] = None,
        error: Optional[str] = None,
        from_cache: bool = False,
        progress_percent: Optional[float] = None,
        progress_label: Optional[str] = None,
        downloaded_bytes: Optional[int] = None,
        total_bytes: Optional[int] = None,
        progress_source: Optional[str] = None,
        current_ts: Optional[int] = None,
    ):
        current_ts = current_ts if current_ts is not None else int(datetime.now().timestamp())
        payload = {
            "task_id": task_id,
            "request_id": request_id,
            "song_id": song_id,
            "user_id": user_id,
            "chat_id": chat_id,
            "message_id": message_id,
            "source_url": source_url,
            "source_type": source_type,
            "storefront": storefront,
            "codec": codec,
            "language": language,
            "instance_alias": instance_alias,
            "title": title,
            "artist": artist,
            "album": album,
            "status": status,
            "status_detail": status_detail,
            "error": error,
            "from_cache": from_cache,
            "progress_percent": progress_percent,
            "progress_label": progress_label,
            "downloaded_bytes": downloaded_bytes,
            "total_bytes": total_bytes,
            "progress_source": progress_source,
        }
        async with self.lock:
            await asyncio.to_thread(self._sync_create_task_run, payload, current_ts)

    def _sync_mark_task_status(
        self,
        task_id: str,
        status: str,
        status_detail: Optional[str],
        error: Optional[str],
        title: Optional[str],
        artist: Optional[str],
        album: Optional[str],
        from_cache: Optional[bool],
        instance_alias: Optional[str],
        progress_percent: Optional[float],
        progress_label: Optional[str],
        downloaded_bytes: Optional[int],
        total_bytes: Optional[int],
        progress_source: Optional[str],
        current_ts: int,
    ):
        with sqlite3.connect(self.path) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM task_runs WHERE task_id = ?", (task_id,))
            row = cursor.fetchone()
            if row is None:
                return

            updates = {"status": status, "status_detail": status_detail, "updated_at": current_ts}
            if error is not None:
                updates["error"] = error
            if title is not None:
                updates["title"] = title
            if artist is not None:
                updates["artist"] = artist
            if album is not None:
                updates["album"] = album
            if from_cache is not None:
                updates["from_cache"] = 1 if from_cache else 0
            if instance_alias is not None:
                updates["instance_alias"] = instance_alias
            if progress_percent is not None:
                updates["progress_percent"] = progress_percent
            if progress_label is not None:
                updates["progress_label"] = progress_label
            if downloaded_bytes is not None:
                updates["downloaded_bytes"] = downloaded_bytes
            if total_bytes is not None:
                updates["total_bytes"] = total_bytes
            if progress_source is not None:
                updates["progress_source"] = progress_source

            if status == "downloading" and row["download_started_at"] is None:
                updates["download_started_at"] = current_ts
            if status == "decrypting" and row["decrypt_started_at"] is None:
                updates["decrypt_started_at"] = current_ts
            if status == "uploading" and row["upload_started_at"] is None:
                updates["upload_started_at"] = current_ts
            if status in TERMINAL_TASK_STATUSES and row["finished_at"] is None:
                updates["finished_at"] = current_ts

            set_clause = ", ".join(f"{key} = ?" for key in updates.keys())
            cursor.execute(f"UPDATE task_runs SET {set_clause} WHERE task_id = ?", (*updates.values(), task_id))
            cursor.execute(
                "INSERT INTO task_events (task_id, event, detail, created_at) VALUES (?, ?, ?, ?)",
                (task_id, status, status_detail or error, current_ts),
            )
            conn.commit()

    async def mark_task_status(
        self,
        task_id: str,
        status: str,
        status_detail: Optional[str] = None,
        error: Optional[str] = None,
        title: Optional[str] = None,
        artist: Optional[str] = None,
        album: Optional[str] = None,
        from_cache: Optional[bool] = None,
        instance_alias: Optional[str] = None,
        progress_percent: Optional[float] = None,
        progress_label: Optional[str] = None,
        downloaded_bytes: Optional[int] = None,
        total_bytes: Optional[int] = None,
        progress_source: Optional[str] = None,
        current_ts: Optional[int] = None,
    ):
        current_ts = current_ts if current_ts is not None else int(datetime.now().timestamp())
        async with self.lock:
            await asyncio.to_thread(
                self._sync_mark_task_status,
                task_id,
                status,
                status_detail,
                error,
                title,
                artist,
                album,
                from_cache,
                instance_alias,
                progress_percent,
                progress_label,
                downloaded_bytes,
                total_bytes,
                progress_source,
                current_ts,
            )

    def _sync_get_task_run(self, task_id: str) -> Optional[Dict[str, Any]]:
        with sqlite3.connect(self.path) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM task_runs WHERE task_id = ?", (task_id,))
            return self._row_to_dict(cursor.fetchone())

    async def get_task_run(self, task_id: str) -> Optional[Dict[str, Any]]:
        return await asyncio.to_thread(self._sync_get_task_run, task_id)

    def _sync_get_task_events(self, task_id: str, limit: int) -> list[Dict[str, Any]]:
        with sqlite3.connect(self.path) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, task_id, event, detail, created_at
                FROM task_events
                WHERE task_id = ?
                ORDER BY created_at ASC, id ASC
                LIMIT ?
                """,
                (task_id, limit),
            )
            return [self._row_to_dict(row) for row in cursor.fetchall()]

    async def get_task_events(self, task_id: str, limit: int = 20) -> list[Dict[str, Any]]:
        return await asyncio.to_thread(self._sync_get_task_events, task_id, limit)

    def _sync_expire_stale_active_tasks(self, cursor: sqlite3.Cursor, current_ts: int):
        stale_before = current_ts - STALE_ACTIVE_TASK_SECONDS
        placeholders = ", ".join("?" for _ in ACTIVE_TASK_STATUSES)
        cursor.execute(
            f"""
            SELECT task_id, status
            FROM task_runs
            WHERE status IN ({placeholders}) AND updated_at < ?
            """,
            (*ACTIVE_TASK_STATUSES, stale_before),
        )
        rows = cursor.fetchall()
        for row in rows:
            detail = f"任务状态超时，已从{row['status']}收敛为失败"
            cursor.execute(
                """
                UPDATE task_runs
                SET status = 'failed', status_detail = ?, error = ?, finished_at = ?, updated_at = ?
                WHERE task_id = ?
                """,
                (detail, detail, current_ts, current_ts, row["task_id"]),
            )
            cursor.execute(
                """
                INSERT INTO task_events(task_id, event, detail, created_at)
                VALUES (?, 'failed', ?, ?)
                """,
                (row["task_id"], detail, current_ts),
            )

    def _sync_list_admin_task_runs(self, active_limit: int, recent_limit: int) -> Dict[str, Any]:
        with sqlite3.connect(self.path) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            self._sync_expire_stale_active_tasks(cursor, int(time.time()))
            conn.commit()
            active_placeholders = ", ".join("?" for _ in ACTIVE_TASK_STATUSES)
            terminal_placeholders = ", ".join("?" for _ in TERMINAL_TASK_STATUSES)
            cursor.execute(
                f"""
                SELECT * FROM task_runs
                WHERE status IN ({active_placeholders})
                ORDER BY updated_at DESC, queued_at DESC
                LIMIT ?
                """,
                (*ACTIVE_TASK_STATUSES, active_limit),
            )
            active_rows = [self._row_to_dict(row) for row in cursor.fetchall()]
            cursor.execute(
                f"""
                SELECT * FROM task_runs
                WHERE status IN ({terminal_placeholders})
                ORDER BY updated_at DESC, queued_at DESC
                LIMIT ?
                """,
                (*TERMINAL_TASK_STATUSES, recent_limit),
            )
            recent_rows = [self._row_to_dict(row) for row in cursor.fetchall()]
            return {"active": active_rows, "recent": recent_rows}

    async def list_admin_task_runs(self, active_limit: int = 30, recent_limit: int = 15) -> Dict[str, Any]:
        return await asyncio.to_thread(self._sync_list_admin_task_runs, active_limit, recent_limit)

    def _sync_list_task_runs(self, limit: int = 300) -> list[Dict[str, Any]]:
        with sqlite3.connect(self.path) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            self._sync_expire_stale_active_tasks(cursor, int(time.time()))
            conn.commit()
            cursor.execute("SELECT * FROM task_runs ORDER BY updated_at DESC, queued_at DESC LIMIT ?", (limit,))
            return [self._row_to_dict(row) for row in cursor.fetchall()]

    async def list_task_runs(self, limit: int = 300) -> list[Dict[str, Any]]:
        return await asyncio.to_thread(self._sync_list_task_runs, limit)

    async def get_task_run_detail(self, task_id: str) -> tuple[Optional[Dict[str, Any]], list[Dict[str, Any]]]:
        row = await self.get_task_run(task_id)
        if row is None:
            return None, []
        events = await self.get_task_events(task_id, limit=50)
        return row, events

    def _sync_get_dl_quota_status(
        self,
        uid: str,
        daily_limit: int,
        weekly_limit: int,
        day_start_ts: int,
        week_start_ts: int,
    ) -> Dict[str, Any]:
        with sqlite3.connect(self.path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM usage_logs WHERE user_id = ? AND action = ? AND created_at >= ?",
                (uid, "dl", day_start_ts),
            )
            daily_count = cursor.fetchone()[0]
            cursor.execute(
                "SELECT COUNT(*) FROM usage_logs WHERE user_id = ? AND action = ? AND created_at >= ?",
                (uid, "dl", week_start_ts),
            )
            weekly_count = cursor.fetchone()[0]
            return {
                "daily_count": daily_count,
                "weekly_count": weekly_count,
                "daily_limit": daily_limit,
                "weekly_limit": weekly_limit,
                "daily_remaining": None if daily_limit <= 0 else max(daily_limit - daily_count, 0),
                "weekly_remaining": None if weekly_limit <= 0 else max(weekly_limit - weekly_count, 0),
            }

    async def get_dl_quota_status(
        self,
        user_id: int,
        daily_limit: int,
        weekly_limit: int,
        timezone: str = "Asia/Hong_Kong",
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        tz = ZoneInfo(timezone)
        if now is None:
            current = datetime.now(tz)
        elif now.tzinfo is None:
            current = now.replace(tzinfo=tz)
        else:
            current = now.astimezone(tz)

        day_start = current.replace(hour=0, minute=0, second=0, microsecond=0)
        week_start = day_start - timedelta(days=day_start.weekday())

        async with self.lock:
            return await asyncio.to_thread(
                self._sync_get_dl_quota_status,
                str(user_id),
                daily_limit,
                weekly_limit,
                int(day_start.timestamp()),
                int(week_start.timestamp()),
            )

    def _sync_try_consume_dl_quota(
        self,
        uid: str,
        daily_limit: int,
        weekly_limit: int,
        now_ts: int,
        day_start_ts: int,
        week_start_ts: int,
    ) -> Dict[str, Any]:
        with sqlite3.connect(self.path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM usage_logs WHERE user_id = ? AND action = ? AND created_at >= ?",
                (uid, "dl", day_start_ts),
            )
            daily_count = cursor.fetchone()[0]
            cursor.execute(
                "SELECT COUNT(*) FROM usage_logs WHERE user_id = ? AND action = ? AND created_at >= ?",
                (uid, "dl", week_start_ts),
            )
            weekly_count = cursor.fetchone()[0]

            if daily_limit > 0 and daily_count >= daily_limit:
                return {
                    "allowed": False,
                    "reason": "daily",
                    "daily_count": daily_count,
                    "weekly_count": weekly_count,
                    "daily_limit": daily_limit,
                    "weekly_limit": weekly_limit,
                }

            if weekly_limit > 0 and weekly_count >= weekly_limit:
                return {
                    "allowed": False,
                    "reason": "weekly",
                    "daily_count": daily_count,
                    "weekly_count": weekly_count,
                    "daily_limit": daily_limit,
                    "weekly_limit": weekly_limit,
                }

            cursor.execute(
                "INSERT INTO usage_logs (user_id, action, created_at) VALUES (?, ?, ?)",
                (uid, "dl", now_ts),
            )
            conn.commit()
            return {
                "allowed": True,
                "reason": None,
                "daily_count": daily_count + 1,
                "weekly_count": weekly_count + 1,
                "daily_limit": daily_limit,
                "weekly_limit": weekly_limit,
            }

    async def try_consume_dl_quota(
        self,
        user_id: int,
        daily_limit: int,
        weekly_limit: int,
        timezone: str = "Asia/Hong_Kong",
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        tz = ZoneInfo(timezone)
        if now is None:
            current = datetime.now(tz)
        elif now.tzinfo is None:
            current = now.replace(tzinfo=tz)
        else:
            current = now.astimezone(tz)

        day_start = current.replace(hour=0, minute=0, second=0, microsecond=0)
        week_start = day_start - timedelta(days=day_start.weekday())

        async with self.lock:
            return await asyncio.to_thread(
                self._sync_try_consume_dl_quota,
                str(user_id),
                daily_limit,
                weekly_limit,
                int(current.timestamp()),
                int(day_start.timestamp()),
                int(week_start.timestamp()),
            )


    @staticmethod
    def _hash_web_password(password: str, *, salt: str | None = None) -> str:
        salt = salt or secrets.token_hex(16)
        rounds = 200_000
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), rounds).hex()
        return f"pbkdf2_sha256${rounds}${salt}${digest}"

    @staticmethod
    def _verify_web_password(password: str, encoded: str) -> bool:
        try:
            scheme, rounds, salt, digest = encoded.split("$", 3)
            if scheme != "pbkdf2_sha256":
                return False
            check = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(rounds)).hex()
            return hmac.compare_digest(check, digest)
        except Exception:
            return False

    async def create_or_update_web_account(self, telegram_user_id: int, username: str, password: str, role: str = "user") -> tuple[bool, str]:
        now = int(time.time())
        password_hash = self._hash_web_password(password)
        async with self.lock:
            try:
                with sqlite3.connect(self.path) as conn:
                    conn.row_factory = sqlite3.Row
                    existing = conn.execute("SELECT telegram_user_id FROM web_accounts WHERE username=? AND telegram_user_id<>?", (username, telegram_user_id)).fetchone()
                    if existing:
                        return False, "这个用户名已被其他用户使用。"
                    conn.execute(
                        """
                        INSERT INTO web_accounts (telegram_user_id, username, password_hash, role, enabled, created_at, updated_at)
                        VALUES (?, ?, ?, ?, 1, ?, ?)
                        ON CONFLICT(telegram_user_id) DO UPDATE SET
                            username=excluded.username,
                            password_hash=excluded.password_hash,
                            role=excluded.role,
                            enabled=1,
                            updated_at=excluded.updated_at
                        """,
                        (telegram_user_id, username, password_hash, role or "user", now, now),
                    )
                    conn.commit()
                return True, f"Web 账号已创建/更新：{username}。现在可以在网页用用户名和密码登录。"
            except sqlite3.OperationalError as exc:
                return False, f"Web 账号表尚未初始化，请稍后重试：{exc}"

    async def update_web_password(self, telegram_user_id: int, password: str) -> tuple[bool, str]:
        now = int(time.time())
        password_hash = self._hash_web_password(password)
        async with self.lock:
            with sqlite3.connect(self.path) as conn:
                cur = conn.execute(
                    "UPDATE web_accounts SET password_hash=?, updated_at=? WHERE telegram_user_id=? AND enabled=1",
                    (password_hash, now, telegram_user_id),
                )
                conn.commit()
                if cur.rowcount <= 0:
                    return False, "你还没有启用的 Web 账号。先使用 /sign 用户名 密码。"
        return True, "Web 登录密码已更新。"

    async def get_web_account_by_tg(self, telegram_user_id: int) -> dict | None:
        async with self.lock:
            with sqlite3.connect(self.path) as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute("SELECT telegram_user_id, username, role, enabled, created_at, updated_at, last_login_at FROM web_accounts WHERE telegram_user_id=?", (telegram_user_id,)).fetchone()
                return self._row_to_dict(row)

    def verify_web_account_sync(self, username: str, password: str) -> dict:
        admin_ids = set()
        whitelist_mode = False
        try:
            import tomllib
            config_path = os.path.join(CURRENT_DIR, "config.toml")
            with open(config_path, "rb") as f:
                config = tomllib.load(f)
            system = config.get("system") or {}
            admin_ids = {int(item) for item in system.get("admin_ids") or []}
            whitelist_mode = bool(system.get("whitelist_mode"))
        except Exception:
            pass
        with sqlite3.connect(self.path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM web_accounts WHERE username=?", (username,)).fetchone()
            if not row or not row["enabled"]:
                return {"ok": False, "error": "账号不存在或已禁用"}
            if not self._verify_web_password(password, row["password_hash"]):
                return {"ok": False, "error": "用户名或密码错误"}
            tg_id = int(row["telegram_user_id"])
            if tg_id not in admin_ids:
                blacklisted = conn.execute("SELECT 1 FROM lists WHERE user_id=? AND list_type='blacklist'", (tg_id,)).fetchone()
                if blacklisted:
                    return {"ok": False, "error": "Telegram 用户已被禁用"}
                if whitelist_mode:
                    whitelisted = conn.execute("SELECT 1 FROM lists WHERE user_id=? AND list_type='whitelist'", (tg_id,)).fetchone()
                    if not whitelisted:
                        return {"ok": False, "error": "Telegram 用户不在白名单"}
            conn.execute("UPDATE web_accounts SET last_login_at=? WHERE id=?", (int(time.time()), row["id"]))
            conn.commit()
            return {"ok": True, "telegram_user_id": row["telegram_user_id"], "username": row["username"], "role": row["role"]}



user_db = UserDB()
