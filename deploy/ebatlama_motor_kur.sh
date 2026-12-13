#!/usr/bin/env bash
#
# Online Ebatlama — TitaniumCam kesim motorunu (optimizasyon) kurar / günceller.
#
# Motor kodu GİZLİDİR ve bu (herkese açık) repoda TUTULMAZ. Üç dosyayı sunucuya kendin kopyalarsın:
#   ebatlama_servis.py  ebatlama_opt.py  ebatlama_ptx.py
# Bu betik onları repo DIŞINDAKİ /opt/ebatlama_motor'a koyar, numpy'yi kurar ve belgedeki örnek işi çalıştırır.
# Ayrı servis ya da port yoktur: site her optimizasyonu kısa ömürlü ayrı bir süreçte çalıştırır (ebat_isci.py).
#
# Kullanım (sunucuda, root):
#   bash /opt/titaniumcam/Teklif/deploy/ebatlama_motor_kur.sh /root/ebatlama        # üç dosyanın durduğu klasör ya da .zip
#
set -euo pipefail

KAYNAK="${1:-}"
MOTOR=/opt/ebatlama_motor
APP_SUB=/opt/titaniumcam/Teklif/titaniumcam
DOSYALAR="ebatlama_servis.py ebatlama_opt.py ebatlama_ptx.py"

[ -n "$KAYNAK" ] && [ -e "$KAYNAK" ] || { echo "Kullanım: bash $0 /yol/klasör-ya-da-zip"; exit 1; }
[ -x "$APP_SUB/venv/bin/python" ] || { echo "Önce siteyi kur (setup_titaniumcam.sh)"; exit 1; }

echo ">>> [1/3] Motor dosyaları: $MOTOR"
TMP=""
if [ -f "$KAYNAK" ]; then
    command -v unzip >/dev/null || apt-get install -y unzip
    TMP=$(mktemp -d)
    unzip -q "$KAYNAK" -d "$TMP"
    KAYNAK=$(dirname "$(find "$TMP" -name ebatlama_servis.py | head -1)")
fi
for d in $DOSYALAR; do
    [ -f "$KAYNAK/$d" ] || { echo "Bulunamadı: $KAYNAK/$d"; exit 1; }
done
mkdir -p "$MOTOR"
for d in $DOSYALAR; do cp "$KAYNAK/$d" "$MOTOR/$d"; done
find "$MOTOR" -name __pycache__ -prune -exec rm -rf {} +
chmod 700 "$MOTOR"; chmod 600 "$MOTOR"/*.py
[ -n "$TMP" ] && rm -rf "$TMP"

echo ">>> [2/3] numpy"
"$APP_SUB/venv/bin/pip" install -q numpy

echo ">>> [3/3] Kontrol: belgedeki örnek iş (bölüm 6.1)"
cd "$APP_SUB"
EBATLAMA_MOTOR_DIR="$MOTOR" "$APP_SUB/venv/bin/python" - <<'PY'
import json, sys
import ebat_plan as EP
print("motor sürümü:", EP.motor_surumu() or "OKUNAMADI")
ayar = {"schema": 1, "engine": "titaniumcam-ebatlama/2026.12.13", "station": "CNC-1", "settings_id": "7b5b0e99975bfc49", "priority": "fire",
        "kerf_mm": 4.4, "trim_mm": 10.0, "levels": 3, "board_rotation": True, "book_height_mm": 70.0, "book_sheets": 0, "machine": "gabbiani"}
def satir(no, ad, mal, boy, en, adet):
    return {"line_no": str(no), "name": ad, "material": mal, "thickness_mm": 18, "length_mm": boy, "width_mm": en, "qty": adet, "grain_locked": None}
istek = {"settings": ayar,
         "boards": [{"material": "Beyaz", "thickness_mm": 18, "length_mm": 2800, "width_mm": 2070, "grain": False, "stock": 25},
                    {"material": "Meşe", "thickness_mm": 18, "length_mm": 2800, "width_mm": 2070, "grain": True, "stock": None}],
         "lines": [satir(1, "Yan", "Beyaz", 720, 560, 4), satir(2, "Raf", "Beyaz", 764, 540, 2), satir(3, "Kapak", "Meşe", 716, 396, 2),
                   satir(4, "Dikme", "Beyaz", 2900, 100, 1), satir(5, "Tabla", "Ceviz", 1200, 600, 1)]}
plan, motor, hata = EP.calistir(istek)
if hata:
    sys.exit("HATA: motor çalışmadı (" + hata + "). Ayrıntı için: journalctl -u titaniumcam ya da betiği yeniden çalıştırın.")
t = plan.get("totals", {})
print("sonuç  :", t.get("boards"), "levha · fire %", t.get("waste_pct"), "· sığmayan:", [u.get("line_no") for u in plan.get("unplaced", [])],
      "· levhası yok:", [e.get("line_no") for e in plan.get("errors", [])])
print("beklenen: 2 levha · fire % 74.08 · sığmayan: ['4'] · levhası yok: ['5']")
with open("/tmp/ebatlama_o04_plan.json", "w", encoding="utf-8") as f:
    json.dump(plan, f, ensure_ascii=False, indent=1)
print("plan JSON'u: /tmp/ebatlama_o04_plan.json")
PY
echo ""
echo "Kurulum bitti. Yönetici → Ebatlama → Malzemeler ve bantlar → Optimizasyon bölümünden açın."
echo "Gerçek motorla kabul testi: cd $APP_SUB && EBATLAMA_GERCEK_MOTOR=$MOTOR venv/bin/python -m pytest tests/test_ebat_opt.py -v"
