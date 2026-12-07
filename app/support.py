"""The support chat (6 Dec 2026, the owner: "make a chat system where we can talk with their claude or their claude
can help us figure out their issue or just tell us the issue like that full chat system").

One thread per studio, seen by three: Red Dot on the tracker's admin page (tracker/), the studio's staff on the
Support screen (web/support.html), and the studio's agent (Claude on this computer, through the Claude Code command
line, with no tools). Red Dot or the staff can ask the agent; it answers from a picture of the studio it gets each time
(the version and update state, the day, the queue, the system check, stuck work, error lines, the recent activity and
log, any bill named in the question, the chat so far). When something goes wrong (new error lines, stuck work, a
failed check or update) the agent tells Red Dot what happened in plain words, at most once an hour; without the agent
the studio still says what is wrong.

The desktop app carries the messages (desktop/tracker.cjs): it takes the studio's new ones from /api/desktop/chat and
brings Red Dot's back, with every sync and every few seconds while a conversation is under way. Phone numbers, email
addresses and keys are blanked before anything leaves (report.scrub). Off switch for the agent: REDPHOTO_SUPPORT_AGENT=0.
"""
import json
import os
import queue
import re
import threading
import time
import uuid

from . import agent
from .common import HOME, LOG_DIR, jload, jsave, log, now_s, q, q1, settings, x

ISSUE_EVERY = 3600              # at most one issue note an hour
ERROR_AGAIN = 24 * 3600         # the same error is told again after a day
ISSUES_FILE = os.path.join(HOME, 'support-issues.json')
AGENT_ROLES = ('agent', 'app')
_jobs = queue.Queue(maxsize=8)
_st = {'busy': False, 'view': 0.0, 'worker': None, 'last_err': 0, 'pending': {}, 'twice': set(), 'lock': threading.Lock()}

SYSTEM = ('You are the support agent inside RedPhoto Studio, the photo studio app at {studio}. Red Dot Consultancy made the '
          'app and looks after it; the studio\'s staff use it all day. You help both find out what is wrong and what to do. '
          'You only see the facts given with each message; you cannot run anything or change anything. Never make up numbers, '
          'names or causes: say what the facts show and what to check. Answer in plain, short sentences a cashier can follow, '
          'no markdown headings or tables, no dashes as punctuation. Keep it under 150 words unless asked for detail.')

GUIDE = """How the app works (screens in the sidebar):
- Today: the day at a glance. Desk: start a customer on a station, photos arrive from the camera folder, the customer picks on the customer screen.
- Cashier: bill and payment (bill numbers from Settings, Billing). After payment the edit job runs.
- Agent: the edits to check and approve (Studio look, Less, More, Original, Level, Retouch, Needs Photoshop), stuck work with Retry.
- Pickup: ready orders, reprint, resend WhatsApp or email, hand over.
- End of day: the day's money. Settings (owner and managers): staff, studio logo, billing, cameras (one hot folder per station), printer, email, WhatsApp, Gemini, updates and support, the system check.
- Prints are never sent twice by themselves: a print in doubt waits for a person on the Agent screen (Confirm prints).
- The desktop app's Help menu: open the studio folder, sign in to Claude (the editing agent), connect Gemini.
- Updates come by themselves (Settings, Updates and support, Restart to update); Red Dot can also push one."""


# ---------------------------------------------------------------- the thread

def _uid():
    return uuid.uuid4().hex


def _add(side, role, who, text, to_agent=0, kind='chat', reply_to=None, remote_id=None, uid=None, sent=0, seen=0, staff_id=None):
    return x('INSERT INTO chat(uid, remote_id, side, role, who, to_agent, kind, text, t, sent, seen, reply_to, staff_id) '
             'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
             (uid or _uid(), remote_id, side, role, who or '', 1 if to_agent else 0, kind, text, now_s(), sent, seen, reply_to, staff_id))


def _json(r):
    return {'id': r['id'], 'side': r['side'], 'role': r['role'], 'who': r['who'] or '', 'to_agent': bool(r['to_agent']),
            'kind': r['kind'] or 'chat', 'text': r['text'] or '', 't': r['t'] or '', 'sent': bool(r['sent']), 'reply_to': r['reply_to']}


def thread(limit=200):
    rows = q('SELECT * FROM chat ORDER BY id DESC LIMIT ?', (int(limit),))
    return [_json(r) for r in reversed(rows)]


def unread():
    """For the sidebar: Red Dot's messages and the agent's notes nobody here has seen yet."""
    return (q1("SELECT COUNT(*) n FROM chat WHERE seen=0 AND (side='owner' OR role IN ('agent','app'))") or {}).get('n') or 0


def mark_seen():
    _st['view'] = time.time()
    if unread():                                        # a write wakes every screen, so only when there is something
        x("UPDATE chat SET seen=1 WHERE seen=0 AND (side='owner' OR role IN ('agent','app'))")


def view():
    """The Support screen."""
    return {'messages': thread(), 'busy': _st['busy'], 'agent': agent_on(), 'unread': unread()}


def from_staff(text, to_agent, who, staff_id=None):
    text = _clean(text)
    if not text:
        raise ValueError('write a message first')
    mid = _add('studio', 'staff', who, text, to_agent=to_agent, staff_id=staff_id)
    log.info('support: %s wrote to %s', who or 'staff', 'your agent' if to_agent else 'Red Dot')
    if to_agent:
        _ask(mid)
    return mid


def _clean(text):
    t = re.sub(r'[\x00-\x08\x0b-\x1f]', ' ', str(text or '').replace('\r\n', '\n').replace('\r', '\n')).strip()
    return t[:4000]


# ---------------------------------------------------------------- what the desktop app carries

def outbox():
    """The studio's new messages for Red Dot, the newest of Red Dot's this studio has kept (since) and seen (seen)."""
    from .report import scrub
    rows = q("SELECT * FROM chat WHERE side='studio' AND sent=0 ORDER BY id LIMIT 30")
    to = [r['reply_to'] for r in rows if r['reply_to']]
    ref = {r['id']: r['uid'] for r in q(f"SELECT id, uid FROM chat WHERE id IN ({','.join('?' * len(to))})", to)} if to else {}
    since = (q1("SELECT MAX(remote_id) n FROM chat WHERE side='owner'") or {}).get('n') or 0
    seen = (q1("SELECT MAX(remote_id) n FROM chat WHERE side='owner' AND seen=1") or {}).get('n') or 0
    return {'out': [{'uid': r['uid'], 'role': r['role'], 'who': r['who'] or '', 'to_agent': bool(r['to_agent']), 'kind': r['kind'],
                     'text': scrub(r['text']), 'at': r['t'], 'reply_to': ref.get(r['reply_to'], '')} for r in rows],
            'since': since, 'seen': seen, 'busy': _st['busy'], 'hot': hot()}


def hot():
    """A conversation is under way here: the Support screen is open, someone wrote lately, or the agent is writing."""
    if _st['busy'] or time.time() - _st['view'] < 90:
        return True
    r = q1("SELECT MAX(t) t FROM chat WHERE side='studio'") or {}
    return bool(r.get('t')) and r['t'] >= time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(time.time() - 600))


def ping():
    """Every few seconds from the desktop app: is there something to carry now?"""
    return {'out': (q1("SELECT COUNT(*) n FROM chat WHERE side='studio' AND sent=0") or {}).get('n') or 0, 'hot': hot()}


def carried(sent, incoming):
    """The desktop app's answer: which of ours reached the tracker, and Red Dot's new messages."""
    sent = [s for s in (sent or []) if isinstance(s, str)][:100]
    if sent:
        x(f"UPDATE chat SET sent=1 WHERE uid IN ({','.join('?' * len(sent))}) AND sent=0", sent)
    got = 0
    for m in (incoming or [])[:50]:
        try:
            rid = int(m.get('id'))
        except Exception:
            continue
        text = _clean(m.get('text'))
        if not text or q1('SELECT id FROM chat WHERE remote_id=?', (rid,)):
            continue
        uid = m.get('uid') if isinstance(m.get('uid'), str) and re.fullmatch(r'[A-Za-z0-9_-]{8,64}', m.get('uid')) else None
        if uid and q1('SELECT id FROM chat WHERE uid=?', (uid,)):
            uid = None
        mid = _add('owner', 'owner', str(m.get('who') or 'Red Dot')[:60], text, to_agent=bool(m.get('to_agent')), remote_id=rid,
                   uid=uid, sent=1)
        got += 1
        log.info('support: a message from %s%s', m.get('who') or 'Red Dot', ' for your agent' if m.get('to_agent') else '')
        if m.get('to_agent'):
            _ask(mid)
    return {'ok': True, 'got': got}


# ---------------------------------------------------------------- the agent

def agent_on():
    return os.environ.get('REDPHOTO_SUPPORT_AGENT', '1') != '0'


def _ask(mid):
    if not agent_on():
        return
    try:
        _jobs.put_nowait(('answer', mid))
    except queue.Full:
        _add('studio', 'app', 'RedPhoto Studio', 'Your agent has too many questions waiting. Ask again in a few minutes.', reply_to=mid)
        return
    _worker()


def _worker():
    with _st['lock']:
        w = _st['worker']
        if w and w.is_alive():
            return
        _st['worker'] = threading.Thread(target=_work, name='support', daemon=True)
        _st['worker'].start()


def _work():
    while True:
        try:
            kind, arg = _jobs.get(timeout=60)
        except queue.Empty:
            return
        _st['busy'] = True
        from .common import bump
        bump()
        try:
            if kind == 'answer':
                _answer(arg)
            else:
                _explain(arg)
        except Exception:
            log.exception('support: the agent could not finish')
        finally:
            _st['busy'] = not _jobs.empty()
            bump()


def _answer(mid):
    m = q1('SELECT * FROM chat WHERE id=?', (mid,))
    if not m:
        return
    st = settings()
    sender = 'Red Dot' if m['side'] == 'owner' else f"{m['who'] or 'a staff member'} (staff)"
    prompt = _context(m['text']) + f"\n\n=== The message to answer\nFrom {sender}:\n{m['text']}\n"
    try:
        text = agent.ask(prompt, SYSTEM.format(studio=st['studio'].get('name') or 'the studio'),
                         float(st['editing'].get('support_timeout') or 150))
    except agent.ClaudeUnavailable as e:
        _add('studio', 'app', 'RedPhoto Studio', f'Your agent could not answer: {e}. Red Dot sees this chat too.', reply_to=mid)
        return
    _add('studio', 'agent', '', _tidy(text), reply_to=mid)


def _tidy(text):
    from .report import scrub
    t = re.sub(r'\s[–—]\s', ', ', str(text)).replace('—', ', ').replace('–', '-')
    return scrub(t).strip()[:4000]


# ---------------------------------------------------------------- the picture the agent gets

def _tail(path, n):
    try:
        with open(path, 'rb') as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 60000))
            return f.read().decode('utf-8', 'replace').splitlines()[-n:]
    except OSError:
        return []


def _bills(text):
    """Orders named in a question ("what happened to RP2612-0007?"), with what was done to them."""
    words = set(re.findall(r'[A-Za-z]{0,6}\d[\w-]{3,}', str(text or '').upper()))
    if not words:
        return []
    from .report import scrub
    out = []
    for o in q(f"SELECT id, bill_no, status, total, error, created_at, paid_at, ready_at, given_at FROM orders WHERE bill_no IN ({','.join('?' * len(words))}) LIMIT 5", list(words)):
        out.append({**o,
                    'jobs': q('SELECT kind, status, attempts, error, updated_at FROM jobs WHERE order_id=? ORDER BY id', (o['id'],)),
                    'prints': q('SELECT size, copies, status, detail FROM prints WHERE order_id=? ORDER BY id', (o['id'],)),
                    'sending': q('SELECT channel, status, detail FROM deliveries WHERE order_id=?', (o['id'],)),
                    'activity': [scrub(f"{e['t']} {e['kind']}: {e['text']}") for e in q('SELECT t, kind, text FROM events WHERE order_id=? ORDER BY id DESC LIMIT 25', (o['id'],))]})
    return out


def _context(question=''):
    from . import report, web
    from .report import scrub
    snap = report.snapshot()
    snap.pop('server', None)
    desk = web.desk_view()
    errs = [f"{e['t']} {e['text'][:1200]}" for e in report.errors_since(0)[-12:]]
    stuck = q("""SELECT o.bill_no, j.kind, j.status, j.attempts, j.error, j.updated_at FROM jobs j LEFT JOIN orders o ON o.id=j.order_id
                 WHERE j.status IN ('failed','waiting','running','queued') ORDER BY j.id DESC LIMIT 15""")
    acts = [report._line(e) for e in q("""SELECT e.id, e.t, e.kind, e.text, e.who, o.bill_no FROM events e LEFT JOIN orders o ON o.id=e.order_id
                                          ORDER BY e.id DESC LIMIT 40""")]
    talk = [f"{r['t'][11:16]} {_label(r)}: {r['text'][:600]}" for r in q('SELECT * FROM chat ORDER BY id DESC LIMIT 14')][::-1]
    parts = [
        GUIDE,
        '=== The studio now\n' + json.dumps({'version': desk.get('version'), 'update': desk.get('update'), 'auto_updates': desk.get('auto'),
                                              'time': now_s(), **snap}, ensure_ascii=False, default=str),
        '=== Work that is not finished\n' + (json.dumps(stuck, ensure_ascii=False) if stuck else 'none'),
        '=== Error lines since the app started (newest last)\n' + ('\n'.join(errs) if errs else 'none'),
        '=== Recent activity (newest first)\n' + '\n'.join(f"{a['t']} {a['kind']}: {a['text']}{' ' + a['bill'] if a['bill'] else ''}{' (' + a['who'] + ')' if a['who'] else ''}" for a in acts),
        '=== The end of the studio log\n' + scrub('\n'.join(_tail(os.path.join(LOG_DIR, 'redphoto-studio.log'), 80))),
    ]
    bills = _bills(question)
    if bills:
        parts.append('=== Orders named in the message\n' + json.dumps(bills, ensure_ascii=False, default=str))
    if talk:
        parts.append('=== The chat so far\n' + '\n'.join(talk))
    return '\n\n'.join(parts)


def _label(r):
    if r['side'] == 'owner':
        return 'Red Dot' + (' to the agent' if r['to_agent'] else ' to the staff')
    return {'agent': 'Agent', 'app': 'App'}.get(r['role'], f"{r['who'] or 'Staff'} (staff)")


# ---------------------------------------------------------------- telling Red Dot what is wrong

def _sig(text):
    return re.sub(r'\d+', '#', str(text).splitlines()[0] if str(text).strip() else '')[:140]


def watch(force=False):
    """Every five minutes (server.py): new error lines, stuck work, failed checks, a failed update. Anything new goes to
    Red Dot as one note, at most once an hour (force: now, for the self test). Conditions are told once while they
    last and again if they come back; an error line again after a day. Returns what it found."""
    from . import report, web
    seen = jload(ISSUES_FILE, {}) or {}
    told = seen.get('told') or {}
    last = float(seen.get('last') or 0)
    now = time.time()
    pend = _st['pending']
    new_errs = report.errors_since(_st['last_err'])
    if new_errs:
        _st['last_err'] = new_errs[-1]['n']
    for e in new_errs:
        text = e['text']
        if ' support: ' in text or 'support: the agent' in text:
            continue
        k = 'error:' + _sig(text.split(': ', 1)[-1])
        if now - float(told.get(k) or 0) > ERROR_AGAIN:
            pend.setdefault(k, f"error line at {e['t']}: {text[:500]}")
    # conditions: seen at two looks in a row (a camera folder is "not started" for a moment at start), told once
    now_keys = {}
    for c in report._checks():
        if not c['ok']:
            now_keys['check:' + c['name']] = f"system check failed: {c['name']}: {c['text']}"
    for j in q("""SELECT o.bill_no, j.kind, j.error FROM jobs j LEFT JOIN orders o ON o.id=j.order_id WHERE j.status='failed' LIMIT 10"""):
        now_keys['job:' + j['kind'] + ':' + _sig(j['error'] or '')[:60]] = f"{j['kind']} job failed for bill {j['bill_no'] or '?'}: {(j['error'] or '')[:300]}"
    u = (web.desk_view().get('update') or {})
    if u.get('state') == 'error' and u.get('error'):
        now_keys['update:' + _sig(u['error'])[:60]] = f"update problem: {u['error'][:300]}"
    active = seen.get('active') or {}
    for k in list(active):
        if k not in now_keys:
            active.pop(k, None)                        # it cleared: told again if it comes back
    for k, text in now_keys.items():
        if k in active:
            continue
        if force or k in _st['twice']:
            pend.setdefault(k, text)
    _st['twice'] = set(now_keys)
    for k in list(pend):
        if k.startswith(('check:', 'job:', 'update:')) and k not in now_keys:
            pend.pop(k, None)
    found = list(pend.values())
    if pend and (force or now - last >= ISSUE_EVERY):
        items = dict(pend)
        pend.clear()
        for k in items:
            if k.startswith('error:'):
                told[k] = now
            else:
                active[k] = now
        told = {k: v for k, v in told.items() if now - float(v) < ERROR_AGAIN * 2}
        jsave(ISSUES_FILE, {'told': told, 'active': active, 'last': now})
        _queue_issue(list(items.values()))
    else:
        jsave(ISSUES_FILE, {'told': told, 'active': active, 'last': last})
    return found


def _queue_issue(problems):
    if not agent_on():
        _plain_issue(problems, 'the agent is off on this copy')
        return
    try:
        _jobs.put_nowait(('issue', problems))
    except queue.Full:
        _plain_issue(problems, 'it is busy')
        return
    _worker()


def _plain_issue(problems, why):
    lines = '\n'.join('- ' + p[:300] for p in problems[:8])
    _add('studio', 'app', 'RedPhoto Studio', f'Something needs attention here ({why}, so this is the raw list):\n{lines}', kind='issue')


def _explain(problems):
    st = settings()
    prompt = (_context(' '.join(problems)) + '\n\n=== What needs attention\n' + '\n'.join('- ' + p for p in problems[:10]) +
              '\n\nTell Red Dot, who look after this app, what went wrong in plain words: what happened, the likely cause from the '
              'facts, what the staff can do now, and what Red Dot may need to fix. If it is harmless, say so.')
    try:
        text = agent.ask(prompt, SYSTEM.format(studio=st['studio'].get('name') or 'the studio'),
                         float(st['editing'].get('support_timeout') or 150))
    except agent.ClaudeUnavailable as e:
        _plain_issue(problems, f'your agent could not look: {e}')
        return
    _add('studio', 'agent', '', _tidy(text), kind='issue')


CRASH_FILE = os.path.join(HOME, 'last-crash.json')


def crash_told():
    """The desktop app started the server again after it stopped by itself (desktop/main.cjs writes last-crash.json):
    your agent looks at once and tells Red Dot what happened, with the end of the log (7 Dec 2026, the owner: "if it
    crashes ... send us the logs ... their Claude should also be able to fix it")."""
    c = jload(CRASH_FILE, None)
    if not c:
        return False
    try:
        os.remove(CRASH_FILE)
    except OSError:
        pass
    _queue_issue([f"the studio server stopped by itself (code {c.get('code')}) at {c.get('at')} and was started again. "
                  "End of its log:\n" + (c.get('log') or '')[-6000:]])
    return True


def start(stop):
    """The look every five minutes (REDPHOTO_SUPPORT_WATCH_S), from five minutes after the start."""
    every = float(os.environ.get('REDPHOTO_SUPPORT_WATCH_S') or 300)
    crash_told()

    def loop():
        if stop.wait(every):
            return
        while not stop.is_set():
            try:
                watch()
            except Exception:
                log.exception('support: the look for problems failed')
            stop.wait(every)
    threading.Thread(target=loop, name='support-watch', daemon=True).start()
