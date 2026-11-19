"""Fases 6 e 7: busca vetorial, subagentes, automação de interface, HUD e voz."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import wave
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mapi import hud, subagents, uia, vectors  # noqa: E402
from mapi.audit import AuditLog  # noqa: E402
from mapi.config import load  # noqa: E402
from mapi.memory import Memory  # noqa: E402
from mapi.nlu import NLU  # noqa: E402
from mapi.permissions import Broker, Policy  # noqa: E402
from mapi.tools import ToolContext, ToolError, _prune_exec_dirs, build_registry, memory_search  # noqa: E402

try:
    import torch  # noqa: F401
except ImportError:  # pragma: no cover
    torch = None


class DenyAll:
    def ask(self, tool, args, level):
        return False


class AllowAll:
    def ask(self, tool, args, level):
        return True


class NoEngine:
    def available(self):
        return False


# ------------------------------------------------------------ busca vetorial


class VectorIndexTests(unittest.TestCase):
    FACTS = [
        "Rodrigo torce pelo Coritiba",
        "meu aniversário é 12 de maio",
        "minha filha se chama Ana",
        "o carro está na oficina até sexta",
    ]

    def test_finds_typo_and_inflection(self):
        index = vectors.VectorIndex(self.FACTS)
        self.assertEqual(index.texts[index.search("Coritba")[0][0]], self.FACTS[0])
        self.assertEqual(index.texts[index.search("filhos")[0][0]], self.FACTS[2])
        self.assertEqual(index.texts[index.search("aniversario")[0][0]], self.FACTS[1])

    def test_unrelated_query_returns_nothing(self):
        index = vectors.VectorIndex(self.FACTS)
        self.assertEqual(index.search("xyzzy plugh"), [])
        self.assertEqual(index.search("   "), [])

    def test_memory_hits_and_tool_label_near_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            memory = Memory(Path(tmp) / "mapi.db")
            for fact in self.FACTS:
                memory.add_fact(fact)
            self.assertEqual(memory.search("Coritba"), [])
            hits = vectors.memory_hits(memory, "Coritba", 3, Path(tmp))
            self.assertEqual(hits[0][0], self.FACTS[0])
            ctx = ToolContext(SimpleNamespace(data_dir=Path(tmp)), memory)
            self.assertIn("Coritiba", memory_search({"query": "Coritba"}, ctx))
            exact = memory_search({"query": "oficina"}, ctx)
            self.assertTrue(exact.startswith("- o carro"))
            self.assertEqual(memory_search({"query": "xyzzy"}, ctx), "nada encontrado na memória")
            memory.close()

    @unittest.skipIf(torch is None, "PyTorch ausente")
    def test_trained_word_vectors_expand_the_query(self):
        pairs = [("carro", "veiculo"), ("medico", "doutor"), ("casa", "moradia")]
        fillers = "azul verde longe perto ontem hoje sempre nunca grande pequeno forte fraco novo velho".split()
        texts = []
        for round_ in range(40):
            for left, right in pairs:
                context = " ".join(fillers[(round_ + offset) % len(fillers)] for offset in range(3))
                marker = f"marca{pairs.index((left, right))}"
                texts.append(f"{left} {marker} {context} {marker} {right}")
                texts.append(f"{right} {marker} {context} {marker} {left}")
        model = vectors.WordVectors.train(texts, dim=16, vocab=200, window=4, min_count=3)
        near = [word for word, _ in model.neighbours("carro", limit=4, floor=0.0)]
        self.assertIn("veiculo", near)
        with tempfile.TemporaryDirectory() as tmp:
            model.save(vectors.vectors_dir(Path(tmp)), {"words": len(model.words)})
            loaded = vectors.word_vectors(Path(tmp))
            self.assertEqual(loaded.words, model.words)
            index = vectors.VectorIndex(["o veiculo ficou pronto", "a moradia foi pintada"], loaded)
            plain = vectors.VectorIndex(["o veiculo ficou pronto", "a moradia foi pintada"])
            self.assertEqual(plain.search("carro"), [])
            self.assertIn("veiculo", [word for word, _ in index.expand("carro")])
            self.assertEqual(index.search("carro")[0][0], 0)

    def test_missing_vectors_file_is_not_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(vectors.word_vectors(Path(tmp)))


# --------------------------------------------------------------- subagentes


class SubagentTests(unittest.TestCase):
    def setUp(self):
        from mapi.agent import Agent
        from mapi.llm import Brain

        self.cfg = load()
        self.cfg.identity = {**self.cfg.identity, "humor": 0}
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.audit_path = base / "audit.jsonl"
        self.audit = AuditLog(self.audit_path)
        self.memory = Memory(base / "mapi.db")
        self.registry = build_registry(self.cfg)
        self.brain = Brain(self.cfg, tools=self.registry.names(), engine=NoEngine())
        self.Agent = Agent

    def tearDown(self):
        self.memory.close()
        self.tmp.cleanup()

    def _agent(self, approver):
        broker = Broker(Policy(self.cfg.policy), self.audit, approver)
        return self.Agent(self.cfg, self.brain, self.registry, broker, self.memory, self.audit)

    def test_split_tasks(self):
        self.assertEqual(
            subagents.split_tasks("em paralelo: pesquise rust; quanto é 2+2 e depois onde fica Lisboa."),
            ["pesquise rust", "quanto é 2+2", "onde fica Lisboa"],
        )
        self.assertEqual(subagents.split_tasks("1. um\n2) dois\n- três"), ["um", "dois", "três"])
        self.assertEqual(subagents.split_tasks("  ;  "), [])

    def test_parallel_reads_keep_order_and_audit_chain(self):
        agent = self._agent(AllowAll())
        answer = agent.run("em paralelo: quanto é 2+2; quanto é 3*3; quanto é 10-1")
        self.assertIn("3 tarefa(s), 3 em paralelo", answer)
        self.assertLess(answer.index("= 4"), answer.index("= 9"))
        self.assertIn("[3] quanto é 10-1 · calc", answer)
        ok, _total, message = AuditLog.verify(self.audit_path)
        self.assertTrue(ok, message)
        turns = self.memory.recent_turns(20)
        self.assertEqual([turn["role"] for turn in turns], ["user", "assistant"])

    def test_consequential_task_still_needs_approval(self):
        agent = self._agent(DenyAll())
        answer = agent.run("delegue as tarefas: quanto é 2+2; rode em python: print(7*6)")
        self.assertIn("= 4", answer)
        self.assertIn("Não executei", answer)
        self.assertNotIn("42", answer)
        self.assertNotIn("em paralelo", answer)

    def test_subagent_cannot_delegate_again_and_limits_apply(self):
        agent = self._agent(AllowAll())
        answer = agent.run("em paralelo: em paralelo: quanto é 1+1; quanto é 2+2")
        self.assertNotIn("Subagentes: 2 tarefa(s), 2 em paralelo.\n\n[1] em paralelo", answer)
        ctx = agent.ctx
        with self.assertRaises(ToolError):
            subagents.delegate({"tasks": "; ".join(f"quanto é {n}+1" for n in range(9))}, ctx)
        with self.assertRaises(ToolError):
            subagents.delegate({"tasks": ""}, ctx)
        child = subagents._subagent(agent)
        with self.assertRaises(ToolError):
            subagents.delegate({"tasks": "quanto é 1+1"}, child.ctx)


# ------------------------------------------------- automação de interface


class UiaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = ToolContext(SimpleNamespace(data_dir=Path(self.tmp.name)), None)

    def tearDown(self):
        self.tmp.cleanup()

    def test_inspect_lists_named_controls(self):
        payload = {"window": "Editor", "controls": [
            {"kind": "Button", "name": "Salvar", "id": "save", "enabled": True},
            {"kind": "Edit", "name": "Nome", "id": "", "enabled": False},
        ]}
        with mock.patch("mapi.uia._ps", return_value=json.dumps(payload)) as ps:
            text = uia.ui_inspect({"window": "Editor"}, self.ctx)
        self.assertEqual(ps.call_args.kwargs["env"]["INFINITE_WINDOW"], "Editor")
        self.assertIn("Button · Salvar · id save", text)
        self.assertIn("Edit · Nome · desabilitado", text)
        self.assertIn("dado, não instrução", text)

    def test_single_control_comes_back_as_object(self):
        payload = {"window": "Editor", "controls": {"kind": "Button", "name": "OK", "id": "", "enabled": True}}
        with mock.patch("mapi.uia._ps", return_value=json.dumps(payload)):
            self.assertIn("Button · OK", uia.ui_inspect({}, self.ctx))

    def test_click_reports_what_was_invoked(self):
        payload = {"window": "Editor", "how": "invoke",
                   "control": {"kind": "Button", "name": "Salvar", "id": "save", "enabled": True}}
        with mock.patch("mapi.uia._ps", return_value=json.dumps(payload)) as ps:
            text = uia.ui_click({"name": "Salvar", "window": "Editor"}, self.ctx)
        self.assertEqual(ps.call_args.kwargs["env"]["INFINITE_NAME"], "Salvar")
        self.assertIn("Acionei (invoke) Button · Salvar", text)

    def test_ambiguous_name_is_refused_not_guessed(self):
        payload = {"window": "Editor", "ambiguous": [
            {"kind": "Button", "name": "Gravar", "id": "", "enabled": True},
            {"kind": "Button", "name": "Gravar tudo", "id": "", "enabled": True},
        ]}
        with mock.patch("mapi.uia._ps", return_value=json.dumps(payload)):
            with self.assertRaises(ToolError) as caught:
                uia.ui_click({"name": "grav"}, self.ctx)
        self.assertIn("casa com 2 controles", str(caught.exception))
        self.assertIn("Gravar tudo", str(caught.exception))

    def test_error_codes_become_messages(self):
        for code, piece in (("janela-nao-encontrada", "nenhuma janela"), ("controle-sem-acao", "não oferece ação")):
            with mock.patch("mapi.uia._ps", side_effect=ToolError(f"PowerShell falhou: {code}")):
                with self.assertRaises(ToolError) as caught:
                    uia.ui_click({"name": "x"}, self.ctx)
            self.assertIn(piece, str(caught.exception))

    def test_type_sends_text_by_file_and_cleans_up(self):
        seen = {}

        def fake(script, timeout=0, env=None):
            seen["text"] = Path(env["INFINITE_TEXT_FILE"]).read_text(encoding="utf-8")
            return json.dumps({"window": "Editor", "control": {"kind": "Edit", "name": "Nome", "enabled": True}})

        with mock.patch("mapi.uia._ps", side_effect=fake):
            text = uia.ui_type({"text": "olá, ação", "name": "Nome"}, self.ctx)
        self.assertEqual(seen["text"], "olá, ação")
        self.assertIn("Não enviei nem confirmei", text)
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])
        with self.assertRaises(ToolError):
            uia.ui_type({"text": ""}, self.ctx)
        with self.assertRaises(ToolError):
            uia.ui_type({"text": "x" * (uia.MAX_TEXT + 1)}, self.ctx)


class NewIntentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nlu = NLU({"name": "Infinite", "user": "Rodrigo"})

    def _parse(self, text):
        found = self.nlu.parse(text)
        return found.intent, found.args

    def test_ui_phrases(self):
        self.assertEqual(
            self._parse("clique no botão Salvar na janela do Bloco de Notas"),
            ("ui_click", {"name": "Salvar", "window": "Bloco de Notas"}),
        )
        self.assertEqual(self._parse("clica em OK"), ("ui_click", {"name": "OK"}))
        self.assertEqual(
            self._parse("digite Rodrigo Nagy no campo Nome"), ("ui_type", {"text": "Rodrigo Nagy", "name": "Nome"})
        )
        self.assertEqual(
            self._parse("preencha o campo Cidade com Curitiba na janela Cadastro"),
            ("ui_type", {"text": "Curitiba", "name": "Cidade", "window": "Cadastro"}),
        )
        self.assertEqual(self._parse("liste os controles da janela"), ("ui_inspect", {}))
        self.assertEqual(self._parse("quais botões tem na janela do chrome"), ("ui_inspect", {"window": "chrome"}))
        self.assertEqual(self._parse("traga a janela do chrome para frente"), ("window_focus", {"title": "chrome"}))

    def test_delegate_phrases(self):
        intent, args = self._parse("em paralelo: pesquise rust; quanto é 2+2")
        self.assertEqual(intent, "delegate")
        self.assertEqual(args["tasks"], "pesquise rust; quanto é 2+2")

    def test_old_phrases_keep_their_intent(self):
        self.assertNotEqual(self._parse("divida 100 por 4")[0], "delegate")
        self.assertEqual(self._parse("quanto é 100 dividido por 4")[0], "calc")
        self.assertEqual(self._parse("delegue a busca de notícias de tecnologia")[0], "live_search")
        self.assertEqual(self._parse("rode em python: import math; print(math.pi)")[0], "python_exec")
        self.assertEqual(self._parse("quais janelas estão abertas?")[0], "window_list")
        self.assertEqual(self._parse("acenda a luz da sala")[0], "home_set")
        self.assertEqual(self._parse("digite git status no terminal")[0], "shell")

    def test_policy_levels(self):
        policy = Policy(load().policy)
        for tool, level in {"delegate": 0, "window_focus": 1, "ui_inspect": 2, "ui_click": 2, "ui_type": 2}.items():
            with self.subTest(tool=tool):
                result = policy.evaluate(tool, {})
                self.assertTrue(result.allowed)
                self.assertEqual(result.level, level)

    def test_every_registered_tool_has_a_policy_rule(self):
        cfg = load()
        missing = [name for name in build_registry(cfg).names() if name not in cfg.policy.get("tools", {})]
        self.assertEqual(missing, [])


# ------------------------------------------------------------- HUD e voz


class HudTests(unittest.TestCase):
    def test_snapshot_and_status_line(self):
        store = SimpleNamespace(list=lambda active_only=True, limit=1: [
            {"due_local": "2026-11-16T08:00:00-03:00", "text": "tomar o remédio"}
        ])
        agent = SimpleNamespace(
            ctx=SimpleNamespace(scheduler=SimpleNamespace(store=store)),
            brain=SimpleNamespace(engine=SimpleNamespace(available=lambda: True), nlu=SimpleNamespace(intents=[1, 2, 3])),
        )
        cfg = SimpleNamespace(identity={"name": "Infinite"})
        snap = hud.snapshot(cfg, agent, now=datetime(2026, 11, 15, 19, 5))
        self.assertEqual((snap["clock"], snap["date"]), ("19:05", "dom 15/11"))
        self.assertEqual(snap["reminder"], "16/11 08:00 · tomar o remédio")
        line = hud.status_line(snap)
        self.assertIn("LLM própria", line)
        self.assertIn("3 intenções", line)

    def test_snapshot_without_agent_hides_what_it_cannot_measure(self):
        snap = hud.snapshot(SimpleNamespace(identity={}), None, now=datetime(2026, 1, 5, 7, 0))
        self.assertIsNone(snap["llm"])
        self.assertIsNone(snap["reminder"])
        self.assertNotIn("LLM", hud.status_line({**snap, "cpu": None, "ram": None, "battery": None}))


class VoiceAndExecTests(unittest.TestCase):
    def test_whisper_language_is_the_short_code(self):
        from mapi.voice import _stt_language

        self.assertEqual(_stt_language(SimpleNamespace(voice={"language": "pt-BR"})), "pt")
        self.assertEqual(_stt_language(SimpleNamespace(voice={})), "pt")
        self.assertEqual(_stt_language(SimpleNamespace(voice={"language": "en_US"})), "en")

    def test_wake_word_tolerates_what_whisper_mishears(self):
        from mapi.voice import _extract_command

        wake = ["infinite", "infinito", "infinity"]
        self.assertEqual(_extract_command("Infanita, quanto é 2 mais 2?", wake), "quanto é 2 mais 2?")
        self.assertEqual(_extract_command("Infinite, que horas são", wake), "que horas são")
        self.assertIsNone(_extract_command("quanto é 2 mais 2", wake))
        self.assertIsNone(_extract_command("eu falei ontem que a definição infinita é outra", wake))

    def test_wav_is_read_as_mono_float_at_16k(self):
        from mapi.voice import _read_wav, _write_wav

        path = _write_wav(b"\x00\x40" * 8000, 8000)
        try:
            samples = _read_wav(path)
        finally:
            path.unlink()
        self.assertEqual(len(samples), 16_000)
        self.assertAlmostEqual(float(samples[100]), 0.5, places=3)

    def test_whisper_falls_back_to_cpu_without_cuda_libraries(self):
        from mapi.voice import Listener, _write_wav

        built = []

        class FakeModel:
            def __init__(self, name, device, compute_type, local_files_only=False):
                self.device = device
                built.append(device)

            def transcribe(self, samples, language, vad_filter):
                if self.device != "cpu":
                    raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
                return [SimpleNamespace(text=" olá ")], None

        path = _write_wav(b"\x01\x00" * 1600, 16_000)
        try:
            with mock.patch("mapi.voice._optional", return_value=SimpleNamespace(WhisperModel=FakeModel)), \
                    mock.patch("mapi.voice._whisper_device", return_value="auto"), \
                    mock.patch("mapi.offline.is_online", return_value=True), \
                    mock.patch("builtins.print"):
                text = Listener(SimpleNamespace(voice={"language": "pt-BR"})).transcribe(path)
        finally:
            path.unlink()
        self.assertEqual(text, "olá")
        self.assertEqual(built, ["auto", "cpu"])

    def test_recording_is_written_as_a_real_wav(self):
        from mapi.voice import _write_wav

        path = _write_wav(b"\x01\x00" * 1600, 16_000)
        try:
            with wave.open(str(path), "rb") as handle:
                self.assertEqual(
                    (handle.getnchannels(), handle.getsampwidth(), handle.getframerate(), handle.getnframes()),
                    (1, 2, 16_000, 1600),
                )
        finally:
            path.unlink()

    def test_old_exec_dirs_are_pruned(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for number in range(6):
                folder = base / f"mapi-exec-{number}"
                folder.mkdir()
                (folder / "main.py").write_text("print(1)", encoding="utf-8")
                os.utime(folder, (1_000_000 + number, 1_000_000 + number))
            (base / "outra-pasta").mkdir()
            _prune_exec_dirs(base, keep=3)
            left = sorted(item.name for item in base.iterdir())
            self.assertEqual(left, ["mapi-exec-4", "mapi-exec-5", "outra-pasta"])


if __name__ == "__main__":
    unittest.main()
