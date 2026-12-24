#!/usr/bin/env python3
"""Draw the app icons into icons/: a thick line with two stations (orange start, yellow finish) on deep blue.

icon-192/512: rounded square on transparent corners; maskable-512: full bleed, drawing inside the 80% safe zone;
apple-touch-icon: full square (iOS rounds it). Drawn at 4x and downsampled for clean edges.
"""
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "icons"
BLUE_TOP, BLUE_BOT = (20, 73, 184), (12, 58, 156)
WHITE, ORANGE, YELLOW, INK = (255, 255, 255), (244, 114, 48), (255, 209, 46), (15, 18, 22)


def drawing(n, scale):
    """The mark on a 34-unit grid, as in the page header; scale is the share of the square it spans."""
    grad = Image.linear_gradient("L").resize((n, n))
    im = Image.composite(Image.new("RGB", (n, n), BLUE_BOT), Image.new("RGB", (n, n), BLUE_TOP), grad)
    d = ImageDraw.Draw(im)
    s = n * scale / 34
    o = (n - 34 * s) / 2

    def P(x, y):
        return (o + x * s, o + y * s)

    pts, w = [(6, 25.5), (14.5, 17), (20, 17), (28, 8.5)], 6 * s
    for a, b in zip(pts, pts[1:]):
        d.line([P(*a), P(*b)], fill=WHITE, width=round(w))
    for x, y in pts[1:-1]:
        cx, cy = P(x, y)
        d.ellipse([cx - w / 2, cy - w / 2, cx + w / 2, cy + w / 2], fill=WHITE)
    for (x, y), ring, fill in ((pts[0], ORANGE, WHITE), (pts[-1], INK, YELLOW)):
        cx, cy = P(x, y)
        for r, c in ((6 * s, ring), (3.4 * s, fill)):
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=c)
    return im


def icon(size, scale, corner=0.0):
    n = size * 4
    im = drawing(n, scale).convert("RGBA")
    if corner:
        m = Image.new("L", (n, n), 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, n - 1, n - 1], radius=n * corner, fill=255)
        im.putalpha(m)
    return im.resize((size, size), Image.LANCZOS)


def main():
    OUT.mkdir(exist_ok=True)
    icon(192, 0.78, 0.22).save(OUT / "icon-192.png")
    icon(512, 0.78, 0.22).save(OUT / "icon-512.png")
    icon(512, 0.62).convert("RGB").save(OUT / "maskable-512.png")
    icon(180, 0.74).convert("RGB").save(OUT / "apple-touch-icon.png")
    print("wrote", ", ".join(p.name for p in sorted(OUT.glob("*.png"))))


if __name__ == "__main__":
    main()
