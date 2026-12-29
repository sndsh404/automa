import { useCallback, useEffect, useState } from 'react';
import {
  ActivityIndicator, FlatList, KeyboardAvoidingView, Linking, Modal, Platform, Pressable, RefreshControl, ScrollView,
  StyleSheet, Text, TextInput, View,
} from 'react-native';
import { api, Opportunity } from '../api';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { c, radius } from '../theme';
import Aurora from '../Aurora';

const KINDS: { key: string; label: string }[] = [
  { key: '', label: 'All' },
  { key: 'fellowship', label: 'Fellowships' },
  { key: 'scholarship', label: 'Scholarships' },
  { key: 'program', label: 'Research programs' },
  { key: 'summer_school', label: 'Summer schools' },
  { key: 'grant', label: 'Grants' },
  { key: 'conference_grant', label: 'Travel grants' },
  { key: 'ambassador', label: 'Ambassadors' },
  { key: 'competition', label: 'Competitions' },
];
const VIEWS = [
  { key: 'all', label: 'Browse' }, { key: 'saved', label: 'Saved' }, { key: 'applied', label: 'Applied' },
  { key: 'hidden', label: 'Hidden' },
] as const;
const KIND_LABEL: Record<string, string> = Object.fromEntries(KINDS.filter((k) => k.key).map((k) => [k.key, k.label.replace(/s$/, '')]));

const fmtDate = (iso: string) => {
  const d = new Date(`${iso}T12:00:00`);
  return isNaN(d.getTime()) ? iso : d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
};
const daysTo = (iso: string) => Math.ceil((new Date(`${iso}T23:59:00`).getTime() - Date.now()) / 86400000);

/** Fellowships, scholarships, grants, research programs and ambassador roles open to F-1 undergraduates. */
export default function OpportunitiesScreen({ onClose }: { onClose: () => void }) {
  const insets = useSafeAreaInsets(); // status bar / notch: the modal draws under it
  const [kind, setKind] = useState('');
  const [view, setView] = useState<(typeof VIEWS)[number]['key']>('all');
  const [q, setQ] = useState('');
  const [items, setItems] = useState<Opportunity[]>([]);
  const [loading, setLoading] = useState(true);
  const [open, setOpen] = useState<string | null>(null);
  const [msg, setMsg] = useState('');
  const [adding, setAdding] = useState(false);

  const load = useCallback(async () => {
    try {
      const r = await api.opportunities(kind, view, q);
      setItems(r.items);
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

  const mark = async (o: Opportunity, status: Opportunity['status']) => {
    setItems((l) => (view === 'all' && status === 'hidden' ? l.filter((x) => x.id !== o.id) : l.map((x) => (x.id === o.id ? { ...x, status } : x))));
    await api.opportunityStatus(o.id, status).catch((e) => setMsg(e.message));
  };
  const findMore = async () => {
    setMsg('Searching for new programs and re-checking pages… (a few minutes)');
    try {
      await api.runOpportunities();
      setTimeout(load, 90000);
    } catch (e) {
      setMsg((e as Error).message);
    }
  };

  return (
    <Modal visible animationType="slide" onRequestClose={onClose}>
      <View style={{ flex: 1, backgroundColor: c.bg }}>
        <Aurora />
        <View style={[s.head, { paddingTop: insets.top + 12 }]}>
          <View style={{ flex: 1 }}>
            <Text style={s.h}>Fellowships & grants</Text>
            <Text style={s.fine}>Open to international (F-1) undergraduates · best fit first</Text>
          </View>
          <Pressable onPress={onClose} hitSlop={10}><Text style={s.link}>Close</Text></Pressable>
        </View>
        <FlatList
          data={items}
          keyExtractor={(o) => o.id}
          contentContainerStyle={{ padding: 14, gap: 10, paddingBottom: 40 + insets.bottom }}
          refreshControl={<RefreshControl refreshing={false} onRefresh={() => { load(); }} tintColor={c.accent} />}
          ListHeaderComponent={
            <View style={{ gap: 10, paddingBottom: 4 }}>
              <View style={s.row}>
                <TextInput style={s.input} value={q} onChangeText={setQ} placeholder="Search: neuro, Google, safety…"
                  placeholderTextColor={c.dim} />
                <Pressable style={s.smallBtn} onPress={() => setAdding(true)}><Text style={s.smallBtnText}>+ Link</Text></Pressable>
              </View>
              <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 6 }}>
                {VIEWS.map((v) => (
                  <Pressable key={v.key} onPress={() => { setView(v.key); setLoading(true); }} style={[s.chip, view === v.key && s.chipOn]}>
                    <Text style={[s.chipText, view === v.key && { color: '#0B0B12' }]}>{v.label}</Text>
                  </Pressable>
                ))}
              </ScrollView>
              <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 6 }}>
                {KINDS.map((k) => (
                  <Pressable key={k.key} onPress={() => { setKind(k.key); setLoading(true); }} style={[s.chipSm, kind === k.key && s.chipSmOn]}>
                    <Text style={[s.chipSmText, kind === k.key && { color: c.text }]}>{k.label}</Text>
                  </Pressable>
                ))}
              </ScrollView>
              <Text style={s.fine}>
                Scholarships, grants and unpaid programs are fine on F-1. Paid work for a US organization (a stipend for
                services, a paid ambassador role) needs CPT or on-campus authorization: those are marked.
              </Text>
              {!!msg && <Text style={s.msg}>{msg}</Text>}
            </View>
          }
          ListEmptyComponent={loading ? <ActivityIndicator color={c.accent} style={{ marginTop: 40 }} /> : (
            <Text style={s.empty}>{view === 'all' ? 'Nothing here yet.' : `Nothing ${view} yet.`}</Text>
          )}
          ListFooterComponent={view === 'all' && !loading ? (
            <Pressable onPress={findMore} style={s.footer}>
              <Text style={s.link}>Search for more now</Text>
              <Text style={s.fine}>Runs by itself every Saturday; pages are re-checked daily for deadlines and closings.</Text>
            </Pressable>
          ) : undefined}
          renderItem={({ item }) => (
            <OppCard o={item} expanded={open === item.id} onToggle={() => setOpen(open === item.id ? null : item.id)}
              onMark={(st) => mark(item, st)} />
          )}
        />
        {adding && <AddLink onClose={() => setAdding(false)} onAdded={(m) => { setAdding(false); setMsg(m); setView('saved'); }} />}
      </View>
    </Modal>
  );
}

function OppCard({ o, expanded, onToggle, onMark }: {
  o: Opportunity; expanded: boolean; onToggle: () => void; onMark: (s: Opportunity['status']) => void;
}) {
  const days = o.deadline ? daysTo(o.deadline) : null;
  const past = days != null && days < 0;
  const closed = o.open_status === 'closed' || past;
  const due = closed ? { t: past ? 'Deadline passed: next cycle' : 'Closed for now', fg: c.dim, bg: c.cardHi }
    : days != null ? { t: days <= 14 ? `Due in ${days} days` : `Due ${fmtDate(o.deadline)}`, fg: days <= 30 ? c.bad : c.warn, bg: days <= 30 ? c.badSoft : c.warnSoft }
    : o.open_status === 'open' ? { t: 'Open now', fg: c.good, bg: c.goodSoft }
    : o.open_status === 'rolling' ? { t: 'Rolling', fg: c.good, bg: c.goodSoft }
    : o.cycle ? { t: o.cycle, fg: c.text, bg: c.cardHi } : null;
  return (
    <Pressable onPress={onToggle} style={[s.card, closed && { opacity: 0.6 }]}>
      <View style={{ flexDirection: 'row', gap: 10 }}>
        <View style={{ flex: 1 }}>
          <Text style={s.org} numberOfLines={1}>{o.org}{o.kind ? ` · ${KIND_LABEL[o.kind] ?? o.kind}` : ''}</Text>
          <Text style={s.name}>{o.name}</Text>
        </View>
        {o.status === 'saved' && <Text style={s.star}>★</Text>}
        {o.status === 'applied' && <Text style={[s.star, { color: c.good }]}>✓</Text>}
      </View>
      <View style={s.tags}>
        {due && <Text style={[s.pill, { color: due.fg, backgroundColor: due.bg }]}>{due.t}</Text>}
        <Text style={[s.pill, o.international === 'yes'
          ? { color: c.good, backgroundColor: c.goodSoft } : { color: c.warn, backgroundColor: c.warnSoft }]}>
          {o.international === 'yes' ? 'F-1 eligible' : 'F-1: check eligibility'}
        </Text>
        {!!o.amount && <Text style={[s.pill, { color: c.text, backgroundColor: c.cardHi }]} numberOfLines={1}>{o.amount}</Text>}
        {o.tags.some((t) => /gender|identity|women/.test(t)) && (
          <Text style={[s.pill, { color: c.warn, backgroundColor: c.warnSoft }]}>Only for certain groups: see who</Text>
        )}
        {o.source === 'search' &&<Text style={[s.pill, { color: c.dim, backgroundColor: c.cardHi }]}>new · found by search</Text>}
      </View>
      {!!o.fit && <Text style={s.fit} numberOfLines={expanded ? undefined : 2}>{o.fit}</Text>}
      {expanded && (
        <View style={{ gap: 6 }}>
          {!!o.eligibility && <Text style={s.quote}>“{o.eligibility}”</Text>}
          {!!o.year_level && <Text style={s.fine}>Who: {o.year_level}</Text>}
          {!!o.cycle && <Text style={s.fine}>Cycle: {o.cycle}</Text>}
          {!!o.f1_note && <Text style={[s.fine, { color: c.warn }]}>F-1: {o.f1_note}</Text>}
          {!!o.comment && <Text style={s.fine}>Your note: {o.comment}</Text>}
        </View>
      )}
      <View style={s.btns}>
        <Btn label="Open page ↗" primary onPress={() => Linking.openURL(o.url)} />
        {o.status !== 'saved' && o.status !== 'applied' && <Btn label="★ Save" onPress={() => onMark('saved')} />}
        {o.status === 'saved' && <Btn label="Unsave" onPress={() => onMark('')} />}
        {o.status !== 'applied' && <Btn label="I applied" onPress={() => onMark('applied')} />}
        {o.status === 'hidden' ? <Btn label="Unhide" onPress={() => onMark('')} />
          : <Btn label="Not for me" quiet onPress={() => onMark('hidden')} />}
      </View>
    </Pressable>
  );
}

function AddLink({ onClose, onAdded }: { onClose: () => void; onAdded: (msg: string) => void }) {
  const [url, setUrl] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const add = async () => {
    setBusy(true);
    setErr('');
    try {
      const r = await api.addOpportunity(url.trim());
      onAdded(`Saved “${r.name}”${r.international === 'no' ? ' (its page mentions citizenship / work authorization: check it)' : ''}`);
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
          <Text style={s.h}>Add a program by link</Text>
          <TextInput style={s.input} value={url} onChangeText={setUrl} placeholder="https://…" placeholderTextColor={c.dim}
            autoCapitalize="none" autoCorrect={false} keyboardType="url" autoFocus />
          {!!err && <Text style={{ color: c.bad }}>{err}</Text>}
          <View style={s.btns}>
            <Btn label="Cancel" onPress={onClose} />
            {busy ? <ActivityIndicator color={c.accent} /> : <Btn label="Add" primary onPress={add} />}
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
  star: { color: c.warn, fontSize: 18, fontWeight: '900' },
  tags: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  pill: { fontSize: 11.5, fontWeight: '800', borderRadius: radius.pill, paddingHorizontal: 9, paddingVertical: 3, overflow: 'hidden', maxWidth: 260 },
  fit: { color: c.text, fontSize: 13, opacity: 0.85, lineHeight: 18 },
  quote: { color: c.dim, fontSize: 12.5, fontStyle: 'italic', lineHeight: 17 },
  btns: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 2, alignItems: 'center' },
  btn: { borderWidth: 1, borderColor: c.border, borderRadius: radius.sm, paddingHorizontal: 12, paddingVertical: 8 },
  btnPrimary: { backgroundColor: c.accent, borderColor: c.accent },
  btnText: { color: c.accent, fontWeight: '700', fontSize: 13 },
  footer: { alignItems: 'center', gap: 4, paddingVertical: 16 },
  dim: { flex: 1, backgroundColor: 'rgba(0,0,0,0.6)', justifyContent: 'center' },
});
