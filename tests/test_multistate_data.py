"""Verification tests for Multi-State Flagship Data (NC, TN, TX, CA, NY, DC) & US Master Index."""

from __future__ import annotations

import json

import duckdb
import pytest

from opensam.ingest.us_fetcher import (
    STATE_FIPS_TO_ABBR,
    STATE_REGISTRY_JSON,
    US_COUNTIES_MASTER_PARQUET,
    state_artifact_paths,
)

from .conftest import requires_multistate_data

pytestmark = requires_multistate_data

FLAGSHIP_STATES: dict[str, int] = {
    "NC": 100,
    "TN": 95,
    "TX": 254,
    "CA": 58,
    "NY": 62,
    "DC": 1,
}

SPOTLIGHT_COUNTIES: list[tuple[str, str, str, float]] = [
    # (state_abbr, fips, expected_name_substr, min_gdp_usd_billions)
    ("TN", "47093", "Knox", 25.0),
    ("TN", "47037", "Davidson", 75.0),
    ("TX", "48453", "Travis", 120.0),
    ("TX", "48201", "Harris", 350.0),
    ("CA", "06085", "Santa Clara", 300.0),
    ("CA", "06075", "San Francisco", 200.0),
    ("NY", "36061", "New York", 600.0),
    ("DC", "11001", "District of Columbia", 150.0),
    ("NC", "37183", "Wake", 100.0),
]


def _read_parquet(path: str):
    con = duckdb.connect()
    try:
        escaped = str(path).replace("'", "''")
        return con.execute(f"SELECT * FROM '{escaped}'").df()
    finally:
        con.close()


# ---------------------------------------------------------------------------
# 1. Nationwide 3,100+ County BEA 2025 + Gazetteer Master Index
# ---------------------------------------------------------------------------


def test_us_master_index_coverage_and_zero_nans() -> None:
    """Verify us_counties_master_2025.parquet covers >3,000 counties across 50 states + DC."""
    assert US_COUNTIES_MASTER_PARQUET.exists(), "us_counties_master_2025.parquet not built"
    df = _read_parquet(str(US_COUNTIES_MASTER_PARQUET))

    required_cols = {
        "fips",
        "state_abbr",
        "name",
        "gdp_2025_k",
        "personal_income_2025_k",
        "population_2025",
        "earnings_place_of_work_2025_k",
        "effective_social_ins_rate",
        "lat",
        "lon",
        "land_area_sqmi",
        "has_full_sam_build",
    }
    assert required_cols.issubset(set(df.columns))

    # Over 3,000 US counties covering all 50 states + DC
    assert len(df) > 3000
    assert set(df["state_abbr"].unique()) == set(STATE_FIPS_TO_ABBR.values())
    assert df["fips"].is_unique
    assert not df["fips"].str.endswith("000").any()

    # Zero NaNs across all columns
    for col in required_cols:
        assert int(df[col].isna().sum()) == 0, f"Found NaNs in master index column '{col}'"

    # Physical & economic sanity bounds
    assert (df["population_2025"] > 0).all()
    assert (df["gdp_2025_k"] > 0).all()
    assert (df["personal_income_2025_k"] > 0).all()
    assert (df["land_area_sqmi"] > 0).all()
    assert ((df["lat"] >= 18.0) & (df["lat"] <= 72.0)).all()
    # Aleutians West Census Area, AK (02016) crosses the 180th meridian (+179.62 deg E)
    valid_lon = ((df["lon"] >= -180.0) & (df["lon"] <= -65.0)) | (
        (df["lon"] >= 170.0) & (df["lon"] <= 180.0)
    )
    assert valid_lon.all()

    # Full SAM build flag matches our 6 flagship jurisdictions exactly
    built_states_in_master = set(df.loc[df["has_full_sam_build"], "state_abbr"].unique())
    assert set(FLAGSHIP_STATES.keys()).issubset(built_states_in_master)
    expected_flagship_counties = sum(FLAGSHIP_STATES.values())
    actual_flagship_counties = int(
        df.loc[df["state_abbr"].isin(FLAGSHIP_STATES.keys()), "has_full_sam_build"].sum()
    )
    assert actual_flagship_counties == expected_flagship_counties


# ---------------------------------------------------------------------------
# 2. State Registry & Multi-State Artifact Completeness
# ---------------------------------------------------------------------------


def test_state_registry_lists_all_six_flagship_states() -> None:
    """Verify state_registry.json contains NC, TN, TX, CA, NY, and DC cleanly."""
    assert STATE_REGISTRY_JSON.exists(), "state_registry.json missing"
    reg = json.loads(STATE_REGISTRY_JSON.read_text(encoding="utf-8"))
    states = reg.get("states", {})

    for st, expected_n in FLAGSHIP_STATES.items():
        assert st in states, f"State {st} missing from state_registry.json"
        entry = states[st]
        assert entry["state_abbr"] == st
        assert entry["n_counties"] == expected_n
        assert entry["n_qcew_fused_counties"] >= 1
        assert entry["n_industry_rows"] > 0
        assert entry["bounds_violations"] == 0


@pytest.mark.parametrize(("state_abbr", "expected_counties"), list(FLAGSHIP_STATES.items()))
def test_flagship_state_artifacts_complete_zero_nans_and_reconciled(
    state_abbr: str,
    expected_counties: int,
) -> None:
    """Verify every flagship state has non-empty, zero-NaN, BEA-reconciled artifacts."""
    paths = state_artifact_paths(state_abbr)
    for key, path in paths.items():
        assert path.exists(), f"{state_abbr} missing {key}: {path}"

    ind_df = _read_parquet(str(paths["industry"]))
    gdp_df = _read_parquet(str(paths["gdp_by_sector"]))
    macro_df = _read_parquet(str(paths["macro"]))
    comm_df = _read_parquet(str(paths["commuting"]))
    hh_df = _read_parquet(str(paths["households"]))
    report = json.loads(paths["report"].read_text(encoding="utf-8"))

    # Non-empty tables
    assert not ind_df.empty
    assert not gdp_df.empty
    assert not macro_df.empty
    assert not comm_df.empty
    assert not hh_df.empty

    # Zero NaNs (excluding raw pre-recovery gdp_disclosed_k)
    assert int(ind_df.isna().sum().sum()) == 0
    assert int(macro_df.isna().sum().sum()) == 0
    assert int(comm_df.isna().sum().sum()) == 0
    assert int(hh_df.isna().sum().sum()) == 0
    assert int(gdp_df.drop(columns=["gdp_disclosed_k"]).isna().sum().sum()) == 0

    # Strictly non-negative industry values
    for col in ("employment", "wage_salary_emp", "wages_usd", "labor_income_usd"):
        assert (ind_df[col] >= 0.0).all()

    # Exact county counts (macro has counties + statewide *000 row)
    county_macro = macro_df[~macro_df["fips"].str.endswith("000")]
    assert len(county_macro) == expected_counties
    assert len(hh_df) == expected_counties
    assert ind_df["fips"].nunique() == expected_counties

    # Zero LP bounds violations in report
    assert int(report["summary"]["total_bounds_violations"]) == 0

    # BEA CAINC5N labor income reconciliation across every county
    li_by_fips = ind_df.groupby("fips")["labor_income_usd"].sum()
    for _, row in county_macro.iterrows():
        fips = row["fips"]
        bea_earn_usd = float(row["earnings_place_of_work_2025_k"]) * 1000.0
        if bea_earn_usd > 0:
            actual_li = float(li_by_fips.get(fips, 0.0))
            rel_err = abs(actual_li - bea_earn_usd) / bea_earn_usd
            assert rel_err < 1e-4, f"{state_abbr} {fips}: LI {actual_li} != BEA {bea_earn_usd}"


# ---------------------------------------------------------------------------
# 3. Spotlight County BEA GDP, Employment, Labor Income & LODES8 Checks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("state_abbr", "fips", "name_substr", "min_gdp_b"),
    SPOTLIGHT_COUNTIES,
)
def test_spotlight_county_reconciliation_and_lodes_retention(
    state_abbr: str,
    fips: str,
    name_substr: str,
    min_gdp_b: float,
) -> None:
    """Verify BEA GDP, income, QCEW fusion, and LODES8 retention for every spotlight county."""
    paths = state_artifact_paths(state_abbr)
    macro_df = _read_parquet(str(paths["macro"]))
    ind_df = _read_parquet(str(paths["industry"]))
    gdp_df = _read_parquet(str(paths["gdp_by_sector"]))
    master_df = _read_parquet(str(US_COUNTIES_MASTER_PARQUET))
    report = json.loads(paths["report"].read_text(encoding="utf-8"))

    # Present in macro, master index, and report spotlight
    m_rows = macro_df[macro_df["fips"] == fips]
    assert len(m_rows) == 1
    m = m_rows.iloc[0]
    assert name_substr.lower() in str(m["name"]).lower()

    ms_rows = master_df[master_df["fips"] == fips]
    assert len(ms_rows) == 1
    ms = ms_rows.iloc[0]
    assert bool(ms["has_full_sam_build"]) is True

    assert fips in report["spotlight"], f"{fips} missing from {state_abbr} spotlight report"
    sp = report["spotlight"][fips]

    # QCEW 2025 + CBP LP fusion with optimal solve and 0 violations
    unsup = sp["unsuppression"]
    assert unsup["mode"] == "qcew_2025_cbp_lp"
    assert unsup["bounds_violations"] == 0
    assert unsup["lp_status"] == "optimal"

    # Cross-table GDP consistency (macro == master == report == sum of 20 sectors)
    gdp_usd = float(m["gdp_2025_k"]) * 1000.0
    assert gdp_usd >= min_gdp_b * 1e9
    assert float(ms["gdp_2025_k"]) == pytest.approx(float(m["gdp_2025_k"]), rel=1e-6)
    assert float(sp["gdp_2025_usd"]) == pytest.approx(gdp_usd, rel=1e-6)

    sec_gdp_k = float(gdp_df.loc[gdp_df["fips"] == fips, "gdp_2025_k"].sum())
    assert sec_gdp_k == pytest.approx(float(m["gdp_2025_k"]), rel=2e-3)

    # Employment & BEA labor income reconciliation
    sub_ind = ind_df[ind_df["fips"] == fips]
    assert not sub_ind.empty
    assert float(sub_ind["employment"].sum()) == pytest.approx(
        float(sp["reconciled_employment_2025"]), rel=1e-6
    )
    assert float(sp["reconciled_employment_2025"]) > 100_000.0
    assert 99.9 <= float(sp["labor_income_vs_bea_pct"]) <= 100.1

    # LODES8 commuting retention rate valid in (0, 1]
    ret_comm = float(m["lodes_commute_retention_rate"])
    ret_jobs = float(m["lodes_jobs_retention_rate"])
    assert 0.05 < ret_comm <= 1.0
    assert 0.05 < ret_jobs <= 1.0
    assert float(sp["lodes_commute_retention_rate"]) == pytest.approx(ret_comm, rel=1e-6)
