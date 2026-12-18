"""The token slip (17 Dec 2026, the owner: "while thank you, there will be a small printer connected, and they will get
a small bill or token with all the image details, and they will take that and give to the editor"). A slip 80 mm wide
for a receipt printer: the bill, the customer's name and phone, the package, and each chosen photo with its number
(MG1226781, the file name in Studio) and a small picture, so the editor knows which files to edit. Nothing else (the
owner, 17 Dec 2026: "remove the token... Bill, name, phone, package, and 2 photos to edit. That is enough.") and the
date, as on their own paper slip (18 Dec 2026).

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


def _font_for(text, size, bold=False):
    """Segoe UI has no Malayalam or other Indian letters (they print as boxes): Nirmala UI has them (18 Dec 2026)."""
    if any(ord(ch) > 0x24F for ch in str(text)):
        try:
            return ImageFont.truetype(os.path.join(FD, 'Nirmala.ttc'), size, index=1 if bold else 0)
        except OSError:
            pass
    return _font(size, bold)


def path(o):
    return os.path.join(OUTBOX, 'tokens', f"{o['bill_no'] or o['id']}.png")


def make(order_id):
    """Draws the slip for an order and returns its file."""
    o = q1('SELECT * FROM orders WHERE id=?', (order_id,))
    s = q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) or {}
    st = settings()
    pkg = jl(o['package'], {})
    rows = q('SELECT e.photo_id, e.photo_no, p.name, p.orig, p.thumb FROM edits e JOIN photos p ON p.id=e.photo_id WHERE e.order_id=? ORDER BY e.photo_id', (o['id'],))
    if not rows:
        rows = [{'photo_id': pid, 'photo_no': None, **(q1('SELECT name, orig, thumb FROM photos WHERE id=?', (pid,)) or {})} for pid in jl(o['photo_ids'], [])]
    cell = 170
    per_row = 3
    # every package on its own line, long ones wrapped, never cut (18 Dec 2026: more than one package; the owner saw
    # "Regular package (size:8x6)(12-pass" cut on the slip)
    pkgs = [pkg.get('name') or ''] + [i['name'] for i in jl(o.get('items'), []) if i.get('package')]
    # their own paper slip (18 Dec 2026, the owner: "this is the minimum info that should go to the editor"): date,
    # customer name, file numbers, package and bill number
    day = str(o.get('paid_at') or o.get('created_at') or now())[:10]
    try:
        day = f'{day[8:10]}/{day[5:7]}/{day[2:4]}'
    except Exception:
        day = ''
    fields = [('Date', day), ('Bill', o['bill_no'] or ''), ('Name', s.get('name') or ''), ('Phone', s.get('phone') or '')] + \
             [('Package' if i == 0 else '', p) for i, p in enumerate(pkgs) if p]
    probe = ImageDraw.Draw(Image.new('L', (W, 10), 255))

    def wrap(text, f, width):
        lines, cur = [], ''
        for w in str(text).split():
            t = (cur + ' ' + w).strip()
            if cur and probe.textlength(t, font=f) > width:
                lines.append(cur)
                cur = w
            else:
                cur = t
        return lines + ([cur] if cur else [])
    laid = [(label, wrap(v, _font_for(v, 24, True), W - 24 - 150), _font_for(v, 24, True)) for label, v in fields if v]
    h = 40 + sum(len(ls) for _, ls, _ in laid) * 34 + 70 + ((len(rows) + per_row - 1) // per_row) * (cell + 56) + 20
    im = Image.new('L', (W, h), 255)
    d = ImageDraw.Draw(im)
    y = 20                       # only what the editor needs: no studio name or token
    for label, ls, f in laid:
        if label:
            d.text((24, y), label, font=_font(22), fill=0)
        for line in ls:
            d.text((150, y), line, font=f, fill=0)
            y += 34
    y += 8
    d.line((20, y, W - 20, y), fill=0, width=2)
    y += 14
    d.text((24, y), f"File No ({len(rows)} photo{'s' if len(rows) != 1 else ''} to edit)", font=_font(24, True), fill=0)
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
        label = r.get('photo_no') or os.path.splitext(os.path.basename(r.get('orig') or '') or r.get('name') or '')[0]
        d.text((x0 + cell // 2, y0 + cell + 8), label[:16], font=_font(22, True), anchor='mt', fill=0)
    y += ((len(rows) + per_row - 1) // per_row) * (cell + 56)
    out = path(o)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    im.crop((0, 0, W, y)).save(out)
    try:                         # the screen hears at once that the slip is ready (it waited up to 20 s before)
        from .common import bump
        bump()
    except Exception:
        pass
    return out


FAILED = {}     # order id: why the slip last failed to print (read by the "print the slip again" button)


def print_slip(order_id):
    """Makes the slip and sends it to the token printer (Settings, Printing), if one is chosen."""
    FAILED.pop(order_id, None)
    try:
        f = make(order_id)
    except Exception as e:
        log.error('token: the slip could not be made: %s', e)
        return None
    printer = (settings().get('printing') or {}).get('token_printer') or ''
    from .printing import is_pdf, pdf_folder
    if not printer:
        return f
    with Image.open(f) as im:
        hin = im.height / im.width * 3.15
    try:
        flags = 0x08000000 if os.name == 'nt' else 0
        extra = []
        if is_pdf(printer):                          # Print to PDF: the slip goes straight into the PDF folder, no window
            d = os.path.join((settings().get('printing') or {}).get('print_to_file_dir') or pdf_folder(), 'slips')
            os.makedirs(d, exist_ok=True)
            extra = ['-ToFile', os.path.join(d, os.path.splitext(os.path.basename(f))[0] + '.pdf')]
        r = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', os.path.join(TOOLS, 'print_image.ps1'), '-File', f,
                            '-Printer', printer, '-DocName', 'Token ' + os.path.splitext(os.path.basename(f))[0], '-WidthIn', '3.15', '-HeightIn', f'{hin:.2f}'] + extra,
                           capture_output=True, text=True, timeout=90, creationflags=flags)
        out = (r.stdout or r.stderr or '').strip()
        if r.returncode != 0 or 'ERROR' in out:
            FAILED[order_id] = out.splitlines()[-1].replace('ERROR ', '')[:160] if out else f'exit {r.returncode}'
            log.error('token: the slip did not print: %s', out[-200:])
    except Exception as e:
        FAILED[order_id] = str(e)[:160]
        log.error('token: the slip did not print: %s', e)
    return f
