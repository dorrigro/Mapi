"""O cérebro do Infinite: entendimento próprio (NLU) + LLM própria, sem terceiros.

1. `nlu.py` decide primeiro: padrões de alta confiança e o classificador TF-IDF
   (sozinho só acima de `[brain].trust`);
2. senão, a LLM própria (`engine.py`, treinada com `infinite --train`) confirma o
   classificador, escolhe outra ferramenta, responde em texto ou diz que não é com
   ela ("nenhum");
3. a escolha da LLM só vale com confiança mínima (`[brain].min_confidence`), e os
   argumentos dela só entram se aparecerem na frase do usuário: o resto sai dos
   extratores do NLU ou vira pergunta ("Qual arquivo?");
4. sem checkpoint treinado, o Infinite segue só com o NLU.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from .engine import NONE, InfiniteEngine, LLMError
from .intents import Reject, expand_shorthand, fold, number, prepare
from .nlu import NLU, Understanding

__all__ = ["Brain", "LLMError", "check_response", "grounded", "sanitize_text"]

_NUMBER = re.compile(r"-?\d+(?:[.,]\d+)*")


def sanitize_text(text: str) -> str:
    """Camada de hardening na entrada: limpa injeção em mensagens longas do usuário."""
    if len(text) <= 100:
        return text
    try:
        from .hardening import get_security

        sanitized, warnings = get_security().sanitize_external_content(text)
    except Exception:  # noqa: BLE001 - hardening nunca derruba a conversa
        return text
    return sanitized if warnings else text


def check_response(content: str) -> None:
    """Camada de hardening na saída: bloqueia resposta que revela credenciais."""
    try:
        from .hardening import get_security

        valid, _status, warnings = get_security().validate_llm_response(content or "")
    except Exception:  # noqa: BLE001
        return
    if not valid and ("revelacao_senha" in warnings or "revelacao_token" in warnings):
        raise LLMError("Resposta bloqueada por política de segurança: tentativa de revelar credenciais")


def grounded(value: Any, folded: str) -> bool:
    """O valor aparece na frase (já dobrada)? Evita argumentos "lembrados" do treino."""
    if isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        for match in _NUMBER.findall(folded):
            try:
                if abs(float(number(match)) - float(value)) < 1e-9:
                    return True
            except (TypeError, ValueError):
                continue
        return False
    if isinstance(value, str):
        piece = fold(value).strip()
        return bool(piece) and re.search(rf"(?<!\w){re.escape(piece)}(?!\w)", folded) is not None
    if isinstance(value, list):
        return bool(value) and all(grounded(item, folded) for item in value)
    return False


class Brain:
    def __init__(self, cfg, tools: Iterable[str] | None = None, engine: Any = None):
        self.cfg = cfg
        self.nlu = NLU(cfg.identity, cfg.root, tools=tools)
        self.engine = engine if engine is not None else InfiniteEngine(cfg.brain)
        self.accept = cfg.brain.accept
        self.trust = cfg.brain.trust
        self.min_confidence = cfg.brain.min_confidence
        self.last_error: str | None = None

    def understand(self, text: str, history: Iterable[tuple[str, str]] = ()) -> Understanding:
        """Intenção pronta para agir, ou `intent=None` com as alternativas para sugerir.

        Padrão ou classificador acima de `trust` decidem sozinhos. Abaixo disso a LLM
        opina: se o classificador já passou de `accept` e a LLM concorda, basta
        metade de `min_confidence`; se discordar (ou disser "nenhum"), precisa de
        `min_confidence`. Sem opinião firme da LLM, o classificador ainda vale
        acima de `accept`.
        """
        self.last_error = None
        parsed = self.nlu.parse(text)
        if parsed.intent and (parsed.via == "padrao" or parsed.confidence >= self.trust):
            return parsed
        unsure = Understanding(text, confidence=parsed.confidence, via=parsed.via, alternatives=parsed.alternatives)
        fallback = parsed if parsed.intent and parsed.confidence >= self.accept else unsure
        if not self.engine.available():
            return fallback
        expanded = expand_shorthand(text)
        try:
            reply = self.engine.reply(list(history), sanitize_text(expanded))
            if reply.kind == "text":
                check_response(reply.text)
        except LLMError as exc:
            self.last_error = str(exc)
            return fallback
        agrees = (
            reply.kind == "call"
            and reply.name == parsed.intent
            and parsed.confidence >= self.accept
        )
        if agrees and reply.confidence >= self.min_confidence / 2:
            return self.nlu.complete(
                reply.name, self._ground(reply.name, reply.arguments, expanded), text, via="llm",
                confidence=max(parsed.confidence, reply.confidence), alternatives=parsed.alternatives,
            )
        if reply.confidence < self.min_confidence:
            return fallback
        if reply.kind == "call" and reply.name == NONE:
            return unsure
        if reply.kind == "text":
            return Understanding(
                text, confidence=reply.confidence, via="llm", reply=reply.text, alternatives=parsed.alternatives
            )
        if reply.name not in self.nlu.by_name:
            self.last_error = f"a LLM sugeriu uma ferramenta inexistente: {reply.name}"
            return fallback
        return self.nlu.complete(
            reply.name, self._ground(reply.name, reply.arguments, expanded), text, via="llm",
            confidence=reply.confidence, alternatives=parsed.alternatives,
        )

    def _ground(self, name: str, proposed: dict[str, Any], text: str) -> dict[str, Any]:
        """Argumentos da LLM que estão na frase; o resto vem dos extratores do NLU."""
        intent = self.nlu.by_name[name]
        original, folded = prepare(text)
        try:
            args = dict(intent.build({}, original, folded, self.nlu.root))
        except Reject:
            args = {}
        whole = fold(text)
        args.update({key: value for key, value in proposed.items() if grounded(value, whole)})
        return args
