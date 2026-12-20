/**
 * Huvo AI Real Estate Factual Accuracy & Ground-Truth Console
 * 
 * Guided 3-Step SaaS Architecture:
 * - Step 1: Sources & Updates (Safe In-Memory File Upload, Price Updates, Source Conflicts)
 * - Step 2: Verified Price & Voice Bot (Deterministic <5ms Math, Phonetic Speech, Intent-Safe Simulator)
 * - Step 3: Compliance Check (20-Question Automated RERA Benchmark in <50ms)
 * 
 * Zero emojis, clean typography, strict XSS escaping, double-click protection.
 */

// Per-browser session ID for isolated demo state
const UUID_V4_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const SESSION_ID = (() => {
  const key = 'huvo_session_id';
  let urlSid = null;
  try {
    urlSid = new URLSearchParams(window.location.search).get('session_id');
  } catch (_) {
    urlSid = null;
  }
  if (urlSid && UUID_V4_RE.test(urlSid)) {
    try {
      sessionStorage.setItem(key, urlSid);
    } catch (_) {
      // restricted storage fallback
    }
    return urlSid;
  }
  let sid = null;
  try {
    sid = sessionStorage.getItem(key) || localStorage.getItem(key);
  } catch (_) {
    sid = null;
  }
  if (!sid || !UUID_V4_RE.test(sid)) {
    sid = (typeof crypto !== 'undefined' && crypto.randomUUID)
      ? crypto.randomUUID()
      : 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
          const r = (Math.random() * 16) | 0;
          return (c === 'x' ? r : (r & 0x3) | 0x8).toString(16);
        });
    try {
      localStorage.setItem(key, sid);
    } catch (_) {
      // Safari private/restricted storage fallback: keep sid in memory for this tab
    }
  }
  return sid;
})();

const _origFetch = window.fetch.bind(window);
window.fetch = (input, init = {}) => {
  const headers = new Headers(init.headers || {});
  if (!headers.has('X-Session-ID')) headers.set('X-Session-ID', SESSION_ID);
  return _origFetch(input, { ...init, headers });
};

// Application State
const state = {
  currentProjectId: 'PRJ-GGM-79',
  activeView: 'sim',
  projectData: null,
  selectedUnitId: null,
  auditData: null,
  selectedAuditCategory: 'ALL',
  isApplyingUpdate: false,
  isUploadingFile: false,
  canonicalMode: false,
};

// DOM Element References
const elements = {
  // Navigation & Brand
  headerProjectName: document.getElementById('headerProjectName'),
  headerReraId: document.getElementById('headerReraId'),
  projectList: document.getElementById('projectList'),
  mobileMenuBtn: document.getElementById('mobileMenuBtn'),
  sidebar: document.getElementById('sidebar'),
  mobileBackdrop: document.getElementById('mobileBackdrop'),
  toastContainer: document.getElementById('toastContainer'),
  resetProjectBtn: document.getElementById('resetProjectBtn'),

  // Step Nav Buttons
  viewBtnStep1: document.getElementById('viewBtn-step1'),
  viewBtnStep2: document.getElementById('viewBtn-step2'),
  viewBtnStep3: document.getElementById('viewBtn-step3'),
  viewSectionStep1: document.getElementById('viewSection-step1'),
  viewSectionStep2: document.getElementById('viewSection-step2'),
  viewSectionStep3: document.getElementById('viewSection-step3'),
  goToStep2Btn: document.getElementById('goToStep2Btn'),
  goToStep3Btn: document.getElementById('goToStep3Btn'),

  // Notice Banner
  statusNoticeBanner: document.getElementById('statusNoticeBanner'),
  statusNoticeTitle: document.getElementById('statusNoticeTitle'),
  statusNoticeMessage: document.getElementById('statusNoticeMessage'),
  statusNoticeIcon: document.getElementById('statusNoticeIcon'),
  closeNoticeBtn: document.getElementById('closeNoticeBtn'),

  // File Upload Dropzone, Pipeline & Summary
  fileDropzone: document.getElementById('fileDropzone'),
  fileUploadInput: document.getElementById('fileUploadInput'),
  uploadPipelineCard: document.getElementById('uploadPipelineCard'),
  uploadPipelineStageTitle: document.getElementById('uploadPipelineStageTitle'),
  uploadPipelinePercent: document.getElementById('uploadPipelinePercent'),
  uploadProgressBar: document.getElementById('uploadProgressBar'),
  pipelineStep1Dot: document.getElementById('pipelineStep1Dot'),
  pipelineStep2Dot: document.getElementById('pipelineStep2Dot'),
  pipelineStep3Dot: document.getElementById('pipelineStep3Dot'),
  uploadSummaryCard: document.getElementById('uploadSummaryCard'),
  uploadSummaryFilename: document.getElementById('uploadSummaryFilename'),
  uploadSummaryType: document.getElementById('uploadSummaryType'),
  uploadSummaryExtractor: document.getElementById('uploadSummaryExtractor'),
  uploadExtractedFieldsBody: document.getElementById('uploadExtractedFieldsBody'),
  uploadAcceptedChangesList: document.getElementById('uploadAcceptedChangesList'),
  uploadBlockedChangesList: document.getElementById('uploadBlockedChangesList'),

  // Price & Inventory Update Box
  updateInput: document.getElementById('updateInput'),
  charCounter: document.getElementById('charCounter'),
  updateValidationInline: document.getElementById('updateValidationInline'),
  updateTimestampText: document.getElementById('updateTimestampText'),
  applyUpdateBtn: document.getElementById('applyUpdateBtn'),
  applyBtnSpinner: document.getElementById('applyBtnSpinner'),
  applyBtnText: document.getElementById('applyBtnText'),
  extractorPill: document.getElementById('extractorPill'),
  extractorDot: document.getElementById('extractorDot'),
  extractorLabel: document.getElementById('extractorLabel'),
  presetHikeBtn: document.getElementById('presetHikeBtn'),
  presetHike2Btn: document.getElementById('presetHike2Btn'),

  // Step 1 Tables
  sourceConflictsTableBody: document.getElementById('sourceConflictsTableBody'),
  blockedClaimsList: document.getElementById('blockedClaimsList'),

  // Step 2: Pricing & Voice
  unitSelectorPills: document.getElementById('unitSelectorPills'),
  unitStatusIndicator: document.getElementById('unitStatusIndicator'),
  metricAllInclusiveINR: document.getElementById('metricAllInclusiveINR'),
  metricAllInclusiveCrores: document.getElementById('metricAllInclusiveCrores'),
  metricCarpetArea: document.getElementById('metricCarpetArea'),
  metricBalconyArea: document.getElementById('metricBalconyArea'),
  metricLoadingPct: document.getElementById('metricLoadingPct'),
  metricEfficiencyPct: document.getElementById('metricEfficiencyPct'),
  metricBspRate: document.getElementById('metricBspRate'),
  itemizedCostTableBody: document.getElementById('itemizedCostTableBody'),
  copyVoiceTextBtn: document.getElementById('copyVoiceTextBtn'),
  copyVoiceBtnText: document.getElementById('copyVoiceBtnText'),
  phoneticSpeechString: document.getElementById('phoneticSpeechString'),
  conversationalVoiceScript: document.getElementById('conversationalVoiceScript'),

  // Step 2: Simulator
  simQueryInput: document.getElementById('simQueryInput'),
  simQuerySubmitBtn: document.getElementById('simQuerySubmitBtn'),
  simResultBox: document.getElementById('simResultBox'),
  simAnswerText: document.getElementById('simAnswerText'),
  simSourceCitation: document.getElementById('simSourceCitation'),
  simLatencyBadge: document.getElementById('simLatencyBadge'),

  // Step 3: Compliance Audit
  runAuditBtn: document.getElementById('runAuditBtn'),
  exportAuditJsonBtn: document.getElementById('exportAuditJsonBtn'),
  auditScoreText: document.getElementById('auditScoreText'),
  auditLatencyText: document.getElementById('auditLatencyText'),
  auditCategoryPills: document.getElementById('auditCategoryPills'),
  auditTableBody: document.getElementById('auditTableBody'),
};

// Project-specific presets (Zero cross-project leakage)
const PROJECT_PRESETS = {
  'PRJ-GGM-79': {
    hike1BtnText: 'Rate Hike to ₹8,600 & Tower C Sold Out',
    hike2BtnText: 'Hike to ₹9,100 & Subventions Closed',
    resetBtnText: 'Reset Baseline',
    hike1: `[16/02/26, 9:30:15 AM] Sales Head - Apex Developers:
URGENT UPDATE - Sector 79 Heights Gurugram:
Pls note Sec 79 BSP hiked to 8600/sqft for all towers with immediate effect.
Tower C 2BHK 100% sold out.
No subvention schemes active (all 10:90 / 20:80 schemes withdrawn).
Strictly do not quote old 8200 BSP or promise open parking slots.`,
    hike2: `[20/02/26, 11:00:00 AM] Sales Head - Apex Developers:
BSP hiked to 9100/sqft across all residential towers.
Diwali festive subventions closed.
Do not promise open parking.`,
    reset: `[01/01/26, 10:00:00 AM] Sales Operations:
Standard baseline pricing active: BSP 8200/sqft.
Tower C units open for booking.
Standard RERA construction milestone payment plan active.`
  },
  'PRJ-NOI-150': {
    hike1BtnText: 'Rate Hike to ₹7,600 & Tower A Sold Out',
    hike2BtnText: 'Hike to ₹8,100 & Subventions Closed',
    resetBtnText: 'Reset Baseline',
    hike1: `[18/02/26, 10:15:00 AM] Sales Head - Green Meadows Developers:
URGENT UPDATE - Sector 150 Noida:
Pls note Sector 150 BSP revised to 7600/sqft across all towers.
Tower A 2BHK is 100% sold out.
No 10:90 festive subvention plans active.
Do not promise open parking.`,
    hike2: `[22/02/26, 11:30:00 AM] Sales Head - Green Meadows Developers:
BSP hiked to 8100/sqft for all units.
Construction link payment plan mandatory.
Open parking is non-saleable as per UP RERA.`,
    reset: `[01/01/26, 10:00:00 AM] Sales Operations:
Standard baseline pricing active: BSP 7200/sqft.
Tower A units open for booking.
Standard UP RERA construction milestone payment plan active.`
  }
};

function updatePresetButtons(projectId) {
  const preset = PROJECT_PRESETS[projectId] || PROJECT_PRESETS['PRJ-GGM-79'];
  if (elements.presetHikeBtn) elements.presetHikeBtn.textContent = preset.hike1BtnText;
  if (elements.presetHike2Btn) elements.presetHike2Btn.textContent = preset.hike2BtnText;
}

function formatIndianRupeesInText(val) {
  return String(val).replace(/₹\s*(\d+(?:\.\d+)?)/g, (_, num) => {
    const n = Number(num);
    return Number.isFinite(n) ? `₹${n.toLocaleString('en-IN')}` : `₹${num}`;
  });
}

function mapValueString(val) {
  if (val === null || val === undefined) return '';
  return formatIndianRupeesInText(String(val).replace(/UNAVAILABLE_BY_LAW/g, 'Not Saleable (RERA)'));
}

/**
 * Maps raw snake-case enums to clean human-readable copy (Zero raw enums in UI)
 */
function mapEnumLabel(enumStr) {
  if (!enumStr) return '';
  const map = {
    'UNAVAILABLE_BY_LAW': 'Not Saleable (RERA)',
    'BLOCKED_BY_LEGAL_CONSTRAINT': 'Blocked by RERA',
    'STATUTORY_PROHIBITION': 'RERA Rule',
    'INVENTORY_FREEZE': 'Sold Out',
    'SOLD_OUT': 'Sold Out',
    'STATUS_COMPLETE': 'Verified Complete',
    'COMMERCIAL_WITHDRAWAL': 'Scheme Withdrawn',
    'STATUTORY_OVERRIDE_BLOCKED': 'Statutory Override Blocked',
    'AVAILABLE': 'Available'
  };
  return map[enumStr] || enumStr.replace(/_/g, ' ');
}

/**
 * XSS-safe DOM helper to create text elements without raw innerHTML injection
 */
function createEl(tag, classNames = '', text = '') {
  const el = document.createElement(tag);
  if (classNames) el.className = classNames;
  if (text) el.textContent = text;
  return el;
}

/**
 * Non-overlapping Toast Notification in Top-Right
 */
function showToast(message, type = 'info') {
  if (!elements.toastContainer) return;

  const toast = document.createElement('div');
  let borderClass = 'border-gray-200 bg-white text-gray-800';
  if (type === 'success') borderClass = 'border-emerald-300 bg-emerald-50 text-emerald-900';
  if (type === 'error') borderClass = 'border-red-300 bg-red-50 text-red-900';
  if (type === 'warning') borderClass = 'border-amber-300 bg-amber-50 text-amber-900';

  toast.className = `p-3 rounded-lg border shadow-md text-xs font-medium pointer-events-auto transition-all duration-200 opacity-0 translate-y-1 ${borderClass}`;
  toast.textContent = message;

  elements.toastContainer.appendChild(toast);

  // Trigger animation
  requestAnimationFrame(() => {
    toast.classList.remove('opacity-0', 'translate-y-1');
    toast.classList.add('opacity-100');
  });

  setTimeout(() => {
    toast.classList.add('opacity-0', 'translate-y-1');
    setTimeout(() => {
      if (toast.parentElement) toast.parentElement.removeChild(toast);
    }, 200);
  }, 3500);
}

/**
 * Guided 3-Step Navigation Switcher
 */
function switchView(viewName) {
  state.activeView = viewName;
  hideNotice();
  const steps = ['sim', 'step1', 'step2', 'step3'];

  steps.forEach((s) => {
    const btn = document.getElementById(`viewBtn-${s}`);
    const sec = document.getElementById(`viewSection-${s}`);
    if (!btn || !sec) return;
    const layout = s === 'step3' ? 'flex items-center justify-between' : '';
    if (s === viewName) {
      sec.classList.remove('hidden');
      btn.className = `view-nav-btn w-full min-h-[44px] text-left p-2.5 rounded-md text-xs font-medium transition-colors ${layout} bg-[#F4F3EE] text-[#141413] border border-[#D8D5CC]`.trim();
    } else {
      sec.classList.add('hidden');
      btn.className = `view-nav-btn w-full min-h-[44px] text-left p-2.5 rounded-md text-xs font-medium transition-colors ${layout} text-gray-600 hover:bg-[#F4F3EE] hover:text-[#141413] border border-transparent`.trim();
    }
  });

  closeMobileMenu();
}

function openMobileMenu() {
  elements.sidebar.classList.remove('-translate-x-full');
  elements.sidebar.removeAttribute('inert');
  elements.mobileBackdrop.classList.remove('hidden');
  if (elements.mobileMenuBtn) elements.mobileMenuBtn.setAttribute('aria-expanded', 'true');
}

function closeMobileMenu() {
  elements.sidebar.classList.add('-translate-x-full');
  if (window.innerWidth < 768) {
    elements.sidebar.setAttribute('inert', '');
  } else {
    elements.sidebar.removeAttribute('inert');
  }
  elements.mobileBackdrop.classList.add('hidden');
  if (elements.mobileMenuBtn) elements.mobileMenuBtn.setAttribute('aria-expanded', 'false');
}

/**
 * Inline Notice Banner Handler
 */
function showNotice(type, title, message) {
  const banner = elements.statusNoticeBanner;
  banner.classList.remove('hidden');

  let bgClass = 'bg-gray-50 border-gray-200 text-gray-800';
  let iconSvg = '';

  if (type === 'warning') {
    bgClass = 'bg-amber-50 border-amber-200 text-amber-900';
    iconSvg = '<svg class="w-4 h-4 text-amber-600 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M12 9v3.75m-9.303 3.376c-.866 1.5.217 3.374 1.948 3.374h14.71c1.73 0 2.813-1.874 1.948-3.374L13.949 3.378c-.866-1.5-3.032-1.5-3.898 0L2.697 16.126zM12 15.75h.007v.008H12v-.008z"/></svg>';
  } else if (type === 'error') {
    bgClass = 'bg-red-50 border-red-200 text-red-900';
    iconSvg = '<svg class="w-4 h-4 text-red-600 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M12 9v3.75m9-.75a9 9 0 11-18 0 9 9 0 0118 0zm-9 3.75h.008v.008H12v-.008z"/></svg>';
  } else if (type === 'success') {
    bgClass = 'bg-emerald-50 border-emerald-200 text-emerald-900';
    iconSvg = '<svg class="w-4 h-4 text-emerald-600 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M9 12.75L11.25 15 15 9.75M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/></svg>';
  } else {
    bgClass = 'bg-gray-50 border-gray-200 text-gray-800';
    iconSvg = '<svg class="w-4 h-4 text-gray-600 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M11.25 11.25l.041-.02a.75.75 0 011.063.852l-.708 2.836a.75.75 0 001.063.853l.041-.021M21 12a9 9 0 11-18 0 9 9 0 0118 0zm-9-3.75h.008v.008H12V8.25z"/></svg>';
  }

  banner.className = `p-4 rounded-lg border text-xs transition-opacity duration-150 ${bgClass}`;
  elements.statusNoticeIcon.innerHTML = iconSvg;
  elements.statusNoticeTitle.textContent = title;
  elements.statusNoticeMessage.textContent = message;
}

function hideNotice() {
  elements.statusNoticeBanner.classList.add('hidden');
}

/**
 * Extractor Pill Badge Update
 */
function updateExtractorPill(method, latencyMs, fallbackReason = null) {
  let label = 'Parsed via Local Rules';
  let dotColor = 'bg-gray-400';
  const msText = (typeof latencyMs === 'number' && latencyMs > 0) ? ` · ${latencyMs}ms` : '';

  if (method === 'groq_llm') {
    label = `Parsed via Groq LLM${msText}`;
    dotColor = 'bg-emerald-500';
  } else if (method === 'cache') {
    label = `Cached${msText}`;
    dotColor = 'bg-blue-500';
  } else {
    label = `Parsed via Local Rules${msText}`;
    dotColor = 'bg-gray-400';
  }

  elements.extractorLabel.textContent = label;
  elements.extractorDot.className = `w-1.5 h-1.5 rounded-full ${dotColor}`;
}

/**
 * Fetch & Load Project Data (Fixes Bug 2: Zero Cross-Project Leakage)
 */
async function loadProject(projectId, opts = {}) {
  const tabBtns = Array.from(document.querySelectorAll('.project-tab-btn'));
  tabBtns.forEach((b) => { b.disabled = true; });
  if (elements.headerProjectName) elements.headerProjectName.textContent = 'Loading project...';
  if (!opts.preserveUnitId && elements.sidebarAuditBadge) {
    elements.sidebarAuditBadge.textContent = '--/--';
    elements.sidebarAuditBadge.className = 'px-1.5 py-0.5 text-[10px] font-mono rounded bg-gray-100 text-gray-600 font-semibold';
  }
  const inlineRera = document.getElementById('inlineReraBlockBanner');
  if (inlineRera) inlineRera.classList.add('hidden');
  try {
    const q = state.canonicalMode ? '?canonical=true' : '';
    const resp = await fetch(`/api/v1/projects/${projectId}${q}`);
    if (!resp.ok) {
      const err = await resp.json();
      showNotice('error', 'Project Not Found', err.message || 'Unable to load project data.');
      return;
    }
    const data = await resp.json();
    state.projectData = data.project;
    state.currentProjectId = projectId;
    const validPrev = opts.preserveUnitId && (state.projectData.units || []).some((u) => u.unit_id === opts.preserveUnitId);
    state.selectedUnitId = validPrev ? opts.preserveUnitId : null;

    // Update Header from backend canonical data
    const authShort = (state.projectData.rera_registration_number || '').includes('UPRERA') ? 'UP RERA' : 'HARERA';
    elements.headerProjectName.textContent = state.projectData.project_name;
    elements.headerReraId.textContent = `${state.projectData.rera_registration_number} (${authShort})`;

    // Clear stale Step 2 simulator output on project switch
    if (elements.simResultBox) elements.simResultBox.classList.add('hidden');
    if (elements.simQueryInput) elements.simQueryInput.value = '';
    const simValEl = document.getElementById('simQueryValidation');
    if (simValEl) simValEl.classList.add('hidden');
    const soldChip = document.getElementById('simSoldOutChip');
    if (soldChip) {
      const soldUnit = (state.projectData.units || []).find((u) => u.status === 'SOLD_OUT');
      if (soldUnit) {
        const shortName = soldUnit.name.split('(')[0].trim();
        soldChip.textContent = `Is ${soldUnit.tower} ${shortName} available?`;
      } else {
        soldChip.textContent = 'Which units are available?';
      }
    }

    // Update Active Project Tab in Sidebar
    document.querySelectorAll('.project-tab-btn').forEach((btn) => {
      const pid = btn.getAttribute('data-project-id');
      if (pid === projectId) {
        btn.className = 'project-tab-btn w-full text-left px-2.5 py-2 rounded-md text-xs font-medium transition-colors flex items-center justify-between gap-2 bg-gray-900 text-white';
        btn.querySelector('span:last-child').className = 'w-1.5 h-1.5 rounded-full bg-emerald-400 shrink-0';
      } else {
        btn.className = 'project-tab-btn w-full text-left px-2.5 py-2 rounded-md text-xs font-medium transition-colors flex items-center justify-between gap-2 text-gray-600 hover:bg-gray-100 hover:text-gray-900';
        btn.querySelector('span:last-child').className = 'w-1.5 h-1.5 rounded-full bg-gray-300 shrink-0';
      }
    });

    // Populate Project's OWN default sales update text
    elements.updateInput.value = state.projectData.whatsapp_broadcast_text || '';
    handleInputValidation();

    // Update Preset Buttons to match project
    updatePresetButtons(projectId);

    // Reset timestamp, sidebar latency, and extractor pill on project switch
    elements.updateTimestampText.textContent = 'Last Applied: None';
    const sideLatReset = document.getElementById('sidebarLatencyValue');
    if (sideLatReset) sideLatReset.textContent = '--';
    updateExtractorPill('regex_fallback', null);

    // Reset Upload Summary card on project switch
    elements.uploadSummaryCard.classList.add('hidden');
    hideNotice();

    // Render Steps
    renderStep1View();
    renderStep2View();
    runAuditSilently();
    loadWebhookAndHistoryFeed(projectId);
  } catch (err) {
    showNotice('error', 'Network Connection Error', 'Could not connect to the local Fact Engine API.');
  } finally {
    tabBtns.forEach((b) => { b.disabled = false; });
  }
}

/**
 * Render Step 1: Sources & Updates
 */
function renderStep1View() {
  if (!state.projectData) return;

  // 1. Source Conflicts Table
  const tbody = elements.sourceConflictsTableBody;
  tbody.innerHTML = '';

  const diffs = state.projectData.reconciliation_diffs || [];
  diffs.forEach((d) => {
    const tr = document.createElement('tr');
    tr.className = 'hover:bg-gray-50 transition-colors';

    const tdType = createEl('td', 'py-2 px-2.5 font-medium text-gray-700 text-xs break-words', mapEnumLabel(d.fact_type) || 'Fact');
    const tdField = createEl('td', 'py-2 px-2.5 font-medium text-gray-900 text-xs break-words', d.field_name || '');
    const tdBrochure = createEl('td', 'py-2 px-2.5 text-red-600 line-through text-xs font-mono break-words', mapValueString(d.brochure_val) || 'N/A');
    const tdCost = createEl('td', 'py-2 px-2.5 text-gray-600 text-xs font-mono break-words', mapValueString(d.cost_sheet_val) || 'N/A');
    const tdRera = createEl('td', 'py-2 px-2.5 text-gray-700 text-xs font-mono break-words', mapValueString(d.rera_val || d.whatsapp_val) || 'N/A');
    
    const tdResolved = createEl('td', 'py-2 px-2.5 font-semibold text-emerald-800 text-xs font-mono break-words');
    const pill = createEl('span', 'px-1.5 py-0.5 bg-emerald-50 border border-emerald-200 rounded inline-block break-words', mapValueString(d.resolved_val) || '');
    tdResolved.appendChild(pill);
    
    const tdRule = createEl('td', 'py-2 px-2.5 text-[11px] text-gray-600 leading-snug break-words', d.resolution_rule || '');

    tr.appendChild(tdType);
    tr.appendChild(tdField);
    tr.appendChild(tdBrochure);
    tr.appendChild(tdCost);
    tr.appendChild(tdRera);
    tr.appendChild(tdResolved);
    tr.appendChild(tdRule);

    tbody.appendChild(tr);
  });

  // 2. Blocked Claims List (Mapped Enums)
  const blockedList = elements.blockedClaimsList;
  blockedList.innerHTML = '';

  const constraints = state.projectData.negative_constraints || [];
  if (constraints.length === 0) {
    blockedList.appendChild(createEl('p', 'text-xs text-gray-600', 'No active negative constraints.'));
  } else {
    constraints.forEach((c) => {
      const card = createEl('div', 'p-3 bg-gray-50 border border-gray-200 rounded-md flex items-start gap-3');
      
      const badgeContainer = createEl('div', 'shrink-0 mt-0.5');
      const badgeText = mapEnumLabel(c.constraint_type) || 'RERA Rule';
      const badge = createEl(
        'span', 
        'px-2 py-0.5 text-[10px] font-mono font-semibold rounded bg-red-100 text-red-800 uppercase tracking-tight whitespace-nowrap',
        badgeText
      );
      badgeContainer.appendChild(badge);

      const content = createEl('div', 'flex-1 text-xs');
      const ruleText = createEl('p', 'font-medium text-gray-900', c.rule_text || '');
      const refText = createEl('p', 'text-[11px] text-gray-600 font-mono mt-0.5', `Statutory Reference: ${c.legal_reference || 'RERA Statutory Act'}`);
      
      content.appendChild(ruleText);
      content.appendChild(refText);

      card.appendChild(badgeContainer);
      card.appendChild(content);
      blockedList.appendChild(card);
    });
  }
}

/**
 * Render Step 2: Verified Price & Voice Bot
 */
function renderStep2View() {
  if (!state.projectData || !state.projectData.units) return;

  const units = state.projectData.units;
  if (units.length === 0) return;

  // Auto-select primary unit if unset
  if (!state.selectedUnitId || !units.find((u) => u.unit_id === state.selectedUnitId)) {
    const flagship = units.find((u) => u.name && u.name.includes('3BHK')) || units[0];
    state.selectedUnitId = flagship.unit_id;
  }

  // Render Unit Selector Pills
  const pillsContainer = elements.unitSelectorPills;
  pillsContainer.innerHTML = '';

  units.forEach((u) => {
    const btn = document.createElement('button');
    const isSelected = u.unit_id === state.selectedUnitId;
    const isSoldOut = u.status === 'SOLD_OUT';

    let baseClass = 'px-3 py-1.5 rounded text-xs font-medium transition-colors flex items-center gap-1.5 whitespace-nowrap ';
    if (isSelected) {
      baseClass += 'bg-gray-900 text-white';
    } else {
      baseClass += 'bg-gray-100 text-gray-700 hover:bg-gray-200';
    }

    btn.className = baseClass;
    btn.textContent = `${u.name} (${Math.round(u.super_area_sqft)} sq ft)`;

    if (isSoldOut) {
      const soldBadge = createEl('span', 'px-1.5 py-0.2 text-[9px] font-mono bg-red-100 text-red-700 rounded whitespace-nowrap', 'Sold Out');
      btn.appendChild(soldBadge);
    }

    btn.addEventListener('click', () => {
      state.selectedUnitId = u.unit_id;
      renderPricingDetails();
      renderStep2View();
    });

    pillsContainer.appendChild(btn);
  });

  renderPricingDetails();
}

/**
 * Render Details for Selected Unit (Fixes Bug 3: Dynamic EDC/IFMS per sq ft)
 */
function renderPricingDetails() {
  const unit = state.projectData.units.find((u) => u.unit_id === state.selectedUnitId);
  if (!unit) return;

  const p = unit.pricing;

  // Status indicator
  elements.unitStatusIndicator.textContent = unit.status === 'SOLD_OUT' ? 'Sold Out (RERA Section 12)' : 'Verified Complete';
  elements.unitStatusIndicator.className = unit.status === 'SOLD_OUT' ? 'text-[11px] font-mono font-semibold text-red-600 whitespace-nowrap' : 'text-[11px] font-mono text-gray-600 whitespace-nowrap';

  // Metrics
  elements.metricAllInclusiveINR.textContent = p.formatted_inr;
  elements.metricAllInclusiveCrores.textContent = `(${p.formatted_crores})`;
  elements.metricCarpetArea.textContent = `${unit.carpet_area_sqft.toLocaleString('en-IN', {minimumFractionDigits: 1, maximumFractionDigits: 1})} sq ft`;
  elements.metricBalconyArea.textContent = `${unit.balcony_area_sqft.toLocaleString('en-IN', {minimumFractionDigits: 1, maximumFractionDigits: 1})} sq ft`;
  elements.metricLoadingPct.textContent = `${unit.loading_percentage.toFixed(1)}% Loading`;
  elements.metricEfficiencyPct.textContent = `${unit.carpet_efficiency_percentage.toFixed(1)}% Efficiency`;
  elements.metricBspRate.textContent = `₹${p.bsp_rate_sqft.toLocaleString('en-IN')} / sq ft`;

  // Compute dynamic rates per sq ft & regulator
  const edcRateSqft = Math.round(p.edc_idc_total / unit.super_area_sqft);
  const ifmsRateSqft = Math.round(p.ifms_total / unit.super_area_sqft);
  const authShort = (state.projectData.rera_registration_number || '').includes('UPRERA') ? 'UP RERA' : 'HARERA';
  const openParkingNoteEl = document.getElementById('openParkingPolicyNote');
  if (openParkingNoteEl) {
    openParkingNoteEl.textContent = `Supreme Court of India (Nahalchand Laloochand) & ${authShort} rules prohibit sale of open bays as independent units.`;
  }

  // Itemized Cost Table
  const tbody = elements.itemizedCostTableBody;
  tbody.innerHTML = '';

  const rows = [
    { name: 'Base Sale Price (BSP)', basis: `${unit.super_area_sqft} sq ft Super Area`, rate: `₹${p.bsp_rate_sqft.toLocaleString('en-IN')}/sq ft`, amount: p.bsp_total, remark: 'Commercial rate directive' },
    { name: 'External & Internal Dev Charges (EDC/IDC)', basis: `${unit.super_area_sqft} sq ft`, rate: `₹${edcRateSqft}/sq ft`, amount: p.edc_idc_total, remark: 'Statutory government charges' },
    { name: 'Reserved Covered Car Parking', basis: '1 Reserved Covered Bay', rate: `₹${p.car_parking_total.toLocaleString('en-IN')}`, amount: p.car_parking_total, remark: 'Sanctioned private covered bay' },
    { name: 'Open Car Parking', basis: 'Common Area Allotment', rate: '₹0 (Not Saleable)', amount: 0, remark: `${authShort} Rules & Supreme Court (Nahalchand Laloochand)` },
    { name: 'Clubhouse Membership Charges', basis: 'Club Facility Right', rate: `₹${p.club_total.toLocaleString('en-IN')}`, amount: p.club_total, remark: 'Mandatory amenity charge' },
    { name: 'Interest Free Maintenance Security (IFMS)', basis: `${unit.super_area_sqft} sq ft`, rate: `₹${ifmsRateSqft}/sq ft`, amount: p.ifms_total, remark: 'Refundable sinking deposit' },
    { name: 'Subtotal Before Statutory Taxes', basis: 'Sum of all components', rate: 'Net', amount: p.subtotal_before_tax, remark: 'Taxable supply value (GST excl. IFMS)' },
    { name: 'Goods & Services Tax (GST 5%)', basis: '5.0% on Subtotal (excl. IFMS)', rate: '5%', amount: p.gst_amount, remark: 'RERA compliant residential rate' },
    { name: 'Stamp Duty & Registration (7%)', basis: '7.0% on Subtotal', rate: '7%', amount: p.stamp_duty_amount, remark: 'State Revenue Authority estimate' },
    { name: 'Final All-Inclusive Amount', basis: 'Subtotal + Taxes', rate: 'Grand Total', amount: p.total_all_inclusive, remark: 'Legally complete quote' },
  ];

  rows.forEach((r, idx) => {
    const tr = document.createElement('tr');
    const isTotal = idx === rows.length - 1;
    const isSubtotal = idx === 6;
    const isOpenParking = r.name.includes('Open Car Parking');

    if (isTotal) {
      tr.className = 'bg-gray-100 font-bold text-gray-900 border-t-2 border-gray-300';
    } else if (isSubtotal) {
      tr.className = 'bg-gray-50 font-semibold text-gray-900';
    } else {
      tr.className = 'hover:bg-gray-50 transition-colors';
    }

    const tdName = createEl('td', 'py-2 px-3 font-sans text-xs', r.name);
    const tdBasis = createEl('td', 'py-2 px-3 text-[11px] text-gray-600 whitespace-nowrap', r.basis);
    const tdRate = createEl('td', 'py-2 px-3 text-[11px] text-gray-600 whitespace-nowrap', r.rate);
    
    const tdAmt = createEl('td', 'py-2 px-3 text-right tabular-nums text-xs font-semibold whitespace-nowrap');
    if (isOpenParking) {
      tdAmt.textContent = '₹0';
      tdAmt.className += ' text-emerald-700';
    } else {
      tdAmt.textContent = `₹${r.amount.toLocaleString('en-IN')}`;
    }

    const tdRemark = createEl('td', 'py-2 px-3 text-[11px] text-gray-600 font-sans', r.remark);

    tr.appendChild(tdName);
    tr.appendChild(tdBasis);
    tr.appendChild(tdRate);
    tr.appendChild(tdAmt);
    tr.appendChild(tdRemark);

    tbody.appendChild(tr);
  });

  // Voice Agent Output (Exact Rupees + Explicit Spoken Rounding + Sold-Out Warning)
  elements.phoneticSpeechString.textContent = `"${p.phonetic_speech_text.trim()}"`;

  const soldPrefix = unit.status === 'SOLD_OUT' ? 'Warning: This unit is SOLD OUT and unavailable for booking. ' : '';
  const scriptText = `${soldPrefix}The exact all-inclusive price for the ${unit.name} unit is ${p.formatted_inr} (spoken: ${p.phonetic_speech_text.trim()}). This includes base price, covered parking, club charges, and all statutory taxes. Open parking cannot be sold by law.`;
  elements.conversationalVoiceScript.textContent = `"${scriptText.trim()}"`;

  // Simulator Placeholder update matching unit
  elements.simQueryInput.placeholder = `Ask about ${unit.name} pricing, ${unit.carpet_area_sqft} sq ft carpet area, possession, or parking...`;
}

/**
 * Handle Live Price & Inventory Update Input Validation
 */
function handleInputValidation(opts = {}) {
  const text = elements.updateInput.value;
  const len = text.length;
  elements.charCounter.textContent = `${len} / 2000`;

  const trimmed = text.trim();
  const isEmpty = trimmed.length === 0;

  elements.applyUpdateBtn.disabled = isEmpty || state.isApplyingUpdate;

  if (isEmpty) {
    elements.updateValidationInline.textContent = opts.silentEmpty ? '' : 'Enter a price or inventory update before applying.';
  } else if (len > 2000) {
    elements.updateValidationInline.textContent = 'Update text exceeds maximum 2,000 characters.';
  } else {
    elements.updateValidationInline.textContent = '';
  }
}

/**
 * Apply Price & Inventory Update (POST /api/v1/projects/{id}/recompile)
 */
async function applyPriceUpdate() {
  const rawText = elements.updateInput.value.trim();
  if (!rawText || state.isApplyingUpdate) return;

  state.isApplyingUpdate = true;
  elements.applyUpdateBtn.disabled = true;
  elements.applyBtnSpinner.classList.remove('hidden');
  elements.applyBtnText.textContent = 'Applying...';
  hideNotice();

  let hadApiError = false;
  try {
    const q = state.canonicalMode ? '?canonical=true' : '';
    const resp = await fetch(`/api/v1/projects/${state.currentProjectId}/recompile${q}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ bulletin_text: rawText })
    });

    const data = await resp.json();

    if (!resp.ok) {
      hadApiError = true;
      elements.updateValidationInline.textContent = data.message || 'Update failed.';
      showNotice('error', `Error (${data.error_code || 'ERR_RECOMPILATION'})`, data.message || 'Update failed.');
      showToast(data.message || 'Update failed.', 'error');
      return;
    }

    if (data.status === 'no_change' || data.status === 'needs_review') {
      showNotice(
        'neutral',
        data.status === 'needs_review' ? 'Needs Review' : 'No Changes Detected',
        data.message || 'No recognizable price revision, scheme withdrawal, or inventory status detected in text.'
      );
      showToast(data.status === 'needs_review' ? 'Ambiguous update flagged for review. Existing facts unchanged.' : 'No recognizable changes detected. Existing facts unchanged.', 'warning');
      return;
    }

    if (data.status === 'warning' && data.statutory_override_blocked) {
      const blockedList = Array.isArray(data.blocked_claims) && data.blocked_claims.length
        ? data.blocked_claims.join('; ')
        : (data.statutory_warning || data.message || 'RERA statutory facts cannot be altered.');
      const inlineRera = document.getElementById('inlineReraBlockBanner');
      const inlineReraText = document.getElementById('inlineReraBlockText');
      if (inlineRera && inlineReraText) {
        inlineReraText.textContent = blockedList;
        inlineRera.classList.remove('hidden');
      }
      showNotice('warning', 'Statutory Override Blocked', blockedList);
      showToast(`RERA blocked: ${blockedList}`, 'warning');
    } else {
      const inlineRera = document.getElementById('inlineReraBlockBanner');
      if (inlineRera) inlineRera.classList.add('hidden');
      showNotice('success', 'Update Applied Successfully', `Facts updated in SQLite. Active base rate is now ₹${data.active_bsp_rate_sqft.toLocaleString('en-IN')}/sq ft.`);
      showToast(`Applied! Base rate is now ₹${data.active_bsp_rate_sqft.toLocaleString('en-IN')}/sq ft.`, 'success');

      // Update applied timestamp only when facts were modified
      const now = new Date();
      elements.updateTimestampText.textContent = `Last Applied: ${now.toLocaleTimeString('en-IN', {hour: '2-digit', minute:'2-digit', second:'2-digit', hour12: true}).toUpperCase()}`;
    }

    // Update Extractor status badge & sidebar latency
    updateExtractorPill(data.extractor_used, data.extraction_ms);
    const sideLat = document.getElementById('sidebarLatencyValue');
    if (sideLat && typeof data.extraction_ms === 'number') {
      sideLat.textContent = `${data.extraction_ms}ms`;
    }

    // Refresh Project Data from response
    state.projectData.active_bsp_rate_sqft = data.active_bsp_rate_sqft;
    state.projectData.reconciliation_diffs = data.reconciliation_diffs;
    state.projectData.negative_constraints = data.negative_constraints;
    state.projectData.units = data.units;

    renderStep1View();
    renderStep2View();
    runAuditSilently();
    loadWebhookAndHistoryFeed(state.currentProjectId);
  } catch (err) {
    showNotice('error', 'Network Timeout / Error', 'Request failed or timed out while applying update.');
    showToast('Network request timed out.', 'error');
  } finally {
    state.isApplyingUpdate = false;
    elements.applyUpdateBtn.disabled = false;
    elements.applyBtnSpinner.classList.add('hidden');
    elements.applyBtnText.textContent = 'Apply Update';
    if (!hadApiError) handleInputValidation();
  }
}

/**
 * Handle File Upload (POST /api/v1/projects/{id}/upload)
 */
async function handleFileUpload(file) {
  if (!file || state.isUploadingFile) return;

  state.isUploadingFile = true;
  hideNotice();
  if (elements.uploadSummaryCard) elements.uploadSummaryCard.classList.add('hidden');

  // Progressive upload pipeline telemetry
  if (elements.uploadPipelineCard) {
    elements.uploadPipelineCard.classList.remove('hidden');
    elements.uploadPipelineStageTitle.textContent = '1. Ingesting In-Memory Byte Stream...';
    elements.uploadPipelinePercent.textContent = '30%';
    elements.uploadProgressBar.style.width = '30%';
    elements.pipelineStep1Dot.className = 'w-1.5 h-1.5 rounded-full bg-emerald-500 shrink-0';
    elements.pipelineStep2Dot.className = 'w-1.5 h-1.5 rounded-full bg-amber-500 shrink-0';
    elements.pipelineStep3Dot.className = 'w-1.5 h-1.5 rounded-full bg-gray-300 shrink-0';
  }

  showToast(`Uploading and parsing ${file.name}...`, 'info');

  const stageTimer = setTimeout(() => {
    if (state.isUploadingFile && elements.uploadPipelineCard) {
      elements.uploadPipelineStageTitle.textContent = '2. Extracting Tables & Key-Value Pairs...';
      elements.uploadPipelinePercent.textContent = '65%';
      elements.uploadProgressBar.style.width = '65%';
      elements.pipelineStep2Dot.className = 'w-1.5 h-1.5 rounded-full bg-emerald-500 shrink-0';
      elements.pipelineStep3Dot.className = 'w-1.5 h-1.5 rounded-full bg-amber-500 shrink-0';
    }
  }, 250);

  try {
    const arrayBuffer = await file.arrayBuffer();
    const resp = await fetch(`/api/v1/projects/${state.currentProjectId}/upload?filename=${encodeURIComponent(file.name)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/octet-stream' },
      body: arrayBuffer
    });

    clearTimeout(stageTimer);
    const data = await resp.json();

    if (!resp.ok) {
      if (elements.uploadPipelineCard) elements.uploadPipelineCard.classList.add('hidden');
      showNotice('error', `Upload Rejected (${data.error_code || 'ERR_UPLOAD'})`, data.message || 'File upload rejected.');
      showToast(data.message || 'Upload failed.', 'error');
      return;
    }

    // Step 3 telemetry
    if (elements.uploadPipelineCard) {
      elements.uploadPipelineStageTitle.textContent = '3. RERA Reconciliation Complete';
      elements.uploadPipelinePercent.textContent = '100%';
      elements.uploadProgressBar.style.width = '100%';
      elements.pipelineStep3Dot.className = 'w-1.5 h-1.5 rounded-full bg-emerald-500 shrink-0';
    }

    await new Promise((r) => setTimeout(r, 300));
    if (elements.uploadPipelineCard) elements.uploadPipelineCard.classList.add('hidden');

    // Render Post-Upload Summary Card
    renderUploadSummary(data);

    // Update Project facts
    if (data.project) {
      state.projectData = data.project;
      renderStep1View();
      renderStep2View();
      runAuditSilently();
      loadWebhookAndHistoryFeed(state.currentProjectId);
    }

    showToast(`Successfully parsed ${file.name}!`, 'success');
  } catch (err) {
    clearTimeout(stageTimer);
    if (elements.uploadPipelineCard) elements.uploadPipelineCard.classList.add('hidden');
    showNotice('error', 'Upload Network Error', 'Failed to upload or parse document.');
    showToast('Failed to upload file.', 'error');
  } finally {
    state.isUploadingFile = false;
    elements.fileUploadInput.value = '';
  }
}

/**
 * Render Post-Upload Summary Card
 */
function renderUploadSummary(data) {
  const card = elements.uploadSummaryCard;
  card.classList.remove('hidden');

  elements.uploadSummaryFilename.textContent = data.file_parsed.filename;
  elements.uploadSummaryType.textContent = (data.file_parsed.file_type || '').toUpperCase();
  elements.uploadSummaryExtractor.textContent = data.file_parsed.extractor_used;

  // Extracted Fields Table
  const tbody = elements.uploadExtractedFieldsBody;
  tbody.innerHTML = '';

  (data.extracted_fields || []).forEach((f) => {
    const tr = document.createElement('tr');
    tr.className = 'hover:bg-gray-50';

    const tdField = createEl('td', 'py-2 px-3 font-medium text-gray-900', f.field);
    const tdVal = createEl('td', 'py-2 px-3 text-gray-700', f.source_value);
    const tdTier = createEl('td', 'py-2 px-3 text-gray-600 whitespace-nowrap', f.tier);
    
    const tdStatus = createEl('td', 'py-2 px-3 whitespace-nowrap');
    const isBlocked = f.status.includes('BLOCKED');
    const badge = createEl(
      'span',
      `px-2 py-0.5 rounded text-[10px] font-semibold ${isBlocked ? 'bg-red-100 text-red-800' : 'bg-emerald-100 text-emerald-800'}`,
      isBlocked ? 'Blocked by RERA' : 'Accepted'
    );
    tdStatus.appendChild(badge);

    const tdReason = createEl('td', 'py-2 px-3 text-[11px] text-gray-600 font-sans', f.reason);

    tr.appendChild(tdField);
    tr.appendChild(tdVal);
    tr.appendChild(tdTier);
    tr.appendChild(tdStatus);
    tr.appendChild(tdReason);

    tbody.appendChild(tr);
  });

  // Accepted & Blocked Lists
  elements.uploadAcceptedChangesList.innerHTML = '';
  (data.accepted_changes || []).forEach((c) => {
    const li = createEl('li', 'flex items-center gap-1.5', c);
    elements.uploadAcceptedChangesList.appendChild(li);
  });

  elements.uploadBlockedChangesList.innerHTML = '';
  (data.blocked_changes || []).forEach((b) => {
    const li = createEl('li', 'flex items-center gap-1.5', b);
    elements.uploadBlockedChangesList.appendChild(li);
  });
}

/**
 * Reset Project Fixtures to Baseline
 */
async function resetProjectFixtures() {
  hideNotice();
  const inlineRera = document.getElementById('inlineReraBlockBanner');
  if (inlineRera) inlineRera.classList.add('hidden');
  elements.updateInput.value = '';
  handleInputValidation({ silentEmpty: true });
  try {
    const q = state.canonicalMode ? '?canonical=true' : '';
    const resp = await fetch(`/api/v1/projects/${state.currentProjectId}/reset${q}`, { method: 'POST' });
    const data = await resp.json();
    if (data.status === 'success') {
      state.projectData = data.project;
      elements.updateInput.value = '';
      handleInputValidation({ silentEmpty: true });
      elements.updateTimestampText.textContent = 'Last Applied: None';
      updateExtractorPill('regex_fallback', null);
      elements.uploadSummaryCard.classList.add('hidden');
      renderStep1View();
      renderStep2View();
      runAuditSilently();
      loadWebhookAndHistoryFeed(state.currentProjectId);
      showToast('Project reset to baseline fixtures.', 'info');
    }
  } catch (err) {
    showToast('Failed to reset project fixtures.', 'error');
  }
}

/**
 * Ask a Buyer Question Simulator (Fixes Bug 1: Carpet Area Routing Bug)
 */
async function simulateQuestion(questionText) {
  elements.simQueryInput.value = questionText;
  if (elements.simResultBox) elements.simResultBox.classList.remove('hidden');
  
  // Call backend deterministic simulator endpoint
  try {
    const q = state.canonicalMode ? '?canonical=true' : '';
    const resp = await fetch(`/api/v1/projects/${state.currentProjectId}/query${q}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        question: questionText,
        unit_id: state.selectedUnitId
      })
    });

    if (resp.ok) {
      const data = await resp.json();
      elements.simAnswerText.textContent = `"${data.answer}"`;
      elements.simSourceCitation.firstElementChild.textContent = `Authority: ${data.citation}`;
      elements.simLatencyBadge.textContent = data.badge;
      const sideLat = document.getElementById('sidebarLatencyValue');
      if (sideLat && typeof data.latency_ms === 'number') {
        sideLat.textContent = `${data.latency_ms}ms`;
      }

      if (data.is_blocked) {
        elements.simLatencyBadge.className = 'text-[10px] font-mono text-amber-800 bg-amber-50 border border-amber-200 px-2 py-0.5 rounded whitespace-nowrap';
      } else {
        elements.simLatencyBadge.className = 'text-[10px] font-mono text-emerald-700 bg-emerald-50 border border-emerald-200 px-2 py-0.5 rounded whitespace-nowrap';
      }
      return;
    }
    const errData = await resp.json().catch(() => ({}));
    elements.simAnswerText.textContent = errData.message || `Query engine error (HTTP ${resp.status}).`;
    elements.simSourceCitation.firstElementChild.textContent = 'Authority: Error';
    elements.simLatencyBadge.textContent = `HTTP ${resp.status}`;
    elements.simLatencyBadge.className = 'text-[10px] font-mono text-rose-800 bg-rose-50 border border-rose-200 px-2 py-0.5 rounded whitespace-nowrap';
  } catch (err) {
    elements.simAnswerText.textContent = 'Unable to reach the backend query engine. Please check that the server is running and try again.';
    elements.simSourceCitation.firstElementChild.textContent = 'Authority: Connection Error';
    elements.simLatencyBadge.textContent = 'Error';
    elements.simLatencyBadge.className = 'text-[10px] font-mono text-red-800 bg-red-50 border border-red-200 px-2 py-0.5 rounded whitespace-nowrap';
  }
}

/**
 * Run Compliance Audit (POST /api/v1/audit/run)
 */
async function runAudit() {
  elements.runAuditBtn.disabled = true;
  const originalText = elements.runAuditBtn.querySelector('span').textContent;
  elements.runAuditBtn.querySelector('span').textContent = 'Auditing...';

  try {
    const q = state.canonicalMode ? '&canonical=true' : '';
    const resp = await fetch(`/api/v1/audit/run?project_id=${state.currentProjectId}${q}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ project_id: state.currentProjectId })
    });

    const data = await resp.json();
    if (data.status === 'success') {
      state.auditData = data.benchmark;
      renderAuditTable();
      const b = data.benchmark;
      const sideLat = document.getElementById('sidebarLatencyValue');
      if (sideLat && typeof b.duration_ms === 'number') {
        sideLat.textContent = `${b.duration_ms}ms`;
      }
      const allGreen = b.passed === b.total_tests;
      showToast(
        `Compliance audit: ${b.passed} / ${b.total_tests} assertions passed.`,
        allGreen ? 'success' : 'warning'
      );
    }
  } catch (err) {
    showNotice('error', 'Audit Execution Failed', 'Failed to execute 20-question compliance benchmark.');
    showToast('Audit run failed.', 'error');
  } finally {
    elements.runAuditBtn.disabled = false;
    elements.runAuditBtn.querySelector('span').textContent = originalText;
  }
}

/**
 * Run Audit Silently in Background
 */
async function runAuditSilently() {
  try {
    const q = state.canonicalMode ? '&canonical=true' : '';
    const resp = await fetch(`/api/v1/audit/run?project_id=${state.currentProjectId}${q}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ project_id: state.currentProjectId })
    });
    const data = await resp.json();
    if (data.status === 'success') {
      state.auditData = data.benchmark;
      renderAuditTable();
    }
  } catch (err) {
    // silent fallback
  }
}

/**
 * Render Audit Table
 */
function renderAuditTable() {
  if (!state.auditData) return;

  const b = state.auditData;
  const passed = b.passed_count ?? b.passed ?? 0;
  const total = b.total_count ?? b.total_tests ?? 20;
  const execMs = b.duration_ms ?? b.execution_time_ms ?? b.execution_ms ?? 0;

  elements.auditScoreText.textContent = `${passed} / ${total} Tests Passed`;
  elements.auditLatencyText.textContent = `Execution Time: ${typeof execMs === 'number' ? execMs.toFixed(1) : execMs}ms`;
  const sidebarBadge = document.getElementById('sidebarAuditBadge');
  if (sidebarBadge) {
    sidebarBadge.textContent = `${passed}/${total}`;
    sidebarBadge.className = passed === total
      ? 'px-1.5 py-0.5 text-[10px] font-mono bg-emerald-100 text-emerald-800 rounded whitespace-nowrap'
      : 'px-1.5 py-0.5 text-[10px] font-mono bg-amber-100 text-amber-800 rounded whitespace-nowrap';
  }

  const tbody = elements.auditTableBody;
  tbody.innerHTML = '';

  const testList = b.tests || b.results || [];
  const filteredList = state.selectedAuditCategory === 'ALL'
    ? testList
    : testList.filter((r) => r.category === state.selectedAuditCategory);

  filteredList.forEach((r) => {
    const tr = document.createElement('tr');
    tr.className = 'hover:bg-gray-50 transition-colors align-top';

    const testId = r.id || r.test_id || '';
    const cat = r.category || '';
    const title = r.title || r.question || '';
    const why = r.why_it_matters || r.assertion_details || '';
    const tested = r.what_tested || r.question || '';
    const exp = r.expected || r.expected_behavior || r.expected_truth || '';
    const act = r.actual || r.emitted_response || r.actual_response || '';
    const isPass = typeof r.passed === 'boolean' ? r.passed : (r.status || 'PASS').toUpperCase() === 'PASS';

    const tdCheck = createEl('td', 'py-2.5 px-3 min-w-[180px]');
    tdCheck.appendChild(createEl('div', 'text-[10px] font-mono text-gray-600', `${testId} · ${cat}`));
    tdCheck.appendChild(createEl('div', 'text-xs font-semibold text-gray-900 mt-0.5', title));

    const tdWhy = createEl('td', 'py-2.5 px-3 text-xs text-gray-600 max-w-xs', why);

    const tdDetails = createEl('td', 'py-2.5 px-3 text-[11px] space-y-1 max-w-md');
    tdDetails.appendChild(createEl('div', 'text-gray-700', `Input: ${tested}`));
    tdDetails.appendChild(createEl('div', 'text-gray-600 font-mono', `Expected: ${exp}`));
    tdDetails.appendChild(createEl('div', 'text-gray-900 font-mono line-clamp-2', `Actual: ${act}`));

    const tdStatus = createEl('td', 'py-2.5 px-3 text-center whitespace-nowrap');
    const badge = createEl(
      'span',
      isPass
        ? 'inline-flex items-center px-2 py-0.5 rounded text-[11px] font-medium font-mono bg-emerald-50 text-emerald-800 border border-emerald-200 whitespace-nowrap'
        : 'inline-flex items-center px-2 py-0.5 rounded text-[11px] font-medium font-mono bg-rose-50 text-rose-800 border border-rose-200 whitespace-nowrap',
      isPass ? 'Passed' : 'Failed'
    );
    tdStatus.appendChild(badge);

    tr.appendChild(tdCheck);
    tr.appendChild(tdWhy);
    tr.appendChild(tdDetails);
    tr.appendChild(tdStatus);

    tbody.appendChild(tr);
  });
}

/**
 * Export Audit JSON
 */
function exportAuditJson() {
  if (!state.auditData) return;
  const jsonStr = JSON.stringify(state.auditData, null, 2);
  const blob = new Blob([jsonStr], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `huvo_rera_audit_${state.currentProjectId}.json`;
  a.click();
  URL.revokeObjectURL(url);
  showToast('Audit report downloaded as JSON.', 'info');
}

/**
 * Copy Voice Agent Output to Clipboard
 */
function copyVoiceOutput() {
  const text = elements.conversationalVoiceScript.textContent.replace(/^"|"$/g, '');
  navigator.clipboard.writeText(text).then(() => {
    elements.copyVoiceBtnText.textContent = 'Copied';
    showToast('Voice agent output copied to clipboard!', 'info');
    setTimeout(() => {
      elements.copyVoiceBtnText.textContent = 'Copy Output';
    }, 1500);
  });
}

/**
 * Event Listeners Initialization
 */
function initEventListeners() {
  // Guided 3-Step Navigation Tabs
  elements.viewBtnStep1.addEventListener('click', () => switchView('step1'));
  elements.viewBtnStep2.addEventListener('click', () => switchView('step2'));
  elements.viewBtnStep3.addEventListener('click', () => switchView('step3'));
  elements.goToStep2Btn.addEventListener('click', () => switchView('step2'));
  elements.goToStep3Btn.addEventListener('click', () => switchView('step3'));

  // Mobile menu
  elements.mobileMenuBtn.addEventListener('click', openMobileMenu);
  elements.mobileBackdrop.addEventListener('click', closeMobileMenu);

  // Notice Banner close
  elements.closeNoticeBtn.addEventListener('click', hideNotice);
  const closeInlineReraBtn = document.getElementById('closeInlineReraBlockBtn');
  if (closeInlineReraBtn) {
    closeInlineReraBtn.addEventListener('click', () => {
      const inlineRera = document.getElementById('inlineReraBlockBanner');
      if (inlineRera) inlineRera.classList.add('hidden');
    });
  }

  // Reset Project button
  elements.resetProjectBtn.addEventListener('click', resetProjectFixtures);

  // File Upload Dropzone
  elements.fileDropzone.addEventListener('click', () => {
    elements.fileUploadInput.click();
  });

  elements.fileUploadInput.addEventListener('change', (e) => {
    if (e.target.files && e.target.files[0]) {
      handleFileUpload(e.target.files[0]);
    }
  });

  // Drag and drop handlers
  elements.fileDropzone.addEventListener('dragover', (e) => {
    e.preventDefault();
    elements.fileDropzone.classList.add('border-gray-900', 'bg-gray-100');
  });

  elements.fileDropzone.addEventListener('dragleave', () => {
    elements.fileDropzone.classList.remove('border-gray-900', 'bg-gray-100');
  });

  elements.fileDropzone.addEventListener('drop', (e) => {
    e.preventDefault();
    elements.fileDropzone.classList.remove('border-gray-900', 'bg-gray-100');
    if (e.dataTransfer.files && e.dataTransfer.files[0]) {
      handleFileUpload(e.dataTransfer.files[0]);
    }
  });

  // Update box
  elements.updateInput.addEventListener('input', handleInputValidation);
  elements.applyUpdateBtn.addEventListener('click', applyPriceUpdate);

  // Preset buttons
  elements.presetHikeBtn.addEventListener('click', () => {
    const preset = PROJECT_PRESETS[state.currentProjectId] || PROJECT_PRESETS['PRJ-GGM-79'];
    elements.updateInput.value = preset.hike1;
    handleInputValidation();
  });
  elements.presetHike2Btn.addEventListener('click', () => {
    const preset = PROJECT_PRESETS[state.currentProjectId] || PROJECT_PRESETS['PRJ-GGM-79'];
    elements.updateInput.value = preset.hike2;
    handleInputValidation();
  });

  // Step 3 Category Filter Buttons
  if (elements.auditCategoryPills) {
    elements.auditCategoryPills.querySelectorAll('.audit-filter-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        const cat = btn.getAttribute('data-category');
        state.selectedAuditCategory = cat;
        elements.auditCategoryPills.querySelectorAll('.audit-filter-btn').forEach((b) => {
          if (b.getAttribute('data-category') === cat) {
            b.className = 'audit-filter-btn px-3 min-h-[36px] py-1.5 inline-flex items-center text-xs font-medium rounded transition-colors bg-gray-900 text-white';
          } else {
            b.className = 'audit-filter-btn px-3 min-h-[36px] py-1.5 inline-flex items-center text-xs font-medium rounded transition-colors bg-gray-100 text-gray-700 hover:bg-gray-200';
          }
        });
        renderAuditTable();
      });
    });
  }

  // Project selector
  document.querySelectorAll('.project-tab-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const pid = btn.getAttribute('data-project-id');
      if (pid && pid !== state.currentProjectId) {
        loadProject(pid);
      }
    });
  });

  // Voice copy button
  elements.copyVoiceTextBtn.addEventListener('click', copyVoiceOutput);

  // Simulator preset prompts
  document.querySelectorAll('.sim-prompt-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      simulateQuestion(btn.textContent.trim());
    });
  });

  const simValEl = document.getElementById('simQueryValidation');
  elements.simQuerySubmitBtn.addEventListener('click', () => {
    const val = elements.simQueryInput.value.trim();
    if (!val) {
      if (simValEl) {
        simValEl.textContent = 'Enter a buyer question before asking.';
        simValEl.classList.remove('hidden');
      }
      return;
    }
    if (simValEl) simValEl.classList.add('hidden');
    simulateQuestion(val);
  });

  elements.simQueryInput.addEventListener('input', () => {
    if (simValEl && elements.simQueryInput.value.trim()) simValEl.classList.add('hidden');
  });

  elements.simQueryInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      const val = elements.simQueryInput.value.trim();
      if (!val) {
        if (simValEl) {
          simValEl.textContent = 'Enter a buyer question before asking.';
          simValEl.classList.remove('hidden');
        }
        return;
      }
      if (simValEl) simValEl.classList.add('hidden');
      simulateQuestion(val);
    }
  });

  // Compliance Audit buttons
  elements.runAuditBtn.addEventListener('click', runAudit);
  elements.exportAuditJsonBtn.addEventListener('click', exportAuditJson);

  // Live Webhook & Price History refresh & auto-poll controls
  const refreshWebhookBtn = document.getElementById('refreshWebhookBtn');
  if (refreshWebhookBtn) {
    refreshWebhookBtn.addEventListener('click', () => {
      loadWebhookAndHistoryFeed(state.currentProjectId);
    });
  }
  const autoRefreshToggle = document.getElementById('webhookAutoRefresh');
  let webhookPollTimer = null;
  function syncWebhookPoll() {
    if (webhookPollTimer) {
      clearInterval(webhookPollTimer);
      webhookPollTimer = null;
    }
    if (autoRefreshToggle && autoRefreshToggle.checked) {
      webhookPollTimer = setInterval(() => {
        loadWebhookAndHistoryFeed(state.currentProjectId);
      }, 10000);
    }
  }
  if (autoRefreshToggle) {
    autoRefreshToggle.addEventListener('change', syncWebhookPoll);
    syncWebhookPoll();
  }

  const canonicalModeToggle = document.getElementById('canonicalModeToggle');
  const canonicalSyncStatus = document.getElementById('canonicalSyncStatus');
  if (canonicalModeToggle) {
    canonicalModeToggle.addEventListener('change', () => {
      const prevUnitId = state.selectedUnitId;
      state.canonicalMode = canonicalModeToggle.checked;
      if (canonicalSyncStatus) {
        canonicalSyncStatus.textContent = state.canonicalMode ? '(Canonical)' : '(Session)';
        canonicalSyncStatus.className = state.canonicalMode
          ? 'text-[10px] font-mono text-emerald-700 font-semibold'
          : 'text-[10px] font-mono text-gray-500';
      }
      showToast(
        state.canonicalMode
          ? 'Live Webhook Sync ON — reading canonical store.'
          : 'Live Webhook Sync OFF — using isolated session.',
        'info'
      );
      loadProject(state.currentProjectId, { preserveUnitId: prevUnitId });
    });
  }
}

function formatEpochTime(epochSec) {
  if (!epochSec) return '—';
  const d = new Date(Number(epochSec) * 1000);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: true }).toUpperCase();
}

async function loadWebhookAndHistoryFeed(projectId) {
  const storageBadge = document.getElementById('webhookStorageModeBadge');
  const bspBadge = document.getElementById('webhookCanonicalBspBadge');
  const lastUpdatedEl = document.getElementById('webhookLastUpdated');
  const eventsList = document.getElementById('webhookEventsList');
  const historyBody = document.getElementById('priceHistoryBody');
  if (!eventsList || !historyBody) return;

  try {
    const hQuery = state.canonicalMode ? 'canonical=true&limit=12' : 'limit=12';
    const eQuery = state.canonicalMode ? 'canonical=true&' : '';
    const sessionHeaders = SESSION_ID ? { 'X-Session-ID': SESSION_ID } : {};
    const [eventsResp, historyResp] = await Promise.all([
      fetch(`/api/v1/webhooks/whatsapp/events?${eQuery}limit=8&project_id=${encodeURIComponent(projectId)}`, { headers: sessionHeaders }),
      fetch(`/api/v1/projects/${encodeURIComponent(projectId)}/history?${hQuery}`, { headers: sessionHeaders }),
    ]);

    if (eventsResp.ok) {
      const evData = await eventsResp.json();
      if (storageBadge) {
        storageBadge.className = 'hidden';
        storageBadge.textContent = '';
      }
      if (bspBadge) {
        const sessionBsp = state.projectData && state.projectData.project_id === projectId
          ? state.projectData.active_bsp_rate_sqft
          : null;
        const bsp = state.canonicalMode
          ? evData.canonical_bsp_rate_sqft
          : (sessionBsp != null ? sessionBsp : evData.canonical_bsp_rate_sqft);
        const projLabel = evData.project_name || projectId;
        bspBadge.textContent = bsp != null ? `${projLabel} · BSP: ₹${Number(bsp).toLocaleString('en-IN')}/sq ft` : `${projLabel} · BSP: —`;
      }
      if (lastUpdatedEl) {
        lastUpdatedEl.textContent = `Updated: ${new Date().toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: true }).toUpperCase()}`;
      }

      eventsList.innerHTML = '';
      const events = evData.events || [];
      const pending = evData.pending_actions || [];
      if (events.length === 0 && pending.length === 0) {
        eventsList.appendChild(createEl('div', 'p-3 bg-gray-50 border border-gray-200 rounded text-gray-600', 'No inbound WhatsApp webhook events recorded yet.'));
      } else {
        pending.slice(0, 3).forEach((p) => {
          const row = createEl('div', 'p-2.5 bg-amber-50/60 border border-amber-200 rounded flex items-center justify-between gap-2');
          const left = createEl('div', 'min-w-0');
          left.appendChild(createEl('div', 'font-medium text-gray-900 truncate', `${p.project_name || p.project_id} · ${p.field_name} -> ₹${p.new_value_dec}`));
          left.appendChild(createEl('div', 'text-[11px] text-gray-600', `${p.sender_masked || 'Builder'} · ${formatEpochTime(p.created_at)}`));
          const badge = createEl('span', 'px-1.5 py-0.5 rounded text-[10px] font-semibold bg-amber-100 text-amber-800 shrink-0', p.status || 'PENDING');
          row.appendChild(left);
          row.appendChild(badge);
          eventsList.appendChild(row);
        });

        events.slice(0, 6).forEach((ev) => {
          const row = createEl('div', 'p-2.5 bg-gray-50 border border-gray-200 rounded space-y-1');
          const line1 = createEl('div', 'flex items-center justify-between gap-2');
          const summaryText = ev.summary || ev.raw_text || ev.outcome_label || ev.outcome || 'Webhook event';
          line1.appendChild(createEl('div', 'font-medium text-gray-900 truncate min-w-0', summaryText));

          const outcomeText = ev.outcome_label || ev.outcome || 'LOGGED';
          const outcomeUpper = String(outcomeText).toUpperCase();
          const isPositive = ['CONFIRMED', 'STAGED', 'HELP', 'APPLIED', 'DELIVERED'].includes(outcomeUpper) || ev.outcome === 'CONFIRMED' || ev.outcome === 'STAGED' || ev.outcome === 'HELP';
          const isError = outcomeUpper.includes('FAIL') || outcomeUpper.includes('REJECT') || outcomeUpper.includes('BLOCK') || outcomeUpper.includes('LOCK');
          const outcomeCls = isError
            ? 'px-1.5 py-0.5 rounded text-[10px] font-semibold bg-rose-50 text-rose-700 border border-rose-200 shrink-0'
            : isPositive
              ? 'px-1.5 py-0.5 rounded text-[10px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200 shrink-0'
              : 'px-1.5 py-0.5 rounded text-[10px] font-semibold bg-gray-100 text-gray-700 shrink-0';
          line1.appendChild(createEl('span', outcomeCls, outcomeText));

          const line2 = createEl('div', 'text-[11px] text-gray-600 truncate', `${ev.sender_masked || 'Builder'} · ${formatEpochTime(ev.received_at)}`);

          row.appendChild(line1);
          row.appendChild(line2);
          eventsList.appendChild(row);
        });
      }
    } else {
      eventsList.innerHTML = '';
      eventsList.appendChild(createEl('div', 'p-3 bg-rose-50 border border-rose-200 rounded text-rose-700', `Webhook events unavailable (HTTP ${eventsResp.status}).`));
    }

    if (historyResp.ok) {
      const hData = await historyResp.json();
      historyBody.innerHTML = '';
      const items = (hData.history || []).slice().sort((a, b) => {
        const vd = Number(b.project_version || 0) - Number(a.project_version || 0);
        return vd !== 0 ? vd : Number(b.created_at || 0) - Number(a.created_at || 0);
      });
      if (items.length === 0) {
        const tr = document.createElement('tr');
        const td = createEl('td', 'px-2.5 py-3 text-gray-600', 'No price history rows yet.');
        td.colSpan = 4;
        tr.appendChild(td);
        historyBody.appendChild(tr);
      } else {
        const latestNonSeed = items.find((h) => h.source && h.source !== 'seed');
        if (latestNonSeed && elements.updateTimestampText) {
          elements.updateTimestampText.textContent = `Last Applied: ${formatEpochTime(latestNonSeed.created_at)}`;
        }
        items.forEach((h) => {
          const tr = document.createElement('tr');
          const prettyField = h.field_name === 'active_bsp_rate_sqft' ? 'Base Sale Price (BSP)' : h.field_name;
          const unitLabel = h.unit_type && h.unit_type !== 'ALL' ? `${h.unit_type} · ${prettyField}` : prettyField;
          tr.appendChild(createEl('td', 'px-2.5 py-2 font-medium text-gray-900', unitLabel));
          const oldNum = Number(h.old_value_dec);
          const newNum = Number(h.new_value_dec);
          const oldFmt = Number.isFinite(oldNum) ? `₹${oldNum.toLocaleString('en-IN')}` : `₹${h.old_value_dec}`;
          const newFmt = Number.isFinite(newNum) ? `₹${newNum.toLocaleString('en-IN')}` : `₹${h.new_value_dec}`;
          const changeText = (h.source === 'seed' || oldNum === 0 || !h.old_value_dec)
            ? `Initial seed · ${newFmt}`
            : `${oldFmt} -> ${newFmt}`;
          tr.appendChild(createEl('td', 'px-2.5 py-2 tabular-nums text-gray-700 whitespace-nowrap', changeText));
          tr.appendChild(createEl('td', 'px-2.5 py-2 text-[11px] text-gray-600 whitespace-nowrap', `${h.source} (v${h.project_version})`));
          tr.appendChild(createEl('td', 'px-2.5 py-2 text-[11px] text-gray-600 whitespace-nowrap', formatEpochTime(h.created_at)));
          historyBody.appendChild(tr);
        });
      }
    } else {
      historyBody.innerHTML = '';
      const tr = document.createElement('tr');
      const td = createEl('td', 'px-2.5 py-3 text-rose-700 bg-rose-50', `Price history unavailable (HTTP ${historyResp.status}).`);
      td.colSpan = 4;
      tr.appendChild(td);
      historyBody.appendChild(tr);
    }
  } catch (err) {
    eventsList.innerHTML = '';
    eventsList.appendChild(createEl('div', 'p-3 bg-rose-50 border border-rose-200 rounded text-rose-700', 'Failed to load webhook & history feed.'));
  }
}

// Initial Boot
document.addEventListener('DOMContentLoaded', () => {
  initEventListeners();
  loadProject('PRJ-GGM-79');
});
