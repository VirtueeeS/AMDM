import asyncio
import shutil
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from extras.telegram_bot.src.handlers.notifications import _am_postprocess_task_dir, _am_retarget_uploaded_file, _safe_postprocess_am_file


class NotificationsPathTest(unittest.TestCase):
    def test_am_retarget_uploaded_file_uses_target_album_artist_and_album(self):
        root = Path('downloads/test_am_retarget_uploaded_file')
        wrong = root / 'BTS' / 'ARIRANG (Explicit Ver.)'
        song = wrong / '07 - SWIM.m4a'
        if root.exists():
            shutil.rmtree(root)
        wrong.mkdir(parents=True, exist_ok=True)
        song.write_bytes(b'audio')
        try:
            moved = _am_retarget_uploaded_file(str(song), '防弹少年团', 'ARIRANG (Explicit Ver.)')
            self.assertEqual(Path(moved), Path('downloads').resolve() / '防弹少年团' / 'ARIRANG (Explicit Ver.)' / '07 - SWIM.m4a')
            self.assertTrue(Path(moved).exists())
        finally:
            if root.exists():
                shutil.rmtree(root)
            target_root = Path('downloads') / '防弹少年团'
            if target_root.exists():
                shutil.rmtree(target_root)

    def test_am_postprocess_uses_album_root_not_track_parent_as_task_dir(self):
        root = Path('/tmp/test_am_postprocess_album_root')
        if root.exists():
            shutil.rmtree(root)
        album_dir = root / 'ArtistA' / 'AlbumA'
        album_dir.mkdir(parents=True, exist_ok=True)
        src = Path('/tmp/qqmeta_test/blackpink/01 - 뛰어(JUMP).m4a')
        dst = album_dir / src.name
        shutil.copy2(src, dst)
        try:
            after_path, *_rest = asyncio.run(_safe_postprocess_am_file(str(dst), 'https://music.apple.com/test/song/1'))
            rel = Path(after_path).relative_to(root)
            self.assertEqual(rel.parts[:2], ('ArtistA', 'BLACKPINK'))
            self.assertNotIn('AlbumA', rel.parts[2:])
        finally:
            if root.exists():
                shutil.rmtree(root)

    def test_am_postprocess_task_dir_avoids_duplicate_artist_layer_for_supplement(self):
        root = Path('/tmp/test_am_postprocess_duplicate_artist_layer')
        album_dir = root / '林家谦' / 'Evergreen'
        song = album_dir / '06 - 冬季限定.m4a'
        with patch('mutagen.File') as mutagen_file:
            mutagen_file.return_value = {
                'albumartist': ['林家谦'],
                'artist': ['林家谦'],
                'album': ['Evergreen'],
            }
            task_dir = _am_postprocess_task_dir(song)
        self.assertEqual(task_dir, root)


if __name__ == '__main__':
    unittest.main()
