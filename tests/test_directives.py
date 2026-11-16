import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mapi import directives  # noqa: E402
from mapi.config import load  # noqa: E402


class DirectivesTests(unittest.TestCase):
    def test_config_enables_the_three_rules(self):
        cfg = load()
        self.assertTrue(cfg.directives["no_lie"])
        self.assertTrue(cfg.directives["no_hallucination"])
        self.assertTrue(cfg.directives["code_needs_consent"])
        self.assertTrue(cfg.directives["personal_only"])
        self.assertTrue(cfg.identity.get("personal_only"))
        self.assertEqual(cfg.identity.get("user"), "Rodrigo")
        self.assertFalse(cfg.server.get("allow_public"))

    def test_pasted_code_does_not_need_a_second_consent(self):
        code = "print(1+1)"
        self.assertFalse(
            directives.needs_code_consent(
                "python_exec", {"code": code}, f"rode em python: {code}"
            )
        )

    def test_invented_code_needs_consent(self):
        self.assertTrue(
            directives.needs_code_consent(
                "python_exec",
                {"code": "import os\nos.system('echo x')"},
                "faz um script que mostra a pasta",
            )
        )

    def test_writing_a_note_is_not_code(self):
        self.assertFalse(
            directives.needs_code_consent(
                "fs_write",
                {"path": "lembrete.txt", "content": "comprar pão"},
                "anota comprar pão",
            )
        )

    def test_writing_a_script_the_user_did_not_paste_needs_consent(self):
        self.assertTrue(
            directives.needs_code_consent(
                "fs_write",
                {"path": "soma.py", "content": "print(1+2)"},
                "cria um python que soma 1 e 2",
            )
        )

    def test_consent_and_refusal_phrases(self):
        self.assertTrue(directives.is_consent("pode"))
        self.assertTrue(directives.is_consent("autorizo"))
        self.assertTrue(directives.is_consent("Sim, pode criar"))
        self.assertTrue(directives.is_refusal("cancela"))
        self.assertTrue(directives.is_refusal("não"))
        self.assertFalse(directives.is_consent("pode abrir o chrome"))

    def test_proposal_explains_purpose(self):
        text = directives.proposal(
            "python_exec",
            {"code": "print(42)"},
            "executar um código Python novo, a pedido: faz um script que imprime 42",
        )
        self.assertIn("Para que seria", text)
        self.assertIn("print(42)", text)
        self.assertIn("pode", text.lower())
