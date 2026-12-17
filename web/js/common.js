// Shared helpers for every Paramount Photographers screen.
const SF = (() => {
  let currency = '₹';

  async function api(path, body) {
    const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
    const r = await fetch(path, opt);
    if (r.status === 401 && !location.pathname.startsWith('/login') && !location.pathname.startsWith('/screen') && !location.pathname.startsWith('/admin')) {
      location.href = '/login?next=' + encodeURIComponent(location.pathname + location.search);
      throw new Error('sign in');
    }
    let d = {};
    try { d = await r.json(); } catch (e) { }
    if (r.status === 403 && d.admin && !location.pathname.startsWith('/admin')) {
      location.href = '/admin?next=' + encodeURIComponent(location.pathname + location.search);
      throw new Error('admin locked');
    }
    if (!r.ok) throw new Error(d.error || ('error ' + r.status));
    return d;
  }

  // calls fn now and whenever anything in the studio changes (checks every 1.5 s)
  let offlineBar = null;
  function offline(on) {
    if (on && !offlineBar) {
      offlineBar = h('div', { class: 'offline' }, 'Cannot reach the studio\u2019s main computer. Trying again\u2026');
      document.body.append(offlineBar);
    } else if (!on && offlineBar) { offlineBar.remove(); offlineBar = null; }
  }
  // Runs fn when something in the studio changed (the server's change number), and every 20 s anyway, so what only
  // time changes (a computer that went offline, "2 min ago") stays right.
  // this computer's job (Admin, Settings, Computers): when it is changed, the page goes to the new screen at once.
  // Only a change moves it, so the owner can still open Admin on the customer's screen.
  let jobSeen;
  function followJob(job) {
    if (jobSeen === undefined) { jobSeen = job; return; }
    if (job === jobSeen) return;
    jobSeen = job;
    location.href = job || '/admin';
  }
  // 17 Dec 2026: every page tells the main computer it is here, so a new computer shows in Admin at once, and a page that
  // does not watch (the PIN or admin password page) still moves to its screen the moment Admin gives it a job
  let watching = false;
  const announce = () => { if (!watching) fetch('/api/rev').then(r => r.json()).then(d => { if (!watching && d && 'job' in d) followJob(d.job); }).catch(() => { }); };
  setTimeout(announce, 0);
  setInterval(announce, 3000);
  function watch(fn, every = 1500) {
    watching = true;
    let last = -1, busy = false, at = 0;
    async function tick() {
      if (busy) return;
      busy = true;
      let d = null;
      try { d = await fetch('/api/rev').then(r => r.json()); offline(false); } catch (e) { offline(true); }
      if (d && 'job' in d) followJob(d.job);
      try { if (d && (d.rev !== last || Date.now() - at > 20000)) { last = d.rev; at = Date.now(); await fn(); } } catch (e) { }
      busy = false;
    }
    tick();
    setInterval(tick, every);
    return () => { last = -1; tick(); };
  }

  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k === 'html') el.innerHTML = v;
      else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
      else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
      else el.setAttribute(k, v === true ? '' : v);
    }
    for (const kid of kids.flat()) {
      if (kid === null || kid === undefined || kid === false) continue;
      el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    }
    return el;
  }

  function money(v) {
    v = Number(v || 0);
    const s = Math.abs(v - Math.round(v)) < 0.005 ? Math.round(v).toLocaleString('en-IN') : v.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return currency + s;
  }
  function setCurrency(c) { if (c) currency = c; }

  function ago(t) {
    if (!t) return '';
    const d = (Date.now() - new Date(t.replace(' ', 'T')).getTime()) / 1000;
    if (d < 60) return 'just now';
    if (d < 3600) return Math.round(d / 60) + ' min ago';
    if (d < 86400) return Math.round(d / 3600) + ' h ago';
    return t.slice(0, 10);
  }
  function hm(t) { return t ? t.slice(11, 16) : ''; }

  function toast(msg, bad) {
    let box = document.querySelector('.toasts');
    if (!box) { box = h('div', { class: 'toasts' }); document.body.append(box); }
    const t = h('div', { class: 'toast' + (bad ? ' bad' : '') }, msg);
    box.append(t);
    setTimeout(() => t.remove(), bad ? 5000 : 2600);
  }

  // runs an action and shows its error, if any
  async function act(fn, ok) {
    try { const r = await fn(); if (ok) toast(ok); return r; }
    catch (e) { toast(e.message, true); throw e; }
  }

  const STATUS = {
    picked: 'Waiting for bill', billed: 'Waiting for payment', paid: 'Paid', editing: 'With the editor', review: 'Customer checking',
    printing: 'Printing', sending: 'Sending', ready: 'Ready', given: 'Given', void: 'Void'
  };
  function chip(status, text) { return h('span', { class: 'chip ' + status }, text || STATUS[status] || status); }

  const ICONS = {
    home: '<rect width="7" height="9" x="3" y="3" rx="1"/><rect width="7" height="5" x="14" y="3" rx="1"/><rect width="7" height="9" x="14" y="12" rx="1"/><rect width="7" height="5" x="3" y="16" rx="1"/>',
    desk: '<path d="M14.5 4h-5L7 7H4a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-3l-2.5-3z"/><circle cx="12" cy="13" r="3"/>',
    cashier: '<path d="M4 2v20l2-1 2 1 2-1 2 1 2-1 2 1 2-1 2 1V2l-2 1-2-1-2 1-2-1-2 1-2-1-2 1Z"/><path d="M16 8h-6a2 2 0 1 0 0 4h4a2 2 0 1 1 0 4H8"/><path d="M12 17.5v-11"/>',
    agent: '<line x1="21" x2="14" y1="4" y2="4"/><line x1="10" x2="3" y1="4" y2="4"/><line x1="21" x2="12" y1="12" y2="12"/><line x1="8" x2="3" y1="12" y2="12"/><line x1="21" x2="16" y1="20" y2="20"/><line x1="12" x2="3" y1="20" y2="20"/><line x1="14" x2="14" y1="2" y2="6"/><line x1="8" x2="8" y1="10" y2="14"/><line x1="16" x2="16" y1="18" y2="22"/>',
    pickup: '<path d="M6 2 3 6v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6l-3-4Z"/><path d="M3 6h18"/><path d="M16 10a4 4 0 0 1-8 0"/>',
    report: '<path d="M3 3v18h18"/><path d="M18 17V9"/><path d="M13 17V5"/><path d="M8 17v-3"/>',
    settings: '<path d="M20 7h-9"/><path d="M14 17H5"/><circle cx="17" cy="17" r="3"/><circle cx="7" cy="7" r="3"/>',
    screen: '<rect width="20" height="14" x="2" y="3" rx="2"/><line x1="8" x2="16" y1="21" y2="21"/><line x1="12" x2="12" y1="17" y2="21"/>',
    support: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
    lock: '<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
    menu: '<line x1="4" x2="20" y1="12" y2="12"/><line x1="4" x2="20" y1="6" y2="6"/><line x1="4" x2="20" y1="18" y2="18"/>',
  };
  function icon(name) {
    const t = document.createElement('template');
    t.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' + (ICONS[name] || '') + '</svg>';
    return t.content.firstChild;
  }
  function wordmark() { return h('img', { class: 'wordmark logo', src: '/static/img/paramount-logo-ink.png', alt: 'Paramount Photographers' }); }

  // the Redmate shell: sidebar on the left, the page with its header on the right
  let openOrder = null;
  function setOpenOrder(id) { openOrder = id || null; }

  function chime() {
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      [[660, 0], [880, 0.16]].forEach(([f, t]) => {
        const o = ctx.createOscillator(), g = ctx.createGain();
        o.type = 'sine'; o.frequency.value = f;
        g.gain.setValueAtTime(0.0001, ctx.currentTime + t);
        g.gain.exponentialRampToValueAtTime(0.18, ctx.currentTime + t + 0.02);
        g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + t + 0.35);
        o.connect(g).connect(ctx.destination); o.start(ctx.currentTime + t); o.stop(ctx.currentTime + t + 0.4);
      });
    } catch (e) { }
  }

  const HOMES = [['', 'Step 1, Pick photos'], ['desk', 'Step 1, Pick photos'], ['cashier', 'Steps 2 and 3, Package and Pay'], ['agent', 'Step 4, Editing'], ['pickup', 'Step 5, Get photos']].filter((x, i) => i);
  function nameComputer(me, first) {
    const allowed = HOMES.filter(([k]) => !k || me.staff.areas.includes(k));
    const body = h('div', { class: 'stack' },
      first ? h('p', { class: 'muted', style: { margin: 0 } }, 'Every computer in the studio works on the same customers. A name tells the team which one is which.') : null,
      h('label', { class: 'f' }, h('span', {}, 'This computer is'), h('input', { type: 'text', id: 'dn', value: me.device.name || '', placeholder: 'Cashier counter, Editing desk, Studio 1 laptop' })),
      h('label', { class: 'f' }, h('span', {}, 'Open on start'), h('select', { id: 'dh' }, allowed.map(([k, t]) => h('option', { value: k, selected: k === (me.device.home || '') ? true : null }, t)))),
      h('label', { class: 'check' }, h('input', { type: 'checkbox', id: 'da', checked: me.device.alerts ? true : null }), h('span', {}, 'Play a sound when work arrives for this computer')));
    dialog(first ? 'Name this computer' : 'This computer', body, close => [
      first ? null : h('button', { class: 'btn', onclick: close }, 'Cancel'),
      h('button', { class: 'btn primary', onclick: async () => {
        await act(() => api('/api/device', { name: document.getElementById('dn').value, home: document.getElementById('dh').value, alerts: document.getElementById('da').checked }), 'Saved');
        close(); location.reload();
      } }, 'Save')]);
  }

  // 7 Dec 2026, the owner: five steps across the top, no sidebar, simple, no sub headings or extra text.
  // The steps are the studio's flow; each is a screen. The menu (top right) holds everything else.
  const FLOW = [['desk', 'Pick photos', '/desk', 'desk', null], ['package', 'Package', '/cashier?step=package', 'cashier', 'package'],
                ['pay', 'Pay', '/cashier?step=pay', 'cashier', 'pay'], ['look', 'Editing', '/agent', 'agent', 'agent'],
                ['give', 'Get photos', '/pickup', 'pickup', 'pickup']];
  function flowStep(active) {
    if (active === '/cashier') return new URLSearchParams(location.search).get('step') === 'pay' ? 'pay' : 'package';
    return { '/agent': 'look', '/pickup': 'give' }[active] || null;      // /desk is Customers now (17 Dec 2026)
  }
  async function topbar(active) {
    const me = await api('/api/me');
    setCurrency(me.currency);
    const areas = new Set(me.staff.areas);
    const now = flowStep(active);
    const counts = {};
    const steps = FLOW.filter(f => areas.has(f[3]));
    const flow = h('nav', { class: 'flow' });
    steps.forEach(([k, label, href, , ck], i) => {
      if (i) flow.append(h('i', { class: 'ln' }));
      const n = ck ? (counts[ck] = h('span', { class: 'n hide' })) : null;
      flow.append(h('a', { class: 'st' + (k === now ? ' on' : ''), href }, h('span', { class: 'dot' }, String(FLOW.findIndex(f => f[0] === k) + 1), n), h('span', { class: 'lbl' }, label)));
    });
    const initials = (me.staff.name || 'R').split(/\s+/).map(w => w[0]).join('').slice(0, 2).toUpperCase();
    const switchPerson = async () => { await api('/api/logout', {}); location.href = '/login?next=' + encodeURIComponent(location.pathname + location.search); };
    const upd = h('div', { class: 'upd hide' });
    const supportN = counts.support = h('span', { class: 'count hide' });
    const dotN = h('span', { class: 'mdot hide' });
    // right side: who is working (tap to switch) and the admin portal (7 Dec 2026: "on the right side, make the admin portal")
    // 7 Dec 2026: the customer does the five steps on their own screen; every staff screen is inside Admin now
    const inAdmin = true;
    const person = h('button', { class: 'person', title: 'Switch person', onclick: switchPerson }, h('span', { class: 'avatar' }, initials), h('span', { class: 'pn ellipsis' }, me.staff.name));
    const adminBtn = h('a', { class: 'adminbtn' + (inAdmin ? ' on' : ''), href: '/admin' }, icon('lock'), h('span', {}, 'Admin'), dotN);
    let middle = flow;
    if (inAdmin) {
      // 17 Dec 2026, the owner: "very congested ... just one thing is enough": Customers, Total and Settings only. The other
      // screens (Payments, Editing, Pickup, Support, the old Overview) still open by their address.
      const tabs = [['/desk', 'Customers', 'desk'], ['/report', 'Total', 'report'], ['/settings', 'Settings', 'settings']]
        .filter(([, , a]) => !a || areas.has(a));
      const n = { '/cashier': 'pay', '/agent': 'agent', '/pickup': 'pickup' };
      middle = h('nav', { class: 'atabs' }, me.admin || !me.admin_door ? tabs.map(([href, label]) => h('a', { href, class: href === active || (href === '/desk' && active === '/photos') ? 'on' : '' }, label,
        href === '/support' ? supportN : n[href] ? (counts[n[href]] = h('span', { class: 'count hide' })) : null)) : []);
    }
    const right = inAdmin
      ? h('div', { class: 'tb-right' },          // 17 Dec 2026, the owner: no Lock button
          h('a', { class: 'btn primary', href: '/' }, 'Back to studio'))
      : h('div', { class: 'tb-right' }, person, adminBtn);
    // 17 Dec 2026, the owner: "add navigation buttons to go back and forth" (a full screen browser has none)
    const arrows = h('div', { class: 'navarrows' }, h('button', { class: 'btn flat', title: 'Back', 'aria-label': 'Back', onclick: () => history.back() }, '\u2039'),
      h('button', { class: 'btn flat', title: 'Forward', 'aria-label': 'Forward', onclick: () => history.forward() }, '\u203a'));
    const top = h('header', { class: 'topbar' + (inAdmin ? ' admin' : '') }, h('div', { class: 'tb-left' }, h('a', { class: 'brand', href: '/' }, wordmark()))   /* no arrows on the staff pages (the owner) */, middle, right);
    const page = document.querySelector('main.page') || h('main', { class: 'page' });
    if (now) page.classList.add('in-flow');
    if (inAdmin) page.classList.add('in-admin');
    const body = h('div', { class: 'page-body scroll' }, page);
    const files = null;   // 17 Dec 2026, the owner: "remove these, make it simple" (the folder strip and file panel)
    document.body.prepend(h('div', { class: 'shell flowshell' }, top, files ? files.strip : null, h('div', { class: 'main' + (files ? ' withfiles' : '') }, files ? files.panel : null, body)));
    const found = FLOW.find(f => f[0] === now);
    document.title = (found ? found[1] : { '/desk': 'Customers', '/photos': 'Add photos', '/settings': 'Settings', '/support': 'Support', '/report': 'Total' }[active] || 'Admin') + ' \u00b7 Paramount Photographers';
    const sideCounts = () => { const any = (Number(supportN.textContent) || 0) > 0 || !upd.classList.contains('hide'); dotN.classList.toggle('hide', !any); };
    me.upd = upd;
    // red numbers, and a sound when work arrives for this computer
    const alertFor = me.device.home || (active || '/').slice(1);
    const said = { cashier: 'A customer is waiting at the cashier', agent: 'A photo needs a look', pickup: 'An order is ready to hand over' };
    const saidPaid = 'A customer says they have paid: check and confirm';
    let before = null;
    const refresh = async () => {
      try {
        const c = await api('/api/counts');
        for (const [k, el] of Object.entries(counts)) { el.textContent = c[k] || ''; el.classList.toggle('hide', !c[k]); }
        updateCard(upd, c.desk, areas);
        sideCounts();
        if (before && alertFor === 'cashier' && areas.has('cashier') && (c.claims || 0) > (before.claims || 0)) {
          chime();
          toast(saidPaid);
        } else if (before && said[alertFor] && (c[alertFor] || 0) > (before[alertFor] || 0) && areas.has(alertFor)) {
          if (me.device.alerts) chime();
          toast(said[alertFor]);
        } else if (before && active !== '/support' && (c.support || 0) > (before.support || 0)) {
          if (me.device.alerts) chime();
          toast('A new message in Support');
        }
        before = c;
      } catch (e) { }
    };
    watch(refresh, 3000);
    const hello = () => api('/api/device/hello', { page: location.pathname, order_id: openOrder }).catch(() => { });
    hello();
    setInterval(hello, 8000);
    // 17 Dec 2026: no pop up asking a new computer its name (its choice changed the touchscreen's job): Admin names
    // computers and gives them jobs in Settings, Computers in the studio
    me.areas = areas;
    return me;
  }

  // 17 Dec 2026, the owner: "show file destinations as well on the nav bar" and "for where edited files are, where raw
  // files are and all, add a file explorer as well on the left of the app". Admin only; it only looks.
  function fileExplorer() {
    let kind = localStorage.getItem('filesKind') || 'edited', sub = '', open = localStorage.getItem('filesOpen') !== '0';
    const strip = h('div', { class: 'deststrip' }), panel = h('aside', { class: 'files' + (open ? '' : ' hide') });
    const size = n => n > 1e6 ? (n / 1e6).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1e3)) + ' KB';
    const when = t => { const d = new Date(t * 1000), now = new Date(); return d.toDateString() === now.toDateString() ? d.toTimeString().slice(0, 5) : d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' }); };
    const pic = n => /\.(jpe?g|png|webp|gif|tiff?)$/i.test(n);
    const url = it => `/media/file?kind=${kind}&sub=${encodeURIComponent(it.sub)}`;
    const show = it => {
      const d = h('div', { class: 'fviewer', onclick: e => { if (e.target === d) d.remove(); } },
        h('div', { class: 'fvbar' }, h('span', { class: 'ellipsis' }, it.name), h('a', { class: 'btn sm', href: url(it), target: '_blank' }, 'Open'), h('button', { class: 'btn sm', onclick: () => d.remove() }, 'Close')),
        h('img', { src: url(it), alt: '' }));
      document.body.append(d);
    };
    async function draw() {
      let d;
      try { d = await api(`/api/files?kind=${kind}&sub=${encodeURIComponent(sub)}`); } catch (e) { panel.replaceChildren(h('div', { class: 'fempty' }, e.message)); return; }
      const where = d.kinds.find(k => k.kind === kind) || {};
      strip.replaceChildren(...[h('button', { class: 'btn sm flat ftoggle', onclick: () => { open = !open; localStorage.setItem('filesOpen', open ? '1' : '0'); panel.classList.toggle('hide', !open); } }, open ? 'Hide files' : 'Files'),
        ...d.kinds.map((k, i) => [i ? h('span', { class: 'arrow' }, '\u2192') : null,
          h('button', { class: 'dest' + (k.kind === kind ? ' on' : ''), title: k.path, onclick: () => { kind = k.kind; sub = ''; localStorage.setItem('filesKind', kind); open = true; localStorage.setItem('filesOpen', '1'); panel.classList.remove('hide'); draw(); } },
            h('b', {}, k.label), h('span', {}, k.path.split(/[\\/]/).filter(Boolean).slice(-1)[0] || k.path))]).flat()].filter(Boolean));
      panel.replaceChildren(...[
        h('div', { class: 'fhead' }, h('b', {}, where.label || ''), h('span', { class: 'fpath', title: d.path }, d.path)),
        d.up !== null ? h('button', { class: 'frow fup', onclick: () => { sub = d.up; draw(); } }, '\u2190 Up one folder') : null,
        d.error ? h('div', { class: 'fempty' }, d.error) : !d.items.length ? h('div', { class: 'fempty' }, 'Nothing here yet') : null,
        ...d.items.map(it => h('button', { class: 'frow' + (it.dir ? ' fdir' : ''), title: it.name, onclick: () => { if (it.dir) { sub = it.sub; draw(); } else if (pic(it.name)) show(it); else window.open(url(it), '_blank'); } },
          it.dir ? h('span', { class: 'ficon' }, '\u25a0') : pic(it.name) ? h('img', { src: url(it), loading: 'lazy', alt: '' }) : h('span', { class: 'ficon' }, '\u25a1'),
          h('span', { class: 'fname' }, it.name), h('span', { class: 'fmeta' }, it.dir ? when(it.mtime) : `${size(it.size)} \u00b7 ${when(it.mtime)}`))),
        d.more ? h('div', { class: 'fempty' }, `and ${d.more} more`) : null].filter(Boolean));
    }
    draw();
    setInterval(() => { if (open && !document.hidden) draw(); }, 8000);
    return { strip, panel };
  }

  // the sidebar card for the desktop app's updates (it downloads them by itself; see desktop/tracker.cjs)
  let updWas = '';
  function updateCard(el, d, areas) {
    const u = (d && d.desktop && d.update) || {};
    const key = JSON.stringify([u.state, u.version, u.progress]);
    if (key === updWas) return;
    updWas = key;
    const owner = areas.has('settings');
    const restart = () => act(async () => {
      await api('/api/desktop/request', { what: 'restart-update' });
      el.replaceChildren(h('b', {}, 'Updating to ' + u.version), h('span', {}, 'Paramount Photographers closes and opens again by itself in 2 to 4 minutes.'));
    });
    const parts = {
      ready: [h('b', {}, 'Update ready'), h('span', {}, 'Version ' + u.version + ' is downloaded.' + (owner ? '' : ' The owner or a manager can put it in.')),
        owner ? h('button', { class: 'btn primary sm', onclick: restart }, 'Restart to update') : null],
      downloading: [h('b', {}, 'Downloading an update'), h('span', {}, 'Version ' + u.version + (u.progress ? ', ' + u.progress + '%' : '') + '. Keep working.')],
      waiting: [h('b', {}, 'Update ' + u.version), h('span', {}, 'Goes in as soon as the printing in progress is done.')],
      installing: [h('b', {}, 'Updating to ' + u.version), h('span', {}, 'Paramount Photographers closes and opens again by itself in 2 to 4 minutes.')],
    }[u.state];
    el.classList.toggle('hide', !parts);
    el.classList.toggle('busy', u.state === 'installing' || u.state === 'waiting');
    if (parts) el.replaceChildren(...parts.filter(Boolean));
  }

  function dialog(title, body, actions) {
    const d = h('dialog', {}, h('div', { class: 'pad stack' }, h('h2', {}, title), body), h('div', { class: 'foot' }, actions(() => { d.close(); d.remove(); }).filter(Boolean)));
    document.body.append(d);
    d.showModal();
    d.addEventListener('close', () => d.remove());
    return d;
  }

  return { api, watch, h, money, setCurrency, ago, hm, toast, act, chip, STATUS, topbar, dialog, icon, wordmark, setOpenOrder, chime, nameComputer };
})();
