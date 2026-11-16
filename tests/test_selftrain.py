from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mapi.selftrain import MAX_CYCLES, curriculum, is_wiki_url, iter_curriculum  # noqa: E402


class CurriculumTests(unittest.TestCase):
    def test_one_thousand_cycles_cover_requested_axes(self):
        plan = curriculum(1000)
        self.assertEqual(len(plan), 1000)
        blob = " ".join(item["domain"] + " " + item["query"] for item in plan)
        for axis in (
            "matematica",
            "probabilidade",
            "engenharia_civil",
            "engenharia_mecanica",
            "arquitetura",
            "programacao",
            "linguas",
            "atendimento",
            "compras",
            "biologia",
            "medicina",
        ):
            self.assertIn(axis, blob)

    def test_hundred_thousand_cycles_are_accepted(self):
        self.assertEqual(MAX_CYCLES, 100_000)
        self.assertEqual(sum(1 for _ in iter_curriculum(100_000)), 100_000)

    def test_wikipedia_is_rejected(self):
        self.assertTrue(is_wiki_url("https://pt.wikipedia.org/wiki/Brasil"))
        self.assertTrue(is_wiki_url("https://en.wikipedia.org/wiki/Bayes%27_theorem"))
        self.assertTrue(is_wiki_url("https://commons.wikimedia.org/wiki/File:x.png"))
        self.assertFalse(is_wiki_url("https://arxiv.org/abs/1234.5678"))
        self.assertFalse(is_wiki_url("https://pubmed.ncbi.nlm.nih.gov/123/"))
        self.assertFalse(is_wiki_url("https://nvlpubs.nist.gov/nistpubs/"))


if __name__ == "__main__":
    unittest.main()
