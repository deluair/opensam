"""Self-contained offline mathematical, engine, API, MCP, SDK, and CLI unit tests.

Runs unconditionally on every clean checkout (zero network calls, zero external
federal parquet/NPZ dependencies) while exercising real OpenSAM production code:
  1. 9-bracket closed SAM closure & Hawkins-Simon stability (`engine/sam.py`)
  2. Exact HEM / Modified-SAM industry contribution & Schur equivalence (`engine/contribution.py`)
  3. CGE-Lite supply-constrained crowding-out & monotonicity (`engine/dynamic.py`)
  4. Multi-year project lifecycle NPV & temporary/permanent job split (`engine/dynamic.py`)
  5. Coupled MRIO dense vs iterative exact equivalence (`engine/mrio.py`)
  6. Defourny-Thorbecke SPA Jacobi-minor exactness (`engine/decomposition.py`)
  7. BEA purchaser-to-producer margining conservation (`engine/margins.py`)
  8. US EPA USEEIO v1.3.0 carbon satellite & zero double-counting (`engine/environment.py`)
  9. Regionalization SLQ/FLQ/AFLQ & spectral radius helpers (`engine/regionalize.py`)
 10. Validation Gate 3 & Markdown renderer (`validation/benchmark.py`)
 11. FastAPI REST contracts, error handling & graceful uninitialized health (`api/server.py`)
 12. MCP 2024-11-05 10-tool registry, JSON-RPC errors & stdio transport (`ai/mcp_server.py`)
 13. Python SDK normalization & Typer CLI v0.2.0 commands (`client.py`, `cli.py`)
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from opensam import __version__
from opensam.ai.mcp_server import MCP_TOOLS, handle_jsonrpc_message, run_stdio_server
from opensam.ai.scenarios import SectorShockLeg
from opensam.api.server import app as fastapi_app
from opensam.cli import app as cli_app
from opensam.client import _normalize_fips, _normalize_sectors, _resolve_shock_magnitude
from opensam.engine.contribution import compute_contribution_from_sam
from opensam.engine.decomposition import (
    _interp_rpc_grid,
    extract_supply_chain_paths,
    region_suppression_share,
)
from opensam.engine.dynamic import (
    CrowdingOutConfig,
    LifecyclePhase,
    LifecycleRequest,
    LifecycleSectorShock,
    _compute_supply_constraint_core,
    run_lifecycle_scenario,
)
from opensam.engine.environment import (
    BEA_GDP_DEFLATOR_2025_VS_2022,
    EnvironmentSatellite,
    build_epa_ghg_bea402_table,
)
from opensam.engine.fiscal import estimate_fiscal_impact
from opensam.engine.margins import (
    MarginSplit,
    _allocate_margin_shares,
    _retail_sector_for_commodity,
    _wholesale_sector_for_commodity,
    clear_margins_cache,
    get_margin_split,
    unmargin_into_legs,
    unmargin_purchaser_shock,
)
from opensam.engine.mrio import (
    _align_commuting_matrix,
    _solve_mrio_dense,
    _solve_mrio_iterative,
)
from opensam.engine.regionalize import (
    HOUSEHOLD_BRACKET_COLS,
    RegionalModelData,
    _expand_naics_range,
    _normalize_state_key,
    _spectral_radius_nonneg,
    compute_rpc_from_lq,
    compute_slq_vector,
)
from opensam.engine.sam import (
    ACS_BRACKET_LABELS,
    BRACKET_DISPOSABLE_MPC,
    ClosedSAMSystem,
    build_closed_sam_system,
    compute_9bracket_household_closure,
)
from opensam.schemas import ImpactBreakdown
from opensam.validation.benchmark import (
    CheckResult,
    ValidationReport,
    render_validation_markdown,
    run_gate3_multipliers_and_axioms,
)

from .test_us_fetcher import _stub_regional_solver

client = TestClient(fastapi_app)
runner = CliRunner()


# ---------------------------------------------------------------------------
# Deterministic Small-Scale Synthetic RegionalModelData Factory (5 Sectors)
# ---------------------------------------------------------------------------


def _make_synthetic_regional_model(
    *,
    state_abbr: str = "NC",
    fips: str = "37183",
    commuting_retention: float = 0.52,
) -> RegionalModelData:
    """Construct a valid 5-sector RegionalModelData satisfying Hawkins-Simon & accounting rules."""
    codes = ["325412", "541511", "233240", "221100", "722110"]
    names = [
        "Pharmaceutical preparation manufacturing",
        "Custom computer programming services",
        "Power and communication structures",
        "Electric power generation, transmission, and distribution",
        "Full-service restaurants",
    ]
    groups = [
        "Nondurable Goods Manufacturing",
        "Professional and Technical Services",
        "Construction",
        "Utilities",
        "Accommodation and Food Services",
    ]
    a_dom = np.array(
        [
            [0.14, 0.01, 0.02, 0.01, 0.02],
            [0.06, 0.12, 0.05, 0.04, 0.03],
            [0.02, 0.02, 0.04, 0.05, 0.02],
            [0.05, 0.04, 0.04, 0.10, 0.05],
            [0.01, 0.03, 0.02, 0.01, 0.06],
        ],
        dtype=np.float64,
    )
    rpc = np.array([0.45, 0.60, 0.85, 0.80, 0.75], dtype=np.float64)
    a_reg = rpc[:, None] * a_dom
    n = len(codes)
    l_type_i = np.linalg.solve(np.eye(n) - a_reg, np.eye(n))

    output = np.array([4.0e9, 6.0e9, 2.5e9, 1.8e9, 1.5e9], dtype=np.float64)
    va_per_out = np.array([0.52, 0.72, 0.48, 0.58, 0.55], dtype=np.float64)
    li_per_out = np.array([0.22, 0.54, 0.36, 0.24, 0.38], dtype=np.float64)
    topi_per_out = np.array([0.03, 0.02, 0.02, 0.06, 0.05], dtype=np.float64)
    jpm = np.array([1.2, 4.8, 5.5, 1.1, 14.0], dtype=np.float64)

    value_added = output * va_per_out
    labor_income = output * li_per_out
    employment = (output / 1e6) * jpm
    pce_shares = np.array([0.12, 0.10, 0.03, 0.25, 0.50], dtype=np.float64)

    hh_counts = np.array(
        [15_000, 22_000, 18_000, 20_000, 45_000, 42_000, 60_000, 38_000, 50_000],
        dtype=np.float64,
    )
    hh_shares = hh_counts / hh_counts.sum()
    midpoints = np.array(
        [9_000, 22_500, 35_000, 45_000, 62_500, 87_500, 125_000, 175_000, 320_000],
        dtype=np.float64,
    )
    hh_inc = hh_counts * midpoints
    agg_hh_inc = float(hh_inc.sum())

    sectors_df = pd.DataFrame(
        {
            "code": codes,
            "name": names,
            "summary_code": ["325", "5415", "23", "22", "722"],
            "sector_group": groups,
            "employment": employment,
            "labor_income_usd": labor_income,
            "output_usd": output,
            "value_added_usd": value_added,
            "rpc": rpc,
        }
    )

    return RegionalModelData(
        fips_list=[fips],
        constituent_fips=[fips],
        region_name=f"Synthetic County, {state_abbr}",
        state_abbr=state_abbr,
        rpc_method="gravity",
        flq_delta=0.25,
        beta_scale=1.0,
        codes=codes,
        sector_names=names,
        sector_groups=groups,
        sectors_df=sectors_df,
        rpc=rpc,
        A_dom_nat=a_dom,
        A_reg=a_reg,
        L_type_i=l_type_i,
        spectral_radius=_spectral_radius_nonneg(a_reg),
        output=output,
        value_added=value_added,
        labor_income=labor_income,
        employment=employment,
        gross_demand=output * 1.15,
        jobs_per_million_output=jpm,
        jobs_per_dollar_output=jpm / 1e6,
        labor_income_per_output=li_per_out,
        va_per_output=va_per_out,
        topi_per_output=topi_per_out,
        pce_shares=pce_shares,
        regional_pce_vector=rpc * pce_shares,
        gdp_usd=float(value_added.sum()),
        personal_income_usd=float(labor_income.sum() * 1.25),
        population=800_000.0,
        earnings_place_of_work_usd=float(labor_income.sum()),
        effective_social_ins_rate=0.114,
        commuting_retention_rate=commuting_retention,
        household_bracket_names=list(HOUSEHOLD_BRACKET_COLS),
        household_bracket_counts=hh_counts,
        household_bracket_shares=hh_shares,
        household_income_shares=hh_inc / agg_hh_inc,
        median_household_income=96_000.0,
        total_households=float(hh_counts.sum()),
        agg_household_income_usd=agg_hh_inc,
        data_vintages={"synthetic_test": "in-memory 5-sector unit fixture"},
    )


class _InMemorySAMFacade:
    """Minimal facade matching the subset of RegionalSAMEngine used by contribution/lifecycle."""

    def __init__(self, system: ClosedSAMSystem, env_satellite: EnvironmentSatellite | None = None):
        self._system = system
        self.env_satellite = env_satellite

    def get_closed_sam(
        self,
        fips_list: list[str],
        *,
        rpc_method: str = "gravity",
        flq_delta: float = 0.25,
        beta_scale: float = 1.0,
    ) -> ClosedSAMSystem:
        return self._system


# ---------------------------------------------------------------------------
# 1. 9-Bracket Closed SAM System & Household Closure
# ---------------------------------------------------------------------------


def test_9bracket_closure_and_closed_sam_identities() -> None:
    model = _make_synthetic_regional_model(state_abbr="NC", commuting_retention=0.55)
    hh = compute_9bracket_household_closure(model)

    assert hh.bracket_labels == ACS_BRACKET_LABELS
    assert len(hh.income_weights) == 9
    assert np.isclose(hh.household_shares.sum(), 1.0, atol=1e-12)
    assert np.isclose(hh.income_weights.sum(), 1.0, atol=1e-12)
    assert np.all(np.diff(hh.disposable_mpc) < 0.0)
    assert np.allclose(hh.disposable_mpc, BRACKET_DISPOSABLE_MPC)

    # Zero-IIT state (TX) yields strictly higher disposable share than positive-IIT state (CA)
    hh_tx = compute_9bracket_household_closure(_make_synthetic_regional_model(state_abbr="TX"))
    hh_ca = compute_9bracket_household_closure(_make_synthetic_regional_model(state_abbr="CA"))
    assert np.all(hh_tx.disposable_shares > hh_ca.disposable_shares)
    assert hh_tx.weighted_gross_pce_propensity > hh_ca.weighted_gross_pce_propensity

    system = build_closed_sam_system(model)
    dim = len(model.codes) + 9
    assert system.A_sam.shape == (dim, dim)
    assert system.M_sam.shape == (dim, dim)
    assert 0.0 < system.spectral_radius_sam < 1.0

    # Exact matrix inverse identity (I - A_SAM) @ M_SAM == I
    eye = np.eye(dim)
    assert np.max(np.abs((eye - system.A_sam) @ system.M_sam - eye)) < 1e-12

    # Closed Type SAM multipliers strictly exceed open Type I multipliers
    n = len(model.codes)
    type_i_mults = model.L_type_i.sum(axis=0)
    type_sam_mults = system.M_sam[:n, :n].sum(axis=0)
    assert np.all(type_sam_mults > type_i_mults)
    assert np.all(type_i_mults >= 1.0)


# ---------------------------------------------------------------------------
# 2. Exact HEM Industry Contribution & Schur-Complement Equivalence
# ---------------------------------------------------------------------------


def test_hem_contribution_zero_double_counting_and_schur_equivalence() -> None:
    model = _make_synthetic_regional_model(state_abbr="NC")
    system = build_closed_sam_system(model)
    facade = _InMemorySAMFacade(system)
    n = len(model.codes)

    # Single-sector extraction: exact Schur-complement equivalence M_SAM @ [x_k / M_kk * e_k; 0]
    res_single = compute_contribution_from_sam(
        system,
        ["325412"],
        engine=facade,  # type: ignore[arg-type]
        include_environment=False,
    )
    k = model.sector_index("325412")
    assert np.isclose(res_single.direct.output, model.output[k], rtol=1e-12)
    assert np.isclose(
        res_single.direct.output + res_single.indirect.output + res_single.induced.output,
        res_single.total.output,
        rtol=1e-12,
    )
    y_tilde = model.output[k] / system.M_sam[k, k]
    schur_total = float((system.M_sam[:n, k] * y_tilde).sum())
    assert np.isclose(res_single.total.output, schur_total, rtol=1e-10)
    assert res_single.total.output < res_single.naive_total_output_usd
    assert res_single.naive_overcount_pct > 0.0
    assert 0.0 < res_single.share_of_region_gdp_pct < 100.0
    assert res_single.forward_linkage_usd >= 0.0
    assert all(s.code != "325412" for s in res_single.top_supported_sectors)

    # Multi-sector cluster extraction removes cross-sector double-counting
    cluster = ["325412", "541511"]
    res_cluster = compute_contribution_from_sam(
        system,
        cluster,
        engine=facade,  # type: ignore[arg-type]
        include_environment=False,
    )
    res_sw = compute_contribution_from_sam(
        system,
        ["541511"],
        engine=facade,  # type: ignore[arg-type]
        include_environment=False,
    )
    assert np.isclose(
        res_cluster.direct.output,
        res_single.direct.output + res_sw.direct.output,
        rtol=1e-12,
    )
    assert res_cluster.total.output < res_single.total.output + res_sw.total.output
    assert all(s.code not in set(cluster) for s in res_cluster.top_supported_sectors)

    with pytest.raises(ValueError, match="at least one"):
        compute_contribution_from_sam(system, [], engine=facade, include_environment=False)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 3. CGE-Lite Crowding-Out & Multi-Year Lifecycle NPV
# ---------------------------------------------------------------------------


def test_cge_lite_crowding_out_monotonicity_and_identities() -> None:
    model = _make_synthetic_regional_model(state_abbr="TX")
    unconstrained = ImpactBreakdown(
        output=300_000_000.0,
        employment=1_500.0,
        labor_income=150_000_000.0,
        value_added=200_000_000.0,
    )
    base_fiscal = estimate_fiscal_impact(
        total_labor_income_usd=unconstrained.labor_income,
        total_va_usd=unconstrained.value_added,
        total_topi_usd=9_000_000.0,
        total_output_usd=unconstrained.output,
        state_abbr="TX",
        household_spending_usd=70_000_000.0,
    )

    slack = _compute_supply_constraint_core(
        unconstrained, base_fiscal, model, CrowdingOutConfig(unemployment_rate=0.095)
    )
    tight = _compute_supply_constraint_core(
        unconstrained, base_fiscal, model, CrowdingOutConfig(unemployment_rate=0.025)
    )
    zero_sigma = _compute_supply_constraint_core(
        unconstrained,
        base_fiscal,
        model,
        CrowdingOutConfig(unemployment_rate=0.025, wage_elasticity_sigma=0.0),
    )

    assert slack.labor_market_regime == "slack"
    assert tight.labor_market_regime in ("tight", "overheated")
    assert 0.0 <= slack.crowding_out_factor_phi < tight.crowding_out_factor_phi <= 0.65
    assert tight.constrained.employment < slack.constrained.employment < unconstrained.employment
    assert zero_sigma.crowding_out_factor_phi == 0.0
    assert zero_sigma.constrained.output == pytest.approx(unconstrained.output)

    for res in (slack, tight, zero_sigma):
        for field in ("output", "employment", "labor_income", "value_added"):
            assert getattr(res.constrained, field) + getattr(res.crowded_out, field) == pytest.approx(
                getattr(res.unconstrained, field), rel=1e-12
            )
        cf = res.constrained_fiscal
        assert cf.federal_total + cf.state_total + cf.local_total == pytest.approx(
            cf.grand_total, rel=1e-12
        )
        assert cf.state_income_tax == 0.0  # TX 0% IIT preserved


def test_lifecycle_npv_and_phase_validation() -> None:
    model = _make_synthetic_regional_model(state_abbr="TN")
    system = build_closed_sam_system(model)
    facade = _InMemorySAMFacade(system)

    req_disc = LifecycleRequest(
        name="Synthetic 5-Year Build + Ops",
        fips=["47093"],
        phases=[
            LifecyclePhase(
                name="CapEx Ramp",
                phase_type="capex",
                start_year=1,
                end_year=2,
                annual_weights=[0.4, 0.6],
                shocks=[LifecycleSectorShock(sector_code="233240", amount=100_000_000.0)],
            ),
            LifecyclePhase(
                name="OpEx Steady State",
                phase_type="opex",
                start_year=2,
                end_year=5,
                shocks=[
                    LifecycleSectorShock(sector_code="541511", amount=40_000_000.0),
                    LifecycleSectorShock(sector_code="221100", amount=10_000_000.0),
                ],
            ),
        ],
        discount_rate=0.035,
        include_supply_constraint=True,
        include_environment=False,
    )
    res = run_lifecycle_scenario(req_disc, engine=facade)  # type: ignore[arg-type]

    assert res.horizon_years == 5
    assert len(res.yearly) == 5
    # Direct output: (0.4 + 0.6) * $100M CapEx + 4 * $50M OpEx = $300M
    assert res.cumulative_direct_output == pytest.approx(300_000_000.0, rel=1e-10)
    # Year 1 pure CapEx, Year 2 overlap (both > 0), Years 3-5 pure OpEx
    assert res.yearly[0].temporary_jobs > 0.0 and res.yearly[0].permanent_jobs == 0.0
    assert res.yearly[1].temporary_jobs > 0.0 and res.yearly[1].permanent_jobs > 0.0
    assert res.yearly[2].temporary_jobs == 0.0 and res.yearly[2].permanent_jobs > 0.0
    for yr in res.yearly:
        assert yr.temporary_jobs + yr.permanent_jobs == pytest.approx(yr.total.employment, rel=1e-10)

    # Discounting strictly reduces NPV vs cumulative; CGE-Lite strictly dampens linear SAM
    assert 0.0 < res.npv_output < res.cumulative_total_output
    assert res.npv_constrained_output is not None
    assert 0.0 < res.npv_constrained_output < res.npv_output
    assert res.cumulative_fiscal.state_income_tax == 0.0  # TN 0% IIT

    # Zero discount rate -> NPV equals undiscounted sum identically
    req_zero = req_disc.model_copy(
        update={"discount_rate": 0.0, "include_supply_constraint": False}
    )
    res_zero = run_lifecycle_scenario(req_zero, engine=facade)  # type: ignore[arg-type]
    assert res_zero.npv_output == pytest.approx(res_zero.cumulative_total_output, rel=1e-12)
    assert res_zero.npv_constrained_output is None

    # Phase validation guards
    with pytest.raises(ValueError, match="end_year"):
        LifecyclePhase(
            name="Bad Span",
            start_year=4,
            end_year=2,
            shocks=[LifecycleSectorShock(sector_code="541511", amount=1.0)],
        )
    with pytest.raises(ValueError, match="annual_weights length"):
        LifecyclePhase(
            name="Bad Weights",
            start_year=1,
            end_year=3,
            annual_weights=[0.5, 0.5],
            shocks=[LifecycleSectorShock(sector_code="541511", amount=1.0)],
        )


# ---------------------------------------------------------------------------
# 4. Coupled MRIO Dense vs Iterative Exact Equivalence
# ---------------------------------------------------------------------------


def test_mrio_dense_and_iterative_solvers_and_commuting_alignment() -> None:
    r, n = 3, 4
    a_dom = np.array(
        [
            [0.10, 0.04, 0.02, 0.01],
            [0.08, 0.12, 0.05, 0.03],
            [0.03, 0.05, 0.08, 0.04],
            [0.02, 0.03, 0.04, 0.07],
        ],
        dtype=np.float64,
    )
    trade_shares = np.zeros((r, r, n), dtype=np.float64)
    for c in range(n):
        trade_shares[:, :, c] = np.array(
            [
                [0.45, 0.12, 0.05],
                [0.10, 0.40, 0.08],
                [0.04, 0.07, 0.35],
            ],
            dtype=np.float64,
        )

    raw_comm = np.array(
        [
            [0.60, 0.30, 0.15],
            [0.25, 0.50, 0.20],
            [0.20, 0.25, 0.65],
        ],
        dtype=np.float64,
    )
    macro_ret = np.array([0.55, 0.30, 0.50], dtype=np.float64)
    comm_mat = _align_commuting_matrix(raw_comm, macro_ret)
    assert np.allclose(np.diag(comm_mat), macro_ret)
    assert np.all(comm_mat.sum(axis=0) <= 1.0 + 1e-12)

    v_mat = np.tile(np.array([0.35, 0.45, 0.30, 0.40]), (r, 1))
    propensities = np.array([0.52, 0.50, 0.54], dtype=np.float64)
    pce_shares = np.array([0.15, 0.25, 0.20, 0.40], dtype=np.float64)
    y_blocks = np.zeros((r, n), dtype=np.float64)
    y_blocks[0, 0] = 100_000_000.0

    x_i_dense, x_sam_dense = _solve_mrio_dense(
        trade_shares, a_dom, comm_mat, v_mat, propensities, pce_shares, y_blocks
    )
    x_i_iter, x_sam_iter = _solve_mrio_iterative(
        trade_shares, a_dom, comm_mat, v_mat, propensities, pce_shares, y_blocks
    )

    assert np.allclose(x_i_dense, x_i_iter, rtol=1e-9, atol=1e-3)
    assert np.allclose(x_sam_dense, x_sam_iter, rtol=1e-9, atol=1e-3)
    # Spillovers into counties 1 and 2 are strictly positive in both Type I and Type SAM
    assert x_i_dense[1].sum() > 0.0 and x_i_dense[2].sum() > 0.0
    assert x_sam_dense[1].sum() > x_i_dense[1].sum()
    assert x_sam_dense.sum() > x_i_dense.sum() > 100_000_000.0


# ---------------------------------------------------------------------------
# 5. Defourny-Thorbecke SPA & Interpolation Helpers
# ---------------------------------------------------------------------------


def test_spa_jacobi_minor_exactness_and_uq_helpers() -> None:
    a_toy = np.array(
        [
            [0.10, 0.05, 0.02],
            [0.25, 0.08, 0.04],
            [0.15, 0.20, 0.05],
        ],
        dtype=np.float64,
    )
    l_toy = np.linalg.inv(np.eye(3) - a_toy)
    paths = extract_supply_chain_paths(
        a_toy,
        direct_idx=0,
        direct_output_usd=100.0,
        sector_codes=["S0", "S1", "S2"],
        sector_names=["Sec0", "Sec1", "Sec2"],
        L_type_i=l_toy,
        top_k=20,
    )
    # By Defourny & Thorbecke (1984), elementary paths 0 -> ... -> 2 sum to exact L[2, 0] * x_0
    to_s2 = sum(p.output_usd for p in paths if p.path_codes[-1] == "S2")
    assert to_s2 == pytest.approx(float(l_toy[2, 0]) * 100.0, rel=1e-10)
    assert [p.output_usd for p in paths] == sorted((p.output_usd for p in paths), reverse=True)

    # Piecewise linear RPC grid interpolation & clamping
    grid_b = np.array([0.85, 1.0, 1.15])
    grid_r = np.array([[0.2, 0.4], [0.5, 0.6], [0.8, 0.8]])
    assert np.allclose(_interp_rpc_grid(0.925, grid_b, grid_r), [0.35, 0.50])
    assert np.allclose(_interp_rpc_grid(0.50, grid_b, grid_r), [0.2, 0.4])
    assert np.allclose(_interp_rpc_grid(1.50, grid_b, grid_r), [0.8, 0.8])

    # Weighted suppression share
    s = region_suppression_share(
        ["37183", "37063"],
        ["37183", "37063"],
        county_weights=[3.0, 1.0],
        shares_map={"37183": 0.06, "37063": 0.38},
    )
    assert s == pytest.approx(0.14, abs=1e-12)


# ---------------------------------------------------------------------------
# 6. BEA Margining Conservation & Unmargining (Temp Parquet Fixture)
# ---------------------------------------------------------------------------


def test_margins_helpers_and_unmargining_conservation(tmp_path: Path) -> None:
    assert _wholesale_sector_for_commodity("325412", "Nondurable Goods Manufacturing") == "424200"
    assert _wholesale_sector_for_commodity("334111", "Durable Goods Manufacturing") == "423400"
    assert _retail_sector_for_commodity("325412") == "446000"
    assert _retail_sector_for_commodity("336111") == "441000"

    ps, ms, shares = _allocate_margin_shares(
        45.0,
        100.0,
        {
            "wholesale": 0.25,
            "retail": 0.70,
            "rail": 0.01,
            "truck": 0.03,
            "water": 0.005,
            "air": 0.003,
            "pipeline": 0.002,
        },
    )
    assert ps == pytest.approx(0.45)
    assert ms == pytest.approx(0.55)
    assert ps + sum(shares.values()) == pytest.approx(1.0, abs=1e-12)

    # Write a minimal temporary margins parquet and verify get_margin_split + unmargining
    pq_path = tmp_path / "margins.parquet"
    df = pd.DataFrame(
        [
            {
                "code": "325412",
                "name": "Pharmaceutical preparation manufacturing",
                "sector_group": "Nondurable Goods Manufacturing",
                "is_margined_commodity": True,
                "default_channel": "pce",
                "producer_share": 0.45,
                "total_margin_share": 0.55,
                "wholesale_share": 0.14,
                "retail_share": 0.38,
                "rail_share": 0.005,
                "truck_share": 0.020,
                "water_share": 0.002,
                "air_share": 0.002,
                "pipeline_share": 0.001,
                "wholesale_sector_code": "424200",
                "retail_sector_code": "446000",
                "has_pce_margin": True,
                "pce_producer_share": 0.45,
                "pce_total_margin_share": 0.55,
                "pce_wholesale_share": 0.14,
                "pce_retail_share": 0.38,
                "pce_rail_share": 0.005,
                "pce_truck_share": 0.020,
                "pce_water_share": 0.002,
                "pce_air_share": 0.002,
                "pce_pipeline_share": 0.001,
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
            },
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
            },
        ]
    )
    con = duckdb.connect()
    try:
        con.register("df", df)
        con.execute(f"COPY df TO '{pq_path}' (FORMAT PARQUET)")
    finally:
        con.close()
    clear_margins_cache()

    split = get_margin_split("325412", demand_channel="pce", parquet_path=pq_path)
    assert isinstance(split, MarginSplit)
    assert split.producer_share + split.total_margin_share == pytest.approx(1.0)

    legs = unmargin_purchaser_shock("325412", 100_000_000.0, parquet_path=pq_path)
    assert len(legs) == 8
    assert sum(usd for _, usd, _ in legs) == pytest.approx(100_000_000.0, rel=1e-12)

    neg_legs = unmargin_purchaser_shock("325412", -50_000_000.0, parquet_path=pq_path)
    assert all(usd < 0.0 for _, usd, _ in neg_legs)
    assert sum(usd for _, usd, _ in neg_legs) == pytest.approx(-50_000_000.0, rel=1e-12)

    shock_legs = unmargin_into_legs("325412", 100_000_000.0, parquet_path=pq_path)
    assert all(isinstance(lg, SectorShockLeg) for lg in shock_legs)
    assert sum(lg.amount for lg in shock_legs) == pytest.approx(100_000_000.0, rel=1e-12)

    # Pure service collapses to single producer leg
    svc_legs = unmargin_purchaser_shock("541511", 25_000_000.0, parquet_path=pq_path)
    assert svc_legs == [("541511", 25_000_000.0, "producer")]

    with pytest.raises(KeyError):
        get_margin_split("999999", parquet_path=pq_path)
    with pytest.raises(ValueError):
        get_margin_split("325412", demand_channel="bad", parquet_path=pq_path)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        unmargin_purchaser_shock("325412", float("nan"), parquet_path=pq_path)


# ---------------------------------------------------------------------------
# 7. US EPA USEEIO Carbon Satellite (Temp Fixture, Zero Double-Counting)
# ---------------------------------------------------------------------------


def test_environment_satellite_deflator_imputation_and_zero_double_counting(tmp_path: Path) -> None:
    raw_csv = tmp_path / "epa.csv"
    sectors_pq = tmp_path / "sectors.parquet"
    io_npz = tmp_path / "io.npz"
    out_pq = tmp_path / "epa_bea402.parquet"

    pd.DataFrame(
        [
            {
                "2017 NAICS Code": "221112",
                "Supply Chain Emission Factors without Margins": 1.085,
                "Supply Chain Emission Factors with Margins": 1.085,
                "Reference USEEIO Code": "221100",
            },
            {
                "2017 NAICS Code": "541511",
                "Supply Chain Emission Factors without Margins": 0.1085,
                "Supply Chain Emission Factors with Margins": 0.1085,
                "Reference USEEIO Code": "541511",
            },
            {
                "2017 NAICS Code": "531110",
                "Supply Chain Emission Factors without Margins": 0.217,
                "Supply Chain Emission Factors with Margins": 0.217,
                "Reference USEEIO Code": "531HSO, 531HST",
            },
        ]
    ).to_csv(raw_csv, index=False)

    sec_df = pd.DataFrame(
        [
            {"code": "221100", "name": "Electric power"},
            {"code": "541511", "name": "Custom programming"},
            {"code": "531HSO", "name": "Owner-occupied housing"},
            {"code": "S00101", "name": "Federal electric utilities"},
        ]
    )
    con = duckdb.connect()
    try:
        con.register("sec_df", sec_df)
        con.execute(f"COPY sec_df TO '{sectors_pq}' (FORMAT PARQUET)")
    finally:
        con.close()

    a_dom = np.array(
        [
            [0.05, 0.04, 0.02, 0.05],
            [0.02, 0.10, 0.01, 0.02],
            [0.00, 0.00, 0.00, 0.00],
            [0.01, 0.01, 0.00, 0.02],
        ],
        dtype=np.float64,
    )
    np.savez(io_npz, codes=np.array(sec_df["code"].tolist()), A_dom=a_dom)

    df = build_epa_ghg_bea402_table(
        raw_csv_path=raw_csv,
        national_sectors_path=sectors_pq,
        national_io_npz_path=io_npz,
        out_parquet_path=out_pq,
    )
    assert len(df) == 4
    sat = EnvironmentSatellite(
        parquet_path=out_pq,
        raw_csv_path=raw_csv,
        national_sectors_path=sectors_pq,
        national_io_npz_path=io_npz,
    )

    # Exact 2022 -> 2025 GDP deflator (1.085)
    assert sat.get_factor("221100") == pytest.approx(1.085 / BEA_GDP_DEFLATOR_2025_VS_2022)
    # Multi-code comma explosion worked for 531HSO
    assert sat.get_factor("531HSO") == pytest.approx(0.217 / BEA_GDP_DEFLATOR_2025_VS_2022)
    # Government electric utility proxy imputed transparently from 22* utilities
    cov = sat.coverage_summary()
    assert cov["direct_matched"] == 3
    assert cov["imputed"] == 1
    assert cov["imputed_codes"] == ["S00101"]
    assert sat.get_factor("S00101") == pytest.approx(sat.get_factor("221100"))

    # Zero double-counting: passing x_indirect MUST NOT inflate cradle-to-gate total
    fake_indirect = np.array([500_000.0, 200_000.0, 100_000.0, 50_000.0])
    e1 = sat.estimate_shock_impact("541511", 10_000_000.0)
    e2 = sat.estimate_shock_impact("541511", 10_000_000.0, x_indirect=fake_indirect)
    assert e1.total_co2e_mt == pytest.approx(e2.total_co2e_mt, rel=1e-12)
    assert e1.direct_co2e_mt + e1.upstream_co2e_mt == pytest.approx(e1.total_co2e_mt, abs=1e-12)


# ---------------------------------------------------------------------------
# 8. Regionalization SLQ / FLQ / AFLQ & Helper Math
# ---------------------------------------------------------------------------


def test_regionalization_lq_methods_and_helpers() -> None:
    reg_emp = np.array([10_000.0, 2_000.0, 0.0])
    reg_out = np.array([2.0e9, 4.0e8, 5.0e8])
    nat_emp = np.array([1_000_000.0, 500_000.0, 0.0])
    nat_out = np.array([2.0e11, 1.0e11, 1.0e11])

    slq = compute_slq_vector(reg_emp, reg_out, nat_emp, nat_out)
    assert slq[0] > 1.0  # Specialized
    assert 0.0 < slq[1] < 1.0  # Under-represented
    assert slq[2] > 0.0  # Zero-employment BEA construct falls back to output shares

    reg_demand = np.array([1.5e9, 1.0e9, 1.0e9])
    rpc_slq = compute_rpc_from_lq("slq", slq, reg_out, reg_demand, 12_000.0, 1_500_000.0)
    rpc_flq = compute_rpc_from_lq("flq", slq, reg_out, reg_demand, 12_000.0, 1_500_000.0)
    rpc_aflq = compute_rpc_from_lq("aflq", slq, reg_out, reg_demand, 12_000.0, 1_500_000.0)

    assert np.all((rpc_slq >= 0.0) & (rpc_slq <= 1.0))
    assert np.all(rpc_flq <= rpc_slq + 1e-12)
    assert np.all(rpc_aflq >= rpc_flq - 1e-12)
    assert np.all(rpc_aflq <= rpc_slq + 1e-12)

    assert _expand_naics_range("31-33") == ["31", "32", "33"]
    assert _expand_naics_range("541511") == ["541511"]
    assert _normalize_state_key("tn") == ("TN", "47")
    assert _normalize_state_key("47093") == ("TN", "47")
    with pytest.raises(ValueError, match="Unsupported state"):
        _normalize_state_key("99")


# ---------------------------------------------------------------------------
# 9. Validation Gate 3 & Markdown Report Rendering (Offline)
# ---------------------------------------------------------------------------


def test_gate3_and_markdown_renderer_offline() -> None:
    checks, bench_rows, rpc_rows, mrio_rows = run_gate3_multipliers_and_axioms(
        solver=_stub_regional_solver
    )
    assert len(checks) == 5
    assert all(c.passed and c.status == "PASS" for c in checks)
    assert len(bench_rows) == 25
    assert len(rpc_rows) == 20
    assert len(mrio_rows) == 2

    report = ValidationReport(
        generated_at_utc="2026-12-24T00:00:00+00:00",
        overall_passed=True,
        gates={"Gate 3: Multiplier & Regionalization Axioms": {"passed": 5, "failed": 0, "skipped": 0, "status": "PASS"}},
        checks=[*checks, CheckResult("Gate 1", "G1.0", "Sample", True, "PASS", "0", "<1")],
        benchmark_table=bench_rows,
        rpc_comparison_table=rpc_rows,
        mrio_table=mrio_rows,
        metadata={"solver": "_stub_regional_solver"},
    )
    md = render_validation_markdown(report)
    assert "# OpenSAM Scientific Validation & Reconciliation Report" in md
    assert "## Gate 3 Benchmark Matrix" in md
    assert "## Gate 3 Cross-Hauling Audit" in md
    assert "## Gate 3 MRIO Spillover Conservation" in md
    assert "TODO" not in md


# ---------------------------------------------------------------------------
# 10. FastAPI REST Surface, OpenAPI Contract & Graceful Error Handling
# ---------------------------------------------------------------------------


def test_fastapi_openapi_v02_routes_and_error_contracts() -> None:
    r_health = client.get("/api/v1/health")
    assert r_health.status_code == 200
    health = r_health.json()
    assert health["status"] in ("ok", "uninitialized")
    assert health["version"] == __version__ == "0.2.0"

    r_openapi = client.get("/openapi.json")
    assert r_openapi.status_code == 200
    paths = set(r_openapi.json()["paths"].keys())
    expected_routes = {
        "/api/v1/health",
        "/api/v1/regions",
        "/api/v1/sectors",
        "/api/v1/shock",
        "/api/v1/contribution",
        "/api/v1/lifecycle/presets",
        "/api/v1/lifecycle",
        "/api/v1/margins/{sector_code}",
        "/api/v1/audit/{fips}",
        "/api/v1/scenarios",
        "/api/v1/scenarios/{scenario_id}",
        "/api/v1/nl-shock",
        "/llms.txt",
    }
    assert expected_routes.issubset(paths)

    # Presets endpoints work purely from in-memory specifications
    r_sc = client.get("/api/v1/scenarios")
    assert r_sc.status_code == 200 and r_sc.json()["count"] == 5

    r_lc = client.get("/api/v1/lifecycle/presets")
    assert r_lc.status_code == 200 and r_lc.json()["count"] == 2

    # Clean validation & 404 contracts
    assert client.post("/api/v1/scenarios/nonexistent").status_code == 404
    assert client.post("/api/v1/lifecycle", json={}).status_code == 400
    assert client.post("/api/v1/lifecycle", json={"preset_id": "nonexistent"}).status_code == 404
    assert (
        client.post(
            "/api/v1/shock",
            json={"fips": ["37183"], "sector_code": "541511", "amount": -50},
        ).status_code
        == 422
    )


# ---------------------------------------------------------------------------
# 11. MCP 2024-11-05 10-Tool Registry & Error Resilience
# ---------------------------------------------------------------------------


def test_mcp_ten_tools_registry_and_error_handling() -> None:
    listed = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert listed is not None
    tools = listed["result"]["tools"]
    assert len(tools) == len(MCP_TOOLS) == 10
    for tool in tools:
        assert tool["inputSchema"]["type"] == "object"

    # Unknown tool & unknown method & malformed request -> clean JSON-RPC errors
    bad_tool = handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "no_such_tool", "arguments": {}},
        }
    )
    assert bad_tool is not None and bad_tool["error"]["code"] == -32602

    bad_method = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 3, "method": "nope/method"})
    assert bad_method is not None and bad_method["error"]["code"] == -32601

    bad_req = handle_jsonrpc_message({"jsonrpc": "1.0", "id": 4, "method": "ping"})
    assert bad_req is not None and bad_req["error"]["code"] == -32600

    # Presets resource works offline; stdio framing handles parse errors + notifications
    presets = handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "resources/read",
            "params": {"uri": "opensam://presets/scenarios"},
        }
    )
    assert presets is not None
    assert len(json.loads(presets["result"]["contents"][0]["text"])["presets"]) == 5

    wire_in = io.StringIO(
        "{bad json\n"
        + json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
        + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"})
        + "\n"
    )
    wire_out = io.StringIO()
    run_stdio_server(stdin=wire_in, stdout=wire_out)
    out_msgs: list[dict[str, Any]] = [
        json.loads(line) for line in wire_out.getvalue().splitlines() if line.strip()
    ]
    assert len(out_msgs) == 2
    assert out_msgs[0]["error"]["code"] == -32700
    assert out_msgs[1] == {"jsonrpc": "2.0", "id": 7, "result": {}}


# ---------------------------------------------------------------------------
# 12. SDK Helpers & v0.2.0 CLI Offline Commands
# ---------------------------------------------------------------------------


def test_sdk_input_normalization_and_v02_cli_offline() -> None:
    assert _normalize_fips("37183, 37063, 37183") == ["37183", "37063"]
    assert _normalize_fips(["6085"]) == ["06085"]
    with pytest.raises(ValueError, match="At least one"):
        _normalize_fips(" , ")

    assert _normalize_sectors("325412, 325414, 325412") == ["325412", "325414"]
    with pytest.raises(ValueError, match="At least one"):
        _normalize_sectors([])

    assert _resolve_shock_magnitude(output=100.0, employment=None, labor_income=None) == (
        "output",
        100.0,
    )
    with pytest.raises(ValueError, match="exactly one"):
        _resolve_shock_magnitude(output=None, employment=None, labor_income=None)
    with pytest.raises(ValueError, match="exactly one"):
        _resolve_shock_magnitude(output=10.0, employment=5.0, labor_income=None)
    with pytest.raises(ValueError, match="positive"):
        _resolve_shock_magnitude(output=-10.0, employment=None, labor_income=None)

    # All 12 CLI subcommands expose --help cleanly
    for sub in (
        "build",
        "fetch",
        "shock",
        "contribution",
        "lifecycle",
        "margins",
        "mcp",
        "compare-rpc",
        "sectors",
        "counties",
        "validate",
        "serve",
    ):
        res = runner.invoke(cli_app, [sub, "--help"])
        assert res.exit_code == 0, f"{sub} --help failed: {res.output}"

    # Offline v0.2.0 commands
    r_mcp = runner.invoke(cli_app, ["mcp", "--list-tools"])
    assert r_mcp.exit_code == 0
    assert "run_industry_contribution" in r_mcp.output
    assert "run_lifecycle_scenario" in r_mcp.output
    assert "get_bea_margin_split" in r_mcp.output

    r_lc = runner.invoke(cli_app, ["lifecycle", "--list-presets", "--json", "-"])
    assert r_lc.exit_code == 0
    presets = json.loads(r_lc.output)
    assert "ai_datacenter_10yr" in presets
    assert "triangle_biomanufacturing_10yr" in presets

    # Invalid flag exit codes
    assert (
        runner.invoke(
            cli_app,
            ["shock", "--fips", "37183", "--sector", "541511", "--output", "100", "--price-basis", "bad"],
        ).exit_code
        == 2
    )
    assert runner.invoke(cli_app, ["margins", "--sector", "325412", "--channel", "bad"]).exit_code == 2


def test_missing_artifact_resilience_in_api_and_mcp(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Missing processed parquets must return clean HTTP 503 / MCP isError (never crash)."""
    from opensam.ai import nl_parser
    from opensam.api import server as api_server

    missing = tmp_path / "does_not_exist.parquet"
    monkeypatch.setattr(api_server, "NATIONAL_SECTORS_PARQUET", missing)
    monkeypatch.setattr(nl_parser, "NATIONAL_SECTORS_PARQUET", missing)
    api_server._load_sectors_catalog.cache_clear()
    nl_parser._load_sector_index.cache_clear()
    try:
        r_health = client.get("/api/v1/health")
        assert r_health.status_code == 200
        assert r_health.json()["status"] == "uninitialized"

        r_sec = client.get("/api/v1/sectors")
        assert r_sec.status_code == 503

        r_nl = client.post("/api/v1/nl-shock", json={"prompt": "$100M software in Wake County"})
        assert r_nl.status_code == 503

        mcp_resp = handle_jsonrpc_message(
            {
                "jsonrpc": "2.0",
                "id": 42,
                "method": "tools/call",
                "params": {"name": "search_bea_sectors", "arguments": {"query": "software"}},
            }
        )
        assert mcp_resp is not None
        assert mcp_resp["result"]["isError"] is True
        assert "missing" in mcp_resp["result"]["structuredContent"]["error"].lower()
    finally:
        api_server._load_sectors_catalog.cache_clear()
        nl_parser._load_sector_index.cache_clear()

