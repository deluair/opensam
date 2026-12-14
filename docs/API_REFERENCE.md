# OpenSAM API Reference

OpenSAM exposes the same regional Input-Output & Social Accounting Matrix (SAM)
engine through four surfaces: a Python SDK, a FastAPI REST server, a Typer CLI,
and an MCP (Model Context Protocol) stdio server. All four resolve to the same
verified federal datasets (BEA 2017 Benchmark I-O RAS-updated to 2025, BLS QCEW
2025, Census CBP/LODES8/ACS, US EPA USEEIO v1.3.0).

Version: `0.1.0` · License: MIT · Python `>=3.11`

---

## 1. Python SDK

```python
from opensam import OpenSAM

sam = OpenSAM()
```

The `OpenSAM` class lazily initializes a `RegionalSAMEngine` on first use. Every
method below is defined in `src/opensam/client.py`.

### 1.1 `OpenSAM()`

Constructor. Accepts an optional pre-built engine.

| Parameter | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `engine` | `RegionalSAMEngine \| None` | `None` | Optional pre-built engine; otherwise lazily resolved via `get_sam_engine()`. |

### 1.2 `shock(...) -> ShockResult`

Run a regional Type I + Type SAM impact shock.

| Parameter | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `fips` | `str \| Sequence[str]` | — | One or more 5-digit county FIPS codes (or state FIPS ending in `000`). |
| `sector` | `str` | — | BEA 402 detail industry code (e.g. `325412`, `541511`). |
| `output` | `float \| None` | `None` | Direct output shock in USD (exactly one of `output`/`employment`/`labor_income` required). |
| `employment` | `float \| None` | `None` | Direct employment shock in jobs. |
| `labor_income` | `float \| None` | `None` | Direct labor income shock in USD. |
| `rpc` | `RPCMethod` | `"gravity"` | `"gravity"`, `"flq"`, `"aflq"`, or `"slq"`. |
| `flq_delta` | `float` | `0.25` | Flegg FLQ convexity parameter in `(0, 1)`. |
| `mrio` | `str \| Sequence[str] \| None` | `None` | Optional spillover county FIPS code(s) for MRIO. |
| `uncertainty` | `bool` | `False` | Enable Monte Carlo 90% confidence intervals. |
| `mc_draws` | `int` | `80` | Monte Carlo draws when `uncertainty=True`. |
| `paths` | `bool` | `True` | Include Defourny-Thorbecke Structural Path Analysis (Tier 0-3). |
| `environment` | `bool` | `True` | Include US EPA USEEIO v1.3.0 CO2e footprint. |

Returns `ShockResult`.

### 1.3 `parse(prompt: str) -> dict[str, Any]`

Deterministically parse a plain-English shock prompt without solving it.
Returns the auditable parse mapping (see §4.3 `parse_nl_scenario`).

### 1.4 `ask(prompt, *, execute=True, uncertainty=None, mc_draws=80) -> ShockResult | CompositeScenarioResult | dict[str, Any]`

Parse and execute a plain-English economic impact query. Positive single-sector
shocks return `ShockResult`; negative shocks (layoffs, plant closures) route
through signed linear superposition and return `CompositeScenarioResult`. Set
`execute=False` to return the raw parse dict.

### 1.5 `scenario(scenario, *, fips=None, mrio=None, rpc=None, environment=True) -> CompositeScenarioResult`

Run a built-in scenario preset (string id) or a custom `CompositeScenario`.

| Parameter | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `scenario` | `str \| CompositeScenario` | — | Preset id or custom signed composite scenario. |
| `fips` | `str \| Sequence[str] \| None` | `None` | Override origin county FIPS. |
| `mrio` | `str \| Sequence[str] \| None` | `None` | Override MRIO spillover FIPS. |
| `rpc` | `RPCMethod \| None` | `None` | Override RPC method. |
| `environment` | `bool` | `True` | Include EPA USEEIO CO2e. |

Built-in presets: `ai_datacenter_capex`, `ai_datacenter_opex`,
`ai_automation_reallocation`, `triangle_biotech_campus`,
`ev_battery_supply_chain`.

### 1.6 `compare_rpc(fips, *, sector, output=None, employment=None, labor_income=None, flq_delta=0.25) -> list[RPCMethodComparison]`

Compare Gravity, FLQ, AFLQ, and SLQ side-by-side for a regional shock.

### 1.7 `search_sectors(query: str, *, limit: int = 10) -> list[dict[str, Any]]`

Search all 402 BEA detail sectors via deterministic synonym + TF-IDF ranking.

### 1.8 `list_scenarios() -> list[dict[str, Any]]`

List all built-in verified scenario presets.

### 1.9 `engine` (property) -> `RegionalSAMEngine`

Lazily initialize and return the underlying solver engine.

---

## 2. FastAPI REST Server

Launch via `opensam serve` or `uvicorn opensam.api.server:app`. OpenAPI docs are
served at `/docs`, ReDoc at `/redoc`, and the schema at `/openapi.json`.

### 2.1 `GET /api/v1/health`

System health and data vintage summary.

**Response** (`application/json`):

```json
{
  "status": "ok",
  "version": "0.1.0",
  "n_sectors": 402,
  "n_counties": 100,
  "vintages": { "bea_national_io": "BEA 2017 Benchmark (402) RAS-updated to 2025 Summary", "...": "..." }
}
```

```bash
curl http://localhost:8090/api/v1/health
```

### 2.2 `GET /api/v1/regions`

Region presets plus the full built county catalog.

**Response**: `{ "presets": [...], "counties": [...] }` — `presets` contains
`triangle`, `charlotte`, `triad`, and `nc`; each `counties` entry carries FIPS,
name, 2025 GDP/personal-income/earnings (USD, K, and M forms), 2022 employment,
LODES8 retention rates, and social-insurance parameters.

```bash
curl http://localhost:8090/api/v1/regions
```

### 2.3 `GET /api/v1/sectors`

Sector catalog with optional filters.

| Query | Type | Description |
| :--- | :--- | :--- |
| `q` | `str \| None` | Case-insensitive filter across code, name, summary code, or sector group. |
| `group` | `str \| None` | Case-insensitive filter on BEA sector group. |

**Response**: `{ "sectors": [...] }`.

```bash
curl "http://localhost:8090/api/v1/sectors?q=pharmaceutical"
curl "http://localhost:8090/api/v1/sectors?group=manufacturing"
```

### 2.4 `POST /api/v1/shock`

Run a single-sector regional impact shock. Body is a `ShockRequest`
(`src/opensam/schemas.py`):

| Field | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `fips` | `list[str]` | — | One or more 5-digit county FIPS (min length 1). |
| `sector_code` | `str` | — | BEA 402 detail code. |
| `shock_type` | `"output" \| "employment" \| "labor_income"` | `"output"` | Units of `amount`. |
| `amount` | `float` | — | Must be `> 0`. |
| `rpc_method` | `"gravity" \| "flq" \| "aflq" \| "slq"` | `"gravity"` | — |
| `flq_delta` | `float` | `0.25` | In `(0, 1)`. |
| `include_mrio` | `bool` | `False` | — |
| `mrio_fips` | `list[str]` | `[]` | — |
| `include_uncertainty` | `bool` | `False` | — |
| `mc_draws` | `int` | `80` | In `[20, 500]`. |
| `include_paths` | `bool` | `True` | — |
| `include_environment` | `bool` | `True` | — |

**Response**: `ShockResult` (`direct`, `indirect`, `induced`, `total`
`ImpactBreakdown`s; Type I/Type SAM multipliers; `fiscal`, `environment`,
`uncertainty`, `supply_chain_paths`, `rpc_comparison`, `top_sectors`,
`mrio_spillovers`, `data_vintages`).

```bash
curl -X POST http://localhost:8090/api/v1/shock \
  -H "Content-Type: application/json" \
  -d '{"fips":["37183"],"sector_code":"541511","shock_type":"output","amount":100000000,"rpc_method":"gravity","include_uncertainty":true}'
```

### 2.5 `GET /api/v1/audit/{fips}`

Full county/state reconciliation audit for a 5-digit FIPS code. Returns BEA 2025
macro accounts, 9-bracket ACS5 household income distribution, top-10 LODES8
commuting partners, industry LP-unsuppression reconciliation, and data vintages.
Returns `404` for an unknown FIPS.

```bash
curl http://localhost:8090/api/v1/audit/37183
curl http://localhost:8090/api/v1/audit/37000
```

### 2.6 `GET /api/v1/scenarios`

List built-in composite scenario presets.

**Response**: `{ "count": 5, "scenarios": [...] }`.

```bash
curl http://localhost:8090/api/v1/scenarios
```

### 2.7 `POST /api/v1/scenarios/{scenario_id}`

Run a built-in preset, optionally overriding parameters. Body is a
`ScenarioRunOverrides`:

| Field | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `fips` | `list[str] \| None` | `None` | Override origin county FIPS. |
| `mrio_fips` | `list[str] \| None` | `None` | Override MRIO spillover FIPS. |
| `rpc_method` | `RPCMethod \| None` | `None` | Override RPC method. |
| `include_environment` | `bool` | `True` | — |

**Response**: `CompositeScenarioResult`. Returns `404` for an unknown
`scenario_id`.

```bash
curl -X POST http://localhost:8090/api/v1/scenarios/ai_datacenter_opex \
  -H "Content-Type: application/json" \
  -d '{"include_environment":true}'
```

### 2.8 `POST /api/v1/nl-shock`

Deterministic natural-language shock execution. Body is an `NLShockRequest`:

| Field | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `prompt` | `str` | — | Plain-English shock prompt (min length 2). |
| `execute` | `bool` | `True` | Run the parsed shock via the regional SAM solver. |
| `include_uncertainty` | `bool \| None` | `None` | Override Monte Carlo 90% CI. |
| `mc_draws` | `int` | `80` | In `[20, 500]`. |

**Response**: `NLShockResponse` (`prompt`, `parsed_ok`, `confidence`,
`selected_sector`, `sector_matches`, `region`, `warnings`, `parsed`,
`result_type`, `result`).

```bash
curl -X POST http://localhost:8090/api/v1/nl-shock \
  -H "Content-Type: application/json" \
  -d '{"prompt":"$250M biotech expansion in Durham County with Research Triangle spillovers"}'
```

### 2.9 Static & AI-discovery routes

| Route | Purpose |
| :--- | :--- |
| `GET /` | Editorial Web Studio `index.html`. |
| `GET /styles.css` | Web Studio stylesheet. |
| `GET /app.js` | Web Studio JavaScript bundle. |
| `GET /llms.txt` | AI discovery manifest (plain text). |

---

## 3. CLI

Registered as `opensam` via `[project.scripts]`. Run `opensam --help` for the
full command list.

### 3.1 `opensam build`

```bash
opensam build [--state NC] [--counties 37183,37063] [--force]
```

Build the National 402-sector BEA I-O core plus a state county SAM database.
`--state` accepts a 2-letter abbreviation (default `NC`); `--counties` fuses
specific 5-digit FIPS for QCEW; `--force` rebuilds cached artifacts.

### 3.2 `opensam fetch`

```bash
opensam fetch --state TN [--counties 47093] [--year-qcew 2025] [--year-cbp 2023]
               [--year-acs 2024] [--year-lodes 2024] [--top-qcew 5] [--force]
```

Download federal APIs and build county SAM tables for any US state. `--state`
accepts an abbreviation, FIPS, or name.

### 3.3 `opensam shock`

```bash
opensam shock --fips 37183 --sector 541511 --output 100000000 --rpc gravity \
              --mrio 37063,37135 --uq [--mc-draws 80] [--paths] [--env] \
              [--json result.json | --json -]
```

Run a regional Type I + Type SAM impact simulation. Exactly one of `--output`,
`--employment`, or `--labor-income` is required. Flags: `--flq-delta`,
`--uq/--no-uq`, `--mc-draws`, `--paths/--no-paths`, `--env/--no-env`,
`--json` (path or `-` for stdout).

### 3.4 `opensam compare-rpc`

```bash
opensam compare-rpc --fips 37183 --sector 325412 --output 100000000 \
                    [--flq-delta 0.25] [--json -]
```

Compare Gravity vs FLQ vs AFLQ vs SLQ side-by-side.

### 3.5 `opensam sectors`

```bash
opensam sectors [--query software] [--group manufacturing] [--limit 30]
```

Search and inspect all 402 BEA Detail industries.

### 3.6 `opensam counties`

```bash
opensam counties [--state NC] [--sort gdp|jobs|pop|retention|fips] [--limit 30]
```

List built counties with 2025 BEA GDP, employment, and LODES8 commuting retention.

### 3.7 `opensam validate`

```bash
opensam validate [--report VALIDATION_REPORT.md] [--json-out audit.json]
                 [--shock-amount 100000000]
```

Run the OpenSAM 3-Gate Scientific Validation & Reconciliation Suite. Exits `1`
if any check fails.

### 3.8 `opensam serve`

```bash
opensam serve [--host 127.0.0.1] [--port 8090] [--reload]
```

Launch the FastAPI backend + Web Studio.

---

## 4. MCP Server (2024-11-05)

Pure-Python Model Context Protocol stdio JSON-RPC 2.0 server, zero external MCP
dependencies. Exposes 7 machine-typed tools and 2 resources.

### 4.1 Run

```bash
python -m opensam.ai.mcp_server
```

### 4.2 Client configuration

**Claude Code** (`.mcp.json`):

```json
{
  "mcpServers": {
    "opensam": {
      "command": "python",
      "args": ["-m", "opensam.ai.mcp_server"],
      "env": {}
    }
  }
}
```

**Antigravity / agy**, **Cursor**, and **Codex** use the same
`command`/`args` stdio form (adapt the config key to each tool's MCP schema;
the transport is always stdio + newline-delimited JSON).

### 4.3 Tools

#### `search_bea_sectors`

Search 402 BEA detail industries by keyword, phrase, or code.

| Param | Type | Constraints | Required |
| :--- | :--- | :--- | :--- |
| `query` | string | — | yes |
| `limit` | integer | 1–50, default 10 | no |

#### `list_regions`

List built counties/states with GDP, income, population, employment, retention.

| Param | Type | Constraints | Required |
| :--- | :--- | :--- | :--- |
| `state` | string | optional 2-letter abbr | no |
| `query` | string | substring on name/FIPS | no |
| `sort_by` | string | `gdp` \| `population` \| `employment` \| `name`, default `gdp` | no |
| `limit` | integer | 1–200, default 25 | no |

#### `run_economic_impact`

Run a full Type I + Type SAM impact shock with fiscal, carbon, SPA, MRIO, and
Monte Carlo options.

| Param | Type | Constraints | Required |
| :--- | :--- | :--- | :--- |
| `fips` | array[string] | minItems 1 | yes |
| `sector_code` | string | — | yes |
| `shock_type` | string | `output` \| `employment` \| `labor_income`, default `output` | no |
| `amount` | number | exclusiveMinimum 0 | yes |
| `rpc_method` | string | `gravity` \| `flq` \| `aflq` \| `slq`, default `gravity` | no |
| `flq_delta` | number | (0, 1), default 0.25 | no |
| `include_mrio` | boolean | default false | no |
| `mrio_fips` | array[string] | default `[]` | no |
| `include_uncertainty` | boolean | default false | no |
| `mc_draws` | integer | 20–500, default 80 | no |
| `include_paths` | boolean | default true | no |
| `include_environment` | boolean | default true | no |

#### `run_composite_scenario`

Run a built-in preset or custom multi-sector signed scenario.

| Param | Type | Constraints | Required |
| :--- | :--- | :--- | :--- |
| `preset_id` | string | enum of 5 presets | no |
| `scenario` | object | `id`, `name`, `description`, `fips`, `legs` required | no |
| `fips_override` | array[string] | — | no |
| `mrio_fips_override` | array[string] | — | no |
| `rpc_method_override` | string | `gravity` \| `flq` \| `aflq` \| `slq` | no |
| `include_environment` | boolean | default true | no |

Provide exactly one of `preset_id` or `scenario`.

#### `parse_natural_language_shock`

Deterministically parse a prompt into verified FIPS, top-3 BEA sectors with
confidence, signed amount/type, MRIO intent, RPC method, and uncertainty flags.

| Param | Type | Constraints | Required |
| :--- | :--- | :--- | :--- |
| `prompt` | string | — | yes |

#### `compare_rpc_methods`

Compare all 4 RPC methodologies (Gravity, FLQ, AFLQ, SLQ).

| Param | Type | Constraints | Required |
| :--- | :--- | :--- | :--- |
| `fips` | array[string] | minItems 1 | yes |
| `sector_code` | string | — | yes |
| `shock_type` | string | `output` \| `employment` \| `labor_income`, default `output` | no |
| `amount` | number | exclusiveMinimum 0, default 100000000.0 | no |
| `flq_delta` | number | (0, 1), default 0.25 | no |

#### `get_county_audit`

Return BEA 2025 regional account reconciliation, QCEW/CBP LP-unsuppression
diagnostics, and LODES8 2024 commuting retention for a county/state FIPS.

| Param | Type | Constraints | Required |
| :--- | :--- | :--- | :--- |
| `fips` | string | 5-digit county/state FIPS | yes |

### 4.4 Resources

| URI | MIME type | Description |
| :--- | :--- | :--- |
| `opensam://meta/vintages` | `application/json` | Federal data vintages and national/county RAS & LP metrics. |
| `opensam://presets/scenarios` | `application/json` | Verified AI-age & policy composite scenario presets. |
