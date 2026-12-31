"""Install the Cloudless Bots integration into a Home Assistant config folder."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

log = logging.getLogger("cloudless_bots.ha_install")

ROOT = Path(__file__).resolve().parent.parent
INTEGRATION_SRC = ROOT / "custom_components" / "cloudless_bots"
HA_CONFIG_CANDIDATES = (
    Path("/homeassistant"),
    Path("/config"),
)


def find_ha_config(explicit: str | Path | None = None) -> Path | None:
    if explicit:
        path = Path(explicit)
        return path if path.is_dir() else None
    env = os.environ.get("CLOUDLESS_HA_CONFIG")
    if env:
        path = Path(env)
        return path if path.is_dir() else None
    for candidate in HA_CONFIG_CANDIDATES:
        if candidate.is_dir():
            return candidate
    return None


def install_integration(
    ha_config: Path | None = None,
    source: Path | None = None,
) -> dict[str, Any]:
    src = Path(source) if source else INTEGRATION_SRC
    config = ha_config if ha_config is not None else find_ha_config()
    if config is None:
        return {
            "available": False,
            "installed": False,
            "updated": False,
            "reason": "Open this page from the Cloudless Bots App.",
        }
    if not src.is_dir():
        return {
            "available": True,
            "installed": False,
            "updated": False,
            "reason": "Cloudless Bots integration files are missing from the App.",
        }

    dest = config / "custom_components" / "cloudless_bots"
    dest.parent.mkdir(parents=True, exist_ok=True)
    updated = _copy_tree(src, dest)
    marker = dest / ".installed_by_app"
    marker.write_text("cloudless_bots_app\n", encoding="utf-8")
    log.info("Cloudless Bots integration installed at %s", dest)
    return {
        "available": True,
        "installed": dest.joinpath("manifest.json").is_file(),
        "updated": updated,
        "path": str(dest),
        "reason": "",
    }


def integration_status(ha_config: Path | None = None) -> dict[str, Any]:
    config = ha_config if ha_config is not None else find_ha_config()
    if config is None:
        return {
            "available": False,
            "installed": False,
            "loaded": False,
            "configured": False,
            "reason": "Open this page from the Cloudless Bots App.",
        }
    manifest = config / "custom_components" / "cloudless_bots" / "manifest.json"
    installed = manifest.is_file()
    loaded = _component_loaded()
    configured = _entry_configured()
    reason = ""
    if installed and not configured and loaded is False:
        reason = "Restart Home Assistant once, then come back to this page."
    return {
        "available": True,
        "installed": installed,
        "loaded": loaded,
        "configured": configured,
        "reason": reason,
    }


def ensure_config_entry(host: str = "127.0.0.1", port: int = 8787) -> dict[str, Any]:
    status = integration_status()
    if not status.get("installed"):
        return {
            "attempted": False,
            "configured": False,
            "reason": status.get("reason") or "Cloudless Bots is still being added to Home Assistant.",
        }
    if status.get("configured"):
        return {"attempted": False, "configured": True, "reason": ""}

    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return {
            "attempted": False,
            "configured": False,
            "reason": "Home Assistant is not ready yet. Wait a moment, then come back.",
        }

    try:
        flow = _ha_request("POST", "/config/config_entries/flow", {"handler": "cloudless_bots", "show_advanced_options": False})
    except Exception as exc:
        detail = str(exc)
        if _needs_restart(detail):
            return {
                "attempted": True,
                "configured": False,
                "reason": "Restart Home Assistant once, then come back to this page.",
            }
        return {
            "attempted": True,
            "configured": False,
            "reason": "Home Assistant could not finish setup. Restart Home Assistant, then come back to this page.",
        }

    if not isinstance(flow, dict):
        return {
            "attempted": True,
            "configured": False,
            "reason": "Home Assistant could not finish setup. Restart Home Assistant, then come back to this page.",
        }
    if flow.get("type") == "abort" and flow.get("reason") == "already_configured":
        return {"attempted": True, "configured": True, "reason": ""}
    flow_id = flow.get("flow_id")
    if not flow_id:
        return {
            "attempted": True,
            "configured": False,
            "reason": "Home Assistant could not finish setup. Restart Home Assistant, then come back to this page.",
        }

    try:
        result = _ha_request(
            "POST",
            f"/config/config_entries/flow/{flow_id}",
            {"host": host, "port": port},
        )
    except Exception as exc:
        return {
            "attempted": True,
            "configured": False,
            "reason": "Home Assistant could not finish setup. Restart Home Assistant, then come back to this page.",
        }

    if isinstance(result, dict) and result.get("type") in {"create_entry", "abort"}:
        return {"attempted": True, "configured": True, "reason": ""}
    return {
        "attempted": True,
        "configured": False,
        "reason": "Home Assistant could not finish setup. Restart Home Assistant, then come back to this page.",
    }


def restart_home_assistant() -> dict[str, Any]:
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return {"ok": False, "reason": "Home Assistant restart is only available from the App."}
    try:
        _supervisor_request("POST", "/homeassistant/restart")
    except Exception as exc:
        return {"ok": False, "reason": str(exc)}
    return {"ok": True, "reason": ""}


def _copy_tree(src: Path, dest: Path) -> bool:
    changed = not dest.exists()
    dest.mkdir(parents=True, exist_ok=True)
    for src_path in src.rglob("*"):
        rel = src_path.relative_to(src)
        if any(part == "__pycache__" or part.endswith(".pyc") or part == ".DS_Store" for part in rel.parts):
            continue
        dest_path = dest / rel
        if src_path.is_dir():
            dest_path.mkdir(parents=True, exist_ok=True)
            continue
        data = src_path.read_bytes()
        if not dest_path.exists() or dest_path.read_bytes() != data:
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            dest_path.write_bytes(data)
            changed = True
    return changed


def _needs_restart(detail: str) -> bool:
    text = detail.lower()
    return "invalid handler" in text or "unknown handler" in text


def _component_loaded() -> bool | None:
    payload = _ha_request_optional("GET", "/config")
    if not isinstance(payload, dict):
        return None
    components = payload.get("components") or []
    return "cloudless_bots" in components


def _entry_configured() -> bool | None:
    payload = _ha_request_optional("GET", "/config/config_entries/entry")
    if payload is None:
        return None
    if isinstance(payload, dict):
        entries = payload.get("entries") or payload.get("config_entries") or []
    else:
        entries = payload
    if not isinstance(entries, list):
        return None
    return any(isinstance(item, dict) and item.get("domain") == "cloudless_bots" for item in entries)


def _ha_request_optional(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    if not os.environ.get("SUPERVISOR_TOKEN"):
        return None
    try:
        return _ha_request(method, path, body)
    except Exception:
        return None


def _ha_request(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    return _json_request(method, f"http://supervisor/core/api{path}", body)


def _supervisor_request(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    return _json_request(method, f"http://supervisor{path}", body)


def _json_request(method: str, url: str, body: dict[str, Any] | None = None) -> Any:
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        raise RuntimeError("SUPERVISOR_TOKEN is missing")
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urlopen(req, timeout=15) as response:
            raw = response.read()
    except HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", "replace")
            raise RuntimeError(f"{exc.code} {detail}".strip()) from exc
        finally:
            exc.close()
    except URLError as exc:
        raise RuntimeError(str(exc.reason or exc)) from exc
    if not raw:
        return {}
    return json.loads(raw.decode("utf-8"))
