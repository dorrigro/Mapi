"""LLM própria do Infinite: tokenizer, transformer, corpus, treino, inferência e o cérebro."""

import random
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mapi import engine  # noqa: E402
from mapi.config import load  # noqa: E402
from mapi.engine import LLMError, Reply, parse_reply  # noqa: E402
from mapi.lm import corpus  # noqa: E402
from mapi.lm.tokenizer import SPECIALS, Tokenizer  # noqa: E402
from mapi.llm import Brain  # noqa: E402

try:
    import torch

    from mapi.lm.model import InfiniteLM, LMConfig
except ImportError:  # pragma: no cover - torch é dependência principal
    torch = None

SAMPLE = [
    '{"name": "home_secure", "arguments": {"entity_id": "lock.porta"}}',
    "Ação rápida em São Paulo: 17% de 4.320 = 734,4",
    "C:\\Users\\rodri\\Meus Documentos\\contrato final.pdf",
    "tabs\tand\nnewlines  and   spaces",
]


def _tokenizer() -> Tokenizer:
    return Tokenizer.train(SAMPLE * 20, 400)


class TokenizerTests(unittest.TestCase):
    def test_roundtrip_keeps_every_character(self):
        tokenizer = _tokenizer()
        for text in SAMPLE + ["__init__ snake_case é\u0301 🙂 ¿qué?"]:
            self.assertEqual(tokenizer.decode(tokenizer.encode(text, specials=False)), text)

    def test_merges_compress_the_corpus(self):
        tokenizer = _tokenizer()
        text = SAMPLE[0]
        self.assertLess(len(tokenizer.encode(text)), len(text.encode("utf-8")) / 2)
        self.assertGreater(tokenizer.vocab_size, 256 + len(SPECIALS))

    def test_specials_are_single_tokens_only_when_allowed(self):
        tokenizer = _tokenizer()
        ids = tokenizer.encode("<|user|>oi<|end|>")
        self.assertEqual(ids[0], tokenizer.id("<|user|>"))
        self.assertEqual(ids[-1], tokenizer.id("<|end|>"))
        literal = tokenizer.encode("<|user|>", specials=False)
        self.assertNotIn(tokenizer.id("<|user|>"), literal)
        self.assertEqual(tokenizer.decode(literal), "<|user|>")

    def test_save_and_load(self):
        tokenizer = _tokenizer()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tokenizer.json"
            tokenizer.save(path)
            again = Tokenizer.load(path)
        self.assertEqual(again.encode(SAMPLE[1]), tokenizer.encode(SAMPLE[1]))
        self.assertEqual(again.vocab_size, tokenizer.vocab_size)


@unittest.skipIf(torch is None, "PyTorch ausente")
class ModelTests(unittest.TestCase):
    def setUp(self):
        torch.manual_seed(0)
        self.config = LMConfig(vocab_size=300, block_size=32, n_layer=2, n_head=2, n_embd=32)
        self.model = InfiniteLM(self.config).eval()

    def test_forward_masked_loss(self):
        x = torch.randint(0, 300, (2, 17))[:, :-1]
        y = torch.randint(0, 300, (2, 17))[:, 1:]
        mask = torch.zeros(2, 16, dtype=torch.uint8)
        mask[:, -1] = 1
        with torch.no_grad():
            logits, loss = self.model(x, y)
            _, masked = self.model(x, y, mask)
        self.assertEqual(tuple(logits.shape), (2, 16, 300))
        self.assertAlmostEqual(float(loss), torch.log(torch.tensor(300.0)).item(), delta=1.0)
        expected = torch.nn.functional.cross_entropy(logits[:, -1].float(), y[:, -1])
        self.assertAlmostEqual(float(masked), float(expected), places=4)

    def test_kv_cache_matches_full_recompute(self):
        prompt = [5, 17, 42, 99, 3]
        cached = self.model.generate(prompt, 10, stop=set())
        context = list(prompt)
        naive = []
        with torch.no_grad():
            for _ in range(10):
                logits, _ = self.model(torch.tensor([context]))
                token = int(torch.argmax(logits[0, -1]))
                naive.append(token)
                context.append(token)
        self.assertEqual(cached, naive)

    def test_first_token_is_restricted_and_stop_ends(self):
        scores = []
        out = self.model.generate([1, 2, 3], 5, stop={7}, first={7}, scores=scores)
        self.assertEqual(out, [7])
        self.assertAlmostEqual(scores[0], 1.0, places=5)

    def test_generation_respects_context_limit(self):
        out = self.model.generate(list(range(40)), 50, stop=set())
        self.assertLessEqual(len(out), self.config.block_size)

    def test_too_long_sequence_is_rejected(self):
        with self.assertRaises(ValueError):
            self.model(torch.zeros(1, 33, dtype=torch.long))


class CorpusTests(unittest.TestCase):
    def test_call_json_puts_name_first(self):
        text = corpus.call_json("calc", {"expression": "2+2", "a": 1})
        self.assertTrue(text.startswith('{"name": "calc"'))
        self.assertLess(text.index('"a"'), text.index('"expression"'))

    def test_loss_mask_covers_only_the_answer(self):
        tokenizer = _tokenizer()
        doc = corpus.Doc([("<|bos|>", False), *corpus.turn_pieces("oi", "<|call|>", '{"name": "x"}'), ("<|eos|>", False)])
        ids, mask = corpus.encode([doc], tokenizer)
        self.assertEqual(len(ids), len(mask))
        start = ids.index(tokenizer.id("<|call|>"))
        self.assertTrue(all(mask[start:-1]))
        self.assertFalse(any(mask[:start]))
        self.assertEqual(mask[-1], 0)

    def test_noise_keeps_slots_intact(self):
        rng = random.Random(3)
        for _ in range(50):
            noisy = corpus.noisy("Converta {conv.value} {conv.from} para {conv.to} agora", rng)
            for slot in ("{conv.value}", "{conv.from}", "{conv.to}"):
                self.assertIn(slot, noisy)

    def test_prompt_drops_oldest_turns_first(self):
        tokenizer = _tokenizer()
        history = [("primeira pergunta " * 5, "resposta " * 10), ("segunda", "ok")]
        full = corpus.prompt_ids(tokenizer, history, "agora", budget=1000)
        short = corpus.prompt_ids(tokenizer, history, "agora", budget=40)
        self.assertEqual(full[0], tokenizer.id("<|bos|>"))
        self.assertEqual(full[-1], tokenizer.id("<|end|>"))
        self.assertLess(len(short), len(full))
        self.assertIn("segunda", tokenizer.decode(short))
        self.assertNotIn("primeira", tokenizer.decode(short))

    def test_dialogue_targets_match_the_nlu(self):
        from mapi.nlu import NLU

        nlu = NLU(root=load().root, tools=["calc", "convert_units"], seed=1)
        samples = corpus.samples(nlu, 5, random.Random(1))
        self.assertTrue(samples)
        for _text, name, args in samples:
            self.assertIn(name, nlu.by_name)
            if name == "calc":
                self.assertIn("expression", args)

    def test_varied_slots_are_copied_into_targets(self):
        from mapi.nlu import NLU

        nlu = NLU(root=load().root, tools=["calc"], seed=1)
        expressions = {args["expression"] for _text, name, args in corpus.samples(nlu, 60, random.Random(2))
                       if name == "calc"}
        self.assertGreater(len(expressions), 30)

    def test_negatives_are_not_commands(self):
        from mapi.nlu import NLU

        nlu = NLU(root=load().root, seed=1)
        words = corpus.word_pool(["arquivo janela ventilador bicicleta montanha"])
        found = corpus.negatives(nlu, 30, random.Random(4), words, ["O Infinite roda no seu Windows."])
        self.assertEqual(len(found), 30)
        for text in found:
            self.assertNotEqual(nlu.parse(text).via, "padrao")


class ParseReplyTests(unittest.TestCase):
    def setUp(self):
        self.tokenizer = _tokenizer()
        self.call = self.tokenizer.id("<|call|>")
        self.text = self.tokenizer.id("<|assistant|>")
        self.end = self.tokenizer.id("<|end|>")

    def _ids(self, role, body, end=True):
        return [role, *self.tokenizer.encode(body, specials=False), *([self.end] if end else [])]

    def test_call(self):
        reply = parse_reply(self.tokenizer, self._ids(self.call, '{"name": "calc", "arguments": {"expression": "6*7"}}'))
        self.assertEqual((reply.kind, reply.name, reply.arguments), ("call", "calc", {"expression": "6*7"}))

    def test_text(self):
        reply = parse_reply(self.tokenizer, self._ids(self.text, "Olá, Rodrigo."))
        self.assertEqual((reply.kind, reply.text), ("text", "Olá, Rodrigo."))

    def test_invalid_json(self):
        with self.assertRaisesRegex(LLMError, "JSON"):
            parse_reply(self.tokenizer, self._ids(self.call, '{"name": "calc", '))

    def test_missing_arguments_dict(self):
        with self.assertRaises(LLMError):
            parse_reply(self.tokenizer, self._ids(self.call, '{"name": "calc", "arguments": "2+2"}'))

    def test_truncated(self):
        with self.assertRaisesRegex(LLMError, "cortada"):
            parse_reply(self.tokenizer, self._ids(self.call, '{"name": "calc"', end=False))

    def test_confidence_covers_role_and_name_only(self):
        tokens = self._ids(self.call, '{"name": "calc", "arguments": {"expression": "6*7"}}')
        name_end = next(
            end for end in range(2, len(tokens)) if '"arguments"' in self.tokenizer.decode(tokens[1:end])
        )
        scores = [0.99] * len(tokens)
        scores[name_end + 1] = 0.01
        self.assertAlmostEqual(engine.decision_confidence(self.tokenizer, tokens, scores), 0.99)
        scores[1] = 0.4
        self.assertAlmostEqual(engine.decision_confidence(self.tokenizer, tokens, scores), 0.4)


def _tiny_cfg(tmp: Path):
    cfg = load()
    training = replace(
        cfg.brain.training,
        size="mini", steps=3, batch_size=2, block_size=64, vocab_size=320,
        samples_per_intent=2, eval_every=2, warmup_steps=1, dropout=0.0,
        corpus_dir=tmp / "corpus",
    )
    cfg.brain = replace(cfg.brain, checkpoint_dir=tmp / "modelo", device="cpu", max_new_tokens=8, training=training)
    return cfg


@unittest.skipIf(torch is None, "PyTorch ausente")
class TrainAndLoadTests(unittest.TestCase):
    def test_train_saves_a_checkpoint_the_engine_can_load(self):
        from mapi.lm.train import read_meta, train

        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "corpus").mkdir()
            (tmp / "corpus" / "meu.jsonl").write_text(
                '{"user": "qual meu time?", "assistant": "Você torce pelo Coritiba."}\n', encoding="utf-8"
            )
            cfg = _tiny_cfg(tmp)
            events = []
            meta = train(cfg, on_progress=events.append, eval_per_intent=0)
            stages = [event["stage"] for event in events]
            self.assertEqual(stages[:3], ["corpus", "tokenizer", "model"])
            self.assertIn("train", stages)
            self.assertEqual(stages[-1], "done")
            self.assertEqual(meta["corpus"]["custom_dialogues"], 1)
            self.assertEqual(read_meta(cfg.brain.checkpoint_dir)["step"], meta["step"])

            loaded = engine.InfiniteEngine(cfg.brain)
            self.assertTrue(loaded.available())
            status = loaded.status()
            self.assertTrue(status["ready"])
            self.assertEqual(status["size"], "mini")
            try:
                reply = loaded.reply([], "quanto é 2+2?")
            except LLMError:
                pass  # três passos não ensinam o formato; o importante é carregar e gerar
            else:
                self.assertIn(reply.kind, {"call", "text"})

    def test_missing_checkpoint_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _tiny_cfg(Path(tmp))
            loaded = engine.InfiniteEngine(cfg.brain)
            self.assertFalse(loaded.available())
            self.assertFalse(loaded.status()["ready"])
            with self.assertRaisesRegex(LLMError, "--train"):
                loaded.reply([], "oi")


class FakeEngine:
    def __init__(self, reply=None, error=None, available=True):
        self.reply_value = reply
        self.error = error
        self.is_available = available
        self.calls = []

    def available(self):
        return self.is_available

    def reply(self, history, user):
        self.calls.append((history, user))
        if self.error:
            raise LLMError(self.error)
        return self.reply_value


class BrainTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load()

    def test_patterns_never_call_the_model(self):
        fake = FakeEngine(Reply("call", name="wiki", arguments={"query": "x"}))
        brain = Brain(self.cfg, engine=fake)
        understanding = brain.understand("quanto é 2+2?")
        self.assertEqual(understanding.intent, "calc")
        self.assertEqual(fake.calls, [])

    def test_model_decides_when_classifier_hesitates(self):
        fake = FakeEngine(Reply("call", name="wiki", arguments={"query": "Santos Dumont"}))
        brain = Brain(self.cfg, engine=fake)
        understanding = brain.understand("xyzzy Santos Dumont plugh", [("oi", "Olá!")])
        self.assertEqual((understanding.intent, understanding.via), ("wiki", "llm"))
        self.assertEqual(understanding.args["query"], "Santos Dumont")
        self.assertEqual(fake.calls[0][0], [("oi", "Olá!")])

    def test_memorized_arguments_are_dropped(self):
        fake = FakeEngine(Reply("call", name="read_document", arguments={"path": "C:\\Users\\rodri\\relatorio.pdf"}))
        understanding = Brain(self.cfg, engine=fake).understand("xyzzy plugh")
        self.assertEqual(understanding.intent, "read_document")
        self.assertEqual(understanding.missing, ["path"])
        self.assertTrue(understanding.question)

    def test_low_confidence_is_ignored(self):
        fake = FakeEngine(Reply("call", name="home_secure", arguments={}, confidence=0.3))
        understanding = Brain(self.cfg, engine=fake).understand("xyzzy plugh")
        self.assertIsNone(understanding.intent)

    def test_none_means_no_tool(self):
        fake = FakeEngine(Reply("call", name=engine.NONE, arguments={}))
        brain = Brain(self.cfg, engine=fake)
        self.assertIsNone(brain.understand("traduz hello world").intent)
        self.assertIsNone(brain.last_error)

    def test_grounded(self):
        from mapi.intents import fold
        from mapi.llm import grounded

        folded = fold("converte 4.320 metros para km no C:\\Temp")
        self.assertTrue(grounded(4320, folded))
        self.assertTrue(grounded("c:\\temp", folded))
        self.assertTrue(grounded(True, folded))
        self.assertFalse(grounded(70, folded))
        self.assertFalse(grounded("relatorio.pdf", folded))
        self.assertFalse(grounded("", folded))

    def test_grounded_needs_whole_words(self):
        from mapi.intents import fold
        from mapi.llm import grounded

        self.assertFalse(grounded("c", fold("tô precisando da velocidade da luz")))
        self.assertTrue(grounded("luz", fold("tô precisando da velocidade da luz")))

    _MIDDLE = "baixa esse arquivo https://exemplo.com/a.zip"

    def _middle_brain(self, reply):
        brain = Brain(self.cfg, engine=FakeEngine(reply))
        parsed = brain.nlu.parse(self._MIDDLE)
        self.assertEqual(parsed.via, "classificador")
        self.assertTrue(brain.accept <= parsed.confidence < brain.trust, parsed.confidence)
        return brain

    def test_model_agreeing_with_classifier_needs_less_confidence(self):
        brain = self._middle_brain(Reply("call", name="download_file", arguments={}, confidence=0.4))
        understanding = brain.understand(self._MIDDLE)
        self.assertEqual((understanding.intent, understanding.via), ("download_file", "llm"))
        self.assertEqual(understanding.args["url"], "https://exemplo.com/a.zip")

    def test_weak_classifier_needs_full_model_confidence_even_if_they_agree(self):
        fake = FakeEngine(Reply("call", name="chat.piada", arguments={}, confidence=0.69))
        brain = Brain(self.cfg, engine=fake)
        parsed = brain.nlu.parse("bota uma musica no spotify")
        self.assertLess(parsed.confidence, brain.accept)
        self.assertIsNone(brain.understand("bota uma musica no spotify").intent)

    def test_confident_model_overrules_unsure_classifier(self):
        brain = self._middle_brain(Reply("call", name=engine.NONE, arguments={}, confidence=0.95))
        self.assertIsNone(brain.understand(self._MIDDLE).intent)

    def test_unsure_model_keeps_classifier_guess(self):
        brain = self._middle_brain(Reply("call", name="web_search", arguments={}, confidence=0.3))
        understanding = brain.understand(self._MIDDLE)
        self.assertEqual((understanding.intent, understanding.via), ("download_file", "classificador"))

    def test_model_sees_expanded_shorthand(self):
        fake = FakeEngine(Reply("call", name=engine.NONE, arguments={}))
        Brain(self.cfg, engine=fake).understand("xyzzy vc plugh")
        self.assertEqual(fake.calls[0][1], "xyzzy você plugh")

    def test_model_text_reply(self):
        brain = Brain(self.cfg, engine=FakeEngine(Reply("text", text="Você torce pelo Coritiba.")))
        understanding = brain.understand("xyzzy plugh")
        self.assertIsNone(understanding.intent)
        self.assertEqual(understanding.reply, "Você torce pelo Coritiba.")

    def test_unknown_tool_from_model_is_ignored(self):
        brain = Brain(self.cfg, engine=FakeEngine(Reply("call", name="rm_rf", arguments={})))
        understanding = brain.understand("xyzzy plugh")
        self.assertIsNone(understanding.intent)
        self.assertIn("inexistente", brain.last_error)

    def test_model_failure_falls_back(self):
        brain = Brain(self.cfg, engine=FakeEngine(error="sem VRAM"))
        understanding = brain.understand("xyzzy plugh")
        self.assertIsNone(understanding.intent)
        self.assertEqual(brain.last_error, "sem VRAM")

    def test_untrained_model_is_skipped(self):
        fake = FakeEngine(available=False)
        understanding = Brain(self.cfg, engine=fake).understand("xyzzy plugh")
        self.assertIsNone(understanding.intent)
        self.assertEqual(fake.calls, [])

    def test_config_has_no_third_party_llm(self):
        self.assertFalse(hasattr(self.cfg, "local"))
        self.assertFalse(hasattr(self.cfg, "cloud"))
        self.assertEqual(self.cfg.brain.checkpoint_dir, self.cfg.root / "data" / "modelos" / "infinite")
        self.assertNotIn("llm", self.cfg.raw)


if __name__ == "__main__":
    unittest.main()
