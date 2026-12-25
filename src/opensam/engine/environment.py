"""US EPA USEEIO v1.3.0 Supply-Chain Carbon Satellite for OpenSAM.

Maps official US EPA Supply Chain Greenhouse Gas Emission Factors v1.3.0
(``SupplyChainGHGEmissionFactors_v1.3.0_NAICS_CO2e_USD2022.csv``) onto BEA's
402 detail industries via the CSV's ``Reference USEEIO Code`` column, adjusts
intensities from 2022 USD to 2025 USD using the BEA GDP implicit price
deflator ratio (1.085), and decomposes emissions into Scope 1 direct vs.
Scope 2/3 upstream supply-chain + induced household consumption with zero
double-counting.

Methodology (zero double-counting):
    EPA's ``Supply Chain Emission Factors without Margins`` gives the
    cradle-to-gate total emission multiplier vector ``m`` (kg CO2e / 2025 USD)
    per dollar of producer-price final demand:
        m^T = b^T (I - A)^{-1}
    Using OpenSAM's BEA 402-sector domestic direct requirements matrix
    ``A_dom`` (from ``national_io_2025.npz``), we recover the Scope 1 direct
    emission intensity vector:
        b = clip(m^T (I - A_dom), 0, m)
    For any shock ``(x_direct, x_indirect, x_induced)`` in 2025 USD:
      - ``direct_co2e_mt``   = (b · x_direct) / 1000
      - ``upstream_sc_mt``   = ((m - b) · x_direct) / 1000
          (exact EPA cradle-to-gate residual; avoids double-counting Tier 1+
           supply chains already embedded inside ``m`` while capturing both
           regional and imported upstream emissions)
      - ``induced_co2e_mt``  = (b · x_induced) / 1000
          (Scope 1 emissions summed over the induced household consumption
           output vector ``x_induced``, which already reflects ``L_reg @ y_pce``)
      - ``upstream_co2e_mt`` = upstream_sc_mt + induced_co2e_mt
      - ``total_co2e_mt``    = direct_co2e_mt + upstream_co2e_mt
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd

from opensam.schemas import (
    EPA_GHG_RAW_CSV,
    NATIONAL_IO_2025_NPZ,
    NATIONAL_SECTORS_PARQUET,
    PROCESSED_DIR,
    EnvImpact,
)

# Canonical processed lookup artifact for BEA 402 EPA GHG factors
EPA_GHG_BEA402_PARQUET: Path = PROCESSED_DIR / "epa_ghg_bea402.parquet"

# BEA NIPA Table 1.1.9 GDP implicit price deflator ratio, 2025 vs 2022 (~128.08 / 118.04)
# Because USD is in the denominator (kg CO2e / USD), inflation lowers kg CO2e per nominal USD.
BEA_GDP_DEFLATOR_2025_VS_2022: float = 1.085

# Conservative Scope 1 fallback share only if national_io_2025.npz is unavailable
FALLBACK_DIRECT_SHARE: float = 0.35

# Explicit functional-sector prefixes for non-numeric BEA government/enterprise codes
# that do not appear in EPA's NAICS-based v1.3.0 CSV (all flagged is_imputed=True).
_GOV_PROXY_PREFIXES: dict[str, tuple[str, str]] = {
    "S00101": ("22", "gov_proxy_22_utilities"),  # Federal electric utilities
    "S00202": ("22", "gov_proxy_22_utilities"),  # S&L government electric utilities
    "S00201": ("485", "gov_proxy_485_transit"),  # S&L government passenger transit
    "GSLGE": ("61", "gov_proxy_61_education"),  # S&L government educational services
    "GSLGH": ("622", "gov_proxy_622_hospitals"),  # S&L government hospitals & health
    "GSLGO": ("561", "gov_proxy_561_admin_services"),  # S&L general government
    "S00500": ("561", "gov_proxy_561_admin_services"),  # Federal defense general gov
    "S00600": ("561", "gov_proxy_561_admin_services"),  # Federal nondefense general gov
    "S00102": ("561", "gov_proxy_561_admin_services"),  # Other federal enterprises
    "S00203": ("561", "gov_proxy_561_admin_services"),  # Other S&L enterprises
}


def _read_parquet(path: Path) -> pd.DataFrame:
    con = duckdb.connect()
    try:
        escaped = str(path).replace("'", "''")
        return con.execute(f"SELECT * FROM read_parquet('{escaped}')").df()
    finally:
        con.close()


def _write_parquet(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    try:
        con.register("epa_ghg_df", df)
        escaped = str(path).replace("'", "''")
        con.execute(f"COPY epa_ghg_df TO '{escaped}' (FORMAT PARQUET)")
    finally:
        con.close()


def build_epa_ghg_bea402_table(
    raw_csv_path: Path = EPA_GHG_RAW_CSV,
    national_sectors_path: Path = NATIONAL_SECTORS_PARQUET,
    national_io_npz_path: Path = NATIONAL_IO_2025_NPZ,
    out_parquet_path: Path | None = EPA_GHG_BEA402_PARQUET,
    deflator_2025_vs_2022: float = BEA_GDP_DEFLATOR_2025_VS_2022,
) -> pd.DataFrame:
    """Parse EPA v1.3.0 CSV, aggregate to BEA 402 industries, and write parquet.

    Splits comma-separated multi-code ``Reference USEEIO Code`` entries (used by
    EPA for construction and residential housing NAICS) to maximize direct
    coverage (>96% of BEA 402 codes). Only the remaining BEA special/government
    codes not present in EPA's NAICS CSV receive a transparent prefix/functional
    sector mean fallback with ``is_imputed=True``.
    """
    if not math.isfinite(deflator_2025_vs_2022) or deflator_2025_vs_2022 <= 0.0:
        raise ValueError(
            f"deflator_2025_vs_2022 must be finite and positive, got {deflator_2025_vs_2022!r}"
        )
    if not raw_csv_path.exists():
        raise FileNotFoundError(f"EPA GHG CSV not found at {raw_csv_path}")
    if not national_sectors_path.exists():
        raise FileNotFoundError(
            f"National sectors parquet not found at {national_sectors_path}"
        )

    raw_df = pd.read_csv(raw_csv_path)
    required_cols = {
        "2017 NAICS Code",
        "Supply Chain Emission Factors without Margins",
        "Supply Chain Emission Factors with Margins",
        "Reference USEEIO Code",
    }
    missing_cols = required_cols - set(raw_df.columns)
    if missing_cols:
        raise ValueError(f"EPA GHG CSV missing required columns: {sorted(missing_cols)}")

    # Explode comma-separated Reference USEEIO Codes (e.g., '531HSO, 531HST', construction codes)
    exploded = (
        raw_df.assign(
            bea_code=raw_df["Reference USEEIO Code"].astype(str).str.split(",")
        )
        .explode("bea_code")
    )
    exploded["bea_code"] = exploded["bea_code"].astype(str).str.strip()
    exploded = exploded[exploded["bea_code"] != ""]

    direct_agg = (
        exploded.groupby("bea_code", as_index=True)
        .agg(
            seef_without_margins_kg_usd2022=(
                "Supply Chain Emission Factors without Margins",
                "mean",
            ),
            seef_with_margins_kg_usd2022=(
                "Supply Chain Emission Factors with Margins",
                "mean",
            ),
            n_naics_mapped=("2017 NAICS Code", "count"),
        )
    )

    sectors_df = _read_parquet(national_sectors_path)
    bea_codes = [str(c).strip() for c in sectors_df["code"].tolist()]
    sector_names = sectors_df["name"].astype(str).tolist()

    # Precompute prefix lookup tables from directly matched EPA BEA codes only
    direct_codes = direct_agg.index.tolist()

    def _prefix_mean(prefix: str) -> tuple[float, float] | None:
        matched = [c for c in direct_codes if c.startswith(prefix)]
        if not matched:
            return None
        sub = direct_agg.loc[matched]
        return (
            float(sub["seef_without_margins_kg_usd2022"].mean()),
            float(sub["seef_with_margins_kg_usd2022"].mean()),
        )

    economy_mean_wo = float(direct_agg["seef_without_margins_kg_usd2022"].mean())
    economy_mean_w = float(direct_agg["seef_with_margins_kg_usd2022"].mean())

    rows: list[dict[str, Any]] = []
    for code, name in zip(bea_codes, sector_names, strict=True):
        if code in direct_agg.index:
            rec = direct_agg.loc[code]
            seef_wo = float(rec["seef_without_margins_kg_usd2022"])
            seef_w = float(rec["seef_with_margins_kg_usd2022"])
            n_naics = int(rec["n_naics_mapped"])
            is_imputed = False
            imp_source = "direct_epa_v1.3.0"
        elif code in _GOV_PROXY_PREFIXES:
            proxy_prefix, label = _GOV_PROXY_PREFIXES[code]
            means = _prefix_mean(proxy_prefix)
            if means is not None:
                seef_wo, seef_w = means
                imp_source = label
            else:
                seef_wo, seef_w = economy_mean_wo, economy_mean_w
                imp_source = "economy_mean_fallback"
            n_naics = 0
            is_imputed = True
        else:
            # Numeric BEA codes: narrowest available prefix (4-digit -> 3-digit -> 2-digit)
            resolved: tuple[float, float] | None = None
            imp_source = "economy_mean_fallback"
            for length in (4, 3, 2):
                if len(code) >= length and code[:length].isdigit():
                    candidate = _prefix_mean(code[:length])
                    if candidate is not None:
                        resolved = candidate
                        imp_source = f"prefix_{length}digit_{code[:length]}"
                        break
            if resolved is not None:
                seef_wo, seef_w = resolved
            else:
                seef_wo, seef_w = economy_mean_wo, economy_mean_w
            n_naics = 0
            is_imputed = True

        seef_2025 = seef_wo / deflator_2025_vs_2022
        rows.append(
            {
                "bea_code": code,
                "sector_name": name,
                "seef_without_margins_kg_usd2022": seef_wo,
                "seef_with_margins_kg_usd2022": seef_w,
                "seef_usd2025": seef_2025,
                "n_naics_mapped": n_naics,
                "is_imputed": is_imputed,
                "imputation_source": imp_source,
            }
        )

    out_df = pd.DataFrame(rows)

    # Derive Scope 1 direct intensity vector b = clip(m^T (I - A_dom), 0, m)
    m_vec = out_df["seef_usd2025"].to_numpy(dtype=np.float64)
    if national_io_npz_path.exists():
        with np.load(national_io_npz_path, allow_pickle=False) as io_data:
            npz_codes = [str(c) for c in io_data["codes"].tolist()]
            a_dom = io_data["A_dom"].astype(np.float64)
        if npz_codes == bea_codes:
            i_minus_a = np.eye(len(bea_codes), dtype=np.float64) - a_dom
            b_vec = np.clip(m_vec @ i_minus_a, 0.0, m_vec)
        else:
            code_to_m = dict(zip(bea_codes, m_vec.tolist(), strict=True))
            m_aligned = np.array([code_to_m[c] for c in npz_codes], dtype=np.float64)
            i_minus_a = np.eye(len(npz_codes), dtype=np.float64) - a_dom
            b_aligned = np.clip(m_aligned @ i_minus_a, 0.0, m_aligned)
            code_to_b = dict(zip(npz_codes, b_aligned.tolist(), strict=True))
            b_vec = np.array([code_to_b[c] for c in bea_codes], dtype=np.float64)
    else:
        b_vec = m_vec * FALLBACK_DIRECT_SHARE

    out_df["direct_scope1_usd2025"] = b_vec

    if out_parquet_path is not None:
        _write_parquet(out_df, out_parquet_path)

    return out_df


class EnvironmentSatellite:
    """US EPA USEEIO v1.3.0 carbon-footprint satellite aligned to BEA 402 sectors."""

    def __init__(
        self,
        parquet_path: Path = EPA_GHG_BEA402_PARQUET,
        raw_csv_path: Path = EPA_GHG_RAW_CSV,
        national_sectors_path: Path = NATIONAL_SECTORS_PARQUET,
        national_io_npz_path: Path = NATIONAL_IO_2025_NPZ,
        rebuild: bool = False,
        deflator_2025_vs_2022: float = BEA_GDP_DEFLATOR_2025_VS_2022,
    ) -> None:
        self.parquet_path = parquet_path
        self.raw_csv_path = raw_csv_path
        self.deflator_2025_vs_2022 = deflator_2025_vs_2022
        self._has_leontief_decomp = national_io_npz_path.exists()

        if rebuild or not parquet_path.exists():
            self.df = build_epa_ghg_bea402_table(
                raw_csv_path=raw_csv_path,
                national_sectors_path=national_sectors_path,
                national_io_npz_path=national_io_npz_path,
                out_parquet_path=parquet_path,
                deflator_2025_vs_2022=deflator_2025_vs_2022,
            )
        else:
            self.df = _read_parquet(parquet_path)

        self.codes: list[str] = self.df["bea_code"].astype(str).tolist()
        self._index: dict[str, int] = {code: idx for idx, code in enumerate(self.codes)}
        self.seef_usd2025: np.ndarray = self.df["seef_usd2025"].to_numpy(dtype=np.float64)
        self.seef_usd2022: np.ndarray = self.df[
            "seef_without_margins_kg_usd2022"
        ].to_numpy(dtype=np.float64)
        self.seef_with_margins_usd2022: np.ndarray = self.df[
            "seef_with_margins_kg_usd2022"
        ].to_numpy(dtype=np.float64)
        self.direct_scope1_usd2025: np.ndarray = self.df[
            "direct_scope1_usd2025"
        ].to_numpy(dtype=np.float64)
        self.is_imputed: np.ndarray = self.df["is_imputed"].to_numpy(dtype=bool)

    @property
    def source_label(self) -> str:
        """Primary-source provenance string attached to ``EnvImpact.source``."""
        decomp = (
            "Leontief Scope 1 decomposition b=clip(m(I-A_dom),0,m)"
            if self._has_leontief_decomp
            else f"Fallback Scope 1 share ({FALLBACK_DIRECT_SHARE:.0%})"
        )
        return (
            "US EPA Supply Chain GHG Emission Factors v1.3.0 (NAICS_CO2e_USD2022) "
            f"mapped to BEA 402 via Reference USEEIO Code; deflated 2022->2025 USD "
            f"by BEA GDP implicit price deflator {self.deflator_2025_vs_2022:.3f}; "
            f"{decomp} (zero double-counting)."
        )

    def coverage_summary(self) -> dict[str, Any]:
        """Return direct EPA match count, imputed count, and coverage percentage."""
        total = len(self.codes)
        imputed_mask = self.is_imputed
        n_imputed = int(imputed_mask.sum())
        n_direct = total - n_imputed
        return {
            "total_sectors": total,
            "direct_matched": n_direct,
            "imputed": n_imputed,
            "direct_coverage_pct": round(100.0 * n_direct / total, 2) if total else 0.0,
            "imputed_codes": [
                code for code, imp in zip(self.codes, imputed_mask, strict=True) if imp
            ],
        }

    def get_factor(self, bea_code: str) -> float:
        """Return cradle-to-gate EPA intensity (kg CO2e / 2025 USD, without margins)."""
        idx = self._lookup_index(bea_code)
        return float(self.seef_usd2025[idx])

    def get_direct_factor(self, bea_code: str) -> float:
        """Return Scope 1 direct emission intensity (kg CO2e / 2025 USD)."""
        idx = self._lookup_index(bea_code)
        return float(self.direct_scope1_usd2025[idx])

    def get_sector_record(self, bea_code: str) -> dict[str, Any]:
        """Return the complete lookup row for a BEA 402 sector code."""
        idx = self._lookup_index(bea_code)
        row = self.df.iloc[idx].to_dict()
        return {k: (v.item() if hasattr(v, "item") else v) for k, v in row.items()}

    def cradle_to_gate_footprint_mt(
        self, sector_code: str, direct_output_usd: float
    ) -> float:
        """Exact EPA v1.3.0 cradle-to-gate footprint (metric tons CO2e) of direct demand."""
        if not math.isfinite(direct_output_usd) or direct_output_usd < 0.0:
            raise ValueError("direct_output_usd must be finite and non-negative.")
        return (direct_output_usd * self.get_factor(sector_code)) / 1000.0

    def estimate_shock_impact(
        self,
        sector_code: str,
        direct_output_usd: float,
        x_indirect: np.ndarray | None = None,
        x_induced: np.ndarray | None = None,
        codes: list[str] | None = None,
    ) -> EnvImpact:
        """Estimate carbon impact for a single-sector shock (plus optional induced vector)."""
        if not math.isfinite(direct_output_usd) or direct_output_usd < 0.0:
            raise ValueError("direct_output_usd must be finite and non-negative.")
        x_direct = np.zeros(len(self.codes), dtype=np.float64)
        x_direct[self._lookup_index(sector_code)] = float(direct_output_usd)
        return self.estimate_vector_impact(
            x_direct=x_direct,
            x_indirect=x_indirect,
            x_induced=x_induced,
            codes=codes,
        )

    def estimate_vector_impact(
        self,
        x_direct: np.ndarray,
        x_indirect: np.ndarray | None = None,
        x_induced: np.ndarray | None = None,
        codes: list[str] | None = None,
    ) -> EnvImpact:
        """Estimate carbon impact from 402-sector output vectors (in 2025 USD).

        Parameters
        ----------
        x_direct:
            Direct shock output vector in 2025 USD.
        x_indirect:
            Optional regional Type I indirect output vector (accepted for API
            symmetry with the SAM solver; NOT multiplied by ``m`` because EPA's
            cradle-to-gate factor ``m`` already captures all upstream Scope 2/3
            supply-chain tiers without double-counting).
        x_induced:
            Optional Type SAM induced output vector in 2025 USD generated by
            household spending. Multiplied by Scope 1 intensity ``b`` (never
            ``m``) so induced supply-chain emissions are counted exactly once.
        codes:
            Optional sector code order matching the input vectors; defaults to
            canonical BEA 402 ordering.
        """
        m_vec, b_vec = self._aligned_vectors(codes)
        x_dir = np.asarray(x_direct, dtype=np.float64)
        if x_dir.shape != m_vec.shape:
            raise ValueError(
                f"x_direct shape {x_dir.shape} does not match expected {m_vec.shape}."
            )
        if not np.all(np.isfinite(x_dir)) or np.any(x_dir < 0.0):
            raise ValueError("x_direct entries must be finite and non-negative.")

        if x_indirect is not None:
            x_ind = np.asarray(x_indirect, dtype=np.float64)
            if x_ind.shape != m_vec.shape:
                raise ValueError(
                    f"x_indirect shape {x_ind.shape} does not match expected {m_vec.shape}."
                )
            if not np.all(np.isfinite(x_ind)):
                raise ValueError("x_indirect entries must be finite.")

        if x_induced is not None:
            x_indu = np.asarray(x_induced, dtype=np.float64)
            if x_indu.shape != m_vec.shape:
                raise ValueError(
                    f"x_induced shape {x_indu.shape} does not match expected {m_vec.shape}."
                )
            if not np.all(np.isfinite(x_indu)) or np.any(x_indu < 0.0):
                raise ValueError("x_induced entries must be finite and non-negative.")
        else:
            x_indu = np.zeros_like(m_vec)

        # Scope 1 direct emissions at shocked facility/sector(s)
        direct_co2e_mt = float(np.dot(b_vec, x_dir) / 1000.0)

        # Scope 2/3 upstream supply-chain emissions (exact EPA cradle-to-gate residual)
        upstream_sc_co2e_mt = float(np.dot(m_vec - b_vec, x_dir) / 1000.0)

        # Induced household consumption emissions (Scope 1 across induced output vector)
        induced_co2e_mt = float(np.dot(b_vec, x_indu) / 1000.0)

        upstream_co2e_mt = upstream_sc_co2e_mt + induced_co2e_mt
        total_co2e_mt = direct_co2e_mt + upstream_co2e_mt

        direct_output_total = float(x_dir.sum())
        intensity_kg_per_usd = (
            (total_co2e_mt * 1000.0) / direct_output_total
            if direct_output_total > 0.0
            else 0.0
        )

        return EnvImpact(
            direct_co2e_mt=direct_co2e_mt,
            upstream_co2e_mt=upstream_co2e_mt,
            total_co2e_mt=total_co2e_mt,
            intensity_kg_per_usd=intensity_kg_per_usd,
            source=self.source_label,
        )

    def _lookup_index(self, bea_code: str) -> int:
        key = str(bea_code).strip()
        if key not in self._index:
            raise KeyError(f"Unknown BEA 402 sector code '{bea_code}'.")
        return self._index[key]

    def _aligned_vectors(
        self, codes: list[str] | None
    ) -> tuple[np.ndarray, np.ndarray]:
        if codes is None or codes == self.codes:
            return self.seef_usd2025, self.direct_scope1_usd2025
        idxs = [self._lookup_index(c) for c in codes]
        return self.seef_usd2025[idxs], self.direct_scope1_usd2025[idxs]
