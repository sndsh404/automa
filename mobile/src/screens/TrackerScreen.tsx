import { useCallback, useEffect, useMemo, useState } from 'react';
import { FlatList, Pressable, RefreshControl, StyleSheet, Text, TextInput, View } from 'react-native';
import { api, Application } from '../api';
import { c } from '../theme';
import Badges from '../Badges';
import JobMenu, { MenuJob } from '../JobMenu';
import type { BrowseTarget } from './BrowserScreen';

const STATUS_COLOR: Record<string, string> = {
  unconfirmed: c.warn, submitted: c.good, interview: c.accent, offer: c.good, rejected: c.bad, failed: c.bad,
  needs_input: c.warn, needs_review: c.warn, manual: c.warn, queued: c.dim, tailoring: c.dim, filling: c.dim,
  approved: c.accent, submitting: c.accent, skipped: c.dim,
};
const FILTERS = ['all', 'active', 'submitted', 'interview', 'offer', 'rejected'];
const ACTIVE = new Set(['unconfirmed', 'queued', 'tailoring', 'filling', 'needs_review', 'manual', 'approved', 'submitting']);

export default function TrackerScreen({ onBrowse, refresh }: { onBrowse: (t: BrowseTarget) => void; refresh?: number }) {
  const [menu, setMenu] = useState<MenuJob | null>(null);
  const [apps, setApps] = useState<Application[]>([]);
  const [filter, setFilter] = useState('all');
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [mailMsg, setMailMsg] = useState('');
  const [q, setQ] = useState('');

  const load = useCallback(async () => {
    try {
      setApps(await api.applications());
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => {
    load();
  }, [load, refresh]); // reloads in place: your scroll position stays

  const shown = useMemo(
    () => {
      const words = q.toLowerCase().split(/\s+/).filter(Boolean);
      return apps.filter((a) => (filter === 'all' || (filter === 'active' ? ACTIVE.has(a.status) : a.status === filter)) &&
        words.every((w) => [a.company, a.title, a.status.replace('_', ' '), a.last_email ?? ''].join(' ').toLowerCase().includes(w)));
    },
    [apps, filter, q],
  );
  const counts = useMemo(() => {
    const m: Record<string, number> = {};
    apps.forEach((a) => (m[a.status] = (m[a.status] ?? 0) + 1));
    return m;
  }, [apps]);

  const syncMail = async () => {
    setMailMsg('Checking email…');
    try {
      const r = await api.runMail();
      setMailMsg(!r.enabled ? 'Email sync is off: add GMAIL_APP_PASSWORD to .env on the laptop'
        : r.error ? `Email check failed: ${r.error}` : `Checked ${r.checked} new email(s), updated ${r.updated}`);
      load();
    } catch (e) {
      setMailMsg((e as Error).message);
    }
  };

  const mark = async (jobId: string, status: string) => {
    await api.setStatus(jobId, status);
    setOpen(null);
    load();
  };

  return (
    <View style={{ flex: 1 }}>
      <View style={s.stats}>
        <Stat n={apps.length} label="total" />
        <Stat n={counts.submitted ?? 0} label="submitted" />
        <Stat n={counts.interview ?? 0} label="interviews" />
        <Stat n={counts.offer ?? 0} label="offers" />
      </View>
      <View style={s.searchWrap}>
        <TextInput style={s.search} value={q} onChangeText={setQ} placeholder="Search company, role, status, email…"
          placeholderTextColor={c.dim} clearButtonMode="while-editing" autoCorrect={false} returnKeyType="search" />
        {!!q && <Pressable onPress={() => setQ('')} hitSlop={10}><Text style={s.clear}>✕</Text></Pressable>}
      </View>
      <Pressable onPress={syncMail} style={s.mailRow}>
        <Text style={s.mailText}>{mailMsg || 'Updates from your Gmail every 30 min · tap to check now'}</Text>
      </Pressable>
      <View style={s.filters}>
        {FILTERS.map((f) => (
          <Pressable key={f} onPress={() => setFilter(f)} style={[s.chip, filter === f && s.chipOn]}>
            <Text style={[s.chipText, filter === f && { color: '#0B0E13' }]}>{f}</Text>
          </Pressable>
        ))}
      </View>
      <FlatList
        contentContainerStyle={{ padding: 16, gap: 8 }}
        data={shown}
        keyboardShouldPersistTaps="handled"
        keyExtractor={(a) => a.job_id}
        refreshControl={<RefreshControl refreshing={loading} onRefresh={() => { setLoading(true); load(); }} tintColor={c.accent} />}
        ListEmptyComponent={<Text style={s.empty}>{q ? `Nothing matches "${q}".` : 'No applications yet. Swipe right on a match to start.'}</Text>}
        renderItem={({ item }) => (
          <Pressable style={s.row} onPress={() => setOpen(open === item.job_id ? null : item.job_id)}>
            <View style={{ flex: 1 }}>
              <Text style={s.company}>{item.company}</Text>
              <Text style={s.title} numberOfLines={1}>{item.title}</Text>
              <View style={{ marginTop: 6 }}><Badges swipe={item.swipe} priority={item.priority} score={item.score} pref={item.pref_rank} people={item.people} /></View>
              <Text style={s.date}>{new Date(item.updated_at * 1000).toLocaleDateString()}</Text>
              {!!item.last_email && (
                <Text style={s.email} numberOfLines={open === item.job_id ? 4 : 1}>
                  ✉ {item.last_email.split('|')[0]}: {item.last_email.split('|').slice(1).join('|')}
                </Text>
              )}
            </View>
            <Text style={[s.status, { color: STATUS_COLOR[item.status] ?? c.dim }]}>{item.status.replace('_', ' ')}</Text>
            {open === item.job_id && (
              <View style={s.actions}>
                {['interview', 'offer', 'rejected', 'submitted'].map((st) => (
                  <Pressable key={st} style={s.action} onPress={() => mark(item.job_id, st)}>
                    <Text style={s.actionText}>{st}</Text>
                  </Pressable>
                ))}
                <Pressable style={s.action} onPress={() => onBrowse({ url: item.url, jobId: item.job_id, company: item.company })}>
                  <Text style={s.actionText}>open</Text>
                </Pressable>
                <Pressable style={[s.action, { borderColor: c.warn }]}
                  onPress={() => setMenu({ id: item.job_id, company: item.company, title: item.title, swipe: item.swipe })}>
                  <Text style={[s.actionText, { color: c.warn }]}>unlike / flag…</Text>
                </Pressable>
              </View>
            )}
          </Pressable>
        )}
      />
      <JobMenu job={menu} onClose={() => setMenu(null)} onDone={(what) => { setMailMsg(what); setOpen(null); load(); }} />
    </View>
  );
}

const Stat = ({ n, label }: { n: number; label: string }) => (
  <View style={{ alignItems: 'center', flex: 1 }}>
    <Text style={{ color: c.text, fontSize: 22, fontWeight: '800' }}>{n}</Text>
    <Text style={{ color: c.dim, fontSize: 11 }}>{label}</Text>
  </View>
);

const s = StyleSheet.create({
  searchWrap: { flexDirection: 'row', alignItems: 'center', gap: 8, marginHorizontal: 16, marginTop: 12, backgroundColor: c.card,
    borderRadius: 12, borderWidth: 1, borderColor: c.border, paddingHorizontal: 12 },
  search: { flex: 1, color: c.text, paddingVertical: 10, fontSize: 14 },
  clear: { color: c.dim, fontSize: 14, fontWeight: '700' },
  mailRow: { paddingHorizontal: 16, paddingTop: 10 },
  mailText: { color: c.dim, fontSize: 12 },
  email: { color: c.accent, fontSize: 12, marginTop: 4 },
  stats: { flexDirection: 'row', paddingVertical: 14, borderBottomWidth: 1, borderColor: c.border },
  filters: { flexDirection: 'row', flexWrap: 'wrap', gap: 6, paddingHorizontal: 16, paddingTop: 12 },
  chip: { borderWidth: 1, borderColor: c.border, borderRadius: 14, paddingHorizontal: 10, paddingVertical: 5 },
  chipOn: { backgroundColor: c.accent, borderColor: c.accent },
  chipText: { color: c.dim, fontSize: 12, textTransform: 'capitalize' },
  empty: { color: c.dim, textAlign: 'center', marginTop: 60 },
  row: { backgroundColor: c.card, borderRadius: 12, padding: 14, flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', borderWidth: 1, borderColor: c.border },
  company: { color: c.dim, fontSize: 12, fontWeight: '600' },
  title: { color: c.text, fontSize: 15, fontWeight: '600' },
  date: { color: c.dim, fontSize: 11, marginTop: 2 },
  status: { fontSize: 12, fontWeight: '700', textTransform: 'capitalize' },
  actions: { width: '100%', flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginTop: 10 },
  action: { borderWidth: 1, borderColor: c.border, borderRadius: 8, paddingHorizontal: 10, paddingVertical: 6 },
  actionText: { color: c.accent, fontSize: 12, textTransform: 'capitalize' },
});
