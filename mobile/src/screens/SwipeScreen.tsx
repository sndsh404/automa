import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator, Animated, Dimensions, Linking, PanResponder, Pressable, ScrollView, StyleSheet, Text, TextInput, View,
} from 'react-native';
import { api, Job } from '../api';
import { avatarColor, c, glass, radius, scoreColor } from '../theme';
import type { BrowseTarget } from './BrowserScreen';
import JobMenu, { MenuJob } from '../JobMenu';
import { GlassFill } from '../Aurora';

const W = Dimensions.get('window').width;
const THRESHOLD = W * 0.28;

export default function SwipeScreen({ onBrowse }: { onBrowse: (t: BrowseTarget) => void }) {
  const [jobs, setJobs] = useState<Job[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [progress, setProgress] = useState<{ applied_today: number; target: number } | null>(null);
  const [adding, setAdding] = useState(false);
  const [link, setLink] = useState('');
  const [menu, setMenu] = useState<MenuJob | null>(null);

  // The gesture only records a decision; an effect applies it with the latest state.
  const [pending, setPending] = useState<{ dir: 'right' | 'left' | 'super'; n: number } | null>(null);
  const handled = useRef(0);
  const [{ pos, pan }] = useState(() => {
    const value = new Animated.ValueXY();
    const responder = PanResponder.create({
      // sideways drags only: the card scrolls up and down, and ★ is a button
      onMoveShouldSetPanResponder: (_, g) => Math.abs(g.dx) > 10 && Math.abs(g.dx) > Math.abs(g.dy) * 1.5,
      onPanResponderTerminationRequest: () => false,
      onPanResponderMove: Animated.event([null, { dx: value.x, dy: value.y }], { useNativeDriver: false }),
      onPanResponderTerminate: () => Animated.spring(value, { toValue: { x: 0, y: 0 }, useNativeDriver: false }).start(),
      onPanResponderRelease: (_, g) => {
        const dir = g.dx > THRESHOLD ? 'right' : g.dx < -THRESHOLD ? 'left' : null;
        if (dir) setPending({ dir, n: Date.now() });
        else Animated.spring(value, { toValue: { x: 0, y: 0 }, useNativeDriver: false }).start();
      },
    });
    return { pos: value, pan: responder };
  });
  const load = useCallback(
    () =>
      Promise.all([api.feed(), api.stats()])
        .then(([feed, stats]) => {
          setError('');
          setJobs(feed);
          setProgress({ applied_today: stats.applied_today, target: stats.target });
        })
        .catch((e: Error) => setError(e.message))
        .finally(() => setLoading(false)),
    [],
  );

  useEffect(() => {
    load();
  }, [load]);

  const busy = useRef(false);
  const decide = useCallback(
    (direction: 'right' | 'left' | 'super') => {
      const job = jobs[0];
      if (!job || busy.current) return;
      busy.current = true;
      const toX = direction === 'left' ? -W * 1.5 : W * 1.5;
      Animated.timing(pos, { toValue: { x: toX, y: direction === 'super' ? -400 : 0 }, duration: 200, useNativeDriver: false })
        .start(() => {
          pos.setValue({ x: 0, y: 0 });
          busy.current = false;
          setJobs((j) => j.slice(1));
          if (jobs.length <= 3) load();
        });
      api.swipe(job.id, direction).then(setProgress).catch((e) => setError(e.message));
    },
    [jobs, pos, load],
  );

  useEffect(() => {
    if (pending && pending.n !== handled.current) {
      handled.current = pending.n;
      decide(pending.dir);
    }
  }, [pending, decide]);

  const rotate = pos.x.interpolate({ inputRange: [-W, 0, W], outputRange: ['-12deg', '0deg', '12deg'] });
  const likeOpacity = pos.x.interpolate({ inputRange: [0, THRESHOLD], outputRange: [0, 1], extrapolate: 'clamp' });
  const nopeOpacity = pos.x.interpolate({ inputRange: [-THRESHOLD, 0], outputRange: [1, 0], extrapolate: 'clamp' });

  if (loading && !jobs.length) return <Center><ActivityIndicator color={c.accent} /></Center>;
  if (error && !jobs.length)
    return (
      <Center>
        <Text style={s.dim}>{error}</Text>
        <Btn label="Retry" onPress={() => { setLoading(true); load(); }} />
      </Center>
    );

  const job = jobs[0];
  return (
    <View style={s.wrap}>
      {progress && (
        <View style={s.progressRow}>
          <View style={s.progressPill}>
            <GlassFill />
            <Text style={s.progressLabel}>Applied today</Text>
            <View style={s.bar}>
              <View style={[s.barFill, { width: `${Math.min(100, (100 * progress.applied_today) / progress.target)}%` }]} />
            </View>
            <Text style={s.progressNum}>{progress.applied_today}/{progress.target}</Text>
          </View>
          <Pressable style={s.addBtn} onPress={() => setAdding(!adding)}><Text style={s.addBtnText}>{adding ? 'Close' : '+ Link'}</Text></Pressable>
        </View>
      )}
      {adding && (
        <View style={s.addRow}>
          <TextInput style={s.addInput} value={link} onChangeText={setLink} autoCapitalize="none" autoCorrect={false}
            placeholder="Paste a Handshake / LinkedIn / career-page link" placeholderTextColor={c.dim} />
          <Btn label="Add" onPress={() =>
            api.addJob(link.trim())
              .then((r) => { setAdding(false); setLink(''); setError(`Added ${r.company}: drafting it now`); })
              .catch((e: Error) => setError(e.message))} />
          <Btn label="Browse Handshake" onPress={() => { setAdding(false); onBrowse({ url: 'https://app.joinhandshake.com/stu/postings' }); }} />
          <Btn label="Browse hiring.cafe" onPress={() => { setAdding(false); onBrowse({ url: 'https://hiring.cafe' }); }} />
        </View>
      )}
      {!!error && jobs.length > 0 && <Text style={[s.dim, { marginBottom: 8 }]}>{error}</Text>}
      {!job ? (
        <Center>
          <Text style={s.text}>No more matches right now.</Text>
          <Btn label="Find more" onPress={() => api.runDiscover().then(load).catch((e) => setError(e.message))} />
        </Center>
      ) : (
        <Animated.View
          {...pan.panHandlers}
          style={[s.card, { transform: [{ translateX: pos.x }, { translateY: pos.y }, { rotate }] }]}
        >
          <GlassFill intensity={70} />
          <Animated.Text style={[s.stamp, s.like, { opacity: likeOpacity }]}>APPLY</Animated.Text>
          <Animated.Text style={[s.stamp, s.nope, { opacity: nopeOpacity }]}>PASS</Animated.Text>
          <View style={s.cardHead}>
            <View style={[s.avatar, { backgroundColor: avatarColor(job.company || '?') }]}>
              <Text style={s.avatarText}>{(job.company || '?').trim().charAt(0).toUpperCase()}</Text>
            </View>
            <View style={{ flex: 1 }}>
              <Text style={s.company} numberOfLines={1}>{job.company}</Text>
              <Text style={s.meta} numberOfLines={1}>
                {[job.locations?.slice(0, 2).join(' · '), job.terms?.[0]].filter(Boolean).join('  ·  ')}
              </Text>
            </View>
            <View style={[s.score, { borderColor: scoreColor(job.score) }]}>
              <Text style={[s.scoreText, { color: scoreColor(job.score) }]}>{Math.round(job.score)}</Text>
            </View>
          </View>
          <ScrollView style={{ flex: 1 }} contentContainerStyle={{ paddingBottom: 8 }} showsVerticalScrollIndicator={false}>
          <Text style={s.title}>{job.title}</Text>
          {(() => {
            const f = focus(job.reasons);
            return f ? (
              <View style={[s.focus, f.neuro && { backgroundColor: c.tealSoft, borderColor: c.teal }]}>
                <Text style={[s.focusText, f.neuro && { color: c.teal }]}>{f.label}</Text>
              </View>
            ) : null;
          })()}
          <View style={s.tags}>
            {job.reasons.filter((r) => !isFocus(r)).map((r) => {
              const caution = r.startsWith('Caution') || r.startsWith('Juniors') || r.startsWith('Big company');
              return <Text key={r} style={[s.tag, caution && { backgroundColor: c.warnSoft, color: c.warn }]}>{r}</Text>;
            })}
          </View>
          <Text style={s.desc}>{job.description || 'No description in the listing. Tap ↗ to read the posting.'}</Text>
          </ScrollView>
        </Animated.View>
      )}
      {job && (
        <View style={s.actions}>
          <Round label="⚑" color={c.warn} size={44} name="Flag this posting"
            onPress={() => setMenu({ id: job.id, company: job.company, title: job.title })} />
          <Round label="✕" color={c.bad} size={64} name="Pass" onPress={() => decide('left')} />
          <Round label="★" color={c.warn} size={52} name="Star: top priority" onPress={() => decide('super')} />
          <Round label="✓" color={c.good} size={64} name="Apply" onPress={() => decide('right')} />
          <Round label="↗" color={c.accent} size={44} name="Open posting" onPress={() => Linking.openURL(job.url)} />
        </View>
      )}
      <JobMenu job={menu} inFeed onClose={() => setMenu(null)}
        onDone={(what) => { setError(what); setJobs((j) => j.filter((x) => x.id !== menu?.id)); }} />
    </View>
  );
}

const Center = ({ children }: { children: React.ReactNode }) => <View style={s.center}>{children}</View>;
const Btn = ({ label, onPress }: { label: string; onPress: () => void }) => (
  <Pressable style={s.btn} onPress={onPress}><Text style={s.btnText}>{label}</Text></Pressable>
);
/** A round glass button; the glyph carries the color. */
const Round = ({ label, color, size, name, onPress }: {
  label: string; color: string; size: number; name: string; onPress: () => void;
}) => (
  <Pressable onPress={onPress} accessibilityLabel={name} hitSlop={6}
    style={({ pressed }) => [s.round, { width: size, height: size, borderRadius: size / 2 },
      pressed && { transform: [{ scale: 0.9 }], backgroundColor: 'rgba(255,255,255,0.16)' }]}>
    <GlassFill />
    <Text style={[s.roundText, { color, fontSize: Math.round(size * 0.4) }]}>{label}</Text>
  </Pressable>
);

// Where it sits on your role list ("Your list #1: AI + neuro") and its tier become one badge, not plain tags.
const isFocus = (r: string) => r.startsWith('Your list #') || r.startsWith('Top focus') || r.startsWith('Smaller, less-crowded');
const focus = (reasons: string[]) => {
  const list = reasons.find((r) => r.startsWith('Your list #'));
  const m = list?.match(/#(\d+): (.*)/);
  const tier = reasons.some((r) => r.startsWith('Top focus')) ? ' · top focus'
    : reasons.some((r) => r.startsWith('Smaller, less-crowded')) ? ' · less competition' : '';
  if (m) return { label: `◆ #${m[1]} ${m[2]}${tier}`, neuro: Number(m[1]) <= 3 };
  if (tier) return { label: `◆ ${tier.slice(3)}`, neuro: false };
  return null;
};

const s = StyleSheet.create({
  wrap: { flex: 1, paddingHorizontal: 16, paddingTop: 2 },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center', gap: 12 },
  progressRow: { flexDirection: 'row', alignItems: 'center', gap: 10, marginBottom: 12 },
  progressPill: {
    ...glass, flex: 1, flexDirection: 'row', alignItems: 'center', gap: 10, overflow: 'hidden',
    borderRadius: radius.pill, paddingHorizontal: 16, paddingVertical: 11,
  },
  progressLabel: { color: c.dim, fontSize: 12, fontWeight: '600' },
  progressNum: { color: c.text, fontSize: 13, fontWeight: '800' },
  addBtn: { ...glass, borderRadius: radius.pill, paddingHorizontal: 16, paddingVertical: 11 },
  addBtnText: { color: c.accent, fontWeight: '800', fontSize: 13 },
  addRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginBottom: 12, alignItems: 'center' },
  addInput: { ...glass, width: '100%', color: c.text, borderRadius: radius.md, padding: 12 },
  bar: { flex: 1, height: 6, backgroundColor: 'rgba(255,255,255,0.10)', borderRadius: 3, overflow: 'hidden' },
  barFill: { height: 6, backgroundColor: c.good, borderRadius: 3 },
  card: {
    ...glass, flex: 1, backgroundColor: 'rgba(20,22,38,0.40)', borderRadius: radius.xl, padding: 20,
    overflow: 'hidden',
  },
  cardHead: { flexDirection: 'row', alignItems: 'center', gap: 12, marginBottom: 14 },
  avatar: { width: 46, height: 46, borderRadius: 14, alignItems: 'center', justifyContent: 'center' },
  avatarText: { color: '#0B0B12', fontSize: 20, fontWeight: '900' },
  company: { color: c.text, fontSize: 16, fontWeight: '700' },
  meta: { color: c.dim, fontSize: 12.5, marginTop: 2 },
  title: { color: c.text, fontSize: 22, fontWeight: '800', letterSpacing: -0.4, lineHeight: 28, marginBottom: 12 },
  score: {
    width: 52, height: 52, borderRadius: 26, borderWidth: 2.5, alignItems: 'center', justifyContent: 'center',
    backgroundColor: 'rgba(255,255,255,0.06)',
  },
  scoreText: { fontSize: 18, fontWeight: '900' },
  focus: {
    alignSelf: 'flex-start', backgroundColor: c.accentSoft, borderColor: 'rgba(163,148,255,0.45)', borderWidth: 1,
    borderRadius: radius.pill, paddingHorizontal: 12, paddingVertical: 6, marginBottom: 10,
  },
  focusText: { color: c.accent, fontSize: 12.5, fontWeight: '800' },
  tags: { flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginBottom: 14 },
  tag: {
    color: c.text, backgroundColor: 'rgba(255,255,255,0.08)', borderRadius: radius.pill, paddingHorizontal: 11,
    paddingVertical: 6, fontSize: 12, overflow: 'hidden', borderWidth: 1, borderColor: 'rgba(255,255,255,0.08)',
  },
  desc: { color: c.text, opacity: 0.78, fontSize: 14, lineHeight: 21 },
  stamp: {
    position: 'absolute', top: 26, zIndex: 2, fontSize: 28, fontWeight: '900', borderWidth: 3,
    paddingHorizontal: 10, paddingVertical: 4, borderRadius: 10,
  },
  like: { left: 22, color: c.good, borderColor: c.good, transform: [{ rotate: '-14deg' }] },
  nope: { right: 22, color: c.bad, borderColor: c.bad, transform: [{ rotate: '14deg' }] },
  actions: { flexDirection: 'row', justifyContent: 'center', alignItems: 'center', gap: 14, paddingTop: 14, paddingBottom: 4 },
  round: { ...glass, alignItems: 'center', justifyContent: 'center', overflow: 'hidden' },
  roundText: { fontWeight: '800' },
  btn: { backgroundColor: c.accent, paddingHorizontal: 18, paddingVertical: 11, borderRadius: radius.md },
  btnText: { color: '#0B0B12', fontWeight: '800' },
  dim: { color: c.dim, textAlign: 'center', paddingHorizontal: 20 },
  text: { color: c.text },
});
