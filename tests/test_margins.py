"""Tests for the BEA 402 Purchaser-to-Producer Price Margining Engine."""

from __future__ import annotations

import math

import duckdb
import numpy as np
import pandas as pd
import pytest

from opensam.ai.scenarios import SectorShockLeg
from opensam.engine.margins import (
    ALL_MARGIN_PROVIDER_CODES,
    BEA_MARGINS_PARQUET,
    MarginSplit,
    build_bea_margins_table,
    clear_margins_cache,
    get_margin_split,
    unmargin_into_legs,
    unmargin_purchaser_shock,
)
from opensam.schemas import NATIONAL_SECTORS_PARQUET

from .conftest import requires_raw_bea_margins

pytestmark = requires_raw_bea_margins

SHARE_COLUMNS = [
    "producer_share",
    "wholesale_share",
    "retail_share",
    "rail_share",
    "truck_share",
    "water_share",
    "air_share",
    "pipeline_share",
]

REQUIRED_COLUMNS = [
    "code",
    "name",
    "sector_group",
    "is_margined_commodity",
    "producer_share",
    "total_margin_share",
    "wholesale_share",
    "retail_share",
    "rail_share",
    "truck_share",
    "water_share",
    "air_share",
    "pipeline_share",
]


def _read_parquet(path) -> pd.DataFrame:
    con = duckdb.connect()
    try:
        escaped = str(path).replace("'", "''")
        return con.execute(f"SELECT * FROM read_parquet('{escaped}')").df()
    finally:
        con.close()


@pytest.fixture(scope="module")
def margins_df() -> pd.DataFrame:
    """Build bea_margins_2017.parquet from the real BEA Excel workbooks once per module."""
    df = build_bea_margins_table(out_parquet_path=BEA_MARGINS_PARQUET)
    clear_margins_cache()
    return df


@pytest.fixture(scope="module")
def valid_bea402_codes() -> set[str]:
    sec_df = _read_parquet(NATIONAL_SECTORS_PARQUET)
    return set(sec_df["code"].astype(str).tolist())


def test_parquet_persisted_with_402_sectors_and_zero_nans(
    margins_df: pd.DataFrame,
    valid_bea402_codes: set[str],
) -> None:
    assert BEA_MARGINS_PARQUET.exists()
    persisted = _read_parquet(BEA_MARGINS_PARQUET)

    assert len(margins_df) == 402
    assert len(persisted) == 402
    assert set(persisted["code"].astype(str)) == valid_bea402_codes
    assert not persisted.isna().any().any()

    for col in REQUIRED_COLUMNS:
        assert col in persisted.columns, f"Missing required column: {col}"


def test_every_sector_shares_sum_exactly_to_one(margins_df: pd.DataFrame) -> None:
    # Canonical default channel shares
    row_sums = margins_df[SHARE_COLUMNS].sum(axis=1)
    assert np.allclose(row_sums, 1.0, atol=1e-12)

    # producer_share + total_margin_share == 1.0
    assert np.allclose(
        margins_df["producer_share"] + margins_df["total_margin_share"],
        1.0,
        atol=1e-12,
    )

    # All individual shares bounded in [0, 1] and producer_share strictly > 0
    assert (margins_df["producer_share"] > 0.0).all()
    assert (margins_df["producer_share"] <= 1.0).all()
    for col in SHARE_COLUMNS[1:]:
        assert (margins_df[col] >= 0.0).all()
        assert (margins_df[col] <= 1.0).all()

    # Channel-specific PCE and Equipment splits also sum to 1.0 across all 402 rows
    pce_cols = [f"pce_{c}" for c in SHARE_COLUMNS]
    eq_cols = [f"eq_{c}" for c in SHARE_COLUMNS]
    assert np.allclose(margins_df[pce_cols].sum(axis=1), 1.0, atol=1e-12)
    assert np.allclose(margins_df[eq_cols].sum(axis=1), 1.0, atol=1e-12)


@pytest.mark.parametrize(
    "service_code",
    [
        "541511",  # Custom computer programming services
        "622000",  # Hospitals
        "541100",  # Legal services
        "722110",  # Full-service restaurants
        "221100",  # Electric power generation, transmission, and distribution
        "233240",  # Power and communication structures (construction)
    ],
)
def test_pure_services_and_utilities_unmargined(
    margins_df: pd.DataFrame,
    service_code: str,
) -> None:
    split = get_margin_split(service_code)
    assert isinstance(split, MarginSplit)
    assert split.is_margined_commodity is False
    assert split.producer_share == pytest.approx(1.0, abs=1e-12)
    assert split.total_margin_share == pytest.approx(0.0, abs=1e-12)
    assert split.wholesale_share == 0.0
    assert split.retail_share == 0.0
    assert split.transport_share == 0.0

    legs = unmargin_purchaser_shock(service_code, 50_000_000.0)
    assert legs == [(service_code, 50_000_000.0, "producer")]


def test_margin_providers_are_not_double_margined(margins_df: pd.DataFrame) -> None:
    for provider_code in sorted(ALL_MARGIN_PROVIDER_CODES):
        split = get_margin_split(provider_code)
        assert split.is_margined_commodity is False
        assert split.demand_channel == "margin_provider"
        assert split.producer_share == pytest.approx(1.0, abs=1e-12)
        assert split.total_margin_share == pytest.approx(0.0, abs=1e-12)


@pytest.mark.parametrize(
    ("code", "expected_ratio_lo", "expected_ratio_hi", "expected_w", "expected_r"),
    [
        ("325412", 0.35, 0.95, "424200", "446000"),  # Pharmaceuticals (BEA 196765/432930 = 0.4545)
        ("336111", 0.35, 0.95, "423100", "441000"),  # Automobiles (auto->eq 58608/83960 = 0.6980)
        ("336112", 0.35, 0.95, "423100", "441000"),  # Light trucks & SUVs (136403/210429 = 0.6482)
        ("31161A", 0.35, 0.95, "424400", "445000"),  # Meat slaughtering/processing (0.6043)
        ("311810", 0.35, 0.95, "424400", "445000"),  # Bread & bakery products (0.5611)
        ("311910", 0.35, 0.95, "424400", "445000"),  # Snack food manufacturing (0.5868)
        ("324110", 0.35, 0.95, "424700", "447000"),  # Petroleum refineries (0.5437)
        ("334111", 0.35, 0.95, "423400", "4B0000"),  # Electronic computers (0.6665 eq)
        ("335311", 0.35, 0.95, "423600", "452000"),  # Transformers (0.7551 eq)
    ],
)
def test_tangible_goods_have_realistic_bea_margins(
    margins_df: pd.DataFrame,
    code: str,
    expected_ratio_lo: float,
    expected_ratio_hi: float,
    expected_w: str,
    expected_r: str,
) -> None:
    split = get_margin_split(code)
    assert split.is_margined_commodity is True
    assert expected_ratio_lo <= split.producer_share < expected_ratio_hi
    assert split.wholesale_share > 0.0
    assert split.retail_share > 0.0
    assert split.transport_share > 0.0
    assert split.truck_share > 0.0
    assert split.rail_share > 0.0
    assert split.wholesale_sector_code == expected_w
    assert split.retail_sector_code == expected_r
    assert math.isclose(
        split.producer_share + split.wholesale_share + split.retail_share + split.transport_share,
        1.0,
        abs_tol=1e-12,
    )


def test_apparel_and_food_group_match_exact_bea_ratios(margins_df: pd.DataFrame) -> None:
    # Apparel (315000): exact BEA 2017 PCE ratio is 100,488 / 297,647 = 0.337608
    apparel = get_margin_split("315000")
    assert apparel.is_margined_commodity is True
    assert apparel.demand_channel == "pce"
    assert apparel.producer_share == pytest.approx(100488.0 / 297647.0, rel=1e-6)
    assert apparel.retail_share > apparel.wholesale_share > apparel.transport_share > 0.0
    assert apparel.retail_sector_code == "448000"

    # All 24 BEA 311* Food Manufacturing commodities are margined in [0.35, 0.95)
    food_rows = margins_df[margins_df["code"].str.startswith("311")]
    assert len(food_rows) >= 20
    assert bool(food_rows["is_margined_commodity"].all())
    assert (food_rows["producer_share"] >= 0.35).all()
    assert (food_rows["producer_share"] < 0.95).all()


def test_pce_vs_equipment_channel_structure_reflects_bea_pools(margins_df: pd.DataFrame) -> None:
    # For computers (334111), BEA PCE is retail-heavy while Private Equipment is wholesale-heavy
    comp_pce = get_margin_split("334111", demand_channel="pce")
    comp_eq = get_margin_split("334111", demand_channel="equipment")
    assert comp_pce.demand_channel == "pce"
    assert comp_eq.demand_channel == "equipment"
    assert comp_pce.retail_share > comp_pce.wholesale_share
    assert comp_eq.wholesale_share > comp_eq.retail_share
    assert comp_pce.producer_share == pytest.approx(20604.0 / 34107.0, rel=1e-6)
    assert comp_eq.producer_share == pytest.approx(31369.0 / 47063.0, rel=1e-6)

    # For automobiles (336111), explicit PCE vs Equipment channels differ sharply in BEA
    auto_pce = get_margin_split("336111", demand_channel="pce")
    auto_eq = get_margin_split("336111", demand_channel="equipment")
    assert auto_pce.producer_share == pytest.approx(20107.0 / 69901.0, rel=1e-6)
    assert auto_eq.producer_share == pytest.approx(58608.0 / 83960.0, rel=1e-6)


def test_unmargin_purchaser_shock_preserves_total_usd_across_all_402_sectors(
    margins_df: pd.DataFrame,
    valid_bea402_codes: set[str],
) -> None:
    shock_usd = 100_000_000.0
    for code in margins_df["code"].astype(str):
        legs = unmargin_purchaser_shock(code, shock_usd)
        assert len(legs) >= 1
        total_usd = sum(usd for _, usd, _ in legs)
        assert abs(total_usd - shock_usd) < 1e-6
        for leg_code, leg_usd, label in legs:
            assert leg_code in valid_bea402_codes, f"Invalid BEA 402 leg code {leg_code}"
            assert leg_usd > 0.0
            assert isinstance(label, str) and len(label) > 0

    # Signed negative purchaser shock (e.g., -$75M retail contraction) also preserves exact sum
    neg_legs = unmargin_purchaser_shock("325412", -75_000_000.0, demand_channel="pce")
    assert len(neg_legs) > 1
    assert all(usd < 0.0 for _, usd, _ in neg_legs)
    assert abs(sum(usd for _, usd, _ in neg_legs) - (-75_000_000.0)) < 1e-6


def test_unmargin_into_legs_returns_valid_sector_shock_legs(
    margins_df: pd.DataFrame,
    valid_bea402_codes: set[str],
) -> None:
    purchaser_usd = 100_000_000.0
    legs = unmargin_into_legs("311810", purchaser_usd, label_prefix="Grocery Bakery Spend")
    assert len(legs) >= 4
    assert all(isinstance(leg, SectorShockLeg) for leg in legs)
    assert all(leg.shock_type == "output" for leg in legs)
    assert all(leg.sector_code in valid_bea402_codes for leg in legs)
    assert abs(sum(leg.amount for leg in legs) - purchaser_usd) < 1e-6
    assert legs[0].sector_code == "311810"
    assert "Grocery Bakery Spend" in legs[0].label

    # Pure service collapses to single SectorShockLeg
    svc_legs = unmargin_into_legs("541511", 25_000_000.0)
    assert len(svc_legs) == 1
    assert svc_legs[0].sector_code == "541511"
    assert svc_legs[0].amount == pytest.approx(25_000_000.0, abs=1e-6)


def test_error_handling_for_invalid_inputs(margins_df: pd.DataFrame) -> None:
    with pytest.raises(KeyError):
        get_margin_split("999999")
    with pytest.raises(ValueError):
        get_margin_split("325412", demand_channel="invalid")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        unmargin_purchaser_shock("325412", float("nan"))
    with pytest.raises(ValueError):
        unmargin_purchaser_shock("325412", float("inf"))
