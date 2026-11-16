"""Inferência da LLM própria do Infinite, dentro do processo.

Carrega o checkpoint gerado por `infinite --train` (`data/modelos/infinite`):
pesos do `InfiniteLM` e o tokenizer BPE treinado no mesmo corpus. Nada de
modelo pré-treinado, servidor ou API: se ainda não houver checkpoint, o
Infinite funciona só com o entendimento por regras + classificador (`nlu.py`).

O modelo responde em um de dois formatos, aprendidos no treino:

    <|call|>{"name": "calc", "arguments": {"expression": "2+2"}}<|end|>
    <|assistant|>texto livre<|end|>
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .lm import CHECKPOINT, FORMAT, NONE, TOKENIZER

__all__ = ["NONE", "InfiniteEngine", "LLMError", "Reply", "answer", "parse_reply"]


class LLMError(RuntimeError):
    pass


@dataclass
class Reply:
    kind: str
    name: str = ""
    arguments: dict[str, Any] = field(default_factory=dict)
    text: str = ""
    raw: str = ""
    confidence: float = 1.0


def decision_confidence(tokenizer, tokens: list[int], scores: list[float]) -> float:
    """Probabilidade do trecho que decide: o papel e, numa chamada, o nome da ferramenta.

    É o menor valor entre esses tokens; os argumentos ficam de fora (são
    conferidos contra a frase do usuário em `llm.Brain`).
    """
    if not scores:
        return 0.0
    if tokens and tokens[0] == tokenizer.id("<|call|>"):
        for end in range(2, len(tokens) + 1):
            if '"arguments"' in tokenizer.decode(tokens[1:end]):
                return min(scores[:end])
    return min(scores[: min(len(scores), 4)])


def parse_reply(tokenizer, tokens: list[int]) -> Reply:
    """Interpreta a saída gerada: papel no primeiro token, conteúdo até <|end|>."""
    if not tokens:
        raise LLMError("o modelo não gerou nada")
    role = tokens[0]
    body: list[int] = []
    for token in tokens[1:]:
        if token in (tokenizer.id("<|end|>"), tokenizer.id("<|eos|>")):
            break
        body.append(token)
    else:
        raise LLMError("resposta cortada antes de <|end|> (aumente [brain].max_new_tokens)")
    raw = tokenizer.decode(body).strip()
    if role == tokenizer.id("<|assistant|>"):
        if not raw:
            raise LLMError("resposta vazia")
        return Reply("text", text=raw, raw=raw)
    if role != tokenizer.id("<|call|>"):
        raise LLMError("papel de resposta desconhecido")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LLMError(f"chamada com JSON inválido: {raw[:120]}") from exc
    name = data.get("name") if isinstance(data, dict) else None
    arguments = data.get("arguments", {}) if isinstance(data, dict) else None
    if not isinstance(name, str) or not name or not isinstance(arguments, dict):
        raise LLMError(f"chamada sem nome/argumentos: {raw[:120]}")
    return Reply("call", name=name, arguments=arguments, raw=raw)


def answer(
    model,
    tokenizer,
    history: list[tuple[str, str]],
    user: str,
    max_new_tokens: int = 160,
    temperature: float = 0.0,
    top_k: int = 0,
) -> Reply:
    from .lm.corpus import prompt_ids

    budget = model.config.block_size - min(max_new_tokens, model.config.block_size // 2)
    prompt = prompt_ids(tokenizer, history, user, budget)
    scores: list[float] = []
    tokens = model.generate(
        prompt,
        max_new_tokens,
        stop={tokenizer.id("<|end|>"), tokenizer.id("<|eos|>")},
        temperature=temperature,
        top_k=top_k,
        first={tokenizer.id("<|call|>"), tokenizer.id("<|assistant|>")},
        scores=scores,
    )
    reply = parse_reply(tokenizer, tokens)
    reply.confidence = decision_confidence(tokenizer, tokens, scores)
    return reply


class InfiniteEngine:
    """Carrega o checkpoint só no primeiro uso e o mantém em memória."""

    def __init__(self, settings):
        self.settings = settings
        self.directory = Path(settings.checkpoint_dir)
        self._model = None
        self._tokenizer = None
        self._device = None
        self._lock = threading.Lock()

    def available(self) -> bool:
        return (self.directory / CHECKPOINT).is_file() and (self.directory / TOKENIZER).is_file()

    def meta(self) -> dict[str, Any] | None:
        from .lm.train import read_meta

        return read_meta(self.directory)

    def status(self) -> dict[str, Any]:
        info: dict[str, Any] = {"trained": self.available(), "directory": str(self.directory)}
        try:
            import torch
        except ImportError as exc:
            info.update(ready=False, error=f"PyTorch ausente ({exc})")
            return info
        info["torch"] = torch.__version__
        info["cuda"] = torch.cuda.is_available()
        info["gpu"] = torch.cuda.get_device_name(0) if torch.cuda.is_available() else None
        meta = self.meta() or {}
        info.update(
            ready=info["trained"],
            size=meta.get("size"),
            parameters=meta.get("parameters"),
            step=meta.get("step"),
            val_loss=meta.get("val_loss"),
            accuracy=(meta.get("accuracy") or {}).get("exata"),
            trained_at=meta.get("trained_at"),
        )
        return info

    def _load(self):
        if self._model is not None:
            return self._model, self._tokenizer
        with self._lock:
            if self._model is not None:
                return self._model, self._tokenizer
            if not self.available():
                raise LLMError("a LLM do Infinite ainda não foi treinada (rode: infinite --train)")
            try:
                import torch

                from .lm.model import InfiniteLM, LMConfig
                from .lm.tokenizer import Tokenizer
                from .lm.train import pick_device

                device = pick_device(self.settings.device)
                checkpoint = torch.load(self.directory / CHECKPOINT, map_location=device, weights_only=True)
                if checkpoint.get("format") != FORMAT:
                    raise LLMError(f"{self.directory / CHECKPOINT} não é um checkpoint do Infinite")
                model = InfiniteLM(LMConfig(**checkpoint["config"]))
                model.load_state_dict(checkpoint["state"])
                model.to(device).eval()
                tokenizer = Tokenizer.load(self.directory / TOKENIZER)
            except LLMError:
                raise
            except Exception as exc:  # noqa: BLE001 — checkpoint corrompido ou incompatível
                raise LLMError(f"não consegui carregar a LLM do Infinite: {type(exc).__name__}: {exc}") from exc
            if tokenizer.vocab_size != model.config.vocab_size:
                raise LLMError("tokenizer e pesos não combinam; treine de novo (infinite --train)")
            self._model, self._tokenizer, self._device = model, tokenizer, device
            return model, tokenizer

    def reply(self, history: list[tuple[str, str]], user: str) -> Reply:
        model, tokenizer = self._load()
        try:
            import torch

            with torch.inference_mode():
                return answer(
                    model,
                    tokenizer,
                    history,
                    user,
                    max_new_tokens=self.settings.max_new_tokens,
                    temperature=self.settings.temperature,
                    top_k=self.settings.top_k,
                )
        except LLMError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise LLMError(f"a LLM do Infinite falhou ao gerar: {type(exc).__name__}: {exc}") from exc
