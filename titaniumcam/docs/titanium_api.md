# TitaniumCam API — Online Kabin siparişleri

TitaniumCam, web sitesinde **onaylanmış** dolap siparişlerini bu API ile çeker, "aldım" der ve üretim durumunu bildirir.

- **Adres:** `https://kapak.ersanmakina.net/api/titanium/v1`
- **Yalnız HTTPS.** HTTP isteği `403` alır.
- **Başlıklar (her istekte):**
  - `Authorization: Bearer <anahtar>` — yönetici panelinde **Kabin Siparişleri → 🔑 TitaniumCam API** ekranında üretilir. Anahtar yalnız oluşturulurken bir kez gösterilir; sunucuda yalnız SHA-256 özeti durur. İptal edilen anahtar `401` alır.
  - `X-Titanium-Station: CNC-1` — istasyon adı.
- **Hız sınırı:** anahtar başına dakikada 120 istek; aşılırsa `429`.
- **Hata biçimi:** `{"ok": false, "error": "mesaj"}` (claim çakışmasında ek olarak `"claimed_by"`).
- **Saatler:** ISO 8601, Türkiye saati (`+03:00`).

| Kod | Anlamı |
|---|---|
| 200 | Tamam |
| 400 | Geçersiz istek (JSON, `status` değeri, eksik `station`) |
| 401 | Anahtar yok, yanlış ya da iptal |
| 403 | HTTPS değil ya da anahtarın kabin izni yok |
| 404 | Sipariş yok ya da onaylı değil |
| 409 | Sipariş başka istasyonda |
| 429 | Dakikada 120 istek aşıldı |

## GET /cabinet-orders

`?status=approved&unclaimed=1&station=CNC-1`

Onaylı ve alınmamış siparişler, eskiden yeniye. `unclaimed=0&station=CNC-1` verilirse bu istasyonun aldıkları da gelir.

```json
{"orders": [
  {"id": "K-12", "order_no": "KB100012", "customer": "MÜŞTERİ ADI", "project": "PROJE",
   "approved_at": "2026-11-01T14:03:00+03:00", "note": "",
   "claimed_by": null, "production_status": null, "changed_after_claim": false,
   "lines": [
     {"line_no": 1, "cabinet_no": "K-1", "name": "Alt Dolap", "qty": 2,
      "width_mm": 800.0, "height_mm": 860.0, "depth_mm": 560.0,
      "engine_version": "9e3358582431", "definitions_version": "6dba5d0644dd", "note": "",
      "tkabin": {"format": "tkabin", "schema": 1, "kabin": {"...": "...", "adet": 2}}}
   ]}
]}
```

- `tkabin` TitaniumCam'in kendi `.tkabin` biçimidir; olduğu gibi **Kabin → Dosya → Aç** ile açılabilir.
- `tkabin.kabin.adet` her zaman `qty` ile aynıdır. Ölçüler sayıdır. `tkabin.kabin.uid` satır başına tekildir.
- `engine_version` / `definitions_version`: siparişin donduruldüğü motor ve tanım dosyası sürümü (dosya özetinin ilk 12 karakteri).

- `stands`: siparişte fuar standı varsa standın bilgisi (yoksa `[]`). Standın kabin modülleri (banko, raf, dolap)
  normal `lines` satırlarıdır; satır `note`u `"Fuar standı #ID modülü"` olur. Kabin olmayan kalemler (duvar paneli,
  zemin, spot aydınlatma, grafik) yalnız burada ve sipariş `note`unda yazılıdır:

```json
"stands": [{"id": 7, "tip": "Köşe stand (iki cephe açık)",
  "girdi": {"en": 6000, "derinlik": 4000, "yukseklik": 3000, "acik": ["on", "sol"], "sektor": "Kozmetik"},
  "alternatif": {"ad": "Klasik", "konsept": "...",
    "moduller": [{"tip": "banko", "ad": "Karşılama bankosu", "en": 1600, "boy": 1050, "derinlik": 600,
                  "x": 2200, "y": 3100, "yon": "arka"}],
    "ekstralar": [{"kod": "duvar", "ad": "Duvar paneli", "miktar": 30.0, "birim": "m²",
                   "detay": "Arka duvar 6 × 3 m, Sağ duvar 4 × 3 m", "birim_fiyat": 450.0, "tutar": 13500.0}]},
  "fiyat": {"kabin": 0, "ekstra": 13500.0, "toplam": 13500.0, "goster": false},
  "ozet": "FUAR STANDI #7 — Klasik\n..."}]
```

  Plan koordinatı mm: `x` soldan, `y` arka kenardan öne; `yon` modülün yüzünün baktığı taraf (`on` = koridor).
  Donatılar (TV, masa, sandalye, berjer, depo odası…) `ekstralar` içinde `kod: "don:<katalog kodu>"`, `birim: "adet"`
  satırlarıdır; yerleşimleri `alternatif.donatilar` (set → parçalar) içindedir. Bunlar da üretilmez, bilgi / fiyat kalemidir.
  Stand yapısı `girdi.yapi`: `truss` / `banner` (ekstralarda `truss` m, `banner` adet), `ikram` (ikram tezgâhı normal
  kabin satırıdır), `logo`. `logo` doluysa müşterinin yüklediği dosya `logo` alanındaki yoldan (site adresine göre, ör.
  `https://SITE/stand/logo/<ad>.png`) indirilir; baskı / grafik için kullanılır.

- `extra_panels`: müşterinin dolapların yanında istediği ölçülü ek parçalar (yoksa `[]`). Kabin değildir; `lines`
  içinde yer almaz. Yalnız ek parçadan oluşan siparişte `lines` boş olabilir. Okunur liste sipariş `note`unda da yazar.

```json
"extra_panels": [{"name": "Raf", "qty": 2, "length_mm": 1000.0, "width_mm": 500.0,
  "material": "MDF18", "material_name": "MDF Beyaz", "thickness_mm": 18.0,
  "edge_band": {"ust": true, "alt": false, "sol": true, "sag": false}, "band_code": "PVC1", "hinges_per_piece": 0, "project": "Çocuk odası", "note": ""}]
```

  `length_mm` boy (damar yönü), `width_mm` en. Kenarlar: `ust` / `alt` kenarın uzunluğu en, `sol` / `sag` kenarın
  uzunluğu boydur. `band_code` yalnız bantlı kenar varsa doludur. `hinges_per_piece`: müşteri parçayı kapak olarak
  kullanacaksa parça başına istenen menteşe sayısı (0 = yok); yeri belirtilmez, firma müşteriyle netleştirir.
  `project`: müşterinin "Ölçüye kesim" sayfasında verdiği proje adı (tek eklenen parçada boş). `band_code`, yöneticinin
  web'de tanımladığı bir bant adı da olabilir (ör. `PVC 0,80 mm`); TitaniumCam tanımındaki kodla eşleşmeyebilir.

- `cutting`: sipariş verilirken hesaplanan tahmini kesim özeti (hesaplanamadıysa `null`). Müşterinin seçtiği levha ve
  desen yönüyle: `sheets` (malzeme başına `sheet_count`, `sheet` ölçüsü, `grain`: `suyuna` | `sofrasina` | `serbest`,
  `waste_pct`), `edge_band_m` (bant başına metre), `hardware` (donatı adetleri), `minifix`, `holes`, `parts`.
  Bilgi amaçlıdır; üretimdeki gerçek optimizasyon TitaniumCam / ebatlama makinesindedir.

`GET /cabinet-orders/{id}` tek siparişi aynı biçimde döner.

## POST /cabinet-orders/{id}/claim

```json
{"station": "CNC-1", "app": "TitaniumCam", "version": "2.0"}
```

- İlk alan: `200 {"ok": true, "id": "K-12", "claimed_by": "CNC-1", "claimed_at": "..."}`
- Aynı istasyon tekrar: `200`
- Başka istasyon: `409 {"ok": false, "error": "Başka istasyon aldı", "claimed_by": "CNC-1"}`
- Sipariş yok ya da onaysız: `404`

Alma işlemi tek bir veritabanı ifadesiyle yapılır; iki istasyon aynı anda isterse biri `200`, diğeri `409` alır.

## POST /cabinet-orders/{id}/status

```json
{"station": "CNC-1", "status": "in_production", "note": ""}
```

`status`: `nested`, `in_production`, `done`, `released`. Yalnız siparişi alan istasyon değiştirebilir (yoksa `409`).
`released` siparişi havuza geri koyar: alındı işareti silinir, sipariş yeniden listelenir.

## Yönetici tarafı

- Sipariş ekranında `claimed_by` ve üretim durumu görünür; **Havuza geri al** düğmesi vardır.
- Havuza alınmış siparişin satırı yönetici tarafından değişirse alındı işareti silinmez, sipariş `changed_after_claim: true` olur ve panelde "üretimdeki sipariş değişti" uyarısı çıkar.

## Örnek (curl)

```bash
A="Authorization: Bearer tc_..."; S="X-Titanium-Station: CNC-1"; U=https://kapak.ersanmakina.net/api/titanium/v1
curl -s -H "$A" -H "$S" "$U/cabinet-orders?status=approved&unclaimed=1&station=CNC-1"
curl -s -H "$A" -H "$S" -H "Content-Type: application/json" -d '{"station":"CNC-1","app":"TitaniumCam","version":"2.0"}' $U/cabinet-orders/K-12/claim
curl -s -H "$A" -H "$S" -H "Content-Type: application/json" -d '{"station":"CNC-1","status":"in_production"}' $U/cabinet-orders/K-12/status
```

## Örnek (Python, TitaniumCam tarafı)

```python
import json, urllib.request
U = "https://kapak.ersanmakina.net/api/titanium/v1"
H = {"Authorization": "Bearer tc_...", "X-Titanium-Station": "CNC-1", "Content-Type": "application/json"}

def istek(yol, govde=None):
    r = urllib.request.Request(U + yol, headers=H, method="POST" if govde else "GET",
                               data=json.dumps(govde).encode() if govde else None)
    return json.load(urllib.request.urlopen(r, timeout=20))

for s in istek("/cabinet-orders?status=approved&unclaimed=1&station=CNC-1")["orders"]:
    istek(f"/cabinet-orders/{s['id']}/claim", {"station": "CNC-1", "app": "TitaniumCam", "version": "2.0"})
    for satir in s["lines"]:
        with open(f"{s['order_no']}_{satir['line_no']}.tkabin", "w", encoding="utf-8") as f:
            json.dump(satir["tkabin"], f, ensure_ascii=False, indent=1)   # Kabin → Dosya → Aç
```

API yalnız kabin (dolap) siparişlerini taşır.

# Online ebatlama — kesim siparişleri

Müşteri `/magaza/ebat` sayfasında kesim listesini girer (ya da Excel yükler), yönetici `/titaniumcam/ebat` sayfasında onaylar,
TitaniumCam Ebatlama sayfası onaylı siparişleri buradan çeker. Optimizasyon ve makine dosyası TitaniumCam'de kalır.

Anahtar: Yönetici → TitaniumCam API. Anahtarda **kesim** izni olmalı; her atölye bilgisayarına ayrı anahtar verin
("aynı istasyon" = aynı anahtar + aynı istasyon adı). Hata gövdesi her zaman JSON nesnesidir: `{"error": "..."}`.

| Uç | Açıklama |
|---|---|
| `GET /ping` | `{"ok": true, "server": "..."}` — geçerli her anahtar |
| `GET /cutting-orders?status=approved&unclaimed=1&station=CNC-1` | Onaylı ve alınmamış siparişler, onay zamanına göre eskiden yeniye (en çok 200) |
| `POST /cutting-orders/{id}/claim` | `{"station","app","version"}` → 200 alındı / 409 başka istasyon / 404 yok, iptal, onaysız / 400 `station required` |
| `POST /cutting-orders/{id}/status` | `{"station","status","note"}` — `nested`, `in_production`, `done`, `released` (havuza geri), `rejected` (not zorunlu) |
| `GET /cutting-materials?station=CNC-1` | Levha (stok adediyle) ve bant listesi; yalnız okuma, sayfalama yok (aşağıda) |

Sipariş kimliği `E-<numara>` biçimindedir ve değişmez. Satırda `material` / `thickness_mm` yalnız siparişinkinden farklıysa,
`grain_locked` yalnız müşteri seçtiyse yer alır. Onaylı ama alınmamış sipariş yönetici tarafından değiştirilirse onay kalkar
(yeniden onaylanana kadar `claim` 404 döner).

## Örnek (curl)

```bash
S=https://<SITE>/api/titanium/v1; K=<ANAHTAR>
curl -s -H "Authorization: Bearer $K" -H "X-Titanium-Station: CNC-1" "$S/ping"
curl -s -H "Authorization: Bearer $K" -H "X-Titanium-Station: CNC-1" "$S/cutting-orders?status=approved&unclaimed=1&station=CNC-1"
curl -s -X POST -H "Authorization: Bearer $K" -H "X-Titanium-Station: CNC-1" -H "Content-Type: application/json; charset=utf-8" \
     -d '{"station": "CNC-1", "app": "TitaniumCam", "version": "2.0"}' "$S/cutting-orders/E-1/claim"
curl -s -X POST -H "Authorization: Bearer $K" -H "X-Titanium-Station: CNC-1" -H "Content-Type: application/json; charset=utf-8" \
     -d '{"station": "CNC-1", "status": "released", "note": ""}' "$S/cutting-orders/E-1/status"
```

## Levha ve bant stoğu — `GET /cutting-materials`

TitaniumCam, Ebatlama → *Levhalar ve bantlar* penceresini bu listeden doldurur (Ebatlama sayfası açıkken 5 dakikada bir, ya da
*Online'dan güncelle* ile). Kaynak web'dir: buradaki ölçü ve stok atölyedekinin üstüne yazılır. Anahtarda **kesim** izni yeter.

Liste Yönetici → Kesim siparişleri → **Malzemeler ve bantlar** sayfasında tutulur; müşterinin sipariş formundaki malzeme ve bant
seçimi de aynı listeden gelir (`material` metni iki yerde birebir aynıdır).

- **Yayın varsayılan olarak kapalıdır.** Sayfanın altındaki *TitaniumCam'e yayın* bölümünden levha ve bant için ayrı ayrı açılır.
  Kapalı türün anahtarı (`sheets` / `edge_bands`) cevapta hiç yer almaz: atölyedeki o liste değişmez. Açık ama boş tür `[]` gider.
- **Stok elle girilir** (sayfadaki *Stok (adet)* sütunu; boş = sınırsız → `"stock": null`). Site stoğu kendisi düşmez; TitaniumCam de
  kesilen levhayı bildirmez. Sayım yaptıkça adet sayfadan güncellenir.
- **Kimlik kalıcıdır:** `S-<n>` / `B-<n>` satırın veritabanı numarasıdır. Satır yerinde güncellenir, silinen numara yeniden verilmez;
  silinip aynı içerikle yeniden yazılan satır eski kimliğini alır.
- "Müşteriye açık: hayır" satır da yayınlanır (`active` alanı gönderilmez); atölyeden kalkması için satır silinir.
- `price_m2` yalnız fiyat girildiyse (m² fiyatı boş ama levha fiyatı doluysa levha fiyatının m² karşılığı), `price_m` yalnız sıfırdan büyükse, `glue_m` yalnız girildiyse gönderilir (gönderilmeyen alan
  atölyede olduğu gibi kalır). Bantta `description`, `thickness_mm`, `height_mm`, `color` her zaman gönderilir.
- Hız sınırı: istasyon başına dakikada 10 istek (aşılırsa 429 JSON). Tek depo vardır; bütün istasyonlar aynı listeyi alır.
- Aynı liste yönetici sayfasından CSV olarak da iner (*CSV indir*; TitaniumCam → Levhalar ve bantlar → İçe al biçimi).
  *CSV yükle* aynı biçimi (ve TitaniumCam'in *Dışa aktar* dosyasını) geri okur: ayraç `;` `,` ya da sekme, UTF-8 ya da Windows-1254,
  başlık Türkçe / İngilizce / JSON alan adı. Satırlar tabloya işlenir, **Kaydet**'e basılınca saklanır. *Birleştir*: dosyadaki satır
  günceller / ekler; *Değiştir*: dosyada olmayan satırlar silinir. Bozuk satır atlanır ve satır numarasıyla gösterilir.

```bash
curl -s -H "Authorization: Bearer $K" -H "X-Titanium-Station: CNC-1" -H "Accept: application/json" "$S/cutting-materials?station=CNC-1"
```

Örnek cevap (veriler uydurmadır):

```json
{"updated_at": "2026-12-13T10:00:00+03:00",
 "sheets": [
  {"id": "S-1", "material": "Beyaz", "thickness_mm": 18, "length_mm": 2800, "width_mm": 2070, "stock": 25, "grain": false, "price_m2": 245.5},
  {"id": "S-2", "material": "Antrasit", "thickness_mm": 18, "length_mm": 3660, "width_mm": 1830, "stock": 12, "grain": true, "price_m2": 310},
  {"id": "S-3", "material": "Ceviz Kaplama", "thickness_mm": 8, "length_mm": 2800, "width_mm": 2070, "stock": null, "grain": false}],
 "edge_bands": [
  {"id": "B-1", "code": "0.8", "description": "Beyaz 0.8", "thickness_mm": 0.8, "height_mm": 22, "color": "Beyaz", "price_m": 2.1, "glue_m": 0.2},
  {"id": "B-2", "code": "1", "description": "Beyaz 1", "thickness_mm": 1, "height_mm": 22, "color": "Beyaz", "price_m": 2.6}]}
```

## Güvenlik duvarı

Site Cloudflare ya da benzeri bir duvarın arkasındaysa `/api/titanium/v1/*` yolu için tarayıcı sınamaları (Browser Integrity
Check, Bot Fight Mode, JS / Managed Challenge) atlanmalıdır; TitaniumCam tarayıcı değildir. Bu kural sitenin panelinden elle
yazılır; uygulama bunu yapamaz. Hız sınırı uygulamadadır (anahtar başına dakikada 120 istek, aşılırsa 429 JSON).
