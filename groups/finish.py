"""Camera file and cut-out to the finished picture: faces, skin, tone, white, red carpet, shadows, header."""
import sys, os, json, numpy as np, cv2
from PIL import Image, ImageCms
import faces as F, mask as C, job
G, E, cl = C.G, C.E, C.cl
SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes()

def tone(rgb, a, sat=1.07):
    """The whole group: light up, soft contrast, a little more colour. Whites keep their cloth."""
    lab = cv2.cvtColor((rgb / 255).astype(np.float32), cv2.COLOR_RGB2LAB); L = lab[..., 0]
    hi = float(np.percentile(L[a > .95][::17], 98.5)); L = L * min(1.10, 95.5 / hi); x = cl(L / 100)
    x = x + (.115 if sat > 1.03 else .05) * x * (1 - x) * (1.6 - x) ; x = x + .045 * np.sin((x - .5) * 2 * np.pi) * .5
    lab[..., 0] = cl(x, 0, .975) * 100; lab[..., 1:] *= sat
    return cl(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB) * 255, 0, 255)

def skin(rgb, a, fl, acc, H, W):
    """Necks, arms and hands get exactly the light the face mask did not give them, so chin, neck and arms read as one person."""
    lab = cv2.cvtColor((rgb / 255).astype(np.float32), cv2.COLOR_RGB2LAB); L, A, B = [lab[..., i] for i in range(3)]
    sk = (A > 5) & (A < 27) & (B > 7) & (B < 36) & (A < B * 1.25 + 3) & (A > B * .38) & (L > 14) & (L < 80) & (a > .6)
    s = cv2.morphologyEx(sk.astype(np.uint8), cv2.MORPH_OPEN, E(9)); s = cv2.morphologyEx(s, cv2.MORPH_CLOSE, E(9)); nn, lb, st, _ = cv2.connectedComponentsWithStats(s); s = np.array([0] + [int(q[4] > 900) for q in st[1:]], np.uint8)[lb].astype(np.float32)
    m = G(s, 4) * a; t = cl(L / 100); up = np.maximum(0, 12.5 * 4 * t * (1 - t) - acc) * m
    box = lambda z: cv2.blur(z, (9, 9)); mi = box(L); va = np.maximum(box(L * L) - mi * mi, 0); sm = box(va / (va + 7)) ; Ls = sm * L + (1 - sm) * mi     # camera grain on arms calmed, edges kept
    f0 = np.zeros((H, W), np.float32)
    for f in fl: cv2.ellipse(f0, (int((f['x'] + f['w'] / 2) * W), int((f['y'] + f['h'] * .5) * H)), (int(f['w'] * W * .5), int(f['h'] * H * .56)), 0, 0, 360, 1, -1)
    L2 = L + (Ls - L) * m * (1 - G(f0, 8)) * .75 + up; c = 1 + (L2 / np.maximum(L, 8) - 1) * .55
    lab[..., 0] = cl(L2, 0, 100); lab[..., 1] = A * c; lab[..., 2] = B * c; return cl(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB) * 255, 0, 255), s

def run(n):
    im = cv2.cvtColor(cv2.imread(job.path(n)), cv2.COLOR_BGR2RGB); H, W = im.shape[:2]; im = C.paint(im, n)
    d = {}; a, _ = C.alpha(im, n, d); fl = F.find(im); ok = [f for f in fl if f['score'] > .88 and a[int((f['y'] + f['h'] / 2) * H), int((f['x'] + f['w'] / 2) * W)] > .5]
    r = im.astype(np.float32)
    acc = np.zeros((H, W), np.float32); T = ([q_[1] for q_ in C.GAPS(n) if q_[0] == 'tone'] + [[68, 107]])[0]      # photos shot brighter need less
    for f in ok: F.face(r, f, bright=T[0] / 100, acc=acc)
    r, sk = skin(r, a, ok, acc, H, W); del acc; r = tone(r, a, T[1] / 100)
    inn = (a > .985).astype(np.float32); near = np.zeros_like(r); w = np.zeros((H, W), np.float32)      # the hall's colour out of the soft edges
    for s in (2, 5, 12):
        wi = G(inn, s); fi = np.dstack([G(r[..., i] * inn, s) for i in range(3)]) / (wi[..., None] + 1e-4); t = (cl(wi * 20) * (1 - w))[..., None]; near += fi * t; w += t[..., 0]
    e = (cl((.985 - a) / .25) * w)[..., None]; r = r * (1 - e) + near * e
    ys, xs = np.where(a > .4); x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1; a, r = a[y0:y1, x0:x1], r[y0:y1, x0:x1]
    FT, DPI = job.conf['size_ft'], job.conf['dpi']; cw, ch = round(FT[0] * 12 * DPI), round(FT[1] * 12 * DPI); u = cw / 9600      # u: every measure below was set on the 9600 wide file
    k = min(cw * .94 / (x1 - x0), ch * 5560 / 7200 / (y1 - y0)); gw, gh = round((x1 - x0) * k), round((y1 - y0) * k)
    A_ = cl(cv2.resize(a, (gw, gh), interpolation=cv2.INTER_CUBIC)); A_ = cl((A_ - .06) / .88); R_ = cv2.resize(r, (gw, gh), interpolation=cv2.INTER_LANCZOS4); R_ += (R_ - G(R_, 1.6 * k)) * .30 * (A_ > .97)[..., None]
    can = np.full((ch, cw, 3), 255, np.float32); px, py = (cw - gw) // 2, round(ch * 7040 / 7200) - gh; edge = int(py + (d['rail'] + 150 - y0) * k)      # the red carpet starts just behind the back legs of the chairs
    rng = np.random.default_rng(7); fh = ch - edge; v = np.linspace(0, 1, fh, dtype=np.float32)[:, None]
    wool = cv2.GaussianBlur(rng.normal(0, 1, (fh, cw)).astype(np.float32), (0, 0), sigmaX=2.6, sigmaY=1.1); wool /= wool.std(); cloud = cv2.resize(rng.normal(0, 1, (6, 26)).astype(np.float32), (cw, fh), interpolation=cv2.INTER_CUBIC)
    lum = (1 - .10 * np.abs(np.linspace(-1, 1, cw, dtype=np.float32))[None] ** 2) * (.93 + .13 * v) + wool * .030 + cloud * .018
    floor = np.dstack([lum * c_ for c_ in job.conf['carpet']])
    q = 4; la = cv2.resize(A_, (gw // q, gh // q), interpolation=cv2.INTER_AREA); hh = la.shape[0]; sa = np.zeros((ch // q, cw // q), np.float32); Y, X = py // q, px // q
    foot = la - np.minimum(la, np.roll(la, -12, 0)); foot[:int((edge - py) / q) - 4] = 0; sa[Y:Y + hh, X:X + la.shape[1]] = np.maximum(foot, 0); body = np.zeros_like(sa); body[Y:Y + hh, X:X + la.shape[1]] = la
    sh = cv2.GaussianBlur(sa, (0, 0), sigmaX=24, sigmaY=8) * 1.05 + cv2.GaussianBlur(sa, (0, 0), sigmaX=8, sigmaY=3) * .55 + cv2.GaussianBlur(body, (0, 0), sigmaX=60, sigmaY=22) * .22
    sh = cv2.resize(np.roll(sh, 3, 0), (cw, ch), interpolation=cv2.INTER_LINEAR)[edge:]; floor *= (1 - cl(sh, 0, .62))[..., None]
    can[edge:] = floor; can[edge - 2:edge + 1] = can[edge + 1:edge + 2] * np.array([.25, .6, 1.])[:, None, None] + 255 * (1 - np.array([.25, .6, 1.])[:, None, None])
    sl = np.s_[py:py + gh, px:px + gw]; can[sl] = R_ * A_[..., None] + can[sl] * (1 - A_[..., None])
    for f, (x, y, w_) in (('logo', (975, 318, 1200)), ('head', (2330, 500, 4940)), (f'badge_{n}', (7455, 290, 1130))):                  # the school's own logo, name and class badge
        if not os.path.exists(job.work(f'{f}.png')): continue
        x, y, w_ = (round(v_ * u) for v_ in (x, y, w_)); g_ = Image.open(job.work(f'{f}.png')).convert('RGBA'); g_ = np.asarray(g_.resize((w_, round(g_.height * w_ / g_.width)), Image.LANCZOS), np.float32); m_ = g_[..., 3:] / 255; s_ = np.s_[y:y + g_.shape[0], x:x + w_]; can[s_] = g_[..., :3] * m_ + can[s_] * (1 - m_)
    o = cl(can + .5, 0, 255).astype(np.uint8)
    Image.fromarray(o).save(job.out(os.path.splitext(job.photos()[n][0])[0] + ' %gx%g ft.jpg' % tuple(FT)), quality=95, subsampling=0, dpi=(DPI, DPI), icc_profile=SRGB)
    cv2.imwrite(job.work(f'{n}_preview.jpg'), cv2.resize(o, (2000, round(2000 * ch / cw)), interpolation=cv2.INTER_AREA)[..., ::-1], [1, 93]); json.dump({'k': k, 'x0': int(x0), 'y0': int(y0), 'px': px, 'py': py, 'faces': len(fl), 'used': len(ok)}, open(job.work(f'{n}.json'), 'w')); print(n, len(fl), 'faces', len(ok), 'in the group', round(d['rail']), flush=True)
    return o
