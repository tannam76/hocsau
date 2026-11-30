import assert from 'node:assert/strict';
import test from 'node:test';
import { youtubeCommand, youtubeEmbedUrl, youtubeVideoId } from './youtubeEmbed.js';

const SOURCE = 'https://www.youtube.com/embed/sJvEFrG0wq0?autoplay=1&mute=1&controls=1&rel=0';

test('embed URL hides the YouTube controls and autoplays muted', () => {
  const url = new URL(youtubeEmbedUrl(SOURCE, 'http://localhost:5173'));
  assert.equal(url.pathname, '/embed/sJvEFrG0wq0');
  const expected = { autoplay: '1', mute: '1', controls: '0', disablekb: '1', fs: '0', rel: '0', iv_load_policy: '3', playsinline: '1', enablejsapi: '1' };
  for (const [key, value] of Object.entries(expected)) assert.equal(url.searchParams.get(key), value, key);
  assert.equal(url.searchParams.get('origin'), 'http://localhost:5173');
});

test('non-YouTube URLs are left untouched and ids are extracted', () => {
  assert.equal(youtubeEmbedUrl('https://example.com/stream.m3u8'), 'https://example.com/stream.m3u8');
  assert.equal(youtubeVideoId(SOURCE), 'sJvEFrG0wq0');
  assert.equal(new URL(youtubeEmbedUrl(SOURCE)).searchParams.has('origin'), false);
});

test('player commands use the IFrame API message format', () => {
  assert.deepEqual(JSON.parse(youtubeCommand('playVideo')), { event: 'command', func: 'playVideo', args: [] });
});
