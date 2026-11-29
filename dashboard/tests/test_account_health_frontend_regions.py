from pathlib import Path
import unittest

JS = Path('/opt/amd-dashboard/static/app.js').read_text()

class AccountHealthFrontendRegionsTest(unittest.TestCase):
    def test_frontend_renders_account_items_without_wrapper_words(self):
        self.assertIn('function accountHealthRows', JS)
        self.assertIn('accountHealthRows(key, item)', JS)
        self.assertNotIn('全区服共享账号', JS)
        self.assertIn('账号', JS)
        self.assertNotIn('wrapper online', JS)

    def test_frontend_renders_qobuz_regions_and_expiry(self):
        self.assertIn('item.region || item.scope', JS)
        self.assertIn('accountExpiryText(item)', JS)
        self.assertIn('regions.join', JS)
        self.assertIn('个账号', JS)
        self.assertIn('item.error', JS)

if __name__ == '__main__':
    unittest.main()
