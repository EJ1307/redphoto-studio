"""Live test helper (17 Dec 2026): for every open order whose photo carries an MG number, take the editor's newest save
with that number from their STUDIO SITTING (read only) into Red Photo's own finished folder on this PC.
    python bridge/live_pull_edits.py"""
import os, re, shutil, sqlite3, time, json
SIT = r'\\192.168.10.100\Studio\STUDIO SITTING'
HOME = r'C:\ParamountMain'; ED = os.path.join(HOME, 'Studio folders', '3 Edited')
seen, done = {}, {}
def files(top, depth=2, since=None):
    out = []
    try:
        for e in os.scandir(top):
            if e.is_file() and e.name.lower().endswith(('.jpg', '.jpeg', '.png', '.tif', '.tiff')):
                out.append(e)
            elif e.is_dir() and depth and not e.name.startswith('.') and e.stat().st_mtime > since:
                out += files(e.path, depth - 1, since)
    except OSError:
        pass
    return out
while True:
    try:
        c = sqlite3.connect(f'file:{HOME}\\studio.db?mode=ro', uri=True)
        rows = c.execute("SELECT o.bill_no, p.name FROM orders o, json_each(o.photo_ids) j JOIN photos p ON p.id=j.value WHERE o.status='editing'").fetchall()
        c.close()
        want = {}
        for bill, name in rows:
            m = re.search(r'MG\d{4}\d+', name or '')
            if m: want[m.group(0)] = (bill, name)
        if want:
            fs = files(SIT, 2, time.time() - 3 * 86400)
            for no, (bill, name) in want.items():
                rx = re.compile(r'(?<![0-9A-Za-z])' + no + r'(?!\d)')
                hits = [e for e in fs if rx.search(e.name)]
                for e in hits:
                    st = e.stat(); sig = (st.st_size, st.st_mtime)
                    if seen.get(e.path) == sig and time.time() - st.st_mtime > 2 and done.get(no) != (e.path, sig):
                        dest = os.path.join(ED, bill, os.path.splitext(name)[0] + os.path.splitext(e.name)[1].lower())
                        os.makedirs(os.path.dirname(dest), exist_ok=True)
                        shutil.copyfile(e.path, dest + '.part'); os.replace(dest + '.part', dest)
                        done[no] = (e.path, sig); print(time.strftime('%H:%M:%S'), 'took', e.name, 'for', bill, flush=True)
                    seen[e.path] = sig
    except Exception as ex:
        print('problem:', ex, flush=True)
    time.sleep(3)
