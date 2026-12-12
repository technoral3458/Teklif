"""Arkalık seçimi ve yönetici kanal ayarı testleri (motor yerine sahte servis).

    python3 -m pytest tests/test_arkalik.py -v
"""
import json
import os
import re
import sys
import tempfile

import pytest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

ARKALIKLAR = [
    {"ad": "Kanalli 8", "tip": "KANALLI", "kalinlik": 8, "malzeme": "ARK8", "alanlar": {"kalinlik": 8, "kanal_derinlik": 8.0, "kanal_geri": 18.0}},
    {"ad": "Lambali 5", "tip": "LAMBALI", "kalinlik": 5, "malzeme": "ARK5", "alanlar": {"kalinlik": 5, "lamba_derinlik": 9.0}},
    {"ad": "Cakma 5", "tip": "CAKMA", "kalinlik": 5, "malzeme": "ARK5", "alanlar": {}},
]
GELEN = []


def _view(k):
    p2 = [{"id": "g", "tur": "govde", "katman": "govde", "kutu": {}}]
    if k.get("ark"):
        p2.append({"id": "ark1", "tur": "arkalik", "katman": "ic", "kutu": {}, "kalinlik": k["ark"]["kalinlik"]})
    return {"kabin": k, "govde": {"en": k["en"], "boy": k["boy"], "derinlik": k["derinlik"]}, "gozler": [], "hata_var": False,
            "doktor": [], "ozet": {"parca": 5}, "maliyet": [], "parcalar2b": p2, "parcalar3b": [], "ozellik": {"adet": 1},
            "motor_surumu": "t", "tanim_surumu": "t", "sonuc": {}}


async def sahte_islem(kabin, islemler, rol, izinler):
    import kabin_istemci as KI
    k = json.loads(json.dumps(kabin)) if kabin else None
    kapali = KI.KAPALI_KODLAR().get("arkalik", []) if rol != "yonetici" and KI.KAPALI_KODLAR else []
    for i in islemler:
        if i["tip"] != "goster":
            GELEN.append((rol, i))
        if i["tip"] == "yeni":
            k = {"sablon": i["sablon"], "en": i.get("en", 600), "boy": i.get("boy", 860), "derinlik": 560, "adet": 1, "uid": 1, "ark": None}
        elif i["tip"] == "sil":
            assert "duzenle.sil" in izinler and i["id"] == "ark1"
            k["ark"] = None
        elif i["tip"] == "ekle" and i["tur"] == "arkalik":
            assert "ekle.arkalik" in izinler
            if i["sablon"] in kapali:
                raise KI.ServisHatasi("Bu şablon seçilemez")
            a = next(x for x in ARKALIKLAR if x["ad"] == i["sablon"])
            k["ark"] = {"sablon": a["ad"], "kalinlik": a["kalinlik"], **(i.get("secenek") or {}).get("ozel", {})}
    return _view(k)


async def sahte_bilgi(yenile=False):
    return {"kabin_sablonlari": [{"ad": "Alt Dolap", "en": 600, "boy": 860, "derinlik": 560, "alt_sablonlar": {"arkalik": "Kanalli 8"}}],
            "malzemeler": [], "bantlar": [], "raylar": [], "menteseler": [], "baglantilar": [], "arkaliklar": ARKALIKLAR, "kulplar": {},
            "eleman_sablonlari": {"arkalik": [a["ad"] for a in ARKALIKLAR]}}


@pytest.fixture(scope="module")
def o():
    from fastapi.testclient import TestClient
    import config
    import db
    config.DB_PATH = db.DB_PATH = os.path.join(tempfile.mkdtemp(), "ark.db")
    db.init()
    import kabin_istemci
    kabin_istemci.islem, kabin_istemci.bilgi = sahte_islem, sahte_bilgi
    import main
    a = TestClient(main.app)
    assert a.post("/login", data={"username": "admin", "password": "admin123"}, follow_redirects=False).status_code == 303
    return {"db": db, "app": main.app, "TC": TestClient, "admin": a}


def test_etiket():
    from routers.kabin import arkalik_etiket
    assert arkalik_etiket({"tip": "KANALLI", "kalinlik": 8}) == "Kanallı · 8 mm"
    assert arkalik_etiket({"tip": "LAMBALI", "kalinlik": 5.0}) == "Lambalı · 5 mm"
    assert arkalik_etiket({"tip": "CAKMA", "kalinlik": 5}) == "Çakma · 5 mm" and arkalik_etiket({"tip": "ÇAKMA", "kalinlik": 3}) == "Çakma · 3 mm"
    assert arkalik_etiket({"tip": "OZEL", "kalinlik": 4}) == "Ozel · 4 mm"


def test_arkalik_secimi(o):
    db = o["db"]
    a = o["admin"]
    # yönetici ekranı: şablonlar, motor alanları
    s = a.get("/titaniumcam/kabinler").text
    assert "Çekmece ayarları" in s and "Şablondaki gibi" in s
    assert "Arkalık seçenekleri ve kanal ayarı" in s and "Kanallı · 8 mm" in s and "kanal_derinlik" in s and 'placeholder="18"' in s
    # kanal ayarı: Kanalli 8 için derinlik 10, geri 20 (motorla aynı değer / boş / geçersiz saklanmaz); Çakma müşteriye kapalı
    a.post("/titaniumcam/kabin/modeller/arkalik-ayar", data={
        "acik:Kanalli 8": "1", "acik:Lambali 5": "1",
        "oz:Kanalli 8:kanal_derinlik": "10", "oz:Kanalli 8:kanal_geri": "20,5", "oz:Kanalli 8:kalinlik": "8",
        "oz:Lambali 5:lamba_derinlik": "", "oz:Lambali 5:uydurma": "5", "oz:Cakma 5:kalinlik": "x"})
    from routers.kabin import arkalik_ozel, kapali_kodlar
    assert arkalik_ozel() == {"Kanalli 8": {"kanal_derinlik": 10.0, "kanal_geri": 20.5}}
    assert kapali_kodlar().get("arkalik") == ["Cakma 5"]
    s = a.get("/titaniumcam/kabinler").text
    assert 'value="20.5"' in s and 'value="10"' in s

    # müşteri: yeni dolap → otomatik arkalık yöneticinin kanal ayarıyla eklenir
    c = o["TC"](o["app"])
    GELEN.clear()
    url = c.post("/kabin/yeni", data={"sablon": "Alt Dolap"}, follow_redirects=False).headers["location"]
    tid = int(url.rsplit("/", 1)[1])
    ekle = next(i for _r, i in GELEN if i["tip"] == "ekle")
    assert ekle["sablon"] == "Kanalli 8" and ekle["secenek"] == {"ozel": {"kanal_derinlik": 10.0, "kanal_geri": 20.5}}
    assert db.one("SELECT arkalik FROM kabin_taslak WHERE id=?", (tid,))["arkalik"] == "Kanalli 8"
    s = c.get(url).text
    m = re.search(r"const ARKALIKLAR = (\[.*?\]);", s)
    assert json.loads(m.group(1)) == [{"ad": "Kanalli 8", "etiket": "Kanallı · 8 mm"}, {"ad": "Lambali 5", "etiket": "Lambalı · 5 mm"}]
    assert c.get(url + "/veri").json()["arkalik"] == "Kanalli 8"

    # değiştir: lambalı 5 → eski arkalık silinir, yenisi eklenir (özel ayar yok)
    GELEN.clear()
    j = c.post(url + "/arkalik", json={"sablon": "Lambali 5"}).json()
    assert [i["tip"] for _r, i in GELEN] == ["sil", "ekle"] and GELEN[1][1]["sablon"] == "Lambali 5" and "secenek" not in GELEN[1][1]
    assert j["arkalik"] == "Lambali 5" and any(p["tur"] == "arkalik" and p["kalinlik"] == 5 for p in j["parcalar2b"])
    assert json.loads(db.one("SELECT kabin_json FROM kabin_taslak WHERE id=?", (tid,))["kabin_json"])["ark"]["sablon"] == "Lambali 5"
    assert j["durum"]["geri"] is True                                       # geri alınabilir
    # müşteriye kapalı ya da uydurma şablon seçilemez; dolap değişmez
    assert c.post(url + "/arkalik", json={"sablon": "Cakma 5"}).status_code == 422
    assert c.post(url + "/arkalik", json={"sablon": "Yok Boyle"}).status_code == 422
    assert db.one("SELECT arkalik FROM kabin_taslak WHERE id=?", (tid,))["arkalik"] == "Lambali 5"
    # arkalıksız
    j = c.post(url + "/arkalik", json={"sablon": ""}).json()
    assert j["arkalik"] == "-" and not any(p["tur"] == "arkalik" for p in j["parcalar2b"])
    # tekrar kanallı: yöneticinin ayarı uygulanır
    GELEN.clear()
    c.post(url + "/arkalik", json={"sablon": "Kanalli 8"})
    assert [i["tip"] for _r, i in GELEN] == ["ekle"] and GELEN[0][1]["secenek"]["ozel"]["kanal_derinlik"] == 10.0
    # başkası değiştiremez
    assert o["TC"](o["app"]).post(url + "/arkalik", json={"sablon": ""}).status_code == 404


def test_servis_yardimcilari():
    """servis.py motor olmadan içe aktarılamaz; iki yardımcı kaynak metninden alınıp sınanır."""
    import dataclasses
    kaynak = open(os.path.join(APP, "kabin_servis", "servis.py"), encoding="utf-8").read()
    bas, son = kaynak.index("def _sayisal_alanlar"), kaynak.index("def _secenek_uygula")

    class Hata(Exception):
        pass

    def _sayi(v, ad, lo, hi):
        f = float(str(v).replace(",", "."))
        if not lo <= f <= hi:
            raise Hata(ad)
        return f
    ns = {"Any": object, "Hata": Hata, "_sayi": _sayi}
    exec(kaynak[bas:son], ns)

    @dataclasses.dataclass
    class Ark:
        tip: str = "KANALLI"
        kalinlik: float = 8.0
        kanal_derinlik: float = 8.0
        adet: int = 1
        gizle: bool = False
        _ic: float = 1.0
    a = Ark()
    assert ns["_sayisal_alanlar"](a) == {"kalinlik": 8.0, "kanal_derinlik": 8.0, "adet": 1}       # bool ve metin yok
    ns["_ozel_uygula"](a, {"kanal_derinlik": "10,5", "adet": 2})
    assert a.kanal_derinlik == 10.5 and a.adet == 2 and isinstance(a.adet, int)
    for kotu in ({"tip": 1}, {"gizle": 1}, {"yok": 1}, {"kanal_derinlik": 5000}, [1]):
        with pytest.raises(Hata):
            ns["_ozel_uygula"](a, kotu)

    class Duz:                                    # dataclass olmayan şablon
        def __init__(self):
            self.kalinlik, self.ad = 5, "x"
    assert ns["_sayisal_alanlar"](Duz()) == {"kalinlik": 5} and ns["_sayisal_alanlar"](None) == {}
