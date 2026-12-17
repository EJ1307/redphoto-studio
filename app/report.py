"""What the desktop app sends to its makers' tracker (desktop/tracker.cjs, 6 Dec 2026, the owner: "we need a logger
so we know everything is working ... What all is happening in the app, I should know").

The desktop app reads it from this server on this computer only (web.py /api/desktop/*, with the key it gave the
server when it started it). It holds: the studio's activity lines since the last report (the events table: who did
what, with the bill number), error lines from the log, and a picture of now (the day's numbers, the work in the queue,
the system check, the computers signed in). Never photos, customer names, phone numbers, email addresses or keys:
they are blanked here, and again at the tracker.
"""
import collections
import logging
import os
import re
import sqlite3
import threading
import time
import traceback
import uuid

from .common import BACKUP_DIR, DB_FILE, log, now_s, q, q1, settings, today_s

BOOT = uuid.uuid4().hex[:12]      # a new one each start: the error line numbers start again

# ---------------------------------------------------------------- blanking

_KEYS = [re.compile(p) for p in (r'\bEAA[A-Za-z0-9]{30,}', r'\bAIza[0-9A-Za-z_-]{30,}', r'\bgithub_pat_[A-Za-z0-9_]{20,}',
                                  r'\bgh[pousr]_[A-Za-z0-9]{20,}', r'\bsk-(?:ant-)?[A-Za-z0-9_-]{20,}')]
_BEARER = re.compile(r'(Bearer\s+)[A-Za-z0-9._-]{20,}')
_EMAIL = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
_PHONE = re.compile(r'(?<![A-Za-z0-9])\+?\d[\d \-]{8,}\d(?![A-Za-z0-9])')


def _phone(m):
    s = m.group(0)
    if re.match(r'\d{4}-\d\d-\d\d', s) or len(re.findall(r'\d', s)) < 10:   # a date and time, or a short number
        return s
    return '[hidden]'


def scrub(text):
    """Keys, email addresses and phone numbers out of a line."""
    t = str(text or '')
    for r in _KEYS:
        t = r.sub('[hidden]', t)
    t = _BEARER.sub(r'\1[hidden]', t)
    t = _EMAIL.sub('[hidden]', t)
    return _PHONE.sub(_phone, t)


_CUSTOMER = re.compile(r'^.*? started on station')


def _line(e):
    """One activity line as the tracker gets it: the customer's name never leaves the studio."""
    text = e.get('text') or ''
    if e.get('kind') == 'customer':
        text = _CUSTOMER.sub('a customer started on station', text)
        if ':' in text:                   # "<name>: something": keep the something only
            text = 'a customer:' + text.split(':', 1)[1]
    return {'seq': e['id'], 't': e.get('t') or '', 'kind': e.get('kind') or '', 'text': scrub(text)[:400],
            'bill': e.get('bill_no') or '', 'who': e.get('who') or ''}


# ---------------------------------------------------------------- error lines, numbered, kept in memory

class _Errors(logging.Handler):
    def __init__(self):
        super().__init__(logging.ERROR)
        self.lines = collections.deque(maxlen=300)
        self.n = 0
        self.lock_ = threading.Lock()

    def emit(self, record):
        try:
            text = record.getMessage()
            if record.exc_info:
                text += '\n' + ''.join(traceback.format_exception(*record.exc_info))[-2500:]
            with self.lock_:
                self.n += 1
                self.lines.append({'n': self.n, 't': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(record.created)),
                                   'text': scrub(f'{record.levelname} {record.threadName}: {text}')[:2500]})
        except Exception:
            pass


ERRORS = _Errors()
log.addHandler(ERRORS)


def errors_since(n):
    with ERRORS.lock_:
        return [e for e in ERRORS.lines if e['n'] > n]


# ---------------------------------------------------------------- the picture of now

_health = {'at': 0.0, 'checks': []}


def _checks():
    """The system check (Settings), at most every 10 minutes: the printer list asks Windows, which takes a moment."""
    if time.time() - _health['at'] > 600 or not _health['checks']:
        try:
            from . import web
            _health['checks'] = [{'name': c['name'], 'ok': bool(c['ok']), 'text': scrub(c['text'])[:200]} for c in web.health_checks()]
        except Exception as e:
            _health['checks'] = [{'name': 'System check', 'ok': False, 'text': f'could not run: {e}'[:200]}]
        _health['at'] = time.time()
    return _health['checks']


def snapshot():
    st = settings()
    day = today_s()
    o = q1("""SELECT COUNT(*) orders, SUM(billed_at IS NOT NULL) billed, SUM(paid_at IS NOT NULL) paid,
              SUM(CASE WHEN paid_at IS NOT NULL AND status != 'void' THEN total ELSE 0 END) paid_total,
              SUM(status='void') voids, SUM(given_at IS NOT NULL) given FROM orders WHERE substr(created_at,1,10)=?""", (day,)) or {}
    ev = {r['kind']: r['n'] for r in q("SELECT kind, COUNT(*) n FROM events WHERE substr(t,1,10)=? GROUP BY kind", (day,))}
    sent = q1("SELECT COUNT(*) n FROM deliveries WHERE status='sent' AND substr(updated_at,1,10)=?", (day,)) or {}
    prints = q1("SELECT COALESCE(SUM(copies),0) n FROM prints WHERE status='sent' AND substr(updated_at,1,10)=?", (day,)) or {}
    qu = {r['status']: r['n'] for r in q("SELECT status, COUNT(*) n FROM orders WHERE status IN ('paid','editing','review','printing','sending','ready') GROUP BY status")}
    stuck = q1("SELECT COUNT(DISTINCT order_id) n FROM jobs WHERE status IN ('failed','waiting')") or {}
    unknown = q1("SELECT COUNT(*) n FROM prints WHERE status='unknown'") or {}
    comps = q("""SELECT d.name, d.page, d.last_seen, s.name who FROM devices d LEFT JOIN staff s ON s.id=d.staff_id
                 WHERE d.last_seen >= datetime('now', 'localtime', '-10 minutes') AND d.signout_at IS NULL ORDER BY d.last_seen DESC LIMIT 20""")
    return {
        'studio': st['studio'].get('name') or '', 'currency': st['studio'].get('currency') or '',
        'day': {'date': day, 'customers': (q1("SELECT COUNT(*) n FROM sessions WHERE substr(created_at,1,10)=?", (day,)) or {}).get('n', 0),
                'orders': o.get('orders') or 0, 'billed': o.get('billed') or 0, 'paid': o.get('paid') or 0,
                'paid_total': round(float(o.get('paid_total') or 0), 2), 'voids': o.get('voids') or 0, 'given': o.get('given') or 0,
                'edits': (q1("SELECT COUNT(*) n FROM edits WHERE substr(updated_at,1,10)=?", (day,)) or {}).get('n', 0), 'prints': prints.get('n') or 0, 'sent': sent.get('n') or 0, 'failed': ev.get('failed', 0)},
        'queue': {'editing': (qu.get('paid') or 0) + (qu.get('editing') or 0), 'review': qu.get('review') or 0, 'printing': qu.get('printing') or 0,
                  'sending': qu.get('sending') or 0, 'ready': qu.get('ready') or 0, 'stuck': stuck.get('n') or 0, 'prints_unknown': unknown.get('n') or 0},
        'checks': _checks(),
        'computers': [{'name': c['name'] or '', 'who': c['who'] or '', 'page': c['page'] or '', 'seen': c['last_seen'] or ''} for c in comps],
        'editing': {'look': st['editing'].get('look'), 'agent': bool(st['editing'].get('ai'))},
        'print_mode': st['printing'].get('mode'), 'whatsapp': st['whatsapp'].get('mode'), 'email': bool(st['email'].get('enabled')),
        'server': {'up': True, 'boot': BOOT, 'pid': os.getpid()},
    }


def report(since=0, esince=0, boot='', limit=200):
    """New activity lines after `since` (the events table's id), new error lines after `esince` (this start's
    numbers; a different `boot` means the server started again, so all of them), and the picture of now."""
    since = max(0, int(since or 0))
    if boot != BOOT:
        esince = 0
    rows = q("""SELECT e.id, e.t, e.kind, e.text, e.who, o.bill_no FROM events e LEFT JOIN orders o ON o.id=e.order_id
                WHERE e.id > ? ORDER BY e.id LIMIT ?""", (since, int(limit)))
    top = q1('SELECT MAX(id) n FROM events') or {}
    from . import support
    return {'boot': BOOT, 'events': [_line(e) for e in rows], 'more': bool(rows) and rows[-1]['id'] < (top.get('n') or 0),
            'last': top.get('n') or 0, 'errors': errors_since(int(esince or 0)), 'snapshot': snapshot(), 'time': now_s(),
            'chat': support.outbox()}


def busy():
    """For an update: is a print or a send under way (never cut one off), and how long since anyone did anything."""
    run = {r['kind']: r['n'] for r in q("SELECT kind, COUNT(*) n FROM jobs WHERE status='running' GROUP BY kind")}
    newest = (q1('SELECT MAX(t) t FROM events') or {}).get('t') or ''     # staff actions (open screens say hello all the time)
    idle = None
    if newest:
        try:
            idle = int((time.mktime(time.strptime(now_s(), '%Y-%m-%d %H:%M:%S')) - time.mktime(time.strptime(newest[:19], '%Y-%m-%d %H:%M:%S'))) // 60)
        except Exception:
            idle = None
    return {'printing': run.get('print', 0) + run.get('deliver', 0), 'editing': run.get('edit', 0), 'idle_min': idle}


def backup(tag):
    """A copy of the database before an update (backups\\studio-before-<version>-<date>.db, the last three kept)."""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    tag = re.sub(r'[^0-9A-Za-z.]', '', str(tag or 'update'))[:20] or 'update'
    dest = os.path.join(BACKUP_DIR, f'studio-before-{tag}-{today_s()}.db')
    src = sqlite3.connect(DB_FILE)
    dst = sqlite3.connect(dest + '.part')
    with dst:
        src.backup(dst)
    dst.close()
    src.close()
    os.replace(dest + '.part', dest)
    old = sorted((f for f in os.listdir(BACKUP_DIR) if f.startswith('studio-before-') and f.endswith('.db')),
                 key=lambda f: os.path.getmtime(os.path.join(BACKUP_DIR, f)))
    for f in old[:-3]:
        try:
            os.remove(os.path.join(BACKUP_DIR, f))
        except OSError:
            pass
    log.info('backup before the update: %s', dest)
    return dest
