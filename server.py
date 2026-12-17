"""RedPhoto Studio: the studio's photo workflow from camera to delivery, on one Windows PC.

    python server.py            start (the screens are at http://<this PC>:8460)
    python server.py --port N   another port

Everything it keeps (photos, database, bills, logs, keys) is in %USERPROFILE%\\RedPhotoStudio, or REDPHOTO_HOME.
"""
import argparse
import datetime as dt
import os
import shutil
import socket
import sqlite3
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import common, jobs, report, watcher, web  # noqa: E402,F401  (report counts error lines from the start)
from app.common import BACKUP_DIR, DB_FILE, HOME, SESSIONS_DIR, log, q, settings, today_s, x  # noqa: E402


def lan_ips():
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('10.255.255.255', 1))
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    try:
        for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(i[4][0])
    except Exception:
        pass
    return sorted(i for i in ips if not i.startswith('127.'))


def backup_now():
    os.makedirs(BACKUP_DIR, exist_ok=True)
    dest = os.path.join(BACKUP_DIR, f'studio-{today_s()}.db')
    src = sqlite3.connect(DB_FILE)
    dst = sqlite3.connect(dest + '.part')
    with dst:
        src.backup(dst)
    dst.close()
    src.close()
    os.replace(dest + '.part', dest)
    # the daily copies only: the copies taken before an update (studio-before-*) keep their own three
    for old in sorted(f for f in os.listdir(BACKUP_DIR) if f.endswith('.db') and not f.startswith('studio-before-'))[:-14]:
        os.remove(os.path.join(BACKUP_DIR, old))
    log.info('backup %s', dest)


def retention():
    """Settings retention_days > 0: photo files of customers who took their order more than that many days ago are
    deleted (bills and the database rows stay). 0 keeps everything."""
    days = int(settings().get('retention_days') or 0)
    if days <= 0:
        return
    cut = (dt.datetime.now() - dt.timedelta(days=days)).isoformat(sep=' ')
    for s in q("SELECT * FROM sessions WHERE status='closed' AND closed_at < ?", (cut,)):
        open_orders = q("SELECT id FROM orders WHERE session_id=? AND status NOT IN ('given','void')", (s['id'],))
        folder = os.path.join(SESSIONS_DIR, str(s['id']))
        if open_orders or not os.path.isdir(folder):
            continue
        moved = q("SELECT id FROM photos WHERE session_id != ? AND lower(orig) LIKE ?", (s['id'], folder.lower() + '%'))
        if moved:
            continue                     # a photo in this folder was moved to another customer: keep the folder
        shutil.rmtree(folder, ignore_errors=True)
        x("UPDATE sessions SET status='purged' WHERE id=?", (s['id'],))
        log.info('retention: removed photos of customer %s', s['id'])


def housekeeping(stop):
    last, learned = None, 0.0
    while not stop.is_set():
        try:
            if last != today_s():
                backup_now()
                retention()
                last = today_s()
            if time.time() - learned > 3600:          # the look learns from new Photoshop edits once 5 are in
                learned = time.time()
                from app import studio
                studio.maybe_learn()
        except Exception:
            log.exception('housekeeping failed')
        stop.wait(300)


def _alive(pid):
    if os.name == 'nt':
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return code.value == 259                         # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _watch_parent(pid, srv):
    while _alive(pid):
        time.sleep(2)
    log.info('the desktop app is gone: stopping')
    srv.shutdown()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=0)
    ap.add_argument('--host', default='0.0.0.0')
    a = ap.parse_args()
    st = settings()
    port = a.port or int(st.get('port') or 8460)
    try:
        srv = web.make_server(port, a.host)     # a second copy stops here, before it touches any job
    except OSError:
        print(f'RedPhoto Studio is already running (port {port} is in use). Close the other window first.')
        sys.exit(1)
    from app import move
    if move.land():                          # the studio came over from another main computer
        st = settings()
    common.conn()
    from app import staff as staff_mod
    pin = staff_mod.ensure_owner()
    jobs.resume()
    stop = threading.Event()
    w = watcher.Watcher()
    web.WATCHER = w
    w.start()
    runners = [jobs.Runner(('edit',), 'editor'), jobs.Runner(('print', 'deliver'), 'printer')]
    for r in runners:
        r.start()
    threading.Thread(target=housekeeping, args=(stop,), name='housekeeping', daemon=True).start()
    from app import support, editors
    support.start(stop)                          # tells Red Dot when something goes wrong (the support chat)
    try:                                         # the studio's shared folders: 1 Camera, 2 To edit, 3 Edited, 4 Print, 5 Bank
        print(f'  Studio folders:  {editors.ensure()}')
    except Exception as e:
        print(f'  Studio folders: not ready ({e}); choose them in Settings')
    editors.start(stop)                          # the editors' finished photos, taken from 3 Edited
    if os.path.isfile(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'plugins', '__init__.py')):
        import plugins                           # add-ons beside the app (the Image Bank); without the folder nothing changes
        plugins.start(stop)
    from app import guard
    guard.start(stop, port)                      # one main app per Studio folder (18 Dec 2026)
    print(f'\nParamount Studios is running. Data folder: {HOME}')
    print(f'  On this PC:      http://localhost:{port}')
    for ip in lan_ips():
        print(f'  On the network:  http://{ip}:{port}')
        for stn in st['stations']:
            print(f"  Customer screen, {stn['name']}: http://{ip}:{port}/screen?s={stn['id']}&k={common.screen_key(stn['id'])}")
    if pin:
        print(f'  First start: the owner PIN is {pin} (also in {os.path.join(HOME, "first-login.txt")}). Add staff in Settings.')
    print('Keep this window open. Close it or press Ctrl+C to stop.\n', flush=True)
    parent = int(os.environ.get('REDPHOTO_PARENT_PID') or 0)
    if parent:                                       # started by the desktop app: stop when it is gone
        threading.Thread(target=_watch_parent, args=(parent, srv), name='parent', daemon=True).start()
    try:
        srv.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        w.stop.set()
        for r in runners:
            r.stop.set()
        srv.server_close()


if __name__ == '__main__':
    main()
