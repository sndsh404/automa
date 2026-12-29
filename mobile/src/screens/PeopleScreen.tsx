import * as DocumentPicker from 'expo-document-picker';
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator, FlatList, KeyboardAvoidingView, Linking, Modal, Platform, Pressable, RefreshControl, ScrollView,
  Share, StyleSheet, Text, TextInput, View,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { api, Person, PeopleStats, PeopleView } from '../api';
import { avatarColor, c, radius } from '../theme';
import Aurora from '../Aurora';

const VIEWS: { key: PeopleView; label: string }[] = [
  { key: 'top', label: 'Best picks' },
  { key: 'neuralink', label: 'Neuralink' },
  { key: 'gems', label: 'Hidden gems' },
  { key: 'network', label: 'Your network' },
  { key: 'contacted', label: 'Contacted' },
];
const TAG: Record<string, { fg: string; bg: string }> = {
  Neuralink: { fg: c.teal, bg: c.tealSoft },
  'Hidden gem': { fg: c.warn, bg: c.warnSoft },
  'Your network': { fg: c.accent, bg: c.accentSoft },
  Alumni: { fg: c.good, bg: c.goodSoft },
  'Dream company': { fg: c.teal, bg: c.tealSoft },
  'Open role': { fg: c.text, bg: c.cardHi },
  Neuro: { fg: c.text, bg: c.cardHi },
};
const STATUS_LABEL: Record<string, string> = {
  saved: 'Saved', contacted: 'Messaged', replied: 'Replied', referred: 'Referred 🎉',
};

/** People who can get you in: your LinkedIn connections and people found publicly at Neuralink, other dream
 *  companies and companies with a role you match, best first. Messages are drafted; you send them yourself. */
export default function PeopleScreen() {
  const [view, setView] = useState<PeopleView>('top');
  const [q, setQ] = useState('');
  const [people, setPeople] = useState<Person[]>([]);
  const [stats, setStats] = useState<PeopleStats | null>(null);
  const [loading, setLoading] = useState(true);
  const [msg, setMsg] = useState('');
  const [writing, setWriting] = useState<Person | null>(null);
  const [setup, setSetup] = useState(false);
  const poll = useRef<ReturnType<typeof setInterval> | null>(null);

  const load = useCallback(async () => {
    try {
      const r = await api.people(view, q);
      setPeople(r.people);
      setStats(r.stats);
      return r.stats;
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [view, q]);
  useEffect(() => {
    const t = setTimeout(load, q ? 350 : 0); // typing in the filter waits for a pause
    return () => clearTimeout(t);
  }, [load, q]);
  useEffect(() => () => { if (poll.current) clearInterval(poll.current); }, []);

  const watchSearch = () => {
    if (poll.current) clearInterval(poll.current);
    let n = 0;
    poll.current = setInterval(async () => {
      const st = await load();
      if ((st && !st.searching && n > 1) || ++n > 60) {
        if (poll.current) clearInterval(poll.current);
        setMsg(st ? `Done: ${st.total} people so far` : '');
      }
    }, 5000);
  };
  const search = async (companies: string[] = []) => {
    setMsg(companies.length ? `Looking for people at ${companies[0]}…` : 'Searching Neuralink, dream companies, alumni and labs…');
    try {
      await api.peopleSearch(companies);
      watchSearch();
    } catch (e) {
      setMsg((e as Error).message);
    }
  };
  const importPhone = async () => {
    const r = await DocumentPicker.getDocumentAsync({ type: ['application/zip', 'text/csv', 'text/comma-separated-values', '*/*'], copyToCacheDirectory: true });
    if (r.canceled || !r.assets?.[0]) return;
    const f = r.assets[0];
    setMsg('Importing your connections…');
    try {
      const res = await api.peopleImport(f.uri, f.name, f.mimeType);
      setMsg(`Imported ${res.connections} connections (${res.new} new)`);
      setSetup(false);
      load();
    } catch (e) {
      setMsg((e as Error).message);
    }
  };
  const importLaptop = async () => {
    setMsg('Looking in the laptop’s Downloads…');
    try {
      const res = await api.peopleImportLaptop();
      setMsg(`Imported ${res.connections} connections from ${res.file}`);
      setSetup(false);
      load();
    } catch (e) {
      setMsg((e as Error).message);
    }
  };
  const mark = async (p: Person, status: Person['status']) => {
    setPeople((list) => list.map((x) => (x.id === p.id ? { ...x, status } : x)));
    await api.peopleStatus(p.id, status).catch((e) => setMsg(e.message));
    load();
  };

  const noNetwork = stats != null && stats.network === 0;
  const header = (
    <View style={{ gap: 10, paddingBottom: 6 }}>
      {stats && (
        <View style={s.stats}>
          <Stat n={stats.neuralink} label="Neuralink" color={c.teal} />
          <Stat n={stats.gems} label="hidden gems" color={c.warn} />
          <Stat n={stats.network} label="your network" color={c.accent} />
          <Stat n={stats.contacted} label={`messaged${stats.replied ? ` · ${stats.replied} replied` : ''}`} color={c.good} />
        </View>
      )}
      {(noNetwork || setup) ? (
        <View style={s.card}>
          <Text style={s.h}>Bring in your LinkedIn network</Text>
          <Text style={s.step}>1. On LinkedIn: Me → Settings & Privacy → Data privacy → Get a copy of your data.</Text>
          <Text style={s.step}>2. Keep “Download larger data archive” (the only one with your connections) and Request archive. LinkedIn emails you a link in about a day.</Text>
          <Text style={s.step}>3. Download the .zip. On the laptop it’s imported by itself within 30 min, or pick it here.</Text>
          <Text style={s.fine}>LinkedIn’s export no longer says where your connections work, so automa looks that up from their public profiles (30 at a time).</Text>
          <View style={s.btnRow}>
            <Btn label="Pick the file on this phone" onPress={importPhone} primary />
            <Btn label="From laptop Downloads" onPress={importLaptop} />
          </View>
          <Text style={s.fine}>Only Connections.csv is read (names, companies, titles); emails in it aren’t stored. Your LinkedIn account is never logged into, and nothing is sent for you.</Text>
          {!noNetwork && <Pressable onPress={() => setSetup(false)}><Text style={s.link}>Close</Text></Pressable>}
        </View>
      ) : null}
      <View style={s.searchRow}>
        <TextInput style={s.input} value={q} onChangeText={setQ} placeholder="Filter, or a company to search"
          placeholderTextColor={c.dim} autoCapitalize="words" returnKeyType="search" />
        <Pressable style={s.findBtn} onPress={() => (q.trim() ? search([q.trim()]) : search())}>
          <Text style={s.findText}>{q.trim() ? `Find at ${q.trim().slice(0, 14)}` : 'Find more'}</Text>
        </Pressable>
      </View>
      <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 6 }}>
        {VIEWS.map((v) => (
          <Pressable key={v.key} onPress={() => { setView(v.key); setLoading(true); }} style={[s.chip, view === v.key && s.chipOn]}>
            <Text style={[s.chipText, view === v.key && { color: '#0B0B12' }]}>{v.label}</Text>
          </Pressable>
        ))}
      </ScrollView>
      {!!msg && <Text style={s.msg}>{stats?.searching ? '⏳ ' : ''}{msg}</Text>}
      {!!stats?.unknown && (view === 'network' || view === 'top') && (
        <Pressable style={s.card} onPress={async () => {
          setMsg('Looking up where your connections work…');
          try { await api.peopleLookup(); watchSearch(); } catch (e) { setMsg((e as Error).message); }
        }}>
          <Text style={s.link}>Look up where {Math.min(30, stats.unknown)} more connections work</Text>
          <Text style={s.fine}>{stats.unknown} connections without a company yet (LinkedIn’s export leaves it out). One search each.</Text>
        </Pressable>
      )}
      {!noNetwork && !setup && (
        <Pressable onPress={() => setSetup(true)}><Text style={s.fine}>Re-import your LinkedIn connections</Text></Pressable>
      )}
    </View>
  );

  return (
    <View style={{ flex: 1 }}>
      <FlatList
        data={people}
        keyExtractor={(p) => p.id}
        contentContainerStyle={{ padding: 14, gap: 10, paddingBottom: 30 }}
        ListHeaderComponent={header}
        refreshControl={<RefreshControl refreshing={false} onRefresh={() => { load(); }} tintColor={c.accent} />}
        ListEmptyComponent={loading ? <ActivityIndicator color={c.accent} style={{ marginTop: 40 }} /> : (
          <Text style={s.empty}>
            {view === 'contacted' ? 'Nobody messaged yet. Tap “Write message” on someone, send it from LinkedIn, then mark it sent.'
              : view === 'network' ? 'Import your LinkedIn connections above.'
              : 'Nobody here yet. Tap “Find more” (runs once a week by itself).'}
          </Text>
        )}
        renderItem={({ item }) => (
          <PersonCard p={item} onWrite={() => setWriting(item)} onMark={(st) => mark(item, st)}
            onLookup={async () => {
              setMsg(`Looking up ${item.name}…`);
              try {
                const r = await api.peopleLookup([item.id]);
                setMsg(r.found ? `Found where ${item.name} works` : `Couldn't find ${item.name}'s public profile`);
                load();
              } catch (e) { setMsg((e as Error).message); }
            }} />
        )}
      />
      {writing && <MessageSheet p={writing} onClose={() => setWriting(null)} onSent={() => { mark(writing, 'contacted'); setWriting(null); }} />}
    </View>
  );
}

function PersonCard({ p, onWrite, onMark, onLookup }: {
  p: Person; onWrite: () => void; onMark: (s: Person['status']) => void; onLookup: () => void;
}) {
  const initials = p.name.split(/\s+/).map((w) => w[0]).slice(0, 2).join('').toUpperCase();
  const done = p.status === 'contacted' || p.status === 'replied' || p.status === 'referred';
  return (
    <View style={s.card}>
      <View style={{ flexDirection: 'row', gap: 12 }}>
        <View style={[s.avatar, { backgroundColor: avatarColor(p.name) }]}><Text style={s.avatarText}>{initials}</Text></View>
        <View style={{ flex: 1 }}>
          <Text style={s.name} numberOfLines={1}>{p.name}{p.degree === 1 ? <Text style={s.degree}>  · 1st</Text> : null}</Text>
          <Text style={s.headline} numberOfLines={2}>{p.headline || p.company}</Text>
          {!!(p.location || p.company) && (
            <Text style={s.fine} numberOfLines={1}>{[p.company, p.location].filter(Boolean).join(' · ')}</Text>
          )}
        </View>
        <Text style={s.score}>{Math.round(p.score)}</Text>
      </View>
      <View style={s.tags}>
        {p.follow_up && <Text style={[s.pill, { color: c.bad, backgroundColor: c.badSoft }]}>Follow up: a week, no reply</Text>}
        {!!STATUS_LABEL[p.status] && <Text style={[s.pill, { color: c.good, backgroundColor: c.goodSoft }]}>{STATUS_LABEL[p.status]}</Text>}
        {p.tags.map((t) => (
          <Text key={t} style={[s.pill, { color: (TAG[t] ?? TAG.Neuro).fg, backgroundColor: (TAG[t] ?? TAG.Neuro).bg }]}>{t}</Text>
        ))}
      </View>
      {p.reasons.slice(0, 3).map((r) => <Text key={r} style={s.reason}>• {r}</Text>)}
      <View style={s.btnRow}>
        <Btn label="Write message" onPress={onWrite} primary />
        <Btn label="Profile ↗" onPress={() => Linking.openURL(p.url)} />
        {p.degree === 1 && !p.company && <Btn label="Where do they work?" onPress={onLookup} />}
        {!done && p.status !== 'saved' && <Btn label="Save" onPress={() => onMark('saved')} />}
        {p.status === 'contacted' && <Btn label="They replied" onPress={() => onMark('replied')} />}
        {(p.status === 'contacted' || p.status === 'replied') && <Btn label="Got a referral" onPress={() => onMark('referred')} />}
        {p.status !== 'hidden' && !done && <Btn label="Hide" onPress={() => onMark('hidden')} quiet />}
      </View>
    </View>
  );
}

/** A connection note (≤ 200 characters, LinkedIn's limit on a free account) and a longer message for once
 *  they accept (or right away for your connections). Edit, then share / copy into LinkedIn. */
function MessageSheet({ p, onClose, onSent }: { p: Person; onClose: () => void; onSent: () => void }) {
  const insets = useSafeAreaInsets(); // status bar / notch: the modal draws under it
  const [note, setNote] = useState('');
  const [message, setMessage] = useState('');
  const [source, setSource] = useState('');
  const [err, setErr] = useState('');
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    api.peopleDraft(p.id)
      .then((d) => { setNote(d.note); setMessage(d.message); setSource(d.source); })
      .catch((e) => setErr(e.message))
      .finally(() => setLoading(false));
  }, [p.id]);
  const share = (text: string) => Share.share({ message: text });
  const first = p.degree === 1;
  return (
    <Modal visible animationType="slide" onRequestClose={onClose}>
      <KeyboardAvoidingView style={{ flex: 1, backgroundColor: c.bg }} behavior={Platform.OS === 'ios' ? 'padding' : 'height'}>
        <Aurora />
        <View style={[s.sheetHead, { paddingTop: insets.top + 12 }]}>
          <View style={{ flex: 1 }}>
            <Text style={s.h}>{p.name}</Text>
            <Text style={s.fine} numberOfLines={1}>{p.headline}</Text>
          </View>
          <Pressable onPress={onClose}><Text style={s.link}>Close</Text></Pressable>
        </View>
        {loading ? <ActivityIndicator color={c.accent} style={{ marginTop: 40 }} /> : (
          <ScrollView contentContainerStyle={{ padding: 14, gap: 12, paddingBottom: 60 }} keyboardShouldPersistTaps="handled">
            {!!err && <Text style={{ color: c.bad }}>{err}</Text>}
            <Text style={s.fine}>
              {first ? 'You’re already connected: send the message directly.'
                : 'Not connected yet: send the note with your connection request (Connect → Add a note), then the message once they accept.'}
            </Text>
            {!first && (
              <View style={s.card}>
                <View style={s.rowBetween}>
                  <Text style={s.label}>Connection note</Text>
                  <Text style={[s.fine, note.length > 200 && { color: c.bad }]}>{note.length}/200</Text>
                </View>
                <TextInput style={s.box} value={note} onChangeText={setNote} multiline />
                <Btn label="Share / copy note" onPress={() => share(note)} />
              </View>
            )}
            <View style={s.card}>
              <Text style={s.label}>Message</Text>
              <TextInput style={[s.box, { minHeight: 150 }]} value={message} onChangeText={setMessage} multiline />
              <Btn label="Share / copy message" onPress={() => share(message)} />
            </View>
            <Text style={s.fine}>Drafted by {source === 'template' ? 'a template' : source}. Read it and make it yours before sending.</Text>
            <View style={s.btnRow}>
              <Btn label="Open their profile ↗" onPress={() => Linking.openURL(p.url)} primary />
              <Btn label="I sent it ✓" onPress={onSent} />
            </View>
          </ScrollView>
        )}
      </KeyboardAvoidingView>
    </Modal>
  );
}

const Stat = ({ n, label, color }: { n: number; label: string; color: string }) => (
  <View style={{ flex: 1, alignItems: 'center' }}>
    <Text style={{ color, fontSize: 20, fontWeight: '800' }}>{n}</Text>
    <Text style={{ color: c.dim, fontSize: 10.5, textAlign: 'center' }}>{label}</Text>
  </View>
);

const Btn = ({ label, onPress, primary, quiet }: { label: string; onPress: () => void; primary?: boolean; quiet?: boolean }) => (
  <Pressable onPress={onPress} style={({ pressed }) => [s.btn, primary && s.btnPrimary, quiet && { borderColor: 'transparent' }, pressed && { opacity: 0.7 }]}>
    <Text style={[s.btnText, primary && { color: '#0B0B12' }, quiet && { color: c.dim }]}>{label}</Text>
  </Pressable>
);

const s = StyleSheet.create({
  stats: { flexDirection: 'row', backgroundColor: c.card, borderRadius: radius.lg, paddingVertical: 12, borderWidth: 1, borderColor: c.border },
  card: { backgroundColor: c.card, borderRadius: radius.lg, padding: 14, gap: 8, borderWidth: 1, borderColor: c.border },
  h: { color: c.text, fontSize: 16, fontWeight: '800' },
  step: { color: c.text, fontSize: 13.5, lineHeight: 19 },
  fine: { color: c.dim, fontSize: 12 },
  link: { color: c.accent, fontWeight: '700' },
  msg: { color: c.text, fontSize: 12.5 },
  searchRow: { flexDirection: 'row', gap: 8 },
  input: { flex: 1, backgroundColor: c.card, color: c.text, borderRadius: radius.md, paddingHorizontal: 12, paddingVertical: 10, borderWidth: 1, borderColor: c.border },
  findBtn: { backgroundColor: c.accentSoft, borderRadius: radius.md, paddingHorizontal: 12, justifyContent: 'center' },
  findText: { color: c.accent, fontWeight: '800', fontSize: 12.5 },
  chip: { borderWidth: 1, borderColor: c.border, borderRadius: radius.pill, paddingHorizontal: 12, paddingVertical: 7, backgroundColor: c.card },
  chipOn: { backgroundColor: c.accent, borderColor: c.accent },
  chipText: { color: c.text, fontSize: 12.5, fontWeight: '700' },
  empty: { color: c.dim, textAlign: 'center', marginTop: 40, paddingHorizontal: 20 },
  avatar: { width: 44, height: 44, borderRadius: 22, alignItems: 'center', justifyContent: 'center' },
  avatarText: { color: '#0B0B12', fontWeight: '900', fontSize: 15 },
  name: { color: c.text, fontSize: 16, fontWeight: '800' },
  degree: { color: c.accent, fontSize: 12, fontWeight: '700' },
  headline: { color: c.text, fontSize: 13, opacity: 0.85 },
  score: { color: c.dim, fontWeight: '800', fontSize: 13 },
  tags: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  pill: { fontSize: 11.5, fontWeight: '800', borderRadius: radius.pill, paddingHorizontal: 9, paddingVertical: 3, overflow: 'hidden' },
  reason: { color: c.dim, fontSize: 12.5, lineHeight: 17 },
  btnRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 4 },
  btn: { borderWidth: 1, borderColor: c.border, borderRadius: radius.sm, paddingHorizontal: 12, paddingVertical: 8 },
  btnPrimary: { backgroundColor: c.accent, borderColor: c.accent },
  btnText: { color: c.accent, fontWeight: '700', fontSize: 13 },
  sheetHead: { flexDirection: 'row', alignItems: 'center', gap: 10, padding: 16, borderBottomWidth: 1, borderColor: c.border },
  rowBetween: { flexDirection: 'row', justifyContent: 'space-between' },
  label: { color: c.text, fontWeight: '800' },
  box: { backgroundColor: c.cardHi, color: c.text, borderRadius: radius.sm, padding: 10, minHeight: 80, textAlignVertical: 'top', borderWidth: 1, borderColor: c.border },
});
