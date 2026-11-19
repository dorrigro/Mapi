"""Gera o ícone do Infinite: um ∞ de neon (ciano → violeta) num núcleo escuro.

Saídas: installer/infinite.ico (16–256 px, para o .exe e a janela),
installer/infinite.png (1024 px) e web/icon.svg (app do celular e relógio).
Desenha em alta resolução e reduz: nos tamanhos pequenos usa uma versão
simplificada, sem grade nem anel, para o símbolo continuar legível.
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(__file__).resolve().parent / "infinite.ico"
PNG = Path(__file__).resolve().parent / "infinite.png"
SVG = ROOT / "web" / "icon.svg"
LOGO = ROOT / "src" / "mapi" / "desktop_app" / "styles" / "logo.png"
SIZES = (16, 24, 32, 48, 64, 128, 256)
BIG = 1024

CYAN = (62, 232, 255)
VIOLET = (139, 92, 246)
MAGENTA = (232, 121, 249)
BG_TOP = (14, 20, 40)
BG_BOTTOM = (3, 5, 12)


def _mix(a, b, t: float):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _lemniscate(size: int, scale: float, steps: int = 720) -> list[tuple[float, float]]:
    """Lemniscata de Bernoulli centrada no quadro."""
    cx = cy = size / 2
    a = size * scale
    points = []
    for i in range(steps + 1):
        t = 2 * math.pi * i / steps
        d = 1 + math.sin(t) ** 2
        points.append((cx + a * math.cos(t) / d, cy + a * math.sin(t) * math.cos(t) / d))
    return points


def _gradient(size: int) -> Image.Image:
    """Degradê horizontal ciano → violeta → magenta para pintar o traço."""
    row = Image.new("RGB", (size, 1))
    for x in range(size):
        t = x / (size - 1)
        color = _mix(CYAN, VIOLET, t / 0.7) if t < 0.7 else _mix(VIOLET, MAGENTA, (t - 0.7) / 0.3)
        row.putpixel((x, 0), color)
    return row.resize((size, size))


def _background(size: int, detailed: bool) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    fill = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(fill)
    for y in range(size):
        draw.line((0, y, size, y), fill=(*_mix(BG_TOP, BG_BOTTOM, y / size), 255))
    if detailed:
        # brilho no centro, como um núcleo de energia
        glow = Image.new("L", (size, size), 0)
        ImageDraw.Draw(glow).ellipse((size * 0.18, size * 0.22, size * 0.82, size * 0.78), fill=90)
        glow = glow.filter(ImageFilter.GaussianBlur(size * 0.12))
        tint = Image.new("RGBA", (size, size), (*VIOLET, 255))
        fill = Image.composite(tint, fill, glow.point(lambda v: v // 2))
        # grade fina de holograma, mais visível no centro e sumindo nas bordas
        lines = Image.new("L", (size, size), 0)
        draw_lines = ImageDraw.Draw(lines)
        step = size // 16
        for i in range(step, size, step):
            draw_lines.line((i, 0, i, size), fill=255, width=max(1, size // 512))
            draw_lines.line((0, i, size, i), fill=255, width=max(1, size // 512))
        fade = Image.new("L", (size, size), 0)
        ImageDraw.Draw(fade).ellipse((size * 0.05, size * 0.05, size * 0.95, size * 0.95), fill=46)
        fade = fade.filter(ImageFilter.GaussianBlur(size * 0.15))
        grid = Image.new("RGBA", (size, size), (*CYAN, 255))
        grid.putalpha(ImageChops.multiply(lines, fade))
        fill = Image.alpha_composite(fill, grid)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=int(size * 0.23), fill=255)
    img.paste(fill, (0, 0), mask)
    if detailed:
        border = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        ImageDraw.Draw(border).rounded_rectangle(
            (size * 0.008, size * 0.008, size * 0.992, size * 0.992), radius=int(size * 0.225),
            outline=(62, 232, 255, 70), width=max(2, size // 200),
        )
        img = Image.alpha_composite(img, border)
    return img


def _stroke_mask(size: int, width: float, scale: float) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    points = _lemniscate(size, scale)
    draw.line(points, fill=255, width=int(width), joint="curve")
    r = width / 2
    for x, y in points[:: max(1, len(points) // 180)]:
        draw.ellipse((x - r, y - r, x + r, y + r), fill=255)
    return mask


def render(size: int = BIG, detailed: bool = True) -> Image.Image:
    img = _background(size, detailed)
    scale = 0.36
    width = size * (0.085 if detailed else 0.12)
    stroke = _stroke_mask(size, width, scale)
    paint = _gradient(size).convert("RGBA")

    if detailed:
        # anel orbital inclinado atrás do símbolo
        ring = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        ImageDraw.Draw(ring).ellipse(
            (size * 0.1, size * 0.36, size * 0.9, size * 0.64), outline=(62, 232, 255, 60), width=max(2, size // 170)
        )
        ring = ring.rotate(-14, resample=Image.BICUBIC)
        img = Image.alpha_composite(img, ring)
        # halo de neon: o mesmo traço, largo e desfocado
        for blur, strength in ((size * 0.06, 150), (size * 0.022, 210)):
            halo = stroke.filter(ImageFilter.GaussianBlur(blur)).point(lambda v, s=strength: min(255, v * s // 120))
            layer = paint.copy()
            layer.putalpha(halo)
            img = Image.alpha_composite(img, layer)

    body = paint.copy()
    body.putalpha(stroke)
    img = Image.alpha_composite(img, body)

    if detailed:
        # filete branco no meio do traço: o "filamento" aceso
        core = _stroke_mask(size, width * 0.28, scale).filter(ImageFilter.GaussianBlur(size * 0.004))
        white = Image.new("RGBA", (size, size), (235, 252, 255, 0))
        white.putalpha(core.point(lambda v: v * 200 // 255))
        img = Image.alpha_composite(img, white)
        # ponto de luz no cruzamento
        spark = Image.new("L", (size, size), 0)
        c = size / 2
        ImageDraw.Draw(spark).ellipse((c - size * 0.03, c - size * 0.03, c + size * 0.03, c + size * 0.03), fill=255)
        spark = spark.filter(ImageFilter.GaussianBlur(size * 0.018))
        flash = Image.new("RGBA", (size, size), (255, 255, 255, 0))
        flash.putalpha(spark)
        img = Image.alpha_composite(img, flash)

    # recorta tudo no quadrado arredondado
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=int(size * 0.23), fill=255)
    img.putalpha(ImageChops.multiply(img.getchannel("A"), mask))
    return img


def _sized(size: int, big: Image.Image, simple: Image.Image) -> Image.Image:
    source = big if size >= 48 else simple
    return source.resize((size, size), Image.LANCZOS)


SVG_TEXT = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#0e1428"/><stop offset="1" stop-color="#03050c"/>
    </linearGradient>
    <linearGradient id="neon" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0" stop-color="#3ee8ff"/><stop offset=".7" stop-color="#8b5cf6"/><stop offset="1" stop-color="#e879f9"/>
    </linearGradient>
    <radialGradient id="core" cx=".5" cy=".5" r=".4">
      <stop offset="0" stop-color="#8b5cf6" stop-opacity=".35"/><stop offset="1" stop-color="#8b5cf6" stop-opacity="0"/>
    </radialGradient>
    <filter id="glow" x="-30%" y="-30%" width="160%" height="160%">
      <feGaussianBlur stdDeviation="14" result="b"/>
      <feMerge><feMergeNode in="b"/><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
    </filter>
  </defs>
  <rect width="512" height="512" rx="118" fill="url(#bg)"/>
  <rect width="512" height="512" rx="118" fill="url(#core)"/>
  <ellipse cx="256" cy="256" rx="205" ry="72" fill="none" stroke="#3ee8ff" stroke-opacity=".25" stroke-width="3"
           transform="rotate(-14 256 256)"/>
  <path d="{path}" fill="none" stroke="url(#neon)" stroke-width="44" stroke-linecap="round"
        stroke-linejoin="round" filter="url(#glow)"/>
  <path d="{path}" fill="none" stroke="#ebfcff" stroke-opacity=".75" stroke-width="11" stroke-linecap="round"/>
  <rect x="4" y="4" width="504" height="504" rx="115" fill="none" stroke="#3ee8ff" stroke-opacity=".3" stroke-width="4"/>
</svg>
"""


def svg() -> str:
    points = _lemniscate(512, 0.36, steps=96)
    path = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in points) + " Z"
    return SVG_TEXT.replace("{path}", path)


def main() -> None:
    big = render(BIG, detailed=True)
    simple = render(256, detailed=False)
    big.save(PNG)
    images = [_sized(size, big, simple) for size in SIZES]
    images[-1].save(OUT, format="ICO", sizes=[(size, size) for size in SIZES], append_images=images[:-1])
    SVG.write_text(svg(), encoding="utf-8")
    big.resize((128, 128), Image.LANCZOS).save(LOGO)  # topo da barra lateral do painel
    print(OUT)
    print(PNG)
    print(SVG)


if __name__ == "__main__":
    main()
