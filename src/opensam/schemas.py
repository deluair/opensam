"""Shared data contracts, file paths, and schemas for OpenSAM.

All parallel engine modules import these constants and Pydantic models so
processed artifacts and solver inputs/outputs stay strictly aligned.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

# Canonical paths
ROOT_DIR = Path(__file__).resolve().parents[2]
RAW_DIR = ROOT_DIR / "data" / "raw"
PROCESSED_DIR = ROOT_DIR / "data" / "processed"

# Processed artifact paths (Parquet + NPZ — avoids DuckDB write-lock contention)
NATIONAL_IO_2025_NPZ = PROCESSED_DIR / "national_io_2025.npz"
NATIONAL_IO_2017_NPZ = PROCESSED_DIR / "national_io_2017.npz"
NATIONAL_SECTORS_PARQUET = PROCESSED_DIR / "national_sectors_2025.parquet"
BEA_NAICS_CROSSWALK_PARQUET = PROCESSED_DIR / "bea_naics_crosswalk.parquet"
NATIONAL_SUMMARY_META_JSON = PROCESSED_DIR / "national_io_meta.json"

COUNTY_INDUSTRY_PARQUET = PROCESSED_DIR / "county_industry_nc_2025.parquet"
COUNTY_GDP_BY_SECTOR_PARQUET = PROCESSED_DIR / "county_gdp_by_sector_nc_2025.parquet"
COUNTY_MACRO_PARQUET = PROCESSED_DIR / "county_macro_nc_2025.parquet"
COUNTY_COMMUTING_PARQUET = PROCESSED_DIR / "county_commuting_nc_2024.parquet"
COUNTY_HOUSEHOLDS_PARQUET = PROCESSED_DIR / "county_households_nc_2024.parquet"
COUNTY_GEO_PARQUET = PROCESSED_DIR / "us_counties_geo_2024.parquet"
COUNTY_UNSUPPRESS_REPORT_JSON = PROCESSED_DIR / "county_unsuppress_report_nc.json"
STATE_REGISTRY_JSON = PROCESSED_DIR / "state_registry.json"
EPA_GHG_RAW_CSV = RAW_DIR / "epa" / "epa_ghg_factors.csv"

RPCMethod = Literal["gravity", "flq", "aflq", "slq"]
ShockType = Literal["output", "employment", "labor_income"]
PriceBasis = Literal["producer", "purchaser"]
DemandChannel = Literal["auto", "pce", "equipment"]


class SectorInfo(BaseModel):
    code: str
    name: str
    summary_code: str
    sector_group: str
    national_output_m: float  # Millions of 2025 USD
    national_va_m: float
    national_comp_m: float
    national_topi_m: float
    national_gos_m: float
    national_employment: float
    jobs_per_million_output: float
    labor_income_per_output: float
    va_per_output: float
    topi_per_output: float
    pce_share: float  # Share of US Personal Consumption Expenditures


class ImpactBreakdown(BaseModel):
    output: float  # USD
    employment: float  # Jobs (full + part time)
    labor_income: float  # USD (wages + supplements + proprietor income)
    value_added: float  # USD (GDP contribution)


class SectorImpact(BaseModel):
    code: str
    name: str
    sector_group: str
    direct_output: float
    indirect_output: float
    induced_output: float
    total_output: float
    total_employment: float
    total_labor_income: float
    total_value_added: float
    rpc: float


class FiscalImpact(BaseModel):
    federal_personal_income_tax: float
    federal_payroll_fica_tax: float
    federal_corporate_topi_tax: float
    federal_total: float
    state_income_tax: float
    state_sales_excise_tax: float
    state_other_topi_tax: float
    state_total: float
    local_property_sales_tax: float
    local_total: float
    grand_total: float
    state_abbr: str = "NC"
    notes: str = ""


class EnvImpact(BaseModel):
    direct_co2e_mt: float  # Metric tons CO2e (Scope 1 direct)
    upstream_co2e_mt: float  # Metric tons CO2e (Scope 2/3 supply-chain + induced)
    total_co2e_mt: float
    intensity_kg_per_usd: float
    source: str


class SupplyChainPath(BaseModel):
    tier: int  # 0=Direct, 1=Tier-1 supplier, 2=Tier-2 supplier, 3=Tier-3
    path_codes: list[str]
    path_names: list[str]
    output_usd: float
    share_of_indirect_pct: float


class UncertaintyBand(BaseModel):
    n_draws: int
    type_sam_output_p05: float
    type_sam_output_p50: float
    type_sam_output_p95: float
    total_output_p05: float
    total_output_p95: float
    total_employment_p05: float
    total_employment_p95: float
    method_notes: str


class RPCMethodComparison(BaseModel):
    method: RPCMethod
    sector_rpc: float
    type_i_output_multiplier: float
    type_sam_output_multiplier: float
    type_sam_employment_multiplier: float
    total_output: float
    total_employment: float


class ShockRequest(BaseModel):
    fips: list[str] = Field(
        ...,
        min_length=1,
        description="One or more 5-digit county FIPS codes (or state FIPS ending in 000)",
    )
    sector_code: str = Field(
        ...,
        description="BEA 402 detail industry code (e.g., '541511', '325412', '722110')",
    )
    shock_type: ShockType = "output"
    amount: float = Field(
        ...,
        gt=0,
        allow_inf_nan=False,
        description="USD for output/labor_income, or job count for employment",
    )
    rpc_method: RPCMethod = "gravity"
    flq_delta: float = Field(0.25, gt=0.0, lt=1.0, allow_inf_nan=False)
    include_mrio: bool = False
    mrio_fips: list[str] = Field(
        default_factory=list,
        description="Additional counties for MRIO spillover tracking",
    )
    include_uncertainty: bool = False
    mc_draws: int = Field(80, ge=20, le=500)
    include_paths: bool = True
    include_environment: bool = True
    price_basis: PriceBasis = "producer"
    demand_channel: DemandChannel = "auto"
    apply_crowding_out: bool = False
    unemployment_rate: float = Field(0.038, ge=0.005, le=0.35, allow_inf_nan=False)


class CountySpillover(BaseModel):
    fips: str
    name: str
    is_origin: bool
    output: float
    employment: float
    labor_income: float
    value_added: float
    via_supply_chain_output: float
    via_commuting_output: float


class ShockResult(BaseModel):
    region_fips: list[str]
    region_name: str
    sector_code: str
    sector_name: str
    shock_type: ShockType
    input_amount: float
    rpc_method: RPCMethod
    direct: ImpactBreakdown
    indirect: ImpactBreakdown
    induced: ImpactBreakdown
    total: ImpactBreakdown
    type_i_output_multiplier: float
    type_sam_output_multiplier: float
    type_i_employment_multiplier: float
    type_sam_employment_multiplier: float
    type_sam_labor_income_multiplier: float
    type_sam_va_multiplier: float
    sector_rpc: float
    commuting_retention_rate: float
    fiscal: FiscalImpact
    environment: EnvImpact | None = None
    uncertainty: UncertaintyBand | None = None
    supply_chain_paths: list[SupplyChainPath] = Field(default_factory=list)
    rpc_comparison: list[RPCMethodComparison] = Field(default_factory=list)
    top_sectors: list[SectorImpact]
    mrio_spillovers: list[CountySpillover] = Field(default_factory=list)
    data_vintages: dict[str, str] = Field(default_factory=dict)
    price_basis: PriceBasis = "producer"
    margin_applied: dict[str, Any] | None = None
    supply_constrained: dict[str, Any] | None = None
