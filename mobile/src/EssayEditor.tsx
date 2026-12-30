import { useState } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, TextInput, useWindowDimensions, View } from 'react-native';
import type { DraftField } from './api';
import { c } from './theme';

/** Needs a "Looks good" before Submit unlocks (the server checks the same thing). */
export const needsOk = (f: DraftField) => f.route === 'essay' || !!f.essay;
/** Gets the essay editor: also a big box automa wasn't sure about, which you can still have drafted. */
export const isEssay = (f: DraftField) => f.kind === 'textarea' || needsOk(f);

const words = (t: string) => (t.trim() ? t.trim().split(/\s+/).length : 0);

/** One essay: pick the original or the humanized version, edit it, redo it with more details, then approve it. */
export default function EssayEditor({ f, value, onChange, confirmed, onConfirm, onWrite }: {
  f: DraftField;
  value: string;
  onChange: (v: string) => void;
  confirmed: boolean;
  onConfirm: (on: boolean) => void;
  onWrite: (details: string, ask: boolean) => Promise<void>;
}) {
  const wide = useWindowDimensions().width >= 700; // columns on a tablet, stacked on a phone
  const e = f.essay;
  const [details, setDetails] = useState(e?.details ?? '');
  const [redoing, setRedoing] = useState(false);
  const [err, setErr] = useState('');

  const write = async (text: string, ask: boolean) => {
    setErr('');
    try {
      await onWrite(text, ask);
      setRedoing(false);
    } catch (x: any) {
      setErr(x.message);
    }
  };

  if (e?.status === 'drafting') {
    return (
      <View style={[s.row, s.box]}>
        <ActivityIndicator color={c.accent} />
        <Text style={s.dim}>Writing on your laptop. This can take a few minutes; you can fill in other fields.</Text>
      </View>
    );
  }

  const asking = redoing || e?.status === 'needs_details';
  const lim = f.limits;
  const over = !!lim && ((lim.words > 0 && words(value) > lim.words) || (lim.chars > 0 && value.length > lim.chars));
  const count = [`${words(value)}${lim?.words ? ` / ${lim.words}` : ''} words`, lim?.chars ? `${value.length} / ${lim.chars} characters` : '']
    .filter(Boolean).join(' · ');
  const versions = e?.draft && e.humanized ? [['Original', e.draft], ['Humanized', e.humanized]] : [];

  return (
    <View style={{ gap: 8 }}>
      {!!e?.note && <Text style={s.dim}>{e.note}</Text>}
      {versions.length > 0 && (
        <View style={[{ gap: 8 }, wide && { flexDirection: 'row' }]}>
          {versions.map(([name, text]) => {
            const on = value === text;
            return (
              <Pressable key={name} onPress={() => onChange(text)} style={[s.box, wide && { flex: 1 }, on && s.boxOn]}
                accessibilityRole="radio" accessibilityState={{ checked: on }}>
                <Text style={[s.name, on && { color: c.accent }]}>
                  {name}{on ? ' · in use' : ` · tap to use ${name.toLowerCase()}`}
                </Text>
                <Text style={s.text}>{text}</Text>
              </Pressable>
            );
          })}
        </View>
      )}
      <TextInput style={[s.box, s.text, { minHeight: 140, textAlignVertical: 'top' }]} multiline value={value}
        onChangeText={onChange} placeholder="Your answer" placeholderTextColor={c.dim} />
      <Text style={[s.dim, over && { color: c.bad }]}>{count}{over ? ' · over the limit' : ''}</Text>

      {asking && (
        <View style={[s.box, { gap: 8 }]}>
          {(e?.questions ?? []).map((q) => <Text key={q} style={s.text}>• {q}</Text>)}
          {!e?.questions?.length && <Text style={s.text}>What real details should it use? Leave empty to just try again.</Text>}
          <TextInput style={[s.box, s.text, { minHeight: 80, textAlignVertical: 'top' }]} multiline value={details}
            onChangeText={setDetails} placeholder="A sentence or two is enough" placeholderTextColor={c.dim} />
          <View style={s.row}>
            <Small label={details.trim() ? 'Write it' : redoing ? 'Try again' : 'Write it anyway'} onPress={() => write(details, false)} />
            {redoing && <Small label="Cancel" onPress={() => setRedoing(false)} />}
          </View>
        </View>
      )}
      <View style={s.row}>
        {!asking && (e?.draft ? <Small label="Redo" onPress={() => setRedoing(true)} />
          : <Small label="Draft from my stories" onPress={() => write('', true)} />)}
        {!!value.trim() && needsOk(f) && (
          <Pressable onPress={() => onConfirm(!confirmed)} style={[s.ok, confirmed && s.okOn]}
            accessibilityRole="checkbox" accessibilityState={{ checked: confirmed }}>
            <Text style={[s.okText, confirmed && { color: '#0B0E13' }]}>{confirmed ? '✓ Approved' : 'Looks good'}</Text>
          </Pressable>
        )}
      </View>
      {!!err && <Text style={[s.dim, { color: c.bad }]}>{err}</Text>}
    </View>
  );
}

const Small = ({ label, onPress }: { label: string; onPress: () => void }) => (
  <Pressable style={s.small} onPress={onPress}><Text style={s.smallText}>{label}</Text></Pressable>
);

const s = StyleSheet.create({
  row: { flexDirection: 'row', gap: 8, alignItems: 'center', flexWrap: 'wrap' },
  box: { backgroundColor: c.cardHi, borderRadius: 10, padding: 10, borderWidth: 1, borderColor: c.border },
  boxOn: { borderColor: c.accent, backgroundColor: c.accentSoft },
  name: { color: c.dim, fontSize: 12, fontWeight: '700', marginBottom: 4 },
  text: { color: c.text, fontSize: 14, lineHeight: 20 },
  dim: { color: c.dim, fontSize: 12.5, flexShrink: 1 },
  small: { borderWidth: 1, borderColor: c.border, borderRadius: 10, paddingHorizontal: 14, paddingVertical: 10 },
  smallText: { color: c.accent, fontWeight: '600' },
  ok: { borderWidth: 1, borderColor: c.good, borderRadius: 10, paddingHorizontal: 14, paddingVertical: 10 },
  okOn: { backgroundColor: c.good },
  okText: { color: c.good, fontWeight: '800' },
});
