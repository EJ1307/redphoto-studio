"""Pretend editor: for each photo waiting in Studio (an MG number with no edit yet in STUDIO SITTING), saves a brighter
copy into STUDIO SITTING as "MG...  4x6.jpg", the way their editors save. Only photos from today are touched.
    python editor.py          once
    python editor.py watch    keeps going"""
import os, re, sys, time
from PIL import Image, ImageEnhance
R = os.environ.get('PARAMOUNT_LAB', r'C:\ParamountLAN'); ST = os.path.join(R, 'Studio'); SS = os.path.join(ST, 'STUDIO SITTING')
def done_nos():
    out = set()
    for d, _, fs in os.walk(SS):
        for f in fs:
            m = re.match(r'(MG\d+)', f)
            if m: out.add(m.group(1))
    return out
def once():
    have = done_nos(); n = 0
    for f in sorted(os.listdir(ST)):
        m = re.match(r'(MG\d+)', f); p = os.path.join(ST, f)
        if not m or m.group(1) in have or not os.path.isfile(p) or time.time() - os.path.getmtime(p) > 86400 * 2:
            continue
        if time.time() - os.path.getmtime(p) < 2: continue          # still being copied
        im = Image.open(p).convert('RGB')
        im = ImageEnhance.Brightness(im).enhance(1.08); im = ImageEnhance.Contrast(im).enhance(1.06); im = ImageEnhance.Color(im).enhance(1.06)
        dest = os.path.join(SS, f'{m.group(1)}  4x6.jpg')
        im.save(dest + '.part.jpg', quality=92); os.replace(dest + '.part.jpg', dest)
        print('edited', m.group(1), flush=True); n += 1
    return n
if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'watch':
        print('pretend editor watching Studio', flush=True)
        while True:
            once(); time.sleep(3)
    else:
        print(once(), 'edited')
