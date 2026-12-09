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
  assert.deepEqual(containerState({ ...c, state: 'exited', exit_code: 255 }), ['err', 'Padł (kod 255)']);
  assert.deepEqual(containerState({ ...c, state: 'exited', exit_code: 137, oom: true }), ['err', 'Zabity (OOM)']);
});
