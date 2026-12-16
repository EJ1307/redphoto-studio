"""One school job: a folder with the class photos, the school's logo and school.json. Everything made for it goes in there too:
<folder>/Done 8x6 ft (the finished files), <folder>/.work (cut-outs, previews). School.json keeps the hand drawn shapes."""
import json, os, re, sys
PICS = ('.jpg', '.jpeg', '.png', '.tif', '.tiff')
DEFAULT = {'lines': [], 'logo': '', 'year': '', 'size_ft': [8, 6], 'dpi': 100, 'carpet': [124, 30, 35], 'shapes': {}}
dir = ''; conf = dict(DEFAULT)

def use(folder):
    global dir, conf
    dir = os.path.abspath(folder); p = os.path.join(dir, 'school.json'); conf = dict(DEFAULT)
    if os.path.exists(p): conf.update(json.load(open(p, encoding='utf8')))
    else: json.dump(conf, open(p, 'w', encoding='utf8'), indent=1)
    os.makedirs(work(), exist_ok=True); os.makedirs(out(), exist_ok=True)

def work(f=''): return os.path.join(dir, '.work', f) if f else os.path.join(dir, '.work')
def out(f=''): return os.path.join(dir, 'Done %gx%g ft' % tuple(conf['size_ft']), f)

def photos():
    """{'amarja': ('GRADE X AMARJA.JPG', 'X', 'AMARJA')}: the class and its name are read from the file's name."""
    r = {}
    for f in sorted(os.listdir(dir)):
        b, e = os.path.splitext(f)
        if e.lower() not in PICS or b.lower() in ('logo', 'reference') or f == conf['logo']: continue
        m = re.match(r'(?:grade|class|std)[ _-]+(\S+)[ _-]+(.+)$', b, re.I); r[re.sub(r'\W+', '_', (m.group(2) if m else b).lower())] = (f, (m.group(1) if m else '').upper(), (m.group(2) if m else b).upper())
    return r

def path(n): return os.path.join(dir, photos()[n][0])
def shapes(n): return (conf.get('shapes') or {}).get(n, [])
