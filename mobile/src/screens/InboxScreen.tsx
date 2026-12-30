import { useCallback, useEffect, useMemo, useState } from 'react';
import { FlatList, Linking, Pressable, RefreshControl, StyleSheet, Text, TextInput, View } from 'react-native';
import { api, fileUrl, InboxItem } from '../api';
import type { BrowseTarget } from './BrowserScreen';
import { c } from '../theme';
import Badges from '../Badges';
import JobMenu, { MenuJob } from '../JobMenu';

const KIND_LABEL: Record<string, string> = {
  question: 'Question',
  review_draft: 'Draft to review',
  manual_step: 'Your turn',
};

// Also recognize unresolved cards created before finish_reason was added.
function finishReason(i: InboxItem): string {
  if (i.kind === 'manual_step') return 'Manual application';
  if (i.kind !== 'review_draft') return '';
  const reason = i.payload?.finish_reason;
  if (reason === 'captcha' || (!reason && /showed a CAPTCHA on Submit|CAPTCHA on the page/i.test(i.body))) return 'CAPTCHA';
  if (reason === 'verification' || (!reason && /emailed you a verification code/i.test(i.body))) return 'Verification code';
  return reason === 'form' || /so it was NOT sent|site rejected it, NOT sent/i.test(i.body) ? 'Check form' : '';
}

export default function InboxScreen({ onCount, onOpenDraft, onBrowse, refresh }: {
  onCount: (n: number) => void;
  onOpenDraft: (jobId: string) => void;
  onBrowse: (t: BrowseTarget) => void;
  refresh?: number; // bumped after a review / the browser closes: reload in place, keep your scroll position
}) {
  const [items, setItems] = useState<InboxItem[]>([]);
  const [menu, setMenu] = useState<MenuJob | null>(null);
  const [toast, setToast] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [finishOnly, setFinishOnly] = useState(false);
  const [q, setQ] = useState('');

  const load = useCallback(
    () =>
      api
        .inbox()
        .then((data) => {
          // the server sends what you starred / liked first, then by priority and fit; keep that order
          // and only lift drafts and "your turn" steps (applications waiting on you) above stray questions
          data.sort((a, b) => Number(b.kind !== 'question') - Number(a.kind !== 'question'));
          setItems(data);
          onCount(data.length);
          setError('');
        })
        .catch((e: Error) => setError(e.message))
        .finally(() => setLoading(false)),
    [onCount],
  );

  useEffect(() => {
    load();
  }, [load, refresh]);

  const done = async (id: number, action: string, answer = '') => {
    await api.resolve(id, action, answer);
    load();
  };

  const pending = useMemo(() => items.filter(finishReason).sort((a, b) => b.id - a.id), [items]);
  const shown = useMemo(() => {
    const words = q.toLowerCase().split(/\s+/).filter(Boolean);
    const source = finishOnly ? pending : items;
    if (!words.length) return source;
    return source.filter((i) => {
      const hay = [finishReason(i), i.company, i.job_title, i.title, i.body, KIND_LABEL[i.kind] ?? i.kind].join(' ').toLowerCase();
      return words.every((w) => hay.includes(w));
    });
  }, [items, q, pending, finishOnly]);

  const openMenu = useCallback((i: InboxItem) =>
    setMenu({ id: i.job_id, company: i.company, title: i.job_title, swipe: i.swipe }), []);

  return (
    <View style={{ flex: 1 }}>
      {!!toast && <Text style={s.toast}>{toast}</Text>}
      <View style={s.searchWrap}>
        <TextInput style={s.search} value={q} onChangeText={setQ} placeholder="Search company, role, question…"
          placeholderTextColor={c.dim} clearButtonMode="while-editing" autoCorrect={false} returnKeyType="search" />
        {!!q && <Pressable onPress={() => setQ('')} hitSlop={10}><Text style={s.clear}>✕</Text></Pressable>}
      </View>
      <View style={[s.kindRow, { marginHorizontal: 16, marginTop: 10 }]}>
        {[false, true].map((only) => (
          <Pressable key={String(only)} accessibilityRole="button" accessibilityState={{ selected: finishOnly === only }}
            style={finishOnly === only ? s.primary : s.ghost} onPress={() => setFinishOnly(only)}>
            <Text style={finishOnly === only ? s.primaryText : s.ghostText}>
              {only ? `Finish on site (${pending.length})` : 'All'}
            </Text>
          </Pressable>
        ))}
      </View>
      <FlatList
        key={finishOnly ? 'finish' : 'all'}
        keyboardShouldPersistTaps="handled"
        contentContainerStyle={{ padding: 16, gap: 12 }}
        data={shown}
        keyExtractor={(i) => String(i.id)}
        refreshControl={<RefreshControl refreshing={loading} onRefresh={() => { setLoading(true); load(); }} tintColor={c.accent} />}
        ListEmptyComponent={
          <Text style={s.empty}>{error || (q ? `Nothing matches "${q}".` : finishOnly ? 'No applications waiting for you on site.' : 'Nothing needs you right now. The agent is working.')}</Text>
        }
        renderItem={({ item }) => <Card item={item} onDone={done} onOpenDraft={onOpenDraft} onBrowse={onBrowse} onMenu={openMenu} />}
      />
      <JobMenu job={menu} onClose={() => setMenu(null)}
        onDone={(what) => { setToast(what); setTimeout(() => setToast(''), 2500); load(); }} />
    </View>
  );
}

function Card({ item, onDone, onOpenDraft, onBrowse, onMenu }: {
  item: InboxItem;
  onDone: (id: number, action: string, answer?: string) => void;
  onOpenDraft: (jobId: string) => void;
  onBrowse: (t: BrowseTarget) => void;
  onMenu: (i: InboxItem) => void;
}) {
  const [text, setText] = useState('');
  const more = !!item.job_id && (
    <Pressable onPress={() => onMenu(item)} hitSlop={10} style={s.more}><Text style={s.moreText}>⋯</Text></Pressable>
  );

  const reason = finishReason(item);
  const url = item.payload?.url || item.url;
  if (reason && item.kind === 'review_draft' && url) {
    return (
      <View style={[s.card, { borderColor: c.warn }]}>
        <View style={s.kindRow}>
          <Text style={[s.kind, { flex: 1, color: c.warn }]}>{reason} / Not sent</Text>
          {more}
        </View>
        <Text style={s.title}>{item.company} / {item.job_title}</Text>
        <Text style={s.body}>{reason === 'CAPTCHA' ? 'Tap Fill, check your answers and complete the CAPTCHA on the site.' : item.body}</Text>
        <View style={s.row}>
          <Pressable style={s.ghost} onPress={() => onOpenDraft(item.job_id)}>
            <Text style={s.ghostText}>Review draft</Text>
          </Pressable>
          <Pressable style={s.primary} onPress={() => onBrowse({ url, jobId: item.job_id, company: item.company, role: item.job_title })}>
            <Text style={s.primaryText}>Finish on site</Text>
          </Pressable>
        </View>
      </View>
    );
  }

  if (item.kind === 'review_draft') {
    return (
      <Pressable style={[s.card, s.draftCard]} onPress={() => onOpenDraft(item.job_id)}>
        <View style={s.kindRow}>
          <Text style={[s.kind, { flex: 1 }]}>{KIND_LABEL.review_draft} · {item.company}</Text>
          {more}
        </View>
        <Text style={s.title}>{item.job_title || item.body}</Text>
        <Badges swipe={item.swipe} priority={item.priority} score={item.score} pref={item.pref_rank} people={item.people} />
        {item.title.startsWith('Fix') && <Text style={[s.body, { color: c.warn }]}>{item.body}</Text>}
        <Text style={s.cta}>Review, edit and approve ›</Text>
      </Pressable>
    );
  }

  return (
    <View style={s.card}>
      <View style={s.kindRow}>
        <Text style={[s.kind, { flex: 1 }]}>{KIND_LABEL[item.kind] ?? item.kind}{item.company ? ` · ${item.company}` : ''}</Text>
        {item.kind !== 'question' && more}
      </View>
      <Text style={s.title}>{item.kind === 'manual_step' && item.job_title ? item.job_title : item.title}</Text>
      {item.kind !== 'question' && <Badges swipe={item.swipe} priority={item.priority} score={item.score} pref={item.pref_rank} people={item.people} />}

      {item.kind === 'question' && (
        <>
          {!!item.body && <Text style={s.body}>{item.body}</Text>}
          {item.options?.length > 0 && (
            <View style={s.options}>
              {item.options.map((o) => (
                <Pressable key={o} style={s.option} onPress={() => onDone(item.id, 'answer', o)}>
                  <Text style={s.optionText}>{o}</Text>
                </Pressable>
              ))}
            </View>
          )}
          <TextInput
            style={s.input}
            placeholder={item.options?.length ? 'Or type an answer' : 'Your answer (remembered for future applications)'}
            placeholderTextColor={c.dim}
            value={text}
            onChangeText={setText}
          />
          <View style={s.row}>
            <Pressable style={s.primary} disabled={!text.trim()} onPress={() => onDone(item.id, 'answer', text.trim())}>
              <Text style={s.primaryText}>Save</Text>
            </Pressable>
          </View>
        </>
      )}

      {item.kind === 'manual_step' && (
        <>
          <Text style={s.body}>{item.body}</Text>
          <View style={s.row}>
            <Pressable style={s.ghost} onPress={() => Linking.openURL(fileUrl(`/applications/${encodeURIComponent(item.job_id)}/resume`))}>
              <Text style={s.ghostText}>Resume PDF</Text>
            </Pressable>
            <Pressable style={s.ghost} onPress={() => onDone(item.id, 'done')}>
              <Text style={s.ghostText}>I applied</Text>
            </Pressable>
            <Pressable style={s.primary}
              onPress={() => onBrowse({ url: item.payload?.url || item.url || '', jobId: item.job_id, company: item.company, role: item.job_title })}>
              <Text style={s.primaryText}>Finish on site</Text>
            </Pressable>
          </View>
        </>
      )}
    </View>
  );
}

const s = StyleSheet.create({
  searchWrap: { flexDirection: 'row', alignItems: 'center', gap: 8, marginHorizontal: 16, marginTop: 12, backgroundColor: c.card,
    borderRadius: 12, borderWidth: 1, borderColor: c.border, paddingHorizontal: 12 },
  search: { flex: 1, color: c.text, paddingVertical: 10, fontSize: 14 },
  clear: { color: c.dim, fontSize: 14, fontWeight: '700' },
  empty: { color: c.dim, textAlign: 'center', marginTop: 80, paddingHorizontal: 24 },
  card: { backgroundColor: c.card, borderRadius: 16, padding: 16, borderWidth: 1, borderColor: c.border, gap: 10 },
  draftCard: { borderColor: c.accent },
  kindRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  more: { paddingHorizontal: 8, paddingVertical: 2, borderRadius: 8, backgroundColor: c.cardHi },
  moreText: { color: c.text, fontSize: 16, fontWeight: '900', lineHeight: 18 },
  toast: { color: c.good, textAlign: 'center', paddingTop: 8, fontWeight: '700' },
  kind: { color: c.accent, fontSize: 12, fontWeight: '700', textTransform: 'uppercase', letterSpacing: 0.5 },
  title: { color: c.text, fontSize: 16, fontWeight: '600', lineHeight: 22 },
  body: { color: c.dim, fontSize: 13 },
  cta: { color: c.good, fontWeight: '700' },
  options: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  option: { borderWidth: 1, borderColor: c.border, backgroundColor: c.cardHi, borderRadius: 10, paddingHorizontal: 12, paddingVertical: 8 },
  optionText: { color: c.text, fontSize: 13 },
  input: { backgroundColor: c.cardHi, color: c.text, borderRadius: 10, padding: 12, borderWidth: 1, borderColor: c.border, textAlignVertical: 'top' },
  row: { flexDirection: 'row', justifyContent: 'flex-end', gap: 10, flexWrap: 'wrap' },
  primary: { backgroundColor: c.accent, borderRadius: 10, paddingHorizontal: 16, paddingVertical: 10 },
  primaryText: { color: '#0B0E13', fontWeight: '700' },
  ghost: { borderRadius: 10, paddingHorizontal: 14, paddingVertical: 10, borderWidth: 1, borderColor: c.border },
  ghostText: { color: c.accent, fontWeight: '600' },
});
