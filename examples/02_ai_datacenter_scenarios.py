"""OpenSAM Example 2: AI-era composite scenarios.

Runs the three built-in signed AI-age composite scenario presets through
``OpenSAM.scenario(...)`` and demonstrates the deterministic natural-language
``OpenSAM.ask(...)`` front end (positive single-sector shocks route to the SAM
solver; negative shocks route through signed linear superposition).
"""

from __future__ import annotations

from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from opensam import CompositeScenarioResult, OpenSAM, ShockResult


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


def _fmt_mult(value: float | None) -> str:
    return "—" if value is None else f"{value:.3f}"


def _print_composite(console: Console, res: CompositeScenarioResult) -> None:
    console.print(
        Panel(
            f"[bold cyan]{res.scenario_name}[/bold cyan]\n[dim]{res.phase_note}[/dim]",
            title=f"Scenario: {res.scenario_id}",
            border_style="cyan",
        )
    )

    legs = Table(title=f"Signed Legs — {res.region_name} ({res.rpc_method.upper()})", box=box.ROUNDED)
    legs.add_column("Sector", style="bold")
    legs.add_column("Label")
    legs.add_column("Amount", justify="right")
    legs.add_column("Total Output", justify="right")
    legs.add_column("Jobs", justify="right")
    for leg in res.legs:
        sign = "+" if leg.sign >= 0 else "-"
        unit = "jobs" if leg.shock_type == "employment" else "USD"
        legs.add_row(
            f"{leg.sector_code} — {leg.sector_name[:34]}",
            leg.label[:42],
            f"{sign}{abs(leg.amount):,.0f} {unit}",
            _fmt_usd(leg.total.output),
            f"{leg.total.employment:,.1f}",
        )
    console.print(legs)

    net = Table(title="Net Impact (signed linear superposition)", box=box.ROUNDED)
    net.add_column("Effect", style="bold")
    net.add_column("Output", justify="right")
    net.add_column("Jobs", justify="right")
    net.add_column("Labor Income", justify="right")
    net.add_column("Value Added", justify="right")
    for label, bd, style in (
        ("Direct", res.direct, ""),
        ("Indirect", res.indirect, ""),
        ("Induced", res.induced, ""),
        ("Total", res.total, "bold green"),
    ):
        net.add_row(
            label,
            _fmt_usd(bd.output),
            f"{bd.employment:,.1f}",
            _fmt_usd(bd.labor_income),
            _fmt_usd(bd.value_added),
            style=style,
        )
    console.print(net)

    console.print(
        f"[bold]Net multipliers:[/bold] output={_fmt_mult(res.net_output_multiplier)}, "
        f"employment={_fmt_mult(res.net_employment_multiplier)}, "
        f"labor income={_fmt_mult(res.net_labor_income_multiplier)}, "
        f"value added={_fmt_mult(res.net_va_multiplier)}"
    )
    console.print(f"[bold]Fiscal grand total:[/bold] {_fmt_usd(res.fiscal.grand_total)}")
    if res.environment is not None:
        console.print(
            f"[bold]CO2e (USEEIO v1.3.0):[/bold] {res.environment.total_co2e_mt:,.1f} MT "
            f"({res.environment.intensity_kg_per_usd:.4f} kg CO2e/USD)"
        )
    console.print()


def main() -> None:
    console = Console()
    sam = OpenSAM()

    console.print(
        Panel(
            "Three built-in AI-age policy scenarios + two natural-language shocks",
            title="OpenSAM Composite Scenario Library",
            border_style="cyan",
        )
    )

    for preset in ("ai_datacenter_capex", "ai_datacenter_opex", "ai_automation_reallocation"):
        res = sam.scenario(preset)
        _print_composite(console, res)

    console.print(
        Panel(
            "Deterministic natural-language parsing (zero LLM calls)",
            title="OpenSAM.ask(...)",
            border_style="cyan",
        )
    )

    positive = sam.ask("$250M biotech expansion in Durham County with Research Triangle spillovers")
    if isinstance(positive, ShockResult):
        console.print(
            f"[bold green]ShockResult[/bold green] — {positive.region_name} | "
            f"{positive.sector_code} ({positive.sector_name}) | "
            f"total output {_fmt_usd(positive.total.output)} | "
            f"{positive.total.employment:,.1f} jobs"
        )
    else:
        _print_composite(console, positive)

    negative = sam.ask("lay off 300 office workers in Charlotte")
    if isinstance(negative, CompositeScenarioResult):
        console.print(
            f"[bold yellow]CompositeScenarioResult[/bold yellow] — {negative.region_name} | "
            f"net jobs {negative.total.employment:,.1f} | "
            f"net output {_fmt_usd(negative.total.output)}"
        )
    else:
        console.print(f"ShockResult — net output {_fmt_usd(negative.total.output)}")


if __name__ == "__main__":
    main()
