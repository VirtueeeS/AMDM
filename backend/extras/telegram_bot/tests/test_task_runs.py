import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from extras.telegram_bot.src.db import UserDB


class TaskRunDBTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.legacy_path = Path(self.tmpdir.name) / 'missing-users.json'
        self.legacy_patch = patch('extras.telegram_bot.src.db.LEGACY_DB_PATH', str(self.legacy_path))
        self.legacy_patch.start()
        self.db = UserDB(path=str(Path(self.tmpdir.name) / 'task_runs.db'))
        await self.db.load_initial()

    async def asyncTearDown(self):
        self.legacy_patch.stop()
        self.tmpdir.cleanup()

    async def test_create_and_update_task_run_records_events(self):
        await self.db.create_task_run(
            task_id='req01-01',
            request_id='req01',
            song_id='1678915773',
            user_id=1,
            chat_id=2,
            message_id=3,
            source_url='https://music.apple.com/cn/song/x/1678915773',
            source_type='song',
            storefront='CN',
            codec='alac',
            language='zh-Hans-CN',
            instance_alias='local',
            title='Kawayo',
            artist='Nakiri Ayame',
            album='Kawayo - Single',
            status='queued',
            status_detail='排队中 ⏳',
            current_ts=100,
        )

        await self.db.mark_task_status(
            'req01-01',
            status='downloading',
            status_detail='下载中 ⬇️',
            title='かわ世',
            artist='百鬼あやめ',
            current_ts=120,
        )

        row = await self.db.get_task_run('req01-01')
        events = await self.db.get_task_events('req01-01')

        self.assertEqual(row['status'], 'downloading')
        self.assertEqual(row['title'], 'かわ世')
        self.assertEqual(row['artist'], '百鬼あやめ')
        self.assertEqual(row['queued_at'], 100)
        self.assertEqual(row['download_started_at'], 120)
        self.assertGreaterEqual(len(events), 2)
        self.assertEqual(events[0]['event'], 'created')
        self.assertEqual(events[-1]['event'], 'downloading')

    async def test_list_admin_task_runs_splits_active_and_recent(self):
        await self.db.create_task_run(
            task_id='req01-01', request_id='req01', song_id='1', user_id=1, chat_id=2, message_id=3,
            source_url='u1', source_type='song', storefront='CN', codec='alac', language='zh-Hans-CN',
            instance_alias='local', title='A', artist='AA', album='ALB', status='queued', status_detail='排队中', current_ts=100,
        )
        await self.db.create_task_run(
            task_id='req01-02', request_id='req01', song_id='2', user_id=1, chat_id=2, message_id=3,
            source_url='u2', source_type='song', storefront='JP', codec='alac', language='ja',
            instance_alias='local', title='B', artist='BB', album='ALB', status='failed', status_detail='失败', current_ts=110,
        )
        await self.db.create_task_run(
            task_id='req01-03', request_id='req01', song_id='3', user_id=1, chat_id=2, message_id=3,
            source_url='u3', source_type='song', storefront='JP', codec='alac', language='ja',
            instance_alias='local', title='C', artist='CC', album='ALB', status='done', status_detail='已完成', current_ts=120,
        )

        with patch('extras.telegram_bot.src.db.time.time', return_value=130):
            result = await self.db.list_admin_task_runs(active_limit=10, recent_limit=10)

        self.assertEqual([row['task_id'] for row in result['active']], ['req01-01'])
        self.assertEqual([row['task_id'] for row in result['recent']], ['req01-03', 'req01-02'])


    async def test_list_admin_task_runs_expires_stale_active_rows(self):
        await self.db.create_task_run(
            task_id='req-stale-01', request_id='req-stale', song_id='1', user_id=1, chat_id=2, message_id=3,
            source_url='u1', source_type='song', storefront='CN', codec='alac', language='zh-Hans-CN',
            instance_alias='local', title='A', artist='AA', album='ALB', status='queued', status_detail='排队中', current_ts=100,
        )

        with patch('extras.telegram_bot.src.db.time.time', return_value=100 + 6 * 60 * 60 + 1):
            result = await self.db.list_admin_task_runs(active_limit=10, recent_limit=10)

        self.assertEqual(result['active'], [])
        self.assertEqual(result['recent'][0]['task_id'], 'req-stale-01')
        self.assertEqual(result['recent'][0]['status'], 'failed')
        self.assertIn('任务状态超时', result['recent'][0]['status_detail'])

    async def test_get_task_run_detail_returns_row_and_recent_events(self):
        await self.db.create_task_run(
            task_id='req99-01', request_id='req99', song_id='9', user_id=6, chat_id=7, message_id=8,
            source_url='u9', source_type='song', storefront='JP', codec='alac', language='ja',
            instance_alias='local', title='Title', artist='Artist', album='Album', status='queued', status_detail='排队中', current_ts=200,
        )
        await self.db.mark_task_status('req99-01', status='decrypting', status_detail='解密中', current_ts=230)
        await self.db.mark_task_status('req99-01', status='uploaded', status_detail='已上传', current_ts=260)

        row, events = await self.db.get_task_run_detail('req99-01')

        self.assertEqual(row['task_id'], 'req99-01')
        self.assertEqual(row['status'], 'uploaded')
        self.assertEqual(row['finished_at'], 260)
        self.assertEqual([event['event'] for event in events], ['created', 'decrypting', 'uploaded'])


if __name__ == '__main__':
    unittest.main()
