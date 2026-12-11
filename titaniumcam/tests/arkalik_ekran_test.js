const { chromium } = require('playwright'); const fs = require('fs');
const S = process.argv[2], B = 'http://127.0.0.1:8100', O = S + '/ekran/';
const ok = (c, m) => { if (!c) throw new Error('BAŞARISIZ: ' + m); console.log('✓ ' + m); };
(async () => {
  const br = await chromium.launch(); const hat = [];
  for (const [ad, vp] of [['tel', {width: 390, height: 844, isMobile: true, hasTouch: true}], ['masa', {width: 1366, height: 850}]]) {
    const m = await br.newContext({viewport: {width: vp.width, height: vp.height}, isMobile: !!vp.isMobile, hasTouch: !!vp.hasTouch, deviceScaleFactor: ad === 'tel' ? 2 : 1});
    await m.route('https://cdn.tailwindcss.com/**', r => r.fulfill({body: fs.readFileSync(S + '/npm/tw.js'), contentType: 'application/javascript'}));
    await m.route(/cdnjs|jsdelivr|accounts\.google/, r => r.abort());
    const t = await m.newPage(); t.on('pageerror', e => hat.push(ad + ': ' + e.message));
    await t.goto(B + '/kabin/sifirdan');
    await t.goto(B + (await t.request.post(B + '/kabin/yeni', {form: {sablon: 'Alt Dolap'}, maxRedirects: 0})).headers()['location']);
    await t.waitForFunction(() => typeof S !== 'undefined' && S.v);
    if (ad === 'tel') { await t.waitForSelector('#sayfa.acik'); await t.waitForTimeout(400); await t.evaluate(() => sayfaKapat()); await t.waitForTimeout(600); }
    else await t.waitForTimeout(800);
    const dugme = ad === 'tel' ? '#dockIc [data-k=arkalik]' : '#pAraclar [data-k=arkalik]';
    ok(await t.isVisible(dugme), ad + ': Arkalık düğmesi görünüyor');
    await t.click(dugme); await t.waitForSelector('#arkSec'); await t.waitForTimeout(500);
    ok(await t.locator('#arkSec [data-ark]').count() === 4, ad + ': 3 arkalık + arkalıksız');
    ok((await t.getAttribute('#arkSec [data-ark="Kanalli 8"]', 'class')).includes('border-emerald-500'), ad + ': mevcut arkalık işaretli');
    await t.screenshot({path: O + `ar1_${ad}.png`});
    const [yanit] = await Promise.all([t.waitForResponse(r => r.url().endsWith('/arkalik')), t.click('#arkSec [data-ark="Lambali 5"]')]);
    await t.waitForTimeout(600);
    ok(yanit.status() === 200 && await t.evaluate(() => S.v.arkalik) === 'Lambali 5', ad + ': lambalı 5 mm seçildi');
    ok(!(await t.evaluate(() => document.getElementById('sayfa').classList.contains('acik'))), ad + ': pencere kapandı');
    await t.click(dugme); await t.waitForSelector('#arkSec'); await t.waitForTimeout(400);
    await Promise.all([t.waitForResponse(r => r.url().endsWith('/arkalik')), t.click('#arkSec [data-ark=""]')]); await t.waitForTimeout(500);
    ok(await t.evaluate(() => S.v.arkalik === '-' && !S.v.parcalar2b.some(p => p.tur === 'arkalik')), ad + ': arkalıksız');
    await m.close();
  }
  ok(hat.length === 0, 'JS hatası yok ' + JSON.stringify(hat)); await br.close();
})().catch(e => { console.error(e.message); process.exit(1); });
