import asyncio
import json
from pathlib import Path
from typing import Any

from creart import it

from src.config import Config
from src.grpc.manager import WrapperManager

STATE_PATH = Path(__file__).resolve().parent.parent / "instance_state.json"
VALID_MODES = {"manual", "auto"}
PUBLIC_INSTANCE_ALIASES = ("wol", "wol1")


def get_instance_catalog() -> dict[str, dict[str, Any]]:
    cfg = it(Config)
    return {
        "local": {
            "alias": "local",
            "name": "本地实例",
            "url": cfg.instance.url,
            "secure": cfg.instance.secure,
            "kind": "local",
        },
        "wol": {
            "alias": "wol",
            "name": "公共实例 wm.wol.moe",
            "url": "wm.wol.moe",
            "secure": True,
            "kind": "public",
        },
        "wol1": {
            "alias": "wol1",
            "name": "公共实例 wm1.wol.moe",
            "url": "wm1.wol.moe",
            "secure": True,
            "kind": "public",
        },
    }


def load_instance_state() -> dict[str, Any]:
    state: dict[str, Any] = {"alias": "local", "mode": "manual", "disabled_aliases": []}
    try:
        if STATE_PATH.exists():
            data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            alias = str(data.get("alias", state["alias"]))
            mode = str(data.get("mode", state["mode"]))
            if alias.strip().lower() in get_instance_catalog():
                state["alias"] = alias.strip().lower()
            if mode.strip().lower() in VALID_MODES:
                state["mode"] = mode.strip().lower()
            disabled = data.get("disabled_aliases", [])
            if isinstance(disabled, list):
                valid_aliases = get_instance_catalog()
                seen = set()
                clean_disabled = []
                for item in disabled:
                    alias_item = str(item).strip().lower()
                    if alias_item in valid_aliases and alias_item not in seen:
                        seen.add(alias_item)
                        clean_disabled.append(alias_item)
                state["disabled_aliases"] = clean_disabled
    except Exception:
        pass
    return state


def save_instance_state(alias: str | None = None, mode: str | None = None, disabled_aliases: list[str] | None = None):
    state = load_instance_state()
    if alias is not None and alias.strip().lower() in get_instance_catalog():
        state["alias"] = alias.strip().lower()
    if mode is not None and mode.strip().lower() in VALID_MODES:
        state["mode"] = mode.strip().lower()
    if disabled_aliases is not None:
        valid_aliases = get_instance_catalog()
        seen = set()
        clean_disabled = []
        for item in disabled_aliases:
            alias_item = str(item).strip().lower()
            if alias_item in valid_aliases and alias_item not in seen:
                seen.add(alias_item)
                clean_disabled.append(alias_item)
        state["disabled_aliases"] = clean_disabled
    STATE_PATH.write_text(
        json.dumps(state, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def load_selected_alias() -> str:
    return load_instance_state()["alias"]


def load_instance_mode() -> str:
    return load_instance_state()["mode"]


def load_disabled_aliases() -> list[str]:
    return list(load_instance_state().get("disabled_aliases", []))


def set_alias_disabled(alias: str, disabled: bool = True) -> list[str]:
    alias = alias.strip().lower()
    if alias not in get_instance_catalog():
        raise KeyError(alias)
    disabled_aliases = load_disabled_aliases()
    if disabled and alias not in disabled_aliases:
        disabled_aliases.append(alias)
    if not disabled:
        disabled_aliases = [item for item in disabled_aliases if item != alias]
    save_instance_state(disabled_aliases=disabled_aliases)
    return disabled_aliases


def resolve_instance(alias: str) -> dict[str, Any]:
    alias = alias.strip().lower()
    catalog = get_instance_catalog()
    if alias not in catalog:
        raise KeyError(alias)
    return catalog[alias].copy()


async def probe_instance(alias: str) -> dict[str, Any]:
    meta = resolve_instance(alias)
    wm = WrapperManager()
    try:
        await wm.init(meta["url"], meta["secure"])
        wm.status.cache_invalidate()
        st = await asyncio.wait_for(wm.status(), timeout=12)
        meta.update({
            "connected": True,
            "status": bool(st.status),
            "ready": bool(st.ready),
            "regions": list(st.regions),
            "client_count": getattr(st, "client_count", None),
        })
    except Exception as e:
        meta.update({
            "connected": False,
            "status": False,
            "ready": False,
            "regions": [],
            "client_count": None,
            "error": str(e),
        })
    return meta


async def choose_instance_for_storefront(storefront: str) -> dict[str, Any]:
    storefront = storefront.strip().upper()
    checked: list[dict[str, Any]] = []

    disabled_aliases = set(load_disabled_aliases())

    if "local" in disabled_aliases:
        local = resolve_instance("local")
        local.update({"disabled": True, "status": False, "ready": False, "regions": [], "client_count": None})
    else:
        local = await probe_instance("local")
        local["disabled"] = False
    checked.append(local)
    if not local.get("disabled") and local.get("status") and storefront in [r.upper() for r in local.get("regions", [])]:
        return {
            "storefront": storefront,
            "selected": local,
            "checked": checked,
            "reason": "local_supported",
        }

    ready_public = []
    fallback_public = []
    for alias in PUBLIC_INSTANCE_ALIASES:
        if alias in disabled_aliases:
            meta = resolve_instance(alias)
            meta.update({"disabled": True, "status": False, "ready": False, "regions": [], "client_count": None})
        else:
            meta = await probe_instance(alias)
            meta["disabled"] = False
        checked.append(meta)
        if not meta.get("disabled") and meta.get("status") and storefront in [r.upper() for r in meta.get("regions", [])]:
            if meta.get("ready"):
                ready_public.append(meta)
            else:
                fallback_public.append(meta)

    if ready_public:
        return {
            "storefront": storefront,
            "selected": ready_public[0],
            "checked": checked,
            "reason": "public_supported_ready",
        }

    if fallback_public:
        return {
            "storefront": storefront,
            "selected": fallback_public[0],
            "checked": checked,
            "reason": "public_supported_not_ready",
        }

    return {
        "storefront": storefront,
        "selected": None,
        "checked": checked,
        "reason": "no_instance_supports_storefront",
    }


def get_runtime_instance_meta(app) -> dict[str, Any]:
    return app.bot_data.get("instance_meta") or resolve_instance(load_selected_alias())


def get_runtime_instance_mode(app) -> str:
    mode = app.bot_data.get("instance_mode")
    if mode in VALID_MODES:
        return mode
    return load_instance_mode()


def set_runtime_instance_mode(app, mode: str, persist: bool = True):
    mode = mode.strip().lower()
    if mode not in VALID_MODES:
        raise ValueError(mode)
    app.bot_data["instance_mode"] = mode
    if persist:
        save_instance_state(mode=mode)


def _decrypt_task_done(task: asyncio.Task):
    if task.cancelled():
        return
    exc = task.exception()
    if exc:
        print(f"decrypt stream stopped with error: {exc}")


async def switch_instance(app, alias: str) -> dict[str, Any]:
    meta = resolve_instance(alias)
    wm = it(WrapperManager)
    await wm.init(meta["url"], meta["secure"])
    wm.status.cache_invalidate()
    try:
        status = await asyncio.wait_for(wm.status(), timeout=12)
        meta.update({
            "connected": True,
            "status": bool(status.status),
            "ready": bool(status.ready),
            "regions": list(status.regions),
            "client_count": getattr(status, "client_count", None),
        })
    except Exception as exc:
        meta.update({
            "connected": False,
            "status": False,
            "ready": False,
            "regions": [],
            "client_count": None,
            "error": str(exc),
        })

    old_task = app.bot_data.get("decrypt_task")
    if old_task and not old_task.done():
        old_task.cancel()
        try:
            await asyncio.wait_for(old_task, timeout=3)
        except asyncio.CancelledError:
            pass
        except Exception:
            pass

    ripper = app.bot_data["ripper"]
    decrypt_task = asyncio.create_task(
        wm.decrypt_init(
            on_success=ripper.on_decrypt_success,
            on_failure=ripper.on_decrypt_failed,
        )
    )
    decrypt_task.add_done_callback(_decrypt_task_done)

    app.bot_data["decrypt_task"] = decrypt_task
    app.bot_data["instance_meta"] = meta
    save_instance_state(alias=alias)
    return meta
