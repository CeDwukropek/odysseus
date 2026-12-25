import test from 'node:test';
import assert from 'node:assert/strict';

import { prettyCmd } from '../static/js/serverPanels/logic.js';

test('prettyCmd shortens the exe and path arguments to their names', () => {
  assert.equal(
    prettyCmd('"C:\\Users\\profe\\AppData\\Roaming\\uv\\python\\cpython-3.12\\python.exe" H:\\ml\\segformer\\train.py --epochs 50 --data "H:\\ml\\data\\512"'),
    'python train.py --epochs 50 --data 512',
  );
  assert.equal(prettyCmd('C:\\py\\python.exe -m torch.distributed.run train.py'), 'python -m torch.distributed.run train.py');
  assert.equal(prettyCmd('"C:\\Program Files\\LM Studio\\LM Studio.exe" --server'), 'LM Studio --server');
  assert.equal(prettyCmd('python.exe .\\runs\\train.py -c "a\\nb"'), 'python train.py -c "a\\nb"');
});

test('prettyCmd falls back when Windows gave no command line', () => {
  assert.equal(prettyCmd(null, 'python.exe'), 'python.exe');
  assert.equal(prettyCmd('', 'x.exe'), 'x.exe');
});

import { fmtBytes, containerState } from '../static/js/serverPanels/logic.js';

test('fmtBytes picks a readable unit', () => {
  assert.equal(fmtBytes(10106650624), '9.4 GB');
  assert.equal(fmtBytes(512), '512 B');
  assert.equal(fmtBytes(5 * 1024 * 1024), '5 MB');
  assert.equal(fmtBytes(null), '–');
});

test('containerState separates crashes from clean stops', () => {
  const c = { state: 'running', health: null, exit_code: 0, oom: false };
  assert.deepEqual(containerState(c), ['ok', 'Działa']);
  assert.deepEqual(containerState({ ...c, health: 'unhealthy' }), ['err', 'Unhealthy']);
  assert.deepEqual(containerState({ ...c, state: 'exited', exit_code: 143 }), ['idle', 'Zatrzymany']);
  assert.deepEqual(containerState({ ...c, state: 'exited', exit_code: 137, stopped: true }), ['idle', 'Zatrzymany']);
  assert.deepEqual(containerState({ ...c, state: 'exited', exit_code: 255 }), ['err', 'Padł (kod 255)']);
  assert.deepEqual(containerState({ ...c, state: 'exited', exit_code: 137, oom: true }), ['err', 'Zabity (OOM)']);
});

import { linePath } from '../static/js/serverPanels/logic.js';

test('linePath scales into the box and breaks the line on gaps', () => {
  const pts = [{ t: 0, v: 0 }, { t: 600, v: 50 }, { t: 6000, v: 100 }];
  assert.equal(linePath(pts, (p) => p.v, { w: 100, h: 10, max: 100, t0: 0, t1: 6000 }), 'M0.0,10.0L10.0,5.0M100.0,0.0');
  assert.equal(linePath([{ t: 0, v: 500 }], (p) => p.v, { w: 1, h: 10, max: 100, t0: 0, t1: 0 }), 'M0.0,0.0');
});

import { energySummary } from '../static/js/serverPanels/logic.js';

test('energySummary groups this month by source and projects the eWeLink quota', () => {
  const now = new Date(2026, 11, 15, 12, 0);
  const t = (d, h) => new Date(2026, 11, d, h).getTime() / 1000;
  const e = {
    sessions: [
      { by: 'email', start: t(14, 3), end: t(14, 3) + 900, wh: 30 },
      { by: 'email', start: t(15, 3), end: t(15, 3) + 600, wh: 20 },
      { by: 'czat', start: t(15, 9), end: t(15, 10), wh: null },
      { by: 'email', start: new Date(2026, 10, 30).getTime() / 1000, end: 0, wh: 999 },  // last month
    ],
    calls: { '2026-12': 1450 }, call_limit: 50000,
  };
  const s = energySummary(e, now);
  assert.deepEqual(s.bySource.email, { n: 2, wh: 50, min: 25 });
  assert.equal(s.bySource.czat.wh, 0);
  assert.equal(s.remoteWh, 50);
  assert.equal(s.sessions, 3);
  assert.deepEqual(s.calls, { used: 1450, limit: 50000, left: 48550, projected: 3100 });
});
