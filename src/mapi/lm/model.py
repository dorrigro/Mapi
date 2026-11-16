"""A LLM do Infinite: um transformer decoder escrito aqui e treinado do zero.

Arquitetura no estilo dos modelos atuais, em tamanho que cabe na GPU do PC:
embeddings ligados à saída, RMSNorm, atenção causal com RoPE e
`scaled_dot_product_attention`, e MLP SwiGLU.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

import torch
import torch.nn as nn
import torch.nn.functional as F

from . import SIZES


@dataclass
class LMConfig:
    vocab_size: int
    block_size: int = 512
    n_layer: int = 6
    n_head: int = 6
    n_embd: int = 384
    dropout: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def sized(cls, size: str, vocab_size: int, block_size: int, dropout: float = 0.0) -> "LMConfig":
        return cls(vocab_size=vocab_size, block_size=block_size, dropout=dropout, **SIZES[size])


class RMSNorm(nn.Module):
    def __init__(self, dim: int, eps: float = 1e-6):
        super().__init__()
        self.eps = eps
        self.weight = nn.Parameter(torch.ones(dim))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        norm = x.float().pow(2).mean(-1, keepdim=True).add(self.eps).rsqrt()
        return (x.float() * norm).type_as(x) * self.weight


def _rope(block_size: int, head_dim: int) -> tuple[torch.Tensor, torch.Tensor]:
    frequencies = 1.0 / (10000 ** (torch.arange(0, head_dim, 2).float() / head_dim))
    angles = torch.outer(torch.arange(block_size).float(), frequencies)
    return angles.cos(), angles.sin()


def _apply_rope(x: torch.Tensor, cos: torch.Tensor, sin: torch.Tensor) -> torch.Tensor:
    even, odd = x[..., 0::2], x[..., 1::2]
    rotated = torch.stack((even * cos - odd * sin, even * sin + odd * cos), dim=-1)
    return rotated.flatten(-2).type_as(x)


class Attention(nn.Module):
    def __init__(self, config: LMConfig):
        super().__init__()
        self.n_head = config.n_head
        self.head_dim = config.n_embd // config.n_head
        self.qkv = nn.Linear(config.n_embd, 3 * config.n_embd, bias=False)
        self.proj = nn.Linear(config.n_embd, config.n_embd, bias=False)
        self.dropout = config.dropout

    def forward(
        self, x: torch.Tensor, cos: torch.Tensor, sin: torch.Tensor, cache: dict | None = None
    ) -> torch.Tensor:
        batch, length, channels = x.shape
        q, k, v = self.qkv(x).split(channels, dim=2)
        q = q.view(batch, length, self.n_head, self.head_dim).transpose(1, 2)
        k = k.view(batch, length, self.n_head, self.head_dim).transpose(1, 2)
        v = v.view(batch, length, self.n_head, self.head_dim).transpose(1, 2)
        q, k = _apply_rope(q, cos, sin), _apply_rope(k, cos, sin)
        if cache is not None:
            if "k" in cache:
                k = torch.cat((cache["k"], k), dim=2)
                v = torch.cat((cache["v"], v), dim=2)
            cache["k"], cache["v"] = k, v
        y = F.scaled_dot_product_attention(
            q, k, v, is_causal=q.shape[2] == k.shape[2], dropout_p=self.dropout if self.training else 0.0
        )
        return self.proj(y.transpose(1, 2).contiguous().view(batch, length, channels))


class MLP(nn.Module):
    def __init__(self, config: LMConfig):
        super().__init__()
        hidden = 64 * ((int(8 * config.n_embd / 3) + 63) // 64)
        self.gate = nn.Linear(config.n_embd, hidden, bias=False)
        self.up = nn.Linear(config.n_embd, hidden, bias=False)
        self.down = nn.Linear(hidden, config.n_embd, bias=False)
        self.dropout = nn.Dropout(config.dropout)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.dropout(self.down(F.silu(self.gate(x)) * self.up(x)))


class Block(nn.Module):
    def __init__(self, config: LMConfig):
        super().__init__()
        self.norm1 = RMSNorm(config.n_embd)
        self.attn = Attention(config)
        self.norm2 = RMSNorm(config.n_embd)
        self.mlp = MLP(config)

    def forward(
        self, x: torch.Tensor, cos: torch.Tensor, sin: torch.Tensor, cache: dict | None = None
    ) -> torch.Tensor:
        x = x + self.attn(self.norm1(x), cos, sin, cache)
        return x + self.mlp(self.norm2(x))


class InfiniteLM(nn.Module):
    def __init__(self, config: LMConfig):
        super().__init__()
        if config.n_embd % config.n_head:
            raise ValueError("n_embd precisa ser múltiplo de n_head")
        self.config = config
        self.embed = nn.Embedding(config.vocab_size, config.n_embd)
        self.drop = nn.Dropout(config.dropout)
        self.blocks = nn.ModuleList(Block(config) for _ in range(config.n_layer))
        self.norm = RMSNorm(config.n_embd)
        self.head = nn.Linear(config.n_embd, config.vocab_size, bias=False)
        self.head.weight = self.embed.weight
        cos, sin = _rope(config.block_size, config.n_embd // config.n_head)
        self.register_buffer("rope_cos", cos, persistent=False)
        self.register_buffer("rope_sin", sin, persistent=False)
        self.apply(self._init)
        scale = 0.02 / math.sqrt(2 * config.n_layer)
        for name, parameter in self.named_parameters():
            if name.endswith("proj.weight") or name.endswith("down.weight"):
                nn.init.normal_(parameter, mean=0.0, std=scale)

    @staticmethod
    def _init(module: nn.Module) -> None:
        if isinstance(module, (nn.Linear, nn.Embedding)):
            nn.init.normal_(module.weight, mean=0.0, std=0.02)

    def parameter_count(self) -> int:
        return sum(parameter.numel() for parameter in self.parameters())

    def forward(
        self,
        idx: torch.Tensor,
        targets: torch.Tensor | None = None,
        mask: torch.Tensor | None = None,
        caches: list[dict] | None = None,
        offset: int = 0,
    ) -> tuple[torch.Tensor, torch.Tensor | None]:
        length = idx.shape[1]
        if offset + length > self.config.block_size:
            raise ValueError(f"sequência de {offset + length} tokens excede block_size {self.config.block_size}")
        cos, sin = self.rope_cos[offset:offset + length], self.rope_sin[offset:offset + length]
        x = self.drop(self.embed(idx))
        for index, block in enumerate(self.blocks):
            x = block(x, cos, sin, caches[index] if caches is not None else None)
        logits = self.head(self.norm(x))
        if targets is None:
            return logits, None
        losses = F.cross_entropy(logits.float().reshape(-1, logits.size(-1)), targets.reshape(-1), reduction="none")
        if mask is None:
            return logits, losses.mean()
        weights = mask.reshape(-1).float()
        return logits, (losses * weights).sum() / weights.sum().clamp(min=1.0)

    @torch.no_grad()
    def generate(
        self,
        ids: list[int],
        max_new_tokens: int,
        stop: set[int],
        temperature: float = 0.0,
        top_k: int = 0,
        first: set[int] | None = None,
        generator: torch.Generator | None = None,
        scores: list[float] | None = None,
    ) -> list[int]:
        """Gera até um token de parada. `first` restringe o primeiro token (papel da resposta).

        Usa cache de chaves/valores: o prompt passa pelo modelo uma vez e cada
        token novo custa um passo. Para no limite de contexto (`block_size`).
        Se `scores` for uma lista, recebe a probabilidade de cada token escolhido.
        """
        device = self.embed.weight.device
        prompt = list(ids)[-(self.config.block_size - 1):]
        caches: list[dict] = [{} for _ in self.blocks]
        logits, _ = self(torch.tensor([prompt], dtype=torch.long, device=device), caches=caches)
        position = len(prompt)
        out: list[int] = []
        for step in range(max_new_tokens):
            logits = logits[0, -1].float()
            if step == 0 and first:
                allowed = torch.full_like(logits, float("-inf"))
                allowed[list(first)] = 0.0
                logits = logits + allowed
            probabilities = torch.softmax(logits, dim=-1)
            if temperature <= 0:
                token = int(torch.argmax(logits))
            else:
                logits = logits / temperature
                if top_k:
                    threshold = torch.topk(logits, min(top_k, logits.numel())).values[-1]
                    logits = torch.where(logits < threshold, torch.full_like(logits, float("-inf")), logits)
                token = int(torch.multinomial(torch.softmax(logits, dim=-1), 1, generator=generator))
            if scores is not None:
                scores.append(float(probabilities[token]))
            out.append(token)
            if token in stop or position >= self.config.block_size:
                break
            logits, _ = self(
                torch.tensor([[token]], dtype=torch.long, device=device), caches=caches, offset=position
            )
            position += 1
        return out
