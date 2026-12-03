"""Face retouching: spots and pimples, even skin tone, under eyes, shine, teeth, eyes, red eye, and passport fixes
(level eyes, plain white background).

Everything works inside each face found by the face finder, on a skin mask made from that person's own skin colour,
so it suits every skin tone. Spot removal only takes small red spots (pimples, irritation) by default: moles,
birthmarks, freckles and scars stay unless "dark marks" is turned on as well. Amounts go from 0 (off) to about 1.
"""
import math

import cv2
import numpy as np

KEYS = ('blemish', 'dark_spots', 'redness', 'under_eye', 'shine', 'teeth', 'eyes', 'red_eye')


def _odd(v):
    v = int(round(v))
    return max(3, v + (1 - v % 2))


def _geometry(f, W, H):
    """Pixel positions for one face: box, eyes, nose, mouth corners (estimated when the finder gave none)."""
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


def eye_angle(f, W, H):
    g = _geometry(f, W, H)
    (x1, y1), (x2, y2) = g['e1'], g['e2']
    return math.degrees(math.atan2(y2 - y1, x2 - x1))


def _ellipse(shape, c, axes, angle=0.0, blur=0.0):
    m = np.zeros(shape, np.float32)
    cv2.ellipse(m, (int(c[0]), int(c[1])), (max(1, int(axes[0])), max(1, int(axes[1]))), angle, 0, 360, 1.0, -1)
    if blur > 0:
        m = cv2.GaussianBlur(m, (0, 0), blur)
    return m


def _masks(roi_lab, g, ox, oy):
    """Skin mask (0 to 1) for one face from its own skin colour, plus the eye and mouth areas."""
    H, W = roi_lab.shape[:2]
    x, y, w, h = g['box']
    sh = (H, W)
    tilt = math.degrees(math.atan2(g['e2'][1] - g['e1'][1], g['e2'][0] - g['e1'][0]))
    # a turned face reaches past the finder's box on the far side; skin colour keeps hair and backdrop out
    face = _ellipse(sh, (x + w / 2 - ox, y + h * 0.5 - oy), (w * 0.72, h * 0.8), tilt)
    ed = g['ed']
    eyes = np.zeros(sh, np.float32)
    for e in (g['e1'], g['e2']):
        eyes = np.maximum(eyes, _ellipse(sh, (e[0] - ox, e[1] - oy), (ed * 0.30, ed * 0.17), tilt))
    brows = np.zeros(sh, np.float32)
    for e in (g['e1'], g['e2']):
        brows = np.maximum(brows, _ellipse(sh, (e[0] - ox, e[1] - oy - ed * 0.28), (ed * 0.36, ed * 0.12), tilt))
    mc = ((g['m1'][0] + g['m2'][0]) / 2 - ox, (g['m1'][1] + g['m2'][1]) / 2 - oy)
    mw = max(6.0, math.dist(g['m1'], g['m2']))
    mouth = _ellipse(sh, mc, (mw * 0.62, mw * 0.34), tilt)
    nose = (g['nose'][0] - ox, g['nose'][1] - oy)
    nostrils = _ellipse(sh, (nose[0], nose[1] + ed * 0.1), (ed * 0.34, ed * 0.14), tilt)
    # cheeks give this person's skin colour
    cheek = np.zeros(sh, np.float32)
    for e in (g['e1'], g['e2']):
        cheek = np.maximum(cheek, _ellipse(sh, (e[0] - ox, e[1] - oy + ed * 0.55), (ed * 0.22, ed * 0.16), tilt))
    sel = (cheek > 0.5) & (face > 0.5)
    L, A, B = roi_lab[..., 0].astype(np.float32), roi_lab[..., 1].astype(np.float32), roi_lab[..., 2].astype(np.float32)
    if sel.sum() < 30:
        sel = face > 0.5
    mL, mA, mB = float(np.median(L[sel])), float(np.median(A[sel])), float(np.median(B[sel]))
    tone = np.exp(-(((A - mA) / 11.0) ** 2 + ((B - mB) / 13.0) ** 2)) * (L > mL * 0.42)
    keepout = (1 - eyes) * (1 - brows) * (1 - mouth) * (1 - nostrils)
    skin = (face * tone * keepout > 0.4).astype(np.uint8)
    # spots and pimples do not match the skin colour themselves: close the small holes they leave in the mask
    kk = _odd(ed * 0.18)
    skin = cv2.morphologyEx(skin, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kk, kk))).astype(np.float32)
    skin = cv2.GaussianBlur(skin * face * keepout, (0, 0), max(1.0, ed * 0.03))
    return {'skin': np.clip(skin, 0, 1), 'eyes': eyes, 'mouth': mouth, 'mc': mc, 'mw': mw, 'tilt': tilt, 'med': (mL, mA, mB)}


def _blemishes(roi, lab, mk, ed, amount, dark):
    """Finds small spots that are redder (or, with dark on, darker) than the skin around them and paints them out
    from the skin next to them."""
    s = ed / 60.0                                        # about 1 at a face 60 px between the eyes
    k = min(255, _odd(ed * 0.26 + 5))                    # wider than the biggest spot, so the median is clear skin
    L = lab[..., 0]
    A = lab[..., 1]
    bgL = cv2.medianBlur(L, min(k, 255)).astype(np.float32)
    bgA = cv2.medianBlur(A, min(k, 255)).astype(np.float32)
    dL = bgL - L.astype(np.float32)
    dA = A.astype(np.float32) - bgA
    ta = 9.0 - 5.0 * amount
    cand = (dA > ta) & (dL > -(10 + 14 * amount))       # red spots, darker or lighter than the skin (whiteheads)
    if dark:
        cand |= dL > (22.0 - 10.0 * amount)
    cand &= mk['skin'] > 0.55
    m = cand.astype(np.uint8) * 255
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    n, lab_ids, stats, _ = cv2.connectedComponentsWithStats(m, 8)
    keep = np.zeros_like(m)
    amin, amax = max(2.0, (ed * 0.012) ** 2), (ed * 0.13) ** 2 * (1.0 + amount)
    found = 0
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if amin <= area <= amax and max(w, h) <= 3.2 * max(1, min(w, h)) + 2:
            keep[lab_ids == i] = 255
            found += 1
    if not found:
        return roi, 0
    keep = cv2.dilate(keep, np.ones((3, 3), np.uint8), iterations=max(1, int(round(1.2 * s))))
    healed = cv2.inpaint(cv2.cvtColor(roi, cv2.COLOR_RGB2BGR), keep, max(3, int(3 * s)), cv2.INPAINT_TELEA)
    healed = cv2.cvtColor(healed, cv2.COLOR_BGR2RGB).astype(np.float32)
    # give the healed spot the skin's own fine grain, so it does not look painted
    f32 = roi.astype(np.float32)
    hp = f32 - cv2.GaussianBlur(f32, (0, 0), max(1.0, 1.2 * s))
    sk = mk['skin'] > 0.6
    grain = hp[sk].std(axis=0) if sk.sum() > 50 else np.array([2.0, 2.0, 2.0])
    rng = np.random.default_rng(7)
    healed = healed + rng.normal(0, 1, healed.shape).astype(np.float32) * grain * 0.8
    w8 = np.clip(cv2.GaussianBlur(keep.astype(np.float32) / 255.0, (0, 0), max(0.8, 0.6 * s)) * 1.35, 0, 1)[..., None] * min(1.0, 0.7 + amount * 0.3)
    out = roi.astype(np.float32) * (1 - w8) + healed * w8
    return np.clip(out, 0, 255).astype(np.uint8), found


def apply_faces(rgb, face_list, r):
    """Applies the face retouch amounts in recipe r to every face (up to 8) in an RGB uint8 array."""
    if not face_list or not any(float(r.get(k, 0) or 0) > 0.01 for k in KEYS + ('skin_smooth',)):
        return rgb, {}
    H, W = rgb.shape[:2]
    out = rgb.copy()
    report = {'spots': 0}
    for f in face_list[:8]:
        g = _geometry(f, W, H)
        x, y, w, h = g['box']
        pad = 0.45
        x0, y0 = int(max(0, x - w * pad)), int(max(0, y - h * pad))
        x1, y1 = int(min(W, x + w * (1 + pad))), int(min(H, y + h * (1 + pad)))
        if x1 - x0 < 24 or y1 - y0 < 24:
            continue
        roi = out[y0:y1, x0:x1].copy()
        lab = cv2.cvtColor(roi, cv2.COLOR_RGB2LAB)
        mk = _masks(lab, g, x0, y0)
        ed = g['ed']
        amt = lambda k: float(r.get(k, 0) or 0)
        if amt('blemish') > 0.01:
            roi, n = _blemishes(roi, lab, mk, ed, amt('blemish'), amt('dark_spots') > 0.5)
            report['spots'] += n
            lab = cv2.cvtColor(roi, cv2.COLOR_RGB2LAB)
        Lf = lab.astype(np.float32)
        mL, mA, mB = mk['med']
        skin = mk['skin']
        if amt('redness') > 0.01:                       # even tone: pull red patches towards the person's own skin
            over = np.clip(Lf[..., 1] - mA, 0, None)
            Lf[..., 1] -= over * skin * amt('redness') * 0.65
        if amt('under_eye') > 0.01:                     # lift the dark half moon under each eye
            sh = skin.shape
            m = np.zeros(sh, np.float32)
            for e in (g['e1'], g['e2']):
                m = np.maximum(m, _ellipse(sh, (e[0] - x0, e[1] - y0 + ed * 0.27), (ed * 0.30, ed * 0.13), mk['tilt'], blur=ed * 0.06))
            m *= np.clip(skin * 1.6, 0, 1)
            lift = np.clip(mL - Lf[..., 0], 0, None)
            Lf[..., 0] += lift * m * amt('under_eye') * 0.75
            Lf[..., 1] += (mA - Lf[..., 1]) * m * amt('under_eye') * 0.4
            Lf[..., 2] += (mB - Lf[..., 2]) * m * amt('under_eye') * 0.4
        if amt('shine') > 0.01:                         # calm oily shine on forehead, nose, cheeks
            hi = np.clip((Lf[..., 0] - (mL + 18)) / 45.0, 0, 1)
            Lf[..., 0] -= hi * (Lf[..., 0] - (mL + 12)).clip(0) * skin * amt('shine') * 0.7
        if amt('teeth') > 0.01:                         # whiter teeth, only where the mouth shows bright teeth
            sh = skin.shape
            m = _ellipse(sh, mk['mc'], (mk['mw'] * 0.46, mk['mw'] * 0.22), mk['tilt'], blur=1.0)
            teeth = (Lf[..., 0] > mL * 0.95) & (np.abs(Lf[..., 1] - 128) < 14) & (m > 0.3)
            if teeth.sum() > 0.03 * max(1.0, (m > 0.3).sum()):
                t = cv2.GaussianBlur(teeth.astype(np.float32), (0, 0), 1.2) * m
                Lf[..., 2] -= np.clip(Lf[..., 2] - 128, 0, None) * t * amt('teeth') * 0.75
                Lf[..., 0] += t * amt('teeth') * 10
        if amt('eyes') > 0.01:                          # a little sparkle: local contrast in the eyes
            sh = skin.shape
            m = np.zeros(sh, np.float32)
            for e in (g['e1'], g['e2']):
                m = np.maximum(m, _ellipse(sh, (e[0] - x0, e[1] - y0), (ed * 0.22, ed * 0.11), mk['tilt'], blur=ed * 0.03))
            Lc = Lf[..., 0]
            Lf[..., 0] = Lc + (Lc - cv2.GaussianBlur(Lc, (0, 0), max(1.0, ed * 0.04))) * m * amt('eyes') * 0.9 + m * amt('eyes') * 4
        roi = cv2.cvtColor(np.clip(Lf, 0, 255).astype(np.uint8), cv2.COLOR_LAB2RGB)
        if amt('red_eye') > 0.5:                        # flash red eye: red pupils become dark
            sh = skin.shape
            m = np.zeros(sh, np.float32)
            for e in (g['e1'], g['e2']):
                m = np.maximum(m, _ellipse(sh, (e[0] - x0, e[1] - y0), (ed * 0.13, ed * 0.11), mk['tilt']))
            rr, gg, bb = [roi[..., i].astype(np.float32) for i in range(3)]
            red = (rr > 1.6 * np.maximum(gg, bb)) & (rr > 80) & (m > 0.5)
            if red.any():
                v = ((gg + bb) / 2 * 0.8)
                for i in range(3):
                    ch = roi[..., i].astype(np.float32)
                    ch[red] = v[red]
                    roi[..., i] = ch.astype(np.uint8)
        if amt('skin_smooth') > 0.01:                   # gentle smoothing on skin only, edges kept
            d = int(max(5, min(25, ed / 7)))
            sm = cv2.bilateralFilter(roi, d, 26, d * 1.5).astype(np.float32)
            wm = (skin * amt('skin_smooth'))[..., None]
            roi = np.clip(roi.astype(np.float32) * (1 - wm) + sm * wm, 0, 255).astype(np.uint8)
        # blend the face area back softly so no box edge can show
        edge = np.ones(roi.shape[:2], np.float32)
        bw = max(2, int(min(roi.shape[:2]) * 0.04))
        edge[:bw, :] = edge[-bw:, :] = 0
        edge[:, :bw] = edge[:, -bw:] = 0
        edge = cv2.GaussianBlur(edge, (0, 0), bw / 2)[..., None]
        out[y0:y1, x0:x1] = np.clip(out[y0:y1, x0:x1].astype(np.float32) * (1 - edge) + roi.astype(np.float32) * edge, 0, 255).astype(np.uint8)
    return out, report


def _inner_rect(w, h, ang):
    """Width and height of the biggest upright rectangle inside a w x h picture turned by ang radians."""
    if w <= 0 or h <= 0:
        return 0, 0
    long_w = w >= h
    side_long, side_short = (w, h) if long_w else (h, w)
    sa, ca = abs(math.sin(ang)), abs(math.cos(ang))
    if side_short <= 2.0 * sa * ca * side_long or abs(sa - ca) < 1e-10:
        x = 0.5 * side_short
        return (x / sa, x / ca) if long_w else (x / ca, x / sa)
    c2 = ca * ca - sa * sa
    return (w * ca - h * sa) / c2, (h * ca - w * sa) / c2


def straighten(im, face_list):
    """Turns the picture so the eyes of the main face are level (passport rule), then trims the turned corners away.
    Returns (picture, degrees)."""
    from PIL import Image
    if not face_list:
        return im, 0.0
    W, H = im.size
    ang = eye_angle(face_list[0], W, H)
    if abs(ang) < 0.4 or abs(ang) > 15:
        return im, 0.0
    from .imaging import faces as find_faces

    def turn(a):
        t = im.rotate(a, resample=Image.BICUBIC, expand=False)
        iw, ih = _inner_rect(W, H, math.radians(a))
        iw, ih = int(iw) - 2, int(ih) - 2
        x0, y0 = (W - iw) // 2, (H - ih) // 2
        return t.crop((x0, y0, x0 + iw, y0 + ih))
    out = turn(ang)
    for _ in range(2):                                   # measure again: the eye points move a little once turned
        small = out.copy()
        small.thumbnail((1000, 1000))
        fl = find_faces(small)
        if not fl:
            break
        rest = eye_angle(fl[0], *small.size)
        if abs(rest) < 0.4 or abs(rest) > 6:
            break
        ang += rest
        out = turn(ang)
    return out, ang


def heal_spots(rgb, spots):
    """The spot brush: heals each clicked spot (x, y as 0 to 1 of the picture, r as 0 to 1 of its long side) from the
    skin around it, with the skin's own grain."""
    if not spots:
        return rgb
    H, W = rgb.shape[:2]
    out = rgb.copy()
    rng = np.random.default_rng(11)
    for sp in spots[:300]:
        try:
            cx, cy, rr = float(sp[0]) * W, float(sp[1]) * H, max(2.0, float(sp[2]) * max(W, H))
        except Exception:
            continue
        pad = int(rr * 3 + 4)
        x0, y0, x1, y1 = int(max(0, cx - pad)), int(max(0, cy - pad)), int(min(W, cx + pad)), int(min(H, cy + pad))
        if x1 - x0 < 6 or y1 - y0 < 6:
            continue
        roi = out[y0:y1, x0:x1]
        m = np.zeros(roi.shape[:2], np.uint8)
        cv2.circle(m, (int(cx - x0), int(cy - y0)), int(rr), 255, -1)
        healed = cv2.cvtColor(cv2.inpaint(cv2.cvtColor(roi, cv2.COLOR_RGB2BGR), m, max(3, int(rr)), cv2.INPAINT_TELEA), cv2.COLOR_BGR2RGB).astype(np.float32)
        f32 = roi.astype(np.float32)
        hp = f32 - cv2.GaussianBlur(f32, (0, 0), max(1.0, rr * 0.3))
        ring = (m == 0)
        grain = hp[ring].std(axis=0) if ring.sum() > 20 else np.array([2.0, 2.0, 2.0])
        healed += rng.normal(0, 1, healed.shape).astype(np.float32) * grain * 0.8
        w8 = cv2.GaussianBlur(m.astype(np.float32) / 255.0, (0, 0), max(0.8, rr * 0.25))[..., None]
        w8 = np.clip(w8 * 1.4, 0, 1)
        out[y0:y1, x0:x1] = np.clip(f32 * (1 - w8) + healed * w8, 0, 255).astype(np.uint8)
    return out
