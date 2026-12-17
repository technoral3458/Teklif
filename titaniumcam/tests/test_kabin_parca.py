"""Karekodla parça görünümü (motor yerine sahte servis).

    python3 -m pytest tests/test_kabin_parca.py -v
"""
import json
import os
import re
import sys
import tempfile

import pytest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

HTTPS = {"x-forwarded-proto": "https"}
A = "/api/titanium/v1"
GELEN = []


def _kutu(x1, y1, z1, x2, y2, z2):
    return [[x1, y1, z1], [x2, y1, z1], [x2, y2, z1], [x1, y2, z1], [x1, y1, z2], [x2, y1, z2], [x2, y2, z2], [x1, y2, z2]]


def _view(k, rol):
    W, H, D = k["en"], k["boy"], k["derinlik"]
    p3 = [{"id": "side.left", "eleman": "", "ad": "Yan Sol", "rol": "SIDE", "tur": "govde", "malzeme": "MDF18", "koseler": _kutu(0, 0, 0, 18, D, H)},
          {"id": "side.right", "eleman": "", "ad": "Yan Sag", "rol": "SIDE", "tur": "govde", "malzeme": "MDF18", "koseler": _kutu(W - 18, 0, 0, W, D, H)},
          {"id": "raf.e7", "eleman": "e7", "ad": "Raf", "rol": "SHELF", "tur": "raf", "malzeme": "MDF18", "koseler": _kutu(18, 20, 400, W - 18, D, 418)},
          {"id": "kapak.e9", "eleman": "e9", "ad": "Kapak", "rol": "DOOR", "tur": "kapak", "malzeme": "MDF18", "koseler": _kutu(2, -18, 2, W - 2, 0, H - 2)}]
    pl = [{"cins": "Gövde", "ad": "Yan Sol", "boy": H, "en": D, "kalinlik": 18, "adet": k["adet"], "malzeme": "MDF18", "bant": ["0.8", "", "", ""], "panel_id": "side.left"},
          {"cins": "Gövde", "ad": "Yan Sag", "boy": H, "en": D, "kalinlik": 18, "adet": k["adet"], "malzeme": "MDF18", "bant": ["0.8", "", "", ""], "panel_id": "side.right"},
          {"cins": "Raf", "ad": "Raf", "boy": W - 36, "en": D - 20, "kalinlik": 18, "adet": k["adet"], "malzeme": "MDF18", "bant": ["0.8", "", "", ""], "panel_id": "raf.e7"},
          {"cins": "Kapak", "ad": "Kapak", "boy": H - 4, "en": W - 4, "kalinlik": 18, "adet": k["adet"], "malzeme": "MDF18", "bant": ["2", "2", "2", "2"], "panel_id": "kapak.e9"}]
    if rol == "yonetici":
        for s in pl:
            s.update(delik_ust=7, delik_alt=3, delik_yan=2, kanal=1, freze=0)
    return {"kabin": k, "govde": {"en": W, "boy": H, "derinlik": D, "govde_boyu": H, "ayaktipi": "YOK"}, "gozler": [], "hata_var": False,
            "doktor": [{"seviye": "uyari", "kod": "x", "mesaj": "GIZLI-DOKTOR", "parcalar": []}], "ozet": {"parca": 4},
            "maliyet": [{"anahtar": "malzeme:MDF18", "ad": "GIZLI-MALIYET", "miktar": 1, "birim": "m2"}], "donati": [{"ad": "GIZLI-DONATI", "adet": 4}],
            "parcalar2b": [{"id": "e9", "tur": "kapak", "katman": "on", "kulp": [], "kulp_yon": [], "kutu": {"x1": 2, "y1": 2, "x2": W - 2, "y2": H - 2, "z1": -18, "z2": 0}}],
            "parcalar3b": p3, "parca_listesi": pl, "ozellik": {"adet": k["adet"], "govde.malzeme": "MDF18", "baza.on_geriye": 50, "gizli.alan": "GIZLI-OZELLIK"},
            "motor_surumu": "t", "tanim_surumu": "t", "sonuc": {}}


async def sahte_islem(kabin, islemler, rol, izinler):
    GELEN.append((json.loads(json.dumps(kabin)), rol))
    return _view(kabin, rol)


async def sahte_bilgi(yenile=False):
    return {"kabin_sablonlari": [{"ad": "Alt Dolap", "en": 600, "boy": 860, "derinlik": 560}],
            "malzemeler": [{"kod": "MDF18", "ad": "MDF Beyaz <b>", "kalinlik": 18}, {"kod": "BASKA", "ad": "Kullanılmayan", "kalinlik": 18}],
            "bantlar": [], "raylar": [], "menteseler": [], "baglantilar": [], "arkaliklar": [], "kulplar": {}, "eleman_sablonlari": {}}


@pytest.fixture(scope="module")
def o():
    from fastapi.testclient import TestClient
    import config
    import db
    config.DB_PATH = db.DB_PATH = os.path.join(tempfile.mkdtemp(), "parca.db")
    db.init()
    import kabin_istemci
    kabin_istemci.islem, kabin_istemci.bilgi = sahte_islem, sahte_bilgi
    import main
    a = TestClient(main.app)
    assert a.post("/login", data={"username": "admin", "password": "admin123"}, follow_redirects=False).status_code == 303
    oid = db.execute("INSERT INTO cabinet_orders (order_no, musteri, musteri_ad, status, approved_at) VALUES "
                     "('KB-0007', 'gizli@musteri.com', 'GIZLI-MUSTERI', 'onayli', datetime('now'))")
    tk = json.dumps({"kabin": {"sablon": "Alt Dolap", "en": 600, "boy": 860, "derinlik": 560, "adet": 3}})
    lid = db.execute("INSERT INTO cabinet_order_lines (order_id, line_no, cabinet_no, name, qty, width_mm, height_mm, depth_mm, tkabin, note) "
                     "VALUES (?, 1, 'D1', 'Alt Dolap <i>', 3, 600, 860, 560, ?, 'GIZLI-NOT')", (oid, tk))
    return {"db": db, "app": main.app, "TC": TestClient, "admin": a, "oid": oid, "lid": lid}


def _kod(o):
    return o["db"].one("SELECT parca_kod FROM cabinet_order_lines WHERE id=?", (o["lid"],))["parca_kod"]


def test_kod_ve_sayfa(o):
    assert _kod(o) == ""                                             # kod ilk gerektiğinde üretilir
    s = o["admin"].get(f"/titaniumcam/kabin/siparis/{o['oid']}").text
    kod = _kod(o)
    assert re.fullmatch(r"[A-Za-z0-9_-]{12}", kod) and f"/kabin/parca/{kod}" in s and f"/satir/{o['lid']}/karekodlar" in s
    o["admin"].get(f"/titaniumcam/kabin/siparis/{o['oid']}")
    assert _kod(o) == kod                                            # kalıcı: etiket basıldıktan sonra değişmez

    m = o["TC"](o["app"])                                            # giriş yok: atölye telefonu
    r = m.get(f"/kabin/parca/{kod}?p=side.left", follow_redirects=False)
    assert r.status_code == 200 and "KB-0007" in r.text and "Alt Dolap &lt;i&gt;" in r.text
    assert "Alt Dolap <i>" not in r.text                             # kaçışla gösterilir
    assert "GIZLI" not in r.text and "gizli@" not in r.text          # müşteri, not yok
    assert r.headers["x-robots-tag"].startswith("noindex") and r.headers["referrer-policy"] == "no-referrer"
    assert 'name="referrer" content="no-referrer"' in r.text         # kod, 3B kitaplığın alındığı adrese sızmaz

    for yanlis in ("AAAAAAAAAAAA", "x", "a" * 60, kod[:-1] + ("A" if kod[-1] != "A" else "B")):
        r = m.get(f"/kabin/parca/{yanlis}", follow_redirects=False)
        assert r.status_code == 404 and "Karekod geçerli değil" in r.text and "KB-0007" not in r.text
        assert m.get(f"/kabin/parca/{yanlis}/veri").status_code == 404


def test_veri(o):
    kod = _kod(o)
    GELEN.clear()
    r = o["TC"](o["app"]).get(f"/kabin/parca/{kod}/veri")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    v = r.json()
    assert GELEN[0][0]["adet"] == 1                                  # adetler bir dolap için
    assert set(v) == {"govde", "ust", "ozellik", "parcalar3b", "parcalar2b", "parcalar", "gorunum"}
    assert [p["id"] for p in v["parcalar3b"]] == ["side.left", "side.right", "raf.e7", "kapak.e9"]
    assert v["parcalar3b"][2] == {"id": "raf.e7", "eleman": "e7", "tur": "raf", "malzeme": "MDF18", "ad": "Raf",
                                  "koseler": v["parcalar3b"][2]["koseler"]} and len(v["parcalar3b"][2]["koseler"]) == 8
    s = v["parcalar"][3]
    assert s == {"cins": "Kapak", "ad": "Kapak", "boy": 856, "en": 596, "kalinlik": 18, "adet": 1, "malzeme": "MDF18",
                 "malzeme_ad": "MDF Beyaz <b>", "bant": ["2", "2", "2", "2"], "panel_id": "kapak.e9"}
    ham = r.text
    assert "delik" not in ham and "kanal" not in ham and "freze" not in ham      # CNC verisi yok
    assert "GIZLI" not in ham and "gizli@" not in ham and "fiyat" not in ham and "maliyet" not in ham
    assert set(v["ozellik"]) == {"govde.malzeme", "baza.on_geriye"} and set(v["gorunum"]) == {"MDF18"}


def test_motor_kapali(o, monkeypatch):
    import kabin_istemci as KI

    async def kapali(*a, **k):
        raise KI.ServisHatasi("Kabin motoru şu an çalışmıyor", 503)
    monkeypatch.setattr(KI, "islem", kapali)
    r = o["TC"](o["app"]).get(f"/kabin/parca/{_kod(o)}/veri")
    assert r.status_code == 503 and r.json() == {"error": "Kabin motoru şu an çalışmıyor"}
    assert o["TC"](o["app"]).get(f"/kabin/parca/{_kod(o)}").status_code == 200       # sayfa açılır, hata yazısı gösterir


def test_karekodlar(o):
    pytest.importorskip("segno")
    kod = _kod(o)
    assert o["TC"](o["app"]).get(f"/titaniumcam/kabin/satir/{o['lid']}/karekodlar", follow_redirects=False).status_code == 303   # yalnız yönetici
    r = o["admin"].get(f"/titaniumcam/kabin/satir/{o['lid']}/karekodlar", headers={"host": "kapak.ornek.net", **HTTPS})
    assert r.status_code == 200 and r.text.count('class="kk"') == 4 and r.text.count("<svg") >= 4
    assert r.text.count("viewBox=") >= 4 and 'width="' not in re.search(r"<svg[^>]*>", r.text[r.text.index('class="kk"'):]).group(0)   # ölçeklenir, kırpılmaz
    assert f"https://kapak.ornek.net/kabin/parca/{kod}?p=side.left" in r.text and f"{kod}?p=kapak.e9" in r.text
    assert "MDF Beyaz &lt;b&gt;" in r.text and "delik" not in r.text
    assert o["admin"].get("/titaniumcam/kabin/satir/99999/karekodlar", follow_redirects=False).status_code == 303


def test_api_adresi(o):
    kod = _kod(o)
    r = o["admin"].post("/titaniumcam/api/yeni", data={"ad": "parca", "kabin": "1"})
    k = re.search(r'id="anahtar"[^>]*>(tc_[^<]+)<', r.text).group(1)
    h = {**HTTPS, "authorization": "Bearer " + k, "x-titanium-station": "CNC-1", "host": "kapak.ornek.net"}
    c = o["TC"](o["app"])
    j = c.get(A + "/cabinet-orders?status=approved&unclaimed=1&station=CNC-1", headers=h).json()
    l = j["orders"][0]["lines"][0]
    assert l["part_view_url"] == f"https://kapak.ornek.net/kabin/parca/{kod}"
    assert l["tkabin"]["kabin"]["adet"] == 3 and l["qty"] == 3 and l["name"] == "Alt Dolap <i>"      # eski alanlar aynı
    assert set(l) == {"line_no", "cabinet_no", "name", "qty", "width_mm", "height_mm", "depth_mm", "engine_version",
                      "definitions_version", "note", "tkabin", "part_view_url"}
    j = c.get(A + f"/cabinet-orders/K-{o['oid']}", headers=h).json()
    assert j["lines"][0]["part_view_url"].endswith("/kabin/parca/" + kod)
    j = c.get(A + f"/cabinet-orders/K-{o['oid']}", headers={**h, "host": "kotu host/<x>"}).json()   # geçersiz alan adı: alan eklenmez
    assert "part_view_url" not in j["lines"][0]
    from routers.titanium_api import _siparis_json
    od = o["db"].one("SELECT * FROM cabinet_orders WHERE id=?", (o["oid"],))
    assert "part_view_url" not in _siparis_json(od)["lines"][0]


def test_betik(o):
    """3B çizim: parça sayfasının kullandığı seçenekler betikte var; eski ekranların sürümü bozulmadı."""
    g = open(os.path.join(APP, "static", "kabin_gercek.js"), encoding="utf-8").read()
    assert "o.soluk && secili.size" in g and "secenek.serbest" in g and "userData.pid" in g
    s = open(os.path.join(APP, "templates", "kabin_parca.html"), encoding="utf-8").read()
    assert "soluk: true" in s and "serbest: true" in s and "/veri" in s
