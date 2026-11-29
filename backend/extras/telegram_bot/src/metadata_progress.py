FIELD_LABELS = {
    "title": "title",
    "artist": "artist",
    "album": "album",
    "album_artist": "album_artist",
}


def _normalize_region(value: str | None) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    if value.lower() == "source":
        return "\u539f\u533a"
    return value.upper()


def format_metadata_mapping_summary(field_sources: dict | None, requested: str = "auto") -> str:
    requested = (requested or "auto").strip()
    if not field_sources:
        if requested.lower() == "off":
            return "\u5143\u6570\u636e\uff1a\u5173\u95ed"
        if requested.lower() == "auto":
            return "\u5143\u6570\u636e\uff1aauto"
        return f"\u5143\u6570\u636e\uff1a{requested.upper()}"

    normalized = {k: _normalize_region(v) for k, v in field_sources.items() if v}
    if not normalized:
        return format_metadata_mapping_summary(None, requested)

    unique = set(normalized.values())
    if len(unique) == 1:
        return f"\u5143\u6570\u636e\uff1a{next(iter(unique))}"

    ordered_fields = ["title", "artist", "album", "album_artist"]
    parts = []
    for field in ordered_fields:
        if field in normalized:
            parts.append(f"{FIELD_LABELS[field]}={normalized[field]}")
    for field, region in normalized.items():
        if field not in ordered_fields:
            parts.append(f"{field}={region}")
    return "\u5143\u6570\u636e\uff1a" + ", ".join(parts)


def append_metadata_summary(prefix: str, summary: str) -> str:
    if not summary:
        return prefix
    return f"{prefix}\uff08{summary}\uff09"
