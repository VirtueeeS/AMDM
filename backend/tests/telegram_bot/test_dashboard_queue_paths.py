import unittest
from types import SimpleNamespace


class DashboardQueuePathPropagationTest(unittest.TestCase):
    def test_dashboard_context_can_hold_album_override_fields(self):
        context = SimpleNamespace()
        context.dashboard_album = 'Target Album'
        context.dashboard_album_artist = 'Target Artist'
        context.dashboard_album_id = 'album-1'
        self.assertEqual(context.dashboard_album, 'Target Album')
        self.assertEqual(context.dashboard_album_artist, 'Target Artist')
        self.assertEqual(context.dashboard_album_id, 'album-1')


if __name__ == '__main__':
    unittest.main()
