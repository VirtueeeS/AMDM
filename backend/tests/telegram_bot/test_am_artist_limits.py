import unittest
from pathlib import Path


class AmArtistDownloadLimitsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = Path('extras/telegram_bot/src/handlers/download.py').read_text()

    def _artist_block(self):
        start = self.source.index('        elif url_obj.type == URLType.Artist:')
        end = self.source.index('        if not songs_to_rip:', start)
        return self.source[start:end]

    def test_artist_links_do_not_have_track_count_or_total_duration_preflight_limit(self):
        block = self._artist_block()
        self.assertNotIn('bot_config.limits.max_tracks', block)
        self.assertNotIn('bot_config.limits.max_total_duration_sec', block)
        self.assertNotIn('这个艺人主专辑可处理的曲目数', block)
        self.assertNotIn('这个艺人主专辑的曲目总时长', block)

    def test_artist_links_bypass_request_delta_queue_limit(self):
        self.assertIn('if url_obj.type != URLType.Artist and current_global_tasks + req_delta > bot_config.limits.max_tasks_global:', self.source)
        self.assertIn('if url_obj.type != URLType.Artist and current_user_tasks + req_delta > bot_config.limits.max_tasks_per_user:', self.source)


if __name__ == '__main__':
    unittest.main()
