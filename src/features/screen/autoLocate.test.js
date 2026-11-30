import assert from 'node:assert/strict';
import test from 'node:test';
import { MARKER_COLORS, pickMarkerRegion } from './autoLocate.js';

const monitor = { left: 1920, top: 0, width: 1920, height: 1080 };
const player = { monitor_index: 2, x: 1000, y: 420, width: 840, height: 473, monitor };
const layout = { width: 560, height: 315, devicePixelRatio: 1.5 };

test('picks the rectangle seen with both marker colours', () => {
  const second = [{ ...player, x: 1001, height: 472 }];
  assert.deepEqual(pickMarkerRegion([player], second, layout), {
    monitorIndex: 2, monitor, region: { x: 1000, y: 420, width: 840, height: 473 },
  });
});

test('rejects page content that only matches one colour', () => {
  const banner = { monitor_index: 1, x: 0, y: 0, width: 900, height: 200, monitor };
  assert.equal(pickMarkerRegion([banner], [], layout), null);
  assert.equal(pickMarkerRegion([banner, player], [{ ...player }], layout).monitorIndex, 2);
  assert.equal(pickMarkerRegion([player], [{ ...player, monitor_index: 1 }], layout), null);
});

test('rejects a partly covered marker whose size does not match the iframe', () => {
  const covered = { ...player, height: 300 };
  assert.equal(pickMarkerRegion([covered], [covered], layout), null);
  assert.notEqual(pickMarkerRegion([covered], [covered], null), null);
});

test('marker colours are saturated enough for the backend validator', () => {
  for (const color of MARKER_COLORS) assert.ok(Math.max(...color) - Math.min(...color) >= 120);
});
