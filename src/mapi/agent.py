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
from pathlib import Path
from typing import Any, Callable

from . import directives, learning, offline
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

_VIA = {"aprendizado": "aprendizado no uso", "padrao": "padrões", "classificador": "classificador", "llm": "LLM própria", "dialogo": "diálogo"}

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
        # As respostas guardadas para uso sem internet ficam ao lado do log de auditoria.
        audit_path = getattr(audit, "path", None)
        self.offline_dir = Path(audit_path).parent if audit_path else getattr(cfg, "data_dir", None)
        # Aprendizado no uso (learning.py), no mesmo lugar.
        self._learning = learning.settings(cfg)
        self._candidate: tuple[str, str] | None = None
        self._exec_status = ""
        self.learner = (
            learning.Learner.for_dir(self.offline_dir, self._learning["confirmations"])
            if self._learning["enabled"] else None
        )
        if self.learner is not None and hasattr(brain, "nlu"):
            for phrase, intent in self.learner.active():
                brain.nlu.learn(phrase, intent)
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

        self._exec_status = ""
        taught = self._learning_turn(user_text)
        if taught is not None:
            understanding = Understanding(user_text, "chat.aprendizado", 1.0, "aprendizado", reply=taught)
            answer = taught.strip()
        else:
            request = self._expand_alias(user_text)
            understanding = self._understand(request)
            if understanding.via == "llm":
                self.journal.note("entendido pela LLM própria")
            elif getattr(self.brain, "last_error", None):
                self.journal.note(f"LLM própria indisponível: {self.brain.last_error}")
            answer = self._respond(understanding, request).strip()
        self.on_event("model", _VIA.get(understanding.via, understanding.via))
        self._learn_from_use(user_text, understanding)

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

    # ------------------------------------------------- aprendizado no uso
    def _learning_on(self) -> bool:
        return self.learner is not None and not getattr(self, "is_subagent", False)

    def _expand_alias(self, text: str) -> str:
        """Atalho ensinado ("quando eu disser X, faça Y"): X vale por Y."""
        if not self._learning_on() or self.pending or self.pending_code:
            return text
        target = self.learner.alias(text)
        if target:
            self.journal.note(f"atalho aprendido: «{text}» → «{target}»")
            return target
        return text

    def _learning_turn(self, text: str) -> str | None:
        """Ensinar, listar, esquecer, corrigir ou contar um fato. `None` = pedido comum."""
        if not self._learning_on() or self.pending or self.pending_code:
            return None
        nlu = self.brain.nlu
        found = learning.command(text)
        kind, data = found if found else ("", {})
        if kind == "negative":
            candidate, self._candidate = self._candidate, None
            if candidate is None:
                return None
            phrase, intent = candidate
            self.learner.reject(phrase, intent)
            nlu.unlearn(phrase, intent)
            return (
                f"Entendido, errei. Não vou mais ligar «{phrase}» a {nlu.label(intent)}. "
                "Diga de novo o que você queria, ou me ensine: quando eu disser «…», faça «…»."
            )
        if kind == "teach":
            phrase, target = data["phrase"], data["target"]
            if not phrase or not target:
                return None
            known = nlu.parse(target)
            if known.intent is None:
                return f"Ainda não sei fazer «{target}», então não aprendi o atalho. Tente com um pedido que eu já entenda."
            if learning.key_of(phrase) == learning.key_of(target):
                return "As duas frases são a mesma; não há o que aprender."
            self.learner.add_alias(phrase, target)
            self.audit.append({"event": "learned_alias", "chars": len(phrase)})
            return f"Aprendi: quando você disser «{phrase}», eu faço «{target}» ({nlu.label(known.intent)}). Fica gravado neste PC."
        if kind == "forget":
            removed = self.learner.forget(data["phrase"])
            nlu.unlearn(data["phrase"])
            if not removed:
                return f"Não tinha nada aprendido com «{data['phrase']}»."
            return f"Esqueci o que aprendi com «{data['phrase']}» ({len(removed)} item(ns))."
        if kind == "list":
            return learning.summary(self.learner, nlu.label, self._learned_facts())
        if self._learning["facts"]:
            fact = learning.fact_in(text)
            if fact and nlu.parse(text).via != "padrao":
                return self._save_fact(fact)
        return None

    def _learned_facts(self) -> list[str]:
        try:
            rows = self.memory.db.execute(
                "SELECT text FROM facts WHERE tags = ? ORDER BY id", (learning.FACT_TAG,)
            ).fetchall()
            return [row[0] for row in rows]
        except Exception:  # noqa: BLE001 — memória de outro tipo: sem a lista de fatos
            return []

    def _save_fact(self, fact: str) -> str:
        key = learning.key_of(fact)
        try:
            known = any(learning.key_of(text) == key for _, text in self.memory.all_facts())
        except Exception:  # noqa: BLE001
            known = False
        if known:
            return f"Isso eu já tinha anotado: «{fact}»."
        self.memory.add_fact(fact, learning.FACT_TAG)
        self.audit.append({"event": "learned_fact", "chars": len(fact)})
        return f"Anotei na memória: «{fact}»."

    def _learn_from_use(self, text: str, understanding: Understanding) -> None:
        """Frase entendida com dúvida + ferramenta que rodou bem + nenhuma reclamação = um ponto."""
        if not self._learning_on():
            return
        previous, self._candidate = self._candidate, None
        if previous is not None and understanding.intent != "chat.cancelar":
            phrase, intent = previous
            if self.learner.reinforce(phrase, intent) >= self.learner.confirmations:
                if self.brain.nlu.learn(phrase, intent):
                    self.journal.note(f"aprendi com o uso: «{phrase}» → {self.brain.nlu.label(intent)}")
        if (
            understanding.via in {"classificador", "llm"}
            and understanding.intent
            and not understanding.is_chat
            and self._exec_status == "ok"
            and len(text) <= learning.MAX_PHRASE
        ):
            self._candidate = (text, understanding.intent)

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
        answer = result if status == "offline" else nlu.render(name, args, status, result)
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
        # Sem internet, a ferramenta de rede nem chega a pedir autorização: o Infinite
        # responde com o que está guardado neste PC, ou diz que não tem.
        if offline.needs_network(name, args) and not offline.is_online(self.cfg):
            message = offline.answer(
                name, args, self.cfg, self.memory, self.brain.nlu.label(name), self.offline_dir
            )
            self.on_event("offline", name)
            self.audit.append({"event": "tool_offline", "tool": name})
            self.journal.tool(name, args, "sem internet", message, time.monotonic() - started)
            return "offline", message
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
            saved = offline.after_failure(name, args, self.cfg, str(exc), self.offline_dir)
            return ("offline", saved) if saved else ("error", str(exc))
        except Exception as exc:  # noqa: BLE001 — falha de ferramenta nunca derruba o agente
            detail = f"{type(exc).__name__}: {exc}"
            self.audit.append({"event": "tool_crash", "tool": name, "error": detail})
            self.journal.tool(name, args, "falha", detail, time.monotonic() - started)
            saved = offline.after_failure(name, args, self.cfg, detail, self.offline_dir)
            return ("offline", saved) if saved else ("error", detail)

        self._exec_status = "ok"
        offline.remember(self.cfg, name, args, result, self.offline_dir)
        self.audit.append({"event": "tool_ok", "tool": name, "result_chars": len(result)})
        self.journal.tool(name, args, "ok", result, time.monotonic() - started)
        return "ok", result
