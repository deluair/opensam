# Contributing to OpenSAM

Thanks for your interest in contributing. OpenSAM is a clean-room, open-source
US regional Input-Output & Social Accounting Matrix (SAM) engine. This document
describes how to set up the project, the contribution workflow, and the
clean-room data policy that protects the project's public-domain integrity.

## Clean-room data policy (required reading)

OpenSAM is built **only** on public US federal accounts. Before contributing
any data, code, crosswalk, RPC coefficient, or dataset, confirm it traces to a
public federal source:

- **BEA** — 2017 Benchmark Input-Output (402 industries), 2025 Summary accounts,
  regional accounts (CAGDP2, CAINC5N, CAEMP25N).
- **BLS** — QCEW annual employment & wages.
- **Census Bureau** — CBP, LEHD/LODES8, ACS 5-year estimates.
- **US EPA** — USEEIO Supply Chain GHG Emission Factors v1.3.0.

**Never contribute:**

- Proprietary, licensed, or subscription-gated crosswalks, RPCs, or datasets.
- Any data you do not have the right to redistribute under the MIT license.
- Reverse-engineered or scraped figures that cannot be traced to a public source.
- BEA sector codes or FIPS codes invented from memory — always verify against
  `data/processed/national_sectors_2025.parquet` and
  `data/processed/county_macro_nc_2025.parquet`.

If you cannot attribute a number to a public federal source, do not add it.
Prefer leaving a `warnings` note (as the natural-language parser already does)
over fabricating a value.

## Development setup

Requires Python `>=3.11` and [`uv`](https://docs.astral.sh/uv/).

```bash
git clone <repo-url> opensam
cd opensam
uv sync --extra dev
```

The `opensam` package lives under `src/opensam`. Run everything through `uv run`:

```bash
uv run opensam --help
bash scripts/verify.sh
```

## Building the data

OpenSAM's engine runs on processed federal artifacts under `data/`. Build the
national core and a state county SAM database with:

```bash
uv run opensam build --state NC
uv run opensam fetch --state TN --counties 47093
```

These commands download public federal APIs and write Parquet/NPZ/JSON artifacts
to `data/processed/` (gitignored). They never write to a database by hand.

## Pre-PR checklist (3 gates)

Every pull request must pass local CI parity (`bash scripts/verify.sh`) and all three verification gates before it is reviewed:

1. **Tests** — `uv run --extra dev pytest -q` must pass. The suite covers solver
   identities, quantitative invariants, NLP parsing, scenario superposition, API
   routes, and MCP dispatch.
2. **Lint & JS Syntax** — `uv run --extra dev ruff check src/ tests/ scripts/ examples/`
   and `node --check web/app.js` must pass (zero path/privacy/secret leaks).
3. **Scientific validation** — run the 3-gate validation suite and confirm
   **PASS** on all 16 checks (Gate 1 national I-O identities, Gate 2 county
   LP/BEA reconciliation, Gate 3 multiplier & regionalization axioms):

   ```bash
   uv run opensam validate --report VALIDATION_REPORT.md
   ```

Do not open a PR that changes solver, regionalization, or scenario logic without
re-running Gate 3. The suite exits non-zero on any failing check.

## Workflow

1. Open an issue describing the bug or feature.
2. Create a branch: `feature/<short-name>` or `fix/<short-name>`.
3. Make focused changes. Do not reformat or refactor untouched code.
4. Run the 3-gate checklist above.
5. Open a pull request with a short, imperative title.

Keep commits small, lowercase, and imperative. Do not commit `.env` files,
credentials, or generated data artifacts.

## Code style

- Python: `ruff` formatting and linting (see `pyproject.toml`).
- Type hints required on public APIs.
- Pydantic models define all request/response contracts in
  `src/opensam/schemas.py` — keep them in sync across the SDK, REST, CLI, and MCP
  surfaces.
- No comments added to code unless they explain a non-obvious invariant.

## License

By contributing, you agree that your contributions are licensed under the
MIT License (see `LICENSE`).
