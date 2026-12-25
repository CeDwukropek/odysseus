import test from 'node:test';
import assert from 'node:assert/strict';
import { describeRuns } from '../static/js/emailLibrary/aiActivity.js';

test('running mail task wins the title, other tasks are ignored', () => {
  const { title, rows } = describeRuns([
    { action: 'daily_brief', status: 'success' },
    { action: 'check_email_urgency', status: 'success', started_at: '2026-12-25T20:00:00', result: 'ok' },
    { action: 'extract_email_events', status: 'running', result: 'Checked 2/5' },
  ]);
  assert.equal(title, 'AI mieli: Kalendarz — Checked 2/5');
  assert.equal(rows.length, 2);
});

test('no runs', () => assert.equal(describeRuns([]).title, 'AI: brak przebiegów'));
