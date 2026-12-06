# RedPhoto Studio

Rule: install everything in CLAUDE-INSTALL.md first.

RedPhoto Studio runs a walk in photo studio from the camera to the customer's hands, on one Windows PC. Every screen is
a browser page, so the cashier, the photographer, a TV and a tablet can all use it at the same time.

| Step in the studio | Where it happens | What RedPhoto Studio does |
|---|---|---|
| 1 Photo taken | Camera, tethered to the PC | The camera's software saves each shot into the station's camera folder |
| 2 Photos show on screen | Customer screen (TV or tablet) | New shots appear by themselves, within about two seconds |
| 3 Customer picks photos | Customer screen | Tap to see a photo big, tap to pick |
| 4 Customer picks package | Customer screen | Package cards with the price, extra photos added automatically |
| 5 Cashier gets package, makes bill | Cashier | The order is already there. Change the package or give a discount, then Make bill |
| 6 Customer pays | Cashier, customer screen | UPI QR code on the customer screen, then Mark paid (cash, UPI or card) |
| 7 Agent edits the photo | Agent | The studio look (learned from the studio's own editors): backdrop cleaned, colour and retouch, people centred. Claude checks every repair and flags closed eyes or blur. Staff check |
| 8 Agent sends to printer with bill number | Agent | Approve and print. Every print file and print job starts with the bill number |
| 9 Sent on WhatsApp and email | Pickup | Email goes by itself. WhatsApp: one button opens the chat and the photo folder |
| 10 Given to customer | Pickup | Given to customer. Reprints from the same screen |

## Start it

Double click `start.bat`. A black window opens and shows the addresses:

- On the studio PC: http://localhost:8460
- On the tablet or TV: the customer screen address the window shows (http://192.168.x.x:8460/screen?s=1&k=...).
  The k part is a key, so only the studio's own screen can open it. It is also under Screens in the sidebar.

On the very first start the window shows the owner's PIN (6 digits). It is also written to `first-login.txt` in the
data folder. Keep the black window open all day; closing it stops RedPhoto Studio for every computer.

When Windows asks whether Python may use the network, allow it on private networks, or the tablet and TV cannot
connect.

To start it by itself when the PC is switched on: `powershell -ExecutionPolicy Bypass -File tools\install_startup.ps1`.

## Several people, several computers

One PC is the main computer (the hub): it runs RedPhoto Studio and keeps every photo, bill and record. Every other
computer, laptop or tablet in the studio only needs Chrome or Edge:

1. Settings, Staff: add each person with their name, their own PIN and their roles. Photographer opens the Desk;
   cashier opens Cashier, Pickup and End of day; editor opens Agent and Pickup; manager opens everything except
   Staff; owner opens everything. Owners and managers use 6 digit PINs.
2. Settings, Connect a computer shows the address (by PC name and by number) and a QR code. Open it on the other
   computer and sign in with your own PIN. The first time, give the computer a name (Cashier counter) and the screen it
   opens on. It plays a soft sound when work arrives for it.
3. Everything is live on every computer: a photo taken on the studio floor shows on the customer screen, the cashier's
   queue fills by itself, the editor sees paid orders, pickup sees ready ones.
4. Each bill, payment, approval and hand over records who did it and on which computer. End of day shows the money
   each person took. Voiding a bill that was already paid needs a manager's or the owner's PIN.
5. Two people cannot change the same order at the same time: the second one is told who just changed it.
6. Switch person: press your name at the bottom of the sidebar. Settings, Computers can sign out a lost or shared
   computer.

Keep the staff computers on a studio Wi-Fi or cable that customers do not use, and set the main computer never to
sleep. If it is switched off, the other computers show "Cannot reach the studio's main computer" and carry on by
themselves once it is back.

Forgot the owner PIN: on the main computer run `python tools\reset_owner_pin.py`; it prints a new one.

## Photos in three ways

- Camera plugged into the main computer: the camera software saves into the station's camera folder (below).
- Camera plugged into another computer: Settings, Camera on another computer, Download camera link. Copy the file to
  that computer and double click it. Point the camera software at the folder it shows (Pictures\RedPhoto Camera).
  Every shot arrives within seconds, to the customer who was on that station when it was taken; a shot taken when no
  customer was on goes to Unassigned on the Desk. Nothing needs installing there.
- By hand: on the Desk, drag photos from a card reader or a folder onto the page, or press Add photos.

## The studio look

Every photo gets the studio look, learned from the studio's own before and after edits:

- The backdrop is cleaned the way the studio's editors do it: black studio at the edges, flags, light stands, rails,
  cables and the end of the floor are painted out, hanging folds and creases come out of the cloth. What the editors
  leave alone stays as shot: clean cloth, the line where cloth meets carpet, chairs and props, a real room.
- Your agent (Claude) looks each photo over for what is left, our own tools repair it, and the agent checks every
  repair; one that is not clean is undone.
- Gemini (optional) changes the background only. The people are cut out (BiRefNet, which keeps whole dresses and
  saris), everything else is made flat pink, and Gemini paints one studio backdrop with its carpet into the pink:
  lights, umbrellas, stands, walls, curtains and the black studio are simply gone, in the studio's own darkness. The
  people are never Gemini's:
  every face and every person is the camera's own picture, pixel for pixel, checked on each photo (only the hair's
  soft outline is blended into the new backdrop). Your agent checks Gemini's background, and when it
  is not clean after two tries the photo gets our own clean-up instead. The owner connects it once: Settings, Gemini,
  paste a key from aistudio.google.com/apikey (billing on), Connect. Google charges about 4 to 12 rupees a photo.
- Every face on portraits and groups gets a soft glow (none on passports).
- Skin and colour move the way the studio's editors move them, faces are retouched (real on portraits, light on
  groups, very light on passports) and the people are centred left to right the way their editors do it: the frame
  keeps its shape and moves over a little, with the backdrop painted on past the camera's edge (never beside someone
  the frame cuts off). On 97 of the studio's own pairs it never saw, the skin comes out about a quarter closer to
  their editors than the camera photo.
- The studio logo goes bottom right on prints and digital copies (Settings, Studio logo), never on passports.

On the Agent screen each photo has Less, Studio, More and Original, and Level: turn a tilted photo straight on a
  grid and the corners are painted with the backdrop (the studio's editors level tilted cameras by up to 8 degrees; it
  is set by staff, because nothing in the photos tells it reliably). Needs Photoshop holds the order: press Camera
photo to get the file, finish it in Photoshop, save a JPEG and press Upload the edit. It is used as it is, and the
look learns from every 5 such edits (Settings, Learning), switching only when it gets closer to the studio's editors.

Passports: eyes levelled, a plain white background, 8 photos 35 x 45 mm on a 6x4 sheet, and the digital files
offices ask for (413 x 531, 600 x 600, 354 x 472) in the order's folder.

## Retouching faces and passport photos

Every photo gets an automatic edit, and your agent picks the retouch each face needs. On the Agent screen, point at
a photo and press Retouch to change anything yourself, with a live picture:

- Face: remove pimples and spots, even skin tone (redness), smooth skin, brighten under eyes, reduce shine, whiten
  teeth, brighter eyes, fix red eye. Moles, birthmarks and freckles stay unless "Also remove dark marks" is on.
- Spot brush: click any spot left on the photo and it heals from the skin around it. Undo spot takes the last back.
- Light and colour: exposure, contrast, highlights, shadows, warmth, tint, saturation, vibrance, sharpness.
- Passport and background: level the eyes (on by itself for passport packages) and a plain white background
  (on by itself when the passport package says so).
- Hold "Hold to see the original" to compare. Agent's choice goes back to what your agent picked; No retouch
  keeps only the colour correction. Apply saves it, and the prints are made from it.

## Set it up once (Settings)

1. Studio: name, phone, address, GSTIN. These go on the bill and the customer screen.
2. Billing: bill prefix and style (RP2611-0007, or MG1126117: month, year, running number), GST rate, and the studio's
   UPI id for the QR code. The cashier can also type the number from the bill book; each number is used once.
   Editing, Digital file names: "Bill, phone, editor code" names the copies the studio's way (MG1126117 9876543210 sh,
   with the date of birth on passports from the customer's details on the Desk). Each person's editor code is in
   Settings, Staff (their initials when empty).
3. Packages: name, type (prints, digital only, passport sheet), price, photos included, print size, copies, price
   of each extra photo.
4. Cameras: one station per camera and screen. Point the camera software at the station's folder:
   - Canon EOS Utility: Preferences, Destination Folder
   - Nikon NX Tether: Save to
   - digiCamControl: Session, Folder
   - Capture One or Lightroom tethered capture: the capture or destination folder
   Subfolders are fine. If the camera saves RAW and JPEG, the JPEG is used.
5. Printing: choose the Windows printer, or the hot folder of a photo printer (DNP, Mitsubishi, Fujifilm and Epson
   photo printers come with hot folder software; write {size} in the folder path to get one folder per size).
   Press Test print for each paper size before the first customer, and check the frame sits 2 mm from every edge.
6. Email: for Gmail turn on 2 step verification, make an app password, and use smtp.gmail.com, port 587. Send a
   test from Settings.
7. WhatsApp: the staff send button works with no setup. Sending by itself needs a WhatsApp Business account on the
   Meta Cloud API (see below).
8. Customer screen: on the TV or tablet open the customer screen address (with its key) in Chrome or Edge and press F11.

## A normal customer

1. Desk: type the name, WhatsApp number and email, press Start shooting. Shoot (or drag the photos in).
2. The customer picks photos and a package on the screen, and walks to the counter with their number.
3. Cashier: open their order, Make bill, take the money, Mark paid.
4. Agent (the orange screen): your agent edits in a few seconds. Hold the pointer on a photo to see the original.
   Press Retouch for the full set of face and colour tools, or use Brighter, Darker, Warmer, Cooler, Original or Redo.
   Press Approve and print.
5. Pickup: email has gone already. Press Open WhatsApp, drag the photos from the folder that opens into the
   chat, send, then Mark sent. Hand over the prints and press Given to customer.

End of day: the End of day button on the home page shows takings by cash, UPI and card, refunds and prints.

## When something goes wrong

| What you see | What to do |
|---|---|
| Photos do not appear on the screen | Desk shows the camera folder and its state. Check the camera software saves into exactly that folder, and that a customer is started |
| Photos went to the wrong customer | Desk: select them, Move to, choose the customer |
| Agent says "automatic edit only" | Claude was busy, signed out or at its plan limit. The automatic edit is used and the order carries on. Check edits a little more closely |
| "Did the print come out?" | The power or the program stopped while printing. Look at the printer and answer; nothing prints twice by itself |
| A step stopped (red) | Agent shows the reason and Try again. Printer off or out of paper is the usual cause |
| Email not sent | Pickup, Send again. Check the app password in Settings |
| Wrong bill | Cashier, Void, with the reason and any refund (a paid bill needs a manager's PIN). The bill number stays on record |
| "Cannot reach the studio's main computer" | The main computer is off, asleep, or its black window was closed. Start it again |
| "This order was just changed by ..." | Someone on another computer changed it a moment ago. The screen reloads; check and try again |
| "Your role cannot do this" | Ask the owner to add that role to you in Settings, Staff |
| Camera link window says the key was refused | Settings, Camera on another computer, download the camera link again |

Settings ends with a System check: camera folders, printer, Claude, email, WhatsApp, disk space, backups.

## Where things are kept

Everything is in `%USERPROFILE%\RedPhotoStudio` (the data folder): customer photos, edits and print files under
`sessions`, bills under `bills`, a database backup every day under `backups` (14 days kept), logs under `logs`.
The program folder holds no customer data, so it can be updated safely.

Settings, Keeping photos: photos of customers who took their order can be deleted after a number of days (off by
default). Bills and the records always stay.

## Updates and support (the desktop app)

The installed app updates itself: it downloads a new version in the background and puts it in when the app next
opens, late in the evening when nobody is working, or when the owner or a manager presses Restart to update (the card
at the bottom of the sidebar, or Settings, Updates and support). The database is backed up first and the app opens
again by itself.

Every minute it tells Red Dot Consultancy how it is doing (version, the day's numbers, the System check, staff actions
with bill numbers, errors), never photos, customer names, phones, emails or keys, so problems are seen and fixed
quickly. Red Dot can update it, restart it or ask for its logs from their admin page (`tracker/README.md`).

## Support (ask your agent, or Red Dot)

Everyone has Support in the sidebar. Write what is wrong and choose who: **Your agent** looks at the studio (the system
check, stuck work, error lines, recent activity, the bill you name) and answers in a minute or two; **Red Dot** answers
when they see it. Red Dot sees the whole chat and can write to the staff or ask your agent from their admin page. When
something goes wrong by itself (a failed print, a failed check or update, new errors) your agent tells Red Dot what
happened, at most once an hour. A red number on Support means a new message. Your agent uses the studio's own Claude
sign in; without it the studio still tells Red Dot the plain problem.

## WhatsApp sending by itself (optional)

The studio needs its own WhatsApp Business account on the Meta Cloud API, a verified phone number, a permanent access
token, and an approved utility template with an IMAGE header and three body values, for example:
"Hi {{1}}, your photos from {{2}} are ready. Bill {{3}}." Put the phone number id, template name and token in
Settings, WhatsApp, choose WhatsApp Cloud API, test with Dry run on (messages are written to the data folder's
outbox), then switch Dry run off. Each photo goes as its own message.

## For the developer

- `python tools/selftest.py --pdf` runs the whole workflow end to end with a stand in for Claude, the real Windows
  print spooler (Microsoft Print to PDF), a local email catcher, a local WhatsApp stand in, four people on four
  computers, the real camera link script, the retouch tools, the studio look and the desktop report. 104 checks.
- `python tools/claude_check.py` sends four test photos to the real Claude on this PC once and shows the result.
- `python tools/demo_server.py --home <folder> --seed` starts a demo with customers at every step (owner 2468,
  manager 654321, cashier 1111, photographer 2222, editor 3333).
- See CLAUDE.md for how it is built.
