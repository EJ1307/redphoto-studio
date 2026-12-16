"""Three cut-outs per photo (BiRefNet general, on the processor): everyone with the chairs, the back rows' hair close up, and shoes, saris
and trousers without the chairs. About 4 minutes a photo. DirectML was tried on the RX 6600M and gives empty masks: leave it."""
import os, time, numpy as np, cv2
import job
MODEL = os.environ.get('REDPHOTO_CUTOUT_MODEL') or os.path.expanduser('~/.rembg/models/birefnet-general/birefnet-general.onnx')
M, S = np.array([.485, .456, .406], np.float32), np.array([.229, .224, .225], np.float32); _s = None

def run(c):
    global _s
    if _s is None:
        import onnxruntime as ort
        so = ort.SessionOptions(); so.enable_cpu_mem_arena = False; so.intra_op_num_threads = max(2, (os.cpu_count() or 8) // 2); _s = ort.InferenceSession(MODEL, so, providers=['CPUExecutionProvider'])
    a = (cv2.resize(c, (1024, 1024), interpolation=cv2.INTER_AREA).astype(np.float32) / 255 - M) / S
    o = _s.run(None, {_s.get_inputs()[0].name: a.transpose(2, 0, 1)[None].astype(np.float32)})[0][0, 0]
    if o.min() < -.01 or o.max() > 1.01: o = 1 / (1 + np.exp(-o))
    return cv2.resize(o.astype(np.float32), (c.shape[1], c.shape[0]), interpolation=cv2.INTER_CUBIC).clip(0, 1)

def steps(a, b, t, ov):
    n = 1 if b - a <= t else int(np.ceil((b - a - t) / (t * (1 - ov)))) + 1; return [a] if n == 1 else [int(round(a + i * (b - a - t) / (n - 1))) for i in range(n)]

def make(n, again=False):
    if os.path.exists(job.work(f'{n}_bot.png')) and not again: return
    t0 = time.time(); im = cv2.cvtColor(cv2.imread(job.path(n)), cv2.COLOR_BGR2RGB); H, W = im.shape[:2]; z = W / 6000
    c = run(im); cv2.imwrite(job.work(f'{n}_c.png'), (c * 255).astype(np.uint8))
    nn, lab, st, _ = cv2.connectedComponentsWithStats((c > .5).astype(np.uint8)); k = 1 + st[1:, 4].argmax(); x, y, w, h = st[k][:4]; m = int(160 * z)
    x0, y0, x1, y1 = max(0, x - m), max(0, y - m), min(W, x + w + m), min(H, y + h + m)
    for tag, tile, yy in (('top', int(2000 * z), y0), ('bot', int(1800 * z), max(0, y1 - int(1800 * z)))):
        acc = np.zeros((H, W), np.float32); wt = np.zeros((H, W), np.float32)
        for xx in steps(x0, x1, tile, .35):
            q = im[yy:min(H, yy + tile), xx:min(W, xx + tile)]; hh, ww = q.shape[:2]; g = np.tile(np.minimum(np.arange(ww) + 1, ww - np.arange(ww)) / ww, (hh, 1)).astype(np.float32) ** 2 + 1e-5
            acc[yy:yy + hh, xx:xx + ww] += run(q) * g; wt[yy:yy + hh, xx:xx + ww] += g
        cv2.imwrite(job.work(f'{n}_{tag}.png'), (acc / np.maximum(wt, 1e-9) * 255 + .5).astype(np.uint8))
    print(n, 'cut out in', round(time.time() - t0), 's', flush=True)
