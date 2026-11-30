"""Koltuk iskeleti (yönetici): fotoğraf + boy → yapay zekâ ile ölçü tahmini → ekranda düzeltme →
18 mm plakadan CNC parçaları (DXF). Hesap koltuk.py'dedir; burada proje kaydı, fotoğraf ve indirme vardır.
"""
import json
import logging
import os
import re
import secrets

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

import db
import koltuk as K
import koltuk_ai
from config import BASE_DIR

router = APIRouter()
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))
log = logging.getLogger("koltuk")

TABAN = "/titaniumcam/koltuk"
FOTO_DIZIN = os.path.join(BASE_DIR, "data", "koltuk_foto")
FOTO_EN_COK = 8 * 1024 * 1024
FOTO_AD = re.compile(r"^[0-9a-f]{32}\.(png|jpg|webp)$")
MEDYA = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}


def _tur(veri):
    """Görsel türü içerikten (uzantıya güvenilmez)."""
    if veri.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if veri.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if veri[:4] == b"RIFF" and veri[8:12] == b"WEBP":
        return "webp"
    return ""


def _proje(pid):
    r = db.one("SELECT * FROM koltuk_proje WHERE id=?", (pid,))
    if r:
        r["p"] = json.loads(r["parametre_json"])
    return r


@router.get(TABAN, response_class=HTMLResponse)
async def liste(request: Request, mesaj: str = ""):
    from routers.stand import ai_anahtari
    projeler = db.query("SELECT * FROM koltuk_proje ORDER BY id DESC")
    for r in projeler:
        r["p"] = json.loads(r["parametre_json"])
    return templates.TemplateResponse(request, "koltuk_liste.html", {
        "request": request, "projeler": projeler, "mesaj": mesaj, "ai_var": bool(ai_anahtari())})


@router.post(TABAN + "/yeni")
async def yeni(request: Request):
    """Fotoğraf (isteğe bağlı) + boy (+ yükseklik) → proje. Fotoğraf ve anahtar varsa ölçüleri yapay zekâ tahmin eder."""
    from routers.stand import ai_anahtari
    f = await request.form()
    try:
        boy = float(str(f.get("boy") or "").replace(",", "."))
        yuk = float(str(f.get("yukseklik") or "0").replace(",", ".") or 0)
    except ValueError:
        return RedirectResponse(TABAN + "?mesaj=Boyu milimetre olarak girin (ör. 3000)", status_code=303)
    if boy < 100:                         # metre ya da santimetre yazıldıysa
        boy *= 1000
    elif boy < 1000:
        boy *= 10
    if 0 < yuk < 10:
        yuk *= 1000
    elif 10 <= yuk < 200:
        yuk *= 10
    ham = {"boy": boy}
    if yuk:
        ham["sirt_yuk"] = yuk
    foto_ad, ai_not = "", ""
    dosya = f.get("foto")
    if getattr(dosya, "filename", ""):
        veri = await dosya.read(FOTO_EN_COK + 1)
        uz = _tur(veri)
        if len(veri) > FOTO_EN_COK or not uz:
            return RedirectResponse(TABAN + "?mesaj=Fotoğraf PNG, JPG ya da WEBP olmalı (en çok 8 MB)", status_code=303)
        os.makedirs(FOTO_DIZIN, exist_ok=True)
        foto_ad = f"{secrets.token_hex(16)}.{uz}"
        with open(os.path.join(FOTO_DIZIN, foto_ad), "wb") as h:
            h.write(veri)
        anahtar = ai_anahtari()
        if anahtar:
            try:
                tah, ai_not = await koltuk_ai.tahmin(veri, MEDYA[uz], boy, yuk, anahtar)
                ham.update(tah)
                ai_not = "Yapay zekâ tahmini: " + (ai_not or "ölçüler fotoğraftan tahmin edildi.")
            except Exception as e:          # noqa: BLE001 — tahmin olmadan da tasarım yapılır
                log.warning("koltuk tahmini başarısız: %s", type(e).__name__)
                ai_not = "Yapay zekâ şu an kullanılamadı; varsayılan ölçülerle başlandı."
        else:
            ai_not = "Yapay zekâ anahtarı tanımlı değil; varsayılan ölçülerle başlandı (Yönetici → Stand tasarımı)."
    try:
        p = K.parametre_dogrula(ham)
        K.iskelet(p)
    except K.KoltukHatasi:
        p = K.parametre_dogrula({"boy": boy})   # tahmin tutarsızsa varsayılan oranlar
        ai_not = (ai_not + " Tahmin edilen ölçüler tutarsızdı; varsayılanlar kullanıldı.").strip()
    ad = " ".join(str(f.get("ad") or "").split())[:80] or f"Koltuk {boy / 10:g} cm"
    pid = db.execute("INSERT INTO koltuk_proje (ad, parametre_json, foto, ai_not) VALUES (?,?,?,?)",
                     (ad, json.dumps(p), foto_ad, ai_not))
    return RedirectResponse(f"{TABAN}/{pid}", status_code=303)


@router.get(TABAN + "/{pid}", response_class=HTMLResponse)
async def editor(request: Request, pid: int):
    r = _proje(pid)
    if not r:
        return RedirectResponse(TABAN, status_code=303)
    return templates.TemplateResponse(request, "koltuk_editor.html", {
        "request": request, "r": r, "ALANLAR": K.ALANLAR, "GRUPLAR": K.GRUPLAR})


@router.post(TABAN + "/{pid}/hesapla")
async def hesapla(request: Request, pid: int):
    """Parametreleri doğrular, iskeleti hesaplar, kaydeder. Döner: model (plan, parçalar, plakalar)."""
    r = _proje(pid)
    if not r:
        return JSONResponse({"error": "Proje bulunamadı"}, status_code=404)
    try:
        g = await request.json()
        p = K.parametre_dogrula({**r["p"], **(g.get("p") or {})})
        m = K.json_model(p)
    except K.KoltukHatasi as e:
        return JSONResponse({"error": str(e)}, status_code=422)
    except Exception:                       # noqa: BLE001 — geometri uç durumu: kullanıcıya anlaşılır mesaj
        log.exception("koltuk hesap hatası")
        return JSONResponse({"error": "Bu ölçülerle iskelet kurulamadı; oku ya da derinliği değiştirin"}, status_code=422)
    ad = " ".join(str(g.get("ad") or r["ad"]).split())[:80] or r["ad"]
    db.execute("UPDATE koltuk_proje SET parametre_json=?, ad=?, updated_at=datetime('now') WHERE id=?",
               (json.dumps(p), ad, pid))
    return JSONResponse(m)


@router.get(TABAN + "/{pid}/dxf.zip")
async def indir(pid: int):
    r = _proje(pid)
    if not r:
        return Response(status_code=404)
    try:
        veri, _isk, _pl = K.paket(K.parametre_dogrula(r["p"]), r["ad"])
    except K.KoltukHatasi as e:
        return Response(str(e), status_code=422, media_type="text/plain; charset=utf-8")
    ad = re.sub(r"[^a-z0-9]+", "_", K._ascii(r["ad"]).lower()).strip("_") or "koltuk"
    return Response(veri, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{ad}_iskelet.zip"'})


@router.get(TABAN + "/foto/{ad}")
async def foto(ad: str):
    yol = os.path.join(FOTO_DIZIN, ad)
    if not FOTO_AD.match(ad) or not os.path.exists(yol):
        return Response(status_code=404)
    return FileResponse(yol, media_type=MEDYA[ad.rsplit(".", 1)[1]],
                        headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'"})


@router.post(TABAN + "/{pid}/kopyala")
async def kopyala(pid: int):
    r = _proje(pid)
    if not r:
        return RedirectResponse(TABAN, status_code=303)
    yid = db.execute("INSERT INTO koltuk_proje (ad, parametre_json, foto, ai_not) VALUES (?,?,?,?)",
                     ((r["ad"] + " (kopya)")[:80], r["parametre_json"], r["foto"], ""))
    return RedirectResponse(f"{TABAN}/{yid}", status_code=303)


@router.post(TABAN + "/{pid}/sil")
async def sil(pid: int):
    r = _proje(pid)
    if r:
        db.execute("DELETE FROM koltuk_proje WHERE id=?", (pid,))
        if r["foto"] and not db.one("SELECT 1 FROM koltuk_proje WHERE foto=?", (r["foto"],)):
            try:
                os.remove(os.path.join(FOTO_DIZIN, r["foto"]))
            except OSError:
                pass
    return RedirectResponse(TABAN + "?mesaj=Silindi", status_code=303)
