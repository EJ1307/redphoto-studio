# The automatic editor (out of use since 15 Dec 2026)

Paramount asked for their own editors to edit every photo, with the app only organising and moving the files
(the owner: "the editing part is not required ... keep it in a different folder"). Everything that edited photos by
itself is kept here, unchanged, and is not loaded or packed into the installer:

- `engine/`: the studio look (backdrop clean-up, colour table, retouch, Gemini backgrounds, the keep way, eyes,
  passport maker, the learner, PhotoCraft in `engine/vendor`, its models)
- `app_studio.py`: the bridge the app used to call it (`app/studio.py` is now a small stand-in with the same names)
- `engine_check.py`: its checks (the self test no longer runs them)

To bring it back: move `engine/` to the repo root, put `app_studio.py` back as `app/studio.py`, add `'engine'` to the
copy list in `desktop/build-bundle.mjs`, and set Settings, Editing to the studio look. `app/jobs.py` keeps the old
automatic edit as `_old_ai_edit`.
