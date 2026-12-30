import * as DocumentPicker from 'expo-document-picker';
import { useCallback, useEffect, useState } from 'react';
import { Alert, Linking, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { api, loadSettings, saveSettings } from '../api';
import { c } from '../theme';

export default function ProfileScreen({ onConnected }: { onConnected: () => void }) {
  const [conn, setConn] = useState({ server: '', token: '' });
  const [profile, setProfile] = useState<any>(null);
  const [answers, setAnswers] = useState<any[]>([]);
  const [samples, setSamples] = useState<string[]>([]);
  const [stories, setStories] = useState<{ title: string; text: string }[]>([]);
  const [upcoming, setUpcoming] = useState<any[]>([]);
  const [msg, setMsg] = useState('');

  const load = useCallback(async () => {
    try {
      const [p, a, st, up, sm] = await Promise.all([
        api.profile(), api.answers(), api.stories(), api.upcoming(), api.samples().catch(() => [])]);
      setProfile(p);
      setAnswers(a);
      setStories(st);
      setSamples(sm);
      setUpcoming(up);
      setMsg('');
    } catch (e: any) {
      setMsg(e.message);
    }
  }, []);

  useEffect(() => {
    loadSettings().then((s) => {
      setConn(s);
      if (s.server) load();
    });
  }, [load]);

  const connect = async () => {
    await saveSettings(conn);
    await load();
    onConnected();
  };

  const setLink = (k: string, v: string) => setProfile((p: any) => ({ ...p, links: { ...p.links, [k]: v } }));
  const saveProfile = async () => {
    await api.saveProfile({ links: profile.links, phone: profile.phone, email: profile.email });
    setMsg('Saved');
  };

  const pickResume = async () => {
    const r = await DocumentPicker.getDocumentAsync({
      type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
      copyToCacheDirectory: true,
    });
    if (r.canceled) return;
    const f = r.assets[0];
    try {
      await api.uploadResume(f.uri, f.name);
      setMsg('Resume uploaded. Matches rescored.');
      load();
    } catch (e: any) {
      Alert.alert('Upload failed', e.message);
    }
  };

  return (
    <ScrollView contentContainerStyle={s.wrap} keyboardShouldPersistTaps="handled">
      <Section title="Connection">
        <Field label="Server (e.g. http://100.x.y.z:8787 over Tailscale)" value={conn.server}
          onChange={(v) => setConn({ ...conn, server: v })} />
        <Field label="Access token" value={conn.token} secure onChange={(v) => setConn({ ...conn, token: v })} />
        <Btn label="Connect" onPress={connect} />
        {!!msg && <Text style={s.msg}>{msg}</Text>}
      </Section>

      {profile && (
        <>
          <Section title="Links">
            {['linkedin', 'github', 'website', 'project'].map((k) => (
              <Field key={k} label={k} value={profile.links[k] ?? ''} onChange={(v) => setLink(k, v)} />
            ))}
            <Field label="email" value={profile.email} onChange={(v) => setProfile({ ...profile, email: v })} />
            <Field label="phone" value={profile.phone} onChange={(v) => setProfile({ ...profile, phone: v })} />
            <Btn label="Save" onPress={saveProfile} />
          </Section>

          <Section title="Addresses">
            <Text style={s.note}>
              Default: {profile.addresses.default.city}, {profile.addresses.default.state}.{'\n'}
              Precise ({profile.addresses.precise.street}, {profile.addresses.precise.city}) is used only when a form asks for a street address.
            </Text>
          </Section>

          <Section title="Resume">
            <Text style={s.note} numberOfLines={2}>{profile.resume.master_docx.split(/[\\/]/).pop()}</Text>
            <Text style={s.note}>Max pages: {profile.resume.max_pages}. Each job gets a tailored copy (wording only, no invented facts).</Text>
            <Btn label="Replace master resume (.docx)" onPress={pickResume} />
          </Section>

          <Section title={`Answer memory (${answers.length})`}>
            <Text style={s.note}>Every answer you give is reused on later applications. Edit any of them here.</Text>
            {answers.map((a) => (
              <AnswerRow key={a.key} item={a} onSave={(v) => api.putAnswer(a.key, a.question, v).then(load)} />
            ))}
          </Section>

          <Section title="Story bank (for short answers)">
            <Text style={s.note}>
              Write real moments in your own words: a hard bug, your main project, a team you led. Drafts are built only from these and your resume.
            </Text>
            {stories.map((st, i) => (
              <View key={i} style={{ gap: 6 }}>
                <TextInput style={s.input} value={st.title} placeholder="Title" placeholderTextColor={c.dim}
                  onChangeText={(v) => setStories(stories.map((x, j) => (j === i ? { ...x, title: v } : x)))} />
                <TextInput style={[s.input, { minHeight: 90 }]} multiline value={st.text} placeholder="What happened, what you did, the result"
                  placeholderTextColor={c.dim}
                  onChangeText={(v) => setStories(stories.map((x, j) => (j === i ? { ...x, text: v } : x)))} />
              </View>
            ))}
            <View style={s.row}>
              <Btn ghost label="+ Story" onPress={() => setStories([...stories, { title: '', text: '' }])} />
              <Btn label="Save stories" onPress={() => api.saveStories(stories).then(() => setMsg('Stories saved'))} />
            </View>
          </Section>

          <Section title="Your writing (so essays sound like you)">
            <Text style={s.note}>
              Paste two or three things you wrote yourself, a paragraph or more each. Essay drafts copy the voice, never the facts.
            </Text>
            {[0, 1, 2].map((i) => (
              <TextInput key={i} style={[s.input, { minHeight: 90 }]} multiline value={samples[i] ?? ''}
                placeholder={`Sample ${i + 1}`} placeholderTextColor={c.dim} maxLength={3000}
                onChangeText={(v) => setSamples([0, 1, 2].map((j) => (j === i ? v : samples[j] ?? '')))} />
            ))}
            <Btn label="Save samples" onPress={() => api.saveSamples(samples).then(() => setMsg('Writing samples saved'))} />
          </Section>

          <Section title="Upcoming programs">
            {upcoming.map((u) => (
              <Pressable key={u.name} onPress={() => Linking.openURL(u.url)} style={s.up}>
                <Text style={s.upName}>{u.name}</Text>
                <Text style={[s.note, u.status === 'likely open now' && { color: c.good }]}>
                  {u.status} · deadline ~month {u.expected_deadline_month} · {u.note}
                </Text>
              </Pressable>
            ))}
            <Text style={s.note}>Dates are estimates from past cycles. The server watches each page and notifies you when it changes.</Text>
          </Section>

          <Section title="Agent">
            <View style={s.row}>
              <Btn ghost label="Find jobs now" onPress={() => api.runDiscover().then((r) => setMsg(JSON.stringify(r.autopilot_queued) + ' queued'))} />
              <Btn ghost label="Process queue" onPress={() => api.runApply().then((r) => setMsg(`${r.length} processed`))} />
            </View>
          </Section>
        </>
      )}
    </ScrollView>
  );
}

function AnswerRow({ item, onSave }: { item: any; onSave: (v: string) => void }) {
  const [v, setV] = useState(item.answer ?? '');
  return (
    <View style={{ gap: 4 }}>
      <Text style={s.label}>{item.question}</Text>
      <View style={s.row}>
        <TextInput style={[s.input, { flex: 1 }]} value={v} onChangeText={setV} placeholderTextColor={c.dim} />
        {v !== (item.answer ?? '') && <Btn label="Save" onPress={() => onSave(v)} />}
      </View>
    </View>
  );
}

const Section = ({ title, children }: { title: string; children: React.ReactNode }) => (
  <View style={s.section}>
    <Text style={s.h}>{title}</Text>
    {children}
  </View>
);
const Field = ({ label, value, onChange, secure }: { label: string; value: string; onChange: (v: string) => void; secure?: boolean }) => (
  <View style={{ gap: 4 }}>
    <Text style={s.label}>{label}</Text>
    <TextInput style={s.input} value={value} onChangeText={onChange} secureTextEntry={secure} autoCapitalize="none"
      autoCorrect={false} placeholderTextColor={c.dim} />
  </View>
);
const Btn = ({ label, onPress, ghost }: { label: string; onPress: () => void; ghost?: boolean }) => (
  <Pressable style={ghost ? s.ghost : s.btn} onPress={onPress}>
    <Text style={ghost ? s.ghostText : s.btnText}>{label}</Text>
  </Pressable>
);

const s = StyleSheet.create({
  wrap: { padding: 16, gap: 16, paddingBottom: 60 },
  section: { backgroundColor: c.card, borderRadius: 16, padding: 16, gap: 10, borderWidth: 1, borderColor: c.border },
  h: { color: c.text, fontSize: 16, fontWeight: '700' },
  label: { color: c.dim, fontSize: 12, textTransform: 'capitalize' },
  input: { backgroundColor: c.cardHi, color: c.text, borderRadius: 10, padding: 10, borderWidth: 1, borderColor: c.border, textAlignVertical: 'top' },
  note: { color: c.dim, fontSize: 12, lineHeight: 18 },
  msg: { color: c.warn, fontSize: 12 },
  row: { flexDirection: 'row', gap: 8, alignItems: 'center', flexWrap: 'wrap' },
  btn: { backgroundColor: c.accent, borderRadius: 10, paddingHorizontal: 14, paddingVertical: 10, alignSelf: 'flex-start' },
  btnText: { color: '#0B0E13', fontWeight: '700' },
  ghost: { borderWidth: 1, borderColor: c.border, borderRadius: 10, paddingHorizontal: 14, paddingVertical: 10 },
  ghostText: { color: c.accent, fontWeight: '600' },
  up: { paddingVertical: 6, borderBottomWidth: 1, borderColor: c.border },
  upName: { color: c.text, fontWeight: '600' },
});
