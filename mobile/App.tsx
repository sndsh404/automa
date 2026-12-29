import * as Notifications from 'expo-notifications';
import { StatusBar } from 'expo-status-bar';
import { useCallback, useEffect, useState } from 'react';
import { Linking, Pressable, StyleSheet, Text, useWindowDimensions, View } from 'react-native';
import { SafeAreaProvider, useSafeAreaInsets } from 'react-native-safe-area-context';
import { loadSettings } from './src/api';
import { registerForPush } from './src/push';
import BrowserScreen, { BrowseTarget } from './src/screens/BrowserScreen';
import IdeasScreen from './src/screens/IdeasScreen';
import EventsScreen from './src/screens/EventsScreen';
import InboxScreen from './src/screens/InboxScreen';
import OpportunitiesScreen from './src/screens/OpportunitiesScreen';
import PeopleScreen from './src/screens/PeopleScreen';
import ProfileScreen from './src/screens/ProfileScreen';
import ReviewScreen from './src/screens/ReviewScreen';
import SwipeScreen from './src/screens/SwipeScreen';
import TrackerScreen from './src/screens/TrackerScreen';
import { c, radius } from './src/theme';

type Tab = 'swipe' | 'inbox' | 'tracker' | 'people' | 'profile';
const TABS: { key: Tab; label: string; icon: string }[] = [
  { key: 'swipe', label: 'Matches', icon: '♥' },
  { key: 'inbox', label: 'Inbox', icon: '✉' },
  { key: 'tracker', label: 'Tracker', icon: '▤' },
  { key: 'people', label: 'People', icon: '⚇' },
  { key: 'profile', label: 'Profile', icon: '◉' },
];

export default function App() {
  return (
    <SafeAreaProvider>
      <Shell />
    </SafeAreaProvider>
  );
}

function Shell() {
  // Android draws apps edge-to-edge (behind the status and navigation bars), so pad by the real insets.
  const insets = useSafeAreaInsets();
  const { width } = useWindowDimensions();
  const [tab, setTab] = useState<Tab>('swipe');
  const [ready, setReady] = useState(false);
  const [inboxCount, setInboxCount] = useState(0);
  const [epoch, setEpoch] = useState(0); // remount screens after reconnecting
  // after a review or the in-app browser closes, lists reload their data in place (no remount: scroll is kept)
  const [refresh, setRefresh] = useState(0);
  const bump = useCallback(() => setRefresh((r) => r + 1), []);
  const [reviewing, setReviewing] = useState<string | null>(null); // job id of the draft being reviewed
  const [browsing, setBrowsing] = useState<BrowseTarget | null>(null); // in-app browser (manual steps, Handshake)
  const [opps, setOpps] = useState(false); // fellowships & grants (button in the header, on every tab)
  const [cityEvents, setCityEvents] = useState(false); // events near you in San Francisco (header button)
  const [ideas, setIdeas] = useState(false); // courses + skills, GitHub / hackathon / startup ideas (header button)
  const [seen, setSeen] = useState<Record<Tab, boolean>>({ swipe: true, inbox: true, tracker: false, people: false, profile: false });
  const open = useCallback((t: Tab) => { setTab(t); setSeen((v) => (v[t] ? v : { ...v, [t]: true })); }, []);

  useEffect(() => {
    loadSettings().then((s) => {
      if (!s.server) open('profile');
      else registerForPush();
      setReady(true);
    });
    // Tapping a notification jumps to the tab it points at.
    const sub = Notifications.addNotificationResponseReceivedListener((r) => {
      const data = r.notification.request.content.data ?? {};
      if (data.tab) open(data.tab as Tab);
      if (data.opps) setOpps(true);
      if (data.tab === 'inbox' && typeof data.job_id === 'string') setReviewing(data.job_id); // "Draft ready"
    });
    // ntfy notifications open automa://inbox?job=<id>
    const openLink = (url?: string | null) => {
      const m = url?.match(/^automa:\/\/(\w+)(?:\?job=([^&]+))?/);
      if (!m) return;
      if (TABS.some((t) => t.key === m[1])) open(m[1] as Tab);
      if (m[2]) setReviewing(decodeURIComponent(m[2]));
    };
    Linking.getInitialURL().then(openLink);
    const linkSub = Linking.addEventListener('url', (e) => openLink(e.url));
    return () => {
      sub.remove();
      linkSub.remove();
    };
  }, []);

  const onConnected = useCallback(() => {
    registerForPush();
    setEpoch((e) => e + 1);
    open('swipe');
  }, [open]);

  if (!ready) return <View style={s.root} />;
  return (
    <View style={[s.root, { paddingTop: insets.top + 4 }]}>
      <StatusBar style="light" />
      {/* the browser covers the app instead of replacing it, so the tabs underneath keep their scroll position */}
      {browsing && (
        <View style={[StyleSheet.absoluteFill, s.root, { zIndex: 10, paddingTop: insets.top, paddingBottom: insets.bottom }]}>
          <BrowserScreen target={browsing} onClose={() => { setBrowsing(null); bump(); }} />
        </View>
      )}
      <View style={s.header}>
        <View style={s.logo}><Text style={s.logoText}>a</Text></View>
        {/* the wordmark gives way first, so the three buttons always fit (and stay tappable) on narrow phones */}
        {width >= 400 && <Text style={s.brand} numberOfLines={1}>automa</Text>}
        <View style={s.headBtns}>
          <Pressable style={s.oppsBtn} onPress={() => setIdeas(true)} hitSlop={4}>
            <Text style={s.oppsText} numberOfLines={1}>💡 Ideas</Text>
          </Pressable>
          <Pressable style={s.oppsBtn} onPress={() => setCityEvents(true)} hitSlop={4}>
            <Text style={s.oppsText} numberOfLines={1}>📅 Events</Text>
          </Pressable>
          <Pressable style={s.oppsBtn} onPress={() => setOpps(true)} hitSlop={4}>
            <Text style={s.oppsText} numberOfLines={1}>🎓 Grants</Text>
          </Pressable>
        </View>
      </View>
      {opps && <OpportunitiesScreen onClose={() => setOpps(false)} />}
      {ideas && <IdeasScreen onClose={() => setIdeas(false)} />}
      {cityEvents && <EventsScreen onClose={() => setCityEvents(false)} />}
      <View style={{ flex: 1 }} key={epoch}>
        {reviewing && <ReviewScreen jobId={reviewing} onBrowse={setBrowsing} onClose={() => { setReviewing(null); bump(); }} />}
        {/* Tabs stay mounted once opened, so switching back is instant (no reload, scroll kept). */}
        <Pane show={!reviewing && tab === 'swipe'} seen={seen.swipe}><SwipeScreen onBrowse={setBrowsing} /></Pane>
        <Pane show={!reviewing && tab === 'inbox'} seen={seen.inbox}>
          <InboxScreen onCount={setInboxCount} onOpenDraft={setReviewing} onBrowse={setBrowsing} refresh={refresh} />
        </Pane>
        <Pane show={!reviewing && tab === 'tracker'} seen={seen.tracker}><TrackerScreen onBrowse={setBrowsing} refresh={refresh} /></Pane>
        <Pane show={!reviewing && tab === 'people'} seen={seen.people}><PeopleScreen /></Pane>
        <Pane show={!reviewing && tab === 'profile'} seen={seen.profile}><ProfileScreen onConnected={onConnected} /></Pane>
      </View>
      <View style={[s.tabWrap, { paddingBottom: insets.bottom + 8 }]}>
        <View style={s.tabs}>
          {TABS.map((t) => {
            const on = tab === t.key;
            return (
              <Pressable key={t.key} style={[s.tab, on && s.tabOn]} onPress={() => { setReviewing(null); open(t.key); }}>
                <View>
                  <Text style={[s.icon, on && { color: c.accent }]}>{t.icon}</Text>
                  {t.key === 'inbox' && inboxCount > 0 && (
                    <View style={s.badge}><Text style={s.badgeText}>{inboxCount > 99 ? '99+' : inboxCount}</Text></View>
                  )}
                </View>
                <Text style={[s.tabLabel, on && { color: c.text }]}>{t.label}</Text>
              </Pressable>
            );
          })}
        </View>
      </View>
    </View>
  );
}

const Pane = ({ show, seen, children }: { show: boolean; seen: boolean; children: React.ReactNode }) =>
  seen ? <View style={[{ flex: 1 }, !show && { display: 'none' }]}>{children}</View> : null;

const s = StyleSheet.create({
  root: { flex: 1, backgroundColor: c.bg },
  header: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingHorizontal: 14, paddingVertical: 10 },
  headBtns: { flexDirection: 'row', gap: 6, marginLeft: 'auto', flexShrink: 0 },
  logo: { width: 30, height: 30, borderRadius: 9, backgroundColor: c.accent, alignItems: 'center', justifyContent: 'center' },
  logoText: { color: '#0B0B12', fontSize: 18, fontWeight: '900', marginTop: -2 },
  brand: { color: c.text, fontSize: 22, fontWeight: '800', letterSpacing: -0.6, flexShrink: 1 },
  oppsBtn: { backgroundColor: c.tealSoft, borderRadius: radius.pill, paddingHorizontal: 9, paddingVertical: 6 },
  oppsText: { color: c.teal, fontSize: 12, fontWeight: '800' },
  tabWrap: { paddingHorizontal: 14, paddingTop: 6, backgroundColor: c.bg },
  tabs: {
    flexDirection: 'row', backgroundColor: c.card, borderRadius: radius.xl, padding: 6,
    borderWidth: 1, borderColor: c.border,
  },
  tab: { flex: 1, alignItems: 'center', paddingVertical: 8, borderRadius: radius.lg },
  tabOn: { backgroundColor: c.accentSoft },
  icon: { color: c.dim, fontSize: 18, textAlign: 'center' },
  tabLabel: { color: c.dim, fontSize: 11, marginTop: 2, fontWeight: '600' },
  badge: {
    position: 'absolute', top: -6, right: -14, minWidth: 18, height: 18, borderRadius: 9, paddingHorizontal: 4,
    backgroundColor: c.bad, alignItems: 'center', justifyContent: 'center',
  },
  badgeText: { color: '#fff', fontSize: 10, fontWeight: '800' },
});
