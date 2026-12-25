"""Pytest configuration and federal-artifact availability guards for OpenSAM.

Processed federal artifacts under ``data/processed/`` and raw downloads under
``data/raw/`` are gitignored and generated locally via ``opensam build --state NC``
(and ``scripts/build_multistate.py`` for the 6-state bundle).

Tests that require built federal datasets use the explicit markers below so that:
  - Every offline unit, mathematical, protocol, API-contract, and CLI test runs
    unconditionally on a fresh clone.
  - Every full federal-data reconciliation and multi-state integration test runs
    automatically whenever ``data/processed/`` is built.
"""

from __future__ import annotations

import pytest

from opensam.engine.environment import EPA_GHG_BEA402_PARQUET
from opensam.engine.margins import (
    BEA_MARGINS_PARQUET,
    DETAIL_USE_PRO_XLSX,
    DETAIL_USE_PUR_XLSX,
)
from opensam.ingest.us_fetcher import US_COUNTIES_MASTER_PARQUET, state_artifact_paths
from opensam.schemas import (
    BEA_NAICS_CROSSWALK_PARQUET,
    COUNTY_COMMUTING_PARQUET,
    COUNTY_GDP_BY_SECTOR_PARQUET,
    COUNTY_GEO_PARQUET,
    COUNTY_HOUSEHOLDS_PARQUET,
    COUNTY_INDUSTRY_PARQUET,
    COUNTY_MACRO_PARQUET,
    COUNTY_UNSUPPRESS_REPORT_JSON,
    EPA_GHG_RAW_CSV,
    NATIONAL_IO_2017_NPZ,
    NATIONAL_IO_2025_NPZ,
    NATIONAL_SECTORS_PARQUET,
    NATIONAL_SUMMARY_META_JSON,
    RAW_DIR,
    STATE_REGISTRY_JSON,
)

HAS_NATIONAL_IO: bool = all(
    p.exists()
    for p in (
        NATIONAL_IO_2017_NPZ,
        NATIONAL_IO_2025_NPZ,
        NATIONAL_SECTORS_PARQUET,
        BEA_NAICS_CROSSWALK_PARQUET,
        NATIONAL_SUMMARY_META_JSON,
    )
)

HAS_NC_DATA: bool = HAS_NATIONAL_IO and all(
    p.exists()
    for p in (
        COUNTY_INDUSTRY_PARQUET,
        COUNTY_GDP_BY_SECTOR_PARQUET,
        COUNTY_MACRO_PARQUET,
        COUNTY_COMMUTING_PARQUET,
        COUNTY_HOUSEHOLDS_PARQUET,
        COUNTY_GEO_PARQUET,
        COUNTY_UNSUPPRESS_REPORT_JSON,
    )
)

HAS_EPA_RAW: bool = HAS_NATIONAL_IO and EPA_GHG_RAW_CSV.exists()
HAS_EPA_DATA: bool = HAS_NATIONAL_IO and (
    EPA_GHG_BEA402_PARQUET.exists() or EPA_GHG_RAW_CSV.exists()
)

HAS_RAW_BEA_MARGINS: bool = (
    HAS_NATIONAL_IO and DETAIL_USE_PRO_XLSX.exists() and DETAIL_USE_PUR_XLSX.exists()
)
HAS_MARGINS_DATA: bool = HAS_NATIONAL_IO and (
    BEA_MARGINS_PARQUET.exists() or HAS_RAW_BEA_MARGINS
)

HAS_RAW_NC_DATA: bool = (
    (RAW_DIR / "nc" / "cbp_2023_nc.json").exists()
    and (RAW_DIR / "nc" / "qcew_2025_37000.csv").exists()
    and (RAW_DIR / "nc" / "qcew_2025_37183.csv").exists()
    and (RAW_DIR / "nc" / "qcew_2025_37063.csv").exists()
    and (RAW_DIR / "nc" / "qcew_2025_37135.csv").exists()
)

HAS_RAW_BEA_REGIONAL: bool = (
    (RAW_DIR / "bea_regional" / "CAGDP2.zip").exists()
    and (RAW_DIR / "bea_regional" / "CAINC5N.zip").exists()
    and (RAW_DIR / "bea_regional" / "CAEMP25N.zip").exists()
)

_FLAGSHIP_STATES: tuple[str, ...] = ("CA", "DC", "NC", "NY", "TN", "TX")
HAS_MULTISTATE_DATA: bool = (
    HAS_NC_DATA
    and HAS_EPA_DATA
    and HAS_MARGINS_DATA
    and STATE_REGISTRY_JSON.exists()
    and US_COUNTIES_MASTER_PARQUET.exists()
    and all(
        all(p.exists() for p in state_artifact_paths(st).values()) for st in _FLAGSHIP_STATES
    )
)

requires_national_io = pytest.mark.skipif(
    not HAS_NATIONAL_IO,
    reason="Requires built national BEA I-O artifacts (run `uv run opensam build --state NC`)",
)
requires_nc_data = pytest.mark.skipif(
    not HAS_NC_DATA,
    reason="Requires built NC county SAM artifacts (run `uv run opensam build --state NC`)",
)
requires_nc_and_epa = pytest.mark.skipif(
    not (HAS_NC_DATA and HAS_EPA_DATA),
    reason="Requires built NC SAM + EPA GHG artifacts (run `uv run opensam build --state NC`)",
)
requires_epa_data = pytest.mark.skipif(
    not HAS_EPA_DATA,
    reason="Requires built EPA GHG BEA 402 table or raw CSV (run `uv run opensam build --state NC`)",
)
requires_epa_raw = pytest.mark.skipif(
    not HAS_EPA_RAW,
    reason="Requires raw EPA GHG CSV + national I-O (run `uv run opensam build --state NC`)",
)
requires_raw_bea_margins = pytest.mark.skipif(
    not HAS_RAW_BEA_MARGINS,
    reason="Requires raw BEA 2017 Use workbooks under data/raw/bea_io/extracted/",
)
requires_raw_nc_data = pytest.mark.skipif(
    not HAS_RAW_NC_DATA,
    reason="Requires raw NC CBP/QCEW files under data/raw/nc/",
)
requires_raw_bea_regional = pytest.mark.skipif(
    not HAS_RAW_BEA_REGIONAL,
    reason="Requires raw BEA Regional ZIPs under data/raw/bea_regional/",
)
requires_multistate_data = pytest.mark.skipif(
    not HAS_MULTISTATE_DATA,
    reason="Requires 6-state flagship build (run `uv run python scripts/build_multistate.py`)",
)
