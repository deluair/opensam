"""End-to-end v0.2.0 tests for FastAPI REST endpoints, 10-tool MCP server, NL parser, and CLI."""

from __future__ import annotations

import json
import math
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from opensam import __version__
from opensam.ai.mcp_server import handle_jsonrpc_message
from opensam.ai.nl_parser import parse_nl_scenario
from opensam.api.server import app as fastapi_app
from opensam.cli import app as cli_app
from opensam.engine.contribution import ContributionResult
from opensam.engine.dynamic import LifecycleResult
from opensam.engine.margins import MarginSplit
from opensam.schemas import ShockResult

from .conftest import requires_multistate_data

pytestmark = requires_multistate_data

client = TestClient(fastapi_app)
runner = CliRunner()

BUILT_STATES = ["CA", "DC", "NC", "NY", "TN", "TX"]


def _call_mcp_tool(name: str, arguments: dict[str, Any], req_id: int = 1) -> dict[str, Any]:
    resp = handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
    )
    assert resp is not None
    assert "result" in resp, f"Unexpected JSON-RPC error for {name}: {resp}"
    return resp["result"]


# ---------------------------------------------------------------------------
# 1. FastAPI v0.2.0 Health & Multi-State Regions Catalog (6 States, 570 Counties)
# ---------------------------------------------------------------------------


def test_v02_health_reports_six_states_and_570_counties() -> None:
    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    data = resp.json()

    assert data["status"] == "ok"
    assert data["version"] == __version__ == "0.2.0"
    assert data["n_sectors"] == 402
    assert data["n_states"] == 6
    assert data["built_states"] == BUILT_STATES
    assert data["n_counties"] == 570
    assert data["us_master_counties"] == 3115
    assert len(data["vintages"]) >= 4


def test_v02_regions_all_six_states_with_geo_and_presets() -> None:
    resp = client.get("/api/v1/regions")
    assert resp.status_code == 200
    data = resp.json()

    assert data["built_states"] == BUILT_STATES
    assert data["n_states"] == 6

    preset_ids = {p["id"] for p in data["presets"]}
    expected_presets = {
        "triangle",
        "knoxville",
        "nashville",
        "austin",
        "silicon_valley",
        "manhattan",
        "dc",
        "charlotte",
        "nc",
    }
    assert expected_presets.issubset(preset_ids)

    counties = data["counties"]
    # 570 counties + 6 statewide (*000) rows = 576
    assert len(counties) == 576
    county_only = [c for c in counties if not c["fips"].endswith("000")]
    assert len(county_only) == 570

    states_seen = {c["state_abbr"] for c in counties}
    assert states_seen == set(BUILT_STATES)

    for c in counties:
        assert isinstance(c["state_abbr"], str) and len(c["state_abbr"]) == 2
        assert isinstance(c["lat"], float) and math.isfinite(c["lat"])
        assert isinstance(c["lon"], float) and math.isfinite(c["lon"])
        assert 15.0 < c["lat"] < 72.0
        assert -170.0 < c["lon"] < -65.0

    # State query filtering
    expected_rows = {"CA": 59, "DC": 2, "NC": 101, "NY": 63, "TN": 96, "TX": 255}
    for st, exp_n in expected_rows.items():
        r_st = client.get("/api/v1/regions", params={"state": st})
        assert r_st.status_code == 200
        st_counties = r_st.json()["counties"]
        assert len(st_counties) == exp_n
        assert all(c["state_abbr"] == st for c in st_counties)

    r_all = client.get("/api/v1/regions", params={"state": "ALL"})
    assert r_all.status_code == 200
    assert len(r_all.json()["counties"]) == 576

    r_bad = client.get("/api/v1/regions", params={"state": "ZZ"})
    assert r_bad.status_code == 404


# ---------------------------------------------------------------------------
# 2. Multi-State County Audit Endpoint (/api/v1/audit/{fips})
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fips", "exp_state"),
    [
        ("47093", "TN"),  # Knox, TN
        ("48453", "TX"),  # Travis, TX
        ("06085", "CA"),  # Santa Clara, CA
        ("36061", "NY"),  # New York (Manhattan), NY
        ("11001", "DC"),  # District of Columbia
        ("37183", "NC"),  # Wake, NC
        ("47000", "TN"),  # Tennessee statewide
        ("48000", "TX"),  # Texas statewide
    ],
)
def test_v02_county_audit_across_all_six_built_states(fips: str, exp_state: str) -> None:
    resp = client.get(f"/api/v1/audit/{fips}")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["fips"] == fips
    assert data["state_abbr"] == exp_state
    assert data["macro"]["gdp_2025_usd"] > 0.0
    assert 0.0 < data["lodes_commute_retention_rate"] <= 1.0
    assert data["unsuppression"] is not None
    assert data["unsuppression"]["bounds_violations"] == 0
    assert data["industry_reconciliation"]["n_naics_rows"] > 0
    assert len(data["top_commuting_partners"]) >= 5
    assert data["households"]["total_households"] > 0
    assert len(data["household_brackets"]) == 9


# ---------------------------------------------------------------------------
# 3. Four New v0.2.0 Endpoints: Contribution, Lifecycle, Margins
# ---------------------------------------------------------------------------


def test_v02_contribution_endpoint_multi_state() -> None:
    resp = client.post(
        "/api/v1/contribution",
        json={
            "fips": ["48453"],
            "sector_codes": ["541511"],
            "rpc_method": "gravity",
        },
    )
    assert resp.status_code == 200, resp.text
    res = ContributionResult.model_validate(resp.json())

    assert res.region_fips == ["48453"]
    assert res.direct.output > 0.0
    assert res.total.output >= res.direct.output
    assert res.total.output <= res.naive_total_output_usd + 1e-3
    assert 0.0 < res.share_of_region_gdp_pct <= 100.0
    assert res.backward_linkage_usd >= 0.0
    assert res.forward_linkage_usd >= 0.0
    assert res.fiscal.state_abbr == "TX"
    assert res.environment is not None and res.environment.total_co2e_mt > 0.0


def test_v02_lifecycle_presets_and_execution() -> None:
    r_presets = client.get("/api/v1/lifecycle/presets")
    assert r_presets.status_code == 200
    p_data = r_presets.json()
    assert p_data["count"] >= 2
    assert "ai_datacenter_10yr" in p_data["presets"]
    assert "triangle_biomanufacturing_10yr" in p_data["presets"]

    # Run preset overridden onto Austin, TX with CGE-Lite crowding-out
    r_run = client.post(
        "/api/v1/lifecycle",
        json={
            "preset_id": "ai_datacenter_10yr",
            "fips": ["48453"],
            "discount_rate": 0.04,
            "apply_crowding_out": True,
            "unemployment_rate": 0.035,
        },
    )
    assert r_run.status_code == 200, r_run.text
    res = LifecycleResult.model_validate(r_run.json())

    assert res.region_fips == ["48453"]
    assert res.horizon_years == 10
    assert res.discount_rate == pytest.approx(0.04)
    assert len(res.yearly) == 10
    assert res.npv_output < res.cumulative_total_output
    assert res.npv_constrained_output is not None
    assert res.npv_constrained_output < res.npv_output
    assert res.avg_crowding_out_phi is not None and res.avg_crowding_out_phi > 0.0
    assert res.cumulative_fiscal.state_abbr == "TX"

    # Error handling
    assert client.post("/api/v1/lifecycle", json={}).status_code == 400
    assert client.post("/api/v1/lifecycle", json={"preset_id": "unknown_id"}).status_code == 404


def test_v02_margins_endpoint() -> None:
    r_pharma = client.get("/api/v1/margins/325412", params={"demand_channel": "auto"})
    assert r_pharma.status_code == 200
    split = MarginSplit.model_validate(r_pharma.json())
    assert split.code == "325412"
    assert split.is_margined_commodity is True
    assert 0.0 < split.producer_share < 1.0
    assert split.total_margin_share > 0.0
    assert split.producer_share + split.total_margin_share == pytest.approx(1.0, abs=1e-9)

    r_pce = client.get("/api/v1/margins/325412", params={"demand_channel": "pce"})
    assert r_pce.status_code == 200
    assert r_pce.json()["demand_channel"] == "pce"

    # Pure service: unmargined (producer_share == 1.0)
    r_svc = client.get("/api/v1/margins/541511")
    assert r_svc.status_code == 200
    svc = MarginSplit.model_validate(r_svc.json())
    assert svc.is_margined_commodity is False
    assert svc.producer_share == pytest.approx(1.0)

    assert client.get("/api/v1/margins/INVALID99").status_code == 404


# ---------------------------------------------------------------------------
# 4. Nationwide NL Parser & /api/v1/nl-shock Execution
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("prompt", "exp_fips", "exp_sector", "exp_price_basis", "exp_crowding_out"),
    [
        (
            "$100M software hub in Austin TX with tight labor",
            ["48453"],
            "541511",
            "producer",
            True,
        ),
        (
            "$100M biotech in Knoxville TN",
            ["47093"],
            "325412",
            "producer",
            False,
        ),
        (
            "$50M pharmaceutical retail spending in Silicon Valley",
            ["06085"],
            "325412",
            "purchaser",
            False,
        ),
        (
            "$200M banking expansion in Manhattan with crowding out",
            ["36061"],
            "52A000",
            "producer",
            True,
        ),
        (
            "$75M hospital expansion in Nashville with supply constrained labor",
            ["47037"],
            "622000",
            "producer",
            True,
        ),
        (
            "$40M legal services expansion in Washington DC",
            ["11001"],
            "541100",
            "producer",
            False,
        ),
        (
            "$120M semiconductor fab in Houston TX",
            ["48201"],
            "334413",
            "producer",
            False,
        ),
        (
            "$80M logistics warehouse in Dallas TX",
            ["48113"],
            "493000",
            "producer",
            False,
        ),
        (
            "$60M consumer spending on pharmaceuticals in Los Angeles",
            ["06037"],
            "325412",
            "purchaser",
            False,
        ),
        (
            "$90M software expansion in San Francisco",
            ["06075"],
            "541511",
            "producer",
            False,
        ),
        (
            "$50M restaurant expansion in Brooklyn",
            ["36047"],
            "722110",
            "producer",
            False,
        ),
        (
            "$100M trucking expansion in Memphis",
            ["47157"],
            "484000",
            "producer",
            False,
        ),
    ],
)
def test_v02_nl_parser_nationwide_aliases_and_flags(
    prompt: str,
    exp_fips: list[str],
    exp_sector: str,
    exp_price_basis: str,
    exp_crowding_out: bool,
) -> None:
    out = parse_nl_scenario(prompt)
    assert out["parsed_ok"] is True
    assert out["region"]["fips"] == exp_fips
    assert out["selected_sector"]["code"] == exp_sector
    assert out["price_basis"] == exp_price_basis
    assert out["apply_crowding_out"] is exp_crowding_out
    assert out["shock_request"]["price_basis"] == exp_price_basis
    assert out["shock_request"]["apply_crowding_out"] is exp_crowding_out


def test_v02_nl_shock_endpoint_austin_and_knoxville_execution() -> None:
    r_atx = client.post(
        "/api/v1/nl-shock",
        json={"prompt": "$100M software hub in Austin TX with tight labor", "execute": True},
    )
    assert r_atx.status_code == 200, r_atx.text
    atx = r_atx.json()
    assert atx["parsed_ok"] is True
    assert atx["region"]["fips"] == ["48453"]
    assert atx["selected_sector"]["code"] == "541511"
    assert atx["result_type"] == "shock"
    res_atx = ShockResult.model_validate(atx["result"])
    assert res_atx.fiscal.state_abbr == "TX"
    assert res_atx.supply_constrained is not None
    assert res_atx.supply_constrained["crowding_out_factor_phi"] > 0.0

    r_knx = client.post(
        "/api/v1/nl-shock",
        json={"prompt": "$100M biotech in Knoxville TN", "execute": True},
    )
    assert r_knx.status_code == 200, r_knx.text
    knx = r_knx.json()
    assert knx["parsed_ok"] is True
    assert knx["region"]["fips"] == ["47093"]
    assert knx["selected_sector"]["code"] == "325412"
    res_knx = ShockResult.model_validate(knx["result"])
    assert res_knx.fiscal.state_abbr == "TN"
    assert res_knx.total.output > 100_000_000.0


# ---------------------------------------------------------------------------
# 5. 10-Tool MCP Server JSON-RPC 2.0 End-to-End Verification
# ---------------------------------------------------------------------------


def test_v02_mcp_all_ten_tools_via_jsonrpc() -> None:
    listed = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert listed is not None
    tools = listed["result"]["tools"]
    tool_names = [t["name"] for t in tools]
    assert len(tool_names) == 10
    assert tool_names == [
        "search_bea_sectors",
        "list_regions",
        "run_economic_impact",
        "run_composite_scenario",
        "parse_natural_language_shock",
        "compare_rpc_methods",
        "get_county_audit",
        "run_industry_contribution",
        "run_lifecycle_scenario",
        "get_bea_margin_split",
    ]
    for tool in tools:
        assert tool["inputSchema"]["type"] == "object"

    # 1. search_bea_sectors
    r1 = _call_mcp_tool("search_bea_sectors", {"query": "pharmaceutical", "limit": 3})
    assert r1["isError"] is False
    assert r1["structuredContent"]["sectors"][0]["code"] == "325412"

    # 2. list_regions (multi-state)
    r2 = _call_mcp_tool("list_regions", {"state": "TX", "query": "Travis", "limit": 5})
    assert r2["isError"] is False
    assert r2["structuredContent"]["built_states"] == BUILT_STATES
    assert any(r["fips"] == "48453" and r["state_abbr"] == "TX" for r in r2["structuredContent"]["regions"])

    # 3. run_economic_impact (with purchaser price_basis + CGE-Lite crowding-out)
    r3 = _call_mcp_tool(
        "run_economic_impact",
        {
            "fips": ["48453"],
            "sector_code": "325412",
            "amount": 50_000_000.0,
            "price_basis": "purchaser",
            "apply_crowding_out": True,
            "unemployment_rate": 0.035,
            "include_paths": False,
        },
    )
    assert r3["isError"] is False
    imp = r3["structuredContent"]
    assert imp["price_basis"] == "purchaser"
    assert imp["margin_applied"] is not None
    assert imp["supply_constrained"] is not None
    assert imp["fiscal"]["state_abbr"] == "TX"

    # 4. run_composite_scenario (preset overridden to Knoxville, TN)
    r4 = _call_mcp_tool(
        "run_composite_scenario",
        {
            "preset_id": "ai_datacenter_opex",
            "fips_override": ["47093"],
            "mrio_fips_override": [],
        },
    )
    assert r4["isError"] is False
    assert r4["structuredContent"]["fiscal"]["state_abbr"] == "TN"

    # 5. parse_natural_language_shock
    r5 = _call_mcp_tool(
        "parse_natural_language_shock",
        {"prompt": "$100M software hub in Austin TX with tight labor"},
    )
    assert r5["isError"] is False
    assert r5["structuredContent"]["region"]["fips"] == ["48453"]
    assert r5["structuredContent"]["apply_crowding_out"] is True

    # 6. compare_rpc_methods (Knoxville, TN)
    r6 = _call_mcp_tool(
        "compare_rpc_methods",
        {"fips": ["47093"], "sector_code": "541511", "amount": 50_000_000.0},
    )
    assert r6["isError"] is False
    assert [c["method"] for c in r6["structuredContent"]["comparisons"]] == [
        "gravity",
        "flq",
        "aflq",
        "slq",
    ]

    # 7. get_county_audit (multi-state: TN, TX, NY, DC)
    for fips, st in (("47093", "TN"), ("48453", "TX"), ("36061", "NY"), ("11001", "DC")):
        r7 = _call_mcp_tool("get_county_audit", {"fips": fips})
        assert r7["isError"] is False
        aud = r7["structuredContent"]
        assert aud["fips"] == fips
        assert aud["state_abbr"] == st
        assert aud["bea_2025_accounts"]["gdp_2025_usd"] > 0.0

    # 8. run_industry_contribution (NEW #8)
    r8 = _call_mcp_tool(
        "run_industry_contribution",
        {"fips": ["48453"], "sector_codes": ["541511"], "rpc_method": "gravity"},
    )
    assert r8["isError"] is False
    contrib = ContributionResult.model_validate(r8["structuredContent"])
    assert contrib.direct.output > 0.0
    assert 0.0 < contrib.share_of_region_gdp_pct <= 100.0

    # 9. run_lifecycle_scenario (NEW #9)
    r9 = _call_mcp_tool(
        "run_lifecycle_scenario",
        {
            "preset_id": "ai_datacenter_10yr",
            "fips": ["47093"],
            "discount_rate": 0.035,
            "apply_crowding_out": True,
        },
    )
    assert r9["isError"] is False
    lc = LifecycleResult.model_validate(r9["structuredContent"])
    assert lc.horizon_years == 10
    assert lc.region_fips == ["47093"]
    assert lc.npv_constrained_output is not None

    # 10. get_bea_margin_split (NEW #10)
    r10 = _call_mcp_tool(
        "get_bea_margin_split",
        {"sector_code": "325412", "demand_channel": "pce"},
    )
    assert r10["isError"] is False
    ms = MarginSplit.model_validate(r10["structuredContent"])
    assert ms.code == "325412"
    assert ms.demand_channel == "pce"
    assert ms.producer_share + ms.total_margin_share == pytest.approx(1.0, abs=1e-9)


# ---------------------------------------------------------------------------
# 6. CLI v0.2.0 Subcommands & Flags
# ---------------------------------------------------------------------------


def test_v02_cli_commands_and_flags() -> None:
    # 1. shock with --price-basis purchaser & --crowding-out
    r_shock = runner.invoke(
        cli_app,
        [
            "shock",
            "--fips",
            "48453",
            "--sector",
            "325412",
            "--output",
            "50000000",
            "--price-basis",
            "purchaser",
            "--crowding-out",
            "--unemployment",
            "0.035",
            "--no-paths",
            "--json",
            "-",
        ],
    )
    assert r_shock.exit_code == 0, r_shock.output
    shock_payload = json.loads(r_shock.output)
    assert shock_payload["price_basis"] == "purchaser"
    assert shock_payload["margin_applied"] is not None
    assert shock_payload["supply_constrained"] is not None

    # 2. contribution
    r_contrib = runner.invoke(
        cli_app,
        ["contribution", "--fips", "47093", "--sectors", "541511", "--json", "-"],
    )
    assert r_contrib.exit_code == 0, r_contrib.output
    contrib_payload = json.loads(r_contrib.output)
    assert contrib_payload["region_fips"] == ["47093"]
    assert contrib_payload["direct"]["output"] > 0.0

    # 3. lifecycle --list-presets and --preset
    r_lp = runner.invoke(cli_app, ["lifecycle", "--list-presets"])
    assert r_lp.exit_code == 0, r_lp.output
    assert "ai_datacenter_10yr" in r_lp.output

    r_lc = runner.invoke(
        cli_app,
        ["lifecycle", "--preset", "ai_datacenter_10yr", "--fips", "47093", "--json", "-"],
    )
    assert r_lc.exit_code == 0, r_lc.output
    lc_payload = json.loads(r_lc.output)
    assert lc_payload["horizon_years"] == 10
    assert lc_payload["region_fips"] == ["47093"]

    # 4. margins
    r_mar = runner.invoke(cli_app, ["margins", "--sector", "325412", "--channel", "pce", "--json", "-"])
    assert r_mar.exit_code == 0, r_mar.output
    mar_payload = json.loads(r_mar.output)
    assert mar_payload["code"] == "325412"
    assert mar_payload["demand_channel"] == "pce"

    # 5. mcp --list-tools & --help
    r_mcp = runner.invoke(cli_app, ["mcp", "--list-tools"])
    assert r_mcp.exit_code == 0, r_mcp.output
    assert "run_industry_contribution" in r_mcp.output
    assert "run_lifecycle_scenario" in r_mcp.output
    assert "get_bea_margin_split" in r_mcp.output
