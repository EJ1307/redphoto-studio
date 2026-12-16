"""School groups: python groups/make.py "<folder>" [class ...] [--grid | --faces | --zoom x0,y0,x1,y1 ...]
With nothing else it cuts out, retouches and lays out every class photo in the folder. README.md has the steps."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import job

def main(a):
    if not a or not os.path.isdir(a[0]): print(__doc__); return 2
    job.use(a[0]); ph = job.photos(); flags = [x for x in a[1:] if x.startswith('--')]; box = [tuple(map(int, x.split(','))) for x in a[1:] if x.count(',') == 3]; want = [x.lower() for x in a[1:] if not x.startswith('--') and x.count(',') != 3] or list(ph)
    bad = [n for n in want if n not in ph]
    if bad or not ph: print('not in the folder:', ', '.join(bad) or 'no photos', '| classes:', ', '.join(ph)); return 2
    if '--zoom' in flags or '--faces' in flags:
        import check
        for n in want: check.zoom(n, box) if '--zoom' in flags else check.faces(n)
        return 0
    import cutout, header
    for n in want: cutout.make(n)
    if '--grid' in flags:
        import check
        for n in want: check.grid(n)
        return 0
    import finish
    header.make(want)
    for n in want: finish.run(n)
    print('finished files:', job.out()); return 0

if __name__ == '__main__': sys.exit(main(sys.argv[1:]))
