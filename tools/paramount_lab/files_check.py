"""Checks of the files side of Paramount's way (18 Dec 2026), without a server: run by tools/selftest.py, or by hand
    python tools/paramount_lab/files_check.py
It makes its own throwaway data folder and a small copy of their layout, and prints one JSON line of results."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

TMP = tempfile.mkdtemp(prefix='paramount-files-')
os.environ['REDPHOTO_HOME'] = os.path.join(TMP, 'data')
os.environ.setdefault('REDPHOTO_NO_TRACK', '1')
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
LAB = os.path.join(TMP, 'lab')
ST, D2X = os.path.join(LAB, 'Studio'), os.path.join(LAB, 'Studio', 'D2X')
SS = os.path.join(ST, 'STUDIO SITTING')
PR = os.path.join(SS, 'print')
for d in (D2X, os.path.join(SS, '1  back', '16-12-2026', 'Sunil'), PR, os.path.join(ST, 'EXTRA')):
    os.makedirs(d, exist_ok=True)
os.makedirs(os.environ['REDPHOTO_HOME'], exist_ok=True)
json.dump({'stations': [{'id': 1, 'name': 'Studio 1', 'hot_folder': D2X, 'top_only': True}],
           'folders': {'edit': ST, 'edited': SS, 'print': PR, 'style': 'paramount'}},
          open(os.path.join(os.environ['REDPHOTO_HOME'], 'settings.json'), 'w'))

from PIL import Image  # noqa: E402
from app import common, editors, watcher  # noqa: E402
from app.common import q1, x  # noqa: E402

common.conn()
FIX = os.path.join(ROOT, 'tests', 'fixtures', 'photos')
out = {}
mm = time.strftime('%m%y')


def pic(path, colour=(200, 200, 200), old=False):
    Image.new('RGB', (600, 900), colour).save(path, quality=85)
    if old:
        t = time.time() - 2 * 86400
        os.utime(path, (t, t))
        if os.name == 'nt':
            subprocess.run(['powershell', '-NoProfile', '-Command', f"(Get-Item -LiteralPath '{path}').CreationTime=(Get-Date).AddDays(-2)"],
                           capture_output=True)


try:
    # 1: a job number already used anywhere in their folders (any depth, any case) is never given again, and an old
    # file with the photo's number is never taken as its edit
    pic(os.path.join(SS, '1  back', '16-12-2026', 'Sunil', f'MG{mm}783  5x7.jpg'), old=True)
    open(os.path.join(ST, 'EXTRA', f'mg{mm}790 walk in.jpg'), 'wb').write(b'x')
    open(os.path.join(PR, f'MG{mm}999  6x4  1.jpg'), 'wb').write(b'x')            # a bill in the print folder: not a job
    no = editors.next_job_no()
    out['number'] = no
    sid = x("INSERT INTO sessions(station, name, phone, dob, status, created_at) VALUES(1, 'Test', '9000000000', '1990-01-01', 'shooting', ?)", (common.now_s(),))
    src = os.path.join(TMP, 'cam.jpg')
    pic(src)
    pid = x("INSERT INTO photos(session_id, station, name, src, orig, imported_at, fp) VALUES(?,1,'cam.jpg',?,?,?,?)", (sid, src, src, common.now_s(), 'x|1|1'))
    oid = x("INSERT INTO orders(session_id, station, package, photo_ids, status, total, paid_at, bill_no) VALUES(?,1,?,?,'editing',100,?, 'RP-T1')",
            (sid, json.dumps({'kind': 'print', 'print_size': '5x7', 'copies': 3}), json.dumps([pid]), common.now_s()))
    editors._cols()
    x("INSERT INTO edits(order_id, photo_id, recipe, auto, source, flags, photo_no, handed_at, version, updated_at) VALUES(?,?,'{}','{}','editor','[]',?,?,0,?)",
      (oid, pid, no, time.time(), common.now_s()))
    o = q1('SELECT * FROM orders WHERE id=?', (oid,))
    old = os.path.join(SS, f'{no}  OLD.jpg')
    pic(old, old=True)
    seen = []
    for _ in range(3):
        seen.append(editors._their_matches(o, editors._recent(time.time() - 2 * 86400)))
        time.sleep(1.2)
    out['old_file_taken'] = any(seen)
    new = os.path.join(SS, f'{no}  4x6.jpg')
    pic(new, (90, 90, 250))
    got = {}
    for _ in range(4):
        got = editors._their_matches(o, editors._recent(time.time() - 2 * 86400)) or got
        time.sleep(1.2)
    out['new_file_taken'] = bool(got) and got.get(pid, ('',))[0] == new

    # 9 and 3: print files go to the print folder as "<bill>  <size>  <n>  x3"; a print folder that cannot be reached
    # leaves them waiting (the order says why), and they go once it is back
    pf = os.path.join(TMP, 'RP-T1_01of01_5x7.jpg')
    pic(pf)
    x("INSERT INTO prints(order_id, photo_id, file, size, copies, status, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)",
      (oid, pid, pf, '5x7', 3, 'ready', common.now_s(), common.now_s()))
    os.rename(PR, PR + '_off')
    out['waiting_when_down'] = editors.share_prints(oid)
    out['error_when_down'] = (q1('SELECT error FROM orders WHERE id=?', (oid,)) or {}).get('error') or ''
    out['print_folder_made'] = os.path.isdir(PR)
    os.rename(PR + '_off', PR)
    out['waiting_when_back'] = editors.share_prints(oid)
    out['print_files'] = sorted(f for f in os.listdir(PR) if f.startswith('RP-T1'))
    out['error_when_back'] = (q1('SELECT error FROM orders WHERE id=?', (oid,)) or {}).get('error')

    # 2: the camera folder reached by another address (a junction here, C:\ and \\PC\ at the studio) brings nothing
    # old onto the open customer; a new shot still comes in
    w = watcher.Watcher()
    shutil.copyfile(os.path.join(FIX, 'IMG_0001.jpg'), os.path.join(D2X, 'SHP_0001.JPG'))
    stn = {'id': 1, 'hot_folder': D2X, 'top_only': True}
    for _ in range(4):
        w.scan(stn)
        time.sleep(0.4)
    n1 = q1('SELECT COUNT(*) n FROM photos')['n']
    other = os.path.join(TMP, 'D2X other address')
    made = subprocess.run(['cmd', '/c', 'mklink', '/J', other, D2X], capture_output=True).returncode == 0 if os.name == 'nt' else False
    if not made:
        os.symlink(D2X, other)
    stn2 = {'id': 1, 'hot_folder': other, 'top_only': True}
    for _ in range(4):
        w.scan(stn2)
        time.sleep(0.4)
    n2 = q1('SELECT COUNT(*) n FROM photos')['n']
    shutil.copyfile(os.path.join(FIX, 'IMG_0002.jpg'), os.path.join(D2X, 'SHP_0002.JPG'))
    for _ in range(4):
        w.scan(stn2)
        time.sleep(0.4)
    n3 = q1('SELECT COUNT(*) n FROM photos')['n']
    out['camera'] = [n1, n2, n3]
    # 6: a new shot with an old shot's name comes in too
    os.remove(os.path.join(D2X, 'SHP_0001.JPG'))
    time.sleep(0.5)
    shutil.copyfile(os.path.join(FIX, 'IMG_0003.jpg'), os.path.join(D2X, 'SHP_0001.JPG'))
    for _ in range(4):
        w.scan(stn2)
        time.sleep(0.4)
    out['reused_name'] = q1('SELECT COUNT(*) n FROM photos')['n'] - n3
    if made:
        os.rmdir(other)
except Exception:
    import traceback
    out['crash'] = traceback.format_exc()[-600:]
finally:
    try:
        common.conn().close()
    except Exception:
        pass
print(json.dumps(out))
shutil.rmtree(TMP, ignore_errors=True)
