// RedPhoto Studio admin: every install, its day, health and activity, and the owner's buttons
// (Update now, Restart, Send logs, automatic updates), and the support chat with each studio (its staff and its
// agent). Text from the apps is only ever set as text, never as HTML.
(() => {
  const KEY = 'redphoto-admin-pass';
  const NAME = 'redphoto-admin-name';
  const $ = (id) => document.getElementById(id);
  let pass = sessionStorage.getItem(KEY) || '';
  let data = null;
  let openMenu = null;

  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? '' : v);
    }
    for (const kid of kids.flat()) {
      if (kid === null || kid === undefined || kid === false) continue;
      el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    }
    return el;
  }

  async function api(path, body) {
    const r = await fetch(path, {
      method: body ? 'POST' : 'GET',
      headers: { authorization: `Bearer ${pass}`, ...(body ? { 'content-type': 'application/json' } : {}) },
      body: body ? JSON.stringify(body) : undefined,
    });
    let d = {};
    try { d = await r.json(); } catch { d = {}; }
    if (r.status === 401 || r.status === 429) { gate(d.error || 'Wrong passcode'); throw new Error(d.error || 'passcode'); }
    if (!r.ok) throw new Error(d.error || `error ${r.status}`);
    return d;
  }

  function gate(msg) {
    sessionStorage.removeItem(KEY);
    pass = '';
    $('board').hidden = true;
    $('gate').hidden = false;
    $('err').hidden = !msg;
    $('err').textContent = msg || '';
    $('pass').focus();
  }

  // times: the Worker's are UTC ("2026-12-06 10:20:11"); the app's own are the studio's clock
  const utc = (s) => (s ? new Date(s.replace(' ', 'T') + (/[zZ]|[+-]\d\d:?\d\d$/.test(s) ? '' : 'Z')) : null);
  function ago(s) {
    const d = utc(s);
    if (!d) return '';
    const m = Math.round((Date.now() - d.getTime()) / 60000);
    if (m < 1) return 'just now';
    if (m < 60) return `${m} min ago`;
    if (m < 60 * 24) return `${Math.round(m / 60)} h ago`;
    return d.toLocaleDateString('en-IN', { day: 'numeric', month: 'short' });
  }
  const when = (s) => { const d = utc(s); return d ? d.toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : ''; };
  const newer = (a, b) => { const x = String(a).split('.').map(Number), y = String(b).split('.').map(Number); for (let i = 0; i < 3; i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0); return false; };
  const money = (v, c) => `${c || '₹'}${Math.round(Number(v) || 0).toLocaleString('en-IN')}`;

  const UPD = {
    checking: 'Looking for an update', downloading: 'Downloading the update', ready: 'Update downloaded, goes in at a quiet moment',
    waiting: 'Update waits for printing to finish', installing: 'Installing the update', error: 'Update problem', idle: '',
  };
  const CMD = { update: 'Update now', restart: 'Restart', logs: 'Send logs', check: 'Look for an update' };
  const STATUS = { waiting: 'waiting for the app', sent: 'the app has it', started: 'started', 'waiting-idle': 'waits for printing to finish', done: 'done', failed: 'failed', cancelled: 'cancelled' };

  async function load() {
    data = await api('/api/admin/installs');
    render();
  }

  function render() {
    const rel = data.release || {};
    const r = rel.release;
    const box = $('release');
    box.replaceChildren(...[
      h('div', { class: 'grow' },
        r && r.version
          ? [h('b', {}, `Newest version ${r.version}`), h('span', { class: 'muted' }, ` on GitHub, ${when(r.published)}`)]
          : h('span', { class: 'muted' }, 'No version on GitHub yet'),
        rel.error ? h('div', { class: 'small', style: 'color:var(--bad)' }, `Update feed: ${rel.error}`) : null),
      h('button', { onclick: async (e) => { e.target.disabled = true; try { await api('/api/admin/release?fresh=1'); await load(); } finally { e.target.disabled = false; } } }, 'Check GitHub'),
      data.installs.length > 1 ? h('button', { class: 'primary', onclick: () => command('all', 'update', 'Update every copy to the newest version now?') }, 'Update all') : null,
    ].filter(Boolean));                                // replaceChildren writes a null as the word "null"
    $('empty').hidden = data.installs.length > 0;
    const unread = data.installs.reduce((n, i) => n + ((i.chat && i.chat.n) || 0), 0);
    document.title = `${unread ? `(${unread}) ` : ''}RedPhoto Studio admin`;
    $('list').replaceChildren(...data.installs.map((i) => card(i, r)));
  }

  function card(i, rel) {
    const s = i.state || {};
    const day = s.day || {};
    const cur = s.currency || '₹';
    const online = (Date.now() - (utc(i.last_seen)?.getTime() || 0)) < 3 * 60000;
    const up = s.update || {};
    const upText = UPD[up.state] || '';
    const updating = ['downloading', 'installing', 'waiting'].includes(up.state);
    const pill = updating ? h('span', { class: 'pill busy' }, up.state === 'downloading' && up.progress ? `Downloading ${up.progress}%` : upText)
      : online ? (s.server && s.server.up === false ? h('span', { class: 'pill bad' }, 'App open, studio server stopped') : h('span', { class: 'pill on' }, 'Online'))
        : h('span', { class: 'pill off' }, `Offline since ${when(i.last_seen)}`);
    const behind = rel && rel.version && newer(rel.version, i.version);
    const checks = Array.isArray(s.checks) ? s.checks : [];
    const badChecks = checks.filter((c) => !c.ok);
    const comps = Array.isArray(s.computers) ? s.computers : [];
    const errs = i.day && i.day.errors ? i.day.errors.n : 0;
    const title = i.label || s.studio || i.studio || 'RedPhoto Studio';
    const pending = (i.commands || []).filter((c) => !['done', 'failed', 'cancelled'].includes(c.status));
    const ch = i.chat || null;
    const from = ch ? (ch.last_role === 'agent' ? 'Their agent' : ch.last_role === 'app' ? 'The app' : `${ch.last_who || 'Staff'} (staff)`) : '';
    const recent = (i.commands || []).slice(0, 3);

    const more = h('div', { class: 'more' });
    const menuBtn = h('button', { onclick: (e) => { e.stopPropagation(); toggleMenu(more, i); } }, 'More');
    more.append(menuBtn);

    return h('li', { class: 'card' },
      h('div', { class: 'c-head' },
        h('div', { class: 'grow' },
          h('h2', {}, title),
          h('p', { class: 'muted small' }, [i.computer, i.win_user, [i.city, i.country].filter(Boolean).join(', ')].filter(Boolean).join(' · '))),
        pill),
      h('div', { class: 'ver' },
        h('span', {}, 'Version ', h('b', {}, i.version)),
        behind ? h('span', { class: 'pill warn' }, `${rel.version} is out`) : h('span', { class: 'muted small' }, 'newest'),
        h('span', { class: 'muted small' }, i.auto ? 'Updates by itself' : 'Automatic updates off'),
        up.state === 'error' && up.error ? h('span', { class: 'small', style: 'color:var(--bad)' }, `Update: ${up.error}`) : null,
        up.state === 'ready' ? h('span', { class: 'muted small' }, `${up.version} downloaded`) : null),
      h('div', { class: 'day' },
        num(day.customers, 'Customers'), num(day.orders, 'Orders'), num(money(day.paid_total, cur), `Paid (${day.paid || 0})`),
        num(day.edits, 'Edited'), num(day.prints, 'Printed'), num(day.sent, 'Sent'), num(errs, 'Errors today', errs > 0)),
      h('div', { class: 'rows' },
        h('div', { class: 'row' }, h('span', {}, 'Health'),
          h('span', {}, checks.length ? (badChecks.length ? badChecks.map((c) => h('div', {}, h('i', { class: 'dot bad' }), `${c.name}: ${c.text}`)) : [h('i', { class: 'dot' }), `All ${checks.length} checks fine`]) : 'not reported yet')),
        h('div', { class: 'row' }, h('span', {}, 'Computers on'),
          h('span', {}, comps.length ? comps.map((c) => `${c.name || 'a computer'}${c.who ? ` (${c.who})` : ''}`).join(', ') : 'none in the last 10 minutes')),
        s.queue ? h('div', { class: 'row' }, h('span', {}, 'Work now'), h('span', {}, queueText(s.queue))) : null,
        ch ? h('div', { class: 'row' }, h('span', {}, ch.issues ? 'Problem found' : 'New message'),
          h('span', { class: ch.issues ? 'newmsg bad' : 'newmsg' }, `${from}: ${String(ch.last || '').slice(0, 220)}${String(ch.last || '').length > 220 ? '…' : ''}`)) : null,
        h('div', { class: 'row' }, h('span', {}, 'Last report'), h('span', {}, `${ago(i.last_seen)}${s.app && s.app.started ? `, open since ${s.app.started}` : ''}`)),
        recent.length ? h('div', { class: 'row' }, h('span', {}, 'Your commands'),
          h('span', { class: 'cmds' }, recent.map((c) => h('div', {}, `${CMD[c.kind] || c.kind}: ${STATUS[c.status] || c.status}${c.detail ? `, ${c.detail}` : ''} (${ago(c.updated)})`,
            ['waiting', 'sent', 'started', 'waiting-idle'].includes(c.status) ? h('button', { class: 'ghost small', onclick: () => cancel(c.id) }, 'Cancel') : null)))) : null),
      h('div', { class: 'acts' },
        h('button', { class: 'primary', disabled: pending.some((c) => c.kind === 'update') || null, onclick: () => command(i.id, 'update', behind ? `Update ${title} to ${rel.version} now? It waits for any print or send to finish, closes the app, puts the new version in and opens it again (2 to 4 minutes).` : `${title} already has the newest version on GitHub. Ask it to look again anyway?`) }, 'Update now'),
        h('button', { onclick: () => command(i.id, 'restart', `Restart RedPhoto Studio on ${i.computer || 'that computer'}? Staff screens pause for about a minute.`) }, 'Restart'),
        h('button', { onclick: () => command(i.id, 'logs') }, 'Send logs'),
        h('button', { onclick: () => drawer(i, 'chat') }, 'Chat', ch ? h('span', { class: 'badge' }, String(ch.n)) : null),
        h('button', { onclick: () => drawer(i, 'events') }, 'Activity'),
        h('span', { class: 'grow' }),
        more));
  }

  function num(v, label, bad) {
    return h('div', { class: `num${bad ? ' bad' : ''}` }, h('b', {}, v === undefined || v === null ? '0' : String(v)), h('span', {}, label));
  }
  function queueText(qu) {
    const parts = [];
    if (qu.editing) parts.push(`${qu.editing} editing`);
    if (qu.review) parts.push(`${qu.review} to check`);
    if (qu.printing) parts.push(`${qu.printing} printing`);
    if (qu.sending) parts.push(`${qu.sending} sending`);
    if (qu.ready) parts.push(`${qu.ready} ready for pickup`);
    if (qu.stuck) parts.push(`${qu.stuck} stuck, need a person`);
    return parts.length ? parts.join(', ') : 'nothing waiting';
  }

  function toggleMenu(wrap, i) {
    if (openMenu) { openMenu.remove(); const was = openMenu.parentNode === wrap; openMenu = null; if (was) return; }
    const m = h('div', { class: 'menu' },
      h('button', { onclick: () => setAuto(i, !i.auto) }, i.auto ? 'Turn automatic updates off' : 'Turn automatic updates on'),
      h('button', { onclick: () => command(i.id, 'check') }, 'Look for an update now'),
      h('button', { onclick: () => rename(i) }, 'Name this copy'),
      h('button', { onclick: () => drawer(i, 'errors') }, 'Errors'),
      h('button', { onclick: () => drawer(i, 'uploads') }, 'Logs it sent'),
      h('button', { onclick: () => drawer(i, 'commands') }, 'Command history'),
      h('button', { class: 'danger', onclick: () => forget(i) }, 'Take off this list'));
    wrap.append(m);
    openMenu = m;
  }
  document.addEventListener('click', (e) => { if (openMenu && !openMenu.contains(e.target)) { openMenu.remove(); openMenu = null; } });

  async function command(id, kind, ask) {
    if (ask && !confirm(ask)) return;
    try {
      const r = await api('/api/admin/command', { id, kind });
      if (!r.made) alert('That command is already waiting for this copy.');
      await load();
    } catch (e) { alert(e.message); }
  }
  async function cancel(cmd) { try { await api('/api/admin/cancel', { cmd }); await load(); } catch (e) { alert(e.message); } }
  async function setAuto(i, on) { try { await api('/api/admin/auto', { id: i.id, on }); await load(); } catch (e) { alert(e.message); } }
  async function rename(i) {
    const label = prompt('A name for this copy (for example: Paramount front desk)', i.label || '');
    if (label === null) return;
    try { await api('/api/admin/label', { id: i.id, label }); await load(); } catch (e) { alert(e.message); }
  }
  async function forget(i) {
    if (!confirm(`Take ${i.label || i.computer || 'this copy'} off the list, with everything it sent? If it is still in use it comes back at its next report, as new.`)) return;
    try { await api('/api/admin/forget', { id: i.id }); await load(); } catch (e) { alert(e.message); }
  }

  // ------------------------------------------------------------ one install's activity, errors, logs and commands
  const TABS = [['chat', 'Chat'], ['events', 'Activity'], ['errors', 'Errors'], ['uploads', 'Logs it sent'], ['commands', 'Commands']];
  let cur = null;
  let chatTimer = null;
  function drawer(i, tab) {
    if (openMenu) { openMenu.remove(); openMenu = null; }
    clearInterval(chatTimer);
    chatTimer = null;
    cur = i;
    $('d-title').textContent = i.label || (i.state && i.state.studio) || i.studio || 'RedPhoto Studio';
    $('d-sub').textContent = [i.computer, `version ${i.version}`].filter(Boolean).join(' · ');
    $('d-tabs').replaceChildren(...TABS.map(([k, t]) => h('button', { role: 'tab', 'aria-selected': String(k === tab), onclick: () => drawer(i, k) }, t)));
    $('d-body').replaceChildren(h('p', { class: 'muted' }, 'Loading…'));
    $('drawer').classList.toggle('tall', tab === 'chat');           // the chat fills the drawer, its box at the bottom
    if (!$('drawer').open) $('drawer').showModal();
    show(tab, 0);
  }
  $('d-close').addEventListener('click', () => $('drawer').close());
  $('drawer').addEventListener('close', () => { clearInterval(chatTimer); chatTimer = null; load().catch(() => {}); });

  async function show(tab, before) {
    const i = cur;
    const body = $('d-body');
    try {
      if (tab === 'chat') {
        chat(i, body);
        return;
      }
      if (tab === 'events') {
        const r = await api(`/api/admin/events?id=${i.id}&before=${before}`);
        const rows = r.events.map((e) => h('div', { class: 'ev' },
          h('span', { class: 't' }, e.at || when(e.got)),
          h('span', { class: `k${/fail|error|crash/i.test(e.kind) ? ' bad' : ''}` }, e.kind),
          h('span', { class: 'x' }, e.text, e.bill ? h('small', {}, e.bill) : null, e.who ? h('small', {}, e.who) : null)));
        page(body, before, rows, 'No activity yet.', r.events.length === 200 ? () => show(tab, r.events[r.events.length - 1].id) : null);
      } else if (tab === 'errors') {
        const r = await api(`/api/admin/errors?id=${i.id}&before=${before}`);
        const rows = r.errors.map((e) => h('div', { style: 'margin-bottom:10px' }, h('div', { class: 'muted small' }, `${e.at || when(e.got)} · version ${e.version}`), h('pre', { class: 'log' }, e.text)));
        page(body, before, rows, 'No errors. Good.', r.errors.length === 100 ? () => show(tab, r.errors[r.errors.length - 1].id) : null);
      } else if (tab === 'uploads') {
        const r = await api(`/api/admin/uploads?id=${i.id}`);
        const rows = r.uploads.map((u) => h('div', { class: 'ev' }, h('span', { class: 't' }, when(u.at)), h('span', { class: 'k' }, u.version),
          h('span', { class: 'x' }, h('button', { onclick: async () => { const one = await api(`/api/admin/uploads?id=${i.id}&n=${u.id}`); body.replaceChildren(h('button', { class: 'ghost', onclick: () => show('uploads', 0) }, 'Back'), h('pre', { class: 'log', style: 'margin-top:10px' }, one.upload.body)); } }, `Open (${Math.round(u.size / 1024)} KB)`))));
        body.replaceChildren(...(rows.length ? rows : [h('p', { class: 'muted' }, 'None yet. Press Send logs on the card: the copy sends its logs within a minute.')]));
      } else {
        const r = await api(`/api/admin/commands?id=${i.id}`);
        const rows = r.commands.map((c) => h('div', { class: 'ev' }, h('span', { class: 't' }, when(c.made)), h('span', { class: `k${c.status === 'failed' ? ' bad' : ''}` }, CMD[c.kind] || c.kind),
          h('span', { class: 'x' }, `${STATUS[c.status] || c.status}${c.detail ? `: ${c.detail}` : ''}`, h('small', {}, ago(c.updated)))));
        body.replaceChildren(...(rows.length ? rows : [h('p', { class: 'muted' }, 'No commands yet.')]));
      }
    } catch (e) {
      body.replaceChildren(h('p', { class: 'err' }, e.message));
    }
  }
  // ------------------------------------------------------------ the support chat with one studio
  // The studio's agent answers what is sent "To their agent" (from its own picture of the studio); "To staff" shows on
  // the studio's Support screen only. The app swaps messages every few seconds while this is open.
  function chat(i, body) {
    const online = (Date.now() - (utc(i.last_seen)?.getTime() || 0)) < 3 * 60000;
    let to = 'agent';
    let last = '';
    const msgs = h('div', { class: 'msgs' });
    const text = h('textarea', { rows: '3', placeholder: 'Ask their agent what is wrong, or write to the staff' });
    const seg = h('div', { class: 'seg' });
    const drawSeg = () => seg.replaceChildren(...[['agent', 'To their agent'], ['staff', 'To staff']].map(([k, t]) =>
      h('button', { class: k === to ? 'on' : '', type: 'button', onclick: () => { to = k; drawSeg(); } }, t)));
    drawSeg();
    const name = () => localStorage.getItem(NAME) || 'Red Dot';
    const nameBtn = h('button', { class: 'ghost small', type: 'button', onclick: () => {
      const n = prompt('Your name as the studio sees it', name());
      if (n !== null) { localStorage.setItem(NAME, n.trim().slice(0, 60) || 'Red Dot'); nameBtn.textContent = `as ${name()}`; }
    } }, `as ${name()}`);
    const send = h('button', { class: 'primary', type: 'submit' }, 'Send');
    const form = h('form', { class: 'composer' }, text, h('div', { class: 'c-row' }, seg, nameBtn, h('span', { class: 'grow' }),
      online ? null : h('span', { class: 'muted small' }, 'Offline now: it gets this when it reports again'), send));
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!text.value.trim()) return;
      send.disabled = true;
      try { await api('/api/admin/chat', { id: i.id, text: text.value, to, name: name() }); text.value = ''; await draw(); }
      catch (err) { alert(err.message); }
      finally { send.disabled = false; }
    });
    text.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) form.requestSubmit(); });
    body.replaceChildren(h('div', { class: 'chat' }, msgs, form));
    const who = (m) => m.side === 'owner' ? [h('b', {}, m.who || 'Red Dot'), m.to_agent ? ' to their agent' : ' to staff']
      : m.role === 'agent' ? [h('b', { class: 'ag' }, 'Their agent'), m.kind === 'issue' ? h('span', { class: 'tag' }, 'Problem found') : null]
        : m.role === 'app' ? [h('b', {}, 'The app'), m.kind === 'issue' ? h('span', { class: 'tag' }, 'Problem found') : null]
          : [h('b', {}, m.who || 'Staff'), m.to_agent ? ' (staff) to their agent' : ' (staff) to you'];
    const tick = (m) => m.side !== 'owner' ? null : h('span', { class: 'muted' }, m.seen ? '· seen' : m.delivered ? '· delivered' : '· waiting for the app');
    async function draw() {
      const r = await api(`/api/admin/chat?id=${i.id}`);
      const key = JSON.stringify([r.messages.map((m) => [m.id, m.delivered, m.seen]), r.agent_busy]);
      if (key === last) return;
      last = key;
      const atEnd = msgs.scrollHeight - msgs.scrollTop - msgs.clientHeight < 60;
      const rows = r.messages.map((m) => h('div', { class: `msg ${m.side === 'owner' ? 'mine' : m.role}` },
        h('div', { class: 'who' }, ...who(m), h('span', { class: 'muted' }, when(m.got)), tick(m)),
        h('div', { class: 'txt' }, m.text)));
      if (r.agent_busy) rows.push(h('div', { class: 'typing' }, h('i'), 'Their agent is looking into it'));
      msgs.replaceChildren(...(rows.length ? rows : [h('p', { class: 'muted' }, 'No messages yet. Ask their agent what is going on, or write to the staff. Problems the app finds by itself show here too.')]));
      if (atEnd || !msgs.dataset.ready) msgs.scrollTop = msgs.scrollHeight;
      msgs.dataset.ready = '1';
    }
    draw().catch((e) => msgs.replaceChildren(h('p', { class: 'err' }, e.message)));
    chatTimer = setInterval(() => { if (!document.hidden && cur === i) draw().catch(() => {}); }, 4000);
    text.focus();
  }

  function page(body, before, rows, none, next) {
    if (!before) body.replaceChildren();
    body.querySelector('.loadmore')?.remove();
    if (!rows.length && !before) { body.append(h('p', { class: 'muted' }, none)); return; }
    body.append(...rows);
    if (next) body.append(h('button', { class: 'loadmore', onclick: next }, 'Older'));
  }

  $('gate').addEventListener('submit', async (e) => {
    e.preventDefault();
    pass = $('pass').value.trim();
    try {
      await load();
      sessionStorage.setItem(KEY, pass);
      $('gate').hidden = true;
      $('board').hidden = false;
    } catch (err) {
      if (pass) { $('err').hidden = false; $('err').textContent = err.message; }
    }
  });

  async function start() {
    if (!pass) { gate(''); return; }
    try { await load(); $('gate').hidden = true; $('board').hidden = false; } catch { /* gate shown */ }
  }
  setInterval(() => { if (pass && !document.hidden && !$('drawer').open && !openMenu) load().catch(() => {}); }, 15000);
  start();
})();
