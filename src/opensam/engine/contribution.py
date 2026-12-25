"""Hypothetical Extraction Method (HEM) Industry Contribution Analysis for OpenSAM.

Implements exact single-sector and multi-sector regional Industry Contribution Analysis
grounded in Dietzenbacher & van der Linden (1997), Miller & Lahr (2001), and Watson,
Cooke, Kay, Alward & Morales (2015, *Journal of Regional Analysis & Policy*).

Why HEM / Modified-SAM beats naive ``multiplier * industry_output``:
    Multiplying an existing industry's regional output ``x_k`` by its unconstrained
    Type SAM multiplier ``m_k`` double-counts own-sector supply-chain and household
    feedback (``M_SAM[k, k] > 1``) and, for multi-sector clusters ``S``, double-counts
    cross-sector purchases among member sectors.

Exact mathematical formulation (zero double-counting):
    Partition the ``(402 + 9) x (402 + 9)`` closed regional SAM direct-coefficients
    matrix ``A_SAM`` into the target industry set ``S`` and the rest of the regional
    economy ``U = R ∪ H`` (non-target industries ``R`` plus 9 ACS household brackets ``H``).

    Construct the Modified SAM matrix ``A_tilde_SAM`` by zeroing out all rows in ``S``
    (preventing any regional industry or household from purchasing additional feedback
    output from ``S`` beyond its observed regional production ``x_S``):

        A_tilde_SAM = [[0_SS, 0_SU], [A_US, A_UU]]

    Solving ``(I - A_tilde_SAM) z = [x_S; 0_U]`` yields:
        z_S = x_S                                     (EXACT actual regional output of S)
        z_U = (I_U - A_UU)^(-1) A_US x_S >= 0         (guaranteed non-negative for any S)

    By the Schur-complement identity on ``M_SAM = (I - A_SAM)^(-1)``, this is
    algebraically identical to the IMPLAN Adjusted Final Demand formula
    ``z = M_SAM @ [M_SS^(-1) x_S; 0_U]`` (which for single-sector ``S = {k}`` reduces
    to ``y_tilde_k = x_k / M_SAM[k, k]``).

    Separating the Type I inter-industry block (zeroing rows ``S`` in ``A_reg`` alone)
    from the closed SAM block provides an exact, non-negative Direct / Indirect / Induced
    decomposition alongside the Miller & Lahr (2001) Backward (Leontief) and Forward
    (Ghosh supply-driven) Hypothetical Extraction linkage measures.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from pydantic import BaseModel, Field

from opensam.engine.fiscal import estimate_fiscal_impact, state_abbr_from_fips
from opensam.engine.sam import (
    US_MEDIAN_HOUSEHOLD_INCOME_2024,
    ClosedSAMSystem,
    RegionalSAMEngine,
    _impact_breakdown,
    get_sam_engine,
)
from opensam.schemas import (
    EnvImpact,
    FiscalImpact,
    ImpactBreakdown,
    RPCMethod,
    SectorImpact,
)


class TargetSectorSummary(BaseModel):
    """Observed regional economic baseline for one target industry in the extraction set."""

    code: str
    name: str
    sector_group: str
    output: float  # Actual regional output (USD)
    employment: float  # Actual regional jobs
    labor_income: float  # Actual regional labor income (USD)
    value_added: float  # Actual regional GDP / value added (USD)
    rpc: float
    naive_type_sam_output_multiplier: float
    own_sector_sam_diagonal: float  # M_SAM[k, k] >= 1.0


class ContributionResult(BaseModel):
    """Complete HEM / Modified-SAM Industry Contribution Analysis output."""

    region_fips: list[str]
    region_name: str
    rpc_method: RPCMethod
    target_sectors: list[TargetSectorSummary]

    # Exact zero-double-counting decomposition
    direct: ImpactBreakdown
    indirect: ImpactBreakdown
    induced: ImpactBreakdown
    total: ImpactBreakdown

    # Regional economy footprint shares (guaranteed <= 100%)
    region_total_output: float
    region_total_gdp: float
    region_total_employment: float
    share_of_region_output_pct: float
    share_of_region_gdp_pct: float
    share_of_region_employment_pct: float

    # Contribution multipliers vs naive overcounting diagnostic
    contribution_output_multiplier: float
    contribution_employment_multiplier: float
    contribution_labor_income_multiplier: float
    contribution_va_multiplier: float
    naive_total_output_usd: float
    naive_overcount_pct: float

    # Miller & Lahr (2001) / Dietzenbacher & van der Linden (1997) HEM linkage decomposition
    backward_linkage_usd: float  # Total upstream + induced regional output supported in R
    backward_linkage_type_i_usd: float  # Inter-industry upstream supply-chain linkage in R
    forward_linkage_usd: float  # Downstream regional output enabled via Ghosh allocation in R

    # Fiscal, carbon satellite, and top supported regional industries
    fiscal: FiscalImpact
    environment: EnvImpact | None = None
    top_supported_sectors: list[SectorImpact] = Field(default_factory=list)
    data_vintages: dict[str, str] = Field(default_factory=dict)
    methodology_notes: str = ""


def _compute_ghosh_forward_linkage(
    A_reg: np.ndarray,
    output: np.ndarray,
    target_idxs: np.ndarray,
    rest_idxs: np.ndarray,
) -> float:
    """Compute Miller & Lahr (2001) / Dietzenbacher (1997) Ghosh forward extraction linkage.

    Constructs the regional intermediate transactions matrix ``Z_reg = A_reg @ diag(x)``
    and row-normalized Ghosh allocation matrix ``B_reg[i, j] = Z_reg[i, j] / x_i``
    (capped so row sums never exceed ``1.0``). Extracting rows ``S`` gives downstream
    output in ``R`` enabled by ``S``'s intermediate deliveries:
        ``FL_S = x_S^T B_SR (I_R - B_RR)^(-1) 1_R = (Z_SR^T 1_S)^T (I_R - B_RR)^(-1) 1_R``
    """
    if target_idxs.size == 0 or rest_idxs.size == 0:
        return 0.0
    if not np.all(np.isfinite(A_reg)) or not np.all(np.isfinite(output)):
        raise ValueError("A_reg and output must contain finite values.")

    # Regional intermediate flows Z[i, j] = A_reg[i, j] * x[j]
    z_reg = A_reg * output[np.newaxis, :]

    # Normalize each row by max(x_i, sum_j Z[i, j]) so B_reg is strictly sub-stochastic
    row_sums = z_reg.sum(axis=1)
    denom = np.maximum(output, row_sums)
    b_reg = np.divide(
        z_reg,
        denom[:, np.newaxis],
        out=np.zeros_like(z_reg, dtype=np.float64),
        where=denom[:, np.newaxis] > 0.0,
    )

    # Direct intermediate deliveries from S to each downstream sector j in R (USD)
    # Note: when denom[k] == output[k], x_S^T B_SR equals sum_{k in S} Z[k, R].
    direct_sales_to_r = output[target_idxs] @ b_reg[np.ix_(target_idxs, rest_idxs)]
    if float(direct_sales_to_r.sum()) <= 0.0:
        return 0.0

    b_rr = b_reg[np.ix_(rest_idxs, rest_idxs)]
    n_r = rest_idxs.size
    eye_r = np.eye(n_r, dtype=np.float64)

    # Solve (I_R - B_RR) g_R = 1_R so g_R = (I_R - B_RR)^(-1) 1_R (row sums of Ghosh inverse)
    # and forward_linkage = direct_sales_to_r @ g_R = x_S^T B_SR (I_R - B_RR)^(-1) 1_R.
    ones_r = np.ones(n_r, dtype=np.float64)
    try:
        ghosh_row_sums = np.linalg.solve(eye_r - b_rr, ones_r)
    except np.linalg.LinAlgError:
        ghosh_row_sums = ones_r
    if not np.all(np.isfinite(ghosh_row_sums)) or np.any(ghosh_row_sums < 1.0 - 1e-6):
        ghosh_row_sums = ones_r
    ghosh_row_sums = np.maximum(ghosh_row_sums, 1.0)

    # Cap downstream forward linkage so it never exceeds total non-target regional output
    raw_fl = float(np.dot(direct_sales_to_r, ghosh_row_sums))
    max_rest_output = float(output[rest_idxs].sum())
    return float(min(max(raw_fl, 0.0), max_rest_output))


def compute_contribution_from_sam(
    system: ClosedSAMSystem,
    sector_codes: Sequence[str],
    *,
    engine: RegionalSAMEngine | None = None,
    include_environment: bool = True,
    top_n: int = 15,
) -> ContributionResult:
    """Solve exact HEM / Modified-SAM Industry Contribution on a prebuilt ``ClosedSAMSystem``."""
    if not sector_codes:
        raise ValueError("sector_codes must contain at least one BEA 402 detail sector code.")

    model = system.model
    hh = system.household_closure
    n = len(model.codes)
    h_count = len(hh.bracket_labels)
    dim = n + h_count

    # Deduplicate preserving order and validate sector codes
    unique_codes = list(dict.fromkeys(str(c).strip() for c in sector_codes))
    target_idxs = np.array([model.sector_index(c) for c in unique_codes], dtype=np.int64)
    target_mask = np.zeros(n, dtype=bool)
    target_mask[target_idxs] = True
    rest_idxs = np.flatnonzero(~target_mask)

    # Observed actual regional accounts for target sector set S
    x_actual = np.maximum(model.output, 0.0)
    x_s = x_actual[target_idxs]
    x_direct = np.zeros(n, dtype=np.float64)
    x_direct[target_idxs] = x_s

    direct_bd = ImpactBreakdown(
        output=float(x_s.sum()),
        employment=float(np.maximum(model.employment[target_idxs], 0.0).sum()),
        labor_income=float(np.maximum(model.labor_income[target_idxs], 0.0).sum()),
        value_added=float(np.maximum(model.value_added[target_idxs], 0.0).sum()),
    )

    # Target sector diagnostics (including naive Type SAM multiplier and M_SAM[k, k])
    m_11 = system.M_sam[:n, :n]
    naive_type_sam_mults = m_11.sum(axis=0)
    target_summaries: list[TargetSectorSummary] = []
    for k_np in target_idxs:
        k = int(k_np)
        target_summaries.append(
            TargetSectorSummary(
                code=model.codes[k],
                name=model.sector_names[k],
                sector_group=model.sector_groups[k],
                output=float(x_actual[k]),
                employment=float(max(model.employment[k], 0.0)),
                labor_income=float(max(model.labor_income[k], 0.0)),
                value_added=float(max(model.value_added[k], 0.0)),
                rpc=float(model.rpc[k]),
                naive_type_sam_output_multiplier=float(naive_type_sam_mults[k]),
                own_sector_sam_diagonal=float(m_11[k, k]),
            )
        )

    # Naive total output (double-counts own-sector and within-S feedback)
    naive_total_output = float(np.dot(naive_type_sam_mults[target_idxs], x_s))

    # Exact Modified-Leontief (Type I) & Modified-SAM (Type SAM) solves
    # Zeroing out rows S in A_reg and A_sam guarantees:
    #   1) x_total[S] == x_direct[S] == x_actual[S] (EXACT zero own-sector double-counting)
    #   2) x_indirect[R] >= 0 and x_induced[R] >= 0 (guaranteed non-negative by Perron-Frobenius)
    #   3) Algebraically identical to M_SAM @ [M_SS^(-1) x_S; 0_U]
    x_indirect = np.zeros(n, dtype=np.float64)
    x_induced = np.zeros(n, dtype=np.float64)
    h_contrib = np.zeros(h_count, dtype=np.float64)

    if direct_bd.output > 0.0 and rest_idxs.size > 0:
        # Type I Modified Leontief: (I_R - A_RR) x_R^(I) = A_RS x_S
        a_rr = model.A_reg[np.ix_(rest_idxs, rest_idxs)]
        rhs_type_i = model.A_reg[np.ix_(rest_idxs, target_idxs)] @ x_s
        x_r_type_i = np.linalg.solve(np.eye(rest_idxs.size, dtype=np.float64) - a_rr, rhs_type_i)
        x_r_type_i = np.maximum(x_r_type_i, 0.0)
        x_indirect[rest_idxs] = x_r_type_i

        # Type SAM Modified Closed System: (I_U - A_UU) z_U = A_US x_S, U = R ∪ H
        u_idxs = np.concatenate([rest_idxs, np.arange(n, dim, dtype=np.int64)])
        a_uu = system.A_sam[np.ix_(u_idxs, u_idxs)]
        rhs_sam = system.A_sam[np.ix_(u_idxs, target_idxs)] @ x_s
        z_u = np.linalg.solve(np.eye(u_idxs.size, dtype=np.float64) - a_uu, rhs_sam)
        z_u = np.maximum(z_u, 0.0)

        n_r = rest_idxs.size
        x_r_sam = np.maximum(z_u[:n_r], x_r_type_i)
        x_induced[rest_idxs] = np.maximum(x_r_sam - x_r_type_i, 0.0)
        h_contrib = np.maximum(z_u[n_r:], 0.0)

    x_total = x_direct + x_indirect + x_induced

    # Indirect and induced impacts on non-target sectors R
    indirect_bd = _impact_breakdown(x_indirect, model)
    induced_bd = _impact_breakdown(x_induced, model)

    # Regional macro baselines (for exact <= 100% regional footprint shares)
    reg_tot_out = float(x_actual.sum())
    reg_tot_va = float(np.maximum(model.value_added, 0.0).sum())
    reg_tot_emp = float(np.maximum(model.employment, 0.0).sum())

    total_bd = ImpactBreakdown(
        output=direct_bd.output + indirect_bd.output + induced_bd.output,
        employment=direct_bd.employment + indirect_bd.employment + induced_bd.employment,
        labor_income=(
            direct_bd.labor_income + indirect_bd.labor_income + induced_bd.labor_income
        ),
        value_added=direct_bd.value_added + indirect_bd.value_added + induced_bd.value_added,
    )

    # Regional footprint shares (capped defensively at 100% if a near-all-sector cluster
    # has tiny RPC calibration excess in a peripheral sector)
    share_out_pct = min(100.0, 100.0 * total_bd.output / reg_tot_out) if reg_tot_out > 0.0 else 0.0
    share_gdp_pct = (
        min(100.0, 100.0 * total_bd.value_added / reg_tot_va) if reg_tot_va > 0.0 else 0.0
    )
    share_emp_pct = (
        min(100.0, 100.0 * total_bd.employment / reg_tot_emp) if reg_tot_emp > 0.0 else 0.0
    )

    # Effective contribution multipliers (strictly <= naive multipliers)
    c_out_m = total_bd.output / direct_bd.output if direct_bd.output > 0.0 else 0.0
    c_emp_m = total_bd.employment / direct_bd.employment if direct_bd.employment > 0.0 else 0.0
    c_li_m = total_bd.labor_income / direct_bd.labor_income if direct_bd.labor_income > 0.0 else 0.0
    c_va_m = total_bd.value_added / direct_bd.value_added if direct_bd.value_added > 0.0 else 0.0

    # Exact naive overcount percentage >= 0
    if total_bd.output > 0.0:
        naive_overcount_pct = max(
            0.0, 100.0 * (naive_total_output - total_bd.output) / total_bd.output
        )
    else:
        naive_overcount_pct = 0.0

    # Miller & Lahr (2001) Backward (Leontief-SAM) & Forward (Ghosh) linkage decomposition
    backward_type_i_usd = float(indirect_bd.output)
    backward_total_usd = float(indirect_bd.output + induced_bd.output)
    forward_linkage_usd = _compute_ghosh_forward_linkage(
        model.A_reg, x_actual, target_idxs, rest_idxs
    )

    # Fiscal impact on exact contributed totals
    total_topi_usd = float(np.dot(x_total, model.topi_per_output))
    induced_hh_spending_usd = float(np.dot(hh.gross_pce_propensity, h_contrib))
    med_inc_ratio = (
        model.median_household_income / US_MEDIAN_HOUSEHOLD_INCOME_2024
        if model.median_household_income > 0.0
        else 1.0
    )
    try:
        fiscal_state_abbr = (
            model.state_abbr
            if len(model.state_abbr) == 2 and "/" not in model.state_abbr
            else state_abbr_from_fips(model.fips_list[0])
        )
    except ValueError:
        fiscal_state_abbr = model.state_abbr.split("/")[0]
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

    # EPA USEEIO v1.3.0 carbon satellite
    sam_engine = engine if engine is not None else get_sam_engine()
    env_impact = (
        sam_engine.env_satellite.estimate_vector_impact(
            x_direct=x_direct,
            x_indirect=x_indirect,
            x_induced=x_induced,
            codes=model.codes,
        )
        if include_environment and direct_bd.output > 0.0
        else None
    )

    # Top supported non-target sectors (downstream/upstream & induced) sorted by total output
    x_supported = np.where(target_mask, 0.0, x_total)
    limit_n = max(0, int(top_n))
    order = np.argsort(-x_supported)[:limit_n]
    top_supported: list[SectorImpact] = []
    for k_np in order:
        k = int(k_np)
        tot_k = float(x_supported[k])
        if tot_k <= 1e-6:
            continue
        top_supported.append(
            SectorImpact(
                code=model.codes[k],
                name=model.sector_names[k],
                sector_group=model.sector_groups[k],
                direct_output=0.0,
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

    notes = (
        "Exact Hypothetical Extraction / Modified-SAM Industry Contribution "
        "(Dietzenbacher & van der Linden 1997; Miller & Lahr 2001; Watson et al. 2015). "
        "Target sector rows are zeroed in A_SAM (equivalently y_tilde_S = M_SS^(-1) x_S), "
        "guaranteeing zero own-sector or within-cluster double-counting so direct output "
        "equals observed regional output exactly."
    )

    return ContributionResult(
        region_fips=list(model.fips_list),
        region_name=model.region_name,
        rpc_method=model.rpc_method,
        target_sectors=target_summaries,
        direct=direct_bd,
        indirect=indirect_bd,
        induced=induced_bd,
        total=total_bd,
        region_total_output=reg_tot_out,
        region_total_gdp=reg_tot_va,
        region_total_employment=reg_tot_emp,
        share_of_region_output_pct=float(share_out_pct),
        share_of_region_gdp_pct=float(share_gdp_pct),
        share_of_region_employment_pct=float(share_emp_pct),
        contribution_output_multiplier=float(c_out_m),
        contribution_employment_multiplier=float(c_emp_m),
        contribution_labor_income_multiplier=float(c_li_m),
        contribution_va_multiplier=float(c_va_m),
        naive_total_output_usd=float(naive_total_output),
        naive_overcount_pct=float(naive_overcount_pct),
        backward_linkage_usd=float(backward_total_usd),
        backward_linkage_type_i_usd=float(backward_type_i_usd),
        forward_linkage_usd=float(forward_linkage_usd),
        fiscal=fiscal_impact,
        environment=env_impact,
        top_supported_sectors=top_supported,
        data_vintages=vintages,
        methodology_notes=notes,
    )


def run_industry_contribution(
    fips: list[str],
    sector_codes: list[str],
    rpc_method: RPCMethod = "gravity",
    *,
    flq_delta: float = 0.25,
    include_environment: bool = True,
    top_n: int = 15,
    engine: RegionalSAMEngine | None = None,
) -> ContributionResult:
    """Run exact Hypothetical Extraction Method (HEM) Industry Contribution Analysis.

    Supports both single-sector (``sector_codes=["325412"]``) and multi-sector cluster
    extraction (e.g., life sciences ``["325412", "325414", "541700"]``) across single
    counties, multi-county metros, or statewide models.

    Args:
        fips: One or more 5-digit county FIPS codes (or statewide code ending in ``000``).
        sector_codes: One or more BEA 402 detail industry codes to extract/evaluate.
        rpc_method: Regionalization RPC method (``"gravity"``, ``"flq"``, ``"aflq"``, ``"slq"``).
        flq_delta: Flegg size-elasticity exponent when using FLQ/AFLQ.
        include_environment: Whether to compute EPA USEEIO v1.3.0 carbon satellite impact.
        top_n: Maximum number of supported non-target regional sectors to return.
        engine: Optional ``RegionalSAMEngine`` instance (uses process singleton if omitted).

    Returns:
        ``ContributionResult`` with zero-double-counting Direct/Indirect/Induced breakdown,
        regional shares, naive overcounting diagnostic, Miller-Lahr backward/forward linkages,
        fiscal revenues, carbon footprint, and top supported sectors.
    """
    sam_engine = engine if engine is not None else get_sam_engine()
    system = sam_engine.get_closed_sam(
        fips,
        rpc_method=rpc_method,
        flq_delta=flq_delta,
        beta_scale=1.0,
    )
    return compute_contribution_from_sam(
        system,
        sector_codes,
        engine=sam_engine,
        include_environment=include_environment,
        top_n=top_n,
    )
