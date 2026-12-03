"""Checks the real editing agent on this PC: sends test photos to Claude once and shows what it would change.

    python tools/claude_check.py [photo ...]      (default: the four test photos)

Uses this PC's Claude sign in and a throwaway data folder. Writes claude-check.jpg (before / after) next to it.
"""
import glob
import json
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('REDPHOTO_HOME', tempfile.mkdtemp(prefix='redphoto-claude-'))

from app import agent, imaging  # noqa: E402
from app.common import HOME, settings  # noqa: E402


def main():
    paths = sys.argv[1:] or sorted(glob.glob(os.path.join(ROOT, 'tests', 'fixtures', 'photos', '*.jpg')))[:4]
    print('Claude CLI:', agent.claude_cli())
    work = []
    for p in paths:
        small = imaging.load(p, 1024)
        fl = imaging.faces(small)
        auto = imaging.auto_recipe(small, fl)
        work.append((p, small, fl, auto, imaging.apply(small, auto, fl)))
    t = time.time()
    try:
        deltas = agent.review([w[4] for w in work])
    except agent.ClaudeUnavailable as e:
        print('Claude unavailable:', e)
        sys.exit(1)
    print(f'answer in {time.time() - t:.1f} s')
    pairs, labels = [], []
    skin = settings()['editing'].get('skin_smooth_max', 0.2)
    for (p, small, fl, auto, base), d in zip(work, deltas):
        r = imaging.combine(auto, d, skin)
        print(os.path.basename(p), json.dumps({k: d.get(k) for k in imaging.DELTA_KEYS if d.get(k)}), d.get('flags'), '|', d.get('note'))
        pairs.append((small, imaging.apply(small, r, fl)))
        labels.append(f"{os.path.basename(p)}: {d.get('note', '')}")
    out = os.path.join(HOME, 'claude-check.jpg')
    imaging.contact_sheet(pairs, 320, labels).save(out, quality=86)
    print('before / after:', out)
    usage = os.path.join(HOME, 'logs', 'claude-usage.jsonl')
    if os.path.exists(usage):
        print('usage:', open(usage, encoding='utf-8').read().strip().splitlines()[-1])


if __name__ == '__main__':
    main()
