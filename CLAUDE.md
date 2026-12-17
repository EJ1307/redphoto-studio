# Paramount Studios (the RedPhoto Studio code): notes for Claude

Rule: install everything in CLAUDE-INSTALL.md first.

15 Dec 2026, the owner: no automatic editing any more. Paramount's own editors edit every photo in Photoshop and the
app organises and moves the files on the studio network. The flow: the customer types name, WhatsApp, email and ID on
their own screen; the camera's photos (1 Camera, or a pen drive pasted there, or the Photos computer) show at once;
they pick, choose the frame (package) and pay; app/editors.py copies the photos into 2 To edit\<bill name> with
ORDER.txt; the editor saves into 3 Edited\<same folder> (same file name best; any name taken in order); the customer
sees before and after side by side and presses Proceed; it prints (copies in 4 Print\<bill>), sends WhatsApp and
email ("Thank you for choosing Paramount Studios") and saves the customer and the finished photos in 5 Bank\<number
name>. The shared folder is Settings, Studio folders (default C:\Paramount Studios on the installed main computer,
<data>\Studio folders for a test copy); share it on the network by hand. The old automatic editor (engine/, the
studio look, Gemini, the learner) is in archive/ai-editing and not packed; app/studio.py is a stand-in with the same
names. The window, screens and shortcut say Paramount Studios; the app's internal name (RedPhoto Studio: its folders,
productName, updates) is unchanged so updates keep working. Brand colour Paramount orange #d2541f.

16 Dec 2026, the owner: before and after must really be compared. app/lineup.py (its own process) crops the camera's
photo to the editor's frame (SIFT match), so the person is the same size in the same place; when it cannot, the whole
photo shows. The customer screen (a touch TV at the studio) shows one photo at a time, both pictures equal and as big
as fits, upright or wide; touching one fills the screen and Before and After swap in place. WhatsApp says only "Thank
you for choosing Paramount!" (no bill number, no name; the Cloud API template has a fixed body). No curves: app.css
sets every radius to 0. The studio's folders have their own names:
Settings, Studio folders (editors.choose, /api/folders/choose) points each job at any folder, local or \\PC\share, live,
open orders included; settings folders.edit/edited/print/bank, the camera is station 1's hot_folder, folders.customer is
the name pattern of each bill's folder. Learned in the test: one folder reached as C:\ and as \\PC\ must count as one
(editors._key, by the drive's own identity), folders once used stay out of the camera's look (folders.past), and the
editor's file is found in the bill's folder, in any folder with the bill number in its name, or loose by file name.
Studio: about 10 PCs on a LAN, 1 touchscreen, 1 cashier, the rest editing PCs that need no install.
17 Dec 2026, for the setup day: app/move.py moves the whole studio to another main computer (Settings, Move to another
PC: a one time code on the old one, the new one fetches a zip over the LAN, checks it, turns every stored path, and it
goes in at the next start, server.py move.land(); what was there is kept in before-move-<date>, any trouble puts it all
back). web/js/keys.js is the on screen keyboard (touch anywhere; on /screen also a mouse click until a real key is
typed, since some touch TVs say they are a mouse). An editor takes a bill ("I'll take this", orders.taken_by, and a TAKEN
by note in the bill's folder). desktop/main.cjs: the main computer's address can be typed when the search finds nothing,
and a joined computer fills the screen on /screen. tools/lan: check-lan.ps1 lists the LAN's PCs and shares (looks only),
and a .cmd that adds the firewall rule for port 8460. Their own photo bank is to be integrated, not built (unseen yet).
Paramount's own way (17 Dec 2026, read from their server PMTDC \\192.168.10.100 on the setup day, nothing there changed;
the owner: "do not change the folders for now but analyse them and understand and integrate"): settings folders.style
'paramount' (Settings, Studio folders, "Use Paramount's own folders", editors.preset_paramount): the camera folder is
Studio\D2X, top level only (stations[].top_only: the date folders inside hold old shots), photos to edit = Studio,
finished = Studio\STUDIO SITTING, print = STUDIO SITTING\print. Each chosen photo gets its own job number (edits.photo_no,
editors.next_job_no: MG + month + two digit year + running number, after the highest already in their folders, since
the desk also numbers by hand) and is copied to Studio as "MG1226781  <ddmmyyyy>  <phone>.jpg" (no bill folders, no
ORDER.txt, no TAKEN note). The editor's file is any picture in STUDIO SITTING (and its recent subfolders) with that number
in its name, newest first. Prints go loose as "<bill>  <size>  <n>.jpg". The watcher skips a file whose creation time is
over 30 minutes old (moved in from an older folder). The customer screen asks the date of birth (optional, sessions.dob).
Not switched on at the studio yet. Tested on a copy of their layout (scratch their.py); never written to their server.
No PIN on the studio's other computers (17 Dec 2026, the owner: "remove the pin system from secondary systems"): a
computer that Admin has given a job (Settings, Computers in the studio) opens that job's screens with no PIN
(staff.by_job, JOB_AREAS: cashier, editor, photos, pickup); Admin still needs the admin password, and the admin password
on such a computer opens Admin as the owner. Every page tells the main computer it is there (common.js announce), so a
new computer shows in Admin at once and moves to its screen the moment it gets a job. bridge/ is the Paramount bridge
add-on (README there; not running at the studio yet; another session built a second one in C:\BrainNotBraining\paramount-bridge
with the Image Bank part, the owner decides which is kept). bridge/live_pull_edits.py: the live test helper used on
17 Dec (reads their STUDIO SITTING, copies an open order's MG numbered edit into Red Photo's finished folder).


Plugins (18 Dec 2026, the owner: "none of the old code is changed add as an additional plugin or feature"): `plugins/`,
one folder each, started by plugins.start(stop) from server.py only when the folder is there; each may give routes(),
start(stop) and settings_js() (its own Settings section through /api/plugins/settings.js and window.RP_PLUGIN_SECTIONS).
Nothing in app/ calls a plugin. `plugins/imagebank` (README there) sends each accepted edit to Paramount's Image Bank
and makes it the profile photo; off by default, practice run on by default; tested only on the stand-in
(tools/paramount_lab/imagebank_check.py). Keep the Image Bank part of bridge/ and C:\BrainNotBraining\paramount-bridge off.

School class photos (big prints, white background, the school's layout): `groups/`, run by hand by the agent, never by the
app. Read `groups/README.md` before any school or large group job: it holds the steps, the shapes and the checklist learned
on the owner's first 8 class photos (16 Dec 2026).

A local app for a walk in photo studio: camera hot folder > customer screen > cashier > editing agent > printer >
WhatsApp and email > pickup. Python 3.12 standard library web server, SQLite, plain HTML and JS screens. No build step.

## Layout

- `server.py`: starts the watcher, two job runners (edit; print + deliver), housekeeping (daily backup, retention)
  and the web server (port 8460, all interfaces).
- `app/common.py`: paths (HOME = %USERPROFILE%\RedPhotoStudio or REDPHOTO_HOME), settings with defaults, secrets,
  staff PIN and cookie, the database (one connection, RLock, WAL), counters, events.
- `app/staff.py`: people (own PIN, roles owner, manager, photographer, cashier, editor; AREAS per role, checked on every
  route by `area=` in web.py) and computers (device cookie sfd, sign in cookie sf bound to that computer, heartbeat,
  "open on" other computers). `staff.current` holds who is acting, so `event()` and the *_by columns record it.
- `app/watcher.py`: steps 1 and 2. One hot folder per station; a file is imported once its size is stable for two
  polls; RAW is skipped when a JPEG twin exists; files older than 30 minutes at start are ignored.
- `app/web.py`: every endpoint. `/screen` and `/api/screen*` and `/media/s/...` need no PIN but need the station's
  screen key (`k`, in secrets.json) and only reach the station's active customer. Everything else needs the staff cookie.
- `app/billing.py`: prices, bill numbers (Settings, Billing: year-month RP2611-0007 or month-year MG1126117, the running
  number from 1 each month, inside a transaction; or the number typed from the bill book, used once only), bill PDF with
  photo thumbnails, UPI QR, void and refund, end of day report.
- `app/jobs.py`: the state machine after payment. Order statuses: picked, billed, paid, editing, review, printing,
  sending, ready, given, void. Jobs: edit, print, deliver; retried 3 times; resume() on start puts running jobs back
  and turns prints that were "sending" into "unknown", which wait for staff (never print twice by itself).
- `app/imaging.py`: loading (EXIF turn, ICC to sRGB, RAW), the automatic edit (white balance from grey areas,
  levels, exposure only from faces, never from the backdrop), the slider recipe applied through lookup tables,
  face aware crops, passport crop and sheet, print files at the printer's dpi.
- `app/retouch.py`: face retouch inside each found face, on a skin mask from that person's own skin colour (works for
  every skin tone): pimples and red spots (median background + connected components + inpaint + grain), dark marks
  only when asked, redness, under eyes, shine, teeth, eyes, red eye, bilateral skin smoothing, the spot brush
  (recipe `spots` [[x, y, r]]), and straighten (level eyes, trim turned corners). imaging.render() runs it all.
- `app/studio.py` + `engine/` + `config/look.json`, `config/look-person.json`: the studio look (Settings, Editing, Edit
  style "studio", the default), moved in from Red Dot's Emerald build for Paramount Photographers on 3 Dec 2026. The
  engine (engine/look.py) crops like the studio's editors when worth it, cleans the backdrop (engine/backdrop.py: black
  studio, flags, stands, rails, cables, the floor's end, folds, creases; PhotoCraft fills from engine/vendor/photocraft),
  lets your agent look it over and check every repair (engine/eyes.py, Claude through the Claude Code command line),
  and once the owner connects Gemini (engine/gemini.py, Settings, Gemini; key in secrets.json as geminiKey, never sent
  to a browser) lets Gemini change the background only (4 Dec 2026, the user: "use Gemini just to change the
  background, nothing else", "Face should be 100% exact"). The pink way (5 Dec, the user: "aside from the people, make
  the entire background pink and then add the new background"; BG['method'] 'pink', look.json gemini.bg_method
  'whole' for the old way): look.edit cuts the people out with BiRefNet general lite (photo.people_mask, its own
  process, engine/cutout_people.py; isnet dropped half a blue dress and kept a curtain strip), gemini.background sends
  the people as shot on flat pink with PINK_PROMPT (no glow round the people, only a little darker at the edges,
  never extend anyone, a plain dark stool under a pink seat), blend paints out thin pink lines along the outline and
  refuses a picture with pink left away from the people, clamps a light rim beside the people (halo), and lifts
  edges darker than 0.85 of the backdrop beside the people (the studio's own edits keep the far backdrop about as
  bright; capped at 1.6x). A strip Gemini's frame misses that is under 2 percent wide is carried on from its own
  edge (painting it with backdrop.fill took 9 minutes). The keep way (6 Dec, the default, BG['method'] 'keep'; the
  user: "learn to edit photos properly also make sure its perfect", judged on the Drive's Before and After pairs):
  the studio's editors keep their own cloth, so gemini.keep_mask keeps the clean cloth joined to the people exactly as
  shot and sends only the junk as pink: the boxes your agent lists in gemini.junk_boxes, the finder's gear and lines
  (backdrop.find.thin), and anything brighter than the lit cloth beside the people that runs to the frame's edge or
  has a hard outline. The finder's black studio and the off-colour rule count only when the agent cannot answer (326:
  they took the unlit half of the cloth and a background light's blue glow, both kept by the studio). The agent's
  keep boxes (chairs, stools, props) stay whatever the finders say (599's stool legs were taken for stand poles).
  Nothing to take away: not sent (gemini.CLEAN), look.edit keeps the cloth as shot. KEEP_PROMPT asks Gemini to carry
  the cloth on; pink it leaves is sent again with what it painted (gemini.refill). blend takes the camera's pixels
  inside the kept cloth, seam_match carries their difference out across the seam, and tame brings Gemini's fill to
  the cloth's own light and cloud strength, both measured on cloth only, never a kept chair (1092: lighter smoky
  clouds where a softbox stood; 1051: a chair's red-brown leaked in as a block). Where the cloth round the pink is
  plain (cloud strength under KEEP['flat']; 1226's clouded cloth is well above) and in every narrow strip of pink
  (KEEP['thin']: a stand's leg, a floor's edge) tame gives the pink the cloth's own light, filled in from all round
  (gemini._pushpull), and the camera's own grain instead of Gemini's picture (326: Gemini drew a carpet in a plain
  near-black corner and a faint copy of a head's glow; 856: a faint copy of a red sari on the carpet), and
  KEEP_PROMPT forbids new floors. Right beside the kept cloth the fill takes that cloth's own light, fading to the
  broad light over KEEP['seam_carry'] (1226: a bar taken off the cloth left a straight line), and Gemini's grain is
  never stronger than the camera's cloth nearby (gemini._fine_var). keep_weight never fades towards the people (326: Gemini's cloth showed
  as a dark ring round a bald head). Then eyes.look cleans leftovers and soften_cloth runs. The whole way: gemini.background sends the whole photo (2K
  on a Pro model) with BG_PROMPT. Both then line Gemini's picture up with the camera's on the people (SIFT, similarity, scale 0.7 to 1.6, turn
  up to 3 degrees, 40 matches), takes only the backdrop from it (alpha 1 minus the blurred cut-out; the core of the
  people and every face's skin inside the cut-out are forced to the camera's own pixels and checked equal, else it
  is not used), brings
  Gemini's backdrop to the camera's tone in a ring of cloth beside the people (the studio's darkness; a light new
  backdrop showed every hair gap as a halo), moves the soft edge's old backdrop to the new one (smooth_bg), gives
  thin pieces of Gemini's own people beside ours (an ear or curl it drew a little off) our backdrop instead, tops up
  the grain, and your agent checks the background with a close-up of the biggest head (bg_check, up to 2 tries); when
  it fails the photo gets our own clean-up below. photo.people_only scales its keep mask up smoothly (a stepped one
  cut the soft edge into blocks). Config look.json gemini.background. Then it puts the person's colour and tone through the table learned
  from the studio's pairs, retouches faces and centres the people the studio's way (backdrop.centre_shift + shift:
  the 3:2 frame moves up to 6 percent and the strip past the camera's edge is painted; not beside a cut-off body;
  measured 4 Dec on their 97 new pairs, where few photos are cropped and none are trimmed narrower). Level (staff, the
  Agent screen; studio.turn) turns a tilted photo and look.edit paints the corners (`holes`). No tilt finder: lines and
  face rolls were tried on the 112 pairs and could not tell. Colour: the table from 15 pairs was checked on the 97 new
  ones (skin dE camera 6.26, ours 4.79; a refit on all 111 was no closer), so it stays. Its picture is the edit's `base`
  (edits.auto.look/base/mode/people); staff nudges and the Retouch panel go on top of it. Less, Studio look, More and
  Original run it again in the background (jobs.WORKING); Needs Photoshop holds the order until the studio's own JPEG
  is uploaded (/api/orders/N/photoshop), which is used as it is and kept for the learner (engine/learn.py, HOME/learning,
  hourly from server.py housekeeping, Settings, Learning). Passports: engine/passport.py (white, levelled, 8 on a 6x4,
  digital 413x531, 600x600, 354x472 in the export). The studio logo (HOME/brand/logo.png, Settings) goes bottom right
  on prints and digital copies, never on passports. The engine's data folder is HOME (REDPHOTO_ENGINE_DATA): eyes cache
  HOME/eyes. Off switches: REDPHOTO_EYES=0, REDPHOTO_GEMINI=0, and the stand in for Claude turns both off.
- File names (Settings, Editing, Digital file names; jobs.file_name): 'bill' gives RP2611-0007_01, 'studio' gives the
  studio's own (bill[-nn] [DOB on passports] phone editor-code). staff.code (Settings, Staff) or the initials;
  orders.approved_code is set when edits are approved; sessions.dob from the Desk's customer details.
- `app/agent.py`: one headless Claude call per order (`claude -p`, stream-json input with the photos inline, no
  tools, trimmed system prompt). Claude returns only slider nudges, flags and a note; it never chooses crops. Any
  failure (limit, timeout, signed out, bad JSON) falls back to the automatic edit.
- `app/printing.py` + `tools/print_image.ps1`: Windows spooler (System.Drawing), hot folder, or save only.
- `app/delivery.py`: SMTP email (photos shrunk to fit one email), WhatsApp Cloud API template per photo, wa.me link.
- `web/`: one page per screen; `js/common.js` has the API helper and the change watcher (polls /api/rev).
- `desktop/`: the one-file installer, RedPhoto Studio (Electron window; `build-bundle.mjs` gathers the app, Python 3.12
  with only the app's packages, the cut-out model, PhotoCraft and Claude Code; the studio's data lives in
  `%APPDATA%\RedPhoto Studio\data`, never in the install folder; the server stops when the app is gone,
  REDPHOTO_PARENT_PID). `npm run pack:win` there. Never let the data folder, a logo or customer photos into the bundle.
- Updates and the tracker (6 Dec 2026, the user: "auto update", "if I press update, the app should automatically
  update", "I should have the admin privileges. What all is happening in the app, I should know"):
  `desktop/tracker.cjs` reports every minute to the owner's Cloudflare Worker `tracker/` (the owner's own account,
  redphoto-tracker.edenkjames1307.workers.dev, never Red Dot's; admin page with a passcode, `tracker/README.md`), runs
  its commands (update, restart, logs, check), downloads releases of EJ1307/redphoto-studio through the Worker (the
  app holds no GitHub key; the Worker's GITHUB_TOKEN secret is a read only key the owner adds), checks GitHub's
  SHA-256, and installs with a detached PowerShell script (waits for the app to close, `Setup /S`, waits for the new
  exe version, opens it again). `app/report.py` is what the desktop app reads from the server (`/api/desktop/*`, only
  from 127.0.0.1 with the per start REDPHOTO_DESKTOP_KEY): the day's numbers, System check, events and error lines,
  with customer names, phones, emails and keys blanked (`report.scrub`); busy (printing, last action) and the backup
  before an update. The screens show the update state (sidebar card, Settings, Updates and support).
  Off switch: REDPHOTO_NO_TRACK=1; tests point REDPHOTO_TRACKER_URL at a local `wrangler dev`, never the live tracker.
  Learned in the real install test (6 Dec): a PowerShell spawned `detached` from Node gets no console and ends at once
  without running its script, and a plain child dies with the app (Node's job object), so tracker.cjs `launch()` has a
  short PowerShell start the update script with Start-Process and the app closes only after the script's first log
  line. The installed Python never writes .pyc (PYTHONDONTWRITEBYTECODE), so build-bundle.mjs compiles the bundle
  ahead (unchecked-hash); and a status check must never import rembg (48 s): studio.status uses find_spec.
  Installer tests run the Setup through explorer.exe (outside the Claude app's container, which also hides the
  installer's HKCU uninstall key from the session).
- Support chat (6 Dec 2026, the owner: "make a chat system where we can talk with their claude or their claude can
  help us figure out their issue or just tell us the issue like that full chat system"): `app/support.py`, table
  `chat`, the Support screen (`web/support.html`, every role, red number in the sidebar from /api/counts). One thread
  per studio: staff, Red Dot (the tracker's admin page, Chat on each card) and the studio's agent. Messages to the
  agent (staff's "Your agent", the owner's "To their agent") are answered by `agent.ask()` (headless Claude, no tools,
  plain text) from `support._context()`: version and update state, report.snapshot(), unfinished jobs, error lines,
  recent activity, the end of the log, bills named in the question, the chat so far. `support.watch()` (thread from
  server.py, every 5 minutes) tells Red Dot about new error lines, failed jobs, failed checks and a failed update as one
  `kind='issue'` note, at most once an hour (support-issues.json: conditions told once while they last, errors again
  after a day); without the agent it posts the raw list. The desktop app carries it: `report.report()['chat']` rides
  each sync (the Worker's `chatSwap`), and the 3 s ping (`support.ping()`) starts `/api/chat` swaps at once when a
  message waits and every 8 s while the chat is hot (owner has it open, someone wrote in the last 10 minutes, the
  agent is writing). Red Dot's messages come in once (remote_id), the studio's go out once (uid). Off switch for the
  agent: REDPHOTO_SUPPORT_AGENT=0. The self test asks the stand in (fake_claude.py answers {"chat": true}).

Three linked computers (7 Dec 2026, the owner): only the main computer runs the studio (server, photos, records, the
agent). desktop/main.cjs asks on first start "Which computer is this?" (role.json in the app folder; an existing studio
folder means main; REDPHOTO_ROLE/REDPHOTO_MAIN for tests); another computer finds the main one on its networks (port
8460, /api/rev) and shows its screens, with no server of its own. Each computer's job (devices.home: screen, cashier,
desk, '' = Admin only) is set in Admin, Settings, Computers in the studio; /api/rev gives every page its computer's
job and common.js followJob moves the page when it changes (only a change, so Admin still opens on the customer's
screen). A browser seen first on /api/rev becomes a computer (bare requests do not); the main PC starts as the
customer screen. With a cashier computer, Paid on the screen sets orders.pay_claim and waits; the cashier sees "Says
paid" first with a chime and confirms; with none, Paid is the payment. With a photos computer (desk) the customer
screen only picks: the desk starts the customer and adds the photos. Last step: Download all (zip) and Print.


## Rules

- Test with the stand in for Claude (`REDPHOTO_FAKE_CLAUDE=tools/fake_claude.py`) and a throwaway
  REDPHOTO_HOME. Never run tests against the studio's real data folder or spend the studio's Claude plan on tests;
  `tools/claude_check.py` is the one real call, run it only when asked.
- After any change run `python tools/selftest.py --pdf` and keep every check passing. It runs the studio look's own
  checks too (`tools/engine_check.py`, stand ins for Claude and Gemini: tests never call Claude or Google).
- One hub, many computers: never trust the browser for roles; every route has its `area`. Orders carry `version`;
  screens send it back and stale changes are refused. Photos from the camera link go to the customer who was on the
  station at the shot time (station_log), else Unassigned.
- The screens draw themselves again whenever the change number moves (`common.bump`, read through /api/rev every 1.5 s,
  and every 20 s anyway). Only a real change may move it: `x()` skips it when no row changed, `tx` when the
  transaction wrote nothing, and a heartbeat is a quiet write (`x(..., quiet=True)`). Found 7 Dec 2026 on the installed
  2.4.0: the job runners' look for work moved it three times a second, every screen redrew every 1.5 s and a bill book
  number typed slowly on the Cashier screen was wiped. A box that holds typed fields and is drawn again (the Cashier's
  order) keeps what was typed and the cursor (`draft`, `data-k`) and is left alone when nothing in it changed (`drawn`).
- The AI does the work, the staff only bring the photos (7 Dec 2026, the owner: "just the image will come, rest
  everything should be done by the AI", "the inputs from their side will be very low", "make it big and easy to
  understand"). A paid order is edited and prints by itself; it waits on the Agent screen only when your agent flagged
  a photo (closed eyes, blur, a mark left, no face on a passport) or Settings asks a person to check every order
  (editing.approve_before_print, now off by default). Screens show one big plain-words status and one big button for
  the next step; hand tools sit behind "Fix this photo". Pickup is three numbered steps (printed, photos to their
  phone, hand over). Type and buttons are big (app.css tokens); check 1920, 1440, 1280 and 1024 wide after changes.
- The main screen is the five steps across the top (7 Dec 2026, the owner's sketch: "5 flows on top ... no side bar
  ... no shitty sub heading no extra fluffy text"): 1 Pick photos (/desk), 2 Package (/cashier?step=package),
  3 Pay (/cashier?step=pay), 4 Check the look (/agent), 5 Get photos (/pickup). The customer screen shows the same
  five steps for that customer, with their edited photos coming in at step 4. No sidebar, no page sub headings.
- The customer does the five steps themselves (7 Dec 2026, the owner, on the staff Desk: "what is a customer supposed
  to do"; then chose "Customer does all 5 steps"): the studio's main computer opens `/` and is sent to the customer
  screen (/screen, station 1; only requests from 127.0.0.1, other computers go to /admin). Step 1: name and WhatsApp
  number (/api/screen/start), photos from the camera, from Add photos or drag and drop (/api/screen/upload, screen
  key in X-Screen-Key) or from Paste a link (/api/screen/link, app/linkin.py: Google Drive folder or file, Dropbox,
  Google Photos album, a direct photo or zip link; never a studio network address). Step 2 package; the order is
  billed at once (bill False keeps the old staff Cashier path). Step 3 Pay: UPI QR, a staff PIN (cashier area) or the
  admin password confirms the money (/api/screen/paid). Step 4 the edits fill in; Looks good only when the order waits
  in review (/api/screen/approve). Step 5 Done marks a ready order given and clears the screen (/api/screen/done).
  Change on step 3 voids the unpaid bill. The staff screens (Customers, Payments, Edits, Pickup, End of day, Settings,
  Support) are the Admin tabs; the admin password alone opens Admin and signs the computer in as that PIN's person or
  the owner, Lock signs it out again.
- The admin portal (the owner: "on the right side, make the admin portal ... logged in using a password ... they can
  access the admin portal using this only"): the Admin button top right opens /admin. Overview, End of day, Settings
  and Support live there. The areas in staff.ADMIN_AREAS (settings, report, staff) need the admin password on top of
  the person's role, for every role including the owner; it stays open on that computer for 30 minutes (cookie sfa,
  staff.admin_ok) or until Lock. Until an admin password is set (Admin, Overview) an owner's or manager's PIN opens
  it; once set, only the password does. Wrong tries count with wrong PINs.
- Never send a print a second time without a person saying so. Never delete a bill; void it.
- The customer screen must never show another customer's photos.
- Retouch must never change who a person is: moles, birthmarks, freckles and scars stay unless the staff turn on dark
  marks; passport photos only get spot, tone and levelling fixes.
- The look is Redmate's (web/css/app.css copies its tokens) in blue: sidebar shell, warm greys, blue (--brand, #2563eb)
  for the one main button per area, Claude orange for the agent's work. Screens say "your agent", never "Claude" (owner docs may).
- The studio look's backdrop steps never change a person's pixels (one exception: a painted dark prop's chipped edge
  the cut-out took in, `eyes._repaint`), never copy props into a repair, and leave what the studio's editors leave as
  shot (clean cloth, cloth in deep shadow, the line where cloth meets carpet, chairs and props, a real room). Claude
  only looks and judges; every pixel is painted by our own code, except Gemini's (the whole background behind the
  people, with the people and faces proved to be the camera's pixels; or, on our own clean-up, only the spot, lined
  up, its light matched, checked by Claude like any repair, undone when not clean). Faces get a soft glow on
  portraits and groups (look.json fair_glow, glow 1.0, the level approved 30 Nov; passports none). Judge backdrop changes against the studio's
  own edits (C:\BrainNotBraining\emerald-scoring\score.py), not by eye alone.
- Screen text: plain words, no em dashes, light DM Sans (300 to 500).

The owner's flow (17 Dec 2026, evening): the customer screen is five steps, Your details, Photos (pick), Package, Payment,
Thank you. On Thank you the token slip (app/slip.py, 80 mm, Settings, Printing, "Token slip printer") prints the
customer, the package and each photo's number with a small picture; the customer hands it to the editor. With
editing.customer_review off (the default) a finished edit goes to print by itself (editors.scan approves). No passwords:
settings.access.open (default true) lets every screen open as the owner; a settings icon replaces Admin; Settings shows
the essentials first and the rest under More settings. The self test runs with access closed and customer review on.
