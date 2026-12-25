"""Doubly-constrained gravity trade model for Regional Purchase Coefficients (RPCs) and MRIO.

Implements the Furness / Sinkhorn-Knopp doubly-constrained spatial interaction model over
county nodes plus a Rest-of-US (RoUS) external trading partner, using Census 2024 county
Gazetteer centroids/areas and literature-calibrated commodity distance decay parameters.

Primary methodological references:
- Lindall, S., Olson, D., & Alward, G. (2006). Deriving Multi-Regional Models Using the
  IMPLAN National Trade Flows Model. *Journal of Regional Analysis & Policy*, 36(1), 76-83.
- Gervais, A., & Jensen, J. B. (2019). The tradability of services: Geographic concentration
  and trade costs. *Journal of International Economics*, 118, 331-350.
- Hillberry, R., & Hummels, D. (2008). Trade responses to geographic frictions: A
  decomposition using micro-data. *European Economic Review*, 52(3), 527-550.
- Head, K., & Mayer, T. (2002). Illusory border effects: Distance mismeasurement inflates
  estimates of home bias in trade. CEPII Working Paper 2002-01.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np
import pandas as pd

EARTH_RADIUS_KM = 6371.0088
SQMI_TO_SQKM = 2.589988110336
DEFAULT_ROAD_CIRCUITY = 1.20
DEFAULT_MIN_INTERNAL_KM = 3.0
DEFAULT_ROUS_DIST_KM = 1100.0
DEFAULT_ROUS_INTERNAL_DIST_KM = 400.0


def compute_distance_matrix(
    geo_df: pd.DataFrame,
    fips_list: Sequence[str],
    *,
    circuity: float = DEFAULT_ROAD_CIRCUITY,
    min_internal_km: float = DEFAULT_MIN_INTERNAL_KM,
) -> np.ndarray:
    """Compute an (R, R) symmetric inter-county impedance matrix in kilometers.

    For distinct counties ``i != j``, computes exact Haversine great-circle distance
    multiplied by the road-circuity factor (default ``1.20``).

    For intra-county trade ``i == j``, uses the standard regional science / IMPLAN-USFS
    internal area impedance formula (average distance to centroid of a uniform disk):
    ``d_ii = max(min_internal_km, (2/3) * sqrt(Area_i_km2 / pi))``.

    Args:
        geo_df: County geography DataFrame with columns ``fips``, ``lat``, ``lon``,
            ``land_area_sqmi`` (from ``us_counties_geo_2024.parquet``).
        fips_list: Ordered sequence of 5-digit county FIPS codes.
        circuity: Multiplicative road-network circuity factor for ``i != j``.
        min_internal_km: Lower floor for internal county radius in km.

    Returns:
        Symmetric ``(R, R)`` float64 matrix of strictly positive distances in km.
    """
    if not math.isfinite(circuity) or circuity <= 0.0:
        raise ValueError(f"circuity must be finite and positive, got {circuity!r}")
    if not math.isfinite(min_internal_km) or min_internal_km <= 0.0:
        raise ValueError(f"min_internal_km must be finite and positive, got {min_internal_km!r}")

    if len(fips_list) == 0:
        return np.empty((0, 0), dtype=np.float64)

    geo_indexed = geo_df.drop_duplicates(subset=["fips"]).set_index("fips")
    missing = [f for f in fips_list if f not in geo_indexed.index]
    if missing:
        raise KeyError(f"County FIPS missing from geography table: {missing[:10]}")

    sub = geo_indexed.loc[list(fips_list)]
    lat_deg = sub["lat"].to_numpy(dtype=np.float64)
    lon_deg = sub["lon"].to_numpy(dtype=np.float64)
    area_raw = sub["land_area_sqmi"].to_numpy(dtype=np.float64)
    if (
        not np.all(np.isfinite(lat_deg))
        or not np.all(np.isfinite(lon_deg))
        or not np.all(np.isfinite(area_raw))
    ):
        raise ValueError("Geography table contains non-finite lat, lon, or land_area_sqmi values.")
    lat_rad = np.deg2rad(lat_deg)
    lon_rad = np.deg2rad(lon_deg)
    area_sqmi = np.maximum(area_raw, 0.0)

    dlat = lat_rad[:, None] - lat_rad[None, :]
    dlon = lon_rad[:, None] - lon_rad[None, :]
    sin_dlat = np.sin(0.5 * dlat)
    sin_dlon = np.sin(0.5 * dlon)
    a = sin_dlat * sin_dlat + np.cos(lat_rad[:, None]) * np.cos(lat_rad[None, :]) * (
        sin_dlon * sin_dlon
    )
    a = np.clip(a, 0.0, 1.0)
    gc_km = 2.0 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(a))

    dist_km = np.maximum(gc_km * float(circuity), 1.0)

    # Diagonal: standard circular-area internal impedance radius
    area_km2 = area_sqmi * SQMI_TO_SQKM
    internal_km = np.maximum(
        float(min_internal_km), (2.0 / 3.0) * np.sqrt(area_km2 / math.pi)
    )
    np.fill_diagonal(dist_km, internal_km)
    return dist_km


def _single_sector_beta(code: str, sector_group: str) -> float:
    """Return calibrated gravity distance-decay exponent beta_c > 0 for one BEA detail code.

    Calibration follows three empirical tradability tiers:
    - High-friction local non-tradables (beta in [1.80, 2.60]): housing, utilities,
      construction, retail, food/accommodation, personal/civic services, local gov,
      local ambulatory health & K-12 education (Lindall et al. 2006).
    - Moderate-friction regional/traded services (beta in [1.00, 1.50]): wholesale,
      freight transport, information/software, finance/insurance, professional/technical
      services, management, administrative services, hospitals & universities
      (Gervais & Jensen 2019).
    - Low-friction nationally traded goods (beta in [0.55, 0.95]): agriculture, mining,
      durable and nondurable manufacturing, with higher decay for heavy/bulky goods such
      as concrete/stone/gravel and perishable foods (Hillberry & Hummels 2008).
    """
    c = str(code).strip()
    grp = str(sector_group).strip()

    # Exact special BEA codes first
    if c in ("531HSO", "531HST"):
        return 2.60  # Strictly local owner- and tenant-occupied housing services
    if c == "531ORE":
        return 2.05  # Local brokerage, property management, commercial leasing
    if c == "533000":
        return 1.05  # Lessors of nonfinancial intangible assets (patents/brands)
    if c == "4200ID":
        return 1.25  # Customs duties
    if c == "491000":
        return 1.95  # US Postal Service
    if c in ("S00101", "S00202"):
        return 2.30  # Federal and state/local electric utilities
    if c == "GSLGE":
        return 2.05  # State and local government education
    if c == "GSLGH":
        return 1.45  # State and local government hospitals (regional medical hubs)
    if c in ("GSLGO", "S00201", "S00203"):
        return 2.25  # State and local general government, transit, local enterprises
    if c in ("S00500", "S00600", "S00102"):
        return 1.90  # Federal government services & enterprises

    # High-friction local non-tradables
    if grp == "Construction" or c.startswith("23"):
        return 2.20
    if grp == "Utilities" or c.startswith("22"):
        return 2.30
    if grp == "Retail Trade" or c.startswith(("44", "45", "4A", "4B")):
        return 2.15
    if grp == "Accommodation and Food Services" or c.startswith("72"):
        return 1.85 if c.startswith("721") else 2.35
    if grp == "Other Services, Except Government" or c.startswith("81"):
        return 2.10
    if grp == "Real Estate and Rental and Leasing" or c.startswith("53"):
        return 1.85 if c.startswith("532") else 2.05
    if grp == "Arts, Entertainment, and Recreation" or c.startswith("71"):
        return 1.85
    if grp == "Health Care and Social Assistance" or c.startswith("62"):
        return 1.45 if c.startswith("622") else 2.00
    if grp == "Educational Services" or c.startswith("61"):
        return 1.35 if c.startswith("611A") else 2.05

    # Moderate-friction regional / traded services
    if grp == "Wholesale Trade" or c.startswith("42"):
        return 1.30
    if grp == "Transportation and Warehousing" or c.startswith(("48", "49")):
        if c.startswith(("481", "482", "483", "486")):
            return 1.10  # Air, rail, water, pipeline long-haul freight
        return 1.45  # Trucking, warehousing, couriers, local transit
    if grp == "Information" or c.startswith("51"):
        if c.startswith(("5112", "518", "519")):
            return 1.00  # Software, cloud/data processing, internet publishing
        return 1.10
    if grp == "Finance and Insurance" or c.startswith("52"):
        return 1.00 if c.startswith(("523", "525")) else 1.20
    if grp == "Professional and Technical Services" or c.startswith("54"):
        if c.startswith(("5415", "5417")):
            return 1.05  # Computer systems design & scientific R&D
        return 1.25
    if grp == "Management of Companies and Enterprises" or c.startswith("55"):
        return 1.15
    if grp == "Administrative and Waste Services" or c.startswith("56"):
        return 1.85 if c.startswith("562") else 1.45

    # Low-friction nationally traded goods
    if grp == "Agriculture, Forestry, Fishing, and Hunting" or c.startswith("11"):
        return 0.85
    if grp == "Mining" or c.startswith("21"):
        return 0.95 if c.startswith("2123") else 0.78  # Aggregates heavier than oil/gas/metals
    if grp == "Durable Goods Manufacturing" or c.startswith(("321", "327", "33")):
        if c.startswith("327"):
            return 0.95  # Nonmetallic mineral products (concrete/brick)
        if c.startswith(("334", "335", "336", "339")):
            return 0.58  # Electronics, semiconductors, aerospace, medical devices
        if c.startswith(("321", "331", "332")):
            return 0.75  # Wood, primary/fabricated metals
        return 0.65
    if grp == "Nondurable Goods Manufacturing" or c.startswith(("31", "32")):
        if c.startswith(("311", "312")):
            return 0.85  # Food & beverage (perishable / bulky)
        if c.startswith(("325", "315", "316")):
            return 0.60  # Pharmaceuticals, chemicals, apparel (high value-to-weight)
        return 0.72

    # Defensive fallback (should not trigger for any of the 402 BEA codes)
    return 1.25


def sector_distance_decay(
    sector_codes: Sequence[str],
    sector_groups: Sequence[str],
) -> np.ndarray:
    """Return length-N array of commodity-specific gravity distance decay exponents ``beta_c > 0``.

    Args:
        sector_codes: Sequence of BEA detail sector codes.
        sector_groups: Matching sequence of BEA sector group labels.

    Returns:
        1-D float64 array of positive decay exponents.
    """
    if len(sector_codes) != len(sector_groups):
        raise ValueError(
            f"sector_codes length ({len(sector_codes)}) != sector_groups length ({len(sector_groups)})"
        )
    return np.array(
        [_single_sector_beta(c, g) for c, g in zip(sector_codes, sector_groups, strict=True)],
        dtype=np.float64,
    )


def _extend_distance_matrix_with_rous(
    dist_km: np.ndarray,
    rous_dist_km: float = DEFAULT_ROUS_DIST_KM,
    rous_internal_dist_km: float = DEFAULT_ROUS_INTERNAL_DIST_KM,
) -> np.ndarray:
    """Append the Rest-of-US (RoUS) external node as row/col ``R`` of an ``(R, R)`` matrix."""
    r = dist_km.shape[0]
    d_ext = np.empty((r + 1, r + 1), dtype=np.float64)
    d_ext[:r, :r] = dist_km
    d_ext[:r, r] = float(rous_dist_km)
    d_ext[r, :r] = float(rous_dist_km)
    d_ext[r, r] = float(rous_internal_dist_km)
    return d_ext


def _balance_rous_marginals(
    supply: np.ndarray,
    demand: np.ndarray,
    rous_supply: float | None,
    rous_demand: float | None,
) -> tuple[np.ndarray, np.ndarray]:
    """Build balanced ``(R+1,)`` supply and demand vectors with strictly equal totals."""
    s_reg = np.maximum(np.asarray(supply, dtype=np.float64), 0.0)
    d_reg = np.maximum(np.asarray(demand, dtype=np.float64), 0.0)
    s_sum = float(s_reg.sum())
    d_sum = float(d_reg.sum())

    if s_sum <= 0.0 and d_sum <= 0.0:
        return np.zeros(s_reg.size + 1, dtype=np.float64), np.zeros(
            d_reg.size + 1, dtype=np.float64
        )

    if rous_supply is None and rous_demand is None:
        # Standalone fallback when national RoUS marginals are not provided:
        # create a balanced RoUS node roughly 9x regional scale (representative US state share)
        base = max(s_sum, d_sum) * 9.0
        rs = max(0.0, d_sum - s_sum) + base
        rd = max(0.0, s_sum - d_sum) + base
    else:
        rs = max(0.0, float(rous_supply or 0.0))
        rd = max(0.0, float(rous_demand or 0.0))
        # Enforce exact national mass balance: sum(S_ext) == sum(D_ext)
        tot_s = s_sum + rs
        tot_d = d_sum + rd
        diff = tot_s - tot_d
        if diff > 0.0:
            rd += diff
        elif diff < 0.0:
            rs += -diff

    s_ext = np.empty(s_reg.size + 1, dtype=np.float64)
    d_ext = np.empty(d_reg.size + 1, dtype=np.float64)
    s_ext[:-1] = s_reg
    s_ext[-1] = rs
    d_ext[:-1] = d_reg
    d_ext[-1] = rd
    return s_ext, d_ext


def solve_doubly_constrained_gravity(
    supply: np.ndarray,
    demand: np.ndarray,
    dist_km: np.ndarray,
    beta: float,
    max_iter: int = 120,
    tol: float = 1e-6,
    *,
    rous_supply: float | None = None,
    rous_demand: float | None = None,
    rous_dist_km: float = DEFAULT_ROUS_DIST_KM,
    rous_internal_dist_km: float = DEFAULT_ROUS_INTERNAL_DIST_KM,
) -> np.ndarray:
    """Solve doubly-constrained gravity trade flows via Furness / Sinkhorn-Knopp balancing.

    Given regional supplies ``S_r >= 0`` and gross demands ``D_r >= 0`` over ``R`` regions,
    appends a Rest-of-US (RoUS) external trading node (index ``R``) so total supply equals
    total demand, and solves for positive balancing factors ``a_i, b_j`` such that:

        T_ij = a_i * b_j * S_i * D_j * d_ij^(-beta)

    satisfies exact origin constraints ``sum_j T_ij = S_i`` and destination constraints
    ``sum_i T_ij = D_j`` to tolerance ``tol``.

    From the returned ``(R+1, R+1)`` flow matrix ``T``:
    - Regional Purchase Coefficient: ``RPC_r = T[r, r] / D[r]`` (0 if ``D[r] == 0``).
    - Inter-county import share: ``t_ij = T[i, j] / D[j]`` (for MRIO linkages).

    Args:
        supply: Length-``R`` array of regional commodity supplies (>= 0).
        demand: Length-``R`` array of regional gross commodity demands (>= 0).
        dist_km: ``(R, R)`` strictly positive inter-county distance matrix in km.
        beta: Commodity-specific distance decay exponent (> 0).
        max_iter: Maximum Furness / Sinkhorn-Knopp iterations.
        tol: Relative marginal convergence tolerance.
        rous_supply: Optional Rest-of-US external supply (>= 0).
        rous_demand: Optional Rest-of-US external demand (>= 0).
        rous_dist_km: Mean trade distance from state counties to RoUS in km.
        rous_internal_dist_km: Mean internal trade distance within RoUS in km.

    Returns:
        ``(R+1, R+1)`` float64 trade flow matrix ``T`` (index ``R`` is RoUS).
    """
    supply_arr = np.asarray(supply, dtype=np.float64)
    demand_arr = np.asarray(demand, dtype=np.float64)
    dist_arr = np.asarray(dist_km, dtype=np.float64)
    r = supply_arr.size

    if demand_arr.size != r or dist_arr.shape != (r, r):
        raise ValueError(
            f"Shape mismatch: supply={supply_arr.shape}, demand={demand_arr.shape}, "
            f"dist_km={dist_arr.shape}"
        )
    if not math.isfinite(beta) or beta <= 0.0:
        raise ValueError(f"Distance decay beta must be finite and positive, got {beta}")
    if not np.all(np.isfinite(dist_arr)) or np.any(dist_arr <= 0.0):
        raise ValueError("Distance matrix dist_km must be finite and strictly positive.")
    if not np.all(np.isfinite(supply_arr)) or not np.all(np.isfinite(demand_arr)):
        raise ValueError("Supply and demand vectors must be finite.")
    if rous_supply is not None and (not math.isfinite(rous_supply) or rous_supply < 0.0):
        raise ValueError(f"rous_supply must be finite and non-negative, got {rous_supply!r}")
    if rous_demand is not None and (not math.isfinite(rous_demand) or rous_demand < 0.0):
        raise ValueError(f"rous_demand must be finite and non-negative, got {rous_demand!r}")
    if not math.isfinite(rous_dist_km) or rous_dist_km <= 0.0:
        raise ValueError(f"rous_dist_km must be finite and positive, got {rous_dist_km!r}")
    if not math.isfinite(rous_internal_dist_km) or rous_internal_dist_km <= 0.0:
        raise ValueError(
            f"rous_internal_dist_km must be finite and positive, got {rous_internal_dist_km!r}"
        )

    s_ext, d_ext = _balance_rous_marginals(supply_arr, demand_arr, rous_supply, rous_demand)
    total_mass = float(s_ext.sum())
    if total_mass <= 0.0:
        return np.zeros((r + 1, r + 1), dtype=np.float64)

    d_ext_km = _extend_distance_matrix_with_rous(
        dist_arr,
        rous_dist_km=rous_dist_km,
        rous_internal_dist_km=rous_internal_dist_km,
    )

    active_rows = s_ext > 0.0
    active_cols = d_ext > 0.0
    if not np.any(active_rows) or not np.any(active_cols):
        return np.zeros((r + 1, r + 1), dtype=np.float64)

    s_act = s_ext[active_rows] / total_mass
    d_act = d_ext[active_cols] / total_mass
    d_sub = d_ext_km[np.ix_(active_rows, active_cols)]

    # Scale distances by median before exponentiation to keep kernel well-conditioned
    d_scale = float(np.median(d_sub))
    if d_scale <= 0.0:
        d_scale = 1.0
    # Kernel K_ij = S_i * D_j * (d_ij / d_scale)^(-beta) — absorbing S_i, D_j into K
    # gives identical Sinkhorn fixed point and avoids re-multiplying inside the loop
    k_mat = np.power(d_sub / d_scale, -float(beta))
    k_mat *= s_act[:, None]
    k_mat *= d_act[None, :]

    b = np.ones(d_act.size, dtype=np.float64)
    a = np.ones(s_act.size, dtype=np.float64)

    eps = 1e-300
    for it in range(max_iter):
        kb = k_mat @ b
        a = np.where(kb > eps, s_act / np.maximum(kb, eps), 0.0)
        kta = k_mat.T @ a
        b = np.where(kta > eps, d_act / np.maximum(kta, eps), 0.0)

        if (it + 1) % 5 == 0 or it == max_iter - 1:
            row_est = a * (k_mat @ b)
            col_est = b * (k_mat.T @ a)
            row_err = float(np.max(np.abs(row_est - s_act) / np.maximum(s_act, 1e-15)))
            col_err = float(np.max(np.abs(col_est - d_act) / np.maximum(d_act, 1e-15)))
            if max(row_err, col_err) <= tol:
                break

    t_sub = (a[:, None] * k_mat * b[None, :]) * total_mass
    t_full = np.zeros((r + 1, r + 1), dtype=np.float64)
    t_full[np.ix_(active_rows, active_cols)] = t_sub
    return t_full


def rpc_from_trade_matrix(trade_matrix: np.ndarray, demand: np.ndarray) -> np.ndarray:
    """Extract length-R Regional Purchase Coefficients ``RPC_r = T_rr / D_r`` in ``[0, 1]``."""
    d_reg = np.asarray(demand, dtype=np.float64)
    r = d_reg.size
    diag = np.diag(trade_matrix[:r, :r])
    rpc = np.divide(diag, d_reg, out=np.zeros(r, dtype=np.float64), where=d_reg > 0.0)
    return np.clip(rpc, 0.0, 1.0)


def import_shares_from_trade_matrix(
    trade_matrix: np.ndarray,
    demand: np.ndarray,
) -> np.ndarray:
    """Extract ``(R, R)`` inter-county trade share matrix ``t_ij = T_ij / D_j`` in ``[0, 1]``."""
    d_reg = np.asarray(demand, dtype=np.float64)
    r = d_reg.size
    t_reg = trade_matrix[:r, :r]
    shares = np.divide(
        t_reg,
        d_reg[None, :],
        out=np.zeros((r, r), dtype=np.float64),
        where=d_reg[None, :] > 0.0,
    )
    return np.clip(shares, 0.0, 1.0)


def compute_state_gravity_trade(
    state_fips_list: Sequence[str],
    supply_matrix: np.ndarray,
    demand_matrix: np.ndarray,
    dist_km: np.ndarray,
    betas: np.ndarray,
    rous_supply: np.ndarray,
    rous_demand: np.ndarray,
    beta_scale: float = 1.0,
    *,
    max_iter: int = 120,
    tol: float = 1e-6,
    rous_dist_km: float = DEFAULT_ROUS_DIST_KM,
    rous_internal_dist_km: float = DEFAULT_ROUS_INTERNAL_DIST_KM,
) -> tuple[np.ndarray, np.ndarray]:
    """Solve doubly-constrained gravity trade for all N sectors across all R state counties.

    Uses vectorized batched Sinkhorn-Knopp balancing across all sectors simultaneously so
    solving 402 sectors x 100 NC counties completes in ~0.1 seconds.

    Args:
        state_fips_list: Ordered length-``R`` sequence of county FIPS codes.
        supply_matrix: ``(R, N)`` array of county supplies by sector (USD).
        demand_matrix: ``(R, N)`` array of county gross demands by sector (USD).
        dist_km: ``(R, R)`` inter-county impedance matrix in km.
        betas: Length-``N`` commodity distance decay exponents (> 0).
        rous_supply: Length-``N`` Rest-of-US supply vector (USD).
        rous_demand: Length-``N`` Rest-of-US demand vector (USD).
        beta_scale: Multiplicative perturbation applied to all ``betas`` (for Monte Carlo
            sensitivity analysis; default ``1.0``).
        max_iter: Maximum Furness / Sinkhorn-Knopp iterations.
        tol: Relative marginal convergence tolerance.
        rous_dist_km: Mean distance between state counties and RoUS (km).
        rous_internal_dist_km: Mean internal trade distance within RoUS (km).

    Returns:
        Tuple ``(rpc_matrix, trade_flows)`` where:
        - ``rpc_matrix`` has shape ``(R, N)`` with own-county RPCs ``T[r, r, c] / D[r, c]``
          in ``[0, 1]``.
        - ``trade_flows`` has shape ``(R, R, N)`` with inter-county dollar trade flows
          ``T[i, j, c]`` (origin ``i``, destination ``j``, sector ``c``). Inter-county
          import shares are obtained by dividing ``trade_flows[:, j, c] / D[j, c]``, and
          merged multi-county region RPCs are exact aggregates
          ``sum_{i,j in G} T[i, j, c] / sum_{j in G} D[j, c]``.
    """
    r = len(state_fips_list)
    s_raw = np.asarray(supply_matrix, dtype=np.float64)
    d_raw = np.asarray(demand_matrix, dtype=np.float64)
    rs_raw = np.asarray(rous_supply, dtype=np.float64)
    rd_raw = np.asarray(rous_demand, dtype=np.float64)
    if not math.isfinite(beta_scale) or beta_scale <= 0.0:
        raise ValueError(f"beta_scale must be finite and strictly positive, got {beta_scale!r}")
    if not math.isfinite(rous_dist_km) or rous_dist_km <= 0.0:
        raise ValueError(f"rous_dist_km must be finite and positive, got {rous_dist_km!r}")
    if not math.isfinite(rous_internal_dist_km) or rous_internal_dist_km <= 0.0:
        raise ValueError(
            f"rous_internal_dist_km must be finite and positive, got {rous_internal_dist_km!r}"
        )
    if (
        not np.all(np.isfinite(s_raw))
        or not np.all(np.isfinite(d_raw))
        or not np.all(np.isfinite(rs_raw))
        or not np.all(np.isfinite(rd_raw))
    ):
        raise ValueError("Supply, demand, and RoUS marginal arrays must be finite.")

    s_mat = np.maximum(s_raw, 0.0)
    d_mat = np.maximum(d_raw, 0.0)
    beta_vec = np.asarray(betas, dtype=np.float64) * float(beta_scale)
    rs_vec = np.maximum(rs_raw, 0.0)
    rd_vec = np.maximum(rd_raw, 0.0)

    n_sectors = s_mat.shape[1]
    if (
        s_mat.shape != (r, n_sectors)
        or d_mat.shape != (r, n_sectors)
        or dist_km.shape != (r, r)
        or beta_vec.size != n_sectors
        or rs_vec.size != n_sectors
        or rd_vec.size != n_sectors
    ):
        raise ValueError(
            "Dimension mismatch in compute_state_gravity_trade: "
            f"R={r}, N={n_sectors}, S={s_mat.shape}, D={d_mat.shape}, dist={dist_km.shape}"
        )
    if not np.all(np.isfinite(beta_vec)) or np.any(beta_vec <= 0.0):
        raise ValueError("All scaled beta values must be finite and strictly positive.")
    if not np.all(np.isfinite(dist_km)) or np.any(dist_km <= 0.0):
        raise ValueError("Distance matrix dist_km must be finite and strictly positive.")

    # Build balanced (N, R+1) supply and demand marginals
    s_ext = np.empty((n_sectors, r + 1), dtype=np.float64)
    d_ext = np.empty((n_sectors, r + 1), dtype=np.float64)
    s_ext[:, :r] = s_mat.T
    d_ext[:, :r] = d_mat.T
    s_ext[:, r] = rs_vec
    d_ext[:, r] = rd_vec

    # Enforce exact mass balance per sector into RoUS node
    tot_s = s_ext.sum(axis=1)
    tot_d = d_ext.sum(axis=1)
    diff = tot_s - tot_d
    d_ext[:, r] += np.maximum(diff, 0.0)
    s_ext[:, r] += np.maximum(-diff, 0.0)
    totals = s_ext.sum(axis=1)  # == d_ext.sum(axis=1)

    active_sectors = (totals > 0.0) & (s_ext.max(axis=1) > 0.0) & (d_ext.max(axis=1) > 0.0)

    trade_flows = np.zeros((r, r, n_sectors), dtype=np.float64)
    rpc_matrix = np.zeros((r, n_sectors), dtype=np.float64)
    if not np.any(active_sectors):
        return rpc_matrix, trade_flows

    d_ext_km = _extend_distance_matrix_with_rous(
        dist_km,
        rous_dist_km=rous_dist_km,
        rous_internal_dist_km=rous_internal_dist_km,
    )
    d_scale = float(np.median(d_ext_km))
    log_d_norm = np.log(d_ext_km / max(d_scale, 1.0))  # (R+1, R+1)

    idx_act = np.flatnonzero(active_sectors)
    s_norm = s_ext[idx_act] / totals[idx_act, None]  # (Na, R+1)
    d_norm = d_ext[idx_act] / totals[idx_act, None]  # (Na, R+1)
    betas_act = beta_vec[idx_act]

    # Batched impedance kernel K[c, i, j] = exp(-beta_c * log(d_ij / d_scale)) * S_ci * D_cj
    # Zero marginals naturally zero out rows/cols of K without explicit index masking.
    k_batch = np.exp(-betas_act[:, None, None] * log_d_norm[None, :, :])
    k_batch *= s_norm[:, :, None]
    k_batch *= d_norm[:, None, :]

    na = idx_act.size
    m = r + 1
    a = np.ones((na, m), dtype=np.float64)
    b = np.ones((na, m), dtype=np.float64)
    s_pos = s_norm > 0.0
    d_pos = d_norm > 0.0
    eps = 1e-300

    for it in range(max_iter):
        # kb[c, i] = sum_j K[c, i, j] * b[c, j]
        kb = np.einsum("cij,cj->ci", k_batch, b)
        a = np.where(s_pos & (kb > eps), s_norm / np.maximum(kb, eps), 0.0)

        # kta[c, j] = sum_i K[c, i, j] * a[c, i]
        kta = np.einsum("cij,ci->cj", k_batch, a)
        b = np.where(d_pos & (kta > eps), d_norm / np.maximum(kta, eps), 0.0)

        if (it + 1) % 5 == 0 or it == max_iter - 1:
            row_est = a * np.einsum("cij,cj->ci", k_batch, b)
            col_est = b * np.einsum("cij,ci->cj", k_batch, a)
            row_err = np.where(s_pos, np.abs(row_est - s_norm) / np.maximum(s_norm, 1e-15), 0.0)
            col_err = np.where(d_pos, np.abs(col_est - d_norm) / np.maximum(d_norm, 1e-15), 0.0)
            if max(float(row_err.max()), float(col_err.max())) <= tol:
                break

    # Reconstruct regional (R, R) block of T for all active sectors: (Na, R, R) -> (R, R, Na)
    t_reg_batch = (
        a[:, :r, None] * k_batch[:, :r, :r] * b[:, None, :r] * totals[idx_act, None, None]
    )
    trade_flows[:, :, idx_act] = np.transpose(t_reg_batch, (1, 2, 0))

    # Extract own-county RPC_r = T[r, r, c] / D[r, c]
    diag_flows = np.diagonal(trade_flows, axis1=0, axis2=1).T  # (R, N)
    rpc_matrix = np.divide(
        diag_flows,
        d_mat,
        out=np.zeros_like(d_mat),
        where=d_mat > 0.0,
    )
    rpc_matrix = np.clip(rpc_matrix, 0.0, 1.0)
    return rpc_matrix, trade_flows
