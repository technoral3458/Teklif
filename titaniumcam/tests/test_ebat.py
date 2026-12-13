"""Online ebatlama kabul testleri (belgedeki bölüm 10; örnek veriler uydurmadır).

    python3 -m pytest tests/test_ebat.py -v
"""
import io
import json
import os
import re
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

import pytest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
HTTPS = {"x-forwarded-proto": "https"}
A = "/api/titanium/v1"

# Bölüm 5'teki örnek Levhalar ve Bantlar
LEVHALAR = [("Beyaz", 18, 2800, 2070, 0), ("Beyaz", 8, 2800, 2070, 0), ("Meşe", 18, 2800, 2070, 1), ("Antrasit", 18, 3660, 1830, 0)]
BANTLAR = ["0.4", "0.8", "1", "2", "PVC-1"]

E1001 = {"project": "Gardırop", "note": "", "material": "Beyaz", "thickness_mm": 18, "lines": [
    {"name": "Yan", "length_mm": 2100, "width_mm": 580, "qty": 2, "edges": ["0.8", "", "0.8", ""], "note": ""},
    {"name": "Raf", "length_mm": 862, "width_mm": 560, "qty": 4, "edges": ["0.8", "", "", ""], "note": ""},
    {"name": "Kapak", "material": "Meşe", "thickness_mm": 18, "length_mm": 2096, "width_mm": 446, "qty": 2,
     "edges": ["1", "1", "1", "1"], "grain_locked": True, "note": "kulpsuz"},
    {"name": "Arkalık", "thickness_mm": 8, "length_mm": 2090, "width_mm": 890, "qty": 1, "edges": ["", "", "", ""], "note": ""}]}
E1002 = {"project": "", "note": "acil", "material": "Antrasit", "thickness_mm": 18, "lines": [
    {"name": "Tezgah altı yan", "length_mm": 720, "width_mm": 560, "qty": 6, "edges": ["0.8", "", "", ""], "note": ""},
    {"name": "Çekmece önü", "length_mm": 596, "width_mm": 176, "qty": 9, "edges": ["PVC-1", "PVC-1", "1", "1"], "note": ""}]}

# Bölüm 9'daki denetim seti: (id, üst alanlar, satırlar, web'de beklenen: "bozuk" | "uyari" | "hazir")
RAF = {"name": "Raf", "length_mm": 862, "width_mm": 560, "qty": 2, "edges": ["", "", "", ""]}
YAN = {"name": "Yan", "length_mm": 2100, "width_mm": 580, "qty": 2, "edges": ["", "", "", ""]}
PANO = {"name": "Pano", "length_mm": 1000, "width_mm": 2500, "qty": 1, "edges": ["", "", "", ""]}
T = [("T-01", "Beyaz", None, [{**YAN, "edges": ["0.8", "", "0.8", ""]}], "bozuk"),
     ("T-02", "Ceviz", 18, [YAN], "bozuk"),
     ("T-03", "Beyaz", 18, [{**RAF, "qty": 2.5}], "bozuk"),
     ("T-04", "Beyaz", 18, [{**RAF, "width_mm": 0}], "bozuk"),
     ("T-05", "Beyaz", 18, [{**RAF, "edges": ["PVC 1", "", "", ""]}], "bozuk"),
     ("T-06", "Beyaz", 18, [{**RAF, "edges": ["9", "", "", ""]}], "bozuk"),        # web: bant yalnız listeden
     ("T-07", "Beyaz", 18, [{**RAF, "edges": [0, "", "", ""]}], "bozuk"),          # 0 bant kodudur, listede yok
     ("T-08", "Beyaz", 18, [{**RAF, "edges": ["12", "", "", ""]}], "bozuk"),       # sayı kod 10'u geçemez
     ("T-09", "Meşe", 18, [{**PANO, "grain_locked": True}], "uyari"),
     ("T-10", "Meşe", 18, [{**PANO, "grain_locked": False}], "hazir"),
     ("T-11", "Meşe", 18, [{**PANO, "grain_locked": "false"}], "bozuk"),           # yalnız JSON boolean
     ("T-12", "Beyaz (Parlak)", 18, [YAN], "bozuk"),
     ("T-13", "Beyaz", 18, [], "bozuk"),
     ("T-14", "Beyaz", 18, [{**YAN, "thickness_mm": 0}], "bozuk")]


@pytest.fixture(scope="module")
def o():
    from fastapi.testclient import TestClient
    import config
    import db
    config.DB_PATH = db.DB_PATH = os.path.join(tempfile.mkdtemp(), "ebat.db")
    db.init()
    import main
    a = TestClient(main.app)
    assert a.post("/login", data={"username": "admin", "password": "admin123"}, follow_redirects=False).status_code == 303
    veri = {"m_ad": [x[0] for x in LEVHALAR], "m_kal": [str(x[1]) for x in LEVHALAR], "m_boy": [str(x[2]) for x in LEVHALAR],
            "m_en": [str(x[3]) for x in LEVHALAR], "m_suyuna": [str(x[4]) for x in LEVHALAR], "m_acik": ["1"] * 4,
            "b_kod": BANTLAR, "b_aciklama": [""] * 5, "b_kal": [""] * 5, "b_renk": [""] * 5, "b_fiyat": [""] * 5, "b_acik": ["1"] * 5,
            "bas": "15", "son": "15"}
    r = a.post("/titaniumcam/ebat/tanim", data=veri, follow_redirects=False)
    assert "mesaj=" in r.headers["location"], r.headers["location"]
    m = TestClient(main.app)
    m.post("/magaza/kayit", data={"full_name": "Deneme Mobilya", "username": "ebat@test.com", "password": "1234"})
    return {"db": db, "app": main.app, "TC": TestClient, "admin": a, "musteri": m}


def _anahtar(o, kesim=True, kabin=False):
    r = o["admin"].post("/titaniumcam/api/yeni", data={"ad": "ebat", **({"kesim": "1"} if kesim else {}), **({"kabin": "1"} if kabin else {})})
    return re.search(r'id="anahtar"[^>]*>(tc_[^<]+)<', r.text).group(1)


def _h(k, ist="CNC-1"):
    return {"Authorization": f"Bearer {k}", "X-Titanium-Station": ist, **HTTPS}


def _gonder(o, govde):
    r = o["musteri"].post("/magaza/ebat/gonder", json=govde)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _onayli(o, govde=None):
    oid = _gonder(o, govde or E1002)
    r = o["admin"].post(f"/titaniumcam/ebat/{oid}/onayla", follow_redirects=False)
    assert "mesaj=" in r.headers["location"], r.headers["location"]
    return oid


def _havuz(o, k):
    r = o["TC"](o["app"]).get(A + "/cutting-orders?status=approved&unclaimed=1&station=CNC-1", headers=_h(k))
    assert r.status_code == 200
    return r


def _claim(o, k, oid, ist="CNC-1"):
    return o["TC"](o["app"]).post(f"{A}/cutting-orders/E-{oid}/claim", headers=_h(k, ist), json={"station": ist, "app": "TitaniumCam", "version": "2.0"})


def _temizle(o):
    o["db"].execute("UPDATE cutting_orders SET status='iptal' WHERE status<>'iptal'")


# 1. Biçim ───────────────────────────────────────────────────────────────
def test_bicim(o):
    a, b = _onayli(o, E1001), _onayli(o, E1002)
    r = _havuz(o, _anahtar(o))
    assert not r.content.startswith(b"\xef\xbb\xbf") and r.headers["content-type"] == "application/json; charset=utf-8"
    assert "content-encoding" not in r.headers
    v = json.loads(r.content.decode("utf-8"))
    assert list(v) == ["orders"] and [x["id"] for x in v["orders"]] == [f"E-{a}", f"E-{b}"]
    s1, s2 = v["orders"]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+03:00", s1["approved_at"]) and s1["order_no"] and s1["customer"] == "Deneme Mobilya"
    for s, e in ((s1, E1001), (s2, E1002)):
        assert {k: s[k] for k in ("project", "note", "material", "thickness_mm")} == {k: e[k] for k in ("project", "note", "material", "thickness_mm")}
        assert s["lines"] == [{"line_no": i, **l} for i, l in enumerate(e["lines"], 1)]     # alan alan aynı
    ham = r.content.decode("utf-8")
    assert '"length_mm": 2100,' in ham and '"thickness_mm": 18,' in ham and '"qty": 2,' in ham    # sayılar sayı, tam sayılar noktasız
    assert ham.count("grain_locked") == 1 and '"grain_locked": true' in ham                       # yalnız seçilmişse var
    assert "material" not in s1["lines"][0] and "thickness_mm" not in s1["lines"][0]
    assert "material" not in s1["lines"][3] and s1["lines"][3]["thickness_mm"] == 8
    _temizle(o)


# 2. Havuz ───────────────────────────────────────────────────────────────
def test_havuz(o):
    k = _anahtar(o)
    taslak = o["musteri"].post("/magaza/ebat/kaydet", json=E1002).json()["id"]
    bekleyen = _gonder(o, E1002)
    ilk, ikinci, iptal, alinan = _onayli(o), _onayli(o), _onayli(o), _onayli(o)
    o["db"].execute("UPDATE cutting_orders SET approved_at='2026-01-01 08:00:00' WHERE id=?", (ikinci,))   # daha eski onay
    o["admin"].post(f"/titaniumcam/ebat/{iptal}/iptal")
    assert _claim(o, k, alinan).status_code == 200
    assert [x["id"] for x in _havuz(o, k).json()["orders"]] == [f"E-{ikinci}", f"E-{ilk}"]
    assert taslak and bekleyen
    assert _havuz(o, k).json()["orders"][0]["approved_at"] == "2026-01-01T08:00:00+03:00"
    _temizle(o)
    assert _havuz(o, k).json() == {"orders": []}


# 3. Yetki ───────────────────────────────────────────────────────────────
def test_yetki(o):
    c = o["TC"](o["app"])
    L = A + "/cutting-orders?status=approved&unclaimed=1"
    k = _anahtar(o)
    kabin = _anahtar(o, kesim=False, kabin=True)
    cevaplar = [c.get(L, headers=HTTPS), c.get(L, headers={"Authorization": "Bearer yanlis", **HTTPS}), c.get(L, headers=_h(kabin))]
    assert [r.status_code for r in cevaplar] == [401, 401, 403]
    kid = o["db"].one("SELECT id FROM api_keys ORDER BY id DESC LIMIT 1")["id"]
    iptal = _anahtar(o)
    o["admin"].post(f"/titaniumcam/api/{kid + 1}/iptal")
    cevaplar.append(c.get(L, headers=_h(iptal)))
    assert cevaplar[-1].status_code == 401
    for r in cevaplar:
        assert isinstance(r.json(), dict) and r.json()["error"] and "cloudflare" not in r.text.lower()
    assert c.get(L, headers={"Authorization": f"Bearer {k}"}).status_code == 403            # düz HTTP reddedilir
    # ping: geçerli her anahtar; kesim izni sonradan verilebilir
    assert c.get(A + "/ping", headers=_h(kabin)).json()["ok"] is True
    assert c.get(A + "/ping", headers=HTTPS).status_code == 401
    o["admin"].post(f"/titaniumcam/api/{kid}/izin", data={"kabin": "1", "kesim": "1"})
    assert c.get(L, headers=_h(kabin)).status_code == 200
    assert o["db"].one("SELECT ozet FROM api_keys WHERE id=?", (kid,))["ozet"] != kabin     # anahtar saklanmaz, özeti saklanır


# 4. Claim ───────────────────────────────────────────────────────────────
def test_claim(o):
    k1, k2 = _anahtar(o), _anahtar(o)
    oid = _onayli(o)
    r = _claim(o, k1, oid)
    assert r.status_code == 200 and r.json()["ok"] is True and r.json()["claimed_by"] == "CNC-1" and r.json()["claimed_at"].endswith("+03:00")
    o["db"].execute("UPDATE cutting_orders SET claimed_at=datetime('now','localtime','-1 day') WHERE id=?", (oid,))
    assert _claim(o, k1, oid).status_code == 200                                              # bir gün sonra da aynı istasyon
    r = _claim(o, k2, oid, "CNC-2")
    assert r.status_code == 409 and r.json() == {"ok": False, "error": "başka istasyon aldı", "claimed_by": "CNC-1"}
    assert _claim(o, k2, oid, "CNC-1").status_code == 409                                    # aynı ad, başka anahtar: başka istasyon
    c = o["TC"](o["app"])
    assert c.post(f"{A}/cutting-orders/E-{oid}/claim", headers=_h(k1), json={"station": ""}).json() == {"error": "station required"}
    assert c.post(f"{A}/cutting-orders/E-{oid}/claim", headers=_h(k1), json={}).status_code == 400
    # iptal / onaysız / olmayan
    iptal, bekleyen = _onayli(o), _gonder(o, E1002)
    o["admin"].post(f"/titaniumcam/ebat/{iptal}/iptal")
    assert (_claim(o, k1, iptal).status_code, _claim(o, k1, iptal).json()) == (404, {"error": "sipariş iptal edildi"})
    assert _claim(o, k1, bekleyen).status_code == 404 and _claim(o, k1, 999999).status_code == 404
    assert c.post(f"{A}/cutting-orders/abc/claim", headers=_h(k1), json={"station": "CNC-1"}).status_code == 404
    # onaylı sipariş değişirse onay kalkar: claim 404
    degisen = _onayli(o)
    r = o["admin"].post(f"/titaniumcam/ebat/{degisen}/kaydet", json={**E1002, "note": "değişti"})
    assert r.status_code == 200 and o["db"].one("SELECT status FROM cutting_orders WHERE id=?", (degisen,))["status"] == "bekliyor"
    assert _claim(o, k1, degisen).status_code == 404
    # kayıt: istasyon, zaman, IP
    g = o["db"].one("SELECT * FROM cutting_order_log WHERE order_id=? AND olay='claim' ORDER BY id LIMIT 1", (oid,))
    assert g["station"] == "CNC-1" and g["ip"] and g["created_at"] and g["key_id"]
    _temizle(o)


def test_claim_yarisi(o):
    """İki istasyon aynı anda 50 siparişi almaya çalışır: her siparişte tam bir 200."""
    k1, k2 = _anahtar(o), _anahtar(o)
    idler = [_onayli(o) for _ in range(50)]
    o["TC"](o["app"]).get(A + "/ping", headers=_h(k1))

    def dene(a):
        k, ist, oid = a
        return oid, _claim(o, k, oid, ist).status_code
    isler = [x for oid in idler for x in ((k1, "CNC-1", oid), (k2, "CNC-2", oid))]
    with ThreadPoolExecutor(max_workers=8) as havuz:
        sonuc = list(havuz.map(dene, isler))
    for oid in idler:
        kodlar = sorted(k for i, k in sonuc if i == oid)
        assert kodlar == [200, 409], (oid, kodlar)
    _temizle(o)


# 5. Released + 6. Status ────────────────────────────────────────────────
def test_geri_al_ve_status(o):
    k1, k2 = _anahtar(o), _anahtar(o)
    c = o["TC"](o["app"])
    oid = _onayli(o)
    assert _claim(o, k1, oid).status_code == 200 and _havuz(o, k1).json()["orders"] == []
    o["admin"].post(f"/titaniumcam/ebat/{oid}/geri-al")                                      # yönetici: havuza geri al
    assert [x["id"] for x in _havuz(o, k2).json()["orders"]] == [f"E-{oid}"]
    assert _claim(o, k2, oid, "CNC-2").status_code == 200                                    # başka istasyon alabilir

    def durum(k, ist, govde, hedef=None):
        return c.post(f"{A}/cutting-orders/E-{hedef or oid}/status", headers=_h(k, ist), json={"station": ist, **govde})
    assert durum(k2, "CNC-2", {"status": "uydurma"}).status_code == 400
    r = durum(k2, "CNC-2", {"status": "rejected", "note": ""})
    assert r.status_code == 400 and r.json() == {"error": "note required"}
    assert durum(k1, "CNC-1", {"status": "nested"}).status_code == 409                       # başka istasyonun siparişi
    assert durum(k2, "CNC-2", {"status": "nested"}, 999999).status_code == 404
    for s in ("nested", "in_production", "done"):
        assert durum(k2, "CNC-2", {"status": s}).json() == {"ok": True}
        assert o["db"].one("SELECT production_status p FROM cutting_orders WHERE id=?", (oid,))["p"] == s
    assert durum(k2, "CNC-2", {"status": "released"}).status_code == 200                     # havuza geri koyar
    assert [x["id"] for x in _havuz(o, k1).json()["orders"]] == [f"E-{oid}"]
    assert _claim(o, k1, oid).status_code == 200
    assert durum(k1, "CNC-1", {"status": "rejected", "note": "levha yok"}).status_code == 200
    s = o["db"].one("SELECT * FROM cutting_orders WHERE id=?", (oid,))
    assert (s["status"], s["red_notu"]) == ("iptal", "levha yok") and _havuz(o, k1).json()["orders"] == []
    # elle kapatma: "Alındı işaretle" kapalı atölye
    elle = _onayli(o)
    o["admin"].post(f"/titaniumcam/ebat/{elle}/kapat")
    assert _havuz(o, k1).json()["orders"] == [] and _claim(o, k1, elle).status_code == 409
    _temizle(o)


# 7. Denetim ─────────────────────────────────────────────────────────────
def _govde(mal, kal, satirlar):
    return {"project": "", "note": "", "material": mal, "thickness_mm": kal, "lines": satirlar}


@pytest.mark.parametrize("tid,mal,kal,satirlar,beklenen", T, ids=[t[0] for t in T])
def test_denetim_form(o, tid, mal, kal, satirlar, beklenen):
    d = o["musteri"].post("/magaza/ebat/denetle", json=_govde(mal, kal, satirlar)).json()
    assert d["bozuk"] is (beklenen == "bozuk"), d
    if beklenen != "bozuk":
        assert d["uyarili"] is (beklenen == "uyari"), d
    r = o["musteri"].post("/magaza/ebat/gonder", json=_govde(mal, kal, satirlar))
    assert r.status_code == (400 if beklenen == "bozuk" else 200)                            # bozuk gönderilemez
    if beklenen != "bozuk":
        oid = r.json()["id"]
        assert "mesaj=" in o["admin"].post(f"/titaniumcam/ebat/{oid}/onayla", follow_redirects=False).headers["location"]
        _temizle(o)


def test_denetim_excel_ve_onay(o):
    from openpyxl import Workbook
    import ebat as EB
    wb = Workbook()
    ws = wb.active
    ws.append(list(EB.BASLIKLAR))
    excel_seti = [t for t in T if t[0] not in ("T-01", "T-11", "T-13")]     # T-01 sipariş düzeyindedir (kalınlıksız varsayılan seçilemez); metin "false" ve satırsız sipariş Excel'de olmaz
    for i, (_tid, mal, kal, satirlar, _b) in enumerate(excel_seti, 1):
        s = satirlar[0]
        ws.append([i, s["name"], mal, s.get("thickness_mm", kal), s["length_mm"], s["width_mm"], s["qty"], *s["edges"],
                   {True: "✓", False: "✗"}.get(s.get("grain_locked")), ""])
    b = io.BytesIO()
    wb.save(b)
    r = o["musteri"].post("/magaza/ebat/excel", files={"dosya": ("liste.xlsx", b.getvalue())})
    assert r.status_code == 200
    d = o["musteri"].post("/magaza/ebat/denetle", json=_govde("Beyaz", 18, r.json()["lines"])).json()
    for (tid, *_x, beklenen), s in zip(excel_seti, d["sorunlar"]):
        assert bool(s["hata"]) is (beklenen == "bozuk"), (tid, s)
        if beklenen != "bozuk":
            assert bool(s["uyari"]) is (beklenen == "uyari"), (tid, s)
    # bozuk satırlı sipariş yönetici tarafından da onaylanamaz: listeden bir malzeme kalkınca bekleyen sipariş bozulur
    oid = _gonder(o, E1002)
    o["db"].execute("UPDATE cutting_materials SET ad='Antrasit X' WHERE ad='Antrasit'")
    r = o["admin"].post(f"/titaniumcam/ebat/{oid}/onayla", follow_redirects=False)
    assert "hata=" in r.headers["location"] and o["db"].one("SELECT status s FROM cutting_orders WHERE id=?", (oid,))["s"] == "bekliyor"
    assert "disabled" in o["admin"].get(f"/titaniumcam/ebat/{oid}").text.split('id="onayla"')[1][:80]
    assert o["admin"].post(f"/titaniumcam/ebat/{oid}/kaydet", json={**E1002, "lines": [{**RAF, "qty": 0}]}).status_code == 400
    o["db"].execute("UPDATE cutting_materials SET ad='Antrasit' WHERE ad='Antrasit X'")
    # API çıktısında bozuk biçimde sipariş yok
    for x in _havuz(o, _anahtar(o)).json()["orders"]:
        assert x["lines"] and all(isinstance(l["qty"], int) and l["length_mm"] > 0 and len(l["edges"]) == 4 for l in x["lines"])
    _temizle(o)


def test_tanim_kurallari(o):
    """Malzeme adı ve bant kodu kuralları (bölüm 7.2)."""
    import ebat as EB
    assert not EB.ad_gecerli("Beyaz (Parlak)") and not EB.ad_gecerli("=Beyaz") and not EB.ad_gecerli("A;B") and EB.ad_gecerli("Meşe Açık")
    iyi = {"0.40": "0.4", "0,8 mm": "0.8", "1.0": "1", "0": "0", "PVC-1": "PVC-1", "10": "10"}
    assert {k: EB.bant_kodu_tanim(k)[0] for k in iyi} == iyi
    for kotu in ("PVC 1", "a,b", "Kenar-Ç", "_5", "-x", "ABCDEFGHIJKLM", "12", "no", "yok", "none", "nan", "null", "-", ""):
        assert EB.bant_kodu_tanim(kotu)[1], kotu
    assert EB.temiz("=+@ Yan (sol) {a}%;\tb\u2028c", 60) == "Yan sol a b c" and len(EB.temiz("x" * 500, 120)) == 120


# 8. Hesap ───────────────────────────────────────────────────────────────
def test_hesap(o):
    d = o["musteri"].post("/magaza/ebat/denetle", json=E1001).json()
    assert not d["bozuk"] and not d["uyarili"]
    z = d["ozet"]
    assert (z["satir"], z["parca"], z["m2"]) == (4, 9, 8.10)
    assert {b["kod"]: b["metre"] for b in z["bant"]} == {"0.8": 9.048, "1": 10.408}


# 9. Excel ───────────────────────────────────────────────────────────────
def test_excel(o):
    from openpyxl import Workbook, load_workbook
    oid = _gonder(o, E1001)
    r = o["admin"].get(f"/titaniumcam/ebat/{oid}/excel")
    assert r.status_code == 200 and r.content.startswith(b"PK")
    ws = load_workbook(io.BytesIO(r.content)).active
    assert [c.value for c in ws[1]] == ["No", "Parça adı", "Malzeme", "Kalınlık", "Boy", "En", "Adet", "Bant Boy 1", "Bant Boy 2",
                                        "Bant En 1", "Bant En 2", "Damar", "Not"]
    assert [c.value for c in ws[4]] == [3, "Kapak", "Meşe", 18, 2096, 446, 2, "1", "1", "1", "1", "✓", "kulpsuz"]
    # indirilen dosya geri yüklenince aynı satırlar
    geri = o["musteri"].post("/magaza/ebat/excel", files={"dosya": ("a.xlsx", r.content)}).json()["lines"]
    yeni = _gonder(o, {**E1001, "lines": geri})
    from routers import ebat as RE
    assert RE.satirlar(yeni) == RE.satirlar(oid)
    # malzeme + kalınlık başına ayrı dosya
    ws = load_workbook(io.BytesIO(o["admin"].get(f"/titaniumcam/ebat/{oid}/excel?m=Beyaz&k=8").content)).active
    assert ws.max_row == 2 and ws[2][1].value == "Arkalık"
    # şablon: başlık sütun adından bulunur (sıra farklı olabilir); formül çalışmaz
    wb = Workbook()
    ws = wb.active
    ws.append(["Adet", "En", "Boy", "Parça adı", "Bant Boy 1"])
    ws.append([2, 580, 2100, "Yan", 0.8])
    ws.append([1, 500, "=1000+100", "=HYPERLINK(\"http://x\")", None])
    b = io.BytesIO()
    wb.save(b)
    l = o["musteri"].post("/magaza/ebat/excel", files={"dosya": ("b.xlsx", b.getvalue())}).json()["lines"]
    assert (l[0]["name"], l[0]["length_mm"], l[0]["width_mm"], l[0]["qty"], l[0]["edges"][0]) == ("Yan", 2100, 580, 2, "0.8")
    assert l[1]["length_mm"] is None and l[1]["name"] is None                                 # formül değer üretmez
    d = o["musteri"].post("/magaza/ebat/denetle", json=_govde("Beyaz", 18, l)).json()
    assert not d["sorunlar"][0]["hata"] and d["sorunlar"][1]["hata"]
    # sınırlar
    assert o["musteri"].post("/magaza/ebat/excel", files={"dosya": ("c.xlsx", b"PK" + b"0" * (2 * 1024 * 1024 + 1))}).status_code == 400
    assert o["musteri"].post("/magaza/ebat/excel", files={"dosya": ("d.xlsx", b"<html>")}).status_code == 400
    assert o["TC"](o["app"]).post("/magaza/ebat/excel", files={"dosya": ("a.xlsx", r.content)}).status_code == 401
    assert o["musteri"].get("/magaza/ebat/sablon.xlsx").content.startswith(b"PK")
    _temizle(o)


# 10. Hız sınırı ─────────────────────────────────────────────────────────
def test_hiz_siniri(o):
    k = _anahtar(o)
    c = o["TC"](o["app"])
    kodlar = [c.get(A + "/cutting-orders", headers=_h(k)).status_code for _ in range(121)]
    assert kodlar[:120] == [200] * 120 and kodlar[120] == 429
    r = c.get(A + "/cutting-orders", headers=_h(k))
    assert r.status_code == 429 and r.json()["error"]


# 11. Müşteri sayfaları, yetki ve regresyon ──────────────────────────────
def test_musteri_ve_regresyon(o):
    c = o["TC"](o["app"])
    assert c.get("/magaza/ebat", follow_redirects=False).headers["location"].startswith("/magaza/giris")
    assert c.post("/magaza/ebat/gonder", json=E1002).status_code == 401
    oid = _gonder(o, E1002)
    assert "Onay bekliyor" in o["musteri"].get("/magaza/ebat").text
    assert o["musteri"].post("/magaza/ebat/kaydet", json={**E1002, "id": oid}).status_code == 400   # gönderilen sipariş değişmez
    # başka müşteri göremez, değiştiremez
    baska = o["TC"](o["app"])
    baska.post("/magaza/kayit", data={"full_name": "Başka", "username": "baska@test.com", "password": "1234"})
    assert baska.get(f"/magaza/ebat/{oid}", follow_redirects=False).status_code == 303
    assert baska.post("/magaza/ebat/kaydet", json={**E1002, "id": oid}).status_code == 400
    assert o["db"].one("SELECT order_no FROM cutting_orders WHERE id=?", (oid,))["order_no"] not in baska.get("/magaza/ebat").text
    o["admin"].post(f"/titaniumcam/ebat/{oid}/onayla")
    assert "Onaylandı" in o["musteri"].get("/magaza/ebat").text
    k = _anahtar(o, kesim=True, kabin=True)
    assert _claim(o, k, oid).status_code == 200
    assert "Atölyeye alındı" in o["musteri"].get("/magaza/ebat").text
    assert "Atölyeye alındı · CNC-1" in o["admin"].get(f"/titaniumcam/ebat/{oid}").text
    assert o["musteri"].get(f"/magaza/ebat/{oid}").status_code == 200 and o["admin"].get("/titaniumcam/ebat?durum=alindi").status_code == 200
    # gövde sınırı ve satır sınırı
    assert o["musteri"].post("/magaza/ebat/denetle", content=b'{"x":"' + b"a" * (1024 * 1024) + b'"}',
                             headers={"content-type": "application/json"}).status_code == 400
    assert o["musteri"].post("/magaza/ebat/denetle", json=_govde("Beyaz", 18, [RAF] * 1001)).json()["bozuk"] is True
    # kabin uçları değişmeden çalışır
    assert c.get(A + "/cabinet-orders?status=approved&unclaimed=1", headers=_h(k)).json() == {"orders": []}
    assert c.get(A + "/cabinet-orders", headers=HTTPS).status_code == 401
    assert o["admin"].get("/titaniumcam/ebat/tanim").status_code == 200 and o["admin"].get("/titaniumcam/api").status_code == 200
    _temizle(o)


# "Ölçüye kesim" projesi sipariş verilince kesim siparişi olur ────────────
def test_olcuye_kesim_projesi(o):
    from routers import ebat as RE, ekstra as EK
    db = o["db"]
    db.execute("INSERT INTO kartela (kod, ad, grup, doku, aktif) VALUES ('K-AN','Antrasit','MDF Lam','mat',1)")
    db.execute("UPDATE cutting_edge_bands SET aciklama='PVC 0,80 mm' WHERE kod='0.8'")
    ortak = {"malzeme": "MDF18", "malzeme_ad": "MDF Lam", "kalinlik": 18.0, "aciklama": "", "proje": "Mutfak"}
    yaz = lambda **k: EK._yaz("ebat@test.com", {**ortak, **k, "bant_json": json.dumps(k["bant"])})  # noqa: E731
    yaz(ad="Yan", en=560.0, boy=720.0, adet=6, bant={"sol": True}, bant_kod="PVC 0,80 mm", mentese=0, renk_kod="K-AN", renk_ad="Antrasit")
    yaz(ad="Kapak", en=446.0, boy=700.0, adet=2, bant={"ust": True, "alt": True, "sol": True, "sag": True}, bant_kod="Bilinmeyen bant", mentese=2,
        renk_kod="", renk_ad="")
    r = o["musteri"].post("/kabin/siparis", data={"proje": "", "note": ""}, follow_redirects=False)
    assert r.headers["location"].startswith("/magaza/ebat?mesaj=")                 # kabin siparişi oluşmaz
    assert db.one("SELECT COUNT(*) n FROM cabinet_orders")["n"] == 0 and not EK.sepet_ekstralari("ebat@test.com")
    s = db.one("SELECT * FROM cutting_orders ORDER BY id DESC LIMIT 1")
    assert (s["status"], s["project"], s["material"], s["thickness_mm"]) == ("bekliyor", "Mutfak", "Antrasit", 18.0)
    l = RE.satirlar(s["id"])
    assert (l[0]["material"], l[0]["length_mm"], l[0]["width_mm"], l[0]["qty"], l[0]["edges"]) == ("Antrasit", 720.0, 560.0, 6, ["0.8", "", "", ""])
    assert l[1]["material"] == "MDF Lam" and l[1]["note"] == "2 menteşe" and l[1]["edges"] == ["Bilinmeyen bant"] * 4
    # eşleşmeyen malzeme / bant: yönetici görür, onaylayamaz; düzeltince onaylanır ve havuza düşer
    d, _oz = RE.siparis_denetimi(s)
    assert not d["sorunlar"][0]["hata"] and len(d["sorunlar"][1]["hata"]) == 5 and d["bozuk"]
    assert "hata=" in o["admin"].post(f"/titaniumcam/ebat/{s['id']}/onayla", follow_redirects=False).headers["location"]
    duz = [{**x, "material": "Antrasit", "edges": [e and "1" for e in x["edges"]] if i else x["edges"]} for i, x in enumerate(l)]
    assert o["admin"].post(f"/titaniumcam/ebat/{s['id']}/kaydet", json={"project": "Mutfak", "note": "", "material": "Antrasit", "thickness_mm": 18,
                                                                         "lines": duz}).status_code == 200
    assert "mesaj=" in o["admin"].post(f"/titaniumcam/ebat/{s['id']}/onayla", follow_redirects=False).headers["location"]
    hv = _havuz(o, _anahtar(o)).json()["orders"]
    assert [x["id"] for x in hv] == [f"E-{s['id']}"] and hv[0]["lines"][1]["edges"] == ["1", "1", "1", "1"]
    _temizle(o)


# ═══ Levha ve bant stoğu ucu (GET /cutting-materials) ════════════════════
_SAYAC = [0]


def _stok(o, k, ist=None):
    """Her çağrı ayrı istasyon adıyla sorar (istasyon başına dakikada 10 istek sınırına takılmasın)."""
    _SAYAC[0] += 1
    ist = ist or f"IST-{_SAYAC[0]}"
    return o["TC"](o["app"]).get(f"{A}/cutting-materials?station={ist}", headers=_h(k, ist))


def _tanim_yaz(o, levhalar, bantlar, **ek):
    """levhalar: (ad, kal, boy, en, stok, suyuna, fiyat, [id]) · bantlar: (kod, aciklama, kal, yuk, renk, fiyat, tutkal, [id])"""
    L = [(list(x) + [""])[:8] for x in levhalar]
    B = [(list(x) + [""])[:8] for x in bantlar]
    veri = {"m_ad": [x[0] for x in L], "m_kal": [str(x[1]) for x in L], "m_boy": [str(x[2]) for x in L], "m_en": [str(x[3]) for x in L],
            "m_stok": [str(x[4]) for x in L], "m_suyuna": [str(x[5]) for x in L], "m_fiyat": [str(x[6]) for x in L], "m_id": [str(x[7]) for x in L],
            "m_acik": ["1"] * len(L),
            "b_kod": [x[0] for x in B], "b_aciklama": [x[1] for x in B], "b_kal": [str(x[2]) for x in B], "b_yuk": [str(x[3]) for x in B],
            "b_renk": [x[4] for x in B], "b_fiyat": [str(x[5]) for x in B], "b_tutkal": [str(x[6]) for x in B], "b_id": [str(x[7]) for x in B],
            "b_acik": ["1"] * len(B), "bas": "15", "son": "15", **ek}
    return o["admin"].post("/titaniumcam/ebat/tanim", data=veri, follow_redirects=False).headers["location"]


ORNEK_L = [("Beyaz", 18, 2800, 2070, 25, 0, "245,5"), ("Antrasit", 18, 3660, 1830, 12, 1, 310), ("Ceviz Kaplama", 8, 2800, 2070, "", 0, "")]
ORNEK_B = [("0.8", "Beyaz 0.8", "0.8", 22, "Beyaz", "2.1", "0.2"), ("1", "Beyaz 1", 1, 22, "Beyaz", "2.6", "")]


def test_stok_ucu(o):
    k = _anahtar(o)
    # Yetki: anahtarsız 401, kesim izni olmayan anahtar 403, HTTP 403 — gövde her zaman JSON nesnesi
    c = o["TC"](o["app"])
    assert c.get(A + "/cutting-materials", headers=HTTPS).status_code == 401
    r = c.get(A + "/cutting-materials", headers=_h(_anahtar(o, kesim=False, kabin=True)))
    assert r.status_code == 403 and r.json()["error"]
    assert c.get(A + "/cutting-materials", headers={"Authorization": f"Bearer {k}"}).status_code == 403

    # Yayın yönetici açana kadar kapalı: liste dolu olsa da sheets / edge_bands anahtarı gitmez (atölyede hiçbir şey değişmez)
    assert not {"sheets", "edge_bands"} & set(_stok(o, k).json())
    assert "mesaj=" in _tanim_yaz(o, [(x[0], x[1], x[2], x[3], "", x[4], "") for x in LEVHALAR], [(b, "", "", "", "", "", "") for b in BANTLAR],
                                  yayin_levha="1", yayin_bant="1")
    # Stok girilmemiş liste → stock anahtarı var ve null (sınırsız); fiyat girilmediyse alan yok
    r = _stok(o, k)
    assert r.status_code == 200 and r.content[:1] == b"{" and "content-encoding" not in r.headers
    assert r.headers["content-type"].startswith("application/json")
    j = r.json()
    assert [(s["material"], s["thickness_mm"]) for s in j["sheets"]] == [(x[0], x[1]) for x in LEVHALAR]
    assert all(set(s) == {"id", "material", "thickness_mm", "length_mm", "width_mm", "stock", "grain"} and s["stock"] is None for s in j["sheets"])
    assert [b["code"] for b in j["edge_bands"]] == BANTLAR
    assert all(set(b) == {"id", "code", "description", "thickness_mm", "height_mm", "color"} for b in j["edge_bands"])
    eski = {(s["material"], s["thickness_mm"]): s["id"] for s in j["sheets"]}
    eski_b = {b["code"]: b["id"] for b in j["edge_bands"]}
    en_buyuk = max(int(i[2:]) for i in eski.values())

    # Belgedeki örnek (bölüm 8). Kimlik gönderilmese de aynı satır aynı kimliği korur; kalkan satır listeden çıkar
    assert "mesaj=" in _tanim_yaz(o, ORNEK_L, ORNEK_B)
    r = _stok(o, k)
    j = r.json()
    assert '"stock": null' in r.text and j["updated_at"].endswith("+03:00")
    assert j["sheets"][0] == {"id": eski[("Beyaz", 18)], "material": "Beyaz", "thickness_mm": 18, "length_mm": 2800, "width_mm": 2070,
                              "stock": 25, "grain": False, "price_m2": 245.5}
    assert j["sheets"][1] == {"id": eski[("Antrasit", 18)], "material": "Antrasit", "thickness_mm": 18, "length_mm": 3660, "width_mm": 1830,
                              "stock": 12, "grain": True, "price_m2": 310}
    ceviz = j["sheets"][2]
    assert ceviz["stock"] is None and "price_m2" not in ceviz and int(ceviz["id"][2:]) > en_buyuk and len(j["sheets"]) == 3
    assert j["edge_bands"] == [
        {"id": eski_b["0.8"], "code": "0.8", "description": "Beyaz 0.8", "thickness_mm": 0.8, "height_mm": 22, "color": "Beyaz", "price_m": 2.1, "glue_m": 0.2},
        {"id": eski_b["1"], "code": "1", "description": "Beyaz 1", "thickness_mm": 1, "height_mm": 22, "color": "Beyaz", "price_m": 2.6}]

    # S-03: stok 25 → 20; kimlikle gelen satırın adı / ölçüsü değişse de kimliği aynı kalır
    no = lambda s: s["id"][2:]  # noqa: E731
    L = [("Beyaz", 18, 2800, 2070, 20, 0, "245,5", no(j["sheets"][0])), ("Antrasit Mat", 18, 3660, 1830, 0, 1, 310, no(j["sheets"][1])),
         ("Ceviz Kaplama", 8, 2800, 2070, "", 0, "", no(ceviz))]
    # iki bant kod değiştirir (kod tekildir): kimlikler yerinde kalır
    B = [("1", "Beyaz 0.8", "0.8", 22, "Beyaz", "2.1", "0.2", no(j["edge_bands"][0])), ("0.8", "Beyaz 1", 1, 22, "Beyaz", "2.6", "", no(j["edge_bands"][1]))]
    assert "mesaj=" in _tanim_yaz(o, L, B)
    j2 = _stok(o, k).json()
    assert [(s["id"], s["material"], s["stock"]) for s in j2["sheets"]] == [
        (j["sheets"][0]["id"], "Beyaz", 20), (j["sheets"][1]["id"], "Antrasit Mat", 0), (ceviz["id"], "Ceviz Kaplama", None)]
    assert [(b["id"], b["code"]) for b in j2["edge_bands"]] == [(eski_b["0.8"], "1"), (eski_b["1"], "0.8")]

    # S-04: silinen satır gider; silinen kimlik yeni satıra verilmez (en son kimlik silinse bile)
    assert "mesaj=" in _tanim_yaz(o, [L[0], ("Yeni Desen", 18, 2800, 2070, 3, 0, "")], ORNEK_B)
    j3 = _stok(o, k).json()
    assert [s["material"] for s in j3["sheets"]] == ["Beyaz", "Yeni Desen"] and int(j3["sheets"][1]["id"][2:]) > int(ceviz["id"][2:])
    assert j3["sheets"][0]["id"] == j["sheets"][0]["id"]

    # TitaniumCam'in atlayacağı değerler kaydedilmez (liste değişmez)
    for kotu, bant in (([("Beyaz", 18, 2800, 2070, "7.5", 0, "")], ORNEK_B), ([("Beyaz", 18, 2800, 2070, -3, 0, "")], ORNEK_B),
                       ([("Beyaz", 18, 50, 2070, 1, 0, "")], ORNEK_B), ([("Beyaz", 150, 2800, 2070, 1, 0, "")], ORNEK_B),
                       ([("Beyaz", 18, 2800, 2070, 1, 0, -1)], ORNEK_B), ([("Beyaz (Mat)", 18, 2800, 2070, 1, 0, "")], ORNEK_B),
                       ([("Beyaz", 18, 2800, 2070, 1, 0, ""), ("beyaz", 18, 2800, 2070, 2, 0, "")], ORNEK_B),
                       ([L[0]], [("PVC 1", "", "", "", "", "", "")]), ([L[0]], [("0.8", "", 1, 150, "", "", "")]),
                       ([L[0]], [("1", "", 1, 22, "", "", ""), ("1.0", "", 1, 22, "", "", "")])):
        assert "hata=" in _tanim_yaz(o, kotu, bant), (kotu, bant)
    assert _stok(o, k).json()["sheets"] == j3["sheets"]

    # Aynı malzeme + kalınlığın iki levha ölçüsü: iki ayrı satır; sipariş formunda tek seçenek, sığma denetimi ikisine bakar
    assert "mesaj=" in _tanim_yaz(o, [("Beyaz", 18, 2800, 2070, 5, 0, ""), ("Beyaz", 18, 3660, 1830, 2, 0, "")], ORNEK_B)
    iki = _stok(o, k).json()["sheets"]
    assert [(s["length_mm"], s["width_mm"]) for s in iki] == [(2800, 2070), (3660, 1830)] and iki[0]["id"] != iki[1]["id"]
    from routers import ebat as RE
    assert [m["ad"] for m in RE._tanim_json(True)["malzemeler"]] == ["Beyaz"]
    govde = {"project": "", "note": "", "material": "Beyaz", "thickness_mm": 18,
             "lines": [{"name": "Uzun", "length_mm": 3500, "width_mm": 600, "qty": 1, "edges": ["", "", "", ""]}]}
    d = o["musteri"].post("/magaza/ebat/denetle", json=govde).json()
    assert not d["bozuk"] and not d["uyarili"]
    # S-14: listede olmayan malzeme müşteri formundan gönderilemez
    d = o["musteri"].post("/magaza/ebat/denetle", json={**govde, "material": "Olmayan"}).json()
    assert d["bozuk"]

    # S-06 / S-07: yayını kapalı türün anahtarı hiç gitmez; açık ama boş tür [] gider
    assert "mesaj=" in _tanim_yaz(o, [L[0]], ORNEK_B, yayin_bant="0")
    j = _stok(o, k).json()
    assert "edge_bands" not in j and len(j["sheets"]) == 1
    assert "mesaj=" in _tanim_yaz(o, [L[0]], ORNEK_B)                      # alan gönderilmezse ayar korunur
    assert "edge_bands" not in _stok(o, k).json()
    assert "mesaj=" in _tanim_yaz(o, [], [], yayin_bant="1", yayin_levha="1")
    j = _stok(o, k).json()
    assert j["sheets"] == [] and j["edge_bands"] == []
    assert "mesaj=" in _tanim_yaz(o, [], [], yayin_bant="0", yayin_levha="0")
    assert set(_stok(o, k).json()) == {"updated_at"}

    # CSV (TitaniumCam → İçe al): BOM, CRLF, ayraç ;, ondalık virgül, sınırsız stok *
    assert "mesaj=" in _tanim_yaz(o, ORNEK_L, ORNEK_B, yayin_bant="1", yayin_levha="1")
    r = o["admin"].get("/titaniumcam/ebat/tanim/levhalar.csv")
    assert r.content.startswith(b"\xef\xbb\xbf") and r.content.decode("utf-8-sig").split("\r\n") == [
        "Malzeme;Kalınlık;Boy;En;Stok;Damar;m² fiyatı", "Beyaz;18;2800;2070;25;0;245,5", "Antrasit;18;3660;1830;12;1;310",
        "Ceviz Kaplama;8;2800;2070;*;0;", ""]
    assert o["admin"].get("/titaniumcam/ebat/tanim/bantlar.csv").content.decode("utf-8-sig").split("\r\n") == [
        "Kod;Açıklama;Kalınlık;Yükseklik;Renk;Metre fiyatı;Tutkal / m", "0,8;Beyaz 0.8;0,8;22;Beyaz;2,1;0,2", "1;Beyaz 1;1;22;Beyaz;2,6;", ""]
    assert o["TC"](o["app"]).get("/titaniumcam/ebat/tanim/levhalar.csv", follow_redirects=False).status_code in (302, 303, 307, 401)
    assert "Stok (adet)" in o["admin"].get("/titaniumcam/ebat/tanim").text

    # Hız sınırı: istasyon başına dakikada 10 istek; 429 gövdesi JSON; başka istasyon etkilenmez
    k2 = _anahtar(o)
    kodlar = [_stok(o, k2, "CNC-1").status_code for _ in range(11)]
    assert kodlar == [200] * 10 + [429]
    r = _stok(o, k2, "CNC-1")
    assert r.status_code == 429 and r.json()["error"]
    assert _stok(o, k2, "CNC-2").status_code == 200

    # Diğer testler için baştaki liste
    assert "mesaj=" in _tanim_yaz(o, [(x[0], x[1], x[2], x[3], "", x[4], "") for x in LEVHALAR], [(b, "", "", "", "", "", "") for b in BANTLAR],
                                  yayin_levha="0", yayin_bant="0")


def test_csv_yukle(o):
    """İndirilen CSV yeniden yüklenebilir: dosya yalnız okunur (kayıt Kaydet'le), TitaniumCam'in yazdığı biçimler tanınır."""
    import ebat as EB
    assert "mesaj=" in _tanim_yaz(o, ORNEK_L, ORNEK_B)
    yukle = lambda tur, veri, ad="liste.csv": o["admin"].post("/titaniumcam/ebat/tanim/csv", data={"tur": tur}, files={"dosya": (ad, veri, "text/csv")})  # noqa: E731
    # gidiş-dönüş: indirilen dosya aynı satırları verir, veritabanı değişmez
    once = o["db"].query("SELECT * FROM cutting_materials ORDER BY id")
    r = yukle("levhalar", o["admin"].get("/titaniumcam/ebat/tanim/levhalar.csv").content)
    assert r.status_code == 200 and r.json() == {"atlanan": [], "satirlar": [
        {"ad": "Beyaz", "kal": "18", "boy": "2800", "en": "2070", "stok": "25", "suyuna": "0", "fiyat": "245,5"},
        {"ad": "Antrasit", "kal": "18", "boy": "3660", "en": "1830", "stok": "12", "suyuna": "1", "fiyat": "310"},
        {"ad": "Ceviz Kaplama", "kal": "8", "boy": "2800", "en": "2070", "stok": "", "suyuna": "0", "fiyat": ""}]}
    r = yukle("bantlar", o["admin"].get("/titaniumcam/ebat/tanim/bantlar.csv").content)
    assert [(b["kod"], b["kal"], b["tutkal"]) for b in r.json()["satirlar"]] == [("0.8", "0,8", "0,2"), ("1", "1", "")]
    assert o["db"].query("SELECT * FROM cutting_materials ORDER BY id") == once
    # yüklenen satırlar formdan kaydedilince (kimlik gönderilmese de) aynı kimlikte kalır, stok güncellenir
    s = yukle("levhalar", "Malzeme;Kalınlık;Boy;En;Stok\r\nBeyaz;18;2800;2070;7\r\nAntrasit;18;3660;1830;*\r\n".encode("cp1254")).json()["satirlar"]
    assert "fiyat" not in s[0] and "suyuna" not in s[0]                      # dosyada olmayan sütun satırda yer almaz
    assert "mesaj=" in _tanim_yaz(o, [(x["ad"], x["kal"], x["boy"], x["en"], x["stok"], 0, "") for x in s], ORNEK_B)
    yeni = o["db"].query("SELECT id, ad, stok FROM cutting_materials ORDER BY id")
    assert [(m["id"], m["ad"], m["stok"]) for m in yeni] == [(once[0]["id"], "Beyaz", 7), (once[1]["id"], "Antrasit", None)]
    # biçimler: başlıksız + virgül ayraç, sekme + JSON alan adları, Windows-1254; bozuk satır numarasıyla atlanır
    assert EB.csv_oku(b"Antrasit,18,3660,1830,unlimited,evet,310\n", "levhalar")[0] == [
        {"ad": "Antrasit", "kal": "18", "boy": "3660", "en": "1830", "stok": "", "suyuna": "1", "fiyat": "310"}]
    assert EB.csv_oku(b"material\tthickness_mm\tlength_mm\twidth_mm\tstock\nBeyaz\t18\t2800\t2070\t-3\n", "levhalar")[0][0]["stok"] == "0"
    assert EB.csv_oku("Malzeme;Kalınlık;Boy;En\r\nMeşe Açık;18;2800;2070\r\n".encode("cp1254"), "levhalar")[0][0]["ad"] == "Meşe Açık"
    sat, atl, hata = EB.csv_oku("Malzeme;Kalınlık;Boy;En;Stok;Damar\r\n=Beyaz (Mat);18;2800;2070;1;0\r\nKötü;x;1;2;3;0\r\nMeşe;18;2800;2070;4,5;1\r\n"
                                "Beyaz Mat;18,0;2800;2070;2;0\r\nCeviz;18;2800;2070;1;belki\r\n".encode(), "levhalar")
    assert [x["ad"] for x in sat] == ["Beyaz Mat"] and not hata
    assert atl == ["satır 3: kalınlık, boy ya da en sayı değil", "satır 4: stok tam sayı değil", "satır 5: aynı satır ikinci kez",
                   "satır 6: damar değeri tanınmadı"]
    sat, atl, _h = EB.csv_oku("Kod;Açıklama\r\nPVC 1;x\r\n1;a\r\n1.0;b\r\n".encode(), "bantlar")
    assert [x["kod"] for x in sat] == ["1"] and len(atl) == 2
    # hatalar: boş dosya, Excel dosyası, eksik sütun, büyük dosya, yanlış liste, girişsiz istek
    for veri in (b"", b"PK\x03\x04\x00\x00xl", b"Stok;Damar\r\n1;0\r\n", b"x" * (EB.CSV_EN_COK + 1)):
        r = yukle("levhalar", veri)
        assert r.status_code == 400 and r.json()["hata"], veri[:20]
    assert yukle("baska", b"a;b\n").status_code == 400
    r = o["TC"](o["app"]).post("/titaniumcam/ebat/tanim/csv", data={"tur": "levhalar"}, files={"dosya": ("a.csv", b"Beyaz;18;2800;2070\n")},
                               follow_redirects=False)
    assert r.status_code in (302, 303, 307, 401)
    assert "CSV yükle" in o["admin"].get("/titaniumcam/ebat/tanim").text
    assert "mesaj=" in _tanim_yaz(o, [(x[0], x[1], x[2], x[3], "", x[4], "") for x in LEVHALAR], [(b, "", "", "", "", "", "") for b in BANTLAR])


def test_liste_indir_yukle(o):
    """Formdaki liste indirilir ve aynı dosya (ya da CSV'si) geri yüklenir: satırlar aynı gelir."""
    import ebat as EB
    r = o["musteri"].post("/magaza/ebat/indir", json=E1001)
    assert r.status_code == 200 and r.content.startswith(b"PK")
    geri = o["musteri"].post("/magaza/ebat/excel", files={"dosya": ("liste.xlsx", r.content, "application/octet-stream")}).json()["lines"]
    assert [(x["name"], x["material"], x["length_mm"], x["width_mm"], x["qty"], x["edges"], x["grain_locked"]) for x in geri] == [
        ("Yan", None, 2100, 580, 2, ["0.8", "", "0.8", ""], None), ("Raf", None, 862, 560, 4, ["0.8", "", "", ""], None),
        ("Kapak", "Meşe", 2096, 446, 2, ["1", "1", "1", "1"], True), ("Arkalık", "Beyaz", 2090, 890, 1, ["", "", "", ""], None)]
    d = o["musteri"].post("/magaza/ebat/denetle", json={**E1001, "lines": geri}).json()
    assert not d["bozuk"] and d["ozet"] == o["musteri"].post("/magaza/ebat/denetle", json=E1001).json()["ozet"]
    # bozuk satırlı liste de indirilir (taslak kaybolmasın)
    assert o["musteri"].post("/magaza/ebat/indir", json={**E1001, "lines": [{"name": "X", "length_mm": "abc", "width_mm": None, "qty": ""}]}).status_code == 200
    # CSV: Excel'in "CSV (noktalı virgül)" kaydı, Windows-1254, ondalık virgül
    csv = ("No;Parça adı;Malzeme;Kalınlık;Boy;En;Adet;Bant Boy 1;Bant Boy 2;Bant En 1;Bant En 2;Damar;Not\r\n"
           "1;Yan;;;2100;580;2;0,8;;0,8;;;\r\n2;Kapak;Meşe;18;2096,5;446;2;1;1;1;1;1;kulpsuz\r\n;;;;;;;;;;;;\r\n").encode("cp1254")
    r = o["musteri"].post("/magaza/ebat/excel", files={"dosya": ("liste.csv", csv, "text/csv")})
    assert r.status_code == 200, r.text
    l = r.json()["lines"]
    assert len(l) == 2 and (l[1]["name"], l[1]["material"], l[1]["grain_locked"], l[1]["note"]) == ("Kapak", "Meşe", True, "kulpsuz")
    d = o["musteri"].post("/magaza/ebat/denetle", json={**E1001, "lines": l}).json()
    assert not d["bozuk"], d["sorunlar"]
    assert EB.liste_oku(b"a;b\r\n1;2\r\n")[1] and EB.liste_oku(b"\x00\x01\x02")[1]
    assert o["TC"](o["app"]).post("/magaza/ebat/indir", json=E1001).status_code == 401


def test_plaka_fiyati(o):
    """Plaka hesabı: levha sayısı × (levha fiyatı + kesim ücreti) + bant metresi; yönetici elle düzeltir."""
    import ebat as EB
    from routers import ebat as RE
    from routers.kabin import _ayar_yaz
    db = o["db"]
    L = [("Beyaz", 18, 2800, 2070, "", 0, ""), ("Beyaz", 8, 2800, 2070, "", 0, ""), ("Meşe", 18, 2800, 2070, "", 1, 300), ("Antrasit", 18, 3660, 1830, "", 0, "")]
    B = [("0.4", "", "", "", "", "", ""), ("0.8", "", "", "", "", 5, ""), ("1", "", "", "", "", "", ""), ("2", "", "", "", "", "", ""), ("PVC-1", "", "", "", "", "", "")]
    assert "mesaj=" in _tanim_yaz(o, L, B, m_levha=["1500", "", "", ""], m_kesim=["200", "", "", ""])
    m = {(x["ad"], x["kalinlik"]): x for x in RE.malzemeler()}
    assert EB.levha_fiyati(m[("Beyaz", 18.0)]) == 1500 and EB.levha_fiyati(m[("Meşe", 18.0)]) == 1738.8 and EB.levha_fiyati(m[("Beyaz", 8.0)]) is None
    # stok ucu: yalnız levha fiyatı girilmişse m² karşılığı gider
    assert "mesaj=" in _tanim_yaz(o, [x + (i,) for x, i in zip(L, [r["id"] for r in RE.malzemeler()])], B, m_levha=["1500", "", "", ""],
                                  m_kesim=["200", "", "", ""], yayin_levha="1")
    sh = {(s["material"], s["thickness_mm"]): s for s in _stok(o, _anahtar(o)).json()["sheets"]}
    assert sh[("Beyaz", 18)]["price_m2"] == 258.8 and sh[("Meşe", 18)]["price_m2"] == 300 and "price_m2" not in sh[("Beyaz", 8)]

    govde = {**E1001, "lines": E1001["lines"][:3]}                              # Beyaz 18 + Meşe 18 (arkalık yok)
    _ayar_yaz("fiyat", {"kar": 0, "goster": False})
    f = o["musteri"].post("/magaza/ebat/denetle", json=govde).json()["fiyat"]
    assert [(g["malzeme"], g["plaka"]) for g in f["gruplar"]] == [("Beyaz", 1), ("Meşe", 1)] and f["plaka"] == 2 and f["tutar"] is None
    _ayar_yaz("fiyat", {"kar": 0, "goster": True})
    f = o["musteri"].post("/magaza/ebat/denetle", json=govde).json()["fiyat"]
    oz = o["musteri"].post("/magaza/ebat/denetle", json=govde).json()["ozet"]
    m08 = next(b["metre"] for b in oz["bant"] if b["kod"] == "0.8")
    beklenen = round(1 * (1500 + 200) + 1 * 1738.8 + m08 * 5, 2)
    assert f["tutar"] == beklenen and m08 > 0
    # fiyatı olmayan levha (Beyaz 8) varsa tutar gösterilmez, plaka yine görünür
    f = o["musteri"].post("/magaza/ebat/denetle", json=E1001).json()["fiyat"]
    assert f["tutar"] is None and f["eksik"] and len(f["gruplar"]) == 3
    # misafir formu açar ve denetletir; kayıt giriş ister
    c = o["TC"](o["app"])
    assert c.get("/magaza/ebat/yeni").status_code == 200 and c.post("/magaza/ebat/denetle", json=govde).json()["fiyat"]["plaka"] == 2
    assert c.post("/magaza/ebat/kaydet", json=govde).status_code == 401 and c.post("/magaza/ebat/gonder", json=govde).status_code == 401
    assert 'href="/magaza/ebat/yeni"' in c.get("/").text

    # sipariş: tutar saklanır; müşteri listede görür
    oid = _gonder(o, govde)
    assert db.one("SELECT tutar FROM cutting_orders WHERE id=?", (oid,))["tutar"] == beklenen
    assert "Tutar:" in o["musteri"].get(f"/magaza/ebat/{oid}").text and "₺" in o["musteri"].get("/magaza/ebat").text
    sayfa = o["admin"].get(f"/titaniumcam/ebat/{oid}").text
    assert "Fiyat · plaka hesabı" in sayfa and 'value="Beyaz|18"' in sayfa
    fy = lambda **k: o["admin"].post(f"/titaniumcam/ebat/{oid}/fiyat", data=k, follow_redirects=False).headers["location"]  # noqa: E731
    tutar = lambda: db.one("SELECT tutar FROM cutting_orders WHERE id=?", (oid,))["tutar"]  # noqa: E731
    # elle: Beyaz 3 plaka (gerçek optimizasyon öyle çıktı) → +2 × (1500 + 200)
    assert "mesaj=" in fy(anahtar=["Beyaz|18", "Meşe|18"], plaka=["3", ""], tutar="", islem="kaydet")
    assert tutar() == round(beklenen + 2 * 1700, 2)
    assert "bg-amber-50" in o["admin"].get(f"/titaniumcam/ebat/{oid}").text
    # elle tutar her şeyin üstündedir
    assert "mesaj=" in fy(anahtar=["Beyaz|18", "Meşe|18"], plaka=["3", ""], tutar="6.000,50".replace(".", ""), islem="kaydet") and tutar() == 6000.5
    assert "hata=" in fy(anahtar=["Beyaz|18"], plaka=["2,5"], tutar="", islem="kaydet") and "hata=" in fy(anahtar=[], plaka=[], tutar="abc", islem="kaydet")
    assert tutar() == 6000.5
    assert "mesaj=" in fy(islem="sifirla") and tutar() == beklenen
    # fiyat listesi değişse de siparişin tutarı "Yeniden hesapla"ya kadar aynı kalır
    idler = [r["id"] for r in RE.malzemeler()]
    assert "mesaj=" in _tanim_yaz(o, [x + (i,) for x, i in zip(L, idler)], B, m_levha=["2000", "", "", ""], m_kesim=["200", "", "", ""])
    assert "mesaj=" in fy(anahtar=["Beyaz|18", "Meşe|18"], plaka=["", ""], tutar="", islem="kaydet") and tutar() == beklenen
    assert "mesaj=" in fy(anahtar=["Beyaz|18", "Meşe|18"], plaka=["", ""], tutar="", islem="yeniden") and tutar() == round(beklenen + 500, 2)
    # yönetici satırları değiştirirse hesap yenilenir ve elle düzeltme sıfırlanır
    assert "mesaj=" in fy(anahtar=["Beyaz|18", "Meşe|18"], plaka=["5", ""], tutar="", islem="kaydet")
    r = o["admin"].post(f"/titaniumcam/ebat/{oid}/kaydet", json={**govde, "lines": govde["lines"][:2]})
    from urllib.parse import unquote
    assert r.status_code == 200 and "sıfırlandı" in unquote(r.json()["url"])
    assert tutar() == round(1 * (2000 + 200) + m08 * 5, 2) and not db.one("SELECT elle_json e FROM cutting_orders WHERE id=?", (oid,))["e"]
    # sığmayan parça: tutar hesaplanmaz, yönetici elle girer
    assert o["admin"].post(f"/titaniumcam/ebat/{oid}/kaydet", json={**govde, "lines": [{**PANO, "length_mm": 3000, "width_mm": 2500}]}).status_code == 200
    assert tutar() is None and "sığmıyor" in o["admin"].get(f"/titaniumcam/ebat/{oid}").text
    assert "mesaj=" in fy(anahtar=["Beyaz|18"], plaka=[""], tutar="4500", islem="kaydet") and tutar() == 4500
    # TitaniumCam'e giden siparişte fiyat alanı yok
    assert o["admin"].post(f"/titaniumcam/ebat/{oid}/kaydet", json=govde).status_code == 200
    assert "mesaj=" in o["admin"].post(f"/titaniumcam/ebat/{oid}/onayla", follow_redirects=False).headers["location"]
    hv = _havuz(o, _anahtar(o))
    assert set(hv.json()["orders"][0]) == {"id", "order_no", "customer", "project", "approved_at", "note", "material", "thickness_mm", "lines"}
    assert "tutar" not in hv.text and "price" not in hv.text
    _temizle(o)
    _ayar_yaz("fiyat", {"kar": 0, "goster": False})
    assert "mesaj=" in _tanim_yaz(o, [(x[0], x[1], x[2], x[3], "", x[4], "") for x in LEVHALAR], [(b, "", "", "", "", "", "") for b in BANTLAR],
                                  yayin_levha="0", yayin_bant="0")
