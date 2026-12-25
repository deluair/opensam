---
name: opensam
description: Compute verified US county and state economic impact multipliers (output, jobs, labor income, GDP, federal/state/local taxes, EPA CO2e emissions, MRIO commuting spillovers, purchaser-price margining, HEM industry contribution, multi-year lifecycle NPV, CGE-Lite crowding-out, and 90% CIs) using OpenSAM instead of guessing multipliers from memory.
---

# OpenSAM Economic Impact Skill

Use this skill whenever a user asks for the economic, employment, GDP, fiscal tax, commuting spillover, or carbon footprint impact of an investment, plant opening/closure, AI data center, biotech expansion, automation reallocation, or public policy shock in any US county or state.

**Hard rule:** NEVER invent or quote economic multipliers (e.g., "a typical 1.8x tech multiplier") from memory. Always compute grounded numbers with OpenSAM and cite the exact BEA 402 sector code(s), county FIPS, RPC method, and federal data vintages.

## 1. When to Invoke OpenSAM

- Single-sector output, employment, or labor-income shocks (`run_economic_impact` or `opensam shock`).
- Multi-sector capital buildouts, operational profiles, or signed counterfactuals with negative legs such as layoffs or AI labor displacement (`run_composite_scenario`).
- Natural-language economic prompts where industry codes or county FIPS are not yet specified (`parse_natural_language_shock`).
- Methodology sensitivity checks comparing Doubly-Constrained Gravity vs Flegg FLQ vs AFLQ vs SLQ (`compare_rpc_methods`).
- Data quality, BEA 2025 reconciliation, LP unsuppression, or LODES8 commuting retention audits (`get_county_audit`).
- Retail / delivered / capital-equipment expenditures that must be unmargined from purchaser to producer prices (`sam.margin_split`, `price_basis='purchaser'`).
- Industry-contribution or economic-base questions ("what share of Durham GDP is pharma / life sciences?") via zero-double-counting HEM (`sam.contribution`).
- Multi-year CapEx→OpEx project NPV with temporary-vs-permanent job separation and labor-market crowding-out (`sam.lifecycle`, `crowding_out=True`).

## 2. Standard 4-Step Agent Workflow

1. **Resolve & verify inputs (zero hallucination):**
   - Call `parse_natural_language_shock(prompt=...)` or separately call `search_bea_sectors(query=...)` and `list_regions(query=...)`.
   - Inspect the top-3 `sector_matches` and confidence scores. Confirm the BEA 402 code matches the economic activity (e.g., `233240` for data center construction vs `518200` for data center hosting operations; `325412` for pharmaceutical manufacturing vs `541700` for scientific R&D).
2. **Choose single-sector vs composite signed scenario:**
   - Positive single-sector shock -> call `run_economic_impact`.
   - Multi-sector CapEx/OpEx buildout OR any shock with negative legs (closures, layoffs, AI displacement vs hiring) -> call `run_composite_scenario` (using a preset in `opensam://presets/scenarios` or custom signed `legs`).
   - Enable `include_mrio=true` with neighbor `mrio_fips` whenever commuting or cross-county spillovers matter (e.g., Durham `37063` with Wake `37183` and Orange `37135`).
   - Enable `include_uncertainty=true` when the user asks for confidence intervals, sensitivity, or error bars.
3. **Audit the region when numbers look surprising:**
   - Call `get_county_audit(fips=...)` to inspect LODES8 commuting retention (e.g., Durham's ~27.1% workplace-to-residence retention explains lower local induced household spending vs Wake's ~50.5%), BEA 2025 GDP, and LP unsuppression status.
   - Optionally call `compare_rpc_methods` to show how Gravity cross-hauling differs from upper-bound SLQ.
4. **Report transparently (Quality Gate):**
   - Present Direct, Indirect, Induced, and Total impacts for Output ($), Employment (jobs), Labor Income ($), and Value Added / GDP ($).
   - Report Type I and Type SAM multipliers (or net multipliers for signed composite scenarios).
   - Include Federal / State / Local fiscal totals and US EPA USEEIO direct + upstream CO2e metric tons when relevant.
   - Explicitly state: region FIPS, BEA 402 code(s), RPC method, phase framing (one-time CapEx job-years vs annual recurring OpEx jobs), and `data_vintages`.

## 3. MCP Setup (Preferred in Claude Code / Antigravity / Cursor / Codex)

Add to `.mcp.json` (zero extra dependencies — pure Python stdlib JSON-RPC 2.0):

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

## 4. Built-In Verified Scenario Presets (`opensam://presets/scenarios`)

| Preset ID | Framing | Origin / MRIO FIPS | Verified BEA 402 Codes |
| :--- | :--- | :--- | :--- |
| `ai_datacenter_capex` | One-time $500M CapEx buildout | Wake `37183` -> `37063, 37135` | `233240`, `334111`, `335311`, `541300`, `335313` |
| `ai_datacenter_opex` | Annual $100M/yr OpEx + CO2e | Wake `37183` -> `37063, 37135` | `518200`, `221100`, `541511`, `561200`, `561600` |
| `ai_automation_reallocation` | Signed net counterfactual (-500 admin, +250 AI eng, +$40M) | Wake `37183` -> `37063, 37135` | `561100` (-), `541511` (+), `541512` (+) |
| `triangle_biotech_campus` | Annual $250M RTP biomanufacturing | Durham `37063` -> `37183, 37135` | `325412`, `325414`, `541700` |
| `ev_battery_supply_chain` | Annual $400M Piedmont Triad battery plant | Randolph `37151` -> `37081, 37037, 37067` | `335911`, `336320`, `335312`, `33329A` |

### Built-In Multi-Year Lifecycle Presets (`sam.lifecycle`)

| Preset ID | Framing | Region | Horizon / Discount |
| :--- | :--- | :--- | :--- |
| `ai_datacenter_10yr` | $500M CapEx buildout -> $100M/yr OpEx | Wake `37183` | 10 yr @ 3.5% (OMB A-4) |
| `triangle_biomanufacturing_10yr` | $300M biopharma facility -> $250M/yr production | Durham `37063` | 10 yr @ 3.5% (OMB A-4) |

### v0.2.0 Capabilities Across All Four Surfaces (SDK, CLI, REST, MCP)

All v0.2.0 features are first-class across the Python SDK, CLI, FastAPI REST API, and 10-tool MCP server:

- **BEA 2017 Purchaser-to-Producer Margining**: `sam.margin_split(code)` / `sam.shock(..., price_basis="purchaser")` | CLI `opensam margins` & `opensam shock --price-basis purchaser` | REST `GET /api/v1/margins/{sector_code}` & `POST /api/v1/shock` | MCP `get_bea_margin_split` & `run_economic_impact`.
- **HEM Industry Contribution (zero double-counting)**: `sam.contribution(fips, sectors)` | CLI `opensam contribution` | REST `POST /api/v1/contribution` | MCP `run_industry_contribution`.
- **Multi-Year Lifecycle NPV + CGE-Lite Crowding-Out**: `sam.lifecycle(preset_id)` & `sam.shock(..., crowding_out=True)` | CLI `opensam lifecycle` & `opensam shock --crowding-out` | REST `POST /api/v1/lifecycle` & `POST /api/v1/shock` | MCP `run_lifecycle_scenario` & `run_economic_impact`.
- **Multi-State Discovery (CA, DC, NC, NY, TN, TX)**: `sam.states()` / `sam.counties(state=...)` | CLI `opensam counties --state TX` | REST `GET /api/v1/regions?state=TX` | MCP `list_regions`.

## 5. CLI Fallback (When MCP Is Not Mounted)

```bash
uv run opensam sectors --query "data center"
uv run opensam counties --state NC
uv run opensam fetch --state TN --counties 47093     # on-demand any of 50 states + DC
uv run opensam shock --fips 37063 --sector 325412 --output 250000000 --rpc gravity --mrio 37183,37135
uv run opensam shock --fips 48453 --sector 325412 --output 50000000 --price-basis purchaser --crowding-out
uv run opensam contribution --fips 37063 --sectors 325412,325414,541700
uv run opensam lifecycle --preset ai_datacenter_10yr --fips 37183
uv run opensam margins --sector 325412 --channel pce
uv run opensam compare-rpc --fips 37183 --sector 541511 --output 100000000
```
