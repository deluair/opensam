"""Tests for OpenSAM AI-Age Native Layer (NL parser, composite scenarios & MCP server).

Covers:
  1. Verification of ALL BEA 402 sector codes and county FIPS in SCENARIO_PRESETS
     and DOMAIN_SYNONYMS directly against processed parquet artifacts on disk.
  2. Deterministic NL parser accuracy across 7 realistic economic prompts.
  3. MCP 2024-11-05 JSON-RPC 2.0 protocol lifecycle, all 10 tools, 2 resources,
     stdio transport, and error handling.
  4. Signed linear superposition math in run_composite_scenario (including
     negative legs, exact additivity, and exact net-zero cancellation).
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import duckdb
import pytest

from opensam.ai.mcp_server import (
    MCP_PROTOCOL_VERSION,
    handle_jsonrpc_message,
    run_stdio_server,
)
from opensam.ai.nl_parser import DOMAIN_SYNONYMS, parse_nl_scenario, search_sectors
from opensam.ai.scenarios import (
    SCENARIO_PRESETS,
    CompositeScenario,
    SectorShockLeg,
    get_scenario_preset,
    run_composite_scenario,
)
from opensam.schemas import (
    COUNTY_MACRO_PARQUET,
    NATIONAL_SECTORS_PARQUET,
    ROOT_DIR,
    CountySpillover,
    EnvImpact,
    FiscalImpact,
    ImpactBreakdown,
    SectorImpact,
    ShockRequest,
    ShockResult,
)

from .conftest import requires_national_io, requires_nc_data

# ---------------------------------------------------------------------------
# Deterministic Exact-Linear Stub Solver for Superposition & MCP Tool Tests
# ---------------------------------------------------------------------------

_RPC_FACTOR: dict[str, float] = {
    "gravity": 0.62,
    "flq": 0.68,
    "aflq": 0.71,
    "slq": 0.85,
}

_SECTOR_PARAMS: dict[str, tuple[str, float, float, float, float]] = {
    # code -> (name, jobs_per_m, labor_inc_share, va_share, co2_kg_per_usd)
    "541511": ("Custom computer programming services", 2.84, 0.56, 0.72, 0.045),
    "541512": ("Computer systems design services", 2.68, 0.54, 0.70, 0.048),
    "561100": ("Office administrative services", 6.88, 0.52, 0.66, 0.060),
    "518200": ("Data processing, hosting, and related services", 0.87, 0.34, 0.61, 0.110),
    "221100": ("Electric power generation, transmission, and distribution", 0.76, 0.22, 0.58, 1.450),
    "325412": ("Pharmaceutical preparation manufacturing", 1.03, 0.21, 0.52, 0.165),
}


def _linear_stub_solver(req: ShockRequest) -> ShockResult:
    """Strictly homogeneous degree-1 mock solver matching ShockResult schema."""
    name, jobs_per_m, li_share, va_share, co2_kg = _SECTOR_PARAMS.get(
        req.sector_code,
        (f"BEA {req.sector_code}", 3.5, 0.40, 0.55, 0.12),
    )
    rpc = _RPC_FACTOR[req.rpc_method]

    if req.shock_type == "output":
        direct_out = req.amount
    elif req.shock_type == "employment":
        direct_out = (req.amount / jobs_per_m) * 1e6
    else:
        direct_out = req.amount / li_share

    direct_emp = (direct_out / 1e6) * jobs_per_m
    direct_li = direct_out * li_share
    direct_va = direct_out * va_share

    # Type I indirect scales linearly with rpc; Type SAM induced adds household loop
    indirect_ratio = 0.45 * rpc
    induced_ratio = 0.35 * rpc

    direct = ImpactBreakdown(
        output=direct_out,
        employment=direct_emp,
        labor_income=direct_li,
        value_added=direct_va,
    )
    indirect = ImpactBreakdown(
        output=direct_out * indirect_ratio,
        employment=direct_emp * indirect_ratio * 1.1,
        labor_income=direct_li * indirect_ratio * 0.9,
        value_added=direct_va * indirect_ratio * 0.95,
    )
    induced = ImpactBreakdown(
        output=direct_out * induced_ratio,
        employment=direct_emp * induced_ratio * 1.25,
        labor_income=direct_li * induced_ratio * 0.85,
        value_added=direct_va * induced_ratio * 0.92,
    )
    total = ImpactBreakdown(
        output=direct.output + indirect.output + induced.output,
        employment=direct.employment + indirect.employment + induced.employment,
        labor_income=direct.labor_income + indirect.labor_income + induced.labor_income,
        value_added=direct.value_added + indirect.value_added + induced.value_added,
    )

    fed_pit = 0.12 * total.labor_income
    fed_fica = 0.114 * total.labor_income
    fed_corp = 0.025 * total.value_added
    fed_tot = fed_pit + fed_fica + fed_corp

    st_inc = 0.0425 * total.labor_income
    st_sales = 0.018 * total.output
    st_other = 0.008 * total.value_added
    st_tot = st_inc + st_sales + st_other

    loc_tot = 0.014 * total.value_added

    fiscal = FiscalImpact(
        federal_personal_income_tax=fed_pit,
        federal_payroll_fica_tax=fed_fica,
        federal_corporate_topi_tax=fed_corp,
        federal_total=fed_tot,
        state_income_tax=st_inc,
        state_sales_excise_tax=st_sales,
        state_other_topi_tax=st_other,
        state_total=st_tot,
        local_property_sales_tax=loc_tot,
        local_total=loc_tot,
        grand_total=fed_tot + st_tot + loc_tot,
        state_abbr="NC",
        notes="Linear stub fiscal model",
    )

    env: EnvImpact | None = None
    if req.include_environment:
        dir_mt = (direct_out * co2_kg) / 1000.0
        up_mt = ((indirect.output + induced.output) * (co2_kg * 0.6)) / 1000.0
        env = EnvImpact(
            direct_co2e_mt=dir_mt,
            upstream_co2e_mt=up_mt,
            total_co2e_mt=dir_mt + up_mt,
            intensity_kg_per_usd=((dir_mt + up_mt) * 1000.0) / direct_out,
            source="US EPA Supply Chain GHG Emission Factors v1.3.0 (stub)",
        )

    top_sectors = [
        SectorImpact(
            code=req.sector_code,
            name=name,
            sector_group="Primary Shock Sector",
            direct_output=direct.output,
            indirect_output=indirect.output * 0.3,
            induced_output=induced.output * 0.1,
            total_output=direct.output + indirect.output * 0.3 + induced.output * 0.1,
            total_employment=direct.employment + indirect.employment * 0.3,
            total_labor_income=direct.labor_income + indirect.labor_income * 0.3,
            total_value_added=direct.value_added + indirect.value_added * 0.3,
            rpc=rpc,
        ),
        SectorImpact(
            code="221100",
            name="Electric power generation, transmission, and distribution",
            sector_group="Utilities",
            direct_output=0.0,
            indirect_output=indirect.output * 0.7,
            induced_output=induced.output * 0.9,
            total_output=indirect.output * 0.7 + induced.output * 0.9,
            total_employment=indirect.employment * 0.7 + induced.employment * 0.9,
            total_labor_income=indirect.labor_income * 0.7 + induced.labor_income * 0.9,
            total_value_added=indirect.value_added * 0.7 + induced.value_added * 0.9,
            rpc=0.82,
        ),
    ]

    spillovers: list[CountySpillover] = []
    if req.include_mrio:
        origin_fips = req.fips[0]
        spillovers.append(
            CountySpillover(
                fips=origin_fips,
                name=f"Origin {origin_fips}",
                is_origin=True,
                output=total.output,
                employment=total.employment,
                labor_income=total.labor_income,
                value_added=total.value_added,
                via_supply_chain_output=indirect.output,
                via_commuting_output=induced.output,
            )
        )
        for mf in req.mrio_fips:
            spillovers.append(
                CountySpillover(
                    fips=mf,
                    name=f"Peer {mf}",
                    is_origin=False,
                    output=0.08 * total.output,
                    employment=0.08 * total.employment,
                    labor_income=0.08 * total.labor_income,
                    value_added=0.08 * total.value_added,
                    via_supply_chain_output=0.05 * total.output,
                    via_commuting_output=0.03 * total.output,
                )
            )

    return ShockResult(
        region_fips=list(req.fips),
        region_name=", ".join(req.fips),
        sector_code=req.sector_code,
        sector_name=name,
        shock_type=req.shock_type,
        input_amount=req.amount,
        rpc_method=req.rpc_method,
        direct=direct,
        indirect=indirect,
        induced=induced,
        total=total,
        type_i_output_multiplier=(direct.output + indirect.output) / direct.output,
        type_sam_output_multiplier=total.output / direct.output,
        type_i_employment_multiplier=(direct.employment + indirect.employment) / direct.employment,
        type_sam_employment_multiplier=total.employment / direct.employment,
        type_sam_labor_income_multiplier=total.labor_income / direct.labor_income,
        type_sam_va_multiplier=total.value_added / direct.value_added,
        sector_rpc=rpc,
        commuting_retention_rate=0.5049,
        fiscal=fiscal,
        environment=env,
        top_sectors=top_sectors,
        mrio_spillovers=spillovers,
        data_vintages={"bea_detail_io": "2017/2025 RAS", "epa_ghg": "USEEIO v1.3.0"},
    )


# ---------------------------------------------------------------------------
# 1. Ground-Truth Verification of Presets & Synonyms Against Parquet Disk Data
# ---------------------------------------------------------------------------


def _load_valid_bea_codes() -> set[str]:
    con = duckdb.connect()
    try:
        escaped = str(NATIONAL_SECTORS_PARQUET).replace("'", "''")
        rows = con.execute(f"SELECT code FROM read_parquet('{escaped}')").fetchall()
        return {str(r[0]).strip() for r in rows}
    finally:
        con.close()


def _load_valid_nc_fips() -> set[str]:
    con = duckdb.connect()
    try:
        escaped = str(COUNTY_MACRO_PARQUET).replace("'", "''")
        rows = con.execute(f"SELECT fips FROM read_parquet('{escaped}')").fetchall()
        return {str(r[0]).zfill(5) for r in rows}
    finally:
        con.close()


@requires_nc_data
def test_all_scenario_preset_sector_codes_and_fips_exist_in_parquet() -> None:
    valid_codes = _load_valid_bea_codes()
    valid_fips = _load_valid_nc_fips()
    assert len(valid_codes) == 402
    assert len(valid_fips) == 101  # 100 NC counties + 37000 statewide

    expected_presets = {
        "ai_datacenter_capex",
        "ai_datacenter_opex",
        "ai_automation_reallocation",
        "triangle_biotech_campus",
        "ev_battery_supply_chain",
    }
    assert expected_presets.issubset(set(SCENARIO_PRESETS.keys()))

    for preset_id, scenario in SCENARIO_PRESETS.items():
        assert scenario.id == preset_id
        for fips in scenario.fips:
            assert fips in valid_fips, f"Preset {preset_id} has invalid origin FIPS {fips}"
        for mfips in scenario.mrio_fips:
            assert mfips in valid_fips, f"Preset {preset_id} has invalid MRIO FIPS {mfips}"
        for leg in scenario.legs:
            assert leg.sector_code in valid_codes, (
                f"Preset {preset_id} uses unverified BEA sector code '{leg.sector_code}'"
            )

    # Verify headline dollar totals and signed reallocation structure
    assert sum(leg.amount for leg in SCENARIO_PRESETS["ai_datacenter_capex"].legs) == 500_000_000.0
    assert sum(leg.amount for leg in SCENARIO_PRESETS["ai_datacenter_opex"].legs) == 100_000_000.0
    assert (
        sum(leg.amount for leg in SCENARIO_PRESETS["triangle_biotech_campus"].legs) == 250_000_000.0
    )
    assert (
        sum(leg.amount for leg in SCENARIO_PRESETS["ev_battery_supply_chain"].legs) == 400_000_000.0
    )
    reallocation = SCENARIO_PRESETS["ai_automation_reallocation"]
    assert any(leg.amount < 0 for leg in reallocation.legs)
    assert any(leg.amount > 0 for leg in reallocation.legs)


@requires_national_io
def test_all_domain_synonym_codes_exist_in_parquet() -> None:
    valid_codes = _load_valid_bea_codes()
    for phrase, targets in DOMAIN_SYNONYMS.items():
        for code, weight in targets:
            assert code in valid_codes, (
                f"DOMAIN_SYNONYMS['{phrase}'] references unknown BEA code '{code}'"
            )
            assert 0.0 < weight <= 1.0


# ---------------------------------------------------------------------------
# 2. Deterministic Natural Language Parser Tests (7 Realistic Prompts)
# ---------------------------------------------------------------------------


@requires_nc_data
@pytest.mark.parametrize(
    ("prompt", "exp_fips", "exp_sector", "exp_type", "exp_amount", "exp_rpc", "exp_mrio", "exp_uq"),
    [
        (
            "$250M biotech expansion in Durham with Triangle spillovers",
            ["37063"],
            "325412",
            "output",
            250_000_000.0,
            "gravity",
            True,
            False,
        ),
        (
            "$500M AI data center buildout in Wake County with 90% confidence interval",
            ["37183"],
            "518200",
            "output",
            500_000_000.0,
            "gravity",
            False,
            True,
        ),
        (
            "+1,000 software jobs in Research Triangle using FLQ",
            ["37183", "37063", "37135"],
            "541511",
            "employment",
            1000.0,
            "flq",
            True,
            False,
        ),
        (
            "$75M hospital expansion in Chapel Hill",
            ["37135"],
            "622000",
            "output",
            75_000_000.0,
            "gravity",
            False,
            False,
        ),
        (
            "lay off 300 office workers in Charlotte",
            ["37119"],
            "561100",
            "employment",
            -300.0,
            "gravity",
            False,
            False,
        ),
        (
            "$1.2B semiconductor fab in Raleigh with AFLQ and commuting spillovers",
            ["37183"],
            "334413",
            "output",
            1_200_000_000.0,
            "aflq",
            True,
            False,
        ),
        (
            "$500k restaurant payroll increase in Asheville with Monte Carlo uncertainty",
            ["37021"],
            "722110",
            "labor_income",
            500_000.0,
            "gravity",
            False,
            True,
        ),
    ],
)
def test_parse_nl_scenario_realistic_prompts(
    prompt: str,
    exp_fips: list[str],
    exp_sector: str,
    exp_type: str,
    exp_amount: float,
    exp_rpc: str,
    exp_mrio: bool,
    exp_uq: bool,
) -> None:
    valid_codes = _load_valid_bea_codes()
    out = parse_nl_scenario(prompt)

    assert out["parsed_ok"] is True
    assert out["region"]["fips"] == exp_fips
    assert out["selected_sector"]["code"] == exp_sector
    assert out["shock_type"] == exp_type
    assert out["amount"] == pytest.approx(exp_amount)
    assert out["rpc_method"] == exp_rpc
    assert out["mrio"]["include_mrio"] is exp_mrio
    assert out["include_uncertainty"] is exp_uq

    # Top-3 auditable BEA 402 matches must all be verified codes with valid confidence
    assert 1 <= len(out["sector_matches"]) <= 3
    for match in out["sector_matches"]:
        assert match["code"] in valid_codes
        assert 0.0 <= match["confidence"] <= 1.0

    # Positive prompts yield a valid ShockRequest dict; negative prompts route to composite
    if exp_amount > 0:
        req = ShockRequest.model_validate(out["shock_request"])
        assert req.sector_code == exp_sector
        assert req.fips == exp_fips
    else:
        assert out["shock_request"] is None
        comp = CompositeScenario.model_validate(out["composite_scenario"])
        assert comp.legs[0].amount == pytest.approx(exp_amount)


@requires_nc_data
def test_parse_nl_scenario_durham_triangle_mrio_peers_and_preset_hint() -> None:
    out = parse_nl_scenario("$250M biotech expansion in Durham with Triangle spillovers")
    assert out["region"]["fips"] == ["37063"]
    assert set(out["mrio"]["mrio_fips"]) == {"37183", "37135"}

    dc = parse_nl_scenario("$500M AI data center buildout in Wake County")
    assert dc["suggested_preset"] == "ai_datacenter_capex"

    dc_opex = parse_nl_scenario("$100M AI data center electricity operations in Wake")
    assert dc_opex["suggested_preset"] == "ai_datacenter_opex"

    hits = search_sectors("541511", limit=3)
    assert hits[0]["code"] == "541511"
    assert hits[0]["confidence"] == 1.0


# ---------------------------------------------------------------------------
# 3. Signed Linear Superposition Tests (CompositeScenario)
# ---------------------------------------------------------------------------


def test_composite_scenario_net_zero_cancellation() -> None:
    """Exact net-zero cancellation: +$100M and -$100M in the same sector == 0.0."""
    scenario = CompositeScenario(
        id="net_zero_test",
        name="Net-Zero Cancellation Check",
        description="Equal and opposite shocks must cancel to exact zero across all linear flows.",
        fips=["37183"],
        mrio_fips=["37063", "37135"],
        rpc_method="gravity",
        legs=[
            SectorShockLeg(sector_code="541511", shock_type="output", amount=100_000_000.0),
            SectorShockLeg(sector_code="541511", shock_type="output", amount=-100_000_000.0),
        ],
    )
    res = run_composite_scenario(scenario, _linear_stub_solver)

    for grp in (res.direct, res.indirect, res.induced, res.total):
        assert grp.output == pytest.approx(0.0, abs=1e-6)
        assert grp.employment == pytest.approx(0.0, abs=1e-6)
        assert grp.labor_income == pytest.approx(0.0, abs=1e-6)
        assert grp.value_added == pytest.approx(0.0, abs=1e-6)

    assert res.fiscal.federal_total == pytest.approx(0.0, abs=1e-6)
    assert res.fiscal.state_total == pytest.approx(0.0, abs=1e-6)
    assert res.fiscal.local_total == pytest.approx(0.0, abs=1e-6)
    assert res.fiscal.grand_total == pytest.approx(0.0, abs=1e-6)

    assert res.environment is not None
    assert res.environment.direct_co2e_mt == pytest.approx(0.0, abs=1e-6)
    assert res.environment.upstream_co2e_mt == pytest.approx(0.0, abs=1e-6)
    assert res.environment.total_co2e_mt == pytest.approx(0.0, abs=1e-6)

    for sec in res.top_sectors:
        assert sec.total_output == pytest.approx(0.0, abs=1e-6)
        assert sec.total_employment == pytest.approx(0.0, abs=1e-6)
    for sp in res.mrio_spillovers:
        assert sp.output == pytest.approx(0.0, abs=1e-6)
        assert sp.employment == pytest.approx(0.0, abs=1e-6)

    # Multipliers must safely be None when net direct impact is 0 (no ZeroDivisionError)
    assert res.net_output_multiplier is None
    assert res.net_employment_multiplier is None


def test_composite_scenario_signed_superposition_exact_additivity() -> None:
    """Verify ai_automation_reallocation equals exact signed sum of individual leg solves."""
    preset = get_scenario_preset("ai_automation_reallocation")
    res = run_composite_scenario(preset, _linear_stub_solver)

    assert len(res.legs) == 3
    assert res.legs[0].sign == -1
    assert res.legs[1].sign == 1
    assert res.legs[2].sign == 1
    assert res.provenance["n_negative_legs"] == 1
    assert res.provenance["n_positive_legs"] == 2

    # Independently solve each leg and verify exact linear superposition
    exp_out = 0.0
    exp_emp = 0.0
    exp_fiscal = 0.0
    exp_co2 = 0.0
    for leg in preset.legs:
        s = 1 if leg.amount > 0 else -1
        r = _linear_stub_solver(
            ShockRequest(
                fips=preset.fips,
                sector_code=leg.sector_code,
                shock_type=leg.shock_type,
                amount=abs(leg.amount),
                rpc_method=preset.rpc_method,
                include_mrio=True,
                mrio_fips=preset.mrio_fips,
                include_environment=True,
            )
        )
        exp_out += s * r.total.output
        exp_emp += s * r.total.employment
        exp_fiscal += s * r.fiscal.grand_total
        assert r.environment is not None
        exp_co2 += s * r.environment.total_co2e_mt

    assert res.total.output == pytest.approx(exp_out, rel=1e-12)
    assert res.total.employment == pytest.approx(exp_emp, rel=1e-12)
    assert res.fiscal.grand_total == pytest.approx(exp_fiscal, rel=1e-12)
    assert res.environment is not None
    assert res.environment.total_co2e_mt == pytest.approx(exp_co2, rel=1e-12)
    assert len(res.mrio_spillovers) == 3  # Wake origin + Durham & Orange peers


# ---------------------------------------------------------------------------
# 4. MCP 2024-11-05 JSON-RPC 2.0 Protocol & Tool Tests
# ---------------------------------------------------------------------------


def _call_tool(
    name: str,
    arguments: dict[str, Any],
    *,
    req_id: int = 1,
    solver_fn: Any = None,
) -> dict[str, Any]:
    resp = handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
        solver_fn=solver_fn,
    )
    assert resp is not None
    assert "result" in resp, f"Unexpected JSON-RPC error: {resp}"
    return resp["result"]


def test_mcp_lifecycle_initialize_ping_and_notifications() -> None:
    init = handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "pytest", "version": "1.0"},
            },
        }
    )
    assert init is not None
    assert init["result"]["protocolVersion"] == MCP_PROTOCOL_VERSION
    assert init["result"]["serverInfo"]["name"] == "opensam"
    assert "tools" in init["result"]["capabilities"]
    assert "resources" in init["result"]["capabilities"]

    # Notifications MUST return None (no wire response per JSON-RPC 2.0)
    notif = handle_jsonrpc_message({"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert notif is None

    ping = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert ping == {"jsonrpc": "2.0", "id": 2, "result": {}}


@requires_nc_data
def test_mcp_tools_list_and_non_solver_tools() -> None:
    listed = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    assert listed is not None
    tools = listed["result"]["tools"]
    tool_names = [t["name"] for t in tools]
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
    sec_res = _call_tool("search_bea_sectors", {"query": "data center", "limit": 5})
    assert sec_res["isError"] is False
    sec_data = sec_res["structuredContent"]
    assert sec_data["sectors"][0]["code"] == "518200"

    # 2. list_regions
    reg_res = _call_tool("list_regions", {"state": "NC", "query": "Wake", "limit": 5})
    assert reg_res["isError"] is False
    reg_data = reg_res["structuredContent"]
    assert any(r["fips"] == "37183" and r["gdp_2025_usd"] > 1e11 for r in reg_data["regions"])

    # 3. parse_natural_language_shock
    nl_res = _call_tool(
        "parse_natural_language_shock",
        {"prompt": "$250M biotech expansion in Durham with Triangle spillovers"},
    )
    assert nl_res["isError"] is False
    nl_data = nl_res["structuredContent"]
    assert nl_data["region"]["fips"] == ["37063"]
    assert nl_data["selected_sector"]["code"] == "325412"

    # 4. get_county_audit (spotlight county + non-spotlight county + statewide)
    for fips, min_gdp in (("37183", 1e11), ("37063", 5e10), ("37001", 5e9), ("37000", 8e11)):
        aud_res = _call_tool("get_county_audit", {"fips": fips})
        assert aud_res["isError"] is False
        aud = aud_res["structuredContent"]
        assert aud["fips"] == fips
        assert aud["bea_2025_accounts"]["gdp_2025_usd"] > min_gdp
        assert 0.0 < aud["lodes8_commuting"]["commute_retention_rate"] <= 1.0
        assert aud["industry_reconciliation"]["n_naics_industry_rows"] > 0


def test_mcp_solver_tools_with_injected_solver() -> None:
    # run_economic_impact
    imp = _call_tool(
        "run_economic_impact",
        {
            "fips": ["37183"],
            "sector_code": "541511",
            "shock_type": "output",
            "amount": 100_000_000.0,
            "rpc_method": "gravity",
            "include_mrio": True,
            "mrio_fips": ["37063", "37135"],
        },
        solver_fn=_linear_stub_solver,
    )
    assert imp["isError"] is False
    assert imp["structuredContent"]["total"]["output"] > 100_000_000.0

    # run_composite_scenario (preset)
    comp = _call_tool(
        "run_composite_scenario",
        {"preset_id": "ai_datacenter_opex"},
        solver_fn=_linear_stub_solver,
    )
    assert comp["isError"] is False
    comp_data = comp["structuredContent"]
    assert comp_data["scenario_id"] == "ai_datacenter_opex"
    assert len(comp_data["legs"]) == 5
    assert comp_data["environment"]["total_co2e_mt"] > 0.0

    # compare_rpc_methods
    cmp_res = _call_tool(
        "compare_rpc_methods",
        {"fips": ["37183"], "sector_code": "325412", "amount": 100_000_000.0},
        solver_fn=_linear_stub_solver,
    )
    assert cmp_res["isError"] is False
    cmp_data = cmp_res["structuredContent"]
    assert [c["method"] for c in cmp_data["comparisons"]] == ["gravity", "flq", "aflq", "slq"]
    assert cmp_data["spread"]["slq_minus_gravity"] > 0.0


@requires_nc_data
def test_mcp_resources_and_stdio_loop() -> None:
    rlist = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 10, "method": "resources/list"})
    assert rlist is not None
    uris = [r["uri"] for r in rlist["result"]["resources"]]
    assert uris == ["opensam://meta/vintages", "opensam://presets/scenarios"]

    vintages = handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 11,
            "method": "resources/read",
            "params": {"uri": "opensam://meta/vintages"},
        }
    )
    assert vintages is not None
    v_payload = json.loads(vintages["result"]["contents"][0]["text"])
    assert v_payload["national_io"]["sector_count"] == 402
    assert v_payload["regional_county"]["state"] == "NC"

    presets = handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 12,
            "method": "resources/read",
            "params": {"uri": "opensam://presets/scenarios"},
        }
    )
    assert presets is not None
    p_payload = json.loads(presets["result"]["contents"][0]["text"])
    assert len(p_payload["presets"]) == 5

    # Unknown resource -> JSON-RPC -32002
    missing = handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 13,
            "method": "resources/read",
            "params": {"uri": "opensam://does-not-exist"},
        }
    )
    assert missing is not None
    assert missing["error"]["code"] == -32002

    # End-to-end stdio JSON-RPC framing (including parse error + notification + request)
    wire_in = io.StringIO(
        "\n".join(
            [
                "{broken json",
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                json.dumps({"jsonrpc": "2.0", "id": 99, "method": "ping"}),
            ]
        )
        + "\n"
    )
    wire_out = io.StringIO()
    run_stdio_server(stdin=wire_in, stdout=wire_out)
    lines = [json.loads(line) for line in wire_out.getvalue().splitlines() if line.strip()]
    assert len(lines) == 2
    assert lines[0]["error"]["code"] == -32700
    assert lines[1] == {"jsonrpc": "2.0", "id": 99, "result": {}}


def test_llms_txt_and_agent_skill_files_exist() -> None:
    llms_path = Path(ROOT_DIR) / "llms.txt"
    skill_path = Path(ROOT_DIR) / "agents" / "SKILL.md"
    assert llms_path.exists()
    assert skill_path.exists()

    llms_text = llms_path.read_text(encoding="utf-8")
    assert "# OpenSAM" in llms_text
    assert "opensam.ai.mcp_server" in llms_text
    assert "opensam://meta/vintages" in llms_text

    skill_text = skill_path.read_text(encoding="utf-8")
    assert "name: opensam" in skill_text
    assert "run_composite_scenario" in skill_text
    assert "parse_natural_language_shock" in skill_text
