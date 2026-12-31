import * as SecureStore from 'expo-secure-store';

export type Job = {
  id: string;
  company: string;
  title: string;
  url: string;
  locations: string[];
  terms: string[];
  score: number;
  reasons: string[];
  description: string;
  sponsorship: string;
  source: string;
};

export type FieldIssue = { kind: string; label: string };
export type StepReport = { total: number; complete: number; issues: FieldIssue[] };

export type InboxItem = {
  id: number;
  kind: 'question' | 'review_draft' | 'manual_step' | 'followup';
  job_id: string;
  answer_key: string;
  title: string;
  body: string;
  options: string[];
  payload: { finish_reason?: string; destination?: string; url?: string; steps?: Record<string, StepReport> };
  company?: string;
  job_title?: string;
  url?: string;
  score?: number;
  swipe?: string;
  priority?: number;
  pref_rank?: number;
  people?: number; // your LinkedIn connections at this company
};

/** An AI-written essay: the draft, the humanized version when there is one, or the questions it needs answered. */
export type Essay = {
  status: 'drafting' | 'ready' | 'needs_details' | 'failed';
  draft?: string;
  humanized?: string;
  note?: string;
  questions?: string[];
  details?: string;
  kept?: boolean; // the last Redo failed, so this is still the version you had
};

export type DraftField = {
  fkey: string;
  label: string;
  kind: 'text' | 'textarea' | 'select' | 'choice' | 'search' | 'file';
  options: string[];
  required: boolean;
  value: string;
  source: 'profile' | 'memory' | 'fuzzy' | 'essay' | 'blank' | 'resume' | 'file';
  route?: 'fact' | 'essay' | 'ask_user'; // missing on older drafts
  answer_key?: string;
  error?: string;
  note?: string;
  help?: string; // the form's own hint under the question
  essay?: Essay;
  limits?: { words: number; chars: number }; // 0 = the form names none
};

/** What you typed (only where it differs from the draft) and the exact essay texts you approved, by field. */
export type Edits = { values: Record<string, string>; confirmed: Record<string, string> };

export type Draft = {
  job_id: string;
  status: string;
  swipe?: string;
  company: string;
  title: string;
  url: string;
  score: number;
  notes: string;
  fields: DraftField[];
  captcha: boolean;
  missing: number;
  ai_ban?: string; // the form's own words, when it says not to use AI
  humanizer?: boolean;
  edits?: Edits;
  blocked: string[]; // required answers the form can't accept (e.g. your school isn't in its list, no "Other")
  resume: {
    changes: { what: string; before: string; after: string }[];
    pages: number | null;
    fit_summary: string;
    model: string;
    variant: string;
    has_master: boolean;
  };
};

export type Application = {
  app_id: number;
  job_id: string;
  status: string;
  company: string;
  title: string;
  url: string;
  score: number;
  updated_at: number;
  swipe: string;
  priority?: number;
  pref_rank?: number;
  people?: number;
  last_email: string | null; // "kind|subject" of the newest recruiting email
};

/** right = like, super = star, left = pass, clear = take back a like / star, dislike = and stop its draft */
export type SwipeDir = 'right' | 'left' | 'super' | 'clear' | 'dislike';
export type FlagReason = 'closed' | 'not_real' | 'ineligible' | 'not_relevant' | 'other';

export type Person = {
  id: string;
  name: string;
  headline: string;
  company: string;
  location: string;
  education: string;
  url: string;
  degree: number; // 1 = your LinkedIn connection
  source: string;
  score: number;
  tags: string[];
  reasons: string[];
  target: string;
  status: '' | 'saved' | 'contacted' | 'replied' | 'referred' | 'hidden';
  contacted_at: number | null;
  follow_up: boolean;
};
export type PeopleView = 'top' | 'neuralink' | 'gems' | 'network' | 'contacted';
export type PeopleStats = {
  total: number; network: number; neuralink: number; gems: number; contacted: number; replied: number;
  imported_at: number; searched_at: number; searching: boolean; unknown: number;
};

export type Opportunity = {
  id: string; name: string; org: string; url: string;
  kind: string; // fellowship | scholarship | grant | ambassador | program | summer_school | competition | conference_grant
  international: 'yes' | 'unclear'; eligibility: string; f1_note: string; amount: string;
  deadline: string; cycle: string; open_status: 'open' | 'closed' | 'rolling' | 'unknown'; year_level: string;
  fit: string; tags: string[]; source: 'curated' | 'search' | 'you'; status: '' | 'saved' | 'applied' | 'hidden';
  comment: string; score: number;
};

export type IdeaKind = 'startup' | 'hackathon' | 'github' | 'learn' | 'research';
export type Idea = {
  id: string; kind: IdeaKind; title: string; pitch: string; problem: string; why_now: string; edge: string;
  first_step: string; competition: string; risks: string; f1_note: string; tags: string[];
  scores: Record<string, number>; score: number; source: 'curated' | 'generated' | 'you';
  status: '' | 'saved' | 'doing' | 'done' | 'hidden'; comment: string; first_seen?: number;
  rubric: { key: string; label: string; weight: number; value?: number }[];
  critique?: Critique | null;
};
/** The Idea Critic's verdict: research (research-companion), startup (idea-validation-agents), hackathon (judges). */
/** What the writing model is doing for Ideas: drafting a kind (key = kind) or reworking one idea (key = its id). */
export type IdeaJob = {
  state: 'running' | 'done' | 'failed'; step?: string; added?: number; error?: string;
  new_id?: string; new_title?: string; at: number;
};
export type Critique = {
  verdict: 'PURSUE' | 'REFINE' | 'KILL' | 'TEST' | 'PIVOT' | 'DROP' | 'BUILD' | 'TWEAK' | 'SKIP';
  nugget: string; reasoning: string; next_question: string; for: string; against: string; by: string; at: number;
  score?: number; evidence?: string;
  dimensions: { key: string; label: string; signal: string; note: string }[];
  papers?: { title: string; url: string; date?: string }[];
};

/** An in-person San Francisco event from Luma, scored for you (reasons = the lanes it matched). */
export type CityEvent = {
  id: string; title: string; url: string; starts_at: number; ends_at: number; venue: string; address: string;
  hosts: string; price: string; free: number; description: string; score: number; reasons: string[];
  status: '' | 'saved' | 'going' | 'hidden';
};

export type Email = { kind: string; subject: string; sender: string; snippet: string; received_at: number };

let server = '';
let token = '';

export async function loadSettings() {
  server = (await SecureStore.getItemAsync('server')) ?? '';
  token = (await SecureStore.getItemAsync('token')) ?? '';
  return { server, token };
}

export async function saveSettings(s: { server: string; token: string }) {
  server = s.server.replace(/\/$/, '');
  token = s.token;
  await SecureStore.setItemAsync('server', server);
  await SecureStore.setItemAsync('token', token);
}

export function serverUrl() {
  return server;
}

export function authHeader() {
  return { Authorization: `Bearer ${token}` };
}

/** For links opened in the system browser / PDF viewer, which can't send headers. */
export function fileUrl(path: string) {
  return `${server}${path}${path.includes('?') ? '&' : '?'}t=${encodeURIComponent(token)}`;
}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  if (!server) throw new Error('Set the server address in Profile first');
  const res = await fetch(`${server}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...authHeader(), ...(init.headers ?? {}) },
  });
  if (!res.ok) {
    const text = await res.text();
    let detail = text;
    try {
      detail = JSON.parse(text).detail ?? text;
    } catch {}
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

const body = (b: unknown) => ({ method: 'POST', body: JSON.stringify(b) });

export const api = {
  feed: () => call<Job[]>('/feed?limit=25'),
  swipe: (id: string, direction: SwipeDir) =>
    call<{ applied_today: number; target: number }>(`/jobs/${encodeURIComponent(id)}/swipe`, body({ direction })),
  flag: (id: string, reason: FlagReason, comment = '') =>
    call(`/jobs/${encodeURIComponent(id)}/flag`, body({ reason, comment })),
  assistance: (job_id: string, step: string, report: StepReport) =>
    call<{ item: number | null }>('/assistance', body({ job_id, step, ...report })),
  inbox: () => call<InboxItem[]>('/inbox'),
  resolve: (id: number, action: string, answer = '') => call(`/inbox/${id}`, body({ action, answer })),
  draft: (jobId: string) => call<Draft>(`/applications/${encodeURIComponent(jobId)}/draft`),
  explain: (jobId: string, fkey: string) =>
    call<{ help: string; explanation: string }>(
      `/applications/${encodeURIComponent(jobId)}/explain?fkey=${encodeURIComponent(fkey)}`),
  approve: (jobId: string, values: Record<string, string>, use_master_resume: boolean, remember: boolean,
    confirmed: Record<string, string>) =>
    call(`/applications/${encodeURIComponent(jobId)}/approve`, body({ values, use_master_resume, remember, confirmed })),
  saveEdits: (jobId: string, edits: Edits) =>
    call(`/applications/${encodeURIComponent(jobId)}/edits`, { method: 'PUT', body: JSON.stringify(edits) }),
  skip: (jobId: string) => call(`/applications/${encodeURIComponent(jobId)}/skip`, { method: 'POST' }),
  essayRedo: (jobId: string, fkey: string, details = '', ask = false) =>
    call(`/applications/${encodeURIComponent(jobId)}/essay/redo`, body({ fkey, details, ask })),
  essayState: (jobId: string, fkey: string) =>
    call<{ value: string; source: DraftField['source']; essay?: Essay }>(
      `/applications/${encodeURIComponent(jobId)}/essay?fkey=${encodeURIComponent(fkey)}`),
  samples: () => call<string[]>('/writing-samples'),
  saveSamples: (items: string[]) => call('/writing-samples', { method: 'PUT', body: JSON.stringify(items) }),
  addJob: (url: string, title = '', company = '', description = '', page_title = '') =>
    call<{ job_id: string; company: string; title: string }>('/jobs/manual', body({ url, title, company, description, page_title })),
  autofillResolve: (req: { job_id: string; company: string; fields: unknown[] }) =>
    call<{ values: Record<string, string>; kinds?: Record<string, string>; warning?: string }>('/autofill/resolve', body(req)),
  history: () => call<unknown>('/profile/history'),
  essayDraft: (req: { question: string; word_limit: number; job_id: string; company: string; title: string; posting: string }) =>
    call<{ draft: string }>('/essay/draft', body(req)),
  autofillRemember: (req: { job_id: string; company: string; fields: unknown[] }) =>
    call<{ saved: number }>('/autofill/remember', body(req)),
  emails: (jobId: string) => call<Email[]>(`/applications/${encodeURIComponent(jobId)}/emails`),
  mailStatus: () => call<{ enabled: boolean; address: string; at?: number }>('/mail/status'),
  runMail: () => call<{ enabled: boolean; checked?: number; updated?: number; error?: string }>('/run/mail', { method: 'POST' }),
  llm: () => call<{ provider: string; model: string; enabled: boolean }>('/settings/llm'),
  applications: () => call<Application[]>('/applications'),
  setStatus: (jobId: string, status: string) =>
    call(`/applications/${encodeURIComponent(jobId)}`, { method: 'PATCH', body: JSON.stringify({ status }) }),
  stats: () => call<any>('/stats'),
  profile: () => call<any>('/profile'),
  saveProfile: (patch: any) => call<any>('/profile', { method: 'PUT', body: JSON.stringify(patch) }),
  answers: () => call<any[]>('/answers'),
  putAnswer: (key: string, question: string, answer: string) =>
    call(`/answers/${encodeURIComponent(key)}`, { method: 'PUT', body: JSON.stringify({ question, answer }) }),
  stories: () => call<{ title: string; text: string }[]>('/stories'),
  saveStories: (items: { title: string; text: string }[]) =>
    call('/stories', { method: 'PUT', body: JSON.stringify(items) }),
  upcoming: () => call<any[]>('/upcoming'),
  registerDevice: (t: string) => call('/devices', body({ token: t })),
  runDiscover: () => call<any>('/run/discover', { method: 'POST' }),
  runApply: () => call<any>('/run/apply', { method: 'POST' }),
  people: (view: PeopleView, q = '') =>
    call<{ people: Person[]; stats: PeopleStats }>(`/people?view=${view}&q=${encodeURIComponent(q)}`),
  peopleDraft: (id: string) =>
    call<{ note: string; message: string; source: string }>(`/people/${encodeURIComponent(id)}/draft`),
  peopleStatus: (id: string, status: Person['status']) =>
    call(`/people/${encodeURIComponent(id)}/status`, body({ status })),
  peopleSearch: (companies: string[] = []) => call('/people/search', body({ companies })),
  peopleLookup: (ids: string[] = []) => call<{ looked_up?: number; found?: number }>('/people/lookup', body({ ids })),
  peopleImportLaptop: () => call<{ connections: number; new: number; file: string }>('/people/import-laptop', { method: 'POST' }),
  peopleImport: async (uri: string, name: string, mime?: string) => {
    const form = new FormData();
    form.append('file', { uri, name, type: mime || 'application/zip' } as any);
    const res = await fetch(`${server}/people/import`, { method: 'POST', headers: authHeader(), body: form });
    if (!res.ok) {
      const t = await res.text();
      let d = t;
      try { d = JSON.parse(t).detail ?? t; } catch {}
      throw new Error(d);
    }
    return res.json() as Promise<{ connections: number; new: number }>;
  },
  opportunities: (kind = '', view = 'all', q = '') =>
    call<{ items: Opportunity[]; counts: Record<string, number> }>(
      `/opportunities?kind=${kind}&view=${view}&q=${encodeURIComponent(q)}`),
  opportunityStatus: (id: string, status: Opportunity['status'], comment = '') =>
    call(`/opportunities/${encodeURIComponent(id)}/status`, body({ status, comment })),
  addOpportunity: (url: string, comment = '') =>
    call<{ id: string; name: string; international: string }>('/opportunities', body({ url, comment })),
  runOpportunities: () => call('/run/opportunities', { method: 'POST' }),
  ideas: (kind = '', view = 'all', q = '') =>
    call<{ items: Idea[]; llm: string }>(`/ideas?kind=${kind}&view=${view}&q=${encodeURIComponent(q)}`),
  ideaStatus: (id: string, status: Idea['status'], comment = '') =>
    call(`/ideas/${encodeURIComponent(id)}/status`, body({ status, comment })),
  ideaScores: (id: string, scores: Record<string, number>) =>
    call<{ scores: Record<string, number>; score: number }>(`/ideas/${encodeURIComponent(id)}/scores`, body({ scores })),
  addIdea: (kind: IdeaKind, title: string, pitch: string) =>
    call<{ id: string; scored: boolean }>('/ideas', body({ kind, title, pitch })),
  events: (view = 'top') => call<{ items: CityEvent[]; last_run: number }>(`/events?view=${view}`),
  eventStatus: (id: string, status: CityEvent['status']) =>
    call(`/events/${encodeURIComponent(id)}/status`, body({ status })),
  findEvents: () => call('/run/events', { method: 'POST' }),
  critiqueIdea: (id: string) => call(`/run/ideas/${encodeURIComponent(id)}/critique`, { method: 'POST' }),
  generateIdeas: (kind: IdeaKind, n = 5) => call(`/run/ideas?kind=${kind}&n=${n}`, { method: 'POST' }),
  reworkIdea: (id: string) => call(`/run/ideas/${encodeURIComponent(id)}/rework`, { method: 'POST' }),
  ideaJobs: () => call<Record<string, IdeaJob>>('/ideas/jobs'),
  uploadResume: async (uri: string, name: string) => {
    const form = new FormData();
    form.append('file', { uri, name, type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' } as any);
    const res = await fetch(`${server}/resume`, { method: 'POST', headers: authHeader(), body: form });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },
};
