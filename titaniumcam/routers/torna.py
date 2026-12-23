"""Torna (yönetim): DXF kesiti yükle → 3B önizleme → simülasyon → NC kodu.

Hesap torna.py'dedir; burada kayıt (torna_is tablosu), sayfalar ve indirme vardır. Bölüm yalnız yöneticiye açıktır
(/titaniumcam/* yolu). Makineye özgü ayarlar (takım, ilerleme, NC biçimi) "varsayılan" olarak kabin_ayar'da
'torna' anahtarında durur; her iş kendi ayarını ayrıca saklar.
"""
import json
import os
import re
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

import db
import torna as T
from config import BASE_DIR

router = APIRouter()
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))

TABAN = "/titaniumcam/torna"
IS_EN_COK = 500
# çizime özgü olanlar işle birlikte kalır; gerisi makine varsayılanı olarak saklanabilir
CIZIM_ALANLARI = ("yon", "eksen", "eksen_deger", "birim", "ters", "kapali_katmanlar", "kutuk_cap")
_cizimler = {}                                # iş no → okunmuş çizim (DXF değişmez; yalnız yeniden okumayı önler)


def _json(v, vars):
    try:
        x = json.loads(v or "")
    except ValueError:
        return vars
    return x if isinstance(x, type(vars)) else vars


def varsayilan():
    r = db.one("SELECT deger FROM kabin_ayar WHERE anahtar='torna'")
    return T.ayar_temizle(_json(r["deger"] if r else "", {}))


def _is(iid):
    return db.one("SELECT id, ad, dosya_ad, ayar_json, ozet_json, olusturma, guncelleme FROM torna_is WHERE id=?", (iid,))


def _cizim(iid):
    if iid not in _cizimler:
        r = db.one("SELECT dxf FROM torna_is WHERE id=?", (iid,))
        if len(_cizimler) > 40:
            _cizimler.clear()
        _cizimler[iid] = T.dxf_oku(bytes(r["dxf"]))
    return _cizimler[iid]


def _yuvarla(nokta):
    return [[round(z, 4), round(x, 4)] for z, x in nokta]


def hesapla(cizim, ayar, ad):
    """Çizim + ayar → sayfanın ve NC indirmenin kullandığı sonuç. TornaHatasi fırlatabilir."""
    a = ayar
    p = T.profil_cikar(cizim, a["yon"], a["eksen"], a["eksen_deger"], a["birim"], a["ters"], a["kapali_katmanlar"])
    y = T.takim_yolu(p["profil"], a)
    nc = T.nc_yaz(y, a, ad)
    H = y["hareketler"]
    yol = sum(((b["z"] - q["z"]) ** 2 + (b["x"] - q["x"]) ** 2) ** 0.5 for q, b in zip(H, H[1:]))
    return {
        "profil": _yuvarla(p["profil"]), "boy": p["boy"], "cap": p["cap"], "cap_en_kucuk": p["cap_en_kucuk"],
        "yon": p["yon"], "eksen_kural": p["eksen_kural"], "birim": cizim["birim"], "olcek": p["olcek"],
        "egriler": [{"eksen": e["eksen"], "nokta": _yuvarla(e["nokta"])} for e in p["egriler"]],
        "katmanlar": [[k, n] for k, n in cizim["katmanlar"]],
        "kutuk_r": y["kutuk_r"], "guvenli_r": y["guvenli_r"], "uc_yolu": _yuvarla(y["uc_yolu"]),
        "hareketler": [[h["g"], round(h["z"], 4), round(h["x"], 4), h["f"], h["satir"]] for h in H],
        "nc": nc,
        "ozet": {"boy": p["boy"], "cap": p["cap"], "kutuk_cap": round(2 * y["kutuk_r"], 3), "satir": nc.count("\n"), "sure_dk": round(y["sure_dk"], 2),
                 "paso": y["paso_sayisi"], "yol_m": round(yol / 1000, 2), "kalan": round(y["kalan"], 3), "ayna_tasma": round(y["ayna_tasma"], 2)},
        "uyarilar": p["uyarilar"] + y["uyarilar"], "ayar": a,
    }


def _don(mesaj="", hata=""):
    return RedirectResponse(TABAN + "?" + (f"hata={quote(hata)}" if hata else f"mesaj={quote(mesaj)}"), status_code=303)


@router.get(TABAN, response_class=HTMLResponse)
async def liste(request: Request, mesaj: str = "", hata: str = ""):
    isler = db.query("SELECT id, ad, dosya_ad, ozet_json, olusturma, guncelleme FROM torna_is ORDER BY id DESC")
    for r in isler:
        r["ozet"] = _json(r["ozet_json"], {})
    return templates.TemplateResponse(request, "torna.html", {"request": request, "isler": isler, "mesaj": mesaj[:200], "hata": hata[:300]})


@router.post(TABAN + "/yukle")
async def yukle(request: Request):
    f = await request.form()
    dosya = f.get("dosya")
    if not getattr(dosya, "filename", ""):
        return _don(hata="Bir DXF dosyası seçin")
    veri = await dosya.read(T.DXF_EN_COK + 1)
    dosya_ad = re.sub(r"[^\w .()\-]", "", os.path.basename(dosya.filename.replace("\\", "/")))[:80]
    ad = " ".join(str(f.get("ad") or "").split())[:60] or (os.path.splitext(dosya_ad)[0] or "Torna işi")[:60]
    if (db.one("SELECT COUNT(*) n FROM torna_is") or {}).get("n", 0) >= IS_EN_COK:
        return _don(hata=f"En çok {IS_EN_COK} iş saklanır; eskilerden silin")
    a = varsayilan()
    try:
        cizim = T.dxf_oku(veri)
        s = hesapla(cizim, a, ad)
    except T.TornaHatasi as e:
        return _don(hata=str(e))
    iid = db.execute("INSERT INTO torna_is (ad, dosya_ad, dxf, ayar_json, ozet_json) VALUES (?,?,?,?,?)",
                     (ad, dosya_ad, veri, json.dumps(a, ensure_ascii=False), json.dumps(s["ozet"])))
    _cizimler[iid] = cizim
    return RedirectResponse(f"{TABAN}/{iid}", status_code=303)


@router.get(TABAN + "/{iid}", response_class=HTMLResponse)
async def is_sayfa(request: Request, iid: int):
    r = _is(iid)
    if not r:
        return _don(hata="İş bulunamadı")
    return templates.TemplateResponse(request, "torna_is.html", {
        "request": request, "r": r, "ayar": T.ayar_temizle(_json(r["ayar_json"], {}), varsayilan()), "taban": TABAN})


@router.post(TABAN + "/{iid}/hesapla")
async def is_hesapla(request: Request, iid: int):
    """Gövde: {"ayar": {...}, "ad": "...", "kaydet": true, "varsayilan": false}. Ayarı uygular, sonucu döner."""
    r = _is(iid)
    if not r:
        return JSONResponse({"hata": "İş bulunamadı"}, status_code=404)
    govde = await request.body()
    if len(govde) > 64 * 1024:
        return JSONResponse({"hata": "İstek çok büyük"}, status_code=413)
    g = _json(govde.decode("utf-8", "replace"), {})
    a = T.ayar_temizle(g.get("ayar") if isinstance(g.get("ayar"), dict) else {}, T.ayar_temizle(_json(r["ayar_json"], {}), varsayilan()))
    ad = " ".join(str(g.get("ad") or r["ad"]).split())[:60] or r["ad"]
    try:
        s = hesapla(_cizim(iid), a, ad)
    except T.TornaHatasi as e:
        return JSONResponse({"hata": str(e)}, status_code=400)
    if g.get("kaydet"):
        db.execute("UPDATE torna_is SET ad=?, ayar_json=?, ozet_json=?, guncelleme=datetime('now','localtime') WHERE id=?",
                   (ad, json.dumps(a, ensure_ascii=False), json.dumps(s["ozet"]), iid))
    if g.get("varsayilan"):
        db.execute("INSERT INTO kabin_ayar (anahtar, deger) VALUES ('torna', ?) ON CONFLICT(anahtar) DO UPDATE SET deger=excluded.deger",
                   (json.dumps({k: v for k, v in a.items() if k not in CIZIM_ALANLARI}, ensure_ascii=False),))
    return JSONResponse(s)


@router.get(TABAN + "/{iid}/nc")
async def is_nc(iid: int):
    """Kayıtlı ayarla NC dosyası."""
    r = _is(iid)
    if not r:
        return Response(status_code=404)
    try:
        s = hesapla(_cizim(iid), T.ayar_temizle(_json(r["ayar_json"], {}), varsayilan()), r["ad"])
    except T.TornaHatasi as e:
        return Response(str(e), status_code=400, media_type="text/plain; charset=utf-8")
    ad = re.sub(r"[^A-Za-z0-9_\-]+", "_", r["ad"].translate(str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU"))).strip("_")[:40] or f"torna_{iid}"
    return Response(s["nc"], media_type="text/plain; charset=us-ascii",
                    headers={"Content-Disposition": f'attachment; filename="{ad}.nc"', "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


@router.post(TABAN + "/{iid}/sil")
async def is_sil(iid: int):
    r = _is(iid)
    if r:
        db.execute("DELETE FROM torna_is WHERE id=?", (iid,))
        _cizimler.pop(iid, None)
    return _don(f"{r['ad']} silindi" if r else "")
