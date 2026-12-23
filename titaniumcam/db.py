"""SQLite veri katmanı - şema ve yardımcı sorgu fonksiyonları."""
import os
import sqlite3

from config import DB_PATH
from auth import hash_password

SCHEMA = """
-- ===== Kullanıcılar (yönetici girişi) =====
CREATE TABLE IF NOT EXISTS membrane_users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT DEFAULT 'admin',
    created_at TEXT DEFAULT (datetime('now'))
);

-- ===== ONLINE KABİN (TitaniumCam motoru) =====
-- Müşteri taslağı: güncel kabin JSON sunucuda durur (tarayıcı yalnız işlem yollar)
CREATE TABLE IF NOT EXISTS kabin_taslak (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    musteri TEXT NOT NULL,             -- müşteri kullanıcı adı; yönetici satır düzenlemesi: '@yonetici'
    ad TEXT DEFAULT '',
    sablon TEXT DEFAULT '',
    kabin_json TEXT NOT NULL,
    imlec INTEGER DEFAULT 0,           -- geri alma: kabin_taslak_surum.sira (güncel hal)
    panel_taban TEXT DEFAULT '',       -- kabin özellikleri paneli açılış hali (İptal buraya döner)
    sepette INTEGER DEFAULT 0,
    hata_var INTEGER DEFAULT 0,
    ozet_json TEXT DEFAULT '{}',
    siparis_satir_id INTEGER DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS kabin_taslak_surum (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    taslak_id INTEGER NOT NULL,
    sira INTEGER NOT NULL,
    kabin_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_kabin_surum ON kabin_taslak_surum (taslak_id, sira);
-- Yönetici ayarları: alan yetkileri, şablon başına ölçü sınırları (anahtar -> JSON)
CREATE TABLE IF NOT EXISTS kabin_ayar (
    anahtar TEXT PRIMARY KEY,
    deger TEXT NOT NULL
);
-- Kabin tanımları: tür + kod başına birim fiyat ve müşteriye açık mı (yönetici ekranı)
-- tur: sablon | malzeme | bant | ray | mentese | arkalik | kulp | baglanti | donati
CREATE TABLE IF NOT EXISTS kabin_tanim (
    tur TEXT NOT NULL,
    kod TEXT NOT NULL,
    fiyat REAL DEFAULT 0,
    acik INTEGER DEFAULT 1,
    PRIMARY KEY (tur, kod)
);
-- Acil lisans servisi (acil kodun kendisi saklanmaz: yalnız SHA-256 özeti)
CREATE TABLE IF NOT EXISTS acil_lisanslar (
    lisans_no TEXT PRIMARY KEY,
    musteri TEXT DEFAULT '',
    moduller TEXT DEFAULT '',
    bitis TEXT DEFAULT '',
    kod_ozet TEXT NOT NULL UNIQUE,
    kapali INTEGER DEFAULT 0,
    elle_izin INTEGER DEFAULT 0,
    son_istek_kodu TEXT DEFAULT '',
    son_verilis TEXT DEFAULT '',
    son_bitis TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS acil_olaylar (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lisans_no TEXT,
    olay TEXT NOT NULL,
    ip TEXT DEFAULT '',
    ulke TEXT DEFAULT '',
    sehir TEXT DEFAULT '',
    istek_kodu TEXT DEFAULT '',
    surum TEXT DEFAULT '',
    zaman TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_acil_olay_zaman ON acil_olaylar(zaman);
CREATE TABLE IF NOT EXISTS acil_sayac (
    ip TEXT NOT NULL,
    tur TEXT NOT NULL,
    zaman TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_acil_sayac ON acil_sayac(ip, tur, zaman);
-- TitaniumCam API anahtarları: yalnız SHA-256 özeti saklanır, anahtar bir kez gösterilir
CREATE TABLE IF NOT EXISTS api_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ad TEXT DEFAULT '',
    onek TEXT DEFAULT '',              -- tanımak için ilk karakterler (gizli değil)
    ozet TEXT UNIQUE NOT NULL,
    kapak INTEGER DEFAULT 0,           -- kapak siparişleri izni
    kabin INTEGER DEFAULT 1,           -- kabin siparişleri izni
    created_at TEXT DEFAULT (datetime('now')),
    last_used_at TEXT DEFAULT '',
    revoked_at TEXT DEFAULT ''
);
-- Kabin siparişi üretim olayları (claim / durum)
CREATE TABLE IF NOT EXISTS cabinet_order_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL,
    station TEXT DEFAULT '',
    olay TEXT DEFAULT '',
    note TEXT DEFAULT '',
    created_at TEXT DEFAULT (datetime('now'))
);
-- Yöneticinin tasarlayıp mağazada sattığı hazır dolap modelleri
CREATE TABLE IF NOT EXISTS kabin_model (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ad TEXT NOT NULL,
    aciklama TEXT DEFAULT '',
    sablon TEXT DEFAULT '',
    kabin_json TEXT NOT NULL,
    onizleme_json TEXT DEFAULT '{}',     -- vitrin kartı çizimi (gövde + 2B parçalar)
    ozet_json TEXT DEFAULT '{}',
    acik INTEGER DEFAULT 0,              -- mağazada satışta mı
    sira INTEGER DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now'))
);
-- Fuar standı tasarımı: girdi + üretilen alternatifler (her modülün motorda kurulmuş kabini dahil)
CREATE TABLE IF NOT EXISTS stand_proje (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sahip TEXT NOT NULL,               -- müşteri kullanıcı adı ya da misafir anahtarı
    girdi_json TEXT NOT NULL,
    alternatifler_json TEXT NOT NULL DEFAULT '[]',
    kaynak TEXT DEFAULT 'kural',       -- ai | kural
    secilen INTEGER DEFAULT -1,
    created_at TEXT DEFAULT (datetime('now'))
);
-- Fuar standı donatı kataloğu (TV, masa, sandalye, koltuk…): kabin değil, siparişe kalem olarak yazılır
CREATE TABLE IF NOT EXISTS stand_donati (
    kod TEXT PRIMARY KEY,
    ad TEXT NOT NULL,
    grup TEXT NOT NULL,
    model TEXT NOT NULL,
    en REAL DEFAULT 500,
    derinlik REAL DEFAULT 500,
    yukseklik REAL DEFAULT 800,
    renk TEXT DEFAULT '#64748b',
    fiyat REAL DEFAULT 0,
    aktif INTEGER DEFAULT 1,
    sira INTEGER DEFAULT 0
);
-- Koltuk iskeleti projeleri (fotoğraf + ölçülerden CNC parçaları)
CREATE TABLE IF NOT EXISTS koltuk_proje (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ad TEXT DEFAULT '',
    parametre_json TEXT NOT NULL,
    foto TEXT DEFAULT '',
    ai_not TEXT DEFAULT '',
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now'))
);
-- Online ebatlama (routers/ebat.py): kesim siparişi → TitaniumCam Ebatlama havuzu
CREATE TABLE IF NOT EXISTS cutting_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no TEXT DEFAULT '',
    musteri TEXT NOT NULL,             -- müşteri hesabı (kullanıcı adı)
    customer TEXT DEFAULT '',
    project TEXT DEFAULT '',
    material TEXT DEFAULT '',          -- varsayılan levha malzemesi
    thickness_mm REAL,                 -- varsayılan kalınlık
    note TEXT DEFAULT '',
    status TEXT DEFAULT 'taslak',      -- taslak | bekliyor | onayli | iptal
    taslak_json TEXT DEFAULT '',       -- taslakta ham satırlar (hatalı satır da saklanabilsin)
    approved_at TEXT DEFAULT '',
    claimed_by TEXT DEFAULT '',
    claimed_key INTEGER DEFAULT 0,     -- alan istasyonun API anahtarı (aynı istasyon = aynı anahtar + aynı ad)
    claimed_at TEXT DEFAULT '',
    production_status TEXT DEFAULT '',
    red_notu TEXT DEFAULT '',
    created_at TEXT DEFAULT (datetime('now','localtime')),
    updated_at TEXT DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS cutting_order_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    name TEXT DEFAULT '',
    material TEXT DEFAULT '',          -- satırın malzemesi (her zaman dolu yazılır; API'de siparişinkinden farklıysa gider)
    thickness_mm REAL,
    length_mm REAL NOT NULL,
    width_mm REAL NOT NULL,
    qty INTEGER NOT NULL,
    edge_length_1 TEXT DEFAULT '',
    edge_length_2 TEXT DEFAULT '',
    edge_width_1 TEXT DEFAULT '',
    edge_width_2 TEXT DEFAULT '',
    grain_locked INTEGER,              -- NULL = levhaya göre (alan API'de gönderilmez)
    note TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_cutting_lines ON cutting_order_lines (order_id, line_no);
CREATE TABLE IF NOT EXISTS cutting_materials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ad TEXT NOT NULL,
    kalinlik REAL NOT NULL,
    levha_boy REAL NOT NULL,
    levha_en REAL NOT NULL,
    suyuna INTEGER DEFAULT 0,
    acik INTEGER DEFAULT 1,
    sira INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS cutting_edge_bands (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kod TEXT NOT NULL UNIQUE,
    aciklama TEXT DEFAULT '',
    kalinlik REAL DEFAULT 0,
    renk TEXT DEFAULT '',
    fiyat REAL DEFAULT 0,
    acik INTEGER DEFAULT 1,
    sira INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS cutting_order_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL,
    station TEXT DEFAULT '',
    olay TEXT DEFAULT '',
    note TEXT DEFAULT '',
    ip TEXT DEFAULT '',
    key_id INTEGER DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now','localtime'))
);
-- Online ebatlama optimizasyonu (ebat_plan.py): atölye ayarı, kesim planı ve çalışan optimizasyon işleri
CREATE TABLE IF NOT EXISTS cutting_settings (
    station TEXT PRIMARY KEY,          -- istasyon başına son gelen ayar paketi
    settings_json TEXT NOT NULL,       -- gelen paket, olduğu gibi (motora değiştirilmeden verilir)
    settings_id TEXT DEFAULT '',
    engine TEXT DEFAULT '',
    received_at TEXT DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS cutting_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sahip TEXT DEFAULT '',             -- 'm:<müşteri>' (taslak planı) ya da 'y:<sipariş no>' (yöneticinin yenilediği plan)
    order_id INTEGER DEFAULT 0,        -- bağlandığı sipariş (0 = henüz gönderilmemiş listenin planı)
    lines_hash TEXT DEFAULT '',
    boards_hash TEXT DEFAULT '',
    settings_id TEXT DEFAULT '',
    engine TEXT DEFAULT '',
    plan_json TEXT NOT NULL,           -- motorun çıktısı, olduğu gibi
    settings_json TEXT DEFAULT '',     -- planın kurulduğu ayar paketi
    created_at TEXT DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_cutting_plans ON cutting_plans (sahip, lines_hash);
CREATE TABLE IF NOT EXISTS cutting_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sahip TEXT NOT NULL,
    anahtar TEXT DEFAULT '',           -- liste + levha + ayar özeti
    durum TEXT DEFAULT 'calisiyor',    -- calisiyor | bitti | hata | iptal
    pid INTEGER DEFAULT 0,             -- motor sürecinin numarası (iptal için)
    plan_id INTEGER DEFAULT 0,
    hata TEXT DEFAULT '',
    basladi REAL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_cutting_jobs ON cutting_jobs (sahip, basladi);
-- Renk kartelası: levha renkleri / desenleri (routers/kartela.py). aktif=1 olanlar müşteriye açıktır
CREATE TABLE IF NOT EXISTS kartela (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kod TEXT NOT NULL UNIQUE,
    ad TEXT NOT NULL,
    grup TEXT DEFAULT '',              -- levha türü / seri (ör. MDF Lam, Suntalam)
    yuzey TEXT DEFAULT '',             -- yüzey adı (ör. Mat, Soft touch)
    renk TEXT DEFAULT '#e7e2d8',       -- ton (görsel yokken ve çizimlerde)
    doku TEXT DEFAULT 'mat',           -- mat | ahsap | parlak (ahşap: kesimde desen yönü korunur)
    gorsel TEXT DEFAULT '',            -- data/kartela altındaki dosya adı
    aktif INTEGER DEFAULT 0,
    sira INTEGER DEFAULT 0
);
-- Ölçülü ek parça (dolap dışı levha): order_id=0 iken sepette, siparişte order_id dolar
CREATE TABLE IF NOT EXISTS ekstra_parca (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    musteri TEXT NOT NULL,
    order_id INTEGER DEFAULT 0,
    ad TEXT DEFAULT '',
    malzeme TEXT NOT NULL,
    malzeme_ad TEXT DEFAULT '',
    kalinlik REAL DEFAULT 0,
    en REAL NOT NULL,
    boy REAL NOT NULL,
    adet INTEGER DEFAULT 1,
    bant_json TEXT DEFAULT '{}',       -- {"ust","alt","sol","sag"}: bantlanacak kenarlar
    bant_kod TEXT DEFAULT '',
    aciklama TEXT DEFAULT '',
    mentese INTEGER DEFAULT 0,
    proje TEXT DEFAULT '',
    created_at TEXT DEFAULT (datetime('now'))
);
-- Kesim özeti: müşterinin sepeti için seçtiği levha ve desen yönü (malzeme başına)
CREATE TABLE IF NOT EXISTS kesim_secim (
    musteri TEXT PRIMARY KEY,
    secim_json TEXT NOT NULL DEFAULT '{}'
);
-- Kapak siparişinin karşılığı
CREATE TABLE IF NOT EXISTS cabinet_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no TEXT DEFAULT '',
    musteri TEXT NOT NULL,
    musteri_ad TEXT DEFAULT '',
    proje TEXT DEFAULT '',
    note TEXT DEFAULT '',
    status TEXT DEFAULT 'bekliyor',    -- bekliyor | onayli | reddedildi
    approved_at TEXT DEFAULT '',
    approved_by TEXT DEFAULT '',
    claimed_by TEXT DEFAULT '',
    claimed_at TEXT DEFAULT '',
    production_status TEXT DEFAULT '',
    degisti INTEGER DEFAULT 0,         -- havuza alındıktan sonra değişti uyarısı
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS cabinet_order_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    cabinet_no TEXT DEFAULT '',
    name TEXT DEFAULT '',
    qty INTEGER DEFAULT 1,
    width_mm REAL DEFAULT 0,
    height_mm REAL DEFAULT 0,
    depth_mm REAL DEFAULT 0,
    tkabin TEXT NOT NULL,              -- dondurulmuş {"format":"tkabin","schema":1,"kabin":{...}}
    engine_version TEXT DEFAULT '',
    definitions_version TEXT DEFAULT '',
    note TEXT DEFAULT '',
    ozet_json TEXT DEFAULT '{}'
);
-- Torna: yüklenen DXF kesiti ve o işin ayarları (routers/torna.py)
CREATE TABLE IF NOT EXISTS torna_is (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ad TEXT NOT NULL,
    dosya_ad TEXT DEFAULT '',
    dxf BLOB NOT NULL,                 -- yüklenen çizim (ASCII DXF)
    ayar_json TEXT DEFAULT '{}',
    ozet_json TEXT DEFAULT '{}',       -- liste için: boy, çap, satır sayısı, süre
    olusturma TEXT DEFAULT (datetime('now','localtime')),
    guncelleme TEXT DEFAULT (datetime('now','localtime'))
);
"""

# Mevcut veritabanlarına sonradan eklenen kolonlar (idempotent).
MIGRATIONS = [
    ("membrane_users", "full_name", "TEXT DEFAULT ''"),
    ("membrane_users", "email", "TEXT DEFAULT ''"),
    ("membrane_users", "phone", "TEXT DEFAULT ''"),
    ("membrane_users", "onay_sekli", "TEXT DEFAULT ''"),   # müşteri bazlı onay şekli istisnası
    ("kabin_taslak", "model_id", "INTEGER DEFAULT 0"),      # yöneticinin düzenlediği hazır model
    ("kabin_model", "kategori", "TEXT DEFAULT ''"),          # vitrin grubu (boşsa şablon adı)
    ("kabin_model", "gorsel_json", "TEXT DEFAULT ''"),       # gerçekçi 3B görsel verisi
    ("kabin_model", "maliyet_json", "TEXT DEFAULT ''"),      # motorun maliyet miktarları
    ("kabin_taslak", "stand_id", "INTEGER DEFAULT 0"),       # fuar standının modülü
    ("cabinet_orders", "stand_json", "TEXT DEFAULT ''"),     # siparişteki standlar (kabin dışı kalemler dahil)
    ("cabinet_orders", "kesim_json", "TEXT DEFAULT ''"),     # levha seçimi + kesim özeti (plaka, bant, donatı, delik)
    ("kabin_taslak", "arkalik", "TEXT DEFAULT ''"),          # seçili arkalık şablonu ('-' = arkalıksız, '' = bilinmiyor)
    ("koltuk_proje", "sahip", "TEXT DEFAULT ''"),            # müşteri / misafir anahtarı ('' = yöneticinin projesi)
    ("koltuk_proje", "durum", "TEXT DEFAULT ''"),            # '' taslak | 'talep' (müşteri teklif istedi)
    ("koltuk_proje", "musteri_not", "TEXT DEFAULT ''"),
    ("koltuk_proje", "talep_at", "TEXT DEFAULT ''"),
    ("ekstra_parca", "mentese", "INTEGER DEFAULT 0"),
    ("api_keys", "kesim", "INTEGER DEFAULT 0"),              # kesim (ebatlama) siparişleri izni
    ("api_keys", "last_station", "TEXT DEFAULT ''"),
    ("ekstra_parca", "renk_kod", "TEXT DEFAULT ''"),         # karteladan seçilen renk ('' = yok)
    ("ekstra_parca", "renk_ad", "TEXT DEFAULT ''"),
    ("cutting_materials", "stok", "INTEGER"),                # depodaki tam levha adedi (NULL = sınırsız)
    ("cutting_materials", "fiyat_m2", "REAL"),               # NULL = yayınlanmaz (atölyedeki fiyat kalır)
    ("cutting_materials", "fiyat_levha", "REAL"),            # levha (plaka) satış fiyatı; boşsa m² fiyatı × levha alanı
    ("cutting_materials", "kesim_ucreti", "REAL"),           # levha başına kesim ücreti
    ("cutting_orders", "fiyat_json", "TEXT DEFAULT ''"),     # plaka hesabı (son satır değişikliğindeki fiyatlarla)
    ("cutting_orders", "elle_json", "TEXT DEFAULT ''"),      # yöneticinin elle düzeltmesi: {"plaka": {anahtar: adet}, "tutar": x}
    ("cutting_orders", "tutar", "REAL"),                     # son tutar (NULL = hesaplanamadı / fiyat eksik)
    ("cabinet_order_lines", "parca_kod", "TEXT DEFAULT ''"),  # karekodla parça görünümü: satırın tahmin edilemez kodu
    ("cutting_orders", "plan_id", "INTEGER DEFAULT 0"),      # siparişe bağlı kesim planı (cutting_plans.id; 0 = plansız)
    ("cutting_edge_bands", "yukseklik", "REAL DEFAULT 0"),
    ("cutting_edge_bands", "tutkal", "REAL"),                # metre başına tutkal tutarı (NULL = yayınlanmaz)
    ("ekstra_parca", "proje", "TEXT DEFAULT ''"),            # ölçüye kesim projesinin adı ('' = tek parça)        # parça başına menteşe (kapak olarak kullanılacak parça)
]

# Kaldırılan eski sistemin tabloları (maliyet, kapak modelleri, nesting, Vardar, eski mağaza / konfigüratör)
ESKI_TABLOLAR = (
    "membrane_cap_job_items", "membrane_cap_jobs", "membrane_cap_moves", "membrane_cap_ops",
    "membrane_tools", "membrane_cap_models", "membrane_doors", "membrane_lists", "membrane_rates",
    "membrane_materials", "membrane_shelf_quotes", "cfg_prices", "cfg_colors", "cfg_products",
    "cfg_templates", "vardar_orders", "vardar_doors", "shop_cart",
)


def _migrate(conn):
    for table, col, decl in MIGRATIONS:
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        except sqlite3.OperationalError:
            pass  # kolon zaten var
    # fuar standı bölümü bir kez kapatılır (yönetici sonradan Stand tasarımı ekranından açabilir)
    if not conn.execute("SELECT 1 FROM kabin_ayar WHERE anahtar='stand_kapat_v1'").fetchone():
        r = conn.execute("SELECT deger FROM kabin_ayar WHERE anahtar='stand'").fetchone()
        if r:
            import json
            a = json.loads(r[0] or "{}")
            a["acik"] = False
            conn.execute("UPDATE kabin_ayar SET deger=? WHERE anahtar='stand'", (json.dumps(a, ensure_ascii=False),))
        conn.execute("INSERT INTO kabin_ayar (anahtar, deger) VALUES ('stand_kapat_v1', 'true')")
    # eski varsayılan firma adı → Titanium
    conn.execute("UPDATE kabin_ayar SET deger=? WHERE anahtar='firma' AND deger LIKE '%Ersan Mobilya%'",
                 ('{"ad": "Titanium"}',))


def _eski_sistemi_sil(conn):
    """Eski sistemin tablolarını bir kez yedekleyip siler (yedek: data/eski_sistem_yedegi_*.db)."""
    var = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    sil = [t for t in ESKI_TABLOLAR if t in var]
    if not sil:
        return
    import datetime
    yedek = os.path.join(os.path.dirname(DB_PATH), "eski_sistem_yedegi_" + datetime.date.today().strftime("%Y%m%d") + ".db")
    if not os.path.exists(yedek):
        hedef = sqlite3.connect(yedek)
        conn.commit()
        conn.backup(hedef)
        hedef.close()
    conn.execute("PRAGMA foreign_keys=OFF")
    for t in sil:
        conn.execute(f"DROP TABLE IF EXISTS {t}")
    conn.commit()
    conn.execute("VACUUM")


def get_conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init():
    conn = get_conn()
    conn.executescript(SCHEMA)
    _migrate(conn)
    # İlk açılışta yönetici hesabı oluştur (yoksa)
    row = conn.execute("SELECT COUNT(*) FROM membrane_users").fetchone()
    if row[0] == 0:
        username = os.environ.get("ADMIN_USER", "admin")
        password = os.environ.get("ADMIN_PASSWORD", "admin123")
        conn.execute(
            "INSERT INTO membrane_users (username, password_hash, role) VALUES (?, ?, 'admin')",
            (username, hash_password(password)),
        )
    conn.commit()
    _eski_sistemi_sil(conn)
    conn.close()


def query(sql, args=()):
    conn = get_conn()
    cur = conn.execute(sql, args)
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def one(sql, args=()):
    rows = query(sql, args)
    return rows[0] if rows else None


def execute(sql, args=()):
    conn = get_conn()
    cur = conn.execute(sql, args)
    conn.commit()
    last = cur.lastrowid
    conn.close()
    return last
