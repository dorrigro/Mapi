"""Ferramentas de precisão: matemática simbólica, unidades, dados reais.

A ideia é simples: um modelo pequeno não "sabe" calcular nem lembrar constantes.
Então ele não calcula nem lembra — ele chama estas ferramentas e interpreta o
resultado. É a diferença entre um chatbot confiante e um assistente confiável.
"""

from __future__ import annotations

import hashlib
import json
import re
import socket
import ssl
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from .tools import Tool, ToolContext, ToolError, _int, _schema, _str, _truncate

USER_AGENT = "Infinite/0.1 (assistente pessoal local)"

# ------------------------------------------------------------------ símbolos

_SAFE_EXPR = re.compile(r"^[0-9A-Za-z_+\-*/^().,=\s]+$")
_BUILTINS = {
    "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "sinh", "cosh", "tanh",
    "sqrt", "exp", "log", "ln", "abs", "pi", "E", "I", "oo", "factorial", "gamma",
    "erf", "floor", "ceil", "sign", "Min", "Max", "Rational", "Integer", "Float",
}


def _sympify(text: str):
    import sympy

    text = text.strip().replace("^", "**")
    if not text:
        raise ToolError("expressão vazia")
    if not _SAFE_EXPR.match(text):
        raise ToolError("a expressão contém caracteres não permitidos")
    names = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text)) - _BUILTINS
    local: dict[str, Any] = {name: getattr(sympy, name) for name in _BUILTINS if hasattr(sympy, name)}
    local["ln"] = sympy.log
    for name in names:
        if len(name) > 3:
            raise ToolError(f"nome não permitido: {name}")
        local[name] = sympy.Symbol(name)
    try:
        return sympy.sympify(text, locals=local)
    except Exception as exc:  # noqa: BLE001
        raise ToolError(f"não consegui interpretar a expressão: {exc}") from None


def _fmt(value: Any) -> str:
    import sympy

    if isinstance(value, list):
        return ", ".join(_fmt(item) for item in value)
    if isinstance(value, dict):
        return "{" + ", ".join(f"{_fmt(k)}: {_fmt(v)}" for k, v in value.items()) + "}"
    return sympy.sstr(value)


def math_tool(args: dict[str, Any], ctx: ToolContext) -> str:
    """Uma porta única para SymPy: resolver, derivar, integrar, matrizes."""
    import sympy

    action = str(args.get("action", "simplify")).lower()
    expression = str(args.get("expression", "")).strip()
    variable = str(args.get("variable", "x")).strip() or "x"

    if action in {"solve", "solve_system"}:
        raw = args.get("equations") or expression
        equations = raw if isinstance(raw, list) else [raw]
        if not equations:
            raise ToolError("informe a(s) equação(ões)")
        parsed = []
        for item in equations:
            item = str(item)
            if "=" in item:
                left, right = item.split("=", 1)
                parsed.append(sympy.Eq(_sympify(left), _sympify(right)))
            else:
                parsed.append(_sympify(item))
        symbols = sorted(
            {symbol for expr in parsed for symbol in getattr(expr, "free_symbols", set())},
            key=str,
        )
        if not symbols:
            raise ToolError("não encontrei variáveis para resolver")
        solutions = sympy.solve(parsed, symbols, dict=True)
        if not solutions:
            return "Nenhuma solução encontrada no domínio real/complexo padrão."
        header = f"Soluções para {', '.join(map(str, symbols))}:"
        lines = [header]
        for solution in solutions:
            lines.append("  " + ", ".join(f"{k} = {_fmt(v)}" for k, v in solution.items()))
        return "\n".join(lines)

    if action in {"det", "inverse", "eigenvals", "transpose"}:
        matrix = args.get("matrix")
        if not matrix:
            raise ToolError("informe matrix como lista de listas")
        try:
            m = sympy.Matrix(matrix)
        except Exception as exc:  # noqa: BLE001
            raise ToolError(f"matriz inválida: {exc}") from None
        if action == "det":
            return f"det = {_fmt(m.det())}"
        if action == "inverse":
            if m.det() == 0:
                raise ToolError("matriz singular (det = 0), não tem inversa")
            return f"inversa:\n{m.inv()}"
        if action == "transpose":
            return f"transposta:\n{m.T}"
        return f"autovalores: {_fmt(m.eigenvals())}"

    if not expression:
        raise ToolError("informe uma expressão")

    if action == "simplify":
        return _fmt(sympy.simplify(_sympify(expression)))
    if action == "expand":
        return _fmt(sympy.expand(_sympify(expression)))
    if action == "factor":
        return _fmt(sympy.factor(_sympify(expression)))
    if action == "diff":
        order = int(args.get("order") or 1)
        return _fmt(sympy.diff(_sympify(expression), sympy.Symbol(variable), order))
    if action == "integrate":
        lower = args.get("lower")
        upper = args.get("upper")
        expr = _sympify(expression)
        symbol = sympy.Symbol(variable)
        if lower is not None and upper is not None:
            result = sympy.integrate(expr, (symbol, _sympify(str(lower)), _sympify(str(upper))))
            return f"∫ de {lower} a {upper}: {_fmt(result)}"
        return _fmt(sympy.integrate(expr, symbol))
    if action == "limit":
        point = str(args.get("point", "0"))
        target = sympy.oo if point in {"oo", "inf", "infinity"} else _sympify(point)
        return _fmt(sympy.limit(_sympify(expression), sympy.Symbol(variable), target))
    if action == "series":
        point = str(args.get("point", "0"))
        order = int(args.get("order") or 6)
        return _fmt(sympy.series(_sympify(expression), sympy.Symbol(variable), _sympify(point), order))
    if action == "eval":
        values = args.get("values") or {}
        if not isinstance(values, dict):
            raise ToolError("values deve ser um objeto {símbolo: número}")
        expr = _sympify(expression)
        substituted = expr.subs({sympy.Symbol(k): _sympify(str(v)) for k, v in values.items()})
        return f"{_fmt(substituted)} = {_fmt(sympy.N(substituted, 12))}"
    if action == "numeric":
        return _fmt(sympy.N(_sympify(expression), int(args.get("precision") or 12)))

    raise ToolError(f"ação desconhecida: {action}")


# ------------------------------------------------------------------ unidades

_UNITS = None


def _units():
    global _UNITS
    if _UNITS is None:
        try:
            import pint
        except ImportError:
            raise ToolError("pint não instalado: pip install pint") from None
        _UNITS = pint.UnitRegistry()
    return _UNITS


def convert_units(args: dict[str, Any], ctx: ToolContext) -> str:
    ureg = _units()
    value = args.get("value")
    from_unit = str(args.get("from_unit", "")).strip()
    to_unit = str(args.get("to_unit", "")).strip()
    if not from_unit or not to_unit:
        raise ToolError("informe from_unit e to_unit")
    try:
        quantity = ureg.Quantity(value, from_unit)
        converted = quantity.to(to_unit)
    except Exception as exc:  # noqa: BLE001
        raise ToolError(f"conversão impossível: {exc}") from None
    return f"{quantity} = {converted:~P}"


# -------------------------------------------------------------- constantes

_CONSTANTS = {
    "c": ("299792458", "m/s", "velocidade da luz no vácuo (exata)"),
    "g": ("9.80665", "m/s²", "gravidade padrão (exata, por definição)"),
    "G": ("6.67430e-11", "m³/(kg·s²)", "constante gravitacional"),
    "h": ("6.62607015e-34", "J·s", "constante de Planck (exata desde 2019)"),
    "hbar": ("1.054571817e-34", "J·s", "constante reduzida de Planck"),
    "k_B": ("1.380649e-23", "J/K", "constante de Boltzmann (exata)"),
    "N_A": ("6.02214076e23", "1/mol", "número de Avogadro (exato)"),
    "R": ("8.314462618", "J/(mol·K)", "constante dos gases ideais"),
    "e": ("1.602176634e-19", "C", "carga elementar (exata)"),
    "m_e": ("9.1093837015e-31", "kg", "massa do elétron"),
    "m_p": ("1.67262192369e-27", "kg", "massa do próton"),
    "eps0": ("8.8541878128e-12", "F/m", "permissividade do vácuo"),
    "mu0": ("1.25663706212e-6", "H/m", "permeabilidade do vácuo"),
    "sigma": ("5.670374419e-8", "W/(m²·K⁴)", "constante de Stefan-Boltzmann"),
    "atm": ("101325", "Pa", "pressão atmosférica padrão (exata)"),
    "R_earth": ("6371", "km", "raio médio da Terra"),
    "M_earth": ("5.9722e24", "kg", "massa da Terra"),
    "AU": ("1.495978707e11", "m", "unidade astronômica (exata)"),
    "alpha": ("7.2973525693e-3", "", "constante de estrutura fina"),
    "sigma_T": ("6.6524587321e-29", "m²", "seção de choque de Thomson"),
}


def constant(args: dict[str, Any], ctx: ToolContext) -> str:
    name = str(args.get("name", "")).strip()
    if not name:
        return "\n".join(f"{key:8s} = {val[0]} {val[1]:12s} — {val[2]}" for key, val in _CONSTANTS.items())
    if name not in _CONSTANTS:
        raise ToolError(f"constante '{name}' não catalogada. Disponíveis: {', '.join(_CONSTANTS)}")
    value, unit, description = _CONSTANTS[name]
    return f"{name} = {value} {unit} ({description})"


# ------------------------------------------------------- conhecimento real


def wiki(args: dict[str, Any], ctx: ToolContext) -> str:
    query = str(args.get("query", "")).strip()
    language = str(args.get("lang", "pt")).strip() or "pt"
    if not query:
        raise ToolError("query vazia")
    base = f"https://{language}.wikipedia.org"
    headers = {"User-Agent": USER_AGENT}
    try:
        search = httpx.get(
            f"{base}/w/api.php",
            params={
                "action": "query",
                "list": "search",
                "srsearch": query,
                "format": "json",
                "srlimit": 3,
            },
            headers=headers,
            timeout=20,
        )
        search.raise_for_status()
        hits = search.json().get("query", {}).get("search", [])
    except (httpx.HTTPError, ValueError) as exc:
        raise ToolError(f"busca na Wikipédia falhou: {exc}") from None
    if not hits:
        return f"nada encontrado para '{query}' em {language}.wikipedia.org"

    lines = []
    for hit in hits[:2]:
        title = hit.get("title", "")
        try:
            summary = httpx.get(
                f"{base}/api/rest_v1/page/summary/{title.replace(' ', '_')}",
                headers=headers,
                timeout=20,
                follow_redirects=True,
            )
            data = summary.json() if summary.status_code == 200 else {}
        except (httpx.HTTPError, ValueError):
            data = {}
        extract = data.get("extract") or re.sub(r"<[^>]+>", "", hit.get("snippet", ""))
        url = data.get("content_urls", {}).get("desktop", {}).get("page") or f"{base}/wiki/{title}"
        coords = data.get("coordinates")
        lines.append(f"## {title}\n{extract}\n{url}")
        if coords:
            lines.append(f"coordenadas: {coords.get('lat')}, {coords.get('lon')}")
        lines.append("")
    return _truncate("\n".join(lines), 6000)


def geo(args: dict[str, Any], ctx: ToolContext) -> str:
    place = str(args.get("place", "")).strip()
    if not place:
        raise ToolError("place vazio")
    headers = {"User-Agent": USER_AGENT}
    try:
        response = httpx.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": place, "format": "jsonv2", "limit": 3, "addressdetails": 1},
            headers=headers,
            timeout=25,
        )
        response.raise_for_status()
        hits = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ToolError(f"geocodificação falhou: {exc}") from None
    if not hits:
        return f"lugar não encontrado: {place}"

    best = hits[0]
    lat, lon = float(best["lat"]), float(best["lon"])
    lines = [
        f"{best.get('display_name')}",
        f"tipo: {best.get('type')} / {best.get('class')}",
        f"coordenadas: {lat:.5f}, {lon:.5f}",
        f"OSM: https://www.openstreetmap.org/?mlat={lat}&mlon={lon}#map=14/{lat}/{lon}",
    ]
    try:
        elevation = httpx.get(
            "https://api.open-meteo.com/v1/elevation",
            params={"latitude": lat, "longitude": lon},
            timeout=20,
        ).json()
        if elevation.get("elevation"):
            lines.append(f"elevação: {elevation['elevation'][0]:.0f} m")
    except (httpx.HTTPError, ValueError, KeyError):
        pass
    try:
        weather = httpx.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat,
                "longitude": lon,
                "current": "temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m",
                "timezone": "auto",
            },
            timeout=20,
        ).json()
        current = weather.get("current", {})
        if current:
            lines.append(
                "agora: {temp} °C, {hum}% umidade, {rain} mm, vento {wind} km/h".format(
                    temp=current.get("temperature_2m"),
                    hum=current.get("relative_humidity_2m"),
                    rain=current.get("precipitation"),
                    wind=current.get("wind_speed_10m"),
                )
            )
    except (httpx.HTTPError, ValueError):
        pass
    return "\n".join(lines)


def maps_search(args: dict[str, Any], ctx: ToolContext) -> str:
    """Papel do Grounding with Google Maps do Gemini 4 Argon, via OpenStreetMap neste PC."""
    from .search import Grounding, GroundingChunk, GroundingSupport, format_grounding

    query = str(args.get("query") or args.get("place") or "").strip()
    if not query:
        raise ToolError("query vazia")
    identity = dict(getattr(ctx.config, "identity", {}) or {})
    search_cfg = dict(getattr(ctx.config, "search", {}) or {})
    place = str(args.get("place") or search_cfg.get("location") or identity.get("place") or "").strip()
    if re.search(r"\b(?:perto|aqui|perto de mim)\b", query, re.I) and place and place.lower() not in query.lower():
        query = f"{query} {place}"
    try:
        response = httpx.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": query, "format": "jsonv2", "limit": 5, "addressdetails": 1},
            headers={"User-Agent": USER_AGENT},
            timeout=25,
        )
        response.raise_for_status()
        hits = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ToolError(f"mapa falhou: {exc}") from None
    if not hits:
        return f"nenhum lugar no mapa para: {query}"
    chunks: list[GroundingChunk] = []
    supports: list[GroundingSupport] = []
    for item in hits:
        lat, lon = item.get("lat"), item.get("lon")
        uri = f"https://www.openstreetmap.org/?mlat={lat}&mlon={lon}#map=16/{lat}/{lon}"
        title = str(item.get("display_name") or query)
        snippet = f"{item.get('type') or ''} {item.get('class') or ''} ({lat}, {lon})".strip()
        chunks.append(GroundingChunk(title=title, uri=uri, snippet=snippet, kind="maps"))
        supports.append(GroundingSupport(text=title, chunk_indices=[len(chunks) - 1]))
    return format_grounding(
        query,
        Grounding(queries=[query], chunks=chunks, supports=supports),
        note="Mapas: OpenStreetMap neste PC, não o Google Maps. Fontes logo abaixo do resultado, como o Maps grounding.",
    )


def earthquakes(args: dict[str, Any], ctx: ToolContext) -> str:
    days = min(int(args.get("days") or 7), 90)
    minimum = float(args.get("min_magnitude") or 4.5)
    limit = min(int(args.get("limit") or 8), 30)
    start = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    try:
        response = httpx.get(
            "https://earthquake.usgs.gov/fdsnws/event/1/query",
            params={
                "format": "geojson",
                "starttime": start,
                "minmagnitude": minimum,
                "limit": limit,
                "orderby": "magnitude",
            },
            timeout=30,
        )
        response.raise_for_status()
        features = response.json().get("features", [])
    except (httpx.HTTPError, ValueError) as exc:
        raise ToolError(f"USGS indisponível: {exc}") from None
    if not features:
        return f"nenhum sismo M≥{minimum} nos últimos {days} dias"
    lines = [f"Sismos M≥{minimum} nos últimos {days} dias (fonte: USGS):"]
    for feature in features:
        props = feature.get("properties", {})
        coords = feature.get("geometry", {}).get("coordinates", [0, 0, 0])
        when = datetime.fromtimestamp(props.get("time", 0) / 1000, tz=timezone.utc)
        lines.append(
            f"- M{props.get('mag')} — {props.get('place')} — {when:%Y-%m-%d %H:%M} UTC "
            f"— prof. {coords[2]:.0f} km — {props.get('url')}"
        )
    return "\n".join(lines)


# ------------------------------------------------------------- segurança


def dns_lookup(args: dict[str, Any], ctx: ToolContext) -> str:
    domain = str(args.get("domain", "")).strip()
    record_type = str(args.get("record_type", "A")).upper()
    if not domain:
        raise ToolError("domain vazio")
    try:
        response = httpx.get(
            "https://cloudflare-dns.com/dns-query",
            params={"name": domain, "type": record_type},
            headers={"accept": "application/dns-json", "User-Agent": USER_AGENT},
            timeout=20,
        )
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ToolError(f"consulta DNS falhou: {exc}") from None
    answers = data.get("Answer", [])
    if not answers:
        return f"{domain} {record_type}: sem registros (status {data.get('Status')})"
    lines = [f"{domain} {record_type}:"]
    for answer in answers:
        lines.append(f"  {answer.get('data')} (TTL {answer.get('TTL')}s)")
    return "\n".join(lines)


def tls_certificate(args: dict[str, Any], ctx: ToolContext) -> str:
    host = str(args.get("host", "")).strip()
    port = int(args.get("port") or 443)
    if not host:
        raise ToolError("host vazio")
    context = ssl.create_default_context()
    try:
        with socket.create_connection((host, port), timeout=15) as raw:
            with context.wrap_socket(raw, server_hostname=host) as secure:
                cert = secure.getpeercert()
                cipher = secure.cipher()
    except (OSError, ssl.SSLError) as exc:
        raise ToolError(f"conexão TLS falhou: {exc}") from None
    subject = ", ".join(f"{k}={v}" for item in cert.get("subject", []) for k, v in item)
    issuer = ", ".join(f"{k}={v}" for item in cert.get("issuer", []) for k, v in item)
    sans = ", ".join(value for kind, value in cert.get("subjectAltName", []) if kind == "DNS")
    return (
        f"{host}:{port} — TLS {cipher[1] if cipher else '?'}\n"
        f"assunto: {subject}\n"
        f"emissor: {issuer}\n"
        f"válido: {cert.get('notBefore')} → {cert.get('notAfter')}\n"
        f"SANs: {sans or '—'}"
    )


def http_headers(args: dict[str, Any], ctx: ToolContext) -> str:
    url = str(args.get("url", "")).strip()
    if not re.match(r"^https?://", url):
        raise ToolError("URL precisa começar com http(s)://")
    try:
        response = httpx.get(url, headers={"User-Agent": USER_AGENT}, timeout=25, follow_redirects=True)
    except httpx.HTTPError as exc:
        raise ToolError(f"não consegui acessar: {exc}") from None
    interesting = [
        "strict-transport-security",
        "content-security-policy",
        "x-frame-options",
        "x-content-type-options",
        "referrer-policy",
        "permissions-policy",
        "server",
        "x-powered-by",
        "set-cookie",
    ]
    lines = [f"{url} → HTTP {response.status_code}"]
    for header in interesting:
        value = response.headers.get(header)
        if value:
            lines.append(f"  {header}: {value[:300]}")
    missing = [
        header
        for header in ("strict-transport-security", "content-security-policy", "x-content-type-options")
        if header not in response.headers
    ]
    if missing:
        lines.append("ausentes: " + ", ".join(missing))
    return "\n".join(lines)


def hash_data(args: dict[str, Any], ctx: ToolContext) -> str:
    algorithm = str(args.get("algorithm", "sha256")).lower()
    if algorithm not in {"md5", "sha1", "sha256", "sha512"}:
        raise ToolError("algoritmo deve ser md5, sha1, sha256 ou sha512")
    text = args.get("text")
    path = args.get("path")
    if path:
        from pathlib import Path

        target = Path(str(path)).expanduser()
        if not target.is_file():
            raise ToolError(f"arquivo não encontrado: {target}")
        digest = hashlib.new(algorithm)
        with target.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
        return f"{algorithm}({target}) = {digest.hexdigest()}"
    if text is None:
        raise ToolError("informe text ou path")
    digest = hashlib.new(algorithm)
    digest.update(str(text).encode("utf-8"))
    return f"{algorithm}({str(text)[:60]!r}) = {digest.hexdigest()}"


# ---------------------------------------------------------------- registro


def build_science_tools() -> list[Tool]:
    return [
        Tool(
            "math",
            "Matemática simbólica exata (SymPy): solve, simplify, expand, factor, diff, "
            "integrate, limit, series, eval, numeric, det, inverse, eigenvals, transpose. "
            "Use SEMPRE em vez de calcular de cabeça.",
            _schema(
                {
                    "action": {
                        "type": "string",
                        "enum": [
                            "solve", "simplify", "expand", "factor", "diff", "integrate",
                            "limit", "series", "eval", "numeric", "det", "inverse",
                            "eigenvals", "transpose",
                        ],
                    },
                    "expression": _str("expressão, ex.: 'x**2 - 5*x + 6'"),
                    "equations": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "para solve: lista de equações, com ou sem '='",
                    },
                    "variable": _str("variável principal (padrão x)"),
                    "matrix": {"type": "array", "items": {"type": "array", "items": {}}},
                    "point": _str("para limit/series"),
                    "order": _int("ordem de derivada/série"),
                    "lower": _str("limite inferior de integração"),
                    "upper": _str("limite superior de integração"),
                    "values": {"type": "object", "description": "para eval: {símbolo: valor}"},
                    "precision": _int("dígitos significativos"),
                },
                [],
            ),
            math_tool,
            group="math",
        ),
        Tool(
            "convert_units",
            "Converte unidades com precisão (Pint), incluindo SI, imperiais e temperatura.",
            _schema(
                {
                    "value": {"type": "number", "description": "valor numérico"},
                    "from_unit": _str("ex.: 'km/h', 'psi', 'kWh', 'degC'"),
                    "to_unit": _str("ex.: 'm/s', 'bar', 'J', 'degF'"),
                },
                ["value", "from_unit", "to_unit"],
            ),
            convert_units,
            group="math",
        ),
        Tool(
            "constant",
            "Valores CODATA de constantes físicas. Sem nome, lista todas.",
            _schema({"name": _str("ex.: c, g, G, h, k_B, R_earth")}, []),
            constant,
            group="math",
        ),
        Tool(
            "wiki",
            "Resumo enciclopédico da Wikipédia com fonte e coordenadas. Bom para geografia, "
            "geologia, meio ambiente, línguas e fatos gerais.",
            _schema(
                {"query": _str("tema"), "lang": _str("código do idioma, ex.: pt, en")},
                ["query"],
            ),
            wiki,
            group="knowledge",
        ),
        Tool(
            "geo",
            "Localiza um lugar (OpenStreetMap), com coordenadas, elevação e clima atual. "
            "Sem chave de API.",
            _schema({"place": _str("cidade, rio, formação, endereço")}, ["place"]),
            geo,
            group="knowledge",
        ),
        Tool(
            "maps_search",
            "Grounding local (Gemini 4 Argon Maps): lugares no mapa com citação de fonte. OpenStreetMap, sem chave Google.",
            _schema(
                {
                    "query": _str("o que achar, ex. cafeteria perto"),
                    "place": _str("cidade ou âncora; vazio = identity.place"),
                },
                ["query"],
            ),
            maps_search,
            group="knowledge",
        ),
        Tool(
            "earthquakes",
            "Sismos recentes do USGS: magnitude, profundidade, local. Dados de geologia/tectônica.",
            _schema(
                {
                    "days": _int("janela em dias (máx 90)", 7),
                    "min_magnitude": {"type": "number", "default": 4.5},
                    "limit": _int("quantidade", 8),
                },
                [],
            ),
            earthquakes,
            group="knowledge",
        ),
        Tool(
            "dns_lookup",
            "Consulta DNS via DoH (Cloudflare): A, AAAA, MX, TXT, NS, CNAME, SOA.",
            _schema(
                {"domain": _str("domínio"), "record_type": _str("tipo de registro (padrão A)")},
                ["domain"],
            ),
            dns_lookup,
            group="security",
        ),
        Tool(
            "tls_certificate",
            "Inspeciona o certificado TLS de um host: emissor, validade, SANs, cifra.",
            _schema({"host": _str("hostname"), "port": _int("porta", 443)}, ["host"]),
            tls_certificate,
            group="security",
        ),
        Tool(
            "http_headers",
            "Verifica cabeçalhos de segurança HTTP de uma URL (HSTS, CSP, etc.).",
            _schema({"url": _str("URL http(s)")}, ["url"]),
            http_headers,
            group="security",
        ),
        Tool(
            "hash_data",
            "Calcula hash de texto ou arquivo (md5, sha1, sha256, sha512).",
            _schema(
                {
                    "text": _str("texto"),
                    "path": _str("arquivo"),
                    "algorithm": {"type": "string", "enum": ["md5", "sha1", "sha256", "sha512"]},
                },
                [],
            ),
            hash_data,
            group="security",
        ),
    ]
