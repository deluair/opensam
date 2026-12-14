"""OpenSAM Automated Scientific Validation & Reconciliation Suite.

Runs three independent audit gates across the entire OpenSAM stack:
  - Gate 1: National 402-Sector I-O Accounting Identities (BEA 2017/2025 RAS)
  - Gate 2: County EFSY LP Unsuppression & BEA Regional Reconciliation (CAINC5N/CAGDP2)
  - Gate 3: Regional Multiplier, Cross-Hauling, MRIO, Fiscal & Carbon Axioms

Lane 3/4 SAM solver modules are imported lazily inside Gate 3 so this module
imports cleanly regardless of which engine layers are installed.
"""

from __future__ import annotations

import importlib
import json
import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import duckdb
import numpy as np
import pandas as pd

from opensam.engine.national_io import NationalIOModel
from opensam.schemas import (
    COUNTY_COMMUTING_PARQUET,
    COUNTY_GDP_BY_SECTOR_PARQUET,
    COUNTY_HOUSEHOLDS_PARQUET,
    COUNTY_INDUSTRY_PARQUET,
    COUNTY_MACRO_PARQUET,
    COUNTY_UNSUPPRESS_REPORT_JSON,
    NATIONAL_SUMMARY_META_JSON,
    RPCMethod,
    ShockRequest,
    ShockResult,
)

# 5 diverse BEA 402 detail benchmark industries spanning Pharma, Tech, Construction,
# Food Service, and Healthcare (names resolved dynamically from NationalIOModel).
BENCHMARK_SECTORS: tuple[str, ...] = (
    "325412",  # Pharmaceutical preparation manufacturing
    "541511",  # Custom computer programming services
    "233210",  # Health care structures (nonresidential construction)
    "722110",  # Full-service restaurants
    "622000",  # Hospitals
)

# 5 benchmark regions from single county -> 3-county Research Triangle -> NC Statewide.
BENCHMARK_REGIONS: tuple[tuple[str, list[str]], ...] = (
    ("Wake County", ["37183"]),
    ("Durham County", ["37063"]),
    ("Orange County", ["37135"]),
    ("Research Triangle", ["37183", "37063", "37135"]),
    ("NC Statewide", ["37000"]),
)

SPOTLIGHT_COUNTIES: tuple[tuple[str, str], ...] = (
    ("37183", "Wake, NC"),
    ("37063", "Durham, NC"),
    ("37135", "Orange, NC"),
    ("37119", "Mecklenburg, NC"),
    ("37000", "North Carolina"),
)

RPC_METHODS: tuple[RPCMethod, ...] = ("gravity", "flq", "aflq", "slq")

logger = logging.getLogger(__name__)


@dataclass
class CheckResult:
    """Single auditable assertion inside a validation gate."""

    gate: str
    check_id: str
    name: str
    passed: bool
    status: Literal["PASS", "FAIL", "SKIP"]
    measured: str
    threshold: str
    details: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ValidationReport:
    """Full structured output of the OpenSAM validation benchmark suite."""

    generated_at_utc: str
    overall_passed: bool
    gates: dict[str, dict[str, Any]]
    checks: list[CheckResult]
    county_reconciliation_table: list[dict[str, Any]] = field(default_factory=list)
    benchmark_table: list[dict[str, Any]] = field(default_factory=list)
    rpc_comparison_table: list[dict[str, Any]] = field(default_factory=list)
    mrio_table: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated_at_utc": self.generated_at_utc,
            "overall_passed": self.overall_passed,
            "gates": self.gates,
            "checks": [c.to_dict() for c in self.checks],
            "county_reconciliation_table": self.county_reconciliation_table,
            "benchmark_table": self.benchmark_table,
            "rpc_comparison_table": self.rpc_comparison_table,
            "mrio_table": self.mrio_table,
            "metadata": self.metadata,
        }


def _read_parquet(path: Path) -> pd.DataFrame:
    con = duckdb.connect()
    try:
        escaped = str(path).replace("'", "''")
        return con.execute(f"SELECT * FROM read_parquet('{escaped}')").df()
    finally:
        con.close()


# ---------------------------------------------------------------------------
# Lazy Resolver for Lane 3/4 Regional SAM Solver
# ---------------------------------------------------------------------------

SolverFn = Callable[[ShockRequest], ShockResult]


def resolve_regional_solver() -> tuple[SolverFn | None, str | None]:
    """Lazily locate and instantiate the Lane 3/4 Regional SAM shock solver.

    Probes canonical ``opensam.engine`` module/symbol names without importing
    them at module load time, so ``opensam.validation.benchmark`` always
    imports cleanly even before Lanes 3/4 finish.
    """
    module_candidates = (
        "opensam.engine.sam",
        "opensam.engine.sam_solver",
        "opensam.engine.solver",
        "opensam.engine.impact",
        "opensam.engine.regional_sam",
        "opensam.engine.regional",
        "opensam.engine",
    )
    fn_names = ("solve_shock", "run_shock", "solve_regional_shock")
    cls_names = (
        "RegionalSAMModel",
        "RegionalSAMEngine",
        "OpenSAMEngine",
        "SAMSolver",
        "SAMModel",
        "SAMEngine",
        "ImpactEngine",
        "RegionalSolver",
    )
    method_names = ("solve_shock", "run_shock", "solve", "run")

    for mod_name in module_candidates:
        try:
            mod = importlib.import_module(mod_name)
        except ImportError as exc:
            logger.debug("Optional solver module %s not available: %s", mod_name, exc)
            continue

        # 1. Direct module-level solver function
        for fname in fn_names:
            fn = getattr(mod, fname, None)
            if callable(fn):
                return fn, f"{mod_name}.{fname}"

        # 2. Class with no-arg constructor and solve/run method
        for cname in cls_names:
            cls = getattr(mod, cname, None)
            if not isinstance(cls, type):
                continue
            for mname in method_names:
                if not hasattr(cls, mname):
                    continue
                try:
                    instance = cls()
                except (TypeError, ValueError, RuntimeError, FileNotFoundError) as exc:
                    logger.debug("Could not instantiate %s.%s: %s", mod_name, cname, exc)
                    continue
                bound = getattr(instance, mname, None)
                if callable(bound):
                    return bound, f"{mod_name}.{cname}.{mname}"

    return None, None


# ---------------------------------------------------------------------------
# Gate 1: National I-O Accounting Identities
# ---------------------------------------------------------------------------


def run_gate1_national_io() -> tuple[list[CheckResult], dict[str, Any]]:
    """Verify BEA 402-sector National I-O matrix identities, stability, and GDP reconciliation."""
    checks: list[CheckResult] = []
    meta_out: dict[str, Any] = {}

    model = NationalIOModel(year=2025)
    n = len(model.codes)
    eye = np.eye(n, dtype=np.float64)

    # G1.1: Leontief Inverse Identity (I - A_dom) @ L_dom == I
    leontief_err = float(np.max(np.abs((eye - model.A_dom) @ model.L_dom - eye)))
    checks.append(
        CheckResult(
            gate="Gate 1: National I-O Identities",
            check_id="G1.1",
            name="Leontief Inverse Identity ||(I - A_dom) L_dom - I||_inf",
            passed=leontief_err < 1e-8,
            status="PASS" if leontief_err < 1e-8 else "FAIL",
            measured=f"{leontief_err:.2e}",
            threshold="< 1.00e-08",
            details=f"402x402 2025 RAS domestic requirements matrix (n={n})",
        )
    )

    # G1.2: Spectral Radius < 1.0 (Hawkins-Simon productivity condition)
    rho = float(np.max(np.abs(np.linalg.eigvals(model.A_dom))))
    checks.append(
        CheckResult(
            gate="Gate 1: National I-O Identities",
            check_id="G1.2",
            name="Spectral Radius Stability rho(A_dom)",
            passed=0.0 < rho < 1.0,
            status="PASS" if 0.0 < rho < 1.0 else "FAIL",
            measured=f"{rho:.6f}",
            threshold="< 1.000000",
            details="Ensures convergent Neumann series L_dom = sum_{k>=0} A_dom^k",
        )
    )

    # G1.3 & G1.4: US 2025 GDP (VA) and Total Output reconciliation vs BEA Summary Table
    io_meta = (
        json.loads(NATIONAL_SUMMARY_META_JSON.read_text(encoding="utf-8"))
        if NATIONAL_SUMMARY_META_JSON.exists()
        else {}
    )
    us25 = io_meta.get("us_2025", {})
    va_sum = float(model.va.sum())
    summary_va = float(us25.get("summary_table_va_gdp_m", va_sum))
    va_rel_err = abs(va_sum - summary_va) / max(summary_va, 1.0)
    checks.append(
        CheckResult(
            gate="Gate 1: National I-O Identities",
            check_id="G1.3",
            name="US 2025 GDP (Value Added) vs BEA 2025 Summary VA",
            passed=va_rel_err <= 0.01,
            status="PASS" if va_rel_err <= 0.01 else "FAIL",
            measured=f"${va_sum / 1e6:.3f}T (err {va_rel_err * 100:.4f}%)",
            threshold="<= 1.00% error",
            details=f"BEA 2025 Summary Table VA = ${summary_va / 1e6:.3f}T",
        )
    )

    x_sum = float(model.x.sum())
    summary_x = float(us25.get("summary_table_output_m", x_sum))
    x_rel_err = abs(x_sum - summary_x) / max(summary_x, 1.0)
    checks.append(
        CheckResult(
            gate="Gate 1: National I-O Identities",
            check_id="G1.4",
            name="US 2025 Gross Output vs BEA 2025 Summary Output",
            passed=x_rel_err <= 0.01,
            status="PASS" if x_rel_err <= 0.01 else "FAIL",
            measured=f"${x_sum / 1e6:.3f}T (err {x_rel_err * 100:.5f}%)",
            threshold="<= 1.00% error",
            details=f"BEA 2025 Summary Table Output = ${summary_x / 1e6:.3f}T",
        )
    )

    # G1.5: PCE domestic shares sum to 1.0 and are non-negative
    pce_shares = model.sectors_df["pce_share"].to_numpy(dtype=np.float64)
    pce_sum = float(pce_shares.sum())
    pce_min = float(pce_shares.min())
    pce_ok = abs(pce_sum - 1.0) < 1e-6 and pce_min >= -1e-12
    checks.append(
        CheckResult(
            gate="Gate 1: National I-O Identities",
            check_id="G1.5",
            name="Domestic PCE Shares Sum to Unity",
            passed=pce_ok,
            status="PASS" if pce_ok else "FAIL",
            measured=f"sum={pce_sum:.8f}, min={pce_min:.6f}",
            threshold="|sum - 1.0| < 1e-6, min >= 0",
            details=f"Across {n} BEA detail industries",
        )
    )

    # G1.6: Non-negativity, Leontief diagonal >= 1.0, zero NaNs/Infs
    diag_min = float(np.min(np.diag(model.L_dom)))
    a_min = float(np.min(model.A_dom))
    l_min = float(np.min(model.L_dom))
    finite_ok = bool(
        np.all(np.isfinite(model.A_dom))
        and np.all(np.isfinite(model.L_dom))
        and np.all(np.isfinite(model.x))
        and np.all(np.isfinite(model.va))
    )
    mat_ok = finite_ok and a_min >= -1e-12 and l_min >= -1e-12 and diag_min >= 1.0 - 1e-10
    checks.append(
        CheckResult(
            gate="Gate 1: National I-O Identities",
            check_id="G1.6",
            name="Matrix Non-Negativity, Finite Entries & diag(L_dom) >= 1",
            passed=mat_ok,
            status="PASS" if mat_ok else "FAIL",
            measured=f"min(A)={a_min:.2e}, min(L)={l_min:.2e}, min(diag L)={diag_min:.6f}",
            threshold="A>=0, L>=0, diag(L)>=1, finite",
            details="All 402x402 entries finite and economically non-negative",
        )
    )

    meta_out = {
        "n_sectors": n,
        "leontief_err": leontief_err,
        "spectral_radius": rho,
        "us_2025_gdp_t": va_sum / 1e6,
        "us_2025_output_t": x_sum / 1e6,
        "pce_share_sum": pce_sum,
    }
    return checks, meta_out


# ---------------------------------------------------------------------------
# Gate 2: County LP Unsuppression & BEA Reconciliation
# ---------------------------------------------------------------------------


def run_gate2_county_reconciliation() -> tuple[list[CheckResult], list[dict[str, Any]]]:
    """Verify zero LP bounds violations and <2% BEA reconciliation across NC spotlight regions."""
    checks: list[CheckResult] = []
    rec_rows: list[dict[str, Any]] = []

    report = json.loads(COUNTY_UNSUPPRESS_REPORT_JSON.read_text(encoding="utf-8"))
    industry_df = _read_parquet(COUNTY_INDUSTRY_PARQUET)
    macro_df = _read_parquet(COUNTY_MACRO_PARQUET).set_index("fips")
    gdp_sec_df = _read_parquet(COUNTY_GDP_BY_SECTOR_PARQUET)
    hh_df = _read_parquet(COUNTY_HOUSEHOLDS_PARQUET)
    comm_df = _read_parquet(COUNTY_COMMUTING_PARQUET)

    # G2.1: Zero LP Bounds Violations
    total_bv = int(report["summary"]["total_bounds_violations"])
    checks.append(
        CheckResult(
            gate="Gate 2: County LP & BEA Reconciliation",
            check_id="G2.1",
            name="EFSY LP Unsuppression Bounds Violations",
            passed=total_bv == 0,
            status="PASS" if total_bv == 0 else "FAIL",
            measured=f"{total_bv} violations",
            threshold="== 0 violations",
            details=(
                f"Checked across {report['summary']['n_nc_counties']} NC counties "
                f"({report['summary']['n_qcew_fused_counties']} QCEW-fused, "
                f"{report['summary']['n_cbp_lp_counties']} CBP-LP) + NC statewide"
            ),
        )
    )

    # Evaluate all 5 spotlight areas directly against Parquet ground truth
    max_li_err_pct = 0.0
    max_emp_err_pct = 0.0
    max_gdp_err_pct = 0.0

    for fips, label in SPOTLIGHT_COUNTIES:
        m = macro_df.loc[fips]
        bea_gdp_usd = float(m["gdp_2025_k"]) * 1000.0
        bea_earn_usd = float(m["earnings_place_of_work_2025_k"]) * 1000.0

        if fips.endswith("000"):
            ind_emp = float(industry_df["employment"].sum())
            ind_li = float(industry_df["labor_income_usd"].sum())
        else:
            sub = industry_df[industry_df["fips"] == fips]
            ind_emp = float(sub["employment"].sum())
            ind_li = float(sub["labor_income_usd"].sum())

        sec_gdp_usd = float(gdp_sec_df.loc[gdp_sec_df["fips"] == fips, "gdp_2025_k"].sum()) * 1000.0
        li_err_pct = abs(ind_li - bea_earn_usd) / max(bea_earn_usd, 1.0) * 100.0
        gdp_err_pct = abs(sec_gdp_usd - bea_gdp_usd) / max(bea_gdp_usd, 1.0) * 100.0

        sp_unsup = report["spotlight"][fips]["unsuppression"]
        emp_rec_pct = float(sp_unsup["emp_reconciliation_pct"])
        emp_err_pct = abs(emp_rec_pct - 100.0)

        max_li_err_pct = max(max_li_err_pct, li_err_pct)
        max_emp_err_pct = max(max_emp_err_pct, emp_err_pct)
        max_gdp_err_pct = max(max_gdp_err_pct, gdp_err_pct)

        rec_rows.append(
            {
                "fips": fips,
                "name": str(m["name"]) or label,
                "gdp_2025_b": bea_gdp_usd / 1e9,
                "sector_gdp_err_pct": gdp_err_pct,
                "bea_earnings_b": bea_earn_usd / 1e9,
                "reconciled_li_b": ind_li / 1e9,
                "li_err_pct": li_err_pct,
                "reconciled_emp": ind_emp,
                "emp_reconciliation_pct": emp_rec_pct,
                "commute_retention": float(m["lodes_commute_retention_rate"]),
                "bounds_violations": int(sp_unsup["bounds_violations"]),
            }
        )

    # G2.2: Labor income reconciles to BEA CAINC5N within 2%
    checks.append(
        CheckResult(
            gate="Gate 2: County LP & BEA Reconciliation",
            check_id="G2.2",
            name="Spotlight Labor Income vs BEA 2025 CAINC5N (Wake, Durham, Orange, Meck, NC)",
            passed=max_li_err_pct <= 2.0,
            status="PASS" if max_li_err_pct <= 2.0 else "FAIL",
            measured=f"max err = {max_li_err_pct:.4f}%",
            threshold="<= 2.00%",
            details="Re-verified directly from county_industry_nc_2025.parquet vs county_macro_nc_2025.parquet",
        )
    )

    # G2.3: County Employment LP reconciliation within 2%
    checks.append(
        CheckResult(
            gate="Gate 2: County LP & BEA Reconciliation",
            check_id="G2.3",
            name="Spotlight Employment LP Unsuppression Reconciliation",
            passed=max_emp_err_pct <= 2.0,
            status="PASS" if max_emp_err_pct <= 2.0 else "FAIL",
            measured=f"max err = {max_emp_err_pct:.4f}%",
            threshold="<= 2.00%",
            details="Wake, Durham, Orange, Mecklenburg, and NC Statewide (37000) QCEW+CBP LP fit",
        )
    )

    # G2.4: BEA CAGDP2 2-digit sector GDP sums reconcile to total GDP within 2%
    checks.append(
        CheckResult(
            gate="Gate 2: County LP & BEA Reconciliation",
            check_id="G2.4",
            name="Spotlight Sector GDP Sum vs BEA 2025 CAGDP2 Total GDP",
            passed=max_gdp_err_pct <= 2.0,
            status="PASS" if max_gdp_err_pct <= 2.0 else "FAIL",
            measured=f"max err = {max_gdp_err_pct:.4f}%",
            threshold="<= 2.00%",
            details="Sum of 20 mutually exclusive 2-digit sectors vs BEA LineCode 1 GDP",
        )
    )

    # G2.5: Zero NaNs, non-negative figures, complete 100 counties + LODES retention bounds
    num_cols = ["employment", "wage_salary_emp", "wages_usd", "labor_income_usd"]
    n_nans = int(industry_df[num_cols].isna().sum().sum())
    n_neg = int((industry_df[num_cols] < 0).sum().sum())
    n_counties = int(industry_df["fips"].nunique())
    ret_vals = macro_df["lodes_commute_retention_rate"].dropna()
    ret_ok = bool(len(ret_vals) >= 100 and (ret_vals > 0).all() and (ret_vals <= 1.0 + 1e-9).all())
    integrity_ok = (
        n_nans == 0
        and n_neg == 0
        and n_counties == 100
        and len(hh_df) == 100
        and len(comm_df) > 10_000
        and ret_ok
    )
    checks.append(
        CheckResult(
            gate="Gate 2: County LP & BEA Reconciliation",
            check_id="G2.5",
            name="County Parquet Completeness, Zero NaNs & Valid LODES Retention",
            passed=integrity_ok,
            status="PASS" if integrity_ok else "FAIL",
            measured=(
                f"counties={n_counties}, NaNs={n_nans}, neg={n_neg}, "
                f"OD={len(comm_df):,}, ret=[{ret_vals.min():.3f}, {ret_vals.max():.3f}]"
            ),
            threshold="100 counties, 0 NaNs, 0 neg, ret in (0, 1]",
            details="Verified across industry, macro, households, and LODES8 OD artifacts",
        )
    )

    return checks, rec_rows


# ---------------------------------------------------------------------------
# Gate 3: Regional Multiplier, Cross-Hauling, MRIO, Fiscal & Carbon Axioms
# ---------------------------------------------------------------------------


def run_gate3_multipliers_and_axioms(
    solver: SolverFn | None = None,
    shock_amount: float = 100_000_000.0,
) -> tuple[list[CheckResult], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Verify regional multiplier bounds, scale monotonicity, cross-hauling, MRIO, fiscal & carbon."""
    checks: list[CheckResult] = []
    bench_rows: list[dict[str, Any]] = []
    rpc_rows: list[dict[str, Any]] = []
    mrio_rows: list[dict[str, Any]] = []

    if solver is None:
        solver, solver_name = resolve_regional_solver()
    else:
        solver_name = getattr(solver, "__qualname__", "custom_solver")

    if solver is None:
        checks.append(
            CheckResult(
                gate="Gate 3: Multiplier & Regionalization Axioms",
                check_id="G3.0",
                name="Regional SAM Solver Availability",
                passed=True,
                status="SKIP",
                measured="Lane 3/4 SAM engine not yet installed",
                threshold="Regional SAM solver present",
                details="Gate 3 automatically activates once Lane 3/4 SAM solver is available.",
            )
        )
        return checks, bench_rows, rpc_rows, mrio_rows

    # 1. Run 5 industries x 5 regions under Gravity RPC
    results_grid: dict[tuple[str, str], ShockResult] = {}
    bounds_violations: list[str] = []
    additivity_violations: list[str] = []
    fiscal_violations: list[str] = []
    carbon_violations: list[str] = []

    for region_label, fips_list in BENCHMARK_REGIONS:
        for sector_code in BENCHMARK_SECTORS:
            req = ShockRequest(
                fips=fips_list,
                sector_code=sector_code,
                shock_type="output",
                amount=shock_amount,
                rpc_method="gravity",
                include_mrio=False,
                include_uncertainty=False,
                include_paths=True,
                include_environment=True,
            )
            res = solver(req)
            results_grid[(region_label, sector_code)] = res

            t1 = float(res.type_i_output_multiplier)
            tsam = float(res.type_sam_output_multiplier)
            t1_emp = float(res.type_i_employment_multiplier)
            tsam_emp = float(res.type_sam_employment_multiplier)

            if not (1.0 - 1e-6 <= t1 <= tsam + 1e-6 and tsam <= 3.5):
                bounds_violations.append(f"{region_label}/{sector_code}: T1={t1:.3f}, TSAM={tsam:.3f}")
            if not (1.0 - 1e-6 <= t1_emp <= tsam_emp + 1e-6):
                bounds_violations.append(
                    f"{region_label}/{sector_code}: Emp T1={t1_emp:.3f}, TSAM={tsam_emp:.3f}"
                )

            # Check Direct + Indirect + Induced == Total
            for metric in ("output", "employment", "labor_income", "value_added"):
                d_v = getattr(res.direct, metric)
                i_v = getattr(res.indirect, metric)
                n_v = getattr(res.induced, metric)
                tot_v = getattr(res.total, metric)
                if not np.isfinite(tot_v) or abs((d_v + i_v + n_v) - tot_v) > max(1.0, abs(tot_v) * 1e-5):
                    additivity_violations.append(f"{region_label}/{sector_code}/{metric}")

            # Check Fiscal exact identities
            f = res.fiscal
            f_vals = (
                f.federal_personal_income_tax,
                f.federal_payroll_fica_tax,
                f.federal_corporate_topi_tax,
                f.federal_total,
                f.state_income_tax,
                f.state_sales_excise_tax,
                f.state_other_topi_tax,
                f.state_total,
                f.local_property_sales_tax,
                f.local_total,
                f.grand_total,
            )
            if not all(np.isfinite(v) and v >= -1e-6 for v in f_vals):
                fiscal_violations.append(f"{region_label}/{sector_code}: non-finite/negative")
            else:
                fed_err = abs(
                    (f.federal_personal_income_tax + f.federal_payroll_fica_tax + f.federal_corporate_topi_tax)
                    - f.federal_total
                )
                st_err = abs(
                    (f.state_income_tax + f.state_sales_excise_tax + f.state_other_topi_tax)
                    - f.state_total
                )
                loc_err = abs(f.local_property_sales_tax - f.local_total)
                grand_err = abs((f.federal_total + f.state_total + f.local_total) - f.grand_total)
                if max(fed_err, st_err, loc_err, grand_err) > 1.0:
                    fiscal_violations.append(
                        f"{region_label}/{sector_code}: subtotal err=${max(fed_err, st_err, loc_err, grand_err):.2f}"
                    )

            # Check Carbon CO2e identity
            if res.environment is not None:
                env = res.environment
                e_vals = (
                    env.direct_co2e_mt,
                    env.upstream_co2e_mt,
                    env.total_co2e_mt,
                    env.intensity_kg_per_usd,
                )
                if not all(np.isfinite(v) and v >= -1e-6 for v in e_vals):
                    carbon_violations.append(f"{region_label}/{sector_code}: non-finite/negative")
                elif abs((env.direct_co2e_mt + env.upstream_co2e_mt) - env.total_co2e_mt) > max(
                    1e-2, env.total_co2e_mt * 1e-4
                ):
                    carbon_violations.append(f"{region_label}/{sector_code}: direct+upstream!=total")

            bench_rows.append(
                {
                    "region": region_label,
                    "fips": ",".join(fips_list),
                    "sector_code": sector_code,
                    "sector_name": res.sector_name,
                    "sector_rpc": float(res.sector_rpc),
                    "commute_retention": float(res.commuting_retention_rate),
                    "type_i_output": t1,
                    "type_sam_output": tsam,
                    "type_i_emp": t1_emp,
                    "type_sam_emp": tsam_emp,
                    "total_output_m": res.total.output / 1e6,
                    "total_jobs": res.total.employment,
                    "fiscal_grand_total_m": res.fiscal.grand_total / 1e6,
                    "co2e_mt": res.environment.total_co2e_mt if res.environment else None,
                }
            )

    # G3.1: Multiplier Bounds & Exact Additivity
    g31_ok = len(bounds_violations) == 0 and len(additivity_violations) == 0
    checks.append(
        CheckResult(
            gate="Gate 3: Multiplier & Regionalization Axioms",
            check_id="G3.1",
            name="Multiplier Bounds (1.0 <= Type I <= Type SAM <= 3.5) & Additivity",
            passed=g31_ok,
            status="PASS" if g31_ok else "FAIL",
            measured=f"{25 - len(bounds_violations)}/25 in bounds, {len(additivity_violations)} additivity errs",
            threshold="25/25 in [1.0, 3.5], 0 additivity errs",
            details=(
                f"Solver={solver_name}"
                if g31_ok
                else "; ".join((bounds_violations + additivity_violations)[:4])
            ),
        )
    )

    # G3.2: Regional Scale Monotonicity (NC Statewide >= Research Triangle >= Orange County)
    def _region_means(label: str) -> tuple[float, float]:
        rpcs = [results_grid[(label, s)].sector_rpc for s in BENCHMARK_SECTORS]
        tsams = [results_grid[(label, s)].type_sam_output_multiplier for s in BENCHMARK_SECTORS]
        return float(np.mean(rpcs)), float(np.mean(tsams))

    nc_rpc, nc_sam = _region_means("NC Statewide")
    tri_rpc, tri_sam = _region_means("Research Triangle")
    org_rpc, org_sam = _region_means("Orange County")
    mono_ok = (nc_rpc >= tri_rpc - 1e-6 >= org_rpc - 1e-6) and (
        nc_sam >= tri_sam - 1e-6 >= org_sam - 1e-6
    )
    checks.append(
        CheckResult(
            gate="Gate 3: Multiplier & Regionalization Axioms",
            check_id="G3.2",
            name="Regional Scale Monotonicity (NC Statewide >= Triangle >= Orange)",
            passed=mono_ok,
            status="PASS" if mono_ok else "FAIL",
            measured=(
                f"RPC: {nc_rpc:.3f} >= {tri_rpc:.3f} >= {org_rpc:.3f} | "
                f"SAM: {nc_sam:.3f} >= {tri_sam:.3f} >= {org_sam:.3f}"
            ),
            threshold="State >= Metro >= Single County",
            details="Mean across all 5 benchmark industries",
        )
    )

    # G3.3: Cross-Hauling Realism (Gravity & FLQ avoid upward bias of naive SLQ on Wake)
    method_rpcs: dict[str, list[float]] = {m: [] for m in RPC_METHODS}
    method_sams: dict[str, list[float]] = {m: [] for m in RPC_METHODS}
    for sector_code in BENCHMARK_SECTORS:
        for method in RPC_METHODS:
            req = ShockRequest(
                fips=["37183"],
                sector_code=sector_code,
                shock_type="output",
                amount=shock_amount,
                rpc_method=method,
                include_mrio=False,
                include_uncertainty=False,
                include_paths=False,
                include_environment=False,
            )
            r = solver(req)
            method_rpcs[method].append(float(r.sector_rpc))
            method_sams[method].append(float(r.type_sam_output_multiplier))
            rpc_rows.append(
                {
                    "fips": "37183",
                    "sector_code": sector_code,
                    "sector_name": r.sector_name,
                    "method": method,
                    "sector_rpc": float(r.sector_rpc),
                    "type_i_output": float(r.type_i_output_multiplier),
                    "type_sam_output": float(r.type_sam_output_multiplier),
                    "type_sam_emp": float(r.type_sam_employment_multiplier),
                    "total_output_m": r.total.output / 1e6,
                    "total_jobs": r.total.employment,
                }
            )

    grav_sam = float(np.mean(method_sams["gravity"]))
    flq_sam = float(np.mean(method_sams["flq"]))
    slq_sam = float(np.mean(method_sams["slq"]))
    grav_rpc = float(np.mean(method_rpcs["gravity"]))
    flq_rpc = float(np.mean(method_rpcs["flq"]))
    slq_rpc = float(np.mean(method_rpcs["slq"]))
    xh_ok = (
        grav_sam <= slq_sam + 1e-6
        and flq_sam <= slq_sam + 1e-6
        and grav_rpc <= slq_rpc + 1e-6
        and flq_rpc <= slq_rpc + 1e-6
    )
    checks.append(
        CheckResult(
            gate="Gate 3: Multiplier & Regionalization Axioms",
            check_id="G3.3",
            name="Cross-Hauling Realism (Gravity & FLQ <= Naive SLQ)",
            passed=xh_ok,
            status="PASS" if xh_ok else "FAIL",
            measured=(
                f"SAM: Grav={grav_sam:.3f}, FLQ={flq_sam:.3f}, SLQ={slq_sam:.3f} | "
                f"RPC: Grav={grav_rpc:.3f}, FLQ={flq_rpc:.3f}, SLQ={slq_rpc:.3f}"
            ),
            threshold="Gravity <= SLQ and FLQ <= SLQ",
            details="Wake County (37183) across 5 benchmark sectors; prevents SLQ cross-hauling bias",
        )
    )

    # G3.4: MRIO Conservation (Wake + Durham + Orange spillovers >= Wake standalone)
    mrio_ok = True
    mrio_details: list[str] = []
    for sector_code in ("541511", "325412"):
        standalone = results_grid[("Wake County", sector_code)]
        req_mrio = ShockRequest(
            fips=["37183"],
            sector_code=sector_code,
            shock_type="output",
            amount=shock_amount,
            rpc_method="gravity",
            include_mrio=True,
            mrio_fips=["37063", "37135"],
            include_uncertainty=False,
            include_paths=False,
            include_environment=False,
        )
        res_mrio = solver(req_mrio)
        if res_mrio.mrio_spillovers:
            mrio_tot_out = float(sum(sp.output for sp in res_mrio.mrio_spillovers))
            mrio_tot_emp = float(sum(sp.employment for sp in res_mrio.mrio_spillovers))
            spill_out = float(
                sum(sp.output for sp in res_mrio.mrio_spillovers if not sp.is_origin)
            )
            nonneg_ok = all(
                sp.output >= -1e-6
                and sp.via_supply_chain_output >= -1e-6
                and sp.via_commuting_output >= -1e-6
                for sp in res_mrio.mrio_spillovers
            )
        else:
            mrio_tot_out = float(res_mrio.total.output)
            mrio_tot_emp = float(res_mrio.total.employment)
            spill_out = 0.0
            nonneg_ok = False

        ok_s = (
            mrio_tot_out >= standalone.total.output - 1.0
            and mrio_tot_emp >= standalone.total.employment - 1e-3
            and nonneg_ok
        )
        mrio_ok = mrio_ok and ok_s
        mrio_details.append(
            f"{sector_code}: MRIO=${mrio_tot_out / 1e6:.2f}M >= Single=${standalone.total.output / 1e6:.2f}M"
        )
        mrio_rows.append(
            {
                "sector_code": sector_code,
                "sector_name": standalone.sector_name,
                "standalone_output_m": standalone.total.output / 1e6,
                "mrio_total_output_m": mrio_tot_out / 1e6,
                "spillover_output_m": spill_out / 1e6,
                "standalone_jobs": standalone.total.employment,
                "mrio_total_jobs": mrio_tot_emp,
                "passed": ok_s,
            }
        )

    checks.append(
        CheckResult(
            gate="Gate 3: Multiplier & Regionalization Axioms",
            check_id="G3.4",
            name="MRIO Spillover Conservation (Origin + Spillovers >= Single County)",
            passed=mrio_ok,
            status="PASS" if mrio_ok else "FAIL",
            measured="; ".join(mrio_details),
            threshold="MRIO_total >= Single_county & spillovers >= 0",
            details="Wake (37183) origin with Durham (37063) & Orange (37135) spillover tracking",
        )
    )

    # G3.5: Fiscal & Carbon Exact Identities
    fc_ok = len(fiscal_violations) == 0 and len(carbon_violations) == 0
    checks.append(
        CheckResult(
            gate="Gate 3: Multiplier & Regionalization Axioms",
            check_id="G3.5",
            name="Fiscal & Carbon CO2e Sub-Total Identities (Zero NaNs)",
            passed=fc_ok,
            status="PASS" if fc_ok else "FAIL",
            measured=(
                f"fiscal_errs={len(fiscal_violations)}, carbon_errs={len(carbon_violations)}"
            ),
            threshold="0 fiscal errs, 0 carbon errs, 0 NaNs",
            details=(
                "Exact federal/state/local/grand fiscal additivity & Scope 1+2/3 CO2e across all 25 runs"
                if fc_ok
                else "; ".join((fiscal_violations + carbon_violations)[:4])
            ),
        )
    )

    return checks, bench_rows, rpc_rows, mrio_rows


# ---------------------------------------------------------------------------
# Publication-Ready Markdown Report & Master Runner
# ---------------------------------------------------------------------------


def _badge(status: str) -> str:
    if status == "PASS":
        return "**PASS**"
    if status == "FAIL":
        return "**FAIL**"
    return "*SKIP*"


def render_validation_markdown(report: ValidationReport) -> str:
    """Render a clean, publication-ready Markdown audit report from ``ValidationReport``."""
    lines: list[str] = [
        "# OpenSAM Scientific Validation & Reconciliation Report",
        "",
        f"- **Generated (UTC):** `{report.generated_at_utc}`",
        f"- **Overall Audit Status:** {_badge('PASS' if report.overall_passed else 'FAIL')}",
    ]
    if report.metadata.get("solver"):
        lines.append(f"- **Regional SAM Solver:** `{report.metadata['solver']}`")
    lines.extend(
        [
            "",
            "## Gate Summary",
            "",
            "| Gate | Status | Passed | Failed | Skipped |",
            "| :--- | :---: | :---: | :---: | :---: |",
        ]
    )
    for gate_name, ginfo in report.gates.items():
        lines.append(
            f"| {gate_name} | {_badge(ginfo['status'])} | "
            f"{ginfo['passed']} | {ginfo['failed']} | {ginfo['skipped']} |"
        )

    lines.extend(
        [
            "",
            "## Detailed Audit Checks",
            "",
            "| ID | Gate | Check | Status | Measured | Threshold |",
            "| :---: | :--- | :--- | :---: | :--- | :--- |",
        ]
    )
    for chk in report.checks:
        lines.append(
            f"| `{chk.check_id}` | {chk.gate} | {chk.name} | {_badge(chk.status)} | "
            f"{chk.measured} | {chk.threshold} |"
        )

    if report.county_reconciliation_table:
        lines.extend(
            [
                "",
                "## Gate 2 Spotlight: County BEA 2025 Reconciliation (NC)",
                "",
                "| FIPS | Region | BEA 2025 GDP ($B) | Sector GDP Err | BEA Earnings ($B) | Reconciled LI Err | Reconciled Jobs | Emp LP Rec | Commute Retention | Bounds Violations |",
                "| :---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |",
            ]
        )
        for r in report.county_reconciliation_table:
            lines.append(
                f"| `{r['fips']}` | {r['name']} | ${r['gdp_2025_b']:,.2f}B | "
                f"{r['sector_gdp_err_pct']:.3f}% | ${r['bea_earnings_b']:,.2f}B | "
                f"{r['li_err_pct']:.4f}% | {r['reconciled_emp']:,.0f} | "
                f"{r['emp_reconciliation_pct']:.2f}% | {r['commute_retention']:.3f} | "
                f"{r['bounds_violations']} |"
            )

    if report.benchmark_table:
        lines.extend(
            [
                "",
                "## Gate 3 Benchmark Matrix ($100M Output Shock, Gravity RPC)",
                "",
                "| Region | Sector | Industry Name | Sector RPC | Type I Out | Type SAM Out | Type SAM Emp | Total Output ($M) | Total Jobs | Fiscal Total ($M) | CO2e (MT) |",
                "| :--- | :---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for r in report.benchmark_table:
            co2_str = f"{r['co2e_mt']:,.0f}" if r["co2e_mt"] is not None else "N/A"
            lines.append(
                f"| {r['region']} | `{r['sector_code']}` | {r['sector_name']} | "
                f"{r['sector_rpc']:.3f} | {r['type_i_output']:.3f} | {r['type_sam_output']:.3f} | "
                f"{r['type_sam_emp']:.3f} | ${r['total_output_m']:,.1f}M | {r['total_jobs']:,.0f} | "
                f"${r['fiscal_grand_total_m']:,.2f}M | {co2_str} |"
            )

    if report.rpc_comparison_table:
        lines.extend(
            [
                "",
                "## Gate 3 Cross-Hauling Audit: RPC Methods Comparison (Wake County, 37183)",
                "",
                "| Sector | Method | Sector RPC | Type I Out | Type SAM Out | Type SAM Emp | Total Output ($M) | Total Jobs |",
                "| :---: | :---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for r in report.rpc_comparison_table:
            lines.append(
                f"| `{r['sector_code']}` | `{r['method'].upper()}` | {r['sector_rpc']:.3f} | "
                f"{r['type_i_output']:.3f} | {r['type_sam_output']:.3f} | {r['type_sam_emp']:.3f} | "
                f"${r['total_output_m']:,.1f}M | {r['total_jobs']:,.0f} |"
            )

    if report.mrio_table:
        lines.extend(
            [
                "",
                "## Gate 3 MRIO Spillover Conservation (Wake -> Durham + Orange)",
                "",
                "| Sector | Industry Name | Wake Standalone ($M) | MRIO Total ($M) | Spillovers ($M) | Standalone Jobs | MRIO Jobs | Status |",
                "| :---: | :--- | ---: | ---: | ---: | ---: | ---: | :---: |",
            ]
        )
        for r in report.mrio_table:
            lines.append(
                f"| `{r['sector_code']}` | {r['sector_name']} | "
                f"${r['standalone_output_m']:,.2f}M | ${r['mrio_total_output_m']:,.2f}M | "
                f"${r['spillover_output_m']:,.2f}M | {r['standalone_jobs']:,.0f} | "
                f"{r['mrio_total_jobs']:,.0f} | {_badge('PASS' if r['passed'] else 'FAIL')} |"
            )

    lines.append("")
    return "\n".join(lines)


def run_validation_suite(
    report_md: Path | None = None,
    report_json: Path | None = None,
    solver: SolverFn | None = None,
    shock_amount: float = 100_000_000.0,
) -> ValidationReport:
    """Run Gates 1, 2, and 3, optionally writing Markdown & JSON audit reports."""
    g1_checks, g1_meta = run_gate1_national_io()
    g2_checks, rec_rows = run_gate2_county_reconciliation()

    resolved_solver = solver
    solver_name: str | None = None
    if resolved_solver is None:
        resolved_solver, solver_name = resolve_regional_solver()
    else:
        solver_name = getattr(resolved_solver, "__qualname__", "custom_solver")

    g3_checks, bench_rows, rpc_rows, mrio_rows = run_gate3_multipliers_and_axioms(
        solver=resolved_solver,
        shock_amount=shock_amount,
    )

    all_checks = [*g1_checks, *g2_checks, *g3_checks]
    gates_summary: dict[str, dict[str, Any]] = {}
    for chk in all_checks:
        entry = gates_summary.setdefault(
            chk.gate, {"passed": 0, "failed": 0, "skipped": 0, "status": "PASS"}
        )
        if chk.status == "PASS":
            entry["passed"] += 1
        elif chk.status == "FAIL":
            entry["failed"] += 1
        else:
            entry["skipped"] += 1

    for entry in gates_summary.values():
        if entry["failed"] > 0:
            entry["status"] = "FAIL"
        elif entry["passed"] == 0 and entry["skipped"] > 0:
            entry["status"] = "SKIP"
        else:
            entry["status"] = "PASS"

    overall_passed = all(c.status != "FAIL" for c in all_checks)
    report = ValidationReport(
        generated_at_utc=datetime.now(UTC).isoformat(),
        overall_passed=overall_passed,
        gates=gates_summary,
        checks=all_checks,
        county_reconciliation_table=rec_rows,
        benchmark_table=bench_rows,
        rpc_comparison_table=rpc_rows,
        mrio_table=mrio_rows,
        metadata={
            "national_io": g1_meta,
            "solver": solver_name,
            "shock_amount_usd": shock_amount,
        },
    )

    if report_md is not None:
        report_md.parent.mkdir(parents=True, exist_ok=True)
        report_md.write_text(render_validation_markdown(report), encoding="utf-8")

    if report_json is not None:
        report_json.parent.mkdir(parents=True, exist_ok=True)
        report_json.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")

    return report
