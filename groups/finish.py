"""Camera file and cut-out to the finished picture: faces, skin, tone, white, red carpet, shadows, header."""
import sys, os, json, numpy as np, cv2
from PIL import Image, ImageCms
import faces as F, mask as C, job
G, E, cl = C.G, C.E, C.cl
MIDDLE, GOAL = 63., 66.      # how light the middle face of a photo, then each face, should be (0 to 100). The owner, 16 Dec: 70 to 80 was "excessive brightness"
CLOTH = 88.                  # the middle of a white uniform. Jasim, 16 Dec: "face is ok. uniform is too bright" (they were 90 to 96; the school's reference is 77)
SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes()

def tone(rgb, m0, m1):
    """The whole group's light, so that its middle face goes from m0 to m1 (darker for a bright photo, lighter for a dark one). Black and white stay."""
    lab = cv2.cvtColor((rgb / 255).astype(np.float32), cv2.COLOR_RGB2LAB); x = cl(lab[..., 0] / 100); x = x ** (np.log(m1 / 100) / np.log(m0 / 100)); x = x + .018 * np.sin((x - .5) * 2 * np.pi)
    x = np.where(x > .86, .86 + (x - .86) * .75, x)      # whites bend, never clip: the checks of a white shirt live up there
    lab[..., 0] = cl(x) * 100; return cl(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB) * 255, 0, 255)

def light(rgb, fl, H, W):
    """Each face's own light, 0 to 100: the middle of its cheeks and nose."""
    r = []
    for f in fl:
        x, y, w, h = f['x'] * W, f['y'] * H, f['w'] * W, f['h'] * H; c = np.clip(rgb[int(y + .3 * h):int(y + .75 * h), int(x + .2 * w):int(x + .8 * w)], 0, 255).astype(np.float32) / 255; r.append(float(np.median(cv2.cvtColor(c, cv2.COLOR_RGB2LAB)[..., 0])))
    return np.array(r)

def skin(rgb, a, fl, acc, base, H, W):
    """Necks, arms and hands get exactly the light the face mask did not give them, so chin, neck and arms read as one person."""
    lab = cv2.cvtColor((rgb / 255).astype(np.float32), cv2.COLOR_RGB2LAB); L, A, B = [lab[..., i] for i in range(3)]
    sk = (A > 5) & (A < 27) & (B > 7) & (B < 36) & (A < B * 1.25 + 3) & (A > B * .38) & (L > 14) & (L < 80) & (a > .6)
    s = cv2.morphologyEx(sk.astype(np.uint8), cv2.MORPH_OPEN, E(9)); s = cv2.morphologyEx(s, cv2.MORPH_CLOSE, E(9)); nn, lb, st, _ = cv2.connectedComponentsWithStats(s); s = np.array([0] + [int(q[4] > 900) for q in st[1:]], np.uint8)[lb].astype(np.float32)
    m = G(s, 4) * a; t = cl(L / 100); up = base * 4 * t * (1 - t) - acc; up = (np.maximum(up, 0) if base > 0 else np.minimum(up, 0)) * m
    box = lambda z: cv2.blur(z, (9, 9)); mi = box(L); va = np.maximum(box(L * L) - mi * mi, 0); sm = box(va / (va + 7)) ; Ls = sm * L + (1 - sm) * mi     # camera grain on arms calmed, edges kept
    f0 = np.zeros((H, W), np.float32)
    for f in fl: cv2.ellipse(f0, (int((f['x'] + f['w'] / 2) * W), int((f['y'] + f['h'] * .5) * H)), (int(f['w'] * W * .5), int(f['h'] * H * .56)), 0, 0, 360, 1, -1)
    L2 = L + (Ls - L) * m * (1 - G(f0, 8)) * .75 + up; c = 1 + (L2 / np.maximum(L, 8) - 1) * .55
    lab[..., 0] = cl(L2, 0, 100); lab[..., 1] = A * c; lab[..., 2] = B * c; return cl(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB) * 255, 0, 255), s

def cloth(rgb, a, fl, H, W):
    """White uniforms calmed to CLOTH with their checks and folds kept. Faces, skin and dark cloth are not touched. Returns the shirts' light before and after."""
    lab = cv2.cvtColor((np.clip(rgb, 0, 255) / 255).astype(np.float32), cv2.COLOR_RGB2LAB); L, A, B = [lab[..., i] for i in range(3)]; C_ = np.hypot(A, B); v = []
    def mid(L_):
        v = []
        for f in fl:                                       # a patch under each chin: pale and colourless means a white shirt
            x, y, w, h = f['x'] * W, f['y'] * H, f['w'] * W, f['h'] * H; q = np.s_[int(y + 1.55 * h):int(y + 2.3 * h), int(max(0, x - .35 * w)):int(x + 1.35 * w)]; m = (L[q] > 45) & (C_[q] < 14)
            if m.size and m.mean() > .5: v.append(float(np.median(L_[q][m])))
        return float(np.median(v)) if v else 0.
    m0 = mid(L); d = float(np.clip((m0 - CLOTH) * 1.04, 0, 15))
    if d < 1: return rgb, m0, m0
    f0 = np.zeros((H, W), np.float32)
    for f in fl: cv2.ellipse(f0, (int((f['x'] + f['w'] / 2) * W), int((f['y'] + f['h'] * .5) * H)), (int(f['w'] * W * .48), int(f['h'] * H * .54)), 0, 0, 360, 1, -1)
    pale = cl((15 - F.gf(L, C_, 10, 40.)) / 5); w = (1 - G(f0, 4)) * G(pale, 1)      # white cloth only, whole pieces of it: never skin, saris or beige trousers
    base = F.gf(L, L, 14, 60.); t = cl((base - 60) / 32); L2 = base - d * t + (L - base) * (1 + .7 * t); lab[..., 0] = L + (L2 - L) * w
    return cl(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB) * 255, 0, 255), m0, mid(lab[..., 0])

def run(n):
    im = cv2.cvtColor(cv2.imread(job.path(n)), cv2.COLOR_BGR2RGB); H, W = im.shape[:2]; im = C.paint(im, n)
    d = {}; a, _ = C.alpha(im, n, d); fl = F.find(im); ok = [f for f in fl if f['score'] > .88 and a[int((f['y'] + f['h'] / 2) * H), int((f['x'] + f['w'] / 2) * W)] > .5]
    r = im.astype(np.float32)
    acc = np.zeros((H, W), np.float32)
    m0 = float(np.median(light(r, ok, H, W))); m1 = m0 + (MIDDLE - m0) * (.65 if m0 > MIDDLE else .5); r = tone(r, m0, m1); ups = [u[1] for u in [F.face(r, f, goal=GOAL, acc=acc) for f in ok] if u]
    r = skin(r, a, ok, acc, float(np.median(ups)), H, W)[0]; del acc; m2 = float(np.median(light(r, ok, H, W)))
    r, c0, c1 = cloth(r, a, ok, H, W)
    inn = (a > .985).astype(np.float32); near = np.zeros_like(r); w = np.zeros((H, W), np.float32)      # the hall's colour out of the soft edges
    for s in (2, 5, 12):
        wi = G(inn, s); fi = np.dstack([G(r[..., i] * inn, s) for i in range(3)]) / (wi[..., None] + 1e-4); t = (cl(wi * 20) * (1 - w))[..., None]; near += fi * t; w += t[..., 0]
    e = (cl((.985 - a) / .25) * w)[..., None]; r = r * (1 - e) + near * e
    ys, xs = np.where(a > .4); x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1; a, r = a[y0:y1, x0:x1], r[y0:y1, x0:x1]
    FT, DPI = job.conf['size_ft'], job.conf['dpi']; cw, ch = round(FT[0] * 12 * DPI), round(FT[1] * 12 * DPI); u = cw / 9600      # u: every measure below was set on the 9600 wide file
    k = min(cw * .98 / (x1 - x0), ch * 5840 / 7200 / (y1 - y0)); gw, gh = round((x1 - x0) * k), round((y1 - y0) * k)
    A_ = cl(cv2.resize(a, (gw, gh), interpolation=cv2.INTER_CUBIC)); A_ = cl((A_ - .06) / .88); R_ = cv2.resize(r, (gw, gh), interpolation=cv2.INTER_LANCZOS4); R_ += (R_ - G(R_, 1.6 * k)) * .30 * (A_ > .97)[..., None]
    can = np.full((ch, cw, 3), 255, np.float32); px, py = (cw - gw) // 2, round(ch * 7090 / 7200) - gh; edge = int(py + (d['rail'] + 150 - y0) * k)      # the red carpet starts just behind the back legs of the chairs
    rng = np.random.default_rng(7); fh = ch - edge; v = np.linspace(0, 1, fh, dtype=np.float32)[:, None]
    wool = cv2.GaussianBlur(rng.normal(0, 1, (fh, cw)).astype(np.float32), (0, 0), sigmaX=2.6, sigmaY=1.1); wool /= wool.std(); cloud = cv2.resize(rng.normal(0, 1, (6, 26)).astype(np.float32), (cw, fh), interpolation=cv2.INTER_CUBIC)
    lum = (1 - .10 * np.abs(np.linspace(-1, 1, cw, dtype=np.float32))[None] ** 2) * (.93 + .13 * v) + wool * .030 + cloud * .018
    floor = np.dstack([lum * c_ for c_ in job.conf['carpet']])
    q = 4; la = cv2.resize(A_, (gw // q, gh // q), interpolation=cv2.INTER_AREA); hh = la.shape[0]; sa = np.zeros((ch // q, cw // q), np.float32); Y, X = py // q, px // q
    foot = la - np.minimum(la, np.roll(la, -12, 0)); foot[:int((edge - py) / q) - 4] = 0; sa[Y:Y + hh, X:X + la.shape[1]] = np.maximum(foot, 0); body = np.zeros_like(sa); body[Y:Y + hh, X:X + la.shape[1]] = la
    sh = cv2.GaussianBlur(sa, (0, 0), sigmaX=24, sigmaY=8) * 1.05 + cv2.GaussianBlur(sa, (0, 0), sigmaX=8, sigmaY=3) * .55 + cv2.GaussianBlur(body, (0, 0), sigmaX=60, sigmaY=22) * .22
    sh = cv2.resize(np.roll(sh, 3, 0), (cw, ch), interpolation=cv2.INTER_LINEAR)[edge:]; floor *= (1 - cl(sh, 0, .62))[..., None]
    can[edge:] = floor; can[edge - 2:edge + 1] = can[edge + 1:edge + 2] * np.array([.25, .6, 1.])[:, None, None] + 255 * (1 - np.array([.25, .6, 1.])[:, None, None])
    for f, (x, y, w_) in (('logo', (975, 218, 1200)), ('head', (2330, 400, 4940)), (f'badge_{n}', (7455, 190, 1130))):                  # the school's own logo, name and class badge
        if not os.path.exists(job.work(f'{f}.png')): continue
        x, y, w_ = (round(v_ * u) for v_ in (x, y, w_)); g_ = Image.open(job.work(f'{f}.png')).convert('RGBA'); g_ = np.asarray(g_.resize((w_, round(g_.height * w_ / g_.width)), Image.LANCZOS), np.float32); m_ = g_[..., 3:] / 255; s_ = np.s_[y:y + g_.shape[0], x:x + w_]; can[s_] = g_[..., :3] * m_ + can[s_] * (1 - m_)
    # the people come last, in front of the logo's white box: a tall boy's hair may reach beside it
    sl = np.s_[py:py + gh, px:px + gw]; can[sl] = R_ * A_[..., None] + can[sl] * (1 - A_[..., None])
    o = cl(can + .5, 0, 255).astype(np.uint8)
    Image.fromarray(o).save(job.out(os.path.splitext(job.photos()[n][0])[0] + ' %gx%g ft.jpg' % tuple(FT)), quality=95, subsampling=0, dpi=(DPI, DPI), icc_profile=SRGB)
    cv2.imwrite(job.work(f'{n}_preview.jpg'), cv2.resize(o, (2000, round(2000 * ch / cw)), interpolation=cv2.INTER_AREA)[..., ::-1], [1, 93]); json.dump({'k': k, 'x0': int(x0), 'y0': int(y0), 'px': px, 'py': py, 'faces': len(fl), 'used': len(ok)}, open(job.work(f'{n}.json'), 'w')); print(n, len(ok), 'faces, light', round(m0), '->', round(m2), '| shirts', round(c0), '->', round(c1), '| group', round((x1 - x0) * k / cw * 100), 'percent wide', flush=True)
    return o
