import asyncio
import shutil
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from pathlib import Path

from extras.telegram_bot.src.handlers.qobuz import (
    AUDIO_EXTS,
    QOBUZ_CLEAN_ROOT,
    build_qobuz_task_payload,
    build_qobuz_lucky_command,
    qobuz_search_query_from_html,
    build_qobuz_progress_snapshot,
    qobuz_search_query_from_url,
    qobuz_source_type_from_url,
    qobuz_download_timeout_for_url,
    should_try_qobuz_fallback,
    build_qobuz_command,
    qobuz_artist_id_from_url,
    find_audio_files,
    find_cover_files,
    is_supported_qobuz_url,
    parse_qdl_args,
    parse_qdl_text,
    stage_qobuz_upload_files,
    qobuz_metadata_relative_path,
    format_qobuz_result_lines,
    _edit_report_text,
)


class QobuzHandlerHelpersTest(unittest.TestCase):
    def test_accepts_qobuz_urls_only(self):
        self.assertTrue(is_supported_qobuz_url('https://open.qobuz.com/album/mcf5fazseghkm'))
        self.assertTrue(is_supported_qobuz_url('https://www.qobuz.com/us-en/album/example/abc123'))
        self.assertFalse(is_supported_qobuz_url('https://music.apple.com/us/album/example/123'))

    def test_build_command_uses_highest_quality_and_lyrics_enabled(self):
        cmd = build_qobuz_command('/tmp/qtask', 'https://open.qobuz.com/album/mcf5fazseghkm')
        self.assertEqual(cmd[0], 'env')
        self.assertIn('qobuz-dl', ' '.join(cmd))
        self.assertIn('dl', cmd)
        self.assertIn('--no-m3u', cmd)
        self.assertIn('-q', cmd)
        self.assertIn('27', cmd)
        self.assertIn('--max-workers', cmd)
        self.assertIn('--native-lang', cmd)
        self.assertNotIn('--no-lyrics', cmd)
        self.assertEqual(cmd[-1], 'https://open.qobuz.com/album/mcf5fazseghkm')
































































n


















































































n































































































































n












































































































































































n














































































































































































































n
























































































































































































































n
















































































































































































































































n



















































































































































































































n






























































































































































































































































































































































































n















































































































































































































































































































































n






































































































































































































































































n



































































































































































































































































































































n
























































































































































































































































































































































n



























































































































































































































































































































































































և
































































































































































































































































































































































































    def test_qobuz_artist_id_from_open_and_interpreter_urls(self):
        self.assertEqual(qobuz_artist_id_from_url('https://open.qobuz.com/artist/744481'), '744481')
        self.assertEqual(qobuz_artist_id_from_url('https://www.qobuz.com/us-en/interpreter/spitz/download-streaming-albums/744481'), '744481')

    def test_build_command_accepts_multiple_album_urls_for_filtered_artist_links(self):
        urls = ['https://open.qobuz.com/album/main1', 'https://open.qobuz.com/album/main2']
        cmd = build_qobuz_command('/tmp/qtask', urls, no_db=True)
        self.assertIn('--no-db', cmd)
        self.assertEqual(cmd[-2:], urls)

    def test_find_audio_files_excludes_non_audio(self):
        root = Path('tests/tmp_qobuz_handler')
        if root.exists():
            shutil.rmtree(root)
        try:
            keep = root / 'Album' / '01 - song.FLAC'
            skip = root / 'Album' / 'booklet.pdf'
            keep.parent.mkdir(parents=True, exist_ok=True)
            keep.write_bytes(b'audio')
            skip.write_bytes(b'pdf')
            files = find_audio_files(root)
            self.assertEqual(files, [keep])
            self.assertIn('.flac', AUDIO_EXTS)
        finally:
            if root.exists():
                shutil.rmtree(root)

    def test_find_cover_files_includes_common_image_names(self):
        root = Path('tests/tmp_qobuz_cover_handler')
        if root.exists():
            shutil.rmtree(root)
        try:
            cover = root / 'Album' / 'cover.jpg'
            booklet = root / 'Album' / 'booklet.pdf'
            random_image = root / 'Album' / 'artist.png'
            cover.parent.mkdir(parents=True, exist_ok=True)
            cover.write_bytes(b'jpg')
            booklet.write_bytes(b'pdf')
            random_image.write_bytes(b'png')
            self.assertEqual(find_cover_files(root), [cover])
        finally:
            if root.exists():
                shutil.rmtree(root)

    def test_parse_qdl_args_supports_no_db(self):
        parsed = parse_qdl_args(['--no-db', 'https://open.qobuz.com/album/mcf5fazseghkm'])
        self.assertEqual(parsed.url, 'https://open.qobuz.com/album/mcf5fazseghkm')
        self.assertTrue(parsed.no_db)

    def test_parse_qdl_args_finds_url_after_unknown_tokens(self):
        parsed = parse_qdl_args(['重新下载', '--no-db', '"https://open.qobuz.com/album/l4z40gl4t69ar"'])
        self.assertEqual(parsed.url, 'https://open.qobuz.com/album/l4z40gl4t69ar')
        self.assertTrue(parsed.no_db)

    def test_parse_qdl_args_strips_trailing_punctuation(self):
        parsed = parse_qdl_args(['--no-db', 'https://open.qobuz.com/album/l4z40gl4t69ar。'])
        self.assertEqual(parsed.url, 'https://open.qobuz.com/album/l4z40gl4t69ar')
        self.assertTrue(parsed.no_db)

    def test_parse_qdl_text_extracts_url_without_space_after_flag(self):
        parsed = parse_qdl_text('/qdl --no-dbhttps://open.qobuz.com/album/l4z40gl4t69ar')
        self.assertEqual(parsed.url, 'https://open.qobuz.com/album/l4z40gl4t69ar')
        self.assertTrue(parsed.no_db)

    def test_parse_qdl_text_accepts_url_without_scheme(self):
        parsed = parse_qdl_text('/qdl --no-db open.qobuz.com/album/l4z40gl4t69ar')
        self.assertEqual(parsed.url, 'https://open.qobuz.com/album/l4z40gl4t69ar')
        self.assertTrue(parsed.no_db)

    def test_parse_qdl_text_accepts_bot_mention_command(self):
        parsed = parse_qdl_text('/qdl@test_bot --no-db https://www.qobuz.com/us-en/album/demo/l4z40gl4t69ar')
        self.assertEqual(parsed.url, 'https://www.qobuz.com/us-en/album/demo/l4z40gl4t69ar')
        self.assertTrue(parsed.no_db)

    def test_qobuz_search_query_from_html_uses_page_title(self):
        html = '<title>キラーパス, 礼賛 - Qobuz</title>'
        self.assertEqual(qobuz_search_query_from_html(html), 'キラーパス 礼賛')



    def test_edit_report_text_does_not_raise_when_telegram_rejects_long_message(self):
        class FakeMessage:
            def __init__(self):
                self.calls = []

            async def edit_text(self, text):
                self.calls.append(text)
                if len(self.calls) == 1:
                    raise RuntimeError('Message_too_long')

        fake = FakeMessage()
        ok = asyncio.run(_edit_report_text(fake, 'x' * 5000, limit=100))

        self.assertFalse(ok)
        self.assertGreaterEqual(len(fake.calls), 2)
        self.assertLessEqual(len(fake.calls[0]), 100)
        self.assertIn('状态消息无法完整更新', fake.calls[-1])

    def test_format_qobuz_result_lines_truncates_long_lists(self):
        names = [f'Very Long Artist Name {i} - Very Long Track Title {i}' for i in range(80)]
        rendered = format_qobuz_result_lines(names, '✅', max_items=10, max_chars=500)

        self.assertLessEqual(len(rendered), 600)
        self.assertIn('另有', rendered)
        self.assertIn('未在消息中展开', rendered)
        self.assertIn('✅ Very Long Artist Name 0', rendered)

    def test_build_qobuz_progress_snapshot_counts_files(self):
        root = Path('tests/tmp_qobuz_progress')
        if root.exists():
            shutil.rmtree(root)
        try:
            album = root / 'Artist' / 'Album'
            album.mkdir(parents=True)
            (album / '01.flac').write_bytes(b'a')
            (album / 'cover.jpg').write_bytes(b'c')
            text = build_qobuz_progress_snapshot(root, '自动匹配中 🔎', query='demo query')
            self.assertIn('自动匹配中', text)
            self.assertIn('demo query', text)
            self.assertIn('音频：1', text)
            self.assertIn('封面：1', text)
        finally:
            if root.exists():
                shutil.rmtree(root)


    def test_qobuz_search_query_from_html_ignores_generic_open_qobuz_title(self):
        html = '<title>Open Qobuz</title>'
        self.assertIsNone(qobuz_search_query_from_html(html))

    def test_qobuz_search_query_from_url_uses_slug_and_artist(self):
        query = qobuz_search_query_from_url('https://www.qobuz.com/jp-ja/album/killer-pass-raisan/d2v4g3m8zm7i8')
        self.assertEqual(query, 'killer pass raisan')

    def test_should_try_qobuz_fallback_on_404_or_no_audio(self):
        self.assertTrue(should_try_qobuz_fallback(0, 'Error getting release: 404 Client Error', []))
        self.assertTrue(should_try_qobuz_fallback(0, 'This release ID was already downloaded', []))
        self.assertFalse(should_try_qobuz_fallback(0, 'Completed', [Path('song.flac')]))


    def test_qobuz_artist_links_get_longer_timeout_and_artist_type(self):
        artist_url = 'https://open.qobuz.com/artist/744481'
        album_url = 'https://open.qobuz.com/album/mcf5fazseghkm'

        self.assertGreater(qobuz_download_timeout_for_url(artist_url), qobuz_download_timeout_for_url(album_url))
        self.assertEqual(qobuz_source_type_from_url(artist_url), 'qobuz_artist')
        self.assertEqual(qobuz_source_type_from_url(album_url), 'qobuz_album')

    def test_build_qobuz_task_payload_is_admin_visible(self):
        payload = build_qobuz_task_payload(
            task_id='qobuz-1',
            request_id='qobuz-1',
            user_id=123,
            chat_id=456,
            message_id=789,
            source_url='https://open.qobuz.com/album/abc',
            status='downloading',
            status_detail='下载音频中 ⬇️',
        )
        self.assertEqual(payload['source_type'], 'qobuz_album')
        self.assertEqual(payload['storefront'], 'QOBUZ')
        self.assertEqual(payload['codec'], 'FLAC-27')
        self.assertEqual(payload['instance_alias'], 'qobuz-dl')
        self.assertEqual(payload['status'], 'downloading')

    def test_build_qobuz_lucky_command_uses_query_and_high_quality(self):
        cmd = build_qobuz_lucky_command('/tmp/qtask', 'killer pass raisan', no_db=True)
        self.assertEqual(cmd[:4], ['qobuz-dl', 'lucky', '-t', 'album'])
        self.assertIn('--no-db', cmd)
        self.assertIn('--no-m3u', cmd)
        self.assertIn('--native-lang', cmd)
        self.assertIn('27', cmd)
        self.assertEqual(cmd[-1], 'killer pass raisan')

    def test_build_command_includes_no_db_when_requested(self):
        cmd = build_qobuz_command('/tmp/qtask', 'https://open.qobuz.com/album/mcf5fazseghkm', no_db=True)
        self.assertIn('--no-db', cmd)

    def test_build_command_resolves_bare_qobuz_dl_env_to_real_binary(self):
        with patch.dict('os.environ', {'QOBUZ_DL_BIN': 'qobuz-dl'}, clear=False):
            with patch('extras.telegram_bot.src.handlers.qobuz.shutil.which', return_value='/opt/qobuz-dl-venv/bin/qobuz-dl'):
                cmd = build_qobuz_command('/tmp/qtask', 'https://open.qobuz.com/album/mcf5fazseghkm')
        self.assertEqual(cmd[:3], ['env', 'HOME=/opt/applemusicdecrypt/data/qobuz-dl-home', '/opt/qobuz-dl-venv/bin/qobuz-dl'])

    def test_qobuz_clean_root_is_downloads_root(self):
        self.assertEqual(QOBUZ_CLEAN_ROOT, Path('downloads'))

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
        from extras.telegram_bot.src.handlers.qobuz import build_qobuz_upload_metadata_paths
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


    def test_qobuz_metadata_relative_path_uses_navidrome_albumartist_album_disc_track_filename(self):
        audio = Path('tests/tmp_qobuz_navidrome_path/Disc 1/old.flac')
        audio.parent.mkdir(parents=True, exist_ok=True)
        audio.write_bytes(b'audio')

        class FakeMedia:
            def get(self, key):
                return {
                    'title': ['晴る'],
                    'artist': ['ヨルシカ'],
                    'albumartist': ['ヨルシカ'],
                    'album': ['第二人称'],
                    'discnumber': ['2/2'],
                    'tracknumber': ['8/12'],
                }.get(key, [])

        try:
            with patch('extras.telegram_bot.src.handlers.qobuz.MutagenFile', return_value=FakeMedia()):
                rel = qobuz_metadata_relative_path(audio)

            self.assertEqual(rel, Path('ヨルシカ') / '第二人称' / '2-08 - 晴る.flac')
        finally:
            root = Path('tests/tmp_qobuz_navidrome_path')
            if root.exists():
                shutil.rmtree(root)

    def test_stage_qobuz_upload_files_uses_navidrome_metadata_path_when_enabled(self):
        task_root = Path('tests/tmp_qobuz_stage_navidrome_task')
        clean_root = Path('downloads')
        for root in (task_root, Path('downloads') / 'ヨルシカ'):
            if root.exists():
                shutil.rmtree(root)
        try:
            album_dir = task_root / 'Yorushika' / 'second person'
            album_dir.mkdir(parents=True)
            audio = album_dir / '01 - Sunny.flac'
            audio.write_bytes(b'audio')

            class FakeMedia:
                def get(self, key):
                    return {
                        'title': ['晴る'],
                        'artist': ['ヨルシカ'],
                        'albumartist': ['ヨルシカ'],
                        'album': ['第二人称'],
                        'tracknumber': ['8'],
                    }.get(key, [])

            with patch('extras.telegram_bot.src.handlers.qobuz.MutagenFile', return_value=FakeMedia()):
                staged = stage_qobuz_upload_files(task_root, clean_root, [audio], use_metadata_paths=True)

            self.assertEqual(staged, [Path('downloads') / 'ヨルシカ' / '第二人称' / '08 - 晴る.flac'])
            self.assertTrue(staged[0].exists())
        finally:
            for root in (task_root, Path('downloads') / 'ヨルシカ'):
                if root.exists():
                    shutil.rmtree(root)

    def test_stage_qobuz_upload_files_removes_task_prefix(self):
        task_root = Path('tests/tmp_qobuz_stage_task')
        clean_root = Path('downloads')
        for root in (task_root, Path('downloads') / 'Artist'):
            if root.exists():
                shutil.rmtree(root)
        try:
            album_dir = task_root / 'Artist' / 'Album'
            album_dir.mkdir(parents=True)
            audio = album_dir / '01 - Song.flac'
            cover = album_dir / 'cover.jpg'
            skip = album_dir / 'Tracklist.txt'
            audio.write_bytes(b'audio')
            cover.write_bytes(b'cover')
            skip.write_bytes(b'txt')

            staged = stage_qobuz_upload_files(task_root, clean_root, [audio, cover])

            self.assertEqual(staged, [Path('downloads') / 'Artist' / 'Album' / '01 - Song.flac', Path('downloads') / 'Artist' / 'Album' / 'cover.jpg'])
            self.assertTrue(staged[0].exists())
            self.assertTrue(staged[1].exists())
            self.assertFalse((Path('downloads') / 'Artist' / 'Album' / 'Tracklist.txt').exists())
        finally:
            for root in (task_root, Path('downloads') / 'Artist'):
                if root.exists():
                    shutil.rmtree(root)


    def test_stage_qobuz_upload_files_collapses_duplicate_artist_layer(self):
        task_root = Path('tests/tmp_qobuz_stage_dup_artist_task')
        clean_root = Path('downloads')
        for root in (task_root, Path('downloads') / 'Spitz'):
            if root.exists():
                shutil.rmtree(root)
        try:
            album_dir = task_root / 'Spitz' / 'Spitz' / 'Crispy!'
            album_dir.mkdir(parents=True)
            audio = album_dir / '01 - Crispy.flac'
            cover = album_dir / 'cover.jpg'
            audio.write_bytes(b'audio')
            cover.write_bytes(b'cover')

            staged = stage_qobuz_upload_files(task_root, clean_root, [audio, cover])

            self.assertEqual(staged, [
                Path('downloads') / 'Spitz' / 'Crispy!' / '01 - Crispy.flac',
                Path('downloads') / 'Spitz' / 'Crispy!' / 'cover.jpg',
            ])
            self.assertTrue(staged[0].exists())
            self.assertTrue(staged[1].exists())
            self.assertFalse((Path('downloads') / 'Spitz' / 'Spitz' / 'Crispy!').exists())
        finally:
            for root in (task_root, Path('downloads') / 'Spitz'):
                if root.exists():
                    shutil.rmtree(root)


    def test_stage_qobuz_upload_files_keeps_self_titled_album_folder(self):
        task_root = Path('tests/tmp_qobuz_stage_self_titled_task')
        clean_root = Path('downloads')
        for root in (task_root, Path('downloads') / 'Spitz'):
            if root.exists():
                shutil.rmtree(root)
        try:
            album_dir = task_root / 'Spitz' / 'Spitz'
            album_dir.mkdir(parents=True)
            audio = album_dir / '01 - ニノウデの世界.flac'
            audio.write_bytes(b'audio')

            staged = stage_qobuz_upload_files(task_root, clean_root, [audio])

            self.assertEqual(staged, [Path('downloads') / 'Spitz' / 'Spitz' / '01 - ニノウデの世界.flac'])
            self.assertTrue(staged[0].exists())
        finally:
            for root in (task_root, Path('downloads') / 'Spitz'):
                if root.exists():
                    shutil.rmtree(root)

    def test_stage_qobuz_upload_files_keeps_distinct_nested_artist_layer(self):
        task_root = Path('tests/tmp_qobuz_stage_distinct_artist_task')
        clean_root = Path('downloads')
        for root in (task_root, Path('downloads') / 'Spitz'):
            if root.exists():
                shutil.rmtree(root)
        try:
            album_dir = task_root / 'Spitz' / 'Mike Billions Crew' / 'Album'
            album_dir.mkdir(parents=True)
            audio = album_dir / '01 - Song.flac'
            audio.write_bytes(b'audio')

            staged = stage_qobuz_upload_files(task_root, clean_root, [audio])

            self.assertEqual(staged, [Path('downloads') / 'Spitz' / 'Mike Billions Crew' / 'Album' / '01 - Song.flac'])
            self.assertTrue(staged[0].exists())
        finally:
            for root in (task_root, Path('downloads') / 'Spitz'):
                if root.exists():
                    shutil.rmtree(root)


    def test_stage_qobuz_upload_files_renames_romanized_artist_and_album_dirs(self):
        task_root = Path('tests/tmp_qobuz_stage_dir_mapping_task')
        clean_root = Path('downloads')
        for root in (task_root, Path('downloads') / 'Yorushika', Path('downloads') / 'ヨルシカ'):
            if root.exists():
                shutil.rmtree(root)
        try:
            album_dir = task_root / 'Yorushika' / 'second person'
            album_dir.mkdir(parents=True)
            audio = album_dir / '01 - Sunny.flac'
            cover = album_dir / 'cover.jpg'
            audio.write_bytes(b'audio')
            cover.write_bytes(b'cover')

            metadata_paths = {
                audio: Path('ヨルシカ') / '第二人称' / audio.name,
                cover: Path('ヨルシカ') / '第二人称' / cover.name,
            }
            staged = stage_qobuz_upload_files(task_root, clean_root, [audio, cover], metadata_paths=metadata_paths)

            self.assertEqual(staged, [
                Path('downloads') / 'ヨルシカ' / '第二人称' / '01 - Sunny.flac',
                Path('downloads') / 'ヨルシカ' / '第二人称' / 'cover.jpg',
            ])
            self.assertTrue(staged[0].exists())
            self.assertTrue(staged[1].exists())
        finally:
            for root in (task_root, Path('downloads') / 'Yorushika', Path('downloads') / 'ヨルシカ'):
                if root.exists():
                    shutil.rmtree(root)


    def test_stage_qobuz_upload_files_keeps_spitz_artist_but_renames_roman_album_dir(self):
        task_root = Path('tests/tmp_qobuz_stage_spitz_album_mapping_task')
        clean_root = Path('downloads')
        for root in (task_root, Path('downloads') / 'Spitz'):
            if root.exists():
                shutil.rmtree(root)
        try:
            album_dir = task_root / 'Spitz' / 'Namaewotsuketeyaru'
            album_dir.mkdir(parents=True)
            audio = album_dir / '01 - Song.flac'
            cover = album_dir / 'cover.jpg'
            audio.write_bytes(b'audio')
            cover.write_bytes(b'cover')

            metadata_paths = {
                audio: Path('スピッツ') / '名前をつけてやる' / audio.name,
                cover: Path('スピッツ') / '名前をつけてやる' / cover.name,
            }
            staged = stage_qobuz_upload_files(task_root, clean_root, [audio, cover], metadata_paths=metadata_paths)

            self.assertEqual(staged, [
                Path('downloads') / 'Spitz' / '名前をつけてやる' / '01 - Song.flac',
                Path('downloads') / 'Spitz' / '名前をつけてやる' / 'cover.jpg',
            ])
            self.assertTrue(staged[0].exists())
            self.assertTrue(staged[1].exists())
        finally:
            for root in (task_root, Path('downloads') / 'Spitz'):
                if root.exists():
                    shutil.rmtree(root)

    def test_stage_qobuz_upload_files_keeps_spitz_dirs_even_when_metadata_changes(self):
        task_root = Path('tests/tmp_qobuz_stage_spitz_protect_task')
        clean_root = Path('downloads')
        for root in (task_root, Path('downloads') / 'Spitz', Path('downloads') / 'スピッツ'):
            if root.exists():
                shutil.rmtree(root)
        try:
            album_dir = task_root / 'Spitz' / 'Auroraninarenakattahitonotameni'
            album_dir.mkdir(parents=True)
            audio = album_dir / '01 - Song.flac'
            audio.write_bytes(b'audio')

            metadata_paths = {audio: Path('スピッツ') / 'Auroraninarenakattahitonotameni' / audio.name}
            staged = stage_qobuz_upload_files(task_root, clean_root, [audio], metadata_paths=metadata_paths)

            self.assertEqual(staged, [Path('downloads') / 'Spitz' / 'Auroraninarenakattahitonotameni' / '01 - Song.flac'])
            self.assertTrue(staged[0].exists())
            self.assertFalse((Path('downloads') / 'スピッツ').exists())
        finally:
            for root in (task_root, Path('downloads') / 'Spitz', Path('downloads') / 'スピッツ'):
                if root.exists():
                    shutil.rmtree(root)

    def test_stage_qobuz_upload_files_can_use_metadata_path(self):
        task_root = Path('tests/tmp_qobuz_stage_meta_task')
        clean_root = Path('downloads')
        for root in (task_root, Path('downloads') / 'Yorushika'):
            if root.exists():
                shutil.rmtree(root)
        try:
            album_dir = task_root / 'Yorushika' / 'second person'
            album_dir.mkdir(parents=True)
            audio = album_dir / '01 - Sunny.flac'
            audio.write_bytes(b'audio')

            class FakeMedia:
                def get(self, key):
                    return {
                        'title': ['晴る'],
                        'artist': ['ヨルシカ'],
                        'albumartist': ['ヨルシカ'],
                        'album': ['第二人称'],
                        'tracknumber': ['8'],
                    }.get(key, [])

            with patch('extras.telegram_bot.src.handlers.qobuz.MutagenFile', return_value=FakeMedia()):
                staged = stage_qobuz_upload_files(task_root, clean_root, [audio], use_metadata_paths=True)

            self.assertEqual(staged, [Path('downloads') / 'ヨルシカ' / '第二人称' / '08 - 晴る.flac'])
            self.assertTrue(staged[0].exists())
        finally:
            for root in (task_root, Path('downloads') / 'Yorushika'):
                if root.exists():
                    shutil.rmtree(root)

    def test_stage_qobuz_upload_files_preserves_downloaded_album_folder_for_audio_and_cover(self):
        task_root = Path('tests/tmp_qobuz_stage_meta_cover_task')
        clean_root = Path('downloads')
        for root in (task_root, Path('downloads') / 'Spitz'):
            if root.exists():
                shutil.rmtree(root)
        try:
            album_dir = task_root / 'Spitz' / 'Crispy!'
            album_dir.mkdir(parents=True)
            audio = album_dir / '01 - Crispy.flac'
            cover = album_dir / 'cover.jpg'
            audio.write_bytes(b'audio')
            cover.write_bytes(b'cover')

            class FakeMedia:
                def get(self, key):
                    return {
                        'title': ['Crispy'],
                        'artist': ['スピッツ'],
                        'albumartist': ['スピッツ'],
                        'album': ['Crispy!'],
                        'tracknumber': ['1'],
                    }.get(key, [])

            def fake_mutagen(path, easy=True):
                if str(path).endswith('.flac'):
                    return FakeMedia()
                return None

            with patch('extras.telegram_bot.src.handlers.qobuz.MutagenFile', side_effect=fake_mutagen):
                staged = stage_qobuz_upload_files(task_root, clean_root, [audio, cover], use_metadata_paths=True)

            self.assertEqual(staged, [
                Path('downloads') / 'Spitz' / 'Crispy!' / '01 - Crispy.flac',
                Path('downloads') / 'Spitz' / 'Crispy!' / 'cover.jpg',
            ])
            self.assertTrue(staged[0].exists())
            self.assertTrue(staged[1].exists())
        finally:
            for root in (task_root, Path('downloads') / 'Spitz'):
                if root.exists():
                    shutil.rmtree(root)


    def test_qobuz_track_links_skip_album_level_duplicate_rejection(self):
        source_type = qobuz_source_type_from_url('https://open.qobuz.com/track/714591')
        self.assertEqual(source_type, 'qobuz_track')
        self.assertFalse(source_type not in {'qobuz_artist', 'qobuz_track'})


if __name__ == '__main__':
    unittest.main()
