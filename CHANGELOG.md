# Changelog

All notable changes to OpenSAM are documented in this file. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- **Closed-SAM Hawkins-Simon guard.** When `rho(A_SAM) >= 0.999`, the household
  consumption block `C_H` was scaled by `0.98 / rho(A_SAM)`. The spectral radius is
  not linear in `C_H`, so a near-singular regional block (e.g. `rho(A_reg) = 0.99`)
  kept `rho(A_SAM) = 1.06`; the inverse then had negative entries that were clipped
  to zero, returning Type SAM multipliers below Type I with no error. The guard now
  applies the exact Schur-complement scale `r / rho(V_H (rI - A_reg)^(-1) C_H)`, and
  a regional block with `rho(A_reg) >= 0.999` raises `ValueError`.

### Added

- Invariant tests for the Pyatt & Round (1979) multiplicative and additive
  decomposition of `M_SAM`, the near-singular and unstable closed-SAM guard, RAS
  zero preservation on random feasible marginals, and the Defourny-Thorbecke
  Jacobi path-multiplier identity.

## [0.2.0] - 2026-12-14

Multi-state release: six flagship US jurisdictions built (CA, DC, NC, NY, TN, TX
= 570 counties, 128,274 reconciled industry rows, 0 LP bounds violations) plus a
3,115-county nationwide BEA 2025 master index and on-demand `opensam fetch
--state XX` for all 50 states + DC. Adds BEA 2017 purchaser-to-producer price
margining, Hypothetical Extraction Method (HEM) industry contribution, multi-year
project lifecycle NPV, and CGE-Lite labor-market crowding-out.

### Added

- **Multi-state coverage.** Six flagship states (CA, DC, NC, NY, TN, TX) with 570
  counties and 128,274 reconciled industry rows; a 3,115-county nationwide BEA
  2025 master index; and on-demand `opensam fetch --state XX` for all 50 states
  + DC.
- **Purchaser-to-producer margining.** `price_basis='purchaser'` unmargins retail
  and delivered expenditures into BEA 2017 producer + wholesale/retail/freight
  legs (`opensam.engine.margins`; e.g. Pharma `325412` splits 45.45% producer /
  14.09% wholesale / 38.34% retail / 2.13% freight).
- **HEM industry contribution.** Exact Hypothetical Extraction / Modified-SAM
  contribution with zero own-sector double-counting (`sam.contribution`,
  `opensam.engine.contribution`).
- **Multi-year lifecycle NPV.** CapEx/OpEx phase simulation with real social NPV,
  temporary vs permanent job separation, and CGE-Lite bounds (`sam.lifecycle`,
  `opensam.engine.dynamic`).
- **CGE-Lite crowding-out.** Bartik (2012) / Partridge-Rickman (2010)
  supply-constrained labor-market displacement (`crowding_out=True`).
- **Cross-state MRIO.** Multi-state spillover tracking (e.g., Wake NC → Knox TN,
  DC → Manhattan NY).
- **Python SDK.** New `contribution()`, `lifecycle()`, `margin_split()`,
  `states()`, `counties()`, and `list_lifecycle_presets()` methods; `shock()`
  gains `price_basis`, `demand_channel`, and `crowding_out` parameters.
- **Packaging.** `examples/`, `Dockerfile`, `Makefile`, `docker-compose.yml`, and
  `scripts/verify.sh` local CI-parity script.

### Verified metrics (2026-12-14)

- 6-state Custom Software (`541511`) $100M benchmark (Gravity RPC + CGE-Lite
  crowding-out): Wake NC `1.221x` / 595.9 jobs / 8,541 MT CO2e; Knox TN `1.240x` /
  573.2 / 8,749; Travis TX `1.235x` / 498.3 / 8,550; Santa Clara CA `1.163x` /
  255.0 / 8,346; Manhattan NY `1.202x` / 335.0 / 8,146; District of Columbia
  `1.220x` / 430.6 / 8,278.
- Durham Life Sciences HEM contribution = 29.19% of Durham GDP; Durham Pharma
  `325412` = 11.54%.
- `ai_datacenter_10yr` Wake NC lifecycle: $1.57B cumulative / $1.34B NPV output
  @ 3.5%, 1,361 peak CapEx job-years/yr, 245 permanent OpEx jobs, 227,770 MT
  CO2e.

## [0.1.0] - 2026-12-14

Initial public release. Clean-room open-source US regional Input-Output & 9-
bracket Social Accounting Matrix (SAM) engine built exclusively on public
federal accounts (BEA 2017 Benchmark I-O RAS-updated to 2025, BLS QCEW 2025,
Census CBP/LODES8/ACS, US EPA USEEIO v1.3.0).

### Added

- **Engine.** Regional Type I + Type SAM shock solver (`opensam.engine.sam`),
  with four Regional Purchase Coefficient methods (Gravity, Flegg FLQ, AFLQ,
  SLQ), 9-bracket induced household effects, fiscal tax impact, EPA USEEIO CO2e
  footprint, Defourny-Thorbecke Structural Path Analysis, multi-county MRIO
  spillovers, and Monte Carlo 90% confidence intervals.
- **Python SDK.** `OpenSAM` client (`shock`, `ask`, `parse`, `scenario`,
  `compare_rpc`, `search_sectors`, `list_scenarios`).
- **REST API.** FastAPI server (`/api/v1/health`, `/api/v1/regions`,
  `/api/v1/sectors`, `/api/v1/shock`, `/api/v1/audit/{fips}`,
  `/api/v1/scenarios`, `/api/v1/scenarios/{scenario_id}`, `/api/v1/nl-shock`)
  plus an Editorial Web Studio and `/llms.txt`.
- **CLI.** Typer commands `build`, `fetch`, `shock`, `compare-rpc`, `sectors`,
  `counties`, `validate`, and `serve`.
- **Natural-language parser.** Deterministic, zero-hallucination prompt-to-shock
  parser with curated domain synonyms, TF-IDF sector ranking, and verified
  county/state geocoding (`opensam.ai.nl_parser`).
- **Composite scenarios.** Signed linear-superposition scenario library with 5
  verified presets (`ai_datacenter_capex`, `ai_datacenter_opex`,
  `ai_automation_reallocation`, `triangle_biotech_campus`,
  `ev_battery_supply_chain`).
- **MCP server.** Model Context Protocol (2024-11-05) stdio server exposing 7
  tools and 2 resources for Claude Code, Antigravity, Cursor, and Codex.
- **Scientific validation.** 3-gate validation & reconciliation suite.

### Verified metrics (2026-12-14)

Scientific validation reports **PASS** on all 16 checks across 3 gates:

- **Gate 1 — National I-O identities:** Leontief inverse identity norm
  `4.77e-15`; US 2025 GDP `$30.861T` (0.0000% error) and Gross Output `$52.797T`
  (0.00001% error) reconciled to BEA 2025 Summary accounts; domestic PCE shares
  sum to unity.
- **Gate 2 — County LP & BEA reconciliation:** 0 EFSY LP bounds violations
  across 100 NC counties; spotlight county labor income, employment, and sector
  GDP all reconcile to BEA 2025 CAINC5N/CAGDP2 within `0.0138%`.
- **Gate 3 — Multiplier & regionalization axioms:** 25/25 multiplier bounds and
  additivity checks pass; regional-scale monotonicity and cross-hauling realism
  hold; MRIO spillover conservation passes for Wake → Durham + Orange.

See `VALIDATION_REPORT.md` for the full audit.
