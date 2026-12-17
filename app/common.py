"""Paths, settings, secrets, logging and the database for RedPhoto Studio.

Everything the studio creates (photos, the database, bills, print files, logs, keys) lives in HOME, outside the
program folder, so the program can be updated or zipped without carrying a customer photo or a key.
REDPHOTO_HOME=<folder> points everything at another folder (the self test uses a throwaway one).
"""
import copy
import datetime as dt
import hashlib
import hmac
import json
import logging
import logging.handlers
import os
import secrets as _secrets
import sqlite3
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOME = os.environ.get('REDPHOTO_HOME') or os.path.join(os.path.expanduser('~'), 'RedPhotoStudio')
WEB = os.path.join(ROOT, 'web')
MODELS = os.path.join(ROOT, 'models')
TOOLS = os.path.join(ROOT, 'tools')
SESSIONS_DIR = os.path.join(HOME, 'sessions')
BILLS_DIR = os.path.join(HOME, 'bills')
OUTBOX = os.path.join(HOME, 'outbox')
LOG_DIR = os.path.join(HOME, 'logs')
BACKUP_DIR = os.path.join(HOME, 'backups')
for _d in (HOME, SESSIONS_DIR, BILLS_DIR, OUTBOX, LOG_DIR, BACKUP_DIR):
    os.makedirs(_d, exist_ok=True)

SETTINGS_FILE = os.path.join(HOME, 'settings.json')
SECRETS_FILE = os.path.join(HOME, 'secrets.json')
DB_FILE = os.path.join(HOME, 'studio.db')

try:
    sys.stdout.reconfigure(encoding='utf-8'); sys.stderr.reconfigure(encoding='utf-8')
except Exception:
    pass

log = logging.getLogger('studio')
if not log.handlers:
    log.setLevel(logging.INFO)
    _h = logging.handlers.RotatingFileHandler(os.path.join(LOG_DIR, 'redphoto-studio.log'), maxBytes=2_000_000, backupCount=5, encoding='utf-8')
    _h.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(threadName)s %(message)s'))
    log.addHandler(_h)
    _c = logging.StreamHandler(sys.stdout)
    _c.setFormatter(logging.Formatter('%(asctime)s %(message)s', '%H:%M:%S'))
    log.addHandler(_c)


def now():
    return dt.datetime.now().replace(microsecond=0)


def now_s():
    return now().isoformat(sep=' ')


def today_s():
    return dt.date.today().isoformat()


# ---------------------------------------------------------------- settings

PRINT_SIZES = {          # name: (short inches, long inches)
    '6x4': (4.0, 6.0), '5x7': (5.0, 7.0), '6x8': (6.0, 8.0), '8x10': (8.0, 10.0), '8x12': (8.0, 12.0),
    'A4': (8.27, 11.69), '12x18': (12.0, 18.0),
    # Paramount's rate card sizes (17 Dec 2026)
    '6x9': (6.0, 9.0), '6x12': (6.0, 12.0), '6x18': (6.0, 18.0), '10x12': (10.0, 12.0), '12x12': (12.0, 12.0), '12x15': (12.0, 15.0),
    '15x20': (15.0, 20.0), '16x20': (16.0, 20.0), '20x24': (20.0, 24.0), '20x30': (20.0, 30.0), '24x30': (24.0, 30.0), '24x36': (24.0, 36.0),
    '30x40': (30.0, 40.0),
}
PASSPORT_SPECS = {       # name: (width mm, height mm, label)
    '35x45': (35.0, 45.0, 'Passport / visa 35 x 45 mm'),
    '51x51': (51.0, 51.0, 'US visa 2 x 2 inch'),
    '25x35': (25.0, 35.0, 'Stamp size 25 x 35 mm'),
}

def default_shared_root():
    """The studio's shared folders (app/editors.py): C:\\Paramount Studios on the studio's computer, inside the data
    folder for a test copy."""
    appdata = os.environ.get('APPDATA') or ''
    if appdata and os.path.abspath(HOME).lower().startswith(os.path.abspath(appdata).lower()):
        return r'C:\Paramount Studios'
    return os.path.join(HOME, 'Studio folders')


DEFAULTS = {
    'studio': {'name': 'Paramount Photographers', 'address': '', 'phone': '', 'email': '', 'gstin': '', 'currency': '₹', 'logo_on': True},
    'billing': {'prefix': 'RP', 'format': 'year-month', 'tax_rate': 0.0, 'tax_inclusive': True, 'tax_label': 'GST', 'upi_id': '', 'upi_name': '', 'note': ''},
    'stations': [{'id': 1, 'name': 'Studio 1', 'hot_folder': os.path.join(default_shared_root(), '1 Camera', 'Studio 1')}],
    # any job can use any folder (16 Dec 2026): blank = the name in app/editors.py inside root; the camera's is the station's
    'folders': {'root': '', 'edit': '', 'edited': '', 'print': '', 'bank': '', 'customer': '{bill} {name}', 'past': [], 'style': '', 'prefix': 'MG', 'print_by_size': {}},
    # 17 Dec 2026, the owner: payments as one switch in Settings, off and hidden by default (their own billing
    # computers take the money); on, each money part has its own switch
    # 17 Dec 2026, the owner: "remove the entire password thingy": every screen opens with no PIN or password
    'access': {'open': True},
    'money': {'on': False, 'prices': True, 'pay_step': True, 'cashier': True, 'report': True},
    'packages': [
        {'id': 'classic', 'name': 'Classic', 'kind': 'print', 'price': 499, 'photos': 2, 'print_size': '6x4', 'copies': 1, 'digital': True, 'extra_price': 150},
        {'id': 'family', 'name': 'Family', 'kind': 'print', 'price': 1499, 'photos': 5, 'print_size': '8x10', 'copies': 1, 'digital': True, 'extra_price': 200},
        {'id': 'digital', 'name': 'Digital only', 'kind': 'digital', 'price': 299, 'photos': 5, 'digital': True, 'extra_price': 50},
        {'id': 'passport', 'name': 'Passport photos', 'kind': 'passport', 'price': 150, 'photos': 1, 'spec': '35x45', 'sheet_size': '6x4', 'sheets': 1, 'white_background': False, 'digital': True, 'extra_price': 100},
    ],
    'editing': {'look': 'editors', 'file_names': 'bill', 'ai': True, 'model': 'sonnet', 'timeout': 90, 'approve_before_print': False, 'skin_smooth_max': 0.2, 'digital_long_edge': 4000, 'claude_cli': ''},
    'printing': {'mode': 'spooler', 'printer': '', 'hot_folder': '', 'dpi': 300, 'borderless': True, 'paper_names': {}, 'print_to_file_dir': ''},
    'email': {'enabled': False, 'host': 'smtp.gmail.com', 'port': 587, 'security': 'starttls', 'user': '', 'from_email': '', 'from_name': '', 'max_mb': 20},
    'whatsapp': {'mode': 'assisted', 'country_code': '91', 'phone_number_id': '', 'template': 'photos_ready', 'language': 'en', 'api_base': 'https://graph.facebook.com/v23.0', 'dry_run': True},
    'noritsu': {'on': False, 'path': ''},     # final prints also into their Noritsu folder (18 Dec 2026)
    'screen': {'camera_auto': True, 'idle_seconds': 90, 'consent_text': ''},
    'retention_days': 0,
    'port': 8460,
}

_settings_lock = threading.RLock()


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def jload(p, default=None):
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return default


def jsave(p, data):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = f'{p}.{os.getpid()}.{threading.get_ident()}.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


def settings():
    with _settings_lock:
        return _merge(DEFAULTS, jload(SETTINGS_FILE, {}) or {})


def save_settings(new):
    with _settings_lock:
        cur = jload(SETTINGS_FILE, {}) or {}
        jsave(SETTINGS_FILE, _merge(cur, new) if not isinstance(new, type(None)) else cur)
    bump()


def replace_settings_key(key, value):
    """Lists (stations, packages) are replaced whole, not merged."""
    with _settings_lock:
        cur = jload(SETTINGS_FILE, {}) or {}
        cur[key] = value
        jsave(SETTINGS_FILE, cur)
    bump()


def get_secret(name, default=''):
    return (jload(SECRETS_FILE, {}) or {}).get(name, default)


def set_secret(name, value):
    with _settings_lock:
        s = jload(SECRETS_FILE, {}) or {}
        if value:
            s[name] = value
        else:
            s.pop(name, None)
        jsave(SECRETS_FILE, s)


def screen_key(station_id):
    """The secret part of a station's customer screen address, so only the studio's own screen can open it."""
    keys = get_secret('screen_keys', {}) or {}
    k = keys.get(str(station_id))
    if not k:
        k = _secrets.token_urlsafe(9)
        keys[str(station_id)] = k
        set_secret('screen_keys', keys)
    return k


def screen_key_ok(station_id, key):
    keys = get_secret('screen_keys', {}) or {}
    want = keys.get(str(station_id))
    return bool(want and key and hmac.compare_digest(str(want).encode('utf-8'), str(key).encode('utf-8')))


def money_on(part=None, st=None):
    """Is this money part on? Off whenever the Payments switch is off."""
    m = (st or settings()).get('money') or {}
    return bool(m.get('on')) and (part is None or bool(m.get(part, True)))


def package_by_id(pid, st=None):
    for p in (st or settings())['packages']:
        if p.get('id') == pid:
            return dict(p)
    return None


def station_by_id(sid, st=None):
    for s in (st or settings())['stations']:
        if int(s.get('id')) == int(sid):
            return dict(s)
    return None


# ---------------------------------------------------------------- database

SCHEMA = """
CREATE TABLE IF NOT EXISTS stations(id INTEGER PRIMARY KEY, active_session INTEGER, last_import TEXT);
CREATE TABLE IF NOT EXISTS sessions(id INTEGER PRIMARY KEY, station INTEGER, name TEXT, phone TEXT, email TEXT,
  token INTEGER, status TEXT, created_at TEXT, closed_at TEXT);
CREATE TABLE IF NOT EXISTS photos(id INTEGER PRIMARY KEY, session_id INTEGER, station INTEGER, name TEXT, src TEXT,
  orig TEXT, preview TEXT, thumb TEXT, w INTEGER, h INTEGER, picked INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0,
  imported_at TEXT, fp TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY, session_id INTEGER, station INTEGER, package TEXT,
  photo_ids TEXT, status TEXT, bill_no TEXT UNIQUE, subtotal REAL DEFAULT 0, extra_count INTEGER DEFAULT 0,
  extra_amount REAL DEFAULT 0, discount REAL DEFAULT 0, tax REAL DEFAULT 0, total REAL DEFAULT 0, pay_method TEXT,
  paid_amount REAL DEFAULT 0, created_at TEXT, billed_at TEXT, paid_at TEXT, ready_at TEXT, given_at TEXT,
  void_at TEXT, void_reason TEXT, refund_amount REAL DEFAULT 0, refund_method TEXT, error TEXT, notes TEXT);
CREATE TABLE IF NOT EXISTS edits(id INTEGER PRIMARY KEY, order_id INTEGER, photo_id INTEGER, recipe TEXT, auto TEXT,
  source TEXT, flags TEXT, note TEXT, edited TEXT, preview TEXT, version INTEGER DEFAULT 0, updated_at TEXT,
  UNIQUE(order_id, photo_id));
CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, order_id INTEGER, kind TEXT, status TEXT,
  attempts INTEGER DEFAULT 0, error TEXT, created_at TEXT, updated_at TEXT, run_after TEXT, reprint_id INTEGER);
CREATE TABLE IF NOT EXISTS prints(id INTEGER PRIMARY KEY, order_id INTEGER, photo_id INTEGER, file TEXT, size TEXT,
  copies INTEGER DEFAULT 1, status TEXT, reprint_id INTEGER, detail TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS deliveries(id INTEGER PRIMARY KEY, order_id INTEGER, channel TEXT, status TEXT,
  detail TEXT, created_at TEXT, updated_at TEXT, UNIQUE(order_id, channel));
CREATE TABLE IF NOT EXISTS reprints(id INTEGER PRIMARY KEY, order_id INTEGER, photo_ids TEXT, copies INTEGER,
  reason TEXT, amount REAL DEFAULT 0, pay_method TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS counters(name TEXT PRIMARY KEY, value INTEGER);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, t TEXT, order_id INTEGER, session_id INTEGER, kind TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS staff(id INTEGER PRIMARY KEY, name TEXT, roles TEXT, pin_salt TEXT, pin_hash TEXT,
  active INTEGER DEFAULT 1, created_at TEXT, last_seen TEXT, pin_changed_at TEXT);
CREATE TABLE IF NOT EXISTS devices(id INTEGER PRIMARY KEY, token TEXT UNIQUE, name TEXT, home TEXT, alerts INTEGER DEFAULT 1,
  ip TEXT, ua TEXT, created_at TEXT, last_seen TEXT, staff_id INTEGER, page TEXT, order_id INTEGER, signout_at TEXT);
CREATE TABLE IF NOT EXISTS station_log(id INTEGER PRIMARY KEY, station INTEGER, session_id INTEGER, start TEXT, end TEXT);
CREATE TABLE IF NOT EXISTS chat(id INTEGER PRIMARY KEY, uid TEXT UNIQUE, remote_id INTEGER UNIQUE, side TEXT, role TEXT,
  who TEXT, to_agent INTEGER DEFAULT 0, kind TEXT DEFAULT 'chat', text TEXT, t TEXT, sent INTEGER DEFAULT 0,
  seen INTEGER DEFAULT 0, reply_to INTEGER, staff_id INTEGER);
CREATE INDEX IF NOT EXISTS ix_photos_session ON photos(session_id);
CREATE INDEX IF NOT EXISTS ix_station_log ON station_log(station, start);
CREATE INDEX IF NOT EXISTS ix_orders_status ON orders(status);
CREATE INDEX IF NOT EXISTS ix_jobs_status ON jobs(status);
"""

_db_lock = threading.RLock()
_conn = None
_rev = [1]


def bump():
    _rev[0] += 1


def rev():
    return _rev[0]


def conn():
    global _conn
    with _db_lock:
        if _conn is None:
            _conn = sqlite3.connect(DB_FILE, check_same_thread=False, timeout=30, isolation_level=None)
            _conn.row_factory = sqlite3.Row
            _conn.execute('PRAGMA journal_mode=WAL')
            _conn.execute('PRAGMA synchronous=NORMAL')
            _conn.execute('PRAGMA foreign_keys=OFF')
            _conn.executescript(SCHEMA)
            _migrate(_conn)
        return _conn


ADDED_COLUMNS = {
    'events': [('staff_id', 'INTEGER'), ('device_id', 'INTEGER'), ('who', 'TEXT')],
    'orders': [('version', 'INTEGER DEFAULT 1'), ('billed_by', 'TEXT'), ('paid_by', 'TEXT'), ('paid_by_id', 'INTEGER'),
               ('approved_by', 'TEXT'), ('given_by', 'TEXT'), ('void_by', 'TEXT'), ('approved_code', 'TEXT'),
               ('pay_claim', 'TEXT'), ('pay_claim_at', 'TEXT'), ('taken_by', 'TEXT'), ('items', 'TEXT'), ('pay_split', 'TEXT'), ('bill_note', 'TEXT'), ('pay_log', 'TEXT')],
    'reprints': [('made_by', 'TEXT')],
    'prints': [('pkg', 'TEXT')],          # which of the chosen packages the print is for (NULL: the main one)
    'sessions': [('made_by', 'TEXT'), ('dob', 'TEXT'), ('id_no', 'TEXT')],
    'staff': [('code', 'TEXT')],
    'photos': [('sha', 'TEXT'), ('shot_at', 'TEXT'), ('via', 'TEXT')],
    'edits': [('photo_no', 'TEXT')],
    'devices': [('station', 'INTEGER')],
}


def _migrate(c):
    for table, cols in ADDED_COLUMNS.items():
        have = {r[1] for r in c.execute(f'PRAGMA table_info({table})').fetchall()}
        for name, kind in cols:
            if name not in have:
                c.execute(f'ALTER TABLE {table} ADD COLUMN {name} {kind}')
    c.execute('CREATE INDEX IF NOT EXISTS ix_photos_sha ON photos(sha)')


def q(sql, args=()):
    with _db_lock:
        return [dict(r) for r in conn().execute(sql, args).fetchall()]


def q1(sql, args=()):
    r = q(sql, args)
    return r[0] if r else None


def x(sql, args=(), quiet=False):
    """One write. Returns lastrowid. The screens are told (bump) only when a row really changed, and never for a
    quiet write (a computer's heartbeat): every bump makes every open screen load and draw itself again."""
    with _db_lock:
        cur = conn().execute(sql, args)
        if not quiet and cur.rowcount != 0:
            bump()
        return cur.lastrowid


class tx:
    """with tx() as c: several writes in one transaction (bill numbers, payments)."""
    def __enter__(self):
        _db_lock.acquire()
        try:
            self.c = conn()
            self.c.execute('BEGIN IMMEDIATE')
            self.n = self.c.total_changes
        except Exception:
            _db_lock.release()
            raise
        return self.c

    def __exit__(self, et, ev, tb):
        try:
            if et:
                self.c.execute('ROLLBACK')
            else:
                try:
                    changed = self.c.total_changes != self.n
                    self.c.execute('COMMIT')
                    # a transaction that wrote nothing (the job runners look for work every 0.7 s) is no change:
                    # telling the screens made each of them draw itself again every 1.5 s, which wiped what the
                    # cashier was typing (bill book number, discount), 7 Dec 2026
                    if changed:
                        bump()
                except Exception:
                    try:
                        self.c.execute('ROLLBACK')
                    except Exception:
                        pass
                    raise
        finally:
            _db_lock.release()
        return False


def next_counter(c, name):
    """Inside tx(): the next number of a named counter (bill numbers, tokens)."""
    row = c.execute('SELECT value FROM counters WHERE name=?', (name,)).fetchone()
    v = (row[0] if row else 0) + 1
    c.execute('INSERT INTO counters(name, value) VALUES(?, ?) ON CONFLICT(name) DO UPDATE SET value=excluded.value', (name, v))
    return v


def event(kind, text, order_id=None, session_id=None):
    """The record of what happened, with who did it and on which computer (hub time)."""
    from . import staff
    sid, did, who = staff.who()
    x('INSERT INTO events(t, order_id, session_id, kind, text, staff_id, device_id, who) VALUES(?,?,?,?,?,?,?,?)',
      (now_s(), order_id, session_id, kind, text, sid, did, who or None))
    log.info('%s %s%s%s', kind, f'order {order_id}: ' if order_id else '', text, f' [{who}]' if who else '')


def jl(s, default=None):
    try:
        return json.loads(s) if s else default
    except Exception:
        return default


def session_dir(session_id, *parts):
    p = os.path.join(SESSIONS_DIR, str(session_id), *parts)
    os.makedirs(p if not os.path.splitext(p)[1] else os.path.dirname(p), exist_ok=True)
    return p


def money(v):
    st = settings()
    v = float(v or 0)
    return f"{st['studio']['currency']}{v:,.0f}" if abs(v - round(v)) < 0.005 else f"{st['studio']['currency']}{v:,.2f}"
