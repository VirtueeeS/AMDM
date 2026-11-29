import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.metadata import SongMetadata
from src.metadata_mapping import ResolvedMetadata, resolve_display_metadata


def make_song(
    song_id='song-1',
    title='Kawayo',
    artist='Nakiri Ayame',
    album='Kawayo - Single',
    album_artist='Nakiri Ayame',
    album_id='album-1',
    upc='4582622508530',
    isrc='JPV752207103',
    track=1,
    disc=1,
    duration=200000,
):
    return SimpleNamespace(
        id=song_id,
        attributes=SimpleNamespace(
            name=title,
            artistName=artist,
            albumName=album,
            isrc=isrc,
            trackNumber=track,
            discNumber=disc,
            durationInMillis=duration,
        ),
        relationships=SimpleNamespace(
            albums=SimpleNamespace(
                data=[
                    SimpleNamespace(
                        id=album_id,
                        attributes=SimpleNamespace(
                            artistName=album_artist,
                            upc=upc,
                            name=album,
                        ),
                    )
                ]
            )
        ),
    )


def make_album(
    album_id='album-1',
    name='Kawayo - Single',
    artist='Nakiri Ayame',
    upc='4582622508530',
    tracks=None,
):
    tracks = tracks or []
    return SimpleNamespace(
        data=[
            SimpleNamespace(
                id=album_id,
                attributes=SimpleNamespace(
                    name=name,
                    artistName=artist,
                    upc=upc,
                ),
                relationships=SimpleNamespace(
                    tracks=SimpleNamespace(data=tracks)
                ),
            )
        ]
    )


class MetadataMappingTests(unittest.IsolatedAsyncioTestCase):
    async def test_resolve_display_metadata_prefers_same_song_id_on_target_storefront(self):
        source_song = make_song()
        source_album = make_album(tracks=[source_song])
        target_song = make_song(title='かわ世', artist='百鬼あやめ', album='かわ世 - Single', album_artist='百鬼あやめ')
        target_album = make_album(name='かわ世 - Single', artist='百鬼あやめ', tracks=[target_song])

        api = SimpleNamespace(
            song_exist=AsyncMock(return_value=True),
            get_song_info=AsyncMock(return_value=target_song),
            get_album_info=AsyncMock(return_value=target_album),
            album_exist=AsyncMock(),
            get_album_by_upc=AsyncMock(),
        )

        resolved = await resolve_display_metadata(
            api=api,
            source_song=source_song,
            source_album=source_album,
            source_storefront='cn',
            target_storefront='jp',
            target_language='ja',
        )

        self.assertIsInstance(resolved, ResolvedMetadata)
        self.assertEqual(resolved.strategy, 'song_id')
        self.assertEqual(resolved.track_match, 'song_id')
        self.assertEqual(resolved.song.attributes.name, 'かわ世')
        self.assertEqual(resolved.album.data[0].attributes.name, 'かわ世 - Single')
        api.song_exist.assert_awaited_once_with('song-1', 'jp')

    async def test_resolve_display_metadata_falls_back_to_album_upc_and_isrc(self):
        source_song = make_song(song_id='song-cn', album_id='album-cn')
        source_album = make_album(album_id='album-cn', tracks=[source_song])
        target_track = make_song(song_id='song-jp', title='かわ世', artist='百鬼あやめ', album='かわ世 - Single', album_artist='百鬼あやめ', album_id='album-jp')
        target_album = make_album(album_id='album-jp', name='かわ世 - Single', artist='百鬼あやめ', tracks=[target_track])

        api = SimpleNamespace(
            song_exist=AsyncMock(return_value=False),
            get_song_info=AsyncMock(),
            get_album_info=AsyncMock(return_value=target_album),
            album_exist=AsyncMock(return_value=False),
            get_album_by_upc=AsyncMock(return_value={'data': [{'id': 'album-jp'}]}),
        )

        resolved = await resolve_display_metadata(
            api=api,
            source_song=source_song,
            source_album=source_album,
            source_storefront='cn',
            target_storefront='jp',
            target_language='ja',
        )

        self.assertEqual(resolved.strategy, 'album_upc')
        self.assertEqual(resolved.track_match, 'isrc')
        self.assertEqual(resolved.song.id, 'song-jp')
        api.get_album_by_upc.assert_awaited_once_with('4582622508530', 'jp')

    async def test_resolve_display_metadata_uses_disc_and_track_when_isrc_missing(self):
        source_song = make_song(isrc=None, track=3, disc=2, duration=240000)
        source_album = make_album(tracks=[source_song])
        target_track = make_song(song_id='song-jp', title='夜に駆ける', artist='YOASOBI', album='夜に駆ける', album_artist='YOASOBI', isrc='DIFFERENT', track=3, disc=2, duration=180000)
        target_album = make_album(album_id='album-jp', name='夜に駆ける', artist='YOASOBI', tracks=[target_track])

        api = SimpleNamespace(
            song_exist=AsyncMock(return_value=False),
            get_song_info=AsyncMock(),
            get_album_info=AsyncMock(return_value=target_album),
            album_exist=AsyncMock(return_value=True),
            get_album_by_upc=AsyncMock(),
        )

        resolved = await resolve_display_metadata(
            api=api,
            source_song=source_song,
            source_album=source_album,
            source_storefront='cn',
            target_storefront='jp',
            target_language='ja',
        )

        self.assertEqual(resolved.strategy, 'album_id')
        self.assertEqual(resolved.track_match, 'disc_track')
        self.assertEqual(resolved.song.attributes.name, '夜に駆ける')

    async def test_resolve_display_metadata_uses_duration_as_last_fallback(self):
        source_song = make_song(isrc=None, track=9, disc=1, duration=181500)
        source_album = make_album(tracks=[source_song])
        near = make_song(song_id='song-jp-near', title='群青', artist='YOASOBI', album='群青', album_artist='YOASOBI', isrc='X', track=1, disc=1, duration=181000)
        far = make_song(song_id='song-jp-far', title='アンコール', artist='YOASOBI', album='アンコール', album_artist='YOASOBI', isrc='Y', track=2, disc=1, duration=190000)
        target_album = make_album(album_id='album-jp', name='YOASOBI', artist='YOASOBI', tracks=[far, near])

        api = SimpleNamespace(
            song_exist=AsyncMock(return_value=False),
            get_song_info=AsyncMock(),
            get_album_info=AsyncMock(return_value=target_album),
            album_exist=AsyncMock(return_value=True),
            get_album_by_upc=AsyncMock(),
        )

        resolved = await resolve_display_metadata(
            api=api,
            source_song=source_song,
            source_album=source_album,
            source_storefront='cn',
            target_storefront='jp',
            target_language='ja',
            duration_tolerance_ms=2000,
        )

        self.assertEqual(resolved.track_match, 'duration')
        self.assertEqual(resolved.song.id, 'song-jp-near')

    async def test_resolve_display_metadata_returns_none_when_no_match_found(self):
        source_song = make_song(isrc=None, upc=None)
        source_album = make_album(upc=None, tracks=[source_song])

        api = SimpleNamespace(
            song_exist=AsyncMock(return_value=False),
            get_song_info=AsyncMock(),
            get_album_info=AsyncMock(),
            album_exist=AsyncMock(return_value=False),
            get_album_by_upc=AsyncMock(return_value=None),
        )

        resolved = await resolve_display_metadata(
            api=api,
            source_song=source_song,
            source_album=source_album,
            source_storefront='cn',
            target_storefront='jp',
            target_language='ja',
        )

        self.assertIsNone(resolved)

    def test_song_metadata_apply_display_overrides_only_replaces_display_fields(self):
        meta = SongMetadata(
            song_id='song-cn',
            title='Kawayo',
            track='Kawayo',
            artist='Nakiri Ayame',
            album='Kawayo - Single',
            album_artist='Nakiri Ayame',
            album_id='album-cn',
            artist_id='artist-cn',
        )
        target_song = make_song(song_id='song-jp', title='かわ世', artist='百鬼あやめ', album='かわ世 - Single', album_artist='百鬼あやめ', album_id='album-jp')
        target_album = make_album(album_id='album-jp', name='かわ世 - Single', artist='百鬼あやめ', tracks=[target_song])

        meta.apply_display_overrides(target_song, target_album, ['title', 'artist', 'album', 'album_artist'])

        self.assertEqual(meta.title, 'かわ世')
        self.assertEqual(meta.track, 'かわ世')
        self.assertEqual(meta.artist, '百鬼あやめ')
        self.assertEqual(meta.album, 'かわ世 - Single')
        self.assertEqual(meta.album_artist, '百鬼あやめ')
        self.assertEqual(meta.song_id, 'song-cn')
        self.assertEqual(meta.album_id, 'album-cn')
        self.assertEqual(meta.artist_id, 'artist-cn')

    def test_smart_artist_keeps_chinese_source_over_english_candidate(self):
        source_song = make_song(artist='后海大鲨鱼', album_artist='后海大鲨鱼')
        source_album = make_album(artist='后海大鲨鱼', tracks=[source_song])
        us_song = make_song(artist='Queen Sea Big Shark', album_artist='Queen Sea Big Shark')
        us_album = make_album(artist='Queen Sea Big Shark', tracks=[us_song])
        cn_song = make_song(artist='后海大鲨鱼', album_artist='后海大鲨鱼')
        cn_album = make_album(artist='后海大鲨鱼', tracks=[cn_song])
        cfg = SimpleNamespace(artistMode='smart', albumArtistMode='smart')
        candidates = [
            ResolvedMetadata('US', 'album_id', 'isrc', us_song, us_album),
            ResolvedMetadata('CN', 'album_id', 'isrc', cn_song, cn_album),
        ]

        from src.metadata_mapping import _choose_field
        artist, artist_source, artist_reason = _choose_field('artist', source_song, source_album, cfg, candidates)
        album_artist, album_artist_source, album_artist_reason = _choose_field('album_artist', source_song, source_album, cfg, candidates)

        self.assertEqual(artist, '后海大鲨鱼')
        self.assertEqual(album_artist, '后海大鲨鱼')
        self.assertIn(artist_source, ('source', 'CN'))
        self.assertIn(album_artist_source, ('source', 'CN'))
        self.assertNotEqual(artist, 'Queen Sea Big Shark')
        self.assertNotEqual(album_artist, 'Queen Sea Big Shark')

    def test_smart_artist_keeps_native_source_when_only_jp_katakana_and_latin_exist(self):
        source_song = make_song(artist='后海大鲨鱼', album_artist='后海大鲨鱼')
        source_album = make_album(artist='后海大鲨鱼', tracks=[source_song])
        jp_song = make_song(artist='クイーン・シー・ビッグ・シャーク', album_artist='クイーン・シー・ビッグ・シャーク')
        jp_album = make_album(artist='クイーン・シー・ビッグ・シャーク', tracks=[jp_song])
        us_song = make_song(artist='Queen Sea Big Shark', album_artist='Queen Sea Big Shark')
        us_album = make_album(artist='Queen Sea Big Shark', tracks=[us_song])
        cfg = SimpleNamespace(artistMode='smart', albumArtistMode='smart')
        candidates = [
            ResolvedMetadata('JP', 'album_id', 'isrc', jp_song, jp_album),
            ResolvedMetadata('US', 'album_id', 'isrc', us_song, us_album),
        ]

        from src.metadata_mapping import _choose_field
        artist, artist_source, artist_reason = _choose_field('artist', source_song, source_album, cfg, candidates)
        album_artist, album_artist_source, album_artist_reason = _choose_field('album_artist', source_song, source_album, cfg, candidates)

        self.assertEqual(artist, '后海大鲨鱼')
        self.assertEqual(album_artist, '后海大鲨鱼')
        self.assertEqual(artist_source, 'source')
        self.assertEqual(album_artist_source, 'source')
        self.assertIn('native', artist_reason)
        self.assertIn('native', album_artist_reason)

    def test_smart_artist_prefers_chinese_candidate_over_latin_when_jp_is_katakana(self):
        source_song = make_song(artist='Queen Sea Big Shark', album_artist='Queen Sea Big Shark')
        source_album = make_album(artist='Queen Sea Big Shark', tracks=[source_song])
        jp_song = make_song(artist='クイーン・シー・ビッグ・シャーク', album_artist='クイーン・シー・ビッグ・シャーク')
        jp_album = make_album(artist='クイーン・シー・ビッグ・シャーク', tracks=[jp_song])
        us_song = make_song(artist='Queen Sea Big Shark', album_artist='Queen Sea Big Shark')
        us_album = make_album(artist='Queen Sea Big Shark', tracks=[us_song])
        cn_song = make_song(artist='后海大鲨鱼', album_artist='后海大鲨鱼')
        cn_album = make_album(artist='后海大鲨鱼', tracks=[cn_song])
        cfg = SimpleNamespace(artistMode='smart', albumArtistMode='smart')
        candidates = [
            ResolvedMetadata('JP', 'album_id', 'isrc', jp_song, jp_album),
            ResolvedMetadata('US', 'album_id', 'isrc', us_song, us_album),
            ResolvedMetadata('CN', 'album_id', 'isrc', cn_song, cn_album),
        ]

        from src.metadata_mapping import _choose_field
        artist, artist_source, artist_reason = _choose_field('artist', source_song, source_album, cfg, candidates)
        album_artist, album_artist_source, album_artist_reason = _choose_field('album_artist', source_song, source_album, cfg, candidates)

        self.assertEqual(artist, '后海大鲨鱼')
        self.assertEqual(album_artist, '后海大鲨鱼')
        self.assertEqual(artist_source, 'CN')
        self.assertEqual(album_artist_source, 'CN')
        self.assertIn('native', artist_reason)
        self.assertIn('native', album_artist_reason)

    def test_ai_filter_keeps_official_latin_artist_but_allows_native_album(self):
        from unittest.mock import patch
        from src.metadata_mapping import apply_ai_metadata_filter

        values = {
            'artist': 'スピッツ',
            'album_artist': 'スピッツ',
            'album': '名前をつけてやる',
            'title': '魔法',
        }
        sources = {field: 'JP' for field in values}
        reasons = {field: 'native_title_or_album' for field in values}

        def fake_filter(current, changed_fields, context=None):
            self.assertEqual(current['artist'], 'Spitz')
            self.assertEqual(current['album'], 'Namaewotsuketeyaru')
            self.assertEqual(changed_fields['artist'], ('Spitz', 'スピッツ'))
            self.assertEqual(changed_fields['album'], ('Namaewotsuketeyaru', '名前をつけてやる'))
            return {
                'album': changed_fields['album'],
                'title': changed_fields['title'],
            }

        with patch('src.metadata_mapping.ai_metadata_enabled', return_value=True), \
             patch('src.metadata_mapping.filter_changed_fields_with_ai', side_effect=fake_filter):
            filtered_values, filtered_sources, filtered_reasons = apply_ai_metadata_filter(
                source_song=make_song(title='Magic', artist='Spitz', album='Namaewotsuketeyaru', album_artist='Spitz'),
                source_album=make_album(name='Namaewotsuketeyaru', artist='Spitz'),
                values=values,
                sources=sources,
                reasons=reasons,
                context={'storefronts': 'JP,US'},
            )

        self.assertNotIn('artist', filtered_values)
        self.assertNotIn('album_artist', filtered_values)
        self.assertEqual(filtered_values['album'], '名前をつけてやる')
        self.assertEqual(filtered_values['title'], '魔法')
        self.assertEqual(filtered_sources['album'], 'JP+AI')
        self.assertEqual(filtered_reasons['album'], 'native_title_or_album+ai')

    def test_ai_filter_is_fail_open_for_am_metadata(self):
        from unittest.mock import patch
        from src.metadata_mapping import apply_ai_metadata_filter

        values = {'title': 'かわ世'}
        sources = {'title': 'JP'}
        reasons = {'title': 'native_title_or_album'}

        with patch('src.metadata_mapping.ai_metadata_enabled', return_value=True), \
             patch('src.metadata_mapping.filter_changed_fields_with_ai', side_effect=RuntimeError('timeout')):
            filtered_values, filtered_sources, filtered_reasons = apply_ai_metadata_filter(
                source_song=make_song(title='Kawayo'),
                source_album=make_album(),
                values=values,
                sources=sources,
                reasons=reasons,
            )

        self.assertEqual(filtered_values, values)
        self.assertEqual(filtered_sources['title'], 'JP')
        self.assertEqual(filtered_reasons['title'], 'native_title_or_album+ai_failed:RuntimeError')


if __name__ == '__main__':
    unittest.main()
