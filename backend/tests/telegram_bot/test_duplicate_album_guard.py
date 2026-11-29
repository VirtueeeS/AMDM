import asyncio
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from extras.telegram_bot.src.duplicate_album_guard import find_duplicate_candidate, find_duplicate_track_candidate

NOW_TS = 1_700_000_000
WINDOW_SEC = 43_200


def create_full_task_runs_db(db_path: Path, rows: list[tuple[str, str, str, str, str, str, str, str, int]]) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.execute('''CREATE TABLE task_runs (
            task_id TEXT PRIMARY KEY,
            song_id TEXT,
            codec TEXT,
            storefront TEXT,
            artist TEXT,
            album TEXT,
            title TEXT,
            status TEXT,
            updated_at INTEGER
        )''')
        conn.executemany('''INSERT INTO task_runs(task_id, song_id, codec, storefront, artist, album, title, status, updated_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)''', rows)
        conn.commit()
    finally:
        conn.close()


def create_task_runs_db(db_path: Path, row: tuple[str, str, str, str, str, str, str, str, int]) -> None:
    create_full_task_runs_db(db_path, [row])


def patch_duplicate_window():
    return patch('extras.telegram_bot.src.duplicate_album_guard.time.time', return_value=NOW_TS)


def patch_duplicate_settings():
    return patch('extras.telegram_bot.src.duplicate_album_guard.RECENT_TASK_DUPLICATE_WINDOW_SEC', WINDOW_SEC)


class DuplicateTrackCandidateTests(unittest.TestCase):


    def test_track_candidate_does_not_fallback_to_album_match(self):
        with tempfile.TemporaryDirectory() as tmpdir, patch('extras.telegram_bot.src.duplicate_album_guard.DB_PATH', str(Path(tmpdir) / 'tasks.db')):
            db_path = Path(tmpdir) / 'tasks.db'
            create_task_runs_db(db_path, ('old-album', 'existing-track', 'alac', 'JP', 'Artist', 'Album', 'Existing', 'uploaded', 100))

            album_match = asyncio.run(find_duplicate_candidate('Artist', 'Album', [], None, source='apple_music', source_album_id=None))
            track_match = asyncio.run(find_duplicate_track_candidate({
                'id': 'missing-track',
                'source': 'apple_music',
                'artist': 'Artist',
                'album': 'Album',
                'title': 'Missing',
                'codec': 'alac',
            }))

            self.assertIsNone(album_match)
            self.assertIsNone(track_match)

    def test_album_candidate_does_not_match_task_history_without_library_evidence(self):
        with tempfile.TemporaryDirectory() as tmpdir, patch('extras.telegram_bot.src.duplicate_album_guard.DB_PATH', str(Path(tmpdir) / 'tasks.db')):
            db_path = Path(tmpdir) / 'tasks.db'
            create_task_runs_db(db_path, ('old-album', 'existing-track', 'alac', 'JP', 'Artist', 'Album', 'Existing', 'uploaded', 100))

            album_match = asyncio.run(find_duplicate_candidate('Artist', 'Album', [], None, source='apple_music', source_album_id=None))

            self.assertIsNone(album_match)

    def test_track_candidate_does_not_match_completed_same_codec_task_without_library_evidence(self):
        with tempfile.TemporaryDirectory() as tmpdir, patch('extras.telegram_bot.src.duplicate_album_guard.DB_PATH', str(Path(tmpdir) / 'tasks.db')):
            db_path = Path(tmpdir) / 'tasks.db'
            create_task_runs_db(db_path, ('done-track', 'same-track', 'alac', 'JP', 'Artist', 'Album', 'Existing', 'uploaded', 100))

            track_match = asyncio.run(find_duplicate_track_candidate({
                'id': 'same-track',
                'source': 'apple_music',
                'artist': 'Artist',
                'album': 'Album',
                'title': 'Existing',
                'codec': 'alac',
            }))

            self.assertIsNone(track_match)

    def test_track_candidate_ignores_completed_task_even_when_codec_differs(self):
        with tempfile.TemporaryDirectory() as tmpdir, patch('extras.telegram_bot.src.duplicate_album_guard.DB_PATH', str(Path(tmpdir) / 'tasks.db')):
            db_path = Path(tmpdir) / 'tasks.db'
            create_task_runs_db(db_path, ('aac-track', 'same-track', 'aac', 'JP', 'Artist', 'Album', 'Existing', 'uploaded', 100))

            track_match = asyncio.run(find_duplicate_track_candidate({
                'id': 'same-track',
                'source': 'apple_music',
                'artist': 'Artist',
                'album': 'Album',
                'title': 'Existing',
                'codec': 'alac',
            }))

            self.assertIsNone(track_match)

    def test_track_candidate_matches_recent_uploaded_task_within_window(self):
        with tempfile.TemporaryDirectory() as tmpdir, \
             patch('extras.telegram_bot.src.duplicate_album_guard.DB_PATH', str(Path(tmpdir) / 'tasks.db')), \
             patch_duplicate_window(), \
             patch_duplicate_settings():
            db_path = Path(tmpdir) / 'tasks.db'
            create_task_runs_db(db_path, ('recent-track', 'same-track', 'alac', 'JP', 'Artist', 'Album', 'Existing', 'uploaded', NOW_TS - 60))

            track_match = asyncio.run(find_duplicate_track_candidate({
                'id': 'same-track',
                'source': 'apple_music',
                'artist': 'Artist',
                'album': 'Album',
                'title': 'Existing',
                'codec': 'alac',
            }))

            self.assertIsNotNone(track_match)
            self.assertEqual(track_match.match, 'recent_task')
            self.assertEqual(track_match.source, '近期任务')

    def test_track_candidate_ignores_old_uploaded_task_outside_window(self):
        with tempfile.TemporaryDirectory() as tmpdir, \
             patch('extras.telegram_bot.src.duplicate_album_guard.DB_PATH', str(Path(tmpdir) / 'tasks.db')), \
             patch_duplicate_window(), \
             patch_duplicate_settings():
            db_path = Path(tmpdir) / 'tasks.db'
            create_task_runs_db(db_path, ('old-track', 'same-track', 'alac', 'JP', 'Artist', 'Album', 'Existing', 'uploaded', NOW_TS - WINDOW_SEC - 1))

            track_match = asyncio.run(find_duplicate_track_candidate({
                'id': 'same-track',
                'source': 'apple_music',
                'artist': 'Artist',
                'album': 'Album',
                'title': 'Existing',
                'codec': 'alac',
            }))

            self.assertIsNone(track_match)

    def test_track_candidate_matches_recent_active_task_within_window(self):
        with tempfile.TemporaryDirectory() as tmpdir, \
             patch('extras.telegram_bot.src.duplicate_album_guard.DB_PATH', str(Path(tmpdir) / 'tasks.db')), \
             patch_duplicate_window(), \
             patch_duplicate_settings():
            db_path = Path(tmpdir) / 'tasks.db'
            create_task_runs_db(db_path, ('active-track', 'same-track', 'alac', 'JP', 'Artist', 'Album', 'Existing', 'downloading', NOW_TS - 10))

            track_match = asyncio.run(find_duplicate_track_candidate({
                'id': 'same-track',
                'source': 'apple_music',
                'artist': 'Artist',
                'album': 'Album',
                'title': 'Existing',
                'codec': 'alac',
            }))

            self.assertIsNotNone(track_match)
            self.assertEqual(track_match.match, 'recent_task')


if __name__ == '__main__':
    unittest.main()
