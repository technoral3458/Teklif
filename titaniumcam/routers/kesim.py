"""Kesim özeti ve levha optimizasyonu: sipariş vermeden önce kaç plaka, kaç metre bant, kaç bağlantı / delik.

Parça listesi, bant metrajı, donatı ve delik sayıları motordan gelir (dolap başına, adet = 1 ile hesaplatılır;
sepetteki adetle burada çarpılır). Ek parçalar (routers/ekstra.py) aynı hesaba katılır. Levha yerleşimi kesim.py'dedir.
Levhalar ve paylar yöneticinin ayarıdır (Yönetici → Levhalar ve kesim).
"""
import json
import os

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

import db
import kabin_istemci as KI
import kesim as KS
from config import BASE_DIR
from routers import ekstra as EK

router = APIRouter()
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))
RENKLER = ("#0f766e", "#2563eb", "#7c3aed", "#d97706", "#be123c", "#475569")


def kesim_ayar():
    from routers.kabin import _ayar
    return KS.ayar_dogrula(_ayar("kesim", {}) or {})


def _secim_oku(sahip):
    r = db.one("SELECT secim_json FROM kesim_secim WHERE musteri=?", (sahip,)) if sahip else None
    try:
        return json.loads(r["secim_json"]) if r else {}
    except ValueError:
        return {}


async def hesapla(kalemler, ekstralar, secim=None):
    """kalemler: [{"ad", "kabin", "adet"}]; ekstralar: routers.ekstra satırları. Döner: özet sözlüğü.
    KI.ServisHatasi: motor kapalı / dolap hesaplanamadı."""
    from routers.kabin import gorunumler, izinler
    secim = secim or {}
    ayar = kesim_ayar()
    bil = await KI.bilgi()
    mal_ad = {m["kod"]: m.get("ad") or m["kod"] for m in bil.get("malzemeler", [])}
    bant_ad = {b["kod"]: b.get("ad") or b["kod"] for b in bil.get("bantlar", [])}
    try:
        doku = {k: v.get("doku") for k, v in gorunumler(bil).items()}
    except Exception:  # noqa: BLE001 — görünüm ayarı yoksa hepsi serbest
        doku = {}
    iz = izinler("yonetici")
    gruplar, bant, donati, renk_ad, renk_doku = {}, {}, {}, {}, {}
    delik = parca = 0
    for k in kalemler:
        n = max(1, int(k.get("adet") or 1))
        v = await KI.islem(k["kabin"], [{"tip": "ozellik", "alanlar": {"adet": 1}}, {"tip": "goster"}], "yonetici", iz)
        for r in v.get("parca_listesi") or []:
            adet = int(r.get("adet") or 1) * n
            g = gruplar.setdefault((r.get("malzeme") or "?", float(r.get("kalinlik") or 0)), [])
            g.append({"boy": float(r["boy"]), "en": float(r["en"]), "adet": adet, "ad": r.get("ad") or r.get("cins") or "Parça",
                      "kaynak": k.get("ad") or ""})
            parca += adet
            delik += (int(r.get("delik_ust") or 0) + int(r.get("delik_alt") or 0) + int(r.get("delik_yan") or 0)) * adet
        bantli = False
        for m in v.get("maliyet") or []:
            if str(m.get("anahtar", "")).startswith("bant:"):
                kod = m["anahtar"][5:]
                bant[kod] = bant.get(kod, 0.0) + float(m.get("miktar") or 0) * n
                bantli = True
        if not bantli and (v.get("ozet") or {}).get("bant_m"):
            bant[""] = bant.get("", 0.0) + float(v["ozet"]["bant_m"]) * n
        for d in v.get("donati") or []:
            donati[d["ad"]] = donati.get(d["ad"], 0) + int(d.get("adet") or 0) * n
    for e in ekstralar:
        rk = e.get("renk_kod") or ""                         # kartela rengi: ayrı levha grubu
        if rk:
            renk_ad[rk] = e.get("renk_ad") or rk
            renk_doku[rk] = (db.one("SELECT doku FROM kartela WHERE kod=?", (rk,)) or {}).get("doku") or ""
        g = gruplar.setdefault((e["malzeme"] + ("\x1f" + rk if rk else ""), float(e.get("kalinlik") or 0)), [])
        g.append({"boy": float(e["boy"]), "en": float(e["en"]), "adet": int(e["adet"]), "ad": e["ad"], "kaynak": "Ek parça"})
        parca += int(e["adet"])
        bm = EK.bant_metre(e) * int(e["adet"])
        if bm:
            bant[e.get("bant_kod") or ""] = bant.get(e.get("bant_kod") or "", 0.0) + bm

    sonuc = []
    for i, ((kod, kal), parcalar) in enumerate(sorted(gruplar.items(), key=lambda x: (-sum(p["boy"] * p["en"] * p["adet"] for p in x[1])))):
        anahtar = f"{kod}|{kal:g}".replace("\x1f", "|")
        kod, _ayrac, rk = kod.partition("\x1f")
        s = secim.get(anahtar) or {}
        li = s.get("levha") if isinstance(s.get("levha"), int) and 0 <= s.get("levha") < len(ayar["levhalar"]) else 0
        yon = s.get("yon") if s.get("yon") in dict(KS.YONLER) else ("suyuna" if (renk_doku.get(rk) or doku.get(kod)) == "ahsap" else "serbest")
        levha = ayar["levhalar"][li]
        r = KS.yerlestir(parcalar, levha, yon, ayar["testere"], ayar["kenar"])
        renk = RENKLER[i % len(RENKLER)]
        for pl in r["plakalar"]:
            pl["svg"] = KS.plaka_svg(pl, levha, renk)
        sonuc.append({**r, "anahtar": anahtar, "malzeme": kod, "malzeme_ad": mal_ad.get(kod, kod) + (f" · {renk_ad[rk]}" if rk else ""), "renk_kod": rk,
                      "kalinlik": kal, "levha": levha,
                      "levha_i": li, "yon": yon, "renk": renk, "desenli": (renk_doku.get(rk) or doku.get(kod)) == "ahsap"})
    minifix = sum(n for ad, n in donati.items() if "minifix" in ad.lower())
    return {"gruplar": sonuc, "levhalar": ayar["levhalar"], "ayar": ayar, "parca": parca, "delik": delik, "minifix": minifix,
            "plaka": sum(g["plaka_sayisi"] for g in sonuc),
            "bant": [{"kod": k, "ad": bant_ad.get(k, k) if k else "Kenar bandı", "metre": round(v, 2)} for k, v in sorted(bant.items())],
            "bant_toplam": round(sum(bant.values()), 2),
            "donati": [{"ad": k, "adet": v} for k, v in sorted(donati.items()) if v],
            "sigmayan": [(g["malzeme_ad"], p) for g in sonuc for p in g["sigmayan"]]}


def ozet_metin(o):
    """Sipariş notu için kısa özet."""
    s = ["KESİM ÖZETİ (tahmini):"]
    for g in o["gruplar"]:
        s.append(f"- {g['malzeme_ad']} {g['kalinlik']:g} mm: {g['plaka_sayisi']} plaka × {g['levha']['ad']} "
                 f"({dict(KS.YONLER)[g['yon']].split(' (')[0].lower()}), {g['parca_adet']} parça, fire %{g['fire']:g}")
    if o["bant"]:
        s.append("- Kenar bandı: " + ", ".join(f"{b['ad']} {b['metre']:g} m" for b in o["bant"]))
    if o["donati"]:
        s.append("- Donatı: " + ", ".join(f"{d['ad']} {d['adet']}" for d in o["donati"]))
    if o["delik"]:
        s.append(f"- Delik: {o['delik']}")
    return "\n".join(s)


def api_ozet(o):
    return {"sheets": [{"material": g["malzeme"], "material_name": g["malzeme_ad"], "decor_code": g.get("renk_kod") or "", "thickness_mm": g["kalinlik"],
                        "sheet": {"length_mm": g["levha"]["boy"], "width_mm": g["levha"]["en"]}, "grain": g["yon"],
                        "sheet_count": g["plaka_sayisi"], "part_count": g["parca_adet"], "net_m2": g["net_m2"], "waste_pct": g["fire"]}
                       for g in o["gruplar"]],
            "edge_band_m": [{"code": b["kod"], "name": b["ad"], "meters": b["metre"]} for b in o["bant"]],
            "hardware": [{"name": d["ad"], "qty": d["adet"]} for d in o["donati"]],
            "minifix": o["minifix"], "holes": o["delik"], "parts": o["parca"]}


def _form_secim(f, ayar):
    secim = {}
    for k in f.keys():
        if k.startswith("levha:"):
            a = k[6:]
            try:
                li = int(f.get(k))
            except (TypeError, ValueError):
                li = 0
            yon = f.get("yon:" + a)
            secim[a[:80]] = {"levha": li if 0 <= li < len(ayar["levhalar"]) else 0,
                             "yon": yon if yon in dict(KS.YONLER) else "suyuna"}
    return secim


# ── müşteri: sepet ──────────────────────────────────────────────────────────
def _sepet(sahip):
    dolaplar = db.query("SELECT * FROM kabin_taslak WHERE musteri=? AND sepette=1 ORDER BY id", (sahip,)) if sahip else []
    kalemler = [{"ad": d["ad"] or d["sablon"], "kabin": json.loads(d["kabin_json"]),
                 "adet": json.loads(d["kabin_json"]).get("adet", 1)} for d in dolaplar]
    return kalemler, EK.sepet_ekstralari(sahip)


@router.get("/magaza/kesim", response_class=HTMLResponse)
async def m_kesim(request: Request):
    from routers.magaza import _ctx, _owner
    sahip, _g, cust = _owner(request)
    kalemler, ekstralar = _sepet(sahip)
    if not kalemler and not ekstralar:
        return RedirectResponse("/magaza/sepet", status_code=303)
    o, hata = None, ""
    try:
        o = await hesapla(kalemler, ekstralar, _secim_oku(sahip))
    except KI.ServisHatasi as e:
        hata = e.mesaj
    return templates.TemplateResponse(request, "kesim.html", _ctx(
        request, cust, o=o, hata=hata, taban="magaza_base.html", geri="/magaza/sepet", geri_ad="Sepet",
        kaydet="/magaza/kesim", YONLER=KS.YONLER, baslik="Kesim özeti ve levha optimizasyonu"))


@router.post("/magaza/kesim")
async def m_kesim_kaydet(request: Request):
    from routers.magaza import _owner
    sahip, _g, _c = _owner(request)
    if sahip:
        secim = _form_secim(await request.form(), kesim_ayar())
        db.execute("INSERT INTO kesim_secim (musteri, secim_json) VALUES (?,?) "
                   "ON CONFLICT(musteri) DO UPDATE SET secim_json=excluded.secim_json", (sahip, json.dumps(secim)))
    return RedirectResponse("/magaza/kesim", status_code=303)


async def siparise_yaz(oid, musteri):
    """Sipariş verilirken: müşterinin seçtiği levha / desen yönüyle kesim özeti siparişe yazılır (hata siparişi durdurmaz)."""
    try:
        o = await _siparis_hesap(oid, _secim_oku(musteri))
    except Exception:  # noqa: BLE001
        return
    if not o or not o["gruplar"]:
        return
    kayit = db.one("SELECT note FROM cabinet_orders WHERE id=?", (oid,))
    db.execute("UPDATE cabinet_orders SET kesim_json=?, note=? WHERE id=?",
               (json.dumps({"secim": {g["anahtar"]: {"levha": g["levha_i"], "yon": g["yon"]} for g in o["gruplar"]},
                            "ozet": api_ozet(o)}, ensure_ascii=False),
                "\n\n".join(x for x in (kayit["note"], ozet_metin(o)) if x)[:8000], oid))


async def _siparis_hesap(oid, secim):
    lines = db.query("SELECT name, qty, tkabin FROM cabinet_order_lines WHERE order_id=? ORDER BY line_no", (oid,))
    kalemler = [{"ad": l["name"], "kabin": json.loads(l["tkabin"])["kabin"], "adet": l["qty"]} for l in lines]
    ekstralar = EK.siparis_ekstralari(oid)
    if not kalemler and not ekstralar:
        return None
    return await hesapla(kalemler, ekstralar, secim)


# ── yönetici ────────────────────────────────────────────────────────────────
@router.get("/titaniumcam/kabin/siparis/{oid}/kesim", response_class=HTMLResponse)
async def y_kesim(request: Request, oid: int):
    od = db.one("SELECT * FROM cabinet_orders WHERE id=?", (oid,))
    if not od:
        return RedirectResponse("/titaniumcam/kabin", status_code=303)
    try:
        kayitli = json.loads(od.get("kesim_json") or "{}").get("secim") or {}
    except ValueError:
        kayitli = {}
    o, hata = None, ""
    try:
        o = await _siparis_hesap(oid, kayitli)
    except KI.ServisHatasi as e:
        hata = e.mesaj
    return templates.TemplateResponse(request, "kesim.html", {
        "request": request, "o": o, "hata": hata, "taban": "base.html", "geri": f"/titaniumcam/kabin/siparis/{oid}",
        "geri_ad": f"Sipariş {od['order_no']}", "kaydet": f"/titaniumcam/kabin/siparis/{oid}/kesim", "YONLER": KS.YONLER,
        "baslik": f"Kesim özeti — {od['order_no']}"})


@router.post("/titaniumcam/kabin/siparis/{oid}/kesim")
async def y_kesim_kaydet(request: Request, oid: int):
    od = db.one("SELECT kesim_json FROM cabinet_orders WHERE id=?", (oid,))
    if od:
        try:
            k = json.loads(od.get("kesim_json") or "{}")
        except ValueError:
            k = {}
        k["secim"] = _form_secim(await request.form(), kesim_ayar())
        try:
            o = await _siparis_hesap(oid, k["secim"])
            if o:
                k["ozet"] = api_ozet(o)
        except KI.ServisHatasi:
            pass
        db.execute("UPDATE cabinet_orders SET kesim_json=? WHERE id=?", (json.dumps(k, ensure_ascii=False), oid))
    return RedirectResponse(f"/titaniumcam/kabin/siparis/{oid}/kesim", status_code=303)


@router.get("/titaniumcam/kesim", response_class=HTMLResponse)
async def y_ayar(request: Request, mesaj: str = ""):
    return templates.TemplateResponse(request, "kesim_ayar.html", {"request": request, "ayar": kesim_ayar(), "mesaj": mesaj,
                                                                    "bantlar": EK.parca_bantlar()})


@router.post("/titaniumcam/kesim/bant")
async def y_bant_kaydet(request: Request):
    """Ölçüye kesim sayfasındaki kenar bandı seçenekleri (ad + ₺/m). Hepsi boşsa TitaniumCam tanımlarındaki bantlar sunulur."""
    from routers.kabin import _ayar_yaz
    f = await request.form()
    _ayar_yaz("parca_bant", [{"ad": ad, "fiyat": fiyat} for ad, fiyat in zip(f.getlist("bant_ad"), f.getlist("bant_fiyat")) if str(ad).strip()])
    return RedirectResponse("/titaniumcam/kesim?mesaj=Bant seçenekleri kaydedildi", status_code=303)


@router.post("/titaniumcam/kesim")
async def y_ayar_kaydet(request: Request):
    from routers.kabin import _ayar_yaz
    f = await request.form()
    levhalar = [{"ad": ad, "boy": boy, "en": en} for ad, boy, en in zip(f.getlist("ad"), f.getlist("boy"), f.getlist("en"))
                if str(boy).strip() and str(en).strip()]
    yeni = KS.ayar_dogrula({"levhalar": levhalar or None, "testere": f.get("testere"), "kenar": f.get("kenar")})
    _ayar_yaz("kesim", yeni)
    return RedirectResponse("/titaniumcam/kesim?mesaj=Levhalar ve paylar kaydedildi", status_code=303)
