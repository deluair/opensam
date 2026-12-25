"""End-to-end tests for OpenSAM FastAPI REST Server, Web Studio assets, and Python SDK."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from opensam import (
    CompositeScenario,
    OpenSAM,
    SectorShockLeg,
    ShockRequest,
    ShockResult,
    __version__,
)
from opensam.api.server import app

from .conftest import requires_nc_and_epa

client = TestClient(app)


# ---------------------------------------------------------------------------
# 1. Static Editorial Web Studio & AI Discovery Endpoints
# ---------------------------------------------------------------------------


def test_static_web_studio_and_llms_txt() -> None:
    r_index = client.get("/")
    assert r_index.status_code == 200
    assert "text/html" in r_index.headers["content-type"]
    assert "OpenSAM" in r_index.text

    r_css = client.get("/styles.css")
    assert r_css.status_code == 200
    assert "text/css" in r_css.headers["content-type"]
    assert len(r_css.text) > 500

    r_js = client.get("/app.js")
    assert r_js.status_code == 200
    assert "javascript" in r_js.headers["content-type"]
    assert "/api/v1/shock" in r_js.text

    r_llms = client.get("/llms.txt")
    assert r_llms.status_code == 200
    assert "text/plain" in r_llms.headers["content-type"]
    assert "OpenSAM" in r_llms.text

    r_openapi = client.get("/openapi.json")
    assert r_openapi.status_code == 200
    spec = r_openapi.json()
    assert "/api/v1/shock" in spec["paths"]
    assert "/api/v1/nl-shock" in spec["paths"]


# ---------------------------------------------------------------------------
# 2. System Health, Regions, and Sectors Catalog Endpoints
# ---------------------------------------------------------------------------


@requires_nc_and_epa
def test_health_endpoint() -> None:
    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["version"] == __version__
    assert data["n_sectors"] == 402
    assert data["n_counties"] >= 100
    assert data["n_states"] >= 1
    assert isinstance(data["vintages"], dict)
    assert len(data["vintages"]) >= 4


@requires_nc_and_epa
def test_regions_endpoint() -> None:
    resp = client.get("/api/v1/regions")
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data["presets"], list)
    preset_ids = {p["id"] for p in data["presets"]}
    assert {"triangle", "charlotte", "nc"}.issubset(preset_ids)

    counties = data["counties"]
    assert len(counties) >= 101  # All built states (NC 101 + any additional built states)
    by_fips = {c["fips"]: c for c in counties}
    assert "37000" in by_fips
    assert "37183" in by_fips
    assert "37063" in by_fips
    assert by_fips["37183"]["gdp_2025_m"] > 100_000.0
    assert 0.40 < by_fips["37183"]["lodes_commute_retention_rate"] < 0.65


@requires_nc_and_epa
def test_sectors_endpoint() -> None:
    resp = client.get("/api/v1/sectors")
    assert resp.status_code == 200
    data = resp.json()
    sectors = data["sectors"]
    assert len(sectors) == 402
    codes = {s["code"] for s in sectors}
    assert {"541511", "325412", "518200", "221100"}.issubset(codes)

    filtered = client.get("/api/v1/sectors", params={"q": "pharmaceutical"}).json()["sectors"]
    assert len(filtered) >= 1
    assert any(s["code"] == "325412" for s in filtered)


# ---------------------------------------------------------------------------
# 3. Core Regional SAM Shock Endpoint (Wake Software + Durham Biotech MRIO/UQ)
# ---------------------------------------------------------------------------


@requires_nc_and_epa
def test_shock_wake_software_with_mrio_and_uq() -> None:
    payload = {
        "fips": ["37183"],
        "sector_code": "541511",
        "shock_type": "output",
        "amount": 100_000_000,
        "rpc_method": "gravity",
        "include_mrio": True,
        "mrio_fips": ["37063", "37135"],
        "include_uncertainty": True,
        "mc_draws": 40,
        "include_paths": True,
        "include_environment": True,
    }
    resp = client.post("/api/v1/shock", json=payload)
    assert resp.status_code == 200
    res = ShockResult.model_validate(resp.json())

    assert res.region_fips == ["37183"]
    assert res.sector_code == "541511"
    assert res.direct.output == pytest.approx(100_000_000.0)
    assert res.type_sam_output_multiplier > res.type_i_output_multiplier > 1.0
    assert res.total.employment > res.direct.employment > 0.0
    assert res.fiscal.grand_total > 0.0
    assert res.fiscal.state_abbr == "NC"
    assert res.environment is not None and res.environment.total_co2e_mt > 0.0
    assert len(res.supply_chain_paths) >= 5
    assert len(res.rpc_comparison) == 4
    assert len(res.top_sectors) >= 5

    # Coupled MRIO spillovers into Durham & Orange
    mrio_by_fips = {sp.fips: sp for sp in res.mrio_spillovers}
    assert {"37183", "37063", "37135"}.issubset(mrio_by_fips.keys())
    assert mrio_by_fips["37183"].is_origin is True
    assert mrio_by_fips["37063"].is_origin is False
    assert mrio_by_fips["37063"].output > 0.0
    assert mrio_by_fips["37063"].via_commuting_output > 0.0

    # 90% Monte Carlo CI brackets median
    assert res.uncertainty is not None
    assert res.uncertainty.n_draws == 40
    assert (
        res.uncertainty.type_sam_output_p05
        <= res.uncertainty.type_sam_output_p50
        <= res.uncertainty.type_sam_output_p95
    )


@requires_nc_and_epa
def test_shock_durham_biotech_with_mrio_and_uq() -> None:
    payload = {
        "fips": ["37063"],
        "sector_code": "325412",
        "shock_type": "output",
        "amount": 100_000_000,
        "rpc_method": "gravity",
        "include_mrio": True,
        "mrio_fips": ["37183", "37135"],
        "include_uncertainty": True,
        "mc_draws": 40,
        "include_paths": True,
        "include_environment": True,
    }
    resp = client.post("/api/v1/shock", json=payload)
    assert resp.status_code == 200
    res = ShockResult.model_validate(resp.json())

    assert res.sector_code == "325412"
    assert res.type_sam_output_multiplier > res.type_i_output_multiplier > 1.0
    assert 0.20 < res.commuting_retention_rate < 0.35
    assert res.fiscal.grand_total > 0.0
    assert res.environment is not None and res.environment.total_co2e_mt > 0.0
    assert len(res.supply_chain_paths) >= 5
    assert res.uncertainty is not None
    assert res.uncertainty.total_output_p95 > res.uncertainty.total_output_p05

    mrio_by_fips = {sp.fips: sp for sp in res.mrio_spillovers}
    assert mrio_by_fips["37183"].output > mrio_by_fips["37135"].output > 0.0


@requires_nc_and_epa
def test_shock_invalid_sector_returns_400() -> None:
    resp = client.post(
        "/api/v1/shock",
        json={"fips": ["37183"], "sector_code": "INVALID99", "amount": 1_000_000},
    )
    assert resp.status_code == 400


# ---------------------------------------------------------------------------
# 4. Transparent County Audit Endpoint (/api/v1/audit/{fips})
# ---------------------------------------------------------------------------


@requires_nc_and_epa
@pytest.mark.parametrize("fips", ["37063", "37183", "37000"])
def test_county_audit_endpoint(fips: str) -> None:
    resp = client.get(f"/api/v1/audit/{fips}")
    assert resp.status_code == 200
    data = resp.json()

    assert data["fips"] == fips
    assert data["macro"]["gdp_2025_usd"] > 0.0
    assert data["macro"]["earnings_place_of_work_2025_usd"] > 0.0
    assert 0.0 < data["lodes_commute_retention_rate"] <= 1.0

    # LP unsuppression diagnostics populated with 0 bounds violations
    lp = data["unsuppression"]
    assert lp is not None
    assert lp["n_total_cells"] > 0
    assert lp["bounds_violations"] == 0
    assert lp["emp_reconciliation_pct"] > 99.0

    # Top LODES8 commuting partners populated
    partners = data["top_commuting_partners"]
    assert len(partners) >= 5
    assert partners[0]["jobs_total"] > 0
    assert partners[0]["share_pct"] > 0.0

    # 9-bracket ACS5 household income distribution populated
    hh = data["households"]
    assert hh["total_households"] > 0
    assert hh["median_income_approx"] > 0.0
    assert len(data["household_brackets"]) == 9
    assert sum(b["count"] for b in data["household_brackets"]) == hh["total_households"]


@requires_nc_and_epa
def test_county_audit_unknown_fips_returns_404() -> None:
    resp = client.get("/api/v1/audit/99999")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# 5. AI-Age Composite Scenarios & Signed Linear Superposition
# ---------------------------------------------------------------------------


@requires_nc_and_epa
def test_scenarios_list_and_ai_datacenter_opex() -> None:
    r_list = client.get("/api/v1/scenarios")
    assert r_list.status_code == 200
    listing = r_list.json()
    assert listing["count"] == 5
    ids = {s["id"] for s in listing["scenarios"]}
    assert {
        "ai_datacenter_capex",
        "ai_datacenter_opex",
        "ai_automation_reallocation",
        "triangle_biotech_campus",
        "ev_battery_supply_chain",
    } == ids

    r_dc = client.post("/api/v1/scenarios/ai_datacenter_opex")
    assert r_dc.status_code == 200
    dc = r_dc.json()
    assert dc["scenario_id"] == "ai_datacenter_opex"
    assert len(dc["legs"]) == 5
    assert dc["direct"]["output"] == pytest.approx(100_000_000.0)
    assert dc["total"]["output"] > 100_000_000.0
    assert dc["environment"]["total_co2e_mt"] > 10_000.0
    assert dc["fiscal"]["grand_total"] > 0.0


@requires_nc_and_epa
def test_ai_automation_reallocation_signed_superposition() -> None:
    resp = client.post("/api/v1/scenarios/ai_automation_reallocation")
    assert resp.status_code == 200
    data = resp.json()

    assert data["scenario_id"] == "ai_automation_reallocation"
    assert len(data["legs"]) == 3

    signs = [leg["sign"] for leg in data["legs"]]
    assert -1 in signs and 1 in signs

    neg_leg = next(leg for leg in data["legs"] if leg["sign"] == -1)
    assert neg_leg["total"]["output"] < 0.0
    assert neg_leg["total"]["employment"] < 0.0
    assert neg_leg["fiscal"]["grand_total"] < 0.0

    # Verify exact linear superposition across all legs
    sum_out = sum(leg["total"]["output"] for leg in data["legs"])
    sum_emp = sum(leg["total"]["employment"] for leg in data["legs"])
    sum_va = sum(leg["total"]["value_added"] for leg in data["legs"])
    assert data["total"]["output"] == pytest.approx(sum_out, rel=1e-9)
    assert data["total"]["employment"] == pytest.approx(sum_emp, rel=1e-9)
    assert data["total"]["value_added"] == pytest.approx(sum_va, rel=1e-9)

    # Routine admin displacement (-500) + AI hiring (+250) + $40M systems -> net negative jobs, net positive GDP
    assert data["total"]["employment"] < 0.0
    assert data["total"]["value_added"] > 0.0


def test_unknown_scenario_returns_404() -> None:
    resp = client.post("/api/v1/scenarios/does_not_exist")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# 6. Deterministic Natural-Language Shock Endpoint (/api/v1/nl-shock)
# ---------------------------------------------------------------------------


@requires_nc_and_epa
def test_nl_shock_endpoint_positive_and_parse_only() -> None:
    prompt = "$250M biotech expansion in Durham County with Research Triangle spillovers"
    r_exec = client.post("/api/v1/nl-shock", json={"prompt": prompt, "execute": True})
    assert r_exec.status_code == 200
    body = r_exec.json()

    assert body["parsed_ok"] is True
    assert body["confidence"] >= 0.85
    assert body["selected_sector"]["code"] == "325412"
    assert body["region"]["fips"] == ["37063"]
    assert body["result_type"] == "shock"
    assert body["result"] is not None
    assert body["result"]["direct"]["output"] == pytest.approx(250_000_000.0)
    assert body["result"]["total"]["output"] > 250_000_000.0
    assert len(body["result"]["mrio_spillovers"]) >= 2

    # execute=False returns audit parse without running solver
    r_parse = client.post("/api/v1/nl-shock", json={"prompt": prompt, "execute": False})
    assert r_parse.status_code == 200
    body_p = r_parse.json()
    assert body_p["parsed_ok"] is True
    assert body_p["result"] is None
    assert body_p["result_type"] is None


# ---------------------------------------------------------------------------
# 7. Python SDK OpenSAM() Smoke Tests
# ---------------------------------------------------------------------------


@requires_nc_and_epa
def test_python_sdk_opensam_smoke() -> None:
    sam = OpenSAM()

    res = sam.shock(
        "37063",
        sector="325412",
        output=100_000_000,
        mrio=["37183", "37135"],
        uncertainty=True,
        mc_draws=40,
    )
    assert isinstance(res, ShockResult)
    assert res.total.output > 100_000_000.0
    assert res.uncertainty is not None
    assert len(res.mrio_spillovers) == 3

    res_nl = sam.ask("$250M biotech expansion in Durham County with Research Triangle spillovers")
    assert isinstance(res_nl, ShockResult)
    assert res_nl.sector_code == "325412"
    assert res_nl.direct.output == pytest.approx(250_000_000.0)
    assert len(res_nl.mrio_spillovers) == 3

    res_dc = sam.scenario("ai_datacenter_opex")
    assert res_dc.scenario_id == "ai_datacenter_opex"
    assert res_dc.total.output > 100_000_000.0
    assert res_dc.environment is not None and res_dc.environment.total_co2e_mt > 10_000.0

    # Custom signed CompositeScenario smoke check via SDK
    custom = CompositeScenario(
        id="sdk_custom_signed",
        name="Custom Signed Test",
        description="Layoff 100 admin jobs + hire 50 software engineers in Wake County",
        fips=["37183"],
        legs=[
            SectorShockLeg(sector_code="561100", shock_type="employment", amount=-100.0),
            SectorShockLeg(sector_code="541511", shock_type="employment", amount=50.0),
        ],
    )
    res_custom = sam.scenario(custom)
    assert res_custom.total.employment < 0.0
    assert ShockRequest(fips=["37183"], sector_code="541511", amount=1_000_000).amount == 1_000_000
