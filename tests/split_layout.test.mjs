import test from 'node:test';
import assert from 'node:assert/strict';

import { zoneAt, computeLayout, sideWidths, dragSize, zoneRect, mobileSplitHeight, TAB_H, MIN_CHAT_W } from '../static/js/splitLayout.js';

const safe = { left: 100, top: 0, right: 1500, bottom: 900 };  // 1400 × 900 workspace beside a 100 px nav

test('zoneAt: edges, corners and the top/bottom overlays', () => {
  assert.equal(zoneAt(800, -1, safe), 'fullscreen');
  assert.equal(zoneAt(800, 4, safe), 'maximize');
  assert.equal(zoneAt(800, 20, safe), 'top-half');
  assert.equal(zoneAt(800, 890, safe), 'bottom-half');
  assert.equal(zoneAt(1495, 450, safe), 'right-half');
  assert.equal(zoneAt(1495, 10, safe), 'right-top');      // corner stacks
  assert.equal(zoneAt(105, 850, safe), 'left-bottom');
  assert.equal(zoneAt(800, 450, safe), null);
});

test('a lone side window takes the whole side; the chat keeps its minimum', () => {
  const lay = computeLayout([{ id: 'a', zone: 'right-half', z: 1 }], safe, {});
  assert.deepEqual(lay.rects.a, { left: 800, top: 0, width: 700, height: 900 });
  assert.deepEqual(lay.splitters, [{ kind: 'side', side: 'right', x: 800, top: 0, height: 900 }]);
  const w = sideWidths(safe, { left: 900, right: 900 }, { left: true, right: true });
  assert.ok(w.left + w.right <= 1400 - MIN_CHAT_W);
});

test('stacking: a full-side window moves into the free slot; a lone top window spans the side', () => {
  let lay = computeLayout([{ id: 'a', zone: 'right-half', z: 1 }, { id: 'b', zone: 'right-top', z: 2 }], safe, { rightFrac: 0.4 });
  assert.equal(lay.zones.a, 'right-bottom');
  assert.deepEqual(lay.rects.b, { left: 800, top: 0, width: 700, height: 360 });
  assert.deepEqual(lay.rects.a, { left: 800, top: 360, width: 700, height: 540 });
  assert.ok(lay.splitters.some((s) => s.kind === 'stack' && s.y === 360));
  lay = computeLayout([{ id: 'b', zone: 'right-top', z: 2 }], safe, {});
  assert.equal(lay.rects.b.height, 900);
});

test('tabs: two windows in one slot share it under a tab strip, the top one is active', () => {
  const lay = computeLayout([{ id: 'a', zone: 'left-half', z: 5 }, { id: 'b', zone: 'left-half', z: 9 }], safe, { left: 500 });
  assert.equal(lay.tabs.length, 1);
  assert.deepEqual(lay.tabs[0].ids, ['a', 'b']);
  assert.equal(lay.tabs[0].active, 'b');
  assert.deepEqual(lay.rects.a, { left: 100, top: TAB_H, width: 500, height: 900 - TAB_H });
});

test('both sides at once, overlays untouched', () => {
  const lay = computeLayout([{ id: 'l', zone: 'left-half', z: 1 }, { id: 'r', zone: 'right-half', z: 1 }, { id: 'f', zone: 'fullscreen', z: 1 }],
    safe, { left: 400, right: 400 }, 1600, 900);
  assert.equal(lay.rects.l.width, 400);
  assert.equal(lay.rects.r.left, 1100);
  assert.deepEqual(lay.rects.f, { left: 0, top: 0, width: 1600, height: 900 });
});

test('dragSize clamps and the preview shows the target slot', () => {
  assert.equal(dragSize({ kind: 'side', side: 'right' }, 1300, 0, safe, {}).right, 320);   // MIN_SIDE_W
  assert.equal(dragSize({ kind: 'stack', side: 'left' }, 0, 50, safe, {}).leftFrac, 0.2);
  assert.deepEqual(zoneRect('left-bottom', safe, { left: 500 }), { left: 100, top: 450, width: 500, height: 450 });
});

test('phone divider: height in % of the screen, clamped; the bottom edge leaves split', () => {
  assert.equal(mobileSplitHeight(400, 800), 50);
  assert.equal(mobileSplitHeight(10, 800), 85);
  assert.equal(mobileSplitHeight(700, 800), 25);
  assert.equal(mobileSplitHeight(790, 800), null);
});
