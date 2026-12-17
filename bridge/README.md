# Paramount bridge

A separate add-on that runs beside Red Photo and fits it into Paramount's own folders and Image Bank. Red Photo's
code is not changed by it: the bridge reads Red Photo's records (read only) and copies files. Switch it off and Red
Photo works exactly as before. Remove it and nothing is left behind except the files it copied.

## What it does, in their words

| Step | From | To | Name |
|---|---|---|---|
| 1 Camera | `Studio\D2X` (top only) | Red Photo's camera folder | as shot, `SHP_9976.JPG` |
| 2 Picked and paid | Red Photo | `Studio` | `MG1226781  17121990  9847000000.jpg`: next job number after the highest in their folders, date of birth, phone. One number per photo |
| 3 Edited | `Studio\STUDIO SITTING` (and recent subfolders) | Red Photo's finished folder | any file with that job number, the newest save |
| 4 Print | Red Photo's print files | `STUDIO SITTING\print` | `RP2612-0001  6x4  1.jpg` |
| 5 Image Bank | after the customer presses Proceed | their Image Bank pages | find the customer by phone or create them, add the photo, make it the profile photo (`imagebank.py`) |

Red Photo itself prints automatically to the studio printer (Settings, Printing) as it always does.

## Settings: `bridge.json` (copy `bridge.example.json`)

- `redphoto_home`: Red Photo's data folder (`C:\ParamountMain` when it runs from the code on Eden's PC,
  `%APPDATA%\RedPhoto Studio\data` when installed). Red Photo uses its own usual folders, not theirs.
- `their`: their four folders.
- `write_to_their_folders`: **false** = watching only: every write meant for their server goes to
  `<data>\would-write` instead. Make it true only when the owner says so, after their Studio share is backed up.
- `imagebank.enabled`: keep **false**. KEEP THE IMAGE BANK PART HERE OFF (18 Dec 2026): Red Photo's Image Bank plugin (redphoto-studio\plugins\imagebank) now sends the photos; two senders would upload every photo twice.
- On its first start the bridge leaves everything Red Photo already had alone (old test orders and prints).

## Run

    python bridge.py run        keep going
    python bridge.py once       one round
    python bridge.py status     what it has done

Log: `<data>\bridge.log`. Test: `python bridge/test_bridge.py` (a copy of their folders on this PC, Red Photo beside it).
