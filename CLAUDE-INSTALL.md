# Install RedPhoto Studio on the studio PC

Rule: install everything in this file first, in this order, then run the final checks. Do not skip a step.

## 1 Programs

| Program | How | Version tested |
|---|---|---|
| Windows 10 or 11 | already there | Windows 11 |
| Python 3.12 (64 bit) | `winget install -e --id Python.Python.3.12` then open a new terminal | 3.12.10 |
| Claude (the editing agent) | The Claude desktop app (claude.ai/download), or the Claude Code command line from Anthropic's install page | Claude Code 2.1.330 |

USER: the studio owner signs Claude in with the studio's own Claude plan. Claude never types a password. RedPhoto Studio
finds claude.exe by itself (the desktop app's copy under %LOCALAPPDATA%\Claude-Data, or claude on PATH); if it
cannot, put the full path in Settings > Editing agent (the "claude_cli" value in settings.json).

## 2 Python packages (pinned)

```
cd <the redphoto-studio folder>
python -m pip install -r requirements.txt
```

pillow 12.3.0, opencv-python-headless 5.0.0.93, numpy 2.5.3, reportlab 5.0.1, requests 2.34.2, qrcode 8.2,
rawpy 0.28.0 (only for RAW only cameras).

White passport backgrounds need rembg and its model (about 170 MB, downloaded once):

```
python -m pip install rembg==2.0.85 onnxruntime
python -c "from rembg import new_session; new_session('isnet-general-use')"
```

Without it everything works; the white background option then keeps the background as shot.

## 3 Files that come with the program

| File | What | Check |
|---|---|---|
| models/face_detection_yunet_2023mar.onnx | Face finder for crops and passport photos (OpenCV Zoo, MIT licence) | 232,589 bytes, sha256 8F2383E4DD3CFBB4553EA8718107FC0423210DC964F9F4280604804ED2552FA4 |
| web/fonts/DMSans-latin.woff2 | Screen font (SIL Open Font Licence) | 62,724 bytes |
| tests/fixtures/photos/*.jpg | 8 Pexels portraits, only for the self test | Pexels licence |

Bills and print captions use Segoe UI, which every Windows PC has.

If the model file is missing: download
https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx
into models/ and check the sha256. Without it RedPhoto Studio falls back to OpenCV's built in face finder.

## 4 Accounts and keys (USER, typed into Settings by the owner)

- Staff PIN: shown on the first start, then changed in Settings.
- Email: the studio's email and an app password (Gmail: 2 step verification on, then App passwords).
- UPI id for the QR code.
- WhatsApp Cloud API (optional): phone number id, permanent access token, approved template name.

Keys live in %USERPROFILE%\RedPhotoStudio\secrets.json, never in the program folder.

## 5 The other computers in the studio

- Staff computers, laptops, tablets: nothing to install. Chrome or Edge, the main computer's address, each person's PIN.
- A computer with a camera plugged in: Settings, Camera on another computer, Download camera link, double click it
  there. It uses Windows PowerShell, which every Windows PC has.
- All of them on the studio's staff Wi-Fi or cable, the same network as the main computer.

## 6 Windows

- First start: allow Python on private networks in the Windows Firewall prompt (the tablet and TV need it).
- Printer: install the printer's own driver; for dye sublimation photo printers, also its hot folder software if the
  studio wants to use hot folder printing.
- Optional autostart: `powershell -ExecutionPolicy Bypass -File tools\install_startup.ps1`.
- Power settings: set the PC never to sleep while plugged in (Settings > System > Power), and set Windows Update
  active hours to the studio's opening hours so it never restarts during work.
- Give the main computer a fixed address on the router (DHCP reservation), so the other computers always find it.

## 7 Final checks

1. `python tools/selftest.py --pdf` must end with "74 of 74 checks passed". It uses a stand in for Claude and
   touches no studio data.
2. `python tools/claude_check.py` (only after the owner signed Claude in): must print an answer in under 30 s.
3. `start.bat`, sign in, Settings > System check: every line green except the ones the studio has not set up yet.
4. Settings > Printing > Test print for each paper size on the real printer. The black frame must sit 2 mm in from
   every edge. If it is cut off or has white borders, change the paper name or borderless setting and print again.
   Print to PDF passing the self test does not prove the real printer's margins.
