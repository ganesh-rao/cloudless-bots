"""Supported Dreame L10s Ultra Gen 2 model identifiers."""

from __future__ import annotations

from typing import Any

PRODUCT_NAME = "L10s Ultra Gen 2"
DEFAULT_MODEL = "dreame.vacuum.r2469a"
_PREFIX = "dreame.vacuum."

SUPPORTED_MODELS: dict[str, dict[str, str]] = {
    "dreame.vacuum.r2469a": {"id": "dreame.vacuum.r2469a", "short": "r2469a", "name": PRODUCT_NAME},
    "dreame.vacuum.r2469x": {"id": "dreame.vacuum.r2469x", "short": "r2469x", "name": PRODUCT_NAME},
    "dreame.vacuum.r5020a": {"id": "dreame.vacuum.r5020a", "short": "r5020a", "name": PRODUCT_NAME},
}


def list_supported_models() -> list[dict[str, str]]:
    return [dict(item) for item in SUPPORTED_MODELS.values()]


def normalize_model(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    if text.startswith(_PREFIX):
        return text
    if text.startswith("r") and text[1:].isalnum():
        return _PREFIX + text
    return text


def describe_model(value: str | None) -> dict[str, Any]:
    model = normalize_model(value) or DEFAULT_MODEL
    info = SUPPORTED_MODELS.get(model)
    if info:
        return {"model": model, "product_name": info["name"], "supported": True}
    return {"model": model, "product_name": model, "supported": False}


def model_from_firmware(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    if "," not in value:
        return None
    model = normalize_model(value.split(",", 1)[0])
    if model in SUPPORTED_MODELS:
        return model
    return None
