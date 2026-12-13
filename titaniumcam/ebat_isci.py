"""Ebatlama motorunu çalıştıran işçi süreç (ebat_plan.py başlatır; web sürecinin içinde çalışmaz).

    python -I ebat_isci.py <motor klasörü>          istek JSON'u stdin'den okunur → {"ok": true, "motor": ..., "plan": ...}
    python -I ebat_isci.py <motor klasörü> surum    yalnız motor sürümü

Motor (ebatlama_servis.py ve yanındaki dosyalar) TitaniumCam'indir: burada yalnız çağrılır, değiştirilmez.
Motorun ekrana yazdığı her şey stderr'e gider; stdout'a yalnız sonuç JSON'u yazılır.
"""
import json
import os
import sys


def main():
    cikis = sys.stdout.buffer
    sys.stdout = sys.stderr                                   # motor print ederse sonuç bozulmasın
    klasor = sys.argv[1]
    sys.path.insert(0, klasor)
    try:
        os.nice(10)                                           # site yanıt vermeyi sürdürsün
    except (AttributeError, OSError):
        pass
    import ebatlama_servis as ES
    out = {"ok": True, "motor": str(getattr(ES, "MOTOR", ""))}
    if not (len(sys.argv) > 2 and sys.argv[2] == "surum"):
        istek = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        out["plan"] = ES.optimize(istek)                      # plan olduğu gibi döner: yuvarlama, alan silme yok
    cikis.write(json.dumps(out, ensure_ascii=False, default=lambda o: o.item() if hasattr(o, "item") else str(o)).encode("utf-8"))
    cikis.flush()


if __name__ == "__main__":
    main()
