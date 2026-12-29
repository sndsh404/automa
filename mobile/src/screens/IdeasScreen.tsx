import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator, FlatList, KeyboardAvoidingView, Modal, Platform, Pressable, RefreshControl, ScrollView,
  Linking, StyleSheet, Text, TextInput, View,
} from 'react-native';
import { api, Critique, Idea, IdeaJob, IdeaKind } from '../api';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { c, radius } from '../theme';
import Aurora from '../Aurora';

const KINDS: { key: IdeaKind | ''; label: string }[] = [
  { key: 'learn', label: 'Learn' }, { key: 'research', label: 'Research' }, { key: 'github', label: 'GitHub' },
  { key: 'hackathon', label: 'Hackathons' },
  { key: 'startup', label: 'Startups' }, { key: '', label: 'All' },
];
const VIEWS = [
  { key: 'all', label: 'Ranked' }, { key: 'new', label: '✨ New' }, { key: 'saved', label: 'Saved' }, { key: 'doing', label: 'In progress' },
  { key: 'done', label: 'Done' }, { key: 'hidden', label: 'Hidden' },
] as const;
const KIND_LABEL: Record<IdeaKind, string> = {
  startup: 'Startup', hackathon: 'Hackathon', github: 'GitHub', learn: 'Learn', research: 'Research',
};
const SOURCE_LABEL: Record<Idea['source'], string> = { curated: 'researched', generated: 'model draft', you: 'your idea' };
const SECTIONS: [keyof Idea, string][] = [
  ['problem', 'Problem'], ['why_now', 'Why now'], ['edge', 'Your edge'], ['first_step', 'First step'],
  ['competition', 'Competition'], ['risks', 'Risks'], ['f1_note', 'F-1'],
];
// courses and skills reuse the same fields under their own names
const LEARN_SECTIONS: [keyof Idea, string][] = [
  ['f1_note', 'Time'], ['problem', 'Why it matters'], ['why_now', 'Who asks for it'], ['edge', 'You already have'],
  ['first_step', 'Start here'], ['competition', 'More resources'], ['risks', 'Watch out'],
];
// papers: each pairs with a GitHub release (stars) or a startup (funding), tagged pair:github / pair:startup
const RESEARCH_SECTIONS: [keyof Idea, string][] = [
  ['f1_note', 'Venue & deadline'], ['problem', 'Question & hypothesis'], ['why_now', 'Gap in recent work'],
  ['edge', 'You already have'], ['first_step', 'First experiment'], ['competition', 'Closest prior work'],
  ['risks', 'Reviewer objections & ethics'],
];
const sectionsFor = (k: IdeaKind) => (k === 'learn' ? LEARN_SECTIONS : k === 'research' ? RESEARCH_SECTIONS : SECTIONS);
const doingWord = (k: IdeaKind) => (k === 'learn' ? 'Learning' : k === 'research' ? 'Writing' : 'Building');

type Act = { label: string; run: 'rework' | 'doing' | 'hidden' };
/** The critic's verdict as a button: improve it, start it, or let it go. */
const actFor = (i: Idea): Act | null => {
  const v = i.critique?.verdict;
  if (!v || i.status === 'hidden') return null;
  if (v === 'REFINE') return { label: '↻ Refine it with the critique', run: 'rework' };
  if (v === 'PIVOT') return { label: '↻ Pivot it with the critique', run: 'rework' };
  if (v === 'TWEAK') return { label: '↻ Apply the judges’ tweak', run: 'rework' };
  if (i.status === 'doing' || i.status === 'done') return null;
  if (v === 'TEST') return { label: '▶ Run the riskiest test', run: 'doing' };
  if (v === 'PURSUE' || v === 'BUILD') return { label: `▶ Start ${i.kind === 'research' ? 'writing' : 'building'}`, run: 'doing' };
  return { label: '✕ Drop it', run: 'hidden' };
};
const SUGGESTABLE: IdeaKind[] = ['research', 'startup', 'hackathon', 'github', 'learn'];
const fresh = (i: Idea) => i.source === 'generated' && !!i.first_seen && Date.now() / 1000 - i.first_seen < 3 * 86400;

const scoreStyle = (s: number) => (s >= 80 ? { fg: c.good, bg: c.goodSoft } : s >= 65 ? { fg: c.warn, bg: c.warnSoft }
  : { fg: c.dim, bg: c.cardHi });

/** Courses and skills, GitHub projects, hackathon builds and startup ideas, ranked on a rubric for you. */
export default function IdeasScreen({ onClose }: { onClose: () => void }) {
  const insets = useSafeAreaInsets(); // status bar / notch: the modal draws under it
  const [kind, setKind] = useState<IdeaKind | ''>('learn');
  const [view, setView] = useState<(typeof VIEWS)[number]['key']>('all');
  const [q, setQ] = useState('');
  const [items, setItems] = useState<Idea[]>([]);
  const [model, setModel] = useState('');
  const [loading, setLoading] = useState(true);
  const [open, setOpen] = useState<string | null>(null);
  const [msg, setMsg] = useState('');
  const [adding, setAdding] = useState(false);
  const [jobs, setJobs] = useState<Record<string, IdeaJob>>({});
  const running = Object.values(jobs).some((j) => j.state === 'running');

  const load = useCallback(async () => {
    try {
      const r = await api.ideas(kind, view, q);
      setItems(r.items);
      setModel(r.llm);
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [kind, view, q]);
  useEffect(() => {
    const t = setTimeout(load, q ? 350 : 0);
    return () => clearTimeout(t);
  }, [load, q]);

  // the local model takes minutes: watch its jobs, and reload the list when one finishes
  const seen = useRef<Record<string, IdeaJob>>({});
  const poll = useCallback(async () => {
    let j: Record<string, IdeaJob>;
    try {
      j = await api.ideaJobs();
    } catch {
      return; // the server may be restarting: try again on the next tick
    }
    const prev = seen.current;
    const finished = Object.keys(j).filter((k) => prev[k]?.state === 'running' && j[k].state !== 'running');
    seen.current = j;
    setJobs(j);
    if (finished.length) {
      const f = j[finished[0]];
      setMsg(f.state === 'failed' ? `The model couldn't finish: ${f.error || 'unknown error'}`
        : f.new_title ? `New version saved: “${f.new_title}” (the old one is under Hidden)`
          : `Added ${f.added ?? 0} new idea${f.added === 1 ? '' : 's'}, each reviewed by the critic. They're under ✨ New.`);
      load();
    }
  }, [load]);
  useEffect(() => {
    const first = setTimeout(poll, 0);
    const t = setInterval(poll, running ? 6000 : 30000);
    return () => { clearTimeout(first); clearInterval(t); };
  }, [poll, running]);

  const mark = async (i: Idea, status: Idea['status']) => {
    const leaves = (view === 'all' && status === 'hidden') || (view !== 'all' && status !== view);
    setItems((l) => (leaves ? l.filter((x) => x.id !== i.id) : l.map((x) => (x.id === i.id ? { ...x, status } : x))));
    await api.ideaStatus(i.id, status).catch((e) => setMsg(e.message));
  };
  const rescore = async (i: Idea, key: string, value: number) => {
    try {
      const r = await api.ideaScores(i.id, { [key]: value });
      setItems((l) => l.map((x) => (x.id === i.id ? {
        ...x, scores: r.scores, score: r.score,
        rubric: x.rubric.map((d) => ({ ...d, value: r.scores[d.key] })),
      } : x)));
    } catch (e) {
      setMsg((e as Error).message);
    }
  };
  const runCritic = async (i: Idea) => {
    setMsg(`Running the critic on “${i.title}” with ${model}: evidence lookup, then the verdict (a minute or two)…`);
    try {
      await api.critiqueIdea(i.id);
      setTimeout(load, 90000);
    } catch (e) {
      setMsg((e as Error).message);
    }
  };
  const draftMore = async () => {
    const k = (kind || 'research') as IdeaKind;
    setMsg('');
    try {
      await api.generateIdeas(k, 5);
      seen.current = { ...seen.current, [k]: { state: 'running', step: 'queued', at: 0 } };
      setJobs(seen.current);
    } catch (e) {
      setMsg((e as Error).message);
    }
  };
  const act = async (i: Idea, a: Act) => {
    if (a.run !== 'rework') return mark(i, a.run);
    try {
      await api.reworkIdea(i.id);
      seen.current = { ...seen.current, [i.id]: { state: 'running', step: 'queued', at: 0 } };
      setJobs(seen.current);
    } catch (e) {
      setMsg((e as Error).message);
    }
  };
  const draftKind = (kind || 'research') as IdeaKind;
  const draftJob = jobs[draftKind];
  const busy = Object.entries(jobs).filter(([, j]) => j.state === 'running');

  return (
    <Modal visible animationType="slide" onRequestClose={onClose}>
      <View style={{ flex: 1, backgroundColor: c.bg }}>
        <Aurora />
        <View style={[s.head, { paddingTop: insets.top + 12 }]}>
          <View style={{ flex: 1 }}>
            <Text style={s.h}>Ideas</Text>
            <Text style={s.fine}>Courses and skills, GitHub projects, hackathon builds, startups · best for you first</Text>
          </View>
          <Pressable onPress={onClose} hitSlop={10}><Text style={s.link}>Close</Text></Pressable>
        </View>
        <FlatList
          data={items}
          keyExtractor={(i) => i.id}
          contentContainerStyle={{ padding: 14, gap: 10, paddingBottom: 40 + insets.bottom }}
          refreshControl={<RefreshControl refreshing={false} onRefresh={() => { load(); }} tintColor={c.accent} />}
          ListHeaderComponent={
            <View style={{ gap: 10, paddingBottom: 4 }}>
              <View style={s.row}>
                <TextInput style={s.input} value={q} onChangeText={setQ} placeholder="Search: DSP, ECG, audio, MATLAB…"
                  placeholderTextColor={c.dim} />
                <Pressable style={s.smallBtn} onPress={() => setAdding(true)}><Text style={s.smallBtnText}>+ Idea</Text></Pressable>
              </View>
              {SUGGESTABLE.includes(draftKind) && (
                <Pressable onPress={model && draftJob?.state !== 'running' ? draftMore : undefined}
                  style={({ pressed }) => [s.suggest, (!model || draftJob?.state === 'running') && { opacity: 0.55 }, pressed && { opacity: 0.7 }]}>
                  <Text style={s.suggestText}>
                    {draftJob?.state === 'running' ? `Drafting ${KIND_LABEL[draftKind].toLowerCase()} ideas…`
                      : `✨ Suggest 5 new ${KIND_LABEL[draftKind].toLowerCase()} ideas`}
                  </Text>
                  <Text style={s.suggestFine}>
                    {model ? `${model} drafts them from your resume, avoids what the critic already rejected, then reviews each one. About 5–7 minutes.`
                      : 'Needs a writing model: set AUTOMA_LLM in .env on the server.'}
                  </Text>
                </Pressable>
              )}
              {busy.map(([k, j]) => (
                <View key={k} style={s.jobRow}>
                  <ActivityIndicator color={c.accent} size="small" />
                  <Text style={[s.fine, { flex: 1 }]}>
                    {SUGGESTABLE.includes(k as IdeaKind) ? `${KIND_LABEL[k as IdeaKind]} ideas` : `Reworking “${items.find((x) => x.id === k)?.title ?? 'an idea'}”`}
                    {' · '}{j.step || 'working'}
                  </Text>
                </View>
              ))}
              <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 6 }}>
                {KINDS.map((k) => (
                  <Pressable key={k.key || 'all'} onPress={() => { setKind(k.key); setLoading(true); }}
                    style={[s.chip, kind === k.key && s.chipOn]}>
                    <Text style={[s.chipText, kind === k.key && { color: '#0B0B12' }]}>{k.label}</Text>
                  </Pressable>
                ))}
              </ScrollView>
              <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 6 }}>
                {VIEWS.map((v) => (
                  <Pressable key={v.key} onPress={() => { setView(v.key); setLoading(true); }} style={[s.chipSm, view === v.key && s.chipSmOn]}>
                    <Text style={[s.chipSmText, view === v.key && { color: c.text }]}>{v.label}</Text>
                  </Pressable>
                ))}
              </ScrollView>
              <Text style={s.fine}>
                Scores are estimates (1-10 per line, weighted). Open an idea to see why, and change any score you
                disagree with: the ranking follows your judgment. Pick one per kind and mark it in progress.
              </Text>
              {!!msg && <Text style={s.msg}>{msg}</Text>}
            </View>
          }
          ListEmptyComponent={loading ? <ActivityIndicator color={c.accent} style={{ marginTop: 40 }} /> : (
            <Text style={s.empty}>{view === 'new' ? 'No new ideas yet. Tap ✨ Suggest above.' : 'Nothing here yet.'}</Text>
          )}
          renderItem={({ item }) => (
            <IdeaCard i={item} expanded={open === item.id} onToggle={() => setOpen(open === item.id ? null : item.id)}
              onMark={(st) => mark(item, st)} onScore={(k, v) => rescore(item, k, v)}
              onCritic={model ? () => runCritic(item) : undefined}
              onAct={model ? (a) => act(item, a) : undefined} working={jobs[item.id]?.state === 'running'} />
          )}
        />
        {adding && <AddIdea kind={(kind || 'learn') as IdeaKind} onClose={() => setAdding(false)}
          onAdded={(m) => { setAdding(false); setMsg(m); setView('saved'); }} />}
      </View>
    </Modal>
  );
}

function IdeaCard({ i, expanded, onToggle, onMark, onScore, onCritic, onAct, working }: {
  i: Idea; expanded: boolean; onToggle: () => void; onMark: (s: Idea['status']) => void;
  onScore: (key: string, value: number) => void; onCritic?: () => void; onAct?: (a: Act) => void; working?: boolean;
}) {
  const sc = scoreStyle(i.score);
  const a = actFor(i);
  return (
    <Pressable onPress={onToggle} style={s.card}>
      <View style={{ flexDirection: 'row', gap: 10, alignItems: 'flex-start' }}>
        <View style={{ flex: 1 }}>
          <Text style={s.org}>{KIND_LABEL[i.kind]} · {SOURCE_LABEL[i.source]}</Text>
          <Text style={s.name}>{i.title}</Text>
        </View>
        <Text style={[s.score, { color: sc.fg, backgroundColor: sc.bg }]}>{Math.round(i.score)}</Text>
      </View>
      <View style={s.tags}>
        {i.status === 'saved' && <Text style={[s.pill, { color: c.warn, backgroundColor: c.warnSoft }]}>★ Saved</Text>}
        {i.status === 'doing' && <Text style={[s.pill, { color: c.accent, backgroundColor: c.accentSoft }]}>{doingWord(i.kind)}</Text>}
        {i.status === 'done' && <Text style={[s.pill, { color: c.good, backgroundColor: c.goodSoft }]}>✓ Done</Text>}
        {fresh(i) && <Text style={[s.pill, { color: c.accent, backgroundColor: c.accentSoft }]}>✨ New</Text>}
        {!!i.critique && <Text style={[s.pill, verdictStyle(i.critique.verdict)]}>{i.critique.verdict}</Text>}
        {i.tags.slice(0, 4).map((t) => <Text key={t} style={[s.pill, { color: c.dim, backgroundColor: c.cardHi }]}>{t}</Text>)}
      </View>
      {!!i.pitch && <Text style={s.fit} numberOfLines={expanded ? undefined : 3}>{i.pitch}</Text>}
      {expanded && (
        <View style={{ gap: 8 }}>
          <View style={{ gap: 4 }}>
            {i.rubric.map((d) => (
              <View key={d.key} style={s.rubricRow}>
                <Text style={s.rubricLabel}>{d.label}</Text>
                <View style={s.barTrack}><View style={[s.barFill, { width: `${((d.value ?? 5) / 10) * 100}%` }]} /></View>
                <Pressable hitSlop={6} onPress={() => onScore(d.key, Math.max(1, (d.value ?? 5) - 1))}><Text style={s.step}>−</Text></Pressable>
                <Text style={s.rubricVal}>{d.value ?? '–'}</Text>
                <Pressable hitSlop={6} onPress={() => onScore(d.key, Math.min(10, (d.value ?? 5) + 1))}><Text style={s.step}>+</Text></Pressable>
              </View>
            ))}
          </View>
          {sectionsFor(i.kind).map(([k, label]) => (i[k] ? (
            <View key={k}>
              <Text style={s.secLabel}>{label}</Text>
              <Text style={[s.secText, k === 'f1_note' && i.kind !== 'learn' && i.kind !== 'research' && { color: c.warn }]}>{String(i[k])}</Text>
            </View>
          ) : null))}
          {(i.kind === 'research' || i.kind === 'startup' || i.kind === 'hackathon') && <CriticPanel kind={i.kind} cr={i.critique} onRun={onCritic} />}
          {!!i.comment && <Text style={s.fine}>Your note: {i.comment}</Text>}
        </View>
      )}
      {!!i.critique?.next_question && !expanded && a?.run !== 'hidden' && (
        <Text style={s.nextLine} numberOfLines={2}>Next: {i.critique.next_question}</Text>
      )}
      {working ? (
        <View style={s.jobRow}><ActivityIndicator color={c.accent} size="small" /><Text style={s.fine}>Writing the next version from the critique…</Text></View>
      ) : a && (a.run !== 'rework' || onAct) ? (
        <Pressable onPress={() => (a.run === 'rework' ? onAct?.(a) : onMark(a.run))}
          style={({ pressed }) => [s.actBtn, a.run === 'hidden' && s.actDrop, pressed && { opacity: 0.7 }]}>
          <Text style={[s.actText, a.run === 'hidden' && { color: c.bad }]}>{a.label}</Text>
        </Pressable>
      ) : null}
      <View style={s.btns}>
        {i.status !== 'doing' && a?.run !== 'doing' && <Btn label={`${doingWord(i.kind)} it`} primary={!a} onPress={() => onMark('doing')} />}
        {i.status === 'doing' && <Btn label="✓ Done" primary onPress={() => onMark('done')} />}
        {i.status === '' && <Btn label="★ Save" onPress={() => onMark('saved')} />}
        {(i.status === 'saved' || i.status === 'doing' || i.status === 'done') && <Btn label="Back to list" onPress={() => onMark('')} />}
        {i.status === 'hidden' ? <Btn label="Unhide" onPress={() => onMark('')} />
          : a?.run !== 'hidden' && <Btn label="Not for me" quiet onPress={() => onMark('hidden')} />}
      </View>
    </Pressable>
  );
}

const verdictStyle = (v: Critique['verdict']) => (v === 'PURSUE' || v === 'BUILD' ? { color: c.good, backgroundColor: c.goodSoft }
  : v === 'KILL' || v === 'DROP' || v === 'SKIP' ? { color: c.bad, backgroundColor: c.cardHi }
    : { color: c.warn, backgroundColor: c.warnSoft });
const CRITIC: Partial<Record<IdeaKind, { title: string; empty: string; nugget: string; next: string }>> = {
  research: { title: 'Idea Critic', nugget: 'The nugget', next: 'Test this next',
    empty: 'No verdict yet. The critic checks arXiv for prior work, then scores 7 dimensions and says pursue, refine or kill.' },
  startup: { title: 'Venture check', nugget: 'The wedge', next: 'Riskiest assumption & its test',
    empty: 'No verdict yet. It checks Hacker News for demand and rivals, scores 6 dimensions (one fatal weakness sinks the score) and says pursue, test, pivot or drop.' },
  hackathon: { title: "Judges' check", nugget: 'The 30-second demo moment', next: 'Prototype in the first 2 hours',
    empty: 'No verdict yet. It checks GitHub and Hacker News for past builds, scores 6 judging criteria and says build, tweak or skip.' },
};

/** A verdict before months (or a weekend) of work: the dimensions, the case for and against, the next test. */
function CriticPanel({ kind, cr, onRun }: { kind: IdeaKind; cr?: Critique | null; onRun?: () => void }) {
  const t = CRITIC[kind]!;
  if (!cr) {
    return (
      <View style={s.critic}>
        <Text style={s.secLabel}>{t.title}</Text>
        <Text style={s.fine}>{t.empty}</Text>
        {onRun ? <Btn label="Run the critic" onPress={onRun} /> : <Text style={s.fine}>Needs a writing model (AUTOMA_LLM).</Text>}
      </View>
    );
  }
  return (
    <View style={s.critic}>
      <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
        <Text style={[s.secLabel, { flex: 1 }]}>{t.title}</Text>
        {cr.score != null && <Text style={s.dimHead}>{cr.score}/100</Text>}
        <Text style={[s.pill, verdictStyle(cr.verdict)]}>{cr.verdict}</Text>
      </View>
      {!!cr.nugget && <View><Text style={s.secLabel}>{t.nugget}</Text><Text style={[s.secText, { fontStyle: 'italic' }]}>{cr.nugget}</Text></View>}
      <Text style={s.secText}>{cr.reasoning}</Text>
      <View style={{ gap: 6 }}>
        {cr.dimensions.map((d) => (
          <View key={d.key}>
            <Text style={s.dimHead}>{d.label}: <Text style={{ color: c.text }}>{d.signal}</Text></Text>
            {!!d.note && <Text style={s.secText}>{d.note}</Text>}
          </View>
        ))}
      </View>
      {!!cr.for && <View><Text style={s.secLabel}>Strongest case for</Text><Text style={s.secText}>{cr.for}</Text></View>}
      {!!cr.against && <View><Text style={s.secLabel}>Strongest case against</Text><Text style={s.secText}>{cr.against}</Text></View>}
      {!!cr.next_question && (
        <View><Text style={s.secLabel}>{t.next}</Text><Text style={[s.secText, { color: c.accent }]}>{cr.next_question}</Text></View>
      )}
      {!!cr.papers?.length && (
        <View style={{ gap: 3 }}>
          <Text style={s.secLabel}>{kind === 'research' ? 'Prior work it checked' : 'Evidence it checked'}</Text>
          {cr.papers.slice(0, 8).map((p) => (
            <Pressable key={p.url} onPress={() => Linking.openURL(p.url)}>
              <Text style={[s.fine, { color: c.accent }]} numberOfLines={2}>{p.date ? `${p.date} · ` : ''}{p.title}</Text>
            </Pressable>
          ))}
        </View>
      )}
      <Text style={s.fine}>By {cr.by} · {new Date(cr.at * 1000).toLocaleDateString()}</Text>
      {onRun && !/(^|[^o] )web search/.test(cr.by) && <Btn label={`Re-run with ${cr.evidence ?? 'public sources'}`} quiet onPress={onRun} />}
    </View>
  );
}

function AddIdea({ kind, onClose, onAdded }: { kind: IdeaKind; onClose: () => void; onAdded: (msg: string) => void }) {
  const [k, setK] = useState<IdeaKind>(kind);
  const [title, setTitle] = useState('');
  const [pitch, setPitch] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const add = async () => {
    setBusy(true);
    setErr('');
    try {
      const r = await api.addIdea(k, title.trim(), pitch.trim());
      onAdded(r.scored ? `Saved and scored “${title.trim()}”` : `Saved “${title.trim()}” (no writing model to score it: set scores with − / +)`);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal visible transparent animationType="fade" onRequestClose={onClose}>
      <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined} style={s.dim}>
        <View style={[s.card, { margin: 20, backgroundColor: c.sheet }]}>
          <Text style={s.h}>Add your idea</Text>
          <View style={s.row}>
            {(['learn', 'research', 'github', 'hackathon', 'startup'] as IdeaKind[]).map((x) => (
              <Pressable key={x} onPress={() => setK(x)} style={[s.chipSm, k === x && s.chipSmOn]}>
                <Text style={[s.chipSmText, k === x && { color: c.text }]}>{KIND_LABEL[x]}</Text>
              </Pressable>
            ))}
          </View>
          <TextInput style={s.inputFull} value={title} onChangeText={setTitle} placeholder="Title" placeholderTextColor={c.dim} autoFocus />
          <TextInput style={[s.inputFull, { minHeight: 90, textAlignVertical: 'top' }]} value={pitch} onChangeText={setPitch}
            placeholder="One or two sentences: who it's for and what it does" placeholderTextColor={c.dim} multiline />
          {!!err && <Text style={{ color: c.bad }}>{err}</Text>}
          <View style={s.btns}>
            <Btn label="Cancel" onPress={onClose} />
            {busy ? <ActivityIndicator color={c.accent} /> : <Btn label="Add & score" primary onPress={add} />}
          </View>
        </View>
      </KeyboardAvoidingView>
    </Modal>
  );
}

const Btn = ({ label, onPress, primary, quiet }: { label: string; onPress: () => void; primary?: boolean; quiet?: boolean }) => (
  <Pressable onPress={onPress} style={({ pressed }) => [s.btn, primary && s.btnPrimary, quiet && { borderColor: 'transparent' }, pressed && { opacity: 0.7 }]}>
    <Text style={[s.btnText, primary && { color: '#0B0B12' }, quiet && { color: c.dim }]}>{label}</Text>
  </Pressable>
);

const s = StyleSheet.create({
  head: { flexDirection: 'row', alignItems: 'center', gap: 10, padding: 16, paddingTop: 20, borderBottomWidth: 1, borderColor: c.border },
  h: { color: c.text, fontSize: 18, fontWeight: '800' },
  fine: { color: c.dim, fontSize: 12, lineHeight: 16 },
  link: { color: c.accent, fontWeight: '700' },
  msg: { color: c.text, fontSize: 12.5 },
  row: { flexDirection: 'row', gap: 8 },
  input: { flex: 1, backgroundColor: c.card, color: c.text, borderRadius: radius.md, paddingHorizontal: 12, paddingVertical: 10, borderWidth: 1, borderColor: c.border },
  inputFull: { backgroundColor: c.bg, color: c.text, borderRadius: radius.md, paddingHorizontal: 12, paddingVertical: 10, borderWidth: 1, borderColor: c.border },
  smallBtn: { backgroundColor: c.accentSoft, borderRadius: radius.md, paddingHorizontal: 14, justifyContent: 'center' },
  smallBtnText: { color: c.accent, fontWeight: '800' },
  chip: { borderWidth: 1, borderColor: c.border, borderRadius: radius.pill, paddingHorizontal: 12, paddingVertical: 7, backgroundColor: c.card },
  chipOn: { backgroundColor: c.accent, borderColor: c.accent },
  chipText: { color: c.text, fontSize: 12.5, fontWeight: '700' },
  chipSm: { borderRadius: radius.pill, paddingHorizontal: 10, paddingVertical: 5 },
  chipSmOn: { backgroundColor: c.cardHi },
  chipSmText: { color: c.dim, fontSize: 12.5, fontWeight: '700' },
  empty: { color: c.dim, textAlign: 'center', marginTop: 40 },
  card: { backgroundColor: c.card, borderRadius: radius.lg, padding: 14, gap: 8, borderWidth: 1, borderColor: c.border },
  org: { color: c.dim, fontSize: 12, fontWeight: '700' },
  name: { color: c.text, fontSize: 16, fontWeight: '800' },
  score: { fontSize: 15, fontWeight: '900', borderRadius: radius.md, paddingHorizontal: 9, paddingVertical: 4, overflow: 'hidden', minWidth: 40, textAlign: 'center' },
  tags: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  pill: { fontSize: 11.5, fontWeight: '800', borderRadius: radius.pill, paddingHorizontal: 9, paddingVertical: 3, overflow: 'hidden' },
  fit: { color: c.text, fontSize: 13, opacity: 0.85, lineHeight: 18 },
  rubricRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  rubricLabel: { color: c.dim, fontSize: 12, width: 92 },
  barTrack: { flex: 1, height: 6, borderRadius: 3, backgroundColor: c.cardHi, overflow: 'hidden' },
  barFill: { height: 6, borderRadius: 3, backgroundColor: c.teal },
  step: { color: c.accent, fontSize: 16, fontWeight: '900', paddingHorizontal: 4 },
  rubricVal: { color: c.text, fontSize: 12.5, fontWeight: '800', width: 18, textAlign: 'center' },
  secLabel: { color: c.dim, fontSize: 11.5, fontWeight: '800', textTransform: 'uppercase', letterSpacing: 0.4 },
  secText: { color: c.text, fontSize: 13, lineHeight: 18, opacity: 0.9 },
  btns: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 2, alignItems: 'center' },
  btn: { borderWidth: 1, borderColor: c.border, borderRadius: radius.sm, paddingHorizontal: 12, paddingVertical: 8 },
  btnPrimary: { backgroundColor: c.accent, borderColor: c.accent },
  btnText: { color: c.accent, fontWeight: '700', fontSize: 13 },
  suggest: { backgroundColor: c.accentSoft, borderRadius: radius.md, padding: 12, gap: 3, borderWidth: 1, borderColor: c.accent },
  suggestText: { color: c.accent, fontWeight: '800', fontSize: 14 },
  suggestFine: { color: c.dim, fontSize: 11.5, lineHeight: 15 },
  jobRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  nextLine: { color: c.accent, fontSize: 12.5, lineHeight: 17 },
  actBtn: { backgroundColor: c.accent, borderRadius: radius.sm, paddingVertical: 10, alignItems: 'center' },
  actDrop: { backgroundColor: c.cardHi },
  actText: { color: '#0B0B12', fontWeight: '800', fontSize: 13.5 },
  critic: { gap: 8, borderTopWidth: 1, borderColor: c.border, paddingTop: 10, marginTop: 2 },
  dimHead: { color: c.dim, fontSize: 12.5, fontWeight: '800' },
  dim: { flex: 1, backgroundColor: 'rgba(0,0,0,0.6)', justifyContent: 'center' },
});
