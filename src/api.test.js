import assert from 'node:assert/strict';
import test from 'node:test';
import { apiHeaders, apiMediaUrl, apiUrl, apiWebSocketUrl } from './api.js';

test('builds API URLs without duplicate slashes', () => {
  assert.equal(apiUrl('/api/health'), 'http://127.0.0.1:8000/api/health');
  assert.equal(apiUrl('api/health'), 'http://127.0.0.1:8000/api/health');
});

test('uses the matching WebSocket protocol', () => {
  assert.equal(apiWebSocketUrl('/api/screen/ws'), 'ws://127.0.0.1:8000/api/screen/ws');
});

test('adds an explicit token to the WebSocket URL when configured', () => {
  assert.equal(
    apiWebSocketUrl('/api/screen/ws', 'runtime-test-token'),
    'ws://127.0.0.1:8000/api/screen/ws?access_token=runtime-test-token',
  );
});

test('preserves caller headers while adding no API token in the default configuration', () => {
  const headers = apiHeaders({ 'Content-Type': 'application/json' });
  assert.equal(headers.get('Content-Type'), 'application/json');
  assert.equal(headers.get('X-API-Token'), null);
});

test('adds a configured API token without replacing caller headers', () => {
  const headers = apiHeaders({ 'Content-Type': 'application/json' }, 'runtime-test-token');
  assert.equal(headers.get('Content-Type'), 'application/json');
  assert.equal(headers.get('X-API-Token'), 'runtime-test-token');
});

test('builds media URLs with the token as a query parameter', () => {
  assert.equal(
    apiMediaUrl('/api/analysis/job-1/video', 'runtime-test-token'),
    'http://127.0.0.1:8000/api/analysis/job-1/video?access_token=runtime-test-token',
  );
  assert.equal(apiMediaUrl('/api/analysis/job-1/video'), 'http://127.0.0.1:8000/api/analysis/job-1/video');
  assert.equal(apiMediaUrl(''), '');
});

test('can open a WebSocket without putting the token in the URL', () => {
  assert.equal(apiWebSocketUrl('/api/screen/ws', ''), 'ws://127.0.0.1:8000/api/screen/ws');
});
