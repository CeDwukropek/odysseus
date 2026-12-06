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
