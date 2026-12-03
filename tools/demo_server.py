"""Starts RedPhoto Studio on a demo data folder with the Claude stand in (for trying the screens and for screenshots).
Demo PINs: owner 2468, manager Sunil 654321, cashier Asha 1111, photographer Ravi 2222, editor Meena 3333.

    python tools/demo_server.py --home <folder> [--port 8461] [--seed] [--real-claude]

--seed fills it with demo customers at every step (needs the test photos in tests/fixtures/photos).
--real-claude edits with the real Claude on this PC instead of the stand in (spends this PC's Claude plan).
"""
import argparse
import os
import shutil
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _draw_spots(src, dest):
    import random
    sys.path.insert(0, ROOT)
    from PIL import Image, ImageDraw, ImageFilter
    from app import imaging
    im = imaging.load(src, 3000)
    f = imaging.faces(im)[0]
    W, H = im.size
    lay = Image.new('RGBA', im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    random.seed(3)
    ed = abs(f['eyes'][1][0] - f['eyes'][0][0]) * W
    for _ in range(24):
        while True:
            x = (f['x'] + random.uniform(0.15, 0.85) * f['w']) * W
            y = (f['y'] + random.uniform(0.05, 0.95) * f['h']) * H
            if all(((x - e[0] * W) ** 2 + (y - e[1] * H) ** 2) ** 0.5 > ed * 0.35 for e in f['eyes']) and abs(y - (f['y'] + f['h'] * 0.8) * H) > ed * 0.25:
                break
        rr = random.uniform(0.03, 0.055) * ed
        d.ellipse([x - rr, y - rr, x + rr, y + rr], fill=(190, 60, 55, 140))
    lay = lay.filter(ImageFilter.GaussianBlur(ed * 0.012))
    Image.alpha_composite(im.convert('RGBA'), lay).convert('RGB').save(dest, quality=92)


def seed(base, home):
    import requests
    s = requests.Session()
    for _ in range(100):
        try:
            if s.get(base + '/api/rev', timeout=1).ok:
                break
        except Exception:
            time.sleep(0.3)
    s.post(base + '/api/login', json={'pin': '2468'})
    s.post(base + '/api/device', json={'name': 'Owner laptop', 'home': ''})
    for name, roles, pin in [('Sunil', ['manager'], '654321'), ('Asha', ['cashier'], '1111'), ('Ravi', ['photographer'], '2222'), ('Meena', ['editor'], '3333')]:
        s.post(base + '/api/staff', json={'name': name, 'roles': roles, 'pin': pin})
    k = s.get(base + '/api/me').json()['stations'][0]['screen'].split('k=')[1]
    hot = os.path.join(home, 'camera')
    fx = os.path.join(ROOT, 'tests', 'fixtures', 'photos')

    def customer(name, phone, mail, photos):
        r = s.post(base + '/api/sessions', json={'station': 1, 'name': name, 'phone': phone, 'email': mail}).json()
        for p in photos:
            shutil.copyfile(os.path.join(fx, p), os.path.join(hot, f'{name}_{p}'))
        while len(s.get(base + f'/api/screen?s=1&k={k}').json()['photos']) < len(photos):
            time.sleep(0.5)
        return r

    def order(pkg, n, pay=None, approve=False):
        scr = s.get(base + f'/api/screen?s=1&k={k}').json()
        for p in scr['photos'][:n]:
            s.post(base + '/api/screen/pick', json={'s': 1, 'k': k, 'photo_id': p['id'], 'picked': True})
        oid = s.post(base + '/api/screen/order', json={'s': 1, 'k': k, 'package_id': pkg}).json()['order_id']
        if pay:
            s.post(base + f'/api/orders/{oid}/bill', json={})
            s.post(base + f'/api/orders/{oid}/pay', json={'method': pay})
            while s.get(base + f'/api/orders/{oid}').json()['status'] != 'review':
                time.sleep(0.5)
            if approve:
                s.post(base + f'/api/orders/{oid}/approve', json={})
                while s.get(base + f'/api/orders/{oid}').json()['status'] != 'ready':
                    time.sleep(0.5)
        return oid

    customer('Neha Kapoor', '98450 11223', 'neha@example.com', ['IMG_0007.jpg', 'IMG_0005.jpg'])
    order('digital', 2, 'upi', approve=True)
    customer('Sameer Khan', '99001 22334', 'sameer@example.com', ['IMG_0004.jpg', 'IMG_0001.jpg', 'IMG_0006.jpg'])
    order('classic', 3, 'cash')
    customer('Ritu Sharma', '98111 22233', '', ['IMG_0003.jpg', 'IMG_0002.jpg'])
    order('family', 2)
    pimpled = os.path.join(home, 'pooja-spots.jpg')       # a test face with pimples drawn on, for the retouch panel
    _draw_spots(os.path.join(fx, 'IMG_0008.jpg'), pimpled)
    r = s.post(base + '/api/sessions', json={'station': 1, 'name': 'Pooja Nair', 'phone': '98470 55667', 'email': ''}).json()
    shutil.copyfile(pimpled, os.path.join(hot, 'Pooja_passport.jpg'))
    while len(s.get(base + f'/api/screen?s=1&k={k}').json()['photos']) < 1:
        time.sleep(0.5)
    order('passport', 1, 'upi')
    customer('Ananya Rao', '98765 43210', 'ananya@example.com', ['IMG_0008.jpg', 'IMG_0002.jpg', 'IMG_0007.jpg', 'IMG_0005.jpg', 'IMG_0003.jpg', 'IMG_0006.jpg'])
    scr = s.get(base + f'/api/screen?s=1&k={k}').json()
    for p in scr['photos'][:3]:
        s.post(base + '/api/screen/pick', json={'s': 1, 'k': k, 'photo_id': p['id'], 'picked': True})
    print('demo data ready', flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--home', required=True)
    ap.add_argument('--port', type=int, default=8461)
    ap.add_argument('--seed', action='store_true')
    ap.add_argument('--real-claude', action='store_true')
    a = ap.parse_args()
    os.makedirs(os.path.join(a.home, 'camera'), exist_ok=True)
    env = dict(os.environ, REDPHOTO_HOME=a.home, REDPHOTO_FAKE_CLAUDE=os.path.join(ROOT, 'tools', 'fake_claude.py'),
               REDPHOTO_PIN='2468', REDPHOTO_TEST='1', PYTHONIOENCODING='utf-8')
    if a.real_claude:
        env.pop('REDPHOTO_FAKE_CLAUDE')
    sf = os.path.join(a.home, 'settings.json')
    if not os.path.exists(sf):
        import json
        json.dump({'studio': {'name': 'Lumen Portrait Studio', 'phone': '+91 98000 00000', 'address': 'MG Road, Bengaluru'},
                   'billing': {'tax_rate': 18, 'upi_id': 'lumenstudio@upi', 'upi_name': 'Lumen Portrait Studio'},
                   'stations': [{'id': 1, 'name': 'Studio 1', 'hot_folder': os.path.join(a.home, 'camera')}],
                   'printing': {'mode': 'folder'}}, open(sf, 'w', encoding='utf-8'), indent=2)
    p = subprocess.Popen([sys.executable, os.path.join(ROOT, 'server.py'), '--port', str(a.port)], env=env, cwd=ROOT)
    if a.seed:
        threading.Thread(target=seed, args=(f'http://127.0.0.1:{a.port}', a.home), daemon=True).start()
    try:
        p.wait()
    except KeyboardInterrupt:
        p.terminate()


if __name__ == '__main__':
    main()
