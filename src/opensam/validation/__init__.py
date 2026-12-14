"""Automated Scientific Validation & Reconciliation Suite for OpenSAM."""

from opensam.validation.benchmark import (
    BENCHMARK_REGIONS,
    BENCHMARK_SECTORS,
    CheckResult,
    ValidationReport,
    render_validation_markdown,
    run_gate1_national_io,
    run_gate2_county_reconciliation,
    run_gate3_multipliers_and_axioms,
    run_validation_suite,
)

__all__ = [
    "BENCHMARK_REGIONS",
    "BENCHMARK_SECTORS",
    "CheckResult",
    "ValidationReport",
    "render_validation_markdown",
    "run_gate1_national_io",
    "run_gate2_county_reconciliation",
    "run_gate3_multipliers_and_axioms",
    "run_validation_suite",
]
