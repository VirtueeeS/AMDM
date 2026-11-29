import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path('/opt/amd-dashboard')
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

sys.modules.setdefault('mutagen', types.SimpleNamespace(File=lambda *args, **kwargs: None))

from search.providers import apple_music

spec = importlib.util.spec_from_file_location('dashboard_app', '/opt/amd-dashboard/app.py')
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


class SearchRouteAndProviderTest(unittest.TestCase):
    def test_album_search_wrapper_forwards_storefront_and_language(self):
        expected = {'ok': True, 'appleMusic': [], 'qobuz': [], 'deezer': []}
        with patch.object(app, 'local_album_search', return_value=expected) as mocked:
            got = app.album_search('玫瑰花的葬礼', 6, 'apple_music', True, 'cn', 'zh-Hans-CN')
        self.assertIs(got, expected)
        mocked.assert_called_once_with('玫瑰花的葬礼', 6, 'apple_music', True, 'cn', 'zh-Hans-CN')

    def test_apple_music_track_search_falls_back_to_album_detail_tracks(self):
        empty_song_result = {'results': {'songs': {'data': []}}}
        detail_payload = {
            'album': {'id': 'album-1', 'coverUrl': 'https://example.com/cover.jpg'},
            'songs': [
                {
                    'id': 'track-1',
                    'title': '玫瑰花的葬礼',
                    'artist': '许嵩',
                    'album': '许嵩精选合辑',
                    'duration': 251,
                    'track': 1,
                    'disc': 1,
                    'isrc': 'CN-A01-06-00001',
                    'explicit': False,
                    'url': 'https://music.apple.com/cn/song/track-1',
                    'quality': 'Lossless / ALAC',
                    'exists': False,
                    'existsSource': None,
                    'existsMatch': None,
                },
                {
                    'id': 'track-2',
                    'title': '别的歌',
                    'artist': '许嵩',
                    'album': '许嵩精选合辑',
                    'duration': 200,
                    'track': 2,
                    'disc': 1,
                    'isrc': 'CN-A01-06-00002',
                    'explicit': False,
                    'url': 'https://music.apple.com/cn/song/track-2',
                    'quality': 'Lossless / ALAC',
                },
            ],
        }
        with patch.object(apple_music, '_request_json', return_value=empty_song_result) as request_json:
            with patch.object(apple_music, 'search_albums', return_value=[{'id': 'album-1'}]) as search_albums:
                with patch.object(apple_music, 'detail', return_value=detail_payload) as detail:
                    got = apple_music.search_tracks('玫瑰花的葬礼', 10, 'cn', 'zh-Hans-CN')
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]['id'], 'track-1')
        self.assertEqual(got[0]['albumId'], 'album-1')
        self.assertEqual(got[0]['artist'], '许嵩')
        self.assertEqual(got[0]['coverUrl'], 'https://example.com/cover.jpg')
        request_json.assert_called_once_with('search', {'term': '玫瑰花的葬礼', 'types': 'songs', 'limit': '10', 'l': 'zh-Hans-CN'}, 'cn')
        search_albums.assert_called_once_with('玫瑰花的葬礼', 10, 'cn', 'zh-Hans-CN')
        detail.assert_called_once_with('album-1', 'cn', 'zh-Hans-CN')


if __name__ == '__main__':
    unittest.main()
