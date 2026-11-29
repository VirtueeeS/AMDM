import time
import unittest
from unittest.mock import patch
import app

class StatusCacheTest(unittest.TestCase):
    def setUp(self):
        app._cache.update(ts=0, data=None, error=None)
        if hasattr(app, '_status_refresh'):
            app._status_refresh.update(running=False, last_error=None, last_started=0)

    def test_get_status_returns_stale_memory_cache_and_queues_background_refresh(self):
        cached = {'ok': True, 'generated_at': 111, 'monitor': {'hostname': 'cached'}, 'business': {'tasks': {}}, 'beszel': {'systems': []}}
        app._cache.update(ts=time.time() - app.TTL - 20, data=cached, error=None)
        with patch.object(app, 'collect_remote', side_effect=AssertionError('should not block on stale refresh')):
            with patch.object(app, 'queue_status_refresh', return_value=True) as queued:
                got = app.get_status(force=False)
        self.assertEqual(got['generated_at'], 111)
        self.assertTrue(got['stale'])
        self.assertTrue(got['refresh_queued'])
        queued.assert_called_once()

    def test_get_status_reads_stale_disk_cache_without_blocking_remote_probe(self):
        cached = {'ok': True, 'generated_at': 222, 'monitor': {'hostname': 'disk'}, 'business': {'tasks': {}}, 'beszel': {'systems': []}}
        with patch.object(app, 'read_status_disk_cache', return_value=cached):
            with patch.object(app, 'collect_remote', side_effect=AssertionError('should not block when disk cache exists')):
                with patch.object(app, 'queue_status_refresh', return_value=True) as queued:
                    got = app.get_status(force=False)
        self.assertEqual(got['generated_at'], 222)
        self.assertTrue(got['stale'])
        self.assertTrue(got['refresh_queued'])
        queued.assert_called_once()

if __name__ == '__main__':
    unittest.main()
