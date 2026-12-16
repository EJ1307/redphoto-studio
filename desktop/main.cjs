'use strict';
// RedPhoto Studio, the desktop app. It starts the studio's server on this computer (server.py, run by the Python
// inside) and shows the customer's own five steps in its own window (7 Dec 2026: no TV or tablet, this PC is the
// customer's screen; the staff screens are behind Admin, top right); other computers on the studio network open the
// address it shows (Help). Everything the server needs is inside (resources/bundle): the app, Python with its
// packages, the cut-out model, PhotoCraft and Claude Code. The studio's records and photos live in DATA, which an
// update or an uninstall never touches.
const { app, BrowserWindow, dialog, shell, Menu, clipboard } = require('electron');
const { spawn } = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const http = require('http');
const os = require('os');
const path = require('path');

const NAME = 'RedPhoto Studio';
const SHOW = 'Paramount Studios';      // what people see (15 Dec 2026); NAME stays for the app's folders and updates
app.setName(NAME);
// a test copy keeps its own app folder (tracker.json, updates, logs): REDPHOTO_USER_DATA=<folder>
if (process.env.REDPHOTO_USER_DATA) app.setPath('userData', process.env.REDPHOTO_USER_DATA);
const B = app.isPackaged ? path.join(process.resourcesPath, 'bundle') : path.join(__dirname, 'bundle');
const APP = fs.existsSync(path.join(B, 'app', 'server.py')) ? path.join(B, 'app') : path.join(__dirname, '..');
const DATA = process.env.REDPHOTO_HOME || path.join(app.getPath('userData'), 'data');
const PORT = Number(process.env.REDPHOTO_DESKTOP_PORT || 8460);   // tests: REDPHOTO_DESKTOP_HOST=127.0.0.1 (this PC only)
const URL = `http://localhost:${PORT}`;
const LOG = path.join(app.getPath('userData'), 'server.log');
// a test run (REDPHOTO_DESKTOP_SMOKE=<file>): no window shown and no dialogs; it writes what it saw to that file and quits
const SMOKE = process.env.REDPHOTO_DESKTOP_SMOKE || '';
// the server's key for the desktop app's own calls (the tracker's report, backups before updates, update buttons)
const DESK_KEY = crypto.randomBytes(24).toString('hex');
let server = null;
let downloadsHooked = false;
let restarts = [];                     // times the server stopped by itself, last 10 minutes
let win = null;
let mainURL = '';                      // another computer: the main computer's address
let typedMain = '';                    // the main computer's address, typed on the looking page
let quitting = false;

// the owner's tracker and the updates (tracker.cjs): reports every minute, Update now, automatic updates
const track = require('./tracker.cjs')({
  USER: app.getPath('userData'), DATA, PORT, KEY: DESK_KEY, LOG, version: app.getVersion(),
  serverPid: () => (server ? server.pid : 0),
  quit: quitFor,
  onState: () => {},
});
const page = (title, text) => `data:text/html;charset=utf-8,${encodeURIComponent(`<!doctype html><html><head><meta charset="utf-8"><title>${SHOW}</title>
<style>body{margin:0;height:92vh;display:grid;place-items:center;font-family:'Segoe UI',system-ui,sans-serif;font-weight:300;background:#f7f7f5;color:#1d1d1b}
.c{text-align:center;max-width:460px;padding:24px}.w{font-weight:500;font-size:24px;letter-spacing:-.02em}.w b{color:#d2541f;font-weight:500}
form{display:flex;gap:8px;margin-top:26px}input{flex:1;height:46px;padding:0 14px;font:inherit;font-size:17px;border:1px solid #cfcdc6;background:#fff}button{height:46px;padding:0 20px;font:inherit;font-size:16px;border:0;background:#d2541f;color:#fff}
h2{font-weight:400;font-size:20px;margin:18px 0 6px}p{color:#5c5b57;line-height:1.5}</style></head>
<body><div class="c"><div class="w">Paramount <b>Studios</b></div><h2>${title}</h2><p>${text}</p></div></body></html>`)}`;

// an update or a restart the tracker asked for: the server stops, the app closes (the update script waits for that)
function quitFor(kind, version) {
  track.stop();
  quitting = true;
  if (kind === 'restart') app.relaunch();
  if (kind === 'update' && win && !win.isDestroyed()) {
    win.loadURL(page(`Updating to version ${version}`, `${SHOW} opens again by itself in 2 to 4 minutes. The studio's photos and records stay as they are.`)).catch(() => {});
  }
  setTimeout(() => stopServer().then(() => app.exit(0)), kind === 'update' ? 1500 : 300);
}

if (!app.requestSingleInstanceLock()) app.quit();
app.on('second-instance', () => { if (win) { if (win.isMinimized()) win.restore(); win.focus(); } });

function startServer() {
  fs.mkdirSync(DATA, { recursive: true });
  const env = { ...process.env, REDPHOTO_HOME: DATA, REDPHOTO_PARENT_PID: String(process.pid), REDPHOTO_DESKTOP_KEY: DESK_KEY, PYTHONNOUSERSITE: '1',
    PYTHONDONTWRITEBYTECODE: '1', PYTHONIOENCODING: 'utf-8' };
  const bundled = path.join(B, 'python', 'python.exe');
  const py = fs.existsSync(bundled) ? bundled : 'python';
  const rembg = path.join(B, 'rembg');
  if (fs.existsSync(rembg)) env.REMBG_HOME = rembg;
  // Claude Code, your agent: the Claude app's own copy when this computer has one, else the one inside
  const cl = path.join(B, 'claude');
  if (fs.existsSync(path.join(cl, 'claude.exe'))) env.PATH = `${process.env.PATH || ''};${cl}`;
  const out = fs.openSync(LOG, 'a');
  fs.writeSync(out, `\r\n--- ${new Date().toISOString()} ${SHOW} ${app.getVersion()} starts the server: ${APP}\r\n`);
  server = spawn(py, [path.join(APP, 'server.py'), '--port', String(PORT), ...(process.env.REDPHOTO_DESKTOP_HOST ? ['--host', process.env.REDPHOTO_DESKTOP_HOST] : [])], { cwd: APP, env, windowsHide: true, stdio: ['ignore', out, out] });
  server.on('exit', async (code) => {
    server = null;
    if (quitting) return;
    const end = tail(200);
    await track.crashed(code, end);                     // the owner hears about it at once, with the log's end
    try { fs.writeFileSync(path.join(DATA, 'last-crash.json'), JSON.stringify({ code, at: new Date().toISOString(), log: end })); } catch (e) { }
    if (quitting) return;
    // 7 Dec 2026, the owner: "log the issue and skip it ... don't crash the entire thing". The server starts again by
    // itself (the problem is in the log and with the owner); only when it keeps stopping is the studio told.
    const t = Date.now();
    restarts = restarts.filter((x) => t - x < 10 * 60 * 1000);
    restarts.push(t);
    if (restarts.length <= 5) {
      fs.appendFileSync(LOG, `
--- ${new Date().toISOString()} the server stopped (code ${code}); starting it again
`);
      startServer();
      if (await up(60000) && win && !win.isDestroyed()) win.webContents.reload();
      return;
    }
    dialog.showErrorBox(SHOW, `The studio server keeps stopping (code ${code}).

${tail()}

Red Dot has been told. ${SHOW} will close; open it again.`);
    app.quit();
  });
}

function tail(n = 6) {
  try { return fs.readFileSync(LOG, 'utf8').split(/\r?\n/).filter(Boolean).slice(-n).join('\n'); } catch (e) { return ''; }
}

function up(ms) {
  const until = Date.now() + ms;
  return new Promise((resolve) => {
    const once = () => {
      const req = http.get(`${URL}/login`, (r) => { r.resume(); resolve(true); });
      req.on('error', () => (Date.now() > until ? resolve(false) : setTimeout(once, 400)));
      req.setTimeout(2000, () => req.destroy());
    };
    once();
  });
}

function addresses() {
  const out = [];
  for (const list of Object.values(os.networkInterfaces())) {
    for (const a of list || []) if (a.family === 'IPv4' && !a.internal) out.push(`http://${a.address}:${PORT}`);
  }
  return out;
}

// message boxes that never block: the report to the tracker and an Update now keep running while one is open
const ask = async (opts) => (await dialog.showMessageBox(win, opts)).response;

function firstPin() {
  // the first start makes the owner's PIN: show it once, then it is the owner's to change in Settings
  const f = path.join(DATA, 'first-login.txt');
  const seen = path.join(DATA, '.first-pin-shown');
  if (!fs.existsSync(f) || fs.existsSync(seen)) return;
  const pin = (fs.readFileSync(f, 'utf8').match(/PIN:\s*(\d+)/) || [])[1];
  if (!pin) return;
  fs.writeFileSync(seen, new Date().toISOString());
  ask({ type: 'info', title: SHOW, message: `Welcome to ${SHOW}`,
    detail: `The owner's PIN is ${pin}.\n\nIt opens Admin (top right) the first time. Set an admin password there. Help, "Owner PIN (first start)" shows it again.` }).catch(() => {});
}

async function updatesDialog() {
  const u = track.state.update;
  const ready = track.readyFile();
  const t = track.state.tracker;
  const r = await ask({ type: 'info', title: SHOW, message: `${SHOW} ${app.getVersion()}`,
    detail: (ready ? `Version ${ready.version} is downloaded. It goes in when ${SHOW} next opens, or now with Restart to update.`
      : u.state === 'downloading' ? `Downloading version ${u.version}, ${u.progress || 0}%.`
        : u.state === 'error' ? `The last try to update said: ${u.error}`
          : u.checked ? `This is the newest version (looked ${u.checked}).` : 'Looks for updates every hour.')
      + `\n\nAutomatic updates: ${track.state.auto ? 'on' : 'off (turned off by Red Dot)'}.`
      + `\nReport to Red Dot: ${t.at ? `last sent ${t.at}${t.ok === false ? ` (not sent now: ${t.error})` : ''}` : 'not sent yet'}. This copy is ${track.id.slice(0, 8)}.`,
    buttons: ready ? ['Restart to update', 'Close'] : ['Look for updates', 'Close'] });
  if (r !== 0) return;
  if (ready) { track.install(true); return; }
  const said = await track.check(true);
  await ask({ type: 'info', title: SHOW, message: 'Updates', detail: said.charAt(0).toUpperCase() + said.slice(1) + '.' });
}

// ---------------------------------------------------------------- which computer this is (7 Dec 2026)
// The owner: three PCs in the studio, all linked. Only the main computer runs the studio (its server, photos, records,
// the agent); the others show its screens. The first start asks which one this is; another computer then finds the
// main one on the studio network by itself (port 8460) and opens it. Help, "Which computer is this" asks again.
const ROLE_FILE = path.join(app.getPath('userData'), 'role.json');
function readRole() { try { return JSON.parse(fs.readFileSync(ROLE_FILE, 'utf8')); } catch (e) { return null; } }
function saveRole(r) { fs.mkdirSync(path.dirname(ROLE_FILE), { recursive: true }); fs.writeFileSync(ROLE_FILE, JSON.stringify(r)); }

async function chooseRole() {
  if (process.env.REDPHOTO_ROLE) return { mode: process.env.REDPHOTO_ROLE, main: process.env.REDPHOTO_MAIN || '' };
  const had = readRole();
  if (had && had.mode) return had;
  if (fs.existsSync(path.join(DATA, 'studio.db')) || SMOKE) { saveRole({ mode: 'main' }); return { mode: 'main' }; }  // already the studio
  const r = (await dialog.showMessageBox({ type: 'question', title: SHOW, message: 'Which computer is this?',
    detail: 'The main computer runs the studio: photos, bills and your agent live there, and it stays on all day. ' +
      'Every other computer (the cashier\u2019s, the photos desk) shows the main computer\u2019s screens.\n\nSet up the main computer first.',
    buttons: ['The main computer', 'Another computer in the studio'], defaultId: 0, cancelId: 0, noLink: true })).response;
  const role = { mode: r === 1 ? 'join' : 'main' };
  saveRole(role);
  return role;
}

// the main computer on the studio network: every address of this PC's networks, port 8460, answering /api/rev
function findMain(ms = 1500) {
  const hosts = [];
  for (const list of Object.values(os.networkInterfaces())) {
    for (const a of list || []) {
      if (a.family !== 'IPv4' || a.internal) continue;
      const p = a.address.split('.');
      for (let i = 1; i < 255; i++) if (String(i) !== p[3]) hosts.push(`${p[0]}.${p[1]}.${p[2]}.${i}`);
    }
  }
  return new Promise((resolve) => {
    let left = hosts.length, done = false;
    if (!left) return resolve(null);
    for (const host of hosts) {
      const req = http.get({ host, port: PORT, path: '/api/rev', timeout: ms }, (res) => {
        let body = '';
        res.on('data', (c) => { body += c; });
        res.on('end', () => {
          try { if (!done && 'rev' in JSON.parse(body)) { done = true; resolve(`http://${host}:${PORT}`); } } catch (e) { /* not it */ }
          if (--left === 0 && !done) resolve(null);
        });
      });
      req.on('timeout', () => req.destroy());
      req.on('error', () => { if (--left === 0 && !done) resolve(null); });
    }
  });
}

function reachable(base, ms = 2500) {
  return new Promise((resolve) => {
    const req = http.get(`${base}/api/rev`, { timeout: ms }, (r) => { r.resume(); resolve(r.statusCode === 200); });
    req.on('timeout', () => req.destroy());
    req.on('error', () => resolve(false));
  });
}

// another computer: find the main one (the last one known first), then show it; looks again while it is off
async function joinMain(role) {
  // the address can be typed too (17 Dec 2026): a network the search does not reach, or a name like STUDIO-PC
  let shown = null, said = '';
  for (;;) {
    if (role.main && await reachable(role.main)) break;
    if (shown !== said) {                            // drawn again only when it says something new: somebody may be typing
      shown = said;
      win.loadURL(page('Looking for the studio\u2019s main computer', `It must be on, with ${SHOW} open, on the same cable network as this one. This keeps looking by itself.`
        + (said ? `<br><br>${said} did not answer.` : '')
        + '<form action="http://main.paramount.invalid/"><input name="a" placeholder="Or type its address, like 192.168.1.20" autocomplete="off"><button>Open</button></form>')).catch(() => {});
    }
    const found = typedMain ? null : await findMain();
    if (found) { role.main = found; saveRole(role); break; }
    for (let i = 0; i < 16 && !typedMain; i++) await new Promise((r) => setTimeout(r, 250));
    if (typedMain) {
      const t = typedMain.replace(/^https?:\/\//, '').replace(/\/.*$/, '').replace(/[^\w.:-]/g, '').slice(0, 60);
      typedMain = '';
      const base = `http://${/:\d+$/.test(t) ? t : `${t}:${PORT}`}`;
      if (t && await reachable(base, 5000)) { role.main = base; saveRole(role); break; }
      said = t;
    }
  }
  mainURL = role.main;
  // a computer whose job is the customer's screen fills the touch screen; any other page is a normal window
  const fit = (url) => { const on = /\/screen(\?|$)/.test(url); if (!SMOKE && win) { win.setFullScreen(on); win.setMenuBarVisibility(!on); } };
  win.webContents.on('did-navigate', (e, url) => fit(url));
  await win.loadURL(mainURL).catch(() => {});
  await new Promise((resolve) => (win.webContents.isLoading() ? win.webContents.once('did-stop-loading', resolve) : resolve()));
  if (SMOKE) {                                       // the test: what this computer shows
    fs.writeFileSync(SMOKE, JSON.stringify({ ok: true, role: 'join', main: mainURL, url: win.webContents.getURL(), title: await win.webContents.executeJavaScript('document.title') }));
    app.quit();
  }
}

function menu() {
  const help = [
    { label: 'Address for other computers', click: async () => {
      const a = addresses();
      const r = await ask({ type: 'info', title: SHOW, message: 'Other computers on the studio network',
        detail: a.length ? `Open this address there for Admin:\n\n${a.join('\n')}` : 'This computer is not on a network now.',
        buttons: a.length ? ['Copy the address', 'Close'] : ['Close'] });
      if (a.length && r === 0) clipboard.writeText(a[0]);
    } },
    { label: 'Which computer is this', click: async () => {
      const r = await ask({ type: 'question', title: SHOW, message: 'Which computer is this?', detail: 'Choosing again restarts the app.',
        buttons: ['The main computer', 'Another computer in the studio', 'Cancel'], cancelId: 2, noLink: true });
      if (r === 2) return;
      saveRole({ mode: r === 1 ? 'join' : 'main' });
      app.relaunch();
      app.quit();
    } },
    { label: 'Owner PIN (first start)', click: () => {
      const f = path.join(DATA, 'first-login.txt');
      ask({ type: 'info', title: SHOW, message: 'Owner PIN',
        detail: fs.existsSync(f) ? fs.readFileSync(f, 'utf8') : 'The first PIN was already changed (the file is gone). The owner signs in with their own PIN.' });
    } },
    { label: 'Sign in to Claude (your agent)', click: () => {
      // your agent looks over each edit (marks left on the backdrop, closed eyes, blur); without it the edit is the same, minus that
      const exe = path.join(B, 'claude', 'claude.exe');
      if (!fs.existsSync(exe)) { dialog.showErrorBox(SHOW, 'Claude Code is not inside this copy.'); return; }
      const cmd = path.join(DATA, 'claude-sign-in.cmd');
      fs.writeFileSync(cmd, `@echo off\r\ntitle Sign in to Claude\r\necho Sign in to Claude in the browser that opens. Close this window when it says you are signed in.\r\n"${exe}" auth login\r\npause\r\n`);
      shell.openPath(cmd);
    } },
    { label: 'Connect Gemini (changes the background only)', click: async () => {
      // the owner pastes a Gemini key once in Settings, Gemini: opened here, scrolled to it
      win.show(); win.focus();
      await win.loadURL(`${URL}/settings`).catch(() => {});
      for (let i = 0; i < 20; i++) {
        const ok = await win.webContents.executeJavaScript(`(() => { const s = Array.from(document.querySelectorAll('section.sec')).find((x) => (x.querySelector('h2') || {}).textContent === 'Gemini'); if (s) s.scrollIntoView({ block: 'start' }); return !!s; })()`).catch(() => false);
        if (ok) break;
        await new Promise((r) => setTimeout(r, 300));
      }
    } },
    { type: 'separator' },
    { label: 'Updates', click: updatesDialog },
    { type: 'separator' },
    { label: 'Open the studio folder', click: () => shell.openPath(DATA) },
    { label: 'Open the server log', click: () => shell.openPath(LOG) },
    { label: 'Open the studio log', click: () => shell.openPath(path.join(DATA, 'logs', 'redphoto-studio.log')) },
    { type: 'separator' },
    { label: `About ${SHOW}`, click: () => ask({ type: 'info', title: SHOW, message: `${SHOW} ${app.getVersion()}`, detail: `Made by Red Dot Consultancy.\n\nStudio folder: ${DATA}` }) },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    { label: 'File', submenu: [{ role: 'reload', label: 'Reload' }, { type: 'separator' }, { role: 'quit', label: 'Quit' }] },
    { label: 'View', submenu: [{ role: 'zoomIn' }, { role: 'zoomOut' }, { role: 'resetZoom' }, { type: 'separator' }, { role: 'togglefullscreen' }] },
    { label: 'Help', submenu: help },
  ]));
}

app.whenReady().then(async () => {
  if (quitting) return;
  menu();
  // Download all on the customer screen (7 Dec 2026): straight into Downloads, then that folder opens with it chosen
  if (!downloadsHooked) {
    downloadsHooked = true;
    require('electron').session.defaultSession.on('will-download', (e, item) => {
      const dest = path.join(app.getPath('downloads'), item.getFilename());
      item.setSavePath(dest);
      item.once('done', (ev, state) => { if (state === 'completed') shell.showItemInFolder(dest); });
    });
  }
  win = new BrowserWindow({ width: 1440, height: 920, minWidth: 1000, minHeight: 640, title: SHOW, show: false,
    backgroundColor: '#f5f4f1', icon: path.join(__dirname, 'icon.png'), webPreferences: { contextIsolation: true, sandbox: true } });
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith(URL) || (mainURL && url.startsWith(mainURL))) return { action: 'allow' };          // a customer screen opened on a second display
    shell.openExternal(url);
    return { action: 'deny' };
  });
  win.webContents.on('will-navigate', (e, url) => {
    if (!url.startsWith('http://main.paramount.invalid/')) return;
    e.preventDefault();
    typedMain = new (require('url').URL)(url).searchParams.get('a') || '';
  });
  win.loadURL(page(`Starting ${SHOW}`, 'A few seconds.'));
  if (!SMOKE) win.once('ready-to-show', () => win.show());
  const role = await chooseRole();
  if (role.mode === 'join') {                        // no studio of its own here: the main computer's screens
    win.on('closed', () => { win = null; app.quit(); });
    await joinMain(role);
    return;
  }
  // a downloaded update goes in now, before the studio server starts; the app opens again by itself
  // nothing in the update steps may stop the studio from opening: on any error it starts as it is
  let upd = null;
  try { upd = SMOKE ? null : track.atOpen(); } catch (e) { track.say(`update at opening: ${e.message}`); }
  if (upd) {
    win.loadURL(page(`Updating to version ${upd}`, `${SHOW} opens again by itself in 2 to 4 minutes. The studio's photos and records stay as they are.`));
    let gone = false;
    try { gone = await track.install(true); } catch (e) { track.say(`update at opening: ${e.message}`); }
    if (gone) return;
    win.loadURL(page(`Starting ${SHOW}`, 'A few seconds.'));
  }
  startServer();
  if (!(await up(90e3))) {
    if (SMOKE) { fs.writeFileSync(SMOKE, JSON.stringify({ ok: false, log: tail() })); app.quit(); return; }
    dialog.showErrorBox(SHOW, `The studio server did not start.\n\n${tail()}\n\nIs another ${SHOW} already running on port ${PORT}?`);
    app.quit();
    return;
  }
  // the page sends someone not signed in on to the sign in page, which ends the first load early: wait for it to settle
  await win.loadURL(URL).catch(() => {});
  await new Promise((resolve) => (win.webContents.isLoading() ? win.webContents.once('did-stop-loading', resolve) : resolve()));
  if (SMOKE) {
    const title = await win.webContents.executeJavaScript('document.title');
    const pin = fs.existsSync(path.join(DATA, 'first-login.txt'));
    fs.writeFileSync(SMOKE, JSON.stringify({ ok: true, title, url: win.webContents.getURL(), pin, data: DATA, bundle: B, app: APP }));
    app.quit();
    return;
  }
  track.start();
  firstPin();
  win.on('closed', () => { win = null; app.quit(); });
});

function stopServer() {
  if (!server) return Promise.resolve();
  return new Promise((resolve) => {
    const s = server;
    const t = setTimeout(resolve, 6000);
    s.once('exit', () => { clearTimeout(t); resolve(); });
    try { s.kill(); } catch (e) { /* gone */ }        // every step is safe to stop: jobs pick up again on the next start
  });
}

app.on('before-quit', (e) => {
  if (quitting || !server) { quitting = true; return; }
  quitting = true;
  e.preventDefault();
  stopServer().then(() => app.quit());
});
app.on('window-all-closed', () => app.quit());
