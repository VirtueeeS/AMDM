import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from telegram import Update
from telegram.ext import Application
from telegram.request import BaseRequest

from test_login_flow import login, manager
from extras.telegram_bot.src import auth


class OfflineRequest(BaseRequest):
    def __init__(self):
        self.messages = []
        self.challenge = asyncio.Event()

    @property
    def read_timeout(self):
        return 5

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    async def do_request(self, url, method, request_data=None, **kwargs):
        action = url.rsplit('/', 1)[-1]
        if action == 'getMe':
            result = {'id': 999, 'is_bot': True, 'first_name': 'Test', 'username': 'offline_login_bot'}
        elif action in ('sendMessage', 'editMessageText'):
            data = request_data.parameters
            text = data['text']
            self.messages.append(text)
            if '需要双重验证' in text:
                self.challenge.set()
            result = {
                'message_id': data.get('message_id') or len(self.messages),
                'date': 1,
                'chat': {'id': data['chat_id'], 'type': 'private'},
                'text': text,
                'from': {'id': 999, 'is_bot': True, 'first_name': 'Test'},
            }
        else:
            raise AssertionError(f'非预期离线请求：{action}')
        return 200, json.dumps({'ok': True, 'result': result}).encode()


class LoginDispatchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.request = OfflineRequest()
        self.local = manager()
        self.runtime = manager()
        cfg = SimpleNamespace(instance=SimpleNamespace(url='127.0.0.1:1', secure=False))
        self.patches = [
            patch.object(auth, 'is_admin', side_effect=lambda user_id: user_id == 42),
            patch.object(login, 'WrapperManager', return_value=self.local),
            patch.object(login, 'it', side_effect=lambda target: cfg if target is login.Config else self.runtime),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.app = (Application.builder().token('999:synthetic-test-token')
                    .request(self.request).get_updates_request(OfflineRequest())
                    .concurrent_updates(False).build())
        self.handler = login.get_login_handler()
        self.app.add_handler(self.handler)
        await self.app.initialize()
        self.sequence = 0

    async def asyncTearDown(self):
        await login.shutdown_login_sessions(self.app)
        await self.app.shutdown()

    async def send(self, text, user_id=42):
        self.sequence += 1
        data = {
            'update_id': self.sequence,
            'message': {
                'message_id': self.sequence, 'date': 1, 'text': text,
                'chat': {'id': user_id, 'type': 'private'},
                'from': {'id': user_id, 'is_bot': False, 'first_name': 'Synthetic'},
            },
        }
        if text.startswith('/'):
            data['message']['entities'] = [{'type': 'bot_command', 'offset': 0, 'length': len(text.split()[0])}]
        await self.app.process_update(Update.de_json(data, self.app.bot))

    async def test_full_2fa_dispatch_and_automatic_completion(self):
        codes = []
        async def authenticate(username, password, on_2fa):
            codes.append(await on_2fa(username, password))
        self.local.login.side_effect = authenticate
        await self.send('/login')
        self.assertEqual(self.handler._conversations[(42, 42)], login.WAIT_USERNAME)
        await self.send('/status')
        self.assertEqual(self.handler._conversations[(42, 42)], login.WAIT_USERNAME)
        await self.send('synthetic-user')
        self.assertEqual(self.handler._conversations[(42, 42)], login.WAIT_PASSWORD)
        await self.send('synthetic-password')
        self.assertEqual(self.handler._conversations[(42, 42)], login.WAIT_VERIFY)
        await asyncio.wait_for(self.request.challenge.wait(), timeout=2)
        await self.send('bad-code')
        self.assertEqual(self.handler._conversations[(42, 42)], login.WAIT_2FA)
        await self.send('123456')
        session = self.app.user_data[42]['login_session']
        await asyncio.wait_for(session['task'], timeout=2)
        self.assertEqual(codes, ['123456'])
        self.assertTrue(any('登录成功' in text for text in self.request.messages))
        self.assertNotIn('synthetic-password', str(self.request.messages))
        self.assertNotIn('future', session)
        await self.send('/status')
        self.assertNotIn((42, 42), self.handler._conversations)
        self.assertNotIn('login_session', self.app.user_data[42])

    async def test_reentry_cancels_previous_pending_rpc(self):
        async def authenticate(username, password, on_2fa):
            await on_2fa(username, password)
        self.local.login.side_effect = authenticate
        await self.send('/login')
        await self.send('synthetic-user')
        await self.send('synthetic-password')
        await asyncio.wait_for(self.request.challenge.wait(), timeout=2)
        old = self.app.user_data[42]['login_session']['task']
        await self.send('/login')
        self.assertTrue(old.cancelled())
        self.assertEqual(self.handler._conversations[(42, 42)], login.WAIT_USERNAME)
        await self.send('/cancel')
        self.assertNotIn((42, 42), self.handler._conversations)
        self.assertNotIn('login_session', self.app.user_data[42])

    async def test_nonadmin_command_does_not_start_session(self):
        await self.send('/login', user_id=43)
        self.assertNotIn((43, 43), self.handler._conversations)
        self.local.init.assert_not_awaited()
        self.assertIn('只有管理员', self.request.messages[-1])


if __name__ == '__main__':
    unittest.main()
