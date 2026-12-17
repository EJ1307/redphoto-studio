"""Pretend camera: puts the next shot into Studio\\D2X as SHP_<n>.JPG, like their camera does.
    python camera.py [how many]"""
import os, sys, glob, shutil, re
R = os.environ.get('PARAMOUNT_LAB', r'C:\ParamountLAN'); D2X = os.path.join(R, 'Studio', 'D2X')
pool = sorted(glob.glob(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'tests', 'fixtures', 'photos', '*.jpg')))
have = [int(m.group(1)) for f in os.listdir(D2X) for m in [re.match(r'SHP_(\d+)\.JPG$', f, re.I)] if m]
n = max(have + [9975])
for i in range(int(sys.argv[1]) if len(sys.argv) > 1 else 1):
    n += 1
    src = pool[(n - 9976) % len(pool)]
    dest = os.path.join(D2X, f'SHP_{n}.JPG')
    shutil.copyfile(src, dest + '.part'); os.replace(dest + '.part', dest)
    print('shot', os.path.basename(dest))
