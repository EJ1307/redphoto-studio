"""A stand-in of Paramount's Image Bank for tests on our side only: the same pages, the same answers and the same
quirks as their code (read 17 Dec 2026): the security token on create and add photo, a crash when gender is not sent,
"already exists" with a link when the phone or email is known, search results followed by suggestions, the same
picture never added twice, setprofpic without a token. /_data shows what it holds (tests only), each customer with
the name they were made with (f_name, shown on their page and in search results).
TROUBLE (tests only, 18 Dec 2026): 'addimage': 'too_big' answers an added photo with a 200 page "File too large" and
adds nothing; 'login': True sends every page to a Django style sign in page (/accounts/login/, a security token and a
password field), the way their app would after a sign in is switched on.
Copied from C:\\BrainNotBraining\\paramount-bridge\\tests on 18 Dec 2026, with a home page (/) and --db, a file that keeps
what it holds, so a stop and start (the Image Bank off, then on again) keeps its customers.

    python tools/paramount_lab/standin_imagebank.py --port 8771 [--db file.json]
"""
import argparse
import email.parser as mailparser
import email.policy as mailpolicy
import hashlib
import html
import json
import re
import secrets
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOCK = threading.Lock()
DB = {'users': {}, 'images': {}, 'next_user': 160583, 'next_image': 900001, 'log': []}
DB_FILE = None
TROUBLE = {'addimage': None, 'login': False}


def load(path):
    global DB_FILE
    DB_FILE = path
    try:
        d = json.load(open(path, encoding='utf-8'))
    except Exception:
        return
    DB.update(d)
    DB['users'] = {int(k): v for k, v in d['users'].items()}
    DB['images'] = {int(k): v for k, v in d['images'].items()}


def keep():
    if DB_FILE:
        with open(DB_FILE + '.tmp', 'w', encoding='utf-8') as f:
            json.dump(DB, f)
        import os
        os.replace(DB_FILE + '.tmp', DB_FILE)


def page(body, title='Paramount Image Bank'):
    return f'<!doctype html><html><head><title>{title}</title></head><body><nav><a href="/home">Home</a></nav>{body}</body></html>'


def form_token(h):
    tok = h.cookies().get('csrftoken') or secrets.token_hex(16)
    return tok, f'<input type="hidden" name="csrfmiddlewaretoken" value="{tok}">'


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def cookies(self):
        out = {}
        for part in (self.headers.get('Cookie') or '').split(';'):
            k, _, v = part.strip().partition('=')
            if k:
                out[k] = v
        return out

    def send(self, code, body='', ctype='text/html; charset=utf-8', headers=()):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        n = int(self.headers.get('Content-Length') or 0)
        return self.rfile.read(n) if n else b''

    def csrf_ok(self, fields):
        c = self.cookies().get('csrftoken')
        return bool(c) and fields.get('csrfmiddlewaretoken') == c

    def sign_in(self, u):
        """TROUBLE['login']: every page but /_data goes to the sign in page."""
        if not TROUBLE.get('login') or u.path in ('/_data', '/accounts/login/'):
            return False
        self.send(302, '', headers=[('Location', '/accounts/login/?next=' + urllib.parse.quote(u.path))])
        return True

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        qs = {k: v[0] for k, v in urllib.parse.parse_qs(u.query, keep_blank_values=True).items()}
        if self.sign_in(u):
            return
        if u.path == '/accounts/login/':
            tok, field = form_token(self)
            return self.send(200, page(f'<form method="post">{field}<input type="text" name="username">'
                                       '<input type="password" name="password"><button>Log in</button></form>', 'Log in'),
                             headers=[('Set-Cookie', f'csrftoken={tok}; Path=/')])
        if u.path == '/ping_server':
            return self.send(200, '')
        if u.path in ('/', '/home'):
            return self.send(200, page('<h1>Paramount Image Bank</h1><a href="/createuser">Create user</a>'))
        if u.path == '/_data':
            with LOCK:
                return self.send(200, json.dumps(DB, default=str), 'application/json')
        if u.path == '/createuser':
            tok, field = form_token(self)
            return self.send(200, page(f'<form method="post" action="/createuser_submit">{field}<input name="fname"></form>'),
                             headers=[('Set-Cookie', f'csrftoken={tok}; Path=/')])
        if u.path == '/searchuser_submit':
            phone = qs.get('phone', '')
            with LOCK:
                hits = [i for i, x in DB['users'].items() if phone and (str(x['phone']) == phone or str(x['alt_ph']) == phone)]
                near = [i for i, x in DB['users'].items() if i not in hits][:3]     # their page always offers suggestions
            res = ''.join(f'<a href="/userpage/{i}">{html.escape(DB["users"][i]["f_name"])}</a>' for i in hits)
            sug = ''.join(f'<a href="/userpage/{i}">x</a>' for i in near)
            return self.send(200, page(f'<!-- Search results -->{res or "<div>No results</div>"}<h3>Suggestions</h3>{sug}'))
        m = re.fullmatch(r'/userpage/(\d+)', u.path)
        if m:
            uid = int(m.group(1))
            with LOCK:
                x = DB['users'].get(uid)
                if not x:
                    return self.send(500, 'DoesNotExist')
                imgs = [(i, im) for i, im in DB['images'].items() if im['user'] == uid]
            imgs.sort(key=lambda t: -t[0])
            tok, field = form_token(self)
            cards = ''.join(f'<div><input type="checkbox" id="{i}" onchange="check()" name="checkboxes" style="display:none;">'
                            f'<label for="{i}"><img name="{i}" class="imageofuser" src="/media-e/images/{urllib.parse.quote(im["name"])}" alt="Photo" /></label></div>'
                            for i, im in imgs)
            dupe = '<div class="alert">duplicate</div>' if qs.get('dupe') else ''
            return self.send(200, page(f'<img id="userpic" name="{uid}" class="profileimage"><div>{html.escape(x["f_name"])}</div>'
                                       f'<div>{x["phone"] or ""}</div>{dupe}{cards}<form name="phtotoupload" method="POST" enctype="multipart/form-data" action="/{uid}/addimage">{field}</form>'),
                             headers=[('Set-Cookie', f'csrftoken={tok}; Path=/')])
        return self.send(404, 'not found')

    def do_POST(self):
        try:
            return self._post()
        finally:
            with LOCK:
                keep()

    def _post(self):
        u = urllib.parse.urlsplit(self.path)
        raw = self.body()
        ctype = self.headers.get('Content-Type') or ''
        if self.sign_in(u):
            return
        if u.path == '/setprofpic':                                 # csrf_exempt in their code
            f = {k: v[0] for k, v in urllib.parse.parse_qs(raw.decode()).items()}
            with LOCK:
                uid, pid = int(f['user']), int(f['profpic'])
                if uid not in DB['users'] or pid not in DB['images']:
                    return self.send(500, 'DoesNotExist')
                DB['users'][uid]['profile_pic_v2'] = pid
                DB['log'].append(f'Profile pic set for user, ID:{uid}')
            return self.send(200, '')
        if u.path == '/createuser_submit':
            f = {k: v[0] for k, v in urllib.parse.parse_qs(raw.decode(), keep_blank_values=True).items()}
            if not self.csrf_ok(f):
                return self.send(403, 'CSRF verification failed')
            try:
                fname, dob, gender, phone, email, address, alt = (f['fname'], f['dob'], f['gender'], f['phone'], f['email'], f['address'], f['alt_phone'])
            except KeyError as e:
                return self.send(500, f'MultiValueDictKeyError {e}')
            with LOCK:
                ex = [i for i, x in DB['users'].items() if (email and x['email'] == email) or (phone and str(x['phone']) == phone)]
                if ex:
                    return self.send(200, page(f'<div class="alert alert-info">A user with that email or phone already exists. '
                                               f'<a href="/userpage/{ex[0]}" style="font-weight:700">View Profile &rarr;</a></div>'))
                if fname == '':
                    return self.send(200, page('<div class="alert alert-danger">Cannot create a user without a name.</div>'))
                if phone and not phone.isdigit():
                    return self.send(500, 'ValueError: phone must be a number')
                if dob and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', dob):
                    return self.send(500, 'ValidationError: date')
                uid = DB['next_user']
                DB['next_user'] += 1
                DB['users'][uid] = {'f_name': fname, 'dob': dob or None, 'gender': gender, 'phone': int(phone) if phone else None,
                                    'email': email or None, 'address': address, 'alt_ph': int(alt) if alt else None, 'profile_pic_v2': None}
                DB['log'].append(f'New user Created: {uid}')
            return self.send(302, '', headers=[('Location', f'/userpage/{uid}')])
        m = re.fullmatch(r'/(\d+)/addimage', u.path)
        if m:
            uid = int(m.group(1))
            msg = mailparser.BytesParser(policy=mailpolicy.HTTP).parsebytes(b'Content-Type: ' + ctype.encode() + b'\r\n\r\n' + raw)
            fields, files = {}, []
            for part in msg.iter_parts():
                name = part.get_param('name', header='content-disposition')
                if part.get_filename():
                    files.append((part.get_filename(), part.get_payload(decode=True)))
                else:
                    fields[name] = part.get_content().strip()
            if not self.csrf_ok(fields):
                return self.send(403, 'CSRF verification failed')
            if TROUBLE.get('addimage') == 'too_big':
                return self.send(200, page('<div class="alert alert-danger">File too large</div>'))
            dupe = False
            with LOCK:
                if uid not in DB['users']:
                    return self.send(500, 'DoesNotExist')
                for fn, data in files:
                    sha = hashlib.sha256(data).hexdigest()
                    if any(im['sha'] == sha for im in DB['images'].values()):
                        dupe = True
                        continue
                    i = DB['next_image']
                    DB['next_image'] += 1
                    DB['images'][i] = {'user': uid, 'name': fn, 'sha': sha, 'size': len(data)}
                    DB['log'].append(f'New images added to user: {uid}')
            if dupe:
                return self.send(200, page(f'<img id="userpic" name="{uid}"><div class="alert">duplicate</div>'))
            return self.send(302, '', headers=[('Location', f'/userpage/{uid}')])
        return self.send(404, 'not found')


def serve(port, db=None):
    if db:
        load(db)
    s = ThreadingHTTPServer(('127.0.0.1', port), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=8771)
    ap.add_argument('--db', default='')
    a = ap.parse_args()
    if a.db:
        load(a.db)
    print(f'stand-in Image Bank on http://127.0.0.1:{a.port}')
    ThreadingHTTPServer(('127.0.0.1', a.port), H).serve_forever()
