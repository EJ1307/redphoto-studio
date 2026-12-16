"""The top of the picture: the school's logo and name and the gold class badge, all vector, so they stay sharp at 8 ft."""
import html, math, os, subprocess
import job
CHROME = r'C:\Program Files\Google\Chrome\Application\chrome.exe'; esc = html.escape
cx, cy = 692, 720
def leaf(a, r0, ln, wd, dark):
    ca, sa = math.cos(a), math.sin(a); x, y = cx + 440 * ca, cy + 492 * sa; nx, ny = ca * 492, sa * 440; q = math.hypot(nx, ny); nx, ny = nx / q, ny / q; tx, ty = -ny, nx
    p = lambda u, v: f'{x + nx * u + tx * v:.1f},{y + ny * u + ty * v:.1f}'
    return (f'<path d="M{p(-30, -wd)} C{p(ln * .35, -wd * 1.25)} {p(ln * .75, -wd * .55)} {p(ln, 0)} C{p(ln * .75, wd * .55)} {p(ln * .35, wd * 1.25)} {p(-30, wd)} Z" fill="url(#lf{dark})" stroke="#7a4a0c" stroke-width="2.2"/>'
            f'<path d="M{p(0, 0)} Q{p(ln * .5, wd * .18)} {p(ln * .92, 0)}" stroke="#7d4c0e" stroke-width="3" fill="none" opacity=".65"/><path d="M{p(2, -wd * .45)} Q{p(ln * .45, -wd * .5)} {p(ln * .8, -wd * .12)}" stroke="#fff0b8" stroke-width="4" fill="none" opacity=".75"/>')
def svg(name, CLS, YEAR):
    L = ''
    for side in (1, -1):
        for back in (1, 0):
            for i in range(13 if back else 12):
                d = -52 + (i + (.5 if not back else 0)) * 8.9; a = math.radians(d); a = a if side > 0 else math.pi - a
                L += leaf(a, 0, (92 if back else 78) * (1 - .18 * abs(d) / 60), 25 if back else 23, back)
    ribbon = 'M196,1022 C330,1120 520,1226 690,1226 C860,1226 1050,1120 1180,1022 L1246,1250 C1080,1290 900,1420 690,1420 C480,1420 290,1290 128,1250 Z'
    fan = ''
    for k, (dx, h) in enumerate(((0, 0), (46, 14), (88, 34), (126, 62))):
        for s in ((1,) if dx == 0 else (1, -1)): fan += f'<path d="M{690 + s * dx * .42},214 Q{690 + s * dx * .55},{150 + h * .4} {690 + s * dx * 1.05},{88 + h}" stroke="#7a4a0c" stroke-width="5" fill="none" opacity=".8"/><path d="M{696 + s * dx * .42},212 Q{696 + s * dx * .55},{152 + h * .4} {696 + s * dx * 1.05},{94 + h}" stroke="#fff3c0" stroke-width="4.5" fill="none" opacity=".8"/>'
    fit = lambda t, size, w: f'font-size="{size}"' + (f' textLength="{w}" lengthAdjust="spacingAndGlyphs"' if len(t) > 7 else '')
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="20 40 1340 1400" width="1340" height="1400"><defs>
<linearGradient id="g1" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#fffbe0"/><stop offset=".13" stop-color="#f3cf74"/><stop offset=".3" stop-color="#b87816"/><stop offset=".48" stop-color="#f7d98a"/><stop offset=".62" stop-color="#c28424"/><stop offset=".8" stop-color="#8f560f"/><stop offset="1" stop-color="#f0c566"/></linearGradient>
<linearGradient id="g2" x1="1" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#8a520e"/><stop offset=".28" stop-color="#e8b850"/><stop offset=".5" stop-color="#fff2bd"/><stop offset=".7" stop-color="#c98d2c"/><stop offset="1" stop-color="#8a520e"/></linearGradient>
<linearGradient id="g3" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#7b470b"/><stop offset=".5" stop-color="#d79f3b"/><stop offset="1" stop-color="#fff0b4"/></linearGradient>
<linearGradient id="lf0" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#f8dc92"/><stop offset=".55" stop-color="#dba540"/><stop offset="1" stop-color="#a96a14"/></linearGradient>
<linearGradient id="lf1" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#e3b04d"/><stop offset="1" stop-color="#95590f"/></linearGradient>
<linearGradient id="rb" x1="0" x2="1" y1="0" y2="0"><stop offset="0" stop-color="#8a4f0d"/><stop offset=".07" stop-color="#ffeaa8"/><stop offset=".14" stop-color="#a8650f"/><stop offset=".26" stop-color="#e9b95c"/><stop offset=".45" stop-color="#ffe3a0"/><stop offset=".62" stop-color="#d8a041"/><stop offset=".8" stop-color="#ffe19a"/><stop offset=".92" stop-color="#b26f16"/><stop offset="1" stop-color="#e3ae4c"/></linearGradient>
<linearGradient id="tl" x1="0" x2="1"><stop offset="0" stop-color="#c88a2c"/><stop offset=".5" stop-color="#efc46a"/><stop offset="1" stop-color="#7c470a"/></linearGradient><linearGradient id="tr" x1="1" x2="0"><stop offset="0" stop-color="#c88a2c"/><stop offset=".5" stop-color="#efc46a"/><stop offset="1" stop-color="#7c470a"/></linearGradient>
<radialGradient id="cr" cx=".5" cy=".9" r=".95"><stop offset="0" stop-color="#fff0b4"/><stop offset=".45" stop-color="#e0ab45"/><stop offset="1" stop-color="#9a5d10"/></radialGradient>
<linearGradient id="fc" x1="0" x2="1" y2="1"><stop offset="0" stop-color="#ffffff"/><stop offset="1" stop-color="#ececef"/></linearGradient>
<filter id="sh" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="9"/></filter><path id="arc" d="M262,1262 C420,1318 560,1372 692,1372 C830,1372 965,1318 1122,1258"/></defs>
{L}
<path d="M108,968 C170,990 240,985 330,976 L360,1150 C280,1140 200,1135 150,1133 C110,1110 72,1088 42,1066 C80,1060 102,1048 124,1040 Z" fill="url(#tl)" stroke="#7a4a0c" stroke-width="3"/>
<path d="M1268,968 C1206,990 1136,985 1046,976 L1016,1150 C1096,1140 1176,1135 1226,1133 C1268,1110 1302,1088 1330,1066 C1294,1060 1272,1048 1252,1040 Z" fill="url(#tr)" stroke="#7a4a0c" stroke-width="3"/>
<path d="M196,1022 C260,1000 330,1040 380,1080 L420,1150 C330,1110 260,1070 196,1022 Z M1180,1022 C1116,1000 1046,1040 996,1080 L956,1150 C1046,1110 1116,1070 1180,1022 Z" fill="#6d3d08"/>
<path d="M462,250 C448,206 474,178 516,184 C500,128 548,94 604,112 C640,124 668,96 690,62 C712,96 740,124 776,112 C832,94 880,128 864,184 C906,178 932,206 916,250 C860,232 780,214 690,214 C600,214 520,232 462,250 Z" fill="url(#cr)" stroke="#7a4a0c" stroke-width="5"/>{fan}
<g fill="none" stroke-linecap="round"><path d="M530,182 Q546,128 604,136 M552,196 Q570,152 622,160 M850,182 Q834,128 776,136 M828,196 Q810,152 758,160 M482,238 Q476,206 512,204 M898,238 Q904,206 868,204" stroke="#fff3c0" stroke-width="7" opacity=".85"/><path d="M540,190 Q556,140 610,147 M840,190 Q824,140 770,147 M490,240 Q486,214 516,212 M890,240 Q894,214 864,212" stroke="#7a4a0c" stroke-width="4" opacity=".7"/></g>
<ellipse cx="{cx}" cy="{cy}" rx="449" ry="505" fill="url(#g1)" stroke="#6f410a" stroke-width="4"/><ellipse cx="{cx}" cy="{cy - 1}" rx="432" ry="488" fill="none" stroke="url(#g2)" stroke-width="20"/><ellipse cx="{cx}" cy="{cy - 4}" rx="404" ry="460" fill="url(#g2)" stroke="#8a5410" stroke-width="3"/>
<ellipse cx="{cx}" cy="{cy - 10}" rx="386" ry="444" fill="url(#g3)" stroke="#6f410a" stroke-width="3"/><ellipse cx="{cx}" cy="{cy - 15}" rx="371" ry="431" fill="url(#g1)"/><ellipse cx="{cx}" cy="{cy - 19}" rx="360" ry="421" fill="url(#fc)" stroke="#7a4a0c" stroke-width="5"/>
<ellipse cx="{cx}" cy="{cy}" rx="436" ry="492" fill="none" stroke="#fffdf0" stroke-width="13" stroke-linecap="round" opacity=".85" pathLength="100" stroke-dasharray="15 85" stroke-dashoffset="-52"/><ellipse cx="{cx}" cy="{cy}" rx="436" ry="492" fill="none" stroke="#fff6cf" stroke-width="9" stroke-linecap="round" opacity=".6" pathLength="100" stroke-dasharray="11 89" stroke-dashoffset="-4"/>
<path d="M300,1105 C430,1180 560,1236 690,1236 C820,1236 950,1180 1080,1105" stroke="#3d2103" stroke-width="22" fill="none" opacity=".45" filter="url(#sh)"/>
<path d="M128,1250 L196,1022 L222,1040 L160,1262 C150,1260 140,1256 128,1250 Z M1246,1250 L1180,1022 L1154,1040 L1214,1262 C1226,1260 1236,1256 1246,1250 Z" fill="#8a4f0d"/>
<path d="{ribbon}" fill="url(#rb)" stroke="#7a4a0c" stroke-width="4"/><path d="M214,1046 C350,1140 530,1240 690,1240 C850,1240 1030,1140 1164,1046" stroke="#fff4c6" stroke-width="6" fill="none" opacity=".8"/><path d="M150,1240 C310,1282 490,1404 690,1404 C890,1404 1060,1282 1226,1240" stroke="#8a5410" stroke-width="6" fill="none" opacity=".6"/>
<g fill="#4f3a7d" text-anchor="middle" font-family="REB"><text x="692" y="585" font-size="104" textLength="440" lengthAdjust="spacingAndGlyphs">CLASS</text><text x="692" y="752" font-size="112">{CLS}</text></g>
<text x="692" y="902" text-anchor="middle" fill="#4f3a7d" font-family="FH" {fit(name, 112, 540 if len(name) > 9 else 500)}>{esc(name)}</text>
<text font-family="REB" font-size="122" fill="#56562f" stroke="#e9e2b4" stroke-width="9" paint-order="stroke" letter-spacing="6"><textPath href="#arc" startOffset="50%" text-anchor="middle">{YEAR}</textPath></text></svg>'''
def shot(page, out, w, h):
    f = job.work('t.html'); open(f, 'w', encoding='utf8').write(f'<!doctype html><meta charset=utf8><style>@font-face{{font-family:REB;src:url(file:///C:/Windows/Fonts/ROCKEB.TTF)}}@font-face{{font-family:FH;src:url(file:///C:/Windows/Fonts/FRAHV.TTF)}}*{{margin:0}}body{{width:{w}px;height:{h}px;overflow:hidden}}svg{{display:block}}</style>' + page)
    subprocess.run([CHROME, '--headless=new', '--disable-gpu', '--hide-scrollbars', '--default-background-color=00000000', f'--window-size={w},{h}', f'--screenshot={job.work(out)}', 'file:///' + f.replace('\\', '/')], capture_output=True, timeout=90)
def make(names):
    """The class badges, the school's name and its logo as pictures with a clear background."""
    ph = job.photos(); L = [esc(t) for t in job.conf['lines'][:2]]
    for n in names: shot(svg(ph[n][2], ph[n][1], job.conf['year']), f'badge_{n}.png', 1340, 1400)
    if L:
        t = 'font-family="Times New Roman" font-weight="700" fill="#0b2a1a" lengthAdjust="spacingAndGlyphs"'; a = f'<text x="140" y="262" font-size="262" textLength="4720" {t}>{L[0]}</text>'; b = f'<text x="30" y="602" font-size="270" textLength="4930" {t}>{L[1]}</text>' if len(L) > 1 else ''
        shot(f'<svg xmlns="http://www.w3.org/2000/svg" width="5000" height="720" viewBox="0 0 5000 720">{a}{b}</svg>', 'head.png', 5000, 720)
    lg = job.conf['logo'] and os.path.join(job.dir, job.conf['logo'])
    if lg and lg.lower().endswith('.pdf'):
        import pymupdf
        p = pymupdf.open(lg)[0]; z = 1260 / p.rect.width; p.get_pixmap(matrix=pymupdf.Matrix(z, z), alpha=False).save(job.work('logo.png'))
    elif lg:
        from PIL import Image
        Image.open(lg).convert('RGBA').save(job.work('logo.png'))
