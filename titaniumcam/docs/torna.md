# Torna

Yönetim menüsünde **Diğer bölümler → Torna** (`/titaniumcam/torna`). Yalnız yöneticiye açıktır.

Akış: DXF kesiti yükle → eksen ve profil bulunur → 3B parça önizlemesi → takım yolu simülasyonu → NC kodu.

| Dosya | İş |
|---|---|
| `torna.py` | Saf hesap: `dxf_oku`, `profil_cikar`, `takim_yolu`, `nc_yaz`, `benzet` |
| `routers/torna.py` | Kayıt (`torna_is` tablosu), sayfalar, NC indirme |
| `templates/torna.html`, `templates/torna_is.html` | İş listesi; çalışma sayfası (3B, simülasyon, ayarlar) |
| `tests/test_torna.py` | DXF, profil, takım yolu denetimi, NC geri okuma, sayfalar |

## Çizim

- ASCII DXF, en çok 5 MB. Okunan öğeler: LINE, ARC, CIRCLE, LWPOLYLINE, POLYLINE, SPLINE, ELLIPSE.
  Yazı, ölçü, tarama ve bloklar (INSERT) okunmaz; blok varsa çizim patlatılıp yeniden kaydedilmelidir.
- Profil, çizimin **dış zarfıdır** (her noktada eksene en uzak çizgi). Yarım kesit, tam kesit, kapalı kontur ve
  eksen çizgisi aynı sonucu verir. Parçaya ait olmayan çizgiler (ölçü, çerçeve) katmanından kapatılır.
- Eksen sırasıyla şunlardan bulunur: CENTER çizgi tipli / adı "eksen, merkez, center, axis" içeren katmandaki çizgi →
  çizimin sıfır hizası → simetri ekseni (tam kesit) → düz alt ya da üst kenar. Bulunan kural sayfada yazar;
  yanlışsa "Eksenin yeri" ayarından değiştirilir.
- Takımın çap yönünden giremeyeceği iç oyuklar (alttan kesme) profilde yer almaz.

## Takım ve takım yolu

- İç koordinat: z = 0 ayna tarafı, z = boy punta (serbest uç); x yarıçap; mm.
- Takım: uç yarıçapı + iki yan açı (dikeyden; 0 = dik yan). Uç yolu, takımın hiçbir noktası profile girmeyecek
  şekilde hesaplanır. Takımın sığmadığı yerde malzeme kalır; en büyük kalınlık özet ve uyarıda gösterilir.
- Sıra: kaba pasolar (eksene paralel, punta → ayna; çukurlarda önceki pasonun 1 mm üstüne hızlı inip ilerlemeyle
  dalar) → yarı finiş (finiş payı kadar dışarıdan profil boyunca) → finiş.
- Hızlı hareketler kütüğün dışındaki güvenli çapta yapılır.
- Hesap adımı 400 mm'ye kadar 0,01 mm'dir (daha uzun parçada boy / 40 000).

`benzet`, üretilen yolu kütük üzerinde yürütür; testler bununla hızlı hareketin malzemeye girmediğini ve profilin
oyulmadığını denetler. Tarayıcıdaki simülasyon aynı kuralı kendi içinde uygular.

## NC biçimi

Ayarlar çalışma sayfasında "NC biçimi" altındadır: çap / yarıçap, boyuna sıfır (punta ya da ayna ucu), eksen harfleri
ve yönleri, ondalık basamak, satır numarası, açıklama satırları, başlık ve bitiş satırları (`{devir}`, `{ad}`).
Çıktı yalnız G00 / G01 hareketleridir (yaylar doğru parçalarına bölünür; hassasiyet "Eğri hassasiyeti").

"Takım, kesme ve NC ayarlarını varsayılan yap" düğmesi bu değerleri `kabin_ayar` tablosunda `torna` anahtarına yazar;
yeni yüklenen işler onlarla başlar. Çizime özgü ayarlar (eksen, birim, katmanlar, kütük çapı) işle birlikte kalır.

## Bilinen sınırlar

- Tek takım; takım değiştirme, alın tornalama, kesme (parting), diş ve delik yok.
- Takım yarıçap telafisi (G41 / G42) kullanılmaz; telafi yazılımda yapılır, kod ucun en alt noktasının yoludur.
- Puntanın ve aynanın çarpma denetimi yoktur; yalnız "ayna payı" aşılırsa uyarı verilir.
