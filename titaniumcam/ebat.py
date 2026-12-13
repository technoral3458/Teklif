"""Online ebatlama: kesim siparişi satırlarının temizliği, denetimi, özeti, Excel ve API biçimi.

Kurallar atölyedeki TitaniumCam'in sipariş denetimini izler: TitaniumCam bozuk satırlı siparişi hiç almaz ve
bunu siteye bildirmez; bu yüzden aynı denetim burada yapılır ve bozuk sipariş gönderilemez / onaylanamaz.
Web bazı yerlerde daha sıkıdır (malzeme ve bant yalnız firmanın listesinden, sayı bant kodu 0–10).

Saf işlevler: veritabanına dokunmaz (routers/ebat.py çağırır).
"""
import io
import math
import re

OLCU_EN_COK = 10000.0
ADET_EN_COK = 10000
KALINLIK_EN_COK = 200.0
SATIR_EN_COK = 1000
EXCEL_EN_COK = 2 * 1024 * 1024
KAL_TOL = 0.01
# TitaniumCam'in levha / bant listesi sınırları (bu aralığın dışındaki satırı atölye atlar)
LEVHA_KALINLIK_EN_COK, LEVHA_OLCU_EN_AZ, STOK_EN_COK = 100.0, 100.0, 1000000
BANT_KALINLIK_EN_COK, BANT_YUKSEKLIK_EN_COK = 10.0, 100.0
BANT_BICIM = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._-]{0,11}$")
BANTSIZ = {"", "-", "yok", "no", "none", "nan", "null"}
KENARLAR = ("edge_length_1", "edge_length_2", "edge_width_1", "edge_width_2")
KENAR_AD = ("Boy 1", "Boy 2", "En 1", "En 2")
BASLIKLAR = ("No", "Parça adı", "Malzeme", "Kalınlık", "Boy", "En", "Adet",
             "Bant Boy 1", "Bant Boy 2", "Bant En 1", "Bant En 2", "Damar", "Not")
_YASAK = re.compile(r"[(){}%;  ]|[\x00-\x1f\x7f-\x9f]")


def temiz(v, n):
    """TitaniumCam'in metin temizliği: ( ) { } % ; ve kontrol karakterleri boşluk olur, boşluklar teke iner,
    baştaki = + @ atılır, sınırdan uzunu kesilir."""
    s = " ".join(_YASAK.sub(" ", str(v if v is not None else "")).split())
    while s[:1] in ("=", "+", "@"):
        s = s[1:].lstrip()
    return s[:n].strip()


def ad_gecerli(ad):
    """Malzeme adı temizlikte değişmiyorsa geçerlidir (değişirse TitaniumCam'deki adla eşleşmez)."""
    return bool(ad) and temiz(ad, 80) == ad


def sayi(v):
    """JSON sayısı ya da '400,5' gibi metin → float; olmuyorsa None. bool sayı değildir."""
    if isinstance(v, bool) or v is None:
        return None
    try:
        x = float(str(v).strip().replace(",", ".")) if not isinstance(v, (int, float)) else float(v)
    except ValueError:
        return None
    return x if math.isfinite(x) else None


def bicim(x):
    """Tam sayıysa int, değilse float (JSON'da 2100, 400.5)."""
    x = float(x)
    return int(x) if x == int(x) else round(x, 3)


def bant_kodu(v):
    """Bant hücresi → (kod, hata). Bantsız '' döner. Sayı biçimli kod sadeleşir ('0.80', '0,8 mm' → '0.8').
    Sayı kod 0–10 arasında olmalı (TitaniumCam 10'dan büyüğü sessizce bantsız sayar: burada hatadır)."""
    if v is None or isinstance(v, bool):
        return "", ("" if v is None else "Bant kodu geçersiz")
    s = str(v).strip()
    if isinstance(v, float) and v == int(v):
        s = str(int(v))
    if s.casefold() in BANTSIZ:
        return "", ""
    m = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*(?:mm)?", s, re.I)
    if m:
        x = float(m.group(1).replace(",", "."))
        if x > 10:
            return "", "Sayı bant kodu 10'dan büyük olamaz"
        return str(bicim(x)), ""
    if not BANT_BICIM.match(s):
        return "", "Bant kodu geçersiz"
    return s, ""


def bant_kodu_tanim(v):
    """Yöneticinin bant listesine girdiği kod → (kod, hata)."""
    s = str(v or "").strip()
    if s.casefold() in BANTSIZ:
        return "", "Bu ad bantsız anlamına gelir; kod olamaz"
    return bant_kodu(s)


def malzeme_bul(malzemeler, ad, kalinlik):
    """Listede ad (büyük/küçük harf duyarsız) + kalınlık (0,01 mm) eşleşen ilk satır."""
    a = str(ad or "").strip().casefold()
    for m in malzemeler:
        if m["ad"].casefold() == a and kalinlik is not None and abs(float(m["kalinlik"]) - float(kalinlik)) <= KAL_TOL:
            return m
    return None


def satir_coz(ham, sip_mal, sip_kal, malzemeler, bantlar):
    """Ham satır (form / Excel / JSON) → (satır sözlüğü, hatalar, uyarılar).

    ham: name, material, thickness_mm, length_mm, width_mm, qty, edges (4'lü) ya da edge_* alanları, grain_locked, note.
    Satırda malzeme / kalınlık yoksa siparişinki geçerlidir. Çıkan satırda `material` / `thickness_mm` yalnız
    siparişinkinden farklıysa doludur (API'de de öyle gider)."""
    hata, uyari = [], []
    boy, en = sayi(ham.get("length_mm")), sayi(ham.get("width_mm"))
    if boy is None or en is None or not (0 < boy <= OLCU_EN_COK) or not (0 < en <= OLCU_EN_COK):
        hata.append(f"Ölçü geçersiz (0–{OLCU_EN_COK:g} mm)")
    elif any(abs(x * 10 - round(x * 10)) > 1e-6 for x in (boy, en)):          # kesim motoru ölçüyü bir ondalığa yuvarlar
        hata.append("Ölçü en çok bir ondalık basamaklı olabilir (ör. 562,5)")
    q = sayi(ham.get("qty"))
    if q is None or q != int(q) or not (1 <= q <= ADET_EN_COK):
        hata.append("Adet geçersiz (tam sayı, 1–10000)")
    mal = temiz(ham.get("material"), 80) or (sip_mal or "")
    hk = ham.get("thickness_mm")
    if hk in (None, ""):
        kal = sip_kal
    else:
        kal = sayi(hk)
        if kal is None or not (0 < kal <= KALINLIK_EN_COK):
            hata.append("Kalınlık geçersiz")
            kal = None
    m = None
    if not mal:
        hata.append("Malzeme yok")
    elif kal is None:
        if not any("Kalınlık" in h for h in hata):
            hata.append("Kalınlık yok")
    else:
        m = malzeme_bul(malzemeler, mal, kal)
        if not m:
            hata.append(f"Listede yok: {mal} {bicim(kal):g}")
        else:
            mal, kal = m["ad"], float(m["kalinlik"])          # yazım listedekiyle birebir aynı gider
    hk_edges = ham.get("edges")
    edges = list(hk_edges) if isinstance(hk_edges, (list, tuple)) else [ham.get(k) for k in KENARLAR]
    edges = (edges + [None] * 4)[:4]
    kodlar = []
    tanimli = {b["kod"] for b in bantlar}
    for ad, v in zip(KENAR_AD, edges):
        kod, h = bant_kodu(v)
        if h:
            hata.append(f"{ad}: {h}")
        elif kod and kod not in tanimli:
            hata.append(f"{ad}: bant listede yok ({kod})")
        kodlar.append(kod if not h else "")
    g = ham.get("grain_locked")
    if g not in (None, True, False):                          # metin "false" TitaniumCam'de doğru sayılır: kabul edilmez
        hata.append("Damar seçimi geçersiz")
        g = None
    if m and boy and en and 0 < boy <= OLCU_EN_COK and 0 < en <= OLCU_EN_COK:
        kilit = g if g is not None else bool(m["suyuna"])
        olculer = [(float(x["levha_boy"]), float(x["levha_en"])) for x in malzemeler          # aynı malzemenin bütün levha ölçüleri
                   if x["ad"].casefold() == m["ad"].casefold() and abs(float(x["kalinlik"]) - float(m["kalinlik"])) <= KAL_TOL]
        if not any((boy <= L and en <= W) or (not kilit and boy <= W and en <= L) for L, W in olculer):
            L, W = max(olculer, key=lambda o: o[0] * o[1])
            uyari.append(f"Levhaya sığmıyor ({bicim(L):g} × {bicim(W):g}" + (", döndürülemez)" if kilit else ")"))
    satir = {"name": temiz(ham.get("name"), 60), "material": mal, "thickness_mm": kal,
             "length_mm": boy, "width_mm": en, "qty": int(q) if q is not None and q == int(q) else None,
             "edges": kodlar, "grain_locked": g, "note": temiz(ham.get("note"), 120)}
    return satir, hata, uyari


def denetle(ham_satirlar, sip_mal, sip_kal, malzemeler, bantlar):
    """Bütün satırlar → {"satirlar": [...], "sorunlar": [{"hata": [...], "uyari": [...]}], "hata": genel hata listesi,
    "bozuk": bool, "uyarili": bool}."""
    genel = []
    if not isinstance(ham_satirlar, list) or not ham_satirlar:
        genel.append("Satır yok")
        ham_satirlar = []
    if len(ham_satirlar) > SATIR_EN_COK:
        genel.append(f"Bir siparişte en çok {SATIR_EN_COK} satır olabilir")
        ham_satirlar = ham_satirlar[:SATIR_EN_COK]
    satirlar, sorunlar = [], []
    for h in ham_satirlar:
        s, hata, uyari = satir_coz(h if isinstance(h, dict) else {}, sip_mal, sip_kal, malzemeler, bantlar)
        satirlar.append(s)
        sorunlar.append({"hata": hata, "uyari": uyari})
    return {"satirlar": satirlar, "sorunlar": sorunlar, "hata": genel,
            "bozuk": bool(genel) or any(x["hata"] for x in sorunlar), "uyarili": any(x["uyari"] for x in sorunlar)}


def ozet(satirlar, bas=15.0, son=15.0):
    """Satır, parça, m² ve bant kodu başına metre (TitaniumCam ile aynı hesap: kenar + baş payı + son payı)."""
    parca, alan, bant = 0, 0.0, {}
    for s in satirlar:
        if not (s.get("length_mm") and s.get("width_mm") and s.get("qty")):
            continue
        parca += s["qty"]
        alan += s["length_mm"] * s["width_mm"] * s["qty"] / 1e6
        for i, kod in enumerate(s["edges"]):
            if kod:
                kenar = s["length_mm"] if i < 2 else s["width_mm"]
                bant[kod] = bant.get(kod, 0.0) + (kenar + bas + son) * s["qty"] / 1000.0
    return {"satir": len(satirlar), "parca": parca, "m2": round(alan, 2),
            "bant": [{"kod": k, "metre": round(v, 3)} for k, v in sorted(bant.items())]}


def api_satir(line_no, s, sip_mal, sip_kal):
    """Veritabanı satırı → API satırı. material / thickness_mm yalnız siparişinkinden farklıysa, grain_locked yalnız
    seçilmişse yer alır (alan yok = levhanın suyuna ayarı geçerli)."""
    d = {"line_no": line_no, "name": s["name"] or ""}
    baska_mal = bool(s["material"]) and s["material"] != sip_mal
    if baska_mal:
        d["material"] = s["material"]
    if s["thickness_mm"] and (baska_mal or abs(float(s["thickness_mm"]) - float(sip_kal or 0)) > KAL_TOL):
        d["thickness_mm"] = bicim(s["thickness_mm"])            # başka malzemede kalınlık her zaman yazılır
    d.update(length_mm=bicim(s["length_mm"]), width_mm=bicim(s["width_mm"]), qty=int(s["qty"]),
             edges=[str(k or "") for k in s["edges"]])
    if s["grain_locked"] is not None:
        d["grain_locked"] = bool(s["grain_locked"])
    d["note"] = s["note"] or ""
    return d


# ── Excel ───────────────────────────────────────────────────────────────
def _hucre(v):
    """Excel'e yazılan metin: baştaki = + @ - formül olmasın."""
    s = str(v or "")
    return "'" + s if s[:1] in ("=", "+", "@", "-") else s


def excel_yaz(satirlar):
    """Satırlar → .xlsx baytları (TitaniumCam'in Dışa aktar → Excel biçimi). Damar: ✓ döndürülemez, ✗ döndürülebilir,
    boş = levhaya göre."""
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Kesim listesi"
    ws.append(list(BASLIKLAR))
    say = lambda x: bicim(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else None  # noqa: E731
    for i, s in enumerate(satirlar, 1):
        e = s["edges"]
        ws.append([i, _hucre(s["name"]), _hucre(s["material"]), say(s["thickness_mm"]) or None,
                   say(s["length_mm"]), say(s["width_mm"]), say(s["qty"])]
                  + [(e[j] if e[j] else None) for j in range(4)]
                  + [{True: "✓", False: "✗"}.get(s["grain_locked"]), _hucre(s["note"]) or None])
    for h in ("H", "I", "J", "K"):                            # bant kodları metin kalsın ("0.8" sayıya dönmesin)
        for c in ws[h][1:]:
            c.number_format = "@"
    for h, w in zip("ABCDEFGHIJKLM", (5, 24, 18, 9, 9, 9, 7, 11, 11, 11, 11, 7, 28)):
        ws.column_dimensions[h].width = w
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


_BASLIK_ES = {"no": "no", "parça adı": "name", "parca adi": "name", "ad": "name", "malzeme": "material",
              "kalınlık": "thickness_mm", "kalinlik": "thickness_mm", "boy": "length_mm", "en": "width_mm", "adet": "qty",
              "bant boy 1": "e0", "bant boy 2": "e1", "bant en 1": "e2", "bant en 2": "e3", "damar": "grain", "not": "note"}


def excel_oku(veri):
    """.xlsx baytları → (ham satırlar, hata). Sütunlar başlık adından bulunur. Formül çalıştırılmaz (değer okunur)."""
    if len(veri) > EXCEL_EN_COK:
        return None, "Dosya en çok 2 MB olabilir"
    if not veri.startswith(b"PK"):
        return None, "Dosya .xlsx biçiminde olmalı"
    try:
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(veri), data_only=True, read_only=True)
        ws = wb.worksheets[0]
        satirlar = list(ws.iter_rows(values_only=True, max_row=SATIR_EN_COK + 50))
    except Exception:  # noqa: BLE001 — bozuk / şifreli dosya
        return None, "Dosya okunamadı"
    return _liste_coz(satirlar)


def liste_oku(veri):
    """Yüklenen kesim listesi (.xlsx ya da .csv) → (ham satırlar, hata). CSV: ayraç ; , ya da sekme; UTF-8 ya da Windows-1254."""
    import csv
    if veri.startswith(b"PK"):
        return excel_oku(veri)
    if len(veri) > EXCEL_EN_COK:
        return None, "Dosya en çok 2 MB olabilir"
    try:
        metin = veri.decode("utf-8-sig")
    except UnicodeDecodeError:
        metin = veri.decode("cp1254", errors="replace")
    if "\x00" in metin:
        return None, "Dosya .xlsx ya da .csv biçiminde olmalı"
    ilk = next((s for s in metin.splitlines() if s.strip()), "")
    ayrac = ";" if ";" in ilk else ("\t" if "\t" in ilk else ",")
    try:
        satirlar = [tuple((h.strip().lstrip("=+@").strip() or None) for h in r)
                    for r in csv.reader(io.StringIO(metin, newline=""), delimiter=ayrac)][:SATIR_EN_COK + 50]
    except csv.Error:
        return None, "Dosya okunamadı"
    return _liste_coz(satirlar)


def _liste_coz(satirlar):
    """Başlık satırı + veri satırları (hücre değerleri) → (ham satırlar, hata)."""
    if not satirlar:
        return None, "Dosya boş"
    sutun = {}
    for i, b in enumerate(satirlar[0]):
        k = _BASLIK_ES.get(" ".join(str(b or "").split()).casefold().replace("i̇", "i"))
        if k and k not in sutun:
            sutun[k] = i
    if not {"length_mm", "width_mm", "qty"} <= set(sutun):
        return None, "Başlık satırında Boy, En ve Adet sütunları bulunamadı"
    out = []
    for r in satirlar[1:]:
        al = lambda k: r[sutun[k]] if k in sutun and sutun[k] < len(r) else None  # noqa: E731
        if all(al(k) in (None, "") for k in ("name", "length_mm", "width_mm", "qty")):
            continue
        d = str(al("grain") or "").strip().casefold()
        g = True if d in ("✓", "✔", "x", "evet", "1", "true") else False if d in ("✗", "✘", "hayır", "hayir", "0", "false") else None
        out.append({"name": al("name"), "material": al("material"), "thickness_mm": al("thickness_mm"),
                    "length_mm": al("length_mm"), "width_mm": al("width_mm"), "qty": al("qty"),
                    "edges": [al(f"e{i}") for i in range(4)], "grain_locked": g, "note": al("note")})
        if len(out) > SATIR_EN_COK:
            return None, f"En çok {SATIR_EN_COK} satır yüklenebilir"
    if not out:
        return None, "Dosyada satır yok"
    return out, ""


# ── Levha / bant listesi CSV'si (TitaniumCam'in "Dışa aktar" biçimi; yönetici sayfasındaki "CSV yükle") ──
CSV_EN_COK, CSV_SATIR_EN_COK = 1024 * 1024, 2000
_CSV = {
    "levhalar": (("ad", "kal", "boy", "en", "stok", "suyuna", "fiyat"), {
        "malzeme": "ad", "malzemeadi": "ad", "ad": "ad", "material": "ad", "kalinlik": "kal", "thickness": "kal", "thicknessmm": "kal",
        "boy": "boy", "levhaboy": "boy", "length": "boy", "lengthmm": "boy", "en": "en", "levhaen": "en", "width": "en", "widthmm": "en",
        "stok": "stok", "stokadet": "stok", "stock": "stok", "damar": "suyuna", "suyuna": "suyuna", "grain": "suyuna",
        "m²fiyati": "fiyat", "m2fiyati": "fiyat", "fiyat": "fiyat", "pricem2": "fiyat", "price": "fiyat"}),
    "bantlar": (("kod", "aciklama", "kal", "yuk", "renk", "fiyat", "tutkal"), {
        "kod": "kod", "code": "kod", "aciklama": "aciklama", "description": "aciklama", "kalinlik": "kal", "thickness": "kal", "thicknessmm": "kal",
        "yukseklik": "yuk", "height": "yuk", "heightmm": "yuk", "renk": "renk", "color": "renk", "colour": "renk",
        "metrefiyati": "fiyat", "fiyat": "fiyat", "pricem": "fiyat", "price": "fiyat", "tutkalm": "tutkal", "tutkal": "tutkal",
        "gluem": "tutkal", "glue": "tutkal"})}
_SINIRSIZ = {"", "*", "sınırsız", "sinirsiz", "unlimited"}
_EVET, _HAYIR = {"1", "evet", "e", "yes", "y", "true", "var"}, {"", "0", "hayır", "hayir", "h", "no", "n", "false", "yok"}


def _baslik(v):
    s = str(v or "").casefold().replace("̇", "").translate(str.maketrans("ışğüöç", "isguoc"))
    return "".join(c for c in s if c.isalnum())


def csv_oku(veri, tur):
    """CSV → (satırlar, atlananlar, hata). Ayraç ; , ya da sekme; UTF-8 (BOM'lu / BOM'suz) ya da Windows-1254; ondalık virgül.
    Başlık tanınırsa sütunlar ada göre, tanınmazsa TitaniumCam'in sırasıyla okunur. Satırda yalnız dosyada bulunan sütunlar
    yer alır (değerler metindir; aralık denetimi kayıtta yapılır). Bozuk satır atlanır ve satır numarasıyla bildirilir."""
    import csv
    if tur not in _CSV:
        return [], [], "Bilinmeyen liste"
    if not veri:
        return [], [], "Dosya boş"
    if len(veri) > CSV_EN_COK:
        return [], [], "Dosya 1 MB'tan büyük olamaz"
    try:
        metin = veri.decode("utf-8-sig")
    except UnicodeDecodeError:
        metin = veri.decode("cp1254", errors="replace")
    if "\x00" in metin:
        return [], [], "Dosya CSV değil (Excel dosyasını 'CSV' olarak kaydedin)"
    ilk = next((s for s in metin.splitlines() if s.strip()), "")
    ayrac = ";" if ";" in ilk else ("\t" if "\t" in ilk else ",")
    try:
        ham = [r for r in csv.reader(io.StringIO(metin, newline=""), delimiter=ayrac) if any(str(h).strip() for h in r)]
    except csv.Error:
        return [], [], "Dosya okunamadı"
    if not ham:
        return [], [], "Dosya boş"
    sira, esler = _CSV[tur]
    alanlar = [esler.get(_baslik(h)) for h in ham[0]]
    basla = 1
    if len([a for a in alanlar if a]) < 2:                    # başlık yok: sütunlar sabit sırada, ilk satır da veridir
        alanlar, basla = list(sira), 0
    if len(ham) - basla > CSV_SATIR_EN_COK:
        return [], [], f"Dosyada en çok {CSV_SATIR_EN_COK} satır olabilir"
    zorunlu = ("ad", "kal", "boy", "en") if tur == "levhalar" else ("kod",)
    if any(z not in alanlar for z in zorunlu):
        return [], [], "Dosyada şu sütunlar olmalı: " + (
            "Malzeme, Kalınlık, Boy, En" if tur == "levhalar" else "Kod")
    out, atlanan, gorulen = [], [], set()
    for no, r in enumerate(ham[basla:], basla + 1):
        s = {}
        for a, h in zip(alanlar, r):
            if a and a not in s:
                s[a] = str(h).strip().lstrip("=+@").strip()
        neden = ""
        if tur == "levhalar":
            s["ad"] = temiz(s.get("ad"), 80)
            olcu = [sayi(s.get(k)) for k in ("kal", "boy", "en")]
            if not s["ad"]:
                neden = "malzeme adı yok"
            elif None in olcu:
                neden = "kalınlık, boy ya da en sayı değil"
            if "stok" in s and not neden:
                x = None if s["stok"].casefold() in _SINIRSIZ else sayi(s["stok"])
                if s["stok"].casefold() in _SINIRSIZ:
                    s["stok"] = ""
                elif x is None or x != int(x):
                    neden = "stok tam sayı değil"
                else:
                    s["stok"] = str(max(0, int(x)))           # eksi stok 0 sayılır (TitaniumCam'deki gibi)
            if "suyuna" in s and not neden:
                d = s["suyuna"].casefold()
                if d not in _EVET | _HAYIR:
                    neden = "damar değeri tanınmadı"
                s["suyuna"] = "1" if d in _EVET else "0"
            anahtar = (s["ad"].casefold(), *olcu)
        else:
            kod, h = bant_kodu_tanim(s.get("kod"))
            if h or not kod:
                neden = (h or "bant kodu boş").lower()
            s["kod"] = kod or s.get("kod", "")
            for k, n in (("aciklama", 60), ("renk", 30)):
                if k in s:
                    s[k] = temiz(s[k], n)
            anahtar = s["kod"]
        if not neden and anahtar in gorulen:
            neden = "aynı satır ikinci kez"
        if neden:
            atlanan.append(f"satır {no}: {neden}")
            continue
        gorulen.add(anahtar)
        out.append(s)
    if not out:
        return [], atlanan, "Dosyada geçerli satır yok" + (f" ({atlanan[0]})" if atlanan else "")
    return out, atlanan, ""


# ── Plaka hesabı: tahmini levha sayısı × levha fiyatı + levha başına kesim ücreti + bant metresi ──
def levha_fiyati(m):
    """Levhanın satış fiyatı: girildiyse levha fiyatı, değilse m² fiyatı × levha alanı. İkisi de yoksa None."""
    if m.get("fiyat_levha") is not None:
        return float(m["fiyat_levha"])
    if m.get("fiyat_m2") is not None:
        return round(float(m["fiyat_m2"]) * float(m["levha_boy"]) * float(m["levha_en"]) / 1e6, 2)
    return None


def fiyat_hesapla(satirlar, malzemeler, bantlar, bas=15.0, son=15.0, testere=4.0, kenar=10.0):
    """Denetlenmiş satırlar → plaka hesabı. Levha sayısı tahmindir (kesim.py yerleşimi); gerçek optimizasyon TitaniumCam'dedir.
    Aynı malzemenin birden çok levha ölçüsü varsa en az sığmayan, sonra en ucuza çıkan seçilir."""
    import kesim as KS
    gruplar = {}
    for s in satirlar:
        if s.get("material") and s.get("thickness_mm") and s.get("length_mm") and s.get("width_mm") and s.get("qty"):
            gruplar.setdefault((s["material"].casefold(), round(float(s["thickness_mm"]), 2)), []).append(s)
    out = []
    for (ad, kal), grup in gruplar.items():
        levhalar = [m for m in malzemeler if m["ad"].casefold() == ad and abs(float(m["kalinlik"]) - kal) <= KAL_TOL]
        if not levhalar:                                      # listede olmayan malzeme: denetim zaten hata verir
            continue
        parcalar = [{"boy": s["length_mm"], "en": s["width_mm"], "adet": s["qty"], "ad": s.get("name") or ""} for s in grup]
        adet = sum(p["adet"] for p in parcalar)
        iyi = None
        for m in levhalar:
            # tahmin tek yönle yapılır: gruptaki her parça dönebiliyorsa serbest, biri bile dönemiyorsa hepsi desen yönünde
            serbest = all(s.get("grain_locked") is False or (s.get("grain_locked") is None and not m["suyuna"]) for s in grup)
            r = KS.yerlestir(parcalar, {"boy": float(m["levha_boy"]), "en": float(m["levha_en"])}, "serbest" if serbest else "suyuna", testere, kenar)
            lf, ku = levha_fiyati(m), float(m.get("kesim_ucreti") or 0)
            sig = sum(p["adet"] for p in r["sigmayan"])
            puan = (sig, lf is None, r["plaka_sayisi"] * ((lf or 0) + ku) if lf is not None else r["levha_m2"], r["levha_m2"])
            if iyi is None or puan < iyi[0]:
                iyi = (puan, m, r, lf, ku, sig)
        _p, m, r, lf, ku, sig = iyi
        out.append({"anahtar": f"{m['ad']}|{bicim(m['kalinlik']):g}", "malzeme": m["ad"], "kalinlik": bicim(m["kalinlik"]),
                    "levha": f"{bicim(m['levha_boy']):g} × {bicim(m['levha_en']):g}", "plaka": r["plaka_sayisi"], "fire": r["fire"],
                    "levha_fiyat": lf, "kesim": ku, "sigmayan": sig, "sinir": adet - sig > r["parca_adet"]})
    fiyat = {b["kod"]: float(b.get("fiyat") or 0) for b in bantlar}
    return {"gruplar": out, "bantlar": [{"kod": b["kod"], "metre": b["metre"], "fiyat": fiyat.get(b["kod"], 0.0)}
                                        for b in ozet(satirlar, bas, son)["bant"]]}


def plan_uygula(hesap, plan, satirlar, malzemeler):
    """Plaka hesabındaki tahmini levha sayısının yerine kesim planındaki (motorun çıktısı) levha sayısını koyar.
    Planda olmayan malzeme tahminde kalır. Levha fiyatı planın kullandığı levha ölçüsünün satırından alınır."""
    if not isinstance(plan, dict):
        return hesap
    sigmayan = {}
    for u in plan.get("unplaced") or []:
        try:
            s = satirlar[int(u.get("line_no")) - 1]
            k = (s["material"].casefold(), round(float(s["thickness_mm"]), 2))
            sigmayan[k] = sigmayan.get(k, 0) + int(u.get("qty") or 0)
        except (TypeError, ValueError, IndexError, KeyError, AttributeError):
            continue
    gruplar = {(g["malzeme"].casefold(), round(float(g["kalinlik"]), 2)): g for g in hesap.get("gruplar") or []}
    for pm in plan.get("materials") or []:
        try:
            k = (str(pm["material"]).casefold(), round(float(pm["thickness_mm"]), 2))
            L, W, adet = float(pm["board_length_mm"]), float(pm["board_width_mm"]), int(pm["boards"])
        except (TypeError, ValueError, KeyError):
            continue
        g = gruplar.get(k)
        if not g:
            continue
        ayni = [m for m in malzemeler if m["ad"].casefold() == k[0] and abs(float(m["kalinlik"]) - k[1]) <= KAL_TOL]
        m = next((x for x in ayni if abs(float(x["levha_boy"]) - L) < 0.5 and abs(float(x["levha_en"]) - W) < 0.5), None) or (ayni[0] if ayni else None)
        g.update(plaka=adet, levha=f"{bicim(L):g} × {bicim(W):g}", fire=round(float(pm.get("waste_pct") or 0), 1), sigmayan=sigmayan.get(k, 0),
                 sinir=False, plan=True)
        if m:
            g.update(levha_fiyat=levha_fiyati(m), kesim=float(m.get("kesim_ucreti") or 0))
    return hesap


def fiyat_sonuc(hesap, elle=None):
    """Plaka hesabı + yöneticinin elle düzeltmesi → gösterilecek sonuç. elle: {"plaka": {anahtar: adet}, "tutar": x}.
    Fiyatı girilmemiş levha, sığmayan parça ya da tahmin sınırı varsa `eksik` olur ve (elle tutar yoksa) tutar None kalır."""
    hesap, elle = hesap or {}, elle or {}
    plaka_elle = elle.get("plaka") if isinstance(elle.get("plaka"), dict) else {}
    gruplar, levha_t, kesim_t, eksik = [], 0.0, 0.0, False
    for g in hesap.get("gruplar") or []:
        n = plaka_elle.get(g["anahtar"])
        son = int(n) if isinstance(n, (int, float)) and not isinstance(n, bool) and 0 <= n <= 100000 else g["plaka"]
        lf = g["levha_fiyat"]
        levha_t += son * (lf or 0)
        kesim_t += son * g["kesim"]
        eksik = eksik or lf is None or (son == g["plaka"] and (g["sigmayan"] > 0 or g.get("sinir")))
        gruplar.append({**g, "plaka_son": son, "elle": son != g["plaka"], "tutar": None if lf is None else round(son * (lf + g["kesim"]), 2)})
    bantlar = [{**b, "tutar": round(b["metre"] * b["fiyat"], 2)} for b in hesap.get("bantlar") or []]
    bant_t = sum(b["tutar"] for b in bantlar)
    hesaplanan = round(levha_t + kesim_t + bant_t, 2)
    et = elle.get("tutar")
    et = float(et) if isinstance(et, (int, float)) and not isinstance(et, bool) and et >= 0 else None
    return {"gruplar": gruplar, "bantlar": bantlar, "plaka": sum(g["plaka_son"] for g in gruplar), "levha_tutar": round(levha_t, 2),
            "kesim_tutar": round(kesim_t, 2), "bant_tutar": round(bant_t, 2), "hesaplanan": hesaplanan, "eksik": eksik,
            "elle_tutar": et, "tutar": et if et is not None else (None if eksik or not gruplar else hesaplanan)}
