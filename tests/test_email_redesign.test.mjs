import test from 'node:test';
import assert from 'node:assert/strict';
import { groupPriorities, shortDate } from '../static/js/emailLibrary/redesign.js';

test('one section per message: urgent > reply > task; done mail is dropped', () => {
  const out = groupPriorities({
    urgent: [{ uid: 1 }], 'reply-soon': [{ uid: 1 }, { uid: 2 }, { uid: 3, is_answered: true }],
    'action-needed': [{ uid: 2 }, { uid: 4 }], bills: [{ uid: 4 }, { uid: 5 }],
  });
  assert.deepEqual(out.map((e) => [e.uid, e._section]), [[1, 'urgent'], [2, 'reply'], [4, 'task'], [5, 'task']]);
});

test('short dates', () => {
  const now = new Date(2026, 11, 25, 18, 0);
  assert.equal(shortDate(new Date(2026, 11, 25, 16, 24), now), '16:24');
  assert.equal(shortDate(new Date(2026, 11, 24, 1, 0), now), 'Wczoraj');
  assert.match(shortDate(new Date(2025, 10, 15), now), /15 lis 2025/);
  assert.equal(shortDate('', now), '');
});
