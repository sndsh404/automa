import { useEffect, useMemo, useState } from 'react';
import {
  ActivityIndicator, Alert, Dimensions, Image, KeyboardAvoidingView, Linking, Modal, Platform, Pressable, ScrollView,
  StyleSheet, Switch, Text, TextInput, View,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { api, Draft, DraftField, fileUrl } from '../api';
import JobMenu, { MenuJob } from '../JobMenu';
import { c, scoreColor } from '../theme';
import { Backdrop } from '../Aurora';
import type { BrowseTarget } from './BrowserScreen';

const SOURCE_LABEL: Record<string, string> = {
  profile: 'from profile', memory: 'from memory', fuzzy: 'guessed from a similar answer', essay: 'your essay',
  blank: 'empty', resume: 'tailored resume', file: 'file',
};

/** The full application draft: every field the agent filled, editable, plus the resume changes. Nothing is
 *  submitted until you press "Approve & submit". */
export default function ReviewScreen({ jobId, onClose, onBrowse }: {
  jobId: string;
  onClose: () => void;
  onBrowse: (t: BrowseTarget) => void;
}) {
  const [draft, setDraft] = useState<Draft | null>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [useMaster, setUseMaster] = useState(false);
  const [remember, setRemember] = useState(true);
  const [showFilled, setShowFilled] = useState(false);
  const [showForm, setShowForm] = useState(false);
  const [formOrder, setFormOrder] = useState(false); // every field, in the site's own order
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [menu, setMenu] = useState<MenuJob | null>(null);

  useEffect(() => {
    api
      .draft(jobId)
      .then((d) => {
        setDraft(d);
        setValues(Object.fromEntries(d.fields.map((f) => [f.fkey, f.value])));
      })
      .catch((e: Error) => setError(e.message));
  }, [jobId]);

  const groups = useMemo(() => {
    const needs: DraftField[] = [];
    const check: DraftField[] = [];
    const filled: DraftField[] = [];
    for (const f of draft?.fields ?? []) {
      const v = values[f.fkey] ?? '';
      const broken = !!f.error && v === f.value;
      if (f.kind !== 'file' && f.required && (!v.trim() || broken)) needs.push(f);
      else if (f.source === 'essay' || f.source === 'fuzzy' || broken || (f.source === 'blank' && f.kind !== 'file'))
        check.push(f);
      else filled.push(f);
    }
    return { needs, check, filled };
  }, [draft, values]);

  const set = (k: string, v: string) => setValues((s) => ({ ...s, [k]: v }));

  const approve = () => {
    if (!draft) return;
    const edits = draft.fields.filter((f) => (values[f.fkey] ?? '') !== f.value).length;
    Alert.alert(
      `Submit to ${draft.company}?`,
      `${edits} field(s) edited. ${useMaster ? 'Original resume.' : 'Tailored resume.'} This sends the real application.`,
      [
        { text: 'Cancel', style: 'cancel' },
        {
          text: 'Submit',
          style: 'default',
          onPress: async () => {
            setBusy(true);
            try {
              await api.approve(jobId, values, useMaster, remember);
              onClose();
            } catch (e: any) {
              Alert.alert('Not yet', e.message);
            } finally {
              setBusy(false);
            }
          },
        },
      ],
    );
  };

  const skip = () =>
    Alert.alert('Skip this application?', undefined, [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Skip', style: 'destructive', onPress: () => api.skip(jobId).then(onClose) },
    ]);

  if (error) return <Center><Text style={s.dim}>{error}</Text><Btn ghost label="Back" onPress={onClose} /></Center>;
  if (!draft) return <Center><ActivityIndicator color={c.accent} /></Center>;

  return (
    <View style={{ flex: 1 }}>
      <ScrollView contentContainerStyle={s.wrap} keyboardShouldPersistTaps="handled">
        <Pressable onPress={onClose}><Text style={s.back}>‹ Inbox</Text></Pressable>
        <View style={s.head}>
          <View style={{ flex: 1 }}>
            <Text style={s.company}>{draft.company}</Text>
            <Text style={s.title}>{draft.title}</Text>
            <Pressable onPress={() => Linking.openURL(draft.url)}><Text style={s.link}>Open posting ↗</Text></Pressable>
          </View>
          <View style={{ alignItems: 'center', gap: 8 }}>
            <Text style={[s.score, { color: scoreColor(draft.score) }]}>{Math.round(draft.score)}</Text>
            <Pressable hitSlop={8} style={s.more}
              onPress={() => setMenu({ id: jobId, company: draft.company, title: draft.title, swipe: draft.swipe })}>
              <Text style={s.moreText}>⋯</Text>
            </Pressable>
          </View>
        </View>
        <View style={s.seg}>
          {[['Grouped', false], ['As on the form', true]].map(([label, on]) => (
            <Pressable key={String(label)} onPress={() => setFormOrder(on as boolean)}
              style={[s.segBtn, formOrder === on && s.segOn]}>
              <Text style={[s.segText, formOrder === on && { color: c.text }]}>{label as string}</Text>
            </Pressable>
          ))}
        </View>
        <View style={s.row}>
          <Btn ghost label="View & edit filled form" onPress={() => setShowForm(true)} />
          <Btn ghost label="Open live form" onPress={() => onBrowse({ url: draft.url, jobId, company: draft.company })} />
        </View>
        {draft.blocked?.length > 0 && (
          <View style={s.blocked}>
            <Text style={s.blockedTitle}>This listing can&apos;t be completed as-is</Text>
            {draft.blocked.map((b) => <Text key={b} style={s.dim}>• {b}</Text>)}
            <Text style={s.dim}>The answer is required and the form offers no Other / N/A choice.</Text>
            <View style={s.row}>
              <Btn label="Skip this listing" onPress={() => api.skip(jobId).then(onClose)} />
              <Btn ghost label="Try in app browser" onPress={() => onBrowse({ url: draft.url, jobId, company: draft.company })} />
            </View>
          </View>
        )}
        {!!draft.notes && <Text style={s.warn}>{draft.notes}</Text>}
        {(draft.captcha || !!draft.notes) && (
          <View style={{ gap: 6 }}>
            {draft.captcha && <Text style={s.warn}>This form shows a CAPTCHA. Finish it yourself in the app browser.</Text>}
            <Btn ghost label="Finish in app browser (autofill)" onPress={() => onBrowse({ url: draft.url, jobId, company: draft.company })} />
          </View>
        )}

        <Section title="Resume">
          <Text style={s.dim}>
            {draft.resume.variant ? `${draft.resume.variant} version. ` : 'Main version. '}
            {draft.resume.changes.length
              ? `${draft.resume.changes.length} change(s) by ${draft.resume.model}`
              : 'Your original resume, unchanged'}
            {draft.resume.pages ? ` · ${draft.resume.pages} page(s)` : ''}
          </Text>
          {draft.resume.changes.map((ch, i) => (
            <View key={i} style={s.change}>
              <Text style={s.changeWhat}>{ch.what}</Text>
              {!!ch.before && <Text style={s.before}>{ch.before}</Text>}
              {!!ch.after && <Text style={s.after}>{ch.after}</Text>}
            </View>
          ))}
          <View style={s.row}>
            <Btn ghost label="View tailored PDF" onPress={() => Linking.openURL(fileUrl(`/applications/${encodeURIComponent(jobId)}/resume`))} />
            {draft.resume.has_master && (
              <Btn ghost label="View original" onPress={() => Linking.openURL(fileUrl(`/applications/${encodeURIComponent(jobId)}/resume?which=master`))} />
            )}
          </View>
          {draft.resume.changes.length > 0 && (
            <Toggle label="Send my original resume instead" value={useMaster} onChange={setUseMaster} />
          )}
        </Section>

        {formOrder && (
          <Section title={`Every field, as on the form (${draft.fields.length})`}>
            {draft.fields.map((f) => <FieldEditor key={f.fkey} f={f} value={values[f.fkey] ?? ''} onChange={set} jobId={jobId} />)}
          </Section>
        )}
        {!formOrder && groups.needs.length > 0 && (
          <Section title={`Needs you (${groups.needs.length})`} tint={c.warn}>
            {groups.needs.map((f) => <FieldEditor key={f.fkey} f={f} value={values[f.fkey] ?? ''} onChange={set} jobId={jobId} />)}
          </Section>
        )}
        {!formOrder && groups.check.length > 0 && (
          <Section title={`Check these (${groups.check.length})`}>
            {groups.check.map((f) => <FieldEditor key={f.fkey} f={f} value={values[f.fkey] ?? ''} onChange={set} jobId={jobId} />)}
          </Section>
        )}
        {!formOrder && <Section title={`Filled automatically (${groups.filled.length})`}>
          <Pressable onPress={() => setShowFilled(!showFilled)}>
            <Text style={s.link}>{showFilled ? 'Hide' : 'Show and edit'}</Text>
          </Pressable>
          {showFilled
            ? groups.filled.map((f) => <FieldEditor key={f.fkey} f={f} value={values[f.fkey] ?? ''} onChange={set} jobId={jobId} />)
            : groups.filled.map((f) => (
                <Text key={f.fkey} style={s.summary} numberOfLines={1}>
                  <Text style={{ color: c.dim }}>{f.label.replace(/\*$/, '')}: </Text>
                  {f.kind === 'file' ? (f.value ? 'resume attached' : 'none') : values[f.fkey]}
                </Text>
              ))}
        </Section>}
        <Toggle label="Remember my edits for future applications" value={remember} onChange={setRemember} />
      </ScrollView>
      <FormPreview visible={showForm} jobId={jobId} company={draft.company} fields={draft.fields} values={values}
        onChange={set} onClose={() => setShowForm(false)} />
      <JobMenu job={menu} onClose={() => setMenu(null)}
        onDone={(what) => { if (what !== 'Star removed' && what !== 'Like removed' && what !== 'Starred') onClose(); }} />
      <View style={s.footer}>
        <Btn ghost label="Skip" onPress={skip} />
        <Pressable style={[s.submit, (busy || groups.needs.length > 0) && { opacity: 0.5 }]} onPress={approve}
          disabled={busy || groups.needs.length > 0}>
          {busy ? <ActivityIndicator color="#0B0E13" /> : (
            <Text style={s.submitText}>
              {groups.needs.length ? `${groups.needs.length} field(s) left` : 'Approve & submit'}
            </Text>
          )}
        </Pressable>
      </View>
    </View>
  );
}

function FieldEditor({ f, value, onChange, jobId }: {
  f: DraftField; value: string; onChange: (k: string, v: string) => void; jobId: string;
}) {
  const [drafting, setDrafting] = useState(false);
  const [err, setErr] = useState('');
  const [explained, setExplained] = useState<string | null>(null);
  const [explaining, setExplaining] = useState(false);
  const changed = value !== f.value;
  const essay = f.kind === 'textarea' || f.route === 'essay'; // essays can be single-line fields too
  // hide a hint that only repeats the question
  const help = f.help && !f.label.toLowerCase().includes(f.help.toLowerCase().slice(0, 40)) ? f.help : '';

  const explain = async () => {
    if (explained !== null) { setExplained(null); return; }
    setExplaining(true);
    try {
      const r = await api.explain(jobId, f.fkey);
      setExplained(r.explanation || 'No explanation available for this one.');
    } catch (e: any) {
      setExplained(e.message);
    } finally {
      setExplaining(false);
    }
  };

  const draftEssay = async () => {
    setDrafting(true);
    setErr('');
    try {
      onChange(f.fkey, (await api.essay(jobId, f.fkey)).draft);
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setDrafting(false);
    }
  };

  return (
    <View style={s.field}>
      <View style={s.labelRow}>
        <Text style={[s.label, { flex: 1 }]}>{f.label}</Text>
        {f.kind !== 'file' && (
          <Pressable onPress={explain} hitSlop={8} style={[s.qBtn, explained !== null && s.qBtnOn]}>
            {explaining ? <ActivityIndicator size="small" color={c.accent} />
              : <Text style={[s.qText, explained !== null && { color: '#0B0B12' }]}>?</Text>}
          </Pressable>
        )}
      </View>
      {!!help && <Text style={s.help}>{help}</Text>}
      {explained !== null && <View style={s.explain}><Text style={s.explainText}>{explained}</Text></View>}
      <Text style={[s.source, changed && { color: c.accent }]}>
        {changed ? 'edited by you' : SOURCE_LABEL[f.source] ?? f.source}
      </Text>
      {!!f.error && !changed && <Text style={s.errText}>Site did not accept this: {f.error}</Text>}
      {!!f.note && !changed && <Text style={s.dim}>{f.note}</Text>}

      {f.kind === 'file' ? (
        <Text style={s.dim}>{f.value ? 'Tailored resume will be attached' : 'Optional upload, left empty'}</Text>
      ) : (f.kind === 'select' || f.kind === 'choice') && f.options.length > 0 ? (
        <View style={s.options}>
          {f.options.map((o) => (
            <Pressable key={o} onPress={() => onChange(f.fkey, o)} style={[s.option, value === o && s.optionOn]}>
              <Text style={[s.optionText, value === o && { color: '#0B0E13' }]}>{o}</Text>
            </Pressable>
          ))}
        </View>
      ) : (
        <TextInput
          style={[s.input, essay && { minHeight: 140 }]}
          multiline={essay}
          value={value}
          onChangeText={(v) => onChange(f.fkey, v)}
          placeholder={f.kind === 'search' ? 'Type it as the site lists it (or "Other")' : 'Your answer'}
          placeholderTextColor={c.dim}
        />
      )}
      {essay && (
        <View style={s.row}>
          <Btn ghost label={drafting ? 'Drafting…' : 'Draft from my stories'} onPress={draftEssay} />
          {!!value && <Text style={s.dim}>{value.trim().split(/\s+/).length} words</Text>}
        </View>
      )}
      {!!err && <Text style={s.errText}>{err}</Text>}
    </View>
  );
}

/** The whole filled application, editable: every question in the site's own order, laid out like the form
 *  (your edits are what gets submitted), plus the screenshot of the real page to compare against. */
function FormPreview({ visible, jobId, company, fields, values, onChange, onClose }: {
  visible: boolean; jobId: string; company: string; fields: DraftField[]; values: Record<string, string>;
  onChange: (k: string, v: string) => void; onClose: () => void;
}) {
  const insets = useSafeAreaInsets(); // status bar / notch: the modal draws under it
  const W = Dimensions.get('window').width;
  const [tab, setTab] = useState<'edit' | 'shot'>('edit');
  const [size, setSize] = useState<{ w: number; h: number } | null>(null);
  const [failed, setFailed] = useState(false);
  const uri = fileUrl(`/applications/${encodeURIComponent(jobId)}/screenshot`);
  useEffect(() => {
    if (visible && tab === 'shot' && !size) Image.getSize(uri, (w, h) => setSize({ w, h }), () => setFailed(true));
  }, [visible, tab, size, uri]);
  const edited = fields.filter((f) => (values[f.fkey] ?? '') !== f.value).length;
  return (
    <Modal visible={visible} animationType="slide" onRequestClose={onClose}>
      <Backdrop>
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : 'height'}>
        <View style={[s.modalHead, { paddingTop: insets.top + 12 }]}>
          <View style={{ flex: 1 }}>
            <Text style={s.h}>{company} application</Text>
            <Text style={s.dim}>{fields.length} questions{edited ? ` · ${edited} edited` : ''}</Text>
          </View>
          <Pressable style={s.doneBtn} onPress={onClose}><Text style={s.doneText}>Done</Text></Pressable>
        </View>
        <View style={[s.seg, { margin: 12, marginBottom: 0 }]}>
          {([['edit', '✎ Edit the form'], ['shot', 'Screenshot of the site']] as const).map(([k, label]) => (
            <Pressable key={k} onPress={() => setTab(k)} style={[s.segBtn, tab === k && s.segOn]}>
              <Text style={[s.segText, tab === k && { color: c.text }]}>{label}</Text>
            </Pressable>
          ))}
        </View>
        {tab === 'edit' ? (
          <ScrollView contentContainerStyle={{ padding: 12, paddingBottom: 60 }} keyboardShouldPersistTaps="handled">
            <View style={s.paper}>
              {fields.map((f) => <FieldEditor key={f.fkey} f={f} value={values[f.fkey] ?? ''} onChange={onChange} jobId={jobId} />)}
            </View>
            <Text style={[s.dim, { marginTop: 12 }]}>
              A question on the site that isn&apos;t listed here? Use &quot;Open live form&quot; to fill it in the app browser.
            </Text>
          </ScrollView>
        ) : (
          <>
            <Pressable onPress={() => Linking.openURL(uri)} style={{ padding: 12 }}>
              <Text style={s.link}>Open full size ↗</Text>
            </Pressable>
            {failed ? <Center><Text style={s.dim}>No screenshot for this draft yet.</Text></Center>
              : !size ? <Center><ActivityIndicator color={c.accent} /></Center>
              : (
                <ScrollView maximumZoomScale={3} minimumZoomScale={1}>
                  <Image source={{ uri }} resizeMethod="resize"
                    style={{ width: W, height: (W * size.h) / size.w, backgroundColor: '#fff' }} />
                </ScrollView>
              )}
          </>
        )}
      </KeyboardAvoidingView>
      </Backdrop>
    </Modal>
  );
}

const Center = ({ children }: { children: React.ReactNode }) => <View style={s.center}>{children}</View>;
const Section = ({ title, children, tint }: { title: string; children: React.ReactNode; tint?: string }) => (
  <View style={[s.section, tint ? { borderColor: tint } : null]}>
    <Text style={[s.h, tint ? { color: tint } : null]}>{title}</Text>
    {children}
  </View>
);
const Toggle = ({ label, value, onChange }: { label: string; value: boolean; onChange: (v: boolean) => void }) => (
  <View style={s.toggle}>
    <Text style={{ color: c.text, flex: 1 }}>{label}</Text>
    <Switch value={value} onValueChange={onChange} />
  </View>
);
const Btn = ({ label, onPress, ghost }: { label: string; onPress: () => void; ghost?: boolean }) => (
  <Pressable style={ghost ? s.ghost : s.submit} onPress={onPress}>
    <Text style={ghost ? s.ghostText : s.submitText}>{label}</Text>
  </Pressable>
);

const s = StyleSheet.create({
  wrap: { padding: 16, gap: 14, paddingBottom: 40 },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center', gap: 12, padding: 24 },
  back: { color: c.accent, fontSize: 15 },
  head: { flexDirection: 'row', gap: 12, alignItems: 'center' },
  company: { color: c.dim, fontWeight: '600' },
  title: { color: c.text, fontSize: 20, fontWeight: '700' },
  score: { fontSize: 26, fontWeight: '800' },
  link: { color: c.accent, marginTop: 4, fontWeight: '600' },
  warn: { color: c.warn, fontSize: 13 },
  blocked: { borderWidth: 1, borderColor: c.bad, borderRadius: 12, padding: 12, gap: 6 },
  blockedTitle: { color: c.bad, fontWeight: '700', fontSize: 15 },
  section: { backgroundColor: c.card, borderRadius: 16, padding: 14, gap: 10, borderWidth: 1, borderColor: c.border },
  h: { color: c.text, fontSize: 15, fontWeight: '700' },
  dim: { color: c.dim, fontSize: 13 },
  change: { gap: 4, paddingVertical: 6, borderTopWidth: 1, borderColor: c.border },
  changeWhat: { color: c.accent, fontSize: 11, fontWeight: '700', textTransform: 'uppercase' },
  before: { color: c.bad, fontSize: 12, textDecorationLine: 'line-through', opacity: 0.8 },
  after: { color: c.good, fontSize: 12 },
  field: { gap: 6, paddingVertical: 6, borderTopWidth: 1, borderColor: c.border },
  label: { color: c.text, fontSize: 14, fontWeight: '600', lineHeight: 19 },
  labelRow: { flexDirection: 'row', alignItems: 'flex-start', gap: 10 },
  qBtn: {
    width: 26, height: 26, borderRadius: 13, borderWidth: 1, borderColor: c.accent, alignItems: 'center',
    justifyContent: 'center', backgroundColor: c.accentSoft,
  },
  qBtnOn: { backgroundColor: c.accent },
  qText: { color: c.accent, fontWeight: '900', fontSize: 14 },
  help: { color: c.dim, fontSize: 12.5, fontStyle: 'italic', lineHeight: 17 },
  explain: { backgroundColor: c.accentSoft, borderRadius: 10, padding: 10, borderLeftWidth: 3, borderLeftColor: c.accent },
  explainText: { color: c.text, fontSize: 13, lineHeight: 19 },
  seg: { flexDirection: 'row', backgroundColor: c.card, borderRadius: 12, padding: 4, borderWidth: 1, borderColor: c.border },
  segBtn: { flex: 1, alignItems: 'center', paddingVertical: 8, borderRadius: 9 },
  segOn: { backgroundColor: c.accentSoft },
  segText: { color: c.dim, fontWeight: '700', fontSize: 13 },
  paper: { backgroundColor: c.card, borderRadius: 16, paddingHorizontal: 14, paddingVertical: 6, borderWidth: 1, borderColor: c.border },
  doneBtn: { backgroundColor: c.good, borderRadius: 10, paddingHorizontal: 18, paddingVertical: 9 },
  doneText: { color: '#0B0E13', fontWeight: '800' },
  more: { paddingHorizontal: 10, paddingVertical: 2, borderRadius: 8, backgroundColor: c.cardHi },
  moreText: { color: c.text, fontSize: 16, fontWeight: '900', lineHeight: 18 },
  modalHead: {
    flexDirection: 'row', alignItems: 'center', gap: 8, padding: 16, paddingTop: 48,
    borderBottomWidth: 1, borderColor: c.border,
  },
  source: { color: c.dim, fontSize: 11 },
  errText: { color: c.bad, fontSize: 12 },
  input: { backgroundColor: c.cardHi, color: c.text, borderRadius: 10, padding: 10, borderWidth: 1, borderColor: c.border, textAlignVertical: 'top' },
  options: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  option: { borderWidth: 1, borderColor: c.border, backgroundColor: c.cardHi, borderRadius: 10, paddingHorizontal: 10, paddingVertical: 7 },
  optionOn: { backgroundColor: c.accent, borderColor: c.accent },
  optionText: { color: c.text, fontSize: 13 },
  summary: { color: c.text, fontSize: 13 },
  row: { flexDirection: 'row', gap: 8, alignItems: 'center', flexWrap: 'wrap' },
  toggle: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 4 },
  footer: { flexDirection: 'row', gap: 10, padding: 12, borderTopWidth: 1, borderColor: c.border, backgroundColor: c.card },
  submit: { flex: 1, backgroundColor: c.good, borderRadius: 12, paddingVertical: 14, alignItems: 'center' },
  submitText: { color: '#0B0E13', fontWeight: '800', fontSize: 15 },
  ghost: { borderWidth: 1, borderColor: c.border, borderRadius: 10, paddingHorizontal: 14, paddingVertical: 10 },
  ghostText: { color: c.accent, fontWeight: '600' },
});
