"""The face finder (OpenCV's YuNet) in its own small process, so a crash inside OpenCV costs one photo's faces, never
the studio's server (7 Dec 2026: on a studio PC OpenCV 5's new graph engine stopped the whole server with an access
violation, code 3221225477, which Python cannot catch).

detect(bgr, thr) -> YuNet's rows (N x 15 numpy array), or None when it could not run (the reason is logged; the caller
goes on with no faces). After CRASHES_MAX crashes the finder is left off until the app starts again."""
import json
import logging
import os
import subprocess
import sys
import threading

import numpy as np

log = logging.getLogger('redphoto.faces')
HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = os.path.join(os.path.dirname(HERE), 'models', 'face_detection_yunet_2023mar.onnx')
TIMEOUT = 60
CRASHES_MAX = 3

_lock = threading.Lock()
_proc = None
_crashes = 0
last_problem = ''


def _start():
    flags = 0x08000000 if os.name == 'nt' else 0             # no console window
    return subprocess.Popen([sys.executable, '-u', os.path.join(HERE, 'facefind_worker.py'), MODEL],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=flags)


def _stop():
    global _proc
    if _proc is not None:
        try:
            _proc.kill()
        except Exception:
            pass
    _proc = None


def detect(bgr, thr=0.72):
    global _proc, _crashes, last_problem
    if not os.path.exists(MODEL):
        last_problem = 'face model missing'
        return None
    with _lock:
        if _crashes >= CRASHES_MAX:
            return None
        a = np.ascontiguousarray(bgr, dtype=np.uint8)
        h, w = a.shape[:2]
        try:
            if _proc is None or _proc.poll() is not None:
                _proc = _start()
            _proc.stdin.write((json.dumps({'w': w, 'h': h, 'thr': float(thr)}) + '\n').encode())
            _proc.stdin.write(a.tobytes())
            _proc.stdin.flush()
            timer = threading.Timer(TIMEOUT, _stop)
            timer.start()
            try:
                line = _proc.stdout.readline() if _proc else b''
            finally:
                timer.cancel()
            if not line:
                raise RuntimeError(f'the face finder stopped (code {_proc.poll() if _proc else "timeout"})')
            d = json.loads(line)
            if d.get('error'):
                last_problem = d['error']
                log.error('face finder: %s; going on without faces', d['error'])
                return None
            return np.asarray(d['rows'], np.float32).reshape(-1, 15)
        except Exception as e:
            _crashes += 1
            last_problem = str(e)
            log.error('face finder crashed (%s of %s): %s; going on without faces', _crashes, CRASHES_MAX, e)
            _stop()
            return None
