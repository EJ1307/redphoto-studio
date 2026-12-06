'use strict';
// The guide's pictures: a test copy of the packed server (its own empty data folder, port 8493), a hidden window,
// one picture per item with the spot outlined in the studio's red. Never the studio's real data.
//   node_modules/electron/dist/electron.exe guide/shots.cjs <out folder> <test data folder>
const { app, BrowserWindow } = require('electron');
const { spawn } = require('child_process');
const fs = require('fs');
const http = require('http');
const path = require('path');

const OUT = path.resolve(process.argv[2]);
const DATA = path.resolve(process.argv[3]);
const B = path.join(__dirname, '..', 'bundle');
const PORT = 8493;
// the test data folder is shown as the studio's own (the installed app keeps its data in %APPDATA%\RedPhoto Studio\data)
const SHOWN = ['C:', 'Users', 'Studio', 'AppData', 'Roaming', 'RedPhoto Studio', 'data'].join(path.win32.sep);
const URL = `http://localhost:${PORT}`;
fs.mkdirSync(OUT, { recursive: true });
fs.rmSync(DATA, { recursive: true, force: true });
fs.mkdirSync(DATA, { recursive: true });

const server = spawn(path.join(B, 'python', 'python.exe'), [path.join(B, 'app', 'server.py'), '--port', String(PORT)], {
  cwd: path.join(B, 'app'), stdio: 'ignore', windowsHide: true,
  env: { ...process.env, REDPHOTO_HOME: DATA, REDPHOTO_EYES: '0', REDPHOTO_PARENT_PID: String(process.pid), PYTHONNOUSERSITE: '1',
    PYTHONIOENCODING: 'utf-8', REMBG_HOME: path.join(B, 'rembg'), REDPHOTO_DESKTOP_KEY: 'guide-desktop-key',
    // never the studio's or our Claude plan for a picture: the stand in answers if anything asks the agent
    REDPHOTO_FAKE_CLAUDE: path.join(__dirname, '..', '..', 'tools', 'fake_claude.py') },
});
// what the desktop app tells the server (as tracker.cjs does): the update state, Red Dot's chat messages
const desk = (p, data) => new Promise((resolve, reject) => {
  const body = JSON.stringify(data);
  const req = http.request(`${URL}${p}`, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Desktop-Key': 'guide-desktop-key',
    'Content-Length': Buffer.byteLength(body) } }, (res) => { res.resume(); res.statusCode === 200 ? resolve() : reject(new Error(`${p} ${res.statusCode}`)); });
  req.on('error', reject);
  req.end(body);
});
const deskState = () => {
  const now = new Date(Date.now() - 4 * 60000 - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 19).replace('T', ' ');
  return desk('/api/desktop/state', { version: require('../package.json').version, auto: true,
    update: { state: 'idle', version: '', progress: 0, error: '', forced: false, checked: now }, tracker: { at: now, ok: true } });
};
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const up = async () => { for (let i = 0; i < 150; i++) { const ok = await new Promise((r) => http.get(`${URL}/login`, (res) => { res.resume(); r(true); }).on('error', () => r(false))); if (ok) return; await wait(400); } throw new Error('no server'); };

// outline the element the find() script returns, scroll it into view, take the picture
async function shot(win, name, find, pad = 10) {
  for (let i = 0; i < 60; i++) {                     // a fresh server takes a few seconds for the printer list
    if (await win.webContents.executeJavaScript(`!!(${find})()`)) break;
    await wait(500);
  }
  const found = await win.webContents.executeJavaScript(`(() => {
    document.querySelectorAll('.guide-ring').forEach((x) => x.remove());
    document.documentElement.style.scrollBehavior = 'auto';
    const el = (${find})();
    if (!el) return false;
    el.scrollIntoView({ block: 'center', behavior: 'instant' });
    return true;
  })()`);
  if (!found) {
    const seen = await win.webContents.executeJavaScript(`location.href + ' | ' + Array.from(document.querySelectorAll('h1,h2')).map((x) => x.textContent).join(', ')`);
    throw new Error(`${name}: nothing to outline (${seen})`);
  }
  await wait(700);                                   // measured once the page has stopped moving
  const r = await win.webContents.executeJavaScript(`(() => {
    const el = (${find})();
    if (!el) return null;
    const b = el.getBoundingClientRect();
    const ring = document.createElement('div');
    ring.className = 'guide-ring';
    Object.assign(ring.style, { position: 'fixed', left: (b.left - ${pad}) + 'px', top: (b.top - ${pad}) + 'px',
      width: (b.width + ${2 * pad}) + 'px', height: (b.height + ${2 * pad}) + 'px', border: '3px solid #e31e24',
      borderRadius: '10px', pointerEvents: 'none', zIndex: 99999 });
    document.documentElement.appendChild(ring);   // outside the body, which the page redraws now and then
    return true;
  })()`);
  if (!r) throw new Error(`${name}: nothing to outline`);
  // the studio's app runs on port 8460 (this test copy on its own port): the addresses shown as they will be
  await win.webContents.executeJavaScript(`(() => { const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let n = w.nextNode(); n; n = w.nextNode()) {
      if (n.nodeValue.includes(':${PORT}')) n.nodeValue = n.nodeValue.split(':${PORT}').join(':8460');
      if (n.nodeValue.includes(${JSON.stringify(DATA)})) n.nodeValue = n.nodeValue.split(${JSON.stringify(DATA)}).join(${JSON.stringify(SHOWN)});
    } })()`);
  await wait(400);
  win.webContents.invalidate();                      // a hidden window can hand back its last frame: paint, then take it
  await win.webContents.capturePage();
  await wait(500);
  const img = await win.webContents.capturePage();
  fs.writeFileSync(path.join(OUT, `${name}.png`), img.toPNG());
}
const section = (title) => `() => Array.from(document.querySelectorAll('section.sec')).find((s) => (s.querySelector('h2') || {}).textContent === ${JSON.stringify(title)})`;

app.whenReady().then(async () => {
  try {
    await up();
    const pin = (fs.readFileSync(path.join(DATA, 'first-login.txt'), 'utf8').match(/PIN:\s*(\d+)/) || [])[1];
    const win = new BrowserWindow({ width: 1366, height: 860, show: false, webPreferences: { offscreen: false } });
    await win.loadURL(`${URL}/login`).catch(() => {});
    await wait(800);
    await shot(win, '1 sign in', `() => document.querySelector('#f')`, 14);
    await win.webContents.executeJavaScript(`(() => { const i = document.querySelector('#pin'); i.value = ${JSON.stringify(pin)}; document.querySelector('#f').requestSubmit(); })()`);
    await wait(2500);
    // the first sign in on a computer asks for its name: given here, so the pictures show the page itself
    await win.webContents.executeJavaScript(`fetch('/api/device', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: 'Main computer', home: '', alerts: false }) }).then((r) => r.ok)`);
    await win.loadURL(`${URL}/settings`).catch(() => {});
    await wait(4000);
    await shot(win, '2 staff', section('Staff'));
    await shot(win, '3 studio logo', section('Studio logo'));
    await shot(win, '4 billing', section('Billing'));
    await shot(win, '5 cameras', section('Cameras'));
    await shot(win, '6 gemini', section('Gemini'));
    await shot(win, '7 connect a computer', section('Connect a computer'));
    await deskState();
    await win.loadURL(`${URL}/settings`).catch(() => {});
    await wait(3000);
    await shot(win, '8 updates', section('Updates and support'));
    // Support: a staff message to Red Dot and Red Dot's answer (no agent call for the picture)
    await win.webContents.executeJavaScript(`fetch('/api/support/chat', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: 'The printer at the front desk shows offline and bills are not printing.', to: 'support' }) }).then((r) => r.ok)`);
    await desk('/api/desktop/chat', { sent: [], incoming: [{ id: 1, uid: 'guide000000001', who: 'Red Dot', to_agent: 0,
      text: 'Thanks for telling us. Switch the printer off and on once. Next time choose Your agent: it looks at the studio and answers in a minute.' }] });
    await win.loadURL(`${URL}/support`).catch(() => {});
    await wait(3000);
    await shot(win, '9 support', `() => document.querySelector('.chatbox')`, 6);
    console.log('ok');
  } catch (e) {
    console.error(e.message);
    process.exitCode = 1;
  }
  server.kill();
  app.quit();
});
