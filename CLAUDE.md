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
- `app/billing.py`: prices, bill numbers (prefix + YYMM + running number, inside a transaction), bill PDF with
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
- `app/agent.py`: one headless Claude call per order (`claude -p`, stream-json input with the photos inline, no
  tools, trimmed system prompt). Claude returns only slider nudges, flags and a note; it never chooses crops. Any
  failure (limit, timeout, signed out, bad JSON) falls back to the automatic edit.
- `app/printing.py` + `tools/print_image.ps1`: Windows spooler (System.Drawing), hot folder, or save only.
- `app/delivery.py`: SMTP email (photos shrunk to fit one email), WhatsApp Cloud API template per photo, wa.me link.
- `web/`: one page per screen; `js/common.js` has the API helper and the change watcher (polls /api/rev).

## Rules

- Test with the stand in for Claude (`REDPHOTO_FAKE_CLAUDE=tools/fake_claude.py`) and a throwaway
  REDPHOTO_HOME. Never run tests against the studio's real data folder or spend the studio's Claude plan on tests;
  `tools/claude_check.py` is the one real call, run it only when asked.
- After any change run `python tools/selftest.py --pdf` and keep it at 74 of 74.
- One hub, many computers: never trust the browser for roles; every route has its `area`. Orders carry `version`;
  screens send it back and stale changes are refused. Photos from the camera link go to the customer who was on the
  station at the shot time (station_log), else Unassigned.
- Never send a print a second time without a person saying so. Never delete a bill; void it.
- The customer screen must never show another customer's photos.
- Retouch must never change who a person is: moles, birthmarks, freckles and scars stay unless the staff turn on dark
  marks; passport photos only get spot, tone and levelling fixes.
- The look is Redmate's (web/css/app.css copies its tokens) in blue: sidebar shell, warm greys, blue (--brand, #2563eb)
  for the one main button per area, Claude orange for the agent's work. Screens say "your agent", never "Claude" (owner docs may).
- Screen text: plain words, no em dashes, light DM Sans (300 to 500).
