"""Treino da LLM do Infinite do zero, na GPU do PC (ou na CPU, bem mais devagar).

1. monta o corpus (`corpus.build`) e treina o tokenizer BPE nele;
2. treina o transformer prevendo só as respostas/chamadas dos diálogos e o texto
   de conhecimento, com AdamW, aquecimento + cosseno e bf16 na GPU;
3. guarda o melhor checkpoint pela perda de validação e mede o acerto em
   frases que o modelo não viu (intenção e argumentos exatos).

Ctrl+C interrompe com segurança: o melhor checkpoint até ali é mantido.
"""

from __future__ import annotations

import json
import math
import os
import random
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from . import CHECKPOINT, FORMAT, NONE, SIZES, TOKENIZER
from . import corpus as corpus_mod
from .tokenizer import Tokenizer

Progress = Callable[[dict[str, Any]], None]
META = "meta.json"


def pick_device(setting: str = "auto") -> str:
    import torch

    if setting == "cpu":
        return "cpu"
    if torch.cuda.is_available():
        return "cuda"
    if setting == "cuda":
        raise RuntimeError("device = cuda, mas o PyTorch não encontrou GPU CUDA")
    return "cpu"


def _atomic(path: Path, write: Callable[[Path], None]) -> None:
    temporary = path.with_name(path.name + ".tmp")
    write(temporary)
    os.replace(temporary, path)


def save(directory: Path, model, tokenizer: Tokenizer, meta: dict[str, Any]) -> None:
    import torch

    directory.mkdir(parents=True, exist_ok=True)
    state = {key: value.detach().to("cpu").clone() for key, value in model.state_dict().items()}
    checkpoint = {"format": FORMAT, "version": 1, "config": model.config.to_dict(), "state": state}
    _atomic(directory / CHECKPOINT, lambda path: torch.save(checkpoint, path))
    _atomic(directory / TOKENIZER, tokenizer.save)
    _atomic(
        directory / META,
        lambda path: path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"),
    )


def read_meta(directory: Path) -> dict[str, Any] | None:
    path = directory / META
    if not (path.is_file() and (directory / CHECKPOINT).is_file() and (directory / TOKENIZER).is_file()):
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


class _Batches:
    """Janelas de `block_size` tokens que começam sempre num início de documento."""

    def __init__(self, ids, mask, starts, block_size: int, batch_size: int, device: str, generator):
        import torch

        self.ids = torch.tensor(ids, dtype=torch.long)
        self.mask = torch.tensor(mask, dtype=torch.uint8)
        limit = len(ids) - block_size - 1
        usable = [start for start in starts if start <= limit] or [0]
        self.starts = torch.tensor(usable, dtype=torch.long)
        self.block_size = block_size
        self.batch_size = batch_size
        self.device = device
        self.generator = generator
        self.offsets = torch.arange(block_size + 1)

    def __call__(self):
        import torch

        chosen = self.starts[torch.randint(len(self.starts), (self.batch_size,), generator=self.generator)]
        index = chosen[:, None] + self.offsets[None, :]
        tokens = self.ids[index]
        mask = self.mask[index[:, 1:]]
        x, y = tokens[:, :-1], tokens[:, 1:]
        if self.device == "cuda":
            return (
                x.pin_memory().to("cuda", non_blocking=True),
                y.pin_memory().to("cuda", non_blocking=True),
                mask.pin_memory().to("cuda", non_blocking=True),
            )
        return x, y, mask


def _optimizer(model, learning_rate: float, device: str):
    import torch

    decay = [parameter for parameter in model.parameters() if parameter.requires_grad and parameter.dim() >= 2]
    no_decay = [parameter for parameter in model.parameters() if parameter.requires_grad and parameter.dim() < 2]
    groups = [{"params": decay, "weight_decay": 0.1}, {"params": no_decay, "weight_decay": 0.0}]
    extra = {"fused": True} if device == "cuda" else {}
    return torch.optim.AdamW(groups, lr=learning_rate, betas=(0.9, 0.95), eps=1e-8, **extra)


def _learning_rate(step: int, steps: int, warmup: int, peak: float) -> float:
    if step < warmup:
        return peak * (step + 1) / warmup
    progress = min(1.0, (step - warmup) / max(1, steps - warmup))
    return peak * (0.1 + 0.9 * 0.5 * (1 + math.cos(math.pi * progress)))


def evaluate(model, tokenizer: Tokenizer, items: list[tuple[str, str, dict]], max_new_tokens: int = 160) -> dict[str, Any]:
    """Acerto de intenção e de chamada completa (nome + argumentos idênticos)."""
    from ..engine import LLMError, answer

    intent_hits = exact_hits = 0
    misses: list[dict[str, Any]] = []
    for user, name, args in items:
        try:
            reply = answer(model, tokenizer, [], user, max_new_tokens=max_new_tokens)
        except LLMError as exc:
            reply = None
            got = f"inválido: {exc}"
        else:
            got = reply.name if reply.kind == "call" else f"texto: {reply.text[:60]}"
        if reply is not None and reply.kind == "call" and reply.name == name:
            intent_hits += 1
            if reply.arguments == args:
                exact_hits += 1
                continue
            got = f"{reply.name} {json.dumps(reply.arguments, ensure_ascii=False)[:120]}"
        if len(misses) < 15:
            misses.append({"frase": user, "esperado": name, "obtido": got})
    total = max(1, len(items))
    return {
        "frases": len(items),
        "intencao": round(intent_hits / total, 4),
        "exata": round(exact_hits / total, 4),
        "erros": misses,
    }


def train(
    cfg,
    *,
    steps: int | None = None,
    size: str | None = None,
    on_progress: Progress | None = None,
    eval_per_intent: int = 3,
) -> dict[str, Any]:
    import torch

    from ..nlu import NLU
    from .model import InfiniteLM, LMConfig

    settings = cfg.brain.training
    settings = replace(settings, steps=steps or settings.steps, size=(size or settings.size).lower())
    if settings.size not in SIZES:
        raise ValueError(f"tamanho inválido: {settings.size} (use {', '.join(SIZES)})")
    report = on_progress or (lambda event: None)
    started = time.time()
    rng = random.Random(settings.seed)
    torch.manual_seed(settings.seed)
    device = pick_device(cfg.brain.device)

    nlu = NLU(cfg.identity, cfg.root, seed=settings.seed)
    report({"stage": "corpus", "intents": len(nlu.intents)})
    docs, stats = corpus_mod.build(
        cfg, nlu, rng, settings.samples_per_intent, settings.corpus_dir, settings.include_journal
    )
    report({"stage": "tokenizer", "docs": len(docs), **stats.to_dict()})
    tokenizer = Tokenizer.train([corpus_mod.plain(doc) for doc in docs], settings.vocab_size)

    split = max(1, int(len(docs) * 0.95))
    train_ids, train_mask = corpus_mod.encode(docs[:split], tokenizer)
    val_ids, val_mask = corpus_mod.encode(docs[split:], tokenizer)
    block_size = settings.block_size
    while len(val_ids) < block_size + 2:
        val_ids, val_mask = val_ids + train_ids[: block_size + 2], val_mask + train_mask[: block_size + 2]
    bos = tokenizer.id("<|bos|>")
    generator = torch.Generator().manual_seed(settings.seed)
    train_batches = _Batches(
        train_ids, train_mask, [i for i, t in enumerate(train_ids) if t == bos],
        block_size, settings.batch_size, device, generator,
    )
    val_batches = _Batches(
        val_ids, val_mask, [i for i, t in enumerate(val_ids) if t == bos],
        block_size, settings.batch_size, device, generator,
    )

    config = LMConfig.sized(settings.size, tokenizer.vocab_size, block_size, settings.dropout)
    model = InfiniteLM(config).to(device)
    optimizer = _optimizer(model, settings.learning_rate, device)
    use_bf16 = device == "cuda" and torch.cuda.is_bf16_supported()
    autocast = (
        (lambda: torch.autocast("cuda", dtype=torch.bfloat16))
        if use_bf16
        else (lambda: torch.autocast(device, enabled=False))
    )
    report({
        "stage": "model",
        "device": device,
        "parameters": model.parameter_count(),
        "vocab_size": tokenizer.vocab_size,
        "train_tokens": len(train_ids),
        "val_tokens": len(val_ids),
        "steps": settings.steps,
        "size": settings.size,
    })

    @torch.no_grad()
    def validation_loss(batches: int = 12) -> float:
        model.eval()
        total = 0.0
        for _ in range(batches):
            x, y, mask = val_batches()
            with autocast():
                _, loss = model(x, y, mask)
            total += float(loss)
        model.train()
        return total / batches

    meta: dict[str, Any] = {
        "format": FORMAT,
        "size": settings.size,
        "parameters": model.parameter_count(),
        "vocab_size": tokenizer.vocab_size,
        "block_size": block_size,
        "tokens": len(train_ids) + len(val_ids),
        "intents": len(nlu.intents),
        "corpus": stats.to_dict(),
        "device": device,
        "steps": settings.steps,
    }
    best = float("inf")
    best_state = None
    running = None
    step = 0
    interrupted = False
    model.train()
    try:
        for step in range(settings.steps):
            for group in optimizer.param_groups:
                group["lr"] = _learning_rate(step, settings.steps, settings.warmup_steps, settings.learning_rate)
            x, y, mask = train_batches()
            with autocast():
                _, loss = model(x, y, mask)
            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            value = float(loss.detach())
            running = value if running is None else 0.95 * running + 0.05 * value
            last = step + 1 == settings.steps
            if (step + 1) % settings.eval_every == 0 or last:
                val = validation_loss()
                improved = val < best
                if improved:
                    best = val
                    best_state = {key: tensor.detach().to("cpu").clone() for key, tensor in model.state_dict().items()}
                    meta.update(step=step + 1, val_loss=round(val, 4), train_loss=round(running, 4))
                report({
                    "stage": "train",
                    "step": step + 1,
                    "steps": settings.steps,
                    "train_loss": round(running, 4),
                    "val_loss": round(val, 4),
                    "best": improved,
                    "lr": optimizer.param_groups[0]["lr"],
                    "seconds": round(time.time() - started, 1),
                })
    except KeyboardInterrupt:
        interrupted = True
        report({"stage": "interrupted", "step": step})

    if best_state is None:
        best_state = {key: tensor.detach().to("cpu").clone() for key, tensor in model.state_dict().items()}
        meta.update(step=step, val_loss=None, train_loss=round(running, 4) if running is not None else None)
    model.load_state_dict(best_state)
    model.eval()

    report({"stage": "eval"})
    eval_rng = random.Random(settings.seed + 1)
    words = corpus_mod.word_pool([])
    held_out = corpus_mod.samples(nlu, eval_per_intent, eval_rng, noise=0.5, words=words)
    held_out += [
        (text, NONE, {})
        for text in corpus_mod.negatives(nlu, max(0, len(held_out) // 10), eval_rng, words, [])
    ]
    meta["accuracy"] = evaluate(model, tokenizer, held_out, cfg.brain.max_new_tokens)
    meta["interrupted"] = interrupted
    meta["trained_at"] = datetime.now().isoformat(timespec="seconds")
    meta["seconds"] = round(time.time() - started, 1)
    save(cfg.brain.checkpoint_dir, model, tokenizer, meta)
    report({"stage": "done", **meta})
    return meta
