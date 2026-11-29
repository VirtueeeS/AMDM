import json
import unittest

from extras.telegram_bot.src.ai_metadata_decider import (
    filter_changed_fields_with_ai,
    parse_ai_metadata_decisions,
)


class AiMetadataDeciderTest(unittest.TestCase):
    def test_parse_ai_metadata_decisions_from_json(self):
        decisions = parse_ai_metadata_decisions(json.dumps({
            "decisions": {
                "artist": {"action": "keep", "value": "Spitz", "confidence": 0.92, "reason": "official_latin_name"},
                "album": {"action": "replace", "value": "名前をつけてやる", "confidence": 0.96, "reason": "romanized_album"},
            }
        }, ensure_ascii=False))
        self.assertEqual(decisions["artist"].action, "keep")
        self.assertEqual(decisions["album"].value, "名前をつけてやる")

    def test_filter_keeps_international_artist_but_allows_album(self):
        changed = {
            "artist": ("Spitz", "スピッツ"),
            "album": ("Namaewotsuketeyaru", "名前をつけてやる"),
        }

        def fake_caller(prompt):
            self.assertIn("Spitz", prompt)
            return json.dumps({
                "decisions": {
                    "artist": {"action": "keep", "value": "Spitz", "confidence": 0.94},
                    "album": {"action": "replace", "value": "名前をつけてやる", "confidence": 0.95},
                }
            }, ensure_ascii=False)

        filtered = filter_changed_fields_with_ai(
            {"artist": "Spitz", "album": "Namaewotsuketeyaru"},
            changed,
            caller=fake_caller,
        )
        self.assertNotIn("artist", filtered)
        self.assertEqual(filtered["album"], ("Namaewotsuketeyaru", "名前をつけてやる"))

    def test_filter_allows_romanized_artist_when_confident(self):
        changed = {"artist": ("Yorushika", "ヨルシカ")}

        def fake_caller(prompt):
            return '{"decisions":{"artist":{"action":"replace","value":"ヨルシカ","confidence":0.91}}}'

        filtered = filter_changed_fields_with_ai(
            {"artist": "Yorushika"},
            changed,
            caller=fake_caller,
        )
        self.assertEqual(filtered["artist"], ("Yorushika", "ヨルシカ"))


if __name__ == "__main__":
    unittest.main()
