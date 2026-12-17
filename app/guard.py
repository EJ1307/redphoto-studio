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
import socket
import threading
import time

from .common import HOME, log, settings

NOTE = '.paramount-studio-main.json'
FRESH = 90                      # seconds: a note older than this belongs to an app that is no longer running
EVERY = 20

_state = {'other': None, 'port': 8460}
_me = {'pc': socket.gethostname(), 'home': os.path.normcase(os.path.abspath(HOME))}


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
    fresh = bool(note) and time.time() - float(note.get('at') or 0) < FRESH
    if note and fresh and not mine:
        if not _state['other']:
            log.warning('guard: the studio app is already running on %s (%s): this copy takes no customers', note.get('pc'), note.get('address'))
        _state['other'] = {'pc': note.get('pc') or 'another computer', 'address': note.get('address') or ''}
        return
    if _state['other']:
        log.info('guard: no other main app any more: this copy is the main one')
    _state['other'] = None
    data = dict(_me, address=_address(), at=time.time(), seen=time.strftime('%Y-%m-%d %H:%M:%S'))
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
