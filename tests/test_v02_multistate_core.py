"""Comprehensive v0.2.0 multi-state core, BEA margining, CGE-Lite crowding-out & SDK tests.

Runs exclusively on real processed BEA / Census / BLS / LODES / EPA artifacts (zero mocks).
Dynamically adapts to all built states present in ``state_registry.json`` so NC, TN, NY, DC
(and TX, CA once built) are all verified end-to-end.
"""

from __future__ import annotations

import numpy as np
import pytest

import opensam
from opensam import (
    ContributionResult,
    LifecycleResult,
    MarginSplit,
    OpenSAM,
    ShockRequest,
    ShockResult,
)
from opensam.engine.regionalize import Regionalizer

from .conftest import requires_multistate_data

pytestmark = requires_multistate_data

FLAGSHIP_COUNTIES: dict[str, tuple[str, str, bool]] = {
    # state_abbr: (fips, expected_name_substr, has_state_iit)
    "NC": ("37183", "Wake", True),
    "TN": ("47093", "Knox", False),
    "NY": ("36061", "New York", True),
    "DC": ("11001", "District of Columbia", True),
    "TX": ("48453", "Travis", False),
    "CA": ("06085", "Santa Clara", True),
}


@pytest.fixture(scope="module")
def sam() -> OpenSAM:
    """Shared OpenSAM SDK client backed by the process singleton engine."""
    return OpenSAM()


# ---------------------------------------------------------------------------
# 1. Version, Multi-State Discovery & County Catalog
# ---------------------------------------------------------------------------


def test_version_and_state_discovery(sam: OpenSAM) -> None:
    """Verify v0.2.0 version bump and transparent multi-state registry discovery."""
    assert opensam.__version__ == "0.2.0"

    avail = sam.states()
    assert avail == sam.list_states()
    assert avail == sorted(avail)
    for required_st in ("NC", "TN", "NY", "DC"):
        assert required_st in avail, f"Expected built state {required_st} in {avail}"

    all_counties = sam.counties()
    assert all_counties == sam.list_counties()
    assert len(all_counties) >= 250  # NC (101) + TN (96) + NY (63) + DC (2)

    tn_counties = sam.counties(state="TN")
    assert len(tn_counties) == 96  # 95 counties + 47000 statewide
    assert all(c["state_abbr"] == "TN" for c in tn_counties)
    assert any(c["fips"] == "47093" for c in tn_counties)

    dc_counties = sam.counties(state="11")
    assert len(dc_counties) == 2  # 11000 + 11001
    assert all(c["state_abbr"] == "DC" for c in dc_counties)


# ---------------------------------------------------------------------------
# 2. Multi-State Shocks, Exact Accounting & 50-State Fiscal Differentiation
# ---------------------------------------------------------------------------


def test_multistate_shocks_and_fiscal_tax_profiles(sam: OpenSAM) -> None:
    """Run $100M software shock (541511) across all built flagship states and verify fiscal laws."""
    avail = set(sam.states())
    results: dict[str, ShockResult] = {}

    for st, (fips, name_sub, has_state_iit) in FLAGSHIP_COUNTIES.items():
        if st not in avail:
            continue

        res = sam.shock(
            fips,
            sector="541511",
            output=100_000_000.0,
            rpc="gravity",
        )
        results[st] = res

        assert res.region_fips == [fips]
        assert name_sub.lower() in res.region_name.lower()
        assert res.price_basis == "producer"
        assert res.margin_applied is None
        assert res.supply_constrained is None

        # Exact direct + indirect + induced == total
        for metric in ("output", "employment", "labor_income", "value_added"):
            d_val = getattr(res.direct, metric)
            i_val = getattr(res.indirect, metric)
            n_val = getattr(res.induced, metric)
            t_val = getattr(res.total, metric)
            assert d_val > 0.0, f"{st}: direct {metric} must be > 0"
            assert i_val >= 0.0
            assert n_val >= 0.0
            assert np.isclose(d_val + i_val + n_val, t_val, rtol=1e-10, atol=1e-6)

        assert 1.0 <= res.type_i_output_multiplier <= res.type_sam_output_multiplier <= 3.5
        assert 1.0 <= res.type_i_employment_multiplier <= res.type_sam_employment_multiplier <= 3.5
        assert 0.0 < res.commuting_retention_rate <= 1.0
        assert res.environment is not None and res.environment.total_co2e_mt > 0.0

        # Exact state tax law verification
        f = res.fiscal
        assert f.state_abbr == st
        assert f.grand_total > 0.0
        assert np.isclose(
            f.federal_personal_income_tax + f.federal_payroll_fica_tax + f.federal_corporate_topi_tax,
            f.federal_total,
            rtol=1e-10,
        )
        assert np.isclose(
            f.state_income_tax + f.state_sales_excise_tax + f.state_other_topi_tax,
            f.state_total,
            rtol=1e-10,
        )
        assert np.isclose(f.federal_total + f.state_total + f.local_total, f.grand_total, rtol=1e-10)

        if has_state_iit:
            assert f.state_income_tax > 0.0, f"{st} must have positive state IIT"
        else:
            assert f.state_income_tax == 0.0, f"{st} has 0% state IIT; got {f.state_income_tax}"

    # Verify at least the 4 core built states ran
    for core_st in ("NC", "TN", "NY", "DC"):
        assert core_st in results

    # Explicit cross-state fiscal assertions: TN == $0.00 state IIT; NC & NY > $0
    assert results["TN"].fiscal.state_income_tax == 0.0
    assert results["NC"].fiscal.state_income_tax > 0.0
    assert results["NY"].fiscal.state_income_tax > results["NC"].fiscal.state_income_tax
    if "TX" in results:
        assert results["TX"].fiscal.state_income_tax == 0.0
    if "CA" in results:
        assert results["CA"].fiscal.state_income_tax > 0.0


def test_dc_single_county_and_statewide_equivalence(sam: OpenSAM) -> None:
    """Verify DC (11001 vs 11000) solves cleanly with no division-by-zero or duplicate FIPS."""
    r_county = sam.shock("11001", sector="541511", output=50_000_000.0, paths=False, environment=False)
    r_state = sam.shock("11000", sector="541511", output=50_000_000.0, paths=False, environment=False)
    r_both = sam.shock(
        ["11000", "11001"], sector="541511", output=50_000_000.0, paths=False, environment=False
    )

    assert np.isfinite(r_county.total.output)
    assert np.isclose(r_county.total.output, r_state.total.output, rtol=1e-10)
    assert np.isclose(r_county.total.output, r_both.total.output, rtol=1e-10)
    assert r_county.fiscal.state_abbr == "DC"
    assert r_state.fiscal.state_abbr == "DC"


def test_non_nc_uncertainty_quantification(sam: OpenSAM) -> None:
    """Verify Monte Carlo 90% UQ loads non-NC state suppression shares dynamically."""
    res_tn = sam.shock(
        "47093",
        sector="541511",
        output=50_000_000.0,
        uncertainty=True,
        mc_draws=30,
        paths=False,
        environment=False,
    )
    assert res_tn.uncertainty is not None
    uq = res_tn.uncertainty
    assert uq.n_draws == 30
    assert 1.0 <= uq.type_sam_output_p05 <= uq.type_sam_output_p50 <= uq.type_sam_output_p95
    assert uq.total_output_p05 < uq.total_output_p95
    assert uq.total_employment_p05 < uq.total_employment_p95


# ---------------------------------------------------------------------------
# 3. Cross-State Regions & Multi-State MRIO Spillovers
# ---------------------------------------------------------------------------


def test_multistate_region_and_cross_state_mrio(sam: OpenSAM) -> None:
    """Verify cross-state merged region + intra-state TN MRIO + cross-state NC-TN & DC-NY MRIO."""
    # Cross-state merged region (Wake NC + Knox TN)
    merged = sam.shock(
        ["37183", "47093"],
        sector="541511",
        output=100_000_000.0,
        paths=False,
        environment=False,
    )
    assert merged.region_fips == ["37183", "47093"]
    assert "NC/TN" in merged.region_name
    assert merged.fiscal.state_abbr == "NC"
    assert merged.type_sam_output_multiplier >= 1.2

    # Intra-state TN MRIO (Knox + Davidson)
    tn_mrio = sam.shock(
        "47093",
        sector="541511",
        output=100_000_000.0,
        mrio=["47037"],
        paths=False,
        environment=False,
    )
    assert len(tn_mrio.mrio_spillovers) == 2
    by_fips_tn = {sp.fips: sp for sp in tn_mrio.mrio_spillovers}
    assert by_fips_tn["47093"].is_origin is True
    assert by_fips_tn["47037"].is_origin is False
    assert by_fips_tn["47037"].output > 0.0
    assert by_fips_tn["47037"].via_supply_chain_output > 0.0

    # Cross-state MRIO (Wake NC -> Knox TN)
    cross_mrio = sam.shock(
        "37183",
        sector="541511",
        output=100_000_000.0,
        mrio=["47093"],
        paths=False,
        environment=False,
    )
    assert len(cross_mrio.mrio_spillovers) == 2
    by_fips_cross = {sp.fips: sp for sp in cross_mrio.mrio_spillovers}
    assert by_fips_cross["37183"].is_origin is True
    assert by_fips_cross["47093"].is_origin is False
    assert by_fips_cross["47093"].output > 0.0
    assert by_fips_cross["47093"].via_supply_chain_output > 0.0

    # Cross-state MRIO involving single-county DC (DC -> Manhattan NY)
    dc_ny = sam.shock(
        "11001",
        sector="541511",
        output=100_000_000.0,
        mrio=["36061"],
        paths=False,
        environment=False,
    )
    assert len(dc_ny.mrio_spillovers) == 2
    by_fips_dcny = {sp.fips: sp for sp in dc_ny.mrio_spillovers}
    assert by_fips_dcny["11001"].is_origin is True
    assert by_fips_dcny["36061"].output > 0.0


# ---------------------------------------------------------------------------
# 4. Purchaser-Price BEA Margining Integration
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("sector_code", ["325412", "315000"])
def test_purchaser_price_margining_shifts_trade_and_freight(
    sam: OpenSAM,
    sector_code: str,
) -> None:
    """Verify price_basis='purchaser' populates margin_applied and shifts wholesale/retail/freight."""
    amount = 100_000_000.0
    split = sam.margin_split(sector_code)
    assert isinstance(split, MarginSplit)
    assert split.is_margined_commodity is True
    assert 0.0 < split.producer_share < 1.0
    assert np.isclose(
        split.producer_share + split.wholesale_share + split.retail_share + split.transport_share,
        1.0,
        atol=1e-10,
    )

    res_pro = sam.shock(
        "37183",
        sector=sector_code,
        output=amount,
        price_basis="producer",
    )
    res_pur = sam.shock(
        "37183",
        sector=sector_code,
        output=amount,
        price_basis="purchaser",
    )

    assert res_pro.price_basis == "producer"
    assert res_pro.margin_applied is None

    assert res_pur.price_basis == "purchaser"
    assert res_pur.margin_applied is not None
    ma = res_pur.margin_applied
    assert ma["applied"] is True
    assert ma["sector_code"] == sector_code
    assert np.isclose(ma["producer_share"], split.producer_share, rtol=1e-10)
    assert np.isclose(ma["total_margin_share"], split.total_margin_share, rtol=1e-10)
    assert len(ma["legs"]) > 1
    assert np.isclose(sum(leg["amount_usd"] for leg in ma["legs"]), amount, rtol=1e-10)
    assert np.isclose(res_pur.direct.output, amount, rtol=1e-10)

    # Exact additivity preserved under margined superposition
    assert np.isclose(
        res_pur.direct.output + res_pur.indirect.output + res_pur.induced.output,
        res_pur.total.output,
        rtol=1e-10,
    )

    # Wholesale/retail/freight output in top_sectors jumps cleanly under purchaser pricing
    margin_prefixes = ("42", "44", "45", "4B", "48")
    pro_margin_out = sum(
        s.total_output for s in res_pro.top_sectors if s.code.startswith(margin_prefixes)
    )
    pur_margin_out = sum(
        s.total_output for s in res_pur.top_sectors if s.code.startswith(margin_prefixes)
    )
    assert pur_margin_out > pro_margin_out + 10_000_000.0

    # RPC comparison for gravity agrees with solved total output
    grav_cmp = next(c for c in res_pur.rpc_comparison if c.method == "gravity")
    assert np.isclose(grav_cmp.total_output, res_pur.total.output, rtol=1e-9)


def test_purchaser_price_unmargined_service_is_identity(sam: OpenSAM) -> None:
    """Pure service sector (541511) has zero BEA margin -> purchaser equals producer."""
    res_pro = sam.shock("37183", sector="541511", output=50_000_000.0, price_basis="producer")
    res_pur = sam.shock("37183", sector="541511", output=50_000_000.0, price_basis="purchaser")
    assert res_pur.margin_applied is not None
    assert res_pur.margin_applied["applied"] is False
    assert np.isclose(res_pro.total.output, res_pur.total.output, rtol=1e-12)
    assert np.isclose(res_pro.total.employment, res_pur.total.employment, rtol=1e-12)


# ---------------------------------------------------------------------------
# 5. CGE-Lite Supply-Constrained Crowding-Out Integration
# ---------------------------------------------------------------------------


def test_crowding_out_integration_and_labor_tightness_monotonicity(sam: OpenSAM) -> None:
    """Verify crowding_out=True populates supply_constrained with constrained_jobs < unconstrained."""
    res_tight = sam.shock(
        "37183",
        sector="541511",
        output=250_000_000.0,
        crowding_out=True,
        unemployment_rate=0.032,
        paths=False,
        environment=False,
    )
    res_slack = sam.shock(
        "37183",
        sector="541511",
        output=250_000_000.0,
        crowding_out=True,
        unemployment_rate=0.075,
        paths=False,
        environment=False,
    )

    assert res_tight.supply_constrained is not None
    assert res_slack.supply_constrained is not None

    sc_tight = res_tight.supply_constrained
    sc_slack = res_slack.supply_constrained

    unconstrained_jobs = sc_tight["unconstrained"]["employment"]
    constrained_jobs = sc_tight["constrained"]["employment"]
    crowded_out_jobs = sc_tight["crowded_out"]["employment"]

    assert np.isclose(unconstrained_jobs, res_tight.total.employment, rtol=1e-10)
    assert 0.0 < constrained_jobs < unconstrained_jobs
    assert crowded_out_jobs > 0.0
    assert np.isclose(constrained_jobs + crowded_out_jobs, unconstrained_jobs, rtol=1e-10)
    assert 0.0 < sc_tight["crowding_out_factor_phi"] <= 0.65
    assert sc_tight["crowding_out_factor_phi"] > sc_slack["crowding_out_factor_phi"]

    # Also test directly via ShockRequest schema fields
    req = ShockRequest(
        fips=["47093"],
        sector_code="325412",
        amount=100_000_000.0,
        price_basis="purchaser",
        apply_crowding_out=True,
        unemployment_rate=0.035,
    )
    res_combo = sam.engine.solve_shock(req)
    assert res_combo.margin_applied is not None and res_combo.margin_applied["applied"] is True
    assert res_combo.supply_constrained is not None
    assert (
        res_combo.supply_constrained["constrained"]["employment"]
        < res_combo.supply_constrained["unconstrained"]["employment"]
    )
    assert res_combo.fiscal.state_income_tax == 0.0


# ---------------------------------------------------------------------------
# 6. Expanded Python SDK: contribution() and lifecycle()
# ---------------------------------------------------------------------------


def test_sdk_contribution_and_lifecycle(sam: OpenSAM) -> None:
    """Verify OpenSAM().contribution() and OpenSAM().lifecycle() across NC and TN."""
    # Durham County Pharma HEM Contribution
    contrib_nc = sam.contribution("37063", "325412")
    assert isinstance(contrib_nc, ContributionResult)
    assert contrib_nc.region_fips == ["37063"]
    assert len(contrib_nc.target_sectors) == 1
    assert contrib_nc.target_sectors[0].code == "325412"
    assert contrib_nc.direct.output > 0.0
    assert contrib_nc.total.output >= contrib_nc.direct.output
    assert 0.0 < contrib_nc.share_of_region_gdp_pct <= 100.0
    assert contrib_nc.naive_overcount_pct >= 0.0
    assert contrib_nc.fiscal.state_abbr == "NC"
    assert contrib_nc.fiscal.state_income_tax > 0.0

    # Multi-sector Knox County TN HEM Contribution ($0 state IIT)
    contrib_tn = sam.contribution("47093", ["541700", "541511"])
    assert isinstance(contrib_tn, ContributionResult)
    assert len(contrib_tn.target_sectors) == 2
    assert contrib_tn.fiscal.state_abbr == "TN"
    assert contrib_tn.fiscal.state_income_tax == 0.0

    # Built-in 10-year AI Data Center Lifecycle preset (Wake NC)
    lc_nc = sam.lifecycle("ai_datacenter_10yr")
    assert isinstance(lc_nc, LifecycleResult)
    assert lc_nc.horizon_years == 10
    assert len(lc_nc.yearly) == 10
    assert lc_nc.npv_output > 0.0
    assert lc_nc.npv_value_added > 0.0
    assert lc_nc.cumulative_constrained_job_years is not None
    assert lc_nc.cumulative_constrained_job_years < lc_nc.cumulative_job_years
    assert lc_nc.cumulative_fiscal.state_abbr == "NC"

    # Run same 10-year preset dynamically in Knox County TN
    lc_tn = sam.lifecycle("ai_datacenter_10yr", fips="47093", apply_crowding_out=True)
    assert lc_tn.region_fips == ["47093"]
    assert lc_tn.cumulative_fiscal.state_abbr == "TN"
    assert lc_tn.cumulative_fiscal.state_income_tax == 0.0


def test_regionalizer_load_state_errors_cleanly_for_unbuilt_state() -> None:
    """Verify requesting an unbuilt state raises an informative FileNotFoundError."""
    reg = Regionalizer()
    avail = set(reg.list_available_states())
    unbuilt = next(st for st in ("WY", "ND", "VT", "AK", "SD") if st not in avail)
    with pytest.raises(FileNotFoundError, match=unbuilt):
        reg.load_state(unbuilt)
