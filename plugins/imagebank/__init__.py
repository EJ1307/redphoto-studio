"""The Image Bank plugin (plugins/imagebank). Paramount's Image Bank (18 Dec 2026, the owner: "we need to upload all the edited photos automatically to the image
bank as they come, like the edited photo also becomes their profile photo").

The Image Bank is their own Django web app (http://192.168.10.25:8000, no login on its pages). We talk to it only
through the same pages a person uses, never its database or code. Its pages, read from their code on 17 Dec 2026
(also in C:\\BrainNotBraining\\paramount-bridge\\imagebank.py, which this is adapted from):

  GET  /searchuser_submit?phone=     results link /userpage/<id>, then "suggestions" (other near matches, ignored)
  GET  /createuser                   the form, with Django's security token (cookie csrftoken + csrfmiddlewaretoken)
  POST /createuser_submit            fname, dob (yyyy-mm-dd or empty), gender (must be sent, may be empty), phone
                                     (digits only), alt_phone, email, address; redirects to /userpage/<id>; when the
                                     phone or email already exists it answers the form again with /userpage/<id>
  GET  /userpage/<id>                <img id="userpic" name="<id>">, each photo <input type="checkbox" id="<photo id>">
  POST /<id>/addimage                multipart, field "addimage"; the same picture twice is skipped (its fingerprint)
  POST /setprofpic                   user=<id>, profpic=<photo id> (no token needed)

When: every edit of an order that has been accepted (status printing and after: the moment it goes to the print
folder) and every corrected save after that (a new edits.version). One record per edit version in the table imagebank,
with the Image Bank customer, the photo id and the picture's sha, so nothing is sent twice, a restart carries on, and
an older version still waiting is replaced by the newer one (the newest edit ends up as the profile photo).

Settings imagebank: address, on (default off), practice (default on: only writes what it would send). Switching it on
marks every edit accepted before as 'before' (never sent). One upload at a time, in its own thread; when the Image
Bank is off or answers with an error, the photo waits and is tried again every 60 seconds, never given up.

A plugin, not part of Red Photo's core (18 Dec 2026, the owner: "none of the old code is changed add as an additional
plugin or feature"): plugins/__init__.py starts it with the app, it looks for newly accepted edits by itself every few
seconds (no calls from the core), and it adds its own pages and its own Settings section (settings.js). Delete the
folder plugins/imagebank and Red Photo runs exactly as before; its rows in the database are simply left unused.
Only one sender at a time: the older add-on C:\\BrainNotBraining\\paramount-bridge must stay off, or a photo goes twice.
"""
import hashlib
import html
import os
import re
import shutil
import threading
import time
import urllib.parse

from app.common import HOME, event, jl, log, now_s, q, q1, save_settings, settings, x

DEFAULT_ADDRESS = 'http://192.168.10.25:8000'
ACCEPTED = ('printing', 'sending', 'ready', 'given')
EVERY = 60                       # seconds between tries while the Image Bank is off or answers with an error
SPOOL = os.path.join(HOME, 'imagebank')


class ImageBankError(RuntimeError):
    pass


class Unreachable(ImageBankError):
    """The Image Bank does not answer at all (off, the network, a wrong address)."""


# ---------------------------------------------------------------- the client

def phone_key(phone):
    """The phone as the Image Bank stores it (a plain number): Indian numbers as their 10 digits, other countries as
    every digit with the country code. The app keeps "+91 98765 43210" or "+971 501234567"."""
    raw = str(phone or '').strip()
    d = re.sub(r'\D', '', raw)
    if d.startswith('00'):
        d = d[2:]
    if len(d) < 6:
        return ''
    if raw.startswith('+'):
        cc = re.sub(r'\D', '', raw.split()[0]) if ' ' in raw else ''
        if cc and cc != '91':
            return d
        return d[-10:] if len(d) >= 10 else ''
    if len(d) == 10:
        return d
    if len(d) == 11 and d.startswith('0'):
        return d[1:]
    if len(d) == 12 and d.startswith('91'):
        return d[2:]
    return d


def _plain(t):
    return re.sub(r'[^a-z0-9]', '', urllib.parse.unquote(str(t or '')).lower())


class Client:
    def __init__(self, base, timeout=30):
        import requests
        self.requests = requests
        self.base = str(base or '').strip().rstrip('/')
        if not re.match(r'^https?://[^/\s]+$', self.base):
            raise ImageBankError('the Image Bank address should look like http://192.168.10.25:8000')
        if os.environ.get('REDPHOTO_IMAGEBANK_LOCAL_ONLY') and urllib.parse.urlsplit(self.base).hostname not in ('127.0.0.1', 'localhost'):
            raise ImageBankError('tests may only reach an Image Bank on this computer')
        self.s = requests.Session()
        self.s.trust_env = False                          # the studio network, never a proxy
        self.timeout = timeout

    def _call(self, method, path, **kw):
        kw.setdefault('timeout', self.timeout)
        try:
            r = self.s.request(method, self.base + path, **kw)
        except (self.requests.ConnectionError, self.requests.Timeout) as e:
            raise Unreachable('the Image Bank does not answer') from e
        except self.requests.RequestException as e:
            raise ImageBankError(f'the Image Bank: {e}') from e
        return r

    def _get(self, path):
        r = self._call('GET', path)
        if r.status_code >= 400:
            raise ImageBankError(f'the Image Bank answered {r.status_code} on {path.split("?")[0]}')
        return r

    @staticmethod
    def _token(page):
        m = re.search(r'name="csrfmiddlewaretoken"\s+value="([^"]+)"', page) or re.search(r'value="([^"]+)"\s+name="csrfmiddlewaretoken"', page)
        if not m:
            raise ImageBankError('the Image Bank page gave no security token')
        return m.group(1)

    def home(self):
        """Settings, Check the connection: one read only look at the home page."""
        r = self._call('GET', '/', timeout=8)
        if r.status_code >= 400:
            raise ImageBankError(f'it answers, but the home page says {r.status_code}: check the address')
        return r.status_code

    def phones_of(self, uid):
        page = self._get(f'/userpage/{uid}').text
        return set(re.findall(r'(?<!\d)(\d{6,15})(?!\d)', re.sub(r'<[^>]+>', ' ', page)))

    def find(self, key):
        """The customer with exactly this phone, or None. Only the results part of the page counts, and each hit is
        checked on its own page."""
        if not key:
            return None
        page = self._get('/searchuser_submit?' + urllib.parse.urlencode({'phone': key})).text
        cut = re.search(r'suggestion', page, re.I)
        part = page[:cut.start()] if cut else page
        for uid in dict.fromkeys(re.findall(r'href="/userpage/(\d+)"', part)):
            if key in self.phones_of(uid):
                return int(uid)
        return None

    def create(self, name, key, dob='', email='', gender=''):
        """A new customer, or the one that already has this phone or email. Returns (id, made_new)."""
        page = self._get('/createuser').text
        data = {'csrfmiddlewaretoken': self._token(page), 'fname': (name or '').strip()[:255], 'dob': dob or '',
                'gender': (gender or '')[:10], 'phone': key or '', 'alt_phone': '', 'email': (email or '').strip(), 'address': ''}
        if not data['fname']:
            raise ImageBankError('a customer needs a name')
        r = self._call('POST', '/createuser_submit', data=data, headers={'Referer': self.base + '/createuser'})
        if r.status_code >= 400:
            raise ImageBankError(f'the Image Bank answered {r.status_code} when making the customer')
        m = re.search(r'/userpage/(\d+)/?$', r.url)
        if m:
            return int(m.group(1)), True
        m = re.search(r'already exists.*?href="/userpage/(\d+)"', r.text, re.S | re.I)
        if m:
            return int(m.group(1)), False
        raise ImageBankError('the Image Bank did not make the customer (no customer page came back)')

    def photos(self, uid, page=None):
        """[(photo id, picture address)] on a customer's page."""
        page = page if page is not None else self._get(f'/userpage/{uid}').text
        return [(int(m.group(1)), html.unescape(m.group(2)))
                for m in re.finditer(r'<input[^>]*type="checkbox"[^>]*id="(\d+)"[^>]*>.*?<img[^>]*src="([^"]*)"', page, re.S)]

    def add_photo(self, uid, path, name):
        """Adds one finished photo. Returns (photo id or None, 'added' | 'already there')."""
        page = self._get(f'/userpage/{uid}').text
        token = self._token(page)
        before = {i for i, _ in self.photos(uid, page)}
        with open(path, 'rb') as f:
            r = self._call('POST', f'/{uid}/addimage', data={'csrfmiddlewaretoken': token}, files={'addimage': (name, f, 'image/jpeg')},
                           timeout=max(self.timeout, 120), headers={'Referer': f'{self.base}/userpage/{uid}'})
        if r.status_code >= 400:
            raise ImageBankError(f'the Image Bank answered {r.status_code} when adding the photo')
        after = self.photos(uid)
        stem = _plain(os.path.splitext(name)[0])[:40]
        new = [i for i, _ in after if i not in before]
        if new:
            named = [i for i, src in after if i in new and stem in _plain(src)]
            return max(named or new), 'added'
        named = [i for i, src in after if stem and stem in _plain(src)]    # sent before (a lost answer): find it by name
        return (max(named) if named else None), 'already there'

    def set_profile(self, uid, photo_id):
        r = self._call('POST', '/setprofpic', data={'user': uid, 'profpic': photo_id})
        if r.status_code != 200:
            raise ImageBankError(f'the Image Bank answered {r.status_code} when setting the profile photo')


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


# ---------------------------------------------------------------- settings and records

def opts():
    o = {'address': DEFAULT_ADDRESS, 'on': False, 'practice': True}
    o.update({k: v for k, v in (settings().get('imagebank') or {}).items() if k in o})
    return o


_ready = False


def _tables():
    global _ready
    if _ready:
        return
    x('CREATE TABLE IF NOT EXISTS imagebank(id INTEGER PRIMARY KEY, order_id INTEGER, photo_id INTEGER, version INTEGER, '
      'sha TEXT, spool TEXT, source TEXT, name TEXT, status TEXT, detail TEXT, ib_user INTEGER, ib_photo INTEGER, profile INTEGER DEFAULT 0, '
      'tries INTEGER DEFAULT 0, next_try REAL DEFAULT 0, created_at TEXT, sent_at TEXT, UNIQUE(order_id, photo_id, version))', quiet=True)
    x('CREATE INDEX IF NOT EXISTS ix_imagebank_status ON imagebank(status, next_try)', quiet=True)
    x('CREATE INDEX IF NOT EXISTS ix_imagebank_sha ON imagebank(sha)', quiet=True)
    x('CREATE TABLE IF NOT EXISTS imagebank_people(phone TEXT PRIMARY KEY, ib_user INTEGER, made_new INTEGER, at TEXT)', quiet=True)
    _ready = True


def _mark_before():
    """Everything accepted so far is left alone: only edits accepted from now on go to the Image Bank."""
    _tables()
    n = x("INSERT OR IGNORE INTO imagebank(order_id, photo_id, version, status, detail, created_at) "
          "SELECT e.order_id, e.photo_id, e.version, 'before', 'accepted before sending was switched on', ? FROM edits e "
          f"JOIN orders o ON o.id=e.order_id WHERE o.status IN ({','.join('?' * len(ACCEPTED))}) AND COALESCE(e.edited,'')!=''",
          (now_s(), *ACCEPTED), quiet=True)
    return n


def set_opts(b):
    """Settings, Image Bank: the address and the two switches. A change works at once."""
    was = opts()
    new = dict(was)
    if 'address' in b:
        a = str(b.get('address') or '').strip().rstrip('/')
        if a and not re.match(r'^https?://[^/\s]+$', a):
            raise ValueError('type the address like http://192.168.10.25:8000')
        new['address'] = a or DEFAULT_ADDRESS
    for k in ('on', 'practice'):
        if k in b:
            new[k] = bool(b[k])
    if new['on'] and not was['on']:
        _mark_before()
    save_settings({'imagebank': new})
    if new != was:
        what = ('sending to the Image Bank ' + ('on' if new['on'] else 'off') + (', practice run' if new['on'] and new['practice'] else '')
                if (new['on'], new['practice']) != (was['on'], was['practice']) else 'the Image Bank address changed')
        event('settings', what)
    nudge()
    return view()


def check():
    """One read only look at the Image Bank's home page, only when the staff press the button."""
    o = opts()
    try:
        code = Client(o['address'], timeout=8).home()
        return {'ok': True, 'text': f'The Image Bank answers at {o["address"]}'}
    except ImageBankError as e:
        return {'ok': False, 'text': str(e)}


def view():
    _tables()
    o = opts()
    rows = q("SELECT b.*, ord.bill_no FROM imagebank b LEFT JOIN orders ord ON ord.id=b.order_id "
             "WHERE b.status IN ('sent','waiting','practice','skipped') ORDER BY COALESCE(b.sent_at, b.created_at) DESC, b.id DESC LIMIT 10")
    last = [{'id': r['id'], 'bill': r['bill_no'], 'order_id': r['order_id'], 'name': r['name'] or '', 'status': r['status'],
             'text': _row_text(r), 'at': r['sent_at'] or r['created_at']} for r in rows]
    waiting = (q1("SELECT COUNT(*) n FROM imagebank WHERE status='waiting'") or {}).get('n', 0)
    return dict(o, last=last, waiting=waiting, pause=_pause['why'] if _pause['until'] > time.time() else '')


def _row_text(r):
    st = r['status']
    if st == 'sent':
        return f"Sent at {str(r['sent_at'] or '')[11:16]}" + (', now the profile photo' if r['profile'] else '') + (f" ({r['detail']})" if r['detail'] else '')
    if st == 'waiting':
        return f"Waiting: {r['detail'] or 'in the queue'}"
    if st == 'practice':
        return 'Practice run only: ' + (r['detail'] or 'nothing sent')
    if st == 'skipped':
        return f"Not sent: {r['detail']}"
    if st == 'before':
        return 'Not sent: accepted before sending was switched on'
    return r['detail'] or st


def order_status(o):
    """The Image Bank row on the Customers page for one order."""
    _tables()
    on = opts()
    rows = q("SELECT * FROM imagebank WHERE order_id=? AND status NOT IN ('replaced','same') ORDER BY id", (o['id'],))
    latest = {}
    for r in rows:
        latest[r['photo_id']] = r
    rs = list(latest.values())
    off = '' if on['on'] else 'Off. '
    if not rs:
        if not on['on']:
            return 'Off'
        if o['status'] in ACCEPTED:
            return 'Waiting: getting it ready'
        return 'Goes when the edit is accepted' + (' (practice run only)' if on['practice'] else '')
    wait = [r for r in rs if r['status'] == 'waiting']
    if wait:
        return off + f"Waiting: {wait[0]['detail'] or 'in the queue'}" + (f' ({len(wait)} photos)' if len(wait) > 1 else '') + \
            ('' if not on['on'] or on['practice'] else ', trying again every minute')
    skip = [r for r in rs if r['status'] == 'skipped']
    if skip:
        return f"Not sent: {skip[0]['detail']}"
    sent = [r for r in rs if r['status'] == 'sent']
    if sent:
        return f"Sent at {max(str(r['sent_at'] or '') for r in sent)[11:16]}" + (', now the profile photo' if any(r['profile'] for r in sent) else '')
    if any(r['status'] == 'practice' for r in rs):
        return 'Practice run only, nothing sent'
    return 'Not sent: accepted before sending was switched on'


# ---------------------------------------------------------------- the queue

def _file_name(o, e, s):
    """The studio's own name: MG<no>  <ddmmyyyy>  <phone>.jpg (the bill, and the photo's number, without a job number)."""
    from app.editors import job_name
    no = e.get('photo_no')
    if not no:
        ids = jl(o['photo_ids'], [])
        no = str(o['bill_no'] or f"Order {o['id']}") + (f"-{ids.index(e['photo_id']) + 1:02d}" if len(ids) > 1 and e['photo_id'] in ids else '')
    return job_name(re.sub(r'[<>:"/\\|?*]', '', no), s, '.jpg')


def _source(e):
    """The editor's own JPEG when it is still there as it was taken (the Image Bank's own indexing would then see the
    same picture), else the app's copy of the edit."""
    a = jl(e.get('auto'), {}) or {}
    f = a.get('editor_file')
    try:
        if f and f.lower().endswith(('.jpg', '.jpeg')) and os.path.isfile(f) and abs(os.path.getmtime(f) - float(a.get('editor_mtime') or 0)) < 2:
            return f
    except OSError:
        pass
    return e['edited']


def sweep():
    """New accepted edits (and corrected saves) into the queue. Returns how many came in."""
    o_ = opts()
    if not o_['on']:
        return 0
    _tables()
    new = q("SELECT e.* FROM edits e JOIN orders o ON o.id=e.order_id LEFT JOIN imagebank b ON b.order_id=e.order_id AND "
            f"b.photo_id=e.photo_id AND b.version=e.version WHERE b.id IS NULL AND o.status IN ({','.join('?' * len(ACCEPTED))}) "
            "AND COALESCE(e.edited,'')!='' ORDER BY e.updated_at, e.id LIMIT 50", ACCEPTED)
    took = 0
    for e in new:
        o = q1('SELECT * FROM orders WHERE id=?', (e['order_id'],))
        s = q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) or {}
        src = _source(e)
        if not os.path.isfile(src or ''):
            continue
        os.makedirs(SPOOL, exist_ok=True)
        spool = os.path.join(SPOOL, f"{e['order_id']}_{e['photo_id']}_v{e['version']}.jpg")
        shutil.copyfile(src, spool + '.part')
        os.replace(spool + '.part', spool)
        h = sha(spool)
        name = _file_name(o, e, s)
        dup = q1("SELECT id, status FROM imagebank WHERE sha=? AND status IN ('sent','waiting','practice')", (h,))
        if dup:
            status, detail = 'same', f"the same picture as record {dup['id']}"
        elif o_['practice']:
            key = phone_key(s.get('phone'))
            status = 'practice'
            detail = (f"would add {name} to the customer with phone {key} (found, or made new once) and make it the profile photo"
                      if key else f'would leave {name} for the staff: no phone number')
        else:
            status, detail = 'waiting', 'in the queue'
        rid = x('INSERT OR IGNORE INTO imagebank(order_id, photo_id, version, sha, spool, source, name, status, detail, created_at, next_try) '
                'VALUES(?,?,?,?,?,?,?,?,?,?,0)', (e['order_id'], e['photo_id'], e['version'], h, spool, src, name, status, detail, now_s()))
        if status != 'waiting':
            _drop(spool)
        else:                                         # an older save of the same photo that has not gone yet: this one goes instead
            for old in q("SELECT id, spool FROM imagebank WHERE order_id=? AND photo_id=? AND status='waiting' AND id!=?", (e['order_id'], e['photo_id'], rid)):
                x("UPDATE imagebank SET status='replaced', detail='a newer save of this photo goes instead' WHERE id=?", (old['id'],))
                _drop(old['spool'])
        if status == 'practice':
            event('image bank', f"practice run: would send {e.get('photo_no') or 'the photo'} to the Image Bank and make it the profile photo", o['id'])
            log.info('imagebank practice: %s', detail)
        took += 1
    return took


def _drop(p):
    try:
        if p and os.path.exists(p):
            os.remove(p)
    except OSError:
        pass


_pause = {'until': 0.0, 'why': ''}


def _customer(ib, s, row):
    """The Image Bank customer for this order's customer: the one we know, the one with this phone, or a new one made
    once. Returns (id, made_new)."""
    key = phone_key(s.get('phone'))
    if not key:
        raise LookupError('no phone number: add it in the Image Bank by hand')
    known = q1('SELECT * FROM imagebank_people WHERE phone=?', (key,))
    if known:
        return known['ib_user'], False
    uid = ib.find(key)
    made = False
    if uid is None:
        uid, made = ib.create(s.get('name') or 'Customer', key, s.get('dob') or '', s.get('email') or '')
        if not made and key not in ib.phones_of(uid):     # their page found someone else by the email: a new customer, no email
            uid, made = ib.create(s.get('name') or 'Customer', key, s.get('dob') or '', '')
            if not made:
                raise ImageBankError('the Image Bank already has another customer with these details')
    x('INSERT OR REPLACE INTO imagebank_people(phone, ib_user, made_new, at) VALUES(?,?,?,?)', (key, uid, 1 if made else 0, now_s()), quiet=True)
    return uid, made


def send_one():
    """The oldest waiting photo goes to the Image Bank. Returns True when one was handled."""
    o_ = opts()
    if not o_['on'] or o_['practice'] or _pause['until'] > time.time():
        return False
    _tables()
    r = q1("SELECT * FROM imagebank WHERE status='waiting' AND COALESCE(next_try,0)<=? ORDER BY id LIMIT 1", (time.time(),))
    if not r:
        return False
    o = q1('SELECT * FROM orders WHERE id=?', (r['order_id'],)) or {}
    if not o or o.get('status') == 'void':
        x("UPDATE imagebank SET status='skipped', detail='the order was cancelled' WHERE id=?", (r['id'],))
        _drop(r['spool'])
        return True
    s = q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) or {}
    name = _file_name(o, q1('SELECT * FROM edits WHERE order_id=? AND photo_id=?', (r['order_id'], r['photo_id'])) or {'photo_id': r['photo_id']}, s)
    try:
        if not os.path.isfile(r['spool'] or ''):
            raise LookupError('the photo file to send is missing')
        ib = Client(o_['address'])
        uid, made = _customer(ib, s, r)
        try:
            pid, how = ib.add_photo(uid, r['spool'], name)
        except ImageBankError as e:
            if q1('SELECT phone FROM imagebank_people WHERE ib_user=?', (uid,)) and not isinstance(e, Unreachable) and ' 500 ' in f' {e} ':
                x('DELETE FROM imagebank_people WHERE ib_user=?', (uid,), quiet=True)     # that customer is gone there: found again next time
            raise
        newer = q1("SELECT id FROM imagebank WHERE ib_user=? AND status='sent' AND id>?", (uid, r['id']))
        profile = 0
        if pid and not newer:
            ib.set_profile(uid, pid)
            profile = 1
        detail = ('a new customer' if made else '') + ('' if pid else ('; ' if made else '') + 'it was already there, the profile photo is not changed')
        x("UPDATE imagebank SET status='sent', ib_user=?, ib_photo=?, profile=?, name=?, sent_at=?, detail=?, tries=tries+1 WHERE id=?",
          (uid, pid, profile, name, now_s(), detail, r['id']))
        _drop(r['spool'])
        _pause.update(until=0.0, why='')
        event('image bank', f"{name.split('  ')[0]} is in the Image Bank" + (' as a new customer' if made else '') +
              (', now their profile photo' if profile else ''), o['id'])
        return True
    except LookupError as e:
        x("UPDATE imagebank SET status='skipped', detail=? WHERE id=?", (str(e), r['id']))
        _drop(r['spool'])
        event('image bank', f'not sent: {e}', o['id'])
        return True
    except Exception as e:
        why = str(e) if isinstance(e, ImageBankError) else f'{type(e).__name__}: {e}'
        why = why[:200]
        if isinstance(e, Unreachable):
            _pause.update(until=time.time() + EVERY, why=why)
        if r['detail'] != why:
            x('UPDATE imagebank SET detail=?, tries=tries+1, next_try=? WHERE id=?', (why, time.time() + EVERY, r['id']))
            event('image bank', f'waiting: {why}; trying again every minute', o['id'])
            log.warning('imagebank: bill %s photo %s: %s', o.get('bill_no') or o.get('id'), r['photo_id'], why)
        else:
            x('UPDATE imagebank SET tries=tries+1, next_try=? WHERE id=?', (time.time() + EVERY, r['id']), quiet=True)
        return False


_wake = threading.Event()


def nudge():
    """An edit was just accepted or saved again: look now, not in a few seconds."""
    _wake.set()


def start(stop, every=3.0):
    def loop():
        while not stop.is_set():
            try:
                if opts()['on']:
                    sweep()
                    for _ in range(20):                  # one at a time; a few in a row when many wait
                        if stop.is_set() or not send_one():
                            break
            except Exception:
                log.exception('imagebank: the queue')
            _wake.wait(every)
            _wake.clear()
    threading.Thread(target=loop, name='imagebank', daemon=True).start()


# ---------------------------------------------------------------- its pages (Settings, Image Bank)

HERE = os.path.dirname(os.path.abspath(__file__))


def routes():
    from app.web import route

    @route('GET', '/api/imagebank', area='settings')
    def api_imagebank(h, m, b, qs):
        return view()

    @route('POST', '/api/imagebank', area='settings')
    def api_imagebank_set(h, m, b, qs):
        return set_opts(b if isinstance(b, dict) else {})

    @route('POST', '/api/imagebank/check', area='settings')
    def api_imagebank_check(h, m, b, qs):
        return check()


def settings_js():
    with open(os.path.join(HERE, 'settings.js'), encoding='utf-8') as f:
        return f.read()
