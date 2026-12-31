import { checklist, issueAction, browserTarget, category, findTask, label, reason, type Target } from '../actions';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { FlatList, Linking, Pressable, RefreshControl, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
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

export default function InboxScreen({ onCount, onOpenDraft, onBrowse, refresh, target, onHandled }: {
  target: Target | null;
  onHandled: () => void;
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
  const [filter, setFilter] = useState('All');
  const [focus, setFocus] = useState<number | null>(null);
  const request = useRef(0);
  const [q, setQ] = useState('');

  const load = useCallback(
    () => {
      const id = ++request.current;
      return api.inbox().then(data => {
        if (request.current !== id) return;
        data.sort((a, b) => Number(b.kind !== 'question') - Number(a.kind !== 'question'));
        setItems(data);
        onCount(data.length);
        setError('');
        if (target) {
          const item = findTask(data, target);
          setFilter('All');
          setQ('');
          setFocus(item?.id ?? null);
          setToast(item ? '' : 'This alert is no longer active or has no unique match.');
          onHandled();
          if (!item) return;
          const browser = browserTarget(item);
          if (browser) onBrowse(browser);
          else if (item.kind === 'review_draft') onOpenDraft(item.job_id);
        } else {
          setFocus(old => data.some(i => i.id === old) ? old : null);
        }
      }).catch(e => {
        if (request.current === id) setError((e as Error).message);
      }).finally(() => {
        if (request.current === id) setLoading(false);
      });
    },
    [onCount, onBrowse, onHandled, onOpenDraft, target],
  );

  const invalidate = useCallback(() => { request.current++; }, []);
  useEffect(() => {
    load();
    return invalidate;
  }, [load, refresh, invalidate]);

  const done = async (id: number, action: string, answer = '') => {
    await api.resolve(id, action, answer);
    load();
  };

  const counts = useMemo(() => {
    const groups = new Map<string, number>([['All', items.length]]);
    for (const item of items) {
      const key = category(item);
      groups.set(key, (groups.get(key) ?? 0) + 1);
    }
    return Array.from(groups);
  }, [items]);
  const active = counts.some(([key]) => key === filter) ? filter : 'All';
  const shown = useMemo(() => {
    const words = q.toLowerCase().split(/\s+/).filter(Boolean);
    const source = focus !== null ? items.filter(i => i.id === focus)
      : active === 'All' ? items : items.filter(i => category(i) === active).sort((a, b) => b.id - a.id);
    if (!words.length) return source;
    return source.filter((i) => {
      const hay = [category(i), label(i), i.company, i.job_title, i.title, i.body, KIND_LABEL[i.kind] ?? i.kind].join(' ').toLowerCase();
      return words.every((w) => hay.includes(w));
    });
  }, [items, q, active, focus]);

  const openMenu = useCallback((i: InboxItem) =>
    setMenu({ id: i.job_id, company: i.company, title: i.job_title, swipe: i.swipe }), []);

  return (
    <View style={{ flex: 1 }}>
      <Text style={[s.title, { marginHorizontal: 16, marginTop: 8 }]}>Action Center</Text>
      {!!toast && <Pressable onPress={() => setToast('')}><Text style={s.toast}>{toast}</Text></Pressable>}
      {!!error && <Pressable onPress={load}><Text style={s.toast}>{error} · Tap to retry</Text></Pressable>}
      {focus !== null && <Pressable onPress={() => setFocus(null)}><Text style={s.toast}>Show all applications</Text></Pressable>}
      <View style={s.searchWrap}>
        <TextInput style={s.search} value={q} onChangeText={value => { setFocus(null); setQ(value); }} placeholder="Search company, role, question…"
          placeholderTextColor={c.dim} clearButtonMode="while-editing" autoCorrect={false} returnKeyType="search" />
        {!!q && <Pressable onPress={() => setQ('')} hitSlop={10}><Text style={s.clear}>✕</Text></Pressable>}
      </View>
      <View>
        <ScrollView horizontal showsHorizontalScrollIndicator={false}
          contentContainerStyle={{ paddingHorizontal: 16, paddingTop: 10, gap: 8 }}>
          {counts.map(([key, count]) => (
            <Pressable key={key} accessibilityRole="button" accessibilityState={{ selected: active === key && !focus }}
              style={active === key && !focus ? s.primary : s.ghost} onPress={() => { setFocus(null); setFilter(key); }}>
              <Text style={active === key && !focus ? s.primaryText : s.ghostText}>{key} ({count})</Text>
            </Pressable>
          ))}
        </ScrollView>
      </View>
      <FlatList
        key={focus ?? active}
        keyboardShouldPersistTaps="handled"
        contentContainerStyle={{ padding: 16, gap: 12 }}
        data={shown}
        keyExtractor={(i) => String(i.id)}
        refreshControl={<RefreshControl refreshing={loading} onRefresh={() => { setLoading(true); load(); }} tintColor={c.accent} />}
        ListEmptyComponent={
          <Text style={s.empty}>{error || (q ? `Nothing matches "${q}".` : 'Nothing needs you right now. The agent is working.')}</Text>
        }
        renderItem={({ item }) => <Card item={item} onDone={done} onOpenDraft={onOpenDraft} onBrowse={onBrowse} onMenu={openMenu} />}
      />
      <JobMenu job={menu} onClose={() => setMenu(null)}
        onDone={(what) => { setToast(what); setTimeout(() => setToast(''), 2500); load(); }} />
    </View>
  );
}

function Checklist({ item }: { item: InboxItem }) {
  const [open, setOpen] = useState(false);
  const { issues, total, complete } = checklist(item);
  if (!issues.length) return null;
  return (
    <View style={{ gap: 5 }}>
      <Pressable accessibilityRole="button" accessibilityState={{ expanded: open }} onPress={() => setOpen(!open)}>
        <Text style={[s.body, { color: c.warn }]}>
          {total > 0 ? complete + '/' + total + ' checked fields complete | ' : ''}
          {issues.length} to review {open ? '(hide)' : '(show)'}
        </Text>
      </Pressable>
      {open && issues.map((issue, index) => (
        <Text key={index} style={s.body}>
          {issue.group ? 'Page group ' + issue.group + ' | ' : ''}{issueAction[issue.kind] ?? 'Review'} - {issue.label}
        </Text>
      ))}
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

  const browser = browserTarget(item);
  if (item.kind === 'followup') {
    return (
      <View style={[s.card, { borderColor: c.warn }]}>
        <Text style={[s.kind, { color: c.warn }]}>{label(item)}</Text>
        <Text style={s.title}>{item.company} / {item.job_title}</Text>
        <Text style={s.body}>{item.body}</Text>
        {reason(item) !== 'confirmation' && <Text style={s.body}>Check your email for instructions and deadlines.</Text>}
        <Pressable style={s.ghost} onPress={() => onDone(item.id, reason(item) === 'confirmation' ? 'confirm' : 'dismiss')}>
          <Text style={s.ghostText}>{reason(item) === 'confirmation' ? 'I verified submission' : 'Mark task complete'}</Text>
        </Pressable>
      </View>
    );
  }
  if (browser && item.kind === 'review_draft') {
    return (
      <View style={[s.card, { borderColor: c.warn }]}>
        <View style={s.kindRow}>
          <Text style={[s.kind, { flex: 1, color: c.warn }]}>{label(item)} / Not sent</Text>
          {more}
        </View>
        <Text style={s.title}>{item.company} / {item.job_title}</Text>
        <Checklist item={item} />
        <Text style={s.body}>{reason(item) === 'captcha' ? 'Tap Fill, check your answers and complete the CAPTCHA on the site.' : item.body}</Text>
        <View style={s.row}>
          <Pressable style={s.ghost} onPress={() => onOpenDraft(item.job_id)}>
            <Text style={s.ghostText}>Review draft</Text>
          </Pressable>
          <Pressable style={s.primary} onPress={() => onBrowse(browser)}>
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
          <Text style={[s.kind, { flex: 1 }]}>{reason(item) === 'review' ? KIND_LABEL.review_draft : label(item)} · {item.company}</Text>
          {more}
        </View>
        <Text style={s.title}>{item.job_title || item.body}</Text>
        <Checklist item={item} />
        <Badges swipe={item.swipe} priority={item.priority} score={item.score} pref={item.pref_rank} people={item.people} />
        {item.title.startsWith('Fix') && <Text style={[s.body, { color: c.warn }]}>{item.body}</Text>}
        <Text style={s.cta}>Review, edit and approve ›</Text>
      </Pressable>
    );
  }

  return (
    <View style={s.card}>
      <View style={s.kindRow}>
        <Text style={[s.kind, { flex: 1 }]}>{item.kind === 'manual_step' ? label(item) : KIND_LABEL[item.kind] ?? item.kind}{item.company ? ` · ${item.company}` : ''}</Text>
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
          <Checklist item={item} />
          <Text style={s.body}>{item.body}</Text>
          <View style={s.row}>
            <Pressable style={s.ghost} onPress={() => Linking.openURL(fileUrl(`/applications/${encodeURIComponent(item.job_id)}/resume`))}>
              <Text style={s.ghostText}>Resume PDF</Text>
            </Pressable>
            <Pressable style={s.ghost} onPress={() => onDone(item.id, 'done')}>
              <Text style={s.ghostText}>I applied</Text>
            </Pressable>
            <Pressable style={s.primary} disabled={!browser} onPress={() => browser && onBrowse(browser)}>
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
