import sys
import shutil
import unittest
from pathlib import Path

ROOT = Path('/opt/applemusicdecrypt')
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from extras.telegram_bot.src.handlers.qobuz import build_qobuz_upload_metadata_paths, stage_qobuz_upload_files


class DeezerPathOverrideTest(unittest.TestCase):
    def test_deezer_unknown_directory_can_be_replaced_by_metadata_path(self):
        root = Path('tests/tmp_deezer_unknown_directory')
        if root.exists():
            shutil.rmtree(root)
        task_dir = root / 'task'
        clean_root = root / 'clean'
        audio = task_dir / 'Unknown' / 'Unknown' / '02 - Miss Right.flac'
        cover = task_dir / 'Unknown' / 'Unknown' / 'cover.jpg'
        audio.parent.mkdir(parents=True, exist_ok=True)
        audio.write_bytes(b'audio')
        cover.write_bytes(b'cover')
        metadata_paths = {
            audio: Path('TEENTOP') / 'No.1' / '02 - Miss Right.flac',
            cover: Path('TEENTOP') / 'No.1' / 'cover.jpg',
        }
        try:
            staged = stage_qobuz_upload_files(
                task_dir,
                clean_root,
                [audio, cover],
                use_metadata_paths=True,
                metadata_paths=metadata_paths,
            )
            self.assertEqual(staged[0], clean_root / 'TEENTOP' / 'No.1' / '02 - Miss Right.flac')
            self.assertEqual(staged[1], clean_root / 'TEENTOP' / 'No.1' / 'cover.jpg')
        finally:
            if root.exists():
                shutil.rmtree(root)


if __name__ == '__main__':
    unittest.main()
