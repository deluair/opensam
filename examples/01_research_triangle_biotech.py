"""OpenSAM Example 1: Research Triangle biomanufacturing impact.

Runs a single-sector Type I + Type SAM shock for pharmaceutical preparation
manufacturing (BEA 402 code 325412) in Durham County, NC (FIPS 37063), with
coupled MRIO spillovers into Wake (37183) and Orange (37135) Counties, a Monte
Carlo 90% confidence interval, Defourny-Thorbecke Structural Path Analysis,
federal/state/local fiscal tax impact, and the US EPA USEEIO v1.3.0 CO2e carbon
footprint.
"""

from __future__ import annotations

from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from opensam import OpenSAM


def _fmt_usd(value: float) -> str:
    abs_v = abs(value)
    sign = "-" if value < 0 else ""
    if abs_v >= 1e9:
        return f"{sign}${abs_v / 1e9:,.2f}B"
    if abs_v >= 1e6:
        return f"{sign}${abs_v / 1e6:,.2f}M"
    if abs_v >= 1e3:
        return f"{sign}${abs_v / 1e3:,.1f}K"
    return f"{sign}${abs_v:,.0f}"


def main() -> None:
    console = Console()
    sam = OpenSAM()

    res = sam.shock(
        "37063",
        sector="325412",
        output=150_000_000,
        mrio=["37183", "37135"],
        uncertainty=True,
        mc_draws=80,
        paths=True,
        environment=True,
    )

    console.print(
        Panel(
            f"[bold cyan]{res.region_name}[/bold cyan] ([dim]{', '.join(res.region_fips)}[/dim])\n"
            f"[bold]Sector:[/bold] {res.sector_code} — {res.sector_name}\n"
            f"[bold]Shock:[/bold] {_fmt_usd(res.input_amount)} direct output  |  "
            f"[bold]RPC:[/bold] {res.rpc_method.upper()} (sector RPC={res.sector_rpc:.3f})\n"
            f"[bold]LODES8 2024 commuting retention:[/bold] {res.commuting_retention_rate:.1%}",
            title="OpenSAM — Research Triangle Biomanufacturing",
            border_style="cyan",
        )
    )

    impact = Table(title="Economic Impact Summary", box=box.ROUNDED)
    impact.add_column("Effect", style="bold")
    impact.add_column("Output", justify="right")
    impact.add_column("Jobs", justify="right")
    impact.add_column("Labor Income", justify="right")
    impact.add_column("Value Added (GDP)", justify="right")
    for label, bd, style in (
        ("Direct", res.direct, ""),
        ("Indirect (supply chain)", res.indirect, ""),
        ("Induced (household)", res.induced, ""),
        ("Total", res.total, "bold green"),
    ):
        impact.add_row(
            label,
            _fmt_usd(bd.output),
            f"{bd.employment:,.1f}",
            _fmt_usd(bd.labor_income),
            _fmt_usd(bd.value_added),
            style=style,
        )
    console.print(impact)

    mult = Table(title="Regional Multipliers & 90% Monte Carlo CI", box=box.ROUNDED)
    mult.add_column("Metric", style="bold")
    mult.add_column("Type I", justify="right")
    mult.add_column("Type SAM", justify="right")
    mult.add_row(
        "Output Multiplier",
        f"{res.type_i_output_multiplier:.3f}",
        f"{res.type_sam_output_multiplier:.3f}",
    )
    mult.add_row(
        "Employment Multiplier",
        f"{res.type_i_employment_multiplier:.3f}",
        f"{res.type_sam_employment_multiplier:.3f}",
    )
    mult.add_row("Labor Income Multiplier", "—", f"{res.type_sam_labor_income_multiplier:.3f}")
    mult.add_row("Value Added Multiplier", "—", f"{res.type_sam_va_multiplier:.3f}")
    if res.uncertainty is not None:
        uq = res.uncertainty
        mult.add_row(
            f"Type SAM Output 90% CI (n={uq.n_draws})",
            "—",
            f"[{uq.type_sam_output_p05:.3f}, {uq.type_sam_output_p95:.3f}]",
            style="cyan",
        )
        mult.add_row(
            "Total Output 90% CI",
            "—",
            f"[{_fmt_usd(uq.total_output_p05)}, {_fmt_usd(uq.total_output_p95)}]",
            style="cyan",
        )
        mult.add_row(
            "Total Employment 90% CI",
            "—",
            f"[{uq.total_employment_p05:,.0f}, {uq.total_employment_p95:,.0f}] jobs",
            style="cyan",
        )
    console.print(mult)

    f = res.fiscal
    fiscal = Table(title=f"Fiscal / Tax Revenue Impact ({f.state_abbr})", box=box.ROUNDED)
    fiscal.add_column("Revenue Stream", style="bold")
    fiscal.add_column("Estimated Revenue", justify="right")
    fiscal.add_row("Federal Personal Income Tax", _fmt_usd(f.federal_personal_income_tax))
    fiscal.add_row("Federal Payroll (FICA) Tax", _fmt_usd(f.federal_payroll_fica_tax))
    fiscal.add_row("Federal Corporate & TOPI", _fmt_usd(f.federal_corporate_topi_tax))
    fiscal.add_row("Federal Subtotal", _fmt_usd(f.federal_total), style="bold")
    fiscal.add_row(f"State ({f.state_abbr}) Income Tax", _fmt_usd(f.state_income_tax))
    fiscal.add_row(f"State ({f.state_abbr}) Sales & Excise", _fmt_usd(f.state_sales_excise_tax))
    fiscal.add_row("State Other TOPI", _fmt_usd(f.state_other_topi_tax))
    fiscal.add_row("State Subtotal", _fmt_usd(f.state_total), style="bold")
    fiscal.add_row("Local Property & Sales Tax", _fmt_usd(f.local_property_sales_tax))
    fiscal.add_row("Grand Total Tax Revenue", _fmt_usd(f.grand_total), style="bold green")
    console.print(fiscal)

    if res.environment is not None:
        env = res.environment
        env_table = Table(title="Carbon Footprint (US EPA USEEIO v1.3.0)", box=box.ROUNDED)
        env_table.add_column("Scope", style="bold")
        env_table.add_column("Emissions", justify="right")
        env_table.add_row("Direct (Scope 1)", f"{env.direct_co2e_mt:,.1f} MT CO2e")
        env_table.add_row(
            "Upstream & Induced (Scope 2/3)", f"{env.upstream_co2e_mt:,.1f} MT CO2e"
        )
        env_table.add_row(
            "Total Lifecycle Emissions", f"{env.total_co2e_mt:,.1f} MT CO2e", style="bold yellow"
        )
        env_table.add_row("Carbon Intensity", f"{env.intensity_kg_per_usd:.4f} kg CO2e / USD")
        console.print(env_table)

    if res.mrio_spillovers:
        mrio = Table(title="MRIO County Spillovers", box=box.ROUNDED)
        mrio.add_column("County", style="bold")
        mrio.add_column("Role")
        mrio.add_column("Supply Chain", justify="right")
        mrio.add_column("Commuting", justify="right")
        mrio.add_column("Total Output", justify="right", style="bold")
        mrio.add_column("Jobs", justify="right")
        for sp in res.mrio_spillovers:
            mrio.add_row(
                sp.name,
                "Origin" if sp.is_origin else "Spillover",
                _fmt_usd(sp.via_supply_chain_output),
                _fmt_usd(sp.via_commuting_output),
                _fmt_usd(sp.output),
                f"{sp.employment:,.1f}",
            )
        console.print(mrio)

    if res.supply_chain_paths:
        paths = Table(title="Structural Path Analysis (Defourny-Thorbecke 1984)", box=box.ROUNDED)
        paths.add_column("Tier", justify="center")
        paths.add_column("Pathway")
        paths.add_column("Output", justify="right")
        paths.add_column("% Indirect", justify="right")
        for p in res.supply_chain_paths[:10]:
            chain = " -> ".join(p.path_codes)
            paths.add_row(
                f"T{p.tier}",
                chain,
                _fmt_usd(p.output_usd),
                f"{p.share_of_indirect_pct:.2f}%",
            )
        console.print(paths)

    console.print(
        Panel(
            ", ".join(f"{key}: {value}" for key, value in res.data_vintages.items()),
            title="Data Vintages",
            border_style="dim",
        )
    )


if __name__ == "__main__":
    main()
