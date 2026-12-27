'use strict';
const $ = (s, r = document) => r.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const money = c => (c / 100).toLocaleString('en-CA', {style: 'currency', currency: 'CAD'});
const toCents = v => Math.round(parseFloat(String(v).replace(/[$,\s]/g, '')) * 100);
const dollars = c => (c / 100).toFixed(2);
const mlabel = m => { const [y, mo] = m.split('-').map(Number); return new Date(y, mo - 1, 1).toLocaleString('en-CA', {month: 'long', year: 'numeric'}); };
const mshort = m => { const [y, mo] = m.split('-').map(Number); return new Date(y, mo - 1, 1).toLocaleString('en-CA', {month: 'short'}); };
const dlabel = d => { if (!d) return ''; const [y, m, dd] = d.split('-').map(Number); return new Date(y, m - 1, dd).toLocaleDateString('en-CA', {month: 'short', day: 'numeric', year: 'numeric'}); };
const enPaid = () => ($('#enCard').value || '');
const enCardId = () => { const v = enPaid(); return v.startsWith('c:') ? +v.slice(2) : null; };
const ord = n => n + ([11, 12, 13].includes(n % 100) ? 'th' : ({1: 'st', 2: 'nd', 3: 'rd'})[n % 10] || 'th');
const FREQS = [['once', 'Once'], ['weekly', 'Weekly'], ['biweekly', 'Biweekly'], ['semimonthly', 'Semi-monthly'], ['monthly', 'Monthly'], ['yearly', 'Yearly']];
const freqLabel = f => (FREQS.find(x => x[0] === f) || FREQS[0])[1];
const txTitle = t => { const d = String(t.description || '').replace(/\s*\(from [^)]*\)\s*$/, '').trim(); return t.source === 'manual' && (!d || d === 'Entered by hand') ? itemLabel(t.item_id) : d; };
const paidOptions = sel => `<option value=""${sel === '' ? ' selected' : ''}>Not specified / cash</option><optgroup label="Credit cards">${L.cards.filter(k => k.kind === 'credit').map(k => `<option value="c:${k.id}"${sel === 'c:' + k.id ? ' selected' : ''}>${esc(k.name)}</option>`).join('')}</optgroup><optgroup label="Bank accounts">${(L.accounts || []).filter(a => a.active !== 0).map(a => `<option value="a:${esc(a.key)}"${sel === 'a:' + a.key ? ' selected' : ''}>${esc(a.name)}</option>`).join('')}</optgroup>`;
const editSched = (row, b) => { const eb = row.querySelector('[data-act=tx-edit]') || b, f = row.querySelector('[data-te=freq]').value, st = row.querySelector('[data-te=start]').value, o = {}; if (f !== (eb.dataset.freq || 'once')) o.freq = f; if (st && st !== (eb.dataset.start || '')) o.start = st; return o; };
const enAcct = () => { const v = enPaid(); return v.startsWith('a:') ? v.slice(2) : null; };
const enDesc = () => $('#enNote').value.trim();
const ACCTS = () => (L && L.accounts ? L.accounts : []).map(a => [a.key, a.name]);
const debitKey = d => { const ks = ACCTS().map(a => a[0]); return ks.includes(d.account) ? d.account : (ST.cards_account && ks.includes(ST.cards_account) ? ST.cards_account : (ks[0] || '')); };
const acctSelect = (sel, attrs) => `<select data-f="acct" ${attrs || ''}>${ACCTS().map(([k, n]) => `<option value="${k}"${k === sel ? ' selected' : ''}>${esc(n)}</option>`).join('')}</select>`;
const payLabel = n => (n === 1 ? ST.pay_label_1 : ST.pay_label_2) || (n === 1 ? 'Your pay' : "Partner's pay");
const etPeople = () => { try { return JSON.parse(ST.etransfer_people || '[]'); } catch (e) { return []; } };
const SPEND = ['purchase', 'refund', 'fee', 'interest'];
let L = null;           // lookups: sections, items, cards
let IMP = [];           // statements being reviewed
let REMEMBER = true;

function toast(msg) { const t = $('#toast'); t.textContent = msg; t.classList.add('show'); clearTimeout(toast.h); toast.h = setTimeout(() => t.classList.remove('show'), 3200); }

async function api(path, opts = {}) {
  const o = {credentials: 'same-origin', ...opts};
  if (o.json !== undefined) { o.method = o.method || 'POST'; o.headers = {'Content-Type': 'application/json'}; o.body = JSON.stringify(o.json); delete o.json; }
  const r = await fetch(path, o);
  if (r.status === 401 && path !== '/api/login') { showLogin(); throw new Error('Please sign in.'); }
  if (r.status === 403) { let d = null; try { d = await r.clone().json(); } catch (e) {} if (d && /password first/.test(d.detail || '')) { showSetPw(); throw new Error('Please sign in.'); } }
  let data = null; try { data = await r.json(); } catch (e) {}
  if (!r.ok) {
    let msg = data && data.detail;
    if (Array.isArray(msg)) msg = 'Check the values you entered.';
    const e = new Error(msg || 'Something went wrong.'); e.status = r.status; throw e;
  }
  return data;
}
async function loadLookups() { L = await api('/api/lookups'); }
function itemOptions(sel, withBlank) {
  let h = withBlank ? `<option value="">Choose a category…</option>` : '';
  for (const s of L.sections) {
    const its = L.items.filter(i => i.section_id === s.id);
    if (!its.length) continue;
    h += `<optgroup label="${esc(s.name)}">` + its.map(i => `<option value="${i.id}"${i.id === sel ? ' selected' : ''}>${esc(i.name)}</option>`).join('') + '</optgroup>';
  }
  return h;
}


// ---------------------------------------------------------------- appearance
const PALETTES = {
  blue:   {name: 'Blue', dot: '#235aa8', light: {}, dark: {}},
  purple: {name: 'Purple', dot: '#5b4fb3', light: {'--brand': '#5b4fb3', '--brand-soft': '#e6e3f2', '--brand2': '#9d94d6'}, dark: {'--brand': '#a69bf0', '--brand-ink': '#14102b', '--brand-soft': '#2a2640', '--brand2': '#c7c0f5'}},
  teal:   {name: 'Teal', dot: '#1e7a82', light: {'--brand': '#1e7a82', '--brand-soft': '#dcebec', '--brand2': '#7fb9bd'}, dark: {'--brand': '#62cdd3', '--brand-ink': '#08262a', '--brand-soft': '#1f3436', '--brand2': '#9ce0e4'}},
  green:  {name: 'Green', dot: '#3b7d3f', light: {'--brand': '#3b7d3f', '--brand-soft': '#e0eadb', '--brand2': '#8fbb8f'}, dark: {'--brand': '#8fd08f', '--brand-ink': '#0f2410', '--brand-soft': '#25352a', '--brand2': '#b4e2b4'}},
  orange: {name: 'Orange', dot: '#b8601a', light: {'--brand': '#b8601a', '--brand-soft': '#f1e1d0', '--brand2': '#dba878'}, dark: {'--brand': '#f0a468', '--brand-ink': '#2b1404', '--brand-soft': '#3d2c1e', '--brand2': '#f5c39a'}},
  rose:   {name: 'Rose', dot: '#b0476a', light: {'--brand': '#b0476a', '--brand-soft': '#f1dfe5', '--brand2': '#d89cb2'}, dark: {'--brand': '#f09bb8', '--brand-ink': '#2b0d17', '--brand-soft': '#3e252d', '--brand2': '#f5bfd1'}},
  slate:  {name: 'Slate gray', dot: '#4f5b6b', light: {'--brand': '#4f5b6b', '--brand-soft': '#e2e5e9', '--brand2': '#9aa5b4'}, dark: {'--brand': '#a9b4c4', '--brand-ink': '#12161b', '--brand-soft': '#2a2f36', '--brand2': '#c8d0db'}},
  white:  {name: 'White', dot: '#f1f3f5', light: {'--brand': '#2a2f36', '--brand-soft': '#e8e8e6', '--brand2': '#8b9097', '--bg': '#f8f8f6', '--surface': '#f8f8f6', '--line': '#dedcd6', '--track': '#e8e6e0'}, dark: {'--brand': '#f1f3f5', '--brand-ink': '#15181c', '--brand-soft': '#2c3036', '--brand2': '#c9ced4'}},
};
let THEME = {theme: 'blue', mode: 'auto'};
function applyTheme(theme, mode) {
  if (!PALETTES[theme]) theme = 'blue';
  if (!['auto', 'light', 'dark'].includes(mode)) mode = 'auto';
  THEME = {theme, mode};
  const dark = mode === 'dark' || (mode === 'auto' && window.matchMedia && matchMedia('(prefers-color-scheme: dark)').matches);
  const root = document.documentElement;
  root.dataset.mode = dark ? 'dark' : 'light';
  for (const pal of Object.values(PALETTES)) for (const k of [...Object.keys(pal.light), ...Object.keys(pal.dark)]) root.style.removeProperty(k);
  for (const [k, v] of Object.entries(PALETTES[theme][dark ? 'dark' : 'light'])) root.style.setProperty(k, v);
  const bg = getComputedStyle(root).getPropertyValue('--bg').trim();
  const m = document.querySelector('meta[name=theme-color]'); if (m && bg) m.content = bg;
  try { localStorage.setItem('theme', JSON.stringify(THEME)); } catch (e) {}
}
try { const t = JSON.parse(localStorage.getItem('theme') || 'null'); if (t) applyTheme(t.theme, t.mode); } catch (e) {}
if (window.matchMedia) matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => applyTheme(THEME.theme, THEME.mode));

// ---------------------------------------------------------------- category picker (search or add)
function vendorName(d) { const w = []; for (const t of String(d || '').replace(/[*#]/g, ' ').split(/\s+/)) { if (!t || /\d{3,}/.test(t)) break; w.push(t.charAt(0).toUpperCase() + t.slice(1).toLowerCase()); if (w.length === 2) break; } return w.join(' '); }
function pickCategory(currentId, hint, prefill) {
  return new Promise(resolve => {
    const dlg = document.createElement('dialog'); dlg.className = 'picker';
    const secOpts = '<option value="">Choose a section…</option>' + L.sections.map(x => `<option value="${x.id}">${esc(x.name)} (${esc(bucketName(x.bucket))})</option>`).join('');
    dlg.innerHTML = `<h2 style="margin:0 0 4px">Choose a category</h2>${hint ? `<p class="small muted" style="margin:0 0 8px">${esc(hint)}</p>` : ''}${currentId ? `<p class="small" id="pnow" style="margin:0 0 8px">Now under <strong>${esc(itemWhere(currentId))}</strong></p>` : ''}
      <input type="search" id="pq" placeholder="Search categories…" aria-label="Search categories" autocomplete="off" style="width:100%">
      <div class="plist" id="plist"></div>
      <div class="newbox"><strong class="small">Not there? Add a new category</strong>
        <div class="row" style="margin-top:6px"><input id="pnew" placeholder="Name, e.g. Car Wash" aria-label="New category name" style="flex:1;min-width:140px">
        <select id="psec" aria-label="Section for the new category">${secOpts}<option value="new">+ New section…</option></select></div>
        <div class="row" id="pnewsec" hidden style="margin-top:6px"><input id="psecname" placeholder="New section name, e.g. Pets" aria-label="New section name" style="flex:1;min-width:140px">
        <select id="psecbucket" aria-label="Type of the new section"><option value="needs">Needs</option><option value="wants" selected>Wants</option><option value="savings">Savings</option></select></div>
        <div class="row between" style="margin-top:8px"><span id="perr" class="err small"></span><button class="btn primary sm" id="padd">Add and use</button></div></div>
      <div class="row" style="justify-content:flex-end;margin-top:8px"><button class="btn sm" id="pcancel">Cancel</button></div>`;
    document.body.appendChild(dlg);
    let done = false; const fin = v => { if (done) return; done = true; dlg.close(); dlg.remove(); resolve(v); };
    const q = dlg.querySelector('#pq'), list = dlg.querySelector('#plist'), nn = dlg.querySelector('#pnew');
    let typedNew = false;
    const psec = dlg.querySelector('#psec'), newSec = dlg.querySelector('#pnewsec'), secName = dlg.querySelector('#psecname');
    psec.value = '';   // never guess: a guessed section files the entry somewhere you didn't pick
    psec.addEventListener('change', () => { newSec.hidden = psec.value !== 'new'; if (!newSec.hidden) secName.focus(); });
    const draw = () => {
      const t = q.value.trim().toLowerCase(); let h = '';
      for (const sec of L.sections) {
        const its = L.items.filter(i => i.section_id === sec.id && (!t || i.name.toLowerCase().includes(t) || sec.name.toLowerCase().includes(t)));
        if (!its.length) continue;
        h += `<div class="ph">${esc(sec.name)}</div>` + its.map(i => `<button type="button" class="po${i.id === currentId ? ' cur' : ''}" data-id="${i.id}">${esc(i.name)}</button>`).join('');
      }
      list.innerHTML = h || `<p class="muted small" style="padding:8px">No match. Add it below.</p>`;
      if (!typedNew) nn.value = q.value.trim() || prefill || '';
    };
    q.addEventListener('input', draw); nn.addEventListener('input', () => { typedNew = true; });
    list.addEventListener('click', e => { const b = e.target.closest('.po'); if (b) fin(+b.dataset.id); });
    dlg.querySelector('#pcancel').addEventListener('click', () => fin(null));
    dlg.addEventListener('cancel', e => { e.preventDefault(); fin(null); });
    dlg.querySelector('#padd').addEventListener('click', async () => {
      const name = nn.value.trim(); let sid = +psec.value;
      if (!name) { dlg.querySelector('#perr').textContent = 'Type a name first.'; return; }
      if (!psec.value) { dlg.querySelector('#perr').textContent = 'Choose a section, so it counts as a need, want or saving.'; psec.focus(); return; }
      if (psec.value === 'new' && !secName.value.trim()) { dlg.querySelector('#perr').textContent = 'Type a name for the new section.'; secName.focus(); return; }
      const dup = L.items.find(i => i.section_id === sid && i.name.toLowerCase() === name.toLowerCase());
      if (dup) return fin(dup.id);
      try {
        if (psec.value === 'new') {
          const sn = secName.value.trim(), have = L.sections.find(x => x.name.toLowerCase() === sn.toLowerCase());
          if (have) sid = have.id;
          else {
            sid = (await api('/api/sections', {json: {name: sn, bucket: dlg.querySelector('#psecbucket').value}})).id;
            const fresh = await api('/api/lookups'); L.sections = fresh.sections; L.items = fresh.items;
            psec.querySelector('option[value=new]').insertAdjacentHTML('beforebegin', `<option value="${sid}">${esc(sn)}</option>`);
          }
          psec.value = sid; newSec.hidden = true;
          const dup2 = L.items.find(i => i.section_id === sid && i.name.toLowerCase() === name.toLowerCase());
          if (dup2) return fin(dup2.id);
        }
        const r = await api('/api/items', {json: {section_id: sid, name}});
        const fresh = await api('/api/lookups'); L.sections = fresh.sections; L.items = fresh.items;
        fin(r.id);
      } catch (err) { dlg.querySelector('#perr').textContent = err.message; }
    });
    draw(); dlg.showModal(); q.focus();
  });
}
const bucketName = b => ({needs: 'Needs', wants: 'Wants', savings: 'Savings', moneyback: 'Money back'})[b] || b;
const wherePath = (bucket, section, item) => [bucketName(bucket), section, item].join(' › ');
function itemWhere(id) { const i = L.items.find(x => x.id === id), s = i && L.sections.find(x => x.id === i.section_id); return s ? wherePath(s.bucket, s.name, i.name) : ''; }
const catBtn = (act, id, item, desc, month) => `<button type="button" class="btn sm pick duecat${item ? '' : ' empty'}" data-act="${act}" data-id="${id}" data-cur="${item || ''}" data-desc="${esc(desc)}" data-norule="1" data-month="${esc(month || '')}"${item ? ` title="${esc(itemWhere(item))}"` : ''} aria-label="Category for ${esc(desc)}"><span>${item ? esc(itemLabel(item)) : 'Choose a category…'}</span><span aria-hidden="true">▾</span></button>`;
function itemLabel(id) { const i = L.items.find(x => x.id === id); return i ? `${i.name}` : ''; }

// ---------------------------------------------------------------- login / routing
let ME = null, ST = {};
function showLogin() { $('#shell').hidden = true; $('#setpw').hidden = true; $('#login').hidden = false; $('#un').focus(); }
function showSetPw() { $('#shell').hidden = true; $('#login').hidden = true; $('#setpw').hidden = false; $('#np1').focus(); }
$('#loginForm').addEventListener('submit', async e => {
  e.preventDefault();
  try {
    const r = await api('/api/login', {json: {username: $('#un').value.trim(), password: $('#pw').value}});
    $('#pw').value = ''; $('#loginErr').textContent = '';
    if (r.must_change) return showSetPw();
    await start();
  } catch (err) { $('#loginErr').textContent = err.message; }
});
$('#setpwForm').addEventListener('submit', async e => {
  e.preventDefault();
  if ($('#np1').value !== $('#np2').value) { $('#setpwErr').textContent = "The two passwords don't match."; return; }
  try { await api('/api/password', {json: {password: $('#np1').value}}); $('#np1').value = $('#np2').value = ''; $('#setpwErr').textContent = ''; await start(); }
  catch (err) { $('#setpwErr').textContent = err.message; }
});
function applyNav(v) { document.body.dataset.nav = v === 'top' ? 'top' : 'left'; }
async function start() {
  const me = await fetch('/api/me', {credentials: 'same-origin'}).then(r => r.json());
  if (!me.signed_in) return showLogin();
  if (me.must_change) return showSetPw();
  ME = me;
  $('#login').hidden = true; $('#setpw').hidden = true; $('#shell').hidden = false;
  $('#uname').textContent = me.user + (me.books ? ` · ${me.books}'s books${me.can_edit ? '' : ', view only'}` : ''); $('#userbox').hidden = false;
  await loadLookups();
  try { ST = await api('/api/settings'); applyTheme(ST.theme, ST.mode); applyNav(ST.nav); } catch (e) {}
  route();
}
window.addEventListener('hashchange', route);
async function refresh() {            // redraw the page after a change, staying where you were
  const y = window.scrollY, main = $('#main');
  main.style.minHeight = main.offsetHeight + 'px';
  try { await route(); } finally { window.scrollTo(0, y); main.style.minHeight = ''; }
}
async function route() {
  const [tab, arg] = (location.hash.slice(1) || 'home').split('/');
  document.querySelectorAll('#nav a').forEach(a => a.classList.toggle('on', a.dataset.tab === tab));
  if (tab !== 'setup') { const ns = $('#navsub'); if (ns) ns.innerHTML = ''; }
  const main = $('#main');
  try {
    if (tab === 'import') viewImport();
    else if (tab === 'months') { location.replace('#home' + (arg ? '/' + arg : '')); return; }
    else if (tab === 'setup') await viewSetup();
    else if (tab === 'account') viewAccount();
    else await viewHome(arg);
  } catch (e) { if (e.message !== 'Please sign in.') main.innerHTML = `<div class="note bad">${esc(e.message)}</div>`; }
  main.focus({preventScroll: true});
}

// ---------------------------------------------------------------- home
function dueBadge(c) {
  if (c.paid) return `<span class="pill ok">Paid</span>`;
  if (c.days_left === null) return `<span class="pill">No due date</span>`;
  if (c.days_left < 0) return `<span class="pill bad">Was due ${esc(dlabel(c.due_date))}</span>`;
  if (c.days_left <= 7) return `<span class="pill warn">Due in ${c.days_left} day${c.days_left === 1 ? '' : 's'} (${esc(dlabel(c.due_date))})</span>`;
  return `<span class="pill">Due ${esc(dlabel(c.due_date))}</span>`;
}
function chartSvg(e) {
  const vals = e.months.map(m => e.basis === 'needs_wants' ? m.needs + m.wants : m.needs);
  const max = Math.max(...vals, e.monthly_base, 1) * 1.1;
  const W = 300, H = 110, bw = Math.min(34, (W - 20) / vals.length - 8), gap = (W - bw * vals.length) / (vals.length + 1);
  let bars = '', lab = '';
  vals.forEach((v, i) => {
    const h = Math.max(1, v / max * 80), x = gap + i * (bw + gap), y = 90 - h, bad = e.months[i].flags.length;
    const mo = e.months[i].month, lbl = mlabel(mo);
    bars += `<a href="#home/${esc(mo)}" aria-label="Open ${esc(lbl)}"><rect x="${(x - gap / 2).toFixed(1)}" y="0" width="${(bw + gap).toFixed(1)}" height="108" fill="transparent"/><rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw}" height="${h.toFixed(1)}" rx="2" fill="currentColor" opacity="${bad ? .45 : .9}"/>
      <text x="${(x + bw / 2).toFixed(1)}" y="103" text-anchor="middle" style="text-decoration:underline">${esc(mshort(mo))}${bad ? '!' : ''}</text></a>`;
  });
  const ay = 90 - e.monthly_base / max * 80;
  return `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Monthly spending against the average">${bars}
    <line x1="0" x2="${W}" y1="${ay.toFixed(1)}" y2="${ay.toFixed(1)}" stroke="currentColor" stroke-dasharray="4 3" stroke-width="1"/>${lab}</svg>`;
}

const BKT = [['needs', 'Needs', 'var(--brand)'], ['wants', 'Wants', 'var(--warn)'], ['savings', 'Savings', 'var(--ok)']];
function miniDonut(w, done) {
  let off = 0, arcs = '';
  for (const [k, , col] of BKT) { const v = Math.max(0, Math.min(100 - off, w[k] || 0)); if (v) arcs += `<circle cx="18" cy="18" r="15.9" fill="none" stroke="${col}" stroke-width="4.2" stroke-dasharray="${v.toFixed(1)} ${(100 - v).toFixed(1)}" stroke-dashoffset="${(25 - off).toFixed(1)}"/>`; off += v; }
  return `<svg viewBox="0 0 36 36" class="mini" aria-hidden="true"><circle cx="18" cy="18" r="15.9" fill="none" stroke="var(--track)" stroke-width="4.2"/>${arcs}${done ? '<path d="M11.5 18.5l4.2 4.2 8.8-9.4" fill="none" stroke="var(--ok)" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>' : ''}</svg>`;
}
function bigWheel(label, pct, amt, col, key) {
  const R = 40, C = 2 * Math.PI * R, p = Math.max(0, Math.min(100, pct || 0));
  return `<button type="button" class="wheel" data-act="wheel" data-b="${key}" aria-label="${esc(label)}, ${Math.round(pct || 0)} percent. Show its categories."><svg viewBox="0 0 100 100" aria-hidden="true"><circle cx="50" cy="50" r="${R}" fill="none" stroke="var(--track)" stroke-width="13"/><circle cx="50" cy="50" r="${R}" fill="none" stroke="${col}" stroke-width="13" stroke-dasharray="${(C * p / 100).toFixed(1)} ${C.toFixed(1)}" transform="rotate(-90 50 50)"/><text x="50" y="57" text-anchor="middle" font-size="21">${Math.round(pct || 0)}%</text></svg>
    <div class="wl">${esc(label)}</div><div class="small muted num">${money(amt || 0)}</div></button>`;
}
function monthStrip(ms, cur) {
  return `<div class="mstrip" id="mstrip" role="tablist" aria-label="Months">${ms.map(x => `<a href="#home/${esc(x.month)}" class="chip${x.month === cur ? ' on' : ''}" role="tab" aria-selected="${x.month === cur}" aria-label="${esc(mlabel(x.month))}${x.paid.complete ? ', everything paid' : ''}">${miniDonut(x.wheels, x.paid.complete)}<span>${esc(mshort(x.month))}</span></a>`).join('')}</div>`;
}
function acctPanel(o, d) {
  const rows = o.accounts.map(a => `<div class="acct" data-key="${a.key}" data-float="${a.float}" data-out="${a.outflow}">
    <div class="an"><strong>${esc(a.name)}</strong><div class="small muted">keeps ${money(a.float)}${a.outflow ? ' · ' + money(a.outflow) + ' going out' : ''}</div></div>
    <div class="field"><label for="bal-${a.key}">Balance</label><span class="mi"><i>$</i><input id="bal-${a.key}" data-bal="${a.key}" inputmode="decimal" placeholder="0.00" size="8" value="${a.balance !== null ? dollars(a.balance) : ''}"></span></div>
    <div class="mv"><span class="small muted">Move in</span><strong class="num" data-mv>${a.move_in === null ? '–' : money(a.move_in)}</strong></div></div>`).join('');
  const fm = d.moves.fund_monthly;
  return `<h2>Accounts</h2>${rows}
    <div class="line" style="border-top:2px solid var(--ink)"><strong>Move in, all accounts</strong><strong class="num" id="mvTotal">${money(o.move_total)}</strong></div>
    ${o.missing_balances ? '<p class="small muted" style="margin:2px 0 6px">Enter every balance for the full total.</p>' : ''}
    ${fm ? `<div class="line"><span class="small">Emergency fund, to close the gap</span><span class="num">${money(fm)} a month</span></div>` : ''}
    <button class="btn sm primary" data-act="mbal-save" data-month="${esc(o.month)}">Save balances</button>`;
}
function paidBtn(act, id, month, paid) { return `<button class="btn sm${paid ? '' : ' primary'}" data-act="${act}" data-id="${id}" data-month="${esc(month)}" data-paid="${paid ? 0 : 1}">${paid ? '✓ Paid' : 'Mark as paid'}</button>`; }
function searchBox() {
  return `<div class="searchwrap"><label class="sr" for="q">Search transactions</label><input id="q" type="search" placeholder="Search all months: a store, a category, an amount…" autocomplete="off" data-act="search" aria-label="Search transactions"><div id="sres" aria-live="polite"></div></div>`;
}
let SQ = 0;
const OPENDD = new Set();
async function runSearch(q) {
  const box = $('#sres'); if (!box) return;
  q = q.trim();
  if (q.length < 2) { box.innerHTML = ''; return; }
  const id = ++SQ;
  let r; try { r = await api('/api/search?q=' + encodeURIComponent(q)); } catch (e) { return; }
  if (id !== SQ || !$('#sres')) return;
  if (!r.count) { box.innerHTML = `<p class="muted small" style="margin:10px 4px">Nothing found for "${esc(q)}".</p>`; return; }
  const byMonth = {}; r.rows.forEach(t => (byMonth[t.month] = byMonth[t.month] || []).push(t));
  box.innerHTML = `<div class="sum small"><strong>${r.count}${r.capped ? '+' : ''} found</strong> · ${money(r.total)} in ${r.months.length} month${r.months.length === 1 ? '' : 's'}: ${r.months.map(m => `<a href="#home/${esc(m.month)}">${esc(mlabel(m.month))} (${m.count})</a>`).join(', ')}</div>
   <div class="sres">${Object.keys(byMonth).map(m => `<div class="sm"><a class="smh" href="#home/${esc(m)}">${esc(mlabel(m))}</a>${byMonth[m].map(t => `<div class="sr-row"><span class="d small num">${esc((t.txn_date || '').slice(5))}</span><span class="ds">${esc(t.description)}<span class="small srcat${t.item ? ' muted' : ' err'}">${t.item ? esc(wherePath(t.bucket, t.section, t.item)) : 'No category yet'}${t.card ? ' · ' + esc(t.card) : ''}</span></span><span class="num t">${money(t.amount)}</span></div>`).join('')}</div>`).join('')}</div>`;
}
document.addEventListener('input', e => { if (e.target.id === 'q') { clearTimeout(runSearch.h); runSearch.h = setTimeout(() => runSearch(e.target.value), 220); } });
function fundBar(d) {
  const e = d.emergency, f = d.fund, g = d.glance || {};
  const hasFund = e.months.length > 0;
  const pct = hasFund && f.balance !== null && e.fund_target ? Math.max(0, Math.min(100, f.balance / e.fund_target * 100)) : null;
  const txt = pct === null ? 'Enter your balances' : `${Math.round(pct)}% of target${f.gap > 0 ? ' · ' + money(f.gap) + ' to go' : ' · reached'}`;
  if (!hasFund && !g.months) return '';
  const av = (lab, v, neg) => `<div><span class="gl">${lab}</span><span class="gv num ${neg && v !== null && v < 0 ? 'err' : ''}">${v === null || v === undefined ? '–' : money(v)}</span></div>`;
  const span = g.months ? `Averages over the last ${g.months} month${g.months === 1 ? '' : 's'}` : '';
  return `<div class="glance"><h2>Your money at a glance</h2>
    ${hasFund ? `<button type="button" class="gfund" data-act="fund-toggle" aria-expanded="false"><span class="gl">Emergency fund</span><span class="fb"><i style="width:${(pct || 0).toFixed(1)}%"></i></span><span class="gt num">${txt}</span><span class="gdet">Details <span class="car" aria-hidden="true">▾</span></span></button>` : '<div></div>'}
    <div><p class="small muted" style="margin:0 0 8px">${span}</p><div class="gavg">${av('Income', g.income)}${av('Spending', g.spending)}${av('Savings', g.savings)}${av('Left over', g.left, true)}</div></div></div>
    ${hasFund ? `<div class="fundfull" id="fundfull" hidden>${fundFull(d)}</div>` : ''}`;
}
function fundFull(d) {
  const e = d.emergency, f = d.fund, mv = d.moves, n = mv.fund_months;
  const pct = f.balance !== null && e.fund_target ? Math.max(0, Math.min(100, f.balance / e.fund_target * 100)) : 0;
  const R = 40, C = 2 * Math.PI * R;
  const stat = f.balance !== null ? [`<strong class="num">${money(f.balance)}</strong> in the fund${f.balance_date ? ' as of ' + esc(dlabel(f.balance_date)) : ''}`, `${Math.round(pct)}% of target`, f.months_covered != null ? `${f.months_covered} months covered` : '', f.gap > 0 ? `${money(f.gap)} to go` : 'target reached'].filter(Boolean).join(' · ') : 'Enter your account balances to compare with the target.';
  return `<div class="prog"><svg class="ring" viewBox="0 0 100 100" role="img" aria-label="${Math.round(pct)}% of target"><circle cx="50" cy="50" r="${R}" fill="none" stroke-width="14"/><circle cx="50" cy="50" r="${R}" fill="none" stroke="currentColor" stroke-width="14" stroke-dasharray="${(C * pct / 100).toFixed(1)} ${C.toFixed(1)}" transform="rotate(-90 50 50)"/><text x="50" y="56" text-anchor="middle" font-size="20">${f.balance !== null ? Math.round(pct) + '%' : '–'}</text></svg>
     <div style="flex:1;min-width:0"><div class="small muted">Target</div><div class="num" style="font-size:1.9rem;font-weight:300;line-height:1.1">${money(e.fund_target)}</div>
     <div class="bar2" style="margin-top:8px"><i style="width:${pct.toFixed(1)}%"></i></div></div></div>
    <p class="small" style="margin:6px 0">${stat}</p>
    <p class="small muted" style="margin:0 0 6px">${e.multiple} months of ${e.basis === 'needs_wants' ? 'needs and wants' : 'needs'} at ${money(e.monthly_base)}${e.insurance_total ? ` + ${money(e.insurance_total)} for next year's insurance` : ''}.</p>
    ${mv.fund_gap > 0 ? `<div class="line" style="border-top:1px solid var(--line)"><span>To close the gap over ${n} months</span><strong class="num">${money(mv.fund_monthly)} a month</strong></div>` : ''}
    <div class="accts">${f.accounts.map(a => `<div class="line"><label for="fb-${a.key}">${esc(a.name)}</label><span class="mi"><i>$</i><input id="fb-${a.key}" data-fund="${a.key}" inputmode="decimal" placeholder="0.00" value="${a.amount !== null ? dollars(a.amount) : ''}" size="10"></span></div>`).join('')}
      <div class="line"><strong>Total emergency savings</strong><strong class="num">${f.balance !== null ? money(f.balance) : '–'}</strong></div></div>
    <button class="btn sm primary" data-act="balance-save">Save balances</button>`;
}
async function monthBody(m, d) {
  const [o, md] = await Promise.all([api(`/api/months/${m}/overview`), monthDetail(m)]);
  const f = o.figures, w = o.wheels;
  const i1 = md.indexOf('<!--INC-->'), i2 = md.indexOf('<!--BYC-->'), i3 = md.indexOf('<!--REST-->');
  const flags = md.slice(0, md.indexOf('<div class="grid2"')), income = md.slice(i1 + 10, i2), rest = md.slice(i3 + 11);
  const cards = o.cards.length ? o.cards.map(c => `<div class="line"><div class="l"><div class="t">${esc(c.card)}${c.account_last4 ? ' •••• ' + esc(c.account_last4) : ''}</div><div class="small ${c.due_date && !c.paid ? 'duered' : 'muted'}">${c.due_date ? 'Due ' + esc(dlabel(c.due_date)) : 'No due date'}</div></div><div class="right"><div class="t num">${money(c.new_balance)}</div>${paidBtn('paid', c.id, m, c.paid)}</div></div>`).join('') : '<p class="muted small">No card statements for this month yet.</p>';
  const debs = o.debits.length ? o.debits.map(x => `<div class="line"><div class="l"><div class="t">${esc(x.name)}</div><div class="small muted">Monthly${x.day_of_month ? ' · the ' + ord(x.day_of_month) : ''} <input class="dayin" type="date" data-act="debit-day" data-id="${x.id}" min="${m}-01" max="${m}-${String(new Date(+m.slice(0, 4), +m.slice(5, 7), 0).getDate()).padStart(2, '0')}" value="${x.day_of_month ? m + '-' + String(Math.min(x.day_of_month, new Date(+m.slice(0, 4), +m.slice(5, 7), 0).getDate())).padStart(2, '0') : ''}" aria-label="Day of the month for ${esc(x.name)} (optional)"></div><label class="pf">Paid from ${acctSelect(x.account_key, `data-act="debit-acct" data-id="${x.id}" aria-label="Paid from for ${esc(x.name)}"`)}</label>${catBtn('debit-cat', x.id, x.item_id, x.name, m)}</div><div class="right"><span class="mi amt-mi"><i>$</i><input class="num" inputmode="decimal" data-act="debit-amt" data-id="${x.id}" data-month="${m}" value="${(x.amount / 100).toFixed(2)}" aria-label="This month's amount for ${esc(x.name)}"></span>${x.changed ? `<div class="small muted">usual ${money(x.base_amount)}</div>` : ''}${paidBtn('dpaid', x.id, m, x.paid)}<button class="btn sm danger" data-act="debit-end" data-id="${x.id}" data-month="${m}" data-name="${esc(x.name)}" aria-label="Delete ${esc(x.name)}">Delete</button></div></div>`).join('') : '<p class="muted small">No bank debits set up. Add them in Setup.</p>';
  const clean = t => String(t || '').replace(/\s*\(from [^)]*\)\s*$/, '').trim();
  const byAcct = (o.by_account_entries || []).map(e => { const note = clean(e.description); return `<div class="line"><div class="l"><div class="t">${esc(e.item || note || 'Entry')}</div><div class="small muted">${freqLabel(e.freq)}${e.dated ? ' · ' + dlabel(e.date).replace(/, \d{4}$/, '') : (e.day ? ' · the ' + ord(e.day) : '')}${note && note !== 'Entered by hand' && note !== e.item ? ' · ' + esc(note) : ''}</div><label class="pf">Paid from ${acctSelect(e.account_key, `data-act="entry-acct" data-id="${e.id}" aria-label="Paid from for ${esc(e.item || note)}"`)}</label>${catBtn('pick-tx', e.id, e.item_id, e.item || note)}</div><div class="right"><span class="mi amt-mi"><i>$</i><input class="num" inputmode="decimal" data-act="entry-amt" data-id="${e.id}" value="${(e.amount / 100).toFixed(2)}" aria-label="Amount for ${esc(e.item || note)}"></span><button class="btn sm${e.paid ? '' : ' primary'}" data-act="epaid" data-id="${e.id}" data-paid="${e.paid ? 0 : 1}">${e.paid ? '✓ Paid' : 'Mark as paid'}</button><button class="btn sm danger" data-act="tx-del" data-ask="1" data-id="${e.id}" data-rec="${e.freq !== 'once' ? 1 : 0}" aria-label="Delete ${esc(e.item || note)}">Delete</button></div></div>`; }).join('');
  const entLeft = (o.by_account_entries || []).filter(e => !e.paid).reduce((a, e) => a + e.amount, 0);
  const byc = md.slice(md.indexOf('<!--BYC-->') + 10, i3).replace(/<\/div><\/div>\s*$/, '</div>');
  const dueLeft = o.cards.filter(c => !c.paid).reduce((a, c) => a + Math.max(0, c.new_balance), 0) + o.debits.filter(x => !x.paid).reduce((a, x) => a + x.amount, 0) + entLeft;
  const tabs = [['income', 'Income'], ['accounts', 'Accounts'], ['due', 'Payments due'], ['spend', 'Spending']];
  const panels = {
    income: income,
    accounts: `<div id="acctPane">${acctPanel(o, d)}</div>`,
    due: `<div class="quad"><div class="pane"><div class="row between"><h2>Credit cards</h2><span class="num t">${money(o.cards.filter(c => !c.paid).reduce((a, c) => a + Math.max(0, c.new_balance), 0))} left</span></div><div class="divider">${cards}</div></div>
      <div class="pane"><div class="row between"><h2>Leaves your bank account</h2><span class="num t">${money(o.debits.filter(x => !x.paid).reduce((a, x) => a + x.amount, 0) + entLeft)} left</span></div><div class="divider">${debs}${byAcct}</div></div></div>${byc}`,
    spend: rest};
  if (!panels[MTAB]) MTAB = 'income';
  return `${flags}<div class="wheels">${BKT.map(([k, lab, col]) => bigWheel(lab, w[k], f[k], col, k)).join('')}</div>
    ${w.base === 'spending' ? '<p class="small muted center">No income entered for this month, so these are shares of spending.</p>' : ''}
    <div class="subtabs" role="tablist" aria-label="Month sections">${tabs.map(([k, lab]) => `<button type="button" role="tab" class="stab${k === MTAB ? ' on' : ''}" data-act="mtab" data-tab="${k}" aria-selected="${k === MTAB}">${lab}${k === 'due' && dueLeft > 0 ? ` <span class="small num">${money(dueLeft)}</span>` : ''}</button>`).join('')}</div>
    <div class="spanels">${tabs.map(([k]) => `<div class="spanel" data-panel="${k}" role="tabpanel"${k === MTAB ? '' : ' hidden'}>${panels[k]}</div>`).join('')}</div>`;
}
let MTAB = 'income';
function toggleDD(h) {
  const body = h.nextElementSibling, open = h.getAttribute('aria-expanded') !== 'true';
  h.setAttribute('aria-expanded', String(open));
  const mb = h.closest('.mbody'), month = mb ? mb.id.slice(3) : (location.hash.split('/')[1] || ''), k = month + h.dataset.key;
  if (open) OPENDD.add(k); else OPENDD.delete(k);
  slide(body, open);
}
function switchTab(box, tab) {
  if (MTAB === tab && box.querySelector(`.spanel[data-panel="${tab}"]:not([hidden])`)) return;
  MTAB = tab;
  box.querySelectorAll('.stab').forEach(x => { const on = x.dataset.tab === tab; x.classList.toggle('on', on); x.setAttribute('aria-selected', String(on)); });
  const wrap = box.querySelector('.spanels'); if (!wrap) return;
  const reduce = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
  const h0 = wrap.offsetHeight;
  wrap.querySelectorAll('.spanel').forEach(x => { x.hidden = x.dataset.panel !== tab; x.classList.remove('in'); });
  if (reduce) return;
  const incoming = wrap.querySelector(`.spanel[data-panel="${tab}"]`); incoming.classList.add('in');
  const h1 = wrap.offsetHeight;
  clearTimeout(wrap._t);
  wrap.style.overflow = 'hidden'; wrap.style.height = h0 + 'px'; void wrap.offsetHeight;
  wrap.style.transition = 'height .32s cubic-bezier(.2,.7,.2,1)'; wrap.style.height = h1 + 'px';
  wrap._t = setTimeout(() => { wrap.style.cssText = ''; incoming.classList.remove('in'); }, 340);
}
function slide(box, open, after) {
  const fin = () => { box.style.cssText = ''; if (!open) { box.hidden = true; if (!box.dataset.keep) box.innerHTML = ''; } if (after) after(); };
  if (window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches) return fin();
  clearTimeout(box._t);
  // height, padding, border and margin all move together, so nothing is left to snap away at the end
  const flat = {height: '0px', paddingTop: '0px', paddingBottom: '0px', marginBottom: '0px', borderTopWidth: '0px', borderBottomWidth: '0px', opacity: '0'};
  const ease = (ms, f) => `height ${ms}ms ${f}, padding ${ms}ms ${f}, margin ${ms}ms ${f}, border-width ${ms}ms ${f}, opacity ${Math.round(ms * .8)}ms ease`;
  box.style.overflow = 'hidden';
  if (open) {
    box.hidden = false; const h = box.offsetHeight;
    Object.assign(box.style, flat); void box.offsetHeight;
    box.style.transition = ease(380, 'cubic-bezier(.2,.7,.2,1)');
    Object.assign(box.style, {height: h + 'px', paddingTop: '', paddingBottom: '', marginBottom: '', borderTopWidth: '', borderBottomWidth: '', opacity: '1'});
    box._t = setTimeout(fin, 420);
  } else {
    const h = box.offsetHeight; box.style.height = h + 'px'; void box.offsetHeight;
    box.style.transition = ease(320, 'ease-in-out');
    Object.assign(box.style, flat);
    box._t = setTimeout(fin, 335);
  }
}
async function openMonth(m, d, instant) {
  const box = $('#mb-' + m), row = $('#mr-' + m); if (!box) return;
  const was = !box.hidden;
  document.querySelectorAll('.mbody').forEach(x => { if (x !== box && !x.hidden) { if (instant) { x.hidden = true; x.innerHTML = ''; } else slide(x, false); } });
  document.querySelectorAll('.mrow').forEach(x => { x.setAttribute('aria-expanded', 'false'); x.classList.remove('on'); });
  if (was) { history.replaceState(null, '', '#home/none'); if (instant) { box.hidden = true; box.innerHTML = ''; } else slide(box, false); return; }
  history.replaceState(null, '', '#home/' + m);
  row.setAttribute('aria-expanded', 'true'); row.classList.add('on');
  try { box.innerHTML = await monthBody(m, d || HOMEDATA); } catch (e) { box.innerHTML = `<div class="note bad">${esc(e.message)}</div>`; }
  if (instant) box.hidden = false; else slide(box, true);
}
let HOMEDATA = null, SHOWALL = false;
async function viewHome(arg) {
  const fundWasOpen = !!($('#fundfull') && !$('#fundfull').hidden);
  const [d, msAll] = await Promise.all([api('/api/dashboard'), api('/api/months')]);
  HOMEDATA = d;
  ST = await api('/api/settings');
  if (!L || !L.accounts || !L.accounts.length) await loadLookups();   // bank accounts for the Paid from lists
  const e = d.emergency;
  const all = msAll.slice().reverse();                          // newest first
  if (arg && arg !== 'none' && all.findIndex(x => x.month === arg) >= 12) SHOWALL = true;
  const ms = SHOWALL ? all : all.slice(0, 12);
  const cur = arg === 'none' ? null : (arg && ms.some(x => x.month === arg) ? arg : (ms.length ? ms[0].month : null));
  const list = ms.length ? `<div class="mlist">${ms.map(x => `<div class="mitem"><button type="button" class="mrow" id="mr-${x.month}" data-act="month-toggle" data-month="${x.month}" aria-expanded="false">${miniDonut(x.wheels, x.paid.complete)}<span class="mn">${esc(mlabel(x.month))}</span><span class="ms">${x.paid.complete ? '<span class="pill ok">✓ All paid</span>' : (x.paid.total ? `<span class="pill">${x.paid.done}/${x.paid.total} paid</span>` : '')}</span><span aria-hidden="true" class="car">▾</span></button><div class="mbody" id="mb-${x.month}" hidden></div></div>`).join('')}</div>${all.length > 12 ? `<button type="button" class="btn older" data-act="older">${SHOWALL ? 'Show only the latest 12 months' : `Show older months (${all.length - 12} more)`}</button>` : ''}`
    : `<h1>Home</h1><div class="card">Nothing here yet. Import a statement under Import statements, or load your spreadsheet history in Setup.</div>`;
  const um = e.months.filter(m => m.unused !== null).slice(-12);
  const unusedCard = um.length ? `<div class="card"><div class="row between"><h2>Unused each month</h2><span class="${e.unused_avg < 0 ? 'err' : 'ok-t'} num t">${money(e.unused_avg)} on average</span></div>
    <div class="tbl-wrap"><table class="tight"><thead><tr><th>Month</th><th class="r">Income</th><th class="r hide-sm">Spent</th><th class="r">Unused</th></tr></thead><tbody>${um.slice().reverse().map(m => `<tr><td>${esc(mlabel(m.month).replace(/^(\w{3})\w*/, '$1'))}</td><td class="r num">${m.income === null ? '' : money(m.income)}</td><td class="r num hide-sm">${m.income === null ? '' : money(m.income - m.unused)}</td><td class="r num ${m.unused < 0 ? 'err' : ''}">${money(m.unused)}</td></tr>`).join('')}</tbody></table></div></div>` : '';
  const secs = e.sections.length ? `<div class="card"><h2>Average spending by category</h2><div class="tbl-wrap"><table><tbody>${e.sections.map(s => `<tr><td>${esc(s.section)}<div class="small muted">${esc(s.bucket)}</div></td><td class="r num">${money(s.avg)}</td><td><div class="bar"><i style="width:${Math.round(s.avg / e.sections[0].avg * 100)}%"></i></div></td></tr>`).join('')}</tbody></table></div></div>` : '';
  let pre = '';
  if (cur) { try { pre = await monthBody(cur, d); } catch (e) { pre = `<div class="note bad">${esc(e.message)}</div>`; } }   // everything is fetched before anything is drawn, so there is no blank flash
  $('#main').innerHTML = searchBox() + fundBar(d) + list + secs;
  if (cur) {
    const box = $('#mb-' + cur), row = $('#mr-' + cur);
    box.innerHTML = pre; box.hidden = false; row.setAttribute('aria-expanded', 'true'); row.classList.add('on');
    history.replaceState(null, '', '#home/' + cur);
    if (!arg) window.scrollTo(0, 0);
  }
  if (fundWasOpen && $('#fundfull')) { $('#fundfull').hidden = false; const fb = $('.gfund'); fb.classList.add('on'); fb.setAttribute('aria-expanded', 'true'); }
}
document.addEventListener('input', e => {
  const t = e.target; if (!t.dataset.bal) return;
  const row = t.closest('.acct'); const v = t.value.trim();
  const out = +row.dataset.out + +row.dataset.float, c = v === '' ? NaN : toCents(v);
  row.querySelector('[data-mv]').textContent = isNaN(c) ? '–' : money(Math.max(0, out - c));
  let tot = 0; document.querySelectorAll('.acct').forEach(r => { const i = r.querySelector('[data-bal]').value.trim(), cc = i === '' ? NaN : toCents(i); if (!isNaN(cc)) tot += Math.max(0, +r.dataset.out + +r.dataset.float - cc); });
  $('#mvTotal').textContent = money(tot);
});

// ---------------------------------------------------------------- import statements
async function viewImport() {
  await loadLookups();
  const cardRows = L.cards.filter(k => k.kind === 'credit').map(k => `<div class="line"><input value="${esc(k.name)}" maxlength="40" aria-label="Card name" style="flex:1;min-width:0"><span class="row"><button class="btn sm" data-act="card-rename" data-id="${k.id}">Save name</button><button class="btn sm danger" data-act="card-del" data-id="${k.id}" data-name="${esc(k.name)}">Remove</button></span></div>`).join('');
  $('#main').innerHTML = `<h1>Import statements</h1><p class="muted">Drop your credit card statement PDFs. You'll review every line before anything is saved.</p>
   <div class="drop" id="drop"><p><strong>Drop PDF statements here</strong></p><p class="muted small">or</p>
   <label class="btn primary" style="display:inline-block;cursor:pointer;color:var(--brand-ink)">Choose files<input id="files" type="file" accept="application/pdf" multiple hidden></label>
   <p id="busy" class="muted small" role="status"></p></div><datalist id="cardlist">${L.cards.filter(k => k.kind === 'credit').map(k => `<option value="${esc(k.name)}">`).join('')}</datalist><div id="imp" style="margin-top:16px"></div>
   <div class="card"><h2>Your cards</h2><p class="muted small">These show under "Credit cards to pay". Removing a card only hides it from now on. Every past statement and charge stays.</p>
    <div class="divider">${cardRows || '<p class="muted small">No cards yet.</p>'}</div>
    <form class="row" data-act="card-add" style="margin-top:10px"><input name="name" placeholder="Card name, e.g. CIBC Costco" required aria-label="New card name" maxlength="40"><button class="btn sm primary">Add card</button></form>
    <p class="small muted" style="margin-top:8px">Scotia, Simplii, ATB Mastercard and CIBC Costco statements are read exactly. Any other bank goes through a general reader, which checks the lines against the statement's own balances and shows you every line to confirm before saving.</p></div>`;
  const drop = $('#drop');
  drop.addEventListener('dragover', e => { e.preventDefault(); drop.classList.add('over'); });
  drop.addEventListener('dragleave', () => drop.classList.remove('over'));
  drop.addEventListener('drop', e => { e.preventDefault(); drop.classList.remove('over'); upload(e.dataTransfer.files); });
  $('#files').addEventListener('change', e => upload(e.target.files));
  renderImp();
}
async function upload(files) {
  if (!files.length) return;
  const fd = new FormData();
  [...files].forEach(f => fd.append('files', f));
  $('#busy').textContent = 'Reading statements…';
  try {
    const r = await api('/api/import/parse', {method: 'POST', body: fd});
    L = {...L, sections: r.sections, items: r.items, cards: r.cards, accounts: r.accounts || (L && L.accounts) || []};
    IMP = r.results.map(x => { if (x.transactions) x.transactions.forEach(t => t._orig = t.item_id); return x; });
    $('#busy').textContent = '';
    renderImp();
  } catch (e) { $('#busy').textContent = ''; toast(e.message); }
}
function stmtView(s, i) {
  if (s.error) return `<div class="card"><h2>${esc(s.filename)}</h2><div class="note bad">${esc(s.error)}</div></div>`;
  if (s.saved) return `<div class="card"><h2>${esc(s.issuer)} ${esc(mlabel(s.month))}</h2><div class="note good">Saved. ${s.saved.replaced_spreadsheet_rows ? s.saved.replaced_spreadsheet_rows + ' hand-typed spreadsheet rows for this card and month were replaced. ' : ''}${s.saved.new_rules ? s.saved.new_rules + ' new vendor rule' + (s.saved.new_rules === 1 ? '' : 's') + ' remembered. ' : ''}<a href="#home/${esc(s.month)}">See ${esc(mlabel(s.month))}</a></div></div>`;
  const need = s.transactions.filter(t => SPEND.includes(t.kind) && !t.item_id).length;
  const bad = s.checks.filter(c => !c.ok).length;
  const rows = s.transactions.map((t, j) => {
    const spend = SPEND.includes(t.kind);
    return `<div class="tx ${spend && !t.item_id ? 'need' : spend ? '' : 'dim'}"><div class="d small num">${esc(t.txn_date.slice(5))}</div>
      <div class="desc">${esc(t.description)}${t.sub_card ? `<div class="small muted">card •••• ${esc(t.sub_card)}</div>` : ''}</div>
      <div class="amt num">${money(t.amount)}</div>
      <div class="cat">${spend ? `<button type="button" class="btn pick${t.item_id ? '' : ' empty'}" data-act="pick" data-i="${i}" data-j="${j}" aria-label="Category for ${esc(t.description)}"><span>${t.item_id ? esc(itemLabel(t.item_id)) : 'Choose or add a category…'}</span><span aria-hidden="true">▾</span></button>${t.guess ? '<span class="pill warn" title="No rule matched. This is a guess from the name.">guess</span>' : ''}
        <label class="oo"><input type="checkbox" data-act="oneoff" data-i="${i}" data-j="${j}" ${t.one_off ? 'checked' : ''}> one-off</label>` : `<span class="small">${t.kind === 'payment' ? 'Payment to the card (not spending)' : 'Cash back transfer (not spending)'}</span>`}</div></div>`;
  }).join('');
  return `<div class="card"><div class="row between"><h2>${esc(s.issuer)} •••• ${esc(s.account_last4 || '')}</h2><span class="pill ${bad ? 'bad' : 'ok'}">${bad ? bad + ' check' + (bad === 1 ? '' : 's') + ' failed' : 'Every dollar matches'}</span></div>
   ${s.generic ? `<div class="note">This bank's layout isn't one I know yet, so I read it with the general reader. Check every line against your PDF. The card name below decides which card these charges go on.
     <div class="row" style="margin-top:8px"><div class="field"><label for="iss${i}">Card name</label><input id="iss${i}" list="cardlist" value="${esc(s.issuer)}" data-act="issuer" data-i="${i}" maxlength="40"></div></div></div>` : ''}
   <p class="muted small">${esc(dlabel(s.period_start))} to ${esc(dlabel(s.period_end))} · new balance ${money(s.new_balance)} · due ${esc(dlabel(s.due_date) || 'unknown')} · ${esc(s.filename)}</p>
   ${s.duplicate_of ? `<div class="note">This statement is already saved. <label style="display:inline"><input type="checkbox" data-act="replace" data-i="${i}" ${s.replace ? 'checked' : ''}> Replace the saved copy</label></div>` : ''}
   <ul class="checks">${s.checks.map(c => `<li><span class="mark ${c.ok ? 'ok' : 'bad'}">${c.ok ? '✓' : '✗'}</span>${esc(c.name)}${c.ok ? '' : ` <span class="small">(statement ${money(c.expected)}, found ${money(c.actual)})</span>`}</li>`).join('')}</ul>
   <div class="row"><div class="field"><label for="m${i}">Budget month</label><input id="m${i}" type="month" value="${esc(s.month)}" data-act="month" data-i="${i}"></div>
   <p class="small muted" style="flex:1;min-width:200px;margin:18px 0 0">A statement counts in the month it closes, the same as your spreadsheet tabs.</p></div>
   <div class="txs">${rows}</div>
   ${bad ? `<div class="note bad">These totals don't match the statement. Check the lines against your PDF before saving. <label style="display:inline"><input type="checkbox" data-act="force" data-i="${i}" ${s.force ? 'checked' : ''}> Save anyway</label></div>` : ''}
   <div class="row between" style="margin-top:12px"><span class="${need ? 'err' : 'muted'}">${need ? need + ' still need a category' : 'All lines have a category'}</span>
   <button class="btn primary" data-act="save" data-i="${i}" ${need || (bad && !s.force) || (s.duplicate_of && !s.replace) ? 'disabled' : ''}>Save statement</button></div></div>`;
}
function renderImp() {
  const box = $('#imp'); if (!box) return;
  const open = IMP.some(s => s.transactions && !s.saved);
  box.innerHTML = (open ? `<label class="row" style="margin-bottom:10px"><input type="checkbox" data-act="remember" ${REMEMBER ? 'checked' : ''}> <span>Remember the vendors I categorize so next month fills in on its own</span></label>` : '') + IMP.map(stmtView).join('');
}

// ---------------------------------------------------------------- month detail
async function monthDetail(m, d) {
  d = d || await api('/api/months/' + encodeURIComponent(m));
  const pct = v => d.figures.income ? ` <span class="small muted">${(v / d.figures.income * 100).toFixed(1)}%</span>` : '';
  const dd = (key, head, amt, body, cls) => { const on = OPENDD.has(m + key); return `<div class="dd ${cls || ''}"><button type="button" class="ddh" data-act="dd" data-key="${key}" aria-expanded="${on}"><span class="ddn">${head}</span><span class="num">${amt}</span><span class="car" aria-hidden="true">▾</span></button><div class="ddb" data-keep="1"${on ? '' : ' hidden'}>${body}</div></div>`; };
  const BK = [['needs', 'Needs'], ['wants', 'Wants'], ['savings', 'Savings'], ['other', 'Other']];
  const groups = BK.map(([bk, lab]) => {
    const list = d.sections.filter(x => bk === 'other' ? !['needs', 'wants', 'savings'].includes(x.bucket) : x.bucket === bk);
    if (!list.length) return '';
    const sum = list.reduce((a, x) => a + x.total, 0), headline = bk !== 'other' && d.figures[bk] != null ? d.figures[bk] : sum;
    const inner = list.map(sec => dd('s' + sec.id, esc(sec.name), money(sec.total) + pct(sec.total), sec.items.map(it => `<div class="line"><div class="l"><button class="btn sm" data-act="drill" data-item="${it.id}" data-month="${esc(m)}" aria-expanded="false">${esc(it.name)} <span aria-hidden="true">▾</span></button>
      <span class="small muted"> ${Object.entries(it.cards).map(([k, v]) => esc(k) + ' ' + money(v)).join(' · ')}</span></div><div class="num t">${money(it.total)}</div></div><div id="tx-${it.id}" class="txbox" hidden></div>`).join(''), 'sub')).join('');
    return `<div id="grp-${bk}">` + dd('b' + bk, lab, money(headline) + pct(headline), inner, 'top') + '</div>';
  }).join('');
  const lone = d.uncategorized || [], loneD = d.uncategorized_debits || [];
  const needCat = lone.length || loneD.length ? `<div class="note" id="needcat"><strong>Needs a category</strong><p class="small" style="margin:2px 0 6px">These don't count in Needs, Wants or Savings until you choose one.</p>
    ${lone.map(t => `<div class="line"><div class="l"><div class="t">${esc(t.description)}</div>${catBtn('pick-tx', t.id, null, t.description)}</div><div class="right"><div class="num t">${money(t.amount)}</div>${t.source === 'statement' ? '' : `<button class="btn sm danger" data-act="tx-del" data-ask="1" data-id="${t.id}" data-rec="${t.freq !== 'once' ? 1 : 0}">Delete</button>`}</div></div>`).join('')}
    ${loneD.map(x => `<div class="line"><div class="l"><div class="t">${esc(x.name)}</div><div class="small muted">Monthly bank debit from Setup</div>${catBtn('debit-cat', x.id, null, x.name, m)}</div><div class="num t">${money(x.amount)}</div></div>`).join('')}</div>` : '';
  const unrec = d.unrecorded_debits || [];
  const recNote = unrec.length ? `<div class="note" id="unrec">${unrec.map(x => `${esc(x.name)} (${money(x.amount)})`).join(', ')} ${unrec.length === 1 ? 'is a bank debit that is' : 'are bank debits that are'} not in this month's spending yet. <button class="btn sm" data-act="postdebits" data-month="${esc(m)}">Add to spending</button></div>` : '';
  const secs = `${needCat}${recNote}<div class="card cats"><h2>Spending by category</h2><p class="small muted" style="margin:0 0 6px">Open Needs, Wants or Savings, then a section, then a category to see every charge in it.</p>${groups}
    <div class="line" style="border-top:2px solid var(--ink);margin-top:8px"><strong>All spending</strong><strong class="num">${money(d.sections.reduce((a, x) => a + x.total, 0))}</strong></div></div>`;
  const cards = Object.entries(d.cards).map(([k, v]) => `<div class="line"><span>${esc(k)}</span><strong class="num">${money(v)}</strong></div>`).join('');
  const sts = d.statements.map(s => `<div class="line"><div class="l"><div class="t">${esc(s.card)} •••• ${esc(s.account_last4 || '')}</div><div class="small muted">${esc(dlabel(s.period_start))} to ${esc(dlabel(s.period_end))} · balance ${money(s.new_balance)}</div></div>
    <div class="row">${s.pdf_file ? `<a class="btn sm" href="/api/statements/${s.id}/pdf" target="_blank" rel="noopener">View statement</a>` : ''}<button class="btn sm danger" data-act="delstmt" data-id="${s.id}">Delete</button></div></div>`).join('');
  return `${d.flags.map(f => `<div class="note">${esc(f)}.${f.startsWith('No bank debits') ? ` <button class="btn sm" data-act="postdebits" data-month="${esc(m)}">Record this month's bank debits</button>` : ''}</div>`).join('')}
   <div class="grid2" style="margin-bottom:16px"><!--INC--><div class="card"><h2>Income and unused</h2>
     <div class="row incrow">${[['Kirk', payLabel(1)], ['Steph', payLabel(2)], ['Dividends', 'Dividends'], ['Other', 'Other income']].map(([k, lab]) => `<div class="field"><label for="in-${k}">${lab}</label><span class="mi"><i>$</i><input id="in-${k}" data-inc="${k}" inputmode="decimal" value="${d.incomes[k] !== undefined ? dollars(d.incomes[k]) : ''}" size="9"></span></div>`).join('')}</div>
     <h3 style="margin:12px 0 4px">E-transfers</h3><p class="small muted" style="margin:0 0 6px">Money sent to you. Counts as income only.</p>
     <div class="row incrow">${etPeople().map(p => `<div class="field"><label for="in-ET-${esc(p)}">${esc(p)}</label><span class="mi"><i>$</i><input id="in-ET-${esc(p)}" data-inc="ET:${esc(p)}" inputmode="decimal" value="${d.incomes['ET:' + p] !== undefined ? dollars(d.incomes['ET:' + p]) : ''}" size="9"></span></div>`).join('')}
     </div>
     <h3 style="margin:12px 0 4px">Refunds and reimbursements</h3><p class="small muted" style="margin:0 0 6px">Money paid back to you, such as an insurance claim. Counts as income only.</p>
     <div class="row incrow"><div class="field"><label for="in-Refunds">Refunds and reimbursements</label><span class="mi"><i>$</i><input id="in-Refunds" data-inc="Refunds" inputmode="decimal" value="${d.incomes.Refunds !== undefined ? dollars(d.incomes.Refunds) : ''}" size="9"></span></div>
     <button class="btn sm primary" data-act="income-save" data-month="${esc(m)}" style="align-self:flex-end">Save income</button></div>
     ${(() => { const I = d.incomes, ent = Object.values(I).reduce((a, v) => a + v, 0), tot = d.figures.income, mb = tot === null ? null : tot - ent;
       const ln = (l, v) => `<div class="line"><span>${l}</span><strong class="num">${money(v)}</strong></div>`;
       return `<div style="margin:6px 0 2px">${[['Kirk', payLabel(1)], ['Steph', payLabel(2)], ['Dividends', 'Dividends'], ['Other', 'Other income']].filter(([k]) => I[k] !== undefined).map(([k, l]) => ln(l, I[k])).join('')}${etPeople().filter(p => I['ET:' + p] !== undefined).length ? ln('E-transfers', etPeople().reduce((a, p) => a + (I['ET:' + p] || 0), 0)) : ''}${I.Refunds !== undefined ? ln('Refunds and reimbursements', I.Refunds) : ''}${mb !== null && Math.abs(mb) > 0 && !d.figures.legacy ? ln('Money back', mb) : ''}</div>`; })()}
     <div class="line"><span><strong>Total income</strong></span><span><strong class="num">${d.figures.income === null ? 'Enter pay above' : money(d.figures.income)}</strong> ${d.figures.income ? '<span class="small muted num" style="min-width:3.2em;display:inline-block;text-align:right">100%</span>' : ''}</span></div>
     ${(() => { const F = d.figures, inc = F.income, pc = v => inc ? `<span class="small muted num" style="min-width:3.2em;display:inline-block;text-align:right">${(v / inc * 100).toFixed(1)}%</span>` : '';
       const row = (lab, v, cls) => `<div class="line"><span>${lab}</span><span><strong class="num ${cls || ''}">${v === null || v === undefined ? '' : money(v)}</strong> ${v === null || v === undefined ? '' : pc(v)}</span></div>`;
       return row('Needs', F.needs ?? d.buckets.needs) + row('Wants', F.wants ?? d.buckets.wants) + row('Savings', F.savings ?? d.buckets.savings) + row('<strong>Unused</strong>', F.unused, F.unused !== null && F.unused < 0 ? 'err' : ''); })()}
     ${d.figures.income ? '<p class="small muted">Percentages are of this month\'s income.</p>' : ''}
     ${d.figures.legacy ? '<p class="small muted">These totals come from your spreadsheet tab. Import this month\'s statements and the app works them out itself.</p>' : ''}</div>
   <!--BYC--><div class="card"><h2>Statements</h2>${sts || '<p class="muted small">No card statements for this month yet.</p>'}</div></div><!--REST-->
   <div class="card"><h2>Add an entry</h2><p class="muted small">For things that are not on a card statement, such as a bank-account charge or your monthly savings transfer. Pick a date and a weekly, biweekly or semi-monthly entry adds one line for each payment date, so a month with an extra Friday gets an extra line.${d.figures.legacy ? ' This month still uses your spreadsheet totals, so a new entry shows in the list but not in the totals until you import a statement for it.' : ''}</p>
    <div class="row entry"><div class="field" style="flex:1;min-width:180px"><label for="enCat">Category</label><button type="button" class="btn pick empty" id="enCat" data-act="entry-pick" data-item=""><span>Choose a category…</span><span aria-hidden="true">▾</span></button></div>
    <div class="field"><label for="enAmt">Amount</label><span class="mi"><i>$</i><input id="enAmt" inputmode="decimal" placeholder="0.00" size="8"></span></div>
    <div class="field"><label for="enCard">Paid from (optional)</label><select id="enCard"><option value="">Not specified / cash</option><optgroup label="Credit cards">${L.cards.filter(k => k.kind === 'credit').map(k => `<option value="c:${k.id}">${esc(k.name)}</option>`).join('')}</optgroup><optgroup label="Bank accounts">${(L.accounts || []).filter(a => a.active !== 0).map(a => `<option value="a:${esc(a.key)}">${esc(a.name)}</option>`).join('')}</optgroup></select></div>
    <div class="field"><label for="enFreq">Frequency</label><select id="enFreq">${FREQS.map(([k, n]) => `<option value="${k}">${n}</option>`).join('')}</select></div>
    <div class="field"><label for="enStart">Date (optional)</label><input id="enStart" type="date" aria-label="Date this is paid, or the first payment date"></div>
    <div class="field" style="flex:1;min-width:120px"><label for="enNote">Note (optional)</label><input id="enNote" placeholder="e.g. Savings transfer"></div>
    <button class="btn primary" data-act="entry-add" data-month="${esc(m)}" style="align-self:flex-end">Add</button></div></div>
   ${secs}`;
}

// ---------------------------------------------------------------- drag to put accounts in order
const acctKeys = () => [...document.querySelectorAll('#acctlist > [data-acct]')].map(x => x.dataset.acct);
async function saveAcctOrder() {
  const keys = acctKeys();
  if (keys.join() === L.accounts.map(a => a.key).join()) return;
  try {
    await api('/api/accounts/order', {method: 'PUT', json: {keys}});
    L.accounts.sort((a, b) => keys.indexOf(a.key) - keys.indexOf(b.key));
    // the lists already on the page follow too, without redrawing, so nothing half-typed is lost
    document.querySelectorAll('#main select[data-f=acct], #cardsfrom').forEach(sel => { const v = sel.value; [...sel.options].sort((a, b) => keys.indexOf(a.value) - keys.indexOf(b.value)).forEach(o => sel.append(o)); sel.value = v; });
    toast('Order saved.');
  } catch (err) { toast(err.message); viewSetup(); }
}
document.addEventListener('pointerdown', e => {
  const h = e.target.closest('#acctlist .drag'); if (!h || e.button) return;
  e.preventDefault(); h.focus({preventScroll: true});
  const row = h.closest('[data-acct]'), list = row.parentNode, was = acctKeys();
  let y = e.clientY, shift = 0, live = true;
  const grab = y - row.getBoundingClientRect().top;
  row.classList.add('dragging');
  const place = () => {      // the neighbours move around the held row, which itself never leaves the page, so a finger keeps its grip
    const box = list.getBoundingClientRect(), top = Math.max(box.top, Math.min(box.bottom - row.offsetHeight, y - grab)), end = top + row.offsetHeight;
    for (let n; (n = row.nextElementSibling) && end > n.getBoundingClientRect().top + n.offsetHeight / 2;) list.insertBefore(n, row);
    for (let p; (p = row.previousElementSibling) && top < p.getBoundingClientRect().top + p.offsetHeight / 2;) row.after(p);
    shift = top - (row.getBoundingClientRect().top - shift);
    row.style.transform = `translateY(${shift}px)`;
  };
  const tick = () => {       // near the top or bottom of the screen, scroll along
    if (!live) return;
    const v = y < 80 ? -8 : y > window.innerHeight - 130 ? 8 : 0, r = list.getBoundingClientRect();
    if ((v < 0 && r.top < 80) || (v > 0 && r.bottom > window.innerHeight - 130)) { window.scrollBy(0, v); place(); }
    requestAnimationFrame(tick);
  };
  const move = ev => { if (ev.pointerId === e.pointerId) { y = ev.clientY; place(); } };
  const stop = ev => {
    if (ev.pointerId !== e.pointerId) return;
    live = false; row.classList.remove('dragging'); row.style.transform = '';
    document.removeEventListener('pointermove', move); document.removeEventListener('pointerup', stop); document.removeEventListener('pointercancel', stop);
    if (ev.type === 'pointercancel') was.forEach(k => list.append(list.querySelector(`[data-acct="${k}"]`)));
    else saveAcctOrder();
  };
  document.addEventListener('pointermove', move); document.addEventListener('pointerup', stop); document.addEventListener('pointercancel', stop);
  requestAnimationFrame(tick);
});
document.addEventListener('keydown', e => {
  const h = e.target.closest && e.target.closest('#acctlist .drag'); if (!h || !['ArrowUp', 'ArrowDown'].includes(e.key)) return;
  e.preventDefault();
  const row = h.closest('[data-acct]'), o = e.key === 'ArrowUp' ? row.previousElementSibling : row.nextElementSibling; if (!o) return;
  if (e.key === 'ArrowUp') row.after(o); else row.before(o);
  saveAcctOrder();
});

// ---------------------------------------------------------------- setup
function viewAccount() {
  $('#main').innerHTML = `<h1>Account settings</h1><p class="muted">Signed in as ${esc(ME.user)}.</p>
  <div class="card"><h2>Change your password</h2><form class="stack" data-act="pw-change" style="max-width:340px">
   <div class="field"><label for="pwc">Current password</label><input id="pwc" name="current" type="password" autocomplete="current-password" required></div>
   <div class="field"><label for="pwn">New password (8 or more characters)</label><input id="pwn" name="password" type="password" minlength="8" autocomplete="new-password" required></div>
   <div class="row"><button class="btn primary">Change password</button></div></form></div>`;
}
let SETUPTAB = 'display';
function setupTab(tab) {
  SETUPTAB = tab;
  const keep = MTAB; MTAB = null;
  switchTab($('#main'), tab);
  MTAB = keep;
  document.querySelectorAll('#navsub .nsub').forEach(x => x.classList.toggle('on', x.dataset.tab === tab));
  window.scrollTo({top: 0});
}
async function viewSetup() {
  const [st, debits, rules] = await Promise.all([api('/api/settings'), api('/api/bank-debits'), api('/api/rules')]);
  ST = st;
  await loadLookups();
  const fld = (lab, inner, cls) => `<div class="field ${cls || ''}"><label>${lab}</label>${inner}</div>`;
  const debRows = debits.map(d => `<div class="drow" data-debit="${d.id}">
    ${fld('Name', `<input value="${esc(d.name)}" data-f="name" aria-label="Name">`, 'f-name')}
    ${fld('Amount', `<span class="mi"><i>$</i><input value="${dollars(d.amount)}" data-f="amount" inputmode="decimal" size="8" aria-label="Amount"></span>`)}
    ${fld('Day', `<input value="${d.day_of_month ?? ''}" data-f="day" inputmode="numeric" size="3" aria-label="Day of month" style="width:4.5em">`)}
    ${fld('Paid from', acctSelect(debitKey(d), 'aria-label="Paid from"'))}
    ${fld('Category', `<select data-f="item" aria-label="Category">${itemOptions(d.item_id, true)}</select>`)}
    <label class="on-t"><input type="checkbox" data-f="active" ${d.active ? 'checked' : ''} aria-label="Active"> On</label>
    <div class="row" style="align-self:flex-end"><button class="btn sm" data-act="debit-save">Save</button><button class="btn sm danger" data-act="debit-del">Remove</button></div></div>`).join('');
  const debNew = `<div class="drow new" id="debit-new">
    ${fld('Name', '<input data-f="name" placeholder="Name" aria-label="New name">', 'f-name')}
    ${fld('Amount', '<span class="mi"><i>$</i><input data-f="amount" inputmode="decimal" placeholder="0.00" size="8" aria-label="New amount"></span>')}
    ${fld('Day', '<input data-f="day" inputmode="numeric" aria-label="New day" style="width:4.5em">')}
    ${fld('Paid from', acctSelect(ST.cards_account, 'aria-label="New paid from"'))}
    ${fld('Category', `<select data-f="item" aria-label="New category">${itemOptions(null, true)}</select>`)}
    <div class="row" style="align-self:flex-end"><button class="btn sm primary" data-act="debit-add">Add</button></div></div>`;

  const bucketOpts = cur => ['needs', 'wants', 'savings'].concat(['needs', 'wants', 'savings'].includes(cur) ? [] : [cur]).map(b => `<option value="${b}" ${b === cur ? 'selected' : ''}>${b[0].toUpperCase() + b.slice(1)}</option>`).join('');
  const catRows = L.sections.map(s => `<details class="card" style="margin:8px 0" data-section="${s.id}"><summary>${esc(s.name)} <span class="pill">${esc(s.bucket)}</span></summary>
     <div class="rowline"><div class="field"><label>Section name</label><input data-f="sname" value="${esc(s.name)}" maxlength="40"></div>
       <div class="field sm"><label>Type</label><select data-f="sbucket">${bucketOpts(s.bucket)}</select></div>
       <div class="row"><button class="btn sm" data-act="section-save" data-id="${s.id}">Save</button><button class="btn sm danger" data-act="section-del" data-id="${s.id}" data-name="${esc(s.name)}">Remove section</button></div></div>
     ${L.items.filter(i => i.section_id === s.id).map(i => `<div class="rowline" data-item="${i.id}"><div class="field"><label>Category</label><input data-f="iname" value="${esc(i.name)}" maxlength="60"></div><div class="row"><button class="btn sm" data-act="item-save" data-id="${i.id}" data-section="${s.id}" data-off="${esc(i.offsets)}" data-inc="${i.income}">Save</button><button class="btn sm danger" data-act="item-del" data-id="${i.id}" data-name="${esc(i.name)}">Remove</button></div></div>`).join('') || '<p class="small muted">No categories yet.</p>'}
     <form class="row" data-act="item-add" data-section="${s.id}" style="margin-top:10px"><input name="name" placeholder="New category name" required aria-label="New category in ${esc(s.name)}"><button class="btn sm primary">Add category</button></form></details>`).join('');
  const ruleRows = rules.map(r => `<div class="rowline" data-rule="${r.id}"><div class="field"><label>Vendor text</label><input data-f="pat" value="${esc(r.pattern)}"></div><div class="field"><label>Category</label><select data-f="ritem">${itemOptions(r.item_id, true)}</select></div><div class="row"><button class="btn sm" data-act="rule-save" data-amt="${r.amount ?? ''}">Save</button><button class="btn sm danger" data-act="rule-del">Remove</button></div></div>`).join('');

  const people = etPeople();
  let userCard = '';
  if (ME && ME.admin) {
    const us = await api('/api/users');
    const shareOpts = (cur, self) => us.filter(u => !u.share_of && u.username !== self).map(u => `<option value="${esc(u.username)}" ${u.username === cur ? 'selected' : ''}>${esc(u.display)}</option>`).join('');
    const finSel = (cur, name) => `<select ${name ? `name="${name}"` : 'data-f="fin"'} data-act="fin-toggle" aria-label="Financials"><option value="separate" ${cur ? '' : 'selected'}>Separate financials</option><option value="joint" ${cur ? 'selected' : ''}>Joint financials</option></select>`;
    const canOpts = c => `<option value="change" ${c ? 'selected' : ''}>Can change things</option><option value="view" ${c ? '' : 'selected'}>Can only look</option>`;
    userCard = `<div class="card"><h2>People who can sign in</h2><p class="muted small">Each person has their own separate sheet, unless you link them to share someone else's. A linked person sees and works in the other person's books, and the other person never sees theirs. A new person gets a temporary password from you and chooses their own the first time they sign in. Don't send passwords by text or email; tell them in person.</p>
    <div class="divider">${us.map(u => `<div class="rowline" data-user="${esc(u.username)}"><div class="field" style="flex:1 1 150px"><div class="t">${esc(u.display)}${u.is_admin ? ' <span class="pill">administrator</span>' : ''}</div><div class="small muted">${u.has_password ? 'Has chosen a password' : 'Has not signed in yet'}</div></div>
      ${u.is_admin ? '' : `<div class="field"><label>Financials</label>${finSel(u.share_of)}</div><div class="field jw" ${u.share_of ? '' : 'hidden'}><label>Joined with</label><select data-f="share">${shareOpts(u.share_of, u.username)}</select></div><div class="field sm jw" ${u.share_of ? '' : 'hidden'}><label>Access</label><select data-f="can">${canOpts(u.can_edit)}</select></div><button class="btn sm" data-act="user-share" data-name="${esc(u.username)}">Save</button>`}
      <div class="row"><button class="btn sm" data-act="user-reset" data-name="${esc(u.username)}">Reset password</button>${u.username === ME.username ? '' : `<button class="btn sm danger" data-act="user-del" data-name="${esc(u.username)}">Remove</button>`}</div></div>`).join('')}</div>
    <form class="rowline new" data-act="user-add"><div class="field"><label>Name</label><input name="username" placeholder="Name" required maxlength="30" aria-label="New person's name"></div>
      <div class="field"><label>Temporary password</label><input name="password" type="password" placeholder="8 or more characters" minlength="8" required autocomplete="new-password" aria-label="Temporary password"></div>
      <div class="field"><label>Financials</label>${finSel('', 'fin')}</div>
      <div class="field jw" hidden><label>Joined with</label><select name="share_with" aria-label="Joined with">${shareOpts('', '')}</select></div>
      <div class="field sm jw" hidden><label>Access</label><select name="can_edit" aria-label="Access">${canOpts(true)}</select></div>
      <button class="btn sm primary">Add person</button></form></div>`;
  }
  const acctRows = L.accounts.map(a => `<div class="rowline" data-acct="${a.key}"><button type="button" class="drag" aria-label="Move ${esc(a.name)}. Drag, or use the up and down arrow keys." title="Drag to move"><svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 5.5h14M3 10h14M3 14.5h14" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg></button><div class="field"><label>Account name</label><input data-f="aname" value="${esc(a.name)}" maxlength="30"></div>
     <div class="field sm"><label>Float</label><span class="mi"><i>$</i><input data-f="afloat" value="${dollars(a.float || 0)}" inputmode="decimal" size="8" aria-label="Float for ${esc(a.name)}"></span></div>
     <div class="row"><button class="btn sm" data-act="acct-save" data-key="${a.key}">Save</button><button class="btn sm danger" data-act="acct-del" data-key="${a.key}" data-name="${esc(a.name)}">Remove</button></div></div>`).join('');
  const T = (k, n) => `<button type="button" class="stab ${SETUPTAB === k ? 'on' : ''}" role="tab" aria-selected="${SETUPTAB === k}" data-act="stab" data-tab="${k}">${n}</button>`;
  const P = (k, inner) => `<div class="spanel" data-panel="${k}" ${SETUPTAB === k ? '' : 'hidden'}>${inner}</div>`;

  const display = `<div class="card"><h2>Menu</h2><div class="field" style="max-width:260px"><label for="nav">Where the menu sits</label><select id="nav" data-act="nav"><option value="left" ${ST.nav !== 'top' ? 'selected' : ''}>Down the left side</option><option value="top" ${ST.nav === 'top' ? 'selected' : ''}>Across the top</option></select></div></div>
  <div class="card"><h2>Appearance</h2><p class="muted small">Cream for light, charcoal for dark. Saved on your server, so it follows you to your other devices.</p>
   <div class="field"><label>Theme color</label><div class="swatches" role="radiogroup" aria-label="Theme color">${Object.entries(PALETTES).map(([k, p]) => `<button type="button" class="swatch ${THEME.theme === k ? 'on' : ''}" role="radio" aria-checked="${THEME.theme === k}" data-act="theme" data-v="${k}" title="${p.name}"><i style="background:${p.dot}"></i><span>${p.name}</span></button>`).join('')}</div></div>
   <div class="field" style="max-width:240px;margin-top:12px"><label for="mode">Light or dark</label><select id="mode" data-act="mode"><option value="auto" ${THEME.mode === 'auto' ? 'selected' : ''}>Match my device</option><option value="light" ${THEME.mode === 'light' ? 'selected' : ''}>Light</option><option value="dark" ${THEME.mode === 'dark' ? 'selected' : ''}>Dark</option></select></div></div>
  ${userCard}
  <div class="card"><h2>Names on the Income tab</h2><p class="muted small">The two pay boxes on each month's Income tab.</p>
   <div class="row" style="align-items:flex-end"><div class="field"><label for="pl1">First pay box</label><input id="pl1" data-s="pay_label_1" value="${esc(ST.pay_label_1 || '')}" maxlength="30"></div>
   <div class="field"><label for="pl2">Second pay box</label><input id="pl2" data-s="pay_label_2" value="${esc(ST.pay_label_2 || '')}" maxlength="30"></div>
   <button class="btn primary" data-act="settings-save">Save</button></div></div>`;

  const accounts = `  <div class="card"><h2>Emergency fund</h2><div class="row">
   <div class="field"><label for="s1">Average over the last (months)</label><input id="s1" data-s="avg_months" value="${esc(st.avg_months)}" inputmode="numeric" size="3"></div>
   <div class="field"><label for="s2">Keep aside (months of spending)</label><input id="s2" data-s="fund_multiple" value="${esc(st.fund_multiple)}" inputmode="numeric" size="3"></div>
   <div class="field"><label for="s3">Count</label><select id="s3" data-s="avg_basis"><option value="needs" ${st.avg_basis === 'needs' ? 'selected' : ''}>Needs only</option><option value="needs_wants" ${st.avg_basis === 'needs_wants' ? 'selected' : ''}>Needs and wants</option></select></div>
   <div class="field"><label for="s6">Close the gap over (months)</label><input id="s6" data-s="fund_months" value="${esc(st.fund_months)}" inputmode="numeric" size="3"></div>
   <div class="field"><label for="s4">Insurance increase (%)</label><input id="s4" data-s="insurance_bump" value="${esc(st.insurance_bump)}" inputmode="numeric" size="3"></div>
   <div class="field"><label for="s5">One-off expenses</label><select id="s5" data-s="exclude_one_offs"><option value="0" ${st.exclude_one_offs !== '1' ? 'selected' : ''}>Count them (higher target)</option><option value="1" ${st.exclude_one_offs === '1' ? 'selected' : ''}>Leave out ones I flag</option></select></div>
   <button class="btn primary" data-act="settings-save" style="align-self:flex-end">Save</button></div>
   <p class="small muted">Target = (average monthly needs + the insurance increase on House and Car Insurance) × months to keep aside.</p></div>
  <div class="card"><h2>Bank accounts and cash floats</h2><p class="muted small">The float is the least each account keeps. Home works out how much to move in so nothing drops below it once the cards and bank debits are paid. Removing an account only hides it from now on; its past balances stay. Drag the three lines beside an account to put them in the order you want; every list of accounts follows it.</p>
   <div id="acctlist">${acctRows}</div>
   <form class="rowline new" data-act="acct-add"><div class="field"><label>New account</label><input name="name" placeholder="e.g. Savings" required maxlength="30"></div><div class="field sm"><label>Float</label><span class="mi"><i>$</i><input name="float" inputmode="decimal" placeholder="0.00" size="8"></span></div><button class="btn sm primary">Add account</button></form>
   <div class="field" style="margin-top:14px;max-width:300px"><label for="cardsfrom">Credit cards are paid from</label><select id="cardsfrom" data-act="cards-from">${L.accounts.map(a => `<option value="${a.key}" ${a.key === ST.cards_account ? 'selected' : ''}>${esc(a.name)}</option>`).join('')}</select></div></div>
  <div class="card"><h2>E-transfer people</h2><p class="muted small">People who send you e-transfers. Each gets a box on the Income tab. Removing someone only hides their box; amounts already entered stay.</p>
   ${people.map(p => `<div class="rowline" data-person="${esc(p)}"><div class="field"><label>Name</label><input data-f="pname" value="${esc(p)}" maxlength="40"></div><div class="row"><button class="btn sm" data-act="etp-save" data-name="${esc(p)}">Save</button><button class="btn sm danger" data-act="etp-del" data-name="${esc(p)}">Remove</button></div></div>`).join('') || '<p class="small muted">No one yet.</p>'}
   <form class="rowline new" data-act="etp-add"><div class="field"><label>New person</label><input name="name" required maxlength="40" placeholder="Name"></div><button class="btn sm primary">Add person</button></form></div>
  <div class="card"><h2>Bank debits (pre-authorized payments)</h2><p class="muted small">What leaves your bank account each month. The day is optional.</p>
   <div class="drows">${debRows}${debNew}</div></div>`;

  const cats = `<div class="card"><h2>Categories</h2><p class="muted small">Open a section to rename it, change what it counts as, or edit its categories. A section or category can only be removed once nothing is filed under it.</p>${catRows}
   <form class="row" data-act="section-add" style="margin-top:10px"><input name="name" placeholder="New section" required aria-label="New section"><select name="bucket" aria-label="Section type"><option value="needs">Needs</option><option value="wants">Wants</option><option value="savings">Savings</option></select><button class="btn sm primary">Add section</button></form></div>
  <div class="card"><h2>Money back and adjustments</h2><p class="muted small">How each row counts in "unused". Income adds it to your pay (or takes it off). Reduces takes it off needs or wants. This is set up to match your spreadsheet.</p>
   <div class="tbl-wrap"><table><thead><tr><th>Row</th><th>In income</th><th>Reduces</th><th></th></tr></thead><tbody>${L.items.filter(i => i.section === 'Money Back').map(i => `<tr data-mbitem="${i.id}" data-section="${i.section_id}" data-name="${esc(i.name)}"><td>${esc(i.name)}</td>
    <td><select data-f="income" aria-label="Income for ${esc(i.name)}"><option value="1" ${i.income === 1 ? 'selected' : ''}>Adds</option><option value="-1" ${i.income === -1 ? 'selected' : ''}>Takes off</option><option value="0" ${i.income === 0 ? 'selected' : ''}>No</option></select></td>
    <td><select data-f="offsets" aria-label="Reduces for ${esc(i.name)}"><option value="none" ${i.offsets === 'none' ? 'selected' : ''}>Nothing</option><option value="needs" ${i.offsets === 'needs' ? 'selected' : ''}>Needs</option><option value="wants" ${i.offsets === 'wants' ? 'selected' : ''}>Wants</option></select></td>
    <td><button class="btn sm" data-act="mb-save">Save</button></td></tr>`).join('')}</tbody></table></div></div>
  <div class="card"><h2>Vendor rules</h2><p class="muted small">When a statement line contains the text on the left, it goes to that category.</p>
   <form class="row" data-act="rule-add"><input name="pattern" placeholder="Vendor text, e.g. SAVE ON FOODS" required aria-label="Vendor text"><select name="item" required aria-label="Category">${itemOptions(null, true)}</select><button class="btn sm primary">Add rule</button></form>
   <div class="row" style="margin:8px 0"><button class="btn sm" data-act="reapply">Re-check Uncategorized lines</button><span class="small muted">Runs the rules again over anything filed as Uncategorized.</span></div>
   <details><summary>${rules.length} rules (change or remove any)</summary>${ruleRows}</details></div>`;

  const data = `<div class="card"><h2>Load history from your spreadsheet</h2><p class="muted small">Pick your monthly workbook (the one with a tab per month). Tabs like "November 2026" are read, and nothing is saved until you confirm.</p>
   <div class="row"><input type="file" id="wb" accept=".xlsx"><button class="btn" data-act="wb-preview">Preview</button></div><div id="wbout"></div></div>
   <div class="card"><h2>Import bills</h2><p class="muted small">For bills that come by email and are not on a card statement, such as gas, power or the phone. Pick a CSV with the columns date, biller and amount, and if you like category (for example Utilities/Gas) and account. A bill named like one of your bank debits sets that month's amount for it; anything else is added as a one-time entry. Nothing is saved until you confirm.</p>
   <div class="row"><input type="file" id="bills" accept=".csv,text/csv"><button class="btn" data-act="bills-preview">Preview</button></div><div id="billsout"></div></div>
  <div class="card"><h2>Your data</h2>
   <p class="small muted">The backup holds everything you have entered: statements, categories, rules, incomes, balances and settings. Keep it somewhere private, and download a fresh one every month or two. Moving to a new Docker container? Start it, sign in, and restore the file here.</p>
   <div class="row"><a class="btn primary" href="/api/backup" download>Download a backup</a><a class="btn" href="/api/export.csv" download>Download transactions (CSV)</a><button class="btn" data-act="logout">Sign out</button></div>
   <div class="stack" style="margin-top:14px"><label for="rsfile">Restore from a backup file (replaces what is here now)</label>
   <div class="row"><input id="rsfile" type="file" accept=".db"><button class="btn danger" data-act="restore">Restore</button></div></div></div>`;

  const SUBS = [['display', 'Display and people'], ['accounts', 'Accounts and floats'], ['cats', 'Categories and rules'], ['data', 'Your data']];
  $('#navsub').innerHTML = SUBS.map(([k, n]) => `<button type="button" class="nsub ${SETUPTAB === k ? 'on' : ''}" data-act="stab" data-tab="${k}">${n}</button>`).join('');
  $('#main').innerHTML = `<h1>Setup</h1>
  <div class="subtabs setup-tabs" role="tablist">${T('display', 'Display and people')}${T('accounts', 'Accounts and floats')}${T('cats', 'Categories and rules')}${T('data', 'Your data')}</div>
  <div class="spanels">${P('display', display)}${P('accounts', accounts)}${P('cats', cats)}${P('data', data)}</div>`;
}

// ---------------------------------------------------------------- events
document.addEventListener('change', async e => {
  const t = e.target, a = t.dataset.act;
  if (!a) return;
  if (a === 'assign') { const tx = IMP[+t.dataset.i].transactions[+t.dataset.j]; tx.item_id = t.value ? +t.value : null; renderImp(); }
  else if (a === 'oneoff') IMP[+t.dataset.i].transactions[+t.dataset.j].one_off = t.checked ? 1 : 0;
  else if (a === 'month') IMP[+t.dataset.i].month = t.value;
  else if (a === 'issuer') { const st = IMP[+t.dataset.i]; st.issuer = t.value.trim() || st.issuer; }
  else if (a === 'replace') { IMP[+t.dataset.i].replace = t.checked; renderImp(); }
  else if (a === 'force') { IMP[+t.dataset.i].force = t.checked; renderImp(); }
  else if (a === 'remember') REMEMBER = t.checked;
  else if (a === 'debit-amt') { try { const v = t.value.trim(); const c = v === '' ? null : toCents(v); if (c !== null && (isNaN(c) || c <= 0)) throw new Error('Enter an amount.'); await api(`/api/months/${t.dataset.month}/debits/${t.dataset.id}/amount`, {method: 'PUT', json: {amount: c}}); toast('Saved.'); refresh(); } catch (err) { toast(err.message); } }
  else if (a === 'debit-day') { try { const v = t.value.trim(); await api(`/api/bank-debits/${t.dataset.id}/day`, {method: 'PATCH', json: {day: v === '' ? null : +v.slice(8, 10)}}); toast('Saved.'); refresh(); } catch (err) { toast(err.message); } }
  else if (a === 'entry-acct') { try { await api(`/api/transactions/${t.dataset.id}`, {method: 'PATCH', json: {paid_from: t.value}}); toast('Saved.'); refresh(); } catch (err) { toast(err.message); } }
  else if (a === 'entry-amt') { try { const c = toCents(t.value); if (isNaN(c) || c === 0) throw new Error('Enter an amount.'); await api(`/api/transactions/${t.dataset.id}`, {method: 'PATCH', json: {amount: c}}); toast('Saved.'); refresh(); } catch (err) { toast(err.message); } }
  else if (a === 'debit-acct') { try { await api(`/api/bank-debits/${t.dataset.id}/account`, {method: 'PATCH', json: {account: t.value}}); toast('Saved.'); refresh(); } catch (err) { toast(err.message); } }
  else if (a === 'fin-toggle') { const row = t.closest('.rowline'); row.querySelectorAll('.jw').forEach(x => x.hidden = t.value !== 'joint'); }
  else if (a === 'cards-from') { try { await api('/api/settings', {method: 'PUT', json: {cards_account: t.value}}); ST.cards_account = t.value; toast('Saved.'); } catch (err) { toast(err.message); } }
  else if (a === 'nav') { applyNav(t.value); ST.nav = t.value; try { await api('/api/settings', {method: 'PUT', json: {nav: t.value}}); toast('Saved.'); } catch (err) { toast(err.message); } }
  else if (a === 'mode') { applyTheme(THEME.theme, t.value); try { await api('/api/settings', {method: 'PUT', json: {mode: t.value}}); toast('Saved.'); } catch (err) { toast(err.message); } }
  else if (a === 'retag' || a === 'tx-oneoff') {
    try {
      await api('/api/transactions/' + t.dataset.id, {method: 'PATCH', json: a === 'retag' ? {item_id: +t.value, remember: REMEMBER} : {one_off: t.checked}});
      toast(a === 'retag' ? 'Moved.' : (t.checked ? 'Marked as one-off.' : 'Counted again.'));
      if (a === 'retag') refresh();
    } catch (err) { toast(err.message); }
  }
});
document.addEventListener('submit', async e => {
  const f = e.target, a = f.dataset.act; if (!a) return;
  e.preventDefault();
  const v = Object.fromEntries(new FormData(f));
  try {
    if (a === 'item-add') await api('/api/items', {json: {section_id: +f.dataset.section, name: v.name}});
    else if (a === 'section-add') await api('/api/sections', {json: {name: v.name, bucket: v.bucket}});
    else if (a === 'rule-add') await api('/api/rules', {json: {pattern: v.pattern, item_id: +v.item}});
    else if (a === 'user-add') { await api('/api/users', {json: {username: v.username, password: v.password, share_with: v.fin === 'joint' ? (v.share_with || null) : null, can_edit: v.can_edit !== 'view'}}); toast('Person added.'); }
    else if (a === 'acct-add') { const fl = toCents(v.float || '0'); if (isNaN(fl) || fl < 0) throw new Error('Enter the float as a dollar amount.'); await api('/api/accounts', {json: {name: v.name, float: fl}}); }
    else if (a === 'etp-add') await api('/api/etransfer-people', {json: {name: v.name}});
    else if (a === 'pw-change') { await api('/api/password', {json: {current: v.current, password: v.password}}); toast('Password changed.'); f.reset(); }
    else if (a === 'card-add') { await api('/api/cards', {json: {name: v.name}}); toast('Card added.'); return viewImport(); }
    toast('Added.'); await loadLookups(); viewSetup();
  } catch (err) { toast(err.message); }
});
document.addEventListener('click', async e => {
  const b = e.target.closest('[data-act]'); if (!b || ['SELECT', 'INPUT', 'FORM'].includes(b.tagName)) return;
  const a = b.dataset.act;
  try {
    if (a === 'mtab') switchTab(b.closest('.mbody') || $('#main'), b.dataset.tab);
    else if (a === 'dd') toggleDD(b);
    else if (a === 'wheel') { const box = b.closest('.mbody') || $('#main'); switchTab(box, 'spend'); const g = box.querySelector('#grp-' + b.dataset.b); if (g) { const h = g.querySelector('.ddh'); if (h.getAttribute('aria-expanded') !== 'true') toggleDD(h); setTimeout(() => g.scrollIntoView({behavior: 'smooth', block: 'start'}), 120); } }
    else if (a === 'older') { SHOWALL = !SHOWALL; refresh(); }
    else if (a === 'stab') setupTab(b.dataset.tab);
    else if (a === 'month-toggle') await openMonth(b.dataset.month);
    else if (a === 'fund-toggle') { const p = $('#fundfull'), open = p.hidden; b.setAttribute('aria-expanded', String(open)); b.classList.toggle('on', open); if (open) slide(p, true); else slide(p, false, () => { p.innerHTML = fundFull(HOMEDATA); }); }
    else if (a === 'paid') { await api('/api/statements/' + b.dataset.id, {method: 'PATCH', json: {paid: b.dataset.paid === '1'}}); refresh(); }
    else if (a === 'epaid') { await api(`/api/transactions/${b.dataset.id}`, {method: 'PATCH', json: {paid: b.dataset.paid === '1'}}); refresh(); }
    else if (a === 'dpaid') { await api(`/api/months/${b.dataset.month}/debits/${b.dataset.id}`, {method: 'PUT', json: {paid: b.dataset.paid === '1'}}); refresh(); }
    else if (a === 'mbal-save') { const body = {}; for (const el of document.querySelectorAll('[data-bal]')) { const v = el.value.trim(); if (v === '') { body[el.dataset.bal] = ''; continue; } const c = toCents(v); if (isNaN(c) || c < 0) throw new Error('Enter each balance as a number.'); body[el.dataset.bal] = c; } await api(`/api/months/${b.dataset.month}/balances`, {method: 'PUT', json: body}); toast('Balances saved.'); refresh(); }
    else if (a === 'pick') { const tx = IMP[+b.dataset.i].transactions[+b.dataset.j]; const id = await pickCategory(tx.item_id, tx.description, vendorName(tx.description)); if (id) { tx.item_id = id; renderImp(); } }
    else if (a === 'pick-tx') { const id = await pickCategory(+b.dataset.cur, b.dataset.desc, vendorName(b.dataset.desc)); if (id && id !== +b.dataset.cur) { await api('/api/transactions/' + b.dataset.id, {method: 'PATCH', json: {item_id: id, remember: REMEMBER && !b.dataset.norule}}); toast('Moved.'); refresh(); } }
    else if (a === 'debit-cat') { const id = await pickCategory(+b.dataset.cur || null, b.dataset.desc, ''); if (id && id !== +b.dataset.cur) { await api(`/api/bank-debits/${b.dataset.id}/item`, {method: 'PATCH', json: {item_id: id, month: b.dataset.month}}); toast('Saved.'); refresh(); } }
    else if (a === 'theme') { applyTheme(b.dataset.v, THEME.mode); await api('/api/settings', {method: 'PUT', json: {theme: b.dataset.v}}); document.querySelectorAll('.swatch').forEach(x => { const on = x.dataset.v === b.dataset.v; x.classList.toggle('on', on); x.setAttribute('aria-checked', String(on)); }); }
    else if (a === 'restore') { const f = $('#rsfile').files[0]; if (!f) throw new Error('Choose a backup file first.'); if (!confirm('Replace everything in this app with the backup? A copy of the current data is kept on the server as before-restore.db.')) return; const fd = new FormData(); fd.append('file', f); await api('/api/restore', {method: 'POST', body: fd}); toast('Restored.'); await loadLookups(); location.hash = '#home'; route(); }
    else if (a === 'reapply') { const r = await api('/api/rules/reapply', {method: 'POST'}); toast(r.moved ? r.moved + ' moved out of Uncategorized.' : 'Nothing new to sort.'); }
    else if (a === 'entry-pick') { const id = await pickCategory(+b.dataset.item || null, 'Where should this entry go?', ''); if (id) { b.dataset.item = id; b.classList.remove('empty'); b.firstElementChild.textContent = itemLabel(id); } }
    else if (a === 'entry-add') { const it = +$('#enCat').dataset.item; const amt = toCents($('#enAmt').value); if (!it) throw new Error('Choose a category first.'); if (isNaN(amt) || amt === 0) throw new Error('Enter an amount.'); await api('/api/transactions', {json: {month: b.dataset.month, item_id: it, amount: amt, description: enDesc(), card_id: enCardId(), paid_from: enAcct(), freq: $('#enFreq').value, start: $('#enStart').value || null}}); toast('Added under ' + itemWhere(it) + '.'); refresh(); }
    else if (a === 'save') await saveStatement(+b.dataset.i);
    else if (a === 'acct-save') { const row = b.closest('[data-acct]'); const f = toCents(row.querySelector('[data-f=afloat]').value || '0'); if (isNaN(f) || f < 0) throw new Error('Enter the float as a dollar amount.'); await api('/api/accounts/' + b.dataset.key, {method: 'PATCH', json: {name: row.querySelector('[data-f=aname]').value, float: f}}); toast('Saved.'); viewSetup(); }
    else if (a === 'acct-del') { if (confirm(`Remove ${b.dataset.name}? It is only hidden from now on. Past balances stay, and any bank debits paid from it move to the account your cards are paid from.`)) { await api('/api/accounts/' + b.dataset.key, {method: 'DELETE'}); toast('Removed.'); viewSetup(); } }
    else if (a === 'etp-save') { const row = b.closest('[data-person]'); await api('/api/etransfer-people', {method: 'PATCH', json: {name: b.dataset.name, new_name: row.querySelector('[data-f=pname]').value}}); toast('Saved.'); viewSetup(); }
    else if (a === 'etp-del') { if (confirm(`Remove ${b.dataset.name} from the list? Amounts already entered stay in the totals.`)) { await api('/api/etransfer-people', {method: 'DELETE', json: {name: b.dataset.name}}); toast('Removed.'); viewSetup(); } }
    else if (a === 'user-share') { const row = b.closest('[data-user]'); await api(`/api/users/${encodeURIComponent(b.dataset.name)}/share`, {method: 'PUT', json: {share_with: row.querySelector('[data-f=fin]').value === 'joint' ? (row.querySelector('[data-f=share]').value || null) : null, can_edit: row.querySelector('[data-f=can]').value !== 'view'}}); toast('Saved.'); viewSetup(); }
    else if (a === 'section-save') { const box = b.closest('details'); await api('/api/sections/' + b.dataset.id, {method: 'PATCH', json: {name: box.querySelector('[data-f=sname]').value, bucket: box.querySelector('[data-f=sbucket]').value}}); toast('Saved.'); await loadLookups(); viewSetup(); }
    else if (a === 'section-del') { if (confirm(`Remove the section ${b.dataset.name}?`)) { await api('/api/sections/' + b.dataset.id, {method: 'DELETE'}); toast('Removed.'); viewSetup(); } }
    else if (a === 'item-save') { const row = b.closest('[data-item]'); await api('/api/items/' + b.dataset.id, {method: 'PATCH', json: {section_id: +b.dataset.section, name: row.querySelector('[data-f=iname]').value, offsets: b.dataset.off, income: +b.dataset.inc}}); toast('Saved.'); viewSetup(); }
    else if (a === 'item-del') { if (confirm(`Remove the category ${b.dataset.name}?`)) { await api('/api/items/' + b.dataset.id, {method: 'DELETE'}); toast('Removed.'); viewSetup(); } }
    else if (a === 'rule-save') { const row = b.closest('[data-rule]'); const it = row.querySelector('[data-f=ritem]').value; if (!it) throw new Error('Choose a category.'); await api('/api/rules/' + row.dataset.rule, {method: 'PUT', json: {pattern: row.querySelector('[data-f=pat]').value, item_id: +it, amount: b.dataset.amt ? +b.dataset.amt : null}}); toast('Saved.'); viewSetup(); }
    else if (a === 'user-reset') { const pw = prompt('Temporary password for ' + b.dataset.name + ' (8 or more characters). They will choose their own when they sign in.'); if (pw) { await api('/api/users/' + encodeURIComponent(b.dataset.name) + '/reset', {json: {password: pw}}); toast('Reset.'); viewSetup(); } }
    else if (a === 'user-del') { if (confirm('Remove ' + b.dataset.name + '? Their sheet is kept in the removed folder on the server, not deleted.')) { await api('/api/users/' + encodeURIComponent(b.dataset.name), {method: 'DELETE'}); toast('Removed.'); viewSetup(); } }
    else if (a === 'card-del') { if (confirm(`Remove ${b.dataset.name} from the list? Past statements stay.`)) { await api('/api/cards/' + b.dataset.id, {method: 'DELETE'}); toast('Removed.'); viewImport(); } }
    else if (a === 'drill') await drill(b);
    else if (a === 'delstmt') { if (confirm('Delete this statement and all of its transactions?')) { await api('/api/statements/' + b.dataset.id, {method: 'DELETE'}); refresh(); } }
    else if (a === 'postdebits') { const r = await api(`/api/months/${b.dataset.month}/post-bank-debits`, {method: 'POST'}); toast(r.posted ? `Recorded ${r.posted} bank debit${r.posted === 1 ? '' : 's'}.` : 'Nothing to add. Check that each bank debit has a category in Setup.'); refresh(); }
    else if (a === 'tx-edit') { const row = b.closest('.tx'); row.classList.add('editing'); row.querySelector('.desc').innerHTML = `<div class="txedit">
      <div class="field f-amt"><label>Amount ($)</label><span class="mi"><i>$</i><input data-te="amt" inputmode="decimal" value="${dollars(+b.dataset.amt)}" size="8" aria-label="Amount" placeholder="0.00"></span></div>
      <div class="field f-note"><label>Description</label><input data-te="desc" value="${esc(b.dataset.desc)}" aria-label="Note" maxlength="120" placeholder="What it's for, e.g. Mortgage"></div>
      <div class="field"><label>Paid from</label><select data-te="pay" aria-label="Paid from">${paidOptions(b.dataset.pay || '')}</select></div>
      <div class="field"><label>How often</label><select data-te="freq" aria-label="Frequency">${FREQS.map(([k, n]) => `<option value="${k}"${k === (b.dataset.freq || 'once') ? ' selected' : ''}>${n}</option>`).join('')}</select></div>
      <div class="field"><label>Date</label><input data-te="start" type="date" value="${esc(b.dataset.start || '')}" aria-label="Date"></div>
      <div class="field f-save"><button class="btn sm primary" data-act="tx-edit-save" data-id="${b.dataset.id}">Save</button></div></div>`; }
    else if (a === 'tx-edit-save') { const row = b.closest('.tx'); const amt = toCents(row.querySelector('[data-te=amt]').value); if (isNaN(amt) || amt === 0) throw new Error('Enter an amount.'); await api('/api/transactions/' + b.dataset.id, {method: 'PATCH', json: {amount: amt, description: row.querySelector('[data-te=desc]').value, pay: row.querySelector('[data-te=pay]').value, ...editSched(row, b)}}); toast('Saved.'); refresh(); }
    else if (a === 'card-rename') { const row = b.closest('.line'); await api('/api/cards/' + b.dataset.id, {method: 'PATCH', json: {name: row.querySelector('input').value}}); toast('Saved.'); await loadLookups(); viewImport(); }
    else if (a === 'tx-del') { if (b.dataset.rec === '1' && !confirm('This entry repeats. Delete it from this month on?')) return; if (b.dataset.ask && b.dataset.rec !== '1' && !confirm('Delete this entry? It also comes out of Spending.')) return; await api('/api/transactions/' + b.dataset.id, {method: 'DELETE'}); refresh(); }
    else if (a === 'income-save') { const body = {}; for (const el of document.querySelectorAll('[data-inc]')) { const v = el.value.trim(); body[el.dataset.inc] = v === '' ? null : toCents(v); if (v !== '' && (isNaN(body[el.dataset.inc]) || body[el.dataset.inc] < 0)) throw new Error('Enter pay as a dollar amount.'); } await api(`/api/months/${b.dataset.month}/income`, {method: 'PUT', json: body}); toast('Income saved.'); refresh(); }
    else if (a === 'balance-save') { const body = {}; for (const el of document.querySelectorAll('[data-fund]')) { const v = el.value.trim(); if (v === '') { body[el.dataset.fund] = ''; continue; } const c = toCents(v); if (isNaN(c) || c < 0) throw new Error('Enter each balance as a number.'); body[el.dataset.fund] = String(c); } await api('/api/settings', {method: 'PUT', json: body}); toast('Balances saved.'); refresh(); }
    else if (a === 'settings-save') { const body = {}; document.querySelectorAll('[data-s]').forEach(i => body[i.dataset.s] = i.value); await api('/api/settings', {method: 'PUT', json: body}); toast('Saved.'); }
    else if (a === 'mb-save') { const tr = b.closest('tr'); await api('/api/items/' + tr.dataset.mbitem, {method: 'PATCH', json: {section_id: +tr.dataset.section, name: tr.dataset.name, offsets: tr.querySelector('[data-f=offsets]').value, income: +tr.querySelector('[data-f=income]').value}}); toast('Saved.'); }
    else if (a === 'debit-save' || a === 'debit-add') await saveDebit(b.closest('.drow'), a === 'debit-add');
    else if (a === 'debit-end') { if (!confirm(`Delete ${b.dataset.name} from ${mlabel(b.dataset.month)} on? Earlier months keep it.`)) return; await api(`/api/months/${b.dataset.month}/debits/${b.dataset.id}`, {method: 'DELETE'}); toast('Deleted.'); refresh(); }
    else if (a === 'debit-del') { await api('/api/bank-debits/' + b.closest('.drow').dataset.debit, {method: 'DELETE'}); viewSetup(); }
    else if (a === 'rule-del') { await api('/api/rules/' + b.closest('[data-rule]').dataset.rule, {method: 'DELETE'}); viewSetup(); }
    else if (a === 'wb-preview') await workbook(false);
    else if (a === 'wb-commit') await workbook(true);
    else if (a === 'bills-preview') await bills(false);
    else if (a === 'bills-commit') await bills(true);
    else if (a === 'user-menu') { const m = $('#umenu'); m.hidden = !m.hidden; b.setAttribute('aria-expanded', String(!m.hidden)); }
    else if (a === 'logout') { await api('/api/logout', {method: 'POST'}); showLogin(); }
  } catch (err) { toast(err.message); }
});
async function saveDebit(tr, isNew) {
  const g = f => tr.querySelector(`[data-f=${f}]`);
  const amount = toCents(g('amount').value);
  if (!g('name').value.trim() || isNaN(amount)) throw new Error('Enter a name and an amount.');
  const body = {name: g('name').value, amount, day_of_month: g('day').value ? +g('day').value : null, item_id: g('item').value ? +g('item').value : null, account: g('acct').value, active: g('active') ? g('active').checked : true};
  if (isNew) await api('/api/bank-debits', {json: body}); else await api('/api/bank-debits/' + tr.dataset.debit, {method: 'PUT', json: body});
  toast('Saved.'); viewSetup();
}
async function saveStatement(i) {
  const s = IMP[i];
  const remember = REMEMBER ? s.transactions.filter(t => SPEND.includes(t.kind) && t.item_id && t.item_id !== t._orig).map(t => ({description: t.description, item_id: t.item_id})) : [];
  const payload = {...s}; delete payload.saved; delete payload.replace; delete payload.force;
  try {
    s.saved = await api('/api/import/commit', {json: {statement: payload, replace: !!s.replace, remember}});
    toast('Statement saved.');
  } catch (err) { toast(err.message); }
  renderImp();
}
async function drill(b) {
  const box = $('#tx-' + b.dataset.item);
  if (box.innerHTML && !box.hidden) { b.setAttribute('aria-expanded', 'false'); slide(box, false); return; }
  b.setAttribute('aria-expanded', 'true');
  const tx = await api(`/api/transactions?month=${encodeURIComponent(b.dataset.month)}&item_id=${b.dataset.item}`);
  box.innerHTML = `<div class="txs">${tx.map(t => `<div class="tx"><div class="d small num">${esc((t.txn_date || '').slice(5))}</div>
    <div class="desc">${esc(txTitle(t))}<div class="small muted">${esc(t.card || t.acct || '')}</div>${t.raw_line ? `<div class="small stline">Statement line${t.page ? ', page ' + t.page : ''}: <code>${esc(t.raw_line)}</code>${t.has_pdf ? ` <a href="/api/statements/${t.statement_id}/pdf#page=${t.page || 1}" target="_blank" rel="noopener">Open the PDF</a>` : ''}</div>` : ''}</div><div class="amt num">${money(t.amount)}</div>
    <div class="cat"><button type="button" class="btn pick" data-act="pick-tx" data-id="${t.id}" data-cur="${t.item_id}" data-desc="${esc(t.description)}" aria-label="Category"><span>${esc(itemLabel(t.item_id))}</span><span aria-hidden="true">▾</span></button>
    <label class="oo"><input type="checkbox" data-act="tx-oneoff" data-id="${t.id}" ${t.one_off ? 'checked' : ''}> one-off</label>${t.source === 'statement' ? '' : `<span class="acts">${t.source === 'manual' ? `<button class="btn sm" data-act="tx-edit" data-id="${t.id}" data-freq="${t.freq || 'once'}" data-start="${t.anchor || (t.freq && t.freq !== 'once' ? '' : t.txn_date || '')}" data-pay="${t.paid_from ? 'a:' + esc(t.paid_from) : (t.card_id ? 'c:' + t.card_id : '')}" data-amt="${t.amount}" data-desc="${esc(t.description)}">Edit</button>` : ''} <button class="btn sm danger" data-act="tx-del" data-id="${t.id}" data-rec="${t.source === 'manual' && t.freq && t.freq !== 'once' ? 1 : 0}">Delete</button></span>`}</div></div>`).join('')}</div>`;
  slide(box, true);
}
async function workbook(commit) {
  const f = $('#wb').files[0]; if (!f) throw new Error('Choose your workbook first.');
  const fd = new FormData(); fd.append('file', f);
  const r = await api('/api/import/workbook' + (commit ? '?commit=true' : ''), {method: 'POST', body: fd});
  const warn = r.report.reduce((n, x) => n + x.warnings.length, 0);
  $('#wbout').innerHTML = `<div class="tbl-wrap"><table><thead><tr><th>Tab</th><th class="r">Rows</th><th class="r">Spending</th><th class="r">Unused</th><th>Checks</th></tr></thead><tbody>${r.report.map(x => `<tr><td>${esc(x.sheet)}</td><td class="r">${x.rows}</td><td class="r num">${money(x.spending)}</td><td class="r num">${x.unused === null ? '' : money(x.unused)}</td><td>${x.warnings.length ? x.warnings.map(w => `<div class="small">${esc(w)}</div>`).join('') : '<span class="mark ok">✓</span> matches your sheet totals'}</td></tr>`).join('')}</tbody></table></div>
   ${commit ? `<div class="note good">Imported ${r.report.length} months.${r.new_items.length ? ' New categories: ' + esc(r.new_items.join(', ')) + '.' : ''} Your bank debits were set from the latest month.</div>` :
   `<div class="note">${warn ? 'Some tabs have differences from their own totals. Look at them before importing.' : 'Every section total matches your sheet.'} Importing replaces any figures you loaded from a spreadsheet before. Statements you imported are kept.</div><button class="btn primary" data-act="wb-commit">Import these months</button>`}`;
}
async function bills(commit) {
  const f = $('#bills').files[0]; if (!f) throw new Error('Choose your bills file first.');
  const fd = new FormData(); fd.append('file', f);
  const r = await api('/api/import/bills' + (commit ? '?commit=true' : ''), {method: 'POST', body: fd});
  const bad = r.report.filter(x => !x.ok).length;
  const word = {debit: 'Bank debit', entry: 'New entry', skip: 'Skipped'};
  $('#billsout').innerHTML = `<div class="tbl-wrap"><table><thead><tr><th>Date</th><th>Biller</th><th class="r">Amount</th><th>What happens</th></tr></thead><tbody>${r.report.map(x => `<tr><td class="num">${esc(x.date)}</td><td>${esc(x.name)}</td><td class="r num">${x.amount === null ? '' : money(x.amount)}</td><td>${x.ok ? '<span class="mark ok">✓</span> ' + esc(word[x.action] || '') + ': ' : '<strong>Line ' + x.line + ':</strong> '}<span class="small">${esc(x.detail)}</span></td></tr>`).join('')}</tbody></table></div>
   ${commit ? `<div class="note good">Saved ${r.report.filter(x => x.action !== 'skip').length} bills.</div>` :
   bad ? `<div class="note">${bad} line${bad > 1 ? 's need' : ' needs'} fixing in the file before it can be saved.</div>` :
   `<div class="note">Everything looks right.</div><button class="btn primary" data-act="bills-commit">Save these bills</button>`}`;
}
start();

document.addEventListener('click', e => { const m = $('#umenu'); if (m && !m.hidden && !e.target.closest('#userbox')) { m.hidden = true; $('#ubtn').setAttribute('aria-expanded', 'false'); } if (e.target.closest('#umenu a')) m.hidden = true; });
document.addEventListener('keydown', e => { if (e.key === 'Escape') { const m = $('#umenu'); if (m) m.hidden = true; } });
