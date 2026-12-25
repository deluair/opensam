"""County Data Ingest, LODES8 Commuting, ACS Households & BEA Regional Reconciliation.

Builds all canonical county-level processed artifacts for OpenSAM from 100%
primary public federal datasets (Census Gazetteer, LEHD LODES8, ACS 5-Year,
Census CBP, BLS QCEW, and BEA Regional Accounts CAGDP2 / CAINC5N / CAEMP25N).

Run as a module:
    uv run python -m opensam.ingest.county_data
"""

from __future__ import annotations

import csv
import io
import json
import zipfile
from pathlib import Path
from typing import Any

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
from opensam.schemas import (
    COUNTY_COMMUTING_PARQUET,
    COUNTY_GEO_PARQUET,
    COUNTY_HOUSEHOLDS_PARQUET,
    COUNTY_INDUSTRY_PARQUET,
    COUNTY_MACRO_PARQUET,
    COUNTY_UNSUPPRESS_REPORT_JSON,
    PROCESSED_DIR,
    RAW_DIR,
)

COUNTY_GDP_BY_SECTOR_PARQUET = PROCESSED_DIR / "county_gdp_by_sector_nc_2025.parquet"

# BEA CAGDP2 20 mutually exclusive 2-digit sectors summing to LineCode 1 (All industry total).
CAGDP2_SECTOR_MAP: dict[str, tuple[str, str]] = {
    "3": ("11", "Agriculture, forestry, fishing and hunting"),
    "6": ("21", "Mining, quarrying, and oil and gas extraction"),
    "10": ("22", "Utilities"),
    "11": ("23", "Construction"),
    "12": ("31-33", "Manufacturing"),
    "34": ("42", "Wholesale trade"),
    "35": ("44-45", "Retail trade"),
    "36": ("48-49", "Transportation and warehousing"),
    "45": ("51", "Information"),
    "51": ("52", "Finance and insurance"),
    "56": ("53", "Real estate and rental and leasing"),
    "60": ("54", "Professional, scientific, and technical services"),
    "64": ("55", "Management of companies and enterprises"),
    "65": ("56", "Administrative and support and waste management"),
    "69": ("61", "Educational services"),
    "70": ("62", "Health care and social assistance"),
    "76": ("71", "Arts, entertainment, and recreation"),
    "79": ("72", "Accommodation and food services"),
    "82": ("81", "Other services (except government)"),
    "83": ("92", "Government and government enterprises"),
}

# BEA CAGDP2 intermediate parent aggregates used to recover suppressed (D) 2-digit lines.
CAGDP2_PARENT_GROUPS: list[tuple[str, tuple[str, ...]]] = [
    ("50", ("52", "53")),
    ("59", ("54", "55", "56")),
    ("68", ("61", "62")),
    ("75", ("71", "72")),
    ("87", ("11", "21")),
    ("88", ("42", "44-45")),
    ("89", ("22", "48-49")),
    ("90", ("31-33", "51")),
    ("91", ("11", "21", "23", "31-33")),
    ("2", ("11", "21", "22", "23", "31-33", "42", "44-45", "48-49", "51", "52", "53", "54", "55", "56", "61", "62", "71", "72", "81")),
]

# BEA CAINC5N LineCode -> 2-digit NAICS mapping for sector earnings reconciliation.
CAINC5N_SECTOR_MAP: dict[str, str] = {
    "81": "11",  # Farm earnings (combined with 100 below)
    "100": "11",  # Forestry, fishing, related
    "200": "21",
    "300": "22",
    "400": "23",
    "500": "31-33",
    "600": "42",
    "700": "44-45",
    "800": "48-49",
    "900": "51",
    "1000": "52",
    "1100": "53",
    "1200": "54",
    "1300": "55",
    "1400": "56",
    "1500": "61",
    "1600": "62",
    "1700": "71",
    "1800": "72",
    "1900": "81",
    "2000": "92",
}

# ACS B19001 fine brackets (lower, upper) for median income interpolation.
_ACS_B19001_BRACKETS: list[tuple[str, float, float]] = [
    ("B19001_002E", 0.0, 10_000.0),
    ("B19001_003E", 10_000.0, 15_000.0),
    ("B19001_004E", 15_000.0, 20_000.0),
    ("B19001_005E", 20_000.0, 25_000.0),
    ("B19001_006E", 25_000.0, 30_000.0),
    ("B19001_007E", 30_000.0, 35_000.0),
    ("B19001_008E", 35_000.0, 40_000.0),
    ("B19001_009E", 40_000.0, 45_000.0),
    ("B19001_010E", 45_000.0, 50_000.0),
    ("B19001_011E", 50_000.0, 60_000.0),
    ("B19001_012E", 60_000.0, 75_000.0),
    ("B19001_013E", 75_000.0, 100_000.0),
    ("B19001_014E", 100_000.0, 125_000.0),
    ("B19001_015E", 125_000.0, 150_000.0),
    ("B19001_016E", 150_000.0, 200_000.0),
    ("B19001_017E", 200_000.0, 350_000.0),
]


def _write_parquet(df: pd.DataFrame, out_path: Path) -> None:
    """Write a DataFrame to Parquet via DuckDB (no pyarrow dependency required)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    try:
        con.register("_out_df", df)
        escaped = str(out_path).replace("'", "''")
        con.execute(f"COPY _out_df TO '{escaped}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    finally:
        con.close()


def _parse_bea_float(val: str | None) -> float:
    """Parse a BEA CSV cell into float, returning NaN for (D), (NA), (L), etc."""
    if val is None:
        return float("nan")
    s = val.strip().replace(",", "")
    if not s or s.startswith("("):
        return float("nan")
    try:
        return float(s)
    except ValueError:
        return float("nan")


def download_qcew_county(
    fips: str,
    year: int = 2025,
    dest_dir: Path | None = None,
    timeout: float = 30.0,
) -> Path:
    """Download annual BLS QCEW CSV for any US county (or state ending in 000).

    Uses the official BLS QCEW Open Data CSV API:
        https://data.bls.gov/cew/data/api/{year}/a/area/{fips}.csv
    """
    code = str(fips).strip().zfill(5)
    out_dir = dest_dir or (RAW_DIR / "qcew_cache")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"qcew_{year}_{code}.csv"
    if out_path.exists() and out_path.stat().st_size > 200:
        return out_path

    url = f"https://data.bls.gov/cew/data/api/{year}/a/area/{code}.csv"
    with httpx.Client(
        timeout=timeout,
        follow_redirects=True,
        headers={"User-Agent": f"OpenSAM/{__version__} (public-federal-data-client)"},
    ) as client:
        resp = client.get(url)
        resp.raise_for_status()
        out_path.write_bytes(resp.content)
    return out_path


def ingest_us_counties_geo(
    gaz_zip: Path | None = None,
    out_path: Path | None = COUNTY_GEO_PARQUET,
) -> pd.DataFrame:
    """Parse all 3,222 US counties from Census 2024 National Counties Gazetteer."""
    zpath = gaz_zip or (RAW_DIR / "geo" / "counties_gazetteer.zip")
    rows: list[dict[str, Any]] = []
    with zipfile.ZipFile(zpath) as zf:
        txt_name = next(n for n in zf.namelist() if n.endswith(".txt"))
        with zf.open(txt_name) as fh:
            text = io.TextIOWrapper(fh, encoding="latin1")
            reader = csv.reader(text, delimiter="\t")
            raw_hdr = next(reader)
            hdr = [h.strip() for h in raw_hdr]
            idx = {h: i for i, h in enumerate(hdr)}
            for parts in reader:
                if len(parts) < len(hdr):
                    continue
                fips = parts[idx["GEOID"]].strip().zfill(5)
                rows.append(
                    {
                        "fips": fips,
                        "state_abbr": parts[idx["USPS"]].strip(),
                        "name": parts[idx["NAME"]].strip(),
                        "land_area_sqmi": float(parts[idx["ALAND_SQMI"]].strip()),
                        "lat": float(parts[idx["INTPTLAT"]].strip()),
                        "lon": float(parts[idx["INTPTLONG"]].strip()),
                    }
                )

    df = pd.DataFrame(rows).sort_values("fips").reset_index(drop=True)
    if out_path is not None:
        _write_parquet(df, out_path)
    return df


def ingest_lodes8_commuting(
    od_files: list[Path] | None = None,
    out_path: Path | None = COUNTY_COMMUTING_PARQUET,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Aggregate block-level LODES8 OD files to county-to-county flows via DuckDB.

    Returns:
        (od_df, retention_df):
            - od_df: (`work_fips`, `home_fips`, `jobs_total`, `jobs_low_wage`,
              `jobs_mid_wage`, `jobs_high_wage`, `jobs_goods`, `jobs_trade`,
              `jobs_services`)
            - retention_df: per `work_fips` retention summary with exact job-count
              retention and earnings-weighted retention (SE01=1.0, SE02=2.2, SE03=5.5).
    """
    files = od_files or [
        RAW_DIR / "nc" / "nc_od_main_JT00_2024.csv.gz",
        RAW_DIR / "nc" / "nc_od_aux_JT00_2024.csv.gz",
    ]
    file_list_sql = ", ".join(f"'{p!s}'" for p in files)

    con = duckdb.connect()
    try:
        od_sql = f"""
        WITH raw_od AS (
            SELECT
                substr(lpad(CAST(w_geocode AS VARCHAR), 15, '0'), 1, 5) AS work_fips,
                substr(lpad(CAST(h_geocode AS VARCHAR), 15, '0'), 1, 5) AS home_fips,
                CAST(S000 AS BIGINT) AS S000,
                CAST(SE01 AS BIGINT) AS SE01,
                CAST(SE02 AS BIGINT) AS SE02,
                CAST(SE03 AS BIGINT) AS SE03,
                CAST(SI01 AS BIGINT) AS SI01,
                CAST(SI02 AS BIGINT) AS SI02,
                CAST(SI03 AS BIGINT) AS SI03
            FROM read_csv_auto(
                [{file_list_sql}],
                types={{'w_geocode': 'VARCHAR', 'h_geocode': 'VARCHAR'}}
            )
        )
        SELECT
            work_fips,
            home_fips,
            SUM(S000)::BIGINT AS jobs_total,
            SUM(SE01)::BIGINT AS jobs_low_wage,
            SUM(SE02)::BIGINT AS jobs_mid_wage,
            SUM(SE03)::BIGINT AS jobs_high_wage,
            SUM(SI01)::BIGINT AS jobs_goods,
            SUM(SI02)::BIGINT AS jobs_trade,
            SUM(SI03)::BIGINT AS jobs_services
        FROM raw_od
        GROUP BY work_fips, home_fips
        ORDER BY work_fips, jobs_total DESC
        """
        od_df = con.execute(od_sql).df()
    finally:
        con.close()

    # Exact county-level commuting retention rates (job-count & earnings-weighted)
    od_calc = od_df.copy()
    od_calc["earnings_wt"] = (
        1.0 * od_calc["jobs_low_wage"]
        + 2.2 * od_calc["jobs_mid_wage"]
        + 5.5 * od_calc["jobs_high_wage"]
    )
    od_calc["is_resident"] = od_calc["home_fips"] == od_calc["work_fips"]
    od_calc["res_jobs"] = np.where(od_calc["is_resident"], od_calc["jobs_total"], 0)
    od_calc["res_earn_wt"] = np.where(od_calc["is_resident"], od_calc["earnings_wt"], 0.0)

    ret_df = (
        od_calc.groupby("work_fips", as_index=False)
        .agg(
            lodes_total_workplace_jobs=("jobs_total", "sum"),
            lodes_resident_jobs=("res_jobs", "sum"),
            _total_earn_wt=("earnings_wt", "sum"),
            _res_earn_wt=("res_earn_wt", "sum"),
        )
        .rename(columns={"work_fips": "fips"})
    )
    ret_df["lodes_jobs_retention_rate"] = (
        ret_df["lodes_resident_jobs"] / ret_df["lodes_total_workplace_jobs"].clip(lower=1)
    )
    ret_df["lodes_commute_retention_rate"] = (
        ret_df["_res_earn_wt"] / ret_df["_total_earn_wt"].clip(lower=1e-9)
    )
    ret_df = ret_df.drop(columns=["_total_earn_wt", "_res_earn_wt"])

    # Also add statewide row (e.g. '37000') measuring in-state resident worker retention
    if not od_calc.empty:
        state_prefix = str(od_calc["work_fips"].iloc[0])[:2]
        in_state = od_calc["home_fips"].str.startswith(state_prefix)
        st_jobs = float(od_calc["jobs_total"].sum())
        st_res_jobs = float(od_calc.loc[in_state, "jobs_total"].sum())
        st_ew = float(od_calc["earnings_wt"].sum())
        st_res_ew = float(od_calc.loc[in_state, "earnings_wt"].sum())
        st_row = pd.DataFrame(
            [
                {
                    "fips": f"{state_prefix}000",
                    "lodes_total_workplace_jobs": round(st_jobs),
                    "lodes_resident_jobs": round(st_res_jobs),
                    "lodes_jobs_retention_rate": st_res_jobs / max(st_jobs, 1.0),
                    "lodes_commute_retention_rate": st_res_ew / max(st_ew, 1e-9),
                }
            ]
        )
        ret_df = pd.concat([ret_df, st_row], ignore_index=True)

    if out_path is not None:
        _write_parquet(od_df, out_path)
    return od_df, ret_df


def _interpolate_acs_median(rec: dict[str, int], total_hh: int) -> float:
    """Linearly interpolate median household income from the 16 ACS B19001 brackets."""
    if total_hh <= 0:
        return 0.0
    half = 0.5 * total_hh
    cum = 0.0
    for col, lo, hi in _ACS_B19001_BRACKETS:
        cnt = float(rec.get(col, 0))
        if cum + cnt >= half and cnt > 0:
            frac = (half - cum) / cnt
            return float(lo + frac * (hi - lo))
        cum += cnt
    return 250_000.0


def ingest_acs_households(
    acs_json: Path | None = None,
    out_path: Path | None = COUNTY_HOUSEHOLDS_PARQUET,
) -> pd.DataFrame:
    """Parse ACS 5-Year 2024 county household income distribution (9 IMPLAN brackets)."""
    path = acs_json or (RAW_DIR / "nc" / "acs5_2024_nc.json")
    raw = json.loads(path.read_text(encoding="utf-8"))
    hdr = raw[0]
    rows: list[dict[str, Any]] = []

    for vals in raw[1:]:
        d = dict(zip(hdr, vals, strict=True))
        fips = f"{str(d['state']).zfill(2)}{str(d['county']).zfill(3)}"
        nums = {
            k: int(float(v)) if v not in (None, "", "null") else 0
            for k, v in d.items()
            if k.startswith("B")
        }
        tot_hh = nums["B19001_001E"]
        rows.append(
            {
                "fips": fips,
                "name": str(d["NAME"]).strip(),
                "population": nums["B01003_001E"],
                "agg_household_income": float(nums["B19025_001E"]),
                "total_households": tot_hh,
                "hh_lt_15k": nums["B19001_002E"] + nums["B19001_003E"],
                "hh_15k_30k": nums["B19001_004E"] + nums["B19001_005E"] + nums["B19001_006E"],
                "hh_30k_40k": nums["B19001_007E"] + nums["B19001_008E"],
                "hh_40k_50k": nums["B19001_009E"] + nums["B19001_010E"],
                "hh_50k_75k": nums["B19001_011E"] + nums["B19001_012E"],
                "hh_75k_100k": nums["B19001_013E"],
                "hh_100k_150k": nums["B19001_014E"] + nums["B19001_015E"],
                "hh_150k_200k": nums["B19001_016E"],
                "hh_200k_plus": nums["B19001_017E"],
                "median_income_approx": _interpolate_acs_median(nums, tot_hh),
            }
        )

    df = pd.DataFrame(rows).sort_values("fips").reset_index(drop=True)
    if out_path is not None:
        _write_parquet(df, out_path)
    return df


def _read_bea_state_csv(zip_path: Path, state_abbr: str) -> pd.DataFrame:
    """Read one state's CSV from a BEA Regional ZIP archive (e.g. CAGDP2, CAINC5N, CAEMP25N)."""
    abbr = state_abbr.upper().strip()
    token = f"_{abbr}_"
    with zipfile.ZipFile(zip_path) as zf:
        matches = [n for n in zf.namelist() if token in n and n.endswith(".csv")]
        if not matches:
            raise FileNotFoundError(f"State '{abbr}' not found inside {zip_path.name}")
        with zf.open(matches[0]) as fh:
            text = io.TextIOWrapper(fh, encoding="latin1")
            rows = []
            reader = csv.DictReader(text)
            for row in reader:
                geo = (row.get("GeoFIPS") or "").strip().strip('"').strip()
                if not geo or not geo.isdigit() or len(geo) != 5:
                    continue
                lc = (row.get("LineCode") or "").strip()
                if not lc:
                    continue
                row["GeoFIPS"] = geo
                row["LineCode"] = lc
                row["GeoName"] = (row.get("GeoName") or "").strip().strip('"').rstrip("*").strip()
                rows.append(row)
    return pd.DataFrame(rows)


def fetch_state_bea_regional(
    state_abbr: str = "NC",
    bea_dir: Path | None = None,
) -> dict[str, pd.DataFrame]:
    """Load BEA CAGDP2, CAINC5N, and CAEMP25N tables for any 2-letter US state."""
    bdir = bea_dir or (RAW_DIR / "bea_regional")
    return {
        "cagdp2": _read_bea_state_csv(bdir / "CAGDP2.zip", state_abbr),
        "cainc5n": _read_bea_state_csv(bdir / "CAINC5N.zip", state_abbr),
        "caemp25n": _read_bea_state_csv(bdir / "CAEMP25N.zip", state_abbr),
    }


def build_county_macro_table(
    bea_tables: dict[str, pd.DataFrame],
    lodes_retention_df: pd.DataFrame | None = None,
    year: int = 2025,
    emp_year: int = 2022,
    out_path: Path | None = COUNTY_MACRO_PARQUET,
) -> pd.DataFrame:
    """Build county + state macro accounts table from BEA CAGDP2/CAINC5N/CAEMP25N + LODES8."""
    yr_col = str(year)
    emp_col = str(emp_year)

    def _pivot_lines(df: pd.DataFrame, col: str, line_codes: list[str]) -> pd.DataFrame:
        sub = df[df["LineCode"].isin(line_codes)].copy()
        sub["val"] = sub[col].map(_parse_bea_float)
        piv = sub.pivot_table(index="GeoFIPS", columns="LineCode", values="val", aggfunc="first")
        return piv

    cagdp2 = bea_tables["cagdp2"]
    cainc5n = bea_tables["cainc5n"]
    caemp25n = bea_tables["caemp25n"]

    names = cainc5n.drop_duplicates("GeoFIPS").set_index("GeoFIPS")["GeoName"]

    gdp_piv = _pivot_lines(cagdp2, yr_col, ["1"])
    inc_piv = _pivot_lines(
        cainc5n,
        yr_col,
        ["10", "20", "35", "36", "42", "45", "50", "60", "70", "90", "2000"],
    )
    emp_piv = _pivot_lines(caemp25n, emp_col, ["10", "20", "40", "70", "2000"])

    all_fips = sorted(names.index.tolist())
    rows: list[dict[str, Any]] = []
    for fips in all_fips:
        gdp_k = float(gdp_piv.at[fips, "1"]) if fips in gdp_piv.index else 0.0
        pi_k = float(inc_piv.at[fips, "10"])
        pop = float(inc_piv.at[fips, "20"])
        earn_pow_k = float(inc_piv.at[fips, "35"])
        soc_ins_k = float(inc_piv.at[fips, "36"])
        res_adj_k = float(inc_piv.at[fips, "42"])
        net_earn_res_k = float(inc_piv.at[fips, "45"])
        wages_k = float(inc_piv.at[fips, "50"])
        suppl_k = float(inc_piv.at[fips, "60"])
        prop_inc_k = float(inc_piv.at[fips, "70"])
        tot_emp = float(emp_piv.at[fips, "10"])
        ws_emp = float(emp_piv.at[fips, "20"])
        prop_emp = float(emp_piv.at[fips, "40"])
        gov_emp = float(emp_piv.at[fips, "2000"])

        rows.append(
            {
                "fips": fips,
                "name": str(names.at[fips]),
                "year": year,
                "gdp_2025_k": gdp_k,
                "personal_income_2025_k": pi_k,
                "population_2025": pop,
                "earnings_place_of_work_2025_k": earn_pow_k,
                "social_insurance_2025_k": soc_ins_k,
                "residence_adj_2025_k": res_adj_k,
                "net_earnings_residence_2025_k": net_earn_res_k,
                "wages_salaries_2025_k": wages_k,
                "supplements_2025_k": suppl_k,
                "proprietors_income_2025_k": prop_inc_k,
                "total_emp_2022": tot_emp,
                "wage_salary_emp_2022": ws_emp,
                "proprietors_emp_2022": prop_emp,
                "gov_emp_2022": gov_emp,
                "proprietor_emp_multiplier": tot_emp / max(ws_emp, 1.0),
                "effective_social_ins_rate": soc_ins_k / max(earn_pow_k, 1.0),
            }
        )

    macro_df = pd.DataFrame(rows)
    if lodes_retention_df is not None and not lodes_retention_df.empty:
        macro_df = macro_df.merge(
            lodes_retention_df[
                [
                    "fips",
                    "lodes_commute_retention_rate",
                    "lodes_jobs_retention_rate",
                    "lodes_total_workplace_jobs",
                ]
            ],
            on="fips",
            how="left",
        )
    else:
        macro_df["lodes_commute_retention_rate"] = np.nan
        macro_df["lodes_jobs_retention_rate"] = np.nan
        macro_df["lodes_total_workplace_jobs"] = np.nan

    if out_path is not None:
        _write_parquet(macro_df, out_path)
    return macro_df


def build_county_gdp_by_sector(
    cagdp2_df: pd.DataFrame,
    county_industry_df: pd.DataFrame,
    year: int = 2025,
    out_path: Path | None = COUNTY_GDP_BY_SECTOR_PARQUET,
) -> pd.DataFrame:
    """Extract & reconcile BEA CAGDP2 2-digit sector GDP for all counties + state.

    Where BEA suppresses a county 2-digit line (`(D)`), recovers the residual
    from disclosed BEA intermediate aggregates (`LC 50, 59, 68, 75, 87, 88, 89,
    90, 91, 2`) weighted by unsuppressed county 2-digit labor income shares so
    the 20 mutually exclusive 2-digit sectors sum cleanly to `LC 1` (All industry
    total) with zero NaNs.
    """
    yr_col = str(year)
    sub = cagdp2_df.copy()
    sub["val"] = sub[yr_col].map(_parse_bea_float)

    # County 2-digit labor income weights from our reconciled industry table
    li_shares: dict[tuple[str, str], float] = {}
    if not county_industry_df.empty:
        grp = county_industry_df.groupby(["fips", "naics2"])["labor_income_usd"].sum()
        for (fips, n2), v in grp.items():
            li_shares[(str(fips), str(n2))] = max(float(v), 1.0)

    # Statewide GDP per sector as fallback weight when a county has zero recorded LI
    st_rows = sub[sub["GeoFIPS"].str.endswith("000")]
    st_sector_gdp: dict[str, float] = {}
    for lc, (n2, _) in CAGDP2_SECTOR_MAP.items():
        m = st_rows[st_rows["LineCode"] == lc]["val"]
        st_sector_gdp[n2] = max(float(m.iloc[0]), 1.0) if not m.empty and np.isfinite(m.iloc[0]) else 1.0

    rows: list[dict[str, Any]] = []
    for fips, g in sub.groupby("GeoFIPS", sort=True):
        by_lc = dict(zip(g["LineCode"], g["val"], strict=True))
        total_gdp = float(by_lc.get("1", 0.0))
        if not np.isfinite(total_gdp):
            total_gdp = 0.0

        # Collect disclosed 2-digit sectors
        disclosed: dict[str, float] = {}
        solved: dict[str, float] = {}
        suppressed: set[str] = set()
        for lc, (n2, _) in CAGDP2_SECTOR_MAP.items():
            v = by_lc.get(lc, float("nan"))
            if np.isfinite(v):
                disclosed[n2] = float(v)
                solved[n2] = float(v)
            else:
                suppressed.add(n2)

        # Iteratively solve suppressed 2-digit sectors from tightest parent group
        # First pass: exact single-unknown parent groups (exact algebraic recovery!)
        changed = True
        while changed and suppressed:
            changed = False
            for p_lc, members in CAGDP2_PARENT_GROUPS:
                p_val = by_lc.get(p_lc, float("nan"))
                if not np.isfinite(p_val):
                    continue
                missing = [m for m in members if m in suppressed]
                if len(missing) == 1:
                    known_sum = sum(solved[m] for m in members if m not in suppressed)
                    solved[missing[0]] = max(0.0, float(p_val) - known_sum)
                    suppressed.remove(missing[0])
                    changed = True

        # Second pass: multi-unknown parent groups allocated by county labor income shares
        for p_lc, members in CAGDP2_PARENT_GROUPS:
            if not suppressed:
                break
            p_val = by_lc.get(p_lc, float("nan"))
            if not np.isfinite(p_val):
                continue
            missing = [m for m in members if m in suppressed]
            if not missing:
                continue
            known_sum = sum(solved[m] for m in members if m not in suppressed)
            rem = max(0.0, float(p_val) - known_sum)
            wts = {m: li_shares.get((fips, m), st_sector_gdp.get(m, 1.0) * 1e-4) for m in missing}
            w_tot = sum(wts.values())
            for m in missing:
                solved[m] = rem * (wts[m] / w_tot) if w_tot > 0 else rem / len(missing)
                suppressed.remove(m)

        # Final fallback against All Industry Total (LC 1)
        if suppressed:
            known_sum = sum(solved.values())
            rem = max(0.0, total_gdp - known_sum)
            wts = {m: li_shares.get((fips, m), st_sector_gdp.get(m, 1.0) * 1e-4) for m in suppressed}
            w_tot = sum(wts.values())
            for m in list(suppressed):
                solved[m] = rem * (wts[m] / w_tot) if w_tot > 0 else rem / len(suppressed)
                suppressed.remove(m)

        # Clamp any rare negative BEA farm/mining GDP only if strictly needed?
        # Keep non-negative for SAM value-added reconciliation and rescale
        # suppressed sectors if sum drifts slightly from LC 1.
        for _lc, (n2, _) in CAGDP2_SECTOR_MAP.items():
            solved[n2] = max(0.0, float(solved.get(n2, 0.0)))

        sec_sum = sum(solved.values())
        if sec_sum > 0 and total_gdp > 0 and abs(sec_sum - total_gdp) / total_gdp > 1e-4:
            sup_keys = [n2 for _, (n2, _) in CAGDP2_SECTOR_MAP.items() if n2 not in disclosed]
            discl_sum = sum(solved[n2] for n2 in disclosed)
            sup_sum = sum(solved[n2] for n2 in sup_keys)
            rem_tot = max(0.0, total_gdp - discl_sum)
            if sup_keys and sup_sum > 0 and rem_tot > 0:
                factor = rem_tot / sup_sum
                for n2 in sup_keys:
                    solved[n2] *= factor

        for lc, (n2, sname) in CAGDP2_SECTOR_MAP.items():
            was_sup = n2 not in disclosed
            rows.append(
                {
                    "fips": fips,
                    "naics2": n2,
                    "line_code": lc,
                    "sector_name": sname,
                    "year": year,
                    "gdp_2025_k": float(solved[n2]),
                    "gdp_disclosed_k": float(disclosed[n2]) if not was_sup else float("nan"),
                    "was_suppressed": was_sup,
                }
            )

    out_df = pd.DataFrame(rows).sort_values(["fips", "naics2"]).reset_index(drop=True)
    if out_path is not None:
        _write_parquet(out_df, out_path)
    return out_df


def _load_cbp_json(path: Path) -> pd.DataFrame:
    """Load Census CBP API JSON (2D array with header row) into a DataFrame."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    df = pd.DataFrame(raw[1:], columns=raw[0])
    if "county" in df.columns:
        df["fips"] = df["state"].astype(str).str.zfill(2) + df["county"].astype(str).str.zfill(3)
    else:
        df["fips"] = df["state"].astype(str).str.zfill(2) + "000"
    return df


def _extract_cainc5n_county_lookup(
    cainc5n_df: pd.DataFrame,
    year: int = 2025,
) -> dict[str, dict[str, float]]:
    """Return {fips: {line_code: value_in_thousands}} for a given year."""
    col = str(year)
    out: dict[str, dict[str, float]] = {}
    for fips, g in cainc5n_df.groupby("GeoFIPS", sort=False):
        out[str(fips)] = {
            str(lc): _parse_bea_float(v)
            for lc, v in zip(g["LineCode"], g[col], strict=True)
        }
    return out


def _extract_caemp25n_county_lookup(
    caemp25n_df: pd.DataFrame,
    year: int = 2022,
) -> dict[str, dict[str, float]]:
    """Return {fips: {line_code: jobs}} for a given year."""
    col = str(year)
    out: dict[str, dict[str, float]] = {}
    for fips, g in caemp25n_df.groupby("GeoFIPS", sort=False):
        out[str(fips)] = {
            str(lc): _parse_bea_float(v)
            for lc, v in zip(g["LineCode"], g[col], strict=True)
        }
    return out


def _reconcile_county_labor_income(
    county_df: pd.DataFrame,
    cainc_county: dict[str, float],
) -> pd.DataFrame:
    """Reconcile industry labor_income_usd to BEA CAINC5N county earnings by place of work.

    Matches QCEW/BEA ownership cleanly to BEA CAINC5N accounts:
      - Government rows (`own_code` 1=Federal, 2=State, 3=Local) reconcile
        directly to BEA Government earnings (LC 2001+2002 Federal/Military,
        LC 2011 State, LC 2012 Local, or LC 2000 total Gov) even when their
        NAICS code is 611310 (state university), 622110 (state hospital), or
        611110 (local public schools).
      - Private rows (`own_code == '5'`) reconcile to BEA Private 2-digit
        earnings (LC 81+100 through LC 1900) where disclosed, with residual
        private earnings allocated across suppressed BEA sectors by wage share.
    Total `sum(labor_income_usd)` matches `CAINC5N LC 35 * 1000` exactly.
    """
    df = county_df.copy()
    target_total_usd = max(0.0, float(cainc_county.get("35", 0.0))) * 1000.0
    if df.empty or target_total_usd <= 0.0:
        df["labor_income_usd"] = df["wages_usd"]
        return df

    own = df["own_code"].astype(str) if "own_code" in df.columns else pd.Series("5", index=df.index)
    # Assign each row its BEA CAINC5N reconciliation bucket:
    # 'GOV_1' (Federal+Mil), 'GOV_2' (State), 'GOV_3' (Local), or private naics2.
    bea_bucket = np.where(
        own == "1",
        "GOV_1",
        np.where(
            own == "2",
            "GOV_2",
            np.where(own == "3", "GOV_3", df["naics2"].astype(str)),
        ),
    )
    df["_bea_bucket"] = bea_bucket

    # Build disclosed BEA bucket targets (in USD)
    bea_targets: dict[str, float] = {}

    # Government buckets from CAINC5N LC 2001/2002/2011/2012
    v2001 = cainc_county.get("2001", float("nan"))
    v2002 = cainc_county.get("2002", float("nan"))
    if np.isfinite(v2001) or np.isfinite(v2002):
        fed_k = (v2001 if np.isfinite(v2001) else 0.0) + (v2002 if np.isfinite(v2002) else 0.0)
        bea_targets["GOV_1"] = max(0.0, fed_k * 1000.0)
    v2011 = cainc_county.get("2011", float("nan"))
    if np.isfinite(v2011):
        bea_targets["GOV_2"] = max(0.0, float(v2011) * 1000.0)
    v2012 = cainc_county.get("2012", float("nan"))
    if np.isfinite(v2012):
        bea_targets["GOV_3"] = max(0.0, float(v2012) * 1000.0)

    # Private 2-digit buckets from CAINC5N LC 81+100 .. LC 1900
    v81 = cainc_county.get("81", float("nan"))
    v100 = cainc_county.get("100", float("nan"))
    if np.isfinite(v81) and np.isfinite(v100):
        bea_targets["11"] = max(0.0, (v81 + v100) * 1000.0)

    for lc, n2 in CAINC5N_SECTOR_MAP.items():
        if lc in ("81", "100", "2000"):
            continue
        v = cainc_county.get(lc, float("nan"))
        if np.isfinite(v):
            bea_targets[n2] = max(0.0, float(v) * 1000.0)

    # Initial proportional baseline
    total_wages = float(df["wages_usd"].sum())
    base_mult = target_total_usd / max(total_wages, 1.0)
    df["labor_income_usd"] = df["wages_usd"] * base_mult

    present_buckets = set(df["_bea_bucket"].unique())
    matched = {b for b in bea_targets if b in present_buckets and bea_targets[b] > 0}
    matched_target_sum = sum(bea_targets[b] for b in matched)

    if matched_target_sum > target_total_usd and matched_target_sum > 0:
        scale_down = target_total_usd / matched_target_sum
        for b in matched:
            bea_targets[b] *= scale_down

    for b in matched:
        mask = df["_bea_bucket"] == b
        sec_w = float(df.loc[mask, "wages_usd"].sum())
        sec_e = float(df.loc[mask, "employment"].sum())
        if sec_w > 0:
            df.loc[mask, "labor_income_usd"] = df.loc[mask, "wages_usd"] * (bea_targets[b] / sec_w)
        elif sec_e > 0:
            df.loc[mask, "labor_income_usd"] = df.loc[mask, "employment"] * (bea_targets[b] / sec_e)

    # Allocate residual county earnings across suppressed/unmatched private sectors
    unmatched_mask = ~df["_bea_bucket"].isin(matched)
    rem_usd = max(0.0, target_total_usd - float(df.loc[~unmatched_mask, "labor_income_usd"].sum()))
    if unmatched_mask.any():
        um_w = float(df.loc[unmatched_mask, "wages_usd"].sum())
        um_e = float(df.loc[unmatched_mask, "employment"].sum())
        if um_w > 0:
            df.loc[unmatched_mask, "labor_income_usd"] = (
                df.loc[unmatched_mask, "wages_usd"] * (rem_usd / um_w)
            )
        elif um_e > 0:
            df.loc[unmatched_mask, "labor_income_usd"] = (
                df.loc[unmatched_mask, "employment"] * (rem_usd / um_e)
            )

    # Final exact normalization to BEA LC 35 county total
    cur_sum = float(df["labor_income_usd"].sum())
    if cur_sum > 0:
        df["labor_income_usd"] *= target_total_usd / cur_sum

    return df.drop(columns=["_bea_bucket"])


def _apply_proprietor_scaling(
    county_df: pd.DataFrame,
    macro_row: pd.Series,
) -> pd.DataFrame:
    """Scale private wage-and-salary employment for proprietors using BEA CAEMP25N ratio.

    Government rows (`own_code` in {'1','2','3'} or `naics2 == '92'`) stay at 1.0x
    since government has no proprietors; private rows scale so that total county
    employment reflects `wage_salary * proprietor_emp_multiplier`.
    """
    df = county_df.copy()
    df["wage_salary_emp"] = df["employment"].astype(float)

    tot_emp_22 = float(macro_row["total_emp_2022"])
    ws_emp_22 = float(macro_row["wage_salary_emp_2022"])
    prop_emp_22 = float(macro_row["proprietors_emp_2022"])
    gov_emp_22 = float(macro_row["gov_emp_2022"])
    overall_mult = float(macro_row["proprietor_emp_multiplier"])

    is_gov = (df["own_code"].isin(["1", "2", "3"])) | (df["naics2"] == "92")
    priv_ws = float(df.loc[~is_gov, "wage_salary_emp"].sum())
    gov_ws = float(df.loc[is_gov, "wage_salary_emp"].sum())
    total_ws = priv_ws + gov_ws

    if priv_ws > 0 and ws_emp_22 > gov_emp_22 > 0:
        # Target total jobs = total_ws * overall_mult; all proprietors go to private
        target_total_emp = total_ws * overall_mult
        priv_mult = max(1.0, (target_total_emp - gov_ws) / priv_ws)
        # Keep bounded near BEA private proprietor ratio (1 + prop / priv_ws_22)
        bea_priv_mult = 1.0 + prop_emp_22 / max(ws_emp_22 - gov_emp_22, 1.0)
        # Guard against extreme distortion if county gov share differs slightly
        priv_mult = float(np.clip(priv_mult, 1.0, max(bea_priv_mult * 1.25, 2.5)))
        df.loc[~is_gov, "employment"] = df.loc[~is_gov, "wage_salary_emp"] * priv_mult
    elif total_ws > 0 and tot_emp_22 > 0:
        df["employment"] = df["wage_salary_emp"] * overall_mult

    return df


def _collapse_unique_naics(df: pd.DataFrame) -> pd.DataFrame:
    """Collapse any private + government rows sharing a 6-digit NAICS into unique (fips, naics)."""
    if df.empty:
        return df

    source_rank = {"qcew_2025": 0, "cbp_lp_unsuppressed": 1, "bea_gov": 2}
    work = df.copy()
    work["_src_rank"] = work["source"].map(lambda s: source_rank.get(str(s), 9))
    work = work.sort_values(["fips", "naics", "_src_rank"])

    agg = (
        work.groupby(["fips", "naics", "naics2"], as_index=False)
        .agg(
            employment=("employment", "sum"),
            wage_salary_emp=("wage_salary_emp", "sum"),
            wages_usd=("wages_usd", "sum"),
            labor_income_usd=("labor_income_usd", "sum"),
            estab=("estab", "sum"),
            source=("source", "first"),
            was_suppressed=("was_suppressed", "all"),
        )
        .sort_values(["fips", "employment"], ascending=[True, False])
        .reset_index(drop=True)
    )
    return agg


def build_nc_county_pipeline(
    state_abbr: str = "NC",
    year: int = 2025,
) -> dict[str, Any]:
    """Run the complete county data ingestion, unsuppression & reconciliation pipeline."""
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    nc_raw = RAW_DIR / "nc"

    # 1. All 3,222 US counties Gazetteer
    geo_df = ingest_us_counties_geo(out_path=COUNTY_GEO_PARQUET)

    # 2. LODES8 2024 Commuting OD + retention rates
    od_df, lodes_ret_df = ingest_lodes8_commuting(out_path=COUNTY_COMMUTING_PARQUET)

    # 3. ACS 5-Year 2024 Household Income Distribution
    hh_df = ingest_acs_households(out_path=COUNTY_HOUSEHOLDS_PARQUET)

    # 4. BEA Regional Accounts (CAGDP2, CAINC5N, CAEMP25N)
    bea_tables = fetch_state_bea_regional(state_abbr=state_abbr)
    macro_df = build_county_macro_table(
        bea_tables=bea_tables,
        lodes_retention_df=lodes_ret_df,
        year=year,
        out_path=COUNTY_MACRO_PARQUET,
    )
    macro_by_fips = macro_df.set_index("fips")

    cainc_2025 = _extract_cainc5n_county_lookup(bea_tables["cainc5n"], year=2025)
    cainc_2023 = _extract_cainc5n_county_lookup(bea_tables["cainc5n"], year=2023)
    caemp_2022 = _extract_caemp25n_county_lookup(bea_tables["caemp25n"], year=2022)

    # 5. Load CBP 2023 NC (county + state) and QCEW 2025 NC (state + downloaded counties)
    cbp_nc_df = _load_cbp_json(nc_raw / "cbp_2023_nc.json")
    cbp_state_df = _load_cbp_json(nc_raw / "cbp_2023_nc_state.json")
    qcew_state_df = pd.read_csv(nc_raw / "qcew_2025_37000.csv", dtype=str)

    # Discover all locally available QCEW 2025 county files
    qcew_county_files: dict[str, Path] = {}
    for p in sorted(nc_raw.glob("qcew_2025_37*.csv")):
        code = p.stem.split("_")[-1]
        if code != "37000" and len(code) == 5:
            qcew_county_files[code] = p

    # Statewide average pay lookup from QCEW 2025 37000 for CBP-only counties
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

    # Statewide 2025/2023 private avg pay growth (for separating wage vs emp growth in CBP-only counties)
    q_st_tot = q_st_priv[q_st_priv["agglvl_code"] == "51"]
    st_qcew_avg_pay_25 = (
        float(pd.to_numeric(q_st_tot["avg_annual_pay"].iloc[0], errors="coerce"))
        if not q_st_tot.empty
        else 66_000.0
    )
    cbp_st_00 = cbp_state_df[(cbp_state_df["NAICS2017"] == "00") & (cbp_state_df["EMPSZES"] == "001")]
    if not cbp_st_00.empty:
        st_cbp_emp_23 = float(cbp_st_00["EMP"].iloc[0])
        st_cbp_pay_23 = float(cbp_st_00["PAYANN"].iloc[0]) * 1000.0 / max(st_cbp_emp_23, 1.0)
    else:
        st_cbp_pay_23 = 60_000.0
    st_pay_growth_23_25 = float(np.clip(st_qcew_avg_pay_25 / max(st_cbp_pay_23, 1.0), 1.0, 1.25))

    # Statewide QCEW + CBP unsuppression audit (for 37000 in report)
    state_unsup = unsuppress_county_qcew_cbp(
        qcew_county_df=qcew_state_df,
        cbp_county_df=cbp_state_df,
        fips="37000",
        state_qcew_df=qcew_state_df,
    )

    # 6. Process all 100 NC counties
    county_fips_list = sorted(f for f in macro_by_fips.index if not f.endswith("000"))
    all_county_frames: list[pd.DataFrame] = []
    diagnostics_by_fips: dict[str, CountyUnsuppressDiagnostics] = {"37000": state_unsup.diagnostics}

    cbp_grouped = {f: grp for f, grp in cbp_nc_df.groupby("fips", sort=False)}

    for fips in county_fips_list:
        cbp_c = cbp_grouped.get(fips, pd.DataFrame())
        inc_25 = cainc_2025.get(fips, {})
        inc_23 = cainc_2023.get(fips, {})
        emp_22 = caemp_2022.get(fips, {})
        m_row = macro_by_fips.loc[fips]

        if fips in qcew_county_files:
            q_df = pd.read_csv(qcew_county_files[fips], dtype=str)
            res = unsuppress_county_qcew_cbp(
                qcew_county_df=q_df,
                cbp_county_df=cbp_c,
                fips=fips,
                state_qcew_df=qcew_state_df,
            )
            diagnostics_by_fips[fips] = res.diagnostics
            cdf = res.cells.copy()

            # Add BEA Military (active-duty military is excluded from QCEW)
            mil_emp = float(emp_22.get("2002", 0.0))
            mil_earn_usd = max(0.0, float(inc_25.get("2002", 0.0))) * 1000.0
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
                cdf = pd.concat([cdf, mil_row], ignore_index=True)
        else:
            res = unsuppress_cbp_county(
                cbp_county_df=cbp_c,
                fips=fips,
                state_avg_pay=state_avg_pay,
            )
            diagnostics_by_fips[fips] = res.diagnostics
            cdf = res.cells.copy()
            cdf["own_code"] = "5"

            # Scale 2023 CBP private nonfarm payroll & employment to 2025 using BEA CAINC5N
            priv_e25 = float(inc_25.get("90", 0.0))
            priv_e23 = float(inc_23.get("90", 0.0))
            if np.isfinite(priv_e25) and np.isfinite(priv_e23) and priv_e23 > 0 and priv_e25 > 0:
                earn_growth = float(np.clip(priv_e25 / priv_e23, 0.75, 1.60))
            else:
                earn_growth = 1.10
            emp_growth = float(np.clip(earn_growth / st_pay_growth_23_25, 0.85, 1.30))

            cdf["employment"] = cdf["employment"] * emp_growth
            cdf["wages_usd"] = cdf["wages_usd"] * earn_growth

            # Add BEA Government sectors (excluded from Census CBP)
            gov_specs = [
                ("920001", "1", "2001"),  # Federal civilian
                ("920002", "1", "2002"),  # Military
                ("920011", "2", "2011"),  # State government
                ("920012", "3", "2012"),  # Local government
            ]
            extra_rows: list[dict[str, Any]] = []
            for g_naics, g_own, g_lc in gov_specs:
                g_emp = float(emp_22.get(g_lc, 0.0))
                g_earn = float(inc_25.get(g_lc, 0.0))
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

            # Add BEA Farm employment if county has farm jobs (excluded from CBP)
            farm_emp = float(emp_22.get("70", 0.0))
            farm_earn = float(inc_25.get("81", 0.0))
            if np.isfinite(farm_emp) and farm_emp > 0:
                farm_wages = max(0.0, (farm_earn if np.isfinite(farm_earn) else 0.0) * 1000.0 * 0.50)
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
                cdf = pd.concat([cdf, pd.DataFrame(extra_rows)], ignore_index=True)

        # Apply BEA proprietor multiplier and reconcile labor income to BEA CAINC5N LC 35
        cdf = _apply_proprietor_scaling(cdf, m_row)
        cdf = _reconcile_county_labor_income(cdf, inc_25)
        cdf = _collapse_unique_naics(cdf)
        all_county_frames.append(cdf)

    industry_df = pd.concat(all_county_frames, ignore_index=True)
    # Enforce zero NaNs and strictly non-negative numeric values (avoiding -0.0)
    for col in ("employment", "wage_salary_emp", "wages_usd", "labor_income_usd"):
        industry_df[col] = industry_df[col].fillna(0.0).clip(lower=0.0) + 0.0

    _write_parquet(industry_df, COUNTY_INDUSTRY_PARQUET)

    # 7. Extract BEA CAGDP2 2-digit sector GDP per county (reconciled using industry labor income)
    gdp_sector_df = build_county_gdp_by_sector(
        cagdp2_df=bea_tables["cagdp2"],
        county_industry_df=industry_df,
        year=year,
        out_path=COUNTY_GDP_BY_SECTOR_PARQUET,
    )

    # 8. Build comprehensive audit report JSON
    spotlight_fips = ["37183", "37063", "37135", "37119", "37000"]
    spotlight: dict[str, Any] = {}
    for fips in spotlight_fips:
        diag = diagnostics_by_fips[fips]
        m = macro_by_fips.loc[fips]
        if fips == "37000":
            ind_emp = float(industry_df["employment"].sum())
            ind_li = float(industry_df["labor_income_usd"].sum())
            ind_wages = float(industry_df["wages_usd"].sum())
        else:
            sub_ind = industry_df[industry_df["fips"] == fips]
            ind_emp = float(sub_ind["employment"].sum())
            ind_li = float(sub_ind["labor_income_usd"].sum())
            ind_wages = float(sub_ind["wages_usd"].sum())
        bea_earn_usd = float(m["earnings_place_of_work_2025_k"]) * 1000.0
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
            "lodes_commute_retention_rate": float(m["lodes_commute_retention_rate"]),
            "lodes_jobs_retention_rate": float(m["lodes_jobs_retention_rate"]),
            "unsuppression": diag.to_dict(),
        }

    qcew_diags = [d for f, d in diagnostics_by_fips.items() if f != "37000" and d.mode == "qcew_2025_cbp_lp"]
    cbp_diags = [d for f, d in diagnostics_by_fips.items() if f != "37000" and d.mode == "cbp_lp"]

    report = {
        "state": state_abbr,
        "year": year,
        "data_vintages": {
            "bea_regional_gdp": "BEA CAGDP2 2025",
            "bea_regional_income": "BEA CAINC5N 2025",
            "bea_regional_employment": "BEA CAEMP25N 2022",
            "bls_qcew": "BLS QCEW 2025 Annual",
            "census_cbp": "Census CBP 2023",
            "census_lodes": "Census LEHD LODES8 2024 OD",
            "census_acs": "Census ACS 5-Year 2024",
            "census_gazetteer": "Census 2024 National Counties Gazetteer",
        },
        "summary": {
            "n_us_counties_geo": len(geo_df),
            "n_nc_counties": len(county_fips_list),
            "n_qcew_fused_counties": len(qcew_diags),
            "n_cbp_lp_counties": len(cbp_diags),
            "n_industry_rows": len(industry_df),
            "n_commuting_od_pairs": len(od_df),
            "n_households_counties": len(hh_df),
            "n_gdp_sector_rows": len(gdp_sector_df),
            "mean_qcew_emp_reconciliation_pct": float(
                np.mean([d.emp_reconciliation_pct for d in qcew_diags])
            )
            if qcew_diags
            else 100.0,
            "mean_cbp_emp_reconciliation_pct": float(
                np.mean([d.emp_reconciliation_pct for d in cbp_diags])
            )
            if cbp_diags
            else 100.0,
            "total_bounds_violations": int(
                sum(d.bounds_violations for d in diagnostics_by_fips.values())
            ),
        },
        "spotlight": spotlight,
        "all_qcew_counties": {d.fips: d.to_dict() for d in qcew_diags},
    }

    COUNTY_UNSUPPRESS_REPORT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main() -> None:
    """CLI entrypoint for building all NC county processed artifacts."""
    report = build_nc_county_pipeline(state_abbr="NC", year=2025)
    s = report["summary"]
    print(
        f"OpenSAM county ingestion complete: {s['n_nc_counties']} NC counties, "
        f"{s['n_us_counties_geo']} US geo counties, "
        f"{s['n_industry_rows']:,} industry rows, "
        f"{s['n_commuting_od_pairs']:,} OD pairs, "
        f"bounds_violations={s['total_bounds_violations']}"
    )
    for fips in ("37183", "37063", "37135", "37119", "37000"):
        sp = report["spotlight"][fips]
        u = sp["unsuppression"]
        print(
            f"  {fips} {sp['name']:<26} GDP=${sp['gdp_2025_usd']/1e9:6.2f}B | "
            f"Emp={sp['reconciled_employment_2025']:>10,.0f} | "
            f"LI=${sp['reconciled_labor_income_2025_usd']/1e9:6.2f}B ({sp['labor_income_vs_bea_pct']:5.1f}% BEA) | "
            f"Ret={sp['lodes_commute_retention_rate']:.3f} | "
            f"SupBefore={u['suppression_share_before']:.1%} -> Rec={u['emp_reconciliation_pct']:.2f}%"
        )


if __name__ == "__main__":
    main()
