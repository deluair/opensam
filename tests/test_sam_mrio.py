"""End-to-end verification tests for 9-Bracket SAM, MRIO, SPA, Monte Carlo UQ & Validation.

Runs exclusively on real processed North Carolina & BEA 2025 artifacts (zero mocks).
"""

from __future__ import annotations

import time

import numpy as np
import pytest

from opensam.engine.decomposition import (
    extract_supply_chain_paths,
    load_county_suppression_shares,
)
from opensam.engine.mrio import (
    _align_commuting_matrix,
    _solve_mrio_dense,
    _solve_mrio_iterative,
)
from opensam.engine.sam import (
    ACS_BRACKET_LABELS,
    BRACKET_DISPOSABLE_MPC,
    RegionalSAMEngine,
    compute_9bracket_household_closure,
    get_sam_engine,
    solve_shock,
)
from opensam.schemas import RPCMethod, ShockRequest
from opensam.validation.benchmark import resolve_regional_solver, run_validation_suite

from .conftest import requires_nc_and_epa

pytestmark = requires_nc_and_epa


@pytest.fixture(scope="module")
def engine() -> RegionalSAMEngine:
    """Shared cached RegionalSAMEngine instance across module tests."""
    return get_sam_engine()


def test_9bracket_sam_closure_and_hawkins_simon_stability(engine: RegionalSAMEngine) -> None:
    """Verify 9 ACS brackets, MPC gradient, Hawkins-Simon stability, and exact M_SAM inverse."""
    for fips_list in (["37183"], ["37063"], ["37135"], ["37183", "37063", "37135"], ["37000"]):
        sys_sam = engine.get_closed_sam(fips_list, rpc_method="gravity")
        hh = sys_sam.household_closure

        assert len(hh.bracket_labels) == 9
        assert hh.bracket_labels == ACS_BRACKET_LABELS
        assert np.isclose(hh.household_shares.sum(), 1.0, atol=1e-10)
        assert np.isclose(hh.income_weights.sum(), 1.0, atol=1e-10)
        assert np.all(hh.income_weights > 0.0)
        # Strictly declining empirical MPC gradient from <15k (0.92) to 200k+ (0.55)
        assert np.all(np.diff(hh.disposable_mpc) < 0.0)
        assert np.allclose(hh.disposable_mpc, BRACKET_DISPOSABLE_MPC)
        assert 0.35 <= hh.weighted_gross_pce_propensity <= 0.70

        # Full (402 + 9) x (402 + 9) closed SAM matrix stability and inverse accuracy
        assert sys_sam.A_sam.shape == (411, 411)
        assert sys_sam.M_sam.shape == (411, 411)
        assert 0.0 < sys_sam.spectral_radius_sam < 1.0

        eye = np.eye(411, dtype=np.float64)
        inv_err = float(np.max(np.abs((eye - sys_sam.A_sam) @ sys_sam.M_sam - eye)))
        assert inv_err < 1e-10

    # Joint union LODES8 retention for Research Triangle must exceed every individual county
    wake_ret = engine.get_closed_sam(["37183"]).model.commuting_retention_rate
    durham_ret = engine.get_closed_sam(["37063"]).model.commuting_retention_rate
    orange_ret = engine.get_closed_sam(["37135"]).model.commuting_retention_rate
    tri_ret = engine.get_closed_sam(["37183", "37063", "37135"]).model.commuting_retention_rate
    nc_ret = engine.get_closed_sam(["37000"]).model.commuting_retention_rate

    assert tri_ret > wake_ret
    assert tri_ret > durham_ret
    assert tri_ret > orange_ret
    assert nc_ret > tri_ret


@pytest.mark.parametrize(
    ("label", "fips_list"),
    [
        ("Wake", ["37183"]),
        ("Durham", ["37063"]),
        ("Orange", ["37135"]),
        ("Research Triangle", ["37183", "37063", "37135"]),
        ("NC Statewide", ["37000"]),
    ],
)
def test_spotlight_regions_accounting_and_bounds(
    engine: RegionalSAMEngine,
    label: str,
    fips_list: list[str],
) -> None:
    """Verify exact accounting identities, multiplier bounds, fiscal & carbon across 5 regions."""
    req = ShockRequest(
        fips=fips_list,
        sector_code="541511",  # Custom computer programming services
        shock_type="output",
        amount=100_000_000.0,
        rpc_method="gravity",
        include_paths=True,
        include_environment=True,
    )
    res = engine.solve_shock(req)

    # Accounting additivity: direct + indirect + induced == total
    for metric in ("output", "employment", "labor_income", "value_added"):
        d_val = getattr(res.direct, metric)
        i_val = getattr(res.indirect, metric)
        n_val = getattr(res.induced, metric)
        t_val = getattr(res.total, metric)
        assert d_val > 0.0, f"{label}: direct {metric} must be positive"
        assert i_val >= 0.0
        assert n_val >= 0.0
        assert np.isclose(d_val + i_val + n_val, t_val, rtol=1e-10, atol=1e-6)

    # Multiplier bounds
    assert 1.0 <= res.type_i_output_multiplier <= res.type_sam_output_multiplier <= 3.5
    assert 1.0 <= res.type_i_employment_multiplier <= res.type_sam_employment_multiplier <= 3.5
    assert res.type_sam_labor_income_multiplier >= 1.0
    assert res.type_sam_va_multiplier >= 1.0

    # Fiscal exact sub-totals
    f = res.fiscal
    assert f.state_abbr == "NC"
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
    assert np.isclose(f.local_property_sales_tax, f.local_total, rtol=1e-10)
    assert np.isclose(f.federal_total + f.state_total + f.local_total, f.grand_total, rtol=1e-10)

    # EPA USEEIO CO2e satellite populated and additive
    assert res.environment is not None
    assert res.environment.direct_co2e_mt >= 0.0
    assert res.environment.upstream_co2e_mt > 0.0
    assert res.environment.total_co2e_mt > 0.0
    assert res.environment.intensity_kg_per_usd > 0.0
    assert np.isclose(
        res.environment.direct_co2e_mt + res.environment.upstream_co2e_mt,
        res.environment.total_co2e_mt,
        rtol=1e-10,
    )
    assert len(res.top_sectors) > 0
    assert len(res.rpc_comparison) == 4


def test_shock_type_exact_equivalence(engine: RegionalSAMEngine) -> None:
    """Verify output, employment, and labor_income shocks match to < 1e-6 relative error."""
    sys_wake = engine.get_closed_sam(["37183"], rpc_method="gravity")
    idx = sys_wake.model.sector_index("541511")
    out_usd = 50_000_000.0
    equiv_jobs = out_usd * float(sys_wake.model.jobs_per_dollar_output[idx])
    equiv_li = out_usd * float(sys_wake.model.labor_income_per_output[idx])

    res_out = engine.solve_shock(
        ShockRequest(fips=["37183"], sector_code="541511", shock_type="output", amount=out_usd)
    )
    res_emp = engine.solve_shock(
        ShockRequest(
            fips=["37183"], sector_code="541511", shock_type="employment", amount=equiv_jobs
        )
    )
    res_li = engine.solve_shock(
        ShockRequest(
            fips=["37183"], sector_code="541511", shock_type="labor_income", amount=equiv_li
        )
    )

    for alt in (res_emp, res_li):
        for field in ("direct", "indirect", "induced", "total"):
            b0 = getattr(res_out, field)
            b1 = getattr(alt, field)
            for metric in ("output", "employment", "labor_income", "value_added"):
                v0 = getattr(b0, metric)
                v1 = getattr(b1, metric)
                assert np.isclose(v0, v1, rtol=1e-6, atol=1e-6)
        assert np.isclose(
            res_out.type_sam_output_multiplier, alt.type_sam_output_multiplier, rtol=1e-6
        )
        assert np.isclose(res_out.fiscal.grand_total, alt.fiscal.grand_total, rtol=1e-6)
        assert res_out.environment is not None and alt.environment is not None
        assert np.isclose(
            res_out.environment.total_co2e_mt, alt.environment.total_co2e_mt, rtol=1e-6
        )


def test_all_four_rpc_methods_and_cross_hauling_realism(engine: RegionalSAMEngine) -> None:
    """Verify all 4 RPC methods stay in [1.0, 3.5] and Gravity/FLQ avoid SLQ upward bias."""
    methods: tuple[RPCMethod, ...] = ("gravity", "flq", "aflq", "slq")
    by_method: dict[RPCMethod, float] = {}

    for method in methods:
        res = engine.solve_shock(
            ShockRequest(
                fips=["37183"],
                sector_code="622000",  # Hospitals
                shock_type="output",
                amount=100_000_000.0,
                rpc_method=method,
                include_paths=False,
                include_environment=False,
            )
        )
        assert 1.0 <= res.type_i_output_multiplier <= res.type_sam_output_multiplier <= 3.5
        by_method[method] = res.type_sam_output_multiplier

    # Cross-hauling realism: naive SLQ overstates multipliers relative to Gravity and FLQ
    assert by_method["gravity"] <= by_method["slq"] + 1e-9
    assert by_method["flq"] <= by_method["slq"] + 1e-9

    # rpc_comparison attached to a single result matches individual method runs
    base = engine.solve_shock(
        ShockRequest(fips=["37183"], sector_code="622000", amount=100_000_000.0)
    )
    comp_map = {c.method: c.type_sam_output_multiplier for c in base.rpc_comparison}
    assert set(comp_map.keys()) == set(methods)
    for method in methods:
        assert np.isclose(comp_map[method], by_method[method], rtol=1e-10)


def test_mrio_durham_pharma_spillovers_to_wake_and_orange(engine: RegionalSAMEngine) -> None:
    """$100M Pharma Mfg (325412) in Durham (37063) -> positive B2B & LODES spillovers into Wake & Orange."""
    standalone = engine.solve_shock(
        ShockRequest(
            fips=["37063"],
            sector_code="325412",
            shock_type="output",
            amount=100_000_000.0,
            rpc_method="gravity",
            include_mrio=False,
        )
    )
    with_mrio = engine.solve_shock(
        ShockRequest(
            fips=["37063"],
            sector_code="325412",
            shock_type="output",
            amount=100_000_000.0,
            rpc_method="gravity",
            include_mrio=True,
            mrio_fips=["37183", "37135"],
        )
    )

    assert len(with_mrio.mrio_spillovers) == 3
    by_fips = {sp.fips: sp for sp in with_mrio.mrio_spillovers}
    durham = by_fips["37063"]
    wake = by_fips["37183"]
    orange = by_fips["37135"]

    assert durham.is_origin is True
    assert wake.is_origin is False
    assert orange.is_origin is False

    # Positive B2B supply-chain AND positive LODES8 commuting spillovers in both neighbors
    assert wake.via_supply_chain_output > 0.0
    assert wake.via_commuting_output > 0.0
    assert orange.via_supply_chain_output > 0.0
    assert orange.via_commuting_output > 0.0
    assert np.isclose(
        wake.via_supply_chain_output + wake.via_commuting_output, wake.output, rtol=1e-8
    )
    assert np.isclose(
        orange.via_supply_chain_output + orange.via_commuting_output, orange.output, rtol=1e-8
    )

    # Wake receives far more Durham commuter income than Orange (34.2% vs 6.4% LODES8 share)
    assert wake.via_commuting_output > orange.via_commuting_output

    # Conservation & feedback: MRIO total > standalone, and even Durham's own output >= standalone
    mrio_tot_out = sum(sp.output for sp in with_mrio.mrio_spillovers)
    mrio_tot_emp = sum(sp.employment for sp in with_mrio.mrio_spillovers)
    assert mrio_tot_out > standalone.total.output
    assert mrio_tot_emp > standalone.total.employment
    assert durham.output >= standalone.total.output - 1e-3


def test_mrio_dense_and_iterative_solvers_agree(engine: RegionalSAMEngine) -> None:
    """Verify matrix-free iterative MRIO solver matches direct dense LU solver to < 1e-8."""
    all_fips = ["37063", "37183", "37135"]
    mrio_data = engine.regionalizer.build_mrio_trade_shares(all_fips, beta_scale=1.0)
    models = [engine.get_closed_sam([f], rpc_method="gravity").model for f in all_fips]
    v_mat = np.vstack([m.labor_income_per_output for m in models])
    propensities = np.array(
        [compute_9bracket_household_closure(m).weighted_gross_pce_propensity for m in models]
    )
    macro_ret = np.array([m.commuting_retention_rate for m in models])
    comm_mat = _align_commuting_matrix(mrio_data["commuting_shares"], macro_ret)

    idx = mrio_data["codes"].index("325412")
    y_blocks = np.zeros((3, len(mrio_data["codes"])), dtype=np.float64)
    y_blocks[0, idx] = 100_000_000.0

    x_i_dense, x_sam_dense = _solve_mrio_dense(
        mrio_data["trade_shares"],
        engine.regionalizer.nat.A_dom,
        comm_mat,
        v_mat,
        propensities,
        models[0].pce_shares,
        y_blocks,
    )
    x_i_iter, x_sam_iter = _solve_mrio_iterative(
        mrio_data["trade_shares"],
        engine.regionalizer.nat.A_dom,
        comm_mat,
        v_mat,
        propensities,
        models[0].pce_shares,
        y_blocks,
    )

    assert np.allclose(x_i_dense, x_i_iter, rtol=1e-8, atol=1e-3)
    assert np.allclose(x_sam_dense, x_sam_iter, rtol=1e-8, atol=1e-3)


def test_structural_path_analysis_exactness_and_realism(engine: RegionalSAMEngine) -> None:
    """Verify Defourny-Thorbecke SPA exactness on 3x3 toy matrix and real NC Tier-1/Tier-2 paths."""
    # Exact mathematical check: sum of elementary paths 0 -> 2 equals L[2, 0] * x_0
    a_toy = np.array(
        [
            [0.10, 0.05, 0.02],
            [0.25, 0.08, 0.04],
            [0.15, 0.20, 0.05],
        ],
        dtype=np.float64,
    )
    l_toy = np.linalg.inv(np.eye(3) - a_toy)
    paths_toy = extract_supply_chain_paths(
        a_toy,
        direct_idx=0,
        direct_output_usd=100.0,
        sector_codes=["S0", "S1", "S2"],
        sector_names=["Sec0", "Sec1", "Sec2"],
        L_type_i=l_toy,
        top_k=20,
    )
    to_s2 = sum(p.output_usd for p in paths_toy if p.path_codes[-1] == "S2")
    assert np.isclose(to_s2, float(l_toy[2, 0]) * 100.0, rtol=1e-10)

    # Real NC Durham Pharma Mfg ($100M) SPA check
    res = engine.solve_shock(
        ShockRequest(
            fips=["37063"],
            sector_code="325412",
            amount=100_000_000.0,
            include_paths=True,
        )
    )
    paths = res.supply_chain_paths
    assert len(paths) >= 6
    tiers = {p.tier for p in paths}
    assert 1 in tiers
    assert 2 in tiers
    # Sorted strictly descending by output_usd
    outs = [p.output_usd for p in paths]
    assert outs == sorted(outs, reverse=True)
    # Realistic pharmaceutical supplying sectors appear (wholesale drugs 424200 or management 550000)
    terminal_codes = {p.path_codes[-1] for p in paths}
    assert "424200" in terminal_codes or "550000" in terminal_codes
    for p in paths:
        assert p.output_usd > 0.0
        assert 0.0 < p.share_of_indirect_pct <= 100.0


def test_monte_carlo_uq_ordering_and_suppression_honesty(engine: RegionalSAMEngine) -> None:
    """Verify p05 <= p50 <= p95, speed, and Durham CI width > Wake CI width (39.3% vs 6.0% supp)."""
    shares = load_county_suppression_shares()
    assert shares["37063"] > 0.35  # Durham ~39.3%
    assert shares["37183"] < 0.10  # Wake ~6.0%

    t0 = time.perf_counter()
    for sector_code in ("325412", "541511", "622000"):
        res_wake = engine.solve_shock(
            ShockRequest(
                fips=["37183"],
                sector_code=sector_code,
                amount=100_000_000.0,
                include_uncertainty=True,
                mc_draws=80,
                include_paths=False,
                include_environment=False,
            )
        )
        res_durham = engine.solve_shock(
            ShockRequest(
                fips=["37063"],
                sector_code=sector_code,
                amount=100_000_000.0,
                include_uncertainty=True,
                mc_draws=80,
                include_paths=False,
                include_environment=False,
            )
        )

        for res in (res_wake, res_durham):
            uq = res.uncertainty
            assert uq is not None
            assert uq.n_draws == 80
            assert uq.type_sam_output_p05 <= uq.type_sam_output_p50 <= uq.type_sam_output_p95
            assert uq.total_output_p05 < uq.total_output_p95
            assert uq.total_employment_p05 < uq.total_employment_p95

        assert res_wake.uncertainty is not None and res_durham.uncertainty is not None
        wake_width = (
            res_wake.uncertainty.type_sam_output_p95 - res_wake.uncertainty.type_sam_output_p05
        )
        durham_width = (
            res_durham.uncertainty.type_sam_output_p95 - res_durham.uncertainty.type_sam_output_p05
        )
        assert durham_width > wake_width, (
            f"Expected Durham CI width ({durham_width:.4f}) > Wake ({wake_width:.4f}) "
            f"for {sector_code} due to 39.3% vs 6.0% pre-LP suppression"
        )

    elapsed = time.perf_counter() - t0
    assert elapsed < 10.0, f"Monte Carlo UQ across 6 runs took {elapsed:.2f}s"


def test_benchmark_autodiscovery_and_full_validation_pass() -> None:
    """Verify benchmark.py auto-discovers opensam.engine.sam.solve_shock and passes all 3 gates."""
    solver_fn, solver_name = resolve_regional_solver()
    assert solver_fn is solve_shock
    assert solver_name == "opensam.engine.sam.solve_shock"

    report = run_validation_suite()
    assert report.overall_passed is True
    assert all(c.status == "PASS" for c in report.checks)
    assert len(report.benchmark_table) == 25
    assert len(report.rpc_comparison_table) == 20
    assert len(report.mrio_table) == 2
