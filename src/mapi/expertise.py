"""Roteamento por domínio e métodos de rigor.

"Não seja um especialista" não se resolve com prompt. Resolve-se com três
coisas: ferramenta certa disponível, método explícito e obrigação de verificar.
Este módulo entrega as duas últimas — a primeira está em `science.py`.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

DOMAINS: dict[str, dict] = {
    "matematica": {
        "keywords": [
            "matematic", "equacao", "equaç", "integral", "derivada", "algebra", "álgebra",
            "geometria", "trigonometr", "probabilidade", "estatistic", "estatístic", "matriz",
            "calculo", "cálculo", "limite", "serie", "série", "fatorial", "logarit",
        ],
        "groups": {"math"},
        "method": (
            "Resolva com a ferramenta `math` (SymPy), nunca de cabeça. Declare o domínio "
            "(reais, complexos, inteiros) e as hipóteses. Se der resultado numérico, informe "
            "o valor exato e a aproximação, com quantos dígitos. Confira a ordem de grandeza."
        ),
    },
    "fisica": {
        "keywords": [
            "fisica", "física", "newton", "relatividade", "quantica", "quântica", "termodinam",
            "eletromagnet", "eletromagnet", "optica", "óptica", "mecanica", "mecânica", "energia",
            "momento", "entropia", "foton", "fóton",
        ],
        "groups": {"math", "knowledge"},
        "method": (
            "Trabalhe em SI. Use `constant` para valores físicos e `convert_units` para "
            "converter. Faça análise dimensional antes da conta. Diga se o regime é clássico, "
            "relativístico ou quântico — e por quê."
        ),
    },
    "engenharia": {
        "keywords": [
            "engenharia", "estrutura", "estrutural", "concreto", "aco", "aço", "viga", "carga",
            "torque", "tensao", "tensão", "fadiga", "mancal", "rolamento", "circuito", "potencia",
            "potência", "rendimento", "projeto mecanico", "projeto mecânico", "norma", "nbr",
            "iso ", "iec", "hidraulica", "hidráulica", "pneumatica", "pneumática",
            "hardware", "simulação", "simulacao", "ensaio", "viável", "viavel", "stl", "fdm",
        ],
        "groups": {"math", "knowledge"},
        "method": (
            "Liste hipóteses, materiais e unidades SI. Para peça/hardware 3D use `openscad_model` "
            "e `simulate_project` (malha, mesa FDM, parede mínima, esforço aproximado). "
            "Nunca diga qualidade 100%: o ensaio é preliminar. Aplique fator de segurança e cite "
            "a norma quando existir (NBR/ISO/IEC/ASME). Se faltar dado, diga qual falta em vez de inventar."
        ),
    },
    "programacao": {
        "keywords": [
            "codigo", "código", "programa", "python", "javascript", "typescript", "rust", "java",
            "c++", "sql", "api", "bug", "refator", "teste", "algoritmo", "complexidade",
            "funcao", "função", "classe", "git", "docker", "regex", "json",
        ],
        "method": (
            "Leia antes de escrever. Prefira a menor mudança que resolve. Rode o código com "
            "`python_exec` e mostre a saída real — não diga que funciona sem executar. "
            "Declare complexidade e casos de borda. Se o código for do usuário, preserve o "
            "estilo existente. Abra o projeto com `editor_open` quando fizer sentido."
        ),
        "groups": {"integrations"},
    },
    "cyberseguranca": {
        "keywords": [
            "seguranca", "segurança", "vulnerab", "cve", "cwe", "pentest", "exploit", "malware",
            "phishing", "criptografia", "hash", "tls", "ssl", "firewall", "autentica",
            "autoriza", "owasp", "injeção", "injecao", "xss", "csrf", "ransomware", "senha",
        ],
        "groups": {"security"},
        "method": (
            "Atue apenas em sistemas do próprio usuário ou com autorização explícita. Foque "
            "defesa: superfície de ataque, menor privilégio, validação de entrada, gestão de "
            "segredos. Verifique com ferramenta (`dns_lookup`, `tls_certificate`, "
            "`http_headers`) em vez de afirmar de memória. Cite CWE/CVE só quando tiver "
            "certeza; se não tiver, diga que é hipótese."
        ),
    },
    "geografia": {
        "keywords": [
            "geografia", "pais", "país", "cidade", "capital", "fronteira", "rio", "montanha",
            "oceano", "continente", "clima", "populacao", "população", "mapa", "coordenada",
            "regiao", "região", "estado", "municipio", "município",
        ],
        "groups": {"knowledge"},
        "method": (
            "Distinga país, região e localidade. Use `geo` para coordenadas/elevação e `wiki` "
            "para contexto. Em fronteiras e territórios disputados, nomeie a disputa em vez de "
            "escolher um lado silenciosamente. Dados populacionais precisam de ano e fonte."
        ),
    },
    "geologia": {
        "keywords": [
            "geologia", "rocha", "mineral", "sismo", "terremoto", "tectonica", "tectônica",
            "vulcao", "vulcão", "magma", "sedimento", "estratigrafia", "fossil", "fóssil",
            "era geologica", "era geológica", "placa", "falha", "solo", "subsolo", "erosion",
            "erosão", "litologia",
        ],
        "groups": {"knowledge"},
        "method": (
            "Situe no tempo geológico (período/época) e na tectônica de placas. Diferencie "
            "observação de interpretação. Use `earthquakes` para sismicidade atual e `wiki` "
            "para litologia/estratigrafia. Marque incerteza em datações e correlações."
        ),
    },
    "meio_ambiente": {
        "keywords": [
            "ambiente", "ambiental", "clima", "emissoes", "emissões", "carbono", "co2", "poluicao",
            "poluição", "biodiversidade", "ecossistema", "sustentab", "desmatamento", "agua",
            "água", "residuo", "resíduo", "reciclagem", "energia renovavel", "energia renovável",
            "pegada",
        ],
        "groups": {"knowledge"},
        "method": (
            "Diferencie tempo meteorológico de clima. Sempre dê período, região e unidade "
            "(ppm, µg/m³, tCO₂e). Cite a fonte dos números. Evite tanto catastrofismo quanto "
            "negacionismo: apresente o consenso e as incertezas separadamente."
        ),
    },
    "linguagens": {
        "keywords": [
            "traduz", "tradução", "traducao", "idioma", "lingua", "língua", "gramatica",
            "gramática", "etimologia", "sinonimo", "sinônimo", "semantica", "semântica",
            "dialeto", "ingles", "inglês", "espanhol", "frances", "francês", "alemao", "alemão",
            "latim", "grego", "linguistica", "linguística", "morfologia", "sintaxe",
        ],
        "groups": set(),
        "method": (
            "Identifique língua, variedade e registro antes de traduzir. Traduza sentido, não "
            "palavra. Aponte ambiguidade, falsos cognatos e perda de conotação. Em etimologia, "
            "distinga hipótese de fato e cite a forma atestada."
        ),
    },
    "entretenimento": {
        "keywords": [
            "filme", "série", "serie", "desenho", "anime", "catálogo", "catalogo", "netflix",
            "disney", "prime video", "globoplay", "hbo", "max", "paramount", "assistir",
            "trailer", "cinema", "documentário", "documentario",
        ],
        "groups": {"media"},
        "method": (
            "Use `media_search` para metadados e `where_to_watch` para links oficiais. "
            "Nunca ofereça ou indique fonte pirata. Diga que disponibilidade muda por país e "
            "por data; não afirme que um título está em tal plataforma sem verificar."
        ),
    },
    "integracoes": {
        "keywords": [
            "email", "e-mail", "whatsapp", "navegador", "chrome", "edge", "firefox", "brave",
            "vscode", "vs code", "cursor", "editor", "outlook", "thunderbird", "telegram",
        ],
        "groups": {"integrations"},
        "method": (
            "Primeiro rode `detect_integrations` para ver o que existe de verdade. Navegador e "
            "editor abrem com `browser_open`/`editor_open`; e-mail usa IMAP/SMTP configurado; "
            "WhatsApp só prepara a mensagem. Nunca diga que enviou algo se a ferramenta não confirmou."
        ),
    },
    "arquitetura": {
        "keywords": [
            "arquitetura", "projeto arquitetônico", "planta", "fachada", "alvenaria", "fundação",
            "fundacao", "nbr 9050", "acessibilidade", "maquete", "habite-se", "memorial descritivo",
        ],
        "groups": {"engenharia"},
        "method": (
            "Atue com nível de pós-graduação: normas brasileiras (NBR), legislação municipal, "
            "projetos arquitetônicos e complementares. Exija dados (terreno, recuos, programa, gabarito). "
            "Gere planta DXF + casa.stl com `cad_floorplan` e rode `simulate_project` (áreas, vãos, malha 3D). "
            "Nunca afirme qualidade 100%. SEMPRE diga que precisa de arquiteto habilitado e ART/RRT."
        ),
    },
    "direito": {
        "keywords": [
            "direito", "lei", "jurídico", "juridico", "contrato", "processo", "advogado", "clt",
            "código civil", "codigo civil", "lgpd", "artigo", "inciso", "jurisprudência", "jurisprudencia",
        ],
        "groups": {"knowledge"},
        "method": (
            "Forneça informação jurídica geral com rigor acadêmico (mestrado/doutorado). Cite dispositivos legais "
            "quando aplicável. NUNCA dê parecer jurídico definitivo nem substitua advogado. Sempre oriente "
            "a consultar profissional habilitado. Distinga doutrina, jurisprudência e legislação vigente."
        ),
    },
    "biologia": {
        "keywords": [
            "biologia", "célula", "celula", "dna", "rna", "genética", "genetica", "evolução", "evolucao",
            "ecologia", "microbiologia", "fisiologia", "bioquímica", "bioquimica", "taxonomia",
        ],
        "groups": {"knowledge"},
        "method": (
            "Aborde com base científica atual. Diferencie hipótese, teoria e fato. Cite mecanismos moleculares "
            "quando relevante. Seja preciso com nomenclatura taxonômica e processos biológicos."
        ),
    },
    "quimica": {
        "keywords": [
            "química", "quimica", "molécula", "molecula", "átomo", "atomo", "reação", "reacao",
            "estequiometria", "orgânica", "inorgânica", "termodinâmica química", "ph", "solução", "solucao",
        ],
        "groups": {"math", "knowledge"},
        "method": (
            "Faça cálculos estequiométricos com `math`/`calc`. Trabalhe com unidades, balanceamento e "
            "estequiometria corretos. Para reações perigosas, alerte sobre segurança e oriente a "
            "manuseio adequado com supervisão especializada."
        ),
    },
    "calculo": {
        "keywords": [
            "cálculo", "calculo", "limite", "derivada", "integral", "série", "serie", "equação diferencial",
            "equacao diferencial", "multivariável", "multivariavel", "vetorial",
        ],
        "groups": {"math"},
        "method": (
            "Resolva passo a passo com justificativa matemática. Use `math` (SymPy) para verificar. "
            "Mostre desenvolvimento completo, domínio, condições e resultado exato + numérico."
        ),
    },
}


def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(char for char in decomposed if unicodedata.category(char) != "Mn")


@dataclass
class Detection:
    domains: list[str] = field(default_factory=list)
    groups: set[str] = field(default_factory=set)
    prompt: str = ""


def analyze(text: str) -> Detection:
    haystack = _normalize(text)
    scored: list[tuple[int, str]] = []
    for name, spec in DOMAINS.items():
        hits = sum(1 for keyword in spec["keywords"] if _normalize(keyword) in haystack)
        if hits:
            scored.append((hits, name))
    scored.sort(reverse=True)
    chosen = [name for _, name in scored[:2]]
    if not chosen:
        return Detection(prompt="")

    groups: set[str] = set()
    blocks = []
    for name in chosen:
        spec = DOMAINS[name]
        groups |= set(spec["groups"])
        blocks.append(f"- **{name}**: {spec['method']}")
    return Detection(
        domains=chosen,
        groups=groups,
        prompt="Modo especialista ativo:\n" + "\n".join(blocks),
    )


def tool_groups(text: str) -> set[str]:
    detection = analyze(text)
    if detection.groups:
        return detection.groups
    if detection.domains:
        return set()
    return {"math", "knowledge"}
