"""The studio's own look, learned from their before/after pairs (config/look.json and config/look-person.json):
- the person's colour and tone through a table learned from their edits: all skin moves together (face, ears, neck,
  scalp, hands), its shadows lifted most and bright skin hardly, clothes and hair a little, colours kept natural; the
  background is left as it is;
- a little clarity (local contrast), about +8 percent detail;
- face retouch: real skin work on single portraits, light on groups, very light on passports;
- backdrop clean-up first (editor/backdrop.py): where the backdrop stops short (black studio at an edge, a black
  flag, the end of the floor) and where gear shows (stands, a ceiling light, hooks, cables), the backdrop is carried on;
  then Claude looks the photo over for what is left and checks every repair (editor/eyes.py);
- the studio logo at the bottom right of prints and digital copies.
"""
import json
import os

import cv2
import numpy as np
from PIL import Image

from . import backdrop, eyes, gemini, photo, retouch

HERE = os.path.dirname(os.path.abspath(__file__))
LOOK = json.load(open(os.path.join(HERE, '..', 'config', 'look.json'), encoding='utf-8'))
LEARNED = {}           # what the feedback learner (editor/learn.py) changed: its own table, strength per kind


def load_table():
    """The person colour table: the studio's own learned one (data/learning) when there is one, else the one that
    came with the editor; and the strength per kind learned from staff choices."""
    global TABLE, TN, LEARNED
    data = os.environ.get('REDPHOTO_ENGINE_DATA')
    learned = os.path.join(data, 'learning', 'look-person.json') if data else ''
    path = learned if learned and os.path.exists(learned) else os.path.join(HERE, '..', 'config', 'look-person.json')
    t = json.load(open(path, encoding='utf-8'))
    TABLE, TN = np.asarray(t['table'], np.float32).reshape(-1, 3), int(t['size'])
    sp = os.path.join(data, 'learning', 'strength.json') if data else ''
    LEARNED = {'table': 'learned' if path == learned else 'built in',
               'strength': json.load(open(sp, encoding='utf-8')) if sp and os.path.exists(sp) else {}}


load_table()
STRENGTH = {'auto': 1.0, 'less': 0.5, 'more': 1.5, 'original': 0.0}


def _table(c):
    """The learned table on colours c (M, 3) in 0 to 1, trilinear between its points."""
    g = np.clip(c, 0, 1) * (TN - 1)
    i0 = np.minimum(g.astype(np.int32), TN - 2)
    f = g - i0
    out = np.zeros_like(c, dtype=np.float32)
    for dx in (0, 1):
        for dy in (0, 1):
            for dz in (0, 1):
                idx = (i0[:, 0] + dx) * TN * TN + (i0[:, 1] + dy) * TN + (i0[:, 2] + dz)
                w = (f[:, 0] if dx else 1 - f[:, 0]) * (f[:, 1] if dy else 1 - f[:, 1]) * (f[:, 2] if dz else 1 - f[:, 2])
                out += TABLE[idx] * w[:, None]
    return out


def tone(rgb, strength, person, face_list=None):
    """The studio's colour and tone on the person (person: 0 to 1 mask at full size); the background stays as it is.
    The change is worked out at 1600 px and smoothed a little inside the person, so a hair strand, a mole or the
    skin's grain keeps its own contrast. rgb: uint8 array. Returns (array, info)."""
    if strength <= 0.01 or person is None or person.max() < 0.05:
        return rgb, {}
    H, W = rgb.shape[:2]
    scale = max(1.0, max(H, W) / 1600.0)
    sw, sh = max(1, int(round(W / scale))), max(1, int(round(H / scale)))
    sm = cv2.resize(rgb, (sw, sh), interpolation=cv2.INTER_AREA) if scale > 1 else rgb
    pm = cv2.resize(person.astype(np.float32), (sw, sh), interpolation=cv2.INTER_AREA) if scale > 1 else person.astype(np.float32)
    pm = cv2.GaussianBlur(pm, (0, 0), 1.0)
    f = sm.reshape(-1, 3).astype(np.float32) / 255.0
    delta = (_table(f) - f).reshape(sh, sw, 3)
    sig = max(1.0, max(sh, sw) * LOOK['tone']['smooth'])
    delta = cv2.GaussianBlur(delta * pm[..., None], (0, 0), sig) / np.maximum(cv2.GaussianBlur(pm, (0, 0), sig), 1e-3)[..., None]
    d = delta * (pm * strength)[..., None]
    info = {}
    if face_list:
        fc = face_list[0]
        y0, y1 = int((fc['y'] + fc['h'] * .45) * sh), int((fc['y'] + fc['h'] * .75) * sh)
        x0, x1 = int((fc['x'] + fc['w'] * .25) * sw), int((fc['x'] + fc['w'] * .75) * sw)
        if y1 > y0 and x1 > x0:
            a0 = sm[y0:y1, x0:x1].astype(np.float32) / 255.0
            a1 = np.clip(a0 + d[y0:y1, x0:x1], 0, 1)
            L0, L1 = (float(np.median(cv2.cvtColor(x, cv2.COLOR_RGB2LAB)[..., 0])) for x in (a0, a1))
            info['lift'] = round(L1 - L0, 1)
    if scale > 1:
        d = cv2.resize(d, (W, H), interpolation=cv2.INTER_LINEAR)
    return np.clip(rgb.astype(np.float32) + d * 255.0 + 0.5, 0, 255).astype(np.uint8), info


def kind_of(im, face_list, package_kind):
    """portrait (one main face, big enough), group, or passport."""
    if package_kind == 'passport':
        return 'passport'
    if not face_list:
        return 'group'
    main = face_list[0]
    others = [f for f in face_list[1:] if f['w'] * f['h'] > main['w'] * main['h'] * 0.35]
    return 'portrait' if not others and main['h'] >= LOOK['portrait_min_face'] else 'group'


def clarity(rgb, strength=1.0):
    c = LOOK['clarity']
    amount = c['amount'] * strength
    if amount <= 0.005:
        return rgb
    sigma = c['sigma_at_1600'] * max(rgb.shape[:2]) / 1600.0
    f = rgb.astype(np.float32)
    return np.clip(f + (f - cv2.GaussianBlur(f, (0, 0), sigma)) * amount, 0, 255).astype(np.uint8)


def edit(im, face_list, package_kind, mode='auto', holes=None):
    """The whole look on one photo. holes: where the picture has nothing (the corners a turn left), painted like any
    gap in the backdrop. Returns (picture, info)."""
    s = STRENGTH.get(mode, 1.0)
    kind = kind_of(im, face_list, package_kind)
    info = {'kind': kind, 'mode': mode}
    if s <= 0:
        return im, info
    a = np.asarray(im.convert('RGB'))
    person, how = photo.person_mask(im)
    person = photo.people_only(person, face_list)
    in_room = False
    if kind != 'passport':
        in_room, edges = backdrop.room(a, person)
    if in_room:                                                    # a real room: kept exactly as shot behind them
        info['backdrop'] = {'room': True, 'edges': edges}
        if holes is not None and (holes & (person < 0.5)).any():
            a = backdrop.fill(a, holes & (person < 0.5), person)
    elif kind != 'passport' and gemini.bg_on():                    # Gemini changes the background, nothing else
        gperson = person
        if gemini.pink():                                          # everything else goes pink, so the cut-out must
            bp, how2 = photo.people_mask(im)                       # hold every dress and sari: BiRefNet
            if how2 == 'birefnet':
                gperson = photo.people_only(bp, face_list)
                info['cutout'] = how2
        try:
            a2, gi = gemini.background(a, gperson, face_list)
        except gemini.GeminiError as e:
            a2, gi = None, str(e)
        kept = a2 is None and gi == gemini.CLEAN                   # the keep way found nothing to send: the cloth
        if a2 is not None or kept:                                 # stays as shot, stool and all (599)
            if kept:
                person = gperson
                info['backdrop'] = {'kept': True}
                info['gemini_bg'] = {'skipped': gi}
            else:
                a, person = a2, gperson
                info['backdrop'] = {'gemini': True}
                info['gemini_bg'] = gi
            if kept or gi.get('keep'):                             # the keep way: the studio's own cloth is still
                if eyes.ready():                                   # there, so what is left on it (a stand's foot
                    a, info['eyes'] = eyes.look(a, person)         # on the floor, specks) is found and cleaned
                    ov = getattr(eyes.look, 'override', None)      # like any backdrop, and its crunch turned down
                    if ov is not None and ov.shape == person.shape:
                        person = np.where(ov, 0.0, person)
                elif eyes.CFG.get('specks', True):
                    a, info['eyes'] = eyes.heal(a, person)
                a, info['backdrop']['softened'] = eyes.soften_cloth(a, person)
            dx = backdrop.centre_shift(person, face_list) if LOOK.get('centre', True) else 0
            moved = backdrop.shift(a, person, dx) if dx else None
            if moved is not None:                                  # centred like their editors, on Gemini's backdrop
                H, W = a.shape[:2]
                a, person, _ = moved
                face_list = crop_faces(face_list, (-dx, 0, W - dx, H), W, H)
                info['centred'] = int(dx)
        else:
            info['gemini_bg'] = {'skipped': gi}
    if kind != 'passport' and not in_room and not any((info.get('backdrop') or {}).get(k) for k in ('gemini', 'kept')):
        box = backdrop.reframe(a, person, face_list) if LOOK.get('reframe', True) else None
        if box:                                                    # the studio's crop first, like their editors
            x0, y0, x1, y1 = box
            H, W = a.shape[:2]
            a, person = a[y0:y1, x0:x1].copy(), person[y0:y1, x0:x1]
            face_list = crop_faces(face_list, box, W, H)
            info['reframe'] = [int(v) for v in box]
            if holes is not None:
                holes = holes[y0:y1, x0:x1]
        a, info['backdrop'] = backdrop.clean(a, person)
        a, info['backdrop']['softened'] = eyes.soften_cloth(a, person)   # the cloth's crunch down to theirs
        if holes is not None and (holes & (person < 0.5)).any():   # the corners a turn left, painted like any gap
            a = backdrop.fill(a, holes & (person < 0.5), person)
            info['turned'] = True
        dx = backdrop.centre_shift(person, face_list) if LOOK.get('centre', True) else 0
        moved = backdrop.shift(a, person, dx) if dx else None
        if moved is not None:                                      # centred the studio's way: the frame moves over,
            H, W = a.shape[:2]                                     # the strip past the camera's edge is painted
            a, person, _ = moved
            face_list = crop_faces(face_list, (-dx, 0, W - dx, H), W, H)
            info['centred'] = int(dx)
        if eyes.ready():                                           # Claude looks it over for what is left
            a, info['eyes'] = eyes.look(a, person)
            ov = getattr(eyes.look, 'override', None)
            if ov is not None and ov.shape == person.shape:        # a repainted prop's edge is not the person's:
                person = np.where(ov, 0.0, person)                 # the person's colour and light stay off it
        elif eyes.CFG.get('specks', True):                         # no Claude here: the small specks are still healed
            a, info['eyes'] = eyes.heal(a, person)
    a, li = tone(a, s * LOOK['tone'][kind] * float(LEARNED['strength'].get(kind, 1.0)), person, face_list)
    info.update(li)
    amounts = {k: v * s for k, v in LOOK['retouch'][kind].items()}
    a, spots = retouch.apply_faces(a, face_list, amounts)
    info['spots'] = spots
    a = clarity(a, s if kind != 'passport' else s * 0.6)
    fg = LOOK['fair_glow'][kind]
    a = fair_glow(a, face_list, fg['fair'] * s, fg['glow'] * s)
    if kind != 'passport':                                         # top and bottom of the people, for the print's cut
        rows = np.nonzero((person > 0.5).sum(1) >= 0.01 * person.shape[1])[0]
        if len(rows):
            info['people'] = [round(rows[0] / person.shape[0], 4), round((rows[-1] + 1) / person.shape[0], 4)]
    info['faces'] = face_list                                      # in the edited picture's own frame
    return Image.fromarray(a), info


def crop_faces(face_list, box, W, H):
    """The faces (0 to 1 of the picture) in the frame of a crop of it (box in pixels of a W x H picture)."""
    x0, y0, x1, y1 = box
    cw, ch = float(x1 - x0), float(y1 - y0)
    px = lambda v: (v * W - x0) / cw
    py = lambda v: (v * H - y0) / ch
    out = []
    for f in face_list:
        g = dict(f, x=px(f['x']), y=py(f['y']), w=f['w'] * W / cw, h=f['h'] * H / ch)
        if f.get('eyes'):
            g['eyes'] = [[px(e[0]), py(e[1])] for e in f['eyes']]
        if f.get('pts'):
            g['pts'] = {'nose': [px(f['pts']['nose'][0]), py(f['pts']['nose'][1])],
                        'mouth': [[px(m[0]), py(m[1])] for m in f['pts']['mouth']]}
        out.append(g)
    return out


def fair_glow(rgb, face_list, fair, glow):
    """A fairer, glowing skin on top of the studio look (asked for by Red Dot, 30 Nov 2026; off since the learned look,
    which already matches the studio, see look.json fair_glow):
    fair: the skin a little lighter and a touch less yellow, its own shadows lifted a little;
    glow: the bright parts of the skin (forehead, cheekbones, nose) bloom softly, and the skin goes a little softer.
    Only the skin moves: the mask follows each face's own skin colour, so hair, eyes, lips and clothes stay. The lift
    follows the skin's smooth light, so a hair strand, a mole or a brow keeps its own contrast; above the forehead it
    all fades out (retouch.GUARD), so a bald head keeps its own skin and thin hair."""
    if not face_list or (fair <= 0.01 and glow <= 0.01):
        return rgb
    cfg = LOOK['fair_glow']
    H, W = rgb.shape[:2]
    scale = max(1, int(round(max(H, W) / 1600)))
    sm = cv2.resize(rgb, (W // scale, H // scale), interpolation=cv2.INTER_AREA) if scale > 1 else rgb
    mask = retouch.skin_light_mask(sm, face_list, guard=True)
    if scale > 1:
        mask = cv2.resize(mask, (W, H), interpolation=cv2.INTER_LINEAR)
    lab = cv2.cvtColor(rgb.astype(np.float32) / 255.0, cv2.COLOR_RGB2LAB)
    L, A, B = lab[..., 0], lab[..., 1], lab[..., 2]
    sel = mask > 0.6
    if sel.sum() < 50:
        return rgb
    mL, mA, mB = float(np.median(L[sel])), float(np.median(A[sel])), float(np.median(B[sel]))
    tone = np.exp(-(((A - mA) / 12.0) ** 2 + ((B - mB) / 14.0) ** 2)) * np.clip((L - 0.35 * mL) / max(1.0, 0.2 * mL), 0, 1)
    face_px = float(np.median([f['h'] * H for f in face_list[:16]]))
    m = cv2.GaussianBlur(mask * tone, (0, 0), max(1.0, face_px * 0.01))
    Ls = cv2.GaussianBlur(L, (0, 0), max(1.0, face_px * 0.02))     # the skin's smooth light, without strands or pores
    if fair > 0.01:
        big = cv2.GaussianBlur(L, (0, 0), max(2.0, face_px * 0.12))
        ts = np.clip(Ls / 100.0, 0, 1)
        lift = cfg['fair_L'] * (1 - ts ** 2) + cfg['fair_shadow'] * np.clip(big - Ls, 0, None)
        L = L + fair * lift * m
        B = B - fair * cfg['fair_b'] * m
        Ls = Ls + fair * lift * m
    if glow > 0.01:
        hi = np.clip(Ls - (mL + 2.0), 0, None) * tone                # the skin's own bright parts, not grey hair or a frame
        bloom = cv2.GaussianBlur(hi, (0, 0), max(2.0, face_px * 0.06))
        m_soft = cv2.GaussianBlur(m, (0, 0), max(1.5, face_px * 0.03))
        d = cv2.GaussianBlur(L, (0, 0), max(1.0, face_px * 0.012)) - L
        d = d / (1.0 + (d / 3.0) ** 2)                               # only the fine unevenness: lines, strands, moles stay
        L = L + glow * cfg['bloom'] * bloom * m_soft + glow * cfg['soften'] * d * m
    lab[..., 0] = np.clip(L, 0, 100)
    lab[..., 2] = B
    out = cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)
    return np.clip(out * 255 + 0.5, 0, 255).astype(np.uint8)


def add_logo(im, logo_path):
    """The studio logo at the bottom right, sized and placed the way their editors do it."""
    if not logo_path or not os.path.exists(logo_path):
        return im
    lg = LOOK['logo']
    logo = Image.open(logo_path).convert('RGBA')
    W, H = im.size
    short = min(W, H)
    w = max(40, int(round(short * lg['width'])))
    h = max(1, int(round(logo.height * w / logo.width)))
    logo = logo.resize((w, h), Image.LANCZOS)
    x = int(round(W - short * lg['right'] - w))
    y = int(round(H - short * lg['bottom'] - h))
    out = im.convert('RGBA')
    out.alpha_composite(logo, (max(0, x), max(0, y)))
    return out.convert('RGB')
