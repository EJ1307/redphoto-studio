"""The work after payment, as jobs that survive a power cut: edit, print, deliver.

Each job is safe to run again. Edits already saved are kept; prints already sent are never sent again; a print
that was going out when the power went is marked "unknown" and waits for staff to say whether it came out.
On start, jobs that were running go back in the queue.

Order life: picked (customer chose) > billed > paid > editing > review (staff approve, if switched on) > printing >
sending > ready > given. void at any point.
"""
import os
import re
import threading
import time
import traceback

from PIL import Image

from . import agent, delivery, imaging, printing, studio
from .common import (PASSPORT_SPECS, event, jl, log, now, now_s, q, q1, session_dir, settings, tx, x)
from .billing import bill_path

import datetime as dt
import json


class Waiting(Exception):
    """The job needs a person before it can go on."""


class Retry(Exception):
    """Try again later (a network or printer hiccup)."""


SHARE_NOTE = 'waiting for the studio folder: '


class ShareDown(Exception):
    """The studio's shared folder cannot be reached (18 Dec 2026: an order paid while it was down stayed stuck after
    3 tries). The job tries again every 30 seconds and never gives up; the order says why meanwhile."""


def _dumps(v):
    return json.dumps(v, ensure_ascii=False)


def enqueue(order_id, kind, reprint_id=None, delay=0):
    with tx() as c:
        r = c.execute("SELECT id FROM jobs WHERE order_id=? AND kind=? AND status IN ('queued','running','waiting') AND COALESCE(reprint_id,0)=?",
                      (order_id, kind, reprint_id or 0)).fetchone()
        if r:
            return r['id']
        ra = (now() + dt.timedelta(seconds=delay)).isoformat(sep=' ') if delay else None
        cur = c.execute('INSERT INTO jobs(order_id, kind, status, created_at, updated_at, run_after, reprint_id) VALUES(?,?,?,?,?,?,?)',
                        (order_id, kind, 'queued', now_s(), now_s(), ra, reprint_id))
        return cur.lastrowid


def set_order(order_id, **f):
    if not f:
        return
    keys = ', '.join(f'{k}=?' for k in f)
    x(f'UPDATE orders SET {keys}, version=COALESCE(version,1)+1 WHERE id=?', (*f.values(), order_id))


def on_paid(order_id):
    o = q1('SELECT package, status FROM orders WHERE id=?', (order_id,))
    if o and (jl(o['package'], {}) or {}).get('kind') == 'invoice':      # a custom invoice: no photos, nothing to edit
        return
    set_order(order_id, status='editing', error=None)
    enqueue(order_id, 'edit')


def resume():
    """After a restart or power cut: put interrupted work back in the queue."""
    n = x("UPDATE jobs SET status='queued', updated_at=? WHERE status='running'", (now_s(),))
    x("UPDATE prints SET status='unknown', updated_at=? WHERE status='sending'", (now_s(),))
    for o in q("SELECT id, status FROM orders WHERE status IN ('paid','editing','printing','sending')"):
        active = q1("SELECT id FROM jobs WHERE order_id=? AND status IN ('queued','running','waiting','failed') AND reprint_id IS NULL", (o['id'],))
        if active:
            continue
        kind = {'paid': 'edit', 'editing': 'edit', 'printing': 'print', 'sending': 'deliver'}[o['status']]
        if o['status'] == 'paid':
            set_order(o['id'], status='editing')
        enqueue(o['id'], kind)
        log.info('resumed order %s at %s', o['id'], kind)


def claim(kinds):
    with tx() as c:
        r = c.execute(f"SELECT * FROM jobs WHERE status='queued' AND kind IN ({','.join('?' * len(kinds))}) "
                      "AND (run_after IS NULL OR run_after<=?) ORDER BY id LIMIT 1", (*kinds, now_s())).fetchone()
        if not r:
            return None
        c.execute("UPDATE jobs SET status='running', attempts=attempts+1, updated_at=? WHERE id=?", (now_s(), r['id']))
        d = dict(r)
        d['attempts'] += 1
        return d


def _order(oid):
    o = q1('SELECT * FROM orders WHERE id=?', (oid,))
    if not o:
        raise RuntimeError(f'order {oid} is gone')
    return o


# ---------------------------------------------------------------- edit

NEUTRAL = {k: v[2] for k, v in imaging.RANGES.items()}


def _edit_row(oid, pid):
    return q1('SELECT * FROM edits WHERE order_id=? AND photo_id=?', (oid, pid))


def _render_edit(o, p, recipe, faces_list, source, flags, note, auto=None):
    st = settings()
    row = _edit_row(o['id'], p['id'])
    a = auto if auto is not None else (jl(row['auto'], {}) if row else {})
    base = a.get('base') if a.get('look') else None
    if base and os.path.exists(base):                   # the studio look: staff tools work on top of its picture
        im = Image.open(base).convert('RGB')
    else:
        im = imaging.load(p['orig'], max_edge=int(st['editing'].get('digital_long_edge') or 4000))
    out, faces_edit = imaging.render(im, recipe, faces_list)
    out = imaging.sharpen(out, recipe.get('sharpen', 0) * 0.6, 1.0)
    edited = session_dir(o['session_id'], 'edited', f"{o['id']}_{p['id']}.jpg")
    imaging.save_jpeg(out, edited, quality=92)
    pv = out.copy()
    if a.get('look') and jl(o['package'], {}).get('kind') == 'passport' and faces_edit:
        try:                                            # staff check the passport itself: the crop and its background
            pv = studio.passport(out, jl(o['package'], {}))[0]
        except Exception as e:
            log.info('passport preview: %s', e)
    pv.thumbnail((1400, 1400), Image.LANCZOS)
    preview = session_dir(o['session_id'], 'edited', f"{o['id']}_{p['id']}_pv.jpg")
    imaging.save_jpeg(pv, preview, quality=84)
    if auto is not None:
        auto = dict(auto, faces_edit=faces_edit)
    if row:
        a = dict(jl(row['auto'], {}) if auto is None else auto, faces_edit=faces_edit)
        x('UPDATE edits SET recipe=?, auto=?, source=?, flags=?, note=?, edited=?, preview=?, version=version+1, updated_at=? WHERE id=?',
          (_dumps(recipe), _dumps(a), source, _dumps(flags or []), note, edited, preview, now_s(), row['id']))
    else:
        x('INSERT INTO edits(order_id, photo_id, recipe, auto, source, flags, note, edited, preview, version, updated_at) VALUES(?,?,?,?,?,?,?,?,?,1,?)',
          (o['id'], p['id'], _dumps(recipe), _dumps(auto or {'faces_edit': faces_edit}), source, _dumps(flags or []), note, edited, preview, now_s()))


def do_edit(job):
    """15 Dec 2026: the studio's own editors edit every photo. The paid order's photos go to the shared folder's
    2 To edit; app/editors.py takes the finished files from 3 Edited and the customer compares and presses Proceed."""
    o = _order(job['order_id'])
    if o['status'] in ('void', 'given'):
        return
    from . import editors
    try:
        editors.hand_over(o)
    except OSError as e:                          # the shared folder: waits and tries again (ShareDown), never fails
        raise ShareDown(str(e))
    return


def _old_ai_edit(job):                            # the automatic edit, out of use (archive/ai-editing)
    o = _order(job['order_id'])
    st = settings()
    ids = jl(o['photo_ids'], [])
    todo = []
    use_look = studio.on()
    for pid in ids:
        e = _edit_row(o['id'], pid)
        if e and e['edited'] and os.path.exists(e['edited']):
            continue
        p = q1('SELECT * FROM photos WHERE id=?', (pid,))
        if not p or not os.path.exists(p['orig'] or ''):
            raise RuntimeError(f'photo {pid} is missing on disk')
        if use_look:
            todo.append({'p': p})
            continue
        small = imaging.load(p['orig'], max_edge=1024)
        fl = imaging.faces(small)
        auto = imaging.auto_recipe(small, fl)
        pk = jl(o['package'], {})
        if pk.get('kind') == 'passport':
            auto['straighten'] = 1.0
            auto['white_bg'] = 1.0 if pk.get('white_background') else 0.0
        todo.append({'p': p, 'faces': fl, 'auto': auto, 'baseline': imaging.apply(small, auto, fl)})
    if todo and use_look:
        _edit_look(o, todo, st)
    elif todo:
        deltas, source, why = [{} for _ in todo], 'auto', ''
        if st['editing'].get('ai'):
            try:
                deltas = agent.review([t['baseline'] for t in todo])
                source = 'claude'
            except agent.ClaudeUnavailable as e:
                why = str(e)
                event('agent', f'automatic edit only ({why})', o['id'])
            except Exception as e:
                why = f'Claude answer unusable: {e}'
                event('agent', f'automatic edit only ({why})', o['id'])
        skin_max = float(st['editing'].get('skin_smooth_max', 0.2))
        passport = jl(o['package'], {}).get('kind') == 'passport'
        for t, d in zip(todo, deltas):
            recipe = imaging.combine(t['auto'], d, skin_max)
            flags = [f for f in (d.get('flags') or []) if isinstance(f, str)][:5]
            note = str(d.get('note') or why or '')[:140]
            if passport and not t['faces']:
                flags.insert(0, 'no_face')
                note = 'No face found for the passport photo. Use a straight on photo.'
            _render_edit(o, t['p'], recipe, t['faces'], source, flags, note, auto={'auto': t['auto'], 'faces': t['faces'], 'agent': recipe})
        event('edit', f'{len(todo)} photo(s) edited ({source})', o['id'])
    o = _order(o['id'])
    if o['status'] != 'editing':
        return
    # 7 Dec 2026, the owner: "just the image will come, rest everything should be done by the AI", "the inputs from
    # their side will be very low". So the order prints by itself; it waits for a person only when the studio asked
    # for a check on every order, or your agent saw a problem (closed eyes, blur, a mark left), or a passport has no face.
    held = [e for e in q('SELECT flags FROM edits WHERE order_id=?', (o['id'],)) if [f for f in jl(e['flags'], []) if f != 'photoshop']]
    if st['editing'].get('approve_before_print', False) or held:
        set_order(o['id'], status='review')
        if held and not st['editing'].get('approve_before_print', False):
            event('agent', f'{len(held)} photo(s) need a look before printing', o['id'])
    else:
        approve(o['id'])
        event('agent', 'nothing to worry about: printing by itself', o['id'])


LOOK_NEUTRAL = dict(NEUTRAL, sharpen=0.0)        # the studio look has its own sharpening


def _look_photo(o, p, mode, recipe=None, source='studio', extra_flags=(), agent_note='', degrees=0.0):
    """The studio look on one photo of an order: the engine's picture becomes the base, the recipe goes on top."""
    st = settings()
    pk = jl(o['package'], {})
    im = imaging.load(p['orig'])                     # the whole camera photo: prints up to 12x18 keep every pixel
    out, info = studio.edit(im, pk.get('kind') or 'print', mode, degrees)
    base = session_dir(o['session_id'], 'edited', f"{o['id']}_{p['id']}_base.jpg")
    imaging.save_jpeg(out, base, quality=95)
    auto = {'look': True, 'mode': mode, 'base': base, 'faces': info['faces'], 'people': info.get('people'),
            'kind': info.get('kind'), 'info': info, 'auto': LOOK_NEUTRAL, 'level': float(degrees or 0)}
    flags = list(dict.fromkeys(list(info['flags']) + [f for f in extra_flags if f]))[:6]
    note = info['note'] + (f'. {agent_note}' if agent_note else '')
    _render_edit(o, p, imaging.clamp_recipe(recipe or LOOK_NEUTRAL, 0.4), info['faces'], source, flags, note[:240], auto=auto)
    return info


def _edit_look(o, todo, st):
    """Every photo of a paid order through the studio look, then your agent's quick look for closed eyes and blur."""
    infos = []
    for t in todo:
        if _order(o['id'])['status'] in ('void', 'given'):
            return
        infos.append(_look_photo(o, t['p'], 'auto'))
    if st['editing'].get('ai'):
        try:                                          # flags only: the look itself is the studio's, not nudged
            pics = [Image.open(_edit_row(o['id'], t['p']['id'])['preview']).convert('RGB') for t in todo]
            for t, d in zip(todo, agent.review(pics)):
                fl = [f for f in (d.get('flags') or []) if isinstance(f, str)][:3]
                if fl:
                    e = _edit_row(o['id'], t['p']['id'])
                    x('UPDATE edits SET flags=?, version=version+1 WHERE id=?', (_dumps(list(dict.fromkeys(jl(e['flags'], []) + fl))), e['id']))
        except agent.ClaudeUnavailable as e:
            event('agent', f'no check for closed eyes or blur ({e})', o['id'])
        except Exception as e:
            event('agent', f'no check for closed eyes or blur (answer unusable: {e})', o['id'])
    event('edit', f'{len(todo)} photo(s) edited (studio look)', o['id'])


WORKING = set()                                  # (order, photo) the studio look is redoing in the background


def _busy(order_id):
    return [pid for (oid, pid) in list(WORKING) if oid == order_id]


def approve(order_id):
    o = _order(order_id)
    if o['status'] not in ('review', 'editing'):
        raise ValueError(f'order is {o["status"]}')
    waiting = [e for e in q('SELECT flags FROM edits WHERE order_id=?', (order_id,)) if 'photoshop' in jl(e['flags'], [])]
    if waiting:
        raise ValueError(f"{len(waiting)} photo{'s are' if len(waiting) > 1 else ' is'} waiting for the Photoshop edit")
    if _busy(order_id):
        raise ValueError('a photo is still being edited, a few seconds more')
    pkg = jl(o['package'], {})
    from . import staff
    by = staff.who()[2] or None
    sid = staff.who()[0]
    code = staff.code_of(q1('SELECT * FROM staff WHERE id=?', (sid,)) if sid else None) or None
    if pkg.get('kind') == 'digital':
        set_order(order_id, status='sending', error=None, approved_by=by, approved_code=code)
        enqueue(order_id, 'deliver')
    else:
        set_order(order_id, status='printing', error=None, approved_by=by, approved_code=code)
        enqueue(order_id, 'print')
    event('approve', 'edits approved', order_id)


NUDGES = {'brighter': ('exposure', 0.25), 'darker': ('exposure', -0.25), 'warmer': ('warmth', 0.04), 'cooler': ('warmth', -0.04),
          'smoother': ('skin_smooth', 0.08), 'natural': ('skin_smooth', -1.0)}


def edit_photo(order_id, photo_id, action, custom=None):
    """Staff touch on one photo while reviewing: brighter, darker, warmer, cooler, smoother, natural (no smoothing),
    original (no edit, only the crop), auto (automatic edit only), redo (ask the agent again)."""
    o = _order(order_id)
    if o['status'] not in ('review', 'editing', 'printing', 'sending', 'ready', 'given'):
        raise ValueError('this order is not edited yet')
    e = _edit_row(order_id, photo_id)
    p = q1('SELECT * FROM photos WHERE id=?', (photo_id,))
    if not e or not p:
        raise ValueError('no edit for this photo')
    auto = jl(e['auto'], {})
    fl = auto.get('faces') or []
    if auto.get('look') and action in ('less', 'auto', 'more', 'original', 'look', 'level'):
        degrees = float(auto.get('level') or 0)
        if action == 'level':                         # Level: the photo turned straight, the corners painted
            degrees = max(-15.0, min(15.0, round(float((custom or {}).get('degrees') or 0), 1)))
            mode = auto.get('mode') if auto.get('mode') in ('less', 'auto', 'more') else 'auto'
        else:
            mode = 'auto' if action == 'look' else action
        if (order_id, photo_id) in WORKING:
            raise ValueError('this photo is being edited, a few seconds more')
        if action != 'level':
            studio.note_choice(auto.get('kind'), {'auto': 'look'}.get(mode, mode))
        keep = None if mode == 'original' else jl(e['recipe'], {})
        WORKING.add((order_id, photo_id))
        x('UPDATE edits SET note=?, version=version+1 WHERE id=?', ('Working on it\u2026', e['id']))
        x('UPDATE orders SET version=COALESCE(version,1)+1 WHERE id=?', (order_id,))

        def run():
            try:
                _look_photo(o, p, mode, keep, 'studio' if mode != 'original' else 'original', [f for f in jl(e['flags'], []) if f in ('eyes_closed', 'blur', 'blurry')],
                            degrees=degrees if mode != 'original' else 0.0)
                x("DELETE FROM prints WHERE order_id=? AND photo_id=? AND status IN ('ready','new')", (order_id, photo_id))
                event('edit', f'photo {photo_id}: ' + (f'levelled {degrees:g} degrees' if action == 'level' else mode), order_id)
            except Exception as ex:
                log.exception('studio look on photo %s', photo_id)
                x('UPDATE edits SET note=?, version=version+1 WHERE id=?', (f'Could not redo it: {ex}'[:200], e['id']))
            finally:
                WORKING.discard((order_id, photo_id))
                x('UPDATE orders SET version=COALESCE(version,1)+1 WHERE id=?', (order_id,))
                from .common import bump
                bump()
        threading.Thread(target=run, name=f'look-{photo_id}', daemon=True).start()
        return
    if action == 'photoshop':
        fl_ = [f for f in jl(e['flags'], []) if f != 'photoshop'] + ['photoshop']
        x('UPDATE edits SET flags=?, version=version+1 WHERE id=?', (_dumps(fl_), e['id']))
        if o['status'] != 'review':
            set_order(order_id, status='review')
        studio.note_choice(auto.get('kind'), 'photoshop')
        event('edit', f'photo {photo_id}: needs Photoshop', order_id)
        return
    if action == 'redo':
        if o['status'] != 'review':
            raise ValueError('redo works while reviewing')
        x('DELETE FROM edits WHERE id=?', (e['id'],))
        set_order(order_id, status='editing')
        enqueue(order_id, 'edit')
        return
    recipe = jl(e['recipe'], {})
    skin_max = float(settings()['editing'].get('skin_smooth_max', 0.2))
    source = e['source'] or 'auto'
    if action in NUDGES:
        k, v = NUDGES[action]
        recipe[k] = recipe.get(k, 0) + v
        recipe = imaging.clamp_recipe(recipe, max(skin_max, 0.3) if action == 'smoother' else skin_max)
        source = source.split(' ')[0] + ' + staff'
    elif action == 'original':
        recipe = dict(NEUTRAL, sharpen=0.0)
        source = 'original'
    elif action == 'auto':
        recipe = imaging.clamp_recipe(auto.get('auto') or NEUTRAL, skin_max)
        source = 'auto'
    elif action == 'set':
        recipe = imaging.clamp_recipe(dict(recipe, **(custom or {})), max(skin_max, 0.4))
        source = source.split(' ')[0] + ' + staff'
    else:
        raise ValueError('unknown action')
    _render_edit(o, p, recipe, fl, source, jl(e['flags'], []), e['note'])
    # prints made from the old edit must be made again
    x("DELETE FROM prints WHERE order_id=? AND photo_id=? AND status IN ('ready','new')", (order_id, photo_id))
    event('edit', f'photo {photo_id}: {action}', order_id)


# ---------------------------------------------------------------- print

def _fit(im, aspect):
    """The middle of a picture at width / height = aspect (an editor's passport photo is cut already; this only
    trims what does not fit the stamp's shape)."""
    w, h = im.size
    if w / h > aspect:
        nw = int(round(h * aspect))
        return im.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    nh = int(round(w / aspect))
    return im.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))


def extra_packages(o):
    """The other packages the customer chose beside the main one (18 Dec 2026: "one or multiple"), as [(n, pkg)]:
    each one's prints are made too. A package taken off the list since is skipped; digital ones have no prints."""
    from .common import package_by_id
    out = []
    for i in jl(o.get('items'), []):
        if i.get('package'):
            pk = package_by_id(i['package'])
            if pk and pk.get('kind') not in ('digital', 'invoice'):
                out.append((len(out) + 2, pk))
    return out


def _print_rows_for(o, pkg, photo_ids, copies, reprint_id, insert=True, pkg_no=None):
    """Makes the print files (once) and their rows. insert False: only the files again, at the same paths.
    pkg_no: the 2nd, 3rd... package chosen (its files are named apart, its rows carry the package id)."""
    st = settings()
    dpi = int(st['printing'].get('dpi') or 300)
    s = q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) or {}
    bill = o['bill_no'] or f"ORDER{o['id']}"
    tag = (f"_R{reprint_id}" if reprint_id else '') + (f"_P{pkg_no}" if pkg_no else '')
    all_ids = jl(o['photo_ids'], [])
    n = len(all_ids)
    for pid in photo_ids:
        e = _edit_row(o['id'], pid)
        if not e or not os.path.exists(e['edited'] or ''):
            raise RuntimeError(f'photo {pid} has no edit yet')
        idx = all_ids.index(pid) + 1 if pid in all_ids else 0
        ea = jl(e['auto'], {}) or {}
        faces = ea.get('faces_edit') or ea.get('faces') or []
        im = Image.open(e['edited']).convert('RGB')
        if ea.get('look') and pkg.get('kind') == 'passport':     # the studio's passport: white, levelled, 8 on a sheet
            _, _, one, sheet, _ = studio.passport(im, pkg)
            size = sheet['size']
            out, _ = studio.passport_sheet(one, sheet, dpi, f"{bill}   {s.get('name') or ''}   {idx:02d}")
            name = f"{bill}{tag}_{idx:02d}_passport_{size}.jpg"
            cp = copies or int(pkg.get('sheets') or 1)
        elif ea.get('look'):                                   # heads and feet kept, the studio logo on it
            size = pkg.get('print_size', '6x4')
            out = studio.print_file(im, size, dpi, faces, ea.get('people'))
            name = f"{bill}{tag}_{idx:02d}of{n:02d}_{size}.jpg"
            cp = copies or int(pkg.get('copies') or 1)
        elif pkg.get('kind') == 'passport' and e['source'] == 'editor':   # the editor's passport photo, as made
            size = pkg.get('sheet_size', '6x4')
            wmm, hmm, _ = PASSPORT_SPECS.get(pkg.get('spec') or '35x45', PASSPORT_SPECS['35x45'])
            one = _fit(im, wmm / hmm)
            out, _ = imaging.passport_sheet(one, pkg.get('spec', '35x45'), size, dpi, f"{bill}   {s.get('name') or ''}   {idx:02d}")
            name = f"{bill}{tag}_{idx:02d}_passport_{size}.jpg"
            cp = copies or int(pkg.get('sheets') or 1)
        elif pkg.get('kind') == 'passport':
            size = pkg.get('sheet_size', '6x4')
            one = imaging.passport_crop(im, pkg.get('spec', '35x45'), faces, bool(pkg.get('white_background')))
            out, _ = imaging.passport_sheet(one, pkg.get('spec', '35x45'), size, dpi, f"{bill}   {s.get('name') or ''}   {idx:02d}")
            name = f"{bill}{tag}_{idx:02d}_passport_{size}.jpg"
            cp = copies or int(pkg.get('sheets') or 1)
        else:
            size = pkg.get('print_size', '6x4')
            out = imaging.render_print(im, size, dpi, faces, 0.15)
            name = f"{bill}{tag}_{idx:02d}of{n:02d}_{size}.jpg"
            cp = copies or int(pkg.get('copies') or 1)
        path = session_dir(o['session_id'], 'print', name)
        imaging.save_jpeg(out, path, quality=95, dpi=dpi)
        if not insert:
            continue
        x('INSERT INTO prints(order_id, photo_id, file, size, copies, status, reprint_id, created_at, updated_at, pkg) VALUES(?,?,?,?,?,?,?,?,?,?)',
          (o['id'], pid, path, size, cp, 'ready', reprint_id, now_s(), now_s(), pkg.get('id') if pkg_no else None))


def do_print(job):
    o = _order(job['order_id'])
    if o['status'] == 'void':
        return
    pkg = jl(o['package'], {})
    rid = job.get('reprint_id')
    if pkg.get('kind') == 'digital' and not rid:
        set_order(o['id'], status='sending')
        enqueue(o['id'], 'deliver')
        return
    cond = 'reprint_id=?' if rid else 'reprint_id IS NULL'
    args = (o['id'], rid) if rid else (o['id'],)
    rows = q(f'SELECT * FROM prints WHERE order_id=? AND {cond} ORDER BY id', args)
    want = jl(o['photo_ids'], [])
    copies = None
    if rid:
        r = q1('SELECT * FROM reprints WHERE id=?', (rid,))
        want, copies = jl(r['photo_ids'], []), int(r['copies'] or 1)
    have = {r['photo_id'] for r in rows if not r.get('pkg')}
    missing = [p for p in want if p not in have]
    made = False
    if missing:
        _print_rows_for(o, pkg, missing, copies, rid)
        made = True
    if not rid:                                   # every other package chosen gets its own prints too
        for k, pk in extra_packages(o):
            got = {r['photo_id'] for r in rows if r.get('pkg') == pk['id']}
            miss = [p for p in want if p not in got]
            if miss:
                _print_rows_for(o, pk, miss, None, None, pkg_no=k)
                made = True
    if made:
        rows = q(f'SELECT * FROM prints WHERE order_id=? AND {cond} ORDER BY id', args)
    from . import editors
    waiting = editors.share_prints(o['id'])                        # 4 Print, for the person at the printer
    if any(r['status'] == 'unknown' for r in rows):
        raise Waiting('the power or the program stopped while a print was going out: check the printer, then say if it came out')
    s = q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) or {}
    total = len(rows)
    for i, r in enumerate(rows):
        if r['status'] == 'sent':
            continue
        if _order(o['id'])['status'] == 'void':            # voided while printing: stop here
            return
        x("UPDATE prints SET status='sending', updated_at=? WHERE id=?", (now_s(), r['id']))
        doc = f"{o['bill_no']} {i + 1}of{total} {s.get('name') or ''}".strip()
        try:
            detail = printing.send(r['file'], r['size'], r['copies'], doc)
        except printing.PrintUnsure as e:
            x("UPDATE prints SET status='unknown', detail=?, updated_at=? WHERE id=?", (str(e)[:300], now_s(), r['id']))
            raise Waiting(f'{e}: check the printer, then say if it came out')
        except Exception as e:
            x("UPDATE prints SET status='ready', detail=?, updated_at=? WHERE id=?", (str(e)[:300], now_s(), r['id']))
            raise
        x("UPDATE prints SET status='sent', detail=?, updated_at=? WHERE id=?", (detail[:300], now_s(), r['id']))
    event('print', f'{total} print file(s) sent' + (f' (reprint {rid})' if rid else '') +
          (f'; {waiting} not in the print folder yet: trying again every 30 seconds' if waiting else ''), o['id'])
    if not rid:
        o = _order(o['id'])
        if o['status'] == 'printing':
            set_order(o['id'], status='sending')
            enqueue(o['id'], 'deliver')


def remake_print(order_id, pid):
    """The editor saved a photo again after it went to print (editors._saved_again): its print file is made again at
    the same path and put in the print folder again under the same name. Never sent to a printer again by itself.
    Returns how many print files were made again."""
    o = _order(order_id)
    rows = q('SELECT * FROM prints WHERE order_id=? AND photo_id=? AND reprint_id IS NULL', (order_id, pid))
    if not rows:
        return 0
    from . import editors
    editors._cols()
    main = [r for r in rows if not r.get('pkg')]
    if main:
        _print_rows_for(o, jl(o['package'], {}), [pid], main[0]['copies'], None, insert=False)
    for k, pk in extra_packages(o):
        mine = [r for r in rows if r.get('pkg') == pk['id']]
        if mine:
            _print_rows_for(o, pk, [pid], mine[0]['copies'], None, insert=False, pkg_no=k)
    for r in rows:                     # our own earlier copies in the print and Noritsu folders may be written over
        for f in (r.get('shared'), r.get('noritsu')):
            if f and os.path.isabs(str(f)):
                editors.REPLACE.add(f)
    # the corrected file goes to the print folder and to Noritsu again (Noritsu kept the old edit before); the day's
    # print count stays on the day it first printed (updated_at is left alone)
    x('UPDATE prints SET shared=NULL, noritsu=NULL WHERE order_id=? AND photo_id=? AND reprint_id IS NULL', (order_id, pid))
    editors.share_prints(order_id)
    editors.share_noritsu(order_id)
    return len(rows)


def confirm_prints(order_id, came_out):
    x(f"UPDATE prints SET status=?, updated_at=? WHERE order_id=? AND status='unknown'", ('sent' if came_out else 'ready', now_s(), order_id))
    x("UPDATE jobs SET status='queued', error=NULL, updated_at=? WHERE order_id=? AND status='waiting'", (now_s(), order_id))
    set_order(order_id, error=None)
    event('print', 'staff: the print came out' if came_out else 'staff: print again', order_id)


def create_reprint(order_id, photo_ids, copies, reason, amount=0.0, method=''):
    o = _order(order_id)
    if o['status'] in ('picked', 'billed', 'paid', 'editing', 'void'):
        raise ValueError('reprints are for orders already edited')
    ids = [int(p) for p in photo_ids if int(p) in jl(o['photo_ids'], [])]
    if not ids:
        raise ValueError('choose the photos to print again')
    from . import staff
    rid = x('INSERT INTO reprints(order_id, photo_ids, copies, reason, amount, pay_method, created_at, made_by) VALUES(?,?,?,?,?,?,?,?)',
            (order_id, _dumps(ids), max(1, int(copies or 1)), (reason or '')[:200], float(amount or 0), method or '', now_s(), staff.who()[2] or None))
    enqueue(order_id, 'print', reprint_id=rid)
    event('reprint', f'{len(ids)} photo(s) x {copies}: {reason}' + (f' (charged {amount})' if amount else ' (free)'), order_id)
    return rid


# ---------------------------------------------------------------- deliver

def file_name(o, s, i, n):
    """A digital copy's name. Settings, Editing, Digital file names: 'bill' gives RP2611-0007_01; 'studio' gives the
    studio's own way, the bill, the date of birth on passports, the phone and the editor's code (MG1126117 9876543210
    sh), with the photo's number when the order has more than one."""
    if settings()['editing'].get('file_names') != 'studio':
        return f"{o['bill_no']}_{i + 1:02d}"
    phone = re.sub(r'\D', '', (s or {}).get('phone') or '')[-10:]
    dob = ''
    if jl(o['package'], {}).get('kind') == 'passport' and (s or {}).get('dob'):
        y, m_, d = s['dob'].split('-')
        dob = f'{d}-{m_}-{y}'
    bits = [o['bill_no'] + (f'-{i + 1:02d}' if n > 1 else ''), dob, phone, o.get('approved_code') or '']
    return re.sub(r'[\\/:*?"<>|]', '', ' '.join(b for b in bits if b))


def export_files(o):
    """The digital copies, named by bill number, in one folder per bill (staff drag these into WhatsApp)."""
    ids = jl(o['photo_ids'], [])
    sess = q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) or {}
    folder = session_dir(o['session_id'], 'export', o['bill_no'] or str(o['id']))
    pkg = jl(o['package'], {})
    long_edge = int(settings()['editing'].get('digital_long_edge') or 4000) if pkg.get('kind') == 'digital' else 2048
    out = []
    for i, pid in enumerate(ids):
        e = _edit_row(o['id'], pid)
        if not e or not os.path.exists(e['edited'] or ''):
            continue
        stem = file_name(o, sess, i, len(ids))
        sep = ' ' if settings()['editing'].get('file_names') == 'studio' else '_'
        dest = os.path.join(folder, f"{stem}.jpg")
        if (jl(e['auto'], {}) or {}).get('look'):
            fresh = os.path.exists(dest) and os.path.getmtime(dest) >= os.path.getmtime(e['edited'])
            im = None if fresh else Image.open(e['edited']).convert('RGB')
            if pkg.get('kind') == 'passport':             # the files offices ask for on their forms
                names = [os.path.join(folder, f"{stem}{sep}{n}.jpg") for n in ('35x45', '2x2in', '30x40')]
                if fresh and all(os.path.exists(n) for n in names):
                    out += names
                    continue
                im = im or Image.open(e['edited']).convert('RGB')
                master, digital, _, _, _ = studio.passport(im, pkg)
                imaging.save_jpeg(master, dest, quality=95)
                out.append(dest)
                for name, pic in digital:
                    out.append(imaging.save_jpeg(pic, os.path.join(folder, f"{stem}{sep}{name}.jpg"), quality=95, dpi=300))
                continue
            if not fresh:
                imaging.save_jpeg(studio.digital_copy(im, long_edge), dest, quality=92)
            out.append(dest)
            continue
        if not os.path.exists(dest) or os.path.getmtime(dest) < os.path.getmtime(e['edited']):
            import shutil
            shutil.copyfile(e['edited'], dest + '.part')
            os.replace(dest + '.part', dest)
        out.append(dest)
        if pkg.get('kind') == 'passport' and e['source'] == 'editor':   # the files offices ask for, from the editor's photo
            im = None
            for nm, (ww, hh) in (('35x45', (413, 531)), ('2x2in', (600, 600)), ('30x40', (354, 472))):
                f = os.path.join(folder, f"{stem}{sep}{nm}.jpg")
                if not os.path.exists(f) or os.path.getmtime(f) < os.path.getmtime(e['edited']):
                    im = im or Image.open(e['edited']).convert('RGB')
                    imaging.save_jpeg(_fit(im, ww / hh).resize((ww, hh), Image.LANCZOS), f, quality=95, dpi=300)
                out.append(f)
    return folder, out


def _delivery(oid, channel, status, detail):
    x('INSERT INTO deliveries(order_id, channel, status, detail, created_at, updated_at) VALUES(?,?,?,?,?,?) '
      'ON CONFLICT(order_id, channel) DO UPDATE SET status=excluded.status, detail=excluded.detail, updated_at=excluded.updated_at',
      (oid, channel, status, (detail or '')[:400], now_s(), now_s()))


def do_deliver(job, only=None):
    o = _order(job['order_id'])
    if o['status'] == 'void':
        return
    st = settings()
    pkg = jl(o['package'], {})
    s = q1('SELECT * FROM sessions WHERE id=?', (o['session_id'],)) or {}
    if only is None:
        try:                                          # 5 Bank: the customer's details and finished photos
            from . import editors
            editors.bank_save(o)
        except Exception as e:
            log.error('bank: %s', e)
            event('bank', f'not saved in the bank: {e}', o['id'])
    folder, files = export_files(o) if pkg.get('digital', True) else (None, [])
    errors = []
    have = {d['channel']: d for d in q('SELECT * FROM deliveries WHERE order_id=?', (o['id'],))}
    if files:
        if st['email'].get('enabled') and s.get('email') and (only in (None, 'email')):
            if have.get('email', {}).get('status') != 'sent' or only == 'email':
                try:
                    _delivery(o['id'], 'email', 'sent', delivery.send_email(o, s, files, bill_path(o['id'])))
                except Exception as e:
                    _delivery(o['id'], 'email', 'failed', str(e))
                    errors.append(str(e))
        mode = st['whatsapp'].get('mode', 'assisted')
        if s.get('phone') and only in (None, 'whatsapp'):
            if mode == 'cloud' and (have.get('whatsapp', {}).get('status') != 'sent' or only == 'whatsapp'):
                try:
                    _delivery(o['id'], 'whatsapp', 'sent', delivery.send_whatsapp_cloud(o, s, files, fresh=(only == 'whatsapp')))
                except Exception as e:
                    _delivery(o['id'], 'whatsapp', 'failed', str(e))
                    errors.append(str(e))
            elif mode == 'assisted' and 'whatsapp' not in have:
                _delivery(o['id'], 'whatsapp', 'todo', 'staff to send from the pickup screen')
    if errors and job.get('attempts', 1) < 3 and only is None:
        raise Retry('; '.join(errors))
    o = _order(o['id'])
    if o['status'] == 'sending':
        from .editors import WAIT_NOTE                # print files still waiting for the print folder: still said
        keep = o['error'] if WAIT_NOTE in (o['error'] or '') else None
        set_order(o['id'], status='ready', ready_at=now_s(), error='; '.join(errors) or keep)
        event('ready', 'ready for the customer' + (f' (not sent: {"; ".join(errors)})' if errors else ''), o['id'])
    elif errors:
        set_order(o['id'], error='; '.join(errors))


def resend(order_id, channel):
    do_deliver({'order_id': order_id, 'attempts': 9}, only=channel)


HANDLERS = {'edit': do_edit, 'print': do_print, 'deliver': do_deliver}


class Runner(threading.Thread):
    def __init__(self, kinds, name):
        super().__init__(name=name, daemon=True)
        self.kinds = kinds
        self.stop = threading.Event()

    def run(self):
        while not self.stop.is_set():
            try:
                job = claim(self.kinds)
            except Exception:
                log.exception('claim failed')
                time.sleep(2)
                continue
            if not job:
                self.stop.wait(0.7)
                continue
            try:
                self._run(job)
            except Exception:
                log.exception('runner could not record job %s', job.get('id'))
                time.sleep(2)

    def _run(self, job):
        try:
            HANDLERS[job['kind']](job)
            x("UPDATE jobs SET status='done', error=NULL, updated_at=? WHERE id=?", (now_s(), job['id']))
            if job.get('error') and str(job['error']).startswith(SHARE_NOTE):     # the folder is back
                o = q1('SELECT error FROM orders WHERE id=?', (job['order_id'],)) or {}
                if str(o.get('error') or '').startswith(SHARE_NOTE):
                    set_order(job['order_id'], error=None)
                event(job['kind'], 'the studio folder is back: carried on', job['order_id'])
        except ShareDown as e:                       # never given up: again in 30 seconds, the order says why
            msg = f'{SHARE_NOTE}{e}: trying again every 30 seconds'
            ra = (now() + dt.timedelta(seconds=30)).isoformat(sep=' ')
            x("UPDATE jobs SET status='queued', attempts=0, error=?, run_after=?, updated_at=? WHERE id=?", (msg[:500], ra, now_s(), job['id']))
            o = q1('SELECT error FROM orders WHERE id=?', (job['order_id'],)) or {}
            if o.get('error') != msg[:500]:
                set_order(job['order_id'], error=msg[:500])
                event('waiting', msg, job['order_id'])
                log.warning('job %s %s: %s', job['id'], job['kind'], msg)
        except Waiting as e:
            x("UPDATE jobs SET status='waiting', error=?, updated_at=? WHERE id=?", (str(e), now_s(), job['id']))
            set_order(job['order_id'], error=str(e))
            event('waiting', str(e), job['order_id'])
        except Exception as e:
            msg = str(e) or type(e).__name__
            log.error('job %s %s failed: %s\n%s', job['id'], job['kind'], msg, traceback.format_exc())
            if job['attempts'] < 3 and not isinstance(e, (ValueError,)):
                ra = (now() + dt.timedelta(seconds=20 * job['attempts'])).isoformat(sep=' ')
                x("UPDATE jobs SET status='queued', error=?, run_after=?, updated_at=? WHERE id=?", (msg[:500], ra, now_s(), job['id']))
            else:
                x("UPDATE jobs SET status='failed', error=?, updated_at=? WHERE id=?", (msg[:500], now_s(), job['id']))
                set_order(job['order_id'], error=f"{job['kind']} failed: {msg[:300]}")
                event('failed', f"{job['kind']}: {msg[:200]}", job['order_id'])


def retry(order_id):
    x("UPDATE jobs SET status='queued', attempts=0, error=NULL, run_after=NULL, updated_at=? WHERE order_id=? AND status IN ('failed','waiting')",
      (now_s(), order_id))
    set_order(order_id, error=None)
