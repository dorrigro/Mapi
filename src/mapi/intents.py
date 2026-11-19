"""Catálogo de intenções do Infinite: frases, padrões e argumentos de cada ferramenta.

O mesmo catálogo alimenta o classificador do NLU (`nlu.py`) e gera os diálogos
de treino da LLM própria (`lm/corpus.py`). Assim o entendimento por regras e o
modelo aprendem o mesmo mapeamento frase → ferramenta → argumentos.

Os padrões rodam sobre o texto "dobrado" (minúsculas, sem acento, mesmo
comprimento do original), e os trechos capturados são recortados do texto
original, preservando maiúsculas, acentos e caminhos.
"""

from __future__ import annotations

import random
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

Args = dict[str, Any]


class Reject(Exception):
    """O padrão casou, mas os argumentos não servem para esta intenção."""


# ------------------------------------------------------------------ texto


def fold(text: str) -> str:
    """Minúsculas sem acento com o MESMO comprimento do original (spans alinhados)."""
    out = []
    for ch in text:
        low = ch.lower()
        if len(low) != 1:
            low = ch
        out.append(unicodedata.normalize("NFD", low)[0])
    return "".join(out)


_LEAD = re.compile(
    r"^(?:(?:ei|hey|ok|okay|opa|ola|oi|e ai|fala)\s*[,!]?\s+(?=\S))?"
    r"(?:(?:infinite|infinito|infinity|infiniti)\b\s*[,:!]?\s*)?"
    r"(?:(?:por favor|porfavor|pfv|pf|porfa)\b\s*[,:]?\s*)?"
    r"(?:(?:(?:voce|vc|tu)\s+)?(?:pode|poderia|podia|consegue|conseguiria|sabe)\s+|"
    r"(?:da pra|dava pra|sera que (?:voce |vc )?(?:pode|consegue))\s+)?"
    r"(?:(?:por favor|pfv)\b\s*[,:]?\s*)?"
    r"(?:(?:eu\s+)?(?:quero|queria|gostaria(?: de)?|preciso|precisava)\s+(?:que\s+(?:voce\s+|vc\s+)?)?)?"
    r"(?:me\s+)?"
)
_TAIL = re.compile(
    r"(?:[\s,]+(?:por favor|pfv|pf|porfa|pra mim|para mim|obrigad[oa]))*[\s?!.;,]*$"
)


_SHORTHAND = {
    "vc": "você", "vcs": "vocês", "q": "que", "oq": "o que", "pq": "por que", "pque": "por que",
    "qnto": "quanto", "qto": "quanto", "qnta": "quanta", "qta": "quanta", "qntos": "quantos", "qtos": "quantos",
    "qndo": "quando", "qdo": "quando", "qnd": "quando", "eh": "é", "tb": "também", "tbm": "também",
    "hj": "hoje", "dps": "depois", "agr": "agora", "aq": "aqui", "td": "tudo", "tds": "todos",
    "mt": "muito", "mto": "muito", "mta": "muita", "nd": "nada", "ngm": "ninguém", "cmg": "comigo",
    "blz": "beleza", "vlw": "valeu", "obg": "obrigado", "obgd": "obrigado", "qq": "qualquer",
    "qlq": "qualquer", "qqr": "qualquer", "msg": "mensagem", "msgs": "mensagens", "naum": "não",
    "tbem": "também", "kd": "cadê", "pfvr": "por favor", "hrs": "horas", "arq": "arquivo",
}
_SHORT_WORD = re.compile(r"(?<![\w\\/.@:-])([^\W\d_]+)(?![\w\\/@-])(?![.:]\w)(?!:[\\/])")


def expand_shorthand(text: str) -> str:
    """Abreviações de chat ("vc sabe oq eh") → palavras inteiras, sem mexer em caminhos e URLs."""

    def replace(match: re.Match[str]) -> str:
        word = match.group(1)
        full = _SHORTHAND.get(fold(word))
        if full is None:
            return word
        return full[0].upper() + full[1:] if word[0].isupper() else full

    return _SHORT_WORD.sub(replace, text)


def prepare(text: str) -> tuple[str, str]:
    """Tira cortesias do começo/fim. Devolve (original, dobrado) do miolo do pedido."""
    original = text.strip()
    folded = fold(original)
    start = _LEAD.match(folded).end()
    tail = _TAIL.search(folded, start)
    end = tail.start() if tail else len(folded)
    if end <= start:
        start = 0
        tail = _TAIL.search(folded)
        end = tail.start() if tail and tail.start() > 0 else len(folded)
    return original[start:end], folded[start:end]


def clean(value: str | None) -> str:
    value = (value or "").strip().strip("\"'“”`").strip()
    return value.rstrip(" ?!;,").rstrip(".") if not re.search(r"\.\w{1,5}$", value) else value.rstrip(" ?!;,")


def _drop_articles(value: str) -> str:
    for _ in range(3):
        new = re.sub(
            r"^(?:o|a|os|as|um|uma|uns|umas|sobre|de|do|da|dos|das|no|na|em)\s+",
            "",
            value,
            flags=re.I,
        )
        if new == value:
            break
        value = new
    return value.strip()


def _slug(value: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "_", fold(value)).strip("_")
    return value or "principal"


def number(raw: str) -> float | int:
    """Número em português: 4.320 = 4320; 2,5 = 2.5; 1.5 = 1.5."""
    raw = raw.strip()
    if re.fullmatch(r"-?\d{1,3}(?:\.\d{3})+(?:,\d+)?", raw):
        raw = raw.replace(".", "").replace(",", ".")
    else:
        raw = raw.replace(",", ".")
    value = float(raw)
    return int(value) if value.is_integer() and "." not in raw else value


# ------------------------------------------------------------- extratores

_URL = re.compile(
    r"(?<![@\w.])(?:https?://[^\s\"'<>]+|www\.[^\s\"'<>]+|"
    r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+"
    r"(?:com|org|net|br|io|dev|gov|edu|app|ai|co|info|me|tv|pt|us|uk|tech|site|online|xyz)"
    r"(?![\w-])(?:/[^\s\"'<>]*)?)",
    re.I,
)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
_IPV6 = re.compile(r"(?<![\w:])(?:[0-9a-f]{1,4}:){2,7}[0-9a-f]{1,4}(?![\w:])", re.I)
_EXT = (
    r"(?:txt|md|pdf|docx?|xlsx?|xlsm|pptx?|csv|tsv|json|jsonl|py|js|ts|tsx|jsx|html?|css|"
    r"png|jpe?g|gif|webp|bmp|tiff?|svg|mp3|wav|flac|ogg|m4a|mp4|mkv|mov|avi|webm|zip|7z|"
    r"rar|tar|gz|log|xml|ya?ml|toml|ini|cfg|exe|msi|bat|cmd|ps1|odt|ods|odp|epub|rtf|sql|"
    r"db|sqlite|java|cpp|cs|go|rs|rb|php|kt|swift|dxf|stl|scad|dwg|ipynb)"
)
_QUOTED = re.compile(r"\"([^\"]+)\"|“([^”]+)”|'([^']+)'|`([^`]+)`")
_WIN_PATH_EXT = re.compile(
    r"[a-z]:\\(?:[^\\\"'<>|?*\r\n]+\\)*(?:[^\\\"'<>|?*\r\n\s]+ ){0,3}[^\\\"'<>|?*\r\n\s]*\." + _EXT + r"\b",
    re.I,
)
_WIN_PATH = re.compile(r"[a-z]:\\[^\s\"'<>|?*]*", re.I)
_REL_PATH = re.compile(
    r"(?:\.{1,2}[\\/]|~[\\/])[^\s\"'<>|?*]+|(?<![\w@./\\:-])[\w-]+(?:[\\/][\w.-]+)*\." + _EXT + r"\b",
    re.I,
)
_PHONE = re.compile(r"(?<![\d])\+?\d[\d\s().-]{8,17}\d(?![\d])")

KNOWN_DIRS = {
    "downloads": "Downloads",
    "documentos": "Documents",
    "meus documentos": "Documents",
    "area de trabalho": "Desktop",
    "desktop": "Desktop",
    "imagens": "Pictures",
    "fotos": "Pictures",
    "musicas": "Music",
    "videos": "Videos",
}

APPS = {
    "google chrome": "chrome",
    "chrome": "chrome",
    "microsoft edge": "edge",
    "edge": "edge",
    "firefox": "firefox",
    "brave": "brave",
    "opera": "opera",
    "vivaldi": "vivaldi",
    "visual studio code": "vscode",
    "vs code": "vscode",
    "vscode": "vscode",
    "cursor": "cursor",
    "windsurf": "windsurf",
    "whatsapp": "whatsapp",
    "zapzap": "whatsapp",
    "zap": "whatsapp",
    "telegram": "telegram",
    "outlook": "outlook",
    "thunderbird": "thunderbird",
    "claude": "claude",
    "chatgpt": "chatgpt",
    "gpt4all": "gpt4all",
    "msty": "msty",
}
BROWSERS = {"chrome", "edge", "firefox", "brave", "opera", "vivaldi"}
EDITORS = {"vscode", "cursor", "windsurf"}
_APP_RE = re.compile(r"\b(" + "|".join(sorted(map(re.escape, APPS), key=len, reverse=True)) + r")\b")


def find_url(text: str) -> str | None:
    match = _URL.search(text)
    if not match:
        return None
    url = match.group(0).rstrip(".,;:!?)]}\"'")
    if not re.match(r"https?://", url, re.I):
        url = "https://" + url
    return url


def find_urls(text: str) -> list[str]:
    found: list[str] = []
    for match in _URL.finditer(text or ""):
        url = match.group(0).rstrip(".,;:!?)]}\"'")
        if not re.match(r"https?://", url, re.I):
            url = "https://" + url
        if url not in found:
            found.append(url)
    return found


def find_domain(text: str) -> str | None:
    url = find_url(text)
    return urlparse(url).hostname if url else None


def find_email(text: str) -> str | None:
    match = _EMAIL.search(text)
    return match.group(0).rstrip(".") if match else None


def find_ip(text: str) -> str | None:
    for match in _IPV4.finditer(text):
        if all(int(part) <= 255 for part in match.group(0).split(".")):
            return match.group(0)
    match = _IPV6.search(text)
    return match.group(0) if match else None


def find_phone(text: str) -> str | None:
    match = _PHONE.search(text)
    if not match:
        return None
    digits = re.sub(r"\D", "", match.group(0))
    if len(digits) in {10, 11}:
        digits = "55" + digits
    return digits if 12 <= len(digits) <= 13 else None


def _looks_like_path(value: str) -> bool:
    return bool(
        re.match(r"[a-z]:\\|\.{1,2}[\\/]|~[\\/]", value, re.I)
        or "\\" in value
        or "/" in value
        or re.search(r"\." + _EXT + r"$", value, re.I)
    )


def find_path(text: str, root: Path | None = None) -> str | None:
    for match in _QUOTED.finditer(text):
        value = next(group for group in match.groups() if group is not None).strip()
        if _looks_like_path(value):
            return value
    for pattern in (_WIN_PATH_EXT, _WIN_PATH, _REL_PATH):
        match = pattern.search(text)
        if match:
            return match.group(0).rstrip(".,;:!?)")
    folded = fold(text)
    for name in sorted(KNOWN_DIRS, key=len, reverse=True):
        if re.search(rf"\b(?:pasta |diretorio )?(?:de |dos? |das? |em |n[ao]s? )?{name}\b", folded):
            return str(Path.home() / KNOWN_DIRS[name])
    match = re.search(r"\b(?:pasta|diretorio|projeto)\s+(?:d[oa]s?\s+)?([\w.-]+)", folded)
    if match:
        value = text[match.start(1):match.end(1)]
        if root is not None and fold(value) == fold(root.name):
            return str(root)
        return value
    return None


def find_app(folded: str, kinds: set[str] | None = None) -> str | None:
    for match in _APP_RE.finditer(folded):
        app = APPS[match.group(1)]
        if kinds is None or app in kinds:
            return app
    return None


def _int_near(folded: str, words: str) -> int | None:
    match = re.search(rf"(\d+)\s+(?:{words})", folded) or re.search(rf"(?:{words})\s+(\d+)", folded)
    return int(match.group(1)) if match else None


def _quoted(text: str) -> str | None:
    match = _QUOTED.search(text)
    return next(group for group in match.groups() if group is not None) if match else None


def _span(text: str, folded: str, pattern: str) -> str | None:
    """Trecho do ORIGINAL que corresponde ao grupo 1 de `pattern` no dobrado."""
    match = re.search(pattern, folded, re.I | re.S)
    return text[match.start(1):match.end(1)] if match and match.group(1) is not None else None


# ------------------------------------------------------------- matemática

_CALC_NAMES = {
    "sqrt", "factorial", "pi", "e", "tau", "sin", "cos", "tan", "asin", "acos", "atan",
    "log", "log10", "log2", "exp", "abs", "round", "min", "max", "pow", "floor", "ceil",
}


_NUMBER_WORDS = {
    "zero": 0, "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6,
    "sete": 7, "oito": 8, "nove": 9, "dez": 10, "onze": 11, "doze": 12, "treze": 13, "quatorze": 14,
    "catorze": 14, "quinze": 15, "dezesseis": 16, "dezasseis": 16, "dezessete": 17, "dezassete": 17,
    "dezoito": 18, "dezenove": 19, "dezanove": 19, "vinte": 20, "trinta": 30, "quarenta": 40,
    "cinquenta": 50, "sessenta": 60, "setenta": 70, "oitenta": 80, "noventa": 90, "cem": 100,
    "cento": 100, "duzentos": 200, "duzentas": 200, "trezentos": 300, "trezentas": 300,
    "quatrocentos": 400, "quatrocentas": 400, "quinhentos": 500, "quinhentas": 500, "seiscentos": 600,
    "seiscentas": 600, "setecentos": 700, "setecentas": 700, "oitocentos": 800, "oitocentas": 800,
    "novecentos": 900, "novecentas": 900, "mil": 1000, "milhao": 10**6, "milhoes": 10**6,
    "bilhao": 10**9, "bilhoes": 10**9,
}


def spoken_numbers(folded: str) -> str:
    """Números por extenso → algarismos: "dezessete vezes vinte e tres" → "17 vezes 23"."""
    words = list(re.finditer(r"[a-z]+", folded))
    out, cursor, i = [], 0, 0
    while i < len(words):
        if words[i].group(0) not in _NUMBER_WORDS or (
            words[i].group(0) == "cento" and i > 0 and words[i - 1].group(0) == "por"
        ):
            i += 1
            continue
        total = current = 0
        place: int | None = None
        end = j = i
        while j < len(words):
            if j > i and folded[words[j - 1].end():words[j].start()].strip():
                break
            word = words[j].group(0)
            if word == "e" and j > i:
                j += 1
                continue
            value = _NUMBER_WORDS.get(word)
            if value is None:
                break
            if value >= 1000:
                total += (current or 1) * value
                current, place = 0, None
            else:
                if place is not None and value >= place:
                    break
                current += value
                place = 100 if value >= 100 else 10 if value >= 20 else 1
            end = j
            j += 1
        out.append(folded[cursor:words[i].start()])
        out.append(str(total + current))
        cursor = words[end].end()
        i = end + 1
    out.append(folded[cursor:])
    return "".join(out)


def to_expression(raw: str) -> str:
    """Conta falada/escrita em português → expressão Python para `calc`."""
    expr = raw.replace("²", "^2").replace("³", "^3").replace("×", "*").replace("÷", "/").replace("π", "pi")
    expr = spoken_numbers(fold(expr).strip().strip("?!. "))

    def convert(match: re.Match[str]) -> str:
        return str(number(match.group(0)))

    expr = re.sub(r"(?<![\w.])\d{1,3}(?:\.\d{3})+(?:,\d+)?(?![\d.])|\d+,\d+", convert, expr)
    rules = [
        # "divida 100 por 4", "multiplique 3 por 7", "some 2 com 5", "subtraia 3 de 10"
        (r"^divid\w*\s+(.+?)\s+por\s+(.+)$", r"(\1)/(\2)"),
        (r"^multipli\w*\s+(.+?)\s+por\s+(.+)$", r"(\1)*(\2)"),
        (r"^som\w*\s+(.+?)\s+(?:com|e|mais)\s+(.+)$", r"(\1)+(\2)"),
        (r"^subtrai\w*\s+(.+?)\s+de\s+(.+)$", r"(\2)-(\1)"),
        (r"(\d+(?:\.\d+)?)\s*(?:%|por cento)\s*(?:de|do|da|sobre)\s+", r"(\1/100)*"),
        (r"\braiz quadrada\s+d[eao]s?\s+(\d+(?:\.\d+)?|\([^)]*\))", r"sqrt(\1)"),
        (r"\braiz cubica\s+d[eao]s?\s+(\d+(?:\.\d+)?|\([^)]*\))", r"(\1)**(1/3)"),
        (r"\braiz\s+d[eao]s?\s+(\d+(?:\.\d+)?|\([^)]*\))", r"sqrt(\1)"),
        (r"\bfatorial\s+d[eao]s?\s+(\d+)", r"factorial(\1)"),
        (r"(\d+)\s*!", r"factorial(\1)"),
        (r"\bao quadrado\b", "**2"),
        (r"\bao cubo\b", "**3"),
        (r"\belevado\s+(?:a|ao|na)\s*(?:potencia\s+(?:de\s+)?)?", "**"),
        (r"\bna potencia\s+(?:de\s+)?", "**"),
        (r"\bmultiplicado por\b|\bvezes\b", "*"),
        (r"\bdividido por\b", "/"),
        (r"\bmais\b", "+"),
        (r"\bmenos\b", "-"),
        (r"(?<=[\d)])\s*x\s*(?=[\d(])", "*"),
        (r"\^", "**"),
    ]
    for pattern, replacement in rules:
        expr = re.sub(pattern, replacement, expr)
    return re.sub(r"\s+", " ", expr).strip()


def _is_arithmetic(expr: str) -> bool:
    names = set(re.findall(r"[a-z_][a-z0-9_]*", expr))
    if names - _CALC_NAMES:
        return False
    if not re.search(r"\d", expr):
        return False
    return bool(re.search(r"[-+*/()]|\b(?:sqrt|factorial)\b", expr)) and bool(
        re.fullmatch(r"[\d\s.+\-*/()a-z_,]+", expr)
    )


def to_sympy(raw: str) -> str:
    expr = raw.replace("²", "^2").replace("³", "^3").replace("×", "*").replace("÷", "/").replace("π", "pi")
    expr = fold(expr).strip().strip("?!. ")
    expr = re.sub(r"\bsen\(", "sin(", expr)
    expr = re.sub(r"\btg\(", "tan(", expr)
    expr = re.sub(r"\braiz(?: quadrada)? de\s+([a-z0-9]+)", r"sqrt(\1)", expr)
    expr = expr.replace("^", "**")
    expr = re.sub(r"(?<![a-z_\d.])(\d+(?:\.\d+)?)\s*([a-z(])", r"\1*\2", expr)
    expr = re.sub(r"\)\s*([a-z\d(])", r")*\1", expr)
    return re.sub(r"\s+", " ", expr).strip()


def _is_symbolic(expr: str) -> bool:
    if not re.fullmatch(r"[\w\s.+\-*/()=,]+", expr):
        return False
    words = set(re.findall(r"[a-z_][a-z0-9_]*", expr))
    allowed = _CALC_NAMES | {"ln", "oo"}
    if any(len(word) > 3 and word not in allowed for word in words):
        return False
    return bool(words - allowed) or "=" in expr


UNITS = {
    "km": "kilometer", "quilometro": "kilometer", "kilometro": "kilometer",
    "m": "meter", "metro": "meter", "cm": "centimeter", "centimetro": "centimeter",
    "mm": "millimeter", "milimetro": "millimeter", "milha": "mile", "mi": "mile",
    "milha nautica": "nautical_mile", "pe": "foot", "pes": "foot", "ft": "foot",
    "polegada": "inch", "pol": "inch", "jarda": "yard", "yd": "yard",
    "kg": "kilogram", "quilo": "kilogram", "kilo": "kilogram", "quilograma": "kilogram",
    "g": "gram", "grama": "gram", "mg": "milligram", "miligrama": "milligram",
    "tonelada": "metric_ton", "t": "metric_ton", "libra": "pound", "lb": "pound", "lbs": "pound",
    "onca": "ounce", "oz": "ounce", "l": "liter", "litro": "liter", "ml": "milliliter",
    "mililitro": "milliliter", "galao": "gallon", "galoes": "gallon", "gal": "gallon",
    "xicara": "cup", "colher de sopa": "tablespoon", "colher de cha": "teaspoon",
    "celsius": "degC", "grau celsius": "degC", "°c": "degC", "c": "degC",
    "fahrenheit": "degF", "grau fahrenheit": "degF", "°f": "degF", "f": "degF",
    "kelvin": "kelvin", "k": "kelvin", "hora": "hour", "h": "hour", "minuto": "minute",
    "min": "minute", "segundo": "second", "s": "second", "seg": "second",
    "milissegundo": "millisecond", "ms": "millisecond", "dia": "day", "semana": "week",
    "mes": "month", "meses": "month", "ano": "year", "km/h": "kilometer/hour",
    "quilometro por hora": "kilometer/hour", "m/s": "meter/second", "metro por segundo": "meter/second",
    "mph": "mile/hour", "milha por hora": "mile/hour", "no": "knot", "nos": "knot",
    "j": "joule", "joule": "joule", "kj": "kilojoule", "cal": "calorie", "caloria": "calorie",
    "kcal": "kilocalorie", "quilocaloria": "kilocalorie", "kwh": "kilowatt_hour", "wh": "watt_hour",
    "w": "watt", "watt": "watt", "kw": "kilowatt", "quilowatt": "kilowatt", "hp": "horsepower",
    "cv": "metric_horsepower", "cavalo": "metric_horsepower", "cavalo vapor": "metric_horsepower",
    "pa": "pascal", "pascal": "pascal", "kpa": "kilopascal", "bar": "bar", "psi": "psi",
    "atm": "atm", "atmosfera": "atm", "mmhg": "mmHg",
    "m2": "meter**2", "m²": "meter**2", "metro quadrado": "meter**2", "km2": "kilometer**2",
    "km²": "kilometer**2", "quilometro quadrado": "kilometer**2", "cm2": "centimeter**2",
    "hectare": "hectare", "ha": "hectare", "acre": "acre", "pe quadrado": "foot**2",
    "m3": "meter**3", "m³": "meter**3", "metro cubico": "meter**3", "cm3": "centimeter**3",
    "byte": "byte", "b": "byte", "kb": "kilobyte", "kilobyte": "kilobyte", "mb": "megabyte",
    "megabyte": "megabyte", "gb": "gigabyte", "gigabyte": "gigabyte", "tb": "terabyte",
    "terabyte": "terabyte", "bit": "bit", "kib": "kibibyte", "mib": "mebibyte", "gib": "gibibyte",
    "grau": "degree", "radiano": "radian", "rad": "radian",
}


def unit(raw: str) -> str:
    """Unidade falada em português → nome que o Pint entende (ou Reject)."""
    value = fold(raw).strip().strip(".?!")
    value = re.sub(r"^(?:de|em|para|pra)\s+", "", value)
    value = re.sub(r"\s+", " ", value)
    if value.startswith("graus ") and value[6:] in {"celsius", "fahrenheit", "kelvin", "c", "f"}:
        value = "grau " + value[6:]
    if value in UNITS:
        return UNITS[value]
    singular = " ".join(
        word[:-3] + "ao" if word.endswith("oes") else word[:-1] if word.endswith("s") and len(word) > 2 else word
        for word in value.split()
    )
    if singular in UNITS:
        return UNITS[singular]
    try:
        from .science import _units

        _units().parse_units(value)
        return value
    except Exception:  # noqa: BLE001 - qualquer falha do Pint é "não é unidade"
        raise Reject(f"unidade desconhecida: {raw}") from None


CONSTANTS = {
    "velocidade da luz": "c", "aceleracao da gravidade": "g", "gravidade padrao": "g",
    "gravidade": "g", "constante gravitacional": "G", "constante da gravitacao": "G",
    "constante de planck reduzida": "hbar", "planck reduzida": "hbar", "h cortado": "hbar",
    "constante de planck": "h", "planck": "h", "constante de boltzmann": "k_B",
    "numero de avogadro": "N_A", "constante de avogadro": "N_A", "avogadro": "N_A",
    "constante universal dos gases": "R", "constante dos gases": "R", "carga do eletron": "e",
    "carga elementar": "e", "massa do eletron": "m_e", "massa do proton": "m_p",
    "permissividade do vacuo": "eps0", "permeabilidade do vacuo": "mu0",
    "constante de stefan-boltzmann": "sigma", "stefan-boltzmann": "sigma",
    "stefan boltzmann": "sigma", "boltzmann": "k_B", "pressao atmosferica": "atm",
    "raio da terra": "R_earth", "massa da terra": "M_earth", "unidade astronomica": "AU",
    "constante de estrutura fina": "alpha", "estrutura fina": "alpha",
    "secao de choque de thomson": "sigma_T",
}


# --------------------------------------------------------------- casa

DEVICES = [
    (r"luz(?:es)?|lampadas?|luminarias?|abajur", "light"),
    (r"televisao|televisor|tv", "media_player"),
    (r"caixa de som|soundbar|som|spotify|alexa", "media_player"),
    (r"tomadas?|plug", "switch"),
    (r"ventilador(?:es)?", "fan"),
    (r"ar[ -]condicionado|aquecedor|climatizador|ar", "climate"),
    (r"cortinas?|persianas?", "cover"),
]
_DEVICE_RE = re.compile(r"\b(" + "|".join(pattern for pattern, _ in DEVICES) + r")\b")
_ROOM_RE = re.compile(
    r"\b(?:d[aoe]s?|n[ao]s?)\s+(sala(?: de (?:estar|jantar|tv))?|quarto(?: d[aoe]s? \w+)?|cozinha|"
    r"escritorio|varanda|banheiro|garagem|corredor|lavanderia|suite|jardim|area|entrada|quintal)\b"
)


def _device(folded: str) -> tuple[str, str] | None:
    match = _DEVICE_RE.search(folded)
    if not match:
        return None
    word = match.group(1)
    for pattern, domain in DEVICES:
        if re.fullmatch(pattern, word):
            room = _ROOM_RE.search(folded, match.end())
            name = room.group(1) if room else word
            if domain == "climate" and not room:
                name = "ar_condicionado"
            return domain, _slug(name)
    return None


# ------------------------------------------------------------- catálogo


@dataclass
class Intent:
    name: str
    label: str
    examples: tuple[str, ...]
    patterns: tuple[re.Pattern[str], ...] = ()
    extract: Callable[[dict[str, str], str, str], Args] | None = None
    required: tuple[str, ...] = ()
    ask: dict[str, str] = field(default_factory=dict)
    reply: Callable[[Args, str], str] | None = None
    answer: Callable[[dict[str, Any]], str] | None = None
    extra: Callable[[Args], tuple[str, ...]] | None = None
    # Estrita: o classificador só escolhe esta intenção se os argumentos baterem.
    strict: bool = False

    @property
    def is_chat(self) -> bool:
        return self.name.startswith("chat.")

    def build(self, slots: dict[str, str], text: str, folded: str, root: Path | None = None) -> Args:
        if self.extract is None:
            return {key: clean(value) for key, value in slots.items() if clean(value)}
        return self.extract(slots, text, folded, root) if _takes_root(self.extract) else self.extract(slots, text, folded)


def _takes_root(function: Callable[..., Any]) -> bool:
    return function.__code__.co_argcount >= 4


def _p(*patterns: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(pattern, re.I | re.S) for pattern in patterns)


def _stem(stem: str) -> str:
    # buscar → busque, verificar → verifique: o "c" do radical vira "qu" antes de e/i.
    return stem[:-1] + "(?:c|qu)" if stem.endswith("c") else stem


def V(*stems: str) -> str:
    """Verbo em qualquer flexão: V('abr') casa abre, abra, abrir, abrindo."""
    return "(?:" + "|".join(_stem(stem) + r"\w*" for stem in stems) + ")"


# ---- conversa


def _greet(ctx: dict[str, Any]) -> str:
    hour = ctx["now"].hour
    period = "Bom dia" if 5 <= hour < 12 else "Boa tarde" if 12 <= hour < 18 else "Boa noite"
    return ctx["rng"].choice(
        [
            f"{period}, {ctx['user']}! Em que posso ajudar?",
            f"Oi, {ctx['user']}! O que vamos fazer?",
            f"{period}! Estou aqui. Manda.",
        ]
    )


_HELP = (
    "Eu existo só para você, neste PC. Entendo pedidos em português e uso minhas "
    "ferramentas para agir. Não minto, não invento o que não vi, e não crio código "
    "novo sem o seu sim (antes explico para que seria). Alguns exemplos:\n"
    "- contas e matemática: \"quanto é 17% de 4.320\", \"derive x^2 + 3x\", \"converta 10 km para milhas\";\n"
    "- conhecimento: \"o que é fotossíntese\", \"onde fica Lisboa\", \"pesquise notícias de tecnologia\";\n"
    "- arquivos: \"leia C:\\docs\\relatorio.pdf\", \"liste a pasta Downloads\", \"verifique se setup.exe tem vírus\";\n"
    "- apps: \"abre o Cursor\", \"abre o projeto Mapi no Cursor\", \"abra github.com no Chrome\";\n"
    "- comunicação: \"leia meus e-mails\", \"mande no WhatsApp para 11999999999: chego em 10 minutos\";\n"
    "- casa: \"acenda a luz da sala\", \"desligue a TV\";\n"
    "- criação: \"gere uma imagem de um gato astronauta\", \"faça uma planta de 10 por 12 metros\", "
    "\"simule o projeto casa\";\n"
    "- memória: \"lembre que prefiro respostas curtas\", \"o que você lembra sobre o projeto\";\n"
    "- lembretes: \"me lembra de ligar pro dentista amanhã às 10\", \"meus lembretes\";\n"
    "- PC: \"como está o pc\", \"tira um print\", \"bloqueia a tela\".\n"
    "Ações que mudam algo pedem sua aprovação antes."
)

_JOKES = [
    "Por que o programador foi ao médico? Porque estava com um bug no sistema.",
    "Quantos programadores são necessários para trocar uma lâmpada? Nenhum: é problema de hardware.",
    "Eu contaria uma piada sobre UDP, mas talvez você não recebesse.",
    "O que o zero disse para o oito? Que cinto bonito!",
    "Existem 10 tipos de pessoas: as que entendem binário e as que não entendem.",
    "Por que o computador foi preso? Porque executou um programa.",
    "Minha senha é \"incorreta\". Assim, quando eu erro, o sistema me lembra: \"sua senha é incorreta\".",
    "Qual o animal mais antigo? A zebra, porque está em preto e branco.",
    "Qual é o café mais perigoso do mundo? O ex-presso.",
    "Por que o livro de matemática estava triste? Porque tinha muitos problemas.",
]
_WEEKDAYS = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]
_MONTHS = [
    "janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
    "setembro", "outubro", "novembro", "dezembro",
]

CHAT = [
    Intent(
        "chat.saudacao",
        "cumprimentar",
        ("oi", "olá", "bom dia", "boa tarde", "boa noite", "e aí", "oi, tudo bem?", "fala, Infinite",
         "opa", "salve", "tudo bem?", "como você está?", "Infinite", "oi Infinite"),
        _p(r"^(?:oi+|ola|opa|salve|hey|eai|e ai|fala|bom dia|boa tarde|boa noite|tudo (?:bem|bom|certo|joia)|"
           r"como (?:voce )?(?:esta|vai)|beleza|infinite|infinito)"
           r"(?:[\s,!]+(?:infinite|infinito|tudo bem|tudo bom|como vai|como (?:voce )?esta|beleza))*$"),
        answer=_greet,
    ),
    Intent(
        "chat.agradecimento",
        "agradecer",
        ("obrigado", "valeu", "muito obrigada", "brigado", "agradeço", "valeu, Infinite", "show, obrigado"),
        _p(r"^(?:(?:show|perfeito|otimo|massa|top|beleza|boa)[,!\s]+)?(?:obrigad[oa]s?|valeu|brigad[oa]|"
           r"agradec\w*|muito obrigad[oa]|vlw|thanks|perfeito|otimo|massa|top|show)"
           r"(?:[\s,!]+(?:infinite|mesmo|demais|cara|obrigad[oa]))*$"),
        answer=lambda ctx: ctx["rng"].choice(["Por nada!", "Disponha.", "Tamo junto.", "Sempre que precisar."]),
    ),
    Intent(
        "chat.despedida",
        "se despedir",
        ("tchau", "até mais", "falou", "até logo", "até amanhã", "flw"),
        _p(r"^(?:tchau|ate (?:mais|logo|amanha|depois|a proxima)|falou|flw|adeus|fui)(?:[\s,!]+infinite)?$"),
        answer=lambda ctx: ctx["rng"].choice([f"Até mais, {ctx['user']}!", "Tchau! Qualquer coisa, me chama."]),
    ),
    Intent(
        "chat.identidade",
        "dizer quem eu sou",
        ("quem é você", "qual seu nome", "como você se chama", "o que você é", "você é uma IA?",
         "quem te criou", "você é um robô?", "para quem você é", "você é só minha?"),
        _p(r"^(?:quem (?:e|es) (?:voce|tu)|qual (?:e )?(?:o )?seu nome|como (?:voce )?se chama|o que (?:e )?voce(?: e)?|"
           r"voce e (?:uma |um )?(?:ia|inteligencia artificial|robo|humano|gente|pessoa|bot|llm)|"
           r"quem (?:te )?(?:criou|fez|programou|desenvolveu)|"
           r"para quem (?:voce )?(?:e|serve|foi feita)|voce e (?:so |apenas )?(?:minha|meu|pessoal)|"
           r"(?:voce )?e so para mim)$"),
        answer=lambda ctx: (
            f"Sou o {ctx['name']}, o assistente pessoal do {ctx['user']}. "
            "Existo só para você, neste PC — não sou produto, não atendo a mais ninguém. "
            "Fui projetado para ser o assistente pessoal mais capaz possível aqui: "
            "entendo os pedidos com meu próprio modelo, treinado neste computador, e ajo pelas "
            "ferramentas, pedindo sua aprovação no que for sensível. "
            "Não minto; não invento o que não vi; e não crio código novo sem o seu sim, "
            "depois de explicar para que seria."
        ),
    ),
    Intent(
        "chat.diretrizes",
        "dizer minhas regras",
        ("quais são suas diretrizes", "quais são suas regras", "suas diretrizes",
         "suas regras", "você alucina?", "as diretrizes do Infinite"),
        _p(r"^(?:quais (?:sao )?(?:suas |as )?(?:diretrizes|regras)(?: (?:suas|do infinite))?|"
           r"suas (?:diretrizes|regras)|(?:as )?diretrizes do infinite|"
           r"(?:voce )?alucin\w*)$"),
        answer=lambda ctx: (
            "Diretrizes permanentes, aplicadas no código e não só no texto:\n"
            "- não minto: só afirmo o que uma ferramenta devolveu, o que está neste PC, "
            "ou o que você acabou de dizer; se não souber, digo que não sei;\n"
            "- não alucino: não invento fatos, arquivos, resultados, pessoas ou códigos;\n"
            "- não crio código novo sem o seu consentimento prévio: antes explico para que "
            "seria e só sigo se você autorizar;\n"
            "- existo só para você, neste PC: não sou produto, não sou serviço público e "
            "não atendo a mais ninguém."
        ),
    ),
    Intent(
        "chat.ajuda",
        "mostrar o que sei fazer",
        ("ajuda", "o que você sabe fazer", "quais são seus comandos", "como você funciona",
         "me ajuda", "o que você consegue fazer", "como eu te uso"),
        _p(r"^(?:ajuda|help|socorro|comandos|o que (?:voce )?(?:sabe|consegue|pode) fazer|"
           r"quais (?:sao )?(?:seus|os) comandos|como (?:voce )?funciona|como (?:eu )?(?:uso|te uso)|ajud\w*)$"),
        answer=lambda ctx: _HELP,
    ),
    Intent(
        "chat.hora",
        "dizer a hora",
        ("que horas são", "que hora é", "sabe que horas são", "me diz as horas"),
        _p(r"^(?:sabe )?(?:que horas? (?:sao|e)|(?:diz |fala )?(?:as )?horas(?: agora)?)$"),
        answer=lambda ctx: f"Agora são {ctx['now']:%H:%M}.",
    ),
    Intent(
        "chat.data",
        "dizer a data",
        ("que dia é hoje", "qual a data de hoje", "em que dia estamos", "hoje é que dia"),
        _p(r"^(?:que dia (?:e )?hoje|que dia e|qual (?:e )?a data(?: de hoje)?|hoje e que dia|"
           r"em que dia estamos|que data e hoje|que dia da semana e hoje)$"),
        answer=lambda ctx: (
            f"Hoje é {_WEEKDAYS[ctx['now'].weekday()]}, {ctx['now'].day} de "
            f"{_MONTHS[ctx['now'].month - 1]} de {ctx['now'].year}."
        ),
    ),
    Intent(
        "chat.piada",
        "contar uma piada",
        ("me conta uma piada", "conta uma piada", "sabe alguma piada?", "manda uma piada", "me faz rir",
         "fala uma piada aí", "tem alguma piada boa?"),
        _p(r"^(?:(?:cont|fal|mand|diz|solt)\w* |(?:sabe|tem|conhece) )?(?:uma |alguma |outra |mais uma )?piada"
           r"(?: (?:boa|ai|engracada|de programador|nerd))*$",
           r"^(?:me )?fa(?:z|ca|zer) (?:eu )?rir$"),
        answer=lambda ctx: ctx["rng"].choice(_JOKES),
    ),
    Intent(
        "chat.cancelar",
        "cancelar",
        ("cancela", "deixa pra lá", "esquece", "não precisa mais", "cancelar"),
        _p(r"^(?:cancel\w*|deixa (?:pra|para) la|esquece(?: isso)?|nao precisa(?: mais)?|para tudo)$"),
        answer=lambda ctx: "Tudo bem, cancelado.",
    ),
]


# ---- ferramentas


_ARITH_RUN = re.compile(r"(?:sqrt|factorial|[\d\s.+\-*/()])+")


def _calc(slots, text, folded):
    expression = to_expression(slots.get("expression") or text)
    if _is_arithmetic(expression):
        return {"expression": expression}
    if "expression" not in slots:
        runs = [run.group(0).strip() for run in _ARITH_RUN.finditer(expression)]
        runs = [
            run for run in runs
            if _is_arithmetic(run) and run.count("(") == run.count(")")
            and (len(re.findall(r"\d+", run)) >= 2 or re.search(r"\b(?:sqrt|factorial)\(\d", run))
        ]
        if runs:
            return {"expression": max(runs, key=len)}
    raise Reject("não é uma conta")


def _convert(slots, text, folded):
    try:
        value = number(slots["value"])
    except (KeyError, ValueError):
        raise Reject("sem valor numérico") from None
    return {"value": value, "from_unit": unit(slots["from_unit"]), "to_unit": unit(slots["to_unit"])}


_MATH_ACTIONS = [
    (r"deriv", "diff"), (r"integr", "integrate"), (r"limite", "limit"), (r"serie", "series"),
    (r"resolv|solucion|encontr|ach|raiz", "solve"), (r"simplifi", "simplify"),
    (r"fator", "factor"), (r"expand|desenvolv", "expand"),
]


def _math(slots, text, folded):
    verb = fold(slots.get("verb", ""))
    action = next((name for stem, name in _MATH_ACTIONS if re.search(stem, verb)), "simplify")
    rest = slots.get("rest", "")
    rest = re.sub(
        r"^\s*(?:a |o )?(?:(?:segunda |terceira )?derivada|integral|equacao|expressao|funcao|limite|"
        r"serie de taylor|serie)?\s*(?:d[aoe]s?\s+|em\s+|para\s+)?:?\s*",
        "",
        fold(rest),
    )
    start = len(slots.get("rest", "")) - len(rest)
    raw = slots.get("rest", "")[start:]
    cut = re.search(
        r"\s+(?:quando|com|em relacao|de\s+-?[\d.]+\s+(?:a|ate)|entre|no ponto|para x|com x)\b", fold(raw)
    )
    expression_raw = raw[: cut.start()] if cut else raw
    expression = to_sympy(expression_raw)
    if not expression or not _is_symbolic(expression):
        raise Reject("não é expressão simbólica")
    if action == "solve" and "=" not in expression and not re.search(r"\b[xyz]\b", expression):
        raise Reject("nada para resolver")
    args: Args = {"action": action, "expression": expression}
    tail = fold(raw[cut.start():]) if cut else ""
    variable = re.search(r"(?:em relacao a|variavel)\s+([a-z])\b", tail)
    if variable:
        args["variable"] = variable.group(1)
    if action == "diff" and re.search(r"\bsegunda\b", folded):
        args["order"] = 2
    if action == "integrate":
        bounds = re.search(r"(?:de|entre)\s+(-?[\d.]+|-?pi|oo)\s+(?:a|ate|e)\s+(-?[\d.]+|pi|oo|infinito)", tail)
        if bounds:
            args["lower"], args["upper"] = bounds.group(1), bounds.group(2).replace("infinito", "oo")
    if action in {"limit", "series"}:
        point = re.search(r"(?:tende|tendendo)\s+(?:a|para)\s+(-?[\d.]+|infinito|oo)|->\s*(-?[\d.]+|oo)", tail)
        if point:
            args["point"] = (point.group(1) or point.group(2)).replace("infinito", "oo")
    return args


def _constant(slots, text, folded):
    rest = fold(slots.get("rest", folded))
    if re.search(r"\b(?:lista|liste|listar|todas|quais (?:sao )?as constantes)\b", rest):
        return {}
    for alias in sorted(CONSTANTS, key=len, reverse=True):
        if re.search(rf"\b{re.escape(alias)}\b", rest):
            return {"name": CONSTANTS[alias]}
    raise Reject("constante não catalogada")


_LOOSE_LEAD = re.compile(
    r"^(?:(?:fal|diz|cont|explic|pesquis|bus(?:c|qu)|procur|mostr|ach|encontr|localiz|googl|me)\w*(?:\s+|$))*"
    r"(?:(?:ai|sobre|pra mim|na internet|no google|o que|quem|qual|quais|como|onde|quando|e|eh|foi|era|"
    r"sao|significa|fica|esta|de|do|da|dos|das|o|a|os|as|um|uma)(?:\s+|$))*"
)


def loose(text: str, folded: str) -> str:
    """Miolo do pedido sem verbos e palavras interrogativas (quando nenhum padrão casou)."""
    start = _LOOSE_LEAD.match(folded).end()
    return clean(text[start:])


def _query(key: str, minimum: int = 2):
    def build(slots, text, folded):
        value = _drop_articles(clean(slots[key])) if key in slots else loose(text, folded)
        if len(value) < minimum:
            raise Reject(f"{key} vazio")
        return {key: value}

    return build


def _search(slots, text, folded):
    if "query" not in slots:
        value = loose(text, folded)
    elif slots.get("news"):
        value = clean(text)
    else:
        value = _drop_articles(clean(slots["query"]))
    if len(value) < 2:
        raise Reject("busca vazia")
    args: Args = {"query": value}
    if re.search(r"\b(?:imagens?|fotos?)\b", folded) and re.search(r"\b(?:internet|web|google)\b", folded):
        args["search_types"] = ["web_search", "image_search"]
    return args


def _image_search(slots, text, folded, root=None):
    query = _drop_articles(clean(slots.get("query") or ""))
    if len(query) < 2:
        raise Reject("busca vazia")
    return {"query": query, "search_types": ["image_search"]}


def _element_search(slots, text, folded, root=None):
    query = _drop_articles(clean(slots.get("query") or ""))
    args: Args = {}
    if query:
        args["query"] = query
    kind = fold(slots.get("type") or "")
    if kind:
        from mapi.elements import normalize_type

        args["type"] = normalize_type(kind)
    return args


def _element_save(slots, text, folded, root=None):
    name = _drop_articles(clean(slots.get("name") or slots.get("query") or ""))
    if len(name) < 2:
        raise Reject("nome vazio")
    args: Args = {"name": name}
    desc = clean(slots.get("description") or "")
    if desc:
        args["description"] = desc
    path = find_path(slots.get("image", "") or text, root)
    if path:
        args["images"] = path
    kind = fold(slots.get("type") or "")
    if kind:
        from mapi.elements import normalize_type

        args["type"] = normalize_type(kind)
    return args


def _motion_search(slots, text, folded, root=None):
    query = _drop_articles(clean(slots.get("query") or ""))
    return {"query": query} if query else {}


def _live_search(slots, text, folded, root=None):
    query = _drop_articles(clean(slots.get("query") or ""))
    if len(query) < 2:
        raise Reject("busca ao vivo vazia")
    args: Args = {"query": query, "target": "auto"}
    if re.search(r"\b(?:conversa|conversas|discutimos)\b", folded):
        args["target"] = "chats"
    elif re.search(r"\b(?:arquivo|documento|pdf|biblioteca)\b", folded):
        args["target"] = "files"
    elif re.search(r"\b(?:internet|web|noticia|placar|hoje)\b", folded):
        args["target"] = "web"
    if re.search(r"\b(?:espera|esperar|wait)\b", folded):
        args["wait"] = "true"
    return args


def _live_search_status(slots, text, folded, root=None):
    query = clean(slots.get("query") or "")
    args: Args = {}
    if query:
        args["id"] = query
    if re.search(r"\b(?:espera|esperar|wait)\b", folded):
        args["wait"] = "true"
    return args


def _voice_search(slots, text, folded, root=None):
    query = _drop_articles(clean(slots.get("query") or ""))
    args: Args = {}
    if query:
        args["query"] = query
    if re.search(r"\b(?:portugu\w*|pt-?br|ptbr)\b", folded):
        args["language"] = "Portuguese"
    elif re.search(r"\b(?:ingles\w*|english|en-?us)\b", folded):
        args["language"] = "English"
    return args


def _avatar_search(slots, text, folded, root=None):
    query = _drop_articles(clean(slots.get("query") or ""))
    return {"query": query} if query else {}


def _template_search(slots, text, folded, root=None):
    query = _drop_articles(clean(slots.get("query") or ""))
    args: Args = {}
    if query:
        args["query"] = query
    if re.search(r"\b(?:treino|training|explic)\b", folded):
        args["category"] = "training"
    elif re.search(r"\b(?:anuncio|announcement)\b", folded):
        args["category"] = "announcements"
    elif re.search(r"\bsocial\b", folded):
        args["category"] = "social"
    return args


def _audio_search(slots, text, folded, root=None):
    query = _drop_articles(clean(slots.get("query") or ""))
    if query.lower() in {"audio", "audios", "efeito", "efeitos", "musica"}:
        query = ""
    return {"query": query} if query else {}


def _video_search(slots, text, folded, root=None):
    query = _drop_articles(clean(slots.get("query") or ""))
    if len(query) < 2:
        raise Reject("busca vazia")
    return {"query": query, "search_types": ["video_search"]}


def _config_set_args(slots, text, folded):
    key = clean(slots.get("key") or "")
    value = clean(slots.get("value") or "")
    if not key or not value:
        raise Reject("faltam chave e valor")
    return {"key": key, "value": value}


def _pip_install_args(slots, text, folded):
    extra = clean(slots.get("extra") or "")
    package = clean(slots.get("package") or "")
    if extra:
        return {"extra": extra}
    if package:
        return {"package": package}
    raise Reject("falta extra ou pacote")


def _install_app_args(slots, text, folded):
    package = _drop_articles(clean(slots.get("package") or ""))
    if len(package) < 2:
        raise Reject("falta o programa")
    return {"package": package}


def _needs(*keys: str):
    def build(slots, text, folded, root=None):
        args = {}
        for key in keys:
            value = _finders[key](slots.get("rest") or slots.get(key) or text, root)
            if value is None:
                raise Reject(f"sem {key}")
            args[key] = value
        return args

    return build


_finders: dict[str, Callable[[str, Path | None], Any]] = {
    "url": lambda value, root: find_url(value),
    "path": lambda value, root: find_path(value, root),
    "domain": lambda value, root: find_domain(value),
    "ip": lambda value, root: find_ip(value),
}


def _fetch(slots, text, folded):
    url = find_url(slots.get("url", "") or text)
    if not url:
        raise Reject("sem URL")
    return {"url": url}


def _browser(slots, text, folded):
    rest = slots.get("rest", "") or text
    url = find_url(rest)
    if not url:
        raise Reject("sem URL")
    args: Args = {"url": url}
    browser = find_app(fold(rest), BROWSERS)
    if browser:
        args["browser"] = browser
    return args


def _editor(slots, text, folded, root=None):
    editor = find_app(fold(slots.get("editor", "")), EDITORS)
    if not editor:
        raise Reject("sem editor")
    rest = slots.get("rest", "")
    path = find_path(rest, root)
    if path is None and re.search(r"\b(?:projeto|isso|aqui|este|esse)\b", fold(rest)) and root is not None:
        path = str(root)
    if path is None:
        raise Reject("sem caminho")
    return {"path": path, "editor": editor}


def _open_app(slots, text, folded):
    app = find_app(fold(slots.get("app", "")))
    if not app:
        raise Reject("app desconhecido")
    return {"app": app}


def _open_file(slots, text, folded, root=None):
    rest = slots.get("rest", "") or text
    path = find_path(rest, root)
    if path is None:
        raise Reject("sem caminho")
    args: Args = {"path": path}
    if re.search(r"\b(?:explorer|explorador|mostr\w* onde|na pasta onde)\b", folded):
        args["reveal"] = True
    return args


def _fs_glob(slots, text, folded, root=None):
    pattern = clean(slots.get("pattern") or slots.get("query") or "")
    if len(pattern) < 1:
        raise Reject("sem padrão")
    path = find_path(slots.get("path", ""), root) or (str(root) if root else ".")
    return {"pattern": pattern, "path": path}


def _tool_search(slots, text, folded, root=None):
    query = clean(slots.get("query") or "")
    if not query:
        raise Reject("query vazia")
    folded_text = fold(text or "")
    if folded_text.startswith("select:"):
        if not query.lower().startswith("select:"):
            query = "select:" + query
        return {"query": query}
    if re.search(r"\b(?:schema|carregue|carrega)\b", folded) and not query.lower().startswith(("select:", "+")):
        names = re.sub(r"\s+e\s+", ",", query).replace(" ", "")
        return {"query": f"select:{names}"}
    return {"query": query}


def _file_search(slots, text, folded, root=None):
    query = _drop_articles(clean(slots.get("query") or ""))
    if len(query) < 2:
        raise Reject("busca vazia")
    args: Args = {"query": query, "max_num_results": 5}
    if re.search(r"\bimagens?\b", folded):
        args["type"] = "image"
    elif re.search(r"\bvideos?\b", folded):
        args["type"] = "video"
    elif re.search(r"\b(?:pdf|documentos?|planilhas?)\b", folded):
        args["type"] = "document"
    elif re.search(r"\bprojetos?\b", folded):
        args["type"] = "project"
    return args


def _find_in_page(slots, text, folded, root=None):
    query = _drop_articles(clean(slots.get("query") or ""))
    url = find_url(slots.get("url", "") or text)
    if len(query) < 2:
        raise Reject("busca vazia")
    args: Args = {"query": query}
    if url:
        args["url"] = url
    return args


def _url_context(slots, text, folded, root=None):
    urls = find_urls(text)
    if not urls:
        raise Reject("sem url")
    args: Args = {"urls": ",".join(urls)}
    query = _drop_articles(clean(slots.get("query") or ""))
    if query and "http" not in query.lower():
        args["query"] = query
    return args


def _maps_search(slots, text, folded, root=None):
    query = _drop_articles(clean(slots.get("query") or slots.get("place") or ""))
    if len(query) < 2:
        query = _drop_articles(clean(text))
    if len(query) < 3:
        raise Reject("query vazia")
    args: Args = {"query": query}
    place = clean(slots.get("place") or "")
    if place and place.lower() not in query.lower():
        args["place"] = place
    return args


def _fs_grep(slots, text, folded, root=None):
    query = _drop_articles(clean(slots.get("query") or ""))
    if len(query) < 2:
        raise Reject("busca vazia")
    path = find_path(slots.get("path", ""), root) or (str(root) if root else ".")
    args: Args = {"query": query, "path": path, "output_mode": "content"}
    if re.search(r"\b(?:so os arquivos|so os caminhos|files_with_matches)\b", folded):
        args["output_mode"] = "files_with_matches"
    if re.search(r"\b(?:conte quant|quantas ocorrencias|output_mode count)\b", folded):
        args["output_mode"] = "count"
    return args


def _fs_list(slots, text, folded, root=None):
    if re.search(r"\b(?:explorer|explorador)\b", folded):
        raise Reject("é para abrir no Explorer")
    rest = slots.get("path", "") or text
    path = find_path(rest, root)
    if path is None:
        value = clean(rest)
        if re.fullmatch(r"(?:a |o )?(?:pasta|diretorio)?\s*(?:atual|do projeto|daqui|raiz)", fold(value)):
            path = str(root) if root else "."
    if path is None:
        raise Reject("sem pasta")
    return {"path": path}


def _read_doc(slots, text, folded, root=None):
    path = find_path(slots.get("path", "") or text, root)
    if path is None:
        raise Reject("sem arquivo")
    if re.search(r"\b(?:pasta|diretorio)\b", folded) and not re.search(r"\.\w{1,5}$", path):
        raise Reject("é uma pasta")
    args: Args = {"path": path}
    page = re.search(r"\bpagina\s+(\d+)", folded)
    if page:
        args["page"] = int(page.group(1))
    sheet = _span(text, folded, r"\b(?:planilha|aba)\s+['\"“]?([\w ]+?)['\"”]?\s+(?:d[aoe]|no|em)\b")
    if sheet:
        args["sheet"] = sheet.strip()
    if re.search(r"\btranscrev", folded):
        args["transcribe"] = True
    return args


def _fs_write(slots, text, folded, root=None):
    raw_path = clean(slots.get("path", ""))
    path = find_path(raw_path, root) or (raw_path if re.search(r"\.\w{1,5}$", raw_path) else None)
    content = clean(slots.get("content", ""))
    if not path or not content:
        raise Reject("sem arquivo ou conteúdo")
    args: Args = {"path": path, "content": content}
    if slots.get("append"):
        args["mode"] = "append"
        args["content"] = content if content.startswith("\n") else "\n" + content
    return args


def _memory_save(slots, text, folded):
    value = clean(slots.get("text", ""))
    if len(value) < 3:
        raise Reject("nada para lembrar")
    return {"text": value[0].upper() + value[1:]}


def _memory_search(slots, text, folded):
    value = _drop_articles(clean(slots.get("query", "")))
    if fold(value) in {"mim", "eu", "de mim", "voce", ""}:
        value = ""
    return {"query": value} if value else {}


# ---- lembretes: "amanhã às 8", "daqui a meia hora", "toda segunda às 9h30"

_HOUR_WORDS = {
    "uma": 1, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7, "oito": 8, "nove": 9,
    "dez": 10, "onze": 11, "doze": 12,
}
_MINUTE_WORDS = {"meia": 30, "quinze": 15, "trinta": 30, "quarenta e cinco": 45, "vinte": 20, "dez": 10, "cinco": 5}
_AMOUNT_WORDS = {**_HOUR_WORDS, "um": 1, "dois": 2, "quinze": 15, "vinte": 20, "trinta": 30, "quarenta": 40, "meia": 0.5}
_AMOUNT = r"(?P<amount>\d+|" + "|".join(sorted(_AMOUNT_WORDS, key=len, reverse=True)) + r")"
_HOUR = r"(?P<hour>[01]?\d|2[0-3]|" + "|".join(_HOUR_WORDS) + r")"
_MINUTE = (
    r"(?:(?::|h|\s*horas?\s+e\s+|\s+e\s+)(?P<minute>[0-5]\d|meia|quarenta e cinco|quinze|trinta|vinte|dez|cinco)"
    r"(?:\s*min(?:utos)?)?)?"
)
_PART = r"(?P<period>manha|tarde|noite|madrugada)"
_WEEKDAY = r"segunda|terca|quarta|quinta|sexta|sabado|domingo"
_WHEN_PATTERNS = [
    ("relative", re.compile(rf"\b(?:daqui a|daqui|em|dentro de)\s+{_AMOUNT}\s*(?P<unit>minutos?|min|horas?|h|dias?|semanas?)\b")),
    ("soon", re.compile(r"\bdaqui a (?:pouco|pouquinho)\b")),
    ("every", re.compile(rf"\ba cada\s+{_AMOUNT}\s*(?P<unit>minutos?|min|horas?|h)\b")),
    ("recur", re.compile(r"\b(?P<recur>todo dia|todos os dias|diariamente|dias uteis|de segunda a sexta|toda semana|semanalmente)\b")),
    ("weekly", re.compile(rf"\btod[ao]s?\s+(?:as\s+|os\s+)?(?P<day>{_WEEKDAY})s?(?:-feiras?)?\b")),
    ("day", re.compile(
        rf"\b(?:(?:n[oa]|nest[ae]|ess[ae]|proxim[oa]|na proxima|no proximo)\s+)?(?P<day>depois de amanha|hoje|amanha|{_WEEKDAY})(?:-feira)?\b"
    )),
    ("clock", re.compile(
        rf"\b(?:as|a(?= uma\b)|pelas|la pelas|para as|pras|ate as)\s+{_HOUR}{_MINUTE}(?:\s*(?:h|hs|hrs|horas?)\b)?"
        rf"(?:\s+(?:da|de)\s+{_PART})?(?!\w)"
    )),
    ("clock", re.compile(rf"\b(?P<hour>[01]?\d|2[0-3])(?::|h)(?P<minute>[0-5]\d)?(?:\s+(?:da|de)\s+{_PART})?(?!\w)")),
    ("noon", re.compile(r"\b(?:ao |a |as )?(?P<noon>meio-dia|meio dia|meia-noite|meia noite)\b")),
    ("part", re.compile(rf"\b(?:de|a|pela|na|nesta|esta|essa)\s+{_PART}\b")),
]
_PART_HOURS = {"manha": 8, "tarde": 15, "noite": 20, "madrugada": 3}


def _amount(raw: str) -> float:
    return float(raw) if raw.isdigit() else float(_AMOUNT_WORDS[raw])


def find_when(folded: str, now: datetime | None = None, wake: bool = False) -> tuple[str | None, str, list[tuple[int, int]]]:
    """Quando, em português → formato do agendador ("amanha 08:00", "+30m", "18:30").

    Devolve (quando, recorrência, trechos usados) para o chamador tirar o horário do texto.
    """
    now = now or datetime.now()
    found: dict[str, re.Match[str]] = {}
    spans: list[tuple[int, int]] = []
    for kind, pattern in _WHEN_PATTERNS:
        if kind in found:
            continue
        for match in pattern.finditer(folded):
            if not any(start < match.end() and match.start() < end for start, end in spans):
                found[kind] = match
                spans.append(match.span())
                break

    recurrence, interval = "none", None
    if "every" in found:
        match = found["every"]
        interval = max(5, round(_amount(match["amount"]) * (60 if match["unit"].startswith("h") else 1)))
        recurrence = f"every:{interval}"
    elif "recur" in found:
        word = found["recur"]["recur"]
        recurrence = (
            "daily" if word in {"todo dia", "todos os dias", "diariamente"}
            else "weekdays" if word in {"dias uteis", "de segunda a sexta"} else "weekly"
        )
    elif "weekly" in found:
        recurrence = "weekly"

    if "relative" in found or "soon" in found:
        if "relative" in found:
            match = found["relative"]
            unit = match["unit"]
            scale = 1 if unit.startswith("min") else 1440 if unit.startswith("d") else 10080 if unit.startswith("s") else 60
            minutes = max(1, round(_amount(match["amount"]) * scale))
        else:
            minutes = 15
        return f"+{minutes}m", recurrence, spans

    hour = minute = None
    period = None
    if "clock" in found:
        match = found["clock"]
        raw = match["hour"]
        hour = int(raw) if raw.isdigit() else _HOUR_WORDS[raw]
        raw_minute = match.groupdict().get("minute")
        minute = (int(raw_minute) if raw_minute.isdigit() else _MINUTE_WORDS[raw_minute]) if raw_minute else 0
        period = match.groupdict().get("period")
    elif "noon" in found:
        hour, minute = (12, 0) if "dia" in found["noon"]["noon"] else (0, 0)
    if "part" in found:
        period = period or found["part"]["period"]
    if hour is None and period:
        hour, minute = _PART_HOURS[period], 0
    elif hour is not None and period in {"tarde", "noite"} and hour < 12:
        hour += 12
    day = found["weekly"]["day"] if "weekly" in found else found["day"]["day"] if "day" in found else None
    if (hour is not None and 1 <= hour <= 11 and not period and not wake and recurrence == "none"
            and day in {None, "hoje"}):
        candidate = now.replace(hour=hour, minute=minute or 0, second=0, microsecond=0)
        if candidate <= now < candidate + timedelta(hours=12):
            hour += 12

    clock = f"{hour:02d}:{minute or 0:02d}" if hour is not None else None
    if day == "depois de amanha":
        when = f"{(now + timedelta(days=2)).date().isoformat()} {clock or '09:00'}"
    elif day:
        when = f"{day} {clock}" if clock else day
    elif clock:
        when = clock
    elif interval:
        when = f"+{interval}m"
    elif recurrence != "none":
        when = "09:00"
    else:
        when = None
    return when, recurrence, spans


def _reminder(slots, text, folded):
    rest = slots["rest"] if "rest" in slots else text
    wake = bool(slots.get("wake"))
    when, recurrence, spans = find_when(fold(rest), wake=wake)
    task = rest
    for start, end in sorted(spans, reverse=True):
        task = task[:start] + " " + task[end:]
    if "rest" not in slots or slots.get("mid"):
        task = re.sub(r"^(?:.{0,40}?\s)?(?:me\s+)?(?:lembr|avis|alert)\w*(?:-me)?(?=\s|$)", " ", task, count=1, flags=re.I)
    task = re.sub(r"\s+", " ", task)
    for _ in range(4):
        task = task.strip(" ,;:-")
        task = re.sub(r"^(?:de\s+)?me\s+(?:avisar|lembrar|alertar)\s+(?:de|da|do|pra|para|que)\b\s*", "", task, flags=re.I)
        task = re.sub(r"^(?:de|da|do|pra|para|que|e|me|eu|a gente)\b\s*", "", task, flags=re.I)
        task = re.sub(r"\s+(?:de|da|do|pra|para|as|às|a|à|no|na|em|e)$", "", task, flags=re.I)
    task = clean(task)
    explicit = fold(slots.get("explicit", ""))
    if not task:
        task = "Acordar" if wake else "Alarme" if explicit in {"alarme", "despertador"} else ""
    if not when and not explicit and not wake and not re.match(r"[a-z]+(?:ar|er|ir|or)\b", fold(task)):
        raise Reject("não parece lembrete")
    args: Args = {}
    if task:
        args["text"] = task[0].upper() + task[1:]
    if when:
        args["when"] = when
    if recurrence != "none":
        args["recurrence"] = recurrence
    return args


def _reminder_target(slots, text, folded):
    """Número do lembrete ou parte do texto dele ("apaga o lembrete do dentista")."""
    match = re.search(r"(\d+)", slots.get("id") or ("" if "rest" in slots else text))
    if match:
        return {"id": int(match.group(1))}
    words = slots["rest"] if "rest" in slots else text
    if "rest" not in slots and (len(words.split()) > 4 or re.search(r"\b(?:cancel|apag|remov|exclu|desativ)", folded)):
        return {}
    words = re.sub(r"^\s*(?:d[aoe]s?|sobre|que|com|para|pra)\s+", "", clean(words), flags=re.I)
    words = re.sub(r"^(?:o|a)\s+(?:d[aoe]\s+)?", "", words, flags=re.I).strip()
    return {"text": words} if len(words) >= 2 else {}


def _screenshot(slots, text, folded):
    return {"describe": True} if re.search(r"\bo que (?:tem|aparece|esta)|\b(?:analis|descrev)", folded) else {}


def _clipboard_write(slots, text, folded):
    value = clean(slots.get("text", ""))
    if not value:
        raise Reject("nada para copiar")
    return {"text": value}


_SHELL_BINARIES = (
    r"git|dir|ls|ipconfig|ping|python|py|pip|npm|npx|node|whoami|hostname|systeminfo|tasklist|"
    r"netstat|nslookup|tracert|where|echo|type|cat|pwd|docker|cargo|go|java|dotnet|winget|choco|"
    r"get-\w+|set-\w+|test-\w+|uv|poetry|pytest|ruff|code|cursor"
)


def _shell(slots, text, folded):
    command = clean(slots.get("command", "")).strip("`")
    if not command:
        raise Reject("sem comando")
    explicit = re.search(r"\b(?:comando|terminal|powershell|shell|prompt|cmd|console)\b", folded)
    if not explicit and not re.match(rf"(?:{_SHELL_BINARIES})\b", fold(command)):
        raise Reject("não parece comando")
    return {"command": command}


def _python(slots, text, folded):
    code = slots.get("code", "").strip()
    fence = re.search(r"```(?:python|py)?\s*\n?(.*?)```", code, re.S)
    code = (fence.group(1) if fence else code).strip().strip("`").strip()
    if not re.search(r"[(=\n]|\bimport\b|\bprint\b", code):
        raise Reject("não parece código")
    return {"code": code}


_MEDIA_KINDS = {"filme": "filme", "documentario": "filme", "serie": "serie", "seriado": "serie",
                "novela": "serie", "anime": "desenho", "desenho": "desenho"}


def _media(slots, text, folded):
    query = _drop_articles(clean(slots["query"])) if "query" in slots else loose(text, folded)
    query = re.sub(r"^(?:filme|serie|seriado|anime|desenho|novela|documentario)\s+", "", query, flags=re.I)
    if len(query) < 2:
        raise Reject("sem título")
    args: Args = {"query": query}
    kind = fold(slots.get("kind", ""))
    if kind in _MEDIA_KINDS:
        args["kind"] = _MEDIA_KINDS[kind]
    return args


def _prompt(slots, text, folded):
    prompt = clean(slots.get("prompt", ""))
    prompt = re.sub(r"^(?:de |do |da |com |mostrando |sobre )", "", prompt, flags=re.I)
    if len(prompt) < 3:
        raise Reject("sem descrição")
    return {"prompt": prompt}


def _video(slots, text, folded):
    if not re.search(r"\b(?:video|animacao|clipe)\b", folded):
        raise Reject("não é vídeo")
    prompt = clean(slots.get("prompt", ""))
    prompt = re.sub(r"^(?:de |do |da |com |mostrando |sobre )", "", prompt, flags=re.I)
    if prompt.lower() in {"video", "animacao", "clipe", "um video", "uma animacao"}:
        prompt = ""
    prompt = re.sub(r"^(?:busca|pesquisa|grounding)\s+(?:de |do |da )?", "", prompt, flags=re.I)
    args: Args = {"prompt": prompt}
    if re.search(r"\b(?:com busca|com pesquisa|ground)\b", folded):
        args["ground"] = True
        args["search_types"] = ["video_search", "web_search"]
    return args


def _image(slots, text, folded):
    if not re.search(r"\b(?:imagem|foto|figura|ilustracao|arte|desenho|pintura|wallpaper|logo|logotipo)\b|^(?:desenh|ilustr)", folded):
        raise Reject("não é imagem")
    prompt = clean(slots.get("prompt", ""))
    prompt = re.sub(r"^(?:de |do |da |com |mostrando |sobre )", "", prompt, flags=re.I)
    if prompt.lower() in {"imagem", "foto", "figura", "arte", "desenho", "uma imagem", "um desenho"}:
        prompt = ""
    prompt = re.sub(r"^(?:busca|pesquisa|grounding)\s+(?:de |do |da )?", "", prompt, flags=re.I)
    args: Args = {"prompt": prompt}
    if re.search(r"\b(?:com busca|com pesquisa|ground|infografico)\b", folded):
        args["ground"] = True
        args["search_types"] = ["web_search", "image_search"]
    return args


def _camera(slots, text, folded):
    return {"source": "phone"} if re.search(r"\b(?:celular|telefone|smartphone)\b", folded) else {}


_SECURITY_WORDS = r"virus|malware|seguro|segura|ameaca|defender|antivirus|escane|varr|suspeit|perigos|infect|trojan|confiavel"


def _scan(slots, text, folded, root=None):
    if not re.search(rf"\b(?:{_SECURITY_WORDS})", folded):
        raise Reject("não é varredura")
    path = find_path(slots.get("rest", "") or text, root)
    if path is None:
        raise Reject("sem arquivo")
    return {"path": path}


def _with_reason(finder: str):
    def build(slots, text, folded, root=None):
        target = _finders[finder](slots.get("rest", "") or text, root)
        if target is None:
            raise Reject(f"sem {finder}")
        args: Args = {finder: target}
        reason = clean(slots.get("reason", ""))
        if reason:
            args["reason"] = reason
        return args

    return build


def _release(slots, text, folded):
    identifier = (slots.get("id") or "").strip()
    if not re.fullmatch(r"[a-f0-9]{6,64}", fold(identifier)):
        raise Reject("sem id")
    return {"id": identifier.lower()}


def _download(slots, text, folded):
    url = find_url(slots.get("url", "") or text)
    if not url:
        raise Reject("sem URL")
    args: Args = {"url": url}
    filename = clean(slots.get("filename", ""))
    if filename:
        args["filename"] = filename
    return args


def _hash(slots, text, folded, root=None):
    algorithm = re.search(r"\b(md5|sha-?1|sha-?256|sha-?512)\b", folded)
    args: Args = {"algorithm": algorithm.group(1).replace("-", "")} if algorithm else {}
    path = find_path(slots.get("rest", ""), root)
    if path:
        args["path"] = path
        return args
    quoted = _quoted(text)
    if quoted:
        args["text"] = quoted
        return args
    tail = _span(text, folded, r"\b(?:do texto|da palavra|da frase|de)\s+(.+)$")
    if not tail:
        raise Reject("sem dado")
    args["text"] = clean(tail)
    return args


def _dns(slots, text, folded):
    domain = find_domain(slots.get("rest", "") or text)
    if not domain:
        raise Reject("sem domínio")
    args: Args = {"domain": domain}
    record = re.search(r"\b(aaaa|mx|txt|ns|cname|soa)\b", folded) or (
        re.search(r"\bregistros?\s+(a)\b", folded)
    )
    if record:
        args["record_type"] = record.group(1).upper()
    return args


def _tls(slots, text, folded):
    host = find_domain(slots.get("rest", "") or text)
    if not host:
        raise Reject("sem host")
    args: Args = {"host": host}
    port = re.search(r"\bporta\s+(\d{2,5})\b", folded)
    if port:
        args["port"] = int(port.group(1))
    return args


_THREATS = [
    (r"phishing|golpe|link falso|e-?mail falso", "phishing"),
    (r"malware|virus|trojan|ransomware|spyware|worm", "malware"),
    (r"invasao|acesso nao autorizado|invadi\w*|login estranho|intrus", "acesso_nao_autorizado"),
]


def _threat(slots, text, folded):
    kind = next((name for pattern, name in _THREATS if re.search(pattern, folded)), "outro")
    description = clean(re.sub(r"^\s*[:,-]\s*", "", slots.get("rest", ""))) or clean(text)
    return {"kind": kind, "description": description}


def _limit(words: str, key: str = "limit"):
    def build(slots, text, folded):
        value = _int_near(folded, words)
        return {key: value} if value else {}

    return build


def _read_email(slots, text, folded):
    args: Args = {}
    count = _int_near(folded, r"e-?mails?|emails?|mensagens|ultim\w+")
    if count:
        args["limit"] = count
    if re.search(r"\b(?:nao lid\w*|novos?|novas?|chegou|chegaram)\b", folded):
        args["unread_only"] = True
    return args


def _send_email(slots, text, folded):
    rest = slots["rest"] if "rest" in slots else text
    to = find_email(rest)
    if not to:
        raise Reject("sem destinatário")
    rest_folded = fold(rest)
    args: Args = {"to": to}
    body_match = re.search(
        r"(?:dizendo|falando(?: que)?|com (?:o )?(?:texto|corpo)|com a mensagem|e (?:diga|fale|escreva)(?: que)?|:)\s*(.+)$",
        rest_folded,
        re.S,
    )
    subject_match = re.search(
        r"(?:com (?:o )?assunto|assunto|sobre)\s*:?\s*(.+?)(?=\s+(?:dizendo|falando|com (?:o )?(?:texto|corpo)|com a mensagem|e (?:diga|fale|escreva))|\s*:|$)",
        rest_folded,
    )
    if body_match:
        args["body"] = clean(rest[body_match.start(1):body_match.end(1)])
    if subject_match and (not body_match or subject_match.start() < body_match.start()):
        args["subject"] = clean(rest[subject_match.start(1):subject_match.end(1)])
    if "body" in args and "subject" not in args:
        first = re.split(r"(?<=[.!?])\s", args["body"], maxsplit=1)[0]
        args["subject"] = first[:60]
    return args


def _whatsapp(slots, text, folded):
    rest = slots["rest"] if "rest" in slots else text
    rest_folded = fold(rest)
    args: Args = {}
    phone = find_phone(rest)
    if phone:
        args["phone"] = phone
    quoted = _quoted(rest)
    message = None
    if quoted:
        message = quoted
    else:
        match = re.search(r"(?:dizendo|falando(?: que)?|com a mensagem|com o texto|escrito|:)\s*(.+)$", rest_folded, re.S)
        if match:
            message = rest[match.start(1):match.end(1)]
    if message and clean(message):
        args["text"] = clean(message)
    return args


_HOME_ACTIONS = [
    (r"acend|lig|ativ", "on"), (r"apag|deslig|desativ", "off"), (r"altern|inverte", "toggle"),
    (r"abr", "open"), (r"fech", "close"), (r"paus", "pause"), (r"to(?:c|qu)|play|continu|retom", "play"),
    (r"proxim|avanc|pul", "next"), (r"anterior|volt", "previous"), (r"silenci|mut", "mute"),
]


def _home_set(slots, text, folded):
    device = _device(folded)
    if device is None:
        raise Reject("sem aparelho")
    domain, name = device
    if domain in {"lock", "alarm_control_panel"}:
        raise Reject("use home_secure")
    args: Args = {"entity_id": f"{domain}.{name}"}
    verb = fold(slots.get("verb", ""))
    percent = re.search(r"(\d{1,3})\s*(?:%|por cento)", folded)
    degrees = re.search(r"(\d{2})\s*(?:graus|°)", folded)
    if re.search(r"\bvolume\b", folded):
        args["action"] = "volume"
        if percent:
            args["value"] = round(int(percent.group(1)) / 100, 2)
        return args
    action = next((name for stem, name in _HOME_ACTIONS if re.match(stem, verb)), None)
    if domain == "light" and percent:
        action = "on"
        args["brightness_pct"] = int(percent.group(1))
    if domain == "climate" and degrees:
        action = "on"
        args["temperature"] = int(degrees.group(1))
    if action is None:
        raise Reject("sem ação")
    if domain == "cover" and action in {"on", "off"}:
        action = "open" if action == "on" else "close"
    args["action"] = action
    return args


def _home_secure(slots, text, folded):
    if re.search(r"\b(?:alarme|despertador)\s*(?:numero\s*)?#?\s*\d+\b", folded):
        raise Reject("alarme com número é lembrete")
    if not re.search(r"\b(?:portas?|fechaduras?|alarmes?|portao)\b", folded):
        if re.match(r"(?:des)?tran(?:c|qu)\w*\s+(?:tudo|a casa|geral)\b", folded):
            return {"action": "unlock" if folded.startswith("des") else "lock"}
        raise Reject("sem fechadura, alarme ou portão")
    if re.search(r"\balarme\b", folded):
        entity = "alarm_control_panel.casa"
        if re.search(r"\b(?:desarm|desativ|deslig)", folded):
            action = "disarm"
        elif re.search(r"\b(?:em casa|casa)\b.*\b(?:modo|ficar)|\bmodo casa\b", folded):
            action = "arm_home"
        elif re.search(r"\bnoite\b", folded):
            action = "arm_night"
        else:
            action = "arm_away"
    elif re.search(r"\bportao\b", folded):
        entity = "cover.portao"
        action = "open" if re.search(r"\babr", folded) else "close"
    else:
        room = re.search(r"\b(?:porta|fechadura)(?:\s+d[aoe]s?\s+(\w+))?", folded)
        entity = f"lock.{_slug('porta_' + room.group(1)) if room and room.group(1) else 'porta'}"
        action = "unlock" if re.search(r"\b(?:destran(?:c|qu)|abr|liber)", folded) else "lock"
    return {"entity_id": entity, "action": action}


def _home_list(slots, text, folded):
    device = _device(folded)
    return {"domain": device[0]} if device else {}


def _earthquakes(slots, text, folded):
    args: Args = {}
    days = _int_near(folded, r"dias?")
    if days:
        args["days"] = days
    elif re.search(r"\b(?:hoje|24 horas)\b", folded):
        args["days"] = 1
    elif re.search(r"\bsemana\b", folded):
        args["days"] = 7
    elif re.search(r"\bmes\b", folded):
        args["days"] = 30
    magnitude = re.search(r"(?:magnitude|acima de|maior(?:es)? que|mais de)\s*(\d+(?:[.,]\d+)?)", folded)
    if magnitude:
        args["min_magnitude"] = float(magnitude.group(1).replace(",", "."))
    return args


def _dims(folded: str) -> tuple[float, float, float | None] | None:
    match = re.search(
        r"(\d+(?:[.,]\d+)?)\s*(?:m|metros|mm|cm)?\s*(?:x|por)\s*(\d+(?:[.,]\d+)?)"
        r"(?:\s*(?:m|metros|mm|cm)?\s*(?:x|por)\s*(\d+(?:[.,]\d+)?))?",
        folded,
    )
    if not match:
        return None
    values = [float(group.replace(",", ".")) if group else None for group in match.groups()]
    return values[0], values[1], values[2]


def _floorplan(slots, text, folded):
    args: Args = {}
    dims = _dims(folded)
    if dims:
        args["width_m"], args["depth_m"] = dims[0], dims[1]
    name = _span(text, folded, r"\b(?:chamad[ao]|com (?:o )?nome|nome)\s+['\"“]?(.+?)['\"”]?$")
    if not name:
        name = _span(text, folded, r"\bplanta(?: baixa)? d[eoa]s? (?:um |uma )?((?:casa|apartamento|escritorio|sobrado|loja|galpao|chale|kitnet|studio)(?: [a-z ]+?)?)(?:\s+(?:de|com)\b|$)")
    args["name"] = clean(name) if name else "planta"
    return args


_SCAD_TEMPLATES = [
    (r"gabinete|case|caixa com tampa|enclosure|caixinha para", "enclosure"),
    (r"caixa|cubo|bloco", "box"),
    (r"suporte|cantoneira|bracket|esquadro", "bracket"),
    (r"cilindro|tubo|pino|disco", "cylinder"),
]


def _scad(slots, text, folded):
    template = next((name for pattern, name in _SCAD_TEMPLATES if re.search(rf"\b(?:{pattern})\b", folded)), "box")
    args: Args = {"template": template}
    dims = _dims(folded)
    if dims:
        scale = 10 if re.search(r"\bcm\b", folded) else 1
        args["width_mm"] = dims[0] * scale
        args["depth_mm"] = dims[1] * scale
        if dims[2] is not None:
            args["height_mm"] = dims[2] * scale
    name = _span(text, folded, r"\b(?:chamad[ao]|com (?:o )?nome)\s+['\"“]?(.+?)['\"”]?$")
    args["name"] = clean(name) if name else {"box": "caixa", "enclosure": "gabinete", "bracket": "suporte", "cylinder": "cilindro"}[template]
    return args


def _simulate(slots, text, folded):
    rest = slots.get("rest", "") or text
    folded_all = fold(rest) if rest else folded
    name = _span(rest, folded_all, r"\b(?:chamad[ao]|projeto|casa|peca|modelo)\s+['\"“]?(.+?)['\"”]?$")
    name = clean(name or rest)
    name = _drop_articles(name)
    if re.search(r"\b(?:peca|stl|impress|hardware|gabinete|caixa|suporte|cilindro)\b", folded):
        kind = "hardware"
    elif re.search(r"\b(?:civil|viga|laje|estrutura|estrutural)\b", folded):
        kind = "civil"
    else:
        kind = "arquitetura"
    args: Args = {"kind": kind, "name": name if len(name) >= 2 else "projeto"}
    dims = _dims(folded)
    if dims:
        if kind == "hardware":
            args["width_mm"], args["depth_mm"] = dims[0], dims[1]
            if dims[2] is not None:
                args["height_mm"] = dims[2]
        else:
            args["width_m"], args["depth_m"] = dims[0], dims[1]
    return args


def _project(slots, text, folded):
    kind = fold(slots.get("kind", "")) or "arquitetura"
    rest = slots.get("rest", "")
    title = _span(rest, fold(rest), r"\b(?:chamado|com (?:o )?nome|de nome|para|:)\s*['\"“]?(.+?)['\"”]?$")
    title = clean(title or rest)
    title = _drop_articles(title)
    if len(title) < 2:
        raise Reject("sem título")
    return {"title": title, "kind": kind}


def _train(slots, text, folded):
    topics = clean(slots.get("topics", ""))
    if len(topics) < 3 or re.fullmatch(r"(?:seu|o|a|sua)?\s*(?:modelo|llm|ia|rede|cerebro)", fold(topics)):
        raise Reject("sem tema")
    return {"topics": topics}


_WINDOW_TAIL = r"(?:\s+(?:n[ao]|d[ao])\s+janela(?:\s+d[aeo])?\s+(?P<window>.+))?$"
_THIS_WINDOW = re.compile(r"^(?:em foco|atual|ativa|aberta|aqui|esta|essa)$")


def _window(slots) -> str:
    window = _drop_articles(clean(slots.get("window", "")))
    return "" if _THIS_WINDOW.match(fold(window)) else window


def _delegate(slots, text, folded):
    from .subagents import split_tasks

    tasks = split_tasks(slots.get("tasks", ""))
    if not tasks:
        raise Reject("sem tarefas")
    return {"tasks": "; ".join(tasks)}


def _ui_inspect(slots, text, folded):
    window = _window(slots)
    return {"window": window} if window else {}


def _ui_click(slots, text, folded):
    name = clean(slots.get("name", ""))
    if not name:
        raise Reject("sem controle")
    args: Args = {"name": name}
    window = _window(slots)
    if window:
        args["window"] = window
    return args


def _ui_type(slots, text, folded):
    value = clean(slots.get("text", ""))
    if not value:
        raise Reject("sem texto")
    args: Args = {"text": value}
    name = clean(slots.get("name", ""))
    if name:
        args["name"] = name
    window = _window(slots)
    if window:
        args["window"] = window
    return args


def _window_focus(slots, text, folded):
    title = _drop_articles(clean(slots.get("title", "")))
    if not title:
        raise Reject("sem janela")
    return {"title": title}


_RULE_HEAD = re.compile(
    r"\b(?:luz(?:es)?|lampadas?|tomadas?|tv|televisao|ventilador|ar|cortinas?|persianas?|ram|cpu|memoria|bateria|"
    r"sensor|aparelho|[a-z_]+\.[a-z0-9_]+)\b|^tod[oa]s? (?:os |as )?dias?\b"
)
_RULE_TAIL = re.compile(
    r"^(?:lig|deslig|acend|apag|altern|invert|abr|fech)\w*\s|^(?:ativ|aplic|us)\w*\s+(?:a\s+)?cena\b|"
    r"^(?:me\s+)?(?:avis|notifi|alert)\w*"
)


def _automation_create(slots, text, folded):
    rule = clean(slots.get("rule", ""))
    if not rule:
        raise Reject("sem regra")
    args: Args = {"rule": rule}
    if clean(slots.get("name", "")):
        args["name"] = clean(slots["name"])
    if "explicit" in slots:
        return args
    # Sem "crie a automação": só é automação se falar de aparelho/sensor/horário e de uma ação da casa.
    plain = fold(rule)
    head, _, tail = plain.partition(",")
    if re.match(r"^quando eu\b", plain) or not _RULE_HEAD.search(head) or not _RULE_TAIL.match(tail.strip()):
        raise Reject("não é regra da casa")
    return args


def _home_add(slots, text, folded):
    name = _drop_articles(clean(slots.get("name", "")))
    if not name:
        raise Reject("sem nome")
    args: Args = {"name": name}
    if fold(name).startswith("sensor"):
        args["domain"] = "sensor"
    if slots.get("on") and slots.get("off"):
        args["on_url"], args["off_url"] = clean(slots["on"]), clean(slots["off"])
    if slots.get("topic"):
        args["command_topic"] = slots["topic"].strip().rstrip(".,;")
    if slots.get("state"):
        args["state_topic"] = slots["state"].strip().rstrip(".,;")
    return args


def _hue_pair(slots, text, folded):
    return {"host": slots["host"]} if slots.get("host") else {}


def _named(key: str = "name"):
    def extract(slots, text, folded):
        value = _drop_articles(clean(slots.get("name", "")))
        if not value:
            raise Reject("sem nome")
        return {key: value}

    return extract


def _automation_set(slots, text, folded):
    name = clean(slots.get("name", ""))
    if not name:
        raise Reject("sem nome")
    return {"name": name, "enabled": not re.match(r"(?:desativ|deslig|paus|suspend)", fold(slots.get("verb", "")))}


TOOLS = [
    # --------------------------------- núcleo da casa (antes dos verbos gerais)
    Intent(
        "automation_create", "criar uma automação da casa",
        ("crie a automação: quando a luz da sala ligar, desligue a luz da cozinha",
         "quando a ram passar de 90, me avise", "todo dia às 22:00, desligue a luz da sala",
         "crie uma regra: quando a tomada do escritório desligar, me avise",
         "quando a luz do quarto apagar, ative a cena noite"),
        _p(r"^(?P<explicit>)(?:cri\w+|adicion\w+|nova|fac\w+|faz\w*)\s+(?:uma |a )?(?:automacao|regra)"
           r"(?:\s+chamada\s+(?P<name>[^:,]+))?\s*[:,-]?\s*(?P<rule>.+)$",
           r"^(?P<rule>(?:quando|sempre que|toda vez que|assim que)\s+.+,\s*.+)$",
           r"^(?P<rule>tod[oa]s? (?:os |as )?dias? as \d.+,\s*.+)$"),
        _automation_create, ("rule",),
        ask={"rule": "Qual a regra? Por exemplo: quando a luz da sala ligar, desligue a luz da cozinha."},
    ),
    Intent(
        "automation_list", "listar as automações",
        ("quais automações eu tenho", "liste as automações", "mostre as regras da casa", "quais automações estão ativas"),
        _p(r"^(?:quais|list\w*|mostr\w*|ver)\s+(?:as |minhas )?(?:automacoes|regras)"
           r"(?: (?:que )?(?:eu )?tenho| da casa| ativas| estao ativas| existem)?$"),
    ),
    Intent(
        "automation_set", "ligar ou desligar uma automação",
        ("desative a automação {scene}", "ative a automação {scene}", "pause a regra {scene}"),
        _p(rf"^(?P<verb>{V('ativ', 'reativ', 'lig', 'desativ', 'deslig', 'paus', 'suspend')})\s+(?:a )?(?:automacao|regra)\s+(?P<name>.+)$"),
        _automation_set, ("name",),
        ask={"name": "Qual automação?"},
    ),
    Intent(
        "automation_remove", "apagar uma automação",
        ("apague a automação {scene}", "remova a regra {scene}", "exclua a automação {scene}"),
        _p(rf"^{V('remov', 'apag', 'exclu', 'delet')}\s+(?:a )?(?:automacao|regra)\s+(?P<name>.+)$"),
        _named(), ("name",),
        ask={"name": "Qual automação?"},
    ),
    Intent(
        "scene_save", "salvar uma cena",
        ("salve a cena {scene}", "guarde a cena {scene}", "crie a cena {scene}", "grave essa cena como {scene}"),
        _p(rf"^{V('salv', 'guard', 'cri', 'grav')}\s+(?:a |uma |essa |esta )?cena(?: como| chamada)?\s+(?P<name>.+)$"),
        _named(), ("name",),
        ask={"name": "Qual o nome da cena?"},
    ),
    Intent(
        "scene_activate", "ativar uma cena",
        ("ative a cena {scene}", "aplique a cena {scene}", "use a cena {scene}", "coloque na cena {scene}"),
        _p(rf"^(?:{V('ativ', 'aplic', 'lig', 'coloc')}|use|usar)\s+(?:a |na )?cena\s+(?P<name>.+)$"),
        _named(), ("name",),
        ask={"name": "Qual cena?"},
    ),
    Intent(
        "scene_list", "listar as cenas",
        ("quais cenas eu tenho", "liste as cenas", "mostre as cenas salvas"),
        _p(r"^(?:quais|list\w*|mostr\w*|ver)\s+(?:as |minhas )?cenas(?: (?:que )?(?:eu )?tenho| salvas| da casa| existem)?$"),
    ),
    Intent(
        "home_add", "criar um aparelho na casa deste PC",
        ("adicione o aparelho {device}", "crie o aparelho {device}", "cadastre o dispositivo {device}",
         "adicione o aparelho {device} com ligar {url} e desligar {url}",
         "adicione o aparelho {device} por mqtt no tópico cmnd/sala/POWER",
         "adicione o sensor de temperatura por mqtt com estado casa/sala/temperatura"),
        _p(rf"^{V('adicion', 'cadastr', 'cri', 'registr')}\s+(?:o |a |um |uma )?(?:nov[oa] )?(?:aparelho|dispositivo)\s+"
           r"(?P<name>.+?)(?:\s+com\s+ligar\s+(?P<on>\S+)\s+e\s+desligar\s+(?P<off>\S+))?"
           r"(?:\s+(?:por|via|com|no)\s+mqtt(?:\s+(?:no |com )?(?:topico|comando)\s+(?P<topic>\S+))?"
           r"(?:\s+(?:e )?(?:com )?estado(?: em| no topico)?\s+(?P<state>\S+))?)?$",
           rf"^{V('adicion', 'cadastr', 'cri', 'registr')}\s+(?:o |a |um )?(?P<name>sensor .+?)\s+(?:por|via|com|no)\s+mqtt"
           r"\s+(?:com |no )?(?:estado|topico)(?: em)?\s+(?P<state>\S+)$"),
        _home_add, ("name",),
        ask={"name": "Qual o nome do aparelho? Por exemplo: luz da sala."},
    ),
    Intent(
        "hue_pair", "parear a ponte Philips Hue",
        ("pareie a ponte hue", "conecte a ponte hue 192.168.0.20", "parear com a hue", "importe as luzes da hue"),
        _p(rf"^(?:{V('pare', 'conect', 'integr', 'vincul')})\s+(?:com )?(?:a |o )?(?:ponte |bridge )?(?:philips )?hue"
           r"(?:\s+(?:em |no ip |ip )?(?P<host>\d{1,3}(?:\.\d{1,3}){3}))?$",
           rf"^{V('import', 'traz', 'puxe', 'pux')}\s+(?:as )?(?:luzes|lampadas) da (?:ponte )?hue$"),
        _hue_pair,
    ),
    Intent(
        "home_remove", "remover um aparelho da casa deste PC",
        ("remova o aparelho {device}", "apague o dispositivo {device}", "exclua o aparelho {device}"),
        _p(rf"^{V('remov', 'apag', 'exclu', 'delet')}\s+(?:o |a )?(?:aparelho|dispositivo)\s+(?P<name>.+)$"),
        _named(), ("name",),
        ask={"name": "Qual aparelho?"},
    ),
    Intent(
        "home_history", "ver o histórico de um aparelho",
        ("histórico da {device}", "mostre o histórico da {device}", "quando a {device} mudou de estado"),
        _p(r"^(?:(?:mostr\w*|ver|list\w*) )?(?:o )?historico d[aoe]s?\s+(?!seguranca\b|conversas?\b|navegacao\b|buscas?\b)(?P<name>.+)$",
           r"^quando (?:foi que )?(?P<name>.+?) (?:mudou(?: de estado)?|foi (?:ligad|desligad|acionad)\w*)$"),
        _named(), ("name",),
        ask={"name": "De qual aparelho ou sensor?"},
    ),
    # ------------------------------------- subagentes (antes de qualquer verbo)
    Intent(
        "delegate", "dividir o pedido entre subagentes",
        ("em paralelo: pesquise {query}; quanto é {expr}", "faça ao mesmo tempo: onde fica {place}; o que é {topic}",
         "delegue as tarefas: status do sistema; quais janelas estão abertas",
         "com subagentes: pesquise {query}; onde fica {place}; quanto é {expr}",
         "divida em tarefas: o que é {topic}; pesquise {query}"),
        _p(r"^(?:(?:fac|faz|execut|rod|resolv)\w* )?(?:em paralelo|ao mesmo tempo|com subagentes?|dividindo em tarefas)"
           r"\s*[:,-]?\s*(?P<tasks>.+)$",
           r"^(?:deleg\w*\s+(?:as\s+)?tarefas?|divid\w*\s+em\s+tarefas?|deleg\w*\s*:)\s*[:,-]?\s*(?P<tasks>.+)$"),
        _delegate, ("tasks",),
        ask={"tasks": "Quais tarefas? Separe com ponto e vírgula."},
    ),
    # --------------------------------- automação de interface (antes da casa)
    Intent(
        "ui_type", "preencher um campo de uma janela",
        ("digite {wtext} no campo {control}", "preencha o campo {control} com {wtext}",
         "escreva {wtext} no campo {control} da janela {app}", "digita {wtext} no campo"),
        _p(rf"^{V('preench')}\s+(?:o |a )?(?:campo|caixa)\s+(?:de\s+)?(?P<name>.+?)\s+com\s+(?P<text>.+?)" + _WINDOW_TAIL,
           rf"^{V('digit', 'escrev', 'preench')}\s+(?P<text>.+?)\s+n[ao]\s+(?:campo|caixa)(?:\s+(?:de\s+)?(?P<name>.+?))?" + _WINDOW_TAIL),
        _ui_type, ("text",),
        ask={"text": "Qual texto devo colocar no campo?"},
    ),
    Intent(
        "ui_click", "acionar um botão ou controle de uma janela",
        ("clique no botão {control}", "aperte o botão {control} na janela {app}", "clica em {control}",
         "pressione o botão {control}", "clique no menu {control} da janela do {app}"),
        _p(rf"^{V('clic', 'apert', 'pression', 'acion')}\s+(?:n[ao]s?\s+|em\s+|o\s+|a\s+)?"
           r"(?:(?:botao|menu|aba|opcao|item|link|controle)\s+)?(?P<name>.+?)" + _WINDOW_TAIL),
        _ui_click, ("name",),
        ask={"name": "Qual botão ou controle?"},
    ),
    Intent(
        "ui_inspect", "listar os controles de uma janela",
        ("liste os controles da janela", "quais botões tem na janela do {app}", "o que dá para clicar nesta janela",
         "mostre os controles da janela {app}", "quais campos tem nesta janela"),
        _p(r"^(?:(?:list|mostr|ver)\w* )?(?:quais |que )?(?:os |as )?(?:controles|botoes|campos)\b"
           r"(?:.*?\bjanela(?:\s+d[aeo])?\s+(?P<window>.+))?",
           r"^o que da (?:para|pra) clicar\b(?:.*?\bjanela(?:\s+d[aeo])?\s+(?P<window>.+))?"),
        _ui_inspect,
    ),
    Intent(
        "window_focus", "trazer uma janela para frente",
        ("traga a janela do {app} para frente", "foca a janela {app}", "mude para a janela do {app}",
         "vá para a janela {app}", "ativa a janela do {app}"),
        _p(rf"^(?:{V('trag', 'traz', 'foc', 'ativ', 'mud', 'troc', 'altern')}|v(?:a|ai))\s+(?:para\s+|pra\s+)?(?:a\s+)?janela\s+"
           r"(?:d[aeo]\s+)?(?P<title>.+?)(?:\s+(?:para|pra)\s+(?:a\s+)?frente)?$"),
        _window_focus, ("title",),
        ask={"title": "Qual janela? Diga parte do título."},
    ),
    # --------------------------------------------------- casa (antes de "abrir")
    Intent(
        "home_secure", "controlar fechadura, alarme ou portão",
        ("tranque a porta", "destranque a porta da frente", "arme o alarme", "desarme o alarme",
         "abra o portão", "feche o portão", "ative o alarme no modo noite", "tranca a fechadura", "tranca tudo"),
        _p(rf"^(?:{V('tranc', 'destranc', 'arm', 'desarm')}|{V('fech', 'abr', 'ativ', 'desativ', 'lig', 'deslig')}\s+(?:a |o )?(?:porta|fechadura|alarme|portao))\b.*$"),
        _home_secure, ("entity_id", "action"),
        ask={"entity_id": "Qual fechadura, alarme ou portão? Por exemplo: a porta da frente."},
    ),
    Intent(
        "home_set", "controlar um aparelho da casa",
        ("acenda a luz da {room}", "apague a luz do {room}", "desligue a TV", "liga o ar-condicionado do {room}",
         "aumente o volume da TV para {pct}%", "abre a cortina da {room}", "pause a TV", "luz da {room} em {pct}%",
         "ligue a tomada da {room}", "coloque o ar em {temp} graus", "fecha a persiana do {room}",
         "acende as luzes", "desliga o ventilador do {room}"),
        _p(rf"^(?P<verb>{V('acend', 'apag', 'lig', 'deslig', 'ativ', 'desativ', 'altern', 'abr', 'fech', 'paus', 'toc', 'continu', 'retom', 'silenci', 'mut', 'aument', 'diminu', 'abaix', 'coloc', 'pul', 'volt', 'ajust', 'mud', 'bot', 'deix')})\b(?P<rest>.*)$",
           r"^(?:a |o )?(?P<rest>(?:luz|luzes|lampada|ar|tv)\b.*?\b\d+\s*(?:%|graus))$"),
        _home_set, ("entity_id", "action"),
        ask={"value": "Em qual volume, de 0 a 100%?"},
        extra=lambda args: ("value",) if args.get("action") == "volume" else (),
    ),
    Intent(
        "home_list", "listar os aparelhos da casa",
        ("quais luzes eu tenho", "liste os dispositivos da casa", "o que está ligado em casa",
         "mostre as entidades do Home Assistant", "status das luzes", "quais tomadas tenho"),
        _p(r"^(?!.*\b(?:inteligentes|na rede|rede local)\b)(?:(?:quais|que) (?:luzes|lampadas|aparelhos|dispositivos|entidades|tomadas|sensores|tvs?)\b|"
           r"(?:list|mostr)\w* (?:as |os )?(?:luzes|aparelhos|dispositivos|entidades|sensores|tomadas)|"
           r"(?:o )?(?:status|estado) d[aoe]s? (?:luzes|aparelhos|dispositivos|casa)|o que (?:esta|ta) ligado)"),
        _home_list,
    ),
    Intent(
        "home_discover", "descobrir aparelhos na rede",
        ("descubra aparelhos na rede", "procure dispositivos inteligentes na rede", "procure lâmpadas Hue",
         "quais dispositivos inteligentes tem na rede", "escaneie a rede de casa"),
        _p(rf"^(?:{V('descubr', 'procur', 'busc', 'encontr', 'escane', 'varr')})\s+(?:os |as |a )?(?:aparelhos|dispositivos|lampadas hue|hue|coisas|equipamentos|rede de casa|rede local)",
           r"^quais (?:aparelhos|dispositivos) inteligentes"),
    ),
    # ------------------------------------------------------------------- pc
    Intent(
        "system_status", "ver o estado do PC",
        ("como está o pc?", "status do sistema", "quanta memória ram livre?", "quanto espaço tem no disco?",
         "como anda o computador", "nível da bateria", "uso de cpu", "o pc tá lento"),
        _p(r"^(?:como (?:esta|anda|ta) (?:o )?(?:meu )?(?:pc|computador|notebook|sistema|desempenho)|"
           r"(?:status|estado|situacao|saude) d[oa] (?:pc|computador|notebook|sistema|maquina))\b",
           r"\b(?:memoria ram|uso d[ea] (?:cpu|memoria|ram|processador)|espaco (?:livre )?(?:n[oa]|em|do) (?:disco|hd|ssd)|"
           r"quanto (?:de )?espaco (?:livre|tem|sobrou)|quant[oa] (?:de )?(?:memoria|ram)|(?:nivel|carga|quanto) (?:d[ae] )?bateria|"
           r"bateria do (?:pc|notebook|computador))\b",
           r"\b(?:pc|computador|notebook|maquina)\b.{0,20}\b(?:lento|lenta|travando|pesado|esquentando|devagar)\b"),
    ),
    Intent(
        "window_list", "listar as janelas abertas",
        ("quais janelas estão abertas?", "liste as janelas abertas", "quais programas estão abertos?",
         "o que tá aberto no computador"),
        _p(r"^(?:quais|que) (?:janelas|programas|apps|aplicativos|aplicacoes) (?:estao |tao |tem |ficaram )?abert\w*",
           r"^(?:(?:list|mostr|ver)\w* )?(?:as )?janelas(?: abertas)?$",
           r"^o que (?:esta|ta|tem) abert[oa]\b"),
    ),
    Intent(
        "screenshot", "capturar a tela",
        ("tira um print", "captura a tela", "faz um print da tela", "o que tem na minha tela?", "screenshot"),
        _p(r"^(?:(?:tir|faz|fac|bat|da|mand)\w* (?:um |uma |o )?)?(?:print(?:screen)?|screenshot|captura de tela)"
           r"(?: d[ae] (?:minha )?tela)?(?!\s*\()(?!\w)",
           r"^(?:captur|print|fotograf)\w* (?:a |da )?(?:minha )?tela\b",
           r"^o que (?:tem|aparece|esta aparecendo|esta) na (?:minha )?tela"),
        _screenshot,
    ),
    Intent(
        "clipboard_write", "copiar para a área de transferência",
        ("copia {ctext} para a área de transferência", "copia isso: {ctext}"),
        _p(rf"^(?:{V('copi')})\s+(?P<text>.+?)\s+(?:para|pra|na|no) (?:a )?(?:area de transferencia|clipboard)$",
           rf"^(?:{V('copi')})\s+(?:isso|isto|o texto|esse texto|este texto|o seguinte)?\s*:\s*(?P<text>.+)$"),
        _clipboard_write, ("text",),
    ),
    Intent(
        "clipboard_read", "ler a área de transferência",
        ("o que tem na área de transferência?", "o que eu copiei?", "mostra o clipboard"),
        _p(r"^(?:(?:l|mostr|ver|diz|fal|exib)\w* )?(?:o que (?:tem|ha|esta) n[ao] |o conteudo d[ao] )?(?:minha )?"
           r"(?:a )?(?:area de transferencia|clipboard)$",
           r"^o que (?:eu )?(?:copiei|tinha copiado|esta copiado|ta copiado)"),
    ),
    Intent(
        "lock_screen", "bloquear a tela",
        ("bloqueia a tela", "trava o computador", "bloqueie o pc", "tranca o notebook"),
        _p(rf"^(?:{V('bloque', 'trav', 'tranc')})\s+(?:a |o )?(?:minha |meu )?(?:tela|pc|computador|sessao|notebook|windows|maquina)\b.*$"),
        reply=lambda args, result: "Pronto, bloqueei a tela.",
    ),
    # ------------------------------------------------------- conta e ciência
    Intent(
        "convert_units", "converter unidades",
        ("converta {conv.value} {conv.from} para {conv.to}", "quanto é {conv.value} {conv.from} em {conv.to}",
         "{conv.value} {conv.from} em {conv.to}", "transforme {conv.value} {conv.from} em {conv.to}",
         "quantos {conv.to} são {conv.value} {conv.from}", "passa {conv.value} {conv.from} pra {conv.to}"),
        _p(r"^(?:(?:converta|converter|converte|convert|transforme|transformar|transforma|passe|passar|passa|"
           r"quanto (?:e|da|sao|fica|seria)|quantos?|quantas?|qual (?:e )?o valor de)\s+)?(?:de\s+)?"
           r"(?P<value>-?\d[\d.,]*)\s*(?P<from_unit>[a-z°/²³][a-z°/²³\s.-]*?)\s+(?:para|pra|em|to|in)\s+(?P<to_unit>[a-z°/²³][a-z°/²³\s.-]*?)$",
           r"^(?:quantos?|quantas?)\s+(?P<to_unit>[a-z°/²³][a-z°/²³\s.-]*?)\s+(?:tem|ha|sao|cabem|equivalem a|da|dao|fazem)\s+"
           r"(?:em\s+)?(?P<value>-?\d[\d.,]*)\s*(?P<from_unit>[a-z°/²³][a-z°/²³\s.-]*?)$"),
        _convert, ("value", "from_unit", "to_unit"),
    ),
    Intent(
        "math", "fazer matemática simbólica",
        ("derive {fx}", "qual a derivada de {fx}", "integre {fx}", "calcule a integral de {fx}",
         "resolva a equação {eq}", "resolva {eq}", "simplifique {fx}", "fatore {fx}", "expanda {fx}",
         "encontre x em {eq}", "segunda derivada de {fx}"),
        _p(r"^(?:qual (?:e )?(?:a |o )?|calcul\w* (?:a |o )?|me (?:da|de) (?:a |o )?|(?:a )?)?(?P<verb>deriv\w*|integr\w*|resolv\w*|solucion\w*|"
           r"simplifi\w*|fator\w*|expand\w*|desenvolv\w*|limite|serie de taylor|encontr\w* (?:o )?x|ach\w* (?:o )?x|"
           r"segunda derivada|raiz(?:es)? da equacao)\b(?P<rest>.*)$"),
        _math, ("expression",),
    ),
    Intent(
        "calc", "calcular",
        ("quanto é {expr}", "quanto dá {expr}", "calcule {expr}", "calcula {expr} pra mim",
         "qual o resultado de {expr}", "faz a conta {expr}", "{expr}", "me diz quanto é {expr}",
         "resolve essa conta: {expr}", "quanto que é {expr}?"),
        _p(r"^(?:quanto (?:que )?(?:e|da|fica|seria|vale)|calcul(?:e|a|ar|ando)|qual (?:e )?(?:o )?(?:resultado|valor) d[ea]|"
           r"fa(?:z|ca|zer) (?:a |essa |esta )?conta(?: d[ea])?|resolv(?:e|a|er)(?: (?:a |essa |esta )?conta(?: d[ea])?)?|"
           r"(?:diz|fala) quanto (?:e|da)|conta)\s*:?\s+(?P<expression>.+)$",
           r"^(?P<expression>(?:raiz (?:quadrada|cubica)|fatorial) d[eao]s? .+)$",
           r"^(?:qual|quanto) (?:e |eh )?(?:a |o )?(?P<expression>(?:raiz(?: quadrada| cubica)?|fatorial) d[eao]s? \d[\d.,]*)\s*\??$",
           r"^(?P<expression>[\d\s.,+\-*/x×÷^()%!²³]+)$",
           r"^(?P<expression>(?:divid|multipli|som|subtrai)\w*\s+-?\d[\d.,]*\s+(?:por|com|e|mais|de)\s+-?\d[\d.,]*)$",
           rf"^(?:-?\d|(?:{'|'.join(_NUMBER_WORDS)})\b).*\b(?:vezes|mais|menos|dividido|multiplicado|elevado|"
           r"ao quadrado|ao cubo|por cento)\b"),
        _calc, ("expression",),
        ask={"expression": "Qual conta?"},
    ),
    Intent(
        "constant", "consultar uma constante física",
        ("qual é a {const}", "qual o valor da {const}", "quanto vale a {const}", "me diz a {const}",
         "liste as constantes físicas", "valor da {const}"),
        _p(r"^(?:qual (?:e )?(?:o |a )?(?:valor (?:d[aoe] )?)?|quanto vale (?:o |a )?|valor d[aoe] |diz (?:o |a )?|"
           r"(?:a )?constante )(?P<rest>.+)$",
           r"^(?P<rest>(?:list\w*|quais(?: sao)?)\s+(?:as )?constantes(?: fisicas)?)$"),
        _constant,
    ),
    Intent(
        "earthquakes", "ver terremotos recentes",
        ("teve terremoto hoje?", "sismos recentes", "terremotos dos últimos {days} dias",
         "terremotos acima de magnitude {mag}", "houve algum tremor de terra esta semana?"),
        _p(r"\b(?:terremotos?|sismos?|abalos? sismicos?|tremores? de terra|atividade sismica)\b"),
        _earthquakes,
    ),
    # ----------------------------------------------------------- lembretes
    Intent(
        "reminder_create", "criar um lembrete",
        ("me lembra de {task} {when}", "me lembre {when} de {task}", "cria um lembrete para {when}: {task}",
         "me avisa {when} para {task}", "lembrete {when}: {task}", "não me deixa esquecer de {task} {when}",
         "me acorda {when}", "põe um alarme para {when}", "todo dia às 8 me lembra de tomar o remédio",
         "me lembra de {task}", "agende um lembrete de {task} para {when}", "toda segunda às 9h me avisa de {task}",
         "toca um alarme daqui a 10 minutos"),
        _p(rf"^(?:(?:lembr|avis|alert)\w*(?:-me)?|nao (?:me )?(?:deix\w* )?(?:se )?esquec\w*)\s+(?!(?:de )?que\b)(?P<rest>.+)$",
           rf"^(?:{V('cri', 'agend', 'marc', 'bot', 'coloc', 'program', 'defin', 'pon', 'toc')}|poe|fa(?:z|ca|zer)|novo|nova)\s+"
           r"(?:um |uma |o |a )?(?:novo )?(?P<explicit>lembrete|alarme|despertador|aviso)\b(?P<rest>.*)$",
           r"^(?P<explicit>lembrete|alarme|despertador)\b\s*:?\s*(?P<rest>.*)$",
           r"^(?P<wake>acord(?:a|e|ar)|despert(?:a|e|ar))\s+(?:(?:eu|a gente)\s+)?(?P<rest>.+)$",
           r"^(?!voce\b|vc\b|tu\b|o que\b)(?P<rest>.+?\s(?P<mid>(?:me\s+)?(?:lembr|avis|alert)(?:ar|e|a)(?:-me)?)\s.+)$"),
        _reminder, ("text", "when"),
        ask={"text": "O que devo lembrar?",
             "when": "Quando? Por exemplo: amanhã às 8, daqui a 30 minutos, sexta às 14h."},
        reply=lambda args, result: result[:1].upper() + result[1:] + ".",
    ),
    Intent(
        "reminder_list", "listar os lembretes",
        ("quais são meus lembretes", "liste meus lembretes", "o que eu tenho agendado?", "tenho algum alarme?",
         "mostre os lembretes ativos", "meus lembretes"),
        _p(r"^(?:quais (?:sao )?|list\w* |mostr\w* |ver |ve )?(?:os |as )?(?:meus |minhas )?(?:lembretes|alarmes|despertadores)"
           r"(?: (?:ativos|agendados|marcados|de hoje))?$",
           r"^(?:o que (?:eu )?tenho (?:agendado|marcado|de lembrete)|(?:tenho|tem|ha) (?:algum |alguns )?(?:lembretes?|alarmes?)"
           r"(?: (?:agendados?|marcados?|ativos?))?$)"),
    ),
    Intent(
        "reminder_cancel", "cancelar um lembrete",
        ("cancela o lembrete {rid}", "apague o lembrete #{rid}", "desativa o alarme {rid}", "remova o lembrete número {rid}",
         "apaga o lembrete do dentista", "cancela o lembrete de {task}"),
        _p(rf"^(?:{V('cancel', 'apag', 'remov', 'exclu', 'desativ', 'delet', 'tir')})\s+(?:o |a )?(?:lembrete|alarme|despertador)"
           r"(?:\s*(?:(?:numero|no\.?|n\.?)\s*)?#?\s*(?P<id>\d+)\b)?(?P<rest>.*)$"),
        _reminder_target,
        ask={"id": "Qual lembrete? Diga o número ou parte do texto (\"meus lembretes\" mostra a lista)."},
        extra=lambda args: () if args.get("id") or args.get("text") else ("id",),
        reply=lambda args, result: result[:1].upper() + result[1:] + ".",
    ),
    # ------------------------------------------------------------- memória
    Intent(
        "memory_save", "guardar na memória",
        ("lembre que {fact}", "anote que {fact}", "guarde isso: {fact}", "salve na memória que {fact}",
         "não esqueça que {fact}", "grava aí: {fact}", "memorize que {fact}"),
        _p(rf"^(?:{V('lembr', 'anot', 'guard', 'grav', 'registr', 'memoriz')}|salv\w* na (?:sua )?memoria|nao (?:se )?esquec\w*)"
           r"(?: (?:isso|isto|ai|na memoria|na sua memoria))?(?:\s*:\s*|\s+(?:que|de que)\s+)(?P<text>.+)$"),
        _memory_save, ("text",),
        ask={"text": "O que devo guardar?"},
        reply=lambda args, result: f"Anotado: {args['text']}",
    ),
    Intent(
        "memory_search", "buscar na memória",
        ("o que você lembra sobre {topic}", "o que eu te falei sobre {topic}", "busque na memória {topic}",
         "você lembra do {topic}?", "procure nas suas anotações {topic}", "o que você sabe de mim"),
        _p(r"^(?:o que (?:voce )?(?:lembra|sabe|anotou|guardou|salvou)|(?:voce )?(?:se )?lembra|"
           r"(?:bus(?:c|qu)|procur|pesquis)\w* (?:na (?:sua )?memoria|nas (?:suas )?anotacoes)|o que eu (?:te )?(?:falei|disse|contei))"
           r"(?: (?:de|sobre|do|da|que|dos|das))?\s*(?P<query>.*)$"),
        _memory_search, ("query",),
        ask={"query": "Sobre o quê?"},
    ),
    Intent(
        "conversation_search", "buscar nas conversas passadas",
        ("o que a gente discutiu sobre {query}", "encontre a conversa sobre {query}",
         "busque nas conversas {query}", "continue de onde paramos com {query}",
         "o que falamos ontem sobre {query}"),
        _p(
            r"^(?:o que (?:(?:a gente|nos) )?(?:discutimos|discutiu|falamos|falou|conversamos|conversou)"
            r"(?: (?:ontem|hoje|antes))?\s+sobre\s+(?P<query>.+))$",
            rf"^(?:{V('encontr', 'ach', 'busc', 'procur')})\s+(?:a |nossa |nas )?(?:conversa|conversas|chat)s?"
            r"(?: passadas?)?\s+(?:sobre|com|de)\s+(?P<query>.+)$",
            rf"^(?:{V('busc', 'procur', 'pesquis')})\s+nas conversas(?: passadas)?(?: sobre)?\s+(?P<query>.+)$",
            r"^(?:continue? (?:de )?onde (?:paramos|parou|ficamos)(?: com| sobre)?\s*(?P<query>.*))$",
        ),
        _memory_search,
    ),
    Intent(
        "file_search", "buscar na biblioteca de arquivos",
        ("busque no documento {query}", "procure nos arquivos {query}",
         "o que dizem os arquivos sobre {query}", "encontre o documento {query}",
         "busque na biblioteca {query}", "ache a imagem {query}"),
        _p(
            rf"^(?:{V('busc', 'procur', 'pesquis')})\s+(?:no |nos |na |nas )?"
            r"(?:documento|documentos|arquivo|arquivos|pdf|biblioteca)\s+"
            r"(?:por |pelo |pela |sobre )?(?P<query>.+)$",
            r"^(?:o que (?:dizem|diz|aparece) (?:os |nos )?arquivos(?: sobre)?)\s+(?P<query>.+)$",
            rf"^(?:{V('encontr')})\s+(?:o |a )?(?:documento|pdf)\s+(?P<query>.+)$",
            rf"^(?:{V('ach')})\s+(?:a |o )?(?:imagem|foto)\s+(?P<query>.+)$",
            rf"^(?:{V('ach')})\s+(?:o )?video\s+(?P<query>.+)$",
            rf"^(?:{V('busc', 'procur')})\s+na biblioteca(?: por| sobre)?\s+(?P<query>.+)$",
        ),
        _file_search, ("query",),
        ask={"query": "O que procurar nos arquivos?"},
    ),
    Intent(
        "find_in_page", "procurar dentro de uma página",
        ("procure nesta página {query}", "encontre na página {query}",
         "ache na url {query}"),
        _p(
            rf"^(?:{V('procur', 'busc', 'encontr', 'ach')})\s+"
            r"(?:nesta |nessa |na )?(?:pagina|url)(?: por| pelo| pela)?\s+(?P<query>.+)$",
        ),
        _find_in_page, ("query", "url"),
        ask={"query": "O que procurar na página?", "url": "Qual URL?"},
    ),
    Intent(
        "url_context", "ler páginas que você passou",
        ("leia esta url https://example.com", "analise a pagina https://example.org",
         "use o conteudo de https://example.net"),
        _p(
            r"^(?:leia|analise|resuma) (?:esta |essa |o conteudo d[ea] )?(?:url|pagina)s?"
            r"(?: em)?\s+(?P<query>.+)$",
            r"^(?:use o conteudo de|url context)\s+(?P<query>.+)$",
        ),
        _url_context, ("urls",),
        ask={"urls": "Qual URL?"},
    ),
    Intent(
        "element_search", "buscar na biblioteca de elementos",
        ("busque o elemento {query}", "liste os elementos", "quais elementos você tem",
         "elementos do tipo {query}"),
        _p(
            rf"^(?:{V('busc', 'procur', 'pesquis', 'list', 'mostr')})\s+(?:o |os |a |as )?"
            r"elementos?(?: (?:da biblioteca|salvos|locais))?(?: (?:de tipo |do tipo |chamado |chamada ))?(?P<query>.*)$",
            r"^(?:quais|que) elementos?(?: (?:voce tem|existem|salvos))?(?: (?:de |do tipo )?(?P<query>.+))?$",
            r"^@elementos?(?: (?:de |do tipo )?(?P<query>.+))?$",
        ),
        _element_search,
        ask={"query": "Qual elemento ou tipo?"},
    ),
    Intent(
        "element_save", "salvar um elemento",
        ("salve o elemento {name}", "crie o elemento {name}"),
        _p(
            rf"^(?:{V('salv', 'guard')})\s+(?:o |a )?elemento\s+(?P<name>.+)$",
            rf"^(?:{V('cri')})\s+(?:o |a )?elemento\s+(?P<name>.+)$",
        ),
        _element_save, ("name",),
        ask={"name": "Qual o nome único do elemento?"},
    ),
    Intent(
        "voice_search", "buscar voz neste PC",
        ("liste as vozes", "busque a voz portuguesa", "quais vozes você tem"),
        _p(
            rf"^(?:{V('busc', 'procur', 'pesquis', 'list', 'mostr')})\s+(?:a |as |o |os )?"
            r"voz(?:es)?(?: (?:deste pc|sapi|tts|disponiveis|salvas))?(?: (?:chamada |chamado ))?(?P<query>.*)$",
            r"^(?:quais|que) voz(?:es)?(?: (?:voce tem|existem|sapi))?(?: (?P<query>.+))?$",
        ),
        _voice_search,
        ask={"query": "Qual voz (nome ou língua)?"},
    ),
    Intent(
        "avatar_search", "buscar apresentador",
        ("liste os apresentadores", "busque o avatar narrador", "quais avatares você tem"),
        _p(
            rf"^(?:{V('busc', 'procur', 'pesquis', 'list', 'mostr')})\s+(?:o |os |a |as )?"
            r"(?:apresentador(?:es)?|avatar(?:es)?)(?: (?:locais|salvos))?(?: (?:chamado |chamada ))?(?P<query>.*)$",
            r"^(?:quais|que) (?:apresentador(?:es)?|avatar(?:es)?)(?: (?:voce tem|existem))?(?: (?P<query>.+))?$",
        ),
        _avatar_search,
        ask={"query": "Qual apresentador?"},
    ),
    Intent(
        "template_search", "buscar template de roteiro",
        ("busque o template explicador", "liste os templates", "template de treino"),
        _p(
            rf"^(?:{V('busc', 'procur', 'pesquis', 'list', 'mostr')})\s+(?:o |os |a |as )?"
            r"templates?(?: de roteiro| de video)?(?: (?:de |do tipo )?(?P<query>.+))?$",
            r"^(?:template|modelo de roteiro) de (?P<query>.+)$",
        ),
        _template_search,
        ask={"query": "Qual template?"},
    ),
    Intent(
        "audio_search", "buscar áudio na biblioteca",
        ("busque o áudio sino", "liste os áudios", "busque um efeito sonoro"),
        _p(
            rf"^(?:{V('busc', 'procur', 'pesquis', 'list')})\s+(?:o |os |um |uma )?"
            r"(?:audios?|efeitos? sonoros?|musicas?)\s*(?:chamado |chamada |de )?(?P<query>.*)$",
        ),
        _audio_search,
        ask={"query": "Qual áudio?"},
    ),
    Intent(
        "motion_search", "buscar movimento de câmera",
        ("busque um movimento de {query}", "biblioteca de movimentos", "movimento de órbita"),
        _p(
            rf"^(?:{V('busc', 'procur', 'pesquis')})\s+(?:um |o )?(?:movimento|motion)\s+"
            r"(?:de |da |do )?(?P<query>.+)$",
            r"^(?:biblioteca de movimentos|motion library)(?: (?:de )?(?P<query>.+))?$",
            r"^(?:movimento|motion) de (?P<query>.+)$",
        ),
        _motion_search,
        ask={"query": "Que movimento (órbita, aproximação, panorâmica)?"},
    ),
    Intent(
        "video_search", "achar vídeos na internet",
        ("busque vídeos de {query}", "pesquise vídeos sobre {query}",
         "encontre vídeos de {query}", "vídeos na internet {query}"),
        _p(
            rf"^(?:{V('busc', 'pesquis', 'procur', 'encontr')})\s+(?:videos?|clipes?)\s+"
            r"(?:na (?:internet|web|youtube) )?(?:de |do |da |sobre )?(?P<query>.+)$",
            r"^(?:videos?|clipes?) (?:na (?:internet|web|youtube) )(?:de |do |da |sobre )?(?P<query>.+)$",
            rf"^(?:{V('busc', 'pesquis', 'encontr')})\s+na (?:internet|web|youtube)\s+"
            r"(?:videos?|clipes?)\s+(?:de |do |da |sobre )?(?P<query>.+)$",
            r"^(?:find videos? (?:of |about )?)(?P<query>.+)$",
        ),
        _video_search, ("query",),
        ask={"query": "Que vídeos procurar na web?"},
    ),
    Intent(
        "image_search", "buscar imagens na internet",
        ("busque imagens de {query}", "pesquise fotos de {query}",
         "imagens na internet {query}", "busque fotos na web {query}"),
        _p(
            rf"^(?:{V('busc', 'pesquis', 'procur')})\s+(?:imagens?|fotos?)\s+"
            r"(?:na (?:internet|web) )?(?:de |do |da |sobre )?(?P<query>.+)$",
            r"^(?:imagens?|fotos?) (?:na (?:internet|web) )(?:de |do |da |sobre )?(?P<query>.+)$",
            rf"^(?:{V('busc', 'pesquis')})\s+na (?:internet|web)\s+"
            r"(?:imagens?|fotos?)\s+(?:de |do |da |sobre )?(?P<query>.+)$",
        ),
        _image_search, ("query",),
        ask={"query": "O que buscar nas imagens (não pessoas)?"},
    ),
    Intent(
        "maps_search", "buscar lugares no mapa",
        ("cafeterias perto de mim", "restaurantes em {place}", "farmácia perto de {place}"),
        _p(
            r"^(?:cafeterias?|cafes?|restaurantes?|farmacias?|museus?|hoteis?|bares?|padarias?)"
            r"\s+(?:perto(?: de mim)?|em|no|na)\s*(?P<query>.*)$",
            r"^(?P<query>.{3,60})\s+perto de mim$",
        ),
        _maps_search, ("query",),
        ask={"query": "O que procurar no mapa?"},
    ),
    Intent(
        "tool_search", "buscar ferramenta no catálogo",
        ("quais ferramentas você tem para {query}", "que ferramenta faz {query}",
         "procure uma ferramenta de {query}", "busque a ferramenta {query}",
         "select:{query}", "carregue o schema da ferramenta {query}"),
        _p(
            r"^(?:quais? (?:sao )?(?:as )?(?:suas )?ferramentas?(?: (?:que )?(?:voce tem|existem?|tem))?"
            r"(?: (?:para|de|sobre|pra))?)\s+(?P<query>.+)$",
            r"^(?:que ferramenta (?:serve para|faz|uso para|uso pra|uso))\s+(?P<query>.+)$",
            rf"^(?:{V('busc', 'procur', 'pesquis')})\s+(?:uma |a )?(?:ferramenta|tool)"
            r"\s+(?:de |para |pra |chamada )?(?P<query>.+)$",
            r"^select:(?P<query>.+)$",
            r"^(?:carregue|carrega|load)\s+(?:o |os )?(?:schema|schemas|ferramentas?)"
            r"\s+(?:da ferramenta |das ferramentas |de |do )?(?P<query>.+)$",
        ),
        _tool_search, ("query",),
        ask={"query": "Que tipo de ferramenta?"},
    ),
    Intent(
        "fs_grep", "buscar no código",
        ("procure no código {query}", "busque no código {query}", "onde no código está {query}",
         "grep {query}", "ache no projeto {query}"),
        _p(
            rf"^(?:{V('procur', 'busc', 'pesquis', 'ach')})\s+n[oa] (?:codigo|projeto|repositorio|fonte)\s+(?:por |pelo |pela |o |a )?(?P<query>.+)$",
            r"^(?:onde (?:no codigo|no projeto|no fonte) (?:esta|fica|aparece|vive))\s+(?P<query>.+)$",
            r"^(?:grep)\s+(?P<query>.+)$",
        ),
        _fs_grep, ("query",),
        ask={"query": "O que procurar no código?"},
    ),
    Intent(
        "fs_glob", "achar arquivos por nome",
        ("ache os arquivos **/*.py", "glob *.toml", "quais arquivos *.json",
         "encontre os arquivos **/*.md"),
        _p(
            rf"^(?:{V('ach', 'encontr', 'list', 'mostr')})\s+(?:os |as )?(?:arquivos|ficheiros)\s+(?P<pattern>\S+)$",
            r"^(?:glob)\s+(?P<pattern>\S+)$",
            r"^(?:quais arquivos)\s+(?P<pattern>\S+)$",
        ),
        _fs_glob, ("pattern",),
        ask={"pattern": "Qual padrão? Ex.: **/*.py"},
    ),
    Intent(
        "code_explore", "explorar o código",
        ("explore o código {query}", "como está organizado o código de {query}",
         "mapeie o código de {query}"),
        _p(
            rf"^(?:{V('explor', 'mape')})\s+(?:o |a )?(?:codigo|projeto|fonte)\s+(?:de |do |da |sobre )?(?P<query>.+)$",
            r"^(?:como (?:esta|ta) organizado (?:o codigo|o projeto) (?:de |do |da )?)(?P<query>.+)$",
        ),
        _fs_grep, ("query",),
        ask={"query": "O que explorar no código?"},
    ),
    Intent(
        "recent_chats", "listar conversas recentes",
        ("conversas recentes", "o que a gente falou nos últimos dias", "últimas conversas",
         "mostre as conversas de ontem"),
        _p(
            r"^(?:(?:mostra|mostre|lista|liste) (?:as |nossas )?)?(?:ultimas? )?conversas?"
            r"(?: recentes| passadas| de ontem| dos ultimos dias)?$",
            r"^(?:o que (?:a gente|nos) (?:falou|falamos|conversou|conversamos)"
            r" (?:nos ultimos dias|ontem|essa semana|esta semana))$",
        ),
    ),
    # ---------------------------------------------------------- e-mail e chat
    Intent(
        "search_email", "buscar e-mails",
        ("procure e-mails sobre {query}", "busque no e-mail {query}", "tem algum e-mail de {query}?",
         "ache os e-mails do {query}", "pesquise mensagens de e-mail sobre {query}"),
        _p(rf"^(?:{V('procur', 'busc', 'pesquis', 'ach', 'encontr')})\s+(?:um |uns |os |algum |as )?(?:e-?mails?|emails?|mensagens?(?: de e-?mail)?)(?: n[oa] (?:e-?mail|caixa))?\s+(?:sobre|de|do|da|com|que (?:fala|falam) (?:de|sobre))\s+(?P<query>.+)$",
           rf"^(?:{V('busc', 'procur', 'pesquis')})\s+n[oa] (?:e-?mail|caixa de entrada)\s+(?:sobre |por )?(?P<query>.+)$",
           r"^(?:tem|tenho|chegou) (?:algum )?e-?mail (?:de|do|da|sobre) (?P<query>.+)$"),
        _query("query"), ("query",),
    ),
    Intent(
        "read_email", "ler e-mails",
        ("leia meus e-mails", "tenho e-mail novo?", "mostre os últimos {n} e-mails", "e-mails não lidos",
         "checa minha caixa de entrada", "chegou algum e-mail?", "vê se tem e-mail novo"),
        _p(rf"^(?:(?:ve|veja|olha|confere) se )?(?:l(?:e|eia|er|ia)|{V('mostr', 'chec', 'abr', 'confer')}|ver|tem|tenho|ha|chegou|chegaram)\s+(?:os |as |algum |alguma |meus |minhas |o |a |uns |umas )?(?:(?:\d+|ultimos?|ultimas?|novos?|novas?)\s+)*(?:e-?mails?|emails?|mensagens de e-?mail|correio|caixa de entrada|inbox)\b",
           r"^(?:e-?mails?|emails?)(?: novos| nao lidos)?$"),
        _read_email,
    ),
    Intent(
        "send_email", "enviar e-mail",
        ("mande um e-mail para {email} com assunto {subject} dizendo {body}", "envie um email para {email}: {body}",
         "escreva um e-mail para {email} sobre {subject}: {body}", "mande e-mail para {email} falando que {body}"),
        _p(rf"^(?:{V('mand', 'envi', 'escrev', 'dispar', 'redij')})\s+(?:um |uma )?(?:e-?mail|email|mensagem de e-?mail)\b(?P<rest>.*)$"),
        _send_email, ("to", "subject", "body"),
        ask={"to": "Para qual endereço de e-mail?", "subject": "Qual o assunto?", "body": "O que o e-mail deve dizer?"},
    ),
    Intent(
        "whatsapp_send", "preparar mensagem no WhatsApp",
        ("manda no whatsapp para {phone}: {wtext}", "envie um whatsapp para {phone} dizendo {wtext}",
         "mensagem no zap para {phone} falando {wtext}", "mande um zap: {wtext}", "manda um whatsapp"),
        _p(rf"^(?:{V('mand', 'envi', 'escrev')})\s+(?:um |uma )?(?:whats(?:app)?|zap(?:zap)?|mensagem (?:no|pelo|por) (?:whats(?:app)?|zap))\b(?P<rest>.*)$",
           rf"^(?:{V('mand', 'envi', 'escrev')})\s+n[oa] (?:whats(?:app)?|zap)\b(?P<rest>.*)$",
           r"^(?:uma )?mensagem (?:no|pelo|por) (?:whats(?:app)?|zap)\b(?P<rest>.*)$",
           r"^(?:no|pelo) (?:whats(?:app)?|zap)\b(?P<rest>.*)$"),
        _whatsapp, ("text",),
        ask={"text": "Qual mensagem?"},
    ),
    # ------------------------------------------------------------ segurança
    Intent(
        "scan_file", "verificar um arquivo",
        ("verifique se {path} tem vírus", "escaneie {path}", "analise o arquivo {path} com o Defender",
         "o arquivo {path} é seguro?", "passa o antivírus em {path}", "{path} está infectado?"),
        _p(rf"^(?:{V('verific', 'escane', 'varr', 'analis', 'chec', 'examin', 'testa')}|passa o antivirus em|ve se)\b(?P<rest>.+)$",
           r"^(?:o |esse |este )?(?:arquivo )?(?P<rest>.+?) (?:e seguro|tem virus|esta infectado|e perigoso|e malware|e confiavel|e suspeito)$"),
        _scan, ("path",),
        ask={"path": "Qual arquivo devo verificar?"},
    ),
    Intent(
        "quarantine_file", "pôr um arquivo em quarentena",
        ("coloque {path} em quarentena", "isole o arquivo {path}", "mande {path} pra quarentena",
         "coloca {path} na quarentena porque {reason}"),
        _p(rf"^(?:{V('coloc', 'mand', 'mov', 'isol', 'bot', 'pon')})\s+(?P<rest>.+?)\s+(?:em|na|pra|para a?)\s+quarentena(?:\s+(?:porque|pois|por)\s+(?P<reason>.+))?$",
           rf"^(?:{V('isol')}|quarenten\w*)\s+(?:o )?(?:arquivo\s+)?(?P<rest>.+)$"),
        _with_reason("path"), ("path",),
    ),
    Intent(
        "list_quarantine", "listar a quarentena",
        ("o que está na quarentena", "liste a quarentena", "mostre os arquivos em quarentena",
         "quais arquivos estão na quarentena"),
        _p(r"^(?:o que (?:esta|tem|ha) (?:na|em) quarentena|(?:list|mostr|ver)\w* (?:a |os (?:arquivos|itens) (?:da|em|na) )?quarentena|"
           r"quais (?:arquivos|itens) (?:estao )?(?:na|em) quarentena)$"),
    ),
    Intent(
        "release_file", "liberar da quarentena",
        ("libere o arquivo {qid} da quarentena", "restaure {qid} da quarentena", "tire {qid} da quarentena"),
        _p(rf"^(?:{V('liber', 'restaur', 'devolv', 'tir', 'solt', 'recuper')})\s+(?:o )?(?:arquivo |item )?(?P<id>[a-f0-9]{{6,64}})\b.*$",
           rf"^(?:{V('liber', 'restaur', 'tir', 'recuper')})\s+da quarentena\s+(?:o )?(?:arquivo |item )?(?P<id>[a-f0-9]{{6,64}})$"),
        _release, ("id",),
        ask={"id": "Qual o id do item (12 caracteres)? \"liste a quarentena\" mostra os ids."},
    ),
    Intent(
        "mark_file", "marcar um arquivo como suspeito",
        ("marque {path} como suspeito", "sinalize o arquivo {path}", "marque {path} porque {reason}"),
        _p(rf"^(?:{V('marc', 'sinaliz', 'etiquet')})\s+(?:o )?(?:arquivo\s+)?(?P<rest>.+?)(?:\s+como\s+(?:suspeito|perigoso|malicioso))?(?:\s+(?:porque|pois|por)\s+(?P<reason>.+))?$"),
        _with_reason("path"), ("path",),
    ),
    Intent(
        "download_file", "baixar um arquivo",
        ("baixe {url}", "faça download de {url}", "baixa o arquivo {url}", "download de {url}"),
        _p(rf"^(?:{V('baix')}|fa(?:z|ca|zer) (?:o )?download d[eoa]|download d[eoa])\s+(?:o |a )?(?:arquivo )?(?P<url>\S+)(?:\s+(?:como|com o nome|salvando como)\s+(?P<filename>\S+))?$"),
        _download, ("url",),
    ),
    Intent(
        "hash_data", "calcular hash",
        ("calcule o hash sha256 de {path}", "qual o md5 de {path}", "hash do texto \"{htext}\"", "sha1 de \"{htext}\""),
        _p(r"^(?:(?:calcul\w*|ger\w*|qual (?:e )?)\s*)?(?:o )?(?:hash|md5|sha-?1|sha-?256|sha-?512|checksum|soma de verificacao)\b(?P<rest>.*)$"),
        _hash,
    ),
    Intent(
        "dns_lookup", "consultar DNS",
        ("consulte o DNS de {domain}", "qual o IP de {domain}", "registros MX de {domain}", "dns de {domain}",
         "faça um nslookup de {domain}", "pega o ip do {domain}"),
        _p(r"^(?:(?:consult\w* )?(?:o )?dns d[eoa]s?|registros? (?:a|aaaa|mx|txt|ns|cname|soa) d[eoa]s?|qual (?:e )?o (?:ip|endereco ip) d[eoa]s?|"
           r"(?:peg|descobr|ach|mostr|fal|diz|da|ve|veja)\w* (?:o |qual (?:e )?o )?(?:ip|endereco ip) d[eoa]s?|"
           r"(?:fa(?:z|ca) (?:um )?)?nslookup(?: d[eoa])?|resolv\w*(?: o dominio)?)\s+(?P<rest>.+)$"),
        _dns, ("domain",),
    ),
    Intent(
        "http_headers", "verificar cabeçalhos HTTP",
        ("verifique os cabeçalhos de segurança de {url}", "headers http de {url}", "o site {url} tem HSTS?",
         "analise a segurança HTTP de {url}"),
        _p(r"^(?:(?:verifi(?:c|qu)\w*|analis\w*|che(?:c|qu)\w*|mostr\w*|ver)\s+)?(?:os |a )?(?:cabecalhos|headers|seguranca http)(?: (?:de seguranca|http))*(?: d[eoa])?\s+(?P<rest>.+)$",
           r"^(?:o (?:site )?)?(?P<rest>\S+) tem (?:hsts|csp|cabecalhos de seguranca)$"),
        _needs("url"), ("url",),
    ),
    Intent(
        "tls_certificate", "inspecionar certificado TLS",
        ("verifique o certificado de {domain}", "certificado TLS de {domain}", "quando expira o certificado de {domain}",
         "o SSL de {domain} é válido?"),
        _p(r"^(?:(?:verifi(?:c|qu)\w*|analis\w*|che(?:c|qu)\w*|mostr\w*|inspecion\w*)\s+)?(?:o )?(?:certificado|ssl|tls)(?: (?:tls|ssl|https|digital))?(?: d[eoa])?\s+(?P<rest>.+?)(?: e valido)?$",
           r"^quando (?:expira|vence) o certificado d[eoa] (?P<rest>.+)$"),
        _tls, ("host",),
    ),
    Intent(
        "block_ip", "bloquear um IP",
        ("bloqueie o IP {ip}", "bloqueia {ip}", "bane o endereço {ip}"),
        _p(rf"^(?:{V('bloque', 'ban', 'barr')})\s+(?:o )?(?:ip|endereco)?\s*(?P<rest>.+)$"),
        _needs("ip"), ("ip",),
    ),
    Intent(
        "report_threat", "reportar uma ameaça",
        ("reporte uma ameaça: {threat}", "relatar tentativa de phishing: {threat}", "registre um ataque: {threat}"),
        _p(rf"^(?:{V('report', 'relat', 'registr', 'denunci')})\s+(?:uma |um )?(?:ameaca|ataque|incidente|tentativa de (?:invasao|phishing)|golpe|phishing|malware)\b(?P<rest>.*)$"),
        _threat, ("kind", "description"),
    ),
    Intent(
        "security_status", "ver o status da segurança",
        ("como está a segurança", "status da segurança", "as camadas de segurança estão ativas?", "o firewall está ativo?"),
        _p(r"^(?:como (?:esta|anda) a seguranca|status (?:da|de) seguranca|(?:as )?(?:camadas|protecoes) de seguranca|(?:o )?firewall (?:esta )?(?:ativo|ligado))"),
    ),
    Intent(
        "security_events", "ver eventos de segurança",
        ("mostre os eventos de segurança", "houve tentativa de invasão?", "histórico de segurança"),
        _p(r"^(?:(?:mostr|list|ver)\w* (?:os )?eventos de seguranca|(?:houve|teve|tem) (?:alguma )?(?:tentativa de )?(?:invasao|ataque)|historico de seguranca|eventos de seguranca)"),
        _limit(r"eventos?|ultim\w+"),
    ),
    Intent(
        "privacy_policy", "mostrar a política de privacidade",
        ("qual sua política de privacidade", "mostre a política de privacidade", "o que você faz com meus dados", "LGPD"),
        _p(r"(?:politica de privacidade|\blgpd\b|o que (?:voce )?faz com (?:os )?meus dados)"),
    ),
    # --------------------------------------------------------------- mídia
    Intent(
        "where_to_watch", "achar onde assistir",
        ("onde assistir {title}", "onde posso ver {title}", "em qual streaming está {title}", "onde ver {title} de graça"),
        _p(r"^(?:onde (?:posso |da pra |eu posso |consigo )?(?:assistir|ver|baixar)|em qual (?:streaming|plataforma|servico|app) (?:esta|passa|tem)|"
           r"qual streaming (?:tem|passa)|onde (?:passa|esta passando|tem))\s+(?:o |a |os |as )?(?:filme |serie |anime |desenho )?(?P<title>.+?)(?: de graca| gratis| online| legalmente)?$"),
        _query("title"), ("title",),
    ),
    Intent(
        "media_search", "buscar filme, série ou anime",
        ("procure o filme {title}", "informações sobre a série {title}", "me fale do anime {title}",
         "busque o desenho {title}", "sinopse de {title}"),
        _p(rf"^(?:{V('procur', 'busc', 'pesquis', 'fal')}|informac(?:ao|oes)|detalhes)\s*(?:sobre |de |do |da |o |a )*(?P<kind>filme|serie|seriado|anime|desenho|novela|documentario)\s+(?P<query>.+)$",
           r"^(?:sinopse|elenco|nota|avaliacao|trailer) d[eoa]s? (?P<query>.+)$"),
        _media, ("query",),
    ),
    Intent(
        "generate_video", "gerar vídeo",
        ("gere um vídeo de {prompt}", "crie um vídeo mostrando {prompt}", "faça uma animação de {prompt}",
         "gere um vídeo com busca de {prompt}"),
        _p(rf"^(?:{V('ger', 'cri', 'produz', 'anim')}|fa(?:z|ca|zer))\s+(?:um |uma )?(?:video|animacao|clipe)"
           r"(?:\s+(?:de |do |da |com |mostrando )?(?P<prompt>.+))?$"),
        _video, ("prompt",),
        ask={"prompt": "O que o vídeo deve mostrar?"},
    ),
    Intent(
        "generation_status", "verificar a geração de imagens",
        ("a geração de imagens está funcionando?", "status da geração de imagem", "consegue gerar imagens?",
         "verifique o diffusers"),
        _p(r"^(?:status da geracao|(?:a )?geracao de (?:imagens?|videos?)|consegue gerar (?:imagens?|videos?)|verifi(?:c|qu)\w* (?:o )?(?:diffusers|gerador))"),
    ),
    Intent(
        "camera", "olhar pela câmera",
        ("o que a câmera está vendo", "olhe pela webcam", "tire uma foto e analise", "use a câmera do celular",
         "analise a imagem da câmera"),
        _p(r"^(?:o que (?:a |voce )?(?:camera|webcam) (?:esta )?(?:vendo|ve|mostra)|olh\w* (?:pela|na|pra|para a) (?:camera|webcam)|"
           r"(?:tir|bat)\w* uma foto|analis\w* (?:a imagem d)?a (?:camera|webcam)|us\w* a (?:camera|webcam))"),
        _camera,
    ),
    # ---------------------------------------------------------- engenharia
    Intent(
        "cad_floorplan", "desenhar uma planta baixa",
        ("faça uma planta baixa de {w} por {d} metros", "crie a planta de uma casa de {w}x{d}",
         "gere uma planta de {w} x {d} m chamada {name}", "desenhe a planta baixa"),
        _p(rf"^(?:{V('cri', 'ger', 'desenh', 'projet', 'mont')}|fa(?:z|ca|zer))\s+(?:uma |a )?planta(?: baixa)?\b(?P<rest>.*)$"),
        _floorplan, ("name", "width_m", "depth_m"),
        ask={"width_m": "Quais as dimensões (largura x profundidade, em metros)?",
             "depth_m": "Qual a profundidade, em metros?"},
    ),
    Intent(
        "openscad_model", "modelar uma peça 3D",
        ("modele uma caixa de {w}x{d}x{h} mm", "crie um modelo 3D de um suporte", "gere um STL de um cilindro",
         "faça um gabinete de {w}x{d}x{h} mm"),
        _p(rf"^(?:{V('model', 'cri', 'ger', 'projet', 'imprim')}|fa(?:z|ca|zer))\s+(?:um |uma |o )?(?:modelo 3d|stl|peca|objeto 3d|caixa|gabinete|suporte|cantoneira|cilindro|case|cubo|tubo)\b(?P<rest>.*)$"),
        _scad, ("name",),
    ),
    Intent(
        "engineering_project", "criar um projeto de engenharia",
        ("crie um projeto de arquitetura chamado {name}", "comece um novo projeto de engenharia para {name}",
         "inicie um projeto de elétrica: {name}"),
        _p(rf"^(?:{V('cri', 'com', 'inici', 'mont', 'abr')}|fa(?:z|ca|zer))\s+(?:um |o )?(?:novo )?projeto (?:de |da |do )?(?P<kind>arquitetura|engenharia|eletrica|eletronica|mecanica|civil|estrutural|hidraulica|hardware)\b(?P<rest>.*)$"),
        _project, ("title", "kind"),
    ),
    Intent(
        "simulate_project", "simular um projeto 3D",
        ("simule o projeto casa", "teste se a peça é viável", "verifique a simulação da planta",
         "rode o ensaio do modelo 3D", "simule a casa de {w} por {d} metros"),
        _p(rf"^(?:simul\w*|fa(?:z|ca|zer) (?:a |uma )?simulacao|rode (?:a |o )?(?:teste|ensaio)|verifi(?:c|qu)\w* a simulacao)\b(?P<rest>.*)$",
           rf"^(?:test\w*|verifi(?:c|qu)\w*) se (?:o |a )?(?:projeto|peca|modelo|casa|planta|estrutura|impressao)\b(?P<rest>.*)$"),
        _simulate, ("name",),
    ),
    Intent(
        "generate_image", "gerar imagem",
        ("gere uma imagem de {prompt}", "crie uma imagem de {prompt}", "desenhe {prompt}",
         "faça uma ilustração de {prompt}", "cria uma foto de {prompt}", "gera uma arte de {prompt}",
         "gere uma imagem com busca de {prompt}"),
        _p(rf"^(?:{V('ger', 'cri', 'desenh', 'ilustr', 'produz', 'pint')}|fa(?:z|ca|zer))\s+(?:uma |um )?"
           r"(?:imagem|foto|figura|ilustracao|arte|desenho|pintura|wallpaper|logo|logotipo)"
           r"(?:\s+(?:de |do |da |com |mostrando |com o tema )?(?P<prompt>.+))?$"),
        _image, ("prompt",),
        ask={"prompt": "O que a imagem deve mostrar?"},
    ),
    # ------------------------------------------------------- treino da web
    Intent(
        "train_status", "ver o quanto aprendi",
        ("quanto você já aprendeu", "status do treinamento", "status do aprendizado"),
        _p(r"^(?:quanto (?:voce )?(?:ja )?aprendeu|status do (?:treinamento|aprendizado))"),
    ),
    Intent(
        "train_show", "mostrar o que aprendi",
        ("mostre o que você aprendeu", "o que você aprendeu recentemente", "o que você estudou"),
        _p(r"^(?:(?:mostr|list)\w* o que (?:voce )?(?:ja )?(?:aprendeu|estudou)|o que (?:voce )?(?:ja )?(?:aprendeu|estudou))"),
        _limit(r"itens|coisas|ultim\w+"),
    ),
    Intent(
        "train_from_web", "estudar um tema na internet",
        ("estude sobre {topic} na internet", "aprenda sobre {topic}", "treine com conteúdo da internet sobre {topic}"),
        _p(rf"^(?:{V('estud', 'aprend', 'trein')})\s+(?:sobre |com |a respeito de )?(?:(?:o )?conteudo (?:da internet )?)?(?:sobre )?(?P<topics>.+?)(?: na internet| pela internet| na web)?$"),
        _train, ("topics",),
    ),
    # ---------------------------------------------------------- integrações
    Intent(
        "editor_recent", "listar projetos recentes",
        ("quais projetos abri recentemente", "projetos recentes do Cursor", "workspaces recentes",
         "liste os projetos recentes no VS Code"),
        _p(r"^(?:(?:quais|que) (?:projetos|workspaces|pastas) (?:recentes|abertos recentemente|que (?:eu )?abri|(?:eu )?abri)|"
           r"(?:list|mostr)\w* (?:os )?(?:projetos|workspaces) recentes|(?:projetos|workspaces) recentes)"),
        _limit(r"projetos|workspaces|ultim\w+"),
    ),
    Intent(
        "detect_integrations", "ver os apps que consigo abrir",
        ("quais apps você consegue abrir", "que programas tenho instalados", "detecte as integrações",
         "quais navegadores eu tenho", "o que está instalado"),
        _p(r"^(?:(?:quais|que) (?:apps|aplicativos|programas|navegadores|editores|integracoes)\b.*(?:instalad|tenho|consegue|disponive|detect|abrir)|"
           r"detect\w* (?:as )?integracoes|o que (?:esta|tem) instalado)"),
    ),
    Intent(
        "web_fetch", "ler uma página da web",
        ("leia a página {url}", "lê o site {url}", "o que diz a página {url}", "abra e leia {url}", "pegue o texto de {url}"),
        _p(rf"^(?:l(?:e|eia|er)|abr\w* e l(?:e|eia)|{V('busc', 'peg', 'baix')} o (?:texto|conteudo) d[ea]|o que (?:diz|tem) (?:n)?[oa] (?:site|pagina|link)|{V('resum')})"
           r"(?: (?:o|a))?(?: (?:site|pagina|link|url|artigo|noticia))?(?: d[eoa])?\s+(?P<url>.+)$"),
        _fetch, ("url",),
    ),
    Intent(
        "read_document", "ler um arquivo",
        ("leia o arquivo {path}", "lê {path}", "o que diz o documento {path}", "mostra o conteúdo de {path}",
         "leia a página {page} de {path}", "transcreva o áudio {path}", "abre e lê {path}", "resuma {path}"),
        _p(rf"^(?:(?:abr\w* e )?l(?:e|eia|er|endo)|mostr\w* o conteudo d[eoa]|o que (?:diz|tem|esta escrito) (?:n)?[oa]|{V('resum', 'transcrev')}|analis(?:e|a|ar))"
           r"(?: (?:o|a))?(?: (?:arquivo|documento|pdf|planilha|imagem|foto|audio|video|texto|livro|apresentacao))?(?: d[eoa])?\s+(?P<path>.+)$"),
        _read_doc, ("path",),
        ask={"path": "Qual arquivo?"},
    ),
    Intent(
        "fs_write", "escrever um arquivo",
        ("crie o arquivo {path} com o texto {content}", "escreva \"{content}\" no arquivo {path}",
         "salve \"{content}\" em {path}", "adicione \"{content}\" ao arquivo {path}"),
        _p(rf"^(?:{V('cri', 'ger')}|fa(?:z|ca|zer))\s+(?:o |um )?arquivo\s+(?P<path>\"[^\"]+\"|\S+)\s+(?:com|contendo|escrito)\s+(?:o )?(?:texto|conteudo)?\s*:?\s*(?P<content>.+)$",
           rf"^(?:{V('escrev', 'salv', 'grav', 'coloc', 'bot')})\s+(?P<content>.+?)\s+(?:no|em|dentro do|para o)\s+(?:arquivo\s+)?(?P<path>\"[^\"]+\"|\S+)$",
           rf"^(?P<append>{V('adicion', 'acrescent', 'anex')})\s+(?P<content>.+?)\s+(?:ao|no|em)\s+(?:final do\s+)?(?:arquivo\s+)?(?P<path>\"[^\"]+\"|\S+)$"),
        _fs_write, ("path", "content"),
        ask={"content": "O que devo escrever?", "path": "Em qual arquivo?"},
    ),
    Intent(
        "fs_list", "listar uma pasta",
        ("liste os arquivos de {dir}", "o que tem na pasta {dir}", "mostra a pasta {dir}", "lista {dir}",
         "quais arquivos tem em {dir}", "conteúdo da pasta {dir}", "liste a pasta Downloads"),
        _p(rf"^(?:{V('list', 'mostr', 'exib')}|ver|o que (?:tem|ha|existe)|conteudo)(?: (?:os|as))?(?: (?:arquivos|pastas|itens|conteudo))?(?: (?:d[aoe]s?|em|n[ao]s?|dentro d[aoe]))?(?: (?:a |o )?(?:pasta|diretorio))?\s+(?P<path>.+)$",
           r"^quais (?:arquivos|pastas) (?:tem|ha|existem) (?:em|n[ao]s?) (?P<path>.+)$"),
        _fs_list, ("path",),
        ask={"path": "Qual pasta?"},
    ),
    Intent(
        "editor_open", "abrir no editor",
        ("abre a pasta {dir} no {editor}", "abre o projeto Mapi no Cursor", "abre {path} no {editor}",
         "edita {path} no {editor}"),
        _p(rf"^(?:{V('abr', 'edit', 'carreg')})\b(?P<rest>.*?)\b(?:n[oa]|com o|pelo|usando o)\s+(?P<editor>cursor|vs ?code|visual studio code|windsurf)$"),
        _editor, ("path",),
    ),
    Intent(
        "browser_open", "abrir no navegador",
        ("abra {url}", "abre {url} no {browser}", "abre o site {url}", "entra no {url}", "acessa {url}", "vai para {url}"),
        _p(rf"^(?:{V('abr', 'acess')}|entr\w*(?: n[oa])?|v(?:a|ai) (?:para|pra|pro)|naveg\w* (?:ate|para|pra))\b(?P<rest>.*)$"),
        _browser, ("url",),
    ),
    Intent(
        "open_app", "abrir um app",
        ("abre o {app}", "abrir {app}", "inicia o {app}", "abra o aplicativo {app}", "executa o {app}"),
        _p(rf"^(?:{V('abr', 'inici', 'execut', 'lanc', 'cham')}|rod(?:a|e|ar)|lig(?:a|ue|ar))\s+(?:o |a )?(?:app |aplicativo |programa )?(?:do |da )?(?P<app>[a-z0-9 ]+?)$"),
        _open_app, ("app",),
        ask={"app": "Qual app?"},
    ),
    Intent(
        "open_file", "abrir um arquivo",
        ("abre o arquivo {path}", "abrir {path}", "mostra {path} no Explorer", "abre a foto {path}"),
        _p(rf"^(?:{V('abr', 'revel')}|mostr\w* n[oa] (?:explorer|explorador))(?: (?:o|a))?(?: (?:arquivo|pasta|foto|imagem|documento|video|musica|planilha))?\s+(?P<rest>.+)$",
           r"^mostr\w* (?P<rest>.+?) n[oa] (?:explorer|explorador)$"),
        _open_file, ("path",),
    ),
    # ------------------------------------------------------------- código
    Intent(
        "python_exec", "executar Python",
        ("rode em python: {code}", "execute este código python: {code}", "roda o script python:\n{code}"),
        _p(rf"^(?:{V('rod', 'execut', 'test')}|run)\s+(?:o |este |esse |um )?(?:codigo|script|trecho)?\s*(?:em |de )?python\s*:?\s*(?P<code>.+)$"),
        _python, ("code",),
        ask={"code": "Qual código?"},
    ),
    Intent(
        "shell", "executar um comando",
        ("rode o comando {command}", "execute {command} no terminal", "roda {command} no PowerShell",
         "no terminal: {command}"),
        _p(rf"^(?:{V('rod', 'execut', 'dig')}|run)\s+(?:(?:no|na) (?:terminal|powershell|shell|prompt|cmd|console)\s*:?\s*)?(?:o |esse |este )?(?:comando\s*:?\s*)?(?P<command>.+?)(?:\s+(?:no|na)\s+(?:terminal|powershell|shell|prompt|cmd|console))?$",
           r"^(?:no|na) (?:terminal|powershell|shell|cmd|console)\s*:?\s*(?P<command>.+)$"),
        _shell, ("command",),
        ask={"command": "Qual comando?"},
    ),
    # --------------------------------------------- web e conhecimento (genéricos)
    Intent(
        "config_get", "ver a configuração",
        ("mostra as configurações", "qual a config de voz", "mostra a configuração", "lê a config voice.tts_pitch"),
        _p(r"^(?:(?:mostr|exib|list|l|ver|diz|fal)\w* )?(?:as |a |o )?(?:configuracoes|configuracao|config|configs)(?: d[aoe]s? (?P<key>[\w.]+))?$",
           r"^(?:qual (?:e )?)?(?:a |o )?(?:valor d[aoe] |config(?:uracao)? d[aoe]s? )(?P<key>[\w.]+)$",
           r"^l[eê] a config(?:uracao)? (?P<key>[\w.]+)$"),
        lambda slots, text, folded: {"key": clean(slots["key"])} if slots.get("key") else {},
    ),
    Intent(
        "config_set", "alterar a configuração",
        ("muda voice.tts_pitch para -4", "altere o humor para 0.1", "define voice.tts_rate como 150",
         "configura identity.humor = 0"),
        _p(rf"^(?:{V('mud', 'alter', 'defin', 'ajust', 'set', 'configur', 'troc')})\s+"
           r"(?:o |a |as )?(?:config(?:uracao)? d[aoe]s? |valor d[aoe] )?(?P<key>[\w.]+)\s+"
           r"(?:para|pra|como|[=]|em)\s+(?P<value>.+)$"),
        _config_set_args,
        ("key", "value"),
        ask={"key": "Qual chave (ex.: voice.tts_pitch)?", "value": "Qual valor?"},
    ),
    Intent(
        "internet_status", "ver se há internet",
        ("está online?", "tem internet?", "status da internet", "a internet está funcionando",
         "você está online", "caiu a internet?"),
        _p(r"^(?:(?:voce |a gente |o infinite )?(?:esta|ta|estamos) online|tem internet|caiu a internet|"
           r"(?:status|estado|saude) d[ae] (?:internet|rede|conexao)|a internet (?:esta|ta) (?:ok|boa|funcionando|fora)|"
           r"(?:ping|conexao com) (?:a )?internet|estamos conectados)$"),
    ),
    Intent(
        "keep_online", "deixar o agente online",
        ("fica online", "deixa o agente online", "liga o hub", "fica no ar para o celular",
         "deixa o infinite online"),
        _p(r"^(?:(?:fic|deix|mant|lig|ativ)\w* )(?:o )?(?:agente |infinite |hub |servidor )?(?:online|no ar)"
           r"(?: (?:para|pra) (?:o )?(?:celular|relogio|pwa))?$",
           r"^(?:liga|sobe|inicia) (?:o )?(?:hub|servidor)(?: local| do celular)?$"),
    ),
    Intent(
        "pip_install", "instalar pacote ou extra do Infinite",
        ("instala o extra de voz", "instala o extra generation", "instala numpy", "instala pyttsx3"),
        _p(rf"^(?:{V('instal')})\s+(?:o |a )?(?:extra|extras)\s+(?:de |do |da )?(?P<extra>[\w]+)$",
           rf"^(?:{V('instal')})\s+(?:o pacote |o modulo |a lib |a biblioteca )?(?P<package>[a-zA-Z0-9._-]+)$"),
        _pip_install_args,
    ),
    Intent(
        "install_app", "instalar programa no Windows",
        ("instala o programa Google Chrome", "instala o VLC pelo winget"),
        _p(rf"^(?:{V('instal')})\s+(?:o |a )?(?P<package>.+?)\s+pelo winget$",
           rf"^(?:{V('instal')})\s+(?:o programa |o app |o aplicativo )(?P<package>.+)$"),
        _install_app_args,
        ("package",),
        ask={"package": "Qual programa?"},
    ),
    Intent(
        "geo", "localizar um lugar",
        ("onde fica {place}", "localize {place}", "coordenadas de {place}", "como está o tempo em {place}",
         "qual o clima em {place}", "temperatura em {place} agora", "altitude de {place}", "vai chover hoje?",
         "como está o tempo lá fora"),
        _p(rf"^(?:onde (?:fica|e|esta)|{V('localiz')}|coordenadas d[eoa]s?|latitude (?:e longitude )?d[eoa]s?|altitude d[eoa]s?|"
           r"(?:como (?:esta|ta) )?o (?:tempo|clima) (?:agora )?(?:em|no|na|de|do|da)|(?:qual (?:e )?)?(?:a |o )?(?:temperatura|clima|tempo) (?:agora )?(?:em|no|na|de|do|da)|"
           r"(?:ta|esta) (?:chovendo|calor|frio) (?:em|no|na))\s+(?P<place>.+?)(?: agora| hoje)?$",
           r"^(?P<weather>)(?:(?:sera que )?vai (?:chover|fazer (?:sol|frio|calor))|(?:como (?:esta|ta|vai (?:estar|ficar)) )?o (?:tempo|clima)|"
           r"(?:qual (?:e )?)?a (?:previsao|temperatura)(?: do tempo)?|previsao do tempo|(?:ta|esta) (?:chovendo|calor|frio|quente))"
           r"(?: (?:hoje|amanha|agora|ai|la fora|essa semana|esta semana|nesse fim de semana))*$"),
        lambda slots, text, folded: {} if "weather" in slots else _query("place")(slots, text, folded),
        ("place",),
        ask={"place": "Qual cidade ou lugar?"},
    ),
    Intent(
        "live_search", "buscar no fundo enquanto a voz continua",
        ("busca ao vivo o placar", "pesquisa ao vivo notícias de tecnologia",
         "olhe na internet enquanto fala o clima em curitiba"),
        _p(
            rf"^(?:{V('busc', 'pesquis', 'procur')})\s+ao vivo(?: (?:na internet|na web))?"
            r"(?: (?:e espera|e esperar))?(?: (?:sobre|por|pelo|pela))?\s+(?P<query>.+)$",
            r"^(?:olhe|olha|veja|ve) na internet enquanto fala(?: (?:sobre|o|a|do|da))?\s*(?P<query>.+)$",
            r"^(?:delegue|delega) (?:a )?(?:busca|pesquisa)(?: ao vivo)?(?: de | do | da | )(?P<query>.+)$",
        ),
        _live_search, ("query",),
        ask={"query": "O que buscar no fundo, sem chutar o resultado?"},
    ),
    Intent(
        "live_search_status", "status da busca ao vivo",
        ("como está a busca ao vivo", "resultado da busca ao vivo"),
        _p(
            r"^(?:como (?:esta|ta)|status d[ae]|resultado d[ae]|o que deu(?: a| na)?)"
            r"\s+(?:a |o )?(?:busca ao vivo|delegacao)(?: (?P<query>.+))?$",
        ),
        _live_search_status,
        ask={"id": "Qual delegation_id? (vazio = a mais recente)"},
    ),
    Intent(
        "web_search", "pesquisar na internet",
        ("pesquise {query}", "pesquisa sobre {query}", "busque na internet {query}", "procure {query} na internet",
         "googla {query}", "notícias sobre {query}", "joga no google {query}",
         "qual o melhor {query}", "quem ganhou {query}"),
        _p(rf"^(?:{V('pesquis', 'busc', 'procur', 'googl')}|jog\w* no google)(?: ai)?(?: (?:na|no|pela|pelo) (?:internet|web|google|net))?(?: (?:sobre|por|pelo|pela|a respeito de))?\s+(?P<query>.+?)(?: (?:na|no) (?:internet|web|google))?$",
           r"^(?P<news>noticias?|novidades)\b(?: (?:sobre|de|do|da|dos|das))?\s+(?P<query>.+)$",
           r"^(?:qual(?: e)? o melhor|quem ganhou|resultado(?:s)? (?:de|do|da))\s+(?P<query>.+)$",
           r"^(?P<news>(?=(?:qual|quais|quanto|quantos|quantas|quando|por ?que|como|onde)\b))(?P<query>.{8,})$"),
        _search, ("query",),
        ask={"query": "O que devo pesquisar?"},
    ),
    Intent(
        "wiki", "consultar a enciclopédia",
        ("o que é {topic}", "quem foi {topic}", "quem é {topic}", "me fale sobre {topic}", "explique {topic}",
         "o que significa {topic}", "me conta sobre {topic}"),
        _p(r"^(?:(?:fal|diz|cont|explic)\w*\s+)?(?:o que (?:e|eh|sao|era|foi|significa|quer dizer)|quem (?:foi|e|era|eram|foram)|qual (?:foi|e) a historia d[eoa]s?|"
           r"(?:fal|cont)\w*(?: um pouco)?(?: mais)? (?:sobre|de|do|da|dos|das)|expliqu\w*(?: o que (?:e|sao))?|explica(?: o que (?:e|sao))?|"
           r"resum\w* (?:da wikipedia )?(?:sobre|de|do|da)|defin\w*(?: de)?)\s+(?P<query>.+)$"),
        _query("query"), ("query",),
        ask={"query": "Sobre o quê?"},
    ),
]


_STRICT = {
    "constant", "calc", "math", "convert_units", "home_set", "home_secure", "open_app", "browser_open",
    "editor_open", "block_ip", "release_file", "dns_lookup", "tls_certificate", "http_headers", "download_file",
    "config_set", "pip_install", "install_app", "generate_image", "generate_video",
    "delegate", "ui_click", "ui_type", "window_focus",
    "automation_create", "automation_set", "automation_remove", "scene_save", "scene_activate",
    "home_add", "home_remove", "home_history", "hue_pair",
}
for _intent in TOOLS:
    _intent.strict = _intent.name in _STRICT


def catalog() -> list[Intent]:
    return CHAT + TOOLS


# -------------------------------------------------------- valores de exemplo

SLOTS: dict[str, list[str]] = {
    "expr": ["17*23", "2+2", "(3+4)*5", "17% de 4.320", "raiz quadrada de 144", "2 elevado a 10",
             "45 dividido por 9", "12 vezes 8", "3,5 + 1,25", "100 menos 37", "7 x 6", "2^16",
             "1/3 + 1/6", "15% de 80", "1.250 * 12", "(18 - 4) / 7", "9 ao quadrado", "fatorial de 6"],
    "fx": ["x^2 + 3x", "sin(x)*x", "x**3 - 2*x", "exp(x)/x", "ln(x)", "3x^2 - 5x + 2", "cos(2x)",
           "(x^2 - 1)/(x - 1)", "x*exp(x)", "sqrt(x)"],
    "eq": ["x^2 - 4 = 0", "2x + 3 = 11", "x^2 - 5x + 6 = 0", "3x - 7 = 2x + 1", "x^3 = 27"],
    "const": ["velocidade da luz", "constante de Planck", "constante gravitacional", "carga do elétron",
              "constante de Avogadro", "constante de Boltzmann", "massa do próton", "massa da Terra"],
    "query": ["inteligência artificial", "preço do dólar hoje", "como funciona um motor elétrico",
              "notícias de tecnologia", "receita de bolo de cenoura", "linguagem Rust", "eleições 2026",
              "melhores notebooks para programar", "energia solar no Brasil", "resultado do jogo do Flamengo"],
    "topic": ["Albert Einstein", "fotossíntese", "Monte Everest", "Revolução Francesa", "buraco negro",
              "Machado de Assis", "placas tectônicas", "Amazônia", "teoria da relatividade", "Santos Dumont",
              "o projeto", "DNA", "computação quântica"],
    "place": ["São Paulo", "Rio de Janeiro", "Lisboa", "Tóquio", "Monte Everest", "Curitiba", "Manaus",
              "Paris", "Nova York", "Belo Horizonte", "Florianópolis"],
    "path": [r"C:\Users\rodri\Documents\relatorio.pdf", r"C:\Mapi\README.md", r"D:\fotos\viagem.jpg",
             "notas.txt", r"C:\projetos\app\main.py", r"C:\Users\rodri\Downloads\planilha.xlsx",
             r"C:\Users\rodri\Downloads\setup.exe", "contrato.docx", r".\src\mapi\agent.py"],
    "dir": [r"C:\Users\rodri\Documents", r"C:\Mapi", r"D:\projetos", r"C:\Users\rodri\Downloads",
            r".\src", r"C:\Windows\Temp"],
    "url": ["https://python.org", "https://www.google.com", "https://github.com", "github.com/rodri",
            "https://pt.wikipedia.org/wiki/Brasil", "example.com", "https://news.ycombinator.com"],
    "domain": ["google.com", "github.com", "uol.com.br", "python.org", "cloudflare.com"],
    "app": ["chrome", "cursor", "vs code", "whatsapp", "edge", "firefox", "telegram", "outlook", "brave"],
    "browser": ["chrome", "firefox", "edge", "brave"],
    "editor": ["Cursor", "VS Code", "Windsurf"],
    "task": ["comprar pão", "ligar pro dentista", "pagar a conta de luz", "tomar o remédio", "tirar o bolo do forno",
             "buscar o Pedro na escola", "regar as plantas", "mandar o relatório pro chefe", "beber água"],
    "when": ["amanhã às 8", "daqui a 30 minutos", "às 18h", "hoje à noite", "sexta às 14h", "em 2 horas",
             "amanhã de manhã", "segunda às 9h30", "às 7 da manhã", "ao meio-dia", "daqui a meia hora", "às 15:45"],
    "rid": ["2", "5", "12"],
    "key": ["voice.tts_pitch", "identity.humor", "voice.tts_rate", "search.max_results"],
    "value": ["-4", "0.1", "150", "sapi"],
    "package": ["numpy", "pyttsx3", "pypdf", "Google Chrome"],
    "extra": ["voice", "generation", "docs", "voz"],
    "ctext": ["Reunião às 15h na sala 2", "git status", "obrigado pela ajuda!", "Rua das Flores, 123"],
    "fact": ["eu prefiro respostas curtas", "meu aniversário é 12 de maio", "trabalho com Python e FastAPI",
             "meu projeto principal se chama Infinite", "não gosto de café", "minha filha se chama Ana"],
    "command": ["git status", "dir", "ipconfig", "python --version", "git log -3", "whoami", "pip list"],
    "code": ["print(sum(range(10)))", "import math; print(math.factorial(20))", "print(2 ** 100)",
             "print([x * x for x in range(5)])"],
    "title": ["Matrix", "Breaking Bad", "Naruto", "O Poderoso Chefão", "Stranger Things", "Cidade de Deus",
              "One Piece", "Interestelar"],
    "prompt": ["um gato astronauta", "pôr do sol na praia", "uma cidade futurista à noite",
               "logo minimalista de uma raposa", "uma floresta com neblina", "um robô lendo um livro"],
    "email": ["ana@gmail.com", "joao.silva@outlook.com", "contato@empresa.com.br"],
    "subject": ["reunião de amanhã", "relatório mensal", "orçamento", "férias"],
    "body": ["a reunião foi adiada para as 15h", "segue o relatório em anexo", "podemos conversar amanhã?",
             "obrigado pela ajuda"],
    "phone": ["5511999999999", "11988887777", "+55 21 97777-6666"],
    "wtext": ["chego em 10 minutos", "oi, tudo bem?", "a reunião foi adiada para amanhã", "já estou saindo"],
    "ip": ["203.0.113.7", "198.51.100.23", "192.0.2.44"],
    "n": ["3", "5", "10"],
    "days": ["3", "7", "30"],
    "mag": ["4", "5", "6"],
    "room": ["sala", "quarto", "cozinha", "escritório", "varanda"],
    "pct": ["30", "50", "80"],
    "temp": ["22", "24", "18"],
    "qid": ["a1b2c3d4e5f6", "0f9e8d7c6b5a"],
    "reason": ["veio de um e-mail estranho", "o Defender reclamou", "não reconheço este arquivo"],
    "threat": ["recebi um link falso do banco", "um login estranho na minha conta", "um anexo com vírus"],
    "htext": ["senha123", "olá mundo", "Infinite"],
    "page": ["2", "5", "10"],
    "name": ["casa de praia", "escritório novo", "apartamento"],
    "w": ["10", "12", "8"],
    "d": ["8", "15", "20"],
    "h": ["30", "50", "40"],
    "content": ["lista de compras: arroz, feijão", "TODO: revisar o código", "olá, mundo"],
    "control": ["Salvar", "OK", "Enviar", "Cancelar", "Arquivo", "Próximo", "Pesquisar", "Nome"],
    "device": ["luz da sala", "tomada do escritório", "luz do quarto", "ventilador da sala", "luz da cozinha"],
    "scene": ["cinema", "boa noite", "jantar", "trabalho", "leitura"],
}

GROUPS: dict[str, list[dict[str, str]]] = {
    "conv": [
        {"value": "10", "from": "km", "to": "milhas"},
        {"value": "100", "from": "graus fahrenheit", "to": "celsius"},
        {"value": "5", "from": "pés", "to": "metros"},
        {"value": "2,5", "from": "litros", "to": "galões"},
        {"value": "70", "from": "quilos", "to": "libras"},
        {"value": "90", "from": "km/h", "to": "m/s"},
        {"value": "3", "from": "horas", "to": "minutos"},
        {"value": "12", "from": "polegadas", "to": "centímetros"},
        {"value": "500", "from": "gramas", "to": "onças"},
        {"value": "1", "from": "gigabyte", "to": "megabytes"},
    ],
}

# O que cada slot vira no classificador (só a "moldura" da frase importa).
SLOT_TOKENS = {
    "expr": "<num>", "fx": "<expr>", "eq": "<expr>", "path": "<path>", "dir": "<path>", "url": "<url>",
    "domain": "<url>", "email": "<email>", "ip": "<ip>", "phone": "<num>", "n": "<num>", "days": "<num>",
    "mag": "<num>", "pct": "<num>", "temp": "<num>", "page": "<num>", "w": "<num>", "d": "<num>",
    "h": "<num>", "qid": "<id>", "app": "<app>", "browser": "<app>", "editor": "<app>",
    "conv.value": "<num>",
}

_PLACEHOLDER = re.compile(r"\{([a-z_.]+)\}")


def fill(template: str, rng: random.Random) -> str:
    rows: dict[str, dict[str, str]] = {}

    def value(match: re.Match[str]) -> str:
        name = match.group(1)
        if "." in name:
            group, key = name.split(".", 1)
            row = rows.setdefault(group, rng.choice(GROUPS[group]))
            return row[key]
        return rng.choice(SLOTS[name])

    return _PLACEHOLDER.sub(value, template)


def skeleton(template: str) -> str:
    """Frase de exemplo com os slots trocados por marcadores de tipo (para o classificador)."""
    return _PLACEHOLDER.sub(lambda match: f" {SLOT_TOKENS.get(match.group(1), '')} ", template)


def chat_context(identity: dict[str, Any] | None, rng: random.Random, now: datetime | None = None) -> dict[str, Any]:
    identity = identity or {}
    return {
        "name": identity.get("name", "Infinite"),
        "user": identity.get("user", "usuário"),
        "now": now or datetime.now(),
        "rng": rng,
    }
