"""Ölçülü ek parça testleri (motor yerine sahte tanım listesi).

    python3 -m pytest tests/test_ekstra.py -v
"""
import json
import os
import sys
import tempfile
from urllib.parse import unquote

import pytest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)


async def sahte_bilgi(yenile=False):
    return {"kabin_sablonlari": [{"ad": "Alt Dolap", "en": 600, "boy": 860, "derinlik": 560}],
            "malzemeler": [{"kod": "MDF18", "ad": "MDF Beyaz", "kalinlik": 18}, {"kod": "SUNTA18", "ad": "Suntalam Meşe", "kalinlik": 18},
                           {"kod": "ARK8", "ad": "Arkalık", "kalinlik": 8}, {"kod": "KAPALI18", "ad": "Kapalı", "kalinlik": 18}],
            "bantlar": [{"kod": "PVC1", "ad": "PVC 1 mm"}, {"kod": "PVC2", "ad": "PVC 2 mm"}],
            "raylar": [], "menteseler": [], "arkaliklar": [], "kulplar": {}, "eleman_sablonlari": {}}


@pytest.fixture(scope="module")
def o():
    from fastapi.testclient import TestClient
    import config
    import db
    config.DB_PATH = db.DB_PATH = os.path.join(tempfile.mkdtemp(), "ekstra.db")
    db.init()
    import kabin_istemci
    kabin_istemci.bilgi = sahte_bilgi
    import main
    a = TestClient(main.app)
    assert a.post("/login", data={"username": "admin", "password": "admin123"}, follow_redirects=False).status_code == 303
    # fiyatlar: MDF 400 ₺/m², PVC1 10 ₺/m; kâr %50; müşteriye göster; bir malzeme müşteriye kapalı
    for tur, kod, fiyat, acik in (("malzeme", "MDF18", 400, 1), ("bant", "PVC1", 10, 1), ("malzeme", "KAPALI18", 100, 0)):
        db.execute("INSERT OR REPLACE INTO kabin_tanim (tur, kod, fiyat, acik) VALUES (?,?,?,?)", (tur, kod, fiyat, acik))
    db.execute("INSERT OR REPLACE INTO kabin_ayar (anahtar, deger) VALUES ('fiyat', ?)", (json.dumps({"kar": 50, "goster": True}),))
    return {"db": db, "app": main.app, "TC": TestClient, "admin": a}


RAF = {"ad": "Raf", "malzeme": "MDF18", "boy": "1000", "en": "500", "adet": "2", "bant_ust": "1", "bant_sol": "1",
       "bant_kod": "PVC1", "aciklama": "ön kenar bantlı"}


def test_ek_parca_akisi(o):
    db = o["db"]
    c = o["TC"](o["app"])                                     # misafir
    s = c.get("/magaza/sepet").text
    assert "Ölçülü ek parça" in s and "MDF Beyaz" in s and "Bantlanacak kenarlar" in s
    assert "Arkalık" not in s and "Kapalı" not in s           # ince levha ve müşteriye kapalı malzeme listede yok

    # doğrulama
    def hata(veri):
        return unquote(c.post("/magaza/ekstra", data=veri, follow_redirects=False).headers["location"])
    assert "Malzeme" in hata({**RAF, "malzeme": "KAPALI18"})
    assert "milimetre" in hata({**RAF, "en": "abc"})
    assert "arasında" in hata({**RAF, "boy": "5000"}) and "arasında" in hata({**RAF, "en": "10"})
    assert "Adet" in hata({**RAF, "adet": "0"})
    assert not db.query("SELECT 1 FROM ekstra_parca")

    r = c.post("/magaza/ekstra", data=RAF, follow_redirects=False)
    assert r.headers["location"] == "/magaza/sepet#ekparca"
    e = db.one("SELECT * FROM ekstra_parca")
    assert e["musteri"].startswith("guest:") and (e["boy"], e["en"], e["adet"], e["kalinlik"]) == (1000, 500, 2, 18)
    assert json.loads(e["bant_json"]) == {"ust": True, "alt": False, "sol": True, "sag": False} and e["bant_kod"] == "PVC1"
    # fiyat: 2 × (0,5 m² × 400 + (0,5 m üst + 1 m sol) × 10) × 1,5 = 645
    s = c.get("/magaza/sepet").text
    assert "Raf" in s and "1000 × 500 mm" in s and "bant: Üst, Sol" in s and "645 ₺" in s and "ön kenar bantlı" in s
    assert "Sipariş için giriş yapın" in s                    # yalnız ek parça ile de sipariş verilebilir

    # bantsız, fiyatı girilmemiş malzeme: tutar gösterilmez
    c.post("/magaza/ekstra", data={"ad": "", "malzeme": "SUNTA18", "boy": "2000", "en": "600", "bant_kod": "yok"})
    e2 = db.one("SELECT * FROM ekstra_parca ORDER BY id DESC")
    assert e2["ad"] == "Ek parça" and e2["bant_kod"] == "" and json.loads(e2["bant_json"]) == dict.fromkeys(("ust", "alt", "sol", "sag"), False)
    s = c.get("/magaza/sepet").text
    assert "bant: bantsız" in s and s.count("₺") == 1

    # başkası silemez; sahibi siler
    d = o["TC"](o["app"])
    d.post(f"/magaza/ekstra/{e2['id']}/sil")
    assert db.one("SELECT 1 FROM ekstra_parca WHERE id=?", (e2["id"],))
    c.post(f"/magaza/ekstra/{e2['id']}/sil")
    assert not db.one("SELECT 1 FROM ekstra_parca WHERE id=?", (e2["id"],))

    # üye ol → misafir parçası hesaba geçer → sipariş (dolapsız)
    c.post("/magaza/kayit", data={"full_name": "Ek Parça", "username": "ek@x.com", "password": "1234"})
    assert db.one("SELECT musteri FROM ekstra_parca WHERE id=?", (e["id"],))["musteri"] == "ek@x.com"
    r = c.post("/kabin/siparis", data={"proje": "Mutfak", "note": "Acil"}, follow_redirects=False)
    oid = int(r.headers["location"].rsplit("/", 1)[1])
    od = db.one("SELECT * FROM cabinet_orders WHERE id=?", (oid,))
    assert db.one("SELECT order_id FROM ekstra_parca WHERE id=?", (e["id"],))["order_id"] == oid
    assert od["note"].startswith("Acil") and "EK PARÇALAR" in od["note"]
    assert "- 2 × Raf: 1000 × 500 mm, MDF Beyaz, bant: Üst, Sol (PVC1) — ön kenar bantlı" in od["note"]
    assert "Sepetiniz boş" in c.get("/magaza/sepet").text      # siparişe geçen parça sepetten çıkar
    c.post(f"/magaza/ekstra/{e['id']}/sil")                    # siparişteki parça müşteri tarafından silinemez
    assert db.one("SELECT 1 FROM ekstra_parca WHERE id=?", (e["id"],))
    ms = c.get(f"/kabin/siparis/{oid}").text
    assert "Ölçülü ek parçalar" in ms and "Üst, Sol" in ms and "Not: Acil" in ms and "EK PARÇALAR (" not in ms

    # API ve yönetici
    from routers.titanium_api import _siparis_json
    j = _siparis_json(od)
    assert j["lines"] == [] and j["extra_panels"] == [{
        "name": "Raf", "qty": 2, "length_mm": 1000.0, "width_mm": 500.0, "material": "MDF18", "material_name": "MDF Beyaz",
        "thickness_mm": 18.0, "decor_code": "", "decor_name": "", "edge_band": {"ust": True, "alt": False, "sol": True, "sag": False}, "band_code": "PVC1", "hinges_per_piece": 0, "project": "",
        "note": "ön kenar bantlı"}]
    a = o["admin"]
    s = a.get(f"/titaniumcam/kabin/siparis/{oid}").text
    assert "Ölçülü ek parçalar" in s and "645 ₺" in s and "PVC1" in s
    a.post(f"/titaniumcam/kabin/ekstra/{e['id']}/sil")
    assert not db.one("SELECT 1 FROM ekstra_parca WHERE id=?", (e["id"],))
    # sipariş silinince ek parçaları da silinir
    c.post("/magaza/ekstra", data=RAF)
    r = c.post("/kabin/siparis", data={}, follow_redirects=False)
    oid2 = int(r.headers["location"].rsplit("/", 1)[1])
    a.post(f"/titaniumcam/kabin/siparis/{oid2}/sil")
    assert not db.query("SELECT 1 FROM ekstra_parca WHERE order_id=?", (oid2,))


def test_olcuye_kesim_sayfasi(o):
    """Tek ekranda parça listesi: canlı özet ve proje olarak sepete ekleme."""
    db = o["db"]
    c = o["TC"](o["app"])                                     # misafir
    s = c.get("/magaza/parca").text
    assert "Ölçüye kesim" in s and "Parça listesi" in s and 'data-kod="MDF18"' in s and 'data-doku="ahsap"' in s
    assert "Projeyi sepete ekle" in s and "KAPALI18" not in s and "ARK8" not in s      # kapalı ve ince levha seçilemez
    assert "/magaza/parca" in c.get("/").text

    govde = {"proje": "Çocuk odası", "bant_kod": "PVC1", "parcalar": [
        {"malzeme": "MDF18", "boy": "1000", "en": "500", "adet": 2, "bant": {"ust": True, "sol": True}},
        {"malzeme": "MDF18", "boy": "600,5", "en": "300", "adet": 1, "bant": {}, "mentese": 2}]}
    r = c.post("/magaza/parca/hesap", json=govde)
    assert r.status_code == 200, r.text
    h = r.json()
    assert h["mentese"] == 2
    assert h["adet"] == 3 and h["satir"] == 2 and h["plaka"] == 1 and h["bant_m"] == 3.0 and h["m2"] == 1.18
    assert [g["yon"] for g in h["gruplar"]] == ["döndürülebilir"] and not h["sigmayan"]
    # 2 raf: (0,5 m² × 400 + 1,5 m × 10) × 2 × 1,5 = 645; bantsız parça: 0,18015 × 400 × 1,5 = 108,09
    assert h["tutar"] == 753.09
    # iki malzemeli proje: malzeme başına ayrı levha; desenli olan döndürülmez; fiyatı girilmemiş malzemede tutar yok
    karma = {**govde, "parcalar": govde["parcalar"] + [{"malzeme": "SUNTA18", "boy": "700", "en": "400", "adet": 1}]}
    k = c.post("/magaza/parca/hesap", json=karma).json()
    assert [(g["malzeme"], g["yon"], g["plaka"]) for g in k["gruplar"]] == [("MDF18", "döndürülebilir", 1), ("SUNTA18", "desen boyuna", 1)]
    assert k["plaka"] == 2 and k["tutar"] is None

    # doğrulama: hesap da ekleme de aynı kuralla reddeder, hiçbir satır yazılmaz
    p0 = govde["parcalar"][0]
    for kotu, soz in (({**govde, "parcalar": [{**p0, "malzeme": "KAPALI18"}]}, "Malzeme"), ({**govde, "parcalar": []}, "En az bir"),
                      ({**govde, "parcalar": [{**p0, "mentese": 9}]}, "Menteşe"),
                      ({**govde, "parcalar": [p0, {**p0, "boy": "5000"}]}, "2. satır"),
                      ({**govde, "parcalar": [p0] * 81}, "en çok")):
        for yol in ("/magaza/parca/hesap", "/magaza/parca/ekle"):
            r = c.post(yol, json=kotu)
            assert r.status_code == 400 and soz in r.json()["hata"], (yol, r.text)
    once = len(db.query("SELECT 1 FROM ekstra_parca WHERE order_id=0"))

    r = c.post("/magaza/parca/ekle", json=govde)
    assert r.status_code == 200 and r.json()["url"] == "/magaza/sepet#ekparca"
    yeni = db.query("SELECT * FROM ekstra_parca WHERE order_id=0 ORDER BY id DESC LIMIT 2")
    assert len(db.query("SELECT 1 FROM ekstra_parca WHERE order_id=0")) == once + 2
    assert yeni[0]["ad"] == "Ek parça" and yeni[0]["boy"] == 600.5 and yeni[0]["bant_kod"] == "" and yeni[0]["mentese"] == 2
    assert yeni[0]["proje"] == yeni[1]["proje"] == "Çocuk odası" and yeni[0]["aciklama"] == ""
    from routers import ekstra as EK
    sepet = EK.sepet_ekstralari(yeni[0]["musteri"])
    assert "[Çocuk odası] 1 × Ek parça" in EK.ozet_metin(sepet) and "bantsız · 2 menteşe" in EK.ozet_metin(sepet)
    assert EK.api_json(sepet)[-1]["hinges_per_piece"] == 2 and EK.api_json(sepet)[-1]["project"] == "Çocuk odası"
    assert json.loads(yeni[1]["bant_json"]) == {"ust": True, "alt": False, "sol": True, "sag": False}
    assert yeni[1]["musteri"].startswith("guest:")
    # sepette parçalar proje adı altında toplanır; adsız proje sıradaki "Proje N" adını alır
    c.post("/magaza/parca/ekle", json={**govde, "proje": ""})
    c.post("/magaza/parca/ekle", json={**govde, "proje": "  "})
    s = c.get("/magaza/sepet").text
    assert "Çocuk odası" in s and "3 parça · 2 satır" in s and "Ayrıntıları göster" in s and "2 menteşe" in s
    assert "Proje 1" in s and "Proje 2" in s and "753 ₺" in s
    r = c.post("/magaza/ekstra/proje/sil", data={"proje": "Proje 2"}, follow_redirects=False)
    assert r.status_code == 303 and len(db.query("SELECT 1 FROM ekstra_parca WHERE order_id=0")) == once + 4
    # başkasının projesi silinemez
    o["TC"](o["app"]).post("/magaza/ekstra/proje/sil", data={"proje": "Proje 1"})
    assert len(db.query("SELECT 1 FROM ekstra_parca WHERE order_id=0")) == once + 4


def test_olcuye_kesim_bantlari(o):
    """Yönetici ölçüye kesim için kendi bant seçeneklerini tanımlar (ör. 0,80 mm); fiyat oradan alınır."""
    from routers import ekstra as EK
    a, c = o["admin"], o["TC"](o["app"])
    assert EK.parca_bantlar() == [] and "PVC 1 mm" in c.get("/magaza/parca").text
    assert "kenar bandı seçenekleri" in a.get("/titaniumcam/kesim").text
    a.post("/titaniumcam/kesim/bant", data={"bant_ad": ["PVC 0,40 mm", " PVC 0,80 mm ", "", "PVC 0,40 mm"], "bant_fiyat": ["5", "8,5", "3", "9"]},
           follow_redirects=False)
    assert EK.parca_bantlar() == [{"kod": "PVC 0,40 mm", "ad": "PVC 0,40 mm", "fiyat": 5.0}, {"kod": "PVC 0,80 mm", "ad": "PVC 0,80 mm", "fiyat": 8.5}]
    s = c.get("/magaza/parca").text
    assert 'data-bantkod="PVC 0,80 mm"' in s and "PVC 1 mm" not in s
    p = {"malzeme": "MDF18", "boy": "1000", "en": "500", "adet": 1, "bant": {"sol": True}}
    # 0,5 m² × 400 + 1 m × bant fiyatı, kâr %50
    assert c.post("/magaza/parca/hesap", json={"parcalar": [{**p, "bant_kod": "PVC 0,80 mm"}]}).json()["tutar"] == 312.75
    assert c.post("/magaza/parca/hesap", json={"parcalar": [p]}).json()["tutar"] == 307.5          # seçilmezse ilk bant
    c.post("/magaza/parca/ekle", json={"proje": "Bant", "parcalar": [{**p, "bant_kod": "PVC 0,80 mm"}, {**p, "bant_kod": "YOK"}]})
    assert [r["bant_kod"] for r in o["db"].query("SELECT bant_kod FROM ekstra_parca WHERE proje='Bant' ORDER BY id")] == ["PVC 0,80 mm", "PVC 0,40 mm"]
    assert "(PVC 0,80 mm)" in c.get("/magaza/sepet").text
    a.post("/titaniumcam/kesim/bant", data={"bant_ad": ["", ""], "bant_fiyat": ["", ""]}, follow_redirects=False)
    assert EK.parca_bantlar() == [] and "PVC 1 mm" in c.get("/magaza/parca").text


def test_cekmece_ayari(o):
    """Yöneticinin çekmece ayarı müşterinin çekmece işlemlerine uygulanır; müşteri kasa alanlarını kendi belirleyemez."""
    from routers.kabin import cekmece_ayar, cekmece_islemi, cekmece_islemleri
    a = o["admin"]
    assert cekmece_ayar() == {"kasa_malzeme": "", "ic_acik": True, "ic_yan_bosluk": 0.0}
    ekle = {"tip": "ekle", "tur": "cekmece", "adet": 3, "secenek": {"raytipi": "R1", "ic": True, "kasa_kalinlik": 3, "kasa_malzeme": "X",
                                                                    "kasa_bosluk_sol": 45}}
    # ayar yokken: şablon değeri kalır, müşterinin gönderdiği kasa alanları atılır; kapama seçilmediyse iki yan da 0
    assert cekmece_islemi(ekle, "musteri")["secenek"] == {"raytipi": "R1", "ic": True, "kasa_bosluk_sol": 0, "kasa_bosluk_sag": 0}
    assert cekmece_islemi(ekle, "yonetici") is ekle                       # yönetici editörü kendi değerini yollar
    # yan kapama: seçilen yanda kasa pay kadar daralır (pay girilmemişse 18 mm)
    kap = lambda yan: cekmece_islemi({**ekle, "secenek": {"raytipi": "R1", "ic": True, "kapama": yan}}, "musteri")["secenek"]  # noqa: E731
    assert (kap("sol")["kasa_bosluk_sol"], kap("sol")["kasa_bosluk_sag"]) == (18.0, 0) and "kapama" not in kap("sol")
    assert (kap("sag")["kasa_bosluk_sol"], kap("sag")["kasa_bosluk_sag"]) == (0, 18.0)
    assert (kap("iki")["kasa_bosluk_sol"], kap("iki")["kasa_bosluk_sag"]) == (18.0, 18.0)
    # müşteri yan boşluğu kendisi girebilir (1–50 mm); sınır dışı değer yok sayılır
    payli = lambda pay: cekmece_islemi({**ekle, "secenek": {"raytipi": "R1", "ic": True, "kapama": "sol", "kapama_pay": pay}}, "musteri")["secenek"]  # noqa: E731
    assert payli(32)["kasa_bosluk_sol"] == 32.0 and "kapama_pay" not in payli(32)
    assert payli(80)["kasa_bosluk_sol"] == 18.0 and payli("x")["kasa_bosluk_sol"] == 18.0
    # iç çekmece yerleşimi: önden geri ve yanlardan içeri yalnız iç çekmecede ve sınır içinde geçer
    yer = lambda ic, **k: cekmece_islemi({**ekle, "secenek": {"raytipi": "R1", "ic": ic, **k}}, "musteri")["secenek"]  # noqa: E731
    assert (yer(True, ic_geri=40, ic_yan_pay=12)["ic_geri"], yer(True, ic_geri=40, ic_yan_pay=12)["ic_yan_pay"]) == (40.0, 12.0)
    assert "ic_geri" not in yer(True, ic_geri=900) and "ic_yan_pay" not in yer(True, ic_yan_pay="x")
    assert "ic_geri" not in yer(False, ic_geri=40, ic_yan_pay=12) and "ic_yan_pay" not in yer(False, ic_geri=40, ic_yan_pay=12)
    # kapama çıtası: yalnız iç çekmecede kapama seçilince istenir; müşteri bu bayrağı kendisi gönderemez
    tam = lambda sec, **k: cekmece_islemi({**ekle, **k, "secenek": {"raytipi": "R1", **sec}}, "musteri")  # noqa: E731
    assert tam({"ic": True, "kapama": "sag"})["kapama_cita"] is True
    assert "kapama_cita" not in tam({"ic": True}, kapama_cita=True) and "kapama_cita" not in tam({"ic": False, "kapama": "iki"}, kapama_cita=True)
    # dış çekmecede kapama yok sayılır
    assert cekmece_islemi({**ekle, "secenek": {"raytipi": "R1", "ic": False, "kapama": "iki"}}, "musteri")["secenek"] == {"raytipi": "R1", "ic": False}

    r = a.post("/titaniumcam/kabin/modeller/cekmece-ayar", data={"kasa_malzeme": "YOK18"}, follow_redirects=False)
    assert "tanımlarda+yok" in unquote(r.headers["location"]) and cekmece_ayar()["kasa_malzeme"] == ""
    a.post("/titaniumcam/kabin/modeller/cekmece-ayar", data={"kasa_malzeme": "MDF18", "ic_yan_bosluk": "12,5", "ic_acik": "1"}, follow_redirects=False)
    assert cekmece_ayar() == {"kasa_malzeme": "MDF18", "ic_acik": True, "ic_yan_bosluk": 12.5}
    assert kap("sag") == {"raytipi": "R1", "ic": True, "kasa_malzeme": "MDF18", "kasa_bosluk_sol": 0, "kasa_bosluk_sag": 12.5}
    duz = {"tip": "grup_duzenle", "id": "c1", "secenek": {"raytipi": "R1", "ic": False}}
    assert cekmece_islemi(duz, "musteri")["secenek"] == {"raytipi": "R1", "ic": False, "kasa_malzeme": "MDF18"}
    # ray sorgusuna malzeme eklenmez; kapak düzenleme ve başka işlemler değişmez
    assert cekmece_islemi({"tip": "ray_kontrol", "sablon": "S", "secenek": {"ic": True}}, "musteri")["secenek"] == {"ic": True}
    kapak = {"tip": "grup_duzenle", "id": "k1", "secenek": {"tip": "DISTAN"}}
    assert cekmece_islemi(kapak, "musteri") is kapak and cekmece_islemi({"tip": "goster"}, "musteri") == {"tip": "goster"}

    # kulpsuz çekmecede önler arası boşluk: ayrı özellik işlemine çevrilir, izin yalnız o işlem için eklenir
    isl, ek = cekmece_islemleri([{**duz, "ara": "12,5"}, {"tip": "goster"}], "musteri")
    assert isl[0] == {"tip": "ozellik", "alanlar": {"ustustekapakarasi": 12.5}} and "ara" not in isl[1] and isl[1]["id"] == "c1"
    assert ek == {"ustustekapakarasi"} and isl[2] == {"tip": "goster"}
    for kotu in (41, -1, "x"):
        isl, ek = cekmece_islemleri([{**duz, "ara": kotu}], "musteri")
        assert len(isl) == 1 and "ara" not in isl[0] and not ek
    # çekmece dışı işlemde "ara" hiçbir şey yapmaz; yöneticide dokunulmaz
    assert cekmece_islemleri([{**kapak, "ara": 10}], "musteri") == ([{**kapak, "ara": 10}], set())
    assert cekmece_islemleri([{**duz, "ara": 10}], "yonetici") == ([{**duz, "ara": 10}], set())

    # iç çekmece müşteriye kapatılırsa seçenek atılır
    a.post("/titaniumcam/kabin/modeller/cekmece-ayar", data={"kasa_malzeme": ""}, follow_redirects=False)
    assert cekmece_ayar() == {"kasa_malzeme": "", "ic_acik": False, "ic_yan_bosluk": 0.0}
    assert cekmece_islemi(ekle, "musteri")["secenek"] == {"raytipi": "R1"}


def test_musteri_silme(o):
    """Yönetici müşteri hesabını siler: taslak ve sepet gider, sipariş kalır; yönetici hesabı silinmez."""
    db, a = o["db"], o["admin"]
    uid = db.execute("INSERT INTO membrane_users (username, password_hash, role) VALUES (?,?,?)", ("ali@x.com", "x", "customer"))
    tid = db.execute("INSERT INTO kabin_taslak (musteri, kabin_json) VALUES (?,?)", ("ali@x.com", "{}"))
    db.execute("INSERT INTO kabin_taslak_surum (taslak_id, sira, kabin_json) VALUES (?,?,?)", (tid, 0, "{}"))
    db.execute("INSERT INTO ekstra_parca (musteri, order_id, malzeme, en, boy) VALUES (?,?,?,?,?)", ("ali@x.com", 0, "MDF18", 100, 100))
    db.execute("INSERT INTO ekstra_parca (musteri, order_id, malzeme, en, boy) VALUES (?,?,?,?,?)", ("ali@x.com", 7, "MDF18", 100, 100))
    yon = db.one("SELECT id FROM membrane_users WHERE role='admin'")["id"]
    a.post(f"/titaniumcam/ayarlar/musteri/{yon}/sil", follow_redirects=False)
    assert db.one("SELECT id FROM membrane_users WHERE id=?", (yon,))
    r = a.post(f"/titaniumcam/ayarlar/musteri/{uid}/sil", follow_redirects=False)
    assert r.status_code == 303
    assert not db.one("SELECT id FROM membrane_users WHERE id=?", (uid,))
    assert not db.query("SELECT id FROM kabin_taslak WHERE musteri='ali@x.com'") and not db.query("SELECT id FROM kabin_taslak_surum WHERE taslak_id=?", (tid,))
    assert [x["order_id"] for x in db.query("SELECT order_id FROM ekstra_parca WHERE musteri='ali@x.com'")] == [7]


def test_kartela(o):
    """Renk kartelası: yalnız açık renk seçilebilir; renk parçaya ve API'ye yazılır; her renk ayrı levha grubudur."""
    from routers import ekstra as EK, kartela as KT
    db = o["db"]
    db.execute("DELETE FROM kartela")
    db.execute("INSERT INTO kartela (kod, ad, grup, doku, aktif) VALUES ('K1','Antrasit','MDF Lam','mat',1), ('K2','Ceviz','MDF Lam','ahsap',1), ('K3','Kapalı','MDF Lam','mat',0)")
    assert [r["kod"] for r in KT.aktifler()] == ["K1", "K2"] and KT.bul("K3") is None
    mal = [{"kod": "M18", "ad": "MDF Lam", "kalinlik": 18}]
    satir = lambda rk: EK.satir_dogrula({"malzeme": "M18", "en": "400", "boy": "800", "adet": "2", "renk_kod": rk}, mal, [])  # noqa: E731
    k1, h = satir("K1")
    assert not h and (k1["renk_kod"], k1["renk_ad"]) == ("K1", "Antrasit")
    assert satir("K3")[0] is None and satir("YOK")[0] is None            # kapalı / olmayan renk geçmez
    assert satir("")[0]["renk_kod"] == ""
    k2, _h = satir("K2")
    oz = EK.parca_ozeti([k1, k2])
    assert [(g["malzeme_ad"], g["yon"]) for g in oz["gruplar"]] == [("MDF Lam · Antrasit", "döndürülebilir"), ("MDF Lam · Ceviz", "desen boyuna")]
    EK._yaz("kartela-test", k1)
    e = EK.sepet_ekstralari("kartela-test")[0]
    assert e["malzeme_ad"] == "MDF Lam · Antrasit (K1)"
    a = EK.api_json([e])[0]
    assert (a["material_name"], a["decor_code"], a["decor_name"]) == ("MDF Lam", "K1", "Antrasit")
    db.execute("DELETE FROM ekstra_parca WHERE musteri='kartela-test'")
    db.execute("DELETE FROM kartela")
