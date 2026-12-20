"""Dil seçimi (Türkçe / İngilizce): çerez, betiklerin eklenmesi, sözlüğün sağlamlığı ve şablon kapsamı.

    python3 -m pytest tests/test_dil.py -v

Müşteri şablonuna yeni Türkçe metin eklenince test_sablon_kapsami çevirisi olmayanları listeler:
karşılığını static/dil_en.js'e yazın (ya da çevrilmeyecekse aşağıdaki CEVRILMEZ'e ekleyin).
"""
import os
import re
import sys
import tempfile

import pytest

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

# Müşterinin gördüğü şablonlar (yönetim ekranları Türkçe kalır)
MUSTERI_SABLONLARI = """magaza_base magaza_home magaza_sepet magaza_giris magaza_kayit magaza_siparisler magaza_yasal
kabin_ana kabin_sifirdan kabin_basit kabin_siparis kabin_parca ebat_form ebat_liste parca_kes kesim stand_form stand_sonuc
koltuk_musteri koltuk_editor _google _stand_kart""".split()
# Çevrilmeyen metinler: marka, örnek değer, birim
CEVRILMEZ = {"Minifix", "Logo", "Excel (.xlsx) ya da CSV", "ornek@mail.com", "05xx xxx xx xx", "800x400x2", "TR", "EN", "Türkçe", "English",
             "Plan", "plan", "Stand", "mm", "m²", "PNG", "JPG"}


async def sahte_bilgi(yenile=False):
    return {"kabin_sablonlari": [{"ad": "Alt Dolap", "en": 600, "boy": 860, "derinlik": 560}], "malzemeler": [], "bantlar": [], "raylar": [],
            "menteseler": [], "baglantilar": [], "arkaliklar": [], "kulplar": {}, "eleman_sablonlari": {}}


@pytest.fixture(scope="module")
def o():
    from fastapi.testclient import TestClient
    import config
    import db
    config.DB_PATH = db.DB_PATH = os.path.join(tempfile.mkdtemp(), "dil.db")
    db.init()
    import kabin_istemci
    kabin_istemci.bilgi = sahte_bilgi
    import main
    return {"app": main.app, "TC": TestClient}


def test_dil_secimi(o):
    c = o["TC"](o["app"])
    r = c.get("/dil/en?next=/magaza/sepet?x=1", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/magaza/sepet?x=1"
    assert "dil=en" in r.headers["set-cookie"] and "Max-Age=31536000" in r.headers["set-cookie"]
    for kotu in ("//kotu.site/x", "https://kotu.site", "/\\kotu.site", "javascript:alert(1)", ""):   # yalnız site içi yol
        assert c.get("/dil/tr", params={"next": kotu}, follow_redirects=False).headers["location"] == "/"
    r = c.get("/dil/de?next=/", follow_redirects=False)                                             # bilinmeyen dil: çerez yazılmaz
    assert r.status_code == 303 and "set-cookie" not in r.headers


def test_betikler_yalniz_ingilizcede(o):
    tr = o["TC"](o["app"])
    s = tr.get("/").text
    assert "dil_en.js" not in s and "/static/dil.js" not in s            # Türkçe sayfaya hiçbir şey eklenmez
    assert 'href="/dil/en?next=/"' in s and 'id="dilSecici"' in s        # seçici görünür
    s = tr.get("/magaza/giris?next=/kabin").text
    assert "/dil/en?next=/magaza/giris%3Fnext%3D/kabin" in s             # gelinen sayfaya (sorgusuyla) döner
    en = o["TC"](o["app"])
    en.cookies.set("dil", "en")
    for yol in ("/", "/magaza/giris", "/magaza/sepet", "/kabin/sifirdan", "/gizlilik"):
        s = en.get(yol).text
        assert re.search(r'<script src="/static/dil_en\.js\?v=[0-9a-f]+"></script><script src="/static/dil\.js\?v=[0-9a-f]+"></script>', s), yol
        assert s.index("dil_en.js") < s.index("<title>"), yol            # başta: sayfa çizilmeden çevrilir
    assert "dil_en.js" not in en.get("/login").text                      # yönetim girişi Türkçe kalır
    kotu = o["TC"](o["app"])
    kotu.cookies.set("dil", "xx")
    assert "dil_en.js" not in kotu.get("/").text
    assert en.get("/static/dil.js").status_code == 200 and en.get("/static/dil_en.js").status_code == 200


def test_sozluk():
    import dil
    s, p = dil.sozluk()
    assert len(s) > 800 and len(p) > 80
    for tr, en in s.items():
        assert tr == tr.strip() and "  " not in tr and en.strip(), tr
        assert "<" not in en or ">" not in en, tr                        # çeviride HTML olmaz (metin olarak yazılır)
    for r, y in p:
        for i in re.findall(r"⟦#?(\d)⟧", y):
            assert int(i) <= r.groups, (r.pattern, y)
        assert not r.match(""), r.pattern
    # tam metin, baştaki simge / sondaki noktalama, ayraç, kalıp, çevrilmiş değer
    assert dil.cevir("Sepetim") == "My cart"
    assert dil.cevir("  ✓ Kaydedildi ") == "  ✓ Saved "
    assert dil.cevir("Henüz dolap yok.") == "No cabinets yet."
    assert dil.cevir("3 parça · 2 plaka") == "3 parts · 2 sheets"
    assert dil.cevir("Bir siparişte en çok 500 satır olabilir") == "An order can have at most 500 rows"
    assert dil.cevir("4. satır (Dikme): 1 adet levhaya sığmıyor") == "Row 4 (Dikme): 1 pcs does not fit on the sheet"
    assert dil.cevir("“raf” için 3 kabin") == "3 cabinets for “raf”"
    assert dil.cevir("Bilinmeyen bir cümle") is None and dil.cevir("18 mm") is None and dil.cevir("") is None
    # betik ile aynı sözlük: dosya tarayıcının okuyacağı biçimde
    ham = open(os.path.join(APP, "static", "dil_en.js"), encoding="utf-8").read()
    assert "window.DIL_SOZLUK = {s: {" in ham and ham.rstrip().endswith("]};")
    b = open(os.path.join(APP, "static", "dil.js"), encoding="utf-8").read()
    assert "MutationObserver" in b and "translate=\"no\"" in b and "hasAttribute('value')" in b


def _metinler(ad):
    """Şablondaki sabit görünen metinler (jinja ifadeleri ve betikler dışında)."""
    s = open(os.path.join(APP, "templates", ad + ".html"), encoding="utf-8").read()
    s = re.sub(r"\{#.*?#\}", " ", s, flags=re.S)
    s = re.sub(r"<(script|style)\b.*?</\1>", "\x00", s, flags=re.S)
    s = re.sub(r'<[^>]*translate="no"[^>]*>.*?</(?:div|span|li|a)>', "\x00", s, flags=re.S)
    out = set(re.findall(r'\b(?:placeholder|title|aria-label|alt)="([^"{]*)"', s))
    s = re.sub(r"\{%.*?%\}", "\x00", s, flags=re.S)
    s = re.sub(r"\{\{.*?\}\}", "\x01", s, flags=re.S)
    for t in re.split(r"<[^>]*>|\x00", s):
        t = re.sub(r"\s+", " ", t).strip()
        if "\x01" not in t:                                              # değişken içeren metin kalıpla çevrilir; burada denetlenmez
            out.add(t)
    return {t for t in out if re.search(r"[A-Za-zÇĞİÖŞÜçğıöşü]{2}", t)}


def test_sablon_kapsami():
    import dil
    import html
    eksik = {}
    for ad in MUSTERI_SABLONLARI:
        for t in _metinler(ad):
            t = html.unescape(t)
            if t in CEVRILMEZ or dil.cevir(t) is not None:
                continue
            if all(x.strip() in CEVRILMEZ or dil.cevir(x) is not None or not re.search(r"[A-Za-zÇĞİÖŞÜçğıöşü]{2}", x) for x in re.split(r" · | — ", t)):
                continue
            eksik.setdefault(ad, []).append(t)
    assert not eksik, "İngilizce karşılığı yok (static/dil_en.js'e ekleyin):\n" + "\n".join(
        f"  {ad}: {t!r}" for ad, ts in sorted(eksik.items()) for t in sorted(ts))
