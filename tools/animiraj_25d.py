#!/usr/bin/env python3
"""
2.5D animacija ene fotografije/razglednice (»3D fotografija«).

Model MiDaS oceni globino slike, nato kamera počasi zapelje v prizor:
bližnji predmeti se premikajo hitreje kot oddaljeni (paralaksa).

    python3 tools/animiraj_25d.py slika.jpg izhod.mp4 [--obrez x0,y0,x1,y1] [--trajanje 10]
        [--gibanje naprej|desno|levo] [--moc 1.0] [--format 16:9]

Model (model-small.onnx, 66 MB) se ob prvem zagonu prenese v brand/modeli/
(z GitHub izdaj projekta isl-org/MiDaS, licenca MIT).
"""
import argparse
import math
import subprocess
import sys
import urllib.request
from pathlib import Path

import cv2
import numpy as np

KOREN = Path(__file__).resolve().parent.parent
MODEL = KOREN / "brand" / "modeli" / "midas_small.onnx"
MODEL_URL = "https://github.com/isl-org/MiDaS/releases/download/v2_1/model-small.onnx"
FORMATI = {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080), "4:5": (1080, 1350)}
FPS = 25


def nalozi_model():
    if not MODEL.exists():
        MODEL.parent.mkdir(parents=True, exist_ok=True)
        print(f"Prenašam model globine v {MODEL} ...")
        urllib.request.urlretrieve(MODEL_URL, MODEL)
    import onnxruntime as ort
    return ort.InferenceSession(str(MODEL), providers=["CPUExecutionProvider"])


def oceni_globino(rgb):
    """Vrne globino 0..1 (1 = blizu) v velikosti slike."""
    seja = nalozi_model()
    h, w = rgb.shape[:2]

    def napoved(slika):
        x = cv2.resize(slika, (256, 256), interpolation=cv2.INTER_AREA).astype(np.float32) / 255
        x = (x - [0.485, 0.456, 0.406]) / [0.229, 0.224, 0.225]
        d = seja.run(None, {seja.get_inputs()[0].name: x.transpose(2, 0, 1)[None].astype(np.float32)})[0][0]
        return cv2.resize(d, (slika.shape[1], slika.shape[0]), interpolation=cv2.INTER_CUBIC)

    d = napoved(rgb) + napoved(rgb[:, ::-1])[:, ::-1]  # povprečje z zrcaljeno sliko = stabilnejše
    d = (d - np.percentile(d, 1)) / (np.percentile(d, 99.5) - np.percentile(d, 1) + 1e-6)
    d = np.clip(d, 0, 1).astype(np.float32)
    # vodeni filter: robovi globine se poravnajo z robovi na fotografiji
    siva = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255
    for r, eps in ((24, 1e-3), (6, 2e-4)):
        d = vodeni_filter(siva, d, r, eps)
    return np.clip(d, 0, 1)


def vodeni_filter(I, p, r, eps):
    k = (2 * r + 1, 2 * r + 1)
    m_I, m_p = cv2.blur(I, k), cv2.blur(p, k)
    cov = cv2.blur(I * p, k) - m_I * m_p
    var = cv2.blur(I * I, k) - m_I * m_I
    a = cov / (var + eps)
    b = m_p - a * m_I
    return cv2.blur(a, k) * I + cv2.blur(b, k)


def ease(x):
    return 0.5 - 0.5 * math.cos(math.pi * min(1.0, max(0.0, x)))


class Paralaksa:
    """2.5D kamera čez eno sliko. okvir(p) vrne RGB (H, W, 3) uint8 za napredek p 0..1."""

    def __init__(self, rgb, W, H, gibanje="naprej", fokus=(0.5, 0.4), moc=1.0):
        self.W, self.H, self.gibanje, self.moc = W, H, gibanje, moc
        self.rez = 1.12  # rezerva za gibanje
        s = max(W / rgb.shape[1], H / rgb.shape[0]) * self.rez
        vel = (round(rgb.shape[1] * s), round(rgb.shape[0] * s))
        self.osnova = cv2.resize(rgb, vel, interpolation=cv2.INTER_CUBIC if s > 1 else cv2.INTER_AREA)
        self.globina = cv2.resize(oceni_globino(rgb), vel, interpolation=cv2.INTER_LINEAR)
        Bh, Bw = self.globina.shape
        self.u, self.v = np.meshgrid(np.arange(W, dtype=np.float32) - W / 2,
                                     np.arange(H, dtype=np.float32) - H / 2)
        fx, fy = fokus
        self.c0 = (Bw / 2, Bh / 2)
        self.c1 = (min(max(fx * Bw, W / 2 + 40), Bw - W / 2 - 40) if Bw > W + 80 else Bw / 2,
                   min(max(fy * Bh, H / 2 + 40), Bh - H / 2 - 40) if Bh > H + 80 else Bh / 2)

    def okvir(self, p):
        p = ease(p) * 0.85 + p * 0.15
        m, z0 = self.moc, 1.0 / self.rez + 0.03
        if self.gibanje == "naprej":
            cx = self.c0[0] + (self.c1[0] - self.c0[0]) * p * 0.6
            cy = self.c0[1] + (self.c1[1] - self.c0[1]) * p * 0.6
            z_kam, z_par, premik = z0 + 0.06 * p, 0.06 * m * p, 0.0
        else:
            smer = 1 if self.gibanje == "desno" else -1
            cx, cy = self.c0
            z_kam, z_par, premik = z0 + 0.02, 0.03 * m, smer * (p - 0.5) * 0.07 * self.W * m
        # bližnje točke (d≈1) se povečajo/premaknejo bolj kot oddaljene; dve iteraciji za natančnejšo globino
        d = np.full((self.H, self.W), 0.5, np.float32)
        for k in range(3):
            z = z_kam + z_par * (d - 0.25)
            mx = cx + (self.u + premik * (d - 0.35)) / z
            my = cy + self.v / z
            if k < 2:
                d = cv2.remap(self.globina, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        return cv2.remap(self.osnova, mx, my, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("slika")
    ap.add_argument("izhod")
    ap.add_argument("--obrez", help="x0,y0,x1,y1 – izrez fotografije brez roba razglednice")
    ap.add_argument("--trajanje", type=float, default=10)
    ap.add_argument("--gibanje", default="naprej", choices=["naprej", "desno", "levo"])
    ap.add_argument("--fokus", default="0.5,0.4", help="kam gre kamera (x,y 0..1)")
    ap.add_argument("--moc", type=float, default=1.0, help="moč paralakse")
    ap.add_argument("--format", default="16:9", choices=list(FORMATI))
    ap.add_argument("--globina-png", help="shrani globinsko karto za pregled")
    a = ap.parse_args()

    bgr = cv2.imread(a.slika)
    if bgr is None:
        sys.exit(f"Ne morem odpreti {a.slika}")
    if a.obrez:
        x0, y0, x1, y1 = map(int, a.obrez.split(","))
        bgr = bgr[y0:y1, x0:x1]
    W, H = FORMATI[a.format]
    par = Paralaksa(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), W, H, a.gibanje,
                    tuple(map(float, a.fokus.split(","))), a.moc)
    if a.globina_png:
        cv2.imwrite(a.globina_png, (par.globina * 255).astype(np.uint8))

    n = int(a.trajanje * FPS)
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
           "-i", "-", "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p",
           "-movflags", "+faststart", a.izhod]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    rng = np.random.default_rng(3)
    zrno = [cv2.resize(rng.normal(0, 7, (H // 2, W // 2)).astype(np.float32), (W, H))[..., None] for _ in range(6)]
    yy, xx = np.ogrid[-1:1:H * 1j, -1:1:W * 1j]
    vinjeta = (1 - 0.4 * np.clip((np.sqrt(xx * xx + yy * yy) / math.sqrt(2) - 0.45) / 0.55, 0, 1) ** 1.6)
    vinjeta = vinjeta.astype(np.float32)[..., None]
    for i in range(n):
        f = par.okvir(i / max(1, n - 1)).astype(np.float32) * vinjeta + zrno[i % 6]
        k = min(1.0, i / 12, (n - 1 - i) / 12)  # odtemnitev/zatemnitev
        proc.stdin.write(np.clip(f * k, 0, 255).astype(np.uint8).tobytes())
    proc.stdin.close()
    proc.wait()
    print(f"Video: {a.izhod}")


if __name__ == "__main__":
    main()
