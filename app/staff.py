"""People and computers: staff sign ins with roles, the computers they use, and who did what.

Each person has a name, their own PIN (the PIN alone says who it is, so PINs are unique) and one or more roles. A role
opens some areas of the system; the server checks the area on every request.

Each browser gets a long lived computer cookie (sfd). A sign in (sf cookie) names the person and the computer, and a
computer that is signed out in Settings drops every sign in made on it before that moment.
"""
import re
import datetime as dt
import hashlib
import hmac
import os
import secrets as _secrets
import threading

from .common import HOME, get_secret, log, now, now_s, q, q1, set_secret, tx, x

ROLES = {'owner': 'Owner', 'manager': 'Manager', 'photographer': 'Photographer', 'cashier': 'Cashier', 'editor': 'Editor'}
AREAS = {
    'owner': {'today', 'desk', 'cashier', 'agent', 'pickup', 'report', 'refund', 'settings', 'staff'},
    'manager': {'today', 'desk', 'cashier', 'agent', 'pickup', 'report', 'refund', 'settings'},
    'photographer': {'today', 'desk'},
    'cashier': {'today', 'cashier', 'pickup', 'report'},
    'editor': {'today', 'agent', 'pickup'},
}
HOMES = {'today': '/', 'desk': '/desk', 'cashier': '/cashier', 'agent': '/agent', 'pickup': '/pickup', 'screen': '/screen'}
# a computer's job in the studio (7 Dec 2026, the owner: three PCs linked, the job of each switched at once from Admin)
JOBS = {'screen': 'Customer screen', 'cashier': 'Cashier', 'desk': 'Photos (adds the photos)', 'agent': 'Editor', 'pickup': 'Printing and pickup', '': 'Admin only'}
SIGN_IN_DAYS = 14
ONLINE_SECONDS = 25

current = threading.local()        # set by the web server for each request: .staff, .device


def who():
    s = getattr(current, 'staff', None)
    d = getattr(current, 'device', None)
    return (s or {}).get('id'), (d or {}).get('id'), ((s or {}).get('name') or '') + (f" on {d['name']}" if d and d.get('name') else '')


def roles_of(s):
    return [r for r in (s.get('roles') or '').split(',') if r in ROLES]


# 17 Dec 2026, the owner: "remove the pin system from secondary systems". A computer that Admin has given a job
# (Settings, Computers in the studio) opens that job's screens with no PIN; Admin still needs the admin password.
JOB_AREAS = {'cashier': {'today', 'cashier', 'pickup'}, 'agent': {'today', 'agent', 'pickup'}, 'desk': {'today', 'desk'},
             'pickup': {'today', 'pickup'}}


def by_job(device):
    """The computer itself as the one working, when Admin has given it a job; else None (the PIN is asked)."""
    job = (device or {}).get('home') or ''
    if job not in JOB_AREAS:
        return None
    return {'id': None, 'name': device.get('name') or JOBS[job], 'roles': '', 'active': 1, 'last_seen': None, 'code': '',
            'job': job, '_areas': JOB_AREAS[job]}


def areas(s):
    if s.get('_areas') is not None:
        return set(s['_areas'])
    out = set()
    for r in roles_of(s):
        out |= AREAS[r]
    return out


def _hash(pin, salt):
    return hashlib.pbkdf2_hmac('sha256', str(pin).encode(), salt.encode(), 60_000).hex()


def _check_pin_format(pin):
    pin = str(pin or '')
    if not (pin.isdigit() and 4 <= len(pin) <= 8):
        raise ValueError('a PIN is 4 to 8 digits')
    return pin


# ---------------------------------------------------------------- staff

def ensure_owner():
    """First start: an Owner account. An older single shared PIN becomes the Owner's PIN."""
    if q1('SELECT id FROM staff LIMIT 1'):
        return None
    salt, h = get_secret('pin_salt'), get_secret('pin_hash')
    pin = None
    if not (salt and h):
        pin = os.environ.get('REDPHOTO_PIN') or f'{_secrets.randbelow(900000) + 100000}'
        salt = _secrets.token_hex(8)
        h = _hash(pin, salt)
        with open(os.path.join(HOME, 'first-login.txt'), 'w', encoding='utf-8') as f:
            f.write(f'RedPhoto Studio owner PIN: {pin}\nAdd your staff in Settings, Staff. Delete this file after you note the PIN.\n')
    else:
        h = '120k:' + h                     # an older PIN, hashed the older way
    x('INSERT INTO staff(name, roles, pin_salt, pin_hash, active, created_at) VALUES(?,?,?,?,1,?)', ('Owner', 'owner', salt, h, now_s()))
    if not get_secret('cookie_key'):
        set_secret('cookie_key', _secrets.token_hex(16))
    return pin


def _matches(row, pin):
    h = row['pin_hash'] or ''
    if h.startswith('120k:'):
        cand = hashlib.pbkdf2_hmac('sha256', str(pin).encode(), row['pin_salt'].encode(), 120_000).hex()
        return hmac.compare_digest(cand, h[5:])
    return hmac.compare_digest(_hash(pin, row['pin_salt']), h)


def find_by_pin(pin):
    for row in q('SELECT * FROM staff WHERE active=1'):
        if _matches(row, pin):
            return row
    return None


def _pin_free(pin, except_id=None):
    for row in q('SELECT * FROM staff WHERE active=1'):
        if row['id'] != except_id and _matches(row, pin):
            return False
    return True


def code_of(s):
    """The person's editor code for file names (Settings, Staff), else their initials in small letters."""
    c = re.sub(r'[^A-Za-z0-9]', '', (s or {}).get('code') or '')
    return c or ''.join(w[0] for w in ((s or {}).get('name') or '').split() if w).lower()


def staff_json(s):
    return {'id': s['id'], 'name': s['name'], 'roles': roles_of(s), 'active': bool(s['active']), 'last_seen': s.get('last_seen'),
            'code': s.get('code') or '',
            'areas': sorted(areas(s))}


def list_staff():
    return [staff_json(s) for s in q('SELECT * FROM staff ORDER BY active DESC, name')]


def save_staff(b):
    """Adds or changes a person. b: id (to change), name, roles, pin (to set), active."""
    sid = int(b.get('id') or 0)
    name = (b.get('name') or '').strip()[:40]
    roles = [r for r in (b.get('roles') or []) if r in ROLES]
    if not name:
        raise ValueError('type the person\'s name')
    if not roles:
        raise ValueError('choose at least one role')
    pin = b.get('pin')
    old = q1('SELECT * FROM staff WHERE id=?', (sid,)) if sid else None
    if sid and not old:
        raise ValueError('no such person')
    if pin:
        pin = _check_pin_format(pin)
        if set(roles) & {'owner', 'manager'} and len(pin) < 6:
            raise ValueError('owners and managers need a PIN of 6 to 8 digits')
        if not _pin_free(pin, sid or None):
            raise ValueError('someone else already uses that PIN')
    elif not old:
        raise ValueError('give the new person a PIN')
    active = 1 if b.get('active', True) else 0
    code = re.sub(r'[^A-Za-z0-9]', '', str(b.get('code') or ''))[:6]
    with tx() as c:
        if old:
            owners_left = c.execute("SELECT COUNT(*) FROM staff WHERE active=1 AND roles LIKE '%owner%' AND id != ?", (sid,)).fetchone()[0]
            if 'owner' in roles_of(old) and ('owner' not in roles or not active) and owners_left == 0:
                raise ValueError('keep at least one active owner')
            c.execute('UPDATE staff SET name=?, roles=?, active=?, code=? WHERE id=?', (name, ','.join(roles), active, code, sid))
            if pin:
                salt = _secrets.token_hex(8)
                c.execute('UPDATE staff SET pin_salt=?, pin_hash=?, pin_changed_at=? WHERE id=?', (salt, _hash(pin, salt), now_s(), sid))
            if not active or pin:
                c.execute('UPDATE staff SET pin_changed_at=? WHERE id=?', (now_s(), sid))     # signs them out everywhere
        else:
            salt = _secrets.token_hex(8)
            cur = c.execute('INSERT INTO staff(name, roles, pin_salt, pin_hash, active, created_at, code) VALUES(?,?,?,?,1,?,?)',
                            (name, ','.join(roles), salt, _hash(pin, salt), now_s(), code))
            sid = cur.lastrowid
    return sid


def change_own_pin(staff_id, old, new):
    s = q1('SELECT * FROM staff WHERE id=?', (staff_id,))
    if not s or not _matches(s, old):
        raise ValueError('the current PIN is wrong')
    new = _check_pin_format(new)
    if set(roles_of(s)) & {'owner', 'manager'} and len(new) < 6:
        raise ValueError('owners and managers need a PIN of 6 to 8 digits')
    if not _pin_free(new, staff_id):
        raise ValueError('someone else already uses that PIN')
    salt = _secrets.token_hex(8)
    x('UPDATE staff SET pin_salt=?, pin_hash=?, pin_changed_at=? WHERE id=?', (salt, _hash(new, salt), now_s(), staff_id))


# ---------------------------------------------------------------- computers

def _token_hash(t):
    return hashlib.sha256(('sfd|' + t).encode()).hexdigest()


def device_for(token, ip='', ua='', create=True):
    """The computer behind a device cookie, made on first sight. Returns (row, token)."""
    if token:
        d = q1('SELECT * FROM devices WHERE token=?', (_token_hash(token),))
        if d:
            return d, token
    if not create:
        return None, None
    token = _secrets.token_urlsafe(24)
    did = x('INSERT INTO devices(token, name, home, alerts, ip, ua, created_at, last_seen) VALUES(?,?,?,?,?,?,?,?)',
            (_token_hash(token), '', '', 1, ip, (ua or '')[:200], now_s(), now_s()))
    return q1('SELECT * FROM devices WHERE id=?', (did,)), token


def hello(device, staff, ip, page, order_id):
    """A computer's heartbeat (every 8 s). The screens are told only when what they show changed: who is on this
    computer, which page, which order it has open ("Also open on ..."). The time alone is a quiet write."""
    sid, pg, oid = staff['id'] if staff else None, (page or '')[:40], int(order_id) if order_id else None
    same = (device.get('staff_id'), device.get('page') or '', device.get('order_id')) == (sid, pg, oid)
    x('UPDATE devices SET last_seen=?, ip=?, staff_id=?, page=?, order_id=? WHERE id=?',
      (now_s(), ip, sid, pg, oid, device['id']), quiet=same)
    if staff:
        x('UPDATE staff SET last_seen=? WHERE id=?', (now_s(), staff['id']), quiet=True)


def online_cut():
    return (dt.datetime.now() - dt.timedelta(seconds=ONLINE_SECONDS)).replace(microsecond=0).isoformat(sep=' ')


def list_devices():
    cut = online_cut()
    out = []
    week = (now() - dt.timedelta(days=7)).strftime('%Y-%m-%d %H:%M:%S')
    for d in q('SELECT d.*, s.name staff_name FROM devices d LEFT JOIN staff s ON s.id=d.staff_id WHERE d.name != "" OR d.staff_id IS NOT NULL '
               'OR d.home != "" OR d.last_seen >= ? ORDER BY d.last_seen DESC', (week,)):
        out.append({'id': d['id'], 'name': d['name'] or f"New computer ({d['ip'] or '?'})", 'home': d['home'], 'ip': d['ip'], 'staff': d['staff_name'],
                    'station': d.get('station'), 'job': JOBS.get(d['home'] or '', d['home']),
                    'page': d['page'], 'last_seen': d['last_seen'], 'online': (d['last_seen'] or '') >= cut, 'alerts': bool(d['alerts'])})
    return out


def open_elsewhere(order_id, my_device_id):
    """Other computers that have this order open right now: 'Cashier 2 (Asha)'."""
    rows = q('SELECT d.name, s.name staff FROM devices d LEFT JOIN staff s ON s.id=d.staff_id WHERE d.order_id=? AND d.id != ? AND d.last_seen >= ?',
             (order_id, my_device_id or 0, online_cut()))
    return [f"{r['name'] or 'another computer'}" + (f" ({r['staff']})" if r['staff'] else '') for r in rows]


# ---------------------------------------------------------------- the admin portal (7 Dec 2026)
# The owner: "on the right side, make the admin portal ... logged in using a password ... they can access the admin
# portal using this only". The five steps are the studio's main screen; End of day, Settings, staff and support sit
# in the admin portal, which opens on this computer for ADMIN_MINUTES after the admin password. Until a password is
# set (Admin, Settings), the PIN of an owner or a manager opens it.

ADMIN_AREAS = {'settings', 'report', 'staff'}
ADMIN_MINUTES = 30


def admin_password_set():
    return bool(get_secret('admin_password'))


def admin_password_ok(pw):
    pw = str(pw or '')
    saved = get_secret('admin_password')
    if saved:
        salt, want = saved.split('$', 1)
        return hmac.compare_digest(hashlib.pbkdf2_hmac('sha256', pw.encode(), salt.encode(), 120_000).hex(), want)
    s = find_by_pin(pw) if pw.isdigit() else None
    return bool(s and set(roles_of(s)) & {'owner', 'manager'})


def set_admin_password(pw):
    pw = str(pw or '')
    if len(pw) < 6:
        raise ValueError('the admin password needs at least 6 characters')
    salt = _secrets.token_hex(8)
    set_secret('admin_password', salt + '$' + hashlib.pbkdf2_hmac('sha256', pw.encode(), salt.encode(), 120_000).hex())
    set_secret('admin_changed_at', str(int(dt.datetime.now().timestamp())))


def make_admin(device_id):
    key = get_secret('cookie_key') or ''
    body = f'adm.{device_id}.{int(dt.datetime.now().timestamp())}'
    return body + '.' + hmac.new(key.encode(), body.encode(), 'sha256').hexdigest()[:32]


def admin_ok(val, device):
    """The admin portal is open on this computer: a signed admin cookie for this computer, under ADMIN_MINUTES old
    and newer than the last password change."""
    try:
        tag, did, t, sig = (val or '').split('.')
        key = get_secret('cookie_key') or ''
        body = f'{tag}.{did}.{t}'
        if tag != 'adm' or not key or not hmac.compare_digest(hmac.new(key.encode(), body.encode(), 'sha256').hexdigest()[:32], sig):
            return False
        if not device or int(did) != device['id']:
            return False
        if dt.datetime.now().timestamp() - int(t) > ADMIN_MINUTES * 60:
            return False
        return int(t) >= int(get_secret('admin_changed_at') or 0)
    except Exception:
        return False


def screen_areas(s, admin):
    """What this person can open now: their role, without the admin areas unless the portal is open."""
    a = set(areas(s or {})) - ADMIN_AREAS
    return a | ADMIN_AREAS if admin else a


# ---------------------------------------------------------------- sign in cookies

def make_cookie(staff_id, device_id):
    key = get_secret('cookie_key')
    if not key:
        key = _secrets.token_hex(16)
        set_secret('cookie_key', key)
    body = f'{staff_id}.{device_id}.{int(dt.datetime.now().timestamp())}'
    return body + '.' + hmac.new(key.encode(), body.encode(), 'sha256').hexdigest()[:32]


def check_cookie(val, device):
    """The signed in person for this request, or None. The sign in must belong to this computer, be under 14 days old,
    and be newer than the person's last PIN change and the computer's last sign out."""
    try:
        sid, did, t, sig = val.split('.')
        key = get_secret('cookie_key')
        if not key:
            return None
        body = f'{sid}.{did}.{t}'
        if not hmac.compare_digest(hmac.new(key.encode(), body.encode(), 'sha256').hexdigest()[:32], sig):
            return None
        if not device or int(did) != device['id']:
            return None
        made = dt.datetime.fromtimestamp(int(t))
        if dt.datetime.now() - made > dt.timedelta(days=SIGN_IN_DAYS):
            return None
        s = q1('SELECT * FROM staff WHERE id=? AND active=1', (int(sid),))
        if not s:
            return None
        made_s = made.replace(microsecond=0).isoformat(sep=' ')
        if (s.get('pin_changed_at') or '') > made_s or (device.get('signout_at') or '') > made_s:
            return None
        return s
    except Exception:
        return None
