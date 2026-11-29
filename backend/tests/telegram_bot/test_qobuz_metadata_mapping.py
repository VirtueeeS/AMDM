
import unittest
from pathlib import Path
from types import SimpleNamespace

from extras.telegram_bot.src.qobuz_metadata_mapping import (
    MusicBrainzRecording,
    MusicBrainzReleaseTrack,
    build_qobuz_mapping_summary,
    choose_musicbrainz_recording,
    derive_target_region_from_isrc,
    extract_isrc,
    should_apply_musicbrainz_value,
    should_apply_musicbrainz_artist,
    has_qobuz_marker,
    parse_musicbrainz_release_tracks,
    choose_musicbrainz_release_track,
)


class QobuzMetadataMappingTest(unittest.TestCase):
    def test_extract_isrc_accepts_common_tag_shapes(self):
        self.assertEqual(extract_isrc({'ISRC': ' jppo02600138 '}), 'JPPO02600138')
        self.assertEqual(extract_isrc({'isrc': ['kra382203167']}), 'KRA382203167')

    def test_derive_target_region_from_isrc(self):
        self.assertEqual(derive_target_region_from_isrc('JPPO02600138'), 'JP')
        self.assertEqual(derive_target_region_from_isrc('KRA382203167'), 'KR')
        self.assertEqual(derive_target_region_from_isrc('USWD11575402'), '')

    def test_choose_recording_prefers_single_isrc_duration_match(self):
        recordings = [
            MusicBrainzRecording(title='早朝、郵便受け', artist='ヨルシカ', length_ms=65279),
        ]
        chosen, reason = choose_musicbrainz_recording(recordings, duration_ms=65000)
        self.assertEqual(chosen.title, '早朝、郵便受け')
        self.assertEqual(chosen.artist, 'ヨルシカ')
        self.assertIn('duration', reason)

    def test_should_apply_native_japanese_artist_over_latin_qobuz(self):
        self.assertTrue(should_apply_musicbrainz_value('artist', 'Yorushika', 'ヨルシカ', 'JP'))
        self.assertFalse(should_apply_musicbrainz_value('artist', 'Spitz', 'スピッツ', 'JP'))
        self.assertFalse(should_apply_musicbrainz_value('artist', 'Ado', 'Ado', 'JP'))
        self.assertFalse(should_apply_musicbrainz_value('artist', 'ヨルシカ', 'Yorushika', 'JP'))

    def test_artist_mapping_requires_same_romanized_identity(self):
        self.assertTrue(should_apply_musicbrainz_artist('Yorushika', MusicBrainzRecording(artist='ヨルシカ', artist_sort='Yorushika'), 'JP'))
        self.assertFalse(should_apply_musicbrainz_artist('Spitz', MusicBrainzRecording(artist='スピッツ', artist_sort='Spitz'), 'JP'))
        self.assertFalse(should_apply_musicbrainz_artist('Capcom Sound Team', MusicBrainzRecording(artist='小見山優子', artist_sort='Komiyama, Yuko'), 'JP'))

    def test_should_apply_korean_title_but_not_latin_over_hangul(self):
        self.assertTrue(should_apply_musicbrainz_value('title', 'Love Maybe', '사랑인가 봐 Love Maybe', 'KR'))
        self.assertFalse(should_apply_musicbrainz_value('title', '사랑인가 봐', 'Love Maybe', 'KR'))

    def test_has_qobuz_marker_detects_qobuz_tags(self):
        self.assertTrue(has_qobuz_marker({'qobuztrackid': ['123']}))
        self.assertTrue(has_qobuz_marker({'QOBUZALBUMID': 'abc'}))
        self.assertFalse(has_qobuz_marker({'isrc': 'JPPO02600138'}))

    def test_format_detail_marks_failed_changes_as_failed(self):
        from extras.telegram_bot.src.qobuz_metadata_mapping import QobuzMetadataMappingResult, format_qobuz_mapping_detail
        item = QobuzMetadataMappingResult(file=Path('song.flac'), changed=True, failed=True, error='Operation not permitted')
        item.changed_fields['title'] = ('Old', '新')
        detail = format_qobuz_mapping_detail([item])
        self.assertIn('❌', detail)
        self.assertNotIn('✅', detail)



    def test_album_title_updates_for_protected_latin_artist_when_album_is_romanized(self):
        from extras.telegram_bot.src.qobuz_metadata_mapping import build_changed_fields
        changed = build_changed_fields(
            current_title='Magic',
            current_artist='Spitz',
            current_album_artist='Spitz',
            recording=MusicBrainzRecording(
                title='魔法',
                artist='スピッツ',
                artist_sort='Spitz',
                album='名前をつけてやる',
            ),
            region='JP',
            current_album='Namaewotsuketeyaru',
        )
        self.assertNotIn('artist', changed)
        self.assertNotIn('albumartist', changed)
        self.assertEqual(changed['album'], ('Namaewotsuketeyaru', '名前をつけてやる'))

    def test_japanese_artist_mapping_prefers_official_katakana_over_romanized(self):
        from extras.telegram_bot.src.qobuz_metadata_mapping import build_changed_fields
        changed = build_changed_fields(
            current_title='Crispy',
            current_artist='Spitz',
            current_album_artist='Spitz',
            recording=MusicBrainzRecording(artist='スピッツ', artist_sort='Spitz'),
            region='JP',
        )
        self.assertNotIn('artist', changed)
        self.assertNotIn('albumartist', changed)

    def test_romanized_artist_and_albumartist_can_be_corrected_when_not_protected(self):
        from extras.telegram_bot.src.qobuz_metadata_mapping import build_changed_fields
        rec = MusicBrainzRecording(artist='ヨルシカ', artist_sort='Yorushika')
        changed = build_changed_fields(
            current_title='早朝、郵便受け',
            current_artist='Yorushika',
            current_album_artist='Yorushika',
            recording=rec,
            region='JP',
        )
        self.assertEqual(changed['artist'], ('Yorushika', 'ヨルシカ'))
        self.assertEqual(changed['albumartist'], ('Yorushika', 'ヨルシカ'))

    def test_albumartist_updates_when_artist_already_native(self):
        from extras.telegram_bot.src.qobuz_metadata_mapping import build_changed_fields
        rec = MusicBrainzRecording(artist='ヨルシカ', artist_sort='Yorushika')
        changed = build_changed_fields(
            current_title='早朝、郵便受け',
            current_artist='ヨルシカ',
            current_album_artist='Yorushika',
            recording=rec,
            region='JP',
        )
        self.assertNotIn('artist', changed)
        self.assertEqual(changed['albumartist'], ('Yorushika', 'ヨルシカ'))


    def test_cached_artist_alias_can_fix_artist_when_title_has_no_musicbrainz_match(self):
        from extras.telegram_bot.src.qobuz_metadata_mapping import build_cached_artist_alias_changed_fields
        changed = build_cached_artist_alias_changed_fields(
            current_artist='Spitz',
            current_album_artist='Spitz',
            region='JP',
            artist_alias_cache={('JP', 'Spitz'): 'スピッツ'},
        )
        self.assertNotIn('artist', changed)
        self.assertNotIn('albumartist', changed)

    def test_album_context_can_fix_roman_albumartist_inside_native_album(self):
        from extras.telegram_bot.src.qobuz_metadata_mapping import build_album_context_changed_fields
        changed = build_album_context_changed_fields(
            current_artist='Yorushika',
            current_album_artist='Yorushika',
            native_album_artist='ヨルシカ',
            region='JP',
        )
        self.assertEqual(changed['artist'], ('Yorushika', 'ヨルシカ'))
        self.assertEqual(changed['albumartist'], ('Yorushika', 'ヨルシカ'))


    def test_album_context_keeps_protected_latin_artist_like_spitz(self):
        from extras.telegram_bot.src.qobuz_metadata_mapping import build_album_context_changed_fields
        changed = build_album_context_changed_fields(
            current_artist='Spitz',
            current_album_artist='Spitz',
            native_album_artist='スピッツ',
            region='JP',
        )
        self.assertNotIn('artist', changed)
        self.assertNotIn('albumartist', changed)


    def test_album_context_second_pass_fixes_tracks_without_musicbrainz_recording(self):
        from pathlib import Path
        from unittest.mock import patch
        from extras.telegram_bot.src.qobuz_metadata_mapping import apply_musicbrainz_mapping_to_files

        def collect(path):
            name = Path(path).name
            if name == 'roman.flac':
                return ({
                    'title': ['Knife'],
                    'artist': ['Spitz'],
                    'albumartist': ['Spitz'],
                    'album': ['Auroraninarenakattahitonotameni'],
                    'isrc': ['JPPO00262500'],
                    'qobuzalbumid': ['album-1'],
                }, object(), 180000)
            return ({
                'title': ['魔法'],
                'artist': ['スピッツ'],
                'albumartist': ['スピッツ'],
                'album': ['Auroraninarenakattahitonotameni'],
                'isrc': ['JPPO00262480'],
                'qobuzalbumid': ['album-1'],
            }, object(), 180000)

        with patch('extras.telegram_bot.src.qobuz_metadata_mapping._collect_tags', side_effect=collect):
            results = apply_musicbrainz_mapping_to_files(
                [Path('roman.flac'), Path('native.flac')],
                dry_run=True,
                sleep_seconds=0,
            )

        self.assertNotIn('artist', results[0].changed_fields)
        self.assertNotIn('albumartist', results[0].changed_fields)


    def test_album_context_uses_newly_mapped_track_to_fix_earlier_unmatched_track(self):
        from pathlib import Path
        from unittest.mock import patch
        from extras.telegram_bot.src.qobuz_metadata_mapping import apply_musicbrainz_mapping_to_files

        def collect(path):
            name = Path(path).name
            isrc = 'JPPO00000001' if name == 'roman1.flac' else 'JPPO00000002'
            return ({
                'title': ['Roman Title'],
                'artist': ['Spitz'],
                'albumartist': ['Spitz'],
                'album': ['Same Album'],
                'isrc': [isrc],
                'qobuzalbumid': ['same-album'],
            }, object(), 180000)

        def fetch(isrc):
            if isrc.endswith('00000002'):
                return [MusicBrainzRecording(title='日本語タイトル', artist='スピッツ', artist_sort='Spitz', length_ms=180000)]
            return []

        with patch('extras.telegram_bot.src.qobuz_metadata_mapping._collect_tags', side_effect=collect),              patch('extras.telegram_bot.src.qobuz_metadata_mapping.fetch_musicbrainz_recordings', side_effect=fetch):
            results = apply_musicbrainz_mapping_to_files(
                [Path('roman1.flac'), Path('roman2.flac')],
                dry_run=True,
                sleep_seconds=0,
            )

        self.assertNotIn('artist', results[1].changed_fields)
        self.assertNotIn('artist', results[0].changed_fields)
        self.assertNotIn('albumartist', results[0].changed_fields)


    def test_album_context_does_not_use_track_artist_for_compilation_albumartist(self):
        from pathlib import Path
        from unittest.mock import patch
        from extras.telegram_bot.src.qobuz_metadata_mapping import apply_musicbrainz_mapping_to_files

        def collect(path):
            name = Path(path).name
            if name == 'native_artist.flac':
                return ({
                    'title': ['Native Track'],
                    'artist': ['ヨルシカ'],
                    'albumartist': ['Various Artists'],
                    'album': ['Compilation'],
                    'isrc': ['JPPO00001001'],
                    'qobuzalbumid': ['compilation-1'],
                }, object(), 180000)
            return ({
                'title': ['Roman Track'],
                'artist': ['Spitz'],
                'albumartist': ['Various Artists'],
                'album': ['Compilation'],
                'isrc': ['JPPO00001002'],
                'qobuzalbumid': ['compilation-1'],
            }, object(), 180000)

        with patch('extras.telegram_bot.src.qobuz_metadata_mapping._collect_tags', side_effect=collect):
            results = apply_musicbrainz_mapping_to_files(
                [Path('native_artist.flac'), Path('roman_artist.flac')],
                dry_run=True,
                sleep_seconds=0,
            )

        self.assertNotIn('artist', results[1].changed_fields)
        self.assertIn(results[1].skipped_reason, {'no_recording', 'no_better_musicbrainz_value'})


    def test_ai_filter_receives_current_album_for_album_replacement(self):
        from unittest.mock import patch
        from extras.telegram_bot.src.qobuz_metadata_mapping import apply_musicbrainz_mapping_to_file

        def collect(path):
            return ({
                'title': ['Magic'],
                'artist': ['Spitz'],
                'albumartist': ['Spitz'],
                'album': ['Namaewotsuketeyaru'],
                'isrc': ['JPPO00000001'],
                'qobuzalbumid': ['album-1'],
            }, object(), 180000)

        def fake_filter(current, changed_fields, context=None):
            self.assertEqual(current['album'], 'Namaewotsuketeyaru')
            self.assertEqual(changed_fields['album'], ('Namaewotsuketeyaru', '名前をつけてやる'))
            return {'album': changed_fields['album']}

        with patch('extras.telegram_bot.src.qobuz_metadata_mapping._collect_tags', side_effect=collect), \
             patch('extras.telegram_bot.src.qobuz_metadata_mapping.ai_metadata_enabled', return_value=True), \
             patch('extras.telegram_bot.src.qobuz_metadata_mapping.filter_changed_fields_with_ai', side_effect=fake_filter):
            result = apply_musicbrainz_mapping_to_file(
                Path('song.flac'),
                fetcher=lambda isrc: [MusicBrainzRecording(title='魔法', artist='スピッツ', artist_sort='Spitz', album='名前をつけてやる', length_ms=180000)],
                dry_run=True,
            )

        self.assertEqual(result.changed_fields['album'], ('Namaewotsuketeyaru', '名前をつけてやる'))
        self.assertIn('+ai', result.matched_reason)



    def test_ai_album_fallback_can_propose_native_album_without_musicbrainz_album(self):
        from unittest.mock import patch
        from extras.telegram_bot.src.qobuz_metadata_mapping import apply_musicbrainz_mapping_to_files

        def collect(path):
            return ({
                'title': ['ハチミツ'],
                'artist': ['Spitz'],
                'albumartist': ['Spitz'],
                'album': ['Hachimitsu'],
                'isrc': ['JPPO00262850'],
                'qobuzalbumid': ['ngxrvrsfmlh2a'],
            }, object(), 187000)

        def fake_ai(current, track_titles, context=None):
            self.assertEqual(current['album'], 'Hachimitsu')
            self.assertIn('ハチミツ', track_titles)
            self.assertEqual(context['qobuz_album_id'], 'ngxrvrsfmlh2a')
            return {'album': ('Hachimitsu', 'ハチミツ')}

        with patch('extras.telegram_bot.src.qobuz_metadata_mapping._collect_tags', side_effect=collect), \
             patch('extras.telegram_bot.src.qobuz_metadata_mapping.ai_metadata_enabled', return_value=True), \
             patch('extras.telegram_bot.src.qobuz_metadata_mapping.fetch_musicbrainz_recordings', return_value=[
                 MusicBrainzRecording(title='ハチミツ', artist='スピッツ', artist_sort='Spitz', album=None, length_ms=187000)
             ]), \
             patch('extras.telegram_bot.src.qobuz_metadata_mapping.ai_album_metadata_decision', side_effect=fake_ai):
            results = apply_musicbrainz_mapping_to_files([Path('01 - ハチミツ.flac')], dry_run=True, sleep_seconds=0)

        self.assertEqual(results[0].changed_fields.get('album'), ('Hachimitsu', 'ハチミツ'))
        self.assertNotIn('artist', results[0].changed_fields)
        self.assertNotIn('albumartist', results[0].changed_fields)

    def test_parse_musicbrainz_release_tracks_uses_native_track_titles(self):
        payload = {
            'id': 'release-1',
            'title': 'ハヤブサ',
            'artist-credit': [{'artist': {'name': 'スピッツ', 'sort-name': 'Spitz'}}],
            'media': [{
                'position': 1,
                'tracks': [
                    {'number': '1', 'title': '今', 'length': 116000},
                    {'number': '2', 'title': '放浪カモメはどこまでも album mix', 'length': 182000},
                ],
            }],
        }

        tracks = parse_musicbrainz_release_tracks(payload)

        self.assertEqual(tracks[0].title, '今')
        self.assertEqual(tracks[0].album, 'ハヤブサ')
        self.assertEqual(tracks[0].artist, 'スピッツ')
        self.assertEqual(tracks[0].artist_sort, 'Spitz')
        self.assertEqual(tracks[1].track_number, 2)

    def test_choose_release_track_prefers_track_number_for_spitz_album(self):
        tracks = [
            MusicBrainzReleaseTrack(title='今', album='ハヤブサ', artist='スピッツ', artist_sort='Spitz', track_number=1, disc_number=1),
            MusicBrainzReleaseTrack(title='いろは', album='ハヤブサ', artist='スピッツ', artist_sort='Spitz', track_number=3, disc_number=1),
        ]

        chosen, reason = choose_musicbrainz_release_track(tracks, track_number=3, disc_number=1)

        self.assertEqual(chosen.title, 'いろは')
        self.assertEqual(reason, 'release_track_number')

    def test_build_summary_counts_changed_skipped_failed(self):
        results = [
            SimpleNamespace(changed=True, failed=False),
            SimpleNamespace(changed=False, failed=False),
            SimpleNamespace(changed=False, failed=True),
        ]
        self.assertEqual(build_qobuz_mapping_summary(results), '元数据优化：已修改 1，跳过 1，失败 1')


if __name__ == '__main__':
    unittest.main()

class QobuzMusicBrainzPersistentCacheTest(unittest.TestCase):
    def test_persistent_cache_round_trips_recordings(self):
        import tempfile
        from pathlib import Path
        from extras.telegram_bot.src.qobuz_metadata_mapping import (
            MusicBrainzRecording,
            load_musicbrainz_recordings_from_cache,
            store_musicbrainz_recordings_in_cache,
        )

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / 'mb-cache.sqlite3'
            recordings = [MusicBrainzRecording(title='優しいあの子', artist='スピッツ', artist_sort='Spitz', album='見っけ', length_ms=204466, recording_id='rec-1')]

            store_musicbrainz_recordings_in_cache('JPPO01900972', recordings, db_path=db_path, ttl_seconds=3600)
            cached = load_musicbrainz_recordings_from_cache('JPPO01900972', db_path=db_path, ttl_seconds=3600)

            self.assertEqual(cached, recordings)

    def test_apply_mapping_uses_persistent_cache_without_fetching_again(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from extras.telegram_bot.src.qobuz_metadata_mapping import (
            MusicBrainzRecording,
            apply_musicbrainz_mapping_to_file,
            store_musicbrainz_recordings_in_cache,
        )

        def collect(path):
            return ({
                'title': ['Yasashii Anoko'],
                'artist': ['Spitz'],
                'albumartist': ['Spitz'],
                'album': ['見っけ'],
                'isrc': ['JPPO01900972'],
                'tracknumber': ['2'],
            }, object(), 204466)

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / 'mb-cache.sqlite3'
            store_musicbrainz_recordings_in_cache('JPPO01900972', [
                MusicBrainzRecording(title='優しいあの子', artist='スピッツ', artist_sort='Spitz', album='見っけ', length_ms=204466, recording_id='rec-1')
            ], db_path=db_path, ttl_seconds=3600)
            with patch('extras.telegram_bot.src.qobuz_metadata_mapping._collect_tags', side_effect=collect), \
                 patch('extras.telegram_bot.src.qobuz_metadata_mapping.musicbrainz_cache_db_path', return_value=db_path):
                result = apply_musicbrainz_mapping_to_file(Path('song.flac'), fetcher=lambda isrc: (_ for _ in ()).throw(AssertionError('network fetch should not run')), dry_run=True)

        self.assertEqual(result.changed_fields.get('title'), ('Yasashii Anoko', '優しいあの子'))

class QobuzCollaboratorMetadataTest(unittest.TestCase):
    def test_collaborator_recording_updates_track_artist_but_keeps_albumartist(self):
        from pathlib import Path
        from unittest.mock import patch
        from extras.telegram_bot.src.qobuz_metadata_mapping import MusicBrainzRecording, apply_musicbrainz_mapping_to_file

        def collect(path):
            return ({
                'title': ['JANE DOE'],
                'artist': ['Kenshi Yonezu'],
                'albumartist': ['Kenshi Yonezu'],
                'album': ['JANE DOE'],
                'isrc': ['JPU902502822'],
                'tracknumber': ['1'],
                'discnumber': ['1'],
                'qobuztrackid': ['357693443'],
                'qobuzalbumid': ['df2jwq6zabs9a'],
            }, object(), 235000)

        with patch('extras.telegram_bot.src.qobuz_metadata_mapping._collect_tags', side_effect=collect), \
             patch('extras.telegram_bot.src.qobuz_metadata_mapping.fetch_qobuz_album_main_artists', return_value=None):
            result = apply_musicbrainz_mapping_to_file(
                Path('01 - JANE DOE.flac'),
                fetcher=lambda isrc: [MusicBrainzRecording(
                    title='JANE DOE',
                    artist='米津玄師, 宇多田ヒカル',
                    artist_sort='Yonezu, Kenshi, Utada, Hikaru',
                    album=None,
                    length_ms=235946,
                    recording_id='79943016-2bbb-4126-8f15-b546d5d1ec47',
                )],
                dry_run=True,
            )

        self.assertEqual(result.changed_fields.get('artist'), ('Kenshi Yonezu', '米津玄師, 宇多田ヒカル'))
        self.assertNotIn('albumartist', result.changed_fields)


    def test_qobuz_main_artists_update_albumartist_for_collaborator_album(self):
        from pathlib import Path
        from unittest.mock import patch
        from extras.telegram_bot.src.qobuz_metadata_mapping import MusicBrainzRecording, apply_musicbrainz_mapping_to_file

        def collect(path):
            return ({
                'title': ['JANE DOE'],
                'artist': ['Kenshi Yonezu'],
                'albumartist': ['Kenshi Yonezu'],
                'album': ['JANE DOE'],
                'isrc': ['JPU902502822'],
                'tracknumber': ['1'],
                'discnumber': ['1'],
                'qobuztrackid': ['357693443'],
                'qobuzalbumid': ['df2jwq6zabs9a'],
            }, object(), 235000)

        with patch('extras.telegram_bot.src.qobuz_metadata_mapping._collect_tags', side_effect=collect), \
             patch('extras.telegram_bot.src.qobuz_metadata_mapping.fetch_qobuz_album_main_artists', return_value='米津玄師, 宇多田ヒカル', create=True):
            result = apply_musicbrainz_mapping_to_file(
                Path('01 - JANE DOE.flac'),
                fetcher=lambda isrc: [MusicBrainzRecording(
                    title='JANE DOE',
                    artist='米津玄師, 宇多田ヒカル',
                    artist_sort='Yonezu, Kenshi, Utada, Hikaru',
                    album=None,
                    length_ms=235946,
                    recording_id='79943016-2bbb-4126-8f15-b546d5d1ec47',
                )],
                dry_run=True,
            )

        self.assertEqual(result.changed_fields.get('artist'), ('Kenshi Yonezu', '米津玄師, 宇多田ヒカル'))
        self.assertEqual(result.changed_fields.get('albumartist'), ('Kenshi Yonezu', '米津玄師, 宇多田ヒカル'))


    def test_high_confidence_collaborator_change_skips_ai_veto(self):
        from pathlib import Path
        from unittest.mock import patch
        from extras.telegram_bot.src.qobuz_metadata_mapping import MusicBrainzRecording, apply_musicbrainz_mapping_to_file

        def collect(path):
            return ({
                'title': ['JANE DOE'],
                'artist': ['Kenshi Yonezu'],
                'albumartist': ['Kenshi Yonezu'],
                'album': ['JANE DOE'],
                'isrc': ['JPU902502822'],
                'tracknumber': ['1'],
                'discnumber': ['1'],
                'qobuztrackid': ['357693443'],
                'qobuzalbumid': ['df2jwq6zabs9a'],
            }, object(), 235000)

        with patch('extras.telegram_bot.src.qobuz_metadata_mapping._collect_tags', side_effect=collect), \
             patch('extras.telegram_bot.src.qobuz_metadata_mapping.fetch_qobuz_album_main_artists', return_value=None), \
             patch('extras.telegram_bot.src.qobuz_metadata_mapping.ai_metadata_enabled', return_value=True), \
             patch('extras.telegram_bot.src.qobuz_metadata_mapping.filter_changed_fields_with_ai', return_value={}) as ai_filter:
            result = apply_musicbrainz_mapping_to_file(
                Path('01 - JANE DOE.flac'),
                fetcher=lambda isrc: [MusicBrainzRecording(
                    title='JANE DOE',
                    artist='米津玄師, 宇多田ヒカル',
                    artist_sort='Yonezu, Kenshi, Utada, Hikaru',
                    album=None,
                    length_ms=235946,
                    recording_id='79943016-2bbb-4126-8f15-b546d5d1ec47',
                )],
                dry_run=True,
            )

        ai_filter.assert_not_called()
        self.assertEqual(result.changed_fields.get('artist'), ('Kenshi Yonezu', '米津玄師, 宇多田ヒカル'))
        self.assertNotIn('albumartist', result.changed_fields)
