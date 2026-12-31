const $ = (id) => document.getElementById(id);
const msg = (t, err = false) => { $('msg').textContent = t || ''; $('msg').className = err ? 'err' : ''; };
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
let tabId;

// the background worker can be asleep or slow: never leave the popup stuck on "Loading…"
const call = (action, ms = 15000, extra = {}) => Promise.race([
  chrome.runtime.sendMessage({ action, tabId, ...extra }).then((r) => r || { error: 'No answer from the extension. Reload it in chrome://extensions.' }),
  new Promise((res) => setTimeout(() => res({ error: 'The laptop server took too long to answer.' }), ms)),
]).catch((e) => ({ error: e.message }));

// same colours and words as the phone's tracker
const STATUS = {
  needs_review: ['Review', '--warn'], manual: ['On site', '--warn'], queued: ['Drafting', '--dim'],
  unconfirmed: ['Unconfirmed', '--warn'], submitted: ['Submitted', '--good'], interview: ['Interview', '--accent'], offer: ['Offer', '--good'], rejected: ['Rejected', '--bad'],
};
const AVATAR = ['#8B7CFF', '#4FD1C5', '#F78FB3', '#FFB86B', '#6BB8FF', '#3DD68C', '#C792EA', '#FF8A65'];
const avatar = (name) => {
  let h = 0; for (let i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) >>> 0;
  const a = el('div', 'av', (name.trim()[0] || '?').toUpperCase()); a.style.background = AVATAR[h % AVATAR.length]; return a;
};
const pill = (status) => {
  const [word, v] = STATUS[status] || [status.replace('_', ' '), '--dim'];
  const p = el('span', 'st', word); p.style.color = `var(${v})`;
  p.style.background = v === '--dim' ? 'var(--hi)' : `var(${v}Soft, var(--hi))`; return p;
};

function showSettings(on) {
  $('settings').hidden = !on; $('app').hidden = on;
  $('gear').textContent = on ? 'Back' : 'Settings';
}

// ---- the page you're on ----
async function loadPage() {
  const r = await call('status');
  if (r.setup) { showSettings(true); $('dot').className = 'dot'; return; }
  $('dot').className = r.error ? 'dot err' : 'dot ok';
  const box = $('page'); box.innerHTML = '';
  const meta = el('div', 'meta');
  if (r.error) { meta.append(el('b', '', 'Not connected'), el('small', '', r.error)); box.append(meta); return; }
  const j = r.job;
  if (j) { box.append(avatar(j.company)); meta.append(el('b', '', j.company), el('small', '', j.title)); box.append(meta, pill(j.status || 'queued')); }
  else { meta.append(el('b', '', 'Not a job Automa tracks'), el('small', '', 'Fill still uses your saved answers. Add job queues it.')); box.append(meta); }
  $('add').hidden = !!j; $('applied').hidden = !j;
  if (r.closed) { msg('This posting is closed, so it was removed from your list.'); loadList(); }
}

// ---- your applications, same list as the app ----
const FILTERS = [
  ['matches', 'Matches', () => false], // its own list: new roles to pass or apply, not applications
  ['todo', 'To do', (r) => ['needs_review', 'manual', 'queued', 'unconfirmed'].includes(r.status)],
  ['review', 'Review', (r) => r.status === 'needs_review'],
  ['manual', 'On site', (r) => r.status === 'manual'],
  ['submitted', 'Submitted', (r) => ['submitted', 'interview', 'offer'].includes(r.status)],
  ['rejected', 'Rejected', (r) => r.status === 'rejected'],
];
let rows = [], matchRows = [], view = 'todo';

function renderChips() {
  $('chips').innerHTML = '';
  for (const [key, label, test] of FILTERS) {
    const n = key === 'matches' ? matchRows.length : rows.filter(test).length;
    const c = el('button', 'chip' + (key === view ? ' on' : ''), `${label} ${n}`);
    c.addEventListener('click', () => { view = key; renderChips(); renderList(); });
    $('chips').append(c);
  }
}

function renderMatches(words) {
  const shown = matchRows.filter((r) => words.every((w) => `${r.company} ${r.title} ${r.where}`.toLowerCase().includes(w)));
  $('list').innerHTML = '';
  if (!shown.length) { $('list').append(el('div', 'empty', 'No new matches. Automa finds more every 6 hours.')); return; }
  for (const r of shown) {
    const row = el('div', 'row match'); row.title = `Open ${r.url}`;
    const meta = el('div', 'meta'); meta.append(el('b', '', r.company || '?'),
      el('small', '', [r.title, r.where, r.people ? `${r.people} you know there` : ''].filter(Boolean).join(' · ')));
    const sc = el('span', 'st', String(r.score)); sc.title = 'Fit score';
    sc.style.color = `var(${r.score >= 60 ? '--good' : '--dim'})`; sc.style.background = 'var(--hi)';
    const pass = el('button', 'mini', '✕'); pass.title = 'Pass';
    const go = el('button', 'mini go', '✓'); go.title = 'Apply: tailor my resume and draft it';
    const decide = (direction) => async (e) => {
      e.stopPropagation(); pass.disabled = go.disabled = true;
      const res = await call('swipe', 15000, { jobId: r.job_id, direction });
      if (res.error) { pass.disabled = go.disabled = false; msg(res.error, true); return; }
      matchRows = matchRows.filter((x) => x.job_id !== r.job_id);
      msg(res.msg); renderChips(); renderList();
      if (direction === 'right') loadList();
    };
    pass.addEventListener('click', decide('left')); go.addEventListener('click', decide('right'));
    row.append(pass, go, avatar(r.company || '?'), meta, sc); // decide on the left, where the eye starts
    row.addEventListener('click', () => chrome.tabs.create({ url: r.url })); // read the posting first
    $('list').append(row);
  }
}

function renderList() {
  const words = $('q').value.toLowerCase().split(/\s+/).filter(Boolean);
  if (view === 'matches') { renderMatches(words); return; }
  const test = FILTERS.find((f) => f[0] === view)[2];
  const shown = rows.filter(test).filter((r) => words.every((w) => `${r.company} ${r.title}`.toLowerCase().includes(w)));
  $('list').innerHTML = '';
  if (!shown.length) { $('list').append(el('div', 'empty', 'Nothing here.')); return; }
  for (const r of shown) {
    const b = el('button', 'row'); b.title = `Open ${r.url}`;
    const meta = el('div', 'meta'); meta.append(el('b', '', r.company || '?'), el('small', '', r.title || ''));
    b.append(avatar(r.company || '?'), meta, pill(r.status));
    b.addEventListener('click', () => chrome.tabs.create({ url: r.url })); // then press Fill on that page
    $('list').append(b);
  }
}

async function loadMatches() {
  const r = await call('matches', 60000); // the deck is slow while discovery runs: 15 s showed "Matches 0"
  if (r.error) { // say so instead of looking like an empty deck
    matchRows = []; renderChips();
    if (view === 'matches') { $('list').innerHTML = ''; $('list').append(el('div', 'empty', `Couldn't load matches: ${r.error}`)); }
    return;
  }
  matchRows = r.rows || [];
  renderChips(); if (view === 'matches') renderList();
}

async function loadList() {
  const r = await call('queue');
  if (r.error) { $('list').innerHTML = ''; $('list').append(el('div', 'empty', r.error)); return; }
  rows = r.rows || [];
  try { chrome.storage.local.set({ cachedRows: rows }); } catch (e) { /* cache only */ }
  renderChips(); renderList();
}

// ---- buttons ----
document.querySelectorAll('[data-a]').forEach((btn) => btn.addEventListener('click', async () => {
  const all = document.querySelectorAll('[data-a]');
  all.forEach((b) => (b.disabled = true));
  msg('Working…');
  const r = await call(btn.dataset.a, ['workday', 'essays'].includes(btn.dataset.a) ? 240000 : 60000); // Workday lists and essay drafts take a while
  all.forEach((b) => (b.disabled = false));
  msg(r.error || r.msg, !!r.error);
  if (['addJob', 'applied'].includes(btn.dataset.a)) { loadPage(); loadList(); }
}));
$('q').addEventListener('input', renderList);
$('gear').addEventListener('click', () => showSettings($('settings').hidden));
$('saveSettings').addEventListener('click', async () => {
  await chrome.storage.local.set({ server: $('server').value.trim() || 'http://127.0.0.1:8787', token: $('token').value.trim() });
  showSettings(false); msg(''); loadPage(); loadList(); loadMatches();
});

(async () => {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  tabId = tab?.id;
  $('workday').hidden = !/myworkdayjobs\.com|workday\.com|myworkdaysite\.com/i.test(tab?.url || '');
  const s = await chrome.storage.local.get({ server: 'http://127.0.0.1:8787', token: '', cachedRows: [] });
  $('server').value = s.server; $('token').value = s.token;
  if (!s.token) { showSettings(true); return; }
  if (s.cachedRows.length) { rows = s.cachedRows; renderChips(); renderList(); } // instant, then refreshed below
  loadPage(); loadList(); loadMatches(); // independently: a slow page check never holds up the list
})();
