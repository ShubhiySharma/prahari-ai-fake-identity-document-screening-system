document.addEventListener('DOMContentLoaded', () => {
  const form = document.querySelector('#form');
  const uploadPanel = document.querySelector('#upload-panel');
  const loading = document.querySelector('#loading');
  const results = document.querySelector('#results');
  const scenarioGrid = document.querySelector('#scenario-grid');

  const analyzeBtn = document.querySelector('#analyze-btn');
  const cancelBtn = document.querySelector('#cancel-btn');
  const formMessage = document.querySelector('#form-message');

  // Mirrors MAX_UPLOAD_BYTES in backend/core/config.py (10 MB default);
  // the server still enforces it, this just fails fast before upload.
  const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
  const ALLOWED_TYPES = ['image/png', 'image/jpeg', 'image/webp'];
  // Model loads can be slow, so this is generous; override per deployment
  // with window.PRAHARI_REQUEST_TIMEOUT_MS before app.js loads.
  const REQUEST_TIMEOUT_MS = Number(window.PRAHARI_REQUEST_TIMEOUT_MS) > 0
    ? Number(window.PRAHARI_REQUEST_TIMEOUT_MS)
    : 120000;
  // Optional deployment gate, set before app.js loads with
  // window.PRAHARI_API_KEY = '...'. This is not real user authentication:
  // anyone who can load the page can see this value.
  const API_KEY = typeof window.PRAHARI_API_KEY === 'string' && window.PRAHARI_API_KEY.trim() !== ''
    ? window.PRAHARI_API_KEY.trim()
    : '';
  const authHeaders = () => (API_KEY ? { 'X-API-Key': API_KEY } : {});

  const showFormMessage = (message) => {
    if (!formMessage) return;
    formMessage.textContent = message;
    formMessage.hidden = false;
  };

  const clearFormMessage = () => {
    if (!formMessage) return;
    formMessage.textContent = '';
    formMessage.hidden = true;
  };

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

  const docInput = document.querySelector('#document');
  const selfieInput = document.querySelector('#selfie');
  const docChosen = document.querySelector('#doc-chosen');
  const selfieChosen = document.querySelector('#selfie-chosen');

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

  const scenarioDefinitions = [
    { id: 'genuine', label: 'Genuine', description: 'Standard genuine identity specimen', path: '/demo/v2_scenarios/01_card_genuine.png' },
    { id: 'impersonation', label: 'Impersonation', description: 'Identity mismatch specimen', path: '/demo/v2_scenarios/02_card_impersonation.png' },
    { id: 'close-impostor', label: 'Close impostor', description: 'High-similarity but non-match identity', path: '/demo/v2_scenarios/03_card_close_impostor.png' },
    { id: 'tampered', label: 'Tampered document', description: 'Document with tampering indicators', path: '/demo/v2_scenarios/04_card_tampered.png' },
    { id: 'tampered-impersonation', label: 'Tampered + impersonation', description: 'Combined tampering and identity mismatch', path: '/demo/v2_scenarios/05_card_tampered_impersonation.png' },
    { id: 'no-face', label: 'No face', description: 'No valid face detected', path: '/demo/v2_scenarios/06_card_no_face.png' },
    { id: 'multi-face', label: 'Multiple faces', description: 'Multiple-face validation case', path: '/demo/v2_scenarios/07_card_multi_face.png' },
    { id: 'corrupted', label: 'Corrupted file', description: 'Unreadable demo specimen', path: '/demo/v2_scenarios/08_corrupted_file.png' }
  ];

  let activeDemoDocument = null;
  let activeDemoSelfie = null;

  const setChosenLabelFromFile = (file, element) => {
    if (!file) {
      element.hidden = true;
      element.textContent = '';
      return;
    }

    const sizeKb = (file.size / 1024).toFixed(1);
    element.textContent = `✓ ${file.name} (${sizeKb} KB)`;
    element.hidden = false;
  };

  const setChosenLabel = (input, element) => {
    if (!input.files || input.files.length === 0) {
      element.hidden = true;
      element.textContent = '';
      return;
    }

    const file = input.files[0];
    setChosenLabelFromFile(file, element);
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

  const buildMultipartPayload = () => {
    const payload = new FormData();
    const docFile = (docInput.files && docInput.files.length > 0) ? docInput.files[0] : activeDemoDocument;
    const selfieFile = (selfieInput.files && selfieInput.files.length > 0) ? selfieInput.files[0] : activeDemoSelfie;

    if (docFile) {
      const docBlob = new Blob([docFile], { type: mimeForFile(docFile) });
      payload.append('document', docBlob, docFile.name || 'document.png');
    }

    if (selfieFile) {
      const selfieBlob = new Blob([selfieFile], { type: mimeForFile(selfieFile) });
      payload.append('selfie', selfieBlob, selfieFile.name || 'selfie.png');
    }

    return payload;
  };

  const loadScenarioFile = async (url, fileName, isSelfie = false) => {
    const response = await fetch(url);
    if (!response.ok) {
      throw new Error(`Could not load scenario asset: ${fileName}`);
    }

    const blob = await response.blob();
    const file = new File([blob], fileName, { type: mimeForFile({ name: fileName, type: '' }) });

    if (isSelfie) {
      activeDemoSelfie = file;
      setChosenLabelFromFile(file, selfieChosen);
      return;
    }

    activeDemoDocument = file;
    setChosenLabelFromFile(file, docChosen);
  };

  const renderScenarioCards = () => {
    if (!scenarioGrid) return;

    scenarioGrid.innerHTML = scenarioDefinitions.map((scenario) => `
      <button type="button" class="scenario-card" data-scenario-id="${scenario.id}" data-scenario-path="${scenario.path}" aria-label="Use ${scenario.label} scenario">
        <div class="scenario-name">${scenario.label}</div>
        <div class="scenario-desc">${scenario.description}</div>
      </button>
    `).join('');

    scenarioGrid.querySelectorAll('.scenario-card').forEach((button) => {
      button.addEventListener('click', async () => {
        const scenario = scenarioDefinitions.find((item) => item.id === button.dataset.scenarioId);
        if (!scenario) return;

        scenarioGrid.querySelectorAll('.scenario-card').forEach((card) => card.classList.remove('active'));
        button.classList.add('active');

        try {
          await loadScenarioFile(scenario.path, scenario.path.split('/').pop());
          form.reset();
          activeDemoSelfie = null;
          selfieChosen.hidden = true;
          setChosenLabelFromFile(activeDemoDocument, docChosen);
        } catch (error) {
          console.error(error);
          showFormMessage(`Unable to load the demo specimen for ${scenario.label}. Check the backend is running and try again.`);
          uploadPanel.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
      });
    });
  };

  docInput.addEventListener('change', () => {
    activeDemoDocument = null;
    setChosenLabel(docInput, docChosen);
  });
  selfieInput.addEventListener('change', () => {
    activeDemoSelfie = null;
    setChosenLabel(selfieInput, selfieChosen);
  });

  ['doc-drop', 'selfie-drop'].forEach((id) => {
    const el = document.getElementById(id);
    if (!el) return;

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
  });

  let requestInFlight = false;
  let activeController = null;
  let userCancelled = false;
  let requestTimedOut = false;

  if (cancelBtn) {
    cancelBtn.addEventListener('click', () => {
      userCancelled = true;
      if (activeController) activeController.abort();
    });
  }

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (requestInFlight) return; // double submit must not start two requests
    clearFormMessage();

    const docFile = (docInput.files && docInput.files.length > 0) ? docInput.files[0] : activeDemoDocument;
    const selfieFile = (selfieInput.files && selfieInput.files.length > 0) ? selfieInput.files[0] : activeDemoSelfie;
    if (!docFile) {
      showFormMessage('Please select an identity document image before starting the screening flow.');
      return;
    }
    const fileError = validateFile(docFile, 'Identity document') || validateFile(selfieFile, 'Reference face');
    if (fileError) {
      showFormMessage(fileError);
      return;
    }

    requestInFlight = true;
    userCancelled = false;
    requestTimedOut = false;
    if (analyzeBtn) analyzeBtn.disabled = true;
    uploadPanel.hidden = true;
    loading.hidden = false;
    results.hidden = true;

    const formData = buildMultipartPayload();
    activeController = new AbortController();
    const timeoutId = setTimeout(() => {
      requestTimedOut = true;
      activeController.abort();
    }, REQUEST_TIMEOUT_MS);

    try {
      const response = await fetch('/api/analyze', {
        method: 'POST',
        headers: authHeaders(),
        body: formData,
        signal: activeController.signal,
      });

      // Error bodies are not always JSON (proxy/500 pages) — parse safely.
      const raw = await response.text();
      let data = null;
      try { data = raw ? JSON.parse(raw) : null; } catch { data = null; }
      if (!response.ok) {
        throw new Error(messageForStatus(response.status, data && (data.detail || data.message)));
      }
      if (!data) throw new Error('The server returned an unreadable response. Please try again.');

      renderResults(data);
    } catch (error) {
      let message;
      if (error && error.name === 'AbortError' && userCancelled) {
        message = 'Request cancelled. You can adjust the images and start again whenever you are ready.';
      } else if (error && error.name === 'AbortError' && requestTimedOut) {
        message = `The request timed out after ${Math.round(REQUEST_TIMEOUT_MS / 1000)} seconds. The backend may still be loading models — please retry.`;
      } else if (error instanceof TypeError) {
        message = 'Could not reach the backend. Check it is running, then try again.';
      } else {
        message = (error && error.message) || 'A backend or image-processing error occurred.';
      }
      results.innerHTML = `
        <div class="panel error-panel">
          <div class="error-header">
            <span class="error-badge">⚠</span>
            <div>
              <div class="error-title">Screening could not be completed</div>
              <p>${esc(message)}</p>
            </div>
          </div>
          <div class="error-details">
            Please verify the uploaded image is valid, supported, and readable, then try again.
          </div>
        </div>
      `;
      results.hidden = false;
      uploadPanel.hidden = false;
    } finally {
      clearTimeout(timeoutId);
      activeController = null;
      requestInFlight = false;
      if (analyzeBtn) analyzeBtn.disabled = false;
      loading.hidden = true;
    }
  });

  function renderResults(data) {
    const fm = data.face_match || {};
    const ev = data.evidence_breakdown || {};
    const idEv = ev.identity || {};
    const tampEv = ev.tampering || {};
    const valEv = ev.validation || {};
    const ocrState = data.ocr || {};
    const validationState = data.validation || {};

    const hasSelfie = Boolean(fm && Object.keys(fm).length > 0 && fm.face_detected !== false);
    const decision = fm.decision || fm.prediction || (hasSelfie ? 'NO_SELFIE' : 'NO_SELFIE');
    const isMatch = decision === 'MATCH';
    const isImpersonation = decision === 'IMPERSONATION' || decision === 'MISMATCH';

    let bannerClass = 'neutral';
    let bannerIcon = '🔍';
    let bannerTitle = 'Document-only screening';
    let bannerSub = 'No biometric comparison was completed for this submission.';

    if (isMatch) {
      bannerClass = 'match';
      bannerIcon = '✅';
      bannerTitle = 'Identity match verified';
      bannerSub = 'The reference face and document portrait are consistent with the active model.';
    } else if (isImpersonation) {
      bannerClass = 'impersonation';
      bannerIcon = '🚨';
      bannerTitle = 'Identity mismatch detected';
      bannerSub = 'The biometric comparison indicates a possible impersonation attempt.';
    } else if (fm.status === 'LOW_QUALITY_FACE') {
      bannerClass = 'neutral';
      bannerIcon = '⚠️';
      bannerTitle = 'Face quality too low';
      bannerSub = fm.note || 'The detected face is too small or low confidence for reliable identity matching. Manual review is required.';
    } else if (fm.status === 'NO_FACE_DETECTED' || fm.status === 'MULTIPLE_FACES_DETECTED' || fm.status === 'FACE_VERIFICATION_ERROR') {
      bannerClass = 'neutral';
      bannerIcon = '⚠️';
      bannerTitle = 'Face validation unavailable';
      bannerSub = fm.note || 'A valid single face could not be confirmed in one or both images.';
    }

    const summaryText = data.summary_explanation || ev.summary_explanation || 'No summary explanation was provided by the backend.';
    const recommendedAction = data.recommended_action || ev.recommended_action || 'Manual investigator review is recommended.';
    const riskLevel = String(data.screening_risk || 'UNKNOWN').toUpperCase();

    const ocrRows = Object.entries(ocrState.fields || {}).map(([key, value]) => {
      const v = value || {};
      return `
        <tr>
          <td><strong>${esc(key.replace('_', ' ').toUpperCase())}</strong></td>
          <td><code>${esc(v.value || '—')}</code></td>
          <td>${Math.round((Number(v.confidence) || 0) * 100)}%</td>
        </tr>
      `;
    }).join('');

    const validationRows = (validationState.checks || []).map((check) => {
      const status = String(check.status || '').toUpperCase();
      const className = status === 'PASS' ? 'status-pass' : (status === 'FAIL' ? 'status-fail' : 'status-warn');
      return `
        <tr>
          <td>${esc(check.rule || 'Rule')}</td>
          <td class="${className}">${esc(status || 'UNKNOWN')}</td>
        </tr>
      `;
    }).join('');

    const identityProbability = fm.impersonation_probability !== undefined && fm.impersonation_probability !== null
      ? formatPercent(fm.impersonation_probability)
      : 'N/A';
    const matchProbability = fm.match_probability !== undefined && fm.match_probability !== null
      ? formatPercent(fm.match_probability)
      : 'N/A';
    const cosineSimilarity = fm.cosine_similarity !== undefined && fm.cosine_similarity !== null
      ? formatPercent(fm.cosine_similarity)
      : 'N/A';
    const detectionConfidence = fm.presented_detection_score !== undefined && fm.presented_detection_score !== null
      ? formatPercent(fm.presented_detection_score)
      : (fm.reference_detection_score !== undefined && fm.reference_detection_score !== null
        ? formatPercent(fm.reference_detection_score)
        : 'N/A');
    const thresholdDisplay = fm.classification_threshold !== undefined && fm.classification_threshold !== null
      ? formatPercent(fm.classification_threshold)
      : 'N/A';

    const identityCardValue = (() => {
      if (!fm || Object.keys(fm).length === 0) return 'Not requested';
      return defaultText(fm.prediction || fm.decision || 'Not checked', 'Not checked');
    })();
    const identityCardSubtitle = (() => {
      if (!fm || Object.keys(fm).length === 0) return 'No reference image was provided';
      return `${defaultText(fm.status || 'Status unavailable', 'Status unavailable')} · Buffalo_L V2`;
    })();

    const deepfakeRawPrediction = data.deepfake?.prediction || '';
    const deepfakeCardValue = (() => {
      const p = deepfakeRawPrediction.toUpperCase();
      if (p === 'NO FACE DETECTED') return 'Not applicable';
      if (!p) return 'Not checked';
      return deepfakeRawPrediction;
    })();
    const deepfakeCardSubtitle = (() => {
      const s = (data.deepfake?.status || '').toUpperCase();
      if (s === 'NO_FACE_DETECTED') return 'No face in image to analyze · ViT Model';
      return `${defaultText(data.deepfake?.status || 'Status unavailable', 'Status unavailable')} · ViT Model`;
    })();

    const faceCountDisplay = (() => {
      if (fm && (fm.document_face_count !== undefined || fm.reference_face_count !== undefined)) {
        const docCount = fm.document_face_count ?? fm.reference_face_count ?? 0;
        const selfieCount = fm.selfie_face_count ?? fm.presented_face_count ?? 0;
        return `Doc: ${docCount} | Selfie: ${selfieCount}`;
      }
      if (data.deepfake?.face_count !== undefined && data.deepfake?.face_count !== null) {
        return `Doc: ${data.deepfake.face_count} face(s)`;
      }
      return 'None detected';
    })();

    const tamperingDisplay = defaultText(
      data.tampering?.prediction || data.evidence_breakdown?.tampering?.status || 'Not checked',
      'Not checked'
    );

    const cardList = [
      {
        label: 'Identity verification',
        value: identityCardValue,
        subtitle: identityCardSubtitle,
      },
      {
        label: 'Deepfake analysis',
        value: deepfakeCardValue,
        subtitle: deepfakeCardSubtitle,
      },
      {
        label: 'Document integrity',
        value: tamperingDisplay,
        subtitle: defaultText(data.validation?.status || 'Validation status unavailable', 'Validation status unavailable'),
      }
    ];

    const deepfakeProbability = data.deepfake?.manipulation_probability_estimate !== undefined && data.deepfake?.manipulation_probability_estimate !== null
      ? formatPercent(data.deepfake.manipulation_probability_estimate)
      : 'N/A';

    const technicalRows = [
      ['Identity Model', fm.model_version || 'Buffalo_L V2'],
      ['Deepfake Model', data.deepfake?.model || 'dima806/deepfake_vs_real_image_detection'],
      ['Identity threshold', fm.classification_threshold !== undefined && fm.classification_threshold !== null ? formatPercent(fm.classification_threshold) : 'N/A'],
      ['Face count', faceCountDisplay],
      ['Embedding dimension', String(fm.embedding_dimension || '512')],
      ['Cosine similarity', cosineSimilarity],
      ['Impersonation probability', identityProbability],
      ['Deepfake/Synthetic probability', deepfakeProbability],
      ['OCR confidence', ocrState.fields && Object.keys(ocrState.fields).length > 0 ? Object.values(ocrState.fields).every((field) => field && field.confidence !== undefined) ? `${Math.round(Object.values(ocrState.fields).map((field) => Number(field.confidence) || 0).reduce((sum, current) => sum + current, 0) / Object.values(ocrState.fields).length * 100)}%` : 'N/A' : 'N/A']
    ];

    const explanationItems = [
      {
        title: 'Identity',
        body: defaultText((idEv.explanation || fm.explanation || fm.note || 'No explainable identity signal was returned.'), 'No explainable identity signal was returned.'),
      },
      {
        title: 'Deepfake',
        body: defaultText((ev.deepfake?.explanation || data.deepfake?.note || 'No explainable deepfake signal was returned.'), 'No explainable deepfake signal was returned.'),
      },
      {
        title: 'Document',
        body: defaultText((tampEv.explanation || data.tampering?.note || 'No document forgery signal was returned.'), 'No document forgery signal was returned.'),
      },
      {
        title: 'Overall',
        body: summaryText,
      }
    ];

    results.innerHTML = `
      <div class="result-shell">
        <div class="result-header panel">
          <div class="result-header-top">
            <div>
              <div class="eyebrow muted">Screening outcome</div>
              <h2>Investigator assessment</h2>
            </div>
            <button class="ghost-btn" id="new-screen-btn" type="button">New screening</button>
          </div>

          <div class="result-banner ${bannerClass}">
            <div class="banner-main">
              <span class="banner-icon">${bannerIcon}</span>
              <div>
                <div class="banner-label">Overall risk</div>
                <div class="banner-title">${bannerTitle}</div>
                <div class="banner-subtext">${esc(bannerSub)}</div>
              </div>
            </div>
            <div class="banner-score-wrap">
              <span class="risk-pill ${riskLevel}">${riskLevel}</span>
              <div class="score-value">${data.risk_score ?? 0}<span>/100</span></div>
            </div>
          </div>

          <div class="summary-block">
            <div class="summary-heading">Why this decision was reached</div>
            <p>${esc(summaryText)}</p>
          </div>

          <div class="action-strip">
            <div>
              <div class="subtle-label">Recommended action</div>
              <strong>${esc(recommendedAction)}</strong>
            </div>
            <button class="secondary-btn" id="download-json-btn" type="button">Export JSON</button>
          </div>
        </div>

        <div class="metric-grid">
          ${cardList.map((card) => `
            <article class="mini-card panel">
              <div class="mini-label">${esc(card.label)}</div>
              <div class="mini-value">${esc(card.value)}</div>
              <div class="mini-meta">${esc(card.subtitle)}</div>
            </article>
          `).join('')}
        </div>

        <div class="detail-grid">
          <section class="panel detail-card">
            <div class="card-heading">Identity verification</div>
            <div class="score-row">
              <span>Identity decision</span>
              <strong>${esc(identityCardValue)}</strong>
            </div>
            <div class="score-row">
              <span>Similarity</span>
              <strong>${esc(cosineSimilarity)}</strong>
            </div>
            <div class="score-row">
              <span>Impersonation probability</span>
              <strong>${esc(identityProbability)}</strong>
            </div>
            <div class="score-row">
              <span>Threshold</span>
              <strong>${esc(thresholdDisplay)}</strong>
            </div>
            <div class="score-row">
              <span>Face count</span>
              <strong>${esc(faceCountDisplay)}</strong>
            </div>
          </section>

          <section class="panel detail-card">
            <div class="card-heading">Deepfake analysis</div>
            <div class="score-row">
              <span>Authenticity decision</span>
              <strong>${esc(data.deepfake?.prediction || 'Not checked')}</strong>
            </div>
            <div class="score-row">
              <span>Manipulation probability</span>
              <strong>${esc(deepfakeProbability)}</strong>
            </div>
            <div class="score-row">
              <span>Detection status</span>
              <strong>${esc(data.deepfake?.status || 'Unknown')}</strong>
            </div>
          </section>

          <section class="panel detail-card">
            <div class="card-heading">Document integrity</div>
            <div class="score-row">
              <span>Tampering status</span>
              <strong>${esc(tamperingDisplay)}</strong>
            </div>
            <div class="score-row">
              <span>Validation status</span>
              <strong>${esc(data.validation?.status || 'Not checked')}</strong>
            </div>
            <div class="score-row">
              <span>OCR status</span>
              <strong>${esc(ocrState.status || 'Unavailable')}</strong>
            </div>
            <div class="score-row">
              <span>Manual review</span>
              <strong>${String(data.requires_manual_review ?? false)}</strong>
            </div>
            <div class="score-row">
              <span>Risk score</span>
              <strong>${data.risk_score ?? 0}/100</strong>
            </div>
          </section>
        </div>

        <div class="explain-grid">
          <section class="panel">
            <div class="card-heading">Why did the system reach this decision?</div>
            <div class="explanation-stack">
              ${explanationItems.map((item) => `
                <div class="explanation-item">
                  <div class="explanation-title">${esc(item.title)}</div>
                  <p>${esc(item.body)}</p>
                </div>
              `).join('')}
            </div>
          </section>

          <section class="panel">
            <div class="card-heading">Risk contribution</div>
            <div class="risk-list">
              <div class="risk-item">
                <div class="risk-meta"><span>Identity</span><b>+${idEv.contribution_points ?? (isImpersonation ? 40 : 0)} pts</b></div>
                <div class="risk-track"><div class="risk-fill ${isImpersonation ? 'danger' : 'safe'}" style="width:${Math.min(100, ((idEv.contribution_points ?? (isImpersonation ? 40 : 0)) / 40) * 100)}%"></div></div>
              </div>
              <div class="risk-item">
                <div class="risk-meta"><span>Deepfake</span><b>+${ev.deepfake?.contribution_points ?? 0} pts</b></div>
                <div class="risk-track"><div class="risk-fill ${ev.deepfake?.contribution_points > 0 ? 'danger' : 'safe'}" style="width:${Math.min(100, ((ev.deepfake?.contribution_points ?? 0) / 20) * 100)}%"></div></div>
              </div>
              <div class="risk-item">
                <div class="risk-meta"><span>Tampering</span><b>+${tampEv.contribution_points ?? (data.tampering?.prediction === 'TAMPERED' ? 40 : 0)} pts</b></div>
                <div class="risk-track"><div class="risk-fill ${data.tampering?.prediction === 'TAMPERED' ? 'danger' : 'safe'}" style="width:${Math.min(100, ((tampEv.contribution_points ?? (data.tampering?.prediction === 'TAMPERED' ? 40 : 0)) / 40) * 100)}%"></div></div>
              </div>
              <div class="risk-item">
                <div class="risk-meta"><span>Validation</span><b>+${valEv.contribution_points ?? 0} pts</b></div>
                <div class="risk-track"><div class="risk-fill ${valEv.contribution_points > 0 ? 'warn' : 'safe'}" style="width:${Math.min(100, ((valEv.contribution_points ?? 0) / 42) * 100)}%"></div></div>
              </div>
            </div>
          </section>
        </div>

        <section class="panel image-panel">
          <div class="card-heading">Forensic evidence</div>
          <div class="visual-grid">
            <div class="visual-card">
              <span>Original document</span>
              <img src="${data.images?.original || '#'}" alt="Original document preview" onerror="this.style.display='none'">
            </div>
            <div class="visual-card">
              <span>Processed document</span>
              <img src="${data.images?.processed || '#'}" alt="Processed document preview" onerror="this.style.display='none'">
            </div>
            <div class="visual-card">
              <span>Compression heatmap</span>
              <img src="${data.images?.heatmap || '#'}" alt="Tampering heatmap preview" onerror="this.style.display='none'">
            </div>
          </div>
        </section>

        <div class="table-grid">
          <section class="panel table-card">
            <div class="card-heading">Structured OCR fields</div>
            ${ocrRows ? `<table><thead><tr><th>Field</th><th>Value</th><th>Confidence</th></tr></thead><tbody>${ocrRows}</tbody></table>` : '<div class="empty-state">No structured OCR fields were extracted.</div>'}
          </section>

          <section class="panel table-card">
            <div class="card-heading">Validation checks</div>
            ${validationRows ? `<table><thead><tr><th>Rule</th><th>Status</th></tr></thead><tbody>${validationRows}</tbody></table>` : '<div class="empty-state">No validation checks were returned.</div>'}
          </section>
        </div>

        <details class="panel details-panel">
          <summary>Technical details</summary>
          <div class="technical-wrap">
            <table>
              <tbody>
                ${technicalRows.map(([label, value]) => `<tr><th>${esc(label)}</th><td>${esc(value)}</td></tr>`).join('')}
              </tbody>
            </table>
          </div>
        </details>
      </div>
    `;

    results.hidden = false;

    document.getElementById('new-screen-btn')?.addEventListener('click', () => {
      results.hidden = true;
      uploadPanel.hidden = false;
      form.reset();
      activeDemoDocument = null;
      activeDemoSelfie = null;
      docChosen.hidden = true;
      selfieChosen.hidden = true;
      if (scenarioGrid) {
        scenarioGrid.querySelectorAll('.scenario-card').forEach((card) => card.classList.remove('active'));
      }
    });

    document.getElementById('download-json-btn')?.addEventListener('click', () => {
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `sentinel_screening_report_${data.id.substring(0, 8)}.json`;
      link.click();
      URL.revokeObjectURL(url);
    });
  }

  renderScenarioCards();
});
