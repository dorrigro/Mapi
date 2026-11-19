"""Corpus de treino da LLM do Infinite, montado a partir do que existe no PC.

Duas fontes:

- diálogos gerados pelo catálogo de intenções: frase do usuário → chamada de
  ferramenta em JSON, com ruído só na "moldura" da frase (erro de digitação,
  sem acento, cortesias) para o modelo generalizar além das regras do NLU;
- texto de conhecimento: README, docs, métodos de especialidade, o que o
  `train_from_web` aprendeu e tudo em `data/corpus` (qualquer formato que o
  `read_document` lê; `*.jsonl` com {"user", "assistant"} vira diálogo).
"""

from __future__ import annotations

import json
import random
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..intents import GROUPS, SLOTS, fill
from . import NONE
from .tokenizer import Tokenizer

Piece = tuple[str, bool]
_PLACEHOLDER = re.compile(r"(\{[a-z_.]+\})")
_SLOT = re.compile(r"\{([a-z_.]+)\}")
_PREFIXES = ["", "", "", "", "por favor, ", "Infinite, ", "ei, ", "ei Infinite, ", "rapidinho: ", "me ajuda: "]
_SUFFIXES = ["", "", "", "?", "!", " por favor", " pra mim", "."]
_MAX_DOC_CHARS = 1500
_MAX_FILE_CHARS = 400_000


@dataclass
class Doc:
    pieces: list[Piece]
    kind: str = "dialogo"


@dataclass
class Stats:
    dialogues: int = 0
    knowledge_docs: int = 0
    knowledge_chars: int = 0
    custom_dialogues: int = 0
    journal_dialogues: int = 0
    sources: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "dialogues": self.dialogues,
            "knowledge_docs": self.knowledge_docs,
            "knowledge_chars": self.knowledge_chars,
            "custom_dialogues": self.custom_dialogues,
            "journal_dialogues": self.journal_dialogues,
            "sources": self.sources[:50],
        }


def call_json(name: str, args: dict[str, Any]) -> str:
    """Nome primeiro: o modelo decide a ferramenta antes de escrever os argumentos."""
    return json.dumps({"name": name, "arguments": dict(sorted(args.items()))}, ensure_ascii=False)


def turn_pieces(user: str, role: str, answer: str, train: bool = True) -> list[Piece]:
    return [
        ("<|user|>", False),
        (user, False),
        ("<|end|>", False),
        (role, train),
        (answer, train),
        ("<|end|>", train),
    ]


# ------------------------------------------------------------------ ruído


def _strip_accents(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFD", text) if not unicodedata.combining(ch))


def _typo(text: str, rng: random.Random) -> str:
    words = [(match.start(), match.end()) for match in re.finditer(r"[^\W\d_]{5,}", text)]
    if not words:
        return text
    start, end = rng.choice(words)
    word = list(text[start:end])
    position = rng.randrange(1, len(word) - 1)
    operation = rng.random()
    if operation < 0.4:
        word[position], word[position + 1 if position + 1 < len(word) else position - 1] = (
            word[position + 1 if position + 1 < len(word) else position - 1],
            word[position],
        )
    elif operation < 0.7:
        del word[position]
    else:
        word.insert(position, word[position])
    return text[:start] + "".join(word) + text[end:]


def noisy(template: str, rng: random.Random) -> str:
    """Ruído só fora dos {slots}: os valores (caminhos, números, nomes) ficam intactos."""
    parts = _PLACEHOLDER.split(template)
    roll = rng.random()
    out = []
    for part in parts:
        if _PLACEHOLDER.fullmatch(part):
            out.append(part)
            continue
        if roll < 0.2:
            part = _strip_accents(part)
        if roll < 0.35:
            part = part.lower()
        if rng.random() < 0.12:
            part = _typo(part, rng)
        out.append(part)
    text = "".join(out)
    prefix = rng.choice(_PREFIXES)
    if prefix and text[:1].isupper() and not re.match(r"[A-Z]:\\", text):
        text = text[0].lower() + text[1:]
    suffix = rng.choice(_SUFFIXES)
    if suffix in {"?", "!", "."} and text.rstrip()[-1:] in {"?", "!", "."}:
        suffix = ""
    return prefix + text + suffix


# ------------------------------------------------------------- diálogos


def _history(nlu, rng: random.Random, turns: int) -> list[Piece]:
    pieces: list[Piece] = []
    for _ in range(turns):
        intent = rng.choice(nlu.intents)
        text = fill(rng.choice(intent.examples), rng)
        understanding = nlu.parse(text)
        if understanding.intent is None:
            continue
        answer = understanding.reply or f"Pronto ({nlu.label(understanding.intent)})."
        pieces += turn_pieces(text, "<|assistant|>", answer, train=False)
    return pieces


# ------------------------------------------------- valores variados nos slots
# Com poucos valores por slot o modelo decora "12 * 8" em vez de copiar da frase.
# Valores sorteados aqui obrigam a copiar; os argumentos-alvo continuam vindo do NLU.

_WORD_RE = re.compile(r"[^\W\d_]{4,}")
_FOLDERS = ["Documentos", "Downloads", "projetos", "fotos", "trabalho", "backup", "faculdade", "clientes",
            "notas fiscais", "Área de Trabalho", "src", "dados", "2026", "relatorios", "musicas"]
_EXTENSIONS = [".pdf", ".docx", ".xlsx", ".txt", ".py", ".jpg", ".png", ".zip", ".csv", ".md", ".exe", ".json"]
_TLDS = [".com", ".com.br", ".org", ".net", ".io", ".dev", ".gov.br"]
_TEXT_SLOTS = {"query", "topic", "place", "title", "prompt", "fact", "wtext", "body", "subject", "content",
               "name", "reason", "threat", "htext", "control", "scene"}


def word_pool(texts: list[str]) -> list[str]:
    words = {match.group(0).lower() for text in texts for match in _WORD_RE.finditer(text)}
    for values in SLOTS.values():
        for value in values:
            words.update(match.group(0).lower() for match in _WORD_RE.finditer(value))
    return sorted(word for word in words if len(word) <= 14)


def _phrase(rng: random.Random, words: list[str], low: int = 1, high: int = 4) -> str:
    return " ".join(rng.choice(words) for _ in range(rng.randint(low, high)))


def _synthetic(name: str, rng: random.Random, words: list[str]) -> str | None:
    if name in {"n", "days", "mag", "page", "w", "d", "h", "rid"}:
        return str(rng.randint(1, 60))
    if name in {"pct", "temp"}:
        return str(rng.randint(5, 95))
    if name == "conv.value":
        return str(rng.randint(1, 5000)) if rng.random() < 0.7 else f"{rng.randint(0, 99)},{rng.randint(1, 9)}"
    if name == "expr":
        a, b = rng.randint(2, 9999), rng.randint(2, 999)
        return rng.choice([f"{a} + {b}", f"{a}*{b}", f"{a} - {b}", f"{a} / {b}", f"{b}% de {a}",
                           f"raiz quadrada de {a}", f"{b} vezes {a}", f"{a}^2"])
    if name in {"path", "dir"}:
        drive = rng.choice(["C:", "D:", "E:"])
        folders = "\\".join(rng.choice(_FOLDERS) for _ in range(rng.randint(1, 3)))
        base = f"{drive}\\Users\\rodri\\{folders}" if rng.random() < 0.6 else f"{drive}\\{folders}"
        if name == "dir":
            return base
        stem = "_".join(rng.choice(words) for _ in range(rng.randint(1, 2)))
        return f"{base}\\{stem}{rng.choice(_EXTENSIONS)}"
    if name == "domain":
        return rng.choice(words) + rng.choice(_TLDS)
    if name == "url":
        site = rng.choice(words) + rng.choice(_TLDS)
        path = f"/{rng.choice(words)}" if rng.random() < 0.5 else ""
        return f"https://{site}{path}" if rng.random() < 0.7 else site + path
    if name == "email":
        return f"{rng.choice(words)}.{rng.choice(words)}@{rng.choice(words)}{rng.choice(_TLDS)}"
    if name == "ip":
        return f"{rng.choice([203, 198, 192, 45, 177])}.{rng.randint(0, 255)}.{rng.randint(0, 255)}.{rng.randint(1, 254)}"
    if name == "phone":
        return f"55{rng.randint(11, 99)}9{rng.randint(10_000_000, 99_999_999)}"
    if name in _TEXT_SLOTS:
        return _phrase(rng, words)
    return None


def vary(template: str, rng: random.Random, words: list[str], chance: float = 0.5) -> str:
    """Como `intents.fill`, mas parte dos slots recebe valores sorteados.

    A mesma semente dá os mesmos valores para o modelo limpo e para a versão com
    ruído, porque o ruído não mexe nos `{slots}`.
    """
    synthetic = {
        name: _synthetic(name, rng, words) if rng.random() < chance else None
        for name in dict.fromkeys(match.group(1) for match in _SLOT.finditer(template))
    }
    rows: dict[str, dict[str, str]] = {}

    def value(match: re.Match[str]) -> str:
        name = match.group(1)
        if synthetic.get(name):
            return synthetic[name]  # type: ignore[return-value]
        if "." in name:
            group, key = name.split(".", 1)
            row = rows.setdefault(group, rng.choice(GROUPS[group]))
            return row[key]
        return rng.choice(SLOTS[name])

    return _SLOT.sub(value, template)


def samples(
    nlu,
    per_intent: int,
    rng: random.Random,
    noise: float = 0.6,
    words: list[str] | None = None,
) -> list[tuple[str, str, dict[str, Any]]]:
    """(frase do usuário, intenção, argumentos), com os argumentos tirados da frase limpa pelo NLU."""
    words = words or word_pool([])
    out: list[tuple[str, str, dict[str, Any]]] = []
    for intent in nlu.intents:
        made = 0
        attempts = 0
        while made < per_intent and attempts < per_intent * 4:
            attempts += 1
            template = rng.choice(intent.examples)
            seed = rng.random()
            clean_text = vary(template, random.Random(seed), words)
            understanding = nlu.parse(clean_text)
            if understanding.intent != intent.name:
                continue
            if rng.random() < noise:
                user_text = vary(noisy(template, rng), random.Random(seed), words)
            else:
                user_text = clean_text
            out.append((user_text, intent.name, understanding.args))
            made += 1
    return out


# ------------------------------------------------ fora do alcance ("nenhum")
# Sem exemplos negativos, um modelo de classificação sempre escolhe alguma
# ferramenta, até para "traduz hello world". Estes ensinam a dizer "não é comigo".

_OUT_OF_SCOPE = [
    "traduz {x}", "traduza {x} para o inglês", "liga pra {p}", "ligue para {p}", "toca {x}",
    "toque uma música do {x}", "pede uma pizza", "peça um uber para {x}", "compra {x}",
    "agende uma reunião com {p}", "marque uma consulta no dentista", "me conta uma piada",
    "escreve um poema sobre {x}", "resume esse texto", "qual o sentido da vida", "você gosta de {x}?",
    "faz um café", "lava a louça", "dirige o carro até {x}", "manda um pix de {n} reais",
    "transfere {n} reais pra {p}", "desliga o computador", "reinicia o pc", "formata o disco",
    "apaga todos os arquivos", "hackeia o wifi do vizinho", "descobre a senha do {x}",
    "joga xadrez comigo", "canta uma música", "me acorda às {n}", "põe um alarme para as {n}",
    "conserta meu carro", "faz minha lição de casa", "invade o celular do {p}", "aumenta meu salário",
    "fala com {p} por mim", "posta no instagram", "cancela minha assinatura do {x}",
]
_PEOPLE = ["minha mãe", "o João", "a Ana", "meu chefe", "o médico", "a Maria", "meu irmão"]


def negatives(nlu, count: int, rng: random.Random, words: list[str], sentences: list[str]) -> list[str]:
    """Frases que nenhuma ferramenta atende; as que algum padrão do NLU pega ficam de fora."""
    out: list[str] = []
    attempts = 0
    while len(out) < count and attempts < count * 4:
        attempts += 1
        roll = rng.random()
        if roll < 0.45:
            text = rng.choice(_OUT_OF_SCOPE).format(
                x=_phrase(rng, words, 1, 3), p=rng.choice(_PEOPLE), n=rng.randint(2, 500)
            )
        elif roll < 0.7:
            text = _phrase(rng, words, 2, 6)
        elif roll < 0.85 and sentences:
            text = rng.choice(sentences)
        else:
            text = " ".join(
                "".join(rng.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(rng.randint(2, 8)))
                for _ in range(rng.randint(1, 4))
            )
        if nlu.parse(text).via == "padrao":
            continue
        out.append(noisy(text, rng) if rng.random() < 0.4 else text)
    return out


def _sentences(texts: list[str]) -> list[str]:
    found: list[str] = []
    for text in texts:
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
            sentence = re.sub(r"[`*#|>\[\]()_]", "", sentence).strip()
            if 20 <= len(sentence) <= 140 and not sentence.startswith(("-", "{", "<")):
                found.append(sentence)
    return found


def dialogues(nlu, per_intent: int, rng: random.Random, texts: list[str] | None = None) -> list[Doc]:
    texts = texts or []
    words = word_pool(texts)
    items = samples(nlu, per_intent, rng, words=words)
    count = max(20, len(items) // 15)
    items += [(text, NONE, {}) for text in negatives(nlu, count, rng, words, _sentences(texts))]
    docs: list[Doc] = []
    for user_text, name, args in items:
        pieces: list[Piece] = [("<|bos|>", False)]
        if rng.random() < 0.3:
            pieces += _history(nlu, rng, rng.randint(1, 2))
        pieces += turn_pieces(user_text, "<|call|>", call_json(name, args))
        pieces.append(("<|eos|>", False))
        docs.append(Doc(pieces))
    return docs


# ---------------------------------------------------------- conhecimento


def _chunks(text: str) -> list[str]:
    text = re.sub(r"\n{3,}", "\n\n", text.strip())
    chunks: list[str] = []
    current = ""
    for paragraph in text.split("\n\n"):
        if len(current) + len(paragraph) + 2 > _MAX_DOC_CHARS and current:
            chunks.append(current)
            current = ""
        while len(paragraph) > _MAX_DOC_CHARS:
            chunks.append(paragraph[:_MAX_DOC_CHARS])
            paragraph = paragraph[_MAX_DOC_CHARS:]
        current = f"{current}\n\n{paragraph}" if current else paragraph
    if current.strip():
        chunks.append(current)
    return chunks


def _knowledge_texts(cfg, include_journal: bool, corpus_dir: Path, stats: Stats) -> list[str]:
    texts: list[str] = []

    def add(label: str, text: str) -> None:
        text = (text or "").strip()
        if len(text) >= 40:
            texts.append(text[:_MAX_FILE_CHARS])
            stats.sources.append(label)

    readme = cfg.root / "README.md"
    if readme.is_file():
        add("README.md", readme.read_text(encoding="utf-8", errors="replace"))
    docs_dir = cfg.root / "docs"
    if docs_dir.is_dir():
        for path in sorted(docs_dir.rglob("*.md")):
            if not include_journal and "diario" in path.parts:
                continue
            add(str(path.relative_to(cfg.root)), path.read_text(encoding="utf-8", errors="replace"))

    from .. import expertise

    for name, domain in expertise.DOMAINS.items():
        add(f"especialidade:{name}", str(domain.get("method", "")))
    from ..intents import _HELP
    from ..directives import as_training_text

    add("ajuda", _HELP)
    add("diretrizes", as_training_text())

    knowledge = cfg.root / "data" / "treinamento" / "knowledge.json"
    if knowledge.is_file():
        try:
            items = json.loads(knowledge.read_text(encoding="utf-8") or "[]")
        except json.JSONDecodeError:
            items = []
        for item in items:
            rules = "\n".join(f"- {rule}" for rule in item.get("rules", []))
            add(f"aprendido:{item.get('topic', '')}", f"{item.get('title', '')}\n{item.get('summary', '')}\n{rules}")

    if corpus_dir.is_dir():
        from ..documents import DocumentError, read_path

        for path in sorted(corpus_dir.rglob("*")):
            if not path.is_file() or path.suffix.lower() == ".jsonl":
                continue
            try:
                add(str(path.relative_to(cfg.root) if path.is_relative_to(cfg.root) else path),
                    read_path(path, max_chars=_MAX_FILE_CHARS))
            except (DocumentError, OSError, ValueError):
                continue
    return texts


def _custom_dialogues(corpus_dir: Path, stats: Stats) -> list[Doc]:
    docs: list[Doc] = []
    if not corpus_dir.is_dir():
        return docs
    for path in sorted(corpus_dir.rglob("*.jsonl")):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            user, answer = str(item.get("user", "")).strip(), str(item.get("assistant", "")).strip()
            if user and answer:
                docs.append(Doc([("<|bos|>", False), *turn_pieces(user, "<|assistant|>", answer), ("<|eos|>", False)]))
                stats.custom_dialogues += 1
    return docs


def _usage_dialogues(cfg, nlu, stats: Stats) -> list[Doc]:
    """O que o Infinite aprendeu no uso (`learning.py`) entra no treino da LLM.

    Frases confirmadas e atalhos ensinados viram diálogos frase → chamada, para a
    LLM própria também passar a entendê-los.
    """
    from ..intents import Reject, expand_shorthand, prepare
    from ..learning import DB_NAME, Learner, settings

    data_dir = getattr(cfg, "data_dir", None)
    if data_dir is None or not (Path(data_dir) / DB_NAME).is_file():
        return []
    learner = Learner.for_dir(Path(data_dir), settings(cfg)["confirmations"])
    if learner is None:
        return []
    calls: list[tuple[str, str, dict[str, Any]]] = []
    for phrase, name in learner.active():
        intent = nlu.by_name.get(name)
        if intent is None:
            continue
        found = nlu.parse(phrase)
        if found.intent == name:
            args = found.args
        else:
            original, folded = prepare(expand_shorthand(phrase))
            try:
                args = dict(intent.build({}, original, folded, nlu.root))
            except Reject:
                args = {}
        calls.append((phrase, name, args))
    for phrase, target in learner.aliases():
        found = nlu.parse(target)
        if found.intent and not found.is_chat:
            calls.append((phrase, found.intent, found.args))
    docs = []
    for phrase, name, args in calls:
        docs.append(Doc([("<|bos|>", False), *turn_pieces(phrase, "<|call|>", call_json(name, args)), ("<|eos|>", False)]))
        stats.custom_dialogues += 1
    if docs:
        stats.sources.append("aprendido no uso")
    return docs


_JOURNAL_HEAD = re.compile(r"^## \d{2}:\d{2}:\d{2} — (?P<who>.+?)\s*$", re.M)
_JOURNAL_TOOL = re.compile(r"^ferramenta · `(?P<name>[\w.]+)`")
_JOURNAL_ARGS = re.compile(r"argumentos:\s*```json\s*(?P<json>\{.*?\})\s*```", re.S)
_BAD_ANSWER = ("erro", "⛔", "não entendi", "nao entendi", "bloqueado")


def journal_turns(text: str) -> list[tuple[str, str, Any]]:
    """Pares reais do diário: (fala sua, "call" ou "assistant", chamada ou resposta).

    Pedido que rodou uma ferramenta com sucesso vira frase → chamada (o que a LLM
    própria deveria ter escolhido); pedido respondido sem ferramenta vira frase →
    resposta. Erros, recusas e respostas vazias ficam de fora.
    """
    heads = list(_JOURNAL_HEAD.finditer(text))
    sections = []
    for index, head in enumerate(heads):
        end = heads[index + 1].start() if index + 1 < len(heads) else len(text)
        sections.append((head.group("who"), text[head.end():end].strip()))
    pairs: list[tuple[str, str, Any]] = []
    user: str | None = None
    calls: list[tuple[str, dict[str, Any]]] = []
    failed = False
    for who, body in sections:
        if who == "você":
            user, calls, failed = body.strip(), [], False
            continue
        if user is None:
            continue
        tool = _JOURNAL_TOOL.match(who)
        if tool:
            if "**status:** ok" not in body:
                failed = True
                continue
            found = _JOURNAL_ARGS.search(body)
            try:
                args = json.loads(found.group("json")) if found else {}
            except json.JSONDecodeError:
                failed = True
                continue
            calls.append((tool.group("name"), args))
            continue
        if who == "infinite":
            answer = body.strip()
            if failed or not answer or not user or answer.lower().startswith(_BAD_ANSWER):
                pass
            elif len(calls) == 1:
                pairs.append((user, "call", calls[0]))
            elif not calls and len(answer) <= _MAX_DOC_CHARS:
                pairs.append((user, "assistant", answer))
            user = None
    return pairs


def _journal_dialogues(cfg, stats: Stats) -> list[Doc]:
    """Conversas reais do diário (só com `[train] include_journal = true`)."""
    journal_dir = Path(getattr(cfg, "journal_dir", "") or "")
    if not journal_dir.is_dir():
        return []
    docs: list[Doc] = []
    def pieces_for(user: str, kind: str, value: Any, train: bool) -> list[Piece]:
        if kind == "call":
            return turn_pieces(user, "<|call|>", call_json(*value), train)
        return turn_pieces(user, "<|assistant|>", value, train)

    for path in sorted(journal_dir.glob("*.md")):
        previous: list[Piece] = []
        for user, kind, value in journal_turns(path.read_text(encoding="utf-8", errors="replace")):
            # A troca anterior vai junto, sem treino: "daqui a 2 horas" só faz sentido com ela.
            docs.append(Doc([("<|bos|>", False), *previous, *pieces_for(user, kind, value, True), ("<|eos|>", False)]))
            previous = pieces_for(user, kind, value, False)
    stats.journal_dialogues = len(docs)
    if docs:
        stats.sources.append("diálogos do diário")
    return docs


def build(cfg, nlu, rng: random.Random, per_intent: int, corpus_dir: Path, include_journal: bool) -> tuple[list[Doc], Stats]:
    stats = Stats()
    texts = _knowledge_texts(cfg, include_journal, corpus_dir, stats)
    docs = dialogues(nlu, per_intent, rng, texts)
    stats.dialogues = len(docs)
    docs += _custom_dialogues(corpus_dir, stats) * 5
    docs += _usage_dialogues(cfg, nlu, stats) * 5
    if include_journal:
        docs += _journal_dialogues(cfg, stats) * 5
    for text in texts:
        for chunk in _chunks(text):
            docs.append(Doc([("<|bos|>", False), (chunk, True), ("<|eos|>", False)], kind="conhecimento"))
            stats.knowledge_docs += 1
            stats.knowledge_chars += len(chunk)
    rng.shuffle(docs)
    return docs, stats


def plain(doc: Doc) -> str:
    return "".join(text for text, _ in doc.pieces)


def encode(docs: list[Doc], tokenizer: Tokenizer) -> tuple[list[int], list[int]]:
    """Tokens e máscara de perda (1 = o modelo aprende a prever este token)."""
    ids: list[int] = []
    mask: list[int] = []
    for doc in docs:
        for text, train in doc.pieces:
            if text in tokenizer.special_ids:
                piece = [tokenizer.special_ids[text]]
            else:
                piece = tokenizer.encode(text, specials=False)
            ids.extend(piece)
            mask.extend([1 if train else 0] * len(piece))
    return ids, mask


def prompt_ids(tokenizer: Tokenizer, history: list[tuple[str, str]], user: str, budget: int) -> list[int]:
    """Prompt no formato do treino, descartando os turnos mais antigos se não couber."""
    current = tokenizer.encode("<|user|>") + tokenizer.encode(user, specials=False) + tokenizer.encode("<|end|>")
    bos = [tokenizer.id("<|bos|>")]
    turns: list[list[int]] = []
    for past_user, past_answer in history:
        turns.append(
            tokenizer.encode("<|user|>")
            + tokenizer.encode(past_user, specials=False)
            + tokenizer.encode("<|end|><|assistant|>")
            + tokenizer.encode(past_answer[:300], specials=False)
            + tokenizer.encode("<|end|>")
        )
    while turns and len(bos) + sum(map(len, turns)) + len(current) > budget:
        turns.pop(0)
    prompt = bos + [token for turn in turns for token in turn] + current
    return prompt[-budget:]
