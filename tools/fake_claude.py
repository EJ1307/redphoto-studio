"""A stand in for Claude in the self test: reads {"count": n} and answers small, fixed nudges.
The mode comes from REDPHOTO_FAKE_MODE or the file fake-mode.txt in the data folder:
limit = answers like a plan limit, bad = answers nonsense, slow = sleeps past the timeout."""
import json
import os
import sys
import time

d = json.loads(sys.stdin.read() or '{}')
mode = os.environ.get('REDPHOTO_FAKE_MODE', '')
try:
    with open(os.path.join(os.environ.get('REDPHOTO_HOME', ''), 'fake-mode.txt'), encoding='utf-8') as f:
        mode = f.read().strip() or mode
except OSError:
    pass
if mode == 'limit':
    print("You've hit your usage limit. resets 11pm")
    sys.exit(1)
if mode == 'bad':
    print('I think these look nice!')
    sys.exit(0)
if mode == 'slow':
    time.sleep(600)
if d.get('chat'):                       # the support chat (app/support.py): a plain answer naming what it was asked
    p = d.get('prompt') or ''
    asked = p.rsplit('=== ', 1)[-1].strip().splitlines()
    saw = 'system check' if '"checks": [{' in p else 'no check'
    print(f"Stand in agent: I read the studio's picture ({saw}). About {' / '.join(asked[1:3])[:160]}")
    sys.exit(0)
rows = []
for i in range(int(d.get('count', 1))):
    rows.append({'n': i + 1, 'exposure': 0.1 if i % 2 else 0.0, 'contrast': 0.05, 'highlights': -0.1, 'shadows': 0.1, 'warmth': 0.02,
                 'tint': 0, 'saturation': 0, 'vibrance': 0.05, 'skin_smooth': 0.15, 'sharpen': 0.2,
                 'flags': ['eyes_closed'] if i == 2 else [], 'note': 'slight lift' if i % 2 else 'looks good'})
print(json.dumps({'photos': rows}))
