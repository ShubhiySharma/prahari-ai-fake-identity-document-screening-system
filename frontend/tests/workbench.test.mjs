import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import helpers from '../js/helpers.js';

const {
  SCAN_MODES,
  normalizeApiBase,
  apiUrl,
  imageUrl,
  safeImageRoute,
  buildQuery,
  normalizeScanMode,
  analyzePixels,
  assessQualityMetrics,
  deriveEvidence,
  mapRegionToImage,
  isValidRegion,
  historyQuery,
  historySignalStatus,
  formatTimestamp,
  formatBytes,
  combineEvidenceStatuses,
  deriveHealthStatus,
} = helpers;

const HERE = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND = path.resolve(HERE, '..');
const ROOT = path.resolve(FRONTEND, '..');
const APP_JS = fs.readFileSync(path.join(FRONTEND, 'js/app.js'), 'utf8');
const INDEX = fs.readFileSync(path.join(FRONTEND, 'index.html'), 'utf8');
const CSS = fs.readFileSync(path.join(FRONTEND, 'css/style.css'), 'utf8');

const makePixels = (width, height, colorAt) => {
  const data = new Uint8ClampedArray(width * height * 4);
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const value = colorAt(x, y);
      const index = (y * width + x) * 4;
      data[index] = value;
      data[index + 1] = value;
      data[index + 2] = value;
      data[index + 3] = 255;
    }
  }
  return data;
};

const fullResult = () => ({
  id: 'result-full',
  created_at: '2026-12-23T12:00:00+00:00',
  mode: 'DEMO',
  scan_mode: 'full',
  screening_risk: 'LOW',
  risk_score: 5,
  requires_manual_review: false,
  summary_explanation: 'Low risk based on available signals.',
  recommended_action: 'Standard review may proceed.',
  disclaimer: 'Screening cues only.',
  reasons: [],
  ocr: {
    status: 'ok',
    fields: {
      name: { value: 'SYNTHETIC SPECIMEN', confidence: 0.95 },
      id_number: { value: 'SPEC-1234', confidence: 0.91 },
    },
    raw_text: 'Name: SYNTHETIC SPECIMEN',
    boxes: [{ text: 'SYNTHETIC SPECIMEN' }],
    mrz: {
      detected: true,
      format: 'TD3',
      status: 'PASS',
      fields: { document_number: 'SPEC1234' },
      checks: [{ name: 'document_number', status: 'PASS', note: 'Matches.' }],
    },
  },
  barcode: { detected: true, status: 'match', symbology: 'QR', matches_ocr_id: true },
  validation: {
    status: 'PASS',
    checks: [{ rule: 'Name present', status: 'PASS' }],
    reasons: [],
  },
  tampering: {
    status: 'CHECKED',
    prediction: 'REAL',
    mode: 'DEMO HEURISTIC',
    tamper_probability_estimate: 0.1,
    suspicious_regions: [
      { rank: 1, x: 10, y: 20, width: 30, height: 40, strength: 0.5 },
    ],
    note: 'Compression cues are not proof.',
  },
  deepfake: {
    status: 'SUCCESS',
    prediction: 'CLEAR',
    manipulation_probability_estimate: 0.08,
    face_count: 1,
  },
  face_match: {
    status: 'SUCCESS',
    decision: 'MATCH',
    prediction: 'MATCH',
    cosine_similarity: 0.8,
    impersonation_probability: 0.05,
    match_probability: 0.95,
    classification_threshold: 0.5,
    document_face_count: 1,
    selfie_face_count: 1,
    explanation: 'Identity is consistent.',
  },
  evidence_breakdown: {
    identity: { status: 'MATCH', contribution_points: 0, explanation: 'Identity consistent.' },
    tampering: { status: 'REAL', contribution_points: 0, explanation: 'No strong cue.' },
    deepfake: { status: 'CLEAR', contribution_points: 0, explanation: 'No synthetic cue.' },
    validation: { status: 'PASS', contribution_points: 0, explanation: 'Rules passed.' },
    summary_explanation: 'Low risk based on available signals.',
    recommended_action: 'Standard review may proceed.',
  },
  images: {
    original: '/api/upload/original.png',
    processed: '/api/files/processed.jpg',
    heatmap: '/api/files/heatmap.jpg',
  },
});

const byId = (sections, id) => sections.find((section) => section.id === id);

test('all four screening modes are defined and connected to requested checks', () => {
  assert.deepEqual(Object.keys(SCAN_MODES), ['quick', 'full', 'identity', 'integrity']);
  assert.equal(SCAN_MODES.quick.requiresSelfie, false);
  assert.deepEqual(SCAN_MODES.quick.checks, ['ocr', 'validation', 'tampering']);
  assert.equal(SCAN_MODES.full.checks.includes('barcode'), true);
  assert.equal(SCAN_MODES.full.checks.includes('deepfake'), true);
  assert.equal(SCAN_MODES.full.checks.includes('identity'), true);
  assert.equal(SCAN_MODES.identity.requiresSelfie, true);
  assert.equal(SCAN_MODES.identity.checks.includes('barcode'), false);
  assert.deepEqual(SCAN_MODES.integrity.checks, ['ocr', 'validation', 'barcode', 'tampering']);
  assert.equal(SCAN_MODES.integrity.checks.includes('deepfake'), false);
  assert.equal(normalizeScanMode('quick'), 'quick');
  assert.equal(normalizeScanMode('not-a-mode'), 'full');
});

test('API and image URL helpers stay relative or on the configured origin', () => {
  assert.equal(normalizeApiBase('https://api.example.org/'), 'https://api.example.org');
  assert.equal(normalizeApiBase('  /gateway/  '), '/gateway');
  assert.equal(normalizeApiBase('javascript:alert(1)'), '');
  assert.equal(apiUrl('https://api.example.org/', '/api/health'), 'https://api.example.org/api/health');
  assert.equal(apiUrl('', 'api/health'), '/api/health');
  assert.equal(imageUrl('', '/api/files/a.jpg'), '/api/files/a.jpg');
  assert.equal(imageUrl('https://api.example.org', '/demo/demo_real_01.png'), 'https://api.example.org/demo/demo_real_01.png');
  assert.equal(safeImageRoute('/api/files/a.jpg'), '/api/files/a.jpg');
  assert.equal(safeImageRoute('https://evil.example/image.png'), null);
  assert.equal(safeImageRoute('/api/files/../secret'), null);
  assert.equal(safeImageRoute('/api/files/..\\secret'), null);
  assert.equal(imageUrl('', 'javascript:alert(1)'), null);
});

test('health status rendering covers demo, model, and failed payloads', () => {
  const demo = deriveHealthStatus({
    status: 'ok',
    mode: 'DEMO',
    engines: { ocr: false, face_model: false },
  });
  assert.equal(demo.state, 'online');
  assert.equal(demo.modeLabel, 'DEMO');
  assert.equal(demo.engineLabel, 'OCR: off | Face: off');

  const model = deriveHealthStatus({
    status: 'ok',
    mode: 'AI MODEL',
    engines: { ocr: true, face_model: true },
  });
  assert.equal(model.state, 'online');
  assert.equal(model.modeLabel, 'AI MODEL');
  assert.equal(model.engineLabel, 'OCR: on | Face: on');

  for (const payload of [null, { status: 'error' }, {
    status: 'ok',
    mode: 'DEMO',
    engines: { ocr: 'yes', face_model: false },
  }]) {
    const unavailable = deriveHealthStatus(payload);
    assert.equal(unavailable.state, 'offline');
    assert.equal(unavailable.modeLabel, 'Mode unavailable');
    assert.equal(unavailable.engineLabel, 'Engines unavailable');
  }
});

test('buildQuery skips empty values but keeps false and zero', () => {
  assert.equal(buildQuery({ a: '', b: null, c: undefined, d: 0, e: false }), '?d=0&e=false');
  assert.equal(buildQuery({ q: 'abc def', risk_level: 'HIGH' }), '?q=abc+def&risk_level=HIGH');
  assert.equal(buildQuery({}), '');
});

test('quality analysis measures a flat image as failed and a sharp checkerboard as pass', () => {
  const flat = analyzePixels(makePixels(320, 240, () => 128), 320, 240);
  assert.equal(flat.available, true);
  assert.equal(flat.width, 320);
  assert.equal(flat.height, 240);
  assert.ok(Math.abs(flat.meanBrightness - 128 / 255) < 0.01);
  assert.ok(flat.contrast < 0.01);
  assert.ok(flat.blurVariance < 0.01);
  const flatQuality = assessQualityMetrics(flat);
  assert.equal(flatQuality.status, 'FAILED');
  assert.equal(flatQuality.checks.find((check) => check.key === 'resolution').status, 'FAILED');
  assert.equal(flatQuality.checks.find((check) => check.key === 'contrast').status, 'FAILED');
  assert.equal(flatQuality.checks.find((check) => check.key === 'orientation').status, 'INFO');
  assert.equal(flatQuality.orientation, 'landscape');

  const checker = analyzePixels(
    makePixels(1200, 900, (x, y) => (((x >> 3) + (y >> 3)) % 2 === 0 ? 20 : 235)),
    1200,
    900
  );
  assert.equal(checker.available, true);
  assert.ok(checker.blurVariance > 1000);
  assert.ok(checker.contrast > 0.3);
  const checkerQuality = assessQualityMetrics(checker);
  assert.equal(checkerQuality.status, 'PASS');
  assert.equal(checkerQuality.checks.find((check) => check.key === 'blur').status, 'PASS');
  assert.equal(checkerQuality.checks.find((check) => check.key === 'resolution').status, 'PASS');
  assert.ok(checkerQuality.score >= 72);
  assert.equal(checkerQuality.checks.find((check) => check.key === 'readability').status, 'PASS');
});

test('quality check uses original dimensions for resolution and orientation', () => {
  const sampled = analyzePixels(makePixels(100, 100, () => 128), 100, 100, 1400, 900);
  assert.equal(sampled.width, 1400);
  assert.equal(sampled.height, 900);
  const quality = assessQualityMetrics(sampled);
  assert.equal(quality.orientation, 'landscape');
  assert.equal(quality.checks.find((check) => check.key === 'resolution').status, 'PASS');
  const portrait = assessQualityMetrics(analyzePixels(makePixels(100, 100, () => 128), 100, 100, 800, 1200));
  assert.equal(portrait.orientation, 'portrait');
});

test('quality analysis reports unavailable when pixel data is missing', () => {
  const bad = analyzePixels(null, 100, 100);
  assert.equal(bad.available, false);
  assert.equal(assessQualityMetrics(bad).status, 'UNAVAILABLE');
  assert.equal(assessQualityMetrics(null).status, 'UNAVAILABLE');
});

test('evidence explorer returns all six sections with PASS states for a clean result', () => {
  const sections = deriveEvidence(fullResult());
  assert.deepEqual(sections.map((section) => section.id), ['ocr', 'mrz', 'barcode', 'tampering', 'face', 'overall']);
  for (const section of sections) {
    assert.equal(section.status, 'PASS', section.id);
    assert.ok(section.result);
    assert.ok(section.explanation);
    assert.ok(section.limitations);
    assert.ok(section.action);
    assert.ok(Array.isArray(section.items));
  }
  assert.equal(byId(sections, 'tampering').items.some((item) => item.value.includes('Region #1') || item.label.includes('Region #1')), true);
  assert.equal(byId(sections, 'face').items.some((item) => item.label === 'Identity comparison' && item.value === 'MATCH'), true);
});

test('evidence explorer keeps unavailable, skipped, and inconclusive signals out of PASS', () => {
  const data = fullResult();
  data.ocr = { status: 'unavailable', warning: 'OCR engine could not process the image.', fields: {}, mrz: { detected: false, checks: [] } };
  data.barcode = { detected: false, status: 'skipped', matches_ocr_id: null, note: 'Not requested.' };
  data.tampering = { status: 'MODEL_UNAVAILABLE', prediction: 'MODEL UNAVAILABLE' };
  data.face_match = null;
  data.deepfake = { status: 'MODEL_UNAVAILABLE', prediction: 'MODEL UNAVAILABLE', face_count: 0 };
  data.validation = { status: 'WARNING', checks: [{ rule: 'Document text extraction', status: 'WARNING' }], reasons: ['Manual review.'] };
  data.screening_risk = 'UNKNOWN';
  data.risk_score = 0;
  data.requires_manual_review = true;
  data.recommended_action = 'Manual review required — automated verdict unavailable.';
  const sections = deriveEvidence(data);
  assert.equal(byId(sections, 'ocr').status, 'UNAVAILABLE');
  assert.equal(byId(sections, 'mrz').status, 'UNAVAILABLE');
  assert.equal(byId(sections, 'barcode').status, 'UNAVAILABLE');
  assert.equal(byId(sections, 'tampering').status, 'UNAVAILABLE');
  assert.equal(byId(sections, 'face').status, 'UNAVAILABLE');
  assert.equal(byId(sections, 'overall').status, 'UNKNOWN');

  const inconclusive = fullResult();
  inconclusive.ocr = { status: 'no_text_detected', fields: {}, mrz: { detected: false, checks: [] } };
  inconclusive.barcode = { detected: false, status: 'not_detected', optional_decoder_available: false };
  inconclusive.face_match = { status: 'LOW_QUALITY_FACE', decision: 'UNKNOWN', prediction: 'LOW QUALITY FACE', quality: { passed: false } };
  inconclusive.deepfake = { status: 'NO_FACE_DETECTED', prediction: 'NO FACE DETECTED', face_count: 0 };
  inconclusive.screening_risk = 'UNKNOWN';
  const inconclusiveSections = deriveEvidence(inconclusive);
  assert.equal(byId(inconclusiveSections, 'ocr').status, 'INCONCLUSIVE');
  assert.equal(byId(inconclusiveSections, 'barcode').status, 'INCONCLUSIVE');
  assert.equal(byId(inconclusiveSections, 'face').status, 'INCONCLUSIVE');
  assert.equal(byId(inconclusiveSections, 'overall').status, 'UNKNOWN');
});

test('evidence explorer distinguishes warnings and failed identity checks', () => {
  const warned = fullResult();
  warned.barcode = { detected: true, status: 'mismatch', matches_ocr_id: false };
  warned.deepfake = { status: 'SUCCESS', prediction: 'SUSPICIOUS', manipulation_probability_estimate: 0.71, face_count: 1 };
  warned.ocr.mrz.status = 'WARNING';
  warned.ocr.mrz.checks = [{ name: 'composite', status: 'WARNING', note: 'Check digit mismatch.' }];
  warned.tampering.prediction = 'TAMPERED';
  warned.screening_risk = 'HIGH';
  const warnedSections = deriveEvidence(warned);
  assert.equal(byId(warnedSections, 'mrz').status, 'WARNING');
  assert.equal(byId(warnedSections, 'barcode').status, 'WARNING');
  assert.equal(byId(warnedSections, 'tampering').status, 'WARNING');
  assert.equal(byId(warnedSections, 'face').status, 'WARNING');
  assert.equal(byId(warnedSections, 'overall').status, 'FAILED');
  assert.ok(byId(warnedSections, 'overall').explanation.includes('Low risk'));

  const mismatched = fullResult();
  mismatched.face_match = {
    status: 'SUCCESS',
    decision: 'IMPERSONATION',
    prediction: 'MISMATCH',
    cosine_similarity: 0.2,
    impersonation_probability: 0.92,
    document_face_count: 1,
    selfie_face_count: 1,
  };
  mismatched.screening_risk = 'HIGH';
  mismatched.risk_score = 45;
  mismatched.requires_manual_review = true;
  const failedSections = deriveEvidence(mismatched);
  assert.equal(byId(failedSections, 'face').status, 'FAILED');
  assert.equal(byId(failedSections, 'overall').status, 'FAILED');
  assert.equal(combineEvidenceStatuses(['PASS', 'WARNING']), 'WARNING');
  assert.equal(combineEvidenceStatuses(['WARNING', 'FAILED']), 'FAILED');
  assert.equal(combineEvidenceStatuses(['PASS', 'UNAVAILABLE']), 'UNAVAILABLE');
  assert.equal(combineEvidenceStatuses([]), 'UNKNOWN');
});

test('evidence survives empty or malformed backend payloads without throwing', () => {
  const sections = deriveEvidence({});
  assert.equal(sections.length, 6);
  assert.equal(byId(sections, 'ocr').status, 'UNAVAILABLE');
  assert.equal(byId(sections, 'face').status, 'UNAVAILABLE');
  assert.equal(byId(sections, 'overall').status, 'UNKNOWN');
  const bad = { ocr: null, validation: null, tampering: null, barcode: null, deepfake: null, face_match: null, evidence_breakdown: null, reasons: null };
  assert.equal(deriveEvidence(bad).length, 6);
});

test('region mapping scales backend coordinates and clamps invalid boxes', () => {
  assert.equal(isValidRegion({ x: 0, y: 0, width: 10, height: 10 }), true);
  assert.equal(isValidRegion({ x: 0, y: 0, width: 0, height: 10 }), false);
  assert.equal(isValidRegion(null), false);
  const mapped = mapRegionToImage({ rank: 2, x: 10, y: 20, width: 100, height: 50, strength: 0.4 }, 200, 100, 400, 200);
  assert.ok(Math.abs(mapped.leftPct - 5) < 0.001);
  assert.ok(Math.abs(mapped.topPct - 20) < 0.001);
  assert.ok(Math.abs(mapped.widthPct - 50) < 0.001);
  assert.ok(Math.abs(mapped.heightPct - 50) < 0.001);
  assert.equal(mapped.rank, 2);
  const edge = mapRegionToImage({ x: 190, y: 90, width: 50, height: 50 }, 200, 100, 200, 100);
  assert.ok(Math.abs(edge.leftPct - 95) < 0.001);
  assert.ok(Math.abs(edge.widthPct - 5) < 0.001);
  assert.ok(Math.abs(edge.heightPct - 10) < 0.001);
  assert.equal(mapRegionToImage({ x: 0, y: 0, width: 10, height: 10 }, 0, 100, 100, 100), null);
});

test('history query includes filters and keeps review false values', () => {
  const query = historyQuery({
    q: 'abc',
    risk_level: 'HIGH',
    manual_review: 'false',
    date_from: '2026-12-01',
    date_to: '2026-12-23',
  }, 20, 40);
  assert.ok(query.includes('q=abc'));
  assert.ok(query.includes('risk_level=HIGH'));
  assert.ok(query.includes('manual_review=false'));
  assert.ok(query.includes('date_from=2026-12-01'));
  assert.ok(query.includes('date_to=2026-12-23'));
  assert.ok(query.includes('limit=20'));
  assert.ok(query.includes('offset=40'));
  assert.equal(historyQuery({}, 20, 0), '?limit=20&offset=0');
  assert.equal(historySignalStatus('REAL'), 'PASS');
  assert.equal(historySignalStatus('MATCH'), 'PASS');
  assert.equal(historySignalStatus('TAMPERED'), 'FAILED');
  assert.equal(historySignalStatus('MISMATCH'), 'FAILED');
  assert.equal(historySignalStatus('NOT_CHECKED'), 'INCONCLUSIVE');
  assert.equal(historySignalStatus('MODEL_UNAVAILABLE'), 'UNAVAILABLE');
  assert.equal(historySignalStatus(''), 'UNKNOWN');
});

test('timestamp and byte formatters are stable for history and uploads', () => {
  assert.equal(formatTimestamp('2026-12-23T12:34:56+00:00'), '2026-12-23 12:34:56 UTC');
  assert.equal(formatTimestamp('not a date'), 'Unknown time');
  assert.equal(formatTimestamp(null), 'Unknown time');
  assert.equal(formatBytes(512), '512 B');
  assert.equal(formatBytes(2048), '2.0 KB');
  assert.equal(formatBytes(2 * 1024 * 1024), '2.0 MB');
  assert.equal(formatBytes(-1), 'N/A');
});

test('frontend includes the guided workflow, explorer, viewer, history, and report controls', () => {
  for (const id of [
    'stepper',
    'step-upload',
    'step-quality',
    'step-configure',
    'quality-results',
    'mode-grid',
    'loading',
    'results',
    'history-view',
    'history-filters',
    'history-search',
    'history-risk',
    'history-review',
    'history-from',
    'history-to',
    'history-table-wrap',
    'history-prev-btn',
    'history-next-btn',
  ]) {
    assert.ok(INDEX.includes(`id="${id}"`), `missing #${id}`);
  }
  assert.match(APP_JS, /scan_mode/);
  assert.match(APP_JS, /\/api\/screening\/jobs/);
  assert.match(APP_JS, /Idempotency-Key/);
  assert.match(APP_JS, /retry-poll-btn/);
  assert.match(APP_JS, /cancel-btn/);
  assert.match(APP_JS, /\/api\/audit\/runs/);
  assert.match(APP_JS, /\/api\/result\//);
  assert.match(APP_JS, /\/api\/report\//);
  assert.match(APP_JS, /createImageBitmap/);
  assert.match(APP_JS, /getImageData/);
  assert.match(APP_JS, /format === 'pdf' && response\.ok/);
  assert.match(APP_JS, /arrayBuffer\(\)/);
  assert.match(APP_JS, /viewer-compare/);
  assert.match(APP_JS, /evidence-panel/);
  assert.equal(APP_JS.includes('alert('), false);
  assert.ok(CSS.includes('.evidence-layout'));
  assert.ok(CSS.includes('.viewer-stage'));
  assert.ok(CSS.includes('@media (max-width: 760px)'));
});

test('demo scenario assets exist for both static and FastAPI serving', () => {
  const paths = Array.from(APP_JS.matchAll(/path: '(\/demo\/[^']+)'/g)).map((match) => match[1]);
  assert.ok(paths.length >= 5);
  for (const route of paths) {
    const fileName = path.basename(route);
    assert.ok(fs.existsSync(path.join(FRONTEND, 'demo', fileName)), `missing static ${fileName}`);
    assert.ok(fs.existsSync(path.join(ROOT, 'datasets', 'demo', fileName)), `missing dataset ${fileName}`);
  }
  assert.equal(APP_JS.includes('/demo/v2_scenarios/'), false);
});

test('deriveEvidence ignores null OCR confidence values without fabricating 0% (#41)', () => {
  const mixed = fullResult();
  mixed.ocr.fields = {
    name: { value: 'SYNTHETIC SPECIMEN', confidence: 0.9 },
    id_number: { value: 'SPEC-1234', confidence: null },
  };
  const mixedOcr = deriveEvidence(mixed).find((section) => section.id === 'ocr');
  assert.ok(mixedOcr.explanation.includes('90.0%'));
  assert.equal(mixedOcr.items.find((item) => item.label === 'Id Number').detail, 'OCR confidence unavailable');

  const allNull = fullResult();
  allNull.ocr.fields = {
    name: { value: 'SYNTHETIC SPECIMEN', confidence: null },
  };
  const nullOcr = deriveEvidence(allNull).find((section) => section.id === 'ocr');
  assert.equal(nullOcr.status, 'PASS');
  assert.ok(nullOcr.explanation.includes('unavailable'));
  assert.equal(nullOcr.explanation.includes('NaN'), false);
});
