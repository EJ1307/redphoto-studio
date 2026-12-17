"""Checks of the Image Bank plugin (plugins/imagebank, 18 Dec 2026), without the studio's server and never their Image
Bank: run by tools/selftest.py, or by hand
    python tools/paramount_lab/imagebank_check.py
It makes its own throwaway data folder, starts the stand-in of their Image Bank (standin_imagebank.py) on this computer
only, and prints one JSON line of results."""
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time

TMP = tempfile.mkdtemp(prefix='paramount-imagebank-')
os.environ['REDPHOTO_HOME'] = os.path.join(TMP, 'data')
os.environ.setdefault('REDPHOTO_NO_TRACK', '1')
os.environ['REDPHOTO_IMAGEBANK_LOCAL_ONLY'] = '1'           # never anything but this computer
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.makedirs(os.environ['REDPHOTO_HOME'], exist_ok=True)

from PIL import Image  # noqa: E402
import standin_imagebank as standin  # noqa: E402
from app import common  # noqa: E402
from plugins import imagebank  # noqa: E402  (the Image Bank plugin)
from app.common import q, q1, x  # noqa: E402

common.conn()
imagebank.EVERY = 1                                         # the minute between tries, shortened for the test


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


PORT = free_port()
srv = standin.serve(PORT)
out = {}
n = [0]


def pic(path, colour):
    Image.new('RGB', (600, 900), colour).save(path, quality=90)


def order(phone, name='Test', status='printing', email='', src=None):
    """A customer with one accepted edit (status printing: it went to print), the way the app keeps it."""
    n[0] += 1
    sid = x("INSERT INTO sessions(station, name, phone, email, dob, status, created_at) VALUES(1,?,?,?,'1990-01-31','closed',?)",
            (name, phone, email, common.now_s()))
    cam = os.path.join(TMP, f'cam{n[0]}.jpg')
    pic(cam, (120, 120, 120))
    pid = x("INSERT INTO photos(session_id, station, name, src, orig, imported_at, fp) VALUES(?,1,?,?,?,?,?)", (sid, f'cam{n[0]}.jpg', cam, cam, common.now_s(), f'fp{n[0]}'))
    oid = x("INSERT INTO orders(session_id, station, package, photo_ids, status, total, paid_at, bill_no) VALUES(?,1,?,?,?,0,?,?)",
            (sid, json.dumps({'kind': 'print', 'print_size': '6x4'}), json.dumps([pid]), status, common.now_s(), f'T{n[0]}'))
    ed = os.path.join(TMP, f'edit{n[0]}.jpg')
    if src:
        shutil.copyfile(src, ed)                            # the very same picture as another order
    else:
        pic(ed, ((40 + n[0] * 7) % 256, (160 + n[0] * 3) % 256, 200))
    x("INSERT INTO edits(order_id, photo_id, recipe, auto, source, flags, edited, preview, version, updated_at, photo_no) VALUES(?,?,'{}','{}','editor','[]',?,?,1,?,?)",
      (oid, pid, ed, ed, common.now_s(), f'MG1226{800 + n[0]}'))
    return oid, pid, ed


def run(times=6):
    for _ in range(times):
        imagebank.sweep()
        while imagebank.send_one():
            pass
        time.sleep(0.3)


failed = []


def want(key, got, expected):
    """One check of the review fixes (18 Dec 2026): the result goes in the JSON line, a mismatch into 'failed'."""
    out[key] = got
    if got != expected:
        failed.append(key)


def last_row(oid):
    return q1('SELECT * FROM imagebank WHERE order_id=? ORDER BY id DESC', (oid,))


def bank():
    with standin.LOCK:
        return json.loads(json.dumps(standin.DB, default=str))


try:
    v = imagebank.view()
    out['defaults'] = [v['on'], v['practice'], v['address']]
    try:
        imagebank.Client('http://192.168.10.25:8000')
        out['guard'] = False
    except imagebank.ImageBankError:
        out['guard'] = True
    out['phones'] = [imagebank.phone_key(p) for p in ('+91 98765 43210', '9876543210', '09876543210', '919876543210', '+971 501234567', '12')]

    old = order('+91 9000000099', 'Before')                 # accepted before the switch: never sent
    imagebank.set_opts({'address': f'http://127.0.0.1:{PORT}'})
    imagebank.set_opts({'on': True})                         # practice run still on
    a1 = order('+91 9000000001', 'Asha', email='asha@test.local')
    run(3)
    db = bank()
    out['practice_sent'] = len(db['users']) + len(db['images'])
    out['practice_rows'] = [r['status'] for r in q('SELECT status FROM imagebank ORDER BY id')]
    out['practice_text'] = imagebank.order_status(q1('SELECT * FROM orders WHERE id=?', (a1[0],)))

    imagebank.set_opts({'practice': False})
    run(3)
    out['after_practice_sent'] = len(bank()['images'])         # the practised photo is not sent later

    a2 = order('+91 90000 00001', 'Asha', email='asha@test.local')   # a new order of the same customer
    run()
    db = bank()
    out['new_customer'] = [len(db['users']), sorted(str(u['phone']) for u in db['users'].values())]
    row = q1('SELECT * FROM imagebank WHERE order_id=?', (a2[0],))
    out['row'] = {k: row[k] for k in ('status', 'ib_user', 'ib_photo', 'profile', 'name')}
    u = db['users'].get(str(row['ib_user'])) or db['users'].get(row['ib_user'])
    out['profile_is_photo'] = bool(u) and u['profile_pic_v2'] == row['ib_photo']
    out['sent_name'] = db['images'][str(row['ib_photo'])]['name'] if str(row['ib_photo']) in db['images'] else None
    out['sent_text'] = imagebank.order_status(q1('SELECT * FROM orders WHERE id=?', (a2[0],)))

    # an existing customer of the Image Bank is found by phone, never made again
    c = imagebank.Client(f'http://127.0.0.1:{PORT}')
    known, _ = c.create('Ravi Old', '9000000002', '', '')
    b1 = order('+91 9000000002', 'Ravi')
    run()
    out['found_existing'] = [q1('SELECT ib_user FROM imagebank WHERE order_id=?', (b1[0],))['ib_user'] == known, len(bank()['users'])]

    # the editor saves a corrected version: it goes too and becomes the profile photo
    pic(a2[2], (250, 20, 20))
    x("UPDATE edits SET version=version+1, updated_at=? WHERE order_id=?", (common.now_s(), a2[0]))
    run()
    rows = q('SELECT * FROM imagebank WHERE order_id=? ORDER BY id', (a2[0],))
    db = bank()
    u = db['users'][str(rows[-1]['ib_user'])]
    out['resave'] = [[r['status'] for r in rows], rows[-1]['ib_photo'] != rows[0]['ib_photo'], u['profile_pic_v2'] == rows[-1]['ib_photo']]

    # a restart: nothing is sent twice
    before = (len(bank()['images']), len(q('SELECT id FROM imagebank')))
    imagebank._ready = False
    run(3)
    after = (len(bank()['images']), len(q('SELECT id FROM imagebank')))
    out['restart_same'] = before == after

    # the Image Bank off, then on again
    srv.shutdown()
    srv.server_close()
    d1 = order('+91 9000000003', 'Devi')
    run(2)
    r = q1('SELECT * FROM imagebank WHERE order_id=?', (d1[0],))
    out['down'] = [r['status'], r['detail'], imagebank.order_status(q1('SELECT * FROM orders WHERE id=?', (d1[0],)))]
    srv = standin.serve(PORT)
    time.sleep(1.2)
    run(4)
    r = q1('SELECT * FROM imagebank WHERE order_id=?', (d1[0],))
    out['up'] = [r['status'], r['profile']]

    # a phone from another country is matched on all its digits
    f1 = order('+971 501234567', 'Farah')
    run()
    out['foreign'] = sorted(str(u['phone']) for u in bank()['users'].values() if u['f_name'] == 'Farah')

    # switched off: nothing is sent
    imagebank.set_opts({'on': False})
    e1 = order('+91 9000000004', 'Esha')
    n_img = len(bank()['images'])
    run(2)
    out['off'] = [len(bank()['images']) == n_img, q1('SELECT id FROM imagebank WHERE order_id=?', (e1[0],)) is None,
                  imagebank.order_status(q1('SELECT * FROM orders WHERE id=?', (e1[0],)))]
    out['before'] = (q1('SELECT status FROM imagebank WHERE order_id=?', (old[0],)) or {}).get('status')
    out['last'] = [r['text'] for r in imagebank.view()['last']][:3]
    out['check'] = imagebank.check()

    # ---------------- the review fixes, 18 Dec 2026 (F1 to F7 and the per customer fingerprint)
    base = f'http://127.0.0.1:{PORT}'

    # F4: Send off, then on again: what was accepted meanwhile goes; only the very first switch on marked 'before'
    first = imagebank.opts()['first_on']
    imagebank.set_opts({'on': True})
    run()
    want('f4_on_again', [(last_row(e1[0]) or {}).get('status'), bool(first) and imagebank.opts()['first_on'] == first,
                         q1("SELECT COUNT(*) n FROM imagebank WHERE status='before'")['n']], ['sent', True, 1])

    # F4: practice rows are never sent by themselves; "Send these for real" queues them (refused while practising)
    pc = imagebank.view()['practice_count']
    imagebank.set_opts({'practice': True})
    try:
        imagebank.send_practice()
        refused = False
    except ValueError:
        refused = True
    imagebank.set_opts({'practice': False})
    run(2)
    n_img = len(bank()['images'])
    still = (last_row(a1[0]) or {}).get('status')
    res = imagebank.send_practice()
    run()
    want('f4_practice', [pc, refused, still, res['queued'], (last_row(a1[0]) or {}).get('status'), len(bank()['images']) - n_img,
                         imagebank.view()['practice_count']], [1, True, 'practice', 1, 'sent', 1, 0])

    # F5: only real true or false, and only http(s)://host[:port]
    imagebank.set_opts({'on': 'false'})                # the word false turns it off (it used to turn it on)
    off_by_word = imagebank.opts()['on']
    imagebank.set_opts({'on': True})
    let_in = []
    for body in ({'on': 'yes'}, {'on': 1}, {'on': None}, {'practice': 0}, {'practice': 'off'},
                 {'address': 'http://127.0.0.1:8000/x'}, {'address': 'http://a@127.0.0.1'}, {'address': 'http://127.0.0.1:8000?x=1'},
                 {'address': 'http://127.0.0.1#x'}, {'address': 'ftp://127.0.0.1'}, {'address': 'http://127.0.0.1:99999'},
                 {'address': 'http://127.0.0.1:80\\@evil'}, {'address': 'http://127.0.0.1/../x'}, {'address': ['x']}, ['on'], None):
        try:
            imagebank.set_opts(body)
            let_in.append(body)
        except ValueError:
            pass
    o = imagebank.opts()
    imagebank.set_opts({'on': 'true', 'practice': 'false'})
    want('f5', [off_by_word, let_in, o['on'], o['practice'], o['address'] == base, imagebank.opts()['on'], imagebank.address_ok('http://192.168.10.25:8000'),
                imagebank.address_ok('https://imagebank.local'), imagebank.address_ok('http://[::1]:8000')],
         [False, [], True, False, True, True, True, True, True])

    # F3: country codes without a space; Indian numbers exactly as before
    want('f3_phones', [imagebank.phone_key(p) for p in ('+971501234567', '+9779812345678', '+91-98765-43210', '+919876543210', '98765 43210',
                                                         '9876543210', '+91 98765 43210', '+15551234567', '+44 7911 123456', '+8801712345678',
                                                         '+9198765 43210', '0091 98765 43210', '+971-50-123-4567')],
         ['971501234567', '9779812345678', '9876543210', '9876543210', '9876543210', '9876543210', '9876543210', '15551234567',
          '447911123456', '8801712345678', '9876543210', '9876543210', '971501234567'])
    f2 = order('+971501234567', 'Farah Khan')           # Farah again, typed without a space: the same record, all its digits in the name
    run()
    r = last_row(f2[0]) or {}
    farah = {k for k, u in bank()['users'].items() if u['f_name'] == 'Farah'}
    want('f3_foreign', [r.get('status'), str(r.get('ib_user')) in farah, len(farah), (r.get('name') or '').endswith('  31011990  971501234567.jpg'), r.get('profile')],
         ['sent', True, 1, True, 1])

    # F2: one phone, two people: the photo goes to the record's page, the profile photo only when the name fits
    c = imagebank.Client(base)
    anna, _ = c.create('Anna Joseph', '9000000010', '', '')
    g1 = order('+91 9000000010', 'Anna')
    run()
    g2 = order('+91 9000000010', 'Riya')
    run()
    r1, r2 = last_row(g1[0]) or {}, last_row(g2[0]) or {}
    u = bank()['users'][str(anna)]
    want('f2', [r1.get('ib_user') == anna, r1.get('profile'), r2.get('status'), r2.get('ib_user') == anna, r2.get('profile'),
                bool(r2.get('ib_photo')) and r2.get('ib_photo') != r1.get('ib_photo'), u['profile_pic_v2'] == r1.get('ib_photo'),
                "photo added to Anna Joseph's page, profile photo left as it was: different name" in (r2.get('detail') or ''),
                'different name' in imagebank.order_status(q1('SELECT * FROM orders WHERE id=?', (g2[0],)))],
         [True, 1, 'sent', True, 0, True, True, True, True])
    want('f2_names', [imagebank.same_person(a, b) for a, b in (('Anna', 'Anna Joseph'), ('ANNA J.', 'anna joseph'), ('Joseph Anna', 'Anna Joseph'),
                                                               ('Mrs Anna', 'Anna Joseph'), ('Mohammed Ali', 'Muhammed Ali'), ('', 'Anna'),
                                                               ('Riya', 'Anna Joseph'), ('Joseph', 'Riya Joseph'), ('Riya Joseph', 'Anna Joseph'))],
         [True, True, True, True, True, True, False, False, False])

    # F1: a 200 page that adds nothing ("File too large") is not "already there": it waits, and goes once the page is fine
    standin.TROUBLE['addimage'] = 'too_big'
    h1 = order('+91 9000000020', 'Hari')
    run(2)
    r = last_row(h1[0]) or {}
    want('f1_error_page', [r.get('status'), 'File too large' in (r.get('detail') or ''), sum('9000000020' in i['name'] for i in bank()['images'].values())],
         ['waiting', True, 0])
    standin.TROUBLE['addimage'] = None
    time.sleep(1.2)
    run(4)
    want('f1_error_page_after', (last_row(h1[0]) or {}).get('status'), 'sent')

    # F1: a sign in page (a new customer, and a known one) is "waiting", with a plain reason in Settings
    standin.TROUBLE['login'] = True
    l1 = order('+91 9000000021', 'Lata')
    l2 = order('+91 9000000020', 'Hari')
    n_img = len(bank()['images'])
    run(2)
    v = imagebank.view()
    ra, rb = last_row(l1[0]) or {}, last_row(l2[0]) or {}
    want('f1_sign_in', [ra.get('status'), rb.get('status'), 'sign in page' in (ra.get('detail') or ''), 'sign in page' in (v['pause'] or ''),
                        len(bank()['images']) == n_img, 'sign in page' in imagebank.order_status(q1('SELECT * FROM orders WHERE id=?', (l1[0],)))],
         ['waiting', 'waiting', True, True, True, True])
    standin.TROUBLE['login'] = False
    time.sleep(1.2)
    run(4)
    want('f1_sign_in_after', [(last_row(l1[0]) or {}).get('status'), (last_row(l2[0]) or {}).get('status')], ['sent', 'sent'])

    # F6: nothing while another computer runs the main app
    from app import guard
    guard._state['other'] = {'pc': 'OTHER-PC', 'address': ''}
    k1 = order('+91 9000000030', 'Kiran')
    n_img = len(bank()['images'])
    run(2)
    imagebank.work_once()
    want('f6_elsewhere', [last_row(k1[0]) is None, len(bank()['images']) == n_img, 'OTHER-PC' in imagebank.view()['elsewhere']], [True, True, True])
    guard._state['other'] = None
    run()
    want('f6_back', (last_row(k1[0]) or {}).get('status'), 'sent')

    # F6: four threads on one waiting photo: it goes once
    k2 = order('+91 9000000031', 'Kumar')
    imagebank.sweep()
    rid = last_row(k2[0])['id']
    calls = []
    plain_add = imagebank.Client.add_photo

    def counted(self, *a, **k):
        calls.append(1)
        time.sleep(0.3)
        return plain_add(self, *a, **k)
    imagebank.Client.add_photo = counted
    ts = [threading.Thread(target=imagebank.send_one) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    imagebank.Client.add_photo = plain_add
    want('f6_claim', [len(calls), (last_row(k2[0]) or {}).get('status'), imagebank._claim(rid)], [1, 'sent', False])

    # F6: a row left 'sending' for over 10 minutes goes back to waiting; a fresh one is left alone
    k3, k4 = order('+91 9000000032', 'Kala'), order('+91 9000000033', 'Kavi')
    imagebank.sweep()
    x("UPDATE imagebank SET status='sending', claimed=? WHERE order_id=?", (time.time() - 700, k3[0]))
    x("UPDATE imagebank SET status='sending', claimed=? WHERE order_id=?", (time.time(), k4[0]))
    imagebank._unstick()
    stuck = [(last_row(k3[0]) or {}).get('status'), (last_row(k4[0]) or {}).get('status')]
    run()
    want('f6_stuck', stuck + [(last_row(k3[0]) or {}).get('status')], ['waiting', 'sending', 'sent'])
    x("UPDATE imagebank SET status='waiting' WHERE order_id=?", (k4[0],))
    run()

    # F7: a missing file is written down once and does not block newer edits (more than the 50 looked at each time)
    gone = []
    for i in range(52):
        mo = order(f'+91 90000041{i:02d}', 'Mini')
        os.remove(mo[2])
        gone.append(mo[0])
    m2 = order('+91 9000000042', 'Manu')
    run()
    run(2)
    rows = q(f"SELECT status, detail FROM imagebank WHERE order_id IN ({','.join('?' * len(gone))})", gone)
    want('f7', [len(rows), {r['status'] for r in rows}, {r['detail'] for r in rows}, (last_row(m2[0]) or {}).get('status'),
                imagebank.order_status(q1('SELECT * FROM orders WHERE id=?', (gone[0],)))],
         [52, {'skipped'}, {'the edited photo file is missing'}, 'sent', 'Not sent: the edited photo file is missing'])
    out['f7'] = [out['f7'][0], sorted(out['f7'][1]), sorted(out['f7'][2])] + out['f7'][3:]

    # the same picture: skipped for the same customer, still sent for another one
    same = os.path.join(TMP, 'same.jpg')
    pic(same, (10, 20, 30))
    p1 = order('+91 9000000050', 'Pooja', src=same)
    run()
    p2 = order('+91 9000000050', 'Pooja', src=same)
    p3 = order('+91 9000000051', 'Paul', src=same)
    run()
    want('same_picture', [(last_row(p) or {}).get('status') for p in (p1[0], p2[0], p3[0])], ['sent', 'same', 'sent'])
    out['failed'] = failed
except Exception as e:
    import traceback
    out['crash'] = traceback.format_exc()[-600:]
finally:
    try:
        srv.shutdown()
    except Exception:
        pass
print(json.dumps(out, default=str))
sys.exit(1 if out.get('crash') or out.get('failed') else 0)
