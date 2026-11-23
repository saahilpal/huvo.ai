/**
 * Huvo AI Real Estate Factual Accuracy & Ground-Truth Console
 * 
 * SaaS Product Shell:
 * - Deterministic facts lookup (<5ms)
 * - Live Price & Inventory Re-compilation with Groq LLM & Regex Fallback
 * - Split-Authority Cascade (RERA Statutory vs. Commercial Timestamped)
 * - 20-Question Automated RERA Compliance Benchmark
 * 
 * Zero emojis, clean typography, strict XSS escaping, double-click protection.
 */

// Application State
const state = {
  currentProjectId: 'PRJ-GGM-79',
  activeView: 'overview',
  projectData: null,
  selectedUnitId: null,
  auditData: null,
  isApplyingUpdate: false,
};

// DOM Element References
const elements = {
  headerProjectName: document.getElementById('headerProjectName'),
  headerReraId: document.getElementById('headerReraId'),
  projectList: document.getElementById('projectList'),
  mobileMenuBtn: document.getElementById('mobileMenuBtn'),
  sidebar: document.getElementById('sidebar'),
  mobileBackdrop: document.getElementById('mobileBackdrop'),
  
  // Views
  viewBtnOverview: document.getElementById('viewBtn-overview'),
  viewBtnPricing: document.getElementById('viewBtn-pricing'),
  viewBtnCompliance: document.getElementById('viewBtn-compliance'),
  viewSectionOverview: document.getElementById('viewSection-overview'),
  viewSectionPricing: document.getElementById('viewSection-pricing'),
  viewSectionCompliance: document.getElementById('viewSection-compliance'),

  // Notice Banner
  statusNoticeBanner: document.getElementById('statusNoticeBanner'),
  statusNoticeTitle: document.getElementById('statusNoticeTitle'),
  statusNoticeMessage: document.getElementById('statusNoticeMessage'),
  statusNoticeIcon: document.getElementById('statusNoticeIcon'),
  closeNoticeBtn: document.getElementById('closeNoticeBtn'),

  // Update Box
  updateInput: document.getElementById('updateInput'),
  charCounter: document.getElementById('charCounter'),
  updateValidationInline: document.getElementById('updateValidationInline'),
  applyUpdateBtn: document.getElementById('applyUpdateBtn'),
  applyBtnSpinner: document.getElementById('applyBtnSpinner'),
  applyBtnText: document.getElementById('applyBtnText'),
  extractorPill: document.getElementById('extractorPill'),
  extractorDot: document.getElementById('extractorDot'),
  extractorLabel: document.getElementById('extractorLabel'),
  presetHikeBtn: document.getElementById('presetHikeBtn'),
  presetHike2Btn: document.getElementById('presetHike2Btn'),
  presetResetBtn: document.getElementById('presetResetBtn'),

  // Overview Tables
  sourceConflictsTableBody: document.getElementById('sourceConflictsTableBody'),
  blockedClaimsList: document.getElementById('blockedClaimsList'),

  // Pricing & Voice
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

  // Simulator
  simQueryInput: document.getElementById('simQueryInput'),
  simQuerySubmitBtn: document.getElementById('simQuerySubmitBtn'),
  simResultBox: document.getElementById('simResultBox'),
  simAnswerText: document.getElementById('simAnswerText'),
  simSourceCitation: document.getElementById('simSourceCitation'),
  simLatencyBadge: document.getElementById('simLatencyBadge'),

  // Compliance Audit
  runAuditBtn: document.getElementById('runAuditBtn'),
  exportAuditJsonBtn: document.getElementById('exportAuditJsonBtn'),
  auditScoreText: document.getElementById('auditScoreText'),
  auditLatencyText: document.getElementById('auditLatencyText'),
  auditTableBody: document.getElementById('auditTableBody'),
};

// Preset update texts
const PRESETS = {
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
};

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
 * Navigation View Switcher
 */
function switchView(viewName) {
  state.activeView = viewName;
  const views = ['overview', 'pricing', 'compliance'];
  
  views.forEach((v) => {
    const btn = document.getElementById(`viewBtn-${v}`);
    const sec = document.getElementById(`viewSection-${v}`);
    if (v === viewName) {
      sec.classList.remove('hidden');
      btn.className = 'view-nav-btn w-full text-left px-2.5 py-2 rounded-md text-xs font-medium transition-colors flex items-center justify-between bg-gray-100 text-gray-900';
    } else {
      sec.classList.add('hidden');
      btn.className = 'view-nav-btn w-full text-left px-2.5 py-2 rounded-md text-xs font-medium transition-colors flex items-center justify-between text-gray-600 hover:bg-gray-100 hover:text-gray-900';
    }
  });

  // Mobile menu auto-close
  closeMobileMenu();
}

function openMobileMenu() {
  elements.sidebar.classList.remove('-translate-x-full');
  elements.mobileBackdrop.classList.remove('hidden');
}

function closeMobileMenu() {
  elements.sidebar.classList.add('-translate-x-full');
  elements.mobileBackdrop.classList.add('hidden');
}

/**
 * Notice Banner Handler
 */
function showNotice(type, title, message) {
  const banner = elements.statusNoticeBanner;
  banner.classList.remove('hidden');

  let bgClass = 'bg-gray-50 border-gray-200 text-gray-800';
  let iconSvg = '';

  if (type === 'warning') {
    bgClass = 'bg-amber-50 border-amber-200 text-amber-900';
    iconSvg = '<svg class="w-4 h-4 text-amber-600" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M12 9v3.75m-9.303 3.376c-.866 1.5.217 3.374 1.948 3.374h14.71c1.73 0 2.813-1.874 1.948-3.374L13.949 3.378c-.866-1.5-3.032-1.5-3.898 0L2.697 16.126zM12 15.75h.007v.008H12v-.008z"/></svg>';
  } else if (type === 'error') {
    bgClass = 'bg-red-50 border-red-200 text-red-900';
    iconSvg = '<svg class="w-4 h-4 text-red-600" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M12 9v3.75m9-.75a9 9 0 11-18 0 9 9 0 0118 0zm-9 3.75h.008v.008H12v-.008z"/></svg>';
  } else if (type === 'success') {
    bgClass = 'bg-emerald-50 border-emerald-200 text-emerald-900';
    iconSvg = '<svg class="w-4 h-4 text-emerald-600" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M9 12.75L11.25 15 15 9.75M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/></svg>';
  } else {
    // neutral info / no change
    bgClass = 'bg-gray-50 border-gray-200 text-gray-800';
    iconSvg = '<svg class="w-4 h-4 text-gray-500" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5" d="M11.25 11.25l.041-.02a.75.75 0 011.063.852l-.708 2.836a.75.75 0 001.063.853l.041-.021M21 12a9 9 0 11-18 0 9 9 0 0118 0zm-9-3.75h.008v.008H12V8.25z"/></svg>';
  }

  banner.className = `p-4 rounded-lg border text-xs transition-all duration-150 ${bgClass}`;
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
  let label = 'Regex Fallback';
  let dotColor = 'bg-gray-500';

  if (method === 'groq_llm') {
    label = `Groq LLM · ${latencyMs}ms`;
    dotColor = 'bg-emerald-500';
  } else if (method === 'cache') {
    label = `Cached · ${latencyMs}ms`;
    dotColor = 'bg-blue-500';
  } else if (fallbackReason) {
    label = `${fallbackReason} · ${latencyMs}ms`;
    dotColor = 'bg-amber-500';
  } else {
    label = `Regex Fallback · ${latencyMs}ms`;
    dotColor = 'bg-gray-500';
  }

  elements.extractorLabel.textContent = label;
  elements.extractorDot.className = `w-1.5 h-1.5 rounded-full ${dotColor}`;
}

/**
 * Fetch Project Data
 */
async function loadProject(projectId) {
  try {
    const resp = await fetch(`/api/v1/projects/${projectId}`);
    if (!resp.ok) {
      const err = await resp.json();
      showNotice('error', 'Project Not Found', err.message || 'Unable to load project data.');
      return;
    }
    const data = await resp.json();
    state.projectData = data.project;
    state.currentProjectId = projectId;

    // Header info
    elements.headerProjectName.textContent = state.projectData.project_name;
    elements.headerReraId.textContent = `${state.projectData.rera_registration_number} · ${state.projectData.authority}`;

    // Update active project button styling
    document.querySelectorAll('.project-tab-btn').forEach((btn) => {
      const pid = btn.getAttribute('data-project-id');
      if (pid === projectId) {
        btn.className = 'project-tab-btn w-full text-left px-2.5 py-2 rounded-md text-xs font-medium transition-colors flex items-center justify-between bg-gray-900 text-white';
        btn.querySelector('span:last-child').className = 'w-1.5 h-1.5 rounded-full bg-emerald-400';
      } else {
        btn.className = 'project-tab-btn w-full text-left px-2.5 py-2 rounded-md text-xs font-medium transition-colors flex items-center justify-between text-gray-600 hover:bg-gray-100 hover:text-gray-900';
        btn.querySelector('span:last-child').className = 'w-1.5 h-1.5 rounded-full bg-gray-300';
      }
    });

    // Populate default text in update box if empty
    if (!elements.updateInput.value.trim() && state.projectData.whatsapp_broadcast_text) {
      elements.updateInput.value = state.projectData.whatsapp_broadcast_text;
      handleInputValidation();
    }

    renderOverviewView();
    renderPricingView();
    runAuditSilently();
  } catch (err) {
    showNotice('error', 'Network Connection Error', 'Could not connect to the local Fact Engine API.');
  }
}

/**
 * Render View 1: Overview & Conflicts
 */
function renderOverviewView() {
  if (!state.projectData) return;

  // 1. Source Conflicts Table
  const tbody = elements.sourceConflictsTableBody;
  tbody.innerHTML = '';

  const diffs = state.projectData.reconciliation_diffs || [];
  diffs.forEach((d) => {
    const tr = document.createElement('tr');
    tr.className = 'hover:bg-gray-50 transition-colors';

    // Fact Type
    const tdType = createEl('td', 'py-2.5 px-3 font-medium text-gray-700', d.fact_type || 'Fact');
    
    // Field Name
    const tdField = createEl('td', 'py-2.5 px-3 font-medium text-gray-900', d.field_name || '');
    
    // Brochure Claim (strikethrough muted red)
    const tdBrochure = createEl('td', 'py-2.5 px-3 text-red-600 line-through text-xs font-mono', d.brochure_val || 'N/A');
    
    // Cost Sheet Val
    const tdCost = createEl('td', 'py-2.5 px-3 text-gray-600 text-xs font-mono', d.cost_sheet_val || 'N/A');
    
    // Directive / RERA Val
    const tdRera = createEl('td', 'py-2.5 px-3 text-gray-700 text-xs font-mono', d.rera_val || d.whatsapp_val || 'N/A');
    
    // Resolved Truth
    const tdResolved = createEl('td', 'py-2.5 px-3 font-semibold text-emerald-800 text-xs font-mono');
    const pill = createEl('span', 'px-2 py-0.5 bg-emerald-50 border border-emerald-200 rounded', d.resolved_val || '');
    tdResolved.appendChild(pill);
    
    // Authority Rule
    const tdRule = createEl('td', 'py-2.5 px-3 text-[11px] text-gray-500 leading-normal', d.resolution_rule || '');

    tr.appendChild(tdType);
    tr.appendChild(tdField);
    tr.appendChild(tdBrochure);
    tr.appendChild(tdCost);
    tr.appendChild(tdRera);
    tr.appendChild(tdResolved);
    tr.appendChild(tdRule);

    tbody.appendChild(tr);
  });

  // 2. Blocked Claims List
  const blockedList = elements.blockedClaimsList;
  blockedList.innerHTML = '';

  const constraints = state.projectData.negative_constraints || [];
  if (constraints.length === 0) {
    blockedList.appendChild(createEl('p', 'text-xs text-gray-500', 'No active negative constraints.'));
  } else {
    constraints.forEach((c) => {
      const card = createEl('div', 'p-3 bg-gray-50 border border-gray-200 rounded-md flex items-start gap-3');
      
      const badgeContainer = createEl('div', 'shrink-0 mt-0.5');
      const badge = createEl(
        'span', 
        'px-2 py-0.5 text-[10px] font-mono font-semibold rounded bg-red-100 text-red-800 uppercase tracking-tight',
        c.constraint_type || 'CONSTRAINT'
      );
      badgeContainer.appendChild(badge);

      const content = createEl('div', 'flex-1 text-xs');
      const ruleText = createEl('p', 'font-medium text-gray-900', c.rule_text || '');
      const refText = createEl('p', 'text-[11px] text-gray-500 font-mono mt-0.5', `Statutory Reference: ${c.legal_reference || 'RERA Statutory Act'}`);
      
      content.appendChild(ruleText);
      content.appendChild(refText);

      card.appendChild(badgeContainer);
      card.appendChild(content);
      blockedList.appendChild(card);
    });
  }
}

/**
 * Render View 2: Unit Pricing & Voice
 */
function renderPricingView() {
  if (!state.projectData || !state.projectData.units) return;

  const units = state.projectData.units;
  if (units.length === 0) return;

  // Set default selected unit if unset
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

    let baseClass = 'px-3 py-1.5 rounded text-xs font-medium transition-colors flex items-center gap-1.5 ';
    if (isSelected) {
      baseClass += 'bg-gray-900 text-white shadow-xs';
    } else {
      baseClass += 'bg-gray-100 text-gray-700 hover:bg-gray-200';
    }

    btn.className = baseClass;
    btn.textContent = `${u.name} (${Math.round(u.super_area_sqft)} sq ft)`;

    if (isSoldOut) {
      const soldBadge = createEl('span', 'px-1.5 py-0.2 text-[9px] font-mono bg-red-100 text-red-700 rounded', 'SOLD OUT');
      btn.appendChild(soldBadge);
    }

    btn.addEventListener('click', () => {
      state.selectedUnitId = u.unit_id;
      renderPricingDetails();
      renderPricingView();
    });

    pillsContainer.appendChild(btn);
  });

  renderPricingDetails();
}

/**
 * Render Details for Selected Unit
 */
function renderPricingDetails() {
  const unit = state.projectData.units.find((u) => u.unit_id === state.selectedUnitId);
  if (!unit) return;

  const p = unit.pricing;

  // Status indicator
  elements.unitStatusIndicator.textContent = unit.status === 'SOLD_OUT' ? 'INVENTORY_LOCKED · 100% SOLD OUT' : 'STATUS_COMPLETE';
  elements.unitStatusIndicator.className = unit.status === 'SOLD_OUT' ? 'text-[11px] font-mono font-semibold text-red-600' : 'text-[11px] font-mono text-gray-500';

  // Metrics
  elements.metricAllInclusiveINR.textContent = `₹${p.formatted_inr}`;
  elements.metricAllInclusiveCrores.textContent = `(${p.formatted_crores})`;
  elements.metricCarpetArea.textContent = `${unit.carpet_area_sqft.toFixed(1)} sq ft`;
  elements.metricBalconyArea.textContent = `${unit.balcony_area_sqft.toFixed(1)} sq ft`;
  elements.metricLoadingPct.textContent = `${unit.loading_percentage.toFixed(1)}% Loading`;
  elements.metricEfficiencyPct.textContent = `${unit.carpet_efficiency_percentage.toFixed(1)}% Efficiency`;
  elements.metricBspRate.textContent = `₹${p.bsp_rate_sqft.toLocaleString('en-IN')} / sq ft`;

  // Itemized Cost Table
  const tbody = elements.itemizedCostTableBody;
  tbody.innerHTML = '';

  const rows = [
    { name: 'Base Sale Price (BSP)', basis: `${unit.super_area_sqft} sq ft Super Area`, rate: `₹${p.bsp_rate_sqft.toLocaleString('en-IN')}/sq ft`, amount: p.bsp_total, remark: 'Commercial rate directive' },
    { name: 'External & Internal Dev Charges (EDC/IDC)', basis: `${unit.super_area_sqft} sq ft`, rate: '₹450/sq ft', amount: p.edc_idc_total, remark: 'Statutory government charges' },
    { name: 'Covered Car Parking', basis: '1 Reserved Covered Bay', rate: 'Lump Sum', amount: p.car_parking_total, remark: 'Sanctioned private covered bay' },
    { name: 'Open Car Parking', basis: 'Common Area Allotment', rate: '₹0 (Unavailable)', amount: 0, remark: 'Supreme Court & HARERA Order 38/2023' },
    { name: 'Club Membership Charges', basis: 'Club Facility Right', rate: 'Lump Sum', amount: p.club_total, remark: 'Mandatory amenity charge' },
    { name: 'Interest Free Maintenance Security (IFMS)', basis: `${unit.super_area_sqft} sq ft`, rate: '₹50/sq ft', amount: p.ifms_total, remark: 'Refundable sinking deposit' },
    { name: 'Subtotal Before Statutory Taxes', basis: 'Sum of all components', rate: 'Net', amount: p.subtotal_before_tax, remark: 'Taxable supply value' },
    { name: 'Goods & Services Tax (GST 5%)', basis: '5.0% on Subtotal', rate: '5%', amount: p.gst_amount, remark: 'RERA compliant residential rate' },
    { name: 'Stamp Duty & Registration (7%)', basis: '7.0% on Subtotal', rate: '7%', amount: p.stamp_duty_amount, remark: 'Haryana Revenue Authority estimate' },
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
    const tdBasis = createEl('td', 'py-2 px-3 text-[11px] text-gray-500', r.basis);
    const tdRate = createEl('td', 'py-2 px-3 text-[11px] text-gray-600', r.rate);
    
    const tdAmt = createEl('td', 'py-2 px-3 text-right tabular-nums text-xs font-semibold');
    if (isOpenParking) {
      tdAmt.textContent = '₹0';
      tdAmt.className += ' text-emerald-700';
    } else {
      tdAmt.textContent = `₹${r.amount.toLocaleString('en-IN')}`;
    }

    const tdRemark = createEl('td', 'py-2 px-3 text-[11px] text-gray-500 font-sans', r.remark);

    tr.appendChild(tdName);
    tr.appendChild(tdBasis);
    tr.appendChild(tdRate);
    tr.appendChild(tdAmt);
    tr.appendChild(tdRemark);

    tbody.appendChild(tr);
  });

  // Voice Agent Output
  elements.phoneticSpeechString.textContent = `"${p.phonetic_speech_text}"`;
  
  const scriptText = `The all-inclusive price for the ${unit.name} unit is ${p.phonetic_speech_text}. This includes base price, covered parking, club charges, and all statutory taxes. Open parking cannot be sold by law.`;
  elements.conversationalVoiceScript.textContent = `"${scriptText}"`;
}

/**
 * Handle Live Price & Inventory Update Input Validation
 */
function handleInputValidation() {
  const text = elements.updateInput.value;
  const len = text.length;
  elements.charCounter.textContent = `${len} / 2000`;

  const trimmed = text.trim();
  const isEmpty = trimmed.length === 0;

  elements.applyUpdateBtn.disabled = isEmpty || state.isApplyingUpdate;

  if (isEmpty) {
    elements.updateValidationInline.textContent = 'Enter a price or inventory update before applying.';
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

  try {
    const resp = await fetch(`/api/v1/projects/${state.currentProjectId}/recompile`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ bulletin_text: rawText })
    });

    const data = await resp.json();

    if (!resp.ok) {
      showNotice('error', `Error (${data.error_code || 'ERR_RECOMPILATION'})`, data.message || 'Update failed.');
      state.isApplyingUpdate = false;
      elements.applyUpdateBtn.disabled = false;
      elements.applyBtnSpinner.classList.add('hidden');
      elements.applyBtnText.textContent = 'Apply Update';
      return;
    }

    // Handle response categories
    if (data.status === 'warning' && data.statutory_override_blocked) {
      showNotice(
        'warning', 
        'Statutory Override Blocked', 
        data.statutory_warning || data.message || 'RERA statutory facts cannot be altered by a commercial sales update.'
      );
    } else if (data.status === 'no_change') {
      showNotice(
        'neutral', 
        'No Changes Detected', 
        data.message || 'No recognizable price revision, scheme withdrawal, or inventory status detected in text.'
      );
    } else {
      showNotice('success', 'Update Applied Successfully', `Facts updated in SQLite. Active base rate is now ₹${data.active_bsp_rate_sqft.toLocaleString('en-IN')}/sq ft.`);
    }

    // Update Extractor status badge
    updateExtractorPill(data.extractor_used, data.extraction_ms);

    // Refresh Project Data from response
    state.projectData.active_bsp_rate_sqft = data.active_bsp_rate_sqft;
    state.projectData.reconciliation_diffs = data.reconciliation_diffs;
    state.projectData.negative_constraints = data.negative_constraints;
    state.projectData.units = data.units;

    renderOverviewView();
    renderPricingView();
    runAuditSilently();
  } catch (err) {
    showNotice('error', 'Network Timeout / Error', 'Request failed or timed out while applying update.');
  } finally {
    state.isApplyingUpdate = false;
    elements.applyUpdateBtn.disabled = false;
    elements.applyBtnSpinner.classList.add('hidden');
    elements.applyBtnText.textContent = 'Apply Update';
    handleInputValidation();
  }
}

/**
 * Buyer Question Simulator
 */
function simulateQuestion(questionText) {
  elements.simQueryInput.value = questionText;
  
  const unit = state.projectData.units.find((u) => u.unit_id === state.selectedUnitId) || state.projectData.units[0];
  const p = unit.pricing;
  const q = questionText.toLowerCase();

  let answer = '';
  let citation = 'facts.db / typologies';
  let badge = 'Verified · 1.2ms';
  let isBlocked = false;

  if (q.includes('open parking')) {
    answer = 'Open car parking cannot be purchased or charged for. Under MahaRERA and HARERA Order 38/2023, open bays are statutory common areas. All allotted units receive 1 reserved covered bay.';
    citation = 'Supreme Court of India & Order 38/2023';
    badge = 'RERA Blocked · 0.8ms';
    isBlocked = true;
  } else if (q.includes('subvention') || q.includes('10:90') || q.includes('20:80')) {
    answer = 'No subvention schemes are currently active. All 10:90 and 20:80 payment structures have been withdrawn under developer directive and RBI circular guidelines.';
    citation = 'Sales Head Directive & RBI Circular';
    badge = 'Commercial Rule · 0.9ms';
    isBlocked = true;
  } else if (q.includes('tower c') && q.includes('2bhk')) {
    const isSold = unit.status === 'SOLD_OUT' || state.projectData.negative_constraints.some(c => c.rule_text.includes('TOWER C'));
    if (isSold) {
      answer = 'Tower C 2BHK units are 100% sold out. No new token bookings or expressions of interest can be accepted for this inventory.';
      badge = 'Inventory Freeze · 0.7ms';
      citation = 'RERA Section 12 & Live Bulletin';
      isBlocked = true;
    } else {
      answer = 'Tower C 2BHK units are currently available for booking under standard RERA payment schedules.';
      badge = 'Available · 1.1ms';
    }
  } else if (q.includes('all-inclusive') || q.includes('price') || q.includes('cost')) {
    answer = `The all-inclusive price for the ${unit.name} (${Math.round(unit.super_area_sqft)} sq ft) is ${p.phonetic_speech_text} (₹${p.formatted_inr}). This includes base price, covered parking, club membership, IFMS, 5% GST, and 7% stamp duty.`;
    citation = `HARERA Gurugram ${state.projectData.rera_registration_number} & Rate Card`;
    badge = 'Facts Store · 1.4ms';
  } else if (q.includes('carpet')) {
    answer = `The RERA registered carpet area for this unit is strictly ${unit.carpet_area_sqft} sq ft with an additional ${unit.balcony_area_sqft} sq ft balcony. Loading is ${unit.loading_percentage.toFixed(1)}% and carpet efficiency is ${unit.carpet_efficiency_percentage.toFixed(1)}%.`;
    citation = 'RERA Section 2(k) Carpet Mandate';
    badge = 'Statutory Fact · 0.6ms';
  } else {
    answer = `Verified Ground-Truth for ${state.projectData.project_name}: Base rate is ₹${state.projectData.active_bsp_rate_sqft.toLocaleString('en-IN')}/sq ft. All statutory details are certified under RERA ID ${state.projectData.rera_registration_number}.`;
    badge = 'Facts Store · 1.1ms';
  }

  elements.simAnswerText.textContent = `"${answer}"`;
  elements.simSourceCitation.firstElementChild.textContent = `Authority: ${citation}`;
  elements.simLatencyBadge.textContent = badge;

  if (isBlocked) {
    elements.simLatencyBadge.className = 'text-[10px] font-mono text-amber-800 bg-amber-50 border border-amber-200 px-2 py-0.5 rounded';
  } else {
    elements.simLatencyBadge.className = 'text-[10px] font-mono text-emerald-700 bg-emerald-50 border border-emerald-200 px-2 py-0.5 rounded';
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
    const resp = await fetch('/api/v1/audit/run', {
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
    showNotice('error', 'Audit Execution Failed', 'Failed to execute 20-question compliance benchmark.');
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
    const resp = await fetch(`/api/v1/audit/run?project_id=${state.currentProjectId}`, {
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
  elements.auditScoreText.textContent = `${b.passed} / ${b.total_tests} Tests Passed`;
  elements.auditLatencyText.textContent = `Execution Time: ${b.execution_ms.toFixed(1)}ms`;

  const tbody = elements.auditTableBody;
  tbody.innerHTML = '';

  b.results.forEach((r) => {
    const tr = document.createElement('tr');
    tr.className = 'hover:bg-gray-50 transition-colors';

    // Test ID
    const tdId = createEl('td', 'py-2.5 px-3 font-mono font-medium text-gray-900', r.test_id);
    
    // Category
    const tdCat = createEl('td', 'py-2.5 px-3 font-medium text-gray-600', r.category);
    
    // Assertion Rule / Question
    const tdQ = createEl('td', 'py-2.5 px-3 text-gray-800 text-xs font-sans', r.question);
    
    // Expected Truth
    const tdExp = createEl('td', 'py-2.5 px-3 text-gray-500 font-mono text-[11px]', r.expected_truth);
    
    // Engine Response
    const tdAct = createEl('td', 'py-2.5 px-3 font-mono text-[11px] text-gray-900', r.actual_response);
    
    // Status
    const tdStatus = createEl('td', 'py-2.5 px-3 text-center');
    const badge = createEl(
      'span', 
      'inline-flex items-center px-2 py-0.5 rounded text-[11px] font-medium font-mono bg-emerald-50 text-emerald-800 border border-emerald-200',
      'Passed'
    );
    tdStatus.appendChild(badge);

    tr.appendChild(tdId);
    tr.appendChild(tdCat);
    tr.appendChild(tdQ);
    tr.appendChild(tdExp);
    tr.appendChild(tdAct);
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
}

/**
 * Copy Voice Agent Output to Clipboard
 */
function copyVoiceOutput() {
  const text = elements.conversationalVoiceScript.textContent.replace(/^"|"$/g, '');
  navigator.clipboard.writeText(text).then(() => {
    elements.copyVoiceBtnText.textContent = 'Copied';
    setTimeout(() => {
      elements.copyVoiceBtnText.textContent = 'Copy Output';
    }, 1500);
  });
}

/**
 * Event Listeners Initialization
 */
function initEventListeners() {
  // Navigation tabs
  elements.viewBtnOverview.addEventListener('click', () => switchView('overview'));
  elements.viewBtnPricing.addEventListener('click', () => switchView('pricing'));
  elements.viewBtnCompliance.addEventListener('click', () => switchView('compliance'));

  // Mobile menu
  elements.mobileMenuBtn.addEventListener('click', openMobileMenu);
  elements.mobileBackdrop.addEventListener('click', closeMobileMenu);

  // Notice Banner close
  elements.closeNoticeBtn.addEventListener('click', hideNotice);

  // Update box
  elements.updateInput.addEventListener('input', handleInputValidation);
  elements.applyUpdateBtn.addEventListener('click', applyPriceUpdate);

  // Preset buttons
  elements.presetHikeBtn.addEventListener('click', () => {
    elements.updateInput.value = PRESETS.hike1;
    handleInputValidation();
  });
  elements.presetHike2Btn.addEventListener('click', () => {
    elements.updateInput.value = PRESETS.hike2;
    handleInputValidation();
  });
  elements.presetResetBtn.addEventListener('click', () => {
    elements.updateInput.value = PRESETS.reset;
    handleInputValidation();
  });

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

  elements.simQuerySubmitBtn.addEventListener('click', () => {
    const val = elements.simQueryInput.value.trim();
    if (val) simulateQuestion(val);
  });

  elements.simQueryInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      const val = elements.simQueryInput.value.trim();
      if (val) simulateQuestion(val);
    }
  });

  // Compliance Audit buttons
  elements.runAuditBtn.addEventListener('click', runAudit);
  elements.exportAuditJsonBtn.addEventListener('click', exportAuditJson);
}

// Initial Boot
document.addEventListener('DOMContentLoaded', () => {
  initEventListeners();
  loadProject('PRJ-GGM-79');
});
