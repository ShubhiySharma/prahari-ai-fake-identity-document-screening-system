document.addEventListener('DOMContentLoaded', () => {
  const H = window.PrahariHelpers;
  const {
    setMaxUploadBytes,
    uploadLimitLabel,
    validateFile,
    messageForStatus,
    mimeForFile,
    esc,
    formatPercent,
    defaultText,
    formatTimestamp,
    formatBytes,
    humanizeKey,
    truncateText,
    SCAN_MODES,
    apiUrl,
    imageUrl,
    normalizeApiBase,
    normalizeScanMode,
    analyzePixels,
    assessQualityMetrics,
    deriveEvidence,
    isValidRegion,
    mapRegionToImage,
    historyQuery,
    historySignalStatus,
    statusClass,
    combineEvidenceStatuses,
    deriveHealthStatus,
    createIdempotencyKey,
    pollDelayMs,
    jobStageStates,
  } = H;

  // This bounds each short HTTP request (job submission or one status poll),
  // not the whole screening job. Full screening runs in a background job.
  // Override per deployment with window.PRAHARI_REQUEST_TIMEOUT_MS.
  const REQUEST_TIMEOUT_MS = Number(window.PRAHARI_REQUEST_TIMEOUT_MS) > 0
    ? Number(window.PRAHARI_REQUEST_TIMEOUT_MS)
    : 120000;
  const HEALTH_REQUEST_TIMEOUT_MS = Number(window.PRAHARI_HEALTH_REQUEST_TIMEOUT_MS) > 0
    ? Number(window.PRAHARI_HEALTH_REQUEST_TIMEOUT_MS)
    : 5000;
  // Optional backend origin for a static frontend deployment. Set before
  // app.js loads: window.PRAHARI_API_BASE = 'https://backend.example.org'.
  // Cloudflare Pages serves only the frontend and cannot run the Python API.
  const API_BASE = normalizeApiBase(window.PRAHARI_API_BASE || '');
  // Optional deployment gate, set before app.js loads with
  // window.PRAHARI_API_KEY = '...'. This is not real user authentication:
  // anyone who can load the page can see this value.
  const API_KEY = typeof window.PRAHARI_API_KEY === 'string' && window.PRAHARI_API_KEY.trim() !== ''
    ? window.PRAHARI_API_KEY.trim()
    : '';
  const authHeaders = () => (API_KEY ? { 'X-API-Key': API_KEY } : {});

  // -----------------------------------------------------------------------
  // DOM references
  // -----------------------------------------------------------------------

  const form = document.querySelector('#form');
  const setupFlow = document.querySelector('#setup-flow');
  const uploadPanel = document.querySelector('#upload-panel');
  const loading = document.querySelector('#loading');
  const results = document.querySelector('#results');
  const scenarioGrid = document.querySelector('#scenario-grid');

  const analyzeBtn = document.querySelector('#analyze-btn');
  const cancelBtn = document.querySelector('#cancel-btn');
  const formMessage = document.querySelector('#form-message');
  const srStatus = document.querySelector('#sr-status');
  const qualityMessage = document.querySelector('#quality-message');
  const qualityResults = document.querySelector('#quality-results');
  const modeGrid = document.querySelector('#mode-grid');
  const modeSummary = document.querySelector('#mode-summary');
  const selectedModeTag = document.querySelector('#selected-mode-tag');
  const loadingModeText = document.querySelector('#loading-mode-text');
  const loadingChecks = document.querySelector('#loading-checks');
  const loadingTimer = document.querySelector('#loading-timer');
  const loadingJobId = document.querySelector('#loading-job-id');
  const loadingNote = document.querySelector('#loading-note');
  const retryPollBtn = document.querySelector('#retry-poll-btn');
  const docInput = document.querySelector('#document');
  const selfieInput = document.querySelector('#selfie');
  const docChosen = document.querySelector('#doc-chosen');
  const selfieChosen = document.querySelector('#selfie-chosen');
  const docPreviewWrap = document.querySelector('#doc-preview-wrap');
  const docPreview = document.querySelector('#doc-preview');
  const selfiePreviewWrap = document.querySelector('#selfie-preview-wrap');
  const selfiePreview = document.querySelector('#selfie-preview');
  const uploadHint = document.querySelector('#upload-hint');
  const uploadContinueBtn = document.querySelector('#upload-continue-btn');
  const qualityBackBtn = document.querySelector('#quality-back-btn');
  const qualityContinueBtn = document.querySelector('#quality-continue-btn');
  const rerunQualityBtn = document.querySelector('#rerun-quality-btn');
  const configBackBtn = document.querySelector('#config-back-btn');
  const modePill = document.querySelector('#mode-pill');
  const modeText = document.querySelector('#mode-text');
  const modeDot = document.querySelector('#mode-dot');
  const enginePill = document.querySelector('#engine-pill');
  const engineText = document.querySelector('#engine-text');
  const engineDot = document.querySelector('#engine-dot');
  const navScreening = document.querySelector('#nav-screening');
  const navHistory = document.querySelector('#nav-history');
  const screeningView = document.querySelector('#screening-view');
  const historyView = document.querySelector('#history-view');
  const stepper = document.querySelector('#stepper');
  const stepPanels = {
    1: document.querySelector('#step-upload'),
    2: document.querySelector('#step-quality'),
    3: document.querySelector('#step-configure'),
  };
  const coverageLabels = {
    ocr: 'OCR text and structured fields',
    validation: 'Field and MRZ validation rules',
    barcode: 'Barcode and OCR identifier consistency',
    tampering: 'ELA compression and localized regions',
    deepfake: 'Face authenticity / deepfake signal',
    identity: 'Face detection and 1:1 identity comparison',
  };

  const scenarioDefinitions = [
    { id: 'genuine', label: 'Realistic ID specimen', description: 'FantasyID synthetic identity card with fictional fields and a realistic portrait. Use Quick or Full scan.', path: '/demo/fantasyid_genuine_01.jpg' },
    { id: 'alternate', label: 'Second realistic ID specimen', description: 'Different FantasyID synthetic card with fictional data and a realistic portrait.', path: '/demo/fantasyid_genuine_02.jpg' },
    { id: 'portrait-match', label: 'Face match (realistic ID)', description: 'FantasyID card plus a reference portrait of the same synthetic card holder. Use Identity Verification mode.', path: '/demo/fantasyid_genuine_01.jpg', selfiePath: '/demo/fantasyid_reference_match_01.jpg' },
    { id: 'portrait-mismatch', label: 'Different person (realistic ID)', description: 'FantasyID card plus a reference portrait of a different synthetic person. Use Identity Verification mode.', path: '/demo/fantasyid_genuine_01.jpg', selfiePath: '/demo/fantasyid_reference_other_01.jpg' },
    { id: 'photo-tampered', label: 'Face-swapped specimen', description: 'FantasyID manipulated card with a swapped portrait. Use Full scan and compare with a reference face.', path: '/demo/fantasyid_face_swapped_01.jpg' },
    { id: 'text-tampered', label: 'Text-altered specimen', description: 'FantasyID manipulated card with changed text fields and inconsistent dates. Use Integrity or Full scan.', path: '/demo/fantasyid_text_altered_01.jpg' },
  ];

  const state = {
    view: 'screening',
    step: 1,
    docFile: null,
    selfieFile: null,
    quality: null,
    selfieQuality: null,
    mode: 'full',
    requestInFlight: false,
    activeController: null,
    result: null,
    resultMeta: null,
    history: {
      filters: { q: '', risk_level: '', manual_review: '', date_from: '', date_to: '' },
      limit: 20,
      offset: 0,
      total: 0,
      items: [],
      loading: false,
    },
    viewer: null,
  };

  let activeDemoDocument = null;
  let activeDemoSelfie = null;
  let userCancelled = false;
  let requestTimedOut = false;
  let requestInFlight = false;
  let activeController = null;
  let loadingTimerId = null;
  let requestStartedAt = 0;
  let activeJob = null;
  let lastSubmission = null;
  let pollTimerId = null;
  let pollTimerResolve = null;
  let pollRetryRequested = false;

  // -----------------------------------------------------------------------
  // Small UI helpers
  // -----------------------------------------------------------------------

  const showMessage = (element, message, tone = 'error') => {
    if (!element) return;
    element.textContent = message;
    element.dataset.tone = tone;
    element.hidden = false;
  };

  const clearMessage = (element) => {
    if (!element) return;
    element.textContent = '';
    element.hidden = true;
    delete element.dataset.tone;
  };

  const badgeHtml = (status) => {
    const clean = String(status || 'UNKNOWN').toUpperCase();
    return `<span class="status-badge ${esc(statusClass(clean))}">${esc(clean)}</span>`;
  };

  const riskBadgeHtml = (level) => {
    const clean = String(level || 'UNKNOWN').toUpperCase();
    return `<span class="risk-pill ${esc(clean)}">${esc(clean)}</span>`;
  };

  const clearChildren = (element) => {
    if (!element) return;
    while (element.firstChild) element.removeChild(element.firstChild);
  };

  const fileFromInput = (input) => (
    input && input.files && input.files.length > 0 ? input.files[0] : null
  );

  const currentDocFile = () => state.docFile || activeDemoDocument || fileFromInput(docInput);
  const currentSelfieFile = () => state.selfieFile || activeDemoSelfie || fileFromInput(selfieInput);

  const setChosenLabelFromFile = (file, element) => {
    if (!element) return;
    if (!file) {
      element.hidden = true;
      element.textContent = '';
      return;
    }
    element.textContent = `${file.name} · ${formatBytes(file.size)}`;
    element.hidden = false;
  };

  const previewUrls = { doc: null, selfie: null };
  const setFilePreview = (kind, file, imageEl, wrapEl) => {
    if (!imageEl || !wrapEl) return;
    if (previewUrls[kind]) {
      URL.revokeObjectURL(previewUrls[kind]);
      previewUrls[kind] = null;
    }
    if (!file) {
      imageEl.removeAttribute('src');
      wrapEl.hidden = true;
      return;
    }
    try {
      const url = URL.createObjectURL(file);
      previewUrls[kind] = url;
      imageEl.src = url;
      wrapEl.hidden = false;
    } catch (error) {
      wrapEl.hidden = true;
    }
  };

  const updateSelectedFileLabels = () => {
    const docFile = currentDocFile();
    const selfieFile = currentSelfieFile();
    setChosenLabelFromFile(docFile, docChosen);
    setChosenLabelFromFile(selfieFile, selfieChosen);
    setFilePreview('doc', docFile, docPreview, docPreviewWrap);
    setFilePreview('selfie', selfieFile, selfiePreview, selfiePreviewWrap);
    if (uploadHint && docFile) {
      uploadHint.textContent = 'Image selected. Continue to run the browser-side quality check.';
    }
  };

  const resetQuality = () => {
    state.quality = null;
    state.selfieQuality = null;
    if (qualityResults) qualityResults.innerHTML = '';
    clearMessage(qualityMessage);
  };

  const resetResultState = () => {
    state.result = null;
    state.resultMeta = null;
    state.viewer = null;
    if (results) {
      results.innerHTML = '';
      results.hidden = true;
    }
  };

  const resetAll = () => {
    resetQuality();
    resetResultState();
    state.docFile = null;
    state.selfieFile = null;
    activeDemoDocument = null;
    activeDemoSelfie = null;
    state.mode = 'full';
    if (form) form.reset();
    if (docChosen) { docChosen.hidden = true; docChosen.textContent = ''; }
    if (selfieChosen) { selfieChosen.hidden = true; selfieChosen.textContent = ''; }
    if (uploadHint) uploadHint.textContent = 'No image processed yet. Continue to run a local image quality check in your browser.';
    clearMessage(formMessage);
    scenarioGrid?.querySelectorAll('.scenario-card').forEach((card) => {
      card.classList.remove('active');
      card.setAttribute('aria-pressed', 'false');
    });
    updateSelectedFileLabels();
    renderModeGrid();
    setStepPanel(1);
    if (setupFlow) setupFlow.hidden = false;
    if (uploadPanel) uploadPanel.hidden = false;
    if (loading) loading.hidden = true;
    setStepper(1, []);
    docInput?.focus();
  };

  // -----------------------------------------------------------------------
  // Navigation and workflow steps
  // -----------------------------------------------------------------------

  const setStepPanel = (step) => {
    Object.entries(stepPanels).forEach(([key, panel]) => {
      if (panel) panel.hidden = Number(key) !== step;
    });
  };

  const setStepper = (activeStep, completed = []) => {
    if (!stepper) return;
    stepper.querySelectorAll('.stepper-item').forEach((button) => {
      const step = Number(button.dataset.step);
      const isActive = step === activeStep;
      button.classList.toggle('is-active', isActive);
      button.classList.toggle('is-done', completed.includes(step));
      if (isActive) button.setAttribute('aria-current', 'step');
      else button.removeAttribute('aria-current');
      button.disabled = !isActive && !completed.includes(step) && step !== 1;
    });
  };

  const reachableSteps = () => {
    const completed = [];
    if (state.step > 1) completed.push(1);
    if (state.step > 2) completed.push(2);
    if (state.step > 3) completed.push(3);
    if (state.result) completed.push(4);
    return completed;
  };

  const goToStep = (step) => {
    if (state.requestInFlight) return;
    if (step > 1 && !currentDocFile()) {
      showMessage(formMessage, 'Select an identity document before continuing.');
      return;
    }
    if (step === 2) {
      setStepPanel(2);
      if (setupFlow) setupFlow.hidden = false;
      if (uploadPanel) uploadPanel.hidden = false;
      if (loading) loading.hidden = true;
      state.step = 2;
      setStepper(2, [1]);
    } else if (step === 3) {
      setStepPanel(3);
      if (setupFlow) setupFlow.hidden = false;
      if (uploadPanel) uploadPanel.hidden = false;
      if (loading) loading.hidden = true;
      state.step = 3;
      setStepper(3, [1, 2]);
      updateConfigureState();
    } else if (step === 5) {
      if (!state.result) return;
      if (setupFlow) setupFlow.hidden = true;
      if (uploadPanel) uploadPanel.hidden = true;
      if (loading) loading.hidden = true;
      results.hidden = false;
      state.step = 5;
      setStepper(5, state.resultMeta?.fromHistory ? [] : [1, 2, 3, 4]);
      results.scrollIntoView({ behavior: 'smooth', block: 'start' });
    } else if (step === 6) {
      if (!state.result) return;
      if (setupFlow) setupFlow.hidden = true;
      if (uploadPanel) uploadPanel.hidden = true;
      if (loading) loading.hidden = true;
      results.hidden = false;
      state.step = 6;
      setStepper(6, state.resultMeta?.fromHistory ? [] : [1, 2, 3, 4, 5]);
      const reportPanel = document.querySelector('#report-panel');
      if (reportPanel) {
        reportPanel.scrollIntoView({ behavior: 'smooth', block: 'start' });
        reportPanel.focus({ preventScroll: true });
      }
    } else {
      setStepPanel(1);
      if (setupFlow) setupFlow.hidden = false;
      if (uploadPanel) uploadPanel.hidden = false;
      if (loading) loading.hidden = true;
      state.step = 1;
      setStepper(1, []);
    }
  };

  const showView = (view) => {
    state.view = view;
    const showHistory = view === 'history';
    screeningView.hidden = showHistory;
    historyView.hidden = !showHistory;
    navScreening.classList.toggle('active', !showHistory);
    navHistory.classList.toggle('active', showHistory);
    if (showHistory) {
      navHistory.setAttribute('aria-current', 'page');
      navScreening.removeAttribute('aria-current');
      loadHistory();
    } else {
      navScreening.setAttribute('aria-current', 'page');
      navHistory.removeAttribute('aria-current');
    }
  };

  const wireStepper = () => {
    if (!stepper) return;
    stepper.addEventListener('click', (event) => {
      const button = event.target.closest('.stepper-item');
      if (!button || button.disabled || state.requestInFlight) return;
      const step = Number(button.dataset.step);
      if (step === 1) goToStep(1);
      else if (step === 2) goToStep(2);
      else if (step === 3) goToStep(3);
      else if (step === 5 || step === 6) goToStep(step);
    });
  };

  // -----------------------------------------------------------------------
  // Backend health
  // -----------------------------------------------------------------------

  let healthRequestId = 0;
  let healthController = null;

  const setHealthStatus = (payload) => {
    const status = deriveHealthStatus(payload);
    if (modeText) modeText.textContent = status.modeLabel;
    if (modePill) modePill.dataset.state = status.state;
    if (modeDot) modeDot.classList.toggle('offline', status.state === 'offline');
    if (engineText) engineText.textContent = status.engineLabel;
    if (enginePill) enginePill.dataset.state = status.state;
    if (engineDot) engineDot.classList.toggle('offline', status.state === 'offline');
    const healthMode = document.querySelector('#runtime-mode-note');
    if (healthMode) healthMode.textContent = status.modeNote;
  };

  const applyUploadLimit = (maxUploadBytes) => {
    setMaxUploadBytes(maxUploadBytes);
    const hint = document.querySelector('#upload-limit');
    if (hint) hint.textContent = uploadLimitLabel();
  };

  // Free backend hosting can wake slowly. Retry before reporting offline so a
  // cold start or a transient proxy error is not shown as a lost connection.
  const HEALTH_RETRY_DELAYS_MS = [2000, 4000, 8000];

  const checkHealth = async () => {
    const requestId = ++healthRequestId;
    for (let attempt = 0; attempt <= HEALTH_RETRY_DELAYS_MS.length; attempt += 1) {
      if (requestId !== healthRequestId) return;
      const controller = new AbortController();
      healthController = controller;
      const timeoutId = window.setTimeout(
        () => controller.abort(),
        HEALTH_REQUEST_TIMEOUT_MS
      );
      try {
        const response = await fetch(apiUrl(API_BASE, '/api/health'), {
          headers: authHeaders(),
          signal: controller.signal,
        });
        if (!response.ok) throw new Error('Health request failed');
        const data = await response.json();
        if (requestId !== healthRequestId || healthController !== controller) return;
        const status = deriveHealthStatus(data);
        if (status.state !== 'online') throw new Error('Unexpected health response');
        applyUploadLimit(data.max_upload_bytes);
        setHealthStatus(data);
        return;
      } catch {
        if (requestId !== healthRequestId || healthController !== controller) return;
        if (attempt < HEALTH_RETRY_DELAYS_MS.length) {
          if (modeText) modeText.textContent = 'Checking mode…';
          if (engineText) engineText.textContent = 'Checking engines…';
          await new Promise((resolve) => window.setTimeout(resolve, HEALTH_RETRY_DELAYS_MS[attempt]));
        } else {
          setHealthStatus(null);
        }
      } finally {
        window.clearTimeout(timeoutId);
        if (healthController === controller) healthController = null;
      }
    }
  };

  window.addEventListener('beforeunload', () => {
    healthRequestId += 1;
    if (healthController) healthController.abort();
  }, { once: true });

  // -----------------------------------------------------------------------
  // Demo scenarios and upload inputs
  // -----------------------------------------------------------------------

  const loadScenarioFile = async (url, fileName) => {
    const response = await fetch(imageUrl(API_BASE, url));
    if (!response.ok) throw new Error(`Could not load scenario asset: ${fileName}`);
    const blob = await response.blob();
    return new File([blob], fileName, { type: mimeForFile({ name: fileName, type: '' }) });
  };

  const renderScenarioCards = () => {
    if (!scenarioGrid) return;
    scenarioGrid.innerHTML = scenarioDefinitions.map((scenario) => `
      <button type="button" class="scenario-card" data-scenario-id="${esc(scenario.id)}" aria-pressed="false" aria-label="Load ${esc(scenario.label)} scenario">
        <span class="scenario-name">${esc(scenario.label)}</span>
        <span class="scenario-desc">${esc(scenario.description)}</span>
      </button>
    `).join('');

    scenarioGrid.querySelectorAll('.scenario-card').forEach((button) => {
      button.addEventListener('click', async () => {
        if (state.requestInFlight) return;
        const scenario = scenarioDefinitions.find((item) => item.id === button.dataset.scenarioId);
        if (!scenario) return;
        scenarioGrid.querySelectorAll('.scenario-card').forEach((card) => {
          card.classList.remove('active');
          card.setAttribute('aria-pressed', 'false');
        });
        button.classList.add('active');
        button.setAttribute('aria-pressed', 'true');
        clearMessage(formMessage);
        uploadHint.textContent = `Loading ${scenario.label}…`;
        try {
          const file = await loadScenarioFile(scenario.path, scenario.path.split('/').pop());
          const selfieFile = scenario.selfiePath
            ? await loadScenarioFile(scenario.selfiePath, scenario.selfiePath.split('/').pop())
            : null;
          if (form) form.reset();
          state.docFile = file;
          activeDemoDocument = file;
          state.selfieFile = selfieFile;
          activeDemoSelfie = selfieFile;
          if (!selfieFile) {
            selfieChosen.hidden = true;
            selfieChosen.textContent = '';
          }
          resetQuality();
          updateSelectedFileLabels();
          await runQualityChecks();
          if (state.quality && state.quality.status !== 'UNAVAILABLE') {
            goToStep(2);
          }
        } catch (error) {
          console.error(error);
          uploadHint.textContent = 'Scenario could not be loaded.';
          showMessage(formMessage, `Unable to load the demo specimen for ${scenario.label}. Check the backend or static demo assets and try again.`);
          goToStep(1);
        }
      });
    });
  };

  const acceptDroppedFile = (kind, file) => {
    if (!file) return;
    if (kind === 'doc') {
      state.docFile = file;
      activeDemoDocument = null;
      try {
        const transfer = new DataTransfer();
        transfer.items.add(file);
        docInput.files = transfer.files;
      } catch (error) {
        // Some browsers restrict programmatic assignment; state keeps the file.
      }
      resetQuality();
    } else {
      state.selfieFile = file;
      activeDemoSelfie = null;
      state.selfieQuality = null;
      try {
        const transfer = new DataTransfer();
        transfer.items.add(file);
        selfieInput.files = transfer.files;
      } catch (error) {
        // State keeps the file even when input.files cannot be set.
      }
    }
    updateSelectedFileLabels();
    if (state.step === 3) updateConfigureState();
  };

  docInput.addEventListener('change', () => {
    const file = fileFromInput(docInput);
    state.docFile = file;
    activeDemoDocument = null;
    resetQuality();
    updateSelectedFileLabels();
    scenarioGrid?.querySelectorAll('.scenario-card').forEach((card) => {
      card.classList.remove('active');
      card.setAttribute('aria-pressed', 'false');
    });
  });

  selfieInput.addEventListener('change', () => {
    const file = fileFromInput(selfieInput);
    state.selfieFile = file;
    activeDemoSelfie = null;
    state.selfieQuality = null;
    updateSelectedFileLabels();
    if (state.step === 3) updateConfigureState();
  });

  ['doc-drop', 'selfie-drop'].forEach((id) => {
    const el = document.getElementById(id);
    if (!el) return;
    const kind = id === 'doc-drop' ? 'doc' : 'selfie';
    const input = kind === 'doc' ? docInput : selfieInput;
    el.addEventListener('click', (event) => {
      if (event.target === input || event.target.closest('input, button, a, label')) return;
      input.click();
    });
    el.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        input.click();
      }
    });
    ['dragenter', 'dragover'].forEach((eventName) => {
      el.addEventListener(eventName, (event) => {
        event.preventDefault();
        el.classList.add('dragover');
      }, false);
    });
    ['dragleave', 'drop'].forEach((eventName) => {
      el.addEventListener(eventName, (event) => {
        event.preventDefault();
        el.classList.remove('dragover');
      }, false);
    });
    el.addEventListener('drop', (event) => {
      const file = event.dataTransfer?.files?.[0];
      if (file) acceptDroppedFile(kind, file);
    });
  });

  // -----------------------------------------------------------------------
  // Client-side image quality measurement
  // -----------------------------------------------------------------------

  const drawFileToCanvas = async (file) => {
    const maxSide = 900;
    if (typeof createImageBitmap === 'function') {
      const bitmap = await createImageBitmap(file);
      const width = bitmap.width;
      const height = bitmap.height;
      const scale = Math.min(1, maxSide / Math.max(width, height));
      const canvas = document.createElement('canvas');
      canvas.width = Math.max(1, Math.round(width * scale));
      canvas.height = Math.max(1, Math.round(height * scale));
      const context = canvas.getContext('2d', { willReadFrequently: true });
      if (!context) {
        bitmap.close?.();
        throw new Error('Canvas 2D context is unavailable.');
      }
      context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      bitmap.close?.();
      return { canvas, originalWidth: width, originalHeight: height };
    }

    const url = URL.createObjectURL(file);
    try {
      const image = new Image();
      await new Promise((resolve, reject) => {
        image.onload = resolve;
        image.onerror = () => reject(new Error('Browser could not decode the image.'));
        image.src = url;
      });
      const width = image.naturalWidth;
      const height = image.naturalHeight;
      const scale = Math.min(1, maxSide / Math.max(width, height));
      const canvas = document.createElement('canvas');
      canvas.width = Math.max(1, Math.round(width * scale));
      canvas.height = Math.max(1, Math.round(height * scale));
      const context = canvas.getContext('2d', { willReadFrequently: true });
      if (!context) throw new Error('Canvas 2D context is unavailable.');
      context.drawImage(image, 0, 0, canvas.width, canvas.height);
      return { canvas, originalWidth: width, originalHeight: height };
    } finally {
      URL.revokeObjectURL(url);
    }
  };

  const measureFileQuality = async (file, label) => {
    if (!file) return null;
    try {
      const { canvas, originalWidth, originalHeight } = await drawFileToCanvas(file);
      const context = canvas.getContext('2d', { willReadFrequently: true });
      const imageData = context.getImageData(0, 0, canvas.width, canvas.height);
      const metrics = analyzePixels(
        imageData.data,
        canvas.width,
        canvas.height,
        originalWidth,
        originalHeight
      );
      const quality = assessQualityMetrics(metrics);
      return { ...quality, label, measuredAt: new Date().toISOString() };
    } catch (error) {
      return {
        status: 'UNAVAILABLE',
        score: null,
        checks: [],
        orientation: 'unknown',
        label,
        reason: error && error.message ? error.message : 'Browser could not decode this image for a quality check.',
      };
    }
  };

  const qualityHtml = (quality, compact = false) => {
    if (!quality) return '';
    const status = quality.status || 'UNAVAILABLE';
    const scoreText = quality.score === null || quality.score === undefined ? 'N/A' : `${quality.score}/100`;
    const checks = (quality.checks || []).map((check) => `
      <div class="quality-check">
        <div class="quality-check-head">
          <span>${esc(check.label)}</span>
          ${badgeHtml(check.status)}
        </div>
        <div class="quality-check-value">${esc(check.value)}</div>
        <div class="quality-check-detail">${esc(check.detail)}</div>
      </div>
    `).join('');
    return `
      <div class="quality-card ${compact ? 'compact' : ''}">
        <div class="quality-card-head">
          <div>
            <div class="quality-label">${esc(quality.label || 'Document')}</div>
            <div class="quality-score">Estimated readability <strong>${esc(scoreText)}</strong></div>
          </div>
          ${badgeHtml(status)}
        </div>
        ${status === 'UNAVAILABLE'
          ? `<p class="quality-unavailable">${esc(quality.reason || 'Quality measurement could not run for this file.')}</p>`
          : `<div class="quality-checks">${checks}</div>`}
      </div>
    `;
  };

  const renderQualityResults = () => {
    if (!qualityResults) return;
    clearMessage(qualityMessage);
    if (!state.quality) {
      qualityResults.innerHTML = '<div class="empty-state">No document quality result yet.</div>';
      return;
    }
    const parts = [qualityHtml(state.quality, false)];
    if (state.selfieFile) {
      if (state.selfieQuality) parts.push(qualityHtml(state.selfieQuality, true));
      else parts.push('<div class="quality-card compact"><div class="quality-label">Reference face</div><p class="quality-unavailable">Quality check did not run for the reference face.</p></div>');
    }
    qualityResults.innerHTML = parts.join('');
    if (state.quality.status === 'UNAVAILABLE') {
      showMessage(qualityMessage, state.quality.reason || 'The browser could not measure this image. You can still try a backend screening, but check the image first.', 'warning');
    } else if (state.quality.status === 'FAILED' || state.quality.status === 'WARNING') {
      showMessage(
        qualityMessage,
        'The technical pre-check found quality concerns. You can continue, but manual review and a sharper image are recommended. The pre-check is not an OCR result.',
        'warning'
      );
    }
    if (state.selfieQuality && state.selfieQuality.status !== 'PASS' && state.selfieQuality.status !== 'UNAVAILABLE') {
      if (qualityMessage) {
        qualityMessage.hidden = false;
        qualityMessage.dataset.tone = 'warning';
        qualityMessage.textContent = `${qualityMessage.textContent} Reference face quality is ${state.selfieQuality.status}.`;
      }
    }
    if (qualityContinueBtn) {
      qualityContinueBtn.querySelector('span').textContent = state.quality.status === 'PASS'
        ? 'Continue to configuration'
        : 'Continue anyway to configuration';
    }
  };

  const runQualityChecks = async () => {
    const docFile = currentDocFile();
    if (!docFile) {
      showMessage(formMessage, 'Select an identity document first.');
      goToStep(1);
      return;
    }
    goToStep(2);
    if (qualityResults) qualityResults.innerHTML = '<div class="empty-state">Measuring image pixels in your browser…</div>';
    if (qualityContinueBtn) qualityContinueBtn.disabled = true;
    if (rerunQualityBtn) rerunQualityBtn.disabled = true;
    try {
      state.quality = await measureFileQuality(docFile, 'Identity document');
      const selfieFile = currentSelfieFile();
      state.selfieQuality = selfieFile
        ? await measureFileQuality(selfieFile, 'Reference face')
        : null;
      renderQualityResults();
    } finally {
      if (qualityContinueBtn) qualityContinueBtn.disabled = false;
      if (rerunQualityBtn) rerunQualityBtn.disabled = false;
    }
  };

  // -----------------------------------------------------------------------
  // Screening modes
  // -----------------------------------------------------------------------

  const updateConfigureState = () => {
    const mode = SCAN_MODES[state.mode] || SCAN_MODES.full;
    if (modeGrid) {
      modeGrid.querySelectorAll('.mode-card').forEach((button) => {
        const selected = button.dataset.mode === mode.id;
        button.classList.toggle('active', selected);
        button.setAttribute('aria-checked', selected ? 'true' : 'false');
        button.tabIndex = selected ? 0 : -1;
      });
    }
    if (selectedModeTag) selectedModeTag.textContent = mode.label;
    if (modeSummary) {
      const hasSelfie = Boolean(currentSelfieFile());
      const checks = mode.checks.map((key) => `<li>${esc(coverageLabels[key] || key)}</li>`).join('');
      const missingSelfie = mode.requiresSelfie && !hasSelfie;
      modeSummary.innerHTML = `
        <div class="mode-summary-main">
          <div class="mode-summary-title">${esc(mode.label)}</div>
          <p>${esc(mode.detail)}</p>
          <ul class="mode-checks">${checks}</ul>
        </div>
        <div class="mode-summary-side">
          <span class="mode-tag">${esc(mode.estimated)}</span>
          ${mode.requiresSelfie && hasSelfie ? '<span class="mode-tag ok">Reference face attached</span>' : ''}
          ${missingSelfie ? '<span class="mode-tag warn">Reference face required</span>' : ''}
        </div>
      `;
      if (missingSelfie) {
        showMessage(formMessage, 'Identity Verification requires a reference face image. Add one in Upload, or choose another mode.');
      } else if (formMessage && formMessage.dataset.tone === 'error' && formMessage.textContent.includes('requires a reference face')) {
        clearMessage(formMessage);
      }
    }
    if (analyzeBtn) {
      analyzeBtn.disabled = state.requestInFlight || (mode.requiresSelfie && !currentSelfieFile());
      analyzeBtn.title = mode.requiresSelfie && !currentSelfieFile()
        ? 'Add a reference face image to use Identity Verification mode.'
        : '';
    }
  };

  const renderModeGrid = () => {
    if (!modeGrid) return;
    modeGrid.innerHTML = Object.values(SCAN_MODES).map((mode) => `
      <button type="button" class="mode-card" role="radio" aria-checked="false" data-mode="${esc(mode.id)}">
        <span class="mode-card-top">
          <span class="mode-name">${esc(mode.label)}</span>
          <span class="mode-tag">${esc(mode.estimated)}</span>
        </span>
        <span class="mode-desc">${esc(mode.summary)}</span>
        <span class="mode-capabilities">${mode.checks.map((key) => `<span>${esc(coverageLabels[key] || key)}</span>`).join('')}</span>
      </button>
    `).join('');

    modeGrid.querySelectorAll('.mode-card').forEach((button) => {
      button.addEventListener('click', () => {
        state.mode = normalizeScanMode(button.dataset.mode);
        clearMessage(formMessage);
        updateConfigureState();
      });
      button.addEventListener('keydown', (event) => {
        const keys = ['ArrowRight', 'ArrowDown', 'ArrowLeft', 'ArrowUp'];
        if (!keys.includes(event.key)) return;
        event.preventDefault();
        const cards = Array.from(modeGrid.querySelectorAll('.mode-card'));
        const currentIndex = cards.indexOf(button);
        const direction = (event.key === 'ArrowRight' || event.key === 'ArrowDown') ? 1 : -1;
        const next = cards[(currentIndex + direction + cards.length) % cards.length];
        if (next) {
          state.mode = normalizeScanMode(next.dataset.mode);
          updateConfigureState();
          next.focus();
        }
      });
    });
    updateConfigureState();
  };

  const requestedModeChecks = (mode) => mode.checks.filter((key) => (
    key !== 'identity' || Boolean(currentSelfieFile())
  ));

  const renderLoadingChecks = (mode, checks) => {
    if (!loadingChecks) return;
    loadingChecks.innerHTML = checks.map((key) => `
      <li data-loading-check="${esc(key)}" data-state="pending">
        <span class="step-indicator" aria-hidden="true">•</span>
        <span>${esc(coverageLabels[key] || key)}</span>
        <span class="loading-check-status">Waiting</span>
      </li>
    `).join('');
  };

  const buildMultipartPayload = (mode) => {
    const payload = new FormData();
    const docFile = currentDocFile();
    const selfieFile = currentSelfieFile();
    if (docFile) {
      const docBlob = new Blob([docFile], { type: mimeForFile(docFile) });
      payload.append('document', docBlob, docFile.name || 'document.png');
    }
    if (selfieFile && (mode.id === 'full' || mode.id === 'identity')) {
      const selfieBlob = new Blob([selfieFile], { type: mimeForFile(selfieFile) });
      payload.append('selfie', selfieBlob, selfieFile.name || 'selfie.png');
    }
    payload.append('scan_mode', mode.id);
    return payload;
  };

  // -----------------------------------------------------------------------
  // Screening submission (async job, progress, recovery, retries)
  // -----------------------------------------------------------------------

  const ACTIVE_JOB_STORAGE_KEY = 'prahari.activeScreeningJob.v1';
  const POLL_REQUEST_TIMEOUT_MS = 30000;

  const readStoredActiveJob = () => {
    try {
      const raw = window.localStorage.getItem(ACTIVE_JOB_STORAGE_KEY);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed.jobId !== 'string' || !parsed.jobId) return null;
      return parsed;
    } catch (error) {
      return null;
    }
  };

  const storeActiveJob = (job) => {
    try { window.localStorage.setItem(ACTIVE_JOB_STORAGE_KEY, JSON.stringify(job)); } catch (error) { /* storage can be blocked */ }
  };

  const clearStoredActiveJob = () => {
    try { window.localStorage.removeItem(ACTIVE_JOB_STORAGE_KEY); } catch (error) { /* storage can be blocked */ }
  };

  const readJsonResponse = async (response) => {
    const raw = await response.text();
    let data = null;
    try { data = raw ? JSON.parse(raw) : null; } catch { data = null; }
    return data;
  };

  const showConnectionIssue = (message) => {
    if (loadingNote) loadingNote.textContent = message;
    if (retryPollBtn) retryPollBtn.hidden = false;
  };

  const clearConnectionIssue = () => {
    if (retryPollBtn) retryPollBtn.hidden = true;
  };

  const sleepForNextPoll = (delayMs) => new Promise((resolve) => {
    if (pollRetryRequested) {
      pollRetryRequested = false;
      resolve();
      return;
    }
    pollTimerResolve = resolve;
    pollTimerId = window.setTimeout(() => {
      pollTimerId = null;
      pollTimerResolve = null;
      resolve();
    }, delayMs);
  });

  if (retryPollBtn) {
    retryPollBtn.addEventListener('click', () => {
      pollRetryRequested = true;
      clearConnectionIssue();
      if (pollTimerId) {
        clearTimeout(pollTimerId);
        pollTimerId = null;
      }
      if (pollTimerResolve) {
        const resolve = pollTimerResolve;
        pollTimerResolve = null;
        resolve();
      }
    });
  }

  const startLoadingUi = (mode, startedAt = Date.now()) => {
    requestInFlight = true;
    state.requestInFlight = true;
    userCancelled = false;
    requestTimedOut = false;
    analyzeBtn.disabled = true;
    uploadPanel.hidden = true;
    if (setupFlow) setupFlow.hidden = false;
    loading.hidden = false;
    results.hidden = true;
    setStepPanel(0);
    setStepper(4, [1, 2, 3]);
    state.step = 4;
    requestStartedAt = startedAt;
    if (loadingTimer) loadingTimer.textContent = `Elapsed: ${Math.max(0, Math.round((Date.now() - startedAt) / 1000))}s`;
    if (loadingTimerId) clearInterval(loadingTimerId);
    loadingTimerId = window.setInterval(() => {
      if (loadingTimer) {
        const elapsed = Math.round((Date.now() - requestStartedAt) / 1000);
        loadingTimer.textContent = `Elapsed: ${elapsed}s`;
      }
    }, 1000);
    const activeChecks = requestedModeChecks(mode);
    if (loadingModeText) loadingModeText.textContent = `${mode.label} · sending screening job...`;
    if (loadingJobId) { loadingJobId.hidden = true; loadingJobId.textContent = ''; }
    if (loadingNote) loadingNote.textContent = 'The server has not started this screening yet.';
    clearConnectionIssue();
    renderLoadingChecks(mode, activeChecks);
  };

  const renderJobProgress = (job) => {
    if (!loadingChecks) return;
    const stages = jobStageStates(job);
    loadingChecks.innerHTML = stages.map((stage) => `
      <li data-loading-check="${esc(stage.key)}" data-state="${esc(stage.state)}">
        <span class="step-indicator" aria-hidden="true">${stage.state === 'done' ? '✓' : (stage.state === 'failed' ? '!' : '•')}</span>
        <span>${esc(stage.label || stage.key)}</span>
        <span class="loading-check-status">${esc(stage.statusLabel)}</span>
      </li>
    `).join('');
    const mode = SCAN_MODES[normalizeScanMode(job.scan_mode || (activeJob && activeJob.modeId) || 'full')] || SCAN_MODES.full;
    if (loadingModeText) loadingModeText.textContent = `${mode.label} · ${job.stage_label || 'Working'}`;
    if (loadingJobId) {
      loadingJobId.textContent = `Screening job: ${job.job_id}`;
      loadingJobId.hidden = false;
    }
    if (loadingNote) {
      if (job.status === 'completed') loadingNote.textContent = 'Screening finished. Loading the saved result...';
      else if (job.status === 'failed') loadingNote.textContent = 'The screening job failed. No result was produced.';
      else if (job.status === 'cancelling' || job.status === 'cancelled') loadingNote.textContent = 'Cancellation requested. The server stops after the current check finishes.';
      else loadingNote.textContent = 'The server runs this screening as a background job. This panel shows the server-reported stage, not a promise that the check passed.';
    }
  };

  const showScreeningError = (message, options = {}) => {
    const canRetry = Boolean(options.canRetry && currentDocFile());
    results.innerHTML = `
      <div class="panel error-panel" role="alert">
        <div class="error-header">
          <span class="error-badge" aria-hidden="true">!</span>
          <div>
            <div class="error-title">Screening could not be completed</div>
            <p>${esc(message)}</p>
          </div>
        </div>
        <div class="error-details">
          The screening did not return a result. Check the backend connection, the selected mode, and that the image is valid and readable, then try again. No result was invented or cached for this request.
        </div>
        <div class="error-actions">
          ${canRetry ? '<button type="button" class="primary-btn" id="retry-screening-btn">Retry screening</button>' : ''}
          <button type="button" class="ghost-btn" id="new-screening-error-btn">Start new screening</button>
        </div>
      </div>
    `;
    results.hidden = false;
    uploadPanel.hidden = false;
    setStepPanel(3);
    state.step = 3;
    setStepper(3, [1, 2]);
    updateConfigureState();
    document.querySelector('#new-screening-error-btn')?.addEventListener('click', () => resetAll());
    document.querySelector('#retry-screening-btn')?.addEventListener('click', () => {
      if (requestInFlight) return;
      const mode = SCAN_MODES[normalizeScanMode(options.modeId || state.mode)] || SCAN_MODES.full;
      const reuseKey = Boolean(options.reuseKey && options.idempotencyKey);
      const key = reuseKey ? options.idempotencyKey : createIdempotencyKey();
      submitScreeningJob({ mode, idempotencyKey: key });
    });
  };

  const fetchJobStatus = async (jobId) => {
    const controller = new AbortController();
    activeController = controller;
    state.activeController = controller;
    const timeoutId = window.setTimeout(() => controller.abort(), POLL_REQUEST_TIMEOUT_MS);
    try {
      const response = await fetch(apiUrl(API_BASE, `/api/screening/jobs/${encodeURIComponent(jobId)}`), {
        headers: authHeaders(),
        signal: controller.signal,
      });
      const data = await readJsonResponse(response);
      if (!response.ok) {
        const error = new Error(messageForStatus(response.status, data && (data.detail || data.message)));
        error.status = response.status;
        error.permanent = response.status >= 400 && response.status < 500 && response.status !== 408 && response.status !== 429;
        throw error;
      }
      if (!data || !data.job_id || !data.status) {
        throw new Error('The server returned an unreadable screening status.');
      }
      return data;
    } finally {
      clearTimeout(timeoutId);
    }
  };

  const fetchJobResult = async (jobId) => {
    const controller = new AbortController();
    activeController = controller;
    state.activeController = controller;
    const timeoutId = window.setTimeout(() => controller.abort(), POLL_REQUEST_TIMEOUT_MS);
    try {
      const response = await fetch(apiUrl(API_BASE, `/api/screening/jobs/${encodeURIComponent(jobId)}/result`), {
        headers: authHeaders(),
        signal: controller.signal,
      });
      const data = await readJsonResponse(response);
      if (!response.ok) {
        const error = new Error(messageForStatus(response.status, data && (data.detail || data.message)));
        error.status = response.status;
        error.permanent = true;
        throw error;
      }
      if (!data || typeof data !== 'object' || !data.id) {
        const error = new Error('The saved screening result could not be read.');
        error.permanent = true;
        throw error;
      }
      return data;
    } finally {
      clearTimeout(timeoutId);
    }
  };

  const waitForJobResult = async (job, mode) => {
    let transientAttempts = 0;
    while (true) {
      if (userCancelled) {
        const cancelled = new Error('Screening cancelled. No result was produced for this request.');
        cancelled.name = 'AbortError';
        cancelled.userCancelled = true;
        throw cancelled;
      }
      let status;
      try {
        status = await fetchJobStatus(job.jobId);
        transientAttempts = 0;
        clearConnectionIssue();
      } catch (error) {
        if (userCancelled) {
          const cancelled = new Error('Screening cancelled. No result was produced for this request.');
          cancelled.name = 'AbortError';
          cancelled.userCancelled = true;
          throw cancelled;
        }
        if (error && error.permanent) throw error;
        transientAttempts += 1;
        showConnectionIssue(`Connection interrupted. Retrying job status (attempt ${transientAttempts})...`);
        await sleepForNextPoll(pollDelayMs(transientAttempts));
        continue;
      }

      activeJob = { ...(activeJob || job), jobId: status.job_id, modeId: mode.id };
      storeActiveJob(activeJob);
      renderJobProgress(status);

      if (status.status === 'completed') {
        try {
          return await fetchJobResult(status.job_id);
        } catch (error) {
          if (userCancelled) {
            const cancelled = new Error('Screening cancelled. No result was produced for this request.');
            cancelled.name = 'AbortError';
            cancelled.userCancelled = true;
            throw cancelled;
          }
          if (error && error.permanent) throw error;
          transientAttempts += 1;
          showConnectionIssue(`Result is ready, but the connection was interrupted. Retrying download (attempt ${transientAttempts})...`);
          await sleepForNextPoll(pollDelayMs(transientAttempts));
          continue;
        }
      }
      if (status.status === 'failed') {
        const failure = new Error(status.message || 'The screening job failed. No result was produced.');
        failure.jobFailed = true;
        throw failure;
      }
      if (status.status === 'cancelled') {
        const cancelled = new Error('Screening cancelled. No result was produced for this request.');
        cancelled.name = 'AbortError';
        cancelled.jobCancelled = true;
        throw cancelled;
      }
      await sleepForNextPoll(status.status === 'running' ? 2000 : 1500);
    }
  };

  const cancelActiveScreening = async () => {
    userCancelled = true;
    if (activeController) activeController.abort();
    if (pollTimerId) {
      clearTimeout(pollTimerId);
      pollTimerId = null;
    }
    if (pollTimerResolve) {
      const resolve = pollTimerResolve;
      pollTimerResolve = null;
      resolve();
    }
    const job = activeJob;
    activeJob = null;
    clearStoredActiveJob();
    if (job && job.jobId) {
      try {
        await fetch(apiUrl(API_BASE, `/api/screening/jobs/${encodeURIComponent(job.jobId)}/cancel`), {
          method: 'POST',
          headers: authHeaders(),
          keepalive: true,
        });
      } catch (error) {
        // The client stops waiting. The server job finishes on its own.
      }
    }
  };

  if (cancelBtn) {
    cancelBtn.addEventListener('click', () => {
      cancelActiveScreening();
    });
  }

  const submitScreeningJob = async ({ mode, idempotencyKey }) => {
    if (requestInFlight) return;
    clearMessage(formMessage);
    const docFile = currentDocFile();
    const selfieFile = currentSelfieFile();
    if (!docFile) {
      showMessage(formMessage, 'Please select an identity document image before starting the screening flow.');
      goToStep(1);
      return;
    }
    const fileError = validateFile(docFile, 'Identity document') || validateFile(selfieFile, 'Reference face');
    if (fileError) {
      showMessage(formMessage, fileError);
      return;
    }
    if (mode.requiresSelfie && !selfieFile) {
      showMessage(formMessage, 'Identity Verification requires a reference face image. Add one in Upload, or choose another mode.');
      return;
    }
    if (mode.requiresSelfie && !state.selfieQuality) {
      state.selfieQuality = await measureFileQuality(selfieFile, 'Reference face');
    }

    lastSubmission = { idempotencyKey, modeId: mode.id };
    startLoadingUi(mode, Date.now());
    const formData = buildMultipartPayload(mode);
    activeController = new AbortController();
    state.activeController = activeController;
    const timeoutId = setTimeout(() => {
      requestTimedOut = true;
      activeController.abort();
    }, REQUEST_TIMEOUT_MS);
    let screeningSucceeded = false;

    try {
      // The upload/validation request only creates a job. It returns 202 with a
      // job id, so the browser never waits for the long CPU pipeline in one
      // HTTP request. Retries reuse the same key to prevent duplicate jobs.
      const response = await fetch(apiUrl(API_BASE, '/api/screening/jobs'), {
        method: 'POST',
        headers: { ...authHeaders(), 'Idempotency-Key': idempotencyKey },
        body: formData,
        signal: activeController.signal,
      });
      const data = await readJsonResponse(response);
      if (!response.ok) {
        const failure = new Error(messageForStatus(response.status, data && (data.detail || data.message)));
        failure.httpStatus = response.status;
        throw failure;
      }
      if (!data || !data.job_id) {
        const failure = new Error('The server did not return a screening job id. Please retry.');
        failure.transient = true;
        throw failure;
      }
      clearTimeout(timeoutId);
      activeJob = {
        jobId: data.job_id,
        modeId: mode.id,
        idempotencyKey,
        startedAt: data.created_at || new Date().toISOString(),
      };
      storeActiveJob(activeJob);
      renderJobProgress(data);
      const result = await waitForJobResult(activeJob, mode);
      renderResults(result, { fromHistory: false });
      clearStoredActiveJob();
      activeJob = null;
      lastSubmission = null;
      screeningSucceeded = true;
    } catch (error) {
      activeJob = null;
      let message;
      let transientSubmission = false;
      let jobFailure = false;
      if (error && error.name === 'AbortError' && (userCancelled || error.userCancelled || error.jobCancelled)) {
        message = 'Screening cancelled. No result was produced for this request.';
        clearStoredActiveJob();
      } else if (error && error.name === 'AbortError' && requestTimedOut) {
        message = `The screening request timed out after ${Math.round(REQUEST_TIMEOUT_MS / 1000)} seconds while sending the job. The server may still have received it — retry uses the same request key to avoid a duplicate job.`;
        transientSubmission = true;
      } else if (error instanceof TypeError) {
        message = 'Could not reach the backend. The screening may not have started. Retry uses the same request key to avoid a duplicate job.';
        transientSubmission = true;
      } else if (error && error.jobFailed) {
        message = error.message || 'The screening job failed. No result was produced.';
        jobFailure = true;
        clearStoredActiveJob();
      } else if (error && error.jobCancelled) {
        message = error.message || 'Screening cancelled. No result was produced.';
        clearStoredActiveJob();
      } else if (error && error.status === 404) {
        message = 'The screening job is no longer available on the server. It may have been lost after a server restart. Start a new screening.';
        jobFailure = true;
        clearStoredActiveJob();
      } else if (error && error.transient) {
        message = error.message;
        transientSubmission = true;
      } else if (error && error.httpStatus) {
        message = error.message;
        transientSubmission = error.httpStatus >= 500 || error.httpStatus === 408 || error.httpStatus === 429;
        clearStoredActiveJob();
      } else {
        message = (error && error.message) || 'A backend or image-processing error occurred.';
        clearStoredActiveJob();
      }
      showScreeningError(message, {
        canRetry: Boolean(currentDocFile()) && (transientSubmission || jobFailure),
        reuseKey: transientSubmission,
        idempotencyKey,
        modeId: mode.id,
      });
    } finally {
      clearTimeout(timeoutId);
      if (loadingTimerId) {
        clearInterval(loadingTimerId);
        loadingTimerId = null;
      }
      if (pollTimerId) {
        clearTimeout(pollTimerId);
        pollTimerId = null;
      }
      pollTimerResolve = null;
      activeController = null;
      state.activeController = null;
      requestInFlight = false;
      state.requestInFlight = false;
      analyzeBtn.disabled = false;
      loading.hidden = true;
      updateConfigureState();
    }
    if (screeningSucceeded) goToStep(5);
  };

  const restoreActiveScreening = async (saved) => {
    if (!saved || !saved.jobId || requestInFlight) return;
    const mode = SCAN_MODES[normalizeScanMode(saved.modeId || 'full')] || SCAN_MODES.full;
    const startedMs = Date.parse(saved.startedAt || '') || Date.now();
    startLoadingUi(mode, startedMs);
    activeJob = { ...saved };
    if (loadingJobId) {
      loadingJobId.textContent = `Screening job: ${saved.jobId}`;
      loadingJobId.hidden = false;
    }
    if (loadingModeText) loadingModeText.textContent = `${mode.label} · restoring the screening job...`;
    try {
      const result = await waitForJobResult(activeJob, mode);
      renderResults(result, { fromHistory: false });
      clearStoredActiveJob();
      activeJob = null;
      goToStep(5);
    } catch (error) {
      activeJob = null;
      clearStoredActiveJob();
      let message;
      if (error && (error.jobFailed || error.jobCancelled)) message = error.message;
      else if (error && error.name === 'AbortError') message = 'Screening cancelled. No result was produced for this request.';
      else message = (error && error.message) || 'The previous screening job could not be restored. Start a new screening.';
      showScreeningError(message, {
        canRetry: Boolean(currentDocFile()),
        reuseKey: false,
        idempotencyKey: createIdempotencyKey(),
        modeId: mode.id,
      });
    } finally {
      if (loadingTimerId) {
        clearInterval(loadingTimerId);
        loadingTimerId = null;
      }
      if (pollTimerId) {
        clearTimeout(pollTimerId);
        pollTimerId = null;
      }
      pollTimerResolve = null;
      activeController = null;
      state.activeController = null;
      requestInFlight = false;
      state.requestInFlight = false;
      analyzeBtn.disabled = false;
      loading.hidden = true;
      updateConfigureState();
    }
  };

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (requestInFlight) return; // double submit must not start two requests
    clearMessage(formMessage);
    const docFile = currentDocFile();
    const selfieFile = currentSelfieFile();
    if (!docFile) {
      showMessage(formMessage, 'Please select an identity document image before starting the screening flow.');
      goToStep(1);
      return;
    }
    const fileError = validateFile(docFile, 'Identity document') || validateFile(selfieFile, 'Reference face');
    if (fileError) {
      showMessage(formMessage, fileError);
      return;
    }
    const mode = SCAN_MODES[normalizeScanMode(state.mode)] || SCAN_MODES.full;
    if (mode.requiresSelfie && !selfieFile) {
      showMessage(formMessage, 'Identity Verification requires a reference face image. Add one in Upload, or choose another mode.');
      return;
    }
    await submitScreeningJob({ mode, idempotencyKey: createIdempotencyKey() });
  });

  // -----------------------------------------------------------------------
  // Results: summary, evidence explorer, viewer, reports
  // -----------------------------------------------------------------------

  const imageRoute = (value) => imageUrl(API_BASE, value);

  const renderEvidenceSection = (section, index) => {
    const items = (section.items || []).map((item) => `
      <div class="evidence-item">
        <div class="evidence-item-head">
          <span class="evidence-item-label">${esc(item.label)}</span>
          ${item.status ? badgeHtml(item.status) : ''}
        </div>
        <div class="evidence-item-value ${item.mono ? 'mono' : ''}">${esc(defaultText(item.value, '—'))}</div>
        ${item.detail ? `<div class="evidence-item-detail">${esc(item.detail)}</div>` : ''}
      </div>
    `).join('');
    return `
      <article class="evidence-panel-inner" role="tabpanel" id="evidence-panel-${esc(section.id)}" aria-labelledby="evidence-tab-${esc(section.id)}" data-evidence-panel="${esc(section.id)}" ${index === 0 ? '' : 'hidden'}>
        <div class="evidence-panel-head">
          <div>
            <div class="evidence-kicker">Signal 0${index + 1}</div>
            <h3>${esc(section.title)}</h3>
          </div>
          ${badgeHtml(section.status)}
        </div>
        <div class="evidence-result">${esc(section.result)}</div>
        <p class="evidence-explanation">${esc(section.explanation)}</p>
        <div class="evidence-items">
          ${items || '<div class="empty-state">No structured evidence fields were returned for this signal.</div>'}
        </div>
        <div class="evidence-caveats">
          <div class="caveat-box limitation">
            <div class="caveat-title">Limitations</div>
            <p>${esc(section.limitations)}</p>
          </div>
          <div class="caveat-box action">
            <div class="caveat-title">Recommended manual-review action</div>
            <p>${esc(section.action)}</p>
          </div>
        </div>
      </article>
    `;
  };

  const renderEvidenceExplorer = (sections) => {
    const tabs = sections.map((section, index) => `
      <button type="button" role="tab" class="evidence-tab ${index === 0 ? 'active' : ''}" id="evidence-tab-${esc(section.id)}" aria-controls="evidence-panel-${esc(section.id)}" aria-selected="${index === 0 ? 'true' : 'false'}" tabindex="${index === 0 ? '0' : '-1'}" data-evidence-tab="${esc(section.id)}">
        <span class="evidence-tab-title">${esc(section.title)}</span>
        <span class="evidence-tab-status status-dot-inline ${esc(statusClass(section.status))}" aria-label="Status ${esc(section.status)}"></span>
      </button>
    `).join('');
    const panels = sections.map(renderEvidenceSection).join('');
    return `
      <section class="panel evidence-explorer" aria-labelledby="evidence-title">
        <div class="section-head">
          <div>
            <p class="eyebrow">Step 5 · Explore findings</p>
            <h2 id="evidence-title">Evidence explorer</h2>
          </div>
          <span class="demo-tag">${esc(sections.length)} signal groups</span>
        </div>
        <p class="section-note">Each section shows the actual backend result, status, evidence, limitations, and a manual-review action. PASS, WARNING, FAILED, UNAVAILABLE, UNKNOWN, and INCONCLUSIVE have separate meanings.</p>
        <div class="evidence-layout">
          <div class="evidence-tabs" role="tablist" aria-label="Evidence sections" aria-orientation="vertical">
            ${tabs}
          </div>
          <div class="evidence-panels">
            ${panels}
          </div>
        </div>
      </section>
    `;
  };

  const initEvidenceTabs = () => {
    const tablist = results.querySelector('.evidence-tabs');
    if (!tablist) return;
    const tabs = Array.from(tablist.querySelectorAll('[role="tab"]'));
    const activate = (tab) => {
      tabs.forEach((item) => {
        const selected = item === tab;
        item.classList.toggle('active', selected);
        item.setAttribute('aria-selected', selected ? 'true' : 'false');
        item.tabIndex = selected ? 0 : -1;
        const panel = results.querySelector(`#${item.getAttribute('aria-controls')}`);
        if (panel) panel.hidden = !selected;
      });
    };
    tabs.forEach((tab) => {
      tab.addEventListener('click', () => activate(tab));
      tab.addEventListener('keydown', (event) => {
        const keys = ['ArrowDown', 'ArrowRight', 'ArrowUp', 'ArrowLeft', 'Home', 'End'];
        if (!keys.includes(event.key)) return;
        event.preventDefault();
        let index = tabs.indexOf(tab);
        if (event.key === 'ArrowDown' || event.key === 'ArrowRight') index = (index + 1) % tabs.length;
        else if (event.key === 'ArrowUp' || event.key === 'ArrowLeft') index = (index - 1 + tabs.length) % tabs.length;
        else if (event.key === 'Home') index = 0;
        else if (event.key === 'End') index = tabs.length - 1;
        activate(tabs[index]);
        tabs[index].focus();
      });
    });
  };

  const viewerLayerLabel = (layer) => {
    if (layer === 'original') return 'Original document';
    if (layer === 'processed') return 'Enhanced document';
    return 'ELA / tampering heatmap';
  };

  const getViewerRegions = () => {
    const tampering = state.result && state.result.tampering;
    const regions = tampering && Array.isArray(tampering.suspicious_regions)
      ? tampering.suspicious_regions.filter(isValidRegion)
      : [];
    return regions;
  };

  const viewerHtml = (data) => {
    const images = data.images || {};
    const available = {
      original: Boolean(imageRoute(images.original)),
      processed: Boolean(imageRoute(images.processed)),
      heatmap: Boolean(imageRoute(images.heatmap)),
    };
    const initialLayer = available.processed ? 'processed' : (available.original ? 'original' : 'heatmap');
    const layerButton = (layer) => `
      <button type="button" class="segmented-btn ${initialLayer === layer ? 'active' : ''}" data-viewer-layer="${layer}" aria-pressed="${initialLayer === layer ? 'true' : 'false'}" ${available[layer] ? '' : 'disabled'}>
        ${esc(viewerLayerLabel(layer))}
      </button>
    `;
    const regions = getViewerRegions();
    const regionButtons = regions.map((region) => `
      <button type="button" class="region-chip" data-region-rank="${esc(region.rank ?? '')}">
        <span class="region-rank">#${esc(region.rank ?? '?')}</span>
        <span>${esc(region.x)}, ${esc(region.y)} · ${esc(region.width)} × ${esc(region.height)} px</span>
        <span class="region-strength">${esc(formatPercentSafe(region.strength))}</span>
      </button>
    `).join('');
    return `
      <section class="panel viewer-panel" aria-labelledby="viewer-title">
        <div class="section-head">
          <div>
            <p class="eyebrow">Forensic image workspace</p>
            <h2 id="viewer-title">Inspect the images and evidence regions</h2>
          </div>
          <span class="mode-tag" id="viewer-layer-label">${esc(viewerLayerLabel(initialLayer))}</span>
        </div>
        <div class="viewer-toolbar">
          <div class="segmented" role="group" aria-label="Image layer">
            ${layerButton('original')}
            ${layerButton('processed')}
            ${layerButton('heatmap')}
          </div>
          <div class="viewer-toggles">
            <label class="check-control">
              <input type="checkbox" id="viewer-compare">
              <span>Side-by-side</span>
            </label>
            <label class="check-control">
              <input type="checkbox" id="viewer-overlay" checked>
              <span>Suspicious regions</span>
            </label>
          </div>
          <div class="zoom-controls" role="group" aria-label="Zoom controls">
            <button type="button" class="ghost-btn icon-btn" id="viewer-zoom-out" aria-label="Zoom out">−</button>
            <span id="viewer-zoom-label" aria-live="polite">100%</span>
            <button type="button" class="ghost-btn icon-btn" id="viewer-zoom-in" aria-label="Zoom in">+</button>
            <button type="button" class="ghost-btn" id="viewer-reset">Reset</button>
          </div>
        </div>
        <div class="viewer-stage" id="viewer-stage" tabindex="0" aria-label="Forensic image viewer. Drag to pan when zoomed. Use plus and minus to zoom, zero to reset, and arrow keys to pan.">
          <div class="viewer-pane" id="viewer-pane-primary">
            <div class="viewer-image-frame" id="viewer-frame-primary">
              <img id="viewer-primary-img" alt="Selected forensic image">
              <div class="region-layer" id="viewer-primary-regions"></div>
            </div>
          </div>
          <div class="viewer-pane" id="viewer-pane-compare" hidden>
            <div class="viewer-image-frame" id="viewer-frame-compare">
              <img id="viewer-compare-img" alt="Comparison forensic image">
              <div class="region-layer" id="viewer-compare-regions"></div>
            </div>
          </div>
          <div class="viewer-empty" id="viewer-empty" hidden>No forensic image is available from the backend for this result.</div>
        </div>
        <div class="viewer-meta">
          <div id="viewer-layer-info" class="viewer-layer-info">Select an image layer to inspect it.</div>
          <div class="region-buttons" id="region-buttons" aria-label="Suspicious regions">
            ${regionButtons || '<span class="muted-text">No localized suspicious regions were returned by the backend.</span>'}
          </div>
        </div>
        <p class="viewer-note">Overlay boxes use only coordinates returned by the backend. Region coordinates refer to the enhanced image and are scaled to the original image when its dimensions differ. The compression overlay is a heuristic cue, not proof of manipulation.</p>
      </section>
    `;
  };

  function formatPercentSafe(value) {
    if (value === null || value === undefined) return 'N/A';
    return formatPercent(value);
  }

  const initViewer = (data) => {
    const images = data.images || {};
    const available = {
      original: imageRoute(images.original),
      processed: imageRoute(images.processed),
      heatmap: imageRoute(images.heatmap),
    };
    const initialLayer = available.processed ? 'processed' : (available.original ? 'original' : (available.heatmap ? 'heatmap' : null));
    const stage = results.querySelector('#viewer-stage');
    const primaryImg = results.querySelector('#viewer-primary-img');
    const compareImg = results.querySelector('#viewer-compare-img');
    const primaryFrame = results.querySelector('#viewer-frame-primary');
    const compareFrame = results.querySelector('#viewer-frame-compare');
    const primaryRegions = results.querySelector('#viewer-primary-regions');
    const compareRegions = results.querySelector('#viewer-compare-regions');
    const comparePane = results.querySelector('#viewer-pane-compare');
    const empty = results.querySelector('#viewer-empty');
    const layerLabel = results.querySelector('#viewer-layer-label');
    const layerInfo = results.querySelector('#viewer-layer-info');
    const zoomLabel = results.querySelector('#viewer-zoom-label');
    const overlayToggle = results.querySelector('#viewer-overlay');
    const compareToggle = results.querySelector('#viewer-compare');
    const regionButtons = results.querySelector('#region-buttons');
    const regions = getViewerRegions();

    const viewer = {
      layer: initialLayer,
      compareLayer: null,
      zoom: 1,
      panX: 0,
      panY: 0,
      compare: false,
      overlay: true,
      activeRegion: null,
      dims: {},
      refDims: null,
      dragging: false,
      dragMoved: false,
      startX: 0,
      startY: 0,
      originPanX: 0,
      originPanY: 0,
    };
    state.viewer = viewer;

    if (!initialLayer) {
      empty.hidden = false;
      results.querySelector('#viewer-pane-primary').hidden = true;
      if (stage) stage.style.display = 'grid';
      return;
    }

    const ensureDims = (kind, img) => new Promise((resolve) => {
      if (!img || !available[kind]) {
        resolve(null);
        return;
      }
      if (img.dataset.kind === kind && img.dataset.loaded === 'true' && img.naturalWidth > 0) {
        resolve({ width: img.naturalWidth, height: img.naturalHeight });
        return;
      }
      const onLoad = () => {
        img.dataset.loaded = 'true';
        const dims = { width: img.naturalWidth, height: img.naturalHeight };
        viewer.dims[kind] = dims;
        if ((kind === 'processed' || kind === 'heatmap') && !viewer.refDims && dims.width > 0) {
          viewer.refDims = dims;
        }
        resolve(dims);
      };
      const onError = () => {
        img.dataset.loaded = 'false';
        resolve(null);
      };
      img.addEventListener('load', onLoad, { once: true });
      img.addEventListener('error', onError, { once: true });
      img.dataset.kind = kind;
      img.dataset.loaded = 'false';
      img.src = available[kind];
    });

    const loadLayer = async (kind, img) => {
      if (!img || !available[kind]) return;
      const already = img.dataset.kind === kind && img.dataset.loaded === 'true';
      if (already) return;
      img.dataset.kind = kind;
      img.dataset.loaded = 'false';
      img.src = available[kind];
      await ensureDimsAfterSet(kind, img);
    };

    const ensureDimsAfterSet = (kind, img) => new Promise((resolve) => {
      if (!img) { resolve(null); return; }
      if (img.complete && img.naturalWidth > 0) {
        img.dataset.loaded = 'true';
        if (img === primaryImg && empty) empty.hidden = true;
        viewer.dims[kind] = { width: img.naturalWidth, height: img.naturalHeight };
        if ((kind === 'processed' || kind === 'heatmap') && !viewer.refDims) {
          viewer.refDims = viewer.dims[kind];
        }
        resolve(viewer.dims[kind]);
        return;
      }
      const onLoad = () => {
        img.dataset.loaded = 'true';
        if (img === primaryImg && empty) empty.hidden = true;
        viewer.dims[kind] = { width: img.naturalWidth, height: img.naturalHeight };
        if ((kind === 'processed' || kind === 'heatmap') && !viewer.refDims) {
          viewer.refDims = viewer.dims[kind];
        }
        resolve(viewer.dims[kind]);
      };
      const onError = () => {
        img.dataset.loaded = 'false';
        if (img === primaryImg && empty) empty.hidden = false;
        resolve(null);
      };
      img.addEventListener('load', onLoad, { once: true });
      img.addEventListener('error', onError, { once: true });
    });

    const applyTransform = () => {
      const transform = `translate(${viewer.panX}px, ${viewer.panY}px) scale(${viewer.zoom})`;
      [primaryFrame, compareFrame].forEach((frame) => {
        if (frame) frame.style.transform = transform;
      });
      if (zoomLabel) zoomLabel.textContent = `${Math.round(viewer.zoom * 100)}%`;
    };

    const clampPan = () => {
      const stageWidth = stage ? stage.clientWidth : 0;
      const stageHeight = stage ? stage.clientHeight : 0;
      const maxX = Math.max(0, stageWidth * (viewer.zoom - 1) / 2);
      const maxY = Math.max(0, stageHeight * (viewer.zoom - 1) / 2);
      viewer.panX = Math.min(maxX, Math.max(-maxX, viewer.panX));
      viewer.panY = Math.min(maxY, Math.max(-maxY, viewer.panY));
    };

    const setZoom = (nextZoom, anchor = 0.5) => {
      const clamped = Math.min(5, Math.max(1, nextZoom));
      if (clamped === 1) {
        viewer.panX = 0;
        viewer.panY = 0;
      } else {
        const ratio = clamped / viewer.zoom;
        viewer.panX *= ratio;
        viewer.panY *= ratio;
      }
      viewer.zoom = clamped;
      clampPan();
      applyTransform();
    };

    const renderRegionLayer = (container, kind, img) => {
      if (!container) return;
      clearChildren(container);
      if (!viewer.overlay || regions.length === 0 || !viewer.refDims) return;
      const targetDims = viewer.dims[kind] || (img && img.naturalWidth > 0
        ? { width: img.naturalWidth, height: img.naturalHeight }
        : null);
      if (!targetDims) return;
      regions.forEach((region) => {
        const mapped = mapRegionToImage(
          region,
          viewer.refDims.width,
          viewer.refDims.height,
          targetDims.width,
          targetDims.height
        );
        if (!mapped) return;
        const box = document.createElement('div');
        box.className = 'region-box';
        box.dataset.regionRank = String(region.rank ?? '');
        box.style.left = `${mapped.leftPct}%`;
        box.style.top = `${mapped.topPct}%`;
        box.style.width = `${mapped.widthPct}%`;
        box.style.height = `${mapped.heightPct}%`;
        box.title = `Region #${region.rank}: x ${region.x}, y ${region.y}, ${region.width} x ${region.height} px`;
        if (viewer.activeRegion !== null && String(viewer.activeRegion) === String(region.rank)) {
          box.classList.add('is-active');
        }
        const label = document.createElement('span');
        label.textContent = String(region.rank ?? '?');
        box.appendChild(label);
        box.addEventListener('click', (event) => {
          event.stopPropagation();
          viewer.activeRegion = region.rank;
          syncActiveRegion();
        });
        container.appendChild(box);
      });
    };

    const syncActiveRegion = () => {
      results.querySelectorAll('.region-box').forEach((box) => {
        box.classList.toggle('is-active', viewer.activeRegion !== null && box.dataset.regionRank === String(viewer.activeRegion));
      });
      results.querySelectorAll('.region-chip').forEach((chip) => {
        chip.classList.toggle('active', viewer.activeRegion !== null && chip.dataset.regionRank === String(viewer.activeRegion));
      });
      if (viewer.activeRegion !== null) {
        const region = regions.find((item) => String(item.rank) === String(viewer.activeRegion));
        if (region) {
          layerInfo.textContent = `Region #${region.rank} selected · x ${region.x}, y ${region.y} · ${region.width} × ${region.height} px · heuristic strength ${formatPercentSafe(region.strength)}`;
        }
      }
    };

    const updateLayerInfo = () => {
      const kind = viewer.layer;
      const dims = viewer.dims[kind];
      const count = regions.length;
      const dimsText = dims ? `${dims.width} × ${dims.height} px` : 'dimensions loading';
      layerInfo.textContent = `${viewerLayerLabel(kind)} · ${dimsText} · ${count} backend region(s) available. Zoom with mouse wheel, + / −, or the controls. Drag to pan when zoomed.`;
    };

    const updateViewer = async (resetView = false) => {
      if (!viewer.layer) return;
      if (resetView) {
        viewer.zoom = 1;
        viewer.panX = 0;
        viewer.panY = 0;
        viewer.activeRegion = null;
      }
      results.querySelectorAll('.segmented-btn').forEach((button) => {
        const selected = button.dataset.viewerLayer === viewer.layer;
        button.classList.toggle('active', selected);
        button.setAttribute('aria-pressed', selected ? 'true' : 'false');
      });
      if (layerLabel) layerLabel.textContent = viewerLayerLabel(viewer.layer);
      primaryImg.alt = `${viewerLayerLabel(viewer.layer)} preview`;
      const primaryPromise = loadLayer(viewer.layer, primaryImg);

      if (viewer.compare && available.original) {
        let compareKind = viewer.layer === 'original'
          ? (available.processed ? 'processed' : (available.heatmap ? 'heatmap' : 'original'))
          : 'original';
        if (!available[compareKind]) compareKind = viewer.layer === 'original' ? 'heatmap' : 'original';
        viewer.compareLayer = compareKind;
        comparePane.hidden = false;
        compareImg.alt = `${viewerLayerLabel(compareKind)} comparison preview`;
        const comparePromise = loadLayer(compareKind, compareImg);
        await Promise.all([primaryPromise, comparePromise]);
      } else {
        viewer.compareLayer = null;
        comparePane.hidden = true;
        await primaryPromise;
      }

      const primaryDims = viewer.dims[viewer.layer];
      if (primaryDims) {
        const aspect = `${primaryDims.width} / ${primaryDims.height}`;
        primaryFrame.style.aspectRatio = aspect;
        if (viewer.compareLayer && viewer.dims[viewer.compareLayer]) {
          const c = viewer.dims[viewer.compareLayer];
          compareFrame.style.aspectRatio = `${c.width} / ${c.height}`;
        }
      }

      // Fallback reference dimensions: only when the available layer itself
      // came from the enhanced pipeline. Without processed/heatmap dimensions
      // the backend coordinates cannot be mapped safely.
      if (!viewer.refDims) {
        if (viewer.dims.processed) viewer.refDims = viewer.dims.processed;
        else if (viewer.dims.heatmap) viewer.refDims = viewer.dims.heatmap;
        else if (viewer.dims.original && !available.processed && !available.heatmap) viewer.refDims = viewer.dims.original;
      }

      renderRegionLayer(primaryRegions, viewer.layer, primaryImg);
      if (viewer.compareLayer) renderRegionLayer(compareRegions, viewer.compareLayer, compareImg);
      applyTransform();
      updateLayerInfo();
      syncActiveRegion();
    };

    // Initial load
    updateViewer(true);

    results.querySelectorAll('.segmented-btn').forEach((button) => {
      button.addEventListener('click', () => {
        if (!available[button.dataset.viewerLayer]) return;
        viewer.layer = button.dataset.viewerLayer;
        updateViewer(true);
      });
    });

    overlayToggle?.addEventListener('change', () => {
      viewer.overlay = overlayToggle.checked;
      renderRegionLayer(primaryRegions, viewer.layer, primaryImg);
      if (viewer.compareLayer) renderRegionLayer(compareRegions, viewer.compareLayer, compareImg);
      syncActiveRegion();
    });

    compareToggle?.addEventListener('change', () => {
      viewer.compare = compareToggle.checked;
      updateViewer(false);
    });

    results.querySelector('#viewer-zoom-in')?.addEventListener('click', () => setZoom(viewer.zoom + 0.25));
    results.querySelector('#viewer-zoom-out')?.addEventListener('click', () => setZoom(viewer.zoom - 0.25));
    results.querySelector('#viewer-reset')?.addEventListener('click', () => {
      viewer.zoom = 1;
      viewer.panX = 0;
      viewer.panY = 0;
      applyTransform();
    });
    regionButtons?.addEventListener('click', (event) => {
      const chip = event.target.closest('.region-chip');
      if (!chip) return;
      viewer.activeRegion = chip.dataset.regionRank || null;
      syncActiveRegion();
      stage?.focus({ preventScroll: true });
    });

    if (stage) {
      stage.addEventListener('wheel', (event) => {
        event.preventDefault();
        const direction = event.deltaY < 0 ? 1 : -1;
        setZoom(viewer.zoom + direction * 0.2);
      }, { passive: false });

      stage.addEventListener('pointerdown', (event) => {
        if (viewer.zoom <= 1 || event.button !== 0) return;
        if (event.target.closest('.region-box')) return;
        viewer.dragging = true;
        viewer.dragMoved = false;
        viewer.startX = event.clientX;
        viewer.startY = event.clientY;
        viewer.originPanX = viewer.panX;
        viewer.originPanY = viewer.panY;
        stage.setPointerCapture?.(event.pointerId);
      });
      stage.addEventListener('pointermove', (event) => {
        if (!viewer.dragging) return;
        const dx = event.clientX - viewer.startX;
        const dy = event.clientY - viewer.startY;
        if (Math.abs(dx) > 2 || Math.abs(dy) > 2) viewer.dragMoved = true;
        viewer.panX = viewer.originPanX + dx;
        viewer.panY = viewer.originPanY + dy;
        clampPan();
        applyTransform();
      });
      const endDrag = (event) => {
        viewer.dragging = false;
        if (stage.hasPointerCapture?.(event.pointerId)) {
          stage.releasePointerCapture(event.pointerId);
        }
      };
      stage.addEventListener('pointerup', endDrag);
      stage.addEventListener('pointercancel', endDrag);
      stage.addEventListener('keydown', (event) => {
        const step = 30;
        if (event.key === '+' || event.key === '=') {
          event.preventDefault();
          setZoom(viewer.zoom + 0.25);
        } else if (event.key === '-' || event.key === '_') {
          event.preventDefault();
          setZoom(viewer.zoom - 0.25);
        } else if (event.key === '0') {
          event.preventDefault();
          viewer.zoom = 1;
          viewer.panX = 0;
          viewer.panY = 0;
          applyTransform();
        } else if (event.key === 'ArrowLeft') {
          event.preventDefault();
          viewer.panX += step;
          clampPan();
          applyTransform();
        } else if (event.key === 'ArrowRight') {
          event.preventDefault();
          viewer.panX -= step;
          clampPan();
          applyTransform();
        } else if (event.key === 'ArrowUp') {
          event.preventDefault();
          viewer.panY += step;
          clampPan();
          applyTransform();
        } else if (event.key === 'ArrowDown') {
          event.preventDefault();
          viewer.panY -= step;
          clampPan();
          applyTransform();
        }
      });
    }

    // If the primary image fails to load, show the explicit empty state.
    primaryImg.addEventListener('error', () => {
      empty.hidden = false;
    }, { once: true });
  };

  const VERDICT_META = {
    VERIFIED: {
      label: 'VERIFIED',
      headline: 'No anomaly found by the requested checks',
      description: 'All requested checks completed and none found a problem. This is a screening outcome, not a legal guarantee of authenticity.',
    },
    FLAGGED: {
      label: 'FLAGGED',
      headline: 'Suspicious evidence found',
      description: 'One or more checks found evidence that needs manual investigation.',
    },
    UNKNOWN: {
      label: 'UNKNOWN',
      headline: 'Inconclusive result',
      description: 'At least one requested check did not complete or returned a warning. Missing checks are not passes.',
    },
    MODEL_UNAVAILABLE: {
      label: 'MODEL UNAVAILABLE',
      headline: 'Requested models did not run',
      description: 'The verification models were not available. No check was treated as a pass.',
    },
  };

  const resolveVerdict = (data) => {
    const raw = String((data && data.verdict) || '').trim().toUpperCase().replace(/\s+/g, '_');
    if (VERDICT_META[raw]) return { key: raw, ...VERDICT_META[raw] };
    const risk = String(data && data.screening_risk || 'UNKNOWN').toUpperCase();
    const tamper = String(data && data.tampering && data.tampering.prediction || '').toUpperCase();
    const identity = String(data && data.face_match && (data.face_match.prediction || data.face_match.decision) || '').toUpperCase();
    const deepfake = String(data && data.deepfake && data.deepfake.prediction || '').toUpperCase();
    const validation = String(data && data.validation && data.validation.status || '').toUpperCase();
    let key = 'UNKNOWN';
    if (
      risk === 'HIGH' ||
      tamper === 'TAMPERED' ||
      identity === 'MISMATCH' ||
      identity === 'IMPERSONATION' ||
      deepfake === 'SUSPICIOUS' ||
      validation === 'FAIL'
    ) {
      key = 'FLAGGED';
    }
    return { key, ...VERDICT_META[key] };
  };

  const signalCardsHtml = (data) => {
    const upper = (value) => String(value || '').trim().toUpperCase();
    const breakdown = data.evidence_breakdown || {};
    const cards = [];

    const ocr = data.ocr || {};
    const ocrStatus = String(ocr.status || '').toLowerCase();
    const fieldCount = ocr.fields && typeof ocr.fields === 'object' ? Object.keys(ocr.fields).length : 0;
    const ocrOk = ocrStatus === 'ok';
    cards.push({
      title: 'Document text (OCR)',
      tone: ocrOk ? (ocr.average_confidence !== null && ocr.average_confidence !== undefined && Number(ocr.average_confidence) < 0.6 ? 'review' : 'clear') : (ocrStatus === 'no_text_detected' ? 'unknown' : 'unavailable'),
      badge: ocrOk ? (fieldCount ? 'TEXT EXTRACTED' : 'TEXT FOUND') : (ocrStatus === 'no_text_detected' ? 'NO TEXT' : 'UNAVAILABLE'),
      summary: ocrOk
        ? `${fieldCount} field(s) read from the document${ocr.average_confidence !== null && ocr.average_confidence !== undefined ? ` · mean token confidence ${formatPercent(ocr.average_confidence)}` : ''}`
        : (ocr.warning || 'OCR did not run on this image.'),
      detail: ocrOk
        ? [ocr.engine ? `Engine: ${ocr.engine}` : null, ocr.orientation_degrees ? `Auto-rotated ${ocr.orientation_degrees}°` : null, ocr.low_light_enhanced ? 'Low-light retry used' : null].filter(Boolean).join(' · ')
        : null,
      limits: 'OCR can misread characters. Confidence is an OCR score, not proof that a value is correct.',
    });

    const tampering = data.tampering || {};
    const tamperPred = upper(tampering.prediction);
    const regions = Array.isArray(tampering.suspicious_regions) ? tampering.suspicious_regions : [];
    const indicators = tampering.indicators || {};
    const metadata = tampering.metadata || {};
    const metadataFlags = Array.isArray(metadata.flags) ? metadata.flags : [];
    let tamperTone = 'unknown';
    let tamperBadge = tamperPred || 'UNKNOWN';
    if (tamperPred === 'TAMPERED') { tamperTone = 'flagged'; tamperBadge = 'FLAGGED'; }
    else if (tamperPred === 'REAL') { tamperTone = 'clear'; tamperBadge = 'NO ANOMALY'; }
    else if (tamperPred.includes('UNAVAILABLE')) { tamperTone = 'unavailable'; tamperBadge = 'MODEL UNAVAILABLE'; }
    cards.push({
      title: 'Document image tampering',
      tone: tamperTone,
      badge: tamperBadge,
      summary: tamperPred === 'TAMPERED'
        ? `${regions.length} suspicious region(s) highlighted on the evidence image`
        : (tamperPred === 'REAL' ? 'No strong compression or tone patch cue found' : (tampering.note || 'Tampering analysis did not complete.')),
      detail: [
        tampering.mode ? `Method: ${tampering.mode}` : null,
        indicators.tone_anomalies !== undefined ? `Tone anomalies: ${indicators.tone_anomalies}` : null,
        metadataFlags.length ? `Metadata flags: ${metadataFlags.join(', ').replace(/_/g, ' ')}` : null,
      ].filter(Boolean).join(' · ') || null,
      limits: breakdown.tampering?.limitations || 'Compression and background-tone cues are heuristics, not proof of manipulation.',
    });

    const face = data.face_match;
    if (!face) {
      cards.push({
        title: 'Face identity comparison',
        tone: 'neutral',
        badge: 'NOT REQUESTED',
        summary: 'No reference face was supplied, or this scan mode skips identity matching.',
        detail: null,
        limits: 'A single photograph cannot verify identity. A 1:1 comparison needs two images and human review.',
      });
    } else {
      const facePred = upper(face.prediction || face.decision);
      const faceStatus = upper(face.status);
      let faceTone = 'unknown';
      let faceBadge = facePred || faceStatus || 'UNKNOWN';
      if (facePred === 'MATCH') { faceTone = 'clear'; faceBadge = 'MATCH'; }
      else if (facePred === 'MISMATCH' || facePred === 'IMPERSONATION') { faceTone = 'flagged'; faceBadge = 'MISMATCH'; }
      else if (faceStatus === 'MODEL_UNAVAILABLE' || facePred === 'MODEL UNAVAILABLE') { faceTone = 'unavailable'; faceBadge = 'MODEL UNAVAILABLE'; }
      else if (faceStatus === 'NO_FACE_DETECTED' || faceStatus === 'MULTIPLE_FACES_DETECTED') { faceTone = 'unknown'; faceBadge = faceStatus.replace(/_/g, ' '); }
      else if (faceStatus === 'LOW_QUALITY_FACE') { faceTone = 'unknown'; faceBadge = 'LOW QUALITY FACE'; }
      const cosine = Number(face.cosine_similarity);
      cards.push({
        title: 'Face identity comparison',
        tone: faceTone,
        badge: faceBadge,
        summary: face.explanation || face.note || 'Face comparison result.',
        detail: Number.isFinite(cosine)
          ? `Similarity score ${cosine.toFixed(3)} · threshold ${Number(face.classification_threshold || 0).toFixed(2)} · document faces ${face.document_face_count ?? '—'} · reference faces ${face.selfie_face_count ?? '—'}`
          : (face.note || null),
        limits: `Similarity is not proof of identity. ${face.model_version ? `Model: ${face.model_version}.` : ''}`,
      });
    }

    const deepfake = data.deepfake || {};
    const dfPred = upper(deepfake.prediction);
    const dfStatus = upper(deepfake.status);
    let dfTone = 'unknown';
    let dfBadge = dfPred || dfStatus || 'NOT CHECKED';
    if (dfStatus === 'NOT_CHECKED' || dfPred === 'NOT CHECKED') { dfTone = 'neutral'; dfBadge = 'NOT REQUESTED'; }
    else if (dfPred === 'CLEAR' || dfPred === 'REAL' || dfPred === 'REAL-LIKE') { dfTone = 'clear'; }
    else if (dfPred.includes('SUSPICIOUS') || dfPred.includes('MANIPULATED') || dfPred.includes('DEEPFAKE') || dfPred.includes('SYNTHETIC')) { dfTone = 'flagged'; dfBadge = 'FLAGGED'; }
    else if (dfPred === 'MODEL UNAVAILABLE' || dfStatus === 'FACE_DETECTOR_ERROR' || dfStatus === 'MODEL_UNAVAILABLE' || dfStatus === 'INVALID_IMAGE') { dfTone = 'unavailable'; dfBadge = 'MODEL UNAVAILABLE'; }
    else if (dfStatus === 'NO_FACE_DETECTED' || dfPred === 'NO FACE DETECTED') { dfTone = 'unknown'; dfBadge = 'NO FACE DETECTED'; }
    cards.push({
      title: 'Face manipulation (deepfake)',
      tone: dfTone,
      badge: dfBadge,
      summary: deepfake.note || (dfTone === 'unavailable' ? 'No deepfake model is installed. This is not a deepfake finding and not a pass.' : (dfPred || 'No face-authenticity result was returned.')),
      detail: deepfake.face_count !== undefined && deepfake.face_count !== null ? `Faces in analysed image: ${deepfake.face_count}` : null,
      limits: 'Face manipulation is a different problem from document tampering. No verdict is made without a working model.',
    });

    const validation = data.validation || {};
    const valStatus = upper(validation.status);
    const checks = Array.isArray(validation.checks) ? validation.checks : [];
    const valCounts = (status) => checks.filter((check) => upper(check.status) === status).length;
    cards.push({
      title: 'Field and MRZ validation',
      tone: valStatus === 'FAIL' ? 'flagged' : (valStatus === 'PASS' ? 'clear' : (valStatus ? 'review' : 'unavailable')),
      badge: valStatus === 'FAIL' ? 'FLAGGED' : (valStatus === 'PASS' ? 'CLEAR' : (valStatus === 'WARNING' ? 'REVIEW' : 'UNAVAILABLE')),
      summary: checks.length
        ? `${valCounts('PASS')} passed · ${valCounts('WARNING')} warning · ${valCounts('FAIL')} failed rule(s)`
        : (validation.reasons?.[0] || 'No rule results were returned.'),
      detail: Array.isArray(validation.reasons) && validation.reasons.length ? validation.reasons.slice(0, 2).join(' ') : null,
      limits: breakdown.validation?.limitations || 'Rule checks test extracted values and MRZ consistency. OCR misreads can cause false warnings.',
    });

    return cards.map((card) => `
      <article class="signal-card signal-${esc(card.tone)}">
        <div class="signal-card-head">
          <span class="signal-card-title">${esc(card.title)}</span>
          <span class="signal-outcome outcome-${esc(card.tone)}">${esc(card.badge)}</span>
        </div>
        <p class="signal-card-summary">${esc(card.summary)}</p>
        ${card.detail ? `<p class="signal-card-detail">${esc(card.detail)}</p>` : ''}
        <p class="signal-card-limits">${esc(card.limits)}</p>
      </article>
    `).join('');
  };

  const reportSectionHtml = (data) => {
    const riskLevel = String(data.screening_risk || 'UNKNOWN').toUpperCase();
    const risk = data.risk_assessment || {};
    const scanMode = SCAN_MODES[normalizeScanMode(data.scan_mode)] || SCAN_MODES.full;
    const reportVerdict = resolveVerdict(data);
    return `
      <section class="panel report-panel" id="report-panel" aria-labelledby="report-title" tabindex="-1">
        <div class="section-head">
          <div>
            <p class="eyebrow">Step 6 · Investigation report</p>
            <h2 id="report-title">Prepare the investigator report</h2>
          </div>
          <span class="mode-tag">Backend generated</span>
        </div>
        <div class="report-grid">
          <div class="report-preview">
            <div class="report-row"><span>Screening ID</span><code>${esc(data.id)}</code></div>
            <div class="report-row"><span>Timestamp</span><span>${esc(data.created_at ? formatTimestamp(data.created_at) : 'Stored with the result')}</span></div>
            <div class="report-row"><span>Runtime mode</span><span>${esc(defaultText(data.mode, 'Unknown'))}</span></div>
            <div class="report-row"><span>Scan mode</span><span>${esc(scanMode.label)}</span></div>
            <div class="report-row"><span>Outcome</span><span><strong>${esc(reportVerdict.label)}</strong></span></div>
            <div class="report-row"><span>Risk</span><span>${riskBadgeHtml(riskLevel)} ${esc(data.risk_score ?? 0)}/100</span></div>
            <div class="report-row"><span>Manual review</span><span>${data.requires_manual_review === true ? 'Required' : (data.requires_manual_review === false ? 'Not flagged' : 'Not reported')}</span></div>
            <div class="report-row broad"><span>Recommended action</span><strong>${esc(data.recommended_action || data.evidence_breakdown?.recommended_action || 'Manual investigator review is recommended.')}</strong></div>
            <div class="report-disclaimer">
              <strong>Human-review disclaimer:</strong>
              ${esc(data.disclaimer || 'Research prototype. Not government verification or definitive proof of fraud.')}
            </div>
            <div class="report-note">
              PDF and JSON reports include the screening ID, timestamp, runtime mode, risk assessment, individual checks, evidence summary, available forensic images, recommended action, limitations, and the human-review disclaimer. Report data comes from the stored backend result only.
            </div>
          </div>
          <div class="report-actions">
            <button type="button" class="primary-btn" id="download-json-btn" aria-label="Download screening report as JSON">Download JSON report</button>
            <button type="button" class="secondary-btn" id="download-pdf-btn" aria-label="Download screening report as PDF">Download PDF report</button>
            <div id="report-message" class="form-message" role="status" hidden></div>
            <p class="report-note">The backend must be reachable to generate reports. Cloudflare Pages serves only the static frontend; the FastAPI service needs its own deployment or proxy.</p>
            <button type="button" class="ghost-btn" id="new-screen-btn">Start a new screening</button>
          </div>
        </div>
      </section>
    `;
  };

  function renderResults(data, meta = {}) {
    state.result = data;
    state.resultMeta = meta;
    const riskLevel = String(data.screening_risk || 'UNKNOWN').toUpperCase();
    const riskScore = data.risk_score ?? 0;
    const scanMode = SCAN_MODES[normalizeScanMode(data.scan_mode)] || SCAN_MODES.full;
    const sections = deriveEvidence(data);
    state.evidence = sections;
    const riskStatus = combineEvidenceStatuses([
      riskLevel === 'HIGH' ? 'FAILED' : riskLevel === 'MEDIUM' ? 'WARNING' : riskLevel === 'LOW' ? 'PASS' : 'UNKNOWN',
      deriveEvidence(data).find((section) => section.id === 'overall')?.status || 'UNKNOWN',
    ]);

    const historyNote = meta.fromHistory
      ? '<div class="inline-note">Loaded from screening history. The image quality pre-check was not re-run in this session; evidence comes from the saved backend result.</div>'
      : (data.mode === 'DEMO'
        ? '<div class="inline-note">Runtime mode is DEMO. Individual signals state whether they are heuristics or model outputs. Missing models are shown as unavailable.</div>'
        : '<div class="inline-note">Runtime mode is AI MODEL. Check each signal block for its model status and limitations.</div>');
    const faceQualityNotice = data.face_match && String(data.face_match.status || '').toUpperCase() === 'LOW_QUALITY_FACE'
      ? '<div class="inline-note warning-note">Face quality too low for reliable identity matching. Identity was not treated as MATCH or MISMATCH. Request a clearer reference face or complete manual review.</div>'
      : '';

    results.innerHTML = `
      <div class="result-shell">
        <section class="panel result-header" aria-labelledby="result-title">
          <div class="result-header-top">
            <div>
              <p class="eyebrow">Screening outcome</p>
              <h2 id="result-title" tabindex="-1">Investigator assessment</h2>
              <div class="result-id-line">
                <span>Screening ID</span>
                <code>${esc(data.id)}</code>
                <span>·</span>
                <span>${esc(data.created_at ? formatTimestamp(data.created_at) : 'Timestamp not stored in old result')}</span>
              </div>
            </div>
            <div class="result-header-actions">
              <button class="ghost-btn" id="open-report-btn" type="button">Go to report</button>
              <button class="ghost-btn" id="new-screen-btn-top" type="button">New screening</button>
            </div>
          </div>

          ${(() => { const verdict = resolveVerdict(data); return `
          <div class="verdict-banner verdict-${esc(verdict.key.toLowerCase())}">
            <div class="verdict-badge">
              <span class="verdict-dot" aria-hidden="true"></span>
              <span>${esc(verdict.label)}</span>
            </div>
            <div class="verdict-copy">
              <p class="verdict-headline">${esc(verdict.headline)}</p>
              <p class="verdict-description">${esc(data.verdict_explanation || verdict.description)}</p>
              <div class="verdict-meta">
                ${riskBadgeHtml(riskLevel)}
                <span class="mode-tag">${esc(defaultText(data.mode, 'Unknown'))} mode</span>
                <span class="mode-tag">${esc(scanMode.label)}</span>
                <span class="mode-tag">${data.requires_manual_review === true ? 'Manual review required' : (data.requires_manual_review === false ? 'Manual review not flagged' : 'Manual review not reported')}</span>
              </div>
            </div>
            <div class="verdict-score">
              <div class="score-value" role="img" aria-label="${esc(riskScore)} out of 100 screening risk score">${esc(riskScore)}<span aria-hidden="true">/100</span></div>
              <div class="score-caption">screening risk score</div>
              <div class="score-level">${esc(riskLevel)} risk</div>
            </div>
          </div>
          <p class="verdict-legend">VERIFIED means all requested checks completed with no anomaly. FLAGGED means a check found suspicious evidence. UNKNOWN means a requested check did not complete. MODEL UNAVAILABLE means the requested models did not run. None of these is a legal authenticity verdict.</p>
          <div class="signal-grid" aria-label="Check summary">${signalCardsHtml(data)}</div>`; })()}

          ${historyNote}
          ${faceQualityNotice}

          <div class="summary-block">
            <div class="summary-heading">Why this result was reached</div>
            <p>${esc(data.summary_explanation || data.evidence_breakdown?.summary_explanation || 'No summary explanation was provided by the backend.')}</p>
            <p class="summary-disclaimer">${esc(data.disclaimer || 'Research prototype. Results are screening cues, not government verification or proof of fraud.')}</p>
          </div>

          <div class="action-strip">
            <div>
              <div class="subtle-label">Recommended action</div>
              <strong>${esc(data.recommended_action || data.evidence_breakdown?.recommended_action || 'Manual investigator review is recommended.')}</strong>
            </div>
            <button class="primary-btn" id="continue-to-report-btn" type="button">Continue to report <span class="btn-arrow" aria-hidden="true">→</span></button>
          </div>
        </section>

        ${renderEvidenceExplorer(sections)}
        ${viewerHtml(data)}
        ${reportSectionHtml(data)}
      </div>
    `;
    results.hidden = false;
    if (srStatus) srStatus.textContent = `Screening complete. ${riskLevel} screening risk. ${meta.fromHistory ? "Saved result loaded." : "New result available."}`;
    initEvidenceTabs();
    initViewer(data);
    results.querySelector('#result-title')?.focus();

    const resetAndGo = () => resetAll();
    document.querySelector('#new-screen-btn')?.addEventListener('click', resetAndGo);
    document.querySelector('#new-screen-btn-top')?.addEventListener('click', () => {
      resetAll();
      window.scrollTo({ top: 0, behavior: 'smooth' });
    });
    document.querySelector('#go-report-btn')?.addEventListener('click', () => goToStep(6));
    document.querySelector('#open-report-btn')?.addEventListener('click', () => goToStep(6));
    document.querySelector('#continue-to-report-btn')?.addEventListener('click', () => goToStep(6));

    document.querySelector('#download-json-btn')?.addEventListener('click', () => downloadReport('json'));
    document.querySelector('#download-pdf-btn')?.addEventListener('click', () => downloadReport('pdf'));
  }

  const downloadReport = async (format) => {
    const message = document.querySelector('#report-message');
    if (!state.result || !state.result.id) return;
    clearMessage(message);
    const buttons = [
      document.querySelector('#download-json-btn'),
      document.querySelector('#download-pdf-btn'),
    ].filter(Boolean);
    buttons.forEach((button) => { button.disabled = true; });
    try {
      const response = await fetch(
        apiUrl(API_BASE, `/api/report/${encodeURIComponent(state.result.id)}?format=${format}`),
        { headers: authHeaders() }
      );
      let raw = null;
      let pdfBuffer = null;
      if (format === 'pdf' && response.ok) {
        // PDF is binary. Do not decode it as text.
        pdfBuffer = await response.arrayBuffer();
      } else {
        raw = await response.text();
        let data = null;
        try { data = raw ? JSON.parse(raw) : null; } catch { data = null; }
        if (!response.ok) {
          throw new Error(messageForStatus(response.status, data && (data.detail || data.message)));
        }
      }
      const blob = format === 'pdf'
        ? new Blob([pdfBuffer], { type: 'application/pdf' })
        : new Blob([raw], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `prahari_report_${String(state.result.id).slice(0, 8)}.${format}`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      showMessage(message, `${format.toUpperCase()} report downloaded from the backend.`, 'success');
    } catch (error) {
      showMessage(
        message,
        (error && error.message) || 'The report could not be generated. Check the backend connection and try again.',
        'error'
      );
    } finally {
      buttons.forEach((button) => { button.disabled = false; });
    }
  };

  // -----------------------------------------------------------------------
  // Screening history
  // -----------------------------------------------------------------------

  const historyTableWrap = document.querySelector('#history-table-wrap');
  const historyMessage = document.querySelector('#history-message');
  const historyFiltersForm = document.querySelector('#history-filters');
  const historyPageInfo = document.querySelector('#history-page-info');
  const historyPrevBtn = document.querySelector('#history-prev-btn');
  const historyNextBtn = document.querySelector('#history-next-btn');

  const readHistoryFilters = () => ({
    q: document.querySelector('#history-search')?.value.trim() || '',
    risk_level: document.querySelector('#history-risk')?.value || '',
    manual_review: document.querySelector('#history-review')?.value || '',
    date_from: document.querySelector('#history-from')?.value || '',
    date_to: document.querySelector('#history-to')?.value || '',
  });

  const renderHistoryRows = (payload) => {
    state.history.items = payload.items || [];
    state.history.total = Number(payload.total) || 0;
    state.history.offset = Number(payload.offset) || 0;
    state.history.limit = Number(payload.limit) || state.history.limit;
    const items = state.history.items;

    if (historyPageInfo) {
      if (state.history.total === 0) {
        historyPageInfo.textContent = 'No records';
      } else {
        const start = state.history.offset + 1;
        const end = state.history.offset + items.length;
        historyPageInfo.textContent = `Showing ${start}–${end} of ${state.history.total}`;
      }
    }
    if (historyPrevBtn) historyPrevBtn.disabled = state.history.offset <= 0;
    if (historyNextBtn) historyNextBtn.disabled = state.history.offset + state.history.limit >= state.history.total;

    if (!historyTableWrap) return;
    if (items.length === 0) {
      const filtered = Object.values(state.history.filters).some(Boolean);
      historyTableWrap.innerHTML = `
        <div class="empty-state">
          <strong>${filtered ? 'No screening records match these filters.' : 'No screening history recorded yet.'}</strong>
          <p>${filtered ? 'Change or clear the filters, then apply them again.' : 'Run a screening through the Python backend to create a metadata-only audit record.'}</p>
        </div>
      `;
      return;
    }

    const signalCell = (label, value) => {
      const cat = historySignalStatus(value);
      const text = value ? humanizeKey(String(value).replace(/_/g, ' ')) : 'Not recorded';
      return `<span class="signal-chip status-${esc(cat.toLowerCase())}"><span class="signal-label">${esc(label)}</span><span>${esc(text)}</span></span>`;
    };

    historyTableWrap.innerHTML = `
      <div class="table-scroll">
        <table class="history-table">
          <thead>
            <tr>
              <th scope="col">Screening ID</th>
              <th scope="col">Date &amp; time (UTC)</th>
              <th scope="col">Runtime mode</th>
              <th scope="col">Risk</th>
              <th scope="col">Manual review</th>
              <th scope="col">Available signal statuses</th>
              <th scope="col">Result</th>
            </tr>
          </thead>
          <tbody>
            ${items.map((item) => `
              <tr>
                <td><code>${esc(item.result_id)}</code></td>
                <td>${esc(formatTimestamp(item.created_at))}</td>
                <td>${esc(defaultText(item.mode, 'Unknown'))}</td>
                <td>${riskBadgeHtml(item.risk_level || 'UNKNOWN')} <span class="mono">${esc(item.risk_score ?? '—')}/100</span></td>
                <td>${item.requires_manual_review === true ? '<span class="status-badge failed">Required</span>' : (item.requires_manual_review === false ? '<span class="status-badge pass">Not flagged</span>' : '<span class="status-badge unknown">Unknown</span>')}</td>
                <td>
                  <div class="signal-list">
                    ${signalCell('Tamper', item.tampering_status)}
                    ${signalCell('Identity', item.identity_status)}
                    ${signalCell('Deepfake', item.deepfake_status)}
                    ${signalCell('Validation', item.validation_status)}
                  </div>
                  ${item.error_code ? `<div class="history-error-code">Error code: <code>${esc(item.error_code)}</code></div>` : ''}
                </td>
                <td><button type="button" class="ghost-btn small-btn" data-open-result="${esc(item.result_id)}">Open result</button></td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      </div>
    `;
  };

  const loadHistory = async () => {
    if (state.history.loading) return;
    state.history.loading = true;
    clearMessage(historyMessage);
    if (historyTableWrap) historyTableWrap.innerHTML = '<div class="empty-state">Loading screening history…</div>';
    if (historyPrevBtn) historyPrevBtn.disabled = true;
    if (historyNextBtn) historyNextBtn.disabled = true;
    try {
      const query = historyQuery(state.history.filters, state.history.limit, state.history.offset);
      const response = await fetch(apiUrl(API_BASE, `/api/audit/runs${query}`), { headers: authHeaders() });
      const raw = await response.text();
      let data = null;
      try { data = raw ? JSON.parse(raw) : null; } catch { data = null; }
      if (!response.ok) {
        throw new Error(messageForStatus(response.status, data && (data.detail || data.message)));
      }
      if (!data || !Array.isArray(data.items)) {
        throw new Error('The backend returned an unexpected audit response.');
      }
      renderHistoryRows(data);
    } catch (error) {
      const message = error instanceof TypeError
        ? 'Could not reach the backend. Screening history requires the Python API and its SQLite audit index.'
        : ((error && error.message) || 'Screening history could not be loaded.');
      showMessage(historyMessage, message, 'error');
      if (historyTableWrap) {
        historyTableWrap.innerHTML = `
          <div class="empty-state error-empty">
            <strong>History is unavailable.</strong>
            <p>${esc(message)}</p>
          </div>
        `;
      }
      if (historyPageInfo) historyPageInfo.textContent = '—';
    } finally {
      state.history.loading = false;
    }
  };

  const openHistoryResult = async (resultId) => {
    clearMessage(historyMessage);
    let response;
    try {
      response = await fetch(apiUrl(API_BASE, `/api/result/${encodeURIComponent(resultId)}`), {
        headers: authHeaders(),
      });
      const raw = await response.text();
      let data = null;
      try { data = raw ? JSON.parse(raw) : null; } catch { data = null; }
      if (response.status === 404) {
        showMessage(
          historyMessage,
          'The audit record exists, but the saved result JSON is no longer available on the backend. The metadata remains listed for review.',
          'warning'
        );
        return;
      }
      if (!response.ok) {
        throw new Error(messageForStatus(response.status, data && (data.detail || data.message)));
      }
      if (!data || typeof data !== 'object' || !data.id) {
        throw new Error('The saved result could not be read.');
      }
      showView('screening');
      renderResults(data, { fromHistory: true });
      goToStep(5);
      window.scrollTo({ top: 0, behavior: 'smooth' });
    } catch (error) {
      const message = error instanceof TypeError
        ? 'Could not reach the backend to open this screening result.'
        : ((error && error.message) || 'This screening result could not be loaded.');
      showMessage(historyMessage, message, 'error');
    }
  };

  historyFiltersForm?.addEventListener('submit', (event) => {
    event.preventDefault();
    const filters = readHistoryFilters();
    if (filters.date_from && filters.date_to && filters.date_from > filters.date_to) {
      showMessage(historyMessage, 'The From date must not be after the To date.', 'error');
      return;
    }
    state.history.filters = filters;
    state.history.offset = 0;
    loadHistory();
  });

  document.querySelector('#history-reset-btn')?.addEventListener('click', () => {
    historyFiltersForm?.reset();
    state.history.filters = { q: '', risk_level: '', manual_review: '', date_from: '', date_to: '' };
    state.history.offset = 0;
    clearMessage(historyMessage);
    loadHistory();
  });

  document.querySelector('#refresh-history-btn')?.addEventListener('click', () => {
    loadHistory();
  });

  historyPrevBtn?.addEventListener('click', () => {
    state.history.offset = Math.max(0, state.history.offset - state.history.limit);
    loadHistory();
  });

  historyNextBtn?.addEventListener('click', () => {
    if (state.history.offset + state.history.limit < state.history.total) {
      state.history.offset += state.history.limit;
      loadHistory();
    }
  });

  historyTableWrap?.addEventListener('click', (event) => {
    const button = event.target.closest('[data-open-result]');
    if (!button) return;
    openHistoryResult(button.dataset.openResult);
  });

  // -----------------------------------------------------------------------
  // Wiring
  // -----------------------------------------------------------------------

  navScreening?.addEventListener('click', () => showView('screening'));
  navHistory?.addEventListener('click', () => showView('history'));

  uploadContinueBtn?.addEventListener('click', () => {
    clearMessage(formMessage);
    const docFile = currentDocFile();
    if (!docFile) {
      showMessage(formMessage, 'Please select an identity document image before checking image quality.');
      return;
    }
    const fileError = validateFile(docFile, 'Identity document') || validateFile(currentSelfieFile(), 'Reference face');
    if (fileError) {
      showMessage(formMessage, fileError);
      return;
    }
    runQualityChecks();
  });

  rerunQualityBtn?.addEventListener('click', () => runQualityChecks());
  qualityBackBtn?.addEventListener('click', () => goToStep(1));
  qualityContinueBtn?.addEventListener('click', () => {
    if (!state.quality) {
      runQualityChecks().then(() => {
        if (state.quality) goToStep(3);
      });
      return;
    }
    goToStep(3);
  });
  configBackBtn?.addEventListener('click', () => goToStep(2));

  renderScenarioCards();
  renderModeGrid();
  wireStepper();
  updateSelectedFileLabels();
  setStepPanel(1);
  checkHealth();
  const savedActiveJob = readStoredActiveJob();
  if (savedActiveJob) restoreActiveScreening(savedActiveJob);
});
