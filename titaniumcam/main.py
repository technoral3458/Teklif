"""TitaniumCam: online dolap tasarım ve sipariş sistemi (FastAPI)."""
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

import db
from auth import verify_session
from config import BASE_DIR


@asynccontextmanager
async def lifespan(app):
    db.init()
    yield


app = FastAPI(title="Online Sipariş Sistemi", lifespan=lifespan)

# Giriş gerektirmeyen yollar. /magaza ve /kabin kendi müşteri oturumunu ('csession') içeride denetler.
PUBLIC_PATHS = ("/login", "/logout", "/static", "/magaza", "/kabin", "/stand", "/koltuk",
                "/api/titanium", "/gizlilik", "/kosullar", "/dil")   # API: oturum değil Bearer anahtarı (routers/titanium_api.py)


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    if path == "/membrane" or path.startswith("/membrane/"):      # eski yönetim adresleri
        yeni = "/titaniumcam" + path[len("/membrane"):]
        if request.url.query:
            yeni += "?" + request.url.query
        return RedirectResponse(yeni, status_code=308)
    user = verify_session(request.cookies.get("session", ""))
    request.state.user = user
    is_public = path == "/" or any(path == p or path.startswith(p + "/") or path.startswith(p)
                                   for p in PUBLIC_PATHS)          # "/" = mağaza ana sayfası
    if not is_public and user is None:
        return RedirectResponse("/login", status_code=303)
    return await call_next(request)


os.makedirs(os.path.join(BASE_DIR, "static"), exist_ok=True)
app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")

from routers.auth_routes import router as auth_router  # noqa: E402
from routers.magaza import router as magaza_router  # noqa: E402
from routers.kabin import router as kabin_router  # noqa: E402
from routers.titanium_api import router as titanium_router  # noqa: E402
from routers.ayarlar import router as ayarlar_router  # noqa: E402
from routers.acil_lisans import router as acil_router  # noqa: E402
from routers.stand import router as stand_router  # noqa: E402
from routers.ekstra import router as ekstra_router  # noqa: E402
from routers.kesim import router as kesim_router  # noqa: E402
from routers.kartela import router as kartela_router  # noqa: E402
from routers.ebat import router as ebat_router  # noqa: E402
from routers.torna import router as torna_router  # noqa: E402

# Koltuk bölümü ek kütüphane (shapely) ister. Kurulu değilse site yine açılır; yalnız bu bölüm
# "kütüphane eksik" uyarısı gösterir (çözüm: venv/bin/pip install -r requirements.txt).
try:
    import routers.koltuk  # noqa: E402
    koltuk_router = routers.koltuk.router
    KOLTUK_HATA = ""
except ImportError as _e:
    import logging
    logging.getLogger("koltuk").error("Koltuk bölümü yüklenemedi: %s", _e)
    koltuk_router, KOLTUK_HATA = None, str(_e)

app.include_router(auth_router)
app.include_router(magaza_router)
app.include_router(kabin_router)
app.include_router(titanium_router)
app.include_router(ayarlar_router)
app.include_router(acil_router)
app.include_router(stand_router)
app.include_router(ekstra_router)
app.include_router(kesim_router)
app.include_router(kartela_router)
app.include_router(ebat_router)
app.include_router(torna_router)
if koltuk_router is not None:
    app.include_router(koltuk_router)
else:
    @app.get("/koltuk")
    @app.get("/koltuk/{yol:path}")
    async def koltuk_kapali(yol: str = ""):
        return RedirectResponse("/", status_code=303)

    @app.get("/titaniumcam/koltuk", response_class=HTMLResponse)
    @app.get("/titaniumcam/koltuk/{yol:path}", response_class=HTMLResponse)
    async def koltuk_eksik(yol: str = ""):
        return HTMLResponse(
            "<meta charset='utf-8'><body style='font-family:system-ui;max-width:640px;margin:60px auto;padding:0 16px'>"
            "<h2>Koltuk bölümü için bir kütüphane eksik</h2><p>Sunucuda şu komutu çalıştırın, sonra sayfayı yenileyin:</p>"
            "<pre style='background:#f1f5f9;padding:12px;border-radius:8px;white-space:pre-wrap'>cd /opt/titaniumcam/Teklif &amp;&amp; "
            "titaniumcam/venv/bin/pip install -r titaniumcam/requirements.txt &amp;&amp; systemctl restart titaniumcam</pre>"
            "<p><a href='/titaniumcam/admin'>← Yönetici</a></p></body>", status_code=503)


# Firma adı (Ayarlar → Firma) tüm şablonlarda {{ firma().ad }} olarak kullanılır
import routers.auth_routes  # noqa: E402,F401
import routers.magaza, routers.kabin, routers.titanium_api, routers.ayarlar, routers.acil_lisans, routers.stand, routers.kesim, routers.kartela, routers.ebat, routers.torna  # noqa: E402,F401
from routers.kabin import firma_bilgisi  # noqa: E402
import dil as dil_modul  # noqa: E402

for _m in (routers.auth_routes, routers.magaza, routers.kabin, routers.titanium_api, routers.ayarlar, routers.acil_lisans,
           routers.stand, routers.kesim, routers.kartela, routers.ebat, routers.torna) + ((routers.koltuk,) if koltuk_router is not None else ()):
    _m.templates.env.globals["firma"] = firma_bilgisi
    _m.templates.env.globals["dil"] = dil_modul.dil              # müşteri sitesi dili: "tr" | "en" (dil.py)
    _m.templates.env.globals["dil_surum"] = dil_modul.surum


@app.get("/dil/{kod}")
async def dil_sec(kod: str, next: str = "/"):
    """Dil seçimi: çerezi yazar, gelinen sayfaya döner."""
    r = RedirectResponse(dil_modul.guvenli_hedef(next), status_code=303)
    if kod in dil_modul.DILLER:
        r.set_cookie(dil_modul.CEREZ, kod, max_age=365 * 86400, samesite="lax", path="/")
    return r


# Ana sayfa = mağaza (müşteri vitrini). Yönetim: /login → /titaniumcam/kabin
from routers.magaza import magaza_home  # noqa: E402

app.add_api_route("/", magaza_home, methods=["GET"], response_class=HTMLResponse)
