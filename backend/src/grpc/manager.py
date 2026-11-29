"""WrapperManager: HTTP client for wrapper-lite + Temari decryption.

Replaces the old gRPC wrapper-manager client (src/grpc/manager.py) with an
HTTP client for WorldObservationLog wrapper-lite and the Temari Python
binding for FairPlay sample decryption.

Public API is kept identical to the old module so callers need no rewrites:
init, close, status, login, logout, m3u8, lyrics, webPlayback, license,
decrypt, decrypt_init, plus WMCreator.available().
"""

import asyncio
import json
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional, Type

import httpx
from async_lru import alru_cache
from creart import AbstractCreator, CreateTargetInfo, exists_module, it
from tenacity import (
    RetryError,
    before_sleep_log,
    retry,
    retry_if_exception_type,
    retry_if_not_exception_message,
    stop_after_attempt,
    wait_random_exponential,
)

from src.config import Config
from src.logger import GlobalLogger

logger = logging.getLogger(__name__)


class WrapperManagerException(Exception):
    def __init__(self, msg: str):
        super().__init__(msg)
        self.msg = msg


def unwrap_wrapper_retry_error(exc: Exception, action: str) -> Exception:
    if isinstance(exc, RetryError):
        last_exc = exc.last_attempt.exception()
        if isinstance(last_exc, WrapperManagerException):
            detail = str(last_exc).strip() or last_exc.msg
            if 'i/o timeout' in detail.lower() or 'deadline exceeded' in detail.lower():
                return WrapperManagerException(f'{action}超时：下载端实例长时间未响应')
            return WrapperManagerException(f'{action}失败：{detail}')
        if last_exc is not None:
            detail = str(last_exc).strip() or last_exc.__class__.__name__
            if 'i/o timeout' in detail.lower() or 'deadline exceeded' in detail.lower():
                return Exception(f'{action}超时：重试后下载端仍未响应')
            return Exception(f'{action}失败：{detail}')
        return Exception(f'{action}失败：重试后仍未成功')
    if isinstance(exc, WrapperManagerException):
        detail = str(exc).strip() or exc.msg
        if 'i/o timeout' in detail.lower() or 'deadline exceeded' in detail.lower():
            return WrapperManagerException(f'{action}超时：下载端实例长时间未响应')
        return WrapperManagerException(f'{action}失败：{detail}')
    return exc


def decrypt_failure_message(detail: str | None) -> str:
    detail = (detail or '').strip()
    if not detail:
        return 'Apple Music 音频解密失败'
    if 'i/o timeout' in detail.lower() or 'deadline exceeded' in detail.lower():
        return 'Apple Music 音频解密超时：下载端实例长时间未响应'
    return f'Apple Music 音频解密失败：{detail}'


def decrypt_failure_exception(detail: str | None) -> Exception:
    return Exception(decrypt_failure_message(detail))


def decrypt_failure_detail(exc: Exception | None) -> str:
    if exc is None:
        return ''
    return str(exc).strip()


def raise_decrypt_failure(detail: str | None):
    raise decrypt_failure_exception(detail)


def raise_unwrapped_retry_error(exc: Exception, action: str):
    raise unwrap_wrapper_retry_error(exc, action) from exc


def raise_unwrapped_wrapper_error(exc: Exception, action: str):
    raise unwrap_wrapper_retry_error(exc, action) from exc


@dataclass
class StatusData:
    """Replaces the old proto StatusData. Callers read .connected/.status/
    .ready/.client_count/.regions/.error."""
    connected: bool = False
    status: bool = False
    ready: bool = False
    client_count: int = 0
    regions: list = field(default_factory=list)
    error: str = ""


# Apple storefront id -> region code (callers compare region codes like CN).
_STOREFRONT_TO_REGION = {
    "143441": "US",
    "143444": "GB",
    "143446": "JP",
    "143449": "AU",
    "143455": "CA",
    "143465": "CN",
    "143466": "HK",
    "143467": "TW",
    "143469": "SG",
}

_PREFETCH_KEY = "skd://itunes.apple.com/P000000000/s1/e1"

_WRAPPER_CONTAINER = "wrapper-lite"
_WRAPPER_IMAGE = "ghcr.io/worldobservationlog/wrapper-lite:latest"
_WRAPPER_DATA_VOLUME = "wrapper-lite-data"
_WRAPPER_ANDROID_VOLUME = "wrapper-lite-android"
_WRAPPER_PORT = 12340

_NO_INSTANCE_HINTS = (
    "no account", "not logged in", "no available", "no instance",
    "no such account", "login required", "missing music", "missing token",
    "run --login", "unauthorized", "no login",
)


def _normalize_no_instance_error(msg: str) -> str:
    """Map wrapper-lite 'not logged in' errors to the exact string the
    tenacity retry rules treat as 'do not retry'."""
    low = (msg or "").lower()
    if any(h in low for h in _NO_INSTANCE_HINTS):
        return "no available instance"
    return (msg or "").strip() or "wrapper-lite request failed"


def _region_code(storefront) -> str:
    s = str(storefront or "").strip()
    m = re.match(r"(\d+)", s)
    sid = m.group(1) if m else s
    return _STOREFRONT_TO_REGION.get(sid, sid)


def _is_prefetch_key(key: str) -> bool:
    return "P000000000" in (key or "")


class WrapperManager:
    def __init__(self):
        self._login_lock = asyncio.Lock()
        self._client: Optional[httpx.AsyncClient] = None
        self._base_url = f"http://127.0.0.1:{_WRAPPER_PORT}"
        self._on_success = None
        self._on_failure = None
        self._temari_cache: dict = {}
        self._temari_locks: dict = {}
        self._current_template: dict = {}
        self._prefetch_resolution: dict = {}
        self._prefetch_locks: dict = {}
        self._m3u8_urls: dict = {}
        self._login_proc = None
        self._volume_mountpoint_cache = None

    async def init(self, url: str, secure: bool):
        # url is "host:port" (e.g. 127.0.0.1:12340) or a full http URL.
        base = (url or "").strip()
        if "://" not in base:
            base = "http://" + base
        self._base_url = base.rstrip("/")
        if self._client is not None:
            await self._client.aclose()
        self._client = httpx.AsyncClient(base_url=self._base_url, timeout=30.0)
        self.status.cache_invalidate()
        return self

    async def close(self):
        self.status.cache_invalidate()
        client = self._client
        self._client = None
        if client is not None:
            await client.aclose()

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(base_url=self._base_url, timeout=30.0)
        return self._client

    async def _get(self, path: str, params=None, timeout=30.0):
        try:
            resp = await self._http().get(path, params=params, timeout=timeout)
        except Exception as exc:
            raise WrapperManagerException(
                f"wrapper-lite 连接失败：{type(exc).__name__}") from exc
        return self._decode(resp, path)

    async def _post(self, path: str, payload: dict, timeout=30.0):
        try:
            resp = await self._http().post(path, json=payload, timeout=timeout)
        except Exception as exc:
            raise WrapperManagerException(
                f"wrapper-lite 连接失败：{type(exc).__name__}") from exc
        return self._decode(resp, path)

    @staticmethod
    def _decode(resp: httpx.Response, path: str):
        try:
            body = resp.json()
        except Exception:
            raise WrapperManagerException(
                f"wrapper-lite 返回了无法解析的响应（{path}，HTTP {resp.status_code}）")
        if not isinstance(body, dict):
            raise WrapperManagerException(f"wrapper-lite 返回了异常响应（{path}）")
        code = body.get("code", -1)
        if code != 0:
            msg = str(body.get("msg") or f"wrapper-lite 请求失败（{path}，code {code}）")
            raise WrapperManagerException(_normalize_no_instance_error(msg))
        data = body.get("data")
        if data is None:
            return {}
        return data

    @alru_cache
    async def status(self) -> StatusData:
        data = await self._get("/status", timeout=10.0)
        regions_raw = data.get("regions") or []
        regions = [_region_code(r) for r in regions_raw]
        ready = bool(regions)
        return StatusData(
            connected=True,
            status=True,
            ready=ready,
            client_count=1 if ready else 0,
            regions=regions,
            error="",
        )

    async def _docker(self, *args, check=False):
        proc = await asyncio.create_subprocess_exec(
            "docker", *[str(a) for a in args],
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await proc.communicate()
        if check and proc.returncode != 0:
            raise WrapperManagerException(
                f"docker {' '.join(str(a) for a in args)} 失败：{err.decode(errors='replace')[:300]}")
        return proc.returncode, out.decode(errors="replace"), err.decode(errors="replace")

    async def _volume_mountpoint(self, volume: str) -> str:
        cache = getattr(self, "_volume_mountpoint_cache", None)
        if not isinstance(cache, dict):
            cache = {}
            self._volume_mountpoint_cache = cache
        if volume not in cache:
            mp = ""
            try:
                _, out, _ = await self._docker(
                    "volume", "inspect", "-f", "{{.Mountpoint}}", volume)
                mp = out.strip()
            except Exception:
                pass
            if not mp:
                mp = f"/var/lib/docker/volumes/{volume}/_data"
            cache[volume] = mp
        return cache[volume]

    async def _write_2fa(self, code: str):
        # NOTE: the lite binary chroots to /app/rootfs, so its /data is the
        # android volume (/app/rootfs/data), NOT wrapper-lite-data:/data.
        mp = await self._volume_mountpoint(_WRAPPER_ANDROID_VOLUME)
        path = os.path.join(mp, "2fa.txt")
        tmp = path + ".tmp"

        def _write():
            with open(tmp, "w") as f:
                f.write(code)
            os.replace(tmp, path)

        await asyncio.to_thread(_write)

    async def _remove_2fa(self):
        mp = await self._volume_mountpoint(_WRAPPER_ANDROID_VOLUME)
        path = os.path.join(mp, "2fa.txt")
        try:
            await asyncio.to_thread(os.remove, path)
        except FileNotFoundError:
            pass
        except Exception:
            pass

    async def _wait_for_server(self, timeout=25.0):
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            try:
                self.status.cache_invalidate()
                await self.status()
                return True
            except Exception:
                pass
            if asyncio.get_running_loop().time() >= deadline:
                return False
            await asyncio.sleep(1.0)

    async def _kill_login_proc(self):
        proc = self._login_proc
        self._login_proc = None
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=10)
            except Exception:
                pass

    async def _run_login_cli(self, username, password, on_2fa):
        """Run wrapper-lite --login in a one-off container; drive 2FA via on_2fa.

        The Apple ID password is passed only transiently on the login CLI
        command line (the CLI offers no credential file/env input) and is
        never written to disk.
        """
        cmd = [
            "docker", "run", "--rm", "-t", "--privileged", "--network", "host",
            "-v", f"{_WRAPPER_DATA_VOLUME}:/data",
            "-v", f"{_WRAPPER_ANDROID_VOLUME}:/app/rootfs/data",
            "--entrypoint", "/app/wrapper-lite-rootless",
            _WRAPPER_IMAGE,
            "--login", f"{username}:{password}",
            "--code-from-file", "--base-dir", "/data",
            "--host", "127.0.0.1", "--port", str(_WRAPPER_PORT),
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        self._login_proc = proc
        output_lines: list[str] = []
        try:
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                text = line.decode(errors="replace").rstrip()
                output_lines.append(text)
                if "Enter your 2FA code into" in text:
                    code = await on_2fa(username, password)
                    await self._write_2fa(code)
            await proc.wait()
        finally:
            self._login_proc = None
        if proc.returncode != 0:
            tail = "\n".join(output_lines[-15:])
            raise WrapperManagerException(
                f"wrapper-lite 登录失败（exit {proc.returncode}）：{tail[-500:]}")
        return "\n".join(output_lines[-10:])

    async def login(self, username: str, password: str, on_2fa: Callable[[str, str], Awaitable[str]]):
        async with self._login_lock:
            # Stop the server so the login CLI owns the volumes exclusively.
            await self._docker("stop", _WRAPPER_CONTAINER)
            try:
                await self._remove_2fa()
                await self._run_login_cli(username, password, on_2fa)
            except asyncio.CancelledError:
                await self._kill_login_proc()
                await self._remove_2fa()
                raise
            finally:
                await self._docker("start", _WRAPPER_CONTAINER)
                await self._wait_for_server(timeout=25.0)
            self.status.cache_invalidate()
            return

    @retry(retry=((retry_if_exception_type(WrapperManagerException)) & (
            retry_if_not_exception_message('no such account'))),
           wait=wait_random_exponential(multiplier=1, max=it(Config).download.maxWaitTime),
           stop=stop_after_attempt(it(Config).download.retryTime), before_sleep=before_sleep_log(it(GlobalLogger).logger, "WARNING"))
    async def logout(self, username: str):
        # wrapper-lite has no logout endpoint: wipe the token cache and the
        # Android account database, then restart the server.
        async with self._login_lock:
            await self._docker("stop", _WRAPPER_CONTAINER)
            try:
                await self._docker("run", "--rm",
                    "-v", f"{_WRAPPER_DATA_VOLUME}:/data",
                    "-v", f"{_WRAPPER_ANDROID_VOLUME}:/app/rootfs/data",
                    "alpine", "sh", "-c",
                    "rm -f /data/STOREFRONT_ID /data/MUSIC_TOKEN /data/DEV_TOKEN "
                    "/data/token_cache.json /data/ANDROID_ID /data/2fa.txt; "
                    "rm -rf /app/rootfs/data/data/com.apple.android.music/files/mpl_db "
                    "/app/rootfs/data/data/com.apple.android.music/files/adi.pb "
                    "/app/rootfs/data/data/com.apple.android.music/files/fsi.pdat")
            finally:
                await self._docker("start", _WRAPPER_CONTAINER)
                await self._wait_for_server(timeout=25.0)
            self.status.cache_invalidate()
            return

    @retry(retry=((retry_if_exception_type(WrapperManagerException)) & (
            retry_if_not_exception_message('no available instance'))),
           wait=wait_random_exponential(multiplier=1, max=it(Config).download.maxWaitTime),
           stop=stop_after_attempt(it(Config).download.retryTime), before_sleep=before_sleep_log(it(GlobalLogger).logger, "WARNING"))
    async def m3u8(self, adam_id: str) -> str:
        data = await self._get("/m3u8", params={"adamId": str(adam_id)}, timeout=60.0)
        url = (data.get("m3u8") or "").strip()
        if not url:
            raise WrapperManagerException("wrapper-lite 未返回 m3u8 地址")
        self._m3u8_urls[str(adam_id)] = url
        return url

    @retry(retry=((retry_if_exception_type(WrapperManagerException)) & (
            retry_if_not_exception_message('no available instance'))),
           wait=wait_random_exponential(multiplier=1, max=it(Config).download.maxWaitTime),
           stop=stop_after_attempt(it(Config).download.retryTime), before_sleep=before_sleep_log(it(GlobalLogger).logger, "WARNING"))
    async def lyrics(self, adam_id: str, language: str, region: str) -> str:
        data = await self._get("/lyrics", params={
            "adamId": str(adam_id), "language": language or "",
            "syllable": "1", "script": "",
        }, timeout=60.0)
        return (data.get("lyrics") or "").strip()

    @retry(retry=((retry_if_exception_type(WrapperManagerException)) & (
            retry_if_not_exception_message('no available instance'))),
           wait=wait_random_exponential(multiplier=1, max=it(Config).download.maxWaitTime),
           stop=stop_after_attempt(it(Config).download.retryTime), before_sleep=before_sleep_log(it(GlobalLogger).logger, "WARNING"))
    async def webPlayback(self, adam_id: str) -> str:
        data = await self._get("/webplayback", params={"adamId": str(adam_id)}, timeout=60.0)
        url = (data.get("m3u8") or "").strip()
        if not url:
            raise WrapperManagerException("wrapper-lite 未返回 webPlayback 地址")
        return url

    @retry(retry=((retry_if_exception_type(WrapperManagerException)) & (
            retry_if_not_exception_message('no available instance'))),
           wait=wait_random_exponential(multiplier=1, max=it(Config).download.maxWaitTime),
           stop=stop_after_attempt(it(Config).download.retryTime), before_sleep=before_sleep_log(it(GlobalLogger).logger, "WARNING"))
    async def license(self, adam_id: str, challenge: str, kid: str) -> str:
        data = await self._post("/license", {
            "adamId": str(adam_id), "challenge": challenge, "uri": kid, "drm-type": "wv",
        }, timeout=60.0)
        lic = (data.get("license") or "").strip()
        if not lic:
            raise WrapperManagerException("wrapper-lite 未返回 license")
        return lic

    async def decrypt_init(self, on_success: Callable[[str, str, bytes, int], Awaitable[None]],
                           on_failure: Callable[[str, str, bytes, int, str | None], Awaitable[None]]):
        # No long-running stream in the HTTP design; decrypt() invokes the
        # callbacks directly once the sample is decrypted.
        self._on_success = on_success
        self._on_failure = on_failure
        return None

    async def decrypt(self, adam_id: str, key: str, sample: bytes, sample_index: int):
        if self._on_success is None or self._on_failure is None:
            raise WrapperManagerException("decrypt 未初始化（decrypt_init 未调用）")
        try:
            plain = await self._decrypt_sample(str(adam_id), key, sample)
        except Exception as exc:
            detail = decrypt_failure_detail(exc)
            try:
                await self._on_failure(adam_id, key, sample, sample_index, detail)
            except Exception:
                logger.exception("on_decrypt_failed 回调异常")
            return
        try:
            await self._on_success(adam_id, key, plain, sample_index)
        except Exception:
            logger.exception("on_decrypt_success 回调异常")

    async def _decrypt_sample(self, adam_id: str, key: str, sample: bytes) -> bytes:
        temari = await self._get_temari(adam_id, key)
        # Temari.decrypt is a fast sync ctypes call on a small sample.
        return temari.decrypt(sample)

    async def _get_temari(self, adam_id: str, key: str):
        from temari import Temari
        cache_key = (adam_id, key)
        t = self._temari_cache.get(cache_key)
        if t is not None:
            return t
        lock = self._temari_locks.setdefault(cache_key, asyncio.Lock())
        async with lock:
            t = self._temari_cache.get(cache_key)
            if t is not None:
                return t
            if _is_prefetch_key(key):
                t = await self._resolve_prefetch_temari(adam_id)
            else:
                data = await self._key_data(adam_id, key)
                t = Temari.from_json(json.dumps(data).encode())
            self._cache_temari(cache_key, t)
            self._current_template[adam_id] = t
            return t

    def _cache_temari(self, cache_key, t):
        if len(self._temari_cache) >= 32:
            oldest = next(iter(self._temari_cache))
            old = self._temari_cache.pop(oldest)
            try:
                old.close()
            except Exception:
                pass
        self._temari_cache[cache_key] = t

    async def _key_data(self, adam_id: str, uri: str) -> dict:
        data = await self._get("/key", params={"adamId": str(adam_id), "uri": uri}, timeout=60.0)
        if not data.get("ctx") or not data.get("state"):
            raise WrapperManagerException("wrapper-lite /key 未返回解密上下文（ctx/state 缺失）")
        return data

    async def _resolve_prefetch_temari(self, adam_id: str):
        """Resolve a Temari template for a prefetch-key sample.

        The prefetch key (skd://.../P000000000/s1/e1) is a placeholder; the
        samples it refers to are encrypted with the track's real key. Use the
        template already fetched for this adam_id, else the server-cached
        template (adamId=0), else the first real key URI from the track m3u8.
        """
        from temari import Temari
        cached = self._prefetch_resolution.get(adam_id)
        if cached is not None:
            if isinstance(cached, Exception):
                raise cached
            return cached
        lock = self._prefetch_locks.setdefault(adam_id, asyncio.Lock())
        async with lock:
            cached = self._prefetch_resolution.get(adam_id)
            if cached is not None:
                if isinstance(cached, Exception):
                    raise cached
                return cached
            try:
                t = await self._do_resolve_prefetch(adam_id)
            except Exception as exc:
                self._prefetch_resolution[adam_id] = exc
                raise
            self._prefetch_resolution[adam_id] = t
            return t

    async def _do_resolve_prefetch(self, adam_id: str):
        from temari import Temari
        cur = self._current_template.get(adam_id)
        if cur is not None:
            logger.info("prefetch key: reuse current template for adam %s", adam_id)
            return cur
        # Wait briefly for a concurrent real-key decrypt to populate it.
        for _ in range(25):
            await asyncio.sleep(0.2)
            cur = self._current_template.get(adam_id)
            if cur is not None:
                logger.info("prefetch key: template appeared for adam %s", adam_id)
                return cur
        # First real key URI from the track m3u8 (preferred: the track's own key).
        real_key = await self._first_real_key(adam_id)
        if real_key:
            logger.info("prefetch key: using real key %s for adam %s", real_key, adam_id)
            return await self._get_temari(adam_id, real_key)
        # Last resort: server-cached template via adamId=0 prefetch. This
        # derives a shared context template; it may or may not decrypt the
        # track, so the rip integrity check is the final guard.
        try:
            data = await self._key_data("0", _PREFETCH_KEY)
            logger.info("prefetch key: got server-cached template for adam %s", adam_id)
            return Temari.from_json(json.dumps(data).encode())
        except Exception as exc:
            logger.info("prefetch key: adamId=0 template unavailable for adam %s: %s", adam_id, exc)
        raise WrapperManagerException(
            "无法为 prefetch key 获取解密上下文（未找到该歌曲的真实 key）")

    async def _first_real_key(self, adam_id: str) -> Optional[str]:
        url = self._m3u8_urls.get(str(adam_id))
        if not url:
            try:
                url = await self.m3u8(adam_id)
            except Exception:
                return None
        try:
            async with httpx.AsyncClient(timeout=25.0) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                master = resp.text
        except Exception as exc:
            logger.info("prefetch key: fetch master m3u8 failed for adam %s: %s", adam_id, exc)
            return None
        variant_urls = []
        for line in master.splitlines():
            line = line.strip()
            if line and not line.startswith("#") and line.endswith(".m3u8"):
                variant_urls.append(line)
        if not variant_urls:
            variant_urls = re.findall(r'(https?://[^\s"\']+\.m3u8[^\s"\']*)', master)
        for vu in variant_urls[:3]:
            vurl = vu if vu.startswith("http") else str(httpx.URL(url).join(vu))
            try:
                async with httpx.AsyncClient(timeout=25.0) as client:
                    r = await client.get(vurl)
                    r.raise_for_status()
                    text = r.text
            except Exception:
                continue
            for u in re.findall(r'skd://[^\s"\'<>]+', text):
                if "P000000000" not in u:
                    return u
        return None


class WMCreator(AbstractCreator):
    targets = (
        CreateTargetInfo("src.grpc.manager", "WrapperManager"),
    )

    @staticmethod
    def available() -> bool:
        return exists_module("src.grpc.manager")

    @staticmethod
    def create(create_type: Type[WrapperManager]) -> WrapperManager:
        return create_type()
