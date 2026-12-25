"""Comprehensive tests for BEA 402-sector National I-O & 2025 RAS Core."""

from __future__ import annotations

import json

import duckdb
import numpy as np
import pytest

from opensam.engine.national_io import NationalIOModel
from opensam.schemas import (
    BEA_NAICS_CROSSWALK_PARQUET,
    NATIONAL_IO_2017_NPZ,
    NATIONAL_IO_2025_NPZ,
    NATIONAL_SECTORS_PARQUET,
    NATIONAL_SUMMARY_META_JSON,
    SectorInfo,
)

from .conftest import requires_national_io

pytestmark = requires_national_io

EXPECTED_NPZ_KEYS = {
    "codes",
    "A_dom",
    "L_dom",
    "B_dom",
    "D",
    "U_dom",
    "M",
    "V",
    "x",
    "va",
    "comp",
    "topi",
    "gos",
    "pce",
    "fd_dom",
}


@pytest.fixture(scope="module")
def model_2025() -> NationalIOModel:
    return NationalIOModel.build_if_missing(year=2025)


@pytest.fixture(scope="module")
def model_2017() -> NationalIOModel:
    return NationalIOModel.build_if_missing(year=2017)


def test_artifacts_and_npz_keys_exist(model_2025: NationalIOModel) -> None:
    for path in (
        NATIONAL_IO_2017_NPZ,
        NATIONAL_IO_2025_NPZ,
        NATIONAL_SECTORS_PARQUET,
        BEA_NAICS_CROSSWALK_PARQUET,
        NATIONAL_SUMMARY_META_JSON,
    ):
        assert path.exists(), f"Missing artifact: {path}"

    for npz_path in (NATIONAL_IO_2017_NPZ, NATIONAL_IO_2025_NPZ):
        with np.load(npz_path, allow_pickle=False) as data:
            assert EXPECTED_NPZ_KEYS.issubset(set(data.files))
            assert len(data["codes"]) == 402
            for key in ("A_dom", "L_dom", "B_dom", "D", "U_dom", "M", "V"):
                assert data[key].shape == (402, 402)
                assert np.all(np.isfinite(data[key]))
            for key in ("x", "va", "comp", "topi", "gos", "pce", "fd_dom"):
                assert data[key].shape == (402,)
                assert np.all(np.isfinite(data[key]))


def test_exact_sector_count_and_schema(model_2025: NationalIOModel) -> None:
    assert len(model_2025.codes) == 402
    assert len(model_2025.sectors_df) == 402
    expected_cols = list(SectorInfo.model_fields.keys())
    assert list(model_2025.sectors_df.columns) == expected_cols

    # Every row validates against SectorInfo Pydantic model
    for record in model_2025.sectors_df.to_dict(orient="records"):
        info = SectorInfo(**record)
        assert info.national_output_m > 0.0
        assert info.national_employment >= 0.0
        assert info.pce_share >= 0.0


def test_spectral_radius_and_nonnegativity(
    model_2017: NationalIOModel, model_2025: NationalIOModel
) -> None:
    for label, model in (("2017", model_2017), ("2025", model_2025)):
        assert np.all(model.A_dom >= 0.0), f"{label} A_dom has negative entries"
        assert np.all(model.L_dom >= 0.0), f"{label} L_dom has negative entries"
        rho = float(np.max(np.abs(np.linalg.eigvals(model.A_dom))))
        assert 0.0 < rho < 1.0, f"{label} spectral radius out of bounds: {rho}"


def test_leontief_and_ras_accounting_identities(
    model_2017: NationalIOModel, model_2025: NationalIOModel
) -> None:
    eye = np.eye(402)
    for model in (model_2017, model_2025):
        assert np.allclose((eye - model.A_dom) @ model.L_dom, eye, atol=1e-9)
        assert np.allclose(model.L_dom @ model.fd_dom, model.x, rtol=1e-9, atol=1e-6)

    # 2025 RAS column balance: domestic intermediates + intermediate imports + VA = 2025 output
    assert np.allclose(
        model_2025.va,
        model_2025.comp + model_2025.topi + model_2025.gos,
        atol=1e-6,
    )
    col_sum_2025 = model_2025.U_dom.sum(axis=0) + model_2025.M.sum(axis=0) + model_2025.va
    assert np.allclose(col_sum_2025, model_2025.x, rtol=1e-5, atol=1e-3)


def test_type_i_multipliers_realistic(model_2025: NationalIOModel) -> None:
    mult_df = model_2025.type_i_multipliers()
    assert len(mult_df) == 402

    for col in ("output", "employment", "labor_income", "value_added"):
        vals = mult_df[col].to_numpy(dtype=np.float64)
        assert np.all(np.isfinite(vals)), f"Non-finite values in {col} multipliers"
        assert np.all(vals >= 0.0), f"Negative values in {col} multipliers"

    out_mult = mult_df["output"].to_numpy(dtype=np.float64)
    assert np.all(out_mult >= 1.0 - 1e-12)
    median_out = float(np.median(out_mult))
    assert 1.4 <= median_out <= 2.1, f"Unexpected median Type I output multiplier: {median_out}"


def test_2025_gdp_reconciliation_and_pce_shares(model_2025: NationalIOModel) -> None:
    meta = json.loads(NATIONAL_SUMMARY_META_JSON.read_text(encoding="utf-8"))
    bea_2025_summary_gdp = float(meta["us_2025"]["summary_table_va_gdp_m"])
    model_2025_gdp = float(model_2025.sectors_df["national_va_m"].sum())

    rel_err = abs(model_2025_gdp - bea_2025_summary_gdp) / bea_2025_summary_gdp
    assert rel_err < 0.01, f"2025 GDP reconciliation error {rel_err:.4%} exceeds 1%"

    pce_share_sum = float(model_2025.sectors_df["pce_share"].sum())
    assert np.isclose(pce_share_sum, 1.0, atol=1e-9)
    assert (model_2025.sectors_df["pce_share"] >= 0.0).all()


def test_crosswalk_covers_all_402_detail_codes(model_2025: NationalIOModel) -> None:
    con = duckdb.connect()
    try:
        escaped = str(BEA_NAICS_CROSSWALK_PARQUET).replace("'", "''")
        xw = con.execute(f"SELECT * FROM read_parquet('{escaped}')").df()
    finally:
        con.close()

    expected_cols = [
        "detail_code",
        "detail_name",
        "summary_code",
        "sector_code",
        "sector_group",
        "naics_prefix",
    ]
    assert list(xw.columns) == expected_cols
    assert set(xw["detail_code"].unique()) == set(model_2025.codes)
    assert xw["summary_code"].astype(str).str.len().gt(0).all()
    assert xw["sector_group"].astype(str).str.len().gt(0).all()

    # Unambiguous summary_code and sector_group per detail_code
    assert (xw.groupby("detail_code")["summary_code"].nunique() == 1).all()
    assert (xw.groupby("detail_code")["sector_group"].nunique() == 1).all()

    # Range expansion check (1111A0: '11111-2' -> '11111', '11112')
    oilseed_prefs = set(xw[xw["detail_code"] == "1111A0"]["naics_prefix"])
    assert oilseed_prefs == {"11111", "11112"}


def test_national_shock_solver(model_2025: NationalIOModel) -> None:
    assert model_2025.sector_index("541511") >= 0
    with pytest.raises(KeyError):
        model_2025.sector_index("NOT_A_CODE")

    # Output shock ($10M in custom computer programming)
    res_out = model_2025.solve_national_shock("541511", 10_000_000.0, shock_type="output")
    assert np.isclose(res_out["direct"].output, 10_000_000.0)
    assert np.isclose(
        res_out["direct"].output + res_out["indirect"].output,
        res_out["total"].output,
        rtol=1e-9,
    )
    assert res_out["type_i_output_multiplier"] > 1.0
    assert len(res_out["top_sectors"]) > 0
    assert res_out["top_sectors"][0]["code"] == "541511"

    # Employment shock (100 jobs in full-service restaurants)
    res_emp = model_2025.solve_national_shock("722110", 100.0, shock_type="employment")
    assert np.isclose(res_emp["direct"].employment, 100.0, rtol=1e-9)
    assert res_emp["total"].employment > 100.0
    assert res_emp["type_i_employment_multiplier"] > 1.0

    # Labor income shock ($5M in pharmaceutical manufacturing)
    res_li = model_2025.solve_national_shock("325412", 5_000_000.0, shock_type="labor_income")
    assert np.isclose(res_li["direct"].labor_income, 5_000_000.0, rtol=1e-9)
    assert res_li["total"].labor_income > 5_000_000.0
    assert res_li["type_i_labor_income_multiplier"] > 1.0

    # Zero-employment sector rejects employment shock cleanly
    with pytest.raises(ValueError):
        model_2025.solve_national_shock("531HSO", 10.0, shock_type="employment")
