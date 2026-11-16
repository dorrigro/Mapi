"""Tokenizer BPE em nível de bytes, treinado no corpus do próprio Infinite.

Qualquer texto vira tokens (no pior caso, um por byte), então nada é
"desconhecido". As fusões mais frequentes do corpus viram tokens próprios.
"""

from __future__ import annotations

import heapq
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

SPECIALS = ["<|pad|>", "<|bos|>", "<|eos|>", "<|user|>", "<|assistant|>", "<|call|>", "<|end|>"]
_SPECIAL_RE = re.compile("(" + "|".join(re.escape(token) for token in SPECIALS) + ")")
_PRETOKEN = re.compile(r" ?[^\W\d_]+| ?\d{1,3}| ?(?:[^\s\w]|_)+|\s+(?!\S)|\s+|[\s\S]")


def _merge(word: list[int], pair: tuple[int, int], new_id: int) -> list[int]:
    out: list[int] = []
    index = 0
    while index < len(word):
        if index + 1 < len(word) and word[index] == pair[0] and word[index + 1] == pair[1]:
            out.append(new_id)
            index += 2
        else:
            out.append(word[index])
            index += 1
    return out


class Tokenizer:
    def __init__(self, merges: list[tuple[int, int]]):
        self.merges = [tuple(pair) for pair in merges]
        self.special_ids = {token: 256 + index for index, token in enumerate(SPECIALS)}
        self.first_merge_id = 256 + len(SPECIALS)
        self.ranks = {pair: index for index, pair in enumerate(self.merges)}
        self.vocab: dict[int, bytes] = {index: bytes([index]) for index in range(256)}
        for token, index in self.special_ids.items():
            self.vocab[index] = token.encode("utf-8")
        for index, (left, right) in enumerate(self.merges):
            self.vocab[self.first_merge_id + index] = self.vocab[left] + self.vocab[right]
        self._cache: dict[str, list[int]] = {}

    @property
    def vocab_size(self) -> int:
        return self.first_merge_id + len(self.merges)

    def id(self, special: str) -> int:
        return self.special_ids[special]

    # ------------------------------------------------------------ treino
    @classmethod
    def train(cls, texts: list[str], vocab_size: int) -> "Tokenizer":
        counts: Counter[bytes] = Counter()
        for text in texts:
            for part in _SPECIAL_RE.split(text):
                if part and part not in SPECIALS:
                    counts.update(piece.encode("utf-8") for piece in _PRETOKEN.findall(part))
        words = [list(piece) for piece in counts]
        freqs = list(counts.values())
        pair_counts: Counter[tuple[int, int]] = Counter()
        where: dict[tuple[int, int], set[int]] = defaultdict(set)
        for index, word in enumerate(words):
            for pair in zip(word, word[1:]):
                pair_counts[pair] += freqs[index]
                where[pair].add(index)
        heap = [(-count, pair) for pair, count in pair_counts.items()]
        heapq.heapify(heap)

        merges: list[tuple[int, int]] = []
        next_id = 256 + len(SPECIALS)
        while next_id < vocab_size and heap:
            negative, pair = heapq.heappop(heap)
            if pair_counts.get(pair, 0) != -negative or -negative < 2:
                if pair_counts.get(pair, 0) >= 2 and pair_counts[pair] != -negative:
                    heapq.heappush(heap, (-pair_counts[pair], pair))
                continue
            merges.append(pair)
            touched: set[tuple[int, int]] = set()
            for index in list(where.pop(pair, ())):
                word, freq = words[index], freqs[index]
                for old in zip(word, word[1:]):
                    pair_counts[old] -= freq
                    touched.add(old)
                new_word = _merge(word, pair, next_id)
                old_pairs = set(zip(word, word[1:]))
                new_pairs = set(zip(new_word, new_word[1:]))
                for gone in old_pairs - new_pairs:
                    where[gone].discard(index)
                for new in zip(new_word, new_word[1:]):
                    pair_counts[new] += freq
                    where[new].add(index)
                    touched.add(new)
                words[index] = new_word
            pair_counts.pop(pair, None)
            for item in touched:
                count = pair_counts.get(item, 0)
                if count <= 0:
                    pair_counts.pop(item, None)
                elif item != pair:
                    heapq.heappush(heap, (-count, item))
            next_id += 1
        return cls(merges)

    # ------------------------------------------------------ codificação
    def _encode_piece(self, piece: str) -> list[int]:
        cached = self._cache.get(piece)
        if cached is not None:
            return cached
        ids = list(piece.encode("utf-8"))
        while len(ids) >= 2:
            best = min(
                ((self.ranks.get(pair, 1 << 30), position) for position, pair in enumerate(zip(ids, ids[1:]))),
                default=(1 << 30, -1),
            )
            if best[0] == 1 << 30:
                break
            pair = self.merges[best[0]]
            ids = _merge(ids, pair, self.first_merge_id + best[0])
        if len(self._cache) < 200_000:
            self._cache[piece] = ids
        return ids

    def encode(self, text: str, specials: bool = True) -> list[int]:
        ids: list[int] = []
        parts = _SPECIAL_RE.split(text) if specials else [text]
        for part in parts:
            if not part:
                continue
            if specials and part in self.special_ids:
                ids.append(self.special_ids[part])
                continue
            for piece in _PRETOKEN.findall(part):
                ids.extend(self._encode_piece(piece))
        return ids

    def decode(self, ids: list[int], skip_special: bool = True) -> str:
        data = b"".join(
            self.vocab.get(index, b"")
            for index in ids
            if not (skip_special and 256 <= index < self.first_merge_id)
        )
        return data.decode("utf-8", errors="replace")

    # ------------------------------------------------------------ disco
    def save(self, path: Path) -> None:
        path.write_text(
            json.dumps({"version": 1, "specials": SPECIALS, "merges": self.merges}),
            encoding="utf-8",
        )

    @classmethod
    def load(cls, path: Path) -> "Tokenizer":
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("specials") != SPECIALS:
            raise ValueError("tokenizer salvo com tokens especiais diferentes; treine de novo")
        return cls([tuple(pair) for pair in data["merges"]])
