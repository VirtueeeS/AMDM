#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from extras.telegram_bot.src.qobuz_metadata_mapping import (
    apply_musicbrainz_mapping_to_files,
    build_qobuz_mapping_summary,
    format_qobuz_mapping_detail,
    iter_audio_files,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply conservative MusicBrainz/ISRC metadata fixes to existing Qobuz files.")
    parser.add_argument("root", nargs="?", default="/mnt/webdav", help="Root directory to scan, default: /mnt/webdav")
    parser.add_argument("--apply", action="store_true", help="Write tags. Default is dry-run.")
    parser.add_argument("--limit", type=int, default=0, help="Limit number of audio files scanned")
    parser.add_argument("--report", default="", help="Optional JSON report path")
    parser.add_argument("--include-non-qobuz", action="store_true", help="Also process files without qobuztrackid/qobuzalbumid tags")
    args = parser.parse_args()

    files = iter_audio_files(args.root)
    if args.limit > 0:
        files = files[: args.limit]
    print(f"扫描目录：{args.root}")
    print(f"音频文件：{len(files)}")
    print(f"模式：{'实际写入' if args.apply else 'dry-run 不写入'}")

    results = apply_musicbrainz_mapping_to_files(
        files,
        dry_run=not args.apply,
        require_qobuz_marker=not args.include_non_qobuz,
    )
    print(build_qobuz_mapping_summary(results))
    detail = format_qobuz_mapping_detail(results, limit=80)
    if detail:
        print(detail)

    if args.report:
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        payload = []
        for item in results:
            payload.append({
                "file": str(item.file),
                "isrc": item.isrc,
                "region": item.region,
                "changed": item.changed,
                "failed": item.failed,
                "skipped_reason": item.skipped_reason,
                "error": item.error,
                "matched_reason": item.matched_reason,
                "changed_fields": item.changed_fields,
            })
        report_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"报告：{report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
