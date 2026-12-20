# Dil seçimi (Türkçe / İngilizce)

Müşterinin gördüğü sayfalarda (mağaza, dolap tasarımı, ölçüye kesim, sepet, siparişler, giriş / kayıt,
yasal sayfalar, koltuk, stand, karekodla parça görünümü) sağ üstte **TR | EN** seçici vardır.
Seçim `dil` çerezinde bir yıl saklanır; varsayılan Türkçedir. Yönetim paneli Türkçe kalır.

## Nasıl çalışır

- Sayfalar sunucuda her zaman Türkçe üretilir. `dil=en` çerezi varsa sayfanın başına iki betik eklenir
  (`templates/_dil.html`): `static/dil_en.js` (sözlük) ve `static/dil.js` (çevirici).
- Çevirici görünen metinleri ve `placeholder`, `title`, `aria-label`, `alt` özniteliklerini sözlükten
  çevirir; sonradan eklenen içeriği (liste, uyarı, `alert` / `confirm`) de izler.
- **Sözlükte olmayan metin Türkçe kalır.** Yöneticinin girdiği ürün adı, açıklama, malzeme adı gibi
  içerikler bu yüzden çevrilmez (sözlükte karşılığı varsa çevrilir).
- Çevrilmeyenler: sayı ve para biçimi, e-postalar, indirilen dosyalar (PDF, Excel), yönetim paneli.
- Bir bölümün çevrilmesi istenmiyorsa etiketine `translate="no"` yazılır.

## Sözlüğe metin eklemek

`static/dil_en.js` elle düzenlenir.

- `s` bölümü: `"Türkçe metin": "English text",` — anahtar, baştaki simge ve sondaki noktalama
  olmadan yazılır (`"Kaydedildi"` hem `✓ Kaydedildi` hem `Kaydedildi.` için geçerlidir).
- `p` bölümü: içinde değişen değer olan metinler için `["düzenli ifade", "çeviri"]`. Çeviride `⟦1⟧`
  yakalanan değeri olduğu gibi, `⟦#1⟧` çevirerek yazar.
- ` · `, ` — `, ` | ` ile ayrılmış metinler parça parça da çevrilir.

Müşteri şablonuna yeni Türkçe metin eklendiğinde `python3 -m pytest tests/test_dil.py` karşılığı
olmayanları listeler. Tarayıcıda İngilizce modda konsola `__dilEksik` yazmak, o sayfada çevrilemeyen
metinleri gösterir.

## Yeni dil

`dil.py` içindeki `DILLER` listesine kod eklenir, `static/dil_<kod>.js` sözlüğü yazılır ve
`templates/_dil.html` ile seçici (`templates/magaza_base.html`) o dile göre genişletilir.
