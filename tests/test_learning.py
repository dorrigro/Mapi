"""Aprendizado no uso: frases confirmadas, atalhos ensinados, fatos e correções."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mapi import learning  # noqa: E402
from mapi.audit import AuditLog  # noqa: E402
from mapi.config import load  # noqa: E402
from mapi.engine import Reply  # noqa: E402
from mapi.memory import Memory  # noqa: E402
from mapi.nlu import NLU  # noqa: E402
from mapi.permissions import Broker, Policy  # noqa: E402
from mapi.tools import build_registry  # noqa: E402


class AllowAll:
    def ask(self, tool, args, level):
        return True


class ScriptedEngine:
    """LLM própria de mentira: sempre sugere a mesma ferramenta."""

    def __init__(self, name=""):
        self.name = name
        self.calls = 0

    def available(self):
        return bool(self.name)

    def reply(self, history, user):
        self.calls += 1
        return Reply("call", name=self.name, arguments={}, confidence=0.99)


class CommandTests(unittest.TestCase):
    def test_teach_list_forget_and_negative(self):
        self.assertEqual(
            learning.command('quando eu disser "bora trabalhar", faça abra o cursor'),
            ("teach", {"phrase": "bora trabalhar", "target": "abra o cursor"}),
        )
        self.assertEqual(
            learning.command("Quando eu falar status geral quero dizer como está o pc?")[1]["target"],
            "como está o pc?",
        )
        self.assertEqual(learning.command("o que você aprendeu?")[0], "list")
        self.assertEqual(learning.command("esqueça o atalho bora trabalhar"), ("forget", {"phrase": "bora trabalhar"}))
        for phrase in ("não era isso", "isso está errado", "não foi o que eu pedi", "Não, não era isso!"):
            self.assertEqual(learning.command(phrase)[0], "negative", phrase)
        for phrase in ("quanto é 2+2", "não gosto de café", "quando chove em curitiba?"):
            self.assertIsNone(learning.command(phrase), phrase)

    def test_facts_are_statements_about_the_user(self):
        self.assertEqual(learning.fact_in("Eu moro em Curitiba."), "Eu moro em Curitiba")
        self.assertEqual(learning.fact_in("minha filha se chama Ana"), "minha filha se chama Ana")
        self.assertEqual(learning.fact_in("meu time favorito é o Coritiba"), "meu time favorito é o Coritiba")
        for phrase in ("onde eu moro?", "moro em qual cidade?", "pesquise onde fica Curitiba", "eu", "abra o chrome"):
            self.assertIsNone(learning.fact_in(phrase), phrase)


class LearnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.learner = learning.Learner(Path(self.tmp.name) / learning.DB_NAME, confirmations=2)

    def tearDown(self):
        self.learner.close()
        self.tmp.cleanup()

    def test_phrase_becomes_active_after_enough_confirmations(self):
        self.assertEqual(self.learner.reinforce("Me vê o tempo aí", "geo"), 1)
        self.assertEqual(self.learner.active(), [])
        self.assertEqual(self.learner.reinforce("me vê o tempo aí!", "geo"), 2)
        self.assertEqual(self.learner.active(), [("Me vê o tempo aí", "geo")])
        self.assertEqual(self.learner.counts()["frases"], 1)

    def test_rejected_pair_is_never_learned_again(self):
        self.learner.reinforce("toca o barco", "web_search")
        self.learner.reject("toca o barco", "web_search")
        self.assertEqual(self.learner.reinforce("toca o barco", "web_search"), 0)
        self.assertEqual(self.learner.reinforce("toca o barco", "open_app"), 1)
        self.assertEqual(self.learner.counts()["corrigidas"], 1)

    def test_alias_and_forget(self):
        self.learner.add_alias("Bora trabalhar", "abra o cursor")
        self.assertEqual(self.learner.alias("bora trabalhar!"), "abra o cursor")
        self.assertIsNone(self.learner.alias("bora"))
        self.assertEqual(self.learner.forget("bora trabalhar"), [("atalho", "abra o cursor")])
        self.assertIsNone(self.learner.alias("bora trabalhar"))

    def test_what_was_learned_survives_reopening(self):
        self.learner.add_alias("status geral", "como está o pc?")
        path = self.learner.path
        self.learner.close()
        self.learner = learning.Learner(path)
        self.assertEqual(self.learner.aliases(), [("status geral", "como está o pc?")])


class NluLearningTests(unittest.TestCase):
    def test_learned_phrase_raises_confidence_and_can_be_unlearned(self):
        nlu = NLU({"name": "Infinite"})
        phrase = "confere a maquina pra mim"
        before = nlu.parse(phrase)
        self.assertTrue(nlu.learn(phrase, "system_status"))
        self.assertFalse(nlu.learn(phrase, "system_status"))
        after = nlu.parse(phrase)
        self.assertEqual(after.intent, "system_status")
        self.assertGreater(after.confidence, max(before.confidence, 0.95))
        self.assertEqual(nlu.unlearn(phrase), 1)
        self.assertAlmostEqual(nlu.parse(phrase).confidence, before.confidence)
        self.assertFalse(nlu.learn(phrase, "ferramenta_que_nao_existe"))


class AgentLearningTests(unittest.TestCase):
    def setUp(self):
        from mapi.agent import Agent
        from mapi.llm import Brain

        self.Agent, self.Brain = Agent, Brain
        self.cfg = load()
        self.cfg.identity = {**self.cfg.identity, "humor": 0}
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.memory = Memory(self.base / "mapi.db")
        self.registry = build_registry(self.cfg)

    def tearDown(self):
        learner = learning.Learner.for_dir(self.base)
        if learner is not None:
            learner.close()
        self.memory.close()
        self.tmp.cleanup()

    def _agent(self, engine=None):
        audit = AuditLog(self.base / "audit.jsonl")
        brain = self.Brain(self.cfg, tools=self.registry.names(), engine=engine or ScriptedEngine())
        broker = Broker(Policy(self.cfg.policy), audit, AllowAll())
        return self.Agent(self.cfg, brain, self.registry, broker, self.memory, audit)

    def test_taught_shortcut_works_and_survives_restart(self):
        agent = self._agent()
        answer = agent.run("quando eu disser conta rápida, faça quanto é 6*7")
        self.assertIn("Aprendi", answer)
        self.assertIn("= 42", agent.run("conta rápida"))
        self.assertIn("= 42", self._agent().run("Conta rápida!"))
        self.assertIn("«conta rápida» → «quanto é 6*7»", agent.run("o que você aprendeu?"))
        self.assertIn("Esqueci", agent.run("esqueça o atalho conta rápida"))
        self.assertNotIn("= 42", agent.run("conta rápida"))

    def test_shortcut_to_something_unknown_is_refused(self):
        answer = self._agent().run("quando eu disser zás, faça xyzzy plugh qwert")
        self.assertIn("não aprendi o atalho", answer)
        self.assertIsNone(learning.Learner.for_dir(self.base).alias("zás"))

    def test_fact_told_in_conversation_goes_to_memory_once(self):
        agent = self._agent()
        self.assertIn("Anotei na memória", agent.run("eu moro em Curitiba"))
        self.assertIn("já tinha anotado", agent.run("Eu moro em Curitiba."))
        self.assertEqual([text for _, text in self.memory.all_facts()], ["eu moro em Curitiba"])
        self.assertIn("eu moro em Curitiba", agent.run("o que você aprendeu?"))

    def test_phrase_decided_by_the_llm_is_learned_after_two_quiet_uses(self):
        phrase = "confere a maquina pra mim"
        engine = ScriptedEngine("system_status")
        agent = self._agent(engine)
        first = agent.run(phrase)
        self.assertIn("RAM", first)
        self.assertEqual(engine.calls, 1)
        agent.run("quanto é 1+1")           # seguiu a conversa: 1 ponto
        agent.run(phrase)
        agent.run("quanto é 2+2")           # 2 pontos: entra no classificador
        calls = engine.calls
        self.assertIn("RAM", agent.run(phrase))
        self.assertEqual(engine.calls, calls, "a frase aprendida não consulta mais a LLM")
        fresh_engine = ScriptedEngine("system_status")
        self.assertIn("RAM", self._agent(fresh_engine).run(phrase))
        self.assertEqual(fresh_engine.calls, 0, "o aprendizado vale depois de reiniciar")

    def test_complaint_undoes_and_blocks_the_learning(self):
        phrase = "confere a maquina pra mim"
        agent = self._agent(ScriptedEngine("system_status"))
        agent.run(phrase)
        answer = agent.run("não era isso")
        self.assertIn("errei", answer)
        self.assertIn("ver o estado do PC", answer)
        agent.run(phrase)
        agent.run("quanto é 1+1")
        agent.run(phrase)
        agent.run("quanto é 1+1")
        learner = learning.Learner.for_dir(self.base)
        self.assertEqual(learner.active(), [])
        self.assertEqual(learner.counts()["corrigidas"], 1)

    def test_learning_can_be_turned_off(self):
        self.cfg.raw = {**self.cfg.raw, "learning": {"enabled": False}}
        agent = self._agent()
        self.assertIsNone(agent.learner)
        self.assertNotIn("Anotei", agent.run("eu moro em Curitiba"))
        self.assertFalse((self.base / learning.DB_NAME).exists())

    def test_usage_enters_the_training_corpus(self):
        from mapi.lm.corpus import Stats, _usage_dialogues, plain

        learner = learning.Learner.for_dir(self.base)
        learner.add_alias("conta rápida", "quanto é 6*7")
        learner.reinforce("confere a maquina pra mim", "system_status")
        learner.reinforce("confere a maquina pra mim", "system_status")
        stats = Stats()
        cfg = SimpleNamespace(data_dir=self.base, raw={})
        docs = _usage_dialogues(cfg, NLU({"name": "Infinite"}), stats)
        text = "\n".join(plain(doc) for doc in docs)
        self.assertEqual(stats.custom_dialogues, 2)
        self.assertIn('conta rápida<|end|><|call|>{"name": "calc"', text)
        self.assertIn('confere a maquina pra mim<|end|><|call|>{"name": "system_status"', text)


if __name__ == "__main__":
    unittest.main()
