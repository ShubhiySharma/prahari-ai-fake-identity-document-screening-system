(function (root, factory) {
  const helpers = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = helpers;
  }
  if (root) {
    root.PrahariHelpers = helpers;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, () => {
  // Mirrors MAX_UPLOAD_BYTES in backend/core/config.py (10 MB default);
  // the server still enforces it, this just fails fast before upload.
  const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
  const ALLOWED_TYPES = ['image/png', 'image/jpeg', 'image/webp'];

  const validateFile = (file, label) => {
    if (!file) return null;
    const type = file.type || '';
    if (type && !ALLOWED_TYPES.includes(type)) {
      return `${label} must be a PNG, JPEG, or WebP image.`;
    }
    if (file.size === 0) return `${label} is empty. Choose a readable image.`;
    if (file.size > MAX_UPLOAD_BYTES) {
      const mb = (file.size / 1024 / 1024).toFixed(1);
      return `${label} is ${mb} MB — the limit is 10 MB. Choose a smaller image.`;
    }
    return null;
  };

  const messageForStatus = (status, detail) => {
    const known = {
      401: 'Authentication is required for this request. Provide a valid API key and try again.',
      413: 'That image is too large for the server (10 MB limit). Choose a smaller image and try again.',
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
      webp: 'image/webp'
    };
    return map[ext] || file.type || 'application/octet-stream';
  };

  const esc = (value) => String(value ?? '—').replace(/[&<>"']/g, (char) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;'
  }[char]));

  const formatPercent = (value, digits = 1) => {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return 'N/A';
    return `${(Number(value) * 100).toFixed(digits)}%`;
  };

  const defaultText = (value, fallback = 'Not available') => {
    if (value === null || value === undefined || value === '') return fallback;
    return value;
  };

  return {
    MAX_UPLOAD_BYTES,
    ALLOWED_TYPES,
    validateFile,
    messageForStatus,
    mimeForFile,
    esc,
    formatPercent,
    defaultText
  };
});
