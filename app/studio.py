"""What is left of the automatic studio look (15 Dec 2026, the owner: "the editing part is not required ... keep it in a
different folder"). Paramount's own editors edit every photo in Photoshop (app/editors.py hands the photos over and
takes their files back); the old engine and its bridge are kept in archive/ai-editing and are not loaded.

The names the rest of the app still calls are kept here, so nothing else had to learn a new name: the studio logo,
digital copies, and the staff tools that belonged to the engine answer plainly that it is off.
"""
import os

from .common import HOME, settings

LOGO = os.path.join(HOME, 'brand', 'logo.png')
OFF = 'the automatic editing was taken out: the studio’s editors edit every photo'


def on():
    return False


def logo():
    st = settings()['studio']
    return LOGO if st.get('logo_on', True) and os.path.exists(LOGO) else None


def add_logo(im, logo_path=None):
    """The studio logo at the bottom right (about 8.5 percent of the short side, 4 to 5 percent in)."""
    logo_path = logo_path if logo_path is not None else logo()
    if not logo_path or not os.path.exists(logo_path):
        return im
    from PIL import Image
    lg = Image.open(logo_path).convert('RGBA')
    W, H = im.size
    short = min(W, H)
    w = max(40, int(round(short * 0.085)))
    h = max(1, int(round(lg.height * w / lg.width)))
    lg = lg.resize((w, h), Image.LANCZOS)
    out = im.convert('RGBA')
    out.alpha_composite(lg, (max(0, int(round(W - short * 0.045 - w))), max(0, int(round(H - short * 0.04 - h)))))
    return out.convert('RGB')


def digital_copy(edited, long_edge):
    from PIL import Image
    out = edited.copy()
    out.thumbnail((long_edge, long_edge), Image.LANCZOS)
    return out


def status():
    return {'look': 'editors', 'table': None, 'photocraft': False, 'rembg': True, 'gemini': False, 'gemini_model': None}


def state():
    return {'pairs': 0, 'fresh': 0, 'running': False, 'off': True}


def edit(*a, **k):
    raise RuntimeError(OFF)


def passport(*a, **k):
    raise RuntimeError(OFF)


def passport_sheet(*a, **k):
    raise RuntimeError(OFF)


def print_file(*a, **k):
    raise RuntimeError(OFF)


def note_choice(kind, action):
    return None


def add_pair(*a, **k):
    return None


def run_learn(force=False):
    raise ValueError(OFF)


def undo_learn():
    raise ValueError(OFF)


def maybe_learn():
    return None
