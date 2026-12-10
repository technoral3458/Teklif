const { chromium } = require('playwright'); const fs = require('fs');
const S = process.argv[2], B = 'http://127.0.0.1:8100', O = S + '/ekran/';
const ok = (c, m) => { if (!c) throw new Error('BAŞARISIZ: ' + m); console.log('✓ ' + m); };
(async () => {
  const br = await chromium.launch();
  const m = await br.newContext({viewport: {width: 390, height: 844}, isMobile: true, hasTouch: true, deviceScaleFactor: 2});
  await m.route('https://cdn.tailwindcss.com/**', r => r.fulfill({body: fs.readFileSync(S + '/npm/tw.js'), contentType: 'application/javascript'}));
  await m.route(/cdnjs|jsdelivr|accounts\.google/, r => r.abort());
  const t = await m.newPage(); const hat = []; t.on('pageerror', e => hat.push(e.message));
  const yanit = () => t.waitForResponse(r => /\/islem/.test(r.url()) && r.request().method() === 'POST');
  await t.goto(B + '/kabin/sifirdan');
  await t.goto(B + (await t.request.post(B + '/kabin/yeni', {form: {sablon: 'Boy Dolap'}, maxRedirects: 0})).headers()['location']);
  await t.waitForFunction(() => typeof S !== 'undefined' && S.v);
  await t.waitForSelector('#sayfa.acik'); await t.waitForTimeout(400);
  await t.evaluate(() => sayfaKapat()); await t.waitForTimeout(600);
  ok(await t.evaluate(() => S.v.gozler.length) === 4, '4 bölmeli dolap');
  await t.evaluate(() => { S.goz = gozNesne(1); S.parca = null; kapakSayfa(); });       // 2. bölme seçili → kapak penceresi
  await t.waitForSelector('#sayfaIc [data-seg=kapsam]'); await t.waitForTimeout(500);
  ok(await t.locator('#sayfaIc [data-seg=kapsam] button[data-d=sec]').count() === 1, '"Bölmeleri seç" seçeneği var');
  ok(await t.evaluate(() => document.getElementById('gozSecAlan').classList.contains('hidden')), 'başta küçük resim gizli');
  await t.tap('#sayfaIc [data-seg=kapsam] button[data-d=sec]'); await t.waitForTimeout(600);
  ok(await t.isVisible('#gozSec'), 'küçük dolap resmi açıldı');
  ok((await t.textContent('#gozSecSayi')).includes('1 bölme'), 'başta tıklanan bölme seçili');
  await t.tap('#gozSec [data-gozsec="2"]'); await t.waitForTimeout(700);
  ok((await t.textContent('#gozSecSayi')).includes('2 bölme'), 'ikinci bölme eklendi');
  ok(!(await t.isDisabled('#uygula')), 'bitişik 2 bölme: eklenebilir');
  ok((await t.textContent('#onBilgi')).includes('kapak'), 'önizleme kapak ölçüsünü gösterdi: ' + (await t.textContent('#onBilgi')).trim().slice(0, 60));
  // bitişik olmayan seçim: 2. ve 4. bölme → motor reddeder, düğme kapanır
  await t.tap('#gozSec [data-gozsec="2"]'); await t.tap('#gozSec [data-gozsec="3"]'); await t.waitForTimeout(800);
  ok(await t.isDisabled('#uygula'), 'bitişik olmayan seçimde düğme kapalı');
  // hepsini kaldır
  await t.tap('#gozSec [data-gozsec="3"]'); await t.tap('#gozSec [data-gozsec="1"]'); await t.waitForTimeout(700);
  ok(await t.isDisabled('#uygula') && (await t.textContent('#onBilgi')).includes('En az bir'), 'seçim boşken uyarı');
  // 2-3-4. bölmeler → uygula
  for (const i of [1, 2, 3]) await t.tap(`#gozSec [data-gozsec="${i}"]`);
  await t.waitForTimeout(800);
  await t.locator('#gozSecAlan').scrollIntoViewIfNeeded(); await t.screenshot({path: O + 'c1_coklu.png'});
  fs.writeFileSync(S + '/gelen.jsonl', '');
  await Promise.all([yanit(), t.tap('#uygula')]); await t.waitForTimeout(500);
  const son = fs.readFileSync(S + '/gelen.jsonl', 'utf8').trim().split('\n').map(JSON.parse).pop();
  ok(son.noktalar.length === 3, 'motora 3 bölmenin noktası gitti');
  const kap = await t.evaluate(() => S.v.parcalar2b.filter(p => p.tur === 'kapak').map(p => [Math.round(p.kutu.y1), Math.round(p.kutu.y2)]));
  ok(kap.length === 1 && kap[0][1] - kap[0][0] > 1300, 'tek kapak 3 bölmeyi kapatıyor: ' + JSON.stringify(kap));
  await t.screenshot({path: O + 'c2_sonuc.png'});
  // mevcut kapağı düzenle: kapak sayısı 2 → Kaydet çalışır (düzenlemede seçili bölme yoktur)
  await t.evaluate(() => { const p = S.v.parcalar2b.find(x => x.tur === 'kapak'); S.parca = p.id; S.goz = null; kapakSayfa(p); });
  await t.waitForSelector('#sayfaIc [data-seg=n]'); await t.waitForTimeout(600);
  ok(await t.locator('#sayfaIc [data-seg=kapsam]').count() === 0, 'düzenlemede kapsam sorulmuyor');
  await t.tap('#sayfaIc [data-seg=n] button[data-d="2"]'); await t.waitForTimeout(700);
  ok(!(await t.isDisabled('#uygula')), 'düzenlemede Kaydet açık');
  fs.writeFileSync(S + '/gelen.jsonl', '');
  await Promise.all([yanit(), t.tap('#uygula')]); await t.waitForTimeout(500);
  const duz = fs.readFileSync(S + '/gelen.jsonl', 'utf8').trim().split('\n').map(JSON.parse).pop();
  ok(duz.tip === 'grup_duzenle' && duz.adet === 2 && !('noktalar' in duz), 'Kaydet: düzenleme isteği gitti (2 kapak)');
  ok(await t.evaluate(() => S.v.parcalar2b.filter(p => p.tur === 'kapak').length) === 2 && !(await t.evaluate(() => document.getElementById('sayfa').classList.contains('acik'))), 'kapak güncellendi, pencere kapandı');
  // önü kapalı bölmeler artık seçilemez; kalan tek boş bölmede çoklu seçim seçeneği yok
  await t.evaluate(() => { S.goz = gozNesne(0); S.parca = null; kapakSayfa(); }); await t.waitForTimeout(500);
  ok(await t.locator('#sayfaIc [data-seg=kapsam] button[data-d=sec]').count() === 0, 'tek boş bölme kalınca çoklu seçim sunulmuyor');
  ok(hat.length === 0, 'JS hatası yok ' + JSON.stringify(hat));
  await br.close();
})().catch(e => { console.error(e.message); process.exit(1); });
