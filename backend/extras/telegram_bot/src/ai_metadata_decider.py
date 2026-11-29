from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Mapping
import json
import os
import re

import httpx


@dataclass
class AiMetadataDecision:
    field: str
    action: str
    value: str | None = None
    confidence: float = 0.0
    reason: str = ""


def ai_metadata_enabled() -> bool:
    return os.getenv("AI_METADATA_ENABLE", "0").lower() in {"1", "true", "yes", "on"}


def _json_from_text(text: str) -> dict:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.S)
        if not match:
            raise
        return json.loads(match.group(0))


def parse_ai_metadata_decisions(text: str) -> dict[str, AiMetadataDecision]:
    payload = _json_from_text(text)
    raw_decisions = payload.get("decisions", payload)
    if not isinstance(raw_decisions, dict):
        return {}
    decisions: dict[str, AiMetadataDecision] = {}
    for field, raw in raw_decisions.items():
        if not isinstance(raw, dict):
            continue
        try:
            confidence = float(raw.get("confidence", 0) or 0)
        except Exception:
            confidence = 0.0
        decisions[str(field)] = AiMetadataDecision(
            field=str(field),
            action=str(raw.get("action", "keep") or "keep").lower(),
            value=raw.get("value"),
            confidence=confidence,
            reason=str(raw.get("reason", "") or ""),
        )
    return decisions


def _messages_url(base_url: str) -> str:
    base = (base_url or "").rstrip("/")
    if base.endswith("/v1/messages"):
        return base
    if base.endswith("/v1"):
        return base + "/messages"
    return base + "/v1/messages"


def build_ai_metadata_prompt(
    current: Mapping[str, str | None],
    candidates: Mapping[str, str],
    context: Mapping[str, str | None] | None = None,
) -> str:
    payload = {
        "current": dict(current),
        "candidates": dict(candidates),
        "context": dict(context or {}),
    }
    return (
        "你是音乐元数据校对器。只判断候选值是否应该替换当前值，不要发明候选以外的新值。\n"
        "重点：区分官方国际化拉丁艺人名和罗马音。\n"
        "- 如果 artist/albumartist 是官方常用国际化拉丁名，应 keep。\n"
        "- 如果 artist/albumartist 只是日语/韩语/中文艺人的罗马音，且候选是可信原文，应 replace。\n"
        "- album/title 若当前是罗马音，候选是可信原文，通常 replace。\n"
        "- 不确定时 keep。\n"
        "只输出 JSON，不要解释。格式：\n"
        '{"decisions":{"artist":{"action":"keep|replace","value":"...","confidence":0.0,"reason":"..."}}}\n'
        "待判断数据：\n"
        + json.dumps(payload, ensure_ascii=False)
    )


def call_anthropic_metadata_decider(prompt: str) -> str:
    api_key = os.getenv("AI_METADATA_API_KEY", "")
    base_url = os.getenv("AI_METADATA_BASE_URL", "")
    model = os.getenv("AI_METADATA_MODEL", "")
    timeout = float(os.getenv("AI_METADATA_TIMEOUT", "30") or 30)
    if not api_key or not base_url or not model:
        raise RuntimeError("ai_metadata_config_missing")
    headers = {
        "x-api-key": api_key,
        "anthropic-version": os.getenv("AI_METADATA_ANTHROPIC_VERSION", "2023-06-01"),
        "content-type": "application/json",
    }
    body = {
        "model": model,
        "max_tokens": int(os.getenv("AI_METADATA_MAX_TOKENS", "800") or 800),
        "temperature": float(os.getenv("AI_METADATA_TEMPERATURE", "0") or 0),
        "messages": [{"role": "user", "content": prompt}],
    }
    with httpx.Client(timeout=timeout) as client:
        resp = client.post(_messages_url(base_url), headers=headers, json=body)
        resp.raise_for_status()
        data = resp.json()
    parts = []
    for item in data.get("content", []) or []:
        if isinstance(item, dict) and item.get("type") == "text":
            parts.append(str(item.get("text") or ""))
    return "\n".join(parts).strip()


def filter_changed_fields_with_ai(
    current: Mapping[str, str | None],
    changed_fields: Mapping[str, tuple[str | None, str]],
    context: Mapping[str, str | None] | None = None,
    caller: Callable[[str], str] | None = None,
    min_confidence: float | None = None,
) -> dict[str, tuple[str | None, str]]:
    if not changed_fields:
        return {}
    threshold = min_confidence
    if threshold is None:
        threshold = float(os.getenv("AI_METADATA_MIN_CONFIDENCE", "0.85") or 0.85)
    candidates = {field: new for field, (_, new) in changed_fields.items()}
    prompt = build_ai_metadata_prompt(current, candidates, context)
    response_text = (caller or call_anthropic_metadata_decider)(prompt)
    decisions = parse_ai_metadata_decisions(response_text)
    filtered: dict[str, tuple[str | None, str]] = {}
    for field, change in changed_fields.items():
        decision = decisions.get(field)
        if not decision:
            continue
        expected_value = candidates.get(field)
        if decision.action != "replace":
            continue
        if decision.confidence < threshold:
            continue
        if str(decision.value or "") != str(expected_value or ""):
            continue
        filtered[field] = change
    return filtered
