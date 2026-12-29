import { StyleSheet, Text, View } from 'react-native';
import { c, radius, scoreColor } from './theme';

// Your role list, in your order (the server's pref_rank). 1-5 is your focus track: signal-processing and
// algorithm roles at health, wearable, hearing / audio and medical-device companies, then BCI.
export const PREF_LABEL: Record<number, string> = {
  1: 'Biosignal / health sensing', 2: 'Audio / speech / DSP', 3: 'Medical devices', 4: 'Medical imaging',
  5: 'BCI / neurotech', 6: 'AI + physics', 7: 'AI + math', 8: 'AI / ML', 9: 'AI / ML engineering',
  10: 'Software engineering', 11: 'Computer vision', 12: 'Data science', 13: 'AI product', 14: 'Other CS',
  5.5: 'ML on signals / sensors',
};
const FOCUS_LAST = 5.5; // your lanes, then ML on real-world signals

/** "You starred / liked this", your network, where it sits on your role list, and the match score. */
export default function Badges({ swipe, priority, score, pref, people }: {
  swipe?: string; priority?: number; score?: number; pref?: number; people?: number;
}) {
  const liked = swipe === 'super' ? { t: '★ You starred', fg: c.warn, bg: c.warnSoft }
    : swipe === 'right' ? { t: '♥ You liked', fg: c.good, bg: c.goodSoft } : null;
  const network = priority != null && priority < 1;
  const list = pref && PREF_LABEL[pref]
    ? { t: `#${pref} ${PREF_LABEL[pref]}`, fg: pref <= FOCUS_LAST ? c.teal : c.text, bg: pref <= FOCUS_LAST ? c.tealSoft : c.cardHi } : null;
  if (!liked && !network && !list && score == null && !people) return null;
  return (
    <View style={s.row}>
      {liked && <Text style={[s.pill, { color: liked.fg, backgroundColor: liked.bg }]}>{liked.t}</Text>}
      {network && <Text style={[s.pill, { color: c.accent, backgroundColor: c.accentSoft }]}>Your network</Text>}
      {list && <Text style={[s.pill, { color: list.fg, backgroundColor: list.bg }]}>{list.t}</Text>}
      {!!people && (
        <Text style={[s.pill, { color: c.accent, backgroundColor: c.accentSoft }]}>
          👥 {people} you know there
        </Text>
      )}
      {score != null && (
        <Text style={[s.pill, { color: scoreColor(score), backgroundColor: c.cardHi }]}>match {Math.round(score)}</Text>
      )}
    </View>
  );
}

const s = StyleSheet.create({
  row: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  pill: { fontSize: 11.5, fontWeight: '800', borderRadius: radius.pill, paddingHorizontal: 9, paddingVertical: 3, overflow: 'hidden' },
});
