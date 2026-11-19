"""O Infinite sem internet: detecção, respostas guardadas e ferramentas locais."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mapi import offline  # noqa: E402
from mapi.audit import AuditLog  # noqa: E402
from mapi.config import load  # noqa: E402
from mapi.memory import Memory  # noqa: E402
from mapi.permissions import Broker, Policy  # noqa: E402
from mapi.tools import ToolError, build_registry  # noqa: E402


class Approver:
    def __init__(self):
        self.asked = []

    def ask(self, tool, args, level):
        self.asked.append(tool)
        return True


class NoEngine:
    def available(self):
        return False


def _cfg(**network):
    return SimpleNamespace(raw={"network": network})


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        offline.reset()
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        os.environ.pop("INFINITE_NETWORK", None)

    def tearDown(self):
        self.env.stop()
        offline.reset()

    def test_mode_can_be_forced_by_config_or_environment(self):
        with mock.patch("mapi.offline._probe") as probe:
            self.assertFalse(offline.is_online(_cfg(mode="offline")))
            self.assertTrue(offline.is_online(_cfg(mode="online")))
            os.environ["INFINITE_NETWORK"] = "offline"
            self.assertFalse(offline.is_online(_cfg(mode="online")))
        probe.assert_not_called()

    def test_auto_mode_probes_once_and_remembers(self):
        with mock.patch("mapi.offline._probe", return_value=False) as probe:
            self.assertFalse(offline.is_online(_cfg()))
            self.assertFalse(offline.is_online(_cfg()))
            self.assertEqual(probe.call_count, 1)
            self.assertFalse(offline.peek(_cfg()))
        with mock.patch("mapi.offline._probe", return_value=True):
            self.assertTrue(offline.is_online(_cfg(), force=True))

    def test_probe_is_offline_when_every_address_fails(self):
        with mock.patch("socket.create_connection", side_effect=OSError("sem rota")) as connect:
            self.assertFalse(offline._probe())
        self.assertEqual(connect.call_count, len(offline.PROBES))

    def test_offline_puts_model_libraries_in_offline_mode(self):
        with mock.patch.dict(os.environ, {"INFINITE_NETWORK": "offline"}):
            os.environ.pop("HF_HUB_OFFLINE", None)
            self.assertFalse(offline.apply_environment(_cfg()))
            self.assertEqual(os.environ["HF_HUB_OFFLINE"], "1")

    def test_which_tools_need_the_network(self):
        self.assertTrue(offline.needs_network("web_search"))
        self.assertTrue(offline.needs_network("live_search", {"query": "placar do jogo"}))
        self.assertFalse(offline.needs_network("live_search", {"query": "x", "target": "files"}))
        for local in ("calc", "memory_search", "fs_read", "reminder_create", "home_set", "ui_click", "delegate"):
            self.assertFalse(offline.needs_network(local), local)


class WebCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = offline.WebCache(Path(self.tmp.name) / "offline.db", limit=10)

    def tearDown(self):
        self.cache.close()
        self.tmp.cleanup()

    def test_same_question_comes_back_with_its_date(self):
        when = datetime(2026, 11, 14, 9, 30)
        self.assertTrue(self.cache.put("web_search", {"query": "Preço do Dólar hoje?"}, "R$ 5,67", when))
        found = self.cache.get("web_search", {"query": "preco do dolar hoje"})
        self.assertEqual((found["result"], found["match"]), ("R$ 5,67", "igual"))
        self.assertEqual(found["ts"], "2026-11-14T09:30:00")
        self.assertEqual(self.cache.get("live_search", {"query": "preço do dólar hoje"})["result"], "R$ 5,67")

    def test_similar_question_is_marked_as_similar(self):
        self.cache.put("web_search", {"query": "preço do dólar hoje"}, "R$ 5,67")
        found = self.cache.get("web_search", {"query": "preço dólar hoje"})
        self.assertEqual(found["match"], "parecida")
        self.assertIsNone(self.cache.get("web_search", {"query": "receita de bolo de cenoura"}))
        self.assertIsNone(self.cache.get("wiki", {"query": "preço do dólar hoje"}))

    def test_only_lookups_are_kept_and_old_ones_leave(self):
        self.assertFalse(self.cache.put("send_email", {"to": "a@b.c"}, "enviado"))
        self.assertFalse(self.cache.put("web_search", {"query": ""}, "x"))
        for number in range(14):
            self.cache.put("wiki", {"query": f"tema {number}"}, "texto", datetime(2026, 1, 1, 0, number))
        self.assertEqual(self.cache.count(), 10)
        self.assertIsNone(self.cache.get("wiki", {"query": "tema 0"}))
        self.assertIsNotNone(self.cache.get("wiki", {"query": "tema 13"}))


class AgentOfflineTests(unittest.TestCase):
    def setUp(self):
        from mapi.agent import Agent
        from mapi.llm import Brain

        offline.reset()
        self.cfg = load()
        self.cfg.identity = {**self.cfg.identity, "humor": 0}
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.audit = AuditLog(base / "audit.jsonl")
        self.memory = Memory(base / "mapi.db")
        self.approver = Approver()
        registry = build_registry(self.cfg)
        brain = Brain(self.cfg, tools=registry.names(), engine=NoEngine())
        broker = Broker(Policy(self.cfg.policy), self.audit, self.approver)
        self.agent = Agent(self.cfg, brain, registry, broker, self.memory, self.audit)

    def tearDown(self):
        cache = offline.WebCache.for_config(self.cfg, self.agent.offline_dir)
        if cache is not None:
            cache.close()
        self.memory.close()
        self.tmp.cleanup()
        offline.reset()

    def _offline(self):
        return mock.patch.dict(os.environ, {"INFINITE_NETWORK": "offline"})

    def _online(self):
        return mock.patch.dict(os.environ, {"INFINITE_NETWORK": "online"})

    def test_local_tools_work_without_internet(self):
        with self._offline():
            self.assertIn("= 4", self.agent.run("quanto é 2+2?"))
            self.assertIn("Anotado", self.agent.run("lembre que eu torço pelo Coritiba"))
            self.assertIn("Coritiba", self.agent.run("o que você lembra sobre Coritiba"))

    def test_search_without_internet_says_so_and_does_not_invent(self):
        with self._offline(), mock.patch("mapi.tools._run_web_lookup") as lookup:
            answer = self.agent.run("pesquise xyzzy plugh")
        lookup.assert_not_called()
        self.assertIn("Sem internet agora", answer)
        self.assertIn("não vou inventar", answer)

    def test_search_without_internet_uses_what_is_stored(self):
        self.memory.add_fact("O Coritiba foi fundado em 1909")
        with self._offline():
            answer = self.agent.run("pesquise fundação do Coritiba")
        self.assertIn("Não pesquisei", answer)
        self.assertIn("1909", answer)

    def test_answer_found_online_is_repeated_offline_with_date(self):
        web = [{"title": "Banco Central", "url": "https://bc.example/dolar", "snippet": "dólar a 5,67"}]
        with self._online(), mock.patch("mapi.tools._run_web_lookup", return_value=web), \
                mock.patch("mapi.tools._page_text", return_value=""):
            first = self.agent.run("pesquise cotação do dólar")
        self.assertIn("Banco Central", first)
        with self._offline(), mock.patch("mapi.tools._run_web_lookup") as lookup:
            again = self.agent.run("pesquise cotação do dólar")
        lookup.assert_not_called()
        self.assertIn("Sem internet agora", again)
        self.assertIn("resposta que guardei em", again)
        self.assertIn("pode estar desatualizada", again)
        self.assertIn("Banco Central", again)

    def test_failed_lookup_falls_back_to_the_stored_answer(self):
        cache = offline.WebCache.for_config(self.cfg, self.agent.offline_dir)
        cache.put("web_search", {"query": "cotação do dólar"}, "[1] Banco Central: 5,67")
        with self._online(), mock.patch("mapi.tools.web_search", side_effect=ToolError("busca falhou [unavailable]")):
            self.agent.registry._tools["web_search"].handler = lambda args, ctx: (_ for _ in ()).throw(
                ToolError("busca falhou [unavailable]")
            )
            answer = self.agent.run("pesquise cotação do dólar")
        self.assertIn("A consulta falhou agora", answer)
        self.assertIn("Banco Central: 5,67", answer)

    def test_network_tool_offline_never_asks_for_approval(self):
        with self._offline():
            answer = self.agent.run("baixe o arquivo https://example.com/a.zip")
        self.assertIn("Sem internet agora", answer)
        self.assertEqual(self.approver.asked, [])


class OtherFixesTests(unittest.TestCase):
    def test_spoken_operations_are_arithmetic(self):
        from mapi.nlu import NLU

        nlu = NLU({"name": "Infinite"})
        for phrase, expected in (
            ("divida 100 por 4", "(100)/(4)"),
            ("multiplique 3 por 7", "(3)*(7)"),
            ("some 2 com 5", "(2)+(5)"),
            ("subtraia 3 de 10", "(10)-(3)"),
        ):
            found = nlu.parse(phrase)
            self.assertEqual((found.intent, found.args.get("expression")), ("calc", expected), phrase)
        self.assertEqual(nlu.parse("divida em tarefas: quanto é 1+1; quanto é 2+2").intent, "delegate")

    def test_readiness_lists_what_works_offline(self):
        cfg = load()
        items = {name: ready for name, ready, _detail in offline.readiness(cfg)}
        self.assertTrue(items["entendimento (padrões + classificador)"])
        self.assertIn("ouvir (Whisper)", items)
        self.assertEqual(offline.whisper_repo("small"), "Systran/faster-whisper-small")


if __name__ == "__main__":
    unittest.main()
