"""Aprendizado no uso: o Infinite melhora enquanto é usado, sem esperar o `--train`.

Três fontes, todas gravadas neste PC (`aprendizado.db`, ao lado da auditoria):

1. **Frases confirmadas pelo uso.** Quando o classificador ou a LLM própria
   entendem um pedido com dúvida, a ferramenta roda bem e você segue a conversa
   sem reclamar, a frase conta um ponto para aquela intenção. Com
   `confirmations` pontos (padrão 2) ela entra no classificador: da próxima vez
   o Infinite entende de primeira, sem consultar a LLM.
2. **Atalhos ensinados.** "quando eu disser bora trabalhar, faça abra o cursor":
   a frase da esquerda passa a valer pela da direita. Só é aceito se o Infinite
   já souber fazer o lado direito.
3. **Fatos que você conta.** "eu moro em Curitiba", "minha filha se chama Ana":
   vão para a memória, e o Infinite avisa o que anotou.

Correção: "não era isso" logo depois de uma resposta desfaz o que foi aprendido
com aquela frase e impede que o par frase→intenção seja aprendido de novo.
"o que você aprendeu?" lista tudo; "esqueça o atalho X" apaga.

O que isto **não** faz: não altera os pesos da LLM durante a conversa (isso é o
`infinite --train`, que passa a incluir as frases e os atalhos aprendidos no
corpus) e não aprende nada de página web, arquivo ou e-mail: só do que você
mesmo escreveu ou falou.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from .intents import fold
from .sqlstore import Store

DB_NAME = "aprendizado.db"
DEFAULT_CONFIRMATIONS = 2
MAX_PHRASE = 200
FACT_TAG = "aprendido-no-uso"

_Q = "\"“”'`«»"
_TEACH = re.compile(
    rf"^quando (?:eu )?(?:disser|falar|pedir|escrever|digitar)\s+[{_Q}]?(?P<a>.+?)[{_Q}]?\s*,?\s+"
    r"(?:(?:eu )?quero dizer|(?:eu )?quero que voce|e para|e pra|significa|faca|faz|entenda(?: como)?|"
    rf"entende(?: como)?|execute|rode)\s*:?\s*[{_Q}]?(?P<b>.+?)[{_Q}]?$"
)
_LIST = re.compile(
    r"^(?:o que (?:voce )?(?:ja )?aprendeu(?: comigo| de mim| com o uso| ate agora)?|"
    r"(?:mostr\w*|list\w*) o que (?:voce )?(?:ja )?aprendeu|(?:quais|mostr\w* os|list\w* os) atalhos(?: aprendidos| que (?:voce )?aprendeu)?)$"
)
_FORGET = re.compile(
    rf"^(?:esquec\w*|desaprend\w*|apag\w*|remov\w*)\s+(?:o que (?:voce )?aprendeu (?:sobre|de|com)\s+|o atalho\s+|a frase\s+)"
    rf"[{_Q}]?(?P<a>.+?)[{_Q}]?$"
)
_NEGATIVE = re.compile(
    r"^(?:nao,?\s+)?(?:nao (?:era|e|foi) (?:isso|isto)|(?:isso )?(?:esta |ta )?errado|nao foi (?:isso )?(?:o )?que (?:eu )?pedi|"
    r"(?:voce )?entendeu errado|nao era (?:pra|para) (?:fazer )?isso|resposta errada)\b.*$"
)
_FACTS = [re.compile(pattern) for pattern in (
    r"^(?:o )?meu nome e \S",
    r"^eu me chamo \S",
    r"^(?:eu )?moro (?:em|na|no|nos|nas) \S",
    r"^(?:eu )?(?:nao )?gosto (?:muito |bastante )?de \S",
    r"^(?:eu )?(?:odeio|detesto|adoro|amo) \S",
    r"^(?:eu )?prefiro \S",
    r"^(?:eu )?trabalho (?:com|como|na|no|em|para) \S",
    r"^(?:eu )?(?:sou|tenho) alergi\w+ (?:a|ao|de) \S",
    r"^(?:o )?meu aniversario e \S",
    r"^(?:eu )?nasci (?:em|no dia|dia) \S",
    r"^(?:eu )?torco (?:pelo|pela|para|pro|pra) \S",
    r"^(?:o |a )?minh[ao] (?:esposa|marido|filh[ao]|mae|pai|irma|irmao|namorad[ao]|noiv[ao]|chefe|cachorr[ao]|gat[ao])"
    r"(?: \w+)? (?:se chama|e [oa]) \S",
    r"^(?:o |a )?me[ua] \w+(?: \w+)? (?:favorit[oa]|preferid[oa]) e \S",
)]
_QUESTION = re.compile(r"\?|^(?:qual|quais|quem|quando|onde|como|por ?que|quanto|sera)\b")


def key_of(text: str) -> str:
    return " ".join(fold(text or "").split()).strip(" ?!.,;:")


def _strip(text: str) -> str:
    return (text or "").strip().strip(_Q).strip()


def command(text: str) -> tuple[str, dict[str, str]] | None:
    """Pedido sobre o próprio aprendizado: ensinar, listar, esquecer ou corrigir."""
    original = (text or "").strip()
    folded = fold(original).strip(" .!")
    if not folded or len(original) > 400:
        return None
    match = _TEACH.match(folded)
    if match:
        return "teach", {
            "phrase": _strip(original[match.start("a"):match.end("a")]),
            "target": _strip(original[match.start("b"):match.end("b")]),
        }
    match = _FORGET.match(folded)
    if match:
        return "forget", {"phrase": _strip(original[match.start("a"):match.end("a")])}
    if _LIST.match(folded.strip(" ?")):
        return "list", {}
    if _NEGATIVE.match(folded):
        return "negative", {}
    return None


def fact_in(text: str) -> str | None:
    """A frase é você contando algo estável sobre si? Devolve o fato para a memória."""
    original = " ".join((text or "").split())
    if not 8 <= len(original) <= 160:
        return None
    folded = fold(original)
    if _QUESTION.search(folded):
        return None
    if any(pattern.match(folded) for pattern in _FACTS):
        return original.rstrip(" .!")
    return None


_SCHEMA = """
CREATE TABLE IF NOT EXISTS examples (
    key TEXT NOT NULL, intent TEXT NOT NULL, phrase TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0, ts TEXT NOT NULL, PRIMARY KEY (key, intent));
CREATE TABLE IF NOT EXISTS aliases (
    key TEXT PRIMARY KEY, phrase TEXT NOT NULL, target TEXT NOT NULL, ts TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rejected (
    key TEXT NOT NULL, intent TEXT NOT NULL, ts TEXT NOT NULL, PRIMARY KEY (key, intent));
"""


class Learner:
    """O que foi aprendido no uso, em SQLite (o arquivo nasce na primeira coisa aprendida)."""

    _OPEN: dict[str, "Learner"] = {}

    def __init__(self, path: Path, confirmations: int = DEFAULT_CONFIRMATIONS):
        self.path = Path(path)
        self.confirmations = max(1, int(confirmations))
        self.store = Store(self.path, _SCHEMA)

    @classmethod
    def for_dir(cls, directory: Path | None, confirmations: int = DEFAULT_CONFIRMATIONS) -> "Learner | None":
        if directory is None:
            return None
        path = Path(directory) / DB_NAME
        learner = cls._OPEN.get(str(path))
        if learner is None:
            learner = cls(path, confirmations)
            cls._OPEN[str(path)] = learner
        return learner

    @staticmethod
    def _now() -> str:
        return datetime.now().isoformat(timespec="seconds")

    # ------------------------------------------------ frases confirmadas
    def reinforce(self, phrase: str, intent: str) -> int:
        """Mais um uso sem reclamação. Devolve o total; 0 se o par foi rejeitado antes."""
        key = key_of(phrase)
        if not key or not intent or len(phrase) > MAX_PHRASE:
            return 0
        if self.store.read("SELECT 1 FROM rejected WHERE key = ? AND intent = ?", (key, intent)):
            return 0
        self.store.write([(
            "INSERT INTO examples (key, intent, phrase, count, ts) VALUES (?, ?, ?, 1, ?) "
            "ON CONFLICT(key, intent) DO UPDATE SET count = count + 1, ts = excluded.ts",
            (key, intent, phrase.strip(), self._now()),
        )])
        rows = self.store.read("SELECT count FROM examples WHERE key = ? AND intent = ?", (key, intent))
        return int(rows[0][0]) if rows else 0

    def active(self) -> list[tuple[str, str]]:
        """(frase, intenção) que já juntaram confirmações suficientes."""
        rows = self.store.read(
            "SELECT phrase, intent FROM examples WHERE count >= ? ORDER BY ts", (self.confirmations,)
        )
        return [(row[0], row[1]) for row in rows]

    def reject(self, phrase: str, intent: str) -> None:
        """Você disse que estava errado: desfaz e não aprende esse par de novo."""
        key = key_of(phrase)
        if not key or not intent:
            return
        self.store.write([
            ("DELETE FROM examples WHERE key = ? AND intent = ?", (key, intent)),
            ("INSERT OR REPLACE INTO rejected (key, intent, ts) VALUES (?, ?, ?)", (key, intent, self._now())),
        ])

    # -------------------------------------------------------- atalhos
    def add_alias(self, phrase: str, target: str) -> None:
        self.store.write([(
            "INSERT OR REPLACE INTO aliases (key, phrase, target, ts) VALUES (?, ?, ?, ?)",
            (key_of(phrase), phrase.strip(), target.strip(), self._now()),
        )])

    def alias(self, text: str) -> str | None:
        key = key_of(text)
        if not key:
            return None
        rows = self.store.read("SELECT target FROM aliases WHERE key = ?", (key,))
        return rows[0][0] if rows else None

    def aliases(self) -> list[tuple[str, str]]:
        return [(row[0], row[1]) for row in self.store.read("SELECT phrase, target FROM aliases ORDER BY ts")]

    def forget(self, phrase: str) -> list[tuple[str, str]]:
        """Apaga atalho e frases aprendidas com esse texto. Devolve o que saiu: (tipo, detalhe)."""
        key = key_of(phrase)
        removed = [("atalho", row[0]) for row in self.store.read("SELECT target FROM aliases WHERE key = ?", (key,))]
        removed += [("frase", row[0]) for row in self.store.read("SELECT intent FROM examples WHERE key = ?", (key,))]
        if removed:
            self.store.write([
                ("DELETE FROM aliases WHERE key = ?", (key,)),
                ("DELETE FROM examples WHERE key = ?", (key,)),
            ])
        return removed

    def counts(self) -> dict[str, int]:
        def one(sql: str, params: tuple = ()) -> int:
            rows = self.store.read(sql, params)
            return int(rows[0][0]) if rows else 0

        return {
            "frases": one("SELECT COUNT(*) FROM examples WHERE count >= ?", (self.confirmations,)),
            "em_observacao": one("SELECT COUNT(*) FROM examples WHERE count < ?", (self.confirmations,)),
            "atalhos": one("SELECT COUNT(*) FROM aliases"),
            "corrigidas": one("SELECT COUNT(*) FROM rejected"),
        }

    def close(self) -> None:
        """Nada fica aberto entre as operações; isto só tira o objeto do registro."""
        self._OPEN.pop(str(self.path), None)


def summary(learner: Learner, label_of, facts: list[str] | None = None) -> str:
    """Resposta de "o que você aprendeu?"."""
    counts = learner.counts()
    aliases = learner.aliases()
    active = learner.active()
    facts = facts or []
    if not aliases and not active and not counts["em_observacao"] and not facts:
        return (
            "Ainda não aprendi nada com o uso. Eu aprendo frases que entendo com dúvida e você não corrige, "
            "fatos que você me conta e atalhos que você ensina: quando eu disser «…», faça «…»."
        )
    lines = ["O que aprendi com o uso (gravado neste PC):"]
    if aliases:
        lines.append("Atalhos que você ensinou:")
        lines += [f"- «{phrase}» → «{target}»" for phrase, target in aliases[-15:]]
    if active:
        lines.append("Frases que passei a entender de primeira:")
        lines += [f"- «{phrase}» → {label_of(intent)}" for phrase, intent in active[-15:]]
    if counts["em_observacao"]:
        lines.append(
            f"Em observação: {counts['em_observacao']} frase(s) com menos de {learner.confirmations} confirmações."
        )
    if facts:
        lines.append("Fatos que você me contou:")
        lines += [f"- {fact}" for fact in facts[-10:]]
    if counts["corrigidas"]:
        lines.append(f"Correções suas que guardei para não repetir o erro: {counts['corrigidas']}.")
    lines.append("Para apagar um item: esqueça o atalho «frase».")
    return "\n".join(lines)


def settings(cfg: Any) -> dict[str, Any]:
    raw = getattr(cfg, "raw", None) or {}
    section = raw.get("learning", {}) if isinstance(raw, dict) else {}
    section = section if isinstance(section, dict) else {}
    return {
        "enabled": section.get("enabled", True) is not False,
        "facts": section.get("facts", True) is not False,
        "confirmations": int(section.get("confirmations", DEFAULT_CONFIRMATIONS) or DEFAULT_CONFIRMATIONS),
    }
