"""Paramount bridge: a separate add-on that runs beside Red Photo and fits it into Paramount's own folders and Image
Bank, the way their staff work today (17 Dec 2026, the owner: "when the image is taken, it's in one folder. It's
renamed properly with the details. Then it is gone to another editing folder, then to the printing folder, and it
prints automatically with the details"). Nothing in Red Photo's code is changed: the bridge only reads Red Photo's
records (read only) and copies files between Red Photo's folders and theirs.

    python bridge.py run [--config bridge.json]       keep going (every 2 s)
    python bridge.py once                             one round, then stop
    python bridge.py status                           what it has done

Their folders (read on PMTDC, 17 Dec 2026): the camera saves into Studio\\D2X (old shots are later moved into date
folders); each photo a customer picks goes into Studio as its own job number with the customer's details,
"MG1226781  17121990  9847000000.jpg" (MG, month, two digit year, a running number that starts again each month, the
date of birth, the phone); the editor saves the edit into Studio\\STUDIO SITTING under the same number, often with the
size; prints go to STUDIO SITTING\\print as "<bill>  <size>  <n>.jpg".

The rounds: camera (their D2X into Red Photo's camera folder), hand over (each paid photo into their Studio under the
next job number), edits (their STUDIO SITTING back into Red Photo's finished folder, so the customer sees before and
after), print (Red Photo's print files into their print folder with their names), Image Bank (after Proceed: the
customer and the finished photo into their Image Bank, imagebank.py). "write_to_their_folders": false makes every write
meant for their server land in <data>\\would-write instead, to watch a first run safely."""
import argparse
import json
import logging
import logging.handlers
import os
import re
import shutil
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PICS = ('.jpg', '.jpeg', '.png', '.tif', '.tiff', '.nef', '.cr2', '.cr3', '.arw', '.dng')
log = logging.getLogger('bridge')


def now_s():
    return time.strftime('%Y-%m-%d %H:%M:%S')


class Bridge:
    def __init__(self, cfg):
        self.cfg = cfg
        self.their = {k: os.path.normpath(v) for k, v in cfg['their'].items() if v}
        self.rp_home = os.path.normpath(cfg['redphoto_home'])
        self.data = os.path.normpath(cfg.get('data') or os.path.join(os.path.expanduser('~'), 'ParamountBridge'))
        self.write_theirs = bool(cfg.get('write_to_their_folders', False))
        self.prefix = str(cfg.get('prefix') or 'MG')
        os.makedirs(self.data, exist_ok=True)
        self.db = sqlite3.connect(os.path.join(self.data, 'bridge.db'), isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS camera(key TEXT PRIMARY KEY, name TEXT, at TEXT);
            CREATE TABLE IF NOT EXISTS jobs(no TEXT PRIMARY KEY, order_id INTEGER, photo_id INTEGER, bill TEXT, studio_file TEXT,
              edit_file TEXT, edit_mtime REAL DEFAULT 0, returned_to TEXT, at TEXT, UNIQUE(order_id, photo_id));
            CREATE TABLE IF NOT EXISTS prints(print_id INTEGER PRIMARY KEY, dest TEXT, at TEXT);
            CREATE TABLE IF NOT EXISTS bank(order_id INTEGER PRIMARY KEY, state TEXT, customer TEXT, detail TEXT, tries INTEGER DEFAULT 0, at TEXT);
            CREATE TABLE IF NOT EXISTS counters(name TEXT PRIMARY KEY, value INTEGER);
            CREATE TABLE IF NOT EXISTS state(k TEXT PRIMARY KEY, v TEXT);''')
        self.sizes = {}                      # path: (size, mtime) at the last look, to take only finished files

    # ------------------------------------------------------------ small helpers
    def rp(self):
        """Red Photo's records, read only (Red Photo keeps writing them as always)."""
        c = sqlite3.connect(f"file:{os.path.join(self.rp_home, 'studio.db')}?mode=ro", uri=True, timeout=10)
        c.row_factory = sqlite3.Row
        return c

    def rp_settings(self):
        try:
            with open(os.path.join(self.rp_home, 'settings.json'), encoding='utf-8') as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def rp_folder(self, kind):
        """Red Photo's own folders (the same rule as its app/editors.py: Settings, Studio folders, or the usual names)."""
        st = self.rp_settings()
        if kind == 'camera':
            s = (st.get('stations') or [{}])[0].get('hot_folder')
            if s:
                return os.path.normpath(s)
        own = ((st.get('folders') or {}).get(kind) or '').strip()
        if own:
            return os.path.normpath(own)
        root = ((st.get('folders') or {}).get('root') or '').strip()
        if not root:
            appdata = os.environ.get('APPDATA') or ''
            inside = appdata and os.path.abspath(self.rp_home).lower().startswith(os.path.abspath(appdata).lower())
            root = r'C:\Paramount Studios' if inside else os.path.join(self.rp_home, 'Studio folders')
        name = {'camera': os.path.join('1 Camera', 'Studio 1'), 'edited': '3 Edited'}[kind]
        return os.path.join(root, name)

    def ready(self, path):
        """A file that has stopped growing since the last look and is over a second old (a save that has finished)."""
        try:
            st = os.stat(path)
        except OSError:
            return None
        sig = (st.st_size, st.st_mtime)
        was, self.sizes[path] = self.sizes.get(path), sig
        return st if (st.st_size > 0 and was == sig and time.time() - st.st_mtime > 1.0) else None

    def theirs(self, path):
        """Where a write meant for their server really goes (their folder, or the would-write copy while watching)."""
        if self.write_theirs:
            return path
        drive, rest = os.path.splitdrive(path)
        return os.path.join(self.data, 'would-write', re.sub(r'[\\/:]+', '_', drive).strip('_') or 'local', rest.lstrip('\\/'))

    @staticmethod
    def put(src, dest):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copyfile(src, dest + '.part')
        os.replace(dest + '.part', dest)
        return dest

    def get(self, k, default=''):
        r = self.db.execute('SELECT v FROM state WHERE k=?', (k,)).fetchone()
        return r[0] if r else default

    def set(self, k, v):
        self.db.execute('INSERT INTO state(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v', (k, str(v)))

    # ------------------------------------------------------------ 1 camera: their D2X into Red Photo's camera folder
    def camera(self):
        src, dest = self.their.get('camera'), self.rp_folder('camera')
        if not src or not os.path.isdir(src):
            return 0
        first = self.get('camera_started') == ''
        n = 0
        for e in sorted(os.scandir(src), key=lambda e: e.name):     # the top only: the date folders hold old shots
            if not e.is_file() or not e.name.lower().endswith(PICS):
                continue
            st = e.stat()
            key = f'{e.name}|{st.st_size}'
            if self.db.execute('SELECT 1 FROM camera WHERE key=?', (key,)).fetchone():
                continue
            if first or time.time() - max(st.st_mtime, getattr(st, 'st_birthtime', st.st_ctime)) > 30 * 60:
                self.db.execute('INSERT OR IGNORE INTO camera(key, name, at) VALUES(?,?,?)', (key, e.name, 'there before'))
                continue                                            # shots from before the bridge started are not new
            if not self.ready(e.path):
                continue
            target = os.path.join(dest, e.name)
            k = 1
            while os.path.exists(target):                           # the camera's counter came round again
                k += 1
                target = os.path.join(dest, f'{os.path.splitext(e.name)[0]}_{k}{os.path.splitext(e.name)[1]}')
            self.put(e.path, target)
            self.db.execute('INSERT INTO camera(key, name, at) VALUES(?,?,?)', (key, e.name, now_s()))
            log.info('camera: %s to Red Photo', e.name)
            n += 1
        if first:
            self.set('camera_started', now_s())
        return n

    # ------------------------------------------------------------ 2 hand over: each paid photo into Studio, their name
    def _names(self, top, depth):
        out = []
        try:
            for e in os.scandir(top):
                out.append(e.name)
                if depth and e.is_dir() and not e.name.startswith('.'):
                    out += self._names(e.path, depth - 1)
        except OSError:
            pass
        return out

    def next_no(self):
        """The next job number of this month, after the highest already in their folders (the desk also numbers by
        hand) and after the last one the bridge gave."""
        t = time.localtime()
        mmyy = f'{t.tm_mon:02d}{t.tm_year % 100:02d}'
        rx = re.compile(r'(?<![A-Za-z0-9])' + re.escape(self.prefix) + mmyy + r'(\d{1,6})(?!\d)', re.I)
        top = 0
        for n in self._names(self.their['studio'], 0) + self._names(self.their['sitting'], 2) + \
                self._names(self.theirs(self.their['studio']), 0):
            m = rx.search(n)
            if m:
                top = max(top, int(m.group(1)))
        name = f'{self.prefix}{mmyy}'
        r = self.db.execute('SELECT value FROM counters WHERE name=?', (name,)).fetchone()
        v = max(top, r[0] if r else 0) + 1
        self.db.execute('INSERT INTO counters(name, value) VALUES(?, ?) ON CONFLICT(name) DO UPDATE SET value=excluded.value', (name, v))
        return f'{name}{v}'

    @staticmethod
    def their_name(no, s, ext):
        dob = s['dob'] or ''
        dob = f'{dob[8:10]}{dob[5:7]}{dob[0:4]}' if re.fullmatch(r'\d{4}-\d{2}-\d{2}', dob) else ''
        phone = re.sub(r'\D', '', s['phone'] or '')[-10:]
        return '  '.join(x for x in (no, dob, phone) if x) + ext

    def hand_over(self):
        n = 0
        c = self.rp()
        try:
            rows = c.execute("SELECT o.id oid, o.bill_no, o.photo_ids, s.name, s.phone, s.dob FROM orders o JOIN sessions s ON s.id=o.session_id "
                             "WHERE o.status='editing' AND o.paid_at >= ? ORDER BY o.id", (self.get('started'),)).fetchall()
            for o in rows:
                for pid in json.loads(o['photo_ids'] or '[]'):
                    if self.db.execute('SELECT 1 FROM jobs WHERE order_id=? AND photo_id=?', (o['oid'], pid)).fetchone():
                        continue
                    p = c.execute('SELECT orig FROM photos WHERE id=?', (pid,)).fetchone()
                    if not p or not os.path.exists(p['orig'] or ''):
                        log.warning('hand over: bill %s, photo %s is not on disk', o['bill_no'], pid)
                        continue
                    no = self.next_no()
                    dest = self.theirs(os.path.join(self.their['studio'], self.their_name(no, o, os.path.splitext(p['orig'])[1].lower() or '.jpg')))
                    self.put(p['orig'], dest)
                    self.db.execute('INSERT INTO jobs(no, order_id, photo_id, bill, studio_file, at) VALUES(?,?,?,?,?,?)',
                                    (no, o['oid'], pid, o['bill_no'], dest, now_s()))
                    log.info('hand over: bill %s photo %s is %s', o['bill_no'], pid, no)
                    n += 1
        finally:
            c.close()
        return n

    # ------------------------------------------------------------ 3 edits: STUDIO SITTING back into Red Photo
    def _recent(self, top, since, depth=3):
        out = []
        try:
            for e in os.scandir(top):
                if e.is_file() and e.name.lower().endswith(PICS):
                    out.append(e.path)
                elif e.is_dir() and depth and not e.name.startswith('.') and e.stat().st_mtime >= since:
                    out += self._recent(e.path, since, depth - 1)
        except OSError:
            pass
        return out

    def edits(self):
        jobs = self.db.execute('SELECT * FROM jobs ORDER BY no').fetchall()
        if not jobs:
            return 0
        c = self.rp()
        try:
            open_ = {r['id']: r['status'] for r in c.execute("SELECT id, status FROM orders WHERE status IN ('editing','review')")}
            origs = {r['id']: r['orig'] for r in c.execute('SELECT id, orig FROM photos WHERE id IN (%s)' % ','.join(str(j['photo_id']) for j in jobs))}
        finally:
            c.close()
        waiting = [j for j in jobs if j['order_id'] in open_]
        if not waiting:
            return 0
        files = self._recent(self.their['sitting'], time.time() - 3 * 86400)
        n = 0
        for j in waiting:
            rx = re.compile(r'(?<![A-Za-z0-9])' + re.escape(j['no']) + r'(?!\d)', re.I)
            hits = [(f, st) for f in files if rx.search(os.path.basename(f)) for st in [self.ready(f)] if st]
            if not hits:
                continue
            f, st = max(hits, key=lambda h: h[1].st_mtime)          # the newest of the editor's saves
            if j['edit_file'] == f and st.st_mtime <= j['edit_mtime']:
                continue
            stem = os.path.splitext(os.path.basename(origs.get(j['photo_id']) or j['no']))[0]
            dest = os.path.join(self.rp_folder('edited'), j['bill'], stem + os.path.splitext(f)[1].lower())
            self.put(f, dest)                                       # Red Photo takes it: the bill in the folder, the camera's name
            self.db.execute('UPDATE jobs SET edit_file=?, edit_mtime=?, returned_to=? WHERE no=?', (f, st.st_mtime, dest, j['no']))
            log.info('edit: %s back to Red Photo (bill %s)', j['no'], j['bill'])
            n += 1
        return n

    # ------------------------------------------------------------ 4 print: Red Photo's print files into their print folder
    def prints(self):
        if not self.their.get('print'):
            return 0
        c = self.rp()
        try:
            rows = c.execute("SELECT p.id, p.order_id, p.file, p.size, o.bill_no FROM prints p JOIN orders o ON o.id=p.order_id "
                             "ORDER BY p.order_id, p.id").fetchall()
        finally:
            c.close()
        n, count = 0, {}
        for r in rows:
            count[r['order_id']] = count.get(r['order_id'], 0) + 1
            if self.db.execute('SELECT 1 FROM prints WHERE print_id=?', (r['id'],)).fetchone() or not os.path.exists(r['file'] or ''):
                continue
            base = f"{r['bill_no'] or r['order_id']}  {r['size'] or 'print'}  {count[r['order_id']]}"
            dest, k = self.theirs(os.path.join(self.their['print'], base + '.jpg')), 1
            while os.path.exists(dest):
                k += 1
                dest = self.theirs(os.path.join(self.their['print'], f'{base} ({k}).jpg'))
            self.put(r['file'], dest)
            self.db.execute('INSERT INTO prints(print_id, dest, at) VALUES(?,?,?)', (r['id'], dest, now_s()))
            log.info('print: %s', os.path.basename(dest))
            n += 1
        return n

    # ------------------------------------------------------------ 5 Image Bank (imagebank.py), after Proceed
    def bank(self):
        ib = self.cfg.get('imagebank') or {}
        if not ib.get('enabled'):
            return 0
        import imagebank
        c = self.rp()
        try:
            rows = c.execute("SELECT o.id oid, o.bill_no, s.name, s.phone, s.dob, s.email FROM orders o JOIN sessions s ON s.id=o.session_id "
                             "WHERE o.status IN ('ready','given') AND o.paid_at >= ? ORDER BY o.id", (self.get('started'),)).fetchall()
            n = 0
            for o in rows:
                b = self.db.execute('SELECT * FROM bank WHERE order_id=?', (o['oid'],)).fetchone()
                if b and (b['state'] == 'done' or b['tries'] >= 5):
                    continue
                files = [e['edited'] for e in c.execute("SELECT edited FROM edits WHERE order_id=? AND edited IS NOT NULL ORDER BY photo_id", (o['oid'],))
                         if os.path.exists(e['edited'] or '')]
                names = [self.their_name(j['no'], o, '.jpg') for j in self.db.execute('SELECT no FROM jobs WHERE order_id=? ORDER BY photo_id', (o['oid'],))]
                try:
                    who = imagebank.send(ib, dict(o), files, names, dry=not self.write_theirs, folder=os.path.join(self.data, 'would-write', 'imagebank'))
                    self.db.execute('INSERT INTO bank(order_id, state, customer, detail, tries, at) VALUES(?,?,?,?,1,?) ON CONFLICT(order_id) '
                                    'DO UPDATE SET state=excluded.state, customer=excluded.customer, detail=excluded.detail, tries=tries+1, at=excluded.at',
                                    (o['oid'], 'done', str(who.get('customer')), json.dumps(who)[:500], now_s()))
                    log.info('image bank: bill %s to customer %s, %s photo(s)', o['bill_no'], who.get('customer'), len(files))
                    n += 1
                except Exception as e:
                    self.db.execute('INSERT INTO bank(order_id, state, detail, tries, at) VALUES(?,?,?,1,?) ON CONFLICT(order_id) '
                                    'DO UPDATE SET state=excluded.state, detail=excluded.detail, tries=tries+1, at=excluded.at', (o['oid'], 'failed', str(e)[:500], now_s()))
                    log.error('image bank: bill %s: %s', o['bill_no'], e)
        finally:
            c.close()
        return n

    # ------------------------------------------------------------
    def baseline(self):
        """The first start: what Red Photo already had (test orders, old prints) stays out of their folders. Only orders
        paid from now on go across."""
        if self.get('started'):
            return
        c = self.rp()
        try:
            for (pid,) in c.execute('SELECT id FROM prints').fetchall():
                self.db.execute('INSERT OR IGNORE INTO prints(print_id, dest, at) VALUES(?,?,?)', (pid, '', 'there before'))
        finally:
            c.close()
        self.set('started', now_s())
        log.info('first start: orders and prints from before now are left alone')

    def round(self):
        self.baseline()
        done = {}
        for name in ('camera', 'hand_over', 'edits', 'prints', 'bank'):
            try:
                done[name] = getattr(self, name)()
            except Exception as e:                                  # one step failing never stops the others
                log.exception('%s failed: %s', name, e)
                done[name] = f'failed: {e}'
        self.set('last_round', now_s())
        return done

    def status(self):
        q = lambda s: self.db.execute(s).fetchone()[0]
        return {'last_round': self.get('last_round') or 'never', 'writes_their_folders': self.write_theirs,
                'camera_copied': q("SELECT COUNT(*) FROM camera WHERE at!='there before'"), 'jobs': q('SELECT COUNT(*) FROM jobs'),
                'edits_back': q('SELECT COUNT(*) FROM jobs WHERE returned_to IS NOT NULL'), 'prints': q('SELECT COUNT(*) FROM prints'),
                'image_bank_done': q("SELECT COUNT(*) FROM bank WHERE state='done'"), 'image_bank_failed': q("SELECT COUNT(*) FROM bank WHERE state='failed'"),
                'last_jobs': [dict(r) for r in self.db.execute('SELECT no, bill, at FROM jobs ORDER BY at DESC LIMIT 5')]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('what', choices=('run', 'once', 'status'))
    ap.add_argument('--config', default=os.path.join(HERE, 'bridge.json'))
    a = ap.parse_args()
    with open(a.config, encoding='utf-8') as f:
        cfg = json.load(f)
    b = Bridge(cfg)
    h = logging.handlers.RotatingFileHandler(os.path.join(b.data, 'bridge.log'), maxBytes=2_000_000, backupCount=3, encoding='utf-8')
    h.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    log.addHandler(h)
    log.addHandler(logging.StreamHandler(sys.stdout))
    log.setLevel(logging.INFO)
    if a.what == 'status':
        print(json.dumps(b.status(), indent=1))
        return
    if not cfg.get('enabled', True):
        print('The bridge is switched off ("enabled": false in its settings).')
        return
    log.info('bridge starts: Red Photo %s, writes %s', b.rp_home, 'their folders' if b.write_theirs else 'to would-write only')
    while True:
        b.round()
        if a.what == 'once':
            return
        time.sleep(float(cfg.get('every') or 2))


if __name__ == '__main__':
    main()
