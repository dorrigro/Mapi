"""Auto-treinamento do Infinite via internet.

Pesquisa em fontes públicas (arXiv, OpenAlex, PubMed, RFC, NIST, MDN, DDG),
destila o que leu e grava em data/treinamento + data/corpus. Sem Wikipedia.
Sem LLM de terceiros. O texto guardado é o que a página devolveu — não invento.
"""

from __future__ import annotations

import json
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse, unquote

import httpx

from .tools import Tool, ToolContext, _int, _schema, _str, _truncate

USER_AGENT = "Infinite/0.1 (personal local training; +https://localhost)"
WIKI = re.compile(
    r"wikipedia|wikimedia|wikidata|wiktionary|wikiquote|wikisource|wikibooks|"
    r"wikiversity|wikinews|mediawiki|wiki\.org|/wiki/",
    re.I,
)
BLOCKED = re.compile(r"(\.onion|i2p|\.bit\b|darkweb|warez|\bcrack\b|\bexploit-db\b)", re.I)
HTML_TAG = re.compile(r"<[^>]+>")
SCRIPT = re.compile(r"<(script|style|noscript)[^>]*>.*?</\1>", re.I | re.S)
DDG_HREF = re.compile(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"', re.I)

MAX_CYCLES = 100_000

# Um ciclo = uma consulta. Até 100000 ciclos, sem Wikipedia.
_SEEDS: list[tuple[str, str]] = [
    # matemática, cálculo, probabilidade
    ("matematica", "álgebra linear espaços vetoriais"),
    ("matematica", "cálculo diferencial e integral"),
    ("matematica", "limites derivadas integrais"),
    ("matematica", "equações diferenciais ordinárias"),
    ("matematica", "equações diferenciais parciais"),
    ("matematica", "análise real sequências séries"),
    ("matematica", "álgebra abstrata grupos anéis"),
    ("matematica", "teoria dos números primos modular"),
    ("matematica", "geometria analítica vetores"),
    ("matematica", "trigonometria identidades"),
    ("matematica", "otimização convexa"),
    ("matematica", "métodos numéricos Newton-Raphson"),
    ("probabilidade", "probabilidade axiomática Kolmogorov"),
    ("probabilidade", "variáveis aleatórias esperança variância"),
    ("probabilidade", "distribuição normal binomial Poisson"),
    ("probabilidade", "teorema de Bayes"),
    ("probabilidade", "lei dos grandes números"),
    ("probabilidade", "teorema central do limite"),
    ("probabilidade", "processos estocásticos Markov"),
    ("probabilidade", "estatística inferencial intervalo de confiança"),
    ("probabilidade", "teste de hipótese p-valor"),
    ("probabilidade", "regressão linear mínimos quadrados"),
    ("calculo", "análise dimensional SI"),
    ("calculo", "erro percentual incerteza de medição"),
    ("calculo", "juros compostos amortização"),
    ("calculo", "conversores de unidades engenharia"),
    # engenharias
    ("engenharia_civil", "concreto armado NBR 6118"),
    ("engenharia_civil", "fundações sapatas estacas"),
    ("engenharia_civil", "estruturas de aço ligações"),
    ("engenharia_civil", "hidráulica canais tubulações"),
    ("engenharia_civil", "saneamento tratamento de água"),
    ("engenharia_civil", "geotecnia mecânica dos solos"),
    ("engenharia_civil", "pavimentação asfalto CBR"),
    ("engenharia_civil", "pontes cargas móveis"),
    ("engenharia_mecanica", "resistência dos materiais tensão deformação"),
    ("engenharia_mecanica", "elementos de máquinas eixos mancais"),
    ("engenharia_mecanica", "termodinâmica ciclos Rankine Otto"),
    ("engenharia_mecanica", "transferência de calor condução convecção"),
    ("engenharia_mecanica", "mecânica dos fluidos Bernoulli"),
    ("engenharia_mecanica", "vibrações mecânicas"),
    ("engenharia_mecanica", "manufatura usinagem tolerâncias"),
    ("engenharia_eletrica", "circuitos CA CC Kirchhoff"),
    ("engenharia_eletrica", "máquinas elétricas transformadores"),
    ("engenharia_eletrica", "sistemas de potência fluxo de carga"),
    ("engenharia_eletrica", "eletrônica analógica operacional"),
    ("engenharia_eletrica", "eletrônica digital portas lógicas"),
    ("engenharia_eletrica", "controle PID realimentação"),
    ("engenharia_eletrica", "proteção contra descargas aterramento"),
    ("engenharia_quimica", "balanços de massa e energia"),
    ("engenharia_quimica", "reatores químicos cinética"),
    ("engenharia_quimica", "operações unitárias destilação"),
    ("engenharia_quimica", "transferência de massa"),
    ("engenharia_producao", "lean manufacturing TOC"),
    ("engenharia_producao", "PERT CPM cronograma"),
    ("engenharia_producao", "controle estatístico de processo"),
    ("engenharia_materiais", "diagrama ferro-carbono"),
    ("engenharia_materiais", "ensaios de tração dureza fadiga"),
    ("engenharia_materiais", "polímeros cerâmicas compósitos"),
    ("engenharia_ambiental", "tratamento de efluentes"),
    ("engenharia_ambiental", "inventário de emissões GEE"),
    ("engenharia_ambiental", "gestão de resíduos sólidos"),
    ("engenharia_aeroespacial", "aerodinâmica sustentação arrasto"),
    ("engenharia_aeroespacial", "propulsão foguetes turbinas"),
    ("engenharia_naval", "estabilidade de embarcações"),
    ("engenharia_petroleo", "reservatórios perfuração"),
    ("engenharia_minas", "lavra desmonte ventilação"),
    ("engenharia_agricola", "irrigação solos máquinas agrícolas"),
    ("engenharia_biomedica", "instrumentação biomédica sensores"),
    ("engenharia_computacao", "arquitetura de computadores CPU"),
    ("engenharia_telecom", "modulação OFDM redes móveis"),
    ("engenharia_nuclear", "fissão reatores proteção radiológica"),
    ("engenharia_automotiva", "dinâmica veicular suspensão"),
    ("engenharia_software", "requisitos arquitetura testes"),
    # arquitetura
    ("arquitetura", "partido arquitetônico programa de necessidades"),
    ("arquitetura", "NBR 9050 acessibilidade"),
    ("arquitetura", "conforto térmico iluminação natural"),
    ("arquitetura", "sistemas estruturais edifícios"),
    ("arquitetura", "urbanismo uso do solo"),
    ("arquitetura", "detalhamento construtivo alvenaria"),
    ("arquitetura", "patrimônio restauro carta de Veneza"),
    ("arquitetura", "BIM IFC coordenação de projetos"),
    ("arquitetura", "acústica de salas"),
    ("arquitetura", "paisagismo drenagem urbana"),
    # programação
    ("programacao", "Python estruturas de dados"),
    ("programacao", "algoritmos complexidade Big-O"),
    ("programacao", "estruturas de dados árvores grafos"),
    ("programacao", "SQL normalização índices"),
    ("programacao", "HTTP REST APIs"),
    ("programacao", "Git fluxo de branches"),
    ("programacao", "testes unitários TDD"),
    ("programacao", "segurança OWASP Top 10"),
    ("programacao", "concorrência threads async"),
    ("programacao", "sistemas operacionais processos memória"),
    ("programacao", "redes TCP IP"),
    ("programacao", "compilers parsing"),
    ("programacao", "TypeScript JavaScript ESM"),
    ("programacao", "Rust ownership borrowing"),
    ("programacao", "C memória ponteiros"),
    ("programacao", "Docker containers"),
    ("programacao", "design patterns GoF"),
    ("programacao", "clean architecture"),
    # línguas
    ("linguas", "gramática portuguesa concordância"),
    ("linguas", "ortografia acordo ortográfico"),
    ("linguas", "English grammar tenses"),
    ("linguas", "Spanish verb conjugation"),
    ("linguas", "French articles gender"),
    ("linguas", "German cases der die das"),
    ("linguas", "fonética IPA"),
    ("linguas", "tradução equivalência pragmática"),
    ("linguas", "escrita técnica clareza"),
    ("linguas", "latim raízes científicas"),
    # atendimento, suporte, compras
    ("atendimento", "atendimento ao cliente escuta ativa"),
    ("atendimento", "ITIL service desk incidentes"),
    ("atendimento", "SLA OLA indicadores"),
    ("suporte", "troubleshooting método 5 porquês"),
    ("suporte", "documentação de incidente postmortem"),
    ("suporte", "escalonamento N1 N2 N3"),
    ("compras", "processo de compras RFQ RFP"),
    ("compras", "avaliação de fornecedores"),
    ("compras", "estoque EOQ lead time"),
    ("compras", "contratos cláusulas de fornecimento"),
    ("compras", "incoterms 2020"),
    # biologia
    ("biologia", "célula eucariótica organelas"),
    ("biologia", "DNA RNA transcrição tradução"),
    ("biologia", "mitose meiose"),
    ("biologia", "evolução seleção natural"),
    ("biologia", "ecologia cadeias alimentares"),
    ("biologia", "fisiologia vegetal fotossíntese"),
    ("biologia", "microbiologia bactérias vírus"),
    ("biologia", "imunologia anticorpos"),
    ("biologia", "genética mendeliana"),
    ("biologia", "neurociência sinapse"),
    # medicina (fonte NIH/CDC/WHO/PubMed — não substitui médico)
    ("medicina", "sinais vitais interpretação"),
    ("medicina", "primeiros socorros RCP"),
    ("medicina", "farmacocinética absorção"),
    ("medicina", "antibióticos resistência"),
    ("medicina", "diabetes mellitus manejo"),
    ("medicina", "hipertensão arterial"),
    ("medicina", "vacinação calendário"),
    ("medicina", "ética médica consentimento"),
    ("medicina", "epidemiologia incidência prevalência"),
    ("medicina", "diagnóstico diferencial raciocínio clínico"),
    # conhecimentos gerais (fontes oficiais, não enciclopédia wiki)
    ("geral", "Sistema Internacional de Unidades NIST"),
    ("geral", "leis de Newton"),
    ("geral", "leis da termodinâmica"),
    ("geral", "tabela periódica grupos períodos"),
    ("geral", "ligações químicas"),
    ("geral", "astronomia sistema solar NASA"),
    ("geral", "clima atmosfera NOAA"),
    ("geral", "sismos USGS"),
    ("geral", "economia oferta demanda inflação"),
    ("geral", "estatística descritiva mediana"),
    ("geral", "lógica proposicional"),
    ("geral", "ética argumentação falácias"),
    ("geral", "nutrição macronutrientes"),
    ("geral", "segurança do trabalho NR-12"),
    ("geral", "privacidade LGPD princípios"),
]

_ANGLES = (
    "fundamentos",
    "práticas recomendadas",
    "handbook review",
    "método passo a passo",
    "erros comuns",
)
_YEARS = tuple(range(1995, 2027))
_EXTRAS = ("", "review", "handbook", "lecture notes", "open access", "tutorial", "standard", "guideline")


def is_wiki_url(url: str) -> bool:
    return bool(WIKI.search(url or ""))


def iter_curriculum(cycles: int = 1000):
    cycles = max(1, min(int(cycles), MAX_CYCLES))
    n_seeds = len(_SEEDS)
    for index in range(cycles):
        domain, topic = _SEEDS[index % n_seeds]
        angle = _ANGLES[(index // n_seeds) % len(_ANGLES)]
        year = _YEARS[(index // max(1, n_seeds * len(_ANGLES))) % len(_YEARS)]
        extra = _EXTRAS[index % len(_EXTRAS)]
        page = (index // max(1, n_seeds)) % 80
        query = " ".join(part for part in (topic, angle, str(year), extra) if part)
        yield {"domain": domain, "query": query, "topic": topic, "page": page}


def curriculum(cycles: int = 1000) -> list[dict[str, str]]:
    return list(iter_curriculum(cycles))


def _cycle_source(index: int, domain: str) -> str:
    if domain in {"medicina", "biologia"}:
        return ("pubmed", "openalex", "ddg")[index % 3]
    return ("arxiv", "openalex", "ddg")[index % 3]


@dataclass
class TrainItem:
    id: str
    topic: str
    source: str
    url: str
    title: str
    summary: str
    rules: list[str]
    tags: list[str]
    learned_at: str = field(default_factory=lambda: datetime.now().isoformat())


class SelfTrainer:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.data_dir = self.root / "data" / "treinamento"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.corpus_dir = self.root / "data" / "corpus"
        self.corpus_dir.mkdir(parents=True, exist_ok=True)
        self.db_file = self.data_dir / "knowledge.json"
        self.log_file = self.data_dir / "train_log.jsonl"
        self.progress_file = self.data_dir / "progress.json"
        self.knowledge: list[TrainItem] = []
        self._urls: set[str] = set()
        self.load()

    def load(self):
        if self.db_file.exists():
            try:
                raw = json.loads(self.db_file.read_text(encoding="utf-8"))
                for item in raw:
                    self.knowledge.append(TrainItem(**item))
                    self._urls.add(str(item.get("url") or ""))
            except Exception:
                self.knowledge = []

    def save(self):
        data = [item.__dict__ for item in self.knowledge]
        self.db_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def log(self, event: str, details: dict[str, Any]):
        try:
            with self.log_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"event": event, "time": datetime.now().isoformat(), **details}, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def _write_progress(self, **fields: Any) -> None:
        payload = {"updated": datetime.now().isoformat(), **fields}
        try:
            self.progress_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _safe_url(self, url: str) -> bool:
        try:
            parsed = urlparse(url)
            if parsed.scheme not in {"http", "https"}:
                return False
            host = (parsed.netloc or "").lower()
            if host.startswith("localhost") or host.startswith("127.") or host.startswith("0."):
                return False
            if BLOCKED.search(url) or BLOCKED.search(host):
                return False
            if is_wiki_url(url) or is_wiki_url(host):
                return False
            return True
        except Exception:
            return False

    def _client(self) -> httpx.Client:
        return httpx.Client(
            headers={"User-Agent": USER_AGENT, "Accept": "application/json, text/html, application/xml, */*"},
            timeout=25.0,
            follow_redirects=True,
        )

    def _unwrap_ddg(self, href: str) -> str:
        href = unquote(href)
        if "uddg=" in href:
            try:
                query = parse_qs(urlparse(href).query)
                if query.get("uddg"):
                    return unquote(query["uddg"][0])
            except Exception:
                pass
        return href

    def search_ddg(self, query: str, limit: int, client: httpx.Client) -> list[dict[str, str]]:
        found: list[dict[str, str]] = []
        try:
            response = client.get(
                "https://html.duckduckgo.com/html/",
                params={"q": f"{query} -site:wikipedia.org -site:wikimedia.org -site:wikidata.org"},
            )
            for href in DDG_HREF.findall(response.text):
                url = self._unwrap_ddg(href)
                if self._safe_url(url):
                    found.append({"url": url, "title": url, "via": "ddg"})
                if len(found) >= limit:
                    break
        except Exception as exc:
            self.log("search_error", {"query": query, "via": "ddg", "err": str(exc)})
        return found

    def search_arxiv(self, query: str, limit: int, client: httpx.Client, start: int = 0) -> list[dict[str, str]]:
        found: list[dict[str, str]] = []
        try:
            response = client.get(
                "https://export.arxiv.org/api/query",
                params={"search_query": f"all:{query}", "start": max(0, int(start)), "max_results": limit},
            )
            root = ET.fromstring(response.text)
            ns = {"a": "http://www.w3.org/2005/Atom"}
            for entry in root.findall("a:entry", ns)[:limit]:
                link = ""
                for item in entry.findall("a:link", ns):
                    if item.attrib.get("type") == "text/html" or item.attrib.get("rel") == "alternate":
                        link = item.attrib.get("href") or ""
                        break
                title = (entry.findtext("a:title", default="", namespaces=ns) or "").strip()
                summary = (entry.findtext("a:summary", default="", namespaces=ns) or "").strip()
                if link and self._safe_url(link):
                    found.append({"url": link, "title": title, "summary": summary[:800], "via": "arxiv"})
        except Exception as exc:
            self.log("search_error", {"query": query, "via": "arxiv", "err": str(exc)})
        return found

    def search_openalex(self, query: str, limit: int, client: httpx.Client, start: int = 0) -> list[dict[str, str]]:
        found: list[dict[str, str]] = []
        try:
            response = client.get(
                "https://api.openalex.org/works",
                params={
                    "search": query,
                    "per_page": limit,
                    "page": max(1, int(start) + 1),
                    "filter": "is_retracted:false",
                },
            )
            for work in (response.json().get("results") or [])[:limit]:
                url = (
                    (work.get("primary_location") or {}).get("landing_page_url")
                    or work.get("id")
                    or ""
                )
                title = work.get("display_name") or url
                abstract = work.get("abstract_inverted_index") or {}
                summary = ""
                if isinstance(abstract, dict) and abstract:
                    bag: dict[int, str] = {}
                    for word, positions in abstract.items():
                        for pos in positions or []:
                            bag[int(pos)] = word
                    summary = " ".join(bag[i] for i in sorted(bag))[:800]
                if url and self._safe_url(str(url)):
                    found.append({"url": str(url), "title": str(title), "summary": summary, "via": "openalex"})
        except Exception as exc:
            self.log("search_error", {"query": query, "via": "openalex", "err": str(exc)})
        return found

    def search_pubmed(self, query: str, limit: int, client: httpx.Client, start: int = 0) -> list[dict[str, str]]:
        found: list[dict[str, str]] = []
        try:
            search = client.get(
                "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
                params={
                    "db": "pubmed",
                    "term": query,
                    "retmax": limit,
                    "retstart": max(0, int(start)),
                    "retmode": "json",
                },
            )
            ids = (search.json().get("esearchresult") or {}).get("idlist") or []
            if not ids:
                return found
            summary = client.get(
                "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
                params={"db": "pubmed", "id": ",".join(ids), "retmode": "json"},
            )
            result = summary.json().get("result") or {}
            for pmid in ids:
                item = result.get(pmid) or {}
                title = item.get("title") or pmid
                url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
                if self._safe_url(url):
                    found.append({"url": url, "title": str(title), "summary": str(item.get("source") or ""), "via": "pubmed"})
        except Exception as exc:
            self.log("search_error", {"query": query, "via": "pubmed", "err": str(exc)})
        return found

    def search(
        self,
        query: str,
        domain: str = "",
        max_results: int = 3,
        start: int = 0,
        source: str = "",
        client: httpx.Client | None = None,
    ) -> list[dict[str, str]]:
        found: list[dict[str, str]] = []
        seen: set[str] = set()
        own = client is None
        session = client or self._client()
        try:
            if not source:
                if domain in {"medicina", "biologia"}:
                    source = "pubmed"
                elif start % 3 == 0:
                    source = "arxiv"
                elif start % 3 == 1:
                    source = "openalex"
                else:
                    source = "ddg"
            if source == "pubmed":
                bucket = self.search_pubmed(query, max_results, session, start=start)
            elif source == "arxiv":
                bucket = self.search_arxiv(query, max_results, session, start=start)
            elif source == "openalex":
                bucket = self.search_openalex(query, max_results, session, start=start)
            else:
                bucket = self.search_ddg(query, max_results, session)
            for item in bucket:
                url = item.get("url") or ""
                if url in seen or url in self._urls or not self._safe_url(url):
                    continue
                seen.add(url)
                found.append(item)
                if len(found) >= max_results:
                    break
        finally:
            if own:
                session.close()
        return found

    def _plain(self, raw: str) -> str:
        text = SCRIPT.sub(" ", raw or "")
        text = HTML_TAG.sub(" ", text)
        text = re.sub(r"\s+", " ", text)
        return text.strip()

    def fetch_and_distill(
        self,
        hit: dict[str, str],
        topic: str,
        domain: str,
        client: httpx.Client | None = None,
    ) -> TrainItem | None:
        url = hit.get("url") or ""
        if not self._safe_url(url) or is_wiki_url(url):
            return None
        body = (hit.get("summary") or "").strip()
        title = (hit.get("title") or "").strip()
        if len(body) < 120:
            own = client is None
            session = client or self._client()
            try:
                response = session.get(url)
                if is_wiki_url(str(response.url)):
                    return None
                body = self._plain(response.text)[:9000]
                url = str(response.url)
            except Exception as exc:
                self.log("fetch_error", {"url": url, "err": str(exc)})
                if len(body) < 40:
                    return None
            finally:
                if own:
                    session.close()
        if is_wiki_url(url):
            return None
        if not title:
            title = body[:120]
        rules: list[str] = []
        for piece in re.split(r"(?<=[.!?])\s+", body):
            line = piece.strip()
            if 50 <= len(line) <= 280:
                low = line.lower()
                if any(token in low for token in ("deve", "must", "should", "formula", "defin", "método", "method", "principle", "evitar", "use ")):
                    rules.append(line if line.endswith(".") else line + ".")
            if len(rules) >= 6:
                break
        if not rules:
            chunk = body[:400].strip()
            if chunk:
                rules = [chunk]
        if not rules:
            return None
        host = urlparse(url).netloc or "fonte"
        return TrainItem(
            id=f"{int(time.time())}_{abs(hash(url)) % 100000}",
            topic=topic,
            source=host,
            url=url,
            title=title[:180],
            summary=body[:700].strip(),
            rules=rules,
            tags=[domain or topic, host, hit.get("via") or "web"],
        )

    def _append_corpus(self, item: TrainItem) -> None:
        path = self.corpus_dir / "web-intensive.md"
        block = (
            f"\n\n## {item.topic}\n\n"
            f"Fonte: {item.url}\n"
            f"{item.summary}\n"
            + "\n".join(f"- {rule}" for rule in item.rules)
            + "\n"
        )
        try:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(block)
        except OSError:
            pass

    def train_cycle(
        self,
        topics: list[str] | None = None,
        rounds: int = 1000,
        pause: float = 0.9,
        on_progress: Any | None = None,
    ) -> dict[str, Any]:
        rounds = max(1, min(int(rounds), MAX_CYCLES))
        if rounds >= 10_000 and pause >= 0.89:
            pause = 0.35
        if topics:
            plan: Any = [{"domain": "custom", "query": topic, "topic": topic} for topic in topics[:rounds]]
            while len(plan) < rounds:
                plan.append(plan[len(plan) % len(topics)])
            plan = plan[:rounds]
            sample = [step["query"] for step in plan[:12]]
        else:
            plan = iter_curriculum(rounds)
            sample = [step["query"] for step in curriculum(min(12, rounds))]
        trained = 0
        skipped_wiki = 0
        start = 0
        if self.progress_file.exists():
            try:
                prev = json.loads(self.progress_file.read_text(encoding="utf-8"))
                if int(prev.get("total_cycles") or 0) == rounds and not prev.get("done"):
                    start = int(prev.get("cycle") or 0)
            except (OSError, json.JSONDecodeError, TypeError, ValueError):
                start = 0
        report_every = 100 if rounds >= 10_000 else 10
        save_every = 25 if rounds >= 10_000 else 10
        self.log("intensive_start", {"cycles": rounds, "resume": start, "seeds": len(_SEEDS)})
        with self._client() as client:
            for index, step in enumerate(plan):
                if index < start:
                    continue
                query = step["query"]
                domain = step.get("domain") or ""
                topic = step.get("topic") or query
                page = int(step.get("page") or (index % 80))
                source = _cycle_source(index, domain)
                self._write_progress(
                    cycle=index + 1,
                    total_cycles=rounds,
                    query=query,
                    trained=trained,
                    total=len(self.knowledge),
                    done=False,
                )
                hits = self.search(
                    query,
                    domain=domain,
                    max_results=1,
                    start=page,
                    source=source,
                    client=client,
                )
                for hit in hits:
                    if is_wiki_url(hit.get("url") or ""):
                        skipped_wiki += 1
                        continue
                    item = self.fetch_and_distill(hit, topic, domain, client=client)
                    if item is None or item.url in self._urls:
                        continue
                    self.knowledge.append(item)
                    self._urls.add(item.url)
                    self._append_corpus(item)
                    trained += 1
                    self.log("learned", {"topic": topic, "url": item.url, "via": (hit.get("via") or "")})
                if on_progress is not None and (
                    (index + 1) == 1 or (index + 1) % report_every == 0 or (index + 1) == rounds
                ):
                    on_progress(
                        {
                            "cycle": index + 1,
                            "total": rounds,
                            "trained": trained,
                            "knowledge": len(self.knowledge),
                            "query": query,
                        }
                    )
                if (index + 1) % save_every == 0:
                    self.save()
                time.sleep(max(0.2, float(pause)))
        self.save()
        self._write_progress(
            cycle=rounds,
            total_cycles=rounds,
            trained=trained,
            total=len(self.knowledge),
            done=True,
            skipped_wiki=skipped_wiki,
        )
        self.log("intensive_done", {"trained": trained, "total": len(self.knowledge), "skipped_wiki": skipped_wiki})
        return {
            "trained": trained,
            "total": len(self.knowledge),
            "cycles": rounds,
            "skipped_wiki": skipped_wiki,
            "topics": sample,
        }

    def inject_context(self) -> str:
        if not self.knowledge:
            return ""
        recent = self.knowledge[-12:]
        lines = ["## CONHECIMENTO AUTO-TREINADO (Internet pública, sem Wikipedia)"]
        for item in recent:
            rule = item.rules[0][:150] if item.rules else item.summary[:150]
            lines.append(f"- [{item.topic}] {rule}")
        return "\n".join(lines)

    def status(self) -> str:
        progress = ""
        if self.progress_file.exists():
            try:
                prog = json.loads(self.progress_file.read_text(encoding="utf-8"))
                progress = (
                    f" | ciclo {prog.get('cycle')}/{prog.get('total_cycles')}"
                    f"{' (feito)' if prog.get('done') else ' (em andamento)'}"
                )
            except (OSError, json.JSONDecodeError):
                progress = ""
        return f"Conhecimento acumulado: {len(self.knowledge)} itens | Pasta: {self.data_dir}{progress}"


_trainer = None


def get_trainer(root: Path | None = None) -> SelfTrainer:
    global _trainer
    if _trainer is None:
        if root is None:
            from .config import ROOT

            root = ROOT
        _trainer = SelfTrainer(root)
    return _trainer


def train_from_web(args: dict[str, Any], ctx: ToolContext) -> str:
    raw = args.get("topics")
    topics: list[str] | None
    if isinstance(raw, str) and raw.strip():
        topics = [part.strip() for part in raw.split(",") if part.strip()]
    elif isinstance(raw, list):
        topics = [str(item).strip() for item in raw if str(item).strip()]
    else:
        topics = None
    rounds = int(args.get("rounds") or args.get("cycles") or 3)
    trainer = get_trainer(ctx.root)
    result = trainer.train_cycle(topics, rounds)
    return _truncate(
        "Auto-treinamento (sem Wikipedia) concluído.\n"
        f"Ciclos: {result['cycles']}\n"
        f"Novos itens: {result['trained']}\n"
        f"Total na base: {result['total']}\n"
        f"Wikipedia ignorada: {result['skipped_wiki']} URLs\n"
        f"Amostra: {', '.join(result['topics'][:8])}"
    )


def train_status(args: dict[str, Any], ctx: ToolContext) -> str:
    return get_trainer(ctx.root).status()


def train_show(args: dict[str, Any], ctx: ToolContext) -> str:
    trainer = get_trainer(ctx.root)
    limit = int(args.get("limit") or 10)
    if not trainer.knowledge:
        return "Nenhum conhecimento treinado ainda. Rode train_from_web ou infinite --train-web."
    lines = [f"ÚLTIMOS {limit} ITENS APRENDIDOS (sem Wikipedia):"]
    for item in trainer.knowledge[-limit:]:
        lines.append(f"\n[{item.topic}] {item.source}")
        lines.append(f"URL: {item.url}")
        lines.append(f"Regras: {' | '.join(item.rules[:3])}")
    return _truncate("\n".join(lines))


def build_selftrain_tools() -> list[Tool]:
    return [
        Tool(
            "train_from_web",
            "Treina o Infinite na internet (arXiv, OpenAlex, PubMed, DDG). Sem Wikipedia. Grava em data/treinamento e data/corpus.",
            _schema(
                {
                    "topics": {"type": "string", "description": "Temas separados por vírgula; vazio = currículo completo"},
                    "rounds": _int("Quantos ciclos (1 consulta cada). Intensivo: até 100000", 3),
                    "cycles": _int("Alias de rounds", 3),
                },
                [],
            ),
            train_from_web,
            group="treinamento",
        ),
        Tool(
            "train_status",
            "Mostra quantos itens o Infinite já aprendeu pela internet.",
            _schema({}, []),
            train_status,
            group="treinamento",
        ),
        Tool(
            "train_show",
            "Mostra o conhecimento mais recente aprendido pela internet.",
            _schema({"limit": _int("Quantidade", 10)}, []),
            train_show,
            group="treinamento",
        ),
    ]
