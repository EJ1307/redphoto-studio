'use strict';
// RedPhoto Studio, the desktop app. It starts the studio's server on this computer (server.py, run by the Python
// inside) and shows the staff screens in its own window; other computers and tablets on the studio network open the
// address it shows (Help). Everything the server needs is inside (resources/bundle): the app, Python with its
// packages, the cut-out model, PhotoCraft and Claude Code. The studio's records and photos live in DATA, which an
// update or an uninstall never touches.
const { app, BrowserWindow, dialog, shell, Menu, clipboard } = require('electron');
const { spawn } = require('child_process');
const fs = require('fs');
const http = require('http');
const os = require('os');
const path = require('path');

const NAME = 'RedPhoto Studio';
app.setName(NAME);
const B = app.isPackaged ? path.join(process.resourcesPath, 'bundle') : path.join(__dirname, 'bundle');
const APP = fs.existsSync(path.join(B, 'app', 'server.py')) ? path.join(B, 'app') : path.join(__dirname, '..');
const DATA = process.env.REDPHOTO_HOME || path.join(app.getPath('userData'), 'data');
const PORT = Number(process.env.REDPHOTO_DESKTOP_PORT || 8460);
const URL = `http://localhost:${PORT}`;
const LOG = path.join(app.getPath('userData'), 'server.log');
// a test run (REDPHOTO_DESKTOP_SMOKE=<file>): no window shown and no dialogs; it writes what it saw to that file and quits
const SMOKE = process.env.REDPHOTO_DESKTOP_SMOKE || '';
let server = null;
let win = null;
let quitting = false;

if (!app.requestSingleInstanceLock()) app.quit();
app.on('second-instance', () => { if (win) { if (win.isMinimized()) win.restore(); win.focus(); } });

function startServer() {
  fs.mkdirSync(DATA, { recursive: true });
  const env = { ...process.env, REDPHOTO_HOME: DATA, REDPHOTO_PARENT_PID: String(process.pid), PYTHONNOUSERSITE: '1',
    PYTHONDONTWRITEBYTECODE: '1', PYTHONIOENCODING: 'utf-8' };
  const bundled = path.join(B, 'python', 'python.exe');
  const py = fs.existsSync(bundled) ? bundled : 'python';
  const rembg = path.join(B, 'rembg');
  if (fs.existsSync(rembg)) env.REMBG_HOME = rembg;
  // Claude Code, your agent: the Claude app's own copy when this computer has one, else the one inside
  const cl = path.join(B, 'claude');
  if (fs.existsSync(path.join(cl, 'claude.exe'))) env.PATH = `${process.env.PATH || ''};${cl}`;
  const out = fs.openSync(LOG, 'a');
  fs.writeSync(out, `\r\n--- ${new Date().toISOString()} ${NAME} ${app.getVersion()} starts the server: ${APP}\r\n`);
  server = spawn(py, [path.join(APP, 'server.py'), '--port', String(PORT)], { cwd: APP, env, windowsHide: true, stdio: ['ignore', out, out] });
  server.on('exit', (code) => {
    server = null;
    if (quitting) return;
    dialog.showErrorBox(NAME, `The studio server stopped (code ${code}).\n\n${tail()}\n\n${NAME} will close; open it again.`);
    app.quit();
  });
}

function tail() {
  try { return fs.readFileSync(LOG, 'utf8').split(/\r?\n/).filter(Boolean).slice(-6).join('\n'); } catch (e) { return ''; }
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

function firstPin() {
  // the first start makes the owner's PIN: show it once, then it is the owner's to change in Settings
  const f = path.join(DATA, 'first-login.txt');
  const seen = path.join(DATA, '.first-pin-shown');
  if (!fs.existsSync(f) || fs.existsSync(seen)) return;
  const pin = (fs.readFileSync(f, 'utf8').match(/PIN:\s*(\d+)/) || [])[1];
  if (!pin) return;
  dialog.showMessageBoxSync(win, { type: 'info', title: NAME, message: `Welcome to ${NAME}`,
    detail: `The owner's PIN is ${pin}.\n\nSign in with it, then change it in Settings and add the staff. Help, "Owner PIN (first start)" shows it again.` });
  fs.writeFileSync(seen, new Date().toISOString());
}

function menu() {
  const help = [
    { label: 'Address for other computers', click: () => {
      const a = addresses();
      const r = dialog.showMessageBoxSync(win, { type: 'info', title: NAME, message: 'Other computers and tablets on the studio network',
        detail: a.length ? `Open this address there:\n\n${a.join('\n')}\n\nThe customer screen links are in Settings, Connect a computer.` : 'This computer is not on a network now.',
        buttons: a.length ? ['Copy the address', 'Close'] : ['Close'] });
      if (a.length && r === 0) clipboard.writeText(a[0]);
    } },
    { label: 'Owner PIN (first start)', click: () => {
      const f = path.join(DATA, 'first-login.txt');
      dialog.showMessageBoxSync(win, { type: 'info', title: NAME, message: 'Owner PIN',
        detail: fs.existsSync(f) ? fs.readFileSync(f, 'utf8') : 'The first PIN was already changed (the file is gone). The owner signs in with their own PIN.' });
    } },
    { label: 'Sign in to Claude (your agent)', click: () => {
      // your agent looks over each edit (marks left on the backdrop, closed eyes, blur); without it the edit is the same, minus that
      const exe = path.join(B, 'claude', 'claude.exe');
      if (!fs.existsSync(exe)) { dialog.showErrorBox(NAME, 'Claude Code is not inside this copy.'); return; }
      const cmd = path.join(DATA, 'claude-sign-in.cmd');
      fs.writeFileSync(cmd, `@echo off\r\ntitle Sign in to Claude\r\necho Sign in to Claude in the browser that opens. Close this window when it says you are signed in.\r\n"${exe}" auth login\r\npause\r\n`);
      shell.openPath(cmd);
    } },
    { label: 'Connect Gemini (paints what the clean-up cannot)', click: async () => {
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
    { label: 'Open the studio folder', click: () => shell.openPath(DATA) },
    { label: 'Open the server log', click: () => shell.openPath(LOG) },
    { label: 'Open the studio log', click: () => shell.openPath(path.join(DATA, 'logs', 'redphoto-studio.log')) },
    { type: 'separator' },
    { label: `About ${NAME}`, click: () => dialog.showMessageBoxSync(win, { type: 'info', title: NAME, message: `${NAME} ${app.getVersion()}`, detail: `Made by Red Dot Consultancy.\n\nStudio folder: ${DATA}` }) },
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
  win = new BrowserWindow({ width: 1440, height: 920, minWidth: 1000, minHeight: 640, title: NAME, show: false,
    backgroundColor: '#f5f4f1', icon: path.join(__dirname, 'icon.png'), webPreferences: { contextIsolation: true, sandbox: true } });
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith(URL)) return { action: 'allow' };          // a customer screen opened on a second display
    shell.openExternal(url);
    return { action: 'deny' };
  });
  win.loadURL(`data:text/html,<body style="font-family:Segoe UI,sans-serif;font-weight:300;color:%23333;background:%23f5f4f1;display:flex;align-items:center;justify-content:center;height:90vh">Starting ${NAME}...</body>`);
  if (!SMOKE) win.once('ready-to-show', () => win.show());
  startServer();
  if (!(await up(90e3))) {
    if (SMOKE) { fs.writeFileSync(SMOKE, JSON.stringify({ ok: false, log: tail() })); app.quit(); return; }
    dialog.showErrorBox(NAME, `The studio server did not start.\n\n${tail()}\n\nIs another ${NAME} already running on port ${PORT}?`);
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
