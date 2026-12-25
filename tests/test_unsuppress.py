"""Comprehensive tests for EFSY LP Unsuppression & County Data Ingestion (Lane 2).

Verifies:
1. Exact Census Bureau CBP EMPSZES size-class bounds (incl. 260 vs 262..273 anti-double-count).
2. HiGHS LP solver strict bound adherence and adding-up conservation.
3. Real NC county CBP + QCEW 2025 unsuppression (<2% reconciliation error, zero bound violations).
4. Complete schema, completeness, reconciliation, and economic realism across all processed
   Parquet/JSON artifacts (100 NC counties, 3,222 US counties, Wake/Durham/Orange/Mecklenburg).
5. Nationwide BEA Regional multi-state support (`fetch_state_bea_regional`).
"""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from opensam.engine.unsuppress import (
    CBP_SIZE_CLASS_BOUNDS,
    compute_size_class_bounds,
    naics_parent,
    naics_to_naics2,
    solve_efsy_hierarchy_lp,
    unsuppress_cbp_county,
    unsuppress_county_qcew_cbp,
)
from opensam.ingest.county_data import (
    COUNTY_GDP_BY_SECTOR_PARQUET,
    _load_cbp_json,
    fetch_state_bea_regional,
)
from opensam.schemas import (
    COUNTY_COMMUTING_PARQUET,
    COUNTY_GEO_PARQUET,
    COUNTY_HOUSEHOLDS_PARQUET,
    COUNTY_INDUSTRY_PARQUET,
    COUNTY_MACRO_PARQUET,
    COUNTY_UNSUPPRESS_REPORT_JSON,
    RAW_DIR,
)

from .conftest import requires_nc_data, requires_raw_bea_regional, requires_raw_nc_data


def _read_parquet(path: Path) -> pd.DataFrame:
    con = duckdb.connect()
    try:
        return con.read_parquet(str(path)).df()
    finally:
        con.close()


# ---------------------------------------------------------------------------
# 1. Unit tests for CBP size-class bounds & HiGHS EFSY LP solver
# ---------------------------------------------------------------------------


def test_cbp_size_class_bounds_exact_and_no_double_count_260() -> None:
    """Verify exact Census EMPSZES bounds and non-double-counting of 260 vs 262..273."""
    assert CBP_SIZE_CLASS_BOUNDS["210"] == (1, 4)
    assert CBP_SIZE_CLASS_BOUNDS["254"] == (500, 999)
    assert CBP_SIZE_CLASS_BOUNDS["273"] == (5000, 15000)

    # Pure base classes: 3 x [1,4] + 2 x [20,49] = [43, 110]
    lb, ub = compute_size_class_bounds({"210": 3, "241": 2}, total_estab=5)
    assert lb == 43.0
    assert ub == 110.0

    # 260 completely explained by 262 (2) + 271 (1) -> 260 must NOT be added again
    lb_sub, ub_sub = compute_size_class_bounds(
        {"260": 3, "262": 2, "271": 1}, total_estab=3
    )
    assert lb_sub == 2 * 1000 + 1 * 2500
    assert ub_sub == 2 * 1499 + 1 * 4999

    # 260 partially explained (4 total, 2 in 262 -> 2 residual in 260)
    lb_mix, ub_mix = compute_size_class_bounds({"260": 4, "262": 2}, total_estab=4)
    assert lb_mix == 2 * 1000 + 2 * 1000
    assert ub_mix == 2 * 1499 + 2 * 5000


def test_naics_hierarchy_helpers() -> None:
    assert naics_to_naics2("325412") == "31-33"
    assert naics_to_naics2("445110") == "44-45"
    assert naics_to_naics2("491110") == "48-49"
    assert naics_to_naics2("541511") == "54"
    assert naics_parent("541511") == "54151"
    assert naics_parent("325") == "31-33"
    assert naics_parent("31-33") == "00"
    assert naics_parent("00") is None


def test_efsy_lp_strict_bounds_and_adding_up() -> None:
    """LP must strictly respect [lb, ub] and satisfy exact parent == sum(children)."""
    nodes = {
        "00": {"lb": 1000.0, "ub": 1000.0, "target": 1000.0, "is_fixed": True, "level": 0},
        "54": {"lb": 600.0, "ub": 600.0, "target": 600.0, "is_fixed": True, "level": 2},
        "62": {"lb": 400.0, "ub": 400.0, "target": 400.0, "is_fixed": True, "level": 2},
        "541": {"lb": 600.0, "ub": 600.0, "target": 600.0, "is_fixed": True, "level": 3},
        "5415": {"lb": 350.0, "ub": 350.0, "target": 350.0, "is_fixed": True, "level": 4},
        "5417": {"lb": 100.0, "ub": 400.0, "target": 200.0, "is_fixed": False, "level": 4},
        "541511": {"lb": 100.0, "ub": 249.0, "target": 160.0, "is_fixed": False, "level": 6},
        "541512": {"lb": 100.0, "ub": 249.0, "target": 180.0, "is_fixed": False, "level": 6},
    }
    children = {
        "00": ["54", "62"],
        "54": ["541"],
        "541": ["5415", "5417"],
        "5415": ["541511", "541512"],
    }
    solved, status, slack = solve_efsy_hierarchy_lp(nodes, children)
    assert status == "optimal"
    assert slack == pytest.approx(0.0, abs=1e-6)
    assert solved["5417"] == pytest.approx(250.0, abs=1e-6)
    assert solved["541511"] + solved["541512"] == pytest.approx(350.0, abs=1e-6)
    for nid, nd in nodes.items():
        assert nd["lb"] - 1e-6 <= solved[nid] <= nd["ub"] + 1e-6


@requires_raw_nc_data
def test_real_cbp_and_qcew_lp_unsuppression_bounds_and_accuracy() -> None:
    """Test real CBP + QCEW LP unsuppression on Wake, Durham, Orange, and Franklin."""
    cbp_nc = _load_cbp_json(RAW_DIR / "nc" / "cbp_2023_nc.json")
    qcew_state = pd.read_csv(RAW_DIR / "nc" / "qcew_2025_37000.csv", dtype=str)

    # Pure CBP LP on Franklin (37069, has explicit EMP==0, ESTAB>0 suppressed cells)
    cbp_franklin = cbp_nc[cbp_nc["fips"] == "37069"]
    res_cbp = unsuppress_cbp_county(cbp_franklin, fips="37069")
    assert res_cbp.diagnostics.lp_status == "optimal"
    assert res_cbp.diagnostics.bounds_violations == 0
    assert abs(res_cbp.diagnostics.emp_reconciliation_pct - 100.0) < 2.0
    assert (res_cbp.cells["employment"] >= res_cbp.cells["emp_lb"] - 1e-6).all()
    assert (res_cbp.cells["employment"] <= res_cbp.cells["emp_ub"] + 1e-6).all()

    # Fused QCEW 2025 + CBP 2023 LP on Wake, Durham (39.3% suppressed!), Orange
    for fips in ("37183", "37063", "37135"):
        q_df = pd.read_csv(RAW_DIR / "nc" / f"qcew_2025_{fips}.csv", dtype=str)
        c_df = cbp_nc[cbp_nc["fips"] == fips]
        res = unsuppress_county_qcew_cbp(q_df, c_df, fips=fips, state_qcew_df=qcew_state)
        d = res.diagnostics
        assert d.lp_status == "optimal"
        assert d.bounds_violations == 0
        assert abs(d.emp_reconciliation_pct - 100.0) < 2.0, f"{fips}: emp_rec={d.emp_reconciliation_pct}"
        assert abs(d.wages_reconciliation_pct - 100.0) < 2.0, f"{fips}: wage_rec={d.wages_reconciliation_pct}"
        assert (res.cells["employment"] >= res.cells["emp_lb"] - 1e-6).all()
        assert (res.cells["employment"] <= res.cells["emp_ub"] + 1e-6).all()


# ---------------------------------------------------------------------------
# 2. Processed artifact verification (all 100 NC counties + 3,222 US counties)
# ---------------------------------------------------------------------------


@requires_nc_data
def test_us_counties_geo_complete() -> None:
    assert COUNTY_GEO_PARQUET.exists()
    df = _read_parquet(COUNTY_GEO_PARQUET)
    assert len(df) == 3222
    assert set(df.columns) >= {"fips", "state_abbr", "name", "land_area_sqmi", "lat", "lon"}
    assert df.isna().sum().sum() == 0
    assert (df["land_area_sqmi"] >= 0).all()
    assert df["fips"].nunique() == 3222
    wake = df[df["fips"] == "37183"].iloc[0]
    assert wake["state_abbr"] == "NC"
    assert 35.5 < wake["lat"] < 36.1
    assert -79.0 < wake["lon"] < -78.2


@requires_nc_data
def test_nc_households_complete_and_consistent() -> None:
    assert COUNTY_HOUSEHOLDS_PARQUET.exists()
    df = _read_parquet(COUNTY_HOUSEHOLDS_PARQUET)
    assert len(df) == 100
    assert df["fips"].nunique() == 100
    assert df.isna().sum().sum() == 0

    brackets = [
        "hh_lt_15k",
        "hh_15k_30k",
        "hh_30k_40k",
        "hh_40k_50k",
        "hh_50k_75k",
        "hh_75k_100k",
        "hh_100k_150k",
        "hh_150k_200k",
        "hh_200k_plus",
    ]
    assert (df[brackets].sum(axis=1) == df["total_households"]).all()
    assert (df["population"] > 0).all()
    assert (df["agg_household_income"] > 0).all()
    wake_med = float(df.loc[df["fips"] == "37183", "median_income_approx"].iloc[0])
    assert 85_000 < wake_med < 125_000


@requires_nc_data
def test_nc_commuting_lodes8_and_triangle_retention() -> None:
    assert COUNTY_COMMUTING_PARQUET.exists()
    od = _read_parquet(COUNTY_COMMUTING_PARQUET)
    assert od.isna().sum().sum() == 0
    assert od["work_fips"].nunique() == 100
    assert (od["jobs_total"] >= 0).all()
    assert set(od.columns) == {
        "work_fips",
        "home_fips",
        "jobs_total",
        "jobs_low_wage",
        "jobs_mid_wage",
        "jobs_high_wage",
        "jobs_goods",
        "jobs_trade",
        "jobs_services",
    }

    macro = _read_parquet(COUNTY_MACRO_PARQUET).set_index("fips")
    durham_ret = float(macro.loc["37063", "lodes_commute_retention_rate"])
    orange_ret = float(macro.loc["37135", "lodes_commute_retention_rate"])
    wake_ret = float(macro.loc["37183", "lodes_commute_retention_rate"])
    nc_ret = float(macro.loc["37000", "lodes_commute_retention_rate"])

    # Heavy in-commuting into Durham (Duke/RTP) & Orange (UNC); Wake retains more
    assert 0.15 < durham_ret < 0.65
    assert 0.15 < orange_ret < 0.65
    assert wake_ret > durham_ret
    assert wake_ret > orange_ret
    assert nc_ret > 0.90


@requires_nc_data
def test_nc_macro_and_gdp_by_sector_complete_and_reconciled() -> None:
    assert COUNTY_MACRO_PARQUET.exists()
    assert COUNTY_GDP_BY_SECTOR_PARQUET.exists()

    macro = _read_parquet(COUNTY_MACRO_PARQUET)
    assert len(macro) == 101  # 100 NC counties + state 37000
    assert "37000" in set(macro["fips"])
    assert macro.isna().sum().sum() == 0

    for col in (
        "gdp_2025_k",
        "personal_income_2025_k",
        "population_2025",
        "earnings_place_of_work_2025_k",
        "social_insurance_2025_k",
        "wages_salaries_2025_k",
        "total_emp_2022",
        "wage_salary_emp_2022",
        "proprietors_emp_2022",
        "proprietor_emp_multiplier",
        "effective_social_ins_rate",
    ):
        assert (macro[col] >= 0).all(), f"Negative values found in {col}"

    m = macro.set_index("fips")
    # Realistic 2025 GDP checks (in $ thousands)
    assert 125_000_000 < m.loc["37183", "gdp_2025_k"] < 155_000_000  # Wake ~$139.8B
    assert 48_000_000 < m.loc["37063", "gdp_2025_k"] < 65_000_000    # Durham ~$55.9B
    assert 11_000_000 < m.loc["37135", "gdp_2025_k"] < 17_000_000    # Orange ~$13.6B
    assert 185_000_000 < m.loc["37119", "gdp_2025_k"] < 225_000_000  # Mecklenburg ~$204.4B
    assert 800_000_000 < m.loc["37000", "gdp_2025_k"] < 980_000_000  # NC ~$895.9B

    # GDP by sector reconciles cleanly to macro GDP across all 101 geos with zero NaNs
    gdp_sec = _read_parquet(COUNTY_GDP_BY_SECTOR_PARQUET)
    assert len(gdp_sec) == 101 * 20
    assert gdp_sec["gdp_2025_k"].isna().sum() == 0
    assert (gdp_sec["gdp_2025_k"] >= 0).all()
    sec_sums = gdp_sec.groupby("fips")["gdp_2025_k"].sum()
    rel_err = (sec_sums - m["gdp_2025_k"]).abs() / m["gdp_2025_k"]
    assert float(rel_err.max()) < 0.005


@requires_nc_data
def test_nc_county_industry_complete_zero_nans_and_bea_reconciled() -> None:
    assert COUNTY_INDUSTRY_PARQUET.exists()
    ind = _read_parquet(COUNTY_INDUSTRY_PARQUET)
    macro = _read_parquet(COUNTY_MACRO_PARQUET).set_index("fips")

    assert ind["fips"].nunique() == 100
    assert len(ind.drop_duplicates(["fips", "naics"])) == len(ind)
    assert ind.isna().sum().sum() == 0
    assert set(ind["source"].unique()) <= {"qcew_2025", "cbp_lp_unsuppressed", "bea_gov"}

    for col in ("employment", "wage_salary_emp", "wages_usd", "labor_income_usd"):
        assert (ind[col] >= 0.0).all(), f"Negative values in {col}"

    # Labor income reconciles strictly to BEA CAINC5N earnings by place of work for ALL 100 counties
    li_by_county = ind.groupby("fips")["labor_income_usd"].sum()
    for fips, li_usd in li_by_county.items():
        bea_usd = float(macro.loc[fips, "earnings_place_of_work_2025_k"]) * 1000.0
        assert abs(li_usd - bea_usd) / bea_usd < 0.001, f"{fips}: LI={li_usd} vs BEA={bea_usd}"

    # Regression check: Orange County state university (611310) & hospital (622110) must
    # carry State Government labor income (labor_income_usd >= wages_usd), NOT private-only squeeze.
    orange = ind[ind["fips"] == "37135"].set_index("naics")
    assert orange.loc["611310", "labor_income_usd"] >= orange.loc["611310", "wages_usd"]
    assert orange.loc["622110", "labor_income_usd"] >= orange.loc["622110", "wages_usd"]
    assert orange.loc["921140", "labor_income_usd"] < 5.0 * orange.loc["921140", "wages_usd"]


@requires_nc_data
@requires_raw_bea_regional
def test_unsuppress_report_json_and_nationwide_bea_support() -> None:
    assert COUNTY_UNSUPPRESS_REPORT_JSON.exists()
    report = json.loads(COUNTY_UNSUPPRESS_REPORT_JSON.read_text(encoding="utf-8"))
    assert report["summary"]["n_nc_counties"] == 100
    assert report["summary"]["n_us_counties_geo"] == 3222
    assert report["summary"]["total_bounds_violations"] == 0

    for fips in ("37183", "37063", "37135", "37119", "37000"):
        assert fips in report["spotlight"]
        u = report["spotlight"][fips]["unsuppression"]
        assert abs(u["emp_reconciliation_pct"] - 100.0) < 2.0

    # Verify nationwide BEA parser works beyond NC (e.g., Tennessee)
    tn = fetch_state_bea_regional("TN")
    assert tn["cagdp2"]["GeoFIPS"].nunique() >= 95
    assert "47000" in set(tn["cainc5n"]["GeoFIPS"])
