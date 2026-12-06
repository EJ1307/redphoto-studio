# RedPhoto Studio: notes for Claude

Rule: install everything in CLAUDE-INSTALL.md first.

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
  edge (painting it with backdrop.fill took 9 minutes). The whole way: gemini.background sends the whole photo (2K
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

## Rules

- Test with the stand in for Claude (`REDPHOTO_FAKE_CLAUDE=tools/fake_claude.py`) and a throwaway
  REDPHOTO_HOME. Never run tests against the studio's real data folder or spend the studio's Claude plan on tests;
  `tools/claude_check.py` is the one real call, run it only when asked.
- After any change run `python tools/selftest.py --pdf` and keep every check passing. It runs the studio look's own
  checks too (`tools/engine_check.py`, stand ins for Claude and Gemini: tests never call Claude or Google).
- One hub, many computers: never trust the browser for roles; every route has its `area`. Orders carry `version`;
  screens send it back and stale changes are refused. Photos from the camera link go to the customer who was on the
  station at the shot time (station_log), else Unassigned.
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
