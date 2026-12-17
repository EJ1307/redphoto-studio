"""The local web server on the hub PC: every screen in the studio is a browser page on this PC's address, so every
computer in the studio works on the same customers, live.

Open without a PIN: /screen?s=<station>&k=<key> (the customer screen, only its own station's current customer) and
the camera link upload (its own key). Everything else needs a staff sign in, and each screen needs the right role.
"""
import hashlib
import json
import mimetypes
import os
import re
import shutil
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import datetime as dt
import secrets as _secrets
import socket
import uuid

from . import agent, billing, delivery, imaging, jobs, printing, staff, studio, watcher
from .common import (BACKUP_DIR, HOME, LOG_DIR, PASSPORT_SPECS, PRINT_SIZES, WEB, event, get_secret, jl, log, next_counter,
                     now, now_s, package_by_id, q, q1, replace_settings_key, rev, save_settings, screen_key, screen_key_ok,
                     session_dir, set_secret, settings, station_by_id, today_s, tx, x)

PAGES = {'/': 'home.html', '/screen': 'screen.html', '/desk': 'desk.html', '/cashier': 'cashier.html', '/agent': 'editing.html',
         '/pickup': 'pickup.html', '/settings': 'settings.html', '/login': 'login.html', '/report': 'report.html',
         '/support': 'support.html', '/admin': 'admin.html', '/photos': 'photos.html'}
ADMIN_PAGES = {'/settings', '/report', '/support'}      # the admin portal: open only after the admin password
OPEN_PAGES = {'/screen', '/login', '/admin'}
ROUTES = []
_fails = {'n': 0, 'until': 0.0}
WATCHER = None          # set by server.py, for the health page


PAGE_AREAS = {'/': 'today', '/desk': 'desk', '/cashier': 'cashier', '/agent': 'agent', '/pickup': 'pickup',
              '/settings': 'settings', '/report': 'report', '/photos': 'desk'}
UPLOAD_MAX = 250 * 1024 * 1024


def route(method, pattern, auth=True, area=None, raw=False):
    """area: the role area this needs (see staff.AREAS). raw: the handler reads the request body itself (uploads)."""
    def deco(fn):
        ROUTES.append((method, re.compile('^' + pattern + '$'), fn, auth, area, raw))
        return fn
    return deco


def need(h, *areas_):
    """Refuses unless the signed in person has one of these areas."""
    mine = staff.screen_areas(h.staff(), h.admin())
    if not any(a in mine for a in areas_):
        raise PermissionError('your role cannot do this; ask the owner or a manager')


def _fresh(order, b):
    """Stale write guard: the screen sends the order's version; a newer one means someone else changed it."""
    v = b.get('version')
    if v is not None and int(v) != int(order.get('version') or 1):
        last = q1('SELECT who FROM events WHERE order_id=? AND who IS NOT NULL ORDER BY id DESC LIMIT 1', (order['id'],))
        raise ValueError(f"this order was just changed{' by ' + last['who'] if last and last['who'] else ''}; it has been reloaded")


class Raw:
    def __init__(self, data, ctype, headers=None, status=200):
        self.data, self.ctype, self.headers, self.status = data, ctype, headers or {}, status


SENT = object()


class FileResp:
    def __init__(self, path, ctype=None, cache=0, download=None):
        self.path, self.ctype, self.cache, self.download = path, ctype, cache, download


# ---------------------------------------------------------------- shapes

def _pkg_label(p):
    cur = settings()['studio']['currency']
    if p.get('kind') == 'invoice':                   # a custom invoice from the Customers page (no photos)
        return 'Invoice'
    if p.get('kind') == 'passport':
        spec = PASSPORT_SPECS.get(p.get('spec', '35x45'), (0, 0, 'Passport'))[2]
        return f"{spec}, {p.get('sheets', 1)} sheet{'s' if int(p.get('sheets', 1)) > 1 else ''}" + (', digital copy' if p.get('digital') else '')
    if p.get('kind') == 'digital':
        return f"{p.get('photos')} edited photo{'' if int(p.get('photos') or 0) == 1 else 's'}, digital"
    extra = f", {p.get('copies')} copies each" if int(p.get('copies') or 1) > 1 else ''
    return f"{p.get('photos')} photo{'' if int(p.get('photos') or 0) == 1 else 's'}, {p.get('print_size')} prints{extra}" + (' + digital' if p.get('digital') else '')


def pkg_json(p):
    d = dict(p)
    d['label'] = _pkg_label(p)
    return d


def photo_json(p, station=None):
    base = f"/media/s/{station}/{p['id']}" if station else f"/media/p/{p['id']}"
    tail = f"?k={screen_key(station)}" if station else ''
    return {'id': p['id'], 'name': p['name'], 'w': p['w'], 'h': p['h'], 'picked': bool(p['picked']), 'hidden': bool(p['hidden']),
            'thumb': base + '/thumb' + tail, 'preview': base + '/preview' + tail, 'session_id': p['session_id'], 'imported_at': p['imported_at']}


def session_json(s, counts=True):
    if not s:
        return None
    d = {k: s[k] for k in ('id', 'station', 'name', 'phone', 'email', 'token', 'status', 'created_at')}
    d['dob'] = s.get('dob')
    if counts:
        c = q1('SELECT COUNT(*) n, SUM(picked) k FROM photos WHERE session_id=? AND hidden=0', (s['id'],))
        d['photos'] = c['n'] or 0
        d['picked'] = c['k'] or 0
        o = q1("SELECT id, status, bill_no FROM orders WHERE session_id=? AND status!='void' ORDER BY id DESC LIMIT 1", (s['id'],))
        d['order'] = o
    return d


ORDER_FIELDS = ('id', 'session_id', 'station', 'status', 'bill_no', 'subtotal', 'extra_count', 'extra_amount', 'discount', 'tax', 'total',
                'pay_method', 'paid_amount', 'created_at', 'billed_at', 'paid_at', 'ready_at', 'given_at', 'void_at', 'void_reason',
                'refund_amount', 'refund_method', 'error', 'version', 'billed_by', 'paid_by', 'approved_by', 'given_by', 'void_by',
                'pay_claim', 'pay_claim_at', 'pay_split', 'bill_note')


def order_json(o, full=False):
    d = {k: o[k] for k in ORDER_FIELDS}
    d['package'] = pkg_json(jl(o['package'], {}))
    d['photo_ids'] = jl(o['photo_ids'], [])
    d['n'] = len(d['photo_ids'])
    d['items'] = jl(o.get('items'), [])
    s = q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],))
    d['session'] = session_json(s, counts=False)
    first = d['photo_ids'][0] if d['photo_ids'] else None
    d['cover'] = f'/media/p/{first}/thumb' if first else None
    dl = {r['channel']: r for r in q('SELECT channel, status, detail, updated_at FROM deliveries WHERE order_id=?', (o['id'],))}
    d['deliveries'] = dl
    jb = q("SELECT kind, status, error, attempts, reprint_id FROM jobs WHERE order_id=? AND status IN ('queued','running','waiting','failed') ORDER BY id", (o['id'],))
    d['jobs'] = jb
    d['flags'] = sum(len(jl(e['flags'], [])) for e in q('SELECT flags FROM edits WHERE order_id=?', (o['id'],)))
    if full:
        ids = d['photo_ids']
        ph = {p['id']: p for p in q(f"SELECT * FROM photos WHERE id IN ({','.join('?' * len(ids))})", ids)} if ids else {}
        d['photos'] = [photo_json(ph[i]) for i in ids if i in ph]
        busy = jobs._busy(o['id'])
        d['edits'] = [{'photo_id': e['photo_id'], 'source': e['source'], 'flags': jl(e['flags'], []), 'note': e['note'],
                       'recipe': jl(e['recipe'], {}), 'agent': (jl(e['auto'], {}) or {}).get('agent') or {},
                       'look': bool((jl(e['auto'], {}) or {}).get('look')), 'mode': (jl(e['auto'], {}) or {}).get('mode'),
                       'level': (jl(e['auto'], {}) or {}).get('level') or 0,
                       'working': e['photo_id'] in busy, 'version': e['version'], 'edited': bool(e['edited']),
                       'preview': f"/media/e/{o['id']}/{e['photo_id']}?v={e['version']}" if e['preview'] else None,
                       'full': f"/media/e/{o['id']}/{e['photo_id']}/full?v={e['version']}"}
                      for e in q('SELECT * FROM edits WHERE order_id=?', (o['id'],))]
        d['prints'] = [{'id': p['id'], 'photo_id': p['photo_id'], 'size': p['size'], 'copies': p['copies'], 'status': p['status'],
                        'detail': p['detail'], 'reprint_id': p['reprint_id'], 'file': os.path.basename(p['file'] or ''),
                        'url': f"/media/print/{p['id']}"} for p in q('SELECT * FROM prints WHERE order_id=? ORDER BY id', (o['id'],))]
        d['events'] = q('SELECT t, kind, text FROM events WHERE order_id=? ORDER BY id', (o['id'],))
        d['reprints'] = q('SELECT * FROM reprints WHERE order_id=? ORDER BY id', (o['id'],))
        d['wa_link'] = delivery.wa_link(o, s or {}) if o['bill_no'] else None
        d['upi'] = bool(billing.upi_link(o))
        d['bill_pdf'] = f"/files/bill/{o['id']}" if os.path.exists(billing.bill_path(o['id'])) else None
        me = getattr(staff.current, 'device', None)
        d['open_elsewhere'] = staff.open_elsewhere(o['id'], me['id'] if me else None)
    return d


# ---------------------------------------------------------------- auth, pages

def _cookie_headers(staff_row, device, token=None):
    hs = [('Set-Cookie', f'sf={staff.make_cookie(staff_row["id"], device["id"])}; Path=/; HttpOnly; SameSite=Strict; Max-Age={staff.SIGN_IN_DAYS * 86400}')]
    if token:
        hs.append(('Set-Cookie', f'sfd={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={5 * 365 * 86400}'))
    return hs


@route('POST', '/api/login', auth=False)
def api_login(h, m, b, qs):
    wait = _fails['until'] - time.time()
    if wait > 0:
        raise ValueError(f'too many wrong PINs, wait {int(wait) + 1} seconds')
    person = staff.find_by_pin(str(b.get('pin', '')))
    if not person:
        _fails['n'] += 1
        if _fails['n'] >= 5:                                   # 30 s, then 60, 120 ... up to an hour, from any computer
            _fails['until'] = time.time() + min(3600, 30 * 2 ** (_fails['n'] - 5))
        raise ValueError('wrong PIN')
    _fails['n'], _fails['until'] = 0, 0.0
    device, token = staff.device_for(h._cookie('sfd'), h.client_address[0], h.headers.get('User-Agent'))
    staff.current.staff, staff.current.device = person, device
    staff.hello(device, person, h.client_address[0], 'login', None)
    event('sign in', f"{person['name']} signed in")
    home = staff.HOMES.get(device.get('home') or '', '/') if device.get('home') else '/'
    if device.get('home') and device['home'] not in staff.areas(person):
        home = '/'
    body = json.dumps({'ok': True, 'name': person['name'], 'home': home, 'named': bool(device.get('name'))}).encode()
    return Raw(body, 'application/json', _cookie_headers(person, device, token if token != h._cookie('sfd') else None))


@route('POST', '/api/logout', auth=False)
def api_logout(h, m, b, qs):
    return Raw(b'{"ok": true}', 'application/json', [('Set-Cookie', 'sf=; Path=/; Max-Age=0; SameSite=Strict')])


def job_url(device):
    """Where a computer with a job opens (the customer screen needs its station's key)."""
    job = (device or {}).get('home') or ''
    if job == 'screen':
        st = settings()['stations'] or [{'id': 1}]
        sid = int(device.get('station') or st[0]['id'])
        if not station_by_id(sid):
            sid = int(st[0]['id'])
        return f'/screen?s={sid}&k={screen_key(sid)}'
    return staff.HOMES.get(job, '') if job else ''


@route('GET', '/api/editing', area='agent')
def api_editing(h, m, b, qs):
    """The editors' list (15 Dec 2026): every order waiting on them or on the customer's Proceed, with its folders."""
    from . import editors
    out = []
    for o in q("SELECT * FROM orders WHERE status IN ('editing','review') ORDER BY paid_at, id"):
        s = q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) or {}
        ids = jl(o['photo_ids'], [])
        done = q1("SELECT COUNT(*) n FROM edits WHERE order_id=? AND edited IS NOT NULL AND edited!=''", (o['id'],))['n']
        name = editors.bill_folder(o, s)
        nos = [e['photo_no'] for e in q('SELECT photo_no FROM edits WHERE order_id=? AND photo_no IS NOT NULL ORDER BY photo_id', (o['id'],))]
        out.append({'id': o['id'], 'bill': o['bill_no'] or f"order {o['id']}", 'name': s.get('name') or 'Customer', 'status': o['status'],
                    'n': len(ids), 'done': done, 'package': jl(o['package'], {}).get('name') or '', 'paid_at': o['paid_at'], 'waiting': True,
                    'cover': f'/media/p/{ids[0]}/thumb' if ids else None, 'taken': o['taken_by'] or '', 'mine': bool(o['taken_by']) and o['taken_by'] == _editor_name(h),
                    'nos': nos, 'problem': o['error'] or '',
                    'to_edit': editors.place('edit') if nos else editors.folder('edit', name), 'edited': editors.place('edited') if nos else editors.folder('edited', name)})
    return {'edit': editors.label('edit'), 'edited': editors.label('edited'), 'same': editors.same_folder(), 'orders': out}


def _editor_name(h):
    """Who takes a bill: the person signed in, on which computer."""
    d, p = h.device() or {}, h.staff() or {}
    return ', '.join(dict.fromkeys(n for n in (p.get('name'), d.get('name') or f"PC {h.client_address[0]}") if n))


@route('POST', '/api/editing/take', area='agent')
def api_editing_take(h, m, b, qs):
    """17 Dec 2026: about 8 editing PCs see every bill, so one editor takes it and the others see who has it."""
    from . import editors
    oid, me = int(b.get('order_id') or 0), _editor_name(h)
    if b.get('leave'):
        x('UPDATE orders SET taken_by=NULL WHERE id=?', (oid,))
    else:
        x("UPDATE orders SET taken_by=? WHERE id=? AND (taken_by IS NULL OR taken_by='')", (me, oid))      # the first one gets it
    o = q1('SELECT * FROM orders WHERE id=?', (oid,))
    if not o:
        raise ValueError('no such order')
    editors.mark_taken(o)
    if not b.get('leave') and o['taken_by'] != me:
        raise ValueError(f"{o['taken_by']} already has this one")
    return {'ok': True}


@route('POST', '/api/editing/open', area='agent')
def api_editing_open(h, m, b, qs):
    """On the main computer itself: opens the bill's folder in File Explorer."""
    if h.client_address[0] not in ('127.0.0.1', '::1'):
        raise ValueError('open the folder from File Explorer on this computer')
    from . import editors
    o = q1('SELECT * FROM orders WHERE id=?', (int(b.get('order_id') or 0),))
    if not o:
        raise ValueError('no such order')
    p = editors.folder('edited' if b.get('kind') == 'edited' else 'edit', editors.bill_folder(o))
    os.makedirs(p, exist_ok=True)
    os.startfile(p)
    return {'ok': True}


@route('GET', '/api/rev', auth=False)
def api_rev(h, m, b, qs):
    """Every page asks every 1.5 s: the change number, and this computer's job (a page whose job changed in Admin goes
    to its new screen at once). A computer seen for the first time gets its own cookie here and shows up in Admin."""
    token = h._cookie('sfd')
    ua = h.headers.get('User-Agent') or ''
    # only a browser becomes a computer here (the other computers' app looks for the main one with a bare request)
    dev, tok = staff.device_for(token, h.client_address[0], ua, create='Mozilla' in ua)
    if not dev:
        return {'rev': rev()}
    if tok != token and h.client_address[0] in ('127.0.0.1', '::1') and not dev.get('home'):
        x("UPDATE devices SET home='screen', name=COALESCE(NULLIF(name, ''), 'Main computer') WHERE id=?", (dev['id'],))   # the main PC is the
        dev = dict(dev, home='screen')                                                          # customer's screen
    if tok != token or dev.get('last_seen', '') < staff.online_cut():
        x('UPDATE devices SET last_seen=?, ip=? WHERE id=?', (now_s(), h.client_address[0], dev['id']))
    body = {'rev': rev(), 'job': job_url(dev), 'computer': dev['id']}
    if tok != token:
        return Raw(json.dumps(body).encode(), 'application/json',
                   [('Set-Cookie', f'sfd={tok}; Path=/; HttpOnly; SameSite=Strict; Max-Age={5 * 365 * 86400}')])
    return body


@route('GET', '/api/me')
def api_me(h, m, b, qs):
    st = settings()
    me, dev = h.staff(), h.device()
    sj = staff.staff_json(me)
    sj['areas'] = sorted(staff.screen_areas(me, h.admin()))
    return {'ok': True, 'studio': st['studio']['name'], 'currency': st['studio']['currency'], 'admin': h.admin(),
            'open': bool((st.get('access') or {}).get('open', True)),
            'admin_password': staff.admin_password_set(), 'can_admin': bool(set(staff.roles_of(me)) & {'owner', 'manager'}),
            'staff': sj, 'device': ({'id': dev['id'], 'name': dev['name'], 'home': dev['home'], 'alerts': bool(dev['alerts'])} if dev
                                   else {'id': None, 'name': '', 'home': '', 'alerts': False}),   # a browser new to the studio (17 Dec 2026)
            'stations': [{'id': s['id'], 'name': s['name'], 'screen': f"/screen?s={s['id']}&k={screen_key(s['id'])}"} for s in st['stations']],
            'money': {k: bool((st.get('money') or {}).get('on')) and bool((st.get('money') or {}).get(k, True)) for k in ('prices', 'pay_step', 'cashier', 'report')}}


@route('POST', '/api/admin/unlock', auth=False)
def api_admin_unlock(h, m, b, qs):
    """Opens the admin portal on this computer for staff.ADMIN_MINUTES. Wrong passwords count with wrong PINs."""
    wait = _fails['until'] - time.time()
    if wait > 0:
        raise ValueError(f'too many wrong tries, wait {int(wait) + 1} seconds')
    if not staff.admin_password_ok(b.get('password')):
        _fails['n'] += 1
        if _fails['n'] >= 5:
            _fails['until'] = time.time() + min(3600, 30 * 2 ** (_fails['n'] - 5))
        event('admin', 'wrong admin password')
        raise ValueError('wrong password')
    _fails['n'], _fails['until'] = 0, 0.0
    # 7 Dec 2026: the studio's main screen is the customer's own five steps, with nobody signed in. The admin
    # password alone opens the portal: it signs this computer in as the person whose PIN it was, else the owner.
    hs = []
    person, device = h.staff(), h.device()
    if not person or person.get('job'):                 # a computer with a job: Admin opens as the owner
        device, token = staff.device_for(h._cookie('sfd'), h.client_address[0], h.headers.get('User-Agent'))
        person = staff.find_by_pin(str(b.get('password') or '')) if str(b.get('password') or '').isdigit() else None
        person = person or q1("SELECT * FROM staff WHERE active=1 AND roles LIKE '%owner%' ORDER BY id LIMIT 1")
        if not person:
            raise ValueError('no owner yet')
        staff.current.staff, staff.current.device = person, device
        hs = _cookie_headers(person, device, token if token != h._cookie('sfd') else None)
    event('admin', 'admin portal opened')
    hs.append(('Set-Cookie', f'sfa={staff.make_admin(device["id"])}; Path=/; HttpOnly; SameSite=Strict; Max-Age={staff.ADMIN_MINUTES * 60}'))
    return Raw(json.dumps({'ok': True}).encode(), 'application/json', hs)


@route('POST', '/api/admin/lock', auth=False)
def api_admin_lock(h, m, b, qs):
    """Closes the admin portal and signs this computer out: the studio is back on the customer's screen."""
    return Raw(b'{"ok": true}', 'application/json', [('Set-Cookie', 'sfa=; Path=/; Max-Age=0; SameSite=Strict'),
                                                      ('Set-Cookie', 'sf=; Path=/; Max-Age=0; SameSite=Strict')])


@route('POST', '/api/admin/password', area='settings')
def api_admin_password(h, m, b, qs):
    staff.set_admin_password(b.get('password'))
    event('admin', 'admin password changed')
    # the portal stays open on this computer: a fresh cookie newer than the change
    return Raw(b'{"ok": true}', 'application/json', [('Set-Cookie', f'sfa={staff.make_admin(h.device()["id"])}; Path=/; HttpOnly; SameSite=Strict; Max-Age={staff.ADMIN_MINUTES * 60}')])


@route('POST', '/api/device/hello')
def api_hello(h, m, b, qs):
    """Every few seconds from each open staff screen: which computer, who, which screen and order."""
    if h.device():                                  # a browser new to the studio has no computer row yet (18 Dec 2026)
        staff.hello(h.device(), h.staff(), h.client_address[0], b.get('page'), b.get('order_id'))
    return {'ok': True}


@route('POST', '/api/device')
def api_name_device(h, m, b, qs):
    """Names this computer and picks its start screen and alerts."""
    dev = h.device()
    if not dev:
        raise ValueError('reload this page, then try again')
    name = (b.get('name') or dev['name'] or '').strip()[:40]
    if not name:
        raise ValueError('give this computer a name, like Cashier counter')
    home = b.get('home', dev['home'] or '')
    if home and home not in staff.HOMES:
        raise ValueError('unknown start screen')
    x('UPDATE devices SET name=?, home=?, alerts=? WHERE id=?', (name, home, 1 if b.get('alerts', dev['alerts']) else 0, dev['id']))
    return {'ok': True}


@route('GET', '/api/devices', area='settings')
def api_devices(h, m, b, qs):
    return {'devices': staff.list_devices(), 'me': (h.device() or {}).get('id')}


@route('POST', r'/api/devices/(\d+)', area='settings')
def api_device_edit(h, m, b, qs):
    did = int(m.group(1))
    d = q1('SELECT * FROM devices WHERE id=?', (did,))
    if not d:
        raise ValueError('no such computer')
    if b.get('signout'):
        x('UPDATE devices SET signout_at=?, staff_id=NULL WHERE id=?', (now_s(), did))
        event('computer', f"signed out {d['name'] or 'a computer'}")
        return {'ok': True}
    if b.get('forget'):
        x('DELETE FROM devices WHERE id=?', (did,))
        return {'ok': True}
    home = b.get('home', d['home']) or ''
    if home not in staff.HOMES and home != '':
        raise ValueError('unknown job')
    x('UPDATE devices SET name=?, home=?, station=? WHERE id=?', ((b.get('name') or d['name'] or '').strip()[:40], home,
                                                                 int(b.get('station') or d.get('station') or 0) or None, did))
    if 'home' in b:
        event('computer', f"{(b.get('name') or d['name'] or 'a computer')} is now: {staff.JOBS.get(home, home)}")
    return {'ok': True}


@route('GET', '/api/staff', area='staff')
def api_staff(h, m, b, qs):
    return {'staff': staff.list_staff(), 'roles': staff.ROLES}


@route('POST', '/api/staff', area='staff')
def api_staff_save(h, m, b, qs):
    sid = staff.save_staff(b)
    event('staff', f"saved {b.get('name')} ({', '.join(b.get('roles') or [])})")
    return {'ok': True, 'id': sid}


def _hub_addresses(h):
    port = h.server.server_address[1]
    host = socket.gethostname()
    ips = []
    try:
        sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sk.connect(('10.255.255.255', 1))
        ips.append(sk.getsockname()[0])
        sk.close()
    except Exception:
        pass
    return [f'http://{host}:{port}'] + [f'http://{ip}:{port}' for ip in ips if not ip.startswith('127.')]


@route('GET', '/api/network')
def api_network(h, m, b, qs):
    return {'addresses': _hub_addresses(h), 'current': f"http://{h.headers.get('Host')}"}


@route('GET', '/api/qr')
def api_qr(h, m, b, qs):
    import io
    import qrcode
    text = (qs.get('text') or [''])[0][:300]
    if not text.startswith('http'):
        raise ValueError('only addresses')
    bio = io.BytesIO()
    qrcode.make(text, border=2, box_size=8).save(bio, 'PNG')
    return Raw(bio.getvalue(), 'image/png')


@route('GET', '/api/config')
def api_config(h, m, b, qs):
    """What every staff screen needs from Settings, without the keys."""
    st = settings()
    return {'packages': [pkg_json(p) for p in st['packages']], 'billing': {k: st['billing'].get(k) for k in ('tax_rate', 'tax_inclusive', 'tax_label', 'prefix')},
            'email': {'enabled': bool(st['email'].get('enabled'))}, 'whatsapp': {'mode': st['whatsapp'].get('mode')},
            'studio': st['studio'], 'rate_card': st.get('rate_card') or []}


@route('GET', '/api/counts')
def api_counts(h, m, b, qs):
    """The red numbers in the sidebar: what waits for a person on each screen."""
    c = q1("SELECT SUM(status IN ('picked','billed')) cashier, SUM(status='picked') package, SUM(status='billed') pay, SUM(status='review') review, SUM(status='ready') pickup, "
           "SUM(status='billed' AND pay_claim IS NOT NULL) claims FROM orders")
    stuck = q1("SELECT COUNT(DISTINCT order_id) n FROM jobs WHERE status IN ('failed','waiting')")['n']
    cust = q1("SELECT COUNT(*) n FROM sessions WHERE substr(created_at,1,10)=?", (today_s(),))['n']
    from . import support
    return {'cashier': c['cashier'] or 0, 'claims': c['claims'] or 0, 'package': c['package'] or 0, 'pay': c['pay'] or 0, 'agent': (c['review'] or 0) + (stuck or 0), 'pickup': c['pickup'] or 0, 'customers': cust,
            'support': support.unread(), 'desk': desk_view()}


# ---------------------------------------------------------------- support chat with Red Dot and your agent (app/support.py)
# Every signed in person can read and write it (no area): the staff are the ones who meet the problems.

@route('GET', '/api/support/chat')
def api_support_chat(h, m, b, qs):
    from . import support
    if (qs.get('seen') or ['0'])[0] == '1':
        support.mark_seen()
    return support.view()


@route('POST', '/api/support/chat')
def api_support_post(h, m, b, qs):
    from . import support
    me = h.staff() or {}
    mid = support.from_staff(b.get('text'), b.get('to') != 'support', me.get('name') or 'Staff', me.get('id'))
    return {'ok': True, 'id': mid}


# ---------------------------------------------------------------- customer screen (open, one station only)

def _screen_station(src):
    """The station of an open screen request (query string or body), after checking its key."""
    def get(k):
        v = src.get(k)
        return (v[0] if v else '') if isinstance(v, list) else (v if v is not None else '')
    sid = int(get('s') or 1)
    if not screen_key_ok(sid, get('k')):
        raise PermissionError('this screen address is not right; open it again from the studio home page')
    return sid


def _station_session(sid):
    if not station_by_id(sid):
        raise ValueError('no such station')
    r = q1('SELECT active_session FROM stations WHERE id=?', (sid,))
    return q1('SELECT * FROM sessions WHERE id=?', (r['active_session'],)) if r and r['active_session'] else None


# 17 Dec 2026, the owner: three monitors in front, each can work its own customer, and a customer whose payment is stuck
# waits while the next one goes ahead. A screen names its customer with c (a session id, or 'new' for Welcome); without
# it the screen shows the station's active customer (the one the camera's shots go to). A screen reaches only the
# customers of its own station that are not finished (Done sets closed_at), and the active one.
SCREEN_CHANGEABLE = ('picked', 'billed', 'paid', 'editing', 'review')     # photos and package can still change


def _screen_reach(sid, session_id):
    s = q1('SELECT * FROM sessions WHERE id=?', (session_id,)) if session_id else None
    if not s:
        return None
    if s['id'] == watcher.active_session(sid):
        return s
    if int(s['station'] or 0) == int(sid) and not s['closed_at'] and s['status'] != 'closed':
        return s
    return None


def _screen_c(src):
    v = src.get('c') if src else None
    v = (v[0] if v else '') if isinstance(v, list) else (v if v is not None else '')
    return str(v).strip()


def _screen_session(src, sid, follow=False):
    """The customer this screen works on: its own c when still open, else the station's active customer. A screen
    that names a customer who is finished is refused, never moved onto the camera's customer: a tap on an old
    screen must not pay, change or close somebody else (18 Dec 2026, the flow test). Only the screen's own
    reading (follow) falls back, and it is told c_gone so it can let go of the old customer."""
    c = _screen_c(src)
    if c == 'new':
        return None
    if c.isdigit():
        s = _screen_reach(sid, int(c))
        if s:
            return s
        if not follow:
            raise ValueError('that customer is finished on this screen: press Customers to choose who is here')
    return _station_session(sid)


def _screen_step(s, o):
    if not o or o['status'] == 'picked':
        return 'Photos' if not o else 'Package'
    if o['status'] == 'billed':
        return 'Payment, waiting for the cashier' if o['pay_claim'] else 'Payment'
    return 'Thank you'


def _latest_order(session_id):
    return q1("SELECT * FROM orders WHERE session_id=? AND status!='void' ORDER BY id DESC LIMIT 1", (session_id,))


@route('GET', '/api/screen', auth=False)
def api_screen(h, m, b, qs):
    sid = _screen_station(qs)
    st = settings()
    stn = station_by_id(sid)
    if not stn:
        raise ValueError('no such station')
    s = _screen_session(qs, sid, follow=True)
    c = _screen_c(qs)
    out = {'studio': st['studio']['name'], 'currency': st['studio']['currency'], 'station': {'id': sid, 'name': stn['name']},
           'c_gone': bool(c.isdigit() and (not s or s['id'] != int(c))), 'camera': watcher.active_session(sid),
           'session': None, 'photos': [], 'order': None, 'packages': [pkg_json(p) for p in st['packages']],
           'consent': st['screen'].get('consent_text') if st['editing'].get('ai') else '', 'idle_seconds': st['screen'].get('idle_seconds', 90), 'rev': rev(),
           # a photos computer in the studio adds the photos and starts the customer (7 Dec 2026): the screen only picks
           'photos_pc': bool(q1("SELECT id FROM devices WHERE home='desk' LIMIT 1")),
           'money': {k: bool((st.get('money') or {}).get('on')) and bool((st.get('money') or {}).get(k, True)) for k in ('prices', 'pay_step')},
           'review': bool((st.get('editing') or {}).get('customer_review')),
           # how many of today's customers on this station are not finished (the Customers button shows it)
           'other_app': __import__('app.guard', fromlist=['other']).other(),   # a second copy: the screen says where the main one is
           'waiting': q1("SELECT COUNT(*) n FROM sessions WHERE station=? AND created_at>=? AND closed_at IS NULL AND status!='closed'", (sid, today_s()))['n']}
    if s:
        out['session'] = {'id': s['id'], 'name': s['name'], 'token': s['token'], 'status': s['status'], 'phone': s['phone'] or '',
                          'email': s['email'] or '', 'id_no': s.get('id_no') or '', 'dob': s.get('dob') or ''}   # to change them (Back from Photos)
        out['photos'] = [photo_json(p, sid) for p in q('SELECT * FROM photos WHERE session_id=? AND hidden=0 ORDER BY id', (s['id'],))]
        o = _latest_order(s['id'])
        if o:
            paid = float(o['paid_amount'] or 0) if o['paid_at'] else 0.0
            out['order'] = {'id': o['id'], 'status': o['status'], 'bill_no': o['bill_no'], 'total': o['total'], 'n': len(jl(o['photo_ids'], [])),
                            'photo_ids': jl(o['photo_ids'], []), 'package_id': jl(o['package'], {}).get('id'),
                            'package_ids': [jl(o['package'], {}).get('id')] + [i['package'] for i in jl(o.get('items'), []) if i.get('package')],
                            'paid_amount': paid, 'due': round(max(0.0, float(o['total'] or 0) - paid), 2),
                            'changeable': o['status'] in SCREEN_CHANGEABLE,
                            'package': jl(o['package'], {}).get('name'), 'upi': bool(billing.upi_link(o)) and o['status'] == 'billed',
                            'claim': o['pay_claim'] if o['status'] == 'billed' else None,
                            'extra_count': o['extra_count'], 'extra_amount': o['extra_amount'], 'discount': o['discount'],
                            'problem': o['error'] or '',         # 18 Dec 2026: e.g. the studio folder cannot be reached
                            # the studio changed the bill (lines, a discount) or tax is on: the screen cannot work out
                            # the price by itself, so its Next button shows no amount
                            'adjusted': bool(float(o['discount'] or 0) or float(o['tax'] or 0)
                                             or any(not i.get('package') for i in jl(o.get('items'), [])))}
            # step 4 on the customer's screen: their photos as your agent finishes them (7 Dec 2026)
            from . import editors
            from . import slip as _slip
            out['order']['slip'] = f"/media/s/{sid}/slip?k={screen_key(sid)}&c={s['id']}&t={int(os.path.getmtime(_slip.path(o)))}" if os.path.exists(_slip.path(o)) else None
            out['order']['nos'] = [e['photo_no'] or '' for e in q('SELECT photo_no FROM edits WHERE order_id=? ORDER BY photo_id', (o['id'],))]
            busy = jobs._busy(o['id'])
            out['order']['edits'] = [{'photo_id': e['photo_id'], 'url': f"/media/s/{sid}/{e['photo_id']}/edit?k={screen_key(sid)}&v={e['version']}",
                                      'before': f"/media/s/{sid}/{e['photo_id']}/before?k={screen_key(sid)}&v={e['version']}" if os.path.exists(editors.before_path(e['preview'])) else None}
                                     for e in q('SELECT photo_id, version, preview FROM edits WHERE order_id=? ORDER BY photo_id', (o['id'],))
                                     if e['preview'] and e['photo_id'] not in busy]
    return out


def _screen_photo(sid, pid):
    """A photo of a customer this screen may show (its own station's open customers)."""
    p = q1('SELECT * FROM photos WHERE id=?', (pid,))
    s = _screen_reach(sid, p['session_id']) if p and not p['hidden'] else None
    if not s:
        raise PermissionError('not this screen\'s photo')
    return s, p


def _screen_can_choose(s):
    o = _latest_order(s['id'])
    if o and o['status'] not in SCREEN_CHANGEABLE:
        raise ValueError('your photos are already being printed; ask the studio to add more')
    return o


@route('POST', '/api/screen/pick', auth=False)
def api_screen_pick(h, m, b, qs):
    sid = _screen_station(b)
    s, p = _screen_photo(sid, int(b['photo_id']))
    _screen_can_choose(s)
    x('UPDATE photos SET picked=? WHERE id=?', (1 if b.get('picked') else 0, p['id']))
    return {'ok': True}


import threading
_screen_lock = threading.Lock()


def _screen_drop_copies(o, s, gone):
    """Photos taken out of a paid order: their copies in the folder for photos to edit go too, so the editor does
    not edit them (best effort; a file the editor has open stays, and the staff are told)."""
    from . import editors
    if editors.their_way():                          # only the app's own copies (editors.drop_copies)
        editors.drop_copies(o, s, gone, 'taken out by the customer')
        return
    for pid in gone:
        p = q1('SELECT orig FROM photos WHERE id=?', (pid,)) or {}
        try:
            if not p.get('orig'):
                continue
            f = editors.folder('edit', editors.bill_folder(o, s), os.path.basename(p['orig']))
            if os.path.isfile(f):
                os.remove(f)
        except Exception as ex:
            log.warning('screen: a removed photo\'s copy stays: %s', ex)
            event('to edit', f'a photo taken out by the customer could not be removed from the folder for photos to edit: do not edit {os.path.basename(p["orig"])}', o['id'])


def _pkg_items(b, main_id):
    """More than one package (18 Dec 2026, the owner: "they can select one or multiple"): the first is the order's
    package, every other one goes on the bill as a line of its own at its price."""
    out = []
    for pid in (b.get('package_ids') or [])[:12]:
        if pid == main_id or any(i.get('package') == pid for i in out):
            continue
        pk = package_by_id(pid)
        if not pk:
            raise ValueError('that package is not on the list any more')
        out.append({'code': pk.get('code') or '', 'name': pk['name'], 'rate': float(pk.get('price') or 0), 'qty': 1, 'unit': '', 'package': pk['id']})
    return out


def _with_pkg_items(old_items, pkg_items):
    return [i for i in (old_items or []) if not i.get('package')] + pkg_items


def _screen_change(sid, s, old, ids, pkg, pkg_items=None):
    """17 Dec 2026, the owner: "after a thing is done, I want to go back to photos to select one more". The customer
    changed the photos or the package of a bill already made. Not paid yet: the same bill gets the new price. Paid:
    the same bill keeps what was paid; more to pay waits at Payment for only the extra, else the photos go to the
    editor again at once (new photos get their numbers, the slip is made again)."""
    from .common import money, money_on
    from . import slip as _slip
    items = _with_pkg_items(jl(old.get('items'), []), pkg_items or [])
    if ids == jl(old['photo_ids'], []) and pkg.get('id') == jl(old['package'], {}).get('id') and items == jl(old.get('items'), []):
        return old['id']
    x('UPDATE orders SET items=? WHERE id=?', (json.dumps(items, ensure_ascii=False), old['id']))
    if old['status'] == 'billed' and not old['paid_at']:
        billing.reprice(old['id'], package_id=pkg['id'], photo_ids=ids)
        x('UPDATE orders SET pay_claim=NULL, pay_claim_at=NULL WHERE id=?', (old['id'],))
        event('order', f"changed: {len(ids)} photo(s), {pkg['name']}", old['id'], s['id'])
        return old['id']
    pr = billing.price(len(ids), pkg, old['discount'], items=items)
    paid = float(old['paid_amount'] or 0)
    due = round(pr['total'] - paid, 2) if money_on('pay_step') else 0.0
    gone = [pid for pid in jl(old['photo_ids'], []) if pid not in ids]
    _screen_drop_copies(old, s, gone)
    with tx() as c:
        c.execute('UPDATE orders SET package=?, photo_ids=?, subtotal=?, extra_count=?, extra_amount=?, discount=?, tax=?, total=?, status=?, '
                  'pay_claim=NULL, pay_claim_at=NULL, error=NULL, version=COALESCE(version,1)+1 WHERE id=?',
                  (json.dumps(pkg, ensure_ascii=False), json.dumps(ids), pr['subtotal'], pr['extra_count'], pr['extra_amount'], pr['discount'],
                   pr['tax'], pr['total'], 'billed' if due > 0 else old['status'], old['id']))
        if gone:
            c.execute(f"DELETE FROM edits WHERE order_id=? AND photo_id IN ({','.join('?' * len(gone))})", (old['id'], *gone))
        if due > 0:                                  # nothing goes to the editor until the extra is paid
            c.execute("UPDATE jobs SET status='cancelled', updated_at=? WHERE order_id=? AND kind='edit' AND status='queued'", (now_s(), old['id']))
    try:
        os.remove(_slip.path(old))                   # made and printed again with the new photos
    except OSError:
        pass
    event('order', f"changed after payment: {len(ids)} photo(s), {pkg['name']}" + (f", {money(due)} more to pay" if due > 0 else ''), old['id'], s['id'])
    try:
        billing.bill_pdf(old['id'])
    except Exception as ex:
        log.info('screen: bill PDF: %s', ex)
    if due <= 0:
        jobs.on_paid(old['id'])
    return old['id']


@route('POST', '/api/screen/order', auth=False)
def api_screen_order(h, m, b, qs):
    sid = _screen_station(b)
    s = _screen_session(b, sid)
    if not s:
        raise ValueError('no customer on this screen')
    if not b.get('package_id') and b.get('package_ids'):
        if not isinstance(b['package_ids'], list):
            raise ValueError('choose a package')
        # the main package (it covers the photos) is the one whose extra photos cost least, so the price never
        # depends on which card was tapped first (18 Dec 2026 review); the screen orders them the same way
        n = q1('SELECT COUNT(*) n FROM photos WHERE session_id=? AND picked=1 AND hidden=0', (s['id'],))['n']

        def extra_cost(pid):
            pk = package_by_id(pid) or {}
            more = max(0, n - int(pk.get('photos') or 0)) if pk.get('photos') else 0
            return more * float(pk.get('extra_price') or 0)
        ids = [pid for _, pid in sorted(enumerate(b['package_ids']), key=lambda t: (extra_cost(t[1]), t[0]))]
        b['package_ids'] = ids
        b['package_id'] = ids[0]
    pkg = package_by_id(b.get('package_id'))
    if not pkg:
        raise ValueError('choose a package')
    pkg_items = _pkg_items(b, pkg['id'])
    with _screen_lock:                    # went back after the bill: the same bill changes (17 Dec 2026)
        old = _latest_order(s['id'])
        if old and old['status'] != 'picked':
            if old['status'] not in SCREEN_CHANGEABLE:
                raise ValueError('your photos are already being printed; ask the studio to add more')
            ids = [r['id'] for r in q('SELECT id FROM photos WHERE session_id=? AND picked=1 AND hidden=0 ORDER BY id', (s['id'],))]
            if not ids:
                raise ValueError('pick at least one photo')
            return {'ok': True, 'order_id': _screen_change(sid, s, old, ids, pkg, pkg_items), 'changed': True}
    with tx() as c:                       # a double tap makes one order, not two
        old = c.execute("SELECT * FROM orders WHERE session_id=? AND status!='void' ORDER BY id DESC LIMIT 1", (s['id'],)).fetchone()
        if old and old['status'] != 'picked':
            raise ValueError('this order is already with the cashier')
        ids = [r['id'] for r in c.execute('SELECT id FROM photos WHERE session_id=? AND picked=1 AND hidden=0 ORDER BY id', (s['id'],)).fetchall()]
        if not ids:
            raise ValueError('pick at least one photo')
        pr = billing.price(len(ids), pkg, items=pkg_items)
        if old:
            c.execute("DELETE FROM orders WHERE id=? AND status='picked'", (old['id'],))
        cur = c.execute('INSERT INTO orders(session_id, station, package, photo_ids, status, subtotal, extra_count, extra_amount, discount, tax, total, created_at, items) '
                        'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)', (s['id'], sid, json.dumps(pkg, ensure_ascii=False), json.dumps(ids), 'picked', pr['subtotal'],
                                                            pr['extra_count'], pr['extra_amount'], pr['discount'], pr['tax'], pr['total'], now_s(),
                                                            json.dumps(pkg_items, ensure_ascii=False)))
        oid = cur.lastrowid
        c.execute("UPDATE sessions SET status='ordered' WHERE id=?", (s['id'],))
    event('order', f"{len(ids)} photo(s), {pkg['name']}", oid, s['id'])
    # 7 Dec 2026: the customer does the five steps on this screen, so the bill is made at once (step 3, Pay)
    if b.get('bill', True):
        billing.make_bill(oid)
    from .common import money_on
    if not money_on('pay_step'):                     # payments off (17 Dec 2026): the money is taken outside the app
        staff.current.staff = None
        billing.pay(oid, 'none')
        jobs.on_paid(oid)
    return {'ok': True, 'order_id': oid}


@route('POST', '/api/screen/back', auth=False)
def api_screen_back(h, m, b, qs):
    sid = _screen_station(b)
    s = _screen_session(b, sid)
    if s:
        o = _latest_order(s['id'])
        if o and o['status'] == 'billed' and not o['paid_at']:      # not paid yet: the bill goes as void, never deleted
            billing.void(o['id'], 'the customer changed their choice', 0, '')
        elif o and o['status'] == 'picked':
            x("DELETE FROM orders WHERE id=? AND status='picked'", (o['id'],))
        elif o:                                   # paid: the order stays until a new package is chosen (17 Dec 2026)
            _screen_can_choose(s)
            return {'ok': True}
        x("UPDATE sessions SET status='choosing' WHERE id=?", (s['id'],))
    return {'ok': True}


@route('POST', '/api/screen/keep', auth=False)
def api_screen_keep(h, m, b, qs):
    """The customer went back to Photos but keeps the order as it was: the picks are the order's photos again."""
    sid = _screen_station(b)
    s = _screen_session(b, sid)
    o = _latest_order(s['id']) if s else None
    if o and o['status'] != 'picked':
        ids = set(jl(o['photo_ids'], []))
        for p in q('SELECT id, picked FROM photos WHERE session_id=?', (s['id'],)):
            if bool(p['picked']) != (p['id'] in ids):
                x('UPDATE photos SET picked=? WHERE id=?', (1 if p['id'] in ids else 0, p['id']))
    return {'ok': True}


@route('GET', '/api/screen/customers', auth=False)
def api_screen_customers(h, m, b, qs):
    """The Customers button on the screen (18 Dec 2026, the owner): everyone of today on this station, the ones in
    progress first (furthest along first), the finished ones last with their bill, so a slip or bill can be printed
    again. Customers left unfinished on an earlier day are shown too."""
    sid = _screen_station(qs)
    cam = watcher.active_session(sid)
    rows = q("SELECT * FROM sessions WHERE station=? AND (created_at>=? OR (closed_at IS NULL AND status!='closed' AND created_at>=date(?, '-2 day'))) "
             "OR id=? ORDER BY id DESC", (sid, today_s(), today_s(), cam or 0))
    order = {'Photos': 1, 'Package': 2, 'Payment': 3, 'Payment, waiting for the cashier': 3, 'Thank you': 4}
    out = []
    for s in rows:
        o = _latest_order(s['id'])
        n = q1('SELECT COUNT(*) n FROM photos WHERE session_id=? AND hidden=0', (s['id'],))['n']
        done = bool(s['closed_at']) or s['status'] == 'closed'
        step = 'Done' if done else _screen_step(s, o)
        paid = bool(o and o['paid_at'])
        out.append({'id': s['id'], 'name': s['name'], 'phone': re.sub(r'\D', '', s['phone'] or '')[-4:], 'step': step,   # last 4 only: it is a customer facing screen 'photos': n, 'done': done,
                    'camera': s['id'] == cam, 'at': (s['created_at'] or '')[11:16], 'order_id': o['id'] if o else None,
                    'bill_no': (o['bill_no'] if o else None) or '', 'slip': paid, 'bill': bool(o and o['bill_no']),
                    '_rank': (1, -s['id']) if done else (0, -order.get(step, 0), -s['id'])})
    out.sort(key=lambda r: r.pop('_rank'))
    return {'customers': out}


@route('POST', '/api/screen/switch', auth=False)
def api_screen_switch(h, m, b, qs):
    """Switch this screen to another open customer; the camera's next shots go to them."""
    sid = _screen_station(b)
    s = _screen_reach(sid, int(b.get('to') or 0))
    if not s:
        raise ValueError('that customer is finished or not on this screen')
    if watcher.active_session(sid) != s['id']:
        watcher.switch_station(sid, s['id'])
        event('customer', f'the screen switched to a waiting customer (station {sid})', session_id=s['id'])
    return {'ok': True, 'id': s['id']}


# ---------------------------------------------------------------- the customer's own five steps (7 Dec 2026)
# The owner: the customer does all five steps on one big screen; staff only confirm a cash payment with their PIN.

def _details(b):
    """The customer's details from the screen, checked (start and change use the same rules)."""
    if not isinstance(b, dict):
        raise ValueError('type your name and number')
    b = {k: ('' if b.get(k) is None else str(b.get(k))) for k in ('name', 'phone', 'email', 'id_no', 'dob')}
    name = b['name'].strip()[:80]
    phone = re.sub(r'[^0-9+ ]', '', b['phone']).strip()[:20]
    if not name:
        raise ValueError('type your name')
    if len(re.sub(r'\D', '', phone)) < 10 or len(set(re.sub(r'\D', '', phone)[-10:])) == 1:
        raise ValueError('type your WhatsApp number')
    email = b['email'].strip()[:120]
    if email and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
        raise ValueError('that email does not look right, or leave it empty')
    dob = _dob(b['dob'])
    if not dob:
        raise ValueError('choose your date of birth')
    return name, phone, email, b['id_no'].strip()[:40], dob


@route('POST', '/api/screen/details', auth=False)
def api_screen_details(h, m, b, qs):
    """Back from Photos to Your details (18 Dec 2026, the owner: the arrows go back and forth): change them while
    nothing is paid yet (the studio's file names carry the phone and date of birth once it is)."""
    sid = _screen_station(b)
    s = _screen_session(b, sid)
    if not s:
        raise ValueError('start first: type your name and number')
    o = _latest_order(s['id'])
    if o and (o['status'] not in ('picked', 'billed') or float(o['paid_amount'] or 0) > 0):
        raise ValueError('your details cannot change after paying: ask the studio')
    name, phone, email, id_no, dob = _details(b)
    x('UPDATE sessions SET name=?, phone=?, email=?, id_no=?, dob=? WHERE id=?', (name, phone, email, id_no, dob, s['id']))
    event('customer', f"a customer changed their details on station {sid}", session_id=s['id'])
    return {'ok': True}


@route('POST', '/api/screen/start', auth=False)
def api_screen_start(h, m, b, qs):
    """Step 1: the customer types their name and WhatsApp number; the camera's next photos are theirs."""
    if not isinstance(b, dict):
        raise ValueError('type your name and number')
    from . import guard
    if guard.other():
        raise ValueError(f"this is not the main studio app: open {guard.other()['address'] or 'the app on ' + guard.other()['pc']}")
    sid = _screen_station(b)
    b = {k: ('' if b.get(k) is None else str(b.get(k))) if k in ('name', 'phone', 'email', 'id_no', 'dob') else b.get(k) for k in set(b) | {'name', 'phone', 'email', 'id_no', 'dob'}}
    name = (b.get('name') or '').strip()[:80]
    phone = re.sub(r'[^0-9+ ]', '', b.get('phone') or '').strip()[:20]
    if not name:
        raise ValueError('type your name')
    if len(re.sub(r'\D', '', phone)) < 10 or len(set(re.sub(r'\D', '', phone)[-10:])) == 1:
        raise ValueError('type your WhatsApp number')
    email = (b.get('email') or '').strip()[:120]           # optional (7 Dec 2026, the owner: "ask email but keep optional")
    id_no = (b.get('id_no') or '').strip()[:40]             # optional (15 Dec 2026: name, ID, WhatsApp, email)
    dob = _dob(b.get('dob'))                                # their file names carry it (17 Dec 2026)
    if not dob:                                             # 18 Dec 2026, the owner: "DOB is compulsory"
        raise ValueError('choose your date of birth')
    if email and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
        raise ValueError('that email does not look right, or leave it empty')
    with tx() as c:
        token = next_counter(c, f'token:{today_s()}')
        cur = c.execute("INSERT INTO sessions(station, name, phone, email, id_no, dob, token, status, created_at, made_by) VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (sid, name, phone, email, id_no, dob, token, 'shooting', now_s(), 'the customer'))
        new = cur.lastrowid
    watcher.switch_station(sid, new)
    event('customer', f'a customer started on station {sid} (number {token})', session_id=new)
    return {'ok': True, 'id': new, 'token': token}


def _dob(v):
    """A date of birth as typed (17 12 1990, 17/12/1990, 17121990) to 1990-12-17, or None."""
    d = re.sub(r'\D', '', str(v or ''))
    if not d:
        return None
    if len(d) != 8:
        raise ValueError('type the date of birth as day, month, year: 17 12 1990')
    import datetime as _dt
    try:
        day = _dt.date(int(d[4:]), int(d[2:4]), int(d[:2]))
    except ValueError:
        raise ValueError('that date of birth does not look right')
    if not 1900 < day.year or day >= _dt.date.today():   # a date in the future, or today, is a mistake
        raise ValueError('that date of birth does not look right')
    return day.isoformat()


def _screen_target(sid, src=None):
    s = _screen_session(src, sid)
    if not s:
        raise ValueError('start first: type your name and number')
    o = _latest_order(s['id'])
    if o and o['status'] not in SCREEN_CHANGEABLE:
        raise ValueError('your photos are already chosen')
    return s


@route('POST', '/api/screen/upload', auth=False, raw=True)
def api_screen_upload(h, m, b, qs):
    """Step 1: photos the customer adds from a phone or a USB stick (choose them or drag them in)."""
    sid = int(h.headers.get('X-Station') or 0)
    if not screen_key_ok(sid, h.headers.get('X-Screen-Key') or ''):
        raise PermissionError('not this screen')
    s = _screen_target(sid, {'c': h.headers.get('X-Customer') or ''})
    path, sha, folder = _receive(h, sid, urllib.parse.unquote(h.headers.get('X-File-Name') or ''))
    try:
        dup = q1('SELECT id FROM photos WHERE sha=? AND session_id=?', (sha, s['id']))
        if dup:
            return {'ok': True, 'duplicate': True, 'photo_id': dup['id']}
        pid = watcher.import_photo(sid, path, f'up|{sha}|{s["id"]}', s['id'], sha=sha, via='added on the screen')
        return {'ok': True, 'photo_id': pid}
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _link_adder(sid, session_id, via):
    def add(path):
        sha = hashlib.sha256()
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(1 << 20), b''):
                sha.update(chunk)
        sha = sha.hexdigest()
        if q1('SELECT id FROM photos WHERE sha=? AND COALESCE(session_id, 0)=?', (sha, session_id or 0)):
            return 'duplicate'
        watcher.import_photo(sid, path, f'url|{sha}|{session_id or 0}', session_id, sha=sha, via=via)
        return 'added'
    return add


@route('POST', '/api/screen/link', auth=False)
def api_screen_link(h, m, b, qs):
    """Step 1: photos behind a shared link (Google Drive, Dropbox, Google Photos, a direct link or a zip)."""
    from . import linkin
    sid = _screen_station(b)
    s = _screen_target(sid, b)
    url = (b.get('url') or '').strip()
    if not url:
        raise ValueError('paste the link')
    job = linkin.start(url, _link_adder(sid, s['id'], 'from a link'))
    event('upload', 'photos from a link', session_id=s['id'])
    return {'ok': True, 'job': job}


@route('GET', '/api/screen/link', auth=False)
def api_screen_link_state(h, m, b, qs):
    from . import linkin
    _screen_station(qs)
    st = linkin.JOBS.get((qs.get('job') or [''])[0])
    if not st:
        raise ValueError('no such download')
    return {k: v for k, v in st.items() if k != 'finished'}


@route('POST', '/api/screen/paid', auth=False)
def api_screen_paid(h, m, b, qs):
    """Step 3: the customer says they paid. With a cashier's computer in the studio it waits for the cashier there."""
    sid = _screen_station(b)
    s = _screen_session(b, sid)
    o = _latest_order(s['id']) if s else None
    if not o or o['status'] != 'billed':
        raise ValueError('nothing to pay')
    if b.get('method') and b.get('method') not in ('cash', 'upi', 'card'):
        raise ValueError('pay by cash, UPI or card')
    method = b.get('method') or 'cash'
    # 7 Dec 2026, the owner: with a cashier's computer in the studio, Paid on the customer's screen waits for the
    # cashier to confirm the money there; with none, the customer's Paid is the payment (no PIN)
    if cashier_computer():
        x('UPDATE orders SET pay_claim=?, pay_claim_at=? WHERE id=?', (method, now_s(), o['id']))
        event('pay', f"the customer says they paid {o['total']} by {method}: waiting for the cashier", o['id'])
        return {'ok': True, 'waiting': True}
    staff.current.staff = None
    billing.pay(o['id'], method)
    jobs.on_paid(o['id'])
    return {'ok': True}


def cashier_computer():
    return bool(q1("SELECT id FROM devices WHERE home='cashier' LIMIT 1"))


@route('POST', '/api/screen/approve', auth=False)
def api_screen_approve(h, m, b, qs):
    """Step 4: the customer says the edits look good (asked only when your agent was not sure)."""
    sid = _screen_station(b)
    s = _screen_session(b, sid)
    o = _latest_order(s['id']) if s else None
    if not o or o['status'] != 'review':
        raise ValueError('nothing to check')
    jobs.approve(o['id'])
    event('approve', 'the customer said the edits look good', o['id'])
    return {'ok': True}


@route('GET', r'/media/s/(\d+)/slip', auth=False)
def media_screen_slip(h, m, b, qs):
    """The token slip of the customer on this screen (their Thank you step)."""
    from . import slip
    sid = int(m.group(1))
    if not screen_key_ok(sid, (qs.get('k') or [''])[0]):
        raise PermissionError('not this screen')
    s = _screen_session(qs, sid)
    o = _latest_order(s['id']) if s else None
    if not o or not os.path.exists(slip.path(o)):
        raise FileNotFoundError('no slip yet')
    return FileResp(slip.path(o), 'image/png', cache=0)


@route('POST', '/api/screen/slip', auth=False)
def api_screen_slip(h, m, b, qs):
    """Print the token slip again."""
    from . import slip
    sid = _screen_station(b)
    s = _screen_session(b, sid)
    o = _latest_order(s['id']) if s else None
    if not o or o['status'] in ('picked', 'billed', 'void'):
        raise ValueError('nothing to print yet')
    slip.print_slip(o['id'])
    return {'ok': True}


@route('POST', '/api/screen/done', auth=False)
def api_screen_done(h, m, b, qs):
    """Step 5: the customer has their prints; the screen is ready for the next customer. The customer is finished:
    off the screen's Customers list (closed_at), and off the camera when they were on it."""
    sid = _screen_station(b)
    s = _screen_session(b, sid)
    o = _latest_order(s['id']) if s else None
    if o and o['status'] == 'ready':
        jobs.set_order(o['id'], status='given', given_at=now_s(), given_by='the customer')
        x("UPDATE sessions SET status='closed', closed_at=? WHERE id=?", (now_s(), o['session_id']))
        event('given', 'given to the customer', o['id'])
    if s:
        x('UPDATE sessions SET closed_at=COALESCE(closed_at, ?) WHERE id=?', (now_s(), s['id']))
    if (not s and _screen_c(b) != 'new') or (s and watcher.active_session(sid) == s['id']):
        watcher.switch_station(sid, None)
    return {'ok': True}


@route('POST', '/api/link-import', area='desk')
def api_link_import(h, m, b, qs):
    """Admin, Customers: photos behind a shared link for the customer on a station (or Unassigned)."""
    from . import linkin
    sid = int(b.get('station') or 1)
    if not station_by_id(sid):
        raise ValueError('no such station')
    sess = watcher.active_session(sid)
    return {'ok': True, 'job': linkin.start((b.get('url') or '').strip(), _link_adder(sid, sess, 'from a link'))}


@route('GET', '/api/link-import')
def api_link_import_state(h, m, b, qs):
    from . import linkin
    st = linkin.JOBS.get((qs.get('job') or [''])[0])
    if not st:
        raise ValueError('no such download')
    return {k: v for k, v in st.items() if k != 'finished'}


def _screen_done_order(src):
    sid = _screen_station(src)
    s = _screen_session(src, sid)
    o = _latest_order(s['id']) if s else None
    if not o or o['status'] not in ('review', 'printing', 'ready', 'given'):
        raise ValueError('your photos are not ready yet')
    return o


@route('GET', '/api/screen/download', auth=False)
def api_screen_download(h, m, b, qs):
    """Step 5, Download all (7 Dec 2026, the owner): the finished photos as one zip."""
    import io, zipfile
    o = _screen_done_order(qs)
    folder, files = jobs.export_files(o)
    if not files:
        raise ValueError('no finished photos yet')
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, 'w', zipfile.ZIP_STORED) as z:
        for f in files:
            z.write(f, os.path.basename(f))
    name = re.sub(r'[^A-Za-z0-9 _-]', '', o['bill_no'] or f"order {o['id']}") or 'photos'
    event('download', f'{len(files)} photo(s) downloaded on the customer screen', o['id'])
    return Raw(bio.getvalue(), 'application/zip', [('Content-Disposition', f'attachment; filename="{name}.zip"')])


@route('POST', '/api/screen/print', auth=False)
def api_screen_print(h, m, b, qs):
    """Step 5, Print: every photo of the order once more, on the studio's printer."""
    o = _screen_done_order(b)
    rid = jobs.create_reprint(o['id'], jl(o['photo_ids'], []), 1, 'printed from the customer screen', 0)
    return {'ok': True, 'reprint_id': rid}


@route('GET', r'/api/screen/upi\.png', auth=False)
def api_screen_upi(h, m, b, qs):
    sid = _screen_station(qs)
    s = _screen_session(qs, sid)
    o = _latest_order(s['id']) if s else None
    if o and o['paid_at'] and float(o['paid_amount'] or 0) > 0:         # changed after payment: only the extra
        o = dict(o, total=round(max(0.0, float(o['total'] or 0) - float(o['paid_amount'] or 0)), 2))
    png = billing.upi_png(o) if o and o['status'] == 'billed' else None
    if not png:
        raise FileNotFoundError('no UPI code')
    return Raw(png, 'image/png', {'Cache-Control': 'no-store'})


@route('GET', r'/media/s/(\d+)/(\d+)/(edit|before)', auth=False)
def media_screen_edit(h, m, b, qs):
    """The edited photo, or the camera's photo in its frame, for the customer's own screen only: their photo, their latest order."""
    sid = int(m.group(1))
    if not screen_key_ok(sid, (qs.get('k') or [''])[0]):
        raise PermissionError('not this screen')
    from . import editors
    s, p = _screen_photo(sid, int(m.group(2)))
    o = _latest_order(s['id'])
    e = q1('SELECT preview FROM edits WHERE order_id=? AND photo_id=?', (o['id'], p['id'])) if o else None
    if not e or not e['preview']:
        raise FileNotFoundError('not edited yet')
    return FileResp(editors.before_path(e['preview']) if m.group(3) == 'before' else e['preview'], 'image/jpeg', cache=600)


@route('GET', r'/media/s/(\d+)/(\d+)/(thumb|preview)', auth=False)
def media_screen(h, m, b, qs):
    if not screen_key_ok(int(m.group(1)), (qs.get('k') or [''])[0]):
        raise PermissionError('not this screen')
    _, p = _screen_photo(int(m.group(1)), int(m.group(2)))
    return FileResp(p[m.group(3)], 'image/jpeg', cache=600)


# ---------------------------------------------------------------- desk (photographer)

@route('GET', '/api/desk', area='desk')
def api_desk(h, m, b, qs):
    st = settings()
    out = []
    for stn in st['stations']:
        sid = int(stn['id'])
        r = q1('SELECT * FROM stations WHERE id=?', (sid,)) or {}
        s = q1('SELECT * FROM sessions WHERE id=?', (r.get('active_session'),)) if r.get('active_session') else None
        sj = session_json(s)
        if s:
            sj['photo_list'] = [photo_json(p) for p in q('SELECT * FROM photos WHERE session_id=? ORDER BY id', (s['id'],))]
        out.append({'id': sid, 'name': stn['name'], 'hot_folder': stn.get('hot_folder'), 'last_import': r.get('last_import'),
                    'watch': (WATCHER.status.get(sid) if WATCHER else None), 'active': sj,
                    'unassigned': [photo_json(p) for p in q('SELECT * FROM photos WHERE session_id IS NULL AND station=? AND hidden=0 ORDER BY id', (sid,))]})
    recent = [session_json(s) for s in q('SELECT * FROM sessions ORDER BY id DESC LIMIT 40')]
    return {'stations': out, 'recent': recent}


@route('POST', '/api/sessions', area='desk')
def api_new_session(h, m, b, qs):
    sid = int(b.get('station', 1))
    if not station_by_id(sid):
        raise ValueError('no such station')
    name = (b.get('name') or '').strip()[:80] or 'Walk in'
    with tx() as c:
        token = next_counter(c, f'token:{today_s()}')
        cur = c.execute("INSERT INTO sessions(station, name, phone, email, token, status, created_at, made_by) VALUES(?,?,?,?,?,?,?,?)",
                        (sid, name, (b.get('phone') or '').strip()[:30], (b.get('email') or '').strip()[:120], token, 'shooting', now_s(),
                         staff.who()[2] or None))
        new = cur.lastrowid
    watcher.switch_station(sid, new)
    event('customer', f'{name} started on station {sid} (number {token})', session_id=new)
    return {'ok': True, 'id': new, 'token': token}


@route('POST', r'/api/sessions/(\d+)', area='desk')
def api_update_session(h, m, b, qs):
    sid = int(m.group(1))
    s = q1('SELECT * FROM sessions WHERE id=?', (sid,))
    if not s:
        raise ValueError('no such customer')
    dob = (b.get('dob', s.get('dob')) or '').strip()[:10]
    if dob and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', dob):
        raise ValueError('date of birth as a date, please')
    x('UPDATE sessions SET name=?, phone=?, email=?, dob=? WHERE id=?', ((b.get('name', s['name']) or '').strip()[:80], (b.get('phone', s['phone']) or '').strip()[:30],
                                                                         (b.get('email', s['email']) or '').strip()[:120], dob or None, sid))
    return {'ok': True}


@route('POST', r'/api/sessions/(\d+)/activate', area='desk')
def api_activate(h, m, b, qs):
    sid = int(m.group(1))
    s = q1('SELECT * FROM sessions WHERE id=?', (sid,))
    if not s:
        raise ValueError('no such customer')
    stn = int(b.get('station') or s['station'] or 1)
    watcher.switch_station(stn, sid)
    if s['status'] == 'closed':
        x("UPDATE sessions SET status='choosing' WHERE id=?", (sid,))
    return {'ok': True}


@route('POST', r'/api/stations/(\d+)/clear', area='desk')
def api_clear_station(h, m, b, qs):
    watcher.switch_station(int(m.group(1)), None)
    return {'ok': True}


@route('GET', r'/api/sessions/(\d+)')
def api_session(h, m, b, qs):
    s = q1('SELECT * FROM sessions WHERE id=?', (int(m.group(1)),))
    if not s:
        raise ValueError('no such customer')
    d = session_json(s)
    d['photo_list'] = [photo_json(p) for p in q('SELECT * FROM photos WHERE session_id=? ORDER BY id', (s['id'],))]
    d['orders'] = [order_json(o) for o in q('SELECT * FROM orders WHERE session_id=? ORDER BY id DESC', (s['id'],))]
    return d


def _in_open_order(ids):
    busy = set()
    for o in q("SELECT photo_ids FROM orders WHERE status != 'void'"):
        busy |= set(jl(o['photo_ids'], []))
    hit = [i for i in ids if i in busy]
    if hit:
        raise ValueError(f'{len(hit)} of these photos are already in an order; void the order first')


@route('POST', '/api/photos/move', area='desk')
def api_move(h, m, b, qs):
    ids = [int(i) for i in b.get('photo_ids', [])]
    _in_open_order(ids)
    target = int(b['session_id'])
    s = q1('SELECT * FROM sessions WHERE id=?', (target,))
    if not s or not ids:
        raise ValueError('choose photos and a customer')
    for i in ids:
        x('UPDATE photos SET session_id=?, picked=0 WHERE id=?', (target, i))
    return {'ok': True}


@route('POST', '/api/photos/hide', area='desk')
def api_hide(h, m, b, qs):
    if b.get('hidden', True):
        _in_open_order([int(i) for i in b.get('photo_ids', [])])
    for i in b.get('photo_ids', []):
        x('UPDATE photos SET hidden=?, picked=CASE WHEN ? THEN 0 ELSE picked END WHERE id=?', (1 if b.get('hidden', True) else 0, 1 if b.get('hidden', True) else 0, int(i)))
    return {'ok': True}


@route('POST', '/api/photos/pick', area='desk')
def api_staff_pick(h, m, b, qs):
    for i in b.get('photo_ids', []):
        x('UPDATE photos SET picked=? WHERE id=?', (1 if b.get('picked', True) else 0, int(i)))
    return {'ok': True}


@route('GET', r'/media/p/(\d+)/(thumb|preview|orig)')
def media_photo(h, m, b, qs):
    p = q1('SELECT * FROM photos WHERE id=?', (int(m.group(1)),))
    if not p:
        raise FileNotFoundError('no photo')
    return FileResp(p[m.group(2)], None, cache=600)


@route('GET', r'/media/e/(\d+)/(\d+)(/full)?')
def media_edit(h, m, b, qs):
    e = q1('SELECT * FROM edits WHERE order_id=? AND photo_id=?', (int(m.group(1)), int(m.group(2))))
    if not e:
        raise FileNotFoundError('no edit')
    return FileResp(e['edited'] if m.group(3) else e['preview'], 'image/jpeg', cache=3600)


@route('GET', r'/media/print/(\d+)')
def media_print(h, m, b, qs):
    p = q1('SELECT * FROM prints WHERE id=?', (int(m.group(1)),))
    if not p:
        raise FileNotFoundError('no print')
    return FileResp(p['file'], 'image/jpeg', cache=600)


# ---------------------------------------------------------------- orders

VIEWS = {
    'cashier': "status IN ('picked','billed')",
    'agent': "status IN ('paid','editing','review','printing','sending') OR (status='ready' AND error IS NOT NULL)",
    'pickup': "status='ready' OR (status='given' AND substr(given_at,1,10)=date('now','localtime'))",
    'paid_today': "substr(paid_at,1,10)=date('now','localtime')",
    'all': '1=1',
}


@route('GET', '/api/orders')
def api_orders(h, m, b, qs):
    view = qs.get('view', ['all'])[0]
    need(h, *({'cashier': ['cashier'], 'agent': ['agent'], 'pickup': ['pickup'], 'paid_today': ['report']}.get(view, ['cashier', 'agent', 'pickup', 'report'])))
    where = VIEWS.get(view, '1=1')
    term = (qs.get('q', [''])[0] or '').strip()
    args = []
    if term:
        where = f'({where}) AND (bill_no LIKE ? OR session_id IN (SELECT id FROM sessions WHERE name LIKE ? OR phone LIKE ?))' if view != 'all' else \
            '(bill_no LIKE ? OR session_id IN (SELECT id FROM sessions WHERE name LIKE ? OR phone LIKE ?))'
        t = f'%{term}%'
        args = [t, t, '%' + re.sub(r'\D', '', term)[-10:] + '%' if re.sub(r'\D', '', term) else t]
    rows = q(f'SELECT * FROM orders WHERE {where} ORDER BY id DESC LIMIT 200', args)
    return {'orders': [order_json(o) for o in rows]}


@route('GET', r'/api/orders/(\d+)')
def api_order(h, m, b, qs):
    o = q1('SELECT * FROM orders WHERE id=?', (int(m.group(1)),))
    if not o:
        raise ValueError('no such order')
    return order_json(o, full=True)


def _oid(m):
    return int(m.group(1))


@route('POST', r'/api/orders/(\d+)/reprice', area='cashier')
def api_reprice(h, m, b, qs):
    _fresh(q1('SELECT * FROM orders WHERE id=?', (_oid(m),)) or {'id': 0}, b)
    billing.reprice(_oid(m), b.get('package_id'), b.get('discount'), b.get('photo_ids'), b.get('items'))
    return {'ok': True}


@route('POST', r'/api/orders/(\d+)/bill', area='cashier')
def api_bill(h, m, b, qs):
    _fresh(q1('SELECT * FROM orders WHERE id=?', (_oid(m),)) or {'id': 0}, b)
    if b.get('package_id') or b.get('discount') is not None:
        billing.reprice(_oid(m), b.get('package_id'), b.get('discount'))
    return {'ok': True, 'bill_no': billing.make_bill(_oid(m), b.get('bill_no'))}


@route('POST', r'/api/orders/(\d+)/pay', area='cashier')
def api_pay(h, m, b, qs):
    o = q1('SELECT * FROM orders WHERE id=?', (_oid(m),))
    if o and o['status'] != 'billed' and o['paid_at']:
        raise ValueError(f"already paid {SF_time(o['paid_at'])}{' to ' + o['paid_by'] if o['paid_by'] else ''}")
    _fresh(o or {'id': 0}, b)
    billing.pay(_oid(m), b.get('method'))
    jobs.on_paid(_oid(m))
    return {'ok': True}


@route('POST', r'/api/orders/(\d+)/give-back', area='cashier')
def api_give_back(h, m, b, qs):
    """The money over the total of a paid bill was handed back to the customer."""
    _fresh(q1('SELECT * FROM orders WHERE id=?', (_oid(m),)) or {'id': 0}, b)
    return {'ok': True, 'gave': billing.give_back(_oid(m), b.get('method'))}


@route('POST', r'/api/orders/(\d+)/edit-bill', area='cashier')
def api_edit_bill(h, m, b, qs):
    """Edit the bill (Customers page, 18 Dec 2026): its lines, a discount (amount or percent) and a note. A paid bill
    keeps what was paid; more to pay shows as a balance due."""
    _fresh(q1('SELECT * FROM orders WHERE id=?', (_oid(m),)) or {'id': 0}, b)
    billing.edit_bill(_oid(m), b.get('items') or [], b.get('discount') or 0, b.get('discount_pct'), b.get('note'))
    return {'ok': True, 'order': order_json(q1('SELECT * FROM orders WHERE id=?', (_oid(m),)))}


@route('POST', r'/api/orders/(\d+)/balance', area='cashier')
def api_pay_balance(h, m, b, qs):
    """The rest of a paid bill whose total went up."""
    _fresh(q1('SELECT * FROM orders WHERE id=?', (_oid(m),)) or {'id': 0}, b)
    was = q1('SELECT status FROM orders WHERE id=?', (_oid(m),))
    paid = billing.pay_balance(_oid(m), b.get('method'))
    if was and was['status'] == 'billed':     # it was changed after paying: now paid again, it goes on to the editor
        jobs.on_paid(_oid(m))
    return {'ok': True, 'paid': paid}


@route('POST', '/api/invoices', area='cashier')
def api_new_invoice(h, m, b, qs):
    """New invoice (Customers page): a bill not tied to photos, with its own customer; optionally paid at once."""
    method = (b.get('method') or '').lower() or None
    return dict(billing.new_invoice(b.get('name'), b.get('phone'), b.get('email'), b.get('items') or [], b.get('discount') or 0,
                                    b.get('discount_pct'), b.get('note'), method), ok=True)


@route('POST', r'/api/orders/(\d+)/void', area='cashier')
def api_void(h, m, b, qs):
    if not (b.get('reason') or '').strip():
        raise ValueError('say why it is voided')
    o = q1('SELECT * FROM orders WHERE id=?', (_oid(m),))
    if o and o['paid_at']:                       # money already taken: a manager or the owner types their PIN too
        boss = staff.find_by_pin(str(b.get('manager_pin') or ''))
        if not boss or 'refund' not in staff.areas(boss):
            raise PermissionError('a paid bill needs the PIN of a manager or the owner to void')
        b['reason'] = f"{b['reason'].strip()} (allowed by {boss['name']})"
    billing.void(_oid(m), b.get('reason'), b.get('refund_amount') or 0, b.get('refund_method') or '')
    o = q1('SELECT * FROM orders WHERE id=?', (_oid(m),))
    if o and o['bill_no']:
        billing.bill_pdf(o['id'])
    return {'ok': True}


@route('POST', r'/api/orders/(\d+)/approve', area='agent')
def api_approve(h, m, b, qs):
    _fresh(q1('SELECT * FROM orders WHERE id=?', (_oid(m),)) or {'id': 0}, b)
    jobs.approve(_oid(m))
    return {'ok': True}


@route('POST', r'/api/orders/(\d+)/photo', area='agent')
def api_edit_photo(h, m, b, qs):
    jobs.edit_photo(_oid(m), int(b['photo_id']), b.get('action'), b.get('recipe') if isinstance(b.get('recipe'), dict) else None)
    return {'ok': True}


_SMALL = {}


@route('POST', r'/api/orders/(\d+)/preview', area='agent')
def api_preview(h, m, b, qs):
    """The retouch panel's live picture: the recipe on a 1000 px copy, back in about a second."""
    import io
    from PIL import Image
    pid = int(b['photo_id'])
    p = q1('SELECT * FROM photos WHERE id=?', (pid,))
    if not p or pid not in jl(q1('SELECT photo_ids FROM orders WHERE id=?', (_oid(m),))['photo_ids'], []):
        raise ValueError('not a photo of this order')
    e = q1('SELECT recipe, auto FROM edits WHERE order_id=? AND photo_id=?', (_oid(m), pid))
    a = jl(e['auto'], {}) if e else {}
    src = a.get('base') if a.get('look') and a.get('base') and os.path.exists(a.get('base')) else p['orig']
    key = (pid, src, os.path.getmtime(src))
    if key not in _SMALL:
        if len(_SMALL) > 24:
            _SMALL.pop(next(iter(_SMALL)))
        small = imaging.load(src, max_edge=1000)
        _SMALL[key] = (small, imaging.faces(small))
    small, fl = _SMALL[key]
    base = jl(e['recipe'], {}) if e else {}
    r = imaging.clamp_recipe(dict(base, **(b.get('recipe') or {})), 0.4)
    out, _ = imaging.render(small, r, fl)
    out = imaging.sharpen(out, r.get('sharpen', 0) * 0.5, 0.8)
    bio = io.BytesIO()
    out.save(bio, 'JPEG', quality=86)
    return Raw(bio.getvalue(), 'image/jpeg', {'Cache-Control': 'no-store'})


@route('POST', r'/api/orders/(\d+)/photoshop', area='agent', raw=True)
def api_photoshop(h, m, b, qs):
    """The studio's own Photoshop edit of one photo (a JPEG): used as it is for the prints and copies, and kept with
    its camera photo for the learner."""
    oid, pid = _oid(m), int((qs.get('photo_id') or ['0'])[0])
    o = q1('SELECT * FROM orders WHERE id=?', (oid,))
    e = q1('SELECT * FROM edits WHERE order_id=? AND photo_id=?', (oid, pid))
    p = q1('SELECT * FROM photos WHERE id=?', (pid,))
    if not o or not e or not p:
        raise ValueError('no edit for this photo')
    if o['status'] not in ('review', 'editing'):
        raise ValueError('this order is past the editing step')
    n = int(h.headers.get('Content-Length') or 0)
    if n < 100 or n > UPLOAD_MAX:
        raise ValueError('choose the JPEG saved from Photoshop')
    data = h.rfile.read(n)
    h._read = True
    if data[:2] != b'\xff\xd8':
        raise ValueError('save the Photoshop edit as a JPEG and try again')
    raw = session_dir(o['session_id'], 'edited', f"{oid}_{pid}_studio_upload.jpg")
    with open(raw + '.part', 'wb') as f:
        f.write(data)
    os.replace(raw + '.part', raw)
    im = imaging.load(raw)                       # turned the right way up and in sRGB (Photoshop often saves Adobe RGB)
    path = imaging.save_jpeg(im, session_dir(o['session_id'], 'edited', f"{oid}_{pid}_studio.jpg"), quality=97)
    fl = imaging.faces(im)
    a = jl(e['auto'], {}) or {}
    auto = {'look': True, 'mode': 'replaced', 'base': path, 'faces': fl, 'people': None, 'kind': a.get('kind'),
            'info': {'kind': 'replaced'}, 'auto': jobs.LOOK_NEUTRAL}
    flags = [f for f in jl(e['flags'], []) if f not in ('photoshop', 'check_backdrop')]
    jobs._render_edit(o, p, dict(jobs.LOOK_NEUTRAL), fl, 'photoshop', flags, 'The studio\u2019s own edit, used as it is', auto=auto)
    x("DELETE FROM prints WHERE order_id=? AND photo_id=? AND status IN ('ready','new')", (oid, pid))
    x('UPDATE orders SET version=COALESCE(version,1)+1 WHERE id=?', (oid,))
    event('edit', f'photo {pid}: the studio\u2019s own Photoshop edit', oid)
    s_ = q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) or {}
    studio.add_pair(p['orig'], path, o['bill_no'], s_.get('phone') or s_.get('id'), a.get('kind'))
    return {'ok': True}


@route('POST', r'/api/orders/(\d+)/retry', area='agent')
def api_retry(h, m, b, qs):
    jobs.retry(_oid(m))
    return {'ok': True}


@route('POST', r'/api/orders/(\d+)/confirm-prints', area='agent')
def api_confirm_prints(h, m, b, qs):
    jobs.confirm_prints(_oid(m), bool(b.get('came_out')))
    return {'ok': True}


@route('POST', r'/api/orders/(\d+)/given', area='pickup')
def api_given(h, m, b, qs):
    o = q1('SELECT * FROM orders WHERE id=?', (_oid(m),))
    if not o or o['status'] != 'ready':
        raise ValueError('this order is not ready yet')
    jobs.set_order(o['id'], status='given', given_at=now_s(), given_by=staff.who()[2] or None)
    x("UPDATE sessions SET status='closed', closed_at=? WHERE id=?", (now_s(), o['session_id']))
    for r in q('SELECT id FROM stations WHERE active_session=?', (o['session_id'],)):      # next shots never join a closed customer
        watcher.switch_station(r['id'], None)
    event('given', 'given to the customer', o['id'])
    return {'ok': True}


@route('POST', r'/api/orders/(\d+)/reprint', area='pickup')
def api_reprint(h, m, b, qs):
    rid = jobs.create_reprint(_oid(m), b.get('photo_ids') or [], b.get('copies') or 1, b.get('reason') or '', b.get('amount') or 0, b.get('method') or '')
    return {'ok': True, 'reprint_id': rid}


@route('POST', r'/api/orders/(\d+)/resend', area='pickup')
def api_resend(h, m, b, qs):
    ch = b.get('channel')
    if ch not in ('email', 'whatsapp'):
        raise ValueError('email or whatsapp')
    jobs.resend(_oid(m), ch)
    d = q1('SELECT * FROM deliveries WHERE order_id=? AND channel=?', (_oid(m), ch))
    if d and d['status'] == 'failed':
        raise ValueError(d['detail'])
    return {'ok': True, 'detail': d['detail'] if d else ''}


def _open_folder(o):
    folder, files = jobs.export_files(o)
    if os.name == 'nt' and os.path.isdir(folder) and not os.environ.get('REDPHOTO_TEST'):
        try:
            os.startfile(folder)
        except Exception as e:
            log.info('could not open %s: %s', folder, e)
    return folder, files


@route('POST', r'/api/orders/(\d+)/whatsapp', area='pickup')
def api_whatsapp(h, m, b, qs):
    o = q1('SELECT * FROM orders WHERE id=?', (_oid(m),))
    s = q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) if o else None
    link = delivery.wa_link(o, s or {}) if o and o['bill_no'] else None
    if not link:
        raise ValueError('no phone number for this customer')
    folder, files = _open_folder(o)
    jobs._delivery(o['id'], 'whatsapp', 'opened', f'opened WhatsApp at {now_s()[11:16]}, {len(files)} photos in {folder}')
    return {'ok': True, 'url': link, 'folder': folder, 'files': len(files)}


@route('POST', r'/api/orders/(\d+)/whatsapp-done', area='pickup')
def api_whatsapp_done(h, m, b, qs):
    jobs._delivery(_oid(m), 'whatsapp', 'sent', f'sent by staff at {now_s()[11:16]}')
    event('whatsapp', 'sent on WhatsApp by staff', _oid(m))
    return {'ok': True}


@route('POST', r'/api/orders/(\d+)/open-folder', area='pickup')
def api_open_folder(h, m, b, qs):
    o = q1('SELECT * FROM orders WHERE id=?', (_oid(m),))
    folder, files = _open_folder(o)
    return {'ok': True, 'folder': folder}


@route('GET', r'/files/bill/(\d+)')
def file_bill(h, m, b, qs):
    p = billing.bill_path(_oid(m))
    if not q1('SELECT id FROM orders WHERE id=?', (_oid(m),)):
        raise FileNotFoundError('no such bill')
    # made again each time it is opened: a name changed on the screen, a cancelled bill, a new studio address
    # must never show the old one (a few tenths of a second)
    try:
        billing.bill_pdf(_oid(m))
    except Exception as e:
        if not os.path.exists(p):
            raise
        log.warning('bill %s: kept the last PDF (%s)', _oid(m), e)
    return FileResp(p, 'application/pdf')


@route('GET', '/api/report', area='report')
def api_report(h, m, b, qs):
    return billing.report(qs.get('day', [today_s()])[0])


# ---------------------------------------------------------------- Customers and Total (17 Dec 2026, the owner: the staff side
# is three things only: Customers (today's customers, click one and everything is there, print the slip again), Total
# (money, customers, photos, prints) and Settings)

def _day(qs):
    day = (qs.get('day') or [''])[0] or today_s()
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day):
        raise ValueError('a day as a date, please')
    return day


def _order_line(o):
    if not o:
        return None
    return {'id': o['id'], 'bill_no': o['bill_no'], 'status': o['status'], 'package': (jl(o['package'], {}) or {}).get('name') or '',
            'n': len(jl(o['photo_ids'], [])), 'total': o['total'], 'paid_amount': o['paid_amount'], 'pay_method': o['pay_method'], 'pay_split': o['pay_split'],
            'paid_at': o['paid_at'], 'pay_claim': o['pay_claim'], 'balance': billing.balance(o)}


def _slip_ok(o):
    return o['status'] not in ('picked', 'billed', 'void') and bool(jl(o['photo_ids'], []))


def _where(o):
    """Where this order's photos are on the studio's drive: to edit, finished, prints."""
    from . import editors
    try:
        if editors.their_way():
            return [['Photos to edit', editors.place('edit')], ['Finished photos', editors.place('edited')], ['Prints', editors.place('print')]]
        name = editors.bill_folder(o)
        return [['Photos to edit', editors.folder('edit', name)], ['Finished photos', editors.folder('edited', name)], ['Prints', editors.folder('print', name)]]
    except Exception:
        return []


@route('GET', '/api/customers', area='desk')
def api_customers(h, m, b, qs):
    """Everyone who came in on one day, newest first, each with their latest bill."""
    from .common import money_on
    day = _day(qs)
    out = []
    for s in q('SELECT * FROM sessions WHERE substr(created_at,1,10)=? ORDER BY id DESC', (day,)):
        o = q1("SELECT * FROM orders WHERE session_id=? ORDER BY (status='void'), id DESC LIMIT 1", (s['id'],))
        n = q1('SELECT COUNT(*) n FROM photos WHERE session_id=? AND hidden=0', (s['id'],))['n']
        out.append({'id': s['id'], 'name': s['name'], 'phone': s['phone'], 'email': s['email'], 'created_at': s['created_at'],
                    'photos': n or 0, 'order': _order_line(o)})
    return {'day': day, 'today': today_s(), 'money': money_on(), 'customers': out}


@route('GET', r'/api/customers/(\d+)', area='desk')
def api_customer(h, m, b, qs):
    """One customer with everything: photos with their numbers, the slip, the bill, the payment, the edits and prints."""
    from . import slip
    from .common import money_on
    s = q1('SELECT * FROM sessions WHERE id=?', (int(m.group(1)),))
    if not s:
        raise ValueError('no such customer')
    orders = []
    for o in q("SELECT * FROM orders WHERE session_id=? ORDER BY (status='void'), id DESC", (s['id'],)):
        d = order_json(o, full=True)
        d['nos'] = {str(e['photo_id']): e['photo_no'] for e in q('SELECT photo_id, photo_no FROM edits WHERE order_id=?', (o['id'],)) if e['photo_no']}
        sp = slip.path(o)
        d['slip'] = f"/media/slip/{o['id']}?v={int(os.path.getmtime(sp))}" if os.path.exists(sp) else None
        d['slip_ok'] = _slip_ok(o)
        d['where'] = _where(o) if o['status'] not in ('picked', 'billed', 'void') and not billing.is_invoice(o) else []
        d['balance'] = billing.balance(o)
        d['invoice'] = billing.is_invoice(o)
        d.pop('events', None)
        orders.append(d)
    c = session_json(s)
    c['photo_list'] = [photo_json(p) for p in q('SELECT * FROM photos WHERE session_id=? AND hidden=0 ORDER BY id', (s['id'],))] if not orders else []
    return {'customer': c, 'orders': orders, 'money': money_on()}


@route('GET', r'/media/slip/(\d+)', area='desk')
def media_slip(h, m, b, qs):
    from . import slip
    o = q1('SELECT * FROM orders WHERE id=?', (_oid(m),))
    if not o or not os.path.exists(slip.path(o)):
        raise FileNotFoundError('no slip yet')
    return FileResp(slip.path(o), 'image/png', cache=0)


@route('POST', r'/api/orders/(\d+)/slip', area='desk')
def api_order_slip(h, m, b, qs):
    """Print the slip again (a customer or the editor lost it)."""
    from . import slip
    o = q1('SELECT * FROM orders WHERE id=?', (_oid(m),))
    if not o or not _slip_ok(o):
        raise ValueError('no slip for this bill yet: it is made once the photos go to the editor')
    if not slip.print_slip(o['id']):
        raise ValueError('the slip could not be made')
    printer = (settings().get('printing') or {}).get('token_printer') or ''
    if o['id'] in slip.FAILED:
        raise ValueError(f'the slip printer did not print it: {slip.FAILED[o["id"]]}')
    event('slip', 'slip printed again' if printer else 'slip made again (no slip printer chosen)', o['id'])
    return {'ok': True, 'printer': printer or None}


@route('GET', '/api/total', area='report')
def api_total(h, m, b, qs):
    """The Total screen: money taken (by cash, UPI, card), customers, photos and prints on one day."""
    from .common import money_on
    day = _day(qs)
    r = billing.report(day)
    photos = sum(len(jl(o['photo_ids'], [])) for o in q("SELECT photo_ids FROM orders WHERE status NOT IN ('void', 'picked', 'billed') "
                                                           "AND substr(created_at,1,10)=?", (day,)))   # ordered and paid for
    # more of the day (18 Dec 2026, the owner: "add more details"): bills, average, what is still unpaid, discounts,
    # the packages sold and the prints by size
    day_orders = q("SELECT * FROM orders WHERE status!='void' AND substr(created_at,1,10)=?", (day,))
    unpaid = [o for o in day_orders if o['bill_no'] and float(o['total'] or 0) - float(o['paid_amount'] or 0) > 0.009]
    # packages counted on the day they were paid for, like the money (18 Dec 2026 review: by made day they disagreed)
    paid_day = q("SELECT * FROM orders WHERE status!='void' AND substr(paid_at,1,10)=?", (day,))
    pk = {}
    for o in paid_day:
        main = jl(o['package'], {})
        items = jl(o.get('items'), [])
        if main.get('kind') == 'invoice':                 # a custom invoice: its own total, under one name
            lines = [('Invoices', float(o['total'] or 0))]
        else:
            others = sum(float(i.get('rate') or 0) * float(i.get('qty') or 1) for i in items)
            lines = [(main.get('name') or 'Package', max(0.0, float(o['subtotal'] or 0) - others))] + \
                    [(i['name'], float(i.get('rate') or 0) * float(i.get('qty') or 1)) for i in items if i.get('package')]
        for n, amt in lines:
            row = pk.setdefault(n, {'name': n, 'count': 0, 'amount': 0.0})
            row['count'] += 1
            row['amount'] = round(row['amount'] + amt, 2)
    bills = len(paid_day)
    return {'day': day, 'today': today_s(), 'money': money_on('report'), 'net': r['net'], 'by_method': r['by_method'],
            'customers': r['customers'], 'photos': photos, 'prints': sum(r['prints'].values()), 'orders': bills,
            'bills': bills, 'average': round(r['net'] / bills) if bills else 0, 'discounts': r['discounts'], 'refunds': r['refunds'],
            'unpaid_count': len(unpaid), 'unpaid_amount': round(sum(float(o['total'] or 0) - float(o['paid_amount'] or 0) for o in unpaid), 2),
            'packages': sorted(pk.values(), key=lambda x: (-x['count'], -x['amount']))[:12],
            'prints_by_size': r['prints'], 'invoices': sum(1 for o in paid_day if (jl(o['package'], {}).get('kind') == 'invoice'))}


# ---------------------------------------------------------------- settings and health

SECRET_KEYS = ('email_password', 'whatsapp_token')


@route('GET', '/api/settings', area='settings')
def api_settings(h, m, b, qs):
    st = settings()
    st['secrets_set'] = {k: bool(get_secret(k)) for k in SECRET_KEYS}
    st['print_sizes'] = list(PRINT_SIZES)
    st['passport_specs'] = {k: v[2] for k, v in PASSPORT_SPECS.items()}
    st['home'] = HOME
    st['look'] = _look_view()
    st['support'] = desk_view()
    return st


def _look_view():
    key = get_secret('geminiKey')
    return {'gemini': {'connected': bool(key), 'model': get_secret('geminiModel') or None, 'tail': key[-4:] if key else None,
                       'at': get_secret('geminiAt') or None},
            'learning': studio.state(), 'logo': os.path.exists(studio.LOGO), 'status': studio.status(),
            'bill_formats': {k: v[1] for k, v in billing.BILL_FORMATS.items()}}


GEMINI_API = os.environ.get('REDPHOTO_GEMINI_API') or 'https://generativelanguage.googleapis.com/v1beta'


def _gemini(path_, key, body=None):
    import urllib.error
    import urllib.request
    req = urllib.request.Request(GEMINI_API + path_, data=json.dumps(body).encode() if body else None, method='POST' if body else 'GET',
                                 headers={'x-goog-api-key': key, 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=150) as r:
            return json.loads(r.read() or b'{}')
    except urllib.error.HTTPError as e:
        try:
            msg = str((json.loads(e.read() or b'{}').get('error') or {}).get('message') or e.reason)[:200]
        except Exception:
            msg = str(e.reason)[:200]
        if e.code == 429:
            raise ValueError(f'The key works, but Gemini will not make pictures on it yet: turn on billing for its project in Google AI Studio. ({msg})')
        if e.code in (400, 401, 403):
            raise ValueError(f'Google did not accept that key: {msg}')
        raise ValueError(f'Gemini: {msg or e.code}')
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ValueError('Gemini could not be reached. Check the internet on this computer.')


def _gemini_model(models):
    """The picture model: a Pro one first (it keeps the photo best), then the newest, then a finished one over a preview."""
    ok = []
    for m_ in models:
        n_ = str(m_.get('name') or '').replace('models/', '', 1)
        if 'generateContent' in (m_.get('supportedGenerationMethods') or []) and re.search('gemini', n_, re.I) and re.search('image', n_, re.I) \
                and not re.search('imagen|embed|tts|live|audio', n_, re.I):
            ok.append(n_)
    def ver(n_):
        mm = re.search(r'gemini-(\d+(?:\.\d+)?)', n_, re.I)
        return float(mm.group(1)) if mm else 0.0
    ok.sort(key=lambda n_: (not re.search('pro', n_, re.I), -ver(n_), bool(re.search('preview|exp', n_, re.I))))
    return ok[0] if ok else None


def _grey_png(n=64):
    import base64
    import io as _io
    from PIL import Image
    bio = _io.BytesIO()
    Image.new('RGB', (n, n), (150, 150, 150)).save(bio, 'PNG')
    return base64.b64encode(bio.getvalue()).decode()


def _owner(h):
    if 'owner' not in staff.roles_of(h.staff() or {}):
        raise PermissionError('only the owner can do this')


@route('POST', '/api/settings/gemini', area='settings')
def api_gemini(h, m, b, qs):
    """Connect Gemini once: the key is checked, the best picture model picked and asked for one small test picture."""
    _owner(h)
    key = str(b.get('key') or '').strip()
    if not re.fullmatch(r'[\w.-]{20,200}', key):
        raise ValueError('Paste the whole Gemini API key')
    models, page = [], ''
    while True:
        j = _gemini('/models?pageSize=1000' + (f'&pageToken={urllib.parse.quote(page)}' if page else ''), key)
        models += j.get('models') or []
        page = j.get('nextPageToken') or ''
        if not page or len(models) >= 5000:
            break
    model = _gemini_model(models)
    if not model:
        raise ValueError('That key works, but it has no Gemini picture model')
    j = _gemini(f'/models/{model}:generateContent', key, {'contents': [{'role': 'user', 'parts': [
        {'inlineData': {'mimeType': 'image/png', 'data': _grey_png()}}, {'text': 'Give back this plain grey square as it is.'}]}],
        'generationConfig': {'responseModalities': ['IMAGE'], 'imageConfig': {'aspectRatio': '1:1'}}})
    parts = (((j.get('candidates') or [{}])[0].get('content') or {}).get('parts') or [])
    if not any((pp.get('inlineData') or pp.get('inline_data') or {}).get('data') for pp in parts):
        raise ValueError('The key works, but Gemini sent no picture back. Try again in a minute.')
    set_secret('geminiKey', key)
    set_secret('geminiModel', model)
    set_secret('geminiAt', now_s())
    event('settings', 'Gemini connected')
    return {'ok': True, 'look': _look_view()}


@route('POST', '/api/settings/gemini/off', area='settings')
def api_gemini_off(h, m, b, qs):
    _owner(h)
    for k in ('geminiKey', 'geminiModel', 'geminiAt'):
        set_secret(k, '')
    event('settings', 'Gemini disconnected')
    return {'ok': True, 'look': _look_view()}


@route('POST', '/api/learning/run', area='settings')
def api_learn(h, m, b, qs):
    studio.run_learn(force=True)
    return {'ok': True, 'look': _look_view()}


@route('POST', '/api/learning/undo', area='settings')
def api_learn_undo(h, m, b, qs):
    studio.undo_learn()
    return {'ok': True, 'look': _look_view()}


@route('POST', '/api/settings/logo', area='settings', raw=True)
def api_logo(h, m, b, qs):
    """The studio logo for the bottom right of prints and digital copies: a PNG with a see-through background."""
    n = int(h.headers.get('Content-Length') or 0)
    if n < 50 or n > 20 * 1024 * 1024:
        raise ValueError('choose the logo PNG (under 20 MB)')
    data = h.rfile.read(n)
    h._read = True
    if data[1:4] != b'PNG':
        raise ValueError('the logo must be a PNG with a see-through background')
    os.makedirs(os.path.dirname(studio.LOGO), exist_ok=True)
    with open(studio.LOGO + '.part', 'wb') as f:
        f.write(data)
    os.replace(studio.LOGO + '.part', studio.LOGO)
    event('settings', 'studio logo changed')
    return {'ok': True, 'look': _look_view()}


@route('POST', '/api/settings/logo/off', area='settings')
def api_logo_off(h, m, b, qs):
    if os.path.exists(studio.LOGO):
        os.replace(studio.LOGO, studio.LOGO + '.old')
    event('settings', 'studio logo removed')
    return {'ok': True, 'look': _look_view()}


@route('GET', '/media/logo')
def media_logo(h, m, b, qs):
    return FileResp(studio.LOGO, 'image/png', cache=0)


@route('POST', '/api/settings', area='settings')
def api_save_settings(h, m, b, qs):
    for k, v in (b.get('secrets') or {}).items():
        if k in SECRET_KEYS and isinstance(v, str):
            set_secret(k, v.strip())
    if 'stations' in b:
        sts = b['stations']
        ids = set()
        for i, s in enumerate(sts):
            s['id'] = int(s.get('id') or i + 1)
            if s['id'] in ids:
                raise ValueError('two stations have the same number')
            ids.add(s['id'])
            s['name'] = (s.get('name') or f'Studio {s["id"]}').strip()
            s['hot_folder'] = (s.get('hot_folder') or '').strip()
        if not sts:
            raise ValueError('keep at least one station')
        replace_settings_key('stations', sts)
    if 'packages' in b:
        pk = b['packages']
        seen = set()
        for p in pk:
            p['id'] = re.sub(r'[^a-z0-9_-]', '', (p.get('id') or p.get('name') or 'pkg').lower().replace(' ', '-'))[:30] or 'pkg'
            while p['id'] in seen:
                p['id'] += '-2'
            seen.add(p['id'])
            if p.get('kind') not in ('print', 'digital', 'passport'):
                raise ValueError(f"package {p.get('name')}: kind must be print, digital or passport")
            if p['kind'] == 'print' and p.get('print_size') not in PRINT_SIZES:
                raise ValueError(f"package {p.get('name')}: print size must be one of {', '.join(PRINT_SIZES)}")
            if p['kind'] == 'passport' and p.get('spec', '35x45') not in PASSPORT_SPECS:
                raise ValueError(f"package {p.get('name')}: passport size must be one of {', '.join(PASSPORT_SPECS)}")
            for k in ('price', 'extra_price'):
                p[k] = float(p.get(k) or 0)
                if p[k] < 0:
                    raise ValueError(f"package {p.get('name')}: a price cannot be below 0")
            for k in ('photos', 'copies', 'sheets'):
                if k in p:
                    p[k] = max(0 if k == 'photos' else 1, int(p.get(k) or 0))
        replace_settings_key('packages', pk)
    rest = {k: v for k, v in b.items() if k in ('studio', 'billing', 'editing', 'printing', 'email', 'whatsapp', 'screen', 'retention_days', 'folders', 'money', 'noritsu')}
    if isinstance(b.get('rate_card'), list):         # the studio's price list (their RATE CARD, 17 Dec 2026)
        replace_settings_key('rate_card', [{'group': str(r.get('group') or ''), 'code': str(r.get('code') or ''), 'name': str(r.get('name') or ''),
                                            'rate': (float(r['rate']) if r.get('rate') not in (None, '') else None), 'unit': str(r.get('unit') or '')}
                                           for r in b['rate_card'] if r.get('code') or r.get('name')])
    if isinstance(rest.get('folders'), dict):
        rest['folders'] = {'root': str(rest['folders'].get('root') or '').strip().strip('"')}      # the rest: /api/folders/choose
    if rest:
        save_settings(rest)
    return {'ok': True}


@route('POST', '/api/folders/check', area='settings')
def api_folders_check(h, m, b, qs):
    """Settings, Studio folders: which folder does which job, and whether each one opens."""
    from . import editors
    try:
        editors.ensure()
    except OSError:
        pass                                             # the row says which one does not open
    return editors.view()


# 17 Dec 2026, the owner: "for where edited files are, where raw files are and all, add a file explorer as well on the
# left of the app". It only looks: it lists the studio's folders and shows a picture, never changes or deletes a file.
FILE_KINDS = (('camera', 'Camera (raw)'), ('edit', 'To edit'), ('edited', 'Edited'), ('print', 'Print'), ('bank', 'Photo bank'))


def _file_place(kind, sub):
    from . import editors
    if kind not in dict(FILE_KINDS):
        raise ValueError('which folder?')
    top = editors.place(kind)
    full = os.path.normpath(os.path.join(top, sub or ''))
    try:
        inside = os.path.commonpath([full.lower(), top.lower()]) == top.lower()
    except ValueError:
        inside = False
    if not inside:
        raise PermissionError('only inside the studio folders')
    return top, full


@route('GET', '/api/files', area='settings')
def api_files(h, m, b, qs):
    from . import editors
    kind = (qs.get('kind') or ['edited'])[0]
    sub = (qs.get('sub') or [''])[0]
    top, full = _file_place(kind, sub)
    items = []
    try:
        with os.scandir(full) as it:
            for e in it:
                if e.name.startswith(('.', '~')) or e.name in ('Thumbs.db', 'desktop.ini') or e.name.endswith(('.part', '.tmp')):
                    continue
                try:
                    st = e.stat()
                except OSError:
                    continue
                items.append({'name': e.name, 'dir': e.is_dir(), 'size': 0 if e.is_dir() else st.st_size, 'mtime': st.st_mtime,
                              'sub': os.path.relpath(e.path, top)})
    except OSError:
        return {'kind': kind, 'kinds': [{'kind': k, 'label': l, 'path': editors.place(k)} for k, l in FILE_KINDS], 'path': full, 'sub': sub,
                'up': None, 'items': [], 'error': 'this folder cannot be opened from the main computer'}
    items.sort(key=lambda i: (not i['dir'], -i['mtime']))
    up = os.path.dirname(sub.rstrip('\\/')) if sub else None
    return {'kind': kind, 'kinds': [{'kind': k, 'label': l, 'path': editors.place(k)} for k, l in FILE_KINDS], 'path': full,
            'sub': sub, 'up': up, 'items': items[:400], 'more': max(0, len(items) - 400)}


@route('GET', '/media/file', area='settings')
def media_file(h, m, b, qs):
    _, full = _file_place((qs.get('kind') or [''])[0], (qs.get('sub') or [''])[0])
    if not os.path.isfile(full):
        raise FileNotFoundError('not there')
    if not full.lower().endswith(('.jpg', '.jpeg', '.png', '.webp', '.gif', '.tif', '.tiff', '.txt', '.pdf')):
        raise PermissionError('only pictures, notes and bills open here')
    if full.lower().endswith(('.tif', '.tiff')):
        from . import imaging
        import io as _io
        im = imaging.load(full, 2400)
        buf = _io.BytesIO()
        im.save(buf, 'JPEG', quality=88)
        return Raw(buf.getvalue(), 'image/jpeg')
    return FileResp(full, None, cache=0)


@route('POST', '/api/folders/choose', area='settings')
def api_folders_choose(h, m, b, qs):
    """One job gets a folder (blank path: back to the usual one), or the customers' folders get another name."""
    from . import editors
    if 'customer' in b:
        editors.choose_names(b['customer'])
    else:
        editors.choose(b.get('kind'), b.get('path'))
    return dict(editors.view(), stations=settings()['stations'])


@route('POST', '/api/folders/print', area='settings')
def api_folders_print(h, m, b, qs):
    """Settings, Print folders: the folder for one print size, or blank for the usual one."""
    from . import editors
    return {'ok': True, 'print_by_size': editors.choose_print(b.get('key'), b.get('path'))}


@route('POST', '/api/folders/paramount', area='settings')
def api_folders_paramount(h, m, b, qs):
    """Their own folders and file names in one go (their server's address, as \\\\192.168.10.100)."""
    from . import editors
    return dict(editors.preset_paramount(b.get('server') or ''), stations=settings()['stations'])


@route('POST', '/api/folders/look', area='settings')
def api_folders_look(h, m, b, qs):
    """The folder picker: the folders inside one folder of the main computer or the network, or its drives."""
    path = str(b.get('path') or '').strip().strip('"')
    if not path:
        import string
        return {'path': '', 'up': None, 'folders': [{'name': f'{d}:', 'path': f'{d}:\\'} for d in string.ascii_uppercase if os.path.isdir(f'{d}:\\')]}
    path = os.path.normpath(path)
    try:
        with os.scandir(path) as it:
            names = sorted((e.name for e in it if e.is_dir() and not e.name.startswith(('.', '$')) and e.name != 'System Volume Information'), key=str.lower)
    except OSError:
        raise ValueError(f'{path} cannot be opened from the main computer')
    up = os.path.dirname(path)
    return {'path': path, 'up': '' if up == path else up, 'folders': [{'name': n, 'path': os.path.join(path, n)} for n in names[:500]]}


@route('POST', '/api/move/code', area='settings')
def api_move_code(h, m, b, qs):
    from . import move
    from server import lan_ips
    return dict(move.make_code(), addresses=lan_ips(), computer=socket.gethostname())


@route('GET', '/api/move', area='settings')
def api_move(h, m, b, qs):
    from . import move
    return dict(move.status, sent=move.sent['at'])


@route('POST', '/api/move/bring', area='settings')
def api_move_bring(h, m, b, qs):
    from . import move
    return move.bring(b.get('address'), b.get('code'))


@route('GET', '/api/move/studio', auth=False)
def api_move_studio(h, m, b, qs):
    """The new main computer fetches the studio with the one time code shown on this one."""
    from . import move
    move.send(h, (qs.get('code') or [''])[0])
    return SENT


@route('GET', '/api/printers', area='settings')
def api_printers(h, m, b, qs):
    return {'printers': printing.list_printers()}


@route('POST', '/api/test-print', area='settings')
def api_test_print(h, m, b, qs):
    from PIL import Image, ImageDraw
    from . import imaging
    size = b.get('size') or '6x4'
    if size not in PRINT_SIZES:
        raise ValueError('unknown size')
    dpi = int(settings()['printing'].get('dpi') or 300)
    w, hh = imaging.print_px(size, dpi)
    im = Image.new('RGB', (w, hh), 'white')
    d = ImageDraw.Draw(im)
    for i in range(0, 11):                          # grey steps, colour patches and a frame 2 mm in from the edge
        v = int(255 * i / 10)
        d.rectangle([int(w * 0.1 + i * w * 0.07), int(hh * 0.12), int(w * 0.1 + (i + 1) * w * 0.07), int(hh * 0.22)], fill=(v, v, v))
    for i, c in enumerate([(220, 40, 40), (40, 170, 70), (40, 80, 220), (240, 200, 40), (200, 60, 200), (40, 200, 220)]):
        d.rectangle([int(w * 0.1 + i * w * 0.13), int(hh * 0.28), int(w * 0.1 + (i + 1) * w * 0.13) - 6, int(hh * 0.38)], fill=c)
    mm2 = int(dpi * 2 / 25.4)
    d.rectangle([mm2, mm2, w - mm2, hh - mm2], outline=(0, 0, 0), width=3)
    d.text((int(w * 0.1), int(hh * 0.5)), f'RedPhoto Studio test print {size}\nThe black frame should sit 2 mm in from every edge.\n{now_s()}',
           fill=(30, 30, 30), font=imaging._font(int(dpi * 0.14)))
    path = os.path.join(HOME, 'outbox', f'test-print-{size}.jpg')
    imaging.save_jpeg(im, path, 95, dpi)
    return {'ok': True, 'detail': printing.send(path, size, 1, f'RedPhoto Studio test print {size}')}


@route('POST', '/api/test-email', area='settings')
def api_test_email(h, m, b, qs):
    to = (b.get('to') or '').strip()
    if '@' not in to:
        raise ValueError('type an email address')
    from PIL import Image
    path = os.path.join(HOME, 'outbox', 'test-email.jpg')
    Image.new('RGB', (600, 400), (31, 138, 76)).save(path, 'JPEG')
    fake_order = {'id': 0, 'bill_no': 'TEST'}
    st = settings()
    was = st['email'].get('enabled')
    detail = delivery.send_email(fake_order, {'name': 'Test', 'email': to}, [path])
    return {'ok': True, 'detail': detail + ('' if was else ' (email sending is still switched off for orders)')}


@route('POST', '/api/pin')
def api_pin(h, m, b, qs):
    """Changes the signed in person's own PIN (this signs them out on other computers)."""
    me = h.staff()
    staff.change_own_pin(me['id'], str(b.get('old', '')), str(b.get('new', '')))
    me = q1('SELECT * FROM staff WHERE id=?', (me['id'],))
    return Raw(b'{"ok": true}', 'application/json', _cookie_headers(me, h.device()))


@route('GET', '/api/health')
def api_health(h, m, b, qs):
    return {'checks': health_checks(), 'time': now_s()}


@route('GET', '/api/connections', area='settings')
def api_connections(h, m, b, qs):
    """Settings, Connections: each outside thing the studio uses, connected or not, and where to connect it."""
    st = settings()
    by = {c['name']: c for c in health_checks()}
    rows = []
    a = by.get('Editing agent') or {}
    rows.append({'key': 'agent', 'name': 'Your agent', 'ok': bool(a.get('ok')), 'text': a.get('text') or '', 'go': 'Sign in'})
    from . import editors
    fv = editors.view()['rows']
    bad = [r['path'] for r in fv if not r['ok']]
    rows.append({'key': 'folders', 'name': 'Studio folders', 'ok': not bad, 'text': 'cannot open ' + ', '.join(bad) if bad else ', '.join(r['name'] for r in fv), 'go': 'Set up', 'sec': 'Studio folders'})
    upi = st['billing'].get('upi_id') or ''
    if (st.get('money') or {}).get('on'):
        rows.append({'key': 'upi', 'name': 'UPI QR on the Pay step', 'ok': bool(upi), 'text': upi or 'no UPI id yet', 'go': 'Add UPI id', 'sec': 'Billing'})
    for name, sec, go in (('Printer', 'Printing', 'Choose'), ('WhatsApp', 'WhatsApp', 'Set up'), ('Email', 'Email', 'Set up')):
        c = by.get(name) or {}
        ok = bool(c.get('ok')) and not (name == 'Email' and (c.get('text') or '') == 'off')
        text = c.get('text') or ''
        if name == 'WhatsApp' and st['whatsapp'].get('mode') != 'cloud':      # the staff button is not automatic
            ok, text = False, 'staff press Send for each customer; sending by itself needs WhatsApp Business (Meta) set up below'
        rows.append({'key': name.lower(), 'name': name, 'ok': ok, 'text': text, 'go': go, 'sec': sec})
    cams = [c for n, c in by.items() if n.startswith('Camera folder')]
    rows.append({'key': 'camera', 'name': 'Camera folder', 'ok': bool(cams) and all(c['ok'] for c in cams),
                 'text': '; '.join(c['text'] for c in cams) or 'no station', 'go': 'Set up', 'sec': 'Cameras'})
    return {'rows': rows}


@route('POST', '/api/connections/agent', area='settings')
def api_connect_agent(h, m, b, qs):
    if h.client_address[0] not in ('127.0.0.1', '::1'):
        raise ValueError('sign your agent in on the main computer itself')
    agent.open_sign_in()
    return {'ok': True}


def health_checks():
    """The system check: Settings shows it, and the desktop app sends it to the tracker (app/report.py)."""
    st = settings()
    checks = []
    for stn in st['stations']:
        r = q1('SELECT last_import FROM stations WHERE id=?', (int(stn['id']),)) or {}
        folder = stn.get('hot_folder') or ''
        ok = bool(folder) and os.path.isdir(folder)
        txt = (WATCHER.status.get(int(stn['id'])) if WATCHER else '') or ''
        checks.append({'name': f"Camera folder, {stn['name']}", 'ok': ok and txt == 'watching',
                       'text': f"{folder or 'not set'} ({txt or 'not started'}; last photo {r.get('last_import') or 'none yet'})"})
    pp = printing.printer_problem()
    checks.append({'name': 'Printer', 'ok': pp is None, 'text': pp or f"{st['printing'].get('mode')}: {st['printing'].get('printer') or st['printing'].get('hot_folder') or 'saved files'}"})
    a = agent.status()
    checks.append({'name': 'Editing agent', 'ok': a['ok'], 'text': a['text']})
    if studio.on():
        ls = studio.status()
        checks.append({'name': 'Studio look', 'ok': bool(ls['photocraft'] and ls['rembg']),
                       'text': ', '.join([f"colour table {ls['table']}", 'backdrop fill ready' if ls['photocraft'] else 'PhotoCraft missing: backdrop gaps get a plainer fill',
                                          'cut-out ready' if ls['rembg'] else 'cut-out model missing'])})
        checks.append({'name': 'Gemini', 'ok': True, 'text': f"connected ({ls['gemini_model']})" if ls['gemini'] else 'not connected (optional)'})
    em = st['email']
    eok = (not em.get('enabled')) or bool(em.get('host') and (em.get('user') or em.get('from_email')))
    checks.append({'name': 'Email', 'ok': eok, 'text': ('on, ' + (em.get('from_email') or em.get('user') or '')) if em.get('enabled') else 'off'})
    wa = st['whatsapp']
    wtxt = {'assisted': 'staff send button', 'cloud': 'Cloud API' + (' (dry run, nothing sent)' if wa.get('dry_run', True) else ''), 'off': 'off'}.get(wa.get('mode'), wa.get('mode'))
    wok = wa.get('mode') != 'cloud' or wa.get('dry_run', True) or bool(get_secret('whatsapp_token') and wa.get('phone_number_id'))
    checks.append({'name': 'WhatsApp', 'ok': wok, 'text': wtxt})
    free = shutil.disk_usage(HOME).free / 1e9
    checks.append({'name': 'Disk space', 'ok': free > 10, 'text': f'{free:.0f} GB free where photos are kept ({HOME})'})
    bk = sorted(f for f in os.listdir(BACKUP_DIR) if f.endswith('.db') and not f.startswith('studio-before-')) if os.path.isdir(BACKUP_DIR) else []
    checks.append({'name': 'Daily backup', 'ok': bool(bk), 'text': bk[-1] if bk else 'none yet'})
    failed = q1("SELECT COUNT(*) n FROM jobs WHERE status IN ('failed','waiting')")['n']
    checks.append({'name': 'Stuck work', 'ok': failed == 0, 'text': f'{failed} job(s) need a person' if failed else 'none'})
    return checks


def SF_time(t):
    return (t or '')[11:16]


# ---------------------------------------------------------------- photos in by hand and from other computers

def _receive(h, station, name):
    """Streams an upload into a temp file, with its SHA-256. Returns (path, sha, folder)."""
    n = int(h.headers.get('Content-Length') or 0)
    if n <= 0 or n > UPLOAD_MAX:
        raise ValueError('no photo, or bigger than 250 MB')
    name = os.path.basename((name or 'photo.jpg').replace('\\', '/'))[:120] or 'photo.jpg'
    if not imaging.is_photo(name):
        raise ValueError(f'{name} is not a photo (JPEG, PNG, TIFF, HEIC or camera RAW)')
    folder = os.path.join(HOME, 'inbox', uuid.uuid4().hex)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    sha = hashlib.sha256()
    left = n
    with open(path, 'wb') as f:
        while left:
            chunk = h.rfile.read(min(left, 1 << 20))
            if not chunk:
                break
            sha.update(chunk)
            f.write(chunk)
            left -= len(chunk)
    h._read = True
    if left:
        shutil.rmtree(folder, ignore_errors=True)
        raise ValueError('the upload stopped half way')
    return path, sha.hexdigest(), folder


@route('POST', '/api/upload', area='desk', raw=True)
def api_upload(h, m, b, qs):
    """Photos added by hand on the Desk (drag and drop or choose files): one file per request."""
    station = int(h.headers.get('X-Station') or 1)
    if not station_by_id(station):
        raise ValueError('no such station')
    target = h.headers.get('X-Session')
    sess = int(target) if target and target.isdigit() else watcher.active_session(station)
    if sess and not q1('SELECT id FROM sessions WHERE id=?', (sess,)):
        raise ValueError('no such customer')
    path, sha, folder = _receive(h, station, urllib.parse.unquote(h.headers.get('X-File-Name') or ''))
    try:
        dup = q1('SELECT id, session_id FROM photos WHERE sha=? AND COALESCE(session_id, 0)=?', (sha, sess or 0))
        if dup:
            return {'ok': True, 'duplicate': True, 'photo_id': dup['id']}
        pid = watcher.import_photo(station, path, f'up|{sha}|{sess or 0}', sess, sha=sha, via='added by hand')
        event('upload', f'{os.path.basename(path)} added by hand', session_id=sess)
        return {'ok': True, 'photo_id': pid}
    finally:
        shutil.rmtree(folder, ignore_errors=True)


@route('POST', '/api/link/upload', auth=False, raw=True)
def api_link_upload(h, m, b, qs):
    """The camera link on another computer sends each new photo here. The photo goes to the customer who was on that
    station when it was shot (its time moved onto this PC's clock), or to Unassigned when that is not clear."""
    station = int(h.headers.get('X-Station') or 0)
    keys = get_secret('link_keys', {}) or {}
    want = keys.get(str(station))
    import hmac as _h
    if not want or not _h.compare_digest(str(want), str(h.headers.get('X-Link-Key') or '')):
        raise PermissionError('wrong camera link key; download the camera link again from Settings')
    path, sha, folder = _receive(h, station, urllib.parse.unquote(h.headers.get('X-File-Name') or ''))
    try:
        dup = q1('SELECT id FROM photos WHERE sha=?', (sha,))
        if dup:
            return {'ok': True, 'duplicate': True, 'photo_id': dup['id']}
        try:
            offset = time.time() - float(h.headers.get('X-Client-Now'))
            shot = dt.datetime.fromtimestamp(float(h.headers.get('X-File-Mtime')) + offset).replace(microsecond=0)
        except Exception:
            shot = now()
        sess = watcher.session_at(station, shot)
        pid = watcher.import_photo(station, path, f'link|{sha}', sess, sha=sha, shot_at=shot.isoformat(sep=' '), via='camera link')
        return {'ok': True, 'photo_id': pid, 'session_id': sess}
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _link_key(station, new=False):
    keys = get_secret('link_keys', {}) or {}
    if new or not keys.get(str(station)):
        keys[str(station)] = _secrets.token_urlsafe(18)
        set_secret('link_keys', keys)
    return keys[str(station)]


@route('GET', '/api/link', area='settings')
def api_link(h, m, b, qs):
    return {'stations': [{'id': s['id'], 'name': s['name'], 'bat': f"/api/link/bat?s={s['id']}"} for s in settings()['stations']]}


@route('POST', '/api/link/newkey', area='settings')
def api_link_newkey(h, m, b, qs):
    _link_key(int(b.get('s') or 1), new=True)
    event('camera link', f"new camera link key for station {b.get('s')}; download the camera link again on that computer")
    return {'ok': True}


@route('GET', '/api/link/bat', area='settings')
def api_link_bat(h, m, b, qs):
    """A ready to run camera link for another computer, with this hub's address and the station key inside."""
    sid = int((qs.get('s') or ['1'])[0])
    stn = station_by_id(sid)
    if not stn:
        raise ValueError('no such station')
    hub = f"http://{h.headers.get('Host')}"
    key = _link_key(sid)
    text = (f'@echo off\r\nrem RedPhoto Studio camera link for {stn["name"]}. Keep this window open while shooting.\r\n'
            f'title RedPhoto camera link: {stn["name"]}\r\n'
            f'set FOLDER=%USERPROFILE%\\Pictures\\RedPhoto Camera\r\n'
            f'powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -UseBasicParsing {hub}/static/tools/camera-link.ps1 -OutFile $env:TEMP\\redphoto-camera-link.ps1"\r\n'
            f'powershell -NoProfile -ExecutionPolicy Bypass -File "%TEMP%\\redphoto-camera-link.ps1" -Hub {hub} -Station {sid} -Key {key} -Folder "%FOLDER%"\r\n'
            'pause\r\n')
    return Raw(text.encode('utf-8'), 'application/octet-stream',
               [('Content-Disposition', f'attachment; filename="RedPhoto camera link - {re.sub(r"[^A-Za-z0-9 ]", "", stn["name"])}.bat"')])


# ---------------------------------------------------------------- the desktop app (this computer only)
# The desktop app (desktop/main.cjs + tracker.cjs) starts this server with a key of its own (REDPHOTO_DESKTOP_KEY) and
# reads the report for its makers' tracker here, takes a backup before an update, and tells the screens about updates
# (DESK: shown in the sidebar and in Settings, Updates and support). Only from this computer, only with that key.

DESK = {'state': {}, 'want': None, 'at': 0.0}


def _desktop(h):
    from . import report as _r  # noqa: F401  (the error lines are counted from the first call on)
    key = os.environ.get('REDPHOTO_DESKTOP_KEY') or ''
    if not key or h.client_address[0] not in ('127.0.0.1', '::1') or not _secrets.compare_digest(h.headers.get('X-Desktop-Key') or '', key):
        raise PermissionError('only the desktop app on this computer')


@route('GET', '/api/desktop/report', auth=False)
def api_desktop_report(h, m, b, qs):
    _desktop(h)
    from . import report
    g = lambda k, d='': (qs.get(k) or [d])[0]
    return report.report(int(g('since', '0') or 0), int(g('esince', '0') or 0), g('boot'), min(400, int(g('limit', '200') or 200)))


@route('GET', '/api/desktop/busy', auth=False)
def api_desktop_busy(h, m, b, qs):
    _desktop(h)
    from . import report
    return report.busy()


@route('POST', '/api/desktop/backup', auth=False)
def api_desktop_backup(h, m, b, qs):
    _desktop(h)
    from . import report
    return {'ok': True, 'file': report.backup(b.get('tag') or 'update')}


@route('POST', '/api/desktop/event', auth=False)
def api_desktop_event(h, m, b, qs):
    """The desktop app's own lines (an update went in, the tracker could not be reached) in the studio's record."""
    _desktop(h)
    event(str(b.get('kind') or 'app')[:20], str(b.get('text') or '')[:400])
    return {'ok': True}


@route('POST', '/api/desktop/state', auth=False)
def api_desktop_state(h, m, b, qs):
    """The desktop app's update and tracker state, for the screens. A new step (downloaded, installing) refreshes them."""
    _desktop(h)
    new = b if isinstance(b, dict) else {}
    old = DESK['state']
    DESK['state'] = new
    seen = lambda s: {k: v for k, v in (s.get('update') or {}).items() if k != 'checked'}   # the step, the version, the download's percent
    if seen(old) != seen(new):
        from .common import bump
        bump()
    return {'ok': True}


@route('GET', '/api/desktop/ping', auth=False)
def api_desktop_ping(h, m, b, qs):
    """Every few seconds from the desktop app: a button someone pressed on a screen (Restart to update, Look for updates),
    and whether the support chat has something to carry now."""
    _desktop(h)
    from . import support
    want, DESK['want'] = DESK['want'], None
    return {'want': want, 'chat': support.ping()}


@route('GET', '/api/desktop/chat', auth=False)
def api_desktop_chat_out(h, m, b, qs):
    """The support chat's new messages for Red Dot (the desktop app takes them to the tracker)."""
    _desktop(h)
    from . import support
    return support.outbox()


@route('POST', '/api/desktop/chat', auth=False)
def api_desktop_chat_in(h, m, b, qs):
    """The desktop app's answer: which messages reached the tracker, Red Dot's new ones. look: run the look for
    problems now (the self test)."""
    _desktop(h)
    from . import support
    if b.get('look'):
        return {'ok': True, 'found': support.watch(force=True)}
    return support.carried(b.get('sent'), b.get('incoming'))


@route('POST', '/api/desktop/request', area='settings')
def api_desktop_request(h, m, b, qs):
    what = b.get('what')
    if what not in ('restart-update', 'check'):
        raise ValueError('unknown request')
    if not os.environ.get('REDPHOTO_DESKTOP_KEY'):
        raise ValueError('updates come through the RedPhoto Studio desktop app; this copy was started without it')
    DESK['want'], DESK['at'] = what, time.time()
    event('update', 'restart to update pressed' if what == 'restart-update' else 'look for updates pressed')
    return {'ok': True}


def desk_view():
    """What the screens show about updates (sidebar card, Settings)."""
    s = DESK['state'] or {}
    u = s.get('update') or {}
    return {'desktop': bool(os.environ.get('REDPHOTO_DESKTOP_KEY')), 'version': s.get('version') or '', 'update': {
        'state': u.get('state') or 'idle', 'version': u.get('version') or '', 'progress': u.get('progress') or 0,
        'error': u.get('error') or '', 'forced': bool(u.get('forced')), 'checked': u.get('checked') or ''},
        'auto': s.get('auto', True), 'tracker': s.get('tracker') or {}}


# ---------------------------------------------------------------- the handler

class Handler(BaseHTTPRequestHandler):
    server_version = 'RedPhoto/1'
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        pass

    def _cookie(self, name='sf'):
        for part in (self.headers.get('Cookie') or '').split(';'):
            k, _, v = part.strip().partition('=')
            if k == name:
                return v
        return ''

    def device(self):
        if not hasattr(self, '_dev'):
            self._dev = staff.device_for(self._cookie('sfd'), create=False)[0]
        return self._dev

    def admin(self):
        """The admin portal is open on this computer (admin password given in the last half hour)."""
        if not hasattr(self, '_adm'):
            self._adm = bool(self.staff()) and ((settings().get('access') or {}).get('open', True) or staff.admin_ok(self._cookie('sfa'), self.device()))
        return self._adm

    def staff(self):
        if not hasattr(self, '_who'):
            self._who = staff.check_cookie(self._cookie('sf'), self.device()) or staff.by_job(self.device())
            if not self._who and (settings().get('access') or {}).get('open', True):     # no passwords (17 Dec 2026)
                self._who = q1("SELECT * FROM staff WHERE active=1 AND roles LIKE '%owner%' ORDER BY id LIMIT 1")
        return self._who

    def discard_body(self):
        """A refused request still has its body on the line (an upload): read it away so the answer gets through."""
        if self.command != 'POST' or getattr(self, '_read', False):
            return
        self._read = True
        left = int(self.headers.get('Content-Length') or 0)
        if left > UPLOAD_MAX:
            self.close_connection = True
            return
        while left > 0:
            chunk = self.rfile.read(min(left, 1 << 20))
            if not chunk:
                break
            left -= len(chunk)

    def send_json(self, obj, status=200, headers=None):
        if status >= 400:
            try:
                self.discard_body()
            except Exception:
                self.close_connection = True
        data = json.dumps(obj, ensure_ascii=False, default=str).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def send_file(self, path, ctype=None, cache=0):
        if not path or not os.path.isfile(path):
            return self.send_json({'error': 'not found'}, 404)
        ctype = ctype or mimetypes.guess_type(path)[0] or 'application/octet-stream'
        size = os.path.getsize(path)
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(size))
        self.send_header('Cache-Control', f'private, max-age={cache}' if cache else 'no-cache')
        self.end_headers()
        with open(path, 'rb') as f:
            shutil.copyfileobj(f, self.wfile, 256 * 1024)

    def do_GET(self):
        self.handle_any('GET')

    def do_POST(self):
        self.handle_any('POST')

    def handle_any(self, method):
        u = urllib.parse.urlsplit(self.path)
        path = u.path.rstrip('/') or '/'
        qs = urllib.parse.parse_qs(u.query)
        for k in ('_dev', '_who', '_read', '_adm'):              # one connection can carry several requests
            self.__dict__.pop(k, None)
        staff.current.staff = staff.current.device = None
        try:
            if method == 'POST':                        # another web site must not post into the studio
                origin = self.headers.get('Origin')
                if origin and origin != 'null' and urllib.parse.urlsplit(origin).netloc != self.headers.get('Host'):
                    return self.send_json({'error': 'not from this studio'}, 403)
            staff.current.staff, staff.current.device = self.staff(), self.device()
            dev = self.device()
            if method == 'GET' and path == '/' and dev and job_url(dev):
                self.send_response(302)                 # a computer with a job opens its own screen
                self.send_header('Location', job_url(dev))
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            if method == 'GET' and path == '/' and (self.client_address[0] in ('127.0.0.1', '::1')
                                                    or (settings().get('access') or {}).get('open', True)):
                # the studio's main computer opens the customer's own five steps (7 Dec 2026); others went to Admin.
                # 17 Dec 2026, the owner: three monitors in front, the app opened on all three: with no passwords every
                # computer without a job opens the customer screen too (each one can work its own customer)
                sid = (settings()['stations'] or [{'id': 1}])[0]['id']
                self.send_response(302)
                self.send_header('Location', f'/screen?s={sid}&k={screen_key(sid)}')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            if method == 'GET' and path in PAGES:
                area = PAGE_AREAS.get(path)
                if path in ADMIN_PAGES and self.staff() and not self.admin():
                    self.send_response(302)
                    self.send_header('Location', '/admin?next=' + urllib.parse.quote(path))
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                if path not in OPEN_PAGES and self.staff() and area and area not in staff.screen_areas(self.staff(), self.admin()):
                    self.send_response(302)
                    self.send_header('Location', '/')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                if path not in OPEN_PAGES and not self.staff():
                    self.send_response(302)
                    self.send_header('Location', '/login?next=' + urllib.parse.quote(self.path))
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                return self.send_file(os.path.join(WEB, PAGES[path]), 'text/html; charset=utf-8')
            if method == 'GET' and path.startswith('/static/'):
                full = os.path.realpath(os.path.join(WEB, urllib.parse.unquote(path[len('/static/'):])))
                web = os.path.realpath(WEB)
                try:
                    inside = os.path.commonpath([full, web]) == web
                except ValueError:                    # another drive
                    inside = False
                if not inside:
                    return self.send_json({'error': 'not found'}, 404)
                return self.send_file(full, None, cache=0)
            for meth, rx, fn, auth, area, raw in ROUTES:
                if meth != method:
                    continue
                mm = rx.match(path)
                if not mm:
                    continue
                if auth and not self.staff():
                    return self.send_json({'error': 'sign in with your staff PIN'}, 401)
                if area in staff.ADMIN_AREAS and not self.admin():
                    return self.send_json({'error': 'the admin portal is locked', 'admin': True}, 403)
                if area and area not in staff.screen_areas(self.staff(), self.admin()):
                    return self.send_json({'error': 'your role cannot open this; ask the owner or a manager'}, 403)
                body = {}
                if method == 'POST' and not raw:
                    n = int(self.headers.get('Content-Length') or 0)
                    if n > 5_000_000:
                        return self.send_json({'error': 'too big'}, 413)
                    if n < 0:
                        self.close_connection = True
                        return self.send_json({'error': 'bad request'}, 400)
                    raw = self.rfile.read(n) if n else b''
                    self._read = True
                    body = json.loads(raw.decode('utf-8')) if raw else {}
                    if not isinstance(body, dict):       # every route takes a JSON object
                        return self.send_json({'error': 'bad request: send a JSON object'}, 400)
                res = fn(self, mm, body, qs)
                if res is SENT:                          # the handler has answered by itself
                    return
                if isinstance(res, FileResp):
                    return self.send_file(res.path, res.ctype, res.cache)
                if isinstance(res, Raw):
                    self.send_response(res.status)
                    self.send_header('Content-Type', res.ctype)
                    self.send_header('Content-Length', str(len(res.data)))
                    for k, v in (res.headers.items() if isinstance(res.headers, dict) else res.headers):
                        self.send_header(k, v)
                    self.end_headers()
                    self.wfile.write(res.data)
                    return
                return self.send_json(res)
            return self.send_json({'error': 'not found'}, 404)
        except (ValueError, KeyError) as e:
            return self.send_json({'error': str(e).strip("'") or 'bad request'}, 400)
        except PermissionError as e:
            return self.send_json({'error': str(e)}, 403)
        except (TypeError, AttributeError) as e:      # a field of the wrong kind (a list for a name): the sender's mistake
            log.warning('%s %s refused: %s', method, re.sub(r'([?&]k=)[^&]+', r'\1...', self.path), e)
            return self.send_json({'error': 'bad request: a value is of the wrong kind'}, 400)
        except FileNotFoundError as e:
            return self.send_json({'error': str(e) or 'not found'}, 404)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except Exception as e:
            log.error('%s %s failed: %s\n%s', method, re.sub(r'([?&]k=)[^&]+', r'\1...', self.path), e, traceback.format_exc())
            try:
                return self.send_json({'error': f'{type(e).__name__}: {e}'}, 500)
            except Exception:
                return


def make_server(port, host='0.0.0.0'):
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer.allow_reuse_address = False
    return ThreadingHTTPServer((host, port), Handler)
