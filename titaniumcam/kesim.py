"""Kesim optimizasyonu: sepetteki / siparişteki dolap parçaları ve ek parçalar hangi levhadan kaç plaka tutar.

Parçalar dikdörtgendir (boy = desen / damar yönü). Levhada desen levhanın boyu yönündedir.
Desen yönü seçimi (malzeme başına):
  suyuna    : parçanın boyu levhanın boyuna paralel (döndürülmez) — desenli malzemede olağan
  sofrasina : parça 90° döndürülür (boyu levhanın enine paralel)
  serbest   : optimizasyon parçayı istediği yöne çevirir (düz renk malzeme) — en az fire

Yerleşim: MaxRects (boş dikdörtgenler) sezgiseli; birkaç sıralama ve ölçüt denenir, en az plaka veren seçilir.
Testere payı parçalar arasına, kenar temizleme payı levhanın dört kenarına uygulanır. Bu bir tahmindir:
ebatlama makinesinin kendi optimizasyonu (giyotin kesim sırası, şerit yönü) farklı sonuç verebilir.
"""
import itertools

YONLER = (("suyuna", "Suyuna (desen boyuna)"), ("sofrasina", "Sofrasına (desen enine)"), ("serbest", "Serbest (döndürülebilir)"))
VARSAYILAN_LEVHALAR = [{"ad": "3660 × 1830", "boy": 3660, "en": 1830}, {"ad": "2800 × 2100", "boy": 2800, "en": 2100}]
VARSAYILAN_AYAR = {"testere": 4.0, "kenar": 10.0}
EN_COK_PARCA = 4000


def ayar_dogrula(ham):
    """Yönetici ayarı: levhalar + testere / kenar payı."""
    ham = ham or {}
    levhalar = []
    for l in ham.get("levhalar") or VARSAYILAN_LEVHALAR:
        try:
            boy, en = float(l["boy"]), float(l["en"])
        except (KeyError, TypeError, ValueError):
            continue
        if 500 <= en <= 6000 and 500 <= boy <= 6000:
            boy, en = max(boy, en), min(boy, en)
            levhalar.append({"ad": (str(l.get("ad") or "").strip() or f"{boy:g} × {en:g}")[:40], "boy": boy, "en": en})
    def sayi(k, a, b):
        try:
            return max(a, min(b, float(str(ham.get(k, VARSAYILAN_AYAR[k])).replace(",", "."))))
        except ValueError:
            return VARSAYILAN_AYAR[k]
    return {"levhalar": levhalar or [dict(l) for l in VARSAYILAN_LEVHALAR], "testere": sayi("testere", 0, 10), "kenar": sayi("kenar", 0, 50)}


# ── MaxRects ────────────────────────────────────────────────────────────────
class _Plaka:
    def __init__(self, W, H):
        self.bos = [(0.0, 0.0, W, H)]
        self.yer = []

    def en_iyi(self, w, h, olcut):
        """(puan, x, y) — sığmıyorsa None. olcut: 'kisa' (kısa kenar artığı) | 'alan' (alan artığı) | 'sol' (sol-alt)."""
        iyi = None
        for x, y, fw, fh in self.bos:
            if w <= fw + 1e-6 and h <= fh + 1e-6:
                if olcut == "kisa":
                    p = (min(fw - w, fh - h), max(fw - w, fh - h))
                elif olcut == "alan":
                    p = (fw * fh - w * h, min(fw - w, fh - h))
                else:
                    p = (y, x)
                if iyi is None or p < iyi[0]:
                    iyi = (p, x, y)
        return iyi

    def koy(self, x, y, w, h):
        yeni = []
        for fx, fy, fw, fh in self.bos:
            if x >= fx + fw - 1e-6 or x + w <= fx + 1e-6 or y >= fy + fh - 1e-6 or y + h <= fy + 1e-6:
                yeni.append((fx, fy, fw, fh))
                continue
            if x > fx + 1e-6:
                yeni.append((fx, fy, x - fx, fh))
            if x + w < fx + fw - 1e-6:
                yeni.append((x + w, fy, fx + fw - x - w, fh))
            if y > fy + 1e-6:
                yeni.append((fx, fy, fw, y - fy))
            if y + h < fy + fh - 1e-6:
                yeni.append((fx, y + h, fw, fy + fh - y - h))
        # başka bir boşluğun içinde kalanları at
        yeni = [r for r in yeni if r[2] > 1 and r[3] > 1]
        yeni.sort(key=lambda r: -(r[2] * r[3]))
        tut = []
        for r in yeni:
            if not any(r[0] >= t[0] - 1e-6 and r[1] >= t[1] - 1e-6 and r[0] + r[2] <= t[0] + t[2] + 1e-6
                       and r[1] + r[3] <= t[1] + t[3] + 1e-6 for t in tut):
                tut.append(r)
        self.bos = tut


def _dene(parcalar, W, H, yon, sira, olcut):
    plakalar = []
    for p in sorted(parcalar, key=sira):
        secenek = []
        if yon in ("suyuna", "serbest"):
            secenek.append((p["w"], p["h"], False))
        if yon in ("sofrasina", "serbest") and (yon == "sofrasina" or abs(p["w"] - p["h"]) > 0.5):
            secenek.append((p["h"], p["w"], True))
        iyi = None
        for i, pl in enumerate(plakalar):
            for w, h, don in secenek:
                e = pl.en_iyi(w, h, olcut)
                if e and (iyi is None or (i, e[0]) < (iyi[0], iyi[1])):
                    iyi = (i, e[0], e[1], e[2], w, h, don)
            if iyi:
                break                          # ilk sığdığı plaka (önce eski plakalar dolar)
        if not iyi:
            pl = _Plaka(W, H)
            plakalar.append(pl)
            for w, h, don in secenek:
                e = pl.en_iyi(w, h, olcut)
                if e and (iyi is None or e[0] < iyi[1]):
                    iyi = (len(plakalar) - 1, e[0], e[1], e[2], w, h, don)
            if not iyi:
                return None
        i, _puan, x, y, w, h, don = iyi
        plakalar[i].koy(x, y, w, h)
        plakalar[i].yer.append((p, x, y, w, h, don))
    return plakalar


def yerlestir(parcalar, levha, yon="suyuna", testere=4.0, kenar=10.0):
    """parcalar: [{"boy", "en", "adet", "ad", ...}] → {"plakalar": [...], "sigmayan": [...], ...}.
    Plaka koordinatı mm: x levhanın boyu, y eni yönünde; parça kutusu testere payı HARİÇ net ölçüdür."""
    L, E = float(levha["boy"]), float(levha["en"])
    W, H = L - 2 * kenar + testere, E - 2 * kenar + testere         # son parçanın payı taşabilir
    tek, sigmayan = [], []
    for p in parcalar:
        boy, en, adet = float(p["boy"]), float(p["en"]), int(p.get("adet") or 1)
        w, h = boy + testere, en + testere
        sigar = ((yon in ("suyuna", "serbest") and w <= W + 1e-6 and h <= H + 1e-6)
                 or (yon in ("sofrasina", "serbest") and h <= W + 1e-6 and w <= H + 1e-6))
        if not sigar:
            sigmayan.append({**p, "adet": adet})
            continue
        for _ in range(adet):
            tek.append({"w": w, "h": h, "boy": boy, "en": en, "ad": p.get("ad", ""), "kaynak": p.get("kaynak", "")})
    tek = tek[:EN_COK_PARCA]
    iyi = None
    siralar = (lambda p: (-p["w"] * p["h"], -p["w"]), lambda p: (-max(p["w"], p["h"]), -min(p["w"], p["h"])),
               lambda p: (-p["h"], -p["w"]), lambda p: (-p["w"], -p["h"]))
    # serbest: sabit yönler de denenir (döndürme serbestken sonuç sabit yönden kötü olamaz)
    yonler = (yon,) if yon != "serbest" else ("serbest", "suyuna", "sofrasina")
    for dy, sira, olcut in itertools.product(yonler, siralar, ("kisa", "alan", "sol")):
        if len(tek) > 600 and olcut != "kisa":      # çok parçada tek ölçüt (süre)
            continue
        r = _dene(tek, W, H, dy, sira, olcut)
        if r is None:
            continue
        son = sum(w * h for _p, _x, _y, w, h, _d in r[-1].yer) if r else 0
        puan = (len(r), son)
        if iyi is None or puan < iyi[0]:
            iyi = (puan, r)
    plakalar = []
    for pl in (iyi[1] if iyi else []):
        yer = [{"x": round(x + kenar, 1), "y": round(y + kenar, 1), "w": round(w - testere, 1), "h": round(h - testere, 1),
                "don": don, "ad": p["ad"], "boy": p["boy"], "en": p["en"], "kaynak": p["kaynak"]} for p, x, y, w, h, don in pl.yer]
        plakalar.append({"parcalar": yer, "doluluk": round(100 * sum(q["w"] * q["h"] for q in yer) / (L * E), 1)})
    net = sum(q["w"] * q["h"] for pl in plakalar for q in pl["parcalar"]) / 1e6
    return {"plakalar": plakalar, "sigmayan": sigmayan, "plaka_sayisi": len(plakalar), "parca_adet": len(tek),
            "net_m2": round(net, 2), "levha_m2": round(len(plakalar) * L * E / 1e6, 2),
            "fire": round(100 * (1 - net / (len(plakalar) * L * E / 1e6)), 1) if plakalar else 0.0}


def plaka_svg(pl, levha, renk="#0f766e"):
    L, E = levha["boy"], levha["en"]
    fs = L / 60
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {L:g} {E:g}" class="w-full h-auto bg-white border border-slate-300">']
    for q in pl["parcalar"]:
        s.append(f'<g><title>{_e(q["ad"])} · {q["boy"]:g} × {q["en"]:g}{" · döndürüldü" if q["don"] else ""}</title>'
                 f'<rect x="{q["x"]:g}" y="{q["y"]:g}" width="{q["w"]:g}" height="{q["h"]:g}" fill="{renk}" fill-opacity=".22" stroke="{renk}" stroke-width="{fs / 8:g}"/>')
        if q["w"] > fs * 5 and q["h"] > fs * 1.6:
            s.append(f'<text x="{q["x"] + q["w"] / 2:g}" y="{q["y"] + q["h"] / 2 + fs * .35:g}" font-size="{min(fs, q["h"] * .5):g}" text-anchor="middle" fill="#0f172a">{q["boy"]:g}×{q["en"]:g}</text>')
        s.append("</g>")
    s.append("</svg>")
    return "".join(s)


def _e(m):
    return str(m).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
