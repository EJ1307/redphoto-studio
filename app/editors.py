"""Paramount's own editors, through the studio's shared folders (15 Dec 2026, the owner: "all the laptops are connected
using LAN ... they edit it there and paste it in another drive ... everything should be automated").

The shared folder (Settings, Studio folders; on the main computer, shared on the studio network) holds five folders:

    1 Camera     the camera (or a pen drive) puts new photos here; they show on the customer's screen at once
    2 To edit    every paid order's chosen photos, one folder per bill ("15464 Shalakha"), with ORDER.txt
    3 Edited     the editor saves the finished photo here, in the same bill's folder (any name; the same file name
                 as the camera's is best). The app sees it, shows it to the customer beside the original, and the
                 customer presses Proceed
    4 Print      the print files of every order, one folder per bill, for the person at the printer
    5 Bank       every customer: their details and their finished photos, one folder per customer

Nothing here edits a photo. A file is taken only once it has stopped growing (the editor's save is finished).
"""
import os
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

from .common import HOME, bump, event, jl, log, now_s, q, q1, session_dir, settings, x

NAMES = {'camera': '1 Camera', 'edit': '2 To edit', 'edited': '3 Edited', 'print': '4 Print', 'bank': '5 Bank'}
PICS = ('.jpg', '.jpeg', '.png', '.tif', '.tiff', '.webp', '.heic', '.bmp')
_lock = threading.Lock()
_seen = {}                       # path: (size, mtime) at the last look, so a file still being saved is left alone


def default_root():
    from .common import default_shared_root
    return default_shared_root()


def root():
    return os.path.normpath((settings().get('folders') or {}).get('root') or default_root())


def folder(kind, *parts):
    return os.path.join(root(), NAMES[kind], *parts)


README = """Paramount Studios: the studio's shared folders.

1 Camera    New photos from the camera or a pen drive go here. They show on the customer's screen at once.
2 To edit   The photos each customer chose and paid for, one folder per bill. Open, edit, then save into 3 Edited.
3 Edited    Save the finished photo here, in a folder with the same name as in 2 To edit.
            Keep the camera's file name if you can. The customer sees it beside the original at once.
4 Print     The print files of every order, one folder per bill.
5 Bank      Every customer's details and finished photos.

Do not rename or move the bill folders while an order is open.
"""


def ensure():
    """The five folders (and a short note) in the shared folder. Returns the root, or raises with the reason."""
    r = root()
    for n in NAMES.values():
        os.makedirs(os.path.join(r, n), exist_ok=True)
    note = os.path.join(r, 'READ ME.txt')
    if not os.path.exists(note):
        with open(note, 'w', encoding='utf-8') as f:
            f.write(README)
    return r


def _safe(text, n=60):
    t = re.sub(r'[<>:"/\\|?*\x00-\x1f]', ' ', str(text or '')).strip().rstrip('.')
    return re.sub(r'\s+', ' ', t)[:n].strip() or 'Customer'


def bill_folder(o, s=None):
    s = s or q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) or {}
    return _safe(f"{o['bill_no'] or 'Order ' + str(o['id'])} {s.get('name') or ''}", 80)


def _order_note(o, s, photos):
    pkg = jl(o['package'], {})
    lines = [f"Bill:      {o['bill_no'] or o['id']}",
             f"Customer:  {s.get('name') or ''}",
             f"WhatsApp:  {s.get('phone') or ''}",
             f"Package:   {pkg.get('name') or ''}" + (f" ({pkg.get('print_size')})" if pkg.get('print_size') else ''),
             f"Photos:    {len(photos)}",
             f"Paid:      {o['paid_at'] or ''}",
             '', 'Save each finished photo into:', f"  {folder('edited', bill_folder(o, s))}", '',
             'Photos to edit:'] + [f"  {os.path.basename(p['orig'])}" for p in photos]
    return '\n'.join(lines) + '\n'


def hand_over(o):
    """A paid order's chosen photos go to 2 To edit, each waiting for the editor's file. Safe to run again."""
    s = q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) or {}
    ensure()
    name = bill_folder(o, s)
    dest = folder('edit', name)
    os.makedirs(dest, exist_ok=True)
    os.makedirs(folder('edited', name), exist_ok=True)
    photos = []
    for pid in jl(o['photo_ids'], []):
        p = q1('SELECT * FROM photos WHERE id=?', (pid,))
        if not p or not os.path.exists(p['orig'] or ''):
            raise RuntimeError(f'photo {pid} is missing on disk')
        photos.append(p)
        target = os.path.join(dest, os.path.basename(p['orig']))
        if not os.path.exists(target):
            shutil.copyfile(p['orig'], target + '.part')
            os.replace(target + '.part', target)
        if not q1('SELECT id FROM edits WHERE order_id=? AND photo_id=?', (o['id'], pid)):
            x("INSERT INTO edits(order_id, photo_id, recipe, auto, source, flags, note, edited, preview, version, updated_at) "
              "VALUES(?,?,?,?,?,?,?,?,?,0,?)", (o['id'], pid, '{}', '{}', 'editor', '["photoshop"]', 'with the editor', None, None, now_s()))
    with open(os.path.join(dest, 'ORDER.txt'), 'w', encoding='utf-8') as f:
        f.write(_order_note(o, s, photos))
    event('to edit', f'{len(photos)} photo(s) in {NAMES["edit"]}, waiting for the editor', o['id'])   # no names: the tracker sees these
    return dest


def _stem(n):
    s = os.path.splitext(os.path.basename(n))[0].lower()
    s = re.sub(r'(\s*copy(\s*\d+)?|[\s_-]*(edit(ed)?|final|ps|done)\d*|\s*\(\d+\))$', '', s)
    return s.strip()


def _ready_files(path):
    """Picture files in a folder that have stopped growing since the last look."""
    out = []
    try:
        names = os.listdir(path)
    except OSError:
        return out
    for n in sorted(names):
        f = os.path.join(path, n)
        if not n.lower().endswith(PICS) or not os.path.isfile(f):
            continue
        try:
            st = os.stat(f)
        except OSError:
            continue
        sig = (st.st_size, st.st_mtime)
        was = _seen.get(f)
        _seen[f] = sig
        if st.st_size > 0 and was == sig and time.time() - st.st_mtime > 1.0:
            out.append((f, st.st_mtime))
    return out


def before_path(preview):
    """The camera's photo cropped to the edited photo's frame (lineup.py), beside the edited preview."""
    return preview[:-7] + '_bf.jpg' if (preview or '').endswith('_pv.jpg') else ''


def _take(o, p, path, mtime):
    """The editor's file becomes the photo's edit: a JPEG copy for printing and sending, and a preview."""
    from . import imaging, lineup
    im = imaging.load(path)
    edited = session_dir(o['session_id'], 'edited', f"{o['id']}_{p['id']}.jpg")
    imaging.save_jpeg(im, edited, quality=95)
    pv = im.copy()
    pv.thumbnail((lineup.EDGE, lineup.EDGE), Image.LANCZOS)
    preview = session_dir(o['session_id'], 'edited', f"{o['id']}_{p['id']}_pv.jpg")
    imaging.save_jpeg(pv, preview, quality=86)
    if os.path.exists(before_path(preview)):
        os.remove(before_path(preview))                      # a second try by the editor: never the old frame
    x("UPDATE edits SET edited=?, preview=?, source='editor', flags='[]', note=?, auto=?, version=version+1, updated_at=? "
      "WHERE order_id=? AND photo_id=?", (edited, preview, 'edited by the studio', _dumps({'editor_file': path, 'editor_mtime': mtime}),
                                          now_s(), o['id'], p['id']))
    return p['orig'], preview, before_path(preview)


_pool = ThreadPoolExecutor(3, thread_name_prefix='lineup')
_lining = {}             # order id: the before pictures still being cropped to the editor's frame


def _line_up(oid, job):
    """The camera's photo in the edited photo's frame, beside the scan: the edits keep coming in, and only the step
    where the customer compares waits for it."""
    from . import lineup

    def work():
        if lineup.make(*job):
            bump()
    _lining[oid] = [f for f in _lining.get(oid, []) if not f.done()] + [_pool.submit(work)]


def _dumps(v):
    import json
    return json.dumps(v, ensure_ascii=False)


def scan():
    """Every few seconds: the editors' finished files for the orders waiting on them. A file saved again later (a
    second try by the editor) replaces the first while the customer has not pressed Proceed yet."""
    if not _lock.acquire(blocking=False):
        return 0
    try:
        took = 0
        for o in q("SELECT * FROM orders WHERE status IN ('editing','review') ORDER BY id"):
            rows = {e['photo_id']: e for e in q('SELECT * FROM edits WHERE order_id=?', (o['id'],))}
            if not rows or all(e['source'] != 'editor' for e in rows.values()):
                continue
            files = _ready_files(folder('edited', bill_folder(o)))
            if not files:
                continue
            photos = [q1('SELECT * FROM photos WHERE id=?', (pid,)) for pid in jl(o['photo_ids'], [])]
            photos = [p for p in photos if p]
            by_stem = {}
            for f, mt in files:
                by_stem.setdefault(_stem(f), (f, mt))
            used, match = set(), {}
            for p in photos:
                hit = by_stem.get(_stem(p['orig'])) or by_stem.get(_stem(p['name'] or ''))
                if hit:
                    match[p['id']] = hit
                    used.add(hit[0])
            rest_p = [p for p in photos if p['id'] not in match]
            rest_f = [(f, mt) for f, mt in files if f not in used]
            if rest_p and rest_f and len(rest_f) >= len(rest_p) and not match:
                for p, hit in zip(rest_p, rest_f):          # other names: taken in order (one photo, one file)
                    match[p['id']] = hit
            elif len(rest_p) == 1 and len(rest_f) == 1:
                match[rest_p[0]['id']] = rest_f[0]
            for p in photos:
                hit = match.get(p['id'])
                if not hit:
                    continue
                e = rows.get(p['id']) or {}
                was = jl(e.get('auto'), {}) or {}
                if e.get('edited') and was.get('editor_file') == hit[0] and float(was.get('editor_mtime') or 0) >= hit[1]:
                    continue
                if o['status'] == 'review' and e.get('edited') and was.get('editor_file') and float(was.get('editor_mtime') or 0) >= hit[1]:
                    continue
                try:
                    _line_up(o['id'], _take(o, p, hit[0], hit[1]))
                    took += 1
                except Exception as ex:
                    why = str(ex).replace(hit[0], 'the file').replace(os.path.dirname(hit[0]), 'the folder')[:200]
                    log.error('editors: an edited file of bill %s could not be read: %s', o['bill_no'] or o['id'], why)
                    event('to edit', f'an edited file could not be read ({why}): save it again as JPEG', o['id'])
            left = q("SELECT id FROM edits WHERE order_id=? AND (edited IS NULL OR edited='')", (o['id'],))
            if o['status'] == 'editing' and not left and not any(not f.done() for f in _lining.get(o['id'], [])):
                _lining.pop(o['id'], None)
                from .jobs import set_order
                set_order(o['id'], status='review', error=None)
                event('edited', f'all {len(rows)} photo(s) edited: the customer can compare and press Proceed', o['id'])
        return took
    finally:
        _lock.release()


def bank_save(o, files=None):
    """The customer's details and finished photos in 5 Bank, one folder per customer (WhatsApp number and name),
    a folder per visit inside. Updated every time an order is sent."""
    s = q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) or {}
    ensure()
    who = _safe(f"{re.sub(r'[^0-9]', '', s.get('phone') or '') or 'no number'} {s.get('name') or ''}", 80)
    base = folder('bank', who)
    visit = os.path.join(base, _safe(f"{(o['paid_at'] or now_s())[:10]} {o['bill_no'] or o['id']}", 60))
    os.makedirs(visit, exist_ok=True)
    n = 0
    for e in q('SELECT * FROM edits WHERE order_id=? ORDER BY photo_id', (o['id'],)):
        if e['edited'] and os.path.exists(e['edited']):
            p = q1('SELECT * FROM photos WHERE id=?', (e['photo_id'],)) or {}
            name = os.path.splitext(os.path.basename(p.get('orig') or f"photo {e['photo_id']}"))[0] + '.jpg'
            shutil.copyfile(e['edited'], os.path.join(visit, name))
            n += 1
    pkg = jl(o['package'], {})
    card = os.path.join(base, 'customer.txt')
    head = (f"Name:      {s.get('name') or ''}\nWhatsApp:  {s.get('phone') or ''}\nEmail:     {s.get('email') or ''}\n"
            f"ID:        {s.get('id_no') or ''}\n\nVisits:\n")
    visits = []
    if os.path.exists(card):
        try:
            old = open(card, encoding='utf-8').read()
            visits = [ln for ln in old.split('Visits:\n', 1)[-1].splitlines() if ln.strip()]
        except Exception:
            visits = []
    line = f"  {(o['paid_at'] or now_s())[:16]}  bill {o['bill_no'] or o['id']}  {pkg.get('name') or ''}  {n} photo(s)"
    if not any(f"bill {o['bill_no'] or o['id']} " in v for v in visits):
        visits.append(line)
    with open(card, 'w', encoding='utf-8') as f:
        f.write(head + '\n'.join(visits) + '\n')
    event('bank', f'{n} photo(s) and the customer\'s details saved in {NAMES["bank"]}', o['id'])
    return visit


def print_copy(o, paths):
    """The order's print files into 4 Print, for the person at the printer."""
    try:
        d = folder('print', bill_folder(o))
        os.makedirs(d, exist_ok=True)
        for p in paths:
            if p and os.path.exists(p):
                shutil.copyfile(p, os.path.join(d, os.path.basename(p)))
    except Exception as e:
        log.error('editors: print folder: %s', e)


def start(stop, every=None):
    every = float(every or os.environ.get('REDPHOTO_EDITORS_SCAN_S') or 2.5)

    def loop():
        while not stop.is_set():
            try:
                scan()
            except Exception:
                log.exception('editors: the look for edited files failed')
            stop.wait(every)
    threading.Thread(target=loop, name='editors', daemon=True).start()
