# Image Bank plugin

Sends every accepted edit to Paramount's Image Bank and makes it the customer's profile photo
(18 Dec 2026, the owner: "we need to make a custom plugin which takes the client info and automatically uploads to
image bank and makes a profile for them").

## What it does

1. Every few seconds it looks for edits that were accepted (the order is printing or later) or saved again by the editor.
2. It finds the customer in the Image Bank by phone (`/searchuser_submit?phone=`, then confirms the phone on
   `/userpage/<id>`), or makes them once (`/createuser_submit`: name, date of birth, phone, email).
3. It adds the photo (`/<id>/addimage`), named their way: `MG<no>  <ddmmyyyy>  <phone>.jpg`.
4. It makes it the profile photo (`/setprofpic`), unless the customer found for that phone has a clearly different
   name (a child or a spouse on the same phone): then the photo is still added to that page, the profile photo is left
   as it was, and the row says so. Names are compared leniently ("Anna" and "Anna Joseph" are the same person).

Only their pages are used, never their code or database. If the Image Bank is off, shows an error page (like "File
too large") or a sign in page, the photo waits and is tried again every minute; it is only taken as "already there"
when it really is on the customer's page by its name, or their answer says it is a duplicate. Nothing is sent twice:
one record per edit version, each row is claimed ("sending") before it goes, and the same picture for the same
customer is skipped (another customer still gets it). An edit whose file is missing is written down once as not sent.
While another computer runs the main app (`app/guard.py`), this copy does nothing.

Phones: Indian numbers as their 10 digits; other countries with every digit and the country code, also when typed
without a space (`+971501234567`), and the file name then carries the same digits.

## Switches (Settings, Photos and printing, Image Bank)

- **Send**: off by default.
- **Practice run**: on by default. It only writes down what it would send, and sends nothing.
- **Address**: `http://192.168.10.25:8000` by default. "Check the connection" only reads their home page.

The very first time Send is switched on, every edit accepted before that moment is left alone (kept as `first_on`).
Switching it off and on again later only pauses it: edits accepted meanwhile go once it is on. Photos written down
in a practice run are never sent by themselves; Settings shows how many there are and, with the practice run off,
offers **Send these for real** (one click, then confirm). Only real true or false is taken for the switches, and only
an address like `http://host:port` (no path); anything else is refused.

## How it sits beside Red Photo

- Red Photo's own files only have one optional line each: `server.py` starts `plugins` if the folder is there, and
  Settings loads `/api/plugins/settings.js` and adds any section a plugin gives. Nothing in the core calls the
  Image Bank.
- Delete `plugins\imagebank` (or the whole `plugins` folder) and Red Photo runs exactly as before.
- The older add-ons (`C:\BrainNotBraining\paramount-bridge` and `redphoto-studio\bridge`) have the same Image Bank part:
  keep it **off** there, or every photo goes twice.

## Test

`python tools/paramount_lab/imagebank_check.py` runs it against the stand-in of their Image Bank on this computer only
(`REDPHOTO_IMAGEBANK_LOCAL_ONLY` refuses any other address). `tools/selftest.py` runs it too.

Before switching it on at Paramount: ask the owner first; their code backup is on the Image Bank PC at
`G:\Paramount-ImageBank code backup 2026-12-17`.
