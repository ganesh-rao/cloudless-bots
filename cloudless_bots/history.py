"""Local cleaning history recorded from robot state and map metadata."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

CLEANING_STATES = {1, 7, 11, 12, 15, 25, 27}
DOCKED_STATES = {2, 6, 13}


class HistoryStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._sessions: list[dict[str, Any]] = []
        self._active: dict[str, Any] | None = None
        self._load()

    def snapshot(self, status: dict[str, Any] | None = None) -> dict[str, Any]:
        status = status or {}
        with self._lock:
            sessions = list(self._sessions)
            active = dict(self._active) if self._active else None
        last = sessions[0] if sessions else None
        return {
            "cleaning_count": status.get("cleaning_count"),
            "total_cleaning_time": status.get("total_cleaning_time"),
            "total_cleaned_area": status.get("total_cleaned_area"),
            "first_cleaning_date": status.get("first_cleaning_date"),
            "last_cleaning_time": (last or {}).get("ended") or (last or {}).get("started"),
            "sessions": sessions,
            "active": active,
        }

    def observe(self, status: dict[str, Any], map_info: dict[str, Any] | None = None) -> None:
        now = int(time.time())
        state_code = status.get("state_code")
        cleaning_time = _as_int(status.get("cleaning_time")) or 0
        cleaned_area = _as_int(status.get("cleaned_area")) or 0
        started = _as_int((status.get("properties") or {}).get("4.8"))
        map_data = ((map_info or status.get("map") or {}).get("map") or map_info or {})
        last_complete = _as_int(map_data.get("last_complete_clean_time") if isinstance(map_data, dict) else None)

        with self._lock:
            if last_complete:
                self._seed_completed(last_complete)
            if state_code in CLEANING_STATES:
                if not self._active:
                    self._active = {
                        "started": started or now,
                        "ended": None,
                        "cleaning_time": cleaning_time,
                        "cleaned_area": cleaned_area,
                        "suction_level": status.get("suction_level"),
                        "cleaning_mode": status.get("cleaning_mode_name"),
                        "completed": False,
                        "source": "live",
                    }
                else:
                    self._active["cleaning_time"] = max(int(self._active.get("cleaning_time") or 0), cleaning_time)
                    self._active["cleaned_area"] = max(int(self._active.get("cleaned_area") or 0), cleaned_area)
                    if started:
                        self._active["started"] = started
            elif self._active and state_code in DOCKED_STATES | {5}:
                session = dict(self._active)
                session["ended"] = now
                session["cleaning_time"] = max(int(session.get("cleaning_time") or 0), cleaning_time)
                session["cleaned_area"] = max(int(session.get("cleaned_area") or 0), cleaned_area)
                session["completed"] = state_code in DOCKED_STATES
                self._append(session)
                self._active = None
            self._save_locked()

    def _seed_completed(self, timestamp: int) -> None:
        if any(int(item.get("ended") or item.get("started") or 0) == timestamp for item in self._sessions):
            return
        if any(abs(int(item.get("ended") or 0) - timestamp) < 120 for item in self._sessions):
            return
        self._append(
            {
                "started": timestamp,
                "ended": timestamp,
                "cleaning_time": None,
                "cleaned_area": None,
                "suction_level": None,
                "cleaning_mode": None,
                "completed": True,
                "source": "map",
            }
        )

    def _append(self, session: dict[str, Any]) -> None:
        key = (session.get("started"), session.get("ended"), session.get("source"))
        if any((item.get("started"), item.get("ended"), item.get("source")) == key for item in self._sessions):
            return
        self._sessions.append(session)
        self._sessions.sort(key=lambda item: int(item.get("ended") or item.get("started") or 0), reverse=True)
        self._sessions = self._sessions[:50]

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text())
        except Exception:
            return
        sessions = data.get("sessions") if isinstance(data, dict) else data
        if isinstance(sessions, list):
            self._sessions = [item for item in sessions if isinstance(item, dict)]

    def _save_locked(self) -> None:
        payload = {"sessions": self._sessions, "active": self._active}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload))
        tmp.replace(self.path)


def _as_int(value: Any) -> int | None:
    try:
        if value in (None, ""):
            return None
        return int(value)
    except (TypeError, ValueError):
        return None
