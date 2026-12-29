import { useState } from 'react';
import { ActivityIndicator, KeyboardAvoidingView, Modal, Platform, Pressable, StyleSheet, Text, TextInput, View } from 'react-native';
import { api, FlagReason, SwipeDir } from './api';
import { c, radius } from './theme';

export type MenuJob = { id: string; company?: string; title?: string; swipe?: string };

const REASONS: { key: FlagReason; label: string; hint: string }[] = [
  { key: 'closed', label: 'Closed', hint: 'The posting is gone or no longer takes applications' },
  { key: 'not_real', label: 'Not the real posting', hint: 'A job-matching / repost site, not the company itself (that site is blocked too)' },
  { key: 'ineligible', label: 'Not eligible', hint: 'Citizens only, no visa holders, wrong year or major' },
  { key: 'not_relevant', label: 'Not related to me', hint: 'Bio / surgical / psych-only, or off your list (the ranking learns from it)' },
  { key: 'other', label: 'Other', hint: 'Say why in the comment' },
];

/** Take back a star / like, dislike it after reading it, or flag it (closed, repost, not eligible, not related)
 *  with a comment. Flagged roles never come back, in any city or repost. */
export default function JobMenu(props: {
  job: MenuJob | null; inFeed?: boolean; onClose: () => void; onDone: (what: string) => void;
}) {
  // keyed by job: each job opens a fresh sheet (no leftover reason / comment)
  return props.job ? <Sheet key={props.job.id} {...props} job={props.job} /> : null;
}

function Sheet({ job, inFeed, onClose, onDone }: {
  job: MenuJob; inFeed?: boolean; onClose: () => void; onDone: (what: string) => void;
}) {
  const [reason, setReason] = useState<FlagReason | null>(null);
  const [comment, setComment] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');

  const run = async (what: string, f: () => Promise<unknown>) => {
    setBusy(true);
    setErr('');
    try {
      await f();
      onDone(what);
      onClose();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };
  const swipe = (d: SwipeDir, what: string) => run(what, () => api.swipe(job.id, d));

  return (
    <Modal visible transparent animationType="slide" onRequestClose={onClose}>
      <Pressable style={s.backdrop} onPress={onClose} />
      <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined} style={s.sheet}>
        <View style={s.grab} />
        <Text style={s.company} numberOfLines={1}>{job.company}</Text>
        <Text style={s.title} numberOfLines={2}>{job.title}</Text>

        {job.swipe === 'super' && (
          <Row label="☆ Remove star" hint="Keeps the application, back to normal order" onPress={() => swipe('clear', 'Star removed')} />
        )}
        {job.swipe === 'right' && (
          <Row label="♡ Remove like" hint="Keeps the application, back to normal order" onPress={() => swipe('clear', 'Like removed')} />
        )}
        {job.swipe !== 'super' && !inFeed && (
          <Row label="★ Star it" hint="Top of your lists, drafted first" onPress={() => swipe('super', 'Starred')} />
        )}
        {!inFeed && (
          <Row label="👎 Dislike: not for me" hint="Stops its draft (sent applications stay as they are)" danger
            onPress={() => swipe('dislike', 'Disliked')} />
        )}

        <Text style={s.h}>⚑ Flag it</Text>
        <View style={s.chips}>
          {REASONS.map((r) => (
            <Pressable key={r.key} onPress={() => setReason(r.key)} style={[s.chip, reason === r.key && s.chipOn]}>
              <Text style={[s.chipText, reason === r.key && { color: '#0B0B12' }]}>{r.label}</Text>
            </Pressable>
          ))}
        </View>
        {reason && <Text style={s.hint}>{REASONS.find((r) => r.key === reason)?.hint}</Text>}
        <TextInput style={s.input} value={comment} onChangeText={setComment} multiline
          placeholder="Comment (optional): what's wrong with it" placeholderTextColor={c.dim} />
        {!!err && <Text style={s.err}>{err}</Text>}
        <View style={s.footer}>
          <Pressable style={s.ghost} onPress={onClose}><Text style={s.ghostText}>Cancel</Text></Pressable>
          <Pressable style={[s.primary, (!reason || busy) && { opacity: 0.45 }]} disabled={!reason || busy}
            onPress={() => reason && run('Flagged and hidden', () => api.flag(job.id, reason, comment.trim()))}>
            {busy ? <ActivityIndicator color="#0B0B12" /> : <Text style={s.primaryText}>Flag & hide</Text>}
          </Pressable>
        </View>
      </KeyboardAvoidingView>
    </Modal>
  );
}

const Row = ({ label, hint, onPress, danger }: { label: string; hint: string; onPress: () => void; danger?: boolean }) => (
  <Pressable style={({ pressed }) => [s.row, pressed && { backgroundColor: c.cardHi }]} onPress={onPress}>
    <Text style={[s.rowLabel, danger && { color: c.bad }]}>{label}</Text>
    <Text style={s.hint}>{hint}</Text>
  </Pressable>
);

const s = StyleSheet.create({
  backdrop: { flex: 1, backgroundColor: 'rgba(0,0,0,0.55)' },
  sheet: {
    backgroundColor: c.sheet, borderTopLeftRadius: radius.xl, borderTopRightRadius: radius.xl, padding: 18,
    paddingBottom: 30, gap: 8, borderWidth: 1, borderColor: c.border,
  },
  grab: { alignSelf: 'center', width: 40, height: 4, borderRadius: 2, backgroundColor: c.border, marginBottom: 6 },
  company: { color: c.dim, fontWeight: '700', fontSize: 12.5 },
  title: { color: c.text, fontWeight: '800', fontSize: 17, marginBottom: 4 },
  row: { paddingVertical: 10, paddingHorizontal: 8, borderRadius: radius.sm, gap: 2 },
  rowLabel: { color: c.text, fontWeight: '700', fontSize: 15 },
  h: { color: c.text, fontWeight: '800', fontSize: 15, marginTop: 8 },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  chip: { borderWidth: 1, borderColor: c.border, backgroundColor: c.cardHi, borderRadius: radius.pill, paddingHorizontal: 12, paddingVertical: 7 },
  chipOn: { backgroundColor: c.warn, borderColor: c.warn },
  chipText: { color: c.text, fontSize: 13, fontWeight: '600' },
  hint: { color: c.dim, fontSize: 12.5 },
  input: {
    backgroundColor: c.cardHi, color: c.text, borderRadius: radius.sm, padding: 10, minHeight: 60,
    borderWidth: 1, borderColor: c.border, textAlignVertical: 'top',
  },
  err: { color: c.bad, fontSize: 12.5 },
  footer: { flexDirection: 'row', gap: 10, marginTop: 6 },
  ghost: { borderWidth: 1, borderColor: c.border, borderRadius: radius.md, paddingHorizontal: 16, paddingVertical: 12 },
  ghostText: { color: c.accent, fontWeight: '700' },
  primary: { flex: 1, backgroundColor: c.warn, borderRadius: radius.md, alignItems: 'center', justifyContent: 'center' },
  primaryText: { color: '#0B0B12', fontWeight: '800' },
});
