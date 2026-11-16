"""Gera installer/infinite.ico a partir das cores do ícone SVG do Infinite."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(__file__).resolve().parent / "infinite.ico"
SIZES = (16, 24, 32, 48, 64, 128, 256)


def _orb(size: int) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    radius = max(2, size // 5)
    draw.rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=(5, 8, 12, 255))
    cx = cy = size / 2
    ring = size * 0.38
    width = max(1, size // 32)
    draw.ellipse(
        (cx - ring, cy - ring, cx + ring, cy + ring),
        outline=(21, 64, 63, 255),
        width=width,
    )
    draw.arc(
        (cx - ring, cy - ring, cx + ring, cy + ring),
        start=-40,
        end=70,
        fill=(79, 209, 197, 255),
        width=width,
    )
    core = size * 0.22
    draw.ellipse(
        (cx - core, cy - core, cx + core, cy + core),
        fill=(79, 209, 197, 255),
    )
    highlight = size * 0.08
    draw.ellipse(
        (cx - core * 0.45, cy - core * 0.55, cx - core * 0.45 + highlight * 2, cy - core * 0.55 + highlight * 2),
        fill=(182, 255, 248, 180),
    )
    return img


def main() -> None:
    images = [_orb(size) for size in SIZES]
    images[-1].save(OUT, format="ICO", sizes=[(size, size) for size in SIZES])
    print(OUT)


if __name__ == "__main__":
    main()
