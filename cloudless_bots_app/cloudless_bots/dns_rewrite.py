"""Add Dreame DNS rules to AdGuard Home on this machine."""

from __future__ import annotations

import json
import logging
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

log = logging.getLogger("cloudless_bots.dns_rewrite")

DREAME_HOST = "10000.mt.eu.iot.dreame.tech"
ADGUARD_HOST = "127.0.0.1"
ADGUARD_PORT = 45158
ADGUARD_REWRITES = (
    "*.dreame.tech",
    "dreame.tech",
    "*.iot.dreame.tech",
    "iot.dreame.tech",
    "*.iot.dreame.life",
    "iot.dreame.life",
)
NO_ADGUARD = "Port 53 is already in use. Add the Dreame DNS rules on that DNS server."


def dns_rewrite_status(advertise: str, dns_enabled: bool) -> dict[str, Any]:
    if dns_enabled or not advertise:
        return _status()
    probe = _adguard_probe()
    if _query_a(DREAME_HOST) == advertise:
        return _status(
            needed=True,
            provider="adguard" if probe in {"ok", "login"} else "",
            applied=True,
            detail=f"{DREAME_HOST} already resolves to {advertise}.",
        )
    if probe == "ok":
        return _status(
            needed=True,
            provider="adguard",
            can_apply=True,
            detail="AdGuard Home is using port 53. Add the Dreame DNS rules to it.",
        )
    if probe == "login":
        return _status(
            needed=True,
            provider="adguard",
            needs_login=True,
            instructions=adguard_login_instructions(advertise),
            detail="AdGuard Home requires a login. Add the Dreame DNS rewrites in AdGuard Home.",
        )
    return _status(
        needed=True,
        instructions=generic_dns_instructions(advertise),
        detail=NO_ADGUARD,
    )


def apply_dns_rewrite(advertise: str) -> dict[str, Any]:
    if not advertise:
        return {"ok": False, "reason": "Home Assistant address is missing."}
    status = dns_rewrite_status(advertise, dns_enabled=False)
    if status.get("applied"):
        return {"ok": True, "reason": status.get("detail") or "Dreame DNS rules are already in place.", "status": status}
    if status.get("needs_login"):
        return {
            "ok": False,
            "needs_login": True,
            "reason": status.get("detail") or "AdGuard Home requires a login.",
            "instructions": status.get("instructions") or adguard_login_instructions(advertise),
            "status": status,
        }
    if not status.get("can_apply"):
        return {
            "ok": False,
            "reason": status.get("detail") or "No supported DNS server was found on this machine.",
            "instructions": status.get("instructions") or generic_dns_instructions(advertise),
            "status": status,
        }
    try:
        _apply_adguard(advertise)
    except _AdGuardLoginRequired:
        instructions = adguard_login_instructions(advertise)
        return {
            "ok": False,
            "needs_login": True,
            "reason": "AdGuard Home requires a login.",
            "instructions": instructions,
        }
    except Exception as exc:
        log.warning("DNS rewrite failed: %s", exc)
        return {"ok": False, "reason": str(exc)}

    if _wait_for_answer(advertise):
        return {
            "ok": True,
            "reason": f"{DREAME_HOST} now resolves to {advertise}.",
            "status": dns_rewrite_status(advertise, dns_enabled=False),
        }
    return {
        "ok": False,
        "reason": "The DNS rules were saved, but this machine does not yet resolve the Dreame hostname to the Home Assistant address.",
        "status": dns_rewrite_status(advertise, dns_enabled=False),
    }


def adguard_login_instructions(advertise: str) -> str:
    lines = [
        "Open AdGuard Home, go to Filters → DNS rewrites, and add:",
        *[f"{name} → {advertise}" for name in ADGUARD_REWRITES],
    ]
    return "\n".join(lines)


def generic_dns_instructions(advertise: str) -> str:
    lines = [
        "Add these Dreame DNS rules on the DNS server that already uses port 53:",
        *[f"{name} → {advertise}" for name in ADGUARD_REWRITES],
    ]
    return "\n".join(lines)


def _status(
    *,
    needed: bool = False,
    provider: str = "",
    can_apply: bool = False,
    applied: bool = False,
    needs_login: bool = False,
    instructions: str = "",
    detail: str = "",
) -> dict[str, Any]:
    return {
        "needed": needed,
        "provider": provider,
        "can_apply": can_apply,
        "applied": applied,
        "needs_login": needs_login,
        "instructions": instructions,
        "detail": detail,
    }


def _apply_adguard(advertise: str) -> None:
    settings = _adguard_request("GET", "/control/rewrite/settings")
    if isinstance(settings, dict) and settings.get("enabled") is False:
        _adguard_request("PUT", "/control/rewrite/settings/update", {"enabled": True})
    existing = _adguard_request("GET", "/control/rewrite/list")
    if not isinstance(existing, list):
        raise _AdGuardLoginRequired("AdGuard Home requires a login.")
    rules = existing
    by_domain = {
        str(item.get("domain") or "").rstrip(".").lower(): item
        for item in rules
        if isinstance(item, dict)
    }
    for domain in ADGUARD_REWRITES:
        current = by_domain.get(domain)
        entry = {"domain": domain, "answer": advertise, "enabled": True}
        if current is None:
            _adguard_request("POST", "/control/rewrite/add", entry)
        elif str(current.get("answer") or "") != advertise or current.get("enabled") is False:
            _adguard_request(
                "PUT",
                "/control/rewrite/update",
                {"target": {"domain": domain, "answer": current.get("answer")}, "update": entry},
            )
    log.info("Added Dreame DNS rules to AdGuard Home")


def _adguard_probe() -> str:
    try:
        payload = _adguard_request("GET", "/control/rewrite/list")
    except _AdGuardLoginRequired:
        return "login"
    except Exception:
        return "missing"
    if isinstance(payload, list):
        return "ok"
    raw = str((payload or {}).get("raw") or "") if isinstance(payload, dict) else ""
    if "login" in raw.lower() or "<html" in raw.lower():
        return "login"
    return "missing"


def _wait_for_answer(advertise: str, timeout: float = 12.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _query_a(DREAME_HOST) == advertise:
            return True
        time.sleep(0.5)
    return False


def _adguard_request(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    return _json_request(method, f"http://{ADGUARD_HOST}:{ADGUARD_PORT}{path}", body, timeout=1.5)


class _AdGuardLoginRequired(RuntimeError):
    pass


def _query_a(name: str) -> str | None:
    from .setup import query_a

    return query_a(name, "127.0.0.1", 53, timeout=0.4)


def _json_request(
    method: str,
    url: str,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 8,
) -> Any:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req_headers = {"Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)
    req = Request(url, data=data, method=method, headers=req_headers)
    try:
        with urlopen(req, timeout=timeout) as response:
            raw = response.read()
    except HTTPError as exc:
        try:
            if "45158" in url and exc.code in {401, 403}:
                raise _AdGuardLoginRequired("AdGuard Home requires a login.") from exc
            detail = exc.read().decode("utf-8", "replace")
            raise RuntimeError(f"{exc.code} {detail}".strip()) from exc
        finally:
            exc.close()
    except URLError as exc:
        raise RuntimeError(str(exc.reason or exc)) from exc
    if not raw:
        return {}
    text = raw.decode("utf-8")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"raw": text}
