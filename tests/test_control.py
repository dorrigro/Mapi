from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mapi.config import dump_toml, load, parse_value, set_path
from mapi.control import config_get, config_set, internet_status, keep_online, pip_install
from mapi.tools import ToolContext, build_registry


class TomlHelpersTests(unittest.TestCase):
    def test_parse_and_set_path(self):
        tree = {}
        set_path(tree, "voice.tts_pitch", parse_value("-4"))
        self.assertEqual(tree["voice"]["tts_pitch"], -4)
        text = dump_toml(tree)
        self.assertIn("[voice]", text)
        self.assertIn("tts_pitch = -4", text)


class ControlToolsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        shutil.copytree(Path(__file__).resolve().parents[1] / "config", self.root / "config")
        self.cfg = load(self.root)
        self.ctx = ToolContext(self.cfg, None)

    def tearDown(self):
        self.tmp.cleanup()

    def test_config_roundtrip_does_not_edit_source_toml(self):
        original = (self.root / "config" / "mapi.toml").read_text(encoding="utf-8")
        out = config_set({"key": "voice.tts_pitch", "value": "-5"}, self.ctx)
        self.assertIn("tts_pitch", out)
        self.assertEqual(self.cfg.voice.get("tts_pitch"), -5)
        self.assertEqual((self.root / "config" / "mapi.toml").read_text(encoding="utf-8"), original)
        overlay = self.cfg.data_dir / "config.local.toml"
        self.assertTrue(overlay.is_file())
        shown = config_get({"key": "voice.tts_pitch"}, self.ctx)
        self.assertIn("-5", shown)

    def test_personal_only_stays_on(self):
        with self.assertRaises(Exception):
            config_set({"key": "identity.personal_only", "value": "false"}, self.ctx)

    def test_pip_rejects_url(self):
        with self.assertRaises(Exception):
            pip_install({"package": "git+https://evil.example/x.git"}, self.ctx)

    def test_internet_status_reports_offline_when_probes_fail(self):
        import httpx

        with mock.patch("mapi.control.httpx.get", side_effect=httpx.ConnectError("down")):
            text = internet_status({}, self.ctx)
        self.assertIn("offline", text.lower())

    def test_keep_online_without_agent_explains_how(self):
        text = keep_online({}, self.ctx)
        self.assertIn("infinite --serve", text)

    def test_tools_are_registered(self):
        names = set(build_registry(load()).names())
        for name in ("config_get", "config_set", "internet_status", "keep_online", "pip_install", "install_app"):
            self.assertIn(name, names)
