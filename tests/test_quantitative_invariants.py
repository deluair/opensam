"""Quantitative economics, SAM/I-O balance, and numerical invariant tests.

Runs unconditionally offline on any clean checkout (zero external data artifacts)
to verify structural regional-economics theorems and regressions audited in the
OpenSAM core engine:
  1. Ghosh forward extraction linkage directionality (Miller & Lahr 2001)
  2. Multi-sector HEM Schur-complement equivalence & full-economy extraction
  3. Miyazawa (1976) / Sherman-Morrison closed-SAM identity & monotonicity
  4. Shifted spectral radius exactness on periodic, nilpotent & reducible matrices
  5. Classical 2D Flegg-Webber (1997, 2000) FLQ/AFLQ matrix & LQ bounds
  6. Doubly-constrained gravity cross-hauling, aggregation & input validation
  7. Purchaser-price margining UQ alignment & non-output purchaser rejection
  8. Coupled MRIO decoupled-limit exactness & multi-sector single-solve parity
  9. Fiscal 2-digit FIPS resolution, statutory top-rate cap & NaN/Inf guards
 10. MarginSplit conservation, EFSY LP deduplication & sparse RAS pruning
"""

from __future__ import annotations

import dataclasses

import duckdb
import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from opensam.ai.scenarios import CompositeScenario, SectorShockLeg, run_composite_scenario
from opensam.engine.contribution import (
    _compute_ghosh_forward_linkage,
    compute_contribution_from_sam,
)
from opensam.engine.decomposition import _path_multiplier, run_monte_carlo_uq
from opensam.engine.dynamic import (
    CrowdingOutConfig,
    LifecyclePhase,
    LifecycleRequest,
    LifecycleSectorShock,
)
from opensam.engine.environment import EnvironmentSatellite, build_epa_ghg_bea402_table
from opensam.engine.fiscal import (
    STATE_TAX_PROFILES,
    estimate_fiscal_impact,
    state_abbr_from_fips,
)
from opensam.engine.gravity_rpc import (
    compute_state_gravity_trade,
    rpc_from_trade_matrix,
    sector_distance_decay,
    solve_doubly_constrained_gravity,
)
from opensam.engine.margins import MarginSplit
from opensam.engine.mrio import (
    _solve_mrio_dense,
    _solve_mrio_iterative,
    solve_mrio_spillovers,
)
from opensam.engine.regionalize import (
    _spectral_radius_nonneg,
    compute_flq_matrix,
    compute_rpc_from_lq,
)
from opensam.engine.sam import (
    RegionalSAMEngine,
    build_closed_sam_system,
    compute_9bracket_household_closure,
)
from opensam.engine.unsuppress import solve_efsy_hierarchy_lp, unsuppress_cbp_county
from opensam.ingest.bea_io import _ras_balance
from opensam.schemas import ShockRequest

from .test_core_unit import _InMemorySAMFacade, _make_synthetic_regional_model

# ---------------------------------------------------------------------------
# 1. Ghosh Forward Extraction Linkage (Miller & Lahr 2001)
# ---------------------------------------------------------------------------


def test_ghosh_forward_linkage_exact_downstream_direction() -> None:
    """Verify FL_S = d_SR^T (I_R - B_RR)^(-1) 1_R propagates strictly downstream."""
    # 3-sector acyclic value chain:
    # Sector 0 (steel) sells $100 to Sector 1 (parts); Sector 1 sells $50 (50% of x_1=100)
    # to Sector 2 (assembly); Sector 2 sells 100% to final demand (0 intermediate sales).
    output = np.array([200.0, 100.0, 200.0], dtype=np.float64)
    z_reg = np.array(
        [
            [0.0, 100.0, 0.0],
            [0.0, 0.0, 50.0],
            [0.0, 0.0, 0.0],
        ],
        dtype=np.float64,
    )
    a_reg = z_reg / output[np.newaxis, :]

    # Extract Sector 0 -> delivers $100 to Sector 1, enabling $100 in S1 + $50 in S2 = $150
    fl_steel = _compute_ghosh_forward_linkage(
        a_reg, output, target_idxs=np.array([0]), rest_idxs=np.array([1, 2])
    )
    assert fl_steel == pytest.approx(150.0, rel=1e-12)

    # Now change Sector 0 to deliver $100 directly to final assembly (Sector 2):
    # Sector 2 has ZERO downstream buyers -> forward linkage must be exactly $100 (not $150!)
    z_final = np.array(
        [
            [0.0, 0.0, 100.0],
            [0.0, 0.0, 50.0],
            [0.0, 0.0, 0.0],
        ],
        dtype=np.float64,
    )
    a_final = z_final / output[np.newaxis, :]
    fl_to_assembly = _compute_ghosh_forward_linkage(
        a_final, output, target_idxs=np.array([0]), rest_idxs=np.array([1, 2])
    )
    assert fl_to_assembly == pytest.approx(100.0, rel=1e-12)

    # Extract final assembly Sector 2 -> zero intermediate deliveries -> FL == 0
    fl_assembly = _compute_ghosh_forward_linkage(
        a_reg, output, target_idxs=np.array([2]), rest_idxs=np.array([0, 1])
    )
    assert fl_assembly == 0.0


# ---------------------------------------------------------------------------
# 2. Multi-Sector HEM Schur-Complement & Full-Economy Extraction
# ---------------------------------------------------------------------------


def test_hem_multi_sector_schur_complement_and_full_economy_extraction() -> None:
    """Prove z_HEM == M_SAM @ [M_SS^(-1) x_S; 0_U] for multi-sector clusters & full economy."""
    model = _make_synthetic_regional_model(state_abbr="TX/TN", fips="48453")
    system = build_closed_sam_system(model)
    facade = _InMemorySAMFacade(system)
    n = len(model.codes)

    for cluster in (["325412", "541511"], ["325412", "233240", "221100"]):
        res = compute_contribution_from_sam(
            system,
            cluster,
            engine=facade,  # type: ignore[arg-type]
            include_environment=False,
        )
        idxs = np.array([model.sector_index(c) for c in cluster], dtype=np.int64)
        x_s = model.output[idxs]
        m_ss = system.M_sam[np.ix_(idxs, idxs)]
        y_tilde = np.linalg.solve(m_ss, x_s)

        z_full = system.M_sam[:, idxs] @ y_tilde
        # Exact target preservation z_S == x_S and exact multi-sector total equivalence
        assert np.allclose(z_full[idxs], x_s, rtol=1e-11)
        assert res.total.output == pytest.approx(float(z_full[:n].sum()), rel=1e-11)
        # Multi-state label 'TX/TN' resolves primary FIPS 48453 -> TX (0% state IIT)
        assert res.fiscal.state_abbr == "TX"
        assert res.fiscal.state_income_tax == 0.0

    # Full-economy extraction (all sectors): 100% regional footprint, 1.0x mult, 0 linkages
    res_all = compute_contribution_from_sam(
        system,
        list(model.codes),
        engine=facade,  # type: ignore[arg-type]
        include_environment=False,
    )
    assert res_all.share_of_region_output_pct == pytest.approx(100.0, abs=1e-10)
    assert res_all.share_of_region_gdp_pct == pytest.approx(100.0, abs=1e-10)
    assert res_all.share_of_region_employment_pct == pytest.approx(100.0, abs=1e-10)
    assert res_all.contribution_output_multiplier == pytest.approx(1.0, abs=1e-12)
    assert res_all.backward_linkage_usd == 0.0
    assert res_all.forward_linkage_usd == 0.0


# ---------------------------------------------------------------------------
# 3. Miyazawa (1976) / Sherman-Morrison Closed-SAM Identity & Monotonicity
# ---------------------------------------------------------------------------


def test_miyazawa_sherman_morrison_exact_closed_sam_identity_and_monotonicity() -> None:
    """Verify full (n+9)x(n+9) M_SAM matches exact Miyazawa partitioned inverse to 1e-12."""
    model = _make_synthetic_regional_model(state_abbr="NC", commuting_retention=0.55)
    system = build_closed_sam_system(model)
    hh = system.household_closure
    n = len(model.codes)

    y = np.array([45_000_000.0, 25_000_000.0, 10_000_000.0, 15_000_000.0, 5_000_000.0])
    z_full = system.M_sam[:, :n] @ y
    x_full = z_full[:n]
    h_full = z_full[n:]

    # Exact Miyazawa / Sherman-Morrison partitioned formula
    x_i = model.L_type_i @ y
    u_c = model.L_type_i @ model.regional_pce_vector
    p = hh.eff_consumption_row
    x_miyazawa = x_i + (float(np.dot(p, x_i)) / (1.0 - float(np.dot(p, u_c)))) * u_c

    assert np.allclose(x_full, x_miyazawa, rtol=1e-12, atol=1e-9)

    # Exact household closure accounting: sum(h_SAM) == commuting_retention * total labor income
    tot_li = float(np.dot(x_full, model.labor_income_per_output))
    assert float(h_full.sum()) == pytest.approx(model.commuting_retention_rate * tot_li, rel=1e-12)

    # Degree-1 homogeneity
    alpha = 3.7
    assert np.allclose(system.M_sam[:, :n] @ (alpha * y), alpha * z_full, rtol=1e-12)

    # Strict monotonicity in LODES8 commuting retention
    mults = []
    for ret in (0.25, 0.55, 0.90):
        sys_r = build_closed_sam_system(
            _make_synthetic_regional_model(state_abbr="NC", commuting_retention=ret)
        )
        mults.append(float(sys_r.M_sam[:n, 1].sum()))
    assert mults[0] < mults[1] < mults[2]

    # Multi-state label in compute_9bracket_household_closure resolves TX (not fallback NC)
    hh_multi_tx = compute_9bracket_household_closure(
        _make_synthetic_regional_model(state_abbr="TX/TN", fips="48453")
    )
    hh_tx = compute_9bracket_household_closure(
        _make_synthetic_regional_model(state_abbr="TX", fips="48453")
    )
    assert np.allclose(hh_multi_tx.disposable_shares, hh_tx.disposable_shares, atol=1e-12)


# ---------------------------------------------------------------------------
# 4. Spectral Radius on Periodic, Bipartite, Nilpotent & Reducible Matrices
# ---------------------------------------------------------------------------


def test_spectral_radius_periodic_bipartite_nilpotent_and_reducible() -> None:
    """Shifted power iteration must never oscillate on bipartite/periodic/nilpotent graphs."""
    # Asymmetric 2-periodic bipartite matrix (unshifted power iteration oscillates 0.11 <-> 0.50!)
    bipartite = np.array([[0.0, 0.9], [0.1, 0.0]], dtype=np.float64)
    assert _spectral_radius_nonneg(bipartite) == pytest.approx(0.3, abs=1e-9)

    # 4-periodic cycle scaled by 0.6
    cycle4 = np.array(
        [
            [0.0, 0.6, 0.0, 0.0],
            [0.0, 0.0, 0.6, 0.0],
            [0.0, 0.0, 0.0, 0.6],
            [0.6, 0.0, 0.0, 0.0],
        ],
        dtype=np.float64,
    )
    assert _spectral_radius_nonneg(cycle4) == pytest.approx(0.6, abs=1e-9)

    # Strictly nilpotent Jordan block -> exact 0.0
    nilpotent = np.array(
        [
            [0.0, 1.0, 0.5],
            [0.0, 0.0, 1.0],
            [0.0, 0.0, 0.0],
        ],
        dtype=np.float64,
    )
    assert _spectral_radius_nonneg(nilpotent) == pytest.approx(0.0, abs=1e-9)

    # Reducible block-triangular matrix -> max(0.25, 0.55) = 0.55
    reducible = np.array(
        [
            [0.25, 0.0, 0.40, 0.10],
            [0.0, 0.15, 0.20, 0.05],
            [0.0, 0.0, 0.35, 0.20],
            [0.0, 0.0, 0.20, 0.35],
        ],
        dtype=np.float64,
    )
    true_rho = float(np.max(np.abs(np.linalg.eigvals(reducible))))
    assert _spectral_radius_nonneg(reducible) == pytest.approx(true_rho, abs=1e-9)


# ---------------------------------------------------------------------------
# 5. Flegg-Webber (1997, 2000) 2D FLQ/AFLQ Matrix & LQ Bounds
# ---------------------------------------------------------------------------


def test_flegg_webber_2d_flq_aflq_matrix_and_lq_clamping() -> None:
    """Verify exact CILQ-based 2D FLQ/AFLQ properties and emp_ratio clamping."""
    slq = np.array([2.0, 0.5, 1.0, 0.0], dtype=np.float64)
    reg_emp, nat_emp, delta = 500_000.0, 160_000_000.0, 0.25
    lam = float(np.log2(1.0 + reg_emp / nat_emp)) ** delta

    flq = compute_flq_matrix(slq, reg_emp, nat_emp, flq_delta=delta, augmented=False)
    aflq = compute_flq_matrix(slq, reg_emp, nat_emp, flq_delta=delta, augmented=True)

    assert flq.shape == (4, 4)
    assert np.all((flq >= 0.0) & (flq <= 1.0))
    assert np.all((aflq >= 0.0) & (aflq <= 1.0))

    # Diagonal equals min(1, SLQ_i * lambda*)
    assert np.allclose(np.diag(flq), np.minimum(1.0, slq * lam))
    # Off-diagonal (i=0, j=1): CILQ = 2.0 / 0.5 = 4.0 -> min(1, 4.0 * lam)
    assert flq[0, 1] == pytest.approx(min(1.0, 4.0 * lam), rel=1e-12)
    # Off-diagonal (i=1, j=0): CILQ = 0.5 / 2.0 = 0.25 -> 0.25 * lam
    assert flq[1, 0] == pytest.approx(0.25 * lam, rel=1e-12)
    # Row i=3 (SLQ_3 == 0) is strictly zero across all columns
    assert np.all(flq[3, :] == 0.0)

    # AFLQ multiplies column j=0 (SLQ_0=2.0 > 1) by log2(3), leaves columns with SLQ<=1 identical
    assert np.all(aflq >= flq - 1e-12)
    assert aflq[1, 0] == pytest.approx(min(1.0, flq[1, 0] * np.log2(3.0)), rel=1e-12)
    assert np.allclose(aflq[:, 1], flq[:, 1])
    assert np.allclose(aflq[:, 2], flq[:, 2])

    # Clamping guard: reg_total_emp > nat_total_emp must not inflate lambda* > 1.0
    reg_out = np.array([1e9, 1e9, 1e9, 0.0])
    reg_dem = np.array([1e9, 1e9, 1e9, 1e9])
    rpc_slq = compute_rpc_from_lq("slq", slq, reg_out, reg_dem, 200e6, 160e6)
    rpc_flq = compute_rpc_from_lq("flq", slq, reg_out, reg_dem, 200e6, 160e6)
    assert np.all(rpc_flq <= rpc_slq + 1e-12)

    with pytest.raises(ValueError, match="flq_delta"):
        compute_rpc_from_lq("flq", slq, reg_out, reg_dem, 100.0, 1000.0, flq_delta=1.2)
    with pytest.raises(ValueError, match="flq_delta"):
        compute_flq_matrix(slq, 100.0, 1000.0, flq_delta=-0.1)


# ---------------------------------------------------------------------------
# 6. Doubly-Constrained Gravity Cross-Hauling, Aggregation & Validation
# ---------------------------------------------------------------------------


def test_gravity_cross_hauling_aggregation_and_validation() -> None:
    """Verify strict cross-hauling, union aggregation monotonicity, and input guards."""
    supply = np.array([120.0, 80.0, 40.0], dtype=np.float64)
    demand = np.array([100.0, 90.0, 50.0], dtype=np.float64)
    dist = np.array(
        [
            [12.0, 38.0, 75.0],
            [38.0, 10.0, 32.0],
            [75.0, 32.0, 14.0],
        ],
        dtype=np.float64,
    )

    t_mat = solve_doubly_constrained_gravity(
        supply, demand, dist, beta=1.35, rous_supply=1200.0, rous_demand=1200.0
    )
    # Exact mass balance
    assert np.allclose(t_mat.sum(axis=1), np.append(supply, 1200.0), rtol=1e-5)
    assert np.allclose(t_mat.sum(axis=0), np.append(demand, 1200.0), rtol=1e-5)

    # Strict cross-hauling: every active county simultaneously exports AND imports
    for r in range(3):
        assert 0.0 < t_mat[r, r] < min(supply[r], demand[r])

    # Multi-county union aggregation strictly increases internal retention vs demand-weighted avg
    single_rpcs = rpc_from_trade_matrix(t_mat, demand)
    weighted_single = float(np.dot(single_rpcs, demand) / demand.sum())
    merged_rpc = float(t_mat[:3, :3].sum() / demand.sum())
    assert merged_rpc > weighted_single

    # Invalid distance / beta guards prevent silent 0 * inf = NaN explosions
    bad_dist = dist.copy()
    bad_dist[0, 0] = 0.0
    with pytest.raises(ValueError, match="strictly positive"):
        solve_doubly_constrained_gravity(supply, demand, bad_dist, beta=1.2)
    with pytest.raises(ValueError, match="finite and positive"):
        solve_doubly_constrained_gravity(supply, demand, dist, beta=float("nan"))
    with pytest.raises(ValueError, match="strictly positive"):
        compute_state_gravity_trade(
            ["37183", "37063", "37135"],
            supply[:, None],
            demand[:, None],
            bad_dist,
            np.array([1.2]),
            np.array([1000.0]),
            np.array([1000.0]),
        )

    # Distance decay bug regressions: Durable Wood (321100) -> 0.75; Retail 4B0000 -> 2.15
    betas = sector_distance_decay(
        ["321100", "327310", "4B0000"],
        ["Durable Goods Manufacturing", "Durable Goods Manufacturing", ""],
    )
    assert betas[0] == pytest.approx(0.75)
    assert betas[1] == pytest.approx(0.95)
    assert betas[2] == pytest.approx(2.15)


# ---------------------------------------------------------------------------
# 7. Purchaser-Price Margining UQ Alignment & Non-Output Rejection
# ---------------------------------------------------------------------------


def test_purchaser_price_uq_brackets_margined_point_estimate_and_rejects_non_output() -> None:
    """Margined Monte Carlo UQ must perturb the multi-sector margined vector, not 100% producer."""
    model = _make_synthetic_regional_model(state_abbr="NC", fips="37183")
    system = build_closed_sam_system(model)
    hh = system.household_closure

    class _StubRegionalizer:
        def build_regional_io(self, fips_list, rpc_method="gravity", flq_delta=0.25, beta_scale=1.0):
            # Mild monotonic shift with beta_scale so grid interpolation exercises cleanly
            rpc_scaled = np.clip(model.rpc * (0.95 + 0.05 * beta_scale), 0.0, 1.0)
            return type("M", (), {"rpc": rpc_scaled})()

    # Margined bill of goods: 45% Pharma (low jobs/M=1.2) + 55% Retail/Restaurants (high jobs/M=14.0)
    x_margined = np.array([45_000_000.0, 0.0, 0.0, 0.0, 55_000_000.0], dtype=np.float64)
    z_marg = system.M_sam[: len(model.codes), : len(model.codes)] @ x_margined
    point_emp_margined = float(np.dot(z_marg, model.jobs_per_dollar_output))

    # Producer-only vector puts 100% into Pharma (much lower employment!)
    z_prod = system.M_sam[: len(model.codes), 0] * 100_000_000.0
    point_emp_prod = float(np.dot(z_prod, model.jobs_per_dollar_output))
    assert point_emp_margined > 3.5 * point_emp_prod

    uq_prod = run_monte_carlo_uq(
        _StubRegionalizer(),  # type: ignore[arg-type]
        model,
        direct_idx=0,
        direct_output_usd=100_000_000.0,
        eff_consumption_row=hh.eff_consumption_row,
        n_draws=60,
        suppression_shares={"37183": 0.06},
    )
    uq_marg = run_monte_carlo_uq(
        _StubRegionalizer(),  # type: ignore[arg-type]
        model,
        direct_idx=0,
        direct_output_usd=100_000_000.0,
        eff_consumption_row=hh.eff_consumption_row,
        direct_output_vec=x_margined,
        n_draws=60,
        suppression_shares={"37183": 0.06},
    )
    # Unmargined UQ completely misses the margined point estimate; margined UQ brackets it!
    assert uq_prod.total_employment_p95 < point_emp_margined
    assert uq_marg.total_employment_p05 <= point_emp_margined <= uq_marg.total_employment_p95

    # RegionalSAMEngine must reject price_basis="purchaser" on employment/labor_income shocks
    class _MiniRegionalizer:
        def build_regional_io(self, *args, **kwargs):
            return model

    engine = RegionalSAMEngine(
        regionalizer=_MiniRegionalizer(),  # type: ignore[arg-type]
        env_satellite=object(),  # type: ignore[arg-type]
    )
    with pytest.raises(ValueError, match="shock_type='output'"):
        engine.solve_shock(
            ShockRequest(
                fips=["37183"],
                sector_code="325412",
                shock_type="employment",
                amount=100.0,
                price_basis="purchaser",
            )
        )


# ---------------------------------------------------------------------------
# 8. Coupled MRIO Decoupled Limit & Multi-Sector Single-Solve Parity
# ---------------------------------------------------------------------------


def test_mrio_decoupled_limit_matches_standalone_sam_and_multisector_superposition() -> None:
    """With zero off-diagonal trade & commuting, MRIO equals standalone closed SAM to 1e-12."""
    m0 = _make_synthetic_regional_model(state_abbr="NC", fips="37183", commuting_retention=0.52)
    m1 = _make_synthetic_regional_model(state_abbr="NC", fips="37063", commuting_retention=0.30)
    s0 = build_closed_sam_system(m0)
    s1 = build_closed_sam_system(m1)
    n = len(m0.codes)

    trade_decoupled = np.zeros((2, 2, n), dtype=np.float64)
    trade_decoupled[0, 0, :] = m0.rpc
    trade_decoupled[1, 1, :] = m1.rpc
    comm_decoupled = np.diag([m0.commuting_retention_rate, m1.commuting_retention_rate])
    v_mat = np.vstack([m0.labor_income_per_output, m1.labor_income_per_output])
    props = np.array(
        [
            s0.household_closure.weighted_gross_pce_propensity,
            s1.household_closure.weighted_gross_pce_propensity,
        ]
    )
    y_blocks = np.zeros((2, n), dtype=np.float64)
    y_blocks[0, 1] = 100_000_000.0

    _, x_sam_dense = _solve_mrio_dense(
        trade_decoupled, m0.A_dom_nat, comm_decoupled, v_mat, props, m0.pce_shares, y_blocks
    )
    _, x_sam_iter = _solve_mrio_iterative(
        trade_decoupled, m0.A_dom_nat, comm_decoupled, v_mat, props, m0.pce_shares, y_blocks
    )
    expected_c0 = s0.M_sam[:n, 1] * 100_000_000.0
    assert np.allclose(x_sam_dense[0], expected_c0, rtol=1e-12, atol=1e-6)
    assert np.allclose(x_sam_iter[0], expected_c0, rtol=1e-9, atol=1e-3)
    assert np.allclose(x_sam_dense[1], 0.0, atol=1e-12)

    # Multi-sector single-solve MRIO equals exact sum of single-sector MRIO calls
    trade_coupled = trade_decoupled.copy()
    trade_coupled[0, 1, :] = 0.08
    trade_coupled[1, 0, :] = 0.06
    comm_coupled = np.array([[0.52, 0.35], [0.18, 0.30]], dtype=np.float64)

    class _MRIOStubRegionalizer:
        nat = type("Nat", (), {"A_dom": m0.A_dom_nat})()

        def build_mrio_trade_shares(self, fips_list, beta_scale=1.0):
            return {
                "fips_list": ["37183", "37063"],
                "names": ["Wake, NC", "Durham, NC"],
                "codes": list(m0.codes),
                "trade_shares": trade_coupled,
                "commuting_shares": comm_coupled,
            }

    reg = _MRIOStubRegionalizer()
    m_map = {"37183": m0, "37063": m1}
    p_map = {
        "37183": s0.household_closure.weighted_gross_pce_propensity,
        "37063": s1.household_closure.weighted_gross_pce_propensity,
    }

    sp_leg1 = solve_mrio_spillovers(
        reg,  # type: ignore[arg-type]
        ["37183"],
        ["37063"],
        "325412",
        45_000_000.0,
        county_model_getter=lambda f: m_map[f],
        propensity_getter=lambda m: p_map[m.fips_list[0]],
    )
    sp_leg2 = solve_mrio_spillovers(
        reg,  # type: ignore[arg-type]
        ["37183"],
        ["37063"],
        "722110",
        55_000_000.0,
        county_model_getter=lambda f: m_map[f],
        propensity_getter=lambda m: p_map[m.fips_list[0]],
    )
    sp_joint = solve_mrio_spillovers(
        reg,  # type: ignore[arg-type]
        ["37183"],
        ["37063"],
        "325412",
        100_000_000.0,
        sector_shocks={"325412": 45_000_000.0, "722110": 55_000_000.0},
        county_model_getter=lambda f: m_map[f],
        propensity_getter=lambda m: p_map[m.fips_list[0]],
    )

    for a, b, joint in zip(sp_leg1, sp_leg2, sp_joint, strict=True):
        assert joint.output == pytest.approx(a.output + b.output, rel=1e-12)
        assert joint.employment == pytest.approx(a.employment + b.employment, rel=1e-12)
        assert joint.via_supply_chain_output == pytest.approx(
            a.via_supply_chain_output + b.via_supply_chain_output, rel=1e-12
        )
        assert joint.via_commuting_output == pytest.approx(
            a.via_commuting_output + b.via_commuting_output, rel=1e-12
        )


# ---------------------------------------------------------------------------
# 9. Fiscal 2-Digit FIPS, Statutory Cap & NaN/Inf Guards
# ---------------------------------------------------------------------------


def test_fiscal_2digit_fips_statutory_cap_and_finite_guards(tmp_path) -> None:
    """Verify state_abbr_from_fips handles 1/2/4/5-digit codes, caps IIT, and rejects NaN/Inf."""
    assert state_abbr_from_fips("37") == "NC"
    assert state_abbr_from_fips("6") == "CA"
    assert state_abbr_from_fips("06") == "CA"
    assert state_abbr_from_fips("6085") == "CA"
    assert state_abbr_from_fips("48453") == "TX"
    with pytest.raises(ValueError):
        state_abbr_from_fips("abc")

    for abbr, prof in STATE_TAX_PROFILES.items():
        res = estimate_fiscal_impact(
            total_labor_income_usd=100_000_000.0,
            total_va_usd=160_000_000.0,
            total_topi_usd=10_000_000.0,
            total_output_usd=250_000_000.0,
            state_abbr=abbr,
            county_median_income_ratio=2.25,
        )
        eff_st_iit = res.state_income_tax / 100_000_000.0
        assert eff_st_iit <= prof.statutory_income_top_rate + 1e-12

    with pytest.raises(ValueError, match="finite"):
        estimate_fiscal_impact(float("nan"), 100.0, 5.0, 200.0)
    with pytest.raises(ValueError, match="finite"):
        estimate_fiscal_impact(50.0, float("inf"), 5.0, 200.0)

    # Environment satellite rejects non-finite deflator and vectors
    with pytest.raises(ValueError, match="deflator"):
        build_epa_ghg_bea402_table(deflator_2025_vs_2022=float("nan"))

    # Minimal EnvironmentSatellite instance for finite vector validation
    raw_csv = tmp_path / "epa.csv"
    sec_pq = tmp_path / "sec.parquet"
    out_pq = tmp_path / "epa.parquet"
    pd.DataFrame(
        [
            {
                "2017 NAICS Code": "541511",
                "Supply Chain Emission Factors without Margins": 0.1,
                "Supply Chain Emission Factors with Margins": 0.1,
                "Reference USEEIO Code": "541511",
            }
        ]
    ).to_csv(raw_csv, index=False)
    con = duckdb.connect()
    try:
        con.register("s", pd.DataFrame([{"code": "541511", "name": "Software"}]))
        con.execute(f"COPY s TO '{sec_pq}' (FORMAT PARQUET)")
    finally:
        con.close()
    sat = EnvironmentSatellite(
        parquet_path=out_pq,
        raw_csv_path=raw_csv,
        national_sectors_path=sec_pq,
        national_io_npz_path=tmp_path / "missing.npz",
    )
    with pytest.raises(ValueError, match="finite"):
        sat.estimate_vector_impact(np.array([float("nan")]))
    with pytest.raises(ValueError, match="finite"):
        sat.estimate_vector_impact(np.array([100.0]), x_induced=np.array([float("inf")]))


# ---------------------------------------------------------------------------
# 10. MarginSplit Conservation, EFSY LP Dedup, RAS Pruning & Schema Guards
# ---------------------------------------------------------------------------


def test_margins_conservation_unsuppress_dedup_ras_and_schema_guards() -> None:
    """Verify MarginSplit conservation, EFSY LP dedup/payroll raking, RAS pruning & finite schemas."""
    # MarginSplit rejects broken accounting identity or missing wholesale/retail code
    with pytest.raises(ValidationError, match="must equal 1.0"):
        MarginSplit(
            code="325412",
            name="Pharma",
            sector_group="Nondurable",
            is_margined_commodity=True,
            demand_channel="pce",
            producer_share=0.50,
            total_margin_share=0.40,
            wholesale_share=0.20,
            retail_share=0.20,
            rail_share=0.0,
            truck_share=0.0,
            water_share=0.0,
            air_share=0.0,
            pipeline_share=0.0,
            wholesale_sector_code="424200",
            retail_sector_code="446000",
        )
    with pytest.raises(ValidationError, match="wholesale_sector_code"):
        MarginSplit(
            code="325412",
            name="Pharma",
            sector_group="Nondurable",
            is_margined_commodity=True,
            demand_channel="pce",
            producer_share=0.60,
            total_margin_share=0.40,
            wholesale_share=0.40,
            retail_share=0.0,
            rail_share=0.0,
            truck_share=0.0,
            water_share=0.0,
            air_share=0.0,
            pipeline_share=0.0,
            wholesale_sector_code="",
            retail_sector_code="",
        )

    # EFSY LP deduplicates repeated children and ignores self-loops
    nodes = {
        "00": {"lb": 100.0, "ub": 100.0, "target": 100.0, "is_fixed": True},
        "54": {"lb": 40.0, "ub": 80.0, "target": 60.0, "is_fixed": False},
        "62": {"lb": 20.0, "ub": 60.0, "target": 40.0, "is_fixed": False},
    }
    solved, status, slack = solve_efsy_hierarchy_lp(
        nodes, children_map={"00": ["00", "54", "54", "62"]}
    )
    assert status == "optimal"
    assert slack == pytest.approx(0.0, abs=1e-6)
    assert solved["54"] + solved["62"] == pytest.approx(100.0, abs=1e-6)

    # CBP payroll reconciliation when Census noise makes disclosed child payroll > noisy root
    cbp_noisy = pd.DataFrame(
        [
            {"NAICS2017": "00", "EMPSZES": "001", "ESTAB": 3, "EMP": 100, "PAYANN": 5000},
            {"NAICS2017": "54", "EMPSZES": "001", "ESTAB": 2, "EMP": 80, "PAYANN": 5500},
            {"NAICS2017": "62", "EMPSZES": "001", "ESTAB": 1, "EMP": 0, "PAYANN": 0},
            {"NAICS2017": "62", "EMPSZES": "241", "ESTAB": 1, "EMP": 0, "PAYANN": 0},
        ]
    )
    res_cbp = unsuppress_cbp_county(cbp_noisy, fips="37999")
    assert res_cbp.diagnostics.wages_reconciliation_pct == pytest.approx(100.0, abs=1e-3)

    # Sparse RAS iterative zero-support pruning converges cleanly even when row 0 target == 0
    # kills column 0's only non-zero entry!
    seed = np.array(
        [
            [5.0, 1.0, 0.0],
            [0.0, 2.0, 3.0],
            [0.0, 4.0, 6.0],
        ],
        dtype=np.float64,
    )
    z_bal, _, max_err = _ras_balance(
        seed,
        row_targets=np.array([0.0, 10.0, 20.0]),
        col_targets=np.array([5.0, 12.0, 18.0]),
        tol=1e-9,
    )
    assert max_err < 1e-9
    assert np.allclose(z_bal[0, :], 0.0)
    assert np.allclose(z_bal[:, 0], 0.0)
    assert np.allclose(z_bal.sum(axis=1), [0.0, 10.0, 20.0], atol=1e-8)
    assert np.allclose(z_bal.sum(axis=0), [0.0, 12.0, 18.0], atol=1e-8)

    # Schema finite guards reject inf/nan cleanly
    with pytest.raises(ValidationError):
        ShockRequest(fips=["37183"], sector_code="541511", amount=float("inf"))
    with pytest.raises(ValidationError):
        CrowdingOutConfig(unemployment_rate=float("nan"))
    with pytest.raises(ValidationError):
        LifecycleSectorShock(sector_code="541511", amount=float("inf"))
    with pytest.raises(ValidationError):
        LifecyclePhase(
            name="Inf Weight",
            start_year=1,
            end_year=1,
            annual_weights=[float("inf")],
            shocks=[LifecycleSectorShock(sector_code="541511", amount=10.0)],
        )
    with pytest.raises(ValidationError):
        LifecycleRequest(
            fips=["37183"],
            discount_rate=float("nan"),
            phases=[
                LifecyclePhase(
                    name="P1",
                    start_year=1,
                    end_year=1,
                    shocks=[LifecycleSectorShock(sector_code="541511", amount=10.0)],
                )
            ],
        )

    # Zero-leg composite scenario preserves target state's fiscal jurisdiction (TX, not NC)
    zero_tx = run_composite_scenario(
        CompositeScenario(
            id="zero_tx",
            name="Zero Leg TX",
            description="Zero-amount leg must preserve TX state_abbr",
            fips=["48453"],
            legs=[SectorShockLeg(sector_code="541511", amount=0.0)],
        ),
        solver_fn=lambda req: pytest.fail("Should not call solver for zero-amount leg"),
    )
    assert zero_tx.fiscal.state_abbr == "TX"


# ---------------------------------------------------------------------------
# 11. Pyatt & Round (1979) Closed-SAM Multiplier Decomposition
# ---------------------------------------------------------------------------


def test_pyatt_round_multiplicative_and_additive_decomposition_of_closed_sam() -> None:
    """M_SAM = M3 M2 M1 and M - I = (M1 - I) + (M2 - I) M1 + (M3 - I) M2 M1 to 1e-12."""
    model = _make_synthetic_regional_model(state_abbr="NC", commuting_retention=0.55)
    system = build_closed_sam_system(model)
    a = system.A_sam
    dim = a.shape[0]
    n = len(model.codes)
    eye = np.eye(dim)

    # Transfer block A0 = diag(A_reg, A_HH = 0); open-loop block A* = M1 (A - A0)
    a0 = np.zeros_like(a)
    a0[:n, :n] = a[:n, :n]
    m1 = np.linalg.inv(eye - a0)
    a_star = m1 @ (a - a0)
    m2 = eye + a_star
    m3 = np.linalg.inv(eye - a_star @ a_star)

    assert np.max(np.abs(m3 @ m2 @ m1 - system.M_sam)) < 1e-12
    additive = (m1 - eye) + (m2 - eye) @ m1 + (m3 - eye) @ m2 @ m1
    assert np.max(np.abs(additive - (system.M_sam - eye))) < 1e-12

    # Each effect is non-negative, and the closed-loop component M3 is the household loop
    for block in (m1 - eye, (m2 - eye) @ m1, (m3 - eye) @ m2 @ m1):
        assert np.min(block) > -1e-12
    assert np.allclose(m1[:n, :n], model.L_type_i, rtol=1e-12, atol=1e-12)


# ---------------------------------------------------------------------------
# 12. Closed-SAM Hawkins-Simon Guard on Near-Singular / Unstable Regional Blocks
# ---------------------------------------------------------------------------


def _near_singular_model(rho_target: float):
    """Synthetic model whose regional block sits at rho(A_reg) = rho_target (full RPC)."""
    base = _make_synthetic_regional_model(state_abbr="NC", commuting_retention=0.55)
    n = len(base.codes)
    a_reg = base.A_dom_nat * (rho_target / _spectral_radius_nonneg(base.A_dom_nat))
    l_i = np.linalg.solve(np.eye(n) - a_reg, np.eye(n)) if rho_target < 1.0 else base.L_type_i
    return dataclasses.replace(
        base,
        rpc=np.ones(n),
        A_reg=a_reg,
        L_type_i=l_i,
        regional_pce_vector=base.pce_shares.copy(),
        spectral_radius=float(rho_target),
    )


@pytest.mark.parametrize("rho_reg", [0.95, 0.99])
def test_closed_sam_guard_restores_hawkins_simon_on_near_singular_block(rho_reg: float) -> None:
    """The household-closure rescale must leave rho(A_SAM) < 1 and a valid inverse.

    Regression: scaling C_H by 0.98 / rho(A_SAM) is not exact (rho is nonlinear in C_H),
    so for rho(A_reg) = 0.99 the old guard left rho(A_SAM) = 1.06 and returned a clipped,
    all-zero Type SAM block below the Type I multipliers.
    """
    model = _near_singular_model(rho_reg)
    n = len(model.codes)
    unguarded = np.zeros((n + 9, n + 9))
    hh = compute_9bracket_household_closure(model)
    unguarded[:n, :n] = model.A_reg
    unguarded[n:, :n] = np.outer(
        hh.income_weights, model.commuting_retention_rate * model.labor_income_per_output
    )
    unguarded[:n, n:] = np.outer(model.regional_pce_vector, hh.gross_pce_propensity)
    assert float(np.max(np.abs(np.linalg.eigvals(unguarded)))) > 1.0  # guard must fire

    system = build_closed_sam_system(model)
    dim = system.A_sam.shape[0]

    true_rho = float(np.max(np.abs(np.linalg.eigvals(system.A_sam))))
    expected_target = 0.98 if rho_reg < 0.98 else 0.5 * (rho_reg + 0.999)
    assert true_rho == pytest.approx(expected_target, abs=1e-8)
    assert system.spectral_radius_sam == pytest.approx(true_rho, abs=1e-6)
    assert true_rho < 0.999

    resid = np.max(np.abs((np.eye(dim) - system.A_sam) @ system.M_sam - np.eye(dim)))
    assert resid < 1e-8 * float(np.abs(system.M_sam).max())
    assert np.all(system.M_sam[:n, :n].sum(axis=0) > model.L_type_i.sum(axis=0))
    # Only C_H is rescaled; A_reg and V_H are untouched.
    assert np.array_equal(system.A_sam[:n, :n], model.A_reg)
    assert np.all(system.A_sam[:n, n:] <= unguarded[:n, n:] + 1e-15)
    assert np.array_equal(system.A_sam[n:, :n], unguarded[n:, :n])


def test_closed_sam_rejects_regional_block_violating_hawkins_simon() -> None:
    with pytest.raises(ValueError, match="Hawkins-Simon"):
        build_closed_sam_system(_near_singular_model(1.02))


# ---------------------------------------------------------------------------
# 13. RAS Zero Preservation & SPA Jacobi Path Multiplier Identity (randomized)
# ---------------------------------------------------------------------------


def test_ras_recovers_feasible_marginals_preserves_zeros_and_spa_jacobi_identity() -> None:
    rng = np.random.default_rng(20261225)
    for _ in range(25):
        n_r, n_c = (int(v) for v in rng.integers(3, 20, size=2))
        seed = rng.random((n_r, n_c)) * (rng.random((n_r, n_c)) < 0.6)
        truth = (
            seed
            * rng.uniform(0.5, 2.0, size=n_r)[:, None]
            * rng.uniform(0.5, 2.0, size=n_c)[None, :]
        )
        z, _, err = _ras_balance(
            seed, truth.sum(axis=1), truth.sum(axis=0), tol=1e-10, max_iter=5000
        )
        assert err < 1e-10
        assert np.all(z[seed == 0.0] == 0.0)
        assert np.all(z >= 0.0)

    # Defourny-Thorbecke path multiplier M_p = det((I-A)[p^c, p^c]) / det(I-A) = det(L[p, p])
    for _ in range(25):
        n = int(rng.integers(4, 10))
        a = rng.random((n, n))
        a *= rng.uniform(0.2, 0.9) / a.sum(axis=0).max()
        b = np.eye(n) - a
        l_mat = np.linalg.inv(b)
        p = tuple(int(v) for v in rng.choice(n, size=int(rng.integers(1, 4)), replace=False))
        comp = [i for i in range(n) if i not in p]
        jacobi = float(np.linalg.det(b[np.ix_(comp, comp)]) / np.linalg.det(b))
        assert jacobi >= 1.0
        assert _path_multiplier(l_mat, p) == pytest.approx(jacobi, rel=1e-12)
