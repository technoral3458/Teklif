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
        "thickness_mm": 18.0, "edge_band": {"ust": True, "alt": False, "sol": True, "sag": False}, "band_code": "PVC1",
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
