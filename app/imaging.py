"""Photo work: loading (EXIF turn, colour profile, RAW), previews, face finding, the automatic edit, applying an
edit recipe, crops for each print size, passport sheets and print files.

The edit is a fixed, safe set of sliders. The automatic part measures the photo; Claude only nudges the sliders
(it never chooses a crop). Every value is clamped, so a bad answer can never wreck a photo.
"""
import io
import math
import os

import cv2
import numpy as np
from PIL import Image, ImageCms, ImageDraw, ImageFont, ImageOps

from .common import MODELS, PASSPORT_SPECS, PRINT_SIZES, log

Image.MAX_IMAGE_PIXELS = 300_000_000
RAW_EXT = {'.cr2', '.cr3', '.nef', '.arw', '.raf', '.dng', '.orf', '.rw2', '.pef', '.srw'}
IMG_EXT = {'.jpg', '.jpeg', '.png', '.tif', '.tiff', '.webp', '.heic'}
SRGB = ImageCms.createProfile('sRGB')
_SRGB_BYTES = ImageCms.ImageCmsProfile(SRGB).tobytes()

# ---------------------------------------------------------------- loading


def is_photo(path):
    e = os.path.splitext(path)[1].lower()
    return e in IMG_EXT or e in RAW_EXT


def load(path, max_edge=None):
    """An RGB sRGB picture the right way up. max_edge shrinks it (fast for JPEG thanks to draft mode)."""
    ext = os.path.splitext(path)[1].lower()
    if ext in RAW_EXT:
        import rawpy
        with rawpy.imread(path) as raw:
            arr = raw.postprocess(use_camera_wb=True, output_bps=8, no_auto_bright=False)
        im = Image.fromarray(arr)
    else:
        if ext == '.heic':
            try:
                import pillow_heif
                pillow_heif.register_heif_opener()
            except Exception:
                raise RuntimeError('HEIC photos need pillow-heif (pip install pillow-heif), or set the camera to JPEG')
        im = Image.open(path)
        if max_edge and im.format == 'JPEG':
            im.draft('RGB', (max_edge, max_edge))
        icc = im.info.get('icc_profile')
        im = ImageOps.exif_transpose(im)
        if im.mode in ('I;16', 'I;16B', 'I'):
            im = im.point(lambda v: v / 256).convert('L')
        if im.mode in ('RGBA', 'LA', 'P'):
            im = im.convert('RGBA')
            bg = Image.new('RGB', im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            im = bg
        if icc:
            try:
                src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
                if 'srgb' not in (ImageCms.getProfileDescription(src) or '').lower():
                    im = ImageCms.profileToProfile(im.convert('RGB') if im.mode not in ('RGB', 'CMYK') else im, src, SRGB, outputMode='RGB')
            except Exception as e:
                log.info('colour profile skipped for %s: %s', os.path.basename(path), e)
        im = im.convert('RGB')
    if max_edge and max(im.size) > max_edge:
        im.thumbnail((max_edge, max_edge), Image.LANCZOS)
    return im


def save_jpeg(im, path, quality=90, dpi=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.part'
    kw = {'quality': quality, 'subsampling': 0 if quality >= 90 else 2, 'optimize': True, 'icc_profile': _SRGB_BYTES}
    if dpi:
        kw['dpi'] = (dpi, dpi)
    im.save(tmp, 'JPEG', **kw)
    os.replace(tmp, path)
    return path


def make_previews(src, preview_path, thumb_path):
    im = load(src, max_edge=1600)
    save_jpeg(im, preview_path, quality=84)
    t = im.copy()
    t.thumbnail((480, 480), Image.LANCZOS)
    save_jpeg(t, thumb_path, quality=80)
    if os.path.splitext(src)[1].lower() in RAW_EXT:
        return im.size
    with Image.open(src) as full:
        w, h = full.size
        if full.getexif().get(0x0112, 1) in (5, 6, 7, 8):
            w, h = h, w
    return w, h


# ---------------------------------------------------------------- faces

_yunet = None


def faces(im):
    """Faces as dicts with x, y, w, h (0 to 1 of the picture), score and eye points. Uses the YuNet model, or the
    Haar finder built into OpenCV if the model file is missing."""
    global _yunet
    small = im.copy()
    small.thumbnail((960, 960))
    a = cv2.cvtColor(np.asarray(small), cv2.COLOR_RGB2BGR)
    H, W = a.shape[:2]
    out = []
    mp = os.path.join(MODELS, 'face_detection_yunet_2023mar.onnx')
    try:
        if os.path.exists(mp):
            if _yunet is None:
                _yunet = cv2.FaceDetectorYN.create(mp, '', (W, H), 0.75, 0.3, 50)
            _yunet.setInputSize((W, H))
            _, res = _yunet.detect(a)
            for r in (res if res is not None else []):
                x, y, w, h = [float(v) for v in r[:4]]
                out.append({'x': x / W, 'y': y / H, 'w': w / W, 'h': h / H, 'score': float(r[14]),
                            'eyes': [[float(r[4]) / W, float(r[5]) / H], [float(r[6]) / W, float(r[7]) / H]],
                            'pts': {'nose': [float(r[8]) / W, float(r[9]) / H],
                                    'mouth': [[float(r[10]) / W, float(r[11]) / H], [float(r[12]) / W, float(r[13]) / H]]}})
        else:
            raise FileNotFoundError(mp)
    except Exception as e:
        log.info('YuNet unavailable (%s), using Haar', e)
        g = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)
        casc = cv2.CascadeClassifier(os.path.join(cv2.data.haarcascades, 'haarcascade_frontalface_default.xml'))
        for (x, y, w, h) in casc.detectMultiScale(g, 1.1, 6, minSize=(int(W * 0.05), int(W * 0.05))):
            out.append({'x': x / W, 'y': y / H, 'w': w / W, 'h': h / H, 'score': 0.8, 'eyes': []})
    out = [f for f in out if f['w'] > 0.02]
    out.sort(key=lambda f: -f['w'] * f['h'])
    return out


# ---------------------------------------------------------------- the automatic edit

RANGES = {                 # slider: (low, high, neutral)
    'exposure': (-1.0, 1.0, 0.0), 'contrast': (-0.35, 0.35, 0.0), 'highlights': (-0.6, 0.6, 0.0),
    'shadows': (-0.6, 0.6, 0.0), 'warmth': (-0.15, 0.15, 0.0), 'tint': (-0.1, 0.1, 0.0),
    'saturation': (-0.4, 0.4, 0.0), 'vibrance': (-0.4, 0.4, 0.0), 'skin_smooth': (0.0, 0.4, 0.0),
    'sharpen': (0.0, 0.8, 0.25), 'black': (0.0, 0.12, 0.0), 'white': (0.82, 1.0, 1.0),
    'wb_r': (0.85, 1.15, 1.0), 'wb_g': (0.85, 1.15, 1.0), 'wb_b': (0.85, 1.15, 1.0),
    # face retouch (app/retouch.py) and passport fixes
    'blemish': (0.0, 1.0, 0.0), 'dark_spots': (0.0, 1.0, 0.0), 'redness': (0.0, 0.8, 0.0), 'under_eye': (0.0, 0.8, 0.0),
    'shine': (0.0, 0.8, 0.0), 'teeth': (0.0, 0.8, 0.0), 'eyes': (0.0, 0.6, 0.0), 'red_eye': (0.0, 1.0, 0.0),
    'straighten': (0.0, 1.0, 0.0), 'white_bg': (0.0, 1.0, 0.0),
}
DELTA_KEYS = ('exposure', 'contrast', 'highlights', 'shadows', 'warmth', 'tint', 'saturation', 'vibrance', 'skin_smooth', 'sharpen',
              'blemish', 'redness', 'under_eye', 'shine', 'teeth', 'eyes', 'red_eye')


def clamp_recipe(r, skin_max=0.2):
    out = {}
    for k, (lo, hi, neutral) in RANGES.items():
        try:
            v = float(r.get(k, neutral))
        except Exception:
            v = neutral
        if not math.isfinite(v):
            v = neutral
        out[k] = round(min(hi, max(lo, v)), 4)
    out['skin_smooth'] = min(out['skin_smooth'], float(skin_max))
    spots = []
    for sp in (r.get('spots') or [])[:300]:                 # the spot brush: [x, y, radius], 0 to 1
        try:
            x, y, rad = (float(v) for v in sp[:3])
            if 0 <= x <= 1 and 0 <= y <= 1 and 0.001 <= rad <= 0.06:
                spots.append([round(x, 5), round(y, 5), round(rad, 5)])
        except Exception:
            pass
    if spots:
        out['spots'] = spots
    return out


def auto_recipe(im, face_list=None):
    """Measures the photo and returns a gentle, safe correction: neutral white balance from grey areas, black and
    white points, and a small exposure fix. Skin tone is never pushed towards a target brightness."""
    s = im.copy()
    s.thumbnail((800, 800))
    a = np.asarray(s).astype(np.float32) / 255.0
    lum = a @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    mx, mn = a.max(axis=2), a.min(axis=2)
    r = {k: v[2] for k, v in RANGES.items()}
    # white balance from near grey pixels (backdrops, clothes); partial correction only
    neutral = ((mx - mn) < 0.07) & (lum > 0.22) & (lum < 0.93)
    if neutral.mean() > 0.03:
        m = a[neutral].mean(axis=0) + 1e-4
        g = float(m.mean())
        for i, k in enumerate(('wb_r', 'wb_g', 'wb_b')):
            r[k] = 1.0 + (g / float(m[i]) - 1.0) * 0.6
    # black and white points, partial
    lo, hi = float(np.percentile(lum, 0.3)), float(np.percentile(lum, 99.7))
    r['black'] = min(0.08, lo) * 0.7
    r['white'] = 1.0 - (1.0 - max(0.85, hi)) * 0.7
    # exposure follows the faces, never the backdrop: a dark backdrop is a style (low key), not a mistake.
    # Only clearly dark or clearly bright faces move, and only part of the way.
    mean = float(lum.mean())
    face_med = None
    if face_list:
        H, W = lum.shape
        meds = []
        for f in face_list[:4]:
            fy0, fy1 = int((f['y'] + f['h'] * 0.2) * H), int((f['y'] + f['h'] * 0.85) * H)
            fx0, fx1 = int((f['x'] + f['w'] * 0.2) * W), int((f['x'] + f['w'] * 0.8) * W)
            roi = lum[max(0, fy0):max(fy0 + 1, fy1), max(0, fx0):max(fx0 + 1, fx1)]
            if roi.size:
                meds.append(float(np.median(roi)))
        face_med = float(np.median(meds)) if meds else None
    if face_med is not None:
        if face_med < 0.20:
            r['exposure'] = min(0.5, math.log2(0.26 / max(face_med, 0.04)) * 0.5)
        elif face_med > 0.85:
            r['exposure'] = max(-0.4, math.log2(0.78 / face_med) * 0.5)
        if face_med < 0.24 and mean > 0.45:          # backlit: lift the shadows a little too
            r['shadows'] = 0.2
    else:
        if mean < 0.18:
            r['exposure'] = min(0.5, math.log2(0.24 / max(mean, 0.04)) * 0.5)
        elif mean > 0.82:
            r['exposure'] = max(-0.4, math.log2(0.74 / mean) * 0.5)
    r['contrast'] = 0.05
    r['vibrance'] = 0.08
    return clamp_recipe(r, 1.0)


def combine(auto, delta, skin_max):
    r = dict(auto)
    for k in DELTA_KEYS:
        if k in (delta or {}):
            try:
                r[k] = r.get(k, RANGES[k][2]) + float(delta[k])
            except Exception:
                pass
    return clamp_recipe(r, skin_max)


def _srgb_to_lin(v):
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)


def _lin_to_srgb(v):
    v = np.clip(v, 0, 1)
    return np.where(v <= 0.0031308, v * 12.92, 1.055 * np.power(v, 1 / 2.4) - 0.055)


def _luts(r):
    """Per channel 256 entry tables: white balance, warmth, tint and exposure in linear light, then levels and the
    tone curve (contrast, highlights, shadows)."""
    x = np.arange(256, dtype=np.float64) / 255.0
    lin = _srgb_to_lin(x)
    gains = [r['wb_r'] * (1 + r['warmth']), r['wb_g'] * (1 - r['tint']), r['wb_b'] * (1 - r['warmth'])]
    ev = 2.0 ** r['exposure']
    out = []
    for g in gains:
        v = _lin_to_srgb(lin * g * ev)
        v = np.clip((v - r['black']) / max(0.05, r['white'] - r['black']), 0, 1)
        c = r['contrast']
        v = v + c * (v - 0.5) * 4 * v * (1 - v)
        v = v + r['shadows'] * 0.35 * 4 * v * (1 - v) * (1 - v)
        v = v + r['highlights'] * 0.35 * 4 * v * (1 - v) * v
        v = np.maximum.accumulate(np.clip(v, 0, 1))
        out.append(np.round(v * 255).astype(np.uint8))
    return out


def apply(im, r, face_list=None):
    """The recipe applied to a picture. Returns a new picture."""
    a = np.asarray(im.convert('RGB'))
    lr, lg, lb = _luts(r)
    a = np.dstack([cv2.LUT(a[..., 0], lr), cv2.LUT(a[..., 1], lg), cv2.LUT(a[..., 2], lb)])
    sat, vib = r['saturation'], r['vibrance']
    if abs(sat) > 1e-3 or abs(vib) > 1e-3:
        f = a.astype(np.float32)
        L = (f @ np.array([0.2126, 0.7152, 0.0722], np.float32))[..., None]
        cur = (f.max(axis=2, keepdims=True) - f.min(axis=2, keepdims=True)) / 255.0
        k = 1.0 + sat + vib * (1.0 - np.clip(cur * 1.6, 0, 1))
        a = np.clip(L + (f - L) * k, 0, 255).astype(np.uint8)
    from . import retouch
    if face_list:
        a, _ = retouch.apply_faces(a, face_list, r)
    if r.get('spots'):
        a = retouch.heal_spots(a, r['spots'])
    return Image.fromarray(a)


def render(im, r, face_list):
    """A whole edit from the original: level the eyes (if asked), colour and light, face retouch, white background (if
    asked). Returns (picture, faces of the result)."""
    if r.get('straighten', 0) > 0.5 and face_list:
        from . import retouch
        im, ang = retouch.straighten(im, face_list)
        if ang:
            face_list = faces(im)
    out = apply(im, r, face_list)
    if r.get('white_bg', 0) > 0.5:
        out = white_background(out)
    return out, face_list


def _smooth_skin(a, face_list, amount):
    H, W = a.shape[:2]
    out = a.copy()
    for f in face_list[:6]:
        fw, fh = f['w'] * W, f['h'] * H
        cx, cy = (f['x'] + f['w'] / 2) * W, (f['y'] + f['h'] / 2) * H
        x0, x1 = int(max(0, cx - fw * 0.9)), int(min(W, cx + fw * 0.9))
        y0, y1 = int(max(0, cy - fh * 1.0)), int(min(H, cy + fh * 1.0))
        if x1 - x0 < 16 or y1 - y0 < 16:
            continue
        roi = a[y0:y1, x0:x1]
        d = int(max(5, min(25, fw / 35)))
        sm = cv2.bilateralFilter(roi, d, 28, d * 1.5)
        mask = np.zeros(roi.shape[:2], np.float32)
        cv2.ellipse(mask, (int(cx - x0), int(cy - y0)), (int(fw * 0.62), int(fh * 0.78)), 0, 0, 360, 1.0, -1)
        mask = cv2.GaussianBlur(mask, (0, 0), max(3, fw / 12))[..., None] * float(amount)
        out[y0:y1, x0:x1] = np.clip(roi * (1 - mask) + sm * mask, 0, 255).astype(np.uint8)
    return out


def sharpen(im, amount, radius=1.0):
    if amount <= 0.01:
        return im
    a = np.asarray(im).astype(np.float32)
    b = cv2.GaussianBlur(a, (0, 0), radius)
    return Image.fromarray(np.clip(a + (a - b) * amount, 0, 255).astype(np.uint8))


# ---------------------------------------------------------------- crops and prints

def print_px(size, dpi):
    s, l = PRINT_SIZES[size]
    return int(round(s * dpi)), int(round(l * dpi))


def crop_for_aspect(w, h, aspect, face_list=None):
    """The biggest box of the given aspect (width / height) inside a w x h picture, placed so the faces sit well:
    centred across, faces in the upper part. Returns (x0, y0, x1, y1)."""
    if w / h > aspect:
        ch, cw = h, h * aspect
    else:
        cw, ch = w, w / aspect
    cx, cy = w / 2, h / 2
    if face_list:
        xs0 = min(f['x'] for f in face_list) * w
        xs1 = max(f['x'] + f['w'] for f in face_list) * w
        ys0 = min(f['y'] for f in face_list) * h
        ys1 = max(f['y'] + f['h'] for f in face_list) * h
        cx = (xs0 + xs1) / 2
        top = (ys0 + ys1) / 2 - ch * 0.36       # faces about a third of the way down
        if ys0 - top < ch * 0.07:               # keep room above the highest head
            top = ys0 - ch * 0.07
        cy = top + ch / 2
    x0 = min(max(0, cx - cw / 2), w - cw)
    y0 = min(max(0, cy - ch / 2), h - ch)
    return int(round(x0)), int(round(y0)), int(round(x0 + cw)), int(round(y0 + ch))


def render_print(edited, size, dpi, face_list, sharpen_amount=0.25):
    """A print file for one photo: cut to the paper's shape, sized to the printer's dots, sharpened for paper."""
    pw, ph = print_px(size, dpi)
    w, h = edited.size
    if w > h:
        pw, ph = ph, pw
    box = crop_for_aspect(w, h, pw / ph, face_list)
    out = edited.crop(box).resize((pw, ph), Image.LANCZOS)
    return sharpen(out, sharpen_amount * 0.8, radius=max(0.6, dpi / 300.0))


def passport_crop(edited, spec, face_list, white_bg=False):
    """One passport photo: head 70 percent of the height, a little room above the head, face centred. Space the
    camera did not catch is filled with white."""
    wmm, hmm, _ = PASSPORT_SPECS[spec]
    W, H = edited.size
    if not face_list:
        raise ValueError('no face found for the passport photo; use a straight on photo')
    f = face_list[0]
    fx, fy, fw, fh = f['x'] * W, f['y'] * H, f['w'] * W, f['h'] * H
    crown = fy - fh * 0.42
    chin = fy + fh * 1.02
    head = chin - crown
    ch = head / 0.70
    cw = ch * wmm / hmm
    top = crown - ch * 0.09
    left = fx + fw / 2 - cw / 2
    src = edited
    if white_bg:
        src = white_background(edited)
    canvas = Image.new('RGB', (int(round(cw)), int(round(ch))), (255, 255, 255))
    canvas.paste(src, (int(round(-left)), int(round(-top))))
    return canvas


_rembg = None


def white_background(im):
    try:
        from rembg import new_session, remove
    except Exception:
        log.info('rembg not installed: passport background left as shot')
        return im
    global _rembg
    if _rembg is None:
        _rembg = new_session('isnet-general-use')
    cut = remove(im, session=_rembg)
    bg = Image.new('RGB', im.size, (255, 255, 255))
    bg.paste(cut, mask=cut.split()[-1])
    return bg


def _font(px, weight='regular'):
    names = {'light': ['segoeuil.ttf', 'arial.ttf'], 'regular': ['segoeui.ttf', 'arial.ttf'], 'semibold': ['seguisb.ttf', 'arialbd.ttf']}[weight]
    for n in names:
        p = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts', n)
        if os.path.exists(p):
            return ImageFont.truetype(p, px)
    return ImageFont.load_default()


def passport_sheet(photo, spec, sheet_size, dpi, caption):
    """Passport photos tiled on one sheet with light cut lines; the bill number goes in the white margin."""
    wmm, hmm, _ = PASSPORT_SPECS[spec]
    pw, ph = int(round(wmm / 25.4 * dpi)), int(round(hmm / 25.4 * dpi))
    one = photo.resize((pw, ph), Image.LANCZOS)
    one = sharpen(one, 0.2)
    sw, sh = print_px(sheet_size, dpi)
    sw, sh = sh, sw                                     # sheets are landscape
    gap = int(dpi * 0.05)
    margin = int(dpi * 0.1)
    cols = max(1, (sw - 2 * margin + gap) // (pw + gap))
    rows = max(1, (sh - 2 * margin - int(dpi * 0.2) + gap) // (ph + gap))
    sheet = Image.new('RGB', (sw, sh), (255, 255, 255))
    d = ImageDraw.Draw(sheet)
    gw, gh = cols * pw + (cols - 1) * gap, rows * ph + (rows - 1) * gap
    ox, oy = (sw - gw) // 2, (sh - gh - int(dpi * 0.2)) // 2
    for rr in range(rows):
        for cc in range(cols):
            x, y = ox + cc * (pw + gap), oy + rr * (ph + gap)
            sheet.paste(one, (x, y))
            d.rectangle([x - 1, y - 1, x + pw, y + ph], outline=(205, 205, 205), width=1)
    d.text((ox, oy + gh + int(dpi * 0.06)), caption, fill=(120, 120, 120), font=_font(int(dpi * 0.09)))
    return sheet, cols * rows


def contact_sheet(pairs, cell=360, labels=None):
    """Before and after pairs side by side, for review pictures and the self test."""
    if not pairs:
        return Image.new('RGB', (cell, cell), 'white')
    rows = []
    for i, (a, b) in enumerate(pairs):
        ims = []
        for im in (a, b):
            t = im.copy()
            t.thumbnail((cell, cell))
            c = Image.new('RGB', (cell, cell), (246, 247, 245))
            c.paste(t, ((cell - t.width) // 2, (cell - t.height) // 2))
            ims.append(c)
        row = Image.new('RGB', (cell * 2 + 12, cell + 30), 'white')
        row.paste(ims[0], (0, 30))
        row.paste(ims[1], (cell + 12, 30))
        dd = ImageDraw.Draw(row)
        dd.text((4, 6), (labels[i] if labels else f'Photo {i + 1}') + '   before / after', fill=(60, 60, 60), font=_font(16))
        rows.append(row)
    out = Image.new('RGB', (rows[0].width, sum(r.height + 10 for r in rows)), 'white')
    y = 0
    for r in rows:
        out.paste(r, (0, y))
        y += r.height + 10
    return out
