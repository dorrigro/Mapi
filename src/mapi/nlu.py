"""Entendimento de pedidos do Infinite, sem LLM de terceiros.

Tudo em Python puro, montado no próprio PC a partir de `intents.py`:

1. padrões de alta confiança, testados em ordem, que já extraem os argumentos;
2. classificador TF-IDF próprio (palavras, radicais e pares de palavras) sobre as
   frases de exemplo: devolve a intenção mais parecida e a similaridade (0 a 1);
3. diálogo para completar o que faltou ("Qual arquivo?") e respostas montadas
   a partir do resultado das ferramentas.
"""

from __future__ import annotations

import math
import random
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .intents import (
    _APP_RE,
    _EMAIL,
    _IPV4,
    _REL_PATH,
    _URL,
    _WIN_PATH,
    Intent,
    Reject,
    catalog,
    chat_context,
    clean,
    expand_shorthand,
    find_email,
    find_path,
    find_phone,
    find_url,
    fold,
    number,
    prepare,
    skeleton,
    to_expression,
)

_MASKS = [
    (_EMAIL, " <email> "),
    (_URL, " <url> "),
    (_WIN_PATH, " <path> "),
    (_REL_PATH, " <path> "),
    (_IPV4, " <ip> "),
    (re.compile(r"\b[a-f0-9]{12}\b"), " <id> "),
    (re.compile(r"\d+(?:[.,]\d+)*"), " <num> "),
    (_APP_RE, " <app> "),
]
_WORD = re.compile(r"<\w+>|[a-z0-9]+")
_UNKNOWN_WEIGHT = 0.35
# Intenção "estrita" sem argumento extraível cede a vez só a uma alternativa quase
# tão parecida; senão ela fica, e o Infinite pergunta o que faltou.
_STRICT_MARGIN = 0.15


def features(folded: str) -> Counter[str]:
    """Palavras, radicais (5 letras) e pares de palavras, com dados trocados por marcadores."""
    text = folded
    for pattern, token in _MASKS:
        text = pattern.sub(token, text)
    words = _WORD.findall(text)
    feats: Counter[str] = Counter()
    for word in words:
        feats["w:" + word] += 1
        if len(word) > 5 and not word.startswith("<"):
            feats["s:" + word[:5]] += 1
    for left, right in zip(words, words[1:]):
        feats[f"b:{left}_{right}"] += 1
    return feats


class _Index:
    """Vizinho mais próximo por cosseno TF-IDF, com índice invertido."""

    def __init__(self, samples: list[tuple[str, Counter[str]]]):
        self.labels = [label for label, _ in samples]
        frequency: Counter[str] = Counter()
        for _, feats in samples:
            frequency.update(feats.keys())
        total = len(samples)
        self.idf = {feat: math.log((1 + total) / (1 + count)) + 1.0 for feat, count in frequency.items()}
        self.unknown = (math.log(1 + total) + 1.0) * _UNKNOWN_WEIGHT
        self.postings: dict[str, list[tuple[int, float]]] = defaultdict(list)
        for index, (_, feats) in enumerate(samples):
            for feat, weight in self._weights(feats, known_only=True).items():
                self.postings[feat].append((index, weight))

    def _weights(self, feats: Counter[str], known_only: bool = False) -> dict[str, float]:
        weights: dict[str, float] = {}
        for feat, count in feats.items():
            idf = self.idf.get(feat)
            if idf is None:
                if known_only:
                    continue
                idf = self.unknown
            weights[feat] = (1 + math.log(count)) * idf
        norm = math.sqrt(sum(value * value for value in weights.values())) or 1.0
        return {feat: value / norm for feat, value in weights.items()}

    def rank(self, feats: Counter[str], limit: int = 3) -> list[tuple[str, float]]:
        scores: dict[int, float] = defaultdict(float)
        for feat, weight in self._weights(feats).items():
            for index, other in self.postings.get(feat, ()):
                scores[index] += weight * other
        best: dict[str, float] = {}
        for index, score in scores.items():
            label = self.labels[index]
            if score > best.get(label, 0.0):
                best[label] = score
        return sorted(best.items(), key=lambda item: item[1], reverse=True)[:limit]


@dataclass
class Understanding:
    text: str
    intent: str | None = None
    confidence: float = 0.0
    via: str = "nenhum"
    args: dict[str, Any] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    question: str | None = None
    reply: str | None = None
    alternatives: list[tuple[str, float]] = field(default_factory=list)

    @property
    def is_chat(self) -> bool:
        return bool(self.intent and self.intent.startswith("chat."))

    @property
    def ready(self) -> bool:
        return bool(self.intent) and not self.missing


_NUMERIC_SLOTS = {"value", "width_m", "depth_m", "brightness_pct", "temperature", "limit", "page", "days"}

_SLOT_QUESTIONS = {
    "action": "O que devo fazer exatamente?",
    "description": "Pode descrever com mais detalhes?",
    "domain": "Qual domínio (por exemplo, github.com)?",
    "entity_id": "Qual aparelho?",
    "expression": "Qual expressão?",
    "from_unit": "De qual unidade?",
    "host": "Qual endereço?",
    "ip": "Qual IP?",
    "kind": "De que tipo?",
    "name": "Qual nome?",
    "path": "Qual arquivo ou pasta?",
    "query": "Sobre o quê?",
    "title": "Qual título?",
    "to_unit": "Para qual unidade?",
    "topics": "Sobre quais temas?",
    "url": "Qual endereço (URL)?",
    "value": "Qual valor?",
}


class NLU:
    def __init__(
        self,
        identity: dict[str, Any] | None = None,
        root: Path | None = None,
        tools: Iterable[str] | None = None,
        seed: int | None = None,
    ):
        allowed = set(tools) if tools is not None else None
        self.intents: list[Intent] = [
            intent for intent in catalog() if intent.is_chat or allowed is None or intent.name in allowed
        ]
        self.by_name = {intent.name: intent for intent in self.intents}
        self.identity = identity or {}
        self.root = root
        self.rng = random.Random(seed)
        self._samples = [
            (intent.name, features(fold(skeleton(example)))) for intent in self.intents for example in intent.examples
        ]
        self._learned: dict[tuple[str, str], Counter[str]] = {}
        self.index = _Index(self._samples)

    # ------------------------------------------------- aprendido no uso
    def _learned_key(self, phrase: str, intent: str) -> tuple[str, str]:
        return " ".join(fold(phrase).split()), intent

    def _reindex(self) -> None:
        self.index = _Index(self._samples + [(key[1], feats) for key, feats in self._learned.items()])

    def learn(self, phrase: str, intent: str) -> bool:
        """Frase confirmada pelo uso vira mais um exemplo do classificador (`learning.py`)."""
        if intent not in self.by_name or self.by_name[intent].is_chat:
            return False
        key = self._learned_key(phrase, intent)
        if key in self._learned:
            return False
        _original, folded = prepare(expand_shorthand(phrase))
        feats = features(folded)
        if not feats:
            return False
        self._learned[key] = feats
        self._reindex()
        return True

    def unlearn(self, phrase: str, intent: str | None = None) -> int:
        folded = " ".join(fold(phrase).split())
        gone = [key for key in self._learned if key[0] == folded and (intent is None or key[1] == intent)]
        for key in gone:
            del self._learned[key]
        if gone:
            self._reindex()
        return len(gone)

    # ---------------------------------------------------------- entender
    def parse(self, text: str) -> Understanding:
        original, folded = prepare(expand_shorthand(text))
        if not folded.strip():
            return Understanding(text)
        for intent in self.intents:
            for pattern in intent.patterns:
                match = pattern.search(folded)
                if not match:
                    continue
                slots = {
                    key: original[match.start(key):match.end(key)]
                    for key, value in match.groupdict().items()
                    if value is not None
                }
                try:
                    args = intent.build(slots, original, folded, self.root)
                except Reject:
                    continue
                return self._finish(intent, args, 1.0, "padrao", text, [])
        ranked = self.index.rank(features(folded), limit=5)
        skipped: tuple[Intent, float] | None = None
        for name, score in ranked:
            intent = self.by_name[name]
            try:
                args = intent.build({}, original, folded, self.root)
            except Reject:
                if intent.strict:
                    skipped = skipped or (intent, score)
                    continue
                args = {}
            if skipped and score < skipped[1] - _STRICT_MARGIN:
                break
            return self._finish(intent, args, score, "classificador", text, ranked)
        if skipped and skipped[0].name not in {"generate_image", "generate_video"}:
            return self._finish(skipped[0], {}, skipped[1], "classificador", text, ranked)
        return Understanding(text, alternatives=ranked)

    def fill(self, pending: Understanding, text: str) -> Understanding:
        """Completa o argumento que faltava com a resposta do usuário."""
        intent = self.by_name[pending.intent or ""]
        original, folded = prepare(expand_shorthand(text))
        args = dict(pending.args)
        try:
            found = intent.build({}, original, folded, self.root)
        except Reject:
            found = {}
        for key, value in found.items():
            if args.get(key) in (None, "", []):
                args[key] = value
        slot = pending.missing[0] if pending.missing else None
        needed = list(intent.required) + list(intent.extra(args) if intent.extra else ())
        if slot in needed and args.get(slot) in (None, "", []) and clean(original):
            coerced = self._coerce(slot, clean(original), args)
            if coerced is not None:
                args[slot] = coerced
        return self._finish(intent, args, pending.confidence, pending.via, pending.text, pending.alternatives)

    def complete(
        self,
        name: str,
        args: dict[str, Any],
        text: str,
        via: str,
        confidence: float = 1.0,
        alternatives: list[tuple[str, float]] | None = None,
    ) -> Understanding:
        """Monta o entendimento de uma intenção decidida fora dos padrões (pela LLM própria)."""
        return self._finish(self.by_name[name], dict(args), confidence, via, text, alternatives or [])

    def _coerce(self, slot: str, value: str, args: dict[str, Any]) -> Any:
        if slot in _NUMERIC_SLOTS:
            match = re.search(r"-?\d[\d.,]*", value)
            if not match:
                return None
            amount = number(match.group(0))
            if slot == "value" and args.get("action") == "volume" and amount > 1:
                amount = round(amount / 100, 2)
            return amount
        if slot == "expression":
            return to_expression(value)
        if slot == "path":
            return find_path(value, self.root) or value
        if slot == "url":
            return find_url(value)
        if slot == "to":
            return find_email(value)
        if slot == "phone":
            return find_phone(value)
        return value

    def _finish(
        self,
        intent: Intent,
        args: dict[str, Any],
        confidence: float,
        via: str,
        text: str,
        ranked: list[tuple[str, float]],
    ) -> Understanding:
        result = Understanding(text, intent.name, confidence, via, args, alternatives=ranked)
        if intent.is_chat:
            result.reply = intent.answer(chat_context(self.identity, self.rng)) if intent.answer else None
            return result
        needed = list(intent.required) + list(intent.extra(args) if intent.extra else ())
        result.missing = [key for key in needed if args.get(key) in (None, "", [])]
        if result.missing:
            first = result.missing[0]
            result.question = (
                intent.ask.get(first)
                or _SLOT_QUESTIONS.get(first)
                or f"Para {intent.label}, preciso de: {first}."
            )
        return result

    # ---------------------------------------------------------- responder
    def render(self, name: str, args: dict[str, Any], status: str, result: str) -> str:
        intent = self.by_name.get(name)
        label = intent.label if intent else name
        if status == "denied":
            return f"Não executei ({label}): {result}"
        if status == "error":
            return f"Não consegui {label}: {result or 'falhou sem mensagem'}"
        if intent is not None and intent.reply is not None:
            try:
                return intent.reply(args, result)
            except (KeyError, TypeError, ValueError):
                pass
        return result

    def suggestion(self, understanding: Understanding) -> str:
        labels = [
            self.by_name[name].label
            for name, score in understanding.alternatives
            if score >= 0.2 and name in self.by_name and not name.startswith("chat.")
        ][:3]
        if labels:
            return (
                f"Não entendi direito. Você quer {' ou '.join(labels)}? "
                "Me diga com mais detalhes (por exemplo, o arquivo, o lugar ou o número)."
            )
        return 'Não entendi. Diga "ajuda" para ver exemplos do que eu sei fazer.'

    def label(self, name: str) -> str:
        intent = self.by_name.get(name)
        return intent.label if intent else name
