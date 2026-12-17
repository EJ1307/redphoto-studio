# Paramount lab: their folders on one PC, for testing without their server

1. `python tools/paramount_lab/make_layout.py` makes `C:\ParamountLAN` like their server PMTDC (Studio, Studio\D2X,
   Studio\STUDIO SITTING\print, Noritsu and the other shares) with a few made up example files.
2. Start the app, then in Settings, Studio folders press "Use Paramount's own folders" with the server `\\localhost\C$\ParamountLAN`
   (or call `POST /api/folders/paramount {"server": "\\\\localhost\\C$\\ParamountLAN"}`).
3. `python tools/paramount_lab/camera.py [n]` = a new shot in D2X; `python tools/paramount_lab/editor.py watch` = an editor
   saving an edit of each new photo into STUDIO SITTING.

Set PARAMOUNT_LAB to use another folder. Nothing here is a real customer.
