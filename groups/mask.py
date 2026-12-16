"""The whole group cut out: people, chairs and the dark spaces between them, from the three cut-outs of cutout.py."""
import sys, os, numpy as np, cv2
import faces as F, job
G = F.G; E = lambda n: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (n, n)); cl = lambda x, a=0, b=1: np.clip(x, a, b)

GAPS = job.shapes                  # shapes drawn by hand in camera pixels (README.md, Shapes)

def paint(im, n):
    """Tiny bright bits of the hall buried in dark clothes take the dark round them."""
    for poly in GAPS(n):
        if poly[0] != 'paint': continue
        m = np.zeros(im.shape[:2], np.uint8); cv2.fillPoly(m, [np.array(poly[1:], np.int32)], 1); x, y, w, h = cv2.boundingRect(m); s = np.s_[max(0, y - 14):y + h + 14, max(0, x - 14):x + w + 14]
        c, k = im[s], m[s]; ring = cv2.dilate(k, E(17)) - k; v = c[ring > 0]; lum = v.mean(1); col = np.median(v[lum <= np.percentile(lum, 45)], 0); f = G(cv2.dilate(k, E(3)).astype(np.float32), 1)[..., None]
        noise = np.random.default_rng(1).normal(0, 2, c.shape[:2])[..., None]; im[s] = np.clip(c * (1 - f) + (col + noise) * f, 0, 255).astype(np.uint8)
    return im

def alpha(im, n, dbg=None):
    """The group with its chairs, 0 to 1."""
    H, W = im.shape[:2]; rd = lambda t: cv2.imread(job.work(f'{n}_{t}.png'), 0).astype(np.float32) / 255
    c, top, bot = rd('c'), rd('top'), rd('bot')
    lab = cv2.cvtColor(im.astype(np.float32) / 255, cv2.COLOR_RGB2LAB); L, A, B = [lab[..., i] for i in range(3)]
    yy = np.arange(H, dtype=np.float32)[:, None]; ys, xs = np.where(c > .5); y0, y1 = ys.min(), ys.max(); hgt = y1 - y0
    hard = lambda m: cl((m - .12) / .76); crisp = lambda m: cl((m - .34) / .44)
    people = hard(bot) * (yy > y1 - 1800)                       # shoes, saris, trousers: the seated row without its chairs
    # back rows: the fine pass decides everywhere it can see, down to about the third row
    t1, t2 = y0 + .40 * hgt, y0 + .52 * hgt; wt = cl((t2 - yy) / (t2 - t1)); a = hard(top) * wt + crisp(c) * (1 - wt)
    # further down the outline beside the open hall still comes from the finer passes
    out = cv2.connectedComponents((c < .5).astype(np.uint8))[1]; outside = out == out[5, W // 2]
    near = cv2.dilate(outside.astype(np.uint8), E(71)) > 0
    # the chairs by their own colour: gold wood (never the red carpet or the black void), red seats just above a front rail
    z0 = int(y0 + .62 * hgt); wood = (B > 9) & (A < B * 1.18 + 2) & (A > -1) & (L > 13) & (L < 92) & (yy > z0) & (people < .5)
    wm = cv2.morphologyEx(wood.astype(np.uint8), cv2.MORPH_OPEN, E(5)); wm = cv2.morphologyEx(wm, cv2.MORPH_CLOSE, E(9))
    nn, lb, st, _ = cv2.connectedComponentsWithStats(wm); ok = [0] + [int(q[4] > 1500 and max(q[2], q[3]) > 70) for q in st[1:]]; wm = np.array(ok, np.uint8)[lb]
    r = cv2.morphologyEx(wood.astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 41), np.uint8)); r[:int(y0 + .74 * hgt)] = 0; r[int(y0 + .90 * hgt):] = 0
    nn, lb, st, ce = cv2.connectedComponentsWithStats(r); q = [(ce[i][0], ce[i][1], st[i][2], i) for i in range(1, nn) if st[i][3] < 50]
    q = np.array(q or [(W / 2, y0 + .82 * hgt, 1, 0)]); hist = [(q[np.abs(q[:, 1] - v) < 45][:, 2].sum(), v) for v in q[:, 1]]; med = max(hist)[1]; q = q[np.abs(q[:, 1] - med) < 75]
    p = np.polyfit(q[:, 0], q[:, 1], 1 if len(q) > 3 else 0, w=np.sqrt(q[:, 2])); HINT = [q_[1:] for q_ in GAPS(n) if q_[0] == 'rail']; p = np.polyfit(*np.array(HINT[0], float).T, 1) if HINT else p; med = float(np.polyval(p, W / 2)) if HINT else med; q = np.array([(ce[i][0], ce[i][1], st[i][2], i) for i in range(1, nn) if st[i][3] < 50]) if HINT else q
    ry = np.polyval(p, np.arange(W)).astype(np.float32)[None, :]   # the front rails' line across the row
    q = q[np.abs(q[:, 1] - ry[0, q[:, 0].astype(int)]) < 40]; rails = cv2.dilate(np.isin(lb, q[:, 3].astype(int)).astype(np.uint8), np.ones((7, 13), np.uint8)) & cv2.dilate(wood.astype(np.uint8), E(3))
    thin = cv2.morphologyEx((wood & (np.abs(yy - ry) < 20)).astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 25), np.uint8)); rails = np.maximum(rails, cv2.dilate(thin, np.ones((3, 3), np.uint8)))
    wm = np.maximum(wm, rails)
    red = (A > 9) & (A > B * 1.05) & (L < 58) & (L > 4) & (yy > ry - 160) & (yy < ry + 6) & (people < .5)
    sm_ = cv2.morphologyEx(cv2.morphologyEx(red.astype(np.uint8), cv2.MORPH_OPEN, E(9)), cv2.MORPH_CLOSE, E(17)); nn, lb, st, _ = cv2.connectedComponentsWithStats(sm_); seat = np.zeros_like(sm_)
    for i in range(1, nn):
        x, y, w_, h_, ar = st[i]; cx = int(x + w_ / 2)
        if ar > 500 and y + h_ > ry[0, cx] - 45 and cv2.countNonZero(wm[max(0, y - 20):y + h_ + 45, max(0, x - 60):x + w_ + 60]) > 60: seat[lb == i] = 1
    seat = cv2.morphologyEx(np.maximum(seat, rails), cv2.MORPH_CLOSE, np.ones((19, 5), np.uint8))
    # legs run straight down and rails straight across: their edges smoothed along that direction, so no carpet bites in them
    f_ = wm.astype(np.float32); leg = (cv2.GaussianBlur(f_, (0, 0), sigmaX=1.2, sigmaY=16) > .5).astype(np.float32); below = cl((yy - ry - 12) / 10)
    bar = (cv2.GaussianBlur(f_, (0, 0), sigmaX=16, sigmaY=1.2) > .5).astype(np.float32); onr = cl((24 - np.abs(yy - ry)) / 8); wm = (np.maximum(f_ * (1 - below), np.maximum(leg * below, bar * onr)) > .5).astype(np.uint8)
    ch = np.maximum(G(wm.astype(np.float32), 1.1), G(seat.astype(np.float32), 1.3)); ch = cl((ch - .2) / .6)
    ub = cl((yy - (ry - 6)) / 5)                                  # below the rails only people, wood and seats; above them the whole group
    low = np.maximum(people, np.maximum(ch, crisp(c) * (1 - ub)))
    # no white slits between a seat, the trousers on it and the armrest: thin seams close, small dark pockets stay dark
    cz = cv2.morphologyEx(low, cv2.MORPH_CLOSE, E(11)); band = cl((yy - ry + 210) / 30) * cl((ry + 8 - yy) / 6); low = low * (1 - band) + cz * band
    seam = cv2.morphologyEx(low, cv2.MORPH_CLOSE, E(5)); low = np.where(yy > ry, seam, low)
    nn, lb, st, _ = cv2.connectedComponentsWithStats(((low < .6) & (yy > ry - 400) & (yy < ry + 2)).astype(np.uint8))
    for i in range(1, nn):
        x, y, w_, h_, ar = st[i]; x, y, w_, h_ = max(0, x - 14), max(0, y - 14), w_ + 28, h_ + 28
        if ar < (9000 if y + h_ > ry[0, min(W - 1, x + w_ // 2)] - 200 else 700) and y + h_ - 14 < ry[0, min(W - 1, x + w_ // 2)] - 4: p_ = lb[y:y + h_, x:x + w_] == i; low[y:y + h_, x:x + w_][cv2.dilate(p_.astype(np.uint8), E(19)) > 0] = 1
    # the dark spaces between two chairs stay as they were in the hall, from the armrests down to the rails
    top_ = int(y0 + .655 * hgt); nn, lb, st, _ = cv2.connectedComponentsWithStats(((low < .6) & (yy > top_) & (yy < ry + 2)).astype(np.uint8))
    for i in range(1, nn):
        x, y, w_, h_, ar = st[i]
        if x > 2 and x + w_ < W - 2:
            x, y, w_, h_ = max(0, x - 8), max(0, y - 8), w_ + 16, h_ + 16; p_ = cv2.dilate((lb[y:y + h_, x:x + w_] == i).astype(np.uint8), E(11)).astype(np.float32); p_ *= (np.arange(y, y + p_.shape[0])[:, None] < ry[:, x:x + w_][:, :p_.shape[1]] + 2); low[y:y + h_, x:x + w_] = np.maximum(low[y:y + h_, x:x + w_], p_)
    k = cl((yy - (y0 + .66 * hgt)) / 60); a = a * (1 - k) + low * k; rail = float(med)
    # gaps where the hall still shows, drawn round by hand (gaps.json): everything pale or yellow inside goes, with any loose
    # dark letters of the banner; dark cloth running out of the shape stays
    # black trousers and black depth inside the group are never a hole: only the pale hall is
    hol = cv2.connectedComponents((a < .5).astype(np.uint8))[1]; ins = (a < .9) & (hol != hol[5, W // 2]) & (cv2.dilate((hol == hol[5, W // 2]).astype(np.uint8), E(31)) == 0) & (yy < ry - 60)
    dk = cv2.morphologyEx((ins & (G(L, 2) < 15)).astype(np.uint8), cv2.MORPH_OPEN, E(9)); nn, lb, st, _ = cv2.connectedComponentsWithStats(dk); dk = np.array([0] + [int(q_[4] > 700) for q_ in st[1:]], np.uint8)[lb]; a = np.maximum(a, G(cv2.dilate(dk, E(5)).astype(np.float32), 1.2))
    for poly in GAPS(n):
        if poly[0] in ('rail', 'paint', 'tone'): continue
        if poly[0] == 'seat':
            m = np.zeros((H, W), np.uint8); cv2.fillPoly(m, [np.array(poly[1:], np.int32)], 1); m = cv2.morphologyEx((m & (A > 9) & (yy < ry + 9)).astype(np.uint8), cv2.MORPH_CLOSE, E(13)); m = cv2.morphologyEx(m, cv2.MORPH_OPEN, E(7)); a = np.maximum(a, G(m.astype(np.float32), 1.4)); a = np.where(np.abs(yy - ry + 70) < 85, cv2.morphologyEx(a.astype(np.float32), cv2.MORPH_CLOSE, E(7)), a); continue
        if poly[0] == 'keep':
            m = np.zeros((H, W), np.uint8); cv2.fillPoly(m, [np.array(poly[1:], np.int32)], 1); a = np.maximum(a, G(m.astype(np.float32), 1.5)); continue
        allgo = poly[0] == 'all'; pts = np.array(poly[1:] if allgo else poly, np.int32); m = np.zeros((H, W), np.uint8); cv2.fillPoly(m, [pts], 1)
        if allgo: go = m
        else:
            go = (m & (L > 23)).astype(np.uint8); dk = (m & (L <= 23)).astype(np.uint8); ring = cv2.dilate(1 - m, E(5)); nn, lb, st, _ = cv2.connectedComponentsWithStats(dk)
            for i in range(1, nn):
                if not (ring[lb == i].any()) or st[i][4] < 250: go[lb == i] = 1
            go = cv2.morphologyEx(go, cv2.MORPH_CLOSE, E(5)) & m
        a = a * (1 - cl(G(go.astype(np.float32), 1.3) * 1.15))
    # crumbs: small loose pieces away from the group
    nn, lb, st, _ = cv2.connectedComponentsWithStats((a > .25).astype(np.uint8)); keep = np.array([0] + [int(q[4] > 9000) for q in st[1:]], np.uint8)[lb]; a = a * cl(G(cv2.dilate(keep, E(5)).astype(np.float32), 1))
    if dbg is not None: dbg.update(rail=rail, y0=y0, y1=y1)
    return cl(a), dbg
