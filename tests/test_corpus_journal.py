from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mapi.lm.corpus import Stats, _journal_dialogues, journal_turns, plain  # noqa: E402

DIARY = """# Diário — 18/11/2026

## 10:00:00 — você

quanto é 2+2?

## 10:00:00 — ferramenta · `calc`

**status:** ok · **tempo:** 0.00s

argumentos:
```json
{
  "expression": "2+2"
}
```

## 10:00:00 — infinite

2+2 = 4

## 10:01:00 — você

oi

## 10:01:00 — infinite

Boa noite! Em que posso ajudar?

## 10:02:00 — você

apague o arquivo x

## 10:02:00 — ferramenta · `delete_file`

**status:** bloqueado · **tempo:** 0.00s

## 10:02:00 — infinite

⛔ bloqueado pela política

## 10:03:00 — você

faz algo impossível

## 10:03:00 — infinite

Erro: não sei fazer isso
"""


class JournalCorpusTests(unittest.TestCase):
    def test_pairs_keep_successful_calls_and_plain_answers_only(self):
        pairs = journal_turns(DIARY)
        self.assertEqual(pairs, [
            ("quanto é 2+2?", "call", ("calc", {"expression": "2+2"})),
            ("oi", "assistant", "Boa noite! Em que posso ajudar?"),
        ])

    def test_dialogues_carry_the_previous_turn_as_untrained_context(self):
        folder = Path(tempfile.mkdtemp())
        (folder / "2026-11-18.md").write_text(DIARY, encoding="utf-8")
        stats = Stats()
        docs = _journal_dialogues(SimpleNamespace(journal_dir=folder), stats)
        self.assertEqual(stats.journal_dialogues, 2)
        second = docs[1]
        self.assertIn("quanto é 2+2?", plain(second))
        trained = "".join(text for text, train in second.pieces if train)
        self.assertIn("Boa noite!", trained)
        self.assertNotIn("calc", trained)


if __name__ == "__main__":
    unittest.main()
