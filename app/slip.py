"""The token slip (17 Dec 2026, the owner: "while thank you, there will be a small printer connected, and they will get
a small bill or token with all the image details, and they will take that and give to the editor"). A slip 80 mm wide
for a receipt printer: the studio, the customer's number, name and phone, the package, and each chosen photo with its
number (MG1226781, the file name in Studio) and a small picture, so the editor knows which files to edit.

Settings, Printing: "Token printer" (a Windows printer, or none: the slip is only saved). Every slip is saved in
<data>\\outbox\\tokens\\<bill>.png and shown on the customer's Thank you screen."""
import json
import os
import subprocess

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .common import OUTBOX, TOOLS, jl, log, now, q, q1, settings

W = 576                     # 80 mm at 203 dpi, the usual receipt printer
FD = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts')


def _font(size, bold=False):
    for f in (('seguisb.ttf', 'segoeuib.ttf', 'arialbd.ttf') if bold else ('segoeui.ttf', 'arial.ttf')):
        try:
            return ImageFont.truetype(os.path.join(FD, f), size)
        except OSError:
            continue
    return ImageFont.load_default()


def path(o):
    return os.path.join(OUTBOX, 'tokens', f"{o['bill_no'] or o['id']}.png")


def make(order_id):
    """Draws the slip for an order and returns its file."""
    o = q1('SELECT * FROM orders WHERE id=?', (order_id,))
    s = q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) or {}
    st = settings()
    pkg = jl(o['package'], {})
    rows = q('SELECT e.photo_id, e.photo_no, p.name, p.thumb FROM edits e JOIN photos p ON p.id=e.photo_id WHERE e.order_id=? ORDER BY e.photo_id', (o['id'],))
    if not rows:
        rows = [{'photo_id': pid, 'photo_no': None, **(q1('SELECT name, thumb FROM photos WHERE id=?', (pid,)) or {})} for pid in jl(o['photo_ids'], [])]
    cell = 170
    per_row = 3
    h = 470 + ((len(rows) + per_row - 1) // per_row) * (cell + 56) + 110
    im = Image.new('L', (W, h), 255)
    d = ImageDraw.Draw(im)
    y = 18
    d.text((W // 2, y), st['studio']['name'], font=_font(30, True), anchor='mt', fill=0)
    y += 44
    d.text((W // 2, y), now().strftime('%d %b %Y  %H:%M'), font=_font(22), anchor='mt', fill=0)
    y += 40
    d.line((20, y, W - 20, y), fill=0, width=2)
    y += 16
    d.text((W // 2, y), 'TOKEN', font=_font(24, True), anchor='mt', fill=0)
    y += 30
    d.text((W // 2, y), str(s.get('token') or o['id']), font=_font(96, True), anchor='mt', fill=0)
    y += 112
    for label, value in (('Bill', o['bill_no'] or ''), ('Name', s.get('name') or ''), ('Phone', s.get('phone') or ''), ('Package', pkg.get('name') or '')):
        if value:
            d.text((24, y), label, font=_font(22), fill=0)
            d.text((150, y), str(value)[:34], font=_font(24, True), fill=0)
            y += 34
    y += 8
    d.line((20, y, W - 20, y), fill=0, width=2)
    y += 14
    d.text((24, y), f"{len(rows)} photo{'s' if len(rows) != 1 else ''} to edit:", font=_font(24, True), fill=0)
    y += 40
    for i, r in enumerate(rows):
        x0 = 24 + (i % per_row) * (cell + 12)
        y0 = y + (i // per_row) * (cell + 56)
        try:
            with Image.open(r.get('thumb') or '') as t:
                t = ImageOps.grayscale(ImageOps.exif_transpose(t))
                t.thumbnail((cell, cell))
                im.paste(t, (x0 + (cell - t.width) // 2, y0 + (cell - t.height) // 2))
        except Exception:
            d.rectangle((x0, y0, x0 + cell, y0 + cell), outline=0)
        label = r.get('photo_no') or os.path.splitext(r.get('name') or '')[0]
        d.text((x0 + cell // 2, y0 + cell + 8), label[:16], font=_font(22, True), anchor='mt', fill=0)
    y += ((len(rows) + per_row - 1) // per_row) * (cell + 56) + 10
    d.line((20, y, W - 20, y), fill=0, width=2)
    d.text((W // 2, y + 18), 'Give this slip to the editor', font=_font(24, True), anchor='mt', fill=0)
    out = path(o)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    im.crop((0, 0, W, y + 70)).save(out)
    return out


def print_slip(order_id):
    """Makes the slip and sends it to the token printer (Settings, Printing), if one is chosen."""
    try:
        f = make(order_id)
    except Exception as e:
        log.error('token: the slip could not be made: %s', e)
        return None
    printer = (settings().get('printing') or {}).get('token_printer') or ''
    if not printer:
        return f
    with Image.open(f) as im:
        hin = im.height / im.width * 3.15
    try:
        flags = 0x08000000 if os.name == 'nt' else 0
        r = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', os.path.join(TOOLS, 'print_image.ps1'), '-File', f,
                            '-Printer', printer, '-DocName', 'Token ' + os.path.splitext(os.path.basename(f))[0], '-WidthIn', '3.15', '-HeightIn', f'{hin:.2f}'],
                           capture_output=True, text=True, timeout=90, creationflags=flags)
        if r.returncode != 0:
            log.error('token: the slip did not print: %s', (r.stdout or r.stderr).strip()[-200:])
    except Exception as e:
        log.error('token: the slip did not print: %s', e)
    return f
