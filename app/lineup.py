"""Before and after that can really be compared (16 Dec 2026, the owner: "why is the before and after so shit? ... you
have to show them"): the editor crops, levels and moves the frame, so the camera's whole photo beside the finished one
showed the person small on the left and big on the right. Here the camera's photo is cropped to the editor's own frame:
the same person, the same size, in the same place, and only the editing differs.

make(before, after, out) writes the camera's photo in the finished photo's frame, or returns False when the two cannot
be lined up (then the screen shows the whole photo). The matching (OpenCV) runs as this file's own small process, so a
crash inside OpenCV never stops the studio (see facefind.py)."""
import logging
import os
import subprocess
import sys
import tempfile

log = logging.getLogger('redphoto.lineup')
EDGE = 2000          # the pictures the screen shows, sharp on a big TV
FROM = 3600          # the camera's photo is read at this size: enough for a crop to half the frame, and quick
OUTSIDE = 0.05       # the editor's frame may run this far past the camera's photo (a painted edge), no further


def make(before, after, out):
    """before: the camera's photo (path), after: the finished photo's preview (path)."""
    from PIL import Image
    from . import imaging
    try:
        with tempfile.TemporaryDirectory() as d:
            b, a, w = os.path.join(d, 'b.bmp'), os.path.join(d, 'a.bmp'), os.path.join(d, 'w.bmp')
            src = imaging.load(before)
            if max(src.size) > FROM:
                src = src.resize([round(v * FROM / max(src.size)) for v in src.size], Image.BILINEAR, reducing_gap=1.5)
            src.save(b)
            with Image.open(after) as im:
                im.convert('RGB').save(a)
            flags = 0x08000000 if os.name == 'nt' else 0     # no console window
            r = subprocess.run([sys.executable, os.path.abspath(__file__), b, a, w], stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, timeout=90, creationflags=flags)
            if r.returncode != 0 or not os.path.exists(w):
                log.info('before and after not lined up (%s): the whole photo shows', (r.stdout or r.stderr or str(r.returncode)).strip()[-200:])
                return False
            with Image.open(w) as im:
                imaging.save_jpeg(im.convert('RGB'), out, quality=88)
        return True
    except Exception as e:
        log.warning('before and after not lined up: %s; the whole photo shows', e)
        return False


def _work(before, after, out):
    import cv2
    import numpy as np
    b, a = cv2.imread(before), cv2.imread(after)

    def small(im, edge=1000):
        k = min(1.0, edge / max(im.shape[:2]))
        g = cv2.cvtColor(cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else im, cv2.COLOR_BGR2GRAY)
        return cv2.createCLAHE(2.0, (8, 8)).apply(g), k      # the editor changes the light: match on the shapes
    (gb, kb), (ga, ka) = small(b), small(a)
    sift = cv2.SIFT_create(3000)
    (pb, db), (pa, da) = sift.detectAndCompute(gb, None), sift.detectAndCompute(ga, None)
    if db is None or da is None or len(pb) < 20 or len(pa) < 20:
        return 'too little to match'
    good = [m for m, n in (x for x in cv2.BFMatcher().knnMatch(db, da, k=2) if len(x) == 2) if m.distance < 0.75 * n.distance]
    if len(good) < 20:
        return f'{len(good)} matches'
    src = np.float32([pb[m.queryIdx].pt for m in good]) / kb
    dst = np.float32([pa[m.trainIdx].pt for m in good]) / ka
    H, W = a.shape[:2]
    M, inl = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=max(W, H) / 350, maxIters=8000, confidence=0.999)
    n = int(inl.sum()) if inl is not None else 0
    if M is None or n < 20 or n < 0.25 * len(good):
        return f'{n} of {len(good)} matches agree'
    size = float(np.hypot(M[0, 0], M[1, 0])) * max(b.shape[:2]) / max(W, H)
    turn = abs(float(np.degrees(np.arctan2(M[1, 0], M[0, 0]))))
    if not 0.9 < size < 6 or turn > 20:
        return f'size {size:.2f}, turn {turn:.1f}'
    back = cv2.invertAffineTransform(M)
    c = (np.float32([[0, 0], [W, 0], [0, H], [W, H]]) @ back[:, :2].T + back[:, 2]) / [b.shape[1], b.shape[0]]
    if c.min() < -OUTSIDE or c.max() > 1 + OUTSIDE:
        return f'the new frame runs past the photo ({c.min():.2f} to {c.max():.2f})'
    k = float(np.hypot(M[0, 0], M[1, 0]))
    if k < 0.7:                                              # shrinking a lot: soften first, or hair and cloth shimmer
        b = cv2.GaussianBlur(b, (0, 0), 0.45 / k)
    cv2.imwrite(out, cv2.warpAffine(b, M, (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE))
    print(f'{n} of {len(good)} agree, size {size:.2f}, turn {turn:.2f}')
    return ''


if __name__ == '__main__':
    why = _work(*sys.argv[1:4])
    if why:
        print(why)
        sys.exit(3)
