"""O orquestrador: entender → (completar o que falta) → ferramenta → resposta.

Quem entende é o cérebro próprio do Infinite (`llm.Brain`: padrões + classificador
e, quando eles hesitam, a LLM treinada no PC). A resposta final é montada a
partir do resultado real da ferramenta. As diretrizes em `directives.py` impedem
mentira, alucinação e código novo sem consentimento prévio.
"""

from __future__ import annotations

import random
import re
import time
from typing import Any, Callable

from . import directives
from .journal import NullJournal
from .nlu import Understanding
from .permissions import Denied
from .tools import ToolContext, ToolError

_SERIOUS = re.compile(
    r"\b(malware|v[ií]rus|amea[cç]a|golpe|phishing|ransomware|sequestro|vazamento|vazou|"
    r"senha|credencial|suic[ií]dio|morreu|morte|luto|doen[cç]a|diagn[oó]stico|"
    r"cirurgia|emerg[eê]ncia|acidente|demitid[oa]|d[ií]vida|processo judicial)\b",
    re.IGNORECASE,
)

_VIA = {"padrao": "padrões", "classificador": "classificador", "llm": "LLM própria", "dialogo": "diálogo"}

_QUIPS: dict[str, list[str]] = {
    "calc": ["Sem precisar contar nos dedos.", "A calculadora aqui não cobra hora extra."],
    "math": ["O professor de cálculo ficaria orgulhoso.", "Derivei sem derivar do assunto."],
    "convert_units": ["Nenhuma casa decimal se perdeu na viagem.", "O Sistema Internacional agradece."],
    "constant": ["Esse número não muda nem em dia de segunda-feira."],
    "wiki": ["Resumo de enciclopédia, sem precisar soprar a poeira."],
    "geo": ["Bússola dispensada."],
    "home_set": ["A casa obedece melhor que muita gente."],
    "where_to_watch": ["Pipoca por sua conta."],
    "generate_image": ["Ficou pronto antes de o café esfriar."],
}

_MAX_ASKS = 2


class Agent:
    def __init__(
        self,
        cfg,
        brain,
        registry,
        broker,
        memory,
        audit,
        on_event: Callable[[str, Any], None] | None = None,
        remote: Any = None,
        journal: Any = None,
    ):
        self.cfg = cfg
        self.brain = brain
        self.registry = registry
        self.broker = broker
        self.memory = memory
        self.audit = audit
        self.on_event = on_event or (lambda kind, data: None)
        self.journal = journal or NullJournal()
        self.humor_rate = max(0.0, min(1.0, float(cfg.identity.get("humor", 0.25))))
        self.history: list[dict[str, str]] = []
        self.pending: Understanding | None = None
        self.pending_code: dict[str, Any] | None = None
        self._asks = 0
        self.ctx = ToolContext(cfg, memory, remote=remote)
        self.ctx.agent = self
        self.allow_web_search = True
        self.allow_past_chats = True
        self.allow_image_search = True
        self.allow_video_search = True
        self.allow_live_search = False

    def _humor_for(self, text: str) -> bool:
        """~25% dos turnos, nunca em assunto sério."""
        if self.humor_rate <= 0 or _SERIOUS.search(text):
            return False
        return random.random() < self.humor_rate

    def _pairs(self) -> list[tuple[str, str]]:
        pairs: list[tuple[str, str]] = []
        for first, second in zip(self.history[::2], self.history[1::2]):
            if first.get("role") == "user" and second.get("role") == "assistant":
                pairs.append((first["content"], second["content"]))
        return pairs[-4:]

    # ------------------------------------------------------------------ turno
    def run(self, user_text: str) -> str:
        self.on_event("thinking", 1)
        self.memory.add_turn("user", user_text)
        self.journal.user(user_text)

        understanding = self._understand(user_text)
        self.on_event("model", _VIA.get(understanding.via, understanding.via))
        if understanding.via == "llm":
            self.journal.note("entendido pela LLM própria")
        elif getattr(self.brain, "last_error", None):
            self.journal.note(f"LLM própria indisponível: {self.brain.last_error}")
        answer = self._respond(understanding, user_text).strip()

        self.memory.add_turn("assistant", answer)
        self.journal.assistant(answer)
        self.history.extend([{"role": "user", "content": user_text}, {"role": "assistant", "content": answer}])
        self.history = self.history[-16:]
        self.audit.append(
            {
                "event": "turn",
                "chars": len(user_text),
                "answer_chars": len(answer),
                "intent": understanding.intent,
                "via": understanding.via,
            }
        )
        self.on_event("final", answer)
        return answer

    def _understand(self, text: str) -> Understanding:
        nlu = self.brain.nlu
        if self.pending_code:
            proposal = self.pending_code
            if directives.is_refusal(text):
                self.pending_code = None
                return Understanding(
                    text, "chat.cancelar", 1.0, "diretriz",
                    reply="Tudo bem, não vou criar esse código.",
                )
            if directives.is_consent(text):
                self.pending_code = None
                return Understanding(
                    text, proposal["tool"], 1.0, "diretriz", args=dict(proposal["args"])
                )
            self.pending_code = None
        pending, self.pending = self.pending, None
        if pending is None:
            return self.brain.understand(text, self._pairs())
        fresh = nlu.parse(text)
        if fresh.intent == "chat.cancelar":
            return fresh
        if fresh.via == "padrao" and fresh.intent != pending.intent and not fresh.is_chat:
            return fresh
        filled = nlu.fill(pending, text)
        filled.via = "dialogo"
        return filled

    def _respond(self, understanding: Understanding, text: str) -> str:
        nlu = self.brain.nlu
        name = understanding.intent
        if name is None:
            self._asks = 0
            if not understanding.reply:
                from .retrieve import gather, render

                hits = gather(text, self.memory, self.cfg.root)
                if hits:
                    return render(hits)
            raw = understanding.reply or nlu.suggestion(understanding)
            return directives.scrub_unverified(raw, self.cfg)
        if understanding.is_chat:
            self._asks = 0
            return understanding.reply or "Certo."
        if understanding.missing:
            self._asks += 1
            if self._asks > _MAX_ASKS:
                self._asks = 0
                return f"Deixei {nlu.label(name)} de lado. Quando quiser, me peça de novo com os detalhes."
            self.pending = understanding
            return understanding.question or f"Preciso de mais detalhes para {nlu.label(name)}."
        self._asks = 0
        args = self._arguments(name, understanding.args)
        if getattr(self, "allow_live_search", False) and name in {"web_search", "file_search", "conversation_search"}:
            target = {"web_search": "web", "file_search": "files", "conversation_search": "chats"}[name]
            name = "live_search"
            args = {**args, "target": target}
        if understanding.args.get("purpose"):
            args["purpose"] = str(understanding.args["purpose"])
        if directives.needs_code_consent(name, args, text, self.cfg) and understanding.via != "diretriz":
            purpose = directives.purpose_of(name, args, text)
            self.pending_code = {"tool": name, "args": {**args, "purpose": purpose}, "purpose": purpose}
            return directives.proposal(name, args, purpose)
        if directives.is_code_creation(name, args) and not args.get("purpose"):
            args = {**args, "purpose": directives.purpose_of(name, args, text)}
        status, result = self._execute(name, args)
        answer = nlu.render(name, args, status, result)
        if status == "ok" and name in _QUIPS and self._humor_for(text):
            answer = f"{answer}\n\n{random.choice(_QUIPS[name])}"
        return answer

    def _arguments(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Só os argumentos que a ferramenta declara (a LLM pode inventar chaves)."""
        schema = self.registry.parameters(name) or {}
        known = set(schema.get("properties", {}))
        return {key: value for key, value in args.items() if value is not None and (not known or key in known)}

    # ------------------------------------------------------------- ferramenta
    def _execute(self, name: str, args: dict[str, Any]) -> tuple[str, str]:
        self.on_event("tool", (name, args))
        started = time.monotonic()
        try:
            self.broker.authorize(name, args)
        except Denied as exc:
            self.on_event("denied", (name, str(exc)))
            self.journal.tool(name, args, "bloqueado", str(exc), time.monotonic() - started)
            return "denied", str(exc)

        try:
            result = self.registry.call(name, args, self.ctx)
        except ToolError as exc:
            self.audit.append({"event": "tool_error", "tool": name, "error": str(exc)})
            self.journal.tool(name, args, "erro", str(exc), time.monotonic() - started)
            return "error", str(exc)
        except Exception as exc:  # noqa: BLE001 — falha de ferramenta nunca derruba o agente
            detail = f"{type(exc).__name__}: {exc}"
            self.audit.append({"event": "tool_crash", "tool": name, "error": detail})
            self.journal.tool(name, args, "falha", detail, time.monotonic() - started)
            return "error", detail

        self.audit.append({"event": "tool_ok", "tool": name, "result_chars": len(result)})
        self.journal.tool(name, args, "ok", result, time.monotonic() - started)
        return "ok", result
