import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from extras.telegram_bot.src.db import UserDB


class DownloadQuotaTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.legacy_path = Path(self.tmpdir.name) / 'missing-users.json'
        self.legacy_patch = patch('extras.telegram_bot.src.db.LEGACY_DB_PATH', str(self.legacy_path))
        self.legacy_patch.start()
        self.db = UserDB(path=str(Path(self.tmpdir.name) / 'quota.db'))
        await self.db.load_initial()

    async def asyncTearDown(self):
        self.legacy_patch.stop()
        self.tmpdir.cleanup()

    async def test_try_consume_dl_quota_records_usage_when_within_limits(self):
        now = datetime(2026, 4, 24, 12, 0, tzinfo=ZoneInfo('Asia/Hong_Kong'))

        result = await self.db.try_consume_dl_quota(
            123456,
            daily_limit=5,
            weekly_limit=20,
            now=now,
        )

        self.assertTrue(result['allowed'])
        self.assertEqual(result['reason'], None)
        self.assertEqual(result['daily_count'], 1)
        self.assertEqual(result['weekly_count'], 1)

    async def test_try_consume_dl_quota_blocks_after_daily_limit(self):
        now = datetime(2026, 4, 24, 12, 0, tzinfo=ZoneInfo('Asia/Hong_Kong'))

        for _ in range(5):
            result = await self.db.try_consume_dl_quota(
                123456,
                daily_limit=5,
                weekly_limit=20,
                now=now,
            )
            self.assertTrue(result['allowed'])

        blocked = await self.db.try_consume_dl_quota(
            123456,
            daily_limit=5,
            weekly_limit=20,
            now=now,
        )

        self.assertFalse(blocked['allowed'])
        self.assertEqual(blocked['reason'], 'daily')
        self.assertEqual(blocked['daily_count'], 5)
        self.assertEqual(blocked['weekly_count'], 5)

    async def test_try_consume_dl_quota_blocks_after_weekly_limit(self):
        tz = ZoneInfo('Asia/Hong_Kong')

        for day in range(20, 24):
            current_day = datetime(2026, 4, day, 12, 0, tzinfo=tz)
            for _ in range(5):
                result = await self.db.try_consume_dl_quota(
                    123456,
                    daily_limit=5,
                    weekly_limit=20,
                    now=current_day,
                )
                self.assertTrue(result['allowed'])

        blocked = await self.db.try_consume_dl_quota(
            123456,
            daily_limit=5,
            weekly_limit=20,
            now=datetime(2026, 4, 24, 12, 0, tzinfo=tz),
        )

        self.assertFalse(blocked['allowed'])
        self.assertEqual(blocked['reason'], 'weekly')
        self.assertEqual(blocked['daily_count'], 0)
        self.assertEqual(blocked['weekly_count'], 20)


    async def test_get_dl_quota_status_returns_remaining_counts(self):
        tz = ZoneInfo('Asia/Hong_Kong')
        now = datetime(2026, 4, 24, 12, 0, tzinfo=tz)

        for _ in range(3):
            result = await self.db.try_consume_dl_quota(
                123456,
                daily_limit=5,
                weekly_limit=20,
                now=now,
            )
            self.assertTrue(result['allowed'])

        status = await self.db.get_dl_quota_status(
            123456,
            daily_limit=5,
            weekly_limit=20,
            now=now,
        )

        self.assertEqual(status['daily_count'], 3)
        self.assertEqual(status['weekly_count'], 3)
        self.assertEqual(status['daily_remaining'], 2)
        self.assertEqual(status['weekly_remaining'], 17)

    async def test_get_dl_quota_status_resets_daily_but_keeps_weekly_counts(self):
        tz = ZoneInfo('Asia/Hong_Kong')
        yesterday = datetime(2026, 4, 23, 12, 0, tzinfo=tz)
        today = datetime(2026, 4, 24, 12, 0, tzinfo=tz)

        for _ in range(4):
            result = await self.db.try_consume_dl_quota(
                123456,
                daily_limit=5,
                weekly_limit=20,
                now=yesterday,
            )
            self.assertTrue(result['allowed'])

        status = await self.db.get_dl_quota_status(
            123456,
            daily_limit=5,
            weekly_limit=20,
            now=today,
        )

        self.assertEqual(status['daily_count'], 0)
        self.assertEqual(status['weekly_count'], 4)
        self.assertEqual(status['daily_remaining'], 5)
        self.assertEqual(status['weekly_remaining'], 16)


if __name__ == '__main__':
    unittest.main()
