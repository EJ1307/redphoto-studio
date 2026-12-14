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


# the keep way (6 Dec 2026, the user: "learn to edit photos properly ... make sure it's perfect"): the pink way threw
# the studio's real cloth away and Gemini invented a new one, too bright and too cloudy beside their own edits (1116,
# 1226). Now the clean cloth joined to the people stays exactly as shot and only the junk around it (lamps, walls,
# curtains, black studio, stands) goes pink, so Gemini carries the real cloth on, in its own colours and darkness.
BG['method'] = 'keep'
KEEP = {'work': 1000, 'bright': 6.0, 'ab': 7.0, 'mad': 4.0, 'margin': 0.008, 'seed': 0.015, 'ring': (0.01, 0.05),
        'hole': 0.015, 'feather': 0.008, 'least': 0.004, 'box_max': 0.3,
        'seam_blur': 0.02, 'seam_reach': 0.05, 'off_min': 0.02, 'bright_min': 0.002, 'edge_keep': 0.004,
        'tame': 0.03, 'tame_amp': 1.0, 'seam_carry': 0.015, 'shade': (0.03, 4.0), 'flat': (4.0, 8.0), 'thin': (0.02, 0.035), 'bright_sharp': 3.0,
        'edge_reach': 0.006}
KEEP_PROMPT = """This is a photo from a portrait studio. Everything that is flat pink is empty: lamps, walls, curtains and studio gear were taken away there.
Fill all of the pink by carrying on the studio's own backdrop that is visible around the people: the same painted cloth, in the same colours, with the same soft clouds and the same darkness, falling off gently towards the edges and corners the way it does around the people. Only where a floor or carpet is already seen beside the pink, carry that same floor on; where cloth is around the pink, the cloth goes right on to the picture's edge, with no new floor, carpet, rug or step. Leave no pink anywhere: not along the edges or in the corners of the picture, not between arms, legs, hair and fingers.
Keep everything that is not pink exactly as it is: the people, their faces, hair, clothes and hands, the seat, and the backdrop around them. Never draw any part of a person into the pink. Add nothing new: no lamp, light stand, umbrella, curtain, wall, door, window, furniture, object, text or logo, and no glow or light around the people.
Keep the framing exactly the same: do not zoom in or out, do not crop, do not move anyone, no border. The picture must line up with the original."""


CLEAN = 'the backdrop is clean as shot'


def method():
    return CFG.get('bg_method') or BG['method']


def pink():
    """Gemini gets flat pink to fill (the pink way and the keep way)."""
    return method() in ('pink', 'keep')


JUNK = """Image 1 is a photo from a portrait studio ({W} x {H} pixels, shown smaller). Images 2 to 5 are close-ups of its four
quarters: top left, top right, bottom left, bottom right. Use the close-ups to see dark things on the dark backdrop.
The studio's retoucher makes the whole background one painted backdrop cloth, with the floor carpet under the people.
List every thing in the background that is NOT that painted cloth or the carpet, so it can be painted over:
- lamps, softboxes, umbrellas and reflectors (also black ones and their lit edges), light stands, poles, booms, stand
  feet and bases, rails, clamps, hooks, cables, tape
- walls, doors, windows, curtains, black studio panels or flags, the top or side edge of the backdrop cloth and
  anything beyond it, the bare floor beyond the carpet
- anything lying on the floor or on the cloth
Never list: the people and anything they wear or hold, the chair, stool or bench they sit on, the painted clouds,
folds and colour changes of the backdrop cloth itself, the carpet's own texture, the soft shadows around feet.
For each one: image is the image you mark it in (1 to 5), box is a box around the whole thing in that image's pixels
[x0, y0, x1, y1] (rather a little too big than too small), what is what it is, kind is "object", surface is what lies
under it. An empty list is right when the whole background is already cloth and carpet.
Under keep, list each chair, stool, bench, table or other prop the people sit on, lean on or stand at, with a box
around all of it down to the floor (legs, rungs and feet too): these stay exactly as shot. Empty when there is none."""

JUNK_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['items', 'keep'], 'properties': {
    'items': None, 'keep': {'type': 'array', 'items': {
        'type': 'object', 'additionalProperties': False, 'required': ['what', 'image', 'box'],
        'properties': {'what': {'type': 'string'}, 'image': {'type': 'integer'},
                       'box': {'type': 'array', 'items': {'type': 'integer'}, 'minItems': 4, 'maxItems': 4}}}}}}


def junk_boxes(rgb):
    """Your agent boxes everything behind the people that is not backdrop cloth or carpet (a black softbox on the dark
    cloth, a stand's foot on the carpet: things colour alone does not tell), and the seats and props that stay (a
    stool's legs look like a stand's poles to the line finder: 599). Cached per photo beside the eyes cache.
    Returns (boxes in rgb's pixels [x0, y0, x1, y1, what, 'junk' or 'keep'], cost); None when the agent is not here or
    cannot answer (then the finder's own black studio counts)."""
    from . import eyes
    if not eyes.ready():
        return None, 0.0
    H, W = rgb.shape[:2]
    cp = eyes._cache('junk2-' + eyes._key(rgb))
    if cp and os.path.exists(cp):
        try:
            return json.load(open(cp, encoding='utf-8'))['boxes'], 0.0
        except Exception:
            pass
    vs = eyes.views(Image.fromarray(rgb))
    schema = json.loads(json.dumps(JUNK_SCHEMA))
    schema['properties']['items'] = eyes.FIND_SCHEMA['properties']['items']
    try:
        ans, cost = eyes._ask('junk', [v for v, _ in vs], JUNK.format(W=W, H=H), schema, eyes.CFG['find'])
    except Exception:
        return None, 0.0
    boxes = []
    for kind, key in (('junk', 'items'), ('keep', 'keep')):
        for it in ans.get(key) or []:
            try:
                i = min(max(int(it['image']), 1), len(vs)) - 1
                v, (x0, y0, x1, y1) = vs[i]
                sx, sy = (x1 - x0) / v.width, (y1 - y0) / v.height
                b = [float(c) for c in it['box']]
                boxes.append([int(np.clip(x0 + min(b[0], b[2]) * sx, 0, W)), int(np.clip(y0 + min(b[1], b[3]) * sy, 0, H)),
                              int(np.clip(x0 + max(b[0], b[2]) * sx, 0, W)), int(np.clip(y0 + max(b[1], b[3]) * sy, 0, H)),
                              str(it.get('what', ''))[:80], kind])
            except (KeyError, TypeError, ValueError):
                continue
    if cp:
        try:
            os.makedirs(os.path.dirname(cp), exist_ok=True)
            json.dump({'boxes': boxes}, open(cp + '.tmp', 'w', encoding='utf-8'))
            os.replace(cp + '.tmp', cp)
        except Exception:
            pass
    return boxes, cost


def keep_mask(rgb, person, boxes=None):
    """The keep way: the clean studio cloth joined to the people, kept as shot. Junk is what backdrop.find calls gaps
    and gear (black studio, stands, lines), anything brighter than the lit cloth beside the people (walls, lamps,
    softboxes, umbrellas) and anything off the cloth's own colour (curtains); a margin round it goes too. Small holes
    inside the cloth (a rust cloud, a speck) stay cloth; the cloth in the junk's shadow goes with it (KEEP['shade']).
    Returns (keep at KEEP work size, bool; info)."""
    H, W = rgb.shape[:2]
    S = max(H, W)
    s = KEEP['work'] / S
    w, h = max(8, round(W * s)), max(8, round(H * s))
    sm = cv2.resize(rgb, (w, h), interpolation=cv2.INTER_AREA)
    ps = cv2.resize(np.clip(person, 0, 1).astype(np.float32), (w, h), interpolation=cv2.INTER_AREA)
    junk, _ = backdrop.find(sm, ps)
    thin = backdrop.find.thin
    agent = boxes is not None
    if agent and thin is not None and thin.shape == junk.shape:
        # your agent answered: black studio is what it boxed. The finder's black studio also takes cloth that is only
        # unlit (326: the dark left half of a lit backdrop, which the studio kept), so on its own it keeps only gear
        # and lines; inside a box too big to clear whole it still says which part is junk
        big = np.zeros((h, w), bool)
        for b in boxes:
            if len(b) > 5 and b[5] == 'keep':
                continue
            x0, y0, x1, y1 = [int(round(c * s)) for c in b[:4]]
            if (x1 - x0) * (y1 - y0) > KEEP['box_max'] * w * h:
                big[max(0, y0):max(0, y1), max(0, x0):max(0, x1)] = True
        junk = thin | (junk & big)
    props = np.zeros((h, w), bool)              # the seats and props the agent named stay as shot: the finders take a
    for b in boxes or ():                       # stool's legs for a stand's poles
        if len(b) > 5 and b[5] == 'keep':
            x0, y0, x1, y1 = [int(round(c * s)) for c in b[:4]]
            props[max(0, y0):max(0, y1), max(0, x0):max(0, x1)] = True
    boxes = [b for b in boxes or () if not (len(b) > 5 and b[5] == 'keep')]
    lab = cv2.GaussianBlur(cv2.cvtColor(sm.astype(np.float32) / 255.0, cv2.COLOR_RGB2LAB), (0, 0), 2.0)
    L, A, B_ = lab[..., 0], lab[..., 1], lab[..., 2]
    out = ps < 0.05
    dist = cv2.distanceTransform(out.astype(np.uint8), cv2.DIST_L2, 5) / KEEP['work']
    ring = (dist > KEEP['ring'][0]) & (dist < KEEP['ring'][1]) & ~junk
    if ring.sum() < 200:
        ring = (dist > KEEP['ring'][0]) & (dist < 0.1)
    if ring.sum() < 50:
        return np.zeros((h, w), bool), {'why': 'no cloth beside the people'}
    Lr = float(np.percentile(L[ring], 97))
    aR, bR = float(np.median(A[ring])), float(np.median(B_[ring]))
    mA, mB = float(np.median(np.abs(A[ring] - aR))), float(np.median(np.abs(B_[ring] - bR)))
    bright = L > Lr + KEEP['bright']
    off = (np.abs(A - aR) > max(KEEP['ab'], KEEP['mad'] * mA)) | (np.abs(B_ - bR) > max(KEEP['ab'], KEEP['mad'] * mB))
    # off colour counts only as a big piece (a curtain): small ones are the cloth's own rust clouds (1116: Gemini left
    # such pink spots as they were, and its whole picture was refused)
    n, ids, st, _ = cv2.connectedComponentsWithStats((off & out).astype(np.uint8), 8)
    big = np.zeros(n, bool)
    big[1:] = st[1:, 4] >= KEEP['off_min'] * w * h
    off = big[ids]
    if agent:                                   # your agent boxes curtains itself; colour alone also takes a background
        off[:] = False                          # light's blue glow on the cloth (326), which the studio keeps
    # a small light spot inside the cloth is a highlight in its clouds or a speck the leftover finder heals later; a
    # lamp, a wall or a softbox is big or runs to the frame's edge. Away from the edge it also has a hard outline: a
    # background light's glow on the cloth fades in, and the studio keeps it (326: a blue glow behind the heads)
    n, ids, st, _ = cv2.connectedComponentsWithStats((bright & out).astype(np.uint8), 8)
    big = np.zeros(n, bool)
    gy, gx = np.gradient(L)
    gm = np.hypot(gx, gy)
    del gx, gy
    clear = out & (dist > KEEP['margin'])                # away from the people's own sharp outline
    for i in range(1, n):
        x, y, ww, hh, a = st[i]
        if x == 0 or y == 0 or x + ww >= w or y + hh >= h:
            big[i] = True
            continue
        if a < KEEP['bright_min'] * w * h:
            continue
        x0, y0, x1, y1 = max(0, x - 4), max(0, y - 4), min(w, x + ww + 4), min(h, y + hh + 4)
        comp = ids[y0:y1, x0:x1] == i
        rim = (cv2.dilate(comp.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0) & ~comp & clear[y0:y1, x0:x1]
        big[i] = rim.sum() < 20 or float(np.median(gm[y0:y1, x0:x1][rim])) > KEEP['bright_sharp']
    bright = big[ids]
    bad = (junk | bright | off) & out
    r = max(3, int(KEEP['margin'] * KEEP['work'])) | 1
    bad = cv2.dilate(bad.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (r, r))) > 0
    bad &= ~props                               # a brown chair is off colour, a white one bright: they stay
    keep = cv2.morphologyEx((out & ~bad).astype(np.uint8), cv2.MORPH_OPEN,
                            cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    n, ids, st, _ = cv2.connectedComponentsWithStats(keep, 8)
    good = np.zeros(n, bool)
    good[np.unique(ids[(dist < KEEP['seed']) & (keep > 0)])] = True
    good[0] = False
    keep = good[ids]
    holes = (~keep & out).astype(np.uint8)
    n, ids, st, _ = cv2.connectedComponentsWithStats(holes, 4)
    for i in range(1, n):
        x, y, ww, hh, a = st[i]
        if a > KEEP['hole'] * w * h or x == 0 or y == 0 or x + ww >= w or y + hh >= h:
            continue
        comp = ids == i
        if not (bright & comp).any():
            keep |= comp
    used = []
    for b in boxes or ():                       # what the agent boxed goes, whatever its colour; a box over a big
        x0, y0, x1, y1 = [int(round(c * s)) for c in b[:4]]          # part of the frame (the floor all round the
        if (x1 - x0) * (y1 - y0) > KEEP['box_max'] * w * h:            # carpet) would take the carpet under their
            continue                                                   # feet too: colour decides there
        keep[max(0, y0):max(0, y1), max(0, x0):max(0, x1)] = False
        used.append(b)
    if used:                                    # pieces cut off from the people by a box go too (a rail between two)
        n, ids, st, _ = cv2.connectedComponentsWithStats(keep.astype(np.uint8), 8)
        good = np.zeros(n, bool)
        good[np.unique(ids[(dist < KEEP['seed']) & keep])] = True
        good[0] = False
        keep = good[ids]
    boxes = used
    # cloth in the shadow of what goes (a strip under a bar, the dark cloth beside a curtain) goes with it: kept, it
    # stays as a dark band or box where nothing casts it any more (1226: a line where a bar had been; 159: a dark box
    # beside a curtain). It is cloth right beside the junk, darker than the cloth's own light further from the junk.
    reach, dark = KEEP['shade']
    junk_ = out & ~keep
    shade = 0.0
    if junk_.any() and keep.any():
        dj = cv2.distanceTransform((~junk_).astype(np.uint8), cv2.DIST_L2, 5) / KEEP['work']
        far = keep & (dj > reach)
        if far.sum() > 200:
            cand = keep & (dj < reach) & (L < _carry(L, far, reach * KEEP['work']) - dark)
            n, ids, st, _ = cv2.connectedComponentsWithStats(cand.astype(np.uint8), 8)
            touch = np.zeros(n, bool)
            touch[np.unique(ids[cv2.dilate(junk_.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0])] = True
            touch[0] = False
            sh = touch[ids]
            if sh.any():
                shade = round(float(sh.sum() / max(1, keep.sum())), 4)
                keep &= ~sh
                n, ids, st, _ = cv2.connectedComponentsWithStats(keep.astype(np.uint8), 8)
                good = np.zeros(n, bool)
                good[np.unique(ids[(dist < KEEP['seed']) & keep])] = True
                good[0] = False
                keep = good[ids]
    kept = round(float(keep.sum() / max(1, out.sum())), 3)
    junk_share = round(float((out & ~keep).mean()), 4)
    # the people's soft edge against kept cloth is the camera's own too: hair over its own cloth stays exactly as shot
    # (326: Gemini's cloth showed through a head's soft edge as a faint ring). Beside junk it still takes Gemini's.
    sg = max(2.0, KEEP['edge_reach'] * KEEP['work'])
    kf = cv2.GaussianBlur(keep.astype(np.float32), (0, 0), sg)
    jf = cv2.GaussianBlur((out & ~keep).astype(np.float32), (0, 0), sg)
    keep = keep | ((ps >= 0.05) & (ps < 0.99) & (kf > jf) & (kf > 0.01))
    return keep, {'kept': kept, 'shade': shade,
                  'junk': junk_share, 'boxes': [b[4] if len(b) > 4 else '' for b in boxes or ()],
                  'props': round(float(props.mean()), 4), '_props': props}


def seam_match(cam, Gf, keep, pp, S):
    """Where Gemini's carried-on cloth meets the kept cloth, its light is brought to the camera's own light there (a
    soft difference of the two, carried out from the seam and fading away from it), so no straight step shows where
    one ends (1051: a softbox's place came out a little darker than the cloth beside it). cam, Gf float32 HxWx3."""
    H, W = pp.shape
    sz = (max(8, W // 8), max(8, H // 8))
    km = (cv2.resize(((keep > 0.5) & (pp < 0.02)).astype(np.float32), sz, interpolation=cv2.INTER_AREA) > 0.99)
    if km.sum() < 50:
        return Gf
    ms = km.astype(np.float32)
    d = cv2.resize(cam, sz, interpolation=cv2.INTER_AREA) - cv2.resize(Gf, sz, interpolation=cv2.INTER_AREA)
    sig = max(2.0, KEEP['seam_blur'] * S / 8)
    num = cv2.GaussianBlur(d * ms[..., None], (0, 0), sig)
    den = cv2.GaussianBlur(ms, (0, 0), sig)
    delta = num / np.maximum(den, 1e-3)[..., None]
    far = cv2.distanceTransform((~km).astype(np.uint8), cv2.DIST_L2, 3)
    w = np.exp(-far / max(1.0, KEEP['seam_reach'] * S / 8)) * np.clip(den / 0.05, 0, 1)
    return Gf + cv2.resize((delta * w[..., None]).astype(np.float32), (W, H), interpolation=cv2.INTER_LINEAR)


def _carry(v, m, sig):
    """v (HxW or HxWxC) measured where m is true, smoothed (sigma sig) and carried on over the rest (inpainted at a
    quarter size)."""
    flat = v.ndim == 2
    v3 = v[..., None] if flat else v
    mf = m.astype(np.float32)
    den = cv2.GaussianBlur(mf, (0, 0), sig)
    est = np.dstack([cv2.GaussianBlur(np.ascontiguousarray(v3[..., c]) * mf, (0, 0), sig) for c in range(v3.shape[2])])
    est = est / np.maximum(den, 1e-4)[..., None]
    hole = den < 0.05
    if hole.any():
        h, w = m.shape
        q = (max(4, w // 4), max(4, h // 4))
        hq = (cv2.resize(hole.astype(np.uint8), q, interpolation=cv2.INTER_NEAREST) > 0).astype(np.uint8)
        if not hq.all():
            eq = [cv2.resize(np.ascontiguousarray(est[..., c]), q, interpolation=cv2.INTER_AREA) for c in range(est.shape[2])]
            up = np.dstack([cv2.resize(cv2.inpaint(e, hq, 3, cv2.INPAINT_TELEA), (w, h), interpolation=cv2.INTER_LINEAR)
                            for e in eq])
            a = np.clip(den / 0.05, 0, 1)[..., None]
            est = est * a + up * (1 - a)
    return est[..., 0] if flat else est


def _pushpull(v, m):
    """v (h x w x c) known where m, filled smoothly over the rest from every side (push-pull: averaged down to a few
    pixels, then each level takes its own data where it has some and the coarser fill where it has none). Where m is
    true v stays exactly."""
    ps, ws = [v * m[..., None]], [m.astype(np.float32)]
    while min(ws[-1].shape) > 2:
        h, w = ws[-1].shape
        sz = (max(1, (w + 1) // 2), max(1, (h + 1) // 2))
        ps.append(cv2.resize(ps[-1], sz, interpolation=cv2.INTER_AREA).reshape(sz[1], sz[0], -1))
        ws.append(cv2.resize(ws[-1], sz, interpolation=cv2.INTER_AREA))
    est = ps[-1] / np.maximum(ws[-1], 1e-6)[..., None]
    if not (ws[-1] > 0).any():
        return v
    est[ws[-1] <= 0] = (ps[-1].sum((0, 1)) / ws[-1].sum())
    for p_, w_ in zip(ps[-2::-1], ws[-2::-1]):
        h, w = w_.shape
        upv = cv2.resize(est, (w, h), interpolation=cv2.INTER_LINEAR).reshape(h, w, -1)
        a = np.clip(w_ * 2.0, 0, 1)[..., None]
        est = a * (p_ / np.maximum(w_, 1e-6)[..., None]) + (1 - a) * upv
    return est.reshape(v.shape)


def _fine_var(v, sz):
    """v (HxWx3) its detail finer than sz (what up(down(v)) loses), squared and summed over the channels, at sz."""
    H, W = v.shape[:2]
    acc = np.zeros((sz[1], sz[0]), np.float32)
    for ch in range(v.shape[2]):
        x = np.ascontiguousarray(v[..., ch])
        x = x - cv2.resize(cv2.resize(x, sz, interpolation=cv2.INTER_AREA), (W, H), interpolation=cv2.INTER_LINEAR)
        x *= x
        acc += cv2.resize(x, sz, interpolation=cv2.INTER_AREA)
    return acc


def tame(cam, Gf, keep, pp, S, cloth=None):
    """Gemini's carried-on cloth at the camera cloth's own light and cloud strength (1092: where a softbox stood
    beside plain dark cloth it drew lighter smoky clouds, a faint patch the studio's editors would never leave). Its
    broad light is replaced by the kept cloth's, carried in from all round, and its clouds are turned down where they
    are stronger than the camera's cloth has nearby; where its light comes down, its grain comes down with it. Where
    the cloth round the pink is plain (no clouds to carry on), Gemini's picture is not needed: the pink gets the
    cloth's own light carried in and the camera's own grain (326: Gemini drew a carpet in a corner of plain near-black
    cloth; brought down to the cloth's light, its pattern and edge still showed as a box), and so does every narrow
    strip of pink (KEEP['thin']). Right at the kept cloth the fill takes the cloth's own light there, fading to the
    broad light over KEEP['seam_carry'] (1226: a bar was taken off the cloth; the broad light above it was lighter
    than the cloth just under it, a straight line where the bar had been), and Gemini's grain is never stronger than
    the camera's on the cloth nearby (its upscaled grain showed as a coarse speckle over smooth cloth).
    cam, Gf float32 HxWx3.
    tame.flat: the share of the fill that got the plain way."""
    H, W = pp.shape
    f = 8
    sz = (max(8, W // f), max(8, H // f))
    cl = keep if cloth is None else cloth
    km = cv2.resize(((cl > 0.5) & (pp < 0.02)).astype(np.float32), sz, interpolation=cv2.INTER_AREA) > 0.99
    fill = cv2.resize(((keep < 0.5) & (pp < 0.02)).astype(np.float32), sz, interpolation=cv2.INTER_AREA)
    fm = fill > 0.5
    if km.sum() < 200 or fm.sum() < 20:
        return Gf
    c = cv2.resize(cam, sz, interpolation=cv2.INTER_AREA)
    g = _carry(cv2.resize(Gf, sz, interpolation=cv2.INTER_AREA), fm, 1.0)   # its backdrop only, never its people
    sig = max(2.0, KEEP['tame'] * S / f)
    cb = _carry(c, km, sig)                                  # the camera cloth's broad light, everywhere
    gb = _carry(g, fm, sig)                                  # Gemini's own, measured on its fill only
    cd, gd = c - cb, g - gb
    camp = np.sqrt(np.maximum(_carry((cd * cd).sum(2), km, sig * 2), 0))
    gamp = np.sqrt(np.maximum(_carry((gd * gd).sum(2), fm, sig * 2), 0))
    k = np.clip(KEEP['tame_amp'] * camp / np.maximum(gamp, 1e-3), 0, 1)[..., None]
    # beside the kept cloth, its own light there (its clouds smoothed on in), fading to the broad light further in;
    # Gemini's clouds take over as it fades
    dk = np.maximum(cv2.distanceTransform((~km).astype(np.uint8), cv2.DIST_L2, 3) - 1.0, 0) * f   # the cell on the seam
    dec = np.exp(-dk / max(4.0 * f, KEEP['seam_carry'] * S))[..., None]           # a few cells at least
    target = _carry(c, km, 1.5) * dec + (cb + gd * k) * (1.0 - dec)
    del dk, dec
    r = np.clip((cb.mean(2) + 2.0) / np.maximum(gb.mean(2) + 2.0, 1e-3), 0, 1)
    gs = (np.sqrt(np.maximum(_carry(_fine_var(cam, sz), km, sig), 0) + 0.25)
          / np.sqrt(np.maximum(_carry(_fine_var(Gf, sz), fm, sig), 0) + 0.25))
    r = np.minimum(r, np.clip(gs, 0, 1))                     # no coarser grain than the camera's cloth has
    # in full over the fill and out over the kept cloth's soft edge (where the camera's is over it, and the people over
    # that): a softer weight left a thin rim of Gemini's own light along every seam
    rr = 2 * int(3.0 * KEEP['feather'] * S / f + 2) + 1
    reach = cv2.dilate(fm.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (rr, rr))) > 0
    wgt = cv2.GaussianBlur(reach.astype(np.float32), (0, 0), 1.5)
    wgt[fm] = 1.0
    up = lambda v: cv2.resize(v.astype(np.float32), (W, H), interpolation=cv2.INTER_LINEAR)
    out = Gf - up(cv2.resize(Gf, sz, interpolation=cv2.INTER_AREA))      # its grain, finer than 1/8 size
    out *= up((r - 1.0) * wgt)[..., None]
    out += Gf
    # the fill's pixels are moved by the fill's own difference and the kept cloth's by the cloth's: one difference for
    # a cell across the seam left the fill's edge half moved
    dF = (target - g) * wgt[..., None]
    gq = cv2.resize(Gf, sz, interpolation=cv2.INTER_AREA)
    dK = (_carry(c, km, 1.0) - _carry(gq, km, 1.0)) * wgt[..., None]
    del gq, target
    kf = keep < 0.5
    for ch in range(3):
        out[..., ch] += np.where(kf, up(dF[..., ch]), up(dK[..., ch]))
    del kf, dF, dK
    lo, hi = KEEP['flat']
    wf = np.clip((hi - camp) / max(hi - lo, 1e-3), 0, 1)
    # a narrow pink strip (a stand's leg, a floor's edge) gets the plain way too, whatever the cloth: there is little
    # to carry on, and Gemini drew a faint copy of a red sari into one on 856's grey carpet
    fu = fm.astype(np.uint8)
    dist = cv2.distanceTransform(np.pad(fu, 1), cv2.DIST_L2, 3)[1:-1, 1:-1] * f      # the frame's edge is an edge
    nl, lab = cv2.connectedComponents(fu)
    thick = np.zeros(nl, np.float32)
    np.maximum.at(thick, lab.ravel(), dist.ravel())
    tl, th = KEEP['thin'][0] * S, KEEP['thin'][1] * S
    wt = np.clip((th - thick[lab]) / max(th - tl, 1e-3), 0, 1) * fm
    wf = np.maximum(wf, cv2.dilate(wt.astype(np.float32), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (rr, rr))))
    wf *= reach
    tame.flat = round(float(wf[fm].mean()), 3)
    tame.camp = [round(float(np.percentile(camp[fm], q)), 2) for q in (10, 50, 90)]
    if wf.max() > 0.01:
        base = _pushpull(c, km)                                       # the cloth's light flowing in from all round
        Lc = cam.mean(2)
        Lc -= cv2.GaussianBlur(Lc, (0, 0), 1.0)
        gv = _carry(cv2.resize(Lc * Lc, sz, interpolation=cv2.INTER_AREA), km, sig)   # the camera's grain, nearby
        del Lc
        n = cv2.GaussianBlur(np.random.default_rng(7).standard_normal((H, W), dtype=np.float32), (0, 0), 0.7)
        n *= 1.0 / max(float((n - cv2.GaussianBlur(n, (0, 0), 1.0)).std()), 1e-3)
        n *= up(np.sqrt(np.maximum(gv, 0)))
        F = up(base) + n[..., None]
        del n
        F -= out
        F *= up(wf)[..., None]
        out += F
    return out


def keep_weight(keep, W, H, S, person=None):
    """The kept cloth at full size with a soft edge (where Gemini's carried-on cloth meets it). person (0 to 1, full
    size): the cloth fades only towards the junk; against the people it stays the camera's right to their edge, or
    Gemini's own cloth shows as a ring round a head (326)."""
    if person is not None:
        keep = keep | (cv2.resize(np.clip(person, 0, 1).astype(np.float32), (keep.shape[1], keep.shape[0]),
                                  interpolation=cv2.INTER_AREA) >= 0.99)
    k = keep.astype(np.float32)
    k = cv2.GaussianBlur(k, (0, 0), max(1.0, KEEP['feather'] * KEEP['work']))
    k = np.clip(2.0 * k - 1.0, 0, 1)            # the fade lies inside the kept cloth (Gemini drew it too), never
    return cv2.resize(k, (W, H), interpolation=cv2.INTER_LINEAR)   # out over the junk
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


def send_picture(rgb, person, small):
    """What Gemini is sent (small: the photo at its size): the pink way's people on flat pink, or the keep way's people
    and clean cloth with only the junk pink. Returns (picture, words, keep weight at full size or None, keep info, cost);
    picture None (words: why) when the keep way finds the backdrop clean as shot."""
    H, W = rgb.shape[:2]
    cost, kw, kinfo = 0.0, None, None
    if not pink():
        return small, BG_PROMPT, None, None, 0.0
    words = PINK_PROMPT
    sa = np.asarray(small).copy()
    ps = cv2.resize(np.clip(person, 0, 1).astype(np.float32), small.size, interpolation=cv2.INTER_AREA)
    empty = ps < BG['pink_cut']
    if method() == 'keep':                      # the keep way: the studio's clean cloth stays, only junk goes pink
        boxes, cost = junk_boxes(rgb)
        km, kinfo = keep_mask(rgb, person, boxes)
        props = kinfo.pop('_props', np.zeros(km.shape, bool))
        if km.any():
            if kinfo['junk'] < KEEP['least']:
                return None, CLEAN, None, kinfo, cost
            ks = cv2.resize(km.astype(np.float32), small.size, interpolation=cv2.INTER_LINEAR) > 0.5
            r = max(3, int(KEEP['edge_keep'] * max(small.size))) | 1     # the people's soft edge beside kept cloth
            ks |= (cv2.dilate(ks.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (r, r))) > 0) & empty
            empty &= ~ks                                                  # stays too: hair against its own cloth
            kw = (keep_weight(km, W, H, max(H, W), person),   # the light is measured on the cloth without its props
                  cv2.resize((km & ~props).astype(np.float32), (W, H), interpolation=cv2.INTER_LINEAR))
            words = KEEP_PROMPT
    sa[empty] = PINK
    return Image.fromarray(sa), words, kw, kinfo, cost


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
    small, words, kw, kinfo, cost = send_picture(rgb, person, small)
    if small is None:
        return None, words
    why, best = 'no try', None
    send = small
    for t in range(BG['tries']):
        g = call(send, words, BG['size_pro'] if pro else None, aspect)
        cost += CFG['cost_pro'] if pro else CFG['cost']
        out, info = composite(rgb, person, send, g, face_list, pink_, kw)
        if out is not None and kinfo:
            info['keep'] = kinfo
        if out is None:
            why = info
            if pink_ and str(info).startswith('Gemini left pink'):
                send = refill(send, g)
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


def refill(sent, g):
    """Gemini painted part of the pink and left the rest as it was (a strip along the frame's edge, a corner: 1092,
    822). The next try sends what it painted, with only the pink it left, so it is asked again for just that."""
    sa = np.asarray(sent.convert('RGB')).copy()
    ga = np.asarray(g.convert('RGB').resize(sent.size, Image.LANCZOS)).astype(np.int16)
    was = (sa == np.array(PINK, np.uint8)).all(-1)
    mn = np.minimum(ga[..., 0], ga[..., 2])
    left = cv2.dilate((((mn - ga[..., 1]) > 60) & (mn > 100)).astype(np.uint8),
                      cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))) > 0
    sa[was & ~left] = ga[was & ~left].astype(np.uint8)
    sa[was & left] = PINK
    return Image.fromarray(sa)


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


def composite(rgb, person, small, g, face_list=None, pink=False, keep=None):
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
    cloth = None
    if isinstance(keep, tuple):
        keep, cloth = keep
    out, info = blend(rgb, person, G, reach, face_list, gpq, pink, keep, cloth)
    if out is None:
        return None, info
    info.update({'scale': round(scale, 3), 'turn': round(angle, 2), 'matched': int(inl.sum())})
    return out, info


GHOST_Q = 4


def blend(rgb, person, G, reach, face_list=None, gpq=None, pink=False, keep=None, cloth=None):
    """The new backdrop G (uint8, the photo's size, lined up; reach: where it has picture) behind the people as shot.
    gpq: the new picture's own people at 1/GHOST_Q (None: it has none). keep: the keep way's cloth kept as shot (0 to 1,
    full size). Returns (picture, info) or (None, why)."""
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
        if keep is None and lo > 2 and bgk.sum() > 5000:          # the keep way carries the real fall-off on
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
    if keep is not None:                                     # the keep way: the studio's own cloth, as shot
        cl = keep if cloth is None else np.minimum(keep, cloth)  # light is measured on cloth, never on a kept chair
        Gf = seam_match(out, Gf, cl, pp, S)
        Gf = tame(out, Gf, keep, pp, S, cl)
        del cl
        kk = keep[..., None]
        Gf = Gf * (1.0 - kk) + out * kk
        del kk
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
        if keep is not None:
            gw = gw * (1.0 - keep[..., None])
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
    if keep is not None:                                     # the kept cloth is the camera's own there too
        edge &= keep < 0.5
    if edge.any():                                          # where Gemini's frame does not reach: carried on
        out = backdrop.fill(out, edge, pp)
        out[core] = rgb[core]
    if not (out[core] == rgb[core]).all():                   # never: the people as shot, before our own look
        return None, 'the people did not stay as shot'
    return out, {'edge': round(float(edge.mean()), 4), 'ghost': round(float(ghost.mean()), 5), 'tone': tone_info,
                 'pink': pink_info, 'halo': halo_info, 'people_exact': True}
