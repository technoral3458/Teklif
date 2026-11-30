"""Koltuk iskeleti testleri (motor gerekmez).

    python3 -m pytest tests/test_koltuk.py -v
"""
import io
import json
import os
import re
import sys
import tempfile
import zipfile

import pytest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

import koltuk as K  # noqa: E402
import koltuk_ai  # noqa: E402

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x35\x81\x84\x00\x00\x00\x00IEND\xaeB`\x82")

BICIMLER = ({}, {"ok": 0, "boy": 2200}, {"ok": 900, "asimetri": 60, "boy": 3600}, {"ok": -500},
            {"plaka_boy": 2440, "plaka_en": 1220}, {"boy": 5000, "ok": 1500, "derinlik": 1400},
            {"boy": 1200, "derinlik": 700, "ok": 100})


def test_parametre_dogrulama():
    p = K.parametre_dogrula({"boy": "3000", "ok": "99999", "kalinlik": "abc", "kol_kalinlik": 50})
    assert p["boy"] == 3000 and p["kalinlik"] == 18
    assert p["ok"] == 0.6 * (3000 - 1000)                     # kavis sınırlanır
    assert p["kol_kalinlik"] == 120                           # alt sınır (sırt kalınlığının yarısından az olamaz)
    with pytest.raises(K.KoltukHatasi, match="Boy"):
        K.parametre_dogrula({"boy": 1200, "derinlik": 1100})
    with pytest.raises(K.KoltukHatasi, match="Oturum"):
        K.parametre_dogrula({"oturum_yuk": 350, "oturum_sunger": 200, "ayak_yuk": 100})
    with pytest.raises(K.KoltukHatasi, match="Sırt"):
        K.parametre_dogrula({"sirt_yuk": 550, "oturum_yuk": 550, "oturum_sunger": 0})


@pytest.mark.parametrize("ham", BICIMLER)
def test_iskelet_gecerli(ham):
    p = K.parametre_dogrula(ham)
    isk = K.iskelet(p)
    P, z = isk["plan"], isk["kotlar"]
    turler = {q["tur"] for q in isk["parcalar"]}
    assert {"taban", "oturum", "sirt", "dikme", "kol"} <= turler
    kodlar = [q["kod"] for q in isk["parcalar"]]
    assert len(kodlar) == len(set(kodlar))
    for q in isk["parcalar"]:
        g = q["poly"]
        assert g.is_valid and g.geom_type == "Polygon" and g.area > 500, q["kod"]
        if q["yer"]["tip"] == "yatay" and q["tur"] != "ek":
            assert g.buffer(-1).within(P["isk"].buffer(1)), q["kod"]          # kuşaklar iskelet sınırının içinde
        if q["yer"]["tip"] == "dikey":
            x0, y0, x1, y1 = g.bounds
            assert x0 >= -0.01 and y0 >= z["taban"] - 0.01 and y1 <= z["sirt"] - p["kalinlik"] + 0.01
    # dış ölçü: uçtan uca boy ve derinlik tutar
    x0, y0, x1, y1 = P["dis"].bounds
    assert abs((x1 - x0) - p["boy"]) < 2
    if p["ok"] == 0:
        assert abs((y1 - y0) - p["derinlik"]) < 2
    # iskelet, kaplama payı kadar içeride
    assert P["isk"].within(P["dis"]) and abs(P["dis"].exterior.distance(P["isk"].exterior) - p["kaplama"]) < 1
    # dikme aralığı isteneni aşmaz
    n = sum(q["tur"] == "dikme" for q in isk["parcalar"])
    assert P["M"].length / max(1, n - 1) <= p["dikme_aralik"] + 1


def test_dikme_centikleri():
    p = K.parametre_dogrula({})
    isk = K.iskelet(p)
    z, T, w = isk["kotlar"], p["kalinlik"], p["kusak_gen"]
    d = next(q for q in isk["parcalar"] if q["kod"] == "D3")["poly"]
    from shapely.geometry import Point, box
    x0, y0, x1, y1 = d.bounds
    assert y0 == z["taban"] and y1 == z["sirt"] - T
    # taban kuşağı çentiği: arka ve ön uçta alt T kadar boş
    assert not d.contains(Point(w / 2, z["taban"] + T / 2)) and not d.contains(Point(x1 - w / 2, z["taban"] + T / 2))
    assert d.contains(Point(x1 / 2, z["taban"] + T / 2))
    # oturum kuşağı çentiği: önde ve sırt dibinde üstten T kadar boş, ortası oturum kotunda
    assert not d.contains(Point(x1 - w / 2, z["oturum"] - T / 2)) and d.contains(Point(x1 / 2, z["oturum"] - T / 2))
    # çentik genişliği kuşak + boşluk
    alt = d.intersection(box(0, z["taban"], x1, z["taban"] + T - 0.1))
    assert abs((x1 - 2 * (w + K.TOL)) - (alt.bounds[2] - alt.bounds[0])) < 0.5
    # sırt bölümü oturumdan yüksek
    assert d.contains(Point(20, z["sirt"] - T - 5)) and not d.contains(Point(x1 - 20, z["sirt"] - T - 5))


@pytest.mark.parametrize("ham", BICIMLER)
def test_yerlesim_ve_dxf(ham):
    p = K.parametre_dogrula(ham)
    isk = K.iskelet(p)
    plakalar = K.yerlestir(isk["parcalar"], p)
    assert sum(len(pl["parcalar"]) for pl in plakalar) == len(isk["parcalar"])
    alan = {q["kod"]: q["poly"].area for q in isk["parcalar"]}
    for pl in plakalar:
        for i, q in enumerate(pl["parcalar"]):
            x0, y0, x1, y1 = q["poly"].bounds
            assert x0 >= p["takim"] and y0 >= p["takim"] and x1 <= p["plaka_boy"] - p["takim"] and y1 <= p["plaka_en"] - p["takim"]
            assert abs(q["poly"].area - alan[q["kod"]]) < 1                 # döndürme / taşıma biçimi bozmaz
            for r in pl["parcalar"][i + 1:]:
                assert q["poly"].distance(r["poly"]) >= p["takim"], (q["kod"], r["kod"])   # takım payı
    s = K.dxf(plakalar[0], p, "Deneme ğüş")
    assert s.endswith("0\nEOF\n") and s.count("0\nSECTION\n") == s.count("0\nENDSEC\n") == 2
    assert s.count("0\nPOLYLINE\n") == s.count("0\nSEQEND\n") >= len(plakalar[0]["parcalar"]) + 1
    assert "KESIM" in s and "ISARET" in s and "Deneme gus" in s and s.isascii()
    kodlar = re.findall(r"0\nTEXT\n8\nYAZI\n(?:.+\n){6}1\n(.+)\n", s)
    assert {q["kod"] for q in plakalar[0]["parcalar"]} <= set(kodlar)


def test_paket_zip():
    p = K.parametre_dogrula({})
    veri, isk, plakalar = K.paket(p, "Hilal koltuk")
    with zipfile.ZipFile(io.BytesIO(veri)) as z:
        adlar = z.namelist()
        assert [a for a in adlar if a.endswith(".dxf")] == [f"plaka_{i:02d}.dxf" for i in range(1, len(plakalar) + 1)]
        csv = z.read("parca_listesi.csv").decode("utf-8-sig").splitlines()
        assert csv[0] == "kod;parca;tur;en_mm;boy_mm;plaka" and len(csv) == len(isk["parcalar"]) + 1
        assert all(satir.split(";")[5] for satir in csv[1:])                 # her parça bir plakada
        assert "ISARET" in z.read("oku.txt").decode()


def test_ai_tahmin(monkeypatch):
    import asyncio
    import types
    p, ac = koltuk_ai.parametreye({"form": "duz", "ok_orani": 0.3, "asimetri": 50, "derinlik_orani": 0.9, "sirt_yuk_orani": 0.25,
                                    "oturum_yuk_mm": 9999, "sirt_kalinlik_mm": 230, "kol_kalinlik_mm": 260, "aciklama": "a"}, 3000, 800)
    assert p["ok"] == 0 and p["derinlik"] == 1500 and p["sirt_yuk"] == 800 and p["oturum_yuk"] == 550 and ac == "a"
    gelen = {}

    class Mesajlar:
        async def create(self, **kw):
            gelen.update(kw)
            t = json.dumps({"form": "bobrek", "ok_orani": 0.2, "asimetri": 30, "derinlik_orani": 0.33, "sirt_yuk_orani": 0.25,
                            "oturum_yuk_mm": 420, "sirt_kalinlik_mm": 220, "kol_kalinlik_mm": 240, "aciklama": "Böbrek form."})
            return types.SimpleNamespace(stop_reason="end_turn", content=[types.SimpleNamespace(type="text", text=t)])

    import anthropic
    monkeypatch.setattr(anthropic, "AsyncAnthropic", lambda **kw: types.SimpleNamespace(beta=types.SimpleNamespace(messages=Mesajlar())))
    p, ac = asyncio.run(koltuk_ai.tahmin(PNG, "image/png", 3000, 0, "sk-ant-x"))
    assert p["ok"] == 600 and p["asimetri"] == 30 and ac == "Böbrek form."
    icerik = gelen["messages"][0]["content"]
    assert icerik[0]["type"] == "image" and icerik[0]["source"]["media_type"] == "image/png" and "3000 mm" in icerik[1]["text"]
    assert gelen["output_config"]["format"]["schema"] == koltuk_ai._SEMA
    K.iskelet(K.parametre_dogrula(p))                                       # tahmin kurulabilir iskelet verir


@pytest.fixture(scope="module")
def o():
    from fastapi.testclient import TestClient
    import config
    import db
    config.DB_PATH = db.DB_PATH = os.path.join(tempfile.mkdtemp(), "koltuk.db")
    db.init()
    os.environ.pop("ANTHROPIC_API_KEY", None)
    import main
    import routers.koltuk as RK
    RK.FOTO_DIZIN = tempfile.mkdtemp()
    a = TestClient(main.app)
    assert a.post("/login", data={"username": "admin", "password": "admin123"}, follow_redirects=False).status_code == 303
    return {"db": db, "app": main.app, "TC": TestClient, "admin": a, "RK": RK}


def test_koltuk_akisi(o, monkeypatch):
    a, db = o["admin"], o["db"]
    # yönetici girişi olmadan açılmaz
    m = o["TC"](o["app"])
    assert m.get("/titaniumcam/koltuk", follow_redirects=False).headers["location"] == "/login"
    assert m.get("/titaniumcam/koltuk/1/dxf.zip", follow_redirects=False).status_code == 303
    assert "Koltuk iskeleti" in a.get("/titaniumcam/admin").text
    # mağaza menüsünde Koltuk bağlantısı yalnız yönetici oturumunda görünür
    assert "Koltuk tasarla" in m.get("/").text and "/titaniumcam/admin" not in m.get("/").text
    assert "/titaniumcam/admin" in a.get("/").text
    s = a.get("/titaniumcam/koltuk").text
    assert "İskeleti tasarla" in s and "Henüz koltuk projesi yok" in s

    # fotoğrafsız: boy santimetre yazılsa da mm'ye çevrilir
    r = a.post("/titaniumcam/koltuk/yeni", data={"boy": "300", "ad": "Hilal"}, follow_redirects=False)
    pid = int(r.headers["location"].rsplit("/", 1)[1])
    assert json.loads(db.one("SELECT parametre_json FROM koltuk_proje WHERE id=?", (pid,))["parametre_json"])["boy"] == 3000
    assert "CNC dosyalarını indir" in a.get(f"/titaniumcam/koltuk/{pid}").text

    j = a.post(f"/titaniumcam/koltuk/{pid}/hesapla", json={"p": {"ok": 800, "dikme_aralik": 300}, "ad": "Hilal 3 m"}).json()
    assert j["p"]["ok"] == 800 and j["ozet"]["plaka"] >= 1 and j["plan"]["band"] and j["plakalar"][0]["parcalar"]
    assert any(q["yer"]["tip"] == "dikey" for q in j["parcalar"]) and any(q["ic"] for q in j["parcalar"] if q["tur"] == "taban") is not None
    kayit = db.one("SELECT * FROM koltuk_proje WHERE id=?", (pid,))
    assert kayit["ad"] == "Hilal 3 m" and json.loads(kayit["parametre_json"])["dikme_aralik"] == 300
    r = a.post(f"/titaniumcam/koltuk/{pid}/hesapla", json={"p": {"derinlik": 1400, "boy": 1500}})
    assert r.status_code == 422 and "Boy" in r.json()["error"]
    assert json.loads(db.one("SELECT parametre_json FROM koltuk_proje WHERE id=?", (pid,))["parametre_json"])["boy"] == 3000   # hatalı kayıt yazılmaz

    z = a.get(f"/titaniumcam/koltuk/{pid}/dxf.zip")
    assert z.status_code == 200 and z.headers["content-type"] == "application/zip" and "hilal_3_m_iskelet.zip" in z.headers["content-disposition"]
    assert "plaka_01.dxf" in zipfile.ZipFile(io.BytesIO(z.content)).namelist()

    # fotoğraf: geçersiz tür reddedilir
    r = a.post("/titaniumcam/koltuk/yeni", data={"boy": "3000"}, files={"foto": ("x.png", b"<svg/>", "image/png")}, follow_redirects=False)
    assert "PNG" in r.headers["location"]
    # fotoğraf + yapay zekâ
    from routers import stand as RS

    async def tahmin(foto, medya, boy, yuk, anahtar):
        assert foto == PNG and medya == "image/png" and boy == 3200 and anahtar == "sk-ant-k"
        return {"boy": boy, "ok": 700, "asimetri": 40, "derinlik": 1050}, "Böbrek form, sırt yüksekliği tahmini."
    monkeypatch.setattr(RS, "ai_anahtari", lambda: "sk-ant-k")
    monkeypatch.setattr(koltuk_ai, "tahmin", tahmin)
    r = a.post("/titaniumcam/koltuk/yeni", data={"boy": "3.2"}, files={"foto": ("k.png", PNG, "image/png")}, follow_redirects=False)
    pid2 = int(r.headers["location"].rsplit("/", 1)[1])
    k2 = db.one("SELECT * FROM koltuk_proje WHERE id=?", (pid2,))
    p2 = json.loads(k2["parametre_json"])
    assert (p2["boy"], p2["ok"], p2["asimetri"], p2["derinlik"]) == (3200, 700, 40, 1050)
    assert "Yapay zekâ tahmini: Böbrek form" in k2["ai_not"] and re.fullmatch(r"[0-9a-f]{32}\.png", k2["foto"])
    s = a.get(f"/titaniumcam/koltuk/{pid2}").text
    assert "Böbrek form" in s and f"/titaniumcam/koltuk/foto/{k2['foto']}" in s
    f = a.get(f"/titaniumcam/koltuk/foto/{k2['foto']}")
    assert f.content == PNG and f.headers["x-content-type-options"] == "nosniff"
    assert a.get("/titaniumcam/koltuk/foto/..%2Fkoltuk.db").status_code == 404
    # yapay zekâ hata verirse varsayılan ölçülerle proje yine açılır
    async def bozuk(*a_, **k_):
        raise RuntimeError("x")
    monkeypatch.setattr(koltuk_ai, "tahmin", bozuk)
    r = a.post("/titaniumcam/koltuk/yeni", data={"boy": "2800"}, files={"foto": ("k.png", PNG, "image/png")}, follow_redirects=False)
    k3 = db.one("SELECT * FROM koltuk_proje WHERE id=?", (int(r.headers["location"].rsplit("/", 1)[1]),))
    assert "kullanılamadı" in k3["ai_not"] and json.loads(k3["parametre_json"])["boy"] == 2800

    # kopyala / sil (fotoğraf başka projede kullanılıyorsa dosya kalır)
    r = a.post(f"/titaniumcam/koltuk/{pid2}/kopyala", follow_redirects=False)
    pid4 = int(r.headers["location"].rsplit("/", 1)[1])
    a.post(f"/titaniumcam/koltuk/{pid2}/sil")
    assert os.path.exists(os.path.join(o["RK"].FOTO_DIZIN, k2["foto"]))
    a.post(f"/titaniumcam/koltuk/{pid4}/sil")
    assert not os.path.exists(os.path.join(o["RK"].FOTO_DIZIN, k2["foto"]))
    assert a.get(f"/titaniumcam/koltuk/{pid4}", follow_redirects=False).status_code == 303


def test_musteri_koltuk_akisi(o):
    db = o["db"]
    c = o["TC"](o["app"])                                     # misafir
    s = c.get("/koltuk").text
    assert "Hayalinizdeki koltuğu tasarlayın" in s and "Koltuğu tasarla" in s
    r = c.post("/koltuk/yeni", data={"boy": "300", "yukseklik": "80"}, files={"foto": ("k.png", PNG, "image/png")},
               follow_redirects=False)
    url = r.headers["location"]
    pid = int(url.rsplit("/", 1)[1])
    kayit = db.one("SELECT * FROM koltuk_proje WHERE id=?", (pid,))
    p0 = json.loads(kayit["parametre_json"])
    assert kayit["sahip"].startswith("guest:") and p0["boy"] == 3000 and p0["sirt_yuk"] == 800
    s = c.get(url).text
    assert "Teklif iste" in s and "dxf.zip" not in s and "Plakalar" not in s and 'name="plaka_boy"' not in s
    assert 'name="takim"' not in s and 'name="ok"' in s and f"/koltuk/foto/{kayit['foto']}" in s
    assert c.get(f"/koltuk/foto/{kayit['foto']}").content == PNG

    # hesap: üretim ayarları müşteriden kabul edilmez, plaka yerleşimi gönderilmez
    j = c.post(f"/koltuk/{pid}/hesapla", json={"p": {"ok": 400, "plaka_boy": 1000, "kalinlik": 12}}).json()
    assert j["p"]["ok"] == 400 and j["p"]["plaka_boy"] == p0["plaka_boy"] and j["p"]["kalinlik"] == 18 and j["plakalar"] == []
    assert j["parcalar"] and j["plan"]["dis"]
    # CNC dosyası müşteriye yok; yönetici adresi giriş ister
    assert c.get(f"/koltuk/{pid}/dxf.zip", follow_redirects=False).status_code in (404, 405)
    assert c.get(f"/titaniumcam/koltuk/{pid}/dxf.zip", follow_redirects=False).headers["location"] == "/login"
    # başkası göremez, değiştiremez
    d = o["TC"](o["app"])
    assert d.get(url, follow_redirects=False).headers["location"] == "/koltuk"
    assert d.post(f"/koltuk/{pid}/hesapla", json={"p": {"ok": 0}}).status_code == 404
    d.post(f"/koltuk/{pid}/sil")
    assert db.one("SELECT 1 FROM koltuk_proje WHERE id=?", (pid,))

    # teklif: giriş ister → üye olunca misafir projesi hesaba geçer
    r = c.post(f"/koltuk/{pid}/talep", data={"not": "Krem buklet"}, follow_redirects=False)
    assert r.headers["location"] == f"/magaza/giris?next=/koltuk/{pid}"
    r = c.post("/magaza/kayit", data={"full_name": "Koltuk Müşteri", "username": "koltuk@x.com", "password": "1234",
                                      "next": f"/koltuk/{pid}"}, follow_redirects=False)
    assert r.headers["location"] == f"/koltuk/{pid}"
    assert db.one("SELECT sahip FROM koltuk_proje WHERE id=?", (pid,))["sahip"] == "koltuk@x.com"
    r = c.post(f"/koltuk/{pid}/talep", data={"not": "Krem buklet, 1 adet"}, follow_redirects=False)
    assert "Teklif" in r.headers["location"]
    kayit = db.one("SELECT * FROM koltuk_proje WHERE id=?", (pid,))
    assert kayit["durum"] == "talep" and kayit["musteri_not"] == "Krem buklet, 1 adet" and kayit["talep_at"]
    s = c.get(f"/koltuk/{pid}").text
    assert "Teklif istendi" in s and 'action="/koltuk/%d/talep"' % pid not in s
    # teklif istenince kilitlenir: değişmez, silinmez; görüntülenir
    assert c.post(f"/koltuk/{pid}/hesapla", json={"p": {"ok": 0}}).status_code == 409
    assert c.get(f"/koltuk/{pid}/goster").json()["p"]["ok"] == 400
    c.post(f"/koltuk/{pid}/sil")
    assert db.one("SELECT 1 FROM koltuk_proje WHERE id=?", (pid,))

    # yönetici: talep listede, notuyla; DXF indirir
    a = o["admin"]
    s = a.get("/titaniumcam/koltuk").text
    assert "1 teklif isteği" in s and "koltuk@x.com" in s and "Krem buklet, 1 adet" in s
    s = a.get(f"/titaniumcam/koltuk/{pid}").text
    assert "Müşteri: koltuk@x.com" in s and "Teklif istedi" in s and "dxf.zip" in s and "Plakalar" in s
    assert a.get(f"/titaniumcam/koltuk/{pid}/dxf.zip").status_code == 200

    # hız sınırı (saatte 6 yeni proje)
    e = o["TC"](o["app"])
    for _ in range(6):
        assert e.post("/koltuk/yeni", data={"boy": "250"}, follow_redirects=False).headers["location"].startswith("/koltuk/")
    from urllib.parse import unquote
    assert "sık" in unquote(e.post("/koltuk/yeni", data={"boy": "250"}, follow_redirects=False).headers["location"])
