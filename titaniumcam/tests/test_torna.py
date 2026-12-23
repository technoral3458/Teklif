"""Torna: DXF okuma, profil, takım yolu, NC kodu ve yönetim sayfaları.

    python3 -m pytest tests/test_torna.py -v
"""
import math
import os
import re
import sys
import tempfile

import numpy as np
import pytest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
import torna as T  # noqa: E402


def dxf(*ogeler, baslik=()):
    s = [str(x) for x in baslik] + ["0", "SECTION", "2", "ENTITIES"]
    for e in ogeler:
        s += [str(x) for x in e]
    return ("\n".join(s + ["0", "ENDSEC", "0", "EOF"]) + "\n").encode()


def cizgi(x1, y1, x2, y2, k="0"):
    return [0, "LINE", 8, k, 10, x1, 20, y1, 11, x2, 21, y2]


# basamaklı mil (yarım kesit, eksen y = 0): 0–40 r20 · omuz · 40–60 r12 · R10 çukur · 80–100 r12 · koni
MIL = [cizgi(0, 0, 0, 20), cizgi(0, 20, 40, 20), cizgi(40, 20, 40, 12), cizgi(40, 12, 60, 12), [0, "ARC", 8, "0", 10, 70, 20, 12, 40, 10, 50, 180, 51, 360],
       cizgi(80, 12, 100, 12), cizgi(100, 12, 120, 0)]


def donustur(e, dx=0, dy=0, sy=1):
    """Öğeyi öteler; sy = -1 ise yatay eksene göre aynalar."""
    e = list(e)
    for i in range(0, len(e), 2):
        if e[i] in (10, 11):
            e[i + 1] += dx
        elif e[i] in (20, 21):
            e[i + 1] = e[i + 1] * sy + dy
    if e[1] == "ARC" and sy < 0:
        i, j = e.index(50), e.index(51)
        e[i + 1], e[j + 1] = (-e[j + 1]) % 360, (-e[i + 1]) % 360
    return e


def yaricap(p, z):
    return float(np.interp(z, [q[0] for q in p["profil"]], [q[1] for q in p["profil"]]))


def test_dxf_okuma():
    c = T.dxf_oku(dxf(cizgi(0, 0, 10, 5, "A"),
                      [0, "ARC", 8, "B", 10, 0, 20, 0, 40, 10, 50, 0, 51, 90],
                      [0, "CIRCLE", 8, "B", 10, 50, 20, 0, 40, 5],
                      [0, "LWPOLYLINE", 8, "C", 90, 3, 70, 1, 10, 0, 20, 0, 42, 1, 10, 20, 20, 0, 10, 20, 20, 10],
                      [0, "POLYLINE", 8, "D", 66, 1, 70, 0], [0, "VERTEX", 8, "D", 10, 0, 20, 0], [0, "VERTEX", 8, "D", 10, 5, 20, 5], [0, "SEQEND"],
                      [0, "SPLINE", 8, "E", 71, 3, 40, 0, 40, 0, 40, 0, 40, 0, 40, 1, 40, 1, 40, 1, 40, 1, 10, 0, 20, 0, 10, 10, 20, 20, 10, 20, 20, 20, 10, 30, 20, 0],
                      [0, "ELLIPSE", 8, "F", 10, 0, 20, 0, 11, 10, 21, 0, 40, 0.5, 41, 0, 42, 6.283185307],
                      [0, "TEXT", 8, "A", 10, 0, 20, 0, 1, "yazi"], [0, "INSERT", 2, "BLOK", 10, 0, 20, 0],
                      baslik=[0, "SECTION", 2, "HEADER", 9, "$INSUNITS", 70, 1, 0, "ENDSEC"]))
    assert c["birim"] == "inch" and c["atlanan"] == {"TEXT": 1, "INSERT": 1}
    assert dict(c["katmanlar"]) == {"A": 1, "B": 2, "C": 1, "D": 1, "E": 1, "F": 1}
    e = {x["katman"]: x["nokta"] for x in c["egriler"] if x["katman"] != "B"}
    yay = next(x["nokta"] for x in c["egriler"] if x["katman"] == "B")
    assert all(abs(math.hypot(x, y) - 10) < 1e-9 for x, y in yay) and yay[0] == pytest.approx((10, 0)) and yay[-1] == pytest.approx((0, 10))
    # bombe 1 = yarım daire (çap 20); kapalı çokgen başa döner
    assert min(y for _x, y in e["C"]) == pytest.approx(-10, abs=1e-6) and e["C"][0] == e["C"][-1]
    assert e["D"] == [(0.0, 0.0), (5.0, 5.0)]
    # Bézier (düğümleri uçta toplanmış kübik): uçlardan geçer, tepe 0,75 · 20
    assert e["E"][0] == pytest.approx((0, 0)) and e["E"][-1] == pytest.approx((30, 0)) and max(y for _x, y in e["E"]) == pytest.approx(15, abs=0.01)
    assert max(x for x, _y in e["F"]) == pytest.approx(10) and max(y for _x, y in e["F"]) == pytest.approx(5, abs=0.01)
    for kotu, ileti in ((b"AutoCAD Binary DXF\r\n\x1a\x00", "ASCII"), (b"AC1027\x00\x00", "DWG"), (b"merhaba\ndunya\n", "bozuk"), (b"0\nEOF\n", "DXF değil"),
                        (dxf([0, "TEXT", 1, "x"]), "çizgi ya da yay yok"), (b"0\n" * (T.DXF_EN_COK // 2 + 1), "5 MB")):
        with pytest.raises(T.TornaHatasi, match=ileti):
            T.dxf_oku(kotu)


def test_profil():
    p = T.profil_cikar(T.dxf_oku(dxf(*MIL)))
    assert (p["boy"], p["cap"], p["yon"]) == (120.0, 40.0, "yatay") and "sıfır" in p["eksen_kural"] and not p["uyarilar"]
    assert p["profil"][0] == (0.0, 20.0) and p["profil"][-1] == (120.0, 0.0)
    for z, r in ((20, 20), (39.99, 20), (40.01, 12), (50, 12), (70, 2), (90, 12), (110, 6)):
        assert yaricap(p, z) == pytest.approx(r, abs=0.01), z
    assert yaricap(p, 65) == pytest.approx(12 - math.sqrt(100 - 25), abs=0.01)          # yay: 0,004 mm kiriş payı içinde
    # aynı parça başka çizim biçimleriyle aynı profili verir
    ayna = [donustur(e, sy=-1) for e in MIL]
    for ogeler, bekle in ((MIL + ayna, "sıfır hizası (tam kesit)"), (MIL + [cizgi(-15, 0, 140, 0, "EKSEN")], "eksen çizgisi"), (MIL + [cizgi(0, 0, 120, 0)], "sıfır"),
                          (ayna, "sıfır"), ([donustur(e, 300, 75) for e in MIL + ayna], "ortası (tam kesit)"),
                          ([donustur(e, 300, 75) for e in MIL + [cizgi(0, 0, 120, 0)]], "alt kenar"),
                          ([donustur(e, 300, -75) for e in ayna + [cizgi(0, 0, 120, 0)]], "üst kenar")):
        q = T.profil_cikar(T.dxf_oku(dxf(*ogeler)))
        assert bekle in q["eksen_kural"] and q["boy"] == 120.0 and q["cap"] == 40.0 and not q["uyarilar"], bekle
        assert all(yaricap(q, z) == pytest.approx(yaricap(p, z), abs=0.01) for z in np.linspace(0.5, 119.5, 200)), bekle
    # dikey çizim; inç; ters çevirme; elle eksen; katman kapatma
    dik = [cizgi(e[7], e[5], e[11], e[9]) for e in MIL if e[1] == "LINE"]
    q = T.profil_cikar(T.dxf_oku(dxf(*dik)))
    assert q["yon"] == "dikey" and q["boy"] == 120.0 and yaricap(q, 20) == pytest.approx(20, abs=0.01)
    q = T.profil_cikar(T.dxf_oku(dxf(*MIL)), birim="inch")
    assert q["boy"] == pytest.approx(120 * 25.4) and q["cap"] == pytest.approx(40 * 25.4)
    q = T.profil_cikar(T.dxf_oku(dxf(*MIL)), ters=True)
    assert q["profil"][0] == (0.0, 0.0) and yaricap(q, 100) == pytest.approx(20, abs=0.01) and yaricap(q, 10) == pytest.approx(6, abs=0.01)
    q = T.profil_cikar(T.dxf_oku(dxf(*MIL)), eksen="deger", eksen_deger=-5)
    assert q["cap"] == 50.0 and "elle" in q["eksen_kural"]
    # ölçü katmanı: kapatılınca profil değişmez; tek başına dik çizgi profilde kanat yapmaz
    olculu = MIL + [cizgi(0, 30, 120, 30, "OLCU"), cizgi(50, 0, 50, 35)]
    assert T.profil_cikar(T.dxf_oku(dxf(*olculu)))["cap"] == 60.0
    q = T.profil_cikar(T.dxf_oku(dxf(*olculu)), kapali_katmanlar=["OLCU"])
    assert q["cap"] == 40.0 and yaricap(q, 50) == pytest.approx(12, abs=0.01)
    # yalnız profil çizilmiş (eksene değmiyor): sıfır hizası + uyarı; kopukluk uyarısı
    q = T.profil_cikar(T.dxf_oku(dxf(cizgi(0, 20, 50, 20), cizgi(60, 20, 100, 30))))
    assert q["cap"] == 60.0 and len(q["uyarilar"]) == 2 and "kopukluk" in q["uyarilar"][1] and yaricap(q, 55) == pytest.approx(20, abs=0.01)
    for kotu in (dxf(cizgi(0, 0, 0.5, 0.2)), dxf(cizgi(0, 0, 90000, 10))):
        with pytest.raises(T.TornaHatasi):
            T.profil_cikar(T.dxf_oku(kotu))
    with pytest.raises(T.TornaHatasi, match="katman"):
        T.profil_cikar(T.dxf_oku(dxf(*MIL)), kapali_katmanlar=["0"])


def test_takim_bicimi():
    t = lambda dz, r, a, p: float(T.takim_bicimi([dz], r, a, p)[0])     # noqa: E731
    assert t(0, 2, 30, 30) == 0 and t(1, 2, 0, 0) == pytest.approx(2 - math.sqrt(3)) and t(2.01, 2, 0, 0) == math.inf
    assert t(-3, 0, 45, 10) == pytest.approx(3) and t(3, 0, 45, 10) == pytest.approx(3 / math.tan(math.radians(10)))
    d0 = 2 * math.cos(math.radians(30))                               # yay ile yan kenar teğet birleşir
    assert t(d0 + 1e-6, 2, 30, 30) == pytest.approx(t(d0 - 1e-6, 2, 30, 30), abs=1e-5)


@pytest.mark.parametrize("ayar", [{}, {"uc_yaricap": 0.4, "yan_ayna": 0, "yan_punta": 0}, {"uc_yaricap": 3, "yan_ayna": 3, "yan_punta": 55, "paso": 1.2, "finis_pay": 0},
                                  {"uc_yaricap": 0, "yan_ayna": 60, "yan_punta": 60, "paso": 6, "guvenli_z": 1, "kutuk_cap": 60}])
def test_takim_yolu(ayar):
    """Üretilen yol kütük üzerinde yürütülür: hızlı hareket malzemeye girmez, profil oyulmaz, kalan pay bildirilenle uyuşur."""
    a = T.ayar_temizle(ayar)
    p = T.profil_cikar(T.dxf_oku(dxf(*MIL)))
    y = T.takim_yolu(p["profil"], a)
    H = y["hareketler"]
    assert y["kutuk_r"] == (30 if ayar.get("kutuk_cap") else 21) and H[0]["g"] == 0 and (H[0]["z"], H[0]["x"]) == (H[-1]["z"], H[-1]["x"])
    assert all(h["f"] > 0 for h in H) and all(-1e-9 <= h["z"] <= 120 + a["guvenli_z"] + 1e-9 and h["x"] >= -1e-9 for h in H)
    # hızlı hareketler: ya güvenli çapta boyuna, ya da yalnız çap yönünde
    assert all(abs(q["x"] - b["x"]) < 1e-9 and b["x"] == y["guvenli_r"] or abs(q["z"] - b["z"]) < 1e-9 for q, b in zip(H, H[1:]) if not b["g"])
    b = T.benzet(y, a, adim=0.02)
    assert b["carpma"] <= 0.01
    pp = np.array([yaricap(p, z) for z in b["z"]])
    adim = b["z"][1]
    # profil oyulmaz: kesilen yüzeyin profilin içine girdiği en büyük (dik) derinlik, eğri hassasiyeti + örnekleme adımları içinde
    assert T._kalan(b["z"], pp, b["yuzey"], adim)[0] <= a["nokta_payi"] + 0.03
    fark = b["yuzey"] - pp
    ic = (b["z"] > 0.3) & (b["z"] < 119.7)
    # kalan pay bildirilen kalınlığı aşmaz
    assert T._kalan(b["z"], b["yuzey"], pp, adim)[0] <= y["kalan"] + 0.05
    if a["uc_yaricap"] == 0.4:
        assert y["kalan"] < 0.3 and not y["uyarilar"] and np.percentile(np.abs(fark[ic]), 95) < 0.05
    if a["yan_punta"] == 55:
        assert y["kalan"] > 2 and "giremiyor" in y["uyarilar"][0]
    assert y["sure_dk"] > 0 and [h["not"] for h in H if h["not"]][-2:] == ["FINIS", "BITIS"]


def test_takim_yolu_sinirlar():
    p = T.profil_cikar(T.dxf_oku(dxf(*MIL)))
    with pytest.raises(T.TornaHatasi, match="Kütük çapı"):
        T.takim_yolu(p["profil"], T.ayar_temizle({"kutuk_cap": 30}))
    y = T.takim_yolu(p["profil"], T.ayar_temizle({"ayna_payi": 1, "yan_ayna": 60}))
    assert any("taşıyor" in u for u in y["uyarilar"])
    # düz silindir: kaba paso yok, yalnız kontur; kütük = parça çapı olabilir
    q = T.profil_cikar(T.dxf_oku(dxf(cizgi(0, 0, 0, 10), cizgi(0, 10, 80, 10), cizgi(80, 10, 80, 0))))
    y = T.takim_yolu(q["profil"], T.ayar_temizle({"kutuk_cap": 20, "finis_pay": 0}))
    assert y["paso_sayisi"] == 0 and T.benzet(y, T.ayar_temizle({"kutuk_cap": 20, "finis_pay": 0}))["carpma"] == 0


def _nc_coz(nc, a, boy):
    """Üretilen NC'yi geri okur → [(g, z, x, f)] (iç koordinatta)."""
    g = x = z = f = None
    out = []
    for s in nc.splitlines():
        s = re.sub(r"\(.*?\)", "", s).strip()
        s = re.sub(r"^N\d+\s*", "", s)
        if not s or not re.match(r"^(G0[01]|[A-Z]-?\d)", s) or s.startswith(("G21", "T", "M")):
            continue
        for w in s.split():
            if w in ("G00", "G01"):
                g = int(w[2])
            elif w[0] == a["harf_radyal"]:
                x = float(w[1:]) * a["x_yon"] / (2 if a["cap_modu"] else 1)
            elif w[0] == a["harf_boyuna"]:
                z = float(w[1:]) * a["z_yon"] + (boy if a["z_sifir"] == "punta" else 0)
            elif w[0] == "F":
                f = float(w[1:])
        out.append((g, z, x, f))
    return out


@pytest.mark.parametrize("ayar", [{}, {"cap_modu": False, "z_sifir": "ayna", "satir_no": True, "ondalik": 2},
                                  {"x_yon": -1, "z_yon": -1, "harf_radyal": "Z", "harf_boyuna": "X", "yorum": False, "ondalik": 4}])
def test_nc(ayar):
    a = T.ayar_temizle(dict(ayar, baslik="G21 G90\nM03 S{devir}\n({ad})", bitis="M05\nM30", devir=900))
    p = T.profil_cikar(T.dxf_oku(dxf(*MIL)))
    y = T.takim_yolu(p["profil"], a)
    nc = T.nc_yaz(y, a, "Şömine ayağı <1>")
    s = nc.splitlines()
    assert nc.isascii() and nc.endswith("M05\nM30\n") or a["satir_no"]
    assert "M03 S900" in nc and "(Somine ayagi 1)" in nc and "{" not in nc
    assert ("(KABA)" in nc) == a["yorum"] and all(re.match(r"N\d+ ", x) for x in s) == a["satir_no"]
    geri = _nc_coz(nc, a, y["boy"])
    H = y["hareketler"]
    assert len(geri) == len(H) and all(h["satir"] < len(s) for h in H)
    hassas = 0.6 * 10 ** -a["ondalik"]
    for (g, z, x, f), h in zip(geri, H):
        assert g == h["g"] and z == pytest.approx(h["z"], abs=hassas) and x == pytest.approx(h["x"], abs=hassas)
        assert not g or f == pytest.approx(h["f"], abs=0.05)
    assert not re.search(r"\d\.(?!\d)|-0\.0+\b(?!\d)", nc)                # "20." ya da "-0.0" yazılmaz


def test_ayar_temizle():
    a = T.ayar_temizle({"paso": "2,5", "uc_yaricap": "-4", "yan_ayna": 999, "devir": "abc", "ondalik": 9, "cap_modu": "0", "ters": "on", "x_yon": "-1",
                        "eksen": "yok", "harf_radyal": "Q", "harf_boyuna": "X", "baslik": "G21\r\nM03 ş<script>" + "x" * 300 + "\n" * 80, "bilinmeyen": 1,
                        "kapali_katmanlar": ["A" * 100, 5], "hizli": "nan", "kutuk_cap": "1e999"})
    assert (a["paso"], a["uc_yaricap"], a["yan_ayna"], a["devir"], a["ondalik"]) == (2.5, 0.0, 85.0, 1500, 5)
    assert (a["cap_modu"], a["ters"], a["x_yon"], a["eksen"], a["harf_radyal"], a["harf_boyuna"]) == (False, True, -1, "oto", "X", "X") or a["harf_boyuna"] == "Z"
    assert a["harf_radyal"] != a["harf_boyuna"] and "bilinmeyen" not in a and a["hizli"] == 5000.0 and a["kutuk_cap"] == 0.0
    assert a["baslik"].isascii() and len(a["baslik"].split("\n")) <= 40 and max(map(len, a["baslik"].split("\n"))) <= 120
    assert a["kapali_katmanlar"] == ["A" * 60, "5"]
    assert T.ayar_temizle({"paso": 1}, {"devir": 700})["devir"] == 700 and set(T.ayar_temizle(None)) == set(T.VARSAYILAN)


# ───────────── sayfalar ─────────────

@pytest.fixture(scope="module")
def o():
    from fastapi.testclient import TestClient
    import config
    import db
    config.DB_PATH = db.DB_PATH = os.path.join(tempfile.mkdtemp(), "torna.db")
    db.init()
    import main
    y = TestClient(main.app)
    assert y.post("/login", data={"username": "admin", "password": "admin123"}, follow_redirects=False).status_code == 303
    return {"y": y, "misafir": TestClient(main.app), "db": db}


def test_sayfalar(o):
    y, m = o["y"], o["misafir"]
    for yol in ("/titaniumcam/torna", "/titaniumcam/torna/1", "/titaniumcam/torna/1/nc"):          # yalnız yönetici
        assert m.get(yol, follow_redirects=False).status_code in (302, 303, 307)
    assert m.post("/titaniumcam/torna/yukle", files={"dosya": ("a.dxf", dxf(*MIL))}, follow_redirects=False).headers["location"].startswith("/login")
    s = y.get("/titaniumcam/torna").text
    assert "Henüz iş yok" in s and 'href="/titaniumcam/torna"' in s and "dil_en.js" not in s
    # mağaza menüsünde yalnız yönetici oturumunda görünür; genel bakışta da yer alır
    assert "/titaniumcam/torna" in y.get("/").text and "/titaniumcam/torna" not in m.get("/").text and "/titaniumcam/torna" in y.get("/titaniumcam/admin").text
    # bozuk dosya: kayıt açılmaz, neden gösterilir
    r = y.post("/titaniumcam/torna/yukle", files={"dosya": ("x.dxf", b"bu bir dxf degil\n")}, follow_redirects=True)
    assert "DXF" in r.text and not o["db"].query("SELECT id FROM torna_is")
    r = y.post("/titaniumcam/torna/yukle", files={"dosya": ("../../mil <b>.dxf", dxf(*MIL))}, data={"ad": ""}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/titaniumcam/torna/1"
    k = o["db"].one("SELECT ad, dosya_ad FROM torna_is WHERE id=1")
    assert k == {"ad": "mil b", "dosya_ad": "mil b.dxf"}
    s = y.get("/titaniumcam/torna/1").text
    assert 'value="mil b"' in s and "three.min.js" in s and '"paso": 3.0' in s
    r = y.post("/titaniumcam/torna/1/hesapla", json={"ayar": {"paso": 2, "uc_yaricap": 0.5, "yan_ayna": 0, "yan_punta": 0, "satir_no": True}, "ad": "Mil Ø40", "kaydet": True})
    j = r.json()
    assert r.status_code == 200 and j["boy"] == 120.0 and j["cap"] == 40.0 and j["ayar"]["paso"] == 2.0 and j["nc"].startswith("N10 (Mil 40)")
    assert j["ozet"]["satir"] == j["nc"].count("\n") and len(j["hareketler"]) > 20 and all(len(h) == 5 for h in j["hareketler"]) and not j["uyarilar"]
    assert j["hareketler"][-1][4] < j["ozet"]["satir"] and j["katmanlar"] == [["0", 7]]
    assert o["db"].one("SELECT ad FROM torna_is WHERE id=1")["ad"] == "Mil Ø40"
    d = y.get("/titaniumcam/torna/1/nc")
    assert d.status_code == 200 and d.text == j["nc"] and d.headers["content-disposition"] == 'attachment; filename="Mil_40.nc"'
    assert "Mil Ø40" in y.get("/titaniumcam/torna").text
    # hata: geçersiz ayar birleşimi JSON olarak döner, kayıt değişmez
    r = y.post("/titaniumcam/torna/1/hesapla", json={"ayar": {"kutuk_cap": 10}, "kaydet": True})
    assert r.status_code == 400 and "Kütük çapı" in r.json()["hata"]
    assert y.post("/titaniumcam/torna/1/hesapla", content=b"x" * 70000).status_code == 413
    assert y.post("/titaniumcam/torna/99/hesapla", json={}).status_code == 404 and y.get("/titaniumcam/torna/99/nc").status_code == 404
    # varsayılan: makine ayarları yeni işe geçer, çizime özgü olanlar geçmez
    y.post("/titaniumcam/torna/1/hesapla", json={"ayar": {"devir": 777, "ters": True, "kutuk_cap": 50}, "varsayilan": True})
    y.post("/titaniumcam/torna/yukle", files={"dosya": ("iki.dxf", dxf(*MIL))}, follow_redirects=False)
    import json
    a2 = json.loads(o["db"].one("SELECT ayar_json FROM torna_is WHERE id=2")["ayar_json"])
    assert a2["devir"] == 777 and a2["paso"] == 2.0 and a2["ters"] is False and a2["kutuk_cap"] == 0.0
    assert y.post("/titaniumcam/torna/2/sil", follow_redirects=False).status_code == 303 and not o["db"].one("SELECT id FROM torna_is WHERE id=2")
