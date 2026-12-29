// Starts the real server (no AI keys, no network needed) and replays the attacks found before the
// first public deploy: a malformed URL, a whole-world river request, the open admin API and floods
// of the river-trace route. Run: npm test
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const net = require('node:net');
const path = require('node:path');

const APP = path.join(__dirname, '..');

function freePort() {
  return new Promise(resolve => {
    const s = net.createServer().listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => resolve(port)); });
  });
}

async function startServer(env = {}) {
  const port = await freePort();
  const child = spawn(process.execPath, ['--max-old-space-size=192', 'backend/server.js'], {
    cwd: APP,
    // keys blanked so a local .env cannot switch the AI on during the test
    env: { ...process.env, PORT: String(port), GEMINI_API_KEY: '', GEMINI_API_KEYS: '', BEDROCK_API_KEY: '', ADMIN_TOKEN: '', ...env },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let log = '';
  child.stdout.on('data', d => { log += d; });
  child.stderr.on('data', d => { log += d; });
  const base = `http://127.0.0.1:${port}`;
  for (let i = 0; i < 100; i++) {
    try { if ((await fetch(`${base}/api/v1/health`)).ok) break; } catch { /* not up yet */ }
    await new Promise(r => setTimeout(r, 100));
  }
  return { base, port, child, log: () => log, stop: () => child.kill() };
}

/** Sends raw bytes (for request targets fetch refuses to send) and returns the status line. */
function raw(port, text) {
  return new Promise(resolve => {
    const sock = net.connect(port, '127.0.0.1', () => sock.write(text));
    let data = '';
    sock.on('data', d => { data += d; });
    sock.on('close', () => resolve(data.split('\r\n')[0]));
    sock.on('error', () => resolve('socket error'));
    sock.setTimeout(3000, () => sock.destroy());
  });
}

const proxied = { 'x-forwarded-for': '203.0.113.7' }; // looks like a visitor behind Render's proxy

test('server without ADMIN_TOKEN', async t => {
  const srv = await startServer();
  t.after(() => srv.stop());

  await t.test('a malformed request target gets 400 and the server keeps running', async () => {
    for (const target of ['//[', 'http://[', '//a:b/']) {
      const line = await raw(srv.port, `GET ${target} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n`);
      assert.match(line, /^HTTP\/1\.1 400/, target);
    }
    assert.equal((await fetch(`${srv.base}/api/v1/health`)).status, 200);
  });

  await t.test('a whole-world river network at zoom 7 is refused; normal views still work', async () => {
    const world = await fetch(`${srv.base}/api/v1/rivers/network?bbox=-180,-90,180,90&z=7&classes=1,2,3,4,5`);
    assert.equal(world.status, 400);
    const india = await fetch(`${srv.base}/api/v1/rivers/network?bbox=68,6,98,36&z=5&classes=3,4,5`);
    assert.equal(india.status, 200);
    const local = await fetch(`${srv.base}/api/v1/rivers/network?bbox=78.0,29.8,78.6,30.4&z=9&classes=5`);
    assert.equal(local.status, 200);
    assert.equal((await fetch(`${srv.base}/api/v1/health`)).status, 200);
  });

  await t.test('admin API is off for visitors behind a proxy, open only to direct local requests', async () => {
    const visitor = await fetch(`${srv.base}/api/admin27/overview`, { headers: proxied });
    assert.equal(visitor.status, 404);
    const write = await fetch(`${srv.base}/api/admin27/leaderboard/reset`, { method: 'POST', headers: { ...proxied, 'content-type': 'application/json' }, body: '{}' });
    assert.equal(write.status, 404);
    const local = await fetch(`${srv.base}/api/admin27/overview`);
    assert.equal(local.status, 200, 'local development still works without a token');
  });

  await t.test('admin changes from another website are refused even locally (CSRF)', async () => {
    const r = await fetch(`${srv.base}/api/admin27/config/reset`, {
      method: 'POST', headers: { 'content-type': 'text/plain', origin: 'https://evil.example', 'sec-fetch-site': 'cross-site' }, body: '{}',
    });
    assert.equal(r.status, 403);
  });

  await t.test('river tracing is rate-limited per visitor', async () => {
    const body = JSON.stringify({ sketches: { a: [[30.1, 78.3], [29.9, 78.2]] } });
    const statuses = [];
    for (let i = 0; i < 125; i++) {
      const r = await fetch(`${srv.base}/api/v1/rivers/trace`, { method: 'POST', headers: { 'content-type': 'application/json', 'x-forwarded-for': '198.51.100.9' }, body });
      statuses.push(r.status);
    }
    assert.equal(statuses.slice(0, 120).every(s => s === 200), true);
    assert.equal(statuses.at(-1), 429);
  });

  await t.test('weather refuses invalid coordinates without calling out', async () => {
    const r = await fetch(`${srv.base}/api/v1/weather?lat=91&lon=0`);
    assert.equal(r.status, 400);
  });
});

test('server with ADMIN_TOKEN', async t => {
  const TOKEN = 'test-token-0123456789abcdef';
  const srv = await startServer({ ADMIN_TOKEN: TOKEN });
  t.after(() => srv.stop());
  const admin = (headers = {}) => fetch(`${srv.base}/api/admin27/overview`, { headers });

  await t.test('no token or a wrong token: 401, even locally', async () => {
    assert.equal((await admin()).status, 401);
    assert.equal((await admin({ authorization: 'Bearer wrong' })).status, 401);
  });

  await t.test('the right token: 200', async () => {
    assert.equal((await admin({ ...proxied, authorization: `Bearer ${TOKEN}` })).status, 200);
  });

  await t.test('after 10 wrong tokens the address is locked out, even with the right token', async () => {
    const ip = { 'x-forwarded-for': '192.0.2.44' };
    const statuses = [];
    for (let i = 0; i < 11; i++) statuses.push((await admin({ ...ip, authorization: `Bearer guess-${i}` })).status);
    assert.deepEqual(statuses.slice(0, 10), Array(10).fill(401));
    assert.equal(statuses[10], 429);
    assert.equal((await admin({ ...ip, authorization: `Bearer ${TOKEN}` })).status, 429);
  });

  await t.test('the token never appears in the server log', () => {
    assert.ok(!srv.log().includes(TOKEN));
  });
});
