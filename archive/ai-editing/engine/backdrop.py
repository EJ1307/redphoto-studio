"""Backdrop clean-up, the way the studio's editors do it in Photoshop (measured on their before/after pairs, 30 Nov
2026): where the backdrop stops short, the black studio behind it shows (a strip or wedge at an edge, a black flag,
the end of the floor); and studio gear shows (light stands, a ceiling light, hooks, cables). Both are painted out by
carrying the backdrop on: its smooth colour from the clean backdrop around the gap, its own grain and texture (canvas,
carpet) from clean parts of it nearby. Big gaps of black studio are done the studio's own way (measured on their
pairs, 30 Nov 2026, with Fable 5.2): no clouds copied in, the cloth's colour carried in smoothly and sinking to the
studio's black over a long soft ramp, about half the grain. The painting is PhotoCraft's Content-Aware Fill (a patch based fill, the
kind Photoshop has: real pieces of the backdrop copied and blended in), run headless; without PhotoCraft a simpler
fill of our own is used. Then the cloth's hanging folds are taken out (a long dark valley in its soft light is
rebuilt from the cloth on both sides) and the backdrop is ironed: creases and marks on the cloth go, its
painted clouds, light and grain stay. People are never painted over, and every repair is checked against the clean
backdrop around it.
"""
import json
import os
import subprocess
import tempfile

import cv2
import numpy as np
import scipy.sparse as sp
from PIL import Image
from scipy.sparse.linalg import splu

HERE = os.path.dirname(os.path.abspath(__file__))

WORK = 1000            # long side for finding the gaps
# the black studio, measured on what their editors painted out against the dark backdrop they kept: blacker (L*
# about 2 against 5), nearly colourless (chroma 3 against 7), not blue, and much darker than the picture around it
VOID = {'L': 4.0, 'C': 4.5, 'b': -4.5, 'below': -2.0, 'area': 0.001, 'flag_area': 0.004, 'flag_span': 0.2, 'grow_L': 9.0, 'floor_span': 0.25, 'pitch_L': 2.0, 'pitch_C': 3.0}
GEAR = {'step': 9.0, 'mad': 4.0, 'C': 10.0}
# black studio ends at a sharp edge: this step (L* per pixel at working size) along at least this share of its boundary
EDGE = {'step': 0.5, 'share': 0.2, 'shadow_L': 12.0}
# the studio side: a black area over at least this share of the frame's height along a side; the line is this
# percentile of its inner boundary; beyond it, pixels darker than L go too, when at least this share of the added
# area's own boundary is an edge of this step
SIDE = {'span': 0.5, 'pct': 10, 'L': 10.0, 'step': 0.25, 'share': 0.35}
# PhotoCraft's fill: how far the repair reaches into the cloth, and from how far away copies may come (share of the
# long side). light 0: the copied cloth is used as it is, clouds and all (the big black gaps, where copies carried
# the bright middle out to the edge, go to the sink fill now); above 0, our own smooth light replaces its light at
# that scale, which flattens the clouds and shows a seam
PC = {'reach': 0.015, 'near': 0.3, 'light': 0.0}
# thin lines (rails, hooks, cables, poles): width of the probe, step in L* and times the noise, colourless,
# at least this long (share of the long side) and at most this thick on average; one found is followed in to the
# people over 'follow' (877's cable ran right up to a foot)
# growing from black studio through what is not the backdrop cloth: only colourless things
GROW = {'C': 12.0, 'dark_L': 8.0, 'dark_C': 8.0}
LINES = {'width': 0.006, 'step': 4.0, 'noise': 5.0, 'C': 12.0, 'length': 0.06, 'thick': 0.006, 'follow': 0.03}
# the end of the floor: a pale band along the bottom edge where the carpet stops (this much lighter than the
# floor above it, colourless, along at least this share of the width)
FLOOR = {'lighter': 12.0, 'C': 8.0, 'span': 0.4, 'depth': 0.2, 'grow_C': 20.0, 'shadow': 0.014}
# ironing: on backdrop cloth everything finer than the clouds (share of the long side) is smoothed away and the
# grain put back; a fine texture above 'carpet' (L* rms) is a floor and keeps it, below 'wall' it is cloth
# (measured: cloth 0.23 to 0.35, carpet 3.6)
# plain walls: the median texture under this (L*), light over this share of the background and this bright in the
# middle (L*) make a wall plain; marks stand out by this much (L*, and times the
# wall's own noise); the smooth surface is this wide (share of the long side); the change fades in from this far from
# the people over this distance
WALL = {'plain': 0.8, 'light': 0.6, 'level': 35.0, 'object': 9.0, 'thick': 0.012, 'around': 0.03, 'step': 1.2, 'noise': 4.5, 'surface': 0.03, 'start': 0.006, 'fade': 0.03, 'hair': 0.003}
# big black studio gaps (measured on Paramount's pairs): the ramp to black has an e-fold of about 8 percent of the
# long side; a gap sinks only when the cloth around it is dark, the gap itself black studio, and the gap big (over 8
# percent of the frame: 869, 870, 117's right; smaller ones, 877's corner and 117's left, they cloned cloth into); the
# cloth's fine detail is mirrored this far in; the grain in the dark part is about half the cloth's.
# 2 Dec 2026, the user: "ours I can see the silhouette of the cloth", "paramount is smooth". Measured across the
# cloth's edge on 870 and 869: their light starts falling about 3 percent inside the cloth and slides on into the dark
# (a soft step); ours stayed flat up to the edge and then dropped, and that kink drew the cloth's outline. Now a soft
# step of 'blend' (share of the long side) is laid across the line, over a band of 'blend_band' each side, and the
# ramp's e-fold is 0.06 (0.05 fits 870, 0.08 fits 869: their editors differ). On 870 the result is within 0.6 L*
# of theirs at every point across the edge. Carrying the cloth's colour into the dark and solving a band of the
# cloth with the gap were tried too; both scored worse.
SINK = {'grid': 8, 'lam': 0.06, 'dark_edge_L': 30.0, 'dark_in_L': 12.0, 'dark_area': 0.08,
        'detail_dark': 0.015, 'detail_cloth': 0.03, 'grain_dark': 0.5, 'person': 0.094,
        'blend': 0.022, 'blend_fine': 0.006, 'blend_band': 0.035}
# the crop first: at most this much smaller (Paramount's deepest was 14 percent), kept this far from the people, and
# worth it only when it takes away at least this share of the junk; each percent of crop counts as this much junk
REFRAME = {'min_scale': 0.86, 'step': 0.01, 'margin': 0.02, 'gain': 0.35, 'cost': 0.4}
# centring (3 Dec 2026, the owner: "you also have to center the image too"). Paramount's editors do not keep the
# camera's frame shape when they crop (117 came out 1.29 wide, 869 1.42, 818 0.72, against 1.5 and 0.67), so the
# people are centred left to right by trimming the wider side only. Where the people sit: half their outline's span
# (columns they fill at least 'col' of the height, so a chair leg or a cable does not count), half their faces' span.
# Only when they are off by more than 'off' of the width, at most 'max' of the width trimmed, the trimmed side kept
# 'margin' clear of them. The crop above also weighs how far off centre it leaves them ('weight', in junk shares).
CENTRE = {'off': 0.015, 'max': 0.12, 'margin': 0.02, 'col': 0.02, 'face': 0.5, 'weight': 0.5,
          # shift (4 Dec 2026): on the 97 new pairs their editors keep the 3:2 frame and move it up to about 5 percent
          # towards the people, painting the backdrop past the camera's edge (869, 0426404, 0426431, 04261226)
          'shift': 0.06, 'amount': 1.0, 'least': 0.01, 'edge': 0.03}
# creases: lines standing out by this much (L*, and times the cloth's own unevenness), at least this long (share of
# the long side) and at most this thick on average (pixels at 1500); cloth = within this dE of its own soft colour
CREASE = {'step': 0.4, 'noise': 2.4, 'length': 0.03, 'thick': 9.0, 'cloth': 7.0, 'grow': 8, 'away': 30}
# a hanging fold: a long dark valley in the cloth's soft light. Its depth is taken as a share of the cloth's own
# brightness there (859's fold is 6 L* deep in a corner at L* 12, as plain to see as a far deeper one in the light),
# averaged along 'along' of the long side for valley widths 'across', leaning at most 24 degrees. A fold is at least
# 'length' long, 'slim' times longer than wide, 'peak' deep at its deepest, with lit cloth beside it ('lit', L*), not
# black itself ('black': a black band is the studio or a chair leg, as on 693, 952 and 953, which their editors
# kept), soft edged ('edge', L* per pixel at 1000) and the cloth's own colour ('tint', distance in a, b). It is
# rebuilt 'grow' beyond its sides and 'reach' past its ends, the cloth's slope carried on over 'trend'
FOLD = {'across': (0.012, 0.02), 'along': 0.08, 'angles': (-24, -18, -12, -6, 0, 6, 12, 18, 24), 'wide': 0.06, 'floor': 4.0,
        'depth': 0.07, 'peak': 0.13, 'length': 0.15, 'slim': 3.0, 'lit': 12.0, 'black': 4.5, 'edge': 0.5, 'tint': 6.0,
        'grow': 0.02, 'reach': 0.04, 'grid': 4, 'trend': 0.03}
IRON = {'grain': 0.0015, 'clouds': 0.012, 'wall': 0.6, 'carpet': 1.2, 'margin': 0.006}
# a real room (a school corridor, a classroom, a home) instead of a studio backdrop: walls, pillars and door frames
# make long, dead straight upright edges, a step from one surface to the next. Measured 2 Dec 2026: every one of the
# 39 school corridor photos has 3 or 4 such edges at strength 5.8 to 8.8; none of the studio's 15 pairs or its
# passport photos has one (the strongest scores 1.8). An edge: leaning at most 'tilt', running over 'run' of the
# frame's height outside the people, 'strength' or more (mean step in L* per pixel at 1000 times the share of the
# run that agrees with it), at least 'apart' from the next, and a real step between two surfaces ('step' L* between
# the bands either side, so a thin stand or rail does not count), both sides lit ('lit' L*: a cloth's edge against
# the black studio is never a room's edge). 'edges' or more make a room (the school photos have 3 or 4, the
# studio's none).
ROOM = {'tilt': 0.05, 'run': 0.5, 'strength': 3.0, 'apart': 0.02, 'step': 8.0, 'band': (0.005, 0.03), 'lit': 10.0,
        'edges': 2}


def _k(n):
    n = max(1, int(round(n)))
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * n + 1, 2 * n + 1))


TELEA_STEP = 4                  # the quick light's radius in its own small pixels (smaller: closer to full size, slower)


def telea_low(img, mask, t):
    """OpenCV's Telea inpaint of a smooth (already blurred) picture, worked out at a fraction of the size: the same
    light, about a thousand times quicker (at full size one call took over a minute on a 36 MP photo). img: uint8
    (H, W) or (H, W, 3); mask: uint8, nonzero where unknown; t: the radius at full size. Known pixels stay as they are."""
    k = max(1, int(t // TELEA_STEP))
    if k <= 1:
        return cv2.inpaint(img, mask, t, cv2.INPAINT_TELEA)
    H, W = mask.shape[:2]
    sw, sh = max(8, -(-W // k)), max(8, -(-H // k))
    small = cv2.resize(img, (sw, sh), interpolation=cv2.INTER_AREA)
    unk = cv2.resize((mask > 0).astype(np.float32), (sw, sh), interpolation=cv2.INTER_AREA) > 0
    unk = cv2.dilate(unk.astype(np.uint8), _k(1))        # a cell that took in any of the hole is not known either
    inp = cv2.inpaint(small, unk * 255, max(3, int(round(t / k))), cv2.INPAINT_TELEA)
    up = cv2.resize(inp, (W, H), interpolation=cv2.INTER_LINEAR)
    out = img.copy()
    m = mask > 0
    out[m] = up[m]
    return out


def _grow(mask, r):
    """mask grown by r pixels (a round brush), worked out by distance so a big r costs no more than a small one."""
    if r < 1:
        return mask.astype(bool)
    return cv2.distanceTransform((~mask.astype(bool)).astype(np.uint8), cv2.DIST_L2, 5) <= r


def _touches(st, i, W, H, m=2):
    x, y, w, h = st[i, :4]
    return x <= m or y <= m or x + w >= W - m or y + h >= H - m


def _sharp_share(m, gmax, countable):
    """How much of m's boundary towards countable pixels lies on a sharp edge (None when there is too little of it).
    Black studio ends at a sharp edge (the cloth's edge, a stand); cloth in deep shadow fades in gradually."""
    ring = (cv2.dilate(m.astype(np.uint8), _k(2)) > 0) & ~m & countable
    if int(ring.sum()) < 30:
        return None
    return float((gmax[ring] >= EDGE['step']).mean())


def _floor_line(m, carpet, S):
    """Is this thin line the place where the backdrop cloth meets the carpet (carpet on one side only)? That line
    belongs to the photo and stays; a cable lying on the carpet has carpet on both sides, a rail on a wall none."""
    ys, xs = np.nonzero(m)
    if len(ys) < 20:
        return False
    pts = np.stack([xs, ys], 1).astype(np.float32)
    c = pts.mean(0)
    w_, v_ = np.linalg.eigh(np.cov((pts - c).T))
    nrm = v_[:, 0]
    mu = m.astype(np.uint8)
    ring = (cv2.dilate(mu, _k(S * 0.03)) > 0) & ~(cv2.dilate(mu, _k(S * 0.008)) > 0)
    ry, rx = np.nonzero(ring)
    side = ((rx - c[0]) * nrm[0] + (ry - c[1]) * nrm[1]) > 0
    if side.sum() < 20 or (~side).sum() < 20:
        return False
    fa, fb = float(carpet[ry, rx][side].mean()), float(carpet[ry, rx][~side].mean())
    return max(fa, fb) >= 0.6 and min(fa, fb) <= 0.3


def find(rgb_small, person_small, plain=False):
    """Gaps and gear at working size. rgb_small: uint8, person_small: 0 to 1. Returns (mask bool, info)."""
    H, W = rgb_small.shape[:2]
    S = max(H, W)
    lab = cv2.cvtColor(rgb_small.astype(np.float32) / 255.0, cv2.COLOR_RGB2LAB)
    L, C = lab[..., 0], np.hypot(lab[..., 1], lab[..., 2])
    near = cv2.dilate((person_small > 0.35).astype(np.uint8), _k(S * 0.006)) > 0
    bg = ~near
    out = np.zeros((H, W), bool)
    info = {'black': 0, 'gear': 0}
    find.thin = None
    # 1) the black studio: big patches reaching the frame edge, or tall ones (a black flag in the room)
    big = cv2.GaussianBlur(L, (0, 0), S * 0.1)
    voidish = (L < VOID['L']) & (C < VOID['C']) & (lab[..., 2] > VOID['b'])
    pitch = (L < VOID['pitch_L']) & (C < VOID['pitch_C'])          # pitch black is studio, whatever is around it
    blk = (bg & voidish & ((L - big < VOID['below']) | pitch)).astype(np.uint8)
    blk = cv2.morphologyEx(blk, cv2.MORPH_OPEN, _k(S * 0.002))
    blk = cv2.morphologyEx(blk, cv2.MORPH_CLOSE, _k(S * 0.006))
    Lb = cv2.GaussianBlur(L, (0, 0), 1.0)
    gmax = cv2.dilate(np.hypot(cv2.Sobel(Lb, cv2.CV_32F, 1, 0), cv2.Sobel(Lb, cv2.CV_32F, 0, 1)) / 8.0, _k(4))
    fineL0 = L - cv2.GaussianBlur(L, (0, 0), max(1.0, S * IRON['grain']))
    carpet0 = np.sqrt(cv2.GaussianBlur(fineL0 * fineL0, (0, 0), S * 0.01)) > IRON['carpet']
    inner = np.zeros((H, W), bool)
    inner[3:-3, 3:-3] = True
    n, ids, st, _ = cv2.connectedComponentsWithStats(blk, 8)
    for i in range(1, n):
        x, y, w, h, a = st[i]
        if a < VOID['area'] * H * W:
            continue
        comp = ids == i
        share = _sharp_share(comp, gmax, bg & (blk == 0) & ~carpet0 & inner)
        if float(np.median(L[comp])) > VOID['pitch_L'] + 0.2 and (share is None or share < EDGE['share']):
            info['shadow'] = info.get('shadow', 0) + 1     # cloth in deep shadow, not studio: left alone
            continue
        edge = a >= VOID['area'] * H * W and _touches(st, i, W, H)
        flag = a >= VOID['flag_area'] * H * W and (h >= VOID['flag_span'] * H or w >= VOID['flag_span'] * W)
        # black that only reaches the bottom of the frame is the end of the floor only when it runs along it; a dark
        # corner by a chair or stool stays (the studio's editors leave those too)
        bottom_only = y + h >= H - 3 and y > H * 0.55 and x > 2 and x + w < W - 3
        corner = y > H * 0.6 and (x <= 2 or x + w >= W - 3) and w < W * 0.25
        if (bottom_only or corner) and w < W * VOID['floor_span'] and not plain:
            continue
        if edge or flag:
            out |= ids == i
            info['black'] += 1
    # 2) studio gear: much brighter or darker than the smooth backdrop around it, colourless, and reaching the frame
    #    edge or thin and long (a pole, a cable). The smooth backdrop: people and black patches filled in, then a
    #    large median.
    s2 = 260.0 / S
    sw, sh = max(1, int(W * s2)), max(1, int(H * s2))
    unk = cv2.resize((near | out).astype(np.uint8), (sw, sh), interpolation=cv2.INTER_NEAREST)
    Ls = np.clip(cv2.resize(L, (sw, sh), interpolation=cv2.INTER_AREA) * 2.55, 0, 255).astype(np.uint8)
    Ls = cv2.inpaint(Ls, unk * 255, 3, cv2.INPAINT_TELEA)
    M = cv2.medianBlur(Ls, 2 * int(sw * 0.04) + 1).astype(np.float32) / 2.55
    R = L - cv2.resize(M, (W, H), interpolation=cv2.INTER_LINEAR)
    clean = bg & ~out
    mad = float(np.median(np.abs(R[clean]))) * 1.48 if clean.sum() > 500 else 3.0
    cand = (bg & ~out & (np.abs(R) > max(GEAR['step'], GEAR['mad'] * mad)) & (C < GEAR['C'])).astype(np.uint8)
    cand = cv2.morphologyEx(cand, cv2.MORPH_OPEN, _k(1))
    gear_m = np.zeros((H, W), bool)
    n, ids, st, _ = cv2.connectedComponentsWithStats(cand, 8)
    for i in range(1, n):
        a = st[i, 4]
        if a < 0.00015 * H * W or a > 0.08 * H * W:
            continue
        x, y, w, h = st[i, :4]
        comp = (ids[y:y + h, x:x + w] == i).astype(np.uint8)
        thick = 2.0 * float(cv2.distanceTransform(comp, cv2.DIST_L2, 3).max())
        thin_long = thick < S * 0.012 and float(np.hypot(w, h)) > S * 0.05
        if thin_long and _floor_line(ids == i, carpet0, S):
            continue
        if (_touches(st, i, W, H) and (thin_long or thick < S * 0.06)) or thin_long:
            out[y:y + h, x:x + w] |= comp > 0
            gear_m[y:y + h, x:x + w] |= comp > 0
            info['gear'] += 1
    # 3) thin lines: a ceiling rail and its hooks, a cable on the floor, a stand's pole. Much darker or brighter than
    #    the few pixels around them, long, thin and colourless; never near the people.
    Lu = np.clip(L * 2.55, 0, 255).astype(np.uint8)
    kl = _k(S * LINES['width'])
    bh = cv2.morphologyEx(Lu, cv2.MORPH_BLACKHAT, kl).astype(np.float32) / 2.55
    th = cv2.morphologyEx(Lu, cv2.MORPH_TOPHAT, kl).astype(np.float32) / 2.55
    ref = bg & ~out
    nb_ = max(1.0, float(np.median(bh[ref])) * 1.48) if ref.sum() > 500 else 2.0
    nt_ = max(1.0, float(np.median(th[ref])) * 1.48) if ref.sum() > 500 else 2.0
    ln = (ref & (C < LINES['C']) & ((bh > max(LINES['step'], LINES['noise'] * nb_)) | (th > max(LINES['step'], LINES['noise'] * nt_)))).astype(np.uint8)
    ln = cv2.morphologyEx(ln, cv2.MORPH_CLOSE, _k(S * 0.002))
    n, ids, st, _ = cv2.connectedComponentsWithStats(ln, 8)
    lines_m = np.zeros(ln.shape, bool)
    for i in range(1, n):
        x, y, w, h, a = st[i]
        length = float(np.hypot(w, h))
        if length < S * LINES['length'] or a / max(1.0, length) > S * LINES['thick']:
            continue
        if _floor_line(ids == i, carpet0, S):
            continue
        lines_m[y:y + h, x:x + w] |= ids[y:y + h, x:x + w] == i
        info['lines'] = info.get('lines', 0) + 1
    if lines_m.any():
        # a cable or pole found away from the people is followed in to where it meets them: the same thin dark or
        # light line, joined to it and close by (never anything new near the people)
        near_ln = (~out & ~lines_m & (person_small < 0.15) & (C < LINES['C']) &
                   ((bh > max(LINES['step'], LINES['noise'] * nb_)) | (th > max(LINES['step'], LINES['noise'] * nt_))))
        near_ln &= _grow(lines_m, S * LINES['follow'])
        _n2, ids2 = cv2.connectedComponents((near_ln | lines_m).astype(np.uint8), connectivity=8)
        hit = np.unique(ids2[lines_m])
        lines_m |= np.isin(ids2, hit[hit > 0]) & near_ln
        out |= lines_m
    find.primary = out.copy()                  # the clear junk (black studio, gear, lines): it decides the crop
    find.thin = gear_m | lines_m               # gear and lines alone (the keep way asks your agent about black studio)
    # 4) the end of the floor: below the carpet, the pale studio floor along the bottom edge
    y0 = int(H * (1 - FLOOR['depth']))
    band = bg[y0:, :]
    above = bg[int(H * (1 - FLOOR['depth'] * 1.6)):y0, :]
    if band.sum() > 200 and above.sum() > 200:
        floor_L = float(np.median(L[int(H * (1 - FLOOR['depth'] * 1.6)):y0, :][above]))
        pale = np.zeros((H, W), np.uint8)
        smooth = ~carpet0[y0:, :]                              # the bare floor is smooth; a lit carpet is not floor end
        pale[y0:, :] = (band & smooth & (L[y0:, :] > floor_L + FLOOR['lighter']) & (C[y0:, :] < FLOOR['C'])).astype(np.uint8)
        pale = cv2.morphologyEx(pale, cv2.MORPH_CLOSE, _k(S * 0.004))
        n, ids, st, _ = cv2.connectedComponentsWithStats(pale, 8)
        seed = np.zeros((H, W), bool)
        for i in range(1, n):
            x, y, w, h, a = st[i]
            if y + h >= H - 2 and w >= W * FLOOR['span']:
                seed |= ids == i
                info['floor'] = info.get('floor', 0) + 1
        if seed.any():                                         # with the tinted parts of the same bare floor
            more = np.zeros((H, W), np.uint8)
            more[y0:, :] = (band & smooth & (L[y0:, :] > floor_L + FLOOR['lighter']) & (C[y0:, :] < FLOOR['grow_C'])).astype(np.uint8)
            n, ids, st, _ = cv2.connectedComponentsWithStats((more > 0).astype(np.uint8) | seed.astype(np.uint8), 8)
            hit = np.unique(ids[seed])
            # with the shadow line under the carpet's edge, which sits right above the bare floor
            end = _grow(np.isin(ids, hit[hit > 0]), S * FLOOR['shadow']) & bg
            out |= end
            find.floor = end                                   # the studio's editors crop the floor's end off
    if not hasattr(find, 'floor') or find.floor.shape != out.shape or not info.get('floor'):
        find.floor = np.zeros(out.shape, bool)
    # 5) what is joined to the black studio and is not the backdrop cloth goes too: the backdrop's own colours are
    #    measured on clean backdrop above the floor; neutral things that are not those colours and not a carpet
    if out.any():
        sample = bg & ~out
        sample[int(H * 0.7):, :] = False
        if sample.sum() > 500:
            q = lambda ch: (float(np.median(ch[sample])), 1.4826 * float(np.median(np.abs(ch[sample] - np.median(ch[sample])))))
            (mL, sL), (ma, sa), (mb, sb), (mC, sC) = q(L), q(lab[..., 1]), q(lab[..., 2]), q(C)
            cloth = (np.abs(L - mL) < 3.5 * sL + 6) & (np.abs(lab[..., 1] - ma) < 3.5 * sa + 4) & (np.abs(lab[..., 2] - mb) < 3.5 * sb + 4)
            if mC > 6:                                     # a coloured cloth: grey gear and black are not it
                cloth &= C > max(2.5, mC - 2.0 * sC - 1.0)
            fineL = L - cv2.GaussianBlur(L, (0, 0), max(1.0, S * IRON['grain']))
            carpet = np.sqrt(cv2.GaussianBlur(fineL * fineL, (0, 0), S * 0.01)) > IRON['carpet']
            dark = (L < GROW['dark_L']) & (C < GROW['dark_C'])        # a dark flag with a little colour in it
            other = bg & ~carpet & (person_small < 0.15) & ((~cloth & (C < GROW['C'])) | dark)
            n, ids, st, _ = cv2.connectedComponentsWithStats((other | out).astype(np.uint8), 8)
            hit = np.unique(ids[out])
            grown = np.isin(ids, hit[hit > 0]) & ~out
            # a grown piece must end at a sharp edge too (a flag ends at the cloth's edge); dark cloth does not
            n2, ids2, st2, _ = cv2.connectedComponentsWithStats(grown.astype(np.uint8), 8)
            for j in range(1, n2):
                if st2[j, 4] < 0.002 * H * W:
                    continue
                piece = ids2 == j
                # judged where the piece meets the cloth itself: a flag ends there at a sharp edge, a shadow fades in
                share = _sharp_share(piece, gmax, cloth & bg & ~out & ~grown & ~carpet & inner)
                # only dark pieces can be cloth in shadow; a lighter one joined to the junk (a lamp's glow, a stand) is junk
                if share is not None and share < EDGE['share'] and VOID['pitch_L'] + 0.2 < float(np.median(L[piece])) <= EDGE['shadow_L']:
                    grown &= ~piece
                    info['shadow'] = info.get('shadow', 0) + 1
            if grown.any():
                out |= grown
                info['joined'] = round(float(grown.mean()), 4)
    # 6) the studio side: black studio along the left or right edge of the frame shows where the backdrop ends. What
    #    is dark and lies beyond that same line, above or below it, is studio too: a dark flag lit by a lamp has the
    #    colour of cloth in shadow, and would stay behind with a hard line where the backdrop ends (117). Only when
    #    that added area itself ends at an edge, so cloth that just gets darker is never taken.
    n, ids, st, _ = cv2.connectedComponentsWithStats(out.astype(np.uint8), 8)
    for i in range(1, n):
        x, y, w, h, a = st[i]
        # only the big black areas, the ones that sink to black; a narrow strip gets copied cloth and stays as found
        if h < SIDE['span'] * H or a < SINK['dark_area'] * H * W or not (x + w >= W - 2 or x <= 2):
            continue
        comp = ids == i
        rows = np.nonzero(comp.any(1))[0]
        beyond = np.zeros((H, W), bool)
        if x + w >= W - 2:
            beyond[:, int(np.percentile(np.argmax(comp[rows], axis=1), SIDE['pct'])):] = True
        else:
            beyond[:, :int(np.percentile(W - 1 - np.argmax(comp[rows][:, ::-1], axis=1), 100 - SIDE['pct'])) + 1] = True
        add = beyond & (L < SIDE['L']) & (person_small < 0.15) & ~out
        add = cv2.morphologyEx(add.astype(np.uint8), cv2.MORPH_OPEN, _k(S * 0.004)) > 0
        n2, ids2, st2, _ = cv2.connectedComponentsWithStats((add | comp).astype(np.uint8), 8)
        hit = np.unique(ids2[comp])
        add &= np.isin(ids2, hit[hit > 0])
        if add.sum() < 0.003 * H * W:
            continue
        ring = (cv2.dilate(add.astype(np.uint8), _k(2)) > 0) & ~add & ~out & bg & inner
        if int(ring.sum()) >= 30 and float((gmax[ring] >= SIDE['step']).mean()) >= SIDE['share']:
            out |= add
            info['side'] = round(info.get('side', 0) + float(add.mean()), 4)
    # black found next to people grows right up to them (a flag behind someone), small gaps between repairs close,
    # and a little more around each, for the soft edge and a stand's own shadow; never into the people
    neutral_dark = (L < VOID['grow_L']) & (C < VOID['C']) & (lab[..., 2] > VOID['b'])
    free = (person_small < 0.15) & (voidish | neutral_dark | out)
    for _ in range(int(S * 0.04) + 1):
        grown = (cv2.dilate(out.astype(np.uint8), _k(1)) > 0) & free
        if (grown == out).all():
            break
        out = grown | out
    out = cv2.morphologyEx(out.astype(np.uint8), cv2.MORPH_CLOSE, _k(S * 0.006)) > 0
    joined = ~_grow(~_grow(out, S * 0.03), S * 0.03)                 # a closing, by distance
    out |= joined & (person_small < 0.15) & ~near
    out = (cv2.dilate(out.astype(np.uint8), _k(S * 0.005)) > 0) & ~(person_small > 0.5)
    info['share'] = round(float(out.mean()), 4)
    return out, info


def _grain(f, ring):
    """The camera grain's strength per channel on clean backdrop (ring)."""
    hp = f - cv2.GaussianBlur(f, (0, 0), 1.0)
    return hp[ring].std(0) if ring.sum() > 200 else np.array([1.5, 1.5, 1.5], np.float32)


def _texture(detail, hole, src_ok, tile):
    """The hole in the detail layer (canvas, carpet, grain) filled with tiles copied from clean backdrop near it, of
    ordinary texture (no edges in them), blended so their seams do not show and their strength stays the same."""
    H, W = hole.shape
    if H < tile or W < tile:
        return np.zeros_like(detail)
    # a tile every half tile, and always one flush with the far edges (else the last strip got no texture: a flat band)
    gy = np.unique(np.append(np.arange(0, H - tile + 1, tile // 2), H - tile))
    gx = np.unique(np.append(np.arange(0, W - tile + 1, tile // 2), W - tile))
    ys, xs = np.meshgrid(gy, gx, indexing='ij')
    ys, xs = ys.ravel(), xs.ravel()
    out = np.zeros_like(detail)
    if len(ys) == 0:
        return out
    io, ih = cv2.integral(src_ok.astype(np.uint8)), cv2.integral(hole.astype(np.uint8))
    box = lambda I: I[ys + tile, xs + tile] - I[ys, xs + tile] - I[ys + tile, xs] + I[ys, xs]
    s_ok, s_h = box(io), box(ih)
    e2 = cv2.integral((detail ** 2).sum(2))
    energy = box(e2) / (tile * tile)
    src = np.nonzero(s_ok >= tile * tile * 0.98)[0]
    if len(src) < 4:
        return out
    lo, hi = np.percentile(energy[src], [15, 75])
    src = src[(energy[src] >= lo) & (energy[src] <= hi)]
    dst = np.nonzero(s_h > 0)[0]
    if len(src) == 0 or len(dst) == 0:
        return out
    win = np.outer(np.hanning(tile + 2)[1:-1], np.hanning(tile + 2)[1:-1]).astype(np.float32)
    acc = np.zeros(hole.shape, np.float32)
    rng = np.random.default_rng(11)
    sy, sx = ys[src].astype(np.float32), xs[src].astype(np.float32)
    for j in dst:
        d = (sy - ys[j]) ** 2 + (sx - xs[j]) ** 2
        near = np.argpartition(d, min(8, len(d) - 1))[:9]
        k = src[near[rng.integers(len(near))]]
        y0, x0, y1, x1 = ys[k], xs[k], ys[j], xs[j]
        out[y1:y1 + tile, x1:x1 + tile] += detail[y0:y0 + tile, x0:x0 + tile] * win[..., None]
        acc[y1:y1 + tile, x1:x1 + tile] += win ** 2
    return out / np.sqrt(np.maximum(acc, 1e-4))[..., None]



def _props(sm, unk):
    """Things in the background that are not backdrop (a coloured stool, a bag, a lamp): far more colourful than the
    backdrop, or far brighter or darker than it. They must not be copied into a repair."""
    lab = cv2.cvtColor(sm.astype(np.float32) / 255.0, cv2.COLOR_RGB2LAB)
    C = np.hypot(lab[..., 1], lab[..., 2])
    ok = ~unk.astype(bool)
    if ok.sum() < 50:
        return np.zeros(unk.shape, bool)
    cref = float(np.percentile(C[ok], 80))
    k = 2 * max(2, int(max(sm.shape[:2]) * 0.04)) + 1
    med = cv2.medianBlur(np.clip(lab[..., 0] * 2.55, 0, 255).astype(np.uint8), k).astype(np.float32) / 2.55
    odd = (C > cref + 10) | (np.abs(lab[..., 0] - med) > 18)
    return (cv2.dilate(odd.astype(np.uint8), _k(2)) > 0) & ok


def _safe(f, painted, hole, people, S, ref=None, redo=None):
    """Each repaired patch must look like backdrop: its mean colour close to the clean backdrop around it (or, with
    ref, to the backdrop it was copied from) and no colour that backdrop does not have. One that does not is painted
    again with redo (a function of the patch mask), or plain from the backdrop around it. Returns (painted, redone)."""
    n, ids, st, _ = cv2.connectedComponentsWithStats(hole.astype(np.uint8), 8)
    redone = 0
    rng = np.random.default_rng(5)

    def lab_of(mask, crop):
        ys, xs = np.nonzero(mask)
        if len(ys) < 500:
            return None
        k = rng.choice(len(ys), min(100000, len(ys)), replace=False)
        return cv2.cvtColor((np.clip(crop[ys[k], xs[k]], 0, 255) / 255.0).astype(np.float32)[None], cv2.COLOR_RGB2LAB)[0]
    for i in range(1, n):
        x, y, w, h, a = st[i]
        m = int(S * 0.06)
        x0, y0, x1, y1 = max(0, x - m), max(0, y - m), min(f.shape[1], x + w + m), min(f.shape[0], y + h + m)
        comp = ids[y0:y1, x0:x1] == i
        ring = _grow(comp, S * 0.02) & ~hole[y0:y1, x0:x1] & ~people[y0:y1, x0:x1]
        if ring.sum() < 100:
            continue
        lr = cv2.cvtColor((np.clip(f[y0:y1, x0:x1], 0, 255) / 255.0).astype(np.float32), cv2.COLOR_RGB2LAB)[ring]
        lp = cv2.cvtColor((np.clip(painted[y0:y1, x0:x1], 0, 255) / 255.0).astype(np.float32), cv2.COLOR_RGB2LAB)[comp]
        cp = np.hypot(lp[:, 1], lp[:, 2])
        ref_lab = lab_of(ref[y0:y1, x0:x1] & _grow(comp, S * 0.05), f[y0:y1, x0:x1]) if ref is not None else None
        if ref_lab is not None:                          # copied from the sampling area: compare with it, near the patch
            cr = np.hypot(ref_lab[:, 1], ref_lab[:, 2])
            bad = float(np.linalg.norm(np.median(lp, 0) - np.median(ref_lab, 0))) > 18 or float(np.percentile(cp, 90)) > float(np.percentile(cr, 99)) + 3
        else:
            cr = np.hypot(lr[:, 1], lr[:, 2])
            bad = float(np.linalg.norm(np.median(lp, 0) - np.median(lr, 0))) > 12 or float(np.percentile(cp, 90)) > float(np.percentile(cr, 95)) + 4
        if bad:
            blk = painted[y0:y1, x0:x1]
            full = np.zeros(hole.shape, bool)
            full[y0:y1, x0:x1] = comp
            again = redo(full) if redo is not None else None
            blk[comp] = again[y0:y1, x0:x1][comp] if again is not None else np.median(f[y0:y1, x0:x1][ring], 0)
            redone += 1
    return painted, redone


def _falloff(sm, unk):
    """A gentle fit (second order over the picture) of the clean backdrop's colour, so a big gap far from clean backdrop
    gets the backdrop's own fall-off towards the edges. Clamped to the clean backdrop's own range. None if too little."""
    ok = ~unk.astype(bool)
    if ok.sum() < 200:
        return None
    h, w = ok.shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    X = np.stack([np.ones_like(xx), xx / w, yy / h, (xx / w) ** 2, (yy / h) ** 2, (xx / w) * (yy / h)], -1)
    A = X[ok]
    out = np.zeros(sm.shape, np.float32)
    f = sm.astype(np.float32)
    for c in range(3):
        y = f[..., c][ok]
        wts = np.ones(len(y))
        for _ in range(3):                                  # robust: clouds and spots count less
            coef = np.linalg.lstsq(A * wts[:, None], y * wts, rcond=None)[0]
            r = y - A @ coef
            s_ = 1.4826 * np.median(np.abs(r)) + 1e-3
            wts = 1.0 / np.maximum(1.0, np.abs(r) / (2.5 * s_))
        lo, hi = np.percentile(y, [2, 98])
        out[..., c] = np.clip(X @ coef, lo, hi)
    return out

def _fill_low(f, hole, people):
    """The smooth part of a repair: the backdrop inpainted at about 300 px from the clean backdrop only, turning into
    a gentle fit of the clean backdrop (its own fall-off towards the edges) away from the edge of the gap."""
    H, W = hole.shape
    S = max(H, W)
    s = 300.0 / S
    sw, sh = max(8, int(W * s)), max(8, int(H * s))
    sm = cv2.resize(np.clip(f, 0, 255).astype(np.uint8), (sw, sh), interpolation=cv2.INTER_AREA)
    unk = cv2.resize((hole | people).astype(np.uint8), (sw, sh), interpolation=cv2.INTER_AREA) > 0
    unk = cv2.dilate((unk | _props(sm, unk)).astype(np.uint8), _k(1))
    low = cv2.inpaint(sm, unk * 255, 4, cv2.INPAINT_TELEA).astype(np.float32)
    fit = _falloff(sm, unk)
    if fit is not None:
        holes = cv2.resize(hole.astype(np.uint8), (sw, sh), interpolation=cv2.INTER_NEAREST)
        d = cv2.distanceTransform(holes, cv2.DIST_L2, 3)
        beta = np.clip(d / max(2.0, max(sw, sh) * 0.04), 0, 1)[..., None]
        low = low * (1 - beta) + fit * beta
    return cv2.resize(cv2.GaussianBlur(low, (0, 0), 1.2), (W, H), interpolation=cv2.INTER_CUBIC)


def _fill_wide(f, hole, person, people):
    """Black strips and flags without PhotoCraft: the smooth part (_fill_low) plus the backdrop's clouds and grain
    from clean tiles nearby."""
    H, W = hole.shape
    S = max(H, W)
    low = _fill_low(f, hole, people)
    fine_blur = cv2.GaussianBlur(f, (0, 0), max(1.0, S * 0.003))
    detail = f - fine_blur
    clouds = fine_blur - cv2.GaussianBlur(f, (0, 0), max(2.0, S * 0.03))
    src_ok = ~_grow(hole | people, S * 0.006)
    tile = int(max(16, min(160, S * 0.025))) // 2 * 2
    big_tile = int(max(32, min(600, S * 0.09))) // 2 * 2
    src_big = ~_grow(hole | people, S * 0.02)
    return low + _texture(clouds, hole, src_big, big_tile) + _texture(detail, hole, src_ok, tile)


def _carpet(f, hole, people):
    """The part of the hole that lies on a carpet (a textured floor): the fine texture of the clean floor right
    around it is carpet strong (IRON['carpet'])."""
    H, W = hole.shape
    S = max(H, W)
    q = max(1, int(S // 1500))
    L = cv2.cvtColor(np.clip(f[::q, ::q], 0, 255).astype(np.uint8), cv2.COLOR_RGB2LAB)[..., 0].astype(np.float32) / 2.55
    hq, pq = hole[::q, ::q], people[::q, ::q]
    sq = max(L.shape)
    fine = L - cv2.GaussianBlur(L, (0, 0), max(1.0, sq * IRON['grain']))
    ok = (~_grow(hq | pq, sq * 0.004)).astype(np.float32)
    # judged from what lies beside the gap at the same height: the carpet's top edge runs across the frame, so a gap
    # on the cloth just above the carpet stays cloth (round about, the carpet below made the whole gap carpet, and
    # carpet was painted up onto the cloth)
    sx, sy = max(2.0, sq * 0.03), max(1.0, sq * 0.003)
    den = np.maximum(cv2.GaussianBlur(ok, (0, 0), sigmaX=sx, sigmaY=sy), 1e-4)
    e = np.sqrt(cv2.GaussianBlur(fine * fine * ok, (0, 0), sigmaX=sx, sigmaY=sy) / den)
    on = cv2.resize((e > IRON['carpet']).astype(np.uint8), (W, H), interpolation=cv2.INTER_NEAREST) > 0
    return hole & on & ~people


def _fill_carpet(f, carpet, hole, people):
    """A carpet repair: the light inpainted from right around the gap, the carpet's own texture copied in tiles from
    clean carpet nearby (never from cloth, people or other repairs)."""
    H, W = carpet.shape
    S = max(H, W)
    m = int(S * 0.04)
    out = f.copy()
    n, ids, st, _ = cv2.connectedComponentsWithStats(carpet.astype(np.uint8), 8)
    blur = max(1.0, S * 0.003)
    for i in range(1, n):
        x, y, w, h, a = st[i]
        x0, y0, x1, y1 = max(0, x - m), max(0, y - m), min(W, x + w + m), min(H, y + h + m)
        fc = f[y0:y1, x0:x1]
        comp = ids[y0:y1, x0:x1] == i
        other = (hole[y0:y1, x0:x1] | people[y0:y1, x0:x1]) & ~comp
        unk = comp | other
        lo = cv2.GaussianBlur(fc, (0, 0), blur)
        t = max(3, int(S * 0.004))
        low = telea_low(np.clip(lo, 0, 255).astype(np.uint8), cv2.dilate(unk.astype(np.uint8), _k(t)) * 255, t).astype(np.float32)
        low = cv2.GaussianBlur(low, (0, 0), blur)
        detail = fc - lo
        src = ~_grow(unk, S * 0.006) & _carpet_here(fc, unk, S)
        tile = int(max(16, min(96, S * 0.02))) // 2 * 2
        tex = _texture(detail, comp, src, tile) if src.sum() > tile * tile * 4 else np.zeros_like(fc)
        blk = out[y0:y1, x0:x1]
        blk[comp] = (low + tex)[comp]
    return out


def _carpet_here(fc, unk, S):
    """Carpet within a window (for choosing texture sources)."""
    L = cv2.cvtColor(np.clip(fc, 0, 255).astype(np.uint8), cv2.COLOR_RGB2LAB)[..., 0].astype(np.float32) / 2.55
    fine = L - cv2.GaussianBlur(L, (0, 0), max(1.0, S * IRON['grain']))
    e = np.sqrt(_nblur(fine * fine, (~unk).astype(np.float32), S * 0.006))
    return e > IRON['carpet']


def _fill_thin(f, hole, comps):
    """Poles, cables, hooks: inpainted at full size from right around them (their own windows, so it stays quick)."""
    out = f.copy()
    H, W = hole.shape
    for x, y, w, h, t in comps:
        m = int(max(8, t * 4))
        x0, y0, x1, y1 = max(0, x - m), max(0, y - m), min(W, x + w + m), min(H, y + h + m)
        crop = np.clip(f[y0:y1, x0:x1], 0, 255).astype(np.uint8)
        hm = hole[y0:y1, x0:x1].astype(np.uint8) * 255
        out[y0:y1, x0:x1] = cv2.inpaint(crop, hm, max(3, int(t)), cv2.INPAINT_TELEA).astype(np.float32)
    return out


def photocraft():
    """PhotoCraft's command line (REDPHOTO_PHOTOCRAFT, else engine/vendor/photocraft/photocraft-cli.exe), or None."""
    p = os.environ.get('REDPHOTO_PHOTOCRAFT') or os.path.join(HERE, 'vendor', 'photocraft', 'photocraft-cli.exe')
    return p if os.path.isfile(p) else None


def _pc_fill(rgb, hole, sample, timeout=300):
    """Content-Aware Fill of hole (bool) through PhotoCraft's headless server, copying only from sample (bool):
    the photo, the sampling area and the fill area go in as pictures, the sampling area is kept as an alpha channel,
    the fill area becomes the selection, and the fill runs on it. Returns the filled picture, or None."""
    cli = photocraft()
    if not cli or not hole.any() or not sample.any():
        return None
    with tempfile.TemporaryDirectory(prefix='redphoto-fill-') as work:
        Image.fromarray(rgb).save(os.path.join(work, 'photo.png'), compress_level=1)
        for name, m in (('sample.png', sample), ('hole.png', hole)):
            Image.fromarray(np.where(m, 255, 0).astype(np.uint8)).convert('RGB').save(os.path.join(work, name), compress_level=1)
        steps = [('doc.open', {'path': 'photo.png'}), ('doc.open', {'path': 'sample.png'}), ('doc.open', {'path': 'hole.png'}),
                 ('doc.select', {'index': 0}),
                 ('engine.execute', {'command': 'select.loadSelection', 'params': {'channel': 'composite', 'document': 1}}),
                 ('engine.execute', {'command': 'select.saveSelection', 'params': {'name': 'sample'}}),
                 ('engine.execute', {'command': 'select.loadSelection', 'params': {'channel': 'composite', 'document': 2}}),
                 ('engine.execute', {'command': 'edit.contentAwareFill', 'params': {'sampling': 'custom', 'channel': 'sample', 'colorAdaptation': 'default', 'output': 'current'}}),
                 ('doc.save', {'path': 'filled.png', 'index': 0})]
        req = ''.join(json.dumps({'id': i + 1, 'method': m, 'params': prm}) + '\n' for i, (m, prm) in enumerate(steps))
        try:
            r = subprocess.run([cli, 'serve', '--automation-read-root', work, '--automation-write-root', work], input=req,
                               capture_output=True, text=True, encoding='utf-8', timeout=timeout,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except Exception:
            return None
        answers = [json.loads(x) for x in r.stdout.splitlines() if x.strip().startswith('{')]
        if len(answers) < len(steps) or any('error' in x or x.get('ok') is False for x in answers):
            return None
        out = os.path.join(work, 'filled.png')
        if not os.path.exists(out):
            return None
        f = np.asarray(Image.open(out).convert('RGB'))
        return f if f.shape == rgb.shape else None


def _fill_sink(rgb, hole, person, seed=7):
    """The studio's way with black studio gaps (Fable 5.2's measured method): a smooth colour field, solved on a small
    grid, that equals the clean cloth at the hole's edge and is as smooth as possible inside; in big dark gaps it sinks
    to the studio's own black with distance. Then the cloth's fine detail mirrored a short way in, and camera-like
    grain. Everything outside the hole and every person pixel stays exactly as it was.
    rgb uint8, hole bool, person 0 to 1. Returns (rgb uint8, dark weight 0 to 1 at full size)."""
    H, W = hole.shape
    S = max(H, W)
    g = SINK['grid']
    lab = cv2.cvtColor(rgb.astype(np.float32) / 255.0, cv2.COLOR_RGB2Lab)
    ppl = person > SINK['person']
    ppl_g = cv2.dilate(ppl.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    unk = hole & ~ppl
    clean = ~hole & ~ppl_g

    def nb(x, m, sig):
        m = m.astype(np.float32)
        w = np.maximum(cv2.GaussianBlur(m, (0, 0), sig), 1e-4)
        return cv2.GaussianBlur(x * (m[..., None] if x.ndim == 3 else m), (0, 0), sig) / (w[..., None] if x.ndim == 3 else w)

    h, w = -(-H // g), -(-W // g)
    area = lambda m: cv2.resize(m.astype(np.float32), (w, h), interpolation=cv2.INTER_AREA)
    cw, uw = area(clean), area(unk)
    cl = np.stack([area(lab[..., i] * clean) for i in range(3)], -1) / np.maximum(cw[..., None], 1e-4)
    U = uw > 0.02
    D = ~U & (cw > 0.5)
    cl_s = nb(cl, D, 2.0)
    n, comp = cv2.connectedComponents(U.astype(np.uint8), connectivity=4)
    Lc = area(lab[..., 0] * unk) / np.maximum(uw, 1e-4)
    labc = np.stack([area(lab[..., i] * unk) for i in range(3)], -1) / np.maximum(uw[..., None], 1e-4)
    scr = np.zeros((h, w), np.float32)
    V = np.zeros((h, w, 3), np.float32)
    dark = np.zeros((h, w), bool)
    gmed = np.median(cl[D], 0) if D.any() else np.array([10.0, 0, 0])
    lam = SINK['lam'] * S / g
    for c in range(1, n):
        m = comp == c
        ring = (cv2.dilate(m.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0) & D
        edgeL = np.median(cl_s[ring][:, 0]) if ring.sum() > 3 else gmed[0]
        if m.mean() > SINK['dark_area'] and edgeL < SINK['dark_edge_L'] and np.median(Lc[m]) < SINK['dark_in_L']:
            v = labc[m]
            V[m] = np.median(v[v[:, 0] <= np.median(v[:, 0])], 0)       # the studio's own black
            scr[m] = 1.0 / lam ** 2
            dark[m] = True
        else:
            scr[m] = 1e-5
            V[m] = np.median(cl_s[ring], 0) if ring.sum() > 3 else gmed
    idx = -np.ones((h, w), np.int64)
    ui = np.flatnonzero(U.ravel())
    idx.ravel()[ui] = np.arange(len(ui))
    yy, xx = np.divmod(ui, w)
    diag = scr.ravel()[ui].astype(np.float64).copy()
    rhs = (scr.ravel()[ui][:, None] * V.reshape(-1, 3)[ui]).astype(np.float64)
    rows, cols, vals = [], [], []
    Dv = cl_s.reshape(-1, 3)
    for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
        y2, x2 = yy + dy, xx + dx
        ok = (y2 >= 0) & (y2 < h) & (x2 >= 0) & (x2 < w)
        j = np.where(ok, y2 * w + x2, 0)
        isU = ok & U.ravel()[j]
        isD = ok & D.ravel()[j]
        diag += isU + isD
        rows.append(np.flatnonzero(isU))
        cols.append(idx.ravel()[j[isU]])
        vals.append(-np.ones(isU.sum()))
        rhs[isD] += Dv[j[isD]]
    F = cl_s.copy()
    if len(ui):
        A = sp.csc_matrix((np.concatenate(vals + [diag]), (np.concatenate(rows + [np.arange(len(ui))]), np.concatenate(cols + [np.arange(len(ui))]))), shape=(len(ui),) * 2)
        lu = splu(A)
        F.reshape(-1, 3)[ui] = np.stack([lu.solve(rhs[:, i]) for i in range(3)], -1)
    known = U | D
    F[~known] = nb(F, known, 3.0)[~known]
    low = cv2.GaussianBlur(cv2.resize(F, (W, H), interpolation=cv2.INTER_CUBIC), (0, 0), g * 0.6)
    darkf = cv2.resize(dark.astype(np.float32), (W, H), interpolation=cv2.INTER_LINEAR)
    # the cloth's own fine detail, mirrored in across the edge and faded out (clipped, so no rail or prop comes in)
    q = 4
    smq = cv2.resize(lab, (W // q, H // q), interpolation=cv2.INTER_AREA)
    cm = cv2.resize(clean.astype(np.float32), (W // q, H // q), interpolation=cv2.INTER_AREA) > 0.99
    base = nb(smq, cm, 0.008 * S / q)
    detail = (lab - cv2.resize(base, (W, H), interpolation=cv2.INTER_LINEAR)) * clean[..., None]
    for i in range(3):
        md = 1.4826 * np.median(np.abs(detail[..., i][clean][::53])) if clean.any() else 1.0
        detail[..., i] = np.clip(detail[..., i], -2.5 * md, 2.5 * md)
    out = lab.copy()
    ys, xs = np.nonzero(unk)
    if len(ys) and clean.any():
        dist, lbl = cv2.distanceTransformWithLabels((~clean).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
        zy, zx = np.nonzero(clean)
        look = np.zeros(lbl.max() + 1, np.int64)
        look[lbl[zy, zx]] = np.arange(len(zy))
        k = look[lbl[ys, xs]]
        ny, nx = zy[k], zx[k]
        sy, sx = 2 * ny - ys, 2 * nx - xs
        ok = (sy >= 0) & (sy < H) & (sx >= 0) & (sx < W)
        sy, sx = np.clip(sy, 0, H - 1), np.clip(sx, 0, W - 1)
        ok &= clean[sy, sx]
        dpt, dk = dist[ys, xs], darkf[ys, xs]
        reach = S * (SINK['detail_dark'] * dk + SINK['detail_cloth'] * (1 - dk))
        fade = np.exp(-dpt / reach) * ok
        px = low[ys, xs] + detail[sy, sx] * fade[:, None]
        # grain like the camera's on the clean cloth, about half of it in the dark part
        hp = lab[..., 0] - cv2.GaussianBlur(lab[..., 0], (0, 0), 1.5)
        gs = 1.4826 * np.median(np.abs(hp[clean][::37]))
        nz = cv2.GaussianBlur(np.random.default_rng(seed).standard_normal((H, W)).astype(np.float32), (0, 0), 0.8)
        nz /= max(1e-6, float(nz.std()))
        amt = gs * (1 - fade) * (1 - (1 - SINK['grain_dark']) * dk) * np.clip(px[:, 0] / 6.0, 0.25, 1)
        px[:, 0] = np.maximum(px[:, 0] + nz[ys, xs] * amt, 0)
        a = np.clip(dpt / 3.0, 0, 1)[:, None]
        out[ys, xs] = lab[ys, xs] * (1 - a) + px * a
    res = np.clip(cv2.cvtColor(out.astype(np.float32), cv2.COLOR_Lab2RGB) * 255 + 0.5, 0, 255).astype(np.uint8)
    res[~unk] = rgb[~unk]
    return res, darkf


def _blend_edge(rgb, dark, person):
    """Where the cloth meets a big black studio fill, the cloth's own edge must not show (Paramount's editors leave
    no trace of where the cloth ended: the light just fades). Across a band on both sides of that line the soft
    light is replaced by a much wider average of the background, so the line's shape (the cloth's silhouette, its
    curled dark fringe) melts into one smooth fall-off; the grain and fine texture stay. People stay exactly as shot.
    rgb uint8, dark bool (the sink fill), person 0 to 1. Returns rgb uint8."""
    H, W = dark.shape
    S = max(H, W)
    q = 4
    sw, sh = max(8, W // q), max(8, H // q)
    lab = cv2.cvtColor(rgb.astype(np.float32) / 255.0, cv2.COLOR_RGB2Lab)
    lq = cv2.resize(lab, (sw, sh), interpolation=cv2.INTER_AREA)
    pq = cv2.resize(person.astype(np.float32), (sw, sh), interpolation=cv2.INTER_AREA)
    dq = cv2.resize(dark.astype(np.uint8), (sw, sh), interpolation=cv2.INTER_NEAREST) > 0
    bg = (pq < 0.1).astype(np.float32)
    wide, fine, reach = SINK['blend'] * S / q, SINK['blend_fine'] * S / q, SINK['blend_band'] * S / q
    delta = _nblur(lq, bg, wide) - _nblur(lq, bg, fine)
    d_out = cv2.distanceTransform((~dq).astype(np.uint8), cv2.DIST_L2, 5)
    d_in = cv2.distanceTransform(dq.astype(np.uint8), cv2.DIST_L2, 5)
    d = np.where(dq, d_in, d_out)
    w = np.exp(-(d / reach) ** 2)
    near = cv2.GaussianBlur((pq > 0.1).astype(np.float32), (0, 0), max(1.0, fine))
    w *= 1 - np.clip(near * 2, 0, 1)                    # fades out towards the people (hair stays as it was)
    w = cv2.GaussianBlur(w.astype(np.float32), (0, 0), max(1.0, fine))
    D = cv2.resize(delta * w[..., None], (W, H), interpolation=cv2.INTER_CUBIC)
    out = np.clip(cv2.cvtColor(lab + D, cv2.COLOR_Lab2RGB) * 255 + 0.5, 0, 255).astype(np.uint8)
    return np.where((person > 0.05)[..., None], rgb, out)


# a repair may only hold the backdrop's own colours (4 Dec 2026: on the studio's new pairs the cut-out sometimes
# missed an edge of clothing and a fill copied it: a white top smeared into black studio, a blue dress repeated, a
# beige patch). Each repaired part is set against the clean backdrop in a ring around it (people left out, grown):
# if more than 'share' of it is brighter or more colourful than nearly all of that ring, it is undone (kept as shot).
SANE = {'grow': 0.012, 'L': 10.0, 'C': 10.0, 'tile': 0.05, 'share': 0.05, 'least': 400, 'pct': 98, 'ring': 0.03,
        'changed': 8}


def _sane(before, after, hole, person):
    """after with every repaired part that brought in colours the backdrop does not have put back as shot. The
    backdrop's colours: the whole photo's clean backdrop (people grown, and the holes, left out), so a sliver of
    clothing the cut-out missed cannot make a smear look normal. A part is judged in tiles; one wrong tile puts the
    whole part back (a hole half painted, half as shot, would look worse than either). Returns (picture, parts back)."""
    H, W = hole.shape
    S = max(H, W)
    clean = ~(_grow(np.asarray(person) > 0.3, S * SANE['grow']) | hole)
    if clean.sum() < 2000:
        return after, 0
    step = max(1, int(np.sqrt(clean.sum() / 200000.0)))
    lab_b = cv2.cvtColor(np.clip(before, 0, 255).astype(np.uint8)[::step, ::step], cv2.COLOR_RGB2LAB).astype(np.float32)
    cl = clean[::step, ::step]
    Lb, Cb = lab_b[..., 0][cl] / 2.55, np.hypot(lab_b[..., 1][cl] - 128, lab_b[..., 2][cl] - 128)
    Lmax, Cmax = np.percentile(Lb, SANE['pct']) + SANE['L'], np.percentile(Cb, SANE['pct']) + SANE['C']
    n, ids, st, _ = cv2.connectedComponentsWithStats(hole.astype(np.uint8), 8)
    out, back = after.copy(), 0
    t = max(16, int(S * SANE['tile']))
    for i in range(1, n):
        x, y, w, h, a = st[i]
        if a < SANE['least']:
            continue
        comp = ids[y:y + h, x:x + w] == i
        lmax, cmax = Lmax, Cmax
        r = int(S * SANE['ring'])                       # the ring right around a small repair, when it says less (a big
        X0, Y0, X1, Y1 = max(0, x - r), max(0, y - r), min(W, x + w + r), min(H, y + h + r)   # one carries the cloth
        ring = _grow(ids[Y0:Y1, X0:X1] == i, r) & clean[Y0:Y1, X0:X1]                        # into black studio)
        if ring.sum() >= 200:
            lr = cv2.cvtColor(np.clip(before[Y0:Y1, X0:X1], 0, 255).astype(np.uint8), cv2.COLOR_RGB2LAB).astype(np.float32)
            lmax = min(lmax, np.percentile(lr[..., 0][ring] / 2.55, 99) + SANE['L'])
            cmax = min(cmax, np.percentile(np.hypot(lr[..., 1][ring] - 128, lr[..., 2][ring] - 128), 99) + SANE['C'])
        lab_a = cv2.cvtColor(np.clip(after[y:y + h, x:x + w], 0, 255).astype(np.uint8), cv2.COLOR_RGB2LAB).astype(np.float32)
        odd = ((lab_a[..., 0] / 2.55 > lmax) | (np.hypot(lab_a[..., 1] - 128, lab_a[..., 2] - 128) > cmax)) & comp
        bad = False
        for ty in range(0, h, t):
            for tx in range(0, w, t):
                c = comp[ty:ty + t, tx:tx + t]
                if c.sum() >= SANE['least'] and odd[ty:ty + t, tx:tx + t].sum() > SANE['share'] * c.sum():
                    bad = True
                    break
            if bad:
                break
        if bad:
            blk = out[y:y + h, x:x + w]
            blk[comp] = before[y:y + h, x:x + w][comp]
            back += 1
    return out, back


def fill(rgb, hole, person):
    """The repair: big black studio gaps the studio's way (_fill_sink), the rest (carpet, gaps inside the cloth, thin
    gear) with the patch fill (_fill_patch), which carries real texture. rgb uint8, hole bool, person 0 to 1. A part
    that brought in colours the backdrop around it does not have is put back as shot (_sane, fill.back)."""
    pp = np.clip(person, 0, 1).astype(np.float32)
    sink, darkf = _fill_sink(rgb, hole, pp)
    dark = hole & _grow(darkf > 0.5, SINK['grid'] * 3)     # right up to the people (the grid stops a cell short)
    other = hole & ~dark
    out = np.where(dark[..., None], sink, rgb)
    if dark.any() and SINK['blend'] > 0:
        out = _blend_edge(out, dark, pp)
    fill.dark = dark
    fill.how, fill.redone = 'sink' if dark.any() else 'none', 0
    if other.any():
        out = _fill_patch(out, other, person)
        fill.how = ('sink+' if dark.any() else '') + _fill_patch.how
        fill.redone = getattr(_fill_patch, 'redone', 0)
    out, fill.back = _sane(rgb, out, hole, person)
    return out


def _fill_patch(rgb, hole, person):
    """Paints the hole (bool, full size) with the backdrop carried on, then puts the camera's grain back on it.
    rgb uint8, person 0 to 1 (full size)."""
    H, W = rgb.shape[:2]
    S = max(H, W)
    f = rgb.astype(np.float32)
    pp = np.clip(person, 0, 1).astype(np.float32)
    people = pp > 0.35
    dt = cv2.distanceTransform(hole.astype(np.uint8), cv2.DIST_L2, 3)
    n, ids, st, _ = cv2.connectedComponentsWithStats(hole.astype(np.uint8), 8)
    wide = np.zeros((H, W), bool)
    thin = np.zeros((H, W), bool)
    thin_boxes = []
    for i in range(1, n):
        x, y, w, h, a = st[i]
        comp = ids[y:y + h, x:x + w] == i
        t = 2.0 * float(dt[y:y + h, x:x + w][comp].max())
        if t < S * 0.012:
            thin[y:y + h, x:x + w] |= comp
            thin_boxes.append((x, y, w, h, t))
        else:
            wide[y:y + h, x:x + w] |= comp
    painted = None
    if photocraft():
        # the repair reaches a little into the cloth, so the cloth's own edge is rebuilt too (never into people),
        # and copies come only from the backdrop near the gap
        big = _grow(hole, S * PC['reach']) & (pp < 0.35)
        keep_out = _grow(pp > 0.2, S * 0.008)
        dist = cv2.distanceTransform((~big).astype(np.uint8), cv2.DIST_L2, 5)
        sample = ~keep_out & (dist > S * 0.004) & (dist <= S * PC['near'])
        pc = _pc_fill(rgb, big, sample)
        if pc is not None:
            # PhotoCraft gives the texture (real pieces of the backdrop); the overall light and colour come from our
            # own smooth fill, which follows the backdrop's fall-off to the edges (copies alone carry the middle's
            # brightness out to the dark edge)
            pc = pc.astype(np.float32)
            if PC['light'] > 0:
                sig = max(2.0, S * PC['light'])
                low_pc = cv2.GaussianBlur(pc, (0, 0), sig)
                low_ours = _fill_low(f, big, people)
                low_ours = np.where(big[..., None], low_ours, f)
                low_ours = cv2.GaussianBlur(low_ours, (0, 0), sig)
                painted = np.where(big[..., None], pc - low_pc + low_ours, f)
            else:                                          # the copied cloth as it is, clouds and all
                painted = np.where(big[..., None], pc, f)
            hole = big
            _fill_patch.how = 'photocraft'
            # a patch that came out wrong is painted again by our own fill, never with a flat colour
            painted, redone = _safe(f, painted, hole, people, S, ref=sample, redo=lambda m: _fill_wide(f, m, pp, people))
    if painted is None:
        _fill_patch.how = 'own'
        painted = f.copy()
        if wide.any():
            painted = np.where(wide[..., None], _fill_wide(f, wide, pp, people), painted)
        if thin.any():
            painted = np.where(thin[..., None], _fill_thin(painted, thin, thin_boxes), painted)
    if _fill_patch.how != 'photocraft':
        painted, redone = _safe(f, painted, hole, people, S)
    # on a carpet the copied cloth comes out as a flat smear: a cable or stand foot there is rebuilt from the carpet
    # around it, its light from right beside it and its texture from clean carpet tiles nearby
    carpet = _carpet(f, hole, people)
    if carpet.any():
        painted = np.where(carpet[..., None], _fill_carpet(f, carpet, hole, people), painted)
        _fill_patch.carpet = int(carpet.sum())
    _fill_patch.redone = redone
    # the camera's grain on the paint, as strong as on the clean backdrop next to it
    ring = _grow(hole, S * 0.02) & ~hole & ~people
    want = _grain(f, ring)
    have = _grain(painted, hole & ~people)
    add = np.sqrt(np.maximum(want ** 2 - have ** 2, 0)).astype(np.float32)
    noise = cv2.GaussianBlur(np.random.default_rng(13).normal(0, 1, f.shape).astype(np.float32), (0, 0), 0.5) * 1.6
    painted += noise * add[None, None, :]
    m = cv2.GaussianBlur(cv2.dilate(hole.astype(np.uint8), _k(S * 0.0008)).astype(np.float32), (0, 0), max(1.0, S * 0.0008))
    m = (np.clip(m * 1.15, 0, 1) * np.clip((0.9 - pp) / 0.6, 0, 1))[..., None]      # nothing at all on the people
    return np.clip(f * (1 - m) + painted * m + 0.5, 0, 255).astype(np.uint8)



def creases(rgb, wb):
    """Where the cloth has creases: thin, long lines a little lighter or darker than the cloth around them (0 to 1,
    full size). Only these are ironed; the studio's editors leave the rest of the cloth exactly as shot (measured on
    their pairs: clean backdrops come back unchanged). Chairs, props and anything not cloth coloured stay out."""
    H, W = rgb.shape[:2]
    S = max(H, W)
    s = 1500.0 / S
    sw, sh = max(8, int(W * s)), max(8, int(H * s))
    sm = cv2.resize(rgb, (sw, sh), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
    lab = cv2.cvtColor(sm, cv2.COLOR_RGB2LAB)
    ok = cv2.resize(wb, (sw, sh), interpolation=cv2.INTER_AREA) > 0.99
    if ok.sum() < 2000:
        return np.zeros((H, W), np.float32)
    okf = ok.astype(np.float32)
    nbl = lambda x, sig: cv2.GaussianBlur(x * (okf[..., None] if x.ndim == 3 else okf), (0, 0), sig) / np.maximum(
        cv2.GaussianBlur(okf, (0, 0), sig), 1e-3)[(..., None) if x.ndim == 3 else ...]
    big = nbl(lab, 1500 * IRON['clouds'])
    d = nbl(lab[..., 0], 1.2) - big[..., 0]
    cloth = ok & (np.linalg.norm(lab - big, axis=2) < CREASE['cloth'])      # close to the cloth's own soft colour
    cloth &= ~_grow(~cloth, CREASE['away'])           # and well away from anything that is not (a chair, the people)
    fine = lab[..., 0] - cv2.GaussianBlur(lab[..., 0], (0, 0), 1.5)
    cloth &= np.sqrt(cv2.GaussianBlur(fine * fine, (0, 0), 15)) < IRON['carpet']   # not a carpet
    if cloth.sum() < 2000:
        return np.zeros((H, W), np.float32)
    n = 1.4826 * float(np.median(np.abs(d[cloth])))
    strong = cloth & (np.abs(d) > max(CREASE['step'], CREASE['noise'] * n))
    weak = cloth & (np.abs(d) > max(CREASE['step'] * 0.5, CREASE['noise'] * 0.5 * n))
    num, ids, st, _ = cv2.connectedComponentsWithStats(strong.astype(np.uint8), 8)
    seed = np.zeros((sh, sw), bool)
    for i in range(1, num):
        x, y, w, h, a = st[i]
        length = float(np.hypot(w, h))
        if length >= 1500 * CREASE['length'] and a / length <= CREASE['thick']:
            seed |= ids == i
    if not seed.any():
        return np.zeros((H, W), np.float32)
    num, ids, st, _ = cv2.connectedComponentsWithStats((weak | seed).astype(np.uint8), 8)   # each crease to its faint ends
    hit = np.unique(ids[seed])
    line = np.isin(ids, hit[hit > 0])
    for i in hit[hit > 0]:
        if st[i, 4] / max(1.0, float(np.hypot(st[i, 2], st[i, 3]))) > CREASE['thick'] * 2:
            line &= ~((ids == i) & ~seed)                                   # the faint part must stay a line
    m = cv2.GaussianBlur(cv2.dilate(line.astype(np.uint8), _k(CREASE['grow'])).astype(np.float32), (0, 0), 3.0)
    return cv2.resize(np.clip(m * 1.3, 0, 1), (W, H), interpolation=cv2.INTER_LINEAR)


def iron(rgb, person, strength=1.0, skip=None):
    """Irons the backdrop: creases, folds and small marks on the cloth smoothed away (the band between the camera
    grain and the painted clouds), while its clouds, light and grain stay. A textured floor (carpet) keeps its
    texture, and the people with a margin for their hair are not touched at all. rgb uint8, person 0 to 1."""
    H, W = rgb.shape[:2]
    S = max(H, W)
    f = rgb.astype(np.float32)
    keep = _grow(np.clip(person, 0, 1) > 0.1, S * IRON['margin'])
    wb = (~keep).astype(np.float32)
    if wb.mean() < 0.02:
        return rgb

    def nb(x, sig):                                       # blur over the backdrop only, worked out small for speed
        q = max(1.0, sig / 6.0)
        sw, sh = max(4, int(W / q)), max(4, int(H / q))
        xs = cv2.resize(x * wb[..., None], (sw, sh), interpolation=cv2.INTER_AREA)
        ws = cv2.resize(wb, (sw, sh), interpolation=cv2.INTER_AREA)
        xs = cv2.GaussianBlur(xs, (0, 0), sig / q) / np.maximum(cv2.GaussianBlur(ws, (0, 0), sig / q), 1e-3)[..., None]
        return cv2.resize(xs, (W, H), interpolation=cv2.INTER_LINEAR)

    g2 = nb(f, S * IRON['clouds'])
    L = cv2.cvtColor(np.clip(f, 0, 255) / 255.0, cv2.COLOR_RGB2LAB)[..., 0]
    fineL = L - cv2.GaussianBlur(L, (0, 0), max(1.0, S * IRON['grain']))
    e = np.sqrt(cv2.GaussianBlur(fineL * fineL, (0, 0), S * 0.01))
    w = np.clip((IRON['carpet'] - e) / (IRON['carpet'] - IRON['wall']), 0, 1)
    w *= np.clip(cv2.GaussianBlur(wb, (0, 0), S * 0.004) * 2.0 - 1.0, 0, 1)
    w *= strength
    w *= creases(rgb, wb)                                 # only the creases, the cloth around them stays as shot
    if w.max() < 0.05:
        return rgb
    if skip is not None:
        w *= 1 - cv2.GaussianBlur(skip.astype(np.float32), (0, 0), S * 0.004)
    # the cloth's own grain (a robust measure, so a crease line does not count), put back as fine noise
    hp = f - cv2.GaussianBlur(f, (0, 0), 1.0)
    cloth = (wb > 0.5) & (e < IRON['wall'])
    sd = (np.median(np.abs(hp[cloth]), 0) * 1.4826) if cloth.sum() > 500 else np.array([1.2, 1.2, 1.2], np.float32)
    noise = cv2.GaussianBlur(np.random.default_rng(17).normal(0, 1, f.shape).astype(np.float32), (0, 0), 0.5) * 1.6
    out = f * (1 - w[..., None]) + (g2 + noise * sd[None, None, :]) * w[..., None]
    return np.clip(out + 0.5, 0, 255).astype(np.uint8)

def _nblur(x, w, sig):
    """A blur over the area w only, so what is outside it never bleeds in."""
    d = np.maximum(cv2.GaussianBlur(w, (0, 0), sig), 1e-4)
    if x.ndim == 3:
        return cv2.GaussianBlur(x * w[..., None], (0, 0), sig) / d[..., None]
    return cv2.GaussianBlur(x * w, (0, 0), sig) / d


def _valleys(L, ok):
    """How deep a long, upright, dark valley runs through each point of the cloth's soft light, as a share of the
    cloth's own brightness there. L: L* with the grain out, ok: 1.0 on clean cloth. Returns (depth, lean in degrees:
    how far the valley leans from upright, positive when its top is to the left)."""
    h, w = L.shape
    wk = float(max(h, w))
    along = wk * FOLD['along']
    pad = int(np.ceil(2.5 * along))
    ext = L * ok + _nblur(L, ok, wk * 0.02) * (1 - ok)
    base = _nblur(L, ok, wk * FOLD['wide'])
    big = np.pad(ext, pad, mode='reflect', reflect_type='odd')          # a ramp at the frame's edge stays a ramp
    okb = np.pad(ok, pad, mode='constant', constant_values=1.0)
    size = big.shape[::-1]
    c0 = (size[0] / 2.0, size[1] / 2.0)
    best = np.zeros((h, w), np.float32)
    lean = np.zeros((h, w), np.float32)
    for a in FOLD['angles']:
        M = cv2.getRotationMatrix2D(c0, -a, 1.0)                        # the fold stands upright in the turned picture
        Mi = cv2.invertAffineTransform(M)
        rb = cv2.warpAffine(big, M, size, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        ro = cv2.warpAffine(okb, M, size, flags=cv2.INTER_LINEAR, borderValue=1.0)
        for sf in FOLD['across']:
            s = wk * sf
            near = cv2.erode(ro, np.ones((1, int(s * 1.5) | 1), np.uint8))   # cloth on both sides of the valley
            g = cv2.GaussianBlur(rb, (0, 0), sigmaX=s, sigmaY=2.0)
            cur = (np.roll(g, 1, 1) + np.roll(g, -1, 1) - 2 * g) * near
            num = cv2.GaussianBlur(cur, (0, 0), sigmaX=1.5, sigmaY=along)
            den = cv2.GaussianBlur(near, (0, 0), sigmaX=1.5, sigmaY=along)
            r = np.where(den > 0.5, num / np.maximum(den, 1e-3), 0).astype(np.float32)
            r = cv2.warpAffine(r, Mi, size, flags=cv2.INTER_LINEAR)[pad:pad + h, pad:pad + w] * s * s / (base + FOLD['floor'])
            take = r > best
            best[take] = r[take]
            lean[take] = a
    return best * ok, lean


def _membrane(F, U, D):
    """The smoothest surface over the cells U that meets the known cells D at their edge (every other cell is a
    wall, and the frame's edge is free). F: h x w x c float32, read on D. Returns F with U solved."""
    h, w = U.shape
    ui = np.flatnonzero(U.ravel())
    if not len(ui):
        return F
    idx = -np.ones(h * w, np.int64)
    idx[ui] = np.arange(len(ui))
    yy, xx = np.divmod(ui, w)
    Fv = F.reshape(h * w, -1).astype(np.float64)
    diag = np.full(len(ui), 1e-6)                          # a cell with no known cloth in reach keeps what it had
    rhs = Fv[ui] * 1e-6
    rows, cols, vals = [], [], []
    Uf, Df = U.ravel(), D.ravel()
    for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
        y2, x2 = yy + dy, xx + dx
        inb = (y2 >= 0) & (y2 < h) & (x2 >= 0) & (x2 < w)
        j = np.where(inb, y2 * w + x2, 0)
        isU, isD = inb & Uf[j], inb & Df[j]
        diag += isU + isD
        r = np.flatnonzero(isU)
        rows.append(r)
        cols.append(idx[j[isU]])
        vals.append(-np.ones(len(r)))
        rhs[isD] += Fv[j[isD]]
    n = len(ui)
    A = sp.csc_matrix((np.concatenate(vals + [diag]), (np.concatenate(rows + [np.arange(n)]), np.concatenate(cols + [np.arange(n)]))), shape=(n, n))
    lu = splu(A)
    out = F.copy()
    out.reshape(h * w, -1)[ui] = np.stack([lu.solve(rhs[:, i]) for i in range(rhs.shape[1])], -1)
    return out


def _trend(F, D, sig, ridge=0.05):
    """The cloth's own soft slope carried on: at every cell a plane fitted to the known cells D around it (weights
    falling off over sig cells), read at the cell. So the fall-off towards the frame's edge goes on as a ramp where
    the cloth on one side is missing. Kept between the darkest and the lightest known cloth within 8 sig.
    F: h x w x c float32. Returns the same shape."""
    h, w = D.shape
    Df = D.astype(np.float64)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    b = lambda a: cv2.GaussianBlur(a, (0, 0), sig)
    S0, Sx, Sy = b(Df), b(Df * xx), b(Df * yy)
    Sxx, Sxy, Syy = b(Df * xx * xx), b(Df * xx * yy), b(Df * yy * yy)
    a0 = np.maximum(S0, 1e-9)
    m10, m01 = Sx - xx * S0, Sy - yy * S0                   # the moments about each cell itself
    m20 = Sxx - 2 * xx * Sx + xx * xx * S0
    m11 = Sxy - xx * Sy - yy * Sx + xx * yy * S0
    m02 = Syy - 2 * yy * Sy + yy * yy * S0
    lam = ridge * a0 * sig * sig                            # with little cloth in reach the slope leans to level
    A = np.stack([np.stack([a0, m10, m01], -1), np.stack([m10, m20 + lam, m11], -1), np.stack([m01, m11, m02 + lam], -1)], -2)
    k = np.ones((int(sig * 16) | 1, int(sig * 16) | 1), np.uint8)
    out = np.zeros(F.shape, np.float32)
    for c in range(F.shape[2]):
        f = F[..., c].astype(np.float64) * Df
        F0, Fx, Fy = b(f), b(f * xx), b(f * yy)
        rhs = np.stack([F0, Fx - xx * F0, Fy - yy * F0], -1)
        t = np.linalg.solve(A, rhs[..., None])[..., 0, 0]
        lo = cv2.erode(np.where(D, F[..., c], 1e9).astype(np.float32), k)
        hi = cv2.dilate(np.where(D, F[..., c], -1e9).astype(np.float32), k)
        out[..., c] = np.where(hi > -1e8, np.clip(t, lo, np.maximum(hi, lo)), F[..., c])
    return out


def folds(rgb, person, skip=None):
    """Takes the hanging folds out of the cloth, the way the studio's editors do (measured on their edit of 859: a
    dark valley 5 percent of the long side wide and 6 L* deep in a dim corner, which they filled into a smooth
    gradient, leaving everything beside it as shot). Only the cloth's soft light changes, and only inside the fold: it
    is rebuilt from the cloth on both sides, the fall-off towards the frame's edge carried on where the fold runs
    out of the frame. Grain, clouds, props and people stay. rgb uint8, person 0 to 1, skip: places already
    repainted. Returns rgb; folds.found lists every candidate and whether it was taken."""
    folds.found = []
    folds.share = 0.0
    H, W = rgb.shape[:2]
    S = max(H, W)
    s = WORK / S
    wk = float(WORK)
    sw, sh = max(8, int(round(W * s))), max(8, int(round(H * s)))
    wb = (~_grow(np.clip(person, 0, 1) > 0.1, S * IRON['margin'])).astype(np.float32)
    if skip is not None:
        wb = wb * (1 - (np.asarray(skip) > 0.5))
    sm = cv2.resize(rgb, (sw, sh), interpolation=cv2.INTER_AREA).astype(np.float32)
    ok = cv2.resize(wb, (sw, sh), interpolation=cv2.INTER_AREA) > 0.99
    if ok.sum() < 2000:
        return rgb
    lab = cv2.cvtColor(sm / 255.0, cv2.COLOR_RGB2LAB)
    fine = lab[..., 0] - cv2.GaussianBlur(lab[..., 0], (0, 0), 1.5)
    ok &= np.sqrt(cv2.GaussianBlur(fine * fine, (0, 0), 15)) < IRON['carpet']          # not a carpet
    if ok.sum() < 2000:
        return rgb
    okf = ok.astype(np.float32)
    low = _nblur(sm, okf, wk * 0.004)
    lowlab = _nblur(lab, okf, wk * 0.004)
    lowL = lowlab[..., 0]
    gy, gx = np.gradient(cv2.GaussianBlur(lab[..., 0], (0, 0), 1.5))
    steep = np.hypot(gx, gy)
    V, lean = _valleys(lowL, okf)
    num, ids, st, _ = cv2.connectedComponentsWithStats(((V > FOLD['depth']) & ok).astype(np.uint8), 8)
    hard = np.zeros((sh, sw), bool)
    for i in range(1, num):
        x, y, w, h, a = st[i]
        if np.hypot(w, h) < wk * FOLD['length'] * 0.8:
            continue
        full = ids == i
        ys, xs = np.nonzero(full)
        pts = np.stack([xs, ys], 1).astype(np.float32)
        ev = np.linalg.eigvalsh(np.cov((pts - pts.mean(0)).T))
        length, slim = 4 * float(np.sqrt(ev[1])), float(np.sqrt(ev[1] / max(ev[0], 1e-6)))
        peak = float(V[full].max())
        ring = _grow(full, wk * 0.025) & ~_grow(full, wk * 0.008) & ok          # the cloth beside it
        around = _grow(full, wk * FOLD['grow']) & ok
        lit = float(np.percentile(lowL[ring], 75)) if ring.sum() > 20 else 0.0
        tint = float(np.linalg.norm(lowlab[full][:, 1:].mean(0) - lowlab[ring][:, 1:].mean(0))) if ring.sum() > 20 else 99.0
        black = float(lowL[full].mean())
        edge = float(np.percentile(steep[around], 95))
        good = (length >= wk * FOLD['length'] and slim >= FOLD['slim'] and peak >= FOLD['peak'] and lit >= FOLD['lit']
                and black >= FOLD['black'] and edge <= FOLD['edge'] and tint <= FOLD['tint'])
        folds.found.append(dict(box=(int(x), int(y), int(x + w), int(y + h)), length=length, slim=slim, peak=peak, lit=lit,
                                L=black, edge=edge, tint=tint, taken=bool(good)))
        if not good:
            continue
        t = np.radians(float(np.median(lean[full])))
        r = int(wk * FOLD['reach'])
        k = np.zeros((2 * r + 1, 2 * r + 1), np.uint8)
        cv2.line(k, (int(round(r - r * np.sin(t))), 0), (int(round(r + r * np.sin(t))), 2 * r), 1, 1)   # past its ends
        hard |= _grow(cv2.dilate(full.astype(np.uint8), k) > 0, wk * FOLD['grow'])
    hard &= ok
    if not hard.any():
        return rgb
    g = FOLD['grid']
    hg, wg = -(-sh // g), -(-sw // g)
    area = lambda m: cv2.resize(m.astype(np.float32), (wg, hg), interpolation=cv2.INTER_AREA)
    src = ok & ~hard
    cw = area(src)
    U = area(hard) > 0.02
    D = ~U & (cw > 0.5)
    known = np.stack([area(low[..., i] * src) for i in range(3)], -1) / np.maximum(cw[..., None], 1e-4)
    Fg = np.where(D[..., None], known, np.stack([area(low[..., i]) for i in range(3)], -1)).astype(np.float32)
    T = _trend(Fg, D, wk * FOLD['trend'] / g)              # the cloth's slope carried across, then the rest made to meet
    Fg = T + _membrane(Fg - T, U, D)
    new = cv2.GaussianBlur(cv2.resize(Fg, (sw, sh), interpolation=cv2.INTER_CUBIC), (0, 0), g * 0.6)
    soft = np.clip(cv2.GaussianBlur(hard.astype(np.float32), (0, 0), wk * 0.006) * 1.5, 0, 1) * cv2.GaussianBlur(okf, (0, 0), 2.0)
    delta = cv2.resize((new - low) * soft[..., None], (W, H), interpolation=cv2.INTER_LINEAR)
    folds.share = float(hard.mean())
    return np.clip(rgb.astype(np.float32) + delta + 0.5, 0, 255).astype(np.uint8)


def room(rgb, person):
    """Is this a real room rather than a studio backdrop? In a real room nothing is painted out, cropped or ironed:
    the pillars, skirting and doors behind the people are part of the place and stay exactly as shot (only the tone
    and the face retouch run). Returns (room, number of straight upright edges found)."""
    H, W = rgb.shape[:2]
    s = WORK / max(H, W)
    sw, sh = max(8, int(round(W * s))), max(8, int(round(H * s)))
    sm = cv2.resize(rgb, (sw, sh), interpolation=cv2.INTER_AREA).astype(np.float32)
    ps = cv2.resize(person.astype(np.float32), (sw, sh), interpolation=cv2.INTER_AREA)
    L = cv2.cvtColor(sm / 255.0, cv2.COLOR_RGB2LAB)[..., 0]
    ok = cv2.dilate((ps > 0.2).astype(np.uint8), np.ones((15, 15), np.uint8)) == 0
    g = cv2.Sobel(cv2.GaussianBlur(L, (0, 0), 1.5), cv2.CV_32F, 1, 0, ksize=3) / 8
    b1, b2 = (int(round(v * sw)) for v in ROOM['band'])
    best = np.zeros(sw, np.float32)
    for t in np.linspace(-ROOM['tilt'], ROOM['tilt'], 11):
        M = np.float32([[1, t, -t * sh / 2], [0, 1, 0]])
        gs = cv2.warpAffine(g, M, (sw, sh), flags=cv2.INTER_LINEAR, borderValue=0)
        Ls = cv2.warpAffine(L, M, (sw, sh), flags=cv2.INTER_LINEAR, borderValue=0)
        os_ = cv2.warpAffine(ok.astype(np.uint8), M, (sw, sh), flags=cv2.INTER_NEAREST, borderValue=0) > 0
        n = os_.sum(0)
        m = (gs * os_).sum(0) / np.maximum(n, 1)
        agree = ((np.sign(gs) == np.sign(m)[None]) & (np.abs(gs) > 1.0) & os_).sum(0) / np.maximum(n, 1)
        sc = np.abs(m) * agree * (n > ROOM['run'] * sh)
        # a step between two surfaces: the bands either side differ (a thin stand or rail is the same on both sides)
        col = (Ls * os_).sum(0) / np.maximum(n, 1)
        cs = np.concatenate([[0.0], np.cumsum(col)])
        xs = np.arange(sw)

        def band(lo, hi):
            a_, b_ = np.clip(xs + lo, 0, sw - 1), np.clip(xs + hi, 0, sw - 1)
            return (cs[b_ + 1] - cs[a_]) / (b_ - a_ + 1)
        right, left = band(b1, b2), band(-b2, -b1)
        # ... and both sides are lit surfaces: where cloth ends at the black studio, one side is black, and that is
        # a studio however straight the cloth hangs
        sc = sc * (np.abs(right - left) >= ROOM['step']) * (np.minimum(right, left) >= ROOM['lit'])
        best = np.maximum(best, sc)
    edges = []
    for x in np.argsort(-best):
        if best[x] < ROOM['strength']:
            break
        if all(abs(int(x) - y) > ROOM['apart'] * sw for y in edges):
            edges.append(int(x))
    room.strength = round(float(best.max()), 2)
    return len(edges) >= ROOM['edges'], len(edges)


def plain_wall(rgb, person):
    """Is the backdrop a plain wall (no painted clouds)? Decided once for the whole photo from its median texture,
    which thin marks barely move. Returns (plain, score)."""
    H, W = rgb.shape[:2]
    s = 1500.0 / max(H, W)
    sm = cv2.resize(rgb, (int(W * s), int(H * s)), interpolation=cv2.INTER_AREA).astype(np.float32)
    ps = cv2.resize(person.astype(np.float32), (sm.shape[1], sm.shape[0]), interpolation=cv2.INTER_AREA)
    L = cv2.cvtColor(sm / 255.0, cv2.COLOR_RGB2LAB)[..., 0]
    bg = ~_grow(ps > 0.1, 1500 * 0.02)
    wall = bg & (L > 20)
    if wall.sum() < 1000:
        return False, 9.0
    # a plain studio wall is light and covers the background (measured: 94 to 100 percent of it, middle L* 46 to 67;
    # the painted backdrops at most 44 percent and 34), and it is smooth
    light = float(wall.sum() / max(1, bg.sum()))
    bw = wall.astype(np.float32)
    lo = _nblur(L, bw, 1500 * 0.005) - _nblur(L, bw, 1500 * 0.03)
    score = float(np.median(np.abs(lo[wall])))
    plain = score < WALL['plain'] and light >= WALL['light'] and float(np.median(L[wall])) >= WALL['level']
    return plain, round(score, 2)


def smooth_wall(rgb, person):
    """A plain studio wall the way the studio leaves it: one smooth surface. The wall is rebuilt from its own clean
    parts (marks such as rails, hooks, cables, screws and dust do not count), the camera's grain is put back, and the
    change fades in away from the people so no line shows where it starts. Near people (hair) it stays as it is."""
    H, W = rgb.shape[:2]
    S = max(H, W)
    f = rgb.astype(np.float32)
    s = 1500.0 / S
    sw, sh = int(W * s), int(H * s)
    sm = cv2.resize(f, (sw, sh), interpolation=cv2.INTER_AREA)
    ps = cv2.resize(person.astype(np.float32), (sw, sh), interpolation=cv2.INTER_AREA)
    L = cv2.cvtColor(sm / 255.0, cv2.COLOR_RGB2LAB)[..., 0]
    dp = cv2.distanceTransform((~(ps > 0.1)).astype(np.uint8), cv2.DIST_L2, 5)
    wall = (dp > 1500 * WALL['hair']) & (L > 20)
    if wall.sum() < 1000:
        return rgb
    bw = wall.astype(np.float32)
    fine = L - _nblur(L, bw, 1500 * 0.006)
    noise = 1.4826 * float(np.median(np.abs(fine[wall])))
    marks = _grow(wall & (np.abs(fine) > max(WALL['step'], WALL['noise'] * noise)), 6)
    clean_ = wall & ~marks
    sig = 1500 * WALL['surface']
    surf = _nblur(sm, clean_.astype(np.float32), sig)
    Ls = cv2.cvtColor(np.clip(surf, 0, 255) / 255.0, cv2.COLOR_RGB2LAB)[..., 0]
    clean2 = clean_ & (np.abs(L - Ls) < max(1.5, 4.0 * noise))     # a second pass without what still stands out
    if clean2.sum() < 1000:
        return rgb
    surf_s = _nblur(sm, clean2.astype(np.float32), sig)
    # things in front of the wall stay: whatever differs clearly from the wall and is thick (a chair, a stool, a
    # table, the floor), or touches the people, with all its thin parts (a chair's legs). Only thin, free-standing
    # marks (rails, hooks, cables, screws, dust) are taken away.
    dev = np.linalg.norm(cv2.cvtColor(sm / 255.0, cv2.COLOR_RGB2LAB) - cv2.cvtColor(np.clip(surf_s, 0, 255) / 255.0, cv2.COLOR_RGB2LAB), axis=2)
    nonwall = (dp > 1500 * WALL['hair']) & (dev > WALL['object'])
    thick = cv2.morphologyEx(nonwall.astype(np.uint8), cv2.MORPH_OPEN, _k(1500 * WALL['thick'])) > 0
    n_, ids_, _st, _c = cv2.connectedComponentsWithStats(nonwall.astype(np.uint8), 8)
    keep_ids = set(np.unique(ids_[thick]).tolist()) | set(np.unique(ids_[nonwall & (dp <= 1500 * (WALL['hair'] + 0.004))]).tolist())
    keep_ids.discard(0)
    objects = np.isin(ids_, list(keep_ids)) if keep_ids else np.zeros(nonwall.shape, bool)
    protect = cv2.GaussianBlur(_grow(objects, 1500 * 0.008).astype(np.float32), (0, 0), 1500 * 0.003)
    thin = (marks | (nonwall & wall)) & ~_grow(objects, 1500 * 0.008)
    smooth_wall.kept = int(len(keep_ids))
    if not thin.any():
        return rgb
    around = np.clip(cv2.GaussianBlur(_grow(thin, 1500 * WALL['around']).astype(np.float32), (0, 0), 1500 * WALL['around'] * 0.4) * 1.2, 0, 1)
    surf = cv2.resize(surf_s, (W, H), interpolation=cv2.INTER_CUBIC)
    hp = f - cv2.GaussianBlur(f, (0, 0), 1.0)
    cb = cv2.resize(clean2.astype(np.uint8), (W, H), interpolation=cv2.INTER_NEAREST) > 0
    sd = (np.median(np.abs(hp[cb]), 0) * 1.4826).astype(np.float32)
    grain = cv2.GaussianBlur(np.random.default_rng(5).normal(0, 1, f.shape).astype(np.float32), (0, 0), 0.6) * 1.9
    new = surf + grain * sd[None, None, :]
    ramp = np.clip((dp - 1500 * WALL['start']) / (1500 * WALL['fade']), 0, 1)
    ramp = ramp * ramp * (3 - 2 * ramp)
    soft = cv2.GaussianBlur(((L > 20) & (dp > 1500 * WALL['hair'])).astype(np.float32), (0, 0), 1500 * 0.004)
    w = cv2.resize((ramp * np.clip((soft - 0.5) * 2.2 + 0.5, 0, 1) * (1 - np.clip(protect * 1.5, 0, 1)) * around).astype(np.float32), (W, H), interpolation=cv2.INTER_LINEAR)
    w *= 1 - np.clip(person.astype(np.float32) * 4, 0, 1)
    out = np.clip(f * (1 - w[..., None]) + new * w[..., None] + 0.5, 0, 255).astype(np.uint8)
    return np.where((person > 0.5)[..., None], rgb, out)


def where_people(person, face_list=None):
    """Where the people sit left to right (CENTRE): (left, right, centre) in columns of person's frame, or None."""
    H, W = person.shape[:2]
    cols = np.nonzero((person > 0.5).sum(0) >= CENTRE['col'] * H)[0]
    if not len(cols):
        return None
    l, r = int(cols[0]), int(cols[-1])
    c = (l + r) / 2.0
    if face_list:
        f0 = min(f['x'] for f in face_list) * W
        f1 = max(f['x'] + f['w'] for f in face_list) * W
        c = (1 - CENTRE['face']) * c + CENTRE['face'] * (f0 + f1) / 2.0
    return l, r, c


def centre(person, face_list=None):
    """The people centred left to right by trimming the wider side (CENTRE). person 0 to 1 in the picture's frame,
    faces 0 to 1 of it. Returns (x0, y0, x1, y1) or None when they are centred already or cannot be moved."""
    H, W = person.shape[:2]
    at = where_people(person, face_list)
    if at is None:
        return None
    l, r, c = at
    if abs(c / W - 0.5) < CENTRE['off']:
        return None
    m = CENTRE['margin'] * W
    if c < W / 2:                                   # people left of centre: the right side is trimmed
        x0, x1 = 0, max(2 * c, r + m, W * (1 - CENTRE['max']))
    else:
        x0, x1 = min(2 * c - W, l - m, W * CENTRE['max']), W
    x0, x1 = int(round(max(0, x0))), int(round(min(W, x1)))
    if x1 - x0 > W * 0.99:                          # under 1 percent: not worth a crop
        return None
    return (x0, 0, x1, H)


def centre_shift(person, face_list=None):
    """Paramount's centring (4 Dec 2026, measured on the studio's 112 pairs): the frame keeps its size and shape and
    moves towards the people, up to CENTRE['shift'] of the width; the side that moves past the camera's edge is painted
    with the backdrop and as much is left out on the other side. Never when it would cut into anyone. Returns the
    move in pixels (positive: the picture moves right and a strip is painted on the left), or 0."""
    H, W = person.shape[:2]
    at = where_people(person, face_list)
    if at is None:
        return 0
    l, r, c = at
    o = c / W - 0.5
    if abs(o) < CENTRE['off']:
        return 0
    dx = float(np.clip(-o * W * CENTRE['amount'], -CENTRE['shift'] * W, CENTRE['shift'] * W))
    m = CENTRE['margin'] * W
    dx = min(dx, W - m - r) if dx > 0 else max(dx, -(l - m))     # the side left out must hold nobody
    if abs(dx) < CENTRE['least'] * W or (dx > 0) != (o < 0):
        return 0
    if (dx > 0 and l < CENTRE['edge'] * W) or (dx < 0 and r > W - CENTRE['edge'] * W):
        return 0                                    # someone runs off that side: no backdrop beside a cut-off body
    return int(round(dx))


def shift(rgb, person, dx):
    """The picture moved dx to the side in the same frame; the strip it leaves is painted like any other gap (black
    studio sinks dark, cloth and carpet carried on). Returns (picture, person, strip)."""
    H, W = person.shape[:2]
    out, pm, hole = np.zeros_like(rgb), np.zeros_like(person), np.zeros((H, W), bool)
    if dx > 0:
        out[:, dx:], pm[:, dx:], hole[:, :dx] = rgb[:, :W - dx], person[:, :W - dx], True
    else:
        d = -dx
        out[:, :W - d], pm[:, :W - d], hole[:, W - d:] = rgb[:, d:], person[:, d:], True
    # the strip starts as the edge it carries on (so nothing black leaks into a fill that reads it)
    if dx > 0:
        out[:, :dx] = out[:, dx:dx + 1]
    else:
        out[:, W + dx:] = out[:, W + dx - 1:W + dx]
    painted = fill(out, hole, pm)
    if getattr(fill, 'back', 0):                    # the strip could not be painted cleanly: not moved at all
        return None
    return painted, pm, hole


def reframe(rgb, person, face_list=None):
    """The crop Paramount's editors make before anything is painted: the same frame shape, at most 14 percent
    smaller, moved towards the people, so junk at the edges (black studio, stands, the floor's end) falls outside.
    Never into the people: they stay at least REFRAME['margin'] from every side, and a side the people already touch
    is not moved. Only when it takes away at least REFRAME['gain'] of the junk; of the crops that do, the one that
    also leaves the people nearest the centre (CENTRE weight). Returns (x0, y0, x1, y1) or None."""
    H, W = rgb.shape[:2]
    s = 400.0 / max(H, W)
    sw, sh = max(8, int(round(W * s))), max(8, int(round(H * s)))
    small = cv2.resize(rgb, (sw, sh), interpolation=cv2.INTER_AREA)
    ps = cv2.resize(person.astype(np.float32), (sw, sh), interpolation=cv2.INTER_AREA)
    s1 = WORK / max(H, W)
    big_s = cv2.resize(rgb, (int(round(W * s1)), int(round(H * s1))), interpolation=cv2.INTER_AREA)
    big_p = cv2.resize(person.astype(np.float32), (big_s.shape[1], big_s.shape[0]), interpolation=cv2.INTER_AREA)
    plain, _ = plain_wall(rgb, person)
    if plain:
        return None                            # a plain wall is always rebuilt cleanly: nothing needs cutting away
    find(big_s, big_p, plain=plain)
    # only the clear junk decides the crop (not dark cloth grown onto it), and the floor's end, which Paramount's
    # editors crop off rather than paint over
    junk_big = find.primary | find.floor
    junk = cv2.resize(junk_big.astype(np.uint8), (sw, sh), interpolation=cv2.INTER_AREA) > 0
    total = float(junk.sum())
    if total < 0.01 * sw * sh:
        return None
    P = ps > 0.5
    if not P.any():
        return None
    ys, xs = np.nonzero(P)
    m = REFRAME['margin'] * max(sw, sh)
    touch = {'l': xs.min() <= 1, 'r': xs.max() >= sw - 2, 't': ys.min() <= 1, 'b': ys.max() >= sh - 2}
    I = cv2.integral(junk.astype(np.uint8))
    at = where_people(ps, face_list)
    pc = at[2] if at else sw / 2.0
    off = lambda x0, cw: CENTRE['weight'] * abs((pc - x0) / cw - 0.5)
    best = (total / (sw * sh) + off(0, sw), 1.0, 0, 0)
    sc = 1.0 - REFRAME['step']
    while sc >= REFRAME['min_scale'] - 1e-6:
        cw, ch = int(round(sw * sc)), int(round(sh * sc))
        lo_x, hi_x = (0 if touch['l'] else 0), (sw - cw)
        if touch['l']:
            hi_x = 0
        if touch['r']:
            lo_x = sw - cw
        lo_x, hi_x = max(lo_x, int(np.ceil(xs.max() + m - cw)) if not touch['r'] else lo_x), min(hi_x, int(np.floor(xs.min() - m)) if not touch['l'] else hi_x)
        lo_y, hi_y = 0, sh - ch
        if touch['t']:
            hi_y = 0
        if touch['b']:
            lo_y = sh - ch
        lo_y, hi_y = max(lo_y, int(np.ceil(ys.max() + m - ch)) if not touch['b'] else lo_y), min(hi_y, int(np.floor(ys.min() - m)) if not touch['t'] else hi_y)
        if lo_x <= hi_x and lo_y <= hi_y:
            for y0 in range(lo_y, hi_y + 1, 2):
                for x0 in range(lo_x, hi_x + 1, 2):
                    inside = I[y0 + ch, x0 + cw] - I[y0, x0 + cw] - I[y0 + ch, x0] + I[y0, x0]
                    if (total - inside) < REFRAME['gain'] * total:     # not enough junk gone to be worth it
                        continue
                    cost = inside / (sw * sh) + REFRAME['cost'] * (1 - sc) + off(x0, cw)
                    if cost < best[0] - 1e-9:
                        best = (cost, sc, x0, y0)
        sc -= REFRAME['step']
    cost, sc, x0, y0 = best
    if sc >= 1.0:
        return None
    cw, ch = int(round(sw * sc)), int(round(sh * sc))
    inside = I[y0 + ch, x0 + cw] - I[y0, x0 + cw] - I[y0 + ch, x0] + I[y0, x0]
    if (total - inside) < REFRAME['gain'] * total:
        return None
    X0, Y0 = int(round(x0 / s)), int(round(y0 / s))
    CW, CH = int(round(W * sc)), int(round(H * sc))
    X0, Y0 = min(max(0, X0), W - CW), min(max(0, Y0), H - CH)
    return (X0, Y0, X0 + CW, Y0 + CH)


def clean(rgb, person):
    """Finds and paints out the gaps and gear. rgb uint8 (full size), person 0 to 1 (full size). Returns (rgb, info)."""
    H, W = rgb.shape[:2]
    s = WORK / max(H, W)
    if s < 1:
        sw, sh = int(round(W * s)), int(round(H * s))
        small = cv2.resize(rgb, (sw, sh), interpolation=cv2.INTER_AREA)
        ps = cv2.resize(person.astype(np.float32), (sw, sh), interpolation=cv2.INTER_AREA)
    else:
        small, ps = rgb, person.astype(np.float32)
    plain, score = plain_wall(rgb, person)
    hole, info = find(small, ps, plain=plain)
    out = rgb
    if hole.any():
        if hole.shape != (H, W):
            hole = cv2.resize(hole.astype(np.uint8), (W, H), interpolation=cv2.INTER_NEAREST) > 0
        out = fill(rgb, hole, person)
        info['redone'] = int(getattr(fill, 'redone', 0))
        info['fill'] = getattr(fill, 'how', 'own')
    out = np.where((np.clip(person, 0, 1) > 0.5)[..., None], rgb, out)   # people exactly as they were shot
    info['wall'] = 'plain' if plain else 'painted'
    if plain:
        out = smooth_wall(out, person)
        info['smoothed'] = True
        info['kept'] = int(getattr(smooth_wall, 'kept', 0))
    else:
        dark = getattr(fill, 'dark', None) if hole.any() else None
        out = folds(out, person, skip=dark)                               # the hanging folds first, then the creases
        info['folds'] = sum(1 for f in folds.found if f['taken'])
        out = iron(out, person, skip=dark)
        info['ironed'] = True
    changed = np.abs(out.astype(np.int16) - rgb.astype(np.int16)).max(2) > SANE['changed']
    if changed.any():                               # every repair, whichever step made it: only the backdrop's colours
        changed = _grow(changed, max(2, max(changed.shape) * 0.002))
        out, info['put_back'] = _sane(rgb, out, changed, person)
    return out, info
