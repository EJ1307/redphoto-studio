"""Red Photo's plugins (18 Dec 2026): extra parts that sit beside the app, never inside it.

Each folder here with an __init__.py is one plugin. When the app starts, server.py calls start(stop) (its one optional
line); each plugin gets:
    routes()        its own pages and /api calls (optional)
    start(stop)     its own thread (optional)
    settings_js()   its own section in Settings, as JavaScript (optional), served at /api/plugins/settings.js
A plugin that fails to load is written to the log and left out: the app runs on without it. Delete a plugin's folder
and it is gone; delete this whole folder and Red Photo runs exactly as it did before plugins.
"""
import importlib
import os

HERE = os.path.dirname(os.path.abspath(__file__))
LOADED = {}


def _names():
    return sorted(n for n in os.listdir(HERE) if not n.startswith(('_', '.')) and os.path.isfile(os.path.join(HERE, n, '__init__.py')))


def start(stop):
    from app.common import log
    from app.web import Raw, route
    for n in _names():
        try:
            m = importlib.import_module(f'{__name__}.{n}')
            if hasattr(m, 'routes'):
                m.routes()
            if hasattr(m, 'start'):
                m.start(stop)
            LOADED[n] = m
            log.info('plugin %s started', n)
        except Exception:
            log.exception('plugin %s could not start; the app runs on without it', n)

    @route('GET', '/api/plugins/settings.js', area='settings')
    def api_plugins_settings(h, m, b, qs):
        parts = []
        for n, mod in LOADED.items():
            try:
                if hasattr(mod, 'settings_js'):
                    parts.append(f'// plugin {n}\n' + mod.settings_js())
            except Exception:
                log.exception('plugin %s: its settings', n)
        return Raw('\n;\n'.join(parts).encode('utf-8'), 'application/javascript; charset=utf-8')
    return list(LOADED)
