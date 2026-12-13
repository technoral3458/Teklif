"""Online ebatlama (kesim listesi): müşteri parça listesini girer → yönetici onaylar → TitaniumCam Ebatlama havuzu çeker.

Müşteri  : /magaza/ebat            (giriş gerekir; müşteri yalnız kendi siparişini görür)
Yönetici : /titaniumcam/ebat       (onay, düzeltme, iptal, havuza geri alma, Excel) · /titaniumcam/ebat/tanim (malzeme / bant)
API      : /api/titanium/v1/cutting-orders (+ /{id}/claim, /{id}/status) · /cutting-materials (levha stoğu + bantlar) — kesim izni olan anahtar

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


def yayin():
    """Stok ucunun ayarı: levha / bant listesi yayınlanıyor mu, liste en son ne zaman kaydedildi.
    Yayın, yönetici açana kadar kapalıdır: yayınlanan liste atölyedeki stok ve ölçülerin üstüne yazılır."""
    from routers.kabin import _ayar
    a = _ayar("ebat", {}) or {}
    return {"levha": a.get("yayin_levha") is True, "bant": a.get("yayin_bant") is True, "guncel": str(a.get("guncel") or "")}


def _tanim_json(yalniz_acik):
    mal, gorulen = [], set()
    for m in malzemeler(yalniz_acik):                         # aynı malzeme + kalınlığın ikinci levha ölçüsü seçim listesinde yinelenmez
        k = (m["ad"].casefold(), round(float(m["kalinlik"]), 2))
        if k not in gorulen:
            gorulen.add(k)
            mal.append({"ad": m["ad"], "kalinlik": EB.bicim(m["kalinlik"]), "boy": EB.bicim(m["levha_boy"]),
                        "en": EB.bicim(m["levha_en"]), "suyuna": bool(m["suyuna"])})
    return {"malzemeler": mal,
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
    d["hesap"] = _hesap(d["satirlar"], acik)
    return ust, d, EB.ozet(d["satirlar"], bas, son)


def _hesap(liste, acik=False):
    """Plaka hesabı (tahmini levha sayısı ve fiyat). Testere ve kenar payı Yönetici → Levha ve bantlar ayarındandır."""
    from routers.kesim import kesim_ayar
    ka, (bas, son) = kesim_ayar(), paylar()
    return EB.fiyat_hesapla(liste, malzemeler(acik), bantlar(acik), bas, son, ka["testere"], ka["kenar"])


def fiyat_goster():
    from routers.kabin import fiyat_ayar
    return bool(fiyat_ayar()["goster"])


def _fiyat_ozet(hesap, yonetici):
    """Formun alt çubuğundaki tahmin: malzeme başına plaka; tutar müşteriye yalnız "fiyat göster" açıksa gider."""
    s = EB.fiyat_sonuc(hesap)
    return {"plaka": s["plaka"], "eksik": s["eksik"], "tutar": s["tutar"] if yonetici or fiyat_goster() else None,
            "gruplar": [{"malzeme": g["malzeme"], "kalinlik": g["kalinlik"], "levha": g["levha"], "plaka": g["plaka"], "sigmayan": g["sigmayan"]}
                        for g in s["gruplar"]]}


def _cevap(ust, d, oz, yonetici=False, **ek):
    return {"sorunlar": d["sorunlar"], "hata": d["hata"], "bozuk": d["bozuk"], "uyarili": d["uyarili"], "ozet": oz,
            "fiyat": _fiyat_ozet(d.get("hesap"), yonetici), **ek}


def _elle(o):
    try:
        e = json.loads(o["elle_json"] or "{}")
    except ValueError:
        e = {}
    return e if isinstance(e, dict) else {}


def fiyat_yaz(oid, yeniden=True):
    """Siparişin plaka hesabını saklar ve son tutarı yazar. yeniden=False: saklı hesap varsa o kullanılır (yalnız elle düzeltme
    uygulanır). Döner: fiyat_sonuc sözlüğü."""
    o = db.one("SELECT * FROM cutting_orders WHERE id=?", (oid,))
    hesap = None
    if not yeniden and o["fiyat_json"]:
        try:
            hesap = json.loads(o["fiyat_json"])
        except ValueError:
            hesap = None
    if hesap is None:
        hesap = _hesap(satirlar(oid))
    s = EB.fiyat_sonuc(hesap, _elle(o))
    db.execute("UPDATE cutting_orders SET fiyat_json=?, tutar=? WHERE id=?", (json.dumps(hesap, ensure_ascii=False), s["tutar"], oid))
    return s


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


def _giris(nereye="/magaza/ebat"):
    return RedirectResponse("/magaza/giris?next=" + nereye, status_code=303)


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
    return templates.TemplateResponse(request, "ebat_liste.html", _ctx(request, cust, siparisler=rows, acik=bool(malzemeler(True)), fiyat_goster=fiyat_goster(),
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
    if not cust and oid:
        return _giris()
    o = _benim(cust, oid) if oid else {"id": 0, "status": "taslak", "project": "", "note": "", "material": "", "thickness_mm": None,
                                       "taslak_json": "", "order_no": "", "claimed_by": "", "claimed_at": "", "production_status": "", "red_notu": "",
                                       "tutar": None}
    if not o:
        return RedirectResponse("/magaza/ebat", status_code=303)
    duzenlenir = o["status"] == "taslak"
    bas, son = paylar()
    return templates.TemplateResponse(request, "ebat_form.html", _ctx(
        request, cust, o=o, duzenlenir=duzenlenir, durum=_musteri_durum(o), taban="magaza_base.html", yonetici=False,
        tutar=o.get("tutar") if fiyat_goster() and o["status"] not in ("taslak", "iptal") else None,
        veri={"id": o["id"], "project": o["project"], "note": o["note"], "material": o["material"],
              "thickness_mm": EB.bicim(o["thickness_mm"]) if o["thickness_mm"] else None, "lines": _ham(o),
              "tanim": _tanim_json(True), "duzenlenir": duzenlenir, "bas": bas, "son": son, "satir_en_cok": EB.SATIR_EN_COK,
              "yol": {"denetle": "/magaza/ebat/denetle", "kaydet": "/magaza/ebat/kaydet", "gonder": "/magaza/ebat/gonder",
                      "excel": "/magaza/ebat/excel", "indir": "/magaza/ebat/indir", "liste": "/magaza/ebat"}}))


@router.post("/magaza/ebat/denetle")
async def m_denetle(request: Request):
    v = await _govde(request)                                 # misafir de denetletebilir (kayıt ve gönderim giriş ister)
    if v is None:
        return JSONResponse({"hata": "Geçersiz istek"}, status_code=400)
    return _cevap(*_denetle(v, True))


@router.post("/magaza/ebat/excel")
async def m_excel(request: Request):
    """Yüklenen Excel / CSV → ham satırlar (tabloya eklenir; denetim formdaki gibi yapılır)."""
    if not (_musteri(request) or request.state.user):
        return JSONResponse({"hata": "Giriş yapın"}, status_code=401)
    f = await request.form()
    dosya = f.get("dosya")
    if not getattr(dosya, "filename", ""):
        return JSONResponse({"hata": "Dosya seçin"}, status_code=400)
    veri = await dosya.read(EB.EXCEL_EN_COK + 1)
    ham, hata = EB.liste_oku(veri)
    if hata:
        return JSONResponse({"hata": hata}, status_code=400)
    for h in ham:                                             # hücre değerleri JSON'a güvenle girsin
        for k, x in list(h.items()):
            if k == "edges":
                h[k] = [("" if e is None else (e if isinstance(e, (int, float)) and not isinstance(e, bool) else str(e))) for e in x]
            elif not (x is None or isinstance(x, (bool, int, float))):
                h[k] = str(x)
        for i, e in enumerate(h["edges"]):                    # sayı hücresi: 0.8 → "0.8", 1.0 → "1"; metin "0,8" → "0.8"
            if isinstance(e, (int, float)):
                h["edges"][i] = str(EB.bicim(e))
            elif e:
                kod, hata_k = EB.bant_kodu(e)
                h["edges"][i] = kod if kod and not hata_k else e
    return {"lines": ham}


@router.post("/magaza/ebat/indir")
async def m_indir(request: Request):
    """Formdaki liste (kaydedilmemiş olsa da) → .xlsx. Aynı dosya "Liste yükle" ile geri yüklenir."""
    yonetici = bool(request.state.user)
    if not (_musteri(request) or yonetici):
        return JSONResponse({"hata": "Giriş yapın"}, status_code=401)
    v = await _govde(request)
    if v is None:
        return JSONResponse({"hata": "Geçersiz istek"}, status_code=400)
    ust, d, _oz = _denetle(v, not yonetici)
    liste = [{**s, "material": s["material"] if s["material"] != ust["material"] or s["thickness_mm"] != ust["thickness_mm"] else "",
              "thickness_mm": s["thickness_mm"] if s["material"] != ust["material"] or s["thickness_mm"] != ust["thickness_mm"] else None}
             for s in d["satirlar"]]
    return Response(EB.excel_yaz(liste), media_type=XLSX, headers={"Content-Disposition": 'attachment; filename="kesim-listesi.xlsx"'})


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
    fiyat_yaz(oid)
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
        fiyat_yaz(oid)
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
        "request": request, "malzemeler": malzemeler(), "bantlar": bantlar(), "bas": bas, "son": son, "yayin": yayin(),
        "mesaj": mesaj[:200], "hata": hata[:300]})


def _stok(v):
    """Stok hücresi → (adet ya da None = sınırsız, hata)."""
    s = str(v or "").strip().casefold()
    if s in ("", "*", "sınırsız", "sinirsiz", "unlimited"):
        return None, ""
    x = EB.sayi(s)
    if x is None or x != int(x) or not (0 <= x <= EB.STOK_EN_COK):
        return None, "stok tam sayı olmalı (boş = sınırsız)"
    return int(x), ""


def _istege_bagli(v, en_cok=1e9):
    """Boş bırakılabilen, eksi olamayan sayı → (değer ya da None, geçerli mi)."""
    if not str(v or "").strip():
        return None, True
    x = EB.sayi(v)
    return (x, True) if x is not None and 0 <= x <= en_cok else (None, False)


def _kimlik_esle(yeni, eski, anahtar_yeni, anahtar_eski):
    """Kaydedilen satırlara kalıcı kimlik dağıtır: formdaki kimlik geçerliyse o, değilse aynı içerikli eski satırınki.
    Böylece satır silinip aynısı yeniden yazılsa da TitaniumCam'deki karşılığı aynı kalır. Kimliği 0 kalan satır yenidir."""
    kullanilan = set()
    for y in yeni:
        if y["id"] in eski and y["id"] not in kullanilan:
            kullanilan.add(y["id"])
        else:
            y["id"] = 0
    bos = {}
    for e in eski.values():
        if e["id"] not in kullanilan:
            bos.setdefault(anahtar_eski(e), e["id"])
    for y in yeni:
        if not y["id"] and anahtar_yeni(y) in bos:
            y["id"] = bos.pop(anahtar_yeni(y))
            kullanilan.add(y["id"])
    return [i for i in eski if i not in kullanilan]


@router.post("/titaniumcam/ebat/tanim")
async def y_tanim_kaydet(request: Request):
    """Malzeme, bant ve pay listelerini bütünüyle yazar. Kurallar TitaniumCam'in ad / kod / ölçü kurallarıdır.
    Satır yerinde güncellenir: kimliği (API'de S-<id>, B-<id>) hiç değişmez ve silinen kimlik yeniden verilmez."""
    from routers.kabin import _ayar_yaz
    f = await request.form()
    hatalar, mal, bnt = [], [], []

    def al(k, i):
        l = f.getlist(k)
        return str(l[i]) if i < len(l) else ""

    def kimlik(k, i):
        return int(al(k, i)) if al(k, i).isdigit() else 0

    for i, ad in enumerate(f.getlist("m_ad")):
        ad = " ".join(str(ad).split())
        if not ad:
            continue
        kal, boy, en = EB.sayi(al("m_kal", i)), EB.sayi(al("m_boy", i)), EB.sayi(al("m_en", i))
        stok, stok_hata = _stok(al("m_stok", i))
        fiyat, fiyat_iyi = _istege_bagli(al("m_fiyat", i))
        levha_f, levha_iyi = _istege_bagli(al("m_levha", i))
        kesim_u, kesim_iyi = _istege_bagli(al("m_kesim", i))
        fiyat_iyi = fiyat_iyi and levha_iyi and kesim_iyi
        if not EB.ad_gecerli(ad):
            hatalar.append(f"Malzeme adı geçersiz: {ad} — ( ) {{ }} % ; ve baştaki = + @ kullanılamaz")
        elif kal is None or not (0 < kal <= EB.LEVHA_KALINLIK_EN_COK):
            hatalar.append(f"{ad}: kalınlık 0–100 mm olmalı")
        elif boy is None or en is None or not (EB.LEVHA_OLCU_EN_AZ <= boy <= EB.OLCU_EN_COK and EB.LEVHA_OLCU_EN_AZ <= en <= EB.OLCU_EN_COK):
            hatalar.append(f"{ad}: levha boy ve en 100–10000 mm olmalı")
        elif stok_hata:
            hatalar.append(f"{ad}: {stok_hata}")
        elif not fiyat_iyi:
            hatalar.append(f"{ad}: m² fiyatı, levha fiyatı ve kesim ücreti sayı olmalı")
        elif any(x["ad"].casefold() == ad.casefold() and abs(x["kalinlik"] - kal) <= EB.KAL_TOL
                 and abs(x["boy"] - boy) < 0.5 and abs(x["en"] - en) < 0.5 for x in mal):
            hatalar.append(f"{ad} {kal:g} ({boy:g} × {en:g}) listede iki kez var")
        else:
            mal.append({"id": kimlik("m_id", i), "ad": ad, "kalinlik": kal, "boy": boy, "en": en, "stok": stok, "fiyat": fiyat,
                        "levha_fiyat": levha_f, "kesim": kesim_u, "suyuna": 1 if al("m_suyuna", i) == "1" else 0, "acik": 0 if al("m_acik", i) == "0" else 1})
    for i, kod in enumerate(f.getlist("b_kod")):
        if not str(kod).strip():
            continue
        k, h = EB.bant_kodu_tanim(kod)
        kal, kal_iyi = _istege_bagli(al("b_kal", i), EB.BANT_KALINLIK_EN_COK)
        yuk, yuk_iyi = _istege_bagli(al("b_yuk", i), EB.BANT_YUKSEKLIK_EN_COK)
        fiyat, fiyat_iyi = _istege_bagli(al("b_fiyat", i))
        tutkal, tutkal_iyi = _istege_bagli(al("b_tutkal", i))
        if h or not k:
            hatalar.append(f"Bant kodu geçersiz: {kod} — {h or 'boş'}")
        elif any(x["kod"] == k for x in bnt):
            hatalar.append(f"Bant kodu iki kez var: {k}")
        elif not (kal_iyi and yuk_iyi):
            hatalar.append(f"Bant {k}: kalınlık 0–10, yükseklik 0–100 mm olmalı")
        elif not (fiyat_iyi and tutkal_iyi):
            hatalar.append(f"Bant {k}: fiyat ve tutkal tutarı sayı olmalı")
        else:
            bnt.append({"id": kimlik("b_id", i), "kod": k, "aciklama": EB.temiz(al("b_aciklama", i), 60), "kalinlik": kal or 0,
                        "yukseklik": yuk or 0, "renk": EB.temiz(al("b_renk", i), 30), "fiyat": fiyat or 0, "tutkal": tutkal,
                        "acik": 0 if al("b_acik", i) == "0" else 1})
    if hatalar:
        return RedirectResponse("/titaniumcam/ebat/tanim?hata=" + quote(" · ".join(hatalar)[:280]), status_code=303)

    olcu = lambda ad, kal, boy, en: (ad.casefold(), round(float(kal), 2), round(float(boy)), round(float(en)))  # noqa: E731
    for i in _kimlik_esle(mal, {m["id"]: m for m in malzemeler()}, lambda y: olcu(y["ad"], y["kalinlik"], y["boy"], y["en"]),
                          lambda e: olcu(e["ad"], e["kalinlik"], e["levha_boy"], e["levha_en"])):
        db.execute("DELETE FROM cutting_materials WHERE id=?", (i,))
    for i, m in enumerate(mal):
        deger = (m["ad"], m["kalinlik"], m["boy"], m["en"], m["suyuna"], m["acik"], i, m["stok"], m["fiyat"], m["levha_fiyat"], m["kesim"])
        if m["id"]:
            db.execute("UPDATE cutting_materials SET ad=?, kalinlik=?, levha_boy=?, levha_en=?, suyuna=?, acik=?, sira=?, stok=?, fiyat_m2=?, "
                       "fiyat_levha=?, kesim_ucreti=? WHERE id=?", deger + (m["id"],))
        else:
            db.execute("INSERT INTO cutting_materials (ad, kalinlik, levha_boy, levha_en, suyuna, acik, sira, stok, fiyat_m2, fiyat_levha, kesim_ucreti) "
                       "VALUES (?,?,?,?,?,?,?,?,?,?,?)", deger)
    eski_bant = {b["id"]: b for b in bantlar()}
    for i in _kimlik_esle(bnt, eski_bant, lambda y: y["kod"], lambda e: e["kod"]):
        db.execute("DELETE FROM cutting_edge_bands WHERE id=?", (i,))
    for b in bnt:                                             # kodu değişen satır önce boşa alınır (kod tekildir; iki satır kod değiştirebilir)
        if b["id"] and eski_bant[b["id"]]["kod"] != b["kod"]:
            db.execute("UPDATE cutting_edge_bands SET kod=? WHERE id=?", (f"~{b['id']}", b["id"]))
    for i, b in enumerate(bnt):
        deger = (b["kod"], b["aciklama"], b["kalinlik"], b["yukseklik"], b["renk"], b["fiyat"], b["tutkal"], b["acik"], i)
        if b["id"]:
            db.execute("UPDATE cutting_edge_bands SET kod=?, aciklama=?, kalinlik=?, yukseklik=?, renk=?, fiyat=?, tutkal=?, acik=?, sira=? "
                       "WHERE id=?", deger + (b["id"],))
        else:
            db.execute("INSERT INTO cutting_edge_bands (kod, aciklama, kalinlik, yukseklik, renk, fiyat, tutkal, acik, sira) "
                       "VALUES (?,?,?,?,?,?,?,?,?)", deger)
    bas, son, y = EB.sayi(f.get("bas")), EB.sayi(f.get("son")), yayin()
    _ayar_yaz("ebat", {"bas": bas if bas is not None and 0 <= bas <= 200 else 15, "son": son if son is not None and 0 <= son <= 200 else 15,
                       "yayin_levha": f.get("yayin_levha", "1" if y["levha"] else "0") == "1",
                       "yayin_bant": f.get("yayin_bant", "1" if y["bant"] else "0") == "1",
                       "guncel": db.one("SELECT datetime('now','localtime') t")["t"]})
    return RedirectResponse("/titaniumcam/ebat/tanim?mesaj=Kaydedildi", status_code=303)


def _csv(basliklar, satirlar):
    """TitaniumCam'in "İçe al" biçimi: UTF-8 BOM, CRLF, ayraç ;, ondalık virgül."""
    def h(v):
        if v is None:
            return ""
        s = str(EB.bicim(v)).replace(".", ",") if isinstance(v, (int, float)) else str(v)
        return '"' + s.replace('"', '""') + '"' if any(c in s for c in ';"\r\n') else s
    return ("﻿" + "".join(";".join(h(x) for x in r) + "\r\n" for r in [basliklar] + satirlar)).encode("utf-8")


@router.post("/titaniumcam/ebat/tanim/csv")
async def y_tanim_csv_oku(request: Request):
    """Yüklenen CSV → satırlar (JSON). Hiçbir şey kaydedilmez: sayfa satırları tabloya işler, yönetici Kaydet'e basar."""
    f = await request.form()
    dosya = f.get("dosya")
    if not getattr(dosya, "filename", ""):
        return JSONResponse({"hata": "Dosya seçin"}, status_code=400)
    satirlar, atlanan, hata = EB.csv_oku(await dosya.read(EB.CSV_EN_COK + 1), str(f.get("tur") or ""))
    if hata:
        return JSONResponse({"hata": hata}, status_code=400)
    return {"satirlar": satirlar, "atlanan": atlanan}


@router.get("/titaniumcam/ebat/tanim/{ad}.csv")
async def y_tanim_csv(ad: str):
    """Levha ya da bant listesi (.csv): internet olmadan TitaniumCam → Levhalar ve bantlar → İçe al ile yüklenir."""
    if ad == "levhalar":
        govde = _csv(("Malzeme", "Kalınlık", "Boy", "En", "Stok", "Damar", "m² fiyatı"),
                     [(m["ad"], m["kalinlik"], m["levha_boy"], m["levha_en"], "*" if m["stok"] is None else int(m["stok"]),
                       1 if m["suyuna"] else 0, m["fiyat_m2"] or None) for m in malzemeler()])
    elif ad == "bantlar":
        sayi_kod = lambda k: k.replace(".", ",") if k.replace(".", "", 1).isdigit() else k  # noqa: E731
        govde = _csv(("Kod", "Açıklama", "Kalınlık", "Yükseklik", "Renk", "Metre fiyatı", "Tutkal / m"),
                     [(sayi_kod(b["kod"]), b["aciklama"], b["kalinlik"], b["yukseklik"], b["renk"], b["fiyat"] or None, b["tutkal"] or None)
                      for b in bantlar()])
    else:
        return Response(status_code=404)
    return Response(govde, media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{ad}.csv"'})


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
        "bozuk": d["bozuk"], "gruplar": gruplar, "mesaj": mesaj[:200], "hata": hata[:200], "fiyat": fiyat_yaz(oid, yeniden=False),
        "gunluk": db.query("SELECT * FROM cutting_order_log WHERE order_id=? ORDER BY id DESC LIMIT 30", (oid,)),
        "veri": {"id": o["id"], "project": o["project"], "note": o["note"], "material": o["material"],
                 "thickness_mm": EB.bicim(o["thickness_mm"]) if o["thickness_mm"] else None, "lines": _ham(o),
                 "tanim": _tanim_json(False), "duzenlenir": o["status"] != "iptal", "bas": bas, "son": son, "satir_en_cok": EB.SATIR_EN_COK,
                 "alinmis": bool(o["claimed_by"]), "onayli": o["status"] == "onayli",
                 "yol": {"denetle": "/titaniumcam/ebat/denetle", "kaydet": f"/titaniumcam/ebat/{oid}/kaydet", "gonder": "",
                         "excel": "/magaza/ebat/excel", "indir": "/magaza/ebat/indir", "liste": f"/titaniumcam/ebat/{oid}"}}})


@router.post("/titaniumcam/ebat/denetle")
async def y_denetle(request: Request):
    v = await _govde(request)
    if v is None:
        return JSONResponse({"hata": "Geçersiz istek"}, status_code=400)
    return _cevap(*_denetle(v, False), yonetici=True)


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
        return JSONResponse(_cevap(ust, d, oz, yonetici=True, hata_metni="Hatalı satırlar düzeltilmeden kaydedilemez"), status_code=400)
    _satir_yaz(oid, d["satirlar"])
    onay_kalkti = o["status"] == "onayli" and not o["claimed_by"]
    elle_vardi = bool(_elle(o))
    db.execute("UPDATE cutting_orders SET project=?, note=?, material=?, thickness_mm=?, elle_json='', updated_at=datetime('now','localtime')"
               + (", status='bekliyor', approved_at=''" if onay_kalkti else "") + " WHERE id=?",
               (ust["project"], ust["note"], ust["material"], ust["thickness_mm"], oid))
    fiyat_yaz(oid)                                            # satırlar değişti: plaka hesabı yenilenir, elle düzeltme sıfırlanır
    _log(oid, "", "duzenle", "onay kalktı" if onay_kalkti else ("alınmış sipariş değişti" if o["claimed_by"] else ""), request)
    return {"ok": True, "id": oid, "url": f"/titaniumcam/ebat/{oid}?mesaj=" + quote(
        ("Kaydedildi. Onay kalktı: yeniden onaylayın." if onay_kalkti else "Kaydedildi")
        + (" Elle fiyat düzeltmesi sıfırlandı." if elle_vardi else ""))}


@router.post("/titaniumcam/ebat/{oid:int}/fiyat")
async def y_fiyat(request: Request, oid: int):
    """Elle müdahale: malzeme başına plaka adedi ve / veya son tutar. Boş bırakılan alan hesaplanan değerde kalır.
    islem=yeniden: bugünkü fiyatlarla yeniden hesapla · islem=sifirla: elle düzeltmeyi kaldır."""
    o = db.one("SELECT * FROM cutting_orders WHERE id=? AND status<>'taslak'", (oid,))
    if not o:
        return _y_don(hata="Sipariş bulunamadı")
    f = await request.form()
    islem = str(f.get("islem") or "kaydet")
    elle, hatalar = {}, []
    if islem != "sifirla":
        plaka = {}
        for anahtar, v in zip(f.getlist("anahtar"), f.getlist("plaka")):
            if str(v).strip():
                n = EB.sayi(v)
                if n is None or n != int(n) or not (0 <= n <= 100000):
                    hatalar.append(f"{str(anahtar).replace('|', ' ')}: plaka adedi tam sayı olmalı")
                else:
                    plaka[str(anahtar)[:120]] = int(n)
        tutar, iyi = _istege_bagli(f.get("tutar"))
        if not iyi:
            hatalar.append("Tutar sayı olmalı")
        if hatalar:
            return _y_don(oid, hata=" · ".join(hatalar)[:180])
        elle = {**({"plaka": plaka} if plaka else {}), **({"tutar": round(tutar, 2)} if tutar is not None else {})}
    db.execute("UPDATE cutting_orders SET elle_json=? WHERE id=?", (json.dumps(elle, ensure_ascii=False) if elle else "", oid))
    s = fiyat_yaz(oid, yeniden=islem == "yeniden")
    _log(oid, "", "fiyat", ("elle: " + json.dumps(elle, ensure_ascii=False)) if elle else islem, request)
    return _y_don(oid, "Fiyat kaydedildi" + ("" if s["tutar"] is not None else ": tutar hesaplanamıyor (fiyatı girilmemiş levha ya da sığmayan parça var)"))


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


# ── Levha ve bant stoğu: TitaniumCam "Levhalar ve bantlar" penceresini bu listeden doldurur (yalnız okuma) ──
STOK_LIMIT = 10                                               # istasyon başına dakikada istek
_STOK_HIZ = {}


def stok_json():
    """Yayınlanan liste. Kimlikler satırın veritabanı numarasıdır: değişmez, silinince yeniden verilmez.
    Yayını kapalı türün anahtarı hiç gönderilmez (TitaniumCam o türe dokunmaz); açık ama boş tür [] gider."""
    y, out = yayin(), {}
    if y["guncel"]:
        out["updated_at"] = TA._zaman(y["guncel"])
    if y["levha"]:
        out["sheets"] = []
        for m in malzemeler():
            s = {"id": f"S-{m['id']}", "material": EB.temiz(m["ad"], 80), "thickness_mm": EB.bicim(m["kalinlik"]),
                 "length_mm": EB.bicim(m["levha_boy"]), "width_mm": EB.bicim(m["levha_en"]),
                 "stock": None if m["stok"] is None else max(0, int(m["stok"])), "grain": bool(m["suyuna"])}
            if m["fiyat_m2"] is not None:
                s["price_m2"] = EB.bicim(m["fiyat_m2"])
            elif m["fiyat_levha"] is not None:                # yalnız levha fiyatı girilmiş: m² karşılığı gönderilir
                s["price_m2"] = round(float(m["fiyat_levha"]) / (float(m["levha_boy"]) * float(m["levha_en"]) / 1e6), 2)
            out["sheets"].append(s)
    if y["bant"]:
        out["edge_bands"] = []
        for b in bantlar():
            s = {"id": f"B-{b['id']}", "code": b["kod"], "description": b["aciklama"] or "", "thickness_mm": EB.bicim(b["kalinlik"] or 0),
                 "height_mm": EB.bicim(b["yukseklik"] or 0), "color": b["renk"] or ""}
            if b["fiyat"]:
                s["price_m"] = EB.bicim(b["fiyat"])
            if b["tutkal"] is not None:
                s["glue_m"] = EB.bicim(b["tutkal"])
            out["edge_bands"].append(s)
    return out


@router.get(TA.ONEK + "/cutting-materials")
async def api_malzemeler(request: Request, station: str = ""):
    """Levha (stok adediyle) ve bant listesi. Sayfalama yok; bütün istasyonlara aynı liste gider."""
    import time
    from collections import deque
    d = TA._dogrula(request, izin="kesim")
    if isinstance(d, JSONResponse):
        return d
    k, baslik = d
    simdi, anahtar = time.time(), (k["id"], (station or baslik).strip()[:40])
    if len(_STOK_HIZ) > 500:                                  # bellek: süresi dolan sayaçlar atılır
        for a in [a for a, q in _STOK_HIZ.items() if not q or simdi - q[-1] > 60]:
            del _STOK_HIZ[a]
    q = _STOK_HIZ.setdefault(anahtar, deque())
    while q and simdi - q[0] > 60:
        q.popleft()
    if len(q) >= STOK_LIMIT:
        return _json({"ok": False, "error": f"Dakikada en çok {STOK_LIMIT} istek"}, 429)
    q.append(simdi)
    return _json(stok_json())
