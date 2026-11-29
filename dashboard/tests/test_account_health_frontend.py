from pathlib import Path
import unittest

BASE = Path('/opt/amd-dashboard')

class AccountHealthFrontendTest(unittest.TestCase):
    def test_homepage_has_account_health_mount(self):
        html = (BASE / 'static/index.html').read_text()
        self.assertIn('id="accountHealth"', html)
        self.assertIn('账号可用性', html)

    def test_app_js_fetches_and_renders_account_health(self):
        js = (BASE / 'static/app.js').read_text()
        self.assertIn('let ACCOUNT_HEALTH', js)
        self.assertIn('function renderAccountHealth', js)
        self.assertIn("fetchJsonWithTimeout('/api/account-health", js)
        self.assertIn('ACCOUNT_HEALTH_FETCH_TIMEOUT_MS', js)
        self.assertIn('loadAccountHealth(false)', js)
        self.assertIn('function accountExpiryText', js)
        self.assertIn('过期：', js)

if __name__ == '__main__':
    unittest.main()
