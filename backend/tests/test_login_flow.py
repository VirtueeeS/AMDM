import asyncio
import ast
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from creart import add_creator
from src.config import ConfigCreator
from src.logger import LoggerCreator

add_creator(LoggerCreator)
add_creator(ConfigCreator)

from extras.telegram_bot.src.handlers import login
from src.grpc.manager import WrapperManager, WrapperManagerException
from telegram.error import BadRequest, NetworkError
from telegram.ext import ConversationHandler


def message():
    return SimpleNamespace(edit_text=AsyncMock(), reply_text=AsyncMock())


def manager():
    status = AsyncMock(return_value=SimpleNamespace(status=True, ready=True, regions=['US'], client_count=1))
    status.cache_invalidate = Mock()
    return SimpleNamespace(login=AsyncMock(), status=status, close=AsyncMock(), init=AsyncMock())


class LoginFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.runtime = manager()
        self.it_patch = patch.object(login, 'it', return_value=self.runtime)
        self.it_patch.start()
        self.addCleanup(self.it_patch.stop)

    async def test_background_success_notifies_without_new_update(self):
        local = manager()
        session = {'manager': local, 'phase': 'verifying'}
        msg = message()
        await login._run_login(msg, session, 'synthetic-user', 'synthetic-password')
        self.assertEqual(session['phase'], 'finished')
        self.assertIn('登录成功', session['result'])
        msg.edit_text.assert_awaited_once_with(session['result'])
        local.close.assert_awaited_once()
        self.runtime.status.cache_invalidate.assert_called_once()
        self.assertNotIn('manager', session)

    async def test_background_error_notifies_without_leaking_exception(self):
        local = manager()
        local.login.side_effect = RuntimeError('synthetic-secret')
        session = {'manager': local, 'phase': 'verifying'}
        msg = message()
        await login._run_login(msg, session, 'synthetic-user', 'synthetic-password')
        self.assertEqual(session['phase'], 'finished')
        self.assertIn('RuntimeError', session['result'])
        self.assertNotIn('synthetic-secret', session['result'])
        msg.edit_text.assert_awaited_once()
        local.close.assert_awaited_once()

    async def test_timeout_cancels_rpc_and_notifies(self):
        local = manager()
        cancelled = asyncio.Event()
        async def stalled(*args):
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        local.login.side_effect = stalled
        session = {'manager': local, 'phase': 'verifying'}
        with patch.object(login, 'LOGIN_TIMEOUT_SECONDS', 0.01):
            await login._run_login(message(), session, 'synthetic-user', 'synthetic-password')
        self.assertTrue(cancelled.is_set())
        self.assertIn('超时', session['result'])
        local.close.assert_awaited_once()

    async def test_2fa_resets_state_and_supports_second_challenge(self):
        local = manager()
        challenge = asyncio.Queue()
        accepted = []
        async def authenticate(username, password, on_2fa):
            for _ in range(2):
                await challenge.put(True)
                accepted.append(await on_2fa(username, password))
        local.login.side_effect = authenticate
        session = {'manager': local, 'phase': 'verifying'}
        ctx = SimpleNamespace(user_data={'login_session': session})
        task = asyncio.create_task(login._run_login(message(), session, 'synthetic-user', 'synthetic-password'))
        session['task'] = task
        for code in ('123456', '654321'):
            await asyncio.wait_for(challenge.get(), timeout=1)
            self.assertEqual(session['phase'], '2fa')
            update = SimpleNamespace(message=message())
            update.message.text = code
            self.assertEqual(await login.login_waiting(update, ctx), login.WAIT_VERIFY)
            self.assertEqual(session['phase'], 'verifying')
        await asyncio.wait_for(task, timeout=1)
        self.assertEqual(accepted, ['123456', '654321'])
        self.assertNotIn('future', session)
        self.assertEqual(session['phase'], 'finished')

    async def test_invalid_code_does_not_resolve_future(self):
        future = asyncio.get_running_loop().create_future()
        session = {'phase': '2fa', 'future': future}
        ctx = SimpleNamespace(user_data={'login_session': session})
        for value in ('abc123', '12345', '１２３４５６', '1234567'):
            update = SimpleNamespace(message=message())
            update.message.text = value
            self.assertEqual(await login.login_2fa_receive(update, ctx), login.WAIT_2FA)
            self.assertFalse(future.done())
        future.cancel()

    async def test_completed_2fa_status_ends_conversation(self):
        ctx = SimpleNamespace(user_data={'unrelated_setting': True, 'login_session': {'phase': 'finished', 'result': '登录成功'}})
        update = SimpleNamespace(message=message())
        self.assertEqual(await login.login_waiting_status(update, ctx), ConversationHandler.END)
        self.assertEqual(ctx.user_data, {'unrelated_setting': True})

    async def test_missing_session_status_ends_conversation(self):
        ctx = SimpleNamespace(user_data={})
        self.assertEqual(await login.login_waiting_status(SimpleNamespace(message=message()), ctx), ConversationHandler.END)

    async def test_repeated_edit_is_not_a_login_failure(self):
        msg = message()
        msg.edit_text.side_effect = BadRequest('Message is not modified')
        await login._edit_login_message(msg, '等待验证')
        msg.reply_text.assert_not_awaited()

    async def test_edit_network_error_uses_reply(self):
        msg = message()
        msg.edit_text.side_effect = NetworkError('synthetic-network-error')
        await login._edit_login_message(msg, '登录结果')
        msg.reply_text.assert_awaited_once_with('登录结果')

    async def test_notification_failure_keeps_result_for_status(self):
        msg = message()
        msg.edit_text.side_effect = NetworkError('synthetic-error')
        msg.reply_text.side_effect = NetworkError('synthetic-error')
        session = {'manager': manager(), 'phase': 'verifying'}
        await login._run_login(msg, session, 'synthetic-user', 'synthetic-password')
        self.assertEqual(session['phase'], 'finished')
        self.assertIn('登录成功', session['result'])

    async def test_cancel_waiting_for_2fa_releases_session(self):
        local = manager()
        challenge = asyncio.Event()
        async def authenticate(username, password, on_2fa):
            challenge.set()
            await on_2fa(username, password)
        local.login.side_effect = authenticate
        session = {'manager': local, 'phase': 'verifying'}
        ctx = SimpleNamespace(user_data={'unrelated_setting': 42, 'login_session': session})
        task = asyncio.create_task(login._run_login(message(), session, 'synthetic-user', 'synthetic-password'))
        session['task'] = task
        await asyncio.wait_for(challenge.wait(), timeout=1)
        future = session['future']
        result = await login.login_cancel(SimpleNamespace(message=message()), ctx)
        self.assertEqual(result, ConversationHandler.END)
        self.assertTrue(task.cancelled())
        self.assertTrue(future.cancelled())
        self.assertEqual(ctx.user_data, {'unrelated_setting': 42})
        local.close.assert_awaited_once()

    async def test_start_reentry_closes_previous_manager(self):
        old, new = manager(), manager()
        ctx = SimpleNamespace(user_data={'login_session': {'manager': old, 'phase': 'password', 'username': 'synthetic-user'}})
        update = SimpleNamespace(message=message(), effective_chat=SimpleNamespace(type='private'))
        cfg = SimpleNamespace(instance=SimpleNamespace(url='127.0.0.1:1', secure=False))
        with patch.object(login, 'WrapperManager', return_value=new), patch.object(login, 'it', return_value=cfg):
            self.assertEqual(await login.login_start.__wrapped__(update, ctx), login.WAIT_USERNAME)
        old.close.assert_awaited_once()
        self.assertIs(ctx.user_data['login_session']['manager'], new)
        await login.cancel_login_session(ctx.user_data)

    async def test_group_login_does_not_request_credentials(self):
        update = SimpleNamespace(message=message(), effective_chat=SimpleNamespace(type='group'))
        with patch.object(login, 'WrapperManager') as factory:
            result = await login.login_start.__wrapped__(update, SimpleNamespace(user_data={}))
        self.assertEqual(result, ConversationHandler.END)
        factory.assert_not_called()

    async def test_unreachable_wrapper_ends_start_cleanly(self):
        local = manager()
        local.init.side_effect = OSError('synthetic-secret')
        ctx = SimpleNamespace(user_data={})
        update = SimpleNamespace(message=message(), effective_chat=SimpleNamespace(type='private'))
        cfg = SimpleNamespace(instance=SimpleNamespace(url='127.0.0.1:1', secure=False))
        with patch.object(login, 'WrapperManager', return_value=local), patch.object(login, 'it', return_value=cfg):
            result = await login.login_start.__wrapped__(update, ctx)
        self.assertEqual(result, ConversationHandler.END)
        self.assertNotIn('login_session', ctx.user_data)
        self.assertNotIn('synthetic-secret', str(update.message.reply_text.call_args_list))
        local.close.assert_awaited_once()

    async def test_shutdown_closes_idle_login_session(self):
        local = manager()
        data = {'login_session': {'manager': local, 'phase': 'username'}, 'setting': 1}
        await login.shutdown_login_sessions(SimpleNamespace(user_data={1: data}))
        self.assertEqual(data, {'setting': 1})
        local.close.assert_awaited_once()

    def test_application_uses_sequential_updates(self):
        root = Path(__file__).resolve().parents[1]
        tree = ast.parse((root / 'extras/telegram_bot/main.py').read_text())
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'concurrent_updates']
        self.assertEqual(len(calls), 1)
        self.assertIs(calls[0].args[0].value, False)


class FakeStream:
    def __init__(self, codes, wait=None):
        self.codes = iter(codes)
        self.wait = wait
        self.cancel = Mock()

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.wait:
            await self.wait.wait()
        try:
            code = next(self.codes)
        except StopIteration:
            raise StopAsyncIteration
        return SimpleNamespace(header=SimpleNamespace(code=code, msg='synthetic-error'))


class WrapperLoginTests(unittest.IsolatedAsyncioTestCase):
    async def test_stream_creation_error_releases_lock(self):
        wm = WrapperManager()
        wm._stub = SimpleNamespace(Login=Mock(side_effect=RuntimeError('synthetic-error')))
        with self.assertRaises(RuntimeError):
            await wm.login('synthetic-user', 'synthetic-password', AsyncMock())
        self.assertFalse(wm._login_lock.locked())

    async def test_eof_without_confirmation_is_error(self):
        wm = WrapperManager()
        stream = FakeStream([])
        wm._stub = SimpleNamespace(Login=Mock(return_value=stream))
        with self.assertRaisesRegex(WrapperManagerException, '未收到登录成功确认'):
            await wm.login('synthetic-user', 'synthetic-password', AsyncMock())
        self.assertFalse(wm._login_lock.locked())
        stream.cancel.assert_called_once()

    async def test_success_releases_stream_and_lock(self):
        wm = WrapperManager()
        stream = FakeStream([0])
        wm._stub = SimpleNamespace(Login=Mock(return_value=stream))
        await wm.login('synthetic-user', 'synthetic-password', AsyncMock())
        self.assertFalse(wm._login_lock.locked())
        stream.cancel.assert_called_once()

    async def test_2fa_callback_receives_challenge(self):
        wm = WrapperManager()
        stream = FakeStream([2, 0])
        wm._stub = SimpleNamespace(Login=Mock(return_value=stream))
        on_2fa = AsyncMock(return_value='123456')
        await wm.login('synthetic-user', 'synthetic-password', on_2fa)
        on_2fa.assert_awaited_once_with('synthetic-user', 'synthetic-password')
        stream.cancel.assert_called_once()

    async def test_cancel_releases_stream_and_lock(self):
        wm = WrapperManager()
        stream = FakeStream([], wait=asyncio.Event())
        started = asyncio.Event()
        def connect(*args):
            started.set()
            return stream
        wm._stub = SimpleNamespace(Login=Mock(side_effect=connect))
        task = asyncio.create_task(wm.login('synthetic-user', 'synthetic-password', AsyncMock()))
        await asyncio.wait_for(started.wait(), timeout=1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(wm._login_lock.locked())
        stream.cancel.assert_called_once()

    async def test_status_uses_empty_message_instance(self):
        wm = WrapperManager()
        data = SimpleNamespace(ready=False)
        wm._stub = SimpleNamespace(Status=AsyncMock(return_value=SimpleNamespace(header=SimpleNamespace(code=0), data=data)))
        self.assertIs(await wm.status(), data)
        request = wm._stub.Status.call_args.args[0]
        self.assertFalse(isinstance(request, type))
        self.assertEqual(request.SerializeToString(), b'')
        wm.status.cache_invalidate()


if __name__ == '__main__':
    unittest.main()
