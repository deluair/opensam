"""Multi-Year Project Lifecycle NPV & Supply-Constrained CGE-Lite Engine for OpenSAM.

Implements two core extensions beyond static linear Leontief / IMPLAN modeling:

1. **Supply-Constrained Labor-Market Crowding-Out (CGE-Lite)**:
   Addresses the primary academic critique of fixed-price Input-Output models
   (infinite, perfectly elastic labor supply) using a closed-form regional
   CGE-Lite displacement function grounded in Bartik (2012, *Growth and Change*)
   and Partridge & Rickman (2010, *Regional Studies*).
   Computes a smooth crowding-out factor ``phi in [0, 0.65]`` driven by:
   - Labor-market tightness relative to NAIRU (``u`` vs ``u*``),
   - Labor demand shock relative to the county's unemployed pool (``dE / U_0``),
   - Regional labor-demand / wage-offset elasticity ``sigma``, and
   - Regional industrial capital utilization (``capital_utilization``).

2. **Multi-Year Project Lifecycle & Social NPV Simulator**:
   Models multi-phase capital projects across arbitrary horizons (e.g., Years 1-2
   Construction/Equipment CapEx ramp transitioning to Years 3-10 Permanent
   Operations OpEx) with multiple BEA 402 sectors per year, separating temporary
   construction job-years from permanent ongoing jobs, computing exact yearly
   fiscal and EPA USEEIO v1.3.0 carbon trajectories, discounting to real social
   NPV (default ``3.5%`` real; configurable to OMB Circular A-4's ``2.0%`` real
   rate or ``3%/7%`` sensitivity bounds), and computing an optional side-by-side
   CGE-Lite supply-constrained trajectory.
"""

from __future__ import annotations

import math
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from opensam.engine.fiscal import estimate_fiscal_impact, state_abbr_from_fips
from opensam.engine.regionalize import RegionalModelData
from opensam.engine.sam import (
    US_MEDIAN_HOUSEHOLD_INCOME_2024,
    ClosedSAMSystem,
    RegionalSAMEngine,
    _impact_breakdown,
    _resolve_direct_output_usd,
    get_sam_engine,
)
from opensam.schemas import (
    EnvImpact,
    FiscalImpact,
    ImpactBreakdown,
    RPCMethod,
    ShockResult,
    ShockType,
)

# ---------------------------------------------------------------------------
# Part 1: Supply-Constrained / Labor-Market Crowding-Out (CGE-Lite)
# ---------------------------------------------------------------------------

LaborMarketRegime = Literal["slack", "balanced", "tight", "overheated"]


class CrowdingOutConfig(BaseModel):
    """Parameterization of regional labor-market & capital supply constraints (CGE-Lite)."""

    model_config = ConfigDict(validate_assignment=True)

    unemployment_rate: float = Field(
        0.038,
        ge=0.005,
        le=0.35,
        allow_inf_nan=False,
        description="Regional unemployment rate (e.g., 0.038 tight NC metro vs 0.075 slack)",
    )
    nairu: float = Field(
        0.042,
        ge=0.01,
        le=0.15,
        allow_inf_nan=False,
        description="Non-accelerating inflation rate of unemployment (natural rate benchmark)",
    )
    wage_elasticity_sigma: float = Field(
        0.65,
        ge=0.0,
        le=3.0,
        allow_inf_nan=False,
        description="Regional labor-demand / wage-displacement elasticity (Bartik 2012)",
    )
    capital_utilization: float = Field(
        0.85,
        ge=0.10,
        le=1.0,
        allow_inf_nan=False,
        description="Regional industrial capacity utilization rate (Fed G.17 benchmark ~0.80)",
    )
    max_crowding_out: float = Field(
        0.65,
        gt=0.0,
        le=0.85,
        allow_inf_nan=False,
        description="Upper asymptotic bound on displacement fraction phi (default 0.65)",
    )


class SupplyConstrainedResult(BaseModel):
    """Side-by-side Unconstrained SAM (IMPLAN Linear) vs Supply-Constrained (CGE-Lite)."""

    region_fips: list[str]
    region_name: str
    config: CrowdingOutConfig
    labor_market_regime: LaborMarketRegime

    # Labor-market diagnostic state
    regional_employment: float
    unemployed_pool: float
    shock_to_unemployed_ratio: float

    # Closed-form crowding-out & wage-pressure metrics
    crowding_out_factor_phi: float  # Employment displacement fraction phi in [0, 0.65]
    output_dampening_factor: float  # Real output displacement fraction (0.88 * phi)
    wage_pressure_bps: float  # Estimated local wage pressure (basis points)
    crowded_out_jobs: float  # Jobs displaced / crowded out from existing local sectors

    # Side-by-side economic impacts (exact identity: constrained + crowded_out == unconstrained)
    unconstrained: ImpactBreakdown
    constrained: ImpactBreakdown
    crowded_out: ImpactBreakdown

    # Side-by-side fiscal impacts
    unconstrained_fiscal: FiscalImpact
    constrained_fiscal: FiscalImpact
    crowded_out_fiscal_usd: float

    methodology_notes: str = ""


def _classify_labor_regime(unemployment_rate: float, nairu: float, phi: float) -> LaborMarketRegime:
    """Classify local labor market tightness regime for executive reporting."""
    if unemployment_rate >= nairu + 0.018 or phi < 0.05:
        return "slack"
    if unemployment_rate <= nairu - 0.012 or phi >= 0.35:
        return "overheated"
    if unemployment_rate <= nairu + 0.003:
        return "tight"
    return "balanced"


def _scale_fiscal_impact(
    base_fiscal: FiscalImpact,
    labor_income_ratio: float,
    output_ratio: float,
    note_suffix: str,
) -> FiscalImpact:
    """Scale a ``FiscalImpact`` cleanly by exact economic base ratios preserving tax identities."""
    li_r = max(0.0, float(labor_income_ratio))
    out_r = max(0.0, float(output_ratio))
    # Blended ratio for combined sales/property local tax base
    local_r = 0.5 * li_r + 0.5 * out_r

    fed_iit = base_fiscal.federal_personal_income_tax * li_r
    fed_fica = base_fiscal.federal_payroll_fica_tax * li_r
    fed_corp = base_fiscal.federal_corporate_topi_tax * out_r
    fed_tot = fed_iit + fed_fica + fed_corp

    st_iit = base_fiscal.state_income_tax * li_r
    st_sales = base_fiscal.state_sales_excise_tax * local_r
    st_other = base_fiscal.state_other_topi_tax * out_r
    st_tot = st_iit + st_sales + st_other

    loc_prop_sales = base_fiscal.local_property_sales_tax * local_r
    loc_tot = loc_prop_sales
    grand = fed_tot + st_tot + loc_tot

    notes = f"{base_fiscal.notes}; {note_suffix}" if base_fiscal.notes else note_suffix
    return FiscalImpact(
        federal_personal_income_tax=float(fed_iit),
        federal_payroll_fica_tax=float(fed_fica),
        federal_corporate_topi_tax=float(fed_corp),
        federal_total=float(fed_tot),
        state_income_tax=float(st_iit),
        state_sales_excise_tax=float(st_sales),
        state_other_topi_tax=float(st_other),
        state_total=float(st_tot),
        local_property_sales_tax=float(loc_prop_sales),
        local_total=float(loc_tot),
        grand_total=float(grand),
        state_abbr=base_fiscal.state_abbr,
        notes=notes,
    )


def _compute_supply_constraint_core(
    unconstrained: ImpactBreakdown,
    unconstrained_fiscal: FiscalImpact,
    regional_data: RegionalModelData,
    config: CrowdingOutConfig,
) -> SupplyConstrainedResult:
    """Evaluate closed-form CGE-Lite supply constraint on any regional SAM impact breakdown."""
    config = CrowdingOutConfig.model_validate(config.model_dump())
    for field_name in ("output", "employment", "labor_income", "value_added"):
        val = float(getattr(unconstrained, field_name))
        if not math.isfinite(val):
            raise ValueError(f"unconstrained.{field_name} must be finite, got {val!r}")
    emp_arr = np.asarray(regional_data.employment, dtype=np.float64)
    if not np.all(np.isfinite(emp_arr)):
        raise ValueError("regional_data.employment must contain only finite entries.")
    reg_emp = max(float(np.maximum(emp_arr, 0.0).sum()), 1.0)
    u = float(config.unemployment_rate)
    u_star = float(config.nairu)
    sigma = float(config.wage_elasticity_sigma)
    cap_u = float(config.capital_utilization)
    phi_max = float(config.max_crowding_out)

    # Implied regional labor force LF = E_0 / (1 - u) and unemployed pool U_0 = LF * u
    labor_force = reg_emp / max(1.0 - u, 0.05)
    unemployed_pool = max(labor_force * u, 1.0)

    shock_jobs = max(float(unconstrained.employment), 0.0)
    r_l = shock_jobs / unemployed_pool

    # 1. Smooth logistic labor-market tightness regime theta_labor in (0, 1)
    #    g > 0 when u < u* (tight market); g < 0 when u > u* (slack market)
    tightness_gap = (u_star - u) / u_star
    theta_labor = 1.0 / (1.0 + math.exp(-4.5 * (tightness_gap + 0.05)))

    # 2. Shock-to-unemployed absorption pressure psi_shock in [0.55, 1.0]
    #    Even marginal shocks in tight markets face ~20-30% displacement (Bartik 2012),
    #    rising smoothly as dE / U_0 saturates local labor supply.
    psi_shock = 0.55 + 0.45 * (1.0 - math.exp(-4.0 * r_l))

    # 3. Capital capacity utilization bottleneck multiplier (strictly monotonic in cap_u)
    if cap_u >= 0.80:
        kappa_cap = 1.0 + 0.60 * (cap_u - 0.80)
    else:
        kappa_cap = 0.85 + 0.15 * (cap_u / 0.80)

    # 4. Closed-form crowding-out factor phi in [0, max_crowding_out]
    if sigma <= 0.0 or shock_jobs <= 0.0:
        phi = 0.0
    else:
        pressure = sigma * theta_labor * psi_shock * kappa_cap * 1.25
        phi = min(phi_max, phi_max * (1.0 - math.exp(-pressure)))
        phi = max(0.0, phi)

    # Capital/productivity substitution absorbs ~12% of labor crowding-out in real output/VA
    # (Partridge & Rickman 2010 regional CGE stylized calibration)
    phi_out = min(phi_max, 0.88 * phi)

    # Local wage-pressure response in basis points (positive when labor market is tight)
    # Bounded so (1 - phi) * (1 + wage_lift) < 1 strictly for all phi > 0
    wage_lift = (phi / max(sigma, 0.25)) * min(0.05, 0.004 + 0.18 * r_l) if phi > 0.0 else 0.0
    wage_pressure_bps = 10_000.0 * wage_lift

    # Net supply-constrained impacts
    emp_keep = 1.0 - phi
    out_keep = 1.0 - phi_out
    li_keep = min(1.0, (1.0 - phi) * (1.0 + wage_lift))

    constrained = ImpactBreakdown(
        output=float(unconstrained.output * out_keep),
        employment=float(unconstrained.employment * emp_keep),
        labor_income=float(unconstrained.labor_income * li_keep),
        value_added=float(unconstrained.value_added * out_keep),
    )
    crowded_out = ImpactBreakdown(
        output=float(unconstrained.output - constrained.output),
        employment=float(unconstrained.employment - constrained.employment),
        labor_income=float(unconstrained.labor_income - constrained.labor_income),
        value_added=float(unconstrained.value_added - constrained.value_added),
    )

    constrained_fiscal = _scale_fiscal_impact(
        unconstrained_fiscal,
        labor_income_ratio=li_keep,
        output_ratio=out_keep,
        note_suffix=f"CGE-Lite supply-constrained (phi={phi:.3f}, u={u:.3f}, NAIRU={u_star:.3f})",
    )
    crowded_out_fiscal_usd = float(unconstrained_fiscal.grand_total - constrained_fiscal.grand_total)
    regime = _classify_labor_regime(u, u_star, phi)

    notes = (
        "CGE-Lite Supply-Constrained Regional SAM adjustment grounded in Bartik (2012) "
        "and Partridge & Rickman (2010). Closed-form crowding-out factor "
        "phi = phi_max * (1 - exp(-1.25 * sigma * theta(u, NAIRU) * psi(dE/U_0) * kappa(cap_u))), "
        "where theta is a logistic labor-tightness curve around NAIRU and psi captures "
        "absorption of the regional unemployed pool U_0 = E_0 * u / (1 - u). "
        f"Evaluated at u={u:.1%}, NAIRU={u_star:.1%}, sigma={sigma:.2f}, "
        f"cap_util={cap_u:.1%} -> phi={phi:.1%}, wage pressure=+{wage_pressure_bps:.1f} bps."
    )

    return SupplyConstrainedResult(
        region_fips=list(regional_data.fips_list),
        region_name=regional_data.region_name,
        config=config,
        labor_market_regime=regime,
        regional_employment=float(reg_emp),
        unemployed_pool=float(unemployed_pool),
        shock_to_unemployed_ratio=float(r_l),
        crowding_out_factor_phi=float(phi),
        output_dampening_factor=float(phi_out),
        wage_pressure_bps=float(wage_pressure_bps),
        crowded_out_jobs=float(crowded_out.employment),
        unconstrained=unconstrained,
        constrained=constrained,
        crowded_out=crowded_out,
        unconstrained_fiscal=unconstrained_fiscal,
        constrained_fiscal=constrained_fiscal,
        crowded_out_fiscal_usd=crowded_out_fiscal_usd,
        methodology_notes=notes,
    )


def apply_supply_constraint(
    shock_result: ShockResult,
    regional_data: RegionalModelData,
    config: CrowdingOutConfig | None = None,
) -> SupplyConstrainedResult:
    """Apply CGE-Lite labor-market & capital crowding-out to a solved ``ShockResult``.

    Compares the unconstrained linear SAM impact (IMPLAN baseline) against the
    supply-constrained CGE-Lite net regional impact across Output, Jobs, Labor Income,
    Value Added, and Fiscal Tax Revenues.

    Args:
        shock_result: Unconstrained ``ShockResult`` from ``RegionalSAMEngine.solve_shock``.
        regional_data: Corresponding ``RegionalModelData`` providing observed regional employment.
        config: ``CrowdingOutConfig`` specifying unemployment rate, NAIRU, wage elasticity,
            and capital utilization (defaults to tight-market ``u=0.038, NAIRU=0.042``).

    Returns:
        ``SupplyConstrainedResult`` with side-by-side unconstrained vs constrained impacts,
        exact crowding-out factor ``phi in [0, 0.65]``, local wage pressure in basis points,
        and displaced job count.
    """
    cfg = config if config is not None else CrowdingOutConfig()
    return _compute_supply_constraint_core(
        unconstrained=shock_result.total,
        unconstrained_fiscal=shock_result.fiscal,
        regional_data=regional_data,
        config=cfg,
    )


# ---------------------------------------------------------------------------
# Part 2: Multi-Year Project Lifecycle & Social NPV Simulator
# ---------------------------------------------------------------------------

PhaseType = Literal["capex", "opex", "decommission"]


class LifecycleSectorShock(BaseModel):
    """One annual sector-level shock component inside a lifecycle phase."""

    sector_code: str = Field(
        ...,
        description="BEA 402 detail industry code (e.g., '233240', '518200', '221100')",
    )
    amount: float = Field(
        ...,
        gt=0.0,
        allow_inf_nan=False,
        description="Annual direct shock in USD (output/labor_income) or jobs (employment)",
    )
    shock_type: ShockType = "output"


class LifecyclePhase(BaseModel):
    """A multi-year project phase (CapEx construction, OpEx operations, or decommissioning)."""

    name: str
    phase_type: PhaseType = "opex"
    start_year: int = Field(..., ge=1)
    end_year: int = Field(..., ge=1)
    shocks: list[LifecycleSectorShock] = Field(..., min_length=1)
    annual_weights: list[float] | None = Field(
        default=None,
        description="Optional per-year ramp weights (length == end_year - start_year + 1)",
    )

    @model_validator(mode="after")
    def _validate_phase_span(self) -> LifecyclePhase:
        if self.end_year < self.start_year:
            raise ValueError(
                f"LifecyclePhase {self.name!r}: end_year ({self.end_year}) "
                f"must be >= start_year ({self.start_year})"
            )
        span = self.end_year - self.start_year + 1
        if self.annual_weights is not None:
            if len(self.annual_weights) != span:
                raise ValueError(
                    f"LifecyclePhase {self.name!r}: annual_weights length "
                    f"({len(self.annual_weights)}) must match phase duration ({span})"
                )
            if any((not math.isfinite(w)) or w < 0.0 for w in self.annual_weights):
                raise ValueError(
                    f"LifecyclePhase {self.name!r}: annual_weights must be finite and >= 0"
                )
        return self


class LifecycleRequest(BaseModel):
    """Input specification for a multi-year regional capital project lifecycle simulation."""

    model_config = ConfigDict(validate_assignment=True)

    name: str = "Multi-Year Project Lifecycle"
    description: str = ""
    fips: list[str] = Field(..., min_length=1)
    phases: list[LifecyclePhase] = Field(..., min_length=1)
    rpc_method: RPCMethod = "gravity"
    flq_delta: float = Field(0.25, gt=0.0, lt=1.0, allow_inf_nan=False)
    discount_rate: float = Field(
        0.035,
        ge=0.0,
        le=0.25,
        allow_inf_nan=False,
        description="Annual real social discount rate for NPV (default 3.5% real; configurable for OMB Circular A-4 sensitivity)",
    )
    include_supply_constraint: bool = True
    crowding_out_config: CrowdingOutConfig = Field(default_factory=CrowdingOutConfig)
    include_environment: bool = True


class YearlyImpact(BaseModel):
    """Annual economic, employment, fiscal, carbon, and discounted NPV breakdown for year t."""

    year: int
    active_phases: list[str]
    phase_types: list[str]
    discount_factor: float

    # Unconstrained linear SAM impacts
    direct: ImpactBreakdown
    indirect: ImpactBreakdown
    induced: ImpactBreakdown
    total: ImpactBreakdown

    # Explicit job classification: temporary construction job-years vs permanent ongoing jobs
    temporary_jobs: float
    permanent_jobs: float

    # Annual fiscal & carbon satellite
    fiscal: FiscalImpact
    environment: EnvImpact | None = None

    # Present value (discounted at request.discount_rate)
    discounted_output: float
    discounted_value_added: float
    discounted_labor_income: float
    discounted_fiscal_total: float

    # Optional CGE-Lite supply-constrained trajectory for year t
    constrained_total: ImpactBreakdown | None = None
    constrained_fiscal_total: float | None = None
    crowding_out_factor_phi: float | None = None
    wage_pressure_bps: float | None = None
    discounted_constrained_output: float | None = None
    discounted_constrained_value_added: float | None = None
    discounted_constrained_fiscal_total: float | None = None


class LifecycleResult(BaseModel):
    """Complete multi-year project lifecycle trajectory, cumulative totals, and discounted NPV."""

    project_name: str
    description: str
    region_fips: list[str]
    region_name: str
    rpc_method: RPCMethod
    horizon_years: int
    discount_rate: float
    yearly: list[YearlyImpact]

    # Cumulative undiscounted totals over the project horizon
    cumulative_direct_output: float
    cumulative_total_output: float
    cumulative_value_added: float
    cumulative_labor_income: float
    cumulative_job_years: float
    cumulative_temporary_job_years: float
    steady_state_permanent_jobs: float
    peak_construction_jobs: float
    cumulative_fiscal: FiscalImpact
    cumulative_co2e_mt: float
    cumulative_direct_co2e_mt: float
    cumulative_upstream_co2e_mt: float

    # Social Net Present Value (discounted at discount_rate)
    npv_output: float
    npv_value_added: float
    npv_labor_income: float
    npv_fiscal_total: float
    npv_federal_tax: float
    npv_state_tax: float
    npv_local_tax: float

    # Optional CGE-Lite supply-constrained cumulative & NPV trajectory summary
    crowding_out_config: CrowdingOutConfig | None = None
    cumulative_constrained_output: float | None = None
    cumulative_constrained_value_added: float | None = None
    cumulative_constrained_labor_income: float | None = None
    cumulative_constrained_job_years: float | None = None
    cumulative_constrained_fiscal_total: float | None = None
    npv_constrained_output: float | None = None
    npv_constrained_value_added: float | None = None
    npv_constrained_fiscal_total: float | None = None
    avg_crowding_out_phi: float | None = None

    data_vintages: dict[str, str] = Field(default_factory=dict)
    methodology_notes: str = ""


def _solve_multi_sector_vector(
    system: ClosedSAMSystem,
    x_direct: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Solve closed SAM for an arbitrary length-402 direct final-demand vector ``x_direct``."""
    model = system.model
    n = len(model.codes)

    if float(x_direct.sum()) <= 0.0:
        zeros_n = np.zeros(n, dtype=np.float64)
        zeros_h = np.zeros(len(system.household_closure.bracket_labels), dtype=np.float64)
        return zeros_n, zeros_n, zeros_n, zeros_h

    x_type_i = np.maximum(model.L_type_i @ x_direct, x_direct)
    x_indirect = np.maximum(x_type_i - x_direct, 0.0)

    z_sam = system.M_sam[:, :n] @ x_direct
    x_sam_raw = np.maximum(z_sam[:n], x_type_i)
    h_sam = np.maximum(z_sam[n:], 0.0)

    x_induced = np.maximum(x_sam_raw - x_type_i, 0.0)
    x_total = x_direct + x_indirect + x_induced
    return x_indirect, x_induced, x_total, h_sam


def _sum_fiscal_impacts(fiscals: list[FiscalImpact], state_abbr: str) -> FiscalImpact:
    """Sum annual ``FiscalImpact`` objects while preserving exact tax accounting identities."""
    fed_iit = sum(f.federal_personal_income_tax for f in fiscals)
    fed_fica = sum(f.federal_payroll_fica_tax for f in fiscals)
    fed_corp = sum(f.federal_corporate_topi_tax for f in fiscals)
    fed_tot = fed_iit + fed_fica + fed_corp

    st_iit = sum(f.state_income_tax for f in fiscals)
    st_sales = sum(f.state_sales_excise_tax for f in fiscals)
    st_other = sum(f.state_other_topi_tax for f in fiscals)
    st_tot = st_iit + st_sales + st_other

    loc_ps = sum(f.local_property_sales_tax for f in fiscals)
    loc_tot = loc_ps
    grand = fed_tot + st_tot + loc_tot

    return FiscalImpact(
        federal_personal_income_tax=float(fed_iit),
        federal_payroll_fica_tax=float(fed_fica),
        federal_corporate_topi_tax=float(fed_corp),
        federal_total=float(fed_tot),
        state_income_tax=float(st_iit),
        state_sales_excise_tax=float(st_sales),
        state_other_topi_tax=float(st_other),
        state_total=float(st_tot),
        local_property_sales_tax=float(loc_ps),
        local_total=float(loc_tot),
        grand_total=float(grand),
        state_abbr=state_abbr,
        notes=f"Cumulative {len(fiscals)}-year undiscounted fiscal revenues ({state_abbr})",
    )


def run_lifecycle_scenario(
    req: LifecycleRequest,
    *,
    engine: RegionalSAMEngine | None = None,
) -> LifecycleResult:
    """Simulate a multi-year regional capital project lifecycle with NPV and CGE-Lite bounds.

    Solves all active phases and BEA 402 sectors in each year ``t = 1..N`` via exact
    vector superposition on the cached closed SAM system, separates temporary CapEx
    construction job-years from permanent OpEx jobs, aggregates fiscal & EPA USEEIO
    carbon trajectories, computes real social NPV at ``req.discount_rate``, and
    optionally evaluates the supply-constrained CGE-Lite trajectory alongside it.
    """
    req = LifecycleRequest.model_validate(req.model_dump())
    sam_engine = engine if engine is not None else get_sam_engine()
    system = sam_engine.get_closed_sam(
        req.fips,
        rpc_method=req.rpc_method,
        flq_delta=req.flq_delta,
        beta_scale=1.0,
    )
    model = system.model
    hh = system.household_closure
    n = len(model.codes)

    horizon = max(phase.end_year for phase in req.phases)
    med_inc_ratio = (
        model.median_household_income / US_MEDIAN_HOUSEHOLD_INCOME_2024
        if model.median_household_income > 0.0
        else 1.0
    )

    yearly_rows: list[YearlyImpact] = []
    fiscal_list: list[FiscalImpact] = []

    cum_direct_out = 0.0
    cum_total_out = 0.0
    cum_va = 0.0
    cum_li = 0.0
    cum_job_years = 0.0
    cum_temp_job_years = 0.0
    peak_construction_jobs = 0.0
    opex_perm_jobs: list[float] = []

    cum_co2e = 0.0
    cum_dir_co2e = 0.0
    cum_up_co2e = 0.0

    npv_out = 0.0
    npv_va = 0.0
    npv_li = 0.0
    npv_fisc = 0.0
    npv_fed = 0.0
    npv_state = 0.0
    npv_local = 0.0

    cum_c_out = 0.0
    cum_c_va = 0.0
    cum_c_li = 0.0
    cum_c_jobs = 0.0
    cum_c_fisc = 0.0
    npv_c_out = 0.0
    npv_c_va = 0.0
    npv_c_fisc = 0.0
    phi_values: list[float] = []

    for year in range(1, horizon + 1):
        x_dir_temp = np.zeros(n, dtype=np.float64)
        x_dir_perm = np.zeros(n, dtype=np.float64)
        active_phases: list[str] = []
        phase_types: list[str] = []

        for phase in req.phases:
            if phase.start_year <= year <= phase.end_year:
                weight = (
                    float(phase.annual_weights[year - phase.start_year])
                    if phase.annual_weights is not None
                    else 1.0
                )
                if weight <= 0.0:
                    continue
                active_phases.append(phase.name)
                if phase.phase_type not in phase_types:
                    phase_types.append(phase.phase_type)
                for shock in phase.shocks:
                    idx = model.sector_index(shock.sector_code)
                    direct_usd = _resolve_direct_output_usd(
                        model, idx, shock.shock_type, shock.amount * weight
                    )
                    if phase.phase_type == "opex":
                        x_dir_perm[idx] += direct_usd
                    else:
                        x_dir_temp[idx] += direct_usd

        x_direct = x_dir_temp + x_dir_perm

        # Exact linear superposition preserves temporary vs permanent job accounting
        _, _, x_tot_temp, _ = _solve_multi_sector_vector(system, x_dir_temp)
        _, _, x_tot_perm, _ = _solve_multi_sector_vector(system, x_dir_perm)
        x_indirect, x_induced, x_total, h_sam = _solve_multi_sector_vector(system, x_direct)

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

        temp_jobs = float(np.dot(x_tot_temp, model.jobs_per_dollar_output))
        perm_jobs = float(np.dot(x_tot_perm, model.jobs_per_dollar_output))
        # Exact reconciliation to eliminate any 1e-12 floating-point drift
        if temp_jobs + perm_jobs > 0.0:
            scale_j = total_bd.employment / (temp_jobs + perm_jobs)
            temp_jobs *= scale_j
            perm_jobs *= scale_j

        # Fiscal revenues for year t
        total_topi_usd = float(np.dot(x_total, model.topi_per_output))
        induced_hh_spending_usd = float(np.dot(hh.gross_pce_propensity, h_sam))
        try:
            fiscal_state_abbr = (
                model.state_abbr
                if len(model.state_abbr) == 2 and "/" not in model.state_abbr
                else state_abbr_from_fips(model.fips_list[0])
            )
        except ValueError:
            fiscal_state_abbr = model.state_abbr.split("/")[0]
        fiscal_t = estimate_fiscal_impact(
            total_labor_income_usd=total_bd.labor_income,
            total_va_usd=total_bd.value_added,
            total_topi_usd=total_topi_usd,
            total_output_usd=total_bd.output,
            state_abbr=fiscal_state_abbr,
            effective_social_ins_rate=model.effective_social_ins_rate,
            household_spending_usd=induced_hh_spending_usd,
            county_median_income_ratio=med_inc_ratio,
        )
        fiscal_list.append(fiscal_t)

        # EPA USEEIO v1.3.0 carbon satellite for year t
        env_t = (
            sam_engine.env_satellite.estimate_vector_impact(
                x_direct=x_direct,
                x_indirect=x_indirect,
                x_induced=x_induced,
                codes=model.codes,
            )
            if req.include_environment and float(x_direct.sum()) > 0.0
            else None
        )

        # End-of-year discount factor delta_t = 1 / (1 + r)^t
        df_t = 1.0 / ((1.0 + float(req.discount_rate)) ** year)
        disc_out = total_bd.output * df_t
        disc_va = total_bd.value_added * df_t
        disc_li = total_bd.labor_income * df_t
        disc_fisc = fiscal_t.grand_total * df_t

        # Optional CGE-Lite supply-constrained trajectory for year t
        c_total: ImpactBreakdown | None = None
        c_fisc_tot: float | None = None
        c_phi: float | None = None
        c_wage_bps: float | None = None
        disc_c_out: float | None = None
        disc_c_va: float | None = None
        disc_c_fisc: float | None = None

        if req.include_supply_constraint:
            sc_t = _compute_supply_constraint_core(
                unconstrained=total_bd,
                unconstrained_fiscal=fiscal_t,
                regional_data=model,
                config=req.crowding_out_config,
            )
            c_total = sc_t.constrained
            c_fisc_tot = sc_t.constrained_fiscal.grand_total
            c_phi = sc_t.crowding_out_factor_phi
            c_wage_bps = sc_t.wage_pressure_bps
            disc_c_out = c_total.output * df_t
            disc_c_va = c_total.value_added * df_t
            disc_c_fisc = c_fisc_tot * df_t

            cum_c_out += c_total.output
            cum_c_va += c_total.value_added
            cum_c_li += c_total.labor_income
            cum_c_jobs += c_total.employment
            cum_c_fisc += c_fisc_tot
            npv_c_out += disc_c_out
            npv_c_va += disc_c_va
            npv_c_fisc += disc_c_fisc
            if total_bd.employment > 0.0:
                phi_values.append(c_phi)

        yearly_rows.append(
            YearlyImpact(
                year=year,
                active_phases=active_phases,
                phase_types=phase_types,
                discount_factor=float(df_t),
                direct=direct_bd,
                indirect=indirect_bd,
                induced=induced_bd,
                total=total_bd,
                temporary_jobs=float(temp_jobs),
                permanent_jobs=float(perm_jobs),
                fiscal=fiscal_t,
                environment=env_t,
                discounted_output=float(disc_out),
                discounted_value_added=float(disc_va),
                discounted_labor_income=float(disc_li),
                discounted_fiscal_total=float(disc_fisc),
                constrained_total=c_total,
                constrained_fiscal_total=c_fisc_tot,
                crowding_out_factor_phi=c_phi,
                wage_pressure_bps=c_wage_bps,
                discounted_constrained_output=disc_c_out,
                discounted_constrained_value_added=disc_c_va,
                discounted_constrained_fiscal_total=disc_c_fisc,
            )
        )

        # Accumulate totals
        cum_direct_out += direct_bd.output
        cum_total_out += total_bd.output
        cum_va += total_bd.value_added
        cum_li += total_bd.labor_income
        cum_job_years += total_bd.employment
        cum_temp_job_years += temp_jobs
        peak_construction_jobs = max(peak_construction_jobs, temp_jobs)
        if perm_jobs > 0.0:
            opex_perm_jobs.append(perm_jobs)

        if env_t is not None:
            cum_co2e += env_t.total_co2e_mt
            cum_dir_co2e += env_t.direct_co2e_mt
            cum_up_co2e += env_t.upstream_co2e_mt

        npv_out += disc_out
        npv_va += disc_va
        npv_li += disc_li
        npv_fisc += disc_fisc
        npv_fed += fiscal_t.federal_total * df_t
        npv_state += fiscal_t.state_total * df_t
        npv_local += fiscal_t.local_total * df_t

    steady_perm_jobs = (
        float(sum(opex_perm_jobs) / len(opex_perm_jobs)) if opex_perm_jobs else 0.0
    )
    try:
        cum_state_abbr = (
            model.state_abbr
            if len(model.state_abbr) == 2 and "/" not in model.state_abbr
            else state_abbr_from_fips(model.fips_list[0])
        )
    except ValueError:
        cum_state_abbr = model.state_abbr.split("/")[0]
    cumulative_fiscal = _sum_fiscal_impacts(fiscal_list, cum_state_abbr)

    vintages = dict(model.data_vintages)
    vintages["fiscal"] = "Tax Foundation 2025 + BEA CAINC5N 2025 + IRS SOI 2024"
    if req.include_environment:
        vintages["environment"] = "US EPA USEEIO v1.3.0 (2022 USD -> 2025 USD)"

    notes = (
        f"Multi-Year Lifecycle SAM simulation across {horizon} years "
        f"(discount_rate={req.discount_rate:.1%}, end-of-year OMB Circular A-4 convention). "
        "Separates temporary CapEx construction job-years from steady-state permanent OpEx jobs "
        "using exact closed-SAM vector superposition."
    )

    return LifecycleResult(
        project_name=req.name,
        description=req.description,
        region_fips=list(model.fips_list),
        region_name=model.region_name,
        rpc_method=req.rpc_method,
        horizon_years=horizon,
        discount_rate=float(req.discount_rate),
        yearly=yearly_rows,
        cumulative_direct_output=float(cum_direct_out),
        cumulative_total_output=float(cum_total_out),
        cumulative_value_added=float(cum_va),
        cumulative_labor_income=float(cum_li),
        cumulative_job_years=float(cum_job_years),
        cumulative_temporary_job_years=float(cum_temp_job_years),
        steady_state_permanent_jobs=float(steady_perm_jobs),
        peak_construction_jobs=float(peak_construction_jobs),
        cumulative_fiscal=cumulative_fiscal,
        cumulative_co2e_mt=float(cum_co2e),
        cumulative_direct_co2e_mt=float(cum_dir_co2e),
        cumulative_upstream_co2e_mt=float(cum_up_co2e),
        npv_output=float(npv_out),
        npv_value_added=float(npv_va),
        npv_labor_income=float(npv_li),
        npv_fiscal_total=float(npv_fisc),
        npv_federal_tax=float(npv_fed),
        npv_state_tax=float(npv_state),
        npv_local_tax=float(npv_local),
        crowding_out_config=req.crowding_out_config if req.include_supply_constraint else None,
        cumulative_constrained_output=float(cum_c_out) if req.include_supply_constraint else None,
        cumulative_constrained_value_added=(
            float(cum_c_va) if req.include_supply_constraint else None
        ),
        cumulative_constrained_labor_income=(
            float(cum_c_li) if req.include_supply_constraint else None
        ),
        cumulative_constrained_job_years=(
            float(cum_c_jobs) if req.include_supply_constraint else None
        ),
        cumulative_constrained_fiscal_total=(
            float(cum_c_fisc) if req.include_supply_constraint else None
        ),
        npv_constrained_output=float(npv_c_out) if req.include_supply_constraint else None,
        npv_constrained_value_added=float(npv_c_va) if req.include_supply_constraint else None,
        npv_constrained_fiscal_total=float(npv_c_fisc) if req.include_supply_constraint else None,
        avg_crowding_out_phi=(
            float(sum(phi_values) / len(phi_values))
            if req.include_supply_constraint and phi_values
            else None
        ),
        data_vintages=vintages,
        methodology_notes=notes,
    )


# ---------------------------------------------------------------------------
# Built-in Publication-Grade Lifecycle Presets
# ---------------------------------------------------------------------------

LIFECYCLE_PRESETS: dict[str, LifecycleRequest] = {
    "ai_datacenter_10yr": LifecycleRequest(
        name="Wake County $500M AI Data Center (10-Year Lifecycle)",
        description=(
            "$500M hyperscale AI data center in Wake County, NC (FIPS 37183): "
            "2-year CapEx construction & AI server infrastructure buildout "
            "($150M/yr power & communication structures [233240] + $100M/yr electronic "
            "computer equipment [334111]), transitioning to 8 years of permanent "
            "$100M/yr cloud hosting & utility power operations ($75M/yr data processing "
            "& hosting [518200] + $25M/yr electric power [221100])."
        ),
        fips=["37183"],
        phases=[
            LifecyclePhase(
                name="Years 1-2: Data Center Construction & AI Compute CapEx",
                phase_type="capex",
                start_year=1,
                end_year=2,
                shocks=[
                    LifecycleSectorShock(
                        sector_code="233240",  # Power and communication structures
                        amount=150_000_000.0,
                        shock_type="output",
                    ),
                    LifecycleSectorShock(
                        sector_code="334111",  # Electronic computer manufacturing
                        amount=100_000_000.0,
                        shock_type="output",
                    ),
                ],
            ),
            LifecyclePhase(
                name="Years 3-10: Permanent Cloud Hosting & Power Operations OpEx",
                phase_type="opex",
                start_year=3,
                end_year=10,
                shocks=[
                    LifecycleSectorShock(
                        sector_code="518200",  # Data processing, hosting, and related services
                        amount=75_000_000.0,
                        shock_type="output",
                    ),
                    LifecycleSectorShock(
                        sector_code="221100",  # Electric power generation, transmission & dist
                        amount=25_000_000.0,
                        shock_type="output",
                    ),
                ],
            ),
        ],
        rpc_method="gravity",
        discount_rate=0.035,
        include_supply_constraint=True,
        crowding_out_config=CrowdingOutConfig(
            unemployment_rate=0.036,  # Wake County tight metro labor market
            nairu=0.042,
            wage_elasticity_sigma=0.65,
            capital_utilization=0.86,
        ),
        include_environment=True,
    ),
    "triangle_biomanufacturing_10yr": LifecycleRequest(
        name="Durham County $300M Biopharma Facility (10-Year Lifecycle)",
        description=(
            "$300M biomanufacturing plant in Durham County, NC (FIPS 37063): "
            "2-year cleanroom & manufacturing facility buildout ($150M/yr manufacturing "
            "structures [233230]), transitioning to 8 years of permanent $250M/yr "
            "biologics & pharmaceutical production ($175M/yr biological products [325414] "
            "+ $75M/yr pharmaceutical preparations [325412])."
        ),
        fips=["37063"],
        phases=[
            LifecyclePhase(
                name="Years 1-2: Biomanufacturing Facility Buildout CapEx",
                phase_type="capex",
                start_year=1,
                end_year=2,
                shocks=[
                    LifecycleSectorShock(
                        sector_code="233230",  # Manufacturing structures
                        amount=150_000_000.0,
                        shock_type="output",
                    ),
                ],
            ),
            LifecyclePhase(
                name="Years 3-10: Permanent Biologics & Pharma Production OpEx",
                phase_type="opex",
                start_year=3,
                end_year=10,
                shocks=[
                    LifecycleSectorShock(
                        sector_code="325414",  # Biological product manufacturing
                        amount=175_000_000.0,
                        shock_type="output",
                    ),
                    LifecycleSectorShock(
                        sector_code="325412",  # Pharmaceutical preparation manufacturing
                        amount=75_000_000.0,
                        shock_type="output",
                    ),
                ],
            ),
        ],
        rpc_method="gravity",
        discount_rate=0.035,
        include_supply_constraint=True,
        crowding_out_config=CrowdingOutConfig(
            unemployment_rate=0.037,  # Durham County tight metro labor market
            nairu=0.042,
            wage_elasticity_sigma=0.65,
            capital_utilization=0.85,
        ),
        include_environment=True,
    ),
}


def get_lifecycle_preset(preset_id: str) -> LifecycleRequest:
    """Return a deep copy of a named built-in ``LifecycleRequest`` preset."""
    if preset_id not in LIFECYCLE_PRESETS:
        available = ", ".join(sorted(LIFECYCLE_PRESETS))
        raise KeyError(f"Unknown lifecycle preset {preset_id!r}. Available: {available}")
    return LIFECYCLE_PRESETS[preset_id].model_copy(deep=True)


def list_lifecycle_presets() -> dict[str, dict[str, Any]]:
    """Return compact metadata dictionary for all built-in lifecycle presets."""
    return {
        key: {
            "id": key,
            "name": req.name,
            "description": req.description,
            "fips": list(req.fips),
            "horizon_years": max(p.end_year for p in req.phases),
            "discount_rate": req.discount_rate,
            "n_phases": len(req.phases),
        }
        for key, req in LIFECYCLE_PRESETS.items()
    }
