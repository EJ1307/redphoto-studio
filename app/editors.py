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

The studio's own folders can have any names, anywhere (16 Dec 2026, the owner: "the names of the folders is totally
different ... I will tell you which folder is which"): Settings, Studio folders points each job at a folder (choose()),
used from that moment, open orders included. The names above are only for jobs nobody has pointed anywhere.

Nothing here edits a photo. A file is taken only once it has stopped growing (the editor's save is finished).
"""
import os
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

from .common import HOME, SETTINGS_FILE, bump, event, jl, jload, log, now_s, q, q1, save_settings, session_dir, settings, x

NAMES = {'camera': '1 Camera', 'edit': '2 To edit', 'edited': '3 Edited', 'print': '4 Print', 'bank': '5 Bank'}
PICS = ('.jpg', '.jpeg', '.png', '.tif', '.tiff', '.webp', '.heic', '.bmp')
_lock = threading.Lock()
_seen = {}                       # path: (size, mtime) at the last look, so a file still being saved is left alone


def default_root():
    from .common import default_shared_root
    return default_shared_root()


def root():
    return os.path.normpath((settings().get('folders') or {}).get('root') or default_root())


def place(kind):
    """The folder of one job: the one chosen in Settings, or the usual name in the shared folder."""
    st = settings()
    if kind == 'camera':
        return os.path.normpath(st['stations'][0].get('hot_folder') or os.path.join(root(), NAMES[kind]))
    own = str((st.get('folders') or {}).get(kind) or '').strip()
    return os.path.normpath(own) if own else os.path.join(root(), NAMES[kind])


def label(kind):
    """What the staff call it: the folder's own name on the drive."""
    p = place(kind)
    return os.path.basename(p) or p


def folder(kind, *parts):
    return os.path.join(place(kind), *parts)


_ids = {}                        # path: the folder's own identity on its drive, the same however it is reached


def _key(p):
    """What folder this really is: C:\\Photos on the main computer and \\\\PC\\Photos over the network are one folder."""
    n = os.path.normcase(os.path.abspath(p))
    if n not in _ids:
        try:
            s = os.stat(n)
            if not s.st_ino:
                return n
            _ids[n] = (s.st_dev, s.st_ino)
        except OSError:
            return n                                     # not there now: asked again next time
        if len(_ids) > 50000:
            _ids.clear()
            return (s.st_dev, s.st_ino)
    return _ids[n]


def same_folder():
    """The editors save over the photos where they opened them (one folder for both jobs)."""
    return _key(place('edit')) == _key(place('edited'))


def not_for(kind):
    """The folders of the other jobs, and those that had a job before: a look through this one leaves them out, or a
    finished photo would come in as a new camera photo. A chosen folder is never left out of its own look."""
    past = (settings().get('folders') or {}).get('past') or []
    return {_key(p) for p in [place(o) for o in NAMES if o != kind] + past} - {_key(place(kind))}


WHAT = {'camera': 'New photos from the camera', 'edit': 'Photos to edit', 'edited': 'Finished photos', 'print': 'Photos to print', 'bank': 'Photo bank'}


def choose(kind, path):
    """Points one job at a folder that is already there, from this moment. The orders with the editors move along."""
    if kind not in NAMES:
        raise ValueError('which folder is this for?')
    path = str(path or '').strip().strip('"')
    if path:
        path = os.path.normpath(path)
        if not os.path.isabs(path):
            raise ValueError('choose the folder, or paste its whole address')
        if not os.path.isdir(path):
            raise ValueError(f'there is no folder {path} that this computer can open')
        for other in NAMES:
            if other != kind and _key(place(other)) == _key(path) and {kind, other} not in ({'edit', 'edited'}, {'print', 'bank'}):
                raise ValueError(f'{path} is already used for: {WHAT[other]}')
        if kind != 'camera':
            probe = os.path.join(path, f'.paramount-{os.getpid()}.tmp')
            try:
                with open(probe, 'w') as f:
                    f.write('ok')
                os.remove(probe)
            except OSError:
                raise ValueError(f'this computer may look into {path} but not save there: allow saving when you share it')
    from .common import replace_settings_key
    was = place(kind)
    if kind != 'camera' and os.path.isdir(was):          # what lies there is the app's own work, never new photos
        fo = dict((jload(SETTINGS_FILE, {}) or {}).get('folders') or {})
        fo['past'] = [p for p in fo.get('past') or [] if _key(p) != _key(was)][-30:] + [was]
        replace_settings_key('folders', fo)
    if kind == 'camera':
        sts = settings()['stations']
        sts[0]['hot_folder'] = path or os.path.join(root(), NAMES['camera'], 'Studio 1')
        replace_settings_key('stations', sts)
    else:
        save_settings({'folders': {kind: path}})
    _again()
    event('settings', f'folder changed: {WHAT[kind].lower()}')


def choose_names(pattern):
    """How each customer's own folder is named: {bill} {name} {phone} {date}, a \\ makes a folder inside a folder."""
    pattern = re.sub(r'[\\/]+', r'\\', str(pattern or '').strip()).strip('\\')
    if '{bill}' not in pattern:
        raise ValueError('keep the bill number in the folder name, so two customers never share a folder')
    if set(re.findall(r'\{(.*?)\}', pattern)) - {'bill', 'name', 'phone', 'date'}:
        raise ValueError('only {bill}, {name}, {phone} and {date} can be used')
    save_settings({'folders': {'customer': pattern}})
    _again()


def _again():
    """Open orders are handed over again, into the folders as they are now."""
    for o in q("SELECT * FROM orders WHERE status='editing' ORDER BY id"):
        if q1("SELECT id FROM edits WHERE order_id=? AND source='editor' AND (edited IS NULL OR edited='')", (o['id'],)):
            try:
                hand_over(o)
            except Exception as e:
                log.error('editors: bill %s could not move to the new folder: %s', o['bill_no'] or o['id'], e)


def view():
    """Settings, Studio folders: each job, its folder, and whether this computer can open it."""
    own = settings().get('folders') or {}
    rows = []
    for k in NAMES:
        p = place(k)
        rows.append({'kind': k, 'what': WHAT[k], 'path': p, 'name': label(k), 'ok': os.path.isdir(p),
                     'own': bool(own.get(k)) if k != 'camera' else False})
    return {'rows': rows, 'customer': own.get('customer') or '{bill} {name}', 'style': own.get('style') or ''}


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
    own = settings().get('folders') or {}
    usual = [k for k in NAMES if not own.get(k) and (k != 'camera' or os.path.normcase(place(k)).startswith(os.path.normcase(r)))]
    for k in usual:
        os.makedirs(place(k), exist_ok=True)
    for k in NAMES:                                      # a chosen folder is never made: a typing mistake would show
        if k not in usual and k != 'camera' and not os.path.isdir(place(k)):
            raise OSError(f'the folder {place(k)} cannot be opened')
    note = os.path.join(r, 'READ ME.txt')
    if len(usual) == len(NAMES) and not os.path.exists(note):
        with open(note, 'w', encoding='utf-8') as f:
            f.write(README)
    return r


def _safe(text, n=60):
    t = re.sub(r'[<>:"/\\|?*\x00-\x1f]', ' ', str(text or '')).strip().rstrip('.')
    return re.sub(r'\s+', ' ', t)[:n].strip() or 'Customer'


def bill_folder(o, s=None):
    s = s or q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) or {}
    have = {'bill': o['bill_no'] or 'Order ' + str(o['id']), 'name': s.get('name') or '', 'date': (o['paid_at'] or now_s())[:10],
            'phone': re.sub(r'[^0-9]', '', s.get('phone') or '')}
    pattern = (settings().get('folders') or {}).get('customer') or '{bill} {name}'
    return os.path.join(*[_safe(re.sub(r'\{(\w+)\}', lambda m: have.get(m.group(1), ''), part), 80) for part in pattern.split('\\')])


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


# ---------------------------------------------------------------- Paramount's own way (17 Dec 2026)
# Read from their server PMTDC on the setup day (nothing there was changed): the camera saves into Studio\D2X (old shots
# are moved into date folders); each photo the customer picks is copied into Studio as its own job number and the
# customer's details, "MG1226780  01011990  9000000000.jpg" (MG, month, two digit year, a running number that starts
# again each month; then the date of birth and the WhatsApp number, either may be missing); the editor saves the edit
# into Studio\STUDIO SITTING under the same number, often with the size ("MG1226774  18031990  5x7.jpg"); prints go to
# STUDIO SITTING\print as "<bill>  <size>  <n>.jpg". Settings folders.style 'paramount' works this way.
JOB = re.compile(r'(?<![A-Za-z0-9])([A-Za-z]{1,4})(\d{2})(\d{2})(\d{1,6})(?!\d)')
_numbers = threading.Lock()


def their_way():
    return (settings().get('folders') or {}).get('style') == 'paramount'


def _names(top, depth):
    out = []
    try:
        for e in os.scandir(top):
            out.append(e.name)
            if depth and e.is_dir() and not e.name.startswith('.'):
                out += _names(e.path, depth - 1)
    except OSError:
        pass
    return out


def next_job_no():
    """The next job number of this month, after the highest already in their folders (the counter at the desk keeps
    going by hand too) and after the last one this app gave."""
    from .common import next_counter, tx
    pre = str((settings().get('folders') or {}).get('prefix') or 'MG').strip()
    now = time.localtime()
    mmyy = f'{now.tm_mon:02d}{now.tm_year % 100:02d}'
    with _numbers:
        top = 0
        for n in _names(place('edit'), 0) + _names(place('edited'), 2):
            m = JOB.search(n)
            if m and m.group(1).upper() == pre.upper() and m.group(2) + m.group(3) == mmyy:
                top = max(top, int(m.group(4)))
        with tx() as c:
            v = next_counter(c, f'job:{pre}{mmyy}')
            if v <= top:
                v = top + 1
                c.execute('UPDATE counters SET value=? WHERE name=?', (v, f'job:{pre}{mmyy}'))
        return f'{pre}{mmyy}{v}'


def job_name(no, s, ext='.jpg'):
    """Their file name: the job number, the date of birth (ddmmyyyy) and the WhatsApp number, two spaces apart."""
    dob = s.get('dob') or ''
    dob = f'{dob[8:10]}{dob[5:7]}{dob[0:4]}' if re.fullmatch(r'\d{4}-\d{2}-\d{2}', dob) else ''
    phone = re.sub(r'\D', '', s.get('phone') or '')[-10:]
    return '  '.join(x for x in (no, dob, phone) if x) + ext


def _hand_over_their_way(o, s):
    """Each chosen photo into the folder for photos to edit, under its own new job number. No folders, no note: the
    details are on the card at the desk, as now."""
    dest = place('edit')
    if not os.path.isdir(dest):
        raise OSError(f'the folder {dest} cannot be opened')
    for pid in jl(o['photo_ids'], []):
        p = q1('SELECT * FROM photos WHERE id=?', (pid,))
        if not p or not os.path.exists(p['orig'] or ''):
            raise RuntimeError(f'photo {pid} is missing on disk')
        e = q1('SELECT * FROM edits WHERE order_id=? AND photo_id=?', (o['id'], pid))
        if e and e.get('photo_no'):
            continue
        no = next_job_no()
        target = os.path.join(dest, job_name(no, s, os.path.splitext(p['orig'])[1].lower() or '.jpg'))
        shutil.copyfile(p['orig'], target + '.part')
        os.replace(target + '.part', target)
        if e:
            x('UPDATE edits SET photo_no=? WHERE id=?', (no, e['id']))
        else:
            x("INSERT INTO edits(order_id, photo_id, recipe, auto, source, flags, note, edited, preview, version, updated_at, photo_no) "
              "VALUES(?,?,?,?,?,?,?,?,?,0,?,?)", (o['id'], pid, '{}', '{}', 'editor', '["photoshop"]', 'with the editor', None, None, now_s(), no))
    nos = [e['photo_no'] for e in q('SELECT photo_no FROM edits WHERE order_id=? ORDER BY photo_id', (o['id'],)) if e['photo_no']]
    event('to edit', f"{len(nos)} photo(s) to edit: {', '.join(nos)}", o['id'])
    _slip_once(o)
    return dest


def _their_matches(o, recent):
    """The editor's file of each photo: any picture in the finished folder with that photo's job number in its name
    (with the size or not); the newest when there are several."""
    out = {}
    for e in q('SELECT photo_id, photo_no FROM edits WHERE order_id=? AND photo_no IS NOT NULL', (o['id'],)):
        rx = re.compile(r'(?<![A-Za-z0-9])' + re.escape(e['photo_no']) + r'(?!\d)', re.I)
        hits = [f for f in recent if rx.search(os.path.basename(f))]
        ready = _ready_files(hits)
        if ready:
            out[e['photo_id']] = max(ready, key=lambda r: r[1])
    return out


def preset_paramount(server):
    """Settings, Studio folders, "Use Paramount's own folders": every job pointed at their server at once."""
    server = '\\\\' + re.sub(r'^[\\/]+', '', str(server or '').strip()).rstrip('\\/')
    want = {'camera': server + r'\Studio\D2X', 'edit': server + r'\Studio', 'edited': server + r'\Studio\STUDIO SITTING',
            'print': server + r'\Studio\STUDIO SITTING\print'}
    missing = [p for p in want.values() if not os.path.isdir(p)]
    if missing:
        raise ValueError('these folders cannot be opened from here: ' + ', '.join(missing))
    from .common import replace_settings_key
    sts = settings()['stations']
    sts[0]['hot_folder'], sts[0]['top_only'] = want['camera'], True      # the date folders inside are old shots
    replace_settings_key('stations', sts)
    save_settings({'folders': {'edit': want['edit'], 'edited': want['edited'], 'print': want['print'], 'style': 'paramount'}})
    event('settings', "the studio's own folders and file names are in use")
    return view()


def _slip_once(o):
    """The token slip for the editor, printed once per order, when its photos are in the folder for photos to edit."""
    from . import slip
    if not os.path.exists(slip.path(o)):
        slip.print_slip(o['id'])


def hand_over(o):
    """A paid order's chosen photos go to 2 To edit, each waiting for the editor's file. Safe to run again."""
    s = q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) or {}
    if their_way():
        return _hand_over_their_way(o, s)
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
    _slip_once(o)
    event('to edit', f'{len(photos)} photo(s) in the to edit folder, waiting for the editor', o['id'])   # no names: the tracker sees these
    return dest


def _stem(n):
    s = os.path.splitext(os.path.basename(n))[0].lower()
    s = re.sub(r'(\s*copy(\s*\d+)?|[\s_-]*(edit(ed)?|final|ps|done)\d*|\s*\(\d+\))$', '', s)
    return s.strip()


def _recent(since):
    """Every picture in the finished folder, in folders touched since then (the editors may save beside, or make their
    own folders): a drive full of old years is not read through."""
    base, skip, out = place('edited'), not_for('edited'), []
    for d, dirs, files in os.walk(base):
        deep = os.path.relpath(d, base).count(os.sep) + (d != base)
        keep = []
        for n in dirs:
            f = os.path.join(d, n)
            try:
                if not n.startswith('.') and deep < 4 and _key(f) not in skip and os.stat(f).st_mtime >= since:
                    keep.append(n)
            except OSError:
                pass
        dirs[:] = keep
        out += [os.path.join(d, n) for n in files if n.lower().endswith(PICS)]
    return out


def _files_for(o, photos, recent, stems):
    """The editor's files of one bill: in its own folder, in any folder with the bill number in its name, or loose with
    the camera's own file name (when only one open order has a photo of that name)."""
    own, out = folder('edited', bill_folder(o)), []
    try:
        out = [os.path.join(own, n) for n in sorted(os.listdir(own)) if n.lower().endswith(PICS)]
    except OSError:
        pass
    bill = re.compile(r'(?<![0-9a-z])' + re.escape(str(o['bill_no'] or '-')) + r'(?![0-9a-z])', re.I)
    mine = {_stem(p['orig']) for p in photos} | {_stem(p['name'] or '') for p in photos}
    base, paid = place('edited'), time.mktime(time.strptime(str(o['paid_at'] or now_s())[:19].replace('T', ' '), '%Y-%m-%d %H:%M:%S')) - 60
    for f in sorted(recent):
        if f in out:
            continue
        s = _stem(f)
        if bill.search(os.path.relpath(f, base)):
            out.append(f)
        elif s in mine and stems.get(s) == 1:
            try:
                fs = os.stat(f)                              # a copied file keeps its old date, but came here just now
                if max(fs.st_mtime, fs.st_ctime) >= paid:
                    out.append(f)
            except OSError:
                pass
    if same_folder():                                        # still the camera's photo, waiting to be edited: not finished
        sizes = {os.path.getsize(p['orig']) for p in photos if os.path.exists(p['orig'])}
        out = [f for f in out if os.path.exists(f) and os.path.getsize(f) not in sizes]
    return _ready_files(out)


def _ready_files(paths):
    """Those of these picture files that have stopped growing since the last look."""
    out = []
    for f in paths:
        if not os.path.isfile(f):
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
        waiting = q("SELECT * FROM orders WHERE status IN ('editing','review') ORDER BY id")
        recent, stems = _recent(time.time() - 2 * 86400) if waiting else [], {}
        for o in waiting:
            for pid in jl(o['photo_ids'], []):
                s = _stem((q1('SELECT orig FROM photos WHERE id=?', (pid,)) or {}).get('orig') or '')
                stems[s] = stems.get(s, 0) + 1
        for o in waiting:
            rows = {e['photo_id']: e for e in q('SELECT * FROM edits WHERE order_id=?', (o['id'],))}
            if not rows or all(e['source'] != 'editor' for e in rows.values()):
                continue
            photos = [q1('SELECT * FROM photos WHERE id=?', (pid,)) for pid in jl(o['photo_ids'], [])]
            photos = [p for p in photos if p]
            mine = their_way() and q1('SELECT id FROM edits WHERE order_id=? AND photo_no IS NOT NULL', (o['id'],))
            files = [] if mine else _files_for(o, photos, recent, stems)
            if not files and not mine:
                continue
            by_stem = {}
            for f, mt in files:
                by_stem.setdefault(_stem(f), (f, mt))
            used, match = set(), (_their_matches(o, recent) if mine else {})
            for p in ([] if mine else photos):
                hit = by_stem.get(_stem(p['orig'])) or by_stem.get(_stem(p['name'] or ''))
                if hit:
                    match[p['id']] = hit
                    used.add(hit[0])
            rest_p = [p for p in photos if p['id'] not in match]
            rest_f = [(f, mt) for f, mt in files if f not in used]
            if mine:
                pass
            elif rest_p and rest_f and len(rest_f) >= len(rest_p) and not match:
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
                from .jobs import approve, set_order
                set_order(o['id'], status='review', error=None)
                if (settings().get('editing') or {}).get('customer_review'):
                    event('edited', f'all {len(rows)} photo(s) edited: the customer can compare and press Proceed', o['id'])
                else:                                   # 17 Dec 2026: the customer has left with the slip; the edit goes to print
                    event('edited', f'all {len(rows)} photo(s) edited: to print', o['id'])
                    try:
                        approve(o['id'])
                    except Exception as e:
                        log.error('editors: bill %s could not go to print: %s', o['bill_no'] or o['id'], e)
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
    event('bank', f'{n} photo(s) and the customer\'s details saved in the bank', o['id'])
    return visit


def mark_taken(o):
    """A small note in the bill's folder too, for an editor who only looks in File Explorer: 'TAKEN by Sunil.txt'."""
    if their_way():
        return                                            # their own folder holds only photos: the app shows who has it
    d = folder('edit', bill_folder(o))
    try:
        for n in os.listdir(d):
            if n.startswith('TAKEN by ') and n.endswith('.txt'):
                os.remove(os.path.join(d, n))
        if o['taken_by']:
            with open(os.path.join(d, f"TAKEN by {_safe(o['taken_by'], 60)}.txt"), 'w', encoding='utf-8') as f:
                f.write(f"{o['taken_by']} is editing this one.\n")
    except OSError as e:
        log.warning('editors: the taken note: %s', e)


# Where each print size goes (17 Dec 2026, the owner: "it should automatically go to the printing folder according to
# the folder ... in settings, so even if we put it wrong, we can change it later"). Settings, Studio folders, Print
# folders: a folder per size (passport sheets are their own row); empty = the folder for photos to print. A folder may
# carry {date} (17-12-2026), {bill}, {name} and {phone}, as their Noritsu queue does: Noritsu\{date}\{bill} {name}.
PRINT_KEYS = ('passport', '6x4', '5x7', '6x8', '8x10', '8x12', 'A4', '12x18')


def print_key(path):
    n = os.path.basename(path or '')
    if '_passport_' in n:
        return 'passport'
    m = re.search(r'_([0-9A-Za-z.]+)(?:_c\d+)?\.jpe?g$', n)
    return m.group(1) if m else ''


def print_place(o, key, s=None):
    """The folder chosen for this size, with its {date} {bill} {name} {phone} filled in; None = the usual folder."""
    want = str(((settings().get('folders') or {}).get('print_by_size') or {}).get(key) or '').strip()
    if not want:
        return None
    s = s or q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) or {}
    have = {'date': time.strftime('%d-%m-%Y'), 'bill': o['bill_no'] or str(o['id']), 'name': s.get('name') or '',
            'phone': re.sub(r'[^0-9]', '', s.get('phone') or '')}
    if '{' not in want:
        return os.path.normpath(want)
    cut = want.rfind('\\', 0, want.index('{')) if '\\' in want[:want.index('{')] else want.rfind('/', 0, want.index('{'))
    base, rest = want[:cut], want[cut + 1:]
    filled = [_safe(re.sub(r'\{(\w+)\}', lambda m: have.get(m.group(1), ''), part), 80) for part in re.split(r'[\\/]+', rest) if part]
    return os.path.normpath(os.path.join(base, *filled))


def choose_print(key, path):
    """Settings: the folder for one print size (blank: back to the folder for photos to print)."""
    if key not in PRINT_KEYS:
        raise ValueError('which print size?')
    path = str(path or '').strip().strip('"')
    if path:
        if set(re.findall(r'\{(.*?)\}', path)) - {'date', 'bill', 'name', 'phone'}:
            raise ValueError('only {date}, {bill}, {name} and {phone} can be used')
        base = path.split('{')[0].rstrip('\\/ ')
        base = os.path.dirname(base) if '{' in path and not path.split('{')[0].endswith(('\\', '/')) else base
        if not os.path.isabs(base) or not os.path.isdir(base):
            raise ValueError(f'there is no folder {base or path} that this computer can open')
    cur = dict((settings().get('folders') or {}).get('print_by_size') or {})
    if path:
        cur[key] = path
    else:
        cur.pop(key, None)
    from .common import replace_settings_key
    fo = dict((jload(SETTINGS_FILE, {}) or {}).get('folders') or {})
    fo['print_by_size'] = cur
    replace_settings_key('folders', fo)
    event('settings', f'print folder for {key} changed')
    return cur


def print_copy(o, paths):
    """The order's print files into 4 Print, for the person at the printer; a size with its own folder goes there."""
    try:
        s = q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) or {}
        rest, count = [], {}
        for p in paths:
            key = print_key(p)
            d = print_place(o, key, s) if p and os.path.exists(p) else None
            if not d:
                rest.append(p)
                continue
            count[key] = count.get(key, 0) + 1
            os.makedirs(d, exist_ok=True)
            base = f"{o['bill_no'] or o['id']}  {key}  {count[key]}"
            dest, n = os.path.join(d, base + '.jpg'), 1
            while os.path.exists(dest):
                n += 1
                dest = os.path.join(d, f'{base} ({n}).jpg')
            shutil.copyfile(p, dest + '.part')
            os.replace(dest + '.part', dest)
            log.info('print: %s to %s', os.path.basename(dest), d)
        paths = rest
        if not paths:
            return
        if their_way():                                   # their way: "<bill>  <size>  <n>.jpg", loose in the print folder
            d = place('print')
            for k, p in enumerate(paths, 1):
                if p and os.path.exists(p):
                    size = (re.search(r'_([0-9A-Za-z.]+)\.jpe?g$', os.path.basename(p)) or [None, 'print'])[1]
                    base = f"{o['bill_no'] or o['id']}  {size}  {k}"
                    dest, n = os.path.join(d, base + '.jpg'), 1
                    while os.path.exists(dest):
                        n += 1
                        dest = os.path.join(d, f'{base} ({n}).jpg')
                    shutil.copyfile(p, dest)
            return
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
