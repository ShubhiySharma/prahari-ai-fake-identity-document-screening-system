(function (root, factory) {
  const helpers = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = helpers;
  }
  if (root) {
    root.PrahariHelpers = helpers;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, () => {
  // Used until /api/health reports the limit the server really applies.
  // The server still enforces it, this just fails fast before upload.
  const DEFAULT_MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
  let maxUploadBytes = DEFAULT_MAX_UPLOAD_BYTES;

  // Ignores a missing or unusable value, so an older backend or a bad
  // response keeps the limit already in use.
  const setMaxUploadBytes = (value) => {
    if (Number.isSafeInteger(value) && value > 0) maxUploadBytes = value;
    return maxUploadBytes;
  };

  const uploadLimitLabel = () => `${Number((maxUploadBytes / 1024 / 1024).toFixed(1))} MB`;

  const ALLOWED_TYPES = ['image/png', 'image/jpeg', 'image/webp'];

  const SCAN_MODES = {
    quick: {
      id: 'quick',
      label: 'Quick Scan',
      summary: 'Fast document triage with OCR, rule validation, and ELA compression cues.',
      detail: 'Runs OCR, validation rules, and the DEMO HEURISTIC compression signal. Skips barcode, face matching, and deepfake analysis. Any selfie you attach is ignored.',
      checks: ['ocr', 'validation', 'tampering'],
      requiresSelfie: false,
      estimated: 'Fastest',
    },
    full: {
      id: 'full',
      label: 'Full Forensic Scan',
      summary: 'Every available signal: document checks, barcode, face authenticity, and identity comparison when a selfie is supplied.',
      detail: 'Runs OCR, validation, barcode/OCR consistency, ELA tampering localization, and deepfake analysis. If a reference face is attached, it adds identity verification and checks face authenticity on the selfie instead of the document portrait.',
      checks: ['ocr', 'validation', 'barcode', 'tampering', 'deepfake', 'identity'],
      requiresSelfie: false,
      estimated: 'Most complete',
    },
    identity: {
      id: 'identity',
      label: 'Identity Verification',
      summary: 'Biometric 1:1 comparison between the document portrait and a reference face.',
      detail: 'Requires a reference face image. Runs identity comparison, selfie face authenticity, OCR, validation, and tampering context. Skips barcode screening.',
      checks: ['ocr', 'validation', 'tampering', 'deepfake', 'identity'],
      requiresSelfie: true,
      estimated: 'Selfie required',
    },
    integrity: {
      id: 'integrity',
      label: 'Document Integrity',
      summary: 'Document-focused review: fields, MRZ, barcode consistency, and localized tampering cues.',
      detail: 'Runs OCR, validation rules, barcode/OCR consistency, and ELA tampering localization. Skips face matching and deepfake analysis. Any selfie you attach is ignored.',
      checks: ['ocr', 'validation', 'barcode', 'tampering'],
      requiresSelfie: false,
      estimated: 'Document only',
    },
  };

  const EVIDENCE_STATUSES = ['PASS', 'WARNING', 'FAILED', 'UNAVAILABLE', 'UNKNOWN', 'INCONCLUSIVE'];

  const validateFile = (file, label) => {
    if (!file) return null;
    const type = file.type || '';
    if (type && !ALLOWED_TYPES.includes(type)) {
      return `${label} must be a PNG, JPEG, or WebP image.`;
    }
    if (file.size === 0) return `${label} is empty. Choose a readable image.`;
    if (file.size > maxUploadBytes) {
      const mb = (file.size / 1024 / 1024).toFixed(1);
      return `${label} is ${mb} MB — the limit is ${uploadLimitLabel()}. Choose a smaller image.`;
    }
    return null;
  };

  const messageForStatus = (status, detail) => {
    const known = {
      401: 'Authentication is required for this request. Provide a valid API key and try again.',
      413: `That image is too large for the server (${uploadLimitLabel()} limit). Choose a smaller image and try again.`,
      415: 'That file type is not supported. Upload a PNG, JPEG, or WebP image.',
      422: 'The server could not read that image. Check the file is a valid, uncorrupted image and try again.',
      500: 'The server hit an internal error while screening. Please try again in a moment.',
      503: 'A screening engine is unavailable right now. Please try again in a moment.',
    };
    if (known[status]) return known[status];
    if (detail) return detail;
    return `The screening workflow could not complete (HTTP ${status}). Please try again.`;
  };

  const mimeForFile = (file) => {
    const ext = (file.name || '').split('.').pop()?.toLowerCase();
    const map = {
      png: 'image/png',
      jpg: 'image/jpeg',
      jpeg: 'image/jpeg',
      webp: 'image/webp',
    };
    return map[ext] || file.type || 'application/octet-stream';
  };

  const esc = (value) => String(value ?? '—').replace(/[&<>"']/g, (char) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[char]));

  const formatPercent = (value, digits = 1) => {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return 'N/A';
    return `${(Number(value) * 100).toFixed(digits)}%`;
  };

  const defaultText = (value, fallback = 'Not available') => {
    if (value === null || value === undefined || value === '') return fallback;
    return value;
  };

  // ---------------------------------------------------------------------
  // Safe URL, query, and formatting helpers
  // ---------------------------------------------------------------------

  const normalizeApiBase = (base) => {
    if (typeof base !== 'string') return '';
    const trimmed = base.trim().replace(/\/+$/, '');
    if (!trimmed) return '';
    if (!/^https?:\/\//i.test(trimmed) && !trimmed.startsWith('/')) return '';
    return trimmed;
  };

  const apiUrl = (base, path) => {
    const cleanBase = normalizeApiBase(base);
    const cleanPath = String(path || '').startsWith('/') ? String(path) : `/${path || ''}`;
    return `${cleanBase}${cleanPath}`;
  };

  const safeImageRoute = (value) => {
    if (typeof value !== 'string') return null;
    const route = value.trim();
    if (!route.startsWith('/api/') && !route.startsWith('/demo/')) return null;
    if (route.includes('..') || route.includes('\\')) return null;
    return route;
  };

  const imageUrl = (base, route) => {
    const safe = safeImageRoute(route);
    if (!safe) return null;
    return apiUrl(base, safe);
  };

  const buildQuery = (params) => {
    const query = new URLSearchParams();
    Object.entries(params || {}).forEach(([key, value]) => {
      if (value === null || value === undefined || value === '') return;
      if (Array.isArray(value)) return;
      query.set(key, String(value));
    });
    const text = query.toString();
    return text ? `?${text}` : '';
  };

  const normalizeScanMode = (value) => (SCAN_MODES[value] ? value : 'full');

  const humanizeKey = (value) => String(value ?? '')
    .replace(/[_-]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/\b\w/g, (char) => char.toUpperCase());

  const truncateText = (value, limit = 600) => {
    const text = String(value ?? '');
    if (text.length <= limit) return text;
    return `${text.slice(0, Math.max(0, limit - 1))}…`;
  };

  const formatTimestamp = (value) => {
    if (!value) return 'Unknown time';
    const parsed = new Date(value);
    if (Number.isNaN(parsed.getTime())) return 'Unknown time';
    return `${parsed.toISOString().slice(0, 19).replace('T', ' ')} UTC`;
  };

  const formatBytes = (bytes) => {
    const number = Number(bytes);
    if (!Number.isFinite(number) || number < 0) return 'N/A';
    if (number < 1024) return `${number} B`;
    if (number < 1024 * 1024) return `${(number / 1024).toFixed(1)} KB`;
    return `${(number / 1024 / 1024).toFixed(1)} MB`;
  };

  // ---------------------------------------------------------------------
  // Client-side image quality calculations (real pixel measurements)
  // ---------------------------------------------------------------------

  const clamp = (value, min = 0, max = 1) => Math.min(max, Math.max(min, value));

  const analyzePixels = (rgba, width, height, originalWidth, originalHeight) => {
    const w = Number(width);
    const h = Number(height);
    if (!Number.isInteger(w) || !Number.isInteger(h) || w < 1 || h < 1) {
      return { available: false, reason: 'Invalid image dimensions.' };
    }
    const sourceW = originalWidth === undefined ? w : Number(originalWidth);
    const sourceH = originalHeight === undefined ? h : Number(originalHeight);
    if (!Number.isFinite(sourceW) || !Number.isFinite(sourceH) || sourceW < 1 || sourceH < 1) {
      return { available: false, reason: 'Invalid original image dimensions.' };
    }
    if (!rgba || typeof rgba.length !== 'number' || rgba.length < w * h * 4) {
      return { available: false, reason: 'Pixel data is incomplete.' };
    }

    const step = Math.max(1, Math.ceil(Math.sqrt((w * h) / 250000)));
    const sw = Math.max(1, Math.floor((w - 1) / step) + 1);
    const sh = Math.max(1, Math.floor((h - 1) / step) + 1);
    const gray = new Float64Array(sw * sh);

    let sum = 0;
    let lowClip = 0;
    let highClip = 0;
    for (let sy = 0; sy < sh; sy += 1) {
      const y = Math.min(h - 1, sy * step);
      for (let sx = 0; sx < sw; sx += 1) {
        const x = Math.min(w - 1, sx * step);
        const index = (y * w + x) * 4;
        const r = rgba[index];
        const g = rgba[index + 1];
        const b = rgba[index + 2];
        const value = 0.299 * r + 0.587 * g + 0.114 * b;
        gray[sy * sw + sx] = value;
        sum += value;
        if (value <= 5) lowClip += 1;
        if (value >= 250) highClip += 1;
      }
    }

    const count = sw * sh;
    const mean = sum / count;
    let varianceSum = 0;
    for (let i = 0; i < gray.length; i += 1) {
      varianceSum += (gray[i] - mean) ** 2;
    }
    const contrast = Math.sqrt(varianceSum / count) / 255;

    let blurVariance = null;
    let edgeDensity = null;
    if (sw >= 3 && sh >= 3) {
      const laplacian = [];
      let edgeCount = 0;
      for (let y = 1; y < sh - 1; y += 1) {
        for (let x = 1; x < sw - 1; x += 1) {
          const center = gray[y * sw + x];
          const lap = 4 * center
            - gray[(y - 1) * sw + x]
            - gray[(y + 1) * sw + x]
            - gray[y * sw + (x - 1)]
            - gray[y * sw + (x + 1)];
          laplacian.push(lap);
          if (Math.abs(lap) > 18) edgeCount += 1;
        }
      }
      const lapMean = laplacian.reduce((total, value) => total + value, 0) / laplacian.length;
      const lapVariance = laplacian.reduce((total, value) => total + (value - lapMean) ** 2, 0) / laplacian.length;
      blurVariance = lapVariance;
      edgeDensity = edgeCount / laplacian.length;
    }

    return {
      available: true,
      width: sourceW,
      height: sourceH,
      meanBrightness: mean / 255,
      contrast,
      blurVariance,
      edgeDensity,
      clippingLow: lowClip / count,
      clippingHigh: highClip / count,
    };
  };

  const assessQualityMetrics = (metrics) => {
    if (!metrics || !metrics.available) {
      return {
        status: 'UNAVAILABLE',
        score: null,
        checks: [],
        orientation: 'unknown',
        metrics: metrics || {},
        reason: (metrics && metrics.reason) || 'Quality measurement did not run.',
      };
    }
    const width = Number(metrics.width);
    const height = Number(metrics.height);
    const minSide = Math.min(width, height);
    const pixels = width * height;
    const checks = [];

    const addCheck = (key, label, status, value, detail) => {
      checks.push({ key, label, status, value, detail });
    };

    const resolutionStatus = minSide >= 900 && pixels >= 700000
      ? 'PASS'
      : (minSide >= 500 && pixels >= 250000 ? 'WARNING' : 'FAILED');
    addCheck(
      'resolution',
      'Resolution',
      resolutionStatus,
      `${width} × ${height} px (${(pixels / 1000000).toFixed(1)} MP)`,
      resolutionStatus === 'PASS'
        ? 'Resolution is sufficient for a visual pre-check.'
        : resolutionStatus === 'WARNING'
          ? 'Resolution is limited. Small characters or portrait details may be lost.'
          : 'Resolution is too low for reliable screening detail.'
    );

    const blurStatus = metrics.blurVariance === null || metrics.blurVariance === undefined
      ? 'UNAVAILABLE'
      : metrics.blurVariance >= 160
        ? 'PASS'
        : (metrics.blurVariance >= 55 ? 'WARNING' : 'FAILED');
    addCheck(
      'blur',
      'Sharpness / blur',
      blurStatus,
      metrics.blurVariance === null || metrics.blurVariance === undefined
        ? 'Not measurable'
        : `Laplacian variance ${metrics.blurVariance.toFixed(1)}`,
      blurStatus === 'PASS'
        ? 'Edges are reasonably sharp.'
        : blurStatus === 'WARNING'
          ? 'Edges look soft. Check text and portrait clarity.'
          : blurStatus === 'FAILED'
            ? 'The image looks blurred or nearly flat.'
            : 'Image is too small to measure sharpness.'
    );

    const brightness = Number(metrics.meanBrightness);
    const brightnessStatus = brightness >= 0.22 && brightness <= 0.82
      ? 'PASS'
      : (brightness >= 0.12 && brightness <= 0.92 ? 'WARNING' : 'FAILED');
    addCheck(
      'brightness',
      'Brightness',
      brightnessStatus,
      `${(brightness * 100).toFixed(0)}% mean luminance`,
      brightnessStatus === 'PASS'
        ? 'Exposure is in a usable range.'
        : brightness < 0.22
          ? 'Image is dark. Glare or lighting may hide details.'
          : 'Image is very bright. Details may be washed out.'
    );

    const contrast = Number(metrics.contrast);
    const contrastStatus = contrast >= 0.12
      ? 'PASS'
      : (contrast >= 0.06 ? 'WARNING' : 'FAILED');
    addCheck(
      'contrast',
      'Contrast',
      contrastStatus,
      `${(contrast * 100).toFixed(1)}% luminance spread`,
      contrastStatus === 'PASS'
        ? 'Text and background separate reasonably well.'
        : 'Low contrast may make text and portrait details hard to read.'
    );

    const ratio = width / Math.max(1, height);
    const orientation = ratio >= 1.15 ? 'landscape' : (ratio <= 0.87 ? 'portrait' : 'square');
    addCheck(
      'orientation',
      'Orientation',
      'INFO',
      `${humanizeKey(orientation)} (${width} × ${height})`,
      'This measures image shape only. Confirm the document is upright and not mirrored.'
    );

    const blurScore = metrics.blurVariance === null || metrics.blurVariance === undefined
      ? 0
      : clamp(metrics.blurVariance / 220, 0, 1) * 100;
    const contrastScore = clamp(contrast / 0.18, 0, 1) * 100;
    const resolutionScore = clamp(minSide / 1000, 0, 1) * 100;
    const exposureScore = clamp(1 - Math.abs(brightness - 0.5) * 2, 0, 1) * 100;
    const readabilityScore = Math.round(
      blurScore * 0.35 + contrastScore * 0.25 + resolutionScore * 0.25 + exposureScore * 0.15
    );
    const readabilityStatus = readabilityScore >= 72
      ? 'PASS'
      : (readabilityScore >= 45 ? 'WARNING' : 'FAILED');
    addCheck(
      'readability',
      'Estimated readability',
      readabilityStatus,
      `${readabilityScore}/100`,
      'Estimated from sharpness, contrast, resolution, and exposure. This is not an OCR result.'
    );

    const failure = checks.some((check) => check.status === 'FAILED');
    const warning = checks.some((check) => check.status === 'WARNING');
    const unavailable = checks.some((check) => check.status === 'UNAVAILABLE');
    const status = failure ? 'FAILED' : (unavailable ? 'UNAVAILABLE' : (warning ? 'WARNING' : 'PASS'));

    return {
      status,
      score: readabilityScore,
      checks,
      orientation,
      metrics,
      reason: null,
    };
  };

  const evaluateQualityPixels = (rgba, width, height, originalWidth, originalHeight) =>
    assessQualityMetrics(analyzePixels(rgba, width, height, originalWidth, originalHeight));

  // ---------------------------------------------------------------------
  // Evidence model derived only from actual backend response fields
  // ---------------------------------------------------------------------

  const upper = (value, fallback = '') => String(value ?? fallback).trim().toUpperCase();

  const identityStatus = (faceMatch) => {
    if (!faceMatch || typeof faceMatch !== 'object' || Object.keys(faceMatch).length === 0) {
      return { status: 'UNAVAILABLE', label: 'Not requested' };
    }
    const decision = upper(faceMatch.decision || faceMatch.prediction);
    const rawStatus = upper(faceMatch.status);
    if (decision === 'MATCH') return { status: 'PASS', label: 'MATCH' };
    if (decision === 'IMPERSONATION' || decision === 'MISMATCH') {
      return { status: 'FAILED', label: decision };
    }
    if (rawStatus === 'LOW_QUALITY_FACE' || rawStatus === 'LOW QUALITY FACE') {
      return { status: 'INCONCLUSIVE', label: 'LOW QUALITY FACE' };
    }
    if (rawStatus === 'MODEL_UNAVAILABLE' || decision === 'MODEL UNAVAILABLE') {
      return { status: 'UNAVAILABLE', label: 'MODEL UNAVAILABLE' };
    }
    if (rawStatus === 'NO_FACE_DETECTED' || rawStatus === 'MULTIPLE_FACES_DETECTED' || rawStatus === 'FACE_VERIFICATION_ERROR') {
      return { status: 'INCONCLUSIVE', label: rawStatus.replace(/_/g, ' ') };
    }
    return { status: 'UNKNOWN', label: decision || rawStatus || 'Unknown' };
  };

  const deepfakeStatus = (deepfake) => {
    if (!deepfake || typeof deepfake !== 'object' || Object.keys(deepfake).length === 0) {
      return { status: 'UNAVAILABLE', label: 'Not available' };
    }
    const prediction = upper(deepfake.prediction);
    const rawStatus = upper(deepfake.status);
    if (rawStatus === 'NOT_CHECKED' || prediction === 'NOT CHECKED') {
      return { status: 'INCONCLUSIVE', label: 'Not checked' };
    }
    if (rawStatus === 'NO_FACE_DETECTED' || prediction === 'NO FACE DETECTED') {
      return { status: 'INCONCLUSIVE', label: 'No face to analyze' };
    }
    if (
      rawStatus === 'MODEL_UNAVAILABLE' ||
      rawStatus === 'FACE_DETECTOR_ERROR' ||
      rawStatus === 'INVALID_IMAGE' ||
      prediction === 'MODEL UNAVAILABLE' ||
      prediction === 'INVALID IMAGE' ||
      prediction === 'FACE DETECTOR UNAVAILABLE'
    ) {
      return { status: 'UNAVAILABLE', label: prediction || rawStatus.replace(/_/g, ' ') };
    }
    if (prediction === 'CLEAR' || prediction === 'REAL' || prediction === 'REAL-LIKE' || prediction === 'REAL LIKE') {
      return { status: 'PASS', label: prediction };
    }
    if (prediction === 'SUSPICIOUS' || prediction.includes('MANIPULATED') || prediction.includes('SYNTHETIC') || prediction.includes('DEEPFAKE') || prediction.includes('FAKE')) {
      return { status: 'WARNING', label: prediction };
    }
    return { status: 'UNKNOWN', label: prediction || rawStatus || 'Unknown' };
  };

  const barcodeStatus = (barcode) => {
    if (!barcode || typeof barcode !== 'object' || Object.keys(barcode).length === 0) {
      return { status: 'UNAVAILABLE', label: 'Not available' };
    }
    const raw = upper(barcode.status);
    if (raw === 'SKIPPED') return { status: 'UNAVAILABLE', label: 'Not requested' };
    if (raw === 'MATCH') return { status: 'PASS', label: 'Matches OCR identifier' };
    if (raw === 'MISMATCH') return { status: 'WARNING', label: 'Differs from OCR identifier' };
    if (raw === 'NOT_COMPARABLE') return { status: 'INCONCLUSIVE', label: 'Decoded, not comparable' };
    if (raw === 'UNREADABLE') return { status: 'WARNING', label: 'Pattern found, not decoded' };
    if (raw === 'UNAVAILABLE') return { status: 'UNAVAILABLE', label: 'Unavailable' };
    if (raw === 'NOT_DETECTED') return { status: 'INCONCLUSIVE', label: 'No barcode detected' };
    return { status: 'UNKNOWN', label: raw || 'Unknown' };
  };

  const tamperingStatus = (tampering) => {
    if (!tampering || typeof tampering !== 'object' || Object.keys(tampering).length === 0) {
      return { status: 'UNAVAILABLE', label: 'Not available' };
    }
    const prediction = upper(tampering.prediction);
    if (prediction === 'REAL') return { status: 'PASS', label: 'No strong compression cue' };
    if (prediction === 'TAMPERED') return { status: 'WARNING', label: 'Compression inconsistencies flagged' };
    if (prediction === 'MODEL UNAVAILABLE' || prediction === 'UNAVAILABLE' || upper(tampering.status) === 'MODEL_UNAVAILABLE') {
      return { status: 'UNAVAILABLE', label: 'Unavailable' };
    }
    return { status: 'UNKNOWN', label: prediction || 'Unknown' };
  };

  const validationStatus = (validation) => {
    const raw = upper(validation && validation.status);
    if (raw === 'FAIL') return 'FAILED';
    if (raw === 'WARNING') return 'WARNING';
    if (raw === 'PASS') return 'PASS';
    if (!validation || Object.keys(validation).length === 0) return 'UNAVAILABLE';
    return 'UNKNOWN';
  };

  const statusRank = { UNKNOWN: 0, PASS: 1, WARNING: 2, INCONCLUSIVE: 3, UNAVAILABLE: 4, FAILED: 5 };

  const combineEvidenceStatuses = (statuses) => {
    const cleaned = (statuses || []).filter((status) => status && status !== 'INFO');
    if (cleaned.length === 0) return 'UNKNOWN';
    return cleaned.reduce((worst, current) => (
      (statusRank[current] ?? 0) > (statusRank[worst] ?? 0) ? current : worst
    ));
  };

  const deriveEvidence = (data) => {
    const input = (data && typeof data === 'object') ? data : {};
    const ocr = input.ocr || {};
    const validation = input.validation || {};
    const tampering = input.tampering || {};
    const barcode = input.barcode || {};
    const deepfake = input.deepfake || {};
    const faceMatch = input.face_match;
    const breakdown = input.evidence_breakdown || {};
    const mrz = ocr.mrz || {};
    const sections = [];

    // 1. OCR and extracted fields
    {
      const fields = ocr.fields && typeof ocr.fields === 'object' ? ocr.fields : {};
      const fieldEntries = Object.entries(fields);
      const ocrRawStatus = upper(ocr.status);
      let status = 'PASS';
      let result = `${fieldEntries.length} structured field(s) extracted`;
      let explanation = 'OCR read the enhanced document image and extracted the structured fields below.';
      if (!Object.keys(ocr).length || ocrRawStatus === 'UNAVAILABLE') {
        status = 'UNAVAILABLE';
        result = 'OCR engine unavailable';
        explanation = ocr.warning || 'The OCR engine did not run. No text fields were extracted.';
      } else if (ocrRawStatus === 'NO_TEXT_DETECTED') {
        status = 'INCONCLUSIVE';
        result = 'No readable text detected';
        explanation = ocr.warning || 'OCR ran but found no readable text in the document image.';
      } else if (fieldEntries.length === 0) {
        status = 'INCONCLUSIVE';
        result = 'OCR ran, but no structured fields were matched';
        explanation = 'Text may have been detected, but none of the expected field patterns were extracted.';
      } else {
        const confidences = fieldEntries
          .map(([, field]) => field && field.confidence)
          .filter((value) => value !== null && value !== undefined && value !== '')
          .map((value) => Number(value))
          .filter((value) => Number.isFinite(value));
        const averageConfidence = confidences.length
          ? confidences.reduce((sum, value) => sum + value, 0) / confidences.length
          : null;
        if (averageConfidence !== null && averageConfidence < 0.65) {
          status = 'WARNING';
          explanation = `OCR extracted fields with a low average confidence of ${formatPercent(averageConfidence)}. Verify every value against the document.`;
        } else if (averageConfidence !== null) {
          explanation = `OCR extracted ${fieldEntries.length} field(s) with an average confidence of ${formatPercent(averageConfidence)}. Confidence is an OCR score, not proof the value is correct.`;
        } else {
          explanation = `OCR extracted ${fieldEntries.length} field(s), but per-field OCR confidence scores were unavailable. Verify every value against the document.`;
        }
      }
      const items = fieldEntries.map(([key, field]) => {
        const hasConfidence =
          field &&
          field.confidence !== null &&
          field.confidence !== undefined &&
          field.confidence !== '' &&
          Number.isFinite(Number(field.confidence));
        return {
          label: humanizeKey(key),
          value: defaultText(field && field.value, '—'),
          mono: true,
          detail: hasConfidence
            ? `OCR confidence ${formatPercent(Number(field.confidence))}`
            : 'OCR confidence unavailable',
        };
      });
      if (ocr.raw_text) {
        items.push({
          label: 'OCR text excerpt',
          value: truncateText(ocr.raw_text, 700),
          mono: true,
          detail: 'First 700 characters returned by the backend.',
        });
      }
      sections.push({
        id: 'ocr',
        title: 'OCR and extracted document fields',
        status,
        result,
        explanation,
        items,
        limitations: 'OCR can misread characters, especially 0/O and 1/I. Extracted values are readouts for manual comparison, not verified identity data.',
        action: fieldEntries.length
          ? 'Compare each extracted field with the original document and flag any mismatch.'
          : 'Inspect the document manually or retry with a sharper, well-lit image.',
      });
    }

    // 2. MRZ checks
    {
      const detected = Boolean(mrz.detected);
      const checks = Array.isArray(mrz.checks) ? mrz.checks : [];
      let status = 'UNAVAILABLE';
      let result = 'No MRZ detected';
      let explanation = mrz.note || 'No machine-readable zone was parsed from the OCR text. This is not a check failure.';
      const items = [];
      if (detected) {
        const failed = checks.some((check) => upper(check.status) !== 'PASS');
        status = upper(mrz.status) === 'PASS' && !failed ? 'PASS' : 'WARNING';
        result = `${mrz.format || 'MRZ'} parsed · ${upper(mrz.status) || 'UNKNOWN'}`;
        explanation = status === 'PASS'
          ? `The ${mrz.format || ''} MRZ check digits are internally consistent.`
          : 'At least one MRZ check digit or field consistency check did not pass. This can be caused by OCR misreads and needs manual review.';
        items.push({ label: 'MRZ format', value: mrz.format || '—', mono: true });
        Object.entries(mrz.fields || {}).forEach(([key, value]) => {
          items.push({ label: humanizeKey(key), value: defaultText(value, '—'), mono: true });
        });
        checks.forEach((check) => {
          const checkStatus = upper(check.status);
          items.push({
            label: `Check digit: ${humanizeKey(check.name || 'check')}`,
            value: checkStatus === 'PASS' ? 'PASS' : 'WARNING',
            status: checkStatus === 'PASS' ? 'PASS' : 'WARNING',
            detail: check.note || (check.expected !== undefined ? `Expected ${check.expected}, computed ${check.actual}` : null),
          });
        });
      } else if (!Object.keys(ocr).length || upper(ocr.status) === 'UNAVAILABLE') {
        explanation = 'MRZ parsing cannot run because OCR was unavailable.';
      }
      sections.push({
        id: 'mrz',
        title: 'MRZ checks and validation',
        status,
        result,
        explanation,
        items,
        limitations: 'MRZ check digits test internal consistency of OCR text only. They do not prove the document is genuine.',
        action: detected
          ? 'Compare the MRZ lines against the visual fields and review any warning checks.'
          : 'If the document should contain an MRZ, review the image clarity and OCR text manually.',
      });
    }

    // 3. Barcode and OCR consistency
    {
      const badge = barcodeStatus(barcode);
      const items = [
        { label: 'Barcode status', value: defaultText(barcode.status, 'not returned'), mono: true },
        { label: 'Symbology', value: defaultText(barcode.symbology, 'None decoded') },
        { label: 'Matches OCR identifier', value: barcode.matches_ocr_id === true ? 'Yes' : (barcode.matches_ocr_id === false ? 'No' : 'Not comparable') },
      ];
      if (barcode.optional_decoder_available === false) {
        items.push({ label: 'Optional PDF417/Code 128 decoder', value: 'Unavailable', status: 'UNAVAILABLE' });
      }
      let explanation = 'Barcode screening checks whether a decoded payload is consistent with the extracted OCR document identifier.';
      if (upper(barcode.status) === 'SKIPPED') {
        explanation = barcode.note || 'Barcode screening was not requested for this scan mode.';
      } else if (upper(barcode.status) === 'NOT_DETECTED') {
        explanation = barcode.optional_decoder_available === false
          ? 'No QR barcode was decoded. The optional decoder for PDF417 and Code 128 was unavailable, so other barcode formats were not covered.'
          : 'No supported barcode was decoded. Absence of a barcode is not proof of authenticity.';
      } else if (upper(barcode.status) === 'MISMATCH') {
        explanation = 'The decoded barcode payload differs from the OCR identifier. Treat this as a manual-review warning.';
      } else if (upper(barcode.status) === 'NOT_COMPARABLE') {
        explanation = 'A barcode was decoded, but no OCR document identifier was available for comparison.';
      } else if (upper(barcode.status) === 'UNAVAILABLE') {
        explanation = barcode.note || 'Barcode screening could not complete.';
      } else if (upper(barcode.status) === 'MATCH') {
        explanation = 'The decoded barcode payload matches the OCR document identifier after normalisation. This is consistency evidence only.';
      }
      sections.push({
        id: 'barcode',
        title: 'Barcode detection and OCR consistency',
        status: badge.status,
        result: badge.label,
        explanation,
        items,
        limitations: 'Comparison only supports standalone identifier payloads. A missing barcode or a matching barcode does not establish authenticity.',
        action: badge.status === 'WARNING' || badge.status === 'INCONCLUSIVE'
          ? 'Inspect the barcode and printed identifier manually. Confirm any mismatch with the document issuer.'
          : 'Include the barcode result with other document checks; do not treat it as a standalone verdict.',
      });
    }

    // 4. Tampering and localized evidence
    {
      const badge = tamperingStatus(tampering);
      const regions = Array.isArray(tampering.suspicious_regions) ? tampering.suspicious_regions : [];
      const estimate = tampering.tamper_probability_estimate ?? tampering.tamper_probability;
      const explanation = breakdown.tampering?.explanation || tampering.note || 'No tampering explanation was returned.';
      const items = [
        { label: 'Prediction', value: defaultText(tampering.prediction, 'Not returned'), status: tamperingStatus(tampering).status },
        { label: 'Signal mode', value: defaultText(tampering.mode, 'Not reported') },
        { label: 'Compression signal estimate', value: estimate !== null && estimate !== undefined ? formatPercent(estimate) : 'N/A' },
        { label: 'Localized regions', value: `${regions.length} highlighted region(s)` },
      ];
      regions.forEach((region) => {
        items.push({
          label: `Region #${region.rank || '?'}`,
          value: `x ${region.x}, y ${region.y}, ${region.width} × ${region.height} px`,
          detail: `Heuristic strength ${formatPercent(region.strength)}`,
          mono: true,
        });
      });
      if (regions.length) {
        items.push({
          label: 'Evidence integrity note',
          value: `Coordinates are zero-based pixels in the enhanced image (${input.images?.processed ? 'processed preview' : 'no processed image returned'}). The viewer maps them onto each displayed image.`,
        });
      }
      sections.push({
        id: 'tampering',
        title: 'Tampering and localized forensic evidence',
        status: badge.status,
        result: badge.label,
        explanation,
        items,
        limitations: `${defaultText(tampering.note, 'Compression differences are a screening cue.')} ${tampering.mode ? `Signal mode: ${tampering.mode}.` : ''}`.trim(),
        action: regions.length
          ? 'Open the forensic viewer, inspect each numbered region, and compare it with the original document and issuance records.'
          : 'Review the original image manually for edits, font anomalies, or photo replacement.',
      });
    }

    // 5. Face detection, identity comparison, and face authenticity
    {
      const identity = identityStatus(faceMatch);
      const deepfake = deepfakeStatus(data.deepfake);
      const face = faceMatch && typeof faceMatch === 'object' ? faceMatch : {};
      const df = deepfake || {};
      const dfData = data.deepfake && typeof data.deepfake === 'object' ? data.deepfake : {};
      const items = [];
      if (faceMatch && Object.keys(face).length) {
        items.push({ label: 'Identity comparison', value: identity.label, status: identity.status });
        items.push({ label: 'Identity status', value: defaultText(face.status, '—'), mono: true });
        items.push({ label: 'Cosine similarity', value: formatPercent(face.cosine_similarity) });
        items.push({ label: 'Impersonation probability', value: formatPercent(face.impersonation_probability) });
        items.push({ label: 'Match probability', value: formatPercent(face.match_probability) });
        items.push({ label: 'Decision threshold', value: formatPercent(face.classification_threshold) });
        items.push({ label: 'Document faces', value: String(face.document_face_count ?? face.reference_face_count ?? '—') });
        items.push({ label: 'Selfie faces', value: String(face.selfie_face_count ?? face.presented_face_count ?? '—') });
        if (face.quality && face.quality.passed === false) {
          items.push({
            label: 'Face quality gate',
            value: 'Below configured threshold',
            status: 'INCONCLUSIVE',
            detail: (face.quality.document?.failures || []).concat(face.quality.selfie?.failures || []).join(', ') || face.note || null,
          });
        }
      } else {
        items.push({
          label: 'Identity comparison',
          value: 'Not requested or not completed',
          status: 'UNAVAILABLE',
          detail: 'No reference selfie was supplied, or this scan mode skips identity matching.',
        });
      }
      items.push({ label: 'Face authenticity status', value: df.label || deepfake.label, status: deepfake.status });
      items.push({ label: 'Face authenticity prediction', value: defaultText(dfData.prediction, 'Not returned') });
      items.push({ label: 'Manipulation estimate', value: formatPercent(dfData.manipulation_probability_estimate) });
      items.push({ label: 'Face count for authenticity check', value: String(dfData.face_count ?? '—') });
      if (dfData.note) items.push({ label: 'Authenticity note', value: dfData.note });
      if (face.explanation || face.note) items.push({ label: 'Identity explanation', value: face.explanation || face.note });
      if (dfData.model) items.push({ label: 'Deepfake model identifier', value: dfData.model });
      const sectionStatus = combineEvidenceStatuses([identity.status, deepfake.status]);
      const resultText = `Identity: ${identity.label} · Face authenticity: ${deepfake.label}`;
      let explanation = breakdown.identity?.explanation || face.explanation || face.note || 'No identity comparison signal was returned.';
      if (dfData.note || breakdown.deepfake?.explanation) {
        explanation += ` Face authenticity: ${dfData.note || breakdown.deepfake?.explanation}`;
      }
      sections.push({
        id: 'face',
        title: 'Face detection and identity comparison',
        status: sectionStatus,
        result: resultText,
        explanation,
        items,
        limitations: 'Face matching is available only when the optional model and reference face are present. A missing model, low-quality face, or multiple faces is not a match. A similar face is not proof of identity, and a low similarity score is not legal proof of impersonation.',
        action: identity.status === 'FAILED'
          ? 'Escalate for trained human biometric comparison and identity review.'
          : (identity.status === 'PASS'
            ? 'Confirm the reference face meets your verification policy and combine with document findings.'
            : 'Review the portrait and reference image manually, or request a clearer reference face and rerun.'),
      });
    }

    // 6. Overall validation and risk explanation
    {
      const riskLevel = upper(input.screening_risk, 'UNKNOWN');
      const riskScore = input.risk_score ?? 0;
      const validationBadge = validationStatus(validation);
      const riskBadge = riskLevel === 'HIGH'
        ? 'FAILED'
        : riskLevel === 'MEDIUM'
          ? 'WARNING'
          : riskLevel === 'LOW'
            ? 'PASS'
            : 'UNKNOWN';
      const checks = Array.isArray(validation.checks) ? validation.checks : [];
      const items = [
        { label: 'Overall risk level', value: `${riskLevel} (${riskScore}/100)`, status: riskBadge },
        { label: 'Manual review required', value: input.requires_manual_review === true ? 'Yes' : (input.requires_manual_review === false ? 'No' : 'Not reported') },
        { label: 'Recommendation', value: defaultText(input.recommended_action || breakdown.recommended_action, 'Manual investigator review is recommended.') },
        { label: 'Risk score meaning', value: 'Engineering screening total for prioritising human review. It is not a probability of fraud.' },
        { label: 'Runtime mode', value: defaultText(input.mode, 'Unknown') },
        { label: 'Scan mode', value: SCAN_MODES[input.scan_mode]?.label || defaultText(input.scan_mode, 'Full Forensic Scan') },
      ];
      ['identity', 'tampering', 'deepfake', 'validation'].forEach((key) => {
        if (breakdown[key] && typeof breakdown[key] === 'object') {
          const contribution = breakdown[key].contribution_points;
          const maxPoints = breakdown[key].max_points;
          if (contribution !== undefined && contribution !== null) {
            items.push({
              label: `Risk contribution: ${humanizeKey(key)}`,
              value: `${contribution}${maxPoints !== undefined && maxPoints !== null ? ` / ${maxPoints}` : ''} pts`,
              detail: breakdown[key].explanation || null,
            });
          }
        }
      });
      checks.forEach((check) => {
        const cs = upper(check.status);
        items.push({
          label: `Validation: ${humanizeKey(check.rule || 'rule')}`,
          value: cs || 'UNKNOWN',
          status: cs === 'FAIL' ? 'FAILED' : (cs === 'WARNING' ? 'WARNING' : (cs === 'PASS' ? 'PASS' : 'UNKNOWN')),
          detail: check.note || null,
        });
      });
      (Array.isArray(input.reasons) ? input.reasons : []).forEach((reason, index) => {
        items.push({ label: `Reason ${index + 1}`, value: reason });
      });
      sections.push({
        id: 'overall',
        title: 'Overall validation and risk explanation',
        status: riskBadge,
        result: `${riskLevel} risk · score ${riskScore}/100`,
        explanation: input.summary_explanation || breakdown.summary_explanation || 'No summary explanation was returned by the backend.',
        items,
        limitations: `${defaultText(input.disclaimer, 'Research prototype. Not government verification or proof of fraud.')} Validation rules only test extracted fields and MRZ consistency.`,
        action: defaultText(input.recommended_action || breakdown.recommended_action, 'Manual investigator review is recommended.'),
      });
    }

    return sections;
  };

  // ---------------------------------------------------------------------
  // Forensic viewer geometry and history helpers
  // ---------------------------------------------------------------------

  const isValidRegion = (region) => Boolean(
    region &&
    Number.isFinite(Number(region.x)) &&
    Number.isFinite(Number(region.y)) &&
    Number.isFinite(Number(region.width)) &&
    Number.isFinite(Number(region.height)) &&
    Number(region.width) > 0 &&
    Number(region.height) > 0
  );

  const mapRegionToImage = (region, refWidth, refHeight, targetWidth, targetHeight) => {
    const rw = Number(refWidth);
    const rh = Number(refHeight);
    const tw = Number(targetWidth);
    const th = Number(targetHeight);
    if (!isValidRegion(region) || !(rw > 0) || !(rh > 0) || !(tw > 0) || !(th > 0)) return null;
    const scaleX = tw / rw;
    const scaleY = th / rh;
    const x = clamp(Number(region.x) * scaleX, 0, tw);
    const y = clamp(Number(region.y) * scaleY, 0, th);
    const width = clamp(Number(region.width) * scaleX, 0, tw - x);
    const height = clamp(Number(region.height) * scaleY, 0, th - y);
    if (width <= 0 || height <= 0) return null;
    return {
      leftPct: (x / tw) * 100,
      topPct: (y / th) * 100,
      widthPct: (width / tw) * 100,
      heightPct: (height / th) * 100,
      rank: region.rank ?? null,
      strength: region.strength ?? null,
    };
  };

  const historySignalStatus = (value) => {
    const raw = upper(value);
    if (!raw) return 'UNKNOWN';
    if (raw === 'PASS' || raw === 'MATCH' || raw === 'REAL' || raw === 'CLEAR') return 'PASS';
    if (raw === 'TAMPERED' || raw === 'MISMATCH' || raw === 'IMPERSONATION' || raw === 'SUSPICIOUS') return 'FAILED';
    if (raw === 'WARNING' || raw === 'FAIL') return raw === 'FAIL' ? 'FAILED' : 'WARNING';
    if (raw === 'NOT_CHECKED' || raw === 'NO_FACE_DETECTED' || raw === 'LOW_QUALITY_FACE' || raw === 'INCONCLUSIVE') return 'INCONCLUSIVE';
    if (raw.includes('UNAVAILABLE') || raw.includes('ERROR')) return 'UNAVAILABLE';
    return 'UNKNOWN';
  };

  const historyQuery = (filters, limit = 20, offset = 0) => {
    const f = filters || {};
    return buildQuery({
      q: f.q || '',
      risk_level: f.risk_level || '',
      manual_review: f.manual_review === '' || f.manual_review === undefined ? '' : f.manual_review,
      date_from: f.date_from || '',
      date_to: f.date_to || '',
      limit,
      offset,
    });
  };

  const statusClass = (status) => {
    const clean = upper(status);
    if (EVIDENCE_STATUSES.includes(clean) || clean === 'INFO') return clean.toLowerCase();
    return 'unknown';
  };

  const deriveHealthStatus = (payload) => {
    if (!payload || payload.status !== 'ok') {
      return {
        state: 'offline',
        modeLabel: 'Mode unavailable',
        engineLabel: 'Engines unavailable',
        modeNote: 'Backend unavailable: health and optional engine status could not be confirmed.',
      };
    }

    const mode = payload.mode === 'DEMO' || payload.mode === 'AI MODEL'
      ? payload.mode
      : null;
    const engines = payload.engines && typeof payload.engines === 'object'
      ? payload.engines
      : null;
    if (!mode || !engines ||
        typeof engines.ocr !== 'boolean' ||
        typeof engines.face_model !== 'boolean') {
      return {
        state: 'offline',
        modeLabel: 'Mode unavailable',
        engineLabel: 'Engines unavailable',
        modeNote: 'The backend health response was incomplete or invalid.',
      };
    }

    return {
      state: 'online',
      modeLabel: mode,
      engineLabel: `OCR: ${engines.ocr ? 'on' : 'off'} | Face: ${engines.face_model ? 'on' : 'off'}`,
      modeNote: mode === 'DEMO'
        ? 'DEMO mode: heuristic and optional signals are labelled in the evidence explorer.'
        : 'AI MODEL mode: check each signal block for its reported mode and availability.',
    };
  };

  const createIdempotencyKey = () => {
    try {
      if (globalThis.crypto && typeof globalThis.crypto.randomUUID === 'function') {
        return globalThis.crypto.randomUUID();
      }
    } catch (error) {
      // Fall through to the timestamp/random fallback.
    }
    return `screen-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 14)}`;
  };

  const pollDelayMs = (attempt = 0) => {
    const number = Math.max(0, Number(attempt) || 0);
    return Math.min(10000, 1500 * Math.pow(2, Math.min(number, 3)));
  };

  const jobStageStates = (job) => {
    const input = job || {};
    const stages = Array.isArray(input.stages) ? input.stages : [];
    const status = String(input.status || 'queued');
    const completed = status === 'completed';
    let currentIndex = stages.findIndex((stage) => stage && stage.key === input.stage);
    if (!completed && currentIndex < 0 && ['failed', 'cancelled', 'cancelling'].includes(status)) {
      const storedIndex = Number(input.stage_index);
      if (Number.isInteger(storedIndex) && stages.length > 0) {
        currentIndex = Math.min(stages.length - 1, Math.max(0, storedIndex));
      }
    }
    return stages.map((stage, index) => {
      let state = 'pending';
      let statusLabel = 'Pending';
      if (completed || (currentIndex >= 0 && index < currentIndex)) {
        state = 'done';
        statusLabel = 'Done';
      }
      if (!completed && index === currentIndex) {
        if (status === 'failed') {
          state = 'failed';
          statusLabel = 'Failed';
        } else if (status === 'cancelled' || status === 'cancelling') {
          state = 'cancelling';
          statusLabel = status === 'cancelled' ? 'Cancelled' : 'Stopping';
        } else if (status === 'queued') {
          state = 'active';
          statusLabel = 'Queued';
        } else {
          state = 'active';
          statusLabel = 'In progress';
        }
      }
      return {
        ...stage,
        state,
        statusLabel,
      };
    });
  };

  return {
    DEFAULT_MAX_UPLOAD_BYTES,
    setMaxUploadBytes,
    uploadLimitLabel,
    ALLOWED_TYPES,
    SCAN_MODES,
    EVIDENCE_STATUSES,
    validateFile,
    messageForStatus,
    mimeForFile,
    esc,
    formatPercent,
    defaultText,
    normalizeApiBase,
    apiUrl,
    safeImageRoute,
    imageUrl,
    buildQuery,
    normalizeScanMode,
    humanizeKey,
    truncateText,
    formatTimestamp,
    formatBytes,
    clamp,
    analyzePixels,
    assessQualityMetrics,
    evaluateQualityPixels,
    identityStatus,
    deepfakeStatus,
    barcodeStatus,
    tamperingStatus,
    validationStatus,
    combineEvidenceStatuses,
    deriveEvidence,
    isValidRegion,
    mapRegionToImage,
    historySignalStatus,
    historyQuery,
    statusClass,
    deriveHealthStatus,
    createIdempotencyKey,
    pollDelayMs,
    jobStageStates,
  };
});
