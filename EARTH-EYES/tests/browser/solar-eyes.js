// Solar Eyes (the India Solar Map inside Earth Eyes): the shell's Solar tab and transition, every control of the app, a
// phone screen, and number parity with the original India Solar Map (every number of the result panels must match).
// Run (bash), from the Earth Eyes project root:
//   PORT=8096 node --max-old-space-size=256 backend/server.js                    # Earth Eyes
//   python -m http.server --directory "<indian-solar checkout>/site" 8000 --bind 127.0.0.1   # the original map (parity)
//   BASE=http://localhost:8096 ORIG=http://127.0.0.1:8000 node tests/browser/solar-eyes.js
// PARTS=shell,app,phone,parity picks parts (default: all four). Without the original map running, use PARTS=shell,app,phone.
// No AI key is needed: AI answers (HTTP 503 without .env) are listed apart and do not fail the run. Base-map tiles come from
// the internet: their failures are listed apart too. Screenshots: tests/browser/shots/solar-*.png (git-ignored).
const { chromium } = require('playwright-core');
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const DIR = __dirname + '/shots';
fs.mkdirSync(DIR, { recursive: true });
const BASE = process.env.BASE || 'http://localhost:8096';
const ORIG = process.env.ORIG || 'http://127.0.0.1:8000';
const PARTS = (process.env.PARTS || 'shell,app,phone,parity').split(',').map(s => s.trim());
const DATA = path.join(__dirname, '../../frontend/solar-eyes/data');
const REPO_URL = 'https://github.com/akshatrajsingh0723-ui/Odisha-Solar-';   // = frontend/solar-eyes/js/app.js REPO_URL

let failures = 0, passes = 0;
const check = (ok, what) => { console.log(`   ${ok ? 'PASS' : 'FAIL'} ${what}`); if (ok) passes++; else failures++; };
const sleep = ms => new Promise(r => setTimeout(r, ms));
const load = f => JSON.parse(fs.readFileSync(path.join(DATA, f), 'utf8'));
const meta = load('meta.json'), states = load('states.json'), dist = load('districts.json');
const D = Object.fromEntries(dist.rows.map(r => [r[0], Object.fromEntries(dist.cols.map((c, i) => [c, r[i]]))]));
const fmt = (x, d = 0) => new Intl.NumberFormat('en-IN', { maximumFractionDigits: d, minimumFractionDigits: 0 }).format(x);   // = app.js num()
const nums = t => t.match(/\d[\d,]*(?:\.\d+)?/g) || [];
const sha = s => crypto.createHash('sha256').update(s).digest('hex').slice(0, 16);

// ---------------------------------------------------------------- errors: app errors fail the run; AI 503s and internet tiles are listed apart
const errs = { app: [], ai503: [], external: [], reference: [] };
const origin = new URL(BASE).origin, origOrigin = new URL(ORIG).origin;
function watch(pg, label, ref = false) {
  const own = u => u.startsWith(origin) || u.startsWith(origOrigin);
  const put = (kind, msg) => (ref ? errs.reference : errs[kind]).push(`${label}: ${msg}`);
  pg.on('console', m => {
    if (m.type() !== 'error') return;
    const u = (m.location() || {}).url || '';
    if (/status of 503/.test(m.text()) && u.includes('/api/')) put('ai503', `console 503 ${u.replace(origin, '')}`);
    else if (u && !own(u)) errs.external.push(`${label}: ${m.text().slice(0, 120)} (${u.slice(0, 90)})`);
    else put('app', `console: ${m.text().slice(0, 220)} (${u.replace(origin, '')})`);
  });
  pg.on('pageerror', e => put('app', `pageerror: ${e.message.slice(0, 220)}`));
  pg.on('response', r => {
    if (r.status() < 400) return;
    const u = r.url();
    if (!own(u)) { errs.external.push(`${label}: HTTP ${r.status()} ${u.slice(0, 100)}`); return; }
    if (r.status() === 503 && u.includes('/api/')) put('ai503', `HTTP 503 ${r.request().method()} ${u.replace(origin, '')}`);
    else put('app', `HTTP ${r.status()} ${u.replace(origin, '')}`);
  });
  pg.on('requestfailed', r => {
    const u = r.url(), why = (r.failure() || {}).errorText || '';
    if (!own(u)) errs.external.push(`${label}: failed ${why} ${u.slice(0, 100)}`);
    else if (/ERR_ABORTED/.test(why)) errs.external.push(`${label}: aborted (not an error) ${u.replace(origin, '')}`);
    else put('app', `request failed ${why} ${u.replace(origin, '')}`);
  });
}
// script errors in every frame, also those a page-level listener might not see (iframes)
const ERR_HOOK = () => {
  window.__errs = [];
  addEventListener('error', e => { if (e instanceof ErrorEvent) window.__errs.push(`error: ${e.message} (${(e.filename || '').split('/').slice(-2).join('/')}:${e.lineno})`); }, true);
  addEventListener('unhandledrejection', e => window.__errs.push(`unhandledrejection: ${String(e.reason && e.reason.message || e.reason).slice(0, 200)}`));
};
async function frameErrors(pg, label) {
  for (const f of pg.frames()) {
    const list = await f.evaluate(() => window.__errs || []).catch(() => []);
    for (const e of list) errs.app.push(`${label} [${f.url().replace(origin, '').slice(0, 50)}]: ${e}`);
  }
}

// ---------------------------------------------------------------- helpers for one Solar Eyes (or original map) document: a Page or a Frame
const isFrame = p => typeof p.parentFrame === 'function' && !!p.parentFrame();
const pageOf = p => (isFrame(p) ? p.page() : p);
async function offsetOf(p) { if (!isFrame(p)) return { x: 0, y: 0 }; const b = await (await p.frameElement()).boundingBox(); return { x: b.x, y: b.y }; }
async function ready(p) {
  await p.waitForSelector('#loader.done', { state: 'attached', timeout: 120000 });
  await p.waitForFunction(() => !!window.__solarMap, null, { timeout: 30000 });
  await idle(p, 500);
}
async function idle(p, ms = 250) {
  await p.waitForTimeout(ms);
  await p.waitForFunction(() => document.getElementById('busy').hidden, null, { timeout: 90000 });
  await p.waitForTimeout(100);
}
const STOP = `await new Promise((done) => { const m = window.__solarMap.map; m.once('moveend', done); m.stop(); setTimeout(() => { m.off('moveend', done); done(); }, 1000); });`;
async function setView(p, lat, lon, z) {
  await p.evaluate(`(async () => { ${STOP} window.__solarMap.map.setView([${lat}, ${lon}], ${z}, { animate: false }); })()`);
  await idle(p);
}
/** frame-local (viewport) pixel of a point of the map */
const toLocal = (p, lat, lon) => p.evaluate(([a, o]) => { const m = window.__solarMap.map, q = m.latLngToContainerPoint([a, o]), c = m.getContainer().getBoundingClientRect(); return [c.left + q.x, c.top + q.y]; }, [lat, lon]);
async function toPage(p, lat, lon) { const [x, y] = await toLocal(p, lat, lon), o = await offsetOf(p); return [x + o.x, y + o.y]; }
async function rectOf(p, sel) {
  const r = await p.evaluate(s => { const e = document.querySelector(s); if (!e) return null; const b = e.getBoundingClientRect(); return { x: b.left, y: b.top, w: b.width, h: b.height }; }, sel);
  if (!r) return null;
  const o = await offsetOf(p);
  return { ...r, x: r.x + o.x, y: r.y + o.y };
}
const meets = (a, b) => a && b && a.w > 0 && a.h > 0 && b.w > 0 && b.h > 0 && a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
/** What is on top at the centre of sel in its own document: the element itself (or a child), or what covers it */
const hit = (p, sel) => p.evaluate(s => {
  const e = document.querySelector(s); if (!e) return 'missing';
  const b = e.getBoundingClientRect(); if (!b.width || !b.height) return 'not shown';
  const t = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
  if (!t) return 'off screen';
  if (t === e || e.contains(t)) return 'ok';
  return `covered by ${t.tagName.toLowerCase()}${t.id ? '#' + t.id : ''}${t.className && typeof t.className === 'string' ? '.' + t.className.trim().split(/\s+/).slice(0, 2).join('.') : ''}`;
}, sel);
const text = (p, sel) => p.$eval(sel, e => e.innerText.replace(/\s+/g, ' ').trim()).catch(() => '');
const tc = (p, sel) => p.$eval(sel, e => e.textContent.replace(/\s+/g, ' ').trim()).catch(() => '');
const ev = (p, js, arg) => p.evaluate(js, arg);
async function reset(p) {
  await p.evaluate(() => { document.activeElement && document.activeElement.blur && document.activeElement.blur(); window.__solarMap.map.closePopup(); });
  if (await p.evaluate(() => !document.getElementById('sheet').hidden)) await p.click('#sh-close');
  await p.waitForFunction(() => !document.querySelector('.leaflet-popup'), null, { timeout: 5000 }).catch(() => {});
  await idle(p);
}
async function waitPin(p, lat, lon) {
  await p.waitForFunction(([a, o]) => { const s = window.__solarMap.state; return s.pin && s.pin.lat === a && s.pin.lon === o && !!document.querySelector('.leaflet-popup .pick'); }, [lat, lon], { timeout: 30000 });
  await p.waitForTimeout(300);
}
async function pinBySearch(p, latS, lonS) {
  await p.fill('#q', `${latS}, ${lonS}`);
  await p.waitForSelector('#sugg li[role=option]', { timeout: 15000 });
  await p.press('#q', 'Enter');
  await waitPin(p, +latS, +lonS);
}
async function pinByCoords(p, latS, lonS) {
  await p.fill('#se-lat', latS); await p.fill('#se-lon', lonS);
  await p.click('#se-go');
  await waitPin(p, +latS, +lonS);
}
async function setRadius(p, r, via) {
  await p.fill(via === 'panel' ? '#se-radius' : '.leaflet-popup #pk-r', String(r));
  await p.waitForFunction(r => window.__solarMap.state.radius === r, r, { timeout: 5000 });
}
async function analyse(p, mode, via, lat, r) {
  await p.click(via === 'panel' ? (mode === 'farm' ? '#se-farm' : '#se-rooftop') : `.leaflet-popup .pick .go.${mode}`);
  await p.waitForFunction(([mode, a, r]) => { const s = window.__solarMap.state;
    return s.result && s.mode === mode && s.result.lat === a && s.result.r_km === r && s.sheet === 'analysis' && !document.getElementById('sheet').hidden; },
  [mode, lat, r], { timeout: 120000 });
  await idle(p, 1300);   // the map flies to the circle (0.8 s)
}
function readPanel(p, which) {
  return p.evaluate(which => {
    const s = window.__solarMap.state, g = id => document.getElementById(id);
    const obj = which === 'result' ? s.result : which === 'dview' ? s.dview : null;
    return { kicker: g('sh-kicker').textContent.replace(/\s+/g, ' ').trim(), title: g('sh-title').textContent.replace(/\s+/g, ' ').trim(),
             text: g('sh-body').innerText, tc: g('sh-body').textContent.replace(/\s+/g, ' ').trim(), json: obj ? JSON.stringify(obj) : null };
  }, which);
}
/** a point inside the district where the map shows the district itself (nothing on top), at this zoom (as tools/check_site.py) */
async function districtPoint(p, key, zoom) {
  const cands = await p.evaluate(async key => {
    const A = await import(new URL('js/analysis.js', document.baseURI).href), S = window.__solarMap.store(), b = S.district(key).bbox, out = [];
    const cx = (b[0] + b[2]) / 2, cy = (b[1] + b[3]) / 2;
    for (let i = 1; i < 12; i++) for (let j = 1; j < 12; j++) {
      const lat = b[1] + (b[3] - b[1]) * i / 12, lon = b[0] + (b[2] - b[0]) * j / 12;
      if (A.locateDistrict(S.geojson, lat, lon) === key) out.push([Math.hypot(lat - cy, lon - cx), lat, lon]);
    }
    return out.sort((a, c) => a[0] - c[0]).map(r => [r[1], r[2]]);
  }, key);
  for (const [lat, lon] of cands.slice(0, 25)) {
    await setView(p, lat, lon, zoom);
    const [x, y] = await toLocal(p, lat, lon);
    if (await p.evaluate(([x, y]) => { const e = document.elementFromPoint(x, y); return !!(e && e.closest('.leaflet-districts-pane')); }, [x, y])) return [lat, lon];
  }
  return null;
}
async function districtView(p, key) {
  await reset(p);
  const pt = await districtPoint(p, key, 9);
  if (!pt) return null;
  const [x, y] = await toPage(p, ...pt);
  await pageOf(p).mouse.dblclick(x, y);
  await p.waitForFunction(key => { const s = window.__solarMap.state; return s.dview && s.dview.district === key && s.sheet === 'district' && !document.querySelector('#sh-body .loading'); }, key, { timeout: 120000 });
  await idle(p, 1500);   // the map flies to the district (0.8 s)
  return readPanel(p, 'dview');
}
/** the part of the map no control covers, in page pixels (Solar Eyes: between the panels, above the layers bar) */
async function openMap(p) {
  const r = await p.evaluate(() => {
    const c = document.getElementById('map').getBoundingClientRect(), wide = innerWidth > 760;
    let bottom = c.bottom;
    const bar = document.getElementById('layers').getBoundingClientRect();
    if (wide && bar.height) bottom = Math.min(bottom, bar.top);
    const s = document.getElementById('sheet');
    if (!wide && !s.hidden) bottom = Math.min(bottom, s.getBoundingClientRect().top);
    return { left: c.left, right: c.right, top: c.top, bottom };
  });
  const o = await offsetOf(p);
  return { left: r.left + o.x, right: r.right + o.x, top: r.top + o.y, bottom: r.bottom + o.y };
}
async function boundsInView(p, s, w, n, e, tol = 3) {
  const [x0, y0] = await toPage(p, n, w), [x1, y1] = await toPage(p, s, e), v = await openMap(p);
  const ok = x0 >= v.left - tol && x1 <= v.right + tol && y0 >= v.top - tol && y1 <= v.bottom + tol;
  return { ok, txt: `box ${[x0, y0, x1, y1].map(Math.round).join(',')} in ${[v.left, v.top, v.right, v.bottom].map(Math.round).join(',')}` };
}
const circleBox = r => { const dLat = r.r_km / 111.32, dLon = r.r_km / (111.32 * Math.cos(r.lat * Math.PI / 180)); return [r.lat - dLat, r.lon - dLon, r.lat + dLat, r.lon + dLon]; };
const previewRadius = p => p.evaluate(() => { let r = null; window.__solarMap.map.eachLayer(l => { if (l instanceof L.Circle && l.options.dashArray === '5 6') r = l.getRadius(); }); return r; });

// ---------------------------------------------------------------- parity: compare what both maps show
const KNOWN_WORDING = [   // the only text Solar Eyes changed in the result panels (it names its own controls)
  ['switch the base map to Satellite (layers button)', 'switch on Satellite (Map layers bar)'],
];
const norm = t => KNOWN_WORDING.reduce((s, [a, b]) => s.split(a).join(b), t);
function firstDiff(a, b) {
  let i = 0; while (i < a.length && i < b.length && a[i] === b[i]) i++;
  return `at ${i}: original «${a.slice(Math.max(0, i - 50), i + 70)}» vs Solar Eyes «${b.slice(Math.max(0, i - 50), i + 70)}»`;
}
function compare(name, o, s) {
  if (!o || !s) { check(false, `${name}: both panels read (original ${!!o}, Solar Eyes ${!!s})`); return; }
  check(o.kicker === s.kicker && o.title === s.title, `${name}: same heading («${s.kicker}» / «${s.title}»${o.kicker === s.kicker && o.title === s.title ? '' : `; original «${o.kicker}» / «${o.title}»`})`);
  const on = nums(o.text), sn = nums(s.text);
  const same = on.length > 0 && on.length === sn.length && on.every((v, i) => v === sn[i]);
  let at = 0; while (at < on.length && on[at] === sn[at]) at++;
  check(same, `${name}: every visible number matches (${sn.length} numbers: ${sn.slice(0, 14).join(' | ')}${sn.length > 14 ? ' …' : ''})` +
    (same ? '' : `; FIRST DIFFERENCE at #${at}: original ${on[at]} vs Solar Eyes ${sn[at]} (counts ${on.length}/${sn.length})`));
  const ot = norm(o.tc), st = s.tc;
  check(ot === st, `${name}: panel text identical apart from the known control names` + (ot === st ? '' : ': ' + firstDiff(ot, st)));
  if (o.json !== undefined && (o.json || s.json)) {
    check(o.json === s.json, `${name}: the analysis objects are identical (JSON ${s.json ? s.json.length : 0} chars, sha256 ${s.json ? sha(s.json) : '-'})` +
      (o.json === s.json ? '' : ': ' + firstDiff(o.json || '', s.json || '')));
  }
}

// ======================================================================================================================
(async () => {
  const b = await chromium.launch({ channel: 'chrome', args: ['--use-gl=angle', '--enable-unsafe-swiftshader'] });
  const t0 = Date.now();
  const newCtx = async (opts) => { const c = await b.newContext({ viewport: { width: 1440, height: 900 }, ...opts }); await c.addInitScript(ERR_HOOK); return c; };
  const pagesToScan = [];
  /** read the script errors every frame recorded (ERR_HOOK), then close the context */
  const finish = async (c) => { for (const [pg, label] of pagesToScan) if (pg.context() === c && !pg.isClosed()) await frameErrors(pg, label); await c.close().catch(() => {}); };
  let frameRooftop = null;   // the New Delhi panel read inside the shell, compared with the direct page's

  // ==================================================================================================== 1. the shell
  if (PARTS.includes('shell')) {
    console.log('\n1. Earth Eyes shell: the Solar tab, transitions, deep link, T key, Hazard Lens');
    const ctx = await newCtx();
    const pg = await ctx.newPage();
    watch(pg, 'shell'); pagesToScan.push([pg, 'shell']);
    await pg.goto(BASE + '/', { waitUntil: 'load' });
    await pg.waitForTimeout(4000);
    const tabs = await pg.$$eval('#mode-switch [role=tab]', bs => bs.map(x => `${x.id}:${x.textContent.trim()}:${x.offsetParent !== null}`));
    check(tabs.length === 3 && /btn-forest:.*Forest:true/.test(tabs[0]) && /btn-river:.*River:true/.test(tabs[1]) && /btn-solar:☀️ Solar:true/.test(tabs[2]),
      `three tabs on screen: ${tabs.join(' , ')}`);
    const shellState = () => pg.evaluate(() => {
      const ms = ['forest', 'river', 'solar'], g = id => document.getElementById(id);
      return { mode: window.currentPlatformMode, active: ms.filter(m => g('viewport-' + m).classList.contains('active')),
        inactive: ms.filter(m => g('viewport-' + m).classList.contains('inactive')),
        selected: ms.map(m => g('btn-' + m).getAttribute('aria-selected')), tab: ms.filter(m => g('btn-' + m).classList.contains('active')),
        shown: ms.filter(m => { const cs = getComputedStyle(g('viewport-' + m)); return cs.visibility !== 'hidden' && cs.display !== 'none'; }) };
    });
    const expectMode = (s, m, what) => {
      const want = ['forest', 'river', 'solar'].map(x => String(x === m)).join('/');
      check(s.mode === m && s.active.join() === m && s.inactive.length === 2 && !s.inactive.includes(m) && s.selected.join('/') === want && s.tab.join() === m && s.shown.join() === m,
        `${what}: ${m} active, aria-selected ${s.selected.join('/')} (want ${want}), frames shown: ${s.shown.join(',')}`);
    };
    expectMode(await shellState(), 'forest', 'start');
    const settled = () => pg.waitForFunction(() => { const t = window.transitionEngine; return t && !t.isAnimating && getComputedStyle(t.canvas).display === 'none'; }, null, { timeout: 30000 });
    /** switch with a click (or a key) and watch the transition: canvas shown, the ambient tint, the screen covered when the frames swap */
    async function go(target, how, shotName) {
      await pg.evaluate(([target, shots]) => {
        const t = window.transitionEngine, c = t.canvas, vp = document.getElementById('viewport-' + target), x = window.__tx = { sawCanvas: false, overlay: '', cover: null, t0: performance.now(), shots: {} };
        // the canvas itself at set times (page screenshots arrive late while the Forest globe runs)
        if (shots) for (const ms of [600, 1000]) setTimeout(() => { if (getComputedStyle(c).display !== 'none') x.shots[ms] = c.toDataURL('image/jpeg', 0.7); }, ms);
        const tick = () => { if (getComputedStyle(c).display !== 'none') x.sawCanvas = true; const o = document.getElementById('transition-ambient-overlay').className; if (/active-/.test(o)) x.overlay = o; if (!x.end) requestAnimationFrame(tick); };
        requestAnimationFrame(tick);
        const mo = new MutationObserver(() => {
          if (!vp.classList.contains('active') || x.cover) return;
          const ctx = c.getContext('2d');
          x.cover = [[.03, .03], [.5, .5], [.97, .97], [.03, .97], [.97, .03]].map(([a, d]) => ctx.getImageData(Math.floor(c.width * a), Math.floor(c.height * d), 1, 1).data[3]);
          x.swapMs = Math.round(performance.now() - x.t0); mo.disconnect();
        });
        mo.observe(vp, { attributes: true, attributeFilter: ['class'] });
      }, [target, !!shotName]);
      if (how === 'key') { await pg.focus('#mode-switch .mode-tab.active'); await pg.keyboard.press('t'); } else await pg.click(`#btn-${target}`);
      await settled();
      const x = await pg.evaluate(() => { window.__tx.end = true; return window.__tx; });
      if (shotName) for (const [ms, url] of Object.entries(x.shots)) fs.writeFileSync(`${DIR}/solar-${shotName}-canvas-${ms}ms.jpg`, Buffer.from(url.split(',')[1], 'base64'));
      x.shotMs = Object.keys(x.shots); delete x.shots;
      return x;
    }
    // Forest -> Solar
    let x = await go('solar', 'click', 'shell-1-forest-to-solar');
    check(x.sawCanvas && /active-solar/.test(x.overlay) && x.cover && x.cover.every(a => a >= 250) && x.shotMs.length === 2,
      `click ☀️ Solar plays the cloud burst: canvas shown (captured at ${x.shotMs.join(' and ')} ms: shots/solar-shell-1-forest-to-solar-canvas-*.jpg), tint ${x.overlay || '(none)'}, frames swap at ${x.swapMs} ms under a covered screen (alpha ${x.cover})`);
    expectMode(await shellState(), 'solar', 'Forest → Solar');
    const sf = () => pg.frames().find(f => f.url().includes('/solar-eyes/'));
    check(!!sf(), 'the Solar frame has loaded solar-eyes/');
    await ready(sf());
    const sz = await ev(sf(), () => { const m = window.__solarMap.map, s = m.getSize(), bb = m.getBounds(); return { w: s.x, h: s.y, z: m.getZoom(), india: bb.contains([8.5, 77]) && bb.contains([34, 77]) && bb.contains([23, 69]) && bb.contains([26, 94]) }; });
    check(sz.w > 400 && sz.h > 400 && sz.india, `Solar's map has its size and shows all of India once on screen (${sz.w}×${sz.h}, zoom ${sz.z})`);
    await pg.screenshot({ path: `${DIR}/solar-shell-2-landed.png` });
    // the other switches
    for (const [to, label] of [['forest', 'Solar → Forest'], ['river', 'Forest → River'], ['solar', 'River → Solar'], ['river', 'Solar → River']]) {
      x = await go(to, 'click');
      check(x.sawCanvas && x.cover && x.cover.every(a => a >= 250), `${label}: transition played, swap at ${x.swapMs} ms under a covered screen`);
      expectMode(await shellState(), to, label);
    }
    // T cycles River -> Solar -> Forest -> River
    const seen = [];
    for (let i = 0; i < 3; i++) {
      const before = (await shellState()).mode, want = { forest: 'river', river: 'solar', solar: 'forest' }[before];
      await go(want, 'key'); seen.push((await shellState()).mode);
    }
    check(seen.join(',') === 'solar,forest,river', `T cycles the three modes from River: ${seen.join(' → ')}`);
    expectMode(await shellState(), 'river', 'after three T presses');
    // a #link followed during a transition is not lost: it runs when the transition ends
    await pg.click('#btn-solar');
    await pg.waitForTimeout(300);
    await pg.evaluate(() => { location.hash = '#forest'; });
    await pg.waitForFunction(() => window.currentPlatformMode === 'forest', null, { timeout: 15000 }).catch(() => {});
    await settled();
    expectMode(await shellState(), 'forest', '☀️ Solar clicked, then #forest followed 300 ms later (during the cloud burst): Forest at the end');
    // Hazard Lens over Solar
    await go('solar', 'click');
    await pg.click('label:has(#lens-toggle)');
    await pg.waitForTimeout(1500);
    const hf = () => pg.frames().find(f => f.url().includes('/hazard/'));
    await hf().waitForSelector('#presets button', { timeout: 30000 });
    const presets = await hf().$$eval('#presets button', bs => bs.map(x => x.textContent));
    check(await pg.isVisible('#hazard-lens-overlay') && hf().url().includes('mode=solar') && presets.some(t => /Bhadla Solar Park/.test(t)),
      `Hazard Lens opens over Solar with the solar places (${hf().url().replace(origin, '')}: ${presets.join(' | ')})`);
    await pg.screenshot({ path: `${DIR}/solar-shell-3-lens.png` });
    await hf().press('body', 'Escape');
    await pg.waitForTimeout(800);
    check(!(await pg.isVisible('#hazard-lens-overlay')) && !(await pg.$eval('#lens-toggle', e => e.checked)), 'Esc inside the Lens closes it');
    expectMode(await shellState(), 'solar', 'Solar is still on screen after the Lens');
    await pg.click('label:has(#lens-toggle)');
    await pg.waitForTimeout(800);
    const presets2 = await hf().$$eval('#presets button', bs => bs.map(x => x.textContent));
    check(await pg.isVisible('#hazard-lens-overlay') && presets2.some(t => /Bhadla/.test(t)), 'the Lens opens again with the solar places');
    await pg.focus('#lens-toggle'); await pg.keyboard.press('Escape');
    await pg.waitForTimeout(800);
    check(!(await pg.isVisible('#hazard-lens-overlay')), 'Esc in the shell closes the Lens too');

    // #solar deep link, in a fresh page: Solar at once, no transition, then the app's checks inside the frame
    console.log('\n1b. #solar deep link, and Solar Eyes inside the frame (1440×900)');
    const dp = await ctx.newPage();
    watch(dp, 'shell #solar'); pagesToScan.push([dp, 'shell #solar']);
    await dp.goto(BASE + '/#solar', { waitUntil: 'domcontentloaded' });
    const ds = await dp.evaluate(() => ({ mode: window.currentPlatformMode, solar: document.getElementById('viewport-solar').className, src: document.getElementById('frame-solar').getAttribute('src'),
      sel: ['forest', 'river', 'solar'].map(m => document.getElementById('btn-' + m).getAttribute('aria-selected')).join('/') }));
    check(ds.mode === 'solar' && /\bactive\b/.test(ds.solar) && !/inactive/.test(ds.solar) && ds.src && ds.sel === 'false/false/true',
      `#solar opens Solar at once (${JSON.stringify(ds)})`);
    await dp.waitForLoadState('load');
    const df = () => dp.frames().find(f => f.url().includes('/solar-eyes/'));
    await ready(df());
    const f = df();
    check(await ev(dp, () => getComputedStyle(window.transitionEngine.canvas).display) === 'none', 'no transition plays on the deep link');
    await inside(f, 'in the shell');
    // the mode switch covers nothing of Solar Eyes
    const sw = await rectOf(dp, '#mode-switch');
    const under = [];
    for (const sel of ['.header-brand', '#se-status', '#control-panel', '#se-empty', '#layers', '.leaflet-control-zoom', '.leaflet-control-attribution', '#legend', '#se-menu'])
      if (meets(sw, await rectOf(f, sel))) under.push(sel);
    check(!under.length, `the mode switch (${Math.round(sw.x)},${Math.round(sw.y)} ${Math.round(sw.w)}×${Math.round(sw.h)}) overlaps none of Solar's controls${under.length ? ': overlaps ' + under.join(', ') : ''}`);
    for (const sel of ['.leaflet-control-zoom-in', '.leaflet-control-zoom-out']) {
      const r = await rectOf(f, sel);
      const top = await dp.evaluate(([x, y]) => { const e = document.elementFromPoint(x, y); return e ? e.id || e.tagName : 'none'; }, [r.x + r.w / 2, r.y + r.h / 2]);
      check(top === 'frame-solar' && await hit(f, sel) === 'ok', `${sel}: nothing of the shell or of Solar on top of it (shell: ${top}, frame: ${await hit(f, sel)})`);
    }
    // a rooftop analysis inside the frame, from the left panel: its numbers are compared with the direct page below
    await pinByCoords(f, '28.6139', '77.2090');
    await setRadius(f, 5, 'panel');
    await analyse(f, 'rooftop', 'panel', 28.6139, 5);
    frameRooftop = await readPanel(f, 'result');
    const bx = circleBox(await ev(f, () => window.__solarMap.state.result));
    const inV = await boundsInView(f, ...bx);
    check(inV.ok, `in the frame the circle sits in the visible map (${inV.txt})`);
    await dp.screenshot({ path: `${DIR}/solar-shell-4-frame-rooftop.png` });
    for (const w of [320, 360]) {
      await dp.setViewportSize({ width: w, height: 640 });
      await dp.waitForTimeout(300);
      const s320 = await rectOf(dp, '#mode-switch');
      check(s320.x >= 0 && s320.x + s320.w <= w, `${w} px wide: the mode switch stays inside the screen (${Math.round(s320.x)}–${Math.round(s320.x + s320.w)})`);
    }
    await finish(ctx);
  }

  // ==================================================================================================== 2. the app, opened directly
  async function inside(p, where) {
    const n = await p.$$eval('.leaflet-districts-pane path.leaflet-interactive', ps => ps.length);
    check(n === meta.districts.length && n === 788, `${where}: ${n} district paths drawn (meta.json: ${meta.districts.length})`);
    const h = await p.evaluate(() => { const g = s => document.querySelector(s), hd = g('.header').getBoundingClientRect(), br = g('.header-brand').getBoundingClientRect(), st = g('#se-status').getBoundingClientRect();
      return { h: hd.height, brand: g('.header-brand h1').textContent.trim(), icon: !!g('.brand-icon') && g('.brand-icon').offsetParent !== null, sub: g('.brand-text span').textContent.trim(),
        brandLeft: br.left, pillRight: innerWidth - st.right, pill: g('#se-status-text').textContent.trim(), state: g('#se-status').dataset.state }; });
    check(h.h === 60 && h.brand === 'Solar Eyes' && h.icon && h.brandLeft < 120 && h.pillRight < 60,
      `${where}: 60 px header, brand «${h.brand} · ${h.sub}» on the left, status pill on the right (header ${h.h} px, brand at ${Math.round(h.brandLeft)}, pill ${Math.round(h.pillRight)} px from the right)`);
    check(h.pill === 'Ready to Analyze' && h.state === 'ready', `${where}: status pill «${h.pill}» (${h.state})`);
    check(await p.isVisible('#se-empty') && !(await p.isVisible('#sheet')), `${where}: the right panel shows its empty state when nothing is open`);
    for (const sel of ['.leaflet-control-zoom-in', '.leaflet-control-zoom-out']) check(await hit(p, sel) === 'ok', `${where}: ${sel} is not covered (${await hit(p, sel)})`);
  }

  if (PARTS.includes('app')) {
    console.log('\n2. Solar Eyes opened directly (1440×900)');
    const ctx = await newCtx();
    const p = await ctx.newPage();
    watch(p, 'solar-eyes'); pagesToScan.push([p, 'solar-eyes']);
    // hold meta.json back a moment to see the loading state of the pill
    await ctx.route('**/solar-eyes/data/meta.json', async r => { await sleep(2000); await r.continue(); });
    await p.goto(BASE + '/solar-eyes/', { waitUntil: 'domcontentloaded' });
    await p.waitForTimeout(300);
    const pill0 = [await text(p, '#se-status-text'), await p.$eval('#se-status', e => e.dataset.state)];
    await ready(p);
    await ctx.unroute('**/solar-eyes/data/meta.json');
    check(pill0[0] === 'Loading map data…' && pill0[1] === 'loading', `status pill while the data load: «${pill0[0]}» (${pill0[1]})`);
    check(await p.title() === 'Solar Eyes — India Rooftop & Solar Farm Intelligence', `page title «${await p.title()}»`);
    await inside(p, 'direct');
    // India at a glance: from meta.json, rooftop and farm apart, third-party and official labelled
    const I = meta.india, glance = await text(p, '#se-glance');
    const want = [`${fmt(I.potential_mw)} MW`, `${fmt(I.farm_mw)} MW`, fmt(I.tracker.installs), fmt(I.official.installs)];
    check(want.every(w => glance.includes(w)) && /third-party/.test(glance) && /Lok Sabha USQ 1698/.test(glance) && /never added together/.test(glance),
      `empty state: India at a glance from meta.json (${want.join(', ')}), tracker third-party, Lok Sabha official, never added`);
    await p.screenshot({ path: `${DIR}/solar-app-1-start.png` });

    console.log('\n   search, coordinates, radius');
    await p.fill('#q', 'Jaipur');
    await p.waitForSelector('#sugg li[role=option]', { timeout: 15000 });
    const opts = await p.$$eval('#sugg li[role=option]', ls => ls.map(l => l.innerText.replace(/\s+/g, ' ')));
    const idx = opts.findIndex(o => /^Jaipur\b/.test(o));
    check(idx >= 0, `"Jaipur" suggests places: ${opts.slice(0, 4).join(' | ')}`);
    await p.click(`#sugg li[role=option] >> nth=${Math.max(idx, 0)}`);
    await p.waitForFunction(() => { const s = window.__solarMap.state; return s.pin && s.pin.district === 'Jaipur' && document.querySelector('.leaflet-popup .pick'); }, null, { timeout: 30000 }).catch(() => {});
    const jp = await ev(p, () => { const s = window.__solarMap.state; return s.pin && { d: s.pin.district, lat: s.pin.lat, label: s.pin.label }; });
    const pc = await text(p, '.leaflet-popup .pick .pc');
    check(jp && jp.d === 'Jaipur' && /Jaipur district, Rajasthan/.test(pc), `picking it drops a pin in Jaipur district (${jp && jp.label}; «${pc}»)`);
    check(jp && await p.inputValue('#se-lat') === String(+jp.lat.toFixed(6)) && /Jaipur/.test(await text(p, '#se-pin-hint')), `the left panel names the pin: ${await text(p, '#se-pin-hint')} (lat ${await p.inputValue('#se-lat')})`);
    await p.screenshot({ path: `${DIR}/solar-app-2-jaipur.png` });

    await pinByCoords(p, '28.6139', '77.2090');
    const dd = D[await ev(p, () => window.__solarMap.state.pin.district)];
    check(await text(p, '.leaflet-popup .pick .coord code') === '28.613900, 77.209000' && (await text(p, '.leaflet-popup .pick .pc')).includes(`${dd.name} district, ${dd.state}`),
      `latitude/longitude inputs drop a pin: ${await text(p, '.leaflet-popup .pick .coord code')} · ${await text(p, '.leaflet-popup .pick .pc')}`);
    await p.fill('#se-lat', '51.5'); await p.fill('#se-lon', '-0.12'); await p.click('#se-go');
    await p.waitForTimeout(400);
    const toast1 = await text(p, '#toast');
    check(/outside India/.test(toast1) && await ev(p, () => window.__solarMap.state.pin.lat) === 28.6139 && await p.textContent('#se-lon-p') === 'W',
      `a point outside India is refused, the pin stays: «${toast1}» (prefix ${await p.textContent('#se-lon-p')})`);
    await p.fill('#se-lat', '28.6139'); await p.fill('#se-lon', '77.2090');
    if (!(await p.$('.leaflet-popup #pk-r'))) { await pinByCoords(p, '28.6139', '77.2090'); }
    await setRadius(p, 3, 'panel');
    const r1 = { pk: await p.inputValue('.leaflet-popup #pk-r'), pko: await text(p, '.leaflet-popup #pk-o'), out: await text(p, '#se-rval'), circle: await previewRadius(p) };
    check(r1.pk === '3' && r1.pko === '3 km' && r1.out === '3 km' && r1.circle === 3000, `left slider 3 km → popup slider ${r1.pk} (${r1.pko}), label ${r1.out}, dashed circle ${r1.circle} m`);
    await setRadius(p, 2.5, 'popup');
    const r2 = { se: await p.inputValue('#se-radius'), out: await text(p, '#se-rval'), circle: await previewRadius(p), hint: await text(p, '#se-pin-hint') };
    check(r2.se === '2.5' && r2.out === '2.5 km' && r2.circle === 2500 && /2\.5 km/.test(r2.hint), `popup slider 2.5 km → left slider ${r2.se} (${r2.out}), dashed circle ${r2.circle} m, hint «${r2.hint}»`);
    check(await p.$eval('#se-radius', e => +e.max) === meta.max_radius_km && await text(p, '#se-rmax') === `${meta.max_radius_km} km`, `slider maximum from meta.json: ${meta.max_radius_km} km`);
    await setRadius(p, 5, 'panel');

    console.log('\n   rooftop and farm analyses, from the left panel and the pin popup');
    await analyse(p, 'rooftop', 'panel', 28.6139, 5);
    const sh = await rectOf(p, '#sheet'), mp = await rectOf(p, '#map');
    check(!(await p.isVisible('#se-empty')) && sh.x >= mp.x + mp.w - 2 && Math.abs(sh.x + sh.w - 1440) < 2, `results open in the right panel (sheet x ${Math.round(sh.x)}–${Math.round(sh.x + sh.w)}, map ends at ${Math.round(mp.x + mp.w)}), empty state hidden`);
    check(await tc(p, '#sh-kicker') === 'Rooftop solar · 5 km around' && /candidate home-size roofs/.test(await text(p, '#sh-body')), `«Analyse Rooftop Solar» (left panel): ${await tc(p, '#sh-kicker')} · ${(await text(p, '.hero')).slice(0, 80)}`);
    let inV = await boundsInView(p, ...circleBox(await ev(p, () => window.__solarMap.state.result)));
    check(inV.ok, `the rooftop circle lands in the visible map (${inV.txt})`);
    for (const sel of ['.leaflet-control-zoom-in', '.leaflet-control-zoom-out']) check(await hit(p, sel) === 'ok', `with results open, ${sel} is not covered (${await hit(p, sel)})`);
    {
      const keys = await p.$$eval('#legend .lgd', ls => ls.filter(l => l.getBoundingClientRect().height > 0).map(l => l.textContent.trim().slice(0, 28)));
      const lg = await rectOf(p, '#legend');
      const [, ly1] = await toPage(p, ...circleBox(await ev(p, () => window.__solarMap.state.result)).slice(0, 2));   // its south-west corner
      check(keys.length === 4 && /Home-size roofs/.test(keys[0]) && ly1 <= lg.y, `with a result the legend shows only its key (${keys.length} lines: ${keys.join(' | ')}) and the circle ends above it (circle bottom ${Math.round(ly1)}, legend top ${Math.round(lg.y)})`);
    }
    const lay = [];
    for (const [a, c] of [['#layers', '#legend'], ['#layers', '.leaflet-control-zoom'], ['#legend', '.leaflet-control-zoom'], ['#layers', '#sheet'], ['#layers', '#control-panel'], ['.leaflet-control-attribution', '#sheet'], ['#legend', '#control-panel']])
      if (meets(await rectOf(p, a), await rectOf(p, c))) lay.push(`${a}×${c}`);
    check(!lay.length, `layers bar, legend, zoom buttons, credits and panels do not overlap${lay.length ? ': ' + lay.join(', ') : ''}`);
    await p.screenshot({ path: `${DIR}/solar-app-3-rooftop-delhi.png` });
    const roofPanel = await readPanel(p, 'result');
    await p.click('#sh-body .tabs button.farm');
    await p.waitForFunction(() => window.__solarMap.state.mode === 'farm' && window.__solarMap.state.sheet === 'analysis', null, { timeout: 60000 });
    await idle(p, 1300);
    check(/kWh/.test(await text(p, '#sh-body')) && await tc(p, '#sh-kicker') === 'Solar farm · 5 km around', `the Solar farm tab switches the panel: ${await tc(p, '#sh-kicker')}`);
    // the left panel's rooftop button again at the same pin gives the same panel
    await analyse(p, 'rooftop', 'panel', 28.6139, 5);
    const again = await readPanel(p, 'result');
    check(again.tc === roofPanel.tc && again.json === roofPanel.json, 'the same pin and radius again: the same rooftop panel and analysis');

    // farm from the pin popup near Jaisalmer, then the left panel's farm button: the same panel
    await reset(p);
    await pinBySearch(p, '26.9157', '70.9083');
    await setRadius(p, 15, 'popup');
    await analyse(p, 'farm', 'popup', 26.9157, 15);
    const farmPopup = await readPanel(p, 'result');
    const nf = await ev(p, () => window.__solarMap.state.result.farms.length);
    check(/MW of solar farm/.test(farmPopup.text) && nf > 0, `«Solar farm» from the pin popup: ${(await text(p, '.hero')).slice(0, 90)} (${nf} candidate sites)`);
    inV = await boundsInView(p, ...circleBox(await ev(p, () => window.__solarMap.state.result)));
    check(inV.ok, `the 15 km farm circle lands in the visible map (${inV.txt})`);
    await p.screenshot({ path: `${DIR}/solar-app-4-farm-jaisalmer.png` });
    await analyse(p, 'farm', 'panel', 26.9157, 15);
    const farmPanel = await readPanel(p, 'result');
    check(farmPanel.tc === farmPopup.tc && farmPanel.json === farmPopup.json, '«Find Solar Farm Land» (left panel) gives the same panel as the popup');
    await p.click('#sh-body [data-farm]');
    await p.waitForSelector('.leaflet-popup [data-custom]', { timeout: 15000 }).catch(() => {});
    check(!!(await p.$('.leaflet-popup [data-custom]')), 'clicking a candidate site zooms to it and offers «Custom solar area»');
    await p.click('.leaflet-popup [data-custom]');
    await p.waitForTimeout(500);
    check(await text(p, '#sh-title') === 'Custom solar area' && await ev(p, () => !!window.__solarMap.state.draw), 'Custom solar area turns the drawing tool on');
    await p.click('#sh-body [data-cu="done"]');
    check(await ev(p, () => !window.__solarMap.state.draw), 'Done leaves the drawing tool');
    await reset(p);
    // the popup's rooftop button, and the left buttons with no pin
    await pinBySearch(p, '12.9716', '77.5946');
    await setRadius(p, 3, 'popup');
    await analyse(p, 'rooftop', 'popup', 12.9716, 3);
    check(await tc(p, '#sh-kicker') === 'Rooftop solar · 3 km around', `«Rooftop solar» from the pin popup: ${await tc(p, '#sh-kicker')} · ${await text(p, '#sh-title')}`);
    await reset(p);
    await p.click('#se-rooftop');
    await p.waitForTimeout(300);
    check(/Pick a spot first/.test(await text(p, '#toast')) && await p.isVisible('#se-empty'), `with no pin the analyse button explains: «${await text(p, '#toast')}»`);
    check(await p.inputValue('#se-lat') === '' && await p.inputValue('#se-lon') === '' && await p.getAttribute('#se-lat', 'placeholder') === 'e.g. 28.61',
      `× cleared the coordinate fields that showed the pin (placeholders «${await p.getAttribute('#se-lat', 'placeholder')}», «${await p.getAttribute('#se-lon', 'placeholder')}»)`);
    const rNow = await ev(p, () => window.__solarMap.state.radius);
    await p.fill('#se-lat', '26.9124'); await p.fill('#se-lon', '75.7873');
    await analyse(p, 'rooftop', 'panel', 26.9124, rNow);
    check(await ev(p, () => window.__solarMap.state.result.lon) === 75.7873, `no pin, coordinates typed (no 🔍): «Analyse Rooftop Solar» goes there and analyses it (${await tc(p, '#sh-kicker')} · ${await text(p, '#sh-title')})`);
    await p.fill('#se-lat', '28.6139'); await p.fill('#se-lon', '77.2090');
    await analyse(p, 'farm', 'panel', 28.6139, rNow);
    const typed = await ev(p, () => { const s = window.__solarMap.state; return { pin: [s.pin.lat, s.pin.lon], res: [s.result.lat, s.result.lon], lat: document.getElementById('se-lat').value, lon: document.getElementById('se-lon').value }; });
    check(typed.res.join() === '28.6139,77.209' && typed.pin.join() === '28.6139,77.209' && typed.lat === '28.6139' && typed.lon === '77.209',
      `a pin elsewhere and new coordinates typed: «Find Solar Farm Land» analyses the typed point (${JSON.stringify(typed)})`);
    await p.fill('#se-lon', '');
    await p.click('#se-rooftop'); await p.waitForTimeout(300);
    check(/Enter a latitude and a longitude/.test(await text(p, '#toast')) && await ev(p, () => window.__solarMap.state.mode) === 'farm', `one field emptied: the analyse button asks for both (${await text(p, '#toast')})`);
    await reset(p);

    console.log('\n   district double-click, India & State totals, About, Review, drawing');
    const dv = await districtView(p, 'Bhopal');
    check(dv && dv.kicker.startsWith('District · all solar') && dv.title === 'Bhopal' && /MW possible on rooftops/.test(dv.text) && /MW possible as solar farms/.test(dv.text),
      `double-click on Bhopal opens its district panel (${dv && dv.kicker}), rooftop and farm shown apart`);
    const bb = D.Bhopal.bbox || await ev(p, () => window.__solarMap.store().district('Bhopal').bbox);
    inV = await boundsInView(p, bb[1], bb[0], bb[3], bb[2]);
    check(inV.ok, `the district fits the visible map (${inV.txt})`);
    await p.screenshot({ path: `${DIR}/solar-app-5-district-bhopal.png` });
    await p.click('#sh-body [data-draw]');
    await p.waitForTimeout(400);
    check(await text(p, '#sh-title') === 'Custom solar area' && await ev(p, () => !!window.__solarMap.state.draw), "the district panel's «Draw your own solar area» starts the tool");
    await reset(p);
    await ev(p, () => { if (window.__solarMap.state.draw) document.querySelector('#sh-body [data-cu="done"]')?.click(); });
    await reset(p);

    await p.click('#t-state');
    await p.waitForFunction(() => document.getElementById('sh-title').textContent === 'India', null, { timeout: 15000 });
    await idle(p, 900);
    const rows = await p.$$eval('.st-table tbody tr', t => t.map(r => r.dataset.state));
    const body = await text(p, '#sh-body');
    check(rows.length === meta.states.length && body.includes(fmt(I.tracker.installs)) && body.includes(fmt(I.official.installs)) && /third-party/.test(body) && /Lok Sabha USQ 1698/.test(body),
      `India & State Totals: ${rows.length} state rows, tracker ${fmt(I.tracker.installs)} (third-party) and official ${fmt(I.official.installs)}`);
    check(await p.$eval('#t-state', e => e.classList.contains('on') && e.getAttribute('aria-pressed') === 'true'), 'the India & State Totals button shows it is on');
    const fitT = await p.$eval('.st-wrap', e => ({ sw: e.scrollWidth, cw: e.clientWidth, cols: e.querySelectorAll('thead th').length }));
    check(fitT.cols === 5 && fitT.sw <= fitT.cw + 1, `the states table shows all ${fitT.cols} columns without scrolling sideways (${fitT.sw}/${fitT.cw} px)`);
    await p.screenshot({ path: `${DIR}/solar-app-6-india.png` });
    const offRank = meta.states.map(s => [s.name, states[s.name].official?.installs ?? null]);
    const desc = offRank.filter(r => r[1] !== null).sort((a, c) => c[1] - a[1]), asc = [...desc].reverse();
    await p.click('.st-table [data-sort="official"]'); await p.waitForTimeout(250);
    const r1st = await p.$$eval('.st-table tbody tr', t => t.map(r => r.dataset.state));
    await p.click('.st-table [data-sort="official"]'); await p.waitForTimeout(250);
    const r2nd = await p.$$eval('.st-table tbody tr', t => t.map(r => r.dataset.state));
    await p.click('.st-table [data-sort="roof"]'); await p.waitForTimeout(250);
    const rRoof = await p.$$eval('.st-table tbody tr', t => t.map(r => r.dataset.state));
    const topRoof = [...meta.states].sort((a, c) => (states[c.name].potential_mw ?? -1) - (states[a.name].potential_mw ?? -1))[0].name;
    check(r1st[0] === desc[0][0] && r2nd[0] === asc[0][0] && rRoof[0] === topRoof && await p.$eval('.st-table [data-sort="roof"]', e => e.closest('th').getAttribute('aria-sort')) === 'descending',
      `sorting the state table: official ▼ ${r1st[0]}, official ▲ ${r2nd[0]}, rooftop MW ▼ ${rRoof[0]}`);
    await p.click('.st-table tbody tr[data-state="Rajasthan"]');
    await p.waitForFunction(() => document.getElementById('sh-title').textContent === 'Rajasthan', null, { timeout: 15000 });
    await idle(p, 1200);
    const nUnits = await p.$$eval('#sh-body .list > .item', l => l.length);
    const rb = states.Rajasthan.bbox;
    check(nUnits === states.Rajasthan.units.length && /State or union territory/.test(await tc(p, '#sh-kicker')) && await ev(p, ([a, o]) => window.__solarMap.map.getBounds().contains([a, o]), [(rb[1] + rb[3]) / 2, (rb[0] + rb[2]) / 2]),
      `state drill-down: Rajasthan lists ${nUnits} ranking units (states.json ${states.Rajasthan.units.length}), the map moves there`);
    await p.click('#sh-body [data-back]');
    await p.waitForFunction(() => document.getElementById('sh-title').textContent === 'India', null, { timeout: 15000 });
    check(true, '‹ All of India goes back');
    await p.click('#sh-close');
    await p.waitForTimeout(300);
    check(!(await p.isVisible('#sheet')) && await p.isVisible('#se-empty'), '× closes the panel, the empty state is back');

    await p.click('#t-about');
    await p.waitForTimeout(500);
    const about = await text(p, '#sh-body');
    const lines = ['Google-Microsoft Open Buildings by VIDA (ODbL 1.0)', '© OpenStreetMap contributors (ODbL 1.0)', 'DataMeet', 'CC BY 4.0', 'NASA Langley Research Center POWER Project',
      'Lok Sabha USQ 1698 (MNRE)', 'Solentra PM Surya Ghar tracker (third-party', 'Leaflet (BSD-2-Clause)', 'not an authoritative depiction'];
    const missing = lines.filter(l => !about.includes(l));
    check(await text(p, '#sh-title') === 'What this map shows' && !missing.length, `About carries the ODbL / CC BY attributions and the labels${missing.length ? ' — MISSING: ' + missing.join('; ') : ''}`);
    check(await p.$eval(`#sh-body a[href="${REPO_URL}"]`, a => a.textContent.trim()).catch(() => '') === 'Source code', 'About links the source code');
    const attr = await text(p, '.leaflet-control-attribution');
    const attrWant = ['OpenStreetMap', 'Open Buildings by VIDA (ODbL)', 'ESA WorldCover 2021 (CC BY 4.0)', 'DataMeet (CC BY 4.0)', 'NASA POWER', 'Copernicus DEM'];
    check(attrWant.every(w => attr.includes(w)), `map credits: «${attr.slice(0, 200)}»`);
    check((await (await p.request.get(BASE + '/solar-eyes/DATA-LICENCES.md')).text()).includes('ODbL'), 'DATA-LICENCES.md is served');
    await p.screenshot({ path: `${DIR}/solar-app-7-about.png` });
    await p.keyboard.press('Escape');
    await p.waitForTimeout(300);
    check(!(await p.isVisible('#sheet')), 'Esc closes About');

    await p.click('#t-review');
    await p.waitForTimeout(1200);
    const rv = await ev(p, () => ({ title: document.getElementById('sh-title').textContent, sat: document.querySelector('[data-base="sat"]').getAttribute('aria-checked'), chk: document.getElementById('se-sat').checked, review: window.__solarMap.state.review }));
    check(/Review mode/.test(rv.title) && rv.sat === 'true' && rv.chk && rv.review, `Review mode opens on the satellite view (${JSON.stringify(rv)})`);
    await p.screenshot({ path: `${DIR}/solar-app-8-review.png` });
    await p.click('#se-farm');
    await p.waitForTimeout(300);
    check(/Review mode is on/.test(await text(p, '#toast')), `in Review mode the analyse buttons refuse: «${await text(p, '#toast')}»`);
    await p.click('#sh-close');
    await idle(p, 600);
    const rv2 = await ev(p, () => ({ hidden: document.getElementById('sheet').hidden, map: document.querySelector('[data-base="map"]').getAttribute('aria-checked'), chk: document.getElementById('se-sat').checked, review: window.__solarMap.state.review, solar: window.__solarMap.solarOn() }));
    check(rv2.hidden && rv2.map === 'true' && !rv2.chk && !rv2.review && rv2.solar, `closing Review restores the map and the solar layer (${JSON.stringify(rv2)})`);

    // the drawing tool from the left panel: a rectangle by two clicks, then Done, then close
    await pinByCoords(p, '28.6139', '77.2090');
    await p.click('#se-draw');
    await p.waitForTimeout(500);
    const dr = await ev(p, () => ({ on: !!window.__solarMap.state.draw, z: window.__solarMap.map.getZoom(), title: document.getElementById('sh-title').textContent }));
    check(dr.on && dr.z >= 12 && dr.title === 'Custom solar area', `«Draw Your Own Solar Area» opens the tool at zoom ${dr.z}`);
    const v = await openMap(p);
    const cx = (v.left + v.right) / 2, cy = (v.top + v.bottom) / 2;
    await p.mouse.click(cx - 80, cy - 60); await p.waitForTimeout(350);
    await p.mouse.click(cx + 80, cy + 60); await p.waitForTimeout(500);
    const shapes = await ev(p, () => window.__solarMap.state.custom && window.__solarMap.state.custom.shapes.length);
    check(shapes === 1 && /total land drawn/.test(await text(p, '#sh-body')), `two corners make a rectangle (${shapes} shape): ${(await text(p, '.hero')).slice(0, 80)}`);
    await p.screenshot({ path: `${DIR}/solar-app-9-draw.png` });
    await p.click('#sh-body [data-cu="done"]');
    await p.waitForTimeout(300);
    check(await ev(p, () => !window.__solarMap.state.draw && window.__solarMap.map.getMinZoom() === 4) && /Draw more shapes/.test(await text(p, '#sh-body')), 'Done closes the tool, keeps the shape, lifts the zoom limit');
    await p.click('#sh-close');
    await p.waitForTimeout(300);
    check(await ev(p, () => !window.__solarMap.state.custom) && await p.isVisible('#se-empty'), '× clears the drawn area');

    console.log('\n   the Map Layers bar');
    await setView(p, 22, 80, 5);
    await p.click('label:has(#l-subs)');
    await idle(p);
    const zh = await ev(p, () => ['solar', 'cities', 'subs'].map(k => document.getElementById('zh-' + k)).map(e => (e.hidden ? '' : e.textContent)));
    check(zh.every(t => /Zoom in/.test(t)) && await p.$$eval('.sub-dot', s => s.length) === 0, `at national zoom the switches say they need zoom: ${zh.join(' | ')}`);
    await setView(p, 28.6139, 77.2090, 11);
    await p.waitForFunction(() => { const m = window.__solarMap; return m.view.solar && m.view.solar.mode === 'detail' && m.solarMarkers.size > 0; }, null, { timeout: 60000 }).catch(() => {});
    await idle(p, 500);
    const L1 = await ev(p, () => ({ mode: window.__solarMap.view.solar && window.__solarMap.view.solar.mode, markers: window.__solarMap.solarMarkers.size, dots: document.querySelectorAll('.solar-dot, .plant-ic').length,
      cities: document.querySelectorAll('.city-dot').length, subs: document.querySelectorAll('.sub-dot').length }));
    check(L1.mode === 'detail' && L1.markers > 0 && L1.dots > 0, `zoom 11 in Delhi: mapped solar drawn in detail (${L1.markers} features, ${L1.dots} markers)`);
    check(L1.cities > 0 && L1.subs > 0, `cities (${L1.cities}) and substations (${L1.subs}) drawn`);
    await p.screenshot({ path: `${DIR}/solar-app-10-layers-delhi.png` });
    await p.click('label:has(#l-solar)'); await idle(p);
    await p.click('label:has(#l-cities)'); await idle(p);
    await p.click('label:has(#l-subs)'); await idle(p);
    const L2 = await ev(p, () => ({ on: window.__solarMap.solarOn(), dots: document.querySelectorAll('.solar-dot, .plant-ic').length, cities: document.querySelectorAll('.city-dot').length, subs: document.querySelectorAll('.sub-dot').length }));
    check(!L2.on && L2.dots === 0 && L2.cities === 0 && L2.subs === 0, `switching them off clears mapped solar, cities and substations (${JSON.stringify(L2)})`);
    await p.click('label:has(#l-solar)'); await p.click('label:has(#l-cities)'); await idle(p, 600);
    const L3 = await ev(p, () => ({ on: window.__solarMap.solarOn(), dots: document.querySelectorAll('.solar-dot, .plant-ic').length, cities: document.querySelectorAll('.city-dot').length }));
    check(L3.on && L3.dots > 0 && L3.cities > 0, `switching mapped solar and cities back on draws them again (${JSON.stringify(L3)})`);
    await p.click('label:has(#se-sat)'); await p.waitForTimeout(800);
    const sat = await ev(p, () => ({ aria: document.querySelector('[data-base="sat"]').getAttribute('aria-checked'), esri: !!document.querySelector('img.leaflet-tile[src*="arcgisonline"]'), osm: !!document.querySelector('.base-osm') }));
    check(sat.aria === 'true' && sat.esri && !sat.osm, `Satellite switch: satellite base map (${JSON.stringify(sat)})`);
    await p.screenshot({ path: `${DIR}/solar-app-11-satellite.png` });
    await p.click('label:has(#se-sat)'); await p.waitForTimeout(500);
    check(await ev(p, () => document.querySelector('[data-base="map"]').getAttribute('aria-checked') === 'true' && !!document.querySelector('.base-osm')), 'Satellite off: back to the street map');
    await finish(ctx);
  }

  // ==================================================================================================== 3. phone 390×844
  if (PARTS.includes('phone')) {
    console.log('\n3. Phone 390×844: Solar Eyes alone, then inside the shell');
    const phone = { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 };
    const DRAWER = ['#q', '#se-lat', '#se-lon', '#se-go', '#se-radius', '#se-rooftop', '#se-farm', '#se-draw', '#t-state', '#t-review', '#t-about',
      'label:has(#se-sat)', 'label:has(#l-solar)', 'label:has(#l-cities)', 'label:has(#l-subs)'];
    for (const [url, where] of [[BASE + '/solar-eyes/', 'phone'], [BASE + '/#solar', 'phone in the shell']]) {
      const ctx = await newCtx(phone);
      const pg = await ctx.newPage();
      watch(pg, where); pagesToScan.push([pg, where]);
      await pg.goto(url, { waitUntil: 'load' });
      const p = url.includes('#solar') ? await (async () => { await pg.waitForTimeout(500); return pg.frames().find(f => f.url().includes('/solar-eyes/')); })() : pg;
      await ready(p);
      const shell = p !== pg;
      const sw = shell ? await rectOf(pg, '#mode-switch') : null;
      /** reachable: on top in Solar Eyes and, in the shell, not under the mode switch */
      const reach = async sel => {
        await p.$eval(sel, e => e.scrollIntoView({ block: 'center' })).catch(() => {});
        await p.waitForTimeout(60);
        const h = await hit(p, sel);
        if (h !== 'ok') return h;
        if (!shell) return 'ok';
        const r = await rectOf(p, sel);
        const top = await pg.evaluate(([x, y]) => { const e = document.elementFromPoint(x, y); return e ? e.id || e.className || e.tagName : 'none'; }, [r.x + r.w / 2, r.y + r.h / 2]);
        return top === 'frame-solar' ? (meets(sw, r) ? 'partly under the mode switch' : 'ok') : `under the shell's ${top}`;
      };
      if (shell) check(sw.y > 844 / 2, `${where}: the mode switch sits at the bottom (y ${Math.round(sw.y)}–${Math.round(sw.y + sw.h)})`);
      const top = [];
      for (const sel of ['#se-menu', '.header-brand', '#se-status', '.leaflet-control-zoom-in', '.leaflet-control-zoom-out', '.leaflet-control-attribution']) { const h = await reach(sel); if (h !== 'ok') top.push(`${sel}: ${h}`); }
      check(!top.length, `${where}: menu, brand, status pill, zoom buttons and credits reachable${top.length ? ' — ' + top.join('; ') : ''}`);
      await pg.screenshot({ path: `${DIR}/solar-${shell ? 'shell-' : ''}phone-1-start.png` });
      await p.tap('#se-menu');
      await p.waitForTimeout(500);
      check(await p.$eval('#control-panel', e => e.classList.contains('open')), `${where}: ☰ opens the controls drawer`);
      const bad = [];
      for (const sel of DRAWER) { const h = await reach(sel); if (h !== 'ok') bad.push(`${sel}: ${h}`); }
      check(!bad.length, `${where}: all ${DRAWER.length} drawer controls reachable (search, coordinates, radius, the three actions, totals/review/about, the four layer switches)${bad.length ? ' — ' + bad.join('; ') : ''}`);
      await p.$eval('#control-panel', e => e.scrollTo(0, 0));
      await pg.screenshot({ path: `${DIR}/solar-${shell ? 'shell-' : ''}phone-2-drawer.png` });
      await p.fill('#se-lat', '28.6139'); await p.fill('#se-lon', '77.2090');
      await p.tap('#se-go');
      await waitPin(p, 28.6139, 77.209);
      check(!(await p.$eval('#control-panel', e => e.classList.contains('open'))), `${where}: the drawer closes when the pin drops`);
      await p.tap('#se-menu'); await p.waitForTimeout(400);
      await p.tap('#se-rooftop');
      await p.waitForFunction(() => { const s = window.__solarMap.state; return s.result && s.sheet === 'analysis'; }, null, { timeout: 120000 });
      await idle(p, 1500);
      const shr = await rectOf(p, '#sheet');
      const res = await ev(p, () => window.__solarMap.state.result);
      const [ccx, ccy] = await toPage(p, res.lat, res.lon);
      check(shr.y + shr.h <= 844 && shr.y > 844 * 0.3 && ccy < shr.y && ccy > 60, `${where}: rooftop results as a bottom sheet (y ${Math.round(shr.y)}–${Math.round(shr.y + shr.h)}), the circle's centre above it (y ${Math.round(ccy)})`);
      if (shell) check(shr.y + shr.h <= sw.y + 1, `${where}: the sheet ends above the mode switch (${Math.round(shr.y + shr.h)} ≤ ${Math.round(sw.y)})`);
      const closeH = await reach('#sh-close');
      check(closeH === 'ok', `${where}: the sheet's × is reachable (${closeH})`);
      const zb = [];
      for (const sel of ['.leaflet-control-zoom-in', '.leaflet-control-zoom-out']) { const h = await reach(sel); if (h !== 'ok') zb.push(`${sel}: ${h}`); }
      check(!zb.length, `${where}: zoom buttons reachable with the sheet open${zb.length ? ' — ' + zb.join('; ') + '' : ' (they sit above the sheet)'}`);
      await pg.screenshot({ path: `${DIR}/solar-${shell ? 'shell-' : ''}phone-3-rooftop.png` });
      await p.tap('#sh-close'); await p.waitForTimeout(400);
      await p.tap('#se-menu'); await p.waitForTimeout(400);
      await p.tap('#t-state');
      await p.waitForFunction(() => document.getElementById('sh-title').textContent === 'India', null, { timeout: 15000 }).catch(() => {});
      await idle(p, 900);
      const tbl = await p.$eval('.st-wrap', e => ({ fits: e.getBoundingClientRect().right <= innerWidth + 1 && e.scrollWidth <= e.clientWidth + 1, rows: e.querySelectorAll('tbody tr').length })).catch(() => null);
      check(tbl && tbl.rows === meta.states.length && tbl.fits && !(await p.$eval('#control-panel', e => e.classList.contains('open'))), `${where}: India & State Totals opens from the drawer (${tbl && tbl.rows} rows, table inside the screen, all five columns without sideways scrolling)`);
      await pg.screenshot({ path: `${DIR}/solar-${shell ? 'shell-' : ''}phone-4-india.png` });
      await finish(ctx);
    }
  }

  // ==================================================================================================== 4. parity with the original map
  if (PARTS.includes('parity')) {
    console.log(`\n4. Parity: every number of the result panels, Solar Eyes (${BASE}/solar-eyes/) vs the original India Solar Map (${ORIG}/)`);
    const oc = await newCtx(), sc = await newCtx();
    const o = await oc.newPage(), s = await sc.newPage();
    watch(o, 'original', true); watch(s, 'parity solar-eyes');
    pagesToScan.push([s, 'parity solar-eyes']);
    await Promise.all([o.goto(ORIG + '/', { waitUntil: 'load' }), s.goto(BASE + '/solar-eyes/', { waitUntil: 'load' })]);
    await Promise.all([ready(o), ready(s)]);
    check(await o.title() === 'India Solar Map', `the original map is running at ${ORIG} («${await o.title()}»)`);
    const code = async u => sha(await (await s.request.get(u)).text());
    check(await code(ORIG + '/js/analysis.js') === await code(BASE + '/solar-eyes/js/analysis.js') && await code(ORIG + '/data/meta.json') === await code(BASE + '/solar-eyes/data/meta.json'),
      'both serve the same analysis.js and meta.json');

    // (a) rooftop, New Delhi, 5 km: original = search + popup; Solar Eyes = coordinate inputs + left slider + left button
    console.log('\n   (a) rooftop, New Delhi 28.6139, 77.2090, 5 km');
    await pinBySearch(o, '28.6139', '77.2090');
    await pinByCoords(s, '28.6139', '77.2090');
    compare('(a) pin popup', { kicker: '', title: '', text: await text(o, '.leaflet-popup .pick'), tc: await tc(o, '.leaflet-popup .pick') },
      { kicker: '', title: '', text: await text(s, '.leaflet-popup .pick'), tc: await tc(s, '.leaflet-popup .pick') });
    await setRadius(o, 5, 'popup'); await setRadius(s, 5, 'panel');
    await analyse(o, 'rooftop', 'popup', 28.6139, 5); await analyse(s, 'rooftop', 'panel', 28.6139, 5);
    const aO = await readPanel(o, 'result'), aS = await readPanel(s, 'result');
    compare('(a) rooftop New Delhi 5 km', aO, aS);
    if (frameRooftop) compare('(a) the same, read inside the Earth Eyes shell frame', aO, frameRooftop);
    await o.screenshot({ path: `${DIR}/solar-parity-a-original.png` }); await s.screenshot({ path: `${DIR}/solar-parity-a-solar-eyes.png` });
    await o.click('#sh-body .tabs button.farm'); await s.click('#sh-body .tabs button.farm');
    for (const p of [o, s]) { await p.waitForFunction(() => window.__solarMap.state.mode === 'farm' && window.__solarMap.state.sheet === 'analysis', null, { timeout: 60000 }); await idle(p, 1300); }
    compare('(a2) solar farm tab, New Delhi 5 km', await readPanel(o, 'result'), await readPanel(s, 'result'));

    // (b) rooftop, Bengaluru, 3 km: both by search, both from the pin popup
    console.log('\n   (b) rooftop, Bengaluru 12.9716, 77.5946, 3 km');
    for (const p of [o, s]) { await reset(p); await pinBySearch(p, '12.9716', '77.5946'); await setRadius(p, 3, 'popup'); await analyse(p, 'rooftop', 'popup', 12.9716, 3); }
    compare('(b) rooftop Bengaluru 3 km', await readPanel(o, 'result'), await readPanel(s, 'result'));
    await o.screenshot({ path: `${DIR}/solar-parity-b-original.png` }); await s.screenshot({ path: `${DIR}/solar-parity-b-solar-eyes.png` });

    // (c) solar farm near Jaisalmer, 15 km (analysis.js on data/: 15 of 33 open-land patches pass there)
    console.log('\n   (c) solar farm, near Jaisalmer 26.9157, 70.9083, 15 km');
    await reset(o); await pinBySearch(o, '26.9157', '70.9083'); await setRadius(o, 15, 'popup'); await analyse(o, 'farm', 'popup', 26.9157, 15);
    await reset(s); await pinByCoords(s, '26.9157', '70.9083'); await setRadius(s, 15, 'panel'); await analyse(s, 'farm', 'panel', 26.9157, 15);
    const cO = await readPanel(o, 'result'), cS = await readPanel(s, 'result');
    check(/MW of solar farm/.test(cS.text) && JSON.parse(cS.json).farms.length > 0, `the farm circle finds sites (${JSON.parse(cS.json).farms.length} candidate sites, ${JSON.parse(cS.json).farm.patches} of ${JSON.parse(cS.json).farm.patches_any} patches pass)`);
    compare('(c) solar farm Jaisalmer 15 km', cO, cS);
    await o.screenshot({ path: `${DIR}/solar-parity-c-original.png` }); await s.screenshot({ path: `${DIR}/solar-parity-c-solar-eyes.png` });
    await o.click('#sh-body .tabs button.rooftop'); await s.click('#sh-body .tabs button.rooftop');
    for (const p of [o, s]) { await p.waitForFunction(() => window.__solarMap.state.mode === 'rooftop' && window.__solarMap.state.sheet === 'analysis', null, { timeout: 60000 }); await idle(p, 1300); }
    compare('(c2) rooftop tab, Jaisalmer 15 km', await readPanel(o, 'result'), await readPanel(s, 'result'));

    // (d) district views (double-click): Bhopal (listed on its own), New Delhi (counted with Delhi's other districts)
    for (const key of ['Bhopal', 'New Delhi']) {
      console.log(`\n   (d) district view, ${key} (double-click)`);
      const dO = await districtView(o, key), dS = await districtView(s, key);
      compare(`(d) district ${key}`, dO, dS);
      await o.screenshot({ path: `${DIR}/solar-parity-d-${key.replace(/\s/g, '')}-original.png` }); await s.screenshot({ path: `${DIR}/solar-parity-d-${key.replace(/\s/g, '')}-solar-eyes.png` });
    }

    // (e) India panel, its sorted table and (f) a state drill-down
    console.log('\n   (e) India panel and (f) Rajasthan drill-down');
    for (const p of [o, s]) { await reset(p); await p.click('#t-state'); await p.waitForFunction(() => document.getElementById('sh-title').textContent === 'India', null, { timeout: 15000 }); await idle(p, 900); }
    compare('(e) India panel', await readPanel(o, null), await readPanel(s, null));
    for (const p of [o, s]) { await p.click('.st-table [data-sort="farm"]'); await p.waitForTimeout(300); }
    const so = await o.$$eval('.st-table tbody tr', t => t.map(r => r.innerText.replace(/\s+/g, ' ')).join('\n')), ss = await s.$$eval('.st-table tbody tr', t => t.map(r => r.innerText.replace(/\s+/g, ' ')).join('\n'));
    check(so === ss && so.length > 0, `(e) state table sorted by farm MW: same rows in the same order (first: ${ss.split('\n')[0]})`);
    for (const p of [o, s]) { await p.click('.st-table tbody tr[data-state="Rajasthan"]'); await p.waitForFunction(() => document.getElementById('sh-title').textContent === 'Rajasthan', null, { timeout: 15000 }); await idle(p, 1200); }
    compare('(f) Rajasthan panel', await readPanel(o, null), await readPanel(s, null));
    await finish(oc); await finish(sc);
  }

  // ---------------------------------------------------------------- errors
  for (const [pg, label] of pagesToScan) if (!pg.isClosed()) await frameErrors(pg, label);
  const uniq = a => [...new Set(a)];
  console.log(`\nAI answers (HTTP 503 without .env, expected): ${errs.ai503.length ? '\n   ' + uniq(errs.ai503).join('\n   ') : 'none'}`);
  const kinds = {};
  for (const e of uniq(errs.external)) { const k = e.replace(/^[^:]+: /, '').replace(/ \(https?:.*\)$/, ' (internet)').replace(/https?:\/\/([^/\s]+)\S*/g, '$1').slice(0, 90); kinds[k] = (kinds[k] || 0) + 1; }
  console.log(`Internet (base-map tiles, fonts) and aborted tile loads, not counted: ${uniq(errs.external).length}${Object.keys(kinds).length ? '\n   ' + Object.entries(kinds).map(([k, n]) => `${n} × ${k}`).join('\n   ') : ''}`);
  if (errs.reference.length) console.log(`The original map's own errors (reference, not counted):\n   ${uniq(errs.reference).join('\n   ')}`);
  check(!errs.app.length, `no console errors, page errors or failed requests in the shell, its frames or Solar Eyes${errs.app.length ? ':\n      ' + uniq(errs.app).join('\n      ') : ''}`);
  console.log(`\n${passes} passed, ${failures} failed (${Math.round((Date.now() - t0) / 1000)} s)`);
  console.log(failures ? `${failures} FAILED` : 'ALL PASSED');
  await b.close();
  process.exit(failures ? 1 : 0);
})().catch(e => { console.error(e); process.exit(1); });
