import base64
import html
import json
import os
import random
import re
import string
import unicodedata
from difflib import SequenceMatcher
from typing import Optional
from urllib.parse import quote

import httpx
from Crypto.Cipher import AES


LRCLIB_API = "https://lrclib.net/api/search"
MUSIXMATCH_API = "https://api.musixmatch.com/ws/1.1/matcher.subtitle.get"
LYRICS_OVH_API = "https://api.lyrics.ovh/v1"
MUSIXMATCH_MATCHER_TRACK_API = "https://api.musixmatch.com/ws/1.1/matcher.track.get"
MUSIXMATCH_TRACK_LYRICS_API = "https://api.musixmatch.com/ws/1.1/track.lyrics.get"
MUSIXMATCH_TRACK_SUBTITLE_API = "https://api.musixmatch.com/ws/1.1/track.subtitle.get"
MUSIXMATCH_TRACK_SYNC_API = "https://api.musixmatch.com/ws/1.1/track.richsync.get"
NETEASE_SEARCH_API = "https://music.163.com/api/search/get"
QQ_SEARCH_API = "https://u.y.qq.com/cgi-bin/musicu.fcg"
QQ_LYRIC_API = "https://c.y.qq.com/lyric/fcgi-bin/fcg_query_lyric_new.fcg"
NETEASE_WEAPI_SEARCH = "https://music.163.com/weapi/cloudsearch/get/web"
NETEASE_WEAPI_LYRIC = "https://music.163.com/weapi/song/lyric?csrf_token="

NETEASE_PUBLIC_HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://music.163.com/"}
QOBUZ_AUDIO_EXTS_PLACEHOLDER = None
NETEASE_NONCE = "0CoJUm6Qyw8W8jud"
NETEASE_IV = b"0102030405060708"
NETEASE_RSA_EXPONENT = "010001"
NETEASE_RSA_MODULUS = "00e0b509f6259df8642dbc35662901477df22677ec152b5ff68ace615bb7b725152b3ab17a876aea8a5aa76d2e417629ec4ee341f56135fccf695280104e0312ecbda92557c93870114af6c9d05c4f7f0c3685b7a46bee255932575cce10b424d813cfe4875d3e82047b97ddef52741d546b8e289dc6935b3ece0462db0a22b8e7"
QQ_SEARCH_HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://y.qq.com/", "Content-Type": "application/json"}
NETEASE_HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://music.163.com/", "Content-Type": "application/x-www-form-urlencoded"}

ARTIST_ALIASES = {
    "jacky cheung": ["张学友", "Jacky Cheung"],
    "gem": ["邓紫棋", "G.E.M."],
    "g.e.m.": ["邓紫棋", "G.E.M."],
    "邓紫棋": ["邓紫棋", "G.E.M."],
    "li zhi": ["李志", "Li Zhi"],
    "李志": ["李志", "Li Zhi"],
    "宇多田ヒカル": ["宇多田ヒカル", "宇多田光", "Hikaru Utada", "Utada Hikaru"],
    "宇多田光": ["宇多田ヒカル", "宇多田光", "Hikaru Utada", "Utada Hikaru"],
    "hikaru utada": ["宇多田ヒカル", "宇多田光", "Hikaru Utada", "Utada Hikaru"],
    "utada hikaru": ["宇多田ヒカル", "宇多田光", "Hikaru Utada", "Utada Hikaru"],
    "bts": ["BTS", "防弹少年团", "방탄소년단"],
    "防弹少年团": ["BTS", "防弹少年团", "방탄소년단"],
    "방탄소년단": ["BTS", "防弹少年团", "방탄소년단"],
    "틴탑": ["틴탑", "TEEN TOP"],
    "teen top": ["TEEN TOP", "틴탑"],
    "一条莉々華": ["一条莉々華", "一條莉々華", "一条莉莉华", "一條莉莉華"],
    "一條莉々華": ["一条莉々華", "一條莉々華", "一条莉莉华", "一條莉莉華"],
    "一条莉莉华": ["一条莉々華", "一條莉々華", "一条莉莉华", "一條莉莉華"],
    "一條莉莉華": ["一条莉々華", "一條莉々華", "一条莉莉华", "一條莉莉華"],
}

TITLE_BLOCK_RE = re.compile(r"\s*[\[(（【](.*?)[\])）】]\s*")
TITLE_TRAILING_RE = re.compile(r"\b(remaster(?:ed)?|live|bonus track|instrumental|karaoke|off vocal|rock|acoustic|atmosphere|ambient)\b|摇滚版|氛围版", re.I)
VERSION_NOISE_RE = re.compile(r"\b(dj|mix|remix|ver\.?|version|live|demo|cover|instrumental|karaoke|inst(?:rumental)?|off vocal|rock|acoustic|atmosphere|ambient)\b|伴奏|纯音乐|翻唱|剪辑版|重生版|摇滚版|氛围版", re.I)
LIVE_VERSION_RE = re.compile(r"(?:[\[(（【][^\])）】]*?(?:live|现场|現場|演唱会|演唱會|concert|session|tour|live at|live from|live in)[^\])）】]*?[\])）】])|(?:[-–—]\s*(?:live|现场|現場|演唱会|演唱會|concert|session|tour)\b(?:\s+at\b|\s+from\b|\s+in\b|\s+on\b|\s+\d{4}\b|$))", re.I)
ROCK_VERSION_RE = re.compile(r"(?:[\[(（【][^\])）】]*?(?:rock|摇滚版)[^\])）】]*?[\])）】])|(?:[-–—]\s*(?:rock|摇滚版)\b.*$)", re.I)
ATMOSPHERE_VERSION_RE = re.compile(r"(?:[\[(（【][^\])）】]*?(?:氛围版|atmosphere|ambient)[^\])）】]*?[\])）】])|(?:[-–—]\s*(?:氛围版|atmosphere|ambient)\b.*$)", re.I)
REMIX_VERSION_RE = re.compile(r"(?:[\[(（【][^\])）】]*?(?:remix|re-mix|mix|dj|version|ver\.?|demo|acoustic|rework|re-edit|radio edit|club mix)[^\])）】]*?[\])）】])|(?:[-–—]\s*(?:remix|re-mix|mix|dj|version|ver\.?|demo|acoustic|rework|re-edit|radio edit|club mix)\b.*$)", re.I)
COVER_VERSION_RE = re.compile(r"(?:[\[(（【][^\])）】]*?(?:cover|翻唱|重唱|翻唱版|cover version)[^\])）】]*?[\])）】])|(?:[-–—]\s*(?:cover|翻唱|重唱|翻唱版)\b.*$)", re.I)
INST_VERSION_RE = re.compile(r"(?:[\[(（【][^\])）】]*?(?:instrumental|inst(?:rumental)?|伴奏|纯音乐|off vocal|karaoke)[^\])）】]*?[\])）】])|(?:[-–—]\s*(?:instrumental|inst(?:rumental)?|伴奏|纯音乐|off vocal|karaoke)\b.*$)", re.I)
SPECIAL_VERSION_STRIP_RE = re.compile(r"\s*[\[(（【]\s*(?:rock|摇滚版|氛围版|atmosphere|ambient)\s*[\])）】]\s*", re.I)
SPECIAL_VERSION_TOKEN_RE = re.compile(r"(?:rock|摇滚版|氛围版|atmosphere|ambient)", re.I)
NORMALIZED_PUNCT_RE = re.compile(r"[！!？?：:／/・·‧~〜－—–_]+")
NORMALIZED_SPACE_RE = re.compile(r"\s+")
NORMALIZED_BRACKET_RE = re.compile(r"[\[\]()（）【】{}『』「」]")
CJK_RE = re.compile(r"[㐀-鿿぀-ヿ가-힯]+")
ENG_RE = re.compile(r"[A-Za-z]")


async def _json_get(url: str, params: dict, headers: dict | None = None) -> dict:
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True, headers=headers or {"User-Agent": "Mozilla/5.0"}) as client:
        response = await client.get(url, params=params)
    if response.status_code != 200:
        return {}
    return response.json()


async def _netease_json_get(url: str, params: dict) -> dict:
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True, headers=NETEASE_HEADERS) as client:
        response = await client.post(url, data=_netease_weapi_payload(params))
    if response.status_code != 200:
        return {}
    return response.json()


async def _netease_public_json_get(url: str, params: dict) -> dict:
    return await _json_get(url, params, headers=NETEASE_PUBLIC_HEADERS)


async def _qq_json_get(url: str, params: dict) -> dict:
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True, headers=QQ_SEARCH_HEADERS) as client:
        response = await client.post(url, json=params)
    if response.status_code != 200:
        return {}
    return response.json()



def _dedupe_preserve(values: list[str]) -> list[str]:
    seen = set()
    out = []
    for value in values:
        normalized = _safe_json_text(value)
        if not normalized:
            continue
        key = normalized.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(normalized)
    return out



def _artist_variants(artist: str | None) -> list[str]:
    base = _safe_json_text(artist)
    if not base:
        return []
    lowered = base.casefold().replace("·", " ").replace("．", ".")
    variants = [base]
    variants.extend(ARTIST_ALIASES.get(lowered, []))
    if "," in base:
        variants.extend(part.strip() for part in base.split(",") if part.strip())
    return _dedupe_preserve(variants)



def _normalize_text_for_compare(value: str | None) -> str:
    text = unicodedata.normalize("NFKC", _safe_json_text(value))
    text = NORMALIZED_BRACKET_RE.sub(" ", text)
    text = NORMALIZED_PUNCT_RE.sub(" ", text)
    text = NORMALIZED_SPACE_RE.sub(" ", text).strip().casefold()
    return text



def _strip_special_version_tokens(value: str | None) -> str:
    text = _safe_json_text(value)
    if not text:
        return ""
    text = SPECIAL_VERSION_STRIP_RE.sub(" ", text)
    text = SPECIAL_VERSION_TOKEN_RE.sub(" ", text)
    text = NORMALIZED_SPACE_RE.sub(" ", text).strip(" -")
    return text



def _title_variants(title: str | None) -> list[str]:
    base = _safe_json_text(title)
    if not base:
        return []
    variants = [base]
    stripped_special = _strip_special_version_tokens(base)
    if stripped_special and stripped_special != base:
        variants.append(stripped_special)
    cleaned = TITLE_TRAILING_RE.sub(" ", TITLE_BLOCK_RE.sub(" ", base)).strip(" -")
    if cleaned and cleaned != base:
        variants.append(cleaned)
    for inner in TITLE_BLOCK_RE.findall(base):
        inner = _safe_json_text(inner)
        if not inner:
            continue
        if CJK_RE.search(inner):
            variants.append(inner)
        elif ENG_RE.search(inner):
            variants.append(inner)
    cjk_chunks = CJK_RE.findall(base)
    if cjk_chunks:
        variants.append(" ".join(cjk_chunks))
    return _dedupe_preserve(variants)



def _same_core_title(left: str | None, right: str | None) -> bool:
    left_core = _normalize_text_for_compare(_strip_special_version_tokens(left))
    right_core = _normalize_text_for_compare(_strip_special_version_tokens(right))
    if not left_core or not right_core:
        return False
    return left_core == right_core



def _special_version_kind(value: str | None) -> str | None:
    text = _safe_json_text(value)
    if not text:
        return None
    if ROCK_VERSION_RE.search(text):
        return "rock"
    if ATMOSPHERE_VERSION_RE.search(text):
        return "atmosphere"
    return None



def _special_version_matches_expected(expected: str | None, candidate: str | None) -> bool:
    expected_kind = _special_version_kind(expected)
    candidate_kind = _special_version_kind(candidate)
    if expected_kind or candidate_kind:
        return expected_kind == candidate_kind
    return True



def _special_version_kind_from_context(title: str | None, subtitle: str | None = None, desc: str | None = None, album: str | None = None) -> str | None:
    for value in (title, subtitle, desc, album):
        kind = _special_version_kind(value)
        if kind:
            return kind
    return None



def _special_version_matches_expected_context(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> bool:
    expected_kind = _special_version_kind_from_context(expected_title, expected_album)
    candidate_kind = _special_version_kind_from_context(candidate_title, candidate_subtitle, candidate_desc, candidate_album)
    if expected_kind or candidate_kind:
        return expected_kind == candidate_kind
    return True



def _special_version_similarity(left: str | None, right: str | None) -> float:
    left_core = _normalize_text_for_compare(_strip_special_version_tokens(left))
    right_core = _normalize_text_for_compare(_strip_special_version_tokens(right))
    if not left_core or not right_core:
        return 0.0
    if left_core == right_core:
        return 1.0
    return SequenceMatcher(None, left_core, right_core).ratio()



def _special_title_matches_expected(candidate_title: str | None, expected_title: str | None) -> bool:
    if _same_core_title(candidate_title, expected_title) and _special_version_matches_expected(candidate_title, expected_title):
        return True
    return False



def _special_title_matches_expected_context(candidate_title: str | None, expected_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None, expected_album: str | None = None) -> bool:
    if _same_core_title(candidate_title, expected_title) and _special_version_matches_expected_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album):
        return True
    return False



def _special_title_similarity(candidate_title: str | None, expected_title: str | None) -> float:
    return _special_version_similarity(candidate_title, expected_title)



def _special_title_matches_expected_for_score(candidate_title: str | None, expected_title: str | None) -> bool:
    return _special_title_matches_expected(candidate_title, expected_title)



def _special_title_matches_expected_for_select(candidate_title: str | None, expected_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None, expected_album: str | None = None) -> bool:
    return _special_title_matches_expected_context(candidate_title, expected_title, candidate_subtitle, candidate_desc, candidate_album, expected_album)



def _special_title_similarity_for_score(candidate_title: str | None, expected_title: str | None) -> float:
    return _special_title_similarity(candidate_title, expected_title)



def _special_title_similarity_for_compare(left: str | None, right: str | None) -> float:
    return _special_version_similarity(left, right)



def _special_title_matches(candidate_title: str | None, expected_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None, expected_album: str | None = None) -> bool:
    return _special_title_matches_expected_context(candidate_title, expected_title, candidate_subtitle, candidate_desc, candidate_album, expected_album)



def _special_title_score(left: str | None, right: str | None) -> float:
    return _special_version_similarity(left, right)



def _special_version_bonus(candidate_title: str | None, expected_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None, expected_album: str | None = None) -> int:
    return int(_special_title_matches(candidate_title, expected_title, candidate_subtitle, candidate_desc, candidate_album, expected_album))



def _special_version_similarity_bonus(candidate_title: str | None, expected_title: str | None) -> int:
    return int(_special_title_score(candidate_title, expected_title) * 100)



def _special_version_exact_bonus(candidate_title: str | None, expected_title: str | None) -> int:
    return int(_same_core_title(candidate_title, expected_title))



def _special_title_candidate_ok(candidate_title: str | None, expected_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None, expected_album: str | None = None) -> bool:
    return _special_title_matches(candidate_title, expected_title, candidate_subtitle, candidate_desc, candidate_album, expected_album)



def _special_title_candidate_similarity(candidate_title: str | None, expected_title: str | None) -> float:
    return _special_title_score(candidate_title, expected_title)



def _special_title_candidate_exact(candidate_title: str | None, expected_title: str | None) -> bool:
    return _same_core_title(candidate_title, expected_title)



def _special_title_candidate_version(candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> str | None:
    return _special_version_kind_from_context(candidate_title, candidate_subtitle, candidate_desc, candidate_album)



def _special_title_expected_version(expected_title: str | None, expected_album: str | None = None) -> str | None:
    return _special_version_kind_from_context(expected_title, expected_album)



def _special_title_versions_match(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> bool:
    return _special_version_matches_expected_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album)



def _special_title_core_match(left: str | None, right: str | None) -> bool:
    return _same_core_title(left, right)



def _special_title_core_similarity(left: str | None, right: str | None) -> float:
    return _special_version_similarity(left, right)



def _special_title_match(left: str | None, right: str | None, left_album: str | None = None, right_album: str | None = None) -> bool:
    return _special_version_matches_expected_context(right, right_album, left, None, None, left_album) and _same_core_title(left, right)



def _special_title_score_with_context(left: str | None, right: str | None) -> float:
    return _special_version_similarity(left, right)



def _special_title_context_bonus(candidate_title: str | None, expected_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None, expected_album: str | None = None) -> int:
    return int(_special_title_matches(candidate_title, expected_title, candidate_subtitle, candidate_desc, candidate_album, expected_album))



def _special_title_context_similarity(candidate_title: str | None, expected_title: str | None) -> int:
    return int(_special_title_score(candidate_title, expected_title) * 100)



def _special_title_context_exact(candidate_title: str | None, expected_title: str | None) -> int:
    return int(_same_core_title(candidate_title, expected_title))



def _special_title_context_ok(candidate_title: str | None, expected_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None, expected_album: str | None = None) -> bool:
    return _special_title_matches(candidate_title, expected_title, candidate_subtitle, candidate_desc, candidate_album, expected_album)



def _special_title_context_version(candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> str | None:
    return _special_version_kind_from_context(candidate_title, candidate_subtitle, candidate_desc, candidate_album)



def _special_title_context_expected_version(expected_title: str | None, expected_album: str | None = None) -> str | None:
    return _special_version_kind_from_context(expected_title, expected_album)



def _special_title_context_versions_match(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> bool:
    return _special_version_matches_expected_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album)



def _special_title_context_core_match(left: str | None, right: str | None) -> bool:
    return _same_core_title(left, right)



def _special_title_context_core_similarity(left: str | None, right: str | None) -> float:
    return _special_version_similarity(left, right)



def _special_title_context_match(left: str | None, right: str | None, left_album: str | None = None, right_album: str | None = None) -> bool:
    return _special_version_matches_expected_context(right, right_album, left, None, None, left_album) and _same_core_title(left, right)



def _special_title_context_score(left: str | None, right: str | None) -> float:
    return _special_version_similarity(left, right)



def _special_title_context_title_variants(title: str | None) -> list[str]:
    base = _safe_json_text(title)
    if not base:
        return []
    variants = [base]
    stripped = _strip_special_version_tokens(base)
    if stripped and stripped != base:
        variants.append(stripped)
    return _dedupe_preserve(variants)



def _special_title_candidate_variants(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_candidate_query_variants(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_expected_query_variants(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variants(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_bonus(title: str | None) -> int:
    return len(_special_title_context_title_variants(title))



def _special_title_query_variant_similarity(left: str | None, right: str | None) -> float:
    return _special_version_similarity(left, right)



def _special_title_query_variant_match(left: str | None, right: str | None) -> bool:
    return _same_core_title(left, right)



def _special_title_query_variant_ok(left: str | None, right: str | None) -> bool:
    return _same_core_title(left, right)



def _special_title_query_variant_score(left: str | None, right: str | None) -> float:
    return _special_version_similarity(left, right)



def _special_title_query_variant_exact(left: str | None, right: str | None) -> bool:
    return _same_core_title(left, right)



def _special_title_query_variant_clean(left: str | None) -> str:
    return _strip_special_version_tokens(left)



def _special_title_query_variant_normalized(left: str | None) -> str:
    return _normalize_text_for_compare(left)



def _special_title_query_variant_normalized_core(left: str | None) -> str:
    return _normalize_text_for_compare(_strip_special_version_tokens(left))



def _special_title_query_variant_kind(left: str | None) -> str | None:
    return _special_version_kind(left)



def _special_title_query_variant_matches_kind(left: str | None, right: str | None) -> bool:
    return _special_version_matches_expected(left, right)



def _special_title_query_variant_matches_kind_context(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> bool:
    return _special_version_matches_expected_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album)



def _special_title_query_variant_bonus_context(candidate_title: str | None, expected_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None, expected_album: str | None = None) -> int:
    return int(_special_title_query_variant_matches_kind_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album) and _same_core_title(candidate_title, expected_title))



def _special_title_query_variant_similarity_context(left: str | None, right: str | None) -> float:
    return _special_version_similarity(left, right)



def _special_title_query_variant_exact_context(left: str | None, right: str | None) -> bool:
    return _same_core_title(left, right)



def _special_title_query_variant_candidates(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_expected(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_all(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_all_unique(title: str | None) -> list[str]:
    return _dedupe_preserve(_special_title_context_title_variants(title))



def _special_title_query_variant_primary(title: str | None) -> str | None:
    variants = _special_title_context_title_variants(title)
    return variants[0] if variants else None



def _special_title_query_variant_secondary(title: str | None) -> str | None:
    variants = _special_title_context_title_variants(title)
    return variants[1] if len(variants) > 1 else None



def _special_title_query_variant_has_special(title: str | None) -> bool:
    return _special_version_kind(title) is not None



def _special_title_query_variant_has_same_core(left: str | None, right: str | None) -> bool:
    return _same_core_title(left, right)



def _special_title_query_variant_same_kind(left: str | None, right: str | None) -> bool:
    return _special_version_matches_expected(left, right)



def _special_title_query_variant_same_kind_context(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> bool:
    return _special_version_matches_expected_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album)



def _special_title_query_variant_score_context(candidate_title: str | None, expected_title: str | None) -> int:
    return int(_special_version_similarity(candidate_title, expected_title) * 100)



def _special_title_query_variant_match_context(candidate_title: str | None, expected_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None, expected_album: str | None = None) -> bool:
    return _special_version_matches_expected_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album) and _same_core_title(candidate_title, expected_title)



def _special_title_query_variant_preferred(candidate_title: str | None, expected_title: str | None) -> bool:
    return _same_core_title(candidate_title, expected_title)



def _special_title_query_variant_fallback(candidate_title: str | None, expected_title: str | None) -> bool:
    return _special_version_similarity(candidate_title, expected_title) >= 0.85



def _special_title_query_variant_result(candidate_title: str | None, expected_title: str | None) -> bool:
    return _special_title_query_variant_preferred(candidate_title, expected_title) or _special_title_query_variant_fallback(candidate_title, expected_title)



def _special_title_query_variant_result_context(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> bool:
    return _special_version_matches_expected_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album) and _special_title_query_variant_result(candidate_title, expected_title)



def _special_title_query_variant_score_result(candidate_title: str | None, expected_title: str | None) -> int:
    return int(_special_version_similarity(candidate_title, expected_title) * 100)



def _special_title_query_variant_exact_result(candidate_title: str | None, expected_title: str | None) -> int:
    return int(_same_core_title(candidate_title, expected_title))



def _special_title_query_variant_bonus_result(candidate_title: str | None, expected_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None, expected_album: str | None = None) -> int:
    return int(_special_title_query_variant_result_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album))



def _special_title_query_variant_all_scores(candidate_title: str | None, expected_title: str | None) -> tuple[int, int]:
    return _special_title_query_variant_exact_result(candidate_title, expected_title), _special_title_query_variant_score_result(candidate_title, expected_title)



def _special_title_query_variant_all_ok(candidate_title: str | None, expected_title: str | None) -> bool:
    return _special_title_query_variant_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_match(candidate_title: str | None, expected_title: str | None) -> bool:
    return _same_core_title(candidate_title, expected_title)



def _special_title_query_variant_stripped_similarity(candidate_title: str | None, expected_title: str | None) -> float:
    return _special_version_similarity(candidate_title, expected_title)



def _special_title_query_variant_stripped_ok(candidate_title: str | None, expected_title: str | None) -> bool:
    return _special_title_query_variant_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_score(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_score_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_exact(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_exact_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_bonus(candidate_title: str | None, expected_title: str | None) -> int:
    return int(_special_title_query_variant_result(candidate_title, expected_title))



def _special_title_query_variant_stripped_candidates(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_stripped_expected(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_stripped_all(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_stripped_primary(title: str | None) -> str | None:
    return _special_title_query_variant_primary(title)



def _special_title_query_variant_stripped_secondary(title: str | None) -> str | None:
    return _special_title_query_variant_secondary(title)



def _special_title_query_variant_stripped_kind(title: str | None) -> str | None:
    return _special_version_kind(title)



def _special_title_query_variant_stripped_kind_match(left: str | None, right: str | None) -> bool:
    return _special_version_matches_expected(left, right)



def _special_title_query_variant_stripped_kind_match_context(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> bool:
    return _special_version_matches_expected_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album)



def _special_title_query_variant_stripped_core(candidate_title: str | None, expected_title: str | None) -> bool:
    return _same_core_title(candidate_title, expected_title)



def _special_title_query_variant_stripped_core_similarity(candidate_title: str | None, expected_title: str | None) -> float:
    return _special_version_similarity(candidate_title, expected_title)



def _special_title_query_variant_stripped_match_context(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> bool:
    return _special_title_query_variant_result_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album)



def _special_title_query_variant_stripped_bonus_context(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> int:
    return _special_title_query_variant_bonus_result(candidate_title, expected_title, candidate_subtitle, candidate_desc, candidate_album, expected_album)



def _special_title_query_variant_stripped_score_context(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_score_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_exact_context(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_exact_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_all_scores(candidate_title: str | None, expected_title: str | None) -> tuple[int, int]:
    return _special_title_query_variant_all_scores(candidate_title, expected_title)



def _special_title_query_variant_stripped_ok_context(candidate_title: str | None, expected_title: str | None) -> bool:
    return _special_title_query_variant_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value(title: str | None) -> str:
    return _strip_special_version_tokens(title)



def _special_title_query_variant_stripped_norm(title: str | None) -> str:
    return _normalize_text_for_compare(_strip_special_version_tokens(title))



def _special_title_query_variant_stripped_values(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_stripped_value_ok(left: str | None, right: str | None) -> bool:
    return _same_core_title(left, right)



def _special_title_query_variant_stripped_value_score(left: str | None, right: str | None) -> float:
    return _special_version_similarity(left, right)



def _special_title_query_variant_stripped_value_kind(value: str | None) -> str | None:
    return _special_version_kind(value)



def _special_title_query_variant_stripped_value_kind_match(left: str | None, right: str | None) -> bool:
    return _special_version_matches_expected(left, right)



def _special_title_query_variant_stripped_value_kind_match_context(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> bool:
    return _special_version_matches_expected_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album)



def _special_title_query_variant_stripped_value_core(left: str | None, right: str | None) -> bool:
    return _same_core_title(left, right)



def _special_title_query_variant_stripped_value_core_score(left: str | None, right: str | None) -> float:
    return _special_version_similarity(left, right)



def _special_title_query_variant_stripped_value_match(candidate_title: str | None, expected_title: str | None) -> bool:
    return _special_title_query_variant_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_bonus(candidate_title: str | None, expected_title: str | None) -> int:
    return int(_special_title_query_variant_result(candidate_title, expected_title))



def _special_title_query_variant_stripped_value_score_int(candidate_title: str | None, expected_title: str | None) -> int:
    return int(_special_title_query_variant_score_result(candidate_title, expected_title))



def _special_title_query_variant_stripped_value_exact_int(candidate_title: str | None, expected_title: str | None) -> int:
    return int(_special_title_query_variant_exact_result(candidate_title, expected_title))



def _special_title_query_variant_stripped_value_candidates(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_stripped_value_expected(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_stripped_value_all(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_stripped_value_primary(title: str | None) -> str | None:
    return _special_title_query_variant_primary(title)



def _special_title_query_variant_stripped_value_secondary(title: str | None) -> str | None:
    return _special_title_query_variant_secondary(title)



def _special_title_query_variant_stripped_value_kind_only(title: str | None) -> str | None:
    return _special_version_kind(title)



def _special_title_query_variant_stripped_value_kind_match_only(left: str | None, right: str | None) -> bool:
    return _special_version_matches_expected(left, right)



def _special_title_query_variant_stripped_value_match_only(left: str | None, right: str | None) -> bool:
    return _special_title_query_variant_result(left, right)



def _special_title_query_variant_stripped_value_score_only(left: str | None, right: str | None) -> float:
    return _special_title_query_variant_score_result(left, right)



def _special_title_query_variant_stripped_value_exact_only(left: str | None, right: str | None) -> int:
    return _special_title_query_variant_exact_result(left, right)



def _special_title_query_variant_stripped_value_bonus_only(left: str | None, right: str | None) -> int:
    return int(_special_title_query_variant_result(left, right))



def _special_title_query_variant_stripped_value_match_context_only(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> bool:
    return _special_title_query_variant_result_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album)



def _special_title_query_variant_stripped_value_bonus_context_only(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> int:
    return _special_title_query_variant_bonus_result(candidate_title, expected_title, candidate_subtitle, candidate_desc, candidate_album, expected_album)



def _special_title_query_variant_stripped_value_score_context_only(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_score_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_exact_context_only(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_exact_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_ok_context_only(candidate_title: str | None, expected_title: str | None) -> bool:
    return _special_title_query_variant_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_normalized(title: str | None) -> str:
    return _normalize_text_for_compare(title)



def _special_title_query_variant_stripped_value_normalized_core(title: str | None) -> str:
    return _normalize_text_for_compare(_strip_special_version_tokens(title))



def _special_title_query_variant_stripped_value_same_core(left: str | None, right: str | None) -> bool:
    return _same_core_title(left, right)



def _special_title_query_variant_stripped_value_same_kind(left: str | None, right: str | None) -> bool:
    return _special_version_matches_expected(left, right)



def _special_title_query_variant_stripped_value_same_kind_context(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> bool:
    return _special_version_matches_expected_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album)



def _special_title_query_variant_stripped_value_same_result(candidate_title: str | None, expected_title: str | None) -> bool:
    return _special_title_query_variant_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_score(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_score_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_exact(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_exact_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_bonus(candidate_title: str | None, expected_title: str | None) -> int:
    return int(_special_title_query_variant_result(candidate_title, expected_title))



def _special_title_query_variant_stripped_value_same_context(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> bool:
    return _special_title_query_variant_result_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album)



def _special_title_query_variant_stripped_value_same_context_bonus(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> int:
    return _special_title_query_variant_bonus_result(candidate_title, expected_title, candidate_subtitle, candidate_desc, candidate_album, expected_album)



def _special_title_query_variant_stripped_value_same_context_score(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_score_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_exact(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_exact_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_ok(candidate_title: str | None, expected_title: str | None) -> bool:
    return _special_title_query_variant_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_normalized(title: str | None) -> str:
    return _normalize_text_for_compare(title)



def _special_title_query_variant_stripped_value_same_context_normalized_core(title: str | None) -> str:
    return _normalize_text_for_compare(_strip_special_version_tokens(title))



def _special_title_query_variant_stripped_value_same_context_core(left: str | None, right: str | None) -> bool:
    return _same_core_title(left, right)



def _special_title_query_variant_stripped_value_same_context_kind(left: str | None, right: str | None) -> bool:
    return _special_version_matches_expected(left, right)



def _special_title_query_variant_stripped_value_same_context_kind_full(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> bool:
    return _special_version_matches_expected_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album)



def _special_title_query_variant_stripped_value_same_context_result(candidate_title: str | None, expected_title: str | None) -> bool:
    return _special_title_query_variant_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_score_int(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_score_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_exact_int(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_exact_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_bonus_int(candidate_title: str | None, expected_title: str | None) -> int:
    return int(_special_title_query_variant_result(candidate_title, expected_title))



def _special_title_query_variant_stripped_value_same_context_candidates(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_stripped_value_same_context_expected(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_stripped_value_same_context_all(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_stripped_value_same_context_primary(title: str | None) -> str | None:
    return _special_title_query_variant_primary(title)



def _special_title_query_variant_stripped_value_same_context_secondary(title: str | None) -> str | None:
    return _special_title_query_variant_secondary(title)



def _special_title_query_variant_stripped_value_same_context_kind_only(title: str | None) -> str | None:
    return _special_version_kind(title)



def _special_title_query_variant_stripped_value_same_context_kind_match_only(left: str | None, right: str | None) -> bool:
    return _special_version_matches_expected(left, right)



def _special_title_query_variant_stripped_value_same_context_match_only(left: str | None, right: str | None) -> bool:
    return _special_title_query_variant_result(left, right)



def _special_title_query_variant_stripped_value_same_context_score_only(left: str | None, right: str | None) -> float:
    return _special_title_query_variant_score_result(left, right)



def _special_title_query_variant_stripped_value_same_context_exact_only(left: str | None, right: str | None) -> int:
    return _special_title_query_variant_exact_result(left, right)



def _special_title_query_variant_stripped_value_same_context_bonus_only(left: str | None, right: str | None) -> int:
    return int(_special_title_query_variant_result(left, right))



def _special_title_query_variant_stripped_value_same_context_match_context_only(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> bool:
    return _special_title_query_variant_result_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album)



def _special_title_query_variant_stripped_value_same_context_bonus_context_only(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> int:
    return _special_title_query_variant_bonus_result(candidate_title, expected_title, candidate_subtitle, candidate_desc, candidate_album, expected_album)



def _special_title_query_variant_stripped_value_same_context_score_context_only(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_score_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_exact_context_only(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_exact_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_ok_context_only(candidate_title: str | None, expected_title: str | None) -> bool:
    return _special_title_query_variant_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_normalized_value(title: str | None) -> str:
    return _normalize_text_for_compare(title)



def _special_title_query_variant_stripped_value_same_context_normalized_core_value(title: str | None) -> str:
    return _normalize_text_for_compare(_strip_special_version_tokens(title))



def _special_title_query_variant_stripped_value_same_context_core_value(left: str | None, right: str | None) -> bool:
    return _same_core_title(left, right)



def _special_title_query_variant_stripped_value_same_context_kind_value(left: str | None, right: str | None) -> bool:
    return _special_version_matches_expected(left, right)



def _special_title_query_variant_stripped_value_same_context_kind_full_value(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> bool:
    return _special_version_matches_expected_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album)



def _special_title_query_variant_stripped_value_same_context_result_value(candidate_title: str | None, expected_title: str | None) -> bool:
    return _special_title_query_variant_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_score_int_value(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_score_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_exact_int_value(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_exact_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_bonus_int_value(candidate_title: str | None, expected_title: str | None) -> int:
    return int(_special_title_query_variant_result(candidate_title, expected_title))



def _special_title_query_variant_stripped_value_same_context_candidates_value(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_stripped_value_same_context_expected_value(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_stripped_value_same_context_all_value(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_stripped_value_same_context_primary_value(title: str | None) -> str | None:
    return _special_title_query_variant_primary(title)



def _special_title_query_variant_stripped_value_same_context_secondary_value(title: str | None) -> str | None:
    return _special_title_query_variant_secondary(title)



def _special_title_query_variant_stripped_value_same_context_kind_only_value(title: str | None) -> str | None:
    return _special_version_kind(title)



def _special_title_query_variant_stripped_value_same_context_kind_match_only_value(left: str | None, right: str | None) -> bool:
    return _special_version_matches_expected(left, right)



def _special_title_query_variant_stripped_value_same_context_match_only_value(left: str | None, right: str | None) -> bool:
    return _special_title_query_variant_result(left, right)



def _special_title_query_variant_stripped_value_same_context_score_only_value(left: str | None, right: str | None) -> float:
    return _special_title_query_variant_score_result(left, right)



def _special_title_query_variant_stripped_value_same_context_exact_only_value(left: str | None, right: str | None) -> int:
    return _special_title_query_variant_exact_result(left, right)



def _special_title_query_variant_stripped_value_same_context_bonus_only_value(left: str | None, right: str | None) -> int:
    return int(_special_title_query_variant_result(left, right))



def _special_title_query_variant_stripped_value_same_context_match_context_only_value(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> bool:
    return _special_title_query_variant_result_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album)



def _special_title_query_variant_stripped_value_same_context_bonus_context_only_value(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> int:
    return _special_title_query_variant_bonus_result(candidate_title, expected_title, candidate_subtitle, candidate_desc, candidate_album, expected_album)



def _special_title_query_variant_stripped_value_same_context_score_context_only_value(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_score_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_exact_context_only_value(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_exact_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_ok_context_only_value(candidate_title: str | None, expected_title: str | None) -> bool:
    return _special_title_query_variant_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_normalized_value_only(title: str | None) -> str:
    return _normalize_text_for_compare(title)



def _special_title_query_variant_stripped_value_same_context_normalized_core_value_only(title: str | None) -> str:
    return _normalize_text_for_compare(_strip_special_version_tokens(title))



def _special_title_query_variant_stripped_value_same_context_core_value_only(left: str | None, right: str | None) -> bool:
    return _same_core_title(left, right)



def _special_title_query_variant_stripped_value_same_context_kind_value_only(left: str | None, right: str | None) -> bool:
    return _special_version_matches_expected(left, right)



def _special_title_query_variant_stripped_value_same_context_kind_full_value_only(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> bool:
    return _special_version_matches_expected_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album)



def _special_title_query_variant_stripped_value_same_context_result_value_only(candidate_title: str | None, expected_title: str | None) -> bool:
    return _special_title_query_variant_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_score_int_value_only(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_score_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_exact_int_value_only(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_exact_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_bonus_int_value_only(candidate_title: str | None, expected_title: str | None) -> int:
    return int(_special_title_query_variant_result(candidate_title, expected_title))



def _special_title_query_variant_stripped_value_same_context_candidates_value_only(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_stripped_value_same_context_expected_value_only(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_stripped_value_same_context_all_value_only(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_stripped_value_same_context_primary_value_only(title: str | None) -> str | None:
    return _special_title_query_variant_primary(title)



def _special_title_query_variant_stripped_value_same_context_secondary_value_only(title: str | None) -> str | None:
    return _special_title_query_variant_secondary(title)



def _special_title_query_variant_stripped_value_same_context_kind_only_value_only(title: str | None) -> str | None:
    return _special_version_kind(title)



def _special_title_query_variant_stripped_value_same_context_kind_match_only_value_only(left: str | None, right: str | None) -> bool:
    return _special_version_matches_expected(left, right)



def _special_title_query_variant_stripped_value_same_context_match_only_value_only(left: str | None, right: str | None) -> bool:
    return _special_title_query_variant_result(left, right)



def _special_title_query_variant_stripped_value_same_context_score_only_value_only(left: str | None, right: str | None) -> float:
    return _special_title_query_variant_score_result(left, right)



def _special_title_query_variant_stripped_value_same_context_exact_only_value_only(left: str | None, right: str | None) -> int:
    return _special_title_query_variant_exact_result(left, right)



def _special_title_query_variant_stripped_value_same_context_bonus_only_value_only(left: str | None, right: str | None) -> int:
    return int(_special_title_query_variant_result(left, right))



def _special_title_query_variant_stripped_value_same_context_match_context_only_value_only(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> bool:
    return _special_title_query_variant_result_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album)



def _special_title_query_variant_stripped_value_same_context_bonus_context_only_value_only(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> int:
    return _special_title_query_variant_bonus_result(candidate_title, expected_title, candidate_subtitle, candidate_desc, candidate_album, expected_album)



def _special_title_query_variant_stripped_value_same_context_score_context_only_value_only(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_score_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_exact_context_only_value_only(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_exact_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_ok_context_only_value_only(candidate_title: str | None, expected_title: str | None) -> bool:
    return _special_title_query_variant_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_normalized_value_only_only(title: str | None) -> str:
    return _normalize_text_for_compare(title)



def _special_title_query_variant_stripped_value_same_context_normalized_core_value_only_only(title: str | None) -> str:
    return _normalize_text_for_compare(_strip_special_version_tokens(title))



def _special_title_query_variant_stripped_value_same_context_core_value_only_only(left: str | None, right: str | None) -> bool:
    return _same_core_title(left, right)



def _special_title_query_variant_stripped_value_same_context_kind_value_only_only(left: str | None, right: str | None) -> bool:
    return _special_version_matches_expected(left, right)



def _special_title_query_variant_stripped_value_same_context_kind_full_value_only_only(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> bool:
    return _special_version_matches_expected_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album)



def _special_title_query_variant_stripped_value_same_context_result_value_only_only(candidate_title: str | None, expected_title: str | None) -> bool:
    return _special_title_query_variant_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_score_int_value_only_only(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_score_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_exact_int_value_only_only(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_exact_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_bonus_int_value_only_only(candidate_title: str | None, expected_title: str | None) -> int:
    return int(_special_title_query_variant_result(candidate_title, expected_title))



def _special_title_query_variant_stripped_value_same_context_candidates_value_only_only(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_stripped_value_same_context_expected_value_only_only(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_stripped_value_same_context_all_value_only_only(title: str | None) -> list[str]:
    return _special_title_context_title_variants(title)



def _special_title_query_variant_stripped_value_same_context_primary_value_only_only(title: str | None) -> str | None:
    return _special_title_query_variant_primary(title)



def _special_title_query_variant_stripped_value_same_context_secondary_value_only_only(title: str | None) -> str | None:
    return _special_title_query_variant_secondary(title)



def _special_title_query_variant_stripped_value_same_context_kind_only_value_only_only(title: str | None) -> str | None:
    return _special_version_kind(title)



def _special_title_query_variant_stripped_value_same_context_kind_match_only_value_only_only(left: str | None, right: str | None) -> bool:
    return _special_version_matches_expected(left, right)



def _special_title_query_variant_stripped_value_same_context_match_only_value_only_only(left: str | None, right: str | None) -> bool:
    return _special_title_query_variant_result(left, right)



def _special_title_query_variant_stripped_value_same_context_score_only_value_only_only(left: str | None, right: str | None) -> float:
    return _special_title_query_variant_score_result(left, right)



def _special_title_query_variant_stripped_value_same_context_exact_only_value_only_only(left: str | None, right: str | None) -> int:
    return _special_title_query_variantExact_result(left, right)



def _special_title_query_variant_stripped_value_same_context_bonus_only_value_only_only(left: str | None, right: str | None) -> int:
    return int(_special_title_query_variant_result(left, right))



def _special_title_query_variant_stripped_value_same_context_match_context_only_value_only_only(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> bool:
    return _special_title_query_variant_result_context(expected_title, expected_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album)



def _special_title_query_variant_stripped_value_same_context_bonus_context_only_value_only_only(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> int:
    return _special_title_query_variant_bonus_result(candidate_title, expected_title, candidate_subtitle, candidate_desc, candidate_album, expected_album)



def _special_title_query_variant_stripped_value_same_context_score_context_only_value_only_only(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_score_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_exact_context_only_value_only_only(candidate_title: str | None, expected_title: str | None) -> int:
    return _special_title_query_variant_exact_result(candidate_title, expected_title)



def _special_title_query_variant_stripped_value_same_context_ok_context_only_value_only_only(candidate_title: str | None, expected_title: str | None) -> bool:
    return _special_title_query_variant_result(candidate_title, expected_title)



def _search_queries(title: str, artist: str) -> list[tuple[str, str]]:
    title_variants = _title_variants(title)
    artist_variants = _artist_variants(artist)
    queries = []
    for t in title_variants:
        for a in artist_variants or [artist]:
            query = " ".join(part for part in [t, a] if part).strip()
            if query:
                queries.append((t, a))
    for a in artist_variants:
        queries.append((title, a))
    for t in title_variants:
        queries.append((t, ""))
    return _dedupe_preserve([f"{t}\t{a}" for t, a in queries])



def _decode_queries(values: list[str]) -> list[tuple[str, str]]:
    out = []
    for value in values:
        if "\t" in value:
            t, a = value.split("\t", 1)
            out.append((t, a))
    return out



def _normalized_match(left: str | None, right: str | None) -> bool:
    return _clean_track_query_part(left).casefold() == _clean_track_query_part(right).casefold()



def _text_similarity(left: str | None, right: str | None) -> float:
    left_norm = _clean_track_query_part(left).casefold()
    right_norm = _clean_track_query_part(right).casefold()
    if not left_norm or not right_norm:
        return 0.0
    if left_norm == right_norm:
        return 1.0
    return SequenceMatcher(None, left_norm, right_norm).ratio()



def _cjk_only_text(value: str | None) -> str:
    text = re.sub(r"\s+", "", _clean_track_query_part(value))
    if not text:
        return ""
    if ENG_RE.search(text) or any(ch.isdigit() for ch in text):
        return ""
    return text if CJK_RE.search(text) else ""



def _loose_cjk_title_match(left: str | None, right: str | None) -> bool:
    left_cjk = _cjk_only_text(left)
    right_cjk = _cjk_only_text(right)
    if not left_cjk or not right_cjk:
        return False
    if left_cjk == right_cjk:
        return True
    if abs(len(left_cjk) - len(right_cjk)) > 1:
        return False
    return SequenceMatcher(None, left_cjk, right_cjk).ratio() >= 0.5



def _version_kind(value: str | None) -> str:
    text = _safe_json_text(value)
    if not text:
        return "original"
    if INST_VERSION_RE.search(text):
        return "instrumental"
    if COVER_VERSION_RE.search(text):
        return "cover"
    if REMIX_VERSION_RE.search(text):
        return "remix"
    if LIVE_VERSION_RE.search(text):
        return "live"
    return "original"



def _expected_version_kind(title: str | None, album: str | None = None) -> str:
    return _version_kind(" ".join(part for part in [title, album] if part))



def _candidate_version_kind(title: str | None, subtitle: str | None = None, desc: str | None = None, album: str | None = None) -> str:
    primary = _version_kind(" ".join(part for part in [title, subtitle, desc] if part))
    if primary != "original":
        return primary
    album_kind = _version_kind(album)
    return album_kind if album_kind in {"live", "instrumental", "cover"} else "original"



def _version_matches_expected(expected_title: str | None, expected_album: str | None, candidate_title: str | None, candidate_subtitle: str | None = None, candidate_desc: str | None = None, candidate_album: str | None = None) -> bool:
    expected_kind = _expected_version_kind(expected_title, expected_album)
    candidate_kind = _candidate_version_kind(candidate_title, candidate_subtitle, candidate_desc, candidate_album)
    return expected_kind == candidate_kind



def _artist_matches_expected(candidate_artist: str | None, expected_artist: str | None) -> bool:
    expected_variants = {_clean_track_query_part(v).casefold() for v in _artist_variants(expected_artist) if _clean_track_query_part(v)}
    if not expected_variants:
        return True
    candidate_norm = _clean_track_query_part(candidate_artist).casefold()
    if candidate_norm in expected_variants:
        return True
    if any(candidate_norm in variant or variant in candidate_norm for variant in expected_variants if variant):
        return True
    return any(SequenceMatcher(None, candidate_norm, variant).ratio() >= 0.82 for variant in expected_variants if variant)



def _title_matches_expected(candidate_title: str | None, expected_title: str | None) -> bool:
    expected_variants = {_clean_track_query_part(v).casefold() for v in _title_variants(expected_title) if _clean_track_query_part(v)}
    if not expected_variants:
        return True
    candidate_norm = _clean_track_query_part(candidate_title).casefold()
    if candidate_norm in expected_variants:
        return True
    if any(_loose_cjk_title_match(candidate_norm, variant) for variant in expected_variants if variant):
        return True
    return any(SequenceMatcher(None, candidate_norm, variant).ratio() >= 0.72 for variant in expected_variants if variant)



def _has_version_noise(value: str | None) -> bool:
    return bool(VERSION_NOISE_RE.search(_safe_json_text(value)))



def _contains_cjk(value: str | None) -> bool:
    return bool(CJK_RE.search(_safe_json_text(value)))



def _select_better(best, best_score, candidate, score, candidate_title: str, candidate_artist: str, wanted_title: str, wanted_artist: str, wanted_album: str = ""):
    candidate_subtitle = _safe_json_text(candidate.get("subtitle") if isinstance(candidate, dict) else "")
    candidate_desc = _safe_json_text(candidate.get("desc") if isinstance(candidate, dict) else "")
    candidate_album = _safe_json_text((candidate.get("album") or {}).get("name") if isinstance(candidate, dict) else "")
    if not _artist_matches_expected(candidate_artist, wanted_artist):
        return best, best_score
    if not _version_matches_expected(wanted_title, wanted_album, candidate_title, candidate_subtitle, candidate_desc, candidate_album):
        return best, best_score
    if not _title_matches_expected(candidate_title, wanted_title):
        return best, best_score
    if best is None or score > best_score:
        return candidate, score
    if score == best_score:
        best_title = _safe_json_text(best.get("name") if isinstance(best, dict) else "")
        current_bonus = int(_contains_cjk(candidate_title)) + int(_normalized_match(candidate_artist, wanted_artist))
        best_bonus = int(_contains_cjk(best_title)) + int(_normalized_match(_safe_json_text(best.get("artist_name") if isinstance(best, dict) else ""), wanted_artist))
        if current_bonus > best_bonus:
            return candidate, score
    return best, best_score


def _safe_json_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _decode_possible_base64(value: str | None) -> str:
    text = _safe_json_text(value)
    if not text:
        return ""
    try:
        decoded = base64.b64decode(text).decode("utf-8", errors="ignore").strip()
        if decoded:
            return decoded
    except Exception:
        pass
    return text



def _pkcs7_pad(data: bytes) -> bytes:
    pad_len = 16 - (len(data) % 16)
    return data + bytes([pad_len]) * pad_len



def _aes_encrypt_base64(plain_text: str, key: str) -> str:
    cipher = AES.new(key.encode("utf-8"), AES.MODE_CBC, NETEASE_IV)
    encrypted = cipher.encrypt(_pkcs7_pad(plain_text.encode("utf-8")))
    return base64.b64encode(encrypted).decode("utf-8")



def _netease_random_key(length: int = 16) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(random.choice(alphabet) for _ in range(length))



def _netease_rsa_encrypt(text: str) -> str:
    reversed_hex = text[::-1].encode("utf-8").hex()
    rs = pow(int(reversed_hex, 16), int(NETEASE_RSA_EXPONENT, 16), int(NETEASE_RSA_MODULUS, 16))
    return format(rs, "x").zfill(256)



def _netease_weapi_payload(params: dict) -> dict[str, str]:
    plain = json.dumps(params, ensure_ascii=False, separators=(",", ":"))
    secret_key = _netease_random_key()
    enc_text = _aes_encrypt_base64(_aes_encrypt_base64(plain, NETEASE_NONCE), secret_key)
    return {"params": enc_text, "encSecKey": _netease_rsa_encrypt(secret_key)}



def _extract_qq_song_list(data: dict) -> list[dict]:
    return (((data or {}).get("req_1") or {}).get("data") or {}).get("body", {}).get("song", {}).get("list") or []



def _qq_search_payload(query: str, search_type: int = 0, num_per_page: int = 10, page_num: int = 1) -> dict:
    return {
        "req_1": {
            "method": "DoSearchForQQMusicDesktop",
            "module": "music.search.SearchCgiService",
            "param": {
                "query": query,
                "search_type": search_type,
                "num_per_page": num_per_page,
                "page_num": page_num,
            },
        }
    }



def _qq_song_mid(song: dict) -> str:
    return _safe_json_text(song.get("songmid") or song.get("mid") or song.get("id"))



def _netease_song_id(song: dict) -> str:
    return _safe_json_text(song.get("id"))


def _clean_track_query_part(value: str | None) -> str:
    text = _safe_json_text(value)
    if not text:
        return ""
    text = re.sub(r"\s*[\[(（【].*?[\])）】]\s*", " ", text)
    text = re.sub(r"\b(remaster(?:ed)?|live|bonus track|instrumental|伴奏|karaoke|off vocal)\b", " ", text, flags=re.I)
    text = re.sub(r"\s+", " ", text).strip(" -")
    return text


def _netease_song_artist_name(song: dict) -> str:
    artists = song.get("artists") or song.get("ar") or []
    names = [_safe_json_text((artist or {}).get("name")) for artist in artists if artist]
    return ", ".join(name for name in names if name)


def _netease_song_album_name(song: dict) -> str:
    album = song.get("album") or song.get("al") or {}
    return _safe_json_text(album.get("name"))


def _qq_song_artist_name(song: dict) -> str:
    singers = song.get("singer") or song.get("singers") or []
    names = [_safe_json_text((artist or {}).get("name")) for artist in singers if artist]
    return ", ".join(name for name in names if name)


def _qq_song_album_name(song: dict) -> str:
    album = song.get("album") or {}
    return _safe_json_text(album.get("name") or album.get("title"))


def _duration_close(left_ms: int | None, right_ms: int | None, tolerance_ms: int = 3000) -> bool:
    if not left_ms or not right_ms:
        return True
    return abs(int(left_ms) - int(right_ms)) <= tolerance_ms


def _score_candidate(title: str, artist: str, album: str, duration_ms: int | None, *, candidate_title: str, candidate_artist: str, candidate_album: str, candidate_duration_ms: int | None, candidate_subtitle: str = "", candidate_desc: str = "") -> tuple[int, int, int, int, int, int, int, int, int, int]:
    exact_title = int(_normalized_match(title, candidate_title))
    exact_artist = int(_normalized_match(artist, candidate_artist))
    artist_match = int(_artist_matches_expected(candidate_artist, artist))
    exact_album = int(bool(album) and _normalized_match(album, candidate_album))
    duration_match = int(_duration_close(duration_ms, candidate_duration_ms))
    title_similarity = int(_text_similarity(title, candidate_title) * 100)
    artist_similarity = int(_text_similarity(artist, candidate_artist) * 100)
    cjk_loose = int(_loose_cjk_title_match(title, candidate_title))
    extra_meta = " ".join(part for part in [candidate_title, candidate_subtitle, candidate_desc] if part)
    ascii_penalty = 1 if ENG_RE.search(_safe_json_text(extra_meta)) and not ENG_RE.search(_safe_json_text(title)) else 0
    penalty = (2 if _has_version_noise(extra_meta) and not _has_version_noise(title) else 0) + ascii_penalty
    self_album_bonus = int(bool((not album) and candidate_album and _normalized_match(candidate_album, candidate_title)))
    score = exact_title * 8 + cjk_loose * 5 + artist_match * 5 + exact_artist * 3 + self_album_bonus * 2 + exact_album * 4 + duration_match * 3 + title_similarity // 10 + artist_similarity // 12 - penalty
    return (score, exact_title, cjk_loose, artist_match, exact_artist, self_album_bonus, exact_album, duration_match, -penalty, title_similarity)


async def search_netease_track(title: str, artist: str, album: str = "", duration_ms: Optional[int] = None) -> dict | None:
    best = None
    best_score = None
    for title_query, artist_query in _decode_queries(_search_queries(title, artist)):
        query = " ".join(part for part in [title_query, artist_query] if part).strip()
        if not query:
            continue
        params = {
            "s": query,
            "type": 1,
            "limit": 10,
            "offset": 0,
        }
        data = await _netease_public_json_get(NETEASE_SEARCH_API, params)
        songs = ((data or {}).get("result") or {}).get("songs") or []
        for song in songs:
            candidate_title = _safe_json_text(song.get("name"))
            candidate_artist = _netease_song_artist_name(song)
            candidate_album = _netease_song_album_name(song)
            candidate_duration_ms = song.get("duration") or song.get("dt")
            score = _score_candidate(title, artist, album, duration_ms, candidate_title=candidate_title, candidate_artist=candidate_artist, candidate_album=candidate_album, candidate_duration_ms=candidate_duration_ms, candidate_subtitle="", candidate_desc="")
            song = dict(song)
            song["artist_name"] = candidate_artist
            best, best_score = _select_better(best, best_score, song, score, candidate_title, candidate_artist, title, artist, album)
    return best


async def fetch_netease_lyrics(title: str, artist: str, album: str = "", duration_ms: Optional[int] = None) -> tuple[str, str]:
    song = await search_netease_track(title, artist, album, duration_ms)
    if not song:
        return "", ""
    song_id = _netease_song_id(song)
    if not song_id:
        return "", ""
    params = {
        "csrf_token": "",
        "id": song_id,
        "os": "pc",
        "lv": "-1",
        "kv": "-1",
        "tv": "-1",
    }
    data = await _netease_json_get(NETEASE_WEAPI_LYRIC, params)
    lyric = _safe_json_text(((data or {}).get("lrc") or {}).get("lyric"))
    translated = _safe_json_text(((data or {}).get("tlyric") or {}).get("lyric"))
    if not lyric and not translated:
        return "", ""
    combined = lyric
    if translated:
        combined = (lyric + "\n\n[Translation]\n" + translated).strip() if lyric else translated
    return combined, "NetEase"


async def search_qq_track(title: str, artist: str, album: str = "", duration_ms: Optional[int] = None) -> dict | None:
    best = None
    best_score = None
    queries = _decode_queries(_search_queries(title, artist))
    for _attempt in range(3):
        for title_query, artist_query in queries:
            query = " ".join(part for part in [title_query, artist_query] if part).strip()
            if not query:
                continue
            data = await _qq_json_get(QQ_SEARCH_API, _qq_search_payload(query, search_type=0, num_per_page=10, page_num=1))
            songs = _extract_qq_song_list(data)
            for song in songs:
                candidate_title = _safe_json_text(song.get("title") or song.get("songname") or song.get("name"))
                candidate_artist = _qq_song_artist_name(song)
                candidate_album = _qq_song_album_name(song)
                candidate_duration_ms = (song.get("interval") or 0) * 1000 if song.get("interval") else None
                score = _score_candidate(title, artist, album, duration_ms, candidate_title=candidate_title, candidate_artist=candidate_artist, candidate_album=candidate_album, candidate_duration_ms=candidate_duration_ms, candidate_subtitle=_safe_json_text(song.get("subtitle")), candidate_desc=_safe_json_text(song.get("desc")))
                song = dict(song)
                song["artist_name"] = candidate_artist
                best, best_score = _select_better(best, best_score, song, score, candidate_title, candidate_artist, title, artist, album)
        if best is not None:
            return best
    return best


def _build_metadata_match(song: dict, *, source: str, title_key: str = "title", artist_key: str = "artist_name") -> dict[str, str] | None:
    matched_title = _safe_json_text(song.get(title_key) or song.get("songname") or song.get("name"))
    matched_artist = _safe_json_text(song.get(artist_key) or song.get("artist_name") or _qq_song_artist_name(song) or _netease_song_artist_name(song))
    matched_album = _safe_json_text(song.get("matched_album") or _qq_song_album_name(song) or _netease_song_album_name(song))
    if not matched_title or not matched_artist:
        return None
    return {
        "title": matched_title,
        "artist": matched_artist,
        "album": matched_album,
        "matched_title": matched_title,
        "matched_artist": matched_artist,
        "matched_album": matched_album,
        "match_source": source,
        "match_version": _candidate_version_kind(
            matched_title,
            _safe_json_text(song.get("subtitle")),
            _safe_json_text(song.get("desc")),
            matched_album,
        ),
        "songmid": _qq_song_mid(song),
        "songid": _safe_json_text(song.get("id")),
    }


async def match_qq_track_metadata(title: str, artist: str, album: str = "", duration_ms: Optional[int] = None) -> dict[str, str] | None:
    song = await search_qq_track(title, artist, album, duration_ms)
    if not song:
        return None
    return _build_metadata_match(song, source="QQMusic")


async def match_netease_track_metadata(title: str, artist: str, album: str = "", duration_ms: Optional[int] = None) -> dict[str, str] | None:
    song = await search_netease_track(title, artist, album, duration_ms)
    if not song:
        return None
    song = dict(song)
    song["artist_name"] = _netease_song_artist_name(song)
    song["matched_album"] = _netease_song_album_name(song)
    return _build_metadata_match(song, source="NetEase", title_key="name", artist_key="artist_name")


async def match_track_metadata(title: str, artist: str, album: str = "", duration_ms: Optional[int] = None) -> dict[str, str] | None:
    for matcher in (match_qq_track_metadata, match_netease_track_metadata):
        try:
            match = await matcher(title, artist, album, duration_ms)
        except Exception:
            continue
        if match:
            return match
    return None


async def collect_qq_track_matches(files: list[dict[str, object]]) -> list[dict[str, str] | None]:
    results: list[dict[str, str] | None] = []
    for item in files:
        try:
            results.append(await match_track_metadata(
                _safe_json_text(item.get("title")),
                _safe_json_text(item.get("artist")),
                _safe_json_text(item.get("album")),
                item.get("duration_ms") if isinstance(item.get("duration_ms"), int) else None,
            ))
        except Exception:
            results.append(None)
    return results


async def collect_track_matches(files: list[dict[str, object]]) -> list[dict[str, str] | None]:
    results: list[dict[str, str] | None] = []
    for item in files:
        try:
            results.append(await match_qq_track_metadata(
                _safe_json_text(item.get("title")),
                _safe_json_text(item.get("artist")),
                _safe_json_text(item.get("album")),
                item.get("duration_ms") if isinstance(item.get("duration_ms"), int) else None,
            ))
        except Exception:
            results.append(None)
    return results


async def fetch_qq_lyrics(title: str, artist: str, album: str = "", duration_ms: Optional[int] = None) -> tuple[str, str]:
    song = await search_qq_track(title, artist, album, duration_ms)
    if not song:
        return "", ""
    songmid = _qq_song_mid(song)
    if not songmid:
        return "", ""
    params = {"songmid": songmid, "format": "json", "nobase64": 0, "g_tk": 5381, "loginUin": 0, "hostUin": 0, "inCharset": "utf8", "outCharset": "utf-8", "notice": 0, "platform": "yqq.json", "needNewCode": 0}
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://y.qq.com/"}) as client:
        response = await client.get(QQ_LYRIC_API, params=params)
    if response.status_code != 200:
        return "", ""
    data = response.json()
    lyric = _decode_possible_base64((data or {}).get("lyric"))
    translated = _decode_possible_base64((data or {}).get("trans"))
    if not lyric and not translated:
        return "", ""
    combined = lyric
    if translated:
        combined = (lyric + "\n\n[Translation]\n" + translated).strip() if lyric else translated
    return combined, "QQMusic"


async def fetch_chinese_music_lyrics(title: str, artist: str, album: str = "", duration_ms: Optional[int] = None) -> tuple[str, str]:
    providers = (
        ("QQMusic", lambda: fetch_qq_lyrics(title, artist, album, duration_ms)),
        ("NetEase", lambda: fetch_netease_lyrics(title, artist, album, duration_ms)),
    )
    for _name, provider in providers:
        try:
            lyrics, source = await provider()
        except Exception:
            continue
        if lyrics:
            return lyrics, source
    return "", ""




def _clean_isrc(isrc: str | None) -> str:
    compact = "".join(ch for ch in str(isrc or "") if ch.isalnum()).upper()
    return compact if len(compact) == 12 else ""


def _musixmatch_lyrics_from_body(body: dict) -> str:
    subtitle = (body or {}).get("subtitle") or {}
    subtitle_text = subtitle.get("subtitle_body") or ""
    if subtitle_text:
        return _lrc_to_ttml(subtitle_text) or subtitle_text
    lyrics = (body or {}).get("lyrics") or {}
    lyrics_text = lyrics.get("lyrics_body") or ""
    if lyrics_text:
        return lyrics_text
    richsync = (body or {}).get("richsync") or {}
    richsync_text = richsync.get("richsync_body") or ""
    return richsync_text or ""


async def fetch_musixmatch_lyrics_by_isrc(isrc: str) -> str:
    api_key = os.getenv("MUSIXMATCH_API_KEY", "").strip()
    clean_isrc = _clean_isrc(isrc)
    if not api_key or not clean_isrc:
        return ""
    params = {
        "apikey": api_key,
        "track_isrc": clean_isrc,
    }
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
        response = await client.get(MUSIXMATCH_MATCHER_TRACK_API, params=params)
    if response.status_code != 200:
        return ""
    data = response.json()
    body = ((data or {}).get("message") or {}).get("body") or {}
    track = body.get("track") or {}
    track_id = track.get("track_id")
    if not track_id:
        return ""
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
        for endpoint in (MUSIXMATCH_TRACK_SUBTITLE_API, MUSIXMATCH_TRACK_SYNC_API, MUSIXMATCH_TRACK_LYRICS_API):
            response = await client.get(endpoint, params={"apikey": api_key, "track_id": track_id, "subtitle_format": "lrc"})
            if response.status_code != 200:
                continue
            payload = response.json()
            body = ((payload or {}).get("message") or {}).get("body") or {}
            lyrics = _musixmatch_lyrics_from_body(body)
            if lyrics:
                return lyrics
    return ""


async def fetch_fallback_lyrics_by_isrc(isrc: str | None) -> tuple[str, str]:
    clean_isrc = _clean_isrc(isrc)
    if not clean_isrc:
        return "", ""
    providers = (
        ("Musixmatch-ISRC", lambda: fetch_musixmatch_lyrics_by_isrc(clean_isrc)),
    )
    for name, provider in providers:
        try:
            lyrics = await provider()
        except Exception:
            continue
        if lyrics:
            return lyrics, name
    return "", ""


async def fetch_fallback_lyrics_any(isrc: str | None, title: str, artist: str, album: str = "", duration_ms: Optional[int] = None) -> tuple[str, str]:
    lyrics, source = await fetch_fallback_lyrics_by_isrc(isrc)
    if lyrics:
        return lyrics, source
    lyrics, source = await fetch_chinese_music_lyrics(title, artist, album, duration_ms)
    if lyrics:
        return lyrics, source
    return await fetch_fallback_lyrics(title, artist, album, duration_ms)




def _lrc_timestamp(seconds: float) -> str:
    total = max(0.0, float(seconds or 0))
    minutes = int(total // 60)
    secs = int(total % 60)
    centis = int((total - int(total)) * 100)
    return f"{minutes:02d}:{secs:02d}.{centis:02d}"


def _lrc_to_ttml(lrc: str) -> str:
    lines = []
    for raw in (lrc or "").splitlines():
        if not raw.startswith("[") or "]" not in raw:
            continue
        stamp, text = raw[1:].split("]", 1)
        if not text.strip():
            continue
        try:
            minute, rest = stamp.split(":", 1)
            seconds = float(rest)
            begin = int(minute) * 60 + seconds
        except ValueError:
            continue
        lines.append(f'<p begin="{_lrc_timestamp(begin)}">{html.escape(text.strip())}</p>')
    if not lines:
        return ""
    body = "".join(lines)
    return f'<?xml version="1.0" encoding="UTF-8"?><tt><head><metadata><iTunesMetadata/></metadata></head><body><div>{body}</div></body></tt>'


async def fetch_lrclib_lyrics(title: str, artist: str, album: str = "", duration_ms: Optional[int] = None) -> str:
    params = {"track_name": title or "", "artist_name": artist or ""}
    if album:
        params["album_name"] = album
    if duration_ms:
        params["duration"] = round(duration_ms / 1000)
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
        response = await client.get(LRCLIB_API, params=params)
    if response.status_code != 200:
        return ""
    results = response.json()
    if not isinstance(results, list):
        return ""
    for item in results:
        synced = (item or {}).get("syncedLyrics")
        if synced:
            return _lrc_to_ttml(synced)
    for item in results:
        plain = (item or {}).get("plainLyrics")
        if plain:
            return plain
    return ""


async def fetch_musixmatch_lyrics(title: str, artist: str, duration_ms: Optional[int] = None) -> str:
    api_key = os.getenv("MUSIXMATCH_API_KEY", "").strip()
    if not api_key:
        return ""
    params = {
        "apikey": api_key,
        "q_track": title or "",
        "q_artist": artist or "",
        "subtitle_format": "lrc",
    }
    if duration_ms:
        params["f_subtitle_length"] = round(duration_ms / 1000)
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
        response = await client.get(MUSIXMATCH_API, params=params)
    if response.status_code != 200:
        return ""
    data = response.json()
    message = (data or {}).get("message") or {}
    body = message.get("body") or {}
    subtitle = body.get("subtitle") or {}
    text = subtitle.get("subtitle_body") or ""
    return _lrc_to_ttml(text) or text


async def fetch_lyrics_ovh(title: str, artist: str) -> str:
    if not title or not artist:
        return ""
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
        response = await client.get(f"{LYRICS_OVH_API}/{artist}/{title}")
    if response.status_code != 200:
        return ""
    data = response.json()
    return (data or {}).get("lyrics") or ""


async def fetch_fallback_lyrics(title: str, artist: str, album: str = "", duration_ms: Optional[int] = None) -> tuple[str, str]:
    providers = (
        ("LRCLIB", lambda: fetch_lrclib_lyrics(title, artist, album, duration_ms)),
        ("Musixmatch", lambda: fetch_musixmatch_lyrics(title, artist, duration_ms)),
        ("lyrics.ovh", lambda: fetch_lyrics_ovh(title, artist)),
    )
    for name, provider in providers:
        try:
            lyrics = await provider()
        except Exception:
            continue
        if lyrics:
            return lyrics, name
    return "", ""
