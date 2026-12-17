"""One main app per studio (18 Dec 2026, the owner: "multiple PCs will be running this in parallel, this should not
break and bills should not mix up"). Every other computer opens the main app's address in a browser, so there is
one database and one counter for bills and job numbers. The danger is a second copy of the app itself started on
another PC and pointed at the same Studio folder: it would hand out the same bill and MG numbers.

So the running app keeps a small hidden note in the folder for photos to edit (their Studio folder):
".paramount-studio-main.json" with its PC name and address, written again every 20 seconds. A copy that finds a
fresh note from another computer takes no customers and makes no copies; its screen says where the main app is.
A note older than 90 seconds (that app was closed, or the studio moved to a new main PC) is taken over."""
import json
import os
import re
import socket
import threading
import time

from .common import HOME, log, settings

NOTE = '.paramount-studio-main.json'
FRESH = 90                      # seconds: a note older than this belongs to an app that is no longer running
EVERY = 20

_state = {'other': None, 'port': 8460}
_seen = {'key': None, 'since': 0.0}     # the other copy's last note and when THIS computer first saw it (own clock)
OLD = 600                               # a note this much older than our clock is left from a closed app
_me = {'pc': socket.gethostname(), 'home': os.path.normcase(os.path.abspath(HOME))}
FOREIGN = 1800      # seconds: a note from a copy with ANOTHER database (not this studio's, moved or not) is only taken
                    # over after half an hour of silence, so a main PC that reboots never loses the studio to an old
                    # or test copy with its own bill numbers (18 Dec 2026 review)


def _studio_id():
    """This studio's own id: made once, kept in secrets.json, so it moves with the studio (Move to another PC)."""
    from .common import get_secret, set_secret
    sid = get_secret('studio_id')
    if not sid:
        import secrets as _s
        sid = _s.token_hex(8)
        set_secret('studio_id', sid)
    return sid


def _folder():
    """The shared Studio folder, only when the studio works Paramount's way (their own shared folders)."""
    try:
        from . import editors
        if not editors.their_way():
            return None
        p = editors.place('edit')
        return p if os.path.isdir(p) else None
    except Exception:
        return None


def _address():
    try:
        from server import lan_ips
        ips = lan_ips()
    except Exception:
        ips = []
    return f"http://{ips[0] if ips else socket.gethostname()}:{_state['port']}"


def _hide(path):
    if os.name == 'nt':
        try:
            import ctypes
            ctypes.windll.kernel32.SetFileAttributesW(str(path), 0x02)      # hidden: the editors never see it
        except Exception:
            pass


def check_once():
    folder = _folder()
    if not folder:
        _state['other'] = None
        return
    path = os.path.join(folder, NOTE)
    note = None
    try:
        with open(path, encoding='utf-8') as f:
            note = json.load(f)
    except Exception:
        note = None
    mine = bool(note) and note.get('pc') == _me['pc'] and os.path.normcase(note.get('home') or '') == _me['home']
    # Fresh is judged on this computer's own clock: the note must keep changing (the other app rewrites it every
    # 20 s). Comparing its time with ours broke when one PC's clock was ahead (their camera's clock was 2 h fast).
    fresh = False
    if note and not mine:
        key = (note.get('pc'), note.get('home'), note.get('at'))
        now = time.monotonic()
        if key != _seen['key']:
            first = _seen['key'] is None or _seen['key'][:2] != key[:2]
            _seen.update(key=key, since=now)
            age = time.time() - float(note.get('at') or 0)
            ours = not note.get('studio') or note.get('studio') == _studio_id()
            # changed since the last look: that app is alive; seen for the first time and long old: left by an app
            # of this studio that was closed (another database's note is always watched first)
            fresh = not (first and age > OLD and ours)
        else:                                       # unchanged: alive until it has not changed for 90 s
            ours = not note.get('studio') or note.get('studio') == _studio_id()
            fresh = now - _seen['since'] < (FRESH if ours else FOREIGN)
    if note and fresh and not mine:
        if not _state['other']:
            log.warning('guard: the studio app is already running on %s (%s): this copy takes no customers', note.get('pc'), note.get('address'))
        addr = str(note.get('address') or '')          # the note sits in a shared folder: only a plain web address
        if not re.fullmatch(r'https?://[A-Za-z0-9.\-]+(:\d{1,5})?/?', addr):
            addr = ''
        _state['other'] = {'pc': str(note.get('pc') or 'another computer')[:60], 'address': addr}
        return
    if _state['other']:
        log.info('guard: no other main app any more: this copy is the main one')
    _state['other'] = None
    data = dict(_me, address=_address(), at=time.time(), seen=time.strftime('%Y-%m-%d %H:%M:%S'), studio=_studio_id())
    try:
        if os.path.exists(path) and os.name == 'nt':
            import ctypes
            ctypes.windll.kernel32.SetFileAttributesW(str(path), 0x80)      # normal, so it can be written again
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f)
        _hide(path)
    except Exception as e:
        log.info('guard: the note could not be written (%s)', e)


def other():
    """The other computer that runs the main app, or None when this copy is the main one."""
    return _state['other']


def start(stop, port):
    _state['port'] = port

    def loop():
        while not stop.is_set():
            try:
                check_once()
            except Exception:
                log.exception('guard')
            stop.wait(EVERY)
    check_once()
    threading.Thread(target=loop, name='guard', daemon=True).start()
