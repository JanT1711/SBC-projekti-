# SBC mini dokumentarci

Skelet za kratke (2–5 min) dokumentarce iz starih razglednic in fotografij v podobi SBC:
počasno gibanje kamere čez slike, črno-bel ali sepija videz s filmskim zrnom, napisi,
naracija s podnapisi, glasbena podlaga in SBC naslovna ter odjavna kartica.

Iz enega scenarija nastane video v več formatih (16:9 za YouTube/splet, 9:16 za Reels/TikTok/Shorts).

## Hiter začetek

```bash
pip install -r requirements.txt               # ffmpeg mora biti nameščen
cp -r projekti/_predloga projekti/moj-dokumentarec
# slike v projekti/moj-dokumentarec/slike/, posnetke naratorja v zvok/, uredi scenarij.yaml
python3 tools/sbc_doku.py projekti/moj-dokumentarec/scenarij.yaml --samo-slicice   # pregled prizorov (PNG)
python3 tools/sbc_doku.py projekti/moj-dokumentarec/scenarij.yaml --osnutek        # hiter osnutek
python3 tools/sbc_doku.py projekti/moj-dokumentarec/scenarij.yaml                  # končni video
```

Rezultat je v `projekti/<projekt>/izhod/`: `.mp4`, `.srt` (podnapisi za YouTube/Facebook) in `_pregled.png`.

## Potek dela

1. **Gradivo** – razglednice/fotografije skeniraj čim večje (vsaj 2000 px po daljši strani).
2. **Scenarij** – zgodba po prizorih v `scenarij.yaml` (vse možnosti so opisane v `projekti/_predloga/scenarij.yaml`).
   Tip prizorov: `naslov`, `slika`, `poglavje`, `citat`/`besedilo`, `odjava`.
3. **Pregled** – `--samo-slicice` (nekaj sekund) in `--osnutek` (pol ločljivosti, ~0,5 min na minuto videa).
4. **Narator** – posnetek za vsak prizor (`zvok:`); prizor se samodejno podaljša na dolžino posnetka.
   Brez posnetka se trajanje oceni iz besedila, naracija se pokaže samo kot podnapis.
5. **Končni izris** – ~2,5 min na minuto videa v 1080p (4 jedra).

## Celostna podoba

V `brand/`: logotip (črn, bel, samo zvezda), `brand.json` z barvami in pisavami.

- Barve spektra so vzete iz logotipa SBC (12 krakov zvezde) – uporabljene za spektralno črto pod naslovi in napisi.
- Rdeča `#C9242D` je iz potrjene predloge za partnerske predstavitve.
- Pisave in turkizna `#00b8b0` so vzete s www.sbc.si: **Playfair Display** (naslovi, letnice, citati) in **Open Sans** (napisi, podnapisi).

## Testni primer

```bash
python3 tools/testne_slike.py projekti/primer-test/slike    # sintetične »razglednice« (niso za objavo)
python3 tools/sbc_doku.py projekti/primer-test/scenarij.yaml --osnutek
```

Testni zvoki v `projekti/primer-test/zvok/` so le toni za preizkus mešanja zvoka, ne pravi glas ali glasba.

## Pravice

Uporabljaj samo gradivo, za katero ima SBC pravice (lastne zbirke, zbirke z dovoljenjem, javna domena).
Vire navedi v odjavi (`viri:`).

## 2.5D animacija (»3D razglednica«)

`gibanje: globina` (ali `globina-desno`, `globina-levo`) oceni globino slike z modelom MiDaS in naredi
paralakso: ljudje in vozovi spredaj se premikajo hitreje kot hiše, grad in nebo zadaj.
Model (66 MB, licenca MIT) se ob prvi uporabi sam prenese v `brand/modeli/`.
Samostojno: `python3 tools/animiraj_25d.py slika.jpg izhod.mp4 --obrez x0,y0,x1,y1 --fokus 0.6,0.3`.
Najbolje deluje na slikah z jasnimi plastmi (ulica spredaj, stavbe, hrib/nebo zadaj).
