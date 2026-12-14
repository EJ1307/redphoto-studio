"""The studio look: the picture engine (engine/) learned from the studio's own editors, used for every edit when
Settings, Editing, Edit style is "studio" (the default).

What it does to a photo, in order (engine/look.py):
- the studio's crop first when it is worth it (black studio, gear, the floor's end), never into the people;
- the backdrop cleaned the way their editors do it: black studio at the edges, flags, stands, rails, cables and
  the floor's end painted out, folds and creases taken out of the cloth (engine/backdrop.py, PhotoCraft fills);
- your agent (Claude, through the Claude Code command line) looks it over for what is left, our code repairs it,
  Claude checks every repair and undoes any that is not clean (engine/eyes.py);
- what our own tools could not clean is painted by Gemini, once the studio connects it (engine/gemini.py);
- the person's colour and tone through the table learned from the studio's pairs, a little clarity, face retouch
  (real on portraits, light on groups, very light on passports);
- the people centred left to right last of all.

The result is kept as the photo's base picture. The staff tools (Brighter, Darker, the Retouch panel) work on top
of it, so a nudge never runs the engine again. Less, More and Studio look run it again; Claude's decisions are kept
per photo, so that is quick and asks Claude nothing new.

Passports: the engine's passport (eyes level, plain white background, the studio's crop, the three digital files
offices ask for, an 8 photo sheet). The studio logo goes on prints and digital copies when Settings has one.
"""
import hashlib
import json
import os
import threading

from .common import HOME, ROOT, PASSPORT_SPECS, event, jload, log, now_s, settings

os.environ.setdefault('REDPHOTO_ENGINE_DATA', HOME)          # eyes cache, Gemini key (secrets.json), learning

from engine import backdrop, gemini, learn, look, passport as epassport, photo as ephoto  # noqa: E402

LOCK = threading.RLock()            # one engine edit at a time: it is heavy and its models are shared
LOGO = os.path.join(HOME, 'brand', 'logo.png')
LEARN_DIR = os.path.join(HOME, 'learning')


def on():
    return (settings()['editing'].get('look') or 'studio') == 'studio'


_ENV = {k: os.environ.get(k) for k in ('REDPHOTO_EYES', 'REDPHOTO_GEMINI')}   # as the studio (or a test) started it


def _claude():
    """Your agent's Claude for the engine: the one Settings names, else the one agent.py finds. Off in the self test
    (the stand in for Claude), when Settings turns the agent off, or when the server was started with it off."""
    st = settings()['editing']
    fake = bool(os.environ.get('REDPHOTO_FAKE_CLAUDE'))
    eyes_off = fake or not st.get('ai', True) or _ENV['REDPHOTO_EYES'] == '0'
    gem_off = fake or _ENV['REDPHOTO_GEMINI'] == '0'
    for k, off in (('REDPHOTO_EYES', eyes_off), ('REDPHOTO_GEMINI', gem_off)):
        if off:
            os.environ[k] = '0'
        else:
            os.environ.pop(k, None)
    if not eyes_off:
        from . import agent
        cli = st.get('claude_cli') or agent.claude_cli()
        if cli:
            os.environ['REDPHOTO_CLAUDE'] = cli


def note(info):
    """One plain line on what was done, for the Agent screen."""
    k = info.get('kind')
    if k == 'replaced':
        return 'The studio’s own edit, used as it is'
    if info.get('mode') == 'original':
        return 'Original colours, no retouch'
    bits = {'portrait': 'Portrait retouch', 'group': 'Group: light retouch', 'passport': 'Passport'}.get(k, '')
    if k == 'group' and len(info.get('faces') or []) == 1:
        bits = 'Full length: light retouch'
    fg = (look.LOOK.get('fair_glow') or {}).get(k) or {}
    if k in ('portrait', 'group') and info.get('faces') and fg.get('glow', 0) > 0:
        bits += ', face glow'
    if info.get('mode') in ('less', 'more'):
        bits += ', ' + ('lighter' if info['mode'] == 'less' else 'stronger') + ' look'
    bd = info.get('backdrop') or {}
    if bd.get('gemini'):
        bits += ', background changed by Gemini'
    elif bd.get('kept'):
        bits += ', the backdrop was clean: kept as shot'
    elif isinstance(info.get('gemini_bg'), dict) and info['gemini_bg'].get('skipped'):
        bits += ', Gemini not used (' + str(info['gemini_bg']['skipped'])[:60] + ')'
    if bd.get('room'):
        bits += ', a real room: background kept as shot'
    if bd.get('share'):
        bits += ', backdrop cleaned'
    if bd.get('folds'):
        bits += ', folds smoothed'
    ey = info.get('eyes') or {}
    if ey.get('specks'):
        bits += f", {ey['specks']} speck{'s' if ey['specks'] != 1 else ''} healed"
    if ey.get('fixed'):
        bits += f", your agent cleared {ey['fixed']} more mark{'s' if ey['fixed'] != 1 else ''}"
    elif ey.get('found') == 0 and 'skipped' not in ey:
        bits += ', your agent checked: clean'
    if ey.get('painted'):
        bits += f", Gemini painted {ey['painted']} of them"
    if info.get('reframe'):
        bits += ', cropped like the studio'
    if info.get('level'):
        bits += f", levelled {abs(info['level']):g}°"
    if info.get('centred'):
        bits += ', centred'
    if info.get('spots'):
        bits += f", {info['spots']} spot{'s' if info['spots'] != 1 else ''} cleared"
    return bits.lstrip(', ')


def _plain(v):
    """JSON safe copy of the engine's info (numpy numbers and arrays made plain)."""
    try:
        import numpy as np
    except Exception:
        np = None
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items() if k not in ('mask', 'patch')}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    if np is not None:
        if isinstance(v, np.ndarray):
            return None
        if isinstance(v, np.generic):
            return v.item()
    return v


def turn(im, degrees):
    """The picture turned by degrees (clockwise) about its middle in the same frame, and the corners it left empty
    (painted by the look like any gap). The studio's editors level a tilted camera this way (up to 8 degrees in
    their pairs); a finder for it was tried on their 112 pairs and could not tell, so staff set it (Agent, Level)."""
    import numpy as np
    from PIL import Image
    if not degrees:
        return im, None
    out = im.rotate(-degrees, resample=Image.BICUBIC, expand=False, fillcolor=(0, 0, 0))
    m = Image.new('L', im.size, 255).rotate(-degrees, resample=Image.NEAREST, expand=False, fillcolor=0)
    return out, np.asarray(m) < 128


def edit(im, package_kind, mode='auto', degrees=0.0):
    """The studio look on one photo (a PIL picture, already turned and in sRGB). degrees: Level, the turn staff set.
    Returns (picture, info) where info has faces and people in the edited picture's own frame, kind, note and flags."""
    _claude()
    with LOCK:
        im, holes = turn(im, float(degrees or 0))
        fl = ephoto.faces(im)
        kind = 'passport' if package_kind == 'passport' else ('digital' if package_kind == 'digital' else 'print')
        out, info = look.edit(im, fl, kind, mode, holes=holes)
        if degrees:
            info['level'] = float(degrees)
    faces_out = info.get('faces') if info.get('faces') is not None else fl
    flags = []
    if not faces_out:
        flags.append('no_face' if package_kind == 'passport' else 'no_faces')
    if (info.get('backdrop') or {}).get('share', 0) > 0.08 or (info.get('eyes') or {}).get('undone'):
        flags.append('check_backdrop')
    clean = _plain({k: v for k, v in info.items() if k != 'faces'})
    clean['faces'] = _plain(faces_out or [])
    clean['note'] = note(dict(info, faces=faces_out))
    clean['flags'] = flags
    return out, clean


def logo():
    st = settings()['studio']
    return LOGO if st.get('logo_on', True) and os.path.exists(LOGO) else None


def print_file(edited, size, dpi, faces, people=None):
    pf = ephoto.print_file(edited, size, dpi, faces or [], people)
    return look.add_logo(pf, logo())


def digital_copy(edited, long_edge):
    return look.add_logo(ephoto.digital_copy(edited, long_edge), logo())


def passport(edited, pkg):
    """(master, [(name, digital picture)], sheet maker args) for a passport package, the studio's way."""
    spec = dict(look.LOOK['passport'])
    wmm, hmm, _ = PASSPORT_SPECS.get(pkg.get('spec') or '35x45', PASSPORT_SPECS['35x45'])
    sh = dict(spec['sheet'], photo_mm=[wmm, hmm], size=pkg.get('sheet_size') or spec['sheet']['size'],
              count=int(pkg.get('per_sheet') or spec['sheet']['count']))
    p = {'sheet': sh}
    if pkg.get('background'):
        p['background'] = pkg['background']
    with LOCK:
        master, digital, (one, sheet), info = epassport.make(edited, spec, p)
    return master, digital, one, sheet, info


def passport_sheet(one, sheet, dpi, caption):
    return epassport.sheet(one, sheet['size'], sheet['photo_mm'], sheet['count'], dpi, caption)


# ---------------------------------------------------------------- the feedback learner (engine/learn.py)

_learning = threading.Lock()


def note_choice(kind, action):
    """Staff choices (Less, Studio look, More, Original, Photoshop) move the look's strength per kind of photo."""
    try:
        os.makedirs(LEARN_DIR, exist_ok=True)
        with open(os.path.join(LEARN_DIR, 'choices.jsonl'), 'a', encoding='utf-8') as f:
            f.write(json.dumps({'at': now_s(), 'kind': kind, 'action': action}) + '\n')
    except Exception as e:
        log.info('learning: %s', e)


def _log(x):
    try:
        os.makedirs(LEARN_DIR, exist_ok=True)
        with open(os.path.join(LEARN_DIR, 'log.jsonl'), 'a', encoding='utf-8') as f:
            f.write(json.dumps(x, ensure_ascii=False) + '\n')
    except Exception:
        pass


def add_pair(camera, studio_file, bill, customer, kind):
    """A photo the studio finished in Photoshop, kept with its camera photo for the learner."""
    meta = {'bill': bill, 'customer': hashlib.sha256(str(customer).encode()).hexdigest()[:10], 'kind': kind, 'by': 'staff'}
    try:
        r = learn.add_pair(HOME, camera, studio_file, meta)
        _log(dict({'at': now_s(), 'bill': bill}, **_plain(r or {})))
    except Exception as e:
        _log({'at': now_s(), 'bill': bill, 'ok': False, 'why': str(e)})
        return
    threading.Thread(target=maybe_learn, name='learn', daemon=True).start()


def state():
    d = os.path.join(LEARN_DIR, 'pairs')
    metas = []
    if os.path.isdir(d):
        for f in os.listdir(d):
            if f.endswith('.json'):
                m = jload(os.path.join(d, f))
                if m:
                    metas.append(m)
    r = jload(os.path.join(LEARN_DIR, 'report.json')) or None
    return {'pairs': len(metas), 'fresh': sum(1 for m in metas if not m.get('used')), 'running': _learning.locked(),
            'learned': os.path.exists(os.path.join(LEARN_DIR, 'look-person.json')),
            'report': r and {k: r.get(k) for k in ('at', 'pairs', 'customers', 'adopted', 'dE_now', 'dE_new', 'why')},
            'strength': jload(os.path.join(LEARN_DIR, 'strength.json')) or {}}


def run_learn(force=False):
    if not _learning.acquire(blocking=False):
        raise ValueError('Already learning, try again in a few minutes')
    try:
        r = learn.train(HOME, bool(force))
        with LOCK:
            look.load_table()
        event('learn', f"the look learned from {r.get('pairs')} of the studio's edits (closer: {r.get('dE_now')} to {r.get('dE_new')})"
              if r.get('adopted') else f"learning: {r.get('why') or 'kept the look in use'}")
        return _plain(r)
    finally:
        _learning.release()


def maybe_learn():
    try:
        if not _learning.locked() and state()['fresh'] >= 5:
            run_learn()
    except Exception as e:
        log.info('learning: %s', e)


def undo_learn():
    r = learn.undo(HOME)
    with LOCK:
        look.load_table()
    event('learn', f"the look put back to {r.get('now')}")
    return r


# ---------------------------------------------------------------- health

def status():
    out = {'look': 'studio' if on() else 'simple', 'table': look.LEARNED.get('table'),
           'photocraft': bool(backdrop.photocraft()),
           'gemini': gemini.ready(), 'gemini_model': gemini.model() if gemini.ready() else None}
    # only whether the cut-out is there: importing rembg (onnxruntime, scipy, numba) took up to 48 s, and the System
    # check and the desktop app's report wait on this (6 Dec 2026)
    import importlib.util
    try:
        out['rembg'] = importlib.util.find_spec('rembg') is not None and importlib.util.find_spec('onnxruntime') is not None
    except Exception:
        out['rembg'] = False
    return out
