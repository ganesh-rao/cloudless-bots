"""Unit tests for state, schedule, history, and mapping helpers."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests.helpers import ROOT  # noqa: F401

from cloudless_bots.history import HistoryStore, _as_int as history_int
from cloudless_bots.mapping import catalog, named_status, public_properties, _parse_auto_switch
from cloudless_bots.schedule import (
    encode_schedule,
    encode_task,
    next_schedule_id,
    parse_schedule,
    remove_task,
    upsert_task,
    _as_int as schedule_int,
)
from cloudless_bots.state import StateStore


class StateStoreTests(unittest.TestCase):
    def test_offline_snapshot_and_firmware_fallback(self) -> None:
        store = StateStore()
        snapshot = store.snapshot()
        self.assertFalse(snapshot["online"])
        self.assertEqual(snapshot["activity"], "unavailable")
        self.assertEqual(snapshot["model"], "dreame.vacuum.r2469a")

        store.update_properties([{"siid": 99, "piid": 17, "value": "r2469a,4.3.9_1", "code": 0}])
        self.assertEqual(store.snapshot()["firmware"], "4.3.9_1")
        store.update_properties([{"siid": 99, "piid": 17, "value": "4.3.9_1", "code": 0}])
        store.set_identity(firmware="")
        store.state.firmware = None
        self.assertEqual(store.snapshot()["firmware"], "4.3.9_1")

    def test_identity_properties_map_and_error(self) -> None:
        store = StateStore()
        store.mark_online("device_1")
        self.assertIsNone(store.snapshot_did())
        store.mark_online("device_1", "1")
        store.touch()
        store.set_identity(did="1", model="dreame.vacuum.r2469a", firmware="1.0")
        store.set_identity()
        store.update_properties(
            [
                {"piid": 1, "value": 1},
                {"siid": 2, "value": 1},
                {"siid": 2, "piid": 1, "value": 6, "code": 1},
                {"siid": 2, "piid": 1, "code": 0},
                {"siid": 2, "piid": 1, "value": 6, "code": 0},
                {"siid": 3, "piid": 1, "value": 80},
                "skip",
            ]
        )
        store.set_map_info({"rooms": [{"id": 1, "name": "Kitchen"}]})
        store.set_error("boom")
        snapshot = store.snapshot()
        self.assertTrue(snapshot["online"])
        self.assertEqual(snapshot["battery"], 80)
        self.assertEqual(snapshot["firmware"], "1.0")
        self.assertEqual(snapshot["last_error"], "boom")
        self.assertEqual(snapshot["rooms"][0]["name"], "Kitchen")
        store.mark_offline()
        self.assertEqual(store.snapshot()["activity"], "unavailable")


class ScheduleTests(unittest.TestCase):
    def test_parse_skips_invalid_rows_and_sorts(self) -> None:
        self.assertEqual(parse_schedule(None), [])
        self.assertEqual(parse_schedule(""), [])
        raw = "bad;1-1-09:00;xx-1-10:00-1111111-1-0-1-2-0;2-3-08:00-1111100-0-1-x-y-1,5;1-2-07:30-1-1-0-1-2-0"
        tasks = parse_schedule(raw)
        self.assertEqual([task["id"] for task in tasks], [1, 2])
        self.assertTrue(tasks[0]["enabled"])
        self.assertTrue(tasks[1]["invalid"])
        self.assertTrue(tasks[1]["once"])
        self.assertEqual(tasks[1]["rooms"], [1, 5])
        self.assertIsNone(tasks[1]["suction_level"])
        self.assertEqual(tasks[0]["repeats"], "0000001")

    def test_encode_defaults_upsert_and_remove(self) -> None:
        encoded = encode_task({"id": 3, "enabled": False, "once": True, "rooms": []})
        self.assertIn("3-0-09:00-1111111-0-0-1-2-0", encoded)
        self.assertEqual(encode_schedule([]), "")
        self.assertEqual(next_schedule_id([{"id": 1}, {"id": 2}]), 3)
        self.assertEqual(next_schedule_id([{"name": "skip"}]), 1)

        first, saved = upsert_task("", {"time": "09:30", "repeats": "1111100", "rooms": [1]})
        self.assertEqual(saved["id"], 1)
        updated, saved = upsert_task(first, {"id": 1, "time": "10:00", "enabled": True})
        self.assertEqual(saved["time"], "10:00")
        added, saved = upsert_task(updated, {"id": "2", "time": "11:00"})
        self.assertEqual(saved["id"], 2)
        remaining = remove_task(added, 1)
        self.assertEqual([task["id"] for task in parse_schedule(remaining)], [2])
        self.assertIsNone(schedule_int("nope"))
        self.assertEqual(schedule_int("4"), 4)


class HistoryTests(unittest.TestCase):
    def test_live_session_updates_and_map_seed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "history.json"
            history = HistoryStore(path)
            history.observe(
                {
                    "state_code": 1,
                    "cleaning_time": 4,
                    "cleaned_area": 2,
                    "suction_level": 1,
                    "cleaning_mode_name": "Sweeping",
                    "properties": {"4.8": 1000},
                }
            )
            history.observe(
                {
                    "state_code": 7,
                    "cleaning_time": 3,
                    "cleaned_area": 9,
                    "properties": {"4.8": 1001},
                }
            )
            history.observe({"state_code": 4, "cleaning_time": 9, "cleaned_area": 9, "properties": {}})
            snapshot = history.snapshot()
            self.assertIsNotNone(snapshot["active"])
            self.assertEqual(snapshot["active"]["cleaned_area"], 9)
            self.assertEqual(snapshot["active"]["started"], 1001)

            history.observe(
                {"state_code": 13, "cleaning_time": 12, "cleaned_area": 8, "properties": {}},
                {"map": {"last_complete_clean_time": 50}},
            )
            snapshot = history.snapshot({"cleaning_count": 2})
            self.assertIsNone(snapshot["active"])
            self.assertEqual(snapshot["sessions"][0]["cleaned_area"], 9)
            self.assertTrue(any(item.get("source") == "map" for item in snapshot["sessions"]))

            history.observe({"state_code": 1, "cleaning_time": 1, "cleaned_area": 1, "properties": {}})
            history.observe({"state_code": 5, "cleaning_time": 2, "cleaned_area": 2, "properties": {}})
            self.assertTrue(any(item.get("completed") is False for item in history.snapshot()["sessions"]))

            history.observe(
                {"state_code": 2, "properties": {}, "map": {"last_complete_clean_time": 50}},
            )
            history.observe(
                {"state_code": 2, "properties": {}},
                {"last_complete_clean_time": 80},
            )
            history.observe(
                {"state_code": 2, "properties": {}},
                {"map": {"last_complete_clean_time": 90}},
            )

    def test_load_save_and_session_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.json"
            path.write_text("{not json")
            HistoryStore(path)

            path.write_text(json.dumps([{"started": 1, "ended": 2, "source": "live"}, "skip"]))
            loaded = HistoryStore(path)
            self.assertEqual(len(loaded.snapshot()["sessions"]), 1)

            path.write_text(json.dumps({"sessions": "nope"}))
            HistoryStore(path)

            history = HistoryStore(Path(tmp) / "fresh.json")
            for index in range(55):
                history._sessions.append(
                    {"started": index, "ended": index, "source": "live", "completed": True}
                )
            history._append({"started": 1, "ended": 1, "source": "live"})
            history._append({"started": 99, "ended": 99, "source": "live"})
            self.assertEqual(len(history._sessions), 50)
            self.assertIsNone(history_int(None))
            self.assertIsNone(history_int(""))
            self.assertIsNone(history_int("x"))
            self.assertEqual(history_int("7"), 7)
            self.assertEqual(history.snapshot()["sessions"][0]["ended"], 99)


class MappingTests(unittest.TestCase):
    def test_catalog_named_status_and_auto_switch(self) -> None:
        data = catalog()
        self.assertTrue(data["switches"])
        self.assertTrue(data["selects"])
        named = named_status({"4.4": 1, "4.50": '[{"k":"AutoDry","v":1}]', "2.2": 0})
        self.assertEqual(named["suction_level_name"], "Standard")
        self.assertEqual(named["auto_switch"]["AutoDry"], 1)
        self.assertEqual(public_properties({"1.5": "secret", "2.1": 6}), {"2.1": 6})
        store = StateStore()
        store.mark_online("device_9", "9")
        store.update_properties([{"siid": 1, "piid": 5, "value": "secret", "code": 0}])
        full = store.full_snapshot()
        self.assertEqual(full["did"], "9")
        self.assertEqual(full["client_id"], "device_9")
        self.assertEqual(full["properties"]["1.5"], "secret")
        self.assertEqual(_parse_auto_switch(None), {})
        self.assertEqual(_parse_auto_switch("{bad"), {})
        self.assertEqual(_parse_auto_switch({"k": "HotWash", "v": 0}), {"HotWash": 0})
        self.assertEqual(_parse_auto_switch(["skip", {"k": "UVLight", "v": 1}]), {"UVLight": 1})
        self.assertEqual(_parse_auto_switch(12), {})


if __name__ == "__main__":
    unittest.main()
