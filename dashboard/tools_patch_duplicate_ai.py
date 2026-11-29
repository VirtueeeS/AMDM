from pathlib import Path

path = Path('/opt/applemusicdecrypt/extras/telegram_bot/src/duplicate_album_guard.py')
text = path.read_text()

if 'import os\n' not in text:
    text = text.replace('import json\n', 'import json\nimport os\n', 1)

if 'from extras.telegram_bot.src.ai_metadata_decider import' not in text:
    text = text.replace('from extras.telegram_bot.src.db import DB_PATH\n', 'from extras.telegram_bot.src.db import DB_PATH\nfrom extras.telegram_bot.src.ai_metadata_decider import ai_metadata_enabled, call_anthropic_metadata_decider\n', 1)

if 'def _ai_duplicate_enabled(' not in text:
    helper = r'''
def _ai_duplicate_enabled() -> bool:
    value = os.getenv("DUPLICATE_ALBUM_AI_ENABLE")
    if value is not None:
        return value.lower() in {"1", "true", "yes", "on"}
    return ai_metadata_enabled()


def _ai_duplicate_min_confidence() -> float:
    return float(os.getenv("DUPLICATE_ALBUM_AI_MIN_CONFIDENCE", "0.90") or 0.90)


def _parse_ai_duplicate_response(raw: str) -> tuple[bool, float, str]:
    cleaned = (raw or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        data = json.loads(cleaned)
    except Exception:
        match = re.search(r"\{.*\}", cleaned, re.S)
        if not match:
            return False, 0.0, "AI 返回不是 JSON"
        data = json.loads(match.group(0))
    same = bool(data.get("same_album"))
    confidence = float(data.get("confidence", 0) or 0)
    reason = str(data.get("reason", "") or "")
    return same, confidence, reason


def _ai_confirm_duplicate_album(request_artist: str, request_album: str, candidate: DuplicateAlbumMatch) -> bool | None:
    if not _ai_duplicate_enabled():
        return None
    prompt = (
        "你是音乐资料库重复专辑判定器。判断用户请求的专辑和资料库候选是否是同一张专辑。\n"
        "只输出 JSON：{\"same_album\":true|false,\"confidence\":0.0,\"reason\":\"...\"}\n"
        "判定规则：\n"
        "- 专辑标题相同或只是语言/标点/全半角/罗马字差异，且艺人是主艺人、官方别名、组合成员、合作艺人或同一项目时，可判 true。\n"
        "- 如果只是同名单曲/不同版本/不同艺人无明确关系，判 false。\n"
        "- 不确定时判 false。\n"
        "数据：\n"
        + json.dumps({
            "request": {"artist": request_artist, "album": request_album},
            "candidate": {"source": candidate.source, "artist": candidate.artist, "album": candidate.album},
        }, ensure_ascii=False)
    )
    try:
        same, confidence, _reason = _parse_ai_duplicate_response(call_anthropic_metadata_decider(prompt))
    except Exception:
        return None
    return bool(same and confidence >= _ai_duplicate_min_confidence())


def _ai_confirm_unique_album_match(artist: str, album: str, matches: list[DuplicateAlbumMatch]) -> DuplicateAlbumMatch | None:
    match = _unique_album_match(matches)
    if not match:
        return None
    ai_decision = _ai_confirm_duplicate_album(artist, album, match)
    if ai_decision is False and os.getenv("DUPLICATE_ALBUM_AI_CAN_ALLOW", "0").lower() in {"1", "true", "yes", "on"}:
        return None
    return match

'''
    text = text.replace('\ndef _unique_album_match(matches: list[DuplicateAlbumMatch]) -> DuplicateAlbumMatch | None:\n', '\n' + helper + 'def _unique_album_match(matches: list[DuplicateAlbumMatch]) -> DuplicateAlbumMatch | None:\n', 1)

text = text.replace('return _unique_album_match(album_only_matches)', 'return _ai_confirm_unique_album_match(artist, album, album_only_matches)')

path.write_text(text)
print('duplicate AI confirmation patched')
