// Talks to the Automa server on your laptop and drives the page's content scripts (one per frame).
// Requests come from here, not the page, so the job site never sees your token.

const DEFAULTS = { server: 'http://127.0.0.1:8787', token: '' };
const settings = () => chrome.storage.local.get(DEFAULTS);

async function api(path, opts = {}) {
  const { server, token } = await settings();
  if (!token) throw new Error('Set your Automa token first (Settings).');
  const res = await fetch(server.replace(/\/+$/, '') + path, {
    ...opts,
    headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json', ...(opts.headers || {}) },
  });
  if (res.status === 401) throw new Error('Wrong token.');
  if (!res.ok) {
    const detail = await res.clone().json().then((j) => (typeof j.detail === 'string' ? j.detail : '')).catch(() => '');
    const e = new Error(detail || `Server said ${res.status}`); e.status = res.status; throw e;
  }
  return res;
}
const post = (path, body, method = 'POST') => api(path, { method, body: JSON.stringify(body) }).then((r) => r.json());

async function frames(tabId) {
  // tabs opened before the extension was installed have no content script yet
  try { await chrome.scripting.executeScript({ target: { tabId, allFrames: true }, files: ['content.js'] }); } catch (e) { /* chrome:// pages */ }
  const all = (await chrome.webNavigation.getAllFrames({ tabId })) || [];
  return all.filter((f) => /^https?:/.test(f.url));
}
const send = (tabId, frameId, msg) => chrome.tabs.sendMessage(tabId, msg, { frameId }).catch(() => null);

async function match(tabId) {
  const fs = await frames(tabId);
  const r = await post('/applications/match', { urls: fs.map((f) => f.url) });
  return r.job_id ? r : null;
}

// Chrome stops an idle extension worker after ~30 s, and waiting on the laptop (an essay draft takes 30-60 s)
// doesn't count as activity: the answer was written but never reached the page. Touch an extension API meanwhile.
async function keepAlive(p) {
  const t = setInterval(() => chrome.runtime.getPlatformInfo(() => {}), 20000);
  try { return await p; } finally { clearInterval(t); }
}

async function fill(tabId) {
  const job = await match(tabId);
  let filled = 0, blank = 0, forms = 0, warning = '', pending = 0;
  let syncFailed = false;
  for (const f of await frames(tabId)) {
    const page = await send(tabId, f.frameId, { cmd: 'scan' });
    if (!page || !page.fields.length) continue;
    forms++;
    const r = await post('/autofill/resolve', { job_id: job?.job_id || '', company: job?.company || '', fields: page.fields });
    if (r.warning) warning = r.warning;
    const done = await send(tabId, f.frameId, { cmd: 'fill', values: r.values, kinds: r.kinds || {} });
    if (done) { filled += done.filled; blank += done.blank; }
    await send(tabId, f.frameId, { cmd: 'essayButtons' });
    if (job) {
      const report = await send(tabId, f.frameId, { cmd: 'guide', index: 0, scroll: pending === 0 });
      if (!report?.issues) continue;
      const { step, total, complete } = report;
      const issues = report.issues.map(({ kind, label }) => ({ kind, label }));
      pending += issues.length;
      if (total || issues.length) {
        await post('/assistance', { job_id: job.job_id, step, total, complete, issues })
          .catch(() => { syncFailed = true; });
      }
    }
  }
  if (!forms) return { msg: 'No form fields on this page yet. Open the application form, then Fill again.' };
  if (pending || syncFailed) {
    const status = syncFailed ? 'Checklist sync failed. Review this page.' : 'Review highlighted fields.';
    return { msg: [warning, 'Filled ' + filled + '. ' + pending + ' to review.', status].filter(Boolean).join(' '), job };
  }
  if (warning) return { msg: `⚠ ${warning} Filled ${filled}.`, job };
  return { msg: `Filled ${filled}.${blank ? ` ${blank} need you (yellow).` : ''} Check, then press the site's Submit.`, job };
}

function toBase64(buf) {
  const bytes = new Uint8Array(buf); let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

async function resume(tabId) {
  const job = await match(tabId);
  let res = null;
  if (job) res = await api(`/applications/${encodeURIComponent(job.job_id)}/resume`).catch(() => null);
  const tailored = !!res;
  if (!res) res = await api('/resume/master');
  const name = res.headers.get('content-disposition')?.match(/filename="?([^";]+)"?/)?.[1] || 'Resume.pdf';
  const b64 = toBase64(await res.arrayBuffer());
  const targets = [];
  for (const f of await frames(tabId)) {
    const info = await send(tabId, f.frameId, { cmd: 'resumeTargets' });
    if (info?.count > 1) return { msg: 'Multiple resume fields. Attach your resume manually.' };
    if (info?.count === 1) targets.push(f.frameId);
  }
  if (targets.length !== 1) return { msg: 'Could not identify one resume field. Attach your resume manually.' };
  const r = await send(tabId, targets[0], { cmd: 'attach', b64, name });
  if (r?.ok) return { msg: `Attached ${tailored ? 'your tailored resume' : 'your master resume'} (${name}). Check the file name on the page.` };
  return { msg: r?.error || 'Check the resume field and attach manually.' };
}

async function save(tabId) {
  const job = await match(tabId);
  let saved = 0;
  for (const f of await frames(tabId)) {
    const page = await send(tabId, f.frameId, { cmd: 'scan' });
    if (!page || !page.fields.length) continue;
    saved += (await post('/autofill/remember', { job_id: job?.job_id || '', company: job?.company || '', fields: page.fields })).saved;
  }
  return { msg: `Saved ${saved} new answer(s) to memory.` };
}

async function addJob(tabId) {
  const page = await send(tabId, 0, { cmd: 'job' });
  if (!page) throw new Error('Could not read this page.');
  const r = await post('/jobs/manual', page);
  return { msg: `Added ${r.company || r.title || 'the job'}. Automa is tailoring your resume and drafting answers now.` };
}

async function applied(tabId) {
  const job = await match(tabId);
  if (!job) throw new Error('This page is not a job Automa knows.');
  await post(`/applications/${encodeURIComponent(job.job_id)}`, { status: 'submitted' }, 'PATCH');
  return { msg: `Marked ${job.company} as submitted.` };
}

async function status(tabId) {
  const { server, token } = await settings();
  if (!token) return { setup: true };
  try {
    const health = await fetch(server.replace(/\/+$/, '') + '/health');
    if (!health.ok) throw new Error();
  } catch (e) { return { error: `Can't reach the server at ${server}. Is the laptop on and Automa running?` }; }
  const job = await match(tabId);
  for (const f of await frames(tabId)) send(tabId, f.frameId, { cmd: 'essayButtons' }); // essay boxes get their button
  // A tracked posting that says it's closed (LinkedIn only shows this when you're logged in): take it off your list.
  if (job && !['unconfirmed', 'submitted', 'interview', 'offer', 'rejected', 'skipped'].includes(job.status)) {
    const page = await send(tabId, 0, { cmd: 'closed' });
    if (page?.closed) {
      await post(`/applications/${encodeURIComponent(job.job_id)}/closed`, {});
      return { job: { ...job, status: 'skipped' }, closed: true };
    }
  }
  return { job };
}

// The same list the app shows: what's waiting for you, best first (the server already orders it).
async function queue() {
  const rows = await (await api('/applications')).json();
  const want = { unconfirmed: 'Check submission', needs_review: 'Review', manual: 'On the site', queued: 'Being drafted', submitted: 'Submitted',
                 interview: 'Interview', offer: 'Offer', rejected: 'Rejected' };
  return { rows: rows.filter((r) => want[r.status]).map((r) => ({
    job_id: r.job_id, company: r.company, title: r.title, url: r.url, status: r.status, label: want[r.status] })) };
}

// Your matches: the same deck as the phone's Swipe tab, best first, one card per role.
async function matches() {
  const rows = await keepAlive(api('/feed?limit=40').then((r) => r.json())); // can take 15 s+ while discovery runs
  return { rows: rows.map((j) => ({
    job_id: j.id, company: j.company, title: j.title, url: j.url, score: Math.round(j.score || 0),
    where: (Array.isArray(j.locations) ? j.locations : []).slice(0, 2).join(' · '), people: j.people || 0 })) };
}

// Pass or apply from the popup: the same swipe as the phone (apply = like: Automa tailors and drafts it).
async function swipe(tabId, m) {
  if (!m?.jobId || !['left', 'right'].includes(m.direction)) throw new Error('Nothing to swipe.');
  await post(`/jobs/${encodeURIComponent(m.jobId)}/swipe`, { direction: m.direction });
  return { msg: m.direction === 'left' ? 'Passed. Automa ranks roles like it lower from now on.'
    : 'Applying: Automa is tailoring your resume and drafting answers. It shows up under Review when ready.' };
}

// Fill empty Workday sections, then run the ordinary blank-field pass.
async function workday(tabId) {
  const history = await (await api('/profile/history')).json();
  let sect = null;
  for (const f of await frames(tabId)) {
    const has = await send(tabId, f.frameId, { cmd: 'hasWorkday' });
    if (!has?.ok) continue;
    sect = await send(tabId, f.frameId, { cmd: 'workday', history });
    break;
  }
  const r = await fill(tabId);
  const parts = [];
  if (sect) parts.push(`Filled ${sect.done.length} resume field(s): jobs, education, languages, websites.`);
  parts.push(r.msg);
  if (sect?.miss.length) parts.push(`Do these by hand: ${sect.miss.join(', ')}.`);
  return { msg: parts.join(' '), job: r.job };
}

// "Draft from my stories" for one question: the button under an essay box asks for this.
async function draftEssay(tabId, m) {
  const job = tabId ? await match(tabId).catch(() => null) : null;
  const page = m.page || {};
  return keepAlive(post('/essay/draft', { question: m.question, word_limit: m.word_limit || 150, job_id: job?.job_id || '',
    company: job?.company || page.company || '', title: job?.title || page.title || '',
    posting: job ? '' : (page.description || '').slice(0, 6000) }));
}

// The popup's "Draft essays": every empty essay box on the page, one at a time.
async function essays(tabId) {
  let done = 0, failed = 0, seen = 0, lastErr = '';
  for (const f of await frames(tabId)) {
    const r = await send(tabId, f.frameId, { cmd: 'essayList' });
    for (const it of r?.items || []) {
      seen++;
      try {
        const d = await draftEssay(tabId, { question: it.label, word_limit: it.words, page: r.page });
        const result = await send(tabId, f.frameId, { cmd: 'setEssay', id: it.id, text: d.draft });
        if (!result?.ok) throw new Error('Field changed or draft exceeded its limit. Review manually.');
        done++;
      } catch (e) { failed++; lastErr = e.message; }
    }
  }
  if (!seen) return { msg: 'No empty essay questions on this page. Each essay box also has its own "Draft from my stories" button.' };
  return { msg: `Drafted ${done} answer(s) from your stories.${failed ? ` ${failed} failed: ${lastErr}` : ''} Read and edit them before you submit.` };
}

const ACTIONS = { status, fill, resume, save, addJob, applied, queue, workday, essays, matches, swipe };

chrome.runtime.onMessage.addListener((m, sender, reply) => {
  if (m.action === 'draftEssay') { draftEssay(sender.tab?.id, m).then(reply, (e) => reply({ error: e.message })); return true; }
  const fn = ACTIONS[m.action];
  if (!fn) return;
  keepAlive(fn(m.tabId, m)).then(reply, (e) => reply({ error: e.message }));
  return true;
});

chrome.commands.onCommand.addListener(async (cmd, tab) => {
  const fn = ACTIONS[cmd];
  if (!fn || !tab?.id) return;
  const r = await fn(tab.id).catch((e) => ({ error: e.message }));
  chrome.action.setBadgeText({ tabId: tab.id, text: r.error ? '!' : '✓' });
  chrome.action.setBadgeBackgroundColor({ tabId: tab.id, color: r.error ? '#F5B342' : '#3DDC97' });
  setTimeout(() => chrome.action.setBadgeText({ tabId: tab.id, text: '' }), 4000);
});
