"""The bridge from end to end, on a copy of Paramount's folders made on this PC (reached as a network path, like their
server), Red Photo running as usual beside it, and a stand-in editor saving the way theirs do. Nothing real is touched.
    python bridge/test_bridge.py"""
import json, os, re, shutil, subprocess, sys, tempfile, time
import requests
from PIL import Image
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
FAILS = []
def ok(name, v, x=''):
    print(('PASS  ' if v else 'FAIL  ') + name + (f'  ({x})' if x != '' else ''), flush=True)
    if not v: FAILS.append(name)
T = tempfile.mkdtemp(prefix='bridge-test-'); M = os.path.join(T, 'PMTDC'); H = os.path.join(T, 'redphoto'); D = os.path.join(T, 'bridge')
UNC = '\\\\localhost\\' + M[0] + '$' + M[2:]
ST = os.path.join(M, 'Studio'); SS = os.path.join(ST, 'STUDIO SITTING'); D2X = os.path.join(ST, 'D2X'); PR = os.path.join(SS, 'print')
for d in (os.path.join(D2X, '15-12-2026   not selected'), PR, os.path.join(SS, '1  back', '01-12-2026'), H): os.makedirs(d, exist_ok=True)
pic = lambda p, c=(200, 180, 170), size=(900, 1350): Image.new('RGB', size, c).save(p, quality=85)
mm = time.strftime('%m') + time.strftime('%y')
for n in (778, 779, 780): pic(os.path.join(ST, f'MG{mm}{n}            9000000001.jpg'))
pic(os.path.join(SS, '1  back', '01-12-2026', f'MG{mm}790  5x7.jpg'))
pic(os.path.join(D2X, 'SHP_9970.JPG')); pic(os.path.join(D2X, '15-12-2026   not selected', 'SHP_9800.JPG'))
with open(os.path.join(H, 'settings.json'), 'w') as f: json.dump({'printing': {'mode': 'folder'}}, f)
srv = subprocess.Popen([sys.executable, 'server.py', '--port', '8494', '--host', '127.0.0.1'], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
                       env={**os.environ, 'REDPHOTO_HOME': H, 'REDPHOTO_PIN': '2468', 'REDPHOTO_FAKE_CLAUDE': 'off', 'REDPHOTO_NO_TRACK': '1', 'PYTHONIOENCODING': 'utf-8'})
B = 'http://127.0.0.1:8494'
try:
    for _ in range(100):
        try: requests.get(B + '/api/rev', timeout=1); break
        except Exception: time.sleep(.2)
    cfg = {'enabled': True, 'redphoto_home': H, 'data': D, 'write_to_their_folders': True, 'prefix': 'MG',
           'their': {'camera': UNC + r'\Studio\D2X', 'studio': UNC + r'\Studio', 'sitting': UNC + r'\Studio\STUDIO SITTING', 'print': UNC + r'\Studio\STUDIO SITTING\print'},
           'imagebank': {'enabled': False}}
    import bridge
    b = bridge.Bridge(cfg)
    def rounds(until, secs=40):
        t = time.time()
        while time.time() - t < secs:
            b.round()
            if until(): return True
            time.sleep(.7)
        return False
    b.round()
    ok('shots already there when the bridge starts are not taken', not os.listdir(b.rp_folder('camera')) if os.path.isdir(b.rp_folder('camera')) else True)
    s = requests.Session(); s.post(B + '/api/login', json={'pin': '2468'})
    k = re.search(r'k=([^&]+)', requests.get(B + '/', allow_redirects=False).headers['Location']).group(1)
    sp = lambda u, body: requests.post(B + u, json={'s': '1', 'k': k, **body})
    r = sp('/api/screen/start', {'name': 'Example', 'phone': '98470 00000'}); ok('customer starts on the screen', r.ok, r.text[:60])
    sess = r.json()['id']
    s.post(B + f'/api/sessions/{sess}', json={'dob': '1990-12-17'})       # the date of birth, as the desk enters it
    time.sleep(1.2)
    F = os.path.join('C:\\', 'BrainNotBraining', 'paramount-demo-video', 'src')
    for name, src in (('SHP_9976.JPG', 'MG1226214_before.jpg'), ('SHP_9977.JPG', 'MG1226215_before.jpg')):
        shutil.copyfile(os.path.join(F, src), os.path.join(D2X, name))
    pic(os.path.join(D2X, '17-12-2026   not selected', 'SHP_9001.JPG')) if os.makedirs(os.path.join(D2X, '17-12-2026   not selected'), exist_ok=True) is None else None
    got = rounds(lambda: len(requests.get(B + f'/api/screen?s=1&k={k}').json()['photos']) >= 2)
    scr = requests.get(B + f'/api/screen?s=1&k={k}').json(); time.sleep(2); b.round(); scr = requests.get(B + f'/api/screen?s=1&k={k}').json()
    ok('1 camera: new shots in D2X reach the customer screen, old and moved ones do not', got and sorted(p['name'] for p in scr['photos']) == ['SHP_9976.JPG', 'SHP_9977.JPG'], [p['name'] for p in scr['photos']])
    for p in scr['photos']: sp('/api/screen/pick', {'photo_id': p['id'], 'picked': True})
    o = sp('/api/screen/order', {'package_id': 'classic'}).json(); sp('/api/screen/paid', {'method': 'cash'})
    rounds(lambda: len([f for f in os.listdir(ST) if f.startswith(f'MG{mm}79')]) >= 2)
    mine = sorted(f for f in os.listdir(ST) if re.match(rf'MG{mm}79[1-9]', f))
    ok('2 each paid photo into Studio with the next numbers after their highest (790), date of birth and phone', mine == [f'MG{mm}791  17121990  9847000000.jpg', f'MG{mm}792  17121990  9847000000.jpg'], mine)
    pic(os.path.join(ST, f'MG{mm}793            9995551234.jpg'))                     # the desk numbers one by hand meanwhile
    shutil.copyfile(os.path.join(F, 'MG1226214_after.jpg'), os.path.join(SS, f'MG{mm}791  17121990  5x7.jpg'))
    rounds(lambda: False, 5)
    ok('3 one edit back: the customer still waits for the other', s.get(B + f"/api/orders/{o['order_id']}").json()['status'] == 'editing')
    os.makedirs(os.path.join(SS, '16-12-26'), exist_ok=True)
    shutil.copyfile(os.path.join(F, 'MG1226215_after.jpg'), os.path.join(SS, '16-12-26', f'MG{mm}792       4x6     01.jpg'))
    rounds(lambda: s.get(B + f"/api/orders/{o['order_id']}").json()['status'] == 'review', 60)
    scr = requests.get(B + f'/api/screen?s=1&k={k}').json()
    ok('3 both edits come back by their number (even with the size, even in a subfolder): before and after on the screen',
       scr['order']['status'] == 'review' and len(scr['order']['edits']) == 2 and all(e['before'] for e in scr['order']['edits']), scr['order']['status'])
    sp('/api/screen/approve', {})
    rounds(lambda: len(os.listdir(PR)) >= 2, 90)
    pr = sorted(os.listdir(PR))
    ok('4 the prints go to their print folder as <bill>  <size>  <n>', len(pr) == 2 and all(re.fullmatch(r'RP\d{4}-\d{4}  6x4  [12]\.jpg', f) for f in pr), pr)
    with Image.open(os.path.join(PR, pr[0])) as im: ok('4 the print file is the finished print (300 dpi, 6x4)', im.info.get('dpi', (0,))[0] >= 299 and max(im.size) >= 1700, (im.size, im.info.get('dpi')))
    sp('/api/screen/done', {})
    r = sp('/api/screen/start', {'name': 'Second', 'phone': '9847000001'}); time.sleep(1.2)
    shutil.copyfile(os.path.join(F, 'MG1226214_before.jpg'), os.path.join(D2X, 'SHP_9978.JPG'))
    rounds(lambda: bool(requests.get(B + f'/api/screen?s=1&k={k}').json()['photos']))
    scr = requests.get(B + f'/api/screen?s=1&k={k}').json()
    sp('/api/screen/pick', {'photo_id': scr['photos'][0]['id'], 'picked': True}); sp('/api/screen/order', {'package_id': 'classic'}); sp('/api/screen/paid', {'method': 'cash'})
    rounds(lambda: any(f.startswith(f'MG{mm}794') for f in os.listdir(ST)))
    ok('2 the next customer goes on after the number the desk used by hand; no date of birth: left out', [f for f in os.listdir(ST) if f.startswith(f'MG{mm}794')] == [f'MG{mm}794  9847000001.jpg'])
    ok('nothing else is written in their Studio folder', sorted(f for f in os.listdir(ST) if not f.startswith('MG')) == ['D2X', 'STUDIO SITTING'])
    st = b.status(); ok('status counts what it did', st['jobs'] == 3 and st['edits_back'] == 2 and st['prints'] == 2 and st['camera_copied'] == 3, st)
    # watching mode: nothing written on their side, everything shown in would-write
    cfg2 = dict(cfg, data=os.path.join(T, 'bridge-watch'), write_to_their_folders=False)
    w = bridge.Bridge(cfg2); before = sorted(os.listdir(ST))
    r = sp('/api/screen/done', {}); r = sp('/api/screen/start', {'name': 'Third', 'phone': '9847000002'})
    for p in requests.get(B + f'/api/screen?s=1&k={k}').json()['photos']: pass
    shutil.copyfile(os.path.join(F, 'MG1226215_before.jpg'), os.path.join(D2X, 'SHP_9979.JPG'))
    t = time.time()
    while time.time() - t < 40 and not requests.get(B + f'/api/screen?s=1&k={k}').json()['photos']:
        b.round(); time.sleep(.7)
    scr = requests.get(B + f'/api/screen?s=1&k={k}').json()
    sp('/api/screen/pick', {'photo_id': scr['photos'][0]['id'], 'picked': True}); sp('/api/screen/order', {'package_id': 'classic'}); sp('/api/screen/paid', {'method': 'cash'})
    t = time.time()
    while time.time() - t < 30:
        w.round(); time.sleep(.7)
        if w.status()['jobs']: break
    ww = [os.path.join(dp, f) for dp, _, fs in os.walk(os.path.join(cfg2['data'], 'would-write')) for f in fs]
    ok('watching mode: their folders unchanged, the write shown in would-write instead', sorted(os.listdir(ST)) == before and len(ww) == 1 and f'MG{mm}795' in ww[0], [os.path.basename(x) for x in ww])
finally:
    srv.terminate()
log = os.path.join(H, 'logs', 'redphoto-studio.log')
errs = [l for l in open(log, encoding='utf-8') if ' ERROR ' in l] if os.path.exists(log) else []
ok('no errors in Red Photo\'s log', not errs, errs[:2])
print(f'\n{"ALL PASSED" if not FAILS else str(len(FAILS)) + " FAILED"}  (test folder {T})')
sys.exit(1 if FAILS else 0)
