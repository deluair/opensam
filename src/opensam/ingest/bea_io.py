"""Ingest BEA 2017 Detail & 2025 Summary Input-Output tables and 2025 BLS QCEW.

Builds the canonical national 402-sector I-O core (both 2017 benchmark and
2025 RAS-updated accounts), BEA-NAICS crosswalk, sector metadata table, and
audit summary JSON with zero hardcoded economic figures.

Run via:
    uv run python -m opensam.ingest.bea_io
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import openpyxl
import pandas as pd

from opensam.schemas import (
    BEA_NAICS_CROSSWALK_PARQUET,
    NATIONAL_IO_2017_NPZ,
    NATIONAL_IO_2025_NPZ,
    NATIONAL_SECTORS_PARQUET,
    NATIONAL_SUMMARY_META_JSON,
    PROCESSED_DIR,
    RAW_DIR,
    SectorInfo,
)

BEA_EXTRACTED_DIR = RAW_DIR / "bea_io" / "extracted"
QCEW_US_2025_CSV = RAW_DIR / "nc" / "qcew_2025_US000.csv"

DETAIL_MAKE_XLSX = BEA_EXTRACTED_DIR / "IOMake_After_Redefinitions_PRO_Detail.xlsx"
DETAIL_USE_XLSX = BEA_EXTRACTED_DIR / "IOUse_After_Redefinitions_PRO_Detail.xlsx"
DETAIL_IMPORT_XLSX = BEA_EXTRACTED_DIR / "ImportMatrices_After_Redefinitions_Detail.xlsx"
SUMMARY_MAKE_XLSX = BEA_EXTRACTED_DIR / "IOMake_After_Redefinitions_PRO_Summary.xlsx"
SUMMARY_USE_XLSX = BEA_EXTRACTED_DIR / "IOUse_After_Redefinitions_PRO_Summary.xlsx"
SUMMARY_IMPORT_XLSX = BEA_EXTRACTED_DIR / "ImportMatrices_After_Redefinitions_Summary.xlsx"

# Clean human-readable titles for BEA's 21 Sector-level groups
SECTOR_GROUP_LABELS: dict[str, str] = {
    "11": "Agriculture, Forestry, Fishing, and Hunting",
    "21": "Mining",
    "22": "Utilities",
    "23": "Construction",
    "33DG": "Durable Goods Manufacturing",
    "31ND": "Nondurable Goods Manufacturing",
    "42": "Wholesale Trade",
    "44RT": "Retail Trade",
    "48TW": "Transportation and Warehousing",
    "51": "Information",
    "52": "Finance and Insurance",
    "53": "Real Estate and Rental and Leasing",
    "54": "Professional and Technical Services",
    "55": "Management of Companies and Enterprises",
    "56": "Administrative and Waste Services",
    "61": "Educational Services",
    "62": "Health Care and Social Assistance",
    "71": "Arts, Entertainment, and Recreation",
    "72": "Accommodation and Food Services",
    "81": "Other Services, Except Government",
    "G": "Government",
    "Used": "Scrap, Used and Secondhand Goods",
    "Other": "Noncomparable Imports and Rest-of-the-World Adjustment",
}

# Official Census 2017 NAICS -> 2022 NAICS concordance for private BEA detail sectors
# whose 2017 NAICS prefixes were reorganized or renumbered in 2022 NAICS (used by 2025 QCEW).
# Every 2022 NAICS code below is disjoint from 2017 NAICS codes, avoiding collisions.
NAICS_2017_TO_2022_CONCORDANCE: dict[str, list[str]] = {
    "333314": ["333310"],
    "333316": ["333310"],
    "333318": ["333310"],
    "335110": ["33513"],
    "335120": ["33513"],
    "335911": ["335910"],
    "335912": ["335910"],
    "336111": ["336110"],
    "336112": ["336110"],
    "33712N": ["337126"],
    "452000": ["455"],
    "446000": ["456"],
    "447000": ["457"],
    "448000": ["458"],
    "4B0000": ["449", "459"],
    "511110": ["51311"],
    "511120": ["51312"],
    "511130": ["51313"],
    "5111A0": ["51314", "51319"],
    "511200": ["51321"],
    "515100": ["5161"],
    "515200": ["5162"],
    "517110": ["517111"],
    "517210": ["517112"],
    "517A00": ["51712", "5174", "5178"],
    "519130": ["5162"],
    "5191A0": ["51921", "51929"],
}

# BEA government industry codes mapped from QCEW ownership codes 1 (Federal), 2 (State), 3 (Local)
GOVERNMENT_INDUSTRY_CODES: set[str] = {
    "491000",
    "S00500",
    "S00600",
    "S00101",
    "S00102",
    "GSLGE",
    "GSLGH",
    "GSLGO",
    "S00201",
    "S00202",
    "S00203",
}

# Non-employing BEA accounting constructs (zero employees by definition in NIPA/I-O)
ZERO_EMPLOYMENT_CODES: set[str] = {"531HSO", "4200ID"}


def _to_float(val: Any) -> float:
    if val is None:
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    text = str(val).strip()
    if text in ("", "...", "---", "n.a.", "N/A"):
        return 0.0
    return float(text)


def _load_sheet_rows(xlsx_path: Path, sheet_name: str) -> list[tuple[Any, ...]]:
    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    try:
        rows = list(wb[sheet_name].iter_rows(values_only=True))
    finally:
        wb.close()
    return rows


def _write_parquet(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    try:
        con.register("tmp_df", df)
        escaped = str(path).replace("'", "''")
        con.execute(f"COPY tmp_df TO '{escaped}' (FORMAT PARQUET)")
    finally:
        con.close()


def expand_naics_expression(raw: str) -> list[str]:
    """Expand BEA NAICS strings like '11113-6, 11119' or '23*' into clean prefixes."""
    if not raw or "n.a" in raw.lower():
        return []
    prefixes: list[str] = []
    for token in raw.split(","):
        cleaned = re.sub(r"[*†‡]", "", token).strip()
        if not cleaned:
            continue
        if "-" in cleaned:
            lo_str, hi_str = [part.strip() for part in cleaned.split("-", 1)]
            hi_full = (
                lo_str[: -len(hi_str)] + hi_str if len(hi_str) < len(lo_str) else hi_str
            )
            for code_int in range(int(lo_str), int(hi_full) + 1):
                prefixes.append(str(code_int).zfill(len(lo_str)))
        else:
            prefixes.append(cleaned)
    return prefixes


def parse_naics_crosswalk(
    detail_industry_codes: list[str],
) -> tuple[pd.DataFrame, dict[str, dict[str, Any]]]:
    """Parse BEA 'NAICS Codes' sheet into canonical crosswalk parquet + metadata dict."""
    rows = _load_sheet_rows(DETAIL_MAKE_XLSX, "NAICS Codes")
    ind_set = set(detail_industry_codes)

    cur_sector = ""
    cur_sector_raw = ""
    cur_summary = ""
    detail_meta: dict[str, dict[str, Any]] = {}
    crosswalk_rows: list[dict[str, str]] = []

    for row in rows[5:]:
        cols = [
            str(row[k]).strip() if k < len(row) and row[k] is not None else ""
            for k in range(7)
        ]
        c_sector, c_summary, c_usum, c_detail, c_title, _c_notes, c_naics = cols
        if c_sector.startswith(("n.a.", "Note.", "†", "‡", "**")):
            break
        if c_sector and c_summary:
            cur_sector = c_sector
            cur_sector_raw = c_summary
            cur_summary = ""
        elif c_summary and c_usum:
            cur_summary = c_summary
        elif c_detail and c_title:
            sector_group = SECTOR_GROUP_LABELS.get(cur_sector, cur_sector_raw.title())
            naics_2017 = expand_naics_expression(c_naics)
            detail_meta[c_detail] = {
                "detail_code": c_detail,
                "detail_name": c_title,
                "summary_code": cur_summary,
                "sector_code": cur_sector,
                "sector_group": sector_group,
                "naics_2017_prefixes": naics_2017,
                "naics_raw": c_naics,
            }
            if c_detail in ind_set:
                emitted_prefixes = list(naics_2017)
                for p22 in NAICS_2017_TO_2022_CONCORDANCE.get(c_detail, []):
                    if p22 not in emitted_prefixes:
                        emitted_prefixes.append(p22)
                if not emitted_prefixes:
                    crosswalk_rows.append(
                        {
                            "detail_code": c_detail,
                            "detail_name": c_title,
                            "summary_code": cur_summary,
                            "sector_code": cur_sector,
                            "sector_group": sector_group,
                            "naics_prefix": "",
                        }
                    )
                else:
                    for pref in emitted_prefixes:
                        crosswalk_rows.append(
                            {
                                "detail_code": c_detail,
                                "detail_name": c_title,
                                "summary_code": cur_summary,
                                "sector_code": cur_sector,
                                "sector_group": sector_group,
                                "naics_prefix": pref,
                            }
                        )

    missing = [code for code in detail_industry_codes if code not in detail_meta]
    if missing:
        raise ValueError(f"Detail industry codes missing from NAICS Codes sheet: {missing}")

    crosswalk_df = pd.DataFrame(
        crosswalk_rows,
        columns=[
            "detail_code",
            "detail_name",
            "summary_code",
            "sector_code",
            "sector_group",
            "naics_prefix",
        ],
    )
    return crosswalk_df, detail_meta


def parse_detail_2017() -> dict[str, Any]:
    """Parse 2017 BEA Detail Make, Use, and Import matrices (402 industries x 402 commodities)."""
    make_rows = _load_sheet_rows(DETAIL_MAKE_XLSX, "2017")
    use_rows = _load_sheet_rows(DETAIL_USE_XLSX, "2017")
    imp_rows = _load_sheet_rows(DETAIL_IMPORT_XLSX, "2017")

    # Industry and commodity ordering from Detail Make (verified identical across Use & Import)
    make_t007_row = next(
        i for i, r in enumerate(make_rows) if r[0] is not None and str(r[0]).strip() == "T007"
    )
    make_t008_col = next(
        j for j, c in enumerate(make_rows[5]) if c is not None and str(c).strip() == "T008"
    )
    ind_codes = [str(make_rows[i][0]).strip() for i in range(6, make_t007_row)]
    ind_names = [str(make_rows[i][1]).strip() for i in range(6, make_t007_row)]
    comm_codes = [str(make_rows[5][j]).strip() for j in range(2, make_t008_col)]

    n_ind = len(ind_codes)
    n_comm = len(comm_codes)

    # Verify Use and Import alignments strictly
    use_t001_col = next(
        j for j, c in enumerate(use_rows[5]) if c is not None and str(c).strip() == "T001"
    )
    use_ind_codes = [str(use_rows[5][j]).strip() for j in range(2, use_t001_col)]
    use_row_map = {
        str(r[0]).strip(): i for i, r in enumerate(use_rows) if r[0] is not None and str(r[0]).strip()
    }
    use_t005_row = use_row_map["T005"]
    use_comm_codes = [str(use_rows[i][0]).strip() for i in range(6, use_t005_row)]

    imp_t001_col = next(
        j for j, c in enumerate(imp_rows[5]) if c is not None and str(c).strip() == "T001"
    )
    imp_ind_codes = [str(imp_rows[5][j]).strip() for j in range(2, imp_t001_col)]
    imp_comm_codes = [
        str(imp_rows[i][0]).strip()
        for i in range(6, len(imp_rows))
        if imp_rows[i][0] is not None and str(imp_rows[i][0]).strip()
    ]

    if ind_codes != use_ind_codes or ind_codes != imp_ind_codes:
        raise ValueError("Industry code alignment mismatch across Detail Make, Use, and Import tables")
    if comm_codes != use_comm_codes or comm_codes != imp_comm_codes:
        raise ValueError("Commodity code alignment mismatch across Detail Make, Use, and Import tables")

    V = np.array(
        [[_to_float(make_rows[6 + i][2 + j]) for j in range(n_comm)] for i in range(n_ind)],
        dtype=np.float64,
    )
    q = np.array([_to_float(make_rows[make_t007_row][2 + j]) for j in range(n_comm)], dtype=np.float64)

    U = np.array(
        [[_to_float(use_rows[6 + i][2 + j]) for j in range(n_ind)] for i in range(n_comm)],
        dtype=np.float64,
    )
    M = np.array(
        [[_to_float(imp_rows[6 + i][2 + j]) for j in range(n_ind)] for i in range(n_comm)],
        dtype=np.float64,
    )

    t005 = np.array([_to_float(use_rows[use_t005_row][2 + j]) for j in range(n_ind)], dtype=np.float64)
    comp = np.array(
        [_to_float(use_rows[use_row_map["V00100"]][2 + j]) for j in range(n_ind)], dtype=np.float64
    )
    topi = np.array(
        [_to_float(use_rows[use_row_map["V00200"]][2 + j]) for j in range(n_ind)], dtype=np.float64
    )
    gos = np.array(
        [_to_float(use_rows[use_row_map["V00300"]][2 + j]) for j in range(n_ind)], dtype=np.float64
    )
    va = np.array(
        [_to_float(use_rows[use_row_map["T006"]][2 + j]) for j in range(n_ind)], dtype=np.float64
    )
    x = np.array(
        [_to_float(use_rows[use_row_map["T008"]][2 + j]) for j in range(n_ind)], dtype=np.float64
    )

    # Commodity-level domestic PCE (F01000 Use minus F01000 Import, clipped at 0)
    use_f010_col = next(
        j for j, c in enumerate(use_rows[5]) if c is not None and str(c).strip() == "F01000"
    )
    imp_f010_col = next(
        j for j, c in enumerate(imp_rows[5]) if c is not None and str(c).strip() == "F01000"
    )
    pce_comm_use = np.array(
        [_to_float(use_rows[6 + i][use_f010_col]) for i in range(n_comm)], dtype=np.float64
    )
    pce_comm_imp = np.array(
        [_to_float(imp_rows[6 + i][imp_f010_col]) for i in range(n_comm)], dtype=np.float64
    )
    pce_comm_dom = np.maximum(pce_comm_use - pce_comm_imp, 0.0)

    # Market share matrix D (ind x comm) for commodities with q > 0
    D = np.zeros_like(V)
    pos_q = q > 0.0
    D[:, pos_q] = V[:, pos_q] / q[pos_q]

    # Domestic intermediate use U_dom = max(U - M, 0)
    U_dom = np.maximum(U - M, 0.0)
    B_dom = np.divide(U_dom, x[None, :], out=np.zeros_like(U_dom), where=x[None, :] > 0.0)
    A_dom = D @ B_dom
    eye = np.eye(n_ind, dtype=np.float64)
    L_dom = np.linalg.solve(eye - A_dom, eye)

    pce_ind = np.maximum(D @ pce_comm_dom, 0.0)
    fd_dom = (np.eye(n_ind) - A_dom) @ x

    return {
        "codes": ind_codes,
        "names": ind_names,
        "comm_codes": comm_codes,
        "V": V,
        "q": q,
        "D": D,
        "U": U,
        "M": M,
        "U_dom": U_dom,
        "B_dom": B_dom,
        "A_dom": A_dom,
        "L_dom": L_dom,
        "t005": t005,
        "x": x,
        "va": va,
        "comp": comp,
        "topi": topi,
        "gos": gos,
        "pce_comm_dom": pce_comm_dom,
        "pce": pce_ind,
        "fd_dom": fd_dom,
    }


def parse_summary_year(year: str) -> dict[str, Any]:
    """Parse BEA Summary Use, Make, and Import tables for a given year (e.g., '2017' or '2025')."""
    su = _load_sheet_rows(SUMMARY_USE_XLSX, year)
    sm = _load_sheet_rows(SUMMARY_MAKE_XLSX, year)
    si = _load_sheet_rows(SUMMARY_IMPORT_XLSX, year)

    ind_end = next(
        j for j, label in enumerate(su[6]) if label is not None and "Total Intermediate" in str(label)
    )
    s_inds = [str(su[5][j]).strip() for j in range(2, ind_end)]
    t001_u_col = ind_end
    f010_u_col = next(
        j for j in range(ind_end, len(su[5])) if su[5][j] is not None and str(su[5][j]).strip() == "F010"
    )
    gdp_col = next(
        j
        for j in range(ind_end, len(su[6]))
        if su[6][j] is not None and "Total Final Uses" in str(su[6][j])
    )
    tot_comm_col = next(
        j
        for j in range(ind_end, len(su[6]))
        if su[6][j] is not None and "Total Commodity Output" in str(su[6][j])
    )

    t005_r = next(i for i, r in enumerate(su) if r[1] == "Total Intermediate")
    v1_r = next(i for i, r in enumerate(su) if r[0] is not None and str(r[0]).strip() == "V001")
    v2_r = next(i for i, r in enumerate(su) if r[0] is not None and str(r[0]).strip() == "V002")
    v3_r = next(i for i, r in enumerate(su) if r[0] is not None and str(r[0]).strip() == "V003")
    va_r = next(i for i, r in enumerate(su) if r[1] == "Total Value Added")
    x_r = next(i for i, r in enumerate(su) if r[1] == "Total Industry Output")

    s_comms = [str(su[i][0]).strip() for i in range(7, t005_r)]

    # Summary Import matrix (commodities x industries + T001 + F010)
    t001_i_col = next(
        j for j in range(2, len(si[5])) if si[5][j] is not None and str(si[5][j]).strip() == "T001"
    )
    f010_i_col = next(
        j for j in range(t001_i_col, len(si[5])) if si[5][j] is not None and str(si[5][j]).strip() == "F010"
    )
    si_comm_map = {
        str(si[i][0]).strip(): i
        for i in range(7, len(si))
        if si[i][0] is not None and str(si[i][0]).strip()
    }
    si_ind_map = {
        str(si[5][j]).strip(): j for j in range(2, t001_i_col) if si[5][j] is not None
    }

    M_sum = np.array(
        [
            [_to_float(si[si_comm_map[c]][si_ind_map[ind]]) for ind in s_inds]
            for c in s_comms
        ],
        dtype=np.float64,
    )

    # Summary Make industry total outputs (cross-check against Summary Use)
    sm_t008_col = next(
        j for j, label in enumerate(sm[6]) if label is not None and "Total Industry Output" in str(label)
    )
    sm_ind_x = {
        str(sm[i][0]).strip(): _to_float(sm[i][sm_t008_col])
        for i in range(7, len(sm))
        if sm[i][0] is not None and str(sm[i][0]).strip() in set(s_inds)
    }

    industries: dict[str, dict[str, float]] = {}
    for j, sc in enumerate(s_inds):
        industries[sc] = {
            "x": _to_float(su[x_r][2 + j]),
            "x_make": sm_ind_x.get(sc, _to_float(su[x_r][2 + j])),
            "va": _to_float(su[va_r][2 + j]),
            "comp": _to_float(su[v1_r][2 + j]),
            "topi": _to_float(su[v2_r][2 + j]),
            "gos": _to_float(su[v3_r][2 + j]),
            "t005": _to_float(su[t005_r][2 + j]),
            "m_col": float(M_sum[:, j].sum()),
        }

    commodities: dict[str, dict[str, float]] = {}
    for i, sc in enumerate(s_comms):
        u_int = _to_float(su[7 + i][t001_u_col])
        m_int = _to_float(si[si_comm_map[sc]][t001_i_col])
        u_pce = _to_float(su[7 + i][f010_u_col])
        m_pce = _to_float(si[si_comm_map[sc]][f010_i_col])
        commodities[sc] = {
            "u_int": u_int,
            "m_int": m_int,
            "u_dom_int": max(u_int - m_int, 0.0),
            "pce_total": u_pce,
            "pce_dom": max(u_pce - m_pce, 0.0),
        }

    return {
        "year": int(year),
        "industries": industries,
        "commodities": commodities,
        "table_total_va": _to_float(su[va_r][gdp_col]),
        "table_total_output": _to_float(su[x_r][tot_comm_col]),
        "sum_industry_va": float(sum(v["va"] for v in industries.values())),
        "sum_industry_output": float(sum(v["x"] for v in industries.values())),
        "sum_pce_dom": float(sum(v["pce_dom"] for v in commodities.values())),
    }


def _ras_balance(
    seed: np.ndarray,
    row_targets: np.ndarray,
    col_targets: np.ndarray,
    tol: float = 1e-6,
    max_iter: int = 500,
) -> tuple[np.ndarray, int, float]:
    """Biproportional RAS balancing on a non-negative matrix with exact marginals."""
    Z = np.maximum(seed.astype(np.float64, copy=True), 0.0)
    r_t = np.maximum(row_targets.astype(np.float64), 0.0)
    c_t = np.maximum(col_targets.astype(np.float64), 0.0)

    # Iteratively prune rows/cols whose target or matrix support is zero so mass
    # conservation holds strictly on the active support before biproportional scaling.
    while True:
        zero_r = (r_t <= 0.0) | (Z.sum(axis=1) <= 0.0)
        zero_c = (c_t <= 0.0) | (Z.sum(axis=0) <= 0.0)
        prev_nnz = int(np.count_nonzero(Z))
        Z[zero_r, :] = 0.0
        Z[:, zero_c] = 0.0
        r_t = np.where(zero_r, 0.0, r_t)
        c_t = np.where(zero_c, 0.0, c_t)
        if int(np.count_nonzero(Z)) == prev_nnz:
            break
    if r_t.sum() > 0.0 and c_t.sum() > 0.0:
        r_t = r_t * (c_t.sum() / r_t.sum())

    max_err = float("inf")
    iters = 0
    for step in range(1, max_iter + 1):
        iters = step
        rs = Z.sum(axis=1)
        r_mult = np.divide(r_t, rs, out=np.zeros_like(rs), where=rs > 0.0)
        Z *= r_mult[:, None]

        cs = Z.sum(axis=0)
        c_mult = np.divide(c_t, cs, out=np.zeros_like(cs), where=cs > 0.0)
        Z *= c_mult[None, :]

        err_r = float(np.max(np.abs(Z.sum(axis=1) - r_t)))
        err_c = float(np.max(np.abs(Z.sum(axis=0) - c_t)))
        max_err = max(err_r, err_c)
        if max_err < tol:
            break

    return Z, iters, max_err


def build_ras_2025(
    detail17: dict[str, Any],
    summary17: dict[str, Any],
    summary25: dict[str, Any],
    detail_meta: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Update the 2017 402-sector I-O core to 2025 dollars via BEA Summary ratios + RAS."""
    ind_codes: list[str] = detail17["codes"]
    comm_codes: list[str] = detail17["comm_codes"]
    n = len(ind_codes)

    s17_i = summary17["industries"]
    s25_i = summary25["industries"]
    s17_c = summary17["commodities"]
    s25_c = summary25["commodities"]

    groups: dict[str, list[int]] = {}
    for idx, code in enumerate(ind_codes):
        groups.setdefault(detail_meta[code]["summary_code"], []).append(idx)

    x17 = detail17["x"]
    t005_17 = detail17["t005"]
    comp17 = detail17["comp"]
    topi17 = detail17["topi"]
    gos17 = detail17["gos"]

    t005_25 = np.zeros(n, dtype=np.float64)
    comp25 = np.zeros(n, dtype=np.float64)
    topi25 = np.zeros(n, dtype=np.float64)
    gos25 = np.zeros(n, dtype=np.float64)
    va25 = np.zeros(n, dtype=np.float64)
    x25 = np.zeros(n, dtype=np.float64)

    summary_growth_ratios: dict[str, dict[str, float]] = {}

    for sc, idxs in groups.items():
        r_x = s25_i[sc]["x"] / s17_i[sc]["x"]
        r_va = s25_i[sc]["va"] / s17_i[sc]["va"]
        r_comp = s25_i[sc]["comp"] / s17_i[sc]["comp"] if s17_i[sc]["comp"] != 0 else 1.0
        r_topi = s25_i[sc]["topi"] / s17_i[sc]["topi"] if s17_i[sc]["topi"] != 0 else 1.0
        r_gos = s25_i[sc]["gos"] / s17_i[sc]["gos"] if s17_i[sc]["gos"] != 0 else 1.0
        r_pce = (
            s25_c[sc]["pce_dom"] / s17_c[sc]["pce_dom"]
            if sc in s17_c and s17_c[sc]["pce_dom"] > 0
            else (summary25["sum_pce_dom"] / summary17["sum_pce_dom"])
        )
        summary_growth_ratios[sc] = {
            "output_ratio": float(r_x),
            "va_ratio": float(r_va),
            "comp_ratio": float(r_comp),
            "topi_ratio": float(r_topi),
            "gos_ratio": float(r_gos),
            "pce_ratio": float(r_pce),
        }

        w_x = x17[idxs] / x17[idxs].sum()

        # Total intermediate inputs (strictly non-negative, preserves zero-input sectors like 4200ID)
        s_t5 = t005_17[idxs].sum()
        if s_t5 > 0.0:
            t005_25[idxs] = t005_17[idxs] * (s25_i[sc]["t005"] / s_t5)
        else:
            t005_25[idxs] = 0.0

        # Compensation of employees (strictly non-negative)
        s_c = comp17[idxs].sum()
        if s_c > 0.0:
            comp25[idxs] = comp17[idxs] * (s25_i[sc]["comp"] / s_c)
        else:
            comp25[idxs] = s25_i[sc]["comp"] * w_x

        # TOPI and GOS: use proportional scaling when sign-consistent & well-behaved,
        # otherwise output-ratio growth plus output-weighted residual to avoid sign-flip blowups
        # (e.g., 111CA farm subsidies shifting from -$707M to -$15,853M).
        for arr17, arr25, key in ((topi17, topi25, "topi"), (gos17, gos25, "gos")):
            s_17 = arr17[idxs].sum()
            target = s25_i[sc][key]
            same_sign = bool(np.all(arr17[idxs] >= 0.0) or np.all(arr17[idxs] <= 0.0))
            if same_sign and abs(s_17) > 1e-6 and 0.2 <= (target / s_17) <= 5.0:
                arr25[idxs] = arr17[idxs] * (target / s_17)
            else:
                scaled = arr17[idxs] * r_x
                arr25[idxs] = scaled + (target - scaled.sum()) * w_x

        va25[idxs] = comp25[idxs] + topi25[idxs] + gos25[idxs]
        x25[idxs] = t005_25[idxs] + va25[idxs]

    if np.any(x25 <= 0.0):
        bad = [ind_codes[i] for i in range(n) if x25[i] <= 0.0]
        raise ValueError(f"Non-positive 2025 industry outputs produced for: {bad}")

    # Update Make matrix V25 and market shares D25
    V17 = detail17["V"]
    V25 = V17 * (x25 / x17)[:, None]
    q25 = V25.sum(axis=0)
    D25 = np.zeros_like(V25)
    pos_q25 = q25 > 0.0
    D25[:, pos_q25] = V25[:, pos_q25] / q25[pos_q25]

    # Update Intermediate Import matrix M25 using Summary 2025/2017 industry import growth
    M17 = detail17["M"]
    M25 = np.zeros_like(M17)
    for j, code in enumerate(ind_codes):
        sc = detail_meta[code]["summary_code"]
        rm = (
            s25_i[sc]["m_col"] / s17_i[sc]["m_col"]
            if s17_i[sc]["m_col"] > 0.0
            else (s25_i[sc]["x"] / s17_i[sc]["x"])
        )
        M25[:, j] = M17[:, j] * rm
        col_m = M25[:, j].sum()
        if col_m > t005_25[j] and col_m > 0.0:
            M25[:, j] *= t005_25[j] / col_m

    # RAS targets for 2025 domestic intermediate matrix U_dom25
    U_dom17 = detail17["U_dom"]
    col_targets = np.maximum(t005_25 - M25.sum(axis=0), 0.0)
    col_targets = np.where(U_dom17.sum(axis=0) > 0.0, col_targets, 0.0)

    u17_row = U_dom17.sum(axis=1)
    q17 = detail17["q"]
    row_targets = np.zeros(n, dtype=np.float64)
    overall_x_ratio = summary25["sum_industry_output"] / summary17["sum_industry_output"]
    for i, ccode in enumerate(comm_codes):
        if u17_row[i] <= 0.0:
            continue
        sc = detail_meta[ccode]["summary_code"]
        if sc in s17_c and s17_c[sc]["u_dom_int"] > 0.0 and s25_c[sc]["u_dom_int"] > 0.0:
            rr = s25_c[sc]["u_dom_int"] / s17_c[sc]["u_dom_int"]
        elif q17[i] > 0.0 and q25[i] > 0.0:
            rr = q25[i] / q17[i]
        else:
            rr = overall_x_ratio
        row_targets[i] = u17_row[i] * rr

    seed = U_dom17 * (x25 / x17)[None, :]
    U_dom25, ras_iters, ras_max_err = _ras_balance(seed, row_targets, col_targets)

    B_dom25 = np.divide(U_dom25, x25[None, :], out=np.zeros_like(U_dom25), where=x25[None, :] > 0.0)
    A_dom25 = D25 @ B_dom25
    eye25 = np.eye(n, dtype=np.float64)
    L_dom25 = np.linalg.solve(eye25 - A_dom25, eye25)

    # Update commodity-level domestic PCE using parent Summary commodity PCE growth
    pce_comm17 = detail17["pce_comm_dom"]
    overall_pce_ratio = summary25["sum_pce_dom"] / summary17["sum_pce_dom"]
    pce_comm25 = np.zeros(n, dtype=np.float64)
    for i, ccode in enumerate(comm_codes):
        if pce_comm17[i] <= 0.0:
            continue
        sc = detail_meta[ccode]["summary_code"]
        if sc in s17_c and s17_c[sc]["pce_dom"] > 0.0 and s25_c[sc]["pce_dom"] > 0.0:
            rp = s25_c[sc]["pce_dom"] / s17_c[sc]["pce_dom"]
        else:
            rp = overall_pce_ratio
        pce_comm25[i] = pce_comm17[i] * rp

    pce_ind25 = np.maximum(D25 @ pce_comm25, 0.0)
    fd_dom25 = (np.eye(n) - A_dom25) @ x25

    io25 = {
        "codes": ind_codes,
        "V": V25,
        "q": q25,
        "D": D25,
        "M": M25,
        "U_dom": U_dom25,
        "B_dom": B_dom25,
        "A_dom": A_dom25,
        "L_dom": L_dom25,
        "t005": t005_25,
        "x": x25,
        "va": va25,
        "comp": comp25,
        "topi": topi25,
        "gos": gos25,
        "pce": pce_ind25,
        "fd_dom": fd_dom25,
    }
    ras_diag = {
        "ras_iterations": ras_iters,
        "ras_max_marginal_error_m": float(ras_max_err),
        "summary_growth_ratios": summary_growth_ratios,
    }
    return io25, ras_diag


def map_qcew_2025_employment(
    ind_codes: list[str],
    comp25: np.ndarray,
    detail_meta: dict[str, dict[str, Any]],
) -> tuple[np.ndarray, dict[str, Any]]:
    """Map 2025 US BLS QCEW employment to all 402 BEA detail sectors without double-counting.

    Private sectors use QCEW ownership 5 (Private) via 2017/2022 NAICS prefixes; shared
    prefixes (e.g., NAICS '23' across 12 BEA construction sectors and '531' across
    531HST/531ORE) are split proportionally by 2025 BEA compensation. Government sectors
    use QCEW ownerships 1 (Federal), 2 (State), and 3 (Local). Sectors excluded from UI
    coverage or dissolved in 2022 NAICS (454000, 482000, 813100, S00500) are derived from
    BEA 2025 compensation divided by QCEW reference average pay scaled by the empirical
    BEA-compensation-to-QCEW-wage ratio, and documented transparently in metadata.
    """
    qcew = pd.read_csv(
        QCEW_US_2025_CSV,
        dtype={"area_fips": str, "own_code": str, "industry_code": str, "agglvl_code": str},
    )
    qp = qcew[qcew["own_code"] == "5"].set_index("industry_code")
    qf = qcew[qcew["own_code"] == "1"].set_index("industry_code")
    qs = qcew[qcew["own_code"] == "2"].set_index("industry_code")
    ql = qcew[qcew["own_code"] == "3"].set_index("industry_code")

    n = len(ind_codes)
    code_to_idx = {c: i for i, c in enumerate(ind_codes)}
    emp = np.zeros(n, dtype=np.float64)

    # Effective private QCEW NAICS prefixes per sector (2022 concordance where 2017 code retired)
    eff_prefs: dict[str, list[str]] = {}
    pref_owners: dict[str, list[str]] = {}
    for code in ind_codes:
        if code in GOVERNMENT_INDUSTRY_CODES or code in ZERO_EMPLOYMENT_CODES or code == "454000":
            eff_prefs[code] = []
            continue
        prefs = NAICS_2017_TO_2022_CONCORDANCE.get(code, detail_meta[code]["naics_2017_prefixes"])
        eff_prefs[code] = list(prefs)
        for p in prefs:
            pref_owners.setdefault(p, []).append(code)

    def _qcew_val(df: pd.DataFrame, code: str, col: str) -> float:
        if code not in df.index:
            return 0.0
        val = df.loc[code, col]
        if isinstance(val, pd.Series):
            val = val.iloc[0]
        return float(val)

    # 1. Private QCEW sectors
    covered_priv_comp_dollars = 0.0
    covered_priv_wages_dollars = 0.0
    for code, prefs in eff_prefs.items():
        if not prefs:
            continue
        idx = code_to_idx[code]
        tot_emp = 0.0
        tot_wages = 0.0
        for p in prefs:
            if p not in qp.index:
                continue
            e_p = _qcew_val(qp, p, "annual_avg_emplvl")
            w_p = _qcew_val(qp, p, "total_annual_wages")
            owners = pref_owners[p]
            if len(owners) == 1:
                weight = 1.0
            else:
                owner_comps = np.array([max(comp25[code_to_idx[o]], 0.0) for o in owners])
                weight = (
                    float(owner_comps[owners.index(code)] / owner_comps.sum())
                    if owner_comps.sum() > 0.0
                    else 1.0 / len(owners)
                )
            tot_emp += e_p * weight
            tot_wages += w_p * weight
        emp[idx] = tot_emp
        if code not in ("482000", "813100") and tot_emp > 0.0 and tot_wages > 0.0:
            covered_priv_comp_dollars += comp25[idx] * 1e6
            covered_priv_wages_dollars += tot_wages

    priv_comp_to_wage = covered_priv_comp_dollars / covered_priv_wages_dollars

    # 2. Government sectors from QCEW ownerships 1, 2, 3
    emp[code_to_idx["491000"]] = _qcew_val(qf, "491", "annual_avg_emplvl")
    emp[code_to_idx["S00101"]] = _qcew_val(qf, "2211", "annual_avg_emplvl")
    emp[code_to_idx["S00201"]] = _qcew_val(qs, "485", "annual_avg_emplvl") + _qcew_val(
        ql, "485", "annual_avg_emplvl"
    )
    emp[code_to_idx["S00202"]] = _qcew_val(qs, "2211", "annual_avg_emplvl") + _qcew_val(
        ql, "2211", "annual_avg_emplvl"
    )
    emp[code_to_idx["GSLGE"]] = _qcew_val(qs, "611", "annual_avg_emplvl") + _qcew_val(
        ql, "611", "annual_avg_emplvl"
    )
    emp[code_to_idx["GSLGH"]] = sum(
        _qcew_val(qs, c, "annual_avg_emplvl") + _qcew_val(ql, c, "annual_avg_emplvl")
        for c in ("621", "622", "623")
    )

    sl_total = _qcew_val(qs, "10", "annual_avg_emplvl") + _qcew_val(ql, "10", "annual_avg_emplvl")
    sl_assigned = (
        emp[code_to_idx["S00201"]]
        + emp[code_to_idx["S00202"]]
        + emp[code_to_idx["GSLGE"]]
        + emp[code_to_idx["GSLGH"]]
    )
    sl_rem = max(sl_total - sl_assigned, 0.0)
    c_gslgo = comp25[code_to_idx["GSLGO"]]
    c_s203 = comp25[code_to_idx["S00203"]]
    emp[code_to_idx["GSLGO"]] = sl_rem * (c_gslgo / (c_gslgo + c_s203))
    emp[code_to_idx["S00203"]] = sl_rem * (c_s203 / (c_gslgo + c_s203))

    fed_total = _qcew_val(qf, "10", "annual_avg_emplvl")
    fed_def_civ = _qcew_val(qf, "92811", "annual_avg_emplvl")
    fed_rem = max(fed_total - emp[code_to_idx["491000"]] - emp[code_to_idx["S00101"]] - fed_def_civ, 0.0)
    c_s600 = comp25[code_to_idx["S00600"]]
    c_s102 = comp25[code_to_idx["S00102"]]
    emp[code_to_idx["S00600"]] = fed_rem * (c_s600 / (c_s600 + c_s102))
    emp[code_to_idx["S00102"]] = fed_rem * (c_s102 / (c_s600 + c_s102))

    # Empirical federal BEA compensation-to-QCEW-wage ratio (non-defense civilian federal)
    fed_nondef_comp_dollars = (
        comp25[code_to_idx["S00600"]]
        + comp25[code_to_idx["S00102"]]
        + comp25[code_to_idx["491000"]]
        + comp25[code_to_idx["S00101"]]
    ) * 1e6
    fed_nondef_wages_dollars = _qcew_val(qf, "10", "total_annual_wages") - _qcew_val(
        qf, "92811", "total_annual_wages"
    )
    fed_comp_to_wage = fed_nondef_comp_dollars / fed_nondef_wages_dollars

    # 3. Transparent BEA compensation / QCEW average-pay imputation for 4 UI-exempt / dissolved sectors
    imputation_specs = [
        (
            "454000",
            qp,
            "44-45",
            priv_comp_to_wage,
            "NAICS 454 dissolved across 441-459 in 2022 NAICS; derived from BEA 2025 comp / (QCEW 44-45 avg pay * private comp/wage)",
        ),
        (
            "482000",
            qp,
            "482",
            priv_comp_to_wage,
            "Railroad Retirement Act workers exempt from state UI/QCEW; derived from BEA 2025 comp / (QCEW 482 avg pay * private comp/wage)",
        ),
        (
            "813100",
            qp,
            "8131",
            priv_comp_to_wage,
            "Religious organizations largely exempt from state UI/QCEW; derived from BEA 2025 comp / (QCEW 8131 avg pay * private comp/wage)",
        ),
        (
            "S00500",
            qf,
            "92811",
            fed_comp_to_wage,
            "Active-duty military excluded from QCEW civilian defense (92811); derived from BEA 2025 defense comp / (QCEW Fed 92811 avg pay * federal comp/wage)",
        ),
    ]

    imputations: dict[str, dict[str, Any]] = {}
    for code, ref_df, ref_naics, ratio, reason in imputation_specs:
        idx = code_to_idx[code]
        qcew_obs_emp = float(emp[idx]) if code != "S00500" else float(fed_def_civ)
        ref_avg_pay = _qcew_val(ref_df, ref_naics, "avg_annual_pay")
        implied_comp_per_job = ref_avg_pay * ratio
        imputed_emp = (comp25[idx] * 1e6) / implied_comp_per_job
        emp[idx] = imputed_emp
        imputations[code] = {
            "detail_name": detail_meta[code]["detail_name"],
            "qcew_observed_emp": round(qcew_obs_emp, 1),
            "qcew_ref_naics": ref_naics,
            "qcew_ref_avg_annual_pay_usd": round(ref_avg_pay, 2),
            "comp_to_wage_ratio": round(ratio, 4),
            "bea_2025_comp_m": round(float(comp25[idx]), 2),
            "imputed_employment": round(float(imputed_emp), 1),
            "reason": reason,
        }

    # Explicit zero-employment accounting constructs
    for code in ZERO_EMPLOYMENT_CODES:
        emp[code_to_idx[code]] = 0.0

    qcew_total_covered = _qcew_val(
        qcew[qcew["own_code"] == "0"].set_index("industry_code"), "10", "annual_avg_emplvl"
    )
    emp_meta = {
        "qcew_us_2025_total_covered_emp": float(qcew_total_covered),
        "mapped_402_total_emp": float(emp.sum()),
        "private_bea_comp_to_qcew_wage_ratio": round(float(priv_comp_to_wage), 4),
        "federal_bea_comp_to_qcew_wage_ratio": round(float(fed_comp_to_wage), 4),
        "zero_employment_constructs": sorted(ZERO_EMPLOYMENT_CODES),
        "employment_imputations": imputations,
    }
    return emp, emp_meta


def _save_io_npz(path: Path, io_dict: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        path,
        codes=np.array(io_dict["codes"], dtype=str),
        A_dom=io_dict["A_dom"],
        L_dom=io_dict["L_dom"],
        B_dom=io_dict["B_dom"],
        D=io_dict["D"],
        U_dom=io_dict["U_dom"],
        M=io_dict["M"],
        V=io_dict["V"],
        x=io_dict["x"],
        va=io_dict["va"],
        comp=io_dict["comp"],
        topi=io_dict["topi"],
        gos=io_dict["gos"],
        pce=io_dict["pce"],
        fd_dom=io_dict["fd_dom"],
    )


def build_national_io() -> dict[str, Any]:
    """Run the complete BEA Detail + Summary RAS + QCEW pipeline and write all artifacts."""
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)

    detail17 = parse_detail_2017()
    ind_codes: list[str] = detail17["codes"]
    crosswalk_df, detail_meta = parse_naics_crosswalk(ind_codes)

    summary17 = parse_summary_year("2017")
    summary25 = parse_summary_year("2025")

    io25, ras_diag = build_ras_2025(detail17, summary17, summary25, detail_meta)
    emp25, emp_meta = map_qcew_2025_employment(ind_codes, io25["comp"], detail_meta)

    # Validate & assemble SectorInfo table (exact schema alignment with opensam.schemas.SectorInfo)
    pce25 = io25["pce"]
    pce_total = float(pce25.sum())
    pce_share = pce25 / pce_total if pce_total > 0.0 else np.zeros_like(pce25)

    sector_records: list[dict[str, Any]] = []
    for i, code in enumerate(ind_codes):
        meta = detail_meta[code]
        x_val = float(io25["x"][i])
        va_val = float(io25["va"][i])
        comp_val = float(io25["comp"][i])
        topi_val = float(io25["topi"][i])
        gos_val = float(io25["gos"][i])
        emp_val = float(emp25[i])
        info = SectorInfo(
            code=code,
            name=meta["detail_name"],
            summary_code=meta["summary_code"],
            sector_group=meta["sector_group"],
            national_output_m=x_val,
            national_va_m=va_val,
            national_comp_m=comp_val,
            national_topi_m=topi_val,
            national_gos_m=gos_val,
            national_employment=emp_val,
            jobs_per_million_output=emp_val / x_val if x_val > 0.0 else 0.0,
            labor_income_per_output=comp_val / x_val if x_val > 0.0 else 0.0,
            va_per_output=va_val / x_val if x_val > 0.0 else 0.0,
            topi_per_output=topi_val / x_val if x_val > 0.0 else 0.0,
            pce_share=float(pce_share[i]),
        )
        sector_records.append(info.model_dump())

    sectors_df = pd.DataFrame(sector_records)

    # Spectral radius & Type I output multiplier diagnostics
    rho17 = float(np.max(np.abs(np.linalg.eigvals(detail17["A_dom"]))))
    rho25 = float(np.max(np.abs(np.linalg.eigvals(io25["A_dom"]))))
    mult17 = detail17["L_dom"].sum(axis=0)
    mult25 = io25["L_dom"].sum(axis=0)

    va25_sum = float(io25["va"].sum())
    x25_sum = float(io25["x"].sum())
    va25_rel_err = abs(va25_sum - summary25["table_total_va"]) / summary25["table_total_va"]
    x25_rel_err = abs(x25_sum - summary25["table_total_output"]) / summary25["table_total_output"]

    summary_meta: dict[str, Any] = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "vintages": {
            "bea_detail_io": "2017 Benchmark (After Redefinitions, Producers' Prices, 402 industries)",
            "bea_summary_io": "2017 & 2025 Annual Summary (After Redefinitions, Producers' Prices, 71 industries)",
            "bea_import_matrices": "2017 Detail & 2017/2025 Summary After Redefinitions",
            "bls_qcew": "2025 Annual Averages (US000, 2022 NAICS)",
        },
        "sector_count": len(ind_codes),
        "summary_industry_count": len(summary25["industries"]),
        "us_2017": {
            "detail_total_output_m": float(detail17["x"].sum()),
            "detail_total_va_gdp_m": float(detail17["va"].sum()),
            "summary_table_output_m": summary17["table_total_output"],
            "summary_table_va_gdp_m": summary17["table_total_va"],
            "spectral_radius_A_dom": round(rho17, 6),
            "type_i_output_multiplier_min": round(float(mult17.min()), 4),
            "type_i_output_multiplier_median": round(float(np.median(mult17)), 4),
            "type_i_output_multiplier_max": round(float(mult17.max()), 4),
            "leontief_identity_max_err": float(
                np.max(np.abs((np.eye(len(ind_codes)) - detail17["A_dom"]) @ detail17["L_dom"] - np.eye(len(ind_codes))))
            ),
        },
        "us_2025": {
            "ras_total_output_m": x25_sum,
            "ras_total_va_gdp_m": va25_sum,
            "summary_table_output_m": summary25["table_total_output"],
            "summary_table_va_gdp_m": summary25["table_total_va"],
            "output_reconciliation_rel_err": float(x25_rel_err),
            "va_gdp_reconciliation_rel_err": float(va25_rel_err),
            "spectral_radius_A_dom": round(rho25, 6),
            "type_i_output_multiplier_min": round(float(mult25.min()), 4),
            "type_i_output_multiplier_median": round(float(np.median(mult25)), 4),
            "type_i_output_multiplier_max": round(float(mult25.max()), 4),
            "leontief_identity_max_err": float(
                np.max(np.abs((np.eye(len(ind_codes)) - io25["A_dom"]) @ io25["L_dom"] - np.eye(len(ind_codes))))
            ),
            "ras_iterations": ras_diag["ras_iterations"],
            "ras_max_marginal_error_m": ras_diag["ras_max_marginal_error_m"],
            "pce_dom_total_m": pce_total,
            "pce_share_sum": float(pce_share.sum()),
        },
        "employment_2025": emp_meta,
        "summary_growth_ratios_2025_vs_2017": ras_diag["summary_growth_ratios"],
    }

    # Persist all canonical artifacts
    _save_io_npz(NATIONAL_IO_2017_NPZ, detail17)
    _save_io_npz(NATIONAL_IO_2025_NPZ, io25)
    _write_parquet(sectors_df, NATIONAL_SECTORS_PARQUET)
    _write_parquet(crosswalk_df, BEA_NAICS_CROSSWALK_PARQUET)
    NATIONAL_SUMMARY_META_JSON.write_text(json.dumps(summary_meta, indent=2), encoding="utf-8")

    return summary_meta


def main() -> None:
    meta = build_national_io()
    u17 = meta["us_2017"]
    u25 = meta["us_2025"]
    print(f"Built OpenSAM National I-O Core ({meta['sector_count']} BEA detail sectors)")
    print(
        f"  2017: Output=${u17['detail_total_output_m']:,.1f}M | GDP/VA=${u17['detail_total_va_gdp_m']:,.1f}M | "
        f"rho(A)={u17['spectral_radius_A_dom']:.6f} | median Type I={u17['type_i_output_multiplier_median']:.4f}"
    )
    print(
        f"  2025: Output=${u25['ras_total_output_m']:,.1f}M | GDP/VA=${u25['ras_total_va_gdp_m']:,.1f}M | "
        f"rho(A)={u25['spectral_radius_A_dom']:.6f} | median Type I={u25['type_i_output_multiplier_median']:.4f} | "
        f"RAS iters={u25['ras_iterations']}"
    )
    print(
        f"  2025 Employment: {meta['employment_2025']['mapped_402_total_emp']:,.0f} total jobs "
        f"(QCEW US000 covered: {meta['employment_2025']['qcew_us_2025_total_covered_emp']:,.0f})"
    )


if __name__ == "__main__":
    main()
