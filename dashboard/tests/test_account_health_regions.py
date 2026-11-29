import importlib.util
import unittest

spec = importlib.util.spec_from_file_location('dashboard_app', '/opt/amd-dashboard/app.py')
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)

class AccountHealthRegionsTest(unittest.TestCase):
    def test_sanitize_account_health_hides_am_instance_ids(self):
        payload = {
            'ok': True,
            'accounts': {
                'apple_music': {
                    'ok': True,
                    'regions': ['CN', 'US'],
                    'items': [
                        {'region': 'CN', 'account': '15ff57cd-xxxx', 'status': '可用', 'detail': 'wrapper online', 'expires_at': '2026-12-01'},
                        {'region': 'US', 'account': 'c39c15ee-yyyy', 'status': '可用', 'expires_at': '2026-12-02'},
                    ],
                },
                'qobuz': {'ok': True, 'membership': 'Studio'},
            },
        }
        got = app.sanitize_account_health(payload)
        text = str(got)
        self.assertNotIn('15ff57cd', text)
        self.assertNotIn('wrapper online', text)
        self.assertEqual(got['accounts']['apple_music']['items'][0]['label'], 'CN')
        self.assertEqual(got['accounts']['apple_music']['items'][1]['label'], 'US')
        self.assertEqual(got['accounts']['apple_music']['items'][0]['expires_at'], '2026-12-01')

    def test_sanitize_account_health_keeps_qobuz_regions_and_hides_secrets(self):
        payload = {
            'ok': True,
            'accounts': {
                'qobuz': {
                    'ok': True,
                    'status': '可用',
                    'token': 'secret-token',
                    'email': 'user@example.com',
                    'password': 'secret-password',
                    'user_id': '12345',
                    'items': [
                        {'label': 'US primary', 'region': 'US', 'scope': 'US', 'ok': True, 'status': '可用', 'membership': 'Studio', 'quality': '27', 'expires_at': '2026-10-01', 'token': 'item-token'},
                        {'region': 'FR', 'scope': 'FR', 'ok': False, 'status': '异常', 'expires_at': '2026-11-01', 'email': 'item@example.com', 'error': '401 unauthorized'},
                    ],
                }
            },
        }
        got = app.sanitize_account_health(payload)
        qobuz = got['accounts']['qobuz']
        text = str(got)
        self.assertEqual(len(qobuz['items']), 2)
        self.assertEqual(qobuz['regions'], ['US', 'FR'])
        self.assertEqual(qobuz['items'][0]['scope'], 'US')
        self.assertEqual(qobuz['items'][1]['region'], 'FR')
        self.assertEqual(qobuz['items'][0]['expires_at'], '2026-10-01')
        self.assertNotIn('secret-token', text)
        self.assertNotIn('secret-password', text)
        self.assertNotIn('user@example.com', text)
        self.assertNotIn('item-token', text)
        self.assertNotIn('item@example.com', text)
        self.assertNotIn('12345', text)
        self.assertNotIn('token', text.lower())
        self.assertNotIn('password', text.lower())
        self.assertNotIn('email', text.lower())

if __name__ == '__main__':
    unittest.main()
