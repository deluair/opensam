"""Verification tests for HEM Industry Contribution, CGE-Lite Crowding-Out, and Lifecycle NPV.

Runs exclusively on real processed North Carolina & BEA 2025 artifacts (zero mocks).
"""

from __future__ import annotations

import numpy as np
import pytest

from opensam.engine.contribution import (
    ContributionResult,
    run_industry_contribution,
)
from opensam.engine.dynamic import (
    LIFECYCLE_PRESETS,
    CrowdingOutConfig,
    LifecyclePhase,
    LifecycleRequest,
    LifecycleSectorShock,
    apply_supply_constraint,
    get_lifecycle_preset,
    list_lifecycle_presets,
    run_lifecycle_scenario,
)
from opensam.engine.sam import RegionalSAMEngine, get_sam_engine
from opensam.schemas import ShockRequest

from .conftest import requires_nc_and_epa

pytestmark = requires_nc_and_epa


@pytest.fixture(scope="module")
def engine() -> RegionalSAMEngine:
    """Shared cached RegionalSAMEngine instance across module tests."""
    return get_sam_engine()


# ---------------------------------------------------------------------------
# 1. Hypothetical Extraction Method (HEM) Industry Contribution Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fips", "sector_code", "label"),
    [
        (["37063"], "325412", "Durham Pharmaceutical Preparation Mfg"),
        (["37183"], "541511", "Wake Custom Computer Programming"),
        (["37183"], "622000", "Wake Hospitals"),
    ],
)
def test_hem_single_sector_contribution_nc_spotlights(
    engine: RegionalSAMEngine,
    fips: list[str],
    sector_code: str,
    label: str,
) -> None:
    """Verify exact zero-double-counting HEM contribution on 3 NC spotlight sectors."""
    sys_sam = engine.get_closed_sam(fips, rpc_method="gravity")
    model = sys_sam.model
    idx = model.sector_index(sector_code)

    actual_output = float(model.output[idx])
    actual_emp = float(model.employment[idx])
    actual_li = float(model.labor_income[idx])
    actual_va = float(model.value_added[idx])
    assert actual_output > 0.0, f"{label} must have positive observed regional output"

    res: ContributionResult = run_industry_contribution(
        fips=fips,
        sector_codes=[sector_code],
        rpc_method="gravity",
        engine=engine,
    )

    # 1. Direct equals exact observed regional accounts (ZERO own-sector double-counting!)
    assert np.isclose(res.direct.output, actual_output, rtol=1e-10), label
    assert np.isclose(res.direct.employment, actual_emp, rtol=1e-10), label
    assert np.isclose(res.direct.labor_income, actual_li, rtol=1e-10), label
    assert np.isclose(res.direct.value_added, actual_va, rtol=1e-10), label

    # 2. Exact additive decomposition: direct + indirect + induced == total
    assert np.isclose(
        res.direct.output + res.indirect.output + res.induced.output,
        res.total.output,
        rtol=1e-10,
    )
    assert np.isclose(
        res.direct.employment + res.indirect.employment + res.induced.employment,
        res.total.employment,
        rtol=1e-10,
    )
    assert res.total.output >= res.direct.output
    assert res.total.employment >= res.direct.employment
    assert res.total.value_added >= res.direct.value_added
    assert res.indirect.output >= 0.0
    assert res.induced.output >= 0.0

    # 3. Shares strictly inside (0, 100) and naive_overcount_pct >= 0
    assert 0.0 < res.share_of_region_gdp_pct < 100.0
    assert 0.0 < res.share_of_region_employment_pct < 100.0
    assert 0.0 < res.share_of_region_output_pct < 100.0
    assert res.naive_overcount_pct >= 0.0

    # 4. Total output strictly <= naive multiplier * actual_output
    naive_mult = float(sys_sam.M_sam[: len(model.codes), idx].sum())
    naive_output = naive_mult * actual_output
    assert np.isclose(res.naive_total_output_usd, naive_output, rtol=1e-10)
    assert res.total.output <= naive_output + 1e-6

    # 5. Exact Schur-complement equivalence: M_SAM @ [x_k / M_SAM[k, k] * e_k; 0] == total
    m_kk = float(sys_sam.M_sam[idx, idx])
    y_tilde = actual_output / m_kk
    schur_total_out = float((sys_sam.M_sam[: len(model.codes), idx] * y_tilde).sum())
    assert np.isclose(res.total.output, schur_total_out, rtol=1e-8)

    # 6. Linkages, fiscal, carbon satellite, and supported non-target sectors
    assert np.isclose(
        res.backward_linkage_usd,
        res.indirect.output + res.induced.output,
        rtol=1e-10,
    )
    assert res.backward_linkage_type_i_usd == pytest.approx(res.indirect.output)
    assert res.forward_linkage_usd >= 0.0
    assert res.fiscal.grand_total > 0.0
    assert np.isclose(
        res.fiscal.federal_total + res.fiscal.state_total + res.fiscal.local_total,
        res.fiscal.grand_total,
        rtol=1e-10,
    )
    assert res.environment is not None
    assert res.environment.total_co2e_mt > 0.0
    assert len(res.top_supported_sectors) > 0
    assert all(s.code != sector_code for s in res.top_supported_sectors)


def test_hem_multi_sector_cluster_prevents_cross_sector_double_counting(
    engine: RegionalSAMEngine,
) -> None:
    """Multi-sector life sciences cluster extraction strictly beats sum of single-sector runs."""
    fips = ["37063"]  # Durham County
    cluster = ["325412", "325414", "541700"]  # Pharma + Biologics + Scientific R&D

    joint = run_industry_contribution(fips=fips, sector_codes=cluster, engine=engine)
    singles = [
        run_industry_contribution(fips=fips, sector_codes=[c], engine=engine) for c in cluster
    ]

    # Joint direct equals exact sum of individual sector actual outputs
    assert np.isclose(
        joint.direct.output,
        sum(s.direct.output for s in singles),
        rtol=1e-10,
    )
    # Joint total <= sum of individual totals (removes cross-cluster double-counting!)
    assert joint.total.output <= sum(s.total.output for s in singles) + 1e-6
    assert joint.naive_overcount_pct > 0.0
    assert 0.0 < joint.share_of_region_gdp_pct <= 100.0
    assert all(sec.code not in set(cluster) for sec in joint.top_supported_sectors)


# ---------------------------------------------------------------------------
# 2. Supply-Constrained / Labor-Market Crowding-Out (CGE-Lite) Tests
# ---------------------------------------------------------------------------


def test_supply_constraint_slack_vs_tight_monotonicity(engine: RegionalSAMEngine) -> None:
    """Slack labor market has near-zero crowding out; tighter markets dampen monotonically."""
    shock_req = ShockRequest(
        fips=["37183"],  # Wake County
        sector_code="541511",  # Custom computer programming
        shock_type="output",
        amount=250_000_000.0,
        rpc_method="gravity",
        include_paths=False,
        include_uncertainty=False,
    )
    shock_res = engine.solve_shock(shock_req)
    reg_model = engine.get_closed_sam(["37183"], rpc_method="gravity").model

    slack = apply_supply_constraint(
        shock_res,
        reg_model,
        CrowdingOutConfig(unemployment_rate=0.090, nairu=0.042, wage_elasticity_sigma=0.65),
    )
    moderate = apply_supply_constraint(
        shock_res,
        reg_model,
        CrowdingOutConfig(unemployment_rate=0.045, nairu=0.042, wage_elasticity_sigma=0.65),
    )
    tight = apply_supply_constraint(
        shock_res,
        reg_model,
        CrowdingOutConfig(unemployment_rate=0.025, nairu=0.042, wage_elasticity_sigma=0.65),
    )

    # Slack market: near-zero crowding out (< 2%)
    assert slack.labor_market_regime == "slack"
    assert 0.0 <= slack.crowding_out_factor_phi < 0.02
    assert slack.wage_pressure_bps < 5.0

    # Tight market: meaningful crowding out in [0.15, 0.65]
    assert tight.labor_market_regime in ("tight", "overheated")
    assert 0.15 <= tight.crowding_out_factor_phi <= 0.65
    assert tight.wage_pressure_bps > slack.wage_pressure_bps

    # Strict monotonic dampening as unemployment falls
    assert slack.crowding_out_factor_phi < moderate.crowding_out_factor_phi < tight.crowding_out_factor_phi
    assert tight.constrained.employment < moderate.constrained.employment < slack.constrained.employment
    assert tight.constrained.output < moderate.constrained.output < slack.constrained.output
    assert tight.constrained.value_added < moderate.constrained.value_added < slack.constrained.value_added
    assert tight.constrained.employment < tight.unconstrained.employment
    assert tight.constrained_fiscal.grand_total < tight.unconstrained_fiscal.grand_total

    # Exact accounting identity: constrained + crowded_out == unconstrained
    for res in (slack, moderate, tight):
        assert np.isclose(
            res.constrained.output + res.crowded_out.output,
            res.unconstrained.output,
            rtol=1e-10,
        )
        assert np.isclose(
            res.constrained.employment + res.crowded_out.employment,
            res.unconstrained.employment,
            rtol=1e-10,
        )
        assert np.isclose(
            res.constrained_fiscal.federal_total
            + res.constrained_fiscal.state_total
            + res.constrained_fiscal.local_total,
            res.constrained_fiscal.grand_total,
            rtol=1e-10,
        )


# ---------------------------------------------------------------------------
# 3. Multi-Year Project Lifecycle & Social NPV Tests
# ---------------------------------------------------------------------------


def test_ai_datacenter_10yr_lifecycle_preset(engine: RegionalSAMEngine) -> None:
    """Verify 10-year Wake County $500M AI Data Center lifecycle preset end-to-end."""
    assert "ai_datacenter_10yr" in LIFECYCLE_PRESETS
    assert "triangle_biomanufacturing_10yr" in LIFECYCLE_PRESETS
    presets_meta = list_lifecycle_presets()
    assert presets_meta["ai_datacenter_10yr"]["horizon_years"] == 10

    req = get_lifecycle_preset("ai_datacenter_10yr")
    res = run_lifecycle_scenario(req, engine=engine)

    # 10 yearly rows in order 1..10
    assert res.horizon_years == 10
    assert len(res.yearly) == 10
    assert [y.year for y in res.yearly] == list(range(1, 11))

    # Direct output matches $500M CapEx (Y1-Y2) + $800M OpEx (Y3-Y10) = $1.3B
    assert np.isclose(res.cumulative_direct_output, 1_300_000_000.0, rtol=1e-8)

    # Years 1-2 CapEx: temporary construction job-years peak, zero permanent jobs
    y1, y2 = res.yearly[0], res.yearly[1]
    assert y1.temporary_jobs > 0.0 and y1.permanent_jobs == 0.0
    assert y2.temporary_jobs > 0.0 and y2.permanent_jobs == 0.0
    assert np.isclose(res.peak_construction_jobs, max(y1.temporary_jobs, y2.temporary_jobs))

    # Years 3-10 OpEx: permanent steady-state ongoing jobs, zero temporary jobs
    opex_years = res.yearly[2:]
    assert len(opex_years) == 8
    for row in opex_years:
        assert row.temporary_jobs == 0.0
        assert row.permanent_jobs > 0.0
        assert np.isclose(row.permanent_jobs, res.steady_state_permanent_jobs, rtol=1e-6)

    # Peak CapEx construction jobs exceed steady-state OpEx jobs for capital-intensive data center
    assert res.peak_construction_jobs > res.steady_state_permanent_jobs

    # Positive NPV strictly less than undiscounted cumulative totals when discount_rate > 0
    assert res.discount_rate == pytest.approx(0.035)
    assert 0.0 < res.npv_output < res.cumulative_total_output
    assert 0.0 < res.npv_value_added < res.cumulative_value_added
    assert 0.0 < res.npv_labor_income < res.cumulative_labor_income
    assert 0.0 < res.npv_fiscal_total < res.cumulative_fiscal.grand_total
    assert np.isclose(
        res.npv_federal_tax + res.npv_state_tax + res.npv_local_tax,
        res.npv_fiscal_total,
        rtol=1e-10,
    )

    # Positive cumulative fiscal revenues & EPA USEEIO CO2e metric tons
    assert res.cumulative_fiscal.grand_total > 0.0
    assert res.cumulative_co2e_mt > 0.0
    assert np.isclose(
        res.cumulative_direct_co2e_mt + res.cumulative_upstream_co2e_mt,
        res.cumulative_co2e_mt,
        rtol=1e-10,
    )

    # Side-by-side CGE-Lite supply-constrained trajectory strictly dampens linear SAM
    assert res.cumulative_constrained_output is not None
    assert res.npv_constrained_output is not None
    assert res.avg_crowding_out_phi is not None
    assert 0.0 < res.avg_crowding_out_phi <= 0.65
    assert res.cumulative_constrained_output < res.cumulative_total_output
    assert res.npv_constrained_output < res.npv_output


def test_triangle_biomanufacturing_preset_and_custom_ramp(engine: RegionalSAMEngine) -> None:
    """Verify Durham $300M Biopharma preset plus custom weighted-ramp multi-phase lifecycle."""
    bio_req = get_lifecycle_preset("triangle_biomanufacturing_10yr")
    bio_res = run_lifecycle_scenario(bio_req, engine=engine)

    assert bio_res.horizon_years == 10
    assert np.isclose(bio_res.cumulative_direct_output, 2_300_000_000.0, rtol=1e-8)
    assert 0.0 < bio_res.npv_value_added < bio_res.cumulative_value_added
    assert bio_res.cumulative_co2e_mt > 0.0

    # Custom project with 0% discount rate -> NPV == undiscounted sum identically
    custom_req = LifecycleRequest(
        name="Zero-Discount Ramp Sanity Check",
        fips=["37183"],
        phases=[
            LifecyclePhase(
                name="Buildout",
                phase_type="capex",
                start_year=1,
                end_year=2,
                annual_weights=[0.4, 0.6],
                shocks=[LifecycleSectorShock(sector_code="2332A0", amount=100_000_000.0)],
            ),
            LifecyclePhase(
                name="Operations",
                phase_type="opex",
                start_year=2,
                end_year=4,
                shocks=[LifecycleSectorShock(sector_code="541511", amount=50_000_000.0)],
            ),
        ],
        discount_rate=0.0,
        include_supply_constraint=False,
    )
    custom_res = run_lifecycle_scenario(custom_req, engine=engine)
    assert custom_res.horizon_years == 4
    assert np.isclose(custom_res.npv_output, custom_res.cumulative_total_output, rtol=1e-10)
    # Year 2 has overlapping CapEx + OpEx -> both temporary and permanent jobs positive!
    y2 = custom_res.yearly[1]
    assert y2.temporary_jobs > 0.0 and y2.permanent_jobs > 0.0
    assert np.isclose(y2.temporary_jobs + y2.permanent_jobs, y2.total.employment, rtol=1e-10)
