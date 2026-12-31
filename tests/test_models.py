"""Nearest L10s Ultra Gen 2 model support tests."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from urllib.request import urlopen

from tests.ha_stubs import install
from tests.helpers import ROOT, free_port

install()

from cloudless_bots.api import ApiServer
from cloudless_bots.mapping import catalog
from cloudless_bots.models import (
    DEFAULT_MODEL,
    PRODUCT_NAME,
    describe_model,
    list_supported_models,
    model_from_firmware,
    normalize_model,
)
from cloudless_bots.protocol import DreameProtocol
from cloudless_bots.setup import build_setup_status
from cloudless_bots.state import StateStore
from custom_components.cloudless_bots.coordinator import CloudlessBotsCoordinator
from custom_components.cloudless_bots.entity import CloudlessBotsEntity
from custom_components.cloudless_bots.vacuum import CloudlessBotsVacuum
from tests.ha_stubs import FakeHass
from tests.test_integration import FakeApi


SUPPORTED = (
    "dreame.vacuum.r2469a",
    "dreame.vacuum.r2469x",
    "dreame.vacuum.r5020a",
)


class ModelRegistryTests(unittest.TestCase):
    def test_supported_gen2_models_are_listed(self) -> None:
        models = list_supported_models()
        self.assertEqual([item["id"] for item in models], list(SUPPORTED))
        self.assertTrue(all(item["name"] == PRODUCT_NAME for item in models))
        self.assertEqual(DEFAULT_MODEL, "dreame.vacuum.r2469a")
        self.assertEqual(PRODUCT_NAME, "L10s Ultra Gen 2")

    def test_normalize_short_full_and_empty_names(self) -> None:
        self.assertIsNone(normalize_model(None))
        self.assertIsNone(normalize_model(""))
        self.assertIsNone(normalize_model("   "))
        self.assertEqual(normalize_model("r2469a"), "dreame.vacuum.r2469a")
        self.assertEqual(normalize_model("R2469X"), "dreame.vacuum.r2469x")
        self.assertEqual(normalize_model("dreame.vacuum.r5020a"), "dreame.vacuum.r5020a")
        self.assertEqual(normalize_model("DREAME.VACUUM.R2469A"), "dreame.vacuum.r2469a")
        self.assertEqual(normalize_model("r2228d"), "dreame.vacuum.r2228d")
        self.assertEqual(normalize_model("custom-model"), "custom-model")

    def test_describe_supported_unknown_and_missing_models(self) -> None:
        missing = describe_model(None)
        self.assertEqual(missing["model"], DEFAULT_MODEL)
        self.assertEqual(missing["product_name"], PRODUCT_NAME)
        self.assertTrue(missing["supported"])

        gen2 = describe_model("r2469x")
        self.assertEqual(gen2["model"], "dreame.vacuum.r2469x")
        self.assertEqual(gen2["product_name"], PRODUCT_NAME)
        self.assertTrue(gen2["supported"])

        other = describe_model("r2228d")
        self.assertEqual(other["model"], "dreame.vacuum.r2228d")
        self.assertEqual(other["product_name"], "dreame.vacuum.r2228d")
        self.assertFalse(other["supported"])

        raw = describe_model("custom-model")
        self.assertEqual(raw["model"], "custom-model")
        self.assertFalse(raw["supported"])

    def test_model_from_firmware_prefix(self) -> None:
        self.assertIsNone(model_from_firmware(None))
        self.assertIsNone(model_from_firmware(""))
        self.assertIsNone(model_from_firmware("4.3.9_1"))
        self.assertEqual(model_from_firmware("r2228d,4.3.9_1"), "dreame.vacuum.r2228d")
        self.assertEqual(model_from_firmware("r2469x,4.3.9_1636"), "dreame.vacuum.r2469x")
        self.assertEqual(model_from_firmware("R5020A,4.3.9_1"), "dreame.vacuum.r5020a")
        self.assertEqual(model_from_firmware("dreame.vacuum.r2469a,4.3.9_1"), "dreame.vacuum.r2469a")


class ModelStateTests(unittest.TestCase):
    def test_identity_keeps_nearest_models_instead_of_r2469a(self) -> None:
        store = StateStore()
        store.set_identity(model="r2469x")
        snapshot = store.snapshot()
        self.assertEqual(snapshot["model"], "dreame.vacuum.r2469x")
        self.assertEqual(snapshot["product_name"], PRODUCT_NAME)
        self.assertTrue(snapshot["supported"])

        store.set_identity(model="dreame.vacuum.r5020a")
        snapshot = store.snapshot()
        self.assertEqual(snapshot["model"], "dreame.vacuum.r5020a")
        self.assertTrue(snapshot["supported"])

    def test_firmware_prefix_identifies_model_when_identity_is_missing(self) -> None:
        store = StateStore()
        store.update_properties([{"siid": 99, "piid": 17, "value": "r5020a,4.3.9_1", "code": 0}])
        snapshot = store.snapshot()
        self.assertEqual(snapshot["model"], "dreame.vacuum.r5020a")
        self.assertEqual(snapshot["firmware"], "4.3.9_1")
        self.assertTrue(snapshot["supported"])

    def test_unknown_model_stays_visible_and_unsupported(self) -> None:
        store = StateStore()
        store.mark_online("device_1", "1")
        store.set_identity(model="r2228d")
        snapshot = store.snapshot()
        self.assertTrue(snapshot["online"])
        self.assertEqual(snapshot["model"], "dreame.vacuum.r2228d")
        self.assertFalse(snapshot["supported"])
        self.assertEqual(snapshot["product_name"], "dreame.vacuum.r2228d")

    def test_known_identity_is_not_overwritten_by_firmware_prefix(self) -> None:
        store = StateStore()
        store.set_identity(model="r2469x")
        store.update_properties([{"siid": 99, "piid": 17, "value": "r2469a,4.3.9_1", "code": 0}])
        self.assertEqual(store.snapshot()["model"], "dreame.vacuum.r2469x")


class ModelProtocolTests(unittest.TestCase):
    def test_dev_start_and_otc_info_normalize_nearest_models(self) -> None:
        store = StateStore()
        protocol = DreameProtocol(store, lambda *_args: None)
        store.mark_online("device_1", "1")
        protocol.handle_publish(
            "/pair/1/",
            json.dumps({"id": 2, "data": {"method": "dev_start", "params": {"ver": "1.2", "model": "r2469x"}}}).encode(),
        )
        self.assertEqual(store.snapshot()["model"], "dreame.vacuum.r2469x")
        protocol.handle_publish(
            "/status/1/",
            json.dumps(
                {
                    "did": "1",
                    "data": {"method": "_otc.info", "params": {"params": {"model": "r5020a", "fw_ver": "9"}}},
                }
            ).encode(),
        )
        snapshot = store.snapshot()
        self.assertEqual(snapshot["model"], "dreame.vacuum.r5020a")
        self.assertEqual(snapshot["firmware"], "9")
        self.assertTrue(snapshot["supported"])


class ModelCatalogAndApiTests(unittest.TestCase):
    def test_catalog_lists_nearest_models_and_shared_entities(self) -> None:
        data = catalog()
        self.assertEqual([item["id"] for item in data["models"]], list(SUPPORTED))
        self.assertEqual(data["product_name"], PRODUCT_NAME)
        self.assertTrue(data["switches"])
        self.assertTrue(data["sensors"])

    def test_status_and_catalog_endpoints_report_nearest_model(self) -> None:
        store = StateStore()
        store.mark_online("device_1", "1")
        store.set_identity(model="r2469x", firmware="4.3.9_1636")
        protocol = DreameProtocol(store, lambda *_args: None)
        port = free_port()
        api = ApiServer("127.0.0.1", port, store, protocol)
        api.start()
        try:
            with urlopen(f"http://127.0.0.1:{port}/status", timeout=3) as response:
                status = json.loads(response.read().decode())
            with urlopen(f"http://127.0.0.1:{port}/catalog", timeout=3) as response:
                data = json.loads(response.read().decode())
        finally:
            api.stop()
        self.assertEqual(status["model"], "dreame.vacuum.r2469x")
        self.assertEqual(status["product_name"], PRODUCT_NAME)
        self.assertTrue(status["supported"])
        self.assertIn("dreame.vacuum.r5020a", [item["id"] for item in data["models"]])


class ModelSetupTests(unittest.TestCase):
    def test_setup_status_and_page_show_the_connected_model(self) -> None:
        store = StateStore()
        store.mark_online("device_1", "1")
        store.set_identity(model="r5020a")
        store.update_properties([{"siid": 3, "piid": 1, "value": 80, "code": 0}])
        status = build_setup_status(
            {
                "advertise_host": "127.0.0.1",
                "mqtt_port": free_port(),
                "api_port": free_port(),
                "upload_port": free_port(),
                "dns_enabled": False,
            },
            store,
            None,
        )
        self.assertEqual(status["robot"]["model"], "dreame.vacuum.r5020a")
        self.assertEqual(status["robot"]["product_name"], PRODUCT_NAME)
        self.assertTrue(status["robot"]["supported"])
        page = (ROOT / "cloudless_bots" / "setup_page.html").read_text(encoding="utf-8")
        self.assertIn("robot.product_name", page)
        self.assertIn("untested model", page)

    def test_setup_marks_unknown_models_untested(self) -> None:
        store = StateStore()
        store.mark_online("device_1", "1")
        store.set_identity(model="r2228d")
        status = build_setup_status(
            {
                "advertise_host": "127.0.0.1",
                "mqtt_port": free_port(),
                "api_port": free_port(),
                "upload_port": free_port(),
                "dns_enabled": False,
            },
            store,
            None,
        )
        self.assertEqual(status["robot"]["model"], "dreame.vacuum.r2228d")
        self.assertFalse(status["robot"]["supported"])


class ModelHomeAssistantTests(unittest.TestCase):
    def test_device_info_uses_product_name_for_nearest_models(self) -> None:
        hass = FakeHass()
        api = FakeApi()
        api.status_payload["model"] = "dreame.vacuum.r2469x"
        api.status_payload["product_name"] = PRODUCT_NAME
        api.status_payload["supported"] = True
        coordinator = CloudlessBotsCoordinator(hass, api)
        coordinator.data = api.status()
        vacuum = CloudlessBotsVacuum(coordinator)
        self.assertEqual(vacuum.device_info["model"], PRODUCT_NAME)
        self.assertEqual(vacuum.extra_state_attributes["model"], "dreame.vacuum.r2469x")

        coordinator.data["product_name"] = None
        coordinator.data["model"] = "dreame.vacuum.r5020a"
        self.assertEqual(CloudlessBotsEntity(coordinator, "x", "X").device_info["model"], "dreame.vacuum.r5020a")

        coordinator.data["model"] = None
        self.assertEqual(CloudlessBotsEntity(coordinator, "x", "X").device_info["model"], PRODUCT_NAME)


class ModelDocsTests(unittest.TestCase):
    def test_readme_and_app_docs_list_nearest_models(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        docs = (ROOT / "cloudless_bots_app" / "DOCS.md").read_text(encoding="utf-8")
        before = readme.split("## Before you start", 1)[1].split("## ", 1)[0]
        self.assertNotIn("dreame.vacuum.", before)
        self.assertNotIn("L10s Ultra Gen 2", before)
        self.assertIn("## Supported models", readme)
        self.assertLess(readme.index("## Before you start"), readme.index("## Supported models"))
        self.assertLess(readme.index("## Supported models"), readme.index("## What you can do"))
        supported = readme.split("## Supported models", 1)[1].split("## ", 1)[0]
        for model in SUPPORTED:
            self.assertIn(model, supported)
            self.assertIn(model, docs)
        self.assertIn("L10s Ultra Gen 2", supported)
        self.assertIn("L10s Ultra Gen 2", docs)
        self.assertNotIn("model `dreame.vacuum.r2469a`", readme)


if __name__ == "__main__":
    unittest.main()
