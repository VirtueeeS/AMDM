import unittest

from extras.telegram_bot.src.metadata_progress import format_metadata_mapping_summary


class MetadataProgressSummaryTest(unittest.TestCase):
    def test_format_metadata_mapping_summary_uses_compact_single_region(self):
        self.assertEqual(format_metadata_mapping_summary({'title': 'JP', 'artist': 'JP'}, 'auto'), '\u5143\u6570\u636e\uff1aJP')

    def test_format_metadata_mapping_summary_shows_mixed_field_sources(self):
        self.assertEqual(
            format_metadata_mapping_summary({'title': 'JP', 'artist': 'CN', 'album': 'US'}, 'auto'),
            '\u5143\u6570\u636e\uff1atitle=JP, artist=CN, album=US'
        )

    def test_format_metadata_mapping_summary_shows_off_before_mapping_result(self):
        self.assertEqual(format_metadata_mapping_summary(None, 'off'), '\u5143\u6570\u636e\uff1a\u5173\u95ed')


if __name__ == '__main__':
    unittest.main()
