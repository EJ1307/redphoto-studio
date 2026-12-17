// The Image Bank plugin's section in Settings (plugins/imagebank, 18 Dec 2026, the owner: "upload all the edited photos
// automatically to the image bank as they come, like the edited photo also becomes their profile photo").
// Loaded by Settings from /api/plugins/settings.js before its own code; it only adds its section to
// window.RP_PLUGIN_SECTIONS, and the helpers it calls (h, note, api, SF, cur) are Settings' own, looked up when it draws.
// A change works at once, without Save.
(function () {
  let ib = null, ibSay = null;
  async function loadIb() { ib = await api('/api/imagebank'); drawIb(); }
  function imagebankBody() {
    setTimeout(() => ib ? drawIb() : loadIb(), 0);
    return [h('div', { id: 'ibbox' })];
  }
  function drawIb() {
    const box = document.getElementById('ibbox');
    if (!box || !ib) return;
    const set = (body, ok) => SF.act(async () => { ib = await api('/api/imagebank', body); drawIb(); }, ok);
    const sw = (k, label, hint) => h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: ib[k] ? true : null, onchange: e => set({ [k]: e.target.checked }, 'Saved') }),
      h('span', {}, label, hint ? h('span', { class: 'muted small' }, '  ' + hint) : null));
    const addr = h('input', { type: 'text', id: 'ibaddr', value: ib.address, placeholder: 'http://192.168.10.25:8000', style: { maxWidth: '360px' } });
    const say = h('div', { class: 'note', id: 'ibsay' }, ibSay ? (ibSay.ok ? 'Connected. ' : 'Not connected: ') + ibSay.text : '');
    const check = () => SF.act(async () => {
      if (addr.value.trim() !== ib.address) ib = await api('/api/imagebank', { address: addr.value });
      say.textContent = 'Checking';
      ibSay = await api('/api/imagebank/check', {});
      drawIb();
    });
    const sendPractice = () => SF.dialog('Send these for real', h('p', { style: { margin: 0 } }, `Send the ${ib.practice_count} photo${ib.practice_count === 1 ? '' : 's'} from the practice run to the Image Bank now? Each becomes the customer's profile photo, the same as a new one.`),
      close => [h('button', { class: 'btn', onclick: close }, 'Cancel'),
        h('button', { class: 'btn primary', onclick: () => { close(); SF.act(async () => { ib = await api('/api/imagebank/practice-send', {}); drawIb(); }, 'Sent to the queue'); } }, 'Send them')]);
    const state = ib.elsewhere ? `Not sending from this computer: ${ib.elsewhere}.`
      : !ib.on ? 'Off: nothing goes to the Image Bank.'
      : ib.practice ? 'Practice run: each accepted photo is written down below with what would be sent. Nothing is sent.'
      : ib.pause ? `Waiting: ${ib.pause}. Trying again every minute.` : ib.waiting ? `${ib.waiting} photo${ib.waiting === 1 ? '' : 's'} waiting to go.` : 'On: every accepted photo goes within a few seconds.';
    box.replaceChildren(h('div', { class: 'stack' },
      note('When an edited photo is accepted (the moment it goes to the print folder), it goes to the customer in your Image Bank, found by their phone number or made new once, and becomes their profile photo. A corrected save by the editor goes too and becomes the profile photo instead. Photos accepted before it was first switched on are not sent. Switched off for a while, the photos accepted meanwhile go when it is on again.'),
      h('div', { class: 'stack' }, sw('on', 'Send every edited photo to the Image Bank and make it the profile photo'),
        sw('practice', 'Practice run', 'only writes down what it would send, sends nothing')),
      ib.practice_count ? h('div', { class: 'soft' }, h('div', { class: 'muted' }, `${ib.practice_count} photo${ib.practice_count === 1 ? ' was' : 's were'} only written down in a practice run and not sent. They are never sent by themselves.`
        + (ib.practice ? ' Switch the practice run off to send them.' : '')),
        ib.practice ? null : h('div', { class: 'row wrap' }, h('button', { class: 'btn', onclick: sendPractice }, 'Send these for real'))) : null,
      h('div', { class: 'soft' }, h('div', { class: 'subhead' }, 'Where the Image Bank is'),
        h('div', { class: 'row wrap' }, addr,
          h('button', { class: 'btn', onclick: () => set({ address: addr.value }, 'Saved') }, 'Save address'),
          h('button', { class: 'btn', onclick: check }, 'Check the connection')),
        say),
      h('div', { class: 'stack' }, h('div', { class: 'subhead' }, 'The last 10'), h('div', { class: 'muted' }, state),
        h('div', { class: 'list' }, ib.last.length ? ib.last.map(r => h('div', { class: 'item', style: { cursor: 'default' } },
          h('i', { class: 'dotok' + (r.status === 'sent' ? '' : ' no'), title: r.status }),
          h('div', { class: 'grow' }, h('div', { class: 't' }, (r.name || '').split('  ')[0] || `Order ${r.order_id}`, h('span', { class: 'faint small' }, `  bill ${r.bill || r.order_id} · ${SF.hm ? SF.hm(r.at) : (r.at || '').slice(11, 16)}`)),
            h('div', { class: 's', title: r.text }, r.text)))) : [h('div', { class: 'empty' }, 'Nothing yet.')]))));
  }
  setInterval(() => { if (cur === 'imagebank' && !document.activeElement?.matches('#ibaddr')) loadIb().catch(() => {}); }, 10000);

  (window.RP_PLUGIN_SECTIONS = window.RP_PLUGIN_SECTIONS || []).push({ group: 'Photos and printing', after: 'printing',
    section: { id: 'imagebank', title: 'Image Bank', desc: 'Every edited photo into your Image Bank, as the customer’s profile photo.', foot: 'instant', body: imagebankBody } });
})();
