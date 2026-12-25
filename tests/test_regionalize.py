"""Comprehensive tests for OpenSAM gravity RPC and county-to-BEA-402 regionalization engine."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from opensam.engine.gravity_rpc import (
    SQMI_TO_SQKM,
    compute_distance_matrix,
    compute_state_gravity_trade,
    import_shares_from_trade_matrix,
    rpc_from_trade_matrix,
    sector_distance_decay,
    solve_doubly_constrained_gravity,
)
from opensam.engine.regionalize import Regionalizer, map_county_naics_to_bea402

from .conftest import HAS_NC_DATA

WAKE = "37183"
DURHAM = "37063"
ORANGE = "37135"
TRIANGLE = [WAKE, DURHAM, ORANGE]
NC_STATE = ["37000"]


@pytest.fixture(scope="module")
def regionalizer() -> Regionalizer:
    """Shared Regionalizer instance (loads real processed NC & BEA 2025 artifacts once)."""
    if not HAS_NC_DATA:
        pytest.skip("Requires built NC county SAM artifacts (run `uv run opensam build --state NC`)")
    return Regionalizer()


# ---------------------------------------------------------------------------
# 1. Gravity RPC & Distance Matrix Tests
# ---------------------------------------------------------------------------


def test_distance_matrix_properties_and_triangle_distances(regionalizer: Regionalizer) -> None:
    geo = regionalizer.county_geo_df
    dist = compute_distance_matrix(geo, TRIANGLE)

    assert dist.shape == (3, 3)
    assert np.allclose(dist, dist.T)
    assert np.all(dist > 0.0)

    # Verify exact internal radius formula d_ii = max(3.0, (2/3) * sqrt(area_km2 / pi))
    geo_idx = geo.drop_duplicates("fips").set_index("fips")
    for i, fips in enumerate(TRIANGLE):
        area_km2 = float(geo_idx.loc[fips, "land_area_sqmi"]) * SQMI_TO_SQKM
        expected_diag = max(3.0, (2.0 / 3.0) * math.sqrt(area_km2 / math.pi))
        assert math.isclose(dist[i, i], expected_diag, rel_tol=1e-10)

    # Wake-Durham road-adjusted distance (~35-55 km), Durham-Orange (~15-35 km)
    assert 25.0 < dist[0, 1] < 65.0
    assert 15.0 < dist[1, 2] < 45.0
    assert dist[0, 2] > dist[1, 2]  # Wake-Orange farther than Durham-Orange

    # Floor test on tiny synthetic area
    tiny_geo = pd.DataFrame(
        {"fips": ["99001"], "lat": [35.8], "lon": [-78.6], "land_area_sqmi": [0.5]}
    )
    assert compute_distance_matrix(tiny_geo, ["99001"])[0, 0] == pytest.approx(3.0)

    with pytest.raises(KeyError):
        compute_distance_matrix(geo, ["99999"])


def test_sector_distance_decay_tradability_tiers(regionalizer: Regionalizer) -> None:
    ns = regionalizer.nat.sectors_df
    codes = ns["code"].astype(str).tolist()
    groups = ns["sector_group"].astype(str).tolist()
    betas = sector_distance_decay(codes, groups)

    assert betas.shape == (402,)
    assert np.all(np.isfinite(betas))
    assert np.all(betas > 0.0)

    beta_map = dict(zip(codes, betas, strict=True))
    # High-friction local non-tradables: beta in [1.8, 2.6]
    for c in ("233210", "722110", "531HSO", "221100", "GSLGO", "GSLGE"):
        assert 1.8 <= beta_map[c] <= 2.6, f"{c} beta={beta_map[c]}"
    # Moderate-friction regional/traded services: beta in [1.0, 1.5]
    for c in ("541511", "522A00", "511200", "423100", "550000", "622000"):
        assert 1.0 <= beta_map[c] <= 1.5, f"{c} beta={beta_map[c]}"
    # Low-friction nationally traded goods: beta in [0.55, 0.95]
    for c in ("325412", "1111A0", "211000", "334413"):
        assert 0.55 <= beta_map[c] <= 0.95, f"{c} beta={beta_map[c]}"


def test_solve_doubly_constrained_gravity_conservation_and_edge_cases() -> None:
    supply = np.array([100.0, 50.0, 0.0], dtype=np.float64)
    demand = np.array([80.0, 60.0, 20.0], dtype=np.float64)
    dist = np.array(
        [
            [15.0, 40.0, 65.0],
            [40.0, 12.0, 28.0],
            [65.0, 28.0, 14.0],
        ],
        dtype=np.float64,
    )

    t_mat = solve_doubly_constrained_gravity(
        supply, demand, dist, beta=1.5, rous_supply=900.0, rous_demand=890.0
    )
    assert t_mat.shape == (4, 4)
    assert np.all(t_mat >= 0.0)

    # Exact origin and destination mass conservation
    s_ext = np.array([100.0, 50.0, 0.0, 900.0])
    d_ext = np.array([80.0, 60.0, 20.0, 890.0])
    assert np.allclose(t_mat.sum(axis=1), s_ext, rtol=1e-5, atol=1e-6)
    assert np.allclose(t_mat.sum(axis=0), d_ext, rtol=1e-5, atol=1e-6)

    rpc = rpc_from_trade_matrix(t_mat, demand)
    shares = import_shares_from_trade_matrix(t_mat, demand)
    assert np.all((rpc >= 0.0) & (rpc <= 1.0))
    assert rpc[2] == 0.0  # Zero supply => zero own-county RPC
    assert np.all(shares.sum(axis=0) <= 1.0 + 1e-9)

    # Zero demand edge case => zero RPC, no NaNs
    t_zero_d = solve_doubly_constrained_gravity(
        np.array([50.0, 20.0]),
        np.array([0.0, 30.0]),
        np.array([[10.0, 30.0], [30.0, 10.0]]),
        beta=1.2,
    )
    rpc_zd = rpc_from_trade_matrix(t_zero_d, np.array([0.0, 30.0]))
    assert rpc_zd[0] == 0.0
    assert np.all(np.isfinite(rpc_zd))

    # Higher beta strictly increases local self-supply (higher distance friction)
    t_low = solve_doubly_constrained_gravity(
        supply[:2], demand[:2], dist[:2, :2], beta=0.7, rous_supply=1000.0, rous_demand=1010.0
    )
    t_high = solve_doubly_constrained_gravity(
        supply[:2], demand[:2], dist[:2, :2], beta=2.2, rous_supply=1000.0, rous_demand=1010.0
    )
    assert np.all(
        rpc_from_trade_matrix(t_high, demand[:2]) > rpc_from_trade_matrix(t_low, demand[:2])
    )


def test_batched_state_gravity_matches_single_sector_solver(regionalizer: Regionalizer) -> None:
    pre = regionalizer._get_state_precomputed("37")
    rpc_mat, flows = compute_state_gravity_trade(
        pre.county_fips,
        pre.supply_matrix,
        pre.demand_matrix,
        pre.dist_km,
        pre.betas,
        pre.rous_supply,
        pre.rous_demand,
    )
    assert rpc_mat.shape == (100, 402)
    assert flows.shape == (100, 100, 402)

    # Spot-check 3 diverse sectors against scalar solve_doubly_constrained_gravity
    for code in ("541511", "325412", "722110"):
        c = regionalizer.nat.sector_index(code)
        t_single = solve_doubly_constrained_gravity(
            pre.supply_matrix[:, c],
            pre.demand_matrix[:, c],
            pre.dist_km,
            float(pre.betas[c]),
            rous_supply=float(pre.rous_supply[c]),
            rous_demand=float(pre.rous_demand[c]),
        )
        assert np.allclose(flows[:, :, c], t_single[:100, :100], rtol=1e-4, atol=1.0)
        assert np.allclose(
            rpc_mat[:, c],
            rpc_from_trade_matrix(t_single, pre.demand_matrix[:, c]),
            rtol=1e-4,
            atol=1e-5,
        )


# ---------------------------------------------------------------------------
# 2. County-to-BEA-402 Mapping & GDP Reconciliation Tests
# ---------------------------------------------------------------------------


def test_map_county_naics_to_bea402_conservation_and_special_sectors(
    regionalizer: Regionalizer,
) -> None:
    for fips in TRIANGLE:
        ind_df = regionalizer._ind_by_fips[fips]
        gdp_df = regionalizer._gdp_by_fips[fips]
        macro_row = regionalizer._macro_by_fips.loc[fips]

        mapped = map_county_naics_to_bea402(
            ind_df,
            regionalizer.crosswalk_df,
            regionalizer.nat.sectors_df,
            gdp_df,
            macro_row,
        )
        assert len(mapped) == 402
        assert mapped["code"].tolist() == regionalizer.nat.codes

        # Zero employment & labor income dropped or double-counted
        assert mapped["employment"].sum() == pytest.approx(ind_df["employment"].sum(), rel=1e-9)
        assert mapped["labor_income_usd"].sum() == pytest.approx(
            ind_df["labor_income_usd"].sum(), rel=1e-9
        )

        # VA reconciles to BEA 2025 county GDP well within 2%
        bea_gdp_usd = float(macro_row["gdp_2025_k"]) * 1000.0
        assert mapped["value_added_usd"].sum() == pytest.approx(bea_gdp_usd, rel=0.02)

        # Special BEA sectors present and positive
        by_code = mapped.set_index("code")
        assert float(by_code.loc["531HSO", "value_added_usd"]) > 0.0
        assert float(by_code.loc["531HSO", "output_usd"]) > 0.0
        assert float(by_code.loc["GSLGE", "employment"]) > 0.0
        assert float(by_code.loc["GSLGO", "employment"]) > 0.0


def test_all_100_nc_counties_match_bea_gdp_within_2_pct(regionalizer: Regionalizer) -> None:
    pre = regionalizer._get_state_precomputed("37")
    assert len(pre.county_fips) == 100

    for idx, fips in enumerate(pre.county_fips):
        va_sum = float(pre.va_matrix[idx].sum())
        bea_gdp = float(regionalizer._macro_by_fips.loc[fips, "gdp_2025_k"]) * 1000.0
        rel_err = abs(va_sum - bea_gdp) / bea_gdp
        assert rel_err < 0.02, f"County {fips} GDP mismatch: {rel_err:.4%}"


# ---------------------------------------------------------------------------
# 3. Regional I-O Model & Economic Realism Tests (Wake, Durham, Orange, Triangle, NC)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "fips_list",
    [[WAKE], [DURHAM], [ORANGE], TRIANGLE, NC_STATE],
    ids=["Wake", "Durham", "Orange", "Triangle", "NC_State"],
)
@pytest.mark.parametrize("rpc_method", ["gravity", "flq", "aflq", "slq"])
def test_regional_io_matrix_validity_and_gdp_reconciliation(
    regionalizer: Regionalizer,
    fips_list: list[str],
    rpc_method: str,
) -> None:
    model = regionalizer.build_regional_io(fips_list, rpc_method=rpc_method)  # type: ignore[arg-type]

    assert len(model.codes) == 402
    assert model.rpc.shape == (402,)
    assert np.all(np.isfinite(model.rpc))
    assert np.all((model.rpc >= 0.0) & (model.rpc <= 1.0))

    # Spectral radius strictly < 1 and valid Leontief inverse
    assert 0.0 < model.spectral_radius < 1.0
    assert np.all(model.A_reg >= 0.0)
    assert np.all(model.L_type_i >= 0.0)
    assert np.all(np.diag(model.L_type_i) >= 1.0 - 1e-10)
    residual = (np.eye(402) - model.A_reg) @ model.L_type_i - np.eye(402)
    assert float(np.max(np.abs(residual))) < 1e-9

    # GDP reconciliation within 2%
    assert model.value_added.sum() == pytest.approx(model.gdp_usd, rel=0.02)

    # Household shares sum to 1.0; commuting retention in (0, 1]
    assert model.household_bracket_shares.sum() == pytest.approx(1.0, abs=1e-9)
    assert model.household_income_shares.sum() == pytest.approx(1.0, abs=1e-9)
    assert 0.05 <= model.commuting_retention_rate <= 1.0


def test_economic_realism_hierarchy_and_cross_hauling(regionalizer: Regionalizer) -> None:
    models = {}
    for label, fips in (
        ("wake", [WAKE]),
        ("durham", [DURHAM]),
        ("orange", [ORANGE]),
        ("triangle", TRIANGLE),
        ("nc", NC_STATE),
    ):
        for meth in ("gravity", "flq", "aflq", "slq"):
            models[(label, meth)] = regionalizer.build_regional_io(fips, rpc_method=meth)  # type: ignore[arg-type]

    # 1. Geographic hierarchy: State > Multi-county Triangle > Single counties (on average)
    for meth in ("gravity", "flq", "aflq", "slq"):
        nc_mean = float(models[("nc", meth)].rpc.mean())
        tri_mean = float(models[("triangle", meth)].rpc.mean())
        wake_mean = float(models[("wake", meth)].rpc.mean())
        dur_mean = float(models[("durham", meth)].rpc.mean())
        ora_mean = float(models[("orange", meth)].rpc.mean())

        assert nc_mean > tri_mean, f"{meth}: NC ({nc_mean:.4f}) <= Triangle ({tri_mean:.4f})"
        assert tri_mean > wake_mean, f"{meth}: Triangle ({tri_mean:.4f}) <= Wake ({wake_mean:.4f})"
        assert tri_mean > dur_mean, f"{meth}: Triangle ({tri_mean:.4f}) <= Durham ({dur_mean:.4f})"
        assert tri_mean > ora_mean, f"{meth}: Triangle ({tri_mean:.4f}) <= Orange ({ora_mean:.4f})"

        # Demand-weighted RPC also obeys State > Triangle > Single counties
        def _wt(m) -> float:
            return float(np.sum(m.rpc * m.gross_demand) / np.sum(m.gross_demand))

        assert _wt(models[("nc", meth)]) > _wt(models[("triangle", meth)]) > _wt(
            models[("wake", meth)]
        )

    # 2. Cross-hauling effect: Gravity, FLQ, and AFLQ strictly below naive SLQ
    for label in ("wake", "durham", "orange", "triangle", "nc"):
        slq_mean = float(models[(label, "slq")].rpc.mean())
        grav_mean = float(models[(label, "gravity")].rpc.mean())
        flq_mean = float(models[(label, "flq")].rpc.mean())
        aflq_mean = float(models[(label, "aflq")].rpc.mean())

        assert grav_mean < slq_mean, f"{label}: gravity ({grav_mean}) >= slq ({slq_mean})"
        assert flq_mean < slq_mean, f"{label}: flq ({flq_mean}) >= slq ({slq_mean})"
        assert aflq_mean < slq_mean, f"{label}: aflq ({aflq_mean}) >= slq ({slq_mean})"
        # AFLQ >= FLQ elementwise (Flegg & Webber 2000 specialization adjustment)
        assert np.all(models[(label, "aflq")].rpc >= models[(label, "flq")].rpc - 1e-12)

    # 3. Commuting retention expands as region widens: single counties < Triangle < NC State
    tri_comm = models[("triangle", "gravity")].commuting_retention_rate
    nc_comm = models[("nc", "gravity")].commuting_retention_rate
    assert tri_comm > models[("wake", "gravity")].commuting_retention_rate
    assert tri_comm > models[("durham", "gravity")].commuting_retention_rate
    assert tri_comm > models[("orange", "gravity")].commuting_retention_rate
    assert nc_comm > tri_comm


def test_monte_carlo_beta_scale_and_emp_perturbation(regionalizer: Regionalizer) -> None:
    m_low = regionalizer.build_regional_io([WAKE], rpc_method="gravity", beta_scale=0.80)
    m_base = regionalizer.build_regional_io([WAKE], rpc_method="gravity", beta_scale=1.00)
    m_high = regionalizer.build_regional_io([WAKE], rpc_method="gravity", beta_scale=1.20)

    assert m_low.rpc.mean() < m_base.rpc.mean() < m_high.rpc.mean()

    rng = np.random.default_rng(123)
    pert = rng.lognormal(0.0, 0.08, size=402)
    m_pert = regionalizer.build_regional_io([WAKE], rpc_method="gravity", emp_perturbation=pert)
    assert np.all((m_pert.rpc >= 0.0) & (m_pert.rpc <= 1.0))
    assert 0.0 < m_pert.spectral_radius < 1.0
    assert not np.allclose(m_pert.rpc, m_base.rpc)


# ---------------------------------------------------------------------------
# 4. MRIO Inter-County Trade & Commuting Tensor Tests
# ---------------------------------------------------------------------------


def test_build_mrio_trade_shares_consistency(regionalizer: Regionalizer) -> None:
    mrio = regionalizer.build_mrio_trade_shares(TRIANGLE)

    assert mrio["fips_list"] == TRIANGLE
    assert len(mrio["codes"]) == 402
    assert mrio["trade_shares"].shape == (3, 3, 402)
    assert mrio["trade_flows_usd"].shape == (3, 3, 402)
    assert mrio["rpc_matrix"].shape == (3, 402)
    assert mrio["rous_import_shares"].shape == (3, 402)
    assert mrio["commuting_shares"].shape == (3, 3)

    t_shares = mrio["trade_shares"]
    rous = mrio["rous_import_shares"]
    assert np.all((t_shares >= 0.0) & (t_shares <= 1.0))
    assert np.all(t_shares.sum(axis=0) <= 1.0 + 1e-9)
    assert np.allclose(t_shares.sum(axis=0) + rous, 1.0, atol=1e-9)

    # Diagonal of MRIO trade_shares must equal single-county gravity RPCs
    for i, fips in enumerate(TRIANGLE):
        single = regionalizer.build_regional_io([fips], rpc_method="gravity")
        assert np.allclose(t_shares[i, i, :], single.rpc, atol=1e-9)

    # Real LODES Research Triangle commuting reality: >25% of Durham workers live in Wake
    comm = mrio["commuting_shares"]
    assert np.all((comm >= 0.0) & (comm <= 1.0))
    assert np.all(comm.sum(axis=0) <= 1.0 + 1e-9)
    assert comm[0, 1] > 0.25  # home=Wake (0), work=Durham (1)

    # Full-state MRIO tensor works cleanly for 37000
    mrio_state = regionalizer.build_mrio_trade_shares(NC_STATE)
    assert mrio_state["trade_shares"].shape == (100, 100, 402)
    assert mrio_state["commuting_shares"].shape == (100, 100)
