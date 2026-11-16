"""Testes do freio, da auditoria, da memória e das ferramentas puras.

Rode com: python -m unittest discover -s tests -v
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mapi import integrations, media, security, smarthome  # noqa: E402
from mapi.audit import AuditLog  # noqa: E402
from mapi.config import load  # noqa: E402
from mapi.journal import DailyJournal, NullJournal  # noqa: E402
from mapi.memory import Memory  # noqa: E402
from mapi.permissions import Broker, Denied, Policy  # noqa: E402
from mapi.tools import ToolContext, ToolError, build_registry, calc  # noqa: E402


class DenyAll:
    def ask(self, tool, args, level):
        return False


class AllowAll:
    def ask(self, tool, args, level):
        return True


class PolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = load()
        cls.policy = Policy(cls.cfg.policy)

    def test_shell_allowlist_accepts_git_status(self):
        result = self.policy.evaluate("shell", {"command": "git status"})
        self.assertTrue(result.allowed)
        self.assertEqual(result.level, 2)

    def test_shell_blocks_chained_command(self):
        result = self.policy.evaluate("shell", {"command": "git status; rm -rf /"})
        self.assertFalse(result.allowed)

    def test_shell_blocks_outside_allowlist(self):
        result = self.policy.evaluate("shell", {"command": "curl http://exemplo.com"})
        self.assertFalse(result.allowed)

    def test_shell_blocks_denied_pattern(self):
        result = self.policy.evaluate("shell", {"command": "format C:"})
        self.assertFalse(result.allowed)

    def test_fs_read_blocks_ssh(self):
        result = self.policy.evaluate("fs_read", {"path": "~/.ssh/id_rsa"})
        self.assertFalse(result.allowed)

    def test_fs_write_blocks_windows(self):
        result = self.policy.evaluate(
            "fs_write", {"path": "C:/Windows/System32/teste.dll", "content": "x"}
        )
        self.assertFalse(result.allowed)

    def test_fs_write_allows_project(self):
        result = self.policy.evaluate(
            "fs_write", {"path": str(Path.cwd() / "nota.txt"), "content": "x"}
        )
        self.assertTrue(result.allowed)

    def test_unknown_tool_is_denied(self):
        result = self.policy.evaluate("rm_rf_everything", {})
        self.assertFalse(result.allowed)

    def test_web_search_is_auto(self):
        result = self.policy.evaluate("web_search", {"query": "clima"})
        self.assertTrue(result.allowed)
        self.assertEqual(result.level, 0)

    def test_conversation_search_is_auto(self):
        for tool in (
            "conversation_search",
            "recent_chats",
            "tool_search",
            "fs_glob",
            "fs_grep",
            "code_explore",
            "file_search",
            "find_in_page",
            "url_context",
            "maps_search",
            "image_search",
            "video_search",
            "element_search",
            "element_save",
            "motion_search",
            "voice_search",
            "avatar_search",
            "avatar_save",
            "template_search",
            "template_save",
            "audio_search",
            "live_search",
            "live_search_status",
        ):
            result = self.policy.evaluate(tool, {"query": "projeto"})
            self.assertTrue(result.allowed, tool)
            self.assertEqual(result.level, 0, tool)

    def test_integration_and_home_levels(self):
        cases = {
            "scan_file": 0,
            "detect_integrations": 0,
            "media_search": 0,
            "home_list": 0,
            "open_app": 1,
            "send_email": 2,
            "home_set": 2,
            "whatsapp_send": 2,
            "home_secure": 3,
        }
        for tool, level in cases.items():
            with self.subTest(tool=tool):
                result = self.policy.evaluate(tool, {"path": "x", "entity_id": "light.x"})
                self.assertTrue(result.allowed)
                self.assertEqual(result.level, level)


class BrokerTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load()
        self.tmp = tempfile.TemporaryDirectory()
        self.audit = AuditLog(Path(self.tmp.name) / "audit.jsonl")
        self.policy = Policy(self.cfg.policy)

    def tearDown(self):
        self.tmp.cleanup()

    def test_auto_tool_does_not_ask(self):
        broker = Broker(self.policy, self.audit, DenyAll())
        broker.authorize("web_search", {"query": "x"})  # não deve levantar

    def test_user_refusal_raises(self):
        broker = Broker(self.policy, self.audit, DenyAll())
        with self.assertRaises(Denied):
            broker.authorize("shell", {"command": "git status"})

    def test_policy_denial_never_reaches_approver(self):
        broker = Broker(self.policy, self.audit, AllowAll())
        with self.assertRaises(Denied):
            broker.authorize("shell", {"command": "curl http://x"})

    def test_audit_chain_valid_and_tamper_detected(self):
        broker = Broker(self.policy, self.audit, AllowAll())
        broker.authorize("calc", {"expression": "1+1"})
        broker.authorize("shell", {"command": "git status"})
        ok, total, _ = AuditLog.verify(self.audit.path)
        self.assertTrue(ok)
        self.assertEqual(total, 2)

        lines = self.audit.path.read_text(encoding="utf-8").splitlines()
        lines[0] = lines[0].replace("calc", "hack")
        self.audit.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        ok, _, message = AuditLog.verify(self.audit.path)
        self.assertFalse(ok)
        self.assertIn("adulterada", message)


class CalcTests(unittest.TestCase):
    def test_math(self):
        ctx = ToolContext(load(), None)
        self.assertIn("3.14159", calc({"expression": "pi"}, ctx))

    def test_blocks_code_execution(self):
        ctx = ToolContext(load(), None)
        with self.assertRaises(Exception):
            calc({"expression": "__import__('os').system('echo x')"}, ctx)


class MemoryTests(unittest.TestCase):
    def test_save_and_search(self):
        with tempfile.TemporaryDirectory() as tmp:
            memory = Memory(Path(tmp) / "mapi.db")
            memory.add_fact("Rodrigo prefere respostas curtas", "preferencia")
            memory.add_fact("O projeto Infinite usa Python", "projeto")
            results = memory.search("prefere")
            self.assertTrue(any("curtas" in item for item in results))
            self.assertIn("Infinite", memory.context())
            memory.close()


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.ctx = ToolContext(load(), None)

    def test_detect_lists_apps_without_external_ai_servers(self):
        data = integrations.detect(force=True)
        self.assertIn("chrome", data["apps"])
        self.assertIn("cursor", data["apps"])
        self.assertNotIn("ollama", data["apps"])
        self.assertNotIn("lmstudio", data["apps"])
        self.assertNotIn("local_ai", data)

    def test_ask_local_ai_is_gone(self):
        names = {tool.name for tool in integrations.build_integration_tools()}
        self.assertNotIn("ask_local_ai", names)
        self.assertNotIn("ask_local_ai", self.ctx.config.policy.get("tools", {}))

    def test_open_unknown_app_is_denied(self):
        with self.assertRaises(ToolError):
            integrations.open_app({"app": "nao-existe"}, self.ctx)

    def test_whatsapp_prepares_message_without_sending(self):
        with mock.patch.object(integrations.os, "startfile", create=True) as startfile:
            output = integrations.whatsapp_send(
                {"phone": "5511999999999", "text": "oi, tudo bem?"}, self.ctx
            )
        uri = startfile.call_args[0][0]
        self.assertIn("whatsapp://send", uri)
        self.assertIn("phone=5511999999999", uri)
        self.assertIn("Confirme o envio", output)

    def test_invalid_email_is_rejected_before_network(self):
        with self.assertRaises(ToolError):
            integrations.send_email(
                {"to": "sem-arroba", "subject": "oi", "body": "teste"}, self.ctx
            )

    def test_editor_recent_never_crashes(self):
        self.assertIsInstance(integrations.editor_recent({"limit": 5}, self.ctx), str)


class MediaTests(unittest.TestCase):
    def setUp(self):
        self.ctx = ToolContext(load(), None)

    def test_where_to_watch_offers_legal_free_sources(self):
        output = media.where_to_watch({"title": "Matrix"}, self.ctx)
        self.assertIn("archive.org", output)
        self.assertIn("Netflix", output)
        self.assertIn("piratas", output)

    def test_media_search_merges_public_sources(self):
        def fake_get(url, params=None, timeout=25):
            if "tvmaze" in url:
                return [
                    {
                        "show": {
                            "name": "Série X",
                            "premiered": "2020-01-01",
                            "genres": ["Drama"],
                            "rating": {"average": 8},
                            "summary": "<p>boa</p>",
                            "url": "https://tvmaze/x",
                        }
                    }
                ]
            if "jikan" in url:
                return {
                    "data": [
                        {
                            "title": "Anime Y",
                            "aired": {"prop": {"from": {"year": 2021}}},
                            "type": "TV",
                            "episodes": 12,
                            "score": 8.5,
                            "synopsis": "boa",
                            "url": "https://mal/y",
                        }
                    ]
                }
            if "wikipedia" in url:
                if (params or {}).get("list") == "search":
                    return {"query": {"search": [{"title": "Filme Z"}]}}
                return {"query": {"pages": [{"title": "Filme Z", "extract": "sinopse"}]}}
            if "archive.org" in url:
                return {
                    "response": {"docs": [{"identifier": "abc", "title": "Clássico", "year": "1950"}]}
                }
            return {}

        with mock.patch.object(media, "_get", side_effect=fake_get):
            output = media.media_search({"query": "x"}, self.ctx)
        self.assertIn("Série X", output)
        self.assertIn("Anime Y", output)
        self.assertIn("Filme Z", output)
        self.assertIn("grátis/legal", output)


class SmartHomeTests(unittest.TestCase):
    def setUp(self):
        self.ctx = ToolContext(load(), None)

    def test_service_mapping(self):
        self.assertEqual(smarthome._service_for("light", "on"), ("turn_on", {}))
        self.assertEqual(smarthome._service_for("media_player", "source"), ("select_source", {}))
        self.assertEqual(smarthome._service_for("cover", "open"), ("open_cover", {}))

    def test_locks_are_not_reachable_through_generic_tool(self):
        with self.assertRaises(ToolError):
            smarthome.home_set({"entity_id": "lock.porta", "action": "unlock"}, self.ctx)

    def test_secure_rejects_light(self):
        with self.assertRaises(ToolError):
            smarthome.home_secure({"entity_id": "light.sala", "action": "unlock"}, self.ctx)

    def test_discover_without_network(self):
        with (
            mock.patch.object(smarthome, "_ssdp", return_value=[]),
            mock.patch.object(smarthome, "_hue_bridges", return_value=[]),
        ):
            output = smarthome.home_discover({}, self.ctx)
        self.assertIn("SSDP", output)
        self.assertIn("Home Assistant", output)


class VoiceTests(unittest.TestCase):
    def test_wake_word_variants(self):
        from mapi.voice import _extract_command

        words = ["infinite", "infinit", "infiniti", "infinity"]
        self.assertEqual(_extract_command("Infinite, que horas são?", words), "que horas são?")
        self.assertEqual(_extract_command("ei infiniti abra o vscode", words), "abra o vscode")
        self.assertIsNone(_extract_command("mapi, tudo bem?", words))

    def test_wake_word_config(self):
        from mapi.voice import _wake_words

        self.assertIn("infinite", _wake_words(load()))


class JournalTests(unittest.TestCase):
    def test_writes_daily_file_with_redaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = DailyJournal(Path(tmp))
            journal.user("minha senha=abc123 e o token: xyz789")
            journal.assistant("entendido")
            journal.tool("shell", {"command": "git status"}, "ok", "working tree clean", 0.12)
            text = journal.path_for().read_text(encoding="utf-8")
            self.assertIn("você", text)
            self.assertIn("ferramenta", text)
            self.assertIn("working tree clean", text)
            self.assertNotIn("abc123", text)
            self.assertNotIn("xyz789", text)
            self.assertIn("3 eventos", journal.today_summary())

    def test_disabled_journal_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = DailyJournal(Path(tmp), enabled=False)
            journal.user("nada deve ser escrito")
            self.assertFalse(journal.path_for().exists())
            self.assertIn("desligado", NullJournal().today_summary())


class SecurityTests(unittest.TestCase):
    def test_pe_with_wrong_extension_is_suspicious(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "foto.jpg"
            path.write_bytes(b"MZ" + b"\x00" * 512)
            with mock.patch.object(security, "_defender_scan", return_value=("indisponível", "teste")):
                report = security.inspect_path(path)
            self.assertEqual(report["verdict"], "suspeito")
            self.assertTrue(any("PE" in flag for flag in report["flags"]))

    def test_double_extension_is_flagged(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nota.pdf.exe"
            path.write_bytes(b"MZ" + b"\x00" * 512)
            with mock.patch.object(security, "_defender_scan", return_value=("indisponível", "teste")):
                report = security.inspect_path(path)
            self.assertTrue(any("dupla" in flag for flag in report["flags"]))

    def test_clean_text_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "notas.txt"
            path.write_text("olá, tudo bem?", encoding="utf-8")
            with mock.patch.object(security, "_defender_scan", return_value=("limpo", "ok")):
                report = security.inspect_path(path)
            self.assertEqual(report["verdict"], "limpo")
            self.assertEqual(report["flags"], [])

    def test_quarantine_and_restore_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "suspeito.exe"
            path.write_bytes(b"MZ" + b"\x00" * 512)
            with mock.patch.object(security, "_defender_scan", return_value=("indisponível", "teste")):
                report = security.inspect_path(path)
                vault = security.Quarantine(root / "quarentena")
                record = vault.add(path, "teste", report)
                self.assertFalse(path.exists())
                self.assertTrue(Path(record["stored"]).exists())
                self.assertTrue((root / "quarentena" / "registry.json").exists())
                vault.restore(record["id"])
            self.assertTrue(path.exists())

    def test_mark_file_writes_sidecar(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "talvez.exe"
            path.write_bytes(b"MZ" + b"\x00" * 512)
            ctx = ToolContext(load(), None)
            with mock.patch.object(security, "_defender_scan", return_value=("indisponível", "teste")):
                output = security.mark_file({"path": str(path), "reason": "teste"}, ctx)
            sidecar = Path(str(path) + ".infinite-flag.json")
            self.assertTrue(sidecar.exists())
            self.assertIn("mantido e marcado", output)

    def test_security_tools_are_registered(self):
        names = set(build_registry(load()).names())
        for name in (
            "scan_file",
            "quarantine_file",
            "list_quarantine",
            "release_file",
            "mark_file",
            "download_file",
        ):
            self.assertIn(name, names)


class FakeEngine:
    """LLM própria roteirizada: devolve respostas prontas para testar o agente."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def available(self):
        return bool(self.replies)

    def reply(self, history, user):
        self.calls.append((history, user))
        return self.replies.pop(0)


class AgentLoopTests(unittest.TestCase):
    def setUp(self):
        from mapi.agent import Agent
        from mapi.llm import Brain

        self.Agent = Agent
        self.Brain = Brain
        self.cfg = load()
        self.cfg.identity = {**self.cfg.identity, "humor": 0}
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.audit = AuditLog(base / "audit.jsonl")
        self.memory = Memory(base / "mapi.db")
        self.broker = Broker(Policy(self.cfg.policy), self.audit, AllowAll())
        from mapi.tools import build_registry

        self.registry = build_registry(self.cfg)

    def tearDown(self):
        self.memory.close()
        self.tmp.cleanup()

    def _agent(self, *replies, journal=None):
        engine = FakeEngine(*replies)
        brain = self.Brain(self.cfg, tools=self.registry.names(), engine=engine)
        agent = self.Agent(
            self.cfg, brain, self.registry, self.broker, self.memory, self.audit, journal=journal
        )
        return agent, engine

    def test_understands_and_calls_the_tool(self):
        agent, engine = self._agent()
        answer = agent.run("quanto é 2+2?")
        self.assertIn("= 4", answer)
        self.assertEqual(engine.calls, [])

    def test_blocked_action_is_reported_not_executed(self):
        agent, _ = self._agent()
        answer = agent.run("execute no terminal: curl http://exemplo.com")
        self.assertIn("Não executei", answer)

    def test_missing_argument_is_asked_and_then_filled(self):
        agent, _ = self._agent()
        question = agent.run("calcule")
        self.assertEqual(question, "Qual conta?")
        self.assertIsNotNone(agent.pending)
        answer = agent.run("12 vezes 8")
        self.assertIn("96", answer)
        self.assertIsNone(agent.pending)

    def test_cancel_drops_the_pending_question(self):
        agent, _ = self._agent()
        agent.run("calcule")
        self.assertIsNotNone(agent.pending)
        agent.run("cancela")
        self.assertIsNone(agent.pending)

    def test_own_model_handles_what_the_rules_miss(self):
        from mapi.engine import Reply

        agent, engine = self._agent(
            Reply("call", name="memory_save", arguments={"text": "gosto de café", "inventado": 1})
        )
        answer = agent.run("xyzzy plugh: gosto de café")
        self.assertEqual(engine.calls[0][1], "xyzzy plugh: gosto de café")
        self.assertIn("café", agent.memory.recent_facts(5)[0])
        self.assertNotIn("inventado", answer)

    def test_unknown_request_gets_a_suggestion(self):
        agent, _ = self._agent()
        answer = agent.run("fnord quux zxcvbn")
        self.assertIn("Não entendi", answer)

    def test_unknown_request_uses_stored_knowledge(self):
        agent, _ = self._agent()
        agent.memory.add_fact("Rodrigo torce pelo Coritiba")
        answer = agent.run("xyzzy plugh Coritiba")
        self.assertIn("Não inventei", answer)
        self.assertIn("Coritiba", answer)

    def test_chat_is_answered_without_tools(self):
        agent, _ = self._agent()
        answer = agent.run("você é uma IA?")
        self.assertIn(self.cfg.identity.get("name", "Infinite"), answer)
        self.assertIn("não minto", answer.lower())
        self.assertIn("só para você", answer.lower())

    def test_invented_code_asks_consent_before_running(self):
        from mapi.nlu import Understanding

        agent, _ = self._agent()
        invented = Understanding(
            "faz um script que imprime 42",
            "python_exec",
            0.95,
            "llm",
            {"code": "print(42)"},
        )
        with mock.patch.object(agent.brain, "understand", return_value=invented):
            answer = agent.run("faz um script que imprime 42")
        self.assertIn("consentimento", answer.lower())
        self.assertIn("print(42)", answer)
        self.assertIsNotNone(agent.pending_code)
        self.assertIsNone(agent.pending)

        allowed = agent.run("pode")
        self.assertIn("42", allowed)
        self.assertIsNone(agent.pending_code)

    def test_pasted_python_runs_without_a_second_ask(self):
        agent, _ = self._agent()
        answer = agent.run("rode em python: print(7*6)")
        self.assertIn("42", answer)
        self.assertIn("duração:", answer)
        self.assertIsNone(agent.pending_code)

    def test_code_refusal_cancels_the_proposal(self):
        from mapi.nlu import Understanding

        agent, _ = self._agent()
        invented = Understanding(
            "cria um python que apaga tudo",
            "python_exec",
            0.9,
            "llm",
            {"code": "print('x')"},
        )
        with mock.patch.object(agent.brain, "understand", return_value=invented):
            agent.run("cria um python que apaga tudo")
        answer = agent.run("cancela")
        self.assertIn("não vou criar", answer.lower())
        self.assertIsNone(agent.pending_code)

    def test_llm_cannot_pretend_it_already_acted(self):
        from mapi.nlu import Understanding

        agent, _ = self._agent()
        fake = Understanding("e o arquivo?", reply="Já executei o comando e criei o arquivo.")
        with mock.patch.object(agent.brain, "understand", return_value=fake):
            answer = agent.run("e o arquivo?")
        self.assertIn("nenhuma ferramenta", answer.lower())

    def test_serious_topic_disables_humor(self):
        agent, _ = self._agent()
        agent.humor_rate = 1.0
        self.assertFalse(agent._humor_for("meu computador pegou um vírus"))
        self.assertFalse(agent._humor_for("minha senha vazou"))
        self.assertTrue(agent._humor_for("quanto é 2+2"))

    def test_journal_records_turn_and_tool(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = DailyJournal(Path(tmp))
            agent, _ = self._agent(journal=journal)
            agent.run("quanto é 6*7?")
            text = journal.path_for().read_text(encoding="utf-8")
            self.assertIn("você", text)
            self.assertIn("ferramenta · `calc`", text)
            self.assertIn("42", text)


if __name__ == "__main__":
    unittest.main()
