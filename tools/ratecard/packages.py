"""Paramount's sitting packages from their rate card (17 Dec 2026) as the app's packages, grouped for the customer
screen's Frame step. Names and prices exactly as on the card; the size is the package's main print (a package with
two sizes is marked "check sizes" so the studio can look at it).
    python tools/ratecard/packages.py config/rate_card.json > config/packages_paramount.json"""
import json, re, sys

GROUPS = ['Studio package', 'Single package', 'Couple package', 'Family package', 'Profile package', 'Golden package',
          'Platinum package', 'Diamond package', 'Group photo']
EXTRA = {'6x4': 70, '5x7': 80, '6x8': 90, '6x9': 90, '6x12': 160, '8x10': 170, '8x12': 170, '10x12': 260, '12x15': 420, '12x18': 420}
SIZE = {(4, 6): '6x4', (5, 7): '5x7', (6, 8): '6x8', (6, 9): '6x9', (6, 12): '6x12', (6, 18): '6x18', (8, 10): '8x10', (8, 12): '8x12',
        (10, 12): '10x12', (12, 15): '12x15', (12, 18): '12x18', (15, 20): '15x20', (20, 30): '20x30', (24, 36): '24x36', (30, 40): '30x40'}


def nice(s):
    s = re.sub(r'\s+', ' ', s).strip().lower()
    s = re.sub(r'\bpp\b', 'passport photos', s)
    s = s.replace('sepcial', 'special')
    s = re.sub(r'(\d+)\s*x\s*(\d+)', r'\1x\2', s)
    s = re.sub(r'\s+-\s*', ', ', s).replace(' 1 no', ' 1 photo')
    return s[:1].upper() + s[1:]


def pkg(it):
    name, code, group = it['name'], it['code'], it['group']
    sizes = [SIZE.get(tuple(sorted((int(a), int(b))))) for a, b in re.findall(r'(\d+)\s*[xX]\s*(\d+)', name)]
    sizes = [s for s in sizes if s]
    copies = re.search(r'[xX]\s*\d+\s*-\s*(\d+)\s*(?:PRINT|COPIES)', name) or re.search(r'-\s*(\d+)\s*(?:OR|PRINT|COPIES)', name) or re.search(r'\(8 X 12 -(\d+)\)', name)
    p = {'id': re.sub(r'[^a-z0-9]+', '-', f"{group.split()[0]}-{code}".lower()).strip('-'), 'code': code, 'group': group.replace(' package', '').title(),
         'name': nice(name), 'price': it['rate'], 'photos': 1, 'digital': True, 'extra_price': 0}
    up = name.upper()
    if group == 'Studio package':
        if 'SOFT COPY' in up:
            p.update(kind='digital')
        else:
            p.update(kind='passport', spec='25x35' if 'STAMP' in up and 'PP' not in up else '35x45', sheet_size='6x4', sheets=1, white_background=False,
                     extra_price=100 if '4' in code else 190)
    elif 'WITHOUT PRINT' in up:
        p.update(kind='digital', photos=1)
        if '3 &' in up:                               # the card's price is for each photo, from 3 photos
            p.update(extra_price=it['rate'], note=f"{it['rate']} for each photo, 3 or more")
    else:
        main = (sizes[0] if ' OR ' in up or '/' in up else sizes[-1]) if sizes else '8x12'
        p.update(kind='print', print_size=main, copies=int(copies.group(1)) if copies else 1, extra_price=EXTRA.get(main, 0))
        if len(set(sizes)) > 1 and ' OR ' not in up:
            p['note'] = f"{nice(name)} (check sizes)"
    return p


if __name__ == '__main__':
    items = json.load(open(sys.argv[1], encoding='utf-8'))
    out = [pkg(it) for g in GROUPS for it in items if it['group'] == g]
    seen = set()
    for p in out:                                     # golden, platinum and diamond reuse the codes GPC GPD GPE
        while p['id'] in seen:
            p['id'] += '-2'
        seen.add(p['id'])
    print(json.dumps(out, ensure_ascii=False, indent=1))
