"""Eğrisel koltuk iskeleti: plan eğrisi + kesit ölçülerinden CNC'de kesilecek 18 mm plaka parçaları.

Koltuk üstten bakışta bir omurga eğrisi (sırt boyunca, oturumun ortasından geçen çizgi) ve sabit oturum
derinliği ile tanımlanır; uçlar yuvarlaktır, sırt uçlarda kola dönerek öne sarar (hilal / böbrek form;
ok = 0 düz kanepe). Plan koordinatı mm: x boy yönü, +y sırt (arka) tarafı.

İskelet (hepsi aynı kalınlıkta plakadan, yumurta kolisi mantığı):
  - taban kuşağı   : dış çevreyi izleyen halka, en altta (ayak yüksekliğinde)
  - oturum kuşağı  : oturum alanını çevreleyen halka (yay / kolon buna bağlanır), üstü oturum iskelet kotunda
  - sırt kuşağı    : sırt + kol bandının üst başlığı
  - dikmeler       : omurgaya dik düşey kaburgalar; kuşaklar dikmelerdeki çentiklere oturur
  - kol dikmeleri  : yuvarlak uçlarda ışınsal kaburgalar
  - ek plakaları   : plakaya sığmadığı için bölünen kuşakların ek yerine alttan vidalanır
Dış ölçüden sünger + kumaş payı (kaplama, oturum süngeri) düşülür: iskelet o kadar içeridedir.

Yazılım mukavemet hesabı yapmaz; dikme aralığı ve kuşak genişliği atölye tecrübesine göre seçilir.
"""
import io
import math
import zipfile

from shapely import affinity
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon
from shapely.ops import split, substring

TOL = 0.5            # çentik boşluğu (mm, her yanda)

# ad: (varsayılan, en az, en çok, etiket)
ALANLAR = {
    "boy": (3000, 1200, 5000, "Boy (uçtan uca)"),
    "derinlik": (1000, 700, 1400, "Derinlik (sırt dahil)"),
    "ok": (600, -1500, 1500, "Eğri oku (0 = düz)"),
    "asimetri": (0, -100, 100, "Asimetri % (böbrek)"),
    "sirt_yuk": (750, 550, 1100, "Sırt yüksekliği"),
    "oturum_yuk": (420, 350, 550, "Oturum yüksekliği"),
    "ayak_yuk": (60, 0, 250, "Ayak yüksekliği"),
    "sirt_kalinlik": (220, 120, 400, "Sırt kalınlığı"),
    "kol_kalinlik": (220, 120, 500, "Kol (uç) kalınlığı"),
    "oturum_sunger": (100, 0, 200, "Oturum süngeri"),
    "kaplama": (30, 0, 80, "Kaplama payı (sünger + kumaş)"),
    "dikme_aralik": (400, 250, 600, "Dikme aralığı"),
    "kusak_gen": (100, 60, 200, "Kuşak genişliği"),
    "kalinlik": (18, 12, 25, "Plaka kalınlığı"),
    "plaka_boy": (2800, 1000, 4000, "Plaka boyu"),
    "plaka_en": (2100, 800, 2200, "Plaka eni"),
    "takim": (6, 3, 12, "Takım çapı"),
}
GRUPLAR = (("Dış ölçüler", ("boy", "derinlik", "ok", "asimetri", "sirt_yuk", "oturum_yuk", "ayak_yuk")),
           ("Sırt, kol, döşeme", ("sirt_kalinlik", "kol_kalinlik", "oturum_sunger", "kaplama")),
           ("İskelet", ("dikme_aralik", "kusak_gen", "kalinlik")),
           ("Plaka ve takım", ("plaka_boy", "plaka_en", "takim")))
TUR_AD = {"taban": "Taban kuşağı", "oturum": "Oturum kuşağı", "sirt": "Sırt kuşağı", "dikme": "Dikme",
          "kol": "Kol dikmesi", "ek": "Ek plakası"}
TUR_RENK = {"taban": "#64748b", "oturum": "#0f766e", "sirt": "#7c3aed", "dikme": "#d97706", "kol": "#e11d48", "ek": "#94a3b8"}


class KoltukHatasi(ValueError):
    pass


def parametre_dogrula(ham):
    p = {}
    for ad, (v, a, b, _e) in ALANLAR.items():
        try:
            x = float(str((ham or {}).get(ad, v)).replace(",", "."))
        except (TypeError, ValueError):
            x = v
        p[ad] = max(a, min(b, x))
    kiris = p["boy"] - p["derinlik"]
    if kiris < 300:
        raise KoltukHatasi("Boy, derinlikten en az 30 cm uzun olmalı")
    p["ok"] = max(-0.6 * kiris, min(0.6 * kiris, p["ok"]))
    p["kol_kalinlik"] = max(p["kol_kalinlik"], p["sirt_kalinlik"] / 2)
    if p["oturum_yuk"] - p["oturum_sunger"] - p["ayak_yuk"] < 3 * p["kalinlik"] + 60:
        raise KoltukHatasi("Oturum yüksekliği, ayak ve sünger düşülünce iskelete yer bırakmıyor")
    if p["sirt_yuk"] - p["kaplama"] - (p["oturum_yuk"] - p["oturum_sunger"]) < 150:
        raise KoltukHatasi("Sırt yüksekliği oturumdan en az 15 cm fazla olmalı")
    if p["derinlik"] - p["sirt_kalinlik"] < 4 * p["kusak_gen"]:
        raise KoltukHatasi("Derinlik bu sırt kalınlığı ve kuşak genişliği için dar")
    return p


# ── plan ────────────────────────────────────────────────────────────────────
def omurga(p, n=160):
    """Omurga eğrisi (oturumun ortasından geçen çizgi): uçlar ve tepe noktasından geçen ikinci derece Bezier."""
    k = p["boy"] - p["derinlik"]
    p0, p2 = (-k / 2, 0.0), (k / 2, 0.0)
    tepe = (k * 0.25 * p["asimetri"] / 100.0, p["ok"])
    c = (2 * tepe[0] - (p0[0] + p2[0]) / 2, 2 * tepe[1])
    pts = []
    for i in range(n + 1):
        t = i / n
        pts.append(((1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * c[0] + t * t * p2[0],
                    (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * c[1] + t * t * p2[1]))
    return LineString(pts)


def _en_uzun(g):
    if isinstance(g, (MultiLineString, MultiPolygon)) or g.geom_type == "GeometryCollection":
        parca = [x for x in g.geoms if not x.is_empty]
        return max(parca, key=lambda x: x.length if x.geom_type.endswith("String") else x.area) if parca else g
    return g


def _nokta_yon(M, s):
    """Omurgada s uzaklığındaki nokta, teğet ve sırt yönü normali (+y tarafı)."""
    a, b = M.interpolate(max(0, s - 1)), M.interpolate(min(M.length, s + 1))
    tx, ty = b.x - a.x, b.y - a.y
    L = math.hypot(tx, ty) or 1
    tx, ty = tx / L, ty / L
    c = M.interpolate(s)
    return (c.x, c.y), (tx, ty), (-ty, tx)


def plan(p):
    """Dış form ve iskelet bölgeleri (shapely)."""
    M = omurga(p)
    D, tb, ta, kap = p["derinlik"], p["sirt_kalinlik"], p["kol_kalinlik"], p["kaplama"]
    dis = M.buffer(D / 2, quad_segs=24)
    # oturum bölgesi: omurgadan öne kaydırılmış çizginin tamponu (sırt bandını ve kol uçlarını bırakır)
    r2 = (D - tb) / 2
    m2 = _en_uzun(M.offset_curve(-(tb / 2 + 5), quad_segs=24))
    kis = ta - tb / 2 + 5
    if m2.length > 2 * kis + 50:
        m2 = substring(m2, kis, m2.length - kis)
    otur = m2.buffer(r2 + 5, quad_segs=24)
    isk = _en_uzun(dis.buffer(-kap)) if kap else dis          # iskeletin dış sınırı
    band = _en_uzun(dis.difference(otur.buffer(kap)).intersection(isk))
    oturum = _en_uzun(isk.difference(band))
    if band.is_empty or oturum.is_empty or oturum.area < 1e5:
        raise KoltukHatasi("Bu ölçülerle sırt ve oturum bölgesi oluşmuyor; derinliği ya da oku değiştirin")
    return {"M": M, "dis": dis, "isk": isk, "band": band, "oturum": oturum}


# ── parçalar ────────────────────────────────────────────────────────────────
def _halka(g, w):
    ic = g.buffer(-w)
    return g if ic.is_empty else g.difference(ic)


def _istasyonlar(M, aralik):
    n = max(2, math.ceil(M.length / aralik))
    return [M.length * i / n for i in range(n + 1)]


def _kes(poly, M, s, span):
    (cx, cy), _t, (nx, ny) = _nokta_yon(M, s)
    cizgi = LineString([(cx - nx * span, cy - ny * span), (cx + nx * span, cy + ny * span)])
    return cizgi


def _sigar(g, p):
    r = g.minimum_rotated_rectangle
    if r.geom_type != "Polygon":
        return True
    x, y = r.exterior.coords.xy
    a, b = math.hypot(x[1] - x[0], y[1] - y[0]), math.hypot(x[2] - x[1], y[2] - y[1])
    pay = 2 * (p["takim"] + 10)
    return max(a, b) <= p["plaka_boy"] - pay and min(a, b) <= p["plaka_en"] - pay


def _verimli(g, p):
    """Fire ölçütü: çok kavisli uzun parça plakada büyük boşluk bırakır → daha kısa parçalara bölünsün."""
    r = g.minimum_rotated_rectangle
    if r.geom_type != "Polygon":
        return True
    x, y = r.exterior.coords.xy
    a, b = math.hypot(x[1] - x[0], y[1] - y[0]), math.hypot(x[2] - x[1], y[2] - y[1])
    if max(a, b) > max(1300.0, 1.4 * p["derinlik"]):
        return False
    return min(a, b) <= 3.2 * p["kusak_gen"] + 120 or g.area / max(1.0, a * b) >= 0.22


def _bol(poly, M, ist, p, kaydir=0):
    """Kuşağı plakaya sığacak en az parçaya böler (ek yerleri dikme aralarında). Döner: (parçalar, kesim istasyonları)."""
    aralar = [(ist[i] + ist[i + 1]) / 2 for i in range(len(ist) - 1)]
    span = p["derinlik"] * 0.8
    sigan = None
    for n in range(1, len(aralar) + 2):
        if n == 1:
            parcalar, kesim = [poly], []
        else:
            # n ≥ 3'te ilk ve son ek uçlara en yakın aralıkta: yuvarlak uç parçası (U) kısa kalır, plakada az yer tutar
            if n >= 3 and len(aralar) >= 2:
                son = len(aralar) - 1
                ic = {min(son - 1, max(1, round(k * son / (n - 2)) + (kaydir % 2))) for k in range(1, n - 2)} if son > 1 else set()
                idx = sorted({0, son} | ic)
            else:
                idx = sorted({min(len(aralar) - 1, max(0, round(k * len(aralar) / n) + kaydir - 1)) for k in range(1, n)})
            kesim = [aralar[i] for i in idx]
            parcalar = [poly]
            for s in kesim:
                yeni = []
                for g in parcalar:
                    try:
                        yeni += [x for x in split(g, _kes(g, M, s, span)).geoms if x.geom_type == "Polygon" and x.area > 100]
                    except Exception:      # noqa: BLE001 — bölünemeyen parça olduğu gibi kalır
                        yeni.append(g)
                parcalar = yeni
        if all(_sigar(g, p) for g in parcalar):
            sigan = (parcalar, kesim)
            if all(_verimli(g, p) for g in parcalar):
                break
    if not sigan:
        raise KoltukHatasi("Kuşak parçaları plakaya sığmıyor; plaka ölçüsünü büyütün")
    parcalar, kesim = sigan                                   # verimli bölme yoksa sığan en çok parçalı bölme
    parcalar.sort(key=lambda g: M.project(g.representative_point()))
    return parcalar, kesim


def _isin(c, d, uz, g):
    """c'den d yönünde giden ışının g içinde kalan (c'den başlayan) uzunluğu."""
    h = LineString([c, (c[0] + d[0] * uz, c[1] + d[1] * uz)]).intersection(g)
    if h.is_empty:
        return 0.0
    if h.geom_type != "LineString":
        yakin = [x for x in getattr(h, "geoms", []) if x.geom_type == "LineString" and x.distance(Point(c)) < 1]
        if not yakin:
            return 0.0
        h = yakin[0]
    return h.length if h.distance(Point(c)) < 1 else 0.0


def _dikme_profili(dl, tbf, p, z, tek_yan=False):
    """Dikme kesiti (u: sırt dış yüzünden öne, z: yükseklik). Kuşak çentikleri dahil."""
    T, w, c = p["kalinlik"], p["kusak_gen"], TOL
    zb, zs, zt = z["taban"], z["oturum"], z["sirt"]
    a = min(w + c, dl / 2)                                  # taban kuşağı çentiği (arka)
    alt = [(0, zb + T), (a, zb + T), (a, zb)]
    if tek_yan:
        alt += [(dl, zb)]
    else:
        alt += [(dl - a, zb), (dl - a, zb + T), (dl, zb + T)]
    ust = []
    if dl - tbf > 2 * w + 60:                               # oturum kuşağı iki yerde oturur
        if tek_yan:
            ust += [(dl, zs)]
        else:
            ust += [(dl, zs - T), (dl - w - c, zs - T), (dl - w - c, zs)]
        ust += [(tbf + w + c, zs), (tbf + w + c, zs - T), (tbf, zs - T)]
    elif dl > tbf + 1:
        ust += [(dl, zs - T), (tbf, zs - T)]
    else:
        ust += [(dl, zt - T)]
    ust += [(min(tbf, dl), zt - T), (0, zt - T)]
    return Polygon(alt + ust)


def iskelet(p):
    """Parametrelerden iskelet. Döner: {plan, parcalar, kotlar, ozet}."""
    P = plan(p)
    M, isk, band, oturum = P["M"], P["isk"], P["band"], P["oturum"]
    T, w = p["kalinlik"], p["kusak_gen"]
    z = {"taban": p["ayak_yuk"], "oturum": p["oturum_yuk"] - p["oturum_sunger"], "sirt": p["sirt_yuk"] - p["kaplama"]}
    ist = _istasyonlar(M, p["dikme_aralik"])
    parcalar = []

    # dikmeler (omurgaya dik)
    dikme_cizgi = []
    D = p["derinlik"]
    for i, s in enumerate(ist):
        c, _t, n = _nokta_yon(M, s)
        arka, on = _isin(c, n, D, isk), _isin(c, (-n[0], -n[1]), D, isk)
        dl = arka + on
        o = (c[0] + n[0] * arka, c[1] + n[1] * arka)
        tbf = _isin(o, (-n[0], -n[1]), D, band.buffer(0.5))
        if dl < 3 * w:
            continue
        parcalar.append({"kod": f"D{i + 1}", "tur": "dikme", "poly": _dikme_profili(dl, tbf, p, z),
                         "yer": {"tip": "dikey", "o": o, "u": (-n[0], -n[1])}})
        dikme_cizgi.append(LineString([o, (o[0] - n[0] * dl, o[1] - n[1] * dl)]))

    # kol dikmeleri (yuvarlak uçlarda ışınsal)
    k = 0
    for uc, s in (("sol", 0.0), ("sag", M.length)):
        c, t, n = _nokta_yon(M, s)
        e = (-t[0], -t[1]) if uc == "sol" else t
        for aci in (45, 90, 135):
            a = math.radians(aci)
            d = (math.cos(a) * n[0] + math.sin(a) * e[0], math.cos(a) * n[1] + math.sin(a) * e[1])
            R = _isin(c, d, D, isk)
            if R < 2 * w + 80:
                continue
            o = (c[0] + d[0] * R, c[1] + d[1] * R)
            taf = _isin(o, (-d[0], -d[1]), D, band.buffer(0.5))
            L = R - 70
            k += 1
            parcalar.append({"kod": f"K{k}", "tur": "kol", "poly": _dikme_profili(L, min(taf, L), p, z, tek_yan=True),
                             "yer": {"tip": "dikey", "o": o, "u": (-d[0], -d[1])}})
            dikme_cizgi.append(LineString([o, (o[0] - d[0] * L, o[1] - d[1] * L)]))

    # kuşaklar
    def kusak(tur, onek, g, zalt, kaydir):
        parca, kesim = _bol(g, M, ist, p, kaydir)
        for j, q in enumerate(parca, 1):
            isaret = []
            for cz in dikme_cizgi:
                h = cz.intersection(q)
                isaret += [x for x in (h.geoms if hasattr(h, "geoms") else [h]) if x.geom_type == "LineString" and x.length > 5]
            parcalar.append({"kod": f"{onek}{j}", "tur": tur, "poly": q, "isaret": isaret, "yer": {"tip": "yatay", "z": zalt}})
        return kesim

    ek = []
    ek += [("taban", s, z["taban"] - T) for s in kusak("taban", "T", _halka(isk, w), z["taban"], 0)]
    ek += [("oturum", s, z["oturum"] - 2 * T) for s in kusak("oturum", "O", _halka(oturum, w), z["oturum"] - T, 1)]
    ek += [("sirt", s, z["sirt"] - 2 * T) for s in kusak("sirt", "S", band, z["sirt"] - T, 2)]

    # ek plakaları: ek yerinin altına, kuşağın o kesitteki genişliğine göre
    for j, (tur, s, zalt) in enumerate(ek, 1):
        c, t, n = _nokta_yon(M, s)
        hedef = {"taban": _halka(isk, w), "oturum": _halka(oturum, w), "sirt": band}[tur]
        cz = LineString([(c[0] - n[0] * D, c[1] - n[1] * D), (c[0] + n[0] * D, c[1] + n[1] * D)]).intersection(hedef)
        for q, seg in enumerate([x for x in (cz.geoms if hasattr(cz, "geoms") else [cz]) if x.geom_type == "LineString" and x.length > 30], 1):
            gen = max(40.0, seg.length - 20)
            mx, my = seg.interpolate(0.5, normalized=True).coords[0]
            ac = math.degrees(math.atan2(t[1], t[0]))
            kare = affinity.translate(affinity.rotate(Polygon([(-120, -gen / 2), (120, -gen / 2), (120, gen / 2), (-120, gen / 2)]),
                                                      ac, origin=(0, 0)), mx, my)
            parcalar.append({"kod": f"E{j}{'abc'[q - 1] if q <= 3 else q}", "tur": "ek", "poly": kare, "yer": {"tip": "yatay", "z": zalt}})

    for q in parcalar:
        q["ad"] = f"{TUR_AD[q['tur']]} {q['kod']}"
        q["poly"] = q["poly"].simplify(0.05)
        x0, y0, x1, y1 = q["poly"].bounds
        q["olcu"] = (round(x1 - x0), round(y1 - y0))
    alan = sum(q["poly"].area for q in parcalar) / 1e6
    return {"plan": P, "parcalar": parcalar, "kotlar": z,
            "ozet": {"parca": len(parcalar), "alan_m2": round(alan, 2), "dikme": sum(q["tur"] in ("dikme", "kol") for q in parcalar),
                     "omurga_boyu": round(M.length)}}


# ── plakaya yerleşim (raf yöntemi, en küçük çevreleyen dikdörtgene göre) ────
def _yatir(g, isaret=()):
    """Parçayı uzun kenarı X'e gelecek şekilde döndürür, sol-alt köşeyi 0,0'a taşır."""
    r = g.minimum_rotated_rectangle
    x, y = r.exterior.coords.xy
    a = (x[1] - x[0], y[1] - y[0])
    b = (x[2] - x[1], y[2] - y[1])
    uzun = a if math.hypot(*a) >= math.hypot(*b) else b
    aci = -math.degrees(math.atan2(uzun[1], uzun[0]))
    g2 = affinity.rotate(g, aci, origin=(0, 0))
    i2 = [affinity.rotate(c, aci, origin=(0, 0)) for c in isaret]
    x0, y0, x1, y1 = g2.bounds
    return (affinity.translate(g2, -x0, -y0), [affinity.translate(c, -x0, -y0) for c in i2], x1 - x0, y1 - y0)


def yerlestir(parcalar, p):
    """Döner: plakalar = [{parcalar: [{kod, poly, isaret, yazi}], doluluk}]."""
    bos = p["takim"] + 6
    kenar = p["takim"] + 10
    PB, PE = p["plaka_boy"], p["plaka_en"]
    hazir = []
    for q in parcalar:
        g, isr, gw, gh = _yatir(q["poly"], q.get("isaret") or ())
        if gw > PB - 2 * kenar or gh > PE - 2 * kenar:
            raise KoltukHatasi(f"{q['ad']} plakaya sığmıyor ({gw:.0f} × {gh:.0f} mm)")
        hazir.append((q, g, isr, gw, gh))
    hazir.sort(key=lambda h: (-h[4], -h[3]))
    # raflara ilk sığan yere (yükseklik sırasıyla): her plakada raflar [y, yükseklik, x imleci]
    plakalar, raflar = [], []
    for q, g, isr, gw, gh in hazir:
        yer = None
        for i, rf in enumerate(raflar):
            for raf in rf:
                if gh <= raf[1] and raf[2] + gw <= PB - kenar:
                    yer = (i, raf)
                    break
            if yer:
                break
            ust = rf[-1][0] + rf[-1][1] + bos
            if ust + gh <= PE - kenar:                       # bu plakada yeni raf
                rf.append([ust, gh, kenar])
                yer = (i, rf[-1])
                break
        if not yer:                                          # yeni plaka
            plakalar.append({"parcalar": []})
            raflar.append([[kenar, gh, kenar]])
            yer = (len(raflar) - 1, raflar[-1][0])
        i, raf = yer
        yg = affinity.translate(g, raf[2], raf[0])
        yazi = yg.representative_point()
        plakalar[i]["parcalar"].append({"kod": q["kod"], "tur": q["tur"], "poly": yg,
                                        "isaret": [affinity.translate(c, raf[2], raf[0]) for c in isr], "yazi": (yazi.x, yazi.y)})
        raf[2] += gw + bos
    for pl in plakalar:
        pl["doluluk"] = round(100 * sum(q["poly"].area for q in pl["parcalar"]) / (PB * PE))
    return plakalar


# ── DXF (R12 ASCII: POLYLINE / LINE / TEXT; mm) ─────────────────────────────
KATMAN = (("PLAKA", 8), ("KESIM", 1), ("IC_KESIM", 3), ("ISARET", 5), ("YAZI", 2))


def _dxf_poly(pts, katman, kapali=True):
    s = f"0\nPOLYLINE\n8\n{katman}\n66\n1\n70\n{1 if kapali else 0}\n"
    for x, y in pts:
        s += f"0\nVERTEX\n8\n{katman}\n10\n{x:.3f}\n20\n{y:.3f}\n"
    return s + f"0\nSEQEND\n8\n{katman}\n"


def dxf(plaka, p, baslik=""):
    s = "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLTYPE\n70\n1\n0\nLTYPE\n2\nCONTINUOUS\n70\n0\n3\nSolid\n72\n65\n73\n0\n40\n0.0\n0\nENDTAB\n"
    s += f"0\nTABLE\n2\nLAYER\n70\n{len(KATMAN)}\n"
    for ad, renk in KATMAN:
        s += f"0\nLAYER\n2\n{ad}\n70\n0\n62\n{renk}\n6\nCONTINUOUS\n"
    s += "0\nENDTAB\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n"
    PB, PE = p["plaka_boy"], p["plaka_en"]
    s += _dxf_poly([(0, 0), (PB, 0), (PB, PE), (0, PE)], "PLAKA")
    for q in plaka["parcalar"]:
        g = q["poly"]
        s += _dxf_poly(list(g.exterior.coords)[:-1], "KESIM")
        for ic in g.interiors:
            s += _dxf_poly(list(ic.coords)[:-1], "IC_KESIM")
        for c in q["isaret"]:
            (x0, y0), (x1, y1) = c.coords[0], c.coords[-1]
            s += f"0\nLINE\n8\nISARET\n10\n{x0:.3f}\n20\n{y0:.3f}\n11\n{x1:.3f}\n21\n{y1:.3f}\n"
        s += f"0\nTEXT\n8\nYAZI\n10\n{q['yazi'][0] - 20:.3f}\n20\n{q['yazi'][1] - 12:.3f}\n40\n24\n1\n{q['kod']}\n"
    if baslik:
        s += f"0\nTEXT\n8\nYAZI\n10\n20\n20\n{PE + 20:.3f}\n40\n30\n1\n{_ascii(baslik)}\n"
    return s + "0\nENDSEC\n0\nEOF\n"


def _ascii(m):
    return str(m).translate(str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")).encode("ascii", "replace").decode()


def paket(p, ad="koltuk"):
    """DXF plakaları + parça listesi + özet → zip (bytes)."""
    isk = iskelet(p)
    plakalar = yerlestir(isk["parcalar"], p)
    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, pl in enumerate(plakalar, 1):
            zf.writestr(f"plaka_{i:02d}.dxf", dxf(pl, p, f"{ad} - plaka {i}/{len(plakalar)} - {p['kalinlik']:g} mm"))
        satir = ["kod;parca;tur;en_mm;boy_mm;plaka"]
        yer = {q["kod"]: i for i, pl in enumerate(plakalar, 1) for q in pl["parcalar"]}
        for q in isk["parcalar"]:
            satir.append(f"{q['kod']};{q['ad']};{TUR_AD[q['tur']]};{q['olcu'][0]};{q['olcu'][1]};{yer.get(q['kod'], '')}")
        zf.writestr("parca_listesi.csv", "﻿" + "\n".join(satir))
        z = isk["kotlar"]
        zf.writestr("oku.txt", "\n".join([
            f"{ad} - egrisel koltuk iskeleti", f"Plaka: {p['plaka_boy']:g} x {p['plaka_en']:g} x {p['kalinlik']:g} mm, {len(plakalar)} plaka",
            f"Parca: {isk['ozet']['parca']} (dikme {isk['ozet']['dikme']})", "",
            "DXF katmanlari: KESIM = dis kontur (takim disaridan), IC_KESIM = ic bosluk (takim iceriden),",
            "ISARET = dikmenin oturacagi yer (kesilmez; kalem / V-bit), YAZI = parca kodu, PLAKA = plaka siniri.",
            "Olculer mm. Egriler kisa dogru parcalariyla verilir.", "",
            f"Kotlar (yerden, mm): taban kusagi alti {z['taban']:g}, oturum kusagi ustu {z['oturum']:g}, sirt kusagi ustu {z['sirt']:g}.",
            "Montaj: taban kusagi (T) dikmelerin alt centiklerine, oturum kusagi (O) ust centiklere, sirt kusagi (S) dikmelerin",
            "sirt basina oturur. Kusak ekleri dikme aralarindadir; ek plakasi (E) ek yerinin altina tutkal + vida ile baglanir.",
            "Dis yuzey bukme MDF / karton ile kaplanir, sonra sunger ve kumas. Mukavemet hesabi yapilmamistir; ilk uretimde deneyin."]))
    return tampon.getvalue(), isk, plakalar


# ── ekrana (JSON) ───────────────────────────────────────────────────────────
def _halkalar(g):
    r = lambda c: [[round(x, 1), round(y, 1)] for x, y in list(c.coords)[:-1]]      # noqa: E731
    return {"dis": r(g.exterior), "ic": [r(i) for i in g.interiors]}


def json_model(p):
    isk = iskelet(p)
    plakalar = yerlestir(isk["parcalar"], p)
    P = isk["plan"]
    return {
        "p": p, "kotlar": isk["kotlar"], "ozet": {**isk["ozet"], "plaka": len(plakalar)},
        "plan": {"dis": _halkalar(P["dis"])["dis"], "isk": _halkalar(P["isk"])["dis"],
                 "band": _halkalar(_en_uzun(P["dis"].difference(P["oturum"].buffer(p["kaplama"]))))["dis"],
                 "omurga": [[round(x, 1), round(y, 1)] for x, y in P["M"].coords]},
        "parcalar": [{"kod": q["kod"], "ad": q["ad"], "tur": q["tur"], "olcu": q["olcu"], "yer": q["yer"],
                      **_halkalar(q["poly"])} for q in isk["parcalar"]],
        "plakalar": [{"doluluk": pl["doluluk"], "parcalar": [{"kod": q["kod"], "tur": q["tur"], "yazi": [round(v, 1) for v in q["yazi"]],
                                                              **_halkalar(q["poly"]),
                                                              "isaret": [[[round(x, 1), round(y, 1)] for x, y in c.coords] for c in q["isaret"]]}
                                                             for q in pl["parcalar"]]} for pl in plakalar],
        "renk": TUR_RENK, "tur_ad": TUR_AD,
    }
