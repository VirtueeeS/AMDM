import json
from pathlib import Path

STATE_PATH = Path(__file__).resolve().parents[1] / "data" / "tg_download_gate.json"


def _read_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text())
    except Exception:
        return {"enabled": True}


def tg_download_enabled() -> bool:
    return bool(_read_state().get("enabled", True))


def set_tg_download_enabled(enabled: bool) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps({"enabled": bool(enabled)}, ensure_ascii=False, separators=(",", ":")))


def tg_download_disabled_message() -> str:
    return "TG 内下载功能当前已关闭。请使用 Web 页面提交下载任务；/status 仍可查看你已有任务进度。"
