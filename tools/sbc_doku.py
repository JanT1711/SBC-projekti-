#!/usr/bin/env python3
"""
SBC mini dokumentarec – iz scenarija (YAML) in slik izdela video MP4.

Uporaba:
    python3 tools/sbc_doku.py projekti/<projekt>/scenarij.yaml
    python3 tools/sbc_doku.py projekti/<projekt>/scenarij.yaml --osnutek
    python3 tools/sbc_doku.py projekti/<projekt>/scenarij.yaml --format 9:16
    python3 tools/sbc_doku.py projekti/<projekt>/scenarij.yaml --samo-slicice

Rezultat gre v mapo izhod/ ob scenariju: <ime>_<format>.mp4, .srt in pregled
slicic (PNG) za hitro preverjanje. Vse možnosti scenarija so opisane v
projekti/_predloga/scenarij.yaml.
"""
import argparse
import json
import math
import multiprocessing as mp
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import yaml
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

try:
    import cairosvg
except ImportError:  # logotip potem ne bo izrisan, vse drugo deluje
    cairosvg = None

KOREN = Path(__file__).resolve().parent.parent
BRAND_DIR = KOREN / "brand"
FPS = 25
FORMATI = {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080), "4:5": (1080, 1350)}
BESED_NA_SEKUNDO = 2.3  # ocena hitrosti naracije, ko posnetka še ni


# ---------------------------------------------------------------- pomožno

def hex_rgb(h, a=255):
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a)


def ease(x):
    x = min(1.0, max(0.0, x))
    return 0.5 - 0.5 * math.cos(math.pi * x)


def trajanje_zvoka(pot):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(pot)],
        capture_output=True, text=True, check=True)
    return float(out.stdout.strip())


def napaka(msg):
    print(f"NAPAKA: {msg}", file=sys.stderr)
    sys.exit(1)


class Brand:
    def __init__(self):
        self.cfg = json.loads((BRAND_DIR / "brand.json").read_text(encoding="utf-8"))
        self.barve = self.cfg["barve"]
        self._pisave = {}
        self._logo = {}

    def barva(self, ime, a=255):
        return hex_rgb(self.barve[ime], a)

    @property
    def spekter(self):
        return [hex_rgb(c) for c in self.barve["spekter"]]

    def pisava(self, ime, velikost):
        kljuc = (ime, int(velikost))
        if kljuc not in self._pisave:
            self._pisave[kljuc] = ImageFont.truetype(str(BRAND_DIR / self.cfg["pisave"][ime]), int(velikost))
        return self._pisave[kljuc]

    def logo(self, ime, sirina):
        """Logotip kot RGBA slika podane širine (ime: crn, bel, ikona)."""
        kljuc = (ime, int(sirina))
        if kljuc not in self._logo:
            if cairosvg is None:
                print("OPOZORILO: manjka paket cairosvg (pip install cairosvg) – logotip ne bo izrisan.")
                self._logo[kljuc] = None
            else:
                import io
                png = cairosvg.svg2png(url=str(BRAND_DIR / self.cfg["logotip"][ime]), output_width=int(sirina))
                self._logo[kljuc] = Image.open(io.BytesIO(png)).convert("RGBA")
        return self._logo[kljuc]


# ---------------------------------------------------------------- besedilo in plasti

def prelomi(besedilo, pisava, max_sirina):
    vrstice = []
    for odstavek in str(besedilo).split("\n"):
        trenutna = ""
        besede = []
        for b in odstavek.split():  # enočrkovni predlogi (s, z, v, k, o, a, i) ostanejo z naslednjo besedo
            if besede and len(besede[-1]) == 1 and besede[-1].lower() in "szvkhoai":
                besede[-1] += " " + b
            else:
                besede.append(b)
        for beseda in besede:
            poskus = (trenutna + " " + beseda).strip()
            if pisava.getlength(poskus) <= max_sirina or not trenutna:
                trenutna = poskus
            else:
                vrstice.append(trenutna)
                trenutna = beseda
        vrstice.append(trenutna)
    return vrstice


def plast_besedila(vrstice, pisava, barva, poravnava="left", razmik=1.25, senca=0, okvir=None, odmik=0):
    asc, desc = pisava.getmetrics()
    vis_vrstice = int((asc + desc) * razmik)
    sirine = [pisava.getlength(v) for v in vrstice]
    w = int(max(sirine)) + 2
    h = vis_vrstice * (len(vrstice) - 1) + asc + desc
    m = odmik + senca * 3
    img = Image.new("RGBA", (w + 2 * m, h + 2 * m), (0, 0, 0, 0))

    def pozicije():
        for i, (v, sw) in enumerate(zip(vrstice, sirine)):
            x = m + {"left": 0, "center": (w - sw) / 2, "right": w - sw}[poravnava]
            yield v, x, m + i * vis_vrstice

    if okvir:
        ImageDraw.Draw(img).rounded_rectangle(
            [senca * 3, senca * 3, img.width - 1 - senca * 3, img.height - 1 - senca * 3],
            radius=max(4, odmik // 2), fill=okvir)
    if senca:
        maska = Image.new("L", img.size, 0)
        d = ImageDraw.Draw(maska)
        for v, x, y in pozicije():
            d.text((x, y + senca // 2), v, font=pisava, fill=170)
        maska = maska.filter(ImageFilter.GaussianBlur(senca))
        sloj = Image.new("RGBA", img.size, (0, 0, 0, 255))
        sloj.putalpha(maska)
        img = Image.alpha_composite(img, sloj)
    d = ImageDraw.Draw(img)
    for v, x, y in pozicije():
        d.text((x, y), v, font=pisava, fill=barva)
    return img


def bledi(img, k):
    if k >= 0.999:
        return img
    a = img.getchannel("A").point(lambda v: int(v * k))
    out = img.copy()
    out.putalpha(a)
    return out


class Plast:
    """Element na sliki, ki se ob času t0 pojavi (prelivanje + rahel dvig)."""

    def __init__(self, img, x, y, t0=0.0, fade=0.7, dvig=0, t1=None, izhod=0.5, odkrij=False):
        self.img, self.x, self.y = img, int(x), int(y)
        self.t0, self.fade, self.dvig, self.t1, self.izhod, self.odkrij = t0, fade, dvig, t1, izhod, odkrij

    def narisi(self, okvir, t):
        if self.img is None or t < self.t0:
            return
        p = ease((t - self.t0) / self.fade) if self.fade > 0 else 1.0
        a = p
        if self.t1 is not None:
            if t >= self.t1:
                return
            a = min(a, (self.t1 - t) / self.izhod if self.izhod > 0 else 1.0)
        if a <= 0:
            return
        img = self.img
        if self.odkrij:  # črta, ki se izriše od leve proti desni
            sirina = max(1, int(img.width * p))
            img = img.crop((0, 0, sirina, img.height))
            a = 1.0 if self.t1 is None else a
        img = bledi(img, a)
        dy = int(self.dvig * (1 - p))
        x, y = max(0, self.x), max(0, self.y + dy)
        okvir.alpha_composite(img, (x, y))


def crta_spektra(brand, sirina, visina):
    img = Image.new("RGBA", (int(sirina), int(visina)), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    barve = brand.spekter
    seg = sirina / len(barve)
    for i, b in enumerate(barve):
        d.rectangle([int(i * seg), 0, int((i + 1) * seg) - 1, visina], fill=b)
    return img


# ---------------------------------------------------------------- slike in učinki

def pripravi_sliko(pot, slog, obrez=None):
    img = ImageOps.exif_transpose(Image.open(pot)).convert("RGB")
    if obrez:  # [x0, y0, x1, y1] v pikslih izvirne slike, npr. brez roba razglednice
        img = img.crop(tuple(int(v) for v in obrez))
    if slog in ("crnobelo", "sepija"):
        siva = ImageOps.autocontrast(ImageOps.grayscale(img), cutoff=0.5)
        if slog == "sepija":
            img = ImageOps.colorize(siva, black="#1e150c", mid="#7d6449", white="#f4e8d2")
        else:
            img = siva.convert("RGB")
    return img


class Ucinki:
    """Filmsko zrno in vinjeta, izračunana enkrat za ves video."""

    def __init__(self, W, H, zrno, vinjeta):
        rng = np.random.default_rng(7)
        self.zrno = []
        if zrno > 0:
            for _ in range(6):
                n = rng.normal(0, 9 * zrno, (H // 2, W // 2)).astype(np.float32)
                n = np.asarray(Image.fromarray(n, mode="F").resize((W, H), Image.BILINEAR))
                self.zrno.append(n[..., None])
        self.vinjeta = None
        if vinjeta:
            y, x = np.ogrid[-1:1:H * 1j, -1:1:W * 1j]
            r = np.sqrt(x * x + y * y) / math.sqrt(2)
            self.vinjeta = (1 - 0.42 * np.clip((r - 0.45) / 0.55, 0, 1) ** 1.6).astype(np.float32)[..., None]

    def uporabi(self, img, i):
        if not self.zrno and self.vinjeta is None:
            return img
        a = np.asarray(img, dtype=np.float32)
        if self.vinjeta is not None:
            a = a * self.vinjeta
        if self.zrno:
            a = a + self.zrno[i % len(self.zrno)]
        return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8), "RGB")


GIBANJA_SAMODEJNO = ["priblizaj", "desno", "oddalji", "levo"]


class KenBurns:
    """Počasen zoom/premik čez sliko, gladko (podpikselno) s PIL afino transformacijo."""

    def __init__(self, img, W, H, gibanje, fokus, prilagoditev):
        self.W, self.H, self.celota = W, H, prilagoditev == "celota"
        iw, ih = img.size
        s0 = min(W / iw, H / ih) * 0.9 if self.celota else max(W / iw, H / ih)
        zmax = 1.2
        potrebno = s0 * zmax
        if potrebno < 1 / 1.3:  # prevelika slika -> zmanjšaj vnaprej (hitreje in brez aliasinga)
            f = potrebno * 1.3
            img = img.resize((max(1, round(iw * f)), max(1, round(ih * f))), Image.LANCZOS)
            s0 = s0 / f
            iw, ih = img.size
        self.iw, self.ih, self.s0 = iw, ih, s0
        self.vir = img.convert("RGBA") if self.celota else img

        fx, fy = fokus if fokus else (0.5, 0.45)
        if self.celota:
            gib = {"oddalji": (1.06, 1.0)}.get(gibanje, (1.0, 1.06))
            self.z0, self.z1 = gib
            self.c0 = self.c1 = (0.5, 0.5)
            ozadje = ImageOps.fit(img.convert("RGB"), (W // 4, H // 4), Image.LANCZOS)
            ozadje = ozadje.filter(ImageFilter.GaussianBlur(6)).resize((W, H), Image.BILINEAR)
            self.ozadje = Image.eval(ozadje, lambda v: int(v * 0.45))
            return
        self.ozadje = None
        hx = lambda z: W / (2 * s0 * z * iw)
        hy = lambda z: H / (2 * s0 * z * ih)
        if gibanje == "priblizaj":
            self.z0, self.z1, self.c0, self.c1 = 1.0, 1.18, (0.5, 0.5), (fx, fy)
        elif gibanje == "oddalji":
            self.z0, self.z1, self.c0, self.c1 = 1.18, 1.0, (fx, fy), (0.5, 0.5)
        elif gibanje in ("levo", "desno"):
            z = 1.1
            lo, hi = hx(z), 1 - hx(z)
            a, b = (lo, hi) if gibanje == "desno" else (hi, lo)
            self.z0 = self.z1 = z
            self.c0, self.c1 = (a, fy), (b, fy)
        elif gibanje in ("gor", "dol"):
            z = 1.1
            lo, hi = hy(z), 1 - hy(z)
            a, b = (hi, lo) if gibanje == "gor" else (lo, hi)
            self.z0 = self.z1 = z
            self.c0, self.c1 = (fx, a), (fx, b)
        else:  # mirno
            self.z0, self.z1, self.c0, self.c1 = 1.0, 1.04, (fx, fy), (fx, fy)

    def okvir(self, p):
        p = ease(p) * 0.85 + p * 0.15  # mehak začetek in konec, a nikoli popolnoma pri miru
        z = self.z0 + (self.z1 - self.z0) * p
        s = self.s0 * z
        cx = self.c0[0] + (self.c1[0] - self.c0[0]) * p
        cy = self.c0[1] + (self.c1[1] - self.c0[1]) * p
        if not self.celota:
            hx, hy = self.W / (2 * s * self.iw), self.H / (2 * s * self.ih)
            cx = 0.5 if hx >= 0.5 else min(max(cx, hx), 1 - hx)
            cy = 0.5 if hy >= 0.5 else min(max(cy, hy), 1 - hy)
        a, e = 1 / s, 1 / s
        c = cx * self.iw - (self.W / 2) / s
        f = cy * self.ih - (self.H / 2) / s
        if self.celota:
            fg = self.vir.transform((self.W, self.H), Image.AFFINE, (a, 0, c, 0, e, f),
                                    resample=Image.BICUBIC, fillcolor=(0, 0, 0, 0))
            out = self.ozadje.copy()
            out.paste(fg, (0, 0), fg)
            return out
        return self.vir.transform((self.W, self.H), Image.AFFINE, (a, 0, c, 0, e, f), resample=Image.BICUBIC)


class Globina:
    """2.5D gibanje (paralaksa po oceni globine) – glej tools/animiraj_25d.py.
    gibanje: globina (vožnja naprej), globina-desno, globina-levo."""

    def __init__(self, img, W, H, gibanje, fokus, moc):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        try:
            from animiraj_25d import Paralaksa
        except ImportError as e:
            napaka(f"za 'gibanje: globina' namesti: pip install onnxruntime opencv-python-headless ({e})")
        smer = {"globina": "naprej", "globina-desno": "desno", "globina-levo": "levo"}.get(gibanje)
        if smer is None:
            napaka(f"neznano gibanje '{gibanje}'; možno: globina, globina-desno, globina-levo")
        print(f"  ocenjujem globino slike ({gibanje}) ...")
        self.p = Paralaksa(np.asarray(img), W, H, smer, tuple(fokus) if fokus else (0.5, 0.4), moc)

    def okvir(self, p):
        return Image.fromarray(self.p.okvir(p))


# ---------------------------------------------------------------- prizori

class Postavitev:
    def __init__(self, W, H):
        self.W, self.H = W, H
        self.u = min(W, H) / 1080
        self.pokoncno = H > W
        self.rob_x = int(W * (0.07 if self.pokoncno else 0.06))
        self.rob_zgoraj = int(H * (0.11 if self.pokoncno else 0.075))
        self.podnapisi_spodaj = int(H * (0.21 if self.pokoncno else 0.075))


class Prizor:
    def __init__(self, d, ctx, indeks):
        self.d, self.ctx, self.indeks = d, ctx, indeks
        self.plasti = []
        self.podnapisi = []  # (t0, t1, Image)
        self.trajanje = 0.0
        self.naracija_od = 0.0
        self.naracija_traja = 0.0

    # časi se nastavijo v Casovnica; tu se pripravijo plasti
    def pripravi(self):
        pass

    def ozadje(self, t):
        raise NotImplementedError

    def okvir(self, t):
        img = self.ozadje(t).convert("RGBA")
        for p in self.plasti:
            p.narisi(img, t)
        for t0, t1, pl, x, y in self.podnapisi:
            if t0 <= t < t1:
                a = min(1.0, (t - t0) / 0.15, (t1 - t) / 0.15)
                img.alpha_composite(bledi(pl, max(0.0, a)), (x, y))
        return img.convert("RGB")

    def pripravi_podnapise(self):
        b, L = self.ctx.brand, self.ctx.L
        besedilo = self.d.get("naracija")
        if not besedilo or not self.ctx.podnapisi:
            return
        pisava = b.pisava("besedilo", (46 if L.pokoncno else 40) * L.u)
        max_w = L.W * (0.84 if L.pokoncno else 0.72)
        kosi = razdeli_podnapise(besedilo, pisava, max_w)
        skupaj = sum(len(k) for k in kosi)
        t = self.naracija_od
        for k in kosi:
            dt = self.naracija_traja * len(k) / skupaj
            vrstice = prelomi(k, pisava, max_w)
            pl = plast_besedila(vrstice, pisava, b.barva("besedilo_svetlo"), poravnava="center",
                                razmik=1.2, okvir=(0, 0, 0, 165), odmik=int(16 * L.u))
            x = (L.W - pl.width) // 2
            y = L.H - L.podnapisi_spodaj - pl.height
            self.podnapisi.append((t, t + dt, pl, x, y))
            self.ctx.srt.append((self, t, t + dt, "\n".join(vrstice)))
            t += dt


KRATKE_BESEDE = {"s", "z", "v", "k", "h", "o", "a", "in", "na", "za", "po", "pri", "do", "od", "iz", "ob",
                 "pod", "nad", "med", "pred", "skozi", "brez", "ter", "ali", "pa", "ki", "da", "ko", "kot", "je"}


def razdeli_podnapise(besedilo, pisava, max_w, max_vrstic=2):
    """Razdeli naracijo na kose, ki gredo v največ dve vrstici, po možnosti na koncu stavka."""
    stavki = re.split(r"(?<=[.!?…])\s+", " ".join(str(besedilo).split()))
    kosi = []
    for s in stavki:
        besede = s.split()
        trenutni = []
        for bes in besede:
            poskus = trenutni + [bes]
            if len(prelomi(" ".join(poskus), pisava, max_w)) > max_vrstic and trenutni:
                rez = len(trenutni)
                vejice = [i + 1 for i, w in enumerate(trenutni) if w.endswith((",", ";", ":", "–"))]
                if vejice and vejice[-1] >= len(trenutni) // 2:
                    rez = vejice[-1]  # raje prelomi pri vejici
                while rez > 1 and trenutni[rez - 1].lower().strip(",") in KRATKE_BESEDE:
                    rez -= 1  # ne končaj z »s«, »in«, »na« ...
                kosi.append(" ".join(trenutni[:rez]))
                trenutni = trenutni[rez:] + [bes]
            else:
                trenutni = poskus
        if trenutni:
            kosi.append(" ".join(trenutni))
    return kosi


class PrizorSlika(Prizor):
    def pripravi(self):
        ctx, d, L, b = self.ctx, self.d, self.ctx.L, self.ctx.brand
        if not d.get("slika"):
            napaka(f"prizor {self.indeks + 1} (slika) nima polja 'slika'")
        pot = ctx.mapa / d["slika"]
        if not pot.exists():
            napaka(f"slika ne obstaja: {pot}")
        gib = d.get("gibanje") or GIBANJA_SAMODEJNO[ctx.stevec_gibanj % len(GIBANJA_SAMODEJNO)]
        ctx.stevec_gibanj += 1
        slika = pripravi_sliko(pot, d.get("slog", ctx.slog), d.get("obrez"))
        if str(gib).startswith("globina"):
            self.kb = Globina(slika, L.W, L.H, gib, d.get("fokus"), float(d.get("moc", 1.0)))
        else:
            self.kb = KenBurns(slika, L.W, L.H, gib, d.get("fokus"), d.get("prilagoditev", ctx.prilagoditev))
        self.uporabi_ucinke = True

        if d.get("napis"):
            y = L.rob_zgoraj
            crta = crta_spektra(b, 120 * L.u, max(2, int(5 * L.u)))
            self.plasti.append(Plast(crta, L.rob_x, y, t0=0.6, fade=0.9, odkrij=True))
            y += int(22 * L.u)
            p1 = plast_besedila(prelomi(d["napis"], b.pisava("napis", 44 * L.u), L.W * 0.6),
                                b.pisava("napis", 44 * L.u), b.barva("besedilo_svetlo"), senca=int(10 * L.u))
            m = int(10 * L.u) * 3
            self.plasti.append(Plast(p1, L.rob_x - m, y - m, t0=0.8, dvig=int(12 * L.u)))
            if d.get("pod_napis"):
                p2 = plast_besedila([str(d["pod_napis"])], b.pisava("drobno", 32 * L.u),
                                    b.barva("besedilo_svetlo", 225), senca=int(8 * L.u))
                m2 = int(8 * L.u) * 3
                self.plasti.append(Plast(p2, L.rob_x - m2, y + p1.height - 2 * m - m2 + int(8 * L.u),
                                         t0=1.1, dvig=int(10 * L.u)))
        if ctx.logo_v_kotu:
            ik = b.logo("ikona", 64 * L.u)
            if ik is not None:
                self.plasti.append(Plast(bledi(ik, 0.9), L.W - L.rob_x - ik.width, L.rob_zgoraj - int(8 * L.u),
                                         t0=0.0, fade=0.0))
        self.pripravi_podnapise()

    def ozadje(self, t):
        img = self.kb.okvir(t / self.trajanje)
        return self.ctx.ucinki.uporabi(img, int(t * FPS) + self.indeks * 3)


def temno_ozadje_ali_slika(prizor, zatemnitev=0.35):
    """Temno ozadje ali (če je podana slika) zatemnjena slika z rahlim gibanjem."""
    d, ctx, L = prizor.d, prizor.ctx, prizor.ctx.L
    if d.get("slika"):
        pot = ctx.mapa / d["slika"]
        if not pot.exists():
            napaka(f"slika ne obstaja: {pot}")
        img = pripravi_sliko(pot, d.get("slog", ctx.slog))
        kb = KenBurns(img, L.W, L.H, d.get("gibanje", "priblizaj"), d.get("fokus"), "zapolni")
        return lambda t: ctx.ucinki.uporabi(
            Image.eval(kb.okvir(t / prizor.trajanje), lambda v: int(v * zatemnitev)), int(t * FPS))
    barva = ctx.brand.barva("ozadje_temno")[:3]
    osnova = ctx.ucinki.uporabi(Image.new("RGB", (L.W, L.H), barva), 0) if ctx.ucinki.vinjeta is not None \
        else Image.new("RGB", (L.W, L.H), barva)
    return lambda t: osnova


class PrizorNaslov(Prizor):
    def pripravi(self):
        d, ctx, L, b = self.d, self.ctx, self.ctx.L, self.ctx.brand
        self._oz = temno_ozadje_ali_slika(self)
        naslov = d.get("naslov") or ctx.scenarij.get("naslov", "")
        pod = d.get("podnaslov") or ctx.scenarij.get("podnaslov", "")
        velikost = (104 if L.pokoncno else 112) * L.u
        pn = b.pisava("naslov", velikost)
        p_nas = plast_besedila(prelomi(naslov, pn, L.W * 0.8), pn, b.barva("besedilo_svetlo"),
                               poravnava="center", razmik=1.08)
        p_pod = None
        if pod:
            pp = b.pisava("naslov_lahka", 46 * L.u)
            p_pod = plast_besedila(prelomi(pod, pp, L.W * 0.8), pp, b.barva("besedilo_sivo"), poravnava="center")
        ik = b.logo("ikona", 118 * L.u)
        crta = crta_spektra(b, 260 * L.u, max(3, int(7 * L.u)))
        razmak = int(44 * L.u)
        visine = [ik.height if ik else 0, p_nas.height, crta.height] + ([p_pod.height] if p_pod else [])
        skupaj = sum(visine) + razmak * (len(visine) - 1)
        y = (L.H - skupaj) // 2
        if ik:
            self.plasti.append(Plast(ik, (L.W - ik.width) // 2, y, t0=0.4, fade=1.0))
            y += ik.height + razmak
        self.plasti.append(Plast(p_nas, (L.W - p_nas.width) // 2, y, t0=0.9, fade=1.0, dvig=int(20 * L.u)))
        y += p_nas.height + razmak
        self.plasti.append(Plast(crta, (L.W - crta.width) // 2, y, t0=1.5, fade=1.0, odkrij=True))
        y += crta.height + razmak
        if p_pod:
            self.plasti.append(Plast(p_pod, (L.W - p_pod.width) // 2, y, t0=1.9, fade=1.0, dvig=int(12 * L.u)))
        self.pripravi_podnapise()

    def ozadje(self, t):
        return self._oz(t)


class PrizorPoglavje(Prizor):
    def pripravi(self):
        d, L, b = self.d, self.ctx.L, self.ctx.brand
        self._oz = temno_ozadje_ali_slika(self, 0.28)
        elementi = []
        if d.get("leto"):
            pl = b.pisava("naslov_lahka", (230 if L.pokoncno else 250) * L.u)
            elementi.append(("leto", plast_besedila([str(d["leto"])], pl, b.barva("besedilo_svetlo"),
                                                     poravnava="center", razmik=1.0)))
        elementi.append(("crta", crta_spektra(b, 200 * L.u, max(3, int(6 * L.u)))))
        if d.get("naslov"):
            pn = b.pisava("naslov", 64 * L.u)
            elementi.append(("naslov", plast_besedila(prelomi(d["naslov"], pn, L.W * 0.8), pn,
                                                       b.barva("besedilo_svetlo"), poravnava="center", razmik=1.1)))
        razmak = int(36 * L.u)
        y = (L.H - sum(e.height for _, e in elementi) - razmak * (len(elementi) - 1)) // 2
        t0 = 0.5
        for vrsta, e in elementi:
            self.plasti.append(Plast(e, (L.W - e.width) // 2, y, t0=t0, fade=1.0,
                                     odkrij=(vrsta == "crta"), dvig=0 if vrsta == "crta" else int(16 * L.u)))
            y += e.height + razmak
            t0 += 0.45
        self.pripravi_podnapise()

    def ozadje(self, t):
        return self._oz(t)


class PrizorBesedilo(Prizor):
    def pripravi(self):
        d, L, b = self.d, self.ctx.L, self.ctx.brand
        self._oz = temno_ozadje_ali_slika(self, 0.3)
        pc = b.pisava("citat", (62 if L.pokoncno else 66) * L.u)
        besedilo = d.get("besedilo", "")
        if d.get("narekovaji", True) and besedilo:
            besedilo = f"»{besedilo}«"
        p = plast_besedila(prelomi(besedilo, pc, L.W * (0.82 if L.pokoncno else 0.68)), pc,
                           b.barva("besedilo_svetlo"), poravnava="center", razmik=1.3)
        p_vir = None
        if d.get("vir"):
            pv = b.pisava("drobno", 34 * L.u)
            p_vir = plast_besedila(prelomi(f"— {d['vir']}", pv, L.W * 0.7), pv, b.barva("besedilo_sivo"),
                                   poravnava="center")
        razmak = int(40 * L.u)
        skupaj = p.height + ((p_vir.height + razmak) if p_vir else 0)
        y = (L.H - skupaj) // 2 - (int(L.H * 0.05) if self.d.get("naracija") else 0)
        self.plasti.append(Plast(p, (L.W - p.width) // 2, y, t0=0.5, fade=1.2, dvig=int(14 * L.u)))
        if p_vir:
            self.plasti.append(Plast(p_vir, (L.W - p_vir.width) // 2, y + p.height + razmak, t0=1.3, fade=1.0))
        self.pripravi_podnapise()

    def ozadje(self, t):
        return self._oz(t)


class PrizorOdjava(Prizor):
    def pripravi(self):
        d, ctx, L, b = self.d, self.ctx, self.ctx.L, self.ctx.brand
        self.ozadje_img = Image.new("RGB", (L.W, L.H), b.barva("ozadje_svetlo")[:3])
        logo = b.logo("crn", L.W * (0.62 if L.pokoncno else 0.4))
        elementi = []
        if logo:
            elementi.append(logo)
        crna = b.barva("crna_logotip")
        vrstice = d.get("vrstice") or [b.cfg["odjava"]["vrstica_1"], b.cfg["odjava"]["vrstica_2"]]
        pd = b.pisava("napis", 38 * L.u)
        elementi.append(plast_besedila([str(v) for v in vrstice], pd, crna, poravnava="center", razmik=1.4))
        if d.get("viri"):
            pv = b.pisava("drobno", 26 * L.u)
            vr = []
            for v in d["viri"]:
                vr += prelomi(str(v), pv, L.W * 0.8)
            elementi.append(plast_besedila(vr, pv, hex_rgb("#6b6b6b"), poravnava="center", razmik=1.35))
        razmak = int(56 * L.u)
        y = (L.H - sum(e.height for e in elementi) - razmak * (len(elementi) - 1)) // 2
        for i, e in enumerate(elementi):
            self.plasti.append(Plast(e, (L.W - e.width) // 2, y, t0=0.3 + 0.4 * i, fade=1.0,
                                     dvig=int(12 * L.u) if i else 0))
            y += e.height + razmak
        trak = crta_spektra(b, L.W, max(6, int(14 * L.u)))
        self.plasti.append(Plast(trak, 0, L.H - trak.height, t0=0.2, fade=1.4, odkrij=True))
        self.pripravi_podnapise()

    def ozadje(self, t):
        return self.ozadje_img


TIPI = {"slika": PrizorSlika, "naslov": PrizorNaslov, "poglavje": PrizorPoglavje,
        "besedilo": PrizorBesedilo, "citat": PrizorBesedilo, "odjava": PrizorOdjava}
PRIVZETO_TRAJANJE = {"slika": 6.0, "naslov": 6.5, "poglavje": 4.5, "besedilo": 7.0, "citat": 7.0, "odjava": 6.0}


# ---------------------------------------------------------------- časovnica

class Kontekst:
    def __init__(self, scenarij, mapa, W, H, osnutek, fmt="16:9"):
        self.scenarij, self.mapa, self.fmt = scenarij, mapa, fmt
        self.brand = Brand()
        self.L = Postavitev(W, H)
        self.slog = scenarij.get("slog", "crnobelo")
        self.prilagoditev = scenarij.get("prilagoditev", "zapolni")
        self.logo_v_kotu = scenarij.get("logo_v_kotu", True)
        self.podnapisi = scenarij.get("podnapisi", True)
        self.ucinki = Ucinki(W, H, float(scenarij.get("zrno", 0.5)), scenarij.get("vinjeta", True))
        self.stevec_gibanj = 0
        self.srt = []


class Casovnica:
    def __init__(self, ctx):
        self.ctx = ctx
        s = ctx.scenarij
        privzeti_prehod = float(s.get("prehod", 1.0))
        surovi = s.get("prizori") or napaka("scenarij nima prizorov")
        # nastavitve za posamezen format, npr.  "9:16": {prilagoditev: celota}
        surovi = [{**d, **(d.get(ctx.fmt) or {})} for d in surovi]

        # prehodi (prekrivanje med prizori)
        self.prehodi = []
        for i, d in enumerate(surovi):
            vrsta = d.get("prehod", "pretapljanje")
            tr = 0.0 if (i == 0 or vrsta == "rez") else float(d.get("prehod_trajanje", privzeti_prehod))
            self.prehodi.append((vrsta, tr))

        self.prizori = []
        zacetek = 0.0
        for i, d in enumerate(surovi):
            tip = d.get("tip", "slika")
            if tip not in TIPI:
                napaka(f"neznan tip prizora '{tip}' (prizor {i + 1}); možni: {', '.join(TIPI)}")
            p = TIPI[tip](d, ctx, i)
            vhod = self.prehodi[i][1]
            izhod = self.prehodi[i + 1][1] if i + 1 < len(surovi) else 0.0
            uvod = vhod + 0.5
            if d.get("zvok"):
                pot = ctx.mapa / d["zvok"]
                if not pot.exists():
                    napaka(f"zvočna datoteka ne obstaja: {pot}")
                p.zvok = pot
                p.naracija_traja = trajanje_zvoka(pot)
            else:
                p.zvok = None
                if d.get("naracija"):
                    p.naracija_traja = len(str(d["naracija"]).split()) / BESED_NA_SEKUNDO + 0.5
            if tip == "naslov" and d.get("naracija"):
                uvod = vhod + 2.4  # počakaj, da se naslov izpiše
            p.naracija_od = uvod
            potrebno = uvod + p.naracija_traja + 0.8 + izhod if p.naracija_traja else 0
            trajanje = float(d.get("trajanje", PRIVZETO_TRAJANJE[tip]))
            p.trajanje = max(trajanje, potrebno, vhod + izhod + 1.0)
            p.zacetek = zacetek
            self.prizori.append(p)
            zacetek += p.trajanje - izhod
        self.skupaj = self.prizori[-1].zacetek + self.prizori[-1].trajanje
        self.st_slicic = int(round(self.skupaj * FPS))
        for p in self.prizori:
            p.pripravi()

    def slicica(self, i):
        t = i / FPS
        aktivni = [p for p in self.prizori if p.zacetek <= t < p.zacetek + p.trajanje]
        if not aktivni:
            aktivni = [self.prizori[-1]]
        if len(aktivni) == 1:
            p = aktivni[0]
            img = p.okvir(t - p.zacetek)
        else:
            a, b = aktivni[0], aktivni[1]
            vrsta, tr = self.prehodi[b.indeks]
            k = (t - b.zacetek) / tr if tr else 1.0
            if vrsta == "crno":
                if k < 0.5:
                    img = Image.eval(a.okvir(t - a.zacetek), lambda v, f=1 - 2 * k: int(v * f))
                else:
                    img = Image.eval(b.okvir(t - b.zacetek), lambda v, f=2 * k - 1: int(v * f))
            else:
                img = Image.blend(a.okvir(t - a.zacetek), b.okvir(t - b.zacetek), ease(k))
        # odtemnitev na začetku in zatemnitev na koncu
        f = min(1.0, t / 0.6, (self.skupaj - t) / 0.9)
        if f < 1.0:
            img = Image.eval(img, lambda v, f=max(0.0, f): int(v * f))
        return img


# ---------------------------------------------------------------- izris

_CAS = None


def _izrisi_kos(args):
    od, do, pot, W, H, osnutek = args
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
           "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "ultrafast" if osnutek else "medium",
           "-crf", "23" if osnutek else "19", "-maxrate", "6M" if osnutek else "14M", "-bufsize", "28M",
           "-pix_fmt", "yuv420p", "-g", str(FPS * 2), str(pot)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for i in range(od, do):
        proc.stdin.write(_CAS.slicica(i).tobytes())
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError(f"ffmpeg ni uspel pri kosu {od}-{do}")
    return do - od


def zgradi_zvok(cas, scenarij, mapa, pot):
    vhodi, filtri, nar = [], [], []
    for p in cas.prizori:
        if p.zvok:
            ms = int((p.zacetek + p.naracija_od) * 1000)
            k = len(vhodi) // 2
            vhodi += ["-i", str(p.zvok)]
            filtri.append(f"[{k}:a]aresample=48000,aformat=channel_layouts=stereo,adelay={ms}|{ms}[n{k}]")
            nar.append(f"[n{k}]")
    glasba = scenarij.get("glasba")
    if nar:
        filtri.append("".join(nar) + (f"amix=inputs={len(nar)}:normalize=0:dropout_transition=0," if len(nar) > 1
                                      else "") + "apad[nar]")
    if glasba:
        gp = mapa / glasba
        if not gp.exists():
            napaka(f"glasba ne obstaja: {gp}")
        vhodi += ["-stream_loop", "-1", "-i", str(gp)]
        k = sum(1 for x in vhodi if x == "-i") - 1
        vol = float(scenarij.get("glasba_glasnost", 0.25))
        konec = max(0.0, cas.skupaj - 3.5)
        filtri.append(f"[{k}:a]aresample=48000,aformat=channel_layouts=stereo,volume={vol},"
                      f"afade=t=in:d=2,afade=t=out:st={konec:.2f}:d=3.5[gl]")
    if nar and glasba:
        filtri.append("[nar]asplit=2[n_a][n_b]")
        filtri.append("[gl][n_a]sidechaincompress=threshold=0.02:ratio=6:attack=30:release=600[gl_d]")
        filtri.append("[gl_d][n_b]amix=inputs=2:normalize=0:duration=first[mix]")
        izhod = "[mix]"
    elif nar:
        izhod = "[nar]"
    elif glasba:
        izhod = "[gl]"
    else:
        cmd = ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
               "-t", f"{cas.skupaj:.3f}", "-c:a", "aac", "-b:a", "192k", str(pot)]
        subprocess.run(cmd, check=True)
        return
    filtri.append(f"{izhod}loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[out]")
    cmd = ["ffmpeg", "-y", "-v", "error"] + vhodi + ["-filter_complex", ";".join(filtri), "-map", "[out]",
                                                    "-t", f"{cas.skupaj:.3f}", "-c:a", "aac", "-b:a", "192k",
                                                    str(pot)]
    subprocess.run(cmd, check=True)


def srt_cas(t):
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def zapisi_srt(ctx, pot):
    vrstice = []
    for n, (p, t0, t1, besedilo) in enumerate(sorted(ctx.srt, key=lambda x: x[0].zacetek + x[1]), 1):
        vrstice += [str(n), f"{srt_cas(p.zacetek + t0)} --> {srt_cas(p.zacetek + t1)}", besedilo, ""]
    pot.write_text("\n".join(vrstice), encoding="utf-8")


def pregled_slicic(cas, pot, sirina=480):
    slike = []
    for p in cas.prizori:
        t = p.zacetek + min(p.trajanje * 0.6, max(p.naracija_od + 0.5, 2.6))
        img = cas.slicica(int(t * FPS))
        img.thumbnail((sirina, sirina))
        d = ImageDraw.Draw(img)
        d.rectangle([0, 0, 34, 24], fill=(0, 0, 0))
        d.text((6, 4), str(p.indeks + 1), fill=(255, 255, 255))
        slike.append(img)
    st = 4 if slike[0].width > slike[0].height else 6
    w, h = slike[0].size
    vrst = math.ceil(len(slike) / st)
    mreza = Image.new("RGB", (st * (w + 8) + 8, vrst * (h + 8) + 8), (40, 40, 40))
    for i, s in enumerate(slike):
        mreza.paste(s, (8 + (i % st) * (w + 8), 8 + (i // st) * (h + 8)))
    mreza.save(pot)


def izdelaj(scenarij_pot, fmt, osnutek, samo_slicice, delavci):
    global _CAS
    scenarij_pot = Path(scenarij_pot).resolve()
    scenarij = yaml.safe_load(scenarij_pot.read_text(encoding="utf-8"))
    mapa = scenarij_pot.parent
    if fmt not in FORMATI:
        napaka(f"neznan format {fmt}; možni: {', '.join(FORMATI)}")
    W, H = FORMATI[fmt]
    if osnutek:
        W, H = W // 2, H // 2
    ctx = Kontekst(scenarij, mapa, W, H, osnutek, fmt)
    cas = Casovnica(ctx)
    _CAS = cas

    izhod = mapa / "izhod"
    izhod.mkdir(exist_ok=True)
    ime = scenarij.get("ime") or mapa.name
    oznaka = fmt.replace(":", "x") + ("_osnutek" if osnutek else "")
    print(f"[{fmt}] {len(cas.prizori)} prizorov, {cas.skupaj:.1f} s, {W}x{H}")

    pregled = izhod / f"{ime}_{oznaka}_pregled.png"
    pregled_slicic(cas, pregled)
    print(f"  pregled slicic: {pregled}")
    if samo_slicice:
        return
    if ctx.srt:
        zapisi_srt(ctx, izhod / f"{ime}_{oznaka}.srt")

    tmp = Path(tempfile.mkdtemp(prefix="sbc_doku_"))
    try:
        n = cas.st_slicic
        delavci = max(1, min(delavci, n // FPS or 1))
        meje = [round(n * k / delavci) for k in range(delavci + 1)]
        kosi = [(meje[k], meje[k + 1], tmp / f"kos_{k:02d}.mp4", W, H, osnutek) for k in range(delavci)]
        with mp.get_context("fork").Pool(delavci) as pool:
            narejeno = 0
            for st in pool.imap_unordered(_izrisi_kos, kosi):
                narejeno += st
                print(f"  izris: {100 * narejeno / n:5.1f} %", flush=True)
        (tmp / "seznam.txt").write_text("".join(f"file '{k[2]}'\n" for k in kosi))
        video = tmp / "video.mp4"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(tmp / "seznam.txt"),
                        "-c", "copy", str(video)], check=True)
        zvok = tmp / "zvok.m4a"
        zgradi_zvok(cas, scenarij, mapa, zvok)
        koncni = izhod / f"{ime}_{oznaka}.mp4"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(video), "-i", str(zvok), "-map", "0:v", "-map", "1:a",
                        "-c:v", "copy", "-c:a", "copy", "-shortest", "-movflags", "+faststart", str(koncni)],
                       check=True)
        print(f"  video: {koncni}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description="SBC mini dokumentarec iz scenarija.")
    ap.add_argument("scenarij", help="pot do scenarij.yaml")
    ap.add_argument("--format", action="append", help="16:9, 9:16, 1:1 ali 4:5 (lahko večkrat); "
                                                       "privzeto iz scenarija")
    ap.add_argument("--osnutek", action="store_true", help="polovična ločljivost, hiter izris za pregled")
    ap.add_argument("--samo-slicice", action="store_true", help="samo PNG pregled prizorov, brez videa")
    ap.add_argument("--delavci", type=int, default=os.cpu_count() or 2, help="število vzporednih procesov")
    a = ap.parse_args()
    scen = yaml.safe_load(Path(a.scenarij).read_text(encoding="utf-8"))
    formati = a.format or scen.get("formati") or ["16:9"]
    if isinstance(formati, str):
        formati = [formati]
    for f in formati:
        if isinstance(f, int):
            napaka("format v scenariju zapiši v narekovajih, npr. \"16:9\" (YAML sicer 16:9 prebere kot število)")
        izdelaj(a.scenarij, str(f), a.osnutek, a.samo_slicice, a.delavci)


if __name__ == "__main__":
    main()
