"""Projetos de arquitetura, engenharia e modelos 3D.

O objetivo é gerar **rascunhos técnicos editáveis** e um ensaio preliminar 3D,
não substituir um profissional habilitado. A planta sai em DXF, o volume em STL
calculado aqui mesmo, e a simulação (`simulate_project`) diz se o estudo é
viável — nunca qualidade 100%. Tudo fica em `data/projetos/<slug>/`.
"""

from __future__ import annotations

import csv
import json
import math
import os
import re
import struct
from pathlib import Path
from typing import Any

from .tools import ToolContext, ToolError, Tool, _int, _schema, _str


def _slug(text: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9À-ÿ _-]+", "", str(text or "")).strip()
    return (clean or "projeto").replace(" ", "-")[:60]


def _project_dir(ctx: ToolContext, name: str) -> Path:
    path = ctx.config.data_dir / "projetos" / _slug(name)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _num(value: Any, field: str, minimum: float = 0.0, maximum: float = 10_000) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ToolError(f"{field} precisa ser numérico") from None
    if not math.isfinite(number) or number < minimum or number > maximum:
        raise ToolError(f"{field} fora da faixa ({minimum} a {maximum})")
    return number


# ------------------------------------------------------------------- DXF


class _Dxf:
    """Escritor DXF R12 mínimo, sem dependências. Entidades LINE e TEXT."""

    def __init__(self) -> None:
        self.lines: list[str] = []

    def _pair(self, code: int, value: Any) -> None:
        self.lines.extend([str(code), str(value)])

    def line(self, x1: float, y1: float, x2: float, y2: float, layer: str = "PAREDES") -> None:
        self._pair(0, "LINE")
        self._pair(8, layer)
        self._pair(10, f"{x1:.4f}")
        self._pair(20, f"{y1:.4f}")
        self._pair(11, f"{x2:.4f}")
        self._pair(21, f"{y2:.4f}")

    def rect(self, x: float, y: float, width: float, height: float, layer: str = "PAREDES") -> None:
        self.line(x, y, x + width, y, layer)
        self.line(x + width, y, x + width, y + height, layer)
        self.line(x + width, y + height, x, y + height, layer)
        self.line(x, y + height, x, y, layer)

    def text(self, x: float, y: float, value: str, height: float = 0.22, layer: str = "TEXTOS") -> None:
        self._pair(0, "TEXT")
        self._pair(8, layer)
        self._pair(10, f"{x:.4f}")
        self._pair(20, f"{y:.4f}")
        self._pair(40, f"{height:.3f}")
        self._pair(1, value.replace("\n", " ")[:120])

    def render(self) -> str:
        out = ["0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1009", "0", "ENDSEC"]
        out += [
            "0", "SECTION", "2", "TABLES",
            "0", "TABLE", "2", "LAYER", "70", "3",
            "0", "LAYER", "2", "PAREDES", "70", "0", "62", "7", "6", "CONTINUOUS",
            "0", "LAYER", "2", "TEXTOS", "70", "0", "62", "3", "6", "CONTINUOUS",
            "0", "LAYER", "2", "COTAS", "70", "0", "62", "1", "6", "CONTINUOUS",
            "0", "ENDTAB", "0", "ENDSEC",
            "0", "SECTION", "2", "ENTITIES",
        ]
        out += self.lines
        out += ["0", "ENDSEC", "0", "EOF"]
        return "\n".join(out) + "\n"


def _rooms_from_args(args: dict[str, Any], width: float, depth: float) -> list[dict[str, Any]]:
    raw = args.get("rooms")
    rooms: list[dict[str, Any]] = []
    if isinstance(raw, str) and raw.strip():
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            raise ToolError("rooms precisa ser uma lista JSON de ambientes") from None
    if isinstance(raw, list) and raw:
        for item in raw[:30]:
            if not isinstance(item, dict):
                raise ToolError("cada ambiente precisa ser um objeto com nome, largura, profundidade")
            name = str(item.get("name") or item.get("nome") or "ambiente")[:40]
            w = _num(item.get("width") or item.get("largura"), f"largura de {name}", 0.5, 100)
            d = _num(item.get("depth") or item.get("profundidade"), f"profundidade de {name}", 0.5, 100)
            x = _num(item.get("x", 0), f"x de {name}", -100, 100)
            y = _num(item.get("y", 0), f"y de {name}", -100, 100)
            rooms.append({"name": name, "width": w, "depth": d, "x": x, "y": y})
        return rooms
    # Sem ambientes: divide o retângulo em quatro zonas previsíveis.
    gap = 0.15
    half_w = (width - gap) / 2
    half_d = (depth - gap) / 2
    return [
        {"name": "Sala", "width": half_w, "depth": half_d, "x": 0, "y": half_d + gap},
        {"name": "Cozinha", "width": half_w, "depth": half_d, "x": half_w + gap, "y": half_d + gap},
        {"name": "Quarto", "width": half_w, "depth": half_d, "x": 0, "y": 0},
        {"name": "Banheiro", "width": half_w, "depth": half_d, "x": half_w + gap, "y": 0},
    ]


def _write_floorplan(ctx: ToolContext, args: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
    name = str(args.get("name") or "planta").strip()
    width = _num(args.get("width_m"), "largura", 2, 100)
    depth = _num(args.get("depth_m"), "profundidade", 2, 100)
    wall = _num(args.get("wall_m", 0.15), "espessura da parede", 0.05, 0.5)
    rooms = _rooms_from_args(args, width, depth)
    for room in rooms:
        if room["x"] < 0 or room["y"] < 0:
            raise ToolError(f"o ambiente {room['name']} tem coordenada negativa")
        if room["x"] + room["width"] > width + 0.001 or room["y"] + room["depth"] > depth + 0.001:
            raise ToolError(f"o ambiente {room['name']} ultrapassa os limites da planta")

    dxf = _Dxf()
    dxf.rect(0, 0, width, depth)
    dxf.rect(wall, wall, width - 2 * wall, depth - 2 * wall)
    for room in rooms:
        dxf.rect(room["x"], room["y"], room["width"], room["depth"], "PAREDES")
        dxf.text(
            room["x"] + 0.2,
            room["y"] + room["depth"] / 2,
            f"{room['name']} {room['width'] * room['depth']:.1f} m2",
        )
    # Cota geral simples.
    dxf.line(0, -0.6, width, -0.6, "COTAS")
    dxf.text(width / 2 - 0.5, -0.95, f"{width:.2f} m", 0.18, "COTAS")
    dxf.line(-0.6, 0, -0.6, depth, "COTAS")
    dxf.text(-1.35, depth / 2, f"{depth:.2f} m", 0.18, "COTAS")

    directory = _project_dir(ctx, name)
    path = directory / "planta.dxf"
    path.write_text(dxf.render(), encoding="utf-8")
    area = width * depth
    report = {
        "name": name,
        "width_m": width,
        "depth_m": depth,
        "wall_m": wall,
        "area_m2": round(area, 2),
        "perimeter_m": round(2 * (width + depth), 2),
        "ceiling_m": round(_num(args.get("ceiling_m", 2.8), "pé-direito", 2, 6), 2),
        "rooms": rooms,
        "dxf": str(path),
    }
    (directory / "planta.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return path, report


def cad_floorplan(args: dict[str, Any], ctx: ToolContext) -> str:
    path, report = _write_floorplan(ctx, args)
    stl = _write_building(path.parent, report)
    (path.parent / "planta.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    rooms = "\n".join(
        f"- {room['name']}: {room['width']:.2f} x {room['depth']:.2f} m "
        f"({room['width'] * room['depth']:.1f} m²)"
        for room in report["rooms"]
    )
    return (
        f"planta gerada: {path}\n"
        f"3D da casa: {stl} ({report['triangles']} triângulos, em mm)\n"
        f"área total: {report['area_m2']} m² · perímetro: {report['perimeter_m']} m · "
        f"pé-direito: {report['ceiling_m']} m\n"
        f"{rooms}\n\n"
        "Este é um estudo preliminar. Medidas, estrutura, acessibilidade, "
        "instalações e legislação local exigem validação de arquiteto/engenheiro habilitado. "
        "Para o ensaio de viabilidade, use `simulate_project` — ele não afirma qualidade 100%."
    )


# ----------------------------------------------------------------- OpenSCAD


def _scad(template: str, w: float, d: float, h: float, t: float) -> str:
    template = template.lower()
    if template == "box":
        return f"// caixa paramétrica\ncube([{w}, {d}, {h}], center=true);\n"
    if template == "enclosure":
        inner_w = max(1.0, w - 2 * t)
        inner_d = max(1.0, d - 2 * t)
        inner_h = max(1.0, h - t)
        return (
            "// caixa com paredes e tampa aberta\n"
            "difference() {\n"
            f"  cube([{w}, {d}, {h}], center=true);\n"
            f"  translate([0, 0, {t / 2:.3f}])\n"
            f"    cube([{inner_w}, {inner_d}, {inner_h}], center=true);\n"
            "}\n"
        )
    if template == "bracket":
        return (
            "// suporte em L\n"
            "union() {\n"
            f"  cube([{w}, {t}, {h}], center=true);\n"
            f"  translate([0, -{d / 2:.3f}, 0])\n"
            f"    cube([{w}, {d}, {t}], center=true);\n"
            "}\n"
        )
    if template == "cylinder":
        return f"// cilindro\ncylinder(h={h}, d={w}, center=true, $fn=96);\n"
    raise ToolError("template inválido: use box, enclosure, bracket, cylinder ou code")


# ---------------------------------------------------------------- STL

Vertex = tuple[float, float, float]
Triangle = tuple[Vertex, Vertex, Vertex]
Box = tuple[float, float, float, float, float, float]  # x0, x1, y0, y1, z0, z1

# Cantos de cada face de uma célula, em ordem anti-horária vista de fora.
_FACES = {
    (1, 0, 0): ((1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1)),
    (-1, 0, 0): ((0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0)),
    (0, 1, 0): ((0, 1, 0), (0, 1, 1), (1, 1, 1), (1, 1, 0)),
    (0, -1, 0): ((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)),
    (0, 0, 1): ((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)),
    (0, 0, -1): ((0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0)),
}


def _box(cx: float, cy: float, cz: float, sx: float, sy: float, sz: float) -> Box:
    return (cx - sx / 2, cx + sx / 2, cy - sy / 2, cy + sy / 2, cz - sz / 2, cz + sz / 2)


def _orthogonal_mesh(ops: list[tuple[bool, Box]]) -> list[Triangle]:
    """Malha fechada de uniões (True) e subtrações (False) de caixas alinhadas aos eixos.

    Todas as caixas são cortadas na mesma grade; uma face é emitida só entre célula
    cheia e vazia, então vizinhos compartilham arestas exatas e não há furos.
    """
    xs = sorted({value for _, box in ops for value in box[0:2]})
    ys = sorted({value for _, box in ops for value in box[2:4]})
    zs = sorted({value for _, box in ops for value in box[4:6]})
    nx, ny, nz = len(xs) - 1, len(ys) - 1, len(zs) - 1
    filled: set[tuple[int, int, int]] = set()
    for i in range(nx):
        px = (xs[i] + xs[i + 1]) / 2
        for j in range(ny):
            py = (ys[j] + ys[j + 1]) / 2
            for k in range(nz):
                pz = (zs[k] + zs[k + 1]) / 2
                inside = False
                for add, (x0, x1, y0, y1, z0, z1) in ops:
                    if x0 < px < x1 and y0 < py < y1 and z0 < pz < z1:
                        inside = add
                if inside:
                    filled.add((i, j, k))
    triangles: list[Triangle] = []
    for i, j, k in filled:
        bounds = ((xs[i], xs[i + 1]), (ys[j], ys[j + 1]), (zs[k], zs[k + 1]))
        for (di, dj, dk), corners in _FACES.items():
            if (i + di, j + dj, k + dk) in filled:
                continue
            a, b, c, d = (
                (bounds[0][cx], bounds[1][cy], bounds[2][cz]) for cx, cy, cz in corners
            )
            triangles.append((a, b, c))
            triangles.append((a, c, d))
    return triangles


def _cylinder_mesh(diameter: float, height: float, segments: int = 96) -> list[Triangle]:
    radius = diameter / 2
    z0, z1 = -height / 2, height / 2
    ring = [
        (radius * math.cos(2 * math.pi * i / segments), radius * math.sin(2 * math.pi * i / segments))
        for i in range(segments)
    ]
    triangles: list[Triangle] = []
    for i in range(segments):
        (xa, ya), (xb, yb) = ring[i], ring[(i + 1) % segments]
        triangles.append(((xa, ya, z0), (xb, yb, z0), (xb, yb, z1)))
        triangles.append(((xa, ya, z0), (xb, yb, z1), (xa, ya, z1)))
        triangles.append(((0.0, 0.0, z1), (xa, ya, z1), (xb, yb, z1)))
        triangles.append(((0.0, 0.0, z0), (xb, yb, z0), (xa, ya, z0)))
    return triangles


def _template_mesh(template: str, w: float, d: float, h: float, t: float) -> list[Triangle]:
    """Mesma geometria de `_scad`, em milímetros."""
    if template == "box":
        return _orthogonal_mesh([(True, _box(0, 0, 0, w, d, h))])
    if template == "enclosure":
        inner = _box(0, 0, t / 2, max(1.0, w - 2 * t), max(1.0, d - 2 * t), max(1.0, h - t))
        return _orthogonal_mesh([(True, _box(0, 0, 0, w, d, h)), (False, inner)])
    if template == "bracket":
        return _orthogonal_mesh([(True, _box(0, 0, 0, w, t, h)), (True, _box(0, -d / 2, 0, w, d, t))])
    if template == "cylinder":
        return _cylinder_mesh(w, h)
    raise ToolError("template inválido: use box, enclosure, bracket, cylinder ou code")


def _building_mesh(width_m: float, depth_m: float, wall_m: float, ceiling_m: float) -> list[Triangle]:
    """Envelope da casa em milímetros: laje + quatro paredes, malha fechada."""
    scale = 1000.0
    width, depth, wall, height = width_m * scale, depth_m * scale, wall_m * scale, ceiling_m * scale
    ops = [
        (True, (0.0, width, 0.0, depth, 0.0, wall)),
        (True, (0.0, width, 0.0, wall, wall, height)),
        (True, (0.0, width, depth - wall, depth, wall, height)),
        (True, (0.0, wall, 0.0, depth, wall, height)),
        (True, (width - wall, width, 0.0, depth, wall, height)),
    ]
    return _orthogonal_mesh(ops)


def _write_building(directory: Path, report: dict[str, Any]) -> Path:
    stl = directory / "casa.stl"
    triangles = _building_mesh(
        report["width_m"], report["depth_m"], report["wall_m"], report.get("ceiling_m", 2.8)
    )
    _write_stl(stl, triangles, f"casa {report['width_m']}x{report['depth_m']}m")
    report["stl"] = str(stl)
    report["triangles"] = len(triangles)
    return stl


def _write_stl(path: Path, triangles: list[Triangle], name: str) -> None:
    """STL binário (mm). O cabeçalho não começa com 'solid' para não parecer ASCII."""
    header = f"Infinite {name}".encode("ascii", "replace")[:80].ljust(80, b" ")
    with path.open("wb") as handle:
        handle.write(header)
        handle.write(struct.pack("<I", len(triangles)))
        for a, b, c in triangles:
            ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
            vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            length = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            handle.write(struct.pack("<12fH", nx / length, ny / length, nz / length, *a, *b, *c, 0))


def openscad_model(args: dict[str, Any], ctx: ToolContext) -> str:
    name = str(args.get("name") or "modelo").strip()
    template = str(args.get("template") or "box").lower()
    code = str(args.get("code") or "").strip()
    width = _num(args.get("width_mm", 80), "largura", 1, 5000)
    depth = _num(args.get("depth_mm", 60), "profundidade", 1, 5000)
    height = _num(args.get("height_mm", 40), "altura", 1, 5000)
    thickness = _num(args.get("thickness_mm", 3), "espessura", 0.5, 100)
    custom = bool(code)
    if not custom:
        code = _scad(template, width, depth, height, thickness)
    directory = _project_dir(ctx, name)
    path = directory / "modelo.scad"
    path.write_text(
        "// Gerado pelo Infinite. Fonte paramétrica; o STL ao lado já está pronto.\n"
        f"// {width} x {depth} x {height} mm, parede {thickness} mm\n\n"
        + code
        + "\n",
        encoding="utf-8",
    )
    if custom:
        return (
            f"modelo 3D gerado: {path}\n"
            "Código próprio fica só no .scad: o STL é calculado pelo Infinite apenas para "
            "os templates box, enclosure, bracket e cylinder."
        )
    stl = directory / "modelo.stl"
    triangles = _template_mesh(template, width, depth, height, thickness)
    _write_stl(stl, triangles, f"{template} {width}x{depth}x{height}mm")
    return f"modelo 3D gerado: {path}\nSTL: {stl} ({len(triangles)} triângulos, em mm)"


# --------------------------------------------------------------- projeto


def engineering_project(args: dict[str, Any], ctx: ToolContext) -> str:
    title = str(args.get("title") or "projeto").strip()
    kind = str(args.get("kind") or "arquitetura").strip().lower()
    notes = str(args.get("notes") or "").strip()
    directory = _project_dir(ctx, title)
    lines = [
        f"# {title}",
        "",
        f"- tipo: **{kind}**",
        "- status: **estudo preliminar gerado pelo Infinite**",
        "- validação: obrigatória por profissional habilitado (ART/RRT) antes de executar",
        "",
        "## Escopo",
        notes or "Não informado. Descreva programa de necessidades, terreno e restrições.",
        "",
        "## Entregáveis",
        "- `planta.dxf` + `casa.stl` — planta e volume 3D (arquitetura/civil)",
        "- `modelo.scad` + `modelo.stl` — peça 3D (hardware/mecânico)",
        "- `simulacao.md` — ensaio preliminar de viabilidade (nunca qualidade 100%)",
        "- `memorial.md` — memória de cálculo e premissas",
        "- `checklist.md` — verificações antes de construir/fabricar",
        "",
        "## Premissas",
        "- Cargas, solo, vento, incêndio, acessibilidade e normas locais NÃO foram verificados.",
        "- Este arquivo é um ponto de partida; não é projeto executivo nem laudo.",
        "",
    ]
    created: list[str] = []

    if kind in {"arquitetura", "civil", "estrutural", "todos"} and args.get("width_m") and args.get("depth_m"):
        path, report = _write_floorplan(ctx, {**args, "name": title})
        stl = _write_building(path.parent, report)
        (path.parent / "planta.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        created.append(f"- planta: {path} ({report['area_m2']} m²)")
        created.append(f"- 3D: {stl}")
        (directory / "memorial.md").write_text(
            "# Memorial descritivo preliminar\n\n"
            f"Área do terreno/planta: {report['area_m2']} m²\n"
            f"Perímetro: {report['perimeter_m']} m\n"
            f"Pé-direito: {_num(args.get('ceiling_m', 2.8), 'pé-direito', 2, 6):.2f} m\n\n"
            "## Ambientes\n"
            + "\n".join(
                f"- {room['name']}: {room['width']:.2f} x {room['depth']:.2f} m "
                f"({room['width'] * room['depth']:.1f} m²)"
                for room in report["rooms"]
            )
            + "\n\n## Pendências de projeto\n"
            "- verificar recuos, taxa de ocupação e coeficiente de aproveitamento;\n"
            "- dimensionar fundações e estrutura com cargas reais;\n"
            "- instalações elétricas, hidráulicas, esgoto, drenagem e incêndio;\n"
            "- acessibilidade, ventilação, iluminação e desempenho térmico;\n"
            "- aprovações municipais e ART/RRT.\n",
            encoding="utf-8",
        )
        created.append(f"- memorial: {directory / 'memorial.md'}")

    if kind in {"mecanico", "mecânica", "mecanica", "hardware", "produto", "3d", "todos"}:
        scad_args = {
            "name": title,
            "template": args.get("template", "enclosure"),
            "width_mm": args.get("width_mm", 120),
            "depth_mm": args.get("depth_mm", 80),
            "height_mm": args.get("height_mm", 40),
            "thickness_mm": args.get("thickness_mm", 3),
        }
        openscad_model(scad_args, ctx)
        created.append(f"- modelo: {directory / 'modelo.scad'} e {directory / 'modelo.stl'}")

    (directory / "README.md").write_text("\n".join(lines + ["## Arquivos gerados", *created, ""]), encoding="utf-8")
    # Lista de materiais vazia, pronta para preencher.
    with (directory / "materiais.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["item", "descricao", "quantidade", "unidade", "observacao"])
    (directory / "checklist.md").write_text(
        "# Checklist antes de executar\n\n"
        "- [ ] medidas conferidas no local\n"
        "- [ ] solo/cargas verificados por engenheiro\n"
        "- [ ] normas e aprovações municipais\n"
        "- [ ] orçamento e fornecedores\n"
        "- [ ] segurança e EPI\n"
        "- [ ] ART/RRT emitida\n",
        encoding="utf-8",
    )
    from .simulation import simulate_project

    sim_kind = {
        "hardware": "hardware",
        "mecanico": "hardware",
        "mecânica": "hardware",
        "mecanica": "hardware",
        "produto": "hardware",
        "3d": "hardware",
        "civil": "civil",
        "estrutural": "civil",
        "engenharia": "civil",
    }.get(kind, "arquitetura")
    simulation = simulate_project({**args, "name": _slug(title), "kind": sim_kind}, ctx)
    created.append(f"- ensaio: {directory / 'simulacao.md'}")
    return (
        f"projeto criado em {directory}\n"
        + "\n".join(created)
        + f"\n- checklist: {directory / 'checklist.md'}\n"
        "Lembrete: rascunho técnico, não projeto executivo.\n\n"
        + simulation
    )


# --------------------------------------------------------------- registro


def _engineering_tools() -> list[Tool]:
    room_schema = {
        "type": "array",
        "description": "ambientes; se omitido, divide a planta em quatro zonas",
        "items": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "width": {"type": "number"},
                "depth": {"type": "number"},
                "x": {"type": "number"},
                "y": {"type": "number"},
            },
            "required": ["name", "width", "depth"],
        },
    }
    return [
        Tool(
            "cad_floorplan",
            "Gera planta baixa preliminar em DXF (paredes, ambientes, áreas e cotas), "
            "o volume 3D da casa (casa.stl) e um memorial JSON.",
            _schema(
                {
                    "name": _str("nome do projeto"),
                    "width_m": {"type": "number", "description": "largura total em metros"},
                    "depth_m": {"type": "number", "description": "profundidade total em metros"},
                    "wall_m": {"type": "number", "description": "espessura da parede", "default": 0.15},
                    "ceiling_m": {"type": "number", "description": "pé-direito em metros", "default": 2.8},
                    "rooms": room_schema,
                },
                ["name", "width_m", "depth_m"],
            ),
            cad_floorplan,
            group="engenharia",
        ),
        Tool(
            "openscad_model",
            "Gera modelo 3D paramétrico (.scad) e o STL pronto para impressão, calculado pelo próprio Infinite.",
            _schema(
                {
                    "name": _str("nome do modelo"),
                    "template": {
                        "type": "string",
                        "enum": ["box", "enclosure", "bracket", "cylinder", "code"],
                        "default": "box",
                    },
                    "width_mm": {"type": "number", "default": 80},
                    "depth_mm": {"type": "number", "default": 60},
                    "height_mm": {"type": "number", "default": 40},
                    "thickness_mm": {"type": "number", "default": 3},
                    "code": _str("código OpenSCAD próprio (opcional)"),
                },
                ["name"],
            ),
            openscad_model,
            group="engenharia",
        ),
        Tool(
            "engineering_project",
            "Cria um projeto preliminar completo (README, planta/peça 3D, ensaio de viabilidade, memorial, checklist e materiais). O ensaio nunca afirma qualidade 100%.",
            _schema(
                {
                    "title": _str("título do projeto"),
                    "kind": {
                        "type": "string",
                        "enum": [
                            "arquitetura", "civil", "estrutural", "hardware",
                            "mecanico", "produto", "3d", "todos",
                        ],
                        "default": "arquitetura",
                    },
                    "notes": _str("programa de necessidades, terreno, restrições"),
                    "width_m": {"type": "number"},
                    "depth_m": {"type": "number"},
                    "rooms": room_schema,
                    "template": {"type": "string", "default": "enclosure"},
                },
                ["title", "kind"],
            ),
            engineering_project,
            group="engenharia",
        ),
    ]


def build_engineering_tools() -> list[Tool]:
    from .simulation import build_simulation_tools

    return _engineering_tools() + build_simulation_tools()
