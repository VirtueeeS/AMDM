from __future__ import annotations

from collections import Counter, defaultdict
import re
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Iterable

ACTIVE_STATUSES = {"queued", "downloading", "decrypting", "waiting_upload", "uploading"}
TERMINAL_STATUSES = {"cached", "uploaded", "done", "failed"}
STATUS_LABELS = {
    "queued": "排队中",
    "downloading": "下载中",
    "decrypting": "解密/歌词中",
    "waiting_upload": "等待上传",
    "uploading": "上传中",
    "cached": "缓存命中",
    "uploaded": "已上传",
    "done": "已完成",
    "failed": "失败",
}
STATUS_ORDER = ("queued", "downloading", "decrypting", "waiting_upload", "uploading", "cached", "uploaded", "done", "failed")


@dataclass
class TaskGroup:
    group_id: str
    kind: str
    rows: list[dict]
    total: int
    counts: Counter
    latest_row: dict
    title: str
    artist: str | None
    user_id: int | str | None
    storefront: str
    codec: str
    instance_alias: str
    updated_at: int | None
    status_detail: str
    detail_command: str


def fmt_ts(timestamp: int | None) -> str:
    if not timestamp:
        return "-"
    return datetime.fromtimestamp(int(timestamp), ZoneInfo("Asia/Hong_Kong")).strftime("%m-%d %H:%M:%S")


def is_qobuz_row(row: dict) -> bool:
    return (row.get("storefront") or "").upper() == "QOBUZ" or str(row.get("source_type") or "").startswith("qobuz")


def is_am_row(row: dict) -> bool:
    return not is_qobuz_row(row)


def am_kind(source_type: str | None, total: int) -> str:
    source_type = (source_type or "").lower()
    if source_type == "album":
        return "AM 专辑"
    if source_type == "playlist":
        return "AM 歌单"
    if source_type == "artist":
        return "AM 艺人"
    if total > 1:
        return "AM 合集"
    return "AM 单曲"


def group_key(row: dict) -> tuple[str, str]:
    if is_qobuz_row(row):
        return "qobuz", str(row.get("request_id") or row.get("task_id") or row.get("song_id"))
    return "am", str(row.get("request_id") or row.get("task_id") or row.get("song_id"))


def display_title(rows: list[dict]) -> str:
    latest = rows[0]
    album = latest.get("album")
    if album:
        return str(album)
    if len(rows) == 1 and latest.get("title"):
        return str(latest["title"])
    titles = [str(row.get("title")) for row in rows if row.get("title")]
    return titles[0] if titles else str(latest.get("song_id") or latest.get("request_id") or latest.get("task_id") or "未命名任务")


def summarize_counts(counts: Counter) -> str:
    parts = []
    for status in STATUS_ORDER:
        value = counts.get(status, 0)
        if value:
            parts.append(f"{STATUS_LABELS.get(status, status)} {value}")
    return " / ".join(parts) if parts else "无状态"


def latest_status_detail(rows: list[dict]) -> str:
    latest = rows[0]
    if len(rows) == 1:
        return latest.get("status_detail") or latest.get("status") or "未知状态"
    return summarize_counts(Counter(row.get("status") or "unknown" for row in rows))


def build_task_groups(rows: Iterable[dict]) -> list[TaskGroup]:
    buckets: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in rows:
        buckets[group_key(row)].append(row)

    groups: list[TaskGroup] = []
    for (source, gid), group_rows in buckets.items():
        sorted_rows = sorted(group_rows, key=lambda r: (r.get("updated_at") or 0, r.get("queued_at") or 0), reverse=True)
        latest = sorted_rows[0]
        counts = Counter(row.get("status") or "unknown" for row in sorted_rows)
        total = len(sorted_rows)
        kind = "Qobuz 专辑" if source == "qobuz" else am_kind(latest.get("source_type"), total)
        detail_command = f"/tasks {latest.get('task_id')}" if source == "qobuz" else f"/tasks req {gid}"
        groups.append(TaskGroup(
            group_id=gid,
            kind=kind,
            rows=sorted_rows,
            total=total,
            counts=counts,
            latest_row=latest,
            title=display_title(sorted_rows),
            artist=latest.get("artist"),
            user_id=latest.get("user_id"),
            storefront=latest.get("storefront") or "-",
            codec=latest.get("codec") or "-",
            instance_alias=latest.get("instance_alias") or "-",
            updated_at=latest.get("updated_at"),
            status_detail=latest_status_detail(sorted_rows),
            detail_command=detail_command,
        ))
    return sorted(groups, key=lambda g: g.updated_at or 0, reverse=True)


def split_active_recent_groups(rows: Iterable[dict]) -> tuple[list[TaskGroup], list[TaskGroup]]:
    groups = build_task_groups(rows)
    active_groups: list[TaskGroup] = []
    recent_groups: list[TaskGroup] = []
    for group in groups:
        if any((row.get("status") or "") in ACTIVE_STATUSES for row in group.rows):
            active_groups.append(group)
        else:
            recent_groups.append(group)
    return active_groups, recent_groups


def source_label(group: TaskGroup) -> str:
    return "Qobuz" if group.kind.startswith("Qobuz") else "AM"


def parsed_success_failed(detail: str | None) -> tuple[int, int] | None:
    if not detail:
        return None
    match = re.search(r"成功\s*(\d+)[，, /]+失败\s*(\d+)", detail)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def success_count(group: TaskGroup) -> int:
    parsed = parsed_success_failed(group.status_detail)
    if parsed and group.kind.startswith("Qobuz"):
        return parsed[0]
    return sum(group.counts.get(status, 0) for status in ("uploaded", "done", "cached"))


def failure_count(group: TaskGroup) -> int:
    parsed = parsed_success_failed(group.status_detail)
    if parsed and group.kind.startswith("Qobuz"):
        return parsed[1]
    return group.counts.get("failed", 0)


def total_count(group: TaskGroup) -> int:
    parsed = parsed_success_failed(group.status_detail)
    if parsed and group.kind.startswith("Qobuz"):
        return parsed[0] + parsed[1]
    return group.total


def group_progress_text(group: TaskGroup) -> str:
    success = success_count(group)
    failed = failure_count(group)
    active = sum(group.counts.get(status, 0) for status in ACTIVE_STATUSES)
    parts = [f"成功 {success}", f"失败 {failed}"]
    if active:
        parts.append(f"处理中 {active}")
    parts.append(f"共 {total_count(group)}")
    return " / ".join(parts)


def group_status_text(group: TaskGroup) -> str:
    if group.total == 1:
        return group.status_detail
    if failure_count(group) == total_count(group):
        return "全部失败 ❌"
    if success_count(group) == total_count(group):
        return "已完成 ✅"
    if failure_count(group):
        return "部分完成 ⚠️"
    if any(group.counts.get(status, 0) for status in ACTIVE_STATUSES):
        return "处理中 ⏳"
    return group.status_detail


def format_task_group_line(group: TaskGroup) -> str:
    title = group.title
    if group.artist and group.artist not in title:
        title = f"{group.artist} - {title}"
    source = source_label(group)
    lines = [
        f"- {group.kind} {group.group_id} | {title}",
        f"  状态：{group_status_text(group)}",
        f"  进度：{group_progress_text(group)}",
        f"  来源：{source} / {group.storefront} | 音质：{group.codec} | 实例：{group.instance_alias}",
        f"  用户：{group.user_id} | 更新：{fmt_ts(group.updated_at)}",
        f"  明细：{group.detail_command}",
    ]
    failed = [row for row in group.rows if row.get("status") == "failed" and row.get("error")]
    if failed:
        lines.append(f"  失败原因：{failed[0]['error']}")
    return "\n".join(lines)


def format_task_panel(active_rows: list[dict], recent_rows: list[dict], upload_queue_size: int | None = None) -> str:
    # Combine active and recent rows before grouping so an AM album shows album-level
    # progress across uploaded/failed/active tracks instead of only the active subset.
    active_groups, recent_groups = split_active_recent_groups([*active_rows, *recent_rows])
    lines = [
        "管理员任务面板",
        "",
        "系统：",
        f"- 活跃任务组：{len(active_groups)}",
        f"- 最近完成/失败组：{len(recent_groups)}",
    ]
    if upload_queue_size is not None:
        lines.append(f"- 上传队列：{upload_queue_size}")
    if active_groups:
        lines.extend(["", "【进行中】"])
        lines.extend(format_task_group_line(group) for group in active_groups)
    if recent_groups:
        lines.extend(["", "【最近完成/失败】"])
        lines.extend(format_task_group_line(group) for group in recent_groups)
    lines.extend([
        "",
        "筛选：/tasks active | recent | failed | am | qobuz | user <id> | req <request_id> | stale",
        "详情：/tasks <task_id>",
    ])
    return "\n".join(lines)[:4000]


def format_task_groups_panel(title: str, groups: list[TaskGroup], upload_queue_size: int | None = None) -> str:
    active_groups = [group for group in groups if any((row.get("status") or "") in ACTIVE_STATUSES for row in group.rows)]
    recent_groups = [group for group in groups if group not in active_groups]
    lines = [
        title,
        "",
        f"任务组：{len(groups)}",
    ]
    if upload_queue_size is not None:
        lines.append(f"上传队列：{upload_queue_size}")
    if active_groups:
        lines.extend(["", "【进行中】"])
        lines.extend(format_task_group_line(group) for group in active_groups)
    if recent_groups:
        lines.extend(["", "【最近完成/失败】"])
        lines.extend(format_task_group_line(group) for group in recent_groups)
    if not groups:
        lines.append("没有匹配的任务。")
    lines.append("")
    lines.append("详情：/tasks <task_id>")
    return "\n".join(lines)[:4000]


def format_filtered_task_panel(title: str, rows: list[dict], upload_queue_size: int | None = None) -> str:
    groups = build_task_groups(rows)
    return format_task_groups_panel(title, groups, upload_queue_size=upload_queue_size)


def filter_task_groups(groups: Iterable[TaskGroup], source: str | None = None, status: str | None = None, user_id: str | int | None = None, request_id: str | None = None) -> list[TaskGroup]:
    result = list(groups)
    if source == "am":
        result = [group for group in result if group.latest_row and is_am_row(group.latest_row)]
    elif source == "qobuz":
        result = [group for group in result if group.latest_row and is_qobuz_row(group.latest_row)]
    if status:
        if status == "active":
            result = [group for group in result if any((row.get("status") or "") in ACTIVE_STATUSES for row in group.rows)]
        elif status == "recent":
            result = [group for group in result if all((row.get("status") or "") in TERMINAL_STATUSES for row in group.rows)]
        else:
            result = [group for group in result if any(row.get("status") == status for row in group.rows)]
    if user_id is not None:
        result = [group for group in result if any(str(row.get("user_id")) == str(user_id) for row in group.rows)]
    if request_id:
        result = [group for group in result if group.group_id == str(request_id)]
    return sorted(result, key=lambda group: group.updated_at or 0, reverse=True)


def filter_task_rows(rows: Iterable[dict], source: str | None = None, status: str | None = None, user_id: str | int | None = None, request_id: str | None = None) -> list[dict]:
    result = list(rows)
    if source == "am":
        result = [row for row in result if is_am_row(row)]
    elif source == "qobuz":
        result = [row for row in result if is_qobuz_row(row)]
    if status:
        if status == "active":
            result = [row for row in result if row.get("status") in ACTIVE_STATUSES]
        elif status == "recent":
            result = [row for row in result if row.get("status") in TERMINAL_STATUSES]
        else:
            result = [row for row in result if row.get("status") == status]
    if user_id is not None:
        result = [row for row in result if str(row.get("user_id")) == str(user_id)]
    if request_id:
        result = [row for row in result if str(row.get("request_id")) == str(request_id)]
    return sorted(result, key=lambda r: (r.get("updated_at") or 0, r.get("queued_at") or 0), reverse=True)
