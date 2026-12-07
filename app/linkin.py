"""Photos from a shared link (7 Dec 2026, the owner: "also possible they will drag and drop or upload photos, or share
link of photos, drive link or something, make sure all cases work").

Staff paste a link on step 1 (Pick photos, Add from a link). The studio downloads every photo behind it, in the
background, and each one joins the customer like a camera photo:
- Google Drive: a folder (and its folders inside), or one file. Shared as "Anyone with the link".
- Dropbox: a file or a folder link (a folder comes as a zip).
- Google Photos: a shared album link (photos.app.goo.gl or photos.google.com/share/...).
- Any direct link to a photo (JPEG, PNG, HEIC, camera RAW) or to a zip of photos.
A link to a private file answers with a sign in page, never a photo: it is reported as "not shared publicly".
Only http and https, never this computer or the studio network (a link must not reach the studio's own machines).
"""
import html
import ipaddress
import os
import re
import shutil
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile

from . import imaging
from .common import HOME, log

UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) RedPhotoStudio'}
MAX_FILES = 600
MAX_FILE = 250 * 1024 * 1024
MAX_TOTAL = 8 * 1024 * 1024 * 1024
JOBS = {}                      # id -> state, shown on the Desk while it runs
_lock = threading.Lock()


class LinkError(Exception):
    pass


def _public(url):
    u = urllib.parse.urlsplit(url)
    if u.scheme not in ('http', 'https') or not u.hostname:
        raise LinkError('paste a link that starts with https://')
    try:
        infos = socket.getaddrinfo(u.hostname, None)
    except OSError:
        raise LinkError(f'cannot reach {u.hostname}: is the internet on?')
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split('%')[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise LinkError('that link points inside the studio network; use a Drive, Dropbox or Google Photos link')


def _open(url, timeout=120):
    _public(url)
    req = urllib.request.Request(url, headers=UA)
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 404, 410):
            raise LinkError('the link is not shared publicly, or it is not right: share it as "Anyone with the link"')
        raise LinkError(f'the link answered {e.code}; try again in a minute')
    except urllib.error.URLError as e:
        raise LinkError(f'cannot open the link: {e.reason}')


def _page(url):
    with _open(url, 60) as r:
        return r.read(8 * 1024 * 1024).decode('utf-8', 'replace')


# ---------------------------------------------------------------- what a link holds: a list of (name, download url)

def _drive_id(url):
    for rx in (r'/folders/([A-Za-z0-9_-]{10,})', r'/file/d/([A-Za-z0-9_-]{10,})', r'[?&]id=([A-Za-z0-9_-]{10,})', r'/d/([A-Za-z0-9_-]{10,})'):
        m = re.search(rx, url)
        if m:
            return m.group(1)
    return None


def _drive_folder(fid, path='', depth=0, out=None):
    out = [] if out is None else out
    if depth > 4 or len(out) >= MAX_FILES:
        return out
    page = _page(f'https://drive.google.com/embeddedfolderview?id={fid}')
    if 'flip-entry' not in page and ('accounts.google.com' in page or 'ServiceLogin' in page):
        raise LinkError('this Drive folder is not shared publicly: in Drive, Share, General access, "Anyone with the link"')
    for m in re.finditer(r'<div class="flip-entry" id="entry-([^"]+)".*?<a href="([^"]+)".*?flip-entry-title">([^<]*)</div>', page, re.S):
        eid, href, title = m.group(1), m.group(2), html.unescape(m.group(3)).strip()
        if '/folders/' in href:
            _drive_folder(eid, f'{path}{title}/', depth + 1, out)
        elif imaging.is_photo(title) or title.lower().endswith('.zip'):
            out.append((title, f'https://drive.usercontent.google.com/download?id={eid}&export=download&confirm=t'))
    return out


def _gphotos(url):
    page = _page(url)
    found = []
    for u in re.findall(r'https://lh3\.googleusercontent\.com/pw/[A-Za-z0-9_-]{40,}', page):
        if u not in found:
            found.append(u)
    if not found:
        raise LinkError('no photos found in that Google Photos link: share the album with "Link sharing" on')
    # the first picture on the page is the album's cover, the same as one of its photos: =d gives each original
    return [(f'photo_{i + 1:03d}.jpg', u + '=d') for i, u in enumerate(found[:MAX_FILES])]


def entries(url):
    """What the link holds, as (file name, download url). A Dropbox or direct link is one entry (maybe a zip)."""
    url = url.strip()
    host = (urllib.parse.urlsplit(url).hostname or '').lower()
    if host.endswith('drive.google.com') or host.endswith('docs.google.com') or host == 'drive.usercontent.google.com':
        fid = _drive_id(url)
        if not fid:
            raise LinkError('that Drive link has no file or folder in it')
        if '/folders/' in url or 'embeddedfolderview' in url:
            got = _drive_folder(fid)
            if not got:
                raise LinkError('no photos in that Drive folder')
            return got
        return [('', f'https://drive.usercontent.google.com/download?id={fid}&export=download&confirm=t')]
    if host.endswith('dropbox.com'):
        u = urllib.parse.urlsplit(url)
        q = [(k, v) for k, v in urllib.parse.parse_qsl(u.query) if k != 'dl'] + [('dl', '1')]
        return [('', urllib.parse.urlunsplit((u.scheme, u.netloc, u.path, urllib.parse.urlencode(q), '')))]
    if host == 'photos.app.goo.gl' or host.endswith('photos.google.com') or host == 'goo.gl':
        return _gphotos(url)
    if host.endswith('1drv.ms') or host.endswith('onedrive.live.com') or host.endswith('wetransfer.com') or host == 'we.tl':
        raise LinkError('OneDrive and WeTransfer links cannot be read here: download the photos and drag them in, or use a Drive or Dropbox link')
    return [('', url)]


# ---------------------------------------------------------------- downloading

def _name_from(r, url, fallback):
    cd = r.headers.get('Content-Disposition') or ''
    m = re.search(r"filename\*=UTF-8''([^;]+)", cd) or re.search(r'filename="?([^";]+)"?', cd)
    if m:
        return os.path.basename(urllib.parse.unquote(m.group(1)).replace('\\', '/'))
    if fallback:
        return fallback
    base = os.path.basename(urllib.parse.urlsplit(r.geturl() or url).path) or 'photo'
    ctype = (r.headers.get('Content-Type') or '').split(';')[0].strip().lower()
    ext = {'image/jpeg': '.jpg', 'image/png': '.png', 'image/heic': '.heic', 'image/tiff': '.tif', 'image/webp': '.webp', 'application/zip': '.zip'}.get(ctype, '')
    return base if os.path.splitext(base)[1] else base + ext


def _download(url, folder, name, state):
    with _open(url, 300) as r:
        ctype = (r.headers.get('Content-Type') or '').lower()
        size = int(r.headers.get('Content-Length') or 0)
        if size > MAX_FILE:
            raise LinkError(f'{name or "a file"} is bigger than 250 MB')
        fname = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', _name_from(r, url, name))[:140] or 'photo.jpg'
        if 'text/html' in ctype:
            raise LinkError('not shared publicly: the link opens a sign in page, not the photos')
        dest = os.path.join(folder, fname)
        k = 1
        while os.path.exists(dest):
            stem, ext = os.path.splitext(fname)
            dest = os.path.join(folder, f'{stem}_{k}{ext}')
            k += 1
        got = 0
        with open(dest, 'wb') as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                got += len(chunk)
                state['bytes'] += len(chunk)
                if got > MAX_FILE or state['bytes'] > MAX_TOTAL:
                    raise LinkError('too big: the link holds more than the studio takes at once (8 GB)')
                f.write(chunk)
    return dest


def _unzip(path, folder):
    out = []
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            name = os.path.basename(info.filename.replace('\\', '/'))
            if info.is_dir() or not name or name.startswith('._') or '__MACOSX' in info.filename or not imaging.is_photo(name):
                continue
            if info.file_size > MAX_FILE:
                continue
            dest = os.path.join(folder, f'{len(out):04d}_{name}')
            with z.open(info) as src, open(dest, 'wb') as f:
                shutil.copyfileobj(src, f, 1 << 20)
            out.append(dest)
            if len(out) >= MAX_FILES:
                break
    return out


def run(job, url, add):
    """Downloads the link's photos and hands each to add(path) -> 'added' | 'duplicate'. Never raises."""
    st = JOBS[job]
    folder = os.path.join(HOME, 'inbox', 'link-' + uuid.uuid4().hex)
    os.makedirs(folder, exist_ok=True)
    try:
        st['state'] = 'looking'
        todo = entries(url)
        st['total'] = len(todo)
        st['state'] = 'downloading'
        for name, u in todo:
            try:
                path = _download(u, folder, name, st)
                files = _unzip(path, folder) if zipfile.is_zipfile(path) else [path]
                if path not in files:
                    os.remove(path)
                    st['total'] += max(0, len(files) - 1)
                for p in files:
                    if not imaging.is_photo(os.path.basename(p)) or not _looks_like_photo(p):
                        st['skipped'] += 1
                        continue
                    res = add(p)
                    st['added' if res == 'added' else 'duplicate'] += 1
                    st['done'] += 1
            except LinkError as e:
                if st['total'] == 1:
                    raise
                st['errors'].append(f'{name or "a file"}: {e}')
            except Exception as e:
                log.exception('link import: %s', name)
                st['errors'].append(f'{name or "a file"}: {e}'[:200])
        if not st['added'] and not st['duplicate']:
            st['state'], st['message'] = 'failed', (st['errors'][0] if st['errors'] else 'no photos in that link')
        else:
            st['state'] = 'done'
    except LinkError as e:
        st['state'], st['message'] = 'failed', str(e)
    except Exception as e:
        log.exception('link import')
        st['state'], st['message'] = 'failed', f'the link could not be read: {e}'[:200]
    finally:
        st['finished'] = time.time()
        shutil.rmtree(folder, ignore_errors=True)


def _looks_like_photo(path):
    """A real picture file, not a sign in page saved with a .jpg name."""
    with open(path, 'rb') as f:
        head = f.read(16)
    return not head.lstrip().lower().startswith((b'<!doctype', b'<html'))


def start(url, add):
    job = uuid.uuid4().hex[:12]
    with _lock:
        for k in [k for k, v in JOBS.items() if v.get('finished') and time.time() - v['finished'] > 3600]:
            JOBS.pop(k, None)
        JOBS[job] = {'state': 'starting', 'total': 0, 'done': 0, 'added': 0, 'duplicate': 0, 'skipped': 0, 'bytes': 0,
                     'errors': [], 'message': '', 'finished': None}
    threading.Thread(target=run, args=(job, url, add), name='link-import', daemon=True).start()
    return job
