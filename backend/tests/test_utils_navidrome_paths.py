import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.metadata import SongMetadata
from src.utils import get_song_name_and_dir_path


class NavidromePathTests(unittest.TestCase):
    def test_song_path_uses_albumartist_album_and_track_title(self):
        metadata = SongMetadata(
            title='晴る',
            track='晴る',
            artist='ヨルシカ',
            album_artist='ヨルシカ',
            album='第二人称',
            tracknum=8,
            track_total={1: 12},
            disk=1,
            disk_total=1,
        )
        cfg = type('Cfg', (), {})()
        cfg.download = type('Download', (), {
            'songNameFormat': '{navidrome_track_prefix} - {title}',
            'dirPathFormat': 'downloads/{album_artist}/{album}',
            'playlistSongNameFormat': '{playlistSongIndex:02d}. {artist} - {title}',
            'playlistDirPathFormat': 'downloads/playlists/{playlistName}',
            'audioInfoFormat': '',
            'atmosConventToM4a': True,
        })()

        with patch('src.utils.it', return_value=cfg):
            song_name, dir_path = get_song_name_and_dir_path('ALAC', metadata)

        self.assertEqual(song_name, '08 - 晴る')
        self.assertEqual(dir_path, Path('downloads') / 'ヨルシカ' / '第二人称')

    def test_multi_disc_path_uses_disc_track_prefix(self):
        metadata = SongMetadata(
            title='Finale',
            track='Finale',
            artist='Artist',
            album_artist='Artist',
            album='Live Album',
            tracknum=8,
            track_total={2: 12},
            disk=2,
            disk_total=2,
        )
        cfg = type('Cfg', (), {})()
        cfg.download = type('Download', (), {
            'songNameFormat': '{navidrome_track_prefix} - {title}',
            'dirPathFormat': 'downloads/{album_artist}/{album}',
            'playlistSongNameFormat': '{playlistSongIndex:02d}. {artist} - {title}',
            'playlistDirPathFormat': 'downloads/playlists/{playlistName}',
            'audioInfoFormat': '',
            'atmosConventToM4a': True,
        })()

        with patch('src.utils.it', return_value=cfg):
            song_name, dir_path = get_song_name_and_dir_path('ALAC', metadata)

        self.assertEqual(song_name, '2-08 - Finale')
        self.assertEqual(dir_path, Path('downloads') / 'Artist' / 'Live Album')


if __name__ == '__main__':
    unittest.main()
