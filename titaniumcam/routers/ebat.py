"""Online ebatlama (kesim listesi): müşteri parça listesini girer → yönetici onaylar → TitaniumCam Ebatlama havuzu çeker.

Müşteri  : /magaza/ebat            (giriş gerekir; müşteri yalnız kendi siparişini görür)
Yönetici : /titaniumcam/ebat       (onay, düzeltme, iptal, havuza geri alma, Excel) · /titaniumcam/ebat/tanim (malzeme / bant)
API      : /api/titanium/v1/cutting-orders (+ /{id}/claim, /{id}/status) — kesim izni olan anahtar

Optimizasyon, levha yerleşimi ve makine dosyası burada YAPILMAZ; TitaniumCam'de kalır. Web siparişi toplar, denetler
(ebat.py — TitaniumCam'in kendi denetimiyle aynı kurallar) ve onaylatır.
"""
import json
import os
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

import db
import ebat as EB
from config import BASE_DIR
from routers import titanium_api as TA

router = APIRouter()
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))

GOVDE_EN_COK = 1024 * 1024
HAVUZ_EN_COK = 200
DURUM_AD = {"taslak": "Taslak", "bekliyor": "Onay bekliyor", "onayli": "Onaylandı", "iptal": "İptal"}
API_DURUM = ("nested", "in_production", "done", "released", "rejected")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


# ── tanımlar ────────────────────────────────────────────────────────────
def malzemeler(yalniz_acik=False):
    return db.query("SELECT * FROM cutting_materials" + (" WHERE acik=1" if yalniz_acik else "") + " ORDER BY sira, ad, kalinlik, id")


def bantlar(yalniz_acik=False):
    return db.query("SELECT * FROM cutting_edge_bands" + (" WHERE acik=1" if yalniz_acik else "") + " ORDER BY sira, id")


def paylar():
    from routers.kabin import _ayar
    a = _ayar("ebat", {}) or {}
    try:
        return max(0.0, float(a.get("bas", 15))), max(0.0, float(a.get("son", 15)))
    except (TypeError, ValueError):
        return 15.0, 15.0


def _tanim_json(yalniz_acik):
    return {"malzemeler": [{"ad": m["ad"], "kalinlik": EB.bicim(m["kalinlik"]), "boy": EB.bicim(m["levha_boy"]),
                            "en": EB.bicim(m["levha_en"]), "suyuna": bool(m["suyuna"])} for m in malzemeler(yalniz_acik)],
            "bantlar": [{"kod": b["kod"], "aciklama": b["aciklama"]} for b in bantlar(yalniz_acik)]}


# ── sipariş okuma / yazma ───────────────────────────────────────────────
def satirlar(oid):
    out = []
    for l in db.query("SELECT * FROM cutting_order_lines WHERE order_id=? ORDER BY line_no", (oid,)):
        out.append({"name": l["name"], "material": l["material"], "thickness_mm": l["thickness_mm"],
                    "length_mm": l["length_mm"], "width_mm": l["width_mm"], "qty": l["qty"],
                    "edges": [l[k] or "" for k in EB.KENARLAR],
                    "grain_locked": None if l["grain_locked"] is None else bool(l["grain_locked"]), "note": l["note"]})
    return out


def _ham(o):
    """Düzenleyiciye giden satırlar: taslakta saklanan ham liste, değilse veritabanındaki satırlar."""
    if o["status"] == "taslak" and o["taslak_json"]:
        try:
            return json.loads(o["taslak_json"])
        except ValueError:
            return []
    return [{**s, "thickness_mm": EB.bicim(s["thickness_mm"]) if s["thickness_mm"] else None,
             "length_mm": EB.bicim(s["length_mm"]), "width_mm": EB.bicim(s["width_mm"])} for s in satirlar(o["id"])]


def _satir_yaz(oid, liste):
    db.execute("DELETE FROM cutting_order_lines WHERE order_id=?", (oid,))
    for i, s in enumerate(liste, 1):
        db.execute("INSERT INTO cutting_order_lines (order_id, line_no, name, material, thickness_mm, length_mm, width_mm, qty, "
                   "edge_length_1, edge_length_2, edge_width_1, edge_width_2, grain_locked, note) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (oid, i, s["name"], s["material"], s["thickness_mm"], s["length_mm"], s["width_mm"], s["qty"], *s["edges"],
                    None if s["grain_locked"] is None else int(s["grain_locked"]), s["note"]))


def _ust(v, acik):
    """İstek gövdesindeki üst alanlar → (alanlar, hata). Varsayılan malzeme + kalınlık listeden olmalı."""
    mal, kal = EB.temiz(v.get("material"), 80), EB.sayi(v.get("thickness_mm"))
    m = EB.malzeme_bul(malzemeler(acik), mal, kal) if mal and kal else None
    return {"project": EB.temiz(v.get("project"), 120), "note": EB.temiz(v.get("note"), 120),
            "material": m["ad"] if m else "", "thickness_mm": float(m["kalinlik"]) if m else None}, \
        ("" if m else "Varsayılan malzemeyi ve kalınlığı listeden seçin")


def _denetle(v, acik):
    ust, ust_hata = _ust(v, acik)
    d = EB.denetle(v.get("lines"), ust["material"], ust["thickness_mm"], malzemeler(acik), bantlar(acik))
    if ust_hata:
        d["hata"].insert(0, ust_hata)
        d["bozuk"] = True
    bas, son = paylar()
    return ust, d, EB.ozet(d["satirlar"], bas, son)


def _cevap(ust, d, oz, **ek):
    return {"sorunlar": d["sorunlar"], "hata": d["hata"], "bozuk": d["bozuk"], "uyarili": d["uyarili"], "ozet": oz, **ek}


async def _govde(request):
    """JSON gövdesi (en çok 1 MB) → sözlük ya da None."""
    try:
        if int(request.headers.get("content-length") or 0) > GOVDE_EN_COK:
            return None
    except ValueError:
        return None
    ham = await request.body()
    if len(ham) > GOVDE_EN_COK:
        return None
    try:
        v = json.loads(ham or b"{}")
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


def siparis_denetimi(o):
    """Kayıtlı siparişin bugünkü listelerle denetimi: (denetim, özet)."""
    acik = False
    d = EB.denetle(_ham(o), o["material"], o["thickness_mm"], malzemeler(acik), bantlar(acik))
    if not EB.malzeme_bul(malzemeler(acik), o["material"], o["thickness_mm"]):
        d["hata"].insert(0, "Varsayılan malzeme listede yok")
        d["bozuk"] = True
    return d, EB.ozet(d["satirlar"], *paylar())


def _durum_yazi(o):
    if o["status"] == "onayli" and o["claimed_by"]:
        return f"Atölyeye alındı · {o['claimed_by']} · {(o['claimed_at'] or '')[:16]}"
    if o["status"] == "onayli":
        return "Onaylandı · havuzda"
    if o["status"] == "iptal" and o["production_status"] == "rejected":
        return "Atölye reddetti" + (f": {o['red_notu']}" if o["red_notu"] else "")
    return DURUM_AD.get(o["status"], o["status"])


def _musteri_durum(o):
    if o["status"] == "onayli" and o["claimed_by"]:
        return "Atölyeye alındı"
    return DURUM_AD.get(o["status"], o["status"])


# ═══════════════════════════════════════════════════════════════════════
# Müşteri
# ═══════════════════════════════════════════════════════════════════════
def _musteri(request):
    from routers.magaza import current_customer
    return current_customer(request)


def _giris():
    return RedirectResponse("/magaza/giris?next=/magaza/ebat", status_code=303)


def _benim(cust, oid):
    return db.one("SELECT * FROM cutting_orders WHERE id=? AND musteri=?", (oid, cust["username"]))


@router.get("/magaza/ebat", response_class=HTMLResponse)
async def m_liste(request: Request):
    from routers.magaza import _ctx
    cust = _musteri(request)
    if not cust:
        return _giris()
    rows = db.query("SELECT o.*, (SELECT COUNT(*) FROM cutting_order_lines l WHERE l.order_id=o.id) satir, "
                    "(SELECT COALESCE(SUM(qty),0) FROM cutting_order_lines l WHERE l.order_id=o.id) parca "
                    "FROM cutting_orders o WHERE musteri=? ORDER BY id DESC", (cust["username"],))
    for o in rows:
        o["durum"] = _musteri_durum(o)
        if o["status"] == "taslak":
            o["satir"] = len(_ham(o))
    return templates.TemplateResponse(request, "ebat_liste.html", _ctx(request, cust, siparisler=rows, acik=bool(malzemeler(True)),
                                                                      mesaj=request.query_params.get("mesaj", "")[:200]))


@router.get("/magaza/ebat/sablon.xlsx")
async def m_sablon(request: Request):
    if not _musteri(request):
        return _giris()
    return Response(EB.excel_yaz([]), media_type=XLSX, headers={"Content-Disposition": 'attachment; filename="kesim-listesi-sablon.xlsx"'})


@router.get("/magaza/ebat/yeni", response_class=HTMLResponse)
@router.get("/magaza/ebat/{oid:int}", response_class=HTMLResponse)
async def m_form(request: Request, oid: int = 0):
    from routers.magaza import _ctx
    cust = _musteri(request)
    if not cust:
        return _giris()
    o = _benim(cust, oid) if oid else {"id": 0, "status": "taslak", "project": "", "note": "", "material": "", "thickness_mm": None,
                                       "taslak_json": "", "order_no": "", "claimed_by": "", "claimed_at": "", "production_status": "", "red_notu": ""}
    if not o:
        return RedirectResponse("/magaza/ebat", status_code=303)
    duzenlenir = o["status"] == "taslak"
    bas, son = paylar()
    return templates.TemplateResponse(request, "ebat_form.html", _ctx(
        request, cust, o=o, duzenlenir=duzenlenir, durum=_musteri_durum(o), taban="magaza_base.html", yonetici=False,
        veri={"id": o["id"], "project": o["project"], "note": o["note"], "material": o["material"],
              "thickness_mm": EB.bicim(o["thickness_mm"]) if o["thickness_mm"] else None, "lines": _ham(o),
              "tanim": _tanim_json(True), "duzenlenir": duzenlenir, "bas": bas, "son": son, "satir_en_cok": EB.SATIR_EN_COK,
              "yol": {"denetle": "/magaza/ebat/denetle", "kaydet": "/magaza/ebat/kaydet", "gonder": "/magaza/ebat/gonder",
                      "excel": "/magaza/ebat/excel", "liste": "/magaza/ebat"}}))


@router.post("/magaza/ebat/denetle")
async def m_denetle(request: Request):
    if not _musteri(request):
        return JSONResponse({"hata": "Giriş yapın"}, status_code=401)
    v = await _govde(request)
    if v is None:
        return JSONResponse({"hata": "Geçersiz istek"}, status_code=400)
    return _cevap(*_denetle(v, True))


@router.post("/magaza/ebat/excel")
async def m_excel(request: Request):
    """Yüklenen Excel → ham satırlar (tabloya eklenir; denetim formdaki gibi yapılır)."""
    if not (_musteri(request) or request.state.user):
        return JSONResponse({"hata": "Giriş yapın"}, status_code=401)
    f = await request.form()
    dosya = f.get("dosya")
    if not getattr(dosya, "filename", ""):
        return JSONResponse({"hata": "Dosya seçin"}, status_code=400)
    veri = await dosya.read(EB.EXCEL_EN_COK + 1)
    ham, hata = EB.excel_oku(veri)
    if hata:
        return JSONResponse({"hata": hata}, status_code=400)
    for h in ham:                                             # hücre değerleri JSON'a güvenle girsin
        for k, x in list(h.items()):
            if k == "edges":
                h[k] = [("" if e is None else (e if isinstance(e, (int, float)) and not isinstance(e, bool) else str(e))) for e in x]
            elif not (x is None or isinstance(x, (bool, int, float))):
                h[k] = str(x)
        for i, e in enumerate(h["edges"]):                    # sayı hücresi: 0.8 → "0.8", 1.0 → "1"
            if isinstance(e, (int, float)):
                h["edges"][i] = str(EB.bicim(e))
    return {"lines": ham}


def _taslak_kaydet(cust, v):
    """Taslağı yazar (hatalı satır da saklanır). Döner: (sipariş no, hata)."""
    oid = int(v.get("id") or 0)
    ust, _h = _ust(v, True)
    lines = v.get("lines") if isinstance(v.get("lines"), list) else []
    if len(lines) > EB.SATIR_EN_COK:
        return 0, f"Bir siparişte en çok {EB.SATIR_EN_COK} satır olabilir"
    ham = json.dumps(lines, ensure_ascii=False)
    if oid:
        o = _benim(cust, oid)
        if not o or o["status"] != "taslak":
            return 0, "Bu sipariş artık değiştirilemez"
        db.execute("UPDATE cutting_orders SET project=?, note=?, material=?, thickness_mm=?, taslak_json=?, "
                   "updated_at=datetime('now','localtime') WHERE id=?",
                   (ust["project"], ust["note"], ust["material"], ust["thickness_mm"], ham, oid))
        return oid, ""
    oid = db.execute("INSERT INTO cutting_orders (musteri, customer, project, note, material, thickness_mm, taslak_json) VALUES (?,?,?,?,?,?,?)",
                     (cust["username"], EB.temiz(cust.get("full_name") or cust["username"], 120), ust["project"], ust["note"],
                      ust["material"], ust["thickness_mm"], ham))
    db.execute("UPDATE cutting_orders SET order_no=? WHERE id=?", (f"EB{100000 + oid}", oid))
    return oid, ""


@router.post("/magaza/ebat/kaydet")
async def m_kaydet(request: Request):
    cust = _musteri(request)
    if not cust:
        return JSONResponse({"hata": "Giriş yapın"}, status_code=401)
    v = await _govde(request)
    if v is None:
        return JSONResponse({"hata": "Geçersiz istek"}, status_code=400)
    oid, hata = _taslak_kaydet(cust, v)
    if hata:
        return JSONResponse({"hata": hata}, status_code=400)
    return {"ok": True, "id": oid}


@router.post("/magaza/ebat/gonder")
async def m_gonder(request: Request):
    """Taslağı denetler; bozuk satır yoksa satırları yazar ve siparişi onaya gönderir."""
    cust = _musteri(request)
    if not cust:
        return JSONResponse({"hata": "Giriş yapın"}, status_code=401)
    v = await _govde(request)
    if v is None:
        return JSONResponse({"hata": "Geçersiz istek"}, status_code=400)
    ust, d, oz = _denetle(v, True)
    if d["bozuk"]:
        return JSONResponse(_cevap(ust, d, oz, hata_metni="Hatalı satırlar düzeltilmeden sipariş gönderilemez"), status_code=400)
    oid, hata = _taslak_kaydet(cust, v)
    if hata:
        return JSONResponse({"hata_metni": hata}, status_code=400)
    _satir_yaz(oid, d["satirlar"])
    db.execute("UPDATE cutting_orders SET status='bekliyor', taslak_json='', updated_at=datetime('now','localtime') WHERE id=?", (oid,))
    return {"ok": True, "id": oid, "url": "/magaza/ebat"}


@router.post("/magaza/ebat/{oid:int}/sil")
async def m_sil(request: Request, oid: int):
    cust = _musteri(request)
    if not cust:
        return _giris()
    o = _benim(cust, oid)
    if o and o["status"] == "taslak":
        db.execute("DELETE FROM cutting_order_lines WHERE order_id=?", (oid,))
        db.execute("DELETE FROM cutting_orders WHERE id=?", (oid,))
    return RedirectResponse("/magaza/ebat", status_code=303)


# ── "Ölçüye kesim" projeleri: sipariş verilince kesim siparişi olur (TitaniumCam'de Ebatlama havuzuna düşer) ──
def _esle_malzeme(e, liste):
    """Ek parçanın malzemesi → ebatlama listesindeki ad: önce kartela renginin adı, sonra malzeme adı / kodu
    (aynı kalınlıkta). Bulunamazsa ad olduğu gibi kalır; yönetici onay ekranında "Listede yok" görür ve düzeltir."""
    adaylar = [e.get("renk_ad"), e.get("malzeme_saf") or e.get("malzeme_ad"), e.get("malzeme")]
    for ad in adaylar:
        m = EB.malzeme_bul(liste, ad, e.get("kalinlik")) if ad else None
        if m:
            return m["ad"]
    return EB.temiz(next((a for a in adaylar if a), ""), 80)


def _esle_bant(kod, liste):
    """Ek parçanın bant seçimi → ebatlama bant kodu (kod ya da açıklama eşleşirse). Eşleşmezse olduğu gibi kalır."""
    ham = str(kod or "").strip()
    for b in liste:
        if ham.casefold() in (b["kod"].casefold(), (b["aciklama"] or "").casefold()):
            return b["kod"]
    k, h = EB.bant_kodu(ham)
    return k if k and not h else ham[:30]


def ekstradan_siparis(cust, ekstralar):
    """Sepetteki ölçüye kesim projelerini (proje adı olan ek parçalar) kesim siparişine çevirir: proje başına bir sipariş,
    durum "onay bekliyor". Kenarlar: sol / sağ → Boy 1 / Boy 2, üst / alt → En 1 / En 2. Döner: sipariş numaraları."""
    mal, bnt = malzemeler(), bantlar()
    projeler = {}
    for e in ekstralar:
        if e.get("proje"):
            projeler.setdefault(e["proje"], []).append(e)
    out = []
    for proje, satir in projeler.items():
        liste = []
        for e in satir:
            kod = _esle_bant(e.get("bant_kod"), bnt) if any(e["bant"].values()) else ""
            liste.append({"name": EB.temiz(e["ad"], 60), "material": _esle_malzeme(e, mal), "thickness_mm": float(e["kalinlik"] or 0) or None,
                          "length_mm": float(e["boy"]), "width_mm": float(e["en"]), "qty": int(e["adet"]),
                          "edges": [kod if e["bant"].get(k) else "" for k in ("sol", "sag", "ust", "alt")], "grain_locked": None,
                          "note": EB.temiz(" · ".join(x for x in (f"{e['mentese']} menteşe" if e.get("mentese") else "", e.get("aciklama") or "") if x), 120)})
        oid = db.execute("INSERT INTO cutting_orders (musteri, customer, project, material, thickness_mm, status) VALUES (?,?,?,?,?,'bekliyor')",
                         (cust["username"], EB.temiz(cust.get("full_name") or cust["username"], 120), EB.temiz(proje, 120),
                          liste[0]["material"], liste[0]["thickness_mm"]))
        no = f"EB{100000 + oid}"
        db.execute("UPDATE cutting_orders SET order_no=? WHERE id=?", (no, oid))
        _satir_yaz(oid, liste)
        db.execute("DELETE FROM ekstra_parca WHERE musteri=? AND order_id=0 AND proje=?", (cust["username"], proje))
        _log(oid, "", "olcuye-kesim", "sepetteki projeden")
        out.append(no)
    return out


# ═══════════════════════════════════════════════════════════════════════
# Yönetici
# ═══════════════════════════════════════════════════════════════════════
def _y_don(oid=0, mesaj="", hata=""):
    return RedirectResponse(f"/titaniumcam/ebat{'/' + str(oid) if oid else ''}?" + (f"hata={quote(hata)}" if hata else f"mesaj={quote(mesaj)}"),
                            status_code=303)


@router.get("/titaniumcam/ebat", response_class=HTMLResponse)
async def y_liste(request: Request, durum: str = "bekliyor", mesaj: str = "", hata: str = ""):
    kosul = {"bekliyor": "status='bekliyor'", "havuz": "status='onayli' AND claimed_by=''", "alindi": "status='onayli' AND claimed_by<>''",
             "iptal": "status='iptal'", "hepsi": "status<>'taslak'"}.get(durum, "status='bekliyor'")
    rows = db.query(f"SELECT * FROM cutting_orders WHERE {kosul} ORDER BY id DESC LIMIT 300")
    for o in rows:
        d, oz = siparis_denetimi(o)
        o.update(ozet=oz, bozuk=d["bozuk"], uyarili=d["uyarili"], durum=_durum_yazi(o))
    sayi = {r["k"]: r["n"] for r in db.query(
        "SELECT CASE WHEN status='onayli' AND claimed_by<>'' THEN 'alindi' WHEN status='onayli' THEN 'havuz' ELSE status END k, COUNT(*) n "
        "FROM cutting_orders GROUP BY k")}
    return templates.TemplateResponse(request, "ebat_y_liste.html", {
        "request": request, "siparisler": rows, "durum": durum, "sayi": sayi, "mesaj": mesaj[:200], "hata": hata[:200],
        "tanim_var": bool(malzemeler())})


@router.get("/titaniumcam/ebat/tanim", response_class=HTMLResponse)
async def y_tanim(request: Request, mesaj: str = "", hata: str = ""):
    bas, son = paylar()
    return templates.TemplateResponse(request, "ebat_y_tanim.html", {
        "request": request, "malzemeler": malzemeler(), "bantlar": bantlar(), "bas": bas, "son": son, "mesaj": mesaj[:200], "hata": hata[:300]})


@router.post("/titaniumcam/ebat/tanim")
async def y_tanim_kaydet(request: Request):
    """Malzeme, bant ve pay listelerini bütünüyle yazar. Kurallar TitaniumCam'in ad / kod kurallarıdır."""
    from routers.kabin import _ayar_yaz
    f = await request.form()
    hatalar, mal, bnt = [], [], []
    al = lambda k: f.getlist(k)  # noqa: E731
    for i, ad in enumerate(al("m_ad")):
        ad = " ".join(str(ad).split())
        if not ad:
            continue
        kal, boy, en = EB.sayi(al("m_kal")[i]), EB.sayi(al("m_boy")[i]), EB.sayi(al("m_en")[i])
        if not EB.ad_gecerli(ad):
            hatalar.append(f"Malzeme adı geçersiz: {ad} — ( ) {{ }} % ; ve baştaki = + @ kullanılamaz")
        elif kal is None or not (0 < kal <= EB.KALINLIK_EN_COK):
            hatalar.append(f"{ad}: kalınlık 0–200 mm olmalı")
        elif boy is None or en is None or not (0 < boy <= 10000 and 0 < en <= 10000):
            hatalar.append(f"{ad}: levha boy ve en 0–10000 mm olmalı")
        elif any(x["ad"].casefold() == ad.casefold() and abs(x["kalinlik"] - kal) <= EB.KAL_TOL for x in mal):
            hatalar.append(f"{ad} {kal:g} listede iki kez var")
        else:
            mal.append({"ad": ad, "kalinlik": kal, "boy": boy, "en": en, "suyuna": 1 if al("m_suyuna")[i] == "1" else 0,
                        "acik": 1 if al("m_acik")[i] == "1" else 0})
    for i, kod in enumerate(al("b_kod")):
        if not str(kod).strip():
            continue
        k, h = EB.bant_kodu_tanim(kod)
        if h or not k:
            hatalar.append(f"Bant kodu geçersiz: {kod} — {h or 'boş'}")
        elif any(x["kod"] == k for x in bnt):
            hatalar.append(f"Bant kodu iki kez var: {k}")
        else:
            bnt.append({"kod": k, "aciklama": EB.temiz(al("b_aciklama")[i], 60), "kalinlik": EB.sayi(al("b_kal")[i]) or 0,
                        "renk": EB.temiz(al("b_renk")[i], 30), "fiyat": max(0.0, EB.sayi(al("b_fiyat")[i]) or 0),
                        "acik": 1 if al("b_acik")[i] == "1" else 0})
    if hatalar:
        return RedirectResponse("/titaniumcam/ebat/tanim?hata=" + quote(" · ".join(hatalar)[:280]), status_code=303)
    db.execute("DELETE FROM cutting_materials")
    for i, m in enumerate(mal):
        db.execute("INSERT INTO cutting_materials (ad, kalinlik, levha_boy, levha_en, suyuna, acik, sira) VALUES (?,?,?,?,?,?,?)",
                   (m["ad"], m["kalinlik"], m["boy"], m["en"], m["suyuna"], m["acik"], i))
    db.execute("DELETE FROM cutting_edge_bands")
    for i, b in enumerate(bnt):
        db.execute("INSERT INTO cutting_edge_bands (kod, aciklama, kalinlik, renk, fiyat, acik, sira) VALUES (?,?,?,?,?,?,?)",
                   (b["kod"], b["aciklama"], b["kalinlik"], b["renk"], b["fiyat"], b["acik"], i))
    bas, son = EB.sayi(f.get("bas")), EB.sayi(f.get("son"))
    _ayar_yaz("ebat", {"bas": bas if bas is not None and 0 <= bas <= 200 else 15, "son": son if son is not None and 0 <= son <= 200 else 15})
    return RedirectResponse("/titaniumcam/ebat/tanim?mesaj=Kaydedildi", status_code=303)


@router.get("/titaniumcam/ebat/{oid:int}", response_class=HTMLResponse)
async def y_siparis(request: Request, oid: int, mesaj: str = "", hata: str = ""):
    o = db.one("SELECT * FROM cutting_orders WHERE id=? AND status<>'taslak'", (oid,))
    if not o:
        return _y_don(hata="Sipariş bulunamadı")
    d, oz = siparis_denetimi(o)
    bas, son = paylar()
    gruplar = sorted({(s["material"], EB.bicim(s["thickness_mm"])) for s in satirlar(oid)})
    return templates.TemplateResponse(request, "ebat_form.html", {
        "request": request, "o": o, "duzenlenir": o["status"] != "iptal", "durum": _durum_yazi(o), "taban": "base.html", "yonetici": True,
        "bozuk": d["bozuk"], "gruplar": gruplar, "mesaj": mesaj[:200], "hata": hata[:200],
        "gunluk": db.query("SELECT * FROM cutting_order_log WHERE order_id=? ORDER BY id DESC LIMIT 30", (oid,)),
        "veri": {"id": o["id"], "project": o["project"], "note": o["note"], "material": o["material"],
                 "thickness_mm": EB.bicim(o["thickness_mm"]) if o["thickness_mm"] else None, "lines": _ham(o),
                 "tanim": _tanim_json(False), "duzenlenir": o["status"] != "iptal", "bas": bas, "son": son, "satir_en_cok": EB.SATIR_EN_COK,
                 "alinmis": bool(o["claimed_by"]), "onayli": o["status"] == "onayli",
                 "yol": {"denetle": "/titaniumcam/ebat/denetle", "kaydet": f"/titaniumcam/ebat/{oid}/kaydet", "gonder": "",
                         "excel": "/magaza/ebat/excel", "liste": f"/titaniumcam/ebat/{oid}"}}})


@router.post("/titaniumcam/ebat/denetle")
async def y_denetle(request: Request):
    v = await _govde(request)
    if v is None:
        return JSONResponse({"hata": "Geçersiz istek"}, status_code=400)
    return _cevap(*_denetle(v, False))


@router.post("/titaniumcam/ebat/{oid:int}/kaydet")
async def y_kaydet(request: Request, oid: int):
    """Yönetici düzeltmesi. Bozuk satırla kaydedilmez. Onaylı ama alınmamış sipariş değişirse onay kalkar
    (claim sürüm taşımaz: TitaniumCam'in havuz penceresindeki eski kopya kesilmesin)."""
    o = db.one("SELECT * FROM cutting_orders WHERE id=? AND status IN ('bekliyor','onayli')", (oid,))
    if not o:
        return JSONResponse({"hata_metni": "Bu sipariş değiştirilemez"}, status_code=400)
    v = await _govde(request)
    if v is None:
        return JSONResponse({"hata_metni": "Geçersiz istek"}, status_code=400)
    ust, d, oz = _denetle(v, False)
    if d["bozuk"]:
        return JSONResponse(_cevap(ust, d, oz, hata_metni="Hatalı satırlar düzeltilmeden kaydedilemez"), status_code=400)
    _satir_yaz(oid, d["satirlar"])
    onay_kalkti = o["status"] == "onayli" and not o["claimed_by"]
    db.execute("UPDATE cutting_orders SET project=?, note=?, material=?, thickness_mm=?, updated_at=datetime('now','localtime')"
               + (", status='bekliyor', approved_at=''" if onay_kalkti else "") + " WHERE id=?",
               (ust["project"], ust["note"], ust["material"], ust["thickness_mm"], oid))
    _log(oid, "", "duzenle", "onay kalktı" if onay_kalkti else ("alınmış sipariş değişti" if o["claimed_by"] else ""), request)
    return {"ok": True, "id": oid, "url": f"/titaniumcam/ebat/{oid}?mesaj=" + quote(
        "Kaydedildi. Onay kalktı: yeniden onaylayın." if onay_kalkti else "Kaydedildi")}


@router.post("/titaniumcam/ebat/{oid:int}/{islem}")
async def y_islem(request: Request, oid: int, islem: str):
    o = db.one("SELECT * FROM cutting_orders WHERE id=? AND status<>'taslak'", (oid,))
    if not o:
        return _y_don(hata="Sipariş bulunamadı")
    if islem == "onayla":
        if o["status"] != "bekliyor":
            return _y_don(oid, hata="Yalnız onay bekleyen sipariş onaylanır")
        d, _oz = siparis_denetimi(o)
        if d["bozuk"]:
            return _y_don(oid, hata="Bozuk satır varken onaylanamaz")
        db.execute("UPDATE cutting_orders SET status='onayli', approved_at=datetime('now','localtime'), claimed_by='', claimed_key=0, "
                   "claimed_at='', production_status='' WHERE id=? AND status='bekliyor'", (oid,))
        _log(oid, "", "onay", "", request)
        return _y_don(oid, "Onaylandı; TitaniumCam havuzunda görünecek")
    if islem == "iptal":
        db.execute("UPDATE cutting_orders SET status='iptal' WHERE id=?", (oid,))
        _log(oid, "", "iptal", "", request)
        return _y_don(oid, "Sipariş iptal edildi")
    if islem == "geri-al":                                    # released gibi: havuza geri döner
        if o["status"] != "onayli" or not o["claimed_by"]:
            return _y_don(oid, hata="Sipariş atölyede değil")
        db.execute("UPDATE cutting_orders SET claimed_by='', claimed_key=0, claimed_at='', production_status='released' WHERE id=?", (oid,))
        _log(oid, o["claimed_by"], "geri-al", "yönetici", request)
        return _y_don(oid, "Havuza geri alındı")
    if islem == "kapat":                                      # TitaniumCam'de "Alındı işaretle" kapalıysa elle kapatma
        if o["status"] != "onayli" or o["claimed_by"]:
            return _y_don(oid, hata="Yalnız havuzdaki sipariş kapatılır")
        db.execute("UPDATE cutting_orders SET claimed_by='elle', claimed_key=0, claimed_at=datetime('now','localtime'), "
                   "production_status='claimed' WHERE id=? AND claimed_by=''", (oid,))
        _log(oid, "elle", "kapat", "yönetici", request)
        return _y_don(oid, "Atölyeye alındı olarak kapatıldı")
    return _y_don(oid, hata="Bilinmeyen işlem")


@router.get("/titaniumcam/ebat/{oid:int}/excel")
async def y_excel(oid: int, m: str = "", k: str = ""):
    """Kesim listesi (.xlsx). m + k verilirse yalnız o malzeme + kalınlık (TitaniumCam'in Excel'den al'ı malzemeyi okumaz)."""
    o = db.one("SELECT order_no FROM cutting_orders WHERE id=? AND status<>'taslak'", (oid,))
    if not o:
        return Response(status_code=404)
    liste = satirlar(oid)
    kal = EB.sayi(k)
    if m and kal is not None:
        liste = [s for s in liste if s["material"] == m and abs(s["thickness_mm"] - kal) <= EB.KAL_TOL]
    ek = "".join(c if c.isascii() and c.isalnum() else "_" for c in f"{m}_{k}") if m else "tum"
    return Response(EB.excel_yaz(liste), media_type=XLSX,
                    headers={"Content-Disposition": f'attachment; filename="{o["order_no"]}_{ek}.xlsx"'})


# ═══════════════════════════════════════════════════════════════════════
# TitaniumCam API
# ═══════════════════════════════════════════════════════════════════════
def _log(oid, istasyon, olay, note="", request=None, key_id=0):
    ip = ""
    if request is not None:
        ip = (request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (request.client.host if request.client else ""))[:60]
    db.execute("INSERT INTO cutting_order_log (order_id, station, olay, note, ip, key_id) VALUES (?,?,?,?,?,?)",
               (oid, istasyon, olay, str(note)[:300], ip, key_id))


def _eid(id_):
    """'E-1001' ya da '1001' → 1001"""
    s = str(id_).strip()
    if s.upper().startswith("E-"):
        s = s[2:]
    return int(s) if s.isdigit() else None


def siparis_json(o):
    return {"id": f"E-{o['id']}", "order_no": o["order_no"], "customer": o["customer"] or "", "project": o["project"] or "",
            "approved_at": TA._zaman(o["approved_at"]), "note": o["note"] or "",
            "material": o["material"], "thickness_mm": EB.bicim(o["thickness_mm"]),
            "lines": [EB.api_satir(i, s, o["material"], o["thickness_mm"]) for i, s in enumerate(satirlar(o["id"]), 1)]}


def _json(veri, kod=200):
    """UTF-8, BOM'suz, sıkıştırmasız tek JSON nesnesi."""
    return Response(json.dumps(veri, ensure_ascii=False).encode("utf-8"), status_code=kod, media_type="application/json; charset=utf-8")


def _yok_nedeni(o):
    if not o:
        return "sipariş yok"
    return {"iptal": "sipariş iptal edildi", "bekliyor": "sipariş onaylı değil", "taslak": "sipariş yok"}.get(o["status"], "sipariş onaylı değil")


@router.get(TA.ONEK + "/cutting-orders")
async def api_liste(request: Request, status: str = "approved", unclaimed: int = 1, station: str = ""):
    """Onaylı ve hiçbir istasyonun almadığı kesim siparişleri, onay zamanına göre eskiden yeniye."""
    d = TA._dogrula(request, izin="kesim")
    if isinstance(d, JSONResponse):
        return d
    if status != "approved":
        return _json({"error": "yalnız status=approved desteklenir"}, 400)
    out = []
    for o in db.query("SELECT * FROM cutting_orders WHERE status='onayli' AND claimed_by='' ORDER BY approved_at, id LIMIT ?", (HAVUZ_EN_COK,)):
        j = siparis_json(o)
        if j["lines"]:                                        # satırsız sipariş TitaniumCam'de bozuktur: havuza çıkmaz
            out.append(j)
    return _json({"orders": out})


@router.post(TA.ONEK + "/cutting-orders/{id_}/claim")
async def api_claim(request: Request, id_: str):
    d = TA._dogrula(request, izin="kesim")
    if isinstance(d, JSONResponse):
        return d
    k, _baslik = d
    g = await _govde(request)
    if g is None:
        return _json({"error": "geçersiz JSON"}, 400)
    istasyon = str(g.get("station") or "").strip()[:40]
    if not istasyon:
        return _json({"error": "station required"}, 400)
    oid = _eid(id_)
    if not oid:
        return _json({"error": "sipariş yok"}, 404)
    # Tek ifadede (atomik): yalnız onaylı ve boşsa yazılır; iki istasyon aynı anda alamaz
    db.execute("UPDATE cutting_orders SET claimed_by=?, claimed_key=?, claimed_at=datetime('now','localtime'), production_status='claimed' "
               "WHERE id=? AND status='onayli' AND claimed_by=''", (istasyon, k["id"], oid))
    o = db.one("SELECT * FROM cutting_orders WHERE id=?", (oid,))
    if not o or o["status"] != "onayli":
        return _json({"error": _yok_nedeni(o)}, 404)
    if o["claimed_by"] != istasyon or o["claimed_key"] != k["id"]:        # aynı istasyon = aynı anahtar + aynı ad
        _log(oid, istasyon, "claim-409", o["claimed_by"], request, k["id"])
        return _json({"ok": False, "error": "başka istasyon aldı", "claimed_by": o["claimed_by"]}, 409)
    _log(oid, istasyon, "claim", f"{g.get('app', '')} {g.get('version', '')}".strip(), request, k["id"])
    return _json({"ok": True, "claimed_by": istasyon, "claimed_at": TA._zaman(o["claimed_at"])})


@router.post(TA.ONEK + "/cutting-orders/{id_}/status")
async def api_status(request: Request, id_: str):
    d = TA._dogrula(request, izin="kesim")
    if isinstance(d, JSONResponse):
        return d
    k, _baslik = d
    g = await _govde(request)
    if g is None:
        return _json({"error": "geçersiz JSON"}, 400)
    istasyon = str(g.get("station") or "").strip()[:40]
    yeni, note = g.get("status"), EB.temiz(g.get("note"), 300)
    if yeni not in API_DURUM:
        return _json({"error": "bilinmeyen status"}, 400)
    if not istasyon:
        return _json({"error": "station required"}, 400)
    if yeni == "rejected" and not note:
        return _json({"error": "note required"}, 400)
    oid = _eid(id_)
    o = db.one("SELECT * FROM cutting_orders WHERE id=?", (oid,)) if oid else None
    if not o or o["status"] != "onayli":
        return _json({"error": _yok_nedeni(o)}, 404)
    if o["claimed_by"] != istasyon or o["claimed_key"] != k["id"]:
        return _json({"ok": False, "error": "sipariş bu istasyonda değil", "claimed_by": o["claimed_by"] or None}, 409)
    if yeni == "released":
        db.execute("UPDATE cutting_orders SET claimed_by='', claimed_key=0, claimed_at='', production_status='released' WHERE id=?", (oid,))
    elif yeni == "rejected":
        db.execute("UPDATE cutting_orders SET status='iptal', production_status='rejected', red_notu=? WHERE id=?", (note, oid))
    else:
        db.execute("UPDATE cutting_orders SET production_status=? WHERE id=?", (yeni, oid))
    _log(oid, istasyon, yeni, note, request, k["id"])
    return _json({"ok": True})
