"""The staff guide: A4 pages, each item a heading, its click path and one outlined picture (from shots.cjs), drawn as
one picture per page so every PDF viewer shows it the same. python make_guide.py <shots folder> <out.pdf> <version>"""
import os
import sys

from PIL import Image, ImageDraw, ImageFont

SHOTS, OUT, VER = sys.argv[1], sys.argv[2], sys.argv[3]
FONTS = r'C:\BrainNotBraining\ballroom-build-demo\assets\fonts'
F = lambda w, px: ImageFont.truetype(os.path.join(FONTS, f'DMSans-{w}.ttf'), px)
W, H = 2381, 3368                                  # A4 at 288 dpi
M = 170
INK, GREY, RED, LINE = (28, 28, 30), (110, 110, 116), (227, 30, 42), (226, 226, 230)

ITEMS = [
    ('Install', 'RedPhoto Studio Setup ' + VER + '.exe  >  Only for me  >  Next  >  Install', None),
    ('Sign in with the owner PIN', 'The first open shows the PIN  >  type it  >  Sign in', '1 sign in.png'),
    ('The studio folder (back it up)', 'Help  >  Open the studio folder', None),
    ('Switch on your agent', 'Help  >  Sign in to Claude (your agent)', None),
    ('Add the staff, each with their own PIN', 'Settings  >  Staff  >  Add person', '2 staff.png'),
    ('The studio logo for prints', 'Settings  >  Studio logo  >  Add logo', '3 studio logo.png'),
    ('Bill numbers like the bill book', 'Settings  >  Billing  >  Bill prefix, Bill number style', '4 billing.png'),
    ('A camera folder for each station', 'Settings  >  Cameras  >  Camera folder', '5 cameras.png'),
    ('Connect Gemini once', 'Help  >  Connect Gemini  >  paste the key  >  Connect', '6 gemini.png'),
    ('Other computers and the customer screen', 'Settings  >  Connect a computer', '7 connect a computer.png'),
    ('Updates come by themselves', 'Settings  >  Updates and support  >  Restart to update (when one is ready)', '8 updates.png'),
    ('Something not working? Ask for help', 'Support  >  Your agent or Red Dot  >  write what is wrong  >  Send', '9 support.png'),
]


def page():
    im = Image.new('RGB', (W, H), 'white')
    return im, ImageDraw.Draw(im)


pages = []
im, d = page()
d.text((M, M), 'RedPhoto Studio', font=F(500, 120), fill=INK)
d.text((M, M + 175), f'Staff guide  ·  version {VER}', font=F(400, 54), fill=GREY)
d.line([(M, M + 290), (W - M, M + 290)], fill=LINE, width=4)
y = M + 360
for title, path_, shot in ITEMS:
    block = 230 if shot is None else 230 + int((W - 2 * M) * 795 / 1350) + 60
    if y + block > H - M:
        pages.append(im)
        im, d = page()
        y = M
    d.text((M, y), title, font=F(500, 72), fill=INK)
    d.text((M, y + 105), path_, font=F(400, 50), fill=RED if shot is None else GREY)
    y += 200
    if shot:
        pic = Image.open(os.path.join(SHOTS, shot)).convert('RGB')
        pw = W - 2 * M
        pic = pic.resize((pw, int(pic.height * pw / pic.width)), Image.LANCZOS)
        im.paste(pic, (M, y))
        d.rectangle([M - 2, y - 2, M + pw + 1, y + pic.height + 1], outline=LINE, width=3)
        y += pic.height + 30
    y += 60
pages.append(im)
for i, p in enumerate(pages):
    ImageDraw.Draw(p).text((W - M, H - M + 40), f'{i + 1} of {len(pages)}', font=F(400, 40), fill=GREY, anchor='ra')
pages[0].save(OUT, save_all=True, append_images=pages[1:], resolution=288)
print(len(pages), 'pages')
