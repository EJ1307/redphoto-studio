// Gathers everything RedPhoto Studio carries into desktop/bundle, before electron-builder packs it:
//   app/      the studio app (server.py, app, web, engine with its face model and PhotoCraft, config, models, tools)
//   python/   Python 3.12 with only the packages the app uses (the versions tested on this PC)
//   rembg/    the cut-out models (isnet-general-use; birefnet-general-lite for Gemini's backdrop), so no download
//   claude/   Claude Code (your agent; used only when the computer has no Claude app; it signs in once)
// and desktop/icon.png. Never in it: the data folder (records, photos, PINs, keys), the studio's logo, customer
// photos, .env files, the test photos.
//   node desktop/build-bundle.mjs [--only=app,python,rembg,claude]
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { execFileSync } from 'node:child_process';

const HERE = import.meta.dirname;
const ROOT = path.resolve(HERE, '..');
const OUT = path.join(HERE, 'bundle');
const only = (process.argv.find(a => a.startsWith('--only=')) || '').slice(7).split(',').filter(Boolean);
const want = k => !only.length || only.includes(k);
const say = (...a) => console.log(new Date().toTimeString().slice(0, 8), ...a);
const SECRET = /(^|[\\/])(\.env(\..*)?|.*\.env|secrets?(\..*)?\.json|first-login\.txt|state\.json|.*\.(pem|key|p12|pfx)|credentials.*\.json|tokens?\.json)$/i;
const STUDIO = /([\\/]brand[\\/]logo\.png|[\\/]bundle[\\/]app[\\/](data|output|tests|desktop)[\\/].*|studio\.db.*)$/i;   // the studio's logo and data, never shipped
const SAFE = /[\\/]cacert\.pem$/i;                       // the public certificate list Python needs for https
const JUNK = /(^|[\\/])(__pycache__|\.git|\.pytest_cache|\.mypy_cache)([\\/]|$)/i;
const secret = s => (SECRET.test(s) || STUDIO.test(s)) && !SAFE.test(s);
function copy(from, to, skip = () => false) {
  fs.cpSync(from, to, { recursive: true, force: true, filter: s => !secret(s) && !JUNK.test(s) && !skip(s) });
}
function fresh(d) { fs.rmSync(d, { recursive: true, force: true }); fs.mkdirSync(d, { recursive: true }); return d; }
const sizeOf = d => { let n = 0; const walk = p => { for (const f of fs.readdirSync(p, { withFileTypes: true })) { const q = path.join(p, f.name); if (f.isDirectory()) walk(q); else n += fs.statSync(q).size; } }; try { walk(d); } catch { /* none */ } return `${(n / 1e6).toFixed(0)} MB`; };

fs.mkdirSync(OUT, { recursive: true });

if (want('app')) {
  const A = fresh(path.join(OUT, 'app'));
  for (const f of ['server.py', 'app', 'web', 'engine', 'config', 'models', 'README.md', 'requirements.txt']) copy(path.join(ROOT, f), path.join(A, f));
  fs.mkdirSync(path.join(A, 'tools'), { recursive: true });
  for (const f of ['print_image.ps1', 'reset_owner_pin.py', 'install_startup.ps1']) fs.copyFileSync(path.join(ROOT, 'tools', f), path.join(A, 'tools', f));
  if (!fs.existsSync(path.join(A, 'engine', 'vendor', 'photocraft', 'photocraft-cli.exe'))) say('app: WARNING PhotoCraft is missing (engine/vendor/photocraft): the simpler fill will be used');
  for (const m of ['models', path.join('engine', 'models')]) if (!fs.existsSync(path.join(A, m, 'face_detection_yunet_2023mar.onnx'))) throw new Error('the face model is missing in ' + m);
  say('app:', sizeOf(A));
}

if (want('python')) {
  const P = fresh(path.join(OUT, 'python'));
  const base = execFileSync('python', ['-c', 'import sys;print(sys.base_prefix)'], { encoding: 'utf8' }).trim();
  say('python: base from', base);
  const skip = s => /[\\/](Lib[\\/]site-packages|Scripts|include|libs|Doc|tcl|Tools|Lib[\\/](test|idlelib|tkinter|turtledemo|ensurepip|lib2to3|venv))([\\/]|$)/i.test(s.slice(base.length)) || /\.pdb$/i.test(s) || /[\\/]DLLs[\\/](_tkinter|tcl86t|tk86t)\./i.test(s);
  copy(base, P, skip);
  // only the worker's packages and what they need, with the files each one installed (the versions tested here)
  const SP = path.join(P, 'Lib', 'site-packages');
  fs.mkdirSync(SP, { recursive: true });
  const list = execFileSync('python', ['-c', `
import importlib.metadata as md, re, json, os, site
need = ['pillow', 'numpy', 'opencv-python-headless', 'scipy', 'rembg', 'onnxruntime', 'reportlab', 'requests', 'qrcode', 'rawpy']
seen = {}
norm = lambda n: re.sub(r'[-_.]+', '-', n).lower()
def walk(n):
    n = norm(n)
    if n in seen:
        return
    d = md.distribution(n)
    seen[n] = d
    for r in d.requires or []:
        if 'extra ==' in r:
            continue
        walk(re.split(r'[ ;<>=!~\\[(]', r.strip())[0])
for n in need:
    walk(n)
out = []
for n, d in seen.items():
    base = str(d.locate_file(''))
    for f in d.files or []:
        if str(f).startswith('..'):
            continue
        out.append([base, str(f)])
print(json.dumps({'dists': {n: d.version for n, d in seen.items()}, 'files': out}))
`], { encoding: 'utf8', maxBuffer: 1 << 28 });
  const { dists, files } = JSON.parse(list);
  for (const [b, f] of files) {
    const src = path.join(b, f), dst = path.join(SP, f);
    if (!fs.existsSync(src) || JUNK.test(f) || /\.pyc$/i.test(f)) continue;
    fs.mkdirSync(path.dirname(dst), { recursive: true });
    fs.copyFileSync(src, dst);
  }
  // the packages' own test suites never run here
  const walk = d => { for (const f of fs.readdirSync(d, { withFileTypes: true })) if (f.isDirectory()) { const q = path.join(d, f.name); if (f.name === 'tests') fs.rmSync(q, { recursive: true, force: true }); else walk(q); } };
  walk(SP);
  fs.writeFileSync(path.join(P, 'packages.json'), JSON.stringify(dists, null, 1) + '\n');
  say('python:', Object.keys(dists).length, 'packages,', sizeOf(P));
}

if (want('rembg')) {
  const R = fresh(path.join(OUT, 'rembg', 'models', 'isnet-general-use'));
  const home = process.env.REMBG_HOME || path.join(os.homedir(), '.rembg');
  const src = [path.join(home, 'models', 'isnet-general-use', 'isnet-general-use.onnx'), path.join(os.homedir(), '.u2net', 'isnet-general-use.onnx')].find(f => fs.existsSync(f));
  if (!src) throw new Error('the cut-out model isnet-general-use.onnx is not on this computer');
  fs.copyFileSync(src, path.join(R, 'isnet-general-use.onnx'));
  // the people's cut-out for Gemini's new background (engine/cutout_people.py): it keeps whole dresses and saris
  const RB = fresh(path.join(OUT, 'rembg', 'models', 'birefnet-general-lite'));
  const srcB = path.join(home, 'models', 'birefnet-general-lite', 'birefnet-general-lite.onnx');
  if (!fs.existsSync(srcB)) throw new Error('the cut-out model birefnet-general-lite.onnx is not on this computer');
  fs.copyFileSync(srcB, path.join(RB, 'birefnet-general-lite.onnx'));
  say('rembg:', sizeOf(path.join(OUT, 'rembg')));
}

if (want('claude')) {
  // the newest Claude Code the Claude app keeps on this computer (the same search the editor makes)
  const la = process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local');
  const found = [];
  const look = (d, depth, test) => { if (!fs.existsSync(d)) return; for (const f of fs.readdirSync(d, { withFileTypes: true })) { const p = path.join(d, f.name); if (f.isDirectory() && depth > 0) look(p, depth - 1, test); else if (test(p)) found.push(p); } };
  look(path.join(la, 'Claude-Data'), 5, p => /[\\/]claude-code[\\/][^\\/]+[\\/][^\\/]+[\\/]claude\.exe$/i.test(p));
  look(path.join(os.homedir(), '.local', 'bin'), 0, p => /[\\/]claude\.exe$/i.test(p));
  const ver = p => (p.match(/claude-code[\\/]([\d.]+)[\\/]/) || [, '0'])[1].split('.').map(Number);
  found.sort((a, b) => { const x = ver(a), y = ver(b); for (let i = 0; i < 4; i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) - (y[i] || 0); return 0; });
  const exe = found.pop();
  if (!exe) throw new Error('Claude Code not found on this computer');
  const K = fresh(path.join(OUT, 'claude'));
  fs.copyFileSync(exe, path.join(K, 'claude.exe'));
  say('claude:', exe, sizeOf(K));
}

// the app's icon: a rounded square in RedPhoto's blue with a white R and a red dot (made here, never a studio's logo)
if (!fs.existsSync(path.join(HERE, 'icon.png')) || want('icon')) {
  execFileSync('python', ['-c', `
from PIL import Image, ImageDraw, ImageFont
S = 512
im = Image.new('RGBA', (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(im)
d.rounded_rectangle([16, 16, S - 16, S - 16], radius=96, fill=(37, 99, 235, 255))
import os
fonts = [r'C:/BrainNotBraining/ballroom-build-demo/assets/fonts/DMSans-500.ttf', r'C:/Windows/Fonts/segoeui.ttf']
f = ImageFont.truetype(next(p for p in fonts if os.path.exists(p)), 330)
box = d.textbbox((0, 0), 'R', font=f)
d.text(((S - (box[2] - box[0])) / 2 - box[0], (S - (box[3] - box[1])) / 2 - box[1]), 'R', font=f, fill=(255, 255, 255, 255))
d.ellipse([S - 150, 70, S - 80, 140], fill=(227, 30, 42, 255))
im.save(r'${path.join(HERE, 'icon.png').replace(/\\/g, '/')}')
`], { stdio: 'inherit' });
  say('icon: made');
}

// compiled ahead (6 Dec 2026): the app runs Python with PYTHONDONTWRITEBYTECODE, so without these every start compiled
// numpy, scipy, rembg and the rest again (the first System check took 48 s in the installed 2.3.0). unchecked-hash:
// the installer's file times do not matter; an update replaces the sources and their compiled files together.
{
  const py = path.join(OUT, 'python', 'python.exe');
  const dirs = [want('python') && path.join(OUT, 'python', 'Lib'), want('app') && path.join(OUT, 'app')].filter(Boolean);
  if (dirs.length && fs.existsSync(py)) {
    try {
      execFileSync(py, ['-I', '-m', 'compileall', '-q', '-j', '0', '--invalidation-mode', 'unchecked-hash', ...dirs], { stdio: ['ignore', 'pipe', 'pipe'], maxBuffer: 1 << 26 });
    } catch (e) {
      // a few files in some packages are not Python 3 (templates, old examples): those stay as source; the rest compiled
      say('compile: some files were left as source:', String(e.stdout || '').split('\n').filter(l => /\*\*\*|Error/.test(l)).length);
    }
    let n = 0;
    const count = d => { for (const f of fs.readdirSync(d, { withFileTypes: true })) { const p = path.join(d, f.name); if (f.isDirectory()) count(p); else if (f.name.endsWith('.pyc')) n++; } };
    for (const d of dirs) count(d);
    say('compile:', n, 'compiled files in', dirs.map(d => path.relative(OUT, d)).join(', '));
  }
}

// last look: nothing secret came along
const leaks = [];
const walk = d => { for (const f of fs.readdirSync(d, { withFileTypes: true })) { const p = path.join(d, f.name); if (f.isDirectory()) walk(p); else if (secret(p)) leaks.push(p); } };
walk(OUT);
if (leaks.length) { console.error('SECRET FILES IN THE BUNDLE:', leaks.slice(0, 10)); process.exit(1); }
say('bundle ready:', OUT, sizeOf(OUT));
