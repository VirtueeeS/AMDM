import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from extras.telegram_bot.src.upload import UploadWorker


class FakeBot:
    pass


class FakeMedia:
    def get(self, key):
        return {
            'albumartist': ['BLACKPINK'],
            'artist': ['BLACKPINK'],
            'album': ['JUMP'],
            'title': ['JUMP'],
            'tracknumber': ['1'],
        }.get(key, [])


class UploadPathTest(unittest.TestCase):
    def test_relative_media_path_falls_back_to_tag_based_structure(self):
        worker = UploadWorker(FakeBot())
        outside = Path('/tmp/outside-song.m4a')
        with patch('extras.telegram_bot.src.upload.MutagenFile', return_value=FakeMedia()):
            rel = worker._relative_media_path(str(outside))
        self.assertEqual(rel, 'BLACKPINK/JUMP/01 - JUMP.m4a')


if __name__ == '__main__':
    unittest.main()
