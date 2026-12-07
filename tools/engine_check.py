"""Checks on the look with one real face photo (selftest.py runs it): a thin hair strand and a small mole drawn on the
cheek keep their contrast through the portrait look, the skin work fades out above the forehead (so a bald head keeps
its own skin and thin hair), and the face still comes out lighter. Prints one JSON line.
python tools/engine_check.py <face photo>
python tools/engine_check.py --folds        a made up cloth: a hanging fold is taken out, clean cloth stays as shot
python tools/engine_check.py --room         a made up corridor is a real room (kept as shot); a studio cloth with
                                          straight black sides is not
python tools/engine_check.py --eyes         Claude's eyes with a stand-in for Claude: marks found a little off are
                                          cleared, a repair called wrong is undone, people and the floor line kept
python tools/engine_check.py --gemini       Gemini's fill with stand-ins for Claude and Gemini"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from engine import backdrop, eyes, gemini, look, photo, retouch  # noqa: E402

eyes.CFG['on'] = False                       # these checks never call Claude (--eyes uses a stand-in)
gemini.CFG['on'] = False                     # nor Gemini (--gemini uses a stand-in)


def L_of(a):
    return cv2.cvtColor(a.astype(np.float32) / 255.0, cv2.COLOR_RGB2LAB)[..., 0]


def contrast(Lmap, mark, ring):
    return float(Lmap[ring].mean() - Lmap[mark].mean())


def fold_check():
    """A made up painted cloth, dim at the left edge, with clouds and grain; one copy has a dark fold hanging from the
    top and running out of the frame's left edge. The fold must go, and everything away from it must stay as it was."""
    rng = np.random.default_rng(5)
    Hh, Ww = 1500, 1000
    yy, xx = np.mgrid[0:Hh, 0:Ww].astype(np.float32)
    light = 30 + 110 * (xx / Ww) ** 0.8
    clouds = cv2.GaussianBlur(rng.normal(0, 1, (Hh, Ww)).astype(np.float32), (0, 0), 60)
    light = light * (1 + 0.05 * clouds / clouds.std())
    centre = 0.16 * Ww - 0.2 * yy
    shape = np.exp(-(xx - centre) ** 2 / (2 * (0.022 * Hh) ** 2)) * np.clip((0.5 * Hh - yy) / (0.08 * Hh), 0, 1)
    grain = rng.normal(0, 1.5, (Hh, Ww, 3)).astype(np.float32)
    cloth = lambda v: np.clip(v[..., None] * np.float32([0.92, 0.96, 1.12]) + grain, 0, 255).astype(np.uint8)
    plain, folded = cloth(light), cloth(light * (1 - 0.5 * shape))
    nobody = np.zeros((Hh, Ww), np.float32)
    out = backdrop.folds(folded, nobody)
    taken = sum(1 for f in backdrop.folds.found if f['taken'])
    soft = lambda a: cv2.GaussianBlur(L_of(a), (0, 0), 8)
    core = shape > 0.5
    before, after = float((soft(plain) - soft(folded))[core].mean()), float((soft(plain) - soft(out))[core].mean())
    away = np.abs(xx - centre) > 0.12 * Hh
    same = backdrop.folds(plain, nobody)
    return {'folds': taken, 'gone': round(1 - after / before, 3), 'depth': round(before, 2),
            'awaySame': bool((out[away] == folded[away]).all()), 'cleanSame': bool((same == plain).all())}


def room_check():
    """A made up school corridor (white wall, grey pillars at both sides, black skirting, grey floor, someone in the
    middle) must count as a real room and come through the whole edit uncropped with nothing painted; a studio
    cloth whose black studio sides end in dead straight edges must not."""
    rng = np.random.default_rng(9)
    Hh, Ww = 1500, 1000
    yy, xx = np.mgrid[0:Hh, 0:Ww].astype(np.float32)
    g = lambda: rng.normal(0, 2.0, (Hh, Ww, 3)).astype(np.float32)
    a = np.full((Hh, Ww, 3), 214, np.float32)
    a[yy > 0.78 * Hh] = 112
    a[(yy > 0.72 * Hh) & (yy <= 0.78 * Hh)] = 22
    pil = (xx < 0.18 * Ww) | (xx > 0.82 * Ww)
    a[pil] = 92
    a[pil & ((xx < 0.12 * Ww) | (xx > 0.88 * Ww))] = 78
    person = (((xx - 0.5 * Ww) / (0.14 * Ww)) ** 2 + ((yy - 0.5 * Hh) / (0.33 * Hh)) ** 2 < 1).astype(np.float32)
    a[person > 0] = (70, 60, 55)
    corridor = np.clip(a + g(), 0, 255).astype(np.uint8)
    is_room, n = backdrop.room(corridor, person)
    out, info = look.edit(Image.fromarray(corridor), [], 'print')
    kept = (info.get('backdrop') or {}).get('room') is True and out.size == (Ww, Hh) and not info.get('reframe')
    light = 30 + 110 * (xx / Ww) ** 0.8
    cl = cv2.GaussianBlur(rng.normal(0, 1, (Hh, Ww)).astype(np.float32), (0, 0), 60)
    c = (light * (1 + 0.05 * cl / cl.std()))[..., None] * np.float32([0.92, 0.96, 1.12])
    c[(xx < 0.1 * Ww) | (xx > 0.9 * Ww)] = 4
    studio = np.clip(c + g() * 0.6, 0, 255).astype(np.uint8)
    s_room, s_n = backdrop.room(studio, np.zeros((Hh, Ww), np.float32))
    return {'room': bool(is_room), 'edges': n, 'keptAsShot': bool(kept), 'studioRoom': bool(s_room), 'studioEdges': s_n}


def eyes_check():
    """Claude's eyes with a stand-in for Claude (no cost, no internet): a made up studio floor (smooth cloth above a
    grainy carpet, the line where they meet) with a dark stick lying on the carpet up against a person, a pink petal,
    and a white speck on the cloth. The stand-in marks them with boxes a little off, as Claude's are, and one box on
    the person; it passes the stick and the petal, and calls the speck's repair wrong twice, so Opus is asked and says
    undo. The stick and the petal must be gone, the speck as shot, the person and everything away from the boxes as
    shot, and the line where cloth meets carpet unbroken."""
    rng = np.random.default_rng(21)
    Hh, Ww = 1500, 1000
    yy, xx = np.mgrid[0:Hh, 0:Ww].astype(np.float32)
    line = int(Hh * 0.62)
    cloth = 58 + 10 * cv2.GaussianBlur(rng.normal(0, 1, (Hh, Ww)).astype(np.float32), (0, 0), 40) * 8
    carpet = 92 + rng.normal(0, 9, (Hh, Ww)).astype(np.float32)
    carpet = cv2.GaussianBlur(carpet, (0, 0), 1.2) + 4 * cv2.GaussianBlur(rng.normal(0, 1, (Hh, Ww)).astype(np.float32), (0, 0), 6) * 6
    L = np.where(yy < line, cloth, carpet)
    L[line - 2:line + 2] -= 25                                # the dark line where the cloth meets the carpet
    clean = np.clip(L[..., None] * np.float32([0.9, 0.95, 1.15]), 0, 255)
    person = ((((xx - 600) / 110) ** 2 + ((yy - 900) / 420) ** 2) < 1).astype(np.float32)
    clean[person > 0] = (205, 95, 40)
    marked = clean.copy()
    stick = np.zeros((Hh, Ww), np.uint8)
    cv2.line(stick, (330, 1180), (505, 1120), 1, 9)          # its far end runs right up to the person
    marked[stick > 0] = (28, 26, 30)
    petal = np.zeros((Hh, Ww), np.uint8)
    cv2.ellipse(petal, (300, 1300), (11, 5), 15, 0, 360, 1, -1)
    marked[petal > 0] = (200, 30, 90)
    speck = np.zeros((Hh, Ww), np.uint8)
    cv2.circle(speck, (250, 700), 5, 1, -1)
    marked[speck > 0] = (235, 235, 235)
    cv2.circle(marked, (420, line - 16), 4, (235, 235, 235), -1)   # a speck just above the line, boxed on the line
    clean, marked = clean.astype(np.uint8), np.clip(marked, 0, 255).astype(np.uint8)
    steps = []

    def stand_in(step, images, text):
        steps.append(step)
        if step == 'find' and steps.count('find') > 1:         # the second look finds nothing more
            return {'items': []}
        if step == 'find':                                    # image 1 is the whole photo at full size here
            return {'items': [
                {'what': 'stand leg', 'image': 1, 'kind': 'object', 'surface': 'carpet', 'box': [345, 1110, 495, 1175]},
                {'what': 'pink petal', 'image': 1, 'kind': 'object', 'surface': 'carpet', 'box': [292, 1296, 316, 1312]},
                {'what': 'white speck', 'image': 1, 'kind': 'object', 'surface': 'cloth', 'box': [243, 703, 259, 716]},
                {'what': 'not a mark', 'image': 1, 'kind': 'object', 'surface': 'other', 'box': [560, 800, 640, 900]},
                {'what': 'speck by the line', 'image': 1, 'kind': 'object', 'surface': 'cloth', 'box': [413, line - 6, 428, line + 8]}]}
        rows = [int(x.split(':')[0].split()[-1]) for x in text.splitlines() if x.startswith('Row ')]
        names = [x.split(': ', 1)[1] for x in text.splitlines() if x.startswith('Row ')]
        if step == 'guide':
            return {'rows': [{'row': r, 'decision': 'undo', 'note': ''} for r in rows]}
        return {'rows': [{'row': r, 'verdict': 'worse' if n == 'white speck' else 'done', 'note': ''} for r, n in zip(rows, names)]}

    eyes.CFG['on'], eyes.CFG['specks'] = True, False          # spot healing is checked on its own below
    os.environ['REDPHOTO_TEST'] = '1'                       # the self test's own server never asks Claude
    off_in_tests = not eyes.ready()
    del os.environ['REDPHOTO_TEST']
    eyes.ASK = stand_in
    try:
        out, info = eyes.look(marked, person)
    finally:
        eyes.ASK = None
    Lo, Lc, Lm = L_of(out), L_of(clean), L_of(marked)
    gone = lambda m: round(float(np.abs(Lo - Lc)[m > 0].mean()), 2)
    boxes = np.zeros((Hh, Ww), bool)
    for b in ([280, 1060, 560, 1230], [260, 1270, 340, 1330], [215, 670, 290, 750], [540, 780, 660, 920], [380, line - 40, 460, line + 40]):
        boxes[b[1] - 60:b[3] + 60, b[0] - 60:b[2] + 60] = True
    dip = float(np.abs(Lo[line - 2:line + 2, 380:460].mean(0) - Lc[line - 2:line + 2, 380:460].mean(0)).max())   # the line unbroken
    return {'steps': steps, 'fixed': info.get('fixed'), 'undone': info.get('undone'), 'offInTests': off_in_tests,
            'stick': gone(stick), 'stickBefore': gone_b(Lm, Lc, stick), 'petal': gone(petal),
            'speckSame': bool(np.abs(out.astype(int) - marked.astype(int))[speck > 0].max() <= 2),
            'personSame': bool((out[person > 0] == marked[person > 0]).all()),
            'awaySame': bool((out[~boxes] == marked[~boxes]).all()),
            'line': round(dip, 2), **speck_check(), **cloth_check(), **prop_check()}


def prop_check():
    """A black box with chipped light edges, the person's cut-out taking in its left edge (as it does when someone
    sits on it): the repaint makes the box clean out to its outline, the blue dress and the carpet stay as shot."""
    rng = np.random.default_rng(55)
    Hh, Ww = 1500, 1000
    yy, xx = np.mgrid[0:Hh, 0:Ww].astype(np.float32)
    a = np.clip(cv2.GaussianBlur(70 + rng.normal(0, 9, (Hh, Ww)).astype(np.float32), (0, 0), 1.2)[..., None] * np.float32([0.9, 0.95, 1.15]), 0, 255)
    box = (xx >= 300) & (xx < 700) & (yy >= 900) & (yy < 1300)
    a[box] = (10, 9, 12)
    chips = ((xx >= 300) & (xx < 306) & (yy >= 900) & (yy < 1300)) | ((xx >= 300) & (xx < 360) & (yy >= 900) & (yy < 906))
    a[chips] = (200, 180, 150)
    dress = ((((xx - 650) / 200) ** 2 + ((yy - 820) / 140) ** 2) < 1) & ~box
    a[dress] = (120, 160, 230)
    a = a.astype(np.uint8)
    person = (dress | chips).astype(np.float32)                 # the cut-out took the box's chipped edge in
    S = 1500
    people, core = backdrop._grow(person > 0.2, S * 0.003), person > 0.5
    eyes.repair.override = None
    f, m = eyes.repair(a.astype(np.float32), people, {'kind': 'repaint', 'box': [380, 980, 620, 1220]}, S, 1.0, core)
    ov = eyes.repair.override if eyes.repair.override is not None else np.zeros((Hh, Ww), bool)
    out = np.where((core & ~ov)[..., None], a, np.clip(f + 0.5, 0, 255).astype(np.uint8))
    far = ~backdrop._grow(box, 25)
    inner = chips & (xx >= 302) & (yy >= 902)                # the chips, not the 2 px soft edge into the carpet
    return {'propChips': round(float(L_of(out)[inner].mean()), 1), 'propChipsBefore': round(float(L_of(a)[inner].mean()), 1),
            'propDressSame': bool((out[dress] == a[dress]).all()), 'propCarpetSame': bool((out[far & ~dress] == a[far & ~dress]).all())}


def cloth_check():
    """Plain cloth's 1 to 3 px crunch is turned down; its finest grain and its clouds stay, and so does the person."""
    rng = np.random.default_rng(41)
    Hh, Ww = 1500, 1000
    yy, xx = np.mgrid[0:Hh, 0:Ww].astype(np.float32)
    clouds = cv2.GaussianBlur(rng.normal(0, 1, (Hh, Ww)).astype(np.float32), (0, 0), 25)
    crunch = cv2.GaussianBlur(rng.normal(0, 1, (Hh, Ww)).astype(np.float32), (0, 0), 1.6)
    person = ((((xx - 500) / 120) ** 2 + ((yy - 800) / 400) ** 2) < 1).astype(np.float32)
    v = 60 + 8 * clouds / clouds.std() + 3.0 * crunch / crunch.std()
    a = np.clip(v[..., None] * np.float32([0.95, 0.97, 1.1]), 0, 255)
    a[person > 0] = (205, 95, 40)
    a = a.astype(np.uint8)
    b, _share = eyes.soften_cloth(a, person)
    far = ~backdrop._grow(person > 0, 60)
    mid = lambda x: float((cv2.GaussianBlur(L_of(x), (0, 0), 1.0) - cv2.GaussianBlur(L_of(x), (0, 0), 3.0))[far].std())
    big = lambda x: float((cv2.GaussianBlur(L_of(x), (0, 0), 10) - cv2.GaussianBlur(L_of(x), (0, 0), 60))[far].std())
    return {'clothCrunch': round(mid(b) / mid(a), 2), 'clothClouds': round(big(b) / big(a), 3),
            'clothPersonSame': bool((b[person > 0] == a[person > 0]).all())}


def speck_check():
    """Spot healing with no Claude: a grainy carpet with eight small specks (dark dirt, white flecks) and a long dark
    stick lying near them; the specks are cloned over from the carpet beside them, the stick is left whole for the
    Claude step, the person and the carpet away from the specks stay as shot."""
    rng = np.random.default_rng(33)
    Hh, Ww = 1500, 1000
    yy, xx = np.mgrid[0:Hh, 0:Ww].astype(np.float32)
    carpet = cv2.GaussianBlur(92 + rng.normal(0, 9, (Hh, Ww)).astype(np.float32), (0, 0), 1.2)
    clean = np.clip(carpet[..., None] * np.float32([0.9, 0.95, 1.15]), 0, 255)
    person = ((((xx - 700) / 110) ** 2 + ((yy - 700) / 420) ** 2) < 1).astype(np.float32)
    clean[person > 0] = (205, 95, 40)
    clean = clean.astype(np.uint8)
    marked = clean.copy()
    specks = np.zeros((Hh, Ww), np.uint8)
    for i, (x, y) in enumerate([(150, 300), (300, 520), (420, 900), (180, 1200), (350, 1350), (520, 1250), (100, 760), (480, 420)]):
        cv2.circle(specks, (x, y), 5 + i % 3, 1, -1)
        cv2.circle(marked, (x, y), 5 + i % 3, (25, 22, 25) if i % 2 else (235, 235, 230), -1)
    stick = np.zeros((Hh, Ww), np.uint8)
    cv2.line(stick, (120, 1000), (420, 1080), 1, 8)
    marked[stick > 0] = (28, 26, 30)
    people = backdrop._grow(person > 0.2, 1500 * 0.003)
    f, n = eyes.despeckle(marked.astype(np.float32), people, 1500)
    out = np.clip(f + 0.5, 0, 255).astype(np.uint8)
    Lo, Lc, Lm = L_of(out), L_of(clean), L_of(marked)
    near = backdrop._grow(specks > 0, 12) | backdrop._grow(stick > 0, 12)

    def signed_out(step, images, text):                       # Claude Code here but not signed in
        raise eyes.EyesError('Not logged in. Please run /login')
    on, sp_ = eyes.CFG['on'], eyes.CFG['specks']
    eyes.CFG['on'], eyes.CFG['specks'], eyes.ASK = True, True, signed_out
    try:
        so, sinfo = eyes.look(marked, person)
    finally:
        eyes.CFG['on'], eyes.CFG['specks'], eyes.ASK = on, sp_, None
    so_left = float(np.abs(L_of(so) - Lc)[specks > 0].mean())
    return {'signedOutHealed': bool(sinfo.get('specks') == n and 'skipped' in sinfo and so_left <= 4),
            'specksHealed': n, 'speckLeft': round(float(np.abs(Lo - Lc)[specks > 0].mean()), 2),
            'speckBefore': round(float(np.abs(Lm - Lc)[specks > 0].mean()), 2),
            'stickKept': bool(np.abs(Lo - Lm)[stick > 0].max() < 1),
            'carpetSame': bool((out[~near] == marked[~near]).all())}


def centre_check():
    """Centring the studio's way: someone standing left of centre comes out centred in a frame of the same size, the
    strip painted past the camera's edge is cloth (not black, not the person's colour); someone already centred, a
    group filling the frame edge to edge, or someone running off the side the strip would go are left alone; and a 6x4
    print keeps room over the head and the feet."""
    rng = np.random.default_rng(12)
    Hh, Ww = 1500, 1000
    yy, xx = np.mgrid[0:Hh, 0:Ww].astype(np.float32)
    blob = lambda cx, rx: ((((xx - cx * Ww) / (rx * Ww)) ** 2 + ((yy - 0.53 * Hh) / (0.43 * Hh)) ** 2) < 1).astype(np.float32)
    face = lambda cx: [{'x': cx - 0.05, 'y': 0.12, 'w': 0.1, 'h': 0.07}]
    cloth = 70 + 40 * cv2.GaussianBlur(rng.normal(0, 1, (Hh, Ww)).astype(np.float32), (0, 0), 60) + rng.normal(0, 2, (Hh, Ww))
    rgb = np.clip(cloth[..., None] * np.float32([0.8, 0.9, 1.2]), 0, 255).astype(np.uint8)
    left = blob(0.45, 0.14)
    rgb[left > 0.5] = (200, 60, 40)
    dx = backdrop.centre_shift(left, face(0.45))
    moved = backdrop.shift(rgb, left, dx) if dx else None
    out, pm, strip = moved if moved is not None else (rgb, left, np.zeros((Hh, Ww), bool))
    at = backdrop.where_people(pm, look.crop_faces(face(0.45), (-dx, 0, Ww - dx, Hh), Ww, Hh)) if dx else None
    off = abs(at[2] / Ww - 0.5) if at else 1.0
    sv = out[strip].astype(np.float32) if strip.any() else np.zeros((1, 3), np.float32)
    clothy = bool(strip.any() and 30 < sv.mean() < 160 and sv[:, 2].mean() > sv[:, 0].mean())
    edge = np.maximum(blob(0.5, 0.14), ((xx < 60) & (np.abs(yy - 0.53 * Hh) < 0.4 * Hh)).astype(np.float32))
    rows = np.nonzero(pm.sum(1) > 0)[0]
    people = [rows[0] / Hh, (rows[-1] + 1) / Hh]
    p = photo.crop_for_aspect(Ww, Hh, 4 / 6, look.crop_faces(face(0.45), (-dx, 0, Ww - dx, Hh), Ww, Hh) if dx else face(0.45), people)
    return {'off': round(off, 3), 'heightKept': bool(out.shape[:2] == (Hh, Ww)), 'stripCloth': clothy,
            'centredAlone': backdrop.centre_shift(blob(0.5, 0.14), face(0.5)) == 0,
            'edgeAlone': backdrop.centre_shift(blob(0.5, 0.56), face(0.42)) == 0,
            'cutOffAlone': backdrop.centre_shift(np.maximum(blob(0.42, 0.14), (xx < 40).astype(np.float32)), face(0.42)) == 0,
            'printHead': bool(p[1] <= people[0] * Hh - 0.02 * (p[3] - p[1])), 'printFeet': bool(p[3] >= people[1] * Hh)}


def sane_check():
    """A repair may only hold the backdrop's colours: on a dark cloth, a hole painted with a white smear (a top the
    cut-out missed) or a blue dress pattern is put back as shot; a hole painted with the cloth's own colours stays; and
    a sleeve split from its owner by a thin line stays with them (people_only)."""
    rng = np.random.default_rng(9)
    Hh, Ww = 1200, 900
    cloth = 40 + 12 * cv2.GaussianBlur(rng.normal(0, 1, (Hh, Ww)).astype(np.float32), (0, 0), 40) + rng.normal(0, 1.5, (Hh, Ww))
    before = np.clip(cloth[..., None] * np.float32([0.8, 0.9, 1.2]), 0, 255).astype(np.uint8)
    person = np.zeros((Hh, Ww), np.float32)
    person[300:1100, 300:600] = 1
    hole = np.zeros((Hh, Ww), bool)
    hole[500:800, 700:860] = True
    good = before.copy()
    good[hole] = np.clip(before[hole].astype(np.int16) + 3, 0, 255).astype(np.uint8)
    white = good.copy()
    white[560:700, 720:820] = (235, 235, 230)
    blue = good.copy()
    blue[600:760, 700:780] = (60, 80, 220)
    g, ng = backdrop._sane(before, good, hole, person)
    w, nw = backdrop._sane(before, white, hole, person)
    b, nb = backdrop._sane(before, blue, hole, person)
    m = np.zeros((Hh, Ww), np.float32)
    m[200:1000, 200:500] = 1                                    # a person with a face
    m[300:700, 503:560] = 1                                     # their sleeve, split off by a 3 px line
    m[100:1100, 800:830] = 1                                    # a light stand well apart
    kept = photo.people_only(m, [{'x': 0.3, 'y': 0.22, 'w': 0.12, 'h': 0.08}])
    return {'cleanKept': ng == 0 and bool((g == good).all()), 'whiteBack': nw == 1 and bool((w[hole] == before[hole]).all()),
            'blueBack': nb == 1 and bool((b[hole] == before[hole]).all()),
            'sleeveKept': bool(kept[500, 530] > 0.5), 'standDropped': bool(kept[600, 815] < 0.5)}


def gemini_bg_check():
    """Gemini changes the background only (gemini.composite), with a stand-in for its picture: a made-up studio photo
    (cloudy cloth, a white lamp in the top corner, black studio down the left, a person with a printed dress) and the
    picture Gemini gives back: the lamp and black studio painted over with cloth, the whole picture zoomed 3 percent
    and moved, and the person changed a little (Gemini redraws people). The lamp and black studio must be gone, the
    picture lined up, and every pixel of the person exactly as shot."""
    rng = np.random.default_rng(21)
    Hh, Ww = 1800, 1200
    yy, xx = np.mgrid[0:Hh, 0:Ww].astype(np.float32)
    cloth = 45 + 18 * cv2.GaussianBlur(rng.normal(0, 1, (Hh, Ww)).astype(np.float32), (0, 0), 50) + rng.normal(0, 1.2, (Hh, Ww))
    clean = np.clip(cloth[..., None] * np.float32([0.75, 0.85, 1.2]), 0, 255)
    person = ((((xx - 600) / 230) ** 2 + ((yy - 1050) / 620) ** 2) < 1).astype(np.float32)
    dress = np.full((Hh, Ww), 120, np.uint8)                  # a print: dots and flowers of every size
    for _ in range(900):
        cx, cy, r = int(rng.integers(300, 900)), int(rng.integers(400, 1700)), int(rng.integers(6, 40))
        cv2.ellipse(dress, (cx, cy), (r, int(r * rng.uniform(0.4, 1))), float(rng.uniform(0, 180)), 0, 360, int(rng.integers(20, 250)), -1)
    dress = dress.astype(np.float32)
    clean[person > 0] = np.dstack([dress, dress * 0.5, 255 - dress])[person > 0]       # a print, for the lining up
    shot = clean.copy()
    shot[:300, 950:] = 245                                    # the lamp in the corner
    shot[:, :110] = 4                                         # black studio
    shot = shot.astype(np.uint8)
    send = 900
    s_ = send / max(Hh, Ww)
    small = Image.fromarray(shot).resize((round(Ww * s_), round(Hh * s_)), Image.LANCZOS)
    def stand_in(im, words):
        a = cv2.resize(clean.astype(np.uint8), im.size, interpolation=cv2.INTER_AREA).astype(np.float32)
        pm = cv2.resize(person, im.size, interpolation=cv2.INTER_AREA)
        a = a + 14 * pm[..., None]                            # Gemini redrew the person a little lighter
        M = cv2.getRotationMatrix2D((im.size[0] / 2, im.size[1] / 2), 0, 1.03)
        M[:, 2] += (6, -4)
        return Image.fromarray(np.clip(cv2.warpAffine(a, M, im.size, borderMode=cv2.BORDER_REFLECT), 0, 255).astype(np.uint8))
    out, info = gemini.composite(shot, person, small, stand_in(small, gemini.BG_PROMPT))
    if out is None:
        return {'ok': False, 'why': info}
    o = out.astype(np.float32)
    lamp = float(np.abs(o[:300, 950:] - clean[:300, 950:]).mean())
    black = float(np.abs(o[:, :110] - clean[:, :110]).mean())
    core = person > 0.99
    res = {'ok': True, 'lamp': round(lamp, 2), 'lampBefore': round(float(np.abs(shot[:300, 950:] - clean[:300, 950:]).mean()), 2),
           'black': round(black, 2), 'blackBefore': round(float(np.abs(shot[:, :110].astype(np.float32) - clean[:, :110]).mean()), 2),
           'personSame': bool((out[core] == shot[core]).all()), 'scale': info['scale'], 'matched': info['matched']}
    # the pink way (the people as shot on flat pink, Gemini paints the backdrop into the pink): its picture leaves a
    # thin pink line round the person and a light rim beside them; both must go, the lamp and black studio too
    sp = np.asarray(small).copy()
    sp[cv2.resize(person, small.size, interpolation=cv2.INTER_AREA) < gemini.BG['pink_cut']] = gemini.PINK
    small_pink = Image.fromarray(sp)
    def stand_in_pink(im, words, leave=False):
        a = cv2.resize(clean.astype(np.uint8), im.size, interpolation=cv2.INTER_AREA).astype(np.float32)
        pm = cv2.resize(person, im.size, interpolation=cv2.INTER_AREA)
        a = a + 14 * pm[..., None]
        d = cv2.distanceTransform((pm < 0.5).astype(np.uint8), cv2.DIST_L2, 3)
        a = a + 30 * ((d > 2) & (d < 9)).astype(np.float32)[..., None]        # a light rim round the person
        a[(d > 0) & (d <= 2)] = gemini.PINK                                     # pink left along the outline
        if leave:
            a[:120, :120] = gemini.PINK                                          # a corner it did not paint
        M = cv2.getRotationMatrix2D((im.size[0] / 2, im.size[1] / 2), 0, 1.03)
        M[:, 2] += (6, -4)
        return Image.fromarray(np.clip(cv2.warpAffine(a, M, im.size, borderMode=cv2.BORDER_REFLECT), 0, 255).astype(np.uint8))
    out2, info2 = gemini.composite(shot, person, small_pink, stand_in_pink(small_pink, gemini.PINK_PROMPT), None, True)
    if out2 is None:
        res.update({'pinkOk': False, 'pinkWhy': info2})
        return res
    o2 = out2.astype(np.int16)
    mn = np.minimum(o2[..., 0], o2[..., 2])
    d = cv2.distanceTransform((person < 0.5).astype(np.uint8), cv2.DIST_L2, 3)
    rimz = (d > 4) & (d < 14)
    bad, why = gemini.composite(shot, person, small_pink, stand_in_pink(small_pink, '', True), None, True)
    res.update({'pinkOk': True, 'pinkLeft': int((((mn - o2[..., 1]) > 60) & (mn > 100) & (person < 0.5)).sum()),
                'pinkLamp': round(float(np.abs(o2[:300, 950:] - clean[:300, 950:]).mean()), 2),
                'pinkBlack': round(float(np.abs(o2[:, :110] - clean[:, :110]).mean()), 2),
                'pinkRim': round(float((o2[rimz] - clean[rimz]).mean()), 2),
                'pinkPersonSame': bool((out2[core] == shot[core]).all()),
                'pinkRefused': bad is None and str(why).startswith('Gemini left pink')})
    # the keep way (6 Dec 2026): the clean cloth joined to the person stays exactly as shot, only the lamp and the black
    # studio go pink for Gemini; its picture is a little lighter on one side than the cloth (a slope), and where its
    # cloth meets the kept cloth no step may show
    km, kinfo = gemini.keep_mask(shot, person)
    kw = gemini.keep_weight(km, Ww, Hh, max(Hh, Ww), person)
    sk = np.asarray(small).copy()
    ks = cv2.resize(km.astype(np.float32), small.size, interpolation=cv2.INTER_LINEAR) > 0.5
    sk[(cv2.resize(person, small.size, interpolation=cv2.INTER_AREA) < gemini.BG['pink_cut']) & ~ks] = gemini.PINK
    small_keep = Image.fromarray(sk)
    def stand_in_keep(im, words):
        a = np.asarray(stand_in_pink(im, words)).astype(np.float32)
        a = a + 12.0 * (np.arange(a.shape[1], dtype=np.float32) / a.shape[1])[None, :, None]
        return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))
    out3, info3 = gemini.composite(shot, person, small_keep, stand_in_keep(small_keep, gemini.KEEP_PROMPT), None, True, kw)
    if out3 is None:
        res.update({'keepOk': False, 'keepWhy': info3})
        return res
    o3 = out3.astype(np.float32)
    deep = (kw > 0.999) & (person < 0.02)
    edge = (kw > 0.02) & (kw < 0.98)
    ins = cv2.dilate(edge.astype(np.uint8), np.ones((15, 15), np.uint8)).astype(bool) & (kw >= 0.98) & (person < 0.02)
    outs = cv2.dilate(edge.astype(np.uint8), np.ones((15, 15), np.uint8)).astype(bool) & (kw <= 0.02) & (person < 0.02) & (xx > 130)
    res.update({'keepOk': True, 'keepShare': kinfo.get('kept'),
                'keepClothSame': bool(deep.sum() > 10000 and (out3[deep] == shot[deep]).all()),
                'keepLamp': round(float(np.abs(o3[:300, 950:] - clean[:300, 950:]).mean()), 2),
                'keepBlack': round(float(np.abs(o3[:, :110] - clean[:, :110]).mean()), 2),
                'keepSeam': round(abs(float(o3[ins].mean() - o3[outs].mean())), 2) if ins.any() and outs.any() else None,
                'keepPersonSame': bool((out3[core] == shot[core]).all())})
    # right outside the people, where the cloth is kept, it is the camera's to their edge: no ring of Gemini's cloth
    # round a head (326)
    near = cv2.dilate((person > 0.5).astype(np.uint8), np.ones((31, 31), np.uint8)).astype(bool) & (person < 0.02)
    near &= cv2.erode((kw > 0.5).astype(np.uint8), np.ones((61, 61), np.uint8)).astype(bool)
    res['keepNoRing'] = bool(near.sum() > 500 and (out3[near] == shot[near]).all())
    # seats and props your agent names stay as shot (599: the line finder took a stool's legs for a stand's poles and
    # Gemini drew a different stool); and a backdrop with nothing to take away is not sent at all
    leg = shot.copy()
    leg[1100:, 246:254] = 14                                 # down to the frame's edge, like 599's
    legm = np.zeros((Hh, Ww), bool)
    legm[1150:1650, 246:254] = True
    full = lambda m: cv2.resize(m.astype(np.uint8), (Ww, Hh), interpolation=cv2.INTER_NEAREST).astype(bool)
    k0, _ = gemini.keep_mask(leg, person)
    k1, _ = gemini.keep_mask(leg, person, [[190, 1050, 320, 1750, 'a stool', 'keep']])
    res.update({'propsLegJunk': round(float(1 - full(k0)[legm].mean()), 2), 'propsLegKept': round(float(full(k1)[legm].mean()), 2)})
    plain = clean.astype(np.uint8)
    pic, words, *_ = gemini.send_picture(plain, person, Image.fromarray(plain).resize(small.size, Image.LANCZOS))
    res['cleanNotSent'] = pic is None and words == gemini.CLEAN
    # your agent answered: black studio is what it boxed, and a background light's soft blue glow on the cloth stays
    # (326: the finder took the unlit half of the cloth for black studio, the colour rule took the glow)
    glow = shot.astype(np.float32)
    gb_ = np.exp(-(((xx - 600) / 260) ** 2 + ((yy - 330) / 200) ** 2))[..., None]
    glow = np.clip(glow + gb_ * np.float32([30, 45, 90]), 0, 255).astype(np.uint8)
    gz = (gb_[..., 0] > 0.3) & (person < 0.01)
    kg, _ = gemini.keep_mask(glow, person, [])
    kb, _ = gemini.keep_mask(shot, person, [[0, 0, 110, Hh, 'black studio', 'junk']])
    res.update({'glowKept': round(float(full(kg)[gz].mean()), 2), 'blackBoxed': round(float(1 - full(kb)[:, :100].mean()), 2),
                'lampStill': round(float(1 - full(kg)[:280, 970:].mean()), 2)})
    # Gemini's fill beside plain dark cloth: lighter smoky clouds (1092) come down to the cloth's own light and clouds
    th, tw = 1200, 800
    tpp = np.zeros((th, tw), np.float32)
    tpp[400:, 250:550] = 1
    tk = np.ones((th, tw), np.float32)
    tk[:300, 550:] = 0
    tcam = np.full((th, tw, 3), 20, np.float32) + rng.normal(0, 1.0, (th, tw, 1)).astype(np.float32)
    tg = tcam.copy()
    tg[:300, 550:] += 25 * (np.sin(np.arange(250, dtype=np.float32)[None, :, None] / 9) + 1)
    to = gemini.tame(tcam, tg, tk, tpp, max(th, tw))
    res.update({'tameLift': round(float(to[:300, 550:].mean() - tcam[300:, :250].mean()), 2),
                'tameClouds': round(float(to[:300, 550:].std() / tg[:300, 550:].std()), 2),
                'tameClothSame': bool(np.abs(to[400:, :200] - tcam[400:, :200]).max() < 0.5)})
    # a light mottled floor Gemini drew on near-black cloth (326's corner): its grain comes down with its light
    mcam = np.full((th, tw, 3), 5, np.float32) + rng.normal(0, 0.5, (th, tw, 1)).astype(np.float32)
    mg = mcam.copy()
    mg[:300, 550:] = 60 + rng.normal(0, 6, (300, tw - 550, 1)).astype(np.float32)
    mo = gemini.tame(mcam, mg, tk, tpp, max(th, tw))
    fine = lambda a: float((a - cv2.GaussianBlur(a, (0, 0), 1))[20:280, 580:780].std())
    res['tameGrain'] = round(fine(mo) / fine(mcam), 2)
    res['tamePlain'] = round(float(cv2.GaussianBlur(mo.mean(2), (0, 0), 3)[20:280, 580:780].std()), 2)
    # but on clouded cloth (as strong as 1226's) Gemini's clouds carry on (only plain cloth gets the plain way)
    ccam = np.full((th, tw, 3), 40, np.float32) + 16 * np.sin(yy[:th, :tw] / 40 + xx[:th, :tw] / 55)[..., None].astype(np.float32)
    cg = ccam.copy()
    cg[:300, 550:] = 40 + 16 * np.sin(yy[:300, 550:tw] / 37 + xx[:300, 550:tw] / 60)[..., None].astype(np.float32)
    co = gemini.tame(ccam, cg, tk, tpp, max(th, tw))
    res['tameCloudsKept'] = round(float(co[20:280, 580:780].std() / cg[20:280, 580:780].std()), 2)
    # a narrow strip (a stand's leg) on clouded cloth gets the cloth carried in, not Gemini's faint copy of a sari (856)
    nk = np.ones((th, tw), np.float32)
    nk[:300, 600:640] = 0
    ng = ccam.copy()
    ng[:300, 600:640, 0] += 60
    no = gemini.tame(ccam, ng, nk, tpp, max(th, tw))
    res['tameNarrow'] = round(float(np.abs(no[20:280, 610:630, 0] - ccam[20:280, 610:630, 0]).mean()), 2)
    # a bar taken off the cloth left its shadow on the cloth under it: the fill meets that cloth at its own light there,
    # not the broad light (1226: a straight line where the bar had been)
    scam = np.full((th, tw, 3), 40, np.float32) + rng.normal(0, 1.0, (th, tw, 1)).astype(np.float32)
    scam[300:340] -= 10
    sg = scam.copy()
    sg[:300, 550:] = 45 + rng.normal(0, 1.0, (300, tw - 550, 1)).astype(np.float32)
    so = gemini.tame(scam, sg, tk, tpp, max(th, tw))
    res['tameSeam'] = round(float(abs(so[294:300, 600:750].mean() - scam[300:306, 600:750].mean())), 2)   # a step
    # Gemini's grain at the cloth's own light but far coarser than the camera's: it comes down to the camera's
    gcam = np.full((th, tw, 3), 40, np.float32) + rng.normal(0, 0.5, (th, tw, 1)).astype(np.float32)
    gg = gcam.copy()
    gg[:300, 550:] = 40 + rng.normal(0, 6, (300, tw - 550, 1)).astype(np.float32)
    go = gemini.tame(gcam, gg, tk, tpp, max(th, tw))
    res['tameGrainCam'] = round(fine(go) / fine(gcam), 2)
    # Gemini filled one pink corner and left the other: the next try keeps what it painted and asks only for the rest
    sent = np.full((200, 300, 3), 40, np.uint8)
    sent[:60, :80] = gemini.PINK
    sent[:60, 220:] = gemini.PINK
    got = sent.copy()
    got[:60, :80] = 45
    re_ = np.asarray(gemini.refill(Image.fromarray(sent), Image.fromarray(got)))
    res['refillOk'] = bool((re_[:50, :70] == 45).all() and (re_[:60, 220:] == gemini.PINK).all() and (re_[100:] == 40).all())
    return res


def gemini_check():
    """Gemini's fill with stand-ins for Claude and Gemini (no cost, no internet). A made up floor (cloth, the line
    where it meets the carpet, the carpet) with a grey stand foot on the line that Claude's check calls not clean after
    both of our own tries. The Gemini stand-in paints the hole with the clean floor, as Gemini would: its light a little
    off and the picture moved a few pixels. The foot must be gone with the line carried straight on, the person and
    everything away from the spot as shot, the fill kept for a second run (no new calls, the same picture), and a
    picture that left the hole not used. The call to Google is checked against a local stand-in server: the key in its
    header, the picture and the words in the body, Google's error passed on."""
    import tempfile
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    rng = np.random.default_rng(33)
    Hh, Ww = 1500, 1000
    yy, xx = np.mgrid[0:Hh, 0:Ww].astype(np.float32)
    line = int(Hh * 0.62)
    cloth = 58 + 80 * cv2.GaussianBlur(rng.normal(0, 1, (Hh, Ww)).astype(np.float32), (0, 0), 40)
    carpet = cv2.GaussianBlur(92 + rng.normal(0, 9, (Hh, Ww)).astype(np.float32), (0, 0), 1.2)
    L = np.where(yy < line, cloth, carpet)
    L[line - 2:line + 2] -= 25
    clean = np.clip(L[..., None] * np.float32([0.9, 0.95, 1.15]), 0, 255)
    person = ((((xx - 680) / 110) ** 2 + ((yy - 900) / 420) ** 2) < 1).astype(np.float32)
    clean[person > 0] = (205, 95, 40)
    marked = clean.copy()
    foot = np.zeros((Hh, Ww), np.uint8)
    cv2.line(foot, (250, line - 40), (330, line + 50), 1, 14)
    cv2.line(foot, (330, line + 50), (410, line - 30), 1, 14)
    marked[foot > 0] = (160, 160, 166)
    clean, marked = clean.astype(np.uint8), np.clip(marked, 0, 255).astype(np.uint8)
    box = [240, line - 50, 420, line + 62]
    steps, painted = [], []

    def ask(step, images, text):
        steps.append(step)
        if step == 'find':
            return {'items': [] if steps.count('find') > 1 else
                    [{'what': 'stand foot', 'image': 1, 'kind': 'object', 'surface': 'carpet', 'box': box}]}
        rows = [int(x.split(':')[0].split()[-1]) for x in text.splitlines() if x.startswith('Row ')]
        if step == 'guide':
            return {'rows': [{'row': r, 'decision': 'undo', 'note': ''} for r in rows]}
        return {'rows': [{'row': r, 'verdict': 'done' if steps.count('check') > 2 else 'left', 'note': ''} for r in rows]}

    grey = cv2.cvtColor(clean, cv2.COLOR_RGB2GRAY).astype(np.float32)

    def paint(im, words, leave=False):            # finds where the close-up sits, hands back the clean floor there
        painted.append(words)
        a = np.asarray(im).copy()
        if leave:
            return Image.fromarray(a).resize((1024, 1024), Image.LANCZOS)
        hole = (a[..., 0] > 200) & (a[..., 1] < 60) & (a[..., 2] > 200)
        g = cv2.cvtColor(a, cv2.COLOR_RGB2GRAY).astype(np.float32)
        r = cv2.matchTemplate(grey, g, cv2.TM_SQDIFF, mask=(~hole).astype(np.float32))
        y, x = np.unravel_index(int(np.argmin(r)), r.shape)
        n = a.shape[0]
        out = np.clip(clean[y:y + n, x:x + n].astype(np.int16) + 6, 0, 255).astype(np.uint8)
        out = np.roll(out, (2, 3), axis=(0, 1))
        return Image.fromarray(out).resize((1024, 1024), Image.LANCZOS)

    data = tempfile.mkdtemp(prefix='gemini-check-')
    keep = {k: os.environ.get(k) for k in ('REDPHOTO_ENGINE_DATA', 'REDPHOTO_TEST', 'REDPHOTO_GEMINI_API')}
    on, sp_ = eyes.CFG['on'], eyes.CFG['specks']
    res = {}
    try:
        eyes.CFG['on'], eyes.CFG['specks'], gemini.CFG['on'] = True, False, True
        os.environ['REDPHOTO_ENGINE_DATA'] = data
        eyes.ASK, gemini.PAINT = ask, paint
        out, info = eyes.look(marked, person)
        first = list(steps)
        out2, info2 = eyes.look(marked, person)      # a second run of the same photo: from what was kept
        again_same = bool((out2 == out).all()) and steps == first and len(painted) == 1
        Lo, Lc, Lm = L_of(out), L_of(clean), L_of(marked)
        soft = lambda a: cv2.GaussianBlur(a, (0, 0), 3)
        near = np.zeros((Hh, Ww), bool)
        near[max(0, box[1] - 400):box[3] + 400, max(0, box[0] - 400):box[2] + 400] = True
        res = {'gemSteps': first, 'painted': info.get('painted', 0),
               'gemFoot': round(float(np.abs(soft(Lo) - soft(Lc))[foot > 0].mean()), 2),
               'gemFootBefore': round(float(np.abs(soft(Lm) - soft(Lc))[foot > 0].mean()), 2),
               'gemLine': round(float(np.abs(Lo[line - 2:line + 2, 240:420].mean(0) - Lc[line - 2:line + 2, 240:420].mean(0)).max()), 2),
               'gemPersonSame': bool((out[person > 0] == marked[person > 0]).all()),
               'gemAwaySame': bool((out[~near] == marked[~near]).all()), 'gemCached': again_same}
        # a picture that left the hole is not used: Opus decides on our own last try as before
        steps.clear()
        painted.clear()
        os.environ.pop('REDPHOTO_ENGINE_DATA')
        gemini.PAINT = lambda im, words: paint(im, words, leave=True)
        out3, info3 = eyes.look(marked, person)
        res.update({'gemLeftSteps': list(steps), 'gemLeftUsed': info3.get('painted', 0),
                    'gemLeftNote': (info3.get('items') or [{}])[0].get('gemini_note', '')})
    finally:
        eyes.ASK, gemini.PAINT = None, None
        eyes.CFG['on'], eyes.CFG['specks'] = on, sp_
        for k, v in keep.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

    # the call to Google, against a stand-in server on this computer
    seen = {}

    class Fake(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            seen.update(path=self.path, key=self.headers.get('x-goog-api-key'), body=body)
            if 'refuse' in json.dumps(body):
                msg = json.dumps({'error': {'code': 429, 'message': 'Quota exceeded'}}).encode()
                self.send_response(429)
            else:
                part = body['contents'][0]['parts'][0]['inlineData']
                msg = json.dumps({'candidates': [{'content': {'parts': [{'inlineData': {'mimeType': 'image/png', 'data': part['data']}}]}}]}).encode()
                self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(msg)))
            self.end_headers()
            self.wfile.write(msg)

    srv = ThreadingHTTPServer(('127.0.0.1', 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    d2 = tempfile.mkdtemp(prefix='gemini-call-')
    json.dump({'geminiKey': 'test-key-123', 'geminiModel': 'gemini-test-image'}, open(os.path.join(d2, 'secrets.json'), 'w'))
    try:
        os.environ.update(REDPHOTO_ENGINE_DATA=d2, REDPHOTO_GEMINI_API=f'http://127.0.0.1:{srv.server_address[1]}')
        connected = gemini.ready()
        os.environ['REDPHOTO_TEST'] = '1'
        off_in_tests = not gemini.ready()
        os.environ.pop('REDPHOTO_TEST')
        back = gemini.call(Image.new('RGB', (64, 64), (120, 130, 140)), 'paint the hole')
        b = seen['body']
        good = (seen['path'] == '/models/gemini-test-image:generateContent' and seen['key'] == 'test-key-123' and
                b['generationConfig']['responseModalities'] == ['IMAGE'] and b['contents'][0]['parts'][1]['text'] == 'paint the hole'
                and back.size == (64, 64) and back.getpixel((5, 5)) == (120, 130, 140))
        try:
            gemini.call(Image.new('RGB', (8, 8)), 'refuse')
            err = ''
        except gemini.GeminiError as e:
            err = str(e)
    finally:
        srv.shutdown()
        for k, v in keep.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    res.update({'gemCall': bool(good), 'gemError': err, 'gemReady': connected, 'gemOffInTests': off_in_tests})
    return res


def gone_b(Lm, Lc, m):
    return round(float(np.abs(Lm - Lc)[m > 0].mean()), 2)


if sys.argv[1] == '--eyes':
    print(json.dumps(eyes_check()))
    sys.exit(0)

if sys.argv[1] == '--gemini':
    print(json.dumps(gemini_check()))
    sys.exit(0)

if sys.argv[1] == '--gemini-bg':
    print(json.dumps(gemini_bg_check()))
    sys.exit(0)
if sys.argv[1] == '--sane':
    print(json.dumps(sane_check()))
    sys.exit(0)
if sys.argv[1] == '--centre':
    print(json.dumps(centre_check()))
    sys.exit(0)

if sys.argv[1] == '--room':
    print(json.dumps(room_check()))
    sys.exit(0)

if sys.argv[1] == '--folds':
    print(json.dumps(fold_check()))
    sys.exit(0)

im = photo.load(sys.argv[1], 2400).convert('RGB')
fl = photo.faces(im)
if not fl:
    print(json.dumps({'faces': 0}))
    sys.exit(0)
f = max(fl, key=lambda x: x['w'] * x['h'])
W, H = im.size
g = retouch.geometry(f, W, H)
ed = g['ed']
(ex1, ey1), (ex2, ey2) = g['e1'], g['e2']
a = np.asarray(im).copy()
dark = lambda x, y: tuple(int(v * 0.55) for v in a[int(y), int(x)])   # a darker shade of the skin under the mark
drawn = Image.fromarray(a)
d = ImageDraw.Draw(drawn)
wid = max(2, int(round(ed / 70)))
strand = [(ex1 - ed * 0.18, ey1 + ed * 0.45), (ex1 + ed * 0.05, ey1 + ed * 0.62), (ex1 + ed * 0.2, ey1 + ed * 0.85)]
d.line(strand, fill=dark(*strand[1]), width=wid)
r = max(2.0, ed * 0.025)
mc = (ex2, ey2 + ed * 0.62)
d.ellipse([mc[0] - r, mc[1] - r, mc[0] + r, mc[1] + r], fill=dark(*mc))
drawn_a = np.asarray(drawn)

mk = Image.new('L', (W, H), 0)
ImageDraw.Draw(mk).line(strand, fill=1, width=max(1, wid - 1))
mark_s = np.asarray(mk) > 0
ring_s = (cv2.dilate(mark_s.astype(np.uint8), np.ones((wid * 4 + 1, wid * 4 + 1), np.uint8)) > 0) & ~(cv2.dilate(mark_s.astype(np.uint8), np.ones((wid * 2 + 1, wid * 2 + 1), np.uint8)) > 0)
mm = Image.new('L', (W, H), 0)
ImageDraw.Draw(mm).ellipse([mc[0] - r * 0.7, mc[1] - r * 0.7, mc[0] + r * 0.7, mc[1] + r * 0.7], fill=1)
mark_m = np.asarray(mm) > 0
rr = Image.new('L', (W, H), 0)
ImageDraw.Draw(rr).ellipse([mc[0] - r * 2.6, mc[1] - r * 2.6, mc[0] + r * 2.6, mc[1] + r * 2.6], fill=1)
ImageDraw.Draw(rr).ellipse([mc[0] - r * 1.6, mc[1] - r * 1.6, mc[0] + r * 1.6, mc[1] + r * 1.6], fill=0)
ring_m = np.asarray(rr) > 0

look.LOOK['reframe'] = False                  # this check compares pixel for pixel, so the studio crop and the
look.LOOK['centre'] = False                   # centring stay off
out, info = look.edit(Image.fromarray(drawn_a), fl, 'print')
L0, L1 = L_of(drawn_a), L_of(np.asarray(out))
cheek = np.zeros((H, W), bool)
cheek[int(ey2 + ed * 0.35):int(ey2 + ed * 0.5), int(ex2 - ed * 0.1):int(ex2 + ed * 0.1)] = True

gm = retouch.scalp_guard((H, W), g)
mx, my = (ex1 + ex2) / 2, (ey1 + ey2) / 2
cx, cy = (g['m1'][0] + g['m2'][0]) / 2, (g['m1'][1] + g['m2'][1]) / 2
n = np.hypot(mx - cx, my - cy)
ux, uy = (mx - cx) / n, (my - cy) / n
S = max(ed, 0.36 * g['box'][3])
probe = lambda u: gm[int(np.clip(my + uy * u * S, 0, H - 1)), int(np.clip(mx + ux * u * S, 0, W - 1))]
kept = lambda mark, ring: round(contrast(L1, mark, ring) / contrast(L0, mark, ring), 3) if contrast(L0, mark, ring) > 5 else None

# the backdrop: a black strip along the edge away from the face (the studio showing past the backdrop) is painted
# over with backdrop, and the backdrop step never changes the people
person, _how = photo.person_mask(im)
sw = max(8, int(W * 0.05))
cols = slice(0, sw) if f['x'] + f['w'] / 2 > 0.5 else slice(W - sw, W)
blk = np.asarray(im).copy()
blk[:, cols] = (4, 4, 5)
bg_strip = np.zeros((H, W), bool)
bg_strip[:, cols] = True
bg_strip &= person < 0.2
cleaned, binfo = backdrop.clean(blk, person)
Lorig, Lclean = L_of(np.asarray(im)), L_of(cleaned)
strip = round(float(Lclean[bg_strip].mean()) / max(1.0, float(Lorig[bg_strip].mean())), 3) if bg_strip.sum() > 500 else None
solid = person > 0.95
people_same = bool(np.abs(cleaned.astype(int) - blk.astype(int))[solid].max() == 0) if solid.any() else True
print(json.dumps({
    'faces': len(fl), 'kind': info['kind'], 'strand': kept(mark_s, ring_s), 'mole': kept(mark_m, ring_m),
    'lighter': round(float(L1[cheek].mean() - L0[cheek].mean()), 2),
    'guardFace': round(float(probe(0.0)), 3), 'guardScalp': round(float(probe(1.4)), 3),
    'strip': strip, 'peopleSame': people_same,
}))
