/* productionPineapple drop page (okamotodesigns). Plain JS, no build step.
 * Everything user-supplied goes into the DOM via textContent, never innerHTML. */
(function () {
  'use strict';

  const $ = (sel) => document.querySelector(sel);
  const el = (tag, props, ...kids) => {
    const n = document.createElement(tag);
    Object.assign(n, props || {});
    kids.forEach((k) => k != null && n.append(k));
    return n;
  };
  let INFO = {};
  // delete keys for files this phone uploaded: { id: key }
  const owned = () => { try { return JSON.parse(localStorage.getItem('pp_owned') || '{}'); } catch (e) { return {}; } };
  const setOwned = (o) => localStorage.setItem('pp_owned', JSON.stringify(o));

  // ---------------------------------------------------------- utils

  function fmtSize(n) {
    const u = ['B', 'KB', 'MB', 'GB', 'TB'];
    let i = 0;
    while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
    return (i ? n.toFixed(1) : n) + ' ' + u[i];
  }
  function ago(t) {
    const s = Math.max(1, Math.floor(Date.now() / 1000 - t));
    if (s < 60) return s + 's ago';
    if (s < 3600) return Math.floor(s / 60) + 'm ago';
    if (s < 86400) return Math.floor(s / 3600) + 'h ago';
    return Math.floor(s / 86400) + 'd ago';
  }
  function left(t) {
    const s = Math.floor(t - Date.now() / 1000);
    if (s <= 0) return 'expiring';
    if (s < 3600) return Math.ceil(s / 60) + 'm left';
    if (s < 86400) return Math.ceil(s / 3600) + 'h left';
    return Math.ceil(s / 86400) + 'd left';
  }
  async function api(path, opts) {
    const r = await fetch(path, Object.assign({ cache: 'no-store', credentials: 'same-origin' }, opts || {}));
    let data = null;
    try { data = await r.json(); } catch (e) { /* non-json */ }
    if (!r.ok) throw new Error((data && data.error) || ('HTTP ' + r.status));
    return data;
  }
  function badge(text, hot) { return el('span', { className: 'badge' + (hot ? ' hot' : ''), textContent: text }); }
  const isMedia = (m) => /^(audio|video)\//.test(m || '');
  const isImage = (m) => /^image\/(png|jpeg|gif|webp)$/.test(m || '');

  // the old PirateBox captive-browser problem: iOS's sign-in pop-up can't save files.
  // Its user agent has no "Safari" token, which is the tell.
  const inCaptiveSheet = () => /iPhone|iPad/.test(navigator.userAgent) && !/Safari/.test(navigator.userAgent);

  // ---------------------------------------------------------- tabs

  document.querySelectorAll('#tabs button').forEach((b) => b.addEventListener('click', () => show(b.dataset.tab)));
  function show(tab) {
    document.querySelectorAll('#tabs button').forEach((b) => b.classList.toggle('active', b.dataset.tab === tab));
    document.querySelectorAll('.tab').forEach((s) => s.classList.toggle('active', s.id === tab));
    if (tab === 'library') loadLibrary();
    if (tab === 'board') loadBoard();
    if (tab === 'shout') loadShouts(true);
    if (tab === 'share') drawQR();
    location.hash = tab;
  }

  // ---------------------------------------------------------- info

  async function loadInfo() {
    INFO = await api('/api/info');
    document.title = INFO.title;
    $('#title').textContent = INFO.title;
    const pct = INFO.cap ? Math.min(100, (INFO.used / INFO.cap) * 100) : 100;
    $('#meter-fill').style.width = pct.toFixed(1) + '%';
    $('#meter-text').textContent = fmtSize(INFO.used) + ' of ' + fmtSize(INFO.cap) + ' used' +
      (INFO.store === 'usb' ? ' (USB)' : '') + ' · ' + INFO.clients + ' connected';
    document.querySelectorAll('[data-feature]').forEach((n) => { n.hidden = !INFO[n.dataset.feature]; });
    document.querySelectorAll('[data-admin]').forEach((n) => { n.hidden = !INFO.admin; });
    document.querySelectorAll('[data-adminable]').forEach((n) => { n.hidden = !(INFO.admin || INFO.drop_admin); });
    document.querySelectorAll('[data-login]').forEach((n) => { n.hidden = INFO.admin || !INFO.drop_admin; });
    document.querySelectorAll('[data-session]').forEach((n) => { n.hidden = !INFO.session; });
    $('#captive-hint').hidden = !inCaptiveSheet();
    const sel = $('#expiry');
    if (!sel.options.length) {
      const names = { never: 'Never', '1h': '1 hour', '1d': '1 day', '1w': '1 week' };
      INFO.expiry_options.forEach((o) => sel.append(el('option', { value: o, textContent: names[o] || o })));
      sel.value = INFO.default_expiry;
    }
  }

  // ---------------------------------------------------------- drop files

  async function loadFiles() {
    const files = await api('/api/files');
    files.sort((a, b) => b.created - a.created);
    const list = $('#file-list');
    list.replaceChildren(...files.map(fileRow));
    $('#files-empty').hidden = files.length > 0;
  }

  function fileRow(f) {
    const li = $('#file-row').content.firstElementChild.cloneNode(true);
    const a = li.querySelector('.name');
    a.textContent = f.name;
    a.href = '/f/' + f.id + '/' + encodeURIComponent(f.name);
    a.setAttribute('download', f.name);
    const meta = li.querySelector('.meta');
    meta.textContent = fmtSize(f.size) + ' · ' + ago(f.created);
    if (f.expires) meta.append(badge(left(f.expires)));
    if (f.burn) meta.append(badge('one download', true));
    const actions = li.querySelector('.actions');
    if (!f.burn && (isMedia(f.mime) || isImage(f.mime))) {
      actions.append(el('button', { className: 'ghost', textContent: 'Play', type: 'button', onclick: () => preview(li, '/f/' + f.id + '?inline=1', f.mime) }));
    }
    const key = owned()[f.id];
    if (INFO.admin || key) {
      actions.append(el('button', { className: 'ghost', textContent: 'Delete', type: 'button', onclick: async () => {
        if (!confirm('Delete ' + f.name + '?')) return;
        try {
          await api('/api/files/' + f.id + (INFO.admin ? '' : '?key=' + encodeURIComponent(key)), { method: 'DELETE' });
        } catch (e) { alert(e.message); }
        const o = owned(); delete o[f.id]; setOwned(o);
        refresh();
      } }));
    }
    return li;
  }

  function preview(li, src, mime) {
    const old = li.querySelector('audio,video,img.pv');
    if (old) { old.remove(); return; }
    let n;
    if (/^audio\//.test(mime)) n = el('audio', { controls: true, src: src, autoplay: true });
    else if (/^video\//.test(mime)) n = el('video', { controls: true, src: src, autoplay: true, playsInline: true });
    else n = el('img', { src: src, className: 'pv', style: 'max-width:100%;border-radius:6px;margin-top:8px' });
    n.style.flexBasis = '100%';
    n.style.order = 4;
    li.append(n);
  }

  // ---------------------------------------------------------- upload

  function putFile(url, file, bar) {
    return new Promise((resolve, reject) => {
      const x = new XMLHttpRequest();
      x.open('PUT', url);
      x.upload.onprogress = (e) => { if (e.lengthComputable) bar.style.width = (100 * e.loaded / e.total).toFixed(1) + '%'; };
      x.onload = () => {
        let d = {};
        try { d = JSON.parse(x.responseText); } catch (e) { /* ignore */ }
        if (x.status >= 200 && x.status < 300) resolve(d); else reject(new Error(d.error || ('HTTP ' + x.status)));
      };
      x.onerror = () => reject(new Error('connection dropped'));
      x.send(file);
    });
  }

  function progressRow(where, name) {
    const fill = el('div');
    const label = el('div', { className: 'muted', textContent: name });
    const wrap = el('div', {}, label, el('div', { className: 'bar' }, fill));
    where.append(wrap);
    return { fill, label, wrap };
  }

  async function uploadFiles(files) {
    const pins = [];
    for (const file of files) {
      const ext = (file.name.split('.').pop() || '').toLowerCase();
      const p = progressRow($('#progress'), file.name);
      if (INFO.blocked_ext.includes(ext)) { p.label.textContent = file.name + ': .' + ext + ' files are not allowed'; continue; }
      if (file.size > INFO.max_file) { p.label.textContent = file.name + ': too big (max ' + fmtSize(INFO.max_file) + ')'; continue; }
      const q = new URLSearchParams({
        name: file.name, expiry: $('#expiry').value,
        burn: $('#burn').checked ? '1' : '0', pin: $('#pin').checked ? '1' : '0',
      });
      try {
        const res = await putFile('/api/upload?' + q, file, p.fill);
        p.wrap.remove();
        if (res.owner) { const o = owned(); o[res.id] = res.owner; setOwned(o); }
        if (res.pin) pins.push({ name: res.name, pin: res.pin });
      } catch (e) {
        p.label.textContent = file.name + ': ' + e.message;
      }
    }
    if (pins.length) {
      const card = $('#pin-result');
      card.replaceChildren(el('p', { className: 'muted', textContent: 'Give this code to whoever is picking it up. It won\'t be shown again.' }));
      pins.forEach((p) => card.append(el('div', { className: 'muted', textContent: p.name }), el('div', { className: 'code', textContent: p.pin })));
      card.append(el('button', { className: 'ghost', textContent: 'Done', type: 'button', onclick: () => { card.hidden = true; } }));
      card.hidden = false;
    }
    refresh();
  }

  const zone = $('#drop-zone');
  $('#file-input').addEventListener('change', (e) => { uploadFiles([...e.target.files]); e.target.value = ''; });
  ['dragenter', 'dragover'].forEach((ev) => zone.addEventListener(ev, (e) => { e.preventDefault(); zone.classList.add('over'); }));
  ['dragleave', 'drop'].forEach((ev) => zone.addEventListener(ev, (e) => { e.preventDefault(); zone.classList.remove('over'); }));
  zone.addEventListener('drop', (e) => uploadFiles([...e.dataTransfer.files]));
  $('#upload').addEventListener('submit', (e) => e.preventDefault());

  // Android's "Sign in to network" pop-up is a bare WebView ("; wv)" in its user agent) with no file
  // chooser, so the upload box does nothing there. Show a copyable link to open in a real browser instead.
  if (/Android[^)]*; wv\)/.test(navigator.userAgent)) {
    document.body.classList.add('in-popup');
    const url = location.origin + '/';
    $('#popup-url').textContent = url;
    $('#copy-url').addEventListener('click', () => {
      const btn = $('#copy-url');
      const done = (ok) => { btn.textContent = ok ? 'Copied' : 'Press and hold the link to copy it'; };
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(url).then(() => done(true), () => done(false));
        return;
      }
      const ta = el('textarea', { value: url, readOnly: true });
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.append(ta);
      ta.select();
      let ok = false;
      try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
      ta.remove();
      done(ok);
    });
  }

  // ---------------------------------------------------------- library

  async function loadLibrary() {
    const items = await api('/api/library');
    const list = $('#library-list');
    list.replaceChildren(...items.map((f) => {
      const li = $('#file-row').content.firstElementChild.cloneNode(true);
      const a = li.querySelector('.name');
      const href = '/l/' + f.path.split('/').map(encodeURIComponent).join('/');
      const builtin = f.store === 'builtin';
      a.textContent = f.path;
      if (builtin) {
        a.href = href;                       // shipped docs open as readable text
        a.target = '_blank';
      } else {
        a.href = href;
        a.setAttribute('download', f.path.split('/').pop());
      }
      li.querySelector('.meta').textContent = fmtSize(f.size);
      if (builtin) li.querySelector('.meta').append(badge('built in'));
      const actions = li.querySelector('.actions');
      if (isMedia(f.mime) || isImage(f.mime)) {
        actions.append(el('button', { className: 'ghost', textContent: 'Play', type: 'button', onclick: () => preview(li, href + '?inline=1', f.mime) }));
      }
      if (INFO.admin && !builtin) {
        actions.append(el('button', { className: 'ghost', textContent: 'Delete', type: 'button', onclick: async () => {
          if (!confirm('Delete ' + f.path + ' from the library?')) return;
          await api('/api/library?path=' + encodeURIComponent(f.path), { method: 'DELETE' });
          loadLibrary(); loadInfo();
        } }));
      }
      return li;
    }));
    $('#library-empty').hidden = items.length > 0;
  }

  async function stockLibrary(files) {
    for (const file of files) {
      const rel = file.webkitRelativePath || file.name;
      const p = progressRow($('#lib-progress'), rel);
      try {
        await putFile('/api/library?path=' + encodeURIComponent(rel), file, p.fill);
        p.wrap.remove();
      } catch (e) {
        p.label.textContent = rel + ': ' + e.message;
      }
    }
    loadInfo();
  }
  $('#lib-files').addEventListener('change', (e) => { stockLibrary([...e.target.files]); e.target.value = ''; });
  $('#lib-folder').addEventListener('change', (e) => { stockLibrary([...e.target.files]); e.target.value = ''; });

  // ---------------------------------------------------------- pickup

  $('#pickup-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const code = $('#pickup-code').value.trim();
    const msg = $('#pickup-msg');
    if (!/^\d{6}$/.test(code)) { msg.textContent = 'Codes are 6 digits.'; return; }
    // HEAD first so a wrong code shows a message instead of a broken download
    const r = await fetch('/p/' + code, { method: 'HEAD', cache: 'no-store' });
    if (!r.ok) { msg.textContent = r.status === 429 ? 'Too many tries. Wait 10 minutes.' : 'No drop with that code.'; return; }
    msg.textContent = 'Downloading…';
    location.href = '/p/' + code;
  });

  // ---------------------------------------------------------- board

  async function loadBoard() {
    const threads = await api('/api/board');
    $('#threads').replaceChildren(...threads.map((t) => {
      const box = el('div', { className: 'thread' }, renderPost(t));
      (t.replies || []).forEach((r) => box.append(renderPost(r)));
      if (t.pinned) { box.classList.add('pinned'); return box; }
      const input = el('input', { placeholder: 'Reply', maxLength: 4000 });
      const form = el('form', { className: 'reply' }, input, el('button', { textContent: 'Reply' }));
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        if (!input.value.trim()) return;
        try {
          await api('/api/board', { method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ parent: t.id, text: input.value, name: $('#board-name').value }) });
          loadBoard();
        } catch (err) { alert(err.message); }
      });
      box.append(form);
      return box;
    }));
  }

  function renderPost(p) {
    const n = el('div', { className: 'post' });
    const who = el('div', { className: 'who', textContent: p.pinned ? p.name + ' · pinned' : p.name + ' · ' + ago(p.t) });
    if (INFO.admin && !p.pinned) {
      who.append(' ', el('button', { className: 'ghost', textContent: 'Delete', type: 'button', onclick: async () => {
        await api('/api/board/' + p.id, { method: 'DELETE' }); loadBoard();
      } }));
    }
    n.append(who);
    if (p.subject) n.append(el('div', { className: 'subject', textContent: p.subject }));
    if (p.image) n.append(el('img', { src: '/f/' + p.image + '?inline=1', loading: 'lazy', alt: '' }));
    if (p.text) n.append(el('div', { className: 'text', textContent: p.text }));
    return n;
  }

  $('#board-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    let image = '';
    const f = $('#board-image').files[0];
    try {
      if (f) {
        const q = new URLSearchParams({ name: f.name, attach: '1' });
        image = (await putFile('/api/upload?' + q, f, el('div'))).id;
      }
      await api('/api/board', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: $('#board-name').value, subject: $('#board-subject').value, text: $('#board-text').value, image }) });
      $('#board-subject').value = ''; $('#board-text').value = ''; $('#board-image').value = '';
      loadBoard();
    } catch (err) { alert(err.message); }
  });

  // ---------------------------------------------------------- shoutbox

  let shoutCount = -1;
  async function loadShouts(force) {
    if (!INFO.shoutbox) return;
    const shouts = await api('/api/shout');
    if (!force && shouts.length === shoutCount) return;
    shoutCount = shouts.length;
    const box = $('#shouts');
    const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
    box.replaceChildren(...shouts.map((s) => {
      const row = el('div', { className: 'shout' },
        el('span', { className: 'who', textContent: s.name }),
        el('span', { textContent: s.msg }),
        el('span', { className: 'when', textContent: ago(s.t) }));
      if (INFO.admin) row.append(' ', el('button', { className: 'ghost', textContent: '×', type: 'button', onclick: async () => {
        await api('/api/shout/' + s.id, { method: 'DELETE' }); loadShouts(true);
      } }));
      return row;
    }));
    if (atBottom || force) box.scrollTop = box.scrollHeight;
  }
  $('#shout-name').value = localStorage.getItem('pp_name') || '';
  $('#shout-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const msg = $('#shout-msg').value.trim();
    if (!msg) return;
    localStorage.setItem('pp_name', $('#shout-name').value);
    try {
      await api('/api/shout', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: $('#shout-name').value, msg }) });
      $('#shout-msg').value = '';
      loadShouts(true);
    } catch (err) { alert(err.message); }
  });

  // ---------------------------------------------------------- admin

  async function drawQR() {
    const w = await api('/api/share');
    const esc = (s) => s.replace(/([\\;,:"])/g, '\\$1');
    const payload = w.mode === 'private'
      ? 'WIFI:T:WPA;S:' + esc(w.ssid) + ';P:' + esc(w.passphrase) + ';;'
      : 'WIFI:T:nopass;S:' + esc(w.ssid) + ';;';
    $('#qr-text').textContent = 'Scan to join "' + w.ssid + '". The drop pops up on its own.';
    $('#qr2-text').textContent = 'Already on the network? Scan to open http://drop.lan';
    if (typeof window.qrcode !== 'function') { $('#qr').textContent = 'QR library missing.'; return; }
    window.qrcode.stringToBytes = window.qrcode.stringToBytesFuncs['UTF-8'];
    const svg = (data) => {
      const qr = window.qrcode(0, 'M');
      qr.addData(data);
      qr.make();
      return qr.createSvgTag({ cellSize: 6, margin: 0, scalable: true });   // generated by the library, no user HTML
    };
    $('#qr').innerHTML = svg(payload);
    $('#qr2').innerHTML = svg('http://drop.lan/');
  }
  $('#print-qr').addEventListener('click', () => window.print());

  // challenge-response: proof = sha256(nonce + sha256(salt + password)); the password never leaves the phone
  $('#login').addEventListener('submit', async (e) => {
    e.preventDefault();
    const msg = $('#login-msg');
    msg.textContent = 'Checking…';
    try {
      const c = await api('/api/admin/challenge');
      const key = window.sha256(c.salt + $('#login-pass').value);
      const r = await fetch('/api/admin/login', { method: 'POST', cache: 'no-store', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ nonce: c.nonce, proof: window.sha256(c.nonce + key) }) });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) {
        $('#login-pass').value = '';
        if (d.roll) { msg.textContent = ''; rickroll(d); return; }
        throw new Error(d.error || ('HTTP ' + r.status));
      }
      $('#login-pass').value = '';
      msg.textContent = '';
      await refresh();
    } catch (err) { msg.textContent = err.message; }
  });
  // every wrong admin password gets rolled
  function rickroll(d) {
    const box = el('div', { id: 'rolled' });
    const close = el('button', { type: 'button', textContent: d.locked ? 'Locked out for 10 minutes' : 'Try again', disabled: true,
      onclick: () => box.remove() });
    if (d.clip) {
      const v = el('video', { src: d.clip, autoplay: true, playsInline: true, loop: true });
      box.append(v);
      v.play().catch(() => { v.muted = true; v.play(); box.append(el('p', { textContent: 'Tap for sound', onclick: () => { v.muted = false; } })); });
    } else {
      box.append(el('div', { className: 'spin', textContent: '🍍' }),
        el('h1', { textContent: 'Never gonna let you in.' }),
        el('p', { className: 'muted', textContent: 'Wrong password. You just got rolled.' }));
    }
    box.append(close);
    document.body.append(box);
    if (!d.locked) setTimeout(() => { close.disabled = false; }, 8000);
  }

  $('#logout').addEventListener('click', async () => {
    await api('/api/admin/logout', { method: 'POST' });
    await refresh();
  });

  $('#wipe').addEventListener('click', async () => {
    const lib = $('#wipe-library').checked;
    const shred = $('#wipe-shred').checked;
    if (!confirm('Wipe every drop, board post and shout' + (lib ? ', AND the library' : '') +
      (shred ? ', and shred it' : '') + '? This cannot be undone.')) return;
    const r = await api('/api/admin/wipe', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ library: lib, shred }) });
    alert('Wiped ' + r.deleted + ' drops.' + (r.shred ? ' Shredding is finishing in the background.' : ''));
    refresh();
  });

  // ---------------------------------------------------------- loop

  async function refresh() {
    try {
      await loadInfo();
      await loadFiles();
      const tab = document.querySelector('.tab.active').id;
      if (tab === 'shout') loadShouts(false);
    } catch (e) { /* drop probably restarting; try again next tick */ }
  }

  (async function init() {
    await refresh();
    const want = location.hash.slice(1);
    if (want && document.getElementById(want)) show(want);
    setInterval(refresh, 5000);
  })();
})();
