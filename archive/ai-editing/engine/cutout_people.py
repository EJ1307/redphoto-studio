"""The people cut out with BiRefNet (general, lite), run in its own process: python -I cutout_people.py <in.png> <out.png>.
It keeps whole dresses and saris that the isnet cut-out drops, and leaves curtains and stands out (4 Dec 2026, on
the studio's photos). BiRefNet holds on to its memory inside a long running process, so the app starts this script
for each photo (photo.people_mask) and the server's memory stays as it was."""
import sys


def main(src, dst):
    import onnxruntime as ort
    from PIL import Image
    from rembg import new_session, remove
    so = ort.SessionOptions()
    so.enable_cpu_mem_arena = False
    s = new_session('birefnet-general-lite', sess_opts=so)
    im = Image.open(src).convert('RGB')
    remove(im, session=s, only_mask=True).convert('L').save(dst)


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
