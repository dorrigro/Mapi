from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mapi.memory import Memory
from mapi.retrieve import gather, render


class RetrieveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.memory = Memory(Path(self.tmp.name) / "mapi.db")

    def tearDown(self):
        self.memory.close()
        self.tmp.cleanup()

    def test_finds_fact_by_significant_word_not_the_whole_phrase(self):
        self.memory.add_fact("Rodrigo torce pelo Coritiba")
        hits = gather("xyzzy plugh Coritiba", self.memory, Path(self.tmp.name))
        self.assertTrue(hits)
        self.assertIn("Coritiba", hits[0][1])
        self.assertIn("Não inventei", render(hits))

    def test_empty_query_returns_nothing(self):
        self.memory.add_fact("algo")
        self.assertEqual(gather("  ", self.memory), [])

    def test_finds_past_turn(self):
        self.memory.add_turn("user", "O Brasileirão começa em abril")
        hits = gather("xyzzy Brasileirão", self.memory, Path(self.tmp.name))
        self.assertTrue(any(source == "conversa" and "Brasileirão" in text for source, text in hits))
