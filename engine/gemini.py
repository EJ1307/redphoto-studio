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

from . import backdrop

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


def call(im, words, size=None):
    """One picture from Gemini: im (PIL, square) and the words in, a PIL picture out. Raises GeminiError."""
    if PAINT is not None:
        return PAINT(im, words)
    key = _secrets().get('geminiKey')
    if not key:
        raise GeminiError('Gemini is not connected')
    b = io.BytesIO()
    im.save(b, 'PNG')
    gen = {'responseModalities': ['IMAGE'], 'imageConfig': {'aspectRatio': '1:1'}}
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
