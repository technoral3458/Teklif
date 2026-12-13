"""Ölçülü ek parça: dolapların yanında siparişe eklenen, ölçüye kesilip istenen kenarı bantlanan levha
(raf, yan panel, süpürgelik, tezgâh altı dolgu…). Kabin değildir; siparişte ayrı listede durur ve
TitaniumCam API'sinde `extra_panels` olarak verilir.

Kenarlar: parça boy dik durur gibi düşünülür — üst / alt kenarın uzunluğu en, sol / sağ kenarın uzunluğu boydur.
Fiyat: alan (m²) × malzeme birim fiyatı + bantlı kenar (m) × bant birim fiyatı, kâr oranıyla (Maliyetler).
"""
import json

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

import db
import kabin_istemci as KI

router = APIRouter()

KENARLAR = (("ust", "Üst"), ("alt", "Alt"), ("sol", "Sol"), ("sag", "Sağ"))
OLCU = (30, 3000)          # mm
EN_COK = 150               # sepette en çok ek parça satırı
MENTESE_EN_COK = 8         # parça başına


def _sayi(v):
    return float(str(v).replace(",", ".").strip())


def parca_bantlar():
    """Ölçüye kesimde sunulan kenar bantları (Yönetici → Levhalar ve kesim): [{"kod", "ad", "fiyat"}].
    Boşsa TitaniumCam tanımlarındaki bantlar sunulur. Kod = ad (motor tanımından bağımsızdır)."""
    from routers.kabin import _ayar
    out = []
    for b in _ayar("parca_bant", []) or []:
        ad = " ".join(str((b or {}).get("ad") or "").split())[:30]
        if not ad or any(x["kod"] == ad for x in out):
            continue
        try:
            fiyat = max(0.0, float(str(b.get("fiyat") or 0).replace(",", ".")))
        except ValueError:
            fiyat = 0.0
        out.append({"kod": ad, "ad": ad, "fiyat": fiyat})
    return out[:12]


def bant_metre(e):
    b = e["bant"] if isinstance(e["bant"], dict) else json.loads(e["bant_json"] or "{}")
    return ((e["en"] if b.get("ust") else 0) + (e["en"] if b.get("alt") else 0)
            + (e["boy"] if b.get("sol") else 0) + (e["boy"] if b.get("sag") else 0)) / 1000.0


def fiyatla(e):
    """Satır tutarı (adet dahil). Malzemenin ya da kullanılan bandın fiyatı girilmemişse eksik=True."""
    from routers.kabin import fiyat_ayar, tanim_tablosu
    T = tanim_tablosu()
    mf = float((T.get(("malzeme", e["malzeme"])) or {}).get("fiyat") or 0)
    bm = bant_metre(e)
    ozel = {b["kod"]: b["fiyat"] for b in parca_bantlar()}
    bf = (ozel[e["bant_kod"]] if e["bant_kod"] in ozel else float((T.get(("bant", e["bant_kod"])) or {}).get("fiyat") or 0)) if bm else 0
    eksik = mf <= 0 or (bm > 0 and bf <= 0)
    birim = e["en"] * e["boy"] / 1e6 * mf + bm * bf
    return round(birim * e["adet"] * (1 + fiyat_ayar()["kar"] / 100.0), 2), eksik


def _hazirla(rows):
    from routers.kabin import fiyat_ayar
    goster = fiyat_ayar()["goster"]
    for e in rows:
        e["bant"] = json.loads(e["bant_json"] or "{}")
        e["malzeme_saf"] = e["malzeme_ad"]                    # karteladan renk seçildiyse görünen ad: "malzeme · renk"
        if e.get("renk_ad"):
            e["malzeme_ad"] = f"{e['malzeme_ad'] or e['malzeme']} · {e['renk_ad']}" + (f" ({e['renk_kod']})" if e.get("renk_kod") else "")
        e["bant_ad"] = ", ".join(ad for k, ad in KENARLAR if e["bant"].get(k)) or "bantsız"
        if e.get("mentese"):
            e["bant_ad"] += f" · {e['mentese']} menteşe"
        e["tutar"], e["fiyat_eksik"] = fiyatla(e)
        e["musteri_fiyat"] = e["tutar"] if goster and not e["fiyat_eksik"] and e["tutar"] > 0 else None
    return rows


def projeler(ekstralar):
    """Sepet / sipariş görünümü: [{"ad", "satirlar", "adet", "tutar"}] — proje adına göre; adsız (tek) parçalar ad='' ile sonda."""
    out = {}
    for e in ekstralar:
        g = out.setdefault(e.get("proje") or "", {"ad": e.get("proje") or "", "satirlar": [], "adet": 0, "tutar": 0.0, "fiyatli": True})
        g["satirlar"].append(e)
        g["adet"] += int(e["adet"])
        g["tutar"] += e["musteri_fiyat"] or 0
        g["fiyatli"] = g["fiyatli"] and bool(e["musteri_fiyat"])
    return sorted(out.values(), key=lambda g: g["ad"] == "")


def sepet_ekstralari(sahip):
    return _hazirla(db.query("SELECT * FROM ekstra_parca WHERE musteri=? AND order_id=0 ORDER BY id", (sahip,))) if sahip else []


def siparis_ekstralari(oid):
    return _hazirla(db.query("SELECT * FROM ekstra_parca WHERE order_id=? ORDER BY id", (oid,)))


async def secenekler():
    """Formdaki malzeme ve bant listeleri (müşteriye açık olanlar). Motor kapalıysa boş."""
    from routers.kabin import musteri_bilgisi
    try:
        b = musteri_bilgisi(await KI.bilgi())
    except KI.ServisHatasi:
        return [], []
    return ([m for m in b["malzemeler"] if (m.get("kalinlik") or 18) >= 10],      # arkalık levhaları (ince) hariç
            parca_bantlar() or b["bantlar"])


def ozet_metin(ekstralar):
    """Sipariş notu için okunur liste."""
    if not ekstralar:
        return ""
    return "EK PARÇALAR (ölçülü levha):\n" + "\n".join(
        f"- {'[' + e['proje'] + '] ' if e.get('proje') else ''}{e['adet']} × {e['ad']}: {e['boy']:g} × {e['en']:g} mm, {e['malzeme_ad'] or e['malzeme']}, bant: {e['bant_ad']}"
        + (f" ({e['bant_kod']})" if bant_metre(e) and e["bant_kod"] else "") + (f" — {e['aciklama']}" if e["aciklama"] else "")
        for e in ekstralar)


def api_json(ekstralar):
    return [{"name": e["ad"], "qty": int(e["adet"]), "length_mm": float(e["boy"]), "width_mm": float(e["en"]),
             "material": e["malzeme"], "material_name": e.get("malzeme_saf", e["malzeme_ad"]), "thickness_mm": e["kalinlik"],
             "decor_code": e.get("renk_kod") or "", "decor_name": e.get("renk_ad") or "",
             "edge_band": {k: bool(e["bant"].get(k)) for k, _ad in KENARLAR},
             "band_code": e["bant_kod"] if bant_metre(e) else "", "hinges_per_piece": int(e.get("mentese") or 0), "project": e.get("proje") or "", "note": e["aciklama"] or ""} for e in ekstralar]


def satir_dogrula(f, malzemeler, bantlar):
    """Form / JSON satırı → (kayıt sözlüğü, "") ya da (None, hata). f: .get destekleyen sözlük;
    bant ya "bant_ust"="1" alanlarıyla ya da {"bant": {"ust": true}} ile gelir."""
    mal = next((m for m in malzemeler if m["kod"] == f.get("malzeme")), None)
    if not mal:
        return None, "Malzeme seçin"
    try:
        en, boy, adet = _sayi(f.get("en")), _sayi(f.get("boy")), int(_sayi(f.get("adet") or 1))
    except (TypeError, ValueError):
        return None, "En ve boyu milimetre olarak girin"
    if not (OLCU[0] <= en <= OLCU[1] and OLCU[0] <= boy <= OLCU[1]):
        return None, f"En ve boy {OLCU[0]}–{OLCU[1]} mm arasında olmalı"
    if not 1 <= adet <= 999:
        return None, "Adet 1–999 olmalı"
    try:
        mentese = int(_sayi(f.get("mentese") or 0))
    except (TypeError, ValueError):
        mentese = 0
    if not 0 <= mentese <= MENTESE_EN_COK:
        return None, f"Menteşe 0–{MENTESE_EN_COK} olmalı"
    bj = f.get("bant") if isinstance(f.get("bant"), dict) else {}
    bant = {k: bool(bj.get(k)) or f.get(f"bant_{k}") == "1" for k, _ad in KENARLAR}
    bant_kod = ""
    if any(bant.values()):
        bant_kod = f.get("bant_kod") if any(b["kod"] == f.get("bant_kod") for b in bantlar) else (bantlar[0]["kod"] if bantlar else "")
    from routers import kartela as KT
    renk = KT.bul(f.get("renk_kod"))                         # yalnız müşteriye açık renk geçer
    if f.get("renk_kod") and not renk:
        return None, "Seçilen renk artık kartelada yok; başka bir renk seçin"
    return {"renk_kod": renk["kod"] if renk else "", "renk_ad": renk["ad"] if renk else "", "renk_doku": renk["doku"] if renk else "",
            "ad": " ".join(str(f.get("ad") or "").split())[:60] or "Ek parça", "malzeme": mal["kod"],
            "malzeme_ad": mal.get("ad") or mal["kod"], "kalinlik": float(mal.get("kalinlik") or 0), "en": en, "boy": boy,
            "adet": adet, "bant": bant, "bant_json": json.dumps(bant), "bant_kod": bant_kod, "mentese": mentese, "proje": " ".join(str(f.get("proje") or "").split())[:80],
            "aciklama": " ".join(str(f.get("aciklama") or "").split())[:200]}, ""


def _yaz(sahip, k):
    db.execute("INSERT INTO ekstra_parca (musteri, ad, malzeme, malzeme_ad, kalinlik, en, boy, adet, bant_json, bant_kod, aciklama, mentese, proje, renk_kod, renk_ad) "
               "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (sahip, k["ad"], k["malzeme"], k["malzeme_ad"], k["kalinlik"], k["en"], k["boy"], k["adet"], k["bant_json"],
                k["bant_kod"], k["aciklama"], k["mentese"], k.get("proje") or "", k.get("renk_kod") or "", k.get("renk_ad") or ""))


def _sepet_adet(sahip):
    return (db.one("SELECT COUNT(*) n FROM ekstra_parca WHERE musteri=? AND order_id=0", (sahip,)) or {}).get("n", 0)


@router.post("/magaza/ekstra")
async def ekstra_ekle(request: Request):
    from routers.magaza import GUEST_COOKIE, _ensure_guest_token, current_customer
    f = await request.form()
    cust = current_customer(request)
    yeni_token = None
    if cust:
        sahip = cust["username"]
    else:
        sahip, yeni_token = _ensure_guest_token(request)

    def don(mesaj=""):
        resp = RedirectResponse("/magaza/sepet" + (f"?ekstra_hata={mesaj}" if mesaj else "") + "#ekparca", status_code=303)
        if yeni_token:
            resp.set_cookie(GUEST_COOKIE, yeni_token, httponly=True, samesite="lax", max_age=60 * 60 * 24 * 30)
        return resp

    malzemeler, bantlar = await secenekler()
    k, hata = satir_dogrula(f, malzemeler, bantlar)
    if hata:
        return don(hata)
    if _sepet_adet(sahip) >= EN_COK:
        return don("Sepette çok fazla ek parça var")
    _yaz(sahip, k)
    return don()


# ── Ölçüye kesim sayfası: renk seç → ölçüleri gir → sonuç (plaka, bant, tutar) → sepete ekle ──
PARCA_SATIR = 80           # bir projede girilebilen satır


def _renkli(malzemeler, bil):
    from routers.kabin import gorunumler
    try:
        g = gorunumler(bil)
    except Exception:  # noqa: BLE001 — görünüm ayarı okunamazsa düz renk
        g = {}
    return [{**m, "renk": (g.get(m["kod"]) or {}).get("renk") or "#f2f0eb", "doku": (g.get(m["kod"]) or {}).get("doku") or "mat",
             "renk_ad": (g.get(m["kod"]) or {}).get("ad") or ""} for m in malzemeler]


async def _parca_oku(request):
    """JSON gövdesi → (satırlar, malzemeler, hata). Her satır kendi malzemesini taşıyabilir (yoksa gövdedeki `malzeme`);
    `proje` adı her satıra yazılır (sepette ve siparişte parçalar proje altında toplanır)."""
    try:
        v = await request.json()
    except ValueError:
        return None, [], "Geçersiz istek"
    ham = v.get("parcalar") if isinstance(v, dict) else None
    if not isinstance(ham, list) or not ham:
        return None, [], "En az bir parça girin"
    if len(ham) > PARCA_SATIR:
        return None, [], f"Bir projede en çok {PARCA_SATIR} satır olabilir"
    malzemeler, bantlar = await secenekler()
    proje = " ".join(str(v.get("proje") or "").split())[:80]
    from routers import kartela as KT
    renk_gerek = bool(KT.aktifler())                         # kartelada açık renk varsa her parça bir renk taşır
    satirlar = []
    for i, p in enumerate(ham, 1):
        if not isinstance(p, dict):
            return None, [], "Geçersiz istek"
        k, hata = satir_dogrula({**p, "malzeme": p.get("malzeme") or v.get("malzeme"), "bant_kod": p.get("bant_kod") or v.get("bant_kod"),
                                 "renk_kod": p.get("renk") or "", "aciklama": "", "proje": proje}, malzemeler, bantlar)
        if not hata and renk_gerek and not k["renk_kod"]:
            hata = "Renk seçin"
        if hata:
            return None, [], f"{i}. satır: {hata}"
        satirlar.append(k)
    return satirlar, malzemeler, ""


def parca_ozeti(satirlar, dokular=None):
    """Proje özeti: adet, alan, bant metresi, malzeme başına en az plaka tutan levha, tutar (fiyat gösteriliyorsa).
    dokular: {malzeme kodu: doku} — ahşap desenli malzemede parça döndürülmez."""
    import kesim as KS
    from routers.kabin import fiyat_ayar
    from routers.kesim import kesim_ayar
    ayar = kesim_ayar()
    dokular = dokular or {}
    gruplar, sigmayan = [], []
    for kod, rk in dict.fromkeys((k["malzeme"], k.get("renk_kod") or "") for k in satirlar):   # her renk ayrı levhadan kesilir
        grup = [k for k in satirlar if k["malzeme"] == kod and (k.get("renk_kod") or "") == rk]
        yon = "suyuna" if (grup[0].get("renk_doku") or dokular.get(kod)) == "ahsap" else "serbest"
        iyi = None
        for levha in ayar["levhalar"]:
            r = KS.yerlestir(grup, levha, yon, ayar["testere"], ayar["kenar"])
            puan = (len(r["sigmayan"]), r["levha_m2"])
            if iyi is None or puan < iyi[0]:
                iyi = (puan, levha, r)
        _p, levha, r = iyi
        gruplar.append({"malzeme": kod, "malzeme_ad": grup[0]["malzeme_ad"] + (f" · {grup[0]['renk_ad']}" if rk else ""), "levha": levha["ad"], "plaka": r["plaka_sayisi"],
                        "fire": r["fire"], "yon": "desen boyuna" if yon == "suyuna" else "döndürülebilir"})
        sigmayan += [f"{p['boy']:g} × {p['en']:g}" for p in r["sigmayan"]]
    tutar, eksik = 0.0, False
    for k in satirlar:
        t, e = fiyatla(k)
        tutar, eksik = tutar + t, eksik or e
    return {"satir": len(satirlar), "adet": sum(k["adet"] for k in satirlar),
            "m2": round(sum(k["en"] * k["boy"] * k["adet"] for k in satirlar) / 1e6, 2),
            "bant_m": round(sum(bant_metre(k) * k["adet"] for k in satirlar), 2),
            "mentese": sum(k["mentese"] * k["adet"] for k in satirlar),
            "plaka": sum(g["plaka"] for g in gruplar), "gruplar": gruplar, "sigmayan": sigmayan,
            "tutar": round(tutar, 2) if fiyat_ayar()["goster"] and not eksik and tutar > 0 else None}


@router.get("/magaza/parca", response_class=HTMLResponse)
async def parca_sayfa(request: Request):
    from routers.magaza import _ctx, _owner, templates
    sahip, _g, cust = _owner(request)
    malzemeler, bantlar = await secenekler()
    if malzemeler:
        malzemeler = _renkli(malzemeler, await KI.bilgi())
    from routers import kartela as KT
    return templates.TemplateResponse(request, "parca_kes.html", _ctx(
        request, cust, kartela=KT.aktifler(), malzemeler=malzemeler, bantlar=bantlar, EK_OLCU=OLCU, PARCA_SATIR=PARCA_SATIR, MENTESE_EN_COK=MENTESE_EN_COK))


@router.post("/magaza/parca/hesap")
async def parca_hesap(request: Request):
    satirlar, malzemeler, hata = await _parca_oku(request)
    if hata:
        return JSONResponse({"hata": hata}, status_code=400)
    return JSONResponse(parca_ozeti(satirlar, {m["kod"]: m["doku"] for m in _renkli(malzemeler, await KI.bilgi())}))


@router.post("/magaza/parca/ekle")
async def parca_ekle(request: Request):
    from routers.magaza import GUEST_COOKIE, _ensure_guest_token, current_customer
    satirlar, _m, hata = await _parca_oku(request)
    if hata:
        return JSONResponse({"hata": hata}, status_code=400)
    cust = current_customer(request)
    yeni_token = None
    if cust:
        sahip = cust["username"]
    else:
        sahip, yeni_token = _ensure_guest_token(request)
    if _sepet_adet(sahip) + len(satirlar) > EN_COK:
        return JSONResponse({"hata": f"Sepette en çok {EN_COK} ek parça satırı olabilir"}, status_code=400)
    proje = satirlar[0]["proje"]
    if not proje:                                            # adsız proje: sıradaki boş "Proje N"
        var = {r["proje"] for r in db.query("SELECT DISTINCT proje FROM ekstra_parca WHERE musteri=? AND order_id=0", (sahip,))}
        proje = next(f"Proje {n}" for n in range(1, 500) if f"Proje {n}" not in var)
    for k in satirlar:
        _yaz(sahip, {**k, "proje": proje})
    resp = JSONResponse({"ok": True, "url": "/magaza/sepet#ekparca"})
    if yeni_token:
        resp.set_cookie(GUEST_COOKIE, yeni_token, httponly=True, samesite="lax", max_age=60 * 60 * 24 * 30)
    return resp


@router.post("/magaza/ekstra/proje/sil")
async def proje_sil(request: Request):
    from routers.magaza import _owner
    sahip, _g, _c = _owner(request)
    ad = str((await request.form()).get("proje") or "")
    if sahip and ad:
        db.execute("DELETE FROM ekstra_parca WHERE musteri=? AND order_id=0 AND proje=?", (sahip, ad))
    return RedirectResponse("/magaza/sepet#ekparca", status_code=303)


@router.post("/magaza/ekstra/{eid}/sil")
async def ekstra_sil(request: Request, eid: int):
    from routers.magaza import _owner
    sahip, _g, _c = _owner(request)
    if sahip:
        db.execute("DELETE FROM ekstra_parca WHERE id=? AND musteri=? AND order_id=0", (eid, sahip))
    if "/magaza/parca" in request.headers.get("referer", ""):
        return RedirectResponse("/magaza/parca", status_code=303)
    return RedirectResponse("/magaza/sepet#ekparca", status_code=303)


@router.post("/titaniumcam/kabin/ekstra/{eid}/sil")
async def y_ekstra_sil(eid: int):
    """Yönetici: siparişteki ek parçayı siler (sipariş değişti işareti konur)."""
    e = db.one("SELECT order_id FROM ekstra_parca WHERE id=? AND order_id>0", (eid,))
    if not e:
        return RedirectResponse("/titaniumcam/kabin", status_code=303)
    db.execute("DELETE FROM ekstra_parca WHERE id=?", (eid,))
    db.execute("UPDATE cabinet_orders SET degisti=1 WHERE id=? AND claimed_by<>''", (e["order_id"],))
    return RedirectResponse(f"/titaniumcam/kabin/siparis/{e['order_id']}?mesaj=Ek parça silindi", status_code=303)
