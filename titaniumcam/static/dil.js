/* Dil seçimi: sayfa Türkçe üretilir; İngilizce seçiliyse görünen metin sözlükten (static/dil_en.js) çevrilir.
   - Sunucudan gelen ve betiğin sonradan yazdığı her metin (uyarı pencereleri dahil) aynı sözlükten geçer.
   - Sözlükte olmayan metin Türkçe kalır; hiçbir şey bozulmaz.
   - Çevrilmesin istenen yer: translate="no" (müşterinin yazdığı ad, not vb.). Giriş kutularının değeri çevrilmez. */
(function () {
  const D = window.DIL_SOZLUK || {s: {}, p: []};
  const S = D.s || {};
  const P = (D.p || []).map(([r, y]) => [new RegExp('^(?:' + r + ')$'), y]);
  const HARF = /[A-Za-zÇĞİÖŞÜçğıöşü]/;
  const ATLA = new Set(['SCRIPT', 'STYLE', 'TEXTAREA', 'NOSCRIPT', 'CODE', 'PRE']);
  const OZN = ['placeholder', 'title', 'aria-label', 'alt', 'data-soru'];
  const AYRAC = [' · ', ' — ', ' – ', ' | ', ' → '];
  const yapilan = new WeakMap();                 // düğüm → son yazdığımız çeviri (yeniden çevirme, döngü olmasın)
  const uretilen = new Set();                    // bizim yazdığımız İngilizce metinler (eksik sayılmasın)
  const eksik = window.__dilEksik = new Set();   // sözlükte bulunamayanlar (deneme / bakım için)

  const EK = /^([^A-Za-zÇĞİÖŞÜçğıöşü0-9("“'{]*)(.*?)([^A-Za-zÇĞİÖŞÜçğıöşü0-9)%²³"”'}\]]*)$/;   // baştaki simge, sondaki noktalama
  const bellek = new Map();                      // metin → çeviri | null (aynı metin yeniden hesaplanmasın)
  function kalip(m) {
    for (const [r, y] of P) {
      const e = r.exec(m);
      if (e) return y.replace(/⟦(#?)(\d)⟧/g, (_, cevrilsin, i) => { const g = e[+i] || ''; return cevrilsin ? (cekirdek(g.trim()) ?? g) : g; });
    }
    return null;
  }
  function cekirdek(ic) {
    if (!ic || !HARF.test(ic)) return null;
    if (bellek.has(ic)) return bellek.get(ic);
    const c = hesapla(ic);
    if (bellek.size > 8000) bellek.clear();
    bellek.set(ic, c);
    return c;
  }
  function hesapla(ic) {
    if (Object.prototype.hasOwnProperty.call(S, ic)) return S[ic];
    const k = EK.exec(ic);
    if (k && (k[1] || k[3]) && k[2]) { const c = cekirdek(k[2]); if (c != null) return k[1] + c + k[3]; }
    const c = kalip(ic);
    if (c != null) return c;
    for (const a of AYRAC) {                     // "3 parça · 2 plaka": parçalar ayrı ayrı
      if (!ic.includes(a)) continue;
      let degisti = false;
      const out = ic.split(a).map(p => { const x = cekirdek(p.trim()); if (x != null) { degisti = true; return x; } return p; });
      if (degisti) return out.join(a);
    }
    if (ic.includes(', ')) {                     // "Sol kenar, Üst kenar": yalnız her parça sözlükteyse (cümleler yarım çevrilmesin)
      const out = ic.split(', ').map(p => (HARF.test(p) ? cekirdek(p.trim()) : p));
      if (out.every(x => x != null)) return out.join(', ');
    }
    return null;
  }
  function cevir(t) {
    if (!t || !HARF.test(t)) return null;
    const m = /^(\s*)([\s\S]*?)(\s*)$/.exec(t), ic = m[2].replace(/\s+/g, ' ');
    const c = cekirdek(ic);
    if (c == null) { if (eksik.size < 5000 && !uretilen.has(ic)) eksik.add(ic); return null; }
    if (uretilen.size < 20000) uretilen.add(c.replace(/\s+/g, ' '));
    return m[1] + c + m[3];
  }
  function cevirSatirlar(t) {                    // uyarı pencereleri: satır satır
    return String(t == null ? '' : t).split('\n').map(s => cevir(s) ?? s).join('\n');
  }
  window.dilCevir = t => cevir(t) ?? t;

  function kapali(el) { return !el || ATLA.has(el.nodeName) || !!(el.closest && el.closest('[translate="no"]')); }
  function metin(n) {
    const v = n.nodeValue;
    if (yapilan.get(n) === v) return;
    const el = n.parentElement;
    if (kapali(el)) return;
    const c = cevir(v);
    if (c == null || c === v) return;
    if (el.nodeName === 'OPTION' && !el.hasAttribute('value')) el.setAttribute('value', v.trim());   // gönderilen değer değişmesin
    yapilan.set(n, c); n.nodeValue = c;
  }
  function oznitelik(el) {
    for (const a of OZN) {
      if (!el.hasAttribute(a)) continue;
      const v = el.getAttribute(a), c = a === 'data-soru' ? cevirSatirlar(v) : cevir(v);
      if (c != null && c !== v) el.setAttribute(a, c);
    }
    if (el.nodeName === 'INPUT' && /^(submit|button|reset)$/i.test(el.type) && el.hasAttribute('value')) {
      const c = cevir(el.getAttribute('value')); if (c != null) el.setAttribute('value', c);
    }
  }
  function gez(kok) {
    if (kok.nodeType === 3) return metin(kok);
    if (kok.nodeType !== 1 || kapali(kok)) return;
    oznitelik(kok);
    const w = document.createTreeWalker(kok, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
      acceptNode: n => (n.nodeType === 1 && (ATLA.has(n.nodeName) || n.getAttribute('translate') === 'no')) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT});
    for (let n = w.nextNode(); n; n = w.nextNode()) n.nodeType === 3 ? metin(n) : oznitelik(n);
  }

  document.documentElement.lang = 'en';
  new MutationObserver(kayitlar => {
    for (const k of kayitlar) {
      if (k.type === 'characterData') metin(k.target);
      else if (k.type === 'attributes') { if (!kapali(k.target)) oznitelik(k.target); }
      else for (const n of k.addedNodes) gez(n);
    }
  }).observe(document, {childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: OZN.concat('value')});
  gez(document.documentElement);

  for (const ad of ['alert', 'confirm', 'prompt']) {
    const asil = window[ad];
    window[ad] = function (m, ...gerisi) { return asil.call(window, cevirSatirlar(m), ...gerisi); };
  }
})();
