import sys
import shutil
import unittest
from pathlib import Path

ROOT = Path('/opt/applemusicdecrypt')
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from extras.telegram_bot.src.handlers.qobuz import (
    QOBUZ_CLEAN_ROOT,
    apply_qobuz_metadata_directory_path,
    build_qobuz_upload_metadata_paths,
    stage_qobuz_upload_files,
)


class QobuzPathOverrideTest(unittest.TestCase):
    def test_qobuz_clean_root_is_downloads_root(self):
        self.assertEqual(QOBUZ_CLEAN_ROOT, Path('downloads'))

    def test_unknown_directory_is_replaced_by_metadata_directory(self):
        rel = apply_qobuz_metadata_directory_path(
            Path('Unknown') / 'Unknown' / '02 - Miss Right.flac',
            Path('TEENTOP') / 'No.1' / '02 - Miss Right.flac',
        )
        self.assertEqual(rel, Path('TEENTOP') / 'No.1' / '02 - Miss Right.flac')

    def test_stage_qobuz_upload_files_uses_dashboard_target_parent(self):
        root = Path('tests/tmp_qobuz_dashboard_target_parent')
        if root.exists():
            shutil.rmtree(root)
        task_dir = root / 'task'
        clean_root = root / 'clean'
        audio = task_dir / 'Source Artist' / 'Source Single' / '01 - Song.flac'
        audio.parent.mkdir(parents=True, exist_ok=True)
        audio.write_bytes(b'audio')
        try:
            staged = stage_qobuz_upload_files(
                task_dir,
                clean_root,
                [audio],
                target_parent=Path('Target Artist') / 'Target Album',
            )
            self.assertEqual(staged[0], clean_root / 'Target Artist' / 'Target Album' / '01 - Song.flac')
            self.assertTrue(staged[0].exists())
        finally:
            if root.exists():
                shutil.rmtree(root)

    def test_build_qobuz_upload_metadata_paths_applies_dashboard_target_parent_to_cover(self):
        root = Path('tests/tmp_qobuz_dashboard_cover_parent')
        if root.exists():
            shutil.rmtree(root)
        task_dir = root / 'task'
        audio = task_dir / 'Source Artist' / 'Source Single' / '01 - Song.flac'
        cover = task_dir / 'Source Artist' / 'Source Single' / 'cover.jpg'
        audio.parent.mkdir(parents=True, exist_ok=True)
        audio.write_bytes(b'audio')
        cover.write_bytes(b'cover')
        try:
            paths = build_qobuz_upload_metadata_paths(
                task_dir,
                [audio],
                [cover],
                target_parent=Path('Target Artist') / 'Target Album',
            )
            self.assertEqual(paths[cover], Path('Target Artist') / 'Target Album' / 'cover.jpg')
        finally:
            if root.exists():
                shutil.rmtree(root)


if __name__ == '__main__':
    unittest.main()
