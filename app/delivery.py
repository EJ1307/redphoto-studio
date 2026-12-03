"""Sending the finished photos to the customer: email (SMTP) and WhatsApp.

WhatsApp modes (Settings > WhatsApp):
- assisted (default): the pickup and agent screens get a "Send on WhatsApp" button. It opens WhatsApp with the
  customer's number and a ready message, and opens the order's photo folder so staff drag the photos in.
- cloud: the official WhatsApp Cloud API sends an approved template with each photo as its picture. Needs the
  studio's own WhatsApp Business account, a verified number, an access token and an approved template with an IMAGE
  header and three body values (name, studio, bill number). With "dry_run" on, nothing leaves the PC: the requests
  are written to the outbox folder.
- off.
"""
import json
import mimetypes
import os
import re
import smtplib
import ssl
import urllib.parse
from email.message import EmailMessage
from email.utils import formataddr

from PIL import Image

from .common import OUTBOX, get_secret, log, now, settings


class DeliveryError(RuntimeError):
    pass


def normalise_phone(phone, cc=None):
    cc = str(cc or settings()['whatsapp'].get('country_code') or '91')
    d = re.sub(r'\D', '', phone or '')
    if not d:
        return ''
    if d.startswith('00'):
        d = d[2:]
    elif len(d) == 11 and d.startswith('0'):
        d = cc + d[1:]
    elif len(d) == 10:
        d = cc + d
    return d


def message_text(order, session):
    st = settings()
    return (f"Hi {session.get('name') or 'there'}, your photos from {st['studio']['name']} are ready. "
            f"Bill {order['bill_no']}. Thank you for coming in!")


def wa_link(order, session):
    num = normalise_phone(session.get('phone'))
    if not num:
        return None
    return f"https://wa.me/{num}?text={urllib.parse.quote(message_text(order, session))}"


def _shrink(paths, max_bytes, out_dir):
    """Copies of the photos small enough to fit in one email together."""
    os.makedirs(out_dir, exist_ok=True)
    edge, quality = 3000, 88
    while True:
        out, total = [], 0
        for p in paths:
            im = Image.open(p)
            im.thumbnail((edge, edge), Image.LANCZOS)
            dest = os.path.join(out_dir, os.path.basename(p))
            im.convert('RGB').save(dest, 'JPEG', quality=quality, optimize=True)
            total += os.path.getsize(dest)
            out.append(dest)
        if total <= max_bytes or edge <= 1200:
            return out, total
        edge = int(edge * 0.8)
        quality = max(78, quality - 3)


def send_email(order, session, photo_paths, bill_pdf=None):
    st = settings()
    em = st['email']
    to = (session.get('email') or '').strip()
    if not to:
        raise DeliveryError('no email address')
    if not em.get('host') or not (em.get('from_email') or em.get('user')):
        raise DeliveryError('email is not set up (Settings > Email)')
    max_bytes = int(float(em.get('max_mb', 20)) * 1024 * 1024) - 600_000
    files, total = _shrink(photo_paths, max_bytes, os.path.join(OUTBOX, 'email', order['bill_no'] or str(order['id'])))
    msg = EmailMessage()
    sender = em.get('from_email') or em.get('user')
    msg['From'] = formataddr((em.get('from_name') or st['studio']['name'], sender))
    msg['To'] = to
    msg['Subject'] = f"Your photos from {st['studio']['name']} (bill {order['bill_no']})"
    body = (f"Hi {session.get('name') or 'there'},\n\nThank you for coming to {st['studio']['name']}. "
            f"Your {len(files)} photo{'s are' if len(files) != 1 else ' is'} attached, with your bill.\n\n"
            f"Bill {order['bill_no']}\n\n{st['studio']['name']}\n{st['studio'].get('phone') or ''}\n")
    msg.set_content(body)
    for f in files + ([bill_pdf] if bill_pdf and os.path.exists(bill_pdf) else []):
        ctype = mimetypes.guess_type(f)[0] or 'application/octet-stream'
        main, sub = ctype.split('/', 1)
        with open(f, 'rb') as fh:
            msg.add_attachment(fh.read(), maintype=main, subtype=sub, filename=os.path.basename(f))
    pw = get_secret('email_password')
    sec = em.get('security', 'starttls')
    port = int(em.get('port') or (465 if sec == 'ssl' else 587))
    try:
        if sec == 'ssl':
            srv = smtplib.SMTP_SSL(em['host'], port, timeout=60, context=ssl.create_default_context())
        else:
            srv = smtplib.SMTP(em['host'], port, timeout=60)
            if sec == 'starttls':
                srv.starttls(context=ssl.create_default_context())
        with srv:
            if em.get('user') and pw:
                srv.login(em['user'], pw)
            srv.send_message(msg)
    except Exception as e:
        raise DeliveryError(f'email failed: {e}')
    return f'{len(files)} photos, {total / 1e6:.1f} MB to {to}'


# ---------------------------------------------------------------- WhatsApp Cloud API

def _wa_request(method, url, token, dry_dir, **kw):
    if dry_dir is not None:
        os.makedirs(dry_dir, exist_ok=True)
        n = len(os.listdir(dry_dir)) + 1
        rec = {'method': method, 'url': url, 'json': kw.get('json'), 'data': kw.get('data'),
               'file': kw.get('file_name')}
        with open(os.path.join(dry_dir, f'{n:03d}.json'), 'w', encoding='utf-8') as f:
            json.dump(rec, f, indent=2, ensure_ascii=False)
        return {'id': f'dry-{n}', 'messages': [{'id': f'dry-msg-{n}'}]}
    import requests
    headers = {'Authorization': f'Bearer {token}'}
    if 'file_path' in kw:
        with open(kw['file_path'], 'rb') as fh:
            r = requests.request(method, url, headers=headers, data=kw.get('data'),
                                 files={'file': (kw.get('file_name'), fh, 'image/jpeg')}, timeout=90)
    else:
        r = requests.request(method, url, headers=headers, json=kw.get('json'), timeout=60)
    try:
        d = r.json()
    except Exception:
        d = {'raw': r.text[:300]}
    if r.status_code >= 300:
        err = (d.get('error') or {}) if isinstance(d, dict) else {}
        raise DeliveryError(f"WhatsApp {r.status_code}: {err.get('message') or d}")
    return d


def send_whatsapp_cloud(order, session, photo_paths, fresh=False):
    st = settings()
    wa = st['whatsapp']
    to = normalise_phone(session.get('phone'))
    if not to:
        raise DeliveryError('no phone number')
    token = get_secret('whatsapp_token')
    dry = bool(wa.get('dry_run', True))
    if not dry and (not token or not wa.get('phone_number_id') or not wa.get('template')):
        raise DeliveryError('WhatsApp is not set up (Settings > WhatsApp: number id, token, template)')
    base = wa.get('api_base', 'https://graph.facebook.com/v23.0').rstrip('/')
    pid = wa.get('phone_number_id') or 'PHONE_NUMBER_ID'
    dry_dir = os.path.join(OUTBOX, 'whatsapp', order['bill_no'] or str(order['id'])) if dry else None
    sent = 0
    tmp_dir = os.path.join(OUTBOX, 'wa-media', order['bill_no'] or str(order['id']))
    os.makedirs(tmp_dir, exist_ok=True)
    progress_file = os.path.join(tmp_dir, 'sent.json')
    try:
        done = set(json.load(open(progress_file, encoding='utf-8')))
    except Exception:
        done = set()
    if fresh:
        done = set()
    for i, p in enumerate(photo_paths):
        if os.path.basename(p) in done:
            continue
        im = Image.open(p)
        im.thumbnail((2048, 2048), Image.LANCZOS)
        small = os.path.join(tmp_dir, os.path.basename(p))
        im.convert('RGB').save(small, 'JPEG', quality=85)           # WhatsApp images must be under 5 MB
        up = _wa_request('POST', f'{base}/{pid}/media', token, dry_dir, data={'messaging_product': 'whatsapp', 'type': 'image/jpeg'},
                         file_path=small, file_name=os.path.basename(small))
        media_id = up.get('id')
        if not media_id:
            raise DeliveryError(f'WhatsApp upload gave no id: {up}')
        body = {'messaging_product': 'whatsapp', 'to': to, 'type': 'template',
                'template': {'name': wa['template'], 'language': {'code': wa.get('language', 'en')},
                             'components': [{'type': 'header', 'parameters': [{'type': 'image', 'image': {'id': media_id}}]},
                                            {'type': 'body', 'parameters': [{'type': 'text', 'text': session.get('name') or 'there'},
                                                                            {'type': 'text', 'text': st['studio']['name']},
                                                                            {'type': 'text', 'text': f"{order['bill_no']} ({i + 1} of {len(photo_paths)})"}]}]}}
        _wa_request('POST', f'{base}/{pid}/messages', token, dry_dir, json=body)
        sent += 1
        done.add(os.path.basename(p))
        with open(progress_file, 'w', encoding='utf-8') as f:
            json.dump(sorted(done), f)
    return f'{len(done)} of {len(photo_paths)} photo message(s) to +{to}' + (' (dry run, nothing sent)' if dry else '')
