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

    smtp_port, wa_port, port = free_port(), free_port(), free_port()
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    smtp = socketserver.ThreadingTCPServer(('127.0.0.1', smtp_port), SMTPHandler)
    threading.Thread(target=smtp.serve_forever, daemon=True).start()
    wa = ThreadingHTTPServer(('127.0.0.1', wa_port), WAHandler)
    threading.Thread(target=wa.serve_forever, daemon=True).start()

    use_pdf = a.pdf and 'Microsoft Print to PDF' in subprocess.run(
        ['powershell', '-NoProfile', '-Command', '(Get-Printer).Name'], capture_output=True, text=True).stdout
    settings = {
        'studio': {'name': 'Test Studio', 'phone': '+91 98000 00000', 'address': '1 Test Road', 'currency': '₹'},
        'billing': {'prefix': 'RP', 'tax_rate': 18, 'tax_inclusive': True, 'tax_label': 'GST', 'upi_id': 'teststudio@upi', 'upi_name': 'Test Studio'},
        'stations': [{'id': 1, 'name': 'Studio 1', 'hot_folder': hot}],
        'editing': {'ai': True, 'approve_before_print': True, 'timeout': 20},
        'printing': ({'mode': 'spooler', 'printer': 'Microsoft Print to PDF', 'print_to_file_dir': pdf_dir} if use_pdf else {'mode': 'folder'}),
        'email': {'enabled': True, 'host': '127.0.0.1', 'port': smtp_port, 'security': 'none', 'user': '', 'from_email': 'studio@test.local', 'from_name': 'Test Studio'},
        'whatsapp': {'mode': 'cloud', 'dry_run': False, 'api_base': f'http://127.0.0.1:{wa_port}/v23.0', 'phone_number_id': '123', 'template': 'photos_ready'},
    }
    with open(os.path.join(home, 'settings.json'), 'w', encoding='utf-8') as f:
        json.dump(settings, f, indent=2)
    with open(os.path.join(home, 'secrets.json'), 'w', encoding='utf-8') as f:
        json.dump({'whatsapp_token': 'TEST-TOKEN'}, f)
    env = dict(os.environ, REDPHOTO_HOME=home, REDPHOTO_FAKE_CLAUDE=os.path.join(ROOT, 'tools', 'fake_claude.py'),
               REDPHOTO_PIN='2468', REDPHOTO_TEST='1', PYTHONIOENCODING='utf-8')
    app = App(home, port, env)
    print(f'test data folder: {home}\nprinting: {"Microsoft Print to PDF (real spooler)" if use_pdf else "saved files"}\n')
    try:
        check('server starts', app.start())
        check('staff API refuses without PIN', app.get('/api/desk').status_code == 401)
        check('wrong PIN refused', app.post('/api/login', {'pin': '0000'}).status_code == 400)
        check('staff PIN signs in', app.post('/api/login', {'pin': '2468'}).ok)
        KEY['k'] = app.j('/api/me')['stations'][0]['screen'].split('k=')[1]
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
            outs = list(ex.map(lambda _: app.post('/api/screen/order', {'s': 1, 'k': KEY['k'], 'package_id': 'classic'}), range(3)))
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
        app.j(f'/api/orders/{oid}/pay', {'method': 'upi'})

        # 7 agent edits
        o = app.wait(oid, ('review',), 120)
        check('7 agent edited every photo', o['status'] == 'review' and len(o['edits']) == 3, o['status'])
        check('7 edits came from the agent', all(e['source'] == 'claude' for e in o['edits']))
        check('7 agent warnings reach the staff', any('eyes_closed' in e['flags'] for e in o['edits']))
        v0 = [e for e in o['edits'] if e['photo_id'] == ids[0]][0]['preview']
        app.j(f'/api/orders/{oid}/photo', {'photo_id': ids[0], 'action': 'brighter'})
        o = app.order(oid)
        v1 = [e for e in o['edits'] if e['photo_id'] == ids[0]][0]
        check('7 staff can nudge one photo', v1['preview'] != v0 and v1['recipe']['exposure'] > 0, v1['source'])
        check('7 edited photo is served', app.get(v1['preview']).headers.get('Content-Type') == 'image/jpeg')
        pv = app.post(f'/api/orders/{oid}/preview', {'photo_id': ids[1], 'recipe': {'blemish': 0.8, 'under_eye': 0.3, 'teeth': 0.4}})
        check('7 retouch panel shows a live preview', pv.ok and pv.content[:2] == bytes([0xff, 0xd8]), pv.status_code)
        app.j(f'/api/orders/{oid}/photo', {'photo_id': ids[1], 'action': 'set', 'recipe': {'blemish': 0.8, 'redness': 0.3, 'under_eye': 0.3,
                                                                                         'spots': [[0.5, 0.3, 0.01], [0.45, 0.35, 0.008]]}})
        o = app.order(oid)
        e2 = [e for e in o['edits'] if e['photo_id'] == ids[1]][0]
        check('7 retouch is saved with the spot brush', e2['recipe'].get('blemish') == 0.8 and len(e2['recipe'].get('spots', [])) == 2 and 'staff' in e2['source'],
              e2['source'])

        # 8 print, 9 send
        app.j(f'/api/orders/{oid}/approve', {})
        o = app.wait(oid, ('ready',), 240)
        check('8 printed with the bill number', o['status'] == 'ready' and len([p for p in o['prints'] if p['status'] == 'sent']) == 3
              and all(p['file'].startswith(bill) for p in o['prints']), o['status'] + ' ' + str(o.get('error')))
        if use_pdf:
            pdfs = [f for f in os.listdir(pdf_dir) if f.startswith(bill)] if os.path.isdir(pdf_dir) else []
            check('8 the Windows spooler printed 3 pages', len(pdfs) == 3, pdfs)
        check('9 email sent with photos and bill', len(MAILS) == 1 and _attachments(MAILS[0]) == (3, 1), _attachments(MAILS[0]) if MAILS else 'no mail')
        media = [w for w in WA if w['path'].endswith('/media')]
        msgs = [w for w in WA if w['path'].endswith('/messages')]
        check('9 WhatsApp: 3 photos uploaded, 3 template messages', len(media) == 3 and len(msgs) == 3)
        check('9 WhatsApp to the right number with the token', msgs and all(m['json']['to'] == '919876543210' and m['auth'] == 'Bearer TEST-TOKEN' for m in msgs))
        check('9 WhatsApp template carries the photo and bill', msgs and msgs[0]['json']['template']['components'][0]['parameters'][0]['image']['id'].startswith('media-')
              and bill in json.dumps(msgs[0]['json']))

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
        o2 = app.j('/api/screen/order', {'s': 1, 'k': KEY['k'], 'package_id': 'passport'})['order_id']
        app.j(f'/api/orders/{o2}/bill', {})
        app.j(f'/api/orders/{o2}/pay', {'method': 'cash'})
        app.wait(o2, ('review',), 120)
        app.j(f'/api/orders/{o2}/approve', {})
        o = app.wait(o2, ('ready',), 180)
        sheet = [p for p in o['prints'] if 'passport' in p['file']]
        check('passport sheet printed', o['status'] == 'ready' and sheet and sheet[0]['size'] == '6x4', o['status'])
        if sheet:
            from PIL import Image
            im = Image.open(os.path.join(home, 'sessions', str(s2['id']), 'print', sheet[0]['file']))
            check('passport sheet is 6x4 at 300 dpi', im.size == (1800, 1200), im.size)
        pe = app.order(o2)['edits'][0]['recipe']
        check('passport photos get the eyes levelled by default', pe.get('straighten') == 1.0)

        # Claude out of plan: automatic edit carries on
        with open(os.path.join(home, 'fake-mode.txt'), 'w') as f:
            f.write('limit')
        s3, scr = new_customer(app, 'Meera', '', 'meera@test.local', ['IMG_0005.jpg', 'IMG_0006.jpg'], hot)
        for p in scr['photos']:
            app.j('/api/screen/pick', {'s': 1, 'k': KEY['k'], 'photo_id': p['id'], 'picked': True})
        o3 = app.j('/api/screen/order', {'s': 1, 'k': KEY['k'], 'package_id': 'digital'})['order_id']
        app.j(f'/api/orders/{o3}/bill', {})
        app.j(f'/api/orders/{o3}/pay', {'method': 'card'})
        o = app.wait(o3, ('review',), 120)
        check('Claude at its limit: automatic edit used', o['status'] == 'review' and all(e['source'] == 'auto' for e in o['edits']))
        check('Claude limit noted, no retries until reset', os.path.exists(os.path.join(home, 'claude-limit.json')))
        os.remove(os.path.join(home, 'fake-mode.txt'))
        os.remove(os.path.join(home, 'claude-limit.json'))
        app.j(f'/api/orders/{o3}/approve', {})
        o = app.wait(o3, ('ready',), 120)
        check('digital only order skips the printer', o['status'] == 'ready' and not o['prints'] and len(MAILS) == 2)

        # void with refund
        s4, scr = new_customer(app, 'Ravi', '9000000001', '', ['IMG_0003.jpg'], hot)
        app.j('/api/screen/pick', {'s': 1, 'k': KEY['k'], 'photo_id': scr['photos'][0]['id'], 'picked': True})
        o4 = app.j('/api/screen/order', {'s': 1, 'k': KEY['k'], 'package_id': 'classic'})['order_id']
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
        multi_person(app, hot, home)
        hc = app.j('/api/health')
        check('health page answers', len(hc['checks']) >= 7, [c['name'] for c in hc['checks'] if not c['ok']])
        pages = ['/', '/desk', '/cashier', '/agent', '/pickup', '/settings', '/report', '/screen?s=1', '/login']
        check('every page loads', all(app.get(p).status_code == 200 for p in pages))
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
    bad = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(bad)} of {len(RESULTS)} checks passed{'' if not bad else ': FAIL'}")
    if not a.keep and not bad:
        shutil.rmtree(home, ignore_errors=True)
    else:
        print('test data kept in', home)
    sys.exit(1 if bad else 0)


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
    pg = ravi.get(app.base + '/settings', allow_redirects=False)
    check('a page outside your role sends you to Today', pg.status_code == 302 and pg.headers.get('Location') == '/')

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
    oid = app.j('/api/screen/order', {'s': 1, 'k': KEY['k'], 'package_id': 'classic'})['order_id']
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
    o = app.wait(oid, ('review',), 120)
    check('the cashier cannot approve edits', j(asha, f'/api/orders/{oid}/approve', {'version': o['version']}).status_code == 403)
    check('the editor approves on their computer', j(meena, f'/api/orders/{oid}/approve', {'version': o['version']}).ok)
    o = app.wait(oid, ('ready',), 120)
    check('who did what is on the order', o['billed_by'].startswith('Asha') and o['paid_by'].startswith('Asha') and o['approved_by'].startswith('Meena'),
          (o['billed_by'], o['paid_by'], o['approved_by']))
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
