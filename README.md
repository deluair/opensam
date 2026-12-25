# OpenSAM

**Clean-Room Open-Source US Regional Input-Output & Social Accounting Matrix (SAM) Engine**

OpenSAM is a reproducible, MIT-licensed regional economic impact modeling engine for US counties, multi-county metros, and states built exclusively from primary public federal accounts (BEA, BLS, US Census Bureau, and US EPA). Every accounting identity, LP bound, gravity flow, and tax schedule is open to inspection and verified against automated reconciliation and model-risk validation gates aligned with **[Federal Reserve SR 26-2](https://www.federalreserve.gov/supervisionreg/srletters/SR2602.htm)** (`2026-04-17`, superseding SR 11-7 and SR 21-8; verified `2026-12-25`). It computes Type I and 9-bracket Type SAM multipliers, multi-county MRIO spillovers, 51-jurisdiction federal/state/local fiscal impacts, Scope 1/2/3 CO2e emissions, Defourny–Thorbecke structural supply-chain paths, suppression-calibrated Monte Carlo 90% confidence intervals, BEA 2017 purchaser-to-producer price margining, Hypothetical Extraction Method (HEM) industry contribution, and multi-year lifecycle NPV with CGE-Lite labor-market crowding-out—accessible via Python SDK, CLI, FastAPI Web Studio, REST API, and a zero-dependency MCP server.

---

## Feature Comparison

| Capability | OpenSAM (MIT) | Commercial Proprietary I-O/SAM Tools | BEA RIMS II | US EPA `stateior` |
|---|---|---|---|---|
| **License & Transparency** | MIT open-source; every matrix, LP bound, and equation inspectable | Closed-source, annual seat/state license | Paid tables per region ($275/region); multipliers only | CC0 / Public Domain (R package) |
| **Sector Granularity** | 402 BEA Detail industries (2017 Benchmark RAS-updated to 2025 Summary) | ~500+ proprietary industry codes | 372 detail / 64 aggregate BEA industries | 71 BEA Summary industries (state-level) |
| **Geographic Scope** | Any US county, multi-county union, or state (6 states prebuilt: CA, DC, NC, NY, TN, TX; 3,115-county US BEA 2025 master index; any of 50 states + DC via `opensam fetch`) | US counties, ZIPs, states | Counties, MSAs, states | 50 US states (no county disaggregation) |
| **Disclosure Unsuppression** | Explicit EFSY HiGHS Linear Programming on BLS QCEW + Census CBP (0 bounds violations) | Proprietary internal algorithms | BEA internal non-public files | State-level only |
| **Regionalization (RPC)** | Doubly-Constrained Gravity (default), Flegg FLQ, AFLQ, and SLQ side-by-side | Proprietary gravity / trade-flow model | Location-quotient based | Commodity Flow Survey (state-to-state) |
| **Household Closure (Type SAM)** | Explicit `411 x 411` SAM with 9 ACS 2024 income brackets, IRS/state tax leakages & LODES8 commuting | 9-bracket SAM with commuting adjustment | Single aggregate household row (Type II) | Open Type I / USEEIO focus |
| **Multi-County MRIO** | Coupled inter-county supply-chain + LODES8 commuter wage spillovers | Supported (add-on license) | Not supported | Two-region state MRIO |
| **Uncertainty Quantification** | Suppression-calibrated Monte Carlo 90% CIs (gravity, LP-RPC, MPC) | Point estimates only | Point estimates only | Point estimates |
| **Supply-Chain Path Tree** | Defourny–Thorbecke (1984) Tier 0–3 Structural Path Analysis (SPA) | Top impacted industries only | Not included | Sector contributions |
| **Fiscal & Carbon Satellites** | 51-jurisdiction tax model (Federal/State/Local) + US EPA USEEIO v1.3.0 CO2e | Tax module included; environmental add-on | Not included | Deep USEEIO environmental accounts |
| **AI-Agent & Signed Counterfactuals** | Native MCP 2024-11-05 server, `llms.txt`, deterministic NL parser, signed multi-sector shocks | Web UI / API | Static CSV download | R scripting |

---

## Architecture & Methodology

Full mathematical derivations and reconciliation proofs are documented in [docs/METHODOLOGY.md](docs/METHODOLOGY.md).

```mermaid
flowchart LR
    A["Public Federal Accounts (BEA I-O and Regional, BLS QCEW, Census CBP/LODES8/ACS, EPA v1.3.0)"] --> B["Ingest and Reconciliation (2025 402-Sector RAS + EFSY HiGHS LP Unsuppression)"]
    B --> C["Regionalizer and 411x411 SAM (Gravity/FLQ/AFLQ/SLQ + 9 ACS Brackets + LODES8)"]
    C --> D["Coupled Engines (MRIO, HEM, Lifecycle NPV, CGE-Lite, BEA Margins, Fiscal, CO2e, SPA, MC UQ)"]
    D --> E["User and Agent Surfaces (Python SDK, 12-Command CLI, FastAPI + Web Studio 2.0, 10-Tool MCP)"]
```

1. **National 402-Sector Core (2017 Benchmark -> 2025 RAS)**: Constructs the BEA 2017 Benchmark Detail Make/Use tables (After Redefinitions, Producers' Prices, 402 industries), strips imports using BEA Import Matrices to isolate domestic technical coefficients $A_{\text{dom}}$, and RAS-balances the system to BEA 2025 Annual Summary accounts (US Gross Output `$52.80T`, US GDP `$30.86T`, spectral radius $\rho(A_{\text{dom}}) = 0.4641$, Leontief identity max error $4.77 \times 10^{-15}$).
2. **EFSY HiGHS Linear Programming Unsuppression**: Fuses BLS QCEW 2025 annual averages with Census CBP 2023 county NAICS hierarchies and solves the Isserman–Westervelt / Eckert–Fort–Schott–Yang (EFSY) minimum-deviation LP via SciPy HiGHS. Across all 100 North Carolina counties: `0` bounds violations, `99.99%` mean QCEW employment reconciliation, `100.00%` mean CBP reconciliation, and `100.00%` county labor-income reconciliation to BEA `CAINC5N` 2025.
3. **Multi-Method Regionalization (RPCs)**: Estimates Regional Purchase Coefficients via Doubly-Constrained Gravity (default, capturing simultaneous cross-hauling), Flegg Location Quotient (FLQ), Augmented FLQ (AFLQ), and Simple LQ (SLQ), returning all four methods side by side on every shock.
4. **9-Bracket Closed Social Accounting Matrix (`411 x 411`)**: Closes the 402-industry regional Leontief matrix with 9 Census ACS 5-Year 2024 household income brackets (`<$15k` to `$200k+`), subtracting county-specific BEA `CAINC5N` social insurance plus bracket-specific IRS SOI / state effective income taxes, applying empirical BLS CES / Dynan–Skinner–Zeldes (2004) disposable MPCs (`0.92` down to `0.55`), and scaling industry-to-resident labor income by exact single- or multi-county union Census LEHD LODES8 2024 commuting retention (`35,228` NC county OD pairs).
5. **Coupled Multi-County MRIO**: Tracks cross-county spillovers into neighboring jurisdictions, cleanly decomposing each partner county's impact into inter-county intermediate supply-chain trade vs. LODES8 commuter household wage spending.
6. **Structural Path Analysis (SPA)**: Implements Defourny & Thorbecke (1984) exact path extraction across Tiers 0–3 to trace dominant supplier chains driving indirect output.
7. **Suppression-Calibrated Monte Carlo UQ**: Jointly perturbs gravity distance-decay friction $\beta_c$, county LP-suppression-scaled RPC uncertainty, and household MPCs to report 90% confidence intervals (`P05`, `P50`, `P95`) for multipliers, output, and employment.
8. **51-Jurisdiction Fiscal Engine**: Computes Federal (personal income, FICA payroll, corporate/TOPI), State (income, sales/excise, other TOPI across all 50 states + DC), and Local (property/local sales) tax revenues grounded in Tax Foundation 2025, BEA `CAINC5N` 2025, and IRS SOI 2024.
9. **US EPA USEEIO v1.3.0 Carbon Satellite**: Maps NAICS-2017 Supply Chain GHG Emission Factors to BEA 402 sectors (GDP-deflated to 2025 USD) to report Scope 1 direct and Scope 2/3 upstream/induced metric tons of CO2e.
10. **AI-Native Layer**: Zero-dependency Python MCP 2024-11-05 stdio server (`10` tools, `2` resources), deterministic TF-IDF + synonym NL-to-BEA/FIPS parser (no LLM hallucinations), signed linear superposition for multi-sector/net-counterfactual scenarios (CapEx, OpEx, layoffs, AI labor reallocation), `/llms.txt`, and `agents/SKILL.md`.

---

## Verified Live Research Triangle Benchmarks

All figures below were computed directly by OpenSAM's regional SAM solver against 2025 BEA/QCEW, 2024 LODES8/ACS5, and EPA USEEIO v1.3.0 accounts using Doubly-Constrained Gravity RPCs (seed `20250402`, 80 Monte Carlo draws for 90% CIs).

### Single-Sector & Spatial Monotonicity Benchmarks ($100M Direct Output Shock)

| Scenario (BEA 402 Code) | Study Region (FIPS) | LODES8 Retention | Type I Out | Type SAM Out (90% CI) | Total Output | Total Jobs (Direct -> Total) | Total GDP (VA) | Tax Revenue (Fed/St/Loc) | EPA CO2e (MT) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Custom Software (`541511`)** | Wake County (`37183`) | 50.5% | 1.094x | **1.221x** `[1.175–1.256]` | **$122.10M** | 482.3 -> **595.9** | $100.05M | $27.56M | 8,541 |
| **Biopharma Mfg (`325412`)** | Durham County (`37063`) | 27.1% | 1.051x | **1.059x** `[1.028–1.087]` | **$105.94M** | 58.0 -> **72.9** | $73.95M | $8.17M | 4,193 |
| **Biopharma Mfg (`325412`)** | Research Triangle (`37183, 37063, 37135`) | 60.3% | 1.091x | **1.117x** | **$111.71M** | 58.7 -> **90.6** | $77.30M | $8.92M | 4,309 |
| **Biopharma Mfg (`325412`)** | North Carolina (`37000`) | 95.4% | 1.086x | **1.142x** | **$114.20M** | 89.3 -> **141.9** | $78.98M | $9.11M | 4,547 |

**Key empirical diagnostics from the live runs above:**
- **Cross-Hauling Bias (Wake Software `541511`, $100M)**: Gravity RPC yields `1.221x` (`$122.10M`, `595.9` jobs) vs. FLQ `1.125x` (`$112.49M`), AFLQ `1.161x` (`$116.13M`), and naive SLQ `1.421x` (`$142.08M`, `683.4` jobs)—SLQ overstates total output by `+$19.98M` (`+16.4%`) because it ignores simultaneous cross-hauling.
- **Coupled MRIO Commuting & Supply-Chain Spillovers**: A `$100M` Durham Biopharma shock generates `+$5.50M` (`16.3` jobs: `$3.73M` supply chain + `$1.77M` commuter wages) in Wake County and `+$0.38M` (`1.8` jobs) in Orange County. Conversely, a `$100M` Wake Software shock spills `+$3.37M` (`15.4` jobs: `$2.70M` commuter wages + `$0.67M` supply chain) into Durham and `+$0.71M` (`3.7` jobs) into Orange.

### Signed Multi-Sector AI-Era Composite Scenarios (Wake County + Triangle MRIO)

| Composite Preset (`scenario_id`) | Structure | Net Direct Output | Net Total Output | Net Total Jobs | Net GDP (VA) | Net Tax Revenue | EPA CO2e (MT) |
|---|---|---:|---:|---:|---:|---:|---:|
| **`ai_datacenter_opex`** | $100M/yr: 45% hosting (`518200`), 30% electric power (`221100`), 15% software (`541511`), 10% facilities/security | +$100.00M | **+$123.25M** (`1.233x`) | **+362.3** (`1.415x`) | +$81.96M | +$17.70M | **22,138** (17,173 Scope 1) |
| **`ai_automation_reallocation`** | `-500` office/admin jobs (`561100`) + `+250` AI/software jobs (`541511`) + `+$40M` systems integration (`541512`) | +$23.10M | **+$23.73M** | **-78.9** | **+$28.84M** | **+$6.99M** | +1,154 |

Notice the structural insight captured by signed superposition: displacing 500 routine administrative roles while adding 250 software/AI roles and `$40M` in enterprise systems integration lowers net county headcount by `-78.9` jobs while increasing net county GDP by `+$28.84M` and tax revenue by `+$6.99M`; meanwhile, `$100M/yr` of AI data center operations produces `2.6x` the annual CO2e footprint (`22,138 MT`) of a `$100M` software shock (`8,541 MT`) due to its 30% grid-electricity leg.

---

## v0.2.0: Multi-State Coverage & Beyond-IMPLAN Capabilities

### Multi-State Coverage

OpenSAM v0.2.0 ships **6 flagship US jurisdictions** (CA, DC, NC, NY, TN, TX) built end-to-end — **570 counties**, **128,274 reconciled industry rows**, **0 LP bounds violations**, **0 NaNs** — plus a **3,115-county nationwide US BEA 2025 master index**, and on-demand `opensam fetch --state XX` for all 50 states + DC.

### Verified 6-State Custom Software (`541511`) Benchmark (Gravity RPC + CGE-Lite Crowding-Out)

`$100M` direct output shock, Doubly-Constrained Gravity RPC, CGE-Lite labor-market crowding-out at `u = 3.8%`, `NAIRU = 4.2%` (Bartik 2012 / Partridge-Rickman 2010):

| State / County (FIPS) | Type SAM | Total Output ($M) | Total Jobs | CGE-Lite Jobs | LODES8 Retention | State IIT ($M) | Local Tax ($M) | CO2e (MT) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Wake, NC (`37183`) | **1.221x** | $122.10M | 595.9 | 490.0 | 50.5% | $3.06M | $0.89M | 8,541 |
| Knox, TN (`47093`) | **1.240x** | $124.05M | 573.2 | 465.5 | 52.1% | $0.00M | $1.03M | 8,749 |
| Travis (Austin), TX (`48453`) | **1.235x** | $123.50M | 498.3 | 411.3 | 45.9% | $0.00M | $1.06M | 8,550 |
| Santa Clara, CA (`06085`) | **1.163x** | $116.27M | 255.0 | 211.2 | 55.5% | $7.40M | $0.83M | 8,346 |
| Manhattan, NY (`36061`) | **1.202x** | $120.15M | 335.0 | 277.7 | 21.3% | $6.04M | $2.29M | 8,146 |
| District of Columbia (`11001`) | **1.220x** | $121.99M | 430.6 | 354.9 | 32.2% | $4.71M | $0.73M | 8,278 |

TN and TX have `$0.00` state income tax (no state IIT); NY, CA, and DC carry the highest state income-tax burdens. CGE-Lite jobs are the net supply-constrained employment after labor-market crowding-out.

### New Beyond-IMPLAN Capabilities

- **BEA 2017 Purchaser-to-Producer Margining** (`price_basis='purchaser'`): Unmargins retail/delivered expenditures into factory-gate producer plus wholesale, retail, and freight legs. On a `$100M` Wake shock, Pharma `325412` splits **45.45% producer / 14.09% wholesale / 38.34% retail / 2.13% freight**, yielding **377.9** total jobs vs **88.9** producer-price jobs.
- **Hypothetical Extraction Method (HEM) Industry Contribution** (`sam.contribution`): Exact zero-double-counting industry contribution (Dietzenbacher & van der Linden 1997; Miller & Lahr 2001). Durham Life Sciences (`325412`+`325414`+`541700`) = **29.19%** of Durham GDP; Durham Pharma `325412` = **11.54%**.
- **Multi-Year Project Lifecycle NPV** (`sam.lifecycle`): `ai_datacenter_10yr` (Wake NC) = **$1.57B cumulative / $1.34B NPV** output at `3.5%` real (configurable to OMB Circular A-4's `2.0%` real rate or `3%/7%` sensitivity bounds), **1,361 peak CapEx job-years/yr** → **245 permanent OpEx jobs**, **227,770 MT CO2e** — capturing the regional supply-chain footprint of the current US AI infrastructure wave (BEA Q3 2026 Third Estimate, `2026-12-23`: real US GDP `+4.3%` SAAR, [BEA 26-56](https://www.bea.gov/news/2026/gdp-third-estimate-industries-corporate-profits-state-gdp-and-state-personal-income-3rd); Information Processing Equipment & Software real CapEx `+22.57%` YoY and `$2,749.24B` / `8.31%` of nominal GDP including R&D, [BEA NIPA `NipaDataQ.txt`](https://apps.bea.gov/national/Release/TXT/NipaDataQ.txt); checked `2026-12-25`).
- **Labor-Market Crowding-Out (CGE-Lite)** (`crowding_out=True`): Supply-constrained displacement driven by unemployment vs NAIRU (`u` in `[0.5%, 35%]`, benchmarked against tight-metro `3.8%`, `NAIRU = 4.2%`, and BLS US `U-3 = 4.0%` SA for November 2026, released `2026-12-04`, [BLS `LNS14000000`](https://api.bls.gov/publicAPI/v1/timeseries/data/LNS14000000) / [FRED UNRATE](https://fred.stlouisfed.org/series/UNRATE), alongside Q3 2026 nonfarm productivity `+4.9%` SAAR, [BLS `PRS85006092`](https://api.bls.gov/publicAPI/v1/timeseries/data/PRS85006092); checked `2026-12-25`), shock-to-unemployed ratio, wage elasticity, and capital utilization (Bartik 2012 / Partridge-Rickman 2010).
- **Cross-State MRIO**: Multi-state spillover tracking (e.g., Wake NC → Knox TN, DC → Manhattan NY).
- **Packaging & Tooling**: `examples/` (4 runnable scripts + 1 Jupyter notebook), `Dockerfile`, `Makefile`, `docker-compose.yml`, and `scripts/verify.sh` local CI-parity script.

---

## Quickstart

### 1. Install

Requires Python 3.11+ and [`uv`](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/deluair/opensam.git
cd opensam
uv sync --all-extras
```

### 2. Build or Fetch Any US State

Processed federal datasets under `data/raw/` and `data/processed/` are gitignored and generated locally from official BEA, BLS QCEW, US Census, and US EPA releases. Build the national 402-sector core plus North Carolina, fetch any other state on demand, or build the 6-state flagship bundle (`CA`, `DC`, `NC`, `NY`, `TN`, `TX`) plus the 3,115-county US master index:

```bash
# Build national 402-sector 2025 I-O core + North Carolina (100 counties)
uv run opensam build --state NC

# Fetch & build any other US state (e.g., Tennessee with QCEW fusion for Knox County 47093)
uv run opensam fetch --state TN --counties 47093

# Or build all 6 flagship states (CA, DC, NC, NY, TN, TX) + 3,115-county US master index
uv run python scripts/build_multistate.py

# Run local CI parity checks (lint, JS syntax, tests, conditional 3-gate validation, hygiene)
bash scripts/verify.sh

# Run the automated 3-gate scientific validation & reconciliation suite directly
uv run opensam validate --report VALIDATION_REPORT.md
```

### 3. Python SDK (3 Lines)

```python
from opensam import OpenSAM

sam = OpenSAM()
res = sam.shock("37063", sector="325412", output=100_000_000, mrio=["37183", "37135"], uncertainty=True)
res_nl = sam.ask("$250M biotech expansion in Durham County with Research Triangle spillovers")
res_dc = sam.scenario("ai_datacenter_opex")

# v0.2.0: purchaser-price margining, HEM industry contribution & multi-year lifecycle NPV
res_pur = sam.shock("37183", sector="325412", output=100_000_000, price_basis="purchaser")
contrib = sam.contribution("37063", ["325412", "325414", "541700"])
lc = sam.lifecycle("ai_datacenter_10yr")
```

### 4. Command-Line Interface (CLI)

```bash
# Search 402 BEA detail sectors & inspect built counties
uv run opensam sectors --query "biotech"
uv run opensam counties --state NC

# Run a regional SAM shock with MRIO spillovers, purchaser margining, CGE-Lite, and Monte Carlo 90% CI
uv run opensam shock --fips 37183 --sector 541511 --output 100000000 --rpc gravity --mrio 37063,37135 --uq
uv run opensam shock --fips 48453 --sector 325412 --output 50000000 --price-basis purchaser --crowding-out --unemployment 0.035

# Run v0.2.0 HEM contribution, 10-year lifecycle NPV, BEA margin split & MCP tool inspection
uv run opensam contribution --fips 37063 --sectors 325412,325414,541700
uv run opensam lifecycle --preset ai_datacenter_10yr --fips 37183 --discount-rate 0.035
uv run opensam margins --sector 325412 --channel pce
uv run opensam mcp --list-tools

# Compare Gravity, FLQ, AFLQ, and SLQ side-by-side
uv run opensam compare-rpc --fips 37183 --sector 325412 --output 100000000
```

### 5. Editorial Web Studio & REST API

```bash
uv run opensam serve --host 127.0.0.1 --port 8090
```

Open `http://127.0.0.1:8090` for the interactive Web Studio, `http://127.0.0.1:8090/docs` for interactive OpenAPI Swagger documentation, or query the REST endpoints directly:

- `GET /api/v1/health` — Engine status (`ok` or `uninitialized` prior to data build), sector/state/county counts, and federal data vintages
- `GET /api/v1/regions` — Region presets and built counties with 2025 BEA GDP & LODES8 retention (supports `?state=TX` or `?state=ALL`)
- `GET /api/v1/sectors` — Full 402-industry BEA catalog (`?q=` and `?group=` search filters)
- `POST /api/v1/shock` — Full Type I + Type SAM + Fiscal + EPA CO2e + SPA + MRIO + 90% CI + BEA margining + CGE-Lite solve
- `POST /api/v1/contribution` — Exact Hypothetical Extraction Method (HEM) industry contribution (zero own-sector double-counting)
- `GET /api/v1/lifecycle/presets` & `POST /api/v1/lifecycle` — Built-in or custom multi-year CapEx → OpEx lifecycle NPV with CGE-Lite bounds
- `GET /api/v1/margins/{sector_code}` — BEA 2017 purchaser-to-producer wholesale/retail/freight margin split (`?demand_channel=auto|pce|equipment`)
- `GET /api/v1/audit/{fips}` — BEA 2025 controls, HiGHS LP unsuppression diagnostics, top LODES8 commuting partners, and 9-bracket ACS5 households
- `GET /api/v1/scenarios` & `POST /api/v1/scenarios/{scenario_id}` — List and run signed multi-sector AI-era & policy presets
- `POST /api/v1/nl-shock` — Deterministic NL-to-BEA/FIPS parsing and execution
- `GET /llms.txt` — Machine-readable AI agent discovery manifest

### 6. AI Agent & MCP Integration

OpenSAM includes a pure-Python MCP 2024-11-05 stdio JSON-RPC 2.0 server (`python -m opensam.ai.mcp_server` or `opensam mcp`, zero extra MCP dependencies) with **10 typed tools** (adding `run_industry_contribution`, `run_lifecycle_scenario`, and `get_bea_margin_split`) and 2 resources, alongside **AI-Age Web Studio 2.0** (Natural-Language Command Bar, 4 interactive analysis tabs, 6-state Geo spillover map, and live Python/CLI/MCP code generator). Add to `.mcp.json` for Claude Code, Antigravity (`agy`), Cursor, or Codex:

```json
{
  "mcpServers": {
    "opensam": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/opensam", "python", "-m", "opensam.ai.mcp_server"]
    }
  }
}
```

AI agents can also ingest [llms.txt](llms.txt) (or `GET /llms.txt`) and [agents/SKILL.md](agents/SKILL.md) for zero-hallucination BEA 402 code lookup, CapEx/OpEx separation rules, and signed counterfactual workflows.

---

## Model Validation, Governance & References

OpenSAM enforces automated verification aligned with **[Federal Reserve SR 26-2: Revised Guidance on Model Risk Management](https://www.federalreserve.gov/supervisionreg/srletters/SR2602.htm)** (Board of Governors of the Federal Reserve System, OCC, and FDIC, issued `2026-04-17`, superseding SR 11-7 and SR 21-8; checked `2026-12-25`)—covering conceptual soundness, independent reconciliation, sensitivity/uncertainty quantification, and transparent limitation disclosure:

- **Local CI & Mathematical Invariant Verification (`bash scripts/verify.sh`)**: Runs `ruff` static lint, `web/app.js` syntax check, offline quantitative invariant tests (`tests/test_quantitative_invariants.py`, `tests/test_core_unit.py` verifying Miyazawa closed-SAM equivalence, Pyatt–Round multiplicative and additive multiplier decomposition, the closed-SAM and MRIO Hawkins–Simon guards, multi-sector HEM Schur complements, Ghosh forward extraction, Jacobi-minor SPA, shifted spectral radii, gravity cross-hauling, MRIO decoupled-limit parity, margin conservation, NL parser numeric/Unicode edge cases, lifecycle/crowding-out validation, and fiscal/carbon finite guards), conditional 3-gate federal validation, and strict path/privacy/secret hygiene checks.
- **3-Gate Federal Reconciliation (`uv run opensam validate --report VALIDATION_REPORT.md`)**: Audits 16 checks across national 402-sector I-O identities (Gate 1), county EFSY LP bounds & BEA `CAGDP2`/`CAINC5N` reconciliation (Gate 2), and regional multiplier bounds, scale monotonicity, cross-hauling realism, MRIO conservation, and fiscal/carbon identities (Gate 3).
- **Key Peer-Reviewed & Federal Sources**: BEA 2017 Benchmark / 2025 Summary I-O & Regional Accounts (`CAGDP2`, `CAINC5N`, `CAEMP25N`); BLS QCEW 2025; US Census CBP 2023 / LEHD LODES8 2024 / ACS 5-Year 2024; US EPA USEEIO v1.3.0 (Ingwersen & Li 2024); Miller & Blair (2022); Miyazawa (1976); Pyatt & Round (1979); Defourny & Thorbecke (1984); Flegg & Webber (1997, 2000); Dietzenbacher & van der Linden (1997); Miller & Lahr (2001); Eckert, Fort, Schott, & Yang (2020); Lindall, Olson, & Alward (2006); Bartik (2012); Partridge & Rickman (2010).

---

## Honest Limitations & Scope

- **Local Federal Data Build Required**: Because processed federal Parquet/NPZ accounts under `data/` are gitignored, a fresh clone runs offline unit/protocol tests immediately (`bash scripts/verify.sh`), while full regional shock/validation runs require building at least one state via `uv run opensam build --state NC` (or `opensam fetch --state XX`).
- **Fixed-Price Leontief Core + Stylized CGE-Lite**: Base Type I / Type SAM multipliers assume fixed technical input proportions and constant relative prices. Enabling `crowding_out=True` applies a closed-form Bartik (2012) / Partridge–Rickman (2010) labor-market and capital-utilization displacement adjustment (`phi` in `[0, 0.65]`), not a full dynamic general-equilibrium price-clearing CGE model.
- **2017 Detail Technology Structure Updated via 2025 Summary RAS**: Output, value added, compensation, PCE, and QCEW employment reflect 2025 accounts, while intra-summary 402-sector technical ratios inherit BEA's latest published 2017 Detail Benchmark until BEA releases the 2022 Detail Benchmark.
- **Literature-Calibrated Gravity Decay & Vintage Lag**: Commodity distance-decay parameters $\beta_i$ follow peer-reviewed tradability tiers rather than micro-level CFS shipment estimation; county proprietor employment ratios use BEA `CAEMP25N` (2022 latest vintage) paired with 2025 `CAINC5N` proprietors' income; EPA USEEIO v1.3.0 emission factors (`2022 USD`) are GDP-deflated to `2025 USD` (`1.085`).

See [docs/API_REFERENCE.md](docs/API_REFERENCE.md), [docs/METHODOLOGY.md](docs/METHODOLOGY.md), and [VALIDATION_REPORT.md](VALIDATION_REPORT.md) for complete reference contracts and audit tables.

---

## Clean-Room & Licensing Notice

- **License**: Released under the [MIT License](LICENSE).
- **100% Public Federal Sources**: All accounts, crosswalks, coefficients, and satellite tables are constructed exclusively from public US federal datasets (BEA National & Regional Accounts, BLS QCEW, US Census Bureau CBP / LEHD LODES8 / ACS 5-Year / Gazetteer, Tax Foundation published 2025 tax schedules, and US EPA USEEIO v1.3.0) using published peer-reviewed regional economics methods.
- **Zero Proprietary Material**: OpenSAM contains no proprietary crosswalks, no proprietary sector schemes, no third-party commercial multipliers, and no restricted microdata.

---

## Citation

If you use OpenSAM in academic research, policy analysis, or municipal impact studies, cite the software along with the underlying federal account vintages returned in `result.data_vintages`:

```bibtex
@software{hossen2026opensam,
  author  = {Hossen, Md Deluair},
  title   = {OpenSAM: Clean-Room Open-Source US Regional Input-Output and Social Accounting Matrix (SAM) Engine},
  version = {0.2.0},
  year    = {2026},
  license = {MIT},
  url     = {https://github.com/deluair/opensam}
}
```
