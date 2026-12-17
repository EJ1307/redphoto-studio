"""Checks of the Image Bank plugin (plugins/imagebank, 18 Dec 2026), without the studio's server and never their Image
Bank: run by tools/selftest.py, or by hand
    python tools/paramount_lab/imagebank_check.py
It makes its own throwaway data folder, starts the stand-in of their Image Bank (standin_imagebank.py) on this computer
only, and prints one JSON line of results."""
import json
import os
import socket
import sys
import tempfile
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


def order(phone, name='Test', status='printing', email=''):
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
    pic(ed, (40 + n[0] * 7, 160, 200))
    x("INSERT INTO edits(order_id, photo_id, recipe, auto, source, flags, edited, preview, version, updated_at, photo_no) VALUES(?,?,'{}','{}','editor','[]',?,?,1,?,?)",
      (oid, pid, ed, ed, common.now_s(), f'MG1226{800 + n[0]}'))
    return oid, pid, ed


def run(times=6):
    for _ in range(times):
        imagebank.sweep()
        while imagebank.send_one():
            pass
        time.sleep(0.3)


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
except Exception as e:
    import traceback
    out['crash'] = traceback.format_exc()[-600:]
finally:
    try:
        srv.shutdown()
    except Exception:
        pass
print(json.dumps(out, default=str))
