"""Face retouch inside each face the face finder found, on a skin mask made from that person's own skin colour (so it
suits every skin tone): small red spots and pimples, even tone, lighter under eyes, less shine, a little sparkle in the
eyes, and skin smoothing that keeps the skin's fine grain (like frequency separation in Photoshop), so skin looks
softer, not plastic. Moles, birthmarks, freckles and scars are never removed: only small spots that are redder than the
skin around them. Also: level the eyes (passports).
"""
import math

import cv2
import numpy as np


def _odd(v):
    v = int(round(v))
    return max(3, v + (1 - v % 2))


def geometry(f, W, H):
    x, y, w, h = f['x'] * W, f['y'] * H, f['w'] * W, f['h'] * H
    pts = f.get('pts') or {}
    eyes = f.get('eyes') or []
    if len(eyes) == 2:
        e1, e2 = [(p[0] * W, p[1] * H) for p in eyes]
    else:
        e1, e2 = (x + 0.32 * w, y + 0.4 * h), (x + 0.68 * w, y + 0.4 * h)
    if e1[0] > e2[0]:
        e1, e2 = e2, e1
    nose = (pts['nose'][0] * W, pts['nose'][1] * H) if pts.get('nose') else (x + 0.5 * w, y + 0.6 * h)
    if pts.get('mouth'):
        m1, m2 = [(p[0] * W, p[1] * H) for p in pts['mouth']]
    else:
        m1, m2 = (x + 0.36 * w, y + 0.8 * h), (x + 0.64 * w, y + 0.8 * h)
    if m1[0] > m2[0]:
        m1, m2 = m2, m1
    ed = max(4.0, math.dist(e1, e2))
    return {'box': (x, y, w, h), 'e1': e1, 'e2': e2, 'nose': nose, 'm1': m1, 'm2': m2, 'ed': ed}


def ellipse(shape, c, axes, angle=0.0, blur=0.0):
    m = np.zeros(shape, np.float32)
    cv2.ellipse(m, (int(c[0]), int(c[1])), (max(1, int(axes[0])), max(1, int(axes[1]))), angle, 0, 360, 1.0, -1)
    if blur > 0:
        m = cv2.GaussianBlur(m, (0, 0), blur)
    return m


# Above the forehead the skin work fades out: full up to GUARD[0], none from GUARD[1] (heights above the eye line in
# face units, about one eye distance each). A bald head, receding temples or a parting keep their own skin, shine and
# thin hair, the way the studio leaves them; the studio's light lift still reaches them, so the head stays one tone.
GUARD = (0.8, 1.15)
# Smoothing takes away soft unevenness only: detail stronger than this (RGB levels from the smooth skin) fades out of
# it, so a hair strand, a mole, a scar or the edge of a brow keeps its own contrast.
KEEP_DETAIL = 18.0


def scalp_guard(shape, g, ox=0, oy=0):
    """1 over the face, fading to 0 above the forehead (see GUARD)."""
    H, W = shape
    mx, my = (g['e1'][0] + g['e2'][0]) / 2 - ox, (g['e1'][1] + g['e2'][1]) / 2 - oy
    cx, cy = (g['m1'][0] + g['m2'][0]) / 2 - ox, (g['m1'][1] + g['m2'][1]) / 2 - oy
    ux, uy = mx - cx, my - cy                           # up the face: from the mouth to the eyes
    n = math.hypot(ux, uy)
    ux, uy = (ux / n, uy / n) if n >= 1 else (0.0, -1.0)
    S = max(g['ed'], 0.36 * g['box'][3])
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    u = ((xx - mx) * ux + (yy - my) * uy) / S
    t = np.clip((GUARD[1] - u) / (GUARD[1] - GUARD[0]), 0, 1)
    return (t * t * (3 - 2 * t)).astype(np.float32)


def masks(roi_lab, g, ox, oy, neck=False, guard=False):
    """Skin mask (0 to 1) for one face from its own skin colour, with the eyes, brows, mouth and nostrils kept out.
    guard: fade it all out above the forehead (for the retouch, glow and fairness; not for the studio's light lift)."""
    H, W = roi_lab.shape[:2]
    x, y, w, h = g['box']
    sh = (H, W)
    tilt = math.degrees(math.atan2(g['e2'][1] - g['e1'][1], g['e2'][0] - g['e1'][0]))
    face = ellipse(sh, (x + w / 2 - ox, y + h * 0.5 - oy), (w * 0.72, h * 0.8), tilt)
    if neck:                                            # the neck below the chin gets the same light
        face = np.maximum(face, ellipse(sh, (x + w / 2 - ox, y + h * 1.15 - oy), (w * 0.5, h * 0.45), tilt))
    ed = g['ed']
    eyes = np.zeros(sh, np.float32)
    brows = np.zeros(sh, np.float32)
    cheek = np.zeros(sh, np.float32)
    for e in (g['e1'], g['e2']):
        eyes = np.maximum(eyes, ellipse(sh, (e[0] - ox, e[1] - oy), (ed * 0.30, ed * 0.17), tilt))
        brows = np.maximum(brows, ellipse(sh, (e[0] - ox, e[1] - oy - ed * 0.28), (ed * 0.36, ed * 0.12), tilt))
        cheek = np.maximum(cheek, ellipse(sh, (e[0] - ox, e[1] - oy + ed * 0.55), (ed * 0.22, ed * 0.16), tilt))
    mc = ((g['m1'][0] + g['m2'][0]) / 2 - ox, (g['m1'][1] + g['m2'][1]) / 2 - oy)
    mw = max(6.0, math.dist(g['m1'], g['m2']))
    mouth = ellipse(sh, mc, (mw * 0.62, mw * 0.34), tilt)
    nostrils = ellipse(sh, (g['nose'][0] - ox, g['nose'][1] - oy + ed * 0.1), (ed * 0.34, ed * 0.14), tilt)
    sel = (cheek > 0.5) & (face > 0.5)
    L, A, B = (roi_lab[..., i].astype(np.float32) for i in range(3))
    if sel.sum() < 30:
        sel = face > 0.5
    mL, mA, mB = float(np.median(L[sel])), float(np.median(A[sel])), float(np.median(B[sel]))
    tone = np.exp(-(((A - mA) / 11.0) ** 2 + ((B - mB) / 13.0) ** 2)) * (L > mL * 0.42)
    keepout = (1 - eyes) * (1 - brows) * (1 - mouth) * (1 - nostrils)
    skin = (face * tone * keepout > 0.4).astype(np.uint8)
    # for smoothing: only what really has the skin's colour (jewellery, lips and hair stay sharp)
    pure = cv2.GaussianBlur(skin.astype(np.float32) * face * keepout, (0, 0), max(1.0, ed * 0.02))
    kk = _odd(ed * 0.18)                                # spots do not match the skin colour: close their holes
    skin = cv2.morphologyEx(skin, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kk, kk))).astype(np.float32)
    skin = cv2.GaussianBlur(skin * face * keepout, (0, 0), max(1.0, ed * 0.03))
    tone_all = cv2.GaussianBlur((face * tone > 0.35).astype(np.float32), (0, 0), max(1.0, ed * 0.08))
    # spots are only taken from the inner face (cheeks, forehead, chin): never near the ears (earrings), never the
    # bindi between and above the brows, never a nose pin beside the nostrils
    inner = ellipse(sh, (x + w / 2 - ox, y + h * 0.52 - oy), (w * 0.42, h * 0.55), tilt)
    mid = ((g['e1'][0] + g['e2'][0]) / 2 - ox, (g['e1'][1] + g['e2'][1]) / 2 - oy)
    bindi = ellipse(sh, (mid[0], mid[1] - ed * 0.55), (ed * 0.32, ed * 0.62), tilt)
    nosepin = ellipse(sh, (g['nose'][0] - ox, g['nose'][1] - oy + ed * 0.05), (ed * 0.55, ed * 0.24), tilt)
    spot_zone = inner * (1 - bindi) * (1 - nosepin)
    if guard:
        gm = scalp_guard(sh, g, ox, oy)
        skin, pure, tone_all, spot_zone = skin * gm, pure * gm, tone_all * gm, spot_zone * gm
    return {'skin': np.clip(skin, 0, 1), 'pure': np.clip(pure, 0, 1), 'skin_soft': np.clip(tone_all, 0, 1), 'spot_zone': spot_zone,
            'eyes': eyes, 'tilt': tilt, 'med': (mL, mA, mB)}


def _blemishes(roi, lab, mk, ed, amount):
    s = ed / 60.0
    k = min(255, _odd(ed * 0.26 + 5))
    L, A = lab[..., 0], lab[..., 1]
    bgL = cv2.medianBlur(L, k).astype(np.float32)
    bgA = cv2.medianBlur(A, k).astype(np.float32)
    dL = bgL - L.astype(np.float32)
    dA = A.astype(np.float32) - bgA
    cand = (dA > 9.0 - 5.0 * amount) & (dL > -(10 + 14 * amount)) & (mk['skin'] > 0.55) & (mk['spot_zone'] > 0.5)
    m = cv2.morphologyEx(cand.astype(np.uint8) * 255, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    n, ids, stats, _ = cv2.connectedComponentsWithStats(m, 8)
    keep = np.zeros_like(m)
    amin, amax = max(2.0, (ed * 0.012) ** 2), (ed * 0.13) ** 2 * (1.0 + amount)
    found = 0
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if amin <= area <= amax and max(w, h) <= 3.2 * max(1, min(w, h)) + 2:
            keep[ids == i] = 255
            found += 1
    if not found:
        return roi, 0
    keep = cv2.dilate(keep, np.ones((3, 3), np.uint8), iterations=max(1, int(round(1.2 * s))))
    healed = cv2.cvtColor(cv2.inpaint(cv2.cvtColor(roi, cv2.COLOR_RGB2BGR), keep, max(3, int(3 * s)), cv2.INPAINT_TELEA), cv2.COLOR_BGR2RGB).astype(np.float32)
    f32 = roi.astype(np.float32)
    hp = f32 - cv2.GaussianBlur(f32, (0, 0), max(1.0, 1.2 * s))
    sk = mk['skin'] > 0.6
    grain = hp[sk].std(axis=0) if sk.sum() > 50 else np.array([2.0, 2.0, 2.0])
    healed += np.random.default_rng(7).normal(0, 1, healed.shape).astype(np.float32) * grain * 0.8
    w8 = np.clip(cv2.GaussianBlur(keep.astype(np.float32) / 255.0, (0, 0), max(0.8, 0.6 * s)) * 1.35, 0, 1)[..., None] * min(1.0, 0.7 + amount * 0.3)
    return np.clip(f32 * (1 - w8) + healed * w8, 0, 255).astype(np.uint8), found


def _smooth(roi, skin, ed, amount):
    """Softens the skin's mid tones (lines, blotches) and puts the fine grain back on top, so pores stay. Strong detail
    (a hair strand, a mole, a scar) is left as it is (KEEP_DETAIL)."""
    f = roi.astype(np.float32)
    fine_sigma = max(0.8, ed / 85.0)
    low = cv2.GaussianBlur(f, (0, 0), fine_sigma)
    fine = f - low
    d = int(max(5, min(31, ed / 5)))
    base = cv2.bilateralFilter(roi, d, 22 + 18 * amount, d * 1.2).astype(np.float32)
    base = cv2.GaussianBlur(base, (0, 0), max(1.0, ed / 40.0))
    away = (low - base) + fine * (0.05 + 0.25 * amount)    # what the smoothing takes away
    mag = cv2.GaussianBlur(np.sqrt(((f - base) ** 2).mean(axis=2)), (0, 0), max(0.8, fine_sigma * 0.6))
    away *= (1.0 / (1.0 + (mag / KEEP_DETAIL) ** 6))[..., None]
    w = (skin * min(1.0, amount * 1.6))[..., None]
    return np.clip(f - away * w, 0, 255).astype(np.uint8)


def apply_faces(rgb, face_list, amounts):
    """amounts: blemish, redness, under_eye, shine, eyes, smooth (0 to about 1). Works on up to 12 faces."""
    amt = lambda k: float(amounts.get(k, 0) or 0)
    if not face_list or not any(amt(k) > 0.01 for k in ('blemish', 'redness', 'under_eye', 'shine', 'eyes', 'smooth')):
        return rgb, 0
    H, W = rgb.shape[:2]
    out = rgb.copy()
    spots = 0
    for f in face_list[:12]:
        g = geometry(f, W, H)
        x, y, w, h = g['box']
        pad = 0.45
        x0, y0 = int(max(0, x - w * pad)), int(max(0, y - h * pad))
        x1, y1 = int(min(W, x + w * (1 + pad))), int(min(H, y + h * (1 + pad)))
        if x1 - x0 < 24 or y1 - y0 < 24 or g['ed'] < 12:
            continue
        roi = out[y0:y1, x0:x1].copy()
        lab = cv2.cvtColor(roi, cv2.COLOR_RGB2LAB)
        mk = masks(lab, g, x0, y0, guard=True)
        ed = g['ed']
        if amt('blemish') > 0.01:
            roi, n = _blemishes(roi, lab, mk, ed, amt('blemish'))
            spots += n
            lab = cv2.cvtColor(roi, cv2.COLOR_RGB2LAB)
        Lf = lab.astype(np.float32)
        mL, mA, mB = mk['med']
        skin = mk['skin']
        if amt('redness') > 0.01:
            over = np.clip(Lf[..., 1] - mA, 0, None)
            Lf[..., 1] -= over * skin * amt('redness') * 0.65
        if amt('under_eye') > 0.01:
            m = np.zeros(skin.shape, np.float32)
            for e in (g['e1'], g['e2']):
                m = np.maximum(m, ellipse(skin.shape, (e[0] - x0, e[1] - y0 + ed * 0.27), (ed * 0.30, ed * 0.13), mk['tilt'], blur=ed * 0.06))
            m *= np.clip(skin * 1.6, 0, 1)
            lift = np.clip(mL - Lf[..., 0], 0, None)
            Lf[..., 0] += lift * m * amt('under_eye') * 0.75
            Lf[..., 1] += (mA - Lf[..., 1]) * m * amt('under_eye') * 0.4
            Lf[..., 2] += (mB - Lf[..., 2]) * m * amt('under_eye') * 0.4
        if amt('shine') > 0.01:
            hi = np.clip((Lf[..., 0] - (mL + 18)) / 45.0, 0, 1)
            Lf[..., 0] -= hi * (Lf[..., 0] - (mL + 12)).clip(0) * skin * amt('shine') * 0.7
        if amt('eyes') > 0.01:
            m = np.zeros(skin.shape, np.float32)
            for e in (g['e1'], g['e2']):
                m = np.maximum(m, ellipse(skin.shape, (e[0] - x0, e[1] - y0), (ed * 0.22, ed * 0.11), mk['tilt'], blur=ed * 0.03))
            Lc = Lf[..., 0]
            Lf[..., 0] = Lc + (Lc - cv2.GaussianBlur(Lc, (0, 0), max(1.0, ed * 0.04))) * m * amt('eyes') * 0.9 + m * amt('eyes') * 4
        roi = cv2.cvtColor(np.clip(Lf, 0, 255).astype(np.uint8), cv2.COLOR_LAB2RGB)
        if amt('smooth') > 0.01:
            roi = _smooth(roi, mk['pure'], ed, amt('smooth'))
        edge = np.ones(roi.shape[:2], np.float32)
        bw = max(2, int(min(roi.shape[:2]) * 0.04))
        edge[:bw, :] = edge[-bw:, :] = 0
        edge[:, :bw] = edge[:, -bw:] = 0
        edge = cv2.GaussianBlur(edge, (0, 0), bw / 2)[..., None]
        out[y0:y1, x0:x1] = np.clip(out[y0:y1, x0:x1].astype(np.float32) * (1 - edge) + roi.astype(np.float32) * edge, 0, 255).astype(np.uint8)
    return out, spots


def skin_light_mask(rgb, face_list, guard=False):
    """A soft mask (0 to 1, full picture) over each face's skin and neck, for lifting the light on faces.
    guard: fade it out above the forehead (fairness and glow); the studio's light lift goes without."""
    H, W = rgb.shape[:2]
    total = np.zeros((H, W), np.float32)
    for f in face_list[:16]:
        g = geometry(f, W, H)
        x, y, w, h = g['box']
        pad = 0.6
        x0, y0 = int(max(0, x - w * pad)), int(max(0, y - h * pad))
        x1, y1 = int(min(W, x + w * (1 + pad))), int(min(H, y + h * (1 + pad * 1.4)))
        if x1 - x0 < 12 or y1 - y0 < 12:
            continue
        lab = cv2.cvtColor(rgb[y0:y1, x0:x1], cv2.COLOR_RGB2LAB)
        mk = masks(lab, g, x0, y0, neck=True)
        m = cv2.GaussianBlur(mk['skin_soft'], (0, 0), max(1.5, g['ed'] * 0.12))
        if guard:
            m *= scalp_guard(m.shape, g, x0, y0)
        total[y0:y1, x0:x1] = np.maximum(total[y0:y1, x0:x1], m)
    return total


def eye_angle(f, W, H):
    g = geometry(f, W, H)
    (x1, y1), (x2, y2) = g['e1'], g['e2']
    return math.degrees(math.atan2(y2 - y1, x2 - x1))


def straighten(im, face_list, find_faces):
    """Turns the picture so the main face's eyes are level, filling the turned corners from the picture's edge."""
    from PIL import Image
    if not face_list:
        return im, 0.0
    W, H = im.size
    ang = eye_angle(face_list[0], W, H)
    if abs(ang) < 0.5 or abs(ang) > 12:
        return im, 0.0
    a = np.asarray(im)
    M = cv2.getRotationMatrix2D((W / 2, H / 2), ang, 1.0)
    out = cv2.warpAffine(a, M, (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    return Image.fromarray(out), ang
