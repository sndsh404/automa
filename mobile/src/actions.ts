import type { InboxItem } from './api';

const categories: Record<string, string> = {
  captcha: 'Verification', verification: 'Verification', login: 'Sign in', session: 'Sign in',
  documents: 'Documents', missing: 'Missing info', consent: 'Consent', form: 'Form issues',
  assessment: 'Assessments', interview: 'Interviews', confirmation: 'Check submission',
  review: 'Review', manual: 'Manual',
};

export const issueAction: Record<string, string> = {
  missing: 'Enter', documents: 'Upload', selection: 'Select', failed: 'Check value',
  consent: 'Confirm', verification: 'Verify', login: 'Sign in', embedded: 'Open form',
  captcha: 'Verify', manual: 'Review',
};

export function checklist(i: InboxItem) {
  const steps = Object.values(i.payload?.steps ?? {});
  return {
    complete: steps.reduce((n, s) => n + s.complete, 0),
    total: steps.reduce((n, s) => n + s.total, 0),
    issues: steps.flatMap((s, index) => s.issues.map(issue => ({ ...issue, group: steps.length > 1 ? index + 1 : 0 }))),
  };
}

export function reason(i: InboxItem): string {
  const code = i.payload?.finish_reason;
  if (code && Object.hasOwn(categories, code)) return code;
  if (i.kind === 'question') return 'missing';
  if (i.kind === 'manual_step') return 'manual';
  if (/showed a CAPTCHA on Submit|CAPTCHA on the page/i.test(i.body)) return 'captcha';
  if (/emailed you a verification code/i.test(i.body)) return 'verification';
  return i.title.startsWith('Fix') ? 'form' : 'review';
}

export const category = (i: InboxItem) => categories[reason(i)];
export const label = (i: InboxItem) => {
  switch (reason(i)) {
    case 'captcha': return 'CAPTCHA';
    case 'verification': return 'Verify identity or code';
    case 'session': return 'Session expired';
    default: return category(i);
  }
};

export type Target = { job: string; item?: string };
export function parseLink(url: string) {
  const m = /^automa:\/\/(\w+)\/?(?:\?job=([^&#]+)(?:&item=(\d+))?)?$/.exec(url);
  if (!m) return null;
  try {
    return { tab: m[1], job_id: m[2] && decodeURIComponent(m[2]), item_id: m[3] };
  } catch { return null; }
}

export function findTask(items: InboxItem[], target: Target) {
  const matches = items.filter(i => i.job_id === target.job &&
    (target.item ? String(i.id) === target.item : i.kind !== 'question'));
  return matches.length === 1 ? matches[0] : undefined;
}

// Resolve URLs only from the authenticated inbox, never from an incoming link.
export function browserTarget(i: InboxItem) {
  const live = Object.keys(i.payload?.steps ?? {}).some(k => k !== 'draft');
  if (i.kind !== 'manual_step' && !(i.kind === 'review_draft' &&
     (live || (i.payload?.destination !== 'review' && ['captcha', 'verification', 'form'].includes(reason(i)))))) return null;
  const url = i.payload?.url || i.url;
  return url && /^https?:\/\/[^/\s]+/i.test(url)
    ? { url, jobId: i.job_id, company: i.company, role: i.job_title, guided: true } : null;
}
