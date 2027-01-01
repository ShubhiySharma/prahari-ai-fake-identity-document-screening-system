import test from 'node:test';
import assert from 'node:assert/strict';

import helpers from '../js/helpers.js';

const {
  DEFAULT_MAX_UPLOAD_BYTES,
  ALLOWED_TYPES,
  setMaxUploadBytes,
  uploadLimitLabel,
  validateFile,
  messageForStatus,
  mimeForFile,
  esc,
  formatPercent,
  defaultText,
  createIdempotencyKey,
  pollDelayMs,
  jobStageStates
} = helpers;

const makeFile = (name, type, size = 1024) => ({ name, type, size });

test('exposes helpers through the browser namespace and module exports', () => {
  assert.equal(globalThis.PrahariHelpers, helpers);
  assert.equal(DEFAULT_MAX_UPLOAD_BYTES, 10 * 1024 * 1024);
  assert.deepEqual(ALLOWED_TYPES, ['image/png', 'image/jpeg', 'image/webp']);
});

test('validateFile accepts supported MIME types', () => {
  for (const type of ALLOWED_TYPES) {
    assert.equal(validateFile(makeFile('document.bin', type), 'Identity document'), null);
  }
});

test('validateFile accepts a browser file without a MIME type', () => {
  assert.equal(validateFile(makeFile('document', ''), 'Identity document'), null);
});

test('validateFile rejects unsupported MIME types with the exact message', () => {
  assert.equal(
    validateFile(makeFile('document.gif', 'image/gif'), 'Identity document'),
    'Identity document must be a PNG, JPEG, or WebP image.'
  );
  assert.equal(
    validateFile(makeFile('document.pdf', 'application/pdf'), 'Reference face'),
    'Reference face must be a PNG, JPEG, or WebP image.'
  );
});

test('validateFile rejects empty files and keeps the label', () => {
  assert.equal(
    validateFile(makeFile('document.png', 'image/png', 0), 'Identity document'),
    'Identity document is empty. Choose a readable image.'
  );
  assert.equal(
    validateFile(makeFile('selfie.jpg', 'image/jpeg', 0), 'Reference face'),
    'Reference face is empty. Choose a readable image.'
  );
});

test('validateFile accepts the exact 10 MB boundary and rejects larger files', () => {
  assert.equal(
    validateFile(makeFile('document.png', 'image/png', DEFAULT_MAX_UPLOAD_BYTES), 'Identity document'),
    null
  );
  assert.equal(
    validateFile(makeFile('document.png', 'image/png', DEFAULT_MAX_UPLOAD_BYTES + 1), 'Identity document'),
    'Identity document is 10.0 MB — the limit is 10 MB. Choose a smaller image.'
  );
  assert.equal(
    validateFile(makeFile('document.png', 'image/png', 11 * 1024 * 1024), 'Identity document'),
    'Identity document is 11.0 MB — the limit is 10 MB. Choose a smaller image.'
  );
});

test('a server-reported limit changes the check and both messages', (t) => {
  t.after(() => setMaxUploadBytes(DEFAULT_MAX_UPLOAD_BYTES));
  const limit = 25 * 1024 * 1024;
  assert.equal(setMaxUploadBytes(limit), limit);
  assert.equal(uploadLimitLabel(), '25 MB');
  assert.equal(validateFile(makeFile('document.png', 'image/png', limit), 'Identity document'), null);
  assert.equal(
    validateFile(makeFile('document.png', 'image/png', 26 * 1024 * 1024), 'Identity document'),
    'Identity document is 26.0 MB — the limit is 25 MB. Choose a smaller image.'
  );
  assert.equal(
    messageForStatus(413),
    'That image is too large for the server (25 MB limit). Choose a smaller image and try again.'
  );

  setMaxUploadBytes(1024 * 1024);
  assert.match(
    validateFile(makeFile('selfie.png', 'image/png', 2 * 1024 * 1024), 'Reference face'),
    /the limit is 1 MB/
  );
});

test('a missing or unusable reported limit keeps the limit in use', () => {
  for (const value of [undefined, null, 0, -1, 1.5, NaN, Infinity, '5242880', {}]) {
    assert.equal(setMaxUploadBytes(value), DEFAULT_MAX_UPLOAD_BYTES);
  }
  assert.equal(uploadLimitLabel(), '10 MB');
});

test('validateFile returns null when no file is selected', () => {
  assert.equal(validateFile(null, 'Identity document'), null);
  assert.equal(validateFile(undefined, 'Reference face'), null);
});

test('mimeForFile maps supported extensions case-insensitively', () => {
  assert.equal(mimeForFile(makeFile('document.png', 'application/octet-stream')), 'image/png');
  assert.equal(mimeForFile(makeFile('document.jpg', 'application/octet-stream')), 'image/jpeg');
  assert.equal(mimeForFile(makeFile('document.jpeg', 'application/octet-stream')), 'image/jpeg');
  assert.equal(mimeForFile(makeFile('document.webp', 'application/octet-stream')), 'image/webp');
  assert.equal(mimeForFile(makeFile('document.PNG', 'application/octet-stream')), 'image/png');
  assert.equal(mimeForFile(makeFile('document.JPEG', 'application/octet-stream')), 'image/jpeg');
});

test('mimeForFile falls back to the file MIME type and then octet-stream', () => {
  assert.equal(mimeForFile(makeFile('document.bmp', 'image/bmp')), 'image/bmp');
  assert.equal(mimeForFile(makeFile('document.bmp', '')), 'application/octet-stream');
  assert.equal(mimeForFile(makeFile('document', '')), 'application/octet-stream');
  assert.equal(mimeForFile(makeFile('photo.with.dots.png', '')), 'image/png');
});

test('messageForStatus maps every known status code to its exact message', () => {
  const expected = {
    401: 'Authentication is required for this request. Provide a valid API key and try again.',
    413: 'That image is too large for the server (10 MB limit). Choose a smaller image and try again.',
    415: 'That file type is not supported. Upload a PNG, JPEG, or WebP image.',
    422: 'The server could not read that image. Check the file is a valid, uncorrupted image and try again.',
    500: 'The server hit an internal error while screening. Please try again in a moment.',
    503: 'A screening engine is unavailable right now. Please try again in a moment.'
  };
  for (const [status, message] of Object.entries(expected)) {
    assert.equal(messageForStatus(Number(status), 'server detail'), message);
    assert.equal(messageForStatus(Number(status)), message);
  }
});

test('messageForStatus uses detail for unknown codes and a generic fallback otherwise', () => {
  assert.equal(messageForStatus(418, 'Custom server detail.'), 'Custom server detail.');
  assert.equal(
    messageForStatus(418, ''),
    'The screening workflow could not complete (HTTP 418). Please try again.'
  );
  assert.equal(
    messageForStatus(502, null),
    'The screening workflow could not complete (HTTP 502). Please try again.'
  );
  assert.equal(messageForStatus(0), 'The screening workflow could not complete (HTTP 0). Please try again.');
});

test('esc escapes all HTML special characters', () => {
  assert.equal(
    esc(`<script>alert("x") & 'y'</script>`),
    '&lt;script&gt;alert(&quot;x&quot;) &amp; &#39;y&#39;&lt;/script&gt;'
  );
  assert.equal(esc('&<>"\''), '&amp;&lt;&gt;&quot;&#39;');
  assert.equal(esc('plain text'), 'plain text');
});

test('esc replaces null and undefined with the em dash and keeps other values', () => {
  assert.equal(esc(null), '—');
  assert.equal(esc(undefined), '—');
  assert.equal(esc(0), '0');
  assert.equal(esc(false), 'false');
  assert.equal(esc(42), '42');
});

test('formatPercent handles null, undefined, NaN, and invalid strings', () => {
  assert.equal(formatPercent(null), 'N/A');
  assert.equal(formatPercent(undefined), 'N/A');
  assert.equal(formatPercent(Number.NaN), 'N/A');
  assert.equal(formatPercent('not-a-number'), 'N/A');
});

test('formatPercent formats fractions with the requested precision', () => {
  assert.equal(formatPercent(0), '0.0%');
  assert.equal(formatPercent(0.1234), '12.3%');
  assert.equal(formatPercent(1), '100.0%');
  assert.equal(formatPercent(0.5, 0), '50%');
  assert.equal(formatPercent(0.1234, 2), '12.34%');
  assert.equal(formatPercent('0.25'), '25.0%');
});

test('createIdempotencyKey returns a header-safe non-empty key', () => {
  const first = createIdempotencyKey();
  const second = createIdempotencyKey();
  assert.match(first, /^[A-Za-z0-9_.:-]{1,128}$/);
  assert.match(second, /^[A-Za-z0-9_.:-]{1,128}$/);
  assert.notEqual(first, second);
});

test('pollDelayMs backs off and caps at ten seconds', () => {
  assert.equal(pollDelayMs(0), 1500);
  assert.equal(pollDelayMs(1), 3000);
  assert.equal(pollDelayMs(2), 6000);
  assert.equal(pollDelayMs(3), 10000);
  assert.equal(pollDelayMs(99), 10000);
});

test('jobStageStates reports queued, active, done, failed and cancelled states', () => {
  const stages = [
    { key: 'queued', label: 'Queued' },
    { key: 'ocr', label: 'Running OCR' },
    { key: 'tampering', label: 'Checking tampering cues' },
  ];
  const queued = jobStageStates({ status: 'queued', stage: 'queued', stages });
  assert.equal(queued[0].state, 'active');
  assert.equal(queued[0].statusLabel, 'Queued');
  assert.equal(queued[1].state, 'pending');

  const running = jobStageStates({ status: 'running', stage: 'ocr', stages });
  assert.equal(running[0].state, 'done');
  assert.equal(running[1].state, 'active');
  assert.equal(running[1].statusLabel, 'In progress');

  const completed = jobStageStates({ status: 'completed', stage: 'completed', stages });
  assert.ok(completed.every((stage) => stage.state === 'done'));

  const failed = jobStageStates({ status: 'failed', stage: 'failed', stage_index: 1, stages });
  assert.equal(failed[0].state, 'done');
  assert.equal(failed[1].state, 'failed');
  assert.equal(failed[1].statusLabel, 'Failed');

  const cancelling = jobStageStates({ status: 'cancelling', stage: 'ocr', stages });
  assert.equal(cancelling[1].state, 'cancelling');
  assert.equal(cancelling[1].statusLabel, 'Stopping');
});

test('defaultText falls back only for null, undefined, or an empty string', () => {
  assert.equal(defaultText(null), 'Not available');
  assert.equal(defaultText(undefined), 'Not available');
  assert.equal(defaultText(''), 'Not available');
  assert.equal(defaultText(null, 'Not checked'), 'Not checked');
  assert.equal(defaultText(undefined, 'Not checked'), 'Not checked');
  assert.equal(defaultText('', 'Not checked'), 'Not checked');
  assert.equal(defaultText(0, 'Not checked'), 0);
  assert.equal(defaultText(false, 'Not checked'), false);
  assert.equal(defaultText('Ready'), 'Ready');
});
