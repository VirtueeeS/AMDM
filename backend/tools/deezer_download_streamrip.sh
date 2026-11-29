#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -lt 2 ]; then
  printf "%s\n" "usage: deezer_download_streamrip.sh <deezer-url> <task-dir>" >&2
  exit 64
fi

url="$1"
task_dir="$2"
config_path="${STREAMRIP_CONFIG_PATH:-/root/.config/streamrip/config.toml}"
rip_bin="${STREAMRIP_BIN:-/opt/deezer-download-venv/bin/rip}"

case "$url" in
  http://deezer.com/*|https://deezer.com/*|http://*.deezer.com/*|https://*.deezer.com/*|http://deezer.page.link/*|https://deezer.page.link/*) ;;
  *)
    printf "%s\n" "unsupported Deezer URL: $url" >&2
    exit 65
    ;;
esac

if [ ! -x "$rip_bin" ]; then
  printf "%s\n" "streamrip executable not found: $rip_bin" >&2
  exit 66
fi
if [ ! -f "$config_path" ]; then
  printf "%s\n" "streamrip config not found: $config_path" >&2
  exit 67
fi

if ! python3 - "$config_path" <<'PY'
from pathlib import Path
import sys, tomllib
path = Path(sys.argv[1])
data = tomllib.loads(path.read_text(errors="ignore"))
arl = str((data.get("deezer") or {}).get("arl") or "").strip()
if not arl:
    raise SystemExit(1)
PY
then
  printf "%s\n" "Deezer ARL 未配置：请在 $config_path 的 [deezer].arl 填入订阅账号 ARL" >&2
  exit 68
fi

mkdir -p "$task_dir"
exec "$rip_bin" --config-path "$config_path" --folder "$task_dir" --quality ${STREAMRIP_DEEZER_QUALITY:-2} --codec FLAC --no-db url "$url"
