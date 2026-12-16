"""What the agent looks at before a file goes out (all in <folder>/.work).
grid: the cut-out on magenta with camera pixels on a grid, to find hall left in the gaps and read off shapes.
zoom: camera crops with a 20 px grid, shadows lifted.  faces: every face of the finished file, and before/after pairs."""
import json, cv2, numpy as np
import job, mask as C, faces as F

def grid(n):
    im = cv2.imread(job.path(n)); a, _ = C.alpha(cv2.cvtColor(im, cv2.COLOR_BGR2RGB), n, {}); H, W = im.shape[:2]; o = (im * a[..., None] + np.array([255, 0, 255]) * (1 - a[..., None])).astype(np.uint8)
    for v in range(0, W, 200):
        cv2.line(o, (v, 0), (v, H), (255, 160, 0), 2); cv2.line(o, (0, v), (W, v), (255, 160, 0), 2)
        for p, c, t in [((v + 6, y + 30), (0, 255, 255), v) for y in range(0, H, 600)] + [((x, v - 6), (0, 255, 0), v) for x in range(100, W, 800)]: cv2.putText(o, str(t), p, 0, 1., (0, 0, 0), 6); cv2.putText(o, str(t), p, 0, 1., c, 2)
    ys, xs = np.where(a > .5); x0, x1, y0, y1 = max(0, xs.min() - 40), xs.max() + 40, max(0, ys.min() - 40), ys.max() + 40; mx = (x0 + x1) // 2; t = y0 + int((y1 - y0) * .62)
    cv2.imwrite(job.work(f'{n}_grid1.jpg'), o[y0:t, x0:mx + 60], [1, 85]); cv2.imwrite(job.work(f'{n}_grid2.jpg'), o[y0:t, mx - 60:x1], [1, 85]); cv2.imwrite(job.work(f'{n}_grid3.jpg'), cv2.resize(o[t - 80:y1, x0:x1], None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA), [1, 88])

def zoom(n, boxes, s=4):
    im = cv2.imread(job.path(n)); r = []
    for x0, y0, x1, y1 in boxes:
        m = cv2.resize(im[y0:y1, x0:x1], None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC); m = (np.power(m / 255., .72) * 250).astype(np.uint8)
        for v in range((x0 // 20 + 1) * 20, x1, 20): X = int((v - x0) * s); cv2.line(m, (X, 0), (X, m.shape[0]), (255, 160, 0), 1); cv2.putText(m, str(v), (X + 1, 12), 0, .42, (0, 0, 255), 1)
        for v in range((y0 // 20 + 1) * 20, y1, 20): Y = int((v - y0) * s); cv2.line(m, (0, Y), (m.shape[1], Y), (255, 160, 0), 1); cv2.putText(m, str(v), (1, Y - 2), 0, .42, (0, 150, 0), 1)
        r.append(m)
    h = max(x.shape[0] for x in r); cv2.imwrite(job.work(f'{n}_zoom.jpg'), np.hstack([cv2.copyMakeBorder(x, 0, h - x.shape[0], 0, 12, cv2.BORDER_CONSTANT, value=(255, 0, 255)) for x in r]), [1, 92])

def faces(n):
    import glob, os
    o = cv2.imread(job.path(n)); m = cv2.imread(glob.glob(glob.escape(job.out(os.path.splitext(job.photos()[n][0])[0])) + ' *.jpg')[0]); j = json.load(open(job.work(f'{n}.json'))); k = j['k']; H, W = o.shape[:2]; S = 300
    fl = sorted((f for f in F.find(o[..., ::-1].copy()) if f['score'] > .88), key=lambda f: (round(f['y'] * 11), f['x'])); pr = []
    for f in fl:
        cx, cy, w = int((f['x'] + f['w'] / 2) * W), int((f['y'] + f['h'] * .48) * H), int(max(f['w'] * W, f['h'] * H * .78) * .86); x0, y0 = max(0, cx - w), max(0, cy - w); a, b, q = int((x0 - j['x0']) * k + j['px']), int((y0 - j['y0']) * k + j['py']), int(2 * w * k)
        pr.append((cv2.resize(o[y0:y0 + 2 * w, x0:x0 + 2 * w], (S, S), interpolation=cv2.INTER_CUBIC), cv2.resize(m[max(0, b):b + q, max(0, a):a + q], (S, S), interpolation=cv2.INTER_AREA)))
    al = [b for a, b in pr]; al += [np.full((S, S, 3), 255, np.uint8)] * (-len(al) % 10); cv2.imwrite(job.work(f'{n}_faces.jpg'), cv2.resize(np.vstack([np.hstack(al[r:r + 10]) for r in range(0, len(al), 10)]), None, fx=.72, fy=.72, interpolation=cv2.INTER_AREA), [1, 90])
    if len(pr) >= 12: pk = [pr[i] for i in np.linspace(0, len(pr) - 1, 12).round().astype(int)]; cv2.imwrite(job.work(f'{n}_before_after.jpg'), np.vstack([np.hstack([np.hstack([a, b, np.full((S, 10, 3), 255, np.uint8)]) for a, b in pk[r:r + 3]]) for r in range(0, 12, 3)]), [1, 92])
