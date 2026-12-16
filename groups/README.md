# School groups: class photos on white, ready to print big

Learned on 16 Dec 2026 from 8 class photos (Canon R8, 6000x4000, 36 to 58 people each, 8x6 ft prints). The customer asked
for: white background, better tone and faces, the school's own layout from a reference. The owner: "Make sure the face is
bright. There are no visible pimples or line."

It is a tool the agent or an editor runs by hand. It is not part of the customer's five steps, and the app does not call it
(no automatic editing in the app, the owner, 15 Dec 2026).

## Do a job

1. Put the class photos in one folder, named like `GRADE X AMARJA.JPG` (class, then its name: both go on the badge).
2. Add the school's logo (PDF is best, it stays sharp) and `school.json`:

       {"lines": ["First line of the school's name", "SECOND LINE"], "logo": "LOGO.pdf", "year": "2025-26",
        "size_ft": [8, 6], "dpi": 100, "carpet": [124, 30, 35], "shapes": {}}

   Copy names, spelling and the year exactly from the customer's reference. Ask when the year does not match the photos.
3. `python groups/make.py "<folder>" --grid` cuts everybody out (about 4 minutes a photo) and writes
   `.work/<class>_grid1..3.jpg`: the group on magenta with camera pixels on a grid. Look at all three for every photo.
4. Wherever the hall still shows in a gap, zoom (`--zoom x0,y0,x1,y1 ...`, camera pixels), read the outline off the 20 px
   grid and add a shape (below).
5. `python groups/make.py "<folder>"` makes the finished files in `Done 8x6 ft`.
6. `--faces` writes every face of the finished file and a before and after sheet. Look at every face and at the finished
   file at full size, then show the owner. Nobody sends files to the customer without the owner.

## Shapes (school.json, "shapes": {"amarja": [...]}), in camera pixels

- `["all", [x, y], ...]`: hall showing here, take it out.
- `["paint", ...]`: a small bright bit of the hall deep between dark clothes. It takes the dark round it. Taking it out
  instead would leave a white hole in the shape of a letter.
- `["keep", ...]`: the cut-out lost something that belongs (black trousers, the dark space between two people).
- `["seat", ...]`: a red chair seat that dropped out between somebody's knees.
- `["rail", [x, y], ...]`: points along the chairs' front rails, when the red seats or chair legs come out wrong.

## What the recipe does, and why

- Three cut-outs from BiRefNet general: the whole photo (everyone and the chairs), the back rows close up (hair), the seated
  row close up (shoes, saris). One pass at full frame is too soft for an 8 ft print.
- Chairs are found by colour (gold wood, red seats above the rail), never by the cut-out alone: it drops seats and legs.
  Legs are smoothed straight down, so the red carpet does not bite into them. Dark spaces between chairs stay dark.
- Faces: spots healed from that person's own skin, thin lines lifted, shine and rings evened, warmth back in skin the hall light turned grey. Necks, arms and hands get the light the face got. Nothing is
  generated: people must stay exactly themselves. Tilak, bindi, nose pins, moustache and beard stay.
- Light: faces end near 65 on the 0 to 100 scale (`MIDDLE` and `GOAL` in finish.py), halfway from where the camera had them,
  so a bright photo is dimmed and a dark one lifted, and people keep their own complexion. Round one had them at 71 to 81
  with more colour and shine, and the owner said: "excessive brightness. Reduce the face brightness and glow by a bit". The
  school's own reference sits at 56. Measure the reference first, "bright" means clear, never glowing.
- White uniforms end at 88 (`CLOTH` in finish.py). Jasim on round two: "face is ok. uniform is too bright": they were 90 to 96,
  the reference is at 77. Pull down white cloth only (faces, skin, saris and beige trousers stay), bring the checks back, and
  never clip the whites first. 84 was tried and looked like dirty grey shirts on the white background.
- Size: the owner asked for everyone bigger. The group fills 98 percent of the width, or the height up to the header.
  The people are laid over the header, so the logo's white box never trims a tall boy's hair.
- Healing stays inside the face. When it reached the jaw it rubbed out the jawline and left grey smudges.
- A face found with a score under 0.88 is a pair of hands. Leave it alone.
- White above, a red carpet from just behind the back legs of the chairs, soft shadows under shoes, saris and legs.
- The badge, the name and the logo are drawn as vectors. The badge in a WhatsApp reference is about 200 px wide: never
  enlarge it, draw it again.

## Checklist before anyone sees it

Every face: bright, no pimples, no lines, no grey chin, eyes natural, both ears there. Hair edges clean, nothing of the hall
beside a neck or ear, no letters of the banner in the gaps, every chair seat and leg complete, shoes whole, shirt shoulders
not cut. Class name, year and school name match the reference.

## Needs (on the PC that runs it, not in the app's installer)

`pip install onnxruntime pymupdf`, Google Chrome, and BiRefNet general at `~/.rembg/models/birefnet-general/` (or
REDPHOTO_CUTOUT_MODEL). Processor only: DirectML on the RX 6600M gave empty masks. About 2 GB of free memory, one photo at a
time. The face code comes from `archive/ai-editing/engine/retouch.py`, so keep that folder. Never commit a job folder: the
photos are children's.
