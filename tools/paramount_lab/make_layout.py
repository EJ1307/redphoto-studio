"""python make_layout.py [folder, default C:\\ParamountLAN]

A copy of Paramount's server layout (PMTDC, read 17 Dec 2026) on this PC, with made up example files, for testing
the whole flow while the LAN is off. Nothing here is a real customer."""
import os, shutil, sys, time
from PIL import Image, ImageDraw
R = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else r'C:\ParamountLAN')
T = time.localtime(); mmyy = f'{T.tm_mon:02d}{T.tm_year % 100:02d}'; day = time.strftime('%d-%m-%Y')
dirs = [r'Studio\D2X', r'Studio\D2X\15-12-2026   not selected', r'Studio\STUDIO SITTING', r'Studio\STUDIO SITTING\print',
        r'Studio\STUDIO SITTING\1  back\16-12-2026', r'Studio\size', r'Studio\EXTRA', r'Studio\Old', r"Studio\' A sitting BackuP '",
        rf'Noritsu\{day}', r'Noritsu\#PRINTED', r'Noritsu\RECOPY', 'Studio Sitting', 'Recopy', 'Mail', 'Sales', 'ID & Digital',
        'Digital Painting', 'Friends & family', 'Chromira', 'Scan Work', 'Accounts', 'D2X']
for d in dirs:
    os.makedirs(os.path.join(R, d), exist_ok=True)

def pic(path, label, color=(214, 206, 196)):
    im = Image.new('RGB', (1200, 1800), color); ImageDraw.Draw(im).text((60, 60), label, fill=(60, 60, 60))
    im.save(path, quality=85)
# earlier customers, made up: the desk's numbering this month so far reaches 780
for n, phone in ((778, '9000000101'), (779, '9000000101'), (780, '9000000102')):
    p = os.path.join(R, 'Studio', f'MG{mmyy}{n}  01011990  {phone}.jpg')
    if not os.path.exists(p): pic(p, f'example MG{mmyy}{n}')
for n in (778, 779):
    p = os.path.join(R, r'Studio\STUDIO SITTING', f'MG{mmyy}{n}  01011990  4x6.jpg')
    if not os.path.exists(p): pic(p, f'edited example MG{mmyy}{n}', (232, 226, 218))
p = os.path.join(R, r'Studio\STUDIO SITTING\1  back\16-12-2026', f'MG{mmyy}760  5x7.jpg')
if not os.path.exists(p): pic(p, 'older edit')
old = time.time() - 3 * 86400                     # examples are from earlier days: the pretend editor leaves them alone
for d, _, fs in os.walk(R):
    for f in fs:
        if f.startswith('MG'): os.utime(os.path.join(d, f), (old, old))
print('layout ready in', R)
