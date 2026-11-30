"""Koltuk fotoğrafından iskelet parametrelerini tahmin eder (Claude, görsel girdi).

Tek fotoğraftan kesin ölçü çıkmaz: model yalnız biçimi ve oranları tahmin eder; boy kullanıcıdan gelir,
sonuç ekranda düzeltilir. Anahtar yoksa ya da çağrı başarısızsa varsayılan hilal ölçüleri kullanılır.
"""
import base64
import json
import logging

import stand as S

log = logging.getLogger("koltuk")

_SEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["form", "ok_orani", "asimetri", "derinlik_orani", "sirt_yuk_orani", "oturum_yuk_mm",
                 "sirt_kalinlik_mm", "kol_kalinlik_mm", "aciklama"],
    "properties": {
        "form": {"type": "string", "enum": ["hilal", "bobrek", "duz"]},
        "ok_orani": {"type": "number"}, "asimetri": {"type": "number"},
        "derinlik_orani": {"type": "number"}, "sirt_yuk_orani": {"type": "number"},
        "oturum_yuk_mm": {"type": "number"}, "sirt_kalinlik_mm": {"type": "number"},
        "kol_kalinlik_mm": {"type": "number"}, "aciklama": {"type": "string"}},
}

_SISTEM = """Sen döşemeli mobilya (koltuk) iskeleti tasarlayan bir ustasın. Sana bir koltuk fotoğrafı ve koltuğun uçtan uca
boyu verilecek. Fotoğraftan koltuğun ÜSTTEN görünüşteki biçimini ve oranlarını tahmin et; kesin ölçü uydurma, tipik döşemeli
koltuk ölçüleriyle tutarlı kal.

Alanlar:
- form: hilal (simetrik kavisli), bobrek (asimetrik kavisli), duz (kavissiz).
- ok_orani: üstten bakışta koltuğun ortasından geçen eğrinin kavis derinliği / boy (düz 0; hafif kavis 0.08–0.15; belirgin hilal
  0.18–0.30). Sırt kavisin dış (dışbükey) tarafındaysa pozitif, iç tarafındaysa negatif.
- asimetri: kavisin tepe noktası ortadaysa 0; sola kaymışsa negatif, sağa kaymışsa pozitif (-100..100).
- derinlik_orani: sırt dahil toplam derinlik / boy (tipik 0.28–0.40).
- sirt_yuk_orani: yerden sırt üstüne yükseklik / boy (tipik 0.22–0.30).
- oturum_yuk_mm: yerden oturum üstü (tipik 400–450). sirt_kalinlik_mm: sırtın kalınlığı (tipik 180–280).
  kol_kalinlik_mm: uçlardaki kolun kalınlığı (tipik 180–320).
- aciklama: 1–2 cümle Türkçe; ne gördüğün ve hangi ölçüden emin olmadığın."""


async def tahmin(foto, medya, boy, yukseklik, anahtar):
    """Döner: (parametre sözlüğü, açıklama). Hata: istisna (çağıran varsayılana düşer)."""
    import anthropic
    client = anthropic.AsyncAnthropic(api_key=anahtar, timeout=90.0, max_retries=1)
    metin = f"Koltuğun uçtan uca boyu: {boy:g} mm."
    if yukseklik:
        metin += f" Sırt yüksekliği (yerden): {yukseklik:g} mm."
    r = await client.beta.messages.create(
        model=S.MODEL, max_tokens=4000,
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": _SEMA}},
        system=_SISTEM,
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": medya, "data": base64.b64encode(foto).decode()}},
            {"type": "text", "text": metin}]}],
    )
    if r.stop_reason in ("refusal", "max_tokens"):
        raise RuntimeError("Yapay zekâ cevap vermedi")
    return parametreye(json.loads(next(b.text for b in r.content if b.type == "text")), boy, yukseklik)


def parametreye(t, boy, yukseklik=0):
    """Tahmin oranları → iskelet parametreleri (sınırlar koltuk.parametre_dogrula'da uygulanır)."""
    kis = lambda v, a, b: max(a, min(b, float(v)))      # noqa: E731
    ok = 0.0 if t.get("form") == "duz" else kis(t.get("ok_orani", 0.2), -0.4, 0.4) * boy
    p = {"boy": boy, "ok": round(ok), "asimetri": round(kis(t.get("asimetri", 0), -100, 100)) if t.get("form") != "hilal" else 0,
         "derinlik": round(kis(t.get("derinlik_orani", 0.33), 0.22, 0.5) * boy, -1),
         "sirt_yuk": round(yukseklik or kis(t.get("sirt_yuk_orani", 0.25), 0.15, 0.4) * boy, -1),
         "oturum_yuk": round(kis(t.get("oturum_yuk_mm", 420), 350, 550), -1),
         "sirt_kalinlik": round(kis(t.get("sirt_kalinlik_mm", 220), 120, 400), -1),
         "kol_kalinlik": round(kis(t.get("kol_kalinlik_mm", 220), 120, 500), -1)}
    return p, str(t.get("aciklama") or "")[:400]
