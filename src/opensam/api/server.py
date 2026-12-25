"""OpenSAM FastAPI REST Server & Editorial Web Studio Host.

Serves:
  - Editorial Web Studio static assets (``/``, ``/styles.css``, ``/app.js``)
  - AI discovery manifest (``/llms.txt``) and OpenAPI schema (``/openapi.json``)
  - Core regional SAM endpoints (``/api/v1/health``, ``/api/v1/regions``,
    ``/api/v1/sectors``, ``/api/v1/shock``, ``/api/v1/audit/{fips}``)
  - AI-age composite scenario & deterministic NL-shock endpoints
    (``/api/v1/scenarios``, ``/api/v1/scenarios/{scenario_id}``, ``/api/v1/nl-shock``)
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

import duckdb
from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, Field

from opensam import __version__
from opensam.ai.nl_parser import parse_nl_scenario
from opensam.ai.scenarios import (
    SCENARIO_PRESETS,
    CompositeScenario,
    CompositeScenarioResult,
    get_scenario_preset,
    list_scenario_presets,
    run_composite_scenario,
)
from opensam.engine.contribution import ContributionResult, run_industry_contribution
from opensam.engine.dynamic import (
    LIFECYCLE_PRESETS,
    CrowdingOutConfig,
    LifecycleRequest,
    LifecycleResult,
    get_lifecycle_preset,
    list_lifecycle_presets,
    run_lifecycle_scenario,
)
from opensam.engine.margins import MarginSplit, get_margin_split
from opensam.engine.sam import solve_shock
from opensam.schemas import (
    COUNTY_COMMUTING_PARQUET,
    COUNTY_GEO_PARQUET,
    COUNTY_HOUSEHOLDS_PARQUET,
    COUNTY_INDUSTRY_PARQUET,
    COUNTY_MACRO_PARQUET,
    COUNTY_UNSUPPRESS_REPORT_JSON,
    NATIONAL_SECTORS_PARQUET,
    NATIONAL_SUMMARY_META_JSON,
    PROCESSED_DIR,
    ROOT_DIR,
    STATE_REGISTRY_JSON,
    DemandChannel,
    RPCMethod,
    ShockRequest,
    ShockResult,
)

WEB_DIR = ROOT_DIR / "web"
LLMS_TXT_PATH = ROOT_DIR / "llms.txt"
US_MASTER_COUNTIES_PARQUET = PROCESSED_DIR / "us_counties_master_2025.parquet"

REGION_PRESETS: list[dict[str, Any]] = [
    {
        "id": "triangle",
        "name": "Research Triangle, NC (Wake, Durham, Orange)",
        "state_abbr": "NC",
        "fips": ["37183", "37063", "37135"],
        "description": "Core 3-county Research Triangle metro economy.",
    },
    {
        "id": "knoxville",
        "name": "Knoxville, TN (Knox)",
        "state_abbr": "TN",
        "fips": ["47093"],
        "description": "Knox County, Tennessee research, energy, and university corridor.",
    },
    {
        "id": "nashville",
        "name": "Nashville, TN (Davidson)",
        "state_abbr": "TN",
        "fips": ["47037"],
        "description": "Davidson County healthcare, music, corporate, and logistics hub.",
    },
    {
        "id": "austin",
        "name": "Austin, TX (Travis)",
        "state_abbr": "TX",
        "fips": ["48453"],
        "description": "Travis County software, semiconductor, and innovation hub.",
    },
    {
        "id": "silicon_valley",
        "name": "Silicon Valley, CA (Santa Clara)",
        "state_abbr": "CA",
        "fips": ["06085"],
        "description": "Santa Clara County semiconductor, AI, and venture-scale tech core.",
    },
    {
        "id": "manhattan",
        "name": "Manhattan, NY (New York County)",
        "state_abbr": "NY",
        "fips": ["36061"],
        "description": "New York County global finance, media, and professional services core.",
    },
    {
        "id": "dc",
        "name": "Washington, DC",
        "state_abbr": "DC",
        "fips": ["11001"],
        "description": "District of Columbia federal, legal, consulting, and policy economy.",
    },
    {
        "id": "charlotte",
        "name": "Charlotte Core, NC (Mecklenburg)",
        "state_abbr": "NC",
        "fips": ["37119"],
        "description": "Mecklenburg County banking, corporate & logistics hub.",
    },
    {
        "id": "triad",
        "name": "Piedmont Triad, NC (Guilford, Forsyth, Randolph)",
        "state_abbr": "NC",
        "fips": ["37081", "37067", "37151"],
        "description": "Piedmont Triad manufacturing and clean-energy corridor.",
    },
    {
        "id": "nc",
        "name": "North Carolina Statewide",
        "state_abbr": "NC",
        "fips": ["37000"],
        "description": "Full North Carolina statewide economy (100 counties).",
    },
]

HH_BRACKET_SPEC: tuple[tuple[str, str], ...] = (
    ("hh_lt_15k", "<$15k"),
    ("hh_15k_30k", "$15k–30k"),
    ("hh_30k_40k", "$30k–40k"),
    ("hh_40k_50k", "$40k–50k"),
    ("hh_50k_75k", "$50k–75k"),
    ("hh_75k_100k", "$75k–100k"),
    ("hh_100k_150k", "$100k–150k"),
    ("hh_150k_200k", "$150k–200k"),
    ("hh_200k_plus", "$200k+"),
)


# ---------------------------------------------------------------------------
# Request / Response Models for AI-Age Endpoints
# ---------------------------------------------------------------------------


class ScenarioRunOverrides(BaseModel):
    """Optional parameter overrides when executing a preset scenario."""

    fips: list[str] | None = Field(
        default=None,
        description="Optional override for origin 5-digit county FIPS code(s).",
    )
    mrio_fips: list[str] | None = Field(
        default=None,
        description="Optional override for MRIO spillover county FIPS codes.",
    )
    rpc_method: RPCMethod | None = Field(
        default=None,
        description="Optional override for RPC methodology.",
    )
    include_environment: bool = True


class NLShockRequest(BaseModel):
    """Payload for deterministic natural-language economic shock execution."""

    prompt: str = Field(
        ...,
        min_length=2,
        description="Plain-English shock prompt (e.g., '$250M biotech expansion in Durham County').",
    )
    execute: bool = Field(
        default=True,
        description="When true, execute the parsed shock via the regional SAM solver.",
    )
    include_uncertainty: bool | None = Field(
        default=None,
        description="Optional override to force Monte Carlo 90% CI on or off.",
    )
    mc_draws: int = Field(default=80, ge=20, le=500)


class NLShockResponse(BaseModel):
    """Structured parse audit + optional SAM execution result for ``/api/v1/nl-shock``."""

    prompt: str
    parsed_ok: bool
    confidence: float
    selected_sector: dict[str, Any] | None = None
    sector_matches: list[dict[str, Any]] = Field(default_factory=list)
    region: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    parsed: dict[str, Any]
    result_type: str | None = None
    result: dict[str, Any] | None = None


class ContributionRequest(BaseModel):
    """Payload for exact HEM / Modified-SAM Industry Contribution Analysis."""

    fips: list[str] = Field(
        ...,
        min_length=1,
        description="One or more 5-digit county FIPS codes (or state FIPS ending in 000).",
    )
    sector_codes: list[str] = Field(
        ...,
        min_length=1,
        description="One or more BEA 402 detail industry codes to extract.",
    )
    rpc_method: RPCMethod = "gravity"
    flq_delta: float = Field(default=0.25, gt=0.0, lt=1.0, allow_inf_nan=False)
    include_environment: bool = True
    top_n: int = Field(default=15, ge=1, le=100)


class LifecycleRunRequest(BaseModel):
    """Payload for ``POST /api/v1/lifecycle`` supporting built-in presets or custom requests."""

    preset_id: str | None = Field(
        default=None,
        description="Built-in lifecycle preset ID (e.g., 'ai_datacenter_10yr').",
    )
    request: LifecycleRequest | None = Field(
        default=None,
        description="Custom LifecycleRequest specification (mutually exclusive with preset_id).",
    )
    fips: list[str] | None = Field(
        default=None,
        description="Optional override for target 5-digit county/state FIPS code(s).",
    )
    rpc_method: RPCMethod | None = Field(
        default=None,
        description="Optional override for RPC methodology.",
    )
    discount_rate: float = Field(
        default=0.035,
        ge=0.0,
        le=0.25,
        allow_inf_nan=False,
        description="Annual real social discount rate for NPV (default 3.5% real).",
    )
    apply_crowding_out: bool = Field(
        default=True,
        description="Enable CGE-Lite labor-market crowding-out supply constraint trajectory.",
    )
    unemployment_rate: float = Field(
        default=0.038,
        ge=0.005,
        le=0.35,
        allow_inf_nan=False,
        description="Regional unemployment rate for CGE-Lite crowding-out (default 3.8%).",
    )
    include_environment: bool | None = Field(
        default=None,
        description="Optional override to toggle EPA USEEIO v1.3.0 carbon trajectory.",
    )


# ---------------------------------------------------------------------------
# Cached Read-Only Federal Data Accessors (DuckDB over Parquet + JSON)
# ---------------------------------------------------------------------------


def _sql_path(path: Path) -> str:
    return str(path).replace("'", "''")


@lru_cache(maxsize=1)
def _load_vintages() -> dict[str, str]:
    vintages: dict[str, str] = {}
    if NATIONAL_SUMMARY_META_JSON.exists():
        raw_nat = json.loads(NATIONAL_SUMMARY_META_JSON.read_text(encoding="utf-8"))
        nat_v = raw_nat.get("vintages", {})
        if nat_v.get("bea_detail_io"):
            vintages["bea_national_io"] = "BEA 2017 Benchmark (402) RAS-updated to 2025 Summary"
        if nat_v.get("bls_qcew"):
            vintages["bls_qcew_national"] = str(nat_v["bls_qcew"])
    if COUNTY_UNSUPPRESS_REPORT_JSON.exists():
        raw_rep = json.loads(COUNTY_UNSUPPRESS_REPORT_JSON.read_text(encoding="utf-8"))
        for k, v in raw_rep.get("data_vintages", {}).items():
            vintages[str(k)] = str(v)
    vintages.setdefault(
        "epa_useeio",
        "US EPA Supply Chain GHG Emission Factors v1.3.0 (2025 USD)",
    )
    return vintages


@lru_cache(maxsize=1)
def _load_state_registry() -> dict[str, dict[str, Any]]:
    """Load built state entries from ``state_registry.json`` (sorted by 2-letter USPS abbr)."""
    states: dict[str, dict[str, Any]] = {}
    if STATE_REGISTRY_JSON.exists():
        raw = json.loads(STATE_REGISTRY_JSON.read_text(encoding="utf-8"))
        for key, entry in (raw.get("states") or {}).items():
            abbr = str(entry.get("state_abbr") or key).strip().upper()
            states[abbr] = dict(entry)
            states[abbr]["state_abbr"] = abbr
    if not states and COUNTY_MACRO_PARQUET.exists():
        states["NC"] = {
            "state_abbr": "NC",
            "state_fips": "37",
            "state_name": "North Carolina",
            "artifacts": {
                "industry": str(COUNTY_INDUSTRY_PARQUET.relative_to(ROOT_DIR)),
                "macro": str(COUNTY_MACRO_PARQUET.relative_to(ROOT_DIR)),
                "commuting": str(COUNTY_COMMUTING_PARQUET.relative_to(ROOT_DIR)),
                "households": str(COUNTY_HOUSEHOLDS_PARQUET.relative_to(ROOT_DIR)),
                "report": str(COUNTY_UNSUPPRESS_REPORT_JSON.relative_to(ROOT_DIR)),
            },
        }
    return dict(sorted(states.items()))


def _state_artifact_path(state_abbr: str, key: str) -> Path | None:
    """Resolve an artifact path (macro, industry, commuting, households, report) for a state."""
    reg = _load_state_registry()
    entry = reg.get(state_abbr.upper())
    if entry:
        rel = (entry.get("artifacts") or {}).get(key)
        if rel:
            cand = ROOT_DIR / rel
            if cand.exists():
                return cand
    st_low = state_abbr.lower()
    fallback_globs = {
        "macro": f"county_macro_{st_low}_*.parquet",
        "industry": f"county_industry_{st_low}_*.parquet",
        "commuting": f"county_commuting_{st_low}_*.parquet",
        "households": f"county_households_{st_low}_*.parquet",
        "report": f"county_unsuppress_report_{st_low}.json",
    }
    pat = fallback_globs.get(key)
    if pat:
        matches = sorted(PROCESSED_DIR.glob(pat))
        if matches:
            return matches[-1]
    return None


def _state_abbr_for_fips(fips: str) -> str | None:
    prefix = str(fips).strip().zfill(5)[:2]
    for abbr, entry in _load_state_registry().items():
        if str(entry.get("state_fips", "")).zfill(2) == prefix:
            return abbr
    return None


@lru_cache(maxsize=1)
def _load_us_master_county_count() -> int:
    target = US_MASTER_COUNTIES_PARQUET if US_MASTER_COUNTIES_PARQUET.exists() else COUNTY_GEO_PARQUET
    if not target.exists():
        return 0
    con = duckdb.connect()
    try:
        return int(con.execute(f"SELECT COUNT(*) FROM read_parquet('{_sql_path(target)}')").fetchone()[0])
    finally:
        con.close()


@lru_cache(maxsize=16)
def _load_unsuppress_report(state_abbr: str = "NC") -> dict[str, Any]:
    path = _state_artifact_path(state_abbr, "report")
    if path is None or not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _load_sectors_catalog() -> list[dict[str, Any]]:
    if not NATIONAL_SECTORS_PARQUET.exists():
        raise FileNotFoundError(
            f"National sectors catalog missing ({NATIONAL_SECTORS_PARQUET}). "
            "Run `uv run opensam build --state NC` first."
        )
    cols = [
        "code",
        "name",
        "summary_code",
        "sector_group",
        "national_output_m",
        "national_va_m",
        "national_comp_m",
        "national_topi_m",
        "national_gos_m",
        "national_employment",
        "jobs_per_million_output",
        "labor_income_per_output",
        "va_per_output",
        "topi_per_output",
        "pce_share",
    ]
    con = duckdb.connect()
    try:
        rows = con.execute(
            f"SELECT {', '.join(cols)} FROM read_parquet('{_sql_path(NATIONAL_SECTORS_PARQUET)}') "
            "ORDER BY code"
        ).fetchall()
    finally:
        con.close()

    sectors: list[dict[str, Any]] = []
    for row in rows:
        rec = dict(zip(cols, row, strict=True))
        sectors.append(
            {
                "code": str(rec["code"]),
                "name": str(rec["name"]),
                "summary_code": str(rec["summary_code"]),
                "sector_group": str(rec["sector_group"]),
                "national_output_m": float(rec["national_output_m"]),
                "national_va_m": float(rec["national_va_m"]),
                "national_comp_m": float(rec["national_comp_m"]),
                "national_topi_m": float(rec["national_topi_m"]),
                "national_gos_m": float(rec["national_gos_m"]),
                "national_employment": float(rec["national_employment"]),
                "jobs_per_million_output": float(rec["jobs_per_million_output"]),
                "labor_income_per_output": float(rec["labor_income_per_output"]),
                "va_per_output": float(rec["va_per_output"]),
                "topi_per_output": float(rec["topi_per_output"]),
                "pce_share": float(rec["pce_share"]),
            }
        )
    return sectors


@lru_cache(maxsize=1)
def _load_counties_catalog() -> list[dict[str, Any]]:
    cols = [
        "fips",
        "name",
        "year",
        "gdp_2025_k",
        "personal_income_2025_k",
        "population_2025",
        "earnings_place_of_work_2025_k",
        "social_insurance_2025_k",
        "residence_adj_2025_k",
        "net_earnings_residence_2025_k",
        "wages_salaries_2025_k",
        "supplements_2025_k",
        "proprietors_income_2025_k",
        "total_emp_2022",
        "wage_salary_emp_2022",
        "proprietors_emp_2022",
        "gov_emp_2022",
        "proprietor_emp_multiplier",
        "effective_social_ins_rate",
        "lodes_commute_retention_rate",
        "lodes_jobs_retention_rate",
        "lodes_total_workplace_jobs",
    ]
    registry = _load_state_registry()
    if not registry:
        return []
    if not COUNTY_GEO_PARQUET.exists():
        raise FileNotFoundError(
            f"US county geography artifact missing ({COUNTY_GEO_PARQUET}). "
            "Run `uv run opensam build --state NC` first."
        )
    geo_path = _sql_path(COUNTY_GEO_PARQUET)

    con = duckdb.connect()
    try:
        # Load county centroids + state-average centroids for statewide (*000) rows
        geo_rows = con.execute(
            f"SELECT fips, state_abbr, lat, lon FROM read_parquet('{geo_path}')"
        ).fetchall()
        geo_by_fips: dict[str, tuple[str, float, float]] = {}
        state_coords: dict[str, list[tuple[float, float]]] = {}
        for g_fips, g_st, g_lat, g_lon in geo_rows:
            if g_lat is None or g_lon is None:
                continue
            gf = str(g_fips).zfill(5)
            gst = str(g_st).upper()
            lat_f, lon_f = float(g_lat), float(g_lon)
            geo_by_fips[gf] = (gst, lat_f, lon_f)
            state_coords.setdefault(gst, []).append((lat_f, lon_f))

        state_centroids: dict[str, tuple[float, float]] = {
            st: (
                round(sum(pt[0] for pt in pts) / len(pts), 6),
                round(sum(pt[1] for pt in pts) / len(pts), 6),
            )
            for st, pts in state_coords.items()
            if pts
        }

        counties: list[dict[str, Any]] = []
        seen_fips: set[str] = set()
        for st_abbr in sorted(registry.keys()):
            macro_path = _state_artifact_path(st_abbr, "macro")
            if macro_path is None or not macro_path.exists():
                continue
            rows = con.execute(
                f"SELECT {', '.join(cols)} FROM read_parquet('{_sql_path(macro_path)}')"
            ).fetchall()
            for row in rows:
                rec = dict(zip(cols, row, strict=True))
                fips = str(rec["fips"]).zfill(5)
                if fips in seen_fips:
                    continue
                seen_fips.add(fips)

                if fips in geo_by_fips:
                    _, lat_val, lon_val = geo_by_fips[fips]
                else:
                    lat_val, lon_val = state_centroids.get(st_abbr, (39.8283, -98.5795))

                gdp_k = float(rec["gdp_2025_k"])
                pi_k = float(rec["personal_income_2025_k"])
                earn_k = float(rec["earnings_place_of_work_2025_k"])
                counties.append(
                    {
                        "fips": fips,
                        "state_abbr": st_abbr,
                        "name": str(rec["name"]),
                        "year": int(rec["year"]),
                        "lat": round(lat_val, 6),
                        "lon": round(lon_val, 6),
                        "gdp_2025_k": gdp_k,
                        "gdp_2025_m": round(gdp_k / 1000.0, 3),
                        "gdp_2025_usd": round(gdp_k * 1000.0, 2),
                        "personal_income_2025_k": pi_k,
                        "personal_income_2025_m": round(pi_k / 1000.0, 3),
                        "personal_income_2025_usd": round(pi_k * 1000.0, 2),
                        "earnings_place_of_work_2025_k": earn_k,
                        "earnings_place_of_work_2025_usd": round(earn_k * 1000.0, 2),
                        "social_insurance_2025_usd": round(
                            float(rec["social_insurance_2025_k"]) * 1000.0, 2
                        ),
                        "residence_adj_2025_usd": round(
                            float(rec["residence_adj_2025_k"]) * 1000.0, 2
                        ),
                        "net_earnings_residence_2025_usd": round(
                            float(rec["net_earnings_residence_2025_k"]) * 1000.0, 2
                        ),
                        "wages_salaries_2025_usd": round(
                            float(rec["wages_salaries_2025_k"]) * 1000.0, 2
                        ),
                        "supplements_2025_usd": round(
                            float(rec["supplements_2025_k"]) * 1000.0, 2
                        ),
                        "proprietors_income_2025_usd": round(
                            float(rec["proprietors_income_2025_k"]) * 1000.0, 2
                        ),
                        "population_2025": float(rec["population_2025"]),
                        "total_emp_2022": float(rec["total_emp_2022"]),
                        "wage_salary_emp_2022": float(rec["wage_salary_emp_2022"]),
                        "proprietors_emp_2022": float(rec["proprietors_emp_2022"]),
                        "gov_emp_2022": float(rec["gov_emp_2022"]),
                        "proprietor_emp_multiplier": float(rec["proprietor_emp_multiplier"]),
                        "effective_social_ins_rate": float(rec["effective_social_ins_rate"]),
                        "lodes_commute_retention_rate": float(rec["lodes_commute_retention_rate"]),
                        "lodes_jobs_retention_rate": float(rec["lodes_jobs_retention_rate"]),
                        "lodes_total_workplace_jobs": int(rec["lodes_total_workplace_jobs"]),
                    }
                )
    finally:
        con.close()

    counties.sort(key=lambda c: (0 if c["fips"].endswith("000") else 1, -c["gdp_2025_k"]))
    return counties


def _normalize_api_fips_list(fips_raw: list[str], field_name: str = "fips") -> list[str]:
    cleaned: list[str] = []
    for item in fips_raw:
        s = str(item).strip()
        if not s or not s.isdigit() or len(s) > 5:
            raise ValueError(f"Invalid 5-digit FIPS code in '{field_name}': {item!r}")
        cleaned.append(s.zfill(5))
    if not cleaned:
        raise ValueError(f"'{field_name}' must contain at least one 5-digit FIPS code.")
    return list(dict.fromkeys(cleaned))


def _build_county_audit(fips_raw: str) -> dict[str, Any]:
    raw_s = str(fips_raw).strip()
    if not raw_s or not raw_s.isdigit() or len(raw_s) > 5:
        raise HTTPException(status_code=404, detail=f"County or state FIPS '{fips_raw}' not found.")
    fips = raw_s.zfill(5)
    counties_by_fips = {c["fips"]: c for c in _load_counties_catalog()}
    macro = counties_by_fips.get(fips)
    if macro is None:
        raise HTTPException(status_code=404, detail=f"County or state FIPS '{fips}' not found.")

    state_abbr = str(macro.get("state_abbr") or _state_abbr_for_fips(fips) or "NC").upper()
    is_statewide = fips.endswith("000")
    state_prefix = fips[:2]

    comm_file = _state_artifact_path(state_abbr, "commuting") or COUNTY_COMMUTING_PARQUET
    hh_file = _state_artifact_path(state_abbr, "households") or COUNTY_HOUSEHOLDS_PARQUET
    ind_file = _state_artifact_path(state_abbr, "industry") or COUNTY_INDUSTRY_PARQUET

    con = duckdb.connect()
    try:
        # 1. Top LODES8 commuting partners (home counties of people working in fips)
        comm_path = _sql_path(comm_file)
        geo_path = _sql_path(COUNTY_GEO_PARQUET)
        if is_statewide:
            total_comm_jobs = con.execute(
                f"SELECT COALESCE(SUM(jobs_total), 0) FROM read_parquet('{comm_path}') "
                "WHERE work_fips LIKE ?",
                [f"{state_prefix}%"],
            ).fetchone()[0]
            partner_rows = con.execute(
                f"""
                SELECT
                    c.home_fips,
                    COALESCE(g.name, c.home_fips) AS home_name,
                    COALESCE(g.state_abbr, '') AS state_abbr,
                    SUM(c.jobs_total) AS jobs_total
                FROM read_parquet('{comm_path}') c
                LEFT JOIN read_parquet('{geo_path}') g ON c.home_fips = g.fips
                WHERE c.work_fips LIKE ?
                GROUP BY c.home_fips, g.name, g.state_abbr
                ORDER BY jobs_total DESC
                LIMIT 10
                """,
                [f"{state_prefix}%"],
            ).fetchall()
        else:
            total_comm_jobs = con.execute(
                f"SELECT COALESCE(SUM(jobs_total), 0) FROM read_parquet('{comm_path}') "
                "WHERE work_fips = ?",
                [fips],
            ).fetchone()[0]
            partner_rows = con.execute(
                f"""
                SELECT
                    c.home_fips,
                    COALESCE(g.name, c.home_fips) AS home_name,
                    COALESCE(g.state_abbr, '') AS state_abbr,
                    c.jobs_total
                FROM read_parquet('{comm_path}') c
                LEFT JOIN read_parquet('{geo_path}') g ON c.home_fips = g.fips
                WHERE c.work_fips = ?
                ORDER BY c.jobs_total DESC
                LIMIT 10
                """,
                [fips],
            ).fetchall()

        denom_jobs = float(total_comm_jobs or 0)
        top_commuting_partners: list[dict[str, Any]] = []
        for home_fips, home_name, st_abbr, jobs_tot in partner_rows:
            hf = str(home_fips).zfill(5)
            display_name = f"{home_name}, {st_abbr}" if st_abbr else str(home_name)
            j_int = int(jobs_tot)
            share = (j_int / denom_jobs) if denom_jobs > 0 else 0.0
            top_commuting_partners.append(
                {
                    "home_fips": hf,
                    "name": display_name,
                    "state_abbr": str(st_abbr),
                    "jobs_total": j_int,
                    "share": round(share, 6),
                    "share_pct": round(share * 100.0, 2),
                    "is_resident": hf == fips if not is_statewide else hf.startswith(state_prefix),
                }
            )

        # 2. 9-Bracket ACS5 2024 household income distribution
        hh_path = _sql_path(hh_file)
        hh_keys = [k for k, _ in HH_BRACKET_SPEC]
        if is_statewide:
            sum_exprs = ", ".join(f"SUM({k})" for k in hh_keys)
            hh_row = con.execute(
                f"""
                SELECT
                    SUM(population),
                    SUM(agg_household_income),
                    SUM(total_households),
                    SUM(median_income_approx * total_households) / NULLIF(SUM(total_households), 0),
                    {sum_exprs}
                FROM read_parquet('{hh_path}')
                WHERE fips LIKE ?
                """,
                [f"{state_prefix}%"],
            ).fetchone()
        else:
            sel_exprs = ", ".join(hh_keys)
            hh_row = con.execute(
                f"""
                SELECT
                    population,
                    agg_household_income,
                    total_households,
                    median_income_approx,
                    {sel_exprs}
                FROM read_parquet('{hh_path}')
                WHERE fips = ?
                """,
                [fips],
            ).fetchone()

        households: dict[str, Any] = {}
        household_brackets: list[dict[str, Any]] = []
        if hh_row is not None and hh_row[2] is not None:
            tot_hh = int(hh_row[2])
            households = {
                "population": int(hh_row[0] or 0),
                "agg_household_income": round(float(hh_row[1] or 0.0), 2),
                "total_households": tot_hh,
                "median_income_approx": round(float(hh_row[3] or 0.0), 2),
            }
            for idx, (col_key, label) in enumerate(HH_BRACKET_SPEC):
                cnt = int(hh_row[4 + idx] or 0)
                households[col_key] = cnt
                household_brackets.append(
                    {
                        "key": col_key,
                        "label": label,
                        "count": cnt,
                        "share": round((cnt / tot_hh) if tot_hh > 0 else 0.0, 6),
                    }
                )

        # 3. Industry reconciliation counts from state's county_industry_{st}_2025.parquet
        ind_path = _sql_path(ind_file)
        if is_statewide:
            ind_row = con.execute(
                f"""
                SELECT
                    COUNT(*),
                    SUM(CASE WHEN was_suppressed THEN 1 ELSE 0 END),
                    SUM(employment),
                    SUM(wages_usd),
                    SUM(labor_income_usd)
                FROM read_parquet('{ind_path}')
                WHERE fips LIKE ?
                """,
                [f"{state_prefix}%"],
            ).fetchone()
        else:
            ind_row = con.execute(
                f"""
                SELECT
                    COUNT(*),
                    SUM(CASE WHEN was_suppressed THEN 1 ELSE 0 END),
                    SUM(employment),
                    SUM(wages_usd),
                    SUM(labor_income_usd)
                FROM read_parquet('{ind_path}')
                WHERE fips = ?
                """,
                [fips],
            ).fetchone()
    finally:
        con.close()

    # 4. LP Unsuppression diagnostics from county_unsuppress_report_{st}.json
    report = _load_unsuppress_report(state_abbr)
    unsuppression: dict[str, Any] | None = None
    spotlight = report.get("spotlight", {})
    all_qcew = report.get("all_qcew_counties", {})
    if fips in spotlight and isinstance(spotlight[fips].get("unsuppression"), dict):
        unsuppression = dict(spotlight[fips]["unsuppression"])
    elif fips in all_qcew and isinstance(all_qcew[fips], dict):
        unsuppression = dict(all_qcew[fips])
    elif ind_row and ind_row[0]:
        n_total = int(ind_row[0])
        n_lp = int(ind_row[1] or 0)
        summary = report.get("summary", {})
        unsuppression = {
            "fips": fips,
            "mode": "cbp_2023_lp",
            "n_total_cells": n_total,
            "n_disclosed_qcew": 0,
            "n_unsuppressed_lp": n_lp,
            "suppression_share_before": round(n_lp / max(n_total, 1), 6),
            "emp_reconciliation_pct": float(summary.get("mean_cbp_emp_reconciliation_pct", 100.0)),
            "wages_reconciliation_pct": 100.0,
            "lp_status": "optimal",
            "bounds_violations": 0,
        }

    reconciliation: dict[str, Any] = {}
    if ind_row and ind_row[0]:
        bea_earn_usd = macro["earnings_place_of_work_2025_usd"]
        sum_li = float(ind_row[4] or 0.0)
        reconciliation = {
            "n_naics_rows": int(ind_row[0]),
            "n_unsuppressed_rows": int(ind_row[1] or 0),
            "reconciled_employment_2025": round(float(ind_row[2] or 0.0), 2),
            "reconciled_wages_2025_usd": round(float(ind_row[3] or 0.0), 2),
            "reconciled_labor_income_2025_usd": round(sum_li, 2),
            "labor_income_vs_bea_pct": round(
                (sum_li / bea_earn_usd * 100.0) if bea_earn_usd > 0 else 0.0, 4
            ),
        }

    vintages = dict(_load_vintages())
    for k, v in report.get("data_vintages", {}).items():
        vintages[str(k)] = str(v)

    return {
        "fips": fips,
        "state_abbr": state_abbr,
        "name": macro["name"],
        "year": macro["year"],
        "macro": macro,
        "lodes_commute_retention_rate": macro["lodes_commute_retention_rate"],
        "unsuppression": unsuppression,
        "industry_reconciliation": reconciliation,
        "top_commuting_partners": top_commuting_partners,
        "households": households,
        "household_brackets": household_brackets,
        "data_vintages": vintages,
    }


# ---------------------------------------------------------------------------
# FastAPI Application Factory
# ---------------------------------------------------------------------------


def create_app() -> FastAPI:
    """Create and configure the OpenSAM FastAPI application."""
    application = FastAPI(
        title="OpenSAM API",
        version=__version__,
        description=(
            "Clean-room open-source US regional Input-Output & 9-bracket Social "
            "Accounting Matrix (SAM) engine built on public federal accounts "
            "(BEA 402-sector I-O RAS-updated to 2025, BLS QCEW 2025, Census "
            "CBP/LODES8/ACS, US EPA USEEIO v1.3.0)."
        ),
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ---- Static Editorial Web Studio & AI Discovery Endpoints ----

    @application.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        path = WEB_DIR / "index.html"
        if not path.exists():
            raise HTTPException(status_code=404, detail="Web Studio index.html not found.")
        return FileResponse(path, media_type="text/html")

    @application.get("/styles.css", include_in_schema=False)
    def serve_styles() -> FileResponse:
        path = WEB_DIR / "styles.css"
        if not path.exists():
            raise HTTPException(status_code=404, detail="styles.css not found.")
        return FileResponse(path, media_type="text/css")

    @application.get("/app.js", include_in_schema=False)
    def serve_app_js() -> FileResponse:
        path = WEB_DIR / "app.js"
        if not path.exists():
            raise HTTPException(status_code=404, detail="app.js not found.")
        return FileResponse(path, media_type="application/javascript")

    @application.get("/llms.txt", response_class=PlainTextResponse, tags=["AI Discovery"])
    def serve_llms_txt() -> PlainTextResponse:
        if not LLMS_TXT_PATH.exists():
            raise HTTPException(status_code=404, detail="llms.txt not found.")
        return PlainTextResponse(
            LLMS_TXT_PATH.read_text(encoding="utf-8"),
            media_type="text/plain; charset=utf-8",
        )

    # ---- Core v1 REST Endpoints ----

    @application.get("/api/v1/health", tags=["System"])
    def get_health() -> dict[str, Any]:
        if not NATIONAL_SECTORS_PARQUET.exists():
            return {
                "status": "uninitialized",
                "version": __version__,
                "n_sectors": 0,
                "n_states": 0,
                "built_states": [],
                "n_counties": 0,
                "us_master_counties": 0,
                "vintages": _load_vintages(),
                "message": "Federal data artifacts not built yet. Run `uv run opensam build --state NC`.",
            }
        sectors = _load_sectors_catalog()
        counties = _load_counties_catalog()
        built_states = sorted(_load_state_registry().keys())
        n_counties = sum(1 for c in counties if not c["fips"].endswith("000"))
        return {
            "status": "ok",
            "version": __version__,
            "n_sectors": len(sectors),
            "n_states": len(built_states),
            "built_states": built_states,
            "n_counties": n_counties,
            "us_master_counties": _load_us_master_county_count(),
            "vintages": _load_vintages(),
        }

    @application.get("/api/v1/regions", tags=["Catalog"])
    def get_regions(
        state: Annotated[
            str | None,
            Query(
                description=(
                    "Optional 2-letter built state filter (CA, DC, NC, NY, TN, TX) or 'ALL' "
                    "(default returns all built states)."
                ),
            ),
        ] = None,
    ) -> dict[str, Any]:
        built_states = sorted(_load_state_registry().keys())
        try:
            counties = _load_counties_catalog()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        presets = REGION_PRESETS

        if state is not None and state.strip():
            st_norm = state.strip().upper()
            if st_norm != "ALL":
                if st_norm not in built_states:
                    raise HTTPException(
                        status_code=404,
                        detail=(
                            f"State '{st_norm}' is not built. "
                            f"Available built states: {', '.join(built_states)}"
                        ),
                    )
                counties = [c for c in counties if c["state_abbr"] == st_norm]
                presets = [p for p in REGION_PRESETS if p.get("state_abbr") == st_norm]

        return {
            "built_states": built_states,
            "n_states": len(built_states),
            "presets": presets,
            "counties": counties,
        }

    @application.get("/api/v1/sectors", tags=["Catalog"])
    def get_sectors(
        q: Annotated[
            str | None,
            Query(
                description="Optional case-insensitive filter across code, name, or sector group.",
            ),
        ] = None,
        group: Annotated[
            str | None,
            Query(description="Optional case-insensitive filter on BEA sector group."),
        ] = None,
    ) -> dict[str, Any]:
        try:
            sectors = _load_sectors_catalog()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if q:
            needle = q.strip().lower()
            sectors = [
                s
                for s in sectors
                if needle in s["code"].lower()
                or needle in s["name"].lower()
                or needle in s["sector_group"].lower()
                or needle in s["summary_code"].lower()
            ]
        if group:
            g_needle = group.strip().lower()
            sectors = [s for s in sectors if g_needle in s["sector_group"].lower()]
        return {"sectors": sectors}

    @application.post("/api/v1/shock", response_model=ShockResult, tags=["Engine"])
    def post_shock(request: ShockRequest) -> ShockResult:
        try:
            return solve_shock(request)
        except (KeyError, ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.post(
        "/api/v1/contribution",
        response_model=ContributionResult,
        tags=["Engine"],
    )
    def post_contribution(body: ContributionRequest) -> ContributionResult:
        try:
            fips_list = _normalize_api_fips_list(body.fips, "fips")
            sector_list = [str(s).strip() for s in body.sector_codes if str(s).strip()]
            if not sector_list:
                raise ValueError("'sector_codes' must contain at least one non-empty BEA 402 code.")
            return run_industry_contribution(
                fips=fips_list,
                sector_codes=sector_list,
                rpc_method=body.rpc_method,
                flq_delta=body.flq_delta,
                include_environment=body.include_environment,
                top_n=body.top_n,
            )
        except (KeyError, ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.get("/api/v1/lifecycle/presets", tags=["Lifecycle"])
    def get_lifecycle_presets() -> dict[str, Any]:
        presets = list_lifecycle_presets()
        return {
            "count": len(presets),
            "presets": presets,
        }

    @application.post(
        "/api/v1/lifecycle",
        response_model=LifecycleResult,
        tags=["Lifecycle"],
    )
    def post_lifecycle(body: LifecycleRunRequest) -> LifecycleResult:
        if body.preset_id and body.request is not None:
            raise HTTPException(
                status_code=400,
                detail="Provide either 'preset_id' or 'request', not both.",
            )
        if not body.preset_id and body.request is None:
            available = ", ".join(sorted(LIFECYCLE_PRESETS))
            raise HTTPException(
                status_code=400,
                detail=f"Provide 'preset_id' (one of: {available}) or a custom 'request'.",
            )

        if body.preset_id:
            if body.preset_id not in LIFECYCLE_PRESETS:
                available = ", ".join(sorted(LIFECYCLE_PRESETS))
                raise HTTPException(
                    status_code=404,
                    detail=f"Unknown lifecycle preset '{body.preset_id}'. Available: {available}",
                )
            spec = get_lifecycle_preset(body.preset_id)
        else:
            assert body.request is not None
            spec = body.request.model_copy(deep=True)

        try:
            if body.fips is not None:
                spec.fips = _normalize_api_fips_list(body.fips, "fips")
            if body.rpc_method is not None:
                spec.rpc_method = body.rpc_method
            if "discount_rate" in body.model_fields_set:
                spec.discount_rate = float(body.discount_rate)
            if "apply_crowding_out" in body.model_fields_set:
                spec.include_supply_constraint = bool(body.apply_crowding_out)
            if "unemployment_rate" in body.model_fields_set:
                cfg_data = spec.crowding_out_config.model_dump()
                cfg_data["unemployment_rate"] = float(body.unemployment_rate)
                spec.crowding_out_config = CrowdingOutConfig.model_validate(cfg_data)
            if body.include_environment is not None:
                spec.include_environment = bool(body.include_environment)

            spec = LifecycleRequest.model_validate(spec.model_dump())
            return run_lifecycle_scenario(spec)
        except (KeyError, ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.get(
        "/api/v1/margins/{sector_code}",
        response_model=MarginSplit,
        tags=["Engine"],
    )
    def get_margins(
        sector_code: str,
        demand_channel: Annotated[
            DemandChannel,
            Query(description="BEA final-demand channel: auto, pce, or equipment."),
        ] = "auto",
    ) -> MarginSplit:
        try:
            return get_margin_split(sector_code.strip(), demand_channel=demand_channel)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.get("/api/v1/audit/{fips}", tags=["Audit"])
    def get_county_audit(fips: str) -> dict[str, Any]:
        try:
            return _build_county_audit(fips)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    # ---- AI-Age Composite Scenarios & Natural Language Endpoints ----

    @application.get("/api/v1/scenarios", tags=["Scenarios"])
    def get_scenarios() -> dict[str, Any]:
        presets = list_scenario_presets()
        return {
            "count": len(presets),
            "scenarios": presets,
        }

    @application.post(
        "/api/v1/scenarios/{scenario_id}",
        response_model=CompositeScenarioResult,
        tags=["Scenarios"],
    )
    def post_scenario(
        scenario_id: str,
        overrides: Annotated[ScenarioRunOverrides | None, Body()] = None,
    ) -> CompositeScenarioResult:
        if scenario_id not in SCENARIO_PRESETS:
            available = ", ".join(sorted(SCENARIO_PRESETS))
            raise HTTPException(
                status_code=404,
                detail=f"Unknown scenario_id '{scenario_id}'. Available: {available}",
            )
        scenario = get_scenario_preset(scenario_id)
        include_env = True
        try:
            if overrides is not None:
                if overrides.fips is not None:
                    scenario.fips = _normalize_api_fips_list(overrides.fips, "fips")
                if overrides.mrio_fips is not None:
                    mrio_clean = (
                        _normalize_api_fips_list(overrides.mrio_fips, "mrio_fips")
                        if overrides.mrio_fips
                        else []
                    )
                    scenario.mrio_fips = [f for f in mrio_clean if f not in set(scenario.fips)]
                if overrides.rpc_method is not None:
                    scenario.rpc_method = overrides.rpc_method
                include_env = overrides.include_environment

            return run_composite_scenario(
                scenario,
                solver_fn=solve_shock,
                include_environment=include_env,
            )
        except (KeyError, ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.post("/api/v1/nl-shock", response_model=NLShockResponse, tags=["AI Native"])
    def post_nl_shock(request: NLShockRequest) -> NLShockResponse:
        try:
            parsed = parse_nl_scenario(request.prompt)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        selected_sector = parsed.get("selected_sector")
        region = parsed.get("region", {})

        sec_conf = float(selected_sector["confidence"]) if selected_sector else 0.0
        reg_conf = float(region.get("confidence", 0.0))
        overall_conf = round(min(sec_conf, reg_conf) if selected_sector else 0.0, 4)

        result_type: str | None = None
        result_payload: dict[str, Any] | None = None

        if request.execute and parsed.get("parsed_ok"):
            try:
                if parsed.get("shock_request") is not None:
                    req_dict = dict(parsed["shock_request"])
                    if request.include_uncertainty is not None:
                        req_dict["include_uncertainty"] = request.include_uncertainty
                    if req_dict.get("include_uncertainty"):
                        req_dict["mc_draws"] = request.mc_draws
                    shock_res = solve_shock(ShockRequest.model_validate(req_dict))
                    result_type = "shock"
                    result_payload = shock_res.model_dump()
                elif parsed.get("composite_scenario") is not None:
                    comp_spec = CompositeScenario.model_validate(parsed["composite_scenario"])
                    comp_res = run_composite_scenario(comp_spec, solver_fn=solve_shock)
                    result_type = "composite_scenario"
                    result_payload = comp_res.model_dump()
            except (KeyError, ValueError, FileNotFoundError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        return NLShockResponse(
            prompt=parsed["prompt"],
            parsed_ok=bool(parsed["parsed_ok"]),
            confidence=overall_conf,
            selected_sector=selected_sector,
            sector_matches=list(parsed.get("sector_matches", [])),
            region=region,
            warnings=list(parsed.get("warnings", [])),
            parsed=parsed,
            result_type=result_type,
            result=result_payload,
        )

    return application


app = create_app()
