import unittest

from extras.telegram_bot.src.task_monitor import (
    build_task_groups,
    filter_task_groups,
    filter_task_rows,
    format_filtered_task_panel,
    format_task_group_line,
    format_task_panel,
)


def row(**kwargs):
    base = {
        'task_id': 'task-1',
        'request_id': 'req-1',
        'song_id': 'song-1',
        'user_id': 100,
        'chat_id': 200,
        'message_id': 300,
        'source_url': 'https://music.apple.com/cn/album/demo/1',
        'source_type': 'album',
        'storefront': 'CN',
        'codec': 'ALAC',
        'language': 'zh-Hans',
        'instance_alias': 'local',
        'title': 'Song',
        'artist': 'Artist',
        'album': 'Album',
        'status': 'uploaded',
        'status_detail': '已上传 ✅',
        'error': None,
        'from_cache': 0,
        'queued_at': 1777300000,
        'download_started_at': 1777300010,
        'decrypt_started_at': 1777300020,
        'upload_started_at': 1777300030,
        'finished_at': 1777300040,
        'updated_at': 1777300040,
    }
    base.update(kwargs)
    return base


class TaskMonitorTest(unittest.TestCase):
    def test_groups_apple_music_album_rows_by_request_id(self):
        rows = [
            row(task_id='amreq-01', request_id='amreq', title='Track 1', status='uploaded', status_detail='已上传 ✅'),
            row(task_id='amreq-02', request_id='amreq', title='Track 2', status='uploading', status_detail='上传到服务器中 ☁️'),
            row(task_id='amreq-03', request_id='amreq', title='Track 3', status='failed', status_detail='下载失败 ❌', error='Apple API 503'),
        ]

        groups = build_task_groups(rows)

        self.assertEqual(len(groups), 1)
        group = groups[0]
        self.assertEqual(group.kind, 'AM 专辑')
        self.assertEqual(group.group_id, 'amreq')
        self.assertEqual(group.total, 3)
        self.assertEqual(group.counts['uploaded'], 1)
        self.assertEqual(group.counts['uploading'], 1)
        self.assertEqual(group.counts['failed'], 1)
        line = format_task_group_line(group)
        self.assertIn('AM 专辑 amreq', line)
        self.assertIn('Album', line)
        self.assertIn('状态：部分完成', line)
        self.assertIn('进度：成功 1 / 失败 1 / 处理中 1 / 共 3', line)
        self.assertIn('/tasks req amreq', line)

    def test_keeps_qobuz_album_as_album_level_group(self):
        rows = [
            row(
                task_id='qobuz-1',
                request_id='qobuz-1',
                source_type='qobuz_album',
                storefront='QOBUZ',
                codec='FLAC-27',
                title='Qobuz Album',
                artist='Q Artist',
                album='Q Album',
                status='downloading',
                status_detail='Qobuz 自动匹配并下载中 🔎：Q Album',
            )
        ]

        group = build_task_groups(rows)[0]

        self.assertEqual(group.kind, 'Qobuz 专辑')
        self.assertEqual(group.group_id, 'qobuz-1')
        self.assertEqual(group.total, 1)
        line = format_task_group_line(group)
        self.assertIn('Qobuz 专辑 qobuz-1', line)
        self.assertIn('Q Album', line)
        self.assertIn('Qobuz 自动匹配并下载中', line)
        self.assertIn('/tasks qobuz-1', line)

    def test_format_task_panel_uses_grouped_album_summary(self):
        active = [
            row(task_id='amreq-02', request_id='amreq', title='Track 2', status='uploading', status_detail='上传到服务器中 ☁️'),
        ]
        recent = [
            row(task_id='amreq-01', request_id='amreq', title='Track 1', status='uploaded'),
            row(task_id='qobuz-2', request_id='qobuz-2', source_type='qobuz_album', storefront='QOBUZ', codec='FLAC-27', status='uploaded', status_detail='Qobuz 处理完成：成功 10，失败 0'),
        ]

        text = format_task_panel(active, recent, upload_queue_size=2)

        self.assertIn('管理员任务面板', text)
        self.assertIn('上传队列：2', text)
        self.assertIn('【进行中】', text)
        self.assertIn('AM 专辑 amreq', text)
        self.assertIn('进度：成功 1 / 失败 0 / 处理中 1 / 共 2', text)
        self.assertIn('【最近完成/失败】', text)
        self.assertIn('Qobuz 专辑 qobuz-2', text)

    def test_format_filtered_task_panel_renders_matching_groups(self):
        rows = [
            row(task_id='am-1', request_id='amreq', source_type='album', status='failed', error='Apple API 503'),
        ]

        text = format_filtered_task_panel('失败任务', rows)

        self.assertIn('失败任务', text)
        self.assertIn('任务组：1', text)
        self.assertIn('AM 专辑 amreq', text)
        self.assertIn('Apple API 503', text)

    def test_filter_task_rows_supports_am_qobuz_failed_user_request(self):
        rows = [
            row(task_id='am-1', request_id='amreq', source_type='album', status='failed', user_id=1),
            row(task_id='q-1', request_id='q-1', source_type='qobuz_album', storefront='QOBUZ', status='uploaded', user_id=2),
        ]

        self.assertEqual([r['task_id'] for r in filter_task_rows(rows, source='am')], ['am-1'])
        self.assertEqual([r['task_id'] for r in filter_task_rows(rows, source='qobuz')], ['q-1'])
        self.assertEqual([r['task_id'] for r in filter_task_rows(rows, status='failed')], ['am-1'])
        self.assertEqual([r['task_id'] for r in filter_task_rows(rows, user_id='2')], ['q-1'])
        self.assertEqual([r['task_id'] for r in filter_task_rows(rows, request_id='amreq')], ['am-1'])

    def test_filter_task_groups_active_keeps_album_completed_tracks(self):
        groups = build_task_groups([
            row(task_id='amreq-01', request_id='amreq', title='Track 1', status='uploaded'),
            row(task_id='amreq-02', request_id='amreq', title='Track 2', status='uploading'),
            row(task_id='q-1', request_id='q-1', source_type='qobuz_album', storefront='QOBUZ', status='uploaded'),
        ])

        active_groups = filter_task_groups(groups, status='active')

        self.assertEqual(len(active_groups), 1)
        self.assertEqual(active_groups[0].group_id, 'amreq')
        self.assertEqual(active_groups[0].total, 2)
        line = format_task_group_line(active_groups[0])
        self.assertIn('进度：成功 1 / 失败 0 / 处理中 1 / 共 2', line)

    def test_apple_music_and_qobuz_album_lines_share_same_shape(self):
        am_group = build_task_groups([
            row(task_id='amreq-01', request_id='amreq', source_type='album', storefront='CN', codec='alac', album='AM Album', status='uploaded'),
            row(task_id='amreq-02', request_id='amreq', source_type='album', storefront='CN', codec='alac', album='AM Album', status='failed', error='Apple API 503'),
        ])[0]
        qobuz_group = build_task_groups([
            row(task_id='qobuz-1', request_id='qobuz-1', source_type='qobuz_album', storefront='QOBUZ', codec='FLAC-27', album='Q Album', status='done', status_detail='Qobuz 处理完成：成功 1，失败 1'),
        ])[0]

        am_line = format_task_group_line(am_group)
        qobuz_line = format_task_group_line(qobuz_group)

        for text in ('状态：', '进度：成功', '失败', '来源：', '音质：', '用户：', '更新：', '明细：'):
            self.assertIn(text, am_line)
            self.assertIn(text, qobuz_line)
        self.assertIn('来源：AM / CN', am_line)
        self.assertIn('来源：Qobuz / QOBUZ', qobuz_line)
        self.assertIn('进度：成功 1 / 失败 1 / 共 2', am_line)

    def test_qobuz_completed_detail_counts_are_used_for_progress(self):
        group = build_task_groups([
            row(task_id='qobuz-23', request_id='qobuz-23', source_type='qobuz_album', storefront='QOBUZ', codec='FLAC-27', status='uploaded', status_detail='Qobuz 处理完成：成功 23，失败 0'),
        ])[0]

        line = format_task_group_line(group)

        self.assertIn('进度：成功 23 / 失败 0 / 共 23', line)


if __name__ == '__main__':
    unittest.main()
