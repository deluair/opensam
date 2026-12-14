/**
 * OpenSAM — Editorial Interactive Economic Impact Studio
 * Strict alignment with src/opensam/schemas.py and /api/v1/* endpoints.
 */

(function () {
  "use strict";

  /* --------------------------------------------------------------------------
     Constants & Curated Showcase Scenarios
     -------------------------------------------------------------------------- */
  const COLORS = {
    direct: "#0F5C6E",
    indirect: "#C87D1A",
    induced: "#B84A39",
    commute: "#3B5B8C",
    ink: "#14212B",
    secondary: "#4A5A67",
    muted: "#62727F",
    grid: "#EAE5DC",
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
      label: "Research Triangle Biotech $100M",
      fips: ["37183", "37063", "37135"],
      sector_code: "325412",
      shock_type: "output",
      amount: 100_000_000,
      rpc_method: "gravity",
      flq_delta: 0.25,
      include_mrio: false,
      mrio_fips: ["37101", "37037", "37069"],
      include_uncertainty: false,
      mc_draws: 80,
    },
    "wake-software": {
      label: "Wake Software +500 Jobs",
      fips: ["37183"],
      sector_code: "541511",
      shock_type: "employment",
      amount: 500,
      rpc_method: "gravity",
      flq_delta: 0.25,
      include_mrio: true,
      mrio_fips: ["37063", "37135", "37101", "37037"],
      include_uncertainty: true,
      mc_draws: 80,
    },
    "durham-hospital": {
      label: "Durham Hospital Expansion",
      fips: ["37063"],
      sector_code: "622000",
      shock_type: "output",
      amount: 75_000_000,
      rpc_method: "gravity",
      flq_delta: 0.25,
      include_mrio: true,
      mrio_fips: ["37183", "37135", "37037"],
      include_uncertainty: false,
      mc_draws: 80,
    },
    "nc-manufacturing": {
      label: "NC Statewide Manufacturing",
      fips: ["37000"],
      sector_code: "336112",
      shock_type: "output",
      amount: 250_000_000,
      rpc_method: "gravity",
      flq_delta: 0.25,
      include_mrio: false,
      mrio_fips: [],
      include_uncertainty: false,
      mc_draws: 80,
    },
  };

  // Neighboring county lookup for smart MRIO auto-population
  const COUNTY_NEIGHBORS = {
    "37183": ["37063", "37135", "37101", "37037", "37069", "37085"], // Wake
    "37063": ["37183", "37135", "37037", "37077", "37145"], // Durham
    "37135": ["37063", "37183", "37037", "37001", "37145"], // Orange
    "37119": ["37025", "37071", "37097", "37179", "37109"], // Mecklenburg
    "37081": ["37067", "37001", "37151", "37157", "37057"], // Guilford
    "37067": ["37081", "37057", "37059", "37169", "37197"], // Forsyth
    "37101": ["37183", "37085", "37195", "37191", "37127"], // Johnston
    "37037": ["37183", "37063", "37135", "37001", "37105"], // Chatham
    "37069": ["37183", "37127", "37181", "37077", "37185"], // Franklin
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
    health: null,
    presets: [],
    counties: [],
    countyMap: new Map(),
    sectors: [],
    sectorMap: new Map(),

    // Form specification
    selectedFips: ["37183", "37063", "37135"],
    selectedSectorCode: "325412",
    shockType: "output",
    amount: 100_000_000,
    rpcMethod: "gravity",
    flqDelta: 0.25,
    includeMrio: false,
    mrioFips: ["37101", "37037", "37069"],
    includeUncertainty: false,
    mcDraws: 80,

    // View & results state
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
  };

  /* --------------------------------------------------------------------------
     DOM References
     -------------------------------------------------------------------------- */
  const dom = {};

  function cacheDom() {
    const ids = [
      "healthVersionPill",
      "healthStatusPill",
      "healthStatusText",
      "vintageStrip",
      "headerPresets",
      "shockForm",
      "catalogMeta",
      "selectedRegionCount",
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
      "rpcMethodControl",
      "flqDeltaRow",
      "flqDeltaInput",
      "flqDeltaValue",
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
      "formAlert",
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

  function fmtCurrencyCompact(usd) {
    if (!isFiniteNum(usd)) return "—";
    const abs = Math.abs(usd);
    const sign = usd < 0 ? "-" : "";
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

  function fmtJobs(n) {
    if (!isFiniteNum(n)) return "—";
    const abs = Math.abs(n);
    return new Intl.NumberFormat("en-US", {
      maximumFractionDigits: abs >= 100 ? 0 : 1,
    }).format(n);
  }

  function fmtInt(n) {
    if (!isFiniteNum(n)) return "—";
    return new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 }).format(n);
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
    return getCountyName(fips).replace(/ County, NC$/i, "").replace(/, NC$/i, "");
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
      }

      if (sectorsRes.status === "fulfilled" && sectorsRes.value) {
        applySectors(sectorsRes.value);
      }

      // Apply initial showcase scenario and auto-run on page load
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
    const nCounties = health.n_counties || state.counties.length || 100;
    dom.catalogMeta.textContent = `${nSectors} sectors · ${nCounties} NC counties`;

    if (health.vintages && typeof health.vintages === "object") {
      const pills = formatCompactVintagePills(health.vintages);
      if (pills.length) {
        dom.vintageStrip.innerHTML = pills
          .map((p) => `<span class="vintage-pill">${escapeHtml(p)}</span>`)
          .join("");
      }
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
    const presets = Array.isArray(data.presets) ? data.presets : [];
    const countiesRaw = Array.isArray(data.counties) ? data.counties : [];

    state.presets = presets;
    state.counties = countiesRaw
      .map((c) => {
        const gdpM = isFiniteNum(c.gdp_2025_m)
          ? c.gdp_2025_m
          : isFiniteNum(c.gdp_2025_k)
          ? c.gdp_2025_k / 1000
          : isFiniteNum(c.gdp_2025_usd)
          ? c.gdp_2025_usd / 1e6
          : null;
        return {
          fips: String(c.fips),
          name: String(c.name || c.fips),
          gdp_2025_m: gdpM,
          population_2025: isFiniteNum(c.population_2025) ? c.population_2025 : null,
          lodes_commute_retention_rate: isFiniteNum(c.lodes_commute_retention_rate)
            ? c.lodes_commute_retention_rate
            : null,
        };
      })
      .sort((a, b) => {
        if (a.fips === "37000") return -1;
        if (b.fips === "37000") return 1;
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

    populateAuditCountySelect();
    renderSelectedCounties();
    renderMrioCounties();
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
  }

  /* --------------------------------------------------------------------------
     Event Wiring
     -------------------------------------------------------------------------- */
  function bindEvents() {
    // Header showcase presets
    dom.headerPresets.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-scenario]");
      if (!btn) return;
      applyScenario(btn.dataset.scenario, { autoRun: true });
    });

    // Region preset pills
    dom.regionPresetPills.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-region-preset]");
      if (!btn) return;
      const presetId = btn.dataset.regionPreset;
      const preset = state.presets.find((p) => p.id === presetId);
      if (preset && Array.isArray(preset.fips)) {
        setSelectedFips([...preset.fips]);
      } else if (presetId === "triangle") {
        setSelectedFips(["37183", "37063", "37135"]);
      } else if (presetId === "charlotte") {
        setSelectedFips(["37119"]);
      } else if (presetId === "nc") {
        setSelectedFips(["37000"]);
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

    // RPC method segmented grid
    dom.rpcMethodControl.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-rpc-method]");
      if (!btn) return;
      setRpcMethod(btn.dataset.rpcMethod);
      clearActiveHeaderScenario();
    });

    dom.flqDeltaInput.addEventListener("input", () => {
      const val = parseFloat(dom.flqDeltaInput.value);
      state.flqDelta = val;
      dom.flqDeltaValue.textContent = val.toFixed(2);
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
      if (fips !== "37000" && !state.selectedFips.includes(fips) && !state.mrioFips.includes(fips)) {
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
      if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
        e.preventDefault();
        runShockModel();
      } else if (e.key === "Escape") {
        closeAllDropdowns();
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

    // Retry button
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
        setTimeout(() => {
          try {
            window.Plotly.Plots.resize(dom.auditHouseholdsChart);
          } catch {
            // ignore resize errors on empty plot
          }
        }, 60);
      }
    });

    // Exports
    dom.exportJsonBtn.addEventListener("click", exportCurrentJson);
    dom.exportMdBtn.addEventListener("click", exportCurrentMarkdown);

    // Resize Plotly charts smoothly on viewport changes
    let resizeTimer = null;
    window.addEventListener("resize", () => {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => {
        if (!window.Plotly) return;
        const boxes = [
          dom.decompChart,
          dom.topSectorsChart,
          dom.rpcComparisonChart,
          dom.mrioChart,
          dom.envChart,
          dom.auditHouseholdsChart,
        ];
        for (const el of boxes) {
          if (el && el.dataset.plotlyRendered === "1") {
            try {
              window.Plotly.Plots.resize(el);
            } catch {
              // ignore
            }
          }
        }
      }, 160);
    });
  }

  /* --------------------------------------------------------------------------
     Control State Helpers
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

    setRpcMethod(sc.rpc_method);
    state.flqDelta = sc.flq_delta;
    dom.flqDeltaInput.value = String(sc.flq_delta);
    dom.flqDeltaValue.textContent = sc.flq_delta.toFixed(2);

    state.includeMrio = Boolean(sc.include_mrio);
    dom.mrioToggle.checked = state.includeMrio;
    dom.mrioPickerWrap.hidden = !state.includeMrio;
    state.mrioFips = [...(sc.mrio_fips || [])].filter((f) => !sc.fips.includes(f));
    renderMrioCounties();

    state.includeUncertainty = Boolean(sc.include_uncertainty);
    dom.uncertaintyToggle.checked = state.includeUncertainty;
    dom.mcOptionsWrap.hidden = !state.includeUncertainty;
    state.mcDraws = sc.mc_draws || 80;
    dom.mcDrawsSelect.value = String(state.mcDraws);

    clearFormAlert();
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
    const clean = [...new Set(fipsList.map(String))];
    state.selectedFips = clean.length ? clean : ["37183"];
    // Keep MRIO spillover targets disjoint from origin region
    state.mrioFips = state.mrioFips.filter((f) => !state.selectedFips.includes(f));
    if (state.includeMrio && state.mrioFips.length === 0 && !state.selectedFips.includes("37000")) {
      autoPopulateMrioNeighbors();
    }
    renderSelectedCounties();
    renderMrioCounties();
    syncRegionPresetHighlights();

    // Sync audit county selector to primary selected county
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
    if (fips === "37000") {
      setSelectedFips(["37000"]);
      return;
    }
    const next = state.selectedFips.filter((f) => f !== "37000");
    if (!next.includes(fips)) {
      next.push(fips);
    }
    setSelectedFips(next);
  }

  function syncRegionPresetHighlights() {
    const sig = [...state.selectedFips].sort().join(",");
    for (const btn of dom.regionPresetPills.querySelectorAll("[data-region-preset]")) {
      const pid = btn.dataset.regionPreset;
      const preset = state.presets.find((p) => p.id === pid);
      let target = [];
      if (preset && Array.isArray(preset.fips)) target = preset.fips;
      else if (pid === "triangle") target = ["37183", "37063", "37135"];
      else if (pid === "charlotte") target = ["37119"];
      else if (pid === "nc") target = ["37000"];
      btn.classList.toggle("is-active", [...target].sort().join(",") === sig);
    }
  }

  function autoPopulateMrioNeighbors() {
    if (state.selectedFips.includes("37000")) {
      state.mrioFips = [];
      renderMrioCounties();
      return;
    }
    const candidates = new Set();
    for (const f of state.selectedFips) {
      const list = COUNTY_NEIGHBORS[f];
      if (list) {
        for (const n of list) {
          if (!state.selectedFips.includes(n)) candidates.add(n);
        }
      }
    }
    // Fallback to top GDP NC counties not in origin region
    if (candidates.size === 0) {
      for (const c of state.counties) {
        if (c.fips !== "37000" && !state.selectedFips.includes(c.fips)) {
          candidates.add(c.fips);
          if (candidates.size >= 4) break;
        }
      }
    }
    state.mrioFips = [...candidates].slice(0, 5);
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
        ? state.selectedFips[0] === "37000"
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
    const matches = state.counties
      .filter((c) => !q || c.name.toLowerCase().includes(q) || c.fips.includes(q))
      .slice(0, 35);

    if (!matches.length) {
      dom.countyDropdown.innerHTML = `<div class="combo-empty">No matching NC counties found</div>`;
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
                <span class="combo-opt-code">${escapeHtml(c.fips)}</span>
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
          c.fips !== "37000" &&
          !state.selectedFips.includes(c.fips) &&
          (!q || c.name.toLowerCase().includes(q) || c.fips.includes(q))
      )
      .slice(0, 30);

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
                <span class="combo-opt-code">${escapeHtml(c.fips)}</span>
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

    // Strict ShockRequest schema payload (src/opensam/schemas.py)
    const requestBody = {
      fips: [...state.selectedFips],
      sector_code: state.selectedSectorCode,
      shock_type: state.shockType,
      amount: state.amount,
      rpc_method: state.rpcMethod,
      flq_delta: state.flqDelta,
      include_mrio: state.includeMrio && !state.selectedFips.includes("37000"),
      mrio_fips:
        state.includeMrio && !state.selectedFips.includes("37000")
          ? state.mrioFips.filter((f) => !state.selectedFips.includes(f))
          : [],
      include_uncertainty: state.includeUncertainty,
      mc_draws: state.mcDraws,
      include_paths: true,
      include_environment: true,
    };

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

      // Ensure audit drawer is populated for the primary selected county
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
     Master Results Renderer
     -------------------------------------------------------------------------- */
  function renderAllResults(res, latencyMs) {
    renderScenarioBanner(res, latencyMs);
    renderKpiRow(res);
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

    dom.scenarioHeadline.textContent = `${res.region_name} — ${shockDesc}`;
    dom.scenarioSubline.textContent = `BEA ${res.sector_code} · ${res.sector_name} · Regionalized via ${
      RPC_LABELS[res.rpc_method] || res.rpc_method
    }`;

    dom.badgeSectorRpc.textContent = fmtPct(res.sector_rpc, false, 1);
    dom.badgeCommuteRetention.textContent = fmtPct(res.commuting_retention_rate, false, 1);
    dom.badgeLatency.textContent = isFiniteNum(latencyMs) ? `${latencyMs} ms` : "—";
  }

  function renderKpiRow(res) {
    const total = res.total || {};
    const direct = res.direct || {};
    const indirect = res.indirect || {};
    const induced = res.induced || {};

    // 1. Total Output
    dom.kpiTotalOutput.textContent = fmtCurrencyCompact(total.output);
    const spinoffOut = (indirect.output || 0) + (induced.output || 0);
    dom.kpiTotalOutputSub.textContent = `${fmtCurrencyCompact(direct.output)} direct + ${fmtCurrencyCompact(spinoffOut)} ripple`;

    // 2. Total Jobs
    dom.kpiTotalJobs.textContent = fmtJobs(total.employment);
    const spinoffJobs = (indirect.employment || 0) + (induced.employment || 0);
    dom.kpiTotalJobsSub.textContent = `${fmtJobs(direct.employment)} direct + ${fmtJobs(spinoffJobs)} indirect/induced`;

    // 3. Labor Income
    dom.kpiTotalLabor.textContent = fmtCurrencyCompact(total.labor_income);
    const avgWage = total.employment > 0 ? total.labor_income / total.employment : null;
    dom.kpiTotalLaborSub.textContent = isFiniteNum(avgWage)
      ? `${fmtCurrencyExact(avgWage)} avg. labor income / job`
      : `Type SAM mult: ${fmtMult(res.type_sam_labor_income_multiplier)}`;

    // 4. Value Added (GDP)
    dom.kpiTotalVa.textContent = fmtCurrencyCompact(total.value_added);
    const vaShare = total.output > 0 ? total.value_added / total.output : null;
    dom.kpiTotalVaSub.textContent = `${fmtPct(vaShare)} of total output · SAM ${fmtMult(res.type_sam_va_multiplier)}`;

    // 5. Type SAM Output Multiplier (+ Type I & optional 90% CI badge)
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

    // 6. Fiscal Tax Impact
    const fiscal = res.fiscal || {};
    dom.kpiTotalFiscal.textContent = fmtCurrencyCompact(fiscal.grand_total);
    dom.kpiTotalFiscalSub.textContent = `Fed ${fmtCurrencyCompact(fiscal.federal_total)} · State ${fmtCurrencyCompact(
      fiscal.state_total
    )} · Local ${fmtCurrencyCompact(fiscal.local_total)}`;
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
     03 · Top 15 Impacted Industries (Chart + Sortable Table)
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

    // Reverse so largest sector appears at top of horizontal bar chart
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
      yaxis: {
        tickfont: { size: 11 },
      },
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

  /* --------------------------------------------------------------------------
     03b · RPC Methodology Sensitivity + Monte Carlo Uncertainty
     -------------------------------------------------------------------------- */
  function renderRpcSensitivity(res) {
    const items = Array.isArray(res.rpc_comparison) ? res.rpc_comparison : [];
    if (!items.length) {
      dom.rpcComparisonChart.innerHTML = `<p class="empty-note">RPC comparison unavailable for this run.</p>`;
      dom.rpcTableBody.innerHTML = `<tr><td colspan="5" class="empty-cell">No comparison records.</td></tr>`;
      return;
    }

    // Editorial overstatement callout comparing SLQ vs Gravity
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
              color: COLORS.ochre,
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
        marker: { color: COLORS.ochre },
        text: items.map((r) => `${r.type_sam_output_multiplier.toFixed(2)}x`),
        textposition: "outside",
        hovertemplate: "%{x} Type SAM: %{y:.3f}x<extra></extra>",
      },
    ];

    const yMax = Math.max(...items.map((r) => r.type_sam_output_multiplier || 1.5)) * 1.18;
    const layout = basePlotlyLayout({
      barmode: "group",
      height: 270,
      margin: { l: 44, r: 12, t: 18, b: 48 },
      yaxis: {
        title: "Output Multiplier",
        range: [0, Math.max(yMax, 1.5)],
        gridcolor: COLORS.grid,
      },
      legend: { orientation: "h", y: -0.25, x: 0 },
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
     04 · MRIO Multi-Regional Spillover & Commuting Retention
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
    const isStatewide = (res.region_fips || []).includes("37000");

    if (!spillovers.length) {
      dom.mrioActiveContent.hidden = true;
      dom.quickEnableMrioBtn.hidden = isStatewide;
      dom.mrioStatusNote.innerHTML = isStatewide
        ? `Statewide North Carolina retains <strong>${pct.toFixed(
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

    // Render Plotly bar chart for spillover counties (excluding origin if huge, or showing spillover breakdown clearly)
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

    const xNames = chartCounties.map((c) => c.name.replace(/ County, NC$/i, "").replace(/, NC$/i, ""));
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
      margin: { l: 54, r: 16, t: 14, b: 56 },
      yaxis: {
        title: "Spillover Output ($M)",
        tickprefix: "$",
        ticksuffix: "M",
        gridcolor: COLORS.grid,
      },
      legend: { orientation: "h", y: -0.28, x: 0 },
    });

    plotSafe(dom.mrioChart, traces, layout);
  }

  /* --------------------------------------------------------------------------
     05 · Structural Path Analysis (SPA) Supply-Chain Tree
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
    dom.fiscalStateBadge.textContent = fiscal.state_abbr || "NC";
    dom.fiscalGrandTotal.textContent = fmtCurrencyCompact(fiscal.grand_total);

    const grand = fiscal.grand_total > 0 ? fiscal.grand_total : 1;
    const fedPct = ((fiscal.federal_total || 0) / grand) * 100;
    const stPct = ((fiscal.state_total || 0) / grand) * 100;
    const locPct = ((fiscal.local_total || 0) / grand) * 100;

    dom.fiscalSplitBar.innerHTML = `
      <div class="fiscal-bar-seg" style="width:${fedPct.toFixed(1)}%;background:${COLORS.direct};" title="Federal ${fedPct.toFixed(1)}%"></div>
      <div class="fiscal-bar-seg" style="width:${stPct.toFixed(1)}%;background:${COLORS.ochre};" title="State ${stPct.toFixed(1)}%"></div>
      <div class="fiscal-bar-seg" style="width:${locPct.toFixed(1)}%;background:${COLORS.indigo};" title="Local ${locPct.toFixed(1)}%"></div>`;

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
          <span class="fiscal-tier-name" style="color:${COLORS.ochre};">State (${escapeHtml(fiscal.state_abbr || "NC")})</span>
          <span class="fiscal-tier-total mono">${escapeHtml(fmtCurrencyCompact(fiscal.state_total))}</span>
        </div>
        <div class="fiscal-sub-row"><span>State Income</span><span class="mono">${escapeHtml(fmtCurrencyCompact(fiscal.state_income_tax))}</span></div>
        <div class="fiscal-sub-row"><span>Sales &amp; Excise</span><span class="mono">${escapeHtml(fmtCurrencyCompact(fiscal.state_sales_excise_tax))}</span></div>
        <div class="fiscal-sub-row"><span>Other TOPI</span><span class="mono">${escapeHtml(fmtCurrencyCompact(fiscal.state_other_topi_tax))}</span></div>
      </div>

      <div class="fiscal-tier-box">
        <div class="fiscal-tier-head">
          <span class="fiscal-tier-name" style="color:${COLORS.indigo};">Local</span>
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

    const tot = env.total_co2e_mt > 0 ? env.total_co2e_mt : 1;
    const s1Pct = ((env.direct_co2e_mt || 0) / tot) * 100;
    const s23Pct = ((env.upstream_co2e_mt || 0) / tot) * 100;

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
     07 · Transparent County Audit & Provenance Drawer (GET /api/v1/audit/{fips})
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

  function pickNumber(obj, keys) {
    if (!obj || typeof obj !== "object") return null;
    for (const k of keys) {
      if (isFiniteNum(obj[k])) return obj[k];
    }
    return null;
  }

  function renderCountyAudit(raw) {
    if (!raw || typeof raw !== "object") return;
    const macro = raw.macro || raw.bea_2025 || raw;

    // Normalize BEA 2025 GDP & earnings regardless of USD / $M / $K serializer units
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
    const retention = pickNumber(raw, ["lodes_commute_retention_rate", "commuting_retention_rate"]) ??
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

    // LP Unsuppression diagnostics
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
              <div class="fallback-seg" style="width:${disclosedBeforePct !== null ? disclosedBeforePct.toFixed(1) : 0}%;background:${COLORS.ochre};"></div>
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

    // LODES8 Top Commuting Partners
    const partners =
      raw.top_commuting_partners || raw.commuting_partners || raw.top_partners || (raw.commuting && raw.commuting.top_partners) || [];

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

    // ACS 9-Bracket Household Income Distribution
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
      // Support flat hh_lt_15k..hh_200k_plus OR brackets nested dict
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
          color: labels.map((_, idx) => (idx >= 6 ? COLORS.direct : idx >= 3 ? COLORS.indigo : COLORS.ochre)),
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
        `## Fiscal Tax Impact (${r.fiscal.state_abbr || "NC"})`,
        ``,
        `- **Federal Total:** ${fmtCurrencyExact(r.fiscal.federal_total)} (Income: ${fmtCurrencyExact(
          r.fiscal.federal_personal_income_tax
        )}, FICA: ${fmtCurrencyExact(r.fiscal.federal_payroll_fica_tax)}, Corp/TOPI: ${fmtCurrencyExact(
          r.fiscal.federal_corporate_topi_tax
        )})`,
        `- **State Total:** ${fmtCurrencyExact(r.fiscal.state_total)} (Income: ${fmtCurrencyExact(
          r.fiscal.state_income_tax
        )}, Sales/Excise: ${fmtCurrencyExact(r.fiscal.state_sales_excise_tax)}, Other TOPI: ${fmtCurrencyExact(
          r.fiscal.state_other_topi_tax
        )})`,
        `- **Local Total:** ${fmtCurrencyExact(r.fiscal.local_total)} (Property & Local Sales)`,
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
        )} kg CO2e/$)`,
        `- **Source:** ${r.environment.source}`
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

    if (Array.isArray(r.rpc_comparison) && r.rpc_comparison.length) {
      lines.push(
        ``,
        `## RPC Methodology Sensitivity`,
        ``,
        `| Method | Sector RPC | Type I | Type SAM | Total Output | Total Jobs |`,
        `|---|---:|---:|---:|---:|---:|`
      );
      for (const c of r.rpc_comparison) {
        lines.push(
          `| ${RPC_LABELS[c.method] || c.method} | ${fmtPct(c.sector_rpc)} | ${fmtMult(
            c.type_i_output_multiplier
          )} | ${fmtMult(c.type_sam_output_multiplier)} | ${fmtCurrencyExact(c.total_output)} | ${fmtJobs(
            c.total_employment
          )} |`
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
