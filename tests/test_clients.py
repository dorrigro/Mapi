from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mapi.config import load
from mapi.home import OFFLINE, needs_home
from mapi.server import DEVICE_KINDS, DeviceStore, Hub, MapiServer, normalize_device


class DeviceKindTests(unittest.TestCase):
    def test_known_kinds(self):
        self.assertEqual(DEVICE_KINDS, ("pc", "phone", "watch"))
        self.assertEqual(normalize_device("WATCH"), "watch")
        self.assertEqual(normalize_device("tablet"), "phone")


class DeviceStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "devices.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_stores_kind_and_survives_reload(self):
        store = DeviceStore(self.path)
        store.add("tok-a", "watch")
        self.assertEqual(store.valid("tok-a"), "watch")
        self.assertIsNone(store.valid("nope"))
        again = DeviceStore(self.path)
        self.assertEqual(again.valid("tok-a"), "watch")
        self.assertEqual(again.counts()["watch"], 1)

    def test_migrates_old_hash_list(self):
        import hashlib
        import json

        digest = hashlib.sha256(b"old").hexdigest()
        self.path.write_text(json.dumps({"tokens": [digest]}), encoding="utf-8")
        store = DeviceStore(self.path)
        self.assertEqual(store.valid("old"), "phone")


class HomeToolsTests(unittest.TestCase):
    def test_windows_tools_need_the_house_pc(self):
        self.assertTrue(needs_home("lock_screen"))
        self.assertTrue(needs_home("whatsapp_send"))
        self.assertTrue(needs_home("camera", {"source": "pc"}))
        self.assertFalse(needs_home("camera", {"source": "phone"}))
        self.assertFalse(needs_home("calc"))


class LanServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = load()
        self.cfg.memory_path = Path(self.tmp.name) / "mapi.db"
        self.cfg.audit_path = Path(self.tmp.name) / "audit.jsonl"
        self.cfg.server = {**self.cfg.server, "allow_public": False}

    def tearDown(self):
        self.tmp.cleanup()

    def test_public_ip_is_blocked(self):
        lan = MapiServer(self.cfg, Hub())
        self.assertFalse(lan._client_allowed("8.8.8.8"))
        self.assertTrue(lan._client_allowed("192.168.0.10"))
        self.assertTrue(lan._client_allowed("127.0.0.1"))

    def test_health_lists_three_clients(self):
        try:
            from fastapi.testclient import TestClient
        except ImportError:
            self.skipTest("fastapi ausente")
        server = MapiServer(self.cfg, Hub())
        client = TestClient(server.app)
        health = client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        body = health.json()
        self.assertEqual(body["brain"], "pc")
        self.assertEqual(body["clients"]["pc"], 0)
        self.assertEqual(body["clients"]["phone"], 0)
        self.assertEqual(body["clients"]["watch"], 0)

    def test_pages_exist(self):
        try:
            from fastapi.testclient import TestClient
        except ImportError:
            self.skipTest("fastapi ausente")
        server = MapiServer(self.cfg, Hub())
        client = TestClient(server.app)
        self.assertEqual(client.get("/").status_code, 200)
        self.assertEqual(client.get("/pc").status_code, 200)
        watch = client.get("/watch")
        self.assertEqual(watch.status_code, 200)
        self.assertIn(b"data-device=\"watch\"", watch.content)

    def test_watch_user_agent_gets_watch_page(self):
        try:
            from fastapi.testclient import TestClient
        except ImportError:
            self.skipTest("fastapi ausente")
        server = MapiServer(self.cfg, Hub())
        client = TestClient(server.app)
        page = client.get("/", headers={"User-Agent": "Mozilla/5.0 (Linux; Android) Wear OS"})
        self.assertIn(b"data-device=\"watch\"", page.content)

    def test_chat_requires_pairing_token(self):
        try:
            from fastapi.testclient import TestClient
        except ImportError:
            self.skipTest("fastapi ausente")
        server = MapiServer(self.cfg, Hub())

        class FakeAgent:
            def run(self, text):
                return f"eco:{text}"

        server.agent = FakeAgent()
        client = TestClient(server.app)
        denied = client.post("/api/chat", json={"message": "oi"})
        self.assertEqual(denied.status_code, 401)
        paired = client.post("/api/pair", json={"code": server.pair_code, "device": "phone"})
        self.assertEqual(paired.status_code, 200)
        self.assertEqual(paired.json()["device"], "phone")
        token = paired.json()["token"]
        ok = client.post(
            "/api/chat",
            json={"message": "oi"},
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["answer"], "eco:oi")

    def test_loopback_pairs_pc_without_code(self):
        try:
            from fastapi.testclient import TestClient
        except ImportError:
            self.skipTest("fastapi ausente")
        server = MapiServer(self.cfg, Hub())
        client = TestClient(server.app)
        with mock.patch("mapi.server._loopback", return_value=True):
            paired = client.post("/api/pair", json={"device": "pc", "code": ""})
        self.assertEqual(paired.status_code, 200)
        self.assertEqual(paired.json()["device"], "pc")


class HomeDispatchTests(unittest.TestCase):
    def test_offline_pc_message_is_honest(self):
        self.assertIn("PC", OFFLINE)
