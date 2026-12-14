"""Clean Python SDK for OpenSAM.

Provides a zero-friction programmatic facade over OpenSAM's 9-bracket regional
SAM solver, deterministic natural-language parser, and signed composite
scenario library::

    from opensam import OpenSAM

    sam = OpenSAM()
    res = sam.shock(
        "37063",
        sector="325412",
        output=100_000_000,
        mrio=["37183", "37135"],
        uncertainty=True,
    )
    res_nl = sam.ask("$250M biotech expansion in Durham County with Research Triangle spillovers")
    res_dc = sam.scenario("ai_datacenter_opex")
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from opensam.ai.nl_parser import parse_nl_scenario, search_sectors
from opensam.ai.scenarios import (
    CompositeScenario,
    CompositeScenarioResult,
    get_scenario_preset,
    list_scenario_presets,
    run_composite_scenario,
)
from opensam.engine.sam import RegionalSAMEngine, get_sam_engine
from opensam.schemas import (
    RPCMethod,
    RPCMethodComparison,
    ShockRequest,
    ShockResult,
    ShockType,
)


def _normalize_fips(fips: str | Sequence[str]) -> list[str]:
    if isinstance(fips, str):
        items = [part.strip() for part in fips.split(",") if part.strip()]
    else:
        items = [str(part).strip() for part in fips if str(part).strip()]
    if not items:
        raise ValueError("At least one 5-digit county or state FIPS code is required.")
    return [code.zfill(5) for code in dict.fromkeys(items)]


def _normalize_optional_fips(fips: str | Sequence[str] | None) -> list[str]:
    if fips is None:
        return []
    if isinstance(fips, str):
        items = [part.strip() for part in fips.split(",") if part.strip()]
    else:
        items = [str(part).strip() for part in fips if str(part).strip()]
    return [code.zfill(5) for code in dict.fromkeys(items)]


def _resolve_shock_magnitude(
    *,
    output: float | None,
    employment: float | None,
    labor_income: float | None,
) -> tuple[ShockType, float]:
    provided: list[tuple[ShockType, float]] = []
    if output is not None:
        provided.append(("output", float(output)))
    if employment is not None:
        provided.append(("employment", float(employment)))
    if labor_income is not None:
        provided.append(("labor_income", float(labor_income)))

    if len(provided) != 1:
        raise ValueError(
            "Provide exactly one shock magnitude: output=..., employment=..., or labor_income=...."
        )

    shock_type, amount = provided[0]
    if amount <= 0.0:
        raise ValueError(
            f"Single-sector shock amount must be positive (got {amount}). "
            "Use sam.scenario(CompositeScenario(...)) for negative/signed shocks."
        )
    return shock_type, amount


class OpenSAM:
    """High-level Python client for OpenSAM regional I-O & SAM analysis."""

    def __init__(self, engine: RegionalSAMEngine | None = None) -> None:
        self._engine: RegionalSAMEngine | None = engine

    @property
    def engine(self) -> RegionalSAMEngine:
        """Lazily initialize and return the underlying ``RegionalSAMEngine``."""
        if self._engine is None:
            self._engine = get_sam_engine()
        return self._engine

    def shock(
        self,
        fips: str | Sequence[str],
        *,
        sector: str,
        output: float | None = None,
        employment: float | None = None,
        labor_income: float | None = None,
        rpc: RPCMethod = "gravity",
        flq_delta: float = 0.25,
        mrio: str | Sequence[str] | None = None,
        uncertainty: bool = False,
        mc_draws: int = 80,
        paths: bool = True,
        environment: bool = True,
    ) -> ShockResult:
        """Run a regional Type I + Type SAM impact shock.

        Args:
            fips: One or more 5-digit county FIPS codes (or state FIPS ending in ``000``).
            sector: BEA 402 detail industry code (e.g., ``'325412'``, ``'541511'``).
            output: Direct output shock in USD (mutually exclusive with employment/labor_income).
            employment: Direct employment shock in jobs.
            labor_income: Direct labor income shock in USD.
            rpc: Regional Purchase Coefficient method (``gravity``, ``flq``, ``aflq``, ``slq``).
            flq_delta: Flegg FLQ convexity parameter in ``(0, 1)``.
            mrio: Optional spillover county FIPS code(s) for coupled multi-county MRIO.
            uncertainty: Enable Monte Carlo 90% confidence intervals.
            mc_draws: Number of Monte Carlo draws when ``uncertainty=True``.
            paths: Include Defourny-Thorbecke Structural Path Analysis (Tier 0-3).
            environment: Include US EPA USEEIO v1.3.0 CO2e carbon footprint.
        """
        fips_list = _normalize_fips(fips)
        mrio_list = [f for f in _normalize_optional_fips(mrio) if f not in fips_list]
        shock_type, amount = _resolve_shock_magnitude(
            output=output,
            employment=employment,
            labor_income=labor_income,
        )
        req = ShockRequest(
            fips=fips_list,
            sector_code=str(sector).strip(),
            shock_type=shock_type,
            amount=amount,
            rpc_method=rpc,
            flq_delta=flq_delta,
            include_mrio=bool(mrio_list),
            mrio_fips=mrio_list,
            include_uncertainty=uncertainty,
            mc_draws=mc_draws,
            include_paths=paths,
            include_environment=environment,
        )
        return self.engine.solve_shock(req)

    def parse(self, prompt: str) -> dict[str, Any]:
        """Deterministically parse a plain-English shock prompt without solving it."""
        return parse_nl_scenario(prompt)

    def ask(
        self,
        prompt: str,
        *,
        execute: bool = True,
        uncertainty: bool | None = None,
        mc_draws: int = 80,
    ) -> ShockResult | CompositeScenarioResult | dict[str, Any]:
        """Parse and execute a plain-English economic impact query.

        Positive single-sector shocks return ``ShockResult``. Negative shocks
        (e.g., layoffs or plant closures) automatically route through signed
        linear superposition and return ``CompositeScenarioResult``. Set
        ``execute=False`` to inspect the deterministic parse mapping without
        running the solver.
        """
        parsed = parse_nl_scenario(prompt)
        if not execute:
            return parsed

        if not parsed.get("parsed_ok"):
            notes = "; ".join(parsed.get("warnings") or ["No BEA 402 sector matched."])
            raise ValueError(f"Could not parse prompt into a valid OpenSAM shock: {notes}")

        shock_req_dict = parsed.get("shock_request")
        if shock_req_dict is not None:
            payload = dict(shock_req_dict)
            if uncertainty is not None:
                payload["include_uncertainty"] = uncertainty
            if payload.get("include_uncertainty"):
                payload["mc_draws"] = mc_draws
            return self.engine.solve_shock(ShockRequest.model_validate(payload))

        comp_dict = parsed.get("composite_scenario")
        if comp_dict is not None:
            scenario = CompositeScenario.model_validate(comp_dict)
            return run_composite_scenario(scenario, solver_fn=self.engine.solve_shock)

        raise ValueError("Parsed prompt produced neither a ShockRequest nor a CompositeScenario.")

    def scenario(
        self,
        scenario: str | CompositeScenario,
        *,
        fips: str | Sequence[str] | None = None,
        mrio: str | Sequence[str] | None = None,
        rpc: RPCMethod | None = None,
        environment: bool = True,
    ) -> CompositeScenarioResult:
        """Run a built-in AI-era/policy scenario preset or custom ``CompositeScenario``."""
        spec = (
            get_scenario_preset(scenario)
            if isinstance(scenario, str)
            else scenario.model_copy(deep=True)
        )
        if fips is not None:
            spec.fips = _normalize_fips(fips)
        if mrio is not None:
            spec.mrio_fips = [f for f in _normalize_optional_fips(mrio) if f not in spec.fips]
        if rpc is not None:
            spec.rpc_method = rpc
        return run_composite_scenario(
            spec,
            solver_fn=self.engine.solve_shock,
            include_environment=environment,
        )

    def compare_rpc(
        self,
        fips: str | Sequence[str],
        *,
        sector: str,
        output: float | None = None,
        employment: float | None = None,
        labor_income: float | None = None,
        flq_delta: float = 0.25,
    ) -> list[RPCMethodComparison]:
        """Compare Gravity, FLQ, AFLQ, and SLQ side-by-side for a regional shock."""
        res = self.shock(
            fips,
            sector=sector,
            output=output,
            employment=employment,
            labor_income=labor_income,
            rpc="gravity",
            flq_delta=flq_delta,
            paths=False,
            environment=False,
        )
        return res.rpc_comparison

    def search_sectors(self, query: str, *, limit: int = 10) -> list[dict[str, Any]]:
        """Search all 402 BEA detail sectors via deterministic synonym + TF-IDF ranking."""
        return search_sectors(query, limit=limit)

    def list_scenarios(self) -> list[dict[str, Any]]:
        """List all built-in verified AI-era and policy composite scenario presets."""
        return list_scenario_presets()
