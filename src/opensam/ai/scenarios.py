"""Signed Multi-Sector Composite Scenarios & AI-Age Policy Library for OpenSAM.

Enables linear superposition of signed (positive and negative) sector shocks
across OpenSAM's regional SAM solver, supporting:
  - Multi-sector capital buildouts (e.g., AI Data Center CapEx)
  - Recurring operational profiles with EPA USEEIO CO2e footprints (OpEx)
  - Counterfactual net transition shocks (e.g., AI labor displacement vs
    high-wage AI engineering hiring and local productivity reinvestment)
  - Multi-county MRIO regional campus & supply-chain expansions

All BEA 402 detail sector codes in ``SCENARIO_PRESETS`` are verified against
``data/processed/national_sectors_2025.parquet`` (BEA 2017 Benchmark Detail
After Redefinitions, RAS-updated to 2025 Summary Totals).
"""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from opensam.engine.fiscal import state_abbr_from_fips
from opensam.schemas import (
    CountySpillover,
    EnvImpact,
    FiscalImpact,
    ImpactBreakdown,
    RPCMethod,
    SectorImpact,
    ShockRequest,
    ShockResult,
    ShockType,
)

SolverFn = Callable[[ShockRequest], ShockResult]


class SectorShockLeg(BaseModel):
    """Single signed sector shock leg inside a composite economic scenario.

    ``amount`` may be negative to model plant closures, layoffs, spending
    displacement, or AI-driven routine labor reallocation.
    """

    sector_code: str = Field(
        ...,
        min_length=1,
        description="Verified BEA 402 detail industry code (e.g., '518200', '541511').",
    )
    shock_type: ShockType = Field(
        default="output",
        description="Units of amount: USD for 'output'/'labor_income', jobs for 'employment'.",
    )
    amount: float = Field(
        ...,
        description="Signed shock magnitude (negative values represent contractions/displacements).",
    )
    label: str = Field(
        default="",
        description="Human-readable label describing this shock leg's economic role.",
    )

    @field_validator("amount")
    @classmethod
    def _validate_finite_amount(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("Shock amount must be a finite number.")
        return float(value)


class CompositeScenario(BaseModel):
    """Multi-sector, signed economic scenario specification."""

    id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    fips: list[str] = Field(
        ...,
        min_length=1,
        description="Origin 5-digit county FIPS code(s) or state FIPS ending in '000'.",
    )
    mrio_fips: list[str] = Field(
        default_factory=list,
        description="Additional 5-digit county FIPS codes for MRIO spillover tracking.",
    )
    legs: list[SectorShockLeg] = Field(
        ...,
        min_length=1,
        description="Ordered list of signed sector shock legs superposed linearly.",
    )
    rpc_method: RPCMethod = "gravity"
    phase_note: str = Field(
        default="",
        description="Explicit phase framing (e.g., one-time CapEx vs recurring annual OpEx).",
    )
    citations: list[str] = Field(
        default_factory=list,
        description="Transparent source notes and weight rationale for scenario assumptions.",
    )


class LegImpactSummary(BaseModel):
    """Signed economic, fiscal, and carbon impact of one scenario leg."""

    sector_code: str
    sector_name: str
    shock_type: ShockType
    amount: float
    sign: int
    label: str = ""
    sector_rpc: float
    type_sam_output_multiplier: float
    type_sam_employment_multiplier: float
    direct: ImpactBreakdown
    indirect: ImpactBreakdown
    induced: ImpactBreakdown
    total: ImpactBreakdown
    fiscal: FiscalImpact
    environment: EnvImpact | None = None


class CompositeScenarioResult(BaseModel):
    """Aggregated signed-superposition result of a CompositeScenario."""

    scenario_id: str
    scenario_name: str
    description: str
    phase_note: str = ""
    region_fips: list[str]
    region_name: str
    mrio_fips: list[str] = Field(default_factory=list)
    rpc_method: RPCMethod
    legs: list[LegImpactSummary]
    direct: ImpactBreakdown
    indirect: ImpactBreakdown
    induced: ImpactBreakdown
    total: ImpactBreakdown
    net_output_multiplier: float | None = None
    net_employment_multiplier: float | None = None
    net_labor_income_multiplier: float | None = None
    net_va_multiplier: float | None = None
    fiscal: FiscalImpact
    environment: EnvImpact | None = None
    top_sectors: list[SectorImpact] = Field(default_factory=list)
    mrio_spillovers: list[CountySpillover] = Field(default_factory=list)
    data_vintages: dict[str, str] = Field(default_factory=dict)
    provenance: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Verified AI-Age & Economic Policy Scenario Library
# Every BEA 402 sector code below is verified in national_sectors_2025.parquet
# and every FIPS code is verified in county_macro_nc_2025.parquet.
# ---------------------------------------------------------------------------

SCENARIO_PRESETS: dict[str, CompositeScenario] = {
    "ai_datacenter_capex": CompositeScenario(
        id="ai_datacenter_capex",
        name="$500M AI Data Center Construction & Equipment Buildout",
        description=(
            "One-time $500M hyperscale AI data center capital buildout in Wake County, NC "
            "with Research Triangle MRIO spillovers (Durham & Orange Counties), split across "
            "power/comms facility construction (30%), GPU/AI server compute hardware (40%), "
            "transformers & backup power systems (15%), switchgear (5%), and MEP/structural "
            "architecture & engineering services (10%)."
        ),
        fips=["37183"],
        mrio_fips=["37063", "37135"],
        rpc_method="gravity",
        phase_note=(
            "One-time Capital Expenditure (CapEx) construction & commissioning phase; "
            "employment represents job-years over the buildout window."
        ),
        citations=[
            "BEA 2017 Benchmark Detail I-O (402 industries) RAS-updated to 2025 Summary Accounts.",
            (
                "CapEx split weights (40% compute servers / 30% power-comms shell / 20% electrical "
                "power & switchgear / 10% A&E design) reflect published hyperscale AI campus cost "
                "breakdowns (Uptime Institute & Turner & Townsend Data Centre Cost Index)."
            ),
        ],
        legs=[
            SectorShockLeg(
                sector_code="233240",
                shock_type="output",
                amount=150_000_000.0,
                label="Data center shell, substation & power/comms construction (30%)",
            ),
            SectorShockLeg(
                sector_code="334111",
                shock_type="output",
                amount=200_000_000.0,
                label="AI GPU server racks & electronic computer hardware (40%)",
            ),
            SectorShockLeg(
                sector_code="335311",
                shock_type="output",
                amount=75_000_000.0,
                label="Power, distribution & specialty transformers (15%)",
            ),
            SectorShockLeg(
                sector_code="541300",
                shock_type="output",
                amount=50_000_000.0,
                label="Architectural, thermal, electrical & civil engineering (10%)",
            ),
            SectorShockLeg(
                sector_code="335313",
                shock_type="output",
                amount=25_000_000.0,
                label="Switchgear & switchboard power distribution apparatus (5%)",
            ),
        ],
    ),
    "ai_datacenter_opex": CompositeScenario(
        id="ai_datacenter_opex",
        name="$100M/yr AI Data Center Operations",
        description=(
            "Recurring $100M/yr hyperscale AI data center operating expenditure in Wake County, NC "
            "spanning cloud/AI hosting operations (45%), grid electric power consumption (30%), "
            "custom MLOps & reliability software engineering (15%), critical facilities support (6%), "
            "and 24/7 site security (4%). Captures both high-wage tech multipliers and US EPA "
            "USEEIO v1.3.0 Scope 1/2/3 electricity CO2e emissions."
        ),
        fips=["37183"],
        mrio_fips=["37063", "37135"],
        rpc_method="gravity",
        phase_note=(
            "Recurring annual Operating Expenditure (OpEx); direct & upstream CO2e highlights "
            "the grid-electricity carbon intensity of AI inference/training workloads."
        ),
        citations=[
            "BEA 2017/2025 402-sector I-O accounts + US EPA Supply Chain GHG Emission Factors v1.3.0.",
            (
                "OpEx structure (45% hosting / 30% electric power / 15% custom software / 10% "
                "facilities & security) aligned with hyperscale data center operating profiles."
            ),
        ],
        legs=[
            SectorShockLeg(
                sector_code="518200",
                shock_type="output",
                amount=45_000_000.0,
                label="AI compute hosting & data processing operations (45%)",
            ),
            SectorShockLeg(
                sector_code="221100",
                shock_type="output",
                amount=30_000_000.0,
                label="Continuous grid electric power supply (30%)",
            ),
            SectorShockLeg(
                sector_code="541511",
                shock_type="output",
                amount=15_000_000.0,
                label="Custom MLOps & reliability engineering services (15%)",
            ),
            SectorShockLeg(
                sector_code="561200",
                shock_type="output",
                amount=6_000_000.0,
                label="Cooling plant & critical facilities support (6%)",
            ),
            SectorShockLeg(
                sector_code="561600",
                shock_type="output",
                amount=4_000_000.0,
                label="24/7 physical site security services (4%)",
            ),
        ],
    ),
    "ai_automation_reallocation": CompositeScenario(
        id="ai_automation_reallocation",
        name="AI Labor Transition Counterfactual (Net Impact)",
        description=(
            "Signed counterfactual shock in Wake County, NC illustrating AI workflow automation "
            "and capital reinvestment: -500 routine office/administrative jobs paired with +250 "
            "high-wage custom software/AI engineering jobs and +$40M in local computer systems "
            "design & AI integration reinvestment."
        ),
        fips=["37183"],
        mrio_fips=["37063", "37135"],
        rpc_method="gravity",
        phase_note=(
            "Net counterfactual annual shock via signed linear superposition; positive and "
            "negative legs cancel partially in headcount while shifting labor income & GDP."
        ),
        citations=[
            "BEA 2025 402-sector wages, output & jobs-per-million-output coefficients.",
            (
                "Illustrative policy stress-test demonstrating signed linear superposition in OpenSAM "
                "(routine admin displacement vs AI engineering hiring & systems reinvestment)."
            ),
        ],
        legs=[
            SectorShockLeg(
                sector_code="561100",
                shock_type="employment",
                amount=-500.0,
                label="Routine office & administrative labor displacement (-500 jobs)",
            ),
            SectorShockLeg(
                sector_code="541511",
                shock_type="employment",
                amount=250.0,
                label="High-wage AI & custom software engineering hiring (+250 jobs)",
            ),
            SectorShockLeg(
                sector_code="541512",
                shock_type="output",
                amount=40_000_000.0,
                label="Local enterprise AI integration & systems reinvestment (+$40M)",
            ),
        ],
    ),
    "triangle_biotech_campus": CompositeScenario(
        id="triangle_biotech_campus",
        name="$250M Research Triangle Biomanufacturing Expansion",
        description=(
            "Annual $250M life-sciences and biomanufacturing campus expansion centered in "
            "Durham County, NC (37063) with MRIO commuting and supply-chain spillovers into "
            "Wake (37183) and Orange (37135) Counties across pharmaceutical preparation (56%), "
            "biological product manufacturing (24%), and scientific R&D (20%)."
        ),
        fips=["37063"],
        mrio_fips=["37183", "37135"],
        rpc_method="gravity",
        phase_note=(
            "Recurring annual steady-state output expansion in Durham County with cross-county "
            "Research Triangle MRIO spillovers (Census LEHD LODES8 2024 commuting flows)."
        ),
        citations=[
            "BEA 2025 Regional Accounts (CAGDP2/CAINC5N) + BLS QCEW 2025 + Census LODES8 2024.",
            (
                "Reflects Research Triangle Park (RTP) biomanufacturing cluster mix across NAICS "
                "325412, 325414, and 54171x mapped to BEA 402 detail codes."
            ),
        ],
        legs=[
            SectorShockLeg(
                sector_code="325412",
                shock_type="output",
                amount=140_000_000.0,
                label="Pharmaceutical preparation manufacturing (56%)",
            ),
            SectorShockLeg(
                sector_code="325414",
                shock_type="output",
                amount=60_000_000.0,
                label="Biological product (biologics/cell therapy) manufacturing (24%)",
            ),
            SectorShockLeg(
                sector_code="541700",
                shock_type="output",
                amount=50_000_000.0,
                label="Scientific research & development services (20%)",
            ),
        ],
    ),
    "ev_battery_supply_chain": CompositeScenario(
        id="ev_battery_supply_chain",
        name="$400M Clean Energy / Battery Manufacturing Plant",
        description=(
            "Annual $400M clean-energy EV battery and power-electronics manufacturing output "
            "in Randolph County, NC (37151, Piedmont Triad EV corridor) with MRIO spillovers "
            "into Guilford (37081), Chatham (37037), and Forsyth (37067) Counties across storage "
            "batteries (60%), EV electrical/electronic components (20%), motors/generators (12.5%), "
            "and automated industrial machinery (7.5%)."
        ),
        fips=["37151"],
        mrio_fips=["37081", "37037", "37067"],
        rpc_method="gravity",
        phase_note=(
            "Recurring annual steady-state manufacturing production output in the Piedmont Triad "
            "clean-energy corridor."
        ),
        citations=[
            "BEA 2017/2025 402-sector I-O accounts + Census CBP 2023 / BLS QCEW 2025 county fusion.",
            (
                "Bill-of-production split across BEA 335911, 336320, 335312, and 33329A reflects "
                "utility-scale EV battery pack & powertrain sub-assembly manufacturing."
            ),
        ],
        legs=[
            SectorShockLeg(
                sector_code="335911",
                shock_type="output",
                amount=240_000_000.0,
                label="Lithium-ion storage battery cell & pack manufacturing (60%)",
            ),
            SectorShockLeg(
                sector_code="336320",
                shock_type="output",
                amount=80_000_000.0,
                label="EV electrical, BMS & power-electronics equipment (20%)",
            ),
            SectorShockLeg(
                sector_code="335312",
                shock_type="output",
                amount=50_000_000.0,
                label="Electric traction motors & generators (12.5%)",
            ),
            SectorShockLeg(
                sector_code="33329A",
                shock_type="output",
                amount=30_000_000.0,
                label="Automated cell-line industrial machinery (7.5%)",
            ),
        ],
    ),
}


def get_scenario_preset(preset_id: str) -> CompositeScenario:
    """Return a deep copy of a named scenario preset or raise ``KeyError``."""
    if preset_id not in SCENARIO_PRESETS:
        available = ", ".join(sorted(SCENARIO_PRESETS))
        raise KeyError(f"Unknown scenario preset '{preset_id}'. Available: {available}")
    return SCENARIO_PRESETS[preset_id].model_copy(deep=True)


def list_scenario_presets() -> list[dict[str, Any]]:
    """Return concise metadata for all built-in composite scenario presets."""
    items: list[dict[str, Any]] = []
    for preset in SCENARIO_PRESETS.values():
        items.append(
            {
                "id": preset.id,
                "name": preset.name,
                "description": preset.description,
                "fips": list(preset.fips),
                "mrio_fips": list(preset.mrio_fips),
                "rpc_method": preset.rpc_method,
                "phase_note": preset.phase_note,
                "n_legs": len(preset.legs),
                "has_negative_legs": any(leg.amount < 0 for leg in preset.legs),
                "legs": [leg.model_dump() for leg in preset.legs],
                "citations": list(preset.citations),
            }
        )
    return items


# ---------------------------------------------------------------------------
# Signed Linear Superposition Helpers
# ---------------------------------------------------------------------------


def _zero_breakdown() -> ImpactBreakdown:
    return ImpactBreakdown(output=0.0, employment=0.0, labor_income=0.0, value_added=0.0)


def _scale_breakdown(b: ImpactBreakdown, sign: float) -> ImpactBreakdown:
    return ImpactBreakdown(
        output=sign * b.output,
        employment=sign * b.employment,
        labor_income=sign * b.labor_income,
        value_added=sign * b.value_added,
    )


def _add_breakdown(a: ImpactBreakdown, b: ImpactBreakdown) -> ImpactBreakdown:
    return ImpactBreakdown(
        output=a.output + b.output,
        employment=a.employment + b.employment,
        labor_income=a.labor_income + b.labor_income,
        value_added=a.value_added + b.value_added,
    )


def _zero_fiscal(state_abbr: str = "NC", notes: str = "") -> FiscalImpact:
    return FiscalImpact(
        federal_personal_income_tax=0.0,
        federal_payroll_fica_tax=0.0,
        federal_corporate_topi_tax=0.0,
        federal_total=0.0,
        state_income_tax=0.0,
        state_sales_excise_tax=0.0,
        state_other_topi_tax=0.0,
        state_total=0.0,
        local_property_sales_tax=0.0,
        local_total=0.0,
        grand_total=0.0,
        state_abbr=state_abbr,
        notes=notes,
    )


def _scale_fiscal(f: FiscalImpact, sign: float) -> FiscalImpact:
    return FiscalImpact(
        federal_personal_income_tax=sign * f.federal_personal_income_tax,
        federal_payroll_fica_tax=sign * f.federal_payroll_fica_tax,
        federal_corporate_topi_tax=sign * f.federal_corporate_topi_tax,
        federal_total=sign * f.federal_total,
        state_income_tax=sign * f.state_income_tax,
        state_sales_excise_tax=sign * f.state_sales_excise_tax,
        state_other_topi_tax=sign * f.state_other_topi_tax,
        state_total=sign * f.state_total,
        local_property_sales_tax=sign * f.local_property_sales_tax,
        local_total=sign * f.local_total,
        grand_total=sign * f.grand_total,
        state_abbr=f.state_abbr,
        notes=f.notes,
    )


def _add_fiscal(a: FiscalImpact, b: FiscalImpact) -> FiscalImpact:
    return FiscalImpact(
        federal_personal_income_tax=a.federal_personal_income_tax + b.federal_personal_income_tax,
        federal_payroll_fica_tax=a.federal_payroll_fica_tax + b.federal_payroll_fica_tax,
        federal_corporate_topi_tax=a.federal_corporate_topi_tax + b.federal_corporate_topi_tax,
        federal_total=a.federal_total + b.federal_total,
        state_income_tax=a.state_income_tax + b.state_income_tax,
        state_sales_excise_tax=a.state_sales_excise_tax + b.state_sales_excise_tax,
        state_other_topi_tax=a.state_other_topi_tax + b.state_other_topi_tax,
        state_total=a.state_total + b.state_total,
        local_property_sales_tax=a.local_property_sales_tax + b.local_property_sales_tax,
        local_total=a.local_total + b.local_total,
        grand_total=a.grand_total + b.grand_total,
        state_abbr=b.state_abbr or a.state_abbr,
        notes=a.notes or b.notes,
    )


def _scale_env(e: EnvImpact, sign: float) -> EnvImpact:
    return EnvImpact(
        direct_co2e_mt=sign * e.direct_co2e_mt,
        upstream_co2e_mt=sign * e.upstream_co2e_mt,
        total_co2e_mt=sign * e.total_co2e_mt,
        intensity_kg_per_usd=e.intensity_kg_per_usd,
        source=e.source,
    )


def _safe_ratio(num: float, den: float, tol: float = 1e-6) -> float | None:
    if abs(den) <= tol:
        return None
    return float(num / den)


def _resolve_default_solver() -> tuple[SolverFn, str]:
    from opensam.validation.benchmark import resolve_regional_solver

    solver_fn, solver_ref = resolve_regional_solver()
    if solver_fn is None:
        raise RuntimeError(
            "Regional SAM solver is not installed/available yet. "
            "Pass an explicit solver_fn or complete the opensam.engine SAM solver layer."
        )
    return solver_fn, solver_ref or "opensam.engine"


def run_composite_scenario(
    scenario: CompositeScenario,
    solver_fn: SolverFn | None = None,
    *,
    include_environment: bool = True,
    include_mrio: bool | None = None,
    top_n_sectors: int = 25,
) -> CompositeScenarioResult:
    """Evaluate a multi-sector signed CompositeScenario via exact linear superposition.

    Because the Leontief/SAM operator ``(I - A_SAM)^{-1}`` and all downstream
    fiscal, carbon (EPA USEEIO), and MRIO linear flows are homogeneous of degree 1,
    a negative shock leg ``-x`` yields exactly ``-solver_fn(|x|)``. Calling
    ``solver_fn`` on ``abs(leg.amount)`` and applying ``sign(leg.amount)`` across
    all linear flows preserves ``ShockRequest.amount > 0`` invariants while
    supporting plant closures, layoffs, and AI labor transition counterfactuals.
    """
    solver_ref = "custom_solver_fn"
    if solver_fn is None:
        solver_fn, solver_ref = _resolve_default_solver()

    use_mrio = bool(scenario.mrio_fips) if include_mrio is None else include_mrio

    net_direct = _zero_breakdown()
    net_indirect = _zero_breakdown()
    net_induced = _zero_breakdown()
    net_total = _zero_breakdown()
    net_fiscal: FiscalImpact | None = None

    has_env = False
    env_direct = 0.0
    env_upstream = 0.0
    env_total = 0.0
    env_source = ""

    sector_acc: dict[str, dict[str, Any]] = {}
    mrio_acc: dict[str, dict[str, Any]] = {}
    leg_summaries: list[LegImpactSummary] = []

    region_name = ", ".join(scenario.fips)
    merged_vintages: dict[str, str] = {}

    n_pos = 0
    n_neg = 0
    n_zero = 0

    try:
        default_state_abbr = state_abbr_from_fips(scenario.fips[0])
    except (ValueError, IndexError):
        default_state_abbr = "NC"

    for leg in scenario.legs:
        if leg.amount == 0.0:
            n_zero += 1
            leg_summaries.append(
                LegImpactSummary(
                    sector_code=leg.sector_code,
                    sector_name=leg.sector_code,
                    shock_type=leg.shock_type,
                    amount=0.0,
                    sign=0,
                    label=leg.label,
                    sector_rpc=0.0,
                    type_sam_output_multiplier=0.0,
                    type_sam_employment_multiplier=0.0,
                    direct=_zero_breakdown(),
                    indirect=_zero_breakdown(),
                    induced=_zero_breakdown(),
                    total=_zero_breakdown(),
                    fiscal=_zero_fiscal(state_abbr=default_state_abbr),
                    environment=None,
                )
            )
            continue

        sign = 1 if leg.amount > 0 else -1
        if sign > 0:
            n_pos += 1
        else:
            n_neg += 1

        req = ShockRequest(
            fips=list(scenario.fips),
            sector_code=leg.sector_code,
            shock_type=leg.shock_type,
            amount=abs(leg.amount),
            rpc_method=scenario.rpc_method,
            include_mrio=use_mrio,
            mrio_fips=list(scenario.mrio_fips) if use_mrio else [],
            include_uncertainty=False,
            include_paths=False,
            include_environment=include_environment,
        )
        res = solver_fn(req)

        if res.region_name:
            region_name = res.region_name
        merged_vintages.update(res.data_vintages)

        s_direct = _scale_breakdown(res.direct, sign)
        s_indirect = _scale_breakdown(res.indirect, sign)
        s_induced = _scale_breakdown(res.induced, sign)
        s_total = _scale_breakdown(res.total, sign)
        s_fiscal = _scale_fiscal(res.fiscal, sign)
        s_env = _scale_env(res.environment, sign) if res.environment is not None else None

        net_direct = _add_breakdown(net_direct, s_direct)
        net_indirect = _add_breakdown(net_indirect, s_indirect)
        net_induced = _add_breakdown(net_induced, s_induced)
        net_total = _add_breakdown(net_total, s_total)

        if net_fiscal is None:
            net_fiscal = s_fiscal
        else:
            net_fiscal = _add_fiscal(net_fiscal, s_fiscal)

        if s_env is not None:
            has_env = True
            env_direct += s_env.direct_co2e_mt
            env_upstream += s_env.upstream_co2e_mt
            env_total += s_env.total_co2e_mt
            if not env_source and s_env.source:
                env_source = s_env.source

        for sec in res.top_sectors:
            slot = sector_acc.get(sec.code)
            if slot is None:
                sector_acc[sec.code] = {
                    "code": sec.code,
                    "name": sec.name,
                    "sector_group": sec.sector_group,
                    "direct_output": sign * sec.direct_output,
                    "indirect_output": sign * sec.indirect_output,
                    "induced_output": sign * sec.induced_output,
                    "total_output": sign * sec.total_output,
                    "total_employment": sign * sec.total_employment,
                    "total_labor_income": sign * sec.total_labor_income,
                    "total_value_added": sign * sec.total_value_added,
                    "rpc": sec.rpc,
                }
            else:
                slot["direct_output"] += sign * sec.direct_output
                slot["indirect_output"] += sign * sec.indirect_output
                slot["induced_output"] += sign * sec.induced_output
                slot["total_output"] += sign * sec.total_output
                slot["total_employment"] += sign * sec.total_employment
                slot["total_labor_income"] += sign * sec.total_labor_income
                slot["total_value_added"] += sign * sec.total_value_added

        for sp in res.mrio_spillovers:
            mslot = mrio_acc.get(sp.fips)
            if mslot is None:
                mrio_acc[sp.fips] = {
                    "fips": sp.fips,
                    "name": sp.name,
                    "is_origin": sp.is_origin,
                    "output": sign * sp.output,
                    "employment": sign * sp.employment,
                    "labor_income": sign * sp.labor_income,
                    "value_added": sign * sp.value_added,
                    "via_supply_chain_output": sign * sp.via_supply_chain_output,
                    "via_commuting_output": sign * sp.via_commuting_output,
                }
            else:
                mslot["is_origin"] = bool(mslot["is_origin"] or sp.is_origin)
                mslot["output"] += sign * sp.output
                mslot["employment"] += sign * sp.employment
                mslot["labor_income"] += sign * sp.labor_income
                mslot["value_added"] += sign * sp.value_added
                mslot["via_supply_chain_output"] += sign * sp.via_supply_chain_output
                mslot["via_commuting_output"] += sign * sp.via_commuting_output

        leg_summaries.append(
            LegImpactSummary(
                sector_code=leg.sector_code,
                sector_name=res.sector_name,
                shock_type=leg.shock_type,
                amount=leg.amount,
                sign=sign,
                label=leg.label,
                sector_rpc=res.sector_rpc,
                type_sam_output_multiplier=res.type_sam_output_multiplier,
                type_sam_employment_multiplier=res.type_sam_employment_multiplier,
                direct=s_direct,
                indirect=s_indirect,
                induced=s_induced,
                total=s_total,
                fiscal=s_fiscal,
                environment=s_env,
            )
        )

    if net_fiscal is None:
        net_fiscal = _zero_fiscal(state_abbr=default_state_abbr)

    net_env: EnvImpact | None = None
    if has_env:
        # 1 metric ton = 1,000 kg -> kg CO2e per USD of net direct output
        intensity = (
            (env_total * 1000.0) / net_direct.output
            if abs(net_direct.output) > 1e-6
            else 0.0
        )
        net_env = EnvImpact(
            direct_co2e_mt=env_direct,
            upstream_co2e_mt=env_upstream,
            total_co2e_mt=env_total,
            intensity_kg_per_usd=intensity,
            source=env_source or "US EPA Supply Chain GHG Emission Factors v1.3.0",
        )

    limit_n = max(0, int(top_n_sectors))
    top_sectors = sorted(
        (SectorImpact(**v) for v in sector_acc.values()),
        key=lambda s: abs(s.total_output),
        reverse=True,
    )[:limit_n]

    mrio_spillovers = sorted(
        (CountySpillover(**v) for v in mrio_acc.values()),
        key=lambda sp: (not sp.is_origin, -abs(sp.output)),
    )

    provenance: dict[str, Any] = {
        "method": "signed_linear_superposition",
        "solver": solver_ref,
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "n_legs": len(scenario.legs),
        "n_positive_legs": n_pos,
        "n_negative_legs": n_neg,
        "n_zero_legs": n_zero,
        "phase_note": scenario.phase_note,
        "citations": list(scenario.citations),
    }

    return CompositeScenarioResult(
        scenario_id=scenario.id,
        scenario_name=scenario.name,
        description=scenario.description,
        phase_note=scenario.phase_note,
        region_fips=list(scenario.fips),
        region_name=region_name,
        mrio_fips=list(scenario.mrio_fips) if use_mrio else [],
        rpc_method=scenario.rpc_method,
        legs=leg_summaries,
        direct=net_direct,
        indirect=net_indirect,
        induced=net_induced,
        total=net_total,
        net_output_multiplier=_safe_ratio(net_total.output, net_direct.output),
        net_employment_multiplier=_safe_ratio(net_total.employment, net_direct.employment),
        net_labor_income_multiplier=_safe_ratio(net_total.labor_income, net_direct.labor_income),
        net_va_multiplier=_safe_ratio(net_total.value_added, net_direct.value_added),
        fiscal=net_fiscal,
        environment=net_env,
        top_sectors=top_sectors,
        mrio_spillovers=mrio_spillovers,
        data_vintages=merged_vintages,
        provenance=provenance,
    )
