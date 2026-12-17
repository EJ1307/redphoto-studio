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


INVOICE_PKG = {'id': 'invoice', 'name': 'Invoice', 'kind': 'invoice', 'price': 0, 'photos': 0, 'extra_price': 0}


def is_invoice(o):
    """A custom invoice from the Customers page (a walk in sale, frames, albums): no photos, nothing to edit or print."""
    return (jl(o['package'], {}) or {}).get('kind') == 'invoice'


def clean_items(items, old_items=None):
    """The bill's extra lines, checked. Three kinds (18 Dec 2026, the owner: "a custom invoice generator or editor"):
    - an extra package the customer chose ({package: id}): always kept exactly as it was on the order, never changed here;
    - a line of the price list ({code}): its price from the list, or the price the cashier typed;
    - a line of the studio's own ({custom: true, name, rate, qty}): any words and any price."""
    old_items = old_items or []
    out = [dict(i) for i in old_items if i.get('package')]
    for it in items or []:
        if it.get('package'):
            continue                                 # the packages stay as the order has them
        qty = int(float(it.get('qty') or 1))
        if qty < 1 or qty > 9999:
            raise ValueError('a quantity is 1 or more')
        if it.get('custom'):
            name = re.sub(r'\s+', ' ', str(it.get('name') or '')).strip()[:120]
            if not name:
                raise ValueError('every line needs words saying what it is')
            try:
                rate = round(float(it.get('rate') or 0), 2)
            except (TypeError, ValueError):
                raise ValueError(f'type the price for {name}')
            if rate < 0:
                raise ValueError('a price cannot be below 0; use the discount')
            out.append({'custom': True, 'code': '', 'name': name, 'rate': rate, 'qty': qty, 'unit': ''})
            continue
        row = rate_item(str(it.get('code') or ''), it.get('name'))
        if not row:
            raise ValueError(f"{it.get('code')} is not on the price list")
        rate = row.get('rate')
        typed = it.get('rate')
        if typed not in (None, '') and float(typed) >= 0:    # the cashier's own price for this bill (0: given free)
            rate = float(typed)
        if rate is None or (row.get('unit') and typed in (None, '')):
            raise ValueError(f"type the price for {row['name']}")
        out.append({'code': row['code'], 'name': row['name'], 'rate': float(rate), 'qty': qty, 'unit': row.get('unit') or ''})
    return out


def reprice(order_id, package_id=None, discount=None, photo_ids=None, items=None, allow_paid=False):
    """Cashier changes before payment: another package, a discount, or fewer or more photos. allow_paid: the bill's
    lines and discount changed after payment (Edit the bill); what was paid is never touched, the difference shows as
    a balance due."""
    o = q1('SELECT * FROM orders WHERE id=?', (order_id,))
    if not o or (o['status'] not in ('picked', 'billed') and not (allow_paid and o['status'] != 'void')):
        raise ValueError('this order can no longer be changed')
    if allow_paid and o['status'] not in ('picked', 'billed'):
        package_id = photo_ids = None                # after payment only the bill's lines change
    pkg = package_by_id(package_id) if package_id else jl(o['package'], {})
    if not pkg:
        raise ValueError('unknown package')
    ids = jl(o['photo_ids'], [])
    if photo_ids is not None:
        own = {r['id'] for r in q('SELECT id FROM photos WHERE session_id=? AND hidden=0', (o['session_id'],))}
        ids = [int(i) for i in photo_ids if int(i) in own]
        if not ids:
            raise ValueError('choose at least one photo of this customer')
    if items is not None:                         # the price list's extras: lamination, frames, extra copies, own lines ...
        items = clean_items(items, jl(o.get('items'), []))
    else:
        items = jl(o.get('items'), [])
    p = price(len(ids), pkg, o['discount'] if discount is None else discount, items=items)
    with tx() as c:
        c.execute('UPDATE orders SET package=?, photo_ids=?, subtotal=?, extra_count=?, extra_amount=?, discount=?, tax=?, total=?, items=?, version=COALESCE(version,1)+1 WHERE id=?',
                  (_dumps(pkg), _dumps(ids), p['subtotal'], p['extra_count'], p['extra_amount'], p['discount'], p['tax'], p['total'], _dumps(items), order_id))
    if o['bill_no']:
        bill_pdf(order_id)


def edit_bill(order_id, items, discount=0.0, discount_pct=None, note=None):
    """Edit the bill (Customers page): its lines, a discount as an amount or a percent, and a note printed on it.
    A paid bill keeps what was paid (paid_amount, pay_split); a higher total shows as a balance due."""
    o = q1('SELECT * FROM orders WHERE id=?', (order_id,))
    if not o or o['status'] == 'void':
        raise ValueError('a cancelled bill cannot be changed')
    clean = clean_items(items, jl(o.get('items'), []))
    if discount_pct not in (None, ''):
        pct = float(discount_pct)
        if pct < 0 or pct > 100:
            raise ValueError('a discount is 0 to 100 percent')
        pkg = jl(o['package'], {})
        sub = price(len(jl(o['photo_ids'], [])), pkg, 0, items=clean)['subtotal']
        discount = round(sub * pct / 100.0, 2)
    discount = float(discount or 0)
    if discount < 0:
        raise ValueError('a discount cannot be below 0')
    before = float(o['total'] or 0)
    if note is not None:
        x_note = re.sub(r'[ \t]+', ' ', str(note)).strip()[:400]
        with tx() as c:
            c.execute('UPDATE orders SET bill_note=? WHERE id=?', (x_note or None, order_id))
    reprice(order_id, discount=discount, items=clean, allow_paid=True)
    o2 = q1('SELECT * FROM orders WHERE id=?', (order_id,))
    if abs(float(o2['total'] or 0) - before) > 0.004:
        due = round(float(o2['total'] or 0) - float(o2['paid_amount'] or 0), 2) if o2['paid_at'] else 0
        event('bill', f"bill changed: total {money(o2['total'])} (was {money(before)})" + (f", {money(due)} more to pay" if due > 0 else ''), order_id)
    else:
        event('bill', 'bill lines changed', order_id)
    return o2


def balance(o):
    """What is still to pay on a bill (below 0: paid more than the total)."""
    if not o['paid_at']:
        return round(float(o['total'] or 0), 2)
    return round(float(o['total'] or 0) - float(o['paid_amount'] or 0), 2)


def _log_pay(o, method, amount):
    """Each part of a payment with the moment it was taken, so Total counts money on the day it came in (a balance
    taken today on yesterday's bill is today's money; yesterday's Total never changes afterwards)."""
    log_ = json.loads(o['pay_log'] or '[]') if o.get('pay_log') else []
    if not log_ and float(o['paid_amount'] or 0) > 0 and o['paid_at']:     # older bills: what was paid before
        split = json.loads(o['pay_split'] or '{}') or {(o['pay_method'] or 'other'): float(o['paid_amount'] or 0)}
        log_ = [[o['paid_at'], m, round(float(a), 2)] for m, a in split.items()]
    if amount:
        log_.append([now_s(), method, round(float(amount), 2)])
    return json.dumps(log_)


def pay_balance(order_id, method):
    """The rest of a paid bill whose total went up (Edit the bill). The order stays where it is in the studio; the
    new money is kept with its own method beside what was paid before."""
    method = (method or 'cash').lower()
    if method not in ('cash', 'upi', 'card', 'other'):
        raise ValueError('pay by cash, upi, card or other')
    o = q1('SELECT * FROM orders WHERE id=?', (order_id,))
    if o and o['status'] == 'billed':      # changed after paying and back to "billed": paying the rest finishes it
        due = round(float(o['total'] or 0) - float(o['paid_amount'] or 0), 2)
        pay(order_id, method)
        return max(due, 0)
    with tx() as c:
        o = c.execute('SELECT * FROM orders WHERE id=?', (order_id,)).fetchone()
        if not o or not o['paid_at'] or o['status'] == 'void':
            raise ValueError('this bill has no payment to add to')
        due = round(float(o['total'] or 0) - float(o['paid_amount'] or 0), 2)
        if due <= 0:
            raise ValueError('nothing more to pay on this bill')
        split = json.loads(o['pay_split'] or '{}') or ({o['pay_method']: float(o['paid_amount'] or 0)} if o['pay_method'] else {})
        split[method] = round(split.get(method, 0) + due, 2)
        c.execute('UPDATE orders SET paid_amount=?, pay_split=?, pay_method=?, pay_log=?, version=COALESCE(version,1)+1 WHERE id=?',
                  (round(float(o['paid_amount'] or 0) + due, 2), json.dumps(split), method, _log_pay(dict(o), method, due), order_id))
    event('paid', f'paid the balance {money(due)} by {method}', order_id)
    bill_pdf(order_id)
    return due


def give_back(order_id, method):
    """A paid bill whose total went down (fewer photos, Edit the bill): the money over the total was handed back.
    Recorded on today's money, the bill then says paid in full."""
    method = (method or 'cash').lower()
    if method not in ('cash', 'upi', 'card', 'other'):
        raise ValueError('give back by cash, upi, card or other')
    with tx() as c:
        o = c.execute('SELECT * FROM orders WHERE id=?', (order_id,)).fetchone()
        if not o or not o['paid_at'] or o['status'] == 'void':
            raise ValueError('this bill has no payment')
        over = round(float(o['paid_amount'] or 0) - float(o['total'] or 0), 2)
        if over <= 0:
            raise ValueError('nothing to give back on this bill')
        split = json.loads(o['pay_split'] or '{}') or ({o['pay_method']: float(o['paid_amount'] or 0)} if o['pay_method'] else {})
        split[method] = round(split.get(method, 0) - over, 2)
        if abs(split[method]) < 0.005:
            split.pop(method)
        c.execute('UPDATE orders SET paid_amount=total, pay_split=?, pay_log=?, version=COALESCE(version,1)+1 WHERE id=?',
                  (json.dumps(split), _log_pay(dict(o), method, -over), order_id))
    event('paid', f'gave back {money(over)} by {method}', order_id)
    bill_pdf(order_id)
    return over


def new_invoice(name, phone='', email='', items=None, discount=0.0, discount_pct=None, note='', method=None):
    """New invoice (Customers page): a bill not tied to photos (a walk in sale, frames, albums). It is a customer and
    an order like any other, so it shows in Customers and in Total; it never reaches a station or an editor."""
    from . import staff, guard
    # checked before anything is written, so a mistake never leaves a half made invoice behind
    if method and str(method).lower() not in ('cash', 'upi', 'card', 'other'):
        raise ValueError('pay by cash, upi, card or other')
    if guard.other():
        raise ValueError(f"this is not the main studio app: open {guard.other()['address'] or 'the app on ' + guard.other()['pc']}")
    try:
        int(settings()['billing'].get('start') or 0)
    except (TypeError, ValueError):
        raise ValueError('Settings, Billing: the first bill number must be a number')
    clean = clean_items(items or [], [])
    if not clean:
        raise ValueError('add at least one line')
    name = re.sub(r'\s+', ' ', str(name or '')).strip()[:80] or 'Walk in'
    phone = str(phone or '').strip()[:30]
    email = str(email or '').strip()[:120]
    if email and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
        raise ValueError('that email does not look right')
    pkg = dict(INVOICE_PKG)
    if discount_pct not in (None, ''):
        pct = float(discount_pct)
        if pct < 0 or pct > 100:
            raise ValueError('a discount is 0 to 100 percent')
        discount = round(price(0, pkg, 0, items=clean)['subtotal'] * pct / 100.0, 2)
    p = price(0, pkg, float(discount or 0), items=clean)
    note = re.sub(r'[ \t]+', ' ', str(note or '')).strip()[:400] or None
    t = now_s()
    with tx() as c:
        token = next_counter(c, f'token:{t[:10]}')
        sid = c.execute("INSERT INTO sessions(station, name, phone, email, token, status, created_at, closed_at, made_by) VALUES(NULL,?,?,?,?,'closed',?,?,?)",
                        (name, phone, email, token, t, t, staff.who()[2] or None)).lastrowid
        oid = c.execute('INSERT INTO orders(session_id, station, package, photo_ids, status, subtotal, extra_count, extra_amount, discount, tax, total, '
                        "created_at, items, bill_note) VALUES(?,NULL,?,'[]','picked',?,0,0,?,?,?,?,?,?)",
                        (sid, _dumps(pkg), p['subtotal'], p['discount'], p['tax'], p['total'], t, _dumps(clean), note)).lastrowid
    event('customer', 'new invoice', oid, sid)    # the name stays on the bill, never in the activity lines
    bill = make_bill(oid)
    if method:
        pay(oid, method)
    return {'order_id': oid, 'session_id': sid, 'bill_no': bill}


def _dumps(v):
    import json
    return json.dumps(v, ensure_ascii=False)


BILL_FORMATS = {                 # name: (pattern, example)
    'year-month': ('{prefix}{YY}{MM}-{n:04d}', 'RP2611-0007'),
    'month-year': ('{prefix}{MM}{YY}{n}', 'MG1126117'),   # the studio's bill book style: month, year, running number
    'running': ('{n}', '16349'),   # Paramount's bill book: one running number that never restarts (18 Dec 2026, their print names 16348  6x9  1)
}


def bill_number(b, t, n):
    """A bill number from Settings, Billing: the prefix, the month and year in the chosen order, the running number
    (from 1 again each month)."""
    pat = BILL_FORMATS.get(b.get('format') or 'year-month', BILL_FORMATS['year-month'])[0]
    return pat.format(prefix=(b.get('prefix') or 'RP').strip(), YY=t.strftime('%y'), MM=t.strftime('%m'), n=n)


def make_bill(order_id, typed=None):
    from . import guard
    if guard.other():          # a second copy of the app on the same Studio folder never hands out bill numbers
        raise ValueError(f"this is not the main studio app: open {guard.other()['address'] or 'the app on ' + guard.other()['pc']}")
    st = settings()
    with tx() as c:
        o = c.execute('SELECT * FROM orders WHERE id=?', (order_id,)).fetchone()
        if not o:
            raise ValueError('no such order')
        if o['status'] not in ('picked', 'billed'):
            raise ValueError(f'order is {o["status"]}')
        bill = o['bill_no']
        typed = re.sub(r'\s+', '', str(typed or '')).upper().replace('/', '-').replace('\\', '-')[:24]
        if typed and not bill:                           # the number from the studio's bill book ("/" becomes "-":
            if not re.fullmatch(r'[A-Z0-9][A-Z0-9_-]*', typed):   # the number names folders and files)
                raise ValueError('a bill number has letters, digits and - only')
            if c.execute('SELECT id FROM orders WHERE bill_no=? AND id<>?', (typed, order_id)).fetchone():
                raise ValueError(f'bill {typed} is already used')
            bill = typed
        if not bill:
            t = now()
            running = (st['billing'].get('format') == 'running')
            key = 'bill:running' if running else f"bill:{t.strftime('%y%m')}"

            def nxt():
                n = next_counter(c, key)
                try:
                    start = int(st['billing'].get('start') or 0) if running else 0
                except (TypeError, ValueError):
                    raise ValueError('Settings, Billing: the first bill number must be a number')
                if n < start:                        # continue from the studio's bill book (Settings, Billing)
                    c.execute('UPDATE counters SET value=? WHERE name=?', (start, key))
                    n = start
                return n
            n = nxt()
            while True:
                bill = bill_number(st['billing'], t, n)
                if not c.execute('SELECT id FROM orders WHERE bill_no=?', (bill,)).fetchone():
                    break
                n = nxt()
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
        took = round(max(due, 0) if split else float(o['total'] or 0), 2)
        if due > 0 or not split:
            split[method] = round(split.get(method, 0) + took, 2)
        plog = _log_pay(dict(o), method, took if method != 'none' else 0)
        # paid_at stays the first payment's moment: the extra is dated in pay_log, so the bill does not jump days
        c.execute("UPDATE orders SET status='paid', pay_method=?, paid_amount=total, pay_split=?, pay_log=?, paid_at=COALESCE(paid_at, ?), paid_by=?, paid_by_id=?, version=COALESCE(version,1)+1 WHERE id=?",
                  (method, json.dumps(split), plog, now_s(), name or None, sid, order_id))
        if is_invoice(o):                 # a custom invoice has nothing to edit or print: paid is done
            c.execute("UPDATE orders SET status='given', given_at=COALESCE(given_at, ?), given_by=COALESCE(given_by, ?) WHERE id=?",
                      (now_s(), name or None, order_id))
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

_FONTS = {}


def _fonts():
    """Segoe UI (light, semilight, regular, semibold) and Nirmala UI for Malayalam and other Indian scripts. Returns
    (regular, light, semibold) like before; the rest sit in _FONTS."""
    if _FONTS:
        return _FONTS['reg'], _FONTS['light'], _FONTS['semi']
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    fd = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts')
    ok = {}
    for k, f, i in (('SF', 'segoeui.ttf', 0), ('SF-Light', 'segoeuil.ttf', 0), ('SF-SemiLight', 'segoeuisl.ttf', 0), ('SF-Semi', 'seguisb.ttf', 0),
                    ('NUI', 'Nirmala.ttc', 0), ('NUI-Light', 'Nirmala.ttc', 2), ('NUI-Semi', 'Nirmala.ttc', 1)):
        p = os.path.join(fd, f)
        if os.path.exists(p):
            try:
                pdfmetrics.registerFont(TTFont(k, p, subfontIndex=i))
                ok[k] = k
            except Exception:
                pass
    reg = ok.get('SF', 'Helvetica')
    _FONTS.update(reg=reg, light=ok.get('SF-Light', reg), book=ok.get('SF-SemiLight', reg),
                  semi=ok.get('SF-Semi', 'Helvetica-Bold' if reg == 'Helvetica' else reg),
                  ind=ok.get('NUI'), ind_light=ok.get('NUI-Light') or ok.get('NUI'), ind_semi=ok.get('NUI-Semi') or ok.get('NUI'))
    return _FONTS['reg'], _FONTS['light'], _FONTS['semi']


def _face(font, s):
    """The font to draw s in: Nirmala UI when Segoe UI has no letter for part of it (a Malayalam name)."""
    from reportlab.pdfbase import pdfmetrics
    try:
        f = pdfmetrics.getFont(font)
        have = f.face.charToGlyph
    except Exception:
        return font
    if all(ord(ch) in have or ch in '\n\r\t' for ch in s):
        return font
    alt = {_FONTS.get('light'): 'ind_light', _FONTS.get('semi'): 'ind_semi'}.get(font, 'ind')
    return _FONTS.get(alt) or font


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


METHOD_WORDS = {'cash': 'Cash', 'upi': 'UPI', 'card': 'Card', 'other': 'Other', 'none': 'At the studio'}
_WEB_IMG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'web', 'img')


def _when(t):
    import datetime as _dt
    try:
        d = _dt.datetime.strptime((t or now_s())[:16], '%Y-%m-%d %H:%M')
    except ValueError:
        return t or ''
    return f"{d.day} {d.strftime('%b %Y')}, {d.strftime('%I:%M').lstrip('0')} {d.strftime('%p').lower()}"


def _pkg_words(pkg):
    k = pkg.get('kind')
    if k == 'passport':
        n = int(pkg.get('sheets', 1) or 1)
        return f"Passport photos, {n} sheet{'s' if n > 1 else ''}" + (', digital copy' if pkg.get('digital') else '')
    if k == 'print':
        n = int(pkg.get('photos') or 0)
        return f"{n} photo{'s' if n != 1 else ''}, {pkg.get('print_size')} prints" + (', digital copies' if pkg.get('digital') else '')
    if k == 'digital':
        n = int(pkg.get('photos') or 0)
        return f"{n} edited photo{'s' if n != 1 else ''}, digital"
    return ''


def bill_lines(o):
    """The bill's lines as (description, detail, qty, rate, amount), the same on the PDF and the Customers page."""
    pkg = jl(o['package'], {}) or {}
    out = []
    if pkg.get('kind') != 'invoice':
        out.append((pkg.get('name') or 'Package', _pkg_words(pkg), 1, float(pkg.get('price') or 0), float(pkg.get('price') or 0)))
    if o['extra_count']:
        n = int(o['extra_count'])
        out.append(('Extra photos', 'beyond the package', n, float(o['extra_amount'] or 0) / n, float(o['extra_amount'] or 0)))
    for it in jl(o.get('items'), []):
        q_ = int(float(it.get('qty') or 1))
        detail = 'Package' if it.get('package') else ('' if it.get('custom') else ' '.join(v for v in [it.get('code'), it.get('unit')] if v))
        out.append((it.get('name') or '', detail, q_, float(it.get('rate') or 0), float(it.get('rate') or 0) * q_))
    return out


def _bill_pdf(order_id):
    """A4 invoice (18 Dec 2026, the owner: "make a better premium invoice"): the logo and the studio, INVOICE (TAX
    INVOICE with a GSTIN) with the number and date, who it is billed to, a calm table of the lines, the totals with the
    Total in a band, what was paid and by which method, the balance, small pictures of the chosen photos with their
    numbers, and a thin Paramount red rule with the thank you. Flows onto a second page when long."""
    o = q1('SELECT * FROM orders WHERE id=?', (order_id,))
    path = bill_path(order_id)
    tmp = path + '.part'
    pages = _draw_bill(io.BytesIO(), o, None)
    _draw_bill(tmp, o, pages)
    os.replace(tmp, path)
    return path


def _draw_bill(out, o, pages_total):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader, simpleSplit
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfgen import canvas

    s = q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) or {}
    st = settings()
    studio, bl = st['studio'], st['billing']
    ids = jl(o['photo_ids'], [])
    _fonts()
    F = _FONTS
    W, H = A4
    M = 46                                     # side margins
    x0, x1 = M, W - M
    TOP, BOTTOM = H - 40, 70                   # the footer sits under BOTTOM
    INK, G2, G3, LINE = (0x1d / 255, 0x15 / 255, 0x17 / 255), (0x5d / 255, 0x52 / 255, 0x54 / 255), (0x8e / 255, 0x83 / 255, 0x85 / 255), (0xec / 255, 0xe3 / 255, 0xe2 / 255)
    RED, SOFT = (0xd7 / 255, 0x1a / 255, 0x2a / 255), (0xfb / 255, 0xf8 / 255, 0xf7 / 255)
    c = canvas.Canvas(out, pagesize=A4)
    title = 'TAX INVOICE' if (studio.get('gstin') or '').strip() else 'INVOICE'
    c.setTitle(f"{title.title()} {o['bill_no'] or ''}".strip())
    c.setAuthor(studio.get('name') or '')
    page = [1]

    def text(x, y, s_, font, size, col=INK, align='l', space=0):
        s_ = str(s_ or '')
        f = _face(font, s_)
        c.setFillColorRGB(*col)
        if space:                          # letter spaced labels; the spacing must not stay on for what follows
            c.saveState()
            t = c.beginText()
            t.setFont(f, size)
            t.setCharSpace(space)
            w = pdfmetrics.stringWidth(s_, f, size) + space * max(0, len(s_) - 1)
            t.setTextOrigin(x - (w if align == 'r' else w / 2 if align == 'c' else 0), y)
            t.textOut(s_)
            c.drawText(t)
            c.restoreState()
            return
        c.setFont(f, size)
        (c.drawRightString if align == 'r' else c.drawCentredString if align == 'c' else c.drawString)(x, y, s_)

    def width(s_, font, size):
        return pdfmetrics.stringWidth(str(s_), _face(font, str(s_)), size)

    def fit(s_, font, size, w):
        s_ = str(s_ or '')
        if width(s_, font, size) <= w:
            return s_
        while s_ and width(s_ + '...', font, size) > w:
            s_ = s_[:-1]
        return s_.rstrip() + '...'

    def wrap(s_, font, size, w):
        out_ = []
        for para in str(s_ or '').split('\n'):
            out_ += simpleSplit(para, _face(font, para), size, w) or ['']
        return out_

    def hair(y, a=x0, b=x1, col=LINE, wdt=0.6):
        c.setStrokeColorRGB(*col)
        c.setLineWidth(wdt)
        c.line(a, y, b, y)

    def footer():
        hair(58, col=RED, wdt=0.9)
        text(x0, 42, f"Thank you for choosing {studio.get('name') or 'Paramount Photographers'}", F['book'], 9.5, INK)
        if pages_total and pages_total > 1:
            text(x1, 42, f'Page {page[0]} of {pages_total}', F['light'], 8.5, G3, 'r')
        terms = (bl.get('note') or '').strip()
        if terms:
            for i, ln in enumerate(wrap(terms, F['light'], 7.8, x1 - x0)[:2]):
                text(x0, 29 - i * 10, ln, F['light'], 7.8, G3)

    def new_page():
        footer()
        c.showPage()
        page[0] += 1
        y = TOP - 8
        _logo(y - 14, 120)
        text(x1, y - 8, f"{title.title()} {o['bill_no'] or ''}, continued", F['light'], 9.5, G2, 'r')
        y -= 30
        hair(y)
        return y - 22

    def _logo(ybottom, w):
        lp = os.path.join(_WEB_IMG, 'paramount-logo-ink.png')
        if os.path.exists(lp):
            ir = ImageReader(lp)
            iw, ih = ir.getSize()
            c.drawImage(ir, x0, ybottom, w, w * ih / iw, mask='auto')
            return w * ih / iw
        text(x0, ybottom + 4, studio.get('name') or '', F['semi'], 15)
        return 18

    # ------------------------------------------------ the head
    y = TOP
    lh = _logo(y - 24, 180)
    text(x1, y - 14, title, F['light'], 20, INK, 'r', space=2.2)
    text(x1, y - 33, o['bill_no'] or 'Not billed yet', F['reg'], 10.5, INK, 'r')
    text(x1, y - 47, _when(o['billed_at'] or o['created_at']), F['light'], 9, G2, 'r')
    yy = y - 24 - 16
    for ln in [studio.get('address'), '   '.join(v for v in [studio.get('phone'), studio.get('email')] if v),
               ('GSTIN ' + studio['gstin']) if studio.get('gstin') else '']:
        for part in (wrap(ln, F['light'], 9, 300) if ln else []):
            text(x0, yy, part, F['light'], 9, G2)
            yy -= 12.5
    y = min(yy, y - 58) - 14
    hair(y)

    # ------------------------------------------------ billed to, and the amount
    y -= 22
    text(x0, y, 'BILLED TO', F['reg'], 7.5, G3, space=1.1)
    text(x1, y, 'AMOUNT', F['reg'], 7.5, G3, 'r', space=1.1)
    y -= 20
    text(x0, y, fit(s.get('name') or 'Walk in customer', F['reg'], 14, 300), F['reg'], 14, INK)
    text(x1, y - 4, money(o['total']), F['light'], 22, INK, 'r')
    due = balance(o)
    if o['status'] == 'void':
        state, scol = 'Cancelled', RED
    elif o['paid_at'] and due > 0.004:
        state, scol = f'Balance due {money(due)}', RED
    elif o['paid_at']:
        state, scol = 'Paid', G2
    else:
        state, scol = 'Not paid yet', RED
    yc = y
    for ln in [s.get('phone'), s.get('email')]:
        if ln:
            yc -= 15
            text(x0, yc, ln, F['light'], 9.5, G2)
    text(x1, y - 22, state, F['reg'], 9, scol, 'r')
    y = min(yc, y - 22) - 24

    # ------------------------------------------------ the lines
    cq, cr = x1 - 160, x1 - 82             # right edges of Qty and Rate
    cd = x0 + 24                            # description starts
    dw = cq - 46 - cd                       # description width

    def head(y):
        text(x0, y, '#', F['reg'], 7.5, G3, space=1)
        text(cd, y, 'DESCRIPTION', F['reg'], 7.5, G3, space=1.1)
        text(cq, y, 'QTY', F['reg'], 7.5, G3, 'r', space=1.1)
        text(cr, y, 'RATE', F['reg'], 7.5, G3, 'r', space=1.1)
        text(x1, y, 'AMOUNT', F['reg'], 7.5, G3, 'r', space=1.1)
        hair(y - 9, col=INK, wdt=0.5)
        return y - 9

    y = head(y)
    lines = bill_lines(o)
    for i, (desc, detail, qty, rate, amount) in enumerate(lines):
        dl = wrap(desc, F['reg'], 10, dw)[:3]
        rows_h = 9 + 13 * len(dl) + (10 if detail else 0) + 4
        if y - rows_h < BOTTOM + 10:
            y = head(new_page())
        yt = y - 17
        text(x0, yt, f'{i + 1:02d}', F['light'], 9, G3)
        for j, ln in enumerate(dl):
            text(cd, yt - j * 13, ln, F['reg'], 10, INK)
        if detail:
            text(cd, yt - 13 * len(dl) + 1, fit(detail, F['light'], 8.5, dw), F['light'], 8.5, G3)
        text(cq, yt, f'{qty:g}' if isinstance(qty, float) else str(qty), F['light'], 10, INK, 'r')
        text(cr, yt, money(rate), F['light'], 10, INK, 'r')
        text(x1, yt, money(amount), F['reg'], 10, INK, 'r')
        y -= rows_h
        hair(y)
    if o['discount']:
        if y - 30 < BOTTOM + 10:
            y = head(new_page())
        text(cd, y - 17, 'Discount', F['reg'], 10, INK)
        text(x1, y - 17, '-' + money(o['discount']), F['reg'], 10, INK, 'r')
        y -= 26
        hair(y)

    # ------------------------------------------------ totals, payment, note
    tx0 = x1 - 214                          # the totals block
    rows = [('Subtotal', money(o['subtotal']))]
    if o['discount']:
        rows.append(('Discount', '-' + money(o['discount'])))
    if o['tax']:
        lab = bl.get('tax_label') or 'Tax'
        rate = float(bl.get('tax_rate') or 0)
        rows.append((f"{lab} {rate:g}%{' incl.' if bl.get('tax_inclusive', True) else ''}", money(o['tax'])))
    paid_rows = []
    if o['status'] == 'void':
        paid_rows.append(('Cancelled', (o['void_reason'] or '')[:60], RED))
        if o['refund_amount']:
            paid_rows.append(('Refunded', money(o['refund_amount']), G2))
    elif o['paid_at']:
        try:
            split = json.loads(o['pay_split'] or '{}') or {}
        except ValueError:
            split = {}
        if not split and o['pay_method']:
            split = {o['pay_method']: float(o['paid_amount'] or 0)}
        if list(split) == ['none']:
            paid_rows.append(('Paid', 'at the studio', G2))
        else:
            paid_rows.append(('Paid', '  ·  '.join(f'{METHOD_WORDS.get(m, m.title())} {money(a)}' for m, a in split.items()), G2))
        if due > 0.004:
            paid_rows.append(('Balance due', money(due), RED))
        elif due < -0.004:
            paid_rows.append(('To give back', money(-due), G2))
    else:
        paid_rows.append(('Balance due', money(o['total']), RED))
    note = (o.get('bill_note') or '').strip()
    note_lines = wrap(note, F['light'], 9, tx0 - 30 - x0)[:8] if note else []
    need_h = 16 + 18 * len(rows) + 36 + 18 * len(paid_rows) + 8
    if y - max(need_h, 30 + 13 * len(note_lines)) < BOTTOM:
        y = new_page() + 10
    yt = y - 19
    for k, v in rows:
        text(tx0, yt, k, F['light'], 9.5, G2)
        text(x1, yt, v, F['reg'], 9.5, INK, 'r')
        yt -= 17
    band = 30
    c.setFillColorRGB(*INK)
    c.rect(tx0 - 10, yt - band + 12, x1 - tx0 + 10, band, stroke=0, fill=1)
    text(tx0, yt - 7, 'Total', F['book'], 11, (1, 1, 1))
    text(x1 - 10, yt - 8, money(o['total']), F['semi'], 13, (1, 1, 1), 'r')
    yt -= band + 6
    for k, v, col in paid_rows:
        text(tx0, yt, k, F['light'] if col == G2 else F['reg'], 9.5, col)
        text(x1, yt, fit(v, F['reg'], 9.5, 150), F['reg'], 9.5, col, 'r')
        yt -= 18
    if note_lines:                          # the bill's own note, beside the totals
        yn = y - 19
        text(x0, yn, 'NOTE', F['reg'], 7.5, G3, space=1.1)
        for j, ln in enumerate(note_lines):
            text(x0, yn - 16 - j * 13, ln, F['light'], 9.5, INK)
        yt = min(yt, yn - 16 - 13 * len(note_lines))
    if o['paid_at'] and o['status'] != 'void':
        text(x0, (y - 19 - (16 + 13 * len(note_lines) + 10 if note_lines else 0)), f"Paid on {_when(o['paid_at'])}", F['light'], 8.5, G3)
    y = yt - 10

    # ------------------------------------------------ the photos
    if ids:
        nos = {e['photo_id']: e['photo_no'] for e in q(f"SELECT photo_id, photo_no FROM edits WHERE order_id=?", (o['id'],)) if e['photo_no']}
        photos = {p['id']: p for p in q(f"SELECT id, name, thumb FROM photos WHERE id IN ({','.join('?' * len(ids))})", ids)}
        cols = 9
        gap = 7
        cw = (x1 - x0 - gap * (cols - 1)) / cols
        ch = cw * 1.25
        rh = ch + 19
        if y - (26 + ch + 14) < BOTTOM:
            y = new_page()
        y -= 10
        text(x0, y, f'PHOTOS IN THIS ORDER ({len(ids)})', F['reg'], 7.5, G3, space=1.1)
        y -= 10
        for i, pid in enumerate(ids):
            col = i % cols
            if col == 0 and i:
                y -= rh
            if col == 0 and y - ch - 14 < BOTTOM:
                y = new_page()
                text(x0, y, 'PHOTOS IN THIS ORDER, continued', F['reg'], 7.5, G3, space=1.1)
                y -= 12
            cx = x0 + col * (cw + gap)
            cy = y - ch
            c.setFillColorRGB(*SOFT)
            c.setStrokeColorRGB(*LINE)
            c.setLineWidth(0.5)
            c.rect(cx, cy, cw, ch, stroke=1, fill=1)
            p = photos.get(pid) or {}
            if p.get('thumb') and os.path.exists(p['thumb']):
                try:
                    ir = ImageReader(p['thumb'])
                    iw, ih = ir.getSize()
                    k = min((cw - 2) / iw, (ch - 2) / ih)
                    c.drawImage(ir, cx + (cw - iw * k) / 2, cy + (ch - ih * k) / 2, iw * k, ih * k)
                except Exception:
                    pass
            label = nos.get(pid) or os.path.splitext(p.get('name') or '')[0] or f'{i + 1:02d}'
            text(cx + cw / 2, cy - 10, fit(label, F['reg'], 7, cw + gap - 2), F['reg'], 7, G2, 'c')
        y -= rh
    footer()
    c.showPage()
    c.save()
    return page[0]


# ---------------------------------------------------------------- end of day

def report(day):
    """Totals for one day (YYYY-MM-DD): takings by payment method, voids and refunds, reprints, prints."""
    paid = q("SELECT * FROM orders WHERE substr(paid_at,1,10)=?", (day,))
    by = {}
    gross = 0.0
    took_by = {}                             # order id: money taken on this day (for the by-staff list)
    # every part of a payment counts on the day it was taken (pay_log); bills from before pay_log by their paid day
    for o in q("SELECT * FROM orders WHERE substr(paid_at,1,10)=? OR pay_log LIKE ?", (day, f'%"{day}%')):
        if o['pay_log']:
            parts = [(m, a) for at, m, a in json.loads(o['pay_log']) if str(at)[:10] == day]
        elif (o['paid_at'] or '')[:10] == day:
            split = json.loads(o['pay_split'] or '{}') if o['pay_split'] else {}
            parts = list((split or {(o['pay_method'] or 'other'): float(o['paid_amount'] or 0)}).items())
        else:
            parts = []
        for m, a in parts:
            if m == 'none':                  # payments switched off: the studio's own billing took it, not money here
                continue
            by[m] = by.get(m, 0) + float(a)
            gross += float(a)
            took_by[o['id']] = took_by.get(o['id'], 0) + float(a)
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
    for o in q("SELECT * FROM orders WHERE id IN (%s)" % ','.join(str(int(i)) for i in took_by) if took_by else "SELECT * FROM orders WHERE 0"):
        k = (o.get('paid_by') or 'not recorded').split(' on ')[0]
        by_staff[k] = by_staff.get(k, 0) + took_by[o['id']]
    for o in voids:
        if o['refund_amount']:
            k = (o.get('paid_by') or 'not recorded').split(' on ')[0]
            by_staff[k] = by_staff.get(k, 0) - float(o['refund_amount'])
    return {'day': day, 'orders': len(paid), 'customers': customers, 'gross': gross, 'discounts': discounts, 'tax': tax,
            'refunds': refunds, 'voids': len(voids), 'reprints': len(reprints), 'reprint_amount': rp_amount,
            'net': gross - refunds + rp_amount, 'by_method': by, 'by_staff': by_staff, 'prints': {p['size']: p['n'] for p in prints}}
