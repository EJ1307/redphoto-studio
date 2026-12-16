"""Every face of a big group: found in overlapping tiles, then spots healed, lines lifted, skin evened, light raised.
No generated detail: every pixel comes from the camera's own skin, so people stay themselves."""
import sys, os, math, numpy as np, cv2
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.join(ROOT, 'archive', 'ai-editing'))
from engine import retouch as R
YN = os.path.join(ROOT, 'models', 'face_detection_yunet_2023mar.onnx')

def find(rgb, tile=1100, thr=.6):
    H, W = rgb.shape[:2]; bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR); out = []
    det = cv2.FaceDetectorYN.create(YN, '', (tile, tile), thr, .3, 200)
    for y in range(0, H - 200, tile // 2):
        for x in range(0, W - 200, tile // 2):
            c = bgr[y:y + tile, x:x + tile]
            if min(c.shape[:2]) < 300: continue
            det.setInputSize((c.shape[1], c.shape[0])); r = det.detect(c)[1]
            for q in (r if r is not None else []):
                q = q.copy(); q[[0, 4, 6, 8, 10, 12]] += x; q[[1, 5, 7, 9, 11, 13]] += y
                cut = q[0] - x < 4 and x > 0 or q[1] - y < 4 and y > 0
                if not cut and q[2] > 50: out.append(q)
    out.sort(key=lambda q: -q[14]); keep = []
    for q in out:
        cx, cy = q[0] + q[2] / 2, q[1] + q[3] / 2
        if all(math.hypot(cx - k[0] - k[2] / 2, cy - k[1] - k[3] / 2) > .55 * min(q[2], k[2]) for k in keep): keep.append(q)
    med = np.median([k[2] for k in keep]); keep = [k for k in keep if .55 * med < k[2] < 2 * med]
    return [{'x': float(q[0]) / W, 'y': float(q[1]) / H, 'w': float(q[2]) / W, 'h': float(q[3]) / H, 'score': float(q[14]),
             'eyes': [[float(q[4]) / W, float(q[5]) / H], [float(q[6]) / W, float(q[7]) / H]],
             'pts': {'nose': [float(q[8]) / W, float(q[9]) / H], 'mouth': [[float(q[10]) / W, float(q[11]) / H], [float(q[12]) / W, float(q[13]) / H]]}} for q in keep]

G = lambda a, s: cv2.GaussianBlur(a, (0, 0), max(.5, float(s)))
def gf(I, p, r, eps):                                        # guided filter: smooths skin, never across an edge
    b = lambda z: cv2.blur(z, (2 * r + 1, 2 * r + 1)); mi, mp = b(I), b(p); a = (b(I * p) - mi * mp) / (b(I * I) - mi * mi + eps); return b(a) * I + b(mp - a * mi)

def face(rgb, f, goal=66., pull=.5, clean=1.0, acc=None):
    """rgb float32 full picture; edits it in place around one face. Returns the skin's light before and after."""
    H, W = rgb.shape[:2]; g0 = R.geometry(f, W, H); x, y, w, h = g0['box']; pad = .55
    x0, y0, x1, y1 = int(max(0, x - w * pad)), int(max(0, y - h * pad)), int(min(W, x + w * (1 + pad))), int(min(H, y + h * (1 + pad * 1.2)))
    src = rgb[y0:y1, x0:x1].copy(); K = 3.0 if w < 260 else 1.5
    big = np.clip(cv2.resize(src, None, fx=K, fy=K, interpolation=cv2.INTER_CUBIC), 0, 255)
    hh, ww = big.shape[:2]; f2 = {'x': (x - x0) * K / ww, 'y': (y - y0) * K / hh, 'w': w * K / ww, 'h': h * K / hh,
        'eyes': [[(e[0] * W - x0) * K / ww, (e[1] * H - y0) * K / hh] for e in f['eyes']],
        'pts': {'nose': [(f['pts']['nose'][0] * W - x0) * K / ww, (f['pts']['nose'][1] * H - y0) * K / hh], 'mouth': [[(e[0] * W - x0) * K / ww, (e[1] * H - y0) * K / hh] for e in f['pts']['mouth']]}}
    g = R.geometry(f2, ww, hh); ed = g['ed'] = max(g['ed'], .36 * g['box'][2])
    lab8 = cv2.cvtColor(big.astype(np.uint8), cv2.COLOR_RGB2LAB); mk = R.masks(lab8, g, 0, 0, guard=True)
    lab = cv2.cvtColor((big / 255).astype(np.float32), cv2.COLOR_RGB2LAB); L, A, B = [lab[..., i].copy() for i in range(3)]
    skin = mk['skin'].astype(np.float32); core = skin > .6
    if core.sum() < 200: return None
    med = [float(np.median(v[core])) for v in (L, A, B)]
    # healing stays inside the face: the shadow under the jaw is the face's own shape and is left alone
    bx = g['box']; inface = R.ellipse(skin.shape, (bx[0] + bx[2] / 2, bx[1] + bx[3] * .47), (bx[2] * .50, bx[3] * .49), mk['tilt'], blur=ed * .07).astype(np.float32)
    # 1 spots: small patches darker or redder than the skin round them, healed from that skin (bindi, tilak, nose pin are kept)
    sm = L * 0; wn = G(skin, ed * .10) + 1e-3
    nb = [G(v * skin, ed * .10) / wn for v in (L, A, B)]
    for sg in (ed * .018, ed * .035, ed * .055):
        dL, dA = nb[0] - G(L, sg), G(A, sg) - nb[1]
        sm = np.maximum(sm, np.clip((dL - 1.6) / 2.6, 0, 1)); sm = np.maximum(sm, np.clip((dA - 1.5) / 2.2, 0, 1))
    zone = np.clip(mk['spot_zone'], 0, 1) * np.clip((skin - .35) / .4, 0, 1) * inface
    # hair on the lip, chin and jaw is dark and not a spot: leave what is much darker than skin
    hair = np.clip((nb[0] - G(L, ed * .02) - 11) / 5, 0, 1); hair = np.clip(G(cv2.dilate(hair, np.ones((3, 3))), ed * .02) * 1.5, 0, 1)
    # a shadow at the corner of the jaw still has the colour of skin; beard has none: only beard is left alone there
    qx, qy = [np.mean([p[i] for p in f2['pts']['mouth']]) * d for i, d in ((0, ww), (1, hh))]; lz = R.ellipse(skin.shape, (qx, qy), (ed * .80, ed * .48), mk['tilt'], blur=ed * .08)
    low_ = np.clip((np.arange(hh, dtype=np.float32)[:, None] - (qy - ed * .25)) / (ed * .2), 0, 1); sc = np.clip((G(B, ed * .03) - 7) / 4, 0, 1); hair = hair * (1 - (1 - lz) * low_ * sc)
    s = np.clip(G(sm, ed * .012) * 1.3, 0, 1) * zone * (1 - hair) * clean
    L, A, B = [v + (n - v) * s * .92 for v, n in zip((L, A, B), nb)]
    # 2 lines and folds: thin valleys lifted to the skin beside them
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (R._odd(ed * .20),) * 2); Ls = G(L, ed * .012); val = np.clip(cv2.morphologyEx(Ls, cv2.MORPH_CLOSE, k) - Ls, 0, 12)
    L += G(val, ed * .01) * skin * inface * (1 - hair) * .62 * clean
    # 3 skin evened: the middle scale (blotches, rings under the eyes) softened, the finest grain put back
    fine = L - G(L, ed * .011); r = max(3, int(ed * .075)); pure = np.clip(mk['pure'] * 1.25, 0, 1) * (1 - hair) * (.25 + .75 * inface)
    for v, e in ((L, 14.), (A, 10.), (B, 14.)): v += (G(gf(G(v, ed * .011), G(v, ed * .011), r, e), ed * .012) - G(v, ed * .011)) * pure * .85 * clean
    L -= fine * pure * .25 * clean
    mid = np.zeros(skin.shape, np.float32)
    for e in (g['e1'], g['e2']): mid = np.maximum(mid, R.ellipse(skin.shape, (e[0], e[1] + ed * .28), (ed * .32, ed * .14), mk['tilt'], blur=ed * .06))
    far = G(L * skin, ed * .34) / (G(skin, ed * .34) + 1e-3); L += np.clip(far - G(L, ed * .06), 0, 12) * mid * np.clip(skin * 1.6, 0, 1) * .6
    # 4 light: big shadows on the face opened a little, then the whole face and neck raised together (never whitened: colour rises with it)
    mk2 = R.masks(lab8, g, 0, 0, neck=True); lm = G(mk2['skin_soft'].astype(np.float32), ed * .10)
    L += np.clip((med[0] - far) * .30, -3, 7) * np.clip(skin * 1.3, 0, 1) * (.35 + .65 * inface)
    up = float(np.clip((goal - med[0]) * pull, -7, 9)); t = np.clip(L / 100, 0, 1)      # halfway to the goal, up or down: people keep their own complexion
    cur = 4 * t * (1 - t); gain = up * (cur / max(.35, 4 * med[0] / 100 * (1 - med[0] / 100)))
    L2 = L + gain * lm; L2 -= np.clip(G(L2, ed * .05) - (med[0] + up + 7), 0, 30) * .45 * np.clip(lm, 0, 1) * (1 - hair)      # no shine, no glow
    c = 1 + (np.clip(L2, 1, 100) / np.clip(L, 8, 100) - 1) * .55
    A, B = A * c, B * c; A -= np.clip(A - med[1] * 1.12, 0, 8) * np.clip(skin, 0, 1) * .35
    # grey shade on chin and jaw (shaved beard, shadow) takes the face's own skin colour; lips, eyes, moustache and beard stay
    mx, my = [np.mean([p[i] for p in f2['pts']['mouth']]) * d for i, d in ((0, ww), (1, hh))]
    lips = R.ellipse(skin.shape, (mx, my), (ed * .62, ed * .30), mk['tilt'], blur=ed * .08)
    ws = G(np.clip(lm, 0, 1) * (1 - lips) * (1 - np.clip(mk['eyes'].astype(np.float32) * 1.5, 0, 1)) * np.clip((L - med[0] + 24) / 10, 0, 1) * np.clip((B - 3) / 5, 0, 1), ed * .03)
    A += np.clip(med[1] * 1.05 - A, 0, 9) * ws * .6; B += np.clip(med[2] * 1.08 - B, 0, 12) * ws * .6
    # skin the hall light turned grey gets its warmth back
    ww_ = np.clip(lm, 0, 1) * (1 - lips * .7) * (1 - hair); A += float(np.clip(12 - med[1], 0, 2.5)) * ww_; B += float(np.clip(16 - med[2], 0, 4)) * ww_
    # 5 eyes a touch clearer
    ey = np.clip(G(mk['eyes'].astype(np.float32), ed * .03), 0, 1); L2 += (L2 - G(L2, ed * .045)) * ey * .10
    if acc is not None:
        q = cv2.resize((gain * lm).astype(np.float32), (src.shape[1], src.shape[0]), interpolation=cv2.INTER_AREA); z = acc[y0:y1, x0:x1]; z[:] = np.where(np.abs(q) > np.abs(z), q, z)
    o = np.clip(cv2.cvtColor(np.dstack([np.clip(L2, 0, 100), A, B]).astype(np.float32), cv2.COLOR_LAB2RGB) * 255, 0, 255)
    d = cv2.resize(o - big, (src.shape[1], src.shape[0]), interpolation=cv2.INTER_AREA)      # only the change goes back on the camera's pixels
    ew = np.ones(d.shape[:2], np.float32); b = max(3, int(min(ew.shape) * .05)); ew[:b] = ew[-b:] = 0; ew[:, :b] = ew[:, -b:] = 0; ew = G(ew, b / 2)
    rgb[y0:y1, x0:x1] = np.clip(src + d * ew[..., None], 0, 255); return med[0], up
