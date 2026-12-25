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
from fastapi.testclient import TestClient
from pydantic import ValidationError
from typer.testing import CliRunner

from opensam.ai.mcp_server import handle_jsonrpc_message
from opensam.ai.nl_parser import _parse_amount_and_type
from opensam.ai.scenarios import CompositeScenario, SectorShockLeg, run_composite_scenario
from opensam.api.server import app as fastapi_app
from opensam.cli import app as cli_app
from opensam.client import OpenSAM
from opensam.engine.contribution import (
    _compute_ghosh_forward_linkage,
    compute_contribution_from_sam,
)
from opensam.engine.decomposition import (
    _interp_rpc_grid,
    _path_multiplier,
    extract_supply_chain_paths,
    run_monte_carlo_uq,
)
from opensam.engine.dynamic import (
    CrowdingOutConfig,
    LifecyclePhase,
    LifecycleRequest,
    LifecycleSectorShock,
    _compute_supply_constraint_core,
    run_lifecycle_scenario,
)
from opensam.engine.environment import EnvironmentSatellite, build_epa_ghg_bea402_table
from opensam.engine.fiscal import (
    STATE_TAX_PROFILES,
    estimate_fiscal_impact,
    state_abbr_from_fips,
)
from opensam.engine.gravity_rpc import (
    compute_distance_matrix,
    compute_state_gravity_trade,
    rpc_from_trade_matrix,
    sector_distance_decay,
    solve_doubly_constrained_gravity,
)
from opensam.engine.margins import MarginSplit, _to_float, clear_margins_cache, get_margin_split
from opensam.engine.mrio import (
    _solve_mrio_dense,
    _solve_mrio_iterative,
    solve_mrio_spillovers,
)
from opensam.engine.regionalize import (
    _spectral_radius_nonneg,
    compute_flq_matrix,
    compute_rpc_from_lq,
    compute_slq_vector,
)
from opensam.engine.sam import (
    RegionalSAMEngine,
    _resolve_direct_output_usd,
    build_closed_sam_system,
    compute_9bracket_household_closure,
)
from opensam.engine.unsuppress import solve_efsy_hierarchy_lp, unsuppress_cbp_county
from opensam.ingest.bea_io import _ras_balance
from opensam.schemas import ImpactBreakdown, ShockRequest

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


# ---------------------------------------------------------------------------
# 14. MRIO Hawkins-Simon Stability, Singular & Non-Convergence Guards
# ---------------------------------------------------------------------------


def test_mrio_dense_and_iterative_reject_supercritical_and_singular_systems() -> None:
    """Supercritical or singular MRIO systems must raise ValueError, never silently clip to 0."""
    pce = np.array([1.0], dtype=np.float64)
    y_b = np.array([[100.0], [0.0]], dtype=np.float64)
    comm = np.eye(2, dtype=np.float64) * 0.5
    v_mat = np.ones((2, 1), dtype=np.float64) * 0.5
    props = np.array([0.5, 0.5], dtype=np.float64)

    # 1. Supercritical Type I block (rho(A_I) = 1.44 > 1)
    ts_super = np.ones((2, 2, 1), dtype=np.float64) * 0.8
    a_super = np.array([[0.9]], dtype=np.float64)
    with pytest.raises(ValueError, match="Hawkins-Simon"):
        _solve_mrio_dense(ts_super, a_super, comm, v_mat, props, pce, y_b)
    with pytest.raises(ValueError, match="converge|Hawkins-Simon"):
        _solve_mrio_iterative(ts_super, a_super, comm, v_mat, props, pce, y_b, max_iter=40)

    # 2. Stable Type I (rho=0.56) but supercritical closed MRIO-SAM (rho > 1)
    ts_ok = np.array([[[0.5], [0.2]], [[0.2], [0.5]]], dtype=np.float64)
    a_ok = np.array([[0.8]], dtype=np.float64)
    comm_hi = np.array([[0.7, 0.3], [0.3, 0.7]], dtype=np.float64)
    v_hi = np.array([[0.9], [0.9]], dtype=np.float64)
    props_hi = np.array([0.95, 0.95], dtype=np.float64)
    with pytest.raises(ValueError, match="Hawkins-Simon"):
        _solve_mrio_dense(ts_ok, a_ok, comm_hi, v_hi, props_hi, pce, y_b)
    with pytest.raises(ValueError, match="converge|Hawkins-Simon"):
        _solve_mrio_iterative(ts_ok, a_ok, comm_hi, v_hi, props_hi, pce, y_b, max_iter=40)

    # 3. Exact singular Type I block (rho(A_I) == 1.0)
    ts_sing = np.array([[[0.5], [0.5]], [[0.5], [0.5]]], dtype=np.float64)
    a_sing = np.array([[1.0]], dtype=np.float64)
    with pytest.raises(ValueError, match="singular|Hawkins-Simon"):
        _solve_mrio_dense(ts_sing, a_sing, comm, v_mat, props, pce, y_b)

    # 4. Non-finite shock / beta_scale rejection in solve_mrio_spillovers
    with pytest.raises(ValueError, match="finite"):
        solve_mrio_spillovers(object(), ["37183"], ["37063"], "541511", float("nan"))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Non-finite"):
        solve_mrio_spillovers(
            object(),  # type: ignore[arg-type]
            ["37183"],
            ["37063"],
            "541511",
            100.0,
            sector_shocks={"541511": float("inf")},
        )
    with pytest.raises(ValueError, match="beta_scale"):
        solve_mrio_spillovers(object(), ["37183"], ["37063"], "541511", 100.0, beta_scale=0.0)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 15. Gravity RoUS & Distance-Matrix Non-Finite / Non-Positive Guards
# ---------------------------------------------------------------------------


def test_gravity_rejects_nonfinite_rous_and_nonpositive_distances() -> None:
    """Both single-sector and batched gravity solvers must reject NaN/Inf RoUS & bad distances."""
    s = np.array([100.0, 50.0], dtype=np.float64)
    d = np.array([80.0, 70.0], dtype=np.float64)
    dist = np.array([[10.0, 30.0], [30.0, 10.0]], dtype=np.float64)

    for bad_rous in (float("nan"), float("inf"), -10.0):
        with pytest.raises(ValueError, match="rous_supply"):
            solve_doubly_constrained_gravity(s, d, dist, beta=1.2, rous_supply=bad_rous)
        with pytest.raises(ValueError, match="rous_demand"):
            solve_doubly_constrained_gravity(s, d, dist, beta=1.2, rous_demand=bad_rous)

    with pytest.raises(ValueError, match="rous_dist_km"):
        solve_doubly_constrained_gravity(s, d, dist, beta=1.2, rous_dist_km=0.0)
    with pytest.raises(ValueError, match="rous_internal_dist_km"):
        solve_doubly_constrained_gravity(s, d, dist, beta=1.2, rous_internal_dist_km=-5.0)

    # Batched state gravity must reject NaN/Inf RoUS marginals (never emit NaN RPCs)
    for bad_vec in (np.array([float("nan")]), np.array([float("inf")])):
        with pytest.raises(ValueError, match="finite"):
            compute_state_gravity_trade(
                ["37183", "37063"],
                s[:, None],
                d[:, None],
                dist,
                np.array([1.2]),
                bad_vec,
                np.array([1000.0]),
            )
    with pytest.raises(ValueError, match="beta_scale"):
        compute_state_gravity_trade(
            ["37183", "37063"],
            s[:, None],
            d[:, None],
            dist,
            np.array([1.2]),
            np.array([1000.0]),
            np.array([1000.0]),
            beta_scale=float("nan"),
        )

    # Distance matrix rejects non-positive circuity/min_internal_km and NaN coordinates
    geo_df = pd.DataFrame(
        [
            {"fips": "37183", "lat": 35.78, "lon": -78.64, "land_area_sqmi": 835.0},
            {"fips": "37063", "lat": float("nan"), "lon": -78.90, "land_area_sqmi": 286.0},
        ]
    )
    with pytest.raises(ValueError, match="circuity"):
        compute_distance_matrix(geo_df.iloc[:1], ["37183"], circuity=0.0)
    with pytest.raises(ValueError, match="min_internal_km"):
        compute_distance_matrix(geo_df.iloc[:1], ["37183"], min_internal_km=-1.0)
    with pytest.raises(ValueError, match="non-finite"):
        compute_distance_matrix(geo_df, ["37183", "37063"])


# ---------------------------------------------------------------------------
# 16. NL Parser Comma-Decimals, Compact Job Units & Unicode Minus
# ---------------------------------------------------------------------------


def test_nl_parser_handles_comma_decimals_compact_k_jobs_and_unicode_minus() -> None:
    """Verify exact parsing of comma-decimals, 10k/1.5k job suffixes, and U+2212 minus."""
    r1 = _parse_amount_and_type("$1,250.50 million biotech expansion in Durham")
    assert r1["shock_type"] == "output"
    assert r1["amount"] == pytest.approx(1_250_500_000.0)
    assert not r1["amount_defaulted"]

    r2 = _parse_amount_and_type("$1,250.5M biotech expansion in Durham")
    assert r2["amount"] == pytest.approx(1_250_500_000.0)

    r3 = _parse_amount_and_type("1,500.5M USD software contract in Wake")
    assert r3["amount"] == pytest.approx(1_500_500_000.0)

    r4 = _parse_amount_and_type("10k software jobs in Wake")
    assert r4["shock_type"] == "employment"
    assert r4["amount"] == pytest.approx(10_000.0)
    assert not r4["amount_defaulted"]

    r5 = _parse_amount_and_type("1.5k workers in Durham")
    assert r5["shock_type"] == "employment"
    assert r5["amount"] == pytest.approx(1_500.0)

    # Unicode minus (U+2212) and en-dash (U+2013) must parse as negative without cue words
    r6 = _parse_amount_and_type("\u2212500 software jobs in Wake")
    assert r6["shock_type"] == "employment"
    assert r6["sign"] == -1
    assert r6["amount"] == pytest.approx(-500.0)

    r7 = _parse_amount_and_type("\u2212$250M biotech in Durham")
    assert r7["shock_type"] == "output"
    assert r7["sign"] == -1
    assert r7["amount"] == pytest.approx(-250_000_000.0)

    # Ensure word starting with 'm' ('manufacturing') is NOT misread as millions
    r8 = _parse_amount_and_type("500 manufacturing jobs in Wake")
    assert r8["shock_type"] == "employment"
    assert r8["amount"] == pytest.approx(500.0)


# ---------------------------------------------------------------------------
# 17. ShockRequest <-> CrowdingOutConfig Unemployment Contract Alignment
# ---------------------------------------------------------------------------


def test_shock_request_and_crowding_out_unemployment_contract_alignment() -> None:
    """Every unemployment_rate accepted by ShockRequest must be accepted by CrowdingOutConfig."""
    for invalid_u in (0.0, 0.004, 0.36, 0.45, float("nan"), float("inf")):
        with pytest.raises(ValidationError):
            ShockRequest(
                fips=["37183"],
                sector_code="541511",
                amount=100_000_000.0,
                apply_crowding_out=True,
                unemployment_rate=invalid_u,
            )

    model = _make_synthetic_regional_model(state_abbr="NC", fips="37183")

    class _MiniReg:
        def build_regional_io(self, *args, **kwargs):
            return model

    engine = RegionalSAMEngine(
        regionalizer=_MiniReg(),  # type: ignore[arg-type]
        env_satellite=object(),  # type: ignore[arg-type]
    )
    # Boundary endpoints [0.005, 0.35] must both solve cleanly end-to-end
    res_tight = engine.solve_shock(
        ShockRequest(
            fips=["37183"],
            sector_code="541511",
            amount=100_000_000.0,
            include_environment=False,
            include_paths=False,
            apply_crowding_out=True,
            unemployment_rate=0.005,
        )
    )
    res_slack = engine.solve_shock(
        ShockRequest(
            fips=["37183"],
            sector_code="541511",
            amount=100_000_000.0,
            include_environment=False,
            include_paths=False,
            apply_crowding_out=True,
            unemployment_rate=0.35,
        )
    )
    assert res_tight.supply_constrained is not None
    assert res_slack.supply_constrained is not None
    assert (
        res_tight.supply_constrained["crowding_out_factor_phi"]
        > res_slack.supply_constrained["crowding_out_factor_phi"]
    )


# ---------------------------------------------------------------------------
# 18. Lifecycle Validation Guard (No Mutation Bypass) & Gap-Year Accounting
# ---------------------------------------------------------------------------


def test_lifecycle_rejects_invalid_override_mutations_and_handles_gap_years() -> None:
    """OpenSAM.lifecycle and run_lifecycle_scenario must block invalid overrides & handle gaps."""
    model = _make_synthetic_regional_model(state_abbr="NC", fips="37183")
    system = build_closed_sam_system(model)
    facade = _InMemorySAMFacade(system)
    sdk = OpenSAM(engine=facade)  # type: ignore[arg-type]

    gap_req = LifecycleRequest(
        name="Gap-Year Test Project",
        fips=["37183"],
        discount_rate=0.04,
        include_supply_constraint=True,
        include_environment=False,
        phases=[
            LifecyclePhase(
                name="Year 1 CapEx",
                phase_type="capex",
                start_year=1,
                end_year=1,
                shocks=[LifecycleSectorShock(sector_code="233240", amount=50_000_000.0)],
            ),
            LifecyclePhase(
                name="Years 3-4 OpEx",
                phase_type="opex",
                start_year=3,
                end_year=4,
                shocks=[LifecycleSectorShock(sector_code="541511", amount=25_000_000.0)],
            ),
        ],
    )

    # SDK overrides must validate discount_rate and unemployment_rate (no silent mutation bypass)
    for bad_dr in (-1.0, -0.05, 0.30, float("nan"), float("inf")):
        with pytest.raises((ValidationError, ValueError)):
            sdk.lifecycle(gap_req, discount_rate=bad_dr)
    for bad_u in (0.0, 0.001, 0.50, float("nan")):
        with pytest.raises((ValidationError, ValueError)):
            sdk.lifecycle(gap_req, unemployment_rate=bad_u)

    # Even direct model_copy(update=...) passed into run_lifecycle_scenario must be rejected
    bypassed = gap_req.model_copy(update={"discount_rate": -1.0})
    with pytest.raises(ValidationError):
        run_lifecycle_scenario(bypassed, engine=facade)  # type: ignore[arg-type]

    # Valid gap-year run: Year 2 has 0 activity, exact NPV and job-year identities hold
    res = sdk.lifecycle(gap_req, discount_rate=0.05, unemployment_rate=0.038)
    assert res.horizon_years == 4
    assert len(res.yearly) == 4
    assert res.yearly[1].year == 2
    assert res.yearly[1].active_phases == []
    assert res.yearly[1].total.output == 0.0
    assert res.yearly[1].temporary_jobs == 0.0
    assert res.yearly[1].permanent_jobs == 0.0
    assert res.npv_output == pytest.approx(sum(y.discounted_output for y in res.yearly), rel=1e-12)
    assert res.cumulative_job_years == pytest.approx(
        sum(y.total.employment for y in res.yearly), rel=1e-12
    )
    assert res.steady_state_permanent_jobs == pytest.approx(
        0.5 * (res.yearly[2].permanent_jobs + res.yearly[3].permanent_jobs), rel=1e-12
    )


# ---------------------------------------------------------------------------
# 19. Ghosh Forward Edge Cases, Finite Solver Guards & Non-Positive top_n
# ---------------------------------------------------------------------------


def test_ghosh_forward_and_solvers_guard_nan_inf_and_negative_top_n() -> None:
    """Verify NaN/Inf rejection, singular Ghosh closed-loop fallback, and top_n <= 0 safety."""
    model = _make_synthetic_regional_model(state_abbr="NC", fips="37183")
    system = build_closed_sam_system(model)
    facade = _InMemorySAMFacade(system)

    # _resolve_direct_output_usd rejects NaN/Inf (previously slipped past <= 0.0)
    for bad_amt in (0.0, -5.0, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            _resolve_direct_output_usd(model, 0, "output", bad_amt)

    # extract_supply_chain_paths rejects non-finite shock and handles top_k <= 0
    with pytest.raises(ValueError, match="finite"):
        extract_supply_chain_paths(
            model.A_reg, 0, float("nan"), model.codes, model.sector_names, L_type_i=model.L_type_i
        )
    assert (
        extract_supply_chain_paths(
            model.A_reg, 0, 1e6, model.codes, model.sector_names, L_type_i=model.L_type_i, top_k=-2
        )
        == []
    )

    # _spectral_radius_nonneg rejects non-square and non-finite inputs
    with pytest.raises(ValueError, match="square"):
        _spectral_radius_nonneg(np.ones((2, 3)))
    with pytest.raises(ValueError, match="finite"):
        _spectral_radius_nonneg(np.array([[0.1, float("nan")], [0.2, 0.1]]))

    # LQ helpers reject non-finite totals and SLQ vectors
    slq_ok = np.array([1.0, 0.5], dtype=np.float64)
    with pytest.raises(ValueError, match="finite"):
        compute_rpc_from_lq("flq", np.array([1.0, float("nan")]), slq_ok, slq_ok, 100.0, 1000.0)
    with pytest.raises(ValueError, match="finite"):
        compute_flq_matrix(slq_ok, float("inf"), 1000.0)

    # Ghosh forward linkage handles exact closed loop in R and rejects NaN inputs
    output_loop = np.array([100.0, 10.0, 10.0], dtype=np.float64)
    z_loop = np.array([[0.0, 1.0, 0.0], [0.0, 0.0, 20.0], [0.0, 20.0, 0.0]], dtype=np.float64)
    fl_loop = _compute_ghosh_forward_linkage(
        z_loop / output_loop[None, :], output_loop, np.array([0]), np.array([1, 2])
    )
    assert fl_loop == pytest.approx(1.0, abs=1e-12)
    with pytest.raises(ValueError, match="finite"):
        _compute_ghosh_forward_linkage(
            np.array([[0.0, float("nan")], [0.0, 0.0]]),
            np.array([100.0, 100.0]),
            np.array([0]),
            np.array([1]),
        )

    # Negative top_n in compute_contribution_from_sam returns empty list, never N-1 items
    contrib_neg = compute_contribution_from_sam(
        system, ["325412"], engine=facade, include_environment=False, top_n=-1  # type: ignore[arg-type]
    )
    assert contrib_neg.top_supported_sectors == []


# ---------------------------------------------------------------------------
# 20. CLI Adversarial Input Hygiene (Clean Exit Codes, Zero Tracebacks)
# ---------------------------------------------------------------------------


def test_cli_adversarial_errors_exit_cleanly_without_tracebacks() -> None:
    """Invalid CLI flags must produce clean exit code 2 errors, not raw Python tracebacks."""
    cli_runner = CliRunner()
    cases = [
        ["shock", "--fips", "37183", "--sector", "541511", "--output", "1000", "--unemployment", "0.45"],
        ["shock", "--fips", "37183", "--sector", "541511", "--output", "1000", "--flq-delta", "1.5"],
        ["shock", "--fips", "37183", "--sector", "541511", "--output", "1000", "--mc-draws", "5"],
        ["shock", "--fips", "37183", "--sector", "541511", "--output", "nan"],
        ["lifecycle", "--preset", "ai_datacenter_10yr", "--discount-rate", "-0.5"],
        ["lifecycle", "--preset", "ai_datacenter_10yr", "--unemployment", "0.50"],
        ["sectors", "--limit", "-1"],
        ["counties", "--limit", "0"],
        ["build", "--state", "ZZ"],
    ]
    for argv in cases:
        res = cli_runner.invoke(cli_app, argv)
        assert res.exit_code == 2, f"Expected exit_code=2 for {argv}, got {res.exit_code}: {res.output}"
        assert res.exception is None or isinstance(res.exception, SystemExit)
        assert "Traceback" not in res.output


# ---------------------------------------------------------------------------
# 21. MCP Invalid Numeric Overrides & Strict JSON-RPC 2.0 Error Handling
# ---------------------------------------------------------------------------


def test_mcp_lifecycle_and_contribution_reject_invalid_numeric_overrides() -> None:
    """MCP tools must reject invalid discount_rate/unemployment_rate/flq_delta cleanly."""
    bad_calls = [
        (
            "run_lifecycle_scenario",
            {"preset_id": "ai_datacenter_10yr", "discount_rate": -0.5},
        ),
        (
            "run_lifecycle_scenario",
            {"preset_id": "ai_datacenter_10yr", "unemployment_rate": 0.60},
        ),
        (
            "run_lifecycle_scenario",
            {"preset_id": "ai_datacenter_10yr", "discount_rate": float("nan")},
        ),
        (
            "run_industry_contribution",
            {"fips": ["37063"], "sector_codes": ["325412"], "flq_delta": 1.5},
        ),
        (
            "run_industry_contribution",
            {"fips": ["37063"], "sector_codes": ["325412"], "flq_delta": float("nan")},
        ),
        (
            "run_economic_impact",
            {
                "fips": ["37183"],
                "sector_code": "541511",
                "amount": 100_000_000.0,
                "apply_crowding_out": True,
                "unemployment_rate": 0.40,
            },
        ),
    ]
    for idx, (tool_name, tool_args) in enumerate(bad_calls, start=1):
        resp = handle_jsonrpc_message(
            {
                "jsonrpc": "2.0",
                "id": idx,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": tool_args},
            }
        )
        assert resp is not None
        assert "result" in resp, f"Expected structured tool error for {tool_name}: {resp}"
        assert resp["result"]["isError"] is True
        assert resp["result"]["structuredContent"]["tool"] == tool_name


# ---------------------------------------------------------------------------
# 22. Sequence Inputs & Non-Finite/Negative Guards in SLQ/FLQ/AFLQ
# ---------------------------------------------------------------------------


def test_lq_sequence_inputs_and_slq_nonfinite_negative_guards() -> None:
    """compute_rpc_from_lq and compute_slq_vector must handle list inputs and reject NaN/shape errors."""
    slq_list = [1.5, 0.4, 0.0]
    supply_list = [120.0, 40.0, 0.0]
    demand_list = [100.0, 100.0, 50.0]

    for method in ("slq", "flq", "aflq"):
        rpc_from_lists = compute_rpc_from_lq(
            method,  # type: ignore[arg-type]
            slq_list,  # type: ignore[arg-type]
            supply_list,  # type: ignore[arg-type]
            demand_list,  # type: ignore[arg-type]
            500_000.0,
            160_000_000.0,
        )
        rpc_from_arrays = compute_rpc_from_lq(
            method,  # type: ignore[arg-type]
            np.array(slq_list),
            np.array(supply_list),
            np.array(demand_list),
            500_000.0,
            160_000_000.0,
        )
        assert np.allclose(rpc_from_lists, rpc_from_arrays, atol=1e-12)
        assert np.all((rpc_from_lists >= 0.0) & (rpc_from_lists <= 1.0))

    with pytest.raises(ValueError, match="identical shapes"):
        compute_rpc_from_lq("flq", [1.0, 0.5], [10.0], [10.0, 10.0], 100.0, 1000.0)  # type: ignore[arg-type]

    # compute_slq_vector clamps negative inputs and rejects NaN / mismatched shapes
    slq_clamped = compute_slq_vector(
        np.array([-5.0, 100.0]),
        np.array([0.0, 1000.0]),
        np.array([10.0, 1000.0]),
        np.array([100.0, 10000.0]),
    )
    assert slq_clamped[0] == 0.0
    assert slq_clamped[1] > 1.0

    with pytest.raises(ValueError, match="finite"):
        compute_slq_vector(
            np.array([float("nan"), 10.0]),
            np.array([10.0, 10.0]),
            np.array([10.0, 10.0]),
            np.array([10.0, 10.0]),
        )
    with pytest.raises(ValueError, match="identical shapes"):
        compute_slq_vector(
            np.array([10.0]),
            np.array([10.0, 10.0]),
            np.array([10.0, 10.0]),
            np.array([10.0, 10.0]),
        )


# ---------------------------------------------------------------------------
# 23. Monte Carlo UQ & RPC Grid Interpolation Finite/Bounds Guards
# ---------------------------------------------------------------------------


def test_monte_carlo_uq_and_interp_reject_nonfinite_and_out_of_range() -> None:
    """_interp_rpc_grid and run_monte_carlo_uq must reject NaN, Inf, and out-of-range indices."""
    grid_b = np.array([0.85, 1.0, 1.15])
    grid_r = np.array([[0.2, 0.4], [0.5, 0.6], [0.8, 0.8]])
    with pytest.raises(ValueError, match="finite"):
        _interp_rpc_grid(float("nan"), grid_b, grid_r)
    with pytest.raises(ValueError, match="finite"):
        _interp_rpc_grid(float("inf"), grid_b, grid_r)

    model = _make_synthetic_regional_model(state_abbr="NC", fips="37183")
    hh = compute_9bracket_household_closure(model)
    dummy_reg = object()

    with pytest.raises(ValueError, match="direct_output_usd"):
        run_monte_carlo_uq(
            dummy_reg,  # type: ignore[arg-type]
            model,
            direct_idx=0,
            direct_output_usd=float("nan"),
            eff_consumption_row=hh.eff_consumption_row,
        )
    with pytest.raises(ValueError, match="direct_idx"):
        run_monte_carlo_uq(
            dummy_reg,  # type: ignore[arg-type]
            model,
            direct_idx=99,
            direct_output_usd=1e6,
            eff_consumption_row=hh.eff_consumption_row,
        )
    bad_eff = hh.eff_consumption_row.copy()
    bad_eff[0] = float("inf")
    with pytest.raises(ValueError, match="eff_consumption_row"):
        run_monte_carlo_uq(
            dummy_reg,  # type: ignore[arg-type]
            model,
            direct_idx=0,
            direct_output_usd=1e6,
            eff_consumption_row=bad_eff,
        )


# ---------------------------------------------------------------------------
# 24. SAM Closure, Cache & CGE-Lite Finite & Blank-FIPS Guards
# ---------------------------------------------------------------------------


def test_sam_closure_cache_and_cge_lite_reject_nonfinite_and_blank_fips() -> None:
    """Closed SAM, cache lookup, and CGE-Lite must reject NaN rates, bad FIPS, and NaN employment."""
    base = _make_synthetic_regional_model(state_abbr="NC", fips="37183")

    with pytest.raises(ValueError, match="effective_social_ins_rate"):
        compute_9bracket_household_closure(
            dataclasses.replace(base, effective_social_ins_rate=float("nan"))
        )
    with pytest.raises(ValueError, match="commuting_retention_rate"):
        compute_9bracket_household_closure(
            dataclasses.replace(base, commuting_retention_rate=float("nan"))
        )
    with pytest.raises(ValueError, match="commuting_retention_rate"):
        compute_9bracket_household_closure(dataclasses.replace(base, commuting_retention_rate=1.5))

    engine = RegionalSAMEngine(regionalizer=object(), env_satellite=object())  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Invalid county/state FIPS"):
        engine.get_closed_sam([""])
    with pytest.raises(ValueError, match="Invalid county/state FIPS"):
        engine.get_closed_sam(["37abc"])
    with pytest.raises(ValueError, match="flq_delta"):
        engine.get_closed_sam(["37183"], flq_delta=float("nan"))
    with pytest.raises(ValueError, match="beta_scale"):
        engine.get_closed_sam(["37183"], beta_scale=float("nan"))

    base_fiscal = estimate_fiscal_impact(50e6, 100e6, 5e6, 150e6, state_abbr="NC")
    bad_emp = base.employment.copy()
    bad_emp[0] = float("nan")
    with pytest.raises(ValueError, match="employment"):
        _compute_supply_constraint_core(
            ImpactBreakdown(output=1e8, employment=500.0, labor_income=5e7, value_added=7e7),
            base_fiscal,
            dataclasses.replace(base, employment=bad_emp),
            CrowdingOutConfig(),
        )
    with pytest.raises(ValueError, match="unconstrained.output"):
        _compute_supply_constraint_core(
            ImpactBreakdown(output=float("nan"), employment=500.0, labor_income=5e7, value_added=7e7),
            base_fiscal,
            base,
            CrowdingOutConfig(),
        )


# ---------------------------------------------------------------------------
# 25. NL Parser Post-Dollar Sign, Ampersand Job Modifiers & Margin Stripping
# ---------------------------------------------------------------------------


def test_nl_parser_post_dollar_sign_and_ampersand_jobs_and_margins_strip(tmp_path) -> None:
    """Verify '$-250M', '500 R&D workers', margin whitespace stripping, and NaN cell handling."""
    r_post = _parse_amount_and_type("$-250M biotech contraction in Durham")
    assert r_post["shock_type"] == "output"
    assert r_post["sign"] == -1
    assert r_post["amount"] == pytest.approx(-250_000_000.0)
    assert not r_post["amount_defaulted"]

    r_rd = _parse_amount_and_type("Add 500 R&D workers in Wake County")
    assert r_rd["shock_type"] == "employment"
    assert r_rd["sign"] == 1
    assert r_rd["amount"] == pytest.approx(500.0)
    assert not r_rd["amount_defaulted"]

    assert _to_float(float("nan")) == 0.0
    assert _to_float(float("inf")) == 0.0

    # Whitespace-padded sector code resolves cleanly in get_margin_split
    pq_path = tmp_path / "margins_strip.parquet"
    df = pd.DataFrame(
        [
            {
                "code": "541511",
                "name": "Custom computer programming services",
                "sector_group": "Professional and Technical Services",
                "is_margined_commodity": False,
                "default_channel": "unmargined",
                "producer_share": 1.0,
                "total_margin_share": 0.0,
                "wholesale_share": 0.0,
                "retail_share": 0.0,
                "rail_share": 0.0,
                "truck_share": 0.0,
                "water_share": 0.0,
                "air_share": 0.0,
                "pipeline_share": 0.0,
                "wholesale_sector_code": "",
                "retail_sector_code": "",
                "has_pce_margin": False,
                "pce_producer_share": 1.0,
                "pce_total_margin_share": 0.0,
                "pce_wholesale_share": 0.0,
                "pce_retail_share": 0.0,
                "pce_rail_share": 0.0,
                "pce_truck_share": 0.0,
                "pce_water_share": 0.0,
                "pce_air_share": 0.0,
                "pce_pipeline_share": 0.0,
                "has_equipment_margin": False,
                "eq_producer_share": 1.0,
                "eq_total_margin_share": 0.0,
                "eq_wholesale_share": 0.0,
                "eq_retail_share": 0.0,
                "eq_rail_share": 0.0,
                "eq_truck_share": 0.0,
                "eq_water_share": 0.0,
                "eq_air_share": 0.0,
                "eq_pipeline_share": 0.0,
            }
        ]
    )
    con = duckdb.connect()
    try:
        con.register("df", df)
        con.execute(f"COPY df TO '{pq_path}' (FORMAT PARQUET)")
    finally:
        con.close()
    clear_margins_cache()

    split = get_margin_split("  541511  ", parquet_path=pq_path)
    assert split.code == "541511"
    assert split.producer_share == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# 26. MCP & REST Strict FIPS Array / Blank-FIPS / RPC-Override Validation
# ---------------------------------------------------------------------------


def test_mcp_and_rest_reject_string_fips_blank_fips_and_bad_rpc_override() -> None:
    """MCP and FastAPI must never split a string FIPS into chars or coerce '' into '00000'."""
    mcp_bad_calls = [
        ("compare_rpc_methods", {"fips": "37183", "sector_code": "541511"}),
        ("run_composite_scenario", {"preset_id": "ai_datacenter_opex", "fips_override": "37183"}),
        (
            "run_composite_scenario",
            {"preset_id": "ai_datacenter_opex", "rpc_method_override": "bogus_rpc"},
        ),
        ("run_industry_contribution", {"fips": [""], "sector_codes": ["325412"]}),
        ("run_lifecycle_scenario", {"preset_id": "ai_datacenter_10yr", "fips": "37183"}),
        ("get_county_audit", {"fips": ""}),
    ]
    for idx, (tool_name, tool_args) in enumerate(mcp_bad_calls, start=101):
        resp = handle_jsonrpc_message(
            {
                "jsonrpc": "2.0",
                "id": idx,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": tool_args},
            },
            solver_fn=lambda req, _tn=tool_name: pytest.fail(
                f"Solver should not run for invalid {_tn}"
            ),
        )
        assert resp is not None
        assert resp["result"]["isError"] is True
        assert resp["result"]["structuredContent"]["tool"] == tool_name

    api_client = TestClient(fastapi_app)
    r_contrib = api_client.post(
        "/api/v1/contribution",
        json={"fips": [""], "sector_codes": ["325412"]},
    )
    assert r_contrib.status_code == 400
    assert "Invalid 5-digit FIPS" in r_contrib.json()["detail"]

    r_lc = api_client.post(
        "/api/v1/lifecycle",
        json={"preset_id": "ai_datacenter_10yr", "fips": ["  "]},
    )
    assert r_lc.status_code == 400
    assert "Invalid 5-digit FIPS" in r_lc.json()["detail"]

    r_scen = api_client.post(
        "/api/v1/scenarios/ai_datacenter_opex",
        json={"fips": ["abc"]},
    )
    assert r_scen.status_code == 400
    assert "Invalid 5-digit FIPS" in r_scen.json()["detail"]

    r_audit = api_client.get("/api/v1/audit/notafips")
    assert r_audit.status_code == 404
