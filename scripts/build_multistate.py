#!/usr/bin/env python3
"""Multi-State Flagship Data Builder & Nationwide US Master Index Generator for OpenSAM.

Builds 5 new flagship US jurisdictions (TN, TX, CA, NY, DC) alongside NC,
registers all 6 states in ``data/processed/state_registry.json``, and builds
the ~3,115-county nationwide BEA 2025 + Census Gazetteer master index at
``data/processed/us_counties_master_2025.parquet``.

Usage:
    export CENSUS_API_KEY="your-key"  # optional; Census CBP/ACS also work keyless
    uv run python scripts/build_multistate.py
    uv run python scripts/build_multistate.py --states DC TN
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import duckdb

from opensam.ingest.us_fetcher import (
    STATE_REGISTRY_JSON,
    US_COUNTIES_MASTER_PARQUET,
    build_us_master_index,
    fetch_and_build_state,
    normalize_state_abbr,
    register_existing_state,
    state_artifact_paths,
)

# Flagship QCEW 2025 counties per jurisdiction (statewide {st_fips}000 is always fetched too).
FLAGSHIP_QCEW_COUNTIES: dict[str, list[str]] = {
    "TN": ["47093", "47037", "47157", "47065", "47187"],  # Knox, Davidson, Shelby, Hamilton, Williamson
    "TX": ["48453", "48201", "48113", "48029", "48439"],  # Travis, Harris, Dallas, Bexar, Tarrant
    "CA": ["06085", "06075", "06037", "06001", "06073"],  # Santa Clara, SF, LA, Alameda, San Diego
    "NY": ["36061", "36047", "36081", "36029", "36055"],  # New York, Kings, Queens, Erie, Monroe
    "DC": ["11001"],  # District of Columbia
}

DEFAULT_NEW_STATES: tuple[str, ...] = ("DC", "TN", "NY", "CA", "TX")

SPOTLIGHT_COUNTIES: list[tuple[str, str, str]] = [
    ("NC", "37183", "Wake County, NC"),
    ("TN", "47093", "Knox County, TN"),
    ("TN", "47037", "Davidson County, TN"),
    ("TX", "48453", "Travis County, TX"),
    ("TX", "48201", "Harris County, TX"),
    ("CA", "06085", "Santa Clara County, CA"),
    ("CA", "06075", "San Francisco County, CA"),
    ("NY", "36061", "New York County, NY"),
    ("DC", "11001", "District of Columbia"),
]


def verify_state_artifacts(state_abbr: str) -> dict[str, Any]:
    """Verify all 6 processed artifacts for a state exist, are non-empty, and have 0 NaNs."""
    abbr = normalize_state_abbr(state_abbr)
    paths = state_artifact_paths(abbr)
    missing = [k for k, p in paths.items() if not p.exists()]
    if missing:
        raise RuntimeError(f"State {abbr} missing processed artifacts: {missing}")

    con = duckdb.connect()
    row_counts: dict[str, int] = {}
    try:
        for key in ("industry", "gdp_by_sector", "macro", "commuting", "households"):
            p = paths[key]
            escaped = str(p).replace("'", "''")
            df = con.execute(f"SELECT * FROM '{escaped}'").df()
            if df.empty:
                raise RuntimeError(f"State {abbr} artifact {p.name} is empty!")
            row_counts[key] = len(df)
            # Check NaNs across every column except intentionally-null raw gdp_disclosed_k
            for col in df.columns:
                if key == "gdp_by_sector" and col == "gdp_disclosed_k":
                    continue
                n_nan = int(df[col].isna().sum())
                if n_nan > 0:
                    raise RuntimeError(
                        f"State {abbr} artifact {p.name} has {n_nan} NaNs in column '{col}'!"
                    )
    finally:
        con.close()

    report = json.loads(paths["report"].read_text(encoding="utf-8"))
    violations = int(report["summary"]["total_bounds_violations"])
    if violations != 0:
        raise RuntimeError(f"State {abbr} has {violations} LP bounds violations!")

    return {
        "state": abbr,
        "row_counts": row_counts,
        "bounds_violations": violations,
        "report": report,
    }


def print_spotlight_summary(states_to_check: list[str]) -> None:
    """Print verified GDP, reconciled employment, labor income, and LODES8 retention."""
    print("\n=== Spotlight County Verification Summary ===")
    print(
        f"{'FIPS':<7} {'County':<26} {'GDP 2025':>11} {'Emp 2025':>12} "
        f"{'LI/BEA':>8} {'LODES Ret':>10} {'Mode':<16}"
    )
    print("-" * 96)
    reports: dict[str, dict[str, Any]] = {}
    for st in states_to_check:
        rp = state_artifact_paths(st)["report"]
        if rp.exists():
            reports[st] = json.loads(rp.read_text(encoding="utf-8"))

    for st, fips, label in SPOTLIGHT_COUNTIES:
        if st not in reports:
            continue
        sp = reports[st].get("spotlight", {}).get(fips)
        if not sp:
            continue
        gdp_b = sp["gdp_2025_usd"] / 1e9
        emp = sp["reconciled_employment_2025"]
        li_pct = sp["labor_income_vs_bea_pct"]
        ret = sp.get("lodes_commute_retention_rate")
        ret_s = f"{ret:.4f}" if ret is not None else "N/A"
        mode = sp["unsuppression"]["mode"]
        print(
            f"{fips:<7} {label:<26} ${gdp_b:>9.2f}B {emp:>12,.0f} "
            f"{li_pct:>7.2f}% {ret_s:>10} {mode:<16}"
        )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build flagship US states and nationwide 3,100+ county BEA master index."
    )
    parser.add_argument(
        "--states",
        nargs="+",
        default=list(DEFAULT_NEW_STATES),
        help="State abbreviations to fetch & build (default: DC TN NY CA TX).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force re-download of cached raw API/LODES files.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=180.0,
        help="HTTP request timeout in seconds (default: 180).",
    )
    parser.add_argument(
        "--skip-master-index",
        action="store_true",
        help="Skip rebuilding us_counties_master_2025.parquet.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    t_all = time.perf_counter()

    # 1. Ensure existing NC build is registered in state_registry.json
    nc_paths = state_artifact_paths("NC")
    if all(p.exists() for p in nc_paths.values()):
        register_existing_state("NC")
        print("[NC] Registered existing NC build in state_registry.json")

    built_states: list[str] = ["NC"] if all(p.exists() for p in nc_paths.values()) else []

    # 2. Fetch & build each requested flagship state
    for raw_st in args.states:
        st = normalize_state_abbr(raw_st)
        t0 = time.perf_counter()
        qcew_list = FLAGSHIP_QCEW_COUNTIES.get(st)
        print(f"\n[{st}] Building state (QCEW flagship counties: {qcew_list})...")
        report = fetch_and_build_state(
            state_abbr=st,
            qcew_counties=qcew_list,
            year_qcew=2025,
            year_cbp=2023,
            year_acs=2024,
            year_lodes=2024,
            force=args.force,
            timeout=args.timeout,
        )
        elapsed = time.perf_counter() - t0
        s = report["summary"]
        print(
            f"[{st}] Done in {elapsed:.1f}s | counties={s['n_counties']} | "
            f"qcew_fused={s['n_qcew_fused_counties']} | industry_rows={s['n_industry_rows']:,} | "
            f"od_pairs={s['n_commuting_od_pairs']:,} | "
            f"lodes={report['data_vintages']['census_lodes']} | "
            f"bounds_violations={s['total_bounds_violations']}"
        )
        verify_state_artifacts(st)
        if st not in built_states:
            built_states.append(st)

    # Verify NC artifacts as well
    if "NC" in built_states:
        verify_state_artifacts("NC")

    # 3. Build nationwide ~3,115-county BEA 2025 + Gazetteer master index
    if not args.skip_master_index:
        t_m = time.perf_counter()
        master_df = build_us_master_index(out_path=US_COUNTIES_MASTER_PARQUET)
        n_states = int(master_df["state_abbr"].nunique())
        n_full = int(master_df["has_full_sam_build"].sum())
        n_nans = int(master_df.isna().sum().sum())
        print(
            f"\n[MASTER] Built {Path(US_COUNTIES_MASTER_PARQUET).name} in "
            f"{time.perf_counter() - t_m:.2f}s | counties={len(master_df):,} | "
            f"states={n_states} | full_sam_counties={n_full:,} | total_nans={n_nans}"
        )
        if n_nans != 0:
            raise RuntimeError(f"Master index has {n_nans} NaN values!")

    print_spotlight_summary(built_states)

    reg = json.loads(STATE_REGISTRY_JSON.read_text(encoding="utf-8"))
    print(
        f"\nRegistered states ({len(reg.get('states', {}))}): "
        f"{sorted(reg.get('states', {}).keys())}"
    )
    print(f"Total elapsed: {time.perf_counter() - t_all:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
