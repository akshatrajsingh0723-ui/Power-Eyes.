#!/usr/bin/env node
/**
 * Refresh Solar Eyes (frontend/solar-eyes/) from a checkout of the India Solar Map project
 * (https://github.com/AryamanGlitch/indian-solar). No npm packages.
 *
 *   node backend/scripts/sync-solar-site.js <path to an indian-solar checkout> [--dry-run] [--force] [--ui-ported]
 *   npm run sync-solar -- <path> [--dry-run]
 *
 * Copied from the checkout (the files on disk, as they are):
 *   <checkout>/site/data/     → data/        mirrored: new and changed files copied, files gone upstream deleted
 *   <checkout>/site/vendor/   → vendor/      mirrored the same way (Leaflet; kept byte-identical)
 *   <checkout>/site/js/analysis.js, review.js → js/   (analysis.js holds every number; never edit it here)
 *   <checkout>/DATA-LICENCES.md → DATA-LICENCES.md
 * Never copied: index.html, css/style.css, js/app.js. Those are the Earth Eyes versions, ported by hand.
 * SOURCE.json records the hash of the upstream version each port is based on. When upstream's file no longer
 * has that hash, this script warns so that someone ports the change by hand. After porting, run it again
 * with --ui-ported to record the new hashes.
 *
 * It then writes frontend/solar-eyes/SOURCE.json { project, repo, commit, copied_at, files, bytes, ... }.
 * files and bytes count frontend/solar-eyes/data/.
 *
 *   --dry-run    report what would change; write and delete nothing
 *   --force      allow a sync that deletes more than 10 % of the data files (an incomplete checkout would
 *                otherwise empty the map)
 *   --ui-ported  record the current upstream index.html / style.css / app.js as ported
 *   --repo URL   repository URL to record (default: the one in SOURCE.json)
 */
'use strict';

const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const { execFileSync } = require('child_process');

const ROOT = path.join(__dirname, '..', '..');
const TARGET = path.join(ROOT, 'frontend', 'solar-eyes');
const SOURCE_FILE = path.join(TARGET, 'SOURCE.json');
const DEFAULT_REPO = 'https://github.com/AryamanGlitch/indian-solar';

// What is synced: [upstream path relative to the checkout, local path relative to TARGET]
const MIRRORS = [['site/data', 'data'], ['site/vendor', 'vendor']];
const FILES = [['site/js/analysis.js', 'js/analysis.js'], ['site/js/review.js', 'js/review.js'], ['DATA-LICENCES.md', 'DATA-LICENCES.md']];
// Earth Eyes versions: never copied, only checked
const HAND_PORTED = [['site/index.html', 'index.html'], ['site/css/style.css', 'css/style.css'], ['site/js/app.js', 'js/app.js']];
const MAX_DELETE_SHARE = 0.10;

function fail(msg) { console.error(`sync-solar-site: ${msg}`); process.exit(1); }

function parseArgs(argv) {
  const opts = { dryRun: false, force: false, uiPorted: false, repo: null, checkout: null };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--dry-run' || a === '-n') opts.dryRun = true;
    else if (a === '--force') opts.force = true;
    else if (a === '--ui-ported') opts.uiPorted = true;
    else if (a === '--repo') opts.repo = argv[++i];
    else if (a === '--help' || a === '-h') { console.log(fs.readFileSync(__filename, 'utf8').split('*/')[0]); process.exit(0); }
    else if (a.startsWith('-')) fail(`unknown option ${a}`);
    else if (opts.checkout) fail('give one checkout path');
    else opts.checkout = a;
  }
  if (!opts.checkout) fail('usage: node backend/scripts/sync-solar-site.js <path to an indian-solar checkout> [--dry-run] [--force] [--ui-ported]');
  return opts;
}

const sha256 = file => crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
const isHidden = name => name.startsWith('.');

// Every file under dir (relative paths with '/'), hidden files and folders left out
function listFiles(dir) {
  const out = new Map(); // rel → size
  if (!fs.existsSync(dir)) return out;
  (function walk(d, prefix) {
    for (const e of fs.readdirSync(d, { withFileTypes: true })) {
      if (isHidden(e.name)) continue;
      const p = path.join(d, e.name);
      const rel = prefix ? `${prefix}/${e.name}` : e.name;
      if (e.isDirectory()) walk(p, rel);
      else if (e.isFile()) out.set(rel, fs.statSync(p).size);
    }
  })(dir, '');
  return out;
}

function sameContent(a, b) {
  const sa = fs.statSync(a).size;
  if (!fs.existsSync(b) || fs.statSync(b).size !== sa) return false;
  return fs.readFileSync(a).equals(fs.readFileSync(b));
}

function git(checkout, args) {
  // trimEnd, not trim: a porcelain status line starts with a space (' M site/index.html')
  try { return execFileSync('git', ['-C', checkout, ...args], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trimEnd(); }
  catch { return null; }
}

// Copy to a hidden temporary file next to the target, then rename: the server never serves a half-written file
function copyAtomic(src, dst) {
  fs.mkdirSync(path.dirname(dst), { recursive: true });
  const tmp = path.join(path.dirname(dst), `.${path.basename(dst)}.sync-tmp`);
  fs.copyFileSync(src, tmp);
  fs.renameSync(tmp, dst);
}

function removeEmptyDirs(dir, keepRoot = true) {
  if (!fs.existsSync(dir)) return;
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) if (e.isDirectory()) removeEmptyDirs(path.join(dir, e.name), false);
  if (!keepRoot && fs.readdirSync(dir).length === 0) fs.rmdirSync(dir);
}

function main() {
  const opts = parseArgs(process.argv.slice(2));
  const checkout = path.resolve(opts.checkout);
  for (const rel of ['site/index.html', 'site/js/analysis.js', 'site/data/meta.json', 'DATA-LICENCES.md']) {
    if (!fs.existsSync(path.join(checkout, rel))) fail(`${checkout} does not look like an indian-solar checkout (no ${rel})`);
  }
  if (!fs.existsSync(TARGET)) fail(`${TARGET} does not exist`);
  const previous = fs.existsSync(SOURCE_FILE) ? JSON.parse(fs.readFileSync(SOURCE_FILE, 'utf8')) : {};

  const commit = git(checkout, ['rev-parse', 'HEAD']);
  const dirtyLines = git(checkout, ['status', '--porcelain', '--', 'site', 'DATA-LICENCES.md']);
  const uncommitted = dirtyLines ? dirtyLines.split('\n').filter(Boolean).map(l => l.slice(3)) : [];

  console.log(`Solar Eyes sync${opts.dryRun ? ' (dry run: nothing is written or deleted)' : ''}`);
  console.log(`  from ${checkout}${commit ? ` @ ${commit}` : ' (not a git checkout)'}`);
  if (uncommitted.length) console.log(`  upstream has uncommitted changes: ${uncommitted.join(', ')} (the files on disk are used)`);
  console.log(`  to   ${TARGET}`);

  // 1. Plan
  const plan = []; // { area, op: 'add'|'update'|'delete', rel, src?, dst }
  const summary = {};
  const tooManyDeletes = []; // an incomplete checkout must not empty the map
  const note = (area, op, bytes = 0) => {
    const s = summary[area] || (summary[area] = { add: 0, update: 0, delete: 0, same: 0, bytes: 0 });
    s[op]++; if (op !== 'same' && op !== 'delete') s.bytes += bytes;
  };
  for (const [up, local] of MIRRORS) {
    const srcDir = path.join(checkout, up), dstDir = path.join(TARGET, local);
    const upstream = listFiles(srcDir), mine = listFiles(dstDir);
    if (local === 'data' && upstream.size === 0) fail(`${srcDir} has no files: refusing to empty data/`);
    for (const [rel, size] of upstream) {
      const src = path.join(srcDir, rel), dst = path.join(dstDir, rel);
      if (!mine.has(rel)) { plan.push({ area: local, op: 'add', rel: `${local}/${rel}`, src, dst }); note(local, 'add', size); }
      else if (!sameContent(src, dst)) { plan.push({ area: local, op: 'update', rel: `${local}/${rel}`, src, dst }); note(local, 'update', size); }
      else note(local, 'same');
    }
    for (const rel of mine.keys()) {
      if (!upstream.has(rel)) { plan.push({ area: local, op: 'delete', rel: `${local}/${rel}`, dst: path.join(dstDir, rel) }); note(local, 'delete'); }
    }
    const deletes = plan.filter(p => p.area === local && p.op === 'delete').length;
    if (mine.size && deletes / mine.size > MAX_DELETE_SHARE && !opts.force) {
      tooManyDeletes.push(`${deletes} of ${mine.size} files in ${local}/ would be deleted (more than ${MAX_DELETE_SHARE * 100} %)`);
    }
  }
  for (const [up, local] of FILES) {
    const src = path.join(checkout, up), dst = path.join(TARGET, local);
    if (!fs.existsSync(src)) { console.warn(`  warning: ${up} is missing upstream; ${local} is kept as it is`); continue; }
    const op = !fs.existsSync(dst) ? 'add' : sameContent(src, dst) ? 'same' : 'update';
    if (op !== 'same') plan.push({ area: 'files', op, rel: local, src, dst });
    note('files', op, fs.statSync(src).size);
  }

  // 2. Hand-ported UI files: warn when upstream changed since the version the port is based on
  const recorded = (previous.hand_ported && previous.hand_ported.files) || {};
  const upstreamHashes = {};
  const changedUi = [];
  for (const [up, local] of HAND_PORTED) {
    const src = path.join(checkout, up);
    if (!fs.existsSync(src)) { changedUi.push(`${up} (missing upstream)`); continue; }
    upstreamHashes[local] = sha256(src);
    if (!recorded[local]) changedUi.push(`${up} (no recorded hash: compare by hand)`);
    else if (recorded[local] !== upstreamHashes[local]) changedUi.push(up);
  }

  // 3. Report
  for (const [area, s] of Object.entries(summary)) {
    console.log(`  ${area.padEnd(6)} ${s.add} new, ${s.update} changed, ${s.delete} deleted, ${s.same} unchanged` +
      (s.add + s.update ? ` (${(s.bytes / 1048576).toFixed(1)} MB to copy)` : ''));
  }
  const shown = plan.slice(0, 40);
  for (const p of shown) console.log(`    ${p.op.padEnd(6)} ${p.rel}`);
  if (plan.length > shown.length) console.log(`    … and ${plan.length - shown.length} more`);
  if (changedUi.length && !opts.uiPorted) {
    console.warn('\n  WARNING: upstream changed files that Earth Eyes keeps its own version of (not copied):');
    for (const f of changedUi) console.warn(`    ${f}`);
    console.warn('  Port the change into frontend/solar-eyes by hand' +
      (previous.commit ? ` (see: git -C "${checkout}" diff ${previous.commit} -- site/index.html site/css/style.css site/js/app.js;` +
        ' uncommitted upstream changes at the last sync are listed in SOURCE.json)' : '') +
      ', then run this again with --ui-ported.\n');
  }
  if (tooManyDeletes.length) {
    const why = `${tooManyDeletes.join('; ')}. Check the checkout is complete; run again with --force if this is intended.`;
    if (!opts.dryRun) fail(`nothing changed: ${why}`);
    console.warn(`\n  A real run would stop here: ${why}`);
  }

  // 4. Apply
  let dataFiles, dataBytes;
  if (opts.dryRun) {
    const after = listFiles(path.join(checkout, 'site/data'));
    dataFiles = after.size; dataBytes = [...after.values()].reduce((a, b) => a + b, 0);
  } else {
    for (const p of plan) {
      if (p.op === 'delete') fs.rmSync(p.dst);
      else copyAtomic(p.src, p.dst);
    }
    for (const [, local] of MIRRORS) removeEmptyDirs(path.join(TARGET, local));
    const after = listFiles(path.join(TARGET, 'data'));
    dataFiles = after.size; dataBytes = [...after.values()].reduce((a, b) => a + b, 0);
  }

  const source = {
    project: 'India Solar Map',
    repo: opts.repo || previous.repo || DEFAULT_REPO,
    commit: commit || null, // null: the checkout is not a git repository, so the version is unknown
    uncommitted_upstream: uncommitted,
    copied_at: new Date().toISOString(),
    files: dataFiles,
    bytes: dataBytes,
    counts_of: 'data/',
    synced: [...MIRRORS.map(([, l]) => `${l}/`), ...FILES.map(([, l]) => l)],
    hand_ported: {
      note: 'Earth Eyes versions, never copied by sync-solar-site.js. The hashes are those of the upstream files each port is based on; the script warns when upstream no longer matches. After porting a change by hand, run the script with --ui-ported.',
      files: opts.uiPorted || !Object.keys(recorded).length ? upstreamHashes : recorded,
    },
  };
  if (opts.dryRun) {
    console.log(`\n  data/ after the sync: ${dataFiles} files, ${dataBytes} bytes. SOURCE.json not written (dry run).`);
  } else {
    fs.writeFileSync(SOURCE_FILE, JSON.stringify(source, null, 2) + '\n');
    console.log(`\n  data/: ${dataFiles} files, ${dataBytes} bytes. Wrote ${path.relative(ROOT, SOURCE_FILE)}.`);
  }
  if (!plan.length) console.log('  Nothing to copy: Solar Eyes already matches the checkout.');
}

main();
