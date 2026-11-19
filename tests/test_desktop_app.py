from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mapi.desktop_app.core.runtime import Runtime
from mapi.desktop_app.widgets.sidebar import PAGES


class DesktopRuntimeTest(unittest.TestCase):
    def test_snapshot_without_backend_is_complete(self):
        rt = Runtime()
        snap = rt.snapshot()
        self.assertFalse(snap["ready"])
        self.assertEqual(snap["nlu"], 0)
        self.assertIn("pc", snap["online"])
        self.assertIn("phone", snap["urls"])
        self.assertEqual(snap["pair_code"], "")

    def test_sidebar_covers_the_real_app(self):
        keys = [key for key, _title, _hint in PAGES]
        self.assertEqual(keys, ["home", "chat", "search", "devices", "house", "memory", "settings", "status"])


class DesktopUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_panel_has_every_sidebar_page_with_content(self):
        from mapi.desktop_app.main import InfinitePanel

        window = InfinitePanel()
        # Toda página da barra lateral precisa abrir de verdade no painel.
        self.assertEqual(window.order, [key for key, _title, _hint in PAGES])
        self.assertEqual(window.stack.count(), len(PAGES))
        self.assertGreater(window.width(), 0)
        home = window.views["home"]
        self.assertTrue(home.brain.value.text())
        chat = window.views["chat"]
        self.assertGreaterEqual(chat.feed.count(), 2)
        search = window.views["search"]
        self.assertTrue(search.panel.query.placeholderText())
        window.close()


if __name__ == "__main__":
    unittest.main()
