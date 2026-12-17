"""Self test: runs all ten steps of the studio workflow through the real server, end to end.

    python tools/selftest.py            (about 2 minutes; prints PASS or FAIL for every check)
    python tools/selftest.py --keep     keep the test data folder afterwards (for screenshots)
    python tools/selftest.py --pdf      print through "Microsoft Print to PDF" (the real Windows spooler) when it exists

It never uses the studio's real data or Claude plan: a throwaway data folder, a stand in for Claude, a local email
catcher and a local stand in for the WhatsApp Cloud API. Nothing leaves the PC.
"""
import argparse
import email
import json
import os
import re
import shutil
import socket
import socketserver
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, 'tests', 'fixtures', 'photos')
RESULTS = []
KEY = {'k': ''}


def check(name, ok, detail=''):
    RESULTS.append((name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}{('  (' + str(detail) + ')') if detail else ''}", flush=True)
    return ok


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


# ---------------------------------------------------------------- email catcher

MAILS = []


class SMTPHandler(socketserver.StreamRequestHandler):
    def handle(self):
        self.wfile.write(b'220 sink ready\r\n')
        data, in_data = [], False
        while True:
            line = self.rfile.readline()
            if not line:
                return
            if in_data:
                if line in (b'.\r\n', b'.\n'):
                    in_data = False
                    MAILS.append(b''.join(data))
                    data = []
                    self.wfile.write(b'250 ok\r\n')
                else:
                    data.append(line[1:] if line.startswith(b'..') else line)
                continue
            cmd = line.strip().upper()
            if cmd.startswith(b'EHLO'):
                self.wfile.write(b'250-sink\r\n250 SIZE 52428800\r\n')
            elif cmd.startswith(b'HELO') or cmd.startswith(b'MAIL') or cmd.startswith(b'RCPT') or cmd.startswith(b'RSET') or cmd.startswith(b'NOOP'):
                self.wfile.write(b'250 ok\r\n')
            elif cmd.startswith(b'DATA'):
                in_data = True
                self.wfile.write(b'354 go\r\n')
            elif cmd.startswith(b'QUIT'):
                self.wfile.write(b'221 bye\r\n')
                return
            else:
                self.wfile.write(b'502 no\r\n')


# ---------------------------------------------------------------- WhatsApp stand in

WA = []


class WAHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(n)
        rec = {'path': self.path, 'auth': self.headers.get('Authorization'), 'ctype': self.headers.get('Content-Type', '')}
        if self.path.endswith('/media'):
            rec['bytes'] = len(body)
            out = {'id': f'media-{len(WA) + 1}'}
        else:
            rec['json'] = json.loads(body or b'{}')
            out = {'messages': [{'id': f'wamid.{len(WA) + 1}'}]}
        WA.append(rec)
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


# ---------------------------------------------------------------- helpers

GEM_GOOD, GEM_NOBILL = 'AIzaGoodKeyGoodKeyGoodKey1234', 'AIzaNoBillingNoBillingNoBilling'


class GemHandler(BaseHTTPRequestHandler):
    """A stand in for Google's Gemini API: a good key, a key without billing (429) and wrong keys (400)."""
    def log_message(self, *a):
        pass

    def _send(self, code, d):
        b = json.dumps(d).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _key(self):
        k = self.headers.get('x-goog-api-key')
        if k not in (GEM_GOOD, GEM_NOBILL):
            self._send(400, {'error': {'message': 'API key not valid. Please pass a valid API key.'}})
            return None
        return k

    def do_GET(self):
        if self._key():
            self._send(200, {'models': [{'name': f'models/{n}', 'supportedGenerationMethods': ['generateContent']} for n in
                                        ('gemini-2.5-flash', 'gemini-2.5-flash-image', 'gemini-3-pro-image-preview', 'imagen-4.0-generate-001')]})

    def do_POST(self):
        self.rfile.read(int(self.headers.get('Content-Length') or 0))
        k = self._key()
        if k == GEM_NOBILL:
            self._send(429, {'error': {'message': 'Quota exceeded for this project.'}})
        elif k:
            self._send(200, {'candidates': [{'content': {'parts': [{'inlineData': {'mimeType': 'image/png', 'data': 'iVBORw0KGgo='}}]}}]})


def engine_checks(face):
    """The picture engine's own checks (tools/engine_check.py), each with stand ins: never Claude, never Google."""
    def run(arg):
        r = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'engine_check.py'), arg], capture_output=True, text=True, encoding='utf-8')
        try:
            return json.loads(r.stdout.strip().splitlines()[-1]), ''
        except Exception:
            return None, (r.stderr or '')[-300:]
    lr, err = run(face)
    kept = lambda v: v is None or v >= 0.8
    check('studio look: a thin hair strand and a mole keep their contrast, nothing above the forehead, faces lighter, people untouched',
          lr and kept(lr['strand']) and kept(lr['mole']) and lr['guardFace'] > 0.99 and lr['guardScalp'] < 0.01 and lr['lighter'] > 0.5
          and lr['peopleSame'] is True and (lr['strip'] is None or 0.6 <= lr['strip'] <= 2.5), lr or err)
    fr, err = run('--folds')
    check('studio look: a hanging fold in the cloth is taken out, clean cloth stays as shot',
          fr and fr['folds'] == 1 and fr['gone'] >= 0.7 and fr['awaySame'] is True and fr['cleanSame'] is True, fr or err)
    rr, err = run('--room')
    check('studio look: a real room is kept as shot, a studio cloth with black sides is still cleaned',
          rr and rr['room'] is True and rr['keptAsShot'] is True and rr['studioRoom'] is False, rr or err)
    cr, err = run('--centre')
    check('studio look: people off centre are centred the way the studio does it (same frame, backdrop painted past the edge), the print keeps heads and feet',
          cr and cr['off'] <= 0.015 and cr['heightKept'] and cr['stripCloth'] and cr['centredAlone'] and cr['edgeAlone'] and cr['cutOffAlone']
          and cr['printHead'] and cr['printFeet'], cr or err)
    er, err = run('--eyes')
    check("studio look: your agent's eyes (stand in) heal specks, clear marks, undo a bad repair, keep people and the floor line, off in tests",
          er and er['stick'] <= 4 and er['stickBefore'] >= 15 and er['petal'] <= 4 and er['speckSame'] and er['personSame'] and er['awaySame']
          and er['line'] <= 2 and er['undone'] == 1 and er['offInTests'] and ','.join(er['steps']) == 'find,check,check,guide,find'
          and er['specksHealed'] == 8 and er['signedOutHealed'] and er['speckLeft'] <= 4 and er['stickKept'] and er['carpetSame']
          and er['clothCrunch'] <= 0.85 and er['clothClouds'] >= 0.98 and er['propChips'] <= 15 and er['propChipsBefore'] >= 60
          and er['propDressSame'] and er['propCarpetSame'], er or err)
    sr, err = run('--sane')
    check('studio look: a repair holding colours the backdrop does not have (a white top, a blue dress) is put back as shot, a clean one stays, a split-off sleeve stays with its owner',
          sr and all(sr.values()), sr or err)
    gb, err = run('--gemini-bg')
    check("studio look: Gemini changes the background only (stand in): lamp and black studio gone, its picture lined up, every person pixel as shot",
          gb and gb.get('ok') and gb['lamp'] < 6 and gb['black'] < 6 and gb['personSame'] is True, gb or err)
    check("studio look: the pink way (stand in): people on flat pink, Gemini's backdrop in, no pink or light rim left, people as shot, a picture that left pink refused",
          gb and gb.get('pinkOk') and gb['pinkLeft'] == 0 and gb['pinkLamp'] < 6 and gb['pinkBlack'] < 6 and gb['pinkRim'] < 8
          and gb['pinkPersonSame'] is True and gb['pinkRefused'] is True, gb or err)
    check("studio look: the keep way (stand in): the clean cloth stays exactly as shot, the lamp and black studio go to Gemini, no step where they meet, no ring of Gemini's cloth round the people, people as shot",
          gb and gb.get('keepOk') and gb['keepClothSame'] is True and gb['keepLamp'] < 6 and gb['keepBlack'] < 8
          and gb['keepSeam'] is not None and gb['keepSeam'] < 3 and gb.get('keepNoRing') is True and gb['keepPersonSame'] is True, gb or err)
    check("studio look: the keep way (stand in): a stool your agent names stays as shot (the line finder takes its legs for a stand's poles), a clean backdrop is not sent to Gemini",
          gb and gb.get('propsLegJunk', 0) > 0.5 and gb.get('propsLegKept', 0) > 0.95 and gb.get('cleanNotSent') is True, gb or err)
    check("studio look: the keep way (stand in): beside plain cloth Gemini's lighter clouds or a carpet it drew become the cloth's own light and grain, so does a narrow strip, on clouded cloth its clouds carry on, the fill meets the cloth at the cloth's own light, its grain no coarser than the camera's, the kept cloth untouched; pink Gemini left is asked for again, what it painted kept",
          gb and gb.get('tameLift') is not None and abs(gb['tameLift']) < 4 and gb['tameClouds'] < 0.6 and gb['tameClothSame'] is True
          and gb.get('tameGrain', 99) < 2 and gb.get('tamePlain', 99) < 1.5 and gb.get('tameCloudsKept', 0) > 0.5
          and gb.get('tameNarrow', 99) < 6 and gb.get('tameSeam', 99) < 2 and gb.get('tameGrainCam', 99) < 2
          and gb.get('refillOk') is True, gb or err)
    check("studio look: the keep way (stand in): with your agent's answer a background light's glow on the cloth stays, black studio goes where it was boxed, a lamp at the edge still goes",
          gb and gb.get('glowKept', 0) > 0.9 and gb.get('blackBoxed', 0) > 0.95 and gb.get('lampStill', 0) > 0.95, gb or err)
    gr, err = run('--gemini')
    check("studio look: Gemini's fill (stand ins) painted and checked, people and the rest as shot, a bad picture refused, off in tests",
          gr and gr['painted'] == 1 and ','.join(gr['gemSteps']) == 'find,check,check,check,find' and gr['gemFoot'] <= 2 and gr['gemFootBefore'] >= 15
          and gr['gemLine'] <= 2 and gr['gemPersonSame'] and gr['gemAwaySame'] and gr['gemCached'] and gr['gemLeftUsed'] == 0
          and gr['gemLeftNote'] == 'Gemini left the hole' and gr['gemCall'] and '429' in gr['gemError'] and gr['gemReady'] and gr['gemOffInTests'], gr or err)


def edit_of(o, pid):
    return [e for e in o['edits'] if e['photo_id'] == pid][0]


MANUAL = set()          # orders the test edits by hand (the stand-in editor leaves them alone)
SAVED = set()           # orders the stand-in editor has saved


def editor_save(folder_from, folder_to, names=None, brighter=1.08):
    """What Paramount's editor does: opens the bill's photos from 2 To edit, saves the finished ones into 3 Edited."""
    from PIL import Image, ImageEnhance
    os.makedirs(folder_to, exist_ok=True)
    done = []
    for n in sorted(os.listdir(folder_from)):
        if not n.lower().endswith(('.jpg', '.jpeg', '.png')) or (names and n not in names):
            continue
        im = ImageEnhance.Brightness(Image.open(os.path.join(folder_from, n)).convert('RGB')).enhance(brighter)
        tmp = os.path.join(folder_to, n + '.tmp.part')
        im.save(tmp, 'JPEG', quality=92)
        os.replace(tmp, os.path.join(folder_to, os.path.splitext(n)[0] + '.jpg'))
        done.append(n)
    return done


def stand_in_editor(app):
    """Every paid order the test does not edit itself gets the editor's files, as the studio's editors would."""
    import requests

    def loop():
        s = requests.Session()
        s.cookies.update(app.s.cookies)
        while True:
            try:
                for o in s.get(app.base + '/api/editing', timeout=20).json().get('orders', []):
                    if o['status'] == 'editing' and o['id'] not in MANUAL and os.path.exists(os.path.join(o['to_edit'], 'ORDER.txt')) and o['id'] not in SAVED:
                        SAVED.add(o['id'])              # once, like a real editor (a file saved again and again is never taken)
                        editor_save(o['to_edit'], o['edited'])
            except Exception:
                pass
            time.sleep(1.0)
    threading.Thread(target=loop, daemon=True).start()


def wait_free(app, oid, pid, secs=240):
    """Waits until the studio look has finished redoing one photo."""
    t = time.time()
    while time.time() - t < secs:
        e = edit_of(app.order(oid), pid)
        if not e['working']:
            return e
        time.sleep(0.5)
    return edit_of(app.order(oid), pid)


class App:
    def __init__(self, home, port, env):
        self.home, self.port, self.env, self.proc = home, port, env, None
        self.base = f'http://127.0.0.1:{port}'
        self.s = requests.Session()

    def start(self):
        log = open(os.path.join(self.home, 'server-out.log'), 'a', encoding='utf-8')
        self.proc = subprocess.Popen([sys.executable, os.path.join(ROOT, 'server.py'), '--port', str(self.port), '--host', '127.0.0.1'],
                                     env=self.env, stdout=log, stderr=subprocess.STDOUT, cwd=ROOT)
        for _ in range(100):
            try:
                if requests.get(self.base + '/api/rev', timeout=1).ok:
                    return True
            except Exception:
                time.sleep(0.2)
        return False

    def stop(self):
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except Exception:
                self.proc.kill()
            self.proc = None

    def get(self, path, **kw):
        r = self.s.get(self.base + path, timeout=60, **kw)
        return r

    def post(self, path, body=None):
        return self.s.post(self.base + path, json=body or {}, timeout=120)

    def j(self, path, body=None):
        r = self.post(path, body) if body is not None else self.get(path)
        if not r.ok:
            raise AssertionError(f'{path}: {r.status_code} {r.text[:300]}')
        return r.json()

    def order(self, oid):
        return self.j(f'/api/orders/{oid}')

    def wait(self, oid, statuses, secs=180):
        t = time.time()
        o = None
        while time.time() - t < secs:
            o = self.order(oid)
            if o['status'] in statuses:
                return o
            if any(j['status'] in ('failed', 'waiting') for j in o['jobs']):
                return o
            time.sleep(0.5)
        return o


def camera_write(src, dest):
    """Writes a photo the way tether software does: in pieces, with pauses."""
    data = open(src, 'rb').read()
    with open(dest, 'wb') as f:
        for i in range(0, len(data), len(data) // 4 + 1):
            f.write(data[i:i + len(data) // 4 + 1])
            f.flush()
            time.sleep(0.25)


def new_customer(app, name, phone, email_addr, photos, hot):
    s = app.j('/api/sessions', {'station': 1, 'name': name, 'phone': phone, 'email': email_addr})
    for p in photos:
        camera_write(os.path.join(FIX, p), os.path.join(hot, f'{name}_{p}'))
    t = time.time()
    scr = None
    while time.time() - t < 60:
        scr = app.get(f"/api/screen?s=1&k={KEY['k']}").json()
        if scr['session'] and scr['session']['id'] == s['id'] and len(scr['photos']) >= len(photos):
            break
        time.sleep(0.5)
    return s, scr


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--keep', action='store_true')
    ap.add_argument('--pdf', action='store_true')
    ap.add_argument('--home', default='')
    a = ap.parse_args()
    home = a.home or tempfile.mkdtemp(prefix='redphoto-test-')
    os.makedirs(home, exist_ok=True)
    hot = os.path.join(home, 'camera')
    os.makedirs(hot, exist_ok=True)
    pdf_dir = os.path.join(home, 'printed-pdfs')

    smtp_port, wa_port, port, gem_port = free_port(), free_port(), free_port(), free_port()
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    smtp = socketserver.ThreadingTCPServer(('127.0.0.1', smtp_port), SMTPHandler)
    threading.Thread(target=smtp.serve_forever, daemon=True).start()
    wa = ThreadingHTTPServer(('127.0.0.1', wa_port), WAHandler)
    threading.Thread(target=wa.serve_forever, daemon=True).start()
    gem = ThreadingHTTPServer(('127.0.0.1', gem_port), GemHandler)
    threading.Thread(target=gem.serve_forever, daemon=True).start()

    use_pdf = a.pdf and 'Microsoft Print to PDF' in subprocess.run(
        ['powershell', '-NoProfile', '-Command', '(Get-Printer).Name'], capture_output=True, text=True).stdout
    settings = {
        'studio': {'name': 'Test Studio', 'phone': '+91 98000 00000', 'address': '1 Test Road', 'currency': '₹'},
        'billing': {'prefix': 'RP', 'tax_rate': 18, 'tax_inclusive': True, 'tax_label': 'GST', 'upi_id': 'teststudio@upi', 'upi_name': 'Test Studio'},
        'stations': [{'id': 1, 'name': 'Studio 1', 'hot_folder': hot}],
        'money': {'on': True},                  # the money screens are tested here; off is the studio's default
        'access': {'open': False},              # PINs and the admin password are tested here; the studio runs open
        'editing': {'ai': True, 'approve_before_print': True, 'timeout': 20, 'customer_review': True},
        'printing': ({'mode': 'spooler', 'printer': 'Microsoft Print to PDF', 'print_to_file_dir': pdf_dir} if use_pdf else {'mode': 'folder'}),
        'email': {'enabled': True, 'host': '127.0.0.1', 'port': smtp_port, 'security': 'none', 'user': '', 'from_email': 'studio@test.local', 'from_name': 'Test Studio'},
        'whatsapp': {'mode': 'cloud', 'dry_run': False, 'api_base': f'http://127.0.0.1:{wa_port}/v23.0', 'phone_number_id': '123', 'template': 'photos_ready'},
    }
    with open(os.path.join(home, 'settings.json'), 'w', encoding='utf-8') as f:
        json.dump(settings, f, indent=2)
    with open(os.path.join(home, 'secrets.json'), 'w', encoding='utf-8') as f:
        json.dump({'whatsapp_token': 'TEST-TOKEN'}, f)
    env = dict(os.environ, REDPHOTO_HOME=home, REDPHOTO_FAKE_CLAUDE=os.path.join(ROOT, 'tools', 'fake_claude.py'),
               REDPHOTO_PIN='2468', REDPHOTO_TEST='1', PYTHONIOENCODING='utf-8', REDPHOTO_GEMINI_API=f'http://127.0.0.1:{gem_port}',
               REDPHOTO_DESKTOP_KEY='selftest-desktop-key')
    app = App(home, port, env)
    print(f'test data folder: {home}\nprinting: {"Microsoft Print to PDF (real spooler)" if use_pdf else "saved files"}\n')
    try:
        check('server starts', app.start())
        check('staff API refuses without PIN', app.get('/api/desk').status_code == 401)
        check('wrong PIN refused', app.post('/api/login', {'pin': '0000'}).status_code == 400)
        check('staff PIN signs in', app.post('/api/login', {'pin': '2468'}).ok)
        # the admin portal (7 Dec 2026): Settings, End of day and staff open only after the admin password, even for the owner
        check('admin portal: locked until the admin password, even for the owner', app.s.get(f'{app.base}/api/settings').status_code == 403
              and app.s.get(f'{app.base}/settings', allow_redirects=False).headers.get('Location', '').startswith('/admin'))
        check('admin portal: a wrong password is refused', app.post('/api/admin/unlock', {'password': '999999'}).status_code == 400)
        check("admin portal: before a password is set, the owner's PIN opens it", app.post('/api/admin/unlock', {'password': '2468'}).ok
              and app.s.get(f'{app.base}/api/settings').ok and app.j('/api/me')['admin'])
        check('admin portal: a password of fewer than 6 characters is refused', app.post('/api/admin/password', {'password': 'abc'}).status_code == 400)
        pw_set = app.post('/api/admin/password', {'password': 'studio-test-pw'})
        app.post('/api/admin/lock', {})
        check('admin portal: Lock closes it and signs this computer out', pw_set.ok and app.s.get(f'{app.base}/api/settings').status_code in (401, 403))
        check("admin portal: once a password is set, the owner's PIN no longer opens it, the password does",
              app.post('/api/admin/unlock', {'password': '2468'}).status_code == 400 and app.post('/api/admin/unlock', {'password': 'studio-test-pw'}).ok
              and app.s.get(f'{app.base}/api/settings').ok)
        # 7 Dec 2026: the job runners' look for work (every 0.7 s) raised the change number, so every screen drew itself
        # again every 1.5 s and wiped a bill book number while the cashier typed it
        app.j('/api/device/hello', {'page': '/cashier', 'order_id': None})
        r0 = app.get('/api/rev').json()['rev']
        time.sleep(3)
        app.j('/api/device/hello', {'page': '/cashier', 'order_id': None})
        r1 = app.get('/api/rev').json()['rev']
        check('an idle studio does not tell the screens to draw again (looking for work and heartbeats are no change)', r1 == r0, f'{r0} -> {r1}')
        KEY['k'] = app.j('/api/me')['stations'][0]['screen'].split('k=')[1]
        stand_in_editor(app)
        check('customer screen needs its own address key', app.s.get(f'{app.base}/api/screen?s=1').status_code == 403
              and app.s.get(f'{app.base}/api/screen?s=1&k=wrong').status_code == 403)
        check('static files cannot leave the web folder', all(app.s.get(app.base + u).status_code == 404 for u in
              ['/static/..%2F..%2Fapp%2Fcommon.py', '/static/%2e%2e/%2e%2e/server.py', '/static/C:%5CWindows%5Cwin.ini', '/static/D:secrets.json']))

        # 1 to 3: photo taken, shows on screen, customer picks
        s, scr = new_customer(app, 'Priya', '98765 43210', 'priya@test.local', ['IMG_0001.jpg', 'IMG_0002.jpg', 'IMG_0004.jpg', 'IMG_0007.jpg'], hot)
        check('1-2 camera photos show on the customer screen', scr and len(scr['photos']) == 4, f"{len(scr['photos']) if scr else 0} of 4")
        ids = [p['id'] for p in scr['photos']]
        check('screen photo is served to its screen', app.get(scr['photos'][0]['thumb']).headers.get('Content-Type') == 'image/jpeg')
        for pid in ids[:3]:
            app.j('/api/screen/pick', {'s': 1, 'k': KEY['k'], 'photo_id': pid, 'picked': True})
        scr = app.get(f"/api/screen?s=1&k={KEY['k']}").json()
        check('3 customer picks 3 photos', sum(p['picked'] for p in scr['photos']) == 3)

        # 4 package, 5 bill, 6 pay
        import concurrent.futures as cf
        with cf.ThreadPoolExecutor(3) as ex:
            outs = list(ex.map(lambda _: app.post('/api/screen/order', {'s': 1, 'k': KEY['k'], 'package_id': 'classic', 'bill': False}), range(3)))
        picked_orders = [x for x in app.j('/api/orders?view=cashier')['orders'] if x['session']['id'] == s['id']]
        check('a double tap makes one order', len(picked_orders) == 1, len(picked_orders))
        oid = picked_orders[0]['id']
        o = app.order(oid)
        check('4 package chosen, one extra photo charged', o['total'] == 649 and o['extra_count'] == 1, f"total {o['total']}")
        check('order waits at the cashier', any(x['id'] == oid for x in app.j('/api/orders?view=cashier')['orders']))
        check('a photo in an order cannot be hidden', app.post('/api/photos/hide', {'photo_ids': [ids[0]], 'hidden': True}).status_code == 400)
        app.j(f'/api/orders/{oid}/reprice', {'discount': 49})
        bill = app.j(f'/api/orders/{oid}/bill', {})['bill_no']
        o = app.order(oid)
        check('5 bill made with a bill number', re.fullmatch(r'RP\d{4}-\d{4}', bill or '') and o['total'] == 600, bill)
        check('5 GST inside the price', abs(o['tax'] - round(600 - 600 / 1.18, 2)) < 0.01, o['tax'])
        check('5 bill PDF made', app.get(f'/files/bill/{oid}').headers.get('Content-Type') == 'application/pdf')
        scr = app.get(f"/api/screen?s=1&k={KEY['k']}").json()
        check('6 screen shows the UPI code', scr['order']['upi'] and app.get(f"/api/screen/upi.png?s=1&k={KEY['k']}").content[:4] == b'\x89PNG')
        MANUAL.add(oid)                              # this order the test edits by hand, step by step
        app.j(f'/api/orders/{oid}/pay', {'method': 'upi'})

        # 7 the studio's editor (15 Dec 2026: Paramount's own editors edit every photo, through the shared folders)
        o = app.wait(oid, ('editing',), 60)
        ed = [x for x in app.j('/api/editing')['orders'] if x['id'] == oid]
        tofolder = ed[0]['to_edit'] if ed else ''
        t = time.time()
        while tofolder and time.time() - t < 30 and not os.path.exists(os.path.join(tofolder, 'ORDER.txt')):
            time.sleep(0.3)
        got = sorted(f for f in os.listdir(tofolder)) if tofolder and os.path.isdir(tofolder) else []
        check('7 the paid photos wait in 2 To edit, in a folder named after the bill and the customer, with the order note',
              ed and bill in tofolder and 'Priya' in tofolder and '2 To edit' in tofolder and len([f for f in got if f != 'ORDER.txt']) == 3 and 'ORDER.txt' in got, got)
        note = open(os.path.join(tofolder, 'ORDER.txt'), encoding='utf-8').read() if 'ORDER.txt' in got else ''
        check('7 the order note says the customer, the package and where to save', 'Priya' in note and 'Classic' in note and '3 Edited' in note, note[:120])
        firsts = sorted(f for f in got if f != 'ORDER.txt')
        app.j('/api/editing/take', {'order_id': oid})
        mine = next(x for x in app.j('/api/editing')['orders'] if x['id'] == oid)
        note_there = [f for f in os.listdir(tofolder) if f.startswith('TAKEN by ')]
        app.j('/api/editing/take', {'order_id': oid, 'leave': True})
        check('7 an editor takes a bill, the others see who has it, and can be given back', mine['mine'] and mine['taken'] and len(note_there) == 1
              and not [f for f in os.listdir(tofolder) if f.startswith('TAKEN by ')] and not next(x for x in app.j('/api/editing')['orders'] if x['id'] == oid)['taken'], (mine['taken'], note_there))
        editor_save(tofolder, ed[0]['edited'], firsts[:2])
        t = time.time()                          # the two saves are taken within a few seconds (slower on a busy PC)
        while time.time() - t < 30 and len([e for e in app.order(oid)['edits'] if e['preview']]) < 2:
            time.sleep(0.5)
        time.sleep(2)
        o = app.order(oid)
        check('7 two of three edited: the order still waits for the editor', o['status'] == 'editing'
              and len([e for e in o['edits'] if e['preview']]) == 2, (o['status'], len([e for e in o['edits'] if e['preview']])))
        scr = app.get(f"/api/screen?s=1&k={KEY['k']}").json()
        check("7 the customer's screen shows each edited photo as soon as it is saved", len(scr['order']['edits']) == 2, len(scr['order']['edits']))
        r = app.post(f'/api/orders/{oid}/approve', {})
        check('7 nothing goes on while a photo waits for the editor', r.status_code == 400, r.text[:100])
        editor_save(tofolder, ed[0]['edited'], firsts[2:], brighter=1.15)
        o = app.wait(oid, ('review',), 60)
        check("7 all edited: the customer compares before and after", o['status'] == 'review' and all(e['source'] == 'editor' and e['preview'] for e in o['edits']),
              [(e['source'], bool(e['preview'])) for e in o['edits']])
        scr = app.get(f"/api/screen?s=1&k={KEY['k']}").json()
        bf = [e.get('before') for e in scr['order']['edits']]
        check('7 the before is cropped to the after, ready to compare', len(bf) == 3 and all(bf) and app.get(bf[0]).headers.get('Content-Type') == 'image/jpeg', bf)
        wl = app.order(oid).get('wa_link') or ''
        check('7 WhatsApp says only the thank you, no bill number', 'Thank%20you%20for%20choosing' in wl and str(app.order(oid)['bill_no']) not in wl and 'Bill' not in wl, wl)
        v1 = o['edits'][0]
        check('7 edited photo is served', app.get(v1['preview']).headers.get('Content-Type') == 'image/jpeg')
        from PIL import Image
        import io as _io
        before = [e['preview'] for e in o['edits']]
        time.sleep(1.5)
        editor_save(tofolder, ed[0]['edited'], firsts[:1], brighter=0.9)
        t = time.time()
        while time.time() - t < 20 and [e['preview'] for e in app.order(oid)['edits']] == before and \
                app.order(oid)['edits'][0]['version'] == o['edits'][0]['version']:
            time.sleep(0.5)
        o2_ = app.order(oid)
        check("7 the editor saves a photo again before Proceed: the new one replaces it", o2_['status'] == 'review'
              and max(e['version'] for e in o2_['edits']) > max(e['version'] for e in o['edits']), [e['version'] for e in o2_['edits']])
        lg = Image.new('RGBA', (300, 120), (0, 0, 0, 0))
        lg.paste((220, 20, 30, 255), (0, 0, 300, 120))
        bio = _io.BytesIO()
        lg.save(bio, 'PNG')
        r = app.s.post(f'{app.base}/api/settings/logo', data=bio.getvalue(), headers={'Content-Type': 'image/png'})
        check('the studio logo is saved from Settings', r.ok and r.json()['look']['logo'], r.text[:100])

        # 8 print, 9 send
        app.j(f'/api/orders/{oid}/approve', {})
        o = app.wait(oid, ('ready',), 240)
        check('8 printed with the bill number', o['status'] == 'ready' and len([p for p in o['prints'] if p['status'] == 'sent']) == 3
              and all(p['file'].startswith(bill) for p in o['prints']), o['status'] + ' ' + str(o.get('error')))
        if use_pdf:
            pdfs = [f for f in os.listdir(pdf_dir) if f.startswith(bill)] if os.path.isdir(pdf_dir) else []
            check('8 the Windows spooler printed 3 pages', len(pdfs) == 3, pdfs)
        bills = [d for d in os.listdir(os.path.join(home, 'Studio folders', '4 Print')) if d.startswith(bill)]
        pfiles = os.listdir(os.path.join(home, 'Studio folders', '4 Print', bills[0])) if bills else []
        check('8 the print files are in 4 Print, in the bill\'s folder, for the person at the printer', len(pfiles) == 3, pfiles)
        bank = [d for d in os.listdir(os.path.join(home, 'Studio folders', '5 Bank')) if d.startswith('919876543210') or d.startswith('9876543210')]
        card = open(os.path.join(home, 'Studio folders', '5 Bank', bank[0], 'customer.txt'), encoding='utf-8').read() if bank else ''
        visit = [dp for dp, _, fs in os.walk(os.path.join(home, 'Studio folders', '5 Bank', bank[0])) if bill in dp] if bank else []
        check('9 the bank has the customer: their details and the finished photos of this visit', bank and 'Priya' in card and 'priya@test.local' in card
              and bill in card and visit and len([f for f in os.listdir(visit[0]) if f.endswith('.jpg')]) == 3, (bank, card[:100]))
        check('9 email sent with photos and bill', len(MAILS) == 1 and _attachments(MAILS[0]) == (3, 1), _attachments(MAILS[0]) if MAILS else 'no mail')
        media = [w for w in WA if w['path'].endswith('/media')]
        msgs = [w for w in WA if w['path'].endswith('/messages')]
        check('9 WhatsApp: 3 photos uploaded, 3 template messages', len(media) == 3 and len(msgs) == 3)
        check('9 WhatsApp to the right number with the token', msgs and all(m['json']['to'] == '919876543210' and m['auth'] == 'Bearer TEST-TOKEN' for m in msgs))
        check('9 WhatsApp template carries the photo, and no bill number', msgs and msgs[0]['json']['template']['components'][0]['parameters'][0]['image']['id'].startswith('media-')
              and bill not in json.dumps(msgs[0]['json']))

        # the studio's own folder names (16 Dec 2026): a job moves to another folder at once; mistakes are refused
        other = os.path.join(home, 'EDITING WORK')
        os.makedirs(other, exist_ok=True)
        was = app.j('/api/folders/check', {})
        ch = app.j('/api/folders/choose', {'kind': 'edit', 'path': other})
        check('folders: a job can use a folder with any name', next(r for r in ch['rows'] if r['kind'] == 'edit')['path'] == os.path.normpath(other) and len(was['rows']) == 5)
        check('folders: a folder that is not there, or already has another job, is refused',
              app.post('/api/folders/choose', {'kind': 'bank', 'path': other + ' X'}).status_code == 400 and app.post('/api/folders/choose', {'kind': 'bank', 'path': other}).status_code == 400)
        bk = app.j('/api/folders/choose', {'kind': 'edit', 'path': ''})
        check('folders: and back to the usual one', next(r for r in bk['rows'] if r['kind'] == 'edit')['name'] == '2 To edit')

        # 10 given
        check('order shows at pickup', any(x['id'] == oid for x in app.j('/api/orders?view=pickup')['orders']))
        app.j(f'/api/orders/{oid}/given', {})
        check('10 given to the customer', app.order(oid)['status'] == 'given')
        check('after hand over, new shots never join that customer', app.j(f"/api/screen?s=1&k={KEY['k']}")['session'] is None)

        # reprint
        app.j(f'/api/orders/{oid}/reprint', {'photo_ids': [ids[1]], 'copies': 2, 'reason': 'extra copy', 'amount': 50, 'method': 'cash'})
        t = time.time()
        while time.time() - t < 90:
            o = app.order(oid)
            rp = [p for p in o['prints'] if p['reprint_id']]
            if rp and all(p['status'] == 'sent' for p in rp):
                break
            time.sleep(0.5)
        check('reprint goes to the printer', rp and rp[0]['copies'] == 2 and rp[0]['status'] == 'sent')

        # passport
        s2, scr = new_customer(app, 'Arjun', '9123456789', '', ['IMG_0008.jpg'], hot)
        app.j('/api/screen/pick', {'s': 1, 'k': KEY['k'], 'photo_id': scr['photos'][0]['id'], 'picked': True})
        o2 = app.j('/api/screen/order', {'s': 1, 'k': KEY['k'], 'package_id': 'passport', 'bill': False})['order_id']
        app.j(f'/api/orders/{o2}/bill', {})
        app.j(f'/api/orders/{o2}/pay', {'method': 'cash'})
        app.wait(o2, ('review',), 300)
        app.j(f'/api/orders/{o2}/approve', {})
        o = app.wait(o2, ('ready',), 180)
        sheet = [p for p in o['prints'] if 'passport' in p['file']]
        check('passport sheet printed', o['status'] == 'ready' and sheet and sheet[0]['size'] == '6x4', o['status'])
        if sheet:
            from PIL import Image
            im = Image.open(os.path.join(home, 'sessions', str(s2['id']), 'print', sheet[0]['file']))
            check('passport sheet is 6x4 at 300 dpi', im.size == (1800, 1200), im.size)
        exp = os.path.join(home, 'sessions', str(s2['id']), 'export')
        dfiles = [os.path.join(dp, f) for dp, _, fs in os.walk(exp) for f in fs if re.search(r'_(35x45|2x2in|30x40)\.jpg$', f)]
        sizes = sorted(Image.open(f).size for f in dfiles)
        white = all(min(Image.open(f).convert('RGB').getpixel((4, 4))) >= 248 for f in dfiles)
        check("passport: the three digital files offices ask for, made from the editor's photo", sizes == sorted([(413, 531), (600, 600), (354, 472)]), sizes)
        if sheet:
            px = Image.open(os.path.join(home, 'sessions', str(s2['id']), 'print', sheet[0]['file'])).convert('RGB').getpixel((1760, 1170))
            check('no logo on passport sheets', min(px) > 200, px)

        # a digital only order: edited, sent, never printed
        s3, scr = new_customer(app, 'Meera', '', 'meera@test.local', ['IMG_0005.jpg', 'IMG_0006.jpg'], hot)
        for p in scr['photos']:
            app.j('/api/screen/pick', {'s': 1, 'k': KEY['k'], 'photo_id': p['id'], 'picked': True})
        o3 = app.j('/api/screen/order', {'s': 1, 'k': KEY['k'], 'package_id': 'digital', 'bill': False})['order_id']
        app.j(f'/api/orders/{o3}/bill', {})
        app.j(f'/api/orders/{o3}/pay', {'method': 'card'})
        app.wait(o3, ('review',), 120)
        app.j(f'/api/orders/{o3}/approve', {})
        o = app.wait(o3, ('ready',), 120)
        check('digital only order skips the printer', o['status'] == 'ready' and not o['prints'] and len(MAILS) == 2)

        # void with refund
        s4, scr = new_customer(app, 'Ravi', '9000000001', '', ['IMG_0003.jpg'], hot)
        app.j('/api/screen/pick', {'s': 1, 'k': KEY['k'], 'photo_id': scr['photos'][0]['id'], 'picked': True})
        o4 = app.j('/api/screen/order', {'s': 1, 'k': KEY['k'], 'package_id': 'classic', 'bill': False})['order_id']
        app.j(f'/api/orders/{o4}/bill', {})
        app.j(f'/api/orders/{o4}/pay', {'method': 'cash'})
        app.j(f'/api/orders/{o4}/void', {'reason': 'customer left', 'refund_amount': 499, 'refund_method': 'cash', 'manager_pin': '2468'})
        o = app.order(o4)
        check('void keeps the bill number and records the refund', o['status'] == 'void' and o['bill_no'] and o['refund_amount'] == 499)

        # privacy: the open screen sees only its own customer
        other = ids[0]
        check('screen cannot open another customer’s photo', app.s.get(f"{app.base}/media/s/1/{other}/thumb?k={KEY['k']}").status_code == 403)

        # power cut while printing: the print that was going out waits for staff, nothing prints twice
        app.stop()
        db = sqlite3.connect(os.path.join(home, 'studio.db'))
        db.execute("UPDATE orders SET status='printing', ready_at=NULL WHERE id=?", (o2,))
        db.execute("UPDATE prints SET status='sending' WHERE order_id=? AND reprint_id IS NULL", (o2,))
        db.execute("INSERT INTO jobs(order_id, kind, status, attempts, created_at, updated_at) VALUES(?, 'print', 'running', 1, datetime('now'), datetime('now'))", (o2,))
        db.commit()
        db.close()
        before = len(os.listdir(pdf_dir)) if use_pdf and os.path.isdir(pdf_dir) else 0
        check('server starts again after the cut', app.start())
        app.post('/api/login', {'pin': '2468'})
        o = app.wait(o2, ('waiting',), 30)
        waiting = any(j['status'] == 'waiting' for j in o['jobs'])
        check('unsure print waits for staff instead of printing twice', waiting, o.get('error'))
        app.j(f'/api/orders/{o2}/confirm-prints', {'came_out': True})
        o = app.wait(o2, ('ready',), 120)
        after = len(os.listdir(pdf_dir)) if use_pdf and os.path.isdir(pdf_dir) else 0
        check('after staff confirm the order finishes, no second print', o['status'] == 'ready' and after == before, f'{before} -> {after}')

        # end of day
        rep = app.j('/api/report')
        check('end of day totals', rep['orders'] == 4 and rep['refunds'] == 499 and rep['net'] == 600 + 150 + 299 + 499 - 499 + 50,
              f"orders {rep['orders']}, net {rep['net']}, by {rep['by_method']}")
        customer_flow(app, hot)
        multi_person(app, hot, home)
        hc = app.j('/api/health')
        check('health page answers', len(hc['checks']) >= 7, [c['name'] for c in hc['checks'] if not c['ok']])
        pages = ['/', '/desk', '/cashier', '/agent', '/pickup', '/settings', '/report', '/screen?s=1', '/login']
        check('every page loads', all(app.get(p).status_code == 200 for p in pages))

        # Gemini, connected once in Settings (a stand in for Google): wrong key and a key without billing are told why,
        # a good key picks the Pro picture model, the key never goes back to a browser, Disconnect forgets it
        # bill numbers: the bill book's own number (once only), and the month-year style (MG1126117)
        app.j('/api/settings', {'billing': {'prefix': 'MG', 'format': 'month-year'}})
        bills = []
        for nm, ph in (('Bina', 'IMG_0004.jpg'), ('Chitra', 'IMG_0003.jpg'), ('Devi', 'IMG_0005.jpg')):
            sx, scr = new_customer(app, nm, '', '', [ph], hot)
            app.j('/api/screen/pick', {'s': 1, 'k': KEY['k'], 'photo_id': scr['photos'][0]['id'], 'picked': True})
            bills.append(app.j('/api/screen/order', {'s': 1, 'k': KEY['k'], 'package_id': 'classic', 'bill': False})['order_id'])
        r1 = app.post(f'/api/orders/{bills[0]}/bill', {'bill_no': 'mg 1126999'})
        r2 = app.post(f'/api/orders/{bills[1]}/bill', {'bill_no': 'MG1126999'})
        r3 = app.post(f'/api/orders/{bills[2]}/bill', {})
        mm = time.strftime('%m%y')
        check("a bill book number is used as typed, and only once", r1.ok and r1.json()['bill_no'] == 'MG1126999' and r2.status_code == 400 and 'already used' in r2.text,
              (r1.text[:80], r2.text[:80]))
        check('month-year bill numbers', r3.ok and re.fullmatch(rf'MG{mm}\d+', r3.json()['bill_no']), r3.text[:80])
        for b_ in bills:
            app.post(f'/api/orders/{b_}/void', {'reason': 'self test', 'manager_pin': '2468'})

        # the studio's own file names: bill, date of birth on passports, phone, the editor's code
        app.j('/api/settings', {'editing': {'file_names': 'studio'}})
        fn = subprocess.run([sys.executable, '-c', "import json, sys; sys.path.insert(0, '.'); from app import jobs; "
                             "o = {'bill_no': 'MG1126117', 'package': json.dumps({'kind': 'print'}), 'approved_code': 'sh'}; "
                             "p = dict(o, package=json.dumps({'kind': 'passport'})); s = {'phone': '+91 98765 43210', 'dob': '1990-05-31'}; "
                             "print(json.dumps([jobs.file_name(o, s, 0, 1), jobs.file_name(p, s, 1, 2)]))"],
                            capture_output=True, text=True, cwd=ROOT, env=env)
        names = json.loads(fn.stdout.strip().splitlines()[-1]) if fn.returncode == 0 else fn.stderr[-200:]
        check("the studio's file names: bill, date of birth on passports, phone, editor code",
              names == ['MG1126117 9876543210 sh', 'MG1126117-02 31-05-1990 9876543210 sh'], names)
        app.j('/api/settings', {'editing': {'file_names': 'bill'}})

        # the files side of Paramount's way (18 Dec 2026, tools/paramount_lab/files_check.py, its own data folder): job
        # numbers, old files with a job's number, the camera folder by another address, a reused file name, print
        # files waiting for a print folder that is down, copies in the print file's name
        pf = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'paramount_lab', 'files_check.py')], capture_output=True, text=True,
                            cwd=ROOT, env=env, timeout=300)
        try:
            fc = json.loads(pf.stdout.strip().splitlines()[-1])
        except Exception:
            fc = {'crash': (pf.stdout + pf.stderr)[-300:]}
        mmyy = time.strftime('%m%y')
        check('their way: a job number used anywhere in their folders (any depth, any case) is never given again; bills in print do not count',
              fc.get('number') == f'MG{mmyy}791', fc.get('number') or fc.get('crash'))
        check("their way: an old file with the photo's job number is never taken as its edit; the editor's new one is",
              fc.get('old_file_taken') is False and fc.get('new_file_taken') is True, fc)
        check('their way: print files wait while the print folder cannot be reached (the order says why, nothing is made there) and go once it is back, "<bill>  5x7  1  x3"',
              fc.get('waiting_when_down') == 1 and 'print folder' in (fc.get('error_when_down') or '') and fc.get('print_folder_made') is False
              and fc.get('waiting_when_back') == 0 and fc.get('print_files') == ['RP-T1  5x7  1  x3.jpg'] and fc.get('error_when_back') is None, fc)
        check('the camera folder reached by another address brings no old shots; a new shot and a new shot with an old name still come in',
              fc.get('camera') == [2, 2, 3] and fc.get('reused_name') == 1, (fc.get('camera'), fc.get('reused_name'), fc.get('crash')))

        # their Image Bank (18 Dec 2026, tools/paramount_lab/imagebank_check.py: its own data folder and the stand-in of
        # their Image Bank on this computer only; never their real one)
        ibr = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'paramount_lab', 'imagebank_check.py')], capture_output=True, text=True,
                             cwd=ROOT, env=dict(env, REDPHOTO_IMAGEBANK_LOCAL_ONLY='1'), timeout=300)
        try:
            ib = json.loads(ibr.stdout.strip().splitlines()[-1])
        except Exception:
            ib = {'crash': (ibr.stdout + ibr.stderr)[-300:]}
        check('Image Bank: off by default with a practice run, tests reach only this computer, phones as the Image Bank keeps them',
              ib.get('defaults', [None])[:2] == [False, True] and ib.get('guard') is True
              and ib.get('phones') == ['9876543210'] * 4 + ['971501234567', ''], (ib.get('defaults'), ib.get('phones'), ib.get('crash')))
        check('Image Bank: the practice run sends nothing and is never sent later; edits accepted before the switch stay out',
              ib.get('practice_sent') == 0 and ib.get('after_practice_sent') == 0 and ib.get('before') == 'before'
              and ib.get('practice_text') == 'Practice run only, nothing sent', ib)
        check('Image Bank: a new customer is made once, the photo named their way is added and made the profile photo',
              ib.get('new_customer') == [1, ['9000000001']] and ib.get('profile_is_photo') is True
              and (ib.get('sent_name') or '').endswith('  31011990  9000000001.jpg') and (ib.get('sent_text') or '').startswith('Sent at'), ib)
        check('Image Bank: an existing customer is found by phone; a corrected save goes too and becomes the profile photo; a restart sends nothing twice',
              ib.get('found_existing') == [True, 2] and ib.get('resave') == [['sent', 'sent'], True, True] and ib.get('restart_same') is True, ib)
        check('Image Bank: while it is off the order says it waits and why, and it goes once it is back; another country keeps all its digits; off sends nothing',
              (ib.get('down') or [None])[0] == 'waiting' and 'does not answer' in str(ib.get('down')) and ib.get('up') == ['sent', 1]
              and ib.get('foreign') == ['971501234567'] and (ib.get('off') or [None])[:2] == [True, True] and (ib.get('check') or {}).get('ok'), ib)

        # the desktop app's report for the owner's tracker, backups before updates, the update buttons (6 Dec 2026)
        dk = {'X-Desktop-Key': env['REDPHOTO_DESKTOP_KEY']}
        check('the tracker report is closed without the desktop key', app.s.get(f'{app.base}/api/desktop/report').status_code == 403
              and app.s.get(f'{app.base}/api/desktop/report', headers={'X-Desktop-Key': 'wrong'}).status_code == 403)
        rep = app.s.get(f'{app.base}/api/desktop/report?since=0&limit=400', headers=dk).json()
        texts = ' '.join(e['text'] for e in rep['events'])
        check('the report holds the activity, the day and the system check', len(rep['events']) > 20 and rep['snapshot']['day']['customers'] >= 1
              and len(rep['snapshot']['checks']) >= 5 and rep['snapshot']['day']['paid_total'] > 0, (len(rep['events']), rep['snapshot']['day']))
        check('no customer name, phone or email leaves in the report', 'Priya' not in texts and '98765' not in texts and '@test.local' not in texts
              and 'a customer started on station' in texts, [e['text'] for e in rep['events'] if 'started' in e['text']][:2])
        sc = subprocess.run([sys.executable, '-c', "import sys; sys.path.insert(0, '.'); from app import report; print(report.scrub("
                             "'call +91 98765 43210 or 9876543210, mail a.b@c.in, at 2026-12-06 10:20:11, bill MG1126117, key ghp_' + 'a' * 36))"],
                            capture_output=True, text=True, cwd=ROOT, env=env)
        check('blanking keeps times and bill numbers, hides phones, emails and keys', sc.stdout.strip() ==
              'call [hidden] or [hidden], mail [hidden], at 2026-12-06 10:20:11, bill MG1126117, key [hidden]', sc.stdout.strip() or sc.stderr[-200:])
        bk = app.s.post(f'{app.base}/api/desktop/backup', json={'tag': '2.3.0'}, headers=dk)
        check('a backup before an update', bk.ok and os.path.exists(bk.json()['file']), bk.text[:120])
        app.s.post(f'{app.base}/api/desktop/state', json={'version': '2.3.0', 'update': {'state': 'ready', 'version': '2.3.1'}}, headers=dk)
        desk = app.j('/api/counts').get('desk') or {}
        rq = app.post('/api/desktop/request', {'what': 'restart-update'})
        p1 = app.s.get(f'{app.base}/api/desktop/ping', headers=dk).json()
        p2 = app.s.get(f'{app.base}/api/desktop/ping', headers=dk).json()
        check('the screens show a ready update, and Restart to update reaches the desktop app once', desk.get('update', {}).get('state') == 'ready'
              and rq.ok and p1.get('want') == 'restart-update' and p2.get('want') is None, (desk, rq.text[:80], p1, p2))
        support_chat(app, dk)
        log_errors = [l for l in open(os.path.join(home, 'logs', 'redphoto-studio.log'), encoding='utf-8') if ' ERROR ' in l]
        check('no unexpected errors in the log', not log_errors, log_errors[:2])
    except Exception as e:
        import traceback
        traceback.print_exc()
        check('test ran to the end', False, e)
    finally:
        app.stop()
        smtp.shutdown()
        wa.shutdown()
        gem.shutdown()
    bad = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(bad)} of {len(RESULTS)} checks passed{'' if not bad else ': FAIL'}")
    if not a.keep and not bad:
        shutil.rmtree(home, ignore_errors=True)
    else:
        print('test data kept in', home)
    sys.exit(1 if bad else 0)


def support_chat(app, dk):
    """The support chat (6 Dec 2026): staff and Red Dot ask the studio's agent, the desktop app carries the messages,
    and the studio tells Red Dot when something goes wrong."""
    def until(fn, secs=60):
        end = time.time() + secs
        while time.time() < end:
            v = fn()
            if v:
                return v
            time.sleep(0.4)
        return None
    desk = lambda p, body=None: (app.s.post(f'{app.base}{p}', json=body, headers=dk) if body is not None else app.s.get(f'{app.base}{p}', headers=dk)).json()
    check('the chat is closed to screens without the desktop key', app.s.get(f'{app.base}/api/desktop/chat').status_code == 403)
    bill = next((o['bill_no'] for o in app.j('/api/orders').get('orders', []) if o.get('bill_no')), None)
    ask = app.post('/api/support/chat', {'text': f'The printer did not print bill {bill or "RP0000"}. Call me on 98765 43210', 'to': 'agent'})
    mid = ask.json().get('id') if ask.ok else None
    ans = until(lambda: [m for m in app.j('/api/support/chat')['messages'] if m['role'] == 'agent' and m['reply_to'] == mid])
    check('a staff question gets an answer from your agent', ask.ok and bool(ans) and 'Stand in agent' in ans[0]['text'] and 'system check' in ans[0]['text'],
          (ask.text[:120], app.j('/api/support/chat')['messages'][-2:]))
    note = app.post('/api/support/chat', {'text': 'Hello Red Dot, the receipt printer is slow', 'to': 'support'})
    time.sleep(1.5)
    msgs = app.j('/api/support/chat')['messages']
    check('a message to Red Dot only gets no agent answer', note.ok and not any(m['reply_to'] == note.json().get('id') for m in msgs), msgs[-2:])
    out = desk('/api/desktop/chat')
    texts = ' '.join(m['text'] for m in out['out'])
    check('the chat goes out to Red Dot with the phone number blanked', len(out['out']) == 3 and '98765' not in texts and '[hidden]' in texts
          and out['out'][1]['reply_to'] == out['out'][0]['uid'] and out['since'] == 0, out)
    p = desk('/api/desktop/ping')
    check('the desktop app hears there is something to carry, and that a talk is under way', p['chat']['out'] == 3 and p['chat']['hot'], p)
    inc = [{'id': 5, 'uid': 'ownermsg00001', 'who': 'Red Dot', 'to_agent': 1, 'text': 'Why did the printer stop? Look at the errors.'},
           {'id': 6, 'uid': 'ownermsg00002', 'who': 'Eden at Red Dot', 'to_agent': 0, 'text': 'Hello team, an update comes tonight.'}]
    r1 = desk('/api/desktop/chat', {'sent': [m['uid'] for m in out['out']], 'incoming': inc})
    r2 = desk('/api/desktop/chat', {'sent': [], 'incoming': inc})
    check("Red Dot's messages come in once, even when carried twice", r1.get('got') == 2 and r2.get('got') == 0, (r1, r2))
    out2 = desk('/api/desktop/chat')
    check('carried messages are not sent again, and the newest of Red Dot is remembered', all(m['uid'] not in [o['uid'] for o in out['out']] for m in out2['out'])
          and out2['since'] == 6 and out2['seen'] == 0, out2)
    ans2 = until(lambda: [m for m in app.j('/api/support/chat')['messages'] if m['role'] == 'agent' and 'Why did the printer stop' in m['text']])
    check("your agent answers Red Dot's question (and the staff message is left to the staff)", bool(ans2)
          and sum(1 for m in app.j('/api/support/chat')['messages'] if m['role'] == 'agent') == 2, app.j('/api/support/chat')['messages'][-3:])
    c = app.j('/api/counts')
    check('the sidebar counts the new messages', c.get('support', 0) >= 3, c.get('support'))
    app.j('/api/support/chat?seen=1')
    c2 = app.j('/api/counts')
    check('opening Support marks them seen, and Red Dot hears it', c2.get('support') == 0 and desk('/api/desktop/chat')['seen'] == 6, (c2.get('support'), desk('/api/desktop/chat')))
    # something goes wrong: the studio tells Red Dot by itself
    app.s.post(f'{app.base}/api/desktop/state', json={'version': '2.4.0', 'update': {'state': 'error', 'error': 'GitHub answered 502'}}, headers=dk)
    found = desk('/api/desktop/chat', {'look': True}).get('found') or []
    issue = until(lambda: [m for m in app.j('/api/support/chat')['messages'] if m['kind'] == 'issue'])
    check('a problem is told to Red Dot as a note from your agent', any('GitHub answered 502' in f for f in found) and bool(issue)
          and issue[0]['role'] == 'agent' and 'Stand in agent' in issue[0]['text'], (found, issue))
    again = desk('/api/desktop/chat', {'look': True}).get('found') or []
    time.sleep(1)
    check('the same problem is not told twice', not any('GitHub answered 502' in f for f in again)
          and len([m for m in app.j('/api/support/chat')['messages'] if m['kind'] == 'issue']) == 1, again)
    app.s.post(f'{app.base}/api/desktop/state', json={'version': '2.4.0', 'update': {'state': 'idle'}}, headers=dk)
    page = app.get('/support')
    check('the Support screen opens for staff', page.status_code == 200 and 'Your agent' in page.text, page.status_code)


def customer_flow(app, hot):
    """7 Dec 2026: the customer does the five steps on their own screen; staff only confirm the money with a PIN."""
    k = KEY['k']
    sp = lambda path, body: app.s.post(app.base + path, json=dict({'s': 1, 'k': k}, **body), timeout=60)
    r = app.s.get(app.base + '/', allow_redirects=False)
    check("the studio's own computer opens the customer's screen", r.status_code == 302 and r.headers.get('Location', '').startswith('/screen?s='), r.headers.get('Location'))
    bad = sp('/api/screen/start', {'name': 'Kiran', 'phone': '123'})
    check('step 1: a short WhatsApp number is refused with the reason', bad.status_code == 400 and 'WhatsApp' in bad.text, bad.text[:80])
    no_dob = sp('/api/screen/start', {'name': 'Kiran', 'phone': '98777 66554'})
    check('step 1: the date of birth must be given', no_dob.status_code == 400 and 'date of birth' in no_dob.text, no_dob.text[:80])
    bad_mail = sp('/api/screen/start', {'name': 'Kiran', 'phone': '98777 66554', 'email': 'kiran-at-home', 'dob': '01011990'})
    check('step 1: email is optional, and a wrong one is refused with the reason', bad_mail.status_code == 400 and 'email' in bad_mail.text, bad_mail.text[:80])
    ok = sp('/api/screen/start', {'name': 'Kiran', 'phone': '98777 66554', 'dob': '01011990'})
    check('step 1: the customer starts with their name and number', ok.ok and ok.json().get('token'), ok.text[:80])
    data = open(os.path.join(FIX, 'IMG_0008.jpg'), 'rb').read()      # a file no other part of the test sends
    up = lambda key: app.s.post(app.base + '/api/screen/upload', data=data, headers={'X-Station': '1', 'X-Screen-Key': key, 'X-File-Name': 'phone_photo.jpg', 'Content-Type': 'application/octet-stream'})
    check('step 1: a wrong screen key cannot add photos', up('wrong').status_code == 403)
    u1, u2 = up(k), up(k)
    camera_write(os.path.join(FIX, 'IMG_0004.jpg'), os.path.join(hot, 'kiran_cam.jpg'))
    t = time.time()
    while time.time() - t < 40 and len(app.get(f'/api/screen?s=1&k={k}').json()['photos']) < 2:
        time.sleep(0.5)
    scr = app.get(f'/api/screen?s=1&k={k}').json()
    check('step 1: a photo added on the screen and a camera photo both arrive, the same file once', u1.ok and u2.json().get('duplicate') and len(scr['photos']) == 2, len(scr['photos']))
    link = sp('/api/screen/link', {'url': 'http://127.0.0.1:1/x.jpg'})
    st = {}
    if link.ok:
        for _ in range(30):
            st = app.get(f"/api/screen/link?s=1&k={k}&job={link.json()['job']}").json()
            if st.get('state') in ('done', 'failed'):
                break
            time.sleep(0.3)
    check('step 1: a link into the studio network is refused', st.get('state') == 'failed' and 'studio network' in st.get('message', ''), st)
    for p in scr['photos']:
        sp('/api/screen/pick', {'photo_id': p['id'], 'picked': True})
    o = sp('/api/screen/order', {'package_id': 'classic'}).json()
    od = app.order(o['order_id'])
    check('steps 2 and 3: the package makes the bill at once, ready to pay', od['status'] == 'billed' and od['bill_no'], od['status'])
    sp('/api/screen/back', {})
    old = app.order(o['order_id'])
    check('step 3: Change voids the unpaid bill (its number stays) and goes back to the packages', old['status'] == 'void' and old['bill_no'], old['status'])
    o = sp('/api/screen/order', {'package_id': 'classic'}).json()
    paid = sp('/api/screen/paid', {'method': 'cash'})
    check('step 3: Paid on the screen (no PIN for now) marks it paid and the agent starts', paid.ok and app.order(o['order_id'])['status'] in ('paid', 'editing', 'review', 'printing'), paid.text[:80])
    od = app.wait(o['order_id'], ('review', 'printing', 'ready'), 300)
    scr = app.get(f'/api/screen?s=1&k={k}').json()
    check("step 4: the customer's screen shows their edited photos", len(scr['order'].get('edits') or []) == 2 and app.get(scr['order']['edits'][0]['url']).headers.get('Content-Type') == 'image/jpeg', scr['order'].get('edits'))
    if od['status'] == 'review':
        ap = sp('/api/screen/approve', {})
        check('step 4: the customer can say Looks good', ap.ok, ap.text[:80])
    od = app.wait(o['order_id'], ('ready',), 240)
    dl = app.get(f'/api/screen/download?s=1&k={k}')
    check('step 5: Download all gives one zip of the finished photos', dl.ok and dl.headers.get('Content-Type') == 'application/zip' and dl.content[:2] == b'PK', dl.status_code)
    pr = sp('/api/screen/print', {})
    check('step 5: Print sends the photos to the printer again', pr.ok and pr.json().get('reprint_id'), pr.text[:80])
    done = sp('/api/screen/done', {})
    od = app.order(o['order_id'])
    check('step 5: Done hands it over and the screen is ready for the next customer', done.ok and od['status'] == 'given' and app.get(f'/api/screen?s=1&k={k}').json()['session'] is None, od['status'])
    studio_computers(app, sp, k)


def studio_computers(app, sp, k):
    """7 Dec 2026, the owner: three computers linked, each one's job set in Admin and changed at once; with a cashier's
    computer the customer's Paid waits for the cashier to confirm."""
    import requests
    pc = requests.Session()
    pc.headers['User-Agent'] = 'Mozilla/5.0 (a studio computer)'
    if not app.post('/api/admin/unlock', {'password': 'studio-test-pw'}).ok:      # Computers is in the admin portal
        app.post('/api/admin/unlock', {'password': '2468'})
    first = pc.get(app.base + '/api/rev', timeout=30).json()
    bare = requests.get(app.base + '/api/rev', timeout=30).json()
    check('a computer that opens the studio shows up in Admin (a bare request does not)', first.get('computer') and 'computer' not in bare
          and any(d['id'] == first['computer'] for d in app.j('/api/devices')['devices']), first)
    ch = app.post(f"/api/devices/{first['computer']}", {'home': 'cashier'})
    now = pc.get(app.base + '/api/rev', timeout=30).json()
    check("its job changed in Admin reaches it at once (the page goes to its new screen)", ch.ok and now.get('job') == '/cashier', now)
    ok = sp('/api/screen/start', {'name': 'Meera', 'phone': '98111 22334', 'dob': '01011990'})
    data = open(os.path.join(FIX, 'IMG_0006.jpg'), 'rb').read() + b'meera'      # its own file: other parts send this photo
    pid = app.s.post(app.base + '/api/screen/upload', data=data, headers={'X-Station': '1', 'X-Screen-Key': k, 'X-File-Name': 'meera.jpg',
                                                                           'Content-Type': 'application/octet-stream'}).json().get('photo_id')
    sp('/api/screen/pick', {'photo_id': pid, 'picked': True})
    o = sp('/api/screen/order', {'package_id': 'classic'}).json()
    said = sp('/api/screen/paid', {'method': 'upi'}).json()
    scr = app.get(f'/api/screen?s=1&k={k}').json()['order']
    counts = app.j('/api/counts')
    check("with a cashier's computer, the customer's Paid waits for the cashier (and the cashier hears of it)",
          ok.ok and said.get('waiting') and scr['status'] == 'billed' and scr['claim'] == 'upi' and counts.get('claims') == 1, (said, scr.get('status'), counts.get('claims')))
    od = app.order(o['order_id'])
    paid = app.post(f"/api/orders/{o['order_id']}/pay", {'version': od['version'], 'method': 'upi'})
    check("the cashier confirms it and the customer's screen goes on to the edits", paid.ok and app.order(o['order_id'])['status'] in ('paid', 'editing', 'review', 'printing', 'ready'), paid.text[:80])
    app.post(f"/api/devices/{first['computer']}", {'home': ''})
    app.wait(o['order_id'], ('review', 'printing', 'ready'), 300)
    sp('/api/screen/done', {})


def multi_person(app, hot, home):
    """Several people on several computers, all on the one hub."""
    def person(pin, computer):
        se = requests.Session()
        r = se.post(app.base + '/api/login', json={'pin': pin}, timeout=30)
        if r.ok and computer:
            se.post(app.base + '/api/device', json={'name': computer, 'home': ''}, timeout=30)
        return se, r

    def j(se, path, body=None):
        r = se.post(app.base + path, json=body or {}, timeout=60) if body is not None else se.get(app.base + path, timeout=60)
        return r

    owner = app.s
    owner.post(app.base + '/api/admin/unlock', json={'password': 'studio-test-pw'})      # the admin portal for adding people
    check('a manager needs a 6 digit PIN', owner.post(app.base + '/api/staff', json={'name': 'Sunil', 'roles': ['manager'], 'pin': '1234'}).status_code == 400)
    for name, roles, pin in [('Sunil', ['manager'], '654321'), ('Asha', ['cashier'], '1111'), ('Ravi', ['photographer'], '2222'), ('Meena', ['editor'], '3333')]:
        r = owner.post(app.base + '/api/staff', json={'name': name, 'roles': roles, 'pin': pin})
        if not r.ok:
            check(f'add {name}', False, r.text)
    check('two people cannot share a PIN', owner.post(app.base + '/api/staff', json={'name': 'Copy', 'roles': ['cashier'], 'pin': '1111'}).status_code == 400)
    asha, r1 = person('1111', 'Cashier counter')
    ravi, r2 = person('2222', 'Studio laptop')
    meena, r3 = person('3333', 'Editing desk')
    check('each person signs in on their own computer', r1.ok and r2.ok and r3.ok and r1.json()['name'] == 'Asha')
    check('a photographer cannot open the cashier', j(ravi, '/api/orders?view=cashier').status_code == 403 and j(ravi, '/api/desk').ok)
    check('a cashier cannot open Settings or the Desk', j(asha, '/api/settings').status_code == 403 and j(asha, '/api/desk').status_code == 403)
    j(asha, '/api/admin/unlock', {'password': 'studio-test-pw'})
    check('with the admin password the cashier opens the admin portal, and still not the Desk', j(asha, '/api/settings').ok and j(asha, '/api/desk').status_code == 403)
    pg = ravi.get(app.base + '/cashier', allow_redirects=False)
    check('a page outside your role sends you to the start', pg.status_code == 302 and pg.headers.get('Location') == '/')
    pg = ravi.get(app.base + '/settings', allow_redirects=False)
    check('an admin page sends you to the admin portal door', pg.status_code == 302 and pg.headers.get('Location', '').startswith('/admin'))

    # the photographer starts a customer and adds photos by hand (drag and drop)
    sess = j(ravi, '/api/sessions', {'station': 1, 'name': 'Kiran', 'phone': '9800011122', 'email': ''}).json()
    src = os.path.join(FIX, 'IMG_0007.jpg')
    data = open(src, 'rb').read()
    up = lambda se: se.post(app.base + '/api/upload', data=data, headers={'X-Station': '1', 'X-Session': str(sess['id']), 'X-File-Name': 'kiran%20one.jpg',
                                                                            'Content-Type': 'application/octet-stream'}, timeout=60)
    u1, u2 = up(ravi), up(ravi)
    check('photos added by hand reach the customer', u1.ok and u1.json().get('photo_id') and u2.json().get('duplicate'))
    check('the cashier cannot add photos', up(asha).status_code == 403)

    # the camera link on another computer (the real PowerShell script)
    key = None
    bat = owner.get(app.base + '/api/link/bat?s=1').text
    import re as _re
    m = _re.search(r'-Key (\S+)', bat)
    key = m.group(1) if m else ''
    cam = os.path.join(home, 'remote-camera')
    os.makedirs(cam, exist_ok=True)
    for i, f in enumerate(['IMG_0002.jpg', 'IMG_0006.jpg']):
        camera_write(os.path.join(FIX, f), os.path.join(cam, f'link_{i}.jpg'))
    ps = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', os.path.join(ROOT, 'web', 'tools', 'camera-link.ps1'),
                         '-Hub', app.base, '-Station', '1', '-Key', key, '-Folder', cam, '-Once'], capture_output=True, text=True, timeout=120)
    scr = app.get(f"/api/screen?s=1&k={KEY['k']}").json()
    names = [p['name'] for p in scr['photos']]
    check('the camera link sends shots from another computer', 'link_0.jpg' in names and 'link_1.jpg' in names, (ps.stdout or ps.stderr)[-300:])
    ps2 = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', os.path.join(ROOT, 'web', 'tools', 'camera-link.ps1'),
                          '-Hub', app.base, '-Station', '1', '-Key', key, '-Folder', cam, '-Once'], capture_output=True, text=True, timeout=120)
    scr = app.get(f"/api/screen?s=1&k={KEY['k']}").json()
    check('a restarted camera link sends nothing twice', [p['name'] for p in scr['photos']].count('link_0.jpg') == 1)
    old = requests.post(app.base + '/api/link/upload', data=open(os.path.join(FIX, 'IMG_0003.jpg'), 'rb').read(),
                        headers={'X-Link-Key': key, 'X-Station': '1', 'X-File-Name': 'old.jpg', 'X-File-Mtime': str(time.time() - 7200), 'X-Client-Now': str(time.time())})
    check('a shot from before anyone was on the station waits as unassigned', old.ok and old.json().get('session_id') is None)
    bad = requests.post(app.base + '/api/link/upload', data=b'x' * 10, headers={'X-Link-Key': 'wrong', 'X-Station': '1', 'X-File-Name': 'a.jpg'})
    check('a wrong camera link key is refused', bad.status_code == 403)

    # the customer picks, the cashier bills and takes the money, the editor approves
    for p in scr['photos'][:2]:
        app.j('/api/screen/pick', {'s': 1, 'k': KEY['k'], 'photo_id': p['id'], 'picked': True})
    oid = app.j('/api/screen/order', {'s': 1, 'k': KEY['k'], 'package_id': 'classic', 'bill': False})['order_id']
    o = app.order(oid)
    j(asha, '/api/device/hello', {'page': '/cashier', 'order_id': oid})
    o = app.order(oid)
    check('everyone sees which computer has an order open', any('Cashier counter (Asha)' in x for x in o['open_elsewhere']), o['open_elsewhere'])
    stale = o['version']
    check('the cashier makes the bill', j(asha, f'/api/orders/{oid}/bill', {'version': stale}).ok)
    r = j(asha, f'/api/orders/{oid}/reprice', {'version': stale, 'discount': 10})
    check('a change made on an old screen is refused', r.status_code == 400 and 'changed' in r.text, r.text[:120])
    o = app.order(oid)
    check('the editor cannot take payments', j(meena, f'/api/orders/{oid}/pay', {'version': o['version'], 'method': 'cash'}).status_code == 403)
    check('the cashier takes the money', j(asha, f'/api/orders/{oid}/pay', {'version': o['version'], 'method': 'cash'}).ok)
    again = j(asha, f'/api/orders/{oid}/pay', {'method': 'cash'})
    check('a second click cannot take the money twice', again.status_code == 400 and 'already paid' in again.text, again.text[:100])
    o = app.wait(oid, ('review',), 300)
    check('the cashier cannot approve edits', j(asha, f'/api/orders/{oid}/approve', {'version': o['version']}).status_code == 403)
    check('the editor approves on their computer', j(meena, f'/api/orders/{oid}/approve', {'version': o['version']}).ok)
    o = app.wait(oid, ('ready',), 120)
    check('who did what is on the order', o['billed_by'].startswith('Asha') and o['paid_by'].startswith('Asha') and o['approved_by'].startswith('Meena'),
          (o['billed_by'], o['paid_by'], o['approved_by']))
    check('End of day is in the admin portal: locked without the password', j(ravi, '/api/report').status_code == 403)
    rep = j(asha, '/api/report').json()
    check('end of day shows takings per person', rep['by_staff'].get('Asha') == o['paid_amount'], rep['by_staff'])
    devs = app.j('/api/devices')['devices']
    check('the owner sees every computer', {'Cashier counter', 'Studio laptop', 'Editing desk'} <= {d['name'] for d in devs})
    cid = [d for d in devs if d['name'] == 'Cashier counter'][0]['id']
    app.j(f'/api/devices/{cid}', {'signout': True})
    check('a computer signed out by the owner must sign in again', j(asha, '/api/counts').status_code == 401)
    evil = requests.post(app.base + '/api/sessions', json={'station': 1, 'name': 'x'}, headers={'Origin': 'http://evil.example'}, cookies=owner.cookies)
    check('another web site cannot post into the studio', evil.status_code == 403)


def _attachments(raw):
    m = email.message_from_bytes(raw)
    jpg = pdf = 0
    for part in m.walk():
        fn = part.get_filename() or ''
        if fn.lower().endswith('.jpg'):
            jpg += 1
        elif fn.lower().endswith('.pdf'):
            pdf += 1
    return jpg, pdf


if __name__ == '__main__':
    main()
