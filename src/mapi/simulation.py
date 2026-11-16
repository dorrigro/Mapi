"""Ensaios preliminares de viabilidade em 3D: hardware, civil e arquitetura.

Roda no processo, sem software externo. Não é laudo, não é ART/RRT e **nunca**
afirma qualidade 100% — só diz se o estudo preliminar é viável, inviável ou
viável com ressalvas, com as checagens que de fato rodaram.
"""

from __future__ import annotations

import json
import math
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .tools import Tool, ToolContext, ToolError, _schema, _str

DISCLAIMER = (
    "Isto é um ensaio preliminar feito pelo Infinite neste PC. "
    "Não substitui cálculo de profissional habilitado, ensaio de laboratório, "
    "norma municipal nem ART/RRT. Qualidade 100% não existe neste teste: "
    "o percentual abaixo é só a fração de checagens do estudo que passaram."
)

# PLA típico (ordem de grandeza, não ficha técnica).
_PLA_DENSITY = 1.24e-3  # g / mm³
_PLA_YIELD_MPA = 35.0
_PRINT_BED = (220.0, 220.0, 250.0)  # mm, mesa FDM comum
_MIN_WALL_MM = 1.2

# Heurísticas residenciais (estudo, não NBR aplicada).
_MIN_ROOM_M2 = {
    "banheiro": 2.0,
    "wc": 2.0,
    "lavabo": 1.5,
    "cozinha": 4.0,
    "quarto": 9.0,
    "sala": 12.0,
    "estar": 12.0,
}


@dataclass
class Check:
    name: str
    passed: bool | None  # None = não deu para verificar
    detail: str


@dataclass
class Report:
    domain: str
    verdict: str
    checks: list[Check] = field(default_factory=list)
    numbers: dict[str, Any] = field(default_factory=dict)

    @property
    def scored(self) -> list[Check]:
        return [item for item in self.checks if item.passed is not None]

    @property
    def score_pct(self) -> float | None:
        scored = self.scored
        if not scored:
            return None
        return 100.0 * sum(1 for item in scored if item.passed) / len(scored)

    def add(self, name: str, passed: bool | None, detail: str) -> None:
        self.checks.append(Check(name, passed, detail))

    def decide(self) -> None:
        fails = [item for item in self.checks if item.passed is False]
        gaps = [item for item in self.checks if item.passed is None]
        if fails:
            self.verdict = "inviavel_no_estudo"
        elif gaps:
            self.verdict = "viavel_com_ressalvas"
        else:
            self.verdict = "viavel_no_estudo"


def _read_stl(path: Path) -> list[tuple[tuple[float, float, float], ...]]:
    data = path.read_bytes()
    if len(data) < 84:
        raise ToolError(f"STL inválido: {path}")
    count = struct.unpack_from("<I", data, 80)[0]
    triangles = []
    for index in range(count):
        values = struct.unpack_from("<12f", data, 84 + 50 * index)
        triangles.append((values[3:6], values[6:9], values[9:12]))
    return triangles


def mesh_metrics(triangles: list) -> dict[str, Any]:
    edges: dict[tuple, int] = {}
    volume = 0.0
    xs, ys, zs = [], [], []
    for a, b, c in triangles:
        for edge in ((a, b), (b, c), (c, a)):
            edges[edge] = edges.get(edge, 0) + 1
        volume += (
            a[0] * (b[1] * c[2] - b[2] * c[1])
            - a[1] * (b[0] * c[2] - b[2] * c[0])
            + a[2] * (b[0] * c[1] - b[1] * c[0])
        ) / 6
        for point in (a, b, c):
            xs.append(point[0])
            ys.append(point[1])
            zs.append(point[2])
    open_edges = 0
    for (a, b), count in edges.items():
        if count != 1 or edges.get((b, a)) != 1:
            open_edges += 1
    return {
        "triangles": len(triangles),
        "volume_mm3": abs(volume),
        "closed": open_edges == 0 and bool(triangles),
        "open_edges": open_edges,
        "bbox_mm": (
            round(max(xs) - min(xs), 3) if xs else 0.0,
            round(max(ys) - min(ys), 3) if ys else 0.0,
            round(max(zs) - min(zs), 3) if zs else 0.0,
        ),
    }


def _rooms_overlap(a: dict, b: dict, gap: float = 0.001) -> bool:
    return not (
        a["x"] + a["width"] <= b["x"] + gap
        or b["x"] + b["width"] <= a["x"] + gap
        or a["y"] + a["depth"] <= b["y"] + gap
        or b["y"] + b["depth"] <= a["y"] + gap
    )


def _min_area_for(name: str) -> float | None:
    folded = str(name or "").lower()
    for key, minimum in _MIN_ROOM_M2.items():
        if key in folded:
            return minimum
    return None


def _hardware(args: dict[str, Any], directory: Path) -> Report:
    report = Report(domain="hardware", verdict="")
    stl = directory / "modelo.stl"
    width = float(args.get("width_mm") or 0)
    depth = float(args.get("depth_mm") or 0)
    height = float(args.get("height_mm") or 0)
    wall = float(args.get("thickness_mm") or 0)
    if stl.is_file():
        metrics = mesh_metrics(_read_stl(stl))
        report.numbers.update(metrics)
        report.add(
            "malha_fechada",
            metrics["closed"],
            f"{metrics['triangles']} triângulos, {metrics['open_edges']} arestas abertas, "
            f"volume {metrics['volume_mm3']:.0f} mm³",
        )
        bbox = metrics["bbox_mm"]
        width, depth, height = width or bbox[0], depth or bbox[1], height or bbox[2]
        mass = metrics["volume_mm3"] * _PLA_DENSITY
        report.numbers["mass_g_pla"] = round(mass, 2)
        report.add("massa_estimada_pla", True, f"~{mass:.1f} g se for PLA (1,24 g/cm³, ordem de grandeza)")
    elif width and depth and height:
        report.add("malha_fechada", None, "sem STL ainda; checagem só pelas medidas informadas")
    else:
        report.add("malha_fechada", None, "sem modelo 3D (gere um STL com openscad_model)")

    if width and depth and height:
        bed = _PRINT_BED
        fits = width <= bed[0] and depth <= bed[1] and height <= bed[2]
        report.add(
            "cabe_na_mesa_fdm",
            fits,
            f"peça {width:.1f}×{depth:.1f}×{height:.1f} mm; mesa típica {bed[0]:.0f}×{bed[1]:.0f}×{bed[2]:.0f} mm",
        )
        if wall:
            report.add(
                "parede_minima_fdm",
                wall >= _MIN_WALL_MM,
                f"parede {wall:.2f} mm (mínimo de estudo para FDM: {_MIN_WALL_MM} mm)",
            )
        else:
            report.add("parede_minima_fdm", None, "espessura de parede não informada")

        load = args.get("load_n")
        if load not in (None, "") and wall and width:
            force = float(load)
            # Viga em balanço aproximada: seção retangular largura × parede, braço = profundidade.
            moment = force * (depth / 1000.0)  # N·m
            i = (width / 1000.0) * (wall / 1000.0) ** 3 / 12.0
            c = (wall / 1000.0) / 2.0
            sigma = (moment * c / i) / 1e6 if i else math.inf  # MPa
            ok = sigma < _PLA_YIELD_MPA / 4  # fator de segurança 4, estudo
            report.numbers["sigma_mpa"] = round(sigma, 2)
            report.add(
                "tensao_aproximada_suporte",
                ok,
                f"σ ≈ {sigma:.1f} MPa com {force:.1f} N no braço {depth:.0f} mm "
                f"(PLA típico ~{_PLA_YIELD_MPA:.0f} MPa, FS 4 no estudo). Não é ensaio de fadiga.",
            )
        elif str(args.get("template") or "").lower() == "bracket":
            report.add(
                "tensao_aproximada_suporte",
                None,
                "suporte em L: informe load_n (newtons) para o ensaio de esforço",
            )
    report.decide()
    return report


def _spaces(args: dict[str, Any], directory: Path, domain: str) -> Report:
    report = Report(domain=domain, verdict="")
    meta = directory / "planta.json"
    planta = None
    if meta.is_file():
        planta = json.loads(meta.read_text(encoding="utf-8"))
    width = float(args.get("width_m") or (planta or {}).get("width_m") or 0)
    depth = float(args.get("depth_m") or (planta or {}).get("depth_m") or 0)
    wall = float(args.get("wall_m") or (planta or {}).get("wall_m") or 0.15)
    ceiling = float(args.get("ceiling_m") or (planta or {}).get("ceiling_m") or 2.8)
    rooms = args.get("rooms") or (planta or {}).get("rooms") or []

    house = directory / "casa.stl"
    if house.is_file():
        metrics = mesh_metrics(_read_stl(house))
        report.numbers.update({f"3d_{key}": value for key, value in metrics.items()})
        report.add(
            "volume_3d_fechado",
            metrics["closed"],
            f"casa.stl: {metrics['triangles']} triângulos, malha "
            f"{'fechada' if metrics['closed'] else 'aberta'}",
        )
    else:
        report.add("volume_3d_fechado", None, "ainda não há casa.stl; gere a planta para extrudar o 3D")

    if width and depth:
        area = width * depth
        report.numbers.update(width_m=width, depth_m=depth, area_m2=round(area, 2), ceiling_m=ceiling)
        report.add(
            "envelope_minimo",
            width >= 3 and depth >= 3,
            f"lote/planta {width:.2f}×{depth:.2f} m ({area:.1f} m²)",
        )
        report.add(
            "pe_direito",
            2.4 <= ceiling <= 4.5,
            f"pé-direito {ceiling:.2f} m (faixa de estudo residencial: 2,40 a 4,50 m)",
        )
        span = min(width, depth)
        slab_mm = max(80.0, span * 1000 / 30)
        report.numbers["vao_m"] = span
        report.numbers["laje_sugerida_mm"] = round(slab_mm, 0)
        report.add(
            "vao_laje_macica",
            span <= 7.0,
            f"menor vão {span:.2f} m → laje maciça de estudo ~{slab_mm:.0f} mm (L/30, mínimo 8 cm). "
            f"{'Vão grande: precisa de viga/pré-laje, não de laje maciça simples.' if span > 7 else 'Ordem de grandeza apenas.'}",
        )
    else:
        report.add("envelope_minimo", None, "sem largura/profundidade")

    if rooms:
        overlapping = []
        for i, left in enumerate(rooms):
            for right in rooms[i + 1 :]:
                if _rooms_overlap(left, right):
                    overlapping.append(f"{left['name']} ∩ {right['name']}")
        report.add(
            "ambientes_sem_sobrepor",
            not overlapping,
            "ok" if not overlapping else "sobreposição: " + ", ".join(overlapping),
        )
        small = []
        for room in rooms:
            area = float(room["width"]) * float(room["depth"])
            minimum = _min_area_for(str(room.get("name", "")))
            if minimum and area + 1e-6 < minimum:
                small.append(f"{room['name']} {area:.1f} m² < {minimum:.1f} m²")
        report.add(
            "areas_minimas_estudo",
            not small,
            "ok" if not small else "; ".join(small) + " (heurística residencial, não é NBR aplicada)",
        )
        if domain == "arquitetura":
            doors = [room for room in rooms if float(room["width"]) >= 0.8 or float(room["depth"]) >= 0.8]
            report.add(
                "circulacao_minima_estudo",
                True if rooms else None,
                "largura de porta/corredor não está no DXF; NBR 9050 pede 0,80 m em porta e "
                "0,90–1,20 m em circulação. Marque no projeto executivo. "
                f"{len(doors)} ambientes têm pelo menos um lado ≥ 0,80 m.",
            )
    else:
        report.add("ambientes_sem_sobrepor", None, "sem lista de ambientes")

    if wall:
        report.add(
            "alvenaria_estudo",
            0.09 <= wall <= 0.30,
            f"parede {wall:.2f} m (estudo: 9 a 30 cm). Sem verificação de vento, sismo ou fundação.",
        )

    report.add(
        "solo_vento_incendio",
        None,
        "solo, vento, incêndio, instalações e legislação municipal não entram neste ensaio",
    )
    report.decide()
    return report


def _render(report: Report) -> str:
    labels = {
        "viavel_no_estudo": "viável no estudo preliminar",
        "viavel_com_ressalvas": "viável com ressalvas (faltam dados)",
        "inviavel_no_estudo": "inviável com os dados atuais",
    }
    score = report.score_pct
    score_line = (
        f"checagens do estudo: {score:.0f}% passaram "
        f"({sum(1 for item in report.scored if item.passed)}/{len(report.scored)})"
        if score is not None
        else "nenhuma checagem quantitativa rodou"
    )
    lines = [
        f"domínio: {report.domain}",
        f"veredito: {labels[report.verdict]}",
        score_line,
        "NÃO é qualidade 100% do projeto real — só o quanto o ensaio preliminar fechou.",
        "",
    ]
    for item in report.checks:
        mark = {True: "ok", False: "falhou", None: "sem dado"}[item.passed]
        lines.append(f"- [{mark}] {item.name}: {item.detail}")
    lines += ["", DISCLAIMER]
    return "\n".join(lines)


def _save(directory: Path, report: Report, text: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    payload = {
        "domain": report.domain,
        "verdict": report.verdict,
        "score_pct": report.score_pct,
        "quality_100": False,
        "certified": False,
        "numbers": report.numbers,
        "checks": [{"name": item.name, "passed": item.passed, "detail": item.detail} for item in report.checks],
        "disclaimer": DISCLAIMER,
    }
    (directory / "simulacao.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (directory / "simulacao.md").write_text("# Ensaio preliminar\n\n" + text + "\n", encoding="utf-8")


def simulate_project(args: dict[str, Any], ctx: ToolContext) -> str:
    name = str(args.get("name") or args.get("title") or "projeto").strip()
    kind = str(args.get("kind") or "arquitetura").strip().lower()
    directory = ctx.config.data_dir / "projetos" / name
    if kind in {"hardware", "mecanico", "mecânica", "mecanica", "produto", "3d"}:
        report = _hardware(args, directory)
    elif kind in {"civil", "estrutural", "engenharia"}:
        report = _spaces(args, directory, "civil")
    else:
        report = _spaces(args, directory, "arquitetura")
    text = _render(report)
    _save(directory, report, text)
    return f"ensaio gravado em {directory / 'simulacao.md'}\n{text}"


def build_simulation_tools() -> list[Tool]:
    return [
        Tool(
            "simulate_project",
            "Ensaio preliminar 3D de viabilidade (hardware, civil ou arquitetura): malha, "
            "impressão, vãos, áreas e esforço aproximado. Nunca afirma qualidade 100% nem substitui ART.",
            _schema(
                {
                    "name": _str("nome da pasta em data/projetos"),
                    "kind": {
                        "type": "string",
                        "enum": ["hardware", "civil", "arquitetura"],
                        "default": "arquitetura",
                    },
                    "width_m": {"type": "number"},
                    "depth_m": {"type": "number"},
                    "ceiling_m": {"type": "number"},
                    "wall_m": {"type": "number"},
                    "width_mm": {"type": "number"},
                    "depth_mm": {"type": "number"},
                    "height_mm": {"type": "number"},
                    "thickness_mm": {"type": "number"},
                    "load_n": {"type": "number", "description": "carga em newtons no ensaio de suporte"},
                },
                ["name"],
            ),
            simulate_project,
            group="engenharia",
        )
    ]
