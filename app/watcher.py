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
from .common import HOME, event, log, now_s, q1, session_dir, settings, x

_IMPORT_LOCK = threading.Lock()

SKIP = ('.part', '.tmp', '.crdownload', '~')


class Watcher(threading.Thread):
    def __init__(self):
        super().__init__(name='watcher', daemon=True)
        self.stop = threading.Event()
        self.seen = {}          # path: (size, mtime_ns, stable polls)
        self.done = set()
        self.owner = {}         # path: the customer who was on the station when the file first appeared
        self.scanned = set()    # folders scanned at least once
        self.errors = {}
        self.retry_at = {}
        self.status = {}        # station id: text

    def run(self):
        while not self.stop.is_set():
            t = time.time()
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
            try:
                os.makedirs(folder, exist_ok=True)
            except Exception as e:
                self.status[sid] = f'cannot open {folder}: {e}'
                return
        self.status[sid] = 'watching'
        fkey = os.path.normcase(os.path.abspath(folder))
        first = fkey not in self.scanned          # first look at this folder: old files are not new shots
        cutoff = time.time() - 30 * 60
        from .editors import _key, not_for
        skip = not_for('camera')                  # the finished, print and bank folders, when they lie inside this one
        top_only = bool(stn.get('top_only'))     # their camera folder: the date folders inside hold old shots
        for root, dirs, files in os.walk(folder):
            if top_only:
                dirs[:] = []
            dirs[:] = [d for d in dirs if not d.startswith('.') and _key(os.path.join(root, d)) not in skip]
            for fn in files:
                p = os.path.join(root, fn)
                if p in self.done or fn.startswith('.') or fn.lower().endswith(SKIP) or not imaging.is_photo(fn):
                    continue
                try:
                    stt = os.stat(p)
                except OSError:
                    continue
                # when the file came to this folder, by the folder's own clock (17 Dec 2026, live at the studio: their camera's
                # clock runs 2 h 20 min fast, so its file times look new for hours); a file moved in keeps its old time
                born = getattr(stt, 'st_birthtime', None) or stt.st_ctime
                if born < cutoff:                     # there before, or moved in from an older folder: not a new shot
                    self.done.add(p)                 # old files already in the folder when it was first watched
                    continue
                if p not in self.owner:              # the shot belongs to whoever is on the station as it appears, asked now:
                    self.owner[p] = active_session(sid)      # a long look may have begun before this customer did
                key = (stt.st_size, stt.st_mtime_ns)
                prev = self.seen.get(p)
                if not prev or prev[:2] != key:
                    self.seen[p] = (*key, 0)
                    continue
                stable = prev[2] + 1
                self.seen[p] = (*key, stable)
                if stable < 2 or stt.st_size == 0 or time.time() < self.retry_at.get(p, 0):
                    continue
                ext = os.path.splitext(fn)[1].lower()
                if ext in imaging.RAW_EXT:
                    stem = os.path.splitext(p)[0]
                    if any(os.path.exists(stem + e) for e in ('.jpg', '.JPG', '.jpeg', '.JPEG')):
                        self.done.add(p)             # RAW + JPEG: the JPEG is used
                        continue
                    if time.time() - stt.st_mtime < 5:
                        continue                     # give the JPEG twin a moment to arrive
                fp = f'{os.path.abspath(p).lower()}|{stt.st_size}|{stt.st_mtime_ns}'
                if q1('SELECT id FROM photos WHERE fp=?', (fp,)):
                    self.done.add(p)
                    continue
                try:
                    import_photo(sid, p, fp, self.owner.get(p))
                    self.done.add(p)
                    self.seen.pop(p, None)
                    self.owner.pop(p, None)
                except Exception as e:
                    n = self.errors.get(p, 0) + 1
                    self.errors[p] = n
                    locked = isinstance(e, OSError) and not isinstance(e, FileNotFoundError)
                    self.retry_at[p] = time.time() + min(30, 2 ** n)      # the camera software may still hold it
                    log.warning('import of %s failed (%d): %s', p, n, e)
                    if n >= (12 if locked else 3):
                        self.done.add(p)
                        event('import', f'could not read {fn}: {e}')
        self.scanned.add(fkey)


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
