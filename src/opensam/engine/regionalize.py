"""County-to-BEA-402 industry regionalization and multi-method RPC engine.

Maps county-level unsuppressed NAICS employment and labor income to the 402 BEA detail
industries, reconciles output and value added to 2025 BEA county GDP by 2-digit sector,
computes Regional Purchase Coefficients (RPCs) via four selectable methods (doubly-constrained
gravity, FLQ, AFLQ, SLQ), and constructs regional Leontief I-O models plus inter-county
MRIO trade and commuting share tensors.
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd

from opensam.engine.fiscal import STATE_FIPS_TO_ABBR as _ALL_STATE_FIPS_TO_ABBR
from opensam.engine.gravity_rpc import (
    compute_distance_matrix,
    compute_state_gravity_trade,
    sector_distance_decay,
)
from opensam.engine.national_io import NationalIOModel
from opensam.schemas import (
    BEA_NAICS_CROSSWALK_PARQUET,
    COUNTY_COMMUTING_PARQUET,
    COUNTY_GDP_BY_SECTOR_PARQUET,
    COUNTY_GEO_PARQUET,
    COUNTY_HOUSEHOLDS_PARQUET,
    COUNTY_INDUSTRY_PARQUET,
    COUNTY_MACRO_PARQUET,
    COUNTY_UNSUPPRESS_REPORT_JSON,
    PROCESSED_DIR,
    ROOT_DIR,
    STATE_REGISTRY_JSON,
    RPCMethod,
)

# Mapping from BEA sector_group labels to the 20 NAICS2 codes in BEA CAGDP2 county GDP
SECTOR_GROUP_TO_GDP_NAICS2: dict[str, str] = {
    "Agriculture, Forestry, Fishing, and Hunting": "11",
    "Mining": "21",
    "Utilities": "22",
    "Construction": "23",
    "Durable Goods Manufacturing": "31-33",
    "Nondurable Goods Manufacturing": "31-33",
    "Wholesale Trade": "42",
    "Retail Trade": "44-45",
    "Transportation and Warehousing": "48-49",
    "Information": "51",
    "Finance and Insurance": "52",
    "Real Estate and Rental and Leasing": "53",
    "Professional and Technical Services": "54",
    "Management of Companies and Enterprises": "55",
    "Administrative and Waste Services": "56",
    "Educational Services": "61",
    "Health Care and Social Assistance": "62",
    "Arts, Entertainment, and Recreation": "71",
    "Accommodation and Food Services": "72",
    "Other Services, Except Government": "81",
    "Government": "92",
}

HOUSEHOLD_BRACKET_COLS: list[str] = [
    "hh_lt_15k",
    "hh_15k_30k",
    "hh_30k_40k",
    "hh_40k_50k",
    "hh_50k_75k",
    "hh_75k_100k",
    "hh_100k_150k",
    "hh_150k_200k",
    "hh_200k_plus",
]

# Representative mean household incomes per ACS 9-bracket tier (2024 USD) matching sam.py
HOUSEHOLD_BRACKET_MIDPOINTS_USD = np.array(
    [9_000.0, 22_500.0, 35_000.0, 45_000.0, 62_500.0, 87_500.0, 125_000.0, 175_000.0, 300_000.0],
    dtype=np.float64,
)

# US Personal Income / GDP ratio (BEA NIPA 2025 benchmark ~0.835)
US_PI_TO_GDP_RATIO = 0.835

# Complete 50-state + DC FIPS-to-abbreviation registry
STATE_FIPS_TO_ABBR: dict[str, str] = dict(_ALL_STATE_FIPS_TO_ABBR)
ABBR_TO_STATE_FIPS: dict[str, str] = {abbr: fips for fips, abbr in STATE_FIPS_TO_ABBR.items()}


def _read_parquet(path: Path) -> pd.DataFrame:
    """Read a Parquet file via DuckDB (avoids pyarrow dependency)."""
    con = duckdb.connect()
    try:
        escaped = str(path).replace("'", "''")
        return con.execute(f"SELECT * FROM read_parquet('{escaped}')").df()
    finally:
        con.close()


def _spectral_radius_nonneg(mat: np.ndarray, max_iter: int = 120, tol: float = 1e-10) -> float:
    """Compute exact spectral radius of a non-negative matrix via shifted power iteration.

    Applying power iteration to ``M_s = alpha * I + M`` (with ``alpha > 0``) eliminates
    2-periodic / cyclic oscillation on bipartite or periodic non-negative matrices (such
    as sparse household-industry SAM blocks), because Perron-Frobenius guarantees
    ``alpha + rho(M)`` is the strictly unique dominant eigenvalue of ``alpha * I + M``.
    Falls back to exact ``np.linalg.eigvals`` if a nilpotent/defective block prevents
    rapid eigenvector convergence.
    """
    if mat.ndim != 2 or mat.shape[0] != mat.shape[1]:
        raise ValueError(f"Expected a square 2D matrix, got shape {mat.shape}")
    if not np.all(np.isfinite(mat)):
        raise ValueError("Matrix must contain only finite entries.")
    n = mat.shape[0]
    if n == 0 or float(mat.max()) <= 0.0:
        return 0.0

    row_inf = float(mat.sum(axis=1).max())
    if row_inf <= 1e-15:
        return 0.0

    # Shifted matrix M_s = alpha * I + M guarantees strict eigenvalue gap on periodic graphs
    alpha = max(0.1, 0.5 * row_inf)
    v = np.full(n, 1.0 / np.sqrt(n), dtype=np.float64)
    lam_prev = 0.0
    converged = False
    for _ in range(max_iter):
        mv = mat @ v
        w = alpha * v + mv
        norm = float(np.linalg.norm(w))
        if norm <= 1e-15:
            return 0.0
        v_next = w / norm
        lam = float(v_next @ (mat @ v_next))
        vec_diff = float(np.linalg.norm(v_next - v))
        v = v_next
        if abs(lam - lam_prev) <= tol * max(1.0, abs(lam)) and vec_diff <= tol * 100.0:
            converged = True
            break
        lam_prev = lam

    if converged:
        return max(0.0, lam)
    return float(np.max(np.abs(np.linalg.eigvals(mat))))


def _expand_naics_range(naics: str) -> list[str]:
    """Expand hyphenated NAICS sector ranges such as '31-33', '44-45', '48-49'."""
    if "-" in naics:
        parts = naics.split("-", 1)
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            lo, hi = int(parts[0]), int(parts[1])
            if lo <= hi and (hi - lo) <= 10:
                return [str(k) for k in range(lo, hi + 1)]
    return [naics]


class _NAICSToBEAMapper:
    """Precomputed NAICS-to-BEA-402 proportional splitter with zero employment loss."""

    def __init__(
        self,
        crosswalk_df: pd.DataFrame,
        national_sectors_df: pd.DataFrame,
    ) -> None:
        self.codes: list[str] = national_sectors_df["code"].astype(str).tolist()
        self.code_to_idx: dict[str, int] = {c: i for i, c in enumerate(self.codes)}
        self.n_sectors = len(self.codes)

        self.nat_emp = national_sectors_df["national_employment"].to_numpy(dtype=np.float64)
        self.nat_out_usd = (
            national_sectors_df["national_output_m"].to_numpy(dtype=np.float64) * 1e6
        )
        self.nat_va_usd = national_sectors_df["national_va_m"].to_numpy(dtype=np.float64) * 1e6
        self.nat_comp_usd = (
            national_sectors_df["national_comp_m"].to_numpy(dtype=np.float64) * 1e6
        )

        # Build prefix -> list[detail_code] from crosswalk (non-empty numeric prefixes)
        self.prefix_to_codes: dict[str, list[str]] = {}
        self.all_prefixes: list[tuple[str, str]] = []
        valid_cw = crosswalk_df[crosswalk_df["naics_prefix"].astype(str).str.len() > 0]
        for row in valid_cw.itertuples(index=False):
            pref = str(row.naics_prefix).strip()
            dcode = str(row.detail_code).strip()
            if dcode not in self.code_to_idx:
                continue
            self.prefix_to_codes.setdefault(pref, [])
            if dcode not in self.prefix_to_codes[pref]:
                self.prefix_to_codes[pref].append(dcode)
            self.all_prefixes.append((pref, dcode))

        # Private sector indices for tiny NAICS 99 unclassified residual distribution
        self.private_mask = (
            national_sectors_df["sector_group"].astype(str) != "Government"
        ).to_numpy()
        self._cache: dict[tuple[str, bool], tuple[np.ndarray, np.ndarray]] = {}

    def _weights_for_codes(self, detail_codes: Sequence[str]) -> tuple[np.ndarray, np.ndarray]:
        idxs = np.array(
            [self.code_to_idx[c] for c in detail_codes if c in self.code_to_idx],
            dtype=np.int64,
        )
        if idxs.size == 0:
            return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.float64)
        emp_w = np.maximum(self.nat_emp[idxs], 0.0)
        if float(emp_w.sum()) > 0.0:
            w = emp_w / float(emp_w.sum())
        else:
            out_w = np.maximum(self.nat_out_usd[idxs], 0.0)
            if float(out_w.sum()) > 0.0:
                w = out_w / float(out_w.sum())
            else:
                w = np.full(idxs.size, 1.0 / idxs.size, dtype=np.float64)
        return idxs, w

    def resolve(self, naics: str, has_postal_491: bool) -> tuple[np.ndarray, np.ndarray]:
        """Return ``(sector_indices, weights)`` summing to 1.0 for a single NAICS code."""
        key = (naics, has_postal_491)
        cached = self._cache.get(key)
        if cached is not None:
            return cached

        s = str(naics).strip()
        matched_codes: list[str] = []

        # 1. Special government codes from BEA/QCEW unsuppression
        if s == "920002" or s == "928110":
            matched_codes = ["S00500"]
        elif s == "920001":
            matched_codes = (
                ["S00600", "S00101", "S00102"]
                if has_postal_491
                else ["S00600", "491000", "S00101", "S00102"]
            )
        elif s == "928120":
            matched_codes = ["S00600"]
        elif s in ("920011", "920012"):
            matched_codes = ["GSLGE", "GSLGH", "GSLGO", "S00201", "S00202", "S00203"]
        elif s.startswith("92"):
            matched_codes = ["GSLGO", "S00600", "S00201", "S00202", "S00203"]
        elif s in ("99", "999999"):
            # Handled after private sectors are mapped
            res = (np.empty(0, dtype=np.int64), np.empty(0, dtype=np.float64))
            self._cache[key] = res
            return res
        else:
            # 2. Longest prefix match against crosswalk
            for k in range(len(s), 1, -1):
                pref = s[:k]
                if pref in self.prefix_to_codes:
                    matched_codes = self.prefix_to_codes[pref]
                    break

            # 3. Parent/residual NAICS shorter than crosswalk prefixes (e.g. '62', '611', '31-33')
            if not matched_codes:
                expanded = _expand_naics_range(s)
                seen: set[str] = set()
                for exp_pref in expanded:
                    for cw_pref, dcode in self.all_prefixes:
                        if cw_pref.startswith(exp_pref) and dcode not in seen:
                            seen.add(dcode)
                            matched_codes.append(dcode)
                # Step up one digit if a 5-digit NAICS wasn't directly listed (e.g. 51731 -> 5173)
                if not matched_codes:
                    for k in range(len(s) - 1, 1, -1):
                        sub_p = s[:k]
                        for cw_pref, dcode in self.all_prefixes:
                            if cw_pref.startswith(sub_p) and dcode not in seen:
                                seen.add(dcode)
                                matched_codes.append(dcode)
                        if matched_codes:
                            break

        res = self._weights_for_codes(matched_codes)
        self._cache[key] = res
        return res


def map_county_naics_to_bea402(
    county_ind_df: pd.DataFrame,
    crosswalk_df: pd.DataFrame,
    national_sectors_df: pd.DataFrame,
    county_gdp_df: pd.DataFrame,
    county_macro_row: pd.Series | dict[str, Any],
    *,
    _mapper: _NAICSToBEAMapper | None = None,
) -> pd.DataFrame:
    """Map county/regional NAICS employment & labor income to all 402 BEA detail sectors.

    Reconciles industry Output and Value Added to BEA 2025 county GDP by 2-digit sector
    (`county_gdp_by_sector_nc_2025.parquet`) and total county GDP (`county_macro_nc_2025.parquet`),
    handles QCEW public education/hospital reclassification into BEA government accounts
    (`GSLGE`/`GSLGH`), and imputes zero-employment BEA housing (`531HSO`) and customs (`4200ID`).

    Args:
        county_ind_df: County (or multi-county) rows from ``county_industry_nc_2025.parquet``.
        crosswalk_df: BEA-to-NAICS crosswalk from ``bea_naics_crosswalk.parquet``.
        national_sectors_df: 402-row national sector table from ``national_sectors_2025.parquet``.
        county_gdp_df: County (or multi-county) rows from ``county_gdp_by_sector_nc_2025.parquet``.
        county_macro_row: Series or dict with county/region BEA macro aggregates (``gdp_2025_k``,
            ``personal_income_2025_k``, ``earnings_place_of_work_2025_k``, etc.).

    Returns:
        402-row DataFrame aligned strictly with ``national_sectors_df["code"]`` containing:
        ``code, name, summary_code, sector_group, naics2, employment, labor_income_usd,
        output_usd, value_added_usd, topi_usd, gos_usd``.
    """
    mapper = _mapper if _mapper is not None else _NAICSToBEAMapper(crosswalk_df, national_sectors_df)
    n = mapper.n_sectors
    code_to_idx = mapper.code_to_idx

    emp = np.zeros(n, dtype=np.float64)
    li = np.zeros(n, dtype=np.float64)
    unclass_emp = 0.0
    unclass_li = 0.0

    if not county_ind_df.empty:
        grouped = (
            county_ind_df.groupby("naics", sort=False)[["employment", "labor_income_usd"]]
            .sum()
            .reset_index()
        )
        has_postal_491 = bool(
            (grouped["naics"].astype(str).str.startswith("491") & (grouped["employment"] > 0.0)).any()
        )
        for row in grouped.itertuples(index=False):
            naics_code = str(row.naics).strip()
            e_val = float(row.employment)
            l_val = float(row.labor_income_usd)
            if e_val == 0.0 and l_val == 0.0:
                continue
            if naics_code in ("99", "999999"):
                unclass_emp += e_val
                unclass_li += l_val
                continue
            idxs, weights = mapper.resolve(naics_code, has_postal_491)
            if idxs.size > 0:
                emp[idxs] += e_val * weights
                li[idxs] += l_val * weights
            else:
                unclass_emp += e_val
                unclass_li += l_val

    # Distribute unclassified NAICS 99 proportionally across local private sectors (zero jobs lost)
    if unclass_emp > 0.0 or unclass_li > 0.0:
        priv_emp = np.where(mapper.private_mask, emp, 0.0)
        if float(priv_emp.sum()) > 0.0:
            w_priv = priv_emp / float(priv_emp.sum())
        else:
            nat_priv = np.where(mapper.private_mask, np.maximum(mapper.nat_emp, 0.0), 0.0)
            w_priv = nat_priv / float(nat_priv.sum())
        emp += unclass_emp * w_priv
        li += unclass_li * w_priv

    # Prepare 2-digit county GDP lookup (in USD)
    gdp_by_naics2: dict[str, float] = {}
    if not county_gdp_df.empty:
        g_agg = county_gdp_df.groupby("naics2", sort=False)["gdp_2025_k"].sum()
        gdp_by_naics2 = {str(k): max(0.0, float(v) * 1000.0) for k, v in g_agg.items()}

    macro_gdp_usd = max(0.0, float(county_macro_row["gdp_2025_k"]) * 1000.0)
    macro_pi_usd = max(0.0, float(county_macro_row["personal_income_2025_k"]) * 1000.0)

    # Reallocate QCEW public K-12/university overflow (61 -> GSLGE) and public hospital overflow
    # (622 -> GSLGH) so BEA private GDP accounts and BEA government accounts stay aligned.
    sec_groups = national_sectors_df["sector_group"].astype(str).tolist()
    naics2_arr = np.array(
        [SECTOR_GROUP_TO_GDP_NAICS2[g] for g in sec_groups],
        dtype=object,
    )

    if "61" in gdp_by_naics2 and "GSLGE" in code_to_idx:
        gdp_61 = gdp_by_naics2["61"]
        mask_61 = naics2_arr == "61"
        li_61 = float(li[mask_61].sum())
        if li_61 > 0.90 * gdp_61:
            excess_li = li_61 - 0.85 * gdp_61
            pub_edu_codes = [c for c in ("611100", "611A00", "611B00") if c in code_to_idx]
            pub_idxs = np.array([code_to_idx[c] for c in pub_edu_codes], dtype=np.int64)
            avail_li = float(li[pub_idxs].sum())
            if avail_li > 0.0 and excess_li > 0.0:
                transfer_li = min(excess_li, 0.98 * avail_li)
                frac = transfer_li / avail_li
                moved_emp = float((emp[pub_idxs] * frac).sum())
                moved_li = float((li[pub_idxs] * frac).sum())
                emp[pub_idxs] *= 1.0 - frac
                li[pub_idxs] *= 1.0 - frac
                gslge_idx = code_to_idx["GSLGE"]
                emp[gslge_idx] += moved_emp
                li[gslge_idx] += moved_li

    if "62" in gdp_by_naics2 and "622000" in code_to_idx and "GSLGH" in code_to_idx:
        gdp_62 = gdp_by_naics2["62"]
        mask_62 = naics2_arr == "62"
        li_62 = float(li[mask_62].sum())
        hosp_idx = code_to_idx["622000"]
        if li_62 > 0.92 * gdp_62 and li[hosp_idx] > 0.0:
            excess_li = min(li_62 - 0.86 * gdp_62, 0.92 * float(li[hosp_idx]))
            if excess_li > 0.0:
                frac = excess_li / float(li[hosp_idx])
                moved_emp = float(emp[hosp_idx]) * frac
                moved_li = float(li[hosp_idx]) * frac
                emp[hosp_idx] -= moved_emp
                li[hosp_idx] -= moved_li
                gslgh_idx = code_to_idx["GSLGH"]
                emp[gslgh_idx] += moved_emp
                li[gslgh_idx] += moved_li

    # Compute unscaled county output and value-added priors from employment & local wage productivity
    jobs_per_m_nat = national_sectors_df["jobs_per_million_output"].to_numpy(dtype=np.float64)
    va_per_out_nat = national_sectors_df["va_per_output"].to_numpy(dtype=np.float64)
    topi_per_out_nat = national_sectors_df["topi_per_output"].to_numpy(dtype=np.float64)

    out_per_job_nat = np.divide(
        1e6,
        jobs_per_m_nat,
        out=np.zeros(n, dtype=np.float64),
        where=jobs_per_m_nat > 0.0,
    )
    comp_per_job_nat = np.divide(
        mapper.nat_comp_usd,
        mapper.nat_emp,
        out=np.zeros(n, dtype=np.float64),
        where=mapper.nat_emp > 0.0,
    )
    local_li_per_job = np.divide(
        li,
        emp,
        out=np.zeros(n, dtype=np.float64),
        where=emp > 0.0,
    )
    wage_ratio = np.divide(
        local_li_per_job,
        comp_per_job_nat,
        out=np.ones(n, dtype=np.float64),
        where=(emp > 0.0) & (comp_per_job_nat > 0.0),
    )
    # Square-root productivity adjustment captures regional wage/capital intensity without noise blowup
    prod_adj = np.clip(np.sqrt(np.maximum(wage_ratio, 0.01)), 0.65, 1.80)
    output_raw = emp * out_per_job_nat * prod_adj
    va_raw = output_raw * va_per_out_nat

    # Impute zero-employment special BEA sectors: 531HSO (Owner-occupied housing) & 4200ID (Customs)
    us_gdp_usd = float(mapper.nat_va_usd.sum())
    us_pi_usd = us_gdp_usd * US_PI_TO_GDP_RATIO
    if "531HSO" in code_to_idx and us_gdp_usd > 0.0:
        hso_idx = code_to_idx["531HSO"]
        gdp_share = macro_gdp_usd / us_gdp_usd
        pi_share = macro_pi_usd / us_pi_usd if us_pi_usd > 0.0 else gdp_share
        hso_share = 0.5 * gdp_share + 0.5 * pi_share
        va_raw[hso_idx] = float(mapper.nat_va_usd[hso_idx]) * hso_share
        if va_per_out_nat[hso_idx] > 0.0:
            output_raw[hso_idx] = va_raw[hso_idx] / va_per_out_nat[hso_idx]

    if "4200ID" in code_to_idx:
        cid_idx = code_to_idx["4200ID"]
        mask_42_other = (naics2_arr == "42") & (np.arange(n) != cid_idx)
        nat_va_42_other = float(mapper.nat_va_usd[mask_42_other].sum())
        reg_va_42_other = float(va_raw[mask_42_other].sum())
        if nat_va_42_other > 0.0 and reg_va_42_other > 0.0:
            va_raw[cid_idx] = float(mapper.nat_va_usd[cid_idx]) * (
                reg_va_42_other / nat_va_42_other
            )
            if va_per_out_nat[cid_idx] > 0.0:
                output_raw[cid_idx] = va_raw[cid_idx] / va_per_out_nat[cid_idx]

    # Reconcile every 2-digit NAICS2 sector group to exact BEA 2025 county GDP
    output_usd = output_raw.copy()
    va_usd = va_raw.copy()

    if gdp_by_naics2:
        for n2, target_gdp in gdp_by_naics2.items():
            grp_mask = naics2_arr == n2
            if not np.any(grp_mask):
                continue
            if target_gdp <= 0.0:
                output_usd[grp_mask] = 0.0
                va_usd[grp_mask] = 0.0
                continue
            raw_va_sum = float(va_raw[grp_mask].sum())
            if raw_va_sum > 0.0:
                kappa = target_gdp / raw_va_sum
                output_usd[grp_mask] = output_raw[grp_mask] * kappa
                va_usd[grp_mask] = va_raw[grp_mask] * kappa
            else:
                # Tiny rural county where BEA reports positive GDP but CBP/QCEW had 0 cells
                pos_nat = grp_mask & (mapper.nat_va_usd > 0.0) & (va_per_out_nat > 0.0)
                nat_va_sum = float(mapper.nat_va_usd[pos_nat].sum())
                if nat_va_sum > 0.0:
                    va_alloc = target_gdp * (mapper.nat_va_usd[pos_nat] / nat_va_sum)
                    va_usd[pos_nat] = va_alloc
                    output_usd[pos_nat] = va_alloc / va_per_out_nat[pos_nat]
    elif macro_gdp_usd > 0.0 and float(va_raw.sum()) > 0.0:
        kappa = macro_gdp_usd / float(va_raw.sum())
        output_usd = output_raw * kappa
        va_usd = va_raw * kappa

    # Final tiny macro GDP alignment (ensures exact match to county_macro.gdp_2025_k)
    va_tot = float(va_usd.sum())
    if macro_gdp_usd > 0.0 and va_tot > 0.0:
        macro_scale = macro_gdp_usd / va_tot
        if abs(macro_scale - 1.0) > 1e-6 and 0.5 <= macro_scale <= 2.0:
            output_usd *= macro_scale
            va_usd *= macro_scale

    topi_usd = output_usd * topi_per_out_nat
    gos_usd = va_usd - li - topi_usd

    return pd.DataFrame(
        {
            "code": mapper.codes,
            "name": national_sectors_df["name"].astype(str).tolist(),
            "summary_code": national_sectors_df["summary_code"].astype(str).tolist(),
            "sector_group": sec_groups,
            "naics2": naics2_arr.tolist(),
            "employment": emp,
            "labor_income_usd": li,
            "output_usd": output_usd,
            "value_added_usd": va_usd,
            "topi_usd": topi_usd,
            "gos_usd": gos_usd,
        }
    )


def compute_slq_vector(
    reg_emp: np.ndarray,
    reg_output: np.ndarray,
    nat_emp: np.ndarray,
    nat_output: np.ndarray,
) -> np.ndarray:
    """Compute Simple Location Quotient (SLQ) across all 402 sectors.

    Uses employment shares for all sectors with positive national employment and output
    shares for zero-employment BEA sectors (``531HSO`` owner-occupied housing, ``4200ID``).
    """
    reg_emp_arr = np.asarray(reg_emp, dtype=np.float64)
    reg_out_arr = np.asarray(reg_output, dtype=np.float64)
    nat_emp_arr = np.asarray(nat_emp, dtype=np.float64)
    nat_out_arr = np.asarray(nat_output, dtype=np.float64)
    if not (reg_emp_arr.shape == reg_out_arr.shape == nat_emp_arr.shape == nat_out_arr.shape):
        raise ValueError("All SLQ input arrays must share identical shapes.")
    if not (
        np.all(np.isfinite(reg_emp_arr))
        and np.all(np.isfinite(reg_out_arr))
        and np.all(np.isfinite(nat_emp_arr))
        and np.all(np.isfinite(nat_out_arr))
    ):
        raise ValueError("SLQ input arrays must contain only finite entries.")

    reg_emp_pos = np.maximum(reg_emp_arr, 0.0)
    reg_out_pos = np.maximum(reg_out_arr, 0.0)
    nat_emp_pos = np.maximum(nat_emp_arr, 0.0)
    nat_out_pos = np.maximum(nat_out_arr, 0.0)

    reg_emp_tot = float(reg_emp_pos.sum())
    nat_emp_tot = float(nat_emp_pos.sum())
    reg_out_tot = float(reg_out_pos.sum())
    nat_out_tot = float(nat_out_pos.sum())

    slq = np.zeros_like(reg_emp_pos, dtype=np.float64)
    has_nat_emp = nat_emp_pos > 0.0

    if reg_emp_tot > 0.0 and nat_emp_tot > 0.0:
        reg_share = reg_emp_pos / reg_emp_tot
        nat_share = nat_emp_pos / nat_emp_tot
        slq = np.divide(reg_share, nat_share, out=slq, where=has_nat_emp & (nat_share > 0.0))

    zero_nat_emp = (~has_nat_emp) & (nat_out_pos > 0.0)
    if reg_out_tot > 0.0 and nat_out_tot > 0.0 and np.any(zero_nat_emp):
        reg_out_share = reg_out_pos / reg_out_tot
        nat_out_share = nat_out_pos / nat_out_tot
        slq[zero_nat_emp] = np.divide(
            reg_out_share[zero_nat_emp],
            nat_out_share[zero_nat_emp],
            out=np.zeros(int(zero_nat_emp.sum()), dtype=np.float64),
            where=nat_out_share[zero_nat_emp] > 0.0,
        )

    return np.maximum(slq, 0.0)


def compute_rpc_from_lq(
    method: RPCMethod,
    slq: np.ndarray,
    reg_supply: np.ndarray,
    reg_demand: np.ndarray,
    reg_total_emp: float,
    nat_total_emp: float,
    flq_delta: float = 0.25,
) -> np.ndarray:
    """Compute length-402 RPC vector in ``[0, 1]`` for ``slq``, ``flq``, or ``aflq``.

    - ``slq``: ``min(1.0, SLQ_i)``
    - ``flq``: Flegg Location Quotient ``min(1.0, lambda* * SLQ_i, S_i^r / D_i^r)`` where
      ``lambda* = [log2(1 + E^r / E^US)]^delta`` (Flegg, Webber & Elliott 1995).
    - ``aflq``: Augmented FLQ adding the regional specialization factor ``log2(1 + SLQ_i)``
      when ``SLQ_i > 1`` (Flegg & Webber 2000), capped at ``min(1.0, S_i^r / D_i^r)``.
    """
    slq_arr = np.asarray(slq, dtype=np.float64)
    if not np.all(np.isfinite(slq_arr)):
        raise ValueError("slq must contain only finite entries.")
    slq_pos = np.maximum(slq_arr, 0.0)

    if method == "slq":
        return np.clip(np.minimum(1.0, slq_pos), 0.0, 1.0)

    if not math.isfinite(flq_delta) or not (0.0 <= float(flq_delta) < 1.0):
        raise ValueError(f"flq_delta must lie in [0.0, 1.0), got {flq_delta}")
    if not math.isfinite(reg_total_emp) or not math.isfinite(nat_total_emp):
        raise ValueError("reg_total_emp and nat_total_emp must be finite.")
    reg_supply_arr = np.asarray(reg_supply, dtype=np.float64)
    reg_demand_arr = np.asarray(reg_demand, dtype=np.float64)
    if not (slq_pos.shape == reg_supply_arr.shape == reg_demand_arr.shape):
        raise ValueError("slq, reg_supply, and reg_demand must share identical shapes.")
    if not np.all(np.isfinite(reg_supply_arr)) or not np.all(np.isfinite(reg_demand_arr)):
        raise ValueError("reg_supply and reg_demand must contain only finite entries.")

    if reg_total_emp <= 0.0 or nat_total_emp <= 0.0:
        return np.zeros_like(slq_pos, dtype=np.float64)

    emp_ratio = min(1.0, max(0.0, float(reg_total_emp) / float(nat_total_emp)))
    lam_star = float(np.log2(1.0 + emp_ratio)) ** float(flq_delta)

    # Supply-demand pooling upper bound: region cannot self-supply more than S_i^r / D_i^r
    sd_cap = np.divide(
        reg_supply_arr,
        reg_demand_arr,
        out=np.zeros_like(reg_supply_arr, dtype=np.float64),
        where=reg_demand_arr > 0.0,
    )
    sd_cap = np.minimum(1.0, np.maximum(sd_cap, 0.0))

    if method == "flq":
        raw = lam_star * slq_pos
        return np.clip(np.minimum(raw, sd_cap), 0.0, 1.0)

    if method == "aflq":
        spec_factor = np.where(slq_pos > 1.0, np.log2(1.0 + slq_pos), 1.0)
        raw = lam_star * slq_pos * spec_factor
        return np.clip(np.minimum(raw, sd_cap), 0.0, 1.0)

    raise ValueError(f"compute_rpc_from_lq does not handle method={method!r}")


def compute_flq_matrix(
    slq: np.ndarray,
    reg_total_emp: float,
    nat_total_emp: float,
    *,
    flq_delta: float = 0.25,
    augmented: bool = False,
) -> np.ndarray:
    """Compute exact 2D cell-specific Flegg-Webber (1997, 2000) FLQ / AFLQ matrix.

    Implements the classical Cross-Industry Location Quotient formulation:
    - ``CILQ[i, j] = SLQ[i] / SLQ[j]`` for ``i != j`` (``0`` if ``SLQ[i] == 0``;
      ``1`` if ``SLQ[j] == 0`` and ``SLQ[i] > 0``).
    - ``FLQ[i, j] = min(1.0, CILQ[i, j] * lambda*)`` for ``i != j`` and
      ``FLQ[i, i] = min(1.0, SLQ[i] * lambda*)`` on the diagonal, where
      ``lambda* = [log2(1 + E^r / E^US)]^delta``.
    - When ``augmented=True`` (Flegg & Webber 2000 AFLQ), multiplies column ``j``
      by ``log2(1 + SLQ[j])`` whenever ``SLQ[j] > 1``, capped at ``1.0``.

    Use this alongside OpenSAM's supply-demand-constrained commodity-row RPC
    estimator (``compute_rpc_from_lq``) for direct methodological comparison with
    classical cell-level FLQ/AFLQ regionalization.
    """
    if not math.isfinite(flq_delta) or not (0.0 <= float(flq_delta) < 1.0):
        raise ValueError(f"flq_delta must lie in [0.0, 1.0), got {flq_delta}")
    if not math.isfinite(reg_total_emp) or not math.isfinite(nat_total_emp):
        raise ValueError("reg_total_emp and nat_total_emp must be finite.")

    raw_s = np.asarray(slq, dtype=np.float64)
    if not np.all(np.isfinite(raw_s)):
        raise ValueError("slq must contain only finite entries.")
    s = np.maximum(raw_s, 0.0)
    n = s.size
    if n == 0 or reg_total_emp <= 0.0 or nat_total_emp <= 0.0:
        return np.zeros((n, n), dtype=np.float64)

    emp_ratio = min(1.0, max(0.0, float(reg_total_emp) / float(nat_total_emp)))
    lam_star = float(np.log2(1.0 + emp_ratio)) ** float(flq_delta)

    cilq = np.divide(
        s[:, None],
        s[None, :],
        out=np.zeros((n, n), dtype=np.float64),
        where=s[None, :] > 0.0,
    )
    # When purchasing sector j has zero baseline presence (SLQ_j == 0), fall back to SLQ_i
    zero_col = s <= 0.0
    if np.any(zero_col):
        cilq[:, zero_col] = s[:, None]

    flq_mat = cilq * lam_star
    np.fill_diagonal(flq_mat, s * lam_star)

    if augmented:
        col_spec = np.where(s > 1.0, np.log2(1.0 + s), 1.0)
        flq_mat = flq_mat * col_spec[None, :]

    return np.clip(flq_mat, 0.0, 1.0)


@dataclass
class RegionalModelData:
    """Complete regionalized 402-sector I-O model and SAM household calibration data.

    Directly consumed by ``sam.py`` (Type I / Type SAM closure, fiscal, supply-chain paths,
    uncertainty) and ``mrio.py`` (multi-county spillovers).
    """

    fips_list: list[str]
    constituent_fips: list[str]
    region_name: str
    state_abbr: str
    rpc_method: RPCMethod
    flq_delta: float
    beta_scale: float

    codes: list[str]
    sector_names: list[str]
    sector_groups: list[str]
    sectors_df: pd.DataFrame

    # Regionalized I-O matrices (402 x 402) and RPC vector (402,)
    rpc: np.ndarray
    A_dom_nat: np.ndarray
    A_reg: np.ndarray
    L_type_i: np.ndarray
    spectral_radius: float

    # Regional 402-sector accounts (USD and jobs)
    output: np.ndarray
    value_added: np.ndarray
    labor_income: np.ndarray
    employment: np.ndarray
    gross_demand: np.ndarray

    # Regionalized direct economic coefficient vectors (length 402)
    jobs_per_million_output: np.ndarray
    jobs_per_dollar_output: np.ndarray
    labor_income_per_output: np.ndarray
    va_per_output: np.ndarray
    topi_per_output: np.ndarray
    pce_shares: np.ndarray
    regional_pce_vector: np.ndarray

    # Regional macro & household SAM closure parameters
    gdp_usd: float
    personal_income_usd: float
    population: float
    earnings_place_of_work_usd: float
    effective_social_ins_rate: float
    commuting_retention_rate: float
    household_bracket_names: list[str]
    household_bracket_counts: np.ndarray
    household_bracket_shares: np.ndarray
    household_income_shares: np.ndarray
    median_household_income: float
    total_households: float
    agg_household_income_usd: float
    data_vintages: dict[str, str] = field(default_factory=dict)

    def sector_index(self, code: str) -> int:
        """Return zero-based index for a BEA 402 detail sector code."""
        try:
            return self.codes.index(code)
        except ValueError as exc:
            raise KeyError(f"Unknown BEA detail sector code: {code!r}") from exc

    def type_i_output_multipliers(self) -> np.ndarray:
        """Return length-402 Type I output multipliers ``1^T L_type_i``."""
        return self.L_type_i.sum(axis=0)

    def type_i_employment_multipliers(self) -> np.ndarray:
        """Return length-402 Type I employment multipliers."""
        tot_jobs = self.jobs_per_dollar_output @ self.L_type_i
        return np.divide(
            tot_jobs,
            self.jobs_per_dollar_output,
            out=np.zeros_like(tot_jobs),
            where=self.jobs_per_dollar_output > 0.0,
        )


@dataclass
class _LoadedStateTables:
    """Cached raw county tables and artifact metadata for one built US state / DC."""

    state_abbr: str
    state_prefix: str
    ind_df: pd.DataFrame
    gdp_df: pd.DataFrame
    macro_df: pd.DataFrame
    hh_df: pd.DataFrame
    comm_df: pd.DataFrame
    ind_path: Path | None = None
    report_path: Path | None = None
    data_vintages: dict[str, str] = field(default_factory=dict)


@dataclass
class _StatePrecomputed:
    """Cached per-state (or multi-state union) county x 402-sector accounts & distances."""

    state_prefix: str
    state_abbr: str
    county_fips: list[str]
    fips_to_pos: dict[str, int]
    county_names: list[str]
    dist_km: np.ndarray  # (R, R)
    betas: np.ndarray  # (402,)
    supply_matrix: np.ndarray  # (R, 402) USD
    demand_matrix: np.ndarray  # (R, 402) USD
    emp_matrix: np.ndarray  # (R, 402) jobs
    li_matrix: np.ndarray  # (R, 402) USD
    va_matrix: np.ndarray  # (R, 402) USD
    rous_supply: np.ndarray  # (402,) USD
    rous_demand: np.ndarray  # (402,) USD
    gravity_cache: dict[float, tuple[np.ndarray, np.ndarray]] = field(default_factory=dict)


def _normalize_state_key(state_or_fips: str) -> tuple[str, str]:
    """Normalize a 2-letter USPS abbr (e.g. 'TN') or 2/5-digit FIPS ('47'/'47093') -> (abbr, prefix)."""
    raw = str(state_or_fips).strip()
    if not raw:
        raise ValueError("State identifier cannot be empty.")
    upper = raw.upper()
    if upper in ABBR_TO_STATE_FIPS:
        return upper, ABBR_TO_STATE_FIPS[upper]
    digits = raw.zfill(2) if len(raw) <= 2 else raw.zfill(5)[:2]
    if digits in STATE_FIPS_TO_ABBR:
        return STATE_FIPS_TO_ABBR[digits], digits
    raise ValueError(
        f"Unsupported state identifier {state_or_fips!r}. "
        "Expected a 2-letter US state/DC code or 2-digit/5-digit FIPS."
    )


def _pick_newest_artifact(directory: Path, pattern: str) -> Path | None:
    """Return the newest matching artifact path (preferring highest year suffix) or None."""
    matches = sorted(directory.glob(pattern))
    return matches[-1] if matches else None


class Regionalizer:
    """Builds regionalized 402-sector I-O models and MRIO trade tensors across all built US states."""

    def __init__(
        self,
        national_io: NationalIOModel | None = None,
        *,
        crosswalk_path: Path = BEA_NAICS_CROSSWALK_PARQUET,
        county_industry_path: Path = COUNTY_INDUSTRY_PARQUET,
        county_gdp_path: Path = COUNTY_GDP_BY_SECTOR_PARQUET,
        county_macro_path: Path = COUNTY_MACRO_PARQUET,
        county_households_path: Path = COUNTY_HOUSEHOLDS_PARQUET,
        county_commuting_path: Path = COUNTY_COMMUTING_PARQUET,
        county_geo_path: Path = COUNTY_GEO_PARQUET,
        processed_dir: Path | None = None,
        state_registry_path: Path | None = None,
    ) -> None:
        self.nat = national_io if national_io is not None else NationalIOModel(year=2025)
        self.crosswalk_df = _read_parquet(crosswalk_path)
        self.county_geo_df = _read_parquet(county_geo_path)
        self.county_geo_df["fips"] = self.county_geo_df["fips"].astype(str).str.zfill(5)

        self._processed_dir: Path = (
            processed_dir if processed_dir is not None else PROCESSED_DIR
        )
        self._state_registry_path: Path = (
            state_registry_path
            if state_registry_path is not None
            else (
                self._processed_dir / "state_registry.json"
                if processed_dir is not None
                else STATE_REGISTRY_JSON
            )
        )
        self._nc_override_paths: dict[str, Path] = {
            "industry": county_industry_path,
            "gdp_by_sector": county_gdp_path,
            "macro": county_macro_path,
            "households": county_households_path,
            "commuting": county_commuting_path,
            "report": COUNTY_UNSUPPRESS_REPORT_JSON,
        }
        self._has_custom_nc_paths: bool = any(
            (
                county_industry_path != COUNTY_INDUSTRY_PARQUET,
                county_gdp_path != COUNTY_GDP_BY_SECTOR_PARQUET,
                county_macro_path != COUNTY_MACRO_PARQUET,
                county_households_path != COUNTY_HOUSEHOLDS_PARQUET,
                county_commuting_path != COUNTY_COMMUTING_PARQUET,
            )
        )

        self._mapper = _NAICSToBEAMapper(self.crosswalk_df, self.nat.sectors_df)

        # National USD reference vectors (NPZ stores millions of 2025 USD)
        self._nat_x_usd = self.nat.x * 1e6
        self._nat_va_usd = self.nat.va * 1e6
        self._nat_pce_usd = np.maximum(self.nat.pce, 0.0) * 1e6
        self._nat_fd_other_usd = np.maximum(self.nat.fd_dom - self.nat.pce, 0.0) * 1e6
        self._nat_gross_demand_usd = (
            self.nat.A_dom @ self._nat_x_usd + self._nat_pce_usd + self._nat_fd_other_usd
        )
        self._nat_emp = self.nat.sectors_df["national_employment"].to_numpy(dtype=np.float64)
        self._nat_gdp_usd = float(self._nat_va_usd.sum())
        self._nat_pi_usd = self._nat_gdp_usd * US_PI_TO_GDP_RATIO
        pce_sum = float(self._nat_pce_usd.sum())
        self._pce_shares = (
            self._nat_pce_usd / pce_sum if pce_sum > 0.0 else np.zeros_like(self._nat_pce_usd)
        )
        self._betas = sector_distance_decay(
            self.nat.codes, self.nat.sectors_df["sector_group"].astype(str).tolist()
        )

        # Multi-state lazy cache containers (backwards-compatible merged views updated on load_state)
        self._loaded_states: dict[str, _LoadedStateTables] = {}
        self._state_cache: dict[str, _StatePrecomputed] = {}

        self.county_ind_df = pd.DataFrame(columns=["fips", "naics", "employment", "labor_income_usd"])
        self.county_gdp_df = pd.DataFrame(columns=["fips", "naics2", "gdp_2025_k"])
        self.county_macro_df = pd.DataFrame(columns=["fips", "name"])
        self.county_hh_df = pd.DataFrame(columns=["fips"])
        self.county_comm_df = pd.DataFrame(columns=["work_fips", "home_fips"])
        self._macro_by_fips = self.county_macro_df.set_index("fips")
        self._hh_by_fips = self.county_hh_df.set_index("fips")
        self._ind_by_fips: dict[str, pd.DataFrame] = {}
        self._gdp_by_fips: dict[str, pd.DataFrame] = {}

        # Eagerly load NC if present (100% backwards-compatible with v0.1 tests & direct attrs)
        if self._has_custom_nc_paths or "NC" in self.list_available_states():
            self.load_state("NC")

    def _read_state_registry(self) -> dict[str, dict[str, Any]]:
        """Read ``state_registry.json`` if present, returning the ``states`` mapping."""
        if not self._state_registry_path.exists():
            return {}
        try:
            raw = json.loads(self._state_registry_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        states = raw.get("states", {})
        return states if isinstance(states, dict) else {}

    def _resolve_artifact_path(self, raw_path: str | Path) -> Path:
        p = Path(raw_path)
        if p.is_absolute():
            return p
        # Resolve relative to repo root first, then processed_dir parent fallback
        candidate = ROOT_DIR / p
        if candidate.exists():
            return candidate
        alt = self._processed_dir / p.name
        return alt if alt.exists() else candidate

    def _resolve_state_artifacts(
        self,
        state_abbr: str,
    ) -> tuple[dict[str, Path], dict[str, str]]:
        """Resolve all 5 required parquet artifacts + report path for a state."""
        st, _ = _normalize_state_key(state_abbr)
        st_low = st.lower()

        if st == "NC" and self._has_custom_nc_paths:
            return dict(self._nc_override_paths), {}

        registry = self._read_state_registry()
        entry = registry.get(st)
        vintages: dict[str, str] = {}
        paths: dict[str, Path] = {}

        if isinstance(entry, dict):
            raw_v = entry.get("data_vintages", {})
            if isinstance(raw_v, dict):
                vintages = {str(k): str(v) for k, v in raw_v.items()}
            art = entry.get("artifacts", {})
            if isinstance(art, dict):
                for key in ("industry", "gdp_by_sector", "macro", "households", "commuting", "report"):
                    if art.get(key):
                        paths[key] = self._resolve_artifact_path(art[key])

        # Fill any missing paths from processed_dir naming conventions (supports 2025 & 2024)
        fallback_patterns = {
            "industry": (f"county_industry_{st_low}_2025.parquet", f"county_industry_{st_low}_*.parquet"),
            "gdp_by_sector": (
                f"county_gdp_by_sector_{st_low}_2025.parquet",
                f"county_gdp_by_sector_{st_low}_*.parquet",
            ),
            "macro": (f"county_macro_{st_low}_2025.parquet", f"county_macro_{st_low}_*.parquet"),
            "households": (
                f"county_households_{st_low}_2024.parquet",
                f"county_households_{st_low}_*.parquet",
            ),
            "commuting": (
                f"county_commuting_{st_low}_2024.parquet",
                f"county_commuting_{st_low}_*.parquet",
            ),
            "report": (
                f"county_unsuppress_report_{st_low}.json",
                f"county_unsuppress_report_{st_low}*.json",
            ),
        }
        for key, (preferred, glob_pat) in fallback_patterns.items():
            if key in paths and paths[key].exists():
                continue
            cand = self._processed_dir / preferred
            if cand.exists():
                paths[key] = cand
            else:
                found = _pick_newest_artifact(self._processed_dir, glob_pat)
                if found is not None:
                    paths[key] = found

        return paths, vintages

    def list_available_states(self) -> list[str]:
        """Return sorted 2-letter USPS abbreviations of all built states ready for modeling."""
        candidates: set[str] = set(self._loaded_states.keys())
        registry = self._read_state_registry()
        for st in registry:
            upper = str(st).strip().upper()
            if upper in ABBR_TO_STATE_FIPS:
                candidates.add(upper)

        if self._processed_dir.exists():
            for p in self._processed_dir.glob("county_macro_*_*.parquet"):
                parts = p.stem.split("_")
                # Expected stem: county_macro_{st}_{year}
                if len(parts) >= 4:
                    st = parts[2].upper()
                    if st in ABBR_TO_STATE_FIPS:
                        candidates.add(st)

        required = ("industry", "gdp_by_sector", "macro", "households", "commuting")
        available: list[str] = []
        for st in sorted(candidates):
            if st in self._loaded_states:
                available.append(st)
                continue
            paths, _ = self._resolve_state_artifacts(st)
            if all(k in paths and paths[k].exists() for k in required):
                available.append(st)
        return available

    def load_state(self, state_abbr: str) -> _LoadedStateTables:
        """Lazily load and cache all county tables for ``state_abbr`` (2-letter code or FIPS)."""
        st, prefix = _normalize_state_key(state_abbr)
        cached = self._loaded_states.get(st)
        if cached is not None:
            return cached

        paths, vintages = self._resolve_state_artifacts(st)
        required = ("industry", "gdp_by_sector", "macro", "households", "commuting")
        missing = [k for k in required if k not in paths or not paths[k].exists()]
        if missing:
            avail = self.list_available_states()
            raise FileNotFoundError(
                f"State {st!r} (FIPS {prefix}) is not built on disk (missing artifacts: {missing}). "
                f"Built states available: {avail}. "
                f"Run `opensam fetch --state {st}` or "
                f"`opensam.ingest.us_fetcher.fetch_and_build_state({st!r})` to build it."
            )

        ind_df = _read_parquet(paths["industry"])
        gdp_df = _read_parquet(paths["gdp_by_sector"])
        macro_df = _read_parquet(paths["macro"])
        hh_df = _read_parquet(paths["households"])
        comm_df = _read_parquet(paths["commuting"])

        for df, col in (
            (ind_df, "fips"),
            (gdp_df, "fips"),
            (macro_df, "fips"),
            (hh_df, "fips"),
        ):
            df[col] = df[col].astype(str).str.zfill(5)
        comm_df["work_fips"] = comm_df["work_fips"].astype(str).str.zfill(5)
        comm_df["home_fips"] = comm_df["home_fips"].astype(str).str.zfill(5)

        report_p = paths.get("report")
        loaded = _LoadedStateTables(
            state_abbr=st,
            state_prefix=prefix,
            ind_df=ind_df,
            gdp_df=gdp_df,
            macro_df=macro_df,
            hh_df=hh_df,
            comm_df=comm_df,
            ind_path=paths["industry"],
            report_path=report_p if (report_p is not None and report_p.exists()) else None,
            data_vintages=vintages,
        )
        self._loaded_states[st] = loaded

        # Merge into backwards-compatible unified DataFrames & lookup indexes
        if len(self._loaded_states) == 1:
            self.county_ind_df = ind_df
            self.county_gdp_df = gdp_df
            self.county_macro_df = macro_df
            self.county_hh_df = hh_df
            self.county_comm_df = comm_df
        else:
            self.county_ind_df = pd.concat([self.county_ind_df, ind_df], ignore_index=True)
            self.county_gdp_df = pd.concat([self.county_gdp_df, gdp_df], ignore_index=True)
            self.county_macro_df = (
                pd.concat([self.county_macro_df, macro_df], ignore_index=True)
                .drop_duplicates(subset=["fips"], keep="last")
                .reset_index(drop=True)
            )
            self.county_hh_df = (
                pd.concat([self.county_hh_df, hh_df], ignore_index=True)
                .drop_duplicates(subset=["fips"], keep="last")
                .reset_index(drop=True)
            )
            self.county_comm_df = pd.concat([self.county_comm_df, comm_df], ignore_index=True)

        self._macro_by_fips = self.county_macro_df.set_index("fips")
        self._hh_by_fips = self.county_hh_df.set_index("fips")
        for k, grp in ind_df.groupby("fips", sort=False):
            self._ind_by_fips[str(k)] = grp
        for k, grp in gdp_df.groupby("fips", sort=False):
            self._gdp_by_fips[str(k)] = grp

        return loaded

    def ensure_states_loaded(self, fips_list: Sequence[str]) -> list[str]:
        """Ensure all states referenced by 5-digit FIPS codes are loaded; return state abbrs."""
        state_abbrs: list[str] = []
        for raw_f in fips_list:
            cleaned = str(raw_f).strip().zfill(5)
            st, _ = _normalize_state_key(cleaned[:2])
            if st not in state_abbrs:
                self.load_state(st)
                state_abbrs.append(st)
        return state_abbrs

    def get_state_report_path(self, state_abbr: str) -> Path | None:
        """Return path to ``county_unsuppress_report_{st}.json`` for a built state if present."""
        st, _ = _normalize_state_key(state_abbr)
        if st in self._loaded_states:
            return self._loaded_states[st].report_path
        paths, _ = self._resolve_state_artifacts(st)
        p = paths.get("report")
        return p if (p is not None and p.exists()) else None

    def get_state_industry_path(self, state_abbr: str) -> Path | None:
        """Return path to ``county_industry_{st}_*.parquet`` for a built state if present."""
        st, _ = _normalize_state_key(state_abbr)
        if st in self._loaded_states:
            return self._loaded_states[st].ind_path
        paths, _ = self._resolve_state_artifacts(st)
        p = paths.get("industry")
        return p if (p is not None and p.exists()) else None

    def available_counties(self, state: str | None = None) -> pd.DataFrame:
        """Return available county & statewide FIPS metadata across one or all built states."""
        cols = ["fips", "state_abbr", "name", "gdp_2025_k", "personal_income_2025_k", "population_2025"]
        if state is not None:
            st, _ = _normalize_state_key(state)
            target_states = [st]
        else:
            target_states = self.list_available_states()

        frames: list[pd.DataFrame] = []
        for st in target_states:
            if st in self._loaded_states:
                m_df = self._loaded_states[st].macro_df
            else:
                paths, _ = self._resolve_state_artifacts(st)
                macro_path = paths.get("macro")
                if macro_path is None or not macro_path.exists():
                    continue
                m_df = _read_parquet(macro_path)
                m_df["fips"] = m_df["fips"].astype(str).str.zfill(5)
            sub = m_df[["fips", "name", "gdp_2025_k", "personal_income_2025_k", "population_2025"]].copy()
            sub.insert(1, "state_abbr", st)
            frames.append(sub)

        if not frames:
            return pd.DataFrame(columns=cols)
        return (
            pd.concat(frames, ignore_index=True)
            .drop_duplicates(subset=["fips"], keep="last")
            .sort_values("fips")
            .reset_index(drop=True)[cols]
        )

    def _compute_regional_gross_demand(
        self,
        output_usd: np.ndarray,
        gdp_usd: float,
        pi_usd: float,
    ) -> np.ndarray:
        """Compute length-402 regional gross commodity demand ``D^r`` in USD.

        ``D^r = A_dom_nat @ x^r + w_pce^r * PCE_US + w_gdp^r * max(0, FD_dom_US - PCE_US)``
        where ``A_dom_nat = D @ U_dom_nat @ diag(x_nat)^(-1)`` satisfies exact national
        supply-demand balance ``A_dom_nat @ x_US + FD_dom_US = x_US``.
        """
        interm = self.nat.A_dom @ output_usd
        w_pce = max(0.0, pi_usd) / self._nat_pi_usd if self._nat_pi_usd > 0.0 else 0.0
        w_gdp = max(0.0, gdp_usd) / self._nat_gdp_usd if self._nat_gdp_usd > 0.0 else 0.0
        demand = interm + w_pce * self._nat_pce_usd + w_gdp * self._nat_fd_other_usd
        return np.maximum(demand, 0.0)

    def _distance_matrix_for_counties(self, county_fips: Sequence[str]) -> np.ndarray:
        """Compute inter-county distance matrix, gracefully handling BEA combined counties."""
        geo_df = self.county_geo_df
        geo_set = set(geo_df["fips"].astype(str))
        missing = [f for f in county_fips if f not in geo_set]
        if missing:
            extra_rows: list[dict[str, Any]] = []
            master_path = self._processed_dir / "us_counties_master_2025.parquet"
            master_idx: pd.DataFrame | None = None
            if master_path.exists():
                m_df = _read_parquet(master_path)
                m_df["fips"] = m_df["fips"].astype(str).str.zfill(5)
                master_idx = m_df.drop_duplicates(subset=["fips"]).set_index("fips")
            for f in missing:
                if master_idx is not None and f in master_idx.index:
                    row = master_idx.loc[f]
                    extra_rows.append(
                        {
                            "fips": f,
                            "state_abbr": STATE_FIPS_TO_ABBR.get(f[:2], "US"),
                            "lat": float(row["lat"]),
                            "lon": float(row["lon"]),
                            "land_area_sqmi": max(1.0, float(row["land_area_sqmi"])),
                        }
                    )
                else:
                    st_geo = geo_df[geo_df["fips"].str.startswith(f[:2])]
                    lat = float(st_geo["lat"].mean()) if not st_geo.empty else 39.0
                    lon = float(st_geo["lon"].mean()) if not st_geo.empty else -98.0
                    area = float(st_geo["land_area_sqmi"].median()) if not st_geo.empty else 500.0
                    extra_rows.append(
                        {
                            "fips": f,
                            "state_abbr": STATE_FIPS_TO_ABBR.get(f[:2], "US"),
                            "lat": lat,
                            "lon": lon,
                            "land_area_sqmi": max(1.0, area),
                        }
                    )
            geo_df = pd.concat([geo_df, pd.DataFrame(extra_rows)], ignore_index=True)
        return compute_distance_matrix(geo_df, county_fips)

    def _get_state_precomputed(self, state_prefix: str = "37") -> _StatePrecomputed:
        """Build and cache county supply/demand matrices & Gazetteer distances for one state."""
        prefix = str(state_prefix).strip().zfill(2)
        cached = self._state_cache.get(prefix)
        if cached is not None:
            return cached

        st_abbr = STATE_FIPS_TO_ABBR.get(prefix)
        if st_abbr is None:
            raise ValueError(f"Unknown state FIPS prefix {state_prefix!r}")
        loaded = self.load_state(st_abbr)

        state_macro = loaded.macro_df[
            loaded.macro_df["fips"].str.startswith(prefix)
            & (~loaded.macro_df["fips"].str.endswith("000"))
        ].sort_values("fips")
        if state_macro.empty:
            raise ValueError(f"No county records found for state prefix {prefix!r} ({st_abbr})")

        county_fips = list(dict.fromkeys(state_macro["fips"].tolist()))
        county_names = [str(self._macro_by_fips.loc[f, "name"]) for f in county_fips]
        r = len(county_fips)
        n = len(self.nat.codes)

        supply_mat = np.zeros((r, n), dtype=np.float64)
        demand_mat = np.zeros((r, n), dtype=np.float64)
        emp_mat = np.zeros((r, n), dtype=np.float64)
        li_mat = np.zeros((r, n), dtype=np.float64)
        va_mat = np.zeros((r, n), dtype=np.float64)

        empty_ind = loaded.ind_df.iloc[0:0]
        empty_gdp = loaded.gdp_df.iloc[0:0]

        for idx, fips in enumerate(county_fips):
            ind_df = self._ind_by_fips.get(fips, empty_ind)
            gdp_df = self._gdp_by_fips.get(fips, empty_gdp)
            m_row = self._macro_by_fips.loc[fips]
            mapped = map_county_naics_to_bea402(
                ind_df,
                self.crosswalk_df,
                self.nat.sectors_df,
                gdp_df,
                m_row,
                _mapper=self._mapper,
            )
            out_v = mapped["output_usd"].to_numpy(dtype=np.float64)
            supply_mat[idx] = out_v
            emp_mat[idx] = mapped["employment"].to_numpy(dtype=np.float64)
            li_mat[idx] = mapped["labor_income_usd"].to_numpy(dtype=np.float64)
            va_mat[idx] = mapped["value_added_usd"].to_numpy(dtype=np.float64)
            demand_mat[idx] = self._compute_regional_gross_demand(
                out_v,
                gdp_usd=float(m_row["gdp_2025_k"]) * 1000.0,
                pi_usd=float(m_row["personal_income_2025_k"]) * 1000.0,
            )

        dist_km = self._distance_matrix_for_counties(county_fips)
        rous_supply = np.maximum(self._nat_x_usd - supply_mat.sum(axis=0), 0.0)
        rous_demand = np.maximum(self._nat_gross_demand_usd - demand_mat.sum(axis=0), 0.0)

        pre = _StatePrecomputed(
            state_prefix=prefix,
            state_abbr=st_abbr,
            county_fips=county_fips,
            fips_to_pos={f: i for i, f in enumerate(county_fips)},
            county_names=county_names,
            dist_km=dist_km,
            betas=self._betas,
            supply_matrix=supply_mat,
            demand_matrix=demand_mat,
            emp_matrix=emp_mat,
            li_matrix=li_mat,
            va_matrix=va_mat,
            rous_supply=rous_supply,
            rous_demand=rous_demand,
        )
        self._state_cache[prefix] = pre
        return pre

    def _get_states_precomputed(self, state_prefixes: Sequence[str]) -> _StatePrecomputed:
        """Return precomputed accounts for one state or a multi-state union of counties."""
        sorted_prefixes = tuple(sorted({str(p).strip().zfill(2) for p in state_prefixes}))
        if not sorted_prefixes:
            raise ValueError("state_prefixes must not be empty.")
        if len(sorted_prefixes) == 1:
            return self._get_state_precomputed(sorted_prefixes[0])

        cache_key = "+".join(sorted_prefixes)
        cached = self._state_cache.get(cache_key)
        if cached is not None:
            return cached

        pres = [self._get_state_precomputed(p) for p in sorted_prefixes]
        county_fips: list[str] = []
        county_names: list[str] = []
        for p_obj in pres:
            county_fips.extend(p_obj.county_fips)
            county_names.extend(p_obj.county_names)

        supply_mat = np.vstack([p_obj.supply_matrix for p_obj in pres])
        demand_mat = np.vstack([p_obj.demand_matrix for p_obj in pres])
        emp_mat = np.vstack([p_obj.emp_matrix for p_obj in pres])
        li_mat = np.vstack([p_obj.li_matrix for p_obj in pres])
        va_mat = np.vstack([p_obj.va_matrix for p_obj in pres])
        dist_km = self._distance_matrix_for_counties(county_fips)
        rous_supply = np.maximum(self._nat_x_usd - supply_mat.sum(axis=0), 0.0)
        rous_demand = np.maximum(self._nat_gross_demand_usd - demand_mat.sum(axis=0), 0.0)

        combined = _StatePrecomputed(
            state_prefix=cache_key,
            state_abbr="/".join(p_obj.state_abbr for p_obj in pres),
            county_fips=county_fips,
            fips_to_pos={f: i for i, f in enumerate(county_fips)},
            county_names=county_names,
            dist_km=dist_km,
            betas=self._betas,
            supply_matrix=supply_mat,
            demand_matrix=demand_mat,
            emp_matrix=emp_mat,
            li_matrix=li_mat,
            va_matrix=va_mat,
            rous_supply=rous_supply,
            rous_demand=rous_demand,
        )
        self._state_cache[cache_key] = combined
        return combined

    def _get_state_gravity(
        self,
        state_prefix: str,
        beta_scale: float = 1.0,
    ) -> tuple[_StatePrecomputed, np.ndarray, np.ndarray]:
        """Return cached ``(state_precomputed, rpc_matrix, trade_flows)`` for one state."""
        return self._get_states_gravity([state_prefix], beta_scale=beta_scale)

    def _get_states_gravity(
        self,
        state_prefixes: Sequence[str],
        beta_scale: float = 1.0,
    ) -> tuple[_StatePrecomputed, np.ndarray, np.ndarray]:
        """Return cached ``(precomputed, rpc_matrix, trade_flows)`` for 1+ states."""
        pre = self._get_states_precomputed(state_prefixes)
        key = round(float(beta_scale), 5)
        cached = pre.gravity_cache.get(key)
        if cached is None:
            rpc_mat, flows = compute_state_gravity_trade(
                pre.county_fips,
                pre.supply_matrix,
                pre.demand_matrix,
                pre.dist_km,
                pre.betas,
                pre.rous_supply,
                pre.rous_demand,
                beta_scale=float(beta_scale),
            )
            cached = (rpc_mat, flows)
            pre.gravity_cache[key] = cached
        return pre, cached[0], cached[1]

    def _resolve_region(self, fips_list: Sequence[str]) -> tuple[list[str], list[str], str, str, bool]:
        """Validate and expand requested FIPS list across one or multiple built US states."""
        if not fips_list:
            raise ValueError("fips_list must contain at least one 5-digit FIPS code.")
        cleaned = list(dict.fromkeys(str(f).strip().zfill(5) for f in fips_list))

        ordered_prefixes = list(dict.fromkeys(f[:2] for f in cleaned))
        state_pres: dict[str, _StatePrecomputed] = {
            prefix: self._get_state_precomputed(prefix) for prefix in ordered_prefixes
        }
        primary_state_abbr = state_pres[ordered_prefixes[0]].state_abbr

        is_statewide = len(cleaned) == 1 and cleaned[0].endswith("000")
        if is_statewide:
            state_fips = cleaned[0]
            if state_fips not in self._macro_by_fips.index:
                raise KeyError(f"Unknown statewide FIPS code: {state_fips!r}")
            pre_single = state_pres[ordered_prefixes[0]]
            constituent = list(pre_single.county_fips)
            region_name = str(self._macro_by_fips.loc[state_fips, "name"])
            return cleaned, constituent, region_name, primary_state_abbr, True

        # Expand any statewide *000 entries and validate all county FIPS without duplicates
        expanded: list[str] = []
        unknown: list[str] = []
        for f in cleaned:
            pre_s = state_pres[f[:2]]
            if f.endswith("000"):
                if f not in self._macro_by_fips.index:
                    unknown.append(f)
                else:
                    expanded.extend(pre_s.county_fips)
            elif f not in pre_s.fips_to_pos:
                unknown.append(f)
            else:
                expanded.append(f)

        if unknown:
            raise KeyError(f"Unknown county FIPS codes: {unknown}")

        constituent = list(dict.fromkeys(expanded))

        if len(constituent) == 1:
            region_name = str(self._macro_by_fips.loc[constituent[0], "name"])
        else:
            if len(ordered_prefixes) == 1:
                short_names = [
                    str(self._macro_by_fips.loc[f, "name"]).split(",")[0].strip()
                    for f in constituent[:4]
                ]
                state_tag = primary_state_abbr
            else:
                short_names = [
                    str(self._macro_by_fips.loc[f, "name"]).strip()
                    for f in constituent[:4]
                ]
                state_tag = "/".join(state_pres[p].state_abbr for p in ordered_prefixes)
            suffix = f" + {len(constituent) - 4} more" if len(constituent) > 4 else ""
            region_name = f"{', '.join(short_names)}{suffix} ({len(constituent)} counties, {state_tag})"

        return constituent, constituent, region_name, primary_state_abbr, False

    def _commuting_retention_for_region(
        self,
        constituent_fips: Sequence[str],
        is_statewide: bool,
        state_fips: str,
    ) -> float:
        """Compute exact LODES 2024 workplace-to-resident earnings retention for a region.

        For multi-county regions (e.g., Wake + Durham + Orange), cross-county commuters who
        work in one member county and live in another member county are properly retained
        inside the combined regional boundary.
        """
        if is_statewide:
            return float(
                np.clip(
                    self._macro_by_fips.loc[state_fips, "lodes_commute_retention_rate"],
                    0.05,
                    1.0,
                )
            )
        if len(constituent_fips) == 1:
            return float(
                np.clip(
                    self._macro_by_fips.loc[constituent_fips[0], "lodes_commute_retention_rate"],
                    0.05,
                    1.0,
                )
            )

        fips_set = set(constituent_fips)
        sub = self.county_comm_df[self.county_comm_df["work_fips"].isin(fips_set)]
        total_work_jobs = float(sub["jobs_total"].sum())
        if total_work_jobs <= 0.0:
            sub_macro = self._macro_by_fips.loc[list(constituent_fips)]
            w = np.maximum(sub_macro["earnings_place_of_work_2025_k"].to_numpy(dtype=np.float64), 1.0)
            rates = sub_macro["lodes_commute_retention_rate"].to_numpy(dtype=np.float64)
            return float(np.clip(np.average(rates, weights=w), 0.05, 1.0))

        # Weight LODES8 earnings bands (SE01 <=$15k/yr -> $10k, SE02 $15k-$40k -> $28k,
        # SE03 >$40k -> $85k) to approximate earnings-weighted regional retention.
        in_region = sub["home_fips"].isin(fips_set)
        earn_proxy = (
            sub["jobs_low_wage"].to_numpy(dtype=np.float64) * 10.0
            + sub["jobs_mid_wage"].to_numpy(dtype=np.float64) * 28.0
            + sub["jobs_high_wage"].to_numpy(dtype=np.float64) * 85.0
        )
        tot_earn_proxy = float(earn_proxy.sum())
        if tot_earn_proxy > 0.0:
            retained = float(earn_proxy[in_region.to_numpy()].sum()) / tot_earn_proxy
        else:
            retained = float(sub.loc[in_region, "jobs_total"].sum()) / total_work_jobs
        return float(np.clip(retained, 0.05, 1.0))

    def _household_distribution(
        self,
        constituent_fips: Sequence[str],
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, float, float, float]:
        """Aggregate ACS 2024 9-bracket household distribution across constituent counties."""
        valid = [f for f in constituent_fips if f in self._hh_by_fips.index]
        if not valid:
            counts = np.zeros(len(HOUSEHOLD_BRACKET_COLS), dtype=np.float64)
            shares = np.full(len(HOUSEHOLD_BRACKET_COLS), 1.0 / len(HOUSEHOLD_BRACKET_COLS))
            return counts, shares, shares.copy(), 65_000.0, 0.0, 0.0

        sub = self._hh_by_fips.loc[valid]
        counts = sub[HOUSEHOLD_BRACKET_COLS].sum(axis=0).to_numpy(dtype=np.float64)
        tot_hh = float(sub["total_households"].sum())
        agg_inc = float(sub["agg_household_income"].sum())

        c_sum = float(counts.sum())
        hh_shares = counts / c_sum if c_sum > 0.0 else np.full(counts.size, 1.0 / counts.size)

        means = HOUSEHOLD_BRACKET_MIDPOINTS_USD.copy()
        lower8_inc = float(np.dot(counts[:8], means[:8]))
        if agg_inc > lower8_inc and counts[8] > 0.0:
            means[8] = float(np.clip((agg_inc - lower8_inc) / float(counts[8]), 210_000.0, 650_000.0))
        bracket_inc = counts * means
        inc_sum = float(bracket_inc.sum())
        inc_shares = (
            bracket_inc / inc_sum if inc_sum > 0.0 else hh_shares.copy()
        )

        w_hh = np.maximum(sub["total_households"].to_numpy(dtype=np.float64), 1.0)
        med_inc = float(
            np.average(sub["median_income_approx"].to_numpy(dtype=np.float64), weights=w_hh)
        )
        return counts, hh_shares, inc_shares, med_inc, tot_hh, agg_inc

    def _county_calibrated_ratios(
        self,
        output_usd: np.ndarray,
        employment: np.ndarray,
        labor_income_usd: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Compute county-calibrated direct economic coefficients with empirical-Bayes shrinkage.

        For active sectors with large local output, converges smoothly to county-specific
        employment/output and labor-income/output ratios. For zero-presence or newly entering
        sectors (e.g., greenfield plant shocks), falls back cleanly to BEA 2025 national
        production technology so direct impacts remain well-defined.
        """
        nat_jpm = self.nat.jobs_per_million_output
        nat_lip = self.nat.labor_income_per_output
        nat_vap = self.nat.va_per_output
        nat_topi = self.nat.topi_per_output

        # Half-weight at $5M sector output damps small-cell noise while preserving major sectors
        shrink_w = np.divide(
            output_usd,
            output_usd + 5e6,
            out=np.zeros_like(output_usd),
            where=output_usd > 0.0,
        )

        raw_jpm = np.divide(
            employment,
            output_usd / 1e6,
            out=nat_jpm.copy(),
            where=(output_usd > 0.0) & (employment > 0.0),
        )
        clamped_jpm = np.where(
            nat_jpm > 0.0,
            np.clip(raw_jpm, 0.35 * nat_jpm, 2.80 * nat_jpm),
            0.0,
        )
        jpm = np.where(
            (output_usd > 0.0) & (employment > 0.0) & (nat_jpm > 0.0),
            shrink_w * clamped_jpm + (1.0 - shrink_w) * nat_jpm,
            nat_jpm,
        )

        raw_lip = np.divide(
            labor_income_usd,
            output_usd,
            out=nat_lip.copy(),
            where=(output_usd > 0.0) & (labor_income_usd > 0.0),
        )
        clamped_lip = np.where(
            nat_lip > 0.0,
            np.clip(raw_lip, 0.35 * nat_lip, np.minimum(0.95, 2.50 * nat_lip)),
            0.0,
        )
        lip = np.where(
            (output_usd > 0.0) & (labor_income_usd > 0.0) & (nat_lip > 0.0),
            shrink_w * clamped_lip + (1.0 - shrink_w) * nat_lip,
            nat_lip,
        )

        return jpm, lip, nat_vap.copy(), nat_topi.copy()

    def build_regional_io(
        self,
        fips_list: list[str],
        rpc_method: RPCMethod = "gravity",
        flq_delta: float = 0.25,
        beta_scale: float = 1.0,
        emp_perturbation: np.ndarray | None = None,
    ) -> RegionalModelData:
        """Construct a complete regionalized 402-sector I-O model for 1+ counties or a state.

        Supports:
        - Single county (e.g., ``["37183"]`` for Wake County)
        - Multi-county merged region (e.g., ``["37183", "37063", "37135"]`` Research Triangle)
        - Statewide aggregate (e.g., ``["37000"]`` for North Carolina)

        Args:
            fips_list: One or more 5-digit county FIPS codes, or a statewide code ending in ``000``.
            rpc_method: One of ``"gravity"``, ``"flq"``, ``"aflq"``, ``"slq"``.
            flq_delta: Flegg size-elasticity exponent ``delta in (0, 1)`` (default ``0.25``).
            beta_scale: Multiplicative perturbation on gravity decay exponents (for Monte Carlo).
            emp_perturbation: Optional length-402 non-negative multiplicative perturbation vector
                applied to regional sector employment/supply (for Monte Carlo uncertainty).

        Returns:
            ``RegionalModelData`` with ``A_reg``, ``L_type_i``, ``rpc``, county accounts, and
            SAM household calibration parameters.
        """
        if rpc_method not in ("gravity", "flq", "aflq", "slq"):
            raise ValueError(f"Unsupported rpc_method: {rpc_method!r}")
        if not math.isfinite(beta_scale) or beta_scale <= 0.0:
            raise ValueError(f"beta_scale must be finite and strictly positive, got {beta_scale!r}")

        req_fips, constituent, region_name, state_abbr, is_statewide = self._resolve_region(
            fips_list
        )
        state_prefixes = list(dict.fromkeys(f[:2] for f in constituent))
        pre = self._get_states_precomputed(state_prefixes)
        pos_idx = np.array([pre.fips_to_pos[f] for f in constituent], dtype=np.int64)

        # Aggregate macro accounts
        if is_statewide:
            m_row = self._macro_by_fips.loc[req_fips[0]]
            gdp_usd = float(m_row["gdp_2025_k"]) * 1000.0
            pi_usd = float(m_row["personal_income_2025_k"]) * 1000.0
            pop = float(m_row["population_2025"])
            earn_pow_usd = float(m_row["earnings_place_of_work_2025_k"]) * 1000.0
            social_ins_rate = float(m_row["effective_social_ins_rate"])
        else:
            sub_m = self._macro_by_fips.loc[constituent]
            gdp_usd = float(sub_m["gdp_2025_k"].sum()) * 1000.0
            pi_usd = float(sub_m["personal_income_2025_k"].sum()) * 1000.0
            pop = float(sub_m["population_2025"].sum())
            earn_pow_usd = float(sub_m["earnings_place_of_work_2025_k"].sum()) * 1000.0
            soc_ins_tot = float(sub_m["social_insurance_2025_k"].sum()) * 1000.0
            social_ins_rate = soc_ins_tot / earn_pow_usd if earn_pow_usd > 0.0 else 0.12

        # Aggregate 402-sector accounts directly from precomputed county matrices
        # (Exact additive consistency between counties, multi-county regions, and state!)
        emp = pre.emp_matrix[pos_idx].sum(axis=0).copy()
        li = pre.li_matrix[pos_idx].sum(axis=0).copy()
        output = pre.supply_matrix[pos_idx].sum(axis=0).copy()
        va = pre.va_matrix[pos_idx].sum(axis=0).copy()

        # Apply optional Monte Carlo perturbation to employment/output supply
        if emp_perturbation is not None:
            raw_pert = np.asarray(emp_perturbation, dtype=np.float64)
            if raw_pert.shape != (len(self.nat.codes),):
                raise ValueError(
                    f"emp_perturbation must have shape ({len(self.nat.codes)},), got {raw_pert.shape}"
                )
            if not np.all(np.isfinite(raw_pert)):
                raise ValueError("emp_perturbation must contain only finite entries.")
            pert = np.maximum(raw_pert, 0.0)
            emp = emp * pert
            li = li * pert
            output = output * pert
            va = va * pert

        gross_demand = self._compute_regional_gross_demand(output, gdp_usd=gdp_usd, pi_usd=pi_usd)
        slq = compute_slq_vector(emp, output, self._nat_emp, self._nat_x_usd)

        # Compute RPC vector according to selected method
        if rpc_method == "gravity":
            if emp_perturbation is None:
                _, _, flows = self._get_states_gravity(state_prefixes, beta_scale=beta_scale)
                reg_flows = flows[np.ix_(pos_idx, pos_idx)]  # (k, k, 402)
                intra_flows = reg_flows.sum(axis=(0, 1))
                reg_dem_sum = pre.demand_matrix[pos_idx].sum(axis=0)
                rpc = np.divide(
                    intra_flows,
                    reg_dem_sum,
                    out=np.zeros_like(intra_flows),
                    where=reg_dem_sum > 0.0,
                )
                rpc = np.clip(rpc, 0.0, 1.0)
            else:
                # Re-solve gravity with perturbed county supplies & demands
                pert_arr = np.maximum(np.asarray(emp_perturbation, dtype=np.float64), 0.0)
                s_pert = pre.supply_matrix.copy()
                d_pert = pre.demand_matrix.copy()
                s_pert[pos_idx] *= pert_arr[None, :]
                for p in pos_idx:
                    m_r = self._macro_by_fips.loc[pre.county_fips[p]]
                    d_pert[p] = self._compute_regional_gross_demand(
                        s_pert[p],
                        gdp_usd=float(m_r["gdp_2025_k"]) * 1000.0,
                        pi_usd=float(m_r["personal_income_2025_k"]) * 1000.0,
                    )
                rs_pert = np.maximum(self._nat_x_usd - s_pert.sum(axis=0), 0.0)
                rd_pert = np.maximum(self._nat_gross_demand_usd - d_pert.sum(axis=0), 0.0)
                _, flows = compute_state_gravity_trade(
                    pre.county_fips,
                    s_pert,
                    d_pert,
                    pre.dist_km,
                    pre.betas,
                    rs_pert,
                    rd_pert,
                    beta_scale=float(beta_scale),
                )
                intra_flows = flows[np.ix_(pos_idx, pos_idx)].sum(axis=(0, 1))
                reg_dem_sum = d_pert[pos_idx].sum(axis=0)
                rpc = np.divide(
                    intra_flows,
                    reg_dem_sum,
                    out=np.zeros_like(intra_flows),
                    where=reg_dem_sum > 0.0,
                )
                rpc = np.clip(rpc, 0.0, 1.0)
        else:
            rpc = compute_rpc_from_lq(
                rpc_method,
                slq=slq,
                reg_supply=output,
                reg_demand=gross_demand,
                reg_total_emp=float(emp.sum()),
                nat_total_emp=float(self._nat_emp.sum()),
                flq_delta=float(flq_delta),
            )

        # Build regionalized technical coefficients A_reg = diag(rpc) @ A_dom_nat
        a_reg = rpc[:, None] * self.nat.A_dom
        spec_rad = _spectral_radius_nonneg(a_reg)
        if spec_rad >= 0.999:
            # Defensive safeguard (mathematically guaranteed < 0.47 because 0 <= rpc <= 1)
            a_reg = a_reg * (0.98 / spec_rad)
            spec_rad = _spectral_radius_nonneg(a_reg)

        n = len(self.nat.codes)
        eye = np.eye(n, dtype=np.float64)
        l_type_i = np.linalg.solve(eye - a_reg, eye)
        l_type_i = np.maximum(l_type_i, 0.0)

        jpm, lip, vap, topi_p = self._county_calibrated_ratios(output, emp, li)
        topi_usd = output * topi_p
        gos_usd = va - li - topi_usd

        comm_retention = self._commuting_retention_for_region(
            constituent, is_statewide=is_statewide, state_fips=req_fips[0]
        )
        hh_counts, hh_shares, hh_inc_shares, med_inc, tot_hh, agg_hh_inc = (
            self._household_distribution(constituent)
        )

        sec_groups = self.nat.sectors_df["sector_group"].astype(str).tolist()
        sectors_df = pd.DataFrame(
            {
                "code": self.nat.codes,
                "name": self.nat.sectors_df["name"].astype(str).tolist(),
                "summary_code": self.nat.sectors_df["summary_code"].astype(str).tolist(),
                "sector_group": sec_groups,
                "naics2": [SECTOR_GROUP_TO_GDP_NAICS2[g] for g in sec_groups],
                "employment": emp,
                "labor_income_usd": li,
                "output_usd": output,
                "value_added_usd": va,
                "topi_usd": topi_usd,
                "gos_usd": gos_usd,
                "gross_demand_usd": gross_demand,
                "slq": slq,
                "rpc": rpc,
            }
        )

        vintages = {
            "national_io": f"BEA 2017 Benchmark RAS-updated to {self.nat.year}",
            "county_industry": "BLS QCEW 2025 + Census CBP 2023 LP-unsuppressed",
            "county_gdp": "BEA CAGDP2 / CAINC5N 2025",
            "commuting": "Census LODES 2024 OD",
            "households": "Census ACS 5-Year 2024",
            "geography": "Census 2024 County Gazetteer",
        }

        return RegionalModelData(
            fips_list=req_fips,
            constituent_fips=constituent,
            region_name=region_name,
            state_abbr=state_abbr,
            rpc_method=rpc_method,
            flq_delta=float(flq_delta),
            beta_scale=float(beta_scale),
            codes=list(self.nat.codes),
            sector_names=self.nat.sectors_df["name"].astype(str).tolist(),
            sector_groups=sec_groups,
            sectors_df=sectors_df,
            rpc=rpc,
            A_dom_nat=self.nat.A_dom,
            A_reg=a_reg,
            L_type_i=l_type_i,
            spectral_radius=spec_rad,
            output=output,
            value_added=va,
            labor_income=li,
            employment=emp,
            gross_demand=gross_demand,
            jobs_per_million_output=jpm,
            jobs_per_dollar_output=jpm / 1e6,
            labor_income_per_output=lip,
            va_per_output=vap,
            topi_per_output=topi_p,
            pce_shares=self._pce_shares.copy(),
            regional_pce_vector=rpc * self._pce_shares,
            gdp_usd=gdp_usd,
            personal_income_usd=pi_usd,
            population=pop,
            earnings_place_of_work_usd=earn_pow_usd,
            effective_social_ins_rate=social_ins_rate,
            commuting_retention_rate=comm_retention,
            household_bracket_names=list(HOUSEHOLD_BRACKET_COLS),
            household_bracket_counts=hh_counts,
            household_bracket_shares=hh_shares,
            household_income_shares=hh_inc_shares,
            median_household_income=med_inc,
            total_households=tot_hh,
            agg_household_income_usd=agg_hh_inc,
            data_vintages=vintages,
        )

    def build_mrio_trade_shares(
        self,
        fips_list: list[str],
        beta_scale: float = 1.0,
    ) -> dict[str, Any]:
        """Build inter-county MRIO commodity trade share tensor ``t_ij^c`` and commuting shares.

        Uses the full-state doubly-constrained gravity trade solution so inter-county
        supply-chain spillovers are strictly consistent with single-county RPCs and with
        leakages to external counties / Rest-of-US (RoUS).

        Args:
            fips_list: Ordered list of 5-digit county FIPS codes (or statewide ``["37000"]``
                to return all 100 NC counties).
            beta_scale: Multiplicative perturbation on gravity distance decay exponents.

        Returns:
            Dictionary with keys:
            - ``fips_list``: ordered length-``R`` county FIPS list
            - ``names``: ordered length-``R`` county names
            - ``codes``: length-402 BEA detail sector codes
            - ``trade_shares``: ``(R, R, 402)`` array ``t[i, j, c] = T[i, j, c] / D[j, c]``
              (probability that $1 of commodity ``c`` demanded in county ``j`` is supplied
              by county ``i``; ``sum_i t[i, j, c] <= 1.0``)
            - ``trade_flows_usd``: ``(R, R, 402)`` array of gravity dollar trade flows ``T[i, j, c]``
            - ``rpc_matrix``: ``(R, 402)`` own-county RPCs ``t[i, i, c]``
            - ``rous_import_shares``: ``(R, 402)`` external import share ``1 - sum_i t[i, j, c]``
            - ``commuting_shares``: ``(R, R)`` LODES commuting matrix ``c[h, w]`` (share of
              earnings/workers in workplace county ``w`` living in home county ``h``)
            - ``beta_scale``: float
        """
        _, constituent, _, _, _ = self._resolve_region(fips_list)
        state_prefixes = list(dict.fromkeys(f[:2] for f in constituent))
        pre, full_rpc, full_flows = self._get_states_gravity(
            state_prefixes, beta_scale=beta_scale
        )

        pos_idx = np.array([pre.fips_to_pos[f] for f in constituent], dtype=np.int64)
        r = pos_idx.size
        sub_flows = full_flows[np.ix_(pos_idx, pos_idx)]  # (R, R, 402)
        sub_demand = pre.demand_matrix[pos_idx]  # (R, 402)

        # t[i, j, c] = T[i, j, c] / D[j, c]
        trade_shares = np.divide(
            sub_flows,
            sub_demand[None, :, :],
            out=np.zeros_like(sub_flows),
            where=sub_demand[None, :, :] > 0.0,
        )
        trade_shares = np.clip(trade_shares, 0.0, 1.0)

        # Normalize any numerical >1.0 column sum back to 1.0
        col_sums = trade_shares.sum(axis=0)  # (R, 402)
        over = col_sums > 1.0
        if np.any(over):
            trade_shares[:, over] /= col_sums[None, over]
            col_sums = trade_shares.sum(axis=0)

        rous_import_shares = np.clip(1.0 - col_sums, 0.0, 1.0)
        rpc_mat = full_rpc[pos_idx].copy()

        # Inter-county LODES commuting matrix c[h, w] (home county h <- workplace county w)
        comm_shares = np.zeros((r, r), dtype=np.float64)
        local_pos = {f: i for i, f in enumerate(constituent)}
        sub_comm = self.county_comm_df[self.county_comm_df["work_fips"].isin(local_pos)]
        if not sub_comm.empty:
            earn_w = (
                sub_comm["jobs_low_wage"].to_numpy(dtype=np.float64) * 10.0
                + sub_comm["jobs_mid_wage"].to_numpy(dtype=np.float64) * 28.0
                + sub_comm["jobs_high_wage"].to_numpy(dtype=np.float64) * 85.0
            )
            sub_comm_local = sub_comm.assign(earn_weight=earn_w)
            tot_by_work = (
                sub_comm_local.groupby("work_fips", sort=False)["earn_weight"].sum().to_dict()
            )
            in_sub = sub_comm_local[sub_comm_local["home_fips"].isin(local_pos)]
            for row in in_sub.itertuples(index=False):
                w_fips = str(row.work_fips)
                h_fips = str(row.home_fips)
                denom = float(tot_by_work.get(w_fips, 0.0))
                if denom > 0.0:
                    comm_shares[local_pos[h_fips], local_pos[w_fips]] += (
                        float(row.earn_weight) / denom
                    )
        comm_shares = np.clip(comm_shares, 0.0, 1.0)
        # Ensure column sums <= 1.0
        c_col = comm_shares.sum(axis=0)
        c_over = c_col > 1.0
        if np.any(c_over):
            comm_shares[:, c_over] /= c_col[None, c_over]

        return {
            "fips_list": list(constituent),
            "names": [pre.county_names[p] for p in pos_idx],
            "codes": list(self.nat.codes),
            "trade_shares": trade_shares,
            "trade_flows_usd": sub_flows,
            "rpc_matrix": rpc_mat,
            "rous_import_shares": rous_import_shares,
            "commuting_shares": comm_shares,
            "beta_scale": float(beta_scale),
        }


_DEFAULT_REGIONALIZER: Regionalizer | None = None


def get_regionalizer() -> Regionalizer:
    """Return a cached process-wide ``Regionalizer`` instance."""
    global _DEFAULT_REGIONALIZER
    if _DEFAULT_REGIONALIZER is None:
        _DEFAULT_REGIONALIZER = Regionalizer()
    return _DEFAULT_REGIONALIZER
