import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from extras.telegram_bot.src.artist_link_filter import (
    classify_artist_album,
    filter_qobuz_artist_albums,
    format_skipped_artist_albums,
    qobuz_album_url,
    should_download_am_artist_album,
)


def album_info(name="ハチミツ", artist="Spitz", tracks=None):
    tracks = tracks or []
    return SimpleNamespace(data=[SimpleNamespace(
        id="am-album-1",
        attributes=SimpleNamespace(name=name, artistName=artist),
        relationships=SimpleNamespace(tracks=SimpleNamespace(data=tracks)),
    )])


def track(title="Song", artist="Spitz"):
    return SimpleNamespace(attributes=SimpleNamespace(name=title, artistName=artist))


class ArtistLinkFilterTest(unittest.TestCase):
    def test_hard_filter_accepts_same_album_artist(self):
        decision = classify_artist_album(
            target_artist="Spitz",
            album_title="ハチミツ",
            album_artist="Spitz",
            track_artists=["Spitz"],
        )
        self.assertEqual(decision.classification, "main_artist")

    def test_hard_filter_accepts_native_same_album_artist(self):
        decision = classify_artist_album(
            target_artist="ヨルシカ",
            album_title="晴る",
            album_artist="ヨルシカ",
            track_artists=["ヨルシカ"],
        )
        self.assertEqual(decision.classification, "main_artist")

    def test_hard_filter_skips_feat_or_different_album_artist(self):
        decision = classify_artist_album(
            target_artist="Spitz",
            album_title="Wise Wave Freestyle (feat. LC & Spitz)",
            album_artist="Sadyko",
            track_artists=["Sadyko", "LC", "Spitz"],
        )
        self.assertEqual(decision.classification, "collaboration")
        self.assertIn("albumartist", decision.reason)

    def test_ai_can_accept_uncertain_album_only_when_confident(self):
        with patch("extras.telegram_bot.src.artist_link_filter.ai_metadata_enabled", return_value=True), \
             patch("extras.telegram_bot.src.artist_link_filter.call_anthropic_metadata_decider", return_value=json.dumps({
                 "classification": "main_artist",
                 "confidence": 0.92,
                 "reason": "official discography album",
             })):
            decision = classify_artist_album(
                target_artist="Spitz",
                album_title="Mystery Album",
                album_artist="",
                track_artists=["Spitz"],
            )
        self.assertEqual(decision.classification, "main_artist")
        self.assertIn("AI", decision.reason)

    def test_am_artist_album_filter_skips_non_target_before_tracks_are_added(self):
        ok, reason = should_download_am_artist_album(
            target_artist_name="Spitz",
            album_info=album_info("Wise Wave Freestyle", "Sadyko", [track("Wise Wave", "Sadyko")]),
        )
        self.assertFalse(ok)
        self.assertIn("albumartist", reason)

    def test_am_artist_album_filter_accepts_target_album(self):
        ok, reason = should_download_am_artist_album(
            target_artist_name="Spitz",
            album_info=album_info("ハチミツ", "Spitz", [track("ロビンソン", "Spitz")]),
        )
        self.assertTrue(ok)
        self.assertIn("匹配", reason)

    def test_qobuz_artist_album_filter_returns_download_and_skip_lists(self):
        plan = {
            "artist": {"id": "744481", "name": "Spitz"},
            "albums": [
                {"id": "main1", "title": "ハチミツ", "artist": {"id": "744481", "name": "Spitz"}},
                {"id": "collab1", "title": "Wise Wave Freestyle (feat. LC & Spitz)", "artist": {"id": "999", "name": "Sadyko"}, "artists": [{"id": "744481", "name": "Spitz", "roles": ["performer"]}]},
            ],
        }
        accepted, skipped = filter_qobuz_artist_albums(plan)
        self.assertEqual([item["id"] for item in accepted], ["main1"])
        self.assertEqual(skipped[0]["id"], "collab1")
        self.assertIn("albumartist", skipped[0]["reason"])



    def test_qobuz_artist_album_filter_skips_wrong_genre_same_qobuz_artist_id_noise(self):
        plan = {
            "artist": {"id": "744481", "name": "Spitz"},
            "albums": [
                {
                    "id": "ngxrvrsfmlh2a",
                    "title": "Hachimitsu",
                    "artist": {"id": "744481", "name": "Spitz"},
                    "label": {"name": "Universal Music LLC"},
                    "genre": {"name": "J-Pop"},
                    "parental_warning": False,
                },
                {"id": "nfrlka05zwvlb", "title": "Fake Fur", "artist": {"id": "744481", "name": "Spitz"}, "label": {"name": "Universal Music LLC"}, "genre": {"name": "J-Pop"}},
                {"id": "si0fgub7kqa7a", "title": "Indigo Chiheisen", "artist": {"id": "744481", "name": "Spitz"}, "label": {"name": "Universal Music LLC"}, "genre": {"name": "J-Pop"}},
                {
                    "id": "sw9xsqr4t9zec",
                    "title": "Check My Swag",
                    "artist": {"id": "744481", "name": "Spitz"},
                    "label": {"name": "Bethelook"},
                    "genre": {"name": "Hip-Hop/Rap"},
                    "parental_warning": True,
                },
                {
                    "id": "apologies1",
                    "title": "Apologies",
                    "artist": {"id": "744481", "name": "Spitz"},
                    "label": {"name": "DJBRECORDS"},
                    "genre": {"name": "Hip-Hop/Rap"},
                    "parental_warning": False,
                },
            ],
        }
        accepted, skipped = filter_qobuz_artist_albums(plan)
        self.assertEqual([item["id"] for item in accepted], ["ngxrvrsfmlh2a", "nfrlka05zwvlb", "si0fgub7kqa7a"])
        self.assertEqual([item["id"] for item in skipped], ["sw9xsqr4t9zec", "apologies1"])
        self.assertIn("画像/类型", skipped[0]["reason"])

    def test_qobuz_album_url_falls_back_to_open_album_url(self):
        self.assertEqual(qobuz_album_url({"id": "main1"}), "https://open.qobuz.com/album/main1")
        self.assertEqual(qobuz_album_url({"id": "main1", "url": "https://www.qobuz.com/x/album/y/main1"}), "https://www.qobuz.com/x/album/y/main1")

    def test_skipped_report_is_human_readable(self):
        text = format_skipped_artist_albums([
            {"title": "Wise Wave Freestyle", "artist": "Sadyko", "reason": "albumartist Sadyko != Spitz"},
        ])
        self.assertIn("已跳过未下载", text)
        self.assertIn("Wise Wave Freestyle", text)


if __name__ == "__main__":
    unittest.main()
