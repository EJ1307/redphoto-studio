"""Loading and saving photos, finding faces, thumbnails, and cutting photos to print sizes."""
import io
import os

import cv2
import numpy as np
from PIL import Image, ImageCms, ImageOps

Image.MAX_IMAGE_PIXELS = 300_000_000
HERE = os.path.dirname(os.path.abspath(__file__))
SRGB = ImageCms.createProfile('sRGB')
SRGB_BYTES = ImageCms.ImageCmsProfile(SRGB).tobytes()

# print sizes in inches, short side first
PRINT_SIZES = {'4x6': (4, 6), '6x4': (4, 6), '5x7': (5, 7), '6x8': (6, 8), '8x10': (8, 10), '8x12': (8, 12), '10x12': (10, 12),
               '10x15': (10, 15), '12x15': (12, 15), '12x18': (12, 18), '16x20': (16, 20), '16x24': (16, 24), '20x30': (20, 30), 'A4': (8.27, 11.69)}


def load(path, max_edge=None):
    """An RGB sRGB picture the right way up. max_edge shrinks it (fast for JPEG thanks to draft mode)."""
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
                im = ImageCms.profileToProfile(im.convert('RGB'), src, SRGB, outputMode='RGB')
        except Exception:
            pass
    im = im.convert('RGB')
    if max_edge and max(im.size) > max_edge:
        im.thumbnail((max_edge, max_edge), Image.LANCZOS)
    return im


def shot_time(path):
    try:
        with Image.open(path) as im:
            ex = im.getexif()
            v = ex.get_ifd(0x8769).get(0x9003) or ex.get(0x0132)
            return str(v) if v else None
    except Exception:
        return None


def save_jpeg(im, path, quality=92, dpi=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.part'
    kw = {'quality': quality, 'subsampling': 0 if quality >= 90 else 2, 'optimize': True, 'icc_profile': SRGB_BYTES}
    if dpi:
        kw['dpi'] = (dpi, dpi)
    im.save(tmp, 'JPEG', **kw)
    os.replace(tmp, path)
    return path


def thumbs(src, out_dir):
    """A 480 px thumbnail and a 1600 px preview next to the photo (in its .cache folder)."""
    base = os.path.splitext(os.path.basename(src))[0]
    im = load(src, max_edge=1600)
    prev = save_jpeg(im, os.path.join(out_dir, base + '.preview.jpg'), quality=84)
    t = im.copy()
    t.thumbnail((480, 480), Image.LANCZOS)
    th = save_jpeg(t, os.path.join(out_dir, base + '.thumb.jpg'), quality=80)
    with Image.open(src) as full:
        w, h = full.size
        if full.getexif().get(0x0112, 1) in (5, 6, 7, 8):
            w, h = h, w
    return {'thumb': th, 'preview': prev, 'w': w, 'h': h, 'shotAt': shot_time(src)}


_yunet = None


def faces(im):
    """Faces as dicts with x, y, w, h (0 to 1 of the picture), score, eye points, nose and mouth corners (YuNet)."""
    global _yunet
    small = im.copy()
    small.thumbnail((1280, 1280))
    a = cv2.cvtColor(np.asarray(small), cv2.COLOR_RGB2BGR)
    H, W = a.shape[:2]
    out = []
    mp = os.path.join(HERE, 'models', 'face_detection_yunet_2023mar.onnx')
    if _yunet is None:
        _yunet = cv2.FaceDetectorYN.create(mp, '', (W, H), 0.72, 0.3, 50)
    _yunet.setInputSize((W, H))
    _, res = _yunet.detect(a)
    for r in (res if res is not None else []):
        x, y, w, h = [float(v) for v in r[:4]]
        out.append({'x': x / W, 'y': y / H, 'w': w / W, 'h': h / H, 'score': float(r[14]),
                    'eyes': [[float(r[4]) / W, float(r[5]) / H], [float(r[6]) / W, float(r[7]) / H]],
                    'pts': {'nose': [float(r[8]) / W, float(r[9]) / H],
                            'mouth': [[float(r[10]) / W, float(r[11]) / H], [float(r[12]) / W, float(r[13]) / H]]}})
    out = [f for f in out if f['w'] > 0.012]
    out.sort(key=lambda f: -f['w'] * f['h'])
    return out


_rembg = None


def person_mask(im, long_edge=1400):
    """0 to 1 mask of the people in the picture, at the picture's size: rembg (isnet) when it is installed, else the
    studio wall is keyed out from the picture's edges. Returns (mask, how)."""
    global _rembg
    small = im.convert('RGB').copy()
    small.thumbnail((long_edge, long_edge), Image.LANCZOS)
    try:
        from rembg import new_session, remove
        if _rembg is None:
            _rembg = new_session('isnet-general-use')
        cut = remove(small, session=_rembg, only_mask=True)
        m = np.asarray(cut.convert('L')).astype(np.float32) / 255.0
        how = 'rembg'
    except Exception:
        a = cv2.cvtColor(np.asarray(small), cv2.COLOR_RGB2LAB).astype(np.float32)
        border = np.concatenate([a[:6].reshape(-1, 3), a[:, :6].reshape(-1, 3), a[:, -6:].reshape(-1, 3)])
        bg = np.median(border, 0)
        d = np.linalg.norm(a - bg, axis=2)
        cand = (d < 22).astype(np.uint8)
        n, ids, st, _ = cv2.connectedComponentsWithStats(cand, 4)
        touch = set(np.unique(np.concatenate([ids[0], ids[:, 0], ids[:, -1]]))) - {0}
        bgm = np.isin(ids, list(touch))
        m = 1.0 - cv2.GaussianBlur(bgm.astype(np.float32), (0, 0), 1.5)
        how = 'colour key'
    m = cv2.resize(m, im.size, interpolation=cv2.INTER_LINEAR)
    return np.clip(m, 0, 1), how


BIREFNET = 'birefnet-general-lite'


def birefnet_ready():
    home = os.environ.get('REMBG_HOME') or os.path.join(os.path.expanduser('~'), '.rembg')
    return os.path.exists(os.path.join(home, 'models', BIREFNET, BIREFNET + '.onnx'))


def people_mask(im, long_edge=1600, timeout=600):
    """0 to 1 mask of the people with BiRefNet (engine/cutout_people.py, in its own process), at the picture's size:
    for Gemini's new background, where a part of someone the cut-out misses is painted over. Returns (mask, how);
    without the model, or when it fails, the isnet cut-out (person_mask)."""
    if birefnet_ready():
        import subprocess
        import sys
        import tempfile
        d = tempfile.mkdtemp(prefix='redphoto-cut-')
        src, dst = os.path.join(d, 'in.png'), os.path.join(d, 'out.png')
        try:
            small = im.convert('RGB').copy()
            small.thumbnail((long_edge, long_edge), Image.LANCZOS)
            small.save(src)
            flags = 0x08000000 if os.name == 'nt' else 0        # no console window
            subprocess.run([sys.executable, '-I', os.path.join(HERE, 'cutout_people.py'), src, dst], timeout=timeout,
                           check=True, capture_output=True, creationflags=flags)
            m = np.asarray(Image.open(dst).convert('L').resize(im.size, Image.BILINEAR)).astype(np.float32) / 255.0
            return np.clip(m, 0, 1), 'birefnet'
        except Exception:
            pass
        finally:
            for f in (src, dst):
                try:
                    os.remove(f)
                except OSError:
                    pass
            try:
                os.rmdir(d)
            except OSError:
                pass
    return person_mask(im)


def people_only(mask, face_list):
    """Keeps the parts of a cut-out mask that belong to someone with a face; a light stand, a stool or a bag the
    cut-out took for a person goes back to the background. With no faces found the mask stays as it is."""
    if not face_list:
        return mask
    H, W = mask.shape
    s = min(1.0, 800.0 / max(H, W))
    sw, sh = max(1, int(W * s)), max(1, int(H * s))
    m = (cv2.resize(mask.astype(np.float32), (sw, sh), interpolation=cv2.INTER_AREA) > 0.35).astype(np.uint8)
    n, ids, st, _ = cv2.connectedComponentsWithStats(m, 8)
    keep = np.zeros(n, bool)
    for f in face_list:
        x0, y0 = int(max(0, f['x'] * sw)), int(max(0, f['y'] * sh))
        x1, y1 = int(min(sw, (f['x'] + f['w']) * sw)) + 1, int(min(sh, (f['y'] + f['h']) * sh)) + 1
        keep[np.unique(ids[y0:y1, x0:x1])] = True
    keep[0] = False
    if keep[1:].sum() == 0:
        return mask
    # a piece touching someone (a sleeve or a hem the cut-out split off by a thin line) is theirs too (4 Dec 2026: a
    # white sleeve at the frame's edge was dropped and then painted over as gear); a stand standing apart is not
    near = cv2.distanceTransform((keep[ids] == 0).astype(np.uint8), cv2.DIST_L2, 3) <= max(2.0, 0.006 * max(sw, sh))
    for i in np.unique(ids[near & (ids > 0)]):
        keep[i] = True
    small_keep = keep[ids].astype(np.uint8)
    small_keep = cv2.dilate(small_keep, np.ones((5, 5), np.uint8))     # the soft edge of each person stays
    # scaled up smoothly: a stepped keep mask cut the soft edge's tail into blocks, which showed against a new backdrop
    k = cv2.resize(cv2.GaussianBlur(small_keep.astype(np.float32), (0, 0), 1.0), (W, H), interpolation=cv2.INTER_LINEAR)
    return mask * np.clip(k * 1.5, 0, 1)


def print_px(size, dpi):
    s, l = PRINT_SIZES.get(size, (4, 6))
    return int(round(s * dpi)), int(round(l * dpi))


def crop_for_aspect(w, h, aspect, face_list=None, people=None):
    """The biggest box of the given aspect (width / height) inside a w x h picture, placed so the faces sit well:
    centred across, faces in the upper part, room kept above the highest head. people (top, bottom of the people, 0 to
    1, from the edit) keeps a little room over the heads and, when the feet are in the picture, the feet: a centred
    photo is narrower than the paper, and the print must not cut anyone to fit. Returns (x0, y0, x1, y1)."""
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
        top = (ys0 + ys1) / 2 - ch * 0.36
        if ys0 - top < ch * 0.08:
            top = ys0 - ch * 0.08
        cy = top + ch / 2
    x0 = min(max(0, cx - cw / 2), w - cw)
    y0 = min(max(0, cy - ch / 2), h - ch)
    if people and ch < h - 1:
        hi = people[0] * h - 0.03 * ch                     # at most this far down: a little room over the heads
        lo = people[1] * h + 0.01 * ch - ch if people[1] < 0.995 else 0.0   # at least this far: the feet kept
        y0 = min(max(y0, lo), hi) if lo <= hi else min(y0, hi)   # the heads come first when both cannot fit
        y0 = min(max(0, y0), h - ch)
    return int(round(x0)), int(round(y0)), int(round(x0 + cw)), int(round(y0 + ch))


def unsharp(im, amount, sigma):
    if amount <= 0.005:
        return im
    a = np.asarray(im).astype(np.float32)
    b = cv2.GaussianBlur(a, (0, 0), sigma)
    return Image.fromarray(np.clip(a + (a - b) * amount, 0, 255).astype(np.uint8))


def print_file(edited, size, dpi, face_list, people=None):
    """A print file for one photo: cut to the paper's shape, sized to the printer's dots, a touch of print sharpening."""
    pw, ph = print_px(size, dpi)
    w, h = edited.size
    if w > h:
        pw, ph = ph, pw
    box = crop_for_aspect(w, h, pw / ph, face_list, people)
    out = edited.crop(box).resize((pw, ph), Image.LANCZOS)
    return unsharp(out, 0.25, max(0.6, dpi / 300.0))


def digital_copy(edited, long_edge=2048):
    out = edited.copy()
    out.thumbnail((long_edge, long_edge), Image.LANCZOS)
    return out
