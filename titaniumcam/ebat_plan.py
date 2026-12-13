"""Online ebatlama optimizasyonu: atölye ayarı, motor çağrısı, iş kuyruğu ve plan saklama.

Motor TitaniumCam'in motorudur (ebatlama_servis.py, ebatlama_opt.py, ebatlama_ptx.py). GİZLİDİR, bu repoda tutulmaz:
sunucuda EBATLAMA_MOTOR_DIR (varsayılan /opt/ebatlama_motor) klasöründe durur. Bu modül motoru yeniden yazmaz, çevirmez,
tarayıcıya göndermez; her optimizasyonu ayrı bir süreçte (ebat_isci.py) çalıştırır ve çıktısını olduğu gibi saklar.

İş durumu veritabanındadır (cutting_jobs): site birden çok uvicorn işçisiyle çalışır, isteği başlatan ve durumu soran
süreç farklı olabilir. Bir sahibin (müşteri ya da sipariş) aynı anda tek işi olur; yenisi gelince eskisi öldürülür.
"""
import hashlib
import json
import logging
import math
import os
import signal
import subprocess
import sys
import threading
import time

import db

log = logging.getLogger("ebat_plan")
ISCI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ebat_isci.py")
DOSYALAR = ("ebatlama_servis.py", "ebatlama_opt.py", "ebatlama_ptx.py")
ZAMAN_ASIMI = 60                                              # sn: bir optimizasyonun en uzun süresi
DAKIKA_LIMIT = 6                                              # sahip başına dakikada optimizasyon
SATIR_EN_COK, ADET_EN_COK, PARCA_EN_COK = 1000, 10000, 20000  # aşan istek motora gitmez
DESEN_EN_COK = PARCA_DESEN_EN_COK = 5000                      # aşan plan bozuk sayılır (TitaniumCam de öyle sayar)
AYAR_GOVDE_EN_COK = 8 * 1024
HATA_SURESI = 30 * 60                                         # sn: motor hata verdiyse bu süre plansız gönderime izin var
NEDEN = {"does_not_fit": "levhaya sığmıyor", "no_board": "levhası yok", "invalid_size": "ölçü geçersiz", "invalid_qty": "adet geçersiz"}
_KAPI = threading.BoundedSemaphore(max(1, int(os.environ.get("EBATLAMA_ES_ZAMANLI", "1") or 1)))   # web süreci başına aynı anda çalışan motor


# ── motor ───────────────────────────────────────────────────────────────
def motor_dir():
    return os.environ.get("EBATLAMA_MOTOR_DIR") or "/opt/ebatlama_motor"


def motor_var():
    return all(os.path.isfile(os.path.join(motor_dir(), d)) for d in DOSYALAR)


_SURUM = {}


def motor_surumu():
    """Sunucudaki motorun sürümü (ES.MOTOR) ya da '' (motor yok / çalışmıyor). Dosyalar değişene kadar bir kez sorulur."""
    if not motor_var():
        return ""
    iz = (motor_dir(),) + tuple(os.path.getmtime(os.path.join(motor_dir(), d)) for d in DOSYALAR)
    if iz not in _SURUM:
        _SURUM.clear()
        try:
            r = subprocess.run([sys.executable, "-I", ISCI, motor_dir(), "surum"], capture_output=True, timeout=30)
            _SURUM[iz] = str(json.loads(r.stdout.decode("utf-8")).get("motor") or "") if r.returncode == 0 else ""
        except (OSError, ValueError, subprocess.SubprocessError):
            _SURUM[iz] = ""
    return _SURUM[iz]


def calistir(istek, pid_bildir=None, sure=ZAMAN_ASIMI):
    """Motoru ayrı süreçte çalıştırır → (plan, motor sürümü, hata). Hata metni iç kayıt içindir; müşteriye gösterilmez."""
    if not motor_var():
        return None, "", "motor kurulu değil"
    try:
        p = subprocess.Popen([sys.executable, "-I", ISCI, motor_dir()], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as e:
        log.warning("ebatlama motoru başlatılamadı: %s", e)
        return None, "", "motor başlatılamadı"
    if pid_bildir:
        pid_bildir(p)
    try:
        cikti, hata = p.communicate(json.dumps(istek, ensure_ascii=False).encode("utf-8"), timeout=sure)
    except subprocess.TimeoutExpired:
        p.kill()
        p.communicate()
        return None, "", "zaman aşımı"
    if p.returncode != 0:
        if p.returncode != -signal.SIGKILL:                   # iptal edilen iş kayda geçmez
            log.warning("ebatlama motoru hata verdi (%s): %s", p.returncode, hata.decode("utf-8", "replace")[-2000:])
        return None, "", "motor hatası"
    try:
        v = json.loads(cikti.decode("utf-8"))
        plan, motor = v["plan"], str(v.get("motor") or "")
    except (ValueError, KeyError, TypeError):
        log.warning("ebatlama motorunun çıktısı okunamadı")
        return None, "", "motor çıktısı bozuk"
    if not plan_saglam(plan):
        log.warning("ebatlama motorunun planı beklenen biçimde değil")
        return None, "", "plan bozuk"
    return plan, motor, ""


def plan_saglam(plan):
    """Planın kaba biçim denetimi (içeriğe dokunulmaz): sürüm 1, malzeme → desen → parça listeleri, sınırlar."""
    if not isinstance(plan, dict) or plan.get("schema") != 1 or not isinstance(plan.get("materials"), list):
        return False
    desen = 0
    for m in plan["materials"]:
        if not isinstance(m, dict) or not isinstance(m.get("layouts"), list):
            return False
        desen += len(m["layouts"])
        for l in m["layouts"]:
            if not isinstance(l, dict) or not isinstance(l.get("parts"), list) or len(l["parts"]) > PARCA_DESEN_EN_COK:
                return False
            if any(not isinstance(q, dict) for q in l["parts"]):
                return False
    return desen <= DESEN_EN_COK and all(isinstance(plan.get(k) or [], list) for k in ("unplaced", "errors"))


# ── motorun girdisi ve özetler ──────────────────────────────────────────
def _s(v):
    """Tam sayıysa int, değilse float."""
    v = float(v)
    return int(v) if v == int(v) else round(v, 3)


def levhalar_json(malzemeler):
    """Web'in levha listesi, /cutting-materials cevabındaki sheets satırlarıyla aynı sıra ve değerlerle."""
    return [{"material": m["ad"], "thickness_mm": _s(m["kalinlik"]), "length_mm": _s(m["levha_boy"]), "width_mm": _s(m["levha_en"]),
             "grain": bool(m["suyuna"]), "stock": None if m.get("stok") is None else max(0, int(m["stok"]))} for m in malzemeler]


def satirlar_json(satirlar):
    """Denetlenmiş satırlar → motorun `lines` girdisi. line_no sipariş içindeki sıradır (1'den); malzeme ve kalınlık
    her satırda doludur (motor siparişin üst alanlarını bilmez)."""
    return [{"line_no": str(i), "name": s.get("name") or "", "material": s["material"], "thickness_mm": _s(s["thickness_mm"]),
             "length_mm": _s(s["length_mm"]), "width_mm": _s(s["width_mm"]), "qty": int(s["qty"]),
             "grain_locked": s.get("grain_locked") if s.get("grain_locked") in (True, False) else None}
            for i, s in enumerate(satirlar, 1)]


def _ozet(veri):
    return hashlib.sha256(json.dumps(veri, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:32]


def satir_ozeti(satirlar):
    """Planı eskiten alanların özeti: line_no, malzeme, kalınlık, boy, en, adet, damar. Ad, bant ve not katılmaz."""
    return _ozet([[l["line_no"], l["material"].casefold(), l["thickness_mm"], l["length_mm"], l["width_mm"], l["qty"], l["grain_locked"]]
                  for l in satirlar_json(satirlar)])


def levha_ozeti(satirlar, malzemeler):
    """Listedeki malzemelerin levha satırlarının özeti: malzeme, kalınlık, boy, en, damar ve "stok 0" (motor stoğu
    bitmiş ölçüyü sona atar). Listede kullanılmayan malzemenin değişmesi planı eskitmez."""
    kullanilan = {(s["material"].casefold(), round(float(s["thickness_mm"]), 2)) for s in satirlar}
    return _ozet([[b["material"].casefold(), b["thickness_mm"], b["length_mm"], b["width_mm"], b["grain"], b["stock"] == 0]
                  for b in levhalar_json(malzemeler) if (b["material"].casefold(), round(float(b["thickness_mm"]), 2)) in kullanilan])


def secilen_levha(malzemeler, ad, kalinlik):
    """Motorun bu malzeme + kalınlık için seçeceği levha satırı: listedeki ilk satır, stoğu 0 olanlar sonda."""
    aday = [m for m in malzemeler if m["ad"].casefold() == str(ad).casefold() and abs(float(m["kalinlik"]) - float(kalinlik)) <= 0.01]
    aday.sort(key=lambda m: m.get("stok") == 0)
    return aday[0] if aday else None


def sinir(satirlar):
    """İstek sınırı aşılıyorsa neden (motora gitmez), yoksa ''."""
    if len(satirlar) > SATIR_EN_COK:
        return f"Optimizasyon en çok {SATIR_EN_COK} satırla yapılır"
    if any(int(s["qty"]) > ADET_EN_COK for s in satirlar):
        return f"Bir satırda en çok {ADET_EN_COK} adet olabilir"
    if sum(int(s["qty"]) for s in satirlar) > PARCA_EN_COK:
        return "Optimizasyon en çok 20.000 parçayla yapılır"
    return ""


# ── atölye ayarı ────────────────────────────────────────────────────────
def ayar_denetle(g):
    """POST /cutting-settings gövdesi → hata metni ya da ''. Paket motora olduğu gibi verilir; burada yalnız tür denetlenir."""
    if not isinstance(g, dict):
        return "geçersiz JSON"
    if isinstance(g.get("schema"), bool) or g.get("schema") != 1:
        return "desteklenmeyen schema"
    if len(g) > 40:
        return "çok fazla alan"
    for k, v in g.items():
        if not isinstance(k, str) or not (0 < len(k) <= 40):
            return "geçersiz alan adı"
        if isinstance(v, bool) or (isinstance(v, (int, float)) and math.isfinite(v)):
            continue
        if isinstance(v, str) and len(v) <= 80 and not any(ord(c) < 32 or 127 <= ord(c) < 160 for c in v):
            continue
        return f"geçersiz değer: {k[:40]}"
    if not isinstance(g.get("settings_id"), str) or not g["settings_id"].strip():
        return "settings_id gerekli"
    return ""


def ayar_kaydet(istasyon, ham, g):
    """İstasyonun paketini yazar (son gelen kalır). ham: gelen gövde metni, olduğu gibi saklanır."""
    db.execute("INSERT OR REPLACE INTO cutting_settings (station, settings_json, settings_id, engine, received_at) "
               "VALUES (?,?,?,?,datetime('now','localtime'))", (istasyon, ham, g["settings_id"].strip()[:64], str(g.get("engine") or "")[:80]))


def ayarlar():
    """Bütün istasyonların son paketleri, son gönderen başta. Her satırda `paket` (sözlük) vardır."""
    out = []
    for r in db.query("SELECT rowid sira, * FROM cutting_settings ORDER BY rowid DESC"):
        try:
            r["paket"] = json.loads(r["settings_json"])
        except ValueError:
            continue
        if isinstance(r["paket"], dict):
            out.append(r)
    return out


def aktif_ayar(istasyon=""):
    """Optimizasyonda kullanılacak paket: yöneticinin seçtiği istasyonunki, seçilmemişse (ya da o istasyon yoksa) son gönderenin."""
    liste = ayarlar()
    return next((r for r in liste if r["station"] == istasyon), None) or (liste[0] if liste else None)


# ── iş kuyruğu ──────────────────────────────────────────────────────────
def _oldur(pid):
    """Yalnız bizim işçi sürecimizse öldürür (numara başka sürece geçmiş olabilir)."""
    if not pid:
        return
    try:
        with open(f"/proc/{int(pid)}/cmdline", "rb") as f:
            if b"ebat_isci.py" not in f.read():
                return
        os.kill(int(pid), signal.SIGKILL)
    except (OSError, ValueError):
        pass


def iptal(sahip):
    """Sahibin çalışan işlerini iptal eder; motor süreci öldürülür."""
    for j in db.query("SELECT id, pid FROM cutting_jobs WHERE sahip=? AND durum='calisiyor'", (sahip,)):
        db.execute("UPDATE cutting_jobs SET durum='iptal' WHERE id=? AND durum='calisiyor'", (j["id"],))
        _oldur(j["pid"])


def _is_durum(jid):
    r = db.one("SELECT durum FROM cutting_jobs WHERE id=?", (jid,))
    return r["durum"] if r else ""


def _bitir(jid, durum, hata=""):
    db.execute("UPDATE cutting_jobs SET durum=?, hata=?, pid=0 WHERE id=? AND durum='calisiyor'", (durum, hata[:200], jid))


def _is(jid, istek, kaydet):
    if not _KAPI.acquire(timeout=ZAMAN_ASIMI):
        return _bitir(jid, "hata", "sunucu meşgul")
    try:
        if _is_durum(jid) != "calisiyor":                     # sırada beklerken iptal edildi
            return

        def pid_yaz(p):
            db.execute("UPDATE cutting_jobs SET pid=? WHERE id=?", (p.pid, jid))
            if _is_durum(jid) != "calisiyor":                 # süreç başlarken iptal geldi
                p.kill()

        plan, motor, hata = calistir(istek, pid_yaz)
        if _is_durum(jid) != "calisiyor":
            return
        if hata:
            return _bitir(jid, "hata", hata)
        sonuc = kaydet(plan, motor)                           # → plan no ya da hata metni
        if isinstance(sonuc, str):
            return _bitir(jid, "hata", sonuc)
        db.execute("UPDATE cutting_jobs SET durum='bitti', plan_id=?, pid=0 WHERE id=? AND durum='calisiyor'", (sonuc, jid))
    except Exception:                                         # noqa: BLE001 — iş çökerse müşteri "yapılamadı" görür, sipariş plansız gidebilir
        log.exception("ebatlama işi çöktü")
        _bitir(jid, "hata", "iç hata")
    finally:
        _KAPI.release()


def baslat(sahip, anahtar, istek, kaydet):
    """Yeni optimizasyon işi. Sahibin önceki işi iptal edilir. → (iş no, '') ya da (0, 'hiz')."""
    simdi = time.time()
    db.execute("DELETE FROM cutting_jobs WHERE basladi<?", (simdi - 86400,))
    if db.one("SELECT COUNT(*) n FROM cutting_jobs WHERE sahip=? AND basladi>?", (sahip, simdi - 60))["n"] >= DAKIKA_LIMIT:
        return 0, "hiz"
    iptal(sahip)
    jid = db.execute("INSERT INTO cutting_jobs (sahip, anahtar, basladi) VALUES (?,?,?)", (sahip, anahtar, simdi))
    threading.Thread(target=_is, args=(jid, istek, kaydet), daemon=True).start()
    return jid, ""


def is_oku(sahip, jid):
    """İşin son durumu (yalnız sahibine). Web süreci yeniden başladıysa yarım kalan iş hataya çevrilir."""
    j = db.one("SELECT * FROM cutting_jobs WHERE id=? AND sahip=?", (jid, sahip))
    if j and j["durum"] == "calisiyor" and time.time() - j["basladi"] > 2 * ZAMAN_ASIMI + 30:
        _bitir(jid, "hata", "yarım kaldı")
        j["durum"] = "hata"
    return j


def son_is_hata(sahip, anahtar):
    """Bu liste için son optimizasyon hata verdiyse True: sipariş plansız gönderilebilir."""
    j = db.one("SELECT durum, basladi FROM cutting_jobs WHERE sahip=? AND anahtar=? ORDER BY id DESC LIMIT 1", (sahip, anahtar))
    return bool(j and j["durum"] == "hata" and time.time() - j["basladi"] < HATA_SURESI)


# ── plan saklama ────────────────────────────────────────────────────────
def plan_yaz(sahip, order_id, lines_hash, boards_hash, ayar, plan, motor):
    pid = db.execute("INSERT INTO cutting_plans (sahip, order_id, lines_hash, boards_hash, settings_id, engine, plan_json, settings_json) "
                     "VALUES (?,?,?,?,?,?,?,?)", (sahip, order_id, lines_hash, boards_hash, ayar["settings_id"], motor[:80],
                                                  json.dumps(plan, ensure_ascii=False), ayar["settings_json"]))
    # sahibin siparişe bağlanmamış eski planları: son 10 kalır
    db.execute("DELETE FROM cutting_plans WHERE sahip=? AND order_id=0 AND id NOT IN "
               "(SELECT id FROM cutting_plans WHERE sahip=? AND order_id=0 ORDER BY id DESC LIMIT 10)", (sahip, sahip))
    return pid


def plan_bul(sahip, lines_hash, boards_hash, settings_id):
    """Sahibin bu liste + levha + ayar için saklı planı (en yenisi) ya da None. Aynı liste yeniden optimize edilmez."""
    return db.one("SELECT * FROM cutting_plans WHERE sahip=? AND lines_hash=? AND boards_hash=? AND settings_id=? ORDER BY id DESC LIMIT 1",
                  (sahip, lines_hash, boards_hash, settings_id))


def plan_bagla(oid, p):
    """Planı siparişe bağlar. Plan başka siparişe bağlıysa (aynı liste iki kez gönderildi) kopyası bağlanır."""
    if p["order_id"] in (0, oid):
        db.execute("UPDATE cutting_plans SET order_id=? WHERE id=?", (oid, p["id"]))
        pid = p["id"]
    else:
        pid = db.execute("INSERT INTO cutting_plans (sahip, order_id, lines_hash, boards_hash, settings_id, engine, plan_json, settings_json, created_at) "
                         "VALUES (?,?,?,?,?,?,?,?,?)", (p["sahip"], oid, p["lines_hash"], p["boards_hash"], p["settings_id"], p["engine"],
                                                        p["plan_json"], p["settings_json"], p["created_at"]))
    db.execute("DELETE FROM cutting_plans WHERE order_id=? AND id<>?", (oid, pid))
    db.execute("UPDATE cutting_orders SET plan_id=? WHERE id=?", (pid, oid))
    return pid


def plan_coz(p):
    try:
        plan = json.loads(p["plan_json"])
    except (ValueError, TypeError):
        return None
    return plan if plan_saglam(plan) else None


def plan_hatalari(plan):
    """Dizilemeyen satırlar (errors): bunlar düzeltilmeden sipariş gönderilemez."""
    return [f"{e.get('line_no')}. satır: {NEDEN.get(e.get('reason'), 'dizilemedi')}" for e in plan.get("errors") or [] if isinstance(e, dict)]


def _n(v, varsayilan=0.0):
    try:
        v = float(v)
        return v if math.isfinite(v) else varsayilan
    except (TypeError, ValueError):
        return varsayilan


def gorunum(p, yonetici=False):
    """Plan → ekranda gösterilecek veri. Müşteriye atölye ayarı (testere, kademe, paket, kesim sayısı), motor sürümü ve
    ayar kimliği gitmez; kırpma yalnız çizimdeki taralı şerit için sayı olarak gider."""
    plan = plan_coz(p)
    if plan is None:
        return None
    try:
        ayar = json.loads(p["settings_json"] or "{}")
    except ValueError:
        ayar = {}
    out = {"id": p["id"], "kirpma": max(0.0, _n(ayar.get("trim_mm"))) if isinstance(ayar, dict) else 0.0, "malzemeler": [],
           "sigmayan": [{"no": str(u.get("line_no")), "adet": int(_n(u.get("qty"))), "neden": NEDEN.get(u.get("reason"), "yerleşmedi")}
                        for u in plan.get("unplaced") or [] if isinstance(u, dict)],
           "hatalar": [{"no": str(e.get("line_no")), "neden": NEDEN.get(e.get("reason"), "dizilemedi")} for e in plan.get("errors") or [] if isinstance(e, dict)]}
    for m in plan["materials"]:
        g = {"malzeme": str(m.get("material") or ""), "kalinlik": _n(m.get("thickness_mm")), "boy": _n(m.get("board_length_mm")),
             "en": _n(m.get("board_width_mm")), "levha": int(_n(m.get("boards"))), "desen": int(_n(m.get("patterns"))),
             "fire": _n(m.get("waste_pct")), "parca": int(_n(m.get("parts"))), "parca_m2": _n(m.get("parts_m2")), "levha_m2": _n(m.get("boards_m2")),
             "desenler": [{"tekrar": int(_n(l.get("repeat"), 1)), "doluluk": _n(l.get("fill_pct")),
                           "parcalar": [[str(q.get("line_no")), _n(q.get("x")), _n(q.get("y")), _n(q.get("length")), _n(q.get("width")),
                                         1 if q.get("rotated") else 0] for q in l["parts"]]} for l in m["layouts"]]}
        if yonetici:
            g.update(kesim=int(_n(m.get("cuts"))), paket=int(_n(m.get("book"))))
        out["malzemeler"].append(g)
    t = plan.get("totals") if isinstance(plan.get("totals"), dict) else {}
    out["toplam"] = {"levha": int(_n(t.get("boards"))), "desen": int(_n(t.get("patterns"))), "parca": int(_n(t.get("parts"))),
                     "parca_m2": _n(t.get("parts_m2")), "levha_m2": _n(t.get("boards_m2")), "fire": _n(t.get("waste_pct")),
                     **({"kesim": int(_n(t.get("cuts")))} if yonetici else {})}
    return out
