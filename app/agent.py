"""The editing agent's eyes: one headless Claude call per order looks at every picked photo (already given the
gentle automatic correction) and answers small slider nudges plus warnings for the staff. The automatic edit is the
baseline; when Claude is off, slow, out of plan limit or signed out, the order simply goes ahead on the automatic edit.

REDPHOTO_FAKE_CLAUDE=<script> swaps Claude for a stand in that answers from a script (the self test).
"""
import base64
import datetime as dt
import glob
import io
import json
import os
import re
import subprocess
import time

from .common import HOME, LOG_DIR, jload, jsave, log, now, settings

LIMIT_WORDS = ('hit your session limit', 'hit your usage limit', 'usage limit reached', 'hit your weekly limit', '"api_error_status":429')
LIMIT_FILE = os.path.join(HOME, 'claude-limit.json')
SYSTEM = ('You are the retoucher inside a photo studio\'s editing tool. Answer with only the JSON the request asks for. '
          'Never add words before or after it.')


class ClaudeUnavailable(RuntimeError):
    pass


def _ver(p):
    m = re.search(r'claude-code[\\/](\d+)\.(\d+)\.(\d+)', p)
    return tuple(int(v) for v in m.groups()) if m else (0, 0, 0)


def claude_cli():
    """The newest claude.exe. The Claude desktop app keeps it under %LOCALAPPDATA%\\Claude-Data (late 2026) or
    %LOCALAPPDATA%\\Packages\\Claude_*\\LocalCache; a normal install puts claude on PATH. Settings can name it."""
    c = settings()['editing'].get('claude_cli')
    if c and os.path.exists(c):
        return c
    la = os.environ.get('LOCALAPPDATA') or os.path.join(os.path.expanduser('~'), 'AppData', 'Local')
    pats = [os.path.join(la, 'Claude-Data', '*', 'claude-code', '*', '*', 'claude.exe'),
            os.path.join(la, 'Packages', 'Claude_*', 'LocalCache', 'Roaming', 'Claude', 'claude-code', '*', '*', 'claude.exe'),
            os.path.join(os.path.expanduser('~'), 'AppData', 'Roaming', 'Claude', 'claude-code', '*', '*', 'claude.exe'),
            os.path.join(os.path.expanduser('~'), '.local', 'bin', 'claude.exe'),
            os.path.join(os.path.expanduser('~'), '.local', 'bin', 'claude')]
    found = [p for pat in pats for p in glob.glob(pat)]
    if found:
        return sorted(found, key=_ver)[-1]
    import shutil
    return shutil.which('claude')


def limited():
    d = jload(LIMIT_FILE, {}) or {}
    try:
        until = dt.datetime.fromisoformat(d['until'])
        return until if until > now() else None
    except Exception:
        return None


def _note_limit(text):
    m = re.search(r'resets\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)', text, re.I)
    until = now() + dt.timedelta(hours=1)
    if m:
        h = int(m.group(1)) % 12 + (12 if m.group(3).lower() == 'pm' else 0)
        until = now().replace(hour=h, minute=int(m.group(2) or 0), second=0) + dt.timedelta(minutes=2)
        if until <= now():
            until += dt.timedelta(days=1)
    jsave(LIMIT_FILE, {'until': until.isoformat(), 'text': text[-300:]})
    return until


def _prompt(n, studio, skin_max, extra=''):
    return f"""These are {n} photo(s) from {studio}, a walk in portrait studio. Each one already has a gentle automatic correction (white balance, black and white points). Judge each as a finished print and suggest small slider nudges on top, only where they clearly help. If a photo already looks right, answer zeros.

Rules:
- Keep every person's skin tone true to them. Never lighten or darken skin towards a standard.
- Dark or coloured backdrops and moody low key light are a style. Leave them.
- Prefer small moves. Children and natural portraits get little or no skin smoothing.
{extra}
Sliders (added to the photo as it is now):
exposure -0.5 to 0.5 (stops), contrast -0.2 to 0.2, highlights -0.4 to 0.4 (negative brings back bright areas), shadows -0.4 to 0.4 (positive opens dark areas), warmth -0.1 to 0.1 (positive warmer), tint -0.06 to 0.06 (positive more magenta, negative more green), saturation -0.2 to 0.2, vibrance -0.2 to 0.2, skin_smooth 0 to {skin_max}, sharpen 0 to 0.5.

Face retouch, 0 when not needed: blemish 0 to 1 (pimples and red spots; moles, birthmarks, freckles and scars are always kept), redness 0 to 0.6 (blotchy red skin), under_eye 0 to 0.6 (dark circles), shine 0 to 0.6 (oily shine), teeth 0 to 0.5 (only when teeth show), eyes 0 to 0.3 (only tired, flat eyes), red_eye 0 or 1 (flash red pupils).

Flags, only when clearly true: "eyes_closed", "blurry", "bad_crop" (a head or hands cut badly), "red_eye", "other".

Answer only this JSON:
{{"photos": [{{"n": 1, "exposure": 0, "contrast": 0, "highlights": 0, "shadows": 0, "warmth": 0, "tint": 0, "saturation": 0, "vibrance": 0, "skin_smooth": 0, "sharpen": 0.2, "blemish": 0, "redness": 0, "under_eye": 0, "shine": 0, "teeth": 0, "eyes": 0, "red_eye": 0, "flags": [], "note": "under 12 words for the staff"}}]}}"""


def _jpeg_b64(im, edge=1024):
    t = im.copy()
    t.thumbnail((edge, edge))
    b = io.BytesIO()
    t.save(b, 'JPEG', quality=80)
    return base64.b64encode(b.getvalue()).decode()


def _parse(text, n):
    t = text.strip()
    m = re.search(r'\{.*\}', t, re.S)
    if not m:
        raise ClaudeUnavailable(f'no JSON in the answer: {t[:200]}')
    d = json.loads(m.group(0))
    rows = d.get('photos') if isinstance(d, dict) else None
    if not isinstance(rows, list):
        raise ClaudeUnavailable('answer has no "photos" list')
    out = [None] * n
    for i, r in enumerate(rows):
        if not isinstance(r, dict):
            continue
        k = int(r.get('n', i + 1)) - 1
        if 0 <= k < n:
            out[k] = r
    return [r or {} for r in out]


def _usage(d, secs, n):
    try:
        u = d.get('usage') or {}
        with open(os.path.join(LOG_DIR, 'claude-usage.jsonl'), 'a', encoding='utf-8') as f:
            f.write(json.dumps({'t': now().isoformat(), 'photos': n, 'secs': round(secs, 1), 'cost_usd': d.get('total_cost_usd'),
                                'in': u.get('input_tokens'), 'out': u.get('output_tokens'),
                                'cache_read': u.get('cache_read_input_tokens'), 'cache_write': u.get('cache_creation_input_tokens')}) + '\n')
    except Exception:
        pass


def review(images, extra=''):
    """images: baseline pictures (already auto corrected). Returns one dict of nudges and flags per picture.
    Raises ClaudeUnavailable when Claude cannot answer in time; the caller then keeps the automatic edit."""
    st = settings()
    ed = st['editing']
    n = len(images)
    if not n:
        return []
    until = limited()
    if until:
        raise ClaudeUnavailable(f'Claude plan limit until {until.strftime("%H:%M")}')
    prompt = _prompt(n, st['studio']['name'], ed.get('skin_smooth_max', 0.2), extra)
    t0 = time.time()
    fake = os.environ.get('REDPHOTO_FAKE_CLAUDE')
    if fake:
        import sys
        r = subprocess.run([sys.executable, '-I', fake], input=json.dumps({'count': n, 'prompt': prompt}), capture_output=True,
                           text=True, encoding='utf-8', timeout=float(ed.get('timeout', 90)))
        both = r.stdout + r.stderr
        if any(w in both.lower() for w in LIMIT_WORDS):
            _note_limit(both)
            raise ClaudeUnavailable('Claude plan limit reached')
        if r.returncode:
            raise ClaudeUnavailable(f'stand in failed: {r.stderr[-200:]}')
        return _parse(r.stdout, n)
    cli = claude_cli()
    if not cli:
        raise ClaudeUnavailable('Claude is not installed on this PC')
    content = [{'type': 'text', 'text': prompt}]
    for i, im in enumerate(images):
        content.append({'type': 'text', 'text': f'Photo {i + 1}:'})
        content.append({'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/jpeg', 'data': _jpeg_b64(im)}})
    msg = {'type': 'user', 'message': {'role': 'user', 'content': content}}
    cmd = [cli, '-p', '--input-format', 'stream-json', '--output-format', 'stream-json', '--verbose',
           '--system-prompt', SYSTEM, '--disable-slash-commands', '--strict-mcp-config', '--setting-sources', '',
           '--no-session-persistence', '--tools', '']
    if ed.get('model'):
        cmd += ['--model', ed['model']]
    try:
        r = subprocess.run(cmd, input=json.dumps(msg) + '\n', capture_output=True, text=True, encoding='utf-8', errors='replace',
                           timeout=float(ed.get('timeout', 90)), cwd=HOME,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0)
    except subprocess.TimeoutExpired:
        raise ClaudeUnavailable(f'Claude took longer than {ed.get("timeout", 90)} s')
    both = (r.stdout or '') + (r.stderr or '')
    if any(w in both.lower() for w in LIMIT_WORDS):
        until = _note_limit(both)
        raise ClaudeUnavailable(f'Claude plan limit until {until.strftime("%H:%M")}')
    result = None
    for line in (r.stdout or '').splitlines():
        try:
            d = json.loads(line)
        except Exception:
            continue
        if d.get('type') == 'result':
            result = d
    if r.returncode or not result:
        low = both.lower()
        if 'login' in low or 'auth' in low or 'credential' in low:
            raise ClaudeUnavailable('Claude is signed out on this PC')
        raise ClaudeUnavailable(f'Claude exited {r.returncode}: {both[-300:]}')
    _usage(result, time.time() - t0, n)
    if result.get('is_error'):
        raise ClaudeUnavailable(f'Claude error: {str(result.get("result"))[:200]}')
    log.info('Claude reviewed %d photo(s) in %.1f s', n, time.time() - t0)
    return _parse(result.get('result') or '', n)


def ask(prompt, system, timeout=150):
    """A plain text answer, for the support chat (app/support.py): no photos, no tools. Raises ClaudeUnavailable like
    review() when Claude cannot answer (plan limit, signed out, not installed, too slow)."""
    ed = settings()['editing']
    until = limited()
    if until:
        raise ClaudeUnavailable(f'Claude plan limit until {until.strftime("%H:%M")}')
    t0 = time.time()
    fake = os.environ.get('REDPHOTO_FAKE_CLAUDE')
    if fake:
        import sys
        try:
            r = subprocess.run([sys.executable, '-I', fake], input=json.dumps({'chat': True, 'prompt': prompt}), capture_output=True,
                               text=True, encoding='utf-8', timeout=timeout)
        except subprocess.TimeoutExpired:
            raise ClaudeUnavailable(f'Claude took longer than {timeout:g} s')
        both = r.stdout + r.stderr
        if any(w in both.lower() for w in LIMIT_WORDS):
            _note_limit(both)
            raise ClaudeUnavailable('Claude plan limit reached')
        if r.returncode or not r.stdout.strip():
            raise ClaudeUnavailable(f'stand in failed: {r.stderr[-200:]}')
        return r.stdout.strip()
    cli = claude_cli()
    if not cli:
        raise ClaudeUnavailable('Claude is not installed on this PC')
    msg = {'type': 'user', 'message': {'role': 'user', 'content': [{'type': 'text', 'text': prompt}]}}
    cmd = [cli, '-p', '--input-format', 'stream-json', '--output-format', 'stream-json', '--verbose',
           '--system-prompt', system, '--disable-slash-commands', '--strict-mcp-config', '--setting-sources', '',
           '--no-session-persistence', '--tools', '']
    if ed.get('model'):
        cmd += ['--model', ed['model']]
    try:
        r = subprocess.run(cmd, input=json.dumps(msg) + '\n', capture_output=True, text=True, encoding='utf-8', errors='replace',
                           timeout=timeout, cwd=HOME,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0)
    except subprocess.TimeoutExpired:
        raise ClaudeUnavailable(f'Claude took longer than {timeout:g} s')
    both = (r.stdout or '') + (r.stderr or '')
    if any(w in both.lower() for w in LIMIT_WORDS):
        until = _note_limit(both)
        raise ClaudeUnavailable(f'Claude plan limit until {until.strftime("%H:%M")}')
    result = None
    for line in (r.stdout or '').splitlines():
        try:
            d = json.loads(line)
        except Exception:
            continue
        if d.get('type') == 'result':
            result = d
    if r.returncode or not result:
        low = both.lower()
        if 'login' in low or 'auth' in low or 'credential' in low:
            raise ClaudeUnavailable('Claude is signed out on this PC')
        raise ClaudeUnavailable(f'Claude exited {r.returncode}: {both[-300:]}')
    _usage(result, time.time() - t0, 0)
    if result.get('is_error'):
        raise ClaudeUnavailable(f'Claude error: {str(result.get("result"))[:200]}')
    text = str(result.get('result') or '').strip()
    if not text:
        raise ClaudeUnavailable('Claude gave an empty answer')
    log.info('Claude answered a support message in %.1f s', time.time() - t0)
    return text


def status():
    """For the health page: is Claude usable right now?"""
    if os.environ.get('REDPHOTO_FAKE_CLAUDE'):
        return {'ok': True, 'text': 'stand in (test mode)'}
    if not settings()['editing'].get('ai'):
        return {'ok': True, 'text': 'off (automatic edits only)'}
    until = limited()
    if until:
        return {'ok': False, 'text': f'plan limit until {until.strftime("%H:%M")}, automatic edits meanwhile'}
    cli = claude_cli()
    if not cli:
        return {'ok': False, 'text': 'Claude is not installed on this PC, automatic edits only'}
    if not signed_in():
        return {'ok': False, 'text': 'not signed in yet: Settings, Connections, Sign in'}
    return {'ok': True, 'text': 'ready'}


def signed_in():
    """Has this Windows user signed Claude in (its own credentials file, or a key in the environment)?"""
    if os.environ.get('ANTHROPIC_API_KEY') or os.environ.get('CLAUDE_CODE_OAUTH_TOKEN'):
        return True
    home = os.environ.get('CLAUDE_CONFIG_DIR') or os.path.join(os.path.expanduser('~'), '.claude')
    return os.path.exists(os.path.join(home, '.credentials.json'))


def open_sign_in():
    """Opens a window on this PC where the owner signs Claude in (Claude's own first start asks for the sign in)."""
    import subprocess
    cli = claude_cli()
    if not cli:
        raise ValueError('Claude is not installed on this PC')
    subprocess.Popen(['cmd', '/c', 'start', 'Sign in your agent', 'cmd', '/k', cli], close_fds=True)
