import assert from 'node:assert/strict';
import test from 'node:test';
import {
  DEFAULT_DIRECTION_SETTINGS, closePolygon, normalizeDirectionSettings, zonesForRequest,
} from './directionSettings.js';

test('normalizeDirectionSettings clamps values to backend limits', () => {
  assert.deepEqual(normalizeDirectionSettings(null), DEFAULT_DIRECTION_SETTINGS);
  assert.deepEqual(
    normalizeDirectionSettings({ confidence: 5, angle_threshold: 10, min_distance: 'x', confirm_frames: 7.6 }),
    { confidence: 0.9, angle_threshold: 95, min_distance: 2, confirm_frames: 8 },
  );
});

test('closePolygon drops a closing click near the first vertex only', () => {
  const square = [[0.2, 0.2], [0.6, 0.2], [0.6, 0.6], [0.2, 0.6]];
  assert.deepEqual(closePolygon([...square, [0.205, 0.198]]), square);
  assert.deepEqual(closePolygon(square), square);
  assert.equal(closePolygon([[0.2, 0.2], [0.6, 0.2], [0.21, 0.2]]).length, 3);
});

test('zonesForRequest falls back to saved camera config when nothing is drawn', () => {
  assert.equal(zonesForRequest([]), null);
  assert.deepEqual(zonesForRequest([{ id: 'a' }]), [{ id: 'a' }]);
});
