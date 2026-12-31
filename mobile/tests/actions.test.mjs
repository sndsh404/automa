import test from 'node:test';
import assert from 'node:assert/strict';
import { checklist, browserTarget, category, findTask, parseLink } from '../src/actions.ts';

const first = { id: 11, job_id: 'ats:42/a&b', kind: 'review_draft', title: 'Fix before submit',
  company: 'Example', job_title: 'Intern', url: 'https://example.org/42', payload: { finish_reason: 'captcha' } };
const second = { ...first, id: 12, job_id: 'ats:43', url: 'https://example.org/43' };

test('ntfy resolves the right role even with identical names', () => {
  const link = parseLink('automa://inbox?job=ats%3A42%2Fa%26b&item=11');
  const hit = findTask([second, first], { job: link.job_id, item: link.item_id });
  assert.equal(browserTarget(hit).url, first.url);
  assert.equal(category(hit), 'Verification');
});
test('resolved alerts cannot select a newer draft or another job', () => {
  assert.equal(findTask([second, { ...first, id: 99 }], { job: first.job_id, item: '11' }), undefined);
  assert.equal(findTask([second], { job: first.job_id, item: '12' }), undefined);
});
test('old alerts require a unique match', () => {
  assert.equal(findTask([first, second], { job: first.job_id }), first);
  assert.equal(findTask([first, { ...first, id: 13 }], { job: first.job_id }), undefined);
});
test('invalid links and external redirect parameters are ignored', () => {
  assert.equal(parseLink('automa://inbox?job=%XX'), null);
  assert.equal(parseLink('automa://inbox?job=x&url=https://other.example'), null);
  assert.equal(browserTarget({ ...first, url: 'javascript:alert(1)' }), null);
});
test('drafts waiting for approval and follow-ups never launch a form', () => {
  assert.equal(browserTarget({ ...first, payload: { destination: 'review', finish_reason: 'captcha' } }), null);
  for (const code of ['assessment', 'confirmation', 'interview']) {
    assert.equal(browserTarget({ ...first, kind: 'followup', payload: { finish_reason: code } }), null);
  }
});
test('legacy CAPTCHA cards and manual jobs reopen the stored application', () => {
  assert.equal(browserTarget({ ...first, payload: {}, body: 'The site showed a CAPTCHA on Submit' }).jobId, first.job_id);
  assert.equal(browserTarget({ ...first, kind: 'manual_step', payload: { finish_reason: 'login' } }).jobId, first.job_id);
});

test('live checklist opens the stored application and groups remaining issues', () => {
  const step = { complete: 2, total: 3, issues: [{ kind: 'missing', label: 'School' }] };
  const item = { ...first, payload: { destination: 'review', steps: { a: step, b: step } } };
  assert.equal(browserTarget(item).url, first.url);
  assert.equal(checklist(item).complete, 4);
  assert.deepEqual(checklist(item).issues.map(i => i.group), [1, 2]);
  assert.equal(browserTarget({ ...first, payload: { destination: 'review', steps: { draft: step } } }), null);
});
