// Shared helpers for every RedPhoto Studio screen.
const SF = (() => {
  let currency = '₹';

  async function api(path, body) {
    const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
    const r = await fetch(path, opt);
    if (r.status === 401 && !location.pathname.startsWith('/login') && !location.pathname.startsWith('/screen')) {
      location.href = '/login?next=' + encodeURIComponent(location.pathname + location.search);
      throw new Error('sign in');
    }
    let d = {};
    try { d = await r.json(); } catch (e) { }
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
  function watch(fn, every = 1500) {
    let last = -1, busy = false;
    async function tick() {
      if (busy) return;
      busy = true;
      let d = null;
      try { d = await fetch('/api/rev').then(r => r.json()); offline(false); } catch (e) { offline(true); }
      try { if (d && d.rev !== last) { last = d.rev; await fn(); } } catch (e) { }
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
    picked: 'Waiting for bill', billed: 'Waiting for payment', paid: 'Paid', editing: 'Agent editing', review: 'Check edits',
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
    menu: '<line x1="4" x2="20" y1="12" y2="12"/><line x1="4" x2="20" y1="6" y2="6"/><line x1="4" x2="20" y1="18" y2="18"/>',
  };
  function icon(name) {
    const t = document.createElement('template');
    t.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' + (ICONS[name] || '') + '</svg>';
    return t.content.firstChild;
  }
  function wordmark() { return h('span', { class: 'wordmark' }, 'red', h('span', { class: 'mate' }, 'photo')); }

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

  const HOMES = [['', 'Today'], ['desk', 'Desk'], ['cashier', 'Cashier'], ['agent', 'Agent'], ['pickup', 'Pickup']];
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

  // the Redmate shell: sidebar on the left, the page with its header on the right
  async function topbar(active) {
    const me = await api('/api/me');
    setCurrency(me.currency);
    const areas = new Set(me.staff.areas);
    const links = [['/', 'home', 'Today', null, 'today'], ['/desk', 'desk', 'Desk', null, 'desk'], ['/cashier', 'cashier', 'Cashier', 'cashier', 'cashier'],
                   ['/agent', 'agent', 'Agent', 'agent', 'agent'], ['/pickup', 'pickup', 'Pickup', 'pickup', 'pickup'], ['/report', 'report', 'End of day', null, 'report']]
      .filter(l => areas.has(l[4]));
    const counts = {};
    const nav = h('nav', { class: 'nav' }, links.map(([href, ic, label, key]) => {
      const c = key ? (counts[key] = h('span', { class: 'count hide' })) : null;
      return h('a', { href, class: href === active ? 'active' : '' }, icon(ic), label, c);
    }));
    const screens = areas.has('desk') || areas.has('cashier') ? me.stations.map(s => h('a', { href: s.screen, target: '_blank' }, icon('screen'), me.stations.length > 1 ? s.name : 'Customer screen')) : [];
    const initials = (me.staff.name || 'R').split(/\s+/).map(w => w[0]).join('').slice(0, 2).toUpperCase();
    const switchPerson = async () => { await api('/api/logout', {}); location.href = '/login?next=' + encodeURIComponent(location.pathname + location.search); };
    // updates of the desktop app: shown once one is downloaded, and while it goes in
    const upd = h('div', { class: 'upd hide' });
    const side = h('aside', { class: 'side' },
      h('a', { class: 'side-brand', href: '/' }, wordmark(), h('span', { class: 'xs faint', style: { marginLeft: 'auto' } }, 'Studio')),
      nav,
      screens.length ? h('div', { class: 'nav-label' }, 'Screens') : null,
      screens.length ? h('nav', { class: 'nav' }, screens) : null,
      h('div', { class: 'side-foot' },
        upd,
        h('nav', { class: 'nav' },
          h('a', { href: '/support', class: active === '/support' ? 'active' : '' }, icon('support'), 'Support', counts.support = h('span', { class: 'count hide' })),
          h('a', { href: '#', onclick: e => { e.preventDefault(); nameComputer(me, false); } }, icon('screen'), h('span', { class: 'ellipsis' }, me.device.name || 'Name this computer')),
          areas.has('settings') ? h('a', { href: '/settings', class: active === '/settings' ? 'active' : '' }, icon('settings'), 'Settings') : null),
        h('button', { class: 'me', title: 'Switch person', onclick: switchPerson },
          h('span', { class: 'avatar' }, initials),
          h('span', { class: 'grow', style: { display: 'flex', flexDirection: 'column', minWidth: 0 } },
            h('span', { class: 'ellipsis', style: { fontWeight: 500 } }, me.staff.name), h('span', { class: 'ellipsis faint xs' }, 'Switch person')))));
    const page = document.querySelector('main.page') || h('main', { class: 'page' });
    const head = page.querySelector('.head');
    const ph = h('div', { class: 'page-head' });
    if (head) {
      const t = head.querySelector('h1'), sub = head.querySelector('p');
      const h1 = h('h1', { id: t && t.id ? t.id : null });
      if (t) h1.append(...t.childNodes);
      ph.append(h1);
      if (sub) ph.append(h('span', { class: 'sub ellipsis', id: sub.id || null }, sub.textContent));
      ph.append(h('span', { class: 'grow' }));
      const keep = [];
      for (const el of head.children) {
        if (t && el.contains(t)) { for (const k of el.children) if (k !== t && k !== sub) keep.push(k); }
        else if (el !== sub) keep.push(el);
      }
      keep.forEach(el => ph.append(el));
      head.remove();
    }
    let overlay = null;
    const openSide = () => {
      side.classList.add('open');
      overlay = h('div', { class: 'overlay', onclick: () => { side.classList.remove('open'); overlay.remove(); } });
      document.body.append(overlay);
    };
    const bar = h('div', { class: 'mobile-bar' }, h('button', { class: 'btn flat', 'aria-label': 'Menu', onclick: openSide }, icon('menu')), wordmark());
    const body = h('div', { class: 'page-body scroll' }, page);
    document.body.prepend(h('div', { class: 'shell' }, side, h('div', { class: 'main' }, bar, ph, body)));
    const found = links.find(l => l[0] === active);
    document.title = (found ? found[2] : active === '/settings' ? 'Settings' : active === '/support' ? 'Support' : 'Today') + ' \u00b7 RedPhoto Studio';
    // red numbers, and a sound when work arrives for this computer
    const alertFor = me.device.home || (active || '/').slice(1);
    const said = { cashier: 'A customer is waiting at the cashier', agent: 'Edits are ready to check', pickup: 'An order is ready to hand over' };
    let before = null;
    const refresh = async () => {
      try {
        const c = await api('/api/counts');
        for (const [k, el] of Object.entries(counts)) { el.textContent = c[k] || ''; el.classList.toggle('hide', !c[k]); }
        updateCard(upd, c.desk, areas);
        if (before && said[alertFor] && (c[alertFor] || 0) > (before[alertFor] || 0) && areas.has(alertFor)) {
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
    if (!me.device.name) setTimeout(() => nameComputer(me, true), 300);
    me.areas = areas;
    return me;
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
      el.replaceChildren(h('b', {}, 'Updating to ' + u.version), h('span', {}, 'RedPhoto Studio closes and opens again by itself in 2 to 4 minutes.'));
    });
    const parts = {
      ready: [h('b', {}, 'Update ready'), h('span', {}, 'Version ' + u.version + ' is downloaded.' + (owner ? '' : ' The owner or a manager can put it in.')),
        owner ? h('button', { class: 'btn primary sm', onclick: restart }, 'Restart to update') : null],
      downloading: [h('b', {}, 'Downloading an update'), h('span', {}, 'Version ' + u.version + (u.progress ? ', ' + u.progress + '%' : '') + '. Keep working.')],
      waiting: [h('b', {}, 'Update ' + u.version), h('span', {}, 'Goes in as soon as the printing in progress is done.')],
      installing: [h('b', {}, 'Updating to ' + u.version), h('span', {}, 'RedPhoto Studio closes and opens again by itself in 2 to 4 minutes.')],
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

  return { api, watch, h, money, setCurrency, ago, hm, toast, act, chip, STATUS, topbar, dialog, icon, wordmark, setOpenOrder, chime };
})();
