#!/usr/bin/env python3
"""
Izdela sintetične »stare razglednice« za preizkus pipeline-a, ko pravih slik še ni.
Niso za objavo – na vsaki piše TESTNA SLIKA.

    python3 tools/testne_slike.py projekti/primer-test/slike
"""
import math
import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps


def razglednica(seme, w, h, napis):
    rnd = random.Random(seme)
    img = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(img)
    for y in range(h):  # nebo
        d.line([(0, y), (w, y)], fill=int(215 - 60 * y / h))
    for sloj in range(3):  # hribi
        base = h * (0.45 + 0.08 * sloj)
        amp, faza, sirina = h * 0.06, rnd.random() * 6, rnd.uniform(1.5, 3.5)
        tocke = [(x, base - amp * math.sin(faza + sirina * x / w * math.pi) - amp * 0.4 * math.sin(7 * x / w))
                 for x in range(0, w + 10, 10)]
        d.polygon(tocke + [(w, h), (0, h)], fill=150 - 30 * sloj)
    tla = int(h * 0.72)
    d.rectangle([0, tla, w, h], fill=70)
    x = rnd.randint(-40, 20)
    while x < w:  # hiše
        hw, hh = rnd.randint(int(w * 0.05), int(w * 0.11)), rnd.randint(int(h * 0.08), int(h * 0.2))
        ton = rnd.randint(160, 230)
        d.rectangle([x, tla - hh, x + hw, tla], fill=ton)
        d.polygon([(x - 6, tla - hh), (x + hw / 2, tla - hh - hw * 0.45), (x + hw + 6, tla - hh)], fill=ton - 90)
        for ok in range(2):
            ox = x + hw * (0.2 + 0.45 * ok)
            d.rectangle([ox, tla - hh * 0.7, ox + hw * 0.18, tla - hh * 0.45], fill=50)
        x += hw + rnd.randint(4, 30)
    cx = rnd.randint(int(w * 0.3), int(w * 0.7))  # zvonik
    d.rectangle([cx, tla - h * 0.42, cx + w * 0.04, tla], fill=235)
    d.polygon([(cx - 6, tla - h * 0.42), (cx + w * 0.02, tla - h * 0.55), (cx + w * 0.04 + 6, tla - h * 0.42)],
              fill=110)
    img = img.filter(ImageFilter.GaussianBlur(1.2))
    try:
        f = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSerif-Italic.ttf", int(h * 0.045))
        f2 = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", int(h * 0.05))
    except OSError:
        f = f2 = ImageFont.load_default()
    d = ImageDraw.Draw(img)
    d.text((w * 0.04, h * 0.9), napis, font=f, fill=245)
    d.text((w * 0.62, h * 0.05), "TESTNA SLIKA", font=f2, fill=255)
    # papir: rob, madeži, zrno
    rgb = ImageOps.colorize(img, black="#1b1711", white="#efe6d4")
    rob = int(min(w, h) * 0.035)
    karta = Image.new("RGB", (w + 2 * rob, h + 2 * rob), "#e9e0cc")
    karta.paste(rgb, (rob, rob))
    zrno = Image.effect_noise(karta.size, 22).convert("RGB")
    return Image.blend(karta, zrno, 0.08)


def main():
    mapa = Path(sys.argv[1] if len(sys.argv) > 1 else "slike")
    mapa.mkdir(parents=True, exist_ok=True)
    specs = [(1, 1800, 1150, "Pozdrav iz trga"), (2, 1700, 1100, "Glavna ulica"),
             (3, 1100, 1650, "Cerkev sv. Jakoba"), (4, 1900, 1200, "Pogled na mesto"),
             (5, 1800, 1180, "Ob reki"), (6, 1750, 1150, "Sejem na trgu")]
    for seme, w, h, napis in specs:
        razglednica(seme, w, h, napis).save(mapa / f"{seme:02d}.jpg", quality=90)
    print(f"Testne slike v {mapa}")


if __name__ == "__main__":
    main()
