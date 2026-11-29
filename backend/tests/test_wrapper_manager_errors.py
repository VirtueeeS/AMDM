import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import creart
from tenacity import Future, RetryError

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

creart.it = lambda target: SimpleNamespace(
    download=SimpleNamespace(maxWaitTime=1, retryTime=1),
    logger=SimpleNamespace(),
)

from src.grpc.manager import (
    WrapperManagerException,
    decrypt_failure_exception,
    unwrap_wrapper_retry_error,
)


class WrapperManagerErrorTests(unittest.TestCase):
    def test_wrapper_manager_exception_str_uses_message(self):
        exc = WrapperManagerException('plain failure')

        self.assertEqual(str(exc), 'plain failure')

    def test_unwrap_retry_error_converts_timeout_to_friendly_message(self):
        future = Future(1)
        future.set_exception(WrapperManagerException('conn read error: read tcp 127.0.0.1:1->127.0.0.1:2: i/o timeout'))
        exc = RetryError(future)

        converted = unwrap_wrapper_retry_error(exc, '获取 Apple Music ALAC 播放地址')

        self.assertIsInstance(converted, WrapperManagerException)
        self.assertEqual(str(converted), '获取 Apple Music ALAC 播放地址超时：下载端实例长时间未响应')

    def test_unwrap_retry_error_keeps_non_timeout_detail(self):
        future = Future(1)
        future.set_exception(WrapperManagerException('no available instance'))
        exc = RetryError(future)

        converted = unwrap_wrapper_retry_error(exc, '获取 Apple Music license')

        self.assertIsInstance(converted, WrapperManagerException)
        self.assertEqual(str(converted), '获取 Apple Music license失败：no available instance')

    def test_unwrap_retry_error_converts_generic_exception_to_friendly_message(self):
        future = Future(1)
        future.set_exception(Exception('Decryption failed callback'))
        exc = RetryError(future)

        converted = unwrap_wrapper_retry_error(exc, 'Apple Music 音频解密')

        self.assertIsInstance(converted, Exception)
        self.assertEqual(str(converted), 'Apple Music 音频解密失败：Decryption failed callback')

    def test_decrypt_failure_exception_converts_timeout_message(self):
        exc = decrypt_failure_exception('conn read error: read tcp 127.0.0.1:1->127.0.0.1:2: i/o timeout')

        self.assertEqual(str(exc), 'Apple Music 音频解密超时：下载端实例长时间未响应')

    def test_decrypt_failure_exception_keeps_detail(self):
        exc = decrypt_failure_exception('sample decrypt rejected')

        self.assertEqual(str(exc), 'Apple Music 音频解密失败：sample decrypt rejected')


if __name__ == '__main__':
    unittest.main()
