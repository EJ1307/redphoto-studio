"""Moves the whole studio (customers, photos, bills, staff, settings) from one main computer to another over the studio
network (17 Dec 2026, the owner: "you will be the main PC ... then we will migrate it to a secondary PC").

The old main computer makes a one time code (Settings, Move to another PC). The new one, also started as a main computer,
is given the old one's address and that code and fetches everything (bring). Nothing is changed on the old computer. The
copy is checked whole before it is used; it goes in when the app opens next (land, from server.py, before the database
is opened), with every stored path turned to the new computer's. What was there before is kept in before-move-<date>."""
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from .common import DB_FILE, HOME, event, jload, jsave, log, now

IN = os.path.join(HOME, 'incoming')
STAY = ('logs', 'backups', 'incoming', 'inbox')          # each computer keeps its own
MINUTES = 30
_code = {'code': '', 'until': 0.0, 'tries': 0}
_lock = threading.Lock()
status = {'state': '', 'got': 0, 'total': 0, 'error': ''}
sent = {'at': ''}


def _files():
    for d, dirs, files in os.walk(HOME):
        if d == HOME:
            dirs[:] = [n for n in dirs if n not in STAY and not n.startswith('before-move-')]
            files = [n for n in files if not n.startswith('studio.db') and n not in ('last-crash.json',)]
        for n in files:
            if not n.endswith(('.part', '.tmp')):
                p = os.path.join(d, n)
                yield p, os.path.relpath(p, HOME).replace(os.sep, '/')


def make_code():
    with _lock:
        _code.update(code=''.join(secrets.choice('0123456789') for _ in range(8)), until=time.time() + MINUTES * 60, tries=0)
    sent['at'] = ''
    return {'code': _code['code'], 'minutes': MINUTES}


def _check(code):
    with _lock:
        if not _code['code'] or time.time() > _code['until']:
            raise PermissionError('make a new code on the old main computer')
        _code['tries'] += 1
        good = hmac.compare_digest(re.sub(r'\D', '', code or ''), _code['code'])
        if good or _code['tries'] >= 10:
            _code['code'] = ''                           # used once, or guessed at too often
        if not good:
            raise PermissionError('that code is not right')


class _Out:
    def __init__(self, f):
        self.f = f

    def write(self, b):
        self.f.write(b)
        return len(b)

    def flush(self):
        pass


def send(h, code):
    """The old main computer's answer to the new one: one zip, made while it is sent (no second copy on this disk)."""
    _check(code)
    snap = os.path.join(HOME, 'backups', 'move.db')
    os.makedirs(os.path.dirname(snap), exist_ok=True)
    if os.path.exists(snap):
        os.remove(snap)
    a, b = sqlite3.connect(DB_FILE), sqlite3.connect(snap)
    with b:
        a.backup(b)
    b.close()
    a.close()
    files = list(_files())
    total = os.path.getsize(snap) + sum(os.path.getsize(p) for p, _ in files if os.path.exists(p))
    h.send_response(200)
    h.send_header('Content-Type', 'application/zip')
    h.send_header('X-Total', str(total))
    h.send_header('Cache-Control', 'no-store')
    h.send_header('Connection', 'close')
    h.end_headers()
    h.close_connection = True
    n = 0
    with zipfile.ZipFile(_Out(h.wfile), 'w', zipfile.ZIP_STORED, allowZip64=True, strict_timestamps=False) as z:
        z.write(snap, 'studio.db')
        for p, rel in files:
            try:
                z.write(p, rel)
                n += 1
            except FileNotFoundError:
                continue                                 # gone since the list was made
        z.writestr('move.json', json.dumps({'home': HOME, 'files': n + 1, 'at': now().isoformat(sep=' ')}))
    os.remove(snap)
    sent['at'] = now().strftime('%H:%M')
    event('settings', 'the studio was sent to another main computer')


def bring(address, code):
    """The new main computer: fetches the studio in the background (status says how far it is)."""
    if status['state'] in ('copying', 'checking'):
        raise ValueError('already copying')
    a = re.sub(r'^https?://', '', str(address or '').strip()).strip('/ ')
    if not re.fullmatch(r'[\w.-]+(:\d{2,5})?', a):
        raise ValueError('type the old main computer\'s address, like 192.168.1.20')
    if ':' not in a:
        a += ':8460'
    status.update(state='copying', got=0, total=0, error='')
    threading.Thread(target=_bring, args=(f'http://{a}/api/move/studio?code=' + urllib.parse.quote(re.sub(r"\D", "", code or '')),), name='move', daemon=True).start()
    return status


def _bring(url):
    try:
        shutil.rmtree(IN, ignore_errors=True)
        os.makedirs(IN)
        part = os.path.join(IN, 'studio.zip')
        try:
            r = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=60)
        except urllib.error.HTTPError as e:
            raise ValueError(json.loads(e.read() or b'{}').get('error') or f'error {e.code}')
        except (urllib.error.URLError, OSError):
            raise ValueError('the old main computer does not answer: is Paramount Photographers open there, on the same network?')
        with r, open(part, 'wb') as f:
            status['total'] = int(r.headers.get('X-Total') or 0)
            if shutil.disk_usage(HOME).free < status['total'] * 2 + 500_000_000:
                raise ValueError('this computer does not have enough free space for the studio')
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                f.write(b)
                status['got'] += len(b)
        status['state'] = 'checking'
        data = os.path.join(IN, 'data')
        try:
            with zipfile.ZipFile(part) as z:
                names = z.namelist()
                info = json.loads(z.read('move.json'))
                if any(n.startswith('/') or ':' in n or '..' in n.split('/') for n in names) or len(names) != info['files'] + 1:
                    raise zipfile.BadZipFile('not whole')
                z.extractall(data)                       # checks every file's sum as it goes
        except (zipfile.BadZipFile, KeyError, EOFError, ValueError):
            raise ValueError('the copy did not arrive whole: try again with a new code')
        os.remove(part)
        os.remove(os.path.join(data, 'move.json'))
        turn(data, info['home'], HOME)
        jsave(os.path.join(IN, 'ready.json'), info)
        status['state'] = 'ready'
        log.info('move: the studio is here, %s files', info['files'])
    except Exception as e:
        log.error('move: %s', e)
        status.update(state='error', error=str(e))


def turn(data, old, new):
    """Every stored path inside the old computer's studio folder becomes this computer's."""
    rx = re.compile(r'[\\/]+'.join(re.escape(p) for p in re.split(r'[\\/]+', old.rstrip('\\/'))) + r'(?=[\\/"]|$)', re.I)

    def fix(v, low=False):
        to = new.replace('\\', '\\\\') if v.lstrip()[:1] in ('{', '[') else new
        return rx.sub(lambda m: to.lower() if low else to, v)
    c = sqlite3.connect(os.path.join(data, 'studio.db'))
    if c.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
        raise ValueError('the records did not arrive whole: try again with a new code')
    with c:
        for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
            for col in [r[1] for r in c.execute(f'PRAGMA table_info("{t}")') if (r[2] or '').upper() == 'TEXT']:
                for rid, v in c.execute(f'SELECT rowid, "{col}" FROM "{t}" WHERE "{col}" LIKE ?', ('%' + re.split(r'[\\/]+', old.rstrip('\\/'))[-1] + '%',)).fetchall():
                    if isinstance(v, str) and fix(v) != v:
                        c.execute(f'UPDATE "{t}" SET "{col}"=? WHERE rowid=?', (fix(v, col == 'fp'), rid))
    c.close()

    def walk(v):
        return {k: walk(x) for k, x in v.items()} if isinstance(v, dict) else [walk(x) for x in v] if isinstance(v, list) else rx.sub(lambda m: new, v) if isinstance(v, str) else v
    f = os.path.join(data, 'settings.json')
    if os.path.exists(f):
        jsave(f, walk(jload(f, {}) or {}))


def land():
    """At the start of the server: a studio that came over takes its place. On any trouble everything is put back."""
    if not os.path.exists(os.path.join(IN, 'ready.json')):
        return False
    data, keep, done = os.path.join(IN, 'data'), os.path.join(HOME, 'before-move-' + now().strftime('%Y-%m-%d-%H%M%S')), []
    try:
        os.makedirs(keep)
        coming = set(os.listdir(data)) | {'studio.db', 'studio.db-wal', 'studio.db-shm', 'settings.json', 'secrets.json', 'first-login.txt', 'sessions', 'bills', 'outbox', 'unassigned'}
        for n in os.listdir(HOME):
            if n in coming and n not in STAY and not n.startswith('.'):
                os.rename(os.path.join(HOME, n), os.path.join(keep, n))
                done.append((os.path.join(keep, n), os.path.join(HOME, n)))
        for n in os.listdir(data):
            if n.startswith('.') and os.path.exists(os.path.join(HOME, n)):
                continue
            os.rename(os.path.join(data, n), os.path.join(HOME, n))
            done.append((os.path.join(HOME, n), os.path.join(data, n)))
    except OSError as e:
        for now_at, was in reversed(done):
            os.rename(now_at, was)
        log.error('move: the studio could not take its place (%s): nothing was changed', e)
        return False
    shutil.rmtree(IN, ignore_errors=True)
    for n in ('sessions', 'bills', 'outbox'):
        os.makedirs(os.path.join(HOME, n), exist_ok=True)
    log.info('move: the studio from the other computer is in place; what was here is in %s', keep)
    return True
