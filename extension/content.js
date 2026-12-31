// Runs in every page and frame (Greenhouse/Lever forms are often embedded in an iframe).
// Finds form fields, fills them, attaches the resume. Never clicks Submit.
// The phone's in-app browser runs this same file (the laptop serves it at /ext/content.js): fix it once, both get it.
(() => {
  if (window.__automaExt) return;
  window.__automaExt = true;

  const vis = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const txt = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const labelFor = (el) => {
    if (el.id) { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l && txt(l.innerText)) return l.innerText; }
    const wrapping = el.closest('label');
    if (wrapping && txt(wrapping.innerText)) return wrapping.innerText;
    const al = el.getAttribute('aria-label'); if (al) return al;
    const lb = el.getAttribute('aria-labelledby');
    if (lb) { const t = lb.split(' ').map((i) => (document.getElementById(i) || {}).innerText || '').join(' '); if (txt(t)) return t; }
    for (let node = el, i = 0; i < 4 && node.parentElement; i++, node = node.parentElement) {
      for (let sib = node.previousElementSibling; sib; sib = sib.previousElementSibling) {
        if (sib.matches('input,select,textarea') || sib.querySelector('input,select,textarea') ||
            (sib.htmlFor && sib.htmlFor !== el.id)) break;
        if (sib.matches('label, legend') && sib.innerText.trim()) return sib.innerText;
      }
    }
    // Lever: <li class="application-question"><div class="application-label">Question</div><div class="application-field">…
    const lq = el.closest('.application-question');
    if (lq) { const l = lq.querySelector('.application-label'); if (l && txt(l.innerText)) return l.innerText; }
    const wrap = el.closest('label, fieldset, [data-automation-id^="formField"], .field, .application-question, [class*="field"], [class*="question"]');
    if (wrap) { const lg = wrap.querySelector('legend, label, .text, [class*="label"]'); if (lg && txt(lg.innerText)) return lg.innerText; return wrap.innerText.slice(0, 200); }
    return el.name || el.placeholder || '';
  };
  // A radio group with no <fieldset><legend>: the question is the text just before the box holding all options.
  const groupLabel = (group) => {
    let box = group[0].parentElement;
    while (box && !group.every((g) => box.contains(g))) box = box.parentElement;
    for (let node = box, i = 0; node && i < 4; i++, node = node.parentElement) {
      for (let sib = node.previousElementSibling; sib; sib = sib.previousElementSibling) {
        if (sib.querySelector('input, select, textarea')) break;
        const t = txt(sib.innerText);
        if (t && t.length < 300) return t;
      }
    }
    return '';
  };
  // A user can also deliberately clear a selection or uncheck the last option.
  // Manual choices win, including a deliberate clear. Keep only field identifiers
  // for this document so a React replacement cannot silently unlock the question.
  const edited = new WeakSet();
  const locks = new Set();
  const manualChoices = new WeakMap();
  const choiceState = el => el.tagName === 'SELECT' ?
    JSON.stringify([...el.selectedOptions].map(o => [o.value, o.text])) : el.checked;
  const choiceKey = el => {
    const group = el.matches('input[type=radio],input[type=checkbox]');
    const name = (group && el.name) || el.id || el.name || (group ?
      el.closest('fieldset')?.querySelector('legend')?.innerText : labelFor(el));
    return name && JSON.stringify([location.pathname, el.form?.id, el.type || el.tagName, name]);
  };
  const lock = el => {
    const key = choiceKey(el);
    if (key) locks.add(key);
  };
  const locked = el => edited.has(el) || locks.has(choiceKey(el));
  const isChosen = o => o.checked || o.matches('[aria-pressed=true],[aria-checked=true],[aria-selected=true]');

  for (const type of ['input', 'change', 'click']) document.addEventListener(type, e => {
    if (e.isTrusted && e.target instanceof Element) {
      const field = type === 'click' ? e.target.closest('button') : e.target;
      if (field) {
        edited.add(field);
        if (field.matches('select, input[type=radio], input[type=checkbox]')) {
          if (field.type === 'radio' && field.name) {
            for (const other of document.querySelectorAll('input[type=radio]')) {
              if (other.name === field.name && other.form === field.form) manualChoices.delete(other);
            }
          }
          manualChoices.set(field, choiceState(field));
        }
        if (field.matches('select, input[type=checkbox], input[type=radio], [role=combobox], button[aria-haspopup]')) lock(field);
        const box = field.closest('.ashby-application-form-input-yesno');
        if (box) lock(box);
      }
    }
  }, true);
  const selected = el => [...el.selectedOptions].some(o =>
    o.value !== '' || (o.text.trim() && !/^(select|choose|please select|--)(?:\s|$|[.:-])/i.test(o.text.trim())));
  let n = 0;
  const optLabel =(g) => txt((g.id && (document.querySelector('label[for="' + CSS.escape(g.id) + '"]') || {}).innerText) || (g.closest('label') || {}).innerText || g.value);

  const scan = () => {
    const out = []; const seen = new Set();
    for (const el of document.querySelectorAll('input, select, textarea')) {
      const type = (el.type || el.tagName).toLowerCase();
      if (['hidden', 'submit', 'button', 'search', 'password', 'image', 'reset'].includes(type)) continue;
      if (type !== 'file' && !vis(el)) continue;
      if (el.getAttribute('aria-hidden') === 'true') continue;
      if (!el.dataset.automa) el.dataset.automa = String(++n);
      const ref = el.dataset.automa;
      const f = { ref, tag: el.tagName.toLowerCase(), type, name: el.name || '', id: el.id || '',
        label: txt(labelFor(el)), role: el.getAttribute('role') || '', value: el.value || '', options: [] };
      if (el.tagName === 'SELECT') {
        f.options = [...el.options].map((o) => txt(o.text)).filter((t) => t && !/^select/i.test(t));
        if (selected(el)) lock(el);
        f.value = selected(el) ? txt(el.options[el.selectedIndex].text) : '';
      }
      if (el.getAttribute('data-automation-id') === 'searchBox') { // Workday type-to-search list (school, country code, source)
        f.role = 'combobox'; f.wd = 'prompt'; f.label = wdQuestion(el); f.value = promptChosen(el);
      }
      if (type === 'radio' || type === 'checkbox') {
        if (el.name && seen.has(el.name)) continue;
        seen.add(el.name);
        const group = el.name ? [...document.querySelectorAll('input[name="' + CSS.escape(el.name) + '"]')] : [el];
        group.forEach((g) => g.setAttribute('data-automa-opt', ref));
        f.options = group.map(optLabel);
        const on = group.find(isChosen);
        if (on) lock(el);
        f.value = on ? optLabel(on) : '';
        const fs = el.closest('fieldset'); const lg = fs && fs.querySelector('legend');
        if (lg) f.label = txt(lg.innerText);
        else if (!f.label || f.options.some((o) => o && f.label.startsWith(o))) f.label = groupLabel(group) || f.label;
      }
      out.push(f);
    }
    for (const box of document.querySelectorAll('.ashby-application-form-input-yesno')) { // Ashby Yes/No buttons
      const entry = box.closest('.ashby-application-form-field-entry');
      const btns = [...box.querySelectorAll('button')];
      if (!box.dataset.automa) box.dataset.automa = String(++n);
      btns.forEach((b) => b.setAttribute('data-automa-opt', box.dataset.automa));
      const on = btns.find(isChosen);
      if (on) lock(box);
      out.push({ ref: box.dataset.automa, tag: 'input', type: 'radio', name: '', id: '', role: '',
        label: txt(entry && entry.querySelector('label') ? entry.querySelector('label').innerText : ''),
        value: on ? txt(on.innerText) : '', options: btns.map((b) => txt(b.innerText)) });
    }
    for (const b of isWD ? wdButtons() : []) { // Workday dropdowns are buttons; their options were read by loadOptions()
      if (!b.dataset.automa) b.dataset.automa = String(++n);
      out.push({ ref: b.dataset.automa, tag: 'select', type: 'select-one', name: '', id: b.id || '', role: 'listbox',
        wd: 'list', label: wdQuestion(b), value: wdValue(b), options: JSON.parse(b.dataset.automaOpts || '[]') });
    }
    return out;
  };

  const setValue = (el, v) => {
    const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : el.tagName === 'SELECT' ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, v); // React-controlled inputs ignore el.value = v
    ['input', 'change', 'blur'].forEach((e) => el.dispatchEvent(new Event(e, { bubbles: true })));
  };
  const mark = (el, color) => { el.style.outline = '2px solid ' + color; el.style.outlineOffset = '1px'; };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const typeText = (el, v) => { // no blur: it would close the suggestion list
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, v);
    el.dispatchEvent(new Event('input', { bubbles: true }));
  };
  const first = (o) => txt((o.innerText || o.text || '').split('\n')[0]).toLowerCase();
  // the option that IS this answer: exact, or the answer plus a qualifier ("Computer Science (B.S.)");
  // never a longer option that merely contains it ("No" inside "None").
  const matchOpt = (opts, v) => {
    const w = txt(v).toLowerCase();
    if (/^(yes|no)$/.test(w)) {
      const exact = opts.filter(o => txt(o.innerText || o.text).toLowerCase() === w);
      return exact.length === 1 ? exact[0] : undefined;
    }
    const exact = opts.find((o) => first(o) === w);
    if (exact) return exact;
    const starts = opts.filter((o) => first(o).startsWith(w) && !/[a-z0-9]/i.test(first(o).charAt(w.length)));
    const home = (o) => (/united states|california/i.test(o.innerText || o.text || '') ? 1 : 0);
    starts.sort((a, b) => home(b) - home(a) || first(a).length - first(b).length);
    return starts[0];
  };
  const listOf = (el) => {
    const id = el.getAttribute('aria-controls') || el.getAttribute('aria-owns');
    const box = id && document.getElementById(id);
    return [...(box || document).querySelectorAll('[role=option]')].filter(vis);
  };
  const DEGREE = [['mba', /\bm\.?b\.?a\b|business administration/i], ['phd', /\bph\.?\s?d|doctor of philosophy|doctoral/i],
    ['master', /\bmaster'?s?\b|\bm\.?\s?[sa]\b|\bgraduate/i], ['bachelor', /\bbachelor'?s?\b|\bb\.?\s?[sa]\b|undergrad/i]];
  const isCombo = (el, f) => f.role === 'combobox' || !!el.getAttribute('aria-autocomplete');
  const chosen = (el) => {
    const box = el.closest('[class*="control"]');
    const sv = box && box.querySelector('[class*="singleValue"], [class*="single-value"], [class*="multiValue"], [class*="multi-value"]');
    const list = document.getElementById(el.getAttribute('aria-controls') || el.getAttribute('aria-owns') || '');
    const active = list?.querySelector('[role=option][aria-selected=true]');
    return txt(sv?.innerText || el.getAttribute('aria-valuetext') || active?.textContent);
  };
  const tap = (node) => { // a scripted focus() doesn't open react-select; a full tap sequence does
    for (const t of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
      node.dispatchEvent(new MouseEvent(t, { bubbles: true, cancelable: true, button: 0, view: window }));
    }
  };
  // Search dropdown: your answer, else your own entry where allowed, else Other (never for a major).
  const choose = async (el, v, kind) => {
    const control = el.closest('[class*="control"]') || el;
    const search = async (t) => {
      if (el.getAttribute('aria-expanded') !== 'true') { tap(control); await sleep(300); }
      if (!el.isConnected || edited.has(el) || chosen(el)) throw new Error('Selection changed');
      typeText(el, t);
      await sleep(1200);
      if (!el.isConnected || edited.has(el) || chosen(el)) throw new Error('Selection changed');
      return listOf(el);
    };
    let opts = await search(v);
    let o = matchOpt(opts, v) || opts.find((x) => /^\s*(create|add|use|enter|select)\b/i.test(x.innerText)
      && x.innerText.toLowerCase().includes(txt(v).toLowerCase()));
    // A binary answer never authorizes a different answer or consent statement.
    const binary = /^(yes|no)$/i.test(txt(v));
    if (binary) o = matchOpt(opts, v);
    if (!o && binary) { typeText(el, ''); return false; }
    const level = kind === 'degree' && DEGREE.find(([, rx]) => rx.test(v));
    if (!o && level) {
      opts = await search('');
      o = opts.find((x) => level[1].test(first(x)));
    }
    const parts = v.split(/\s*(?:\+|\/|&|\band\b)\s*/).filter((p) => p.trim());
    if (!o && parts.length > 1) { opts = await search(parts[0]); o = matchOpt(opts, parts[0]); }
    if (!o && !['major', 'major2', 'degree'].includes(kind)) {
      for (const t of ['Other', 'Not Listed', 'None']) {
        opts = await search(t);
        o = opts.find((x) => /^\s*(other|not listed|none of the above|n\/?a)\s*([-:(\/].*)?$/i.test(first(x)));
        if (o) break;
      }
    }
    if (!o) { typeText(el, ''); return false; }
    o.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
    o.click();
    await sleep(400);
    return true;
  };

  // ---------- Workday widgets: dropdown buttons ("Select One") and search prompts ----------
  const isWD = /myworkdayjobs\.com|myworkdaysite\.com|workday\.com/i.test(location.hostname);
  const wdQuestion = (el) => {
    let t = txt(labelFor(el));
    if (!t || t === txt(el.innerText)) t = txt(el.getAttribute('aria-label') || '');
    return t.replace(/\b(select one|required)\b/gi, ' ').replace(/[*✱]/g, '').replace(/\s+/g, ' ').trim();
  };
  const wdButtons = () => [...document.querySelectorAll('button[aria-haspopup="listbox"]')].filter(vis);
  const wdValue = (b) => { const t = txt(b.innerText); return /^select one$/i.test(t) ? '' : t; };
  const fieldBox = (el) => el.closest('[data-automation-id^="formField"]') || el.parentElement?.parentElement?.parentElement || el;
  const promptChosen = (el) => [...fieldBox(el).querySelectorAll('[data-automation-id="selectedItem"]')].map((x) => txt(x.innerText)).join(', ');
  const popupOptions = () => [...document.querySelectorAll('[role="listbox"] [role="option"], [data-automation-id="promptOption"]')].filter(vis);
  const key = (el, k, code) => { for (const t of ['keydown', 'keypress', 'keyup']) el.dispatchEvent(new KeyboardEvent(t, { key: k, code: k, keyCode: code, which: code, bubbles: true, cancelable: true })); };
  const closePopup = async (el) => {
    key(document.activeElement || el, 'Escape', 27); await sleep(250);
    if (el.getAttribute('aria-expanded') === 'true') { tap(el); await sleep(250); }
  };
  const openList = async (b) => { if (b.getAttribute('aria-expanded') !== 'true') { tap(b); await sleep(500); } return popupOptions(); };
  const optText = (o) => txt((o.innerText || '').split('\n')[0]);
  const loadOptions = async () => { // a Workday list's options only exist while it is open
    for (const b of wdButtons()) {
      if (b.dataset.automaOpts || wdValue(b) || edited.has(b)) continue;
      const opts = (await openList(b)).map(optText).filter((t) => t && !/^select one$/i.test(t));
      b.dataset.automaOpts = JSON.stringify(opts);
      await closePopup(b);
    }
  };
  const byLevel = (kind, v) => kind === 'degree' && DEGREE.find(([, rx]) => rx.test(v));
  const pickList = async (b, v, kind) => {
    const opts = await openList(b);
    if (!b.isConnected || edited.has(b) || wdValue(b)) return false;
    const lv = byLevel(kind, v);
    const o = matchOpt(opts, v) || (lv && opts.find((x) => lv[1].test(first(x))));
    if (!o) return false;
    tap(o); await sleep(500);
    return !!wdValue(b);
  };
  const pickPrompt = async (inp, v, kind) => {
    const tries = [v, ...v.split(/\s*(?:\+|\/|&|,|\band\b)\s*/).filter((p) => p.trim() && p !== v)];
    for (const t of tries) {
      if (!inp.isConnected || edited.has(inp) || promptChosen(inp)) return false;
      inp.focus(); tap(inp); typeText(inp, t); key(inp, 'Enter', 13);
      await sleep(1500);
      if (!inp.isConnected || edited.has(inp) || promptChosen(inp)) return false;
      const opts = popupOptions().filter((o) => !/^no (items|results|matches)/i.test(optText(o)));
      const lv = byLevel(kind, t);
      let o = matchOpt(opts, t) || (lv && opts.find((x) => lv[1].test(first(x))));
      if (!o && !/^(yes|no)$/i.test(txt(t)) && opts.length === 1 && first(opts[0]).includes(txt(t).toLowerCase())) o = opts[0];
      if (o) { tap(o.querySelector('input[type=radio], input[type=checkbox]') || o); await sleep(700); if (promptChosen(inp)) return true; }
    }
    typeText(inp, '');
    return false;
  };

  // Short-lived, per-frame recovery. Never serialize the values or replay a
  // choice, essay, custom widget, or an ambiguous education/employment row.
  let fillGeneration = 0;
  let stopRecovery = null;
  // A synchronous site handler can reset or submit while the initial fill is still running.
  const cancelFill = () => {
    fillGeneration++;
    stopRecovery?.();
  };
  window.addEventListener('pagehide', cancelFill);
  document.addEventListener('reset', cancelFill, true);
  document.addEventListener('submit', cancelFill, true);
  const recoveryLabel = el => txt(labelFor(el)).replace(/\s*\*$/, '').toLowerCase();
  const recoverable = el => el instanceof HTMLInputElement &&
    ['text', 'email', 'tel'].includes(el.type) && el.name &&
    !el.matches('[role],[list],[aria-autocomplete],[autocomplete~="one-time-code" i],[autocomplete*="password" i],[autocomplete*="cc-" i]') &&
    /^(first name|last name|full name|email( address)?|phone( number)?|university|school|college)$/.test(recoveryLabel(el));
  const dependencySelector = 'select,input[type=radio],input[type=checkbox],[role=combobox],input[name*="country" i]';
  const dependencies = root => JSON.stringify([...root.querySelectorAll(dependencySelector)].map(e => [e.name, e.value, e.checked, e.getAttribute('aria-valuetext')]));

  const watchAnswers = (written, step, url) => {
    if (!written.length || step !== stepKey() || url !== location.href) return;
    const entries = new Map();
    const labels = new Map();
    for (const [el, value, parents] of written) {
      if (parents === null || !el.isConnected || edited.has(el) || !recoverable(el) || el.value !== value ||
          !el.validity.valid || el.getAttribute('aria-invalid') === 'true') continue;
      const root = el.form || document.body;
      const label = recoveryLabel(el);
      if (!labels.has(root)) {
        const counts = new Map();
        for (const input of root.querySelectorAll('input')) {
          const key = recoveryLabel(input);
          counts.set(key, (counts.get(key) || 0) + 1);
        }
        labels.set(root, counts);
      }
      if (document.getElementsByName(el.name).length !== 1 || labels.get(root).get(label) !== 1) continue;
      entries.set(el.name, { root, label, type: el.type, value, parents, retries: 0 });
    }
    if (!entries.size) return;

    let timer, poll, expiry, budget = 8;
    const observer = new MutationObserver(() => {
      clearTimeout(timer);
      timer = setTimeout(check, 400);
    });
    const stop = () => {
      entries.clear();
      observer.disconnect();
      clearTimeout(timer);
      clearInterval(poll);
      clearTimeout(expiry);
      if (stopRecovery === stop) stopRecovery = null;
      document.removeEventListener('input', relinquish, true);
      document.removeEventListener('change', relinquish, true);
    };
    const relinquish = e => {
      // A dependency can change and revert between polls. Never replay its old dependents.
      if (e.target instanceof Element && e.target.matches(dependencySelector)) {
        for (const [name, item] of entries) {
          if (item.root.contains(e.target) || item.root === e.target.form) entries.delete(name);
        }
      }
      if (e.isTrusted) entries.delete(e.target.name);
      if (!entries.size) stop();
    };
    function check() {
      if (url !== location.href || step !== stepKey()) return stop();
      const snapshots = new Map();
      for (const [name, item] of entries) {
        const matches = document.getElementsByName(name);
        if (!item.root.isConnected || matches.length > 1) { entries.delete(name); continue; }
        if (!matches.length) continue;
        const el = matches[0];
        if ((el.form || document.body) !== item.root || !recoverable(el) ||
            el.type !== item.type || recoveryLabel(el) !== item.label || edited.has(el)) {
          entries.delete(name);
          continue;
        }
        attempted.add(el); // Include recreated optional fields in the next Action Center audit.
        if (!snapshots.has(item.root)) snapshots.set(item.root, dependencies(item.root));
        if (snapshots.get(item.root) !== item.parents || (el.value && el.value !== item.value)) {
          entries.delete(name);
          continue;
        }
        if (el.value || !vis(el) || el.matches(':disabled,:read-only,:focus') ||
            el.closest('[hidden],[inert],[aria-hidden=true]') || el.getAttribute('aria-invalid') === 'true') continue;
        if ([...item.root.querySelectorAll('input')].filter(x => recoveryLabel(x) === item.label).length !== 1) {
          entries.delete(name);
          continue;
        }
        snapshots.clear(); // Input handlers can change other controls synchronously.
        item.retries++;
        budget--;
        try {
          if (!writeAnswer(el, item.value)) entries.delete(name);
        } catch { entries.delete(name); }
        if (item.retries >= 2) entries.delete(name);
        if (!budget) break;
      }
      if (!entries.size || !budget) stop();
    }
    stopRecovery = stop;
    observer.observe(document.body, { childList: true, subtree: true });
    // Property-only resets do not generate DOM mutations.
    poll = setInterval(check, 1000);
    expiry = setTimeout(stop, 30000);
    document.addEventListener('input', relinquish, true);
    document.addEventListener('change', relinquish, true);
  };

  const fill = async (values, kinds) => {
    const generation = ++fillGeneration;
    stopRecovery?.();
    const step = stepKey(), url = location.href;
    let filled = 0, blank = 0;
    const later = [], written = [], selections = [];
    const history = isWD ? workPanels() : [];
    const languages = isWD && sectionOf(/^languages?$/i);
    for (const f of scan()) {
      if (generation !== fillGeneration) break;
      const el = document.querySelector('[data-automa="' + f.ref + '"]');
      const v = values[f.ref];
      if (!el || f.type === 'file' || !el.isConnected || el.disabled || el.readOnly || edited.has(el)) continue;
      // The generic pass must never mix profile answers into Workday employment rows.
      if ((languages && languages.contains(el)) || history.some(p => p.contains(el))) continue;
      if (locked(el) || f.value || (el.tagName === 'SELECT' && selected(el))) continue;
      if ((isCombo(el, f) && el.tagName === 'INPUT') || f.wd) { later.push([f, el, v]); continue; } // one list open at a time
      if (!txt(v)) { if (!f.value) { blank++; mark(el, '#F5B342'); } continue; }
      try {
        if (f.type === 'radio' || f.type === 'checkbox') {
          const opts = [...document.querySelectorAll('[data-automa-opt="' + f.ref + '"]')];
          if (opts.some(o => locked(o) || isChosen(o) || o.defaultChecked || o.disabled)) continue;
          const i = f.options.findIndex((o) => o.toLowerCase() === v.toLowerCase());
          if (i < 0) throw new Error('no option');
          if (!opts[i].checked && opts[i].getAttribute('aria-pressed') !== 'true') opts[i].click();
          const opt = opts[i];
          selections.push([el, () => opt.isConnected && (opt.checked || opt.getAttribute('aria-pressed') === 'true' ||
            opt.getAttribute('aria-checked') === 'true')]);
        } else if (el.tagName === 'SELECT') {
          const o = matchOpt([...el.options], v);
          if (!o) throw new Error('no option');
          if (!o.value || o.disabled || [...el.options].filter(x => x.value === o.value).length !== 1) throw new Error('Empty option');
          setValue(el, o.value);
          selections.push([el, () => o.selected && el.value === o.value]);
        } else if (!el.value) {
          if (!writeAnswer(el, v)) throw new Error('Answer needs review');
          written.push([el, el.value, recoverable(el) ? dependencies(el.form || document.body) : null]);
        } else continue; // never overwrite what's already there
        filled++; mark(el, '#3DDC97');
      } catch (e) { blank++; mark(el, '#F5B342'); }
    }
    // Arm before the first await: a rebuild can happen before the retention check.
    if (generation === fillGeneration) watchAnswers(written, step, url);
    for (const [f, el, v] of later) {
      if (generation !== fillGeneration) break;
      if (!el.isConnected || locked(el) || (el.tagName === 'INPUT' && el.value)) continue;
      if (f.wd === 'list' ? wdValue(el) : f.wd === 'prompt' ? promptChosen(el) : chosen(el)) continue; // never overwrite
      let ok = false;
      const kind = (kinds || {})[f.ref];
      try {
        ok = !!v && await (f.wd === 'list' ? pickList(el, v, kind) : f.wd === 'prompt' ? pickPrompt(el, v, kind) : choose(el, v, kind));
      } catch (e) { ok = false; }
      if (edited.has(el)) continue;
      if (f.wd) await closePopup(el); else document.body.click(); // close the list before the next one
      if (ok) {
        const retained = () => !!(f.wd === 'list' ? wdValue(el) : f.wd === 'prompt' ? promptChosen(el) :
          chosen(el) || (el.getAttribute('aria-expanded') !== 'true' && txt(el.value)));
        selections.push([el, retained]);
        filled++; mark(el, '#3DDC97');
      } else { blank++; mark(el, '#F5B342'); }
    }
    // Dependent fields can rewrite earlier answers after the original input event.
    if (written.length || selections.length) await sleep(100);
    for (const [el, retained] of selections) {
      if (el.isConnected && retained()) continue;
      filled--; blank++;
      if (el.isConnected) mark(el, '#F5B342');
    }
    for (const [el, expected, parents] of written) {
      if (generation !== fillGeneration || edited.has(el)) { filled--; continue; }
      if (el.isConnected && el.value === expected) continue;
      filled--; blank++;
      if (el.isConnected) {
        // Never erase a replacement contact answer or retrigger a site's reset handler.
        if (parents === null) setValue(el, '');
        mark(el, '#F5B342');
      }
    }
    return { filled, blank };
  };

  const resumeCandidates = () => {
    return [...document.querySelectorAll('input[type=file]')].filter(i => {
      // Do not infer a document type from a nearby field's label or the order of uploads.
      const linked = (i.getAttribute('aria-labelledby') || '').split(/\s+/).map(id => document.getElementById(id)?.textContent);
      const normalize = value => (value || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '')
        .replace(/([a-z])([A-Z])/g, '$1 $2').replace(/[_-]/g, ' ').trim();
      const labels = [...i.labels].map(l => l.textContent).concat(linked, i.getAttribute('aria-label'))
        .map(normalize).filter(Boolean);
      const ids = [i.name, i.id, i.getAttribute('data-automation-id')].map(normalize);
      const resume = /\b(resume|cv|curriculum vitae)\b/i;
      const conflict = /cover\s*letter|transcript|portfolio|additional|other\s*doc|supporting|reference|certificate|writing\s*sample|diploma|proof of|passport|do not|don't|not a resume|instead of/i;
      // A machine identifier must never override a conflicting visible or accessible label.
      if ([...labels, ...ids].some(x => conflict.test(x))) return false;
      return labels.length ? labels.some(x => resume.test(x)) &&
        labels.every(x => resume.test(x) || /^(upload|attach|choose file|browse|required)[ *:]*$/i.test(x))
        : ids.some(x => resume.test(x));
    });
  };
  const attach = (b64, name) => {
    const candidates = resumeCandidates();
    const input = candidates[0];
    if (candidates.length !== 1 || input.matches(':disabled') || input.files.length || edited.has(input) ||
        (input.accept && !input.accept.split(',').some(x => ['.pdf', 'application/pdf', 'application/*', '*/*'].includes(x.trim().toLowerCase()))))
      return { ok: false, error: 'Choose an empty resume or CV field manually. No file was attached.' };
    const bin = atob(b64); const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    const dt = new DataTransfer();
    dt.items.add(new File([bytes], name, { type: 'application/pdf' }));
    input.files = dt.files;
    ['input', 'change'].forEach((e) => input.dispatchEvent(new Event(e, { bubbles: true })));
    mark(input.closest('div') || input, '#3DDC97');
    return { ok: true };
  };

  // Workday: only populate empty work history. Row order is not a reliable job identifier.
  const wdText = (n) => txt(n && (n.innerText || n.textContent));
  const wdLabelled = (scope, rx) => { // the field whose label matches, inside this entry only
    for (const l of scope.querySelectorAll('label, legend, [data-automation-id="formLabel"]')) {
      if (!rx.test(wdText(l).replace(/[*✱]/g, '').trim())) continue;
      const byFor = l.htmlFor && document.getElementById(l.htmlFor);
      if (byFor && scope.contains(byFor)) return byFor;
      const box = l.closest('[data-automation-id^="formField"]') || l.parentElement?.parentElement;
      const f = box && box.querySelector('input:not([type=hidden]), textarea, button[aria-haspopup]');
      if (f) return f;
    }
    return null;
  };
  const wdField = (scope, ids, rx) => {
    for (const id of ids) { const e = scope.querySelector(`[data-automation-id="${id}"]`); if (e) return e.matches('input,textarea,button') ? e : e.querySelector('input,textarea'); }
    return wdLabelled(scope, rx);
  };
  const keyType = async (el, s) => { // date boxes react to key presses, not to a set value
    el.focus(); el.click();
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, '');
    el.dispatchEvent(new Event('input', { bubbles: true }));
    for (const ch of s) {
      const o = { key: ch, code: 'Digit' + ch, keyCode: 48 + +ch, which: 48 + +ch, bubbles: true, cancelable: true };
      const before = el.value;
      el.dispatchEvent(new KeyboardEvent('keydown', o));
      el.dispatchEvent(new KeyboardEvent('keypress', o));
      if (el.value === before) { // the page didn't take the key itself: type it in
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, before + ch);
        el.dispatchEvent(new InputEvent('input', { bubbles: true, data: ch, inputType: 'insertText' }));
      }
      el.dispatchEvent(new KeyboardEvent('keyup', o));
      await sleep(40);
    }
    el.dispatchEvent(new Event('change', { bubbles: true }));
    el.dispatchEvent(new Event('blur', { bubbles: true }));
  };
  const setDate = async (scope, rx, ids, d, report, what) => {
    if (!d) return;
    let box = null;
    for (const id of ids) { box = scope.querySelector(`[data-automation-id="${id}"]`); if (box) break; }
    if (!box) { const f = wdLabelled(scope, rx); box = f && (f.closest('[data-automation-id^="formField"]') || f.parentElement?.parentElement); }
    if (!box) { report.miss.push(what); return; }
    const month = box.querySelector('[data-automation-id="dateSectionMonth-input"], input[aria-label*="Month" i]');
    const year = box.querySelector('[data-automation-id="dateSectionYear-input"], input[aria-label*="Year" i]');
    if ([month, year].some(el => el && (el.value || edited.has(el)))) return;
    let ok = !!(month && d.month || year && d.year);
    if (month && d.month) { await keyType(month, String(d.month)); ok = ok && +month.value === d.month; }
    if (year) { await keyType(year, String(d.year)); ok = ok && +year.value === d.year; }
    if (!year && !month) ok = false;
    (ok ? report.done : report.miss).push(what);
  };
  const setText = (el, v, report, what) => {
    if (!el || !v || !txt(v) || el.disabled || el.readOnly) { report.miss.push(what); return; }
    if (el.value || edited.has(el)) return;
    setValue(el, v);
    if (!el.isConnected || !txt(el.value)) { report.miss.push(what); return; }
    mark(el, '#3DDC97'); report.done.push(what);
  };
  const isTitle = (e) => e.getAttribute('data-automation-id') === 'jobTitle' || /^job title/i.test(txt(labelFor(e)).replace(/[*✱]/g, ''));
  const workPanels = () => {
    const titles = [...document.querySelectorAll('input')].filter((e) => vis(e) && isTitle(e));
    return titles.map((t) => { // the biggest box around this job title that holds no other job title or school
      let p = t;
      while (p.parentElement && p.parentElement !== document.body) {
        const up = p.parentElement;
        const n = [...up.querySelectorAll('input')].filter(isTitle).length;
        if (n > 1 || /education|school or university/i.test(wdText(up.querySelector('h2,h3,h4,label')) + ' ' + (wdLabelled(up, /^school/i) ? 'school' : ''))) break;
        p = up;
      }
      return p;
    });
  };
  const btnIn = (scope, rx) => [...scope.querySelectorAll('button')].find((b) => vis(b) && rx.test(txt(b.innerText) || b.getAttribute('aria-label') || ''));
  const addWorkButton = () => {
    const btns = [...document.querySelectorAll('button')].filter(vis);
    return btns.find((b) => /add.*work experience/i.test(b.getAttribute('aria-label') || '')) ||
      btns.find((b) => /^add( another)?$/i.test(txt(b.innerText)) && /work experience/i.test(wdText(b.closest('[role=group], section, fieldset, div[data-automation-id]')) || '') &&
        !/school or university/i.test(wdText(b.closest('[role=group], section, fieldset')) || ''));
  };

  const fieldsIn = (scope, rx) => { // every field in scope whose label matches (an entry can repeat a section)
    const out = [];
    for (const l of scope.querySelectorAll('label, legend, [data-automation-id="formLabel"]')) {
      if (!rx.test(wdText(l).replace(/[*✱]/g, '').trim())) continue;
      const byFor = l.htmlFor && document.getElementById(l.htmlFor);
      let f = byFor && scope.contains(byFor) && byFor.matches('input, textarea, button') ? byFor : null;
      if (!f) { const box = l.closest('[data-automation-id^="formField"]') || l.parentElement?.parentElement; f = box && box.querySelector('input:not([type=hidden]), textarea, button[aria-haspopup]'); }
      if (f && vis(f) && !out.includes(f)) out.push(f);
    }
    return out;
  };
  const firstIn = (scope, rx) => fieldsIn(scope, rx)[0] || null;
  const sectionOf = (rx) => { // the box around a heading like "Education" that holds its entries and its Add button
    for (const hd of document.querySelectorAll('h2, h3, h4, h5, legend, [role=heading], [data-automation-id*="Heading"]')) {
      if (!vis(hd) || !rx.test(wdText(hd))) continue;
      let p = hd;
      for (let i = 0; i < 6 && p.parentElement && p.parentElement !== document.body; i++) {
        p = p.parentElement;
        if (btnIn(p, /^add( another)?$/i) || p.querySelector('input, textarea, button[aria-haspopup]')) return p;
      }
    }
    return null;
  };
  const rowsIn = (sec, rx) => fieldsIn(sec, rx).map((k) => { // the biggest box around each entry's key field
    let p = k;
    while (p.parentElement && p.parentElement !== sec && fieldsIn(p.parentElement, rx).length <= 1) p = p.parentElement;
    return p;
  });
  const ensureRows = async (sec, rx, want, report, what) => {
    let rows = rowsIn(sec, rx);
    for (let g = 0; rows.length < want && g < 4; g++) {
      const add = btnIn(sec, /^add( another)?$/i); if (!add) break;
      tap(add); await sleep(1100); rows = rowsIn(sec, rx);
    }
    if (rows.length < want) report.miss.push(`${what} entry`);
    return rows;
  };
  const put = async (el, v, report, what, kind) => { // any Workday field: text, list button, search prompt
    if (!v) return;
    if (!el) { report.miss.push(what); return; }
    if (edited.has(el) || (el.tagName !== 'BUTTON' && el.value)) return;
    let ok;
    if (el.tagName === 'BUTTON') { ok = !!wdValue(el) || await pickList(el, v, kind); await closePopup(el); }
    else if (el.getAttribute('data-automation-id') === 'searchBox') { ok = !!promptChosen(el) || await pickPrompt(el, v, kind); await closePopup(el); }
    else { setValue(el, v); ok = el.isConnected && !!txt(el.value); }
    if (ok) mark(fieldBox(el), '#3DDC97');
    (ok ? report.done : report.miss).push(what);
  };
  const languageText = v => typeof v === 'string' ? v.trim().toLowerCase() : '';


  const workday = async (h) => {
    const report = { done: [], miss: [] };
    const jobs = h.experience || [];
    let panels = workPanels();
    const occupied = p => [...p.querySelectorAll('input, textarea, select, [aria-pressed=true], [aria-checked=true]')]
      .some(el => edited.has(el) || (el.matches('[type=checkbox], [type=radio]') ? el.checked :
        el.tagName === 'SELECT' ? selected(el) : el.matches('[aria-pressed=true], [aria-checked=true]') || !!el.value));
    // Do not add duplicates to a partly completed history or match entries by index.
    if (panels.some(occupied)) {
      if (jobs.length) report.miss.push('existing work history left unchanged');
    } else {
      for (let guard = 0; panels.length < jobs.length && guard < 6; guard++) {
        const add = addWorkButton(); if (!add) break;
        add.click(); await sleep(1100); panels = workPanels();
      }
      if (panels.length !== jobs.length) report.miss.push(`entry count (page has ${panels.length}, resume has ${jobs.length})`);
      for (let i = 0; i < Math.min(panels.length, jobs.length); i++) {
        const p = panels[i], j = jobs[i], tag = `job ${i + 1}`;
        if (occupied(p)) continue;
        setText(wdField(p, ['jobTitle'], /^job title/i), j.title, report, `${tag} title`);
        setText(wdField(p, ['company'], /^company/i), j.company, report, `${tag} company`);
        const loc = wdField(p, ['location'], /^location/i); if (loc && j.location) setText(loc, j.location, report, `${tag} location`);
        const cur = wdField(p, ['currentlyWorkHere'], /currently work here/i);
        if (cur && cur.type === 'checkbox' && j.current && !cur.checked && !edited.has(cur)) { cur.click(); await sleep(300); }
        await setDate(p, /^from/i, ['formField-startDate'], j.start, report, `${tag} from`);
        if (!j.current) await setDate(p, /^to\b/i, ['formField-endDate'], j.end, report, `${tag} to`);
        const desc = (j.description || (j.bullets || []).map((b) => '• ' + b).join('\n')).slice(0, 2000);
        if (desc) setText(wdField(p, ['description'], /role description|description/i), desc, report, `${tag} description`);
      }
    }
    // Education: school, degree, field of study, GPA and years (Workday often parses the end year as the start year)
    const ed = (h.education || [])[0];
    const edSec = sectionOf(/^education$/i);
    if (ed && edSec) {
      const SCHOOL = /^school or university|^school\b|^university|^institution/i;
      const row = (await ensureRows(edSec, SCHOOL, 1, report, 'education'))[0];
      if (row) {
        await put(firstIn(row, SCHOOL), ed.school, report, 'school', 'school');
        await put(firstIn(row, /^degree/i), ed.degree, report, 'degree', 'degree');
        await put(firstIn(row, /^field of study|^major|^discipline/i), (ed.majors || [])[0], report, 'field of study', 'major');
        const gpa = firstIn(row, /^(overall result|gpa)/i);
        if (gpa && ed.gpa) setText(gpa, ed.gpa, report, 'GPA');
        await setDate(row, /^from/i, ['formField-firstYearAttended'], ed.start && { year: ed.start.year }, report, 'education from');
        await setDate(row, /^to/i, ['formField-lastYearAttended'], ed.end && { year: ed.end.year }, report, 'education to');
      }
    }
    // Languages: one entry per language, the "fluent" box, and every proficiency list
    const langs = h.languages || [];
    const lSec = sectionOf(/^languages?$/i);
    if (langs.length && lSec) {
      const LANG = /^language$/i;
      const rows = await ensureRows(lSec, LANG, langs.length, report, 'languages');
      for (let i = 0; i < Math.min(rows.length, langs.length); i++) {
        const r = rows[i], L = langs[i];
        const lang = firstIn(r, LANG);
        if (!lang || !languageText(L.language)) continue;
        await put(lang, L.language, report, L.language, 'language');
        const current = lang.tagName === 'BUTTON' ? wdValue(lang) :
          lang.getAttribute('data-automation-id') === 'searchBox' ? promptChosen(lang) : lang.value;
        if (!lang.isConnected || languageText(current) !== languageText(L.language)) continue;
        const overall = languageText(L.level);
        const fluent = ['native', 'fluent'].includes(overall);
        if (L.fluent === false && fluent) continue;
        const fl = firstIn(r, /fluent/i);
        if (fl && fl.type === 'checkbox' && L.fluent === true && fluent && /^(i am )?fluent( in this language)?$/i.test(wdQuestion(fl)) && !fl.checked && !edited.has(fl)) { tap(fl); await sleep(300); }
        for (const p of fieldsIn(r, /^(comprehension|overall|reading|speaking|writing|proficiency|level)/i)) {
          if (p.tagName !== 'BUTTON' || edited.has(p) || wdValue(p)) continue;
          const skill = wdQuestion(p).toLowerCase().match(/\b(comprehension|reading|speaking|writing|listening)\b/)?.[1];
          const level = skill ? languageText(L[skill]) : overall;
          if (!level || /^(unknown|unspecified|select one)$/.test(level)) continue;
          const o = (await openList(p)).find(opt => languageText(optText(opt)) === level);
          if (edited.has(p) || wdValue(p)) continue;
          if (o) { tap(o); await sleep(400); }
          await closePopup(p);
          (o && languageText(wdValue(p)) === level ? report.done : report.miss).push(`${L.language} ${wdQuestion(p).toLowerCase()}`);
        }
      }
    }
    // Websites: your site and GitHub, unless they're already there (LinkedIn has its own question)
    const links = h.links || {};
    const wSec = sectionOf(/^websites?$/i);
    if (wSec) {
      const norm = (u) => (u || '').trim().replace(/^https?:\/\/(www\.)?/i, '').replace(/\/+$/, '').toLowerCase();
      const have = new Set(fieldsIn(wSec, /^url/i).map((u) => norm(u.value)));
      for (const u of [links.website, links.github].filter((x) => x && !have.has(norm(x)))) {
        let box = fieldsIn(wSec, /^url/i).find((x) => !x.value);
        if (!box) { const add = btnIn(wSec, /^add( another)?$/i); if (!add) break; tap(add); await sleep(1000); box = fieldsIn(wSec, /^url/i).find((x) => !x.value); }
        if (box) setText(box, u, report, 'website ' + norm(u)); else report.miss.push('website ' + norm(u));
      }
    }
    return report;
  };

  // ---------- "Draft from my stories" under each essay question ----------
  const ESSAYISH = /\b(why|describe|tell us|explain|what|how|share|example|interest\w*|motivat\w*|challenge|project|cover letter|anything else|additional|yourself)\b/i;
  const NOT_ESSAY = /^(role |job )?description$|^(street )?address|^comments?$|^notes?$/i;
  const essayLabel = (el) => txt(isWD ? wdQuestion(el) : labelFor(el)).replace(/[*✱]/g, '').trim();
  const isEssay = (el) => { const l = essayLabel(el); return vis(el) && !!l && !NOT_ESSAY.test(l) && (ESSAYISH.test(l) || l.length > 40); };
  const limits = (el, label) => { // "in 150 words", "150-200 words", "max 1000 characters", or the box's maxlength
    const w = label.match(/(?:\d{2,4}\s*(?:-|–|to)\s*)?(\d{2,4})\s*words?\b/i);
    const ch = label.match(/(\d{3,5})\s*char/i);
    const chars = el.maxLength > 0 ? el.maxLength : ch ? +ch[1] : 0;
    return { words: w ? +w[1] : chars ? Math.max(30, Math.floor(chars / 6.5)) : 150, chars };
  };
  const writeAnswer = (el, text) => {
    const value = el.tagName === 'TEXTAREA' ? text.replace(/\r\n?/g, '\n') : text.replace(/\s*[\r\n]+\s*/g, ' ');
    const label = essayLabel(el);
    const cap = label.match(/\b(?:max(?:imum)?(?: of)?\s*)?([\d,]+)\s*char(?:acter)?s?\b/i);
    const tooLong = cap && !/(minimum|at least|min\.?)\s*$/i.test(label.slice(0, cap.index)) &&
      value.length > Number(cap[1].replace(/,/g, ''));
    if (tooLong || (el.maxLength >= 0 && value.length > el.maxLength)) return false;
    const before = el.value;
    setValue(el, value);
    if (el.value === value) return true;
    setValue(el, before);
    return false;
  };
  const putEssay = async (el, text) => {
    const before = el?.value;
    if (!el || !el.isConnected || !text || el.disabled || el.readOnly || !writeAnswer(el, text)) {
      if (el) mark(el, '#F5B342');
      return false;
    }
    const expected = el.value;
    await sleep(100);
    if (!el.isConnected || el.value !== expected) {
      if (el.isConnected && !edited.has(el)) setValue(el, before);
      mark(el, '#F5B342');
      return false;
    }
    mark(el, '#3DDC97');
    return true;
  };
  const BTN = '✎ Draft from my stories';
  const essayButtons = () => {
    let n = 0;
    for (const el of document.querySelectorAll('textarea')) {
      if (el.dataset.automaEssay || !isEssay(el)) continue;
      el.dataset.automaEssay = String(++n + Date.now());
      const b = document.createElement('button');
      b.type = 'button'; b.textContent = BTN; b.title = 'Automa: write an answer from your resume, projects and story bank';
      b.style.cssText = 'display:inline-block;margin:6px 0;padding:5px 10px;border:1px solid #8B7CFF;border-radius:6px;background:#F3F1FF;color:#4B3FD1;font:600 12px system-ui,sans-serif;cursor:pointer';
      b.addEventListener('click', async (e) => {
        e.preventDefault(); e.stopPropagation();
        if (el.value.trim() && !confirm('Replace what is in this box with a new draft?')) return;
        const before = el.value;
        b.disabled = true; b.textContent = 'Drafting…';
        const label = essayLabel(el);
        const r = await Promise.race([ // never stuck on "Drafting…": the laptop or the extension may not answer
          chrome.runtime.sendMessage({ action: 'draftEssay', question: label, word_limit: limits(el, label).words, page: job() }),
          new Promise((res) => setTimeout(() => res({ error: 'No answer in 4 minutes. Is the laptop awake?' }), 240000)),
        ]).catch((er) => ({ error: /context invalidated/i.test(er.message) ? 'Automa was reloaded: refresh this page' : er.message }));
        b.disabled = false;
        if (!r || r.error || !r.draft) { b.textContent = '⚠ ' + ((r && r.error) || 'No draft') + ' · try again'; return; }
        b.textContent = el.value === before && await putEssay(el, r.draft) ? BTN : 'Check field changes or shorten the draft. Try again.';
      });
      el.insertAdjacentElement('afterend', b);
    }
    return n;
  };
  const essayList = () => { essayButtons(); return [...document.querySelectorAll('textarea[data-automa-essay]')]
    .filter((el) => vis(el) && !el.value.trim()).map((el) => { const label = essayLabel(el); return { id: el.dataset.automaEssay, label, words: limits(el, label).words }; }); };

  const job = () => ({ url: location.href, page_title: txt(document.title).slice(0, 300),
    title: txt((document.querySelector('h1') || {}).innerText || document.title).slice(0, 160),
    company: txt((document.querySelector('meta[property="og:site_name"]') || {}).content || ''),
    description: txt((document.querySelector('main') || document.body).innerText).slice(0, 20000) });

  // Only references and prompts leave this audit. Never send typed values or filenames.
  const attempted = new WeakSet();
  // Keep a stable page identity across conditional changes. Never persist URLs or query tokens.
  const stepKey = () => {
    const step = document.querySelector('[aria-current="step"],[data-automation-id="progressBarActiveStep"]');
    const url = new URL(location.href);
    const part = url.searchParams.get('step') || url.searchParams.get('page') || '';
    const heading = step || [...document.querySelectorAll('h1,h2,[role=heading]')].find(vis);
    const key = [location.origin, location.pathname, part, txt(heading?.innerText)].join('|');
    let hash = 2166136261;
    for (const ch of key) hash = Math.imul(hash ^ ch.charCodeAt(0), 16777619);
    return 'page_' + (hash >>> 0).toString(36);
  };
  const audit = () => {
    const issues = [];
    let total = 0, complete = 0;
    const add = (el, kind, label) => {
      if (!el.dataset.automa) el.dataset.automa = String(++n);
      issues.push({ ref: el.dataset.automa, kind, label: txt(label).slice(0, 140) || 'Unlabelled field' });
    };
    for (const f of scan()) {
      const el = document.querySelector('[data-automa="' + CSS.escape(f.ref) + '"]');
      if (!el || el.matches(':disabled,[aria-disabled=true]') || el.closest('[hidden],[aria-hidden=true]') ||
          (f.type !== 'file' && !vis(el)) || /one-time-code/.test(el.autocomplete || '')) continue;
      const group = [...document.querySelectorAll('[data-automa-opt="' + CSS.escape(f.ref) + '"]')];
      const required = el.required || el.closest('[aria-required=true]') || /\*\s*$/.test(f.label) ||
        group.some(g => g.required && !g.disabled);
      const choice = f.tag === 'select' || f.role === 'combobox' || group.length;
      const picked = f.role === 'combobox' && chosen(el);
      const changed = [el, ...group].some(control => manualChoices.has(control) &&
        manualChoices.get(control) !== choiceState(control));
      const invalid = changed || el.getAttribute('aria-invalid') === 'true' || (!picked && el.validity?.valid === false) ||
        group.some(g => g.validity?.valueMissing);
      const present = picked || (f.type === 'file' ? !!el.files?.length : group.length ?
        group.some(isChosen) :
        !!txt(f.value) && !(choice && /^(select( one| an option)?|choose( one)?|--|please select)[. …]*$/i.test(txt(f.value))));
      const sensitive = /sponsor|work authori[sz]|authori[sz]ed to work|citizenship|relocat|eligib.*work/i.test(f.label);
      const manual = edited.has(el) || group.some(g => edited.has(g));
      if (!required && !invalid && !present && !attempted.has(el) && !sensitive) continue;
      total++;
      if (present && !invalid && (!sensitive || manual)) { complete++; continue; }
      add(el, changed ? 'failed' : f.type === 'file' ? 'documents' : sensitive ? 'consent' :
        attempted.has(el) || (invalid && present) ? 'failed' : choice ? 'selection' : 'missing', f.label);
    }
    for (const [selector, kind, label] of [
      ['input[type=password]', 'login', 'Sign in on the site'],
      ['input[autocomplete=one-time-code]', 'verification', 'Enter the verification code'],
      ['iframe[src*="captcha" i],iframe[src*="challenges.cloudflare.com"]', 'captcha', 'Check site verification'],
      ['iframe[src*="greenhouse.io"],iframe[src*="lever.co"],iframe[src*="ashbyhq"],iframe[src*="icims"],iframe[src*="myworkdayjobs"]', 'embedded', 'Open the embedded application'],
    ]) {
      const el = [...document.querySelectorAll(selector)].find(vis);
      if (el) add(el, kind, label);
    }
    if (!total && !issues.length) {
      const frame = [...document.querySelectorAll('iframe')].find(el => vis(el) && el.offsetHeight > 200 && el.offsetWidth > 200);
      if (frame) add(frame, 'embedded', 'Inspect the embedded form manually');
    }
    return { step: stepKey(), total, complete, issues };
  };

  // Outline without clicking, focusing, or changing an answer.
  const guide = (index, scroll) => {
    const report = audit();
    let style = document.getElementById('automa-guide-style');
    if (!style) {
      style = document.createElement('style');
      style.id = 'automa-guide-style';
      style.textContent = '[data-automa-help]{outline:2px solid #e5484d!important;outline-offset:2px!important}' +
        '[data-automa-help="consent"]{outline-color:#f59e0b!important}' +
        '[data-automa-current]{box-shadow:0 0 0 6px #3984ff55!important}';
      document.head.append(style);
    }
    document.querySelectorAll('[data-automa-help]').forEach(el => {
      delete el.dataset.automaHelp; delete el.dataset.automaCurrent;
    });
    const count = report.issues.length;
    report.index = count ? ((index % count) + count) % count : 0;
    report.issues.forEach((issue, i) => {
      const el = document.querySelector('[data-automa="' + CSS.escape(issue.ref) + '"]');
      if (!el) return;
      const target = vis(el) ? el : el.labels?.[0] || el.parentElement;
      if (!target) return;
      target.dataset.automaHelp = issue.kind;
      if (i === report.index) {
        target.dataset.automaCurrent = 'true';
        if (scroll) target.scrollIntoView({ block: 'center', behavior: 'smooth' });
      }
    });
    return report;
  };

  chrome.runtime.onMessage.addListener((m, _sender, reply) => {
    if (m.cmd === 'scan') { (isWD ? loadOptions() : Promise.resolve()).catch(() => {}).then(() => reply({ fields: scan(), url: location.href })); return true; }
    else if (m.cmd === 'guide') reply(guide(m.index || 0, m.scroll !== false));
    else if (m.cmd === 'audit') reply(audit());
    else if (m.cmd === 'fill') {
      for (const el of document.querySelectorAll('[data-automa]')) {
        if (txt(m.values[el.dataset.automa])) attempted.add(el);
      }
      fill(m.values, m.kinds).then(reply); return true;
    }
    else if (m.cmd === 'resumeTargets') reply({ count: resumeCandidates().length });
    else if (m.cmd === 'attach') reply(attach(m.b64, m.name));
    else if (m.cmd === 'job') reply(job());
    else if (m.cmd === 'closed') { // "No longer accepting applications" / LinkedIn's "Not currently accepting applications"
      const t = (document.body ? document.body.innerText : '').slice(0, 6000);
      reply({ closed: /\b(no longer|not currently|not) accepting (applications|candidates)\b|position has been filled|this (job|position|posting) (is|has) (now )?(closed|expired|been filled)|\bjob (is )?closed\b|application deadline has passed/i.test(t)
        // a taken-down posting: Greenhouse "Not found" / "The job you are looking for is no longer open", 404 pages
        || /\b(job|page|posting|position) (was )?not found\b|the (job|page|position|posting) you('re| are) looking for/i.test(t)
        || /^\s*(404\b[^\n]*\n?\s*)?not found\b/i.test(t) });
    }
    else if (m.cmd === 'essayButtons') reply({ n: essayButtons() });
    else if (m.cmd === 'essayList') reply({ items: essayList(), page: job() });
    else if (m.cmd === 'setEssay') {
      const el = document.querySelector(`textarea[data-automa-essay="${m.id}"]`);
      if (!el || edited.has(el) || el.value) return reply({ ok: false });
      putEssay(el, m.text).then(ok => reply({ ok }), () => reply({ ok: false }));
      return true;
    }
    else if (m.cmd === 'hasWorkday') reply({ ok: workPanels().length > 0 || !!addWorkButton() || !!sectionOf(/^(work experience|education|languages?|websites?)$/i) });
    else if (m.cmd === 'workday') { workday(m.history).then(reply, (e) => reply({ done: [], miss: ['error: ' + e.message] })); return true; }
  });
})();
