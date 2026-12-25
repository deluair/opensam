"""OpenSAM Command-Line Interface (Typer + Rich).

Registered as ``opensam`` via ``pyproject.toml``::

    opensam build --state NC
    opensam fetch --state TN --counties 47093
    opensam shock --fips 37183 --sector 541511 --output 100000000 --rpc gravity --mrio 37063,37135 --uq
    opensam shock --fips 48453 --sector 325412 --output 50000000 --price-basis purchaser --crowding-out --unemployment 0.035
    opensam contribution --fips 37063 --sectors 325412,325414
    opensam lifecycle --preset ai_datacenter_10yr --fips 48453 --discount-rate 0.035
    opensam margins --sector 325412 --channel pce
    opensam compare-rpc --fips 37183 --sector 325412 --output 100000000
    opensam sectors --query software
    opensam counties --state NC
    opensam validate --report VALIDATION_REPORT.md
    opensam mcp
    opensam serve --host 127.0.0.1 --port 8090
"""

from __future__ import annotations

import importlib
import json
import math
from pathlib import Path
from typing import Annotated

import duckdb
import typer
from pydantic import ValidationError
from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from opensam.engine.contribution import ContributionResult, run_industry_contribution
from opensam.engine.dynamic import (
    LIFECYCLE_PRESETS,
    CrowdingOutConfig,
    LifecycleRequest,
    LifecycleResult,
    get_lifecycle_preset,
    list_lifecycle_presets,
    run_lifecycle_scenario,
)
from opensam.engine.margins import MarginSplit, get_margin_split
from opensam.ingest.us_fetcher import (
    STATE_ABBR_TO_NAME,
    fetch_and_build_state,
    fetch_national_bea_io,
    list_built_states,
    normalize_state_abbr,
    state_artifact_paths,
)
from opensam.schemas import (
    NATIONAL_SECTORS_PARQUET,
    PROCESSED_DIR,
    RPCMethod,
    ShockRequest,
    ShockResult,
    ShockType,
)
from opensam.validation.benchmark import (
    RPC_METHODS,
    resolve_regional_solver,
    run_validation_suite,
)

app = typer.Typer(
    name="opensam",
    help="OpenSAM: Clean-room US Regional Input-Output & Social Accounting Matrix (SAM) Engine.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()


# ---------------------------------------------------------------------------
# Formatting & Parsing Helpers
# ---------------------------------------------------------------------------


def _fmt_usd(val: float) -> str:
    abs_v = abs(val)
    sign = "-" if val < 0 else ""
    if abs_v >= 1e9:
        return f"{sign}${abs_v / 1e9:,.2f}B"
    if abs_v >= 1e6:
        return f"{sign}${abs_v / 1e6:,.2f}M"
    if abs_v >= 1e3:
        return f"{sign}${abs_v / 1e3:,.1f}K"
    return f"{sign}${abs_v:,.0f}"


def _parse_fips_csv(raw: str | None) -> list[str]:
    if not raw:
        return []
    out: list[str] = []
    for part in raw.split(","):
        cleaned = part.strip()
        if cleaned:
            out.append(cleaned.zfill(5))
    return out


def _resolve_shock_input(
    output: float | None,
    employment: float | None,
    labor_income: float | None,
) -> tuple[ShockType, float]:
    provided: list[tuple[ShockType, float]] = []
    if output is not None:
        provided.append(("output", output))
    if employment is not None:
        provided.append(("employment", employment))
    if labor_income is not None:
        provided.append(("labor_income", labor_income))

    if len(provided) == 0:
        console.print(
            "[bold red]Error:[/bold red] Provide exactly one shock magnitude: "
            "--output, --employment, or --labor-income."
        )
        raise typer.Exit(code=2)
    if len(provided) > 1:
        console.print(
            "[bold red]Error:[/bold red] Provide only ONE of --output, --employment, or --labor-income."
        )
        raise typer.Exit(code=2)

    shock_type, amount = provided[0]
    if not math.isfinite(amount) or amount <= 0:
        console.print(
            f"[bold red]Error:[/bold red] Shock amount must be finite and positive, got {amount}."
        )
        raise typer.Exit(code=2)
    return shock_type, float(amount)


def _require_regional_solver():
    solver, solver_name = resolve_regional_solver()
    if solver is None:
        console.print(
            "[bold red]Error:[/bold red] Regional SAM solver engine is not available "
            "in opensam.engine. Ensure regional SAM modules are installed and built."
        )
        raise typer.Exit(code=1)
    return solver, solver_name


def _render_shock_result(res: ShockResult) -> None:
    """Render full Rich multi-table report for a ``ShockResult``."""
    shock_desc = (
        f"{res.input_amount:,.0f} jobs"
        if res.shock_type == "employment"
        else f"{_fmt_usd(res.input_amount)} ({res.shock_type.replace('_', ' ')})"
    )
    header_text = (
        f"[bold cyan]{res.region_name}[/bold cyan] ([dim]{', '.join(res.region_fips)}[/dim])\n"
        f"[bold]Sector:[/bold] {res.sector_code} — {res.sector_name}\n"
        f"[bold]Shock:[/bold] {shock_desc}  |  "
        f"[bold]Price Basis:[/bold] {res.price_basis.upper()}  |  "
        f"[bold]RPC Method:[/bold] {res.rpc_method.upper()} (sector RPC={res.sector_rpc:.3f})  |  "
        f"[bold]Commuting Retention:[/bold] {res.commuting_retention_rate:.1%}"
    )
    console.print(Panel(header_text, title="OpenSAM Economic Impact Analysis", border_style="cyan"))

    # 1. Core Impact Breakdown Table
    imp_table = Table(title="Economic Impact Summary", box=box.ROUNDED, show_lines=False)
    imp_table.add_column("Effect", style="bold")
    imp_table.add_column("Output", justify="right")
    imp_table.add_column("Employment (Jobs)", justify="right")
    imp_table.add_column("Labor Income", justify="right")
    imp_table.add_column("Value Added (GDP)", justify="right")

    for label, bd, style in (
        ("Direct", res.direct, ""),
        ("Indirect (Supply Chain)", res.indirect, ""),
        ("Induced (Household)", res.induced, ""),
        ("Total Impact", res.total, "bold green"),
    ):
        imp_table.add_row(
            label,
            _fmt_usd(bd.output),
            f"{bd.employment:,.1f}",
            _fmt_usd(bd.labor_income),
            _fmt_usd(bd.value_added),
            style=style,
        )
    console.print(imp_table)

    # 2. Multipliers & Uncertainty Table
    mult_table = Table(title="Regional Multipliers & Uncertainty", box=box.ROUNDED)
    mult_table.add_column("Metric", style="bold")
    mult_table.add_column("Type I", justify="right")
    mult_table.add_column("Type SAM", justify="right")
    mult_table.add_row(
        "Output Multiplier",
        f"{res.type_i_output_multiplier:.3f}",
        f"{res.type_sam_output_multiplier:.3f}",
    )
    mult_table.add_row(
        "Employment Multiplier",
        f"{res.type_i_employment_multiplier:.3f}",
        f"{res.type_sam_employment_multiplier:.3f}",
    )
    mult_table.add_row("Labor Income Multiplier", "—", f"{res.type_sam_labor_income_multiplier:.3f}")
    mult_table.add_row("Value Added Multiplier", "—", f"{res.type_sam_va_multiplier:.3f}")

    if res.uncertainty is not None:
        uq = res.uncertainty
        mult_table.add_row(
            f"Type SAM Output 90% CI (n={uq.n_draws})",
            f"p50={uq.type_sam_output_p50:.3f}",
            f"[{uq.type_sam_output_p05:.3f}, {uq.type_sam_output_p95:.3f}]",
            style="cyan",
        )
        mult_table.add_row(
            "Total Output 90% CI",
            "—",
            f"[{_fmt_usd(uq.total_output_p05)}, {_fmt_usd(uq.total_output_p95)}]",
            style="cyan",
        )
        mult_table.add_row(
            "Total Employment 90% CI",
            "—",
            f"[{uq.total_employment_p05:,.0f}, {uq.total_employment_p95:,.0f}] jobs",
            style="cyan",
        )
    console.print(mult_table)

    # 3. Fiscal Tax Impact Table
    f = res.fiscal
    fis_table = Table(title=f"Fiscal / Tax Revenue Impact ({f.state_abbr})", box=box.ROUNDED)
    fis_table.add_column("Jurisdiction & Revenue Stream", style="bold")
    fis_table.add_column("Estimated Revenue", justify="right")
    fis_table.add_row("Federal Personal Income Tax", _fmt_usd(f.federal_personal_income_tax))
    fis_table.add_row("Federal Payroll (FICA) Tax", _fmt_usd(f.federal_payroll_fica_tax))
    fis_table.add_row("Federal Corporate & TOPI", _fmt_usd(f.federal_corporate_topi_tax))
    fis_table.add_row("Federal Subtotal", _fmt_usd(f.federal_total), style="bold")
    fis_table.add_row(f"State ({f.state_abbr}) Income Tax", _fmt_usd(f.state_income_tax))
    fis_table.add_row(f"State ({f.state_abbr}) Sales & Excise Tax", _fmt_usd(f.state_sales_excise_tax))
    fis_table.add_row(f"State ({f.state_abbr}) Other TOPI", _fmt_usd(f.state_other_topi_tax))
    fis_table.add_row("State Subtotal", _fmt_usd(f.state_total), style="bold")
    fis_table.add_row("Local Property & Sales Tax", _fmt_usd(f.local_property_sales_tax))
    fis_table.add_row("Grand Total Tax Revenue", _fmt_usd(f.grand_total), style="bold green")
    console.print(fis_table)

    # 4. Environmental / Carbon Footprint Table
    if res.environment is not None:
        env = res.environment
        env_table = Table(title="Carbon Footprint (EPA USEEIO GHG Factors)", box=box.ROUNDED)
        env_table.add_column("Scope", style="bold")
        env_table.add_column("Emissions", justify="right")
        env_table.add_row("Direct (Scope 1)", f"{env.direct_co2e_mt:,.1f} MT CO2e")
        env_table.add_row("Upstream & Induced (Scope 2/3)", f"{env.upstream_co2e_mt:,.1f} MT CO2e")
        env_table.add_row("Total Lifecycle Emissions", f"{env.total_co2e_mt:,.1f} MT CO2e", style="bold yellow")
        env_table.add_row("Carbon Intensity", f"{env.intensity_kg_per_usd:.4f} kg CO2e / USD")
        console.print(env_table)

    # 5. Top-10 Affected Industries
    if res.top_sectors:
        sec_table = Table(title="Top 10 Affected Industries", box=box.ROUNDED)
        sec_table.add_column("Code", style="cyan")
        sec_table.add_column("Industry")
        sec_table.add_column("RPC", justify="right")
        sec_table.add_column("Direct", justify="right")
        sec_table.add_column("Indirect", justify="right")
        sec_table.add_column("Induced", justify="right")
        sec_table.add_column("Total Output", justify="right", style="bold")
        sec_table.add_column("Jobs", justify="right")
        for s in res.top_sectors[:10]:
            sec_table.add_row(
                s.code,
                s.name[:44],
                f"{s.rpc:.2f}",
                _fmt_usd(s.direct_output),
                _fmt_usd(s.indirect_output),
                _fmt_usd(s.induced_output),
                _fmt_usd(s.total_output),
                f"{s.total_employment:,.1f}",
            )
        console.print(sec_table)

    # 6. MRIO Spillovers
    if res.mrio_spillovers:
        mrio_table = Table(title="Multi-Regional (MRIO) County Spillovers", box=box.ROUNDED)
        mrio_table.add_column("FIPS", style="cyan")
        mrio_table.add_column("County")
        mrio_table.add_column("Role")
        mrio_table.add_column("Supply Chain", justify="right")
        mrio_table.add_column("Commuting", justify="right")
        mrio_table.add_column("Total Output", justify="right", style="bold")
        mrio_table.add_column("Jobs", justify="right")
        for sp in res.mrio_spillovers:
            mrio_table.add_row(
                sp.fips,
                sp.name,
                "[bold green]Origin[/bold green]" if sp.is_origin else "Spillover",
                _fmt_usd(sp.via_supply_chain_output),
                _fmt_usd(sp.via_commuting_output),
                _fmt_usd(sp.output),
                f"{sp.employment:,.1f}",
            )
        console.print(mrio_table)

    # 7. Supply Chain Paths
    if res.supply_chain_paths:
        path_table = Table(title="Top Structural Supply-Chain Paths", box=box.ROUNDED)
        path_table.add_column("Tier", justify="center")
        path_table.add_column("Pathway")
        path_table.add_column("Output", justify="right")
        path_table.add_column("% Indirect", justify="right")
        for p in res.supply_chain_paths[:10]:
            chain = " -> ".join(
                f"{c} ({n[:22]})" for c, n in zip(p.path_codes, p.path_names, strict=False)
            )
            path_table.add_row(
                f"T{p.tier}",
                chain,
                _fmt_usd(p.output_usd),
                f"{p.share_of_indirect_pct:.2f}%",
            )
        console.print(path_table)

    # 8. Optional BEA Purchaser-to-Producer Margining Summary
    if res.margin_applied is not None:
        m_tbl = Table(title="BEA 2017 Purchaser-to-Producer Margin Split Applied", box=box.ROUNDED)
        m_tbl.add_column("Metric", style="bold")
        m_tbl.add_column("Value", justify="right")
        m_tbl.add_row("Demand Channel", str(res.margin_applied.get("demand_channel", "auto")))
        if "producer_share" in res.margin_applied:
            m_tbl.add_row("Producer Share", f"{float(res.margin_applied['producer_share']):.1%}")
        if "total_margin_share" in res.margin_applied:
            m_tbl.add_row("Trade & Freight Margin", f"{float(res.margin_applied['total_margin_share']):.1%}")
        console.print(m_tbl)

    # 9. Optional CGE-Lite Supply-Constrained Crowding-Out Comparison
    if res.supply_constrained is not None:
        sc = res.supply_constrained
        c_tbl = Table(
            title=(
                f"CGE-Lite Supply-Constrained Crowding-Out "
                f"(Regime: {str(sc.get('labor_market_regime', '')).upper()}, "
                f"phi={float(sc.get('crowding_out_factor_phi', 0.0)):.1%})"
            ),
            box=box.ROUNDED,
        )
        c_tbl.add_column("Scenario", style="bold")
        c_tbl.add_column("Output", justify="right")
        c_tbl.add_column("Jobs", justify="right")
        c_tbl.add_column("Labor Income", justify="right")
        c_tbl.add_column("Value Added", justify="right")
        for label, key, style in (
            ("Unconstrained SAM", "unconstrained", ""),
            ("Supply-Constrained (CGE-Lite)", "constrained", "bold cyan"),
            ("Crowded Out", "crowded_out", "yellow"),
        ):
            blk = sc.get(key) or {}
            c_tbl.add_row(
                label,
                _fmt_usd(float(blk.get("output", 0.0))),
                f"{float(blk.get('employment', 0.0)):,.1f}",
                _fmt_usd(float(blk.get("labor_income", 0.0))),
                _fmt_usd(float(blk.get("value_added", 0.0))),
                style=style,
            )
        console.print(c_tbl)


# ---------------------------------------------------------------------------
# CLI Commands
# ---------------------------------------------------------------------------


@app.command("build")
def cmd_build(
    state: Annotated[str, typer.Option("--state", "-s", help="2-letter US state abbr (e.g. NC, TN, TX).")] = "NC",
    counties: Annotated[
        str | None,
        typer.Option("--counties", "-c", help="Optional comma-separated 5-digit FIPS for QCEW fusion."),
    ] = None,
    force: Annotated[
        bool,
        typer.Option("--force", help="Force re-download and rebuild even if cached artifacts exist."),
    ] = False,
) -> None:
    """Build National 402-sector BEA I-O core + state county SAM database in one command."""
    try:
        abbr = normalize_state_abbr(state)
    except ValueError as exc:
        console.print(f"[bold red]Error:[/bold red] {exc}")
        raise typer.Exit(code=2) from exc
    console.print(f"[bold cyan]OpenSAM Build[/bold cyan] — National BEA I-O + {STATE_ABBR_TO_NAME[abbr]} ({abbr})")

    nat_meta = fetch_national_bea_io(force=force, build=True)
    u25 = nat_meta.get("us_2025", {})
    if u25:
        console.print(
            f"  [green]National I-O 2025 ready:[/green] "
            f"GDP=${u25['ras_total_va_gdp_m'] / 1e6:.2f}T | "
            f"Output=${u25['ras_total_output_m'] / 1e6:.2f}T | "
            f"rho(A)={u25['spectral_radius_A_dom']:.4f}"
        )

    county_list = _parse_fips_csv(counties) if counties else None
    report = fetch_and_build_state(state_abbr=abbr, qcew_counties=county_list, force=force)
    _print_state_build_summary(report)


@app.command("fetch")
def cmd_fetch(
    state: Annotated[str, typer.Option("--state", "-s", help="Any US state abbr, FIPS, or name (e.g. TN, CA, 47).")],
    counties: Annotated[
        str | None,
        typer.Option("--counties", "-c", help="Comma-separated 5-digit county FIPS for BLS QCEW fusion (default: top 5 by GDP)."),
    ] = None,
    year_qcew: Annotated[int, typer.Option("--year-qcew", help="Target BLS QCEW annual year.")] = 2025,
    year_cbp: Annotated[int, typer.Option("--year-cbp", help="Target Census CBP year.")] = 2023,
    year_acs: Annotated[int, typer.Option("--year-acs", help="Target Census ACS 5-year vintage.")] = 2024,
    year_lodes: Annotated[int, typer.Option("--year-lodes", help="Target Census LODES8 year (falls back to -1/-2).")] = 2024,
    top_qcew: Annotated[int, typer.Option("--top-qcew", help="Auto-fetch QCEW for top-N counties by GDP if --counties omitted.")] = 5,
    force: Annotated[bool, typer.Option("--force", help="Force re-download of raw federal API files.")] = False,
) -> None:
    """Download federal APIs & build county SAM tables on demand for ANY US state."""
    try:
        abbr = normalize_state_abbr(state)
    except ValueError as exc:
        console.print(f"[bold red]Error:[/bold red] {exc}")
        raise typer.Exit(code=2) from exc
    county_list = _parse_fips_csv(counties) if counties else None
    console.print(
        f"[bold cyan]Fetching {STATE_ABBR_TO_NAME[abbr]} ({abbr})[/bold cyan] "
        f"from Census CBP/ACS/LODES8 + BLS QCEW + BEA Regional..."
    )
    report = fetch_and_build_state(
        state_abbr=abbr,
        qcew_counties=county_list,
        year_qcew=year_qcew,
        year_cbp=year_cbp,
        year_acs=year_acs,
        year_lodes=year_lodes,
        top_n_qcew=top_qcew,
        force=force,
    )
    _print_state_build_summary(report)


def _print_state_build_summary(report: dict) -> None:
    s = report["summary"]
    tbl = Table(
        title=f"{report['state_name']} ({report['state']}) — {report['year']} County SAM Build Summary",
        box=box.ROUNDED,
    )
    tbl.add_column("FIPS", style="cyan")
    tbl.add_column("Region")
    tbl.add_column("BEA GDP", justify="right")
    tbl.add_column("Jobs", justify="right")
    tbl.add_column("Labor Income", justify="right")
    tbl.add_column("LI vs BEA", justify="right")
    tbl.add_column("Retention", justify="right")
    tbl.add_column("Mode")

    for fips, sp in report.get("spotlight", {}).items():
        ret = sp.get("lodes_commute_retention_rate")
        ret_str = f"{ret:.1%}" if ret is not None else "N/A"
        tbl.add_row(
            fips,
            str(sp["name"]),
            _fmt_usd(float(sp["gdp_2025_usd"])),
            f"{float(sp['reconciled_employment_2025']):,.0f}",
            _fmt_usd(float(sp["reconciled_labor_income_2025_usd"])),
            f"{float(sp['labor_income_vs_bea_pct']):.2f}%",
            ret_str,
            str(sp["unsuppression"]["mode"]),
        )
    console.print(tbl)
    console.print(
        f"  [green]Built {s['n_counties']} counties[/green] "
        f"({s['n_qcew_fused_counties']} QCEW-fused, {s['n_cbp_lp_counties']} CBP-LP) | "
        f"{s['n_industry_rows']:,} industry rows | "
        f"bounds_violations={s['total_bounds_violations']}"
    )


@app.command("shock")
def cmd_shock(
    fips: Annotated[str, typer.Option("--fips", "-f", help="One or more comma-separated 5-digit FIPS codes (e.g. 37183 or 37183,37063,37135).")],
    sector: Annotated[str, typer.Option("--sector", "-i", help="BEA 402 detail industry code (e.g. 541511, 325412, 722110).")],
    output: Annotated[float | None, typer.Option("--output", help="Direct output shock in USD.")] = None,
    employment: Annotated[float | None, typer.Option("--employment", help="Direct employment shock in jobs.")] = None,
    labor_income: Annotated[float | None, typer.Option("--labor-income", help="Direct labor income shock in USD.")] = None,
    rpc: Annotated[str, typer.Option("--rpc", help="RPC method: gravity, flq, aflq, or slq.")] = "gravity",
    flq_delta: Annotated[float, typer.Option("--flq-delta", help="FLQ convexity parameter delta in (0, 1).")] = 0.25,
    price_basis: Annotated[str, typer.Option("--price-basis", help="Price basis: producer (default) or purchaser (auto BEA margining).")] = "producer",
    demand_channel: Annotated[str, typer.Option("--demand-channel", help="BEA margin channel when --price-basis purchaser: auto, pce, or equipment.")] = "auto",
    crowding_out: Annotated[bool, typer.Option("--crowding-out/--no-crowding-out", help="Apply CGE-Lite labor-market crowding-out supply constraints.")] = False,
    unemployment: Annotated[float, typer.Option("--unemployment", help="Regional unemployment rate for CGE-Lite crowding-out (default 0.038).")] = 0.038,
    mrio: Annotated[str | None, typer.Option("--mrio", help="Comma-separated additional county FIPS for MRIO spillover tracking.")] = None,
    uq: Annotated[bool, typer.Option("--uq/--no-uq", help="Run Monte Carlo 90% confidence interval uncertainty analysis.")] = False,
    mc_draws: Annotated[int, typer.Option("--mc-draws", help="Number of Monte Carlo draws when --uq is enabled.")] = 80,
    paths: Annotated[bool, typer.Option("--paths/--no-paths", help="Include structural supply-chain path decomposition.")] = True,
    env: Annotated[bool, typer.Option("--env/--no-env", help="Include EPA USEEIO CO2e carbon footprint.")] = True,
    json_out: Annotated[str | None, typer.Option("--json", help="Export full ShockResult JSON to path (or '-' for stdout).")] = None,
) -> None:
    """Run a regional Type I + Type SAM economic impact simulation."""
    rpc_norm = rpc.strip().lower()
    if rpc_norm not in RPC_METHODS:
        console.print(f"[bold red]Error:[/bold red] Invalid --rpc {rpc!r}. Choose from {', '.join(RPC_METHODS)}.")
        raise typer.Exit(code=2)

    pb_norm = price_basis.strip().lower()
    if pb_norm not in ("producer", "purchaser"):
        console.print(f"[bold red]Error:[/bold red] Invalid --price-basis {price_basis!r}. Choose 'producer' or 'purchaser'.")
        raise typer.Exit(code=2)

    dc_norm = demand_channel.strip().lower()
    if dc_norm not in ("auto", "pce", "equipment"):
        console.print(
            f"[bold red]Error:[/bold red] Invalid --demand-channel {demand_channel!r}. Choose 'auto', 'pce', or 'equipment'."
        )
        raise typer.Exit(code=2)

    if not math.isfinite(flq_delta) or not (0.0 < flq_delta < 1.0):
        console.print(f"[bold red]Error:[/bold red] --flq-delta must be in (0, 1), got {flq_delta}.")
        raise typer.Exit(code=2)

    if not (20 <= mc_draws <= 500):
        console.print(f"[bold red]Error:[/bold red] --mc-draws must be in [20, 500], got {mc_draws}.")
        raise typer.Exit(code=2)

    if not math.isfinite(unemployment) or not (0.005 <= unemployment <= 0.35):
        console.print(
            f"[bold red]Error:[/bold red] --unemployment must be in [0.005, 0.35], got {unemployment}."
        )
        raise typer.Exit(code=2)

    fips_list = _parse_fips_csv(fips)
    if not fips_list:
        console.print("[bold red]Error:[/bold red] Provide at least one valid 5-digit FIPS code via --fips.")
        raise typer.Exit(code=2)

    shock_type, amount = _resolve_shock_input(output, employment, labor_income)
    mrio_list = _parse_fips_csv(mrio)
    solver, _ = _require_regional_solver()

    try:
        req = ShockRequest(
            fips=fips_list,
            sector_code=sector.strip(),
            shock_type=shock_type,
            amount=amount,
            rpc_method=rpc_norm,  # type: ignore[arg-type]
            flq_delta=flq_delta,
            price_basis=pb_norm,  # type: ignore[arg-type]
            demand_channel=dc_norm,  # type: ignore[arg-type]
            apply_crowding_out=crowding_out,
            unemployment_rate=unemployment,
            include_mrio=bool(mrio_list),
            mrio_fips=mrio_list,
            include_uncertainty=uq,
            mc_draws=mc_draws,
            include_paths=paths,
            include_environment=env,
        )
    except ValidationError as exc:
        console.print(f"[bold red]Error:[/bold red] {exc}")
        raise typer.Exit(code=2) from exc

    try:
        res = solver(req)
    except (ValueError, KeyError, FileNotFoundError) as exc:
        console.print(f"[bold red]Error:[/bold red] {exc}")
        raise typer.Exit(code=1) from exc

    if json_out == "-":
        typer.echo(res.model_dump_json(indent=2))
        return

    _render_shock_result(res)
    if json_out:
        out_path = Path(json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(res.model_dump_json(indent=2), encoding="utf-8")
        console.print(f"[green]Wrote JSON result to {out_path}[/green]")


def _render_contribution_result(res: ContributionResult) -> None:
    """Render Rich report for a ``ContributionResult``."""
    target_desc = ", ".join(f"{t.code} ({t.name[:28]})" for t in res.target_sectors)
    header = (
        f"[bold cyan]{res.region_name}[/bold cyan] ([dim]{', '.join(res.region_fips)}[/dim])\n"
        f"[bold]Target Sectors:[/bold] {target_desc}\n"
        f"[bold]RPC:[/bold] {res.rpc_method.upper()}  |  "
        f"[bold]Regional GDP Share:[/bold] {res.share_of_region_gdp_pct:.2f}%  |  "
        f"[bold]Regional Jobs Share:[/bold] {res.share_of_region_employment_pct:.2f}%  |  "
        f"[bold]Naive Overcount Avoided:[/bold] +{res.naive_overcount_pct:.1f}%"
    )
    console.print(Panel(header, title="OpenSAM HEM Industry Contribution Analysis", border_style="cyan"))

    tbl = Table(title="Zero-Double-Counting Economic Contribution", box=box.ROUNDED)
    tbl.add_column("Effect", style="bold")
    tbl.add_column("Output", justify="right")
    tbl.add_column("Jobs", justify="right")
    tbl.add_column("Labor Income", justify="right")
    tbl.add_column("Value Added (GDP)", justify="right")
    for label, bd, style in (
        ("Direct (Observed Baseline)", res.direct, ""),
        ("Indirect (Backward Type I)", res.indirect, ""),
        ("Induced (Household Loop)", res.induced, ""),
        ("Total Contribution", res.total, "bold green"),
    ):
        tbl.add_row(
            label,
            _fmt_usd(bd.output),
            f"{bd.employment:,.1f}",
            _fmt_usd(bd.labor_income),
            _fmt_usd(bd.value_added),
            style=style,
        )
    console.print(tbl)

    link_tbl = Table(title="HEM Multipliers & Miller-Lahr Linkages", box=box.ROUNDED)
    link_tbl.add_column("Metric", style="bold")
    link_tbl.add_column("Value", justify="right")
    link_tbl.add_row("Contribution Output Multiplier", f"{res.contribution_output_multiplier:.3f}")
    link_tbl.add_row("Contribution Employment Multiplier", f"{res.contribution_employment_multiplier:.3f}")
    link_tbl.add_row("Backward Linkage (Leontief-SAM)", _fmt_usd(res.backward_linkage_usd))
    link_tbl.add_row("Forward Linkage (Ghosh)", _fmt_usd(res.forward_linkage_usd))
    link_tbl.add_row("Grand Total Fiscal Revenue", _fmt_usd(res.fiscal.grand_total))
    console.print(link_tbl)


@app.command("contribution")
def cmd_contribution(
    fips: Annotated[str, typer.Option("--fips", "-f", help="One or more comma-separated 5-digit FIPS codes.")],
    sectors: Annotated[str, typer.Option("--sectors", "-i", help="One or more comma-separated BEA 402 sector codes.")],
    rpc: Annotated[str, typer.Option("--rpc", help="RPC method: gravity, flq, aflq, or slq.")] = "gravity",
    flq_delta: Annotated[float, typer.Option("--flq-delta", help="FLQ convexity parameter delta.")] = 0.25,
    env: Annotated[bool, typer.Option("--env/--no-env", help="Include EPA USEEIO CO2e satellite.")] = True,
    top_n: Annotated[int, typer.Option("--top-n", help="Number of top supported regional sectors to return.")] = 15,
    json_out: Annotated[str | None, typer.Option("--json", help="Export ContributionResult JSON to path (or '-' for stdout).")] = None,
) -> None:
    """Run exact Hypothetical Extraction Method (HEM) Industry Contribution Analysis."""
    rpc_norm = rpc.strip().lower()
    if rpc_norm not in RPC_METHODS:
        console.print(f"[bold red]Error:[/bold red] Invalid --rpc {rpc!r}. Choose from {', '.join(RPC_METHODS)}.")
        raise typer.Exit(code=2)

    if not math.isfinite(flq_delta) or not (0.0 < flq_delta < 1.0):
        console.print(f"[bold red]Error:[/bold red] --flq-delta must be in (0, 1), got {flq_delta}.")
        raise typer.Exit(code=2)
    if top_n < 1:
        console.print(f"[bold red]Error:[/bold red] --top-n must be >= 1, got {top_n}.")
        raise typer.Exit(code=2)

    fips_list = _parse_fips_csv(fips)
    sector_list = [s.strip() for s in sectors.split(",") if s.strip()]
    if not fips_list or not sector_list:
        console.print("[bold red]Error:[/bold red] Provide valid --fips and --sectors values.")
        raise typer.Exit(code=2)

    try:
        res = run_industry_contribution(
            fips=fips_list,
            sector_codes=sector_list,
            rpc_method=rpc_norm,  # type: ignore[arg-type]
            flq_delta=flq_delta,
            include_environment=env,
            top_n=top_n,
        )
    except (ValueError, KeyError, FileNotFoundError) as exc:
        console.print(f"[bold red]Error:[/bold red] {exc}")
        raise typer.Exit(code=1) from exc

    if json_out == "-":
        typer.echo(res.model_dump_json(indent=2))
        return

    _render_contribution_result(res)
    if json_out:
        out_path = Path(json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(res.model_dump_json(indent=2), encoding="utf-8")
        console.print(f"[green]Wrote JSON contribution result to {out_path}[/green]")


def _render_lifecycle_result(res: LifecycleResult) -> None:
    """Render Rich report for a ``LifecycleResult``."""
    header = (
        f"[bold cyan]{res.project_name}[/bold cyan]\n"
        f"[bold]Region:[/bold] {res.region_name} ([dim]{', '.join(res.region_fips)}[/dim])  |  "
        f"[bold]Horizon:[/bold] {res.horizon_years} yrs  |  "
        f"[bold]Discount Rate:[/bold] {res.discount_rate:.1%}  |  "
        f"[bold]RPC:[/bold] {res.rpc_method.upper()}"
    )
    console.print(Panel(header, title="OpenSAM Multi-Year Project Lifecycle & Social NPV", border_style="cyan"))

    sum_tbl = Table(title="Cumulative & Discounted Social NPV Summary", box=box.ROUNDED)
    sum_tbl.add_column("Metric", style="bold")
    sum_tbl.add_column("Undiscounted", justify="right")
    sum_tbl.add_column(f"NPV ({res.discount_rate:.1%})", justify="right", style="bold green")
    sum_tbl.add_row("Total Output", _fmt_usd(res.cumulative_total_output), _fmt_usd(res.npv_output))
    sum_tbl.add_row("Value Added (GDP)", _fmt_usd(res.cumulative_value_added), _fmt_usd(res.npv_value_added))
    sum_tbl.add_row("Labor Income", _fmt_usd(res.cumulative_labor_income), _fmt_usd(res.npv_labor_income))
    sum_tbl.add_row("Fiscal Tax Revenue", _fmt_usd(res.cumulative_fiscal.grand_total), _fmt_usd(res.npv_fiscal_total))
    if res.npv_constrained_output is not None and res.cumulative_constrained_output is not None:
        sum_tbl.add_row(
            f"CGE-Lite Constrained Output (avg phi={res.avg_crowding_out_phi or 0.0:.1%})",
            _fmt_usd(res.cumulative_constrained_output),
            _fmt_usd(res.npv_constrained_output),
            style="cyan",
        )
    sum_tbl.add_row("Peak Construction Jobs", f"{res.peak_construction_jobs:,.1f}", "—")
    sum_tbl.add_row("Steady-State Permanent Jobs", f"{res.steady_state_permanent_jobs:,.1f}", "—")
    sum_tbl.add_row("Cumulative Lifecycle CO2e", f"{res.cumulative_co2e_mt:,.1f} MT", "—")
    console.print(sum_tbl)

    yr_tbl = Table(title="Annual Trajectory", box=box.ROUNDED)
    yr_tbl.add_column("Year", justify="right", style="cyan")
    yr_tbl.add_column("Phase")
    yr_tbl.add_column("Total Output", justify="right")
    yr_tbl.add_column("Temp Jobs", justify="right")
    yr_tbl.add_column("Perm Jobs", justify="right")
    yr_tbl.add_column("Fiscal", justify="right")
    yr_tbl.add_column("PV Output", justify="right", style="bold")
    for y in res.yearly:
        yr_tbl.add_row(
            f"Y{y.year}",
            ", ".join(y.phase_types).upper() or "—",
            _fmt_usd(y.total.output),
            f"{y.temporary_jobs:,.1f}",
            f"{y.permanent_jobs:,.1f}",
            _fmt_usd(y.fiscal.grand_total),
            _fmt_usd(y.discounted_output),
        )
    console.print(yr_tbl)


@app.command("lifecycle")
def cmd_lifecycle(
    preset: Annotated[
        str | None,
        typer.Option("--preset", "-p", help="Built-in lifecycle preset ID (e.g. ai_datacenter_10yr)."),
    ] = None,
    list_presets: Annotated[
        bool,
        typer.Option("--list-presets", help="List all built-in multi-year lifecycle presets and exit."),
    ] = False,
    fips: Annotated[str | None, typer.Option("--fips", "-f", help="Optional override for comma-separated 5-digit FIPS codes.")] = None,
    rpc: Annotated[str | None, typer.Option("--rpc", help="Optional override for RPC method (gravity, flq, aflq, slq).")] = None,
    discount_rate: Annotated[float | None, typer.Option("--discount-rate", help="Optional override for annual social discount rate.")] = None,
    crowding_out: Annotated[bool, typer.Option("--crowding-out/--no-crowding-out", help="Enable CGE-Lite supply-constrained crowding-out.")] = True,
    unemployment: Annotated[float | None, typer.Option("--unemployment", help="Optional override for regional unemployment rate.")] = None,
    env: Annotated[bool, typer.Option("--env/--no-env", help="Include EPA USEEIO CO2e trajectory.")] = True,
    json_out: Annotated[str | None, typer.Option("--json", help="Export LifecycleResult JSON to path (or '-' for stdout).")] = None,
) -> None:
    """Simulate a multi-year CapEx -> OpEx capital project lifecycle with NPV and CGE-Lite bounds."""
    if list_presets:
        presets = list_lifecycle_presets()
        if json_out == "-":
            typer.echo(json.dumps(presets, indent=2))
            return
        tbl = Table(title="OpenSAM Built-in Multi-Year Lifecycle Presets", box=box.ROUNDED)
        tbl.add_column("Preset ID", style="bold cyan")
        tbl.add_column("Name")
        tbl.add_column("Default FIPS")
        tbl.add_column("Horizon", justify="right")
        tbl.add_column("Discount", justify="right")
        for key, meta in presets.items():
            tbl.add_row(
                key,
                str(meta["name"]),
                ", ".join(meta["fips"]),
                f"{meta['horizon_years']} yrs",
                f"{float(meta['discount_rate']):.1%}",
            )
        console.print(tbl)
        return

    if not preset or preset not in LIFECYCLE_PRESETS:
        available = ", ".join(sorted(LIFECYCLE_PRESETS))
        console.print(
            f"[bold red]Error:[/bold red] Provide a valid --preset ({available}) or use --list-presets."
        )
        raise typer.Exit(code=2)

    spec = get_lifecycle_preset(preset)
    try:
        if fips:
            parsed_fips = _parse_fips_csv(fips)
            if not parsed_fips:
                raise ValueError("Provide at least one valid 5-digit FIPS code via --fips.")
            spec.fips = parsed_fips
        if rpc:
            rpc_norm = rpc.strip().lower()
            if rpc_norm not in RPC_METHODS:
                raise ValueError(f"Invalid --rpc {rpc!r}. Choose from {', '.join(RPC_METHODS)}.")
            spec.rpc_method = rpc_norm  # type: ignore[assignment]
        if discount_rate is not None:
            spec.discount_rate = float(discount_rate)
        spec.include_supply_constraint = crowding_out
        if unemployment is not None:
            cfg_data = spec.crowding_out_config.model_dump()
            cfg_data["unemployment_rate"] = float(unemployment)
            spec.crowding_out_config = CrowdingOutConfig.model_validate(cfg_data)
        spec.include_environment = env
        spec = LifecycleRequest.model_validate(spec.model_dump())
    except (ValidationError, ValueError) as exc:
        console.print(f"[bold red]Error:[/bold red] {exc}")
        raise typer.Exit(code=2) from exc

    try:
        res = run_lifecycle_scenario(spec)
    except (ValueError, KeyError, FileNotFoundError) as exc:
        console.print(f"[bold red]Error:[/bold red] {exc}")
        raise typer.Exit(code=1) from exc

    if json_out == "-":
        typer.echo(res.model_dump_json(indent=2))
        return

    _render_lifecycle_result(res)
    if json_out:
        out_path = Path(json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(res.model_dump_json(indent=2), encoding="utf-8")
        console.print(f"[green]Wrote JSON lifecycle result to {out_path}[/green]")


def _render_margin_split(split: MarginSplit) -> None:
    """Render Rich table for a BEA 2017 ``MarginSplit``."""
    tbl = Table(
        title=f"BEA 2017 Purchaser-to-Producer Margin Split — {split.code} ({split.name})",
        box=box.ROUNDED,
    )
    tbl.add_column("Component", style="bold")
    tbl.add_column("BEA Code", style="cyan")
    tbl.add_column("Share", justify="right")
    tbl.add_row("Producer Value (Factory/Service Gate)", split.code, f"{split.producer_share:.2%}", style="bold green")
    tbl.add_row("Wholesale Trade Margin", split.wholesale_sector_code or "—", f"{split.wholesale_share:.2%}")
    tbl.add_row("Retail Trade Margin", split.retail_sector_code or "—", f"{split.retail_share:.2%}")
    tbl.add_row("Truck Freight Margin", "484000", f"{split.truck_share:.2%}")
    tbl.add_row("Rail Freight Margin", "482000", f"{split.rail_share:.2%}")
    tbl.add_row("Water Freight Margin", "483000", f"{split.water_share:.2%}")
    tbl.add_row("Air Freight Margin", "481000", f"{split.air_share:.2%}")
    tbl.add_row("Pipeline Freight Margin", "486000", f"{split.pipeline_share:.2%}")
    tbl.add_row("Total Trade & Transport Margin", "—", f"{split.total_margin_share:.2%}", style="bold")
    console.print(tbl)


@app.command("margins")
def cmd_margins(
    sector: Annotated[str, typer.Option("--sector", "-i", help="BEA 402 detail industry code (e.g. 325412, 336111, 541511).")],
    channel: Annotated[str, typer.Option("--channel", "--demand-channel", help="BEA final-demand channel: auto, pce, or equipment.")] = "auto",
    json_out: Annotated[str | None, typer.Option("--json", help="Export MarginSplit JSON to path (or '-' for stdout).")] = None,
) -> None:
    """Inspect BEA 2017 Benchmark Purchaser-to-Producer price margins for a BEA 402 sector."""
    ch_norm = channel.strip().lower()
    if ch_norm not in ("auto", "pce", "equipment"):
        console.print(f"[bold red]Error:[/bold red] Invalid --channel {channel!r}. Choose 'auto', 'pce', or 'equipment'.")
        raise typer.Exit(code=2)

    try:
        split = get_margin_split(sector.strip(), demand_channel=ch_norm)  # type: ignore[arg-type]
    except (KeyError, FileNotFoundError) as exc:
        console.print(f"[bold red]Error:[/bold red] {exc}")
        raise typer.Exit(code=1) from exc

    if json_out == "-":
        typer.echo(split.model_dump_json(indent=2))
        return

    _render_margin_split(split)
    if json_out:
        out_path = Path(json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(split.model_dump_json(indent=2), encoding="utf-8")
        console.print(f"[green]Wrote JSON margin split to {out_path}[/green]")


@app.command("mcp")
def cmd_mcp(
    list_tools: Annotated[
        bool,
        typer.Option("--list-tools", help="Print all registered MCP tools and exit without blocking stdin."),
    ] = False,
) -> None:
    """Launch the OpenSAM MCP 2024-11-05 JSON-RPC 2.0 stdio server."""
    from opensam.ai.mcp_server import MCP_TOOLS
    from opensam.ai.mcp_server import main as mcp_main

    if list_tools:
        tbl = Table(title=f"OpenSAM MCP Tools ({len(MCP_TOOLS)} registered)", box=box.ROUNDED)
        tbl.add_column("#", justify="right", style="dim")
        tbl.add_column("Tool Name", style="bold cyan")
        tbl.add_column("Description")
        for idx, tool in enumerate(MCP_TOOLS, start=1):
            tbl.add_row(str(idx), str(tool["name"]), str(tool["description"])[:96])
        console.print(tbl)
        return

    mcp_main()


@app.command("compare-rpc")
def cmd_compare_rpc(
    fips: Annotated[str, typer.Option("--fips", "-f", help="One or more comma-separated 5-digit FIPS codes.")],
    sector: Annotated[str, typer.Option("--sector", "-i", help="BEA 402 detail industry code.")],
    output: Annotated[float | None, typer.Option("--output", help="Direct output shock in USD.")] = None,
    employment: Annotated[float | None, typer.Option("--employment", help="Direct employment shock in jobs.")] = None,
    labor_income: Annotated[float | None, typer.Option("--labor-income", help="Direct labor income shock in USD.")] = None,
    flq_delta: Annotated[float, typer.Option("--flq-delta", help="FLQ convexity parameter delta.")] = 0.25,
    json_out: Annotated[str | None, typer.Option("--json", help="Optional JSON output path (or '-' for stdout).")] = None,
) -> None:
    """Compare Gravity vs FLQ vs AFLQ vs SLQ regionalization methods side by side."""
    if not math.isfinite(flq_delta) or not (0.0 < flq_delta < 1.0):
        console.print(f"[bold red]Error:[/bold red] --flq-delta must be in (0, 1), got {flq_delta}.")
        raise typer.Exit(code=2)

    fips_list = _parse_fips_csv(fips)
    if not fips_list:
        console.print("[bold red]Error:[/bold red] Provide at least one 5-digit FIPS via --fips.")
        raise typer.Exit(code=2)

    shock_type, amount = _resolve_shock_input(output, employment, labor_income)
    solver, _ = _require_regional_solver()

    results: dict[RPCMethod, ShockResult] = {}
    try:
        for method in RPC_METHODS:
            req = ShockRequest(
                fips=fips_list,
                sector_code=sector.strip(),
                shock_type=shock_type,
                amount=amount,
                rpc_method=method,
                flq_delta=flq_delta,
                include_mrio=False,
                include_uncertainty=False,
                include_paths=False,
                include_environment=False,
            )
            results[method] = solver(req)
    except (ValidationError, ValueError, KeyError, FileNotFoundError) as exc:
        console.print(f"[bold red]Error:[/bold red] {exc}")
        raise typer.Exit(code=1) from exc

    slq_out = results["slq"].total.output
    rows_payload = []
    sample = results["gravity"]
    tbl = Table(
        title=f"RPC Method Comparison — {sample.region_name} | {sample.sector_code} ({sample.sector_name})",
        box=box.ROUNDED,
    )
    tbl.add_column("RPC Method", style="bold cyan")
    tbl.add_column("Sector RPC", justify="right")
    tbl.add_column("Type I Out", justify="right")
    tbl.add_column("Type SAM Out", justify="right", style="bold")
    tbl.add_column("Type SAM Emp", justify="right")
    tbl.add_column("Total Output", justify="right")
    tbl.add_column("Total Jobs", justify="right")
    tbl.add_column("vs SLQ", justify="right")

    for method in RPC_METHODS:
        r = results[method]
        diff_pct = (r.total.output - slq_out) / max(slq_out, 1.0) * 100.0
        rows_payload.append(
            {
                "method": method,
                "sector_rpc": r.sector_rpc,
                "type_i_output_multiplier": r.type_i_output_multiplier,
                "type_sam_output_multiplier": r.type_sam_output_multiplier,
                "type_sam_employment_multiplier": r.type_sam_employment_multiplier,
                "total_output": r.total.output,
                "total_employment": r.total.employment,
                "diff_vs_slq_pct": diff_pct,
            }
        )
        tbl.add_row(
            method.upper(),
            f"{r.sector_rpc:.3f}",
            f"{r.type_i_output_multiplier:.3f}",
            f"{r.type_sam_output_multiplier:.3f}",
            f"{r.type_sam_employment_multiplier:.3f}",
            _fmt_usd(r.total.output),
            f"{r.total.employment:,.1f}",
            f"{diff_pct:+.1f}%" if method != "slq" else "baseline",
        )

    if json_out == "-":
        typer.echo(json.dumps(rows_payload, indent=2))
        return

    console.print(tbl)
    if json_out:
        out_path = Path(json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(rows_payload, indent=2), encoding="utf-8")
        console.print(f"[green]Wrote JSON comparison to {out_path}[/green]")


@app.command("sectors")
def cmd_sectors(
    query: Annotated[str | None, typer.Option("--query", "-q", help="Case-insensitive substring search across code, name, or group.")] = None,
    group: Annotated[str | None, typer.Option("--group", "-g", help="Filter by BEA sector group substring.")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", help="Maximum rows to display.")] = 30,
) -> None:
    """Search and inspect all 402 BEA Detail industries."""
    if limit < 1:
        console.print(f"[bold red]Error:[/bold red] --limit must be >= 1, got {limit}.")
        raise typer.Exit(code=2)
    if not NATIONAL_SECTORS_PARQUET.exists():
        console.print(
            "[bold red]Error:[/bold red] National sector catalog not found. "
            "Run `opensam build --state NC` first."
        )
        raise typer.Exit(code=1)

    con = duckdb.connect()
    try:
        escaped = str(NATIONAL_SECTORS_PARQUET).replace("'", "''")
        df = con.execute(f"SELECT * FROM read_parquet('{escaped}')").df()
    finally:
        con.close()

    if query:
        q = query.strip().lower()
        mask = (
            df["code"].str.lower().str.contains(q, regex=False)
            | df["name"].str.lower().str.contains(q, regex=False)
            | df["summary_code"].str.lower().str.contains(q, regex=False)
            | df["sector_group"].str.lower().str.contains(q, regex=False)
        )
        df = df[mask]
    if group:
        g = group.strip().lower()
        df = df[df["sector_group"].str.lower().str.contains(g, regex=False)]

    total_matches = len(df)
    df = df.sort_values("national_output_m", ascending=False).head(limit)

    tbl = Table(
        title=f"BEA 402 Detail Industries ({len(df)} shown of {total_matches} matches)",
        box=box.ROUNDED,
    )
    tbl.add_column("Code", style="bold cyan")
    tbl.add_column("Industry Name")
    tbl.add_column("Sector Group", style="dim")
    tbl.add_column("2025 Output", justify="right")
    tbl.add_column("Jobs / $1M", justify="right")
    tbl.add_column("LI / Out", justify="right")
    tbl.add_column("VA / Out", justify="right")

    for _, row in df.iterrows():
        tbl.add_row(
            str(row["code"]),
            str(row["name"])[:48],
            str(row["sector_group"])[:28],
            _fmt_usd(float(row["national_output_m"]) * 1e6),
            f"{float(row['jobs_per_million_output']):.2f}",
            f"{float(row['labor_income_per_output']):.2f}",
            f"{float(row['va_per_output']):.2f}",
        )
    console.print(tbl)


@app.command("counties")
def cmd_counties(
    state: Annotated[str | None, typer.Option("--state", "-s", help="2-letter US state abbr (e.g. NC, TN).")] = None,
    sort: Annotated[str, typer.Option("--sort", help="Sort by: gdp, jobs, pop, retention, or fips.")] = "gdp",
    limit: Annotated[int, typer.Option("--limit", "-n", help="Maximum counties to display.")] = 30,
) -> None:
    """List built counties with 2025 BEA GDP, employment, and LODES8 commuting retention."""
    if limit < 1:
        console.print(f"[bold red]Error:[/bold red] --limit must be >= 1, got {limit}.")
        raise typer.Exit(code=2)
    built = list_built_states()
    if not built:
        console.print(
            "[bold red]Error:[/bold red] No states built yet. Run `opensam build --state NC` first."
        )
        raise typer.Exit(code=1)

    try:
        abbr = normalize_state_abbr(state) if state else built[0]
    except ValueError as exc:
        console.print(f"[bold red]Error:[/bold red] {exc}")
        raise typer.Exit(code=2) from exc
    paths = state_artifact_paths(abbr)
    macro_path = paths["macro"]
    ind_path = paths["industry"]
    if not macro_path.exists():
        # Match any year variant for this state
        matches = sorted(PROCESSED_DIR.glob(f"county_macro_{abbr.lower()}_*.parquet"))
        if not matches:
            console.print(
                f"[bold red]Error:[/bold red] State {abbr} is not built yet. "
                f"Built states: {', '.join(built)}. Run `opensam fetch --state {abbr}`."
            )
            raise typer.Exit(code=1)
        macro_path = matches[-1]
        ind_matches = sorted(PROCESSED_DIR.glob(f"county_industry_{abbr.lower()}_*.parquet"))
        ind_path = ind_matches[-1] if ind_matches else ind_path

    con = duckdb.connect()
    try:
        esc_m = str(macro_path).replace("'", "''")
        macro_df = con.execute(f"SELECT * FROM read_parquet('{esc_m}')").df()
        if ind_path.exists():
            esc_i = str(ind_path).replace("'", "''")
            emp_df = con.execute(
                f"SELECT fips, SUM(employment) AS emp_2025 FROM read_parquet('{esc_i}') GROUP BY fips"
            ).df()
            macro_df = macro_df.merge(emp_df, on="fips", how="left")
        else:
            macro_df["emp_2025"] = macro_df["total_emp_2022"]
    finally:
        con.close()

    # Fill statewide employment sum for *000 row
    st_mask = macro_df["fips"].str.endswith("000")
    if st_mask.any() and macro_df.loc[st_mask, "emp_2025"].isna().all():
        macro_df.loc[st_mask, "emp_2025"] = macro_df.loc[~st_mask, "emp_2025"].sum()

    sort_map = {
        "gdp": ("gdp_2025_k", False),
        "jobs": ("emp_2025", False),
        "pop": ("population_2025", False),
        "retention": ("lodes_commute_retention_rate", False),
        "fips": ("fips", True),
    }
    sort_col, asc = sort_map.get(sort.lower(), ("gdp_2025_k", False))
    counties_only = macro_df[~st_mask].sort_values(sort_col, ascending=asc).head(limit)
    state_row = macro_df[st_mask]

    tbl = Table(
        title=f"{STATE_ABBR_TO_NAME[abbr]} ({abbr}) Built Counties — {len(counties_only)} of {int((~st_mask).sum())} (built states: {', '.join(built)})",
        box=box.ROUNDED,
    )
    tbl.add_column("FIPS", style="bold cyan")
    tbl.add_column("County")
    tbl.add_column("2025 GDP", justify="right")
    tbl.add_column("2025 Jobs", justify="right")
    tbl.add_column("Population", justify="right")
    tbl.add_column("Commute Retention", justify="right")

    def _fmt_ret(val: object) -> str:
        if val is None:
            return "N/A"
        fval = float(val)  # type: ignore[arg-type]
        return f"{fval:.1%}" if math.isfinite(fval) else "N/A"

    for _, row in state_row.iterrows():
        tbl.add_row(
            str(row["fips"]),
            f"{row['name']} (Statewide)",
            _fmt_usd(float(row["gdp_2025_k"]) * 1000.0),
            f"{float(row['emp_2025'] or 0):,.0f}",
            f"{float(row['population_2025'] or 0):,.0f}",
            _fmt_ret(row.get("lodes_commute_retention_rate")),
            style="bold green",
        )
    for _, row in counties_only.iterrows():
        tbl.add_row(
            str(row["fips"]),
            str(row["name"]),
            _fmt_usd(float(row["gdp_2025_k"]) * 1000.0),
            f"{float(row['emp_2025'] or 0):,.0f}",
            f"{float(row['population_2025'] or 0):,.0f}",
            _fmt_ret(row.get("lodes_commute_retention_rate")),
        )
    console.print(tbl)


@app.command("validate")
def cmd_validate(
    report: Annotated[
        Path | None,
        typer.Option("--report", "-r", help="Write publication-ready Markdown report to this path."),
    ] = Path("VALIDATION_REPORT.md"),
    json_out: Annotated[
        Path | None,
        typer.Option("--json-out", help="Optional path for structured JSON audit output."),
    ] = None,
    shock_amount: Annotated[
        float,
        typer.Option("--shock-amount", help="Benchmark shock size in USD for Gate 3."),
    ] = 100_000_000.0,
) -> None:
    """Run the OpenSAM 3-Gate Scientific Validation & Reconciliation Suite."""
    val_report = run_validation_suite(
        report_md=report,
        report_json=json_out,
        shock_amount=shock_amount,
    )

    tbl = Table(title="OpenSAM Scientific Validation Audit", box=box.ROUNDED)
    tbl.add_column("ID", style="bold cyan")
    tbl.add_column("Gate")
    tbl.add_column("Check")
    tbl.add_column("Status", justify="center")
    tbl.add_column("Measured")
    tbl.add_column("Threshold")

    for chk in val_report.checks:
        st_markup = (
            "[bold green]PASS[/bold green]"
            if chk.status == "PASS"
            else ("[bold red]FAIL[/bold red]" if chk.status == "FAIL" else "[yellow]SKIP[/yellow]")
        )
        tbl.add_row(
            chk.check_id,
            chk.gate.split(":")[0],
            chk.name[:48],
            st_markup,
            chk.measured[:42],
            chk.threshold[:28],
        )
    console.print(tbl)

    if report is not None:
        console.print(f"[green]Wrote validation report to {report}[/green]")
    if json_out is not None:
        console.print(f"[green]Wrote JSON summary to {json_out}[/green]")

    if not val_report.overall_passed:
        raise typer.Exit(code=1)


def _resolve_asgi_target() -> str | None:
    """Locate the FastAPI ASGI app target string for ``uvicorn.run``."""
    for mod_name in ("opensam.api.app", "opensam.api.main", "opensam.api.server", "opensam.api"):
        try:
            mod = importlib.import_module(mod_name)
        except ImportError:
            continue
        if hasattr(mod, "app"):
            return f"{mod_name}:app"
    return None


@app.command("serve")
def cmd_serve(
    host: Annotated[str, typer.Option("--host", help="Bind host address.")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", "-p", help="Bind TCP port.")] = 8090,
    reload: Annotated[bool, typer.Option("--reload", help="Enable auto-reload for development.")] = False,
) -> None:
    """Launch the OpenSAM FastAPI backend + Web Studio."""
    target = _resolve_asgi_target()
    if target is None:
        console.print(
            "[bold red]Error:[/bold red] OpenSAM API module (opensam.api.app / opensam.api.main) "
            "not found yet."
        )
        raise typer.Exit(code=1)

    import uvicorn

    console.print(
        f"[bold cyan]Starting OpenSAM Web Studio[/bold cyan] ({target}) at "
        f"[link=http://{host}:{port}]http://{host}:{port}[/link]"
    )
    uvicorn.run(target, host=host, port=port, reload=reload)


if __name__ == "__main__":
    app()
