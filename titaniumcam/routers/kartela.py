"""Renk kartelası: levha renkleri / desenleri (kod, ad, grup, yüzey, ton, desen görseli).

Yönetici kartelaya renk ekler ve müşteriye açık olanları işaretler; "Ölçüye kesim" sayfasında müşteri
levha türünü (motor malzemesi) ve kartelada açık olan bir rengi seçer. Renk motor tanımından bağımsızdır:
siparişteki ek parçaya `renk_kod` / `renk_ad` olarak yazılır ve TitaniumCam API'sinde `decor_code` / `decor_name` olur.

Görseller yöneticinin yüklediği dosyalardır (PNG / JPG, tür dosya içeriğinden anlaşılır; SVG kabul edilmez),
data/kartela altında rastgele adla durur.
"""
import os
import re
import secrets

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

import db
from config import BASE_DIR

router = APIRouter()
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))

DIZIN = os.path.join(BASE_DIR, "data", "kartela")
GORSEL_EN_COK = 4 * 1024 * 1024
GORSEL_AD = re.compile(r"^[0-9a-f]{32}\.(png|jpg)$")
DOKULAR = (("mat", "Düz renk"), ("ahsap", "Ahşap desen"), ("parlak", "Parlak"))
EN_COK = 600               # karteladaki renk sayısı


def _temiz(v, n):
    return " ".join(str(v or "").split())[:n]


def hepsi():
    return db.query("SELECT * FROM kartela ORDER BY grup, sira, ad, id")


def aktifler():
    """Müşteriye açık renkler."""
    return db.query("SELECT * FROM kartela WHERE aktif=1 ORDER BY grup, sira, ad, id")


def bul(kod):
    return db.one("SELECT * FROM kartela WHERE kod=? AND aktif=1", (str(kod or ""),)) if kod else None


async def _gorsel_kaydet(dosya):
    """Yüklenen desen görseli → (dosya adı, hata). Dosya seçilmediyse ('', '')."""
    if not getattr(dosya, "filename", ""):
        return "", ""
    veri = await dosya.read(GORSEL_EN_COK + 1)
    if len(veri) > GORSEL_EN_COK:
        return "", "Görsel en çok 4 MB olabilir"
    uz = "png" if veri.startswith(b"\x89PNG\r\n\x1a\n") else "jpg" if veri.startswith(b"\xff\xd8\xff") else ""
    if not uz:
        return "", "Görsel PNG ya da JPG olmalı"
    os.makedirs(DIZIN, exist_ok=True)
    ad = f"{secrets.token_hex(16)}.{uz}"
    with open(os.path.join(DIZIN, ad), "wb") as h:
        h.write(veri)
    return ad, ""


def _gorsel_sil(ad):
    if ad and GORSEL_AD.match(ad):
        try:
            os.remove(os.path.join(DIZIN, ad))
        except OSError:
            pass


def _alanlar(f):
    """Form → (alan sözlüğü, hata)."""
    kod, ad = _temiz(f.get("kod"), 40), _temiz(f.get("ad"), 80)
    if not kod or not ad:
        return None, "Kod ve ad gerekli"
    renk = str(f.get("renk") or "").strip()
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", renk):
        renk = "#e7e2d8"
    doku = f.get("doku") if f.get("doku") in dict(DOKULAR) else "mat"
    try:
        sira = max(0, min(9999, int(f.get("sira") or 0)))
    except ValueError:
        sira = 0
    return {"kod": kod, "ad": ad, "grup": _temiz(f.get("grup"), 40), "yuzey": _temiz(f.get("yuzey"), 40),
            "renk": renk.lower(), "doku": doku, "sira": sira, "aktif": 1 if f.get("aktif") == "1" else 0}, ""


def _don(mesaj="", hata=""):
    from urllib.parse import quote
    return RedirectResponse("/titaniumcam/kartela?" + (f"hata={quote(hata)}" if hata else f"mesaj={quote(mesaj)}"), status_code=303)


@router.get("/magaza/kartela/{ad}")
async def kartela_gorsel(ad: str):
    yol = os.path.join(DIZIN, ad)
    if not GORSEL_AD.match(ad) or not os.path.exists(yol):
        return Response(status_code=404)
    return FileResponse(yol, media_type="image/png" if ad.endswith(".png") else "image/jpeg",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "public, max-age=604800",
                                 "Content-Security-Policy": "default-src 'none'"})


@router.get("/titaniumcam/kartela", response_class=HTMLResponse)
async def y_kartela(request: Request, mesaj: str = "", hata: str = ""):
    renkler = hepsi()
    return templates.TemplateResponse(request, "kartela.html", {
        "request": request, "renkler": renkler, "gruplar": sorted({r["grup"] for r in renkler if r["grup"]}),
        "aktif_sayi": sum(1 for r in renkler if r["aktif"]), "DOKULAR": DOKULAR, "mesaj": mesaj[:200], "hata": hata[:200]})


@router.post("/titaniumcam/kartela/ekle")
async def y_kartela_ekle(request: Request):
    f = await request.form()
    a, hata = _alanlar(f)
    if hata:
        return _don(hata=hata)
    if db.one("SELECT id FROM kartela WHERE kod=?", (a["kod"],)):
        return _don(hata=f"{a['kod']} kodu kartelada zaten var")
    if (db.one("SELECT COUNT(*) n FROM kartela") or {}).get("n", 0) >= EN_COK:
        return _don(hata=f"Kartelada en çok {EN_COK} renk olabilir")
    gorsel, hata = await _gorsel_kaydet(f.get("gorsel"))
    if hata:
        return _don(hata=hata)
    db.execute("INSERT INTO kartela (kod, ad, grup, yuzey, renk, doku, gorsel, aktif, sira) VALUES (?,?,?,?,?,?,?,?,?)",
               (a["kod"], a["ad"], a["grup"], a["yuzey"], a["renk"], a["doku"], gorsel, a["aktif"], a["sira"]))
    return _don(f"{a['ad']} eklendi")


@router.post("/titaniumcam/kartela/{kid}")
async def y_kartela_kaydet(request: Request, kid: int):
    eski = db.one("SELECT * FROM kartela WHERE id=?", (kid,))
    if not eski:
        return _don(hata="Renk bulunamadı")
    f = await request.form()
    if f.get("islem") == "sil":
        db.execute("DELETE FROM kartela WHERE id=?", (kid,))
        _gorsel_sil(eski["gorsel"])
        return _don(f"{eski['ad']} silindi")
    a, hata = _alanlar(f)
    if hata:
        return _don(hata=hata)
    if db.one("SELECT id FROM kartela WHERE kod=? AND id<>?", (a["kod"], kid)):
        return _don(hata=f"{a['kod']} kodu başka bir renkte kullanılıyor")
    gorsel, hata = await _gorsel_kaydet(f.get("gorsel"))
    if hata:
        return _don(hata=hata)
    if f.get("gorsel_sil") == "1" and not gorsel:
        _gorsel_sil(eski["gorsel"])
        eski = {**eski, "gorsel": ""}
    elif gorsel:
        _gorsel_sil(eski["gorsel"])
    db.execute("UPDATE kartela SET kod=?, ad=?, grup=?, yuzey=?, renk=?, doku=?, gorsel=?, aktif=?, sira=? WHERE id=?",
               (a["kod"], a["ad"], a["grup"], a["yuzey"], a["renk"], a["doku"], gorsel or eski["gorsel"], a["aktif"], a["sira"], kid))
    return _don(f"{a['ad']} kaydedildi")


@router.post("/titaniumcam/kartela/toplu/aktif")
async def y_kartela_toplu(request: Request):
    """Seçili grubun (boş = hepsi) tüm renklerini aç / kapat."""
    f = await request.form()
    ac = 1 if f.get("aktif") == "1" else 0
    grup = _temiz(f.get("grup"), 40)
    if grup:
        db.execute("UPDATE kartela SET aktif=? WHERE grup=?", (ac, grup))
    else:
        db.execute("UPDATE kartela SET aktif=?", (ac,))
    return _don(("Açıldı" if ac else "Kapatıldı") + (f": {grup}" if grup else ": tüm renkler"))
