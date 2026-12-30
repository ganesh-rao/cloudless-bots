#!/usr/bin/env python3
"""Copy the runtime files into the Home Assistant App folder."""

from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "cloudless_bots_app"
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")


def main() -> None:
    for name in ("cloudless_bots", "custom_components", "certs"):
        src = ROOT / name
        dest = APP / name
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(src, dest, ignore=IGNORE)
        print(f"synced {name} -> {dest}")


if __name__ == "__main__":
    main()
