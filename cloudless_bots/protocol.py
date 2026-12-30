"""Dreame MQTT application protocol for the L10s Ultra Gen 2."""

from __future__ import annotations

import base64
import json
import logging
import threading
import time
from typing import Any, Callable

from .mapping import ACTIONS, CORE_PROPERTIES, POLL_PROPERTIES, SUCTION_LEVELS
from .maps import MapStore
from .schedule import parse_schedule, remove_task, upsert_task
from .state import StateStore

log = logging.getLogger("cloudless_bots.protocol")

PublishFn = Callable[[str, bytes, int], None]


class DreameProtocol:
    def __init__(
        self,
        store: StateStore,
        publish: PublishFn,
        maps: MapStore | None = None,
        advertise_host: str = "127.0.0.1",
        upload_port: int = 19980,
    ) -> None:
        self.store = store
        self.publish = publish
        self.maps = maps
        self.advertise_host = advertise_host
        self.upload_port = upload_port
        self._lock = threading.Lock()
        self._next_id = 1000
        self._pending: dict[int, threading.Event] = {}
        self._results: dict[int, Any] = {}

    def handle_publish(self, topic: str, payload: bytes) -> None:
        self.store.touch()
        did = _did_from_topic(topic)
        if did:
            self.store.set_identity(did=did)
        try:
            message = json.loads(payload.decode("utf-8"))
        except Exception:
            return
        if not isinstance(message, dict):
            return

        if topic.startswith("/query/") or topic.startswith("/pair/"):
            self._handle_query(did or self.store.snapshot_did(), message, pair=topic.startswith("/pair/"))
            return
        if topic.startswith("/status/"):
            self._handle_status(message)
            return
        if topic.startswith("/recv/"):
            self._handle_recv(message)
            return
        method = _method_of(message)
        if method in {"_sync.gen_presigned_url", "_sync.gen_tmp_presigned_url", "oss_upload_url", "local.query_time"}:
            self._handle_query(did or self.store.snapshot_did(), message)

    def start(self) -> dict[str, Any]:
        return self.action(2, 1)

    def pause(self) -> dict[str, Any]:
        return self.action(2, 2)

    def dock(self) -> dict[str, Any]:
        return self.action(3, 1)

    def stop(self) -> dict[str, Any]:
        return self.action(4, 2)

    def locate(self) -> dict[str, Any]:
        return self.action(7, 1)

    def clear_warning(self) -> dict[str, Any]:
        return self.action(4, 3)

    def wash(self) -> dict[str, Any]:
        return self.action(4, 4, [{"piid": 10, "value": "2,1"}])

    def dry(self) -> dict[str, Any]:
        return self.action(4, 4, [{"piid": 10, "value": "3,1"}])

    def stop_dry(self) -> dict[str, Any]:
        return self.action(4, 4, [{"piid": 10, "value": "3,0"}])

    def auto_empty(self) -> dict[str, Any]:
        return self.action(15, 1)

    def request_map(self) -> dict[str, Any]:
        return self.action(6, 1, [{"piid": 2, "value": '{"frame_type":"I"}'}])

    def update_map_data(self, parameters: dict[str, Any]) -> dict[str, Any]:
        payload = json.dumps(parameters, separators=(",", ":"))
        log.info("update_map_data %s", payload)
        result = self.action(6, 2, [{"piid": 4, "value": payload}])
        log.info("update_map_data result %s", result)
        inner = result.get("result") if isinstance(result.get("result"), dict) else result
        code = None
        if isinstance(inner, dict):
            outs = inner.get("out") if isinstance(inner.get("out"), list) else []
            if outs and isinstance(outs[0], dict):
                code = outs[0].get("value")
            if inner.get("code") not in (None, 0):
                raise RuntimeError(f"map edit failed: {inner}")
        if code not in (None, 0):
            raise RuntimeError(f"map edit rejected with code {code}")
        try:
            time.sleep(2)
            self.request_map()
            time.sleep(3)
            self.request_map()
        except Exception as exc:
            log.debug("map refresh after edit failed: %s", exc)
        return result

    def current_map(self) -> dict[str, Any]:
        if not self.maps:
            return {}
        return self.maps.current()

    def set_restricted_zones(
        self,
        walls: list[list[int]] | None = None,
        zones: list[list[int]] | None = None,
        no_mops: list[list[int]] | None = None,
    ) -> dict[str, Any]:
        current = self.current_map()
        payload = {
            "line": _int_rows(walls if walls is not None else current.get("virtual_walls") or [], 4),
            "rect": _int_rows(zones if zones is not None else current.get("no_go_zones") or [], 4),
            "mop": _int_rows(no_mops if no_mops is not None else current.get("no_mop_zones") or [], 4),
        }
        return self.update_map_data({"vw": payload})

    def merge_rooms(self, rooms: list[int], map_id: int | None = None) -> dict[str, Any]:
        if len(rooms) < 2:
            raise ValueError("merge needs two rooms")
        return self.update_map_data({"msr": [int(rooms[0]), int(rooms[1])], "mapid": self._map_id(map_id)})

    def split_room(self, room: int, line: list[int], map_id: int | None = None) -> dict[str, Any]:
        if len(line) < 4:
            raise ValueError("split needs a line")
        dsrid = [int(line[0]), int(line[1]), int(line[2]), int(line[3]), int(room)]
        return self.update_map_data({"dsrid": dsrid, "mapid": self._map_id(map_id)})

    def rename_room(
        self,
        room: int,
        name: str | None = None,
        room_type: int | None = None,
        map_id: int | None = None,
    ) -> dict[str, Any]:
        current = self.current_map()
        nsr: dict[str, Any] = {}
        for item in current.get("rooms") or []:
            room_id = int(item["id"])
            if room_id == int(room):
                if name:
                    nsr[str(room_id)] = {
                        "name": base64.b64encode(str(name).encode("utf-8")).decode("ascii"),
                        "type": 0,
                        "index": 0,
                    }
                else:
                    nsr[str(room_id)] = {"type": int(room_type if room_type is not None else item.get("type") or 0), "index": 0}
            elif int(item.get("type") or 0) == 0 and item.get("name") and item.get("name") not in {"Room", f"Room {room_id}"}:
                nsr[str(room_id)] = {
                    "name": base64.b64encode(str(item["name"]).encode("utf-8")).decode("ascii"),
                    "type": 0,
                    "index": 0,
                }
            elif item.get("type"):
                nsr[str(room_id)] = {"type": int(item["type"]), "index": 0}
            else:
                nsr[str(room_id)] = {}
        if str(int(room)) not in nsr:
            if name:
                nsr[str(int(room))] = {
                    "name": base64.b64encode(str(name).encode("utf-8")).decode("ascii"),
                    "type": 0,
                    "index": 0,
                }
            else:
                nsr[str(int(room))] = {"type": int(room_type or 0), "index": 0}
        return self.update_map_data({"nsr": nsr, "mapid": self._map_id(map_id)})

    def schedules(self) -> list[dict[str, Any]]:
        return parse_schedule(self.store.snapshot().get("properties", {}).get("8.2"))

    def save_schedule(self, task: dict[str, Any]) -> dict[str, Any]:
        current = self.store.snapshot().get("properties", {}).get("8.2")
        payload = dict(task)
        if not payload.get("map_id"):
            payload["map_id"] = self._map_id(None)
        encoded, saved = upsert_task(current, payload)
        result = self.set_property(8, 2, encoded)
        self.store.update_properties([{"siid": 8, "piid": 2, "value": encoded, "code": 0}])
        return {"result": result, "schedule": saved, "schedules": parse_schedule(encoded)}

    def delete_schedule(self, schedule_id: int) -> dict[str, Any]:
        current = self.store.snapshot().get("properties", {}).get("8.2")
        remaining = remove_task(current, int(schedule_id))
        result = self.action(8, 1, [{"piid": 3, "value": str(int(schedule_id))}])
        self.set_property(8, 2, remaining)
        self.store.update_properties([{"siid": 8, "piid": 2, "value": remaining, "code": 0}])
        return {"result": result, "schedules": parse_schedule(remaining)}

    def _map_id(self, map_id: int | None) -> int:
        if map_id:
            return int(map_id)
        current = self.current_map()
        if current.get("map_id") is not None:
            return int(current["map_id"])
        return 0

    def reset_consumable(self, name: str) -> dict[str, Any]:
        siid, aiid = ACTIONS[name]
        return self.action(siid, aiid)

    def clean_rooms(self, rooms: list[int], repeats: int = 1) -> dict[str, Any]:
        props = self.store.snapshot().get("properties") or {}
        suction = props.get("4.4", 1)
        water = props.get("28.1") or props.get("4.5") or 2
        cleanlist = [[int(room), max(1, int(repeats)), suction, water, 1] for room in rooms]
        payload = json.dumps({"selects": cleanlist}, separators=(",", ":"))
        return self.action(
            4,
            1,
            [{"piid": 1, "value": 18}, {"piid": 10, "value": payload}],
        )

    def clean_zone(self, zones: list[list[int]], repeats: int = 1) -> dict[str, Any]:
        props = self.store.snapshot().get("properties") or {}
        suction = props.get("4.4", 1)
        water = props.get("28.1") or props.get("4.5") or 2
        areas = []
        for zone in zones:
            if len(zone) < 4:
                continue
            areas.append([int(zone[0]), int(zone[1]), int(zone[2]), int(zone[3]), max(1, int(repeats)), suction, water])
        payload = json.dumps({"areas": areas}, separators=(",", ":"))
        return self.action(
            4,
            1,
            [{"piid": 1, "value": 19}, {"piid": 10, "value": payload}],
        )

    def clean_spot(self, x: int, y: int) -> dict[str, Any]:
        payload = json.dumps({"points": [[int(x), int(y)]]}, separators=(",", ":"))
        return self.action(
            4,
            1,
            [{"piid": 1, "value": 20}, {"piid": 10, "value": payload}],
        )

    def set_fan_speed(self, name: str) -> dict[str, Any]:
        lookup = {label.lower(): value for value, label in SUCTION_LEVELS.items()}
        if name.lower() not in lookup:
            raise ValueError(f"unknown suction level {name}")
        return self.set_property(4, 4, lookup[name.lower()])

    def refresh(self, full: bool = False) -> dict[str, Any]:
        props = POLL_PROPERTIES if full else CORE_PROPERTIES
        result: dict[str, Any] = {}
        for index in range(0, len(props), 12):
            batch = [{"siid": siid, "piid": piid} for siid, piid in props[index : index + 12]]
            result = self.get_properties(batch)
        if self.maps:
            self.store.set_map_info(self.maps.snapshot())
        return result

    def action(self, siid: int, aiid: int, inputs: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        did = self._require_did()
        msg_id = self._alloc_id()
        payload = {
            "id": msg_id,
            "did": did,
            "method": "action",
            "params": {"did": did, "siid": siid, "aiid": aiid, "in": inputs or []},
            "from": "cloudless-bots",
        }
        return self._request(did, msg_id, payload)

    def get_properties(self, props: list[dict[str, int]]) -> dict[str, Any]:
        did = self._require_did()
        msg_id = self._alloc_id()
        params = [{"did": did, "siid": item["siid"], "piid": item["piid"]} for item in props]
        payload = {
            "id": msg_id,
            "did": did,
            "method": "get_properties",
            "params": params,
            "from": "cloudless-bots",
        }
        result = self._request(did, msg_id, payload)
        values = result.get("result")
        if isinstance(values, list):
            self.store.update_properties(values)
        return result

    def set_property(self, siid: int, piid: int, value: Any) -> dict[str, Any]:
        return self.set_properties([{"siid": siid, "piid": piid, "value": value}])

    def set_properties(self, props: list[dict[str, Any]]) -> dict[str, Any]:
        did = self._require_did()
        msg_id = self._alloc_id()
        params = [
            {"did": did, "siid": item["siid"], "piid": item["piid"], "value": item["value"]}
            for item in props
        ]
        payload = {
            "id": msg_id,
            "did": did,
            "method": "set_properties",
            "params": params,
            "from": "cloudless-bots",
        }
        result = self._request(did, msg_id, payload)
        values = result.get("result")
        if isinstance(values, list):
            updated = []
            for item, requested in zip(values, props):
                if isinstance(item, dict) and item.get("code") in (None, 0):
                    updated.append(
                        {
                            "siid": requested["siid"],
                            "piid": requested["piid"],
                            "value": requested["value"],
                            "code": 0,
                        }
                    )
            if updated:
                self.store.update_properties(updated)
        return result

    def set_auto_switch(self, key: str, value: Any) -> dict[str, Any]:
        payload = json.dumps({"k": key, "v": int(value)}, separators=(",", ":"))
        return self.set_property(4, 50, payload)

    def set_ai_bit(self, bit: int, enabled: bool) -> dict[str, Any]:
        current = self.store.snapshot().get("properties", {}).get("4.22") or 0
        try:
            current = int(current)
        except (TypeError, ValueError):
            current = 0
        new_value = current | bit if enabled else current & ~bit
        return self.set_property(4, 22, new_value)

    def _handle_query(self, did: str | None, message: dict[str, Any], pair: bool = False) -> None:
        data = message.get("data") if isinstance(message.get("data"), dict) else {}
        method = data.get("method") or message.get("method")
        msg_id = data.get("id") or message.get("id")
        params = data.get("params") if isinstance(data.get("params"), dict) else message.get("params")
        if not isinstance(params, dict):
            params = {}
        if not did:
            return
        if pair or method == "dev_start":
            fw = None
            inner = data.get("params") if isinstance(data.get("params"), dict) else {}
            if isinstance(inner, dict):
                fw = inner.get("ver")
                model = inner.get("model")
                self.store.set_identity(did=did, model=model, firmware=fw)
            self._reply(did, {"id": msg_id})
            return
        if method == "local.query_time":
            self._reply(did, {"id": msg_id, "method": "local.time", "params": int(time.time())})
            return
        if method in {"_sync.gen_presigned_url", "_sync.gen_tmp_presigned_url"}:
            self._reply(did, {"id": msg_id, "result": self._presigned_result(method, params)})
            return
        if method == "oss_upload_url":
            self._reply(did, {"id": msg_id, "result": self._oss_upload_result(params)})
            return
        if method == "ai_file_upload":
            return
        log.info("unhandled robot query method=%s", method)

    def _handle_status(self, message: dict[str, Any]) -> None:
        did = str(message.get("did") or "") or None
        data = message.get("data") if isinstance(message.get("data"), dict) else {}
        method = data.get("method")
        if did:
            self.store.set_identity(did=did)
        if method == "properties_changed":
            params = data.get("params")
            if isinstance(params, list):
                self.store.update_properties(params)
            return
        if method == "_otc.info":
            params = data.get("params") if isinstance(data.get("params"), dict) else {}
            inner = params.get("params") if isinstance(params.get("params"), dict) else params
            self.store.set_identity(
                did=did,
                model=inner.get("model") or params.get("model"),
                firmware=inner.get("fw_ver") or params.get("fw_ver"),
            )
            return
        if method == "event_occured" and did:
            msg_id = data.get("id") or message.get("id")
            self._reply(did, {"id": msg_id, "result": "ok"})
            return
        if method == "_sync.update_vacuum_mapinfo":
            params = data.get("params") if isinstance(data.get("params"), dict) else {}
            if self.maps:
                self.store.set_map_info(self.maps.snapshot())
            elif params:
                self.store.set_map_info({"available": True, "info": {"updated": True}})

    def _handle_recv(self, message: dict[str, Any]) -> None:
        data = message.get("data") if isinstance(message.get("data"), dict) else message
        msg_id = data.get("id") if isinstance(data, dict) else None
        if not isinstance(msg_id, int):
            msg_id = message.get("id") if isinstance(message.get("id"), int) else None
        if not isinstance(msg_id, int):
            return
        result = data.get("result") if isinstance(data, dict) else None
        if isinstance(result, list):
            self.store.update_properties(result)
        with self._lock:
            event = self._pending.get(msg_id)
            if event:
                self._results[msg_id] = data if isinstance(data, dict) else {"result": data}
                event.set()

    def _presigned_result(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        indexes = params.get("indexes")
        suffix = params.get("suffix")
        if isinstance(indexes, list) and indexes:
            return {"urls": [self._upload_entry(index=int(index)) for index in indexes]}
        if suffix:
            entry = self._upload_entry(suffix=str(suffix))
            return {str(suffix): entry, "urls": [entry]}
        return {"urls": [self._upload_entry(index=index) for index in (0, 1, 8, 9)]}

    def _upload_entry(self, index: int | None = None, suffix: str | None = None) -> dict[str, Any]:
        did = self.store.snapshot_did() or "device"
        expires = int(time.time()) + 3600
        if suffix:
            obj = f"ali_dreame/logs/{did}_{int(time.time())}.{suffix}"
            path = f"/device-log/pack/000000/{obj}"
        else:
            obj = f"ali_dreame/local/{did}/{index}"
            path = f"/iot/tmp/000000/{obj}"
        url = (
            f"http://{self.advertise_host}:{self.upload_port}{path}"
            f"?Expires={expires}&OSSAccessKeyId=local&Signature=local"
        )
        entry = {
            "url": url,
            "method": "PUT",
            "ok": True,
            "obj_name": obj,
            "expires_time": expires,
            "pwd": "local",
        }
        if index is not None:
            entry["index"] = index
        return entry

    def _oss_upload_result(self, params: dict[str, Any]) -> dict[str, Any]:
        filename = str(params.get("filename") or "photo.bin")
        basename = filename.rsplit("/", 1)[-1]
        expires = int(time.time()) + 3600
        url = (
            f"http://{self.advertise_host}:{self.upload_port}/upload/camera/{basename}"
            f"?Expires={expires}&OSSAccessKeyId=local&Signature=local"
        )
        entry = {
            "filename": filename,
            "expires_time": expires,
            "url": url,
            "obj_name": basename,
            "key": params.get("key") or "",
            "ossId": 1,
        }
        entry["urlMsg"] = dict(entry)
        return entry

    def _reply(self, did: str, payload: dict[str, Any]) -> None:
        self.publish(f"/result/{did}/", json.dumps(payload, separators=(",", ":")).encode(), 1)

    def _request(self, did: str, msg_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        event = threading.Event()
        with self._lock:
            self._pending[msg_id] = event
        try:
            self.publish(f"/ctrl/{did}/", json.dumps(payload, separators=(",", ":")).encode(), 1)
            if not event.wait(8):
                raise TimeoutError(f"robot did not answer command {payload.get('method')}")
            with self._lock:
                result = self._results.pop(msg_id, {})
            return result if isinstance(result, dict) else {"result": result}
        finally:
            with self._lock:
                self._pending.pop(msg_id, None)
                self._results.pop(msg_id, None)

    def _alloc_id(self) -> int:
        with self._lock:
            self._next_id += 1
            return self._next_id

    def _require_did(self) -> str:
        did = self.store.snapshot_did()
        if not did:
            raise RuntimeError("robot is not connected")
        return str(did)


def _int_rows(rows: list[Any], width: int) -> list[list[int]]:
    parsed: list[list[int]] = []
    for row in rows:
        if isinstance(row, (list, tuple)) and len(row) >= width:
            parsed.append([int(row[index]) for index in range(width)])
    return parsed


def _did_from_topic(topic: str) -> str | None:
    parts = [part for part in topic.split("/") if part]
    if len(parts) >= 2 and parts[0] in {"status", "query", "recv", "ctrl", "result", "w", "pair"}:
        return parts[1]
    return None


def _method_of(message: dict[str, Any]) -> str | None:
    data = message.get("data") if isinstance(message.get("data"), dict) else {}
    method = data.get("method") or message.get("method")
    return str(method) if method else None
