"""Reads Paramount's RATE CARD.xlsx (17 Dec 2026) into the app's price list, table by table, prices exactly as in the
sheet. Each line: group, code, name, rate (None when the sheet gives none), unit ('' or 'per sq inch', 'per leaf').
    python tools/ratecard/read_rate_card.py "RATE CARD.xlsx" > config/rate_card.json"""
import json, re, sys, zipfile
import xml.etree.ElementTree as ET
NS = {'a': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}


def read(path):
    z = zipfile.ZipFile(path)
    ss = [''.join(t.text or '' for t in si.iter('{%s}t' % NS['a'])) for si in ET.fromstring(z.read('xl/sharedStrings.xml')).findall('a:si', NS)]
    out = {}
    for i in range(1, 40):
        p = f'xl/worksheets/sheet{i}.xml'
        if p not in z.namelist():
            continue
        cells = {}
        for c in ET.fromstring(z.read(p)).iter('{%s}c' % NS['a']):
            v, t = c.find('a:v', NS), c.get('t')
            if v is not None:
                cells[c.get('r')] = re.sub(r'\s+', ' ', ss[int(v.text)] if t == 's' else v.text).strip()
        out[i] = cells
    return out


def rate(v):
    """'220' -> (220, ''); '5.5 PER SQ. INCH' -> (5.5, 'per sq inch'); '220 / LEAF' -> (220, 'per leaf'); '-' -> None."""
    v = (v or '').strip()
    m = re.match(r'^([\d.]+)', v)
    if not m or float(m.group(1)) == 0:
        return None, ('manual' if v.upper() == 'MANUAL' else '')
    n = float(m.group(1))
    unit = 'per sq inch' if 'SQ' in v.upper() else 'per leaf' if 'LEAF' in v.upper() else ''
    if '(3MM)' in v.upper():
        unit = 'per sq inch, 3 mm'
    return (int(n) if n == int(n) else n), unit


def size(s):
    return re.sub(r'\s*[xX]\s*', 'x', s or '').strip()


TABLES = [  # sheet, group, rows, code col, name col, rate col, unit
    (1, 'Studio package', range(5, 16), 'B', 'C', 'D', ''), (1, 'Single package', range(22, 27), 'B', 'C', 'D', ''),
    (1, 'Couple package', range(33, 40), 'B', 'C', 'D', ''), (2, 'Family package', range(4, 9), 'B', 'C', 'D', ''),
    (2, 'Profile package', range(12, 13), 'B', 'C', 'D', ''), (2, 'Golden package', range(16, 19), 'A', 'B', 'D', ''),
    (2, 'Platinum package', range(22, 25), 'A', 'B', 'D', ''), (2, 'Diamond package', range(28, 31), 'A', 'B', 'D', ''),
    (2, 'Group photo', range(34, 38), 'A', 'B', 'D', ''), (3, 'Extra copies (taken at our studio)', range(5, 25), 'A', 'B', 'C', ''),
    (3, 'Stencil print', range(28, 30), 'A', 'B', 'C', ''), (6, 'Lamination, unsized', range(5, 12), 'A', 'B', 'C', 'per sq inch'),
    (6, 'Mounting charge', range(15, 18), 'A', 'B', 'C', ''), (6, 'Lamination box frame, unsized', range(22, 24), 'A', 'B', 'C', 'per sq inch'),
    (6, 'Economy frame (with print)', range(28, 38), 'A', 'B', 'C', ''), (7, 'Lamination box frame (stretching)', range(27, 37), 'A', 'B', 'C', ''),
    (7, 'Lamination box frame (ordinary)', range(27, 37), 'E', 'F', 'G', ''), (8, 'Matte coating', range(4, 21), 'A', 'B', 'C', ''),
    (8, 'Acrylic framing', range(24, 35), 'A', 'B', 'C', ''), (9, 'Light weight sticky wall mounting', range(22, 30), 'A', 'B', 'G', ''),
    (9, 'Calendar', range(33, 38), 'A', 'B', 'G', ''), (10, 'Forex board (print with board)', range(5, 13), 'A', 'B', 'C', ''),
    (10, 'Multi board (print with board)', range(18, 27), 'A', 'B', 'C', ''), (10, 'Forex board, unsized', range(32, 33), 'A', 'B', 'C', 'per sq inch'),
    (10, 'Teak wood frame', range(38, 40), 'A', 'B', 'C', ''), (12, 'Digital painting', range(3, 15), 'A', 'B', 'C', ''),
    (12, 'Scanning (outside photos)', range(20, 37), 'A', 'B', 'C', ''), (13, 'Photo gifts', range(3, 11), 'A', 'B', 'C', ''),
    (13, 'Collage', range(15, 18), 'A', 'B', 'C', ''), (13, 'Fridge magnet', range(22, 25), 'A', 'B', 'C', ''),
    (13, 'Albums', range(29, 47), 'A', 'B', 'C', ''), (14, 'ID card', range(4, 25), 'A', 'B', 'C', ''),
    (14, 'Tags', range(28, 29), 'A', 'B', 'C', ''), (14, 'Other services', range(33, 44), 'A', 'B', 'C', ''),
    (15, 'Personalised digital album', range(14, 20), 'H', 'I', 'M', ''),
]
GRADES = [  # sheet, group, rows, size col, [(label, code col, rate col)]
    (5, 'Lamination', range(6, 27), 'A', [('A grade', 'B', 'C'), ('B grade', 'D', 'E'), ('C grade', 'F', 'G'), ('D grade', 'H', 'I'), ('E grade', 'J', 'K'), ('F grade', 'L', 'M')]),
    (7, 'Acrylic wall mounting', range(8, 22), 'A', [('premium', 'B', 'C'), ('light', 'D', 'E'), ('sticking', 'F', 'G')]),
    (9, 'Light weight frame', range(5, 19), 'A', [('A grade', 'B', 'C'), ('B grade', 'D', 'E'), ('C grade', 'F', 'G')]),
    (11, 'Restoration', range(4, 16), 'I', [('normal', 'B', 'C'), ('medium', 'D', 'E'), ('high', 'F', 'G'), ('manual', 'H', None)]),
    (15, 'Travel album', range(5, 10), 'A', [('10 leaves', 'B', 'C'), ('20 leaves', 'D', 'E'), ('30 leaves', 'F', 'G'), ('40 leaves', 'H', 'I'), ('50 leaves', 'J', 'K'), ('60 leaves', 'L', 'M')]),
]


def items(path):
    sh, out = read(path), []
    for s, group, rows, cc, nc, rc, unit in TABLES:
        for r in rows:
            c = sh[s]
            code, name, raw = c.get(f'{cc}{r}', ''), c.get(f'{nc}{r}', ''), c.get(f'{rc}{r}', '')
            if not (code or name):
                continue
            n, u = rate(raw)
            out.append({'group': group, 'code': code, 'name': name.strip(), 'rate': n, 'unit': u or unit})
    for s, group, rows, scol, grades in GRADES:
        c = sh[s]
        for r in rows:
            sz = size(c.get(f'{scol}{r}', '') or c.get(f'A{r}', '').replace('RESTORATION', ''))
            for label, kc, vc in grades:
                code = c.get(f'{kc}{r}', '')
                if not code or code == '-':
                    continue
                n, u = rate(c.get(f'{vc}{r}', '')) if vc else (None, 'manual')
                if n is None and u != 'manual':
                    continue
                out.append({'group': group, 'code': code, 'name': f'{group} {sz}, {label}', 'rate': n, 'unit': u})
    c = sh[4]                                                # print rates: size, code, rate; then canvas and polaroid
    for r in range(5, 31):
        n, u = rate(c.get(f'C{r}'))
        out.append({'group': 'Print', 'code': c.get(f'B{r}', ''), 'name': f"Print {size(c.get(f'A{r}', ''))}", 'rate': n, 'unit': u})
    out.append({'group': 'Print', 'code': 'PRSI', 'name': 'Print, any size', 'rate': rate(c.get('C31'))[0], 'unit': 'per sq inch'})
    out.append({'group': 'Print', 'code': c.get('A35', 'C3'), 'name': 'Canvas print', 'rate': rate(c.get('C35'))[0], 'unit': 'per sq inch'})
    out.append({'group': 'Print', 'code': c.get('B38', 'P46'), 'name': 'Polaroid photo 4x6', 'rate': rate(c.get('C38'))[0], 'unit': ''})
    c = sh[7]                                                # acrylic wall mounting by the square inch, above the size table
    for code_cell, rate_cell, label in (('B7', 'C7', 'premium'), ('D7', 'E7', 'light'), ('F7', 'G7', 'sticking')):
        n, u = rate(c.get(rate_cell))
        out.append({'group': 'Acrylic wall mounting', 'code': c.get(code_cell, ''), 'name': f'Acrylic wall mounting, any size, {label}', 'rate': n, 'unit': u or 'per sq inch'})
    out.append({'group': 'Acrylic wall mounting', 'code': c.get('D21', 'ABMH'), 'name': 'Acrylic wall mounting above 24x36 (5 mm)', 'rate': rate(c.get('E21'))[0], 'unit': 'per sq inch'})
    c = sh[15]                                               # travel album extra leaves
    for r in range(14, 19):
        n, u = rate(c.get(f'F{r}'))
        out.append({'group': 'Travel album', 'code': c.get(f'B{r}', ''), 'name': f"Travel album {size(c.get(f'A{r}', ''))}, extra leaf", 'rate': n, 'unit': 'per leaf'})
    return out


if __name__ == '__main__':
    print(json.dumps(items(sys.argv[1]), ensure_ascii=False, indent=1))
