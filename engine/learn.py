"""The feedback learner: the look keeps learning from the studio's own work.

- Every photo staff finish in Photoshop and upload (Edits > Needs Photoshop > upload) is kept as a pair: the camera
  photo and the studio's edit, lined up pixel for pixel (add_pair).
- Every choice staff make on an edit (Less, Studio look, More, Original, Photoshop) is noted by the server.
- train() refits the person colour table (the skin counts most, clothes and hair less) (config/look-person.json is the start) on all pairs, starting from the table
  in use, and tests it on customers it did not learn from. The new table is used only when it is closer to the
  studio's own edits on those photos and no customer comes out worse; every version is kept, so it can go back.
- Staff choices move the strength per kind of photo a step at a time (often More: stronger; often Less: lighter).

Everything it keeps lives in data/learning (never in the repo):
  pairs/<id>.npz + <id>.json    the lined-up pair at 1600 px, the person mask, and who, what kind, when
  tables/<stamp>.json            every table that was used, newest last
  look-person.json, strength.json, report.json, choices.jsonl (written by the server)

python editor/learn.py seed "<folder with Before and After folders>" <data folder>   (adds a set of pairs, then trains)
"""
import glob
import json
import os
import re
import shutil
import sys
import time

import hashlib

import cv2
import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
BASE_TABLE = os.path.join(HERE, '..', 'config', 'look-person.json')
N_LONG = 1600
MIN_PAIRS = 3                # pairs from at least this many customers before a table is tried
GAIN = 0.02                  # the new table must be at least 2 percent closer to the studio on unseen customers
                             # (the score: skin, plus clothes and hair at REST_WEIGHT)
MOST = 0.6                   # and most unseen customers must come out closer (the studio's editors differ: one
                             # hardly edits at all, so 'every customer closer' can never be asked)


def ldir(data):
    d = os.path.join(data, 'learning')
    os.makedirs(os.path.join(d, 'pairs'), exist_ok=True)
    os.makedirs(os.path.join(d, 'tables'), exist_ok=True)
    return d


def _load(path):
    from . import photo
    im = photo.load(path, N_LONG)
    return np.asarray(im.convert('RGB'))


def _align(B, A):
    """Warps the camera photo B into the frame of the studio's edit A (it is often cropped or turned a little)."""
    sift = cv2.SIFT_create(6000)
    gb, ga = cv2.cvtColor(B, cv2.COLOR_RGB2GRAY), cv2.cvtColor(A, cv2.COLOR_RGB2GRAY)
    kb, db = sift.detectAndCompute(gb, None)
    ka, da = sift.detectAndCompute(ga, None)
    if db is None or da is None or len(kb) < 20 or len(ka) < 20:
        return None
    good = [x for x, y in cv2.BFMatcher().knnMatch(db, da, k=2) if x.distance < 0.7 * y.distance]
    if len(good) < 30:
        return None
    src = np.float32([kb[g.queryIdx].pt for g in good])
    dst = np.float32([ka[g.trainIdx].pt for g in good])
    M, inl = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=2.0, maxIters=5000)
    if M is None or inl is None or inl.sum() < 25:
        return None
    Bw = cv2.warpAffine(B, M, (A.shape[1], A.shape[0]), flags=cv2.INTER_LINEAR)
    valid = cv2.warpAffine(np.full(B.shape[:2], 255, np.uint8), M, (A.shape[1], A.shape[0]), flags=cv2.INTER_NEAREST) > 0
    return Bw, cv2.erode(valid.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0, int(inl.sum())


def skin_mask(A, person):
    """All the skin in the studio's edit A (uint8): pixels of the people close to a face's own skin colour."""
    from . import photo
    H, W = A.shape[:2]
    lab = cv2.cvtColor(A.astype(np.float32) / 255.0, cv2.COLOR_RGB2LAB)
    skin = np.zeros((H, W), bool)
    for f in photo.faces(Image.fromarray(A))[:16]:
        x, y, w, h = f['x'] * W, f['y'] * H, f['w'] * W, f['h'] * H
        roi = lab[int(y + h * .45):int(y + h * .75), int(x + w * .2):int(x + w * .8)]
        if roi.size == 0:
            continue
        mL, mA, mB = (float(np.median(roi[..., i])) for i in range(3))
        t = np.exp(-(((lab[..., 1] - mA) / 9.0) ** 2 + ((lab[..., 2] - mB) / 11.0) ** 2))
        skin |= (t > 0.5) & (lab[..., 0] > mL * 0.45) & (lab[..., 0] < min(100, mL * 1.6))
    return skin & person


def add_pair(data, camera, studio, meta):
    """Keeps one pair (camera photo, the studio's finished edit). meta: bill, customer, kind, by. Returns a note."""
    from . import photo
    d = ldir(data)
    B, A = _load(camera), _load(studio)
    al = _align(B, A)
    if al is None:
        return {'ok': False, 'why': 'the two pictures could not be lined up'}
    Bw, valid, matches = al
    person, _ = photo.person_mask(Image.fromarray(A))
    pid = time.strftime('%Y%m%d-%H%M%S') + '-' + re.sub(r'[^\w]', '', str(meta.get('bill', '')))[:20]
    np.savez_compressed(os.path.join(d, 'pairs', pid + '.npz'), before=Bw, after=A, valid=valid, person=(person > 0.5),
                        skin=skin_mask(A, person > 0.5))
    meta = dict(meta, id=pid, at=time.strftime('%Y-%m-%dT%H:%M:%S'), matches=matches, used=False)
    json.dump(meta, open(os.path.join(d, 'pairs', pid + '.json'), 'w', encoding='utf-8'), indent=1)
    return {'ok': True, 'id': pid, 'matches': matches}


# ---------------------------------------------------------------- the table fit (smooth 3D lookup, least squares)
N = 17


def _weights(rgb):
    g = np.clip(rgb, 0, 1) * (N - 1)
    i0 = np.minimum(np.floor(g).astype(np.int64), N - 2)
    f = g - i0
    idx, w = [], []
    for dz in (0, 1):
        for dy in (0, 1):
            for dx in (0, 1):
                idx.append((i0[:, 0] + dx) * N * N + (i0[:, 1] + dy) * N + (i0[:, 2] + dz))
                w.append((f[:, 0] if dx else 1 - f[:, 0]) * (f[:, 1] if dy else 1 - f[:, 1]) * (f[:, 2] if dz else 1 - f[:, 2]))
    return np.stack(idx, 1), np.stack(w, 1)


_LAP = None


def _laplacian():
    import scipy.sparse as sp
    rows, cols, vals, r = [], [], [], 0
    node = lambda q: q[0] * N * N + q[1] * N + q[2]
    for ax in range(3):
        for a in range(N):
            for b in range(N):
                for c in range(1, N - 1):
                    p = [a, b, c] if ax == 2 else ([a, c, b] if ax == 1 else [c, a, b])
                    m1, p1 = list(p), list(p)
                    m1[ax] -= 1
                    p1[ax] += 1
                    for q, v in ((m1, 1.0), (p, -2.0), (p1, 1.0)):
                        rows.append(r); cols.append(node(q)); vals.append(v)
                    r += 1
    return sp.csr_matrix((vals, (rows, cols)), shape=(r, N ** 3))


def fit(src, dst, start, smooth=2.0, keep=90.0, wts=None):
    """src, dst (M, 3) in 0..1; start: the table in use (N*N*N, 3). keep: how many samples' worth each point of the
    table holds on to the start (few new pairs move it a little, many move it more)."""
    import scipy.sparse as sp
    import scipy.sparse.linalg as spl
    global _LAP
    if _LAP is None:
        _LAP = _laplacian()
    M = len(src)
    idx, w = _weights(src)
    sw = np.ones(M) if wts is None else wts
    A = sp.csr_matrix(((w * np.sqrt(sw)[:, None]).ravel(), (np.repeat(np.arange(M), 8), idx.ravel())), shape=(M, N ** 3))
    scale = M / N ** 3
    AtA = (A.T @ A) + smooth * scale * (_LAP.T @ _LAP) + keep * sp.identity(N ** 3)
    solve = spl.factorized(AtA.tocsc())
    out = np.zeros((N ** 3, 3))
    for c in range(3):
        out[:, c] = solve(A.T @ (dst[:, c] * np.sqrt(sw)) + keep * start[:, c])
    return out


def apply(table, rgb):
    idx, w = _weights(rgb.reshape(-1, 3))
    return np.clip((table[idx] * w[..., None]).sum(1), 0, 1).reshape(rgb.shape).astype(np.float32)


def _table_file(path):
    t = json.load(open(path, encoding='utf-8'))
    return np.asarray(t['table'], np.float64).reshape(-1, 3), t


def current(data):
    p = os.path.join(ldir(data), 'look-person.json')
    return _table_file(p if os.path.exists(p) else BASE_TABLE)


def _pairs(data):
    d = ldir(data)
    out = []
    for j in sorted(glob.glob(os.path.join(d, 'pairs', '*.json'))):
        meta = json.load(open(j, encoding='utf-8'))
        z = np.load(j[:-5] + '.npz')
        B, A, V = z['before'].astype(np.float32) / 255, z['after'].astype(np.float32) / 255, z['valid'].copy()
        H, W = V.shape
        V[int(H * 0.9):, int(W * 0.8):] = False                      # the logo corner
        dd = (A - B).mean(2)
        ok = np.abs(dd - cv2.medianBlur(dd.astype(np.float32), 5)) < 0.03   # not retouched spots or cleaned bits
        m = z['person'] & V & ok
        if m.sum() < 2000:
            continue
        sk = (z['skin'] if 'skin' in z.files else skin_mask(z['after'], z['person'])) & m
        out.append(dict(meta=meta, B=B, A=A, m=m, skin=sk, rest=m & ~sk, who=str(meta.get('customer') or meta.get('bill') or meta['id'])))
    return out


REST_WEIGHT = 0.35      # clothes and hair count less: the studio's editors mostly leave them, the skin is the look


def _samples(ps, rng, n_skin=40000, n_rest=25000):
    s, d, w = [], [], []
    for p in ps:
        for m, n, wt in ((p['skin'], n_skin, 1.0), (p['rest'], n_rest, REST_WEIGHT)):
            ys, xs = np.nonzero(m)
            if len(ys) == 0:
                continue
            k = rng.choice(len(ys), min(n, len(ys)), replace=False)
            s.append(p['B'][ys[k], xs[k]]); d.append(p['A'][ys[k], xs[k]]); w.append(np.full(len(k), wt))
    return np.concatenate(s), np.concatenate(d), np.concatenate(w)


def _dE(p, table):
    """How far the table's result is from the studio's own edit: on the skin, and on the rest of the people."""
    lab = lambda x: cv2.cvtColor(x.astype(np.float32), cv2.COLOR_RGB2LAB)
    lo, la = lab(apply(table, p['B'])), lab(p['A'])
    e = lambda m: float(np.linalg.norm(lo[m] - la[m], axis=1).mean()) if m.sum() > 200 else float('nan')
    return e(p['skin']), e(p['rest'])


def train(data, force=False):
    """Refits the table on every pair kept. Returns the report (also saved as report.json)."""
    d = ldir(data)
    ps = _pairs(data)
    start, meta = current(data)
    who = sorted({p['who'] for p in ps})
    rep = {'at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'pairs': len(ps), 'customers': len(who), 'adopted': False}
    if len(who) < MIN_PAIRS:
        rep['why'] = f'needs edits from at least {MIN_PAIRS} customers, has {len(who)}'
        json.dump(rep, open(os.path.join(d, 'report.json'), 'w', encoding='utf-8'), indent=1)
        return rep
    rng = np.random.default_rng(7)
    rows = []
    for g in who:                                                  # tested on customers it did not learn from
        test = [p for p in ps if p['who'] == g]
        trainset = [p for p in ps if p['who'] != g]
        s_, d_, w_ = _samples(trainset, rng)
        t_new = fit(s_, d_, start, wts=w_)
        for p in test:
            (sn, rn), (sw, rw) = _dE(p, start), _dE(p, t_new)
            rows.append({'pair': p['meta']['id'], 'customer': g, 'skin_now': round(sn, 3), 'skin_new': round(sw, 3), 'rest_now': round(rn, 3), 'rest_new': round(rw, 3)})
    mean = lambda k: float(np.nanmean([r[k] for r in rows]))
    now, new, rest_now, rest_new = mean('skin_now'), mean('skin_new'), mean('rest_now'), mean('rest_new')
    score = lambda r, k: r['skin_' + k] + REST_WEIGHT * (r['rest_' + k] if r['rest_' + k] == r['rest_' + k] else 0)
    s_now, s_new = float(np.mean([score(r, 'now') for r in rows])), float(np.mean([score(r, 'new') for r in rows]))
    per = {}
    for r in rows:
        per.setdefault(r['customer'], []).append(score(r, 'new') - score(r, 'now'))
    better = float(np.mean([np.mean(v) < 0 for v in per.values()]))
    rep.update({'dE_now': round(now, 3), 'dE_new': round(new, 3), 'rest_now': round(rest_now, 3), 'rest_new': round(rest_new, 3),
                'score_now': round(s_now, 3), 'score_new': round(s_new, 3), 'customers_closer': round(better, 2), 'rows': rows})
    if force or (s_new <= s_now * (1 - GAIN) and better >= MOST):
        s_, d_, w_ = _samples(ps, rng)
        t_all = fit(s_, d_, start, wts=w_)
        stamp = time.strftime('%Y%m%d-%H%M%S')
        prev = os.path.join(d, 'look-person.json')
        if os.path.exists(prev):
            shutil.copyfile(prev, os.path.join(d, 'tables', f'{stamp}-before.json'))
        out = {'_about': f'Learned {rep["at"]} from {len(ps)} of the studio\'s own edits ({len(who)} customers), starting from the table in use. On customers it did not learn from: dE {now:.2f} before, {new:.2f} now.',
               'size': N, 'table': [[round(float(v), 4) for v in row] for row in t_all]}
        json.dump(out, open(prev, 'w', encoding='utf-8'), separators=(',', ':'))
        shutil.copyfile(prev, os.path.join(d, 'tables', f'{stamp}.json'))
        rep['adopted'] = True
        for p in ps:
            jp = os.path.join(d, 'pairs', p['meta']['id'] + '.json')
            m = json.load(open(jp, encoding='utf-8'))
            m['used'] = True
            json.dump(m, open(jp, 'w', encoding='utf-8'), indent=1)
    else:
        rep['why'] = 'not closer to the studio on unseen customers (skin, or clothes and hair), kept the table in use'
    rep['strength'] = learn_strength(data)
    json.dump(rep, open(os.path.join(d, 'report.json'), 'w', encoding='utf-8'), indent=1)
    return rep


def undo(data):
    """Goes back to the table used before the last one learned (or to the one that came with the editor)."""
    d = ldir(data)
    cur = os.path.join(d, 'look-person.json')
    befores = sorted(glob.glob(os.path.join(d, 'tables', '*-before.json')))
    if befores:
        shutil.copyfile(befores[-1], cur)
        os.remove(befores[-1])
        return {'ok': True, 'now': 'the previous learned table'}
    if os.path.exists(cur):
        os.remove(cur)
    return {'ok': True, 'now': 'the table that came with the editor'}


def learn_strength(data, last=200, need=20, step=0.1):
    """Staff choices per kind of photo: often More, the look gets a step stronger; often Less or Original, a step
    lighter (between 0.5 and 1.5 times)."""
    d = ldir(data)
    path = os.path.join(d, 'choices.jsonl')
    sp = os.path.join(d, 'strength.json')
    cur = json.load(open(sp, encoding='utf-8')) if os.path.exists(sp) else {}
    if not os.path.exists(path):
        return cur
    lines = [json.loads(x) for x in open(path, encoding='utf-8').read().splitlines()[-last:] if x.strip()]
    for kind in ('portrait', 'group', 'passport'):
        ch = [x['action'] for x in lines if x.get('kind') == kind and x.get('action') in ('auto', 'less', 'more', 'original')]
        if len(ch) < need:
            continue
        score = (ch.count('more') - ch.count('less') - ch.count('original')) / len(ch)
        f = float(cur.get(kind, 1.0))
        if score > 0.25:
            f = min(1.5, f + step)
        elif score < -0.25:
            f = max(0.5, f - step)
        cur[kind] = round(f, 2)
    json.dump(cur, open(sp, 'w', encoding='utf-8'), indent=1)
    return cur


def seed(folder, data):
    """Adds a folder of the studio's before/after examples (Before and After folders, matched by bill number)."""
    added = []
    for cat in sorted(os.listdir(folder)):
        bdir, adir = os.path.join(folder, cat, 'Before'), os.path.join(folder, cat, 'After')
        if not (os.path.isdir(bdir) and os.path.isdir(adir)):
            continue
        key = lambda p: (re.match(r'(MG\d+)', os.path.basename(p)) or [None, None])[1]
        bef = {key(p): p for p in glob.glob(os.path.join(bdir, '*')) if key(p)}
        for a in sorted(glob.glob(os.path.join(adir, '*'))):
            k = key(a)
            if not k or k not in bef:
                continue
            parts = os.path.basename(a).rsplit('.', 1)[0].split()
            who = hashlib.sha256((parts[1] if len(parts) > 1 else k).encode()).hexdigest()[:10]   # never the phone itself
            r = add_pair(data, bef[k], a, {'bill': k, 'customer': who, 'kind': cat.lower(), 'by': 'seed', 'editor': parts[-1] if len(parts) > 2 else ''})
            added.append((k, r.get('ok')))
            print(k, r, flush=True)
    return added


if __name__ == '__main__':
    sys.path.insert(0, os.path.dirname(HERE))
    from editor import learn as L                                  # so the package's relative imports work
    if len(sys.argv) >= 4 and sys.argv[1] == 'seed':
        L.seed(sys.argv[2], sys.argv[3])
        print(json.dumps({k: v for k, v in L.train(sys.argv[3]).items() if k != 'rows'}, indent=1))
    elif len(sys.argv) >= 3 and sys.argv[1] == 'train':
        print(json.dumps({k: v for k, v in L.train(sys.argv[2]).items() if k != 'rows'}, indent=1))
    else:
        print(__doc__)
