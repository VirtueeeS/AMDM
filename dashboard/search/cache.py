import time

_CACHE = {}


def get(key):
    item = _CACHE.get(key)
    if not item:
        return None
    expires_at, value = item
    if expires_at < time.time():
        _CACHE.pop(key, None)
        return None
    return value


def set(key, value, ttl=1200):
    _CACHE[key] = (time.time() + ttl, value)
    return value


def clear():
    _CACHE.clear()
