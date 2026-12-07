"""The face finder's own process (see facefind.py): reads a header line {w, h, thr} and w*h*3 bytes (BGR), answers one
JSON line {rows} or {error}. A crash here ends only this process."""
import json
import sys

import cv2
import numpy as np


def main():
    model = sys.argv[1]
    inp, out = sys.stdin.buffer, sys.stdout.buffer
    nets = {}
    while True:
        line = inp.readline()
        if not line:
            return
        d = json.loads(line)
        w, h, thr = int(d['w']), int(d['h']), float(d['thr'])
        buf = inp.read(w * h * 3)
        try:
            a = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
            net = nets.get(thr)
            if net is None:
                net = nets[thr] = cv2.FaceDetectorYN.create(model, '', (w, h), thr, 0.3, 50)
            net.setInputSize((w, h))
            _, res = net.detect(a)
            rows = [] if res is None else np.asarray(res, np.float32).reshape(-1, 15).tolist()
            out.write((json.dumps({'rows': rows}) + '\n').encode())
        except Exception as e:
            out.write((json.dumps({'error': str(e)[:300]}) + '\n').encode())
        out.flush()


if __name__ == '__main__':
    main()
