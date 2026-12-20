"""Dil seçimi (Türkçe / İngilizce) — müşteri sitesi.

Sayfalar Türkçe üretilir. İngilizce seçiliyse (çerez: dil=en) müşteri şablonları başa iki betik koyar:
static/dil_en.js (sözlük) ve static/dil.js (görünen metni sözlükten çevirir). Türkçe seçiliyken
sayfaya hiçbir şey eklenmez. Yönetim ekranları her zaman Türkçedir.

Sözlükte olmayan metin Türkçe kalır. Yeni metin eklenince static/dil_en.js'e karşılığı yazılır;
tests/test_dil.py şablonlardaki çevrilmemiş metinleri listeler.
"""
import os

from config import BASE_DIR

DILLER = ("tr", "en")
CEREZ = "dil"
_DOSYALAR = [os.path.join(BASE_DIR, "static", a) for a in ("dil.js", "dil_en.js")]


def dil(request):
    d = request.cookies.get(CEREZ, "")
    return d if d in DILLER else "tr"


def surum():
    """Betik adreslerine eklenen sürüm: dosya değişince tarayıcı yenisini alır."""
    try:
        return format(int(max(os.path.getmtime(p) for p in _DOSYALAR)), "x")
    except OSError:
        return "0"


def guvenli_hedef(hedef):
    """Dil değişince dönülecek adres: yalnız site içi yol."""
    h = hedef or "/"
    return h if h.startswith("/") and not h.startswith("//") and "\\" not in h and "\n" not in h and "\r" not in h else "/"


# ── Sözlük (static/dil_en.js) — sunucu tarafında okuma: testler ve bakım içindir; sayfalar tarayıcıda çevrilir ──
import json as _json
import re as _re

_HARF = _re.compile(r"[A-Za-zÇĞİÖŞÜçğıöşü]")
_EK = _re.compile(r"^([^A-Za-zÇĞİÖŞÜçğıöşü0-9(\"“'{]*)(.*?)([^A-Za-zÇĞİÖŞÜçğıöşü0-9)%²³\"”'}\]]*)$", _re.S)
_AYRAC = (" · ", " — ", " – ", " | ", " → ")
_SOZLUK = {"mtime": None, "s": {}, "p": []}


def sozluk():
    """(tam metinler, [(derlenmiş kalıp, çeviri)]) — dosya değişince yeniden okunur."""
    yol = _DOSYALAR[1]
    mt = os.path.getmtime(yol)
    if _SOZLUK["mtime"] != mt:
        ham = open(yol, encoding="utf-8").read()
        a, b = ham.index("{s: {") + 4, ham.index("}, p: [")
        s = _json.loads(ham[a:b + 1])
        p = _json.loads(ham[b + 6:ham.rindex("]};") + 1])
        _SOZLUK.update(mtime=mt, s=s, p=[(_re.compile("^(?:" + r + ")$"), y) for r, y in p])
    return _SOZLUK["s"], _SOZLUK["p"]


def _cekirdek(ic):
    if not ic or not _HARF.search(ic):
        return None
    s, p = sozluk()
    if ic in s:
        return s[ic]
    k = _EK.match(ic)
    if k and (k.group(1) or k.group(3)) and k.group(2):
        c = _cekirdek(k.group(2))
        if c is not None:
            return k.group(1) + c + k.group(3)
    for r, y in p:
        e = r.match(ic)
        if e:
            def koy(m, e=e):
                g = e.group(int(m.group(2))) or ""
                return (_cekirdek(g.strip()) or g) if m.group(1) else g
            return _re.sub(r"⟦(#?)(\d)⟧", koy, y)
    for a in _AYRAC:
        if a in ic:
            parcalar = [(_cekirdek(x.strip()), x) for x in ic.split(a)]
            if any(c is not None for c, _x in parcalar):
                return a.join(c if c is not None else x for c, x in parcalar)
    if ", " in ic:                               # yalnız her parça sözlükteyse (cümleler yarım çevrilmesin)
        out = [_cekirdek(x.strip()) if _HARF.search(x) else x for x in ic.split(", ")]
        if all(x is not None for x in out):
            return ", ".join(out)
    return None


def cevir(metin):
    """Türkçe metnin İngilizcesi; sözlükte yoksa None. static/dil.js ile aynı kurallar."""
    m = _re.match(r"^(\s*)(.*?)(\s*)$", metin or "", _re.S)
    c = _cekirdek(_re.sub(r"\s+", " ", m.group(2)))
    return None if c is None else m.group(1) + c + m.group(3)
