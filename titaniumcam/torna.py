"""Torna: DXF kesitinden döner parça.

Akış: dxf_oku (çizimdeki eğriler) → profil_cikar (dönme ekseni + yarıçap profili) → takim_yolu (kaba pasolar,
yarı finiş, finiş) → nc_yaz (makine kodu). Hepsi saf hesaptır; kayıt ve sayfalar routers/torna.py'dedir.

İç koordinat: z eksen boyunca (0 = ayna tarafı, boy = punta / serbest uç), x yarıçap; birim mm.

Profil, çizimin dış zarfıdır: her z için eksene en uzak nokta. Bu yüzden kapalı kontur, yarım ya da tam kesit,
eksen çizgisi aynı sonucu verir; takımın giremeyeceği iç oyuklar (alttan kesme) profilde yer almaz.

Takım: uç yarıçapı + iki yan açı (radyal doğrultudan; 0 = dik yan). Uç yolu, takımın hiçbir noktası profile
girmeyecek şekilde hesaplanır; takımın sığmadığı yerde malzeme kalır ve kalan en büyük pay bildirilir.
"""
import bisect
import math
import re

import numpy as np

DXF_EN_COK = 5 * 1024 * 1024
NOKTA_EN_COK = 400_000
KIRIS_PAYI = 0.004          # yay / eğri → doğru parçaları: en büyük sapma (mm)
BIRIMLER = {"mm": 1.0, "cm": 10.0, "inch": 25.4, "m": 1000.0}
EKSEN_MODLARI = ("oto", "sifir", "alt", "ust", "orta", "deger")


class TornaHatasi(Exception):
    """Kullanıcıya gösterilecek hata."""


# ───────────────────────────── DXF ─────────────────────────────

def _yay(mx, my, r, a0, a1):
    """Merkez, yarıçap, başlangıç → bitiş açısı (radyan, işaretli süpürme) → noktalar."""
    sup = a1 - a0
    adim = 2 * math.acos(max(-1.0, min(1.0, 1 - KIRIS_PAYI / r))) if r > KIRIS_PAYI else math.radians(10)
    adim = max(math.radians(0.2), min(math.radians(10), adim))
    n = max(2, int(math.ceil(abs(sup) / adim)))
    return [(mx + r * math.cos(a0 + sup * k / n), my + r * math.sin(a0 + sup * k / n)) for k in range(n + 1)]


def _bombe(p1, p2, b):
    """Çoklu çizgi köşesindeki bombe (bulge = tan(açı/4)) → p1'den p2'ye yay noktaları."""
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    c = math.hypot(dx, dy)
    if abs(b) < 1e-9 or c < 1e-12:
        return [p1, p2]
    aci = 4 * math.atan(b)
    h = (c / 2) / math.tan(aci / 2)
    mx, my = (p1[0] + p2[0]) / 2 - dy / c * h, (p1[1] + p2[1]) / 2 + dx / c * h
    a0 = math.atan2(p1[1] - my, p1[0] - mx)
    out = _yay(mx, my, math.hypot(p1[0] - mx, p1[1] - my), a0, a0 + aci)
    out[0], out[-1] = p1, p2
    return out


def _cokgen(kose, kapali):
    """[(x, y, bombe)] → noktalar."""
    if kapali and len(kose) > 1:
        kose = kose + [kose[0]]
    out = []
    for i in range(len(kose) - 1):
        p = _bombe(kose[i][:2], kose[i + 1][:2], kose[i][2])
        out += p if not out else p[1:]
    return out


def _spline(derece, dugum, kontrol, agirlik):
    """B-spline (gerekirse ağırlıklı) → noktalar (de Boor)."""
    m, p = len(kontrol), max(1, derece)
    if m < 2:
        return []
    p = min(p, m - 1)
    if len(dugum) != m + p + 1:            # düğüm yoksa / tutarsızsa: uçlara oturan düzgün düğüm
        dugum = [0.0] * (p + 1) + [float(i) for i in range(1, m - p)] + [float(m - p)] * (p + 1)
    if len(agirlik) != m:
        agirlik = [1.0] * m
    u0, u1 = dugum[p], dugum[m]
    if u1 <= u0:
        return list(kontrol)
    n = min(2000, max(16, 16 * (m - p)))
    out = []
    for k in range(n + 1):
        u = u0 + (u1 - u0) * k / n
        s = min(m - 1, max(p, bisect.bisect_right(dugum, u) - 1))
        while s > p and dugum[s] >= u1:     # son parametrede boş aralığa düşme
            s -= 1
        d = [(kontrol[i][0] * agirlik[i], kontrol[i][1] * agirlik[i], agirlik[i]) for i in range(s - p, s + 1)]
        for r in range(1, p + 1):
            for j in range(p, r - 1, -1):
                i = s - p + j
                payda = dugum[i + p - r + 1] - dugum[i]
                a = (u - dugum[i]) / payda if payda else 0.0
                d[j] = tuple((1 - a) * d[j - 1][q] + a * d[j][q] for q in range(3))
        w = d[p][2] or 1.0
        out.append((d[p][0] / w, d[p][1] / w))
    return out


def _sayi(v):
    try:
        x = float(v)
    except ValueError:
        return 0.0
    return x if math.isfinite(x) else 0.0


def dxf_oku(veri):
    """ASCII DXF → {"egriler": [{"katman", "eksen", "nokta": [(x, y)…]}], "birim", "katmanlar", "atlanan"}.

    Okunanlar: LINE, ARC, CIRCLE, LWPOLYLINE, POLYLINE, SPLINE, ELLIPSE. Yazı, ölçü, tarama ve blok (INSERT) atlanır.
    """
    if len(veri) > DXF_EN_COK:
        raise TornaHatasi("DXF en çok 5 MB olabilir")
    if veri[:18] == b"AutoCAD Binary DXF":
        raise TornaHatasi("İkili (binary) DXF okunamıyor; çizimi ASCII DXF olarak kaydedin")
    if veri[:4] in (b"AC10", b"AC1."):
        raise TornaHatasi("Bu bir DWG dosyası; çizimi DXF olarak kaydedip yükleyin")
    metin = None
    for kod in ("utf-8", "cp1254", "latin-1"):
        try:
            metin = veri.decode(kod)
            break
        except UnicodeDecodeError:
            continue
    s = metin.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    ciftler = []
    for i in range(0, len(s) - 1, 2):
        k = s[i].strip()
        if not re.fullmatch(r"-?\d+", k):
            if not k and not "".join(s[i:]).strip():
                break
            raise TornaHatasi(f"DXF biçimi bozuk ({i + 1}. satır)")
        ciftler.append((int(k), s[i + 1].strip()))
    if not any(k == 0 and v == "SECTION" for k, v in ciftler[:2000]):
        raise TornaHatasi("Dosya DXF değil")

    birim, olcu_ingiliz, katman_cizgi = "", False, {}
    varliklar, bolum, e = [], "", None
    i = 0
    while i < len(ciftler):
        k, v = ciftler[i]
        if k == 0 and v == "SECTION" and i + 1 < len(ciftler):
            bolum = ciftler[i + 1][1].upper()
            i += 2
            continue
        if k == 0 and v == "ENDSEC":
            bolum, e = "", None
        elif bolum == "HEADER" and k == 9 and i + 1 < len(ciftler):
            if v == "$INSUNITS":
                birim = {1: "inch", 4: "mm", 5: "cm", 6: "m"}.get(int(_sayi(ciftler[i + 1][1])), "")
            elif v == "$MEASUREMENT":
                olcu_ingiliz = int(_sayi(ciftler[i + 1][1])) == 0
        elif bolum == "TABLES" and k == 0 and v == "LAYER":
            ad = cizgi = ""
            j = i + 1
            while j < len(ciftler) and ciftler[j][0] != 0:
                if ciftler[j][0] == 2:
                    ad = ciftler[j][1]
                elif ciftler[j][0] == 6:
                    cizgi = ciftler[j][1]
                j += 1
            katman_cizgi[ad] = cizgi
        elif bolum == "ENTITIES":
            if k == 0:
                e = [v.upper()]
                varliklar.append(e)
                if len(varliklar) > 60000:
                    raise TornaHatasi("Çizimde çok fazla öğe var")
            elif e is not None:
                e.append((k, v))
        i += 1

    egriler, atlanan, katmanlar = [], {}, {}
    toplam = 0

    def ekle(nokta, katman, cizgi):
        nonlocal toplam
        nokta = [p for j, p in enumerate(nokta) if j == 0 or p != nokta[j - 1]]
        if len(nokta) < 2:
            return
        toplam += len(nokta)
        if toplam > NOKTA_EN_COK:
            raise TornaHatasi("Çizim çok ayrıntılı (nokta sayısı sınırı aşıldı)")
        c = (cizgi or katman_cizgi.get(katman, "")).upper()
        eksen = "CENTER" in c or "DASHDOT" in c or bool(re.search(r"eksen|merkez|center|centre|axis", katman, re.I))
        egriler.append({"katman": katman, "eksen": eksen, "nokta": nokta})
        katmanlar[katman] = katmanlar.get(katman, 0) + 1

    cok = None                                # eski tip POLYLINE: köşeler ayrı VERTEX öğeleridir
    for e in varliklar:
        tur, g = e[0], e[1:]
        al = lambda kod, vars=0.0: next((_sayi(v) for k, v in g if k == kod), vars)   # noqa: E731
        katman = next((v for k, v in g if k == 8), "0")[:60]
        cizgi = next((v for k, v in g if k == 6), "")
        ayna = -1.0 if al(230, 1.0) < 0 else 1.0        # ters çevrilmiş çizim düzlemi: x aynalanır
        if tur == "VERTEX" and cok is not None:
            cok["kose"].append((al(10) * cok["ayna"], al(20), al(42) * cok["ayna"]))
            continue
        if tur == "SEQEND" and cok is not None:
            ekle(_cokgen(cok["kose"], cok["kapali"]), cok["katman"], cok["cizgi"])
            cok = None
            continue
        cok = None
        if int(al(67)) == 1:                  # kâğıt düzlemi (pafta) öğesi
            continue
        if tur == "LINE":
            ekle([(al(10), al(20)), (al(11), al(21))], katman, cizgi)
        elif tur in ("ARC", "CIRCLE"):
            r = al(40)
            if r <= 0:
                continue
            a0, a1 = (math.radians(al(50)), math.radians(al(51))) if tur == "ARC" else (0.0, 2 * math.pi)
            if a1 <= a0:
                a1 += 2 * math.pi
            ekle([(x * ayna, y) for x, y in _yay(al(10), al(20), r, a0, a1)], katman, cizgi)
        elif tur == "LWPOLYLINE":
            kose = []
            for k, v in g:
                if k == 10:
                    kose.append([_sayi(v) * ayna, 0.0, 0.0])
                elif k == 20 and kose:
                    kose[-1][1] = _sayi(v)
                elif k == 42 and kose:
                    kose[-1][2] = _sayi(v) * ayna
            ekle(_cokgen([tuple(p) for p in kose], int(al(70)) & 1), katman, cizgi)
        elif tur == "POLYLINE":
            bayrak = int(al(70))
            if not bayrak & (16 | 64):        # ağ / çok yüzlü değil
                cok = {"kose": [], "kapali": bayrak & 1, "katman": katman, "cizgi": cizgi, "ayna": ayna}
        elif tur == "SPLINE":
            xs = [_sayi(v) for k, v in g if k == 10]
            ys = [_sayi(v) for k, v in g if k == 20]
            kontrol = list(zip(xs, ys))
            if len(kontrol) >= 2:
                ekle(_spline(int(al(71, 3)), [_sayi(v) for k, v in g if k == 40], kontrol, [_sayi(v) for k, v in g if k == 41]), katman, cizgi)
            else:                             # yalnız geçiş noktaları verilmiş
                ekle(list(zip([_sayi(v) for k, v in g if k == 11], [_sayi(v) for k, v in g if k == 21])), katman, cizgi)
        elif tur == "ELLIPSE":
            ax, ay, oran = al(11), al(21), al(40, 1.0)
            t0, t1 = al(41, 0.0), al(42, 2 * math.pi)
            if t1 <= t0:
                t1 += 2 * math.pi
            n = max(8, int(math.ceil((t1 - t0) / math.radians(2))))
            ekle([((al(10) + math.cos(t) * ax - math.sin(t) * oran * ay) * ayna, al(20) + math.cos(t) * ay + math.sin(t) * oran * ax)
                  for t in (t0 + (t1 - t0) * q / n for q in range(n + 1))], katman, cizgi)
        else:
            atlanan[tur] = atlanan.get(tur, 0) + 1
    if not egriler:
        raise TornaHatasi("Çizimde okunabilir çizgi ya da yay yok" + (" (bloklar okunmaz; çizimi patlatıp yeniden kaydedin)" if atlanan.get("INSERT") else ""))
    return {"egriler": egriler, "birim": birim or ("inch" if olcu_ingiliz and not birim else ""),
            "katmanlar": sorted(katmanlar.items()), "atlanan": atlanan}


# ───────────────────────────── Profil ─────────────────────────────

def sadelestir(nokta, pay):
    """Douglas–Peucker: doğrudan en çok `pay` kadar sapan noktaları atar."""
    n = len(nokta)
    if n < 3:
        return list(nokta)
    tut = [False] * n
    tut[0] = tut[-1] = True
    yigin = [(0, n - 1)]
    while yigin:
        a, b = yigin.pop()
        if b - a < 2:
            continue
        (x1, y1), (x2, y2) = nokta[a], nokta[b]
        dx, dy = x2 - x1, y2 - y1
        boy = math.hypot(dx, dy)
        en, ei = -1.0, -1
        for i in range(a + 1, b):
            px, py = nokta[i]
            d = abs(dy * (px - x1) - dx * (py - y1)) / boy if boy > 1e-12 else math.hypot(px - x1, py - y1)
            if d > en:
                en, ei = d, i
        if en > pay:
            tut[ei] = True
            yigin += [(a, ei), (ei, b)]
    return [p for p, t in zip(nokta, tut) if t]


def _ust_alt(egriler, zs):
    """Her örnek z için çizimin en üst ve en alt radyal değeri (çizgi yoksa nan)."""
    ust = np.full(len(zs), -np.inf)
    alt = np.full(len(zs), np.inf)
    for e in egriler:
        p = e
        for (z1, r1), (z2, r2) in zip(p, p[1:]):
            if z2 < z1:
                z1, r1, z2, r2 = z2, r2, z1, r1
            i0, i1 = np.searchsorted(zs, z1, "left"), np.searchsorted(zs, z2, "right")
            if i1 <= i0:
                continue
            if z2 - z1 < 1e-12:
                hi, lo = max(r1, r2), min(r1, r2)
            else:
                hi = lo = r1 + (zs[i0:i1] - z1) * ((r2 - r1) / (z2 - z1))
            ust[i0:i1] = np.maximum(ust[i0:i1], hi)
            alt[i0:i1] = np.minimum(alt[i0:i1], lo)
    bos = ~np.isfinite(ust)
    ust[bos] = np.nan
    alt[bos] = np.nan
    return ust, alt


def profil_cikar(cizim, yon="oto", eksen="oto", eksen_deger=0.0, birim="", ters=False, kapali_katmanlar=()):
    """Çizim → dönme ekseni ve yarıçap profili.

    yon: "yatay" (eksen çizimde yatay) | "dikey" | "oto" (uzun kenar eksendir)
    eksen: "oto" | "sifir" (çizimin 0 hizası) | "alt" | "ust" | "orta" (tam kesit) | "deger" (eksen_deger, çizim biriminde)
    Dönen: {"profil": [(z, r)…], "boy", "cap", "cap_en_kucuk", "eksen_kural", "egriler" (aynı koordinatta), "uyarilar"}
    """
    olcek = BIRIMLER.get(birim) or BIRIMLER.get(cizim.get("birim") or "", 1.0)
    kapali = set(kapali_katmanlar or ())
    secili = [e for e in cizim["egriler"] if e["katman"] not in kapali]
    if not secili:
        raise TornaHatasi("Açık katmanlarda çizgi yok")
    xs = [p[0] for e in secili for p in e["nokta"]]
    ys = [p[1] for e in secili for p in e["nokta"]]
    if yon not in ("yatay", "dikey"):
        yon = "yatay" if max(xs) - min(xs) >= max(ys) - min(ys) else "dikey"
    cevir = (lambda p: (p[0] * olcek, p[1] * olcek)) if yon == "yatay" else (lambda p: (p[1] * olcek, p[0] * olcek))
    egri = [[cevir(p) for p in e["nokta"]] for e in secili]
    eksenler = [g for g, e in zip(egri, secili) if e["eksen"]]
    zmin, zmax = min(p[0] for g in egri for p in g), max(p[0] for g in egri for p in g)
    rmin, rmax = min(p[1] for g in egri for p in g), max(p[1] for g in egri for p in g)
    L, H = zmax - zmin, rmax - rmin
    if L < 1 or H <= 0:
        raise TornaHatasi("Çizim çok küçük: kesitin boyu 1 mm'den kısa (birimi kontrol edin)")
    if L > 6000 or H > 3000:
        raise TornaHatasi(f"Çizim çok büyük ({L:.0f} × {H:.0f} mm); birimi kontrol edin")

    n = int(min(20000, max(400, math.ceil(L / 0.05))))
    kose = sorted({p[0] for g in egri for p in g})
    eps = 1e-5
    ek = [z + d for z in kose for d in (-eps, 0.0, eps)] if len(kose) <= 30000 else []
    zs = np.unique(np.clip(np.concatenate([zmin + L * np.arange(n + 1) / n, ek, [zmax]]), zmin, zmax))
    ust, alt = _ust_alt(egri, zs)
    dolu = np.isfinite(ust)
    uyari = []

    pay = max(1e-6, 0.004 * H)
    kural = ""
    if eksen == "oto":
        yatay_eksen = [g for g in eksenler if abs(g[0][1] - g[-1][1]) <= pay and abs(g[0][0] - g[-1][0]) > 0.3 * L]
        u, a = ust[dolu], alt[dolu]
        simetrik = lambda m: np.mean(np.abs(u + a - 2 * m) <= 4 * pay) > 0.9     # noqa: E731
        if yatay_eksen:
            r0, kural = yatay_eksen[0][0][1], "çizimdeki eksen çizgisi"
        elif abs(rmin) <= pay or abs(rmax) <= pay:
            r0, kural = 0.0, "çizimin sıfır hizası (yarım kesit)"
        elif rmin < 0 < rmax and simetrik(0.0):
            r0, kural = 0.0, "çizimin sıfır hizası (tam kesit)"
        elif simetrik((rmin + rmax) / 2):
            r0, kural = (rmin + rmax) / 2, "çizimin ortası (tam kesit)"
        elif np.mean(np.abs(a - rmin) <= pay) > 0.9:
            r0, kural = rmin, "çizimin alt kenarı"
        elif np.mean(np.abs(u - rmax) <= pay) > 0.9:
            r0, kural = rmax, "çizimin üst kenarı"
        elif rmin > 0 or rmax < 0:
            r0, kural = 0.0, "çizimin sıfır hizası (yalnız profil çizilmiş)"
            uyari.append("Eksen çizimden kesin anlaşılamadı; çizimin sıfır hizası eksen kabul edildi. Çap yanlışsa \"Eksen\" ayarını değiştirin.")
        else:
            r0, kural = rmin, "çizimin alt kenarı"
            uyari.append("Eksen çizimden kesin anlaşılamadı; alt kenar eksen kabul edildi. Çap yanlışsa \"Eksen\" ayarını değiştirin.")
    else:
        r0 = {"sifir": 0.0, "alt": rmin, "ust": rmax, "orta": (rmin + rmax) / 2}.get(eksen, _sayi(eksen_deger) * olcek)
        kural = {"sifir": "çizimin sıfır hizası", "alt": "çizimin alt kenarı", "ust": "çizimin üst kenarı", "orta": "çizimin ortası"}.get(eksen, "elle girilen değer")

    R = np.maximum(ust - r0, r0 - alt)
    bos = ~dolu
    if bos.any():                             # çizimde kopukluk: komşulardan doldur
        gen = np.diff(zs, prepend=zs[0])[bos].sum()
        R[bos] = np.interp(zs[bos], zs[dolu], R[dolu])
        if gen > 0.5:
            uyari.append(f"Çizimde yaklaşık {gen:.1f} mm'lik kopukluk var; aradaki kısım düz birleştirildi.")
    # tek başına duran dik çizgi (ölçü uzantısı vb.) profilde kalınlıksız kanat yapmasın
    ic = np.arange(1, len(R) - 1)
    komsu = np.maximum(R[ic - 1], R[ic + 1])
    R[ic] = np.where(R[ic] > komsu + pay, komsu, R[ic])
    # eksen çizgisinin parçadan taşan uçları
    var = np.nonzero(R > 1e-4)[0]
    if not len(var):
        raise TornaHatasi("Profil bulunamadı: çizim eksenin üzerinde kalıyor. \"Eksen\" ayarını değiştirin.")
    i0, i1 = int(var[0]), int(var[-1])
    # uç sivri bitiyorsa (koni) sıfır çaplı noktayı da al; dik alın yüzeyinde alma
    if i0 > 0 and R[i0] - R[i0 - 1] <= max(0.02, 20 * (zs[i0] - zs[i0 - 1])):
        i0 -= 1
    if i1 < len(R) - 1 and R[i1] - R[i1 + 1] <= max(0.02, 20 * (zs[i1 + 1] - zs[i1])):
        i1 += 1
    zs, R = zs[i0:i1 + 1], R[i0:i1 + 1]
    z0, boy = float(zs[0]), float(zs[-1] - zs[0])
    if boy < 1:
        raise TornaHatasi("Profil 1 mm'den kısa")
    nokta = [(round(float(z - z0), 4), round(float(max(0.0, r)), 4)) for z, r in zip(zs, R)]
    nokta = [p for i, p in enumerate(nokta) if i == 0 or p != nokta[i - 1]]
    nokta = sadelestir(nokta, 0.003)
    don = (lambda z: round(boy - (z - z0), 4)) if ters else (lambda z: round(z - z0, 4))
    if ters:
        nokta = [(round(boy - z, 4), r) for z, r in reversed(nokta)]
    cap = 2 * max(r for _z, r in nokta)
    if cizim.get("atlanan", {}).get("INSERT"):
        uyari.append("Çizimdeki bloklar okunmadı; eksik görünüyorsa çizimi patlatıp (explode) yeniden kaydedin.")
    return {"profil": nokta, "boy": round(boy, 3), "cap": round(cap, 3), "cap_en_kucuk": round(2 * min(r for _z, r in nokta), 3),
            "yon": yon, "eksen_kural": kural, "olcek": olcek,
            "egriler": [{"eksen": e["eksen"], "nokta": [(don(z), round(r - r0, 4)) for z, r in sadelestir(g, 0.02)]} for g, e in zip(egri, secili)],
            "uyarilar": uyari}


# ───────────────────────────── Takım ve takım yolu ─────────────────────────────

VARSAYILAN = {
    # çizim
    "yon": "oto", "eksen": "oto", "eksen_deger": 0.0, "birim": "", "ters": False, "kapali_katmanlar": [],
    # kütük
    "kutuk_cap": 0.0,          # 0: en büyük çap + kutuk_pay
    "kutuk_pay": 2.0,
    "ayna_payi": 20.0,         # parçanın ucu ile ayna çeneleri arasındaki kütük boyu
    # takım: uç yarıçapı ve yan açıları (radyal doğrultudan, derece; 0 = dik yan)
    "uc_yaricap": 1.5, "yan_ayna": 30.0, "yan_punta": 30.0,
    # kesme
    "paso": 3.0, "finis_pay": 0.5, "ilerleme_kaba": 800.0, "ilerleme_finis": 400.0, "ilerleme_dalma": 200.0, "hizli": 5000.0,
    "devir": 1500, "guvenli_x": 5.0, "guvenli_z": 5.0, "nokta_payi": 0.01,
    # NC biçimi
    "cap_modu": True, "z_sifir": "punta", "z_yon": 1, "x_yon": 1, "harf_boyuna": "Z", "harf_radyal": "X",
    "ondalik": 3, "satir_no": False, "yorum": True,
    "baslik": "G21 G90 G94\nT0101\nM03 S{devir}", "bitis": "M05\nM30",
}
_SINIR = {"eksen_deger": (-1e5, 1e5), "kutuk_cap": (0, 2000), "kutuk_pay": (0, 200), "ayna_payi": (0, 1000), "uc_yaricap": (0, 50), "yan_ayna": (0, 85), "yan_punta": (0, 85),
          "paso": (0.05, 100), "finis_pay": (0, 20), "ilerleme_kaba": (1, 100000), "ilerleme_finis": (1, 100000), "ilerleme_dalma": (1, 100000),
          "hizli": (1, 200000), "devir": (0, 100000), "guvenli_x": (0.5, 500), "guvenli_z": (0.5, 500), "nokta_payi": (0.001, 1), "ondalik": (1, 5)}


def ayar_temizle(f, taban=None):
    """Formdan / kayıttan gelen ayarları tür ve sınır denetimiyle VARSAYILAN biçimine getirir."""
    a = dict(VARSAYILAN, **(taban or {}))
    f = f or {}
    for k, v in VARSAYILAN.items():
        if k not in f:
            continue
        g = f[k]
        if isinstance(v, bool):
            a[k] = g in (True, 1, "1", "true", "on")
        elif k in ("z_yon", "x_yon"):
            a[k] = -1 if str(g).strip() in ("-1", "-1.0") else 1
        elif isinstance(v, (int, float)):
            try:
                x = float(str(g).replace(",", "."))
            except ValueError:
                continue
            if not math.isfinite(x):
                continue
            lo, hi = _SINIR[k]
            x = max(lo, min(hi, x))
            a[k] = int(round(x)) if isinstance(v, int) else x
        elif k == "kapali_katmanlar":
            a[k] = [str(x)[:60] for x in (g if isinstance(g, (list, tuple)) else [])][:200]
        elif k in ("baslik", "bitis"):
            a[k] = "\n".join(re.sub(r"[^\x20-\x7e]", "", s).rstrip()[:120] for s in str(g).replace("\r", "").split("\n")[:40])
        elif k in ("harf_boyuna", "harf_radyal"):
            a[k] = g if g in ("X", "Y", "Z", "U", "W", "A", "B", "C") else v
        else:
            a[k] = g if g in {"yon": ("oto", "yatay", "dikey"), "eksen": EKSEN_MODLARI, "birim": ("",) + tuple(BIRIMLER),
                              "z_sifir": ("punta", "ayna")}[k] else v
    if a["harf_boyuna"] == a["harf_radyal"]:
        a["harf_boyuna"], a["harf_radyal"] = "Z", "X"
    return a


def takim_bicimi(dz, r, yan_ayna, yan_punta):
    """Ucun en alt noktasından dz kadar yanda takım yüzeyinin yüksekliği (dz < 0: ayna tarafı). Takımın olmadığı yerde inf."""
    dz = np.asarray(dz, dtype=float)
    out = np.empty_like(dz)
    for taraf, aci in ((dz < 0, yan_ayna), (dz >= 0, yan_punta)):
        b = math.radians(aci)
        d = np.abs(dz[taraf])
        d0, h0 = r * math.cos(b), r * (1 - math.sin(b))
        daire = r - np.sqrt(np.maximum(0.0, r * r - np.minimum(d, r) ** 2))
        yan = h0 + (d - d0) / math.tan(b) if b > 1e-6 else np.full_like(d, np.inf)
        out[taraf] = np.where(d <= d0 + 1e-12, daire, yan)
    return out


def _pencere(r, aci, yukseklik, boy):
    b = math.radians(aci)
    d0, h0 = r * math.cos(b), r * (1 - math.sin(b))
    return min(boy, d0 + max(0.0, yukseklik - h0) * math.tan(b)) if b > 1e-6 else r


def _kaymalar(a, h, aralik, n):
    """Takımın iki yanı için (örnek kayması k, o kaymadaki takım yüksekliği) dizileri."""
    out = []
    for isaret, aci in ((-1, a["yan_ayna"]), (1, a["yan_punta"])):
        k = np.arange(1, min(int(math.ceil(_pencere(a["uc_yaricap"], aci, aralik, n * h) / h)), n - 1) + 1)
        t = takim_bicimi(isaret * k * h, a["uc_yaricap"], a["yan_ayna"], a["yan_punta"])
        out.append([(int(kk), float(tt)) for kk, tt in zip(k, t) if math.isfinite(tt)])
    return out


def uc_yolu(p, h, a):
    """Profil örnekleri p (adım h) → takımın profile girmeden inebileceği en alt uç yarıçapı (her z için)."""
    ayna, punta = _kaymalar(a, h, float(p.max() - p.min()), len(p))
    c = p.copy()
    for k, t in ayna:                             # takımın ayna tarafındaki noktası z - k·h üzerinde
        np.maximum(c[k:], p[:-k] - t, out=c[k:])
        np.maximum(c[:k], p[0] - t, out=c[:k])    # parça ayna tarafında aynı çapta sürer
    for k, t in punta:
        np.maximum(c[:-k], p[k:] - t, out=c[:-k])
        np.maximum(c[-k:], p[-1] - t, out=c[-k:])
    return c


def _kesilen(c, h, a):
    """Uç c yolunu izlediğinde ortaya çıkan yüzey (takım biçiminin alt zarfı)."""
    ayna, punta = _kaymalar(a, h, float(c.max() - c.min()), len(c))
    s = c.copy()
    for k, t in ayna:                             # uç z'de iken takımın z - k·h üzerindeki noktası
        np.minimum(s[:-k], c[k:] + t, out=s[:-k])
    for k, t in punta:
        np.minimum(s[k:], c[:-k] + t, out=s[k:])
    return s


def _kalan(zg, s, p, h):
    """Kesilen yüzey s ile profil p arasında kalan malzemenin en büyük kalınlığı (profile dik uzaklık) ve yeri."""
    fark = s - p
    idx = np.nonzero(fark > 0.02)[0]
    if len(idx) > 4000:
        idx = idx[::len(idx) // 4000 + 1]
    en, ez = 0.0, 0.0
    for i in idx:
        k = int(fark[i] / h) + 1
        a, b = max(0, i - k), min(len(p), i + k + 1)
        m = float(np.sqrt((zg[a:b] - zg[i]) ** 2 + np.maximum(0.0, s[i] - p[a:b]) ** 2).min())
        if m > en:
            en, ez = m, float(zg[i])
    return en, ez


def takim_yolu(profil, ayar):
    """Profil + ayar → {"hareketler": [{"g", "z", "x", "f", "not"}], "kutuk_r", "sure_dk", "kalan", "uyarilar", …}.

    Sıra: kaba pasolar (kütükten içeri, eksene paralel; çukurlarda dalarak) → yarı finiş (finiş payı kadar dışarıdan
    profil boyunca) → finiş. Kesme yönü punta → ayna. Hızlı hareketler kütüğün dışındaki güvenli çapta yapılır.
    """
    a = ayar
    boy = profil[-1][0]
    pz = np.array([p[0] for p in profil], dtype=float)
    pr = np.array([p[1] for p in profil], dtype=float)
    for i in range(1, len(pz)):                   # dik omuz: aynı z'de iki nokta
        if pz[i] <= pz[i - 1]:
            pz[i] = pz[i - 1] + 1e-7
    n = int(min(40000, max(400, math.ceil(boy / 0.01))))      # 400 mm'ye kadar 0,01 mm adım
    h = boy / n
    zg = np.arange(n + 1) * h
    p = np.interp(zg, pz, pr)
    np.maximum.at(p, np.clip(np.rint(pz / h).astype(int), 0, n), pr)    # köşeler (omuz tepeleri) en yakın örnekte korunur

    r_en = float(p.max())
    kutuk_r = a["kutuk_cap"] / 2 if a["kutuk_cap"] > 0 else math.ceil((2 * r_en + a["kutuk_pay"]) * 2) / 4
    if kutuk_r < r_en - 1e-6:
        raise TornaHatasi(f"Kütük çapı ({2 * kutuk_r:g} mm) parçanın en büyük çapından ({2 * r_en:g} mm) küçük")
    uyari = []
    c = uc_yolu(p, h, a)                          # finiş: ucun izleyeceği yol
    fp = a["finis_pay"]
    ck = c + fp                                   # kaba / yarı finiş sınırı
    xg = kutuk_r + a["guvenli_x"]                 # hızlı hareket çapı
    zg_dis = boy + a["guvenli_z"]
    H = []

    def git(g, z, x, f=0.0, n_=""):
        if H and abs(H[-1]["z"] - z) < 1e-9 and abs(H[-1]["x"] - x) < 1e-9:
            return
        H.append({"g": g, "z": float(z), "x": float(x), "f": float(f if g else a["hizli"]), "not": n_})

    git(0, zg_dis, xg, n_="BASLANGIC")
    # kaba pasolar
    seviye, k = [], 1
    while kutuk_r - k * a["paso"] > float(ck.min()) + 1e-6:
        seviye.append(kutuk_r - k * a["paso"])
        k += 1
        if k > 5000:
            raise TornaHatasi("Paso derinliği çok küçük")
    ilk = True
    uc_r = kutuk_r                                # serbest uçta o an kalan yarıçap
    for x in seviye:
        m = ck <= x + 1e-9
        d = np.diff(np.concatenate([[0], m.astype(np.int8), [0]]))
        for i0, i1 in sorted(zip(np.nonzero(d == 1)[0], np.nonzero(d == -1)[0] - 1), reverse=True):
            za = zg[i0] if i0 == 0 else zg[i0] - h * (x - ck[i0]) / max(1e-12, ck[i0 - 1] - ck[i0])
            zb = zg[i1] if i1 == n else zg[i1] + h * (x - ck[i1]) / max(1e-12, ck[i1 + 1] - ck[i1])
            if zb - za < 0.3:
                continue
            onceki = min(kutuk_r, x + a["paso"])
            if i1 == n:                           # serbest uçtan girer: parçanın dışında çapa iner
                zb, uc_r = zg_dis, x
            git(0, zb, xg)                        # önceki pasonun 1 mm üstüne hızlı, sonra ilerlemeyle dal
            git(0, zb, onceki + 1.0, n_="KABA" if ilk else "")
            git(1, zb, x, a["ilerleme_dalma"])
            ilk = False
            git(1, za, x, a["ilerleme_kaba"])
            git(0, za, xg)

    def kontur(yol, f, ad):
        nk = sadelestir([(float(zg[i]), float(yol[i])) for i in range(n, -1, -1)], a["nokta_payi"])
        git(0, zg_dis, xg)
        git(0, zg_dis, max(nk[0][1], uc_r + 1.0), n_=ad)
        git(1, zg_dis, nk[0][1], a["ilerleme_dalma"])
        for z, x in nk:
            git(1, z, x, f)
        git(0, nk[-1][0], xg)

    if fp > 1e-9:
        kontur(ck, a["ilerleme_kaba"], "YARI FINIS")
        uc_r = min(uc_r, float(ck[n]))
    kontur(c, a["ilerleme_finis"], "FINIS")
    git(0, zg_dis, xg, n_="BITIS")

    kalan, kalan_z = _kalan(zg, _kesilen(c, h, a), p, h)
    if kalan > 0.45 * a["uc_yaricap"] + 0.05:   # iç köşede uç yarıçapının bıraktığı pay olağandır
        uyari.append(f"Takım her yere giremiyor: en çok {kalan:.2f} mm kalınlığında malzeme kalıyor (ayna tarafından {kalan_z:.1f} mm). "
                     "Daha küçük uç yarıçapı ya da daha dar yan açı deneyin.")
    tasma = _pencere(a["uc_yaricap"], a["yan_ayna"], kutuk_r - float(c[0]), 1e9)
    if tasma > a["ayna_payi"] + 1e-6:
        uyari.append(f"Takım, parçanın ayna tarafındaki ucundan {tasma:.1f} mm taşıyor; ayna payı {a['ayna_payi']:g} mm. "
                     "Kütüğü aynadan daha uzun bağlayın ya da ayna payını düzeltin.")
    sure = sum(math.hypot(b["z"] - q["z"], b["x"] - q["x"]) / b["f"] for q, b in zip(H, H[1:]))
    return {"hareketler": H, "kutuk_r": kutuk_r, "boy": boy, "guvenli_r": xg, "sure_dk": sure, "paso_sayisi": len(seviye),
            "kalan": kalan, "kalan_z": kalan_z, "ayna_tasma": float(tasma), "uc_yolu": sadelestir([(float(z), float(x)) for z, x in zip(zg, c)], 0.01),
            "uyarilar": uyari}


# ───────────────────────────── NC kodu ─────────────────────────────

def nc_yaz(yol, ayar, ad=""):
    """Takım yolu → NC metni. Her harekete çıktığı satırın sırası "satir" olarak yazılır (simülasyon için; 0'dan)."""
    a = ayar
    boy = yol["boy"]
    ad = re.sub(r"[^A-Za-z0-9 _.\-]", "", ad.translate(str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")))[:40].strip()
    satirlar = []

    def yaz(s):
        satirlar.append((f"N{(len(satirlar) + 1) * 10} " if a["satir_no"] else "") + s)

    def sayi(v):
        s = f"{v:.{a['ondalik']}f}".rstrip("0")
        return (s + "0" if s.endswith(".") else s) if s.strip("-0.") else "0.0"

    doldur = lambda s: s.replace("{devir}", str(a["devir"])).replace("{ad}", ad)   # noqa: E731
    if a["yorum"] and ad:
        yaz(f"({ad})")
    for s in a["baslik"].split("\n"):
        if s.strip():
            yaz(doldur(s.strip()))
    son = {"g": None, "x": None, "z": None, "f": None}
    for hr in yol["hareketler"]:
        if a["yorum"] and hr.get("not"):
            yaz(f"({hr['not']})")
        x = sayi(a["x_yon"] * (2 * hr["x"] if a["cap_modu"] else hr["x"]))
        z = sayi(a["z_yon"] * (hr["z"] - boy if a["z_sifir"] == "punta" else hr["z"]))
        s = []
        if hr["g"] != son["g"]:
            s.append("G01" if hr["g"] else "G00")
        if x != son["x"]:
            s.append(a["harf_radyal"] + x)
        if z != son["z"]:
            s.append(a["harf_boyuna"] + z)
        if hr["g"] and (hr["f"] != son["f"] or hr["g"] != son["g"]):
            s.append("F" + f"{hr['f']:.1f}".rstrip("0").rstrip("."))
            son["f"] = hr["f"]
        if len(s) > (1 if hr["g"] != son["g"] else 0) or son["x"] is None:
            yaz(" ".join(s))
            son.update(g=hr["g"], x=x, z=z)
        hr["satir"] = len(satirlar) - 1
    for s in a["bitis"].split("\n"):
        if s.strip():
            yaz(doldur(s.strip()))
    return "\n".join(satirlar) + "\n"


# ───────────────────────────── Denetim (benzetim) ─────────────────────────────

def benzet(yol, ayar, adim=0.1):
    """Takım yolunu kütük üzerinde yürütür → {"z", "yuzey", "carpma"}.

    carpma: hızlı harekette takımın malzemeye girdiği en büyük derinlik (0 olmalı). Sınama ve denetim içindir;
    tarayıcıdaki simülasyon aynı kuralı kendi içinde uygular.
    """
    a = ayar
    boy, R = yol["boy"], yol["kutuk_r"]
    n = int(math.ceil(boy / adim))
    zs = np.arange(n + 1) * (boy / n)
    yuzey = np.full(n + 1, R)
    w = max(_pencere(a["uc_yaricap"], a["yan_ayna"], R, boy), _pencere(a["uc_yaricap"], a["yan_punta"], R, boy))
    carpma = 0.0
    H = yol["hareketler"]
    def uygula(g, i0, i1, takim):
        nonlocal carpma
        if i1 <= i0:
            return
        if g:
            yuzey[i0:i1] = np.minimum(yuzey[i0:i1], takim)
        else:
            carpma = max(carpma, float(np.max(yuzey[i0:i1] - takim)))

    bicim = lambda d: takim_bicimi(d, a["uc_yaricap"], a["yan_ayna"], a["yan_punta"])   # noqa: E731
    for q, b in zip(H, H[1:]):
        if abs(b["x"] - q["x"]) < 1e-12 or abs(b["z"] - q["z"]) < 1e-12:
            # eksene paralel ya da dik hareket: süpürülen biçim tam hesaplanır
            za, zb = min(q["z"], b["z"]), max(q["z"], b["z"])
            i0, i1 = np.searchsorted(zs, za - w, "left"), np.searchsorted(zs, zb + w, "right")
            zz = zs[i0:i1]
            uygula(b["g"], i0, i1, min(q["x"], b["x"]) + bicim(np.where(zz < za, zz - za, np.where(zz > zb, zz - zb, 0.0))))
            continue
        boyu = math.hypot(b["z"] - q["z"], b["x"] - q["x"])
        m = max(1, int(math.ceil(boyu / adim)))
        for k in range(m + 1):
            z, x = q["z"] + (b["z"] - q["z"]) * k / m, q["x"] + (b["x"] - q["x"]) * k / m
            i0, i1 = np.searchsorted(zs, z - w, "left"), np.searchsorted(zs, z + w, "right")
            uygula(b["g"], i0, i1, x + bicim(zs[i0:i1] - z))
    return {"z": zs, "yuzey": yuzey, "carpma": max(0.0, carpma)}
