"""Gemini's generative fill (3 Dec 2026, the owner: "connect Gemini once for generative content"). Claude finds and
judges, our own code paints, and what our own tools could not clean (Claude's check says it can still be seen or
looks wrong, or the spot is too big for our rebuild) goes to Gemini:
1. Gemini gets a square close-up around the spot with the spot itself cut out in flat magenta, and paints the hole.
2. Our code takes back only the hole from its picture (lined up with ours first), sets its light to the backdrop
   right around it and tops up the grain. The people are never touched. A picture that left the hole, moved, or
   changed the photo around the spot is not used.
3. Claude checks it like every other repair (eyes.py); one that is not clean is undone.
Connected once: the owner pastes a Gemini API key in Settings > Gemini; it is kept in data/secrets.json with the model
picked then. Without a key, with gemini.on false in config/look.json, REDPHOTO_GEMINI=0, or in the self test, photos come
out as before. A fill's pixels are kept with the photo's Claude decisions (REDPHOTO_ENGINE_DATA/eyes), so Less or More of the
same photo does not ask Gemini again."""
import base64
import io
import json
import os
import time
import urllib.error
import urllib.request

import cv2
import numpy as np
from PIL import Image

from . import backdrop, photo

HERE = os.path.dirname(os.path.abspath(__file__))
API = 'https://generativelanguage.googleapis.com/v1beta'
# context: the close-up is this many times the spot; least: the close-up's smallest side (share of the long side,
# and pixels); most: the largest spot (share of the frame); send: the close-up's side as sent (2048 with a Pro model);
# shift: the most Gemini's picture may be moved (share of the close-up); outside: how far the photo around the spot
# may change (grey levels, after the light shift is taken out); cost: US dollars a picture, Google's list price
CFG = {'on': True, 'model': '', 'timeout': 180, 'context': 2.4, 'least': 0.06, 'least_px': 320, 'most': 0.06,
       'send': 1024, 'send_pro': 2048, 'shift': 0.04, 'outside': 10.0, 'grow': 0.002, 'feather': 0.0015,
       'ring': 0.008, 'grain': 0.85, 'cost': 0.039, 'cost_pro': 0.134}
try:
    CFG.update({k: v for k, v in json.load(open(os.path.join(HERE, '..', 'config', 'look.json'), encoding='utf-8')).get('gemini', {}).items()
                if not k.startswith('_')})
except Exception:
    pass
HOLE = (255, 0, 255)
PAINT = None            # tests put a stand-in here: PAINT(PIL image, words) -> PIL image (the call to Google)

PROMPT = """This is a close-up from a portrait studio photo. The flat magenta area is a hole where {what} was taken out.
Paint only the hole so that the {surface} around it simply carries on through it: the same colour, light, clouds,
texture and grain, as if nothing had ever been there. If the line where the backdrop cloth meets the floor runs through
the hole, carry it straight on. Put nothing new in the hole: no object, no shadow, no person, no part of anyone's
clothes or feet. Keep everything outside the hole exactly as it is, with the same framing and size."""
SURFACE = {'carpet': 'floor carpet', 'cloth': 'backdrop cloth', 'wall': 'wall'}


class GeminiError(RuntimeError):
    pass


def _secrets():
    data = os.environ.get('REDPHOTO_ENGINE_DATA')
    if not data:
        return {}
    try:
        return json.load(open(os.path.join(data, 'secrets.json'), encoding='utf-8'))
    except Exception:
        return {}


def ready():
    """Gemini paints when it is on, not turned off for this run (REDPHOTO_GEMINI=0, the self test) and connected."""
    if PAINT is not None:
        return bool(CFG.get('on'))
    if not CFG.get('on') or os.environ.get('REDPHOTO_GEMINI') == '0' or os.environ.get('REDPHOTO_TEST') == '1':
        return False
    return bool(_secrets().get('geminiKey'))


def model():
    return CFG.get('model') or _secrets().get('geminiModel') or 'gemini-2.5-flash-image'


def call(im, words, size=None, aspect='1:1'):
    """One picture from Gemini: im (PIL) and the words in, a PIL picture out. Raises GeminiError."""
    if PAINT is not None:
        return PAINT(im, words)
    key = _secrets().get('geminiKey')
    if not key:
        raise GeminiError('Gemini is not connected')
    b = io.BytesIO()
    im.save(b, 'PNG')
    gen = {'responseModalities': ['IMAGE'], 'imageConfig': {'aspectRatio': aspect}}
    if size:
        gen['imageConfig']['imageSize'] = size
    body = {'contents': [{'role': 'user', 'parts': [
        {'inlineData': {'mimeType': 'image/png', 'data': base64.b64encode(b.getvalue()).decode()}}, {'text': words}]}],
        'generationConfig': gen}
    base = os.environ.get('REDPHOTO_GEMINI_API') or API
    req = urllib.request.Request(f'{base}/models/{model()}:generateContent', data=json.dumps(body).encode(), method='POST',
                                 headers={'Content-Type': 'application/json', 'x-goog-api-key': key})
    try:
        with urllib.request.urlopen(req, timeout=CFG['timeout']) as r:
            d = json.loads(r.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        msg = e.read().decode('utf-8', 'replace')
        try:
            msg = json.loads(msg)['error']['message']
        except Exception:
            pass
        raise GeminiError(f'Gemini {e.code}: {msg}'[:200])
    except Exception as e:
        raise GeminiError(f'Gemini: {e}'[:200])
    for c in d.get('candidates') or []:
        for p in (c.get('content') or {}).get('parts') or []:
            data = (p.get('inlineData') or p.get('inline_data') or {}).get('data')
            if data:
                return Image.open(io.BytesIO(base64.b64decode(data))).convert('RGB')
    why = (d.get('promptFeedback') or {}).get('blockReason') or ((d.get('candidates') or [{}])[0].get('finishReason')) or 'none'
    raise GeminiError(f'Gemini gave no picture ({why})')


def _grey(a):
    return a.mean(axis=2)


def fill(f, hole, people, core, S, what='', surface=''):
    """Gemini paints hole (bool, whole frame) on f (float RGB, whole frame). people: the people with a margin (the
    light is never taken from there); core: the people themselves (never changed). Returns (patch, why): patch is
    {'win': [x0, y0, x1, y1], 'rgb': float window, 'a': float window 0 to 1, 'cost', 'seconds'}, or None with the
    reason its picture was not used. Raises GeminiError when Gemini cannot be reached."""
    t0 = time.time()
    H, W = hole.shape
    hole = hole & ~core
    ys, xs = np.nonzero(hole)
    if not len(ys):
        return None, 'nothing to paint'
    hx0, hx1, hy0, hy1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
    hs = max(hx1 - hx0, hy1 - hy0)
    side = int(min(H, W, max(CFG['context'] * hs, CFG['least'] * S, CFG['least_px'])))
    if hs > side / 1.6 or hole.sum() > CFG['most'] * H * W:
        return None, 'too big'
    X0 = int(np.clip((hx0 + hx1) / 2 - side / 2, 0, W - side))
    Y0 = int(np.clip((hy0 + hy1) / 2 - side / 2, 0, H - side))
    X1, Y1 = X0 + side, Y0 + side
    win = f[Y0:Y1, X0:X1].astype(np.float32)
    hw = backdrop._grow(hole[Y0:Y1, X0:X1], max(1.0, S * CFG['grow'])) & ~core[Y0:Y1, X0:X1]
    send = np.clip(win + 0.5, 0, 255).astype(np.uint8)
    send[hw] = HOLE
    pro = 'pro' in model().lower()
    n, size = (CFG['send_pro'], '2K') if pro and side > CFG['send'] * 1.1 else (CFG['send'], None)
    im = Image.fromarray(send)
    if side > n:
        im = im.resize((n, n), Image.LANCZOS)
    words = PROMPT.format(what=(what or 'a mark').strip().rstrip('.'), surface=SURFACE.get(surface, 'backdrop and floor'))
    got = call(im, words, size)
    cost = CFG['cost_pro'] if pro else CFG['cost']
    g = np.asarray(got.resize((side, side), Image.LANCZOS), dtype=np.float32)

    # lined up with ours: the photo around the spot decides (the hole itself set to plain grey in both)
    away = ~backdrop._grow(hw, 0.03 * side)
    if away.mean() < 0.2:
        return None, 'too little photo around the spot'
    wg, gg = _grey(win), _grey(g)
    fill_ = float(np.median(wg[away]))
    a_ = cv2.GaussianBlur(np.where(away, wg, fill_).astype(np.float32), (0, 0), 1.5)
    b_ = cv2.GaussianBlur(np.where(away, gg, fill_).astype(np.float32), (0, 0), 1.5)
    han = cv2.createHanningWindow((side, side), cv2.CV_32F)
    (dx, dy), _resp = cv2.phaseCorrelate(a_, b_, han)
    if np.hypot(dx, dy) > CFG['shift'] * side:
        return None, 'Gemini moved the picture'
    if np.hypot(dx, dy) > 0.5:
        g = cv2.warpAffine(g, np.float32([[1, 0, -dx], [0, 1, -dy]]), (side, side), flags=cv2.INTER_LINEAR,
                           borderMode=cv2.BORDER_REPLICATE)
        gg = _grey(g)
    d = cv2.GaussianBlur(gg - wg, (0, 0), 3)
    d -= float(np.median(d[away]))
    if float(np.abs(d[away]).mean()) > CFG['outside']:
        return None, 'Gemini changed the photo around the spot'
    m = (g[..., 0] > 180) & (g[..., 2] > 180) & (g[..., 1] < 90) & (g[..., 0] - g[..., 1] > 110)
    if (m & hw).sum() > 0.01 * max(1, hw.sum()):
        return None, 'Gemini left the hole'

    # its light set to ours: the difference on a ring right around the hole, carried smoothly into it
    pw = people[Y0:Y1, X0:X1]
    ring = backdrop._grow(hw, max(3.0, S * CFG['ring'])) & ~hw & ~pw
    if ring.sum() >= 50:
        sig = max(2.0, 0.35 * hs)
        w8 = cv2.GaussianBlur(ring.astype(np.float32), (0, 0), sig)
        diff = np.where(ring[..., None], win - g, 0).astype(np.float32)
        num = cv2.GaussianBlur(diff, (0, 0), sig)
        g = g + num / np.maximum(w8, 1e-4)[..., None] * (w8 > 1e-3)[..., None]
        # the grain topped up to ours where Gemini's is finer (its picture is smaller than the photo)
        fine = lambda a: a - cv2.GaussianBlur(a, (0, 0), 1.0)
        so, sg = float(fine(wg)[ring].std()), float(fine(_grey(g))[hw].std())
        if sg < CFG['grain'] * so:
            rng = np.random.default_rng(int(hs) * 7919 + X0)
            nz = cv2.GaussianBlur(rng.normal(0, 1, (side, side)).astype(np.float32), (0, 0), 0.5)
            nz *= np.sqrt(so * so - sg * sg) / max(1e-6, float(nz.std()))
            g = g + nz[..., None]
    a = cv2.GaussianBlur(backdrop._grow(hw, max(1.0, S * CFG['feather'])).astype(np.float32), (0, 0), max(0.8, S * CFG['feather'] / 2))
    a = np.where(hw, 1.0, a)
    a[core[Y0:Y1, X0:X1]] = 0.0
    # kept as they will be stored (whole levels, alpha in 255ths), so a cached photo comes out the same
    rgb = np.clip(np.round(g), 0, 255).astype(np.float32)
    a = np.round(np.clip(a, 0, 1) * 255) / 255.0
    return {'win': [X0, Y0, X1, Y1], 'rgb': rgb, 'a': a.astype(np.float32), 'cost': cost,
            'seconds': round(time.time() - t0, 1)}, ''


def paste(f, p):
    """A fill put on f (float, whole frame): a new picture."""
    X0, Y0, X1, Y1 = p['win']
    a = p['a'][..., None]
    out = f.copy()
    out[Y0:Y1, X0:X1] = f[Y0:Y1, X0:X1] * (1 - a) + p['rgb'] * a
    return out


def save(p, path):
    rgba = np.dstack([p['rgb'].astype(np.uint8), np.round(p['a'] * 255).astype(np.uint8)])
    Image.fromarray(rgba, 'RGBA').save(path)


def load(path, win):
    a = np.asarray(Image.open(path).convert('RGBA'))
    return {'win': list(win), 'rgb': a[..., :3].astype(np.float32), 'a': a[..., 3].astype(np.float32) / 255.0}


# ---------------------------------------------------------------- the background, by Gemini (4 Dec 2026)
# The owner: "use Gemini just to change the background, just to change the background, nothing else." Gemini gets the
# whole photo and is asked to carry the studio's own backdrop over everything behind the people (lamps, umbrellas,
# stands, black studio, curtains, walls). Our code lines its picture up with the photo on the people and takes back
# only the background: every person's pixels come from the camera photo (then our own colour, retouch and glow).
BG_PROMPT = """Edit this exact photo. It is from a portrait studio. Change only the background behind the people and nothing else.
Keep the studio's own backdrop that is already visible behind them: the same painted cloth with soft clouds, in the same colours, the same soft light and the same darkness, falling off to near black towards the edges as it does in the photo. Carry that same backdrop over everything that is not the backdrop: lamps, umbrellas, softboxes, light stands, black studio areas, curtains, cables, walls and the bare floor, so the whole background is that one backdrop from edge to edge, with the same floor carpet where the floor is.
Keep the people exactly as they are, pixel for pixel: the same faces, skin, hair, clothes, hands, poses, sizes and positions. Keep the chair or stool they sit on.
Keep the framing exactly the same: do not zoom in or out, do not crop, do not move anyone, no border, no text, no logo. The picture must line up with the original."""
ASPECTS = {'1:1': 1.0, '2:3': 2 / 3, '3:2': 1.5, '3:4': 0.75, '4:3': 4 / 3, '4:5': 0.8, '5:4': 1.25, '9:16': 9 / 16, '16:9': 16 / 9}
BG = {'send': 1024, 'send_pro': 2048, 'size_pro': '2K', 'scale': (0.7, 1.6), 'angle': 3.0, 'inliers': 40,
      'feather': 0.0015, 'grain': 0.85, 'tries': 2, 'view': 1200,
      'ghost_near': 0.03, 'ghost_thick': 0.04, 'close': 900, 'ring': (0.01, 0.08), 'tone_k': (0.35, 1.6)}
# the pink way (4 Dec 2026, the user: "aside from the people, make the entire background pink and then add the new
# background"): Gemini gets the people as shot on flat pink, so there is no lamp, wall or curtain left for it to keep,
# and paints one new studio backdrop into the pink. 'whole' is the older way: the photo as shot, "change the background".
BG['method'] = 'pink'
PINK = (255, 0, 255)
PINK_PROMPT = """This is a photo from a portrait studio. Everything that is flat pink is empty: the people were cut out and everything behind them was taken away.
Fill all of the pink with one portrait studio backdrop from edge to edge: a dark hand painted canvas backdrop in deep navy blue and charcoal, with soft smoky clouds of muted blue grey and a little dark rust red, evenly and softly lit, only a little darker towards the edges and corners, with no glow, rim of light or outline around the people. Where the people's feet are in the picture, they stand on a plain dark blue grey studio carpet that meets the backdrop in a soft line behind them, with a soft natural shadow under them. Leave no pink anywhere, also not between arms, legs, hair and fingers.
Keep the people exactly as they are, pixel for pixel: the same faces, skin, hair, clothes, hands, poses, sizes and positions, and the seat they sit on. Never draw any part of a person into the pink: no extra legs, feet, arms, hair or clothes beyond what is there. If someone sits and the seat under them is pink, put a plain dark wooden stool there. Add nothing else: no lamp, light stand, umbrella, curtain, wall, door, window, furniture, plant, object, text or logo.
Keep the framing exactly the same: do not zoom in or out, do not crop, do not move anyone, no border. The picture must line up with the original."""
BG.update({'pink_cut': 0.5, 'pink_left': 0.002, 'pink_near': 0.008, 'thin_gap': 0.02, 'halo': 0.012, 'halo_tol': 6.0, 'far_min': 0.85, 'far_blur': 0.06, 'far_gain': 1.6, 'pink_ghost_near': 0.06})


def pink():
    return (CFG.get('bg_method') or BG['method']) == 'pink'
BG_CHECK = """Image 1 is a photo from a portrait studio as it was shot. Image 2 is the same photo after its background was changed;
the people in it are the same pixels as in image 1. Judge only the background of image 2, not the people.
It is clean only if everything behind and around the people is one studio backdrop (painted cloth, and the floor or carpet
under them) from edge to edge, natural and even. It is not clean if you can see any of these in image 2: a lamp, umbrella,
softbox, light stand, curtain, wall, door, window, frame, cable, a black studio area, anything new that is not in image 1
(an object, a plant, a person, a pattern), a seam, smear, blur patch or repeated texture, or a hard or glowing edge around
the people that makes them look cut out.
When there are images 3 and 4, they are a close-up of one head before and after, at full size. It is not clean if the hair,
an ear or the face's outline in image 4 has a dark or light outline, a halo, steps, a straight cut, or a second faint copy
of the hair, an ear or the head beside it.
Give the verdict "clean" when none of these are there. Give "small" when the only flaw is one small thing a customer would
hardly see in the print, away from every head: a small speck or smudge on the floor, a corner a little darker than the
rest, a small thing by someone's feet. Give "not clean" for anything else, and always for a lamp, stand, curtain, wall, a
black studio area, a seam, or any outline, halo or faint copy at a head."""
BG_CHECK_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['verdict', 'why'],
                   'properties': {'verdict': {'type': 'string', 'enum': ['clean', 'small', 'not clean']},
                                  'why': {'type': 'string', 'maxLength': 200}}}


def bg_on():
    return ready() and CFG.get('background', True)


def background(rgb, person, face_list=None):
    """Gemini changes the background of rgb (uint8, whole photo); person: 0 to 1 (the people, kept as shot).
    Returns (picture, info) or (None, why). Raises GeminiError when Gemini cannot be reached."""
    import math
    t0 = time.time()
    H, W = rgb.shape[:2]
    pro = 'pro' in model().lower()
    long_ = BG['send_pro'] if pro else BG['send']
    s = long_ / max(H, W)
    small = Image.fromarray(rgb).resize((max(8, round(W * s)), max(8, round(H * s))), Image.LANCZOS)
    aspect = min(ASPECTS, key=lambda k: abs(math.log(ASPECTS[k] / (W / H))))
    pink_ = pink()
    if pink_:                                   # the people as shot, everything else flat pink
        sa = np.asarray(small).copy()
        ps = cv2.resize(np.clip(person, 0, 1).astype(np.float32), small.size, interpolation=cv2.INTER_AREA)
        sa[ps < BG['pink_cut']] = PINK
        small = Image.fromarray(sa)
    why, cost, best = 'no try', 0.0, None
    for t in range(BG['tries']):
        g = call(small, PINK_PROMPT if pink_ else BG_PROMPT, BG['size_pro'] if pro else None, aspect)
        cost += CFG['cost_pro'] if pro else CFG['cost']
        out, info = composite(rgb, person, small, g, face_list, pink_)
        if out is None:
            why = info
            continue
        verdict, note, c2 = bg_check(rgb, out, face_list)
        cost += c2
        if verdict == 'clean':
            info.update({'seconds': round(time.time() - t0, 1), 'cost': round(cost, 3), 'model': model(), 'tries': t + 1,
                         'checked': note})
            return out, info
        why = 'your agent: ' + note
        if verdict == 'small' and best is None:            # one more try for a clean one; else this one is kept, far
            best = (out, info, note, t)                     # better than our own clean-up
    if best is not None:
        out, info, note, t = best
        info.update({'seconds': round(time.time() - t0, 1), 'cost': round(cost, 3), 'model': model(), 'tries': BG['tries'],
                     'checked': 'a small flaw: ' + note})
        return out, info
    return None, why


def bg_check(before, after, face_list=None):
    """Your agent looks at Gemini's background (Sonnet): one clean backdrop, nothing added, and a close-up of the
    biggest head for its edge. Returns (verdict: clean, small or not clean, why, cost). Without the agent (signed out,
    off, the self test) it is not checked."""
    from . import eyes
    if not eyes.ready():
        return 'clean', 'not checked', 0.0
    v = BG['view']
    ims = []
    for a in (before, after):
        im = Image.fromarray(a)
        im.thumbnail((v, v), Image.LANCZOS)
        ims.append(im)
    if face_list:
        H, W = before.shape[:2]
        f = max(face_list, key=lambda f: f['w'] * f['h'])
        x, y, fw, fh = f['x'] * W, f['y'] * H, f['w'] * W, f['h'] * H
        box = (int(max(0, x - 0.6 * fw)), int(max(0, y - 0.7 * fh)), int(min(W, x + 1.6 * fw)), int(min(H, y + 1.2 * fh)))
        if box[2] - box[0] > 32 and box[3] - box[1] > 32:
            for a in (before, after):
                im = Image.fromarray(a).crop(box)
                im.thumbnail((BG['close'], BG['close']), Image.LANCZOS)
                ims.append(im)
    try:
        ans, cost = eyes._ask('background', ims, BG_CHECK, BG_CHECK_SCHEMA, eyes.CFG['check'])
    except Exception as e:
        return 'clean', f'not checked ({e})'[:120], 0.0
    v = ans.get('verdict')
    if v not in ('clean', 'small', 'not clean'):
        v = 'clean' if ans.get('clean') is True else 'not clean'
    return v, str(ans.get('why') or '')[:200], cost


def faces_box(face_list, W, H):
    """Every face's own skin (inside the face box: eyes, nose, mouth, cheeks, chin), as a mask: always the camera's own
    pixels, whatever the cut-out says. Its outline and the hair are left to the cut-out's soft edge (a hard box there
    showed as a straight seam in the hair)."""
    m = np.zeros((H, W), bool)
    for f in face_list or []:
        x0, x1 = int((f['x'] + 0.1 * f['w']) * W), int((f['x'] + 0.9 * f['w']) * W)
        y0, y1 = int((f['y'] + 0.05 * f['h']) * H), int((f['y'] + 1.0 * f['h']) * H)
        m[max(0, y0):max(0, y1), max(0, x0):max(0, x1)] = True
    return m


def smooth_bg(img, m, S):
    """The backdrop of img smoothed and carried in over the people (where m is False), at 1/8 size: what is behind a
    see-through edge. img float32 HxWx3, m bool (the backdrop)."""
    H, W = img.shape[:2]
    sz = (max(8, W // 8), max(8, H // 8))
    ms = (cv2.resize(m.astype(np.float32), sz, interpolation=cv2.INTER_AREA) > 0.999).astype(np.float32)
    x = cv2.resize(img, sz, interpolation=cv2.INTER_AREA)
    sig = max(2.0, S / 8 * 0.012)
    num = cv2.GaussianBlur(x * ms[..., None], (0, 0), sig)
    den = cv2.GaussianBlur(ms, (0, 0), sig)[..., None]
    return cv2.resize(num / np.maximum(den, 1e-4), (W, H), interpolation=cv2.INTER_LINEAR)


def composite(rgb, person, small, g, face_list=None, pink=False):
    """Gemini's picture g lined up with the photo on the people (SIFT, a similarity), then only the background taken
    from it (blend): the people (person, soft edge) stay exactly as shot. pink: it was sent the people on flat pink.
    Returns (picture, info) or (None, why)."""
    H, W = rgb.shape[:2]
    sa = np.asarray(small.convert('RGB'))
    sh, sw = sa.shape[:2]
    ga = np.asarray(g.convert('RGB').resize((sw, sh), Image.LANCZOS))   # its own size back to what was sent
    pm_s = cv2.resize(np.clip(person, 0, 1).astype(np.float32), (sw, sh), interpolation=cv2.INTER_AREA)
    sift = cv2.SIFT_create(6000)
    look_at = cv2.dilate((pm_s > 0.5).astype(np.uint8), np.ones((15, 15), np.uint8))   # the people: Gemini keeps them
    k1, d1 = sift.detectAndCompute(cv2.cvtColor(sa, cv2.COLOR_RGB2GRAY), look_at)
    k2, d2 = sift.detectAndCompute(cv2.cvtColor(ga, cv2.COLOR_RGB2GRAY), None)
    if os.environ.get('REDPHOTO_GEMINI_DEBUG'):
        print('gemini bg points:', len(k1), len(k2), sa.shape, ga.shape, int(look_at.sum()), flush=True)
    if d1 is None or d2 is None or len(k1) < 20 or len(k2) < 20:
        return None, 'Gemini\'s picture could not be lined up'
    good = [m for m, n in cv2.BFMatcher().knnMatch(d2, d1, k=2) if m.distance < 0.75 * n.distance]
    if os.environ.get('REDPHOTO_GEMINI_DEBUG'):
        print('gemini bg lining up:', len(k1), len(k2), len(good), flush=True)
    if len(good) < BG['inliers']:
        return None, 'Gemini\'s picture could not be lined up'
    src = np.float32([k2[m.queryIdx].pt for m in good])
    dst = np.float32([k1[m.trainIdx].pt for m in good])
    M, inl = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=3.0, maxIters=5000)
    if M is None or int(inl.sum()) < BG['inliers']:
        return None, 'Gemini\'s picture could not be lined up'
    scale = float(np.hypot(M[0, 0], M[1, 0]))
    angle = float(np.degrees(np.arctan2(M[1, 0], M[0, 0])))
    if not BG['scale'][0] <= scale <= BG['scale'][1] or abs(angle) > BG['angle']:
        return None, f'Gemini moved the picture too much (scale {scale:.2f}, turn {angle:.1f})'
    # straight to full size: Gemini's picture into the photo's frame
    F = M.copy()
    F[:, :2] *= W / sw
    F[:, 2] *= W / sw
    G = cv2.warpAffine(ga, F, (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    reach = cv2.warpAffine(np.full(ga.shape[:2], 255, np.uint8), F, (W, H), flags=cv2.INTER_NEAREST) > 128
    if not reach.all():
        # a thin strip along the frame's edge that Gemini's picture does not reach (it kept the framing to a few
        # pixels): its own edge carried on. Painting it with our full size fill took up to 9 minutes a photo.
        gap = cv2.distanceTransform((~reach[::8, ::8]).astype(np.uint8), cv2.DIST_L2, 3).max() * 8
        if gap <= BG['thin_gap'] * max(H, W):
            reach[:] = True
    # Gemini's own people (its cut-out of its picture, lined up the same way): for the ghosts in blend
    gp, _ = photo.person_mask(Image.fromarray(ga))
    Fq = F.copy()
    Fq /= GHOST_Q
    gpq = cv2.warpAffine(gp.astype(np.float32), Fq, (max(8, W // GHOST_Q), max(8, H // GHOST_Q)), flags=cv2.INTER_LINEAR)
    del gp
    out, info = blend(rgb, person, G, reach, face_list, gpq, pink)
    if out is None:
        return None, info
    info.update({'scale': round(scale, 3), 'turn': round(angle, 2), 'matched': int(inl.sum())})
    return out, info


GHOST_Q = 4


def blend(rgb, person, G, reach, face_list=None, gpq=None, pink=False):
    """The new backdrop G (uint8, the photo's size, lined up; reach: where it has picture) behind the people as shot.
    gpq: the new picture's own people at 1/GHOST_Q (None: it has none). Returns (picture, info) or (None, why)."""
    H, W = rgb.shape[:2]
    pp = np.clip(person, 0, 1).astype(np.float32)
    S = max(H, W)
    pink_info = None
    if pink:
        # pink Gemini left: a speck or a thin line along the people's outline is painted from the backdrop around
        # it; more than a little means it did not fill the background, and its picture is not used
        mn = np.minimum(G[..., 0], G[..., 2]).astype(np.int16)
        pk = ((mn - G[..., 1]) > 60) & (mn > 100)
        del mn
        q4 = (max(8, W // 4), max(8, H // 4))                # a thin line along the outline is painted over below;
        r4 = max(3, int(BG['pink_near'] * S / 4)) | 1         # pink away from the people is a background not painted
        near4 = cv2.dilate((cv2.resize(pp, q4, interpolation=cv2.INTER_AREA) > 0.05).astype(np.uint8),
                           cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (r4, r4)))
        bgz = reach & (cv2.resize(near4, (W, H), interpolation=cv2.INTER_NEAREST) == 0)
        del near4
        left = float((pk & bgz).sum()) / max(1, int(bgz.sum()))
        del bgz
        if left > BG['pink_left']:
            return None, f'Gemini left pink ({left:.1%} of the background)'
        pink_info = round(left, 5)
        if pk.any():
            r = max(3, int(S * 0.002)) | 1
            pkd = cv2.dilate(pk.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (r, r))).astype(bool)
            fillc = smooth_bg(G.astype(np.float32), reach & ~pkd & (pp < 0.02), S)
            G = G.copy()
            G[pkd] = np.clip(fillc[pkd] + 0.5, 0, 255).astype(np.uint8)
            del fillc, pkd
        del pk
    a = 1.0 - cv2.GaussianBlur(pp, (0, 0), max(1.0, S * BG['feather']))
    a = np.minimum(a, 1.0 - pp)                             # the people's own edge stays theirs
    fb = faces_box(face_list, W, H)                          # faces 100 percent the camera's (the backdrop a face box
    core = (pp > 0.99) | (fb & (pp > 0.5))                   # takes in beside a jaw is not face) and everyone solidly
                                                             # inside the cut-out
    a[core] = 0.0
    out = rgb.astype(np.float32)
    Gf = G.astype(np.float32)
    # the studio's darkness: the new backdrop is brought to the camera's own tone around the people (a ring of clean
    # cloth beside them), so it stays the studio's look and the hair's edge, shot against that dark cloth, sits in it
    # without an outline. The new backdrop's texture and its clean-up stay; only its brightness and colour move.
    dist = cv2.distanceTransform((cv2.resize(pp, (max(8, W // 8), max(8, H // 8)), interpolation=cv2.INTER_AREA) < 0.05)
                                 .astype(np.uint8), cv2.DIST_L2, 3) * 8
    ring = cv2.resize(((dist > BG['ring'][0] * S) & (dist < BG['ring'][1] * S)).astype(np.uint8), (W, H),
                      interpolation=cv2.INTER_NEAREST).astype(bool) & reach & (pp < 0.02)
    tone_info = None
    if ring.sum() > 5000:
        for c in range(3):
            cv_, gv = out[..., c][ring], Gf[..., c][ring]
            c50, g50 = float(np.median(cv_)), float(np.median(gv))
            cr = float(np.percentile(cv_, 90) - np.percentile(cv_, 10))
            gr = float(np.percentile(gv, 90) - np.percentile(gv, 10))
            k = float(np.clip(cr / max(gr, 1.0), BG['tone_k'][0], BG['tone_k'][1]))
            Gf[..., c] = (Gf[..., c] - g50) * k + c50
        tone_info = round(float(np.median(Gf.mean(2)[ring]) - np.median(out.mean(2)[ring])), 1)
        # and no darker towards the edges than the studio leaves them: on their own edits the backdrop far from the
        # people is about as bright as beside them (1226: theirs 47 far, 56 near; Gemini's fall-off made ours 15)
        lo = BG['far_min'] * float(np.median(out.mean(2)[ring]))
        bgk = (pp < 0.02) & reach
        if lo > 2 and bgk.sum() > 5000:
            sz = (max(8, W // 16), max(8, H // 16))
            ms = (cv2.resize(bgk.astype(np.float32), sz, interpolation=cv2.INTER_AREA) > 0.999).astype(np.float32)
            sig = max(2.0, S / 16 * BG['far_blur'])
            lum = cv2.GaussianBlur(cv2.resize(Gf.mean(2), sz, interpolation=cv2.INTER_AREA) * ms, (0, 0), sig)
            lum = lum / np.maximum(cv2.GaussianBlur(ms, (0, 0), sig), 1e-4)
            gain = cv2.resize(np.clip(lo / np.maximum(lum, 1.0), 1.0, BG['far_gain']).astype(np.float32), (W, H), interpolation=cv2.INTER_LINEAR)
            Gf *= gain[..., None]
            tone_info = [tone_info, round(float(gain.max()), 2)]
            del gain, lum, ms
        del bgk
    del ring
    # a light rim round the people (Gemini paints a glow along a cut-out's outline, or its own head a little off): right
    # beside them its backdrop may be no lighter than the backdrop just beyond. Darker clouds there stay as painted.
    hb = BG['halo'] * S
    far = cv2.resize((dist >= hb).astype(np.uint8), (W, H), interpolation=cv2.INTER_NEAREST).astype(bool) & reach & (pp < 0.02)
    wh = cv2.resize(np.clip((hb - dist) / (0.4 * hb), 0, 1).astype(np.float32), (W, H), interpolation=cv2.INTER_LINEAR)
    halo_info = None
    if far.sum() > 5000 and wh.max() > 0:
        lift = (Gf - smooth_bg(Gf, far, S)).mean(2) - BG['halo_tol']
        lift = np.maximum(lift, 0) * wh
        halo_info = round(float(lift[(wh > 0.5) & (pp < 0.5)].mean()) if ((wh > 0.5) & (pp < 0.5)).any() else 0.0, 2)
        Gf -= lift[..., None]
        del lift
    del far, wh, dist
    # the camera's grain on the new background (Gemini's picture is smaller than the photo, so finer grain is gone)
    bgm = (pp < 0.05) & reach
    so = 2.0
    if bgm.sum() > 5000:
        hp = lambda x: x - cv2.GaussianBlur(x, (0, 0), 1.5)
        so = float(hp(out.mean(2))[bgm].std())
        sg = float(hp(Gf.mean(2))[bgm].std())
        if sg < BG['grain'] * so:
            rng = np.random.default_rng(7)
            Gf = Gf + rng.normal(0, np.sqrt(max(0.0, so * so - sg * sg)), (H, W, 1)).astype(np.float32)
    del bgm
    # Gemini's own people: where its picture has a person and ours has backdrop close by (an ear or a curl it drew a
    # little bigger or moved), its person would show as a ghost beside ours. Thin pieces near our people are found
    # with its own cut-out and given our backdrop instead; a thick piece (a chair it kept) is left. The pink way: it
    # had only pink beside our people, so every piece of its people there is its own (a head drawn bigger, legs it
    # went on drawing) and goes, thick or thin, filled from its own backdrop around it.
    q = GHOST_Q
    wq, hq = max(8, W // q), max(8, H // q)
    if gpq is None:
        gpq = np.zeros((hq, wq), np.float32)
    ppq = cv2.resize(pp, (wq, hq), interpolation=cv2.INTER_AREA)
    near = cv2.distanceTransform((ppq < 0.5).astype(np.uint8), cv2.DIST_L2, 3) <= BG['pink_ghost_near' if pink else 'ghost_near'] * S / q
    ghost = ((gpq > 0.15) & (ppq < 0.3) & near).astype(np.uint8)
    if not pink:
        r = max(3, int(BG['ghost_thick'] * S / q)) | 1
        thick = cv2.dilate(cv2.morphologyEx(ghost, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (r, r))),
                           np.ones((5, 5), np.uint8))
        ghost = ghost & (1 - thick)
    ghost = (cv2.dilate(ghost, np.ones((11, 11), np.uint8)) & (ppq < 0.5) & near).astype(np.float32)
    gpf = cv2.resize(gpq, (W, H), interpolation=cv2.INTER_LINEAR)
    known = (pp < 0.02) & (gpf < 0.02)
    del gpf
    # the people's soft edge (hair, fringes) still holds a little of the old backdrop between strands: it is moved by
    # the backdrop's own change (smooth old backdrop to smooth new one), weighted by how see-through it is, so a darker
    # or lighter new backdrop leaves no outline. The solid people and the faces are not touched.
    Gs = smooth_bg(Gf, known & reach, S)
    D = Gs - smooth_bg(out, known, S)
    del known
    if ghost.any():
        gw = cv2.GaussianBlur(cv2.resize(ghost, (W, H), interpolation=cv2.INTER_LINEAR), (0, 0), 6.0)[..., None]
        if pink:                                             # its own backdrop round it, with the camera's grain
            Gf += ((Gs + np.random.default_rng(11).normal(0, so, (H, W, 1)).astype(np.float32)) - Gf) * gw
        else:
            Gf += ((out + D) - Gf) * gw
        del gw
    del Gs
    w = (1.0 - pp)
    w[core] = 0.0
    out += D * w[..., None]
    del D, w
    out = out * (1 - a[..., None]) + Gf * a[..., None]
    out = np.clip(out + 0.5, 0, 255).astype(np.uint8)
    out[~reach] = rgb[~reach]
    edge = ~reach & (pp < 0.5)
    if edge.any():                                          # where Gemini's frame does not reach: carried on
        out = backdrop.fill(out, edge, pp)
        out[core] = rgb[core]
    if not (out[core] == rgb[core]).all():                   # never: the people as shot, before our own look
        return None, 'the people did not stay as shot'
    return out, {'edge': round(float(edge.mean()), 4), 'ghost': round(float(ghost.mean()), 5), 'tone': tone_info,
                 'pink': pink_info, 'halo': halo_info, 'people_exact': True}
