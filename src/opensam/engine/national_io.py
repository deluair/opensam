"""National 402-sector Input-Output model loader and Type I shock solver."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd

from opensam.ingest.bea_io import build_national_io
from opensam.schemas import (
    BEA_NAICS_CROSSWALK_PARQUET,
    NATIONAL_IO_2017_NPZ,
    NATIONAL_IO_2025_NPZ,
    NATIONAL_SECTORS_PARQUET,
    NATIONAL_SUMMARY_META_JSON,
    ImpactBreakdown,
    SectorInfo,
    ShockType,
)


def _read_parquet(path: Path) -> pd.DataFrame:
    con = duckdb.connect()
    try:
        escaped = str(path).replace("'", "''")
        return con.execute(f"SELECT * FROM read_parquet('{escaped}')").df()
    finally:
        con.close()


class NationalIOModel:
    """Loads BEA 402-sector national I-O matrices (2025 RAS or 2017) and solves Type I shocks."""

    def __init__(self, year: int = 2025) -> None:
        if year not in (2017, 2025):
            raise ValueError(f"Unsupported national I-O year: {year}. Expected 2017 or 2025.")
        self.year = year
        self.npz_path = NATIONAL_IO_2025_NPZ if year == 2025 else NATIONAL_IO_2017_NPZ

        if not self.npz_path.exists() or not NATIONAL_SECTORS_PARQUET.exists():
            raise FileNotFoundError(
                f"National I-O artifacts missing ({self.npz_path} / {NATIONAL_SECTORS_PARQUET}). "
                "Call NationalIOModel.build_if_missing() or run `python -m opensam.ingest.bea_io`."
            )

        with np.load(self.npz_path, allow_pickle=False) as data:
            self.codes: list[str] = [str(c) for c in data["codes"].tolist()]
            self.A_dom: np.ndarray = data["A_dom"].astype(np.float64)
            self.L_dom: np.ndarray = data["L_dom"].astype(np.float64)
            self.B_dom: np.ndarray = data["B_dom"].astype(np.float64)
            self.D: np.ndarray = data["D"].astype(np.float64)
            self.U_dom: np.ndarray = data["U_dom"].astype(np.float64)
            self.M: np.ndarray = data["M"].astype(np.float64)
            self.V: np.ndarray = data["V"].astype(np.float64)
            self.x: np.ndarray = data["x"].astype(np.float64)
            self.va: np.ndarray = data["va"].astype(np.float64)
            self.comp: np.ndarray = data["comp"].astype(np.float64)
            self.topi: np.ndarray = data["topi"].astype(np.float64)
            self.gos: np.ndarray = data["gos"].astype(np.float64)
            self.pce: np.ndarray = data["pce"].astype(np.float64)
            self.fd_dom: np.ndarray = data["fd_dom"].astype(np.float64)

        self._index_map: dict[str, int] = {code: idx for idx, code in enumerate(self.codes)}
        self.sectors_df: pd.DataFrame = _read_parquet(NATIONAL_SECTORS_PARQUET)

        # Enforce exact alignment with NPZ sector ordering
        if self.sectors_df["code"].tolist() != self.codes:
            self.sectors_df = (
                self.sectors_df.set_index("code").loc[self.codes].reset_index()
            )

        self.sectors: dict[str, SectorInfo] = {
            row["code"]: SectorInfo(**row)
            for row in self.sectors_df.to_dict(orient="records")
        }

        self.meta: dict[str, Any] = (
            json.loads(NATIONAL_SUMMARY_META_JSON.read_text(encoding="utf-8"))
            if NATIONAL_SUMMARY_META_JSON.exists()
            else {}
        )

        # Direct economic coefficient vectors aligned with self.codes
        if year == 2025:
            self.jobs_per_million_output: np.ndarray = self.sectors_df[
                "jobs_per_million_output"
            ].to_numpy(dtype=np.float64)
            self.labor_income_per_output: np.ndarray = self.sectors_df[
                "labor_income_per_output"
            ].to_numpy(dtype=np.float64)
            self.va_per_output: np.ndarray = self.sectors_df[
                "va_per_output"
            ].to_numpy(dtype=np.float64)
            self.topi_per_output: np.ndarray = self.sectors_df[
                "topi_per_output"
            ].to_numpy(dtype=np.float64)
        else:
            # For 2017 benchmark, derive ratios directly from 2017 accounts; employment uses 2025 intensity scaled by 2025/2017 output ratio
            self.labor_income_per_output = np.divide(
                self.comp, self.x, out=np.zeros_like(self.comp), where=self.x > 0.0
            )
            self.va_per_output = np.divide(
                self.va, self.x, out=np.zeros_like(self.va), where=self.x > 0.0
            )
            self.topi_per_output = np.divide(
                self.topi, self.x, out=np.zeros_like(self.topi), where=self.x > 0.0
            )
            emp_2025 = self.sectors_df["national_employment"].to_numpy(dtype=np.float64)
            self.jobs_per_million_output = np.divide(
                emp_2025, self.x, out=np.zeros_like(emp_2025), where=self.x > 0.0
            )

    @classmethod
    def build_if_missing(cls, year: int = 2025) -> NationalIOModel:
        """Build national I-O processed artifacts if any canonical file is missing, then load."""
        required = (
            NATIONAL_IO_2017_NPZ,
            NATIONAL_IO_2025_NPZ,
            NATIONAL_SECTORS_PARQUET,
            BEA_NAICS_CROSSWALK_PARQUET,
            NATIONAL_SUMMARY_META_JSON,
        )
        if not all(p.exists() for p in required):
            build_national_io()
        return cls(year=year)

    def sector_index(self, code: str) -> int:
        """Return zero-based matrix index for a 6-character BEA detail sector code."""
        try:
            return self._index_map[code]
        except KeyError as exc:
            raise KeyError(f"Unknown BEA detail sector code: {code!r}") from exc

    def sector_info(self, code: str) -> SectorInfo:
        """Return validated SectorInfo record for a BEA detail sector code."""
        try:
            return self.sectors[code]
        except KeyError as exc:
            raise KeyError(f"Unknown BEA detail sector code: {code!r}") from exc

    def type_i_multipliers(self) -> pd.DataFrame:
        """Compute Type I output, employment, labor income, and value-added multipliers for all 402 sectors."""
        out_mult = self.L_dom.sum(axis=0)

        jobs_per_dollar = self.jobs_per_million_output / 1e6
        tot_jobs_per_dollar = jobs_per_dollar @ self.L_dom
        emp_mult = np.divide(
            tot_jobs_per_dollar,
            jobs_per_dollar,
            out=np.zeros_like(tot_jobs_per_dollar),
            where=jobs_per_dollar > 0.0,
        )

        tot_li_per_dollar = self.labor_income_per_output @ self.L_dom
        li_mult = np.divide(
            tot_li_per_dollar,
            self.labor_income_per_output,
            out=np.zeros_like(tot_li_per_dollar),
            where=self.labor_income_per_output > 0.0,
        )

        tot_va_per_dollar = self.va_per_output @ self.L_dom
        va_mult = np.divide(
            tot_va_per_dollar,
            self.va_per_output,
            out=np.zeros_like(tot_va_per_dollar),
            where=self.va_per_output > 0.0,
        )

        return pd.DataFrame(
            {
                "code": self.codes,
                "name": self.sectors_df["name"].tolist(),
                "summary_code": self.sectors_df["summary_code"].tolist(),
                "sector_group": self.sectors_df["sector_group"].tolist(),
                "output": out_mult,
                "employment": emp_mult,
                "labor_income": li_mult,
                "value_added": va_mult,
                "jobs_per_million_output": self.jobs_per_million_output,
                "labor_income_per_output": self.labor_income_per_output,
                "va_per_output": self.va_per_output,
            }
        )

    def solve_national_shock(
        self,
        sector_code: str,
        amount: float,
        shock_type: ShockType = "output",
        top_n: int = 15,
    ) -> dict[str, Any]:
        """Solve a national Type I Leontief final-demand shock for a single BEA detail sector.

        Args:
            sector_code: BEA 402 detail industry code (e.g., '541511', '325412', '722110').
            amount: Shock magnitude (USD for 'output' or 'labor_income', jobs for 'employment').
            shock_type: One of 'output', 'employment', 'labor_income'.
            top_n: Number of top affected supply-chain sectors to include.
        """
        if not math.isfinite(amount) or amount <= 0.0:
            raise ValueError(f"Shock amount must be finite and positive, got {amount!r}")

        idx = self.sector_index(sector_code)
        info = self.sectors[sector_code]

        if shock_type == "output":
            direct_output_usd = float(amount)
        elif shock_type == "employment":
            jpd = float(self.jobs_per_million_output[idx]) / 1e6
            if jpd <= 0.0:
                raise ValueError(
                    f"Sector {sector_code} ({info.name}) has zero direct employment intensity; "
                    "cannot convert an employment shock to output."
                )
            direct_output_usd = float(amount) / jpd
        elif shock_type == "labor_income":
            lip = float(self.labor_income_per_output[idx])
            if lip <= 0.0:
                raise ValueError(
                    f"Sector {sector_code} ({info.name}) has zero direct labor income intensity; "
                    "cannot convert a labor_income shock to output."
                )
            direct_output_usd = float(amount) / lip
        else:
            raise ValueError(f"Unsupported shock_type: {shock_type!r}")

        n = len(self.codes)
        y = np.zeros(n, dtype=np.float64)
        y[idx] = direct_output_usd

        total_out_vec = self.L_dom @ y
        direct_out_vec = y
        indirect_out_vec = total_out_vec - direct_out_vec

        jobs_per_dollar = self.jobs_per_million_output / 1e6

        def _breakdown(out_vec: np.ndarray) -> ImpactBreakdown:
            return ImpactBreakdown(
                output=float(out_vec.sum()),
                employment=float((out_vec * jobs_per_dollar).sum()),
                labor_income=float((out_vec * self.labor_income_per_output).sum()),
                value_added=float((out_vec * self.va_per_output).sum()),
            )

        direct_bd = _breakdown(direct_out_vec)
        indirect_bd = _breakdown(indirect_out_vec)
        total_bd = _breakdown(total_out_vec)

        type_i_out = total_bd.output / direct_bd.output if direct_bd.output > 0.0 else 0.0
        type_i_emp = (
            total_bd.employment / direct_bd.employment if direct_bd.employment > 0.0 else 0.0
        )
        type_i_li = (
            total_bd.labor_income / direct_bd.labor_income
            if direct_bd.labor_income > 0.0
            else 0.0
        )
        type_i_va = (
            total_bd.value_added / direct_bd.value_added
            if direct_bd.value_added > 0.0
            else 0.0
        )

        limit_n = max(0, int(top_n))
        order = np.argsort(-total_out_vec)[:limit_n]
        top_sectors = []
        for k in order:
            tot_k = float(total_out_vec[k])
            if tot_k <= 0.0:
                continue
            code_k = self.codes[k]
            info_k = self.sectors[code_k]
            top_sectors.append(
                {
                    "code": code_k,
                    "name": info_k.name,
                    "sector_group": info_k.sector_group,
                    "direct_output": float(direct_out_vec[k]),
                    "indirect_output": float(indirect_out_vec[k]),
                    "total_output": tot_k,
                    "total_employment": float(tot_k * jobs_per_dollar[k]),
                    "total_labor_income": float(tot_k * self.labor_income_per_output[k]),
                    "total_value_added": float(tot_k * self.va_per_output[k]),
                }
            )

        return {
            "year": self.year,
            "sector_code": sector_code,
            "sector_name": info.name,
            "shock_type": shock_type,
            "input_amount": float(amount),
            "direct": direct_bd,
            "indirect": indirect_bd,
            "total": total_bd,
            "type_i_output_multiplier": float(type_i_out),
            "type_i_employment_multiplier": float(type_i_emp),
            "type_i_labor_income_multiplier": float(type_i_li),
            "type_i_va_multiplier": float(type_i_va),
            "top_sectors": top_sectors,
        }
