"""Tests for OpenSAM 50-state fiscal engine and EPA USEEIO v1.3.0 carbon satellite."""

from __future__ import annotations

import duckdb
import numpy as np
import pytest

from opensam.engine.environment import (
    BEA_GDP_DEFLATOR_2025_VS_2022,
    EPA_GHG_BEA402_PARQUET,
    EnvironmentSatellite,
)
from opensam.engine.fiscal import (
    FEDERAL_TOPI_SHARE,
    STATE_FIPS_TO_ABBR,
    STATE_TAX_PROFILES,
    estimate_fiscal_impact,
    get_state_tax_profile,
    load_county_social_ins_rate,
    state_abbr_from_fips,
)
from opensam.schemas import COUNTY_MACRO_PARQUET, EPA_GHG_RAW_CSV

from .conftest import requires_epa_data, requires_epa_raw, requires_nc_data

# Representative $100M total output regional SAM shock (US/NC-like macro shares)
SAMPLE_SHOCK = {
    "total_output_usd": 100_000_000.0,
    "total_va_usd": 55_000_000.0,
    "total_labor_income_usd": 33_000_000.0,
    "total_topi_usd": 4_400_000.0,
    "household_spending_usd": 22_000_000.0,
}


# ---------------------------------------------------------------------------
# Fiscal / Tax Engine Tests
# ---------------------------------------------------------------------------


def test_all_50_states_plus_dc_present_and_bounded() -> None:
    assert len(STATE_TAX_PROFILES) == 51
    assert len(STATE_FIPS_TO_ABBR) == 51
    for abbr, prof in STATE_TAX_PROFILES.items():
        assert prof.abbr == abbr
        assert 0.0 <= prof.effective_income_rate <= prof.statutory_income_top_rate + 1e-12
        assert 0.0 <= prof.state_sales_rate <= 0.10
        assert 0.0 <= prof.avg_local_sales_rate <= 0.07
        assert 0.0 <= prof.taxable_pce_share <= 0.65
        assert 0.0 <= prof.state_corp_rate <= 0.15
        topi_sum = (
            FEDERAL_TOPI_SHARE
            + prof.state_excise_topi_share
            + prof.state_other_topi_share
            + prof.local_property_topi_share
        )
        assert topi_sum <= 1.0 + 1e-12, f"{abbr} TOPI shares exceed 1.0: {topi_sum}"


def test_exact_accounting_identities_across_all_51_jurisdictions() -> None:
    for abbr in STATE_TAX_PROFILES:
        res = estimate_fiscal_impact(
            **SAMPLE_SHOCK,
            state_abbr=abbr,
            effective_social_ins_rate=0.1168,
        )
        assert res.state_abbr == abbr
        assert res.federal_total == pytest.approx(
            res.federal_personal_income_tax
            + res.federal_payroll_fica_tax
            + res.federal_corporate_topi_tax,
            rel=0.0,
            abs=1e-9,
        )
        assert res.state_total == pytest.approx(
            res.state_income_tax
            + res.state_sales_excise_tax
            + res.state_other_topi_tax,
            rel=0.0,
            abs=1e-9,
        )
        assert res.local_total == pytest.approx(
            res.local_property_sales_tax, rel=0.0, abs=1e-9
        )
        assert res.grand_total == pytest.approx(
            res.federal_total + res.state_total + res.local_total,
            rel=0.0,
            abs=1e-9,
        )
        # Sensible total 3-tier government effective tax burden: ~15% to 29% of VA
        va_share = res.grand_total / SAMPLE_SHOCK["total_va_usd"]
        assert 0.15 <= va_share <= 0.29, f"{abbr} burden/VA out of range: {va_share:.4f}"


@requires_nc_data
def test_nc_profile_and_county_macro_social_ins_rate() -> None:
    nc_profile = get_state_tax_profile("NC")
    assert nc_profile.statutory_income_top_rate == pytest.approx(0.0425)
    assert nc_profile.state_sales_rate == pytest.approx(0.0475)
    assert nc_profile.avg_local_sales_rate == pytest.approx(0.0225)
    assert nc_profile.is_flat_income_tax is True

    assert COUNTY_MACRO_PARQUET.exists()
    nc_rate = load_county_social_ins_rate("37000")
    wake_rate = load_county_social_ins_rate("37183")
    assert 0.10 <= nc_rate <= 0.15
    assert 0.10 <= wake_rate <= 0.16
    assert state_abbr_from_fips("37183") == "NC"
    assert state_abbr_from_fips("47093") == "TN"

    res = estimate_fiscal_impact(
        **SAMPLE_SHOCK,
        state_abbr="NC",
        effective_social_ins_rate=wake_rate,
    )
    assert res.state_income_tax > 0.0
    assert res.state_sales_excise_tax > 0.0
    assert res.local_property_sales_tax > 0.0
    burden_pct_va = res.grand_total / SAMPLE_SHOCK["total_va_usd"]
    assert 0.20 <= burden_pct_va <= 0.27
    assert "4.25%" in res.notes


@pytest.mark.parametrize("abbr", ["AK", "FL", "NH", "NV", "SD", "TN", "TX", "WA", "WY"])
def test_zero_income_tax_states_return_exact_zero_state_iit(abbr: str) -> None:
    res = estimate_fiscal_impact(**SAMPLE_SHOCK, state_abbr=abbr)
    assert res.state_income_tax == 0.0
    assert res.federal_personal_income_tax > 0.0
    assert res.state_total > 0.0


def test_cross_state_ordering_nc_vs_tn_tx_ca_ny() -> None:
    nc = estimate_fiscal_impact(**SAMPLE_SHOCK, state_abbr="NC")
    tn = estimate_fiscal_impact(**SAMPLE_SHOCK, state_abbr="TN")
    tx = estimate_fiscal_impact(**SAMPLE_SHOCK, state_abbr="TX")
    ca = estimate_fiscal_impact(**SAMPLE_SHOCK, state_abbr="CA")
    ny = estimate_fiscal_impact(**SAMPLE_SHOCK, state_abbr="NY")

    # Identical shock -> identical federal revenue across states
    for other in (tn, tx, ca, ny):
        assert other.federal_total == pytest.approx(nc.federal_total, rel=0.0, abs=1e-9)

    # Zero-income-tax states < NC < CA/NY on state individual income tax
    assert tn.state_income_tax == 0.0
    assert tx.state_income_tax == 0.0
    assert 0.0 < nc.state_income_tax < ny.state_income_tax < ca.state_income_tax

    # High-tax states (CA, NY) have higher state+local totals than NC, TN, TX
    assert (ca.state_total + ca.local_total) > (nc.state_total + nc.local_total)
    assert (ny.state_total + ny.local_total) > (nc.state_total + nc.local_total)
    assert (nc.state_total + nc.local_total) > (tn.state_total + tn.local_total)


@pytest.mark.parametrize("abbr", ["DE", "MT", "NH", "OR"])
def test_zero_sales_tax_states_unaffected_by_pce(abbr: str) -> None:
    no_pce = estimate_fiscal_impact(
        **{**SAMPLE_SHOCK, "household_spending_usd": 0.0},
        state_abbr=abbr,
    )
    with_pce = estimate_fiscal_impact(**SAMPLE_SHOCK, state_abbr=abbr)
    assert with_pce.state_sales_excise_tax == pytest.approx(
        no_pce.state_sales_excise_tax, abs=1e-9
    )
    assert with_pce.local_property_sales_tax == pytest.approx(
        no_pce.local_property_sales_tax, abs=1e-9
    )


def test_income_progressivity_and_negative_topi_subsidy() -> None:
    low_inc = estimate_fiscal_impact(
        **SAMPLE_SHOCK, state_abbr="CA", county_median_income_ratio=0.75
    )
    mid_inc = estimate_fiscal_impact(
        **SAMPLE_SHOCK, state_abbr="CA", county_median_income_ratio=1.00
    )
    high_inc = estimate_fiscal_impact(
        **SAMPLE_SHOCK, state_abbr="CA", county_median_income_ratio=1.30
    )
    assert (
        low_inc.federal_personal_income_tax
        < mid_inc.federal_personal_income_tax
        < high_inc.federal_personal_income_tax
    )
    assert (
        low_inc.state_income_tax
        < mid_inc.state_income_tax
        < high_inc.state_income_tax
    )

    # Subsidized agriculture sector with negative TOPI should never produce negative taxes
    subsidy = estimate_fiscal_impact(
        total_labor_income_usd=5_000_000.0,
        total_va_usd=10_000_000.0,
        total_topi_usd=-1_500_000.0,
        total_output_usd=20_000_000.0,
        state_abbr="NC",
        household_spending_usd=3_000_000.0,
    )
    assert subsidy.federal_corporate_topi_tax >= 0.0
    assert subsidy.state_sales_excise_tax >= 0.0
    assert subsidy.state_other_topi_tax >= 0.0
    assert subsidy.local_property_sales_tax >= 0.0
    assert "Net-subsidy TOPI" in subsidy.notes


# ---------------------------------------------------------------------------
# EPA USEEIO v1.3.0 Carbon Satellite Tests
# ---------------------------------------------------------------------------


@requires_epa_raw
def test_epa_satellite_build_coverage_and_parquet_integrity() -> None:
    assert EPA_GHG_RAW_CSV.exists()
    sat = EnvironmentSatellite(rebuild=True)

    assert EPA_GHG_BEA402_PARQUET.exists()
    con = duckdb.connect()
    try:
        escaped = str(EPA_GHG_BEA402_PARQUET).replace("'", "''")
        pq_df = con.execute(f"SELECT * FROM read_parquet('{escaped}')").df()
    finally:
        con.close()

    expected_cols = {
        "bea_code",
        "seef_without_margins_kg_usd2022",
        "seef_with_margins_kg_usd2022",
        "seef_usd2025",
        "n_naics_mapped",
        "is_imputed",
        "direct_scope1_usd2025",
    }
    assert expected_cols.issubset(set(pq_df.columns))
    assert len(pq_df) == 402
    assert not pq_df.isna().any().any()

    cov = sat.coverage_summary()
    assert cov["total_sectors"] == 402
    assert cov["direct_coverage_pct"] > 95.0
    assert cov["direct_matched"] == 388
    assert cov["imputed"] == 14

    # Exact 2022 -> 2025 deflator relationship across every sector
    ratio = pq_df["seef_without_margins_kg_usd2022"] / pq_df["seef_usd2025"]
    assert np.allclose(ratio.to_numpy(), BEA_GDP_DEFLATOR_2025_VS_2022, rtol=1e-12)

    # All imputed rows must have n_naics_mapped == 0; direct rows > 0
    assert (pq_df.loc[pq_df["is_imputed"], "n_naics_mapped"] == 0).all()
    assert (pq_df.loc[~pq_df["is_imputed"], "n_naics_mapped"] > 0).all()

    # Reload from parquet without rebuilding matches exactly
    sat_cached = EnvironmentSatellite(rebuild=False)
    assert np.allclose(sat_cached.seef_usd2025, sat.seef_usd2025, rtol=0.0, atol=1e-15)
    assert np.allclose(
        sat_cached.direct_scope1_usd2025, sat.direct_scope1_usd2025, rtol=0.0, atol=1e-15
    )


@requires_epa_data
def test_heavy_emitters_vastly_exceed_services() -> None:
    sat = EnvironmentSatellite(rebuild=False)

    cement = sat.get_factor("327310")
    electric_power = sat.get_factor("221100")
    grain = sat.get_factor("1111B0")
    cattle = sat.get_factor("1121A0")
    software = sat.get_factor("541511")
    legal = sat.get_factor("541100")

    # All positive and well-ordered
    assert cement > 3.0
    assert cattle > 2.0
    assert grain > 0.6
    assert electric_power > 0.45
    assert software < 0.10
    assert legal < 0.06

    # Heavy emitters vastly higher than software & legal services
    assert cement > 35.0 * software
    assert cattle > 25.0 * software
    assert grain > 8.0 * software
    assert electric_power > 5.0 * software
    assert electric_power > 10.0 * legal


@requires_epa_data
def test_zero_double_counting_and_exact_decomposition() -> None:
    sat = EnvironmentSatellite(rebuild=False)
    shock_usd = 10_000_000.0  # $10M direct output shock

    # 1. Pure direct + indirect shock: indirect vector MUST NOT double-count EPA cradle-to-gate
    fake_indirect = np.full(len(sat.codes), 50_000.0, dtype=np.float64)
    env_direct_only = sat.estimate_shock_impact("327310", shock_usd)
    env_with_indirect = sat.estimate_shock_impact(
        "327310", shock_usd, x_indirect=fake_indirect
    )
    expected_ctg_mt = sat.cradle_to_gate_footprint_mt("327310", shock_usd)

    assert env_direct_only.total_co2e_mt == pytest.approx(expected_ctg_mt, rel=1e-12)
    assert env_with_indirect.total_co2e_mt == pytest.approx(expected_ctg_mt, rel=1e-12)
    assert env_direct_only.direct_co2e_mt + env_direct_only.upstream_co2e_mt == pytest.approx(
        env_direct_only.total_co2e_mt, rel=0.0, abs=1e-12
    )
    assert env_direct_only.intensity_kg_per_usd == pytest.approx(
        sat.get_factor("327310"), rel=1e-12
    )
    # Cement is heavily Scope 1 (>80% direct calcination/kiln)
    assert env_direct_only.direct_co2e_mt / env_direct_only.total_co2e_mt > 0.80

    # 2. Type SAM shock with induced household output adds Scope 1 induced emissions cleanly
    x_induced = np.zeros(len(sat.codes), dtype=np.float64)
    rest_idx = sat.codes.index("722110")  # Full-service restaurants
    x_induced[rest_idx] = 2_000_000.0
    env_sam = sat.estimate_shock_impact(
        "541511", shock_usd, x_indirect=fake_indirect, x_induced=x_induced
    )
    expected_induced_mt = (sat.get_direct_factor("722110") * 2_000_000.0) / 1000.0
    expected_sw_ctg_mt = sat.cradle_to_gate_footprint_mt("541511", shock_usd)

    assert env_sam.direct_co2e_mt + env_sam.upstream_co2e_mt == pytest.approx(
        env_sam.total_co2e_mt, rel=0.0, abs=1e-12
    )
    assert env_sam.total_co2e_mt == pytest.approx(
        expected_sw_ctg_mt + expected_induced_mt, rel=1e-12
    )
    assert "v1.3.0" in env_sam.source
    assert "1.085" in env_sam.source
