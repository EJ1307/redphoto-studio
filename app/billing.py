"""Prices, bill numbers, the bill PDF, UPI QR codes, payments, voids and the end of day report.

Bill numbers look like RP2611-0007 (the prefix, year and month, a running number that starts again each month), or
MG1126117 in the month-year style, or the number typed from the studio's bill book.
They are given out inside one database transaction and never reused; a void keeps its number.
"""
import io
import json
import os
import re
import urllib.parse

from .common import (BILLS_DIR, jl, log, money, now, now_s, package_by_id, q, q1, settings, tx, next_counter, event)


def items_total(items):
    return round(sum(float(i.get('rate') or 0) * float(i.get('qty') or 1) for i in (items or [])), 2)


def rate_item(code, name=None):
    """A line of the studio's price list (Settings, rate_card) by its code, and its name when two share a code."""
    rows = [r for r in (settings().get('rate_card') or []) if r.get('code') == code]
    if name:
        rows = [r for r in rows if r.get('name') == name] or rows
    return dict(rows[0]) if rows else None


def price(n_photos, pkg, discount=0.0, st=None, items=None):
    st = st or settings()
    base = float(pkg.get('price') or 0) + items_total(items)
    included = int(pkg.get('photos') or 0)
    extra_count = max(0, int(n_photos) - included) if included else 0
    extra_amount = extra_count * float(pkg.get('extra_price') or 0)
    subtotal = base + extra_amount
    discount = max(0.0, min(float(discount or 0), subtotal))
    total = round(subtotal - discount, 2)
    rate = float(st['billing'].get('tax_rate') or 0) / 100.0
    if rate > 0:
        if st['billing'].get('tax_inclusive', True):
            tax = round(total - total / (1 + rate), 2)
        else:
            tax = round(total * rate, 2)
            total = round(total + tax, 2)
    else:
        tax = 0.0
    return {'subtotal': subtotal, 'extra_count': extra_count, 'extra_amount': extra_amount, 'discount': discount, 'tax': tax, 'total': total}


def reprice(order_id, package_id=None, discount=None, photo_ids=None, items=None):
    """Cashier changes before payment: another package, a discount, or fewer or more photos."""
    o = q1('SELECT * FROM orders WHERE id=?', (order_id,))
    if not o or o['status'] not in ('picked', 'billed'):
        raise ValueError('this order can no longer be changed')
    pkg = package_by_id(package_id) if package_id else jl(o['package'], {})
    if not pkg:
        raise ValueError('unknown package')
    ids = jl(o['photo_ids'], [])
    if photo_ids is not None:
        own = {r['id'] for r in q('SELECT id FROM photos WHERE session_id=? AND hidden=0', (o['session_id'],))}
        ids = [int(i) for i in photo_ids if int(i) in own]
        if not ids:
            raise ValueError('choose at least one photo of this customer')
    if items is not None:                         # the price list's extras: lamination, frames, extra copies ...
        clean = []
        for it in items:
            row = rate_item(str(it.get('code') or ''), it.get('name'))
            if not row:
                raise ValueError(f"{it.get('code')} is not on the price list")
            qty = max(1, int(it.get('qty') or 1))
            rate = row.get('rate')
            if rate is None or row.get('unit'):           # no fixed price, or by the square inch or leaf: the cashier says
                rate = float(it.get('rate') or 0)
                if rate <= 0:
                    raise ValueError(f"type the price for {row['name']}")
            clean.append({'code': row['code'], 'name': row['name'], 'rate': float(rate), 'qty': qty, 'unit': row.get('unit') or ''})
        items = clean
    else:
        items = jl(o.get('items'), [])
    p = price(len(ids), pkg, o['discount'] if discount is None else discount, items=items)
    with tx() as c:
        c.execute('UPDATE orders SET package=?, photo_ids=?, subtotal=?, extra_count=?, extra_amount=?, discount=?, tax=?, total=?, items=?, version=COALESCE(version,1)+1 WHERE id=?',
                  (_dumps(pkg), _dumps(ids), p['subtotal'], p['extra_count'], p['extra_amount'], p['discount'], p['tax'], p['total'], _dumps(items), order_id))
    if o['status'] == 'billed':
        bill_pdf(order_id)


def _dumps(v):
    import json
    return json.dumps(v, ensure_ascii=False)


BILL_FORMATS = {                 # name: (pattern, example)
    'year-month': ('{prefix}{YY}{MM}-{n:04d}', 'RP2611-0007'),
    'month-year': ('{prefix}{MM}{YY}{n}', 'MG1126117'),   # the studio's bill book style: month, year, running number
}


def bill_number(b, t, n):
    """A bill number from Settings, Billing: the prefix, the month and year in the chosen order, the running number
    (from 1 again each month)."""
    pat = BILL_FORMATS.get(b.get('format') or 'year-month', BILL_FORMATS['year-month'])[0]
    return pat.format(prefix=(b.get('prefix') or 'RP').strip(), YY=t.strftime('%y'), MM=t.strftime('%m'), n=n)


def make_bill(order_id, typed=None):
    st = settings()
    with tx() as c:
        o = c.execute('SELECT * FROM orders WHERE id=?', (order_id,)).fetchone()
        if not o:
            raise ValueError('no such order')
        if o['status'] not in ('picked', 'billed'):
            raise ValueError(f'order is {o["status"]}')
        bill = o['bill_no']
        typed = re.sub(r'\s+', '', str(typed or '')).upper()[:24]
        if typed and not bill:                           # the number from the studio's bill book
            if not re.fullmatch(r'[A-Z0-9][A-Z0-9/_-]*', typed):
                raise ValueError('a bill number has letters, digits, / and - only')
            if c.execute('SELECT id FROM orders WHERE bill_no=? AND id<>?', (typed, order_id)).fetchone():
                raise ValueError(f'bill {typed} is already used')
            bill = typed
        if not bill:
            t = now()
            n = next_counter(c, f"bill:{t.strftime('%y%m')}")
            while True:
                bill = bill_number(st['billing'], t, n)
                if not c.execute('SELECT id FROM orders WHERE bill_no=?', (bill,)).fetchone():
                    break
                n = next_counter(c, f"bill:{t.strftime('%y%m')}")
        from . import staff
        c.execute("UPDATE orders SET bill_no=?, status='billed', billed_at=COALESCE(billed_at, ?), billed_by=COALESCE(billed_by, ?), version=COALESCE(version,1)+1 WHERE id=?",
                  (bill, now_s(), staff.who()[2] or None, order_id))
    event('bill', f'bill {bill} made', order_id)
    bill_pdf(order_id)
    return bill


def pay(order_id, method):
    method = (method or 'cash').lower()
    if method not in ('cash', 'upi', 'card', 'other', 'none'):
        raise ValueError('pay by cash, upi, card or other')
    with tx() as c:
        o = c.execute('SELECT * FROM orders WHERE id=?', (order_id,)).fetchone()
        if not o or o['status'] != 'billed':
            raise ValueError('make the bill first')
        from . import staff
        sid, _, name = staff.who()
        # a paid order changed later (more photos) is paid again only for the extra: keep each part with its own
        # method, so 390 in cash then 90 by UPI is not all counted as UPI (18 Dec 2026)
        before = float(o['paid_amount'] or 0)
        split = json.loads(o['pay_split'] or '{}') if before > 0 else {}
        if before > 0 and not split and o['pay_method']:
            split = {o['pay_method']: before}
        due = round(float(o['total'] or 0) - sum(split.values()), 2)
        if due > 0 or not split:
            split[method] = round(split.get(method, 0) + max(due, 0) if split else float(o['total'] or 0), 2)
        c.execute("UPDATE orders SET status='paid', pay_method=?, paid_amount=total, pay_split=?, paid_at=?, paid_by=?, paid_by_id=?, version=COALESCE(version,1)+1 WHERE id=?",
                  (method, json.dumps(split), now_s(), name or None, sid, order_id))
    event('paid', f'paid {money(max(due, 0) if before > 0 else o["total"])} by {method}', order_id)
    bill_pdf(order_id)


def void(order_id, reason, refund_amount=0.0, refund_method=''):
    o = q1('SELECT * FROM orders WHERE id=?', (order_id,))
    if not o:
        raise ValueError('no such order')
    if o['status'] == 'void':
        return
    refund_amount = max(0.0, min(float(refund_amount or 0), float(o['paid_amount'] or 0)))
    with tx() as c:
        from . import staff
        c.execute("UPDATE orders SET status='void', void_at=?, void_reason=?, refund_amount=?, refund_method=?, void_by=?, version=COALESCE(version,1)+1 WHERE id=?",
                  (now_s(), (reason or '').strip()[:200] or 'no reason given', refund_amount, refund_method or '', staff.who()[2] or None, order_id))
        c.execute("UPDATE jobs SET status='cancelled', updated_at=? WHERE order_id=? AND status IN ('queued','running','waiting')", (now_s(), order_id))
    event('void', f'voided: {reason} (refund {money(refund_amount)})', order_id)
    if o['paid_at']:                     # their way: the photos waiting in Studio for an editor go (18 Dec 2026)
        try:
            from . import editors
            s = q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) or {}
            editors.drop_copies(o, s, [e['photo_id'] for e in q('SELECT photo_id FROM edits WHERE order_id=?', (order_id,))],
                                'the bill was voided', keep_edited=True)
        except Exception as e:
            log.warning('void: the copies for the editors stay: %s', e)


def upi_link(order):
    st = settings()['billing']
    if not st.get('upi_id') or not order.get('bill_no'):
        return None
    p = {'pa': st['upi_id'], 'pn': st.get('upi_name') or settings()['studio']['name'], 'am': f"{float(order['total']):.2f}",
         'cu': 'INR', 'tn': f"Bill {order['bill_no']}"}
    return 'upi://pay?' + urllib.parse.urlencode(p, quote_via=urllib.parse.quote)


def upi_png(order):
    link = upi_link(order)
    if not link:
        return None
    import qrcode
    img = qrcode.make(link, border=2, box_size=10)
    b = io.BytesIO()
    img.save(b, 'PNG')
    return b.getvalue()


# ---------------------------------------------------------------- the bill PDF

def _fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    fd = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts')
    names = {'SF': 'segoeui.ttf', 'SF-Light': 'segoeuil.ttf', 'SF-Semi': 'seguisb.ttf'}
    ok = {}
    for k, f in names.items():
        p = os.path.join(fd, f)
        if os.path.exists(p):
            try:
                pdfmetrics.registerFont(TTFont(k, p))
                ok[k] = k
            except Exception:
                pass
    reg = ok.get('SF', 'Helvetica')
    return reg, ok.get('SF-Light', reg), ok.get('SF-Semi', 'Helvetica-Bold' if reg == 'Helvetica' else reg)


def bill_path(order_id):
    return os.path.join(BILLS_DIR, f'bill-{order_id}.pdf')


def bill_pdf(order_id):
    """Makes the bill PDF; never raises (a bill open in a PDF viewer must not stop a payment)."""
    try:
        return _bill_pdf(order_id)
    except Exception as e:
        from .common import log
        log.warning('bill PDF for order %s not made: %s', order_id, e)
        return None


def _bill_pdf(order_id):
    """A5 bill: studio, bill number, customer, the package lines, total, payment, and small pictures of the picked
    photos so prints can be matched to the bill."""
    from reportlab.lib.pagesizes import A5
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    o = q1('SELECT * FROM orders WHERE id=?', (order_id,))
    s = q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) or {}
    st = settings()
    pkg = jl(o['package'], {})
    ids = jl(o['photo_ids'], [])
    reg, light, semi = _fonts()
    path = bill_path(order_id)
    tmp = path + '.part'
    W, H = A5
    c = canvas.Canvas(tmp, pagesize=A5)
    c.setTitle(f"Bill {o['bill_no'] or ''}")
    ink, mute, line = (0.09, 0.1, 0.09), (0.42, 0.45, 0.43), (0.85, 0.87, 0.85)
    x0, x1 = 14 * mm, W - 14 * mm
    y = H - 18 * mm
    c.setFillColorRGB(*ink)
    c.setFont(semi, 15)
    c.drawString(x0, y, st['studio']['name'])
    c.setFont(light, 8.5)
    c.setFillColorRGB(*mute)
    for ln in [st['studio'].get('address'), ' '.join(v for v in [st['studio'].get('phone'), st['studio'].get('email')] if v),
               ('GSTIN ' + st['studio']['gstin']) if st['studio'].get('gstin') else '']:
        if ln:
            y -= 11
            c.drawString(x0, y, ln)
    c.setFont(semi, 10)
    c.setFillColorRGB(*ink)
    c.drawRightString(x1, H - 18 * mm, f"Bill {o['bill_no'] or 'not made yet'}")
    c.setFont(light, 8.5)
    c.setFillColorRGB(*mute)
    c.drawRightString(x1, H - 18 * mm - 11, (o['billed_at'] or now_s())[:16])
    y -= 20
    c.setStrokeColorRGB(*line)
    c.line(x0, y, x1, y)
    y -= 16
    c.setFillColorRGB(*ink)
    c.setFont(reg, 10)
    c.drawString(x0, y, s.get('name') or 'Walk in customer')
    c.setFont(light, 8.5)
    c.setFillColorRGB(*mute)
    contact = ' '.join(v for v in [s.get('phone'), s.get('email')] if v)
    if contact:
        y -= 11
        c.drawString(x0, y, contact)
    y -= 22

    def row(label, amount, bold=False, muted=False):
        nonlocal y
        c.setFont(semi if bold else reg, 10 if bold else 9.5)
        c.setFillColorRGB(*(mute if muted else ink))
        c.drawString(x0, y, label)
        c.drawRightString(x1, y, amount)
        y -= 15

    desc = pkg.get('name', 'Package')
    if pkg.get('kind') == 'passport':
        desc += f" ({pkg.get('sheets', 1)} sheet{'s' if int(pkg.get('sheets', 1)) > 1 else ''})"
    elif pkg.get('kind') == 'print':
        desc += f" ({pkg.get('photos')} photos, {pkg.get('print_size')} prints{', digital copies' if pkg.get('digital') else ''})"
    else:
        desc += f" ({pkg.get('photos')} digital photos)"
    row(desc, money(pkg.get('price', 0)))
    if o['extra_count']:
        row(f"{o['extra_count']} extra photo{'s' if o['extra_count'] > 1 else ''}", money(o['extra_amount']))
    for it in jl(o.get('items'), []):
        row(f"{it['name']}{' x ' + str(it['qty']) if int(it.get('qty') or 1) > 1 else ''}", money(float(it['rate']) * int(it.get('qty') or 1)))
    if o['discount']:
        row('Discount', '-' + money(o['discount']))
    c.setStrokeColorRGB(*line)
    c.line(x0, y + 8, x1, y + 8)
    y -= 4
    row('Total', money(o['total']), bold=True)
    if o['tax']:
        rate = st['billing'].get('tax_rate')
        lab = st['billing'].get('tax_label') or 'Tax'
        row(f"{'Includes ' if st['billing'].get('tax_inclusive', True) else ''}{lab} {rate}%", money(o['tax']), muted=True)
    if o['status'] == 'void':
        row(f"VOID: {o['void_reason']}", f"refund {money(o['refund_amount'])}" if o['refund_amount'] else '', bold=True)
    elif o['paid_at']:
        row(f"Paid by {(o['pay_method'] or '').upper()}", o['paid_at'][:16], muted=True)
    else:
        row('Not paid yet', '', muted=True)
    y -= 10
    # photo thumbnails, numbered like the print files
    photos = {p['id']: p for p in q(f"SELECT id, thumb FROM photos WHERE id IN ({','.join('?' * len(ids))})", ids)} if ids else {}
    cell, gap = 22 * mm, 3 * mm
    cols = int((x1 - x0 + gap) // (cell + gap))
    c.setFont(light, 7.5)
    for i, pid in enumerate(ids[:cols * 4]):
        cx = x0 + (i % cols) * (cell + gap)
        cy = y - cell - (i // cols) * (cell + 12)
        p = photos.get(pid)
        if p and p.get('thumb') and os.path.exists(p['thumb']):
            try:
                ir = ImageReader(p['thumb'])
                iw, ih = ir.getSize()
                k = min(cell / iw, cell / ih)
                c.drawImage(ir, cx + (cell - iw * k) / 2, cy + (cell - ih * k) / 2, iw * k, ih * k)
            except Exception:
                pass
        c.setFillColorRGB(*mute)
        c.drawString(cx, cy - 9, f"{i + 1:02d}")
    c.setFont(light, 8)
    c.setFillColorRGB(*mute)
    c.drawString(x0, 12 * mm, 'Thank you. Your photos come on WhatsApp and email once they are ready.')
    c.showPage()
    c.save()
    os.replace(tmp, path)
    return path


# ---------------------------------------------------------------- end of day

def report(day):
    """Totals for one day (YYYY-MM-DD): takings by payment method, voids and refunds, reprints, prints."""
    paid = q("SELECT * FROM orders WHERE substr(paid_at,1,10)=?", (day,))
    by = {}
    gross = 0.0
    for o in paid:
        split = json.loads(o['pay_split'] or '{}') if o['pay_split'] else {}
        for m, a in (split or {(o['pay_method'] or 'other'): float(o['paid_amount'] or 0)}).items():
            if m == 'none':                  # payments switched off: the studio's own billing took it, not money here
                continue
            by[m] = by.get(m, 0) + float(a)
            gross += float(a)
    voids = q("SELECT * FROM orders WHERE substr(void_at,1,10)=?", (day,))
    refunds = sum(float(o['refund_amount'] or 0) for o in voids)
    for o in voids:
        if o['refund_amount']:
            m = o['refund_method'] or o['pay_method'] or 'other'
            by[m] = by.get(m, 0) - float(o['refund_amount'])
    reprints = q("SELECT * FROM reprints WHERE substr(created_at,1,10)=?", (day,))
    rp_amount = sum(float(r['amount'] or 0) for r in reprints)
    for r in reprints:
        if r['amount']:
            by[r['pay_method'] or 'cash'] = by.get(r['pay_method'] or 'cash', 0) + float(r['amount'])
    prints = q("SELECT size, SUM(copies) n FROM prints WHERE status='sent' AND substr(updated_at,1,10)=? GROUP BY size", (day,))
    discounts = sum(float(o['discount'] or 0) for o in paid)
    tax = sum(float(o['tax'] or 0) for o in paid if o['status'] != 'void')
    customers = q1("SELECT COUNT(*) n FROM sessions WHERE substr(created_at,1,10)=?", (day,))['n']
    by_staff = {}
    for o in paid:
        k = (o.get('paid_by') or 'not recorded').split(' on ')[0]
        if (o['pay_method'] or '') != 'none':
            by_staff[k] = by_staff.get(k, 0) + float(o['paid_amount'] or 0)
    for o in voids:
        if o['refund_amount']:
            k = (o.get('paid_by') or 'not recorded').split(' on ')[0]
            by_staff[k] = by_staff.get(k, 0) - float(o['refund_amount'])
    return {'day': day, 'orders': len(paid), 'customers': customers, 'gross': gross, 'discounts': discounts, 'tax': tax,
            'refunds': refunds, 'voids': len(voids), 'reprints': len(reprints), 'reprint_amount': rp_amount,
            'net': gross - refunds + rp_amount, 'by_method': by, 'by_staff': by_staff, 'prints': {p['size']: p['n'] for p in prints}}
