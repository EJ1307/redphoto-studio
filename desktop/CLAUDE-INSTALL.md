# RedPhoto Studio: install notes for Claude

Rule: install everything in this file first, then run the checks at the end, before anything else.

## What is in the zip

- `RedPhoto Studio Setup 2.4.0.exe`: the whole app. Nothing else needs installing on the studio PC: no Python, no
  packages, no model downloads.
- `RedPhoto Studio guide.pdf`: the same steps for the staff, with pictures.
- `CLAUDE-INSTALL.md`: this file.

## What the installer carries (inside `resources\bundle`)

| Part | Version | Where |
| --- | --- | --- |
| The studio app (server, staff screens, customer screen, the studio look) | 2.4.0 | `bundle\app` |
| Python | 3.12.10 | `bundle\python` (only its own packages; user site-packages are switched off) |
| Python packages | pillow 12.3.0, numpy 2.5.3, opencv-python-headless 5.0.0.93, scipy 1.18.1, rembg 2.0.85, onnxruntime 1.31.0, reportlab 5.0.1, requests 2.34.2, qrcode 8.2, rawpy 0.28.0 and what they need (`bundle\python\packages.json`) | `bundle\python\Lib\site-packages` |
| Cut-out model isnet-general-use | 178,648,008 bytes | `bundle\rembg\models\isnet-general-use` (REMBG_HOME) |
| Cut-out model birefnet-general-lite (the people, for Gemini's new background) | 224,005,088 bytes | `bundle\rembg\models\birefnet-general-lite` |
| Face model YuNet 2023mar | 232,589 bytes | `bundle\app\models` and `bundle\app\engine\models` |
| PhotoCraft command line (the backdrop's content-aware fill) | 0.23.1 | `bundle\app\engine\vendor\photocraft` |
| Claude Code (your agent; used only when the PC has no Claude app) | 2.1.335 | `bundle\claude` |

## Install

1. Run `RedPhoto Studio Setup 2.4.0.exe`. Choose "Only for me" (the default): it installs for the signed in Windows
   user with no administrator needed, so later updates go in by themselves (an "Anyone who uses this computer"
   install asks for an administrator's yes at every update). It makes the "RedPhoto Studio" shortcut on the desktop
   and in the Start menu. Windows may say the publisher is unknown (the installer is not signed): More info, Run anyway.
2. Open RedPhoto Studio. The first open shows the owner's PIN (6 digits). Write it down. Help, "Owner PIN (first
   start)" shows it again until the file is deleted.
3. Windows Firewall asks whether Python may use the network: allow it on Private networks, so the other computers,
   the tablets and the TV can reach it.
4. Sign in with the owner PIN. Settings: the studio's name, phone and address; Studio logo (a PNG with a see-through
   background); Billing (prefix MG and the style "Month, year, number" gives MG1126117 like the bill book); Editing,
   Digital file names "Bill, phone, editor code" (the studio's own names); the packages and prices; Staff (each person
   with their own PIN, roles and editor code, for example sh); Cameras (each station's folder); Printing; Email;
   WhatsApp.
5. USER: the studio's own Claude account. Help, "Sign in to Claude (your agent)" opens a window that signs Claude
   Code in through the browser. Without it every edit still works, minus the agent's check of the backdrop, closed
   eyes and blur (small specks are still healed).
6. USER: the studio's own Google account, once. Make a Gemini API key at https://aistudio.google.com/apikey and turn
   on billing for its project (with billing on, Google does not use the photos to improve its products). Help,
   "Connect Gemini (changes the background only)" opens Settings, Gemini: paste the key, press Connect. It checks
   the key, picks the best Gemini picture model (a Pro one first) and has it paint one small test picture, so a key
   without billing is told at once. Gemini then changes the background of each portrait and group photo, nothing
   else: the people are cut out, everything else is made flat pink, and Gemini paints one studio backdrop into the
   pink. The people and faces stay the camera's own pixels (checked on every photo; only the hair's soft outline is
   blended in). The agent checks each
   background; one that is not clean after two tries gets our own clean-up. Google charges about 4 to 12 rupees a
   photo by model. The agent check needs step 5.

## Where things live

- The studio's records, photos, edits, settings, PINs, keys and backups: `%APPDATA%\RedPhoto Studio\data`
  (Help, "Open the studio folder"). Back this folder up. An update or an uninstall never touches it.
- The logs: `%APPDATA%\RedPhoto Studio\server.log` and `data\logs\redphoto-studio.log` (Help).
- The app listens on port 8460. Other computers and tablets open the address in Help, "Address for other computers";
  the customer screen links are in Settings, Connect a computer.

## Updates and support

The app updates itself. Every hour it asks the RedPhoto tracker for a newer version (the GitHub releases of
EJ1307/redphoto-studio, read by the tracker), downloads it, checks its fingerprint and puts it in when the app next
opens, at a quiet moment after 9 in the evening (no staff action for 20 minutes, nothing printing), or when the owner
or a manager presses Restart to update (the sidebar card, or Settings, Updates and support). The database is backed
up first (`data\backups\studio-before-<old version>-<date>.db`, the last 3 kept) and the app opens again by itself on the new
version. An update that did not go in is reported and not tried again by itself.

Every minute the app reports to the RedPhoto tracker (https://redphoto-tracker.edenkjames1307.workers.dev, the owner's
admin page): its version, the day's numbers, the System check, the computers signed in, the staff's actions with bill
numbers, and every error line. Never photos, customer names, phones, emails or keys. From the admin page the owner can
press Update now (forced: it waits only for a print or a send in progress, up to 15 minutes), Restart, Send logs (the
last part of the studio, server and desktop logs, cleaned the same way) and turn automatic updates off for a studio.
Settings, Updates and support says all this to the studio. The update log is `%APPDATA%\RedPhoto Studio\updates\update.log`.

By hand: run a newer `RedPhoto Studio Setup <version>.exe` over it. The data folder stays as it is.

## Checks

1. RedPhoto Studio opens and shows the sign in page; the owner PIN signs in.
2. Settings, System check: every line green except the ones not set up yet (email, WhatsApp, Gemini are optional).
   "Studio look" says the backdrop fill and the cut-out are ready.
3. Help, "Address for other computers": another computer on the network opens that address and sees the sign in page.
4. Desk: start a customer, copy a camera photo into the station's camera folder: it shows on the customer screen.
5. Pick it, choose a package, make the bill and mark it paid: on the Agent screen the photo comes back in the studio
   look with a note under it (for example "Group: light retouch, backdrop cleaned, centred"). Point at the photo,
   press Level, turn it two degrees and press Level it: it comes back turned, the corners painted.
6. Approve and print to "Microsoft Print to PDF" once to see the print path works; the logo sits bottom right.
7. Settings, Gemini says "Connected" with the model's name. A group photo's note then says "face glow, background
   changed by Gemini" (or "Gemini not used" with the reason, and our own clean-up).
8. Settings, Updates and support shows version 2.4.0 and "Last report" a minute ago or less. On the tracker's admin
   page the studio shows as online with today's numbers.
9. Support (sidebar): choose Your agent, write "Is anything wrong today?", Send. "Your agent is looking into it" shows,
   then an answer within two minutes (the agent needs the Claude sign in, Help menu). On the tracker's admin page,
   Chat on the studio's card shows the same messages; a message sent from there "To staff" shows on Support with a red
   number within a minute.

If the app says the server did not start: another RedPhoto Studio may already use port 8460 (close it), or read the
server log.
