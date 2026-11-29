import json
import time
from pathlib import Path

STATE_PATH = Path(__file__).resolve().parents[1] / "data" / "maintenance_gate.json"
DEFAULT_MESSAGE = "服务维护中，普通用户下载入口暂时关闭；管理员可继续提交和处理任务。"


def _read_raw() -> dict:
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def maintenance_state() -> dict:
    data = _read_raw()
    return {
        "enabled": bool(data.get("enabled", False)),
        "reason": str(data.get("reason") or DEFAULT_MESSAGE),
        "updated_at": int(data.get("updated_at") or 0),
        "updated_by": str(data.get("updated_by") or ""),
    }


def maintenance_enabled() -> bool:
    return bool(maintenance_state().get("enabled"))


def maintenance_message() -> str:
    return maintenance_state().get("reason") or DEFAULT_MESSAGE


def set_maintenance_enabled(enabled: bool, reason: str | None = None, updated_by: str | None = None) -> dict:
    state = {
        "enabled": bool(enabled),
        "reason": (reason or DEFAULT_MESSAGE).strip() if enabled else "",
        "updated_at": int(time.time()),
        "updated_by": (updated_by or "").strip(),
    }
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return maintenance_state()
