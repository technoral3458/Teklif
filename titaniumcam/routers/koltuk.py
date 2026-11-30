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
MUSTERI = "/koltuk"
MUSTERIYE_KAPALI = ("plaka_boy", "plaka_en", "takim", "kalinlik", "dikme_aralik", "kusak_gen")   # üretim ayarları
SAATLIK_SINIR = 6          # müşteri / misafir başına saatte en çok yeni proje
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
    projeler = db.query("SELECT * FROM koltuk_proje ORDER BY (durum='talep') DESC, id DESC")   # teklif istekleri üstte
    for r in projeler:
        r["p"] = json.loads(r["parametre_json"])
    return templates.TemplateResponse(request, "koltuk_liste.html", {
        "request": request, "projeler": projeler, "mesaj": mesaj, "ai_var": bool(ai_anahtari()),
        "talep": sum(r["durum"] == "talep" for r in projeler)})


@router.post(TABAN + "/yeni")
async def yeni(request: Request):
    pid, hata = await _olustur(request, "")
    return RedirectResponse(f"{TABAN}/{pid}" if pid else f"{TABAN}?mesaj={hata}", status_code=303)


async def _olustur(request, sahip, ai_izin=True):
    """Fotoğraf (isteğe bağlı) + boy (+ yükseklik) → proje. Fotoğraf ve anahtar varsa ölçüleri yapay zekâ tahmin eder.
    Döner: (proje id, hata mesajı)."""
    from routers.stand import ai_anahtari
    f = await request.form()
    try:
        boy = float(str(f.get("boy") or "").replace(",", "."))
        yuk = float(str(f.get("yukseklik") or "0").replace(",", ".") or 0)
    except ValueError:
        return 0, "Boyu milimetre olarak girin (ör. 3000)"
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
            return 0, "Fotoğraf PNG, JPG ya da WEBP olmalı (en çok 8 MB)"
        os.makedirs(FOTO_DIZIN, exist_ok=True)
        foto_ad = f"{secrets.token_hex(16)}.{uz}"
        with open(os.path.join(FOTO_DIZIN, foto_ad), "wb") as h:
            h.write(veri)
        anahtar = ai_anahtari() if ai_izin else ""
        if anahtar:
            try:
                tah, ai_not = await koltuk_ai.tahmin(veri, MEDYA[uz], boy, yuk, anahtar)
                ham.update(tah)
                ai_not = "Yapay zekâ tahmini: " + (ai_not or "ölçüler fotoğraftan tahmin edildi.")
            except Exception as e:          # noqa: BLE001 — tahmin olmadan da tasarım yapılır
                log.warning("koltuk tahmini başarısız: %s", type(e).__name__)
                ai_not = "Yapay zekâ şu an kullanılamadı; varsayılan ölçülerle başlandı."
        elif not sahip:
            ai_not = "Yapay zekâ anahtarı tanımlı değil; varsayılan ölçülerle başlandı (Yönetici → Stand tasarımı)."
        else:
            ai_not = "Varsayılan ölçülerle başlandı; kavisi ve ölçüleri ekranda düzeltin."
    try:
        p = K.parametre_dogrula(ham)
        K.iskelet(p)
    except K.KoltukHatasi:
        p = K.parametre_dogrula({"boy": boy})   # tahmin tutarsızsa varsayılan oranlar
        ai_not = (ai_not + " Tahmin edilen ölçüler tutarsızdı; varsayılanlar kullanıldı.").strip()
    ad = " ".join(str(f.get("ad") or "").split())[:80] or f"Koltuk {boy / 10:g} cm"
    pid = db.execute("INSERT INTO koltuk_proje (ad, parametre_json, foto, ai_not, sahip) VALUES (?,?,?,?,?)",
                     (ad, json.dumps(p), foto_ad, ai_not, sahip))
    return pid, ""


@router.get(TABAN + "/{pid}", response_class=HTMLResponse)
async def editor(request: Request, pid: int):
    r = _proje(pid)
    if not r:
        return RedirectResponse(TABAN, status_code=303)
    return templates.TemplateResponse(request, "koltuk_editor.html", {
        "request": request, "r": r, "ALANLAR": K.ALANLAR, "GRUPLAR": K.GRUPLAR, "taban": "base.html", "kok": TABAN,
        "musteri": False})


@router.post(TABAN + "/{pid}/hesapla")
async def hesapla(request: Request, pid: int):
    return await _hesapla(request, _proje(pid))


async def _hesapla(request, r, musteri=False):
    """Parametreleri doğrular, iskeleti hesaplar, kaydeder. Döner: model (plan, parçalar, plakalar).
    Müşteriye plaka yerleşimi (CNC verisi) gönderilmez; plaka / takım ayarı yöneticinindir."""
    pid = (r or {}).get("id")
    if not r:
        return JSONResponse({"error": "Proje bulunamadı"}, status_code=404)
    try:
        g = await request.json()
        gelen = {k: v for k, v in (g.get("p") or {}).items() if not (musteri and k in MUSTERIYE_KAPALI)}
        p = K.parametre_dogrula({**r["p"], **gelen})
        m = K.json_model(p)
        if musteri:
            m["plakalar"] = []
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


# ══════════════════════════════════════════════════════════════════════════
# Müşteri (mağaza): fotoğraf + boy → tasarım → teklif isteği. DXF yalnız yöneticide.
# ══════════════════════════════════════════════════════════════════════════
def _musteri_proje(request, pid):
    from routers.magaza import _owner
    sahip, _g, cust = _owner(request)
    r = _proje(pid)
    return (r if r and sahip and r.get("sahip") == sahip else None), cust


@router.get(MUSTERI, response_class=HTMLResponse)
async def m_liste(request: Request, mesaj: str = ""):
    from routers.magaza import _ctx, _owner
    sahip, _g, cust = _owner(request)
    projeler = db.query("SELECT * FROM koltuk_proje WHERE sahip=? ORDER BY id DESC LIMIT 12", (sahip,)) if sahip else []
    for r in projeler:
        r["p"] = json.loads(r["parametre_json"])
    return templates.TemplateResponse(request, "koltuk_musteri.html", _ctx(request, cust, projeler=projeler, mesaj=mesaj))


@router.post(MUSTERI + "/yeni")
async def m_yeni(request: Request):
    from routers.magaza import GUEST_COOKIE, _ensure_guest_token, current_customer
    from routers.stand import stand_ayar
    cust = current_customer(request)
    yeni_token = None
    if cust:
        sahip = cust["username"]
    else:
        sahip, yeni_token = _ensure_guest_token(request)
    n = db.one("SELECT COUNT(*) n FROM koltuk_proje WHERE sahip=? AND created_at > datetime('now','-1 hour')", (sahip,))
    if (n or {}).get("n", 0) >= SAATLIK_SINIR:
        return RedirectResponse(MUSTERI + "?mesaj=Çok sık tasarım başlattınız; biraz sonra tekrar deneyin.", status_code=303)
    gunluk = db.one("SELECT COUNT(*) n FROM koltuk_proje WHERE ai_not LIKE 'Yapay zekâ tahmini%' AND created_at > datetime('now','-1 day')")
    pid, hata = await _olustur(request, sahip, ai_izin=(gunluk or {}).get("n", 0) < stand_ayar()["gunluk"])
    resp = RedirectResponse(f"{MUSTERI}/{pid}" if pid else f"{MUSTERI}?mesaj={hata}", status_code=303)
    if yeni_token:
        resp.set_cookie(GUEST_COOKIE, yeni_token, httponly=True, samesite="lax", max_age=60 * 60 * 24 * 30)
    return resp


@router.get(MUSTERI + "/foto/{ad}")
async def m_foto(ad: str):
    return await foto(ad)


@router.get(MUSTERI + "/{pid}", response_class=HTMLResponse)
async def m_editor(request: Request, pid: int, mesaj: str = ""):
    from routers.magaza import _ctx
    r, cust = _musteri_proje(request, pid)
    if not r:
        return RedirectResponse(MUSTERI, status_code=303)
    gruplar = [(b, tuple(a for a in alanlar if a not in MUSTERIYE_KAPALI)) for b, alanlar in K.GRUPLAR]
    return templates.TemplateResponse(request, "koltuk_editor.html", _ctx(
        request, cust, r=r, ALANLAR=K.ALANLAR, GRUPLAR=[g for g in gruplar if g[1]], taban="magaza_base.html",
        kok=MUSTERI, musteri=True, mesaj=mesaj))


@router.post(MUSTERI + "/{pid}/hesapla")
async def m_hesapla(request: Request, pid: int):
    r, _c = _musteri_proje(request, pid)
    if r and r.get("durum") == "talep":
        return JSONResponse({"error": "Teklif istendi; proje artık değiştirilemez. Yeni bir tasarım başlatabilirsiniz."}, status_code=409)
    return await _hesapla(request, r, musteri=True)


@router.get(MUSTERI + "/{pid}/goster")
async def m_goster(request: Request, pid: int):
    """Teklif istenmiş (kilitli) projenin modeli: yalnız görüntüleme."""
    r, _c = _musteri_proje(request, pid)
    if not r:
        return JSONResponse({"error": "Proje bulunamadı"}, status_code=404)
    m = K.json_model(K.parametre_dogrula(r["p"]))
    m["plakalar"] = []
    return JSONResponse(m)


@router.post(MUSTERI + "/{pid}/talep")
async def m_talep(request: Request, pid: int):
    """Teklif isteği: giriş gerekir (firmanın dönebilmesi için). Proje yöneticinin listesine "talep" olarak düşer."""
    r, cust = _musteri_proje(request, pid)
    if not r:
        return RedirectResponse(MUSTERI, status_code=303)
    if not cust:
        return RedirectResponse(f"/magaza/giris?next={MUSTERI}/{pid}", status_code=303)
    f = await request.form()
    db.execute("UPDATE koltuk_proje SET durum='talep', musteri_not=?, talep_at=datetime('now','localtime') WHERE id=?",
               (" ".join(str(f.get("not") or "").split())[:600], pid))
    return RedirectResponse(f"{MUSTERI}/{pid}?mesaj=Teklif isteğiniz alındı. En kısa sürede size dönüş yapacağız.", status_code=303)


@router.post(MUSTERI + "/{pid}/sil")
async def m_sil(request: Request, pid: int):
    r, _c = _musteri_proje(request, pid)
    if r and r.get("durum") != "talep":
        await sil(pid)
    return RedirectResponse(MUSTERI, status_code=303)
