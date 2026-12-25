"""BEA 402 Purchaser-to-Producer Price Margining Engine for OpenSAM.

Converts Purchaser-Price expenditures (retail consumer spending, capital
equipment purchases, and delivered goods shocks) into their true BEA
Producer-Price bill of goods across:
  - Producing industry (factory-gate / farm-gate output)
  - Wholesale trade margin (`42*`)
  - Retail trade margin (`44*` / `45*` / `4B*`)
  - Freight transport margins (`481000` Air, `482000` Rail, `483000` Water,
    `484000` Truck, `486000` Pipeline)

100% derived from official BEA 2017 Benchmark Detail Use Tables (After
Redefinitions):
  - ``IOUse_After_Redefinitions_PRO_Detail.xlsx`` (sheet ``2017``, Producers' Value)
  - ``IOUse_After_Redefinitions_PUR_Detail.xlsx`` (sheet ``2017``, Purchasers' Value)
  - ``IOMake_After_Redefinitions_PRO_Detail.xlsx`` (sheet ``2017``, for mapping the
    4 industry-only codes in ``national_sectors_2025.parquet`` to primary commodities)

Accounting identity in BEA Use Tables (per final-demand column c):
  - For tangible commodities i: ``PUR[i, c] >= PRO[i, c]``; the excess
    ``PUR[i, c] - PRO[i, c]`` is the exact total trade + transport margin added
    between factory gate and purchaser.
  - For the 24 trade & freight margin sectors m: ``PRO[m, c] >= PUR[m, c]``;
    the reduction ``PRO[m, c] - PUR[m, c]`` is the exact margin pool moved out
    of margin rows into commodity rows, so ``sum(PUR - PRO) == sum(PRO - PUR)``
    up to BEA integer-million rounding across PCE (``F01000``), Private
    Equipment Investment (``F02E00``), and Other Final Uses.
  - For pure services, utilities, construction, and margin providers:
    ``PUR == PRO`` -> ``producer_share = 1.0``, ``total_margin_share = 0.0``.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Literal

import duckdb
import openpyxl
import pandas as pd
from pydantic import BaseModel, Field, model_validator

from opensam.ai.scenarios import SectorShockLeg
from opensam.schemas import NATIONAL_SECTORS_PARQUET, PROCESSED_DIR, RAW_DIR

DemandChannel = Literal["pce", "equipment", "auto"]

# Canonical paths
BEA_EXTRACTED_DIR: Path = RAW_DIR / "bea_io" / "extracted"
DETAIL_USE_PRO_XLSX: Path = BEA_EXTRACTED_DIR / "IOUse_After_Redefinitions_PRO_Detail.xlsx"
DETAIL_USE_PUR_XLSX: Path = BEA_EXTRACTED_DIR / "IOUse_After_Redefinitions_PUR_Detail.xlsx"
BEA_MARGINS_PARQUET: Path = PROCESSED_DIR / "bea_margins_2017.parquet"

BEA_MARGINS_SOURCE: str = (
    "BEA 2017 Benchmark Detail Use Tables After Redefinitions "
    "(IOUse_After_Redefinitions_PUR_Detail vs PRO_Detail)"
)

# Exact BEA 2017 Detail margin-provider commodity rows (PRO > PUR in Use Tables)
WHOLESALE_MARGIN_CODES: tuple[str, ...] = (
    "423100",
    "423400",
    "423600",
    "423800",
    "423A00",
    "424200",
    "424400",
    "424700",
    "424A00",
    "425000",
)

RETAIL_MARGIN_CODES: tuple[str, ...] = (
    "441000",
    "444000",
    "445000",
    "446000",
    "447000",
    "448000",
    "452000",
    "454000",
    "4B0000",
)

TRANSPORT_MARGIN_CODES: dict[str, str] = {
    "rail": "482000",
    "truck": "484000",
    "water": "483000",
    "air": "481000",
    "pipeline": "486000",
}

ALL_MARGIN_PROVIDER_CODES: frozenset[str] = frozenset(
    (*WHOLESALE_MARGIN_CODES, *RETAIL_MARGIN_CODES, *TRANSPORT_MARGIN_CODES.values())
)

# Positive domestic/export final-use columns other than PCE (F01000) and Private Equipment (F02E00)
OTHER_FINAL_DEMAND_COLS: tuple[str, ...] = (
    "F02N00",  # Nonres private fixed investment in intellectual property products
    "F02R00",  # Residential private fixed investment
    "F02S00",  # Nonres private fixed investment in structures
    "F04000",  # Exports of goods and services
    "F06E00",  # Federal defense gross investment in equipment
    "F06N00",  # Federal defense gross investment in IP products
    "F07E00",  # Federal nondefense gross investment in equipment
    "F07N00",  # Federal nondefense gross investment in IP products
    "F10E00",  # State & local gross investment in equipment
    "F10N00",  # State & local gross investment in IP products
)

# The 4 industry codes in national_sectors_2025.parquet that have no identically-named
# commodity row in BEA's Use Table; mapped to their primary commodity from the 2017 Make Table.
INDUSTRY_TO_PRIMARY_COMMODITY: dict[str, str] = {
    "331314": "331313",  # Secondary smelting of aluminum -> primary aluminum commodity (97.1%)
    "S00101": "221100",  # Federal electric utilities -> electric power (99.9%)
    "S00201": "485000",  # S&L government passenger transit -> transit (99.9%)
    "S00202": "221100",  # S&L government electric utilities -> electric power (100.0%)
}

_COMPONENT_LABELS: dict[str, str] = {
    "producer": "Producer value",
    "wholesale_margin": "Wholesale trade margin",
    "retail_margin": "Retail trade margin",
    "truck_transport_margin": "Truck freight margin",
    "rail_transport_margin": "Rail freight margin",
    "water_transport_margin": "Water freight margin",
    "air_transport_margin": "Air freight margin",
    "pipeline_transport_margin": "Pipeline transport margin",
}


class MarginSplit(BaseModel):
    """Purchaser-to-producer price margin split for a single BEA 402 commodity."""

    code: str = Field(..., min_length=1, description="BEA 402 detail sector code.")
    name: str = Field(..., min_length=1, description="BEA 402 sector title.")
    sector_group: str = Field(..., min_length=1, description="BEA major sector group.")
    is_margined_commodity: bool = Field(
        ...,
        description="True for tangible goods with PUR > PRO in BEA final demand; False for services.",
    )
    demand_channel: str = Field(
        ...,
        description=(
            "Resolved BEA final-demand channel used to derive shares "
            "('pce', 'equipment', 'other_final_demand', 'unmargined', or 'margin_provider')."
        ),
    )
    producer_share: float = Field(..., ge=0.0, le=1.0)
    total_margin_share: float = Field(..., ge=0.0, le=1.0)
    wholesale_share: float = Field(..., ge=0.0, le=1.0)
    retail_share: float = Field(..., ge=0.0, le=1.0)
    rail_share: float = Field(..., ge=0.0, le=1.0)
    truck_share: float = Field(..., ge=0.0, le=1.0)
    water_share: float = Field(..., ge=0.0, le=1.0)
    air_share: float = Field(..., ge=0.0, le=1.0)
    pipeline_share: float = Field(..., ge=0.0, le=1.0)
    wholesale_sector_code: str = Field(
        default="",
        description="Matched BEA 402 wholesale trade sector (42*) for margin routing.",
    )
    retail_sector_code: str = Field(
        default="",
        description="Matched BEA 402 retail trade sector (44*/45*/4B*) for margin routing.",
    )
    source: str = Field(default=BEA_MARGINS_SOURCE)

    @property
    def transport_share(self) -> float:
        """Combined rail + truck + water + air + pipeline freight margin share."""
        return float(
            self.rail_share
            + self.truck_share
            + self.water_share
            + self.air_share
            + self.pipeline_share
        )

    @model_validator(mode="after")
    def _validate_accounting_conservation(self) -> MarginSplit:
        comp_margin = (
            self.wholesale_share
            + self.retail_share
            + self.rail_share
            + self.truck_share
            + self.water_share
            + self.air_share
            + self.pipeline_share
        )
        if not math.isclose(self.producer_share + self.total_margin_share, 1.0, abs_tol=1e-6):
            raise ValueError(
                f"MarginSplit({self.code}): producer_share ({self.producer_share:.6f}) + "
                f"total_margin_share ({self.total_margin_share:.6f}) must equal 1.0."
            )
        if not math.isclose(comp_margin, self.total_margin_share, abs_tol=1e-6):
            raise ValueError(
                f"MarginSplit({self.code}): component margin sum ({comp_margin:.6f}) must "
                f"equal total_margin_share ({self.total_margin_share:.6f})."
            )
        if self.wholesale_share > 0.0 and not self.wholesale_sector_code:
            raise ValueError(
                f"MarginSplit({self.code}): wholesale_sector_code required when wholesale_share > 0."
            )
        if self.retail_share > 0.0 and not self.retail_sector_code:
            raise ValueError(
                f"MarginSplit({self.code}): retail_sector_code required when retail_share > 0."
            )
        return self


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
        con.register("bea_margins_df", df)
        escaped = str(path).replace("'", "''")
        con.execute(f"COPY bea_margins_df TO '{escaped}' (FORMAT PARQUET)")
    finally:
        con.close()


def _to_float(val: Any) -> float:
    if val is None:
        return 0.0
    if isinstance(val, (int, float)):
        fval = float(val)
        return fval if math.isfinite(fval) else 0.0
    text = str(val).strip()
    if text in ("", "...", "---", "n.a.", "N/A"):
        return 0.0
    fval = float(text)
    return fval if math.isfinite(fval) else 0.0


def _load_bea_use_table(
    xlsx_path: Path,
    sheet_name: str = "2017",
    target_cols: tuple[str, ...] = ("F01000", "F02E00", *OTHER_FINAL_DEMAND_COLS, "T004"),
) -> dict[str, dict[str, float]]:
    """Parse final-demand columns from a BEA 2017 Detail Use workbook (PRO or PUR)."""
    if not xlsx_path.exists():
        raise FileNotFoundError(f"BEA Use Table workbook not found: {xlsx_path}")

    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    try:
        rows = list(wb[sheet_name].iter_rows(values_only=True))
    finally:
        wb.close()

    # Locate the code header row containing '1111A0'
    hdr_idx: int | None = None
    for idx, row in enumerate(rows[:12]):
        if any(str(cell).strip() == "1111A0" for cell in row if cell is not None):
            hdr_idx = idx
            break
    if hdr_idx is None:
        raise ValueError(f"Could not locate BEA column header row in {xlsx_path}")

    col_names = [str(x).strip() if x is not None else "" for x in rows[hdr_idx - 1]]
    col_codes = [str(x).strip() if x is not None else "" for x in rows[hdr_idx]]

    col_index: dict[str, int] = {}
    for j, (code, name) in enumerate(zip(col_codes, col_names, strict=False)):
        key = code
        if not key and name == "Total Final Uses (GDP)":
            key = "T004"
        elif not key and name == "Total Commodity Output":
            key = "T007"
        if key in target_cols:
            col_index[key] = j

    missing_cols = [c for c in target_cols if c not in col_index]
    if missing_cols:
        raise ValueError(f"Missing expected final-demand columns {missing_cols} in {xlsx_path}")

    table: dict[str, dict[str, float]] = {}
    for row in rows[hdr_idx + 1 :]:
        raw_code = row[0] if row else None
        code = str(raw_code).strip() if raw_code is not None else ""
        if code == "T005":
            break
        if not code:
            continue
        table[code] = {
            col: _to_float(row[col_j]) if col_j < len(row) else 0.0
            for col, col_j in col_index.items()
        }
    return table


def _compute_channel_pool_weights(
    pro: dict[str, dict[str, float]],
    pur: dict[str, dict[str, float]],
    columns: tuple[str, ...],
) -> dict[str, float]:
    """Compute exact normalized margin pool shares (PRO - PUR) across trade & freight modes."""

    def _margin_out(sector_code: str) -> float:
        total = 0.0
        pro_row = pro.get(sector_code)
        if pro_row is None:
            return 0.0
        pur_row = pur.get(sector_code)
        for col in columns:
            v_pro = pro_row.get(col, 0.0)
            v_pur = pur_row.get(col, 0.0) if pur_row is not None else 0.0
            if v_pro > v_pur:
                total += v_pro - v_pur
        return total

    raw_pools = {
        "wholesale": sum(_margin_out(c) for c in WHOLESALE_MARGIN_CODES),
        "retail": sum(_margin_out(c) for c in RETAIL_MARGIN_CODES),
        "rail": _margin_out(TRANSPORT_MARGIN_CODES["rail"]),
        "truck": _margin_out(TRANSPORT_MARGIN_CODES["truck"]),
        "water": _margin_out(TRANSPORT_MARGIN_CODES["water"]),
        "air": _margin_out(TRANSPORT_MARGIN_CODES["air"]),
        "pipeline": _margin_out(TRANSPORT_MARGIN_CODES["pipeline"]),
    }
    pool_total = sum(raw_pools.values())
    if pool_total <= 0.0:
        raise ValueError(f"Zero total BEA margin pool for columns {columns}")
    return {k: v / pool_total for k, v in raw_pools.items()}


def _wholesale_sector_for_commodity(code: str, sector_group: str) -> str:
    """Map a margined BEA 402 commodity code to its primary BEA wholesale sector (42*)."""
    if code.startswith(("3361", "3362", "3363")):
        return "423100"  # Motor vehicle and motor vehicle parts and supplies
    if code.startswith(("3341", "3342", "3343", "3344", "3345", "3391")):
        return "423400"  # Professional and commercial equipment and supplies
    if code.startswith("335"):
        return "423600"  # Household appliances and electrical and electronic goods
    if code.startswith("333"):
        return "423800"  # Machinery, equipment, and supplies
    if code.startswith("3254"):
        return "424200"  # Drugs and druggists' sundries
    if code.startswith(("111", "112", "114", "311", "3121")):
        return "424400"  # Grocery and related product wholesalers
    if code.startswith(("211", "324")):
        return "424700"  # Petroleum and petroleum products
    if sector_group == "Durable Goods Manufacturing" or code.startswith(
        ("113", "212", "321", "327", "331", "332", "336", "337", "339")
    ):
        return "423A00"  # Other durable goods merchant wholesalers
    return "424A00"  # Other nondurable goods merchant wholesalers


def _retail_sector_for_commodity(code: str) -> str:
    """Map a margined BEA 402 commodity code to its primary BEA retail sector (44*/45*/4B*)."""
    if code.startswith(("3361", "3362", "3363")) or code == "336991":
        return "441000"  # Motor vehicle and parts dealers
    if code.startswith(("321", "327", "332")) or code in ("111400", "333112"):
        return "444000"  # Building material and garden equipment and supplies dealers
    if code.startswith(("111", "112", "114", "311", "3121")):
        return "445000"  # Food and beverage stores
    if code.startswith(("3254", "3256", "3391")):
        return "446000"  # Health and personal care stores
    if code == "324110":
        return "447000"  # Gasoline stations
    if code.startswith(("315", "316")) or code == "339910":
        return "448000"  # Clothing and clothing accessories stores
    if code.startswith(("334", "3352", "337", "3399", "5111", "5121", "5122")):
        return "4B0000"  # All other retail (furniture, electronics/appliances, sporting/books/misc)
    return "452000"  # General merchandise stores


def _allocate_margin_shares(
    pro_val: float,
    pur_val: float,
    pool_weights: dict[str, float],
) -> tuple[float, float, dict[str, float]]:
    """Compute exact (producer_share, total_margin_share, component_shares) summing to 1.0."""
    producer_share = pro_val / pur_val
    total_margin_share = 1.0 - producer_share
    shares = {k: total_margin_share * w for k, w in pool_weights.items()}
    return producer_share, total_margin_share, shares


def build_bea_margins_table(
    pro_xlsx_path: Path = DETAIL_USE_PRO_XLSX,
    pur_xlsx_path: Path = DETAIL_USE_PUR_XLSX,
    national_sectors_path: Path = NATIONAL_SECTORS_PARQUET,
    out_parquet_path: Path | None = BEA_MARGINS_PARQUET,
) -> pd.DataFrame:
    """Build and persist the 402-sector BEA 2017 purchaser-to-producer margin table.

    Every producer share is ``PRO / PUR`` directly from BEA's official 2017 Detail
    Use Tables (After Redefinitions), and every trade/transport share is allocated
    proportionally from BEA's exact ``PRO - PUR`` margin pools for ``F01000`` (PCE),
    ``F02E00`` (Private Equipment Investment), and other positive final uses so that
    ``producer_share + wholesale + retail + rail + truck + water + air + pipeline == 1.0``
    to full float64 precision for every one of the 402 BEA detail sectors.
    """
    if not national_sectors_path.exists():
        raise FileNotFoundError(f"National sectors parquet not found: {national_sectors_path}")

    sectors_df = _read_parquet(national_sectors_path)
    pro = _load_bea_use_table(pro_xlsx_path, sheet_name="2017")
    pur = _load_bea_use_table(pur_xlsx_path, sheet_name="2017")

    pce_pool = _compute_channel_pool_weights(pro, pur, ("F01000",))
    eq_pool = _compute_channel_pool_weights(pro, pur, ("F02E00",))
    other_fd_pool = _compute_channel_pool_weights(pro, pur, OTHER_FINAL_DEMAND_COLS)

    records: list[dict[str, Any]] = []
    for row in sectors_df[["code", "name", "sector_group"]].itertuples(index=False):
        code = str(row.code)
        name = str(row.name)
        sector_group = str(row.sector_group)

        # Map the 4 industry-only codes to their Make-table primary commodity
        comm_code = INDUSTRY_TO_PRIMARY_COMMODITY.get(code, code)

        # Margin providers themselves are never margined (in Use tables PRO >= PUR)
        is_margin_provider = code in ALL_MARGIN_PROVIDER_CODES or comm_code in ALL_MARGIN_PROVIDER_CODES

        pro_row = pro.get(comm_code, {})
        pur_row = pur.get(comm_code, {})

        pce_pro = float(pro_row.get("F01000", 0.0))
        pce_pur = float(pur_row.get("F01000", 0.0))
        eq_pro = float(pro_row.get("F02E00", 0.0))
        eq_pur = float(pur_row.get("F02E00", 0.0))
        other_fd_pro = float(sum(pro_row.get(c, 0.0) for c in OTHER_FINAL_DEMAND_COLS))
        other_fd_pur = float(sum(pur_row.get(c, 0.0) for c in OTHER_FINAL_DEMAND_COLS))

        has_pce_margin = (not is_margin_provider) and (pce_pro > 0.0) and (pce_pur > pce_pro)
        has_eq_margin = (not is_margin_provider) and (eq_pro > 0.0) and (eq_pur > eq_pro)
        has_other_fd_margin = (
            (not is_margin_provider) and (other_fd_pro > 0.0) and (other_fd_pur > other_fd_pro)
        )

        # Compute channel-specific splits (for explicit demand_channel='pce' / 'equipment')
        zero_comp = {
            "wholesale": 0.0,
            "retail": 0.0,
            "rail": 0.0,
            "truck": 0.0,
            "water": 0.0,
            "air": 0.0,
            "pipeline": 0.0,
        }

        if has_pce_margin:
            pce_ps, pce_ms, pce_comp = _allocate_margin_shares(pce_pro, pce_pur, pce_pool)
        else:
            pce_ps, pce_ms, pce_comp = 1.0, 0.0, zero_comp

        if has_eq_margin:
            eq_ps, eq_ms, eq_comp = _allocate_margin_shares(eq_pro, eq_pur, eq_pool)
        else:
            eq_ps, eq_ms, eq_comp = 1.0, 0.0, zero_comp

        # Resolve canonical 'auto' channel (dominant final-demand channel by purchaser volume)
        if is_margin_provider:
            is_margined = False
            default_channel = "margin_provider"
            ps, ms, comp = 1.0, 0.0, zero_comp
        elif has_pce_margin and has_eq_margin:
            is_margined = True
            if pce_pur >= eq_pur:
                default_channel = "pce"
                ps, ms, comp = pce_ps, pce_ms, pce_comp
            else:
                default_channel = "equipment"
                ps, ms, comp = eq_ps, eq_ms, eq_comp
        elif has_pce_margin:
            is_margined = True
            default_channel = "pce"
            ps, ms, comp = pce_ps, pce_ms, pce_comp
        elif has_eq_margin:
            is_margined = True
            default_channel = "equipment"
            ps, ms, comp = eq_ps, eq_ms, eq_comp
        elif has_other_fd_margin:
            is_margined = True
            default_channel = "other_final_demand"
            ps, ms, comp = _allocate_margin_shares(other_fd_pro, other_fd_pur, other_fd_pool)
        else:
            is_margined = False
            default_channel = "unmargined"
            ps, ms, comp = 1.0, 0.0, zero_comp

        w_sector = _wholesale_sector_for_commodity(code, sector_group) if is_margined else ""
        r_sector = _retail_sector_for_commodity(code) if is_margined else ""

        records.append(
            {
                "code": code,
                "name": name,
                "sector_group": sector_group,
                "is_margined_commodity": bool(is_margined),
                "default_channel": default_channel,
                "producer_share": float(ps),
                "total_margin_share": float(ms),
                "wholesale_share": float(comp["wholesale"]),
                "retail_share": float(comp["retail"]),
                "rail_share": float(comp["rail"]),
                "truck_share": float(comp["truck"]),
                "water_share": float(comp["water"]),
                "air_share": float(comp["air"]),
                "pipeline_share": float(comp["pipeline"]),
                "wholesale_sector_code": w_sector,
                "retail_sector_code": r_sector,
                "has_pce_margin": bool(has_pce_margin),
                "pce_pro_m": float(pce_pro),
                "pce_pur_m": float(pce_pur),
                "pce_producer_share": float(pce_ps),
                "pce_total_margin_share": float(pce_ms),
                "pce_wholesale_share": float(pce_comp["wholesale"]),
                "pce_retail_share": float(pce_comp["retail"]),
                "pce_rail_share": float(pce_comp["rail"]),
                "pce_truck_share": float(pce_comp["truck"]),
                "pce_water_share": float(pce_comp["water"]),
                "pce_air_share": float(pce_comp["air"]),
                "pce_pipeline_share": float(pce_comp["pipeline"]),
                "has_equipment_margin": bool(has_eq_margin),
                "eq_pro_m": float(eq_pro),
                "eq_pur_m": float(eq_pur),
                "eq_producer_share": float(eq_ps),
                "eq_total_margin_share": float(eq_ms),
                "eq_wholesale_share": float(eq_comp["wholesale"]),
                "eq_retail_share": float(eq_comp["retail"]),
                "eq_rail_share": float(eq_comp["rail"]),
                "eq_truck_share": float(eq_comp["truck"]),
                "eq_water_share": float(eq_comp["water"]),
                "eq_air_share": float(eq_comp["air"]),
                "eq_pipeline_share": float(eq_comp["pipeline"]),
            }
        )

    df = pd.DataFrame(records)

    if out_parquet_path is not None:
        _write_parquet(df, out_parquet_path)
        if out_parquet_path.resolve() == BEA_MARGINS_PARQUET.resolve():
            clear_margins_cache()

    return df


# ---------------------------------------------------------------------------
# Fast Cached Lookup & Unmargining API
# ---------------------------------------------------------------------------

_MARGINS_CACHE: dict[Path, dict[str, dict[str, Any]]] = {}


def clear_margins_cache() -> None:
    """Clear the in-memory BEA margins table cache."""
    _MARGINS_CACHE.clear()


def _load_margins_index(parquet_path: Path = BEA_MARGINS_PARQUET) -> dict[str, dict[str, Any]]:
    resolved = parquet_path.resolve()
    cached = _MARGINS_CACHE.get(resolved)
    if cached is not None:
        return cached

    if not parquet_path.exists():
        df = build_bea_margins_table(out_parquet_path=parquet_path)
    else:
        df = _read_parquet(parquet_path)

    index: dict[str, dict[str, Any]] = {
        str(rec["code"]): rec for rec in df.to_dict(orient="records")
    }
    _MARGINS_CACHE[resolved] = index
    return index


def get_margin_split(
    sector_code: str,
    demand_channel: DemandChannel = "auto",
    *,
    parquet_path: Path = BEA_MARGINS_PARQUET,
) -> MarginSplit:
    """Return the BEA 2017 purchaser-to-producer MarginSplit for a BEA 402 sector.

    Args:
        sector_code: 6-character BEA 402 detail code (e.g., '325412', '336111', '541511').
        demand_channel: Final-demand channel:
            - ``'auto'``: dominant BEA final-demand channel (PCE vs Equipment vs Other FD).
            - ``'pce'``: Personal Consumption Expenditures (``F01000``) when available,
              otherwise falls back to the commodity's canonical BEA final-demand channel.
            - ``'equipment'``: Nonresidential Private Equipment (``F02E00``) when available,
              otherwise falls back to the commodity's canonical BEA final-demand channel.
        parquet_path: Path to ``bea_margins_2017.parquet``.
    """
    if demand_channel not in ("auto", "pce", "equipment"):
        raise ValueError(
            f"Unsupported demand_channel: {demand_channel!r}. "
            "Expected one of 'auto', 'pce', 'equipment'."
        )

    index = _load_margins_index(parquet_path)
    code_key = str(sector_code).strip()
    rec = index.get(code_key)
    if rec is None:
        raise KeyError(f"Unknown BEA 402 sector code: {sector_code!r}")

    is_margined = bool(rec["is_margined_commodity"])
    w_code = str(rec["wholesale_sector_code"])
    r_code = str(rec["retail_sector_code"])

    if demand_channel == "pce" and bool(rec["has_pce_margin"]):
        return MarginSplit(
            code=str(rec["code"]),
            name=str(rec["name"]),
            sector_group=str(rec["sector_group"]),
            is_margined_commodity=True,
            demand_channel="pce",
            producer_share=float(rec["pce_producer_share"]),
            total_margin_share=float(rec["pce_total_margin_share"]),
            wholesale_share=float(rec["pce_wholesale_share"]),
            retail_share=float(rec["pce_retail_share"]),
            rail_share=float(rec["pce_rail_share"]),
            truck_share=float(rec["pce_truck_share"]),
            water_share=float(rec["pce_water_share"]),
            air_share=float(rec["pce_air_share"]),
            pipeline_share=float(rec["pce_pipeline_share"]),
            wholesale_sector_code=w_code,
            retail_sector_code=r_code,
        )

    if demand_channel == "equipment" and bool(rec["has_equipment_margin"]):
        return MarginSplit(
            code=str(rec["code"]),
            name=str(rec["name"]),
            sector_group=str(rec["sector_group"]),
            is_margined_commodity=True,
            demand_channel="equipment",
            producer_share=float(rec["eq_producer_share"]),
            total_margin_share=float(rec["eq_total_margin_share"]),
            wholesale_share=float(rec["eq_wholesale_share"]),
            retail_share=float(rec["eq_retail_share"]),
            rail_share=float(rec["eq_rail_share"]),
            truck_share=float(rec["eq_truck_share"]),
            water_share=float(rec["eq_water_share"]),
            air_share=float(rec["eq_air_share"]),
            pipeline_share=float(rec["eq_pipeline_share"]),
            wholesale_sector_code=w_code,
            retail_sector_code=r_code,
        )

    return MarginSplit(
        code=str(rec["code"]),
        name=str(rec["name"]),
        sector_group=str(rec["sector_group"]),
        is_margined_commodity=is_margined,
        demand_channel=str(rec["default_channel"]),
        producer_share=float(rec["producer_share"]),
        total_margin_share=float(rec["total_margin_share"]),
        wholesale_share=float(rec["wholesale_share"]),
        retail_share=float(rec["retail_share"]),
        rail_share=float(rec["rail_share"]),
        truck_share=float(rec["truck_share"]),
        water_share=float(rec["water_share"]),
        air_share=float(rec["air_share"]),
        pipeline_share=float(rec["pipeline_share"]),
        wholesale_sector_code=w_code,
        retail_sector_code=r_code,
    )


def unmargin_purchaser_shock(
    sector_code: str,
    purchaser_usd: float,
    demand_channel: DemandChannel = "auto",
    *,
    parquet_path: Path = BEA_MARGINS_PARQUET,
) -> list[tuple[str, float, str]]:
    """Decompose a purchaser-price expenditure into exact producer-price BEA 402 legs.

    Args:
        sector_code: BEA 402 detail commodity/industry code.
        purchaser_usd: Signed expenditure in purchaser-price USD.
        demand_channel: ``'auto'``, ``'pce'``, or ``'equipment'``.
        parquet_path: Path to ``bea_margins_2017.parquet``.

    Returns:
        List of ``(bea_sector_code, producer_usd, component_label)`` tuples whose
        amounts sum to ``purchaser_usd`` to machine precision. For pure services,
        utilities, construction, and margin-provider sectors, returns
        ``[(sector_code, float(purchaser_usd), "producer")]``.
    """
    if not math.isfinite(purchaser_usd):
        raise ValueError(f"purchaser_usd must be finite, got {purchaser_usd!r}")

    split = get_margin_split(sector_code, demand_channel=demand_channel, parquet_path=parquet_path)
    amount = float(purchaser_usd)

    if not split.is_margined_commodity or split.total_margin_share <= 0.0:
        return [(split.code, amount, "producer")]

    raw_components: list[tuple[str, float, str]] = [
        (split.code, split.producer_share, "producer"),
        (split.wholesale_sector_code, split.wholesale_share, "wholesale_margin"),
        (split.retail_sector_code, split.retail_share, "retail_margin"),
        (TRANSPORT_MARGIN_CODES["truck"], split.truck_share, "truck_transport_margin"),
        (TRANSPORT_MARGIN_CODES["rail"], split.rail_share, "rail_transport_margin"),
        (TRANSPORT_MARGIN_CODES["water"], split.water_share, "water_transport_margin"),
        (TRANSPORT_MARGIN_CODES["air"], split.air_share, "air_transport_margin"),
        (TRANSPORT_MARGIN_CODES["pipeline"], split.pipeline_share, "pipeline_transport_margin"),
    ]

    legs: list[tuple[str, float, str]] = [
        (leg_code, amount * share, comp_label)
        for leg_code, share, comp_label in raw_components
        if leg_code and share > 0.0
    ]
    return legs


def unmargin_into_legs(
    sector_code: str,
    purchaser_usd: float,
    demand_channel: DemandChannel = "auto",
    *,
    label_prefix: str = "",
    parquet_path: Path = BEA_MARGINS_PARQUET,
) -> list[SectorShockLeg]:
    """Convert a purchaser-price shock into ``SectorShockLeg`` objects for linear superposition.

    Each returned leg uses ``shock_type="output"`` with a verified BEA 402 sector code
    so ``opensam.ai.scenarios.run_composite_scenario`` (or ``sam.py`` / ``server.py``)
    can evaluate any retail, consumer, or capital-equipment purchaser-price shock via
    exact linear superposition.
    """
    split = get_margin_split(sector_code, demand_channel=demand_channel, parquet_path=parquet_path)
    raw_legs = unmargin_purchaser_shock(
        sector_code,
        purchaser_usd,
        demand_channel=demand_channel,
        parquet_path=parquet_path,
    )
    prefix = f"{label_prefix.strip()} — " if label_prefix.strip() else f"{split.name} — "
    abs_total = abs(float(purchaser_usd))

    shock_legs: list[SectorShockLeg] = []
    for leg_code, leg_usd, comp_key in raw_legs:
        comp_title = _COMPONENT_LABELS.get(comp_key, comp_key)
        pct = (abs(leg_usd) / abs_total * 100.0) if abs_total > 0.0 else 0.0
        shock_legs.append(
            SectorShockLeg(
                sector_code=leg_code,
                shock_type="output",
                amount=leg_usd,
                label=f"{prefix}{comp_title} ({pct:.1f}%)",
            )
        )
    return shock_legs


if __name__ == "__main__":
    df = build_bea_margins_table()
    margined = int(df["is_margined_commodity"].sum())
    print(f"Built {BEA_MARGINS_PARQUET} ({len(df)} sectors, {margined} margined commodities)")
