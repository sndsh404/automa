import { parseLink, type Target } from './src/actions';
import * as Notifications from 'expo-notifications';
import { StatusBar } from 'expo-status-bar';
import { useCallback, useEffect, useState } from 'react';
import { Image, Linking, Pressable, StyleSheet, Text, View } from 'react-native';
import { SafeAreaProvider, useSafeAreaInsets } from 'react-native-safe-area-context';
import { loadSettings } from './src/api';
import { Backdrop, GlassFill } from './src/Aurora';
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
import { c, glass, radius } from './src/theme';

type Tab = 'swipe' | 'inbox' | 'tracker' | 'people' | 'profile';
const TABS: { key: Tab; label: string; icon: string }[] = [
  { key: 'swipe', label: 'Matches', icon: '♥' },
  { key: 'inbox', label: 'Actions', icon: '✉' },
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

  const [target, setTarget] = useState<Target | null>(null);
  const handled = useCallback(() => setTarget(null), []);

  useEffect(() => {
    let live = true;
    let received = false;
    let lastId = '';
    const route = (data: Record<string, unknown>) => {
      const next = TABS.find(t => t.key === data.tab);
      if (!next || !live) return;
      received = true;
      setReviewing(null);
      setBrowsing(null);
      setIdeas(false);
      setCityEvents(false);
      setOpps(Boolean(data.opps));
      open(next.key);
      setTarget(next.key === 'inbox' && typeof data.job_id === 'string' && data.job_id
        ? { job: data.job_id, item: typeof data.item_id === 'string' ? data.item_id : undefined } : null);
      bump();
    };
    const response = (r: Notifications.NotificationResponse) => {
      const req = r.notification.request;
      if (req.identifier === lastId) return;
      lastId = req.identifier;
      route(req.content.data ?? {});
      Notifications.clearLastNotificationResponse();
    };
    const sub = Notifications.addNotificationResponseReceivedListener(response);
    const linkSub = Linking.addEventListener('url', e => {
      const link = parseLink(e.url);
      if (link) route(link);
    });
    Promise.all([loadSettings(), Linking.getInitialURL().catch(() => null)]).then(([settings, url]) => {
      if (!live) return;
      const link = url && parseLink(url);
      const initial = Notifications.getLastNotificationResponse();
      if (!received && link) {
        route(link);
        if (initial) Notifications.clearLastNotificationResponse();
      } else if (!received && initial) response(initial);
      if (!settings.server) open('profile');
      else registerForPush();
      setReady(true);
    });
    return () => {
      live = false;
      sub.remove();
      linkSub.remove();
    };
  }, [open, bump]);

  const onConnected = useCallback(() => {
    registerForPush();
    setEpoch((e) => e + 1);
    open('swipe');
  }, [open]);

  if (!ready) return <View style={s.root} />;
  return (
    <Backdrop style={{ paddingTop: insets.top + 4 }}>
      <StatusBar style="light" />
      {/* the browser covers the app instead of replacing it, so the tabs underneath keep their scroll position */}
      {browsing && (
        <Backdrop style={[StyleSheet.absoluteFill, { zIndex: 10, paddingTop: insets.top, paddingBottom: insets.bottom }]}>
          <BrowserScreen key={browsing.jobId || browsing.url} target={browsing} onClose={() => { setBrowsing(null); bump(); }} />
        </Backdrop>
      )}
      <View style={s.header}>
        <Image source={require('./assets/logo.png')} style={s.logo} />
        <Text style={s.brand} numberOfLines={1}>automa</Text>
        <View style={s.headBtns}>
          <HeadBtn icon="💡" label="Ideas" onPress={() => setIdeas(true)} />
          <HeadBtn icon="📅" label="Events" onPress={() => setCityEvents(true)} />
          <HeadBtn icon="🎓" label="Grants" onPress={() => setOpps(true)} />
        </View>
      </View>
      {opps && <OpportunitiesScreen onClose={() => setOpps(false)} />}
      {ideas && <IdeasScreen onClose={() => setIdeas(false)} />}
      {cityEvents && <EventsScreen onClose={() => setCityEvents(false)} />}
      <View style={{ flex: 1 }} key={epoch}>
        {reviewing && <ReviewScreen key={reviewing} jobId={reviewing} onBrowse={setBrowsing} onClose={() => { setReviewing(null); bump(); }} />}
        {/* Tabs stay mounted once opened, so switching back is instant (no reload, scroll kept). */}
        <Pane show={!reviewing && tab === 'swipe'} seen={seen.swipe}><SwipeScreen onBrowse={setBrowsing} /></Pane>
        <Pane show={!reviewing && tab === 'inbox'} seen={seen.inbox}>
          <InboxScreen target={target} onHandled={handled} onCount={setInboxCount} onOpenDraft={setReviewing} onBrowse={setBrowsing} refresh={refresh} />
        </Pane>
        <Pane show={!reviewing && tab === 'tracker'} seen={seen.tracker}><TrackerScreen onBrowse={setBrowsing} refresh={refresh} /></Pane>
        <Pane show={!reviewing && tab === 'people'} seen={seen.people}><PeopleScreen /></Pane>
        <Pane show={!reviewing && tab === 'profile'} seen={seen.profile}><ProfileScreen onConnected={onConnected} /></Pane>
      </View>
      <View style={[s.tabWrap, { paddingBottom: insets.bottom + 8 }]}>
        <View style={s.tabs}>
          <GlassFill intensity={60} />
          {TABS.map((t) => {
            const on = tab === t.key;
            return (
              <Pressable key={t.key} style={[s.tab, on && s.tabOn]} onPress={() => { setTarget(null); setReviewing(null); open(t.key); }}>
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
    </Backdrop>
  );
}

/** A round glass button in the header: icon on top, a small label under it. */
const HeadBtn = ({ icon, label, onPress }: { icon: string; label: string; onPress: () => void }) => (
  <Pressable onPress={onPress} hitSlop={4} accessibilityLabel={label}
    style={({ pressed }) => [s.headBtn, pressed && { opacity: 0.7, transform: [{ scale: 0.94 }] }]}>
    <GlassFill />
    <Text style={s.headIcon}>{icon}</Text>
    <Text style={s.headLabel} numberOfLines={1}>{label}</Text>
  </Pressable>
);

const Pane = ({ show, seen, children }: { show: boolean; seen: boolean; children: React.ReactNode }) =>
  seen ? <View style={[{ flex: 1 }, !show && { display: 'none' }]}>{children}</View> : null;

const s = StyleSheet.create({
  root: { flex: 1, backgroundColor: c.bg },
  header: { flexDirection: 'row', alignItems: 'center', gap: 9, paddingHorizontal: 16, paddingTop: 6, paddingBottom: 12 },
  headBtns: { flexDirection: 'row', gap: 8, marginLeft: 'auto', flexShrink: 0 },
  logo: { width: 34, height: 34, borderRadius: 10 },
  brand: { color: c.text, fontSize: 22, fontWeight: '800', letterSpacing: -0.7, flexShrink: 1 },
  headBtn: { ...glass, width: 54, height: 50, borderRadius: 16, alignItems: 'center', justifyContent: 'center', overflow: 'hidden' },
  headIcon: { fontSize: 17 },
  headLabel: { color: c.dim, fontSize: 9.5, fontWeight: '700', marginTop: 2 },
  tabWrap: { paddingHorizontal: 16, paddingTop: 8 },
  tabs: {
    ...glass, flexDirection: 'row', backgroundColor: 'rgba(18,20,34,0.45)', borderRadius: radius.xl, padding: 6, overflow: 'hidden',
    shadowColor: '#000', shadowOpacity: 0.4, shadowRadius: 20, shadowOffset: { width: 0, height: 8 }, elevation: 10,
  },
  tab: { flex: 1, alignItems: 'center', paddingVertical: 8, borderRadius: radius.lg },
  tabOn: { backgroundColor: 'rgba(255,255,255,0.10)', borderWidth: 1, borderColor: c.border, borderTopColor: c.edge },
  icon: { color: c.dim, fontSize: 18, textAlign: 'center' },
  tabLabel: { color: c.dim, fontSize: 11, marginTop: 2, fontWeight: '600' },
  badge: {
    position: 'absolute', top: -6, right: -14, minWidth: 18, height: 18, borderRadius: 9, paddingHorizontal: 4,
    backgroundColor: c.bad, alignItems: 'center', justifyContent: 'center', borderWidth: 1.5, borderColor: '#141626',
  },
  badgeText: { color: '#fff', fontSize: 10, fontWeight: '800' },
});
