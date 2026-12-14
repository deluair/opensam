"""Pure-Python Model Context Protocol (MCP 2024-11-05) Stdio JSON-RPC 2.0 Server.

Zero external MCP dependencies — runs directly via::

    python -m opensam.ai.mcp_server

Compatible out of the box with Claude Code, Antigravity (agy), Cursor, Codex,
and OpenAI Agents SDK. Exposes 7 machine-typed tools and 2 MCP resources
grounded in OpenSAM's verified federal datasets (BEA 2017/2025 I-O, BLS QCEW
2025, Census CBP/LODES8/ACS, US EPA USEEIO v1.3.0).

Also exports ``handle_jsonrpc_message(msg)`` as a deterministic pure function
for direct in-process unit testing without blocking stdin pipes.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
from pydantic import ValidationError

from opensam.ai.nl_parser import parse_nl_scenario, search_sectors
from opensam.ai.scenarios import (
    SCENARIO_PRESETS,
    CompositeScenario,
    SolverFn,
    get_scenario_preset,
    list_scenario_presets,
    run_composite_scenario,
)
from opensam.schemas import (
    COUNTY_INDUSTRY_PARQUET,
    COUNTY_MACRO_PARQUET,
    COUNTY_UNSUPPRESS_REPORT_JSON,
    NATIONAL_SUMMARY_META_JSON,
    PROCESSED_DIR,
    RPCMethod,
    ShockRequest,
)

MCP_PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO: dict[str, str] = {
    "name": "opensam",
    "version": "0.1.0",
}
SERVER_INSTRUCTIONS = (
    "OpenSAM is a clean-room US regional Input-Output & Social Accounting Matrix (SAM) "
    "engine built on public federal accounts (BEA 402-sector I-O RAS-updated to 2025, "
    "BLS QCEW 2025, Census CBP/LODES8/ACS, US EPA USEEIO v1.3.0). Never guess multipliers, "
    "BEA sector codes, or county FIPS codes: call search_bea_sectors, list_regions, or "
    "parse_natural_language_shock first, then run_economic_impact or run_composite_scenario."
)

logger = logging.getLogger("opensam.mcp")


# ---------------------------------------------------------------------------
# Tool & Resource Definitions (MCP 2024-11-05 JSON Schema)
# ---------------------------------------------------------------------------

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "search_bea_sectors",
        "description": (
            "Search all 402 BEA detail industries (2017 Benchmark RAS-updated to 2025) by "
            "keyword, phrase, or BEA code using deterministic synonym + TF-IDF ranking. "
            "Always call this before guessing a BEA sector code."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Industry keyword, phrase, or BEA code (e.g., 'biotech', 'data center', '541511').",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 50,
                    "default": 10,
                    "description": "Maximum number of matched BEA 402 sectors to return.",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "list_regions",
        "description": (
            "List built counties and states available in OpenSAM with BEA 2025 GDP, personal "
            "income, population, employment, and Census LEHD LODES8 2024 commuting retention."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "state": {
                    "type": "string",
                    "description": "Optional 2-letter state abbreviation filter (e.g., 'NC').",
                },
                "query": {
                    "type": "string",
                    "description": "Optional substring filter on county/region name or 5-digit FIPS.",
                },
                "sort_by": {
                    "type": "string",
                    "enum": ["gdp", "population", "employment", "name"],
                    "default": "gdp",
                    "description": "Sort ordering for returned regions.",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 200,
                    "default": 25,
                    "description": "Maximum number of regions to return.",
                },
            },
        },
    },
    {
        "name": "run_economic_impact",
        "description": (
            "Run a full OpenSAM Type I + Type SAM regional economic impact shock with "
            "federal/state/local fiscal taxes, US EPA USEEIO CO2e carbon footprint, "
            "Structural Path Analysis (SPA), optional multi-county MRIO spillovers, and "
            "optional Monte Carlo 90% confidence intervals."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "fips": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "description": "One or more 5-digit county FIPS codes (e.g., ['37183'] or ['37000']).",
                },
                "sector_code": {
                    "type": "string",
                    "description": "Verified BEA 402 detail industry code (e.g., '541511', '325412').",
                },
                "shock_type": {
                    "type": "string",
                    "enum": ["output", "employment", "labor_income"],
                    "default": "output",
                    "description": "Units of amount: USD for output/labor_income, job count for employment.",
                },
                "amount": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "description": "Positive shock magnitude (use run_composite_scenario for negative shocks).",
                },
                "rpc_method": {
                    "type": "string",
                    "enum": ["gravity", "flq", "aflq", "slq"],
                    "default": "gravity",
                    "description": "Regional Purchase Coefficient (RPC) estimation method.",
                },
                "flq_delta": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "exclusiveMaximum": 1,
                    "default": 0.25,
                    "description": "Flegg FLQ convexity parameter delta (used when rpc_method is flq/aflq).",
                },
                "include_mrio": {
                    "type": "boolean",
                    "default": False,
                    "description": "Compute cross-county supply-chain + LODES8 commuting MRIO spillovers.",
                },
                "mrio_fips": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": [],
                    "description": "Additional 5-digit county FIPS codes to track MRIO spillovers into.",
                },
                "include_uncertainty": {
                    "type": "boolean",
                    "default": False,
                    "description": "Run Monte Carlo parameter perturbation for 90% confidence intervals.",
                },
                "mc_draws": {
                    "type": "integer",
                    "minimum": 20,
                    "maximum": 500,
                    "default": 80,
                    "description": "Number of Monte Carlo draws when include_uncertainty is true.",
                },
                "include_paths": {
                    "type": "boolean",
                    "default": True,
                    "description": "Include Structural Path Analysis (Tier 0-3 supply-chain paths).",
                },
                "include_environment": {
                    "type": "boolean",
                    "default": True,
                    "description": "Include US EPA USEEIO v1.3.0 direct & upstream CO2e emissions.",
                },
            },
            "required": ["fips", "sector_code", "amount"],
        },
    },
    {
        "name": "run_composite_scenario",
        "description": (
            "Run a built-in AI-age/policy preset scenario (e.g., 'ai_datacenter_capex', "
            "'ai_datacenter_opex', 'ai_automation_reallocation', 'triangle_biotech_campus', "
            "'ev_battery_supply_chain') OR a custom multi-sector signed scenario (supporting "
            "negative shock legs for layoffs, plant closures, or AI labor displacement)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "preset_id": {
                    "type": "string",
                    "enum": sorted(SCENARIO_PRESETS.keys()),
                    "description": "Built-in verified scenario preset identifier.",
                },
                "scenario": {
                    "type": "object",
                    "description": "Custom CompositeScenario object (provide either preset_id or scenario).",
                    "properties": {
                        "id": {"type": "string"},
                        "name": {"type": "string"},
                        "description": {"type": "string"},
                        "fips": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                        "mrio_fips": {"type": "array", "items": {"type": "string"}},
                        "rpc_method": {
                            "type": "string",
                            "enum": ["gravity", "flq", "aflq", "slq"],
                            "default": "gravity",
                        },
                        "phase_note": {"type": "string"},
                        "legs": {
                            "type": "array",
                            "minItems": 1,
                            "items": {
                                "type": "object",
                                "properties": {
                                    "sector_code": {"type": "string"},
                                    "shock_type": {
                                        "type": "string",
                                        "enum": ["output", "employment", "labor_income"],
                                        "default": "output",
                                    },
                                    "amount": {
                                        "type": "number",
                                        "description": "Signed shock amount (negative allowed).",
                                    },
                                    "label": {"type": "string"},
                                },
                                "required": ["sector_code", "amount"],
                            },
                        },
                    },
                    "required": ["id", "name", "description", "fips", "legs"],
                },
                "fips_override": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional override for preset origin county FIPS.",
                },
                "mrio_fips_override": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional override for preset MRIO spillover county FIPS.",
                },
                "rpc_method_override": {
                    "type": "string",
                    "enum": ["gravity", "flq", "aflq", "slq"],
                    "description": "Optional override for preset RPC method.",
                },
                "include_environment": {
                    "type": "boolean",
                    "default": True,
                },
            },
        },
    },
    {
        "name": "parse_natural_language_shock",
        "description": (
            "Deterministically parse a plain-English economic scenario prompt into verified "
            "county FIPS codes, top-3 candidate BEA 402 sector codes with confidence scores, "
            "signed shock amount/type, MRIO spillover intent, RPC method, and uncertainty flags."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "Natural-language shock description (e.g., '$250M biotech expansion in Durham with Triangle spillovers').",
                },
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "compare_rpc_methods",
        "description": (
            "Compare OpenSAM regional multipliers across all 4 Regional Purchase Coefficient "
            "(RPC) methodologies: Doubly-Constrained Gravity, Flegg FLQ, Augmented FLQ (AFLQ), "
            "and Simple Location Quotient (SLQ)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "fips": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "description": "Origin 5-digit county/state FIPS code(s).",
                },
                "sector_code": {
                    "type": "string",
                    "description": "Verified BEA 402 detail industry code.",
                },
                "shock_type": {
                    "type": "string",
                    "enum": ["output", "employment", "labor_income"],
                    "default": "output",
                },
                "amount": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "default": 100_000_000.0,
                },
                "flq_delta": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "exclusiveMaximum": 1,
                    "default": 0.25,
                },
            },
            "required": ["fips", "sector_code"],
        },
    },
    {
        "name": "get_county_audit",
        "description": (
            "Return full BEA 2025 regional account reconciliation (CAGDP2, CAINC5N, CAEMP25N), "
            "BLS QCEW/CBP EFSY linear-programming unsuppression diagnostics, and Census LEHD "
            "LODES8 2024 commuting retention metrics for a county or state FIPS."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "fips": {
                    "type": "string",
                    "description": "5-digit county or state FIPS code (e.g., '37183', '37063', '37000').",
                },
            },
            "required": ["fips"],
        },
    },
]

MCP_RESOURCES: list[dict[str, str]] = [
    {
        "uri": "opensam://meta/vintages",
        "name": "OpenSAM Federal Data Vintages & Reconciliation Metadata",
        "description": (
            "Authoritative federal dataset vintages (BEA 2017/2025 I-O, BLS QCEW 2025, "
            "Census CBP/LODES8/ACS, EPA USEEIO v1.3.0) and national/county RAS & LP metrics."
        ),
        "mimeType": "application/json",
    },
    {
        "uri": "opensam://presets/scenarios",
        "name": "OpenSAM AI-Age & Policy Composite Scenario Presets",
        "description": (
            "Verified multi-sector and signed counterfactual economic scenarios using real "
            "BEA 402 detail codes and NC county FIPS."
        ),
        "mimeType": "application/json",
    },
]


# ---------------------------------------------------------------------------
# Data & Lazy Solver Helpers
# ---------------------------------------------------------------------------


def _resolve_solver(solver_fn: SolverFn | None = None) -> tuple[SolverFn, str]:
    if solver_fn is not None:
        return solver_fn, "injected_solver_fn"
    from opensam.validation.benchmark import resolve_regional_solver

    fn, ref = resolve_regional_solver()
    if fn is None:
        raise RuntimeError(
            "Regional SAM shock solver is not available yet in opensam.engine. "
            "Non-solver tools (search_bea_sectors, list_regions, parse_natural_language_shock, "
            "get_county_audit) remain fully operational."
        )
    return fn, ref or "opensam.engine"


def _macro_parquet_files(state: str | None = None) -> list[Path]:
    if state:
        st = state.strip().lower()
        cand = PROCESSED_DIR / f"county_macro_{st}_2025.parquet"
        return [cand] if cand.exists() else []
    files = sorted(PROCESSED_DIR.glob("county_macro_*_2025.parquet"))
    if not files and COUNTY_MACRO_PARQUET.exists():
        files = [COUNTY_MACRO_PARQUET]
    return files


def _tool_list_regions(args: dict[str, Any]) -> dict[str, Any]:
    state = args.get("state")
    query = str(args.get("query") or "").strip().lower()
    sort_by = str(args.get("sort_by") or "gdp")
    limit = max(1, min(int(args.get("limit", 25)), 200))

    files = _macro_parquet_files(state)
    if not files:
        return {"count": 0, "regions": [], "note": f"No built macro parquet found for state={state!r}."}

    con = duckdb.connect()
    try:
        rows: list[dict[str, Any]] = []
        cols = [
            "fips",
            "name",
            "year",
            "gdp_2025_k",
            "personal_income_2025_k",
            "population_2025",
            "total_emp_2022",
            "lodes_commute_retention_rate",
            "lodes_jobs_retention_rate",
            "lodes_total_workplace_jobs",
        ]
        cols_sql = ", ".join(cols)
        for path in files:
            escaped = str(path).replace("'", "''")
            for tup in con.execute(f"SELECT {cols_sql} FROM read_parquet('{escaped}')").fetchall():
                rec = dict(zip(cols, tup, strict=True))
                fips = str(rec["fips"]).zfill(5)
                name = str(rec["name"])
                if query and query not in name.lower() and query not in fips:
                    continue
                rows.append(
                    {
                        "fips": fips,
                        "name": name,
                        "year": int(rec["year"]),
                        "gdp_2025_usd": round(float(rec["gdp_2025_k"]) * 1000.0, 2),
                        "personal_income_2025_usd": round(
                            float(rec["personal_income_2025_k"]) * 1000.0, 2
                        ),
                        "population_2025": round(float(rec["population_2025"])),
                        "total_emp_2022": round(float(rec["total_emp_2022"])),
                        "lodes_commute_retention_rate": round(
                            float(rec["lodes_commute_retention_rate"]), 4
                        ),
                        "lodes_jobs_retention_rate": round(
                            float(rec["lodes_jobs_retention_rate"]), 4
                        ),
                        "lodes_total_workplace_jobs": round(
                            float(rec["lodes_total_workplace_jobs"])
                        ),
                    }
                )
    finally:
        con.close()

    if sort_by == "name":
        rows.sort(key=lambda r: r["name"])
    elif sort_by == "population":
        rows.sort(key=lambda r: r["population_2025"], reverse=True)
    elif sort_by == "employment":
        rows.sort(key=lambda r: r["total_emp_2022"], reverse=True)
    else:
        rows.sort(key=lambda r: r["gdp_2025_usd"], reverse=True)

    return {
        "total_matched": len(rows),
        "returned": min(len(rows), limit),
        "sort_by": sort_by,
        "regions": rows[:limit],
    }


def _tool_get_county_audit(args: dict[str, Any]) -> dict[str, Any]:
    fips = str(args.get("fips", "")).strip().zfill(5)
    if not fips or len(fips) != 5 or not fips.isdigit():
        raise ValueError(f"Invalid 5-digit FIPS code: {args.get('fips')!r}")

    con = duckdb.connect()
    try:
        escaped_macro = str(COUNTY_MACRO_PARQUET).replace("'", "''")
        macro_cols = [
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
        row = con.execute(
            f"SELECT {', '.join(macro_cols)} FROM read_parquet('{escaped_macro}') WHERE fips = ?",
            [fips],
        ).fetchone()
        if row is None:
            raise KeyError(f"FIPS '{fips}' not found in {COUNTY_MACRO_PARQUET.name}.")
        macro = dict(zip(macro_cols, row, strict=True))

        # Live industry unsuppression & reconciliation counts from county_industry_nc_2025.parquet
        ind_summary: dict[str, Any] = {}
        if COUNTY_INDUSTRY_PARQUET.exists():
            escaped_ind = str(COUNTY_INDUSTRY_PARQUET).replace("'", "''")
            if fips.endswith("000"):
                ind_row = con.execute(
                    f"""
                    SELECT
                        COUNT(*) AS n_rows,
                        SUM(CASE WHEN was_suppressed THEN 1 ELSE 0 END) AS n_unsuppressed_cells,
                        SUM(employment) AS sum_emp,
                        SUM(wages_usd) AS sum_wages_usd,
                        SUM(labor_income_usd) AS sum_labor_income_usd
                    FROM read_parquet('{escaped_ind}')
                    """
                ).fetchone()
            else:
                ind_row = con.execute(
                    f"""
                    SELECT
                        COUNT(*) AS n_rows,
                        SUM(CASE WHEN was_suppressed THEN 1 ELSE 0 END) AS n_unsuppressed_cells,
                        SUM(employment) AS sum_emp,
                        SUM(wages_usd) AS sum_wages_usd,
                        SUM(labor_income_usd) AS sum_labor_income_usd
                    FROM read_parquet('{escaped_ind}')
                    WHERE fips = ?
                    """,
                    [fips],
                ).fetchone()
            if ind_row and ind_row[0]:
                n_rows, n_unsup, sum_emp, sum_wages, sum_li = ind_row
                bea_earnings_usd = float(macro["earnings_place_of_work_2025_k"]) * 1000.0
                li_ratio = (
                    (float(sum_li) / bea_earnings_usd * 100.0) if bea_earnings_usd > 0 else None
                )
                ind_summary = {
                    "n_naics_industry_rows": int(n_rows),
                    "n_lp_unsuppressed_cells": int(n_unsup or 0),
                    "reconciled_employment_2025": round(float(sum_emp or 0.0), 2),
                    "reconciled_wages_2025_usd": round(float(sum_wages or 0.0), 2),
                    "reconciled_labor_income_2025_usd": round(float(sum_li or 0.0), 2),
                    "labor_income_vs_bea_earnings_pct": (
                        round(li_ratio, 4) if li_ratio is not None else None
                    ),
                }
    finally:
        con.close()

    report_diagnostics: dict[str, Any] | None = None
    data_vintages: dict[str, str] = {}
    state_summary: dict[str, Any] = {}
    if COUNTY_UNSUPPRESS_REPORT_JSON.exists():
        report = json.loads(COUNTY_UNSUPPRESS_REPORT_JSON.read_text(encoding="utf-8"))
        data_vintages = dict(report.get("data_vintages", {}))
        state_summary = dict(report.get("summary", {}))
        if fips in report.get("spotlight", {}):
            report_diagnostics = report["spotlight"][fips]
        elif fips in report.get("all_qcew_counties", {}):
            report_diagnostics = report["all_qcew_counties"][fips]

    return {
        "fips": fips,
        "name": str(macro["name"]),
        "year": int(macro["year"]),
        "bea_2025_accounts": {
            "gdp_2025_usd": round(float(macro["gdp_2025_k"]) * 1000.0, 2),
            "personal_income_2025_usd": round(float(macro["personal_income_2025_k"]) * 1000.0, 2),
            "population_2025": round(float(macro["population_2025"])),
            "earnings_place_of_work_2025_usd": round(
                float(macro["earnings_place_of_work_2025_k"]) * 1000.0, 2
            ),
            "wages_salaries_2025_usd": round(float(macro["wages_salaries_2025_k"]) * 1000.0, 2),
            "supplements_2025_usd": round(float(macro["supplements_2025_k"]) * 1000.0, 2),
            "proprietors_income_2025_usd": round(
                float(macro["proprietors_income_2025_k"]) * 1000.0, 2
            ),
            "residence_adjustment_2025_usd": round(
                float(macro["residence_adj_2025_k"]) * 1000.0, 2
            ),
            "effective_social_ins_rate": round(float(macro["effective_social_ins_rate"]), 6),
            "proprietor_emp_multiplier": round(float(macro["proprietor_emp_multiplier"]), 6),
            "bea_total_emp_2022": round(float(macro["total_emp_2022"])),
        },
        "lodes8_commuting": {
            "commute_retention_rate": round(float(macro["lodes_commute_retention_rate"]), 6),
            "jobs_retention_rate": round(float(macro["lodes_jobs_retention_rate"]), 6),
            "total_workplace_jobs": round(float(macro["lodes_total_workplace_jobs"])),
        },
        "industry_reconciliation": ind_summary,
        "lp_unsuppression_report": report_diagnostics,
        "state_pipeline_summary": {
            "mean_qcew_emp_reconciliation_pct": state_summary.get(
                "mean_qcew_emp_reconciliation_pct"
            ),
            "mean_cbp_emp_reconciliation_pct": state_summary.get("mean_cbp_emp_reconciliation_pct"),
            "total_bounds_violations": state_summary.get("total_bounds_violations"),
        },
        "data_vintages": data_vintages,
    }


def _tool_run_economic_impact(
    args: dict[str, Any],
    solver_fn: SolverFn | None = None,
) -> dict[str, Any]:
    fn, solver_ref = _resolve_solver(solver_fn)
    req = ShockRequest.model_validate(args)
    result = fn(req)
    payload = result.model_dump()
    payload["_solver"] = solver_ref
    return payload


def _tool_run_composite_scenario(
    args: dict[str, Any],
    solver_fn: SolverFn | None = None,
) -> dict[str, Any]:
    fn, _ = _resolve_solver(solver_fn)
    preset_id = args.get("preset_id")
    raw_scenario = args.get("scenario")

    if preset_id and raw_scenario:
        raise ValueError("Provide either 'preset_id' or 'scenario', not both.")
    if not preset_id and not raw_scenario:
        raise ValueError(
            f"Provide 'preset_id' (one of {sorted(SCENARIO_PRESETS)}) or a custom 'scenario'."
        )

    if preset_id:
        scenario = get_scenario_preset(str(preset_id))
        if args.get("fips_override"):
            scenario.fips = [str(f).zfill(5) for f in args["fips_override"]]
        if args.get("mrio_fips_override") is not None:
            scenario.mrio_fips = [str(f).zfill(5) for f in args["mrio_fips_override"]]
        if args.get("rpc_method_override"):
            scenario.rpc_method = args["rpc_method_override"]
    else:
        scenario = CompositeScenario.model_validate(raw_scenario)

    include_env = bool(args.get("include_environment", True))
    res = run_composite_scenario(scenario, solver_fn=fn, include_environment=include_env)
    return res.model_dump()


def _tool_compare_rpc_methods(
    args: dict[str, Any],
    solver_fn: SolverFn | None = None,
) -> dict[str, Any]:
    fn, solver_ref = _resolve_solver(solver_fn)
    fips = [str(f).zfill(5) for f in args["fips"]]
    sector_code = str(args["sector_code"])
    shock_type = args.get("shock_type", "output")
    amount = float(args.get("amount", 100_000_000.0))
    flq_delta = float(args.get("flq_delta", 0.25))

    methods: tuple[RPCMethod, ...] = ("gravity", "flq", "aflq", "slq")
    comparisons: list[dict[str, Any]] = []
    region_name = ""
    sector_name = ""

    for method in methods:
        req = ShockRequest(
            fips=fips,
            sector_code=sector_code,
            shock_type=shock_type,
            amount=amount,
            rpc_method=method,
            flq_delta=flq_delta,
            include_mrio=False,
            include_uncertainty=False,
            include_paths=False,
            include_environment=True,
        )
        res = fn(req)
        region_name = res.region_name
        sector_name = res.sector_name
        comparisons.append(
            {
                "method": method,
                "sector_rpc": round(res.sector_rpc, 4),
                "type_i_output_multiplier": round(res.type_i_output_multiplier, 4),
                "type_sam_output_multiplier": round(res.type_sam_output_multiplier, 4),
                "type_sam_employment_multiplier": round(res.type_sam_employment_multiplier, 4),
                "total_output_usd": round(res.total.output, 2),
                "total_employment": round(res.total.employment, 2),
                "total_value_added_usd": round(res.total.value_added, 2),
                "fiscal_grand_total_usd": round(res.fiscal.grand_total, 2),
                "total_co2e_mt": (
                    round(res.environment.total_co2e_mt, 2) if res.environment else None
                ),
            }
        )

    sam_mults = [c["type_sam_output_multiplier"] for c in comparisons]
    return {
        "region_fips": fips,
        "region_name": region_name,
        "sector_code": sector_code,
        "sector_name": sector_name,
        "shock_type": shock_type,
        "amount": amount,
        "flq_delta": flq_delta,
        "solver": solver_ref,
        "comparisons": comparisons,
        "spread": {
            "min_type_sam_output_multiplier": min(sam_mults),
            "max_type_sam_output_multiplier": max(sam_mults),
            "slq_minus_gravity": round(
                next(c["type_sam_output_multiplier"] for c in comparisons if c["method"] == "slq")
                - next(
                    c["type_sam_output_multiplier"] for c in comparisons if c["method"] == "gravity"
                ),
                4,
            ),
        },
    }


def _read_resource_vintages() -> dict[str, Any]:
    nat_meta: dict[str, Any] = {}
    if NATIONAL_SUMMARY_META_JSON.exists():
        raw = json.loads(NATIONAL_SUMMARY_META_JSON.read_text(encoding="utf-8"))
        nat_meta = {
            "generated_at_utc": raw.get("generated_at_utc"),
            "vintages": raw.get("vintages", {}),
            "sector_count": raw.get("sector_count"),
            "summary_industry_count": raw.get("summary_industry_count"),
            "us_2025": raw.get("us_2025", {}),
        }

    county_meta: dict[str, Any] = {}
    if COUNTY_UNSUPPRESS_REPORT_JSON.exists():
        raw_c = json.loads(COUNTY_UNSUPPRESS_REPORT_JSON.read_text(encoding="utf-8"))
        county_meta = {
            "state": raw_c.get("state"),
            "year": raw_c.get("year"),
            "data_vintages": raw_c.get("data_vintages", {}),
            "summary": raw_c.get("summary", {}),
        }

    return {
        "engine": "OpenSAM",
        "version": SERVER_INFO["version"],
        "retrieved_at_utc": datetime.now(UTC).isoformat(),
        "national_io": nat_meta,
        "regional_county": county_meta,
        "environment": {
            "source": "US EPA Supply Chain GHG Emission Factors v1.3.0 (NAICS-2017 -> BEA 402, GDP-deflated to 2025 USD)",
            "artifact": "data/processed/epa_ghg_bea402.parquet",
        },
    }


# ---------------------------------------------------------------------------
# Pure JSON-RPC 2.0 Dispatcher (Testable Without Stdio Pipes)
# ---------------------------------------------------------------------------


def _jsonrpc_ok(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _jsonrpc_error(
    msg_id: Any,
    code: int,
    message: str,
    data: Any | None = None,
) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": msg_id, "error": err}


def _dispatch_tool(
    name: str,
    arguments: dict[str, Any],
    solver_fn: SolverFn | None = None,
) -> dict[str, Any]:
    if name == "search_bea_sectors":
        query = str(arguments.get("query", ""))
        limit = max(1, min(int(arguments.get("limit", 10)), 50))
        matches = search_sectors(query, limit=limit)
        return {"query": query, "count": len(matches), "sectors": matches}
    if name == "list_regions":
        return _tool_list_regions(arguments)
    if name == "run_economic_impact":
        return _tool_run_economic_impact(arguments, solver_fn=solver_fn)
    if name == "run_composite_scenario":
        return _tool_run_composite_scenario(arguments, solver_fn=solver_fn)
    if name == "parse_natural_language_shock":
        prompt = str(arguments.get("prompt", ""))
        if not prompt.strip():
            raise ValueError("'prompt' must be a non-empty string.")
        return parse_nl_scenario(prompt)
    if name == "compare_rpc_methods":
        return _tool_compare_rpc_methods(arguments, solver_fn=solver_fn)
    if name == "get_county_audit":
        return _tool_get_county_audit(arguments)
    raise LookupError(f"Unknown tool: {name!r}")


def handle_jsonrpc_message(
    msg: dict[str, Any],
    *,
    solver_fn: SolverFn | None = None,
) -> dict[str, Any] | None:
    """Handle a single decoded MCP 2024-11-05 JSON-RPC 2.0 message.

    Returns a JSON-RPC response dict, or ``None`` for notifications (messages
    without an ``id`` or ``notifications/*`` methods).
    """
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return _jsonrpc_error(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")

    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    if not isinstance(method, str):
        return _jsonrpc_error(msg_id, -32600, "Missing or invalid 'method'")

    # Notifications carry no response per JSON-RPC 2.0 and MCP 2024-11-05
    if method.startswith("notifications/") or msg_id is None:
        return None

    if method == "initialize":
        return _jsonrpc_ok(
            msg_id,
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                },
                "serverInfo": SERVER_INFO,
                "instructions": SERVER_INSTRUCTIONS,
            },
        )

    if method == "ping":
        return _jsonrpc_ok(msg_id, {})

    if method == "tools/list":
        return _jsonrpc_ok(msg_id, {"tools": MCP_TOOLS})

    if method == "tools/call":
        if not isinstance(params, dict) or "name" not in params:
            return _jsonrpc_error(msg_id, -32602, "tools/call requires params.name")
        tool_name = str(params["name"])
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _jsonrpc_error(msg_id, -32602, "tools/call params.arguments must be an object")

        known_tools = {t["name"] for t in MCP_TOOLS}
        if tool_name not in known_tools:
            return _jsonrpc_error(msg_id, -32602, f"Unknown tool '{tool_name}'")

        try:
            payload = _dispatch_tool(tool_name, arguments, solver_fn=solver_fn)
        except (
            ValueError,
            KeyError,
            LookupError,
            TypeError,
            RuntimeError,
            FileNotFoundError,
            ValidationError,
        ) as exc:
            err_body = {"error": str(exc), "tool": tool_name}
            return _jsonrpc_ok(
                msg_id,
                {
                    "content": [{"type": "text", "text": json.dumps(err_body, indent=2)}],
                    "structuredContent": err_body,
                    "isError": True,
                },
            )

        return _jsonrpc_ok(
            msg_id,
            {
                "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                "structuredContent": payload,
                "isError": False,
            },
        )

    if method == "resources/list":
        return _jsonrpc_ok(msg_id, {"resources": MCP_RESOURCES})

    if method == "resources/read":
        if not isinstance(params, dict) or "uri" not in params:
            return _jsonrpc_error(msg_id, -32602, "resources/read requires params.uri")
        uri = str(params["uri"])
        if uri == "opensam://meta/vintages":
            body = _read_resource_vintages()
        elif uri == "opensam://presets/scenarios":
            body = {"presets": list_scenario_presets()}
        else:
            return _jsonrpc_error(msg_id, -32002, f"Resource not found: {uri}")
        return _jsonrpc_ok(
            msg_id,
            {
                "contents": [
                    {
                        "uri": uri,
                        "mimeType": "application/json",
                        "text": json.dumps(body, indent=2),
                    }
                ]
            },
        )

    return _jsonrpc_error(msg_id, -32601, f"Method not found: {method}")


# ---------------------------------------------------------------------------
# Stdio Transport Entrypoint
# ---------------------------------------------------------------------------


def run_stdio_server(
    stdin: Any | None = None,
    stdout: Any | None = None,
    *,
    solver_fn: SolverFn | None = None,
) -> None:
    """Run the MCP stdio JSON-RPC 2.0 event loop over newline-delimited JSON."""
    in_stream = stdin if stdin is not None else sys.stdin
    out_stream = stdout if stdout is not None else sys.stdout

    for raw_line in in_stream:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = _jsonrpc_error(None, -32700, f"Parse error: {exc}")
            out_stream.write(json.dumps(resp) + "\n")
            out_stream.flush()
            continue

        resp = handle_jsonrpc_message(msg, solver_fn=solver_fn)
        if resp is not None:
            out_stream.write(json.dumps(resp) + "\n")
            out_stream.flush()


def main() -> None:
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    run_stdio_server()


if __name__ == "__main__":
    main()
