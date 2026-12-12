"""Kesim özeti ve levha optimizasyonu testleri (motor yerine sahte parça listesi).

    python3 -m pytest tests/test_kesim.py -v
"""
import json
import os
import sys
import tempfile

import pytest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

import kesim as KS  # noqa: E402

L366 = {"ad": "3660 × 1830", "boy": 3660, "en": 1830}
L280 = {"ad": "2800 × 2100", "boy": 2800, "en": 2100}
PARCALAR = [{"boy": 720, "en": 560, "adet": 20, "ad": "Yan"}, {"boy": 564, "en": 560, "adet": 20, "ad": "Alt"},
            {"boy": 564, "en": 540, "adet": 10, "ad": "Raf"}, {"boy": 716, "en": 296, "adet": 20, "ad": "Kapak"},
            {"boy": 2100, "en": 560, "adet": 4, "ad": "Boy yan"}]


def _gecerli(r, levha, testere, kenar, yon):
    L, E = levha["boy"], levha["en"]
    for pl in r["plakalar"]:
        q = pl["parcalar"]
        for i, a in enumerate(q):
            assert a["x"] >= kenar - 1e-6 and a["y"] >= kenar - 1e-6
            assert a["x"] + a["w"] <= L - kenar + 1e-6 and a["y"] + a["h"] <= E - kenar + 1e-6
            assert {round(a["w"], 1), round(a["h"], 1)} == {a["boy"], a["en"]}
            if yon == "suyuna":
                assert not a["don"] and a["w"] == a["boy"]              # desen levhanın boyuna paralel
            if yon == "sofrasina":
                assert a["don"] and a["h"] == a["boy"]
            for b in q[i + 1:]:                                          # testere payı kadar aralık
                assert (a["x"] + a["w"] + testere <= b["x"] + 1e-6 or b["x"] + b["w"] + testere <= a["x"] + 1e-6
                        or a["y"] + a["h"] + testere <= b["y"] + 1e-6 or b["y"] + b["h"] + testere <= a["y"] + 1e-6)


@pytest.mark.parametrize("levha", (L366, L280))
@pytest.mark.parametrize("yon", ("suyuna", "sofrasina", "serbest"))
def test_yerlesim_gecerli(levha, yon):
    r = KS.yerlestir(PARCALAR, levha, yon, 4, 10)
    _gecerli(r, levha, 4, 10, yon)
    # sofrasına: 2100 mm'lik boy yan döndürülünce levhanın enine sığmaz → plaka sayısına katılmaz, bildirilir
    sigmaz = 4 if yon == "sofrasina" else 0
    assert r["parca_adet"] == 74 - sigmaz and sum(len(p["parcalar"]) for p in r["plakalar"]) == 74 - sigmaz
    assert sum(x["adet"] for x in r["sigmayan"]) == sigmaz
    net = sum(p["boy"] * p["en"] * p["adet"] for p in PARCALAR if not (sigmaz and p["boy"] == 2100)) / 1e6
    alt = net / (levha["boy"] * levha["en"] / 1e6)
    assert alt <= r["plaka_sayisi"] <= alt * 1.45 + 1                    # alt sınırın makul yakınında
    assert abs(r["net_m2"] - round(net, 2)) < 0.02 and 0 < r["fire"] < 50


def test_serbest_sabitten_kotu_degil_ve_sigmayan():
    for levha in (L366, L280):
        s = KS.yerlestir(PARCALAR, levha, "serbest")
        assert not s["sigmayan"]
        tam = [x for x in (KS.yerlestir(PARCALAR, levha, y) for y in ("suyuna", "sofrasina")) if not x["sigmayan"]]
        assert s["plaka_sayisi"] <= min(x["plaka_sayisi"] for x in tam)
        kucuk = PARCALAR[:4]                                   # hepsi iki yönde de sığar
        assert KS.yerlestir(kucuk, levha, "serbest")["plaka_sayisi"] <= min(
            KS.yerlestir(kucuk, levha, y)["plaka_sayisi"] for y in ("suyuna", "sofrasina"))
    # 3000 mm parça: 2800'lük levhaya sığmaz, 3660'a sığar; suyuna 2000 en sığmaz, sofrasına sığar
    assert KS.yerlestir([{"boy": 3000, "en": 500, "adet": 2, "ad": "Uzun"}], L280)["sigmayan"][0]["adet"] == 2
    assert KS.yerlestir([{"boy": 3000, "en": 500, "adet": 2, "ad": "Uzun"}], L366)["plaka_sayisi"] == 1
    assert KS.yerlestir([{"boy": 1000, "en": 2000, "adet": 1}], L366, "suyuna")["sigmayan"]
    assert KS.yerlestir([{"boy": 1000, "en": 2000, "adet": 1}], L366, "sofrasina")["plaka_sayisi"] == 1
    # tam sığan: kenar payı düşülünce levhanın tamamı kadar parça
    assert KS.yerlestir([{"boy": 3640, "en": 1810, "adet": 3}], L366, "suyuna", 4, 10)["plaka_sayisi"] == 3
    assert KS.yerlestir([{"boy": 3641, "en": 1810, "adet": 1}], L366, "suyuna", 4, 10)["sigmayan"]
    assert KS.yerlestir([], L366) == {**KS.yerlestir([], L366), "plaka_sayisi": 0, "plakalar": []}


def test_ayar_dogrulama():
    a = KS.ayar_dogrula({})
    assert [l["ad"] for l in a["levhalar"]] == ["3660 × 1830", "2800 × 2100"] and a["testere"] == 4 and a["kenar"] == 10
    a = KS.ayar_dogrula({"levhalar": [{"ad": "", "boy": "1220", "en": "2440"}, {"boy": "x", "en": 1}, {"boy": 99, "en": 99}],
                         "testere": "3,2", "kenar": "999"})
    assert a["levhalar"] == [{"ad": "2440 × 1220", "boy": 2440, "en": 1220}] and a["testere"] == 3.2 and a["kenar"] == 50


# ── akış ────────────────────────────────────────────────────────────────────
def _view(k):
    """Sahte motor: her dolap 2 yan + 2 tabla (MDF18), 1 arkalık (ARK8); 12 m bant, 8 minifix, 4 menteşe; kabin adediyle çarpar."""
    n = k["adet"]
    pl = [{"cins": "Yan", "ad": "Yan", "boy": 720, "en": 560, "kalinlik": 18, "adet": 2 * n, "malzeme": "MDF18", "bant": [1, 0, 0, 0],
           "panel_id": "side.l", "delik_ust": 6, "delik_alt": 0, "delik_yan": 2},
          {"cins": "Tabla", "ad": "Alt / üst", "boy": 564, "en": 560, "kalinlik": 18, "adet": 2 * n, "malzeme": "MDF18", "bant": [1, 0, 0, 0],
           "panel_id": "panel.b", "delik_ust": 0, "delik_alt": 0, "delik_yan": 4},
          {"cins": "Arkalık", "ad": "Arkalık", "boy": 700, "en": 580, "kalinlik": 8, "adet": 1 * n, "malzeme": "ARK8", "bant": [0, 0, 0, 0],
           "panel_id": "back", "delik_ust": 0, "delik_alt": 0, "delik_yan": 0}]
    return {"kabin": k, "govde": {"en": 600, "boy": 720, "derinlik": 560}, "gozler": [], "hata_var": False, "doktor": [],
            "ozet": {"parca": 5, "bant_m": 12.0 * n}, "ozellik": {"adet": n}, "parcalar2b": [], "parcalar3b": [], "parca_listesi": pl,
            "maliyet": [{"anahtar": "malzeme:MDF18", "ad": "Malzeme MDF18", "miktar": 1.4 * n, "birim": "m2"},
                        {"anahtar": "bant:PVC1", "ad": "Kenar bandi PVC1", "miktar": 12.0 * n, "birim": "m"}],
            "donati": [{"ad": "Minifix 15", "adet": 8 * n}, {"ad": "Menteşe", "adet": 4 * n}],
            "motor_surumu": "t", "tanim_surumu": "t", "sonuc": {}}


async def sahte_islem(kabin, islemler, rol, izinler):
    k = json.loads(json.dumps(kabin)) if kabin else None
    for i in islemler:
        if i["tip"] == "yeni":
            k = {"sablon": i["sablon"], "en": 600, "boy": 720, "derinlik": 560, "adet": 1, "uid": 1}
        elif i["tip"] == "ozellik" and "adet" in i.get("alanlar", {}):
            k["adet"] = i["alanlar"]["adet"]
        elif i["tip"] == "yeni_uid":
            k["uid"] += 1
    return _view(k)


async def sahte_bilgi(yenile=False):
    return {"kabin_sablonlari": [{"ad": "Alt Dolap", "en": 600, "boy": 720, "derinlik": 560}],
            "malzemeler": [{"kod": "MDF18", "ad": "MDF Beyaz", "kalinlik": 18}, {"kod": "ARK8", "ad": "Arkalık", "kalinlik": 8},
                           {"kod": "SUNTA18", "ad": "Suntalam Meşe", "kalinlik": 18}],
            "bantlar": [{"kod": "PVC1", "ad": "PVC 1 mm"}], "raylar": [], "menteseler": [], "arkaliklar": [], "kulplar": {},
            "eleman_sablonlari": {}}


@pytest.fixture(scope="module")
def o():
    from fastapi.testclient import TestClient
    import config
    import db
    config.DB_PATH = db.DB_PATH = os.path.join(tempfile.mkdtemp(), "kesim.db")
    db.init()
    import kabin_istemci
    kabin_istemci.islem, kabin_istemci.bilgi = sahte_islem, sahte_bilgi
    import main
    a = TestClient(main.app)
    assert a.post("/login", data={"username": "admin", "password": "admin123"}, follow_redirects=False).status_code == 303
    return {"db": db, "app": main.app, "TC": TestClient, "admin": a}


def test_kesim_akisi(o):
    db = o["db"]
    c = o["TC"](o["app"])
    assert c.get("/magaza/kesim", follow_redirects=False).headers["location"] == "/magaza/sepet"     # boş sepet
    url = c.post("/kabin/yeni", data={"sablon": "Alt Dolap"}, follow_redirects=False).headers["location"]
    assert c.post(url + "/sepet", json={"adet": 10}).status_code == 200
    c.post("/magaza/ekstra", data={"ad": "Raf", "malzeme": "SUNTA18", "boy": "1000", "en": "500", "adet": "4", "bant_ust": "1",
                                   "bant_kod": "PVC1"})
    assert "Kesim özeti" in c.get("/magaza/sepet").text

    import asyncio
    from routers import kesim as RK
    sahip = db.one("SELECT musteri FROM kabin_taslak")["musteri"]
    kalemler, ekstralar = RK._sepet(sahip)
    oz = asyncio.run(RK.hesapla(kalemler, ekstralar, {}))
    g = {x["malzeme"]: x for x in oz["gruplar"]}
    # adetler: motor adet=1 ile hesaplatılır, sepetteki 10 ile burada çarpılır (çift sayım yok)
    assert g["MDF18"]["parca_adet"] == 40 and g["ARK8"]["parca_adet"] == 10 and g["SUNTA18"]["parca_adet"] == 4
    assert oz["parca"] == 54 and oz["minifix"] == 80 and {d["ad"]: d["adet"] for d in oz["donati"]} == {"Minifix 15": 80, "Menteşe": 40}
    assert oz["delik"] == 10 * (2 * 8 + 2 * 4)
    assert {b["kod"]: b["metre"] for b in oz["bant"]} == {"PVC1": 120 + 4 * 0.5} and oz["bant_toplam"] == 122
    assert g["SUNTA18"]["yon"] == "suyuna" and g["SUNTA18"]["desenli"] and g["MDF18"]["yon"] == "serbest"   # ahşap desen → suyuna
    assert g["MDF18"]["levha"]["ad"] == "3660 × 1830" and g["MDF18"]["plaka_sayisi"] >= 3
    assert oz["plaka"] == sum(x["plaka_sayisi"] for x in oz["gruplar"])

    s = c.get("/magaza/kesim").text
    assert "MDF Beyaz" in s and "Suntalam Meşe" in s and "122 m" in s and "Minifix 15" in s and s.count('viewBox="0 0 3660 1830"') == oz["plaka"]     # plaka çizimleri (üst menüdeki simgeler hariç)
    assert "2800 × 2100" in s and "Sofrasına" in s
    # seçim: MDF için 2800×2100 + suyuna → kaydedilir, sonuç değişir
    r = c.post("/magaza/kesim", data={"levha:MDF18|18": "1", "yon:MDF18|18": "suyuna", "levha:ARK8|8": "9", "yon:ARK8|8": "x"},
               follow_redirects=False)
    assert r.headers["location"] == "/magaza/kesim"
    sec = json.loads(db.one("SELECT secim_json FROM kesim_secim WHERE musteri=?", (sahip,))["secim_json"])
    assert sec["MDF18|18"] == {"levha": 1, "yon": "suyuna"} and sec["ARK8|8"] == {"levha": 0, "yon": "suyuna"}
    oz2 = asyncio.run(RK.hesapla(kalemler, ekstralar, sec))
    g2 = {x["malzeme"]: x for x in oz2["gruplar"]}
    assert g2["MDF18"]["levha"]["ad"] == "2800 × 2100" and g2["MDF18"]["yon"] == "suyuna"
    assert all(not q["don"] for pl in g2["MDF18"]["plakalar"] for q in pl["parcalar"])

    # sipariş: seçim ve özet siparişe yazılır (misafir seçimi hesaba geçer)
    c.post("/magaza/kayit", data={"full_name": "Kesim", "username": "kesim@x.com", "password": "1234"})
    assert db.one("SELECT musteri FROM kesim_secim")["musteri"] == "kesim@x.com"
    r = c.post("/kabin/siparis", data={"proje": "Mutfak", "note": "Not"}, follow_redirects=False)
    oid = int(r.headers["location"].rsplit("/", 1)[1])
    od = db.one("SELECT * FROM cabinet_orders WHERE id=?", (oid,))
    kj = json.loads(od["kesim_json"])
    assert kj["secim"]["MDF18|18"] == {"levha": 1, "yon": "suyuna"}
    mdf = next(x for x in kj["ozet"]["sheets"] if x["material"] == "MDF18")
    assert mdf["sheet"] == {"length_mm": 2800, "width_mm": 2100} and mdf["grain"] == "suyuna" and mdf["sheet_count"] == g2["MDF18"]["plaka_sayisi"]
    assert kj["ozet"]["minifix"] == 80 and kj["ozet"]["holes"] == 240 and kj["ozet"]["edge_band_m"] == [{"code": "PVC1", "name": "PVC 1 mm", "meters": 122.0}]
    assert "KESİM ÖZETİ" in od["note"] and f"MDF Beyaz 18 mm: {mdf['sheet_count']} plaka × 2800 × 2100 (suyuna)" in od["note"]
    assert "PVC 1 mm 122 m" in od["note"] and "Minifix 15 80" in od["note"]
    assert "Not: Not" in c.get(f"/kabin/siparis/{oid}").text and "KESİM ÖZETİ" not in c.get(f"/kabin/siparis/{oid}").text
    from routers.titanium_api import _siparis_json
    assert _siparis_json(od)["cutting"]["minifix"] == 80

    # yönetici: sipariş kesim özeti + levha ayarı
    a = o["admin"]
    assert f"/titaniumcam/kabin/siparis/{oid}/kesim" in a.get(f"/titaniumcam/kabin/siparis/{oid}").text
    s = a.get(f"/titaniumcam/kabin/siparis/{oid}/kesim").text
    assert "MDF Beyaz" in s and "Minifix 15" in s and 'value="1" selected' in s
    a.post(f"/titaniumcam/kabin/siparis/{oid}/kesim", data={"levha:MDF18|18": "0", "yon:MDF18|18": "serbest"})
    assert json.loads(db.one("SELECT kesim_json FROM cabinet_orders WHERE id=?", (oid,))["kesim_json"])["secim"]["MDF18|18"]["levha"] == 0
    assert "/titaniumcam/kesim" in a.get("/titaniumcam/admin").text
    s = a.get("/titaniumcam/kesim").text
    assert 'value="3660"' in s and 'value="2100"' in s
    a.post("/titaniumcam/kesim", data={"ad": ["", "Kontra", ""], "boy": ["2800", "2440", ""], "en": ["2100", "1220", ""],
                                       "testere": "3", "kenar": "15"})
    ay = RK.kesim_ayar()
    assert [l["ad"] for l in ay["levhalar"]] == ["2800 × 2100", "Kontra"] and ay["testere"] == 3 and ay["kenar"] == 15
    assert "Kontra" in c.get(f"/kabin/siparis/{oid}").text or "Kontra" in a.get(f"/titaniumcam/kabin/siparis/{oid}/kesim").text
