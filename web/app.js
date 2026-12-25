/**
 * OpenSAM v0.2.0 — AI-Age Editorial Interactive Research Studio
 * Strict alignment with src/opensam/schemas.py and /api/v1/* endpoints.
 */

(function () {
  "use strict";

  /* --------------------------------------------------------------------------
     Constants & Curated 6-State Showcase Scenarios
     -------------------------------------------------------------------------- */
  const COLORS = {
    direct: "#0F5C6E",
    indirect: "#C87D1A",
    induced: "#B84A39",
    commute: "#3B5B8C",
    positive: "#1B5E46",
    negative: "#B84A39",
    ink: "#14212B",
    secondary: "#4A5A67",
    muted: "#62727F",
    grid: "#EAE5DC",
  };

  const STATE_PREFIX_TO_ABBR = {
    "06": "CA",
    "11": "DC",
    "36": "NY",
    "37": "NC",
    "47": "TN",
    "48": "TX",
  };

  const RPC_LABELS = {
    gravity: "Doubly-Constrained Gravity",
    flq: "Flegg FLQ",
    aflq: "Augmented FLQ",
    slq: "Simple LQ",
  };

  const RPC_SHORT = {
    gravity: "Gravity",
    flq: "FLQ",
    aflq: "AFLQ",
    slq: "SLQ",
  };

  const SHOCK_TYPE_LABELS = {
    output: "Direct Output",
    employment: "Direct Employment",
    labor_income: "Direct Labor Income",
  };

  const QUICK_AMOUNTS = {
    output: [
      { label: "$10M", value: 10_000_000 },
      { label: "$50M", value: 50_000_000 },
      { label: "$100M", value: 100_000_000 },
      { label: "$250M", value: 250_000_000 },
      { label: "$500M", value: 500_000_000 },
    ],
    labor_income: [
      { label: "$5M", value: 5_000_000 },
      { label: "$25M", value: 25_000_000 },
      { label: "$50M", value: 50_000_000 },
      { label: "$100M", value: 100_000_000 },
    ],
    employment: [
      { label: "100 jobs", value: 100 },
      { label: "500 jobs", value: 500 },
      { label: "1,000 jobs", value: 1000 },
      { label: "2,500 jobs", value: 2500 },
    ],
  };

  const SHOWCASE_SCENARIOS = {
    "triangle-biotech": {
      label: "Research Triangle Biotech",
      fips: ["37183", "37063", "37135"],
      sector_code: "325412",
      shock_type: "output",
      amount: 100_000_000,
      rpc_method: "gravity",
      flq_delta: 0.25,
      price_basis: "producer",
      demand_channel: "auto",
      apply_crowding_out: false,
      unemployment_rate: 0.036,
      include_mrio: false,
      mrio_fips: ["37101", "37037", "37069"],
      include_uncertainty: false,
      mc_draws: 80,
    },
    "austin-software": {
      label: "Austin TX Software",
      fips: ["48453"],
      sector_code: "541511",
      shock_type: "output",
      amount: 250_000_000,
      rpc_method: "gravity",
      flq_delta: 0.25,
      price_basis: "producer",
      demand_channel: "auto",
      apply_crowding_out: true,
      unemployment_rate: 0.034,
      include_mrio: true,
      mrio_fips: ["48491", "48209", "48021"],
      include_uncertainty: false,
      mc_draws: 80,
    },
    "silicon-valley-ai": {
      label: "Silicon Valley AI",
      fips: ["06085"],
      sector_code: "541511",
      shock_type: "output",
      amount: 300_000_000,
      rpc_method: "gravity",
      flq_delta: 0.25,
      price_basis: "producer",
      demand_channel: "auto",
      apply_crowding_out: true,
      unemployment_rate: 0.038,
      include_mrio: true,
      mrio_fips: ["06081", "06001", "06075"],
      include_uncertainty: false,
      mc_draws: 80,
    },
    "knoxville-mfg": {
      label: "Knoxville TN Mfg",
      fips: ["47093"],
      sector_code: "336112",
      shock_type: "output",
      amount: 150_000_000,
      rpc_method: "gravity",
      flq_delta: 0.25,
      price_basis: "producer",
      demand_channel: "auto",
      apply_crowding_out: false,
      unemployment_rate: 0.035,
      include_mrio: true,
      mrio_fips: ["47009", "47001", "47105"],
      include_uncertainty: false,
      mc_draws: 80,
    },
    "manhattan-finance": {
      label: "Manhattan NY Finance",
      fips: ["36061"],
      sector_code: "523A00",
      shock_type: "output",
      amount: 200_000_000,
      rpc_method: "gravity",
      flq_delta: 0.25,
      price_basis: "producer",
      demand_channel: "auto",
      apply_crowding_out: false,
      unemployment_rate: 0.042,
      include_mrio: true,
      mrio_fips: ["36047", "36081", "36119"],
      include_uncertainty: false,
      mc_draws: 80,
    },
    "washington-dc": {
      label: "Washington DC",
      fips: ["11001"],
      sector_code: "541610",
      shock_type: "output",
      amount: 150_000_000,
      rpc_method: "gravity",
      flq_delta: 0.25,
      price_basis: "producer",
      demand_channel: "auto",
      apply_crowding_out: false,
      unemployment_rate: 0.045,
      include_mrio: false,
      mrio_fips: [],
      include_uncertainty: false,
      mc_draws: 80,
    },
  };

  const FALLBACK_REGION_PRESETS = [
    { id: "triangle", name: "Research Triangle", fips: ["37183", "37063", "37135"] },
    { id: "knoxville", name: "Knoxville TN", fips: ["47093"] },
    { id: "nashville", name: "Nashville TN", fips: ["47037"] },
    { id: "austin", name: "Austin TX", fips: ["48453"] },
    { id: "silicon_valley", name: "Silicon Valley CA", fips: ["06085"] },
    { id: "manhattan", name: "Manhattan NY", fips: ["36061"] },
    { id: "dc", name: "Washington DC", fips: ["11001"] },
    { id: "charlotte", name: "Charlotte NC", fips: ["37119"] },
    { id: "nc", name: "NC Statewide", fips: ["37000"] },
  ];

  const FALLBACK_SCENARIO_PRESETS = [
    {
      id: "ai_datacenter_capex",
      name: "$500M AI Data Center CapEx Buildout",
      description: "5-leg construction, electrical, server hardware & engineering buildout.",
      legs_count: 5,
      has_negative: false,
    },
    {
      id: "ai_datacenter_opex",
      name: "$100M/yr AI Data Center Operations",
      description: "5-leg recurring hosting, power generation, maintenance & cloud engineering.",
      legs_count: 5,
      has_negative: false,
    },
    {
      id: "ai_automation_reallocation",
      name: "AI Labor Transition Counterfactual",
      description: "Signed reallocation: AI software expansion (+legs) vs clerical displacement (−leg).",
      legs_count: 3,
      has_negative: true,
    },
    {
      id: "triangle_biotech_campus",
      name: "$250M Triangle Biomanufacturing",
      description: "3-leg pharmaceutical preparation, biologics manufacturing & scientific R&D expansion.",
      legs_count: 3,
      has_negative: false,
    },
    {
      id: "ev_battery_supply_chain",
      name: "$400M EV Battery Supply Chain",
      description: "4-leg storage battery cells, EV power electronics, traction motors & industrial machinery.",
      legs_count: 4,
      has_negative: false,
    },
  ];

  const FALLBACK_LIFECYCLE_PRESETS = [
    {
      id: "ai_datacenter_10yr",
      name: "AI Data Center (10-Year CapEx → OpEx)",
      description: "2-year $500M construction & GPU buildout transitioning into 8 years of steady-state data center operations.",
      default_fips: ["37183"],
      horizon_years: 10,
    },
    {
      id: "triangle_biomanufacturing_10yr",
      name: "Biopharma Manufacturing Campus (10-Year)",
      description: "2-year $300M biomanufacturing campus construction followed by 8 years of permanent biologics & pharma operations.",
      default_fips: ["37063"],
      horizon_years: 10,
    },
  ];

  // Fallback neighbor lookup if lat/lon unavailable
  const COUNTY_NEIGHBORS = {
    "37183": ["37063", "37135", "37101", "37037", "37069"],
    "37063": ["37183", "37135", "37037", "37077", "37145"],
    "37135": ["37063", "37183", "37037", "37001", "37145"],
    "37119": ["37025", "37071", "37097", "37179", "37109"],
    "48453": ["48491", "48209", "48021", "48055", "48053"],
    "06085": ["06081", "06001", "06075", "06087", "06013"],
    "47093": ["47009", "47001", "47105", "47155", "47089"],
    "36061": ["36047", "36081", "36005", "36119", "36059"],
  };

  const HH_BRACKETS = [
    { key: "hh_lt_15k", label: "<$15k" },
    { key: "hh_15k_30k", label: "$15k–30k" },
    { key: "hh_30k_40k", label: "$30k–40k" },
    { key: "hh_40k_50k", label: "$40k–50k" },
    { key: "hh_50k_75k", label: "$50k–75k" },
    { key: "hh_75k_100k", label: "$75k–100k" },
    { key: "hh_100k_150k", label: "$100k–150k" },
    { key: "hh_150k_200k", label: "$150k–200k" },
    { key: "hh_200k_plus", label: "$200k+" },
  ];

  /* --------------------------------------------------------------------------
     Application State
     -------------------------------------------------------------------------- */
  const state = {
    activeStudioTab: "single",
    health: null,
    presets: [],
    counties: [],
    countyMap: new Map(),
    sectors: [],
    sectorMap: new Map(),
    marginCache: new Map(),

    // Tab 1: Form specification
    stateFilter: "ALL",
    selectedFips: ["37183", "37063", "37135"],
    selectedSectorCode: "325412",
    shockType: "output",
    amount: 100_000_000,
    priceBasis: "producer",
    demandChannel: "auto",
    rpcMethod: "gravity",
    flqDelta: 0.25,
    applyCrowdingOut: false,
    unemploymentRate: 0.038,
    includeMrio: false,
    mrioFips: ["37101", "37037", "37069"],
    includeUncertainty: false,
    mcDraws: 80,

    // Tab 1: Results & view state
    activeScenarioKey: "triangle-biotech",
    lastResult: null,
    lastLatencyMs: null,
    decompChartMode: "share",
    sectorSortKey: "total_output",
    sectorSortAsc: false,
    spaTierFilter: "all",
    auditFips: "37183",
    auditCache: new Map(),
    isRunning: false,

    // NL Command Bar state
    isNlRunning: false,
    lastNlResponse: null,

    // Tab 2: Composite Scenarios state
    scenarioPresets: [],
    activeCompositeId: "ai_datacenter_capex",
    lastCompositeResult: null,
    isScenarioRunning: false,
    scenariosLoaded: false,

    // Tab 3: 10-Year Lifecycle state
    lifecyclePresets: [],
    activeLifecycleId: "ai_datacenter_10yr",
    lifecycleDiscountRate: 0.035,
    lifecycleCrowdingOut: true,
    lifecycleUnemploymentRate: 0.038,
    lifecycleRegionPresetId: "",
    lastLifecycleResult: null,
    isLifecycleRunning: false,
    lifecycleLoaded: false,

    // Tab 4: Industry Contribution (HEM) state
    lastContributionResult: null,
    isContributionRunning: false,
    contributionLoaded: false,

    // Code Export Modal state
    codeModalContext: "single",
    activeCodeTab: "python",
  };

  /* --------------------------------------------------------------------------
     DOM References
     -------------------------------------------------------------------------- */
  const dom = {};

  function cacheDom() {
    const ids = [
      // Masthead & NL Command Bar
      "healthVersionPill",
      "healthStatusPill",
      "healthStatusText",
      "vintageStrip",
      "nlCommandForm",
      "nlPromptInput",
      "nlAnalyzeBtn",
      "nlSpinner",
      "nlAnalyzeLabel",
      "nlPromptChips",
      "nlVerifyBar",
      "nlVerifyStatusBadge",
      "nlVerifyPromptText",
      "nlVerifyDismissBtn",
      "nlVerifyGrid",
      "nlVerifyWarnings",
      "studioModeTabs",
      "singlePresetBar",
      "headerPresets",

      // Tab panels
      "tabPanelSingle",
      "tabPanelScenarios",
      "tabPanelLifecycle",
      "tabPanelContribution",

      // Tab 1 Controls
      "shockForm",
      "catalogMeta",
      "selectedRegionCount",
      "stateFilterPills",
      "regionPresetPills",
      "selectedCountyChips",
      "countyCombobox",
      "countySearchInput",
      "countyDropdown",
      "selectedSectorCodeBadge",
      "sectorCombobox",
      "sectorSearchInput",
      "sectorDropdown",
      "selectedSectorName",
      "selectedSectorGroup",
      "selectedSectorJobsRate",
      "selectedSectorVaRatio",
      "shockTypeControl",
      "amountPrefix",
      "amountInput",
      "amountSuffix",
      "quickAmountChips",
      "priceBasisHint",
      "priceBasisControl",
      "marginControlsWrap",
      "demandChannelControl",
      "marginSplitPreview",
      "rpcMethodControl",
      "flqDeltaRow",
      "flqDeltaInput",
      "flqDeltaValue",
      "crowdingOutToggle",
      "cgeOptionsWrap",
      "unemploymentRateInput",
      "unemploymentRateValue",
      "mrioToggle",
      "mrioPickerWrap",
      "autoPopulateMrioBtn",
      "mrioCountyChips",
      "mrioCombobox",
      "mrioSearchInput",
      "mrioDropdown",
      "uncertaintyToggle",
      "mcOptionsWrap",
      "mcDrawsSelect",
      "runModelBtn",
      "runSpinner",
      "runBtnLabel",
      "exportJsonBtn",
      "exportMdBtn",
      "openCodeModalBtn",
      "formAlert",

      // Tab 1 Results Canvas
      "resultsCanvas",
      "canvasErrorBanner",
      "canvasErrorTitle",
      "canvasErrorMessage",
      "retryRunBtn",
      "scenarioHeadline",
      "scenarioSubline",
      "badgeSectorRpc",
      "badgeCommuteRetention",
      "badgeLatency",
      "marginAppliedBanner",
      "kpiTotalOutput",
      "kpiTotalOutputSub",
      "kpiTotalJobs",
      "kpiTotalJobsSub",
      "kpiTotalLabor",
      "kpiTotalLaborSub",
      "kpiTotalVa",
      "kpiTotalVaSub",
      "kpiSamMult",
      "kpiSamMultSub",
      "kpiCiBadge",
      "kpiTotalFiscal",
      "kpiTotalFiscalSub",
      "crowdingOutCard",
      "cgeRegimeBadge",
      "cgeWagePressureBadge",
      "cgeCompareGrid",
      "cgeNotes",
      "decompChartMode",
      "decompTableBody",
      "decompTableFoot",
      "decompChart",
      "topSectorsChart",
      "topSectorsTable",
      "topSectorsBody",
      "rpcComparisonChart",
      "rpcCallout",
      "rpcTableBody",
      "uncertaintyBox",
      "mcDrawsBadge",
      "uncertaintyGrid",
      "uncertaintyNotes",
      "quickEnableMrioBtn",
      "commuteGaugeVal",
      "commuteGaugeFill",
      "commuteRetainedPct",
      "commuteLeakedPct",
      "mrioStatusNote",
      "mrioGeoMapWrap",
      "mrioGeoMap",
      "mrioActiveContent",
      "mrioCountyCards",
      "mrioChart",
      "spaTierFilters",
      "spaPathList",
      "fiscalStateBadge",
      "fiscalGrandTotal",
      "fiscalSplitBar",
      "fiscalSplitLegend",
      "fiscalTiers",
      "fiscalNotes",
      "envContent",
      "envUnavailable",
      "envTotalCo2e",
      "envIntensity",
      "envChart",
      "envScopeRows",
      "envSourceNote",
      "auditCountySelect",
      "toggleAuditDrawerBtn",
      "auditDrawerBody",
      "auditLoadingState",
      "auditErrorState",
      "auditContent",
      "auditMacroStrip",
      "auditLpDiagnostics",
      "auditCommutingPartners",
      "auditHhSummary",
      "auditHouseholdsChart",
      "runVintagesList",

      // Tab 2: AI-Era Signed Scenarios
      "scenarioRegionOverride",
      "scenarioExportJsonBtn",
      "scenarioPresetGrid",
      "scenarioErrorBanner",
      "scenarioErrorMessage",
      "scenarioResultEyebrow",
      "scenarioResultTitle",
      "scenarioResultDesc",
      "scenarioBadgeRegion",
      "scenarioBadgeLegs",
      "scenarioBadgeMult",
      "scenarioKpiGrid",
      "scenarioDivergingChart",
      "scenarioLegsBody",
      "scenarioSatelliteBody",
      "scenarioTopSectorsBody",

      // Tab 3: 10-Year Lifecycle (NPV)
      "lifecycleExportJsonBtn",
      "lifecyclePresetGrid",
      "lifecycleRegionSelect",
      "lifecycleDiscountInput",
      "lifecycleDiscountVal",
      "lifecycleCrowdingToggle",
      "lifecycleUnempControl",
      "lifecycleUnempInput",
      "lifecycleUnempVal",
      "runLifecycleBtn",
      "lifecycleSpinner",
      "lifecycleBtnLabel",
      "lifecycleErrorBanner",
      "lifecycleErrorMessage",
      "lifecycleHeadline",
      "lifecycleSubline",
      "lifecycleBadgeHorizon",
      "lifecycleBadgeDiscount",
      "lifecycleBadgePhi",
      "lifecycleKpiGrid",
      "lifecycleOutputChart",
      "lifecycleJobsChart",
      "lifecycleYearTableBody",

      // Tab 4: Industry Contribution (HEM)
      "contribExportJsonBtn",
      "contribRegionSummary",
      "contribSectorSummary",
      "contribRpcSummary",
      "runContributionBtn",
      "contribSpinner",
      "contribBtnLabel",
      "contribErrorBanner",
      "contribErrorMessage",
      "contribHeadline",
      "contribSubline",
      "contribBadgeMult",
      "contribBadgeOvercount",
      "contribKpiGrid",
      "contribOvercountCallout",
      "contribChart",
      "contribDecompBody",
      "contribSupportedBody",
      "contribSatelliteStrip",

      // Code Export Modal
      "codeExportModal",
      "codeModalSubtitle",
      "closeCodeModalBtn",
      "closeCodeModalFooterBtn",
      "codeModalTabs",
      "codeModalContent",
      "copyCodeBtn",
      "copyCodeStatus",
    ];
    for (const id of ids) {
      dom[id] = document.getElementById(id);
    }
  }

  /* --------------------------------------------------------------------------
     Formatting & Escaping Utilities
     -------------------------------------------------------------------------- */
  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function isFiniteNum(v) {
    return typeof v === "number" && Number.isFinite(v);
  }

  function pickNumber(obj, keys) {
    if (!obj || typeof obj !== "object") return null;
    for (const k of keys) {
      if (isFiniteNum(obj[k])) return obj[k];
    }
    return null;
  }

  function isStatewideFips(fips) {
    return String(fips || "").endsWith("000");
  }

  function inferStateAbbr(fips, name) {
    const f = String(fips || "").padStart(5, "0");
    if (STATE_PREFIX_TO_ABBR[f.slice(0, 2)]) return STATE_PREFIX_TO_ABBR[f.slice(0, 2)];
    const m = String(name || "").match(/,\s*([A-Z]{2})$/);
    return m ? m[1] : "";
  }

  function fmtCurrencyCompact(usd, signed = false) {
    if (!isFiniteNum(usd)) return "—";
    const abs = Math.abs(usd);
    const sign = usd < 0 ? "−" : signed && usd > 0 ? "+" : "";
    if (abs >= 1e9) return `${sign}$${(abs / 1e9).toFixed(2)}B`;
    if (abs >= 1e6) return `${sign}$${(abs / 1e6).toFixed(2)}M`;
    if (abs >= 1e3) return `${sign}$${(abs / 1e3).toFixed(1)}K`;
    return `${sign}$${abs.toFixed(0)}`;
  }

  function fmtCurrencyExact(usd) {
    if (!isFiniteNum(usd)) return "—";
    return new Intl.NumberFormat("en-US", {
      style: "currency",
      currency: "USD",
      maximumFractionDigits: 0,
    }).format(usd);
  }

  function fmtJobs(n, signed = false) {
    if (!isFiniteNum(n)) return "—";
    const abs = Math.abs(n);
    const formatted = new Intl.NumberFormat("en-US", {
      maximumFractionDigits: abs >= 100 ? 0 : 1,
    }).format(abs);
    if (n < 0) return `−${formatted}`;
    if (signed && n > 0) return `+${formatted}`;
    return formatted;
  }

  function fmtInt(n, signed = false) {
    if (!isFiniteNum(n)) return "—";
    const formatted = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 }).format(Math.abs(n));
    if (n < 0) return `−${formatted}`;
    if (signed && n > 0) return `+${formatted}`;
    return formatted;
  }

  function fmtMult(v) {
    if (!isFiniteNum(v)) return "—";
    return `${v.toFixed(2)}x`;
  }

  function fmtPct(ratioOrPct, alreadyPct = false, decimals = 1) {
    if (!isFiniteNum(ratioOrPct)) return "—";
    const val = alreadyPct ? ratioOrPct : ratioOrPct * 100;
    return `${val.toFixed(decimals)}%`;
  }

  function fmtInputNumber(v) {
    if (!isFiniteNum(v)) return "";
    return new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 }).format(v);
  }

  function parseNumericInput(raw) {
    if (typeof raw === "number") return raw;
    const cleaned = String(raw || "")
      .trim()
      .replace(/[$,\s]/g, "")
      .toUpperCase();
    if (!cleaned) return NaN;
    const match = cleaned.match(/^(-?\d+(?:\.\d+)?)([KMB])?$/);
    if (!match) return Number(cleaned);
    let num = parseFloat(match[1]);
    const suffix = match[2];
    if (suffix === "K") num *= 1e3;
    else if (suffix === "M") num *= 1e6;
    else if (suffix === "B") num *= 1e9;
    return num;
  }

  function truncateLabel(text, maxLen = 36) {
    const s = String(text || "");
    return s.length > maxLen ? `${s.slice(0, maxLen - 1)}…` : s;
  }

  function getCountyName(fips) {
    const c = state.countyMap.get(fips);
    return c ? c.name : fips;
  }

  function shortCountyName(fips) {
    const c = state.countyMap.get(fips);
    if (!c) return fips;
    const clean = c.name.replace(/\s+County(?=,|$)/i, "");
    return clean;
  }

  function haversineKm(lat1, lon1, lat2, lon2) {
    const toRad = (d) => (d * Math.PI) / 180;
    const R = 6371;
    const dLat = toRad(lat2 - lat1);
    const dLon = toRad(lon2 - lon1);
    const a =
      Math.sin(dLat / 2) ** 2 +
      Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) ** 2;
    return 2 * R * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
  }

  /* --------------------------------------------------------------------------
     API Client Helpers
     -------------------------------------------------------------------------- */
  async function apiJson(url, options = {}) {
    const resp = await fetch(url, {
      headers: {
        Accept: "application/json",
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...(options.headers || {}),
      },
      ...options,
    });
    const text = await resp.text();
    let payload = null;
    try {
      payload = text ? JSON.parse(text) : null;
    } catch {
      payload = null;
    }
    if (!resp.ok) {
      const detail =
        (payload && (payload.detail || payload.message || payload.error)) ||
        `HTTP ${resp.status} ${resp.statusText}`;
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return payload;
  }

  /* --------------------------------------------------------------------------
     Initialization & Data Hydration
     -------------------------------------------------------------------------- */
  async function init() {
    cacheDom();
    bindEvents();
    renderQuickAmountChips();

    try {
      const [healthRes, regionsRes, sectorsRes] = await Promise.allSettled([
        apiJson("/api/v1/health"),
        apiJson("/api/v1/regions"),
        apiJson("/api/v1/sectors"),
      ]);

      if (healthRes.status === "fulfilled" && healthRes.value) {
        applyHealth(healthRes.value);
      } else {
        setHealthStatus(false, "API Unreachable");
      }

      if (regionsRes.status === "fulfilled" && regionsRes.value) {
        applyRegions(regionsRes.value);
      } else {
        applyRegions({ presets: FALLBACK_REGION_PRESETS, counties: [] });
      }

      if (sectorsRes.status === "fulfilled" && sectorsRes.value) {
        applySectors(sectorsRes.value);
      }

      applyScenario("triangle-biotech", { autoRun: true });
    } catch (err) {
      showCanvasError("Initialization failed", err.message || String(err));
    }
  }

  function setHealthStatus(online, text) {
    dom.healthStatusPill.classList.toggle("is-online", online);
    dom.healthStatusPill.classList.toggle("is-offline", !online);
    dom.healthStatusText.textContent = text;
  }

  function applyHealth(health) {
    state.health = health;
    if (health.version) {
      dom.healthVersionPill.textContent = `v${health.version}`;
    }
    const ok = String(health.status || "").toLowerCase() === "ok";
    setHealthStatus(ok, ok ? "Engine Ready" : `Status: ${health.status || "unknown"}`);

    const nSectors = health.n_sectors || state.sectors.length || 402;
    const nStates = health.n_states || (Array.isArray(health.built_states) ? health.built_states.length : 1);
    const nCounties = health.n_counties || state.counties.length || 100;
    dom.catalogMeta.textContent =
      nStates > 1
        ? `${nSectors} sectors · ${nStates} states · ${nCounties} counties`
        : `${nSectors} sectors · ${nCounties} counties`;

    const pills = [];
    if (health.vintages && typeof health.vintages === "object") {
      pills.push(...formatCompactVintagePills(health.vintages));
    }
    if (nStates > 1) {
      pills.push(`${nStates} States · ${nCounties} Counties`);
    }
    if (pills.length) {
      dom.vintageStrip.innerHTML = [...new Set(pills)]
        .slice(0, 6)
        .map((p) => `<span class="vintage-pill">${escapeHtml(p)}</span>`)
        .join("");
    }
  }

  function formatCompactVintagePills(vintages) {
    const entries = Object.entries(vintages);
    if (!entries.length) return [];
    const badges = [];
    for (const [k, v] of entries) {
      const key = k.toLowerCase();
      const val = String(v);
      if (key.includes("bea") && (key.includes("io") || key.includes("national") || key.includes("summary"))) {
        badges.push("BEA I-O 2025");
      } else if (key.includes("bea") && (key.includes("regional") || key.includes("gdp"))) {
        badges.push("BEA GDP 2025");
      } else if (key.includes("qcew") || key.includes("bls")) {
        badges.push("BLS QCEW 2025");
      } else if (key.includes("lodes")) {
        badges.push("LODES8 2024");
      } else if (key.includes("acs")) {
        badges.push("ACS5 2024");
      } else if (key.includes("epa") || key.includes("ghg") || key.includes("useeio")) {
        badges.push("EPA GHG v1.3");
      } else if (badges.length < 5 && val.length <= 24) {
        badges.push(val);
      }
    }
    return [...new Set(badges)].slice(0, 5);
  }

  function applyRegions(data) {
    const presets =
      Array.isArray(data.presets) && data.presets.length ? data.presets : FALLBACK_REGION_PRESETS;
    const countiesRaw = Array.isArray(data.counties) ? data.counties : [];

    state.presets = presets;
    state.counties = countiesRaw
      .map((c) => {
        const fips = String(c.fips).padStart(5, "0");
        const name = String(c.name || fips);
        const gdpM = isFiniteNum(c.gdp_2025_m)
          ? c.gdp_2025_m
          : isFiniteNum(c.gdp_2025_k)
          ? c.gdp_2025_k / 1000
          : isFiniteNum(c.gdp_2025_usd)
          ? c.gdp_2025_usd / 1e6
          : null;
        return {
          fips,
          name,
          state_abbr: String(c.state_abbr || inferStateAbbr(fips, name)).toUpperCase(),
          lat: isFiniteNum(c.lat) ? c.lat : null,
          lon: isFiniteNum(c.lon) ? c.lon : null,
          gdp_2025_m: gdpM,
          population_2025: isFiniteNum(c.population_2025) ? c.population_2025 : null,
          lodes_commute_retention_rate: isFiniteNum(c.lodes_commute_retention_rate)
            ? c.lodes_commute_retention_rate
            : null,
        };
      })
      .sort((a, b) => {
        const aState = isStatewideFips(a.fips);
        const bState = isStatewideFips(b.fips);
        if (aState !== bState) return aState ? -1 : 1;
        return (b.gdp_2025_m || 0) - (a.gdp_2025_m || 0);
      });

    state.countyMap = new Map(state.counties.map((c) => [c.fips, c]));

    if (presets.length) {
      dom.regionPresetPills.innerHTML = presets
        .map(
          (p) =>
            `<button type="button" class="mini-pill" data-region-preset="${escapeHtml(p.id)}">${escapeHtml(
              p.name.replace(/\s*\([^)]*\)/, "")
            )}</button>`
        )
        .join("");
    }

    populateRegionDropdowns();
    populateAuditCountySelect();
    renderSelectedCounties();
    renderMrioCounties();
    syncContributionSummaryPills();
  }

  function populateRegionDropdowns() {
    const presetOpts = state.presets
      .map((p) => `<option value="preset:${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`)
      .join("");

    if (dom.scenarioRegionOverride) {
      dom.scenarioRegionOverride.innerHTML = `<option value="">Scenario Default Region</option><option value="current">Current Tab 01 Study Region</option>${presetOpts}`;
    }

    if (dom.lifecycleRegionSelect) {
      dom.lifecycleRegionSelect.innerHTML = `<option value="">Preset Default Region</option><option value="current">Current Tab 01 Study Region</option>${presetOpts}`;
    }
  }

  function applySectors(data) {
    const raw = Array.isArray(data.sectors) ? data.sectors : Array.isArray(data) ? data : [];
    state.sectors = raw.map((s) => ({
      code: String(s.code),
      name: String(s.name || s.code),
      sector_group: String(s.sector_group || ""),
      summary_code: String(s.summary_code || ""),
      national_output_m: isFiniteNum(s.national_output_m) ? s.national_output_m : null,
      jobs_per_million_output: isFiniteNum(s.jobs_per_million_output) ? s.jobs_per_million_output : null,
      va_per_output: isFiniteNum(s.va_per_output) ? s.va_per_output : null,
      labor_income_per_output: isFiniteNum(s.labor_income_per_output) ? s.labor_income_per_output : null,
    }));
    state.sectorMap = new Map(state.sectors.map((s) => [s.code, s]));

    if (state.sectors.length && !state.sectorMap.has(state.selectedSectorCode)) {
      state.selectedSectorCode = state.sectors[0].code;
    }
    renderSelectedSector();
    syncContributionSummaryPills();
  }

  /* --------------------------------------------------------------------------
     Event Wiring
     -------------------------------------------------------------------------- */
  function bindEvents() {
    // 1. Top AI Natural-Language Command Bar
    dom.nlCommandForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const prompt = dom.nlPromptInput.value.trim();
      if (prompt.length < 2) {
        dom.nlPromptInput.focus();
        return;
      }
      runNlShock(prompt);
    });

    dom.nlPromptChips.addEventListener("click", (e) => {
      const chip = e.target.closest("[data-nl-prompt]");
      if (!chip) return;
      const prompt = chip.dataset.nlPrompt;
      dom.nlPromptInput.value = prompt;
      runNlShock(prompt);
    });

    dom.nlVerifyDismissBtn.addEventListener("click", () => {
      dom.nlVerifyBar.hidden = true;
    });

    // 2. 4 Editorial Studio Mode Tabs
    dom.studioModeTabs.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-studio-tab]");
      if (!btn) return;
      switchStudioTab(btn.dataset.studioTab);
    });

    // 3. Header 6-State Showcase Presets
    dom.headerPresets.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-scenario]");
      if (!btn) return;
      applyScenario(btn.dataset.scenario, { autoRun: true });
    });

    // 4. State Filter Pills
    dom.stateFilterPills.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-state-filter]");
      if (!btn) return;
      state.stateFilter = btn.dataset.stateFilter;
      for (const b of dom.stateFilterPills.querySelectorAll("[data-state-filter]")) {
        b.classList.toggle("is-active", b === btn);
      }
      if (!dom.countyDropdown.hidden) {
        renderCountyDropdown(dom.countySearchInput.value);
      }
    });

    // 5. Region preset pills
    dom.regionPresetPills.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-region-preset]");
      if (!btn) return;
      const presetId = btn.dataset.regionPreset;
      const preset =
        state.presets.find((p) => p.id === presetId) ||
        FALLBACK_REGION_PRESETS.find((p) => p.id === presetId);
      if (preset && Array.isArray(preset.fips)) {
        setSelectedFips([...preset.fips]);
      }
      clearActiveHeaderScenario();
    });

    // County chips removal
    dom.selectedCountyChips.addEventListener("click", (e) => {
      const rm = e.target.closest("[data-remove-fips]");
      if (!rm) return;
      const fips = rm.dataset.removeFips;
      if (state.selectedFips.length <= 1) {
        showFormAlert("At least one study region county must remain selected.");
        return;
      }
      setSelectedFips(state.selectedFips.filter((f) => f !== fips));
      clearActiveHeaderScenario();
    });

    // County combobox
    dom.countySearchInput.addEventListener("focus", () => renderCountyDropdown(dom.countySearchInput.value));
    dom.countySearchInput.addEventListener("input", () => renderCountyDropdown(dom.countySearchInput.value));
    dom.countyDropdown.addEventListener("click", (e) => {
      const opt = e.target.closest("[data-county-fips]");
      if (!opt) return;
      addStudyFips(opt.dataset.countyFips);
      dom.countySearchInput.value = "";
      closeDropdown(dom.countyDropdown, dom.countySearchInput);
      clearActiveHeaderScenario();
    });

    // Sector combobox (402 BEA industries)
    dom.sectorSearchInput.addEventListener("focus", () => renderSectorDropdown(dom.sectorSearchInput.value));
    dom.sectorSearchInput.addEventListener("input", () => renderSectorDropdown(dom.sectorSearchInput.value));
    dom.sectorDropdown.addEventListener("click", (e) => {
      const opt = e.target.closest("[data-sector-code]");
      if (!opt) return;
      state.selectedSectorCode = opt.dataset.sectorCode;
      renderSelectedSector();
      if (state.priceBasis === "purchaser") {
        loadMarginPreview(state.selectedSectorCode, state.demandChannel);
      }
      syncContributionSummaryPills();
      dom.sectorSearchInput.value = "";
      closeDropdown(dom.sectorDropdown, dom.sectorSearchInput);
      clearActiveHeaderScenario();
    });

    // Shock type toggle
    dom.shockTypeControl.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-shock-type]");
      if (!btn) return;
      setShockType(btn.dataset.shockType);
      clearActiveHeaderScenario();
    });

    // Amount input formatting
    dom.amountInput.addEventListener("blur", () => {
      const parsed = parseNumericInput(dom.amountInput.value);
      if (isFiniteNum(parsed) && parsed > 0) {
        state.amount = parsed;
        dom.amountInput.value = fmtInputNumber(parsed);
      }
    });
    dom.amountInput.addEventListener("input", () => {
      clearActiveHeaderScenario();
      clearFormAlert();
    });

    // Quick amount chips
    dom.quickAmountChips.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-quick-amount]");
      if (!btn) return;
      const val = Number(btn.dataset.quickAmount);
      if (isFiniteNum(val) && val > 0) {
        state.amount = val;
        dom.amountInput.value = fmtInputNumber(val);
        highlightQuickAmounts();
        clearActiveHeaderScenario();
      }
    });

    // Price Basis toggle (Producer vs Purchaser BEA Margining)
    dom.priceBasisControl.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-price-basis]");
      if (!btn) return;
      setPriceBasis(btn.dataset.priceBasis);
      clearActiveHeaderScenario();
    });

    dom.demandChannelControl.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-demand-channel]");
      if (!btn) return;
      setDemandChannel(btn.dataset.demandChannel);
      clearActiveHeaderScenario();
    });

    // RPC method segmented grid
    dom.rpcMethodControl.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-rpc-method]");
      if (!btn) return;
      setRpcMethod(btn.dataset.rpcMethod);
      syncContributionSummaryPills();
      clearActiveHeaderScenario();
    });

    dom.flqDeltaInput.addEventListener("input", () => {
      const val = parseFloat(dom.flqDeltaInput.value);
      state.flqDelta = val;
      dom.flqDeltaValue.textContent = val.toFixed(2);
    });

    // CGE-Lite Crowding-Out toggle & slider
    dom.crowdingOutToggle.addEventListener("change", () => {
      state.applyCrowdingOut = dom.crowdingOutToggle.checked;
      dom.cgeOptionsWrap.hidden = !state.applyCrowdingOut;
      clearActiveHeaderScenario();
    });

    dom.unemploymentRateInput.addEventListener("input", () => {
      const pct = parseFloat(dom.unemploymentRateInput.value);
      state.unemploymentRate = pct / 100;
      dom.unemploymentRateValue.textContent = `${pct.toFixed(1)}%`;
    });

    // MRIO toggle & spillover county picker
    dom.mrioToggle.addEventListener("change", () => {
      state.includeMrio = dom.mrioToggle.checked;
      dom.mrioPickerWrap.hidden = !state.includeMrio;
      if (state.includeMrio && state.mrioFips.length === 0) {
        autoPopulateMrioNeighbors();
      }
      clearActiveHeaderScenario();
    });

    dom.autoPopulateMrioBtn.addEventListener("click", () => {
      autoPopulateMrioNeighbors();
      clearActiveHeaderScenario();
    });

    dom.mrioCountyChips.addEventListener("click", (e) => {
      const rm = e.target.closest("[data-remove-mrio]");
      if (!rm) return;
      state.mrioFips = state.mrioFips.filter((f) => f !== rm.dataset.removeMrio);
      renderMrioCounties();
      clearActiveHeaderScenario();
    });

    dom.mrioSearchInput.addEventListener("focus", () => renderMrioDropdown(dom.mrioSearchInput.value));
    dom.mrioSearchInput.addEventListener("input", () => renderMrioDropdown(dom.mrioSearchInput.value));
    dom.mrioDropdown.addEventListener("click", (e) => {
      const opt = e.target.closest("[data-mrio-fips]");
      if (!opt) return;
      const fips = opt.dataset.mrioFips;
      if (!isStatewideFips(fips) && !state.selectedFips.includes(fips) && !state.mrioFips.includes(fips)) {
        state.mrioFips.push(fips);
        renderMrioCounties();
      }
      dom.mrioSearchInput.value = "";
      closeDropdown(dom.mrioDropdown, dom.mrioSearchInput);
    });

    // Quick enable MRIO from section 04 banner
    dom.quickEnableMrioBtn.addEventListener("click", () => {
      state.includeMrio = true;
      dom.mrioToggle.checked = true;
      dom.mrioPickerWrap.hidden = false;
      if (!state.mrioFips.length) autoPopulateMrioNeighbors();
      runShockModel();
    });

    // Monte Carlo uncertainty toggle
    dom.uncertaintyToggle.addEventListener("change", () => {
      state.includeUncertainty = dom.uncertaintyToggle.checked;
      dom.mcOptionsWrap.hidden = !state.includeUncertainty;
      clearActiveHeaderScenario();
    });

    dom.mcDrawsSelect.addEventListener("change", () => {
      state.mcDraws = Number(dom.mcDrawsSelect.value) || 80;
    });

    // Form submit + Cmd/Ctrl+Enter shortcut
    dom.shockForm.addEventListener("submit", (e) => {
      e.preventDefault();
      runShockModel();
    });

    document.addEventListener("keydown", (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "Enter" && state.activeStudioTab === "single") {
        e.preventDefault();
        runShockModel();
      } else if (e.key === "Escape") {
        closeAllDropdowns();
        if (!dom.codeExportModal.hidden) closeCodeModal();
      }
    });

    // Close dropdowns when clicking outside
    document.addEventListener("click", (e) => {
      if (!dom.countyCombobox.contains(e.target)) {
        closeDropdown(dom.countyDropdown, dom.countySearchInput);
      }
      if (!dom.sectorCombobox.contains(e.target)) {
        closeDropdown(dom.sectorDropdown, dom.sectorSearchInput);
      }
      if (!dom.mrioCombobox.contains(e.target)) {
        closeDropdown(dom.mrioDropdown, dom.mrioSearchInput);
      }
    });

    dom.retryRunBtn.addEventListener("click", () => runShockModel());

    // Decomposition chart mode toggle
    dom.decompChartMode.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-mode]");
      if (!btn) return;
      state.decompChartMode = btn.dataset.mode;
      for (const b of dom.decompChartMode.querySelectorAll("[data-mode]")) {
        b.classList.toggle("is-active", b === btn);
      }
      if (state.lastResult) renderDecompChart(state.lastResult);
    });

    // Sortable top 15 sectors table
    dom.topSectorsTable.querySelector("thead").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-sort-key]");
      if (!btn) return;
      const key = btn.dataset.sortKey;
      if (state.sectorSortKey === key) {
        state.sectorSortAsc = !state.sectorSortAsc;
      } else {
        state.sectorSortKey = key;
        state.sectorSortAsc = key === "code" || key === "name";
      }
      for (const b of dom.topSectorsTable.querySelectorAll("[data-sort-key]")) {
        b.classList.toggle("is-sorted", b === btn);
        b.classList.toggle("is-asc", b === btn && state.sectorSortAsc);
      }
      if (state.lastResult) renderTopSectorsTable(state.lastResult.top_sectors || []);
    });

    // SPA tier filters
    dom.spaTierFilters.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-tier]");
      if (!btn) return;
      state.spaTierFilter = btn.dataset.tier;
      for (const b of dom.spaTierFilters.querySelectorAll("[data-tier]")) {
        b.classList.toggle("is-active", b === btn);
      }
      if (state.lastResult) renderSpaPaths(state.lastResult.supply_chain_paths || []);
    });

    // County Audit Drawer selector & collapse toggle
    dom.auditCountySelect.addEventListener("change", () => {
      state.auditFips = dom.auditCountySelect.value;
      loadCountyAudit(state.auditFips);
    });

    dom.toggleAuditDrawerBtn.addEventListener("click", () => {
      const willHide = !dom.auditDrawerBody.hidden;
      dom.auditDrawerBody.hidden = willHide;
      dom.toggleAuditDrawerBtn.setAttribute("aria-expanded", String(!willHide));
      dom.toggleAuditDrawerBtn.textContent = willHide ? "Expand" : "Collapse";
      if (!willHide && window.Plotly) {
        setTimeout(() => resizePlot(dom.auditHouseholdsChart), 60);
      }
    });

    // Tab 1 Exports
    dom.exportJsonBtn.addEventListener("click", exportCurrentJson);
    dom.exportMdBtn.addEventListener("click", exportCurrentMarkdown);

    // Tab 2: Composite Scenarios
    dom.scenarioPresetGrid.addEventListener("click", (e) => {
      const card = e.target.closest("[data-composite-id]");
      if (!card) return;
      runCompositeScenarioById(card.dataset.compositeId);
    });

    dom.scenarioRegionOverride.addEventListener("change", () => {
      if (state.activeCompositeId) {
        runCompositeScenarioById(state.activeCompositeId);
      }
    });

    dom.scenarioExportJsonBtn.addEventListener("click", () => {
      if (!state.lastCompositeResult) return;
      const sid = state.lastCompositeResult.scenario_id || "composite_scenario";
      triggerDownload(
        `opensam_scenario_${sid}.json`,
        JSON.stringify(state.lastCompositeResult, null, 2),
        "application/json"
      );
    });

    // Tab 3: 10-Year Lifecycle
    dom.lifecyclePresetGrid.addEventListener("click", (e) => {
      const card = e.target.closest("[data-lifecycle-id]");
      if (!card) return;
      state.activeLifecycleId = card.dataset.lifecycleId;
      highlightLifecyclePresetCards();
      runLifecycleSimulation();
    });

    dom.lifecycleDiscountInput.addEventListener("input", () => {
      const pct = parseFloat(dom.lifecycleDiscountInput.value);
      state.lifecycleDiscountRate = pct / 100;
      dom.lifecycleDiscountVal.textContent = `${pct.toFixed(1)}%`;
    });

    dom.lifecycleCrowdingToggle.addEventListener("change", () => {
      state.lifecycleCrowdingOut = dom.lifecycleCrowdingToggle.checked;
      dom.lifecycleUnempControl.hidden = !state.lifecycleCrowdingOut;
    });

    dom.lifecycleUnempInput.addEventListener("input", () => {
      const pct = parseFloat(dom.lifecycleUnempInput.value);
      state.lifecycleUnemploymentRate = pct / 100;
      dom.lifecycleUnempVal.textContent = `${pct.toFixed(1)}%`;
    });

    dom.runLifecycleBtn.addEventListener("click", () => runLifecycleSimulation());

    dom.lifecycleExportJsonBtn.addEventListener("click", () => {
      if (!state.lastLifecycleResult) return;
      triggerDownload(
        `opensam_lifecycle_${state.activeLifecycleId}.json`,
        JSON.stringify(state.lastLifecycleResult, null, 2),
        "application/json"
      );
    });

    // Tab 4: Industry Contribution (HEM)
    dom.runContributionBtn.addEventListener("click", () => runContributionAnalysis());
    dom.contribExportJsonBtn.addEventListener("click", () => {
      if (!state.lastContributionResult) return;
      triggerDownload(
        `opensam_contribution_${state.selectedFips.join("-")}_${state.selectedSectorCode}.json`,
        JSON.stringify(state.lastContributionResult, null, 2),
        "application/json"
      );
    });

    // "Use in AI / Code" Modal triggers (works from any tab)
    document.addEventListener("click", (e) => {
      const trigger = e.target.closest("[data-open-code-modal]");
      if (!trigger) return;
      openCodeModal(trigger.dataset.openCodeModal || state.activeStudioTab);
    });

    dom.closeCodeModalBtn.addEventListener("click", closeCodeModal);
    dom.closeCodeModalFooterBtn.addEventListener("click", closeCodeModal);
    dom.codeExportModal.addEventListener("click", (e) => {
      if (e.target === dom.codeExportModal) closeCodeModal();
    });

    dom.codeModalTabs.addEventListener("click", (e) => {
      const tab = e.target.closest("[data-code-tab]");
      if (!tab) return;
      state.activeCodeTab = tab.dataset.codeTab;
      renderCodeModalSnippet();
    });

    dom.copyCodeBtn.addEventListener("click", copyCodeModalSnippet);

    // Resize Plotly charts smoothly on viewport changes
    let resizeTimer = null;
    window.addEventListener("resize", () => {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(resizeAllVisiblePlots, 160);
    });
  }

  function resizePlot(el) {
    if (window.Plotly && el && el.dataset.plotlyRendered === "1") {
      try {
        window.Plotly.Plots.resize(el);
      } catch {
        // ignore resize errors on hidden elements
      }
    }
  }

  function resizeAllVisiblePlots() {
    const boxes = [
      dom.decompChart,
      dom.topSectorsChart,
      dom.rpcComparisonChart,
      dom.mrioGeoMap,
      dom.mrioChart,
      dom.envChart,
      dom.auditHouseholdsChart,
      dom.scenarioDivergingChart,
      dom.lifecycleOutputChart,
      dom.lifecycleJobsChart,
      dom.contribChart,
    ];
    for (const el of boxes) {
      if (el && el.offsetParent !== null) {
        resizePlot(el);
      }
    }
  }

  /* --------------------------------------------------------------------------
     Studio Mode Tab Switching
     -------------------------------------------------------------------------- */
  function switchStudioTab(tabKey) {
    state.activeStudioTab = tabKey;

    for (const btn of dom.studioModeTabs.querySelectorAll("[data-studio-tab]")) {
      const active = btn.dataset.studioTab === tabKey;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", String(active));
    }

    dom.tabPanelSingle.hidden = tabKey !== "single";
    dom.tabPanelScenarios.hidden = tabKey !== "scenarios";
    dom.tabPanelLifecycle.hidden = tabKey !== "lifecycle";
    dom.tabPanelContribution.hidden = tabKey !== "contribution";
    dom.singlePresetBar.hidden = tabKey !== "single";

    if (tabKey === "scenarios" && !state.scenariosLoaded) {
      initScenariosTab();
    } else if (tabKey === "lifecycle" && !state.lifecycleLoaded) {
      initLifecycleTab();
    } else if (tabKey === "contribution") {
      syncContributionSummaryPills();
      if (!state.contributionLoaded) {
        runContributionAnalysis();
      }
    }

    setTimeout(resizeAllVisiblePlots, 60);
  }

  /* --------------------------------------------------------------------------
     Top AI Natural-Language Command Bar (POST /api/v1/nl-shock)
     -------------------------------------------------------------------------- */
  async function runNlShock(prompt) {
    if (state.isNlRunning) return;
    state.isNlRunning = true;
    dom.nlAnalyzeBtn.disabled = true;
    dom.nlSpinner.hidden = false;
    dom.nlAnalyzeLabel.textContent = "Parsing…";

    try {
      const t0 = performance.now();
      const resp = await apiJson("/api/v1/nl-shock", {
        method: "POST",
        body: JSON.stringify({ prompt, execute: true }),
      });
      const elapsed = Math.round(performance.now() - t0);
      state.lastNlResponse = resp;
      renderNlVerificationBar(resp, prompt);

      const res = resp.result;
      const resultType = resp.result_type || (res && Array.isArray(res.legs) ? "composite_scenario" : res ? "shock" : null);

      if (res && resultType === "composite_scenario") {
        switchStudioTab("scenarios");
        if (!state.scenariosLoaded) {
          await loadScenarioPresetsOnly();
        }
        state.lastCompositeResult = res;
        dom.scenarioExportJsonBtn.disabled = false;
        renderCompositeScenarioResult(res, { fromNlPrompt: prompt });
      } else if (res && resultType === "shock") {
        switchStudioTab("single");
        syncControlsFromNlShock(resp, res);
        state.lastResult = res;
        state.lastLatencyMs = elapsed;
        renderAllResults(res, elapsed);
        dom.exportJsonBtn.disabled = false;
        dom.exportMdBtn.disabled = false;

        const primaryFips = (res.region_fips && res.region_fips[0]) || state.selectedFips[0];
        if (primaryFips) {
          state.auditFips = primaryFips;
          if (dom.auditCountySelect.querySelector(`option[value="${primaryFips}"]`)) {
            dom.auditCountySelect.value = primaryFips;
          }
          loadCountyAudit(primaryFips);
        }
      }
    } catch (err) {
      dom.nlVerifyBar.hidden = false;
      dom.nlVerifyBar.className = "nl-verify-bar is-error";
      dom.nlVerifyStatusBadge.textContent = "PARSE ERROR";
      dom.nlVerifyPromptText.textContent = `"${prompt}"`;
      dom.nlVerifyGrid.innerHTML = "";
      dom.nlVerifyWarnings.hidden = false;
      dom.nlVerifyWarnings.textContent = err.message || "Failed to execute /api/v1/nl-shock.";
    } finally {
      state.isNlRunning = false;
      dom.nlAnalyzeBtn.disabled = false;
      dom.nlSpinner.hidden = true;
      dom.nlAnalyzeLabel.textContent = "Analyze";
    }
  }

  function renderNlVerificationBar(resp, prompt) {
    const parsed = resp.parsed || {};
    const region = resp.region || parsed.region || {};
    const sector = resp.selected_sector || parsed.selected_sector || null;
    const shockReq = parsed.shock_request || {};
    const res = resp.result || {};

    const conf = isFiniteNum(resp.confidence)
      ? resp.confidence
      : isFiniteNum(parsed.confidence)
      ? parsed.confidence
      : sector && isFiniteNum(sector.confidence)
      ? Math.min(sector.confidence, isFiniteNum(region.confidence) ? region.confidence : sector.confidence)
      : 0;
    const confPct = Math.round(conf * 100);
    const confClass = confPct >= 80 ? "is-high" : confPct >= 50 ? "is-mid" : "is-low";

    const fipsArr = region.fips || shockReq.fips || res.region_fips || [];
    const regionName = region.name || res.region_name || fipsArr.join(", ") || "—";
    const fipsStr = fipsArr.length ? fipsArr.join(", ") : "—";

    const secCode = (sector && sector.code) || shockReq.sector_code || res.sector_code || "—";
    const secName = (sector && sector.name) || res.sector_name || "Multi-sector";

    const priceBasis = shockReq.price_basis || parsed.price_basis || res.price_basis || "producer";
    const crowding =
      Boolean(shockReq.apply_crowding_out || parsed.apply_crowding_out || res.supply_constrained);
    const signVal = parsed.sign === -1 || (isFiniteNum(parsed.amount) && parsed.amount < 0) ? "Negative (−)" : "Positive (+)";

    const ok = resp.parsed_ok !== false && parsed.parsed_ok !== false;
    dom.nlVerifyBar.hidden = false;
    dom.nlVerifyBar.className = `nl-verify-bar ${!ok ? "is-error" : confPct < 60 ? "is-warning" : ""}`;
    dom.nlVerifyStatusBadge.textContent = ok
      ? "DETERMINISTIC PARSE VERIFIED · 0% LLM MATH"
      : "NEEDS CLARIFICATION";
    dom.nlVerifyPromptText.textContent = `"${prompt}"`;

    dom.nlVerifyGrid.innerHTML = `
      <div class="nl-verify-pill">
        <span class="nl-verify-pill-label">Resolved County FIPS</span>
        <span class="nl-verify-pill-val">${escapeHtml(regionName)} <span class="mono">(${escapeHtml(fipsStr)})</span></span>
      </div>
      <div class="nl-verify-pill">
        <span class="nl-verify-pill-label">BEA 402 Industry</span>
        <span class="nl-verify-pill-val"><span class="mono">${escapeHtml(secCode)}</span> · ${escapeHtml(truncateLabel(secName, 42))}</span>
      </div>
      <div class="nl-verify-pill ${confClass}">
        <span class="nl-verify-pill-label">Parse Confidence</span>
        <span class="nl-verify-pill-val mono">${confPct}%</span>
      </div>
      <div class="nl-verify-pill">
        <span class="nl-verify-pill-label">Price Basis</span>
        <span class="nl-verify-pill-val">${priceBasis === "purchaser" ? "Purchaser (BEA Margined)" : "Producer Price"}</span>
      </div>
      <div class="nl-verify-pill">
        <span class="nl-verify-pill-label">CGE-Lite Crowding-Out</span>
        <span class="nl-verify-pill-val">${crowding ? "Active (Tight Labor)" : "Unconstrained Linear"}</span>
      </div>
      <div class="nl-verify-pill">
        <span class="nl-verify-pill-label">Direction</span>
        <span class="nl-verify-pill-val">${escapeHtml(signVal)}</span>
      </div>`;

    const warnings = resp.warnings || parsed.warnings || [];
    if (Array.isArray(warnings) && warnings.length) {
      dom.nlVerifyWarnings.hidden = false;
      dom.nlVerifyWarnings.textContent = `Parser notes: ${warnings.join(" · ")}`;
    } else {
      dom.nlVerifyWarnings.hidden = true;
      dom.nlVerifyWarnings.textContent = "";
    }
  }

  function syncControlsFromNlShock(resp, res) {
    const req = (resp.parsed && resp.parsed.shock_request) || {};
    clearActiveHeaderScenario();

    if (Array.isArray(res.region_fips) && res.region_fips.length) {
      setSelectedFips(res.region_fips);
    } else if (Array.isArray(req.fips) && req.fips.length) {
      setSelectedFips(req.fips);
    }

    if (res.sector_code || req.sector_code) {
      state.selectedSectorCode = res.sector_code || req.sector_code;
      renderSelectedSector();
    }

    const sType = res.shock_type || req.shock_type || "output";
    setShockType(sType, false);

    const amt = isFiniteNum(res.input_amount) ? res.input_amount : req.amount;
    if (isFiniteNum(amt) && amt > 0) {
      state.amount = amt;
      dom.amountInput.value = fmtInputNumber(amt);
      highlightQuickAmounts();
    }

    setPriceBasis(res.price_basis || req.price_basis || "producer");
    if (req.demand_channel) {
      setDemandChannel(req.demand_channel);
    }
    if (res.rpc_method || req.rpc_method) {
      setRpcMethod(res.rpc_method || req.rpc_method);
    }

    const crowd = Boolean(res.supply_constrained || req.apply_crowding_out);
    state.applyCrowdingOut = crowd;
    dom.crowdingOutToggle.checked = crowd;
    dom.cgeOptionsWrap.hidden = !crowd;
    if (isFiniteNum(req.unemployment_rate)) {
      state.unemploymentRate = req.unemployment_rate;
      const pct = req.unemployment_rate * 100;
      dom.unemploymentRateInput.value = pct.toFixed(1);
      dom.unemploymentRateValue.textContent = `${pct.toFixed(1)}%`;
    }
  }

  /* --------------------------------------------------------------------------
     Control State Helpers (Tab 1)
     -------------------------------------------------------------------------- */
  function applyScenario(key, { autoRun = false } = {}) {
    const sc = SHOWCASE_SCENARIOS[key];
    if (!sc) return;

    state.activeScenarioKey = key;
    for (const btn of dom.headerPresets.querySelectorAll("[data-scenario]")) {
      btn.classList.toggle("is-active", btn.dataset.scenario === key);
    }

    setSelectedFips([...sc.fips]);
    state.selectedSectorCode = sc.sector_code;
    renderSelectedSector();

    setShockType(sc.shock_type, false);
    state.amount = sc.amount;
    dom.amountInput.value = fmtInputNumber(sc.amount);
    highlightQuickAmounts();

    setPriceBasis(sc.price_basis || "producer");
    setDemandChannel(sc.demand_channel || "auto");

    setRpcMethod(sc.rpc_method);
    state.flqDelta = sc.flq_delta;
    dom.flqDeltaInput.value = String(sc.flq_delta);
    dom.flqDeltaValue.textContent = sc.flq_delta.toFixed(2);

    state.applyCrowdingOut = Boolean(sc.apply_crowding_out);
    dom.crowdingOutToggle.checked = state.applyCrowdingOut;
    dom.cgeOptionsWrap.hidden = !state.applyCrowdingOut;
    state.unemploymentRate = isFiniteNum(sc.unemployment_rate) ? sc.unemployment_rate : 0.038;
    const unempPct = state.unemploymentRate * 100;
    dom.unemploymentRateInput.value = unempPct.toFixed(1);
    dom.unemploymentRateValue.textContent = `${unempPct.toFixed(1)}%`;

    state.includeMrio = Boolean(sc.include_mrio);
    dom.mrioToggle.checked = state.includeMrio;
    dom.mrioPickerWrap.hidden = !state.includeMrio;
    const validMrio = [...(sc.mrio_fips || [])].filter(
      (f) => !sc.fips.includes(f) && (state.countyMap.size === 0 || state.countyMap.has(f))
    );
    state.mrioFips = validMrio;
    if (state.includeMrio && state.mrioFips.length === 0) {
      autoPopulateMrioNeighbors();
    } else {
      renderMrioCounties();
    }

    state.includeUncertainty = Boolean(sc.include_uncertainty);
    dom.uncertaintyToggle.checked = state.includeUncertainty;
    dom.mcOptionsWrap.hidden = !state.includeUncertainty;
    state.mcDraws = sc.mc_draws || 80;
    dom.mcDrawsSelect.value = String(state.mcDraws);

    clearFormAlert();
    syncContributionSummaryPills();
    if (autoRun) {
      runShockModel();
    }
  }

  function clearActiveHeaderScenario() {
    state.activeScenarioKey = null;
    for (const btn of dom.headerPresets.querySelectorAll("[data-scenario]")) {
      btn.classList.remove("is-active");
    }
  }

  function setSelectedFips(fipsList) {
    const clean = [...new Set(fipsList.map((f) => String(f).padStart(5, "0")))];
    state.selectedFips = clean.length ? clean : ["37183"];
    state.mrioFips = state.mrioFips.filter((f) => !state.selectedFips.includes(f));
    if (state.includeMrio && state.mrioFips.length === 0 && !state.selectedFips.some(isStatewideFips)) {
      autoPopulateMrioNeighbors();
    }
    renderSelectedCounties();
    renderMrioCounties();
    syncRegionPresetHighlights();
    syncContributionSummaryPills();

    const primary = state.selectedFips[0];
    if (primary && primary !== state.auditFips) {
      state.auditFips = primary;
      if (dom.auditCountySelect.querySelector(`option[value="${primary}"]`)) {
        dom.auditCountySelect.value = primary;
      }
      loadCountyAudit(primary);
    }
  }

  function addStudyFips(fips) {
    clearFormAlert();
    if (isStatewideFips(fips)) {
      setSelectedFips([fips]);
      return;
    }
    const next = state.selectedFips.filter((f) => !isStatewideFips(f));
    if (!next.includes(fips)) {
      next.push(fips);
    }
    setSelectedFips(next);
  }

  function syncRegionPresetHighlights() {
    const sig = [...state.selectedFips].sort().join(",");
    for (const btn of dom.regionPresetPills.querySelectorAll("[data-region-preset]")) {
      const pid = btn.dataset.regionPreset;
      const preset =
        state.presets.find((p) => p.id === pid) ||
        FALLBACK_REGION_PRESETS.find((p) => p.id === pid);
      const target = preset && Array.isArray(preset.fips) ? preset.fips : [];
      btn.classList.toggle("is-active", [...target].sort().join(",") === sig);
    }
  }

  function autoPopulateMrioNeighbors() {
    if (state.selectedFips.some(isStatewideFips)) {
      state.mrioFips = [];
      renderMrioCounties();
      return;
    }

    // 1. Prefer real geographic nearest counties (Haversine distance using lat/lon)
    const originObjs = state.selectedFips
      .map((f) => state.countyMap.get(f))
      .filter((c) => c && isFiniteNum(c.lat) && isFiniteNum(c.lon));

    if (originObjs.length) {
      const meanLat = originObjs.reduce((s, c) => s + c.lat, 0) / originObjs.length;
      const meanLon = originObjs.reduce((s, c) => s + c.lon, 0) / originObjs.length;
      const nearest = state.counties
        .filter(
          (c) =>
            !isStatewideFips(c.fips) &&
            !state.selectedFips.includes(c.fips) &&
            isFiniteNum(c.lat) &&
            isFiniteNum(c.lon)
        )
        .map((c) => ({ fips: c.fips, dist: haversineKm(meanLat, meanLon, c.lat, c.lon) }))
        .sort((a, b) => a.dist - b.dist)
        .slice(0, 4)
        .map((x) => x.fips);
      if (nearest.length) {
        state.mrioFips = nearest;
        renderMrioCounties();
        return;
      }
    }

    // 2. Fallback to curated neighbor map
    const candidates = new Set();
    for (const f of state.selectedFips) {
      const list = COUNTY_NEIGHBORS[f];
      if (list) {
        for (const n of list) {
          if (!state.selectedFips.includes(n) && (state.countyMap.size === 0 || state.countyMap.has(n))) {
            candidates.add(n);
          }
        }
      }
    }
    if (candidates.size === 0) {
      const stPrefix = (state.selectedFips[0] || "37").slice(0, 2);
      for (const c of state.counties) {
        if (!isStatewideFips(c.fips) && !state.selectedFips.includes(c.fips) && c.fips.startsWith(stPrefix)) {
          candidates.add(c.fips);
          if (candidates.size >= 4) break;
        }
      }
    }
    state.mrioFips = [...candidates].slice(0, 4);
    renderMrioCounties();
  }

  function setShockType(type, updateDefaultAmount = true) {
    state.shockType = type;
    for (const btn of dom.shockTypeControl.querySelectorAll("[data-shock-type]")) {
      const active = btn.dataset.shockType === type;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-checked", String(active));
    }
    if (type === "employment") {
      dom.amountPrefix.textContent = "#";
      dom.amountSuffix.textContent = "JOBS";
      if (updateDefaultAmount && state.amount > 100_000) {
        state.amount = 500;
        dom.amountInput.value = fmtInputNumber(state.amount);
      }
    } else {
      dom.amountPrefix.textContent = "$";
      dom.amountSuffix.textContent = "USD";
      if (updateDefaultAmount && state.amount < 100_000) {
        state.amount = type === "output" ? 100_000_000 : 25_000_000;
        dom.amountInput.value = fmtInputNumber(state.amount);
      }
    }
    renderQuickAmountChips();
  }

  function setPriceBasis(basis) {
    state.priceBasis = basis === "purchaser" ? "purchaser" : "producer";
    for (const btn of dom.priceBasisControl.querySelectorAll("[data-price-basis]")) {
      const active = btn.dataset.priceBasis === state.priceBasis;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-checked", String(active));
    }
    dom.priceBasisHint.textContent =
      state.priceBasis === "purchaser" ? "Retail / Delivered · BEA Margins" : "Factory / Service Gate";
    dom.marginControlsWrap.hidden = state.priceBasis !== "purchaser";
    if (state.priceBasis === "purchaser") {
      loadMarginPreview(state.selectedSectorCode, state.demandChannel);
    }
  }

  function setDemandChannel(channel) {
    state.demandChannel = channel || "auto";
    for (const btn of dom.demandChannelControl.querySelectorAll("[data-demand-channel]")) {
      btn.classList.toggle("is-active", btn.dataset.demandChannel === state.demandChannel);
    }
    if (state.priceBasis === "purchaser") {
      loadMarginPreview(state.selectedSectorCode, state.demandChannel);
    }
  }

  async function loadMarginPreview(sectorCode, demandChannel) {
    if (!sectorCode) return;
    const cacheKey = `${sectorCode}:${demandChannel}`;
    if (state.marginCache.has(cacheKey)) {
      renderMarginPreview(state.marginCache.get(cacheKey));
      return;
    }
    dom.marginSplitPreview.textContent = `Fetching BEA margin split for ${sectorCode}…`;
    try {
      const qs = demandChannel && demandChannel !== "auto" ? `?demand_channel=${encodeURIComponent(demandChannel)}` : "";
      const data = await apiJson(`/api/v1/margins/${encodeURIComponent(sectorCode)}${qs}`);
      state.marginCache.set(cacheKey, data);
      if (state.selectedSectorCode === sectorCode) {
        renderMarginPreview(data);
      }
    } catch {
      dom.marginSplitPreview.textContent = `BEA margin preview unavailable for ${sectorCode}; engine will apply margins at solve time.`;
    }
  }

  function renderMarginPreview(m) {
    if (!m) return;
    const transportShare = isFiniteNum(m.transport_share)
      ? m.transport_share
      : (m.rail_share || 0) +
        (m.truck_share || 0) +
        (m.water_share || 0) +
        (m.air_share || 0) +
        (m.pipeline_share || 0);

    if (!m.is_margined_commodity) {
      dom.marginSplitPreview.innerHTML = `
        <strong>Non-margined service/sector:</strong> 100% producer price (no retail/wholesale margin unbundling needed).`;
      return;
    }

    dom.marginSplitPreview.innerHTML = `
      <div><strong>BEA Purchaser-to-Producer Split</strong> (${escapeHtml(m.demand_channel || "auto")}):</div>
      <div class="margin-split-pills">
        <span class="margin-chip">Producer ${fmtPct(m.producer_share)}</span>
        <span class="margin-chip is-margin">Wholesale ${fmtPct(m.wholesale_share)}</span>
        <span class="margin-chip is-margin">Retail ${fmtPct(m.retail_share)}</span>
        <span class="margin-chip is-margin">Freight ${fmtPct(transportShare)}</span>
      </div>`;
  }

  function renderQuickAmountChips() {
    const items = QUICK_AMOUNTS[state.shockType] || QUICK_AMOUNTS.output;
    dom.quickAmountChips.innerHTML = items
      .map(
        (it) =>
          `<button type="button" class="mini-pill" data-quick-amount="${it.value}">${escapeHtml(it.label)}</button>`
      )
      .join("");
    highlightQuickAmounts();
  }

  function highlightQuickAmounts() {
    for (const btn of dom.quickAmountChips.querySelectorAll("[data-quick-amount]")) {
      btn.classList.toggle("is-active", Number(btn.dataset.quickAmount) === state.amount);
    }
  }

  function setRpcMethod(method) {
    state.rpcMethod = method;
    for (const btn of dom.rpcMethodControl.querySelectorAll("[data-rpc-method]")) {
      const active = btn.dataset.rpcMethod === method;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-checked", String(active));
    }
    dom.flqDeltaRow.hidden = !(method === "flq" || method === "aflq");
  }

  function renderSelectedCounties() {
    dom.selectedRegionCount.textContent =
      state.selectedFips.length === 1
        ? isStatewideFips(state.selectedFips[0])
          ? "Statewide"
          : "1 county"
        : `${state.selectedFips.length} counties`;

    dom.selectedCountyChips.innerHTML = state.selectedFips
      .map(
        (fips) => `
          <span class="county-chip">
            <span>${escapeHtml(shortCountyName(fips))}</span>
            <span class="county-chip-fips">${escapeHtml(fips)}</span>
            <button type="button" class="county-chip-remove" data-remove-fips="${escapeHtml(fips)}" aria-label="Remove ${escapeHtml(getCountyName(fips))}">&times;</button>
          </span>`
      )
      .join("");
  }

  function renderMrioCounties() {
    if (!state.mrioFips.length) {
      dom.mrioCountyChips.innerHTML = `<span class="chip-placeholder">No target spillover counties selected</span>`;
      return;
    }
    dom.mrioCountyChips.innerHTML = state.mrioFips
      .map(
        (fips) => `
          <span class="county-chip">
            <span>${escapeHtml(shortCountyName(fips))}</span>
            <span class="county-chip-fips">${escapeHtml(fips)}</span>
            <button type="button" class="county-chip-remove" data-remove-mrio="${escapeHtml(fips)}" aria-label="Remove spillover county ${escapeHtml(getCountyName(fips))}">&times;</button>
          </span>`
      )
      .join("");
  }

  function renderSelectedSector() {
    const s = state.sectorMap.get(state.selectedSectorCode);
    dom.selectedSectorCodeBadge.textContent = state.selectedSectorCode;
    if (!s) {
      dom.selectedSectorName.textContent = `BEA Sector ${state.selectedSectorCode}`;
      dom.selectedSectorGroup.textContent = "BEA 402 Industry";
      dom.selectedSectorJobsRate.textContent = "— jobs/$1M";
      dom.selectedSectorVaRatio.textContent = "VA/Out —";
      return;
    }
    dom.selectedSectorName.textContent = s.name;
    dom.selectedSectorGroup.textContent = s.sector_group || `Summary ${s.summary_code}`;
    dom.selectedSectorJobsRate.textContent = isFiniteNum(s.jobs_per_million_output)
      ? `${s.jobs_per_million_output.toFixed(2)} jobs/$1M`
      : "— jobs/$1M";
    dom.selectedSectorVaRatio.textContent = isFiniteNum(s.va_per_output)
      ? `VA/Out ${(s.va_per_output * 100).toFixed(1)}%`
      : "VA/Out —";
  }

  /* --------------------------------------------------------------------------
     Searchable Combobox Renderers
     -------------------------------------------------------------------------- */
  function openDropdown(dropdownEl, inputEl) {
    dropdownEl.hidden = false;
    inputEl.setAttribute("aria-expanded", "true");
  }

  function closeDropdown(dropdownEl, inputEl) {
    dropdownEl.hidden = true;
    inputEl.setAttribute("aria-expanded", "false");
  }

  function closeAllDropdowns() {
    closeDropdown(dom.countyDropdown, dom.countySearchInput);
    closeDropdown(dom.sectorDropdown, dom.sectorSearchInput);
    closeDropdown(dom.mrioDropdown, dom.mrioSearchInput);
  }

  function renderCountyDropdown(query) {
    const q = String(query || "").trim().toLowerCase();
    const stFilter = state.stateFilter;
    const matches = state.counties
      .filter((c) => {
        if (stFilter !== "ALL" && c.state_abbr !== stFilter) return false;
        if (!q) return true;
        return (
          c.name.toLowerCase().includes(q) ||
          c.fips.includes(q) ||
          c.state_abbr.toLowerCase().includes(q)
        );
      })
      .slice(0, 40);

    if (!matches.length) {
      dom.countyDropdown.innerHTML = `<div class="combo-empty">No matching counties found${stFilter !== "ALL" ? ` in ${escapeHtml(stFilter)}` : ""}</div>`;
    } else {
      dom.countyDropdown.innerHTML = matches
        .map((c) => {
          const isSel = state.selectedFips.includes(c.fips);
          const gdpStr = isFiniteNum(c.gdp_2025_m) ? `GDP $${(c.gdp_2025_m / 1000).toFixed(1)}B` : "";
          const retStr = isFiniteNum(c.lodes_commute_retention_rate)
            ? `Retention ${(c.lodes_commute_retention_rate * 100).toFixed(1)}%`
            : "";
          return `
            <button type="button" class="combo-option ${isSel ? "is-selected" : ""}" role="option" data-county-fips="${escapeHtml(c.fips)}">
              <div class="combo-opt-top">
                <span class="combo-opt-title">${escapeHtml(c.name)}${isSel ? " ✓" : ""}</span>
                <span class="combo-opt-code">${escapeHtml(c.state_abbr)} · ${escapeHtml(c.fips)}</span>
              </div>
              <div class="combo-opt-meta">
                <span>${escapeHtml(gdpStr)}</span>
                <span>${escapeHtml(retStr)}</span>
              </div>
            </button>`;
        })
        .join("");
    }
    openDropdown(dom.countyDropdown, dom.countySearchInput);
  }

  function renderMrioDropdown(query) {
    const q = String(query || "").trim().toLowerCase();
    const matches = state.counties
      .filter(
        (c) =>
          !isStatewideFips(c.fips) &&
          !state.selectedFips.includes(c.fips) &&
          (!q || c.name.toLowerCase().includes(q) || c.fips.includes(q) || c.state_abbr.toLowerCase().includes(q))
      )
      .slice(0, 35);

    if (!matches.length) {
      dom.mrioDropdown.innerHTML = `<div class="combo-empty">No matching spillover counties</div>`;
    } else {
      dom.mrioDropdown.innerHTML = matches
        .map((c) => {
          const isSel = state.mrioFips.includes(c.fips);
          return `
            <button type="button" class="combo-option ${isSel ? "is-selected" : ""}" role="option" data-mrio-fips="${escapeHtml(c.fips)}">
              <div class="combo-opt-top">
                <span class="combo-opt-title">${escapeHtml(c.name)}${isSel ? " ✓" : ""}</span>
                <span class="combo-opt-code">${escapeHtml(c.state_abbr)} · ${escapeHtml(c.fips)}</span>
              </div>
            </button>`;
        })
        .join("");
    }
    openDropdown(dom.mrioDropdown, dom.mrioSearchInput);
  }

  function renderSectorDropdown(query) {
    const q = String(query || "").trim().toLowerCase();
    const tokens = q.split(/\s+/).filter(Boolean);
    const matches = state.sectors
      .filter((s) => {
        if (!tokens.length) return true;
        const hay = `${s.code} ${s.name} ${s.sector_group} ${s.summary_code}`.toLowerCase();
        return tokens.every((t) => hay.includes(t));
      })
      .slice(0, 45);

    if (!matches.length) {
      dom.sectorDropdown.innerHTML = `<div class="combo-empty">No matching BEA 402 industries found</div>`;
    } else {
      dom.sectorDropdown.innerHTML = matches
        .map((s) => {
          const isSel = s.code === state.selectedSectorCode;
          const jobsTxt = isFiniteNum(s.jobs_per_million_output)
            ? `${s.jobs_per_million_output.toFixed(2)} jobs/$1M`
            : "";
          return `
            <button type="button" class="combo-option ${isSel ? "is-selected" : ""}" role="option" data-sector-code="${escapeHtml(s.code)}">
              <div class="combo-opt-top">
                <span class="combo-opt-title">${escapeHtml(s.name)}</span>
                <span class="combo-opt-code">${escapeHtml(s.code)}</span>
              </div>
              <div class="combo-opt-meta">
                <span>${escapeHtml(s.sector_group)}</span>
                <span class="mono">${escapeHtml(jobsTxt)}</span>
              </div>
            </button>`;
        })
        .join("");
    }
    openDropdown(dom.sectorDropdown, dom.sectorSearchInput);
  }

  function showFormAlert(msg) {
    dom.formAlert.textContent = msg;
    dom.formAlert.hidden = false;
  }

  function clearFormAlert() {
    dom.formAlert.hidden = true;
    dom.formAlert.textContent = "";
  }

  function showCanvasError(title, msg) {
    dom.canvasErrorTitle.textContent = title;
    dom.canvasErrorMessage.textContent = msg;
    dom.canvasErrorBanner.hidden = false;
  }

  function hideCanvasError() {
    dom.canvasErrorBanner.hidden = true;
  }

  /* --------------------------------------------------------------------------
     Shock Model Execution (POST /api/v1/shock)
     -------------------------------------------------------------------------- */
  function buildCurrentShockPayload() {
    const hasStatewide = state.selectedFips.some(isStatewideFips);
    return {
      fips: [...state.selectedFips],
      sector_code: state.selectedSectorCode,
      shock_type: state.shockType,
      amount: state.amount,
      rpc_method: state.rpcMethod,
      flq_delta: state.flqDelta,
      price_basis: state.priceBasis,
      demand_channel: state.demandChannel,
      apply_crowding_out: state.applyCrowdingOut,
      unemployment_rate: Number(state.unemploymentRate.toFixed(4)),
      include_mrio: state.includeMrio && !hasStatewide,
      mrio_fips:
        state.includeMrio && !hasStatewide
          ? state.mrioFips.filter((f) => !state.selectedFips.includes(f))
          : [],
      include_uncertainty: state.includeUncertainty,
      mc_draws: state.mcDraws,
      include_paths: true,
      include_environment: true,
    };
  }

  async function runShockModel() {
    if (state.isRunning) return;
    clearFormAlert();
    hideCanvasError();

    const parsedAmount = parseNumericInput(dom.amountInput.value);
    if (!isFiniteNum(parsedAmount) || parsedAmount <= 0) {
      showFormAlert("Enter a positive numeric shock magnitude.");
      dom.amountInput.focus();
      return;
    }
    state.amount = parsedAmount;
    dom.amountInput.value = fmtInputNumber(parsedAmount);

    if (!state.selectedFips.length) {
      showFormAlert("Select at least one study region county.");
      return;
    }

    const requestBody = buildCurrentShockPayload();
    setLoadingState(true);
    const t0 = performance.now();

    try {
      const result = await apiJson("/api/v1/shock", {
        method: "POST",
        body: JSON.stringify(requestBody),
      });
      const elapsed = Math.round(performance.now() - t0);
      state.lastResult = result;
      state.lastLatencyMs = elapsed;
      renderAllResults(result, elapsed);
      dom.exportJsonBtn.disabled = false;
      dom.exportMdBtn.disabled = false;

      const primaryFips = (result.region_fips && result.region_fips[0]) || state.selectedFips[0];
      if (primaryFips) {
        state.auditFips = primaryFips;
        if (dom.auditCountySelect.querySelector(`option[value="${primaryFips}"]`)) {
          dom.auditCountySelect.value = primaryFips;
        }
        loadCountyAudit(primaryFips);
      }
    } catch (err) {
      showCanvasError("Model execution failed", err.message || "Unexpected error from /api/v1/shock.");
    } finally {
      setLoadingState(false);
    }
  }

  function setLoadingState(loading) {
    state.isRunning = loading;
    dom.runModelBtn.disabled = loading;
    dom.runSpinner.hidden = !loading;
    dom.runBtnLabel.textContent = loading ? "Solving SAM System…" : "Run Economic Impact Model";
    dom.resultsCanvas.classList.toggle("is-loading", loading);
  }

  /* --------------------------------------------------------------------------
     Master Results Renderer (Tab 1)
     -------------------------------------------------------------------------- */
  function renderAllResults(res, latencyMs) {
    renderScenarioBanner(res, latencyMs);
    renderMarginAppliedBanner(res.margin_applied);
    renderKpiRow(res);
    renderCrowdingOutCard(res.supply_constrained);
    renderDecompTable(res);
    renderDecompChart(res);
    renderTopSectorsChart(res.top_sectors || []);
    renderTopSectorsTable(res.top_sectors || []);
    renderRpcSensitivity(res);
    renderUncertaintyBand(res.uncertainty);
    renderMrioSection(res);
    renderSpaPaths(res.supply_chain_paths || []);
    renderFiscalCard(res.fiscal);
    renderEnvironmentCard(res.environment);
    renderRunVintages(res.data_vintages || {});
  }

  function renderScenarioBanner(res, latencyMs) {
    const shockDesc =
      res.shock_type === "employment"
        ? `+${fmtJobs(res.input_amount)} Direct Jobs`
        : `${fmtCurrencyCompact(res.input_amount)} ${SHOCK_TYPE_LABELS[res.shock_type] || res.shock_type}`;

    const basisTag = res.price_basis === "purchaser" ? " · Purchaser Price (BEA Margined)" : "";
    const cgeTag = res.supply_constrained ? " · CGE-Lite Constrained" : "";

    dom.scenarioHeadline.textContent = `${res.region_name} — ${shockDesc}`;
    dom.scenarioSubline.textContent = `BEA ${res.sector_code} · ${res.sector_name} · Regionalized via ${
      RPC_LABELS[res.rpc_method] || res.rpc_method
    }${basisTag}${cgeTag}`;

    dom.badgeSectorRpc.textContent = fmtPct(res.sector_rpc, false, 1);
    dom.badgeCommuteRetention.textContent = fmtPct(res.commuting_retention_rate, false, 1);
    dom.badgeLatency.textContent = isFiniteNum(latencyMs) ? `${latencyMs} ms` : "—";
  }

  function renderMarginAppliedBanner(m) {
    if (!m || !m.applied) {
      dom.marginAppliedBanner.hidden = true;
      dom.marginAppliedBanner.innerHTML = "";
      return;
    }
    dom.marginAppliedBanner.hidden = false;
    const tShare = isFiniteNum(m.transport_share) ? m.transport_share : 0;
    dom.marginAppliedBanner.innerHTML = `
      <strong>BEA Purchaser-Price Margining Applied (${escapeHtml(m.demand_channel || "auto")}):</strong>
      Unbundled ${escapeHtml(fmtCurrencyCompact(m.purchaser_usd))} purchaser expenditure into
      <span class="mono"><strong>${fmtPct(m.producer_share)}</strong></span> producer factory gate,
      <span class="mono"><strong>${fmtPct(m.wholesale_share)}</strong></span> wholesale trade,
      <span class="mono"><strong>${fmtPct(m.retail_share)}</strong></span> retail trade, and
      <span class="mono"><strong>${fmtPct(tShare)}</strong></span> freight transport before solving the regional SAM.`;
  }

  function renderKpiRow(res) {
    const total = res.total || {};
    const direct = res.direct || {};
    const indirect = res.indirect || {};
    const induced = res.induced || {};

    dom.kpiTotalOutput.textContent = fmtCurrencyCompact(total.output);
    const spinoffOut = (indirect.output || 0) + (induced.output || 0);
    dom.kpiTotalOutputSub.textContent = `${fmtCurrencyCompact(direct.output)} direct + ${fmtCurrencyCompact(spinoffOut)} ripple`;

    dom.kpiTotalJobs.textContent = fmtJobs(total.employment);
    const spinoffJobs = (indirect.employment || 0) + (induced.employment || 0);
    dom.kpiTotalJobsSub.textContent = `${fmtJobs(direct.employment)} direct + ${fmtJobs(spinoffJobs)} indirect/induced`;

    dom.kpiTotalLabor.textContent = fmtCurrencyCompact(total.labor_income);
    const avgWage = total.employment > 0 ? total.labor_income / total.employment : null;
    dom.kpiTotalLaborSub.textContent = isFiniteNum(avgWage)
      ? `${fmtCurrencyExact(avgWage)} avg. labor income / job`
      : `Type SAM mult: ${fmtMult(res.type_sam_labor_income_multiplier)}`;

    dom.kpiTotalVa.textContent = fmtCurrencyCompact(total.value_added);
    const vaShare = total.output > 0 ? total.value_added / total.output : null;
    dom.kpiTotalVaSub.textContent = `${fmtPct(vaShare)} of total output · SAM ${fmtMult(res.type_sam_va_multiplier)}`;

    dom.kpiSamMult.textContent = fmtMult(res.type_sam_output_multiplier);
    dom.kpiSamMultSub.textContent = `Type I: ${fmtMult(res.type_i_output_multiplier)} · Emp SAM: ${fmtMult(
      res.type_sam_employment_multiplier
    )}`;
    if (res.uncertainty) {
      dom.kpiCiBadge.hidden = false;
      dom.kpiCiBadge.textContent = `90% CI: [${res.uncertainty.type_sam_output_p05.toFixed(
        2
      )}x – ${res.uncertainty.type_sam_output_p95.toFixed(2)}x]`;
    } else {
      dom.kpiCiBadge.hidden = true;
    }

    const fiscal = res.fiscal || {};
    dom.kpiTotalFiscal.textContent = fmtCurrencyCompact(fiscal.grand_total);
    dom.kpiTotalFiscalSub.textContent = `Fed ${fmtCurrencyCompact(fiscal.federal_total)} · State ${fmtCurrencyCompact(
      fiscal.state_total
    )} · Local ${fmtCurrencyCompact(fiscal.local_total)}`;
  }

  function renderCrowdingOutCard(sc) {
    if (!sc) {
      dom.crowdingOutCard.hidden = true;
      return;
    }
    dom.crowdingOutCard.hidden = false;

    const regime = String(sc.labor_market_regime || "balanced").toLowerCase();
    dom.cgeRegimeBadge.textContent = `${regime.toUpperCase()} LABOR MARKET`;
    dom.cgeRegimeBadge.className = `regime-badge mono ${
      regime === "overheated" ? "is-overheated" : regime === "slack" ? "is-slack" : ""
    }`;

    const wageBps = isFiniteNum(sc.wage_pressure_bps) ? sc.wage_pressure_bps : 0;
    dom.cgeWagePressureBadge.textContent = `+${wageBps.toFixed(1)} bps Local Wage Pressure`;

    const unc = sc.unconstrained || {};
    const con = sc.constrained || {};
    const crd = sc.crowded_out || {};
    const uncFisc = sc.unconstrained_fiscal ? sc.unconstrained_fiscal.grand_total : null;
    const conFisc = sc.constrained_fiscal ? sc.constrained_fiscal.grand_total : null;
    const phi = isFiniteNum(sc.crowding_out_factor_phi) ? sc.crowding_out_factor_phi : 0;

    dom.cgeCompareGrid.innerHTML = `
      <div class="cge-metric-box">
        <span class="cge-metric-title">Total Output</span>
        <div class="cge-pair-row"><span>Unconstrained</span><span class="cge-pair-val mono">${escapeHtml(fmtCurrencyCompact(unc.output))}</span></div>
        <div class="cge-pair-row"><span>CGE-Lite Net</span><span class="cge-pair-val is-constrained mono">${escapeHtml(fmtCurrencyCompact(con.output))}</span></div>
        <div class="cge-delta-line mono">Crowded out: −${escapeHtml(fmtCurrencyCompact(Math.abs(crd.output || 0)))}</div>
      </div>

      <div class="cge-metric-box">
        <span class="cge-metric-title">Total Employment</span>
        <div class="cge-pair-row"><span>Unconstrained</span><span class="cge-pair-val mono">${escapeHtml(fmtJobs(unc.employment))}</span></div>
        <div class="cge-pair-row"><span>CGE-Lite Net</span><span class="cge-pair-val is-constrained mono">${escapeHtml(fmtJobs(con.employment))}</span></div>
        <div class="cge-delta-line mono">Crowded out: −${escapeHtml(fmtJobs(Math.abs(sc.crowded_out_jobs ?? crd.employment ?? 0)))} jobs</div>
      </div>

      <div class="cge-metric-box">
        <span class="cge-metric-title">Value Added (GDP)</span>
        <div class="cge-pair-row"><span>Unconstrained</span><span class="cge-pair-val mono">${escapeHtml(fmtCurrencyCompact(unc.value_added))}</span></div>
        <div class="cge-pair-row"><span>CGE-Lite Net</span><span class="cge-pair-val is-constrained mono">${escapeHtml(fmtCurrencyCompact(con.value_added))}</span></div>
        <div class="cge-delta-line mono">Crowding φ: ${fmtPct(phi, false, 1)}</div>
      </div>

      <div class="cge-metric-box">
        <span class="cge-metric-title">Fiscal Revenue &amp; Slack</span>
        <div class="cge-pair-row"><span>Unconstrained Tax</span><span class="cge-pair-val mono">${escapeHtml(fmtCurrencyCompact(uncFisc))}</span></div>
        <div class="cge-pair-row"><span>CGE-Lite Tax</span><span class="cge-pair-val is-constrained mono">${escapeHtml(fmtCurrencyCompact(conFisc))}</span></div>
        <div class="cge-delta-line mono">Unemployed pool: ${escapeHtml(fmtInt(sc.unemployed_pool))}</div>
      </div>`;

    dom.cgeNotes.textContent = sc.methodology_notes || "";
  }

  /* --------------------------------------------------------------------------
     02 · Impact Decomposition Table & Stacked Chart
     -------------------------------------------------------------------------- */
  function renderDecompTable(res) {
    const totalOut = res.total && res.total.output > 0 ? res.total.output : 1;
    const rows = [
      { key: "direct", label: "Direct Effect", swatch: "swatch-direct", data: res.direct },
      { key: "indirect", label: "Indirect Effect (Supply Chain)", swatch: "swatch-indirect", data: res.indirect },
      { key: "induced", label: "Induced Effect (Households)", swatch: "swatch-induced", data: res.induced },
      { key: "total", label: "Total Economic Impact", swatch: null, data: res.total, isTotal: true },
    ];

    dom.decompTableBody.innerHTML = rows
      .map((r) => {
        const d = r.data || {};
        const share = isFiniteNum(d.output) ? (d.output / totalOut) * 100 : 0;
        const labelHtml = r.swatch
          ? `<span class="effect-label"><i class="swatch ${r.swatch}"></i>${escapeHtml(r.label)}</span>`
          : `<strong>${escapeHtml(r.label)}</strong>`;
        return `
          <tr class="${r.isTotal ? "row-total" : ""}">
            <td>${labelHtml}</td>
            <td class="num">${escapeHtml(fmtCurrencyExact(d.output))}</td>
            <td class="num">${escapeHtml(fmtJobs(d.employment))}</td>
            <td class="num">${escapeHtml(fmtCurrencyExact(d.labor_income))}</td>
            <td class="num">${escapeHtml(fmtCurrencyExact(d.value_added))}</td>
            <td class="num">${share.toFixed(1)}%</td>
          </tr>`;
      })
      .join("");

    dom.decompTableFoot.innerHTML = `
      <tr>
        <td><strong>Implied Type SAM Multiplier</strong></td>
        <td class="num">${fmtMult(res.type_sam_output_multiplier)}</td>
        <td class="num">${fmtMult(res.type_sam_employment_multiplier)}</td>
        <td class="num">${fmtMult(res.type_sam_labor_income_multiplier)}</td>
        <td class="num">${fmtMult(res.type_sam_va_multiplier)}</td>
        <td class="num">Type I: ${fmtMult(res.type_i_output_multiplier)}</td>
      </tr>`;
  }

  function renderDecompChart(res) {
    const mode = state.decompChartMode;
    const isShare = mode === "share";

    const metrics = isShare
      ? [
          { label: "Value Added", key: "value_added" },
          { label: "Labor Income", key: "labor_income" },
          { label: "Employment", key: "employment" },
          { label: "Output", key: "output" },
        ]
      : [
          { label: "Value Added", key: "value_added" },
          { label: "Labor Income", key: "labor_income" },
          { label: "Output", key: "output" },
        ];

    const yLabels = metrics.map((m) => m.label);
    const getVals = (effectKey) =>
      metrics.map((m) => {
        const val = (res[effectKey] && res[effectKey][m.key]) || 0;
        if (isShare) {
          const tot = (res.total && res.total[m.key]) || 1;
          return (val / tot) * 100;
        }
        return val / 1e6;
      });

    const directVals = getVals("direct");
    const indirectVals = getVals("indirect");
    const inducedVals = getVals("induced");

    if (!window.Plotly) {
      renderFallbackStackedBars(
        dom.decompChart,
        metrics.map((m, i) => ({
          label: m.label,
          totalText: isShare
            ? "100%"
            : fmtCurrencyCompact((res.total && res.total[m.key]) || 0),
          segments: [
            { value: directVals[i], color: COLORS.direct },
            { value: indirectVals[i], color: COLORS.indirect },
            { value: inducedVals[i], color: COLORS.induced },
          ],
        }))
      );
      return;
    }

    const suffix = isShare ? "%" : "M";
    const hoverTpl = isShare
      ? "%{fullData.name}: %{x:.1f}%<extra></extra>"
      : "%{fullData.name}: $%{x:,.2f}M<extra></extra>";

    const traces = [
      {
        name: "Direct",
        type: "bar",
        orientation: "h",
        y: yLabels,
        x: directVals,
        marker: { color: COLORS.direct },
        hovertemplate: hoverTpl,
      },
      {
        name: "Indirect",
        type: "bar",
        orientation: "h",
        y: yLabels,
        x: indirectVals,
        marker: { color: COLORS.indirect },
        hovertemplate: hoverTpl,
      },
      {
        name: "Induced",
        type: "bar",
        orientation: "h",
        y: yLabels,
        x: inducedVals,
        marker: { color: COLORS.induced },
        hovertemplate: hoverTpl,
      },
    ];

    const layout = basePlotlyLayout({
      barmode: "stack",
      height: 245,
      margin: { l: 96, r: 20, t: 34, b: 44 },
      xaxis: {
        title: isShare ? "Share of Total Impact (%)" : "Millions of 2025 USD ($M)",
        ticksuffix: suffix,
        range: isShare ? [0, 100.5] : undefined,
        gridcolor: COLORS.grid,
        zerolinecolor: COLORS.grid,
      },
      yaxis: { automargin: true },
      legend: { orientation: "h", y: 1.2, x: 0 },
    });

    plotSafe(dom.decompChart, traces, layout);
  }

  /* --------------------------------------------------------------------------
     03 · Top 15 Impacted Industries & RPC Sensitivity
     -------------------------------------------------------------------------- */
  function renderTopSectorsChart(sectors) {
    const top = [...sectors].sort((a, b) => b.total_output - a.total_output).slice(0, 15);
    if (!top.length) {
      dom.topSectorsChart.innerHTML = `<p class="empty-note">No sector breakdown returned.</p>`;
      return;
    }

    if (!window.Plotly) {
      const maxOut = Math.max(...top.map((s) => s.total_output || 0), 1);
      renderFallbackStackedBars(
        dom.topSectorsChart,
        top.map((s) => ({
          label: `${s.code} · ${truncateLabel(s.name, 34)}`,
          totalText: fmtCurrencyCompact(s.total_output),
          maxTotal: maxOut,
          segments: [
            { value: s.direct_output, color: COLORS.direct },
            { value: s.indirect_output, color: COLORS.indirect },
            { value: s.induced_output, color: COLORS.induced },
          ],
        }))
      );
      return;
    }

    const ordered = [...top].reverse();
    const yLabels = ordered.map((s) => `${s.code} · ${truncateLabel(s.name, 26)}`);

    const traces = [
      {
        name: "Direct",
        type: "bar",
        orientation: "h",
        y: yLabels,
        x: ordered.map((s) => (s.direct_output || 0) / 1e6),
        marker: { color: COLORS.direct },
        customdata: ordered.map((s) => s.name),
        hovertemplate: "<b>%{customdata}</b><br>Direct: $%{x:,.2f}M<extra></extra>",
      },
      {
        name: "Indirect",
        type: "bar",
        orientation: "h",
        y: yLabels,
        x: ordered.map((s) => (s.indirect_output || 0) / 1e6),
        marker: { color: COLORS.indirect },
        customdata: ordered.map((s) => s.name),
        hovertemplate: "<b>%{customdata}</b><br>Indirect: $%{x:,.2f}M<extra></extra>",
      },
      {
        name: "Induced",
        type: "bar",
        orientation: "h",
        y: yLabels,
        x: ordered.map((s) => (s.induced_output || 0) / 1e6),
        marker: { color: COLORS.induced },
        customdata: ordered.map((s) => s.name),
        hovertemplate: "<b>%{customdata}</b><br>Induced: $%{x:,.2f}M<extra></extra>",
      },
    ];

    const layout = basePlotlyLayout({
      barmode: "stack",
      height: Math.max(330, ordered.length * 25 + 65),
      margin: { l: 190, r: 16, t: 8, b: 36 },
      showlegend: false,
      xaxis: {
        title: "Total Output Impact ($M)",
        tickprefix: "$",
        ticksuffix: "M",
        gridcolor: COLORS.grid,
        zerolinecolor: COLORS.grid,
      },
      yaxis: { tickfont: { size: 11 } },
    });

    plotSafe(dom.topSectorsChart, traces, layout);
  }

  function renderTopSectorsTable(sectors) {
    if (!sectors.length) {
      dom.topSectorsBody.innerHTML = `<tr><td colspan="6" class="empty-cell">No sector impacts returned.</td></tr>`;
      return;
    }

    const key = state.sectorSortKey;
    const dir = state.sectorSortAsc ? 1 : -1;
    const sorted = [...sectors].slice(0, 15).sort((a, b) => {
      const av = a[key];
      const bv = b[key];
      if (typeof av === "string" || typeof bv === "string") {
        return String(av || "").localeCompare(String(bv || "")) * dir;
      }
      return ((av || 0) - (bv || 0)) * dir;
    });

    dom.topSectorsBody.innerHTML = sorted
      .map(
        (s) => `
        <tr>
          <td><span class="sector-code-pill">${escapeHtml(s.code)}</span></td>
          <td class="sector-name-cell">${escapeHtml(s.name)}</td>
          <td class="num">${fmtPct(s.rpc, false, 1)}</td>
          <td class="num">${escapeHtml(fmtCurrencyCompact(s.total_output))}</td>
          <td class="num">${escapeHtml(fmtJobs(s.total_employment))}</td>
          <td class="num">${escapeHtml(fmtCurrencyCompact(s.total_value_added))}</td>
        </tr>`
      )
      .join("");
  }

  function renderRpcSensitivity(res) {
    const items = Array.isArray(res.rpc_comparison) ? res.rpc_comparison : [];
    if (!items.length) {
      dom.rpcComparisonChart.innerHTML = `<p class="empty-note">RPC comparison unavailable for this run.</p>`;
      dom.rpcTableBody.innerHTML = `<tr><td colspan="5" class="empty-cell">No comparison records.</td></tr>`;
      return;
    }

    const grav = items.find((r) => r.method === "gravity");
    const slq = items.find((r) => r.method === "slq");
    if (grav && slq && grav.type_sam_output_multiplier > 0) {
      const rippleGrav = Math.max(grav.type_sam_output_multiplier - 1, 0.001);
      const rippleSlq = Math.max(slq.type_sam_output_multiplier - 1, 0.001);
      const rippleBiasPct = ((rippleSlq - rippleGrav) / rippleGrav) * 100;
      const totDiffPct =
        ((slq.type_sam_output_multiplier - grav.type_sam_output_multiplier) / grav.type_sam_output_multiplier) * 100;
      dom.rpcCallout.innerHTML =
        totDiffPct > 0.5
          ? `<strong>Cross-Hauling Bias Check:</strong> Naive Simple LQ overstates the Type SAM multiplier by <strong>+${totDiffPct.toFixed(
              1
            )}%</strong> (${slq.type_sam_output_multiplier.toFixed(2)}x vs. ${grav.type_sam_output_multiplier.toFixed(
              2
            )}x Gravity; <strong>+${rippleBiasPct.toFixed(
              0
            )}%</strong> higher ripple effect) because SLQ assumes zero simultaneous imports and exports.`
          : `<strong>Regional Trade Convergence:</strong> Gravity (${grav.type_sam_output_multiplier.toFixed(
              2
            )}x) and SLQ (${slq.type_sam_output_multiplier.toFixed(
              2
            )}x) track closely for this region-sector combination.`;
    } else {
      dom.rpcCallout.textContent =
        "Comparing Doubly-Constrained Gravity, Flegg FLQ, Augmented FLQ, and Simple LQ regionalization.";
    }

    dom.rpcTableBody.innerHTML = items
      .map((r) => {
        const active = r.method === res.rpc_method;
        return `
          <tr class="${active ? "rpc-active-row" : ""}">
            <td>${escapeHtml(RPC_SHORT[r.method] || r.method)}${active ? " ●" : ""}</td>
            <td class="num">${fmtPct(r.sector_rpc, false, 1)}</td>
            <td class="num">${fmtMult(r.type_i_output_multiplier)}</td>
            <td class="num">${fmtMult(r.type_sam_output_multiplier)}</td>
            <td class="num">${escapeHtml(fmtJobs(r.total_employment))}</td>
          </tr>`;
      })
      .join("");

    if (!window.Plotly) {
      const maxM = Math.max(...items.map((r) => r.type_sam_output_multiplier || 1), 2);
      renderFallbackStackedBars(
        dom.rpcComparisonChart,
        items.map((r) => ({
          label: RPC_SHORT[r.method] || r.method,
          totalText: `SAM ${r.type_sam_output_multiplier.toFixed(2)}x (I: ${r.type_i_output_multiplier.toFixed(2)}x)`,
          maxTotal: maxM,
          segments: [
            { value: r.type_i_output_multiplier, color: COLORS.direct },
            {
              value: Math.max(0, r.type_sam_output_multiplier - r.type_i_output_multiplier),
              color: COLORS.indirect,
            },
          ],
        }))
      );
      return;
    }

    const xLabels = items.map((r) => RPC_SHORT[r.method] || r.method);
    const traces = [
      {
        name: "Type I Multiplier",
        type: "bar",
        x: xLabels,
        y: items.map((r) => r.type_i_output_multiplier),
        marker: { color: COLORS.direct },
        text: items.map((r) => `${r.type_i_output_multiplier.toFixed(2)}x`),
        textposition: "outside",
        hovertemplate: "%{x} Type I: %{y:.3f}x<extra></extra>",
      },
      {
        name: "Type SAM Multiplier",
        type: "bar",
        x: xLabels,
        y: items.map((r) => r.type_sam_output_multiplier),
        marker: { color: COLORS.indirect },
        text: items.map((r) => `${r.type_sam_output_multiplier.toFixed(2)}x`),
        textposition: "outside",
        hovertemplate: "%{x} Type SAM: %{y:.3f}x<extra></extra>",
      },
    ];

    const yMax = Math.max(...items.map((r) => r.type_sam_output_multiplier || 1.5)) * 1.18;
    const layout = basePlotlyLayout({
      barmode: "group",
      height: 270,
      margin: { l: 44, r: 12, t: 18, b: 56 },
      yaxis: {
        title: "Output Multiplier",
        range: [0, Math.max(yMax, 1.5)],
        gridcolor: COLORS.grid,
      },
      legend: { orientation: "h", y: -0.26, x: 0 },
    });

    plotSafe(dom.rpcComparisonChart, traces, layout);
  }

  function renderUncertaintyBand(unc) {
    if (!unc) {
      dom.uncertaintyBox.hidden = true;
      return;
    }
    dom.uncertaintyBox.hidden = false;
    dom.mcDrawsBadge.textContent = `n = ${unc.n_draws} draws`;
    dom.uncertaintyGrid.innerHTML = `
      <div class="mc-stat">
        <span class="mc-stat-label">Type SAM (P05–P95)</span>
        <span class="mc-stat-val mono">${unc.type_sam_output_p05.toFixed(2)}x – ${unc.type_sam_output_p95.toFixed(2)}x</span>
      </div>
      <div class="mc-stat">
        <span class="mc-stat-label">Total Output (90% CI)</span>
        <span class="mc-stat-val mono">${fmtCurrencyCompact(unc.total_output_p05)} – ${fmtCurrencyCompact(
      unc.total_output_p95
    )}</span>
      </div>
      <div class="mc-stat">
        <span class="mc-stat-label">Total Jobs (90% CI)</span>
        <span class="mc-stat-val mono">${fmtJobs(unc.total_employment_p05)} – ${fmtJobs(unc.total_employment_p95)}</span>
      </div>`;
    dom.uncertaintyNotes.textContent = unc.method_notes || "";
  }

  /* --------------------------------------------------------------------------
     04 · MRIO Spillovers, Interactive US Geo Map & Commuting Retention
     -------------------------------------------------------------------------- */
  function renderMrioSection(res) {
    const retention = isFiniteNum(res.commuting_retention_rate) ? res.commuting_retention_rate : 0;
    const pct = Math.max(0, Math.min(100, retention * 100));
    const leaked = Math.max(0, 100 - pct);

    dom.commuteGaugeVal.textContent = `${pct.toFixed(1)}%`;
    dom.commuteGaugeFill.style.width = `${pct.toFixed(1)}%`;
    dom.commuteRetainedPct.textContent = `${pct.toFixed(1)}%`;
    dom.commuteLeakedPct.textContent = `${leaked.toFixed(1)}%`;

    const spillovers = Array.isArray(res.mrio_spillovers) ? res.mrio_spillovers : [];
    const isStatewide = (res.region_fips || []).some(isStatewideFips);

    renderMrioGeoMap(res, spillovers);

    if (!spillovers.length) {
      dom.mrioActiveContent.hidden = true;
      dom.quickEnableMrioBtn.hidden = isStatewide;
      dom.mrioStatusNote.innerHTML = isStatewide
        ? `Statewide region retains <strong>${pct.toFixed(
            1
          )}%</strong> of workplace earnings inside state borders (LODES8 2024). Select individual counties to run inter-county MRIO spillovers.`
        : `<strong>${leaked.toFixed(
            1
          )}%</strong> of workplace wages flow to out-of-region commuters. Enable <strong>MRIO Spillovers</strong> to decompose neighboring county impacts into inter-county supply chains vs. commuter wage spending.`;
      return;
    }

    dom.quickEnableMrioBtn.hidden = true;
    dom.mrioActiveContent.hidden = false;

    const nonOrigin = spillovers.filter((s) => !s.is_origin);
    const totalSpillOut = nonOrigin.reduce((acc, s) => acc + (s.output || 0), 0);
    const totalSpillJobs = nonOrigin.reduce((acc, s) => acc + (s.employment || 0), 0);
    dom.mrioStatusNote.innerHTML = `<strong>Coupled MRIO Active:</strong> Neighboring target counties capture <strong>${fmtCurrencyCompact(
      totalSpillOut
    )}</strong> in spillover output and <strong>${fmtJobs(
      totalSpillJobs
    )}</strong> jobs via inter-county intermediate trade and LODES8 commuter household spending.`;

    dom.mrioCountyCards.innerHTML = spillovers
      .map(
        (c) => `
        <div class="mrio-county-card ${c.is_origin ? "is-origin" : "is-spillover"}">
          <div class="mrio-card-head">
            <span class="mrio-county-name">${escapeHtml(c.name)}</span>
            <span class="mrio-role-badge ${c.is_origin ? "origin" : "spillover"}">${
          c.is_origin ? "Origin" : "Spillover"
        }</span>
          </div>
          <div class="mrio-card-output mono">${escapeHtml(fmtCurrencyCompact(c.output))}</div>
          <div class="mrio-card-meta">
            <span>Jobs: <strong class="mono">${escapeHtml(fmtJobs(c.employment))}</strong></span>
            <span>VA: <strong class="mono">${escapeHtml(fmtCurrencyCompact(c.value_added))}</strong></span>
          </div>
          <div class="mrio-split-rows">
            <div class="mrio-split-line">
              <span>Inter-County Supply Chain</span>
              <span class="mono">${escapeHtml(fmtCurrencyCompact(c.via_supply_chain_output))}</span>
            </div>
            <div class="mrio-split-line">
              <span>LODES8 Commuter Wages</span>
              <span class="mono">${escapeHtml(fmtCurrencyCompact(c.via_commuting_output))}</span>
            </div>
          </div>
        </div>`
      )
      .join("");

    const chartCounties = nonOrigin.length ? nonOrigin : spillovers;
    if (!window.Plotly) {
      const maxO = Math.max(
        ...chartCounties.map((c) => (c.via_supply_chain_output || 0) + (c.via_commuting_output || 0)),
        1
      );
      renderFallbackStackedBars(
        dom.mrioChart,
        chartCounties.map((c) => ({
          label: c.name,
          totalText: fmtCurrencyCompact(c.output),
          maxTotal: maxO,
          segments: [
            { value: c.via_supply_chain_output || 0, color: COLORS.direct },
            { value: c.via_commuting_output || 0, color: COLORS.commute },
          ],
        }))
      );
      return;
    }

    const xNames = chartCounties.map((c) => c.name.replace(/\s+County(?=,|$)/i, ""));
    const traces = [
      {
        name: "Inter-County Supply Chain",
        type: "bar",
        x: xNames,
        y: chartCounties.map((c) => (c.via_supply_chain_output || 0) / 1e6),
        marker: { color: COLORS.direct },
        hovertemplate: "<b>%{x}</b><br>Supply Chain: $%{y:,.2f}M<extra></extra>",
      },
      {
        name: "LODES8 Commuter Wage Spending",
        type: "bar",
        x: xNames,
        y: chartCounties.map((c) => (c.via_commuting_output || 0) / 1e6),
        marker: { color: COLORS.commute },
        hovertemplate: "<b>%{x}</b><br>Commuter Spending: $%{y:,.2f}M<extra></extra>",
      },
    ];

    const layout = basePlotlyLayout({
      barmode: "stack",
      height: 260,
      margin: { l: 54, r: 16, t: 14, b: 60 },
      yaxis: {
        title: "Spillover Output ($M)",
        tickprefix: "$",
        ticksuffix: "M",
        gridcolor: COLORS.grid,
      },
      legend: { orientation: "h", y: -0.3, x: 0 },
    });

    plotSafe(dom.mrioChart, traces, layout);
  }

  function renderMrioGeoMap(res, spillovers) {
    if (!window.Plotly) {
      dom.mrioGeoMapWrap.hidden = true;
      return;
    }

    const originPoints = [];
    const spilloverPoints = [];

    const originFips = Array.isArray(res.region_fips) ? res.region_fips : state.selectedFips;
    const spillMap = new Map(spillovers.map((s) => [String(s.fips).padStart(5, "0"), s]));

    for (const f of originFips) {
      const c = state.countyMap.get(f);
      if (c && isFiniteNum(c.lat) && isFiniteNum(c.lon)) {
        const sp = spillMap.get(f);
        const outVal = sp ? sp.output : (res.total && res.total.output) / Math.max(originFips.length, 1);
        const jobsVal = sp ? sp.employment : (res.total && res.total.employment) / Math.max(originFips.length, 1);
        originPoints.push({
          fips: f,
          name: c.name,
          lat: c.lat,
          lon: c.lon,
          output: outVal || 0,
          jobs: jobsVal || 0,
        });
      }
    }

    for (const s of spillovers) {
      if (s.is_origin) continue;
      const f = String(s.fips).padStart(5, "0");
      const c = state.countyMap.get(f);
      if (c && isFiniteNum(c.lat) && isFiniteNum(c.lon)) {
        spilloverPoints.push({
          fips: f,
          name: s.name || c.name,
          lat: c.lat,
          lon: c.lon,
          output: s.output || 0,
          jobs: s.employment || 0,
          supply: s.via_supply_chain_output || 0,
          commute: s.via_commuting_output || 0,
        });
      }
    }

    if (!originPoints.length && !spilloverPoints.length) {
      dom.mrioGeoMapWrap.hidden = true;
      return;
    }

    dom.mrioGeoMapWrap.hidden = false;

    const allOut = [...originPoints, ...spilloverPoints].map((p) => Math.max(p.output, 1));
    const maxOut = Math.max(...allOut, 1);
    const scaleSize = (val, minS, maxS) => minS + Math.sqrt(Math.max(val, 0) / maxOut) * (maxS - minS);

    const traces = [];

    // Connecting trade/commute flow lines from origin centroid to spillover counties
    if (originPoints.length && spilloverPoints.length) {
      const oLat = originPoints.reduce((s, p) => s + p.lat, 0) / originPoints.length;
      const oLon = originPoints.reduce((s, p) => s + p.lon, 0) / originPoints.length;
      const lineLats = [];
      const lineLons = [];
      for (const sp of spilloverPoints) {
        lineLats.push(oLat, sp.lat, null);
        lineLons.push(oLon, sp.lon, null);
      }
      traces.push({
        type: "scattergeo",
        mode: "lines",
        lat: lineLats,
        lon: lineLons,
        line: { width: 1.8, color: "rgba(59, 91, 140, 0.55)" },
        hoverinfo: "skip",
        showlegend: false,
      });
    }

    if (originPoints.length) {
      traces.push({
        name: "Origin Study Region",
        type: "scattergeo",
        mode: "markers+text",
        lat: originPoints.map((p) => p.lat),
        lon: originPoints.map((p) => p.lon),
        text: originPoints.map((p) => shortCountyName(p.fips)),
        textposition: "top center",
        textfont: { size: 10.5, color: COLORS.ink, family: "Inter, sans-serif" },
        marker: {
          size: originPoints.map((p) => scaleSize(p.output, 15, 28)),
          color: COLORS.direct,
          opacity: 0.9,
          line: { color: "#FFFFFF", width: 2 },
        },
        customdata: originPoints.map((p) => [
          p.name,
          p.fips,
          fmtCurrencyCompact(p.output),
          fmtJobs(p.jobs),
        ]),
        hovertemplate:
          "<b>%{customdata[0]}</b> (%{customdata[1]})<br>Role: Origin<br>Output: %{customdata[2]}<br>Jobs: %{customdata[3]}<extra></extra>",
      });
    }

    if (spilloverPoints.length) {
      traces.push({
        name: "MRIO Spillover Target",
        type: "scattergeo",
        mode: "markers",
        lat: spilloverPoints.map((p) => p.lat),
        lon: spilloverPoints.map((p) => p.lon),
        marker: {
          size: spilloverPoints.map((p) => scaleSize(p.output, 11, 22)),
          color: COLORS.commute,
          opacity: 0.88,
          line: { color: "#FFFFFF", width: 1.8 },
        },
        customdata: spilloverPoints.map((p) => [
          p.name,
          p.fips,
          fmtCurrencyCompact(p.output),
          fmtJobs(p.jobs),
          fmtCurrencyCompact(p.supply),
          fmtCurrencyCompact(p.commute),
        ]),
        hovertemplate:
          "<b>%{customdata[0]}</b> (%{customdata[1]})<br>Role: MRIO Spillover<br>Total Output: %{customdata[2]} (%{customdata[3]} jobs)<br>Supply Chain: %{customdata[4]} · Commuting: %{customdata[5]}<extra></extra>",
      });
    }

    const layout = basePlotlyLayout({
      height: 310,
      margin: { l: 4, r: 4, t: 4, b: 4 },
      showlegend: false,
      geo: {
        scope: "usa",
        projection: { type: "albers usa" },
        bgcolor: "#FAF8F3",
        showland: true,
        landcolor: "#F3EFE6",
        showlakes: true,
        lakecolor: "#EBF3F5",
        showsubunits: true,
        subunitcolor: "#D8D1C5",
        subunitwidth: 1,
        countrycolor: "#CEC6B7",
        coastlinecolor: "#CEC6B7",
      },
    });

    plotSafe(dom.mrioGeoMap, traces, layout);
  }

  /* --------------------------------------------------------------------------
     05 · Structural Path Analysis (SPA)
     -------------------------------------------------------------------------- */
  function renderSpaPaths(paths) {
    const filter = state.spaTierFilter;
    const filtered = (paths || []).filter((p) => {
      if (filter === "all") return true;
      return String(p.tier) === String(filter);
    });

    if (!filtered.length) {
      dom.spaPathList.innerHTML = `<p class="empty-note">No supply-chain paths match the selected tier filter.</p>`;
      return;
    }

    const maxUsd = Math.max(...filtered.map((p) => p.output_usd || 0), 1);
    dom.spaPathList.innerHTML = filtered
      .slice(0, 18)
      .map((p) => {
        const tierNum = p.tier || 1;
        const tierClass = tierNum === 1 ? "spa-tier-1" : tierNum === 2 ? "spa-tier-2" : "spa-tier-3";
        const codes = Array.isArray(p.path_codes) ? p.path_codes : [];
        const names = Array.isArray(p.path_names) ? p.path_names : codes;
        const chainHtml = names
          .map((nm, idx) => {
            const code = codes[idx] ? `<span class="spa-node-code">${escapeHtml(codes[idx])}</span>` : "";
            const arrow = idx < names.length - 1 ? `<span class="spa-arrow" aria-hidden="true">→</span>` : "";
            return `<span class="spa-node"><span>${escapeHtml(nm)}</span>${code}</span>${arrow}`;
          })
          .join("");
        const barW = Math.max(2, Math.min(100, ((p.output_usd || 0) / maxUsd) * 100));
        return `
          <div class="spa-row">
            <span class="spa-tier-badge ${tierClass}">Tier ${tierNum}</span>
            <div class="spa-chain-wrap">
              <div class="spa-chain">${chainHtml}</div>
              <div class="spa-bar-track" aria-hidden="true">
                <div class="spa-bar-fill" style="width:${barW.toFixed(1)}%;"></div>
              </div>
            </div>
            <div class="spa-metrics">
              <span class="spa-usd mono">${escapeHtml(fmtCurrencyCompact(p.output_usd))}</span>
              <span class="spa-pct mono">${fmtPct(p.share_of_indirect_pct, true, 1)} of indirect</span>
            </div>
          </div>`;
      })
      .join("");
  }

  /* --------------------------------------------------------------------------
     06 · Fiscal & Carbon Satellites
     -------------------------------------------------------------------------- */
  function renderFiscalCard(fiscal) {
    if (!fiscal) return;
    dom.fiscalStateBadge.textContent = fiscal.state_abbr || "US";
    dom.fiscalGrandTotal.textContent = fmtCurrencyCompact(fiscal.grand_total);

    const grand = Math.abs(fiscal.grand_total || 0) > 0 ? Math.abs(fiscal.grand_total) : 1;
    const fedPct = (Math.abs(fiscal.federal_total || 0) / grand) * 100;
    const stPct = (Math.abs(fiscal.state_total || 0) / grand) * 100;
    const locPct = (Math.abs(fiscal.local_total || 0) / grand) * 100;

    dom.fiscalSplitBar.innerHTML = `
      <div class="fiscal-bar-seg" style="width:${fedPct.toFixed(1)}%;background:${COLORS.direct};" title="Federal ${fedPct.toFixed(1)}%"></div>
      <div class="fiscal-bar-seg" style="width:${stPct.toFixed(1)}%;background:${COLORS.indirect};" title="State ${stPct.toFixed(1)}%"></div>
      <div class="fiscal-bar-seg" style="width:${locPct.toFixed(1)}%;background:${COLORS.commute};" title="Local ${locPct.toFixed(1)}%"></div>`;

    dom.fiscalSplitLegend.innerHTML = `
      <span class="leg-item"><i class="swatch swatch-direct"></i>Federal ${fedPct.toFixed(1)}%</span>
      <span class="leg-item"><i class="swatch swatch-indirect"></i>State ${stPct.toFixed(1)}%</span>
      <span class="leg-item"><i class="swatch swatch-commute"></i>Local ${locPct.toFixed(1)}%</span>`;

    dom.fiscalTiers.innerHTML = `
      <div class="fiscal-tier-box">
        <div class="fiscal-tier-head">
          <span class="fiscal-tier-name" style="color:${COLORS.direct};">Federal</span>
          <span class="fiscal-tier-total mono">${escapeHtml(fmtCurrencyCompact(fiscal.federal_total))}</span>
        </div>
        <div class="fiscal-sub-row"><span>Personal Income</span><span class="mono">${escapeHtml(fmtCurrencyCompact(fiscal.federal_personal_income_tax))}</span></div>
        <div class="fiscal-sub-row"><span>FICA / Payroll</span><span class="mono">${escapeHtml(fmtCurrencyCompact(fiscal.federal_payroll_fica_tax))}</span></div>
        <div class="fiscal-sub-row"><span>Corp &amp; TOPI</span><span class="mono">${escapeHtml(fmtCurrencyCompact(fiscal.federal_corporate_topi_tax))}</span></div>
      </div>

      <div class="fiscal-tier-box">
        <div class="fiscal-tier-head">
          <span class="fiscal-tier-name" style="color:${COLORS.indirect};">State (${escapeHtml(fiscal.state_abbr || "US")})</span>
          <span class="fiscal-tier-total mono">${escapeHtml(fmtCurrencyCompact(fiscal.state_total))}</span>
        </div>
        <div class="fiscal-sub-row"><span>State Income</span><span class="mono">${escapeHtml(fmtCurrencyCompact(fiscal.state_income_tax))}</span></div>
        <div class="fiscal-sub-row"><span>Sales &amp; Excise</span><span class="mono">${escapeHtml(fmtCurrencyCompact(fiscal.state_sales_excise_tax))}</span></div>
        <div class="fiscal-sub-row"><span>Other TOPI</span><span class="mono">${escapeHtml(fmtCurrencyCompact(fiscal.state_other_topi_tax))}</span></div>
      </div>

      <div class="fiscal-tier-box">
        <div class="fiscal-tier-head">
          <span class="fiscal-tier-name" style="color:${COLORS.commute};">Local</span>
          <span class="fiscal-tier-total mono">${escapeHtml(fmtCurrencyCompact(fiscal.local_total))}</span>
        </div>
        <div class="fiscal-sub-row"><span>Property &amp; Local Sales</span><span class="mono">${escapeHtml(fmtCurrencyCompact(fiscal.local_property_sales_tax))}</span></div>
      </div>`;

    dom.fiscalNotes.textContent = fiscal.notes || "";
  }

  function renderEnvironmentCard(env) {
    if (!env) {
      dom.envContent.hidden = true;
      dom.envUnavailable.hidden = false;
      return;
    }
    dom.envContent.hidden = false;
    dom.envUnavailable.hidden = true;

    dom.envTotalCo2e.textContent = fmtInt(env.total_co2e_mt);
    dom.envIntensity.textContent = isFiniteNum(env.intensity_kg_per_usd)
      ? env.intensity_kg_per_usd.toFixed(3)
      : "—";

    const tot = Math.abs(env.total_co2e_mt || 0) > 0 ? Math.abs(env.total_co2e_mt) : 1;
    const s1Pct = (Math.abs(env.direct_co2e_mt || 0) / tot) * 100;
    const s23Pct = (Math.abs(env.upstream_co2e_mt || 0) / tot) * 100;

    dom.envScopeRows.innerHTML = `
      <div class="env-scope-item">
        <span class="effect-label"><i class="swatch swatch-direct"></i>Scope 1 — Direct On-Site Emissions</span>
        <span class="mono"><strong>${fmtInt(env.direct_co2e_mt)} t</strong> (${s1Pct.toFixed(1)}%)</span>
      </div>
      <div class="env-scope-item">
        <span class="effect-label"><i class="swatch swatch-induced"></i>Scope 2/3 — Upstream Supply-Chain &amp; Induced</span>
        <span class="mono"><strong>${fmtInt(env.upstream_co2e_mt)} t</strong> (${s23Pct.toFixed(1)}%)</span>
      </div>`;

    dom.envSourceNote.textContent = env.source || "US EPA Supply Chain GHG Emission Factors v1.3.0 (USEEIO).";

    if (!window.Plotly) {
      renderFallbackStackedBars(dom.envChart, [
        {
          label: "CO₂e Scope Split",
          totalText: `${fmtInt(env.total_co2e_mt)} mt`,
          segments: [
            { value: env.direct_co2e_mt || 0, color: COLORS.direct },
            { value: env.upstream_co2e_mt || 0, color: COLORS.induced },
          ],
        },
      ]);
      return;
    }

    const traces = [
      {
        name: "Scope 1 Direct",
        type: "bar",
        orientation: "h",
        y: ["GHG Emissions"],
        x: [env.direct_co2e_mt || 0],
        marker: { color: COLORS.direct },
        hovertemplate: "Scope 1 Direct: %{x:,.0f} mt CO₂e<extra></extra>",
      },
      {
        name: "Scope 2/3 Upstream",
        type: "bar",
        orientation: "h",
        y: ["GHG Emissions"],
        x: [env.upstream_co2e_mt || 0],
        marker: { color: COLORS.induced },
        hovertemplate: "Scope 2/3 Upstream: %{x:,.0f} mt CO₂e<extra></extra>",
      },
    ];

    const layout = basePlotlyLayout({
      barmode: "stack",
      height: 112,
      margin: { l: 12, r: 12, t: 8, b: 38 },
      xaxis: { title: "Metric Tons CO₂e", gridcolor: COLORS.grid },
      yaxis: { showticklabels: false },
      showlegend: false,
    });

    plotSafe(dom.envChart, traces, layout);
  }

  /* --------------------------------------------------------------------------
     07 · Transparent County Audit & Provenance Drawer
     -------------------------------------------------------------------------- */
  function populateAuditCountySelect() {
    if (!state.counties.length) return;
    dom.auditCountySelect.innerHTML = state.counties
      .map((c) => `<option value="${escapeHtml(c.fips)}">${escapeHtml(c.name)} (${escapeHtml(c.fips)})</option>`)
      .join("");
    if (state.countyMap.has(state.auditFips)) {
      dom.auditCountySelect.value = state.auditFips;
    }
  }

  async function loadCountyAudit(fips) {
    if (!fips) return;
    dom.auditErrorState.hidden = true;

    if (state.auditCache.has(fips)) {
      renderCountyAudit(state.auditCache.get(fips));
      return;
    }

    dom.auditLoadingState.hidden = false;
    try {
      const data = await apiJson(`/api/v1/audit/${encodeURIComponent(fips)}`);
      state.auditCache.set(fips, data);
      if (state.auditFips === fips) {
        renderCountyAudit(data);
      }
    } catch (err) {
      dom.auditErrorState.textContent = `Could not load audit diagnostics for ${fips}: ${err.message}`;
      dom.auditErrorState.hidden = false;
    } finally {
      dom.auditLoadingState.hidden = true;
    }
  }

  function renderCountyAudit(raw) {
    if (!raw || typeof raw !== "object") return;
    const macro = raw.macro || raw.bea_2025 || raw;

    let gdpUsd = pickNumber(macro, ["gdp_2025_usd", "gdp_usd"]);
    if (gdpUsd === null) {
      const gdpM = pickNumber(macro, ["gdp_2025_m", "gdp_m"]);
      const gdpK = pickNumber(macro, ["gdp_2025_k", "gdp_k"]);
      gdpUsd = gdpM !== null ? gdpM * 1e6 : gdpK !== null ? gdpK * 1e3 : null;
    }

    let earnUsd = pickNumber(macro, [
      "bea_earnings_place_of_work_2025_usd",
      "earnings_place_of_work_2025_usd",
      "earnings_2025_usd",
    ]);
    if (earnUsd === null) {
      const earnM = pickNumber(macro, ["earnings_place_of_work_2025_m", "earnings_2025_m"]);
      const earnK = pickNumber(macro, ["earnings_place_of_work_2025_k", "earnings_2025_k"]);
      earnUsd = earnM !== null ? earnM * 1e6 : earnK !== null ? earnK * 1e3 : null;
    }

    let piUsd = pickNumber(macro, ["personal_income_2025_usd", "personal_income_usd"]);
    if (piUsd === null) {
      const piM = pickNumber(macro, ["personal_income_2025_m"]);
      const piK = pickNumber(macro, ["personal_income_2025_k"]);
      piUsd = piM !== null ? piM * 1e6 : piK !== null ? piK * 1e3 : null;
    }

    const pop = pickNumber(macro, ["population_2025", "population"]);
    const retention =
      pickNumber(raw, ["lodes_commute_retention_rate", "commuting_retention_rate"]) ??
      pickNumber(macro, ["lodes_commute_retention_rate", "commuting_retention_rate"]);
    const propMult = pickNumber(macro, ["proprietor_emp_multiplier"]);

    dom.auditMacroStrip.innerHTML = `
      <div class="audit-kpi">
        <span class="audit-kpi-label">BEA 2025 GDP</span>
        <span class="audit-kpi-val mono">${escapeHtml(fmtCurrencyCompact(gdpUsd))}</span>
        <span class="audit-kpi-sub">CAGDP2 control total</span>
      </div>
      <div class="audit-kpi">
        <span class="audit-kpi-label">Place-of-Work Earnings</span>
        <span class="audit-kpi-val mono">${escapeHtml(fmtCurrencyCompact(earnUsd))}</span>
        <span class="audit-kpi-sub">BEA CAINC5N 2025</span>
      </div>
      <div class="audit-kpi">
        <span class="audit-kpi-label">Population / Personal Income</span>
        <span class="audit-kpi-val mono">${escapeHtml(fmtInt(pop))}</span>
        <span class="audit-kpi-sub">PI: ${escapeHtml(fmtCurrencyCompact(piUsd))}</span>
      </div>
      <div class="audit-kpi">
        <span class="audit-kpi-label">LODES8 Wage Retention</span>
        <span class="audit-kpi-val mono">${fmtPct(retention, false, 1)}</span>
        <span class="audit-kpi-sub">${
          isFiniteNum(propMult) ? `Proprietor mult: ${propMult.toFixed(2)}x` : "LODES8 2024 OD"
        }</span>
      </div>`;

    const lp = raw.unsuppression || raw.lp_unsuppression || raw.lp_diagnostics || raw;
    const suppBefore = pickNumber(lp, ["suppression_share_before", "raw_suppression_share"]);
    const empRecPct = pickNumber(lp, ["emp_reconciliation_pct", "reconciliation_pct"]);
    const wagesRecPct = pickNumber(lp, ["wages_reconciliation_pct"]);
    const nTotal = pickNumber(lp, ["n_total_cells"]);
    const nQcew = pickNumber(lp, ["n_disclosed_qcew"]);
    const nLp = pickNumber(lp, ["n_unsuppressed_lp"]);
    const boundsViol = pickNumber(lp, ["bounds_violations"]);
    const lpStatus = lp.lp_status || lp.status || (empRecPct !== null ? "optimal" : "—");
    const disclosedBeforePct = isFiniteNum(suppBefore) ? (1 - suppBefore) * 100 : null;

    if (suppBefore !== null || empRecPct !== null || nTotal !== null) {
      dom.auditLpDiagnostics.innerHTML = `
        <div class="lp-compare-bar">
          <div class="fallback-row">
            <div class="fallback-row-head">
              <span class="fallback-label">Raw Disclosed Employment Share (Before LP)</span>
              <span class="fallback-val">${
                disclosedBeforePct !== null
                  ? `${disclosedBeforePct.toFixed(1)}% (${(suppBefore * 100).toFixed(1)}% masked)`
                  : "—"
              }</span>
            </div>
            <div class="fallback-track">
              <div class="fallback-seg" style="width:${disclosedBeforePct !== null ? disclosedBeforePct.toFixed(1) : 0}%;background:${COLORS.indirect};"></div>
            </div>
          </div>
          <div class="fallback-row">
            <div class="fallback-row-head">
              <span class="fallback-label">Post-HiGHS LP Reconciled Employment</span>
              <span class="fallback-val">${empRecPct !== null ? `${empRecPct.toFixed(3)}%` : "—"}</span>
            </div>
            <div class="fallback-track">
              <div class="fallback-seg" style="width:${empRecPct !== null ? Math.min(100, empRecPct).toFixed(1) : 0}%;background:${COLORS.direct};"></div>
            </div>
          </div>
        </div>
        <div class="lp-stat-grid">
          <div class="lp-stat-cell">
            <span class="lp-stat-label">Cells Solved / Total</span>
            <span class="lp-stat-val mono">${nLp !== null ? fmtInt(nLp) : "—"} / ${nTotal !== null ? fmtInt(nTotal) : "—"}</span>
          </div>
          <div class="lp-stat-cell">
            <span class="lp-stat-label">QCEW Disclosed Cells</span>
            <span class="lp-stat-val mono">${nQcew !== null ? fmtInt(nQcew) : "—"}</span>
          </div>
          <div class="lp-stat-cell">
            <span class="lp-stat-label">Wage Reconciliation</span>
            <span class="lp-stat-val mono">${wagesRecPct !== null ? `${wagesRecPct.toFixed(2)}%` : "—"}</span>
          </div>
          <div class="lp-stat-cell">
            <span class="lp-stat-label">HiGHS Status · Bounds Violations</span>
            <span class="lp-stat-val mono">${escapeHtml(String(lpStatus))} · ${boundsViol !== null ? fmtInt(boundsViol) : "0"}</span>
          </div>
        </div>`;
    } else {
      dom.auditLpDiagnostics.innerHTML = `<p class="empty-note">Detailed LP diagnostics available for QCEW-fused counties; this county uses CBP LP unsuppression.</p>`;
    }

    const partners =
      raw.top_commuting_partners ||
      raw.commuting_partners ||
      raw.top_partners ||
      (raw.commuting && raw.commuting.top_partners) ||
      [];

    if (Array.isArray(partners) && partners.length) {
      const maxJobs = Math.max(...partners.map((p) => p.jobs_total || p.jobs || p.commuters || 0), 1);
      dom.auditCommutingPartners.innerHTML = `
        <div class="partner-list">
          ${partners
            .slice(0, 7)
            .map((p) => {
              const jobs = p.jobs_total ?? p.jobs ?? p.commuters ?? 0;
              const share = isFiniteNum(p.share_pct)
                ? `${p.share_pct.toFixed(1)}%`
                : isFiniteNum(p.share)
                ? `${(p.share * 100).toFixed(1)}%`
                : "";
              const label = p.name || p.home_name || p.partner_name || getCountyName(p.home_fips || p.fips || "");
              const w = Math.max(3, (jobs / maxJobs) * 100);
              return `
                <div class="partner-row">
                  <div class="partner-row-top">
                    <span>${escapeHtml(label)}</span>
                    <span class="mono">${fmtInt(jobs)} jobs${share ? ` (${share})` : ""}</span>
                  </div>
                  <div class="partner-bar-track">
                    <div class="partner-bar-fill" style="width:${w.toFixed(1)}%;"></div>
                  </div>
                </div>`;
            })
            .join("")}
        </div>`;
    } else {
      dom.auditCommutingPartners.innerHTML = `<p class="empty-note">No commuting partner breakdown returned for this geography.</p>`;
    }

    renderAuditHouseholdsChart(raw);
  }

  function renderAuditHouseholdsChart(raw) {
    const hhObj = raw.households || raw.acs_households || raw.household_income || raw;
    let labels = [];
    let counts = [];

    if (Array.isArray(raw.household_brackets)) {
      labels = raw.household_brackets.map((b) => b.label || b.bracket);
      counts = raw.household_brackets.map((b) => Number(b.count ?? b.households ?? 0));
    } else if (Array.isArray(hhObj)) {
      labels = hhObj.map((b) => b.label || b.bracket);
      counts = hhObj.map((b) => Number(b.count ?? b.households ?? 0));
    } else if (hhObj && typeof hhObj === "object") {
      const src = hhObj.brackets && typeof hhObj.brackets === "object" ? hhObj.brackets : hhObj;
      const found = HH_BRACKETS.filter((b) => isFiniteNum(src[b.key]));
      if (found.length) {
        labels = found.map((b) => b.label);
        counts = found.map((b) => src[b.key]);
      } else {
        const entries = Object.entries(src).filter(
          ([k, v]) => isFiniteNum(v) && (k.includes("$") || k.toLowerCase().includes("k") || k.startsWith("hh_"))
        );
        labels = entries.map(([k]) => k);
        counts = entries.map(([, v]) => v);
      }
    }

    const totalHh =
      pickNumber(hhObj, ["total_households"]) ?? (counts.length ? counts.reduce((a, b) => a + b, 0) : null);
    const medianInc = pickNumber(hhObj, ["median_income_approx", "median_household_income", "median_income"]);
    dom.auditHhSummary.textContent =
      totalHh !== null
        ? `${fmtInt(totalHh)} households${medianInc !== null ? ` · Median ${fmtCurrencyExact(medianInc)}` : ""}`
        : "ACS5 2024";

    if (!labels.length) {
      dom.auditHouseholdsChart.innerHTML = `<p class="empty-note">Household bracket distribution unavailable for this geography.</p>`;
      return;
    }

    if (!window.Plotly) {
      const maxC = Math.max(...counts, 1);
      renderFallbackStackedBars(
        dom.auditHouseholdsChart,
        labels.map((lbl, i) => ({
          label: lbl,
          totalText: `${fmtInt(counts[i])} hh`,
          maxTotal: maxC,
          segments: [{ value: counts[i], color: COLORS.direct }],
        }))
      );
      return;
    }

    const traces = [
      {
        type: "bar",
        x: labels,
        y: counts,
        marker: {
          color: labels.map((_, idx) => (idx >= 6 ? COLORS.direct : idx >= 3 ? COLORS.commute : COLORS.indirect)),
        },
        hovertemplate: "<b>%{x}</b><br>%{y:,.0f} households<extra></extra>",
      },
    ];

    const layout = basePlotlyLayout({
      height: 235,
      margin: { l: 56, r: 14, t: 10, b: 48 },
      xaxis: { title: "Annual Household Income Bracket (ACS 2024)" },
      yaxis: { title: "Households", gridcolor: COLORS.grid },
      showlegend: false,
    });

    plotSafe(dom.auditHouseholdsChart, traces, layout);
  }

  function renderRunVintages(vintages) {
    const entries = Object.entries(vintages || {});
    if (!entries.length) {
      dom.runVintagesList.innerHTML = `<div class="vintage-dl-item"><dt>Sources</dt><dd>BEA 2025, BLS QCEW 2025, Census CBP/LODES8/ACS5, US EPA GHG v1.3.0</dd></div>`;
      return;
    }
    dom.runVintagesList.innerHTML = entries
      .map(
        ([k, v]) => `
        <div class="vintage-dl-item">
          <dt>${escapeHtml(k.replace(/_/g, " "))}</dt>
          <dd>${escapeHtml(v)}</dd>
        </div>`
      )
      .join("");
  }

  /* --------------------------------------------------------------------------
     TAB 2 · AI-ERA & SIGNED COMPOSITE SCENARIOS
     -------------------------------------------------------------------------- */
  async function loadScenarioPresetsOnly() {
    try {
      const data = await apiJson("/api/v1/scenarios");
      const list = Array.isArray(data.scenarios) ? data.scenarios : Array.isArray(data) ? data : [];
      state.scenarioPresets = list.length ? list : FALLBACK_SCENARIO_PRESETS;
    } catch {
      state.scenarioPresets = FALLBACK_SCENARIO_PRESETS;
    }
    state.scenariosLoaded = true;
    renderScenarioPresetCards();
  }

  async function initScenariosTab() {
    await loadScenarioPresetsOnly();
    const firstId = (state.scenarioPresets[0] && state.scenarioPresets[0].id) || "ai_datacenter_capex";
    runCompositeScenarioById(firstId);
  }

  function renderScenarioPresetCards() {
    dom.scenarioPresetGrid.innerHTML = state.scenarioPresets
      .map((p) => {
        const legs = Array.isArray(p.legs) ? p.legs : [];
        const hasNeg = p.has_negative || legs.some((l) => l.sign === -1 || l.amount < 0);
        const legCount = legs.length || p.legs_count || "—";
        const active = p.id === state.activeCompositeId;
        return `
          <button type="button" class="scenario-preset-card ${active ? "is-active" : ""}" data-composite-id="${escapeHtml(p.id)}">
            <div class="scenario-preset-top">
              <span class="scenario-preset-tag ${hasNeg ? "is-signed" : ""}">${hasNeg ? "± Signed Net" : "+ Multi-Leg"}</span>
              <span class="mono control-hint">${escapeHtml(String(legCount))} legs</span>
            </div>
            <div class="scenario-preset-title">${escapeHtml(p.name || p.id)}</div>
            <div class="scenario-preset-desc">${escapeHtml(truncateLabel(p.description || "", 92))}</div>
          </button>`;
      })
      .join("");
  }

  function resolveRegionOverrideValue(val) {
    if (!val) return null;
    if (val === "current") return [...state.selectedFips];
    if (val.startsWith("preset:")) {
      const pid = val.slice(7);
      const preset =
        state.presets.find((p) => p.id === pid) ||
        FALLBACK_REGION_PRESETS.find((p) => p.id === pid);
      return preset && Array.isArray(preset.fips) ? [...preset.fips] : null;
    }
    return null;
  }

  async function runCompositeScenarioById(scenarioId) {
    if (state.isScenarioRunning) return;
    state.isScenarioRunning = true;
    state.activeCompositeId = scenarioId;
    renderScenarioPresetCards();
    dom.scenarioErrorBanner.hidden = true;

    const fipsOverride = resolveRegionOverrideValue(dom.scenarioRegionOverride.value);
    const body = fipsOverride ? { fips: fipsOverride, rpc_method: state.rpcMethod } : {};

    try {
      const res = await apiJson(`/api/v1/scenarios/${encodeURIComponent(scenarioId)}`, {
        method: "POST",
        body: JSON.stringify(body),
      });
      state.lastCompositeResult = res;
      dom.scenarioExportJsonBtn.disabled = false;
      renderCompositeScenarioResult(res);
    } catch (err) {
      dom.scenarioErrorMessage.textContent = err.message || `Failed to run scenario ${scenarioId}.`;
      dom.scenarioErrorBanner.hidden = false;
    } finally {
      state.isScenarioRunning = false;
    }
  }

  function renderCompositeScenarioResult(res, { fromNlPrompt = null } = {}) {
    const total = res.total || {};
    const fiscal = res.fiscal || {};
    const env = res.environment || null;
    const legs = Array.isArray(res.legs) ? res.legs : [];

    dom.scenarioResultEyebrow.textContent = fromNlPrompt
      ? `Natural-Language Signed Scenario · "${truncateLabel(fromNlPrompt, 68)}"`
      : `Active Composite Scenario · ${res.scenario_id || ""}`;
    dom.scenarioResultTitle.textContent = res.scenario_name || res.scenario_id || "Composite Scenario";
    dom.scenarioResultDesc.textContent =
      [res.description, res.phase_note].filter(Boolean).join(" — ") ||
      "Signed multi-sector SAM superposition.";

    dom.scenarioBadgeRegion.textContent = res.region_name || (res.region_fips || []).join(", ") || "—";
    dom.scenarioBadgeLegs.textContent = `${legs.length} legs`;
    dom.scenarioBadgeMult.textContent = isFiniteNum(res.net_output_multiplier)
      ? fmtMult(res.net_output_multiplier)
      : "Signed";

    const signedClass = (v) => (isFiniteNum(v) ? (v < 0 ? "is-negative" : "is-positive") : "");

    const kpis = [
      {
        label: "Net Output Impact",
        val: fmtCurrencyCompact(total.output, true),
        sub: `Direct ${fmtCurrencyCompact(res.direct && res.direct.output, true)}`,
        cls: signedClass(total.output),
      },
      {
        label: "Net Jobs Supported",
        val: fmtJobs(total.employment, true),
        sub: `Direct ${fmtJobs(res.direct && res.direct.employment, true)} jobs`,
        cls: signedClass(total.employment),
      },
      {
        label: "Net Labor Income",
        val: fmtCurrencyCompact(total.labor_income, true),
        sub: "Wages, supplements & proprietors",
        cls: signedClass(total.labor_income),
      },
      {
        label: "Net Value Added (GDP)",
        val: fmtCurrencyCompact(total.value_added, true),
        sub: "Regional GDP net contribution",
        cls: signedClass(total.value_added),
      },
      {
        label: "Net Fiscal Tax Revenue",
        val: fmtCurrencyCompact(fiscal.grand_total, true),
        sub: `Fed ${fmtCurrencyCompact(fiscal.federal_total, true)} · State ${fmtCurrencyCompact(fiscal.state_total, true)}`,
        cls: signedClass(fiscal.grand_total),
      },
      {
        label: "Net EPA CO₂e Footprint",
        val: env ? `${fmtInt(env.total_co2e_mt, true)} mt` : "—",
        sub: env ? `Scope 1: ${fmtInt(env.direct_co2e_mt, true)} · Up: ${fmtInt(env.upstream_co2e_mt, true)}` : "EPA GHG v1.3",
        cls: "",
      },
    ];

    dom.scenarioKpiGrid.innerHTML = kpis
      .map(
        (k) => `
        <article class="kpi-card ${k.cls}">
          <div class="kpi-label">${escapeHtml(k.label)}</div>
          <div class="kpi-value mono">${escapeHtml(k.val)}</div>
          <div class="kpi-sub">${escapeHtml(k.sub)}</div>
        </article>`
      )
      .join("");

    // Diverging horizontal bar chart per leg
    renderScenarioDivergingChart(legs);

    // Per-leg signed breakdown table
    dom.scenarioLegsBody.innerHTML = legs.length
      ? legs
          .map((l) => {
            const isNeg = l.sign < 0 || (l.total && l.total.output < 0);
            const inpStr =
              l.shock_type === "employment"
                ? `${fmtJobs(l.amount * (l.sign < 0 && l.amount > 0 ? -1 : 1), true)} jobs`
                : fmtCurrencyCompact(l.amount * (l.sign < 0 && l.amount > 0 ? -1 : 1), true);
            const tOut = l.total ? l.total.output : 0;
            const tJobs = l.total ? l.total.employment : 0;
            const tVa = l.total ? l.total.value_added : 0;
            const tFisc = l.fiscal ? l.fiscal.grand_total : 0;
            return `
              <tr>
                <td><span class="sign-pill ${isNeg ? "is-neg" : "is-pos"}">${isNeg ? "−" : "+"}</span></td>
                <td><strong>${escapeHtml(l.label || l.sector_name)}</strong><div class="card-sub">${escapeHtml(l.sector_name || "")}</div></td>
                <td><span class="sector-code-pill">${escapeHtml(l.sector_code)}</span></td>
                <td class="num">${escapeHtml(inpStr)}</td>
                <td class="num">${fmtPct(l.sector_rpc, false, 1)}</td>
                <td class="num ${tOut < 0 ? "num-neg" : "num-pos"}">${escapeHtml(fmtCurrencyCompact(tOut, true))}</td>
                <td class="num ${tJobs < 0 ? "num-neg" : "num-pos"}">${escapeHtml(fmtJobs(tJobs, true))}</td>
                <td class="num">${escapeHtml(fmtCurrencyCompact(tVa, true))}</td>
                <td class="num">${escapeHtml(fmtCurrencyCompact(tFisc, true))}</td>
              </tr>`;
          })
          .join("")
      : `<tr><td colspan="9" class="empty-cell">No scenario legs returned.</td></tr>`;

    // Satellites summary
    dom.scenarioSatelliteBody.innerHTML = `
      <div class="fiscal-tiers">
        <div class="fiscal-tier-box">
          <div class="fiscal-tier-head">
            <span class="fiscal-tier-name" style="color:${COLORS.direct};">Federal Tax</span>
            <span class="fiscal-tier-total mono">${escapeHtml(fmtCurrencyCompact(fiscal.federal_total, true))}</span>
          </div>
          <div class="fiscal-sub-row"><span>Personal Income</span><span class="mono">${escapeHtml(fmtCurrencyCompact(fiscal.federal_personal_income_tax, true))}</span></div>
          <div class="fiscal-sub-row"><span>Payroll / FICA</span><span class="mono">${escapeHtml(fmtCurrencyCompact(fiscal.federal_payroll_fica_tax, true))}</span></div>
        </div>
        <div class="fiscal-tier-box">
          <div class="fiscal-tier-head">
            <span class="fiscal-tier-name" style="color:${COLORS.indirect};">State (${escapeHtml(fiscal.state_abbr || "US")})</span>
            <span class="fiscal-tier-total mono">${escapeHtml(fmtCurrencyCompact(fiscal.state_total, true))}</span>
          </div>
          <div class="fiscal-sub-row"><span>Income Tax</span><span class="mono">${escapeHtml(fmtCurrencyCompact(fiscal.state_income_tax, true))}</span></div>
          <div class="fiscal-sub-row"><span>Sales &amp; Excise</span><span class="mono">${escapeHtml(fmtCurrencyCompact(fiscal.state_sales_excise_tax, true))}</span></div>
        </div>
        <div class="fiscal-tier-box">
          <div class="fiscal-tier-head">
            <span class="fiscal-tier-name" style="color:${COLORS.commute};">Local &amp; CO₂e</span>
            <span class="fiscal-tier-total mono">${escapeHtml(fmtCurrencyCompact(fiscal.local_total, true))}</span>
          </div>
          <div class="fiscal-sub-row"><span>Property &amp; Local</span><span class="mono">${escapeHtml(fmtCurrencyCompact(fiscal.local_property_sales_tax, true))}</span></div>
          <div class="fiscal-sub-row"><span>EPA CO₂e</span><span class="mono">${env ? `${fmtInt(env.total_co2e_mt, true)} mt` : "—"}</span></div>
        </div>
      </div>`;

    // Top impacted sectors
    const topSecs = Array.isArray(res.top_sectors) ? res.top_sectors.slice(0, 12) : [];
    dom.scenarioTopSectorsBody.innerHTML = topSecs.length
      ? topSecs
          .map(
            (s) => `
          <tr>
            <td><span class="sector-code-pill">${escapeHtml(s.code)}</span></td>
            <td>${escapeHtml(truncateLabel(s.name, 42))}</td>
            <td class="num ${s.total_output < 0 ? "num-neg" : "num-pos"}">${escapeHtml(fmtCurrencyCompact(s.total_output, true))}</td>
            <td class="num ${s.total_employment < 0 ? "num-neg" : "num-pos"}">${escapeHtml(fmtJobs(s.total_employment, true))}</td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="4" class="empty-cell">No sector impacts returned.</td></tr>`;
  }

  function renderScenarioDivergingChart(legs) {
    if (!legs.length) {
      dom.scenarioDivergingChart.innerHTML = `<p class="empty-note">No legs to chart.</p>`;
      return;
    }

    const ordered = [...legs].reverse();
    const yLabels = ordered.map((l) => truncateLabel(l.label || `${l.sector_code} · ${l.sector_name}`, 36));
    const valsM = ordered.map((l) => ((l.total && l.total.output) || 0) / 1e6);
    const barColors = valsM.map((v) => (v < 0 ? COLORS.negative : COLORS.direct));

    if (!window.Plotly) {
      const maxAbs = Math.max(...valsM.map((v) => Math.abs(v)), 1);
      renderFallbackStackedBars(
        dom.scenarioDivergingChart,
        legs.map((l) => {
          const out = (l.total && l.total.output) || 0;
          return {
            label: l.label || l.sector_name,
            totalText: fmtCurrencyCompact(out, true),
            maxTotal: maxAbs * 1e6,
            segments: [{ value: Math.abs(out), color: out < 0 ? COLORS.negative : COLORS.direct }],
          };
        })
      );
      return;
    }

    const traces = [
      {
        type: "bar",
        orientation: "h",
        y: yLabels,
        x: valsM,
        marker: { color: barColors },
        text: ordered.map((l) => fmtCurrencyCompact(l.total && l.total.output, true)),
        textposition: "outside",
        hovertemplate: "<b>%{y}</b><br>Net Output: $%{x:,.2f}M<extra></extra>",
      },
    ];

    const layout = basePlotlyLayout({
      height: Math.max(250, ordered.length * 46 + 70),
      margin: { l: 210, r: 72, t: 16, b: 44 },
      showlegend: false,
      xaxis: {
        title: "Signed Output Impact ($M)",
        tickprefix: "$",
        ticksuffix: "M",
        gridcolor: COLORS.grid,
        zeroline: true,
        zerolinecolor: COLORS.ink,
        zerolinewidth: 1.5,
      },
      yaxis: { automargin: true },
    });

    plotSafe(dom.scenarioDivergingChart, traces, layout);
  }

  /* --------------------------------------------------------------------------
     TAB 3 · 10-YEAR PROJECT LIFECYCLE (CAPEX -> OPEX NPV)
     -------------------------------------------------------------------------- */
  async function initLifecycleTab() {
    try {
      const data = await apiJson("/api/v1/lifecycle/presets");
      const list = Array.isArray(data.presets) ? data.presets : Array.isArray(data) ? data : [];
      state.lifecyclePresets = list.length ? list : FALLBACK_LIFECYCLE_PRESETS;
    } catch {
      state.lifecyclePresets = FALLBACK_LIFECYCLE_PRESETS;
    }
    state.lifecycleLoaded = true;
    renderLifecyclePresetCards();
    runLifecycleSimulation();
  }

  function renderLifecyclePresetCards() {
    dom.lifecyclePresetGrid.innerHTML = state.lifecyclePresets
      .map((p) => {
        const pid = p.id || p.preset_id;
        const active = pid === state.activeLifecycleId;
        const yrs = p.horizon_years || 10;
        return `
          <button type="button" class="scenario-preset-card ${active ? "is-active" : ""}" data-lifecycle-id="${escapeHtml(pid)}">
            <div class="scenario-preset-top">
              <span class="scenario-preset-tag">CapEx → OpEx</span>
              <span class="mono control-hint">${escapeHtml(String(yrs))}-Year Horizon</span>
            </div>
            <div class="scenario-preset-title">${escapeHtml(p.name || p.project_name || pid)}</div>
            <div class="scenario-preset-desc">${escapeHtml(truncateLabel(p.description || "", 125))}</div>
          </button>`;
      })
      .join("");
  }

  function highlightLifecyclePresetCards() {
    for (const btn of dom.lifecyclePresetGrid.querySelectorAll("[data-lifecycle-id]")) {
      btn.classList.toggle("is-active", btn.dataset.lifecycleId === state.activeLifecycleId);
    }
  }

  function buildLifecyclePayload() {
    const fipsOverride = resolveRegionOverrideValue(dom.lifecycleRegionSelect.value);
    const payload = {
      preset_id: state.activeLifecycleId,
      discount_rate: Number(state.lifecycleDiscountRate.toFixed(4)),
      apply_crowding_out: state.lifecycleCrowdingOut,
      unemployment_rate: Number(state.lifecycleUnemploymentRate.toFixed(4)),
      rpc_method: state.rpcMethod,
    };
    if (fipsOverride && fipsOverride.length) {
      payload.fips = fipsOverride;
    }
    return payload;
  }

  async function runLifecycleSimulation() {
    if (state.isLifecycleRunning) return;
    state.isLifecycleRunning = true;
    dom.runLifecycleBtn.disabled = true;
    dom.lifecycleSpinner.hidden = false;
    dom.lifecycleBtnLabel.textContent = "Simulating 10 Years…";
    dom.lifecycleErrorBanner.hidden = true;

    try {
      const res = await apiJson("/api/v1/lifecycle", {
        method: "POST",
        body: JSON.stringify(buildLifecyclePayload()),
      });
      state.lastLifecycleResult = res;
      dom.lifecycleExportJsonBtn.disabled = false;
      renderLifecycleResult(res);
    } catch (err) {
      dom.lifecycleErrorMessage.textContent = err.message || "Failed to execute /api/v1/lifecycle.";
      dom.lifecycleErrorBanner.hidden = false;
    } finally {
      state.isLifecycleRunning = false;
      dom.runLifecycleBtn.disabled = false;
      dom.lifecycleSpinner.hidden = true;
      dom.lifecycleBtnLabel.textContent = "Simulate 10-Year NPV";
    }
  }

  function renderLifecycleResult(res) {
    const yearly = Array.isArray(res.yearly) ? res.yearly : [];
    const cumOut = pickNumber(res, ["cumulative_total_output", "cumulative_output"]);
    const npvOut = pickNumber(res, ["npv_output"]);
    const cumVa = pickNumber(res, ["cumulative_value_added"]);
    const npvVa = pickNumber(res, ["npv_value_added"]);
    const peakCapex = pickNumber(res, ["peak_construction_jobs", "peak_capex_jobs"]);
    const permOpex = pickNumber(res, ["steady_state_permanent_jobs", "steady_state_opex_jobs"]);
    const totalJobYears = pickNumber(res, ["cumulative_job_years", "total_job_years"]);
    const conNpvOut = pickNumber(res, ["npv_constrained_output", "constrained_npv_output"]);
    const conJobYrs = pickNumber(res, ["cumulative_constrained_job_years", "constrained_total_job_years"]);
    const cumFisc =
      pickNumber(res, ["cumulative_fiscal_total"]) ??
      (res.cumulative_fiscal ? res.cumulative_fiscal.grand_total : null);
    const npvFisc = pickNumber(res, ["npv_fiscal_total"]);
    const cumCo2 = pickNumber(res, ["cumulative_co2e_mt"]);
    const horizon = res.horizon_years || yearly.length || 10;
    const discRate = isFiniteNum(res.discount_rate) ? res.discount_rate : state.lifecycleDiscountRate;

    dom.lifecycleHeadline.textContent = `${res.project_name || state.activeLifecycleId} — ${res.region_name || ""}`;
    dom.lifecycleSubline.textContent =
      res.description || `${horizon}-year capital buildout and operations trajectory discounted at ${(discRate * 100).toFixed(1)}%.`;
    dom.lifecycleBadgeHorizon.textContent = `${horizon} yrs`;
    dom.lifecycleBadgeDiscount.textContent = `${(discRate * 100).toFixed(1)}%`;
    dom.lifecycleBadgePhi.textContent = isFiniteNum(res.avg_crowding_out_phi)
      ? fmtPct(res.avg_crowding_out_phi, false, 1)
      : "Off";

    const kpis = [
      {
        label: "NPV Total Output",
        val: fmtCurrencyCompact(npvOut),
        sub: `Cumulative: ${fmtCurrencyCompact(cumOut)}${
          conNpvOut !== null ? ` · CGE NPV: ${fmtCurrencyCompact(conNpvOut)}` : ""
        }`,
        cls: "kpi-card-accent",
      },
      {
        label: "NPV Value Added (GDP)",
        val: fmtCurrencyCompact(npvVa),
        sub: `Cumulative GDP: ${fmtCurrencyCompact(cumVa)}`,
        cls: "",
      },
      {
        label: "Peak CapEx vs Permanent OpEx",
        val: `${fmtJobs(peakCapex)} → ${fmtJobs(permOpex)}`,
        sub: "Peak temp construction jobs → steady-state permanent jobs",
        cls: "is-ochre",
      },
      {
        label: "Total 10-Yr Job-Years",
        val: fmtJobs(totalJobYears),
        sub:
          conJobYrs !== null
            ? `CGE-Lite Constrained: ${fmtJobs(conJobYrs)} job-years`
            : "Cumulative employment-years across horizon",
        cls: "",
      },
      {
        label: "NPV Fiscal Tax Revenue",
        val: fmtCurrencyCompact(npvFisc),
        sub: `Cumulative 10-yr Tax: ${fmtCurrencyCompact(cumFisc)}`,
        cls: "is-positive",
      },
      {
        label: "10-Year CO₂e Footprint",
        val: `${fmtInt(cumCo2)} mt`,
        sub: "Cumulative Scope 1 + Scope 2/3 (EPA USEEIO)",
        cls: "",
      },
    ];

    dom.lifecycleKpiGrid.innerHTML = kpis
      .map(
        (k) => `
        <article class="kpi-card ${k.cls}">
          <div class="kpi-label">${escapeHtml(k.label)}</div>
          <div class="kpi-value mono">${escapeHtml(k.val)}</div>
          <div class="kpi-sub">${escapeHtml(k.sub)}</div>
        </article>`
      )
      .join("");

    renderLifecycleCharts(yearly);

    dom.lifecycleYearTableBody.innerHTML = yearly.length
      ? yearly
          .map((y) => {
            const pTypes = Array.isArray(y.phase_types) ? y.phase_types : [];
            const pNames = Array.isArray(y.active_phases) ? y.active_phases : pTypes;
            const badges = pNames
              .map((nm, i) => {
                const isCap = String(pTypes[i] || nm).toLowerCase().includes("capex") || String(nm).toLowerCase().includes("construct");
                return `<span class="phase-badge ${isCap ? "is-capex" : ""}">${escapeHtml(nm)}</span>`;
              })
              .join("");
            const tOut = y.total ? y.total.output : 0;
            const cOut = y.constrained_total ? y.constrained_total.output : null;
            const fisc = y.fiscal ? y.fiscal.grand_total : 0;
            const co2 = y.environment ? y.environment.total_co2e_mt : null;
            return `
              <tr>
                <td class="mono"><strong>Year ${y.year}</strong></td>
                <td>${badges || "—"}</td>
                <td class="num">${escapeHtml(fmtCurrencyCompact(tOut))}</td>
                <td class="num">${escapeHtml(fmtCurrencyCompact(y.discounted_output))}</td>
                <td class="num">${cOut !== null ? escapeHtml(fmtCurrencyCompact(cOut)) : "—"}</td>
                <td class="num">${escapeHtml(fmtJobs(y.temporary_jobs))}</td>
                <td class="num">${escapeHtml(fmtJobs(y.permanent_jobs))}</td>
                <td class="num">${escapeHtml(fmtCurrencyCompact(fisc))}</td>
                <td class="num">${co2 !== null ? escapeHtml(fmtInt(co2)) : "—"}</td>
              </tr>`;
          })
          .join("")
      : `<tr><td colspan="9" class="empty-cell">No yearly records returned.</td></tr>`;
  }

  function renderLifecycleCharts(yearly) {
    if (!yearly.length) return;
    const years = yearly.map((y) => `Yr ${y.year}`);
    const nomOutM = yearly.map((y) => ((y.total && y.total.output) || 0) / 1e6);
    const pvOutM = yearly.map((y) => (y.discounted_output || 0) / 1e6);
    const hasCon = yearly.some((y) => y.constrained_total && isFiniteNum(y.constrained_total.output));
    const conOutM = yearly.map((y) => ((y.constrained_total && y.constrained_total.output) || 0) / 1e6);

    const tempJobs = yearly.map((y) => y.temporary_jobs || 0);
    const permJobs = yearly.map((y) => y.permanent_jobs || 0);
    const conJobs = yearly.map((y) => (y.constrained_total && y.constrained_total.employment) || 0);

    if (!window.Plotly) {
      const maxO = Math.max(...nomOutM, 1);
      renderFallbackStackedBars(
        dom.lifecycleOutputChart,
        yearly.map((y, i) => ({
          label: `Year ${y.year}`,
          totalText: `$${nomOutM[i].toFixed(1)}M`,
          maxTotal: maxO,
          segments: [{ value: nomOutM[i], color: COLORS.direct }],
        }))
      );
      const maxJ = Math.max(...yearly.map((y) => (y.temporary_jobs || 0) + (y.permanent_jobs || 0)), 1);
      renderFallbackStackedBars(
        dom.lifecycleJobsChart,
        yearly.map((y, i) => ({
          label: `Year ${y.year}`,
          totalText: `${fmtJobs(tempJobs[i] + permJobs[i])} jobs`,
          maxTotal: maxJ,
          segments: [
            { value: tempJobs[i], color: COLORS.indirect },
            { value: permJobs[i], color: COLORS.direct },
          ],
        }))
      );
      return;
    }

    // 1. Annual Output Trajectory Chart
    const outTraces = [
      {
        name: "Unconstrained Output",
        type: "bar",
        x: years,
        y: nomOutM,
        marker: { color: COLORS.direct },
        hovertemplate: "%{x}<br>Unconstrained: $%{y:,.2f}M<extra></extra>",
      },
      {
        name: "Discounted PV",
        type: "bar",
        x: years,
        y: pvOutM,
        marker: { color: "rgba(59, 91, 140, 0.55)" },
        hovertemplate: "%{x}<br>Discounted PV: $%{y:,.2f}M<extra></extra>",
      },
    ];
    if (hasCon) {
      outTraces.push({
        name: "CGE-Lite Constrained",
        type: "scatter",
        mode: "lines+markers",
        x: years,
        y: conOutM,
        line: { color: COLORS.negative, width: 2.5, dash: "dot" },
        marker: { size: 7, color: COLORS.negative },
        hovertemplate: "%{x}<br>CGE-Lite Constrained: $%{y:,.2f}M<extra></extra>",
      });
    }

    plotSafe(
      dom.lifecycleOutputChart,
      outTraces,
      basePlotlyLayout({
        barmode: "group",
        height: 295,
        margin: { l: 54, r: 16, t: 14, b: 64 },
        yaxis: { title: "Annual Output ($M)", tickprefix: "$", ticksuffix: "M", gridcolor: COLORS.grid },
        legend: { orientation: "h", y: -0.26, x: 0 },
      })
    );

    // 2. Annual Jobs Trajectory Chart
    const jobsTraces = [
      {
        name: "Temporary CapEx Jobs",
        type: "bar",
        x: years,
        y: tempJobs,
        marker: { color: COLORS.indirect },
        hovertemplate: "%{x}<br>Temp CapEx: %{y:,.0f} jobs<extra></extra>",
      },
      {
        name: "Permanent OpEx Jobs",
        type: "bar",
        x: years,
        y: permJobs,
        marker: { color: COLORS.direct },
        hovertemplate: "%{x}<br>Permanent OpEx: %{y:,.0f} jobs<extra></extra>",
      },
    ];
    if (hasCon) {
      jobsTraces.push({
        name: "CGE-Lite Constrained Jobs",
        type: "scatter",
        mode: "lines+markers",
        x: years,
        y: conJobs,
        line: { color: COLORS.negative, width: 2.5 },
        marker: { size: 7, color: COLORS.negative },
        hovertemplate: "%{x}<br>CGE-Lite Net: %{y:,.0f} jobs<extra></extra>",
      });
    }

    plotSafe(
      dom.lifecycleJobsChart,
      jobsTraces,
      basePlotlyLayout({
        barmode: "stack",
        height: 295,
        margin: { l: 54, r: 16, t: 14, b: 64 },
        yaxis: { title: "Annual Jobs", gridcolor: COLORS.grid },
        legend: { orientation: "h", y: -0.26, x: 0 },
      })
    );
  }

  /* --------------------------------------------------------------------------
     TAB 4 · INDUSTRY CONTRIBUTION (HYPOTHETICAL EXTRACTION METHOD / HEM)
     -------------------------------------------------------------------------- */
  function syncContributionSummaryPills() {
    if (!dom.contribRegionSummary) return;
    const regNames = state.selectedFips.map(shortCountyName).join(", ");
    dom.contribRegionSummary.textContent = `${regNames} (${state.selectedFips.join(", ")})`;
    const sec = state.sectorMap.get(state.selectedSectorCode);
    dom.contribSectorSummary.textContent = `${state.selectedSectorCode} · ${sec ? sec.name : "BEA 402 Sector"}`;
    dom.contribRpcSummary.textContent = RPC_LABELS[state.rpcMethod] || state.rpcMethod;
  }

  async function runContributionAnalysis() {
    if (state.isContributionRunning) return;
    state.isContributionRunning = true;
    state.contributionLoaded = true;
    dom.runContributionBtn.disabled = true;
    dom.contribSpinner.hidden = false;
    dom.contribBtnLabel.textContent = "Solving HEM…";
    dom.contribErrorBanner.hidden = true;
    syncContributionSummaryPills();

    try {
      const res = await apiJson("/api/v1/contribution", {
        method: "POST",
        body: JSON.stringify({
          fips: [...state.selectedFips],
          sector_codes: [state.selectedSectorCode],
          rpc_method: state.rpcMethod,
        }),
      });
      state.lastContributionResult = res;
      dom.contribExportJsonBtn.disabled = false;
      renderContributionResult(res);
    } catch (err) {
      dom.contribErrorMessage.textContent = err.message || "Failed to execute /api/v1/contribution.";
      dom.contribErrorBanner.hidden = false;
    } finally {
      state.isContributionRunning = false;
      dom.runContributionBtn.disabled = false;
      dom.contribSpinner.hidden = true;
      dom.contribBtnLabel.textContent = "Run HEM Contribution";
    }
  }

  function renderContributionResult(res) {
    const total = res.total || {};
    const direct = res.direct || {};
    const indirect = res.indirect || {};
    const induced = res.induced || {};
    const fiscal = res.fiscal || {};
    const env = res.environment || null;
    const target = Array.isArray(res.target_sectors) && res.target_sectors[0] ? res.target_sectors[0] : null;

    dom.contribHeadline.textContent = `${res.region_name || state.selectedFips.join(", ")} — ${
      target ? `${target.code} ${target.name}` : state.selectedSectorCode
    }`;
    dom.contribSubline.textContent = `Hypothetical Extraction Method (HEM) via ${
      RPC_LABELS[res.rpc_method] || res.rpc_method
    } · Zero own-sector double-counting.`;

    dom.contribBadgeMult.textContent = fmtMult(res.contribution_output_multiplier);
    dom.contribBadgeOvercount.textContent = `−${fmtPct(res.naive_overcount_pct, true, 1)}`;

    const kpis = [
      {
        label: "Share of Region GDP",
        val: fmtPct(res.share_of_region_gdp_pct, true, 2),
        sub: `${fmtCurrencyCompact(total.value_added)} of ${fmtCurrencyCompact(res.region_total_gdp)} GDP`,
        cls: "kpi-card-accent",
      },
      {
        label: "Share of Region Jobs",
        val: fmtPct(res.share_of_region_employment_pct, true, 2),
        sub: `${fmtJobs(total.employment)} of ${fmtInt(res.region_total_employment)} jobs`,
        cls: "",
      },
      {
        label: "Share of Region Output",
        val: fmtPct(res.share_of_region_output_pct, true, 2),
        sub: `${fmtCurrencyCompact(total.output)} total HEM output`,
        cls: "",
      },
      {
        label: "Backward vs Forward Linkages",
        val: fmtCurrencyCompact(res.backward_linkage_usd),
        sub: `Upstream backward · Downstream forward: ${fmtCurrencyCompact(res.forward_linkage_usd)}`,
        cls: "",
      },
      {
        label: "Naive Overcount Prevented",
        val: fmtPct(res.naive_overcount_pct, true, 1),
        sub: `Naive: ${fmtCurrencyCompact(res.naive_total_output_usd)} vs HEM: ${fmtCurrencyCompact(total.output)}`,
        cls: "is-ochre",
      },
      {
        label: "Fiscal & CO₂e Footprint",
        val: fmtCurrencyCompact(fiscal.grand_total),
        sub: env ? `EPA CO₂e: ${fmtInt(env.total_co2e_mt)} metric tons` : "Federal + State + Local tax",
        cls: "is-positive",
      },
    ];

    dom.contribKpiGrid.innerHTML = kpis
      .map(
        (k) => `
        <article class="kpi-card ${k.cls}">
          <div class="kpi-label">${escapeHtml(k.label)}</div>
          <div class="kpi-value mono">${escapeHtml(k.val)}</div>
          <div class="kpi-sub">${escapeHtml(k.sub)}</div>
        </article>`
      )
      .join("");

    const overPct = isFiniteNum(res.naive_overcount_pct) ? res.naive_overcount_pct : 0;
    dom.contribOvercountCallout.innerHTML = `<strong>Zero Double-Counting Audit:</strong> Multiplying existing sector output by a standard Type SAM multiplier would overstate this industry's contribution by <strong>+${overPct.toFixed(
      1
    )}%</strong> (${fmtCurrencyCompact(res.naive_total_output_usd)} naive vs. ${fmtCurrencyCompact(
      total.output
    )} exact HEM). Backward supply-chain linkage is <strong>${fmtCurrencyCompact(
      res.backward_linkage_usd
    )}</strong>; forward downstream sales linkage is <strong>${fmtCurrencyCompact(
      res.forward_linkage_usd
    )}</strong>.`;

    const rows = [
      { label: "Direct Sector Footprint", swatch: "swatch-direct", data: direct },
      { label: "Indirect Backward Linkage", swatch: "swatch-indirect", data: indirect },
      { label: "Induced Household Spending", swatch: "swatch-induced", data: induced },
      { label: "Total HEM Contribution", swatch: null, data: total, isTotal: true },
    ];

    dom.contribDecompBody.innerHTML = rows
      .map((r) => {
        const d = r.data || {};
        const lbl = r.swatch
          ? `<span class="effect-label"><i class="swatch ${r.swatch}"></i>${escapeHtml(r.label)}</span>`
          : `<strong>${escapeHtml(r.label)}</strong>`;
        return `
          <tr class="${r.isTotal ? "row-total" : ""}">
            <td>${lbl}</td>
            <td class="num">${escapeHtml(fmtCurrencyCompact(d.output))}</td>
            <td class="num">${escapeHtml(fmtJobs(d.employment))}</td>
            <td class="num">${escapeHtml(fmtCurrencyCompact(d.labor_income))}</td>
            <td class="num">${escapeHtml(fmtCurrencyCompact(d.value_added))}</td>
          </tr>`;
      })
      .join("");

    renderContributionChart(res);

    const supported = Array.isArray(res.top_supported_sectors) ? res.top_supported_sectors.slice(0, 15) : [];
    dom.contribSupportedBody.innerHTML = supported.length
      ? supported
          .map(
            (s) => `
          <tr>
            <td><span class="sector-code-pill">${escapeHtml(s.code)}</span></td>
            <td>${escapeHtml(truncateLabel(s.name, 38))}</td>
            <td class="num">${fmtPct(s.rpc, false, 1)}</td>
            <td class="num">${escapeHtml(fmtCurrencyCompact(s.total_output))}</td>
            <td class="num">${escapeHtml(fmtJobs(s.total_employment))}</td>
            <td class="num">${escapeHtml(fmtCurrencyCompact(s.total_value_added))}</td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="6" class="empty-cell">No supported non-target sectors returned.</td></tr>`;

    dom.contribSatelliteStrip.innerHTML = `
      <div class="env-metric">
        <span class="env-metric-label">Total Fiscal Contribution (${escapeHtml(fiscal.state_abbr || "US")})</span>
        <span class="env-metric-val mono">${escapeHtml(fmtCurrencyCompact(fiscal.grand_total))}</span>
        <span class="env-metric-unit">Fed ${escapeHtml(fmtCurrencyCompact(fiscal.federal_total))} · State ${escapeHtml(fmtCurrencyCompact(fiscal.state_total))} · Local ${escapeHtml(fmtCurrencyCompact(fiscal.local_total))}</span>
      </div>
      <div class="env-metric">
        <span class="env-metric-label">EPA USEEIO Carbon Footprint</span>
        <span class="env-metric-val mono">${env ? `${fmtInt(env.total_co2e_mt)} mt` : "—"}</span>
        <span class="env-metric-unit">${env ? `Direct ${fmtInt(env.direct_co2e_mt)} mt · Upstream ${fmtInt(env.upstream_co2e_mt)} mt` : "EPA GHG v1.3.0"}</span>
      </div>`;
  }

  function renderContributionChart(res) {
    const hemOutM = ((res.total && res.total.output) || 0) / 1e6;
    const naiveOutM = (res.naive_total_output_usd || hemOutM * 1e6) / 1e6;
    const backM = (res.backward_linkage_usd || 0) / 1e6;
    const fwdM = (res.forward_linkage_usd || 0) / 1e6;

    if (!window.Plotly) {
      const maxV = Math.max(naiveOutM, hemOutM, backM, fwdM, 1);
      renderFallbackStackedBars(dom.contribChart, [
        { label: "Exact HEM Contribution", totalText: `$${hemOutM.toFixed(1)}M`, maxTotal: maxV, segments: [{ value: hemOutM, color: COLORS.direct }] },
        { label: "Naive Overcounted Estimate", totalText: `$${naiveOutM.toFixed(1)}M`, maxTotal: maxV, segments: [{ value: naiveOutM, color: COLORS.negative }] },
        { label: "Backward Linkage", totalText: `$${backM.toFixed(1)}M`, maxTotal: maxV, segments: [{ value: backM, color: COLORS.indirect }] },
        { label: "Forward Linkage", totalText: `$${fwdM.toFixed(1)}M`, maxTotal: maxV, segments: [{ value: fwdM, color: COLORS.commute }] },
      ]);
      return;
    }

    const traces = [
      {
        type: "bar",
        x: ["Exact HEM", "Naive (Overcount)", "Backward Linkage", "Forward Linkage"],
        y: [hemOutM, naiveOutM, backM, fwdM],
        marker: { color: [COLORS.direct, COLORS.negative, COLORS.indirect, COLORS.commute] },
        text: [hemOutM, naiveOutM, backM, fwdM].map((v) => fmtCurrencyCompact(v * 1e6)),
        textposition: "outside",
        hovertemplate: "<b>%{x}</b><br>$%{y:,.2f}M<extra></extra>",
      },
    ];

    const yMax = Math.max(hemOutM, naiveOutM, backM, fwdM, 1) * 1.2;
    plotSafe(
      dom.contribChart,
      traces,
      basePlotlyLayout({
        height: 265,
        margin: { l: 54, r: 16, t: 18, b: 44 },
        showlegend: false,
        yaxis: { title: "Output ($M)", tickprefix: "$", ticksuffix: "M", range: [0, yMax], gridcolor: COLORS.grid },
      })
    );
  }

  /* --------------------------------------------------------------------------
     "Use in AI / Code" Export Modal (Python SDK | CLI | cURL | MCP)
     -------------------------------------------------------------------------- */
  function openCodeModal(context) {
    state.codeModalContext = context || state.activeStudioTab || "single";
    dom.copyCodeStatus.textContent = "";
    dom.codeExportModal.hidden = false;
    renderCodeModalSnippet();
    dom.closeCodeModalBtn.focus();
  }

  function closeCodeModal() {
    dom.codeExportModal.hidden = true;
  }

  function renderCodeModalSnippet() {
    for (const tab of dom.codeModalTabs.querySelectorAll("[data-code-tab]")) {
      const active = tab.dataset.codeTab === state.activeCodeTab;
      tab.classList.toggle("is-active", active);
      tab.setAttribute("aria-selected", String(active));
    }

    const ctx = state.codeModalContext;
    const snippets = generateCodeSnippets(ctx);
    dom.codeModalSubtitle.textContent = snippets.subtitle;
    dom.codeModalContent.textContent = snippets[state.activeCodeTab] || "";
  }

  function generateCodeSnippets(ctx) {
    const origin = window.location.origin && window.location.origin.startsWith("http")
      ? window.location.origin
      : "http://127.0.0.1:8090";

    if (ctx === "scenarios") {
      const sid = state.activeCompositeId || "ai_datacenter_capex";
      const fipsOverride = resolveRegionOverrideValue(dom.scenarioRegionOverride.value);
      const bodyObj = {
        ...(fipsOverride ? { fips: fipsOverride } : {}),
        ...(state.rpcMethod && state.rpcMethod !== "gravity" ? { rpc_method: state.rpcMethod } : {}),
      };
      const pyArgs = [`"${sid}"`];
      if (fipsOverride) pyArgs.push(`fips=${JSON.stringify(fipsOverride)}`);
      if (state.rpcMethod && state.rpcMethod !== "gravity") pyArgs.push(`rpc="${state.rpcMethod}"`);
      return {
        subtitle: `AI-Era Signed Composite Scenario · ${sid}`,
        python: `from opensam import OpenSAM\n\nsam = OpenSAM()\nres = sam.scenario(${pyArgs.join(", ")})\nprint(f"Net Output: ${"${res.total.output:,.0f}"}")\nprint(f"Net Jobs:   {res.total.employment:,.1f}")\nprint(f"Net Tax:    ${"${res.fiscal.grand_total:,.0f}"}")`,
        cli: `# Run via OpenSAM Python API / HTTP server:\ncurl -s -X POST "${origin}/api/v1/scenarios/${sid}" \\\n  -H "Content-Type: application/json" \\\n  -d '${JSON.stringify(bodyObj)}' | jq '{scenario: .scenario_name, net_output: .total.output, net_jobs: .total.employment}'`,
        curl: `curl -X POST "${origin}/api/v1/scenarios/${sid}" \\\n  -H "Content-Type: application/json" \\\n  -d '${JSON.stringify(bodyObj, null, 2)}'`,
        mcp: JSON.stringify(
          {
            jsonrpc: "2.0",
            id: 1,
            method: "tools/call",
            params: {
              name: "run_composite_scenario",
              arguments: {
                preset_id: sid,
                ...(fipsOverride ? { fips_override: fipsOverride } : {}),
                ...(state.rpcMethod && state.rpcMethod !== "gravity"
                  ? { rpc_method_override: state.rpcMethod }
                  : {}),
              },
            },
          },
          null,
          2
        ),
      };
    }

    if (ctx === "lifecycle") {
      const payload = buildLifecyclePayload();
      const fipsArg = payload.fips ? `,\n    fips=${JSON.stringify(payload.fips)}` : "";
      const lcCliParts = [
        `opensam lifecycle`,
        `--preset ${payload.preset_id}`,
        ...(payload.fips ? [`--fips ${payload.fips.join(",")}`] : []),
        `--rpc ${payload.rpc_method}`,
        `--discount-rate ${payload.discount_rate}`,
        payload.apply_crowding_out
          ? `--crowding-out --unemployment ${payload.unemployment_rate}`
          : `--no-crowding-out`,
      ];
      return {
        subtitle: `10-Year Project Lifecycle (NPV) · ${payload.preset_id}`,
        python: `from opensam import OpenSAM\n\nsam = OpenSAM()\nres = sam.lifecycle(\n    "${payload.preset_id}",\n    apply_crowding_out=${payload.apply_crowding_out ? "True" : "False"},\n    discount_rate=${payload.discount_rate},\n    unemployment_rate=${payload.unemployment_rate},\n    rpc_method="${payload.rpc_method}"${fipsArg}\n)\nprint(f"NPV Output:  ${"${res.npv_output:,.0f}"}")\nprint(f"NPV Tax:     ${"${res.npv_fiscal_total:,.0f}"}")\nprint(f"Job-Years:   {res.cumulative_job_years:,.0f}")`,
        cli: lcCliParts.join(" \\\n  "),
        curl: `curl -X POST "${origin}/api/v1/lifecycle" \\\n  -H "Content-Type: application/json" \\\n  -d '${JSON.stringify(payload, null, 2)}'`,
        mcp: JSON.stringify(
          {
            jsonrpc: "2.0",
            id: 1,
            method: "tools/call",
            params: {
              name: "run_lifecycle_scenario",
              arguments: payload,
            },
          },
          null,
          2
        ),
      };
    }

    if (ctx === "contribution") {
      const payload = {
        fips: [...state.selectedFips],
        sector_codes: [state.selectedSectorCode],
        rpc_method: state.rpcMethod,
      };
      const contribCliParts = [
        `opensam contribution`,
        `--fips ${payload.fips.join(",")}`,
        `--sectors ${payload.sector_codes.join(",")}`,
        `--rpc ${payload.rpc_method}`,
      ];
      return {
        subtitle: `Industry Contribution (HEM) · ${state.selectedFips.join(", ")} · BEA ${state.selectedSectorCode}`,
        python: `from opensam import OpenSAM\n\nsam = OpenSAM()\nres = sam.contribution(\n    fips=${JSON.stringify(payload.fips)},\n    sectors=${JSON.stringify(payload.sector_codes)},\n    rpc_method="${payload.rpc_method}",\n)\nprint(f"Region GDP Share: {res.share_of_region_gdp_pct:.2f}%")\nprint(f"Naive Overcount Prevented: {res.naive_overcount_pct:.1f}%")`,
        cli: contribCliParts.join(" \\\n  "),
        curl: `curl -X POST "${origin}/api/v1/contribution" \\\n  -H "Content-Type: application/json" \\\n  -d '${JSON.stringify(payload, null, 2)}'`,
        mcp: JSON.stringify(
          {
            jsonrpc: "2.0",
            id: 1,
            method: "tools/call",
            params: {
              name: "run_industry_contribution",
              arguments: payload,
            },
          },
          null,
          2
        ),
      };
    }

    // Default: Single-Sector Shock
    const req = buildCurrentShockPayload();
    const shockKw =
      req.shock_type === "employment"
        ? `employment=${req.amount}`
        : req.shock_type === "labor_income"
        ? `labor_income=${req.amount}`
        : `output=${req.amount}`;
    const cliShockFlag =
      req.shock_type === "employment"
        ? `--employment ${req.amount}`
        : req.shock_type === "labor_income"
        ? `--labor-income ${req.amount}`
        : `--output ${req.amount}`;

    const pyLines = [
      `from opensam import OpenSAM`,
      ``,
      `sam = OpenSAM()`,
      `res = sam.shock(`,
      `    ${JSON.stringify(req.fips)},`,
      `    sector="${req.sector_code}",`,
      `    ${shockKw},`,
      `    rpc="${req.rpc_method}",`,
      ...(req.price_basis === "purchaser"
        ? [`    price_basis="purchaser",`, `    demand_channel="${req.demand_channel}",`]
        : []),
      ...(req.apply_crowding_out
        ? [`    crowding_out=True,`, `    unemployment_rate=${req.unemployment_rate},`]
        : []),
      ...(req.include_mrio && req.mrio_fips.length ? [`    mrio=${JSON.stringify(req.mrio_fips)},`] : []),
      ...(req.include_uncertainty ? [`    uncertainty=True,`, `    mc_draws=${req.mc_draws},`] : []),
      `)`,
      `print(f"Total Output: ${"${res.total.output:,.0f}"} (SAM {res.type_sam_output_multiplier:.2f}x)")`,
      `print(f"Total Jobs:   {res.total.employment:,.1f}")`,
    ];

    const cliParts = [
      `opensam shock`,
      `--fips ${req.fips.join(",")}`,
      `--sector ${req.sector_code}`,
      cliShockFlag,
      `--rpc ${req.rpc_method}`,
    ];
    if (req.price_basis === "purchaser") {
      cliParts.push(`--price-basis purchaser --demand-channel ${req.demand_channel}`);
    }
    if (req.apply_crowding_out) {
      cliParts.push(`--crowding-out --unemployment ${req.unemployment_rate}`);
    }
    if (req.include_mrio && req.mrio_fips.length) {
      cliParts.push(`--mrio ${req.mrio_fips.join(",")}`);
    }
    if (req.include_uncertainty) {
      cliParts.push(`--uq --mc-draws ${req.mc_draws}`);
    }

    return {
      subtitle: `Single-Sector Impact · ${req.fips.join(", ")} · BEA ${req.sector_code}`,
      python: pyLines.join("\n"),
      cli: cliParts.join(" \\\n  "),
      curl: `curl -X POST "${origin}/api/v1/shock" \\\n  -H "Content-Type: application/json" \\\n  -d '${JSON.stringify(req, null, 2)}'`,
      mcp: JSON.stringify(
        {
          jsonrpc: "2.0",
          id: 1,
          method: "tools/call",
          params: {
            name: "run_economic_impact",
            arguments: req,
          },
        },
        null,
        2
      ),
    };
  }

  async function copyCodeModalSnippet() {
    const text = dom.codeModalContent.textContent || "";
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        ta.remove();
      }
      dom.copyCodeStatus.textContent = "Copied to clipboard!";
      setTimeout(() => {
        if (dom.copyCodeStatus.textContent === "Copied to clipboard!") {
          dom.copyCodeStatus.textContent = "";
        }
      }, 2200);
    } catch {
      dom.copyCodeStatus.textContent = "Select snippet manually to copy.";
    }
  }

  /* --------------------------------------------------------------------------
     Plotly & Offline Fallback Helpers
     -------------------------------------------------------------------------- */
  function basePlotlyLayout(overrides = {}) {
    return {
      paper_bgcolor: "rgba(0,0,0,0)",
      plot_bgcolor: "rgba(0,0,0,0)",
      font: {
        family: "Inter, -apple-system, BlinkMacSystemFont, sans-serif",
        size: 12,
        color: COLORS.ink,
      },
      hoverlabel: {
        bgcolor: "#14212B",
        bordercolor: "#14212B",
        font: { family: "JetBrains Mono, monospace", size: 11.5, color: "#FFFFFF" },
      },
      ...overrides,
    };
  }

  function plotSafe(el, traces, layout) {
    try {
      window.Plotly.react(el, traces, layout, {
        responsive: true,
        displayModeBar: false,
      });
      el.dataset.plotlyRendered = "1";
    } catch {
      el.dataset.plotlyRendered = "0";
      el.innerHTML = `<p class="empty-note">Chart rendering unavailable in this environment.</p>`;
    }
  }

  function renderFallbackStackedBars(el, rows) {
    el.dataset.plotlyRendered = "0";
    el.innerHTML = `
      <div class="fallback-chart">
        ${rows
          .map((r) => {
            const sum = r.segments.reduce((acc, s) => acc + Math.max(0, s.value || 0), 0);
            const denom = r.maxTotal || sum || 1;
            const segs = r.segments
              .map((s) => {
                const w = Math.max(0, ((s.value || 0) / denom) * 100);
                return `<div class="fallback-seg" style="width:${w.toFixed(1)}%;background:${s.color};"></div>`;
              })
              .join("");
            return `
              <div class="fallback-row">
                <div class="fallback-row-head">
                  <span class="fallback-label">${escapeHtml(r.label)}</span>
                  <span class="fallback-val">${escapeHtml(r.totalText)}</span>
                </div>
                <div class="fallback-track">${segs}</div>
              </div>`;
          })
          .join("")}
      </div>`;
  }

  /* --------------------------------------------------------------------------
     Export Generators (Structured JSON & Executive Markdown Report)
     -------------------------------------------------------------------------- */
  function triggerDownload(filename, content, mimeType) {
    const blob = new Blob([content], { type: mimeType });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function exportSlug() {
    const res = state.lastResult;
    const region = (res.region_fips || ["region"]).join("-");
    return `opensam_${region}_${res.sector_code}_${res.rpc_method}`;
  }

  function exportCurrentJson() {
    if (!state.lastResult) return;
    triggerDownload(`${exportSlug()}.json`, JSON.stringify(state.lastResult, null, 2), "application/json");
  }

  function exportCurrentMarkdown() {
    const r = state.lastResult;
    if (!r) return;

    const lines = [
      `# OpenSAM Economic Impact Report`,
      ``,
      `- **Region:** ${r.region_name} (\`${(r.region_fips || []).join(", ")}\`)`,
      `- **Industry:** BEA \`${r.sector_code}\` — ${r.sector_name}`,
      `- **Direct Shock:** ${
        r.shock_type === "employment" ? `${fmtJobs(r.input_amount)} jobs` : fmtCurrencyExact(r.input_amount)
      } (${SHOCK_TYPE_LABELS[r.shock_type] || r.shock_type})`,
      `- **Price Basis:** ${r.price_basis === "purchaser" ? "Purchaser Price (BEA Margined)" : "Producer Price"}`,
      `- **RPC Method:** ${RPC_LABELS[r.rpc_method] || r.rpc_method} (Sector RPC: ${fmtPct(r.sector_rpc)})`,
      `- **LODES8 Commuting Retention:** ${fmtPct(r.commuting_retention_rate)}`,
      ``,
      `## Executive Summary`,
      ``,
      `| Metric | Direct | Indirect | Induced | Total | Type SAM Multiplier |`,
      `|---|---:|---:|---:|---:|---:|`,
      `| Output | ${fmtCurrencyExact(r.direct.output)} | ${fmtCurrencyExact(r.indirect.output)} | ${fmtCurrencyExact(r.induced.output)} | **${fmtCurrencyExact(r.total.output)}** | ${fmtMult(r.type_sam_output_multiplier)} |`,
      `| Employment (Jobs) | ${fmtJobs(r.direct.employment)} | ${fmtJobs(r.indirect.employment)} | ${fmtJobs(r.induced.employment)} | **${fmtJobs(r.total.employment)}** | ${fmtMult(r.type_sam_employment_multiplier)} |`,
      `| Labor Income | ${fmtCurrencyExact(r.direct.labor_income)} | ${fmtCurrencyExact(r.indirect.labor_income)} | ${fmtCurrencyExact(r.induced.labor_income)} | **${fmtCurrencyExact(r.total.labor_income)}** | ${fmtMult(r.type_sam_labor_income_multiplier)} |`,
      `| Value Added (GDP) | ${fmtCurrencyExact(r.direct.value_added)} | ${fmtCurrencyExact(r.indirect.value_added)} | ${fmtCurrencyExact(r.induced.value_added)} | **${fmtCurrencyExact(r.total.value_added)}** | ${fmtMult(r.type_sam_va_multiplier)} |`,
      ``,
      `- **Type I Output Multiplier:** ${fmtMult(r.type_i_output_multiplier)}`,
    ];

    if (r.supply_constrained) {
      const sc = r.supply_constrained;
      lines.push(
        ``,
        `## CGE-Lite Supply-Constrained Bounds (${sc.labor_market_regime})`,
        ``,
        `- **Constrained Output:** ${fmtCurrencyExact(sc.constrained.output)} (Crowded Out: ${fmtCurrencyExact(sc.crowded_out.output)})`,
        `- **Constrained Employment:** ${fmtJobs(sc.constrained.employment)} jobs (Crowded Out: ${fmtJobs(sc.crowded_out_jobs)} jobs)`,
        `- **Crowding-Out Factor (φ):** ${fmtPct(sc.crowding_out_factor_phi)} · **Local Wage Pressure:** +${(sc.wage_pressure_bps || 0).toFixed(1)} bps`
      );
    }

    if (r.uncertainty) {
      lines.push(
        `- **Monte Carlo 90% CI (${r.uncertainty.n_draws} draws):** Type SAM \`[${r.uncertainty.type_sam_output_p05.toFixed(
          2
        )}x, ${r.uncertainty.type_sam_output_p95.toFixed(2)}x]\`, Total Output \`[${fmtCurrencyCompact(
          r.uncertainty.total_output_p05
        )}, ${fmtCurrencyCompact(r.uncertainty.total_output_p95)}]\`, Jobs \`[${fmtJobs(
          r.uncertainty.total_employment_p05
        )}, ${fmtJobs(r.uncertainty.total_employment_p95)}]\``
      );
    }

    if (r.fiscal) {
      lines.push(
        ``,
        `## Fiscal Tax Impact (${r.fiscal.state_abbr || "US"})`,
        ``,
        `- **Federal Total:** ${fmtCurrencyExact(r.fiscal.federal_total)}`,
        `- **State Total:** ${fmtCurrencyExact(r.fiscal.state_total)}`,
        `- **Local Total:** ${fmtCurrencyExact(r.fiscal.local_total)}`,
        `- **Grand Total Tax Revenue:** **${fmtCurrencyExact(r.fiscal.grand_total)}**`
      );
    }

    if (r.environment) {
      lines.push(
        ``,
        `## Carbon Footprint (EPA USEEIO)`,
        ``,
        `- **Scope 1 Direct:** ${fmtInt(r.environment.direct_co2e_mt)} metric tons CO2e`,
        `- **Scope 2/3 Upstream:** ${fmtInt(r.environment.upstream_co2e_mt)} metric tons CO2e`,
        `- **Total Footprint:** **${fmtInt(r.environment.total_co2e_mt)} metric tons CO2e** (${r.environment.intensity_kg_per_usd.toFixed(
          3
        )} kg CO2e/$)`
      );
    }

    if (Array.isArray(r.top_sectors) && r.top_sectors.length) {
      lines.push(
        ``,
        `## Top 15 Impacted Industries`,
        ``,
        `| Code | Industry | RPC | Total Output | Jobs | Value Added |`,
        `|---|---|---:|---:|---:|---:|`
      );
      for (const s of r.top_sectors.slice(0, 15)) {
        lines.push(
          `| \`${s.code}\` | ${s.name} | ${fmtPct(s.rpc)} | ${fmtCurrencyExact(s.total_output)} | ${fmtJobs(
            s.total_employment
          )} | ${fmtCurrencyExact(s.total_value_added)} |`
        );
      }
    }

    if (r.data_vintages && Object.keys(r.data_vintages).length) {
      lines.push(``, `## Data Vintages`, ``);
      for (const [k, v] of Object.entries(r.data_vintages)) {
        lines.push(`- **${k}:** ${v}`);
      }
    }

    triggerDownload(`${exportSlug()}.md`, `${lines.join("\n")}\n`, "text/markdown;charset=utf-8");
  }

  document.addEventListener("DOMContentLoaded", init);
})();
