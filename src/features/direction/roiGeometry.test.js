import assert from 'node:assert/strict';
import test from 'node:test';
import {
  insertZoneVertex, moveZoneHandle, normalizedPoint, removeZoneVertex, zoneIsValid,
} from './roiGeometry.js';

const zone = {
  id: 'a', name: 'Làn 1',
  polygon: [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]],
  direction_start: [0.2, 0.5], direction_end: [0.8, 0.5],
};
const other = { ...zone, id: 'b' };

test('normalizedPoint maps the pointer into the letterboxed picture and clamps', () => {
  const rect = { left: 100, top: 50, width: 400, height: 200 };
  assert.deepEqual(normalizedPoint(300, 150, rect), [0.5, 0.5]);
  assert.deepEqual(normalizedPoint(0, 999, rect), [0, 1]);
  assert.equal(normalizedPoint(1, 1, { left: 0, top: 0, width: 0, height: 0 }), null);
});

test('moveZoneHandle moves one vertex or vector endpoint and leaves other zones alone', () => {
  const moved = moveZoneHandle([zone, other], { zoneIndex: 0, kind: 'vertex', index: 2 }, [0.7, 0.6]);
  assert.deepEqual(moved[0].polygon, [[0.1, 0.1], [0.9, 0.1], [0.7, 0.6], [0.1, 0.9]]);
  assert.equal(moved[1], other);
  assert.deepEqual(zone.polygon[2], [0.9, 0.9]); // không sửa dữ liệu gốc
  assert.deepEqual(moveZoneHandle([zone], { zoneIndex: 0, kind: 'end' }, [0.3, 0.2])[0].direction_end, [0.3, 0.2]);
  assert.deepEqual(moveZoneHandle([zone], { zoneIndex: 0, kind: 'start' }, [0.3, 0.2])[0].direction_start, [0.3, 0.2]);
});

test('vertices can be added and removed but a polygon keeps at least three', () => {
  const added = insertZoneVertex([zone], 0, 1, [0.95, 0.5]);
  assert.deepEqual(added[0].polygon[2], [0.95, 0.5]);
  assert.equal(added[0].polygon.length, 5);
  const triangle = removeZoneVertex([zone], 0, 3);
  assert.equal(triangle[0].polygon.length, 3);
  assert.equal(removeZoneVertex(triangle, 0, 0)[0].polygon.length, 3);
});

test('zoneIsValid rejects shapes the backend would refuse', () => {
  assert.ok(zoneIsValid(zone));
  assert.equal(zoneIsValid({ ...zone, direction_end: [0.2, 0.5] }), false);
  assert.equal(zoneIsValid({ ...zone, polygon: [[0.1, 0.1], [0.5, 0.5], [0.9, 0.9]] }), false);
});
