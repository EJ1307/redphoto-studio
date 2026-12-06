'use strict';
// RedPhoto Studio's link to the owner's tracker and its updates (6 Dec 2026, the owner: "we need a logger so we know
// everything is working ... auto update should be there. Forceful update should be there ... if I press update, the
// app should automatically update ... I should have the admin privileges").
//
// Every minute it sends the tracker (tracker/ in this repo, a Cloudflare Worker on the owner's own account) what the
// studio server reports (app/report.py: the day's numbers, the system check, the computers on, new activity lines and
// error lines; names, phone numbers, emails and keys blanked) and gets back the owner's commands:
//   update   Update now: download the newest version, wait for any print or send to finish, back up the database,
//            close, install it quietly, open again (2 to 4 minutes)
//   restart  close and open again
//   logs     send the recent logs in full
//   check    look for an update now
// Updates also come by themselves: it looks every hour, downloads a newer version in the background (checked against
// GitHub's SHA-256) and puts it in when the app next opens, at a quiet moment in the evening (no staff action for 20
// minutes after 9 pm), or when someone presses Restart to update. The owner can turn automatic updates off per copy.
// The installer comes from the private GitHub repo through the tracker; this app never holds a GitHub key.
//
// Tests: REDPHOTO_TRACKER_URL (a local tracker), REDPHOTO_SYNC_MS, REDPHOTO_NO_TRACK=1 (off), REDPHOTO_UPDATE_DIR.
const { app } = require('electron');
const { spawn } = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const http = require('http');
const https = require('https');
const os = require('os');
const path = require('path');

const BASE = (process.env.REDPHOTO_TRACKER_URL || 'https://redphoto-tracker.edenkjames1307.workers.dev').replace(/\/$/, '');
const APP_KEY = '1gFRU1byRZWeTXOV687mhB_NJx_ZXY73';     // the app's own key: the tracker answers only RedPhoto Studio
const SYNC_MS = Number(process.env.REDPHOTO_SYNC_MS || 60000);
const CHECK_MS = Number(process.env.REDPHOTO_UPDATE_CHECK_MS || 3600e3);
const QUIET_HOUR = Number(process.env.REDPHOTO_QUIET_HOUR || 21);
const SCRUB = [/\bEAA[A-Za-z0-9]{30,}/g, /\bAIza[0-9A-Za-z_-]{30,}/g, /\bgithub_pat_[A-Za-z0-9_]{20,}/g, /\bgh[pousr]_[A-Za-z0-9]{20,}/g,
  /\bsk-(?:ant-)?[A-Za-z0-9_-]{20,}/g, /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g];
const PHONE = /(?<![A-Za-z0-9])\+?\d[\d \-]{8,}\d(?![A-Za-z0-9])/g;
const scrub = (t) => SCRUB.reduce((x, r) => x.replace(r, '[hidden]'), String(t || ''))
  .replace(PHONE, (m) => (/^\d{4}-\d\d-\d\d/.test(m) || (m.match(/\d/g) || []).length < 10 ? m : '[hidden]'));
const newer = (a, b) => { const x = String(a).split('.').map(Number), y = String(b).split('.').map(Number); for (let i = 0; i < 3; i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0); return false; };
const stamp = () => { const d = new Date(); const p = (n) => String(n).padStart(2, '0'); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`; };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/**
 * o: { USER, DATA, PORT, KEY (the server's desktop key), LOG (server.log), version, quit(reopen) (stops the server and
 *      the app), serverPid(), onState(state) }
 */
module.exports = function tracker(o) {
  const OFF = process.env.REDPHOTO_NO_TRACK === '1';
  const UPD = process.env.REDPHOTO_UPDATE_DIR || path.join(o.USER, 'updates');
  const ID_FILE = path.join(o.USER, 'tracker.json');
  const DLOG = path.join(o.USER, 'desktop.log');
  fs.mkdirSync(UPD, { recursive: true });
  const opened = stamp();

  function say(msg) {
    try { fs.appendFileSync(DLOG, `${stamp()} ${msg}\r\n`); } catch { /* full disk */ }
  }
  function readJson(f, d) { try { return JSON.parse(fs.readFileSync(f, 'utf8')); } catch { return d; } }
  function writeJson(f, v) { const t = `${f}.tmp`; fs.writeFileSync(t, JSON.stringify(v, null, 1)); fs.renameSync(t, f); }

  // who this copy is: made once, kept beside the studio's data (not inside it, so a copied data folder is not a twin)
  let me = readJson(ID_FILE, null);
  if (!me || !/^[0-9a-f-]{36}$/.test(me.id || '') || !me.key) {
    me = { id: crypto.randomUUID(), key: crypto.randomBytes(24).toString('base64url'), made: stamp() };
  }
  me.since = me.since || 0;                  // the last activity line the tracker has
  writeJson(ID_FILE, me);

  const state = {
    update: { state: 'idle', version: '', progress: 0, error: '', forced: false, checked: '' },
    auto: me.auto !== false,
    tracker: { ok: null, at: '', error: '' },
    latest: null,
  };
  let boot = '';
  let esince = 0;
  const acks = [];                           // answers to commands, sent with the next sync
  const own = [];                            // this app's own lines while the server cannot take them (sent to it later)
  const born = Date.now();
  const ownErrors = [];
  let syncing = false;
  let chatting = false;                      // the support chat (app/support.py): carried with every sync, and every
  let chatAt = 0;                            // few seconds while a conversation is under way (hot) or a message waits
  let chatHot = 0;
  let chatRest = 0;
  let busyUpdate = false;
  let installing = false;
  let stopped = false;

  // ------------------------------------------------------------ the studio server on this computer
  function local(method, p, body, ms = 15000) {
    return new Promise((resolve, reject) => {
      const data = body === undefined ? null : Buffer.from(JSON.stringify(body));
      const req = http.request({ host: '127.0.0.1', port: o.PORT, path: p, method, timeout: ms,
        headers: { 'X-Desktop-Key': o.KEY, ...(data ? { 'Content-Type': 'application/json', 'Content-Length': data.length } : {}) } }, (r) => {
        const bufs = [];
        r.on('data', (b) => bufs.push(b));
        r.on('end', () => {
          let j = {};
          try { j = JSON.parse(Buffer.concat(bufs).toString('utf8') || '{}'); } catch { /* below */ }
          if (r.statusCode >= 400) reject(new Error(j.error || `studio server ${r.statusCode}`)); else resolve(j);
        });
      });
      req.on('timeout', () => req.destroy(new Error('the studio server did not answer')));
      req.on('error', reject);
      if (data) req.write(data);
      req.end();
    });
  }
  function note(kind, text) {
    say(`${kind}: ${text}`);
    const at = stamp().slice(11, 16);
    local('POST', '/api/desktop/event', { kind, text }).catch(() => own.push({ kind, text: `${text} (at ${at})` }));
  }
  function push() {
    o.onState && o.onState(view());
    local('POST', '/api/desktop/state', view(), 5000).catch(() => {});
  }
  function view() {
    return { version: o.version, update: state.update, auto: state.auto, tracker: state.tracker, install: me.id.slice(0, 8) };
  }
  function setUpdate(patch) {
    state.update = { ...state.update, ...patch };
    push();
  }

  // ------------------------------------------------------------ the tracker
  function call(p, body, ms = 30000) {
    return new Promise((resolve, reject) => {
      const u = new URL(BASE + p);
      const data = Buffer.from(JSON.stringify({ id: me.id, key: me.key, appKey: APP_KEY, version: o.version, ...body }));
      const lib = u.protocol === 'http:' ? http : https;
      const req = lib.request(u, { method: 'POST', timeout: ms, headers: { 'Content-Type': 'application/json', 'Content-Length': data.length, 'User-Agent': `RedPhotoStudio/${o.version}` } }, (r) => {
        const bufs = [];
        r.on('data', (b) => bufs.push(b));
        r.on('end', () => {
          let j = {};
          try { j = JSON.parse(Buffer.concat(bufs).toString('utf8') || '{}'); } catch { /* below */ }
          if (r.statusCode >= 400) reject(new Error(j.error || `tracker ${r.statusCode}`)); else resolve(j);
        });
      });
      req.on('timeout', () => req.destroy(new Error('the tracker did not answer')));
      req.on('error', reject);
      req.write(data);
      req.end();
    });
  }

  async function sync() {
    if (OFF || syncing || stopped) return;
    syncing = true;
    let more = false;
    try {
      let rep = null;
      try {
        rep = await local('GET', `/api/desktop/report?since=${me.since}&esince=${esince}&boot=${boot}`, undefined, 20000);
      } catch (e) {
        rep = null;
        // not while the app is still starting (a hot or busy PC takes a while to start the server)
        if (Date.now() - born > 120000 && !ownErrors.some((x) => x.text.includes('studio server did not report'))) ownErrors.push({ t: stamp(), text: `the studio server did not report: ${e.message}` });
      }
      if (rep && rep.boot !== boot) { boot = rep.boot; esince = 0; }
      const snap = (rep && rep.snapshot) || { server: { up: false } };
      const events = rep ? rep.events : [];
      const errors = [...(rep ? rep.errors.map((e) => ({ t: e.t, text: e.text })) : []), ...ownErrors.splice(0)];
      // lines this app noted before the server was up go into the studio's record now (activity, not errors)
      if (rep && own.length) for (const x of own.splice(0)) local('POST', '/api/desktop/event', x).catch(() => own.push(x));
      const sentAcks = acks.splice(0);
      const body = {
        computer: os.hostname(), user: os.userInfo().username, os: `${os.version()} ${os.release()}`, studio: snap.studio || '', opened,
        state: { ...snap, update: state.update, auto: state.auto, app: { version: o.version, started: opened, data: o.DATA } },
        events, errors: errors.map((e) => ({ t: e.t, text: scrub(e.text) })), acks: sentAcks,
        ...(rep && rep.chat ? chatBody(rep.chat) : {}),
      };
      let r;
      try {
        r = await call('/api/sync', body);
      } catch (e) {
        acks.unshift(...sentAcks);                                  // tried again with the next sync
        // the server keeps its own lines (asked for again next time); this app's own are put back
        ownErrors.push(...errors.filter((x) => !rep || !rep.errors.some((y) => y.text === x.text)).slice(-20));
        state.tracker = { ok: false, at: state.tracker.at, error: e.message };
        push();
        return;
      }
      if (rep) {
        if (events.length) me.since = events[events.length - 1].seq;
        if (rep.errors.length) esince = rep.errors[rep.errors.length - 1].n;
        more = !!rep.more;
        writeJson(ID_FILE, me);
      }
      state.tracker = { ok: true, at: stamp(), error: '' };
      state.auto = r.auto !== false;
      if (me.auto !== state.auto) { me.auto = state.auto; writeJson(ID_FILE, me); }
      state.latest = r.latest || null;
      push();
      if (rep && rep.chat) await chatBack(rep.chat, r).catch((e) => say(`chat: ${e.message}`));
      for (const c of r.commands || []) run(c).catch((e) => ack(c.id, 'failed', e.message));
    } catch (e) {
      say(`sync failed: ${e.stack || e}`);
    } finally {
      syncing = false;
      if (more) setTimeout(sync, 3000);                             // a long list of lines: the rest goes soon
    }
  }
  // ------------------------------------------------------------ the support chat
  function chatBody(ch) {
    return { chat: (ch.out || []).map((m) => ({ ...m, text: scrub(m.text) })), chatSince: Number(ch.since) || 0, chatSeen: Number(ch.seen) || 0, agentBusy: !!ch.busy };
  }
  async function chatBack(ch, r) {
    chatAt = Date.now();
    if (r.hot) chatHot = Date.now() + 120000;
    const sent = (ch.out || []).map((m) => m.uid);
    if (!Array.isArray(r.chat)) return;                              // a tracker older than the chat
    if (sent.length || r.chat.length) await local('POST', '/api/desktop/chat', { sent, incoming: r.chat }, 10000);
  }
  async function chatSwap() {
    if (OFF || stopped || chatting || syncing || Date.now() < chatRest) return;
    chatting = true;
    try {
      const ch = await local('GET', '/api/desktop/chat', undefined, 10000);
      const r = await call('/api/chat', chatBody(ch), 20000);
      await chatBack(ch, r);
    } catch (e) {
      chatRest = Date.now() + 30000;                                 // no internet: the next sync tries again
      say(`chat: ${e.message}`);
    } finally {
      chatting = false;
    }
  }

  // a sync now, after the one under way (commands are run from inside a sync): before closing for a restart or update
  async function flush(ms = 15000) {
    const end = Date.now() + ms;
    while (syncing && Date.now() < end) await sleep(200);
    if (!syncing) await sync();
  }
  function ack(cmd, status, detail = '') { acks.push({ cmd, status, detail: String(detail).slice(0, 500) }); say(`command ${cmd}: ${status} ${detail}`); }

  async function run(c) {
    say(`command ${c.id}: ${c.kind}`);
    if (c.kind === 'update') return forced(c.id);
    if (c.kind === 'check') {
      const r = await check(true);
      ack(c.id, /^(could not look|download failed)/.test(r) ? 'failed' : 'done', r);
      return flush();
    }
    if (c.kind === 'logs') {
      ack(c.id, 'started', 'gathering the logs');
      await call('/api/logs', { text: logs() }, 120000);
      ack(c.id, 'done', 'logs sent');
      return flush();
    }
    if (c.kind === 'restart') {
      const pend = readJson(path.join(UPD, 'pending.json'), {});
      writeJson(path.join(UPD, 'pending.json'), { ...pend, restart: c.id, from: o.version, at: Date.now() });
      ack(c.id, 'started', 'restarting');
      await flush().catch(() => {});
      note('app', 'restart asked by the owner');
      o.quit('restart');
      return;
    }
    ack(c.id, 'failed', `this version does not know "${c.kind}"`);
  }

  function tail(f, n) {
    try {
      const st = fs.statSync(f);
      const fd = fs.openSync(f, 'r');
      const len = Math.min(st.size, 400000);
      const buf = Buffer.alloc(len);
      fs.readSync(fd, buf, 0, len, st.size - len);
      fs.closeSync(fd);
      return buf.toString('utf8').split(/\r?\n/).slice(-n).join('\n');
    } catch { return '(none)'; }
  }
  function logs() {
    const parts = [
      ['The studio log', path.join(o.DATA, 'logs', 'redphoto-studio.log'), 1200],
      ['The server window', o.LOG, 400],
      ['The desktop app', DLOG, 300],
      ['Updates', path.join(UPD, 'update.log'), 120],
    ];
    const head = `RedPhoto Studio ${o.version} on ${os.hostname()} (${os.version()} ${os.release()}), open since ${opened}, data ${o.DATA}\n` +
      `Free memory ${Math.round(os.freemem() / 1e6)} MB of ${Math.round(os.totalmem() / 1e6)} MB, ${os.cpus().length} processors\n`;
    return scrub(head + parts.map(([t, f, n]) => `\n===== ${t} (${f}) =====\n${tail(f, n)}`).join('\n')).slice(-1_400_000);
  }

  // ------------------------------------------------------------ updates
  async function check(manual) {
    if (OFF) return 'updates are off on this copy';
    setUpdate({ state: state.update.state === 'ready' ? 'ready' : 'checking', error: '' });
    let r;
    try {
      r = await call('/api/update', { fresh: !!manual });
    } catch (e) {
      setUpdate({ state: readyFile() ? 'ready' : 'error', error: e.message });
      return `could not look: ${e.message}`;
    }
    const checked = stamp();
    if (!r.ok || !r.latest) {
      const err = r.error || 'no release yet';
      const real = err !== 'no release yet';         // the tracker could not read GitHub (no key, GitHub down)
      setUpdate({ state: readyFile() ? 'ready' : real ? 'error' : 'idle', error: real ? err : '', checked });
      return real ? `could not look: ${err}` : err;
    }
    if (!newer(r.latest.version, o.version)) { setUpdate({ state: 'idle', version: '', checked }); return `already the newest (${o.version})`; }
    const have = readyFile();
    if (have && have.version === r.latest.version) { setUpdate({ state: 'ready', version: have.version, checked }); return `${have.version} is downloaded`; }
    if (!state.auto && !manual) { setUpdate({ state: 'idle', checked }); return `${r.latest.version} is out; automatic updates are off`; }
    // an update that did not go in is tried again only when someone presses a button (never by itself, hourly)
    const raw = readJson(path.join(UPD, 'ready.json'), null);
    if (!manual && raw && raw.tried === r.latest.version) {
      setUpdate({ state: 'error', version: r.latest.version, checked, error: `${r.latest.version} did not go in last time` });
      return `${r.latest.version} did not go in last time; Update now tries again`;
    }
    await download();
    const got = readyFile();
    return got ? `${got.version} downloaded` : `download failed: ${state.update.error}`;
  }

  function readyFile() {
    const r = readJson(path.join(UPD, 'ready.json'), null);
    if (!r || !r.version || !newer(r.version, o.version) || !fs.existsSync(r.file || '')) return null;
    if (r.tried === r.version) return null;            // tried once and still the old version: never in a loop
    return r;
  }

  let downloading = null;
  function download() {
    if (!downloading) downloading = doDownload().finally(() => { downloading = null; });
    return downloading;
  }
  async function doDownload() {
    let r;
    try {
      r = await call('/api/update', { download: true });
    } catch (e) { setUpdate({ state: 'error', error: e.message }); return; }
    if (!r.ok || !r.url || !r.asset) { setUpdate({ state: 'error', error: r.error || 'no installer' }); return; }
    const v = r.latest.version;
    const name = `RedPhoto Studio Setup ${v}.exe`;
    const file = path.join(UPD, name);
    const part = `${file}.part`;
    setUpdate({ state: 'downloading', version: v, progress: 0, error: '' });
    note('update', `downloading version ${v} (${Math.round(r.asset.size / 1e6)} MB)`);
    try {
      const sha = await fetchTo(r.url, part, r.asset.size, (p) => { if (p !== state.update.progress) setUpdate({ progress: p }); });
      const want = String(r.asset.digest || '').replace(/^sha256:/, '').toLowerCase();
      if (want && want !== sha) throw new Error('the download does not match GitHub\'s fingerprint');
      if (fs.statSync(part).size !== r.asset.size) throw new Error('the download is not complete');
      fs.rmSync(file, { force: true });
      fs.renameSync(part, file);
      for (const f of fs.readdirSync(UPD)) if (/^RedPhoto Studio Setup .*\.exe(\.part)?$/i.test(f) && f !== name) fs.rmSync(path.join(UPD, f), { force: true });
      writeJson(path.join(UPD, 'ready.json'), { version: v, file, sha256: sha, size: r.asset.size, at: stamp() });
      setUpdate({ state: 'ready', version: v, progress: 100 });
      note('update', `version ${v} downloaded and checked`);
    } catch (e) {
      fs.rmSync(part, { force: true });
      setUpdate({ state: 'error', error: e.message });
      note('update', `download of ${v} failed: ${e.message}`);
    }
  }
  function fetchTo(url, dest, size, progress, hops = 0) {
    return new Promise((resolve, reject) => {
      const u = new URL(url);
      const lib = u.protocol === 'http:' ? http : https;
      const req = lib.get(u, { headers: { 'User-Agent': `RedPhotoStudio/${o.version}`, Accept: 'application/octet-stream' }, timeout: 60000 }, (r) => {
        if (r.statusCode >= 300 && r.statusCode < 400 && r.headers.location && hops < 5) {
          r.resume();
          return resolve(fetchTo(new URL(r.headers.location, u).toString(), dest, size, progress, hops + 1));
        }
        if (r.statusCode !== 200) { r.resume(); return reject(new Error(`download answered ${r.statusCode}`)); }
        const h = crypto.createHash('sha256');
        const out = fs.createWriteStream(dest);
        let got = 0, shown = -1;
        r.on('data', (b) => {
          h.update(b);
          got += b.length;
          const p = size ? Math.floor((got / size) * 100) : 0;
          if (p >= shown + 5) { shown = p; progress(Math.min(99, p)); }
        });
        r.on('error', (e) => { out.destroy(); reject(e); });
        r.pipe(out);
        out.on('finish', () => resolve(h.digest('hex')));
        out.on('error', reject);
      });
      req.on('timeout', () => req.destroy(new Error('the download stopped (no data for a minute)')));
      req.on('error', reject);
    });
  }

  // Update now (the owner's button): download, wait for any print or send under way, then install
  async function forced(cmd) {
    if (busyUpdate) { ack(cmd, 'started', 'an update is already under way'); return; }
    busyUpdate = true;
    try {
      ack(cmd, 'started', 'looking for the newest version');
      setUpdate({ forced: true });
      const said = await check(true);
      const r = readyFile();
      if (!r) {
        setUpdate({ forced: false });
        ack(cmd, /^(could not look|download failed)/.test(said) || newer((state.latest || {}).version || '0.0.0', o.version) ? 'failed' : 'done', said);
        return flush();
      }
      ack(cmd, 'started', `${r.version} downloaded, waiting for a quiet moment in the printing`);
      await flush().catch(() => {});
      const until = Date.now() + 15 * 60000;
      for (;;) {
        let b = null;
        try { b = await local('GET', '/api/desktop/busy', undefined, 10000); } catch { b = null; }
        if (!b || !b.printing) break;
        if (Date.now() > until) { note('update', 'printing still running after 15 minutes: updating anyway'); break; }
        if (state.update.state !== 'waiting') { setUpdate({ state: 'waiting' }); ack(cmd, 'waiting-idle', `${b.printing} print or send job(s) under way`); sync().catch(() => {}); }
        await sleep(10000);
      }
      await install(true, [cmd]);
    } finally {
      busyUpdate = false;
    }
  }

  // the quiet way: no staff action for 20 minutes, in the evening
  async function quiet() {
    const r = readyFile();
    if (!r || busyUpdate || installing || !state.auto) return;
    const h = new Date().getHours();
    if (!(h >= QUIET_HOUR || h < 7)) return;
    let b = null;
    try { b = await local('GET', '/api/desktop/busy', undefined, 10000); } catch { return; }
    if (b.printing || b.editing || (b.idle_min !== null && b.idle_min < 20)) return;
    note('update', `putting version ${r.version} in at a quiet moment`);
    await install(true, []);
  }

  // the update script: waits for this app and its server to close, runs the installer quietly, waits until the new
  // version is in place (a quiet install keeps unpacking for a while after the Setup program ends), opens it again
  const SCRIPT = [
    'param([string]$Setup, [string]$Exe, [string]$Version, [string]$Pids, [string]$Log, [int]$Reopen)',
    'function Say($t) { Add-Content -LiteralPath $Log -Value ((Get-Date).ToString("yyyy-MM-dd HH:mm:ss") + " " + $t) }',
    'try {',
    '  Say ("update to " + $Version + " starts")',
    '  $until = (Get-Date).AddSeconds(90)',
    '  foreach ($p in ($Pids -split ",")) { if ($p) { while ((Get-Process -Id ([int]$p) -ErrorAction SilentlyContinue) -and ((Get-Date) -lt $until)) { Start-Sleep -Milliseconds 500 } } }',
    '  foreach ($p in ($Pids -split ",")) { if ($p) { Stop-Process -Id ([int]$p) -Force -ErrorAction SilentlyContinue } }',
    '  $dir = Split-Path -Parent $Exe',
    '  Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($dir, [System.StringComparison]::OrdinalIgnoreCase) } | ForEach-Object { Say ("closing " + $_.Name + " " + $_.Id); Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }',
    '  Start-Sleep -Seconds 2',
    '  $t0 = Get-Date',
    '  $p = Start-Process -FilePath $Setup -ArgumentList "/S" -PassThru -Wait',
    '  Say ("installer ended with " + $p.ExitCode + " after " + [int]((Get-Date) - $t0).TotalSeconds + " s")',
    '  $until = (Get-Date).AddMinutes(10)',
    '  $v = ""',
    '  while ((Get-Date) -lt $until) {',
    '    $busy = Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Name -match "^(Un_A|Au_|Un_|Uninstall RedPhoto Studio|RedPhoto Studio Setup)" }',
    '    try { $v = (Get-Item -LiteralPath $Exe -ErrorAction Stop).VersionInfo.ProductVersion } catch { $v = "" }',
    '    if ((-not $busy) -and $v -and (($v -eq $Version) -or $v.StartsWith($Version + "."))) { break }',
    '    Start-Sleep -Seconds 2',
    '  }',
    '  Say ("version now " + $v + " after " + [int]((Get-Date) - $t0).TotalSeconds + " s")',
    '  Start-Sleep -Seconds 3',
    '} catch { Say ("error: " + $_) }',
    'if ($Reopen -eq 1) { Start-Process -FilePath $Exe; Say "opened again" }',
  ].join('\r\n');

  async function install(reopen, cmds) {
    const r = readyFile();
    if (!r || installing) return false;
    installing = true;
    writeJson(path.join(UPD, 'ready.json'), { ...r, tried: r.version });
    writeJson(path.join(UPD, 'pending.json'), { from: o.version, to: r.version, cmds, at: Date.now(), reopen });
    setUpdate({ state: 'installing', version: r.version });
    for (const c of cmds) ack(c, 'started', `installing ${r.version}`);
    try { await local('POST', '/api/desktop/backup', { tag: o.version }, 120000); } catch (e) { fileBackup(e.message); }
    note('update', `installing version ${r.version} (from ${o.version})`);
    await Promise.race([flush().catch(() => {}), sleep(12000)]);
    const ps1 = path.join(UPD, 'update.ps1');
    fs.writeFileSync(ps1, '﻿' + SCRIPT);
    const pids = [process.pid, o.serverPid()].filter(Boolean).join(',');
    const exe = process.execPath;
    if (process.env.REDPHOTO_UPDATE_DRYRUN) {                // tests: everything but running the installer
      writeJson(path.join(UPD, 'dryrun.json'), { setup: r.file, exe, version: r.version, pids, reopen });
      stopped = true;
      o.quit('update', r.version);
      return true;
    }
    say(`starting the update script: ${r.file} -> ${exe}`);
    const log = path.join(UPD, 'update.log');
    const was = fs.existsSync(log) ? fs.statSync(log).size : 0;
    let why = await launch(ps1, ['-Setup', r.file, '-Exe', exe, '-Version', r.version, '-Pids', pids, '-Log', log, '-Reopen', reopen ? '1' : '0']);
    // the app closes only once the script has really started (it writes its first line), else it stays open and says so
    if (!why) {
      const until = Date.now() + 30000;
      while (Date.now() < until && !(fs.existsSync(log) && fs.statSync(log).size > was)) await sleep(250);
      if (!(fs.existsSync(log) && fs.statSync(log).size > was)) why = 'the update script did not start within 30 s';
    }
    if (why) {
      installing = false;
      fs.rmSync(path.join(UPD, 'pending.json'), { force: true });
      setUpdate({ state: 'error', error: why });
      for (const c of cmds) ack(c, 'failed', `${r.version} not installed: ${why}`);
      ownErrors.push({ t: stamp(), text: `the update to ${r.version} could not start: ${why}` });
      note('update', `the update to ${r.version} could not start: ${why}`);
      flush().catch(() => {});
      return false;
    }
    stopped = true;
    o.quit('update', r.version);
    return true;
  }

  // Starts a PowerShell script that lives on after this app closes. A detached PowerShell (no console) ends at once
  // without running anything, and a plain child is ended with this app (Node's job object), so a short PowerShell starts
  // the script with Start-Process (outside the job) and ends; we wait for that one. Each argument is quoted for
  // Start-Process (it joins them with spaces) and for PowerShell (single quotes doubled).
  function launch(ps1, args) {
    const q = (s) => `'${String(s).replace(/'/g, "''")}'`;
    const list = ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden', '-File', `"${ps1}"`,
      ...args.map((a) => (/^-[A-Za-z]+$/.test(a) ? a : `"${a}"`))];
    const cmd = `Start-Process -FilePath powershell.exe -WindowStyle Hidden -ArgumentList @(${list.map(q).join(',')})`;
    return new Promise((resolve) => {
      let c;
      try { c = spawn('powershell.exe', ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', cmd], { stdio: ['ignore', 'ignore', 'pipe'], windowsHide: true }); }
      catch (e) { resolve(`could not start PowerShell: ${e.message}`); return; }
      let err = '';
      c.stderr.on('data', (d) => { err += d; });
      const t = setTimeout(() => { try { c.kill(); } catch { /* gone */ } resolve('PowerShell did not answer within 60 s'); }, 60000);
      c.on('error', (e) => { clearTimeout(t); resolve(`could not start PowerShell: ${e.message}`); });
      c.on('exit', (code) => { clearTimeout(t); resolve(code === 0 ? '' : `PowerShell ended with ${code}: ${scrub(err).slice(0, 300)}`); });
    });
  }

  // the studio server is not running (an update at opening): the database files are copied as they are
  function fileBackup(why) {
    try {
      const dir = path.join(o.DATA, 'backups');
      fs.mkdirSync(dir, { recursive: true });
      const dest = path.join(dir, `studio-before-${o.version}-${stamp().slice(0, 10)}.db`);
      for (const x of ['', '-wal']) if (fs.existsSync(path.join(o.DATA, `studio.db${x}`))) fs.copyFileSync(path.join(o.DATA, `studio.db${x}`), dest + x);
      say(`backup before the update (server not running: ${why}): ${dest}`);
    } catch (e) { say(`backup before the update failed: ${e.message}`); }
  }

  // ------------------------------------------------------------ after a start: did the update or restart go in?
  let started = false;
  // Never throws: it runs before the studio server starts, and an error here once left the app on "Starting" after a
  // good update (the used installer was still locked by Windows when the app tried to delete it, 6 Dec 2026)
  function afterStart() {
    if (started) return;
    started = true;
    try { answerStart(); } catch (e) { say(`after the start: ${e.message}`); }
  }
  function answerStart() {
    const f = path.join(UPD, 'pending.json');
    const p = readJson(f, null);
    if (!p) return;
    try { fs.rmSync(f, { force: true }); } catch (e) { say(`pending.json: ${e.message}`); }
    if (p.restart) ack(p.restart, 'done', `opened again (${o.version})`);
    if (p.to) {
      const took = p.at ? Math.round((Date.now() - p.at) / 1000) : 0;
      if (o.version === p.to) {
        for (const c of p.cmds || []) ack(c, 'done', `now on ${o.version} (took ${took} s)`);
        note('update', `updated from ${p.from} to ${o.version} in ${took} s`);
        try { fs.rmSync(path.join(UPD, 'ready.json'), { force: true }); } catch (e) { say(`ready.json: ${e.message}`); }
        tidy();
      } else {
        const lg = tail(path.join(UPD, 'update.log'), 12);
        for (const c of p.cmds || []) ack(c, 'failed', `still on ${o.version} after the installer: ${lg.split('\n').slice(-3).join(' | ')}`);
        ownErrors.push({ t: stamp(), text: `the update to ${p.to} did not go in; still ${o.version}. update.log:\n${lg}` });
        note('update', `the update to ${p.to} did not go in; still on ${o.version}`);
      }
    }
  }

  // installers of this version or older are no longer needed; one Windows still holds is tried again later
  function tidy() {
    let left = 0;
    try {
      for (const x of fs.readdirSync(UPD)) {
        const m = x.match(/^RedPhoto Studio Setup (\d+\.\d+\.\d+)\.exe(\.part)?$/i);
        if (!m || newer(m[1], o.version)) continue;
        try { fs.rmSync(path.join(UPD, x), { force: true }); } catch { left++; }
      }
    } catch { /* no updates folder yet */ }
    return left;
  }

  // ------------------------------------------------------------ start
  let timers = [];
  function start() {
    afterStart();
    if (OFF) { say('tracker off (REDPHOTO_NO_TRACK)'); return; }
    say(`open: ${o.version}, install ${me.id}, tracker ${BASE}`);
    timers.push(setTimeout(sync, Number(process.env.REDPHOTO_FIRST_SYNC_MS || 20000)));
    timers.push(setInterval(sync, SYNC_MS));
    timers.push(setTimeout(() => check(false).catch(() => {}), Number(process.env.REDPHOTO_FIRST_CHECK_MS || 90000)));
    timers.push(setInterval(() => check(false).catch(() => {}), CHECK_MS));
    timers.push(setInterval(() => quiet().catch(() => {}), 5 * 60000));
    timers.push(setTimeout(tidy, 60000), setTimeout(tidy, 3600e3));
    // buttons pressed on the screens (Restart to update, Look for updates)
    timers.push(setInterval(async () => {
      let r = null;
      try { r = await local('GET', '/api/desktop/ping', undefined, 4000); } catch { return; }
      const c = (r && r.chat) || {};
      if (!OFF && (c.out > 0 || ((c.hot || Date.now() < chatHot) && Date.now() - chatAt > 8000))) chatSwap();
      if (!r || !r.want) return;
      if (r.want === 'check') check(true).then((t) => note('update', `looked for updates: ${t}`)).catch(() => {});
      if (r.want === 'restart-update') {
        if (!readyFile()) await check(true).catch(() => {});
        if (readyFile()) install(true, []); else note('update', 'restart to update: no new version to put in');
      }
    }, 3000));
    push();
  }

  // a ready update goes in when the app opens, before the studio server starts (the window says so)
  function atOpen() {
    afterStart();                                    // what the last update or restart did, answered first
    if (OFF || !state.auto) return null;
    const r = readyFile();
    return r ? r.version : null;
  }

  function stop() { stopped = true; for (const t of timers) { clearTimeout(t); clearInterval(t); } timers = []; }

  // the studio server stopped by itself: tell the owner at once, with the end of its log
  async function crashed(code, text) {
    ownErrors.push({ t: stamp(), text: `the studio server stopped (code ${code}):\n${text}` });
    try { await Promise.race([sync(), sleep(6000)]); } catch { /* no internet */ }
  }

  return { start, stop, sync, check, install: (reopen) => install(reopen, []), atOpen, readyFile, crashed, say, state, id: me.id };
};
