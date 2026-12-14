"""Passport and visa photos the way the studio makes them: eyes level, plain white (or a chosen colour) background,
a head and shoulders master, the small digital files offices ask for, and a print sheet with several copies."""
import os

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import photo, retouch

def new_background(im, colour):
    m, how = photo.person_mask(im)
    m = cv2.GaussianBlur(m, (0, 0), max(1.0, im.width / 1500.0))
    a = np.asarray(im).astype(np.float32)
    bg = np.empty_like(a)
    bg[:] = colour
    out = a * m[..., None] + bg * (1 - m[..., None])
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8)), how


def crop(im, face, aspect, face_share, eye_line, colour):
    """A crop around one face: the face box is face_share of the height, the eyes eye_line from the top."""
    W, H = im.size
    fh = face['h'] * H
    ch = fh / face_share
    cw = ch * aspect
    ey = sum(e[1] for e in face['eyes']) / 2 * H if face.get('eyes') else (face['y'] + face['h'] * 0.4) * H
    cx = (face['x'] + face['w'] / 2) * W
    top, left = ey - eye_line * ch, cx - cw / 2
    canvas = Image.new('RGB', (int(round(cw)), int(round(ch))), tuple(colour))
    canvas.paste(im, (int(round(-left)), int(round(-top))))
    return canvas


def _font(px):
    for n in ('segoeui.ttf', 'arial.ttf', 'DejaVuSans.ttf'):
        p = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts', n)
        if os.path.exists(p):
            return ImageFont.truetype(p, px)
    return ImageFont.load_default()


def sheet(one, sheet_size, photo_mm, count, dpi, caption):
    """Copies of one passport photo on a print sheet (landscape), light cut lines, the bill number in the margin."""
    pw, ph = int(round(photo_mm[0] / 25.4 * dpi)), int(round(photo_mm[1] / 25.4 * dpi))
    pic = photo.unsharp(one.resize((pw, ph), Image.LANCZOS), 0.2, 1.0)
    sw, sh = photo.print_px(sheet_size, dpi)
    sw, sh = sh, sw
    gap, margin, cap = int(dpi * 0.05), int(dpi * 0.08), int(dpi * 0.16)
    cols = max(1, (sw - 2 * margin + gap) // (pw + gap))
    rows = max(1, (sh - 2 * margin - cap + gap) // (ph + gap))
    while cols * rows > count and rows > 1 and cols * (rows - 1) >= count:
        rows -= 1
    page = Image.new('RGB', (sw, sh), (255, 255, 255))
    d = ImageDraw.Draw(page)
    n = 0
    gw, gh = cols * pw + (cols - 1) * gap, rows * ph + (rows - 1) * gap
    ox, oy = (sw - gw) // 2, (sh - gh - cap) // 2
    for r in range(rows):
        for c in range(cols):
            if n >= count:
                break
            x, y = ox + c * (pw + gap), oy + r * (ph + gap)
            page.paste(pic, (x, y))
            d.rectangle([x - 1, y - 1, x + pw, y + ph], outline=(210, 210, 210), width=1)
            n += 1
    d.text((ox, oy + gh + int(dpi * 0.05)), caption, fill=(120, 120, 120), font=_font(int(dpi * 0.08)))
    return page, n


def make(im, spec, package):
    """All passport outputs for one edited photo. Returns (master, [(name, picture)], sheet, info)."""
    fl = photo.faces(im)
    if not fl:
        raise ValueError('No face found. Use a straight on photo for passports.')
    im, ang = retouch.straighten(im, fl, photo.faces)
    if ang:
        fl = photo.faces(im) or fl
    colour = package.get('background') or spec['background']
    if isinstance(colour, str):
        colour = tuple(int(colour.lstrip('#')[i:i + 2], 16) for i in (0, 2, 4))
    face = fl[0]
    # cut a generous area first, so the background step works on the person only
    W, H = im.size
    fh = face['h'] * H
    pad = fh * 1.8
    x0, y0 = max(0, int((face['x'] + face['w'] / 2) * W - pad * 1.3)), max(0, int(face['y'] * H - pad * 0.9))
    x1, y1 = min(W, int((face['x'] + face['w'] / 2) * W + pad * 1.3)), min(H, int((face['y'] + face['h']) * H + pad * 1.6))
    area = im.crop((x0, y0, x1, y1))
    area, how = new_background(area, colour)
    aw, ah = area.size
    f2 = {**face, 'x': (face['x'] * W - x0) / aw, 'y': (face['y'] * H - y0) / ah, 'w': face['w'] * W / aw, 'h': face['h'] * H / ah,
          'eyes': [[(e[0] * W - x0) / aw, (e[1] * H - y0) / ah] for e in face.get('eyes') or []]}
    m = spec['master']
    master = crop(area, f2, m['aspect'], m['face'], m['eyes'], colour)
    digital = []
    for d in package.get('digital') or spec['digital']:
        c = crop(area, f2, d['w'] / d['h'], d['face'], d['eyes'], colour).resize((d['w'], d['h']), Image.LANCZOS)
        digital.append((d['name'], c))
    sh = package.get('sheet') or spec['sheet']
    mm = sh['photo_mm']
    one = crop(area, f2, mm[0] / mm[1], 0.5, 0.43, colour)
    return master, digital, (one, sh), {'level': round(ang, 1), 'background': how}
