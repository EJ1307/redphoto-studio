"""Step 1 to 2: the camera's hot folder. Each station (camera) has its own folder; the camera's tether software
(EOS Utility, Nikon NX Tether, digiCamControl, Capture One, Lightroom) saves every shot there. A new file is taken in
once its size has stopped changing, copied into the station's current customer, and shown on that station's screen.
Photos that come in while no customer is started wait as "unassigned" on the Desk screen.
"""
import os
import shutil
import sqlite3
import threading
import time

from . import imaging
from .common import HOME, event, jload, jsave, log, now_s, q1, session_dir, settings, x

_IMPORT_LOCK = threading.Lock()

SKIP = ('.part', '.tmp', '.crdownload', '~')


class Watcher(threading.Thread):
    def __init__(self):
        super().__init__(name='watcher', daemon=True)
        self.stop = threading.Event()
        self.seen = {}          # path: (size, mtime_ns, stable polls)
        self.done = set()       # (path, size, mtime_ns) of files taken in or passed over
        self.owner = {}         # path: the customer who was on the station when the file first appeared
        self.scanned = set()    # folders scanned at least once
        self.errors = {}
        self.retry_at = {}
        self.status = {}        # station id: text
        self._watched = None    # folder identity: when it was first watched (watched-folders.json)
        self.taken = {}         # path: (creation time, when taken in) of the last shot taken in under that name

    def run(self):
        while not self.stop.is_set():
            t = time.time()
            if not (settings().get('screen') or {}).get('camera_auto', True):
                # Settings, Cameras: off (18 Dec 2026, the owner: "turn off automatic addition for now, the person
                # selecting is fine"): nothing comes in by itself; photos are added on the screen with Add photos
                for stn in settings()['stations']:
                    self.status[int(stn['id'])] = 'off: photos are added by hand'
                self.stop.wait(2.0)
                continue
            for stn in settings()['stations']:
                try:
                    self.scan(stn)
                except Exception:
                    log.exception('watcher scan of station %s failed', stn.get('id'))
            self.stop.wait(max(1.0, min(10.0, 2 * (time.time() - t))))      # a big folder on the network: no hammering

    def scan(self, stn):
        folder = stn.get('hot_folder')
        sid = int(stn['id'])
        if not folder:
            self.status[sid] = 'no hot folder set'
            return
        if not os.path.isdir(folder):
            if not _ours(folder):                # their share: never made here (18 Dec 2026: a Studio folder renamed
                self.status[sid] = f'cannot open {folder}'      # for a moment came back as an empty copy made by us)
                return
            try:
                os.makedirs(folder, exist_ok=True)
            except Exception as e:
                self.status[sid] = f'cannot open {folder}: {e}'
                return
        self.status[sid] = 'watching'
        fkey = os.path.normcase(os.path.abspath(folder))
        # 18 Dec 2026: the same folder reached by another address (C:\ and \\PC\, a drive letter) poured the last 30
        # minutes of other customers' shots onto the open customer. Only files made after this folder (by its own
        # identity on the drive) was first watched are new; a file already taken in (same name, size and time) is
        # known under any address.
        cutoff = max(time.time() - 30 * 60, self._since(folder) - 5)
        from .editors import _key, not_for
        skip = not_for('camera')                  # the finished, print and bank folders, when they lie inside this one
        top_only = bool(stn.get('top_only'))     # their camera folder: the date folders inside hold old shots
        for p, fn, stt in _files(folder, top_only, skip, _key):
            key = (p, stt.st_size, stt.st_mtime_ns)          # a new shot with an old shot's name is a new file (18 Dec 2026)
            if key in self.done:
                continue
            # when the file came to this folder, by the folder's own clock (17 Dec 2026, live at the studio: their camera's
            # clock runs 2 h 20 min fast, so its file times look new for hours); a file moved in keeps its old time
            born = getattr(stt, 'st_birthtime', None) or stt.st_ctime
            if born < cutoff:                     # there before, or moved in from an older folder: not a new shot
                self.done.add(key)
                continue
            was = self.taken.get(p)
            if was and was[0] == born and time.time() - was[1] < 120:
                self.done.add(key)                # the same shot touched again by the camera software just after: not new
                continue
            if p not in self.owner:              # whoever was on the station when the shot was made
                self.owner[p] = _owner(sid, born)
            prev = self.seen.get(p)
            if not prev or prev[:2] != key[1:]:
                self.seen[p] = (*key[1:], 0)
                continue
            stable = prev[2] + 1
            self.seen[p] = (*key[1:], stable)
            if stable < 2 or stt.st_size == 0 or time.time() < self.retry_at.get(p, 0):
                continue
            ext = os.path.splitext(fn)[1].lower()
            if ext in imaging.RAW_EXT:
                stem = os.path.splitext(p)[0]
                if any(os.path.exists(stem + e) for e in ('.jpg', '.JPG', '.jpeg', '.JPEG')):
                    self.done.add(key)               # RAW + JPEG: the JPEG is used
                    continue
                if time.time() - stt.st_mtime < 5:
                    continue                     # give the JPEG twin a moment to arrive
            fp = f'{os.path.abspath(p).lower()}|{stt.st_size}|{stt.st_mtime_ns}'
            if q1('SELECT id FROM photos WHERE fp=?', (fp,)) or q1('SELECT id FROM photos WHERE name=? AND fp LIKE ?', (fn, f'%|{stt.st_size}|{stt.st_mtime_ns}')):
                self.done.add(key)
                continue
            try:
                import_photo(sid, p, fp, self.owner.get(p))
                self.done.add(key)
                self.taken[p] = (born, time.time())
                for d in (self.seen, self.owner, self.errors, self.retry_at):
                    d.pop(p, None)
            except Exception as e:
                n, t0, was = self.errors.get(p, (0, time.time(), key))
                if was != key:                       # the file changed since the last try: a fresh start
                    n, t0 = 0, time.time()
                n += 1
                self.errors[p] = (n, t0, key)
                # a file the camera software still holds, or one still being written (it reads as cut short, 18 Dec
                # 2026: a write with pauses was dropped after 8 seconds): tried again for about a minute
                held = isinstance(e, (OSError, ValueError)) and not isinstance(e, FileNotFoundError)
                self.retry_at[p] = time.time() + min(15, 2 ** n)
                log.warning('import of %s failed (%d): %s', p, n, e)
                if n >= 3 and (not held or time.time() - t0 >= 60):
                    self.done.add(key)               # given up for this version of the file: a changed file is tried again
                    event('import', f'could not read {fn}: {e}')
        self.scanned.add(fkey)

    def _since(self, folder):
        """When this folder (however it is reached) was first watched: from then on its new files are new shots. A
        folder photos already came from (before 18 Dec 2026) counts as watched long ago."""
        from .editors import _key
        k = repr(_key(folder))
        if self._watched is None:
            self._watched = jload(WATCHED, {}) or {}
        if k not in self._watched:
            old = q1('SELECT id FROM photos WHERE lower(src) LIKE ? LIMIT 1', (os.path.abspath(folder).lower().rstrip('\\/') + '%',))
            self._watched[k] = 0.0 if old else time.time()
            try:
                jsave(WATCHED, self._watched)
            except Exception as e:
                log.warning('watcher: %s', e)
        return float(self._watched[k])


WATCHED = os.path.join(HOME, 'watched-folders.json')


def _ours(folder):
    """A camera folder inside this computer's own studio folder (made when missing); never one on the studio's share."""
    from .common import default_shared_root
    r = os.path.normcase(os.path.abspath(default_shared_root()))
    f = os.path.normcase(os.path.abspath(folder))
    return f == r or f.startswith(r + os.sep)


def _files(folder, top_only, skip, key):
    """Every file in the camera folder (its date folders too, unless top_only), with the listing's own file times."""
    todo = [folder]
    while todo:
        d = todo.pop()
        try:
            with os.scandir(d) as it:
                entries = list(it)
        except OSError:
            continue
        for e in entries:
            try:
                if e.is_dir():
                    if not top_only and not e.name.startswith('.') and key(e.path) not in skip:
                        todo.append(e.path)
                    continue
                fn = e.name
                if fn.startswith('.') or fn.lower().endswith(SKIP) or not imaging.is_photo(fn):
                    continue
                yield e.path, fn, e.stat()
            except OSError:
                continue


def _owner(sid, born):
    """The customer a shot belongs to: who was on the station when the file was made, when this computer's clock and
    the folder's agree (a shot made just before the screen switched customers stays with the first); else who is on
    the station now."""
    import datetime as _dt
    now = time.time()
    if now - 15 <= born <= now + 2:
        s = session_at(sid, _dt.datetime.fromtimestamp(int(born)))
        if s:
            return s
    return active_session(sid)


def active_session(station_id):
    row = q1('SELECT active_session FROM stations WHERE id=?', (station_id,))
    return row['active_session'] if row else None


def switch_station(station_id, session_id):
    """Records who is on a station from now: ends the last customer's time there, starts the next one's."""
    t = now_s()
    x('UPDATE station_log SET end=? WHERE station=? AND end IS NULL', (t, station_id))
    if session_id:
        x('INSERT INTO station_log(station, session_id, start) VALUES(?,?,?)', (station_id, session_id, t))
    x('INSERT INTO stations(id, active_session) VALUES(?, ?) ON CONFLICT(id) DO UPDATE SET active_session=excluded.active_session',
      (station_id, session_id))


def session_at(station_id, when):
    """The customer who was on the station at that moment (hub clock), or None (the photo waits as Unassigned)."""
    w = when.isoformat(sep=' ') if hasattr(when, 'isoformat') else str(when)
    row = q1('SELECT session_id FROM station_log WHERE station=? AND start<=? AND (end IS NULL OR end>?) ORDER BY start DESC LIMIT 1',
             (station_id, w, w))
    return row['session_id'] if row else None


def import_photo(station_id, path, fp, sess, sha=None, shot_at=None, via='camera folder'):
    folder = session_dir(sess, 'orig') if sess else os.path.join(HOME, 'unassigned', f'station-{station_id}')
    os.makedirs(folder, exist_ok=True)
    base = os.path.basename(path)
    with _IMPORT_LOCK:                   # two uploads with the same name at once must not pick the same file (18 Dec 2026)
        dupe = q1('SELECT id FROM photos WHERE fp=?', (fp,)) if fp else None
        if dupe:
            return dupe['id']
        dest = os.path.join(folder, base)
        k = 1
        while os.path.exists(dest) or os.path.exists(dest + '.part'):
            stem, ext = os.path.splitext(base)
            dest = os.path.join(folder, f'{stem}_{k}{ext}')
            k += 1
        open(dest + '.part', 'wb').close()          # holds the name while the copy runs
    try:
        shutil.copy2(path, dest + '.part')
        os.replace(dest + '.part', dest)
    except Exception:
        for f in (dest + '.part', dest):
            try:
                os.remove(f)
            except OSError:
                pass
        raise
    stem = os.path.splitext(os.path.basename(dest))[0]
    pv_dir = os.path.join(os.path.dirname(folder), 'preview') if sess else os.path.join(folder, 'preview')
    preview = os.path.join(pv_dir, stem + '.jpg')
    thumb = os.path.join(pv_dir, stem + '_t.jpg')
    try:
        w, h = imaging.make_previews(dest, preview, thumb)
    except Exception:
        try:
            os.remove(dest)
        except OSError:
            pass
        raise ValueError(f'{base} is not a photo that can be opened')
    try:
        pid = x('INSERT INTO photos(session_id, station, name, src, orig, preview, thumb, w, h, imported_at, fp, sha, shot_at, via) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (sess, station_id, base, path, dest, preview, thumb, w, h, now_s(), fp, sha, shot_at, via))
    except sqlite3.IntegrityError:               # the same photo came in twice at the same moment: keep the first
        for f in (dest, preview, thumb):
            try:
                os.remove(f)
            except OSError:
                pass
        return (q1('SELECT id FROM photos WHERE fp=?', (fp,)) or {}).get('id')
    x('INSERT INTO stations(id, last_import) VALUES(?, ?) ON CONFLICT(id) DO UPDATE SET last_import=excluded.last_import', (station_id, now_s()))
    log.info('station %s: %s -> session %s (%s)', station_id, base, sess, via)
    return pid
