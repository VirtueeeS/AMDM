import importlib.util
import json
import tempfile
import time
import unittest
from unittest.mock import patch
from pathlib import Path

spec = importlib.util.spec_from_file_location('dashboard_app', '/opt/amd-dashboard/app.py')
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


class AccountHealthTest(unittest.TestCase):
    def setUp(self):
        app._account_health_cache.update(ts=0, data=None, error=None)
        if hasattr(app, '_account_health_refresh'):
            app._account_health_refresh.update(running=False, last_error=None)

    def test_collect_account_health_uses_ssh_probe(self):
        remote = {
            'generated_at': 1777550000,
            'accounts': {
                'apple_music': {
                    'ok': True,
                    'status': '可用',
                    'regions': ['CN', 'US'],
                    'items': [
                        {'region': 'CN', 'ok': True, 'status': '可用', 'expires_at': '2026-12-01'},
                        {'region': 'US', 'ok': True, 'status': '可用', 'expires_at': '2026-12-02'},
                    ],
                },
                'qobuz': {
                    'ok': True,
                    'status': '可用',
                    'membership': 'Studio',
                    'quality': '27',
                    'items': [
                        {'label': 'US 账号 1', 'region': 'US', 'scope': 'US', 'ok': True, 'status': '可用', 'membership': 'Studio', 'quality': '27', 'expires_at': '2026-10-01'},
                        {'label': 'FR 账号 2', 'region': 'FR', 'scope': 'FR', 'ok': False, 'status': '异常', 'membership': '未知', 'quality': '27', 'expires_at': '2026-11-01', 'error': '401'},
                    ],
                },
            },
        }
        with patch.object(app.subprocess, 'run') as run:
            run.return_value.returncode = 0
            run.return_value.stdout = json.dumps(remote, ensure_ascii=False)
            run.return_value.stderr = ''
            got = app.collect_account_health()

        self.assertTrue(got['ok'])
        self.assertEqual(got['accounts']['apple_music']['status'], '可用')
        self.assertEqual(got['accounts']['apple_music']['items'][0]['expires_at'], '2026-12-01')
        self.assertEqual(got['accounts']['qobuz']['membership'], 'Studio')
        self.assertEqual([item['region'] for item in got['accounts']['qobuz']['items']], ['US', 'FR'])
        self.assertEqual(got['accounts']['qobuz']['items'][1]['expires_at'], '2026-11-01')
        self.assertIn('amd-account-health', run.call_args.args[0])

    def test_get_account_health_returns_stale_fallback_on_probe_error(self):
        app._account_health_cache.update(ts=123, data={'ok': True, 'generated_at': 123, 'accounts': {'qobuz': {'ok': True}}}, error=None)
        with patch.object(app, 'collect_account_health', side_effect=RuntimeError('ssh failed')):
            got = app.get_account_health(force=True)
        self.assertFalse(got['ok'])
        self.assertTrue(got['stale'])
        self.assertEqual(got['accounts']['qobuz']['ok'], True)
        self.assertIn('ssh failed', got['collector_error'])

    def test_get_account_health_returns_stale_memory_cache_without_blocking_probe(self):
        app._account_health_cache.update(
            ts=time.time() - app.ACCOUNT_HEALTH_TTL - 10,
            data={'ok': True, 'generated_at': 123, 'accounts': {'apple_music': {'ok': True, 'status': '可用', 'regions': ['CN']}}},
            error=None,
        )
        with patch.object(app, 'collect_account_health', side_effect=AssertionError('probe should not run inline')):
            with patch.object(app, 'queue_account_health_refresh', return_value=True):
                got = app.get_account_health(force=False)
        self.assertTrue(got['stale'])
        self.assertTrue(got['refresh_queued'])
        self.assertEqual(got['accounts']['apple_music']['status'], '可用')

    def test_get_account_health_returns_disk_cache_without_blocking_probe(self):
        cached = {
            'ok': True,
            'generated_at': 456,
            'accounts': {
                'qobuz': {
                    'ok': True,
                    'status': '可用',
                    'membership': 'Studio',
                    'quality': 'FLAC-27',
                    'items': [
                        {'label': 'US 账号 1', 'region': 'US', 'scope': 'US', 'ok': True, 'status': '可用', 'expires_at': '2026-10-01'},
                        {'label': 'FR 账号 2', 'region': 'FR', 'scope': 'FR', 'ok': False, 'status': '异常', 'expires_at': '2026-11-01'},
                    ],
                }
            },
        }
        with tempfile.TemporaryDirectory() as td:
            cache_path = Path(td) / 'account_health.json'
            cache_path.write_text(json.dumps(cached, ensure_ascii=False))
            old_cache = app.ACCOUNT_HEALTH_CACHE
            app.ACCOUNT_HEALTH_CACHE = cache_path
            try:
                with patch.object(app, 'collect_account_health', side_effect=AssertionError('probe should not run inline')):
                    with patch.object(app, 'queue_account_health_refresh', return_value=True):
                        got = app.get_account_health(force=False)
            finally:
                app.ACCOUNT_HEALTH_CACHE = old_cache
        self.assertTrue(got['stale'])
        self.assertTrue(got['refresh_queued'])
        self.assertEqual(len(got['accounts']['qobuz']['items']), 2)
        self.assertTrue(got['accounts']['qobuz']['items'][0]['label'].endswith(' 账号 1'), f"label should end with ' 账号 1': {got['accounts']['qobuz']['items'][0]['label']}")
        self.assertEqual(got['accounts']['qobuz']['items'][0]['expires_at'], '2026-10-01')

    def test_collect_account_health_preserves_remote_deezer_probe_result(self):
        remote = {
            'generated_at': 1777550000,
            'accounts': {
                'deezer': {
                    'ok': False,
                    'status': '异常',
                    'quality': 'FLAC',
                    'items': [
                        {'label': 'Deezer 账号', 'region': 'GLOBAL', 'ok': False, 'status': '异常', 'membership': 'ARL 登录失败', 'expires_at': '过期未知', 'error': 'AuthenticationError'}
                    ],
                },
            },
        }
        with patch.object(app.subprocess, 'run') as run:
            run.return_value.returncode = 0
            run.return_value.stdout = json.dumps(remote, ensure_ascii=False)
            run.return_value.stderr = ''
            got = app.collect_account_health()

        self.assertFalse(got['accounts']['deezer']['ok'])
        self.assertEqual(got['accounts']['deezer']['items'][0]['membership'], 'ARL 登录失败')
        self.assertIn('amd-account-health', run.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
