// The keyboard on the touch screen (17 Dec 2026): the customer types on a TV with no keyboard. It opens when a box is
// touched. Some touch TVs say they are a mouse, so on the customer screen a click opens it too, until somebody types on
// a real keyboard there: then only a touch does. A computer without a touch display never gets it (18 Dec 2026, the
// owner: "keyboard only if it's a touch display").
(() => {
  const { h } = SF, customer = location.pathname === '/screen';
  const real = { get on() { try { return localStorage.getItem('realKeys') === '1'; } catch (e) { return false; } }, set() { try { localStorage.setItem('realKeys', '1'); } catch (e) { } } };
  const TEXT = ['text', 'tel', 'email', 'password', 'number', 'search', ''];
  const typed = el => el && ((el.tagName === 'INPUT' && TEXT.includes(el.getAttribute('type') || '')) || el.tagName === 'TEXTAREA') && !el.readOnly && !el.disabled;
  const digits = el => ['tel', 'number'].includes(el.type) || el.inputMode === 'numeric' || el.dataset.was === 'numeric';
  const touchScreen = (navigator.maxTouchPoints || 0) > 0 || matchMedia('(any-pointer: coarse)').matches;
  let box = null, at = null, caps = false, signs = false, finger = false;

  document.head.append(h('style', {}, `
  .keys { position: fixed; left: 0; right: 0; bottom: 0; z-index: 90; background: #e4e3df; border-top: 1px solid var(--line-2); padding: clamp(8px, 1.2vh, 16px) clamp(8px, 2vw, 40px) clamp(10px, 1.6vh, 20px); display: grid; gap: clamp(6px, .9vh, 10px); user-select: none; -webkit-user-select: none; touch-action: manipulation; }
  .keys .kr { display: flex; justify-content: center; gap: clamp(5px, .6vw, 10px); }
  .keys button { flex: 1 1 0; max-width: 118px; min-width: 0; height: clamp(46px, 7.4vh, 84px); border: 1px solid var(--line-2); background: #fff; color: #1d1d1b; font-size: clamp(20px, 2.8vh, 32px); font-weight: 400; padding: 0; cursor: pointer; }
  .keys button:active, .keys button.on { background: #1d1d1b; color: #fff; }
  .keys .wide { max-width: 190px; flex-grow: 1.6; font-size: clamp(16px, 2.1vh, 24px); }
  .keys .space { max-width: 620px; flex-grow: 5; font-size: clamp(16px, 2.1vh, 24px); }
  .keys .go { background: var(--brand); border-color: var(--brand); color: #fff; }
  .keys.num button { max-width: 200px; }
  html.keys-on body { padding-bottom: var(--keys); }
  html.keys-on .center { min-height: calc(100vh - 110px - var(--keys)); padding-top: 14px; padding-bottom: 14px; }
  html.keys-on .center h1 { font-size: clamp(24px, 3.4vh, 38px); margin-bottom: 4px; }
  html.keys-on .start { gap: 10px; }
  html.keys-on .start .sbtn { margin-top: 0; }
  html.keys-on .bar { display: none; }
  html.keys-on dialog { margin-top: 3vh; max-height: calc(94vh - var(--keys)); overflow: auto; }`));

  function put(t) {
    const el = at;
    if (!el) return;
    let a = null, b = null;
    try { a = el.selectionStart; b = el.selectionEnd; } catch (e) { }
    if (a === null) el.value = t === null ? el.value.slice(0, -1) : el.value + t;
    else if (t === null) { if (a === b && a > 0) a--; el.setRangeText('', a, b, 'end'); }
    else el.setRangeText(t, a, b, 'end');
    el.dispatchEvent(new Event('input', { bubbles: true }));
    const was = caps;
    caps = wantCaps();
    if (was !== caps) draw();
  }
  const wantCaps = () => at && at.type === 'text' && !digits(at) && !/address|code|pin/i.test(at.placeholder || '') && (!at.value || / $/.test(at.value));
  const fields = () => [...(at.closest('dialog') || document).querySelectorAll('input, textarea')].filter(e => typed(e) && e.offsetParent);
  function next() {
    const all = fields(), n = all[all.indexOf(at) + 1];
    if (n) { finger = true; n.focus(); return; }
    const el = at;
    close(); el.blur();
    el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
  }
  const key = (label, fn, cls) => h('button', { type: 'button', tabindex: '-1', class: cls, onpointerdown: e => { e.preventDefault(); fn(); } }, label);
  function draw() {
    const all = fields(), last = all.indexOf(at) === all.length - 1, go = key(last ? 'Done' : 'Next', next, 'wide go'), del = key('Delete', () => put(null), 'wide');
    const row = (...k) => h('div', { class: 'kr' }, ...k), chars = s => [...s].map(c => key(c, () => put(c)));
    if (digits(at)) {
      box.className = 'keys num';
      box.replaceChildren(row(...chars('123')), row(...chars('456')), row(...chars('789')), row(del, ...chars('0'), go));
    } else {
      box.className = 'keys';
      const up = s => chars(caps ? s.toUpperCase() : s), mail = at.type === 'email';
      const swap = key(signs ? 'abc' : '.,?', () => { signs = !signs; draw(); }, 'wide');
      box.replaceChildren(row(...chars('1234567890')),
        ...(signs ? [row(...chars('@#&*()-+=/')), row(...chars('.,:;\'"!?_%')), row(swap, ...chars('\\|~$'), del)]
          : [row(...up('qwertyuiop')), row(...up('asdfghjkl')), row(key('Shift', () => { caps = !caps; draw(); }, 'wide' + (caps ? ' on' : '')), ...up('zxcvbnm'), del)]),
        row(signs ? key('abc', () => { signs = false; draw(); }, 'wide') : swap, ...(mail ? chars('@.') : []), mail ? key('@gmail.com', () => put('@gmail.com'), 'space') : key('Space', () => put(' '), 'space'), go));
    }
    document.documentElement.style.setProperty('--keys', box.offsetHeight + 'px');
  }
  function open(el) {
    if (at === el && box) return;
    if (!el.dataset.was) el.dataset.was = el.inputMode || 'text';
    el.inputMode = 'none';                                   // Windows' own keyboard stays away
    at = el; signs = false; caps = wantCaps();
    const home = el.closest('dialog') || document.body;
    if (!box) box = h('div', { class: 'keys', onmousedown: e => e.preventDefault() });      // the typing stays in the box
    if (box.parentNode !== home) home.append(box);
    document.documentElement.classList.add('keys-on');
    draw();
    setTimeout(() => el.scrollIntoView({ block: 'center' }), 30);
  }
  function close() {
    if (box) box.remove();
    box = null; at = null;
    document.documentElement.classList.remove('keys-on');
  }
  document.addEventListener('pointerdown', e => {
    if (box && box.contains(e.target)) return;
    finger = e.pointerType === 'touch' || (customer && touchScreen && !real.on);
    if (typed(e.target)) { if (finger) { const t = e.target; setTimeout(() => { if (finger && document.activeElement === t) open(t); }, 0); } }
    else if (box) close();
  }, true);
  document.addEventListener('focusin', e => { if (!typed(e.target)) return; if (finger) open(e.target); else if (box) close(); });
  document.addEventListener('focusout', e => {               // a key that went away under the finger takes the typing with it: back
    const el = e.target;
    if (box && el === at && !e.relatedTarget) setTimeout(() => { if (box && el === at && el.isConnected) el.focus({ preventScroll: true }); }, 0);
  }, true);
  document.addEventListener('keydown', e => { if (e.isTrusted && e.key.length === 1) { real.set(); finger = false; if (box) close(); } }, true);
  setInterval(() => { if (box && (!at || !at.isConnected)) close(); }, 300);
})();
