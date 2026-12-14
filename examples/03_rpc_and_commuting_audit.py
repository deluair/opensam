"""OpenSAM Example 3: RPC methodology audit.

Compares Gravity, Flegg FLQ, Augmented FLQ (AFLQ), and Simple Location
Quotient (SLQ) side by side for custom computer programming services (BEA 402
code 541511) in Wake County, NC (FIPS 37183), and quantifies SLQ cross-hauling
bias against the Census LODES8 2024 commuting retention rate.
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

    res = sam.shock("37183", sector="541511", output=100_000_000, paths=False, environment=False)
    retention = res.commuting_retention_rate
    comparisons = res.rpc_comparison
    gravity_rpc = next(c.sector_rpc for c in comparisons if c.method == "gravity")

    table = Table(title="RPC Method Comparison — Wake County Software (541511)", box=box.ROUNDED)
    table.add_column("Method", style="bold")
    table.add_column("Sector RPC", justify="right")
    table.add_column("Output Mult", justify="right")
    table.add_column("Employment Mult", justify="right")
    table.add_column("Total Output", justify="right")
    table.add_column("Total Jobs", justify="right")
    table.add_column("Cross-Hauling Bias", justify="right")
    for c in comparisons:
        bias = c.sector_rpc - gravity_rpc
        table.add_row(
            c.method.upper(),
            f"{c.sector_rpc:.4f}",
            f"{c.type_sam_output_multiplier:.3f}",
            f"{c.type_sam_employment_multiplier:.3f}",
            _fmt_usd(c.total_output),
            f"{c.total_employment:,.1f}",
            f"{bias:+.4f}",
        )
    console.print(table)

    console.print(
        Panel(
            f"[bold]LODES8 2024 commuting retention:[/bold] {retention:.1%}\n"
            "[dim]SLQ assumes all local production satisfies local demand, so when a county "
            "simultaneously imports and exports the same service (cross-hauling) it "
            "systematically overstates the RPC. Gravity corrects for cross-hauling using "
            "observed trade and commuting flows; the bias column above is each method's "
            "sector RPC minus the gravity baseline.[/dim]",
            title="Cross-Hauling Bias vs. LODES8 Retention",
            border_style="cyan",
        )
    )


if __name__ == "__main__":
    main()
