import { useCallback, useEffect, useState } from 'react';
import {
  ActivityIndicator, FlatList, Linking, Modal, Pressable, RefreshControl, ScrollView, StyleSheet, Text, View,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { api, CityEvent } from '../api';
import { c, radius } from '../theme';
import Aurora from '../Aurora';

const VIEWS = [
  { key: 'top', label: 'Worth going' }, { key: 'all', label: 'All' }, { key: 'saved', label: 'Saved' },
  { key: 'going', label: 'Going' }, { key: 'hidden', label: 'Hidden' },
] as const;

const when = (ts: number) => {
  if (!ts) return 'Date on the page';
  const d = new Date(ts * 1000);
  const day = d.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
  const time = d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
  return `${day} · ${time}`;
};
const scoreStyle = (s: number) => (s >= 60 ? { fg: c.good, bg: c.goodSoft } : s >= 30 ? { fg: c.warn, bg: c.warnSoft }
  : { fg: c.dim, bg: c.cardHi });

/** In-person San Francisco events from Luma, scored on your lanes: neurotech, biosignal, health, audio, hackathons. */
export default function EventsScreen({ onClose }: { onClose: () => void }) {
  const insets = useSafeAreaInsets();
  const [view, setView] = useState<(typeof VIEWS)[number]['key']>('top');
  const [items, setItems] = useState<CityEvent[]>([]);
  const [lastRun, setLastRun] = useState(0);
  const [loading, setLoading] = useState(true);
  const [open, setOpen] = useState<string | null>(null);
  const [msg, setMsg] = useState('');

  const load = useCallback(async () => {
    try {
      const r = await api.events(view);
      setItems(r.items);
      setLastRun(r.last_run);
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [view]);
  useEffect(() => {
    const t = setTimeout(load, 0);
    return () => clearTimeout(t);
  }, [load]);

  const mark = async (e: CityEvent, status: CityEvent['status']) => {
    const leaves = (view === 'top' || view === 'all') ? status === 'hidden' : status !== view;
    setItems((l) => (leaves ? l.filter((x) => x.id !== e.id) : l.map((x) => (x.id === e.id ? { ...x, status } : x))));
    await api.eventStatus(e.id, status).catch((err) => setMsg(err.message));
  };
  const findNew = async () => {
    setMsg('Looking for new events on Luma… (a few minutes; uses about $0.38 of Apify credit, skipped near the monthly limit)');
    try {
      await api.findEvents();
      setTimeout(load, 240000);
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
            <Text style={s.h}>Events in San Francisco</Text>
            <Text style={s.fine}>In person, next 5 weeks, from Luma · best for you first</Text>
          </View>
          <Pressable onPress={onClose} hitSlop={10}><Text style={s.link}>Close</Text></Pressable>
        </View>
        <FlatList
          data={items}
          keyExtractor={(e) => e.id}
          contentContainerStyle={{ padding: 14, gap: 10, paddingBottom: 40 + insets.bottom }}
          refreshControl={<RefreshControl refreshing={false} onRefresh={load} tintColor={c.accent} />}
          ListHeaderComponent={
            <View style={{ gap: 10, paddingBottom: 4 }}>
              <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 6 }}>
                {VIEWS.map((v) => (
                  <Pressable key={v.key} onPress={() => { setView(v.key); setLoading(true); }}
                    style={[s.chip, view === v.key && s.chipOn]}>
                    <Text style={[s.chipText, view === v.key && { color: '#0B0B12' }]}>{v.label}</Text>
                  </Pressable>
                ))}
              </ScrollView>
              <Text style={s.fine}>
                Scored on your lanes (neurotech, biosignal and health, accessibility, audio and speech, hackathons,
                AI research, careers). Crypto and pure parties rank lower. Updated every Sunday
                {lastRun ? ` · last ${new Date(lastRun * 1000).toLocaleDateString()}` : ''}.
              </Text>
              {!!msg && <Text style={s.msg}>{msg}</Text>}
            </View>
          }
          ListEmptyComponent={loading ? <ActivityIndicator color={c.accent} style={{ marginTop: 40 }} /> : (
            <Text style={s.empty}>{lastRun ? 'Nothing here yet.' : 'The first look runs a few minutes after the server starts.'}</Text>
          )}
          ListFooterComponent={!loading && (view === 'top' || view === 'all') ? (
            <Pressable onPress={findNew} style={s.footer}>
              <Text style={s.link}>Look for new events now</Text>
              <Text style={s.fine}>One Luma run through Apify (about $0.38).</Text>
            </Pressable>
          ) : undefined}
          renderItem={({ item: e }) => {
            const sc = scoreStyle(e.score);
            const expanded = open === e.id;
            return (
              <Pressable onPress={() => setOpen(expanded ? null : e.id)} style={s.card}>
                <View style={{ flexDirection: 'row', gap: 10, alignItems: 'flex-start' }}>
                  <View style={{ flex: 1 }}>
                    <Text style={s.when}>{when(e.starts_at)}</Text>
                    <Text style={s.name}>{e.title}</Text>
                    {!!(e.venue || e.hosts) && (
                      <Text style={s.fine} numberOfLines={1}>{[e.venue, e.hosts && `by ${e.hosts}`].filter(Boolean).join(' · ')}</Text>
                    )}
                  </View>
                  <Text style={[s.score, { color: sc.fg, backgroundColor: sc.bg }]}>{Math.round(e.score)}</Text>
                </View>
                <View style={s.tags}>
                  {e.status === 'saved' && <Text style={[s.pill, { color: c.warn, backgroundColor: c.warnSoft }]}>★ Saved</Text>}
                  {e.status === 'going' && <Text style={[s.pill, { color: c.good, backgroundColor: c.goodSoft }]}>✓ Going</Text>}
                  {!!e.price && <Text style={[s.pill, { color: c.teal, backgroundColor: c.tealSoft }]}>{e.price}</Text>}
                  {e.reasons.slice(0, 4).map((r) => <Text key={r} style={[s.pill, { color: c.dim, backgroundColor: c.cardHi }]}>{r}</Text>)}
                </View>
                {!!e.description && (
                  <Text style={s.desc} numberOfLines={expanded ? undefined : 2}>{e.description.replace(/^\[[^\]]*\]\s*/, '')}</Text>
                )}
                {expanded && !!e.address && <Text style={s.fine}>{e.address}</Text>}
                <View style={s.btns}>
                  <Btn label="Open on Luma" primary onPress={() => Linking.openURL(e.url)} />
                  {e.status !== 'going' && <Btn label="✓ Going" onPress={() => mark(e, 'going')} />}
                  {e.status === '' && <Btn label="★ Save" onPress={() => mark(e, 'saved')} />}
                  {(e.status === 'saved' || e.status === 'going') && <Btn label="Back to list" onPress={() => mark(e, '')} />}
                  {e.status === 'hidden' ? <Btn label="Unhide" onPress={() => mark(e, '')} />
                    : <Btn label="Not for me" quiet onPress={() => mark(e, 'hidden')} />}
                </View>
              </Pressable>
            );
          }}
        />
      </View>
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
  chip: { borderWidth: 1, borderColor: c.border, borderRadius: radius.pill, paddingHorizontal: 12, paddingVertical: 7, backgroundColor: c.card },
  chipOn: { backgroundColor: c.accent, borderColor: c.accent },
  chipText: { color: c.text, fontSize: 12.5, fontWeight: '700' },
  empty: { color: c.dim, textAlign: 'center', marginTop: 40, paddingHorizontal: 20 },
  card: { backgroundColor: c.card, borderRadius: radius.lg, padding: 14, gap: 8, borderWidth: 1, borderColor: c.border },
  when: { color: c.accent, fontSize: 12, fontWeight: '800' },
  name: { color: c.text, fontSize: 16, fontWeight: '800' },
  desc: { color: c.text, fontSize: 13, opacity: 0.85, lineHeight: 18 },
  score: { fontSize: 15, fontWeight: '900', borderRadius: radius.md, paddingHorizontal: 9, paddingVertical: 4, overflow: 'hidden', minWidth: 40, textAlign: 'center' },
  tags: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  pill: { fontSize: 11.5, fontWeight: '800', borderRadius: radius.pill, paddingHorizontal: 9, paddingVertical: 3, overflow: 'hidden' },
  btns: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 2, alignItems: 'center' },
  btn: { borderWidth: 1, borderColor: c.border, borderRadius: radius.sm, paddingHorizontal: 12, paddingVertical: 8 },
  btnPrimary: { backgroundColor: c.accent, borderColor: c.accent },
  btnText: { color: c.accent, fontWeight: '700', fontSize: 13 },
  footer: { alignItems: 'center', gap: 4, paddingVertical: 16 },
});
