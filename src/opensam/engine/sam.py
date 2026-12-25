"""9-Bracket Social Accounting Matrix (SAM) Regional Impact Engine for OpenSAM.

Closes the 402-sector regionalized Leontief model with 9 Census ACS 5-Year 2024
household income brackets, constructing an explicit ``(402 + 9) x (402 + 9)`` closed
SAM matrix ``A_SAM`` and its exact multiplier inverse ``M_SAM = (I - A_SAM)^(-1)``.

Key methodological features:
- **9 ACS 2024 Household Income Brackets**: ``<15k``, ``15-30k``, ``30-40k``,
  ``40-50k``, ``50-75k``, ``75-100k``, ``100-150k``, ``150-200k``, ``200k+`` with
  bracket income weights reconciled directly to county/regional ACS ``agg_household_income``.
- **Empirical Disposable MPC & Tax Leakage Gradient**: Subtracts county-specific BEA
  ``CAINC5N`` social insurance rate plus bracket-specific IRS SOI/CBO effective federal
  and state personal income taxes, then applies empirical BLS Consumer Expenditure Survey
  / Dynan-Skinner-Zeldes (2004) disposable MPCs (``0.92`` in ``<15k`` down to ``0.55``
  in ``200k+``).
- **LODES8 2024 Joint Union Commuting Retention**: Scales industry-to-resident-household
  labor income by exact single-county or multi-county union LODES8 2024 commuting
  retention (internalizing cross-commuters inside multi-county metros such as Wake +
  Durham + Orange).
- **Full Stack Integration**: Fiscal impacts (50 states + DC), EPA USEEIO v1.3.0 carbon
  satellite, Defourny-Thorbecke (1984) Structural Path Analysis, suppression-calibrated
  Monte Carlo 90% uncertainty bands, 4-method RPC comparison, and coupled multi-county
  MRIO spillovers.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from opensam.engine.decomposition import (
    extract_supply_chain_paths,
    load_county_suppression_shares,
    run_monte_carlo_uq,
)
from opensam.engine.environment import EnvironmentSatellite
from opensam.engine.fiscal import (
    estimate_fiscal_impact,
    get_state_tax_profile,
    state_abbr_from_fips,
)
from opensam.engine.margins import get_margin_split, unmargin_purchaser_shock
from opensam.engine.mrio import solve_mrio_spillovers
from opensam.engine.regionalize import (
    STATE_FIPS_TO_ABBR,
    Regionalizer,
    RegionalModelData,
    _spectral_radius_nonneg,
    get_regionalizer,
)
from opensam.schemas import (
    CountySpillover,
    ImpactBreakdown,
    RPCMethod,
    RPCMethodComparison,
    SectorImpact,
    ShockRequest,
    ShockResult,
    SupplyChainPath,
)

# Canonical 9 ACS 5-Year 2024 household income brackets
ACS_BRACKET_LABELS: tuple[str, ...] = (
    "<15k",
    "15-30k",
    "30-40k",
    "40-50k",
    "50-75k",
    "75-100k",
    "100-150k",
    "150-200k",
    "200k+",
)

# Baseline bracket midpoints (USD) reconciled to ACS B19025 agg_household_income via 200k+ tail
ACS_BRACKET_MIDPOINTS_USD = np.array(
    [9_000.0, 22_500.0, 35_000.0, 45_000.0, 62_500.0, 87_500.0, 125_000.0, 175_000.0, 300_000.0],
    dtype=np.float64,
)

# Empirical Marginal Propensity to Consume (MPC) out of disposable income by bracket
# Grounded in BLS Consumer Expenditure Survey & Dynan, Skinner & Zeldes (2004, JPE)
BRACKET_DISPOSABLE_MPC = np.array(
    [0.92, 0.90, 0.88, 0.85, 0.81, 0.78, 0.72, 0.64, 0.55],
    dtype=np.float64,
)

# Effective federal personal income tax rates on gross labor income by ACS bracket
# Grounded in IRS SOI TY2022-2024 & CBO Distribution of Household Income
BRACKET_FED_IIT_RATES = np.array(
    [0.005, 0.015, 0.030, 0.045, 0.065, 0.088, 0.115, 0.145, 0.210],
    dtype=np.float64,
)

# Relative state IIT progressivity multipliers across brackets (reflecting standard deductions)
BRACKET_STATE_IIT_MULTIPLIERS = np.array(
    [0.15, 0.35, 0.60, 0.78, 0.92, 1.02, 1.12, 1.20, 1.30],
    dtype=np.float64,
)

# Census ACS 5-Year 2024 US median household income benchmark (USD)
US_MEDIAN_HOUSEHOLD_INCOME_2024: float = 80_610.0

ALL_RPC_METHODS: tuple[RPCMethod, ...] = ("gravity", "flq", "aflq", "slq")


@dataclass(frozen=True)
class HouseholdClosureParams:
    """Calibrated 9-bracket ACS household income, tax-leakage, and MPC parameters."""

    bracket_labels: tuple[str, ...]
    household_shares: np.ndarray  # (9,) share of households in each bracket
    income_weights: np.ndarray  # (9,) reconciled share of aggregate income in each bracket
    bracket_mean_incomes: np.ndarray  # (9,) reconciled mean household income per bracket (USD)
    disposable_shares: np.ndarray  # (9,) disposable income / gross labor income per bracket
    disposable_mpc: np.ndarray  # (9,) MPC out of disposable income per bracket
    gross_pce_propensity: np.ndarray  # (9,) total PCE / gross labor income per bracket
    weighted_disposable_mpc: float  # Income-weighted disposable MPC
    weighted_gross_pce_propensity: float  # Income-weighted PCE / gross labor income
    eff_consumption_row: np.ndarray  # (402,) resident PCE per $1 industry output


@dataclass
class ClosedSAMSystem:
    """Cached ``(402 + 9) x (402 + 9)`` closed regional SAM system and its exact inverse."""

    model: RegionalModelData
    household_closure: HouseholdClosureParams
    A_sam: np.ndarray  # (411, 411) closed SAM direct coefficients
    M_sam: np.ndarray  # (411, 411) exact inverse (I - A_SAM)^(-1)
    spectral_radius_sam: float


def compute_9bracket_household_closure(model: RegionalModelData) -> HouseholdClosureParams:
    """Calibrate 9-bracket ACS 2024 household income weights, tax leakages, and MPCs.

    Reconciles bracket midpoints (``$9k`` through ``$175k`` plus open-ended ``$200k+``)
    to exact ACS ``agg_household_income`` by solving for the implied ``$200k+`` tail mean,
    subtracts county-specific BEA ``CAINC5N`` social insurance plus bracket-specific
    federal and state effective personal income taxes, and applies BLS/Dynan-Skinner-Zeldes
    disposable MPCs.
    """
    raw_counts = np.asarray(model.household_bracket_counts, dtype=np.float64)
    if not np.all(np.isfinite(raw_counts)):
        raise ValueError("household_bracket_counts must contain finite numbers.")
    counts = np.maximum(raw_counts, 0.0)
    if counts.size != len(ACS_BRACKET_LABELS):
        raise ValueError(
            f"Expected {len(ACS_BRACKET_LABELS)} household brackets, got {counts.size}"
        )

    tot_hh = float(counts.sum())
    if tot_hh > 0.0:
        hh_shares = counts / tot_hh
    else:
        hh_shares = np.full(counts.size, 1.0 / counts.size, dtype=np.float64)

    means = ACS_BRACKET_MIDPOINTS_USD.copy()
    agg_inc = float(model.agg_household_income_usd)
    if not math.isfinite(agg_inc):
        raise ValueError(f"agg_household_income_usd must be finite, got {agg_inc!r}")

    if tot_hh > 0.0:
        lower8_inc = float(np.dot(counts[:8], means[:8]))
        if agg_inc > lower8_inc and counts[8] > 0.0:
            implied_top = (agg_inc - lower8_inc) / float(counts[8])
            means[8] = float(np.clip(implied_top, 210_000.0, 650_000.0))

        bracket_inc = counts * means
        raw_total = float(bracket_inc.sum())
        if raw_total > 0.0:
            if agg_inc > 0.0 and abs(raw_total - agg_inc) / agg_inc > 1e-6:
                scale = agg_inc / raw_total
                means = means * scale
                bracket_inc = counts * means
            inc_weights = bracket_inc / float(bracket_inc.sum())
        else:
            inc_weights = hh_shares.copy()
    else:
        inc_weights = hh_shares.copy()

    # Bracket-specific effective tax & social insurance leakages
    raw_soc = float(model.effective_social_ins_rate)
    if not math.isfinite(raw_soc):
        raise ValueError(
            f"effective_social_ins_rate must be finite, got {model.effective_social_ins_rate!r}"
        )
    raw_comm = float(model.commuting_retention_rate)
    if not math.isfinite(raw_comm) or not (0.0 <= raw_comm <= 1.0):
        raise ValueError(
            f"commuting_retention_rate must be finite in [0, 1], got {model.commuting_retention_rate!r}"
        )
    soc_ins = float(np.clip(raw_soc, 0.0, 0.30))
    primary_abbr = model.state_abbr.split("/")[0].strip()
    if len(primary_abbr) != 2 and model.fips_list:
        try:
            primary_abbr = state_abbr_from_fips(model.fips_list[0])
        except ValueError:
            primary_abbr = "NC"
    try:
        state_profile = get_state_tax_profile(primary_abbr)
    except ValueError:
        try:
            state_profile = get_state_tax_profile(state_abbr_from_fips(model.fips_list[0]))
        except (ValueError, IndexError):
            state_profile = get_state_tax_profile("NC")

    if state_profile.effective_income_rate <= 0.0:
        state_iit = np.zeros(len(ACS_BRACKET_LABELS), dtype=np.float64)
    else:
        raw_st = state_profile.effective_income_rate * BRACKET_STATE_IIT_MULTIPLIERS
        cap = (
            state_profile.statutory_income_top_rate
            if state_profile.statutory_income_top_rate > 0.0
            else 0.15
        )
        state_iit = np.minimum(raw_st, cap)

    disposable_shares = np.clip(
        1.0 - soc_ins - BRACKET_FED_IIT_RATES - state_iit,
        0.45,
        0.95,
    )
    gross_pce_propensity = disposable_shares * BRACKET_DISPOSABLE_MPC

    w_disp_mpc = float(np.dot(inc_weights, BRACKET_DISPOSABLE_MPC))
    w_gross_pce = float(np.dot(inc_weights, gross_pce_propensity))

    eff_consumption_row = (
        w_gross_pce * float(model.commuting_retention_rate) * model.labor_income_per_output
    )

    return HouseholdClosureParams(
        bracket_labels=ACS_BRACKET_LABELS,
        household_shares=hh_shares,
        income_weights=inc_weights,
        bracket_mean_incomes=means,
        disposable_shares=disposable_shares,
        disposable_mpc=BRACKET_DISPOSABLE_MPC.copy(),
        gross_pce_propensity=gross_pce_propensity,
        weighted_disposable_mpc=w_disp_mpc,
        weighted_gross_pce_propensity=w_gross_pce,
        eff_consumption_row=eff_consumption_row,
    )


_RHO_SAM_GUARD: float = 0.999
_RHO_SAM_TARGET: float = 0.98


def _household_closure_scale(
    a_reg: np.ndarray,
    v_h: np.ndarray,
    c_h: np.ndarray,
    target: float = _RHO_SAM_TARGET,
) -> float:
    """Exact factor ``s`` on ``C_H`` that places ``rho([[A_reg, s C_H], [V_H, 0]])`` at a target.

    For non-negative blocks, ``rI - A_SAM`` is a nonsingular M-matrix (``rho(A_SAM) < r``)
    iff ``rho(A_reg) < r`` and the Schur complement ``rI - G_r`` is one, where
    ``G_r = V_H (rI - A_reg)^(-1) C_H`` is the 9 x 9 household loop matrix. ``G_r`` is
    linear in ``C_H``, so ``s = r / rho(G_r)`` gives ``rho(A_SAM) = r`` exactly. The target
    ``r`` is ``0.98``, or halfway between ``rho(A_reg)`` and ``0.999`` when the regional
    block itself already sits at or above ``0.98``.
    """
    rho_a = _spectral_radius_nonneg(a_reg)
    if rho_a >= _RHO_SAM_GUARD:
        raise ValueError(
            f"Regional block violates Hawkins-Simon (rho(A_reg)={rho_a:.6f} >= "
            f"{_RHO_SAM_GUARD}); the household closure cannot be stabilized."
        )
    r = target if rho_a < target else 0.5 * (rho_a + _RHO_SAM_GUARD)
    n = a_reg.shape[0]
    g_r = v_h @ np.linalg.solve(r * np.eye(n, dtype=np.float64) - a_reg, c_h)
    rho_g = _spectral_radius_nonneg(np.maximum(g_r, 0.0))
    if rho_g <= 0.0:
        return 1.0
    return float(min(1.0, r / rho_g))


def build_closed_sam_system(model: RegionalModelData) -> ClosedSAMSystem:
    """Build and invert the ``(402 + 9) x (402 + 9)`` closed regional SAM matrix.

    Block structure:
        ``A_SAM = [[A_reg, C_H], [V_H, 0]]``
    where:
    - ``A_reg`` (402 x 402): regionalized domestic technical coefficients ``diag(RPC) A_dom``.
    - ``V_H`` (9 x 402): resident labor income received by each ACS income bracket:
      ``V_H[h, j] = w_h * tau_comm * labor_income_per_output[j]``.
    - ``C_H`` (402 x 9): local household PCE generated by each ACS income bracket:
      ``C_H[i, h] = (RPC[i] * pce_share[i]) * gross_pce_propensity[h]``.

    Verifies the Hawkins-Simon stability condition ``rho(A_SAM) < 1.0`` before inversion.
    If ``rho(A_SAM) >= 0.999``, ``C_H`` is rescaled by the exact factor that places
    ``rho(A_SAM)`` at a stable target (see ``_household_closure_scale``); a regional block
    with ``rho(A_reg) >= 0.999`` cannot be stabilized this way and raises ``ValueError``.
    """
    hh = compute_9bracket_household_closure(model)
    n = len(model.codes)
    h_count = len(hh.bracket_labels)
    dim = n + h_count

    a_sam = np.zeros((dim, dim), dtype=np.float64)
    a_sam[:n, :n] = model.A_reg

    # Lower-left V_H (9 x 402): industry labor income -> resident household brackets
    resident_li_row = float(model.commuting_retention_rate) * model.labor_income_per_output
    a_sam[n:, :n] = np.outer(hh.income_weights, resident_li_row)

    # Upper-right C_H (402 x 9): household bracket income -> local commodity PCE
    a_sam[:n, n:] = np.outer(model.regional_pce_vector, hh.gross_pce_propensity)

    rho_sam = _spectral_radius_nonneg(a_sam)
    if rho_sam >= _RHO_SAM_GUARD:
        # Defensive stability guard (empirical US counties/states have rho_sam ~ 0.30-0.65).
        # rho(A_SAM) is not linear in C_H, so scaling C_H by 0.98 / rho_sam can leave the
        # closed system unstable; use the exact Schur-complement scale instead.
        a_sam[:n, n:] *= _household_closure_scale(model.A_reg, a_sam[n:, :n], a_sam[:n, n:])
        rho_sam = _spectral_radius_nonneg(a_sam)
        if rho_sam >= 1.0:
            raise ValueError(
                f"Closed SAM violates Hawkins-Simon after rescaling (rho(A_SAM)={rho_sam:.6f})."
            )

    eye = np.eye(dim, dtype=np.float64)
    m_sam = np.linalg.solve(eye - a_sam, eye)
    m_sam = np.maximum(m_sam, 0.0)

    return ClosedSAMSystem(
        model=model,
        household_closure=hh,
        A_sam=a_sam,
        M_sam=m_sam,
        spectral_radius_sam=rho_sam,
    )


def _impact_breakdown(out_vec: np.ndarray, model: RegionalModelData) -> ImpactBreakdown:
    """Aggregate 402-sector output vector into Output, Employment, Labor Income, and VA."""
    return ImpactBreakdown(
        output=float(out_vec.sum()),
        employment=float(np.dot(out_vec, model.jobs_per_dollar_output)),
        labor_income=float(np.dot(out_vec, model.labor_income_per_output)),
        value_added=float(np.dot(out_vec, model.va_per_output)),
    )


def _resolve_direct_output_usd(
    model: RegionalModelData,
    sector_idx: int,
    shock_type: str,
    amount: float,
) -> float:
    """Convert an output, employment, or labor-income shock into direct output in USD."""
    if not math.isfinite(amount) or amount <= 0.0:
        raise ValueError(f"Shock amount must be finite and strictly positive, got {amount!r}")

    if shock_type == "output":
        return float(amount)

    code = model.codes[sector_idx]
    name = model.sector_names[sector_idx]

    if shock_type == "employment":
        jpd = float(model.jobs_per_dollar_output[sector_idx])
        if jpd <= 0.0:
            raise ValueError(
                f"Sector {code} ({name}) has zero direct employment intensity; "
                "cannot convert an employment shock to output."
            )
        return float(amount) / jpd

    if shock_type == "labor_income":
        lip = float(model.labor_income_per_output[sector_idx])
        if lip <= 0.0:
            raise ValueError(
                f"Sector {code} ({name}) has zero direct labor-income intensity; "
                "cannot convert a labor_income shock to output."
            )
        return float(amount) / lip

    raise ValueError(f"Unsupported shock_type: {shock_type!r}")


class RegionalSAMEngine:
    """End-to-end 9-Bracket Regional SAM, MRIO, Fiscal, Carbon, SPA & UQ Solver."""

    def __init__(
        self,
        regionalizer: Regionalizer | None = None,
        env_satellite: EnvironmentSatellite | None = None,
    ) -> None:
        self.regionalizer = regionalizer if regionalizer is not None else get_regionalizer()
        self.env_satellite = (
            env_satellite if env_satellite is not None else EnvironmentSatellite()
        )
        self._sam_cache: dict[tuple[tuple[str, ...], RPCMethod, float, float], ClosedSAMSystem] = {}
        self._suppression_shares_by_state: dict[str, dict[str, float]] = {}

    def _get_suppression_shares(
        self,
        fips_list: Sequence[str] | None = None,
    ) -> dict[str, float]:
        """Load and cache county pre-LP suppression shares dynamically for target state(s)."""
        if not fips_list:
            target_states = ["NC"]
        else:
            target_states = []
            for f in fips_list:
                st = STATE_FIPS_TO_ABBR.get(str(f).strip().zfill(5)[:2])
                if st and st not in target_states:
                    target_states.append(st)
            if not target_states:
                target_states = ["NC"]

        merged: dict[str, float] = {}
        for st in target_states:
            cached = self._suppression_shares_by_state.get(st)
            if cached is None:
                report_p = self.regionalizer.get_state_report_path(st)
                ind_p = self.regionalizer.get_state_industry_path(st)
                if report_p is not None and ind_p is not None:
                    cached = load_county_suppression_shares(
                        report_path=report_p,
                        county_industry_path=ind_p,
                    )
                elif ind_p is not None:
                    cached = load_county_suppression_shares(
                        report_path=ind_p.parent / f"county_unsuppress_report_{st.lower()}.json",
                        county_industry_path=ind_p,
                    )
                else:
                    cached = load_county_suppression_shares() if st == "NC" else {}
                self._suppression_shares_by_state[st] = cached
            merged.update(cached)
        return merged

    def get_closed_sam(
        self,
        fips_list: list[str],
        rpc_method: RPCMethod = "gravity",
        flq_delta: float = 0.25,
        beta_scale: float = 1.0,
    ) -> ClosedSAMSystem:
        """Build or retrieve a cached ``(402 + 9) x (402 + 9)`` closed regional SAM."""
        if not fips_list:
            raise ValueError("fips_list must contain at least one 5-digit FIPS code.")
        cleaned_fips: list[str] = []
        for f in fips_list:
            raw = str(f).strip()
            if not raw or not raw.isdigit() or len(raw) > 5:
                raise ValueError(f"Invalid county/state FIPS code: {f!r}")
            cleaned_fips.append(raw.zfill(5))
        if not math.isfinite(flq_delta) or not (0.0 < float(flq_delta) < 1.0):
            raise ValueError(f"flq_delta must be finite and in (0, 1), got {flq_delta!r}")
        if not math.isfinite(beta_scale) or float(beta_scale) <= 0.0:
            raise ValueError(f"beta_scale must be finite and strictly positive, got {beta_scale!r}")

        norm_fips = tuple(dict.fromkeys(cleaned_fips))
        key = (norm_fips, rpc_method, round(float(flq_delta), 5), round(float(beta_scale), 5))
        cached = self._sam_cache.get(key)
        if cached is not None:
            return cached

        model = self.regionalizer.build_regional_io(
            list(norm_fips),
            rpc_method=rpc_method,
            flq_delta=float(flq_delta),
            beta_scale=float(beta_scale),
        )
        system = build_closed_sam_system(model)
        self._sam_cache[key] = system
        return system

    def _solve_core_vectors(
        self,
        system: ClosedSAMSystem,
        sector_idx: int,
        direct_output_usd: float,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Compute exact Direct, Indirect, Induced, Total output vectors and 9-bracket HH income."""
        model = system.model
        n = len(model.codes)

        x_direct = np.zeros(n, dtype=np.float64)
        x_direct[sector_idx] = direct_output_usd

        # Type I total: L_I @ x_direct
        x_type_i = np.maximum(model.L_type_i[:, sector_idx] * direct_output_usd, x_direct)
        x_indirect = np.maximum(x_type_i - x_direct, 0.0)

        # Type SAM total: M_SAM @ [x_direct; 0_9]
        z_sam = system.M_sam[:, sector_idx] * direct_output_usd
        x_sam_raw = np.maximum(z_sam[:n], x_type_i)
        h_sam = np.maximum(z_sam[n:], 0.0)

        x_induced = np.maximum(x_sam_raw - x_type_i, 0.0)
        x_total = x_direct + x_indirect + x_induced
        return x_direct, x_indirect, x_induced, x_total, h_sam

    def _solve_multi_sector_vectors(
        self,
        system: ClosedSAMSystem,
        x_direct: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Solve closed SAM for a multi-sector direct output vector (e.g. margined bill of goods)."""
        model = system.model
        n = len(model.codes)

        x_type_i = np.maximum(model.L_type_i @ x_direct, x_direct)
        x_indirect = np.maximum(x_type_i - x_direct, 0.0)

        z_sam = system.M_sam[:, :n] @ x_direct
        x_sam_raw = np.maximum(z_sam[:n], x_type_i)
        h_sam = np.maximum(z_sam[n:], 0.0)

        x_induced = np.maximum(x_sam_raw - x_type_i, 0.0)
        x_total = x_direct + x_indirect + x_induced
        return x_direct, x_indirect, x_induced, x_total, h_sam

    def _build_rpc_comparison(
        self,
        fips_list: list[str],
        sector_code: str,
        shock_type: str,
        amount: float,
        flq_delta: float,
        *,
        margin_legs: list[tuple[str, float, str]] | None = None,
    ) -> list[RPCMethodComparison]:
        """Compare gravity, FLQ, AFLQ, and SLQ side-by-side for the same regional shock."""
        comparisons: list[RPCMethodComparison] = []
        is_margined = margin_legs is not None and len(margin_legs) > 1
        for method in ALL_RPC_METHODS:
            sys_m = self.get_closed_sam(
                fips_list,
                rpc_method=method,
                flq_delta=flq_delta,
                beta_scale=1.0,
            )
            m = sys_m.model
            idx = m.sector_index(sector_code)
            if is_margined and margin_legs is not None:
                x_dir_in = np.zeros(len(m.codes), dtype=np.float64)
                for leg_code, leg_usd, _ in margin_legs:
                    x_dir_in[m.sector_index(leg_code)] += float(leg_usd)
                x_dir, x_ind, _x_inc, x_tot, _ = self._solve_multi_sector_vectors(sys_m, x_dir_in)
            else:
                dir_out = _resolve_direct_output_usd(m, idx, shock_type, amount)
                x_dir, x_ind, _x_inc, x_tot, _ = self._solve_core_vectors(sys_m, idx, dir_out)

            dir_bd = _impact_breakdown(x_dir, m)
            ind_bd = _impact_breakdown(x_ind, m)
            tot_bd = _impact_breakdown(x_tot, m)

            t1_out = (dir_bd.output + ind_bd.output) / dir_bd.output if dir_bd.output > 0.0 else 0.0
            tsam_out = tot_bd.output / dir_bd.output if dir_bd.output > 0.0 else 0.0
            tsam_emp = (
                tot_bd.employment / dir_bd.employment if dir_bd.employment > 0.0 else 0.0
            )
            comparisons.append(
                RPCMethodComparison(
                    method=method,
                    sector_rpc=float(m.rpc[idx]),
                    type_i_output_multiplier=float(t1_out),
                    type_sam_output_multiplier=float(tsam_out),
                    type_sam_employment_multiplier=float(tsam_emp),
                    total_output=float(tot_bd.output),
                    total_employment=float(tot_bd.employment),
                )
            )
        return comparisons

    def _extract_margined_paths(
        self,
        model: RegionalModelData,
        margin_legs: list[tuple[str, float, str]],
        total_indirect_usd: float,
        *,
        top_k: int = 12,
    ) -> list[SupplyChainPath]:
        """Combine Defourny-Thorbecke SPA paths across producer + margin legs."""
        if total_indirect_usd <= 1e-6:
            return []
        combined: list[SupplyChainPath] = []
        for leg_code, leg_usd, _ in margin_legs:
            if leg_usd <= 0.0:
                continue
            leg_idx = model.sector_index(leg_code)
            leg_paths = extract_supply_chain_paths(
                model.A_reg,
                direct_idx=leg_idx,
                direct_output_usd=float(leg_usd),
                sector_codes=model.codes,
                sector_names=model.sector_names,
                L_type_i=model.L_type_i,
                top_k=top_k,
            )
            for p in leg_paths:
                combined.append(
                    SupplyChainPath(
                        tier=p.tier,
                        path_codes=p.path_codes,
                        path_names=p.path_names,
                        output_usd=p.output_usd,
                        share_of_indirect_pct=100.0 * p.output_usd / total_indirect_usd,
                    )
                )
        combined.sort(key=lambda p: p.output_usd, reverse=True)
        return combined[:top_k]

    def _solve_margined_mrio(
        self,
        model: RegionalModelData,
        mrio_fips: list[str],
        margin_legs: list[tuple[str, float, str]],
    ) -> list[CountySpillover]:
        """Solve coupled MRIO spillovers for producer + trade/freight margin legs in one pass."""
        sector_shocks: dict[str, float] = {}
        for leg_code, leg_usd, _ in margin_legs:
            if leg_usd > 0.0:
                sector_shocks[leg_code] = sector_shocks.get(leg_code, 0.0) + float(leg_usd)
        if not sector_shocks:
            return []
        primary_code = next(iter(sector_shocks))
        return solve_mrio_spillovers(
            self.regionalizer,
            origin_fips=model.fips_list,
            mrio_fips=mrio_fips,
            sector_code=primary_code,
            direct_output_usd=float(sum(sector_shocks.values())),
            sector_shocks=sector_shocks,
            beta_scale=model.beta_scale,
            county_model_getter=lambda f: self.get_closed_sam(
                [f], rpc_method="gravity", beta_scale=model.beta_scale
            ).model,
            propensity_getter=lambda m_c: compute_9bracket_household_closure(
                m_c
            ).weighted_gross_pce_propensity,
        )

    def solve_shock(self, request: ShockRequest, *, top_n: int = 15) -> ShockResult:
        """Solve a complete regional 9-bracket SAM economic impact shock."""
        system = self.get_closed_sam(
            request.fips,
            rpc_method=request.rpc_method,
            flq_delta=request.flq_delta,
            beta_scale=1.0,
        )
        model = system.model
        hh = system.household_closure
        idx = model.sector_index(request.sector_code)

        margin_applied: dict[str, Any] | None = None
        margin_legs: list[tuple[str, float, str]] = []
        is_margined = False

        if request.price_basis == "purchaser" and request.shock_type != "output":
            raise ValueError(
                "price_basis='purchaser' is only valid for shock_type='output' expenditure shocks; "
                "employment and labor_income shocks are inherently producer-basis."
            )

        if request.price_basis == "purchaser" and request.shock_type == "output":
            split = get_margin_split(
                request.sector_code,
                demand_channel=request.demand_channel,
            )
            margin_legs = unmargin_purchaser_shock(
                request.sector_code,
                request.amount,
                demand_channel=request.demand_channel,
            )
            is_margined = len(margin_legs) > 1
            margin_applied = {
                "applied": is_margined,
                "sector_code": split.code,
                "sector_name": split.name,
                "demand_channel": split.demand_channel,
                "requested_channel": request.demand_channel,
                "purchaser_usd": float(request.amount),
                "producer_share": float(split.producer_share),
                "total_margin_share": float(split.total_margin_share),
                "wholesale_share": float(split.wholesale_share),
                "retail_share": float(split.retail_share),
                "transport_share": float(split.transport_share),
                "wholesale_sector_code": split.wholesale_sector_code,
                "retail_sector_code": split.retail_sector_code,
                "source": split.source,
                "legs": [
                    {
                        "sector_code": leg_code,
                        "sector_name": model.sector_names[model.sector_index(leg_code)],
                        "component": comp_label,
                        "amount_usd": float(leg_usd),
                        "share": float(leg_usd / request.amount) if request.amount > 0.0 else 0.0,
                    }
                    for leg_code, leg_usd, comp_label in margin_legs
                ],
            }

        if is_margined:
            direct_output_usd = float(request.amount)
            x_dir_in = np.zeros(len(model.codes), dtype=np.float64)
            for leg_code, leg_usd, _ in margin_legs:
                x_dir_in[model.sector_index(leg_code)] += float(leg_usd)
            x_direct, x_indirect, x_induced, x_total, h_sam = self._solve_multi_sector_vectors(
                system, x_dir_in
            )
        else:
            direct_output_usd = _resolve_direct_output_usd(
                model, idx, request.shock_type, request.amount
            )
            x_direct, x_indirect, x_induced, x_total, h_sam = self._solve_core_vectors(
                system, idx, direct_output_usd
            )

        direct_bd = _impact_breakdown(x_direct, model)
        indirect_bd = _impact_breakdown(x_indirect, model)
        induced_bd = _impact_breakdown(x_induced, model)
        total_bd = ImpactBreakdown(
            output=direct_bd.output + indirect_bd.output + induced_bd.output,
            employment=direct_bd.employment + indirect_bd.employment + induced_bd.employment,
            labor_income=(
                direct_bd.labor_income + indirect_bd.labor_income + induced_bd.labor_income
            ),
            value_added=direct_bd.value_added + indirect_bd.value_added + induced_bd.value_added,
        )

        # Multipliers
        type_i_out = (
            (direct_bd.output + indirect_bd.output) / direct_bd.output
            if direct_bd.output > 0.0
            else 0.0
        )
        type_sam_out = total_bd.output / direct_bd.output if direct_bd.output > 0.0 else 0.0
        type_i_emp = (
            (direct_bd.employment + indirect_bd.employment) / direct_bd.employment
            if direct_bd.employment > 0.0
            else 0.0
        )
        type_sam_emp = (
            total_bd.employment / direct_bd.employment if direct_bd.employment > 0.0 else 0.0
        )
        type_sam_li = (
            total_bd.labor_income / direct_bd.labor_income
            if direct_bd.labor_income > 0.0
            else 0.0
        )
        type_sam_va = (
            total_bd.value_added / direct_bd.value_added if direct_bd.value_added > 0.0 else 0.0
        )

        # Fiscal Impact (50 States + DC resolved dynamically from fips[0][:2])
        try:
            fiscal_state_abbr = state_abbr_from_fips(model.fips_list[0])
        except ValueError:
            fiscal_state_abbr = model.state_abbr
        total_topi_usd = float(np.dot(x_total, model.topi_per_output))
        induced_hh_spending_usd = float(np.dot(hh.gross_pce_propensity, h_sam))
        med_inc_ratio = (
            model.median_household_income / US_MEDIAN_HOUSEHOLD_INCOME_2024
            if model.median_household_income > 0.0
            else 1.0
        )
        fiscal_impact = estimate_fiscal_impact(
            total_labor_income_usd=total_bd.labor_income,
            total_va_usd=total_bd.value_added,
            total_topi_usd=total_topi_usd,
            total_output_usd=total_bd.output,
            state_abbr=fiscal_state_abbr,
            effective_social_ins_rate=model.effective_social_ins_rate,
            household_spending_usd=induced_hh_spending_usd,
            county_median_income_ratio=med_inc_ratio,
        )

        # EPA USEEIO v1.3.0 Carbon Satellite
        env_impact = (
            self.env_satellite.estimate_vector_impact(
                x_direct=x_direct,
                x_indirect=x_indirect,
                x_induced=x_induced,
                codes=model.codes,
            )
            if request.include_environment
            else None
        )

        # Structural Path Analysis (Defourny & Thorbecke 1984)
        if not request.include_paths:
            supply_chain_paths: list[SupplyChainPath] = []
        elif is_margined:
            supply_chain_paths = self._extract_margined_paths(
                model, margin_legs, indirect_bd.output, top_k=12
            )
        else:
            supply_chain_paths = extract_supply_chain_paths(
                model.A_reg,
                direct_idx=idx,
                direct_output_usd=direct_output_usd,
                sector_codes=model.codes,
                sector_names=model.sector_names,
                L_type_i=model.L_type_i,
                top_k=12,
            )

        # Monte Carlo 90% Uncertainty Quantification (dynamically loaded for target state(s))
        uncertainty_band = (
            run_monte_carlo_uq(
                self.regionalizer,
                model,
                direct_idx=idx,
                direct_output_usd=direct_output_usd,
                eff_consumption_row=hh.eff_consumption_row,
                direct_output_vec=x_direct if is_margined else None,
                n_draws=request.mc_draws,
                suppression_shares=self._get_suppression_shares(model.constituent_fips),
            )
            if request.include_uncertainty
            else None
        )

        # Coupled Multi-Regional Input-Output (MRIO) Spillovers (intra-state or cross-state)
        if not (request.include_mrio and len(request.mrio_fips) > 0):
            mrio_spillovers: list[CountySpillover] = []
        elif is_margined:
            mrio_spillovers = self._solve_margined_mrio(model, request.mrio_fips, margin_legs)
        else:
            mrio_spillovers = solve_mrio_spillovers(
                self.regionalizer,
                origin_fips=model.fips_list,
                mrio_fips=request.mrio_fips,
                sector_code=request.sector_code,
                direct_output_usd=direct_output_usd,
                beta_scale=model.beta_scale,
                county_model_getter=lambda f: self.get_closed_sam(
                    [f], rpc_method="gravity", beta_scale=model.beta_scale
                ).model,
                propensity_getter=lambda m_c: compute_9bracket_household_closure(
                    m_c
                ).weighted_gross_pce_propensity,
            )

        # 4-Method RPC Comparison (gravity, FLQ, AFLQ, SLQ)
        rpc_comparison = self._build_rpc_comparison(
            request.fips,
            request.sector_code,
            request.shock_type,
            request.amount,
            request.flq_delta,
            margin_legs=margin_legs if is_margined else None,
        )

        # Top affected sectors sorted by total output
        limit_n = max(0, int(top_n))
        order = np.argsort(-x_total)[:limit_n]
        top_sectors: list[SectorImpact] = []
        for k_np in order:
            k = int(k_np)
            tot_k = float(x_total[k])
            if tot_k <= 1e-6:
                continue
            top_sectors.append(
                SectorImpact(
                    code=model.codes[k],
                    name=model.sector_names[k],
                    sector_group=model.sector_groups[k],
                    direct_output=float(x_direct[k]),
                    indirect_output=float(x_indirect[k]),
                    induced_output=float(x_induced[k]),
                    total_output=tot_k,
                    total_employment=float(tot_k * model.jobs_per_dollar_output[k]),
                    total_labor_income=float(tot_k * model.labor_income_per_output[k]),
                    total_value_added=float(tot_k * model.va_per_output[k]),
                    rpc=float(model.rpc[k]),
                )
            )

        vintages = dict(model.data_vintages)
        vintages["fiscal"] = "Tax Foundation 2025 + BEA CAINC5N 2025 + IRS SOI 2024"
        if env_impact is not None:
            vintages["environment"] = "US EPA USEEIO v1.3.0 (2022 USD -> 2025 USD)"
        if is_margined:
            vintages["margins"] = "BEA 2017 Benchmark Detail Use Tables (PUR vs PRO)"

        result = ShockResult(
            region_fips=list(model.fips_list),
            region_name=model.region_name,
            sector_code=model.codes[idx],
            sector_name=model.sector_names[idx],
            shock_type=request.shock_type,
            input_amount=float(request.amount),
            rpc_method=request.rpc_method,
            direct=direct_bd,
            indirect=indirect_bd,
            induced=induced_bd,
            total=total_bd,
            type_i_output_multiplier=float(type_i_out),
            type_sam_output_multiplier=float(type_sam_out),
            type_i_employment_multiplier=float(type_i_emp),
            type_sam_employment_multiplier=float(type_sam_emp),
            type_sam_labor_income_multiplier=float(type_sam_li),
            type_sam_va_multiplier=float(type_sam_va),
            sector_rpc=float(model.rpc[idx]),
            commuting_retention_rate=float(model.commuting_retention_rate),
            fiscal=fiscal_impact,
            environment=env_impact,
            uncertainty=uncertainty_band,
            supply_chain_paths=supply_chain_paths,
            rpc_comparison=rpc_comparison,
            top_sectors=top_sectors,
            mrio_spillovers=mrio_spillovers,
            data_vintages=vintages,
            price_basis=request.price_basis,
            margin_applied=margin_applied,
            supply_constrained=None,
        )

        # Optional CGE-Lite Supply-Constrained Crowding-Out (Bartik 2012; Partridge & Rickman 2010)
        if request.apply_crowding_out:
            from opensam.engine.dynamic import (
                CrowdingOutConfig,
                apply_supply_constraint,
            )

            constrained = apply_supply_constraint(
                result,
                model,
                CrowdingOutConfig(unemployment_rate=request.unemployment_rate),
            )
            result.supply_constrained = constrained.model_dump()
            result.data_vintages["crowding_out"] = (
                "CGE-Lite Supply-Constrained SAM (Bartik 2012; Partridge & Rickman 2010)"
            )

        return result

    solve = solve_shock


_DEFAULT_SAM_ENGINE: RegionalSAMEngine | None = None


def get_sam_engine() -> RegionalSAMEngine:
    """Return a cached process-wide ``RegionalSAMEngine`` singleton."""
    global _DEFAULT_SAM_ENGINE
    if _DEFAULT_SAM_ENGINE is None:
        _DEFAULT_SAM_ENGINE = RegionalSAMEngine()
    return _DEFAULT_SAM_ENGINE


def solve_shock(request: ShockRequest) -> ShockResult:
    """Solve a regional 9-bracket SAM shock using the cached ``RegionalSAMEngine``."""
    return get_sam_engine().solve_shock(request)
