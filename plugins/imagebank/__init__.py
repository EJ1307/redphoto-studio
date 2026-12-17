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

Settings imagebank: address, on (default off), practice (default on: only writes what it would send), first_on (the
moment Send was first switched on). The very first switch on marks every edit accepted before as 'before' (never
sent); switching off and on again later only pauses: edits accepted meanwhile go when it is back on. Rows written in a
practice run are never sent by themselves; Settings offers "Send these for real" for them. One upload at a time, in
its own thread; a row is claimed ('sending') before it goes, so it never goes twice; when the Image Bank is off or
answers with an error (or a sign in page), the photo waits and is tried again every 60 seconds, never given up.
Nothing at all happens while app.guard says another computer runs the main app.

One phone is one Image Bank customer. When the customer found for the phone has a clearly different name (a child or
a spouse on the same phone), the photo is still added to that page but is not made the profile photo.

A plugin, not part of Red Photo's core (18 Dec 2026, the owner: "none of the old code is changed add as an additional
plugin or feature"): plugins/__init__.py starts it with the app, it looks for newly accepted edits by itself every few
seconds (no calls from the core), and it adds its own pages and its own Settings section (settings.js). Delete the
folder plugins/imagebank and Red Photo runs exactly as before; its rows in the database are simply left unused.
Only one sender at a time: the older add-on C:\\BrainNotBraining\\paramount-bridge must stay off, or a photo goes twice.
"""
import difflib
import hashlib
import html
import os
import re
import shutil
import threading
import time
import urllib.parse

from app.common import HOME, event, jl, log, now_s, q, q1, save_settings, settings, tx, x

DEFAULT_ADDRESS = 'http://192.168.10.25:8000'
ACCEPTED = ('printing', 'sending', 'ready', 'given')
EVERY = 60                       # seconds between tries while the Image Bank is off or answers with an error
STUCK = 600                      # a row 'sending' for longer than this (the app stopped mid send) goes back to waiting
SPOOL = os.path.join(HOME, 'imagebank')


class ImageBankError(RuntimeError):
    pass


class Unreachable(ImageBankError):
    """The Image Bank does not answer at all (off, the network, a wrong address)."""


class SignIn(ImageBankError):
    """The Image Bank answers with a sign in page: its pages now need a user name and password."""


SIGN_IN = 'the Image Bank shows a sign in page (user name and password), so photos cannot be added'

# ---------------------------------------------------------------- the client

# Country codes read from a number typed as +<code><number> with no space (longest first, so 971 wins over 91 and 1).
CODES = sorted(('91', '971', '966', '974', '965', '968', '973', '1', '44', '61', '65', '60', '977', '94', '880', '92', '86', '49', '33'),
               key=len, reverse=True)


def phone_key(phone):
    """The phone as the Image Bank stores it (a plain number): Indian numbers as their 10 digits, other countries as
    every digit with the country code. The app keeps "+91 98765 43210" or "+971 501234567"; "+971501234567" and
    "+9779812345678" (no space) are read by their known country codes."""
    raw = str(phone or '').strip()
    d = re.sub(r'\D', '', raw)
    if d.startswith('00'):
        d = d[2:]
    if len(d) < 6:
        return ''
    if raw.startswith('+'):
        m = re.match(r'\+\s*(\d{1,4})(?=[\s\-.()/])', raw)       # "+971 50...", "+91-98765-43210": the code as typed
        typed = m.group(1) if m and (m.group(1) in CODES or len(m.group(1)) <= 3) else ''
        cc = typed or next((c for c in CODES if d.startswith(c)), '')
        if cc == '91' or not cc:
            if cc or len(d) <= 10:
                return d[-10:] if len(d) >= 10 else ''
            return d                                            # an unknown code: every digit, as typed
        return d
    if len(d) == 10:
        return d
    if len(d) == 11 and d.startswith('0'):
        return d[1:]
    if len(d) == 12 and d.startswith('91'):
        return d[2:]
    return d


def _plain(t):
    return re.sub(r'[^a-z0-9]', '', urllib.parse.unquote(str(t or '')).lower())


_HOST = r'(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*|\[[0-9A-Fa-f:.]+\])'


def address_ok(a):
    """Only http(s)://host or http(s)://host:port: no path, no user name, no ? or #."""
    m = re.fullmatch(r'(?i:https?)://' + _HOST + r'(?::(\d{1,5}))?', str(a or ''))
    return bool(m) and (m.group(1) is None or 1 <= int(m.group(1)) <= 65535)


# Names: one phone is one Image Bank customer, so a child or a spouse on the same phone finds the first person's
# record. Compared leniently: case, accents, initials, titles and extra words do not count ("Anna" and "Anna Joseph"
# are the same; "Riya" and "Anna Joseph" are not).
_TITLES = {'mr', 'mrs', 'ms', 'miss', 'dr', 'master', 'baby', 'smt', 'shri', 'sri', 'kumari'}


def _words(name):
    t = html.unescape(str(name or '')).casefold()
    return [w for w in re.findall(r'[^\W\d_]+', t) if len(w) > 1 and w not in _TITLES]


def _word_like(a, b):
    if a == b:
        return True
    if min(len(a), len(b)) >= 3 and (a.startswith(b) or b.startswith(a)):
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


def same_person(a, b):
    """False only when the two names clearly differ. A name that cannot be read counts as the same (as before)."""
    A, B = _words(a), _words(b)
    if not A or not B:
        return True
    short, long_ = sorted((A, B), key=len)
    if not all(any(_word_like(w, v) for v in long_) for w in short):
        return False
    return len(short) == len(long_) or _word_like(short[0], long_[0])


def _page_text(t, n=80):
    t = re.sub(r'(?is)<(script|style|head|nav)\b.*?</\1>', ' ', t or '')
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', t))).strip()[:n]


def _is_sign_in(r):
    path = urllib.parse.urlsplit(r.url or '').path.lower()
    return bool(re.search(r'/(accounts/)?(login|signin|sign-in)\b', path)) or bool(re.search(r'<input[^>]*type="password"', r.text or '', re.I))


class Client:
    def __init__(self, base, timeout=30):
        import requests
        self.requests = requests
        self.base = str(base or '').strip().rstrip('/')
        if not address_ok(self.base):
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
        if _is_sign_in(r):
            raise SignIn(SIGN_IN)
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
        if _is_sign_in(r):
            raise SignIn(SIGN_IN)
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
        self.names = getattr(self, 'names', {})
        for uid, label in re.findall(r'href="/userpage/(\d+)"[^>]*>(.*?)</a>', part, re.S):
            self.names.setdefault(int(uid), _page_text(label, 120))
        for uid in dict.fromkeys(re.findall(r'href="/userpage/(\d+)"', part)):
            if key in self.phones_of(uid):
                return int(uid)
        return None

    def name_of(self, uid):
        """The customer's name as their page shows it ('' when it cannot be read)."""
        page = self._get(f'/userpage/{uid}').text
        for rx in (r'<input[^>]*name="f_?name"[^>]*value="([^"]*)"', r'<input[^>]*value="([^"]*)"[^>]*name="f_?name"',
                   r'id="(?:f_?name|user_?name|username|name)"[^>]*>\s*([^<]+?)\s*<'):
            m = re.search(rx, page, re.I)
            if m and m.group(1).strip():
                return html.unescape(m.group(1)).strip()[:120]
        label = (getattr(self, 'names', {}) or {}).get(int(uid))
        if label and _words(label):
            return label
        m = re.search(r'id="userpic"[^>]*>(.*)', page, re.S)           # else the first words after the profile photo
        for t in re.split(r'<[^>]+>', m.group(1) if m else ''):
            t = html.unescape(t).strip()
            if _words(t):
                return t[:120]
        return ''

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
        if _is_sign_in(r):
            raise SignIn(SIGN_IN)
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
        """Adds one finished photo. Returns (photo id or None, 'added' | 'already there'). 'already there' only when the
        photo is on the customer's page by its name, or the Image Bank's answer says it is a duplicate; any other
        answer (an error page like "File too large", a sign in page) raises, so the photo waits and goes later."""
        page = self._get(f'/userpage/{uid}').text
        if not re.search(r'id="userpic"', page):
            raise ImageBankError(f'the Image Bank did not show the customer page of customer {uid}')
        token = self._token(page)
        before = {i for i, _ in self.photos(uid, page)}
        with open(path, 'rb') as f:
            r = self._call('POST', f'/{uid}/addimage', data={'csrfmiddlewaretoken': token}, files={'addimage': (name, f, 'image/jpeg')},
                           timeout=max(self.timeout, 120), headers={'Referer': f'{self.base}/userpage/{uid}'})
        if r.status_code >= 400:
            raise ImageBankError(f'the Image Bank answered {r.status_code} when adding the photo')
        if _is_sign_in(r):
            raise SignIn(SIGN_IN)
        after = self.photos(uid)
        stem = _plain(os.path.splitext(name)[0])[:40]
        new = [i for i, _ in after if i not in before]
        if new:
            named = [i for i, src in after if i in new and stem in _plain(src)]
            return max(named or new), 'added'
        named = [i for i, src in after if stem and stem in _plain(src)]    # sent before (a lost answer): find it by name
        if named:
            return max(named), 'already there'
        if re.search(r'duplicate|already (?:exists|uploaded|added|there)', _page_text(r.text, 4000), re.I):
            return None, 'already there'                                    # their fingerprint check skipped it
        m = re.search(r'class="[^"]*(?:alert|error)[^"]*"[^>]*>(.*?)</', r.text or '', re.S | re.I)
        said = _page_text(m.group(1) if m else r.text, 80)
        raise ImageBankError('the Image Bank did not add the photo' + (f' (its page says: {said})' if said else ''))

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
    o = {'address': DEFAULT_ADDRESS, 'on': False, 'practice': True, 'first_on': ''}
    o.update({k: v for k, v in (settings().get('imagebank') or {}).items() if k in o})
    if o['on'] is not True:                    # only a real true switches it on (an old "false" text never does)
        o['on'] = False
    if o['practice'] is not False:
        o['practice'] = True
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
    have = {r['name'] for r in q('PRAGMA table_info(imagebank)')}
    for col, kind in (('phone', 'TEXT'), ('claimed', 'REAL')):        # added 18 Dec 2026 (per customer fingerprint, claims)
        if col not in have:
            x(f'ALTER TABLE imagebank ADD COLUMN {col} {kind}', quiet=True)
    x('CREATE INDEX IF NOT EXISTS ix_imagebank_user ON imagebank(ib_user, sha)', quiet=True)
    _ready = True


def _mark_before():
    """Everything accepted so far is left alone: only edits accepted from now on go to the Image Bank."""
    _tables()
    n = x("INSERT OR IGNORE INTO imagebank(order_id, photo_id, version, status, detail, created_at) "
          "SELECT e.order_id, e.photo_id, e.version, 'before', 'accepted before sending was switched on', ? FROM edits e "
          f"JOIN orders o ON o.id=e.order_id WHERE o.status IN ({','.join('?' * len(ACCEPTED))}) AND COALESCE(e.edited,'')!=''",
          (now_s(), *ACCEPTED), quiet=True)
    return n


def _flag(v, k):
    """Only a real true or false (or the words "true" and "false")."""
    if v is True or v is False:
        return v
    if isinstance(v, str) and v.strip().lower() in ('true', 'false'):
        return v.strip().lower() == 'true'
    raise ValueError(f'{k} must be true or false')


def set_opts(b):
    """Settings, Image Bank: the address and the two switches. A change works at once. Anything unclear is refused
    (the page answers 400) and nothing is saved."""
    if not isinstance(b, dict):
        raise ValueError('nothing to change')
    was = opts()
    new = dict(was)
    if 'address' in b:
        a = b.get('address')
        if a is not None and not isinstance(a, str):
            raise ValueError('type the address like http://192.168.10.25:8000')
        a = (a or '').strip().rstrip('/')
        if a and not address_ok(a):
            raise ValueError('type the address like http://192.168.10.25:8000 (no path after the port)')
        new['address'] = a or DEFAULT_ADDRESS
    for k in ('on', 'practice'):
        if k in b:
            new[k] = _flag(b[k], k)
    if new['on'] and not was['on'] and not was['first_on']:
        # Only the very first switch on: edits accepted before it stay out. A later off and on keeps everything
        # accepted meanwhile, and it goes once Send is on again. (A copy that sent before first_on was kept has rows.)
        _tables()
        if not q1('SELECT id FROM imagebank LIMIT 1'):
            _mark_before()
        new['first_on'] = now_s()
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
             "WHERE b.status IN ('sent','waiting','sending','practice','skipped') ORDER BY COALESCE(b.sent_at, b.created_at) DESC, b.id DESC LIMIT 10")
    last = [{'id': r['id'], 'bill': r['bill_no'], 'order_id': r['order_id'], 'name': r['name'] or '', 'status': r['status'],
             'text': _row_text(r), 'at': r['sent_at'] or r['created_at']} for r in rows]
    waiting = (q1("SELECT COUNT(*) n FROM imagebank WHERE status IN ('waiting','sending')") or {}).get('n', 0)
    practice = (q1("SELECT COUNT(*) n FROM imagebank WHERE status='practice'") or {}).get('n', 0)
    other = _elsewhere()
    return dict(o, last=last, waiting=waiting, practice_count=practice, pause=_pause['why'] if _pause['until'] > time.time() else '',
                elsewhere=f"the studio app on {other['pc']} sends the photos; this copy sends nothing" if other else '')


def _row_text(r):
    st = r['status']
    if st == 'sent':
        return f"Sent at {str(r['sent_at'] or '')[11:16]}" + (', now the profile photo' if r['profile'] else '') + (f" ({r['detail']})" if r['detail'] else '')
    if st == 'sending':
        return 'Sending now'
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
    if any(r['status'] == 'sending' for r in rs):
        return 'Sending now'
    wait = [r for r in rs if r['status'] == 'waiting']
    if wait:
        return off + f"Waiting: {wait[0]['detail'] or 'in the queue'}" + (f' ({len(wait)} photos)' if len(wait) > 1 else '') + \
            ('' if not on['on'] or on['practice'] else ', trying again every minute')
    skip = [r for r in rs if r['status'] == 'skipped']
    if skip:
        return f"Not sent: {skip[0]['detail']}"
    sent = [r for r in rs if r['status'] == 'sent']
    if sent:
        other = next((r['detail'] for r in sent if 'different name' in (r['detail'] or '')), '')
        return f"Sent at {max(str(r['sent_at'] or '') for r in sent)[11:16]}" + (', now the profile photo' if any(r['profile'] for r in sent) else '') + \
            (f' ({other})' if other else '')
    if any(r['status'] == 'practice' for r in rs):
        return 'Practice run only, nothing sent'
    return 'Not sent: accepted before sending was switched on'


# ---------------------------------------------------------------- the queue

def _elsewhere():
    """The other computer that runs the main app (app.guard), or None when this copy is the main one."""
    try:
        from app import guard
        return guard.other()
    except Exception:
        return None


def _file_name(o, e, s):
    """The studio's own name: MG<no>  <ddmmyyyy>  <phone>.jpg (the bill, and the photo's number, without a job number).
    A phone from another country keeps every digit, the same as the customer's record in the Image Bank."""
    from app.editors import job_name
    no = e.get('photo_no')
    if not no:
        ids = jl(o['photo_ids'], [])
        no = str(o['bill_no'] or f"Order {o['id']}") + (f"-{ids.index(e['photo_id']) + 1:02d}" if len(ids) > 1 and e['photo_id'] in ids else '')
    no = re.sub(r'[<>:"/\\|?*]', '', no)
    key = phone_key(s.get('phone'))
    if len(key) > 10:
        return job_name(no, dict(s, phone=''), '') + '  ' + key + '.jpg'
    return job_name(no, s, '.jpg')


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


def _spool(e, src):
    """A copy of the picture to send (the editor may save over the original meanwhile) and its fingerprint."""
    os.makedirs(SPOOL, exist_ok=True)
    spool = os.path.join(SPOOL, f"{e['order_id']}_{e['photo_id']}_v{e['version']}.jpg")
    shutil.copyfile(src, spool + '.part')
    os.replace(spool + '.part', spool)
    return spool, sha(spool)


def _same_picture(h, key, not_id=0):
    """A record of the same picture for the same customer (same phone), sent or on its way: this one is not needed.
    The same picture for another customer still goes."""
    if not key:
        return None
    return q1("SELECT id FROM imagebank WHERE sha=? AND phone=? AND status IN ('sent','waiting','sending','practice') AND id!=?",
              (h, key, not_id))


def _replace_older(rid, order_id, photo_id):
    """An older save of the same photo that has not gone yet: the newer one goes instead."""
    for old in q("SELECT id, spool FROM imagebank WHERE order_id=? AND photo_id=? AND status='waiting' AND id<?", (order_id, photo_id, rid)):
        x("UPDATE imagebank SET status='replaced', detail='a newer save of this photo goes instead' WHERE id=?", (old['id'],))
        _drop(old['spool'])


def sweep():
    """New accepted edits (and corrected saves) into the queue. Returns how many came in."""
    o_ = opts()
    if not o_['on'] or _elsewhere():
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
        name = _file_name(o, e, s)
        key = phone_key(s.get('phone'))
        if not os.path.isfile(src or ''):
            # written down once, so it is not read again every few seconds (50 of these would block newer edits)
            x('INSERT OR IGNORE INTO imagebank(order_id, photo_id, version, source, name, phone, status, detail, created_at) '
              "VALUES(?,?,?,?,?,?,'skipped','the edited photo file is missing',?)", (e['order_id'], e['photo_id'], e['version'], src, name, key, now_s()))
            event('image bank', f"not sent: the edited photo file of {e.get('photo_no') or 'a photo'} is missing", o['id'])
            took += 1
            continue
        try:
            spool, h = _spool(e, src)
        except OSError as err:                       # the file is busy (the editor is saving): next look
            log.warning('imagebank: could not copy %s: %s', src, err)
            continue
        dup = _same_picture(h, key)
        if dup:
            status, detail = 'same', f"the same picture as record {dup['id']}"
        elif o_['practice']:
            status = 'practice'
            detail = (f"would add {name} to the customer with phone {key} (found, or made new once) and make it the profile photo"
                      if key else f'would leave {name} for the staff: no phone number')
        else:
            status, detail = 'waiting', 'in the queue'
        rid = x('INSERT OR IGNORE INTO imagebank(order_id, photo_id, version, sha, spool, source, name, phone, status, detail, created_at, next_try) '
                'VALUES(?,?,?,?,?,?,?,?,?,?,?,0)', (e['order_id'], e['photo_id'], e['version'], h, spool, src, name, key, status, detail, now_s()))
        if status != 'waiting':
            _drop(spool)
        else:
            _replace_older(rid, e['order_id'], e['photo_id'])
        if status == 'practice':
            event('image bank', f"practice run: would send {e.get('photo_no') or 'the photo'} to the Image Bank and make it the profile photo", o['id'])
            log.info('imagebank practice: %s', detail)
        took += 1
    return took


def send_practice():
    """Settings, "Send these for real": the photos written down in practice runs go after all (never by themselves).
    Each goes as its edit is now: an older save is left, a missing file is written down."""
    o_ = opts()
    if o_['practice']:
        raise ValueError('switch the practice run off first')
    _tables()
    n = 0
    for r in q("SELECT * FROM imagebank WHERE status='practice' ORDER BY id"):
        e = q1('SELECT * FROM edits WHERE order_id=? AND photo_id=?', (r['order_id'], r['photo_id']))
        o = q1('SELECT * FROM orders WHERE id=?', (r['order_id'],))
        if not e or not o:
            x("UPDATE imagebank SET status='skipped', detail='the order or its edit is gone' WHERE id=?", (r['id'],))
            continue
        if e['version'] != r['version']:
            x("UPDATE imagebank SET status='replaced', detail='a newer save of this photo goes instead' WHERE id=?", (r['id'],))
            continue
        s = q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) or {}
        src = _source(e)
        if not os.path.isfile(src or ''):
            x("UPDATE imagebank SET status='skipped', detail='the edited photo file is missing' WHERE id=?", (r['id'],))
            continue
        spool, h = _spool(e, src)
        key = phone_key(s.get('phone'))
        dup = _same_picture(h, key, r['id'])
        if dup and q1("SELECT id FROM imagebank WHERE id=? AND status!='practice'", (dup['id'],)):
            x("UPDATE imagebank SET status='same', detail=?, sha=?, phone=? WHERE id=?", (f"the same picture as record {dup['id']}", h, key, r['id']))
            _drop(spool)
            continue
        x("UPDATE imagebank SET status='waiting', detail='in the queue', sha=?, spool=?, source=?, phone=?, name=?, tries=0, next_try=0 WHERE id=?",
          (h, spool, src, key, _file_name(o, e, s), r['id']))
        n += 1
    if n:
        event('settings', f"{n} photo{'' if n == 1 else 's'} from the practice run sent to the Image Bank for real")
    nudge()
    return dict(view(), queued=n)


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


def _claim(rid):
    """This row is ours to send: one UPDATE that only works while it is still waiting, so two threads (or two copies on
    one database) never send the same photo."""
    with tx() as c:
        return c.execute("UPDATE imagebank SET status='sending', claimed=? WHERE id=? AND status='waiting'", (time.time(), rid)).rowcount == 1


def _unstick():
    """A row left 'sending' (the app stopped in the middle) goes back to waiting after 10 minutes."""
    x("UPDATE imagebank SET status='waiting', detail='tried again: the last send did not finish' WHERE status='sending' AND COALESCE(claimed,0)<?",
      (time.time() - STUCK,))


def send_one():
    """The oldest waiting photo goes to the Image Bank. Returns True when one was handled."""
    o_ = opts()
    if not o_['on'] or o_['practice'] or _pause['until'] > time.time() or _elsewhere():
        return False
    _tables()
    _unstick()
    r = q1("SELECT * FROM imagebank WHERE status='waiting' AND COALESCE(next_try,0)<=? ORDER BY id LIMIT 1", (time.time(),))
    if not r:
        return False
    if not _claim(r['id']):
        return True                                  # another thread took it: look for the next one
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
        dup = q1("SELECT id FROM imagebank WHERE sha=? AND ib_user=? AND status='sent' AND id!=?", (r['sha'], uid, r['id'])) if r['sha'] else None
        if dup:                                      # the same picture is already on this customer's page
            x("UPDATE imagebank SET status='same', ib_user=?, detail=? WHERE id=?", (uid, f"the same picture as record {dup['id']}", r['id']))
            _drop(r['spool'])
            return True
        record, same = '', True
        if not made:                                 # one phone, one customer: is it this person, or someone else on the phone?
            record = ib.name_of(uid)
            same = same_person(record, s.get('name'))
        try:
            pid, how = ib.add_photo(uid, r['spool'], name)
        except ImageBankError as e:
            if q1('SELECT phone FROM imagebank_people WHERE ib_user=?', (uid,)) and not isinstance(e, Unreachable) and ' 500 ' in f' {e} ':
                x('DELETE FROM imagebank_people WHERE ib_user=?', (uid,), quiet=True)     # that customer is gone there: found again next time
            raise
        newer = q1("SELECT id FROM imagebank WHERE ib_user=? AND status='sent' AND id>?", (uid, r['id']))
        profile = 0
        if pid and not newer and same:
            ib.set_profile(uid, pid)
            profile = 1
        notes = ['a new customer'] if made else []
        if not pid:
            notes.append('it was already there, the profile photo is not changed')
        if not same:
            notes.append(f"photo added to {record}'s page, profile photo left as it was: different name")
        detail = '; '.join(notes)
        x("UPDATE imagebank SET status='sent', ib_user=?, ib_photo=?, profile=?, name=?, sent_at=?, detail=?, tries=tries+1 WHERE id=?",
          (uid, pid, profile, name, now_s(), detail, r['id']))
        _drop(r['spool'])
        _pause.update(until=0.0, why='')
        event('image bank', f"{name.split('  ')[0]} is in the Image Bank" + (' as a new customer' if made else '') +
              (', now their profile photo' if profile else '') + ('' if same else f" on {record}'s page (a different name), profile photo left as it was"), o['id'])
        return True
    except LookupError as e:
        x("UPDATE imagebank SET status='skipped', detail=? WHERE id=?", (str(e), r['id']))
        _drop(r['spool'])
        event('image bank', f'not sent: {e}', o['id'])
        return True
    except Exception as e:
        why = str(e) if isinstance(e, ImageBankError) else f'{type(e).__name__}: {e}'
        why = why[:200]
        if isinstance(e, (Unreachable, SignIn)):    # every photo would fail the same way: wait a minute for all of them
            _pause.update(until=time.time() + EVERY, why=why)
        if r['detail'] != why:
            x("UPDATE imagebank SET status='waiting', detail=?, tries=tries+1, next_try=? WHERE id=?", (why, time.time() + EVERY, r['id']))
            event('image bank', f'waiting: {why}; trying again every minute', o['id'])
            log.warning('imagebank: bill %s photo %s: %s', o.get('bill_no') or o.get('id'), r['photo_id'], why)
        else:
            x("UPDATE imagebank SET status='waiting', tries=tries+1, next_try=? WHERE id=?", (time.time() + EVERY, r['id']), quiet=True)
        return False


_wake = threading.Event()


def nudge():
    """An edit was just accepted or saved again: look now, not in a few seconds."""
    _wake.set()


def work_once(stop=None):
    """One look: new edits into the queue, then a few photos out. Nothing while another computer runs the main app."""
    if not opts()['on'] or _elsewhere():
        return
    sweep()
    for _ in range(20):                              # one at a time; a few in a row when many wait
        if (stop is not None and stop.is_set()) or not send_one():
            break


def start(stop, every=3.0):
    def loop():
        while not stop.is_set():
            try:
                work_once(stop)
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
        return set_opts(b)

    @route('POST', '/api/imagebank/check', area='settings')
    def api_imagebank_check(h, m, b, qs):
        return check()

    @route('POST', '/api/imagebank/practice-send', area='settings')
    def api_imagebank_practice_send(h, m, b, qs):
        return send_practice()


def settings_js():
    with open(os.path.join(HERE, 'settings.js'), encoding='utf-8') as f:
        return f.read()
