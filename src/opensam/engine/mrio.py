"""Coupled Multi-Regional Input-Output (MRIO) & LODES8 Commuting Spillover Engine.

Constructs a coupled ``(R * 402 + R) x (R * 402 + R)`` multi-county Social Accounting
Matrix linking ``R`` counties through two empirical inter-county channels:

1. **Inter-County B2B Supply Chains (Doubly-Constrained Gravity Trade)**:
   Block ``(r, s)`` of the ``(R * 402) x (R * 402)`` inter-industry matrix is
   ``A_{r, s} = diag(t_{r, s}) @ A_dom_nat``, where ``t_{r, s, c}`` is the exact
   doubly-constrained gravity share of commodity ``c`` demanded in county ``s`` that
   is supplied by county ``r`` (``sum_r t_{r, s, c} <= 1``, diagonal ``t_{r, r, c} == RPC_{r, c}``).
2. **Inter-County Worker Commuting & Household Spending (LODES8 2024 OD)**:
   Row ``r`` of the ``R x (R * 402)`` labor-income block receives ``W_{r, s} * v_s``
   of workplace earnings generated in county ``s``, where ``W_{r, s}`` is the LODES8
   2024 share of workers employed in county ``s`` who live in county ``r``. Resident
   households in county ``s`` then spend their 9-bracket income-weighted disposable
   consumption propensity ``c_bar_s`` across all ``R`` counties via
   ``C_{r, s} = c_bar_s * (t_{r, s} * pce_shares)``.

Because every diagonal block ``(r, r)`` is identically calibrated to standalone county
``r``'s regional SAM and every off-diagonal inter-county trade/commuting block is
non-negative, Neumann-series monotonicity mathematically guarantees that MRIO total
output and employment across origin + spillover counties are always greater than or
equal to the origin county's standalone impact.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

import numpy as np

from opensam.schemas import CountySpillover

if TYPE_CHECKING:
    from opensam.engine.regionalize import Regionalizer, RegionalModelData

# Maximum number of counties for direct dense LU solve (R=8 -> 3224x3224, <0.4s);
# larger systems automatically switch to exact block fixed-point iteration.
_DENSE_COUNTY_THRESHOLD = 8


def _align_commuting_matrix(
    comm_shares: np.ndarray,
    macro_retentions: np.ndarray,
) -> np.ndarray:
    """Align diagonal of ``W[home, work]`` to exact single-county macro LODES retention.

    Ensures the diagonal block of the coupled MRIO-SAM matches each county's standalone
    SAM closure while strictly preserving column-sum feasibility ``sum_h W[h, w] <= 1.0``.
    """
    r = comm_shares.shape[0]
    if not np.all(np.isfinite(comm_shares)) or not np.all(np.isfinite(macro_retentions)):
        raise ValueError("Commuting shares and macro retention rates must be finite.")
    w_mat = np.clip(comm_shares.astype(np.float64, copy=True), 0.0, 1.0)
    for col in range(r):
        diag_target = float(np.clip(macro_retentions[col], 0.05, 1.0))
        w_mat[col, col] = diag_target
        off_mask = np.arange(r) != col
        off_sum = float(w_mat[off_mask, col].sum())
        max_off = max(0.0, 1.0 - diag_target)
        if off_sum > max_off and off_sum > 0.0:
            w_mat[off_mask, col] *= max_off / off_sum
    return w_mat


def _solve_mrio_dense(
    trade_shares: np.ndarray,
    a_dom: np.ndarray,
    comm_mat: np.ndarray,
    v_mat: np.ndarray,
    propensities: np.ndarray,
    pce_shares: np.ndarray,
    y_blocks: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Direct dense LU solve for coupled Type I MRIO and closed MRIO-SAM (R <= 8)."""
    r, _, n = trade_shares.shape
    rn = r * n

    # 1. Build (R*N, R*N) Type I inter-county matrix A_I
    a_i = np.empty((rn, rn), dtype=np.float64)
    for row_r in range(r):
        r0, r1 = row_r * n, (row_r + 1) * n
        for col_s in range(r):
            c0, c1 = col_s * n, (col_s + 1) * n
            a_i[r0:r1, c0:c1] = trade_shares[row_r, col_s, :, None] * a_dom

    y_flat = y_blocks.reshape(rn)
    y_scale = max(float(np.abs(y_flat).sum()), 1.0)
    nonneg_tol = -1e-6 * y_scale
    i_rn = np.eye(rn, dtype=np.float64)
    try:
        x_i_flat = np.linalg.solve(i_rn - a_i, y_flat)
    except np.linalg.LinAlgError as exc:
        raise ValueError(
            "Coupled MRIO Type I system is singular (violates Hawkins-Simon stability)."
        ) from exc
    if not np.all(np.isfinite(x_i_flat)) or (
        np.all(y_flat >= 0.0) and float(np.min(x_i_flat)) < nonneg_tol
    ):
        raise ValueError(
            "Coupled MRIO Type I system violates Hawkins-Simon stability (rho(A_MRIO) >= 1)."
        )
    x_i = np.maximum(x_i_flat, 0.0).reshape(r, n)

    # 2. Build (R*N + R, R*N + R) closed MRIO-SAM system (I - A_SAM)
    m_sys = np.eye(rn + r, dtype=np.float64)
    m_sys[:rn, :rn] -= a_i

    # Upper-right C_H block: producing industries in county r <- household spending of county s
    for row_r in range(r):
        r0, r1 = row_r * n, (row_r + 1) * n
        for col_s in range(r):
            c_rs = propensities[col_s] * (trade_shares[row_r, col_s, :] * pce_shares)
            m_sys[r0:r1, rn + col_s] = -c_rs

    # Lower-left V_H block: resident household income in county r <- workplace earnings in county s
    for row_r in range(r):
        for col_s in range(r):
            c0, c1 = col_s * n, (col_s + 1) * n
            m_sys[rn + row_r, c0:c1] = -(comm_mat[row_r, col_s] * v_mat[col_s])

    rhs_sam = np.zeros(rn + r, dtype=np.float64)
    rhs_sam[:rn] = y_flat
    try:
        z_sam = np.linalg.solve(m_sys, rhs_sam)
    except np.linalg.LinAlgError as exc:
        raise ValueError(
            "Closed MRIO-SAM system is singular (violates Hawkins-Simon stability)."
        ) from exc
    if not np.all(np.isfinite(z_sam)) or (
        np.all(y_flat >= 0.0) and float(np.min(z_sam)) < nonneg_tol
    ):
        raise ValueError(
            "Closed MRIO-SAM system violates Hawkins-Simon stability (rho(A_MRIO_SAM) >= 1)."
        )
    x_sam = np.maximum(z_sam[:rn], 0.0).reshape(r, n)
    return x_i, x_sam


def _solve_mrio_iterative(
    trade_shares: np.ndarray,
    a_dom: np.ndarray,
    comm_mat: np.ndarray,
    v_mat: np.ndarray,
    propensities: np.ndarray,
    pce_shares: np.ndarray,
    y_blocks: np.ndarray,
    *,
    max_iter: int = 250,
    tol: float = 1e-10,
) -> tuple[np.ndarray, np.ndarray]:
    """Matrix-free Neumann fixed-point solver for large multi-county MRIO (R > 8)."""
    # Type I: x_{k+1}[r, i] = y[r, i] + sum_s t[r, s, i] * (A_dom @ x_k[s])[i]
    x_i = y_blocks.copy()
    y_scale = max(float(np.abs(y_blocks).sum()), 1.0)
    converged_i = False
    for _ in range(max_iter):
        ax = x_i @ a_dom.T  # (R, N) where ax[s, :] = A_dom @ x[s, :]
        x_next = y_blocks + np.einsum("rsi,si->ri", trade_shares, ax)
        if not np.all(np.isfinite(x_next)):
            raise ValueError(
                "Iterative MRIO Type I solver diverged (violates Hawkins-Simon stability)."
            )
        if float(np.max(np.abs(x_next - x_i))) <= tol * y_scale:
            x_i = x_next
            converged_i = True
            break
        x_i = x_next
    if not converged_i:
        raise ValueError(
            f"Iterative MRIO Type I solver failed to converge within {max_iter} iterations "
            "(possible Hawkins-Simon stability violation rho >= 1)."
        )
    x_i = np.maximum(x_i, 0.0)

    # Closed MRIO-SAM: couple LODES commuting + household consumption
    x_sam = x_i.copy()
    converged_sam = False
    for _ in range(max_iter):
        ax = x_sam @ a_dom.T  # (R, N)
        # Workplace earnings by county s: earn[s] = v_s . x_sam[s]
        work_earn = np.sum(v_mat * x_sam, axis=1)  # (R,)
        # Resident household income by county h: h_inc = W @ work_earn
        hh_inc = comm_mat @ work_earn  # (R,)
        # Resident household PCE by county s: hh_pce[s] = c_bar[s] * hh_inc[s]
        hh_pce = propensities * hh_inc  # (R,)
        # Inter-county household purchases: sum_s t[r, s, i] * pce_shares[i] * hh_pce[s]
        pce_demand = np.einsum("rsi,s->ri", trade_shares, hh_pce) * pce_shares[None, :]
        x_next = y_blocks + np.einsum("rsi,si->ri", trade_shares, ax) + pce_demand
        if not np.all(np.isfinite(x_next)):
            raise ValueError(
                "Iterative closed MRIO-SAM solver diverged (violates Hawkins-Simon stability)."
            )
        if float(np.max(np.abs(x_next - x_sam))) <= tol * y_scale:
            x_sam = x_next
            converged_sam = True
            break
        x_sam = x_next
    if not converged_sam:
        raise ValueError(
            f"Iterative closed MRIO-SAM solver failed to converge within {max_iter} iterations "
            "(possible Hawkins-Simon stability violation rho >= 1)."
        )
    x_sam = np.maximum(x_sam, 0.0)
    return x_i, x_sam


def solve_mrio_spillovers(
    regionalizer: Regionalizer,
    origin_fips: Sequence[str],
    mrio_fips: Sequence[str],
    sector_code: str,
    direct_output_usd: float,
    *,
    sector_shocks: dict[str, float] | None = None,
    beta_scale: float = 1.0,
    county_model_getter: Callable[[str], RegionalModelData] | None = None,
    propensity_getter: Callable[[RegionalModelData], float] | None = None,
) -> list[CountySpillover]:
    """Solve coupled multi-county MRIO spillovers with LODES8 commuting closure.

    Args:
        regionalizer: Initialized ``Regionalizer`` providing doubly-constrained gravity
            trade shares and LODES8 inter-county commuting matrices.
        origin_fips: One or more 5-digit origin county FIPS codes receiving the direct shock.
        mrio_fips: Additional 5-digit county FIPS codes for spillover tracking.
        sector_code: BEA 402 detail sector code receiving the direct shock.
        direct_output_usd: Total direct output shock magnitude in 2025 USD.
        beta_scale: Gravity distance-decay scale factor (default ``1.0``).
        county_model_getter: Optional cached lookup returning ``RegionalModelData`` for
            a single county FIPS (gravity RPC).
        propensity_getter: Optional function returning a county's 9-bracket income-weighted
            gross-to-PCE consumption propensity ``c_bar``.

    Returns:
        Ordered list of ``CountySpillover`` records (origin counties first, then spillover
        counties), with each county's output decomposed into B2B supply-chain flows
        (``via_supply_chain_output``) and LODES8 commuting + household induced flows
        (``via_commuting_output``).
    """
    if not math.isfinite(beta_scale) or beta_scale <= 0.0:
        raise ValueError(f"beta_scale must be finite and strictly positive, got {beta_scale!r}")

    if sector_shocks is not None:
        clean_shocks: dict[str, float] = {}
        for k, v in sector_shocks.items():
            fv = float(v)
            if not math.isfinite(fv):
                raise ValueError(f"Non-finite shock amount for sector {k!r}: {v!r}")
            if fv > 0.0:
                clean_shocks[str(k).strip()] = fv
        if not clean_shocks:
            return []
    else:
        if not math.isfinite(direct_output_usd):
            raise ValueError(f"direct_output_usd must be finite, got {direct_output_usd!r}")
        if direct_output_usd <= 0.0:
            return []
        clean_shocks = {str(sector_code).strip(): float(direct_output_usd)}

    def _normalize_mrio_fips(raw_list: Sequence[str]) -> list[str]:
        out: list[str] = []
        for f in raw_list:
            code = str(f).strip().zfill(5)
            if code == "11000":
                # DC is a single-county jurisdiction (11000 == 11001)
                out.append("11001")
            elif not code.endswith("000"):
                out.append(code)
        return list(dict.fromkeys(out))

    clean_origin = _normalize_mrio_fips(origin_fips)
    clean_extra = [f for f in _normalize_mrio_fips(mrio_fips) if f not in set(clean_origin)]

    if not clean_origin or not clean_extra:
        return []

    all_fips = list(dict.fromkeys([*clean_origin, *clean_extra]))
    if len(all_fips) < 2:
        return []

    # Dynamically load all states represented in all_fips (supports intra-state & cross-state MRIO)
    if hasattr(regionalizer, "ensure_states_loaded"):
        regionalizer.ensure_states_loaded(all_fips)

    origin_set = set(clean_origin)
    mrio_data = regionalizer.build_mrio_trade_shares(all_fips, beta_scale=beta_scale)
    ordered_fips: list[str] = mrio_data["fips_list"]
    county_names: list[str] = mrio_data["names"]
    codes: list[str] = mrio_data["codes"]
    trade_shares: np.ndarray = mrio_data["trade_shares"]  # (R, R, 402)
    raw_comm: np.ndarray = mrio_data["commuting_shares"]  # (R, R)

    code_to_idx = {c: i for i, c in enumerate(codes)}
    unknown_codes = [c for c in clean_shocks if c not in code_to_idx]
    if unknown_codes:
        raise KeyError(f"Unknown BEA detail sector code: {unknown_codes[0]!r}")

    if propensity_getter is None:
        from opensam.engine.sam import compute_9bracket_household_closure

        def _default_propensity(m: RegionalModelData) -> float:
            return compute_9bracket_household_closure(m).weighted_gross_pce_propensity

        propensity_getter = _default_propensity

    if county_model_getter is None:
        def _default_model_getter(fips: str) -> RegionalModelData:
            return regionalizer.build_regional_io([fips], rpc_method="gravity", beta_scale=beta_scale)

        county_model_getter = _default_model_getter

    r = len(ordered_fips)
    n = len(codes)
    county_models: list[RegionalModelData] = [county_model_getter(f) for f in ordered_fips]

    v_mat = np.vstack([m.labor_income_per_output for m in county_models])  # (R, N)
    propensities = np.array([propensity_getter(m) for m in county_models], dtype=np.float64)
    macro_retentions = np.array([m.commuting_retention_rate for m in county_models], dtype=np.float64)
    comm_mat = _align_commuting_matrix(raw_comm, macro_retentions)

    # Allocate direct output shock(s) across origin county/counties
    origin_positions = [i for i, f in enumerate(ordered_fips) if f in origin_set]
    y_blocks = np.zeros((r, n), dtype=np.float64)
    for scode, leg_usd in clean_shocks.items():
        s_idx = code_to_idx[scode]
        if len(origin_positions) == 1:
            y_blocks[origin_positions[0], s_idx] += leg_usd
        else:
            sec_weights = np.array(
                [max(0.0, float(county_models[p].output[s_idx])) for p in origin_positions],
                dtype=np.float64,
            )
            if float(sec_weights.sum()) <= 0.0:
                sec_weights = np.array(
                    [max(1.0, float(county_models[p].gdp_usd)) for p in origin_positions],
                    dtype=np.float64,
                )
            sec_weights /= float(sec_weights.sum())
            for pos, w in zip(origin_positions, sec_weights, strict=True):
                y_blocks[pos, s_idx] += leg_usd * float(w)

    a_dom = regionalizer.nat.A_dom
    pce_shares = county_models[0].pce_shares

    if r <= _DENSE_COUNTY_THRESHOLD:
        x_i, x_sam = _solve_mrio_dense(
            trade_shares=trade_shares,
            a_dom=a_dom,
            comm_mat=comm_mat,
            v_mat=v_mat,
            propensities=propensities,
            pce_shares=pce_shares,
            y_blocks=y_blocks,
        )
    else:
        x_i, x_sam = _solve_mrio_iterative(
            trade_shares=trade_shares,
            a_dom=a_dom,
            comm_mat=comm_mat,
            v_mat=v_mat,
            propensities=propensities,
            pce_shares=pce_shares,
            y_blocks=y_blocks,
        )

    spillovers: list[CountySpillover] = []
    for pos, (fips, name, c_model) in enumerate(
        zip(ordered_fips, county_names, county_models, strict=True)
    ):
        y_r = y_blocks[pos]
        x_i_r = np.maximum(x_i[pos], y_r)
        x_sc_r = np.maximum(x_i_r - y_r, 0.0)
        x_comm_r = np.maximum(x_sam[pos] - x_i_r, 0.0)
        x_tot_r = y_r + x_sc_r + x_comm_r

        spillovers.append(
            CountySpillover(
                fips=fips,
                name=name,
                is_origin=fips in origin_set,
                output=float(x_tot_r.sum()),
                employment=float(np.dot(x_tot_r, c_model.jobs_per_dollar_output)),
                labor_income=float(np.dot(x_tot_r, c_model.labor_income_per_output)),
                value_added=float(np.dot(x_tot_r, c_model.va_per_output)),
                via_supply_chain_output=float(x_sc_r.sum()),
                via_commuting_output=float(x_comm_r.sum()),
            )
        )

    return spillovers
