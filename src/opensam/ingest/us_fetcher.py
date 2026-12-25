"""Nationwide US On-Demand Federal Data Fetcher & State Builder for OpenSAM.

Downloads and reconciles primary federal datasets for ANY of the 50 US states
plus the District of Columbia (~3,143 counties) on demand, reusing the core
EFSY LP unsuppression and BEA Regional Accounts reconciliation pipeline:

- Census County Business Patterns (CBP) API (keyless or via ``CENSUS_API_KEY``)
- Census ACS 5-Year Household Income & Population API
- Census LEHD LODES8 Origin-Destination Commuting Flows (with 2024->2023->2022 fallback)
- BLS QCEW Open Data Annual Area CSVs (statewide + requested or top-GDP counties)
- BEA Regional Accounts ZIPs (``CAGDP2``, ``CAINC5N``, ``CAEMP25N``)
- BEA National Input-Output Tables + BLS US000 QCEW + Census Gazetteer + EPA GHG
"""

from __future__ import annotations

import csv
import io
import json
import os
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import duckdb
import httpx
import numpy as np
import pandas as pd

from opensam import __version__
from opensam.engine.unsuppress import (
    CountyUnsuppressDiagnostics,
    unsuppress_cbp_county,
    unsuppress_county_qcew_cbp,
)
from opensam.ingest.bea_io import (
    BEA_EXTRACTED_DIR,
    DETAIL_IMPORT_XLSX,
    DETAIL_MAKE_XLSX,
    DETAIL_USE_XLSX,
    QCEW_US_2025_CSV,
    SUMMARY_IMPORT_XLSX,
    SUMMARY_MAKE_XLSX,
    SUMMARY_USE_XLSX,
    build_national_io,
)
from opensam.ingest.county_data import (
    _apply_proprietor_scaling,
    _collapse_unique_naics,
    _extract_caemp25n_county_lookup,
    _extract_cainc5n_county_lookup,
    _load_cbp_json,
    _parse_bea_float,
    _reconcile_county_labor_income,
    _write_parquet,
    build_county_gdp_by_sector,
    build_county_macro_table,
    download_qcew_county,
    fetch_state_bea_regional,
    ingest_acs_households,
    ingest_lodes8_commuting,
    ingest_us_counties_geo,
)
from opensam.schemas import (
    BEA_NAICS_CROSSWALK_PARQUET,
    COUNTY_GEO_PARQUET,
    EPA_GHG_RAW_CSV,
    NATIONAL_IO_2017_NPZ,
    NATIONAL_IO_2025_NPZ,
    NATIONAL_SECTORS_PARQUET,
    NATIONAL_SUMMARY_META_JSON,
    PROCESSED_DIR,
    RAW_DIR,
)

# ---------------------------------------------------------------------------
# Complete 50 US States + DC FIPS Registry
# ---------------------------------------------------------------------------

STATE_FIPS_TO_ABBR: dict[str, str] = {
    "01": "AL",
    "02": "AK",
    "04": "AZ",
    "05": "AR",
    "06": "CA",
    "08": "CO",
    "09": "CT",
    "10": "DE",
    "11": "DC",
    "12": "FL",
    "13": "GA",
    "15": "HI",
    "16": "ID",
    "17": "IL",
    "18": "IN",
    "19": "IA",
    "20": "KS",
    "21": "KY",
    "22": "LA",
    "23": "ME",
    "24": "MD",
    "25": "MA",
    "26": "MI",
    "27": "MN",
    "28": "MS",
    "29": "MO",
    "30": "MT",
    "31": "NE",
    "32": "NV",
    "33": "NH",
    "34": "NJ",
    "35": "NM",
    "36": "NY",
    "37": "NC",
    "38": "ND",
    "39": "OH",
    "40": "OK",
    "41": "OR",
    "42": "PA",
    "44": "RI",
    "45": "SC",
    "46": "SD",
    "47": "TN",
    "48": "TX",
    "49": "UT",
    "50": "VT",
    "51": "VA",
    "53": "WA",
    "54": "WV",
    "55": "WI",
    "56": "WY",
}

ABBR_TO_STATE_FIPS: dict[str, str] = {abbr: fips for fips, abbr in STATE_FIPS_TO_ABBR.items()}

STATE_ABBR_TO_NAME: dict[str, str] = {
    "AL": "Alabama",
    "AK": "Alaska",
    "AZ": "Arizona",
    "AR": "Arkansas",
    "CA": "California",
    "CO": "Colorado",
    "CT": "Connecticut",
    "DE": "Delaware",
    "DC": "District of Columbia",
    "FL": "Florida",
    "GA": "Georgia",
    "HI": "Hawaii",
    "ID": "Idaho",
    "IL": "Illinois",
    "IN": "Indiana",
    "IA": "Iowa",
    "KS": "Kansas",
    "KY": "Kentucky",
    "LA": "Louisiana",
    "ME": "Maine",
    "MD": "Maryland",
    "MA": "Massachusetts",
    "MI": "Michigan",
    "MN": "Minnesota",
    "MS": "Mississippi",
    "MO": "Missouri",
    "MT": "Montana",
    "NE": "Nebraska",
    "NV": "Nevada",
    "NH": "New Hampshire",
    "NJ": "New Jersey",
    "NM": "New Mexico",
    "NY": "New York",
    "NC": "North Carolina",
    "ND": "North Dakota",
    "OH": "Ohio",
    "OK": "Oklahoma",
    "OR": "Oregon",
    "PA": "Pennsylvania",
    "RI": "Rhode Island",
    "SC": "South Carolina",
    "SD": "South Dakota",
    "TN": "Tennessee",
    "TX": "Texas",
    "UT": "Utah",
    "VT": "Vermont",
    "VA": "Virginia",
    "WA": "Washington",
    "WV": "West Virginia",
    "WI": "Wisconsin",
    "WY": "Wyoming",
}

_STATE_NAME_TO_ABBR: dict[str, str] = {
    name.lower(): abbr for abbr, name in STATE_ABBR_TO_NAME.items()
}

# ---------------------------------------------------------------------------
# Verified Official Federal Dataset URLs
# ---------------------------------------------------------------------------

BEA_REGIONAL_URLS: dict[str, str] = {
    "CAGDP2.zip": "https://apps.bea.gov/regional/zip/CAGDP2.zip",
    "CAINC5N.zip": "https://apps.bea.gov/regional/zip/CAINC5N.zip",
    "CAEMP25N.zip": "https://apps.bea.gov/regional/zip/CAEMP25N.zip",
}

BEA_IO_URLS: dict[str, str] = {
    "AllTablesIO.zip": "https://apps.bea.gov/industry/iTables%20Static%20Files/AllTablesIO.zip",
    "AllTablesSUP.zip": "https://apps.bea.gov/industry/iTables%20Static%20Files/AllTablesSUP.zip",
}

CENSUS_GAZETTEER_URL = (
    "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/"
    "2024_Gazetteer/2024_Gaz_counties_national.zip"
)

EPA_GHG_URL = (
    "https://pasteur.epa.gov/uploads/10.23719/1531143/"
    "SupplyChainGHGEmissionFactors_v1.3.0_NAICS_CO2e_USD2022.csv"
)

ACS_HOUSEHOLD_VARS: tuple[str, ...] = (
    "NAME",
    "B01003_001E",
    "B19025_001E",
    *(f"B19001_{i:03d}E" for i in range(1, 18)),
)

STATE_REGISTRY_JSON = PROCESSED_DIR / "state_registry.json"
US_COUNTIES_MASTER_PARQUET = PROCESSED_DIR / "us_counties_master_2025.parquet"
_REGISTRY_LOCK = threading.Lock()

# Official BEA Regional Accounts combined county + independent-city FIPS mappings
# (Hawaii Maui+Kalawao and 23 Virginia county+city combinations) -> Census Gazetteer FIPS.
_BEA_COMBINED_COUNTY_CONSTITUENTS: dict[str, tuple[str, ...]] = {
    "15901": ("15009", "15005"),  # Maui + Kalawao, HI
    "51901": ("51003", "51540"),  # Albemarle + Charlottesville, VA
    "51903": ("51005", "51580"),  # Alleghany + Covington, VA
    "51907": ("51015", "51790", "51820"),  # Augusta, Staunton + Waynesboro, VA
    "51911": ("51031", "51680"),  # Campbell + Lynchburg, VA
    "51913": ("51035", "51640"),  # Carroll + Galax, VA
    "51918": ("51053", "51570", "51730"),  # Dinwiddie, Colonial Heights + Petersburg, VA
    "51919": ("51059", "51600", "51610"),  # Fairfax, Fairfax City + Falls Church, VA
    "51921": ("51069", "51840"),  # Frederick + Winchester, VA
    "51923": ("51081", "51595"),  # Greensville + Emporia, VA
    "51929": ("51089", "51690"),  # Henry + Martinsville, VA
    "51931": ("51095", "51830"),  # James City + Williamsburg, VA
    "51933": ("51121", "51750"),  # Montgomery + Radford, VA
    "51939": ("51143", "51590"),  # Pittsylvania + Danville, VA
    "51941": ("51149", "51670"),  # Prince George + Hopewell, VA
    "51942": ("51153", "51683", "51685"),  # Prince William, Manassas + Manassas Park, VA
    "51944": ("51161", "51775"),  # Roanoke + Salem, VA
    "51945": ("51163", "51530", "51678"),  # Rockbridge, Buena Vista + Lexington, VA
    "51947": ("51165", "51660"),  # Rockingham + Harrisonburg, VA
    "51949": ("51175", "51620"),  # Southampton + Franklin, VA
    "51951": ("51177", "51630"),  # Spotsylvania + Fredericksburg, VA
    "51953": ("51191", "51520"),  # Washington + Bristol, VA
    "51955": ("51195", "51720"),  # Wise + Norton, VA
    "51958": ("51199", "51735"),  # York + Poquoson, VA
}


# ---------------------------------------------------------------------------
# State Normalization & Artifact Path Helpers
# ---------------------------------------------------------------------------


def normalize_state_abbr(state: str) -> str:
    """Normalize a 2-letter state code, 2-digit FIPS, or state name to uppercase USPS abbr."""
    raw = str(state).strip()
    if not raw:
        raise ValueError("State identifier cannot be empty.")
    upper = raw.upper()
    if upper in ABBR_TO_STATE_FIPS:
        return upper
    if raw.isdigit():
        fips = raw.zfill(2)
        if fips in STATE_FIPS_TO_ABBR:
            return STATE_FIPS_TO_ABBR[fips]
    lower = raw.lower()
    if lower in _STATE_NAME_TO_ABBR:
        return _STATE_NAME_TO_ABBR[lower]
    raise ValueError(
        f"Unknown US state identifier: {state!r}. "
        "Provide a 2-letter abbreviation (e.g. 'NC', 'TN'), 2-digit FIPS ('37'), or full name."
    )


def state_artifact_paths(
    state_abbr: str,
    year: int = 2025,
    lodes_year: int = 2024,
    acs_year: int = 2024,
) -> dict[str, Path]:
    """Return canonical processed artifact paths for any US state.

    For ``NC`` with default years (2025/2024/2024), these match ``opensam.schemas``
    exactly.
    """
    st = normalize_state_abbr(state_abbr).lower()
    return {
        "industry": PROCESSED_DIR / f"county_industry_{st}_{year}.parquet",
        "gdp_by_sector": PROCESSED_DIR / f"county_gdp_by_sector_{st}_{year}.parquet",
        "macro": PROCESSED_DIR / f"county_macro_{st}_{year}.parquet",
        "commuting": PROCESSED_DIR / f"county_commuting_{st}_{lodes_year}.parquet",
        "households": PROCESSED_DIR / f"county_households_{st}_{acs_year}.parquet",
        "report": PROCESSED_DIR / f"county_unsuppress_report_{st}.json",
    }


def list_built_states(processed_dir: Path | None = None) -> list[str]:
    """Return sorted 2-letter abbreviations of all states with built county macro tables."""
    pdir = processed_dir or PROCESSED_DIR
    if not pdir.exists():
        return []
    found: set[str] = set()
    for p in pdir.glob("county_macro_*_*.parquet"):
        parts = p.stem.split("_")
        # county_macro_<st>_<year>
        if len(parts) >= 4:
            abbr = parts[2].upper()
            if abbr in ABBR_TO_STATE_FIPS:
                found.add(abbr)
    return sorted(found)


# ---------------------------------------------------------------------------
# Federal API URL Builders (Deterministic & Offline-Testable)
# ---------------------------------------------------------------------------


def _resolve_census_api_key(api_key: str | None = None) -> str | None:
    key = api_key if api_key is not None else os.environ.get("CENSUS_API_KEY")
    if key is None:
        return None
    cleaned = key.strip()
    return cleaned or None


def cbp_county_url(
    state_fips: str,
    year: int = 2023,
    api_key: str | None = None,
) -> str:
    """Build Census County Business Patterns (CBP) county-level API URL for a state."""
    st_fips = str(state_fips).strip().zfill(2)
    if st_fips not in STATE_FIPS_TO_ABBR:
        raise ValueError(f"Invalid 2-digit US state FIPS: {state_fips!r}")
    naics_var = "NAICS2017" if year >= 2017 else "NAICS2012"
    url = (
        f"https://api.census.gov/data/{year}/cbp"
        f"?get=NAME,{naics_var},EMPSZES,ESTAB,EMP,EMP_N,PAYANN"
        f"&for=county:*&in=state:{st_fips}"
    )
    key = _resolve_census_api_key(api_key)
    if key:
        url += f"&key={key}"
    return url


def cbp_state_url(
    state_fips: str,
    year: int = 2023,
    api_key: str | None = None,
) -> str:
    """Build Census County Business Patterns (CBP) state-level API URL."""
    st_fips = str(state_fips).strip().zfill(2)
    if st_fips not in STATE_FIPS_TO_ABBR:
        raise ValueError(f"Invalid 2-digit US state FIPS: {state_fips!r}")
    naics_var = "NAICS2017" if year >= 2017 else "NAICS2012"
    url = (
        f"https://api.census.gov/data/{year}/cbp"
        f"?get=NAME,{naics_var},EMPSZES,ESTAB,EMP,PAYANN"
        f"&for=state:{st_fips}"
    )
    key = _resolve_census_api_key(api_key)
    if key:
        url += f"&key={key}"
    return url


def acs5_county_url(
    state_fips: str,
    year: int = 2024,
    api_key: str | None = None,
) -> str:
    """Build Census ACS 5-Year county population & household income bracket API URL."""
    st_fips = str(state_fips).strip().zfill(2)
    if st_fips not in STATE_FIPS_TO_ABBR:
        raise ValueError(f"Invalid 2-digit US state FIPS: {state_fips!r}")
    vars_csv = ",".join(ACS_HOUSEHOLD_VARS)
    url = (
        f"https://api.census.gov/data/{year}/acs/acs5"
        f"?get={vars_csv}&for=county:*&in=state:{st_fips}"
    )
    key = _resolve_census_api_key(api_key)
    if key:
        url += f"&key={key}"
    return url


def lodes8_od_url(
    state_abbr: str,
    part: Literal["main", "aux"] = "main",
    year: int = 2024,
    job_type: str = "JT00",
) -> str:
    """Build Census LEHD LODES8 Origin-Destination (OD) gzip CSV download URL."""
    abbr = normalize_state_abbr(state_abbr)
    st = abbr.lower()
    if part not in ("main", "aux"):
        raise ValueError(f"LODES OD part must be 'main' or 'aux', got {part!r}")
    return (
        f"https://lehd.ces.census.gov/data/lodes/LODES8/{st}/od/"
        f"{st}_od_{part}_{job_type}_{year}.csv.gz"
    )


def qcew_area_url(area_fips: str, year: int = 2025) -> str:
    """Build BLS QCEW Open Data annual CSV API URL for a county, state, or US000."""
    raw = str(area_fips).strip().upper()
    code = raw if raw.startswith("US") else raw.zfill(5)
    return f"https://data.bls.gov/cew/data/api/{year}/a/area/{code}.csv"


# ---------------------------------------------------------------------------
# Streaming Download Helpers
# ---------------------------------------------------------------------------


def _download_file(
    url: str,
    dest: Path,
    timeout: float = 120.0,
    force: bool = False,
    min_bytes: int = 64,
) -> Path:
    """Stream-download a URL to ``dest`` atomically, skipping if already cached."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not force and dest.exists() and dest.stat().st_size >= min_bytes:
        return dest

    tmp_path = dest.with_suffix(dest.suffix + ".part")
    try:
        with (
            httpx.Client(
                timeout=timeout,
                follow_redirects=True,
                headers={"User-Agent": f"OpenSAM/{__version__} (public-federal-data-client)"},
            ) as client,
            client.stream("GET", url) as resp,
        ):
            resp.raise_for_status()
            with tmp_path.open("wb") as fh:
                for chunk in resp.iter_bytes(chunk_size=131_072):
                    if chunk:
                        fh.write(chunk)
        if tmp_path.stat().st_size < min_bytes:
            raise ValueError(
                f"Downloaded file from {url} is unexpectedly small "
                f"({tmp_path.stat().st_size} bytes)"
            )
        tmp_path.replace(dest)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    return dest


def ensure_bea_regional_zips(
    bea_dir: Path | None = None,
    force: bool = False,
    timeout: float = 180.0,
) -> dict[str, Path]:
    """Ensure national BEA Regional Accounts ZIPs (CAGDP2, CAINC5N, CAEMP25N) exist locally."""
    bdir = bea_dir or (RAW_DIR / "bea_regional")
    bdir.mkdir(parents=True, exist_ok=True)
    out: dict[str, Path] = {}
    for fname, url in BEA_REGIONAL_URLS.items():
        out[fname] = _download_file(
            url=url,
            dest=bdir / fname,
            timeout=timeout,
            force=force,
            min_bytes=100_000,
        )
    return out


def ensure_counties_gazetteer(
    dest_zip: Path | None = None,
    build_parquet: bool = True,
    force: bool = False,
    timeout: float = 60.0,
) -> Path:
    """Ensure Census 2024 National Counties Gazetteer ZIP (and processed Parquet) exist."""
    zpath = dest_zip or (RAW_DIR / "geo" / "counties_gazetteer.zip")
    _download_file(
        url=CENSUS_GAZETTEER_URL,
        dest=zpath,
        timeout=timeout,
        force=force,
        min_bytes=10_000,
    )
    if build_parquet and (force or not COUNTY_GEO_PARQUET.exists()):
        ingest_us_counties_geo(gaz_zip=zpath, out_path=COUNTY_GEO_PARQUET)
    return zpath


def ensure_epa_ghg_factors(
    dest_csv: Path | None = None,
    force: bool = False,
    timeout: float = 60.0,
) -> Path:
    """Ensure EPA USEEIO v1.3.0 Supply Chain GHG Emission Factors CSV exists locally."""
    out = dest_csv or EPA_GHG_RAW_CSV
    return _download_file(
        url=EPA_GHG_URL,
        dest=out,
        timeout=timeout,
        force=force,
        min_bytes=10_000,
    )


def _extract_xlsx_flat(zip_path: Path, target_dir: Path) -> list[Path]:
    """Extract all ``.xlsx`` members from a BEA archive directly into ``target_dir``."""
    target_dir.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []
    with zipfile.ZipFile(zip_path) as zf:
        for name in zf.namelist():
            if name.endswith("/") or not name.lower().endswith(".xlsx"):
                continue
            base = Path(name).name
            if base.startswith(("~$", ".")):
                continue
            out_path = target_dir / base
            with zf.open(name) as src, out_path.open("wb") as dst:
                dst.write(src.read())
            extracted.append(out_path)
    return extracted


def fetch_national_bea_io(
    force: bool = False,
    build: bool = True,
    year_qcew: int = 2025,
    timeout: float = 180.0,
) -> dict[str, Any]:
    """Download required BEA National I-O tables, US000 QCEW, Gazetteer & EPA GHG, then build.

    Allows a fresh clone of ``deluair/opensam`` to bootstrap the entire 402-sector
    2025 RAS-updated national I-O core with a single command. Existing raw and
    processed files are reused automatically unless ``force=True``.
    """
    required_xlsx = (
        DETAIL_MAKE_XLSX,
        DETAIL_USE_XLSX,
        DETAIL_IMPORT_XLSX,
        SUMMARY_MAKE_XLSX,
        SUMMARY_USE_XLSX,
        SUMMARY_IMPORT_XLSX,
    )
    bea_io_dir = RAW_DIR / "bea_io"
    bea_io_dir.mkdir(parents=True, exist_ok=True)

    # 1. Ensure extracted BEA I-O workbooks exist
    if force or not all(p.exists() for p in required_xlsx):
        local_after_redef = bea_io_dir / "make_use_after_redef.zip"
        if not force and local_after_redef.exists() and local_after_redef.stat().st_size > 100_000:
            _extract_xlsx_flat(local_after_redef, BEA_EXTRACTED_DIR)

    if force or not all(p.exists() for p in required_xlsx):
        for fname, url in BEA_IO_URLS.items():
            zpath = _download_file(
                url=url,
                dest=bea_io_dir / fname,
                timeout=timeout,
                force=force,
                min_bytes=100_000,
            )
            _extract_xlsx_flat(zpath, BEA_EXTRACTED_DIR)

    # 2. Ensure US000 QCEW national employment CSV exists for national BEA employment mapping
    if force or not QCEW_US_2025_CSV.exists():
        QCEW_US_2025_CSV.parent.mkdir(parents=True, exist_ok=True)
        fetched = False
        for yr in (year_qcew, year_qcew - 1):
            try:
                _download_file(
                    url=qcew_area_url("US000", year=yr),
                    dest=QCEW_US_2025_CSV,
                    timeout=timeout,
                    force=True,
                    min_bytes=10_000,
                )
                fetched = True
                break
            except httpx.HTTPError:
                continue
        if not fetched:
            raise RuntimeError(
                f"Failed to download BLS QCEW US000 CSV for years {year_qcew} or {year_qcew - 1}."
            )

    # 3. Ensure Gazetteer and EPA GHG factors exist
    ensure_counties_gazetteer(build_parquet=True, force=force)
    ensure_epa_ghg_factors(force=force)

    # 4. Build processed national 402-sector I-O artifacts if missing or forced
    national_artifacts = (
        NATIONAL_IO_2017_NPZ,
        NATIONAL_IO_2025_NPZ,
        NATIONAL_SECTORS_PARQUET,
        BEA_NAICS_CROSSWALK_PARQUET,
        NATIONAL_SUMMARY_META_JSON,
    )
    if build and (force or not all(p.exists() for p in national_artifacts)):
        return build_national_io()

    if NATIONAL_SUMMARY_META_JSON.exists():
        return json.loads(NATIONAL_SUMMARY_META_JSON.read_text(encoding="utf-8"))
    return {"status": "downloaded", "extracted_dir": str(BEA_EXTRACTED_DIR)}


# ---------------------------------------------------------------------------
# State-Level Federal Fetch + EFSY LP Unsuppression & BEA Reconciliation
# ---------------------------------------------------------------------------


def _latest_bea_year_col(df: pd.DataFrame, preferred: int) -> int:
    """Return ``preferred`` if present in BEA DataFrame columns, else the latest numeric year."""
    if str(preferred) in df.columns:
        return preferred
    numeric_years = sorted(
        int(c) for c in df.columns if str(c).isdigit() and 1990 <= int(c) <= 2100
    )
    if not numeric_years:
        raise ValueError("No numeric year columns found in BEA regional DataFrame.")
    return numeric_years[-1]


def _select_top_gdp_counties(
    cagdp2_df: pd.DataFrame,
    year: int,
    top_n: int = 5,
) -> list[str]:
    """Select the top-N largest counties in a state by BEA CAGDP2 LineCode 1 GDP."""
    yr_col = str(_latest_bea_year_col(cagdp2_df, preferred=year))
    sub = cagdp2_df[
        (cagdp2_df["LineCode"] == "1") & (~cagdp2_df["GeoFIPS"].str.endswith("000"))
    ].copy()
    sub["gdp"] = sub[yr_col].map(_parse_bea_float).fillna(0.0)
    top = sub.sort_values("gdp", ascending=False).head(max(0, top_n))
    return [str(f).zfill(5) for f in top["GeoFIPS"].tolist()]


def _download_lodes8_with_fallback(
    state_abbr: str,
    dest_dir: Path,
    year_lodes: int = 2024,
    force: bool = False,
    timeout: float = 120.0,
) -> tuple[list[Path], int | None]:
    """Download LODES8 ``main`` + ``aux`` OD files with graceful year fallback (2024->2023->2022)."""
    st = state_abbr.lower()
    candidate_years = [year_lodes, year_lodes - 1, year_lodes - 2]

    # First check if already cached locally for any candidate year when not forcing
    if not force:
        for yr in candidate_years:
            main_p = dest_dir / f"{st}_od_main_JT00_{yr}.csv.gz"
            aux_p = dest_dir / f"{st}_od_aux_JT00_{yr}.csv.gz"
            if main_p.exists() and main_p.stat().st_size > 200:
                files = [main_p]
                if aux_p.exists() and aux_p.stat().st_size > 200:
                    files.append(aux_p)
                return files, yr

    for yr in candidate_years:
        main_url = lodes8_od_url(state_abbr, part="main", year=yr)
        main_dest = dest_dir / f"{st}_od_main_JT00_{yr}.csv.gz"
        try:
            _download_file(main_url, main_dest, timeout=timeout, force=force, min_bytes=200)
        except (httpx.HTTPError, ValueError):
            continue

        files = [main_dest]
        aux_url = lodes8_od_url(state_abbr, part="aux", year=yr)
        aux_dest = dest_dir / f"{st}_od_aux_JT00_{yr}.csv.gz"
        try:
            _download_file(aux_url, aux_dest, timeout=timeout, force=force, min_bytes=200)
            files.append(aux_dest)
        except (httpx.HTTPError, ValueError):
            # Some states/vintages may omit aux; main OD alone still gives resident retention
            pass
        return files, yr

    return [], None


def _update_state_registry(
    state_abbr: str,
    state_fips: str,
    report: dict[str, Any],
    paths: dict[str, Path],
) -> None:
    """Register or update a built state entry in ``data/processed/state_registry.json``."""
    summary = report["summary"]
    n_counties = int(
        summary.get("n_counties", summary.get(f"n_{state_abbr.lower()}_counties", 0))
    )
    with _REGISTRY_LOCK:
        STATE_REGISTRY_JSON.parent.mkdir(parents=True, exist_ok=True)
        if STATE_REGISTRY_JSON.exists():
            try:
                reg = json.loads(STATE_REGISTRY_JSON.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                reg = {}
        else:
            reg = {}

        states = reg.setdefault("states", {})
        states[state_abbr] = {
            "state_abbr": state_abbr,
            "state_fips": state_fips,
            "state_name": STATE_ABBR_TO_NAME[state_abbr],
            "built_at_utc": datetime.now(UTC).isoformat(),
            "year": report["year"],
            "n_counties": n_counties,
            "n_qcew_fused_counties": int(summary["n_qcew_fused_counties"]),
            "n_industry_rows": int(summary["n_industry_rows"]),
            "bounds_violations": int(summary["total_bounds_violations"]),
            "data_vintages": report["data_vintages"],
            "artifacts": {
                k: str(v.relative_to(PROCESSED_DIR.parent.parent)) for k, v in paths.items()
            },
        }
        reg["updated_at_utc"] = datetime.now(UTC).isoformat()
        STATE_REGISTRY_JSON.write_text(json.dumps(reg, indent=2), encoding="utf-8")


def register_existing_state(
    state_abbr: str,
    year: int = 2025,
    lodes_year: int = 2024,
    acs_year: int = 2024,
) -> dict[str, Any]:
    """Register an already-built state's artifacts and report into ``state_registry.json``."""
    abbr = normalize_state_abbr(state_abbr)
    st_fips = ABBR_TO_STATE_FIPS[abbr]
    paths = state_artifact_paths(
        state_abbr=abbr,
        year=year,
        lodes_year=lodes_year,
        acs_year=acs_year,
    )
    missing = [k for k, p in paths.items() if not p.exists()]
    if missing:
        raise FileNotFoundError(
            f"Cannot register state {abbr}: missing processed artifacts {missing}."
        )
    report = json.loads(paths["report"].read_text(encoding="utf-8"))
    _update_state_registry(abbr, st_fips, report, paths)
    return report


def _read_bea_lines_all_states(
    zip_path: Path,
    line_codes: set[str],
    preferred_year: int,
) -> tuple[dict[str, dict[str, float]], dict[str, str], int]:
    """Read requested BEA LineCodes across all 50 states + DC from a BEA Regional ZIP."""
    values: dict[str, dict[str, float]] = {}
    names: dict[str, str] = {}
    resolved_year: int | None = None

    with zipfile.ZipFile(zip_path) as zf:
        all_members = [n for n in zf.namelist() if n.endswith(".csv")]
        for abbr in sorted(ABBR_TO_STATE_FIPS):
            token = f"_{abbr}_"
            matches = [n for n in all_members if token in n]
            if not matches:
                continue
            with zf.open(matches[0]) as fh:
                reader = csv.DictReader(io.TextIOWrapper(fh, encoding="latin1"))
                fieldnames = reader.fieldnames or []
                if resolved_year is None:
                    if str(preferred_year) in fieldnames:
                        resolved_year = preferred_year
                    else:
                        yrs = sorted(
                            int(c)
                            for c in fieldnames
                            if str(c).isdigit() and 1990 <= int(c) <= 2100
                        )
                        if not yrs:
                            raise ValueError(f"No numeric year column in {matches[0]}")
                        resolved_year = yrs[-1]
                yr_col = str(resolved_year)
                for row in reader:
                    lc = (row.get("LineCode") or "").strip()
                    if lc not in line_codes:
                        continue
                    geo = (row.get("GeoFIPS") or "").strip().strip('"').strip()
                    if len(geo) != 5 or not geo.isdigit():
                        continue
                    val = _parse_bea_float(row.get(yr_col))
                    values.setdefault(geo, {})[lc] = val
                    if geo not in names:
                        names[geo] = (
                            (row.get("GeoName") or "").strip().strip('"').rstrip("*").strip()
                        )

    if resolved_year is None:
        raise FileNotFoundError(f"No state CSV files found inside {zip_path}")
    return values, names, resolved_year


def build_us_master_index(
    bea_dir: Path | None = None,
    geo_parquet: Path | None = None,
    out_path: Path | None = US_COUNTIES_MASTER_PARQUET,
    year: int = 2025,
    emp_year: int = 2022,
) -> pd.DataFrame:
    """Build nationwide ~3,115-county BEA 2025 + Census Gazetteer master index Parquet.

    Reads all 51 state CSVs (50 states + DC) directly from the cached BEA Regional
    ZIPs (``CAGDP2.zip``, ``CAINC5N.zip``, ``CAEMP25N.zip``) and joins them with
    ``us_counties_geo_2024.parquet`` (computing exact area-weighted centroids for
    the 24 BEA combined county+independent-city areas in HI and VA).
    """
    bdir = bea_dir or (RAW_DIR / "bea_regional")
    ensure_bea_regional_zips(bea_dir=bdir, force=False)
    gpath = geo_parquet or COUNTY_GEO_PARQUET
    if not gpath.exists():
        ensure_counties_gazetteer(build_parquet=True, force=False)

    gdp_vals, gdp_names, _ = _read_bea_lines_all_states(
        bdir / "CAGDP2.zip", line_codes={"1"}, preferred_year=year
    )
    inc_vals, inc_names, _ = _read_bea_lines_all_states(
        bdir / "CAINC5N.zip", line_codes={"10", "20", "35", "36"}, preferred_year=year
    )
    emp_vals, _, _ = _read_bea_lines_all_states(
        bdir / "CAEMP25N.zip", line_codes={"10", "20"}, preferred_year=emp_year
    )

    con = duckdb.connect()
    try:
        escaped = str(gpath).replace("'", "''")
        geo_df = con.execute(f"SELECT * FROM '{escaped}'").df()
    finally:
        con.close()
    geo_lookup: dict[str, dict[str, Any]] = {
        str(r["fips"]).zfill(5): {
            "lat": float(r["lat"]),
            "lon": float(r["lon"]),
            "land_area_sqmi": float(r["land_area_sqmi"]),
        }
        for _, r in geo_df.iterrows()
    }

    # Resolve area-weighted centroids & summed land area for the 24 BEA combined areas
    for comb_fips, members in _BEA_COMBINED_COUNTY_CONSTITUENTS.items():
        present = [geo_lookup[m] for m in members if m in geo_lookup]
        if present:
            total_area = sum(p["land_area_sqmi"] for p in present)
            if total_area > 0:
                lat = sum(p["lat"] * p["land_area_sqmi"] for p in present) / total_area
                lon = sum(p["lon"] * p["land_area_sqmi"] for p in present) / total_area
            else:
                lat = float(np.mean([p["lat"] for p in present]))
                lon = float(np.mean([p["lon"] for p in present]))
            geo_lookup[comb_fips] = {
                "lat": float(lat),
                "lon": float(lon),
                "land_area_sqmi": float(total_area),
            }

    # Determine states that have a full SAM build on disk (all 5 core parquets)
    built_states: set[str] = set()
    for st_abbr in list_built_states():
        sp = state_artifact_paths(st_abbr)
        if all(
            sp[k].exists() for k in ("industry", "gdp_by_sector", "macro", "commuting", "households")
        ):
            built_states.add(st_abbr)

    # Precompute statewide 2025 earnings sum & 2022 employment for fallback (e.g. CT planning regions)
    state_earn_totals: dict[str, float] = {}
    for fips, iv in inc_vals.items():
        if fips.endswith("000"):
            continue
        e = iv.get("35", float("nan"))
        if np.isfinite(e) and e > 0:
            st_f = fips[:2]
            state_earn_totals[st_f] = state_earn_totals.get(st_f, 0.0) + float(e)

    rows: list[dict[str, Any]] = []
    for fips in sorted(inc_vals):
        if fips.endswith("000"):
            continue
        st_fips = fips[:2]
        if st_fips not in STATE_FIPS_TO_ABBR:
            continue

        iv = inc_vals[fips]
        gv = gdp_vals.get(fips, {})
        gdp_k = gv.get("1", float("nan"))
        pi_k = iv.get("10", float("nan"))
        pop = iv.get("20", float("nan"))
        earn_k = iv.get("35", float("nan"))
        soc_ins_k = iv.get("36", float("nan"))

        # Exclude retired historical FIPS (4 AK legacy areas, 8 legacy CT counties) with (NA) in 2025
        if not (
            np.isfinite(gdp_k)
            and np.isfinite(pi_k)
            and np.isfinite(pop)
            and np.isfinite(earn_k)
            and np.isfinite(soc_ins_k)
        ):
            continue

        geo = geo_lookup.get(fips)
        if geo is None:
            continue

        st_abbr = STATE_FIPS_TO_ABBR[st_fips]
        st_emp = emp_vals.get(f"{st_fips}000", {})
        st_tot_emp = st_emp.get("10", float("nan"))
        st_ws_emp = st_emp.get("20", float("nan"))
        st_prop_mult = (
            float(st_tot_emp) / max(float(st_ws_emp), 1.0)
            if np.isfinite(st_tot_emp) and np.isfinite(st_ws_emp) and st_ws_emp > 0
            else 1.25
        )

        ev = emp_vals.get(fips, {})
        tot_emp = ev.get("10", float("nan"))
        ws_emp = ev.get("20", float("nan"))
        if np.isfinite(tot_emp) and np.isfinite(ws_emp) and ws_emp > 0:
            emp_2022 = float(tot_emp)
            prop_mult = float(tot_emp) / float(ws_emp)
        else:
            # CT 2022 planning regions: allocate statewide CAEMP25N by 2025 earnings share
            st_earn_tot = max(state_earn_totals.get(st_fips, 1.0), 1.0)
            emp_2022 = (
                float(st_tot_emp) * max(float(earn_k), 0.0) / st_earn_tot
                if np.isfinite(st_tot_emp)
                else 0.0
            )
            prop_mult = st_prop_mult

        rows.append(
            {
                "fips": fips,
                "state_abbr": st_abbr,
                "name": inc_names.get(fips) or gdp_names.get(fips) or fips,
                "gdp_2025_k": float(gdp_k),
                "personal_income_2025_k": float(pi_k),
                "population_2025": float(pop),
                "earnings_place_of_work_2025_k": float(earn_k),
                "effective_social_ins_rate": float(soc_ins_k) / max(float(earn_k), 1.0),
                "total_emp_2022": float(emp_2022),
                "proprietor_emp_multiplier": float(prop_mult),
                "lat": float(geo["lat"]),
                "lon": float(geo["lon"]),
                "land_area_sqmi": float(geo["land_area_sqmi"]),
                "has_full_sam_build": st_abbr in built_states,
            }
        )

    master_df = pd.DataFrame(rows).sort_values("fips").reset_index(drop=True)
    if out_path is not None:
        _write_parquet(master_df, out_path)
    return master_df


def fetch_and_build_state(
    state_abbr: str,
    qcew_counties: list[str] | None = None,
    year_qcew: int = 2025,
    year_cbp: int = 2023,
    year_acs: int = 2024,
    year_lodes: int = 2024,
    top_n_qcew: int = 5,
    force: bool = False,
    timeout: float = 120.0,
) -> dict[str, Any]:
    """Fetch federal datasets & run EFSY LP unsuppression + BEA reconciliation for ANY US state.

    Steps:
      1. Ensure Census Gazetteer & BEA national Regional ZIPs exist locally.
      2. Extract state BEA ``CAGDP2``, ``CAINC5N``, ``CAEMP25N`` via ``fetch_state_bea_regional``.
      3. Fetch Census CBP (county + state), ACS 5-Year households, and LODES8 OD
         (with graceful 2024 -> 2023 -> 2022 fallback).
      4. Fetch BLS QCEW for statewide ``{state_fips}000`` plus either requested
         ``qcew_counties`` or the top ``top_n_qcew`` largest counties by BEA GDP.
      5. Run HiGHS EFSY LP unsuppression + BEA proprietor scaling + BEA
         ``CAINC5N`` labor income reconciliation + ``CAGDP2`` sector GDP recovery.
      6. Persist ``data/processed/county_*_{st}_{year}.parquet`` and register in
         ``data/processed/state_registry.json``.
    """
    abbr = normalize_state_abbr(state_abbr)
    st = abbr.lower()
    st_fips = ABBR_TO_STATE_FIPS[abbr]
    st_area_fips = f"{st_fips}000"

    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    raw_state_dir = RAW_DIR / st
    raw_state_dir.mkdir(parents=True, exist_ok=True)

    # 1. Ensure Gazetteer + national BEA Regional ZIPs
    ensure_counties_gazetteer(build_parquet=True, force=False, timeout=timeout)
    ensure_bea_regional_zips(force=False, timeout=timeout)

    # 2. Extract state BEA Regional Accounts
    bea_tables = fetch_state_bea_regional(state_abbr=abbr)
    bea_year = _latest_bea_year_col(bea_tables["cagdp2"], preferred=year_qcew)
    bea_emp_year = _latest_bea_year_col(bea_tables["caemp25n"], preferred=2022)

    # 3-5. Fetch Census CBP (county + state), ACS 5-Year, LODES8 OD, and BLS QCEW in parallel
    cbp_county_path = raw_state_dir / f"cbp_{year_cbp}_{st}.json"
    cbp_state_path = raw_state_dir / f"cbp_{year_cbp}_{st}_state.json"
    acs_path = raw_state_dir / f"acs5_{year_acs}_{st}.json"

    if qcew_counties is not None:
        target_qcew_counties = [str(c).strip().zfill(5) for c in qcew_counties if str(c).strip()]
    else:
        target_qcew_counties = _select_top_gdp_counties(
            bea_tables["cagdp2"], year=bea_year, top_n=top_n_qcew
        )

    def _fetch_qcew_state() -> tuple[Path, int]:
        for q_yr in (year_qcew, year_qcew - 1):
            try:
                p = download_qcew_county(
                    fips=st_area_fips,
                    year=q_yr,
                    dest_dir=raw_state_dir,
                    timeout=timeout,
                )
                return p, q_yr
            except httpx.HTTPError:
                continue
        raise RuntimeError(
            f"Unable to download BLS QCEW statewide CSV for {abbr} ({st_area_fips}) "
            f"for years {year_qcew} or {year_qcew - 1}."
        )

    with ThreadPoolExecutor(max_workers=6) as dl_pool:
        fut_cbp_c = dl_pool.submit(
            _download_file,
            cbp_county_url(st_fips, year=year_cbp),
            cbp_county_path,
            timeout,
            force,
            100,
        )
        fut_cbp_s = dl_pool.submit(
            _download_file,
            cbp_state_url(st_fips, year=year_cbp),
            cbp_state_path,
            timeout,
            force,
            100,
        )
        fut_acs = dl_pool.submit(
            _download_file,
            acs5_county_url(st_fips, year=year_acs),
            acs_path,
            timeout,
            force,
            100,
        )
        fut_lodes = dl_pool.submit(
            _download_lodes8_with_fallback,
            abbr,
            raw_state_dir,
            year_lodes,
            force,
            timeout,
        )
        fut_qcew_st = dl_pool.submit(_fetch_qcew_state)

        fut_cbp_c.result()
        fut_cbp_s.result()
        fut_acs.result()
        od_files, resolved_lodes_year = fut_lodes.result()
        qcew_state_path, resolved_qcew_year = fut_qcew_st.result()

    qcew_county_files: dict[str, Path] = {}
    # Include any already-cached county QCEW CSVs for this state & year
    for existing_p in sorted(raw_state_dir.glob(f"qcew_{resolved_qcew_year}_{st_fips}*.csv")):
        code = existing_p.stem.split("_")[-1]
        if code != st_area_fips and len(code) == 5 and existing_p.stat().st_size > 200:
            qcew_county_files[code] = existing_p

    pending_qcew = [
        cfips
        for cfips in target_qcew_counties
        if cfips != st_area_fips and cfips.startswith(st_fips) and cfips not in qcew_county_files
    ]
    if pending_qcew:

        def _fetch_one_qcew(cfips: str) -> tuple[str, Path | None]:
            try:
                p = download_qcew_county(
                    fips=cfips,
                    year=resolved_qcew_year,
                    dest_dir=raw_state_dir,
                    timeout=timeout,
                )
                return cfips, p
            except httpx.HTTPError:
                return cfips, None

        with ThreadPoolExecutor(max_workers=min(6, len(pending_qcew))) as q_pool:
            for cfips, q_path in q_pool.map(_fetch_one_qcew, pending_qcew):
                if q_path is not None:
                    qcew_county_files[cfips] = q_path

    paths = state_artifact_paths(
        state_abbr=abbr,
        year=bea_year,
        lodes_year=resolved_lodes_year or year_lodes,
        acs_year=year_acs,
    )

    # 6. Run county ingestion & reconciliation pipeline
    if od_files:
        od_df, lodes_ret_df = ingest_lodes8_commuting(
            od_files=od_files,
            out_path=paths["commuting"],
        )
    else:
        od_df = pd.DataFrame(
            columns=[
                "work_fips",
                "home_fips",
                "jobs_total",
                "jobs_low_wage",
                "jobs_mid_wage",
                "jobs_high_wage",
                "jobs_goods",
                "jobs_trade",
                "jobs_services",
            ]
        )
        lodes_ret_df = pd.DataFrame()
        _write_parquet(od_df, paths["commuting"])

    hh_df = ingest_acs_households(acs_json=acs_path, out_path=paths["households"])

    macro_df = build_county_macro_table(
        bea_tables=bea_tables,
        lodes_retention_df=lodes_ret_df,
        year=bea_year,
        emp_year=bea_emp_year,
        out_path=None,
    )
    # Guard against tiny rural counties absent from LODES8 OD so macro_df has 0 NaNs
    for ret_col in ("lodes_commute_retention_rate", "lodes_jobs_retention_rate"):
        if macro_df[ret_col].isna().any():
            non_null = macro_df.loc[~macro_df["fips"].str.endswith("000"), ret_col].dropna()
            fallback_ret = float(non_null.median()) if not non_null.empty else 0.50
            macro_df[ret_col] = macro_df[ret_col].fillna(fallback_ret)
    macro_df["lodes_total_workplace_jobs"] = macro_df["lodes_total_workplace_jobs"].fillna(0.0)
    _write_parquet(macro_df, paths["macro"])
    macro_by_fips = macro_df.set_index("fips")

    cainc_cur = _extract_cainc5n_county_lookup(bea_tables["cainc5n"], year=bea_year)
    cainc_cbp_yr = _extract_cainc5n_county_lookup(
        bea_tables["cainc5n"],
        year=_latest_bea_year_col(bea_tables["cainc5n"], preferred=year_cbp),
    )
    caemp_ref = _extract_caemp25n_county_lookup(bea_tables["caemp25n"], year=bea_emp_year)

    cbp_state_county_df = _load_cbp_json(cbp_county_path)
    cbp_state_df = _load_cbp_json(cbp_state_path)
    qcew_state_df = pd.read_csv(qcew_state_path, dtype=str)

    # Statewide average pay lookup from QCEW state file
    state_avg_pay: dict[str, float] = {}
    q_st_priv = qcew_state_df[
        (qcew_state_df["own_code"] == "5")
        & (qcew_state_df["disclosure_code"].fillna("") != "N")
    ]
    for _, r in q_st_priv.iterrows():
        code = str(r["industry_code"]).strip()
        pay = float(pd.to_numeric(r["avg_annual_pay"], errors="coerce") or 0.0)
        if pay > 0:
            state_avg_pay["00" if code == "10" else code] = pay

    q_st_tot = q_st_priv[q_st_priv["agglvl_code"].isin(["51", "71"])]
    st_qcew_avg_pay = (
        float(pd.to_numeric(q_st_tot["avg_annual_pay"].iloc[0], errors="coerce"))
        if not q_st_tot.empty
        else 66_000.0
    )
    naics_col = "NAICS2017" if "NAICS2017" in cbp_state_df.columns else "NAICS2012"
    cbp_st_00 = cbp_state_df[
        (cbp_state_df[naics_col] == "00") & (cbp_state_df["EMPSZES"] == "001")
    ]
    if not cbp_st_00.empty:
        st_cbp_emp = float(cbp_st_00["EMP"].iloc[0])
        st_cbp_pay = float(cbp_st_00["PAYANN"].iloc[0]) * 1000.0 / max(st_cbp_emp, 1.0)
    else:
        st_cbp_pay = 60_000.0
    st_pay_growth = float(np.clip(st_qcew_avg_pay / max(st_cbp_pay, 1.0), 1.0, 1.25))

    state_unsup = unsuppress_county_qcew_cbp(
        qcew_county_df=qcew_state_df,
        cbp_county_df=cbp_state_df,
        fips=st_area_fips,
        state_qcew_df=qcew_state_df,
    )

    county_fips_list = sorted(f for f in macro_by_fips.index if not f.endswith("000"))
    diagnostics_by_fips: dict[str, CountyUnsuppressDiagnostics] = {
        st_area_fips: state_unsup.diagnostics
    }
    cbp_grouped = {str(f): grp for f, grp in cbp_state_county_df.groupby("fips", sort=False)}

    def _solve_one_county(fips: str) -> tuple[str, CountyUnsuppressDiagnostics, pd.DataFrame]:
        cbp_c = cbp_grouped.get(fips, pd.DataFrame())
        inc_cur = cainc_cur.get(fips, {})
        inc_cbp = cainc_cbp_yr.get(fips, {})
        emp_ref = caemp_ref.get(fips, {})
        m_row = macro_by_fips.loc[fips]

        if fips in qcew_county_files:
            q_df = pd.read_csv(qcew_county_files[fips], dtype=str)
            res = unsuppress_county_qcew_cbp(
                qcew_county_df=q_df,
                cbp_county_df=cbp_c,
                fips=fips,
                state_qcew_df=qcew_state_df,
            )
            diag = res.diagnostics
            cdf = res.cells.copy()

            mil_emp = float(emp_ref.get("2002", 0.0))
            mil_earn_usd = max(0.0, float(inc_cur.get("2002", 0.0))) * 1000.0
            if np.isfinite(mil_emp) and mil_emp > 0:
                mil_row = pd.DataFrame(
                    [
                        {
                            "fips": fips,
                            "naics": "920002",
                            "naics2": "92",
                            "own_code": "1",
                            "estab": 1,
                            "emp_lb": mil_emp,
                            "emp_ub": mil_emp,
                            "employment": mil_emp,
                            "wages_usd": mil_earn_usd * 0.72,
                            "source": "bea_gov",
                            "was_suppressed": False,
                        }
                    ]
                )
                cdf = mil_row if cdf.empty else pd.concat([cdf, mil_row], ignore_index=True)
        else:
            res = unsuppress_cbp_county(
                cbp_county_df=cbp_c,
                fips=fips,
                state_avg_pay=state_avg_pay,
            )
            diag = res.diagnostics
            cdf = res.cells.copy()
            cdf["own_code"] = "5"

            priv_cur = float(inc_cur.get("90", 0.0))
            priv_cbp = float(inc_cbp.get("90", 0.0))
            if (
                np.isfinite(priv_cur)
                and np.isfinite(priv_cbp)
                and priv_cbp > 0
                and priv_cur > 0
            ):
                earn_growth = float(np.clip(priv_cur / priv_cbp, 0.75, 1.60))
            else:
                earn_growth = 1.10
            emp_growth = float(np.clip(earn_growth / st_pay_growth, 0.85, 1.30))
            cdf["employment"] = cdf["employment"] * emp_growth
            cdf["wages_usd"] = cdf["wages_usd"] * earn_growth

            gov_specs = [
                ("920001", "1", "2001"),
                ("920002", "1", "2002"),
                ("920011", "2", "2011"),
                ("920012", "3", "2012"),
            ]
            extra_rows: list[dict[str, Any]] = []
            for g_naics, g_own, g_lc in gov_specs:
                g_emp = float(emp_ref.get(g_lc, 0.0))
                g_earn = float(inc_cur.get(g_lc, 0.0))
                if not np.isfinite(g_emp):
                    g_emp = 0.0
                if not np.isfinite(g_earn):
                    g_earn = 0.0
                if g_emp > 0 or g_earn > 0:
                    extra_rows.append(
                        {
                            "fips": fips,
                            "naics": g_naics,
                            "naics2": "92",
                            "own_code": g_own,
                            "estab": 1,
                            "emp_lb": g_emp,
                            "emp_ub": g_emp,
                            "employment": max(0.0, g_emp),
                            "wages_usd": max(0.0, g_earn * 1000.0 * 0.78),
                            "source": "bea_gov",
                            "was_suppressed": False,
                        }
                    )

            farm_emp = float(emp_ref.get("70", 0.0))
            farm_earn = float(inc_cur.get("81", 0.0))
            if np.isfinite(farm_emp) and farm_emp > 0:
                farm_wages = max(
                    0.0, (farm_earn if np.isfinite(farm_earn) else 0.0) * 1000.0 * 0.50
                )
                extra_rows.append(
                    {
                        "fips": fips,
                        "naics": "111000",
                        "naics2": "11",
                        "own_code": "5",
                        "estab": 1,
                        "emp_lb": farm_emp,
                        "emp_ub": farm_emp,
                        "employment": farm_emp,
                        "wages_usd": farm_wages,
                        "source": "cbp_lp_unsuppressed",
                        "was_suppressed": True,
                    }
                )

            if extra_rows:
                extra_df = pd.DataFrame(extra_rows)
                cdf = extra_df if cdf.empty else pd.concat([cdf, extra_df], ignore_index=True)

        cdf = _apply_proprietor_scaling(cdf, m_row)
        cdf = _reconcile_county_labor_income(cdf, inc_cur)
        cdf = _collapse_unique_naics(cdf)
        return fips, diag, cdf

    all_county_frames: list[pd.DataFrame] = []
    if len(county_fips_list) > 1:
        max_workers = min(8, os.cpu_count() or 4, len(county_fips_list))
        with ThreadPoolExecutor(max_workers=max_workers) as lp_pool:
            for fips, diag, cdf in lp_pool.map(_solve_one_county, county_fips_list):
                diagnostics_by_fips[fips] = diag
                if not cdf.empty:
                    all_county_frames.append(cdf)
    else:
        for fips in county_fips_list:
            _, diag, cdf = _solve_one_county(fips)
            diagnostics_by_fips[fips] = diag
            if not cdf.empty:
                all_county_frames.append(cdf)

    industry_df = (
        pd.concat(all_county_frames, ignore_index=True)
        if all_county_frames
        else pd.DataFrame(
            columns=[
                "fips",
                "naics",
                "naics2",
                "employment",
                "wage_salary_emp",
                "wages_usd",
                "labor_income_usd",
                "estab",
                "source",
                "was_suppressed",
            ]
        )
    )
    for col in ("employment", "wage_salary_emp", "wages_usd", "labor_income_usd"):
        industry_df[col] = industry_df[col].fillna(0.0).clip(lower=0.0) + 0.0

    _write_parquet(industry_df, paths["industry"])

    gdp_sector_df = build_county_gdp_by_sector(
        cagdp2_df=bea_tables["cagdp2"],
        county_industry_df=industry_df,
        year=bea_year,
        out_path=paths["gdp_by_sector"],
    )

    # Spotlight summary for top-5 counties + statewide
    spotlight_list = _select_top_gdp_counties(bea_tables["cagdp2"], year=bea_year, top_n=5)
    for cfips in sorted(qcew_county_files):
        if cfips not in spotlight_list:
            spotlight_list.append(cfips)
    if st_area_fips in macro_by_fips.index:
        spotlight_list.append(st_area_fips)

    spotlight: dict[str, Any] = {}
    for fips in spotlight_list:
        if fips not in diagnostics_by_fips or fips not in macro_by_fips.index:
            continue
        diag = diagnostics_by_fips[fips]
        m = macro_by_fips.loc[fips]
        if fips == st_area_fips:
            ind_emp = float(industry_df["employment"].sum())
            ind_li = float(industry_df["labor_income_usd"].sum())
            ind_wages = float(industry_df["wages_usd"].sum())
        else:
            sub_ind = industry_df[industry_df["fips"] == fips]
            ind_emp = float(sub_ind["employment"].sum())
            ind_li = float(sub_ind["labor_income_usd"].sum())
            ind_wages = float(sub_ind["wages_usd"].sum())
        bea_earn_usd = float(m["earnings_place_of_work_2025_k"]) * 1000.0
        ret_comm = m["lodes_commute_retention_rate"]
        ret_jobs = m["lodes_jobs_retention_rate"]
        spotlight[fips] = {
            "name": str(m["name"]),
            "gdp_2025_usd": float(m["gdp_2025_k"]) * 1000.0,
            "personal_income_2025_usd": float(m["personal_income_2025_k"]) * 1000.0,
            "population_2025": float(m["population_2025"]),
            "bea_earnings_place_of_work_2025_usd": bea_earn_usd,
            "reconciled_employment_2025": ind_emp,
            "reconciled_wages_2025_usd": ind_wages,
            "reconciled_labor_income_2025_usd": ind_li,
            "labor_income_vs_bea_pct": 100.0 * ind_li / max(bea_earn_usd, 1.0),
            "proprietor_emp_multiplier": float(m["proprietor_emp_multiplier"]),
            "effective_social_ins_rate": float(m["effective_social_ins_rate"]),
            "lodes_commute_retention_rate": float(ret_comm) if pd.notna(ret_comm) else None,
            "lodes_jobs_retention_rate": float(ret_jobs) if pd.notna(ret_jobs) else None,
            "unsuppression": diag.to_dict(),
        }

    qcew_diags = [
        d
        for f, d in diagnostics_by_fips.items()
        if f != st_area_fips and d.mode == "qcew_2025_cbp_lp"
    ]
    cbp_diags = [
        d for f, d in diagnostics_by_fips.items() if f != st_area_fips and d.mode == "cbp_lp"
    ]

    report: dict[str, Any] = {
        "state": abbr,
        "state_fips": st_fips,
        "state_name": STATE_ABBR_TO_NAME[abbr],
        "year": bea_year,
        "data_vintages": {
            "bea_regional_gdp": f"BEA CAGDP2 {bea_year}",
            "bea_regional_income": f"BEA CAINC5N {bea_year}",
            "bea_regional_employment": f"BEA CAEMP25N {bea_emp_year}",
            "bls_qcew": f"BLS QCEW {resolved_qcew_year} Annual",
            "census_cbp": f"Census CBP {year_cbp}",
            "census_lodes": (
                f"Census LEHD LODES8 {resolved_lodes_year} OD"
                if resolved_lodes_year is not None
                else "Unavailable"
            ),
            "census_acs": f"Census ACS 5-Year {year_acs}",
            "census_gazetteer": "Census 2024 National Counties Gazetteer",
        },
        "summary": {
            "n_counties": len(county_fips_list),
            "n_qcew_fused_counties": len(qcew_diags),
            "n_cbp_lp_counties": len(cbp_diags),
            "n_industry_rows": len(industry_df),
            "n_commuting_od_pairs": len(od_df),
            "n_households_counties": len(hh_df),
            "n_gdp_sector_rows": len(gdp_sector_df),
            "mean_qcew_emp_reconciliation_pct": (
                float(np.mean([d.emp_reconciliation_pct for d in qcew_diags]))
                if qcew_diags
                else 100.0
            ),
            "mean_cbp_emp_reconciliation_pct": (
                float(np.mean([d.emp_reconciliation_pct for d in cbp_diags]))
                if cbp_diags
                else 100.0
            ),
            "total_bounds_violations": int(
                sum(d.bounds_violations for d in diagnostics_by_fips.values())
            ),
        },
        "artifacts": {k: str(v) for k, v in paths.items()},
        "spotlight": spotlight,
        "all_qcew_counties": {d.fips: d.to_dict() for d in qcew_diags},
    }

    paths["report"].write_text(json.dumps(report, indent=2), encoding="utf-8")
    _update_state_registry(abbr, st_fips, report, paths)
    return report
