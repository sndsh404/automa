import { ComponentRef, useEffect, useRef, useState } from 'react';
import { ActivityIndicator, Alert, BackHandler, Pressable, StyleSheet, Text, View } from 'react-native';
import { WebView } from 'react-native-webview';
import type { WebViewMessageEvent, WebViewNavigation } from 'react-native-webview/lib/WebViewTypes';
import { issueAction } from '../actions';
import { api, authHeader, serverUrl, type StepReport } from '../api';
import { c } from '../theme';

export type BrowseTarget = { url: string; jobId?: string; company?: string; role?: string; guided?: boolean };

// A normal Chrome user agent: some logins (Google SSO on Handshake) refuse in-app browsers otherwise.
const UA = 'Mozilla/5.0 (Linux; Android 14; CPH2611) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36';

/** Stands in for Chrome's extension messaging, so the extension's own page script (extension/content.js, served by
 *  the laptop) runs here unchanged: same fill, Workday sections and dropdowns, essay buttons as on the desktop. */
const BRIDGE = `
(function () {
  if (window.__automaBridge) return;
  const post = (m) => window.ReactNativeWebView.postMessage(JSON.stringify(m));
  let listener = null, seq = 0;
  const waits = {};
  window.chrome = window.chrome || {};
  window.chrome.runtime = {
    onMessage: { addListener: (fn) => { listener = fn; } },
    sendMessage: (msg) => new Promise((res) => { const id = ++seq; waits[id] = res; post({ type: 'ask', id, msg }); }),
  };
  window.__automaBridge = {
    call: (id, m) => {
      let done = false;
      const reply = (r) => { if (!done) { done = true; post({ type: 'reply', id, r: r === undefined ? null : r }); } };
      if (!listener) return reply({ error: 'page script not loaded' });
      try { if (listener(m, {}, reply) !== true) reply(); } catch (e) { reply({ error: e.message }); }
    },
    answer: (id, r) => { const f = waits[id]; delete waits[id]; if (f) f(r); },
    // a form inside an iframe (Greenhouse / Lever / Ashby / Workday embeds) can't be reached from here: open it
    frame: () => { const f = document.querySelector('iframe[src*="greenhouse.io"], iframe[src*="lever.co"], iframe[src*="ashbyhq.com"], iframe[src*="myworkdayjobs"]'); return f ? f.src : ''; },
  };
})();
`;

function blobToBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).split(',')[1] ?? '');
    r.onerror = reject;
    r.readAsDataURL(blob);
  });
}

/** In-app browser for the steps the server can't do: Workday / iCIMS logins, Handshake, LinkedIn Easy Apply,
 *  CAPTCHAs. "Fill" answers every field it knows from your memory, you check and tap the site's own Submit. */
export default function BrowserScreen({ target, onClose }: { target: BrowseTarget; onClose: () => void }) {
  const web = useRef<ComponentRef<typeof WebView>>(null);
  const [page, setPage] = useState({ url: target.url, title: '', canBack: false });
  const [busy, setBusy] = useState('');
  const [msg, setMsg] = useState(target.jobId ? 'Log in if asked, open the application form, then tap Fill.' : 'Open a job, then tap "Add job".');
  const [watch, setWatch] = useState(!!target.guided);
  const [loaded, setLoaded] = useState(false);
  const [ready, setReady] = useState(false);
  const lastReport = useRef('');
  const lastStep = useRef('');
  const checking = useRef(false);
  const generation = useRef(0);
  const [guide, setGuide] = useState<(StepReport & { index: number }) | null>(null);
  const [frameUrl, setFrameUrl] = useState('');

  useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      if (page.canBack) web.current?.goBack();
      else onClose();
      return true;
    });
    return () => sub.remove();
  }, [page.canBack, onClose]);

  // the extension's page script, fetched once from the laptop (so fixes to it need no app update)
  const script = useRef('');
  const calls = useRef<Record<number, (r: any) => void>>({});
  const seq = useRef(0);
  useEffect(() => {
    fetch(`${serverUrl()}/ext/content.js`, { headers: authHeader() })
      .then((r) => (r.ok ? r.text() : Promise.reject(new Error(`Laptop server said ${r.status}`))))
      .then((t) => { script.current = t; setReady(true); })
      .catch((e) => setMsg(`Couldn't load the fill script: ${e.message}. Is the laptop on?`));
  }, []);

  const fail = (e: Error) => { setBusy(''); setMsg(e.message); };
  /** One command to the page script (scan, fill, attach, job, workday ...), like the extension's send(). */
  const ext = (m: Record<string, unknown>, ms = 120000): Promise<any> => {
    if (!script.current) return Promise.reject(new Error('The fill script is still loading from the laptop. Try again in a moment.'));
    const id = ++seq.current;
    const js = `${BRIDGE}\nif (!window.__automaExt) {\n${script.current}\n}\nwindow.__automaBridge.call(${id}, ${JSON.stringify(m)});\ntrue;`;
    return new Promise((resolve, reject) => {
      const t = setTimeout(() => { delete calls.current[id]; reject(new Error('The page did not answer. Reload it (↻) and try again.')); }, ms);
      calls.current[id] = (r) => { clearTimeout(t); resolve(r); };
      web.current?.injectJavaScript(js);
    });
  };
  const frameSrc = (): Promise<string> => new Promise((resolve) => {
    const id = ++seq.current;
    calls.current[id] = (r) => resolve(r || '');
    web.current?.injectJavaScript(`${BRIDGE}\nwindow.ReactNativeWebView.postMessage(JSON.stringify({ type: 'reply', id: ${id}, r: window.__automaBridge.frame() }));\ntrue;`);
    setTimeout(() => resolve(''), 3000);
  });

  const onMessage = (e: WebViewMessageEvent) => {
    const m = JSON.parse(e.nativeEvent.data);
    if (m.type === 'reply') {
      const f = calls.current[m.id];
      delete calls.current[m.id];
      f?.(m.r);
    } else if (m.type === 'ask' && m.msg?.action === 'draftEssay') { // an essay box's "Draft from my stories" button
      const page = m.msg.page || {};
      api.essayDraft({ question: m.msg.question, word_limit: m.msg.word_limit || 150, job_id: target.jobId ?? '',
        company: target.company || page.company || '', title: page.title || '',
        posting: target.jobId ? '' : (page.description || '').slice(0, 6000) })
        .then((r) => r, (er: Error) => ({ error: er.message }))
        .then((r) => web.current?.injectJavaScript(`window.__automaBridge && window.__automaBridge.answer(${m.id}, ${JSON.stringify(r)});\ntrue;`));
    }
  };

  const recheck = async (index = 0, automatic = false) => {
    const version = generation.current;
    const scroll = !automatic || !lastStep.current;
    const r = await ext({ cmd: 'guide', index, scroll }, 6000);
    if (version !== generation.current) return null;
    if (!Array.isArray(r?.issues) || !Number.isInteger(r.index) ||
        !r.issues.every((issue: unknown) => issue && typeof issue === 'object' &&
          'label' in issue && typeof issue.label === 'string' && 'kind' in issue && typeof issue.kind === 'string' &&
          Object.hasOwn(issueAction, issue.kind))) throw new Error('Cannot inspect this page. Review it manually.');
    const report = { total: r.total, complete: r.complete,
      issues: r.issues.map(({ kind, label }: { kind: string; label: string }) => ({ kind, label })) };
    const key = JSON.stringify([r.step, report]);
    if (!automatic || key !== lastReport.current) {
      setGuide({ ...report, index: r.index });
      if (target.jobId && key !== lastReport.current && (report.total || report.issues.length)) {
        await api.assistance(target.jobId, r.step, report);
      }
      if (version !== generation.current) return null;
      lastReport.current = key;
      if (report.issues.length || report.total) lastStep.current = r.step;
    }
    if (!automatic) setWatch(true);
    return report;
  };
  const jump = (index: number) => {
    if (busy) return;
    setBusy('check');
    recheck(index).then(r => {
      setBusy('');
      if (!r) return;
      setMsg(r.issues.length ? 'Review the highlighted items.' : r.total ?
        'No issues detected on this page. Check the site before submitting.' : 'No fields detected. Review the site manually.');
    }).catch(fail);
  };

  // Recheck the rendered controls without moving the user's scroll position or filling again.
  const tick = useRef(async () => {});
  useEffect(() => {
    tick.current = async () => {
      if (checking.current || busy || !loaded || !ready || !watch) return;
      checking.current = true;
      try {
        await recheck(guide?.index ?? 0, true);
      } catch {
        setMsg('Automatic check interrupted. Tap Recheck to retry.');
      } finally {
        checking.current = false;
      }
    };
  });
  useEffect(() => {
    if (!loaded || !ready || !watch) return;
    const first = setTimeout(() => tick.current(), 500);
    const timer = setInterval(() => tick.current(), 2500);
    return () => { clearTimeout(first); clearInterval(timer); };
  }, [loaded, ready, watch]);

  // Same steps as the extension's Fill: Workday's resume sections first (jobs, education, languages,
  // websites), then every field from your saved answers, then a draft button under each essay box.
  const fillPage = async () => {
    setBusy('fill');
    try {
      const parts: string[] = [];
      const wd = await ext({ cmd: 'hasWorkday' });
      if (wd?.ok) {
        const history = await api.history();
        const sect = await ext({ cmd: 'workday', history }, 240000);
        if (sect?.done?.length) parts.push(`Filled ${sect.done.length} resume field(s): jobs, education, languages, websites.`);
        if (sect?.miss?.length) parts.push(`Do these by hand: ${sect.miss.join(', ')}.`);
      }
      const page = await ext({ cmd: 'scan' });
      if (!page?.fields?.length) {
        const f = await frameSrc();
        setFrameUrl(f);
        await recheck();
        throw new Error(f ? 'The form is inside a box on this page. Tap "Open form".' : 'No form fields on this page yet. Open the application form, then Fill again.');
      }
      const r = await api.autofillResolve({ job_id: target.jobId ?? '', company: target.company ?? '', fields: page.fields });
      const done = await ext({ cmd: 'fill', values: r.values, kinds: r.kinds ?? {} }, 240000);
      await ext({ cmd: 'essayButtons' }).catch(() => null);
      await recheck();
      parts.unshift(`Filled ${done?.filled ?? 0}.${done?.blank ? ` ${done.blank} need you (yellow).` : ''}`);
      if (r.warning) parts.unshift(`⚠ ${r.warning}`);
      parts.push("Check, then tap the site's Next/Submit.");
      setBusy(''); setMsg(parts.join(' '));
    } catch (e) { fail(e as Error); }
  };

  const saveAnswers = async () => {
    setBusy('save');
    try {
      const page = await ext({ cmd: 'scan' });
      const r = await api.autofillRemember({ job_id: target.jobId ?? '', company: target.company ?? '', fields: page?.fields ?? [] });
      setBusy(''); setMsg(`Saved ${r.saved} new answer(s) to memory.`);
    } catch (e) { fail(e as Error); }
  };

  const addThisJob = async () => {
    setBusy('add');
    try {
      const p = await ext({ cmd: 'job' });
      const r = await api.addJob(p.url, p.title, p.company, p.description, p.page_title);
      setBusy(''); setMsg(`Added ${r.company || r.title}. Tailoring your resume for it now.`);
    } catch (e) { fail(e as Error); }
  };

  const attachResume = async () => {
    setBusy('resume');
    try {
      const path = target.jobId ? `/applications/${encodeURIComponent(target.jobId)}/resume` : '/resume/master';
      let res = await fetch(`${serverUrl()}${path}`, { headers: authHeader() });
      if (!res.ok && target.jobId) res = await fetch(`${serverUrl()}/resume/master`, { headers: authHeader() });
      if (!res.ok) throw new Error('No resume PDF on the laptop yet');
      const name = res.headers.get('content-disposition')?.match(/filename="?([^";]+)/)?.[1] ?? 'resume.pdf';
      const r = await ext({ cmd: 'attach', b64: await blobToBase64(await res.blob()), name });
      if (r?.ok) await recheck();
      setBusy(''); setMsg(r?.ok ? 'Resume attached. Check the file name on the page.' : (r?.error || 'Check the resume field and attach manually.'));
    } catch (e) { fail(e as Error); }
  };

  const applied = () =>
    Alert.alert('Mark as submitted?', 'Only after the site confirmed your application.', [
      { text: 'Not yet', style: 'cancel' },
      { text: 'Yes, submitted', onPress: () => api.setStatus(target.jobId!, 'submitted').then(onClose).catch(fail) },
    ]);

  return (
    <View style={{ flex: 1 }}>
      <View style={s.top}>
        <Pressable onPress={onClose} hitSlop={10}><Text style={s.close}>✕</Text></Pressable>
        <View style={{ flex: 1 }}>
          <Text style={s.title} numberOfLines={1}>{[target.company, target.role].filter(Boolean).join(' / ') || page.title || 'Loading…'}</Text>
          <Text style={s.url} numberOfLines={1}>{page.url}</Text>
        </View>
        <Pressable onPress={() => web.current?.reload()} hitSlop={10}><Text style={s.close}>↻</Text></Pressable>
      </View>
      <WebView
        ref={web}
        source={{ uri: target.url }}
        userAgent={UA}
        onMessage={onMessage}
        onLoadStart={() => {
          generation.current++;
          lastStep.current = '';
          lastReport.current = '';
          setLoaded(false);
          setFrameUrl('');
          setGuide(null);
        }}
        onLoadEnd={() => setLoaded(true)}
        onNavigationStateChange={(n: WebViewNavigation) => setPage({ url: n.url, title: n.title, canBack: n.canGoBack })}
        sharedCookiesEnabled
        thirdPartyCookiesEnabled
        setSupportMultipleWindows={false}
        startInLoadingState
        renderLoading={() => <ActivityIndicator style={StyleSheet.absoluteFill} color={c.accent} />}
        style={{ backgroundColor: '#fff' }}
      />
      <View style={s.bar}>
        {guide && guide.issues[guide.index] && (
          <Text style={s.title} numberOfLines={3}>
            {guide.index + 1}/{guide.issues.length} | {issueAction[guide.issues[guide.index].kind] ?? 'Review'} - {guide.issues[guide.index].label}
          </Text>
        )}
        <View style={s.row}>
          {guide && guide.issues.length > 1 && <>
            <Btn label="Previous" onPress={() => jump(guide.index - 1)} />
            <Btn label="Next issue" onPress={() => jump(guide.index + 1)} />
          </>}
          <Btn label="Recheck" onPress={() => jump(0)} />
        </View>
        <Text style={s.msg} numberOfLines={3}>{busy ? 'Working…' : msg}</Text>
        <View style={s.row}>
          {!!frameUrl && <Btn label="Open form" onPress={() => { setFrameUrl(''); web.current?.injectJavaScript(`location.href = ${JSON.stringify(frameUrl)};\ntrue;`); }} />}
          <Btn label="Fill" primary onPress={fillPage} />
          <Btn label="Resume" onPress={attachResume} />
          <Btn label="Save answers" onPress={saveAnswers} />
          {target.jobId
            ? <Btn label="I applied" onPress={applied} />
            : <Btn label="Add job" primary onPress={addThisJob} />}
        </View>
      </View>
    </View>
  );
}

const Btn = ({ label, onPress, primary }: { label: string; onPress: () => void; primary?: boolean }) => (
  <Pressable style={[s.btn, primary && s.btnPrimary]} onPress={onPress}>
    <Text style={[s.btnText, primary && { color: '#0B0E13' }]}>{label}</Text>
  </Pressable>
);

const s = StyleSheet.create({
  top: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 14, paddingVertical: 8, borderBottomWidth: 1, borderColor: c.border },
  close: { color: c.text, fontSize: 20, fontWeight: '600' },
  title: { color: c.text, fontSize: 14, fontWeight: '600' },
  url: { color: c.dim, fontSize: 11 },
  bar: { padding: 10, gap: 8, borderTopWidth: 1, borderColor: c.border, backgroundColor: c.card },
  msg: { color: c.dim, fontSize: 12 },
  row: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  btn: { borderWidth: 1, borderColor: c.border, borderRadius: 10, paddingHorizontal: 12, paddingVertical: 9 },
  btnPrimary: { backgroundColor: c.accent, borderColor: c.accent },
  btnText: { color: c.accent, fontWeight: '700', fontSize: 13 },
});
