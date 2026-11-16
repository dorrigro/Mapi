"""Busca vetorial própria na memória e no que o Infinite estudou (Fase 7).

Sem modelo de embedding de terceiros. Duas camadas, as duas feitas aqui:

1. vetor do texto: TF-IDF de palavras sem acento + trigramas de letras, comparado
   por cosseno. Acha flexões e erros de digitação que a FTS5 perde
   ("econômica" ↔ "economia", "Coritba" ↔ "Coritiba");
2. vetores de palavras treinados neste PC (`train_word_vectors`): coocorrência
   nos textos do projeto → PPMI → SVD no PyTorch. Servem para expandir a consulta
   com palavras vizinhas ("carro" → "veículo"), com peso menor que o da palavra
   pedida. Sem o arquivo treinado, a camada 1 trabalha sozinha.

Não é embedding neural de frases: palavras que os textos deste PC nunca
aproximaram continuam distantes. O resultado é sempre um texto gravado, nunca
um texto gerado.
"""

from __future__ import annotations

import json
import math
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

from .websearch import _terms

VECTORS_FILE = "vetores.pt"
VECTORS_META = "vetores.json"
_TRIGRAM_WEIGHT = 0.35
_EXPANSION_WEIGHT = 0.5
_NEIGHBOUR_FLOOR = 0.55
DEFAULT_FLOOR = 0.14


def features(terms: Iterable[str]) -> Counter[str]:
    feats: Counter[str] = Counter()
    for term in terms:
        feats["w:" + term] += 1
        padded = f"^{term}$"
        for start in range(len(padded) - 2):
            feats["t:" + padded[start:start + 3]] += _TRIGRAM_WEIGHT
    return feats


# ------------------------------------------------------- vetores de palavras


class WordVectors:
    """Vizinhança entre palavras, aprendida dos textos deste PC."""

    def __init__(self, words: list[str], matrix: Any):
        self.words = words
        self.index = {word: position for position, word in enumerate(words)}
        self.matrix = matrix

    def neighbours(self, word: str, limit: int = 3, floor: float = _NEIGHBOUR_FLOOR) -> list[tuple[str, float]]:
        position = self.index.get(word)
        if position is None:
            return []
        scores = self.matrix @ self.matrix[position]
        scores[position] = -1.0
        values, indices = scores.topk(min(limit, len(self.words) - 1))
        return [
            (self.words[int(i)], round(float(v), 4))
            for v, i in zip(values.tolist(), indices.tolist())
            if v >= floor
        ]

    def save(self, directory: Path, meta: dict[str, Any]) -> None:
        import torch

        directory.mkdir(parents=True, exist_ok=True)
        torch.save({"words": self.words, "matrix": self.matrix.half()}, directory / VECTORS_FILE)
        (directory / VECTORS_META).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, directory: Path) -> "WordVectors | None":
        path = Path(directory) / VECTORS_FILE
        if not path.is_file():
            return None
        try:
            import torch

            data = torch.load(path, map_location="cpu", weights_only=True)
            return cls(list(data["words"]), data["matrix"].float())
        except Exception:  # noqa: BLE001 — arquivo ruim: segue só com a camada lexical
            return None

    @classmethod
    def train(
        cls, texts: Iterable[str], dim: int = 96, vocab: int = 6000, window: int = 4, min_count: int = 3
    ) -> "WordVectors":
        import torch

        docs = [_terms(text) for text in texts]
        counts = Counter(term for doc in docs for term in doc)
        words = [word for word, count in counts.most_common(vocab) if count >= min_count]
        if len(words) < 20:
            raise ValueError("texto insuficiente para treinar vetores de palavras")
        index = {word: position for position, word in enumerate(words)}
        size = len(words)
        gap = [size] * window  # separa documentos e palavras fora do vocabulário
        ids: list[int] = []
        for doc in docs:
            ids.extend(index.get(term, size) for term in doc)
            ids.extend(gap)
        stream = torch.tensor(ids, dtype=torch.long)
        cooc = torch.zeros((size + 1) * (size + 1), dtype=torch.float32)
        for distance in range(1, window + 1):
            pairs = stream[:-distance] * (size + 1) + stream[distance:]
            cooc += torch.bincount(pairs, minlength=cooc.numel()).float() / distance
        cooc = cooc.view(size + 1, size + 1)[:size, :size]
        cooc = cooc + cooc.T
        total = cooc.sum().clamp_min(1.0)
        rows = cooc.sum(dim=1, keepdim=True).clamp_min(1e-9)
        columns = cooc.sum(dim=0, keepdim=True).pow(0.75)
        columns = columns / columns.sum().clamp_min(1e-9)
        ppmi = torch.log((cooc / rows) / columns.clamp_min(1e-12) + 1e-12).clamp_min(0.0)
        ppmi[cooc == 0] = 0.0
        del cooc, total
        rank = min(dim, size - 1)
        u, s, _ = torch.svd_lowrank(ppmi, q=rank, niter=4)
        matrix = torch.nn.functional.normalize(u * s.sqrt(), dim=1)
        return cls(words, matrix)


_LOADED: dict[str, tuple[float, WordVectors | None]] = {}


def vectors_dir(data_dir: Path) -> Path:
    return Path(data_dir) / "modelos" / "vetores"


def word_vectors(data_dir: Path | None) -> WordVectors | None:
    """Vetores treinados, recarregados só quando o arquivo muda."""
    if data_dir is None:
        return None
    path = vectors_dir(data_dir) / VECTORS_FILE
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return None
    cached = _LOADED.get(str(path))
    if cached and cached[0] == stamp:
        return cached[1]
    loaded = WordVectors.load(path.parent)
    _LOADED[str(path)] = (stamp, loaded)
    return loaded


def train_word_vectors(cfg) -> dict[str, Any]:
    """Treina os vetores com os mesmos textos do corpus da LLM e os fatos da memória."""
    from .lm.corpus import Stats, _knowledge_texts

    started = time.time()
    settings = cfg.brain.training
    texts = _knowledge_texts(cfg, settings.include_journal, Path(settings.corpus_dir), Stats())
    try:
        from .memory import Memory

        memory = Memory(cfg.memory_path)
        texts.extend(text for _, text in memory.all_facts())
        memory.close()
    except Exception:  # noqa: BLE001 — memória ausente não impede o treino
        pass
    model = WordVectors.train(texts)
    meta = {
        "words": len(model.words),
        "dim": int(model.matrix.shape[1]),
        "texts": len(texts),
        "trained_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "seconds": round(time.time() - started, 1),
    }
    model.save(vectors_dir(cfg.data_dir), meta)
    return meta


# ------------------------------------------------------------------ índice


class VectorIndex:
    """Cosseno TF-IDF (palavras + trigramas) com índice invertido."""

    def __init__(self, texts: list[str], vectors: WordVectors | None = None):
        self.texts = texts
        self.vectors = vectors
        samples = [features(_terms(text)) for text in texts]
        frequency: Counter[str] = Counter()
        for feats in samples:
            frequency.update(feats.keys())
        total = len(samples)
        self.idf = {feat: math.log((1 + total) / (1 + count)) + 1.0 for feat, count in frequency.items()}
        self.postings: dict[str, list[tuple[int, float]]] = defaultdict(list)
        for position, feats in enumerate(samples):
            for feat, weight in self._normalized(feats).items():
                self.postings[feat].append((position, weight))

    def _normalized(self, feats: dict[str, float]) -> dict[str, float]:
        # log(1 + tf): texto longo que repete a palavra não ganha de um curto que a diz uma vez.
        weights = {
            feat: math.log1p(count) * self.idf[feat] for feat, count in feats.items() if feat in self.idf
        }
        norm = math.sqrt(sum(value * value for value in weights.values())) or 1.0
        return {feat: value / norm for feat, value in weights.items()}

    def expand(self, query: str) -> list[tuple[str, float]]:
        """Palavras vizinhas das da consulta, segundo os vetores treinados."""
        if self.vectors is None:
            return []
        terms = _terms(query)
        seen = set(terms)
        extra: list[tuple[str, float]] = []
        for term in terms:
            for word, score in self.vectors.neighbours(term):
                if word not in seen:
                    seen.add(word)
                    extra.append((word, score))
        return extra

    def search(self, query: str, limit: int = 6, floor: float = DEFAULT_FLOOR) -> list[tuple[int, float]]:
        terms = _terms(query)
        if not terms or not self.texts:
            return []
        feats: dict[str, float] = dict(features(terms))
        for word, score in self.expand(query):
            for feat, count in features([word]).items():
                feats[feat] = feats.get(feat, 0.0) + count * _EXPANSION_WEIGHT * score
        scores: dict[int, float] = defaultdict(float)
        for feat, weight in self._normalized(feats).items():
            for position, other in self.postings.get(feat, ()):
                scores[position] += weight * other
        ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
        return [(position, round(score, 4)) for position, score in ranked[:limit] if score >= floor]


# --------------------------------------------------- memória e conhecimento

_INDEXES: dict[str, tuple[Any, VectorIndex]] = {}


def _cached(key: str, stamp: Any, texts_of, vectors: WordVectors | None) -> VectorIndex:
    stamp = (stamp, id(vectors))
    cached = _INDEXES.get(key)
    if cached and cached[0] == stamp:
        return cached[1]
    index = VectorIndex(list(texts_of()), vectors)
    _INDEXES[key] = (stamp, index)
    return index


def memory_hits(
    memory: Any, query: str, limit: int = 6, data_dir: Path | None = None, floor: float = DEFAULT_FLOOR
) -> list[tuple[str, float]]:
    """Fatos da memória mais próximos da consulta (texto, pontuação)."""
    if memory is None or not hasattr(memory, "all_facts"):
        return []
    facts = memory.all_facts()
    if not facts:
        return []
    index = _cached(
        f"memoria:{id(memory)}",
        (len(facts), facts[-1][0]),
        lambda: [text for _, text in facts],
        word_vectors(data_dir),
    )
    return [(index.texts[position], score) for position, score in index.search(query, limit, floor)]


def knowledge_hits(
    items: list[Any], query: str, limit: int = 6, data_dir: Path | None = None, floor: float = 0.2
) -> list[tuple[Any, float]]:
    """Itens que o `train_from_web` estudou, por proximidade com a consulta."""
    if not items:
        return []
    index = _cached(
        f"treino:{id(items)}",
        len(items),
        # O tema e o título dizem do que o item trata; o resumo longo só dilui o cosseno.
        lambda: [" ".join([item.topic, item.title, item.summary[:240]]) for item in items],
        word_vectors(data_dir),
    )
    return [(items[position], score) for position, score in index.search(query, limit, floor)]
