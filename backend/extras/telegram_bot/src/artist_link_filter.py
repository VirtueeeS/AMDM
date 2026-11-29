from __future__ import annotations

from dataclasses import dataclass
import json
import os
import re
from typing import Iterable

from extras.telegram_bot.src.ai_metadata_decider import (
    ai_metadata_enabled,
    call_anthropic_metadata_decider,
    parse_ai_metadata_decisions,
)


@dataclass
class ArtistAlbumDecision:
    classification: str
    confidence: float
    reason: str


def normalize_artist_name(value: str | None) -> str:
    return "".join(ch for ch in (value or "").casefold() if ch.isalnum())


def _contains_feat(text: str | None) -> bool:
    return bool(re.search(r"(?i)(\bfeat\.?\b|featuring|with|w/|\bft\.?\b|,)", text or ""))


def _split_artist_names(values: Iterable[str | None]) -> list[str]:
    out: list[str] = []
    pattern = r"\s*(?:,|&|/|;| feat\.? | featuring | with | w/ | ft\.? )\s*"
    for value in values:
        for part in re.split(pattern, value or "", flags=re.I):
            part = part.strip()
            if part:
                out.append(part)
    return out


def _ai_classify(payload: dict) -> ArtistAlbumDecision | None:
    if not ai_metadata_enabled():
        return None
    prompt = (
        "你是音乐曲库整理助手。判断艺人链接下的专辑是否属于目标艺人的主专辑。\n"
        "只输出 JSON：{\"classification\":\"main_artist|collaboration|uncertain\",\"confidence\":0.0,\"reason\":\"...\"}\n"
        "规则：目标艺人作为 feat/with/合作者出现，或 albumartist 明显不是目标艺人时，判 collaboration。\n"
        "如果 albumartist 是目标艺人的官方别名/原文/国际化写法，判 main_artist。\n"
        "不确定时判 uncertain。\n"
        "待判断数据：\n" + json.dumps(payload, ensure_ascii=False)
    )
    try:
        raw = call_anthropic_metadata_decider(prompt)
        cleaned = raw.strip()
        data = json.loads(cleaned) if cleaned.startswith("{") else None
        if data is None:
            decisions = parse_ai_metadata_decisions(raw)
            if not decisions:
                return None
            item = next(iter(decisions.values()))
            cls = "main_artist" if item.action == "replace" else "uncertain"
            return ArtistAlbumDecision(cls, item.confidence, f"AI: {item.reason}")
        classification = str(data.get("classification") or "uncertain").strip().lower()
        if classification not in {"main_artist", "collaboration", "uncertain"}:
            classification = "uncertain"
        confidence = float(data.get("confidence", 0) or 0)
        reason = str(data.get("reason") or "AI 判断")
        return ArtistAlbumDecision(classification, confidence, f"AI: {reason}")
    except Exception as exc:
        return ArtistAlbumDecision("uncertain", 0.0, f"AI 判断失败：{type(exc).__name__}")


def classify_artist_album(
    target_artist: str,
    album_title: str | None,
    album_artist: str | None,
    track_artists: Iterable[str | None] = (),
    target_artist_id: str | None = None,
    album_artist_id: str | None = None,
    platform: str = "",
    min_ai_confidence: float | None = None,
) -> ArtistAlbumDecision:
    target_norm = normalize_artist_name(target_artist)
    album_artist_norm = normalize_artist_name(album_artist)
    if min_ai_confidence is None:
        min_ai_confidence = float(os.getenv("ARTIST_LINK_AI_MIN_CONFIDENCE", "0.85") or 0.85)

    if target_artist_id and album_artist_id and str(target_artist_id) == str(album_artist_id):
        return ArtistAlbumDecision("main_artist", 1.0, "artist_id 匹配目标艺人")
    if target_norm and album_artist_norm == target_norm:
        return ArtistAlbumDecision("main_artist", 1.0, "albumartist 匹配目标艺人")

    split_artists = _split_artist_names([album_artist, *list(track_artists)])
    split_norms = {normalize_artist_name(item) for item in split_artists}
    title_has_feat = _contains_feat(album_title)
    album_artist_mentions_target = bool(target_norm and target_norm in split_norms and album_artist_norm != target_norm)
    if album_artist and album_artist_norm and album_artist_norm != target_norm and (album_artist_mentions_target or title_has_feat):
        return ArtistAlbumDecision("collaboration", 0.98, f"albumartist {album_artist} 不是目标艺人 {target_artist}，目标艺人仅作为合作者/feat 出现")

    payload = {
        "platform": platform,
        "target_artist": target_artist,
        "target_artist_id": target_artist_id,
        "album_title": album_title,
        "album_artist": album_artist,
        "album_artist_id": album_artist_id,
        "track_artists": list(track_artists or [])[:30],
    }
    ai_decision = _ai_classify(payload)
    if ai_decision and ai_decision.confidence >= min_ai_confidence:
        return ai_decision

    if album_artist and album_artist_norm and album_artist_norm != target_norm:
        return ArtistAlbumDecision("collaboration", 0.75, f"albumartist {album_artist} 不是目标艺人 {target_artist}")
    if ai_decision:
        return ArtistAlbumDecision("uncertain", ai_decision.confidence, ai_decision.reason)
    return ArtistAlbumDecision("uncertain", 0.0, "缺少足够信息确认是否目标艺人主专辑")



def _get_attr(obj, name: str, default=None):
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _first_value(*values):
    for value in values:
        if value is not None and value != "":
            return value
    return None


def _am_album_payload(album_info) -> dict:
    album = None
    data = _get_attr(album_info, "data", []) or []
    if data:
        album = data[0]
    attrs = _get_attr(album, "attributes")
    rels = _get_attr(album, "relationships")
    tracks_obj = _get_attr(rels, "tracks")
    tracks = _get_attr(tracks_obj, "data", []) or []
    return {
        "id": _get_attr(album, "id"),
        "title": _get_attr(attrs, "name"),
        "artist": _get_attr(attrs, "artistName"),
        "track_artists": [
            _get_attr(_get_attr(track, "attributes"), "artistName")
            for track in tracks
        ],
    }


def should_download_am_artist_album(target_artist_name: str, album_info, target_artist_id: str | None = None) -> tuple[bool, str]:
    """Return whether an Apple Music artist-link album should be expanded into tracks."""
    payload = _am_album_payload(album_info)
    decision = classify_artist_album(
        target_artist=target_artist_name,
        target_artist_id=target_artist_id,
        album_title=payload.get("title"),
        album_artist=payload.get("artist"),
        track_artists=payload.get("track_artists") or [],
        platform="Apple Music",
    )
    return decision.classification == "main_artist", decision.reason


def _qobuz_artist_name(value) -> str | None:
    if isinstance(value, dict):
        return _first_value(value.get("name"), value.get("display_name"))
    return value if isinstance(value, str) else None


def _qobuz_artist_id(value) -> str | None:
    if isinstance(value, dict):
        artist_id = value.get("id") or value.get("qobuz_id")
        return str(artist_id) if artist_id is not None else None
    return None


def _qobuz_album_artist(album: dict) -> tuple[str | None, str | None]:
    artist_obj = album.get("artist") or album.get("album_artist") or album.get("performer")
    name = _qobuz_artist_name(artist_obj) or album.get("artist_name") or album.get("album_artist_name")
    artist_id = _qobuz_artist_id(artist_obj) or (str(album.get("artist_id")) if album.get("artist_id") is not None else None)
    artists = album.get("artists") or []
    if (not name or not artist_id) and isinstance(artists, list) and artists:
        main = None
        for item in artists:
            roles = [str(role).lower() for role in (item.get("roles") or [])] if isinstance(item, dict) else []
            if "main-artist" in roles or "main_artist" in roles or "primary" in roles:
                main = item
                break
        main = main or artists[0]
        name = name or _qobuz_artist_name(main)
        artist_id = artist_id or _qobuz_artist_id(main)
    return name, artist_id


def _qobuz_track_artists(album: dict) -> list[str]:
    names: list[str] = []
    for item in album.get("artists") or []:
        name = _qobuz_artist_name(item)
        if name:
            names.append(name)
    tracks_obj = album.get("tracks")
    tracks = tracks_obj.get("items", []) if isinstance(tracks_obj, dict) else []
    for track in tracks:
        artist, _ = _qobuz_album_artist(track if isinstance(track, dict) else {})
        if artist:
            names.append(artist)
    return names


def qobuz_album_url(album: dict) -> str:
    url = album.get("url")
    if isinstance(url, str) and url.startswith("http"):
        return url
    album_id = album.get("id") or album.get("album_id")
    return f"https://open.qobuz.com/album/{album_id}"




def _qobuz_nested_name(album: dict, key: str) -> str | None:
    value = album.get(key)
    if isinstance(value, dict):
        name = value.get("name") or value.get("title")
        return str(name).strip() if name else None
    if isinstance(value, str):
        return value.strip() or None
    return None


def _norm_bucket(value: str | None) -> str:
    return re.sub(r"\s+", " ", (value or "").strip()).casefold()


def _dominant_values(values: list[str | None], min_count: int = 3, min_ratio: float = 0.22) -> set[str]:
    counts: dict[str, int] = {}
    originals: dict[str, str] = {}
    total = 0
    for value in values:
        key = _norm_bucket(value)
        if not key:
            continue
        total += 1
        counts[key] = counts.get(key, 0) + 1
        originals.setdefault(key, key)
    if total <= 0:
        return set()
    return {key for key, count in counts.items() if count >= min_count and (count / total) >= min_ratio}


def _qobuz_artist_profile(albums: list[dict], target_name: str, target_id: str | None) -> dict[str, set[str]]:
    same_artist_albums: list[dict] = []
    target_norm = normalize_artist_name(target_name)
    for album in albums:
        album_artist, album_artist_id = _qobuz_album_artist(album)
        if target_id and album_artist_id and str(album_artist_id) == str(target_id):
            same_artist_albums.append(album)
        elif target_norm and normalize_artist_name(album_artist) == target_norm:
            same_artist_albums.append(album)
    clean_albums = [album for album in same_artist_albums if album.get("parental_warning") is not True]
    return {
        "genres": _dominant_values([_qobuz_nested_name(album, "genre") for album in same_artist_albums]),
        "labels": _dominant_values([_qobuz_nested_name(album, "label") for album in same_artist_albums]),
        "clean_genres": _dominant_values([_qobuz_nested_name(album, "genre") for album in clean_albums], min_count=2, min_ratio=0.18),
        "clean_labels": _dominant_values([_qobuz_nested_name(album, "label") for album in clean_albums], min_count=2, min_ratio=0.18),
    }


def _qobuz_noise_reason(album: dict, profile: dict[str, set[str]]) -> str | None:
    dominant_genres = profile.get("genres") or set()
    dominant_labels = profile.get("labels") or set()
    if not dominant_genres and not dominant_labels:
        return None
    # Qobuz artist pages can merge same-name artists under the same apparent id.
    # Do not skip on style drift alone: real artists can have both J-Pop and Rock releases.
    # Use an extra strong signal (explicit/parenteral rap-like releases) to avoid
    # excluding legitimate catalog albums such as Spitz/Hayabusa or Spitz/Mikke.
    clean_genres = profile.get("clean_genres") or dominant_genres
    clean_labels = profile.get("clean_labels") or dominant_labels
    genre = _norm_bucket(_qobuz_nested_name(album, "genre"))
    label = _norm_bucket(_qobuz_nested_name(album, "label"))
    genre_mismatch = bool(clean_genres and genre and genre not in clean_genres)
    label_mismatch = bool(clean_labels and label and label not in clean_labels)
    title_has_feat = _contains_feat(album.get("title") or album.get("name"))
    # Strong skip signals:
    # 1) explicit/parenteral releases with both genre and label far from the clean catalog;
    # 2) feat/collab-titled albums with both genre and label far from the clean catalog, even
    #    when Qobuz incorrectly reports the same artist id.
    genre_is_known_noise = genre in {"hip-hop/rap", "rap", "hip hop", "hip-hop", "soul"}
    clean_has_noise_genre = bool(clean_genres and genre in clean_genres)
    if (album.get("parental_warning") is True or title_has_feat or (genre_is_known_noise and not clean_has_noise_genre)) and genre_mismatch and label_mismatch:
        return "画像/类型与目标艺人主目录明显不一致，疑似 Qobuz 同名艺人脏数据"
    return None

def filter_qobuz_artist_albums(plan: dict) -> tuple[list[dict], list[dict]]:
    """Split Qobuz artist-link albums into accepted main albums and skipped collaborations/noise."""
    target = plan.get("artist") or {}
    target_name = _qobuz_artist_name(target) or str(plan.get("artist_name") or "")
    target_id = _qobuz_artist_id(target) or (str(plan.get("artist_id")) if plan.get("artist_id") is not None else None)
    albums = [album for album in (plan.get("albums") or []) if isinstance(album, dict)]
    profile = _qobuz_artist_profile(albums, target_name, target_id)
    accepted: list[dict] = []
    skipped: list[dict] = []
    for album in albums:
        album_artist, album_artist_id = _qobuz_album_artist(album)
        decision = classify_artist_album(
            target_artist=target_name,
            target_artist_id=target_id,
            album_title=album.get("title") or album.get("name"),
            album_artist=album_artist,
            album_artist_id=album_artist_id,
            track_artists=_qobuz_track_artists(album),
            platform="Qobuz",
        )
        noise_reason = _qobuz_noise_reason(album, profile) if decision.classification == "main_artist" else None
        if decision.classification == "main_artist" and not noise_reason:
            accepted.append(album)
        else:
            skipped.append({
                "id": album.get("id") or album.get("album_id"),
                "title": album.get("title") or album.get("name"),
                "artist": album_artist,
                "reason": noise_reason or decision.reason,
                "classification": "noise" if noise_reason else decision.classification,
            })
    return accepted, skipped

def format_skipped_artist_albums(skipped: list[dict], limit: int = 20) -> str:
    if not skipped:
        return ""
    lines = [f"已跳过未下载：{len(skipped)} 张疑似合作者/非目标艺人专辑"]
    for item in skipped[:limit]:
        artist = item.get("artist") or "未知艺人"
        title = item.get("title") or item.get("album") or "未知专辑"
        reason = item.get("reason") or "不属于目标艺人主专辑"
        lines.append(f"- {artist} - {title}\n  原因：{reason}")
    if len(skipped) > limit:
        lines.append(f"…另有 {len(skipped) - limit} 张已跳过。")
    return "\n".join(lines)
