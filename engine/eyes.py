"""Claude's eyes on the backdrop (2 Dec 2026, the owner: "Sonnet analyses the photo, finds what is wrong and edits it,
Opus guides it"). After the backdrop clean-up (backdrop.py) a photo still has what our own rules cannot tell apart from
the scene: a stand foot next to a leg, a cable end, specks of dust or petals, a smudge, a flat patch an earlier repair
left. So:
1. find: Sonnet looks the photo over, whole and in four close-ups, and lists what a studio retoucher would still take
   out, each with a box. It is told what Paramount's editors keep as shot (people, chairs, shadows by the feet, the
   line where cloth meets floor, the cloth's own clouds, the black studio at the sides).
2. repair: our own tools do the painting. In each box the mark itself is found (what differs from the floor or
   cloth right around it, followed out past the box), and it is filled from the clean surface beside it, texture and
   grain included. Uneven light gets the surface's own smooth light back; a smeared or flat patch is rebuilt. The
   people are never touched.
3. check: Sonnet sees every repair before and after, side by side. A repair that is not clean is tried once more with
   a wider reach; one that looks wrong is undone.
4. guide: what Sonnet could not settle goes to Opus, who decides to keep it or undo it.
Claude runs through the Claude Code command line on the studio PC (signed in to a Claude plan, or with an Anthropic API
key in ANTHROPIC_API_KEY). Without it, or with eyes off in config/look.json, photos come out exactly as before. A
photo's decisions are kept (REDPHOTO_ENGINE_DATA/eyes), so a Less or More edit of the same photo does not ask Claude again."""
import base64
import glob
import hashlib
import io
import json
import os
import subprocess
import tempfile
import time

import cv2
import numpy as np
from PIL import Image, ImageDraw

from . import backdrop, gemini

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = {'on': True, 'find': 'claude-opus-5-5', 'check': 'claude-sonnet-5-5', 'guide': 'claude-opus-5-5',
       'effort': 'medium', 'timeout': 240, 'view': 1568, 'max_items': 12, 'retry': True, 'rounds': 2, 'specks': True}
try:
    CFG.update({k: v for k, v in json.load(open(os.path.join(HERE, '..', 'config', 'look.json'), encoding='utf-8')).get('eyes', {}).items()
                if not k.startswith('_')})
except Exception:
    pass
# the mark inside a box: how far it differs from the surface around it (L* units, or times the surface's own noise)
MARK = {'strong': 6.0, 'strong_noise': 4.0, 'weak': 3.5, 'weak_noise': 2.5, 'chroma': 7.0, 'grow': 0.0015,
        'most': 0.4, 'pad': 0.5, 'reach': 0.015, 'smooth': 0.0008, 'near': 0.006, 'join': 0.004, 'hug': 0.006,
        'rebuild': 0.02}
# uneven light: what counts as the light (blur sigma, share of the long side), and the feather
EVEN = {'detail': 0.004, 'feather': 0.004, 'edge': 5.0, 'flat': 0.5, 'left': 0.3}
# repainting a damaged prop: only dark painted ones (L* of its colour), filled out to its outline only when it is
# nearly solid (the outline adds at most this share)
REPAINT = {'dark': 30.0, 'chroma': 10.0, 'hull': 1.06, 'reach': 1.0, 'edge': 0.005, 'chip': 25.0, 'chip_out': 12.0, 'chip_C': 30.0, 'chip_L': 40.0, 'fringe': 0.006, 'rim': 0.0015,
           'prop_L': 12.0, 'prop_C': 10.0, 'prop_min': 0.002, 'prop_max': 0.08, 'prop_near': 0.04}
# spot healing of small specks with no Claude: how far a speck stands out (L* or times the local grain), its size
# (share of the long side), how close to a person or an edge it may be
# measured on the studio's pairs: their editors take out about half the specks that stand out 16 L* or more from the
# surface around them, and hardly any fainter ones (most of those are the carpet's own texture)
SPECK = {'smooth': 0.0006, 'k': 0.025, 'strong': 16.0, 'noise': 5.0, 'chroma': 14.0, 'area': 10, 'size': 0.012,
         'broad': 10.0, 'match': 8.0,
         'people': 0.003, 'edge': 2.0}
ASK = None              # tests put a stand-in here: ASK(step, images, text) -> dict


class EyesError(RuntimeError):
    pass


def cli():
    """The Claude Code command line: REDPHOTO_CLAUDE, else the newest one the Claude app or an install put on this PC."""
    p = os.environ.get('REDPHOTO_CLAUDE')
    if p and os.path.isfile(p):
        return p
    la = os.environ.get('LOCALAPPDATA') or os.path.join(os.path.expanduser('~'), 'AppData', 'Local')
    pats = [os.path.join(la, 'Claude-Data', '*', 'claude-code', '*', '*', 'claude.exe'),
            os.path.join(la, 'Packages', 'Claude_*', 'LocalCache', 'Roaming', 'Claude', 'claude-code', '*', '*', 'claude.exe'),
            os.path.join(os.path.expanduser('~'), 'AppData', 'Roaming', 'Claude', 'claude-code', '*', '*', 'claude.exe'),
            os.path.join(os.path.expanduser('~'), '.local', 'bin', 'claude.exe'),
            os.path.join(os.path.expanduser('~'), '.local', 'bin', 'claude')]
    ver = lambda p: [int(x) if x.isdigit() else 0 for x in os.path.basename(os.path.dirname(os.path.dirname(p))).split('.')]
    found = sorted((p for pat in pats for p in glob.glob(pat)), key=ver)
    if found:
        return found[-1]
    import shutil
    return shutil.which('claude')


def ready():
    """Eyes run when they are on, not turned off for this run (REDPHOTO_EYES=0, the self test) and Claude is here."""
    if ASK is not None:
        return bool(CFG.get('on'))
    if not CFG.get('on') or os.environ.get('REDPHOTO_EYES') == '0' or os.environ.get('REDPHOTO_TEST') == '1':
        return False
    return bool(cli())


SYSTEM = ("You are the senior retoucher at a portrait photo studio. Your job is the last check before a photo is printed: "
          "what a retoucher would still paint out of the backdrop and the floor, and whether each repair came out clean. "
          "You answer only through the JSON format given.")


def _jpeg(im):
    b = io.BytesIO()
    im.save(b, 'JPEG', quality=88)
    return base64.b64encode(b.getvalue()).decode()


def _ask(step, images, text, schema, model):
    """One Claude call: the pictures and the text in, JSON that fits schema out. Returns (answer, cost in US dollars)."""
    dbg = os.environ.get('REDPHOTO_EYES_DEBUG')
    if dbg:                                               # the pictures Claude is shown, kept for a look
        os.makedirs(dbg, exist_ok=True)
        stamp = int(time.time() * 1000)
        for i, im in enumerate(images):
            im.save(os.path.join(dbg, f'{stamp}-{step}-{i + 1}.jpg'), quality=88)
    if ASK is not None:
        return ASK(step, images, text), 0.0
    exe = cli()
    if not exe:
        raise EyesError('Claude not found')
    content = [{'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/jpeg', 'data': _jpeg(im)}} for im in images]
    content.append({'type': 'text', 'text': text})
    msg = {'type': 'user', 'message': {'role': 'user', 'content': content}}
    cmd = [exe, '-p', '--input-format', 'stream-json', '--output-format', 'stream-json', '--verbose', '--model', model,
           '--effort', CFG['effort'], '--tools', '', '--system-prompt', SYSTEM, '--disable-slash-commands',
           '--strict-mcp-config', '--setting-sources', '', '--no-session-persistence', '--json-schema', json.dumps(schema)]
    with tempfile.TemporaryDirectory() as tmp:
        try:
            r = subprocess.run(cmd, input=json.dumps(msg) + '\n', capture_output=True, text=True, encoding='utf-8',
                               errors='replace', timeout=CFG['timeout'], cwd=tmp,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0)
        except subprocess.TimeoutExpired:
            raise EyesError(f'{step}: Claude took too long')
    res = None
    for line in (r.stdout or '').splitlines():
        try:
            d = json.loads(line)
        except Exception:
            continue
        if isinstance(d, dict) and d.get('type') == 'result':
            res = d
    if not res or res.get('is_error') or not isinstance(res.get('structured_output'), dict):
        tail = ((res or {}).get('result') or r.stderr or r.stdout or '')[-200:]
        raise EyesError(f'{step}: {tail.strip() or "no answer"}')
    return res['structured_output'], float(res.get('total_cost_usd') or 0)


# ---------------------------------------------------------------- 1. find

FIND = """Image 1 is a finished studio photo ({W} x {H} pixels, shown smaller). Images 2 to 5 are close-ups of its four
quarters: top left, top right, bottom left, bottom right. Use the close-ups to see small things.
{again}
List everything the studio's retoucher would still fix:
- studio gear: light stands, stand feet and bases, poles, wires and cables, tape, clamps, rails, hooks, flags
- specks, dust, dirt, bits of paper, petals or thread, stains and marks on the backdrop cloth or the floor
- dark smudges, blotches, uneven dark or light patches, tide lines or streaks on the backdrop or the floor, and dark
  shadows that stands, flags or props throw onto the backdrop
- chipped or peeling paint on painted black or dark stools and boxes people sit on (the prop stays; its paint is
  made clean and even). Not the wood grain, scratches or wear of wooden chairs: those stay
- traces of an earlier repair: a blurred, flat or smeared patch, a seam, a repeated pattern, a trail where something was

Never list (the studio keeps these as shot):
- the people and anything they wear or hold
- the props themselves (chairs, stools, benches, boxes), only damage on them
- the soft shadows on the floor right around feet, chair legs and people
- the line where the backdrop cloth meets the floor, and the floor's own edge
- folds and the painted clouds and colour changes of the backdrop, the carpet's own texture
- black or very dark studio at the sides or corners and the soft fade into it

Box a thing together with any dirt, ash, smudge, petals or bits lying around it, as one box: one stick in two
pieces with dirt between them is one box.
For each one: image is the image you mark it in (1 to 5), box is a tight box around it in that image's pixels
[x0, y0, x1, y1], kind is "object" for a thing with an outline (stand, wire, speck, tape), "uneven" for uneven light
(smudge, blotch, tide line, streak, a thrown shadow), "smear" for a patch whose texture is wrong (blurred, flat,
smeared, repeated, a seam) or "repaint" for damage on a prop (box the damaged part of the prop), and surface is what
lies under it. An empty list is a good answer for a clean photo."""

AGAIN = """
This photo has been cleaned once already. Look again with fresh eyes, over every part of it, and list only what is
still there.
"""

FIND_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['items'], 'properties': {'items': {'type': 'array', 'items': {
    'type': 'object', 'additionalProperties': False, 'required': ['what', 'image', 'kind', 'surface', 'box'],
    'properties': {'what': {'type': 'string'}, 'image': {'type': 'integer'},
                   'kind': {'type': 'string', 'enum': ['object', 'uneven', 'smear', 'repaint']},
                   'surface': {'type': 'string', 'enum': ['carpet', 'floor', 'cloth', 'wall', 'other']},
                   'box': {'type': 'array', 'items': {'type': 'integer'}, 'minItems': 4, 'maxItems': 4}}}}}}


def views(im):
    """The whole photo and its four quarters (a little overlap), each at most CFG view on its long side, with the box
    each one shows in the photo's own pixels."""
    W, H = im.size
    out = []
    ox, oy = int(W * 0.06), int(H * 0.06)
    for b in [(0, 0, W, H), (0, 0, W // 2 + ox, H // 2 + oy), (W // 2 - ox, 0, W, H // 2 + oy),
              (0, H // 2 - oy, W // 2 + ox, H), (W // 2 - ox, H // 2 - oy, W, H)]:
        c = im.crop(b)
        c.thumbnail((CFG['view'], CFG['view']), Image.LANCZOS)
        out.append((c, b))
    return out


def _merge(items):
    """One item per thing: boxes that mostly cover each other become one, and so do marks on the floor or cloth that
    lie close together (the pieces of one stick and the dirt around them are rebuilt as one spot, not one by one)."""
    out = []
    for it in sorted(items, key=lambda t: -(t['box'][2] - t['box'][0]) * (t['box'][3] - t['box'][1])):
        a = it['box']
        for o in out:
            b = o['box']
            ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
            iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
            small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
            gx = max(0, max(a[0], b[0]) - min(a[2], b[2]))
            gy = max(0, max(a[1], b[1]) - min(a[3], b[3]))
            near = (it['kind'] == o['kind'] == 'object' and it.get('surface') == o.get('surface')
                    and max(gx, gy) < 0.6 * max(a[2] - a[0], a[3] - a[1], b[2] - b[0], b[3] - b[1]))
            if ix * iy > 0.6 * small or near:
                o['box'] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                o['what'] = o['what'] if len(o['what']) >= len(it['what']) else it['what']
                break
        else:
            out.append(dict(it))
    return out


def find(rgb, again=False):
    """Claude's list of what is left, boxes in rgb's own pixels. Returns (items, cost)."""
    im = Image.fromarray(rgb)
    H, W = rgb.shape[:2]
    vs = views(im)
    ans, cost = _ask('find', [v for v, _ in vs], FIND.format(W=W, H=H, again=AGAIN if again else ''), FIND_SCHEMA, CFG['find'])
    items = []
    for it in (ans.get('items') or [])[:CFG['max_items'] * 2]:
        try:
            i = min(max(int(it['image']), 1), len(vs)) - 1
            v, (x0, y0, x1, y1) = vs[i]
            sx, sy = (x1 - x0) / v.width, (y1 - y0) / v.height
            b = [float(c) for c in it['box']]
            bx = [int(np.clip(x0 + min(b[0], b[2]) * sx, 0, W)), int(np.clip(y0 + min(b[1], b[3]) * sy, 0, H)),
                  int(np.clip(x0 + max(b[0], b[2]) * sx, 0, W)), int(np.clip(y0 + max(b[1], b[3]) * sy, 0, H))]
        except (KeyError, TypeError, ValueError):
            continue
        if bx[2] - bx[0] < 2 or bx[3] - bx[1] < 2:
            continue
        items.append({'what': str(it.get('what', ''))[:120], 'kind': it.get('kind') if it.get('kind') in ('object', 'uneven', 'smear', 'repaint') else 'object',
                      'surface': it.get('surface', 'other'), 'box': bx})
    return _merge(items)[:CFG['max_items']], cost


# ---------------------------------------------------------------- 2. repair

def _lab(f):
    return cv2.cvtColor((np.clip(f, 0, 255) / 255.0).astype(np.float32), cv2.COLOR_RGB2LAB)


def _win(box, pad, W, H):
    x0, y0, x1, y1 = box
    return max(0, int(x0 - pad)), max(0, int(y0 - pad)), min(W, int(x1 + pad)), min(H, int(y1 + pad))


def _specks(fc, S):
    """Small things in a window that are not the surface's own texture (specks, petals, dust), so a repair never
    copies them in again."""
    L = _lab(cv2.GaussianBlur(fc, (0, 0), max(1.0, S * MARK['smooth'])))[..., 0]
    k = int(max(9, S * 0.012)) // 2 * 2 + 1
    d = L - cv2.medianBlur(np.clip(L * 2.55, 0, 255).astype(np.uint8), k).astype(np.float32) / 2.55
    n = 1.4826 * float(np.median(np.abs(d))) + 0.3
    return np.abs(d) > max(MARK['strong'], MARK['strong_noise'] * n)


def _mark(f, people, box, S, loose=1.0, core=None):
    """The mark inside box: pixels that differ from the surface right around them (lighter, darker or another colour),
    seeded inside the box and followed out through weaker difference. Where it runs up to a person it is carried right
    to their outline (core: the person's own pixels, never touched), so no rim of it is left beside them. Returns a
    full-size bool mask or None."""
    H, W = people.shape
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    pad = max(MARK['pad'] * max(bw, bh), S * MARK['reach']) * loose
    X0, Y0, X1, Y1 = _win(box, pad, W, H)
    # a carpet's own grain is finer than any mark: it is smoothed away first, so only real marks stand out
    lab = _lab(cv2.GaussianBlur(f[Y0:Y1, X0:X1], (0, 0), max(1.0, S * MARK['smooth'])))
    pw = people[Y0:Y1, X0:X1]
    if (~pw).sum() < 200:
        return None
    k = int(np.clip(min(bw, bh) * 1.2 * loose, 15, 151)) // 2 * 2 + 1
    meds = []
    for c in range(3):
        ch = lab[..., c].copy()
        ch[pw] = np.median(ch[~pw])                      # the people do not count for the surface around
        lo, hi = (0.0, 100.0) if c == 0 else (-128.0, 128.0)
        u8 = np.clip((ch - lo) / (hi - lo) * 255, 0, 255).astype(np.uint8)
        meds.append(cv2.medianBlur(u8, k).astype(np.float32) / 255 * (hi - lo) + lo)
    dL = lab[..., 0] - meds[0]
    dC = np.hypot(lab[..., 1] - meds[1], lab[..., 2] - meds[2])
    nL = 1.4826 * float(np.median(np.abs(dL[~pw]))) + 0.3
    nC = 1.4826 * float(np.median(dC[~pw])) + 0.3
    strong = ((np.abs(dL) > max(MARK['strong'], MARK['strong_noise'] * nL)) |
              (dC > max(MARK['chroma'], MARK['strong_noise'] * nC))) & ~pw
    weak = ((np.abs(dL) > max(MARK['weak'], MARK['weak_noise'] * nL)) |
            (dC > max(MARK['chroma'] * 0.6, MARK['weak_noise'] * nC))) & ~pw
    inb = np.zeros(pw.shape, bool)
    g = max(0.15 * max(bw, bh), S * MARK['near']) * loose   # Claude's box can be a little off
    inb[max(0, int(y0 - g - Y0)):int(y1 + g - Y0), max(0, int(x0 - g - X0)):int(x1 + g - X0)] = True
    seeds = strong & inb
    if not seeds.any():
        return None
    n, ids, st, _ = cv2.connectedComponentsWithStats(weak.astype(np.uint8), connectivity=8)
    hit = set(int(v) for v in np.unique(ids[seeds]) if v > 0)
    # a line that runs right through, well past the box on both sides, is part of the scene (the line where the cloth
    # meets the floor, a seam), not the thing Claude marked
    ext = max(max(bw, bh), S * 0.01)
    for i in list(hit):
        x, y, w, h, _a = st[i]
        gx0, gy0, gx1, gy1 = x + X0, y + Y0, x + w + X0, y + h + Y0
        if (gx0 < x0 - ext and gx1 > x1 + ext) or (gy0 < y0 - ext and gy1 > y1 + ext):
            hit.discard(i)
    if not hit:
        return None
    m = np.isin(ids, list(hit))
    if m.sum() > MARK['most'] * m.size:                   # most of the window: a surface, not a mark
        return None
    # the pieces of one thing joined (a stick seen in parts), holes inside closed, then a margin for its soft edge
    m = cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_CLOSE, backdrop._k(max(2, S * MARK['join']))) > 0
    m = cv2.dilate(m.astype(np.uint8), backdrop._k(max(2, S * MARK['grow']))) > 0
    m &= ~pw
    if core is not None and m.any():                      # right up to the person's outline, never onto them
        cw = core[Y0:Y1, X0:X1]
        m |= backdrop._grow(m, S * MARK['hug']) & pw & ~backdrop._grow(cw, 1)
    full = np.zeros((H, W), bool)
    full[Y0:Y1, X0:X1] = m
    return full if full.any() else None


def _banded(lo, unk_d, S):
    """True when the surface right around the hole runs in bands across (its light changes up and down far more than
    sideways), as where the cloth meets the floor."""
    ring = backdrop._grow(unk_d, S * 0.02) & ~unk_d
    _banded.hit = False
    if ring.sum() < 200:
        return False
    L = _lab(lo)[..., 0]
    gy, gx = np.gradient(L)
    _banded.hit = float(np.abs(gy)[ring].mean()) > 2.5 * float(np.abs(gx)[ring].mean()) and float(np.abs(gy)[ring].mean()) > 0.15
    return _banded.hit


def _carry_rows(lo, unk_d, low):
    """The light in the hole carried across each row from the known light either side of it (held at the last known
    value where the hole meets the picture's edge)."""
    out = low.copy()
    xs = np.arange(lo.shape[1])
    for r in np.nonzero(unk_d.any(1))[0]:
        known = ~unk_d[r]
        if known.sum() < 3:
            continue
        holes = unk_d[r]
        for c in range(3):
            out[r, holes, c] = np.interp(xs[holes], xs[known], lo[r, known, c])
    return out


def _patch(detail, comp, clean, Ll, Lf, banded, grain):
    """The texture for a hole from ONE clean piece of the surface nearby, as big as the hole, whose light is closest to
    the light the hole gets (and, across a band like the floor line, from the same rows). Real structure, no tile
    blending. None when no clean piece that big is near."""
    ys, xs = np.nonzero(comp)
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    h, w = y1 - y0, x1 - x0
    H, W = comp.shape
    if h >= H or w >= W:
        return None
    I = cv2.integral(clean.astype(np.uint8))
    box = lambda J: J[h:H + 1, w:W + 1] - J[0:H - h + 1, w:W + 1] - J[h:H + 1, 0:W - w + 1] + J[0:H - h + 1, 0:W - w + 1]
    ok = box(I) >= 0.97 * h * w                           # a carpet is full of tiny specks: nearly clean will do
    if banded:                                            # the same rows, so the band lines up
        rows = np.zeros(ok.shape, bool)
        rows[max(0, y0 - 2):y0 + 3] = True
        ok &= rows
    if not ok.any():
        return None
    mean = box(cv2.integral(Ll.astype(np.float64))) / (h * w)
    want = float(Lf[comp].mean())
    # the same surface: its texture as strong as right around the hole (carpet for carpet, smooth cloth for cloth)
    e = grain.astype(np.float64)                          # the finest grain only: an edge inside does not count
    ring = backdrop._grow(comp, max(4, 0.15 * max(h, w))) & ~comp & clean
    e_ring = float(e[ring].mean()) if ring.sum() > 50 else float(e[clean].mean())
    e_rect = box(cv2.integral(e)) / (h * w)
    ratio = np.abs(np.log((e_rect + 1) / (e_ring + 1)))
    ok &= ratio < 0.5                                     # never smooth cloth for carpet, or carpet for cloth
    if not ok.any():
        return None
    py, px = np.mgrid[0:ok.shape[0], 0:ok.shape[1]]
    cost = np.abs(mean - want) + 12.0 * ratio + 0.01 * np.hypot(py - y0, px - x0)
    cost[~ok] = np.inf
    sy, sx = np.unravel_index(int(np.argmin(cost)), cost.shape)
    out = np.zeros_like(detail)
    out[y0:y1, x0:x1] = detail[sy:sy + h, sx:sx + w]
    return out


def _fill(f, hole, people, S, avoid=None):
    """The hole filled from the clean surface right around it: its light inpainted from beside it, its texture copied
    in tiles from clean surface of the same brightness nearby, the camera's grain on top. Float in, float out."""
    H, W = hole.shape
    out = f.copy()
    m = int(S * 0.04)
    dt = cv2.distanceTransform(hole.astype(np.uint8), cv2.DIST_L2, 3)
    n, ids, st, _ = cv2.connectedComponentsWithStats(hole.astype(np.uint8), 8)
    for i in range(1, n):
        x, y, w, h, a = st[i]
        mm = int(max(m, 1.3 * max(w, h)))               # room around a big hole for one clean piece as big as it
        X0, Y0, X1, Y1 = max(0, x - mm), max(0, y - mm), min(W, x + w + mm), min(H, y + h + mm)
        fc = f[Y0:Y1, X0:X1]
        comp = ids[Y0:Y1, X0:X1] == i
        # the light is what is smoother than half the hole's width; everything finer (grain, and on a big hole the
        # carpet's clumps too) is texture, copied in
        thick = 2.0 * float(dt[Y0:Y1, X0:X1][comp].max())
        blur = float(np.clip(thick * 0.25, S * 0.003, S * 0.012))
        unk = comp | ((hole[Y0:Y1, X0:X1] | people[Y0:Y1, X0:X1]) & ~comp)
        if avoid is not None:                             # another surface (cloth above carpet) lends nothing
            unk = unk | (avoid[Y0:Y1, X0:X1] & ~comp)
        unk_src = unk | _specks(fc, S)                    # texture never comes from a speck or a person
        lo = backdrop._nblur(fc, (~unk).astype(np.float32), blur)       # no colour from people or the hole bleeds in
        t = max(3, int(S * 0.004))
        unk_d = cv2.dilate(unk.astype(np.uint8), backdrop._k(t)) > 0
        low = cv2.inpaint(np.clip(lo, 0, 255).astype(np.uint8), unk_d.astype(np.uint8) * 255, t,
                          cv2.INPAINT_TELEA).astype(np.float32)
        if _banded(lo, unk_d, S):                         # bands across (the floor line): carried across row by row,
            ok = (~unk).astype(np.float32)                # its light smoothed sideways only, so the line stays sharp
            sx, sy = blur, max(1.0, S * 0.0015, 0.35 * blur)  # grain never carried across as streaks
            den = np.maximum(cv2.GaussianBlur(ok, (0, 0), sigmaX=sx, sigmaY=sy), 1e-4)
            lo = cv2.GaussianBlur(fc * ok[..., None], (0, 0), sigmaX=sx, sigmaY=sy) / den[..., None]
            low = _carry_rows(lo, unk_d, low)
        else:
            low = cv2.GaussianBlur(low, (0, 0), blur)
        detail = fc - lo
        # texture from clean surface whose light is like the light each part of the hole gets: cloth for cloth, carpet
        # for carpet, even inside one repair (a band of brightness at a time, blended where they meet)
        Ll, Lf = _lab(lo)[..., 0], _lab(low)[..., 0]
        clean = ~backdrop._grow(unk, S * 0.006) & ~backdrop._grow(unk_src & ~unk, S * 0.002)
        tile = int(max(16, min(96, S * 0.02))) // 2 * 2
        grain = ((fc - cv2.GaussianBlur(fc, (0, 0), max(1.0, S * 0.0007))) ** 2).sum(2)
        piece = _patch(detail, comp, clean, Ll, Lf, _banded.hit, grain) if comp.sum() > tile * tile else None
        tex = piece if piece is not None else np.zeros_like(fc)
        wsum = np.zeros(comp.shape, np.float32)
        lv = Lf[comp]
        for c in (np.arange(np.floor(lv.min() / 6) * 6, lv.max() + 6, 6) if piece is None else []):
            band = np.exp(-((Lf - c - 3) / 4.5) ** 2) * comp
            if band.max() < 0.3:
                continue
            src = clean & (np.abs(Ll - c - 3) < 8)
            if src.sum() <= tile * tile * 4:
                src = clean & (np.abs(Ll - c - 3) < 16)
            if src.sum() <= tile * tile * 4:
                continue
            tex += backdrop._texture(detail, band > 0.05, src, tile) * band[..., None]
            wsum += band
        if piece is None:
            tex = tex / np.maximum(wsum, 1e-3)[..., None]
        ring = backdrop._grow(comp, S * 0.01) & ~unk
        if ring.sum() > 100:                              # the grain the tiles did not bring
            want_g = backdrop._grain(fc, ring)
            have_g = backdrop._grain(low + tex, comp)
            add = np.sqrt(np.maximum(want_g ** 2 - have_g ** 2, 0)).astype(np.float32)
            noise = cv2.GaussianBlur(np.random.default_rng(17 + i).normal(0, 1, fc.shape).astype(np.float32), (0, 0), 0.5) * 1.6
            tex = tex + noise * add[None, None, :]
        # a soft edge: the repair fades into the photo over a few pixels, never onto a person
        # a soft edge that fades in from the spot's own border, so nothing outside the spot changes (a fade reaching
        # outside mixed the photo with a blurred copy of itself: a smooth band beside the repair)
        fe = max(1.0, S * 0.0015, 0.04 * thick)
        wgt = np.clip(cv2.distanceTransform(comp.astype(np.uint8), cv2.DIST_L2, 3) / fe, 0, 1).astype(np.float32)
        blk = out[Y0:Y1, X0:X1]
        blk[:] = blk * (1 - wgt[..., None]) + (low + tex) * wgt[..., None]
    return out


def _even(f, people, box, S, loose=1.0):
    """Uneven light in box (a smudge, a blotch, a tide line): the light there is set to a smooth fit of the surface's
    own light around it; the texture and grain stay, and so do strong edges (the line where cloth meets floor).
    Returns (new float image, changed mask) or (f, None)."""
    H, W = people.shape
    x0, y0, x1, y1 = box
    pad = max(0.4 * max(x1 - x0, y1 - y0), S * 0.02) * loose
    X0, Y0, X1, Y1 = _win(box, pad, W, H)
    fc = f[Y0:Y1, X0:X1]
    pw = people[Y0:Y1, X0:X1]
    sd = max(1.5, S * EVEN['detail'] * loose)
    ok = (~pw).astype(np.float32)
    low = backdrop._nblur(fc, ok, sd) if (~pw).any() else fc
    L = _lab(cv2.GaussianBlur(fc, (0, 0), max(1.0, S * 0.0015)))[..., 0]
    gy, gx = np.gradient(L)
    hh, ww = pw.shape
    # only long lines that run across are kept (the line where cloth meets floor); a blotch's own rim is not a line
    e = (np.hypot(gx, gy) * max(1.0, S * 0.0015) > EVEN['edge']) & ~pw
    ne, eid, est, _ = cv2.connectedComponentsWithStats(e.astype(np.uint8), connectivity=8)
    longs = [i for i in range(1, ne) if est[i, 2] >= 0.6 * ww or est[i, 3] >= 0.6 * hh]
    edge = backdrop._grow(np.isin(eid, longs), S * 0.003) if longs else np.zeros(pw.shape, bool)
    yy, xx = np.mgrid[0:hh, 0:ww].astype(np.float32)
    n, ids = cv2.connectedComponents((~edge & ~backdrop._grow(pw, S * 0.004)).astype(np.uint8), connectivity=4)
    inb = np.zeros(pw.shape, bool)
    inb[int(y0 - Y0):int(y1 - Y0), int(x0 - X0):int(x1 - X0)] = True
    fit = low.copy()
    use = np.zeros(pw.shape, bool)
    X = np.stack([np.ones_like(xx), xx / ww, yy / hh, (xx / ww) ** 2, (yy / hh) ** 2, (xx / ww) * (yy / hh)], -1)
    for i in range(1, n):
        reg = ids == i
        if not (reg & inb).any() or (reg & ~inb).sum() < 200:
            continue
        A = X[reg]
        sub = np.arange(len(A))
        if len(sub) > 40000:
            sub = np.random.default_rng(3).choice(len(A), 40000, replace=False)
        for c in range(3):
            y = low[..., c][reg]
            wts = np.where((inb[reg])[sub], 0.3, 1.0)      # the surface around counts most
            for _ in range(4):
                coef = np.linalg.lstsq(A[sub] * wts[:, None], y[sub] * wts, rcond=None)[0]
                r = y[sub] - A[sub] @ coef
                s_ = 1.4826 * np.median(np.abs(r)) + 1e-3
                wts = np.where(inb[reg][sub], 0.3, 1.0) / np.maximum(1.0, np.abs(r) / (2.0 * s_))
            fit[..., c][reg] = A @ coef
        use |= reg & inb
    if not use.any():
        return f, None
    wgt = cv2.GaussianBlur(use.astype(np.float32), (0, 0), max(1.0, S * EVEN['feather'], 0.12 * min(x1 - x0, y1 - y0)))
    wgt *= ~backdrop._grow(pw, S * 0.002)
    wgt *= ~edge
    out = f.copy()
    out[Y0:Y1, X0:X1] = fc + (fit - low) * wgt[..., None]
    changed = np.zeros((H, W), bool)
    changed[Y0:Y1, X0:X1] = wgt > 0.02
    return out, changed


def _flat(f, people, box, S):
    """True when the box's fine texture is much weaker than the same surface's around it (a smeared or flat patch)."""
    H, W = people.shape
    X0, Y0, X1, Y1 = _win(box, max(S * 0.02, 0.5 * max(box[2] - box[0], box[3] - box[1])), W, H)
    L = _lab(f[Y0:Y1, X0:X1])[..., 0]
    soft = cv2.GaussianBlur(L, (0, 0), max(1.0, S * 0.0015))
    fine = L - soft
    pw = people[Y0:Y1, X0:X1]
    inb = np.zeros(pw.shape, bool)
    inb[box[1] - Y0:box[3] - Y0, box[0] - X0:box[2] - X0] = True
    a = inb & ~pw
    if a.sum() < 100:
        return False
    # the same surface only: smooth cloth next to a grainy carpet is not a flat patch
    lvl = cv2.GaussianBlur(L, (0, 0), max(2.0, S * 0.006))
    b = ~inb & ~pw & (np.abs(lvl - float(np.median(lvl[a]))) < 5)
    if b.sum() < 100:
        return False
    return float(np.sqrt((fine[a] ** 2).mean())) < EVEN['flat'] * float(np.sqrt((fine[b] ** 2).mean()))


def _surface(f, people, box, S, mark=None):
    """The surface the mark lies on, around box: grainy carpet or smooth cloth (by the strength of the fine grain),
    whichever most of the mark (or the box's middle) is on. A full-size bool mask, or None."""
    H, W = people.shape
    X0, Y0, X1, Y1 = _win(box, max(S * 0.03, 0.6 * max(box[2] - box[0], box[3] - box[1])), W, H)
    L = _lab(f[Y0:Y1, X0:X1])[..., 0]
    fine = L - cv2.GaussianBlur(L, (0, 0), max(1.0, S * backdrop.IRON['grain']))
    ok = (~people[Y0:Y1, X0:X1]).astype(np.float32)
    e = np.sqrt(backdrop._nblur(fine * fine, ok, S * 0.006))
    rough = e > backdrop.IRON['carpet']
    if mark is not None and mark[Y0:Y1, X0:X1].any():
        on = mark[Y0:Y1, X0:X1]
    else:
        on = np.zeros(rough.shape, bool)
        cy, cx = (box[1] + box[3]) // 2 - Y0, (box[0] + box[2]) // 2 - X0
        on[max(0, cy - 3):cy + 4, max(0, cx - 3):cx + 4] = True
    want = rough[on].mean() >= 0.5
    same = (rough == want)
    # a mark on the carpet never pulls the carpet up over the cloth: closed so the carpet's own specks stay inside
    same = cv2.morphologyEx(same.astype(np.uint8), cv2.MORPH_CLOSE, backdrop._k(max(2, S * 0.004))) > 0
    full = np.zeros((H, W), bool)
    full[Y0:Y1, X0:X1] = same
    _surface.other = np.zeros((H, W), bool)               # the other surface next to it (cloth over carpet), only there
    _surface.other[Y0:Y1, X0:X1] = ~same
    return full


def despeckle(f, people, S):
    """Spot healing over the whole backdrop and floor, with no Claude: every small speck that stands out from the
    surface around it (dust, dirt, a petal, a white fleck on the cloth) is cloned over from clean surface right beside
    it, its light matched to the spot. Long lines, the edges of props and anything touching a person stay as shot.
    Returns (f, how many)."""
    H, W = people.shape
    u8 = np.clip(f + 0.5, 0, 255).astype(np.uint8)
    sm = cv2.GaussianBlur(u8, (0, 0), max(0.8, S * SPECK['smooth']))
    lab = cv2.cvtColor(sm, cv2.COLOR_RGB2LAB)
    k = int(max(9, S * SPECK['k'])) // 2 * 2 + 1
    med = np.stack([cv2.medianBlur(np.ascontiguousarray(lab[..., c]), k) for c in range(3)], -1).astype(np.float32)
    lab = lab.astype(np.float32)
    dL = (lab[..., 0] - med[..., 0]) / 2.55
    dC = np.hypot(lab[..., 1] - med[..., 1], lab[..., 2] - med[..., 2])
    k2 = int(max(15, S * 0.02)) // 2 * 2 + 1                # the surface's own grain, measured around each spot
    nL = cv2.medianBlur(np.clip(np.abs(dL) * 10, 0, 255).astype(np.uint8), k2).astype(np.float32) / 10 * 1.4826 + 0.3
    nC = cv2.medianBlur(np.clip(dC * 10, 0, 255).astype(np.uint8), k2).astype(np.float32) / 10 * 1.4826 + 0.3
    strong = (np.abs(dL) > np.maximum(SPECK['strong'], SPECK['noise'] * nL)) | (dC > np.maximum(SPECK['chroma'], SPECK['noise'] * nC))
    weak = (np.abs(dL) > np.maximum(SPECK['strong'] * 0.55, SPECK['noise'] * 0.6 * nL)) | (dC > np.maximum(SPECK['chroma'] * 0.6, SPECK['noise'] * 0.6 * nC))
    bg = ~backdrop._grow(people, S * SPECK['people'])
    gy, gx = np.gradient(med[..., 0] / 2.55)                 # edges of things (props, the floor line) in the smooth picture
    edge = backdrop._grow(np.hypot(gx, gy) > SPECK['edge'], 4)
    weak &= bg & ~edge
    n, ids, st, _ = cv2.connectedComponentsWithStats(weak.astype(np.uint8), 8)   # a speck's faint edge goes with it
    big = S * SPECK['size']
    hit = set(np.unique(ids[strong & weak]).tolist()) - {0}
    small = [i for i in hit if st[i, 4] >= SPECK['area'] and max(st[i, 2], st[i, 3]) <= big]
    # a bit of something bigger (the end of a stick, a cable) is left whole for the Claude step
    large = np.isin(ids, [i for i in hit if max(st[i, 2], st[i, 3]) > big])
    near_large = backdrop._grow(large, 6) if large.any() else np.zeros_like(large)
    keep = [i for i in small if not near_large[ids == i].any()]
    if not keep:
        return f, 0
    holes = backdrop._grow(np.isin(ids, keep), 2)
    bad = holes | ~bg | edge
    medrgb = np.stack([cv2.medianBlur(np.ascontiguousarray(u8[..., c]), k) for c in range(3)], -1).astype(np.float32)
    soft = cv2.GaussianBlur(f, (0, 0), 3.0)
    out = f.copy()
    done = 0
    for i in keep:
        x, y, w, h, _a = st[i]
        X0, Y0, X1, Y1 = max(0, x - 9), max(0, y - 9), min(W, x + w + 9), min(H, y + h + 9)
        comp = backdrop._grow(ids[Y0:Y1, X0:X1] == i, 3)
        ring = backdrop._grow(comp, 5) & ~comp
        # only a speck on a broad surface (carpet, cloth): one on a thin thing (a chair rail, a prop's edge) stays
        if np.abs(soft[Y0:Y1, X0:X1][ring].mean(0) - medrgb[(Y0 + Y1) // 2, (X0 + X1) // 2]).max() > SPECK['broad']:
            continue
        sh = int(1.6 * max(w, h)) + 8
        best = None
        for dy, dx in ((0, sh), (0, -sh), (sh, 0), (-sh, 0), (sh, sh), (-sh, -sh), (sh, -sh), (-sh, sh),
                       (0, 2 * sh), (0, -2 * sh), (2 * sh, 0), (-2 * sh, 0)):
            sy0, sx0 = Y0 + dy, X0 + dx
            if sy0 < 0 or sx0 < 0 or sy0 + (Y1 - Y0) > H or sx0 + (X1 - X0) > W:
                continue
            if bad[sy0:sy0 + Y1 - Y0, sx0:sx0 + X1 - X0][comp].any():
                continue
            # the patch's surroundings must match the speck's, like lining up a clone stamp
            diff = float(np.abs(soft[sy0:sy0 + Y1 - Y0, sx0:sx0 + X1 - X0] - soft[Y0:Y1, X0:X1])[ring].mean())
            if diff < SPECK['match'] and (best is None or diff < best[0]):
                best = (diff, sy0, sx0)
        if best is None:
            continue
        _d, sy0, sx0 = best
        src = f[sy0:sy0 + Y1 - Y0, sx0:sx0 + X1 - X0]
        shift = medrgb[Y0:Y1, X0:X1] - medrgb[sy0:sy0 + Y1 - Y0, sx0:sx0 + X1 - X0]
        wgt = np.maximum(cv2.GaussianBlur(comp.astype(np.float32), (0, 0), 1.0), comp * 1.0)[..., None]
        blk = out[Y0:Y1, X0:X1]
        blk[:] = blk * (1 - wgt) + (src + shift) * wgt
        done += 1
    return out, done


def _repaint(f, people, box, S, core, loose=1.0):
    """Damage on a prop (chipped paint on a stool or box, scratches on a chair leg): the prop's surface in the box is
    painted again in its own colour, its shading kept, the chips and scratches gone, its outline kept. Never on a
    person. Returns (f, mask) or (f, None)."""
    H, W = people.shape
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    # the whole prop, wherever Claude's box sits on it (a box around its chipped top edge still repaints all of it)
    X0, Y0, X1, Y1 = _win(box, max(bw, bh) * REPAINT['reach'] * loose, W, H)
    fc = f[Y0:Y1, X0:X1]
    low = cv2.GaussianBlur(fc, (0, 0), max(2.0, S * 0.003))
    lab = _lab(low)
    cw = backdrop._grow(core[Y0:Y1, X0:X1], 2) if core is not None else np.zeros(lab.shape[:2], bool)
    mid = np.zeros(cw.shape, bool)
    mid[int(y0 + bh * 0.25 - Y0):int(y1 - bh * 0.25 - Y0), int(x0 + bw * 0.25 - X0):int(x1 - bw * 0.25 - X0)] = True
    if (mid & ~cw).sum() < 50:
        return f, None
    dom = np.median(lab[mid & ~cw], 0)
    if dom[0] > REPAINT['dark'] or np.hypot(dom[1], dom[2]) > REPAINT['chroma']:
        return f, None                                    # only painted dark, near neutral props; wood keeps its grain
    dist = np.linalg.norm(lab - dom, axis=2)
    region = (dist < 14 * loose) & ~cw
    region = cv2.morphologyEx(region.astype(np.uint8), cv2.MORPH_CLOSE, backdrop._k(max(2, S * 0.005))) > 0
    # the chips and scratches inside it are part of it: holes not open to the window's edge are filled
    inv = (~region).astype(np.uint8)
    nh, hid, hst, _ = cv2.connectedComponentsWithStats(inv, 4)
    hh, ww = region.shape
    for j in range(1, nh):
        xx, yy, w2, h2, _a = hst[j]
        if xx > 0 and yy > 0 and xx + w2 < ww and yy + h2 < hh:
            region |= hid == j
    nr, rid = cv2.connectedComponents(region.astype(np.uint8), connectivity=8)
    on = np.unique(rid[mid & region])
    region = np.isin(rid, on[on > 0]) & ~cw
    # a solid prop (a box, a stool's seat) is filled out to its whole outline, so chips along its edges go too; a prop
    # with gaps in it (legs, a chair's frame) keeps its own shape
    pts = cv2.findNonZero(region.astype(np.uint8))
    if pts is not None and len(pts) > 20:
        hull = np.zeros(region.shape, np.uint8)
        cv2.fillPoly(hull, [cv2.convexHull(pts)], 1)
        hull = (hull > 0) & ~cw
        if hull.sum() <= REPAINT['hull'] * region.sum():
            region = hull
    # chips along its edges where the bare wood shows (much lighter than the paint and than the floor or cloth
    # around it) are part of the prop too, so its outline comes out clean
    labraw = _lab(fc)
    Lraw = labraw[..., 0]
    band = backdrop._grow(region, S * REPAINT['edge']) & ~region
    ring = backdrop._grow(region, S * REPAINT['edge'] * 3) & ~backdrop._grow(region, S * REPAINT['edge'] * 1.5) & ~cw
    _repaint.override = None
    took = np.zeros(region.shape, bool)
    if region.any():
        if ring.sum() > 50:
            light = (Lraw > dom[0] + REPAINT['chip']) & (Lraw > float(np.median(Lraw[ring])) + REPAINT['chip_out'])
        else:                                             # all around it is the cut-out (a chair, the person on it)
            light = Lraw > dom[0] + REPAINT['chip']
        light &= Lraw > REPAINT['chip_L']                 # as light as bare wood or white paint, never carpet or shade
        chips = band & light & ~cw
        # the cut-out often takes a prop's chipped edge in with the person sitting on it: chip-coloured pixels on the
        # cut-out's outer fringe, inside the prop's own outline, are the prop's (never blue or red clothes, never deep
        # inside the person)
        cwin = core[Y0:Y1, X0:X1] if core is not None else np.zeros(region.shape, bool)
        depth = cv2.distanceTransform(cwin.astype(np.uint8), cv2.DIST_L2, 3)
        rect = np.zeros(region.shape, np.uint8)
        pts0 = cv2.findNonZero(region.astype(np.uint8))
        if pts0 is not None and len(pts0) > 20:
            cv2.fillPoly(rect, [np.int32(cv2.boxPoints(cv2.minAreaRect(pts0)))], 1)
        rect = backdrop._grow(rect > 0, S * REPAINT['edge'])
        wood = (labraw[..., 2] > -4) & (np.hypot(labraw[..., 1], labraw[..., 2]) < REPAINT['chip_C'])   # bare wood or white chips, never a blue dress
        # on the cut-out's fringe the prop's edge may be duller (its blend into the paint): a lower bar there
        light_in = (Lraw > dom[0] + REPAINT['chip'] * 0.6) & (Lraw > REPAINT['chip_L'] * 0.65)
        inside = band & (light | light_in) & cwin & (depth <= S * REPAINT['fringe']) & rect & wood
        # the 2 px soft edge taken with each chip may cover the paint or the chip's blend into it, never the dress
        wood_or_dark = (labraw[..., 2] > -4) | (Lraw < dom[0] + 10)
        chips &= wood
        took = backdrop._grow(chips | inside, 2) & backdrop._grow(region, S * REPAINT['edge'] + 2) & (~cw | backdrop._grow(inside, 2)) & rect & wood_or_dark
        region |= took
        # then a thin rim round the whole outline: anything there lighter than the paint and not the dress (dust,
        # the last dots of a chip, a corner) is the prop's edge and is painted too
        rim = (backdrop._grow(region, S * REPAINT['rim']) & ~region & rect & wood_or_dark & (Lraw > dom[0] + 6)
               & (~cw | (cwin & (depth <= S * REPAINT['fringe']))))
        took |= rim
        region |= rim
        inside = inside | (rim & cwin)
        if inside.any():
            ov = np.zeros((H, W), bool)
            # with the few blend pixels just beyond (wood coloured or dark, never the dress), so the person's warm
            # colour lift later does not draw a thin brown line round the repainted edge
            ov[Y0:Y1, X0:X1] = backdrop._grow(took & cwin, 3) & cwin & wood_or_dark & rect
            _repaint.override = ov
    if region.sum() < 100 or region.sum() > 0.95 * region.size:
        return f, None
    clean = region & (dist < 8)
    if clean.sum() < 50:
        clean = region
    hh_, ww_ = region.shape
    yy_, xx_ = np.mgrid[0:hh_, 0:ww_].astype(np.float32)
    Xm = np.stack([np.ones_like(xx_), xx_ / ww_, yy_ / hh_, (xx_ / ww_) ** 2, (yy_ / hh_) ** 2, (xx_ / ww_) * (yy_ / hh_)], -1)
    fit = fc.copy()
    A = Xm[clean]
    for c in range(3):
        yv = low[..., c][clean]
        wts = np.ones(len(yv))
        for _ in range(3):
            coef = np.linalg.lstsq(A * wts[:, None], yv * wts, rcond=None)[0]
            r = yv - A @ coef
            s_ = 1.4826 * np.median(np.abs(r)) + 1e-3
            wts = 1.0 / np.maximum(1.0, np.abs(r) / (2.0 * s_))
        fit[..., c] = Xm @ coef
    g = backdrop._grain(fc, clean) * 0.5                # a little of the camera's grain, so it is not plastic
    noise = cv2.GaussianBlur(np.random.default_rng(29).normal(0, 1, fc.shape).astype(np.float32), (0, 0), 0.6) * 1.4
    paint = fit + noise * g[None, None, :]
    wgt = cv2.GaussianBlur(region.astype(np.float32), (0, 0), 1.2) * region
    wgt = np.maximum(wgt, cv2.erode(region.astype(np.uint8), backdrop._k(2)).astype(np.float32))
    wgt = np.maximum(wgt, took.astype(np.float32))          # chips painted in full: half a chip still shows as a line
    out = f.copy()
    out[Y0:Y1, X0:X1] = fc * (1 - wgt[..., None]) + paint * wgt[..., None]
    full = np.zeros((H, W), bool)
    full[Y0:Y1, X0:X1] = region
    return out, full


def _prop_boxes(rgb, person):
    """Where a painted dark prop could be (a black box or stool someone sits on): solid, dark, colourless shapes in
    the lower part of the frame right beside a person, not at the frame's sides (the black studio is there). Only a
    proposal: Opus says which really are chipped props (the dark gaps in a chair look the same to this). Boxes in
    rgb's pixels, at most three."""
    H, W = rgb.shape[:2]
    S = max(H, W)
    pp = np.clip(person, 0, 1)
    q = 4
    sm = cv2.resize(rgb, (W // q, H // q), interpolation=cv2.INTER_AREA).astype(np.float32)
    lab = _lab(cv2.GaussianBlur(sm, (0, 0), 1.5))
    ps = cv2.resize(pp.astype(np.float32), (W // q, H // q), interpolation=cv2.INTER_AREA)
    dark = (lab[..., 0] < REPAINT['prop_L']) & (np.hypot(lab[..., 1], lab[..., 2]) < REPAINT['prop_C']) & (ps < 0.3)
    dark = cv2.morphologyEx(dark.astype(np.uint8), cv2.MORPH_OPEN, backdrop._k(1))
    n, ids, st, _ = cv2.connectedComponentsWithStats(dark, 8)
    h, w = dark.shape
    near_p = backdrop._grow(ps > 0.5, S / q * REPAINT['prop_near'])
    out = []
    for i in range(1, n):
        x, y, bw, bh, a = st[i]
        if not (REPAINT['prop_min'] * h * w <= a <= REPAINT['prop_max'] * h * w):
            continue
        if x <= 1 or x + bw >= w - 1 or y + bh < h * 0.4:
            continue
        comp = ids == i
        if not (comp & near_p).any():
            continue
        hull = np.zeros(comp.shape, np.uint8)
        cv2.fillPoly(hull, [cv2.convexHull(cv2.findNonZero(comp.astype(np.uint8)))], 1)
        if hull.sum() > 1.25 * a:
            continue
        out.append((a, [x * q, y * q, (x + bw) * q, (y + bh) * q]))
    return [b for _a, b in sorted(out, reverse=True)[:3]]


PROPS = """Each numbered row is a close-up from a studio photo with one thing outlined in orange.
{rows}
For each row say whether the outlined thing is a painted prop that people sit or lean on (a box, a stool, a bench)
whose paint is chipped, peeling or scuffed so the retoucher would paint it clean. Say false for the dark gaps seen
through a chair's frame, a shadow, the black studio, a person's clothes, or a prop whose paint is already clean."""

PROPS_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['rows'], 'properties': {'rows': {'type': 'array', 'items': {
    'type': 'object', 'additionalProperties': False, 'required': ['row', 'chipped', 'note'],
    'properties': {'row': {'type': 'integer'}, 'chipped': {'type': 'boolean'}, 'note': {'type': 'string'}}}}}}


def _ask_props(rgb, person, have, info):
    """Opus looks at each proposed dark prop and says which are chipped; those come back as repaint items (unless
    Claude's own look already listed them)."""
    boxes = _prop_boxes(rgb, person)
    boxes = [b for b in boxes if not any(h['kind'] == 'repaint' and min(b[2], h['box'][2]) > max(b[0], h['box'][0])
                                         and min(b[3], h['box'][3]) > max(b[1], h['box'][1]) for h in have)]
    if not boxes:
        return []
    items = [{'what': 'dark prop', 'kind': 'repaint', 'surface': 'other', 'box': b} for b in boxes]
    ims = sheets(rgb, rgb, items, per=3)
    rows = ' '.join(f'Row {i + 1}: the outlined shape.' for i in range(len(items)))
    ans, cost = _ask('props', ims, PROPS.format(rows=rows), PROPS_SCHEMA, CFG['find'])
    info['cost'] += cost
    yes = {int(r.get('row', 0)) for r in ans.get('rows') or [] if r.get('chipped') is True}
    return [dict(it, what='chipped paint on a dark prop') for i, it in enumerate(items) if i + 1 in yes]


def _darker(f, people, box, S):
    """How much of the box is darker than the darkest tenth of the surface right around it (a smudge left behind):
    about 0.1 on clean carpet or cloth, far more where a smudge is."""
    H, W = people.shape
    x0, y0, x1, y1 = box
    X0, Y0, X1, Y1 = _win(box, 0.5 * max(x1 - x0, y1 - y0), W, H)
    L = _lab(cv2.GaussianBlur(f[Y0:Y1, X0:X1], (0, 0), max(1.0, S * 0.002)))[..., 0]
    pw = backdrop._grow(people[Y0:Y1, X0:X1], S * 0.006)
    inb = np.zeros(pw.shape, bool)
    inb[y0 - Y0:y1 - Y0, x0 - X0:x1 - X0] = True
    a, b = inb & ~pw, ~inb & ~pw
    if a.sum() < 100 or b.sum() < 100:
        return 0.0
    return float((L[a] < np.percentile(L[b], 10)).mean())


def repair(f, people, it, S, loose=1.0, core=None):
    """One item repaired on f (float). Returns (new f, changed mask) or (f, None) when nothing could be done."""
    H, W = people.shape
    box = it['box']
    kind = it['kind']
    if kind == 'repaint':
        g, m = _repaint(f, people, box, S, core, loose)
        if m is not None and _repaint.override is not None:          # the prop's chips the cut-out had taken in
            repair.override = _repaint.override if repair.override is None else (repair.override | _repaint.override)
        return g, m
    if kind == 'uneven' and _flat(f, people, box, S):
        kind = 'smear'
    surface = None
    if kind == 'object' and loose > 1:                    # the precise removal was not clean: the whole spot rebuilt,
        kind = 'smear'                                    # on the surface the mark lies on only (carpet or cloth)
        surface = _surface(f, people, box, S, it.get('mask'))
    if kind == 'object':
        m = _mark(f, people, box, S, loose, core)
        if m is None:
            return f, None
        g = _fill(f, m, people, S)
        if loose == 1.0 and _darker(g, people, box, S) > EVEN['left']:
            g2, m2 = repair(f, people, {**it, 'mask': m}, S, 1.5, core)   # a smudge left where it lay: rebuild the spot
            if m2 is not None:
                return g2, m | m2
        return g, m
    if kind == 'smear':
        g = 0.1 * max(box[2] - box[0], box[3] - box[1]) * loose
        x0, y0, x1, y1 = _win(box, g, W, H)
        if (x1 - x0) * (y1 - y0) > MARK['rebuild'] * H * W:   # too big to rebuild safely: left as shot
            return f, None
        m = np.zeros((H, W), bool)
        m[y0:y1, x0:x1] = True
        m &= ~people
        if surface is not None:
            m &= surface
            if core is not None and m.any():              # right up to the person's outline, never onto them
                m |= backdrop._grow(m, S * MARK['hug']) & people & ~backdrop._grow(core, 1)
            return (_fill(f, m, people, S, avoid=_surface.other), m) if m.any() else (f, None)
        if core is not None and m.any():                  # right up to the person's outline, never onto them
            m |= backdrop._grow(m, S * MARK['hug']) & people & ~backdrop._grow(core, 1)
        if not m.any():
            return f, None
        return _fill(f, m, people, S), m
    if (box[2] - box[0]) * (box[3] - box[1]) > MARK['rebuild'] * H * W:   # too big to even out safely: left as shot
        return f, None
    return _even(f, people, box, S, loose)


repair.override = None
_repaint.override = None


# ---------------------------------------------------------------- 3. check, 4. guide

CHECK = """Each row in these pictures is one repair on a finished studio photo: on the left the spot before, on the right
after. The orange box shows what was to be taken out. Dark spots are shown brighter in both, so you can see them.
{rows}
For each row say:
- "done": it is gone and the spot now looks like the backdrop or floor around it
- "left": it can still be seen, fully or partly
- "worse": the right side looks wrong (blurred, smeared, a flat or repeated patch, a seam, a colour that does not
  belong) or something that belongs in the photo is gone (part of a person, their clothes, a chair, a shadow by the feet)"""

CHECK_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['rows'], 'properties': {'rows': {'type': 'array', 'items': {
    'type': 'object', 'additionalProperties': False, 'required': ['row', 'verdict', 'note'],
    'properties': {'row': {'type': 'integer'}, 'verdict': {'type': 'string', 'enum': ['done', 'left', 'worse']},
                   'note': {'type': 'string'}}}}}}

GUIDE = """You guide the studio's checker. Each row in these pictures is a repair on a finished studio photo that the
checker could not settle: on the left the spot before, on the right after the last try. The orange box shows what was
to be taken out. Dark spots are shown brighter in both.
{rows}
For each row decide what goes to print, as the studio's head retoucher would for a customer's print: "keep" when the
right side is better than the left (the thing is gone or mostly gone, even if the repair is not perfect when you look
closely), "undo" only when the right side is worse than the left (a smear, seam or blotch that draws the eye more than
the thing did) or something that belongs in the photo is gone (part of a person, their clothes, a chair, a shadow by
the feet, the line where the cloth meets the floor)."""

GUIDE_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['rows'], 'properties': {'rows': {'type': 'array', 'items': {
    'type': 'object', 'additionalProperties': False, 'required': ['row', 'decision', 'note'],
    'properties': {'row': {'type': 'integer'}, 'decision': {'type': 'string', 'enum': ['keep', 'undo']},
                   'note': {'type': 'string'}}}}}}


def _crop_pair(before, after, box, side=440):
    H, W = before.shape[:2]
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    r = max(x1 - x0, y1 - y0, 120) * 1.1
    X0, Y0 = int(np.clip(cx - r, 0, max(0, W - 2 * r))), int(np.clip(cy - r, 0, max(0, H - 2 * r)))
    X1, Y1 = int(min(W, X0 + 2 * r)), int(min(H, Y0 + 2 * r))
    pair = []
    dark = float(_lab(before[Y0:Y1, X0:X1].astype(np.float32))[..., 0].mean()) < 35
    for a in (before, after):
        c = a[Y0:Y1, X0:X1].astype(np.float32)
        if dark:                                          # shadows lifted the same on both sides
            c = 255.0 * (c / 255.0) ** 0.55
        im = Image.fromarray(np.clip(c, 0, 255).astype(np.uint8))
        sc = side / max(im.size)
        im = im.resize((max(1, int(im.width * sc)), max(1, int(im.height * sc))), Image.LANCZOS)
        ImageDraw.Draw(im).rectangle([(x0 - X0) * sc - 3, (y0 - Y0) * sc - 3, (x1 - X0) * sc + 3, (y1 - Y0) * sc + 3],
                                     outline=(255, 150, 0), width=2)
        pair.append(im)
    return pair


def sheets(before, after, items, per=3, side=500):
    """Before and after pairs, numbered rows, a few rows per picture."""
    out = []
    for s in range(0, len(items), per):
        chunk = items[s:s + per]
        sh = Image.new('RGB', (2 * side + 60, len(chunk) * (side + 10)), (32, 32, 32))
        d = ImageDraw.Draw(sh)
        for j, it in enumerate(chunk):
            a, b = _crop_pair(before, after, it['box'], side)
            y = j * (side + 10)
            sh.paste(a, (40, y))
            sh.paste(b, (50 + side, y))
            d.text((8, y + 8), str(s + j + 1), fill=(255, 255, 255))
        out.append(sh)
    return out


def _rows(items):
    return '\n'.join(f"Row {i + 1}: {it['what']}" for i, it in enumerate(items))


def _undo(f, orig, m, S):
    w = cv2.GaussianBlur(backdrop._grow(m, S * 0.003).astype(np.float32), (0, 0), max(1.0, S * 0.002))
    return f * (1 - w[..., None]) + orig * w[..., None]


# ---------------------------------------------------------------- the whole step

def _key(rgb):
    small = cv2.resize(rgb, (256, int(256 * rgb.shape[0] / rgb.shape[1])), interpolation=cv2.INTER_AREA)
    return hashlib.sha1(small.tobytes() + str(rgb.shape).encode()).hexdigest()[:20]


def _cache(key):
    data = os.environ.get('REDPHOTO_ENGINE_DATA')
    return os.path.join(data, 'eyes', key + '.json') if data else None


# the cloth's crunch (2 Dec 2026, the owner: "ours look a bit more ragged, theirs smooth"): measured on the 15 pairs in
# each photo's own frame, plain backdrop cloth had a third more 1 to 3 px texture than Paramount's, carpet and people
# about the same. Their editors' cloth is creamier at that scale; its grain and its clouds they keep.
SOFT = {'cloth': 0.3, 'carpet': 2.0, 'away': 15}


def soften_cloth(rgb, person):
    """The plain backdrop cloth's 1 to 3 px texture turned down by SOFT cloth (a third, to Paramount's level); its
    finest grain, its clouds and folds, the carpet, people and props stay as they are. Returns (rgb, share changed)."""
    f = rgb.astype(np.float32)
    L = _lab(f)[..., 0]
    fine = L - cv2.GaussianBlur(L, (0, 0), 1.5)
    e = np.sqrt(cv2.GaussianBlur(fine * fine, (0, 0), 15))
    pp = np.clip(person, 0, 1)
    away = cv2.dilate((pp > 0.05).astype(np.uint8), np.ones((SOFT['away'], SOFT['away']), np.uint8)) > 0
    w = cv2.GaussianBlur(((e <= SOFT['carpet']) & ~away).astype(np.float32), (0, 0), 4)
    band = cv2.GaussianBlur(f, (0, 0), 1.0) - cv2.GaussianBlur(f, (0, 0), 3.0)
    out = f - SOFT['cloth'] * band * w[..., None]
    out = np.where((pp > 0.5)[..., None], f, out)
    return np.clip(out + 0.5, 0, 255).astype(np.uint8), round(float((w > 0.5).mean()), 3)


def heal(rgb, person):
    """Only the spot healing (no Claude on this PC): the small specks on the backdrop and floor cloned over, people as
    shot. Returns (rgb, info)."""
    H, W = rgb.shape[:2]
    S = max(H, W)
    pp = np.clip(person, 0, 1)
    try:
        f, n = despeckle(rgb.astype(np.float32), backdrop._grow(pp > 0.2, S * 0.003), S)
    except Exception as e:                                # never lose a customer's edit over this step
        return rgb, {'skipped': f'error: {e}'[:160]}
    return np.where((pp > 0.5)[..., None], rgb, np.clip(f + 0.5, 0, 255).astype(np.uint8)), {'specks': n}


def look(rgb, person):
    """The whole step on the backdrop-cleaned photo (uint8, full size; person 0 to 1): small specks healed first, then
    up to CFG rounds of find, repair, check. Returns (rgb, info)."""
    t0 = time.time()
    H, W = rgb.shape[:2]
    S = max(H, W)
    pp = np.clip(person, 0, 1)
    people = backdrop._grow(pp > 0.2, S * 0.003)
    core = pp > 0.5
    orig = rgb.astype(np.float32)
    info = {'found': 0, 'fixed': 0, 'undone': 0, 'specks': 0, 'cost': 0.0}
    repair.override = None
    look.override = None
    keep = lambda: (pp > 0.5) & ~(repair.override if repair.override is not None else False)   # people as shot
    cp = _cache(_key(rgb))
    if cp and os.path.exists(cp):                         # decided before (Less or More of the same photo)
        try:
            kept = json.load(open(cp, encoding='utf-8'))
            f = orig
            if kept['info'].get('specks'):
                f, _n = despeckle(f, people, S)
            for it in sorted(kept['items'], key=lambda it: (it.get('round', 1), it.get('painter') == 'gemini')):
                if it.get('painter') == 'gemini':                 # Gemini's fill, as it was painted
                    f = gemini.paste(f, gemini.load(os.path.join(os.path.dirname(cp), it['patch']), it['win']))
                else:
                    f, _m = repair(f, people, it, S, it.get('loose', 1.0), core)
            out = np.where(keep()[..., None], rgb, np.clip(f + 0.5, 0, 255).astype(np.uint8))
            look.override = repair.override
            return out, {**kept['info'], 'cached': True}
        except Exception:
            pass
    f = orig
    settled = lambda: np.where((pp > 0.5)[..., None], rgb, np.clip(f + 0.5, 0, 255).astype(np.uint8))
    try:
        if CFG.get('specks', True):
            f, info['specks'] = despeckle(f, people, S)
        items = []
        for rnd in range(max(1, int(CFG.get('rounds', 1)))):
            cur = np.clip(f + 0.5, 0, 255).astype(np.uint8)
            found, cost = find(cur, again=rnd > 0)
            info['cost'] += cost
            if rnd == 0:                                  # chipped dark props, proposed by our code, judged by Opus
                found += _ask_props(cur, pp, found, info)
            for it in found:
                it['round'] = rnd + 1
            items += found
            if not found:
                break
            f = _round(f, people, core, S, found, info)
        info['found'] = len(items)
        info['fixed'] = sum(1 for it in items if it.get('result') == 'fixed')
        info['undone'] = sum(1 for it in items if it.get('result') == 'undone')
        plain = lambda it: {k: v for k, v in it.items() if k not in ('mask', 'patch')}
        info['items'] = [plain(it) for it in items]
        info['seconds'] = round(time.time() - t0, 1)
        info['cost'] = round(info['cost'], 4)
        out = np.where(keep()[..., None], rgb, np.clip(f + 0.5, 0, 255).astype(np.uint8))
        look.override = repair.override                   # a prop's pixels the cut-out had taken: not the person's
        if cp:                                            # numpy numbers (a prop's box) saved as plain ones
            try:
                os.makedirs(os.path.dirname(cp), exist_ok=True)
                fixed = []
                for i, it in enumerate(items):
                    if it.get('result') != 'fixed':
                        continue
                    d = plain(it)
                    if it.get('painter') == 'gemini':         # Gemini's pixels kept beside the decisions
                        d['patch'], d['win'] = f'{os.path.basename(cp)[:-5]}-g{i + 1}.png', it['patch']['win']
                        gemini.save(it['patch'], os.path.join(os.path.dirname(cp), d['patch']))
                    fixed.append(d)
                text = json.dumps({'items': fixed, 'info': info},
                                  default=lambda v: v.item() if hasattr(v, 'item') else
                                  v.tolist() if hasattr(v, 'tolist') else str(v))
                with open(cp + '.tmp', 'w', encoding='utf-8') as fh:
                    fh.write(text)
                os.replace(cp + '.tmp', cp)
            except Exception:                             # a cache that cannot be saved never costs the edit
                pass
        return out, info
    except EyesError as e:                                # Claude not reachable or not signed in: the specks healed
        return settled(), {'skipped': str(e)[:160], 'specks': info['specks'], 'cost': round(info['cost'], 4)}
    except Exception as e:                                # never lose a customer's edit over this step: what was
        import sys                                        # finished (the specks, whole rounds) stays, people as shot
        import traceback
        print(traceback.format_exc(), file=sys.stderr, flush=True)
        return settled(), {'skipped': f'error: {e}'[:160], 'specks': info['specks'], 'cost': round(info['cost'], 4)}


def _round(base, people, core, S, items, info):
    """One round on base (float): each item repaired, all checked by Sonnet before and after; one more try for what is
    not clean (the whole spot rebuilt on its own surface); Opus keeps or undoes what is still not settled. Returns the
    new float picture."""
    H, W = people.shape
    before = np.clip(base + 0.5, 0, 255).astype(np.uint8)
    f = base
    done, nothing = [], []
    for it in items:
        f2, m = repair(f, people, it, S, 1.0, core)
        if m is None:
            it['result'] = 'nothing'
            nothing.append(it)
            continue
        it['mask'], it['loose'] = m, 1.0
        f = f2
        done.append(it)
    if not done:
        return _gemini(f, base, before, people, core, S, nothing, info)[0]
    cur = np.clip(f + 0.5, 0, 255).astype(np.uint8)
    again = []
    for it, (v, note) in zip(done, _check(before, cur, done, info, 'check', CHECK, CHECK_SCHEMA, CFG['check'], 'verdict')):
        it['verdict'], it['note'] = v, note
        if v == 'done':
            it['result'] = 'fixed'
        elif CFG.get('retry'):                            # not clean yet, or not right: one more try, reaching further
            again.append(it)
        else:
            f = _undo(f, base, it['mask'], S)
            it['result'] = 'undone'
    if not again:
        return _gemini(f, base, before, people, core, S, nothing, info)[0]
    settle = []
    for it in again:
        f0 = _undo(f, base, it['mask'], S)
        f2, m = repair(f0, people, it, S, 1.5, core)
        if m is not None:
            it['mask'], it['loose'], f = m | it['mask'], 1.5, f2
        settle.append(it)
    cur = np.clip(f + 0.5, 0, 255).astype(np.uint8)
    stuck = []
    for it, (v, note) in zip(settle, _check(before, cur, settle, info, 'check', CHECK, CHECK_SCHEMA, CFG['check'], 'verdict')):
        it['verdict'], it['note'] = v, note
        if v == 'done':
            it['result'] = 'fixed'
        else:
            stuck.append(it)
    f, left = _gemini(f, base, before, people, core, S, stuck + nothing, info)   # what our tools could not clean
    stuck = [it for it in left if it.get('result') != 'nothing']
    if stuck:                                             # Opus decides what goes to print
        info['guide'] = info.get('guide', 0) + len(stuck)
        for it, (dcs, note) in zip(stuck, _check(before, cur, stuck, info, 'guide', GUIDE, GUIDE_SCHEMA, CFG['guide'], 'decision')):
            it['decision'], it['guide_note'] = dcs, note
            if dcs == 'keep':
                it['result'] = 'fixed'
            else:
                f = _undo(f, base, it['mask'], S)
                it['result'] = 'undone'
    return f


def _gem_hole(it, people, core, S):
    """The area Gemini paints for an item: its box with a margin, off the people, plus whatever our own repair had
    marked; None when there is nothing or it is too big."""
    H, W = people.shape
    x0, y0, x1, y1 = it['box']
    X0, Y0, X1, Y1 = _win(it['box'], 0.08 * max(x1 - x0, y1 - y0) + S * 0.002, W, H)
    m = np.zeros((H, W), bool)
    m[Y0:Y1, X0:X1] = True
    m &= ~people
    if it.get('mask') is not None:
        m |= it['mask']
    m &= ~core
    return m if m.any() and m.sum() <= gemini.CFG['most'] * H * W else None


def _gemini(f, base, before, people, core, S, items, info):
    """What our own tools could not clean (things and smears only, not uneven light or a prop's paint) goes to Gemini
    when it is connected: each spot's own repair taken back, Gemini's fill put in its place, all of them checked by
    Sonnet; a fill that is not clean leaves the picture as it was. Returns (f, the items still not settled)."""
    todo = [it for it in items if it['kind'] in ('object', 'smear')]
    if not todo or not gemini.ready():
        return f, items
    tried = []
    cur = f
    for it in todo:
        hole = _gem_hole(it, people, core, S)
        if hole is None:
            continue
        start = _undo(cur, base, it['mask'], S) if it.get('mask') is not None else cur
        try:
            p, why = gemini.fill(start, hole, people, core, S, it.get('what', ''), it.get('surface', ''))
        except gemini.GeminiError as e:                  # not reachable, a wrong key, no credit: not asked again here
            info['gemini_error'] = str(e)[:200]
            break
        info['gemini'] = info.get('gemini', 0) + 1
        if p is None:
            it['gemini_note'] = why
            continue
        info['cost'] += p['cost']
        cur = gemini.paste(start, p)
        tried.append((it, p))
    if not tried:
        return f, items
    after = np.clip(cur + 0.5, 0, 255).astype(np.uint8)
    passed = set()
    out = f
    for (it, p), (v, note) in zip(tried, _check(before, after, [t[0] for t in tried], info, 'check', CHECK, CHECK_SCHEMA, CFG['check'], 'verdict')):
        it['gemini_verdict'], it['gemini_check'] = v, note
        if v != 'done':
            continue
        if it.get('mask') is not None:
            out = _undo(out, base, it['mask'], S)
        out = gemini.paste(out, p)
        X0, Y0, X1, Y1 = p['win']
        m = np.zeros(people.shape, bool)
        m[Y0:Y1, X0:X1] = p['a'] > 0.02
        it['mask'] = m if it.get('mask') is None else (m | it['mask'])
        it['result'], it['painter'], it['patch'] = 'fixed', 'gemini', p
        passed.add(id(it))
    info['painted'] = info.get('painted', 0) + len(passed)
    return out, [it for it in items if id(it) not in passed]


def _check(before, after, items, info, step, text, schema, model, field):
    """Sonnet's (or Opus's) verdict per item, in order, with its note; an item it gave no answer for counts as not
    done (Sonnet) or undo (Opus), so nothing is kept unseen."""
    ims = sheets(before, after, items)
    ans, cost = _ask(step, ims, text.format(rows=_rows(items)), schema, model)
    info['cost'] += cost
    got = {}
    for r in ans.get('rows') or []:
        try:
            got[int(r['row'])] = (r[field], str(r.get('note', ''))[:200])
        except (KeyError, TypeError, ValueError):
            pass
    missing = ('undo', 'no answer') if field == 'decision' else ('left', 'no answer')   # never kept unseen
    return [got.get(i + 1, missing) for i in range(len(items))]
