"""Online ebatlama optimizasyonu kabul testleri (belgedeki bölüm 12; örnek veriler uydurmadır).

    python3 -m pytest tests/test_ebat_opt.py -v

Gerçek motor (TitaniumCam'in ebatlama_servis.py dosyası) gizlidir ve repoda yoktur. Buradaki testler web tarafını —
ayar ucu, iş kuyruğu, plan saklama / eskime, gönderim kuralı, API'deki `plan` alanı — SAHTE bir motorla sınar: sahte
motor her parçayı ayrı levhaya koyar, yani optimizasyon değildir. Motorun kendi sonucu (O-04: 2 levha, fire %74,08)
yalnız gerçek motorla sınanır:

    EBATLAMA_GERCEK_MOTOR=/opt/ebatlama_motor python3 -m pytest tests/test_ebat_opt.py -v
"""
import json
import os
import re
import sys
import tempfile
import time

import pytest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
HTTPS = {"x-forwarded-proto": "https"}
A = "/api/titanium/v1"
GERCEK = os.environ.get("EBATLAMA_GERCEK_MOTOR")

# Belgedeki 4.1 ayar paketi ve 6.1 örnek işi
PAKET = {"schema": 1, "engine": "titaniumcam-ebatlama/2026.12.13", "station": "CNC-1", "settings_id": "7b5b0e99975bfc49", "priority": "fire",
         "kerf_mm": 4.4, "trim_mm": 10.0, "levels": 3, "board_rotation": True, "book_height_mm": 70.0, "book_sheets": 0, "machine": "gabbiani"}
LEVHALAR = [("Beyaz", 18, 2800, 2070, 0), ("Meşe", 18, 2800, 2070, 1)]
YAN = {"name": "Yan", "length_mm": 720, "width_mm": 560, "qty": 4, "edges": ["", "", "", ""]}
RAF = {"name": "Raf", "length_mm": 764, "width_mm": 540, "qty": 2, "edges": ["", "", "", ""]}
KAPAK = {"name": "Kapak", "material": "Meşe", "thickness_mm": 18, "length_mm": 716, "width_mm": 396, "qty": 2, "edges": ["", "", "", ""]}
DIKME = {"name": "Dikme", "length_mm": 2900, "width_mm": 100, "qty": 1, "edges": ["", "", "", ""]}

SAHTE_MOTOR = '''"""SAHTE motor (yalnız test): her parçayı ayrı levhaya koyar. Gerçek motorun yerini tutmaz."""
import time
MOTOR = "sahte-motor/1"


def optimize(istek, sure=None):
    ayar, levhalar, satirlar = istek["settings"], istek["boards"], istek["lines"]
    print("motor ekrana yazarsa sonuç bozulmamalı")
    if any(s.get("name") == "PATLA" for s in satirlar):
        raise RuntimeError("deneme hatası")
    if any(s.get("name") == "YAVAS" for s in satirlar):
        time.sleep(3)
    kirpma, gruplar, sigmayan, hatali = float(ayar.get("trim_mm") or 0), {}, [], []
    for s in satirlar:
        aday = [b for b in levhalar if b["material"].casefold() == s["material"].casefold() and abs(b["thickness_mm"] - s["thickness_mm"]) <= 0.01]
        aday.sort(key=lambda b: b.get("stock") == 0)
        if not aday:
            hatali.append({"line_no": s["line_no"], "reason": "no_board"})
            continue
        b = aday[0]
        kilit = b["grain"] if s["grain_locked"] is None else s["grain_locked"]
        L, W, l, w, don = float(b["length_mm"]), float(b["width_mm"]), float(s["length_mm"]), float(s["width_mm"]), False
        if not (kirpma + l <= L and kirpma + w <= W):
            if kilit or not (kirpma + w <= L and kirpma + l <= W):
                sigmayan.append({"line_no": s["line_no"], "qty": s["qty"], "reason": "does_not_fit"})
                continue
            l, w, don = w, l, True
        g = gruplar.setdefault((b["material"], b["thickness_mm"]), {"b": b, "layouts": [], "parts": 0, "m2": 0.0})
        g["layouts"].append({"repeat": s["qty"], "turn": 0, "fill_pct": round(100 * l * w / (L * W), 2),
                             "parts": [{"line_no": s["line_no"], "x": kirpma, "y": kirpma, "length": l, "width": w, "rotated": don}]})
        g["parts"] += s["qty"]
        g["m2"] += l * w * s["qty"] / 1e6
    mats, t = [], {"boards": 0, "patterns": 0, "cuts": 0, "parts": 0, "parts_m2": 0.0, "boards_m2": 0.0}
    for g in gruplar.values():
        b, n = g["b"], sum(x["repeat"] for x in g["layouts"])
        alan = n * b["length_mm"] * b["width_mm"] / 1e6
        mats.append({"material": b["material"], "thickness_mm": float(b["thickness_mm"]), "board_length_mm": float(b["length_mm"]),
                     "board_width_mm": float(b["width_mm"]), "boards": n, "patterns": len(g["layouts"]), "cuts": len(g["layouts"]), "book": 3,
                     "parts": g["parts"], "parts_m2": round(g["m2"], 4), "boards_m2": round(alan, 4),
                     "waste_pct": round(100 * (1 - g["m2"] / alan), 2), "layouts": g["layouts"]})
        for k, v in (("boards", n), ("patterns", len(g["layouts"])), ("cuts", len(g["layouts"])), ("parts", g["parts"]), ("parts_m2", g["m2"]), ("boards_m2", alan)):
            t[k] += v
    t["waste_pct"] = round(100 * (1 - t["parts_m2"] / t["boards_m2"]), 2) if t["boards_m2"] else 0.0
    return {"schema": 1, "engine": MOTOR, "settings_id": ayar.get("settings_id"), "materials": mats, "unplaced": sigmayan, "errors": hatali, "totals": t}
'''


@pytest.fixture(scope="module")
def o():
    from fastapi.testclient import TestClient
    import config
    import db
    kok = tempfile.mkdtemp()
    config.DB_PATH = db.DB_PATH = os.path.join(kok, "opt.db")
    db.init()
    motor, bos = os.path.join(kok, "motor"), os.path.join(kok, "bos")
    os.makedirs(motor)
    os.makedirs(bos)
    with open(os.path.join(motor, "ebatlama_servis.py"), "w", encoding="utf-8") as f:
        f.write(SAHTE_MOTOR)
    for ad in ("ebatlama_opt.py", "ebatlama_ptx.py"):
        open(os.path.join(motor, ad), "w").close()
    eski = os.environ.get("EBATLAMA_MOTOR_DIR")
    os.environ["EBATLAMA_MOTOR_DIR"] = motor
    import main
    a = TestClient(main.app)
    assert a.post("/login", data={"username": "admin", "password": "admin123"}, follow_redirects=False).status_code == 303
    m = TestClient(main.app)
    m.post("/magaza/kayit", data={"full_name": "Deneme Mobilya", "username": "opt@test.com", "password": "1234"})
    out = {"db": db, "app": main.app, "TC": TestClient, "admin": a, "musteri": m, "motor": motor, "bos": bos}
    _tanim(out, LEVHALAR)
    yield out
    if eski is None:
        os.environ.pop("EBATLAMA_MOTOR_DIR", None)
    else:
        os.environ["EBATLAMA_MOTOR_DIR"] = eski


def _tanim(o, levhalar, fiyat=None):
    n = len(levhalar)
    r = o["admin"].post("/titaniumcam/ebat/tanim", follow_redirects=False, data={
        "m_id": [str(x["id"]) for x in o["db"].query("SELECT id FROM cutting_materials ORDER BY sira, id")][:n] + [""] * max(0, n - o["db"].one("SELECT COUNT(*) n FROM cutting_materials")["n"]),
        "m_ad": [x[0] for x in levhalar], "m_kal": [str(x[1]) for x in levhalar], "m_boy": [str(x[2]) for x in levhalar],
        "m_en": [str(x[3]) for x in levhalar], "m_suyuna": [str(x[4]) for x in levhalar], "m_acik": ["1"] * n, "m_stok": [""] * n,
        "m_fiyat": [""] * n, "m_levha": [str(fiyat or "")] * n, "m_kesim": [""] * n,
        "b_kod": ["0.8"], "b_aciklama": [""], "b_kal": [""], "b_renk": [""], "b_fiyat": [""], "b_acik": ["1"], "bas": "15", "son": "15"})
    assert "mesaj=" in r.headers["location"], r.headers["location"]


def _anahtar(o, kesim=True):
    r = o["admin"].post("/titaniumcam/api/yeni", data={"ad": "opt", **({"kesim": "1"} if kesim else {})})
    return re.search(r'id="anahtar"[^>]*>(tc_[^<]+)<', r.text).group(1)


def _h(k, ist="CNC-1"):
    return {**HTTPS, "authorization": "Bearer " + k, "x-titanium-station": ist}


def _ayar(o, k, ist="CNC-1", **ek):
    return o["TC"](o["app"]).post(A + "/cutting-settings", headers=_h(k, ist), json={**PAKET, "station": ist, **ek})


def _ac(o, acik=True, istasyon=""):
    r = o["admin"].post("/titaniumcam/ebat/optimizasyon", data={"acik": "1" if acik else "0", "istasyon": istasyon}, follow_redirects=False)
    assert r.status_code == 303


def _govde(satirlar, **ek):
    return {"project": "Deneme", "note": "", "material": "Beyaz", "thickness_mm": 18, "lines": satirlar, **ek}


def _bekle(ist, yol, jid, sure=40):
    son = time.time() + sure
    while time.time() < son:
        d = ist.get(f"{yol}/{jid}").json()
        if d["durum"] != "calisiyor":
            return d
        time.sleep(0.15)
    raise AssertionError("optimizasyon bitmedi")


def _optimize(o, satirlar, ist=None):
    """Optimize et → biten işin cevabı ({"durum": "bitti", "plan": no} ya da hata)."""
    ist = ist or o["musteri"]
    r = ist.post("/magaza/ebat/optimize", json=_govde(satirlar))
    assert r.status_code == 200, r.text
    d = r.json()
    return _bekle(ist, "/magaza/ebat/optimize", d["is"]) if d["durum"] == "calisiyor" else d


def _sifirla(o):
    for t in ("cutting_orders", "cutting_order_lines", "cutting_plans", "cutting_jobs"):
        o["db"].execute(f"DELETE FROM {t}")


def _havuz(o, k):
    r = o["TC"](o["app"]).get(A + "/cutting-orders?status=approved&unclaimed=1&station=CNC-1", headers=_h(k))
    assert r.status_code == 200
    return r.json()["orders"]


def test_ayar_ucu(o):
    """O-01, O-02 ve bölüm 11.3: paket saklanır ve yönetici ekranında görünür; bozuk paket eskisini bozmaz."""
    ist = o["TC"](o["app"])
    assert ist.post(A + "/cutting-settings", headers=HTTPS, json=PAKET).status_code == 401
    assert ist.post(A + "/cutting-settings", headers=_h(_anahtar(o, kesim=False)), json=PAKET).status_code == 403
    k = _anahtar(o)
    assert ist.post(A + "/cutting-settings", headers={"authorization": "Bearer " + k}, json=PAKET).status_code == 403      # yalnız HTTPS
    ham = json.dumps(PAKET, ensure_ascii=False, indent=1)
    r = ist.post(A + "/cutting-settings", headers={**_h(k), "content-type": "application/json; charset=utf-8"}, content=ham.encode("utf-8"))
    assert r.status_code == 200 and r.json() == {"ok": True}
    s = o["db"].one("SELECT * FROM cutting_settings WHERE station='CNC-1'")
    assert s["settings_json"] == ham and s["settings_id"] == "7b5b0e99975bfc49" and s["engine"] == PAKET["engine"]       # olduğu gibi saklanır
    # O-02 ve tür denetimi: reddedilen paket eskisini değiştirmez; hata gövdesi JSON nesnesidir
    for kotu, kod in (({**PAKET, "schema": 2}, 400), ({**PAKET, "schema": True}, 400), ({**PAKET, "kerf_mm": {"a": 1}}, 400),
                      ({**PAKET, "machine": ["gabbiani"]}, 400), ({**PAKET, "machine": "x" * 81}, 400), ({**PAKET, "settings_id": ""}, 400),
                      ({k2: v for k2, v in PAKET.items() if k2 != "settings_id"}, 400), ({**PAKET, "not": "x" * 9000}, 413)):
        r = ist.post(A + "/cutting-settings", headers=_h(k), json=kotu)
        assert r.status_code == kod and r.json()["ok"] is False and "error" in r.json(), kotu
    assert ist.post(A + "/cutting-settings", headers=_h(k), content=b"[1,2]").status_code == 400
    assert ist.post(A + "/cutting-settings", headers=_h(k), content=b"{bozuk").status_code == 400
    assert o["db"].one("SELECT settings_json FROM cutting_settings WHERE station='CNC-1'")["settings_json"] == ham
    # yönetici ekranı: istasyon, ayar kimliği, motor sürümü; sunucudaki motor farklıysa uyarı
    t = o["admin"].get("/titaniumcam/ebat/tanim").text
    assert "CNC-1" in t and "7b5b0e99975bfc49" in t and "sahte-motor/1" in t and "sunucudaki motor farklı" in t
    # birden çok istasyon: seçilmemişse son gönderen, seçilmişse o
    import ebat_plan as EP
    assert _ayar(o, k, "CNC-2", settings_id="2222222222222222", kerf_mm=3.2).status_code == 200
    assert EP.aktif_ayar("")["station"] == "CNC-2" and EP.aktif_ayar("CNC-1")["settings_id"] == "7b5b0e99975bfc49"
    assert _ayar(o, k).status_code == 200
    assert EP.aktif_ayar("")["station"] == "CNC-1" and len(EP.ayarlar()) == 2
    _ac(o, True, "CNC-2")
    from routers import ebat as RE
    assert RE.opt_paket()["station"] == "CNC-2"
    _ac(o, False)
    assert RE.opt_paket() is None
    o["db"].execute("DELETE FROM cutting_settings WHERE station='CNC-2'")


def test_kapali(o):
    """O-03: ayar gelmemişse (ya da optimizasyon kapalıysa) Optimize et yok, sipariş plansız gider."""
    _sifirla(o)
    k, m = _anahtar(o), o["musteri"]
    o["db"].execute("DELETE FROM cutting_settings")
    for acik in (False, True):                                # kapalı · açık ama ayar yok
        _ac(o, acik)
        d = m.post("/magaza/ebat/denetle", json=_govde([YAN])).json()
        assert d["opt"]["acik"] is False and d["opt"]["plan"] is None
        assert m.post("/magaza/ebat/optimize", json=_govde([YAN])).status_code == 409
        r = m.post("/magaza/ebat/gonder", json=_govde([YAN]))
        assert r.status_code == 200, r.text
        oid = r.json()["id"]
        assert o["db"].one("SELECT plan_id FROM cutting_orders WHERE id=?", (oid,))["plan_id"] == 0
        o["admin"].post(f"/titaniumcam/ebat/{oid}/onayla")
    havuz = _havuz(o, k)
    assert len(havuz) == 2 and all("plan" not in s for s in havuz)
    assert _ayar(o, k).status_code == 200
    _ac(o, True)


def test_optimize_akisi(o):
    """O-05 … O-10: plan sunucuda kurulur ve saklanır; liste değişince eskir; tarayıcıdan gelen plan yok sayılır;
    onaylı sipariş planıyla birlikte, plan olduğu gibi gider."""
    _sifirla(o)
    k, m, db = _anahtar(o), o["musteri"], o["db"]
    liste = [YAN, RAF, KAPAK, DIKME]
    # giriş yapmamış ziyaretçi optimize edemez; optimizasyon açıkken plansız gönderilemez
    assert o["TC"](o["app"]).post("/magaza/ebat/optimize", json=_govde(liste)).status_code == 401
    d = m.post("/magaza/ebat/denetle", json=_govde(liste)).json()
    assert d["opt"] == {"acik": True, "plan": None, "serbest": False, "giris": True, "not": ""}
    r = m.post("/magaza/ebat/gonder", json=_govde(liste))
    assert r.status_code == 400 and r.json()["plan_gerek"] is True and "Optimize et" in r.json()["hata_metni"]
    # bozuk satırla optimize edilmez (Ceviz listede yok)
    r = m.post("/magaza/ebat/optimize", json=_govde(liste + [{"name": "Tabla", "material": "Ceviz", "thickness_mm": 18, "length_mm": 1200, "width_mm": 600, "qty": 1}]))
    assert r.status_code == 400 and r.json()["bozuk"] is True
    s = _optimize(o, liste)
    assert s["durum"] == "bitti"
    pid = s["plan"]
    p = db.one("SELECT * FROM cutting_plans WHERE id=?", (pid,))
    plan = json.loads(p["plan_json"])
    assert p["sahip"] == "m:opt@test.com" and p["order_id"] == 0 and p["settings_id"] == PAKET["settings_id"] and p["engine"] == "sahte-motor/1"
    assert json.loads(p["settings_json"]) == PAKET
    # O-05 / O-06: parçalar kırpma payının içinde ve levhanın dışına taşmıyor; damarlı levhada parça dönmemiş
    for pm in plan["materials"]:
        for l in pm["layouts"]:
            for q in l["parts"]:
                assert q["x"] >= 10 and q["y"] >= 10 and q["x"] + q["length"] <= 2800 and q["y"] + q["width"] <= 2070
    assert all(not q["rotated"] for pm in plan["materials"] if pm["material"] == "Meşe" for l in pm["layouts"] for q in l["parts"])
    assert plan["unplaced"] == [{"line_no": "4", "qty": 1, "reason": "does_not_fit"}]
    # müşterinin gördüğü: özet + desenler; atölye ayarı, kesim / paket, motor sürümü ve ayar kimliği yok
    g = m.get(f"/magaza/ebat/plan/{pid}")
    assert g.status_code == 200
    g = g.json()
    assert g["kirpma"] == 10 and [x["malzeme"] for x in g["malzemeler"]] == ["Beyaz", "Meşe"] and g["sigmayan"] == [{"no": "4", "adet": 1, "neden": "levhaya sığmıyor"}]
    assert g["malzemeler"][0]["desenler"][0]["parcalar"][0] == ["1", 10.0, 10.0, 720.0, 560.0, 0]
    ham = json.dumps(g)
    assert not any(x in ham for x in ("kesim", "paket", "kerf", "sahte-motor", PAKET["settings_id"], "levels", "book"))
    assert {"kesim", "paket"} <= set(o["admin"].get(f"/titaniumcam/ebat/plan/{pid}").json()["malzemeler"][0])
    # başka müşteri bu planı göremez
    m2 = o["TC"](o["app"])
    m2.post("/magaza/kayit", data={"full_name": "Başka", "username": "baska@test.com", "password": "1234"})
    assert m2.get(f"/magaza/ebat/plan/{pid}").status_code == 404 and o["TC"](o["app"]).get(f"/magaza/ebat/plan/{pid}").status_code == 401
    assert m2.post("/magaza/ebat/denetle", json=_govde(liste)).json()["opt"]["plan"] is None
    # O-08: yalnız ad / bant değişirse plan güncel kalır · O-07: adet değişirse eskir ve Gönder yeniden Optimize et ister
    isler = db.one("SELECT COUNT(*) n FROM cutting_jobs")["n"]
    adli = [{**YAN, "name": "Yan sol", "edges": ["0.8", "", "", ""], "note": "x"}, RAF, KAPAK, DIKME]
    assert m.post("/magaza/ebat/denetle", json=_govde(adli)).json()["opt"]["plan"] == pid
    degisik = [{**YAN, "qty": 5}, RAF, KAPAK, DIKME]
    assert m.post("/magaza/ebat/denetle", json=_govde(degisik)).json()["opt"]["plan"] is None
    assert m.post("/magaza/ebat/gonder", json=_govde(degisik)).status_code == 400
    assert m.post("/magaza/ebat/denetle", json=_govde([{**YAN, "grain_locked": True}, RAF, KAPAK, DIKME])).json()["opt"]["plan"] is None
    # aynı liste yeniden optimize edilmez: saklı plan döner, yeni iş açılmaz
    assert _optimize(o, liste) == {"durum": "bitti", "plan": pid} and db.one("SELECT COUNT(*) n FROM cutting_jobs")["n"] == isler
    # O-09: tarayıcıdan sahte plan gelirse yok sayılır; sunucunun planı bağlanır
    sahte = {"schema": 1, "materials": [{"material": "Beyaz", "boards": 99, "layouts": []}], "totals": {"boards": 99}}
    r = m.post("/magaza/ebat/gonder", json=_govde(adli, plan=sahte, plan_id=12345, plan_json=json.dumps(sahte)))
    assert r.status_code == 200, r.text
    oid = r.json()["id"]
    sip = db.one("SELECT * FROM cutting_orders WHERE id=?", (oid,))
    assert sip["plan_id"] == pid and db.one("SELECT order_id FROM cutting_plans WHERE id=?", (pid,))["order_id"] == oid
    # müşteri gönderdiği siparişte planı görür
    assert f'"plan": {pid}' in m.get(f"/magaza/ebat/{oid}").text and m.get(f"/magaza/ebat/plan/{pid}").status_code == 200
    # O-10: onaylı sipariş plan alanıyla gider; plan saklanan JSON ile birebir, line_no'lar satırlarla aynı
    assert _havuz(o, k) == []
    t = o["admin"].get(f"/titaniumcam/ebat/{oid}").text
    assert "Planın ayarı" in t and PAKET["settings_id"] in t and "Atölyenin son ayarı" in t and "eski ayarla" not in t
    o["admin"].post(f"/titaniumcam/ebat/{oid}/onayla")
    ham = o["TC"](o["app"]).get(A + "/cutting-orders?status=approved&unclaimed=1&station=CNC-1", headers=_h(k))
    s = ham.json()["orders"][0]
    assert s["plan"] == plan and json.dumps(plan, ensure_ascii=False) in ham.text
    nolar = {str(x["line_no"]) for x in s["lines"]}
    assert len(nolar) == len(s["lines"]) and {q["line_no"] for pm in s["plan"]["materials"] for l in pm["layouts"] for q in l["parts"]} <= nolar
    # aynı liste ikinci kez gönderilirse plan kopyalanır: iki sipariş birbirinin planına bağlı kalmaz
    r = m.post("/magaza/ebat/gonder", json=_govde(liste))
    assert r.status_code == 200
    p2 = db.one("SELECT plan_id FROM cutting_orders WHERE id=?", (r.json()["id"],))["plan_id"]
    assert p2 and p2 != pid and db.one("SELECT plan_json FROM cutting_plans WHERE id=?", (p2,))["plan_json"] == p["plan_json"]


def test_eskime_ve_yonetici(o):
    """O-12, O-13: levha ölçüsü ya da atölye ayarı değişince yönetici uyarılır, plan yine gider; yönetici yeniden
    optimize edebilir; yönetici satırları değiştirirse eski plan gönderilmez."""
    _sifirla(o)
    k, m, db, a = _anahtar(o), o["musteri"], o["db"], o["admin"]
    liste = [YAN, RAF]
    pid = _optimize(o, liste)["plan"]
    oid = m.post("/magaza/ebat/gonder", json=_govde(liste)).json()["id"]
    a.post(f"/titaniumcam/ebat/{oid}/onayla")
    # O-12: Beyaz'ın eni 2100 olur
    _tanim(o, [("Beyaz", 18, 2800, 2100, 0), LEVHALAR[1]])
    t = a.get(f"/titaniumcam/ebat/{oid}").text
    assert "Levha ölçüsü değişti: Beyaz 18 — plan 2800 × 2070, liste 2800 × 2100" in t
    assert _havuz(o, k)[0]["plan"]["materials"][0]["board_width_mm"] == 2070.0         # plan yine gider: TitaniumCam "Levha ölçüsü farklı" der
    assert m.post("/magaza/ebat/denetle", json=_govde(liste)).json()["opt"]["plan"] is None   # yeni liste için plan eski
    _tanim(o, LEVHALAR)
    assert "Levha ölçüsü değişti" not in a.get(f"/titaniumcam/ebat/{oid}").text
    # O-13: atölye testereyi değiştirip paketi yeniden gönderir
    assert _ayar(o, k, settings_id="aaaaaaaaaaaaaaaa", kerf_mm=3.2).status_code == 200
    t = a.get(f"/titaniumcam/ebat/{oid}").text
    assert "Plan eski ayarla kuruldu, atölyede kesilemeyebilir" in t and "aaaaaaaaaaaaaaaa" in t
    assert m.post("/magaza/ebat/denetle", json=_govde(liste)).json()["opt"]["plan"] is None
    yeni = _optimize(o, liste)["plan"]
    assert yeni != pid and db.one("SELECT settings_id FROM cutting_plans WHERE id=?", (yeni,))["settings_id"] == "aaaaaaaaaaaaaaaa"
    assert _havuz(o, k)[0]["plan"]["settings_id"] == PAKET["settings_id"]              # gönderilmiş siparişin planı değişmez
    # yönetici müşteri adına yeniden optimize eder: yeni plan bağlanır, onay kalkar
    r = a.post(f"/titaniumcam/ebat/{oid}/optimize")
    assert r.status_code == 200, r.text
    assert _bekle(a, "/titaniumcam/ebat/optimize", r.json()["is"])["durum"] == "bitti"
    sip = db.one("SELECT * FROM cutting_orders WHERE id=?", (oid,))
    assert sip["status"] == "bekliyor" and sip["plan_id"] not in (0, pid)
    assert db.one("SELECT COUNT(*) n FROM cutting_plans WHERE order_id=?", (oid,))["n"] == 1
    assert "eski ayarla" not in a.get(f"/titaniumcam/ebat/{oid}").text
    assert m.get(f"/magaza/ebat/optimize/{r.json()['is']}").status_code == 404            # müşteri yöneticinin işini soramaz
    a.post(f"/titaniumcam/ebat/{oid}/onayla")
    assert _havuz(o, k)[0]["plan"]["settings_id"] == "aaaaaaaaaaaaaaaa"
    # yönetici yalnız adı değiştirirse plan kalır; adedi değiştirirse plan kalkar ve atölyeye gönderilmez
    r = a.post(f"/titaniumcam/ebat/{oid}/kaydet", json=_govde([{**YAN, "name": "Yan panel"}, RAF]))
    assert r.status_code == 200 and "planı kalktı" not in r.json()["url"] and db.one("SELECT plan_id FROM cutting_orders WHERE id=?", (oid,))["plan_id"]
    r = a.post(f"/titaniumcam/ebat/{oid}/kaydet", json=_govde([{**YAN, "qty": 6}, RAF]))
    assert r.status_code == 200 and db.one("SELECT plan_id FROM cutting_orders WHERE id=?", (oid,))["plan_id"] == 0
    assert "Bu siparişin kesim planı yok" in a.get(f"/titaniumcam/ebat/{oid}").text
    a.post(f"/titaniumcam/ebat/{oid}/onayla")
    assert "plan" not in _havuz(o, k)[0]
    # atölyeye alınmış sipariş yeniden optimize edilmez
    assert o["TC"](o["app"]).post(A + f"/cutting-orders/E-{oid}/claim", headers=_h(k), json={"station": "CNC-1"}).status_code == 200
    assert a.post(f"/titaniumcam/ebat/{oid}/optimize").status_code == 400
    assert _ayar(o, k).status_code == 200


def test_iptal_ve_hiz(o):
    """O-15: aynı müşteri art arda optimize ederse yalnız sonuncusu çalışır. Bölüm 11.2: dakikada en çok 6."""
    _sifirla(o)
    m, db = o["musteri"], o["db"]
    isler = []
    for i in range(3):
        r = m.post("/magaza/ebat/optimize", json=_govde([{**YAN, "name": "YAVAS", "qty": i + 1}]))
        assert r.status_code == 200 and r.json()["durum"] == "calisiyor"
        isler.append(r.json()["is"])
        time.sleep(0.4)
    assert _bekle(m, "/magaza/ebat/optimize", isler[2])["durum"] == "bitti"
    assert [db.one("SELECT durum FROM cutting_jobs WHERE id=?", (j,))["durum"] for j in isler] == ["iptal", "iptal", "bitti"]
    assert m.get(f"/magaza/ebat/optimize/{isler[0]}").json()["durum"] == "iptal"
    assert db.one("SELECT COUNT(*) n FROM cutting_plans")["n"] == 1
    kodlar = [m.post("/magaza/ebat/optimize", json=_govde([{**RAF, "qty": i + 1}])).status_code for i in range(4)]
    assert kodlar == [200, 200, 200, 429]
    r = m.post("/magaza/ebat/optimize", json=_govde([{**RAF, "qty": 9}]))
    assert r.status_code == 429 and "Dakikada" in r.json()["hata"]
    db.execute("DELETE FROM cutting_jobs")


def test_motor_kapali(o):
    """O-16: motor çalışmıyorsa "Optimizasyon yapılamadı"; sipariş plansız gönderilebilir. Sınırı aşan liste motora gitmez."""
    _sifirla(o)
    m, db = o["musteri"], o["db"]
    # motor hata verirse: müşteri nedeni görmez, plan kaydedilmez, aynı liste plansız gönderilebilir
    patla = [{**YAN, "name": "PATLA"}]
    s = _optimize(o, patla)
    assert s == {"durum": "hata", "hata": "Optimizasyon yapılamadı"} and db.one("SELECT COUNT(*) n FROM cutting_plans")["n"] == 0
    d = m.post("/magaza/ebat/denetle", json=_govde(patla)).json()["opt"]
    assert d["acik"] is True and d["plan"] is None and d["serbest"] is True and "plansız" in d["not"]
    assert m.post("/magaza/ebat/gonder", json=_govde([{**YAN, "qty": 3}])).status_code == 400       # başka liste için kural sürer
    r = m.post("/magaza/ebat/gonder", json=_govde(patla))
    assert r.status_code == 200 and db.one("SELECT plan_id FROM cutting_orders WHERE id=?", (r.json()["id"],))["plan_id"] == 0
    # motor kurulu değil
    asil = os.environ["EBATLAMA_MOTOR_DIR"]
    os.environ["EBATLAMA_MOTOR_DIR"] = o["bos"]
    try:
        assert "motoru sunucuda kurulu değil" in o["admin"].get("/titaniumcam/ebat/tanim").text
        assert m.post("/magaza/ebat/denetle", json=_govde([RAF])).json()["opt"]["serbest"] is True
        assert _optimize(o, [RAF])["durum"] == "hata"
        assert m.post("/magaza/ebat/gonder", json=_govde([RAF])).status_code == 200
    finally:
        os.environ["EBATLAMA_MOTOR_DIR"] = asil
    # toplam 20 000 parçayı aşan liste motora gitmeden reddedilir; sipariş plansız gider
    db.execute("DELETE FROM cutting_jobs")
    cok = [{**RAF, "qty": 10000}, {**YAN, "qty": 10000}, {**RAF, "name": "Ek", "qty": 1}]
    r = m.post("/magaza/ebat/optimize", json=_govde(cok))
    assert r.status_code == 400 and "20.000" in r.json()["hata"] and db.one("SELECT COUNT(*) n FROM cutting_jobs")["n"] == 0
    assert m.post("/magaza/ebat/gonder", json=_govde(cok)).status_code == 200


def test_fiyat_plandan(o):
    """Planlı siparişte levha sayısı tahminden değil plandan gelir (plaka hesabı: levha sayısı × levha fiyatı)."""
    _sifirla(o)
    m, db = o["musteri"], o["db"]
    _tanim(o, LEVHALAR, fiyat=1000)
    try:
        liste = [YAN, RAF]                                    # sahte motor: her parça ayrı levha → 6 levha (tahmin 1 levha)
        assert m.post("/magaza/ebat/denetle", json=_govde(liste)).json()["fiyat"]["gruplar"][0] == {
            "malzeme": "Beyaz", "kalinlik": 18, "levha": "2800 × 2070", "plaka": 1, "sigmayan": 0, "plan": False}
        _optimize(o, liste)
        f = m.post("/magaza/ebat/denetle", json=_govde(liste)).json()["fiyat"]
        assert f["gruplar"][0]["plaka"] == 6 and f["gruplar"][0]["plan"] is True and f["plaka"] == 6
        oid = m.post("/magaza/ebat/gonder", json=_govde(liste)).json()["id"]
        assert db.one("SELECT tutar FROM cutting_orders WHERE id=?", (oid,))["tutar"] == 6000
        t = o["admin"].get(f"/titaniumcam/ebat/{oid}").text
        assert "kesim planındandır" in t and ">plan</span>" in t
    finally:
        _tanim(o, LEVHALAR)


def test_bir_ondalik(o):
    """Bölüm 5.2: motor ölçüyü bir ondalığa yuvarlar; formda bir ondalıktan fazlasına izin verilmez."""
    m = o["musteri"]
    assert m.post("/magaza/ebat/denetle", json=_govde([{**RAF, "length_mm": 562.5}])).json()["bozuk"] is False
    d = m.post("/magaza/ebat/denetle", json=_govde([{**RAF, "length_mm": 562.55}])).json()
    assert d["bozuk"] is True and "bir ondalık" in d["sorunlar"][0]["hata"][0]


def test_ekran(o):
    """Form: Optimize et düğmesi ve plan kartı sayfada; atölye ayarı müşteri sayfasına yazılmaz."""
    t = o["musteri"].get("/magaza/ebat/yeni").text
    assert 'id="optimize"' in t and 'id="planKart"' in t and "/magaza/ebat/optimize" in t
    assert PAKET["settings_id"] not in t and "kerf" not in t and "Planın ayarı" not in t


@pytest.mark.skipif(not GERCEK, reason="EBATLAMA_GERCEK_MOTOR verilmedi (motor kodu repoda değil)")
def test_gercek_motor_o04():
    """O-04, O-05, O-06: belgedeki 6.1 işi gerçek motorla — 2 levha, fire %74,08, Dikme sığmıyor, Tabla'nın levhası yok."""
    import ebat_plan as EP
    eski = os.environ.get("EBATLAMA_MOTOR_DIR")
    os.environ["EBATLAMA_MOTOR_DIR"] = GERCEK
    try:
        istek = {"settings": PAKET,
                 "boards": [{"material": "Beyaz", "thickness_mm": 18, "length_mm": 2800, "width_mm": 2070, "grain": False, "stock": 25},
                            {"material": "Meşe", "thickness_mm": 18, "length_mm": 2800, "width_mm": 2070, "grain": True, "stock": None}],
                 "lines": [{"line_no": "1", "name": "Yan", "material": "Beyaz", "thickness_mm": 18, "length_mm": 720, "width_mm": 560, "qty": 4, "grain_locked": None},
                           {"line_no": "2", "name": "Raf", "material": "Beyaz", "thickness_mm": 18, "length_mm": 764, "width_mm": 540, "qty": 2, "grain_locked": None},
                           {"line_no": "3", "name": "Kapak", "material": "Meşe", "thickness_mm": 18, "length_mm": 716, "width_mm": 396, "qty": 2, "grain_locked": None},
                           {"line_no": "4", "name": "Dikme", "material": "Beyaz", "thickness_mm": 18, "length_mm": 2900, "width_mm": 100, "qty": 1, "grain_locked": None},
                           {"line_no": "5", "name": "Tabla", "material": "Ceviz", "thickness_mm": 18, "length_mm": 1200, "width_mm": 600, "qty": 1, "grain_locked": None}]}
        plan, motor, hata = EP.calistir(istek)
        assert not hata and motor
        print(json.dumps(plan, ensure_ascii=False))
        assert plan["totals"]["boards"] == 2 and plan["totals"]["waste_pct"] == 74.08
        assert plan["unplaced"] == [{"line_no": "4", "qty": 1, "reason": "does_not_fit"}] and plan["errors"] == [{"line_no": "5", "reason": "no_board"}]
        for pm in plan["materials"]:
            kutular = []
            for l in pm["layouts"]:
                for q in l["parts"]:
                    assert q["x"] >= 10 - 0.05 and q["y"] >= 10 - 0.05 and q["x"] + q["length"] <= 2800 + 0.05 and q["y"] + q["width"] <= 2070 + 0.05
                    assert not any(q["x"] < b["x"] + b["length"] - 0.05 and b["x"] < q["x"] + q["length"] - 0.05 and q["y"] < b["y"] + b["width"] - 0.05
                                   and b["y"] < q["y"] + q["width"] - 0.05 for b in kutular)
                    kutular.append(q)
                kutular = []
            if pm["material"] == "Meşe":
                assert all(not q["rotated"] for l in pm["layouts"] for q in l["parts"])
    finally:
        if eski is None:
            os.environ.pop("EBATLAMA_MOTOR_DIR", None)
        else:
            os.environ["EBATLAMA_MOTOR_DIR"] = eski
