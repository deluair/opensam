"""Deterministic, zero-hallucination Natural Language -> OpenSAM Shock Parser.

Converts plain-English economic impact prompts (e.g., "$250M biotech expansion
in Durham with Triangle spillovers", "+1,000 software jobs in Research Triangle",
"lay off 300 office workers in Charlotte") into auditable, verified OpenSAM
parameters grounded strictly in:
  - ``data/processed/national_sectors_2025.parquet`` (all 402 BEA detail sectors)
  - ``data/processed/county_macro_nc_2025.parquet`` (100 NC counties + NC statewide)
  - ``data/processed/us_counties_geo_2024.parquet`` (all 3,222 US counties)

No LLM calls, no guessed BEA codes, no fabricated FIPS codes. Always returns the
top-3 candidate BEA 402 sectors with confidence scores so humans and AI agents
can audit the exact industry mapping before running the SAM solver.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any

import duckdb

from opensam.schemas import (
    COUNTY_GEO_PARQUET,
    COUNTY_MACRO_PARQUET,
    NATIONAL_SECTORS_PARQUET,
    PROCESSED_DIR,
    ROOT_DIR,
    STATE_REGISTRY_JSON,
    PriceBasis,
    RPCMethod,
    ShockType,
)

# ---------------------------------------------------------------------------
# Curated Domain Synonym Dictionary -> Verified BEA 402 Sector Codes
# Every target code is validated at load time against national_sectors_2025.parquet.
# Each entry maps phrase -> list of (bea_code, bonus_weight) in priority order.
# ---------------------------------------------------------------------------

DOMAIN_SYNONYMS: dict[str, list[tuple[str, float]]] = {
    # AI / Cloud / Data Center / Tech
    "ai data center": [("518200", 1.00), ("233240", 0.72), ("334111", 0.68)],
    "data center": [("518200", 1.00), ("233240", 0.70), ("334111", 0.65)],
    "datacenter": [("518200", 1.00), ("233240", 0.70), ("334111", 0.65)],
    "hyperscale": [("518200", 0.96), ("233240", 0.70), ("334111", 0.66)],
    "cloud computing": [("518200", 0.98), ("541511", 0.72), ("541512", 0.65)],
    "cloud": [("518200", 0.94), ("541511", 0.68), ("541512", 0.62)],
    "hosting": [("518200", 0.96), ("54151A", 0.64), ("541512", 0.58)],
    "server farm": [("518200", 0.95), ("334111", 0.70), ("233240", 0.62)],
    "artificial intelligence": [("541511", 0.96), ("541512", 0.80), ("518200", 0.72)],
    "machine learning": [("541511", 0.95), ("541512", 0.78), ("541700", 0.68)],
    "ai engineering": [("541511", 0.98), ("541512", 0.80), ("511200", 0.64)],
    "ai": [("541511", 0.86), ("541512", 0.74), ("518200", 0.68)],
    "software": [("541511", 0.96), ("511200", 0.82), ("541512", 0.76)],
    "programming": [("541511", 0.98), ("541512", 0.76), ("511200", 0.64)],
    "saas": [("511200", 0.92), ("541511", 0.84), ("518200", 0.72)],
    "it services": [("541512", 0.95), ("541511", 0.82), ("54151A", 0.74)],
    "cybersecurity": [("541512", 0.92), ("541511", 0.80), ("511200", 0.66)],
    "semiconductor": [("334413", 0.99), ("333242", 0.72), ("334111", 0.60)],
    "microchip": [("334413", 0.98), ("333242", 0.70), ("334111", 0.58)],
    "chip fab": [("334413", 0.98), ("333242", 0.74), ("233230", 0.60)],
    "server": [("334111", 0.92), ("518200", 0.78), ("334112", 0.68)],
    "gpu": [("334413", 0.92), ("334111", 0.88), ("518200", 0.66)],
    # Biotech / Pharma / Life Sciences / Healthcare
    "biomanufacturing": [("325412", 0.96), ("325414", 0.92), ("541700", 0.74)],
    "biotech": [("325412", 0.96), ("325414", 0.88), ("541700", 0.78)],
    "biotechnology": [("325412", 0.96), ("325414", 0.88), ("541700", 0.78)],
    "pharma": [("325412", 0.98), ("325414", 0.80), ("325411", 0.72)],
    "pharmaceutical": [("325412", 0.99), ("325411", 0.78), ("325414", 0.76)],
    "pharmaceuticals": [("325412", 0.99), ("325411", 0.78), ("325414", 0.76)],
    "biologics": [("325414", 0.98), ("325412", 0.82), ("541700", 0.68)],
    "life sciences": [("325412", 0.92), ("541700", 0.88), ("325414", 0.82)],
    "clinical trial": [("541700", 0.95), ("325412", 0.78), ("325413", 0.72)],
    "hospital": [("622000", 0.99), ("621100", 0.66), ("233210", 0.54)],
    "hospitals": [("622000", 0.99), ("621100", 0.66), ("233210", 0.54)],
    "medical center": [("622000", 0.97), ("621100", 0.72), ("233210", 0.56)],
    "healthcare": [("622000", 0.92), ("621100", 0.82), ("621300", 0.64)],
    "health care": [("622000", 0.92), ("621100", 0.82), ("621300", 0.64)],
    "physician": [("621100", 0.96), ("622000", 0.70), ("621300", 0.62)],
    "clinic": [("621100", 0.88), ("622000", 0.82), ("621300", 0.66)],
    # Clean Energy / EV / Manufacturing
    "ev battery": [("335911", 0.99), ("336320", 0.78), ("335312", 0.66)],
    "battery": [("335911", 0.97), ("335912", 0.82), ("336320", 0.66)],
    "gigafactory": [("335911", 0.96), ("336111", 0.76), ("336320", 0.70)],
    "electric vehicle": [("336111", 0.94), ("335911", 0.84), ("336320", 0.76)],
    "automobile": [("336111", 0.97), ("336112", 0.80), ("336320", 0.64)],
    "auto plant": [("336111", 0.96), ("336112", 0.80), ("336390", 0.66)],
    "electric power": [("221100", 0.99), ("233240", 0.68), ("335311", 0.62)],
    "electricity": [("221100", 0.98), ("335311", 0.64), ("233240", 0.60)],
    "power plant": [("221100", 0.96), ("233240", 0.78), ("333611", 0.66)],
    "grid": [("221100", 0.90), ("233240", 0.76), ("335311", 0.72)],
    "transformer": [("335311", 0.98), ("335313", 0.74), ("221100", 0.60)],
    "switchgear": [("335313", 0.98), ("335311", 0.76), ("335930", 0.60)],
    "aerospace": [("336411", 0.96), ("333611", 0.66), ("541300", 0.56)],
    "aircraft": [("336411", 0.98), ("541300", 0.56), ("335312", 0.50)],
    "steel": [("331110", 0.97), ("332320", 0.64), ("336370", 0.56)],
    # Construction & Engineering
    "hospital construction": [("233210", 0.99), ("541300", 0.70), ("622000", 0.58)],
    "factory construction": [("233230", 0.98), ("541300", 0.70), ("2332D0", 0.62)],
    "commercial construction": [("2332A0", 0.98), ("2332D0", 0.74), ("541300", 0.68)],
    "residential construction": [("233411", 0.95), ("233412", 0.84), ("230302", 0.64)],
    "construction": [("2332A0", 0.88), ("233230", 0.80), ("233240", 0.76)],
    "architecture": [("541300", 0.98), ("2332A0", 0.66), ("541700", 0.56)],
    "engineering": [("541300", 0.96), ("541700", 0.72), ("541512", 0.62)],
    "scientific r&d": [("541700", 0.99), ("325412", 0.66), ("541300", 0.60)],
    "r&d": [("541700", 0.96), ("541300", 0.68), ("541511", 0.62)],
    "research": [("541700", 0.92), ("611A00", 0.68), ("541300", 0.60)],
    # Hospitality / Food / Retail / Logistics
    "restaurant": [("722110", 0.97), ("722211", 0.84), ("721000", 0.56)],
    "restaurants": [("722110", 0.97), ("722211", 0.84), ("721000", 0.56)],
    "fast food": [("722211", 0.97), ("722110", 0.78), ("445000", 0.52)],
    "dining": [("722110", 0.94), ("722211", 0.78), ("721000", 0.56)],
    "hotel": [("721000", 0.98), ("722110", 0.66), ("561500", 0.56)],
    "tourism": [("721000", 0.92), ("722110", 0.82), ("561500", 0.68)],
    "hospitality": [("721000", 0.92), ("722110", 0.84), ("722211", 0.64)],
    "warehouse": [("493000", 0.98), ("484000", 0.74), ("454000", 0.58)],
    "logistics": [("493000", 0.92), ("484000", 0.88), ("541512", 0.54)],
    "trucking": [("484000", 0.98), ("493000", 0.72), ("336120", 0.58)],
    "ecommerce": [("454000", 0.94), ("493000", 0.82), ("518200", 0.62)],
    # Office / Admin / Finance / Higher Ed
    "office admin": [("561100", 0.98), ("561400", 0.84), ("561300", 0.70)],
    "office workers": [("561100", 0.96), ("561400", 0.84), ("561300", 0.70)],
    "administrative": [("561100", 0.96), ("561400", 0.80), ("561200", 0.68)],
    "clerical": [("561100", 0.96), ("561400", 0.86), ("561300", 0.68)],
    "back office": [("561400", 0.94), ("561100", 0.90), ("561300", 0.66)],
    "data entry": [("561400", 0.94), ("561100", 0.88), ("518200", 0.64)],
    "call center": [("561400", 0.96), ("561100", 0.74), ("517110", 0.56)],
    "staffing": [("561300", 0.97), ("561100", 0.70), ("561400", 0.62)],
    "security": [("561600", 0.94), ("561200", 0.64), ("541512", 0.58)],
    "facilities": [("561200", 0.95), ("561700", 0.74), ("230301", 0.62)],
    "banking": [("52A000", 0.97), ("522A00", 0.82), ("523A00", 0.70)],
    "bank": [("52A000", 0.96), ("522A00", 0.80), ("523A00", 0.68)],
    "fintech": [("522A00", 0.90), ("541511", 0.84), ("52A000", 0.76)],
    "finance": [("52A000", 0.90), ("523A00", 0.82), ("523900", 0.76)],
    "insurance": [("5241XX", 0.92), ("524113", 0.86), ("524200", 0.80)],
    "legal": [("541100", 0.98), ("541200", 0.60), ("561100", 0.52)],
    "accounting": [("541200", 0.98), ("541100", 0.60), ("52A000", 0.54)],
    "university": [("611A00", 0.98), ("541700", 0.74), ("233262", 0.58)],
    "college": [("611A00", 0.98), ("233262", 0.60), ("541700", 0.58)],
    "telecom": [("517110", 0.94), ("517210", 0.88), ("517A00", 0.74)],
    "furniture": [("337121", 0.92), ("321200", 0.60), ("444000", 0.52)],
    "textile": [("313300", 0.94), ("448000", 0.54), ("33329A", 0.48)],
    "tobacco": [("312200", 0.98), ("1111B0", 0.48), ("445000", 0.44)],
    "poultry": [("112300", 0.98), ("1111B0", 0.52), ("445000", 0.46)],
}

# ---------------------------------------------------------------------------
# Geographic Aliases (Verified against built state macro parquets & US geo)
# ---------------------------------------------------------------------------

REGION_ALIASES: list[tuple[str, list[str], str, bool]] = [
    # Multi-county metro / regional corridors (longest phrases first)
    (
        "research triangle park",
        ["37183", "37063", "37135"],
        "Research Triangle, NC (Wake, Durham, Orange)",
        True,
    ),
    (
        "research triangle",
        ["37183", "37063", "37135"],
        "Research Triangle, NC (Wake, Durham, Orange)",
        True,
    ),
    (
        "raleigh-durham",
        ["37183", "37063", "37135"],
        "Research Triangle, NC (Wake, Durham, Orange)",
        True,
    ),
    (
        "triangle",
        ["37183", "37063", "37135"],
        "Research Triangle, NC (Wake, Durham, Orange)",
        True,
    ),
    (
        "rtp",
        ["37183", "37063", "37135"],
        "Research Triangle, NC (Wake, Durham, Orange)",
        True,
    ),
    (
        "piedmont triad",
        ["37081", "37067", "37151"],
        "Piedmont Triad, NC (Guilford, Forsyth, Randolph)",
        True,
    ),
    (
        "triad",
        ["37081", "37067", "37151"],
        "Piedmont Triad, NC (Guilford, Forsyth, Randolph)",
        True,
    ),
    # Flagship nationwide city & metro aliases (TX, TN, CA, NY, DC)
    ("austin", ["48453"], "Travis, TX", False),
    ("houston", ["48201"], "Harris, TX", False),
    ("dallas", ["48113"], "Dallas, TX", False),
    ("knoxville", ["47093"], "Knox, TN", False),
    ("nashville", ["47037"], "Davidson, TN", False),
    ("memphis", ["47157"], "Shelby, TN", False),
    ("silicon valley", ["06085"], "Santa Clara, CA", False),
    ("san jose", ["06085"], "Santa Clara, CA", False),
    ("san francisco", ["06075"], "San Francisco, CA", False),
    ("los angeles", ["06037"], "Los Angeles, CA", False),
    ("new york city", ["36061"], "New York, NY", False),
    ("manhattan", ["36061"], "New York, NY", False),
    ("nyc", ["36061"], "New York, NY", False),
    ("brooklyn", ["36047"], "Kings, NY", False),
    ("washington, d.c.", ["11001"], "District of Columbia, DC", False),
    ("washington d.c.", ["11001"], "District of Columbia, DC", False),
    ("washington, dc", ["11001"], "District of Columbia, DC", False),
    ("washington dc", ["11001"], "District of Columbia, DC", False),
    ("district of columbia", ["11001"], "District of Columbia, DC", False),
    ("dc", ["11001"], "District of Columbia, DC", False),
    # Single-county NC cities & county aliases
    ("wake county", ["37183"], "Wake, NC", False),
    ("wake forest", ["37183"], "Wake, NC", False),
    ("raleigh", ["37183"], "Wake, NC", False),
    ("cary", ["37183"], "Wake, NC", False),
    ("apex", ["37183"], "Wake, NC", False),
    ("wake", ["37183"], "Wake, NC", False),
    ("durham county", ["37063"], "Durham, NC", False),
    ("durham", ["37063"], "Durham, NC", False),
    ("chapel hill", ["37135"], "Orange, NC", False),
    ("carrboro", ["37135"], "Orange, NC", False),
    ("hillsborough", ["37135"], "Orange, NC", False),
    ("orange county", ["37135"], "Orange, NC", False),
    ("mecklenburg county", ["37119"], "Mecklenburg, NC", False),
    ("mecklenburg", ["37119"], "Mecklenburg, NC", False),
    ("charlotte", ["37119"], "Mecklenburg, NC", False),
    ("guilford county", ["37081"], "Guilford, NC", False),
    ("greensboro", ["37081"], "Guilford, NC", False),
    ("high point", ["37081"], "Guilford, NC", False),
    ("guilford", ["37081"], "Guilford, NC", False),
    ("forsyth county", ["37067"], "Forsyth, NC", False),
    ("winston-salem", ["37067"], "Forsyth, NC", False),
    ("winston salem", ["37067"], "Forsyth, NC", False),
    ("forsyth", ["37067"], "Forsyth, NC", False),
    ("buncombe county", ["37021"], "Buncombe, NC", False),
    ("asheville", ["37021"], "Buncombe, NC", False),
    ("buncombe", ["37021"], "Buncombe, NC", False),
    ("new hanover county", ["37129"], "New Hanover, NC", False),
    ("wilmington", ["37129"], "New Hanover, NC", False),
    ("new hanover", ["37129"], "New Hanover, NC", False),
    ("randolph county", ["37151"], "Randolph, NC", False),
    ("randolph", ["37151"], "Randolph, NC", False),
    ("chatham county", ["37037"], "Chatham, NC", False),
    ("chatham", ["37037"], "Chatham, NC", False),
    ("johnston county", ["37101"], "Johnston, NC", False),
    ("johnston", ["37101"], "Johnston, NC", False),
    ("cumberland county", ["37051"], "Cumberland, NC", False),
    ("fayetteville", ["37051"], "Cumberland, NC", False),
    ("pitt county", ["37147"], "Pitt, NC", False),
    ("greenville", ["37147"], "Pitt, NC", False),
    # Built statewide aliases (matched only if no county/city alias matched)
    ("north carolina", ["37000"], "North Carolina", False),
    ("statewide", ["37000"], "North Carolina", False),
    ("nc", ["37000"], "North Carolina", False),
    ("tennessee", ["47000"], "Tennessee", False),
    ("tn", ["47000"], "Tennessee", False),
    ("texas", ["48000"], "Texas", False),
    ("tx", ["48000"], "Texas", False),
    ("california", ["06000"], "California", False),
    ("ca", ["06000"], "California", False),
    ("new york state", ["36000"], "New York", False),
    ("new york", ["36000"], "New York", False),
    ("ny", ["36000"], "New York", False),
]

TRIANGLE_FIPS = ("37183", "37063", "37135")
TRIANGLE_FRINGE_FIPS = ("37037", "37101")
TRIAD_FIPS = ("37081", "37067", "37151")

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "into",
        "is",
        "it",
        "million",
        "billion",
        "thousand",
        "dollar",
        "dollars",
        "usd",
        "job",
        "jobs",
        "worker",
        "workers",
        "employee",
        "employees",
        "new",
        "of",
        "on",
        "or",
        "per",
        "the",
        "to",
        "with",
        "what",
        "would",
        "happen",
        "impact",
        "economic",
        "expansion",
        "shock",
        "model",
        "run",
        "estimate",
        "county",
        "state",
        "north",
        "carolina",
        "nc",
        "wake",
        "durham",
        "orange",
        "raleigh",
        "charlotte",
        "chapel",
        "hill",
        "mecklenburg",
        "triangle",
        "research",
        "spillover",
        "spillovers",
        "mrio",
        "gravity",
        "flq",
        "aflq",
        "slq",
        "confidence",
        "interval",
        "uncertainty",
        "monte",
        "carlo",
        "year",
        "annual",
        "yearly",
        "austin",
        "houston",
        "dallas",
        "knoxville",
        "nashville",
        "memphis",
        "manhattan",
        "nyc",
        "brooklyn",
        "tx",
        "tn",
        "ca",
        "ny",
        "dc",
        "texas",
        "tennessee",
        "california",
        "tight",
        "crowding",
        "constrained",
        "purchaser",
        "hub",
    }
)

_NEGATIVE_CUES = (
    "lay off",
    "layoff",
    "layoffs",
    "laid off",
    "closure",
    "closes",
    "closing",
    "shut down",
    "shutdown",
    "displace",
    "displaced",
    "displacement",
    "eliminate",
    "eliminated",
    "cut",
    "cuts",
    "cutting",
    "lose",
    "loses",
    "losing",
    "loss of",
    "shrink",
    "contraction",
    "decline",
    "reduce",
    "reduction",
)

_LABOR_INCOME_CUES = (
    "payroll",
    "wages",
    "wage bill",
    "labor income",
    "salaries",
    "salary",
    "compensation",
)

_MRIO_TRIGGERS = (
    "spillover",
    "spillovers",
    "mrio",
    "commuting",
    "commuter",
    "multi-county",
    "multicounty",
    "cross-county",
    "neighboring",
    "regional spillover",
    "triangle",
    "research triangle",
    "piedmont triad",
)

_UNCERTAINTY_TRIGGERS = (
    "confidence interval",
    "uncertainty",
    "monte carlo",
    "90% ci",
    "95% ci",
    "error bars",
    "bootstrap",
    "uq",
    "probabilistic",
)

_PURCHASER_PRICE_TRIGGERS = (
    "purchaser",
    "purchaser price",
    "purchaser-price",
    "retail spending",
    "consumer spending",
    "retail price",
    "delivered price",
)

_CROWDING_OUT_TRIGGERS = (
    "crowding out",
    "crowding-out",
    "tight labor",
    "supply constrained",
    "supply-constrained",
    "cge-lite",
    "cge lite",
    "labor constrained",
    "labor constraint",
)


def _read_parquet_rows(path: Path, columns: list[str]) -> list[dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(
            f"Required OpenSAM processed artifact missing: {path}. "
            "Run `uv run opensam build --state NC` first."
        )
    con = duckdb.connect()
    try:
        cols_sql = ", ".join(columns)
        escaped = str(path).replace("'", "''")
        cur = con.execute(f"SELECT {cols_sql} FROM read_parquet('{escaped}')")
        rows = cur.fetchall()
        return [dict(zip(columns, row, strict=True)) for row in rows]
    finally:
        con.close()


def _tokenize(text: str) -> list[str]:
    return [tok for tok in re.findall(r"[a-z0-9]+", text.lower()) if len(tok) > 1]


@lru_cache(maxsize=1)
def _load_sector_index() -> dict[str, Any]:
    """Load all 402 BEA sectors from parquet and build a deterministic TF-IDF index."""
    rows = _read_parquet_rows(
        NATIONAL_SECTORS_PARQUET,
        [
            "code",
            "name",
            "summary_code",
            "sector_group",
            "national_output_m",
            "national_employment",
            "jobs_per_million_output",
        ],
    )
    by_code: dict[str, dict[str, Any]] = {}
    doc_freq: Counter[str] = Counter()
    doc_tokens: dict[str, Counter[str]] = {}

    for row in rows:
        code = str(row["code"]).strip()
        by_code[code] = row
        # Weight sector name tokens 2x vs sector_group 1x
        name_toks = _tokenize(str(row["name"]))
        grp_toks = _tokenize(str(row["sector_group"]))
        counts = Counter(name_toks)
        for tok in name_toks:
            counts[tok] += 1
        for tok in grp_toks:
            counts[tok] += 1
        doc_tokens[code] = counts
        for tok in counts:
            doc_freq[tok] += 1

    n_docs = max(len(rows), 1)
    idf: dict[str, float] = {
        tok: math.log((n_docs + 1.0) / (df + 1.0)) + 1.0 for tok, df in doc_freq.items()
    }
    doc_vecs: dict[str, dict[str, float]] = {}
    doc_norms: dict[str, float] = {}
    for code, counts in doc_tokens.items():
        vec = {tok: float(cnt) * idf[tok] for tok, cnt in counts.items()}
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        doc_vecs[code] = vec
        doc_norms[code] = norm

    # Filter DOMAIN_SYNONYMS strictly to verified codes present in parquet
    verified_synonyms: dict[str, list[tuple[str, float]]] = {}
    for phrase, targets in DOMAIN_SYNONYMS.items():
        valid = [(c, w) for c, w in targets if c in by_code]
        if valid:
            verified_synonyms[phrase] = valid

    return {
        "rows": rows,
        "by_code": by_code,
        "idf": idf,
        "doc_vecs": doc_vecs,
        "doc_norms": doc_norms,
        "synonyms": verified_synonyms,
    }


def _discover_built_macro_paths() -> list[tuple[str, Path]]:
    """Return ``(state_abbr, macro_parquet_path)`` across all built states in state_registry.json."""
    discovered: dict[str, Path] = {}
    if STATE_REGISTRY_JSON.exists():
        try:
            raw = json.loads(STATE_REGISTRY_JSON.read_text(encoding="utf-8"))
            for st_key, entry in (raw.get("states") or {}).items():
                st = str(entry.get("state_abbr") or st_key).strip().upper()
                rel = (entry.get("artifacts") or {}).get("macro")
                if rel:
                    cand = ROOT_DIR / rel
                    if cand.exists():
                        discovered[st] = cand
        except (OSError, json.JSONDecodeError):
            pass

    if not discovered:
        for path in sorted(PROCESSED_DIR.glob("county_macro_*_2025.parquet")):
            parts = path.stem.split("_")
            if len(parts) >= 4:
                discovered[parts[2].upper()] = path
    if not discovered and COUNTY_MACRO_PARQUET.exists():
        discovered["NC"] = COUNTY_MACRO_PARQUET

    return sorted(discovered.items())


@lru_cache(maxsize=1)
def _load_region_index() -> dict[str, Any]:
    """Load all built-state macro counties (CA, DC, NC, NY, TN, TX) and all 3,222 US counties."""
    macro_cols = [
        "fips",
        "name",
        "gdp_2025_k",
        "personal_income_2025_k",
        "population_2025",
        "lodes_commute_retention_rate",
    ]
    built_rows: list[dict[str, Any]] = []
    for st_abbr, macro_path in _discover_built_macro_paths():
        for row in _read_parquet_rows(macro_path, macro_cols):
            row["fips"] = str(row["fips"]).zfill(5)
            row["state_abbr"] = st_abbr
            built_rows.append(row)

    geo_rows = _read_parquet_rows(
        COUNTY_GEO_PARQUET,
        ["fips", "state_abbr", "name", "lat", "lon"],
    )

    built_by_fips: dict[str, dict[str, Any]] = {}
    built_county_st: dict[tuple[str, str], dict[str, Any]] = {}
    built_name_candidates: dict[str, list[dict[str, Any]]] = {}
    for row in built_rows:
        fips = row["fips"]
        st = row["state_abbr"]
        built_by_fips[fips] = row
        base = str(row["name"]).split(",")[0].strip().lower()
        clean_base = re.sub(
            r"\s+(county|parish|borough|census area|municipality|city and borough)$",
            "",
            base,
        )
        if not fips.endswith("000"):
            built_county_st[(clean_base, st)] = row
            built_name_candidates.setdefault(clean_base, []).append(row)

    # Disambiguate same-name counties across built states: prefer NC first (v0.1 compat), then GDP
    built_name_map: dict[str, dict[str, Any]] = {}
    for cname, cands in built_name_candidates.items():
        cands.sort(
            key=lambda r: (
                0 if r["state_abbr"] == "NC" else 1,
                -float(r.get("gdp_2025_k") or 0.0),
            )
        )
        built_name_map[cname] = cands[0]

    geo_by_fips: dict[str, dict[str, Any]] = {}
    geo_county_st: dict[tuple[str, str], dict[str, Any]] = {}
    geo_by_name: dict[str, dict[str, Any]] = {}
    for row in geo_rows:
        fips = str(row["fips"]).zfill(5)
        row["fips"] = fips
        st = str(row["state_abbr"]).upper()
        geo_by_fips[fips] = row
        clean_name = re.sub(
            r"\s+(county|parish|borough|census area|municipality|city and borough)$",
            "",
            str(row["name"]).strip().lower(),
        )
        geo_county_st[(clean_name, st)] = row
        geo_by_name.setdefault(clean_name, row)

    return {
        "built_rows": built_rows,
        "built_by_fips": built_by_fips,
        "built_county_st": built_county_st,
        "built_name_map": built_name_map,
        "geo_by_fips": geo_by_fips,
        "geo_county_st": geo_county_st,
        "geo_by_name": geo_by_name,
    }


def _phrase_in_text(phrase: str, text_lower: str) -> bool:
    pattern = r"(?<![a-z0-9])" + re.escape(phrase) + r"(?![a-z0-9])"
    return re.search(pattern, text_lower) is not None


def search_sectors(query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Search all 402 BEA sectors deterministically via exact code + synonyms + TF-IDF.

    Returns up to ``limit`` results sorted by descending confidence in ``[0.0, 1.0]``.
    """
    idx = _load_sector_index()
    by_code: dict[str, dict[str, Any]] = idx["by_code"]
    idf: dict[str, float] = idx["idf"]
    doc_vecs: dict[str, dict[str, float]] = idx["doc_vecs"]
    doc_norms: dict[str, float] = idx["doc_norms"]
    synonyms: dict[str, list[tuple[str, float]]] = idx["synonyms"]

    q_clean = query.strip()
    if not q_clean or limit <= 0:
        return []
    q_lower = q_clean.lower()

    scores: dict[str, float] = {}
    reasons: dict[str, str] = {}

    # 1. Exact BEA 402 code mention (e.g., "325412", "54151A", "233240", "S00500")
    for token in re.findall(r"\b[0-9A-Za-z]{5,6}\b", q_clean.upper()):
        if token in by_code:
            scores[token] = 1.0
            reasons[token] = "exact_bea_code"

    # 2. Domain synonym matches (prefer longer multi-word phrases)
    matched_phrases: list[tuple[int, str, list[tuple[str, float]]]] = []
    for phrase, targets in synonyms.items():
        if _phrase_in_text(phrase, q_lower):
            matched_phrases.append((len(phrase), phrase, targets))
    matched_phrases.sort(key=lambda item: item[0], reverse=True)

    # Suppress shorter overlapping synonym phrases when a longer phrase already matched
    accepted_phrases: list[str] = []
    for _plen, phrase, targets in matched_phrases:
        if any(phrase in longer for longer in accepted_phrases):
            continue
        accepted_phrases.append(phrase)
        for code, weight in targets:
            if weight > scores.get(code, 0.0):
                scores[code] = weight
                reasons[code] = f"domain_synonym:{phrase}"

    # 3. TF-IDF cosine + token-overlap over all 402 BEA sector names & groups
    q_tokens = [tok for tok in _tokenize(q_lower) if tok not in _STOPWORDS]
    if not q_tokens:
        q_tokens = _tokenize(q_lower)

    if q_tokens:
        q_counts = Counter(q_tokens)
        q_vec = {tok: float(cnt) * idf.get(tok, 1.0) for tok, cnt in q_counts.items()}
        q_norm = math.sqrt(sum(v * v for v in q_vec.values())) or 1.0
        q_set = set(q_tokens)

        for code, d_vec in doc_vecs.items():
            dot = sum(q_vec[tok] * d_vec[tok] for tok in q_vec if tok in d_vec)
            if dot <= 0.0:
                continue
            cosine = dot / (q_norm * doc_norms[code])
            name_toks = set(_tokenize(str(by_code[code]["name"])))
            overlap = len(q_set & name_toks) / max(len(q_set), 1)
            tfidf_score = min(0.95, 0.65 * cosine + 0.35 * overlap)

            if code in scores:
                # Slight boost when both synonym and TF-IDF agree
                scores[code] = min(1.0, scores[code] + 0.04 * tfidf_score)
            elif tfidf_score >= 0.08:
                scores[code] = tfidf_score
                reasons[code] = "tfidf_token_match"

    # Substring match on full sector name as gentle tie-breaker
    if len(q_lower) >= 4:
        for code, row in by_code.items():
            if q_lower in str(row["name"]).lower():
                sub_score = 0.88
                if sub_score > scores.get(code, 0.0):
                    scores[code] = sub_score
                    reasons[code] = "name_substring"

    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    results: list[dict[str, Any]] = []
    for code, conf in ranked:
        row = by_code[code]
        results.append(
            {
                "code": code,
                "name": str(row["name"]),
                "sector_group": str(row["sector_group"]),
                "summary_code": str(row["summary_code"]),
                "national_output_m": round(float(row["national_output_m"]), 2),
                "jobs_per_million_output": round(float(row["jobs_per_million_output"]), 4),
                "confidence": round(min(1.0, max(0.0, conf)), 4),
                "match_reason": reasons.get(code, "tfidf_token_match"),
            }
        )
    return results


# ---------------------------------------------------------------------------
# Magnitude & Shock-Type Parsing
# ---------------------------------------------------------------------------

_UNIT_MULTIPLIERS: dict[str, float] = {
    "k": 1e3,
    "thousand": 1e3,
    "m": 1e6,
    "mm": 1e6,
    "mn": 1e6,
    "million": 1e6,
    "b": 1e9,
    "bn": 1e9,
    "billion": 1e9,
    "t": 1e12,
    "trillion": 1e12,
}

# Matches: -$250M, $-250M, $1.2B, $1,250.50 million, $1,250.5M, $500k, $10,000,000, +$40 million
_DOLLAR_PREFIX_RE = re.compile(
    r"(?P<sign>[+-])?\s*\$\s*(?P<sign_after>[+-])?\s*"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"\s*(?P<unit>trillion|billion|million|thousand|bn|mn|mm|k|m|b|t)?\b",
    re.IGNORECASE,
)

# Matches: 100 million dollars, 1,250.5M USD, -50M USD, 1.5 billion dollars
_DOLLAR_SUFFIX_RE = re.compile(
    r"(?P<sign>[+-])?\s*(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"\s*(?P<unit>trillion|billion|million|thousand|bn|mn|mm|k|m|b|t)?\s*"
    r"(?:us\s*)?(?:dollars?|usd)\b",
    re.IGNORECASE,
)

# Matches: +1,000 software jobs, 10k jobs, 1.5k workers, 500 R&D workers, -300 workers
_JOBS_RE = re.compile(
    r"(?P<sign>[+-])?\s*(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:\s*(?P<unit>k|thousand|million)\b)?"
    r"(?:\s+[a-zA-Z0-9&/-]+){0,3}\s+"
    r"(?:jobs?|workers?|employees?|hires?|positions?|roles?|staff|fte|ftes)\b",
    re.IGNORECASE,
)

# Unicode minus / en-dash / non-breaking space normalization for sign & numeric parsing
_UNICODE_NORM_TABLE = str.maketrans({"\u2212": "-", "\u2013": "-", "\u00a0": " "})


def _parse_amount_and_type(prompt: str) -> dict[str, Any]:
    """Deterministically extract shock_type, signed amount, and matched text."""
    norm_prompt = prompt.translate(_UNICODE_NORM_TABLE)
    p_lower = norm_prompt.lower()
    has_neg_cue = any(_phrase_in_text(cue, p_lower) for cue in _NEGATIVE_CUES)
    has_labor_cue = any(_phrase_in_text(cue, p_lower) for cue in _LABOR_INCOME_CUES)

    def _to_number(num_str: str, unit_str: str | None) -> float:
        val = float(num_str.replace(",", ""))
        if unit_str:
            val *= _UNIT_MULTIPLIERS[unit_str.lower()]
        return val

    # 1. Dollar prefix ($250M, -$250M, $-250M, $1.2B, $1,250.5M, $500k)
    m = _DOLLAR_PREFIX_RE.search(norm_prompt)
    if m:
        mag = _to_number(m.group("num"), m.group("unit"))
        explicit_sign = m.group("sign") or m.group("sign_after")
        sign = -1 if (explicit_sign == "-" or (explicit_sign is None and has_neg_cue)) else 1
        shock_type: ShockType = "labor_income" if has_labor_cue else "output"
        return {
            "shock_type": shock_type,
            "amount": sign * mag,
            "sign": sign,
            "amount_raw": m.group(0).strip(),
            "amount_defaulted": False,
        }

    # 2. Dollar suffix (100 million dollars, 50M USD)
    m = _DOLLAR_SUFFIX_RE.search(norm_prompt)
    if m:
        mag = _to_number(m.group("num"), m.group("unit"))
        explicit_sign = m.group("sign")
        sign = -1 if (explicit_sign == "-" or (explicit_sign is None and has_neg_cue)) else 1
        shock_type = "labor_income" if has_labor_cue else "output"
        return {
            "shock_type": shock_type,
            "amount": sign * mag,
            "sign": sign,
            "amount_raw": m.group(0).strip(),
            "amount_defaulted": False,
        }

    # 3. Job / worker counts (+1,000 software jobs, 10k jobs, -300 workers)
    m = _JOBS_RE.search(norm_prompt)
    if m:
        mag = _to_number(m.group("num"), m.group("unit"))
        explicit_sign = m.group("sign")
        sign = -1 if (explicit_sign == "-" or (explicit_sign is None and has_neg_cue)) else 1
        return {
            "shock_type": "employment",
            "amount": sign * mag,
            "sign": sign,
            "amount_raw": m.group(0).strip(),
            "amount_defaulted": False,
        }

    # 4. Default if no numeric shock magnitude was specified
    sign = -1 if has_neg_cue else 1
    return {
        "shock_type": "output",
        "amount": sign * 100_000_000.0,
        "sign": sign,
        "amount_raw": None,
        "amount_defaulted": True,
    }


# ---------------------------------------------------------------------------
# Region & MRIO Resolution
# ---------------------------------------------------------------------------

_FIPS_RE = re.compile(r"\b(\d{5})\b")
_COUNTY_EXPLICIT_ST_RE = re.compile(
    r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\s+County(?:,\s*|\s+)([A-Z]{2})\b"
)
_COUNTY_ST_RE = re.compile(
    r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?),\s*([A-Z]{2})\b"
)
_COUNTY_WORD_RE = re.compile(
    r"\b([A-Za-z]+(?:\s+[A-Za-z]+)?)\s+county\b",
    re.IGNORECASE,
)


def _resolve_region(prompt: str) -> dict[str, Any]:
    """Resolve county / state / metro region across all built states + 3,222 US counties."""
    ridx = _load_region_index()
    built_by_fips: dict[str, dict[str, Any]] = ridx["built_by_fips"]
    built_county_st: dict[tuple[str, str], dict[str, Any]] = ridx["built_county_st"]
    built_name_map: dict[str, dict[str, Any]] = ridx["built_name_map"]
    geo_by_fips: dict[str, dict[str, Any]] = ridx["geo_by_fips"]
    geo_county_st: dict[tuple[str, str], dict[str, Any]] = ridx["geo_county_st"]
    geo_by_name: dict[str, dict[str, Any]] = ridx["geo_by_name"]

    p_lower = prompt.lower()

    # 1. Explicit 5-digit FIPS codes present in built states or US county gazetteer
    explicit_fips: list[str] = []
    for cand in _FIPS_RE.findall(prompt):
        if (cand in built_by_fips or cand in geo_by_fips) and cand not in explicit_fips:
            explicit_fips.append(cand)
    if explicit_fips:
        names = [
            str(built_by_fips[f]["name"])
            if f in built_by_fips
            else f"{geo_by_fips[f]['name']}, {geo_by_fips[f]['state_abbr']}"
            for f in explicit_fips
        ]
        return {
            "fips": explicit_fips,
            "name": " + ".join(names),
            "matched_alias": ",".join(explicit_fips),
            "confidence": 1.0,
            "is_multi_county": len(explicit_fips) > 1,
            "region_defaulted": False,
        }

    # 2. Explicit "<Name> County, <ST>" or "<Name> County <ST>" (exact county + state)
    m_exp = _COUNTY_EXPLICIT_ST_RE.search(prompt)
    if m_exp:
        cname = m_exp.group(1).strip().lower()
        st = m_exp.group(2).strip().upper()
        if (cname, st) in built_county_st:
            row = built_county_st[(cname, st)]
            return {
                "fips": [row["fips"]],
                "name": str(row["name"]),
                "matched_alias": m_exp.group(0),
                "confidence": 0.99,
                "is_multi_county": False,
                "region_defaulted": False,
            }
        if (cname, st) in geo_county_st:
            row = geo_county_st[(cname, st)]
            return {
                "fips": [row["fips"]],
                "name": f"{row['name']}, {row['state_abbr']}",
                "matched_alias": m_exp.group(0),
                "confidence": 0.98,
                "is_multi_county": False,
                "region_defaulted": False,
            }

    # 3. Curated aliases: distinguish single-county/city origin vs multi-county corridor
    single_hits: list[tuple[int, str, list[str], str]] = []
    multi_hits: list[tuple[int, str, list[str], str]] = []
    for alias, fips_list, display_name, is_multi in REGION_ALIASES:
        if _phrase_in_text(alias, p_lower):
            if is_multi:
                multi_hits.append((len(alias), alias, fips_list, display_name))
            else:
                single_hits.append((len(alias), alias, fips_list, display_name))

    # Prefer specific single-county/city alias over statewide (*000) aliases
    county_single_hits = [h for h in single_hits if not h[2][0].endswith("000")]
    if county_single_hits:
        county_single_hits.sort(key=lambda item: item[0], reverse=True)
        _, alias, fips_list, display_name = county_single_hits[0]
        return {
            "fips": list(fips_list),
            "name": display_name,
            "matched_alias": alias,
            "confidence": 0.96,
            "is_multi_county": False,
            "region_defaulted": False,
            "_corridor_fips": multi_hits[0][2] if multi_hits else [],
        }

    if multi_hits:
        multi_hits.sort(key=lambda item: item[0], reverse=True)
        _, alias, fips_list, display_name = multi_hits[0]
        return {
            "fips": list(fips_list),
            "name": display_name,
            "matched_alias": alias,
            "confidence": 0.96,
            "is_multi_county": True,
            "region_defaulted": False,
            "_corridor_fips": list(fips_list),
        }

    # 4. Explicit "<County>, <ST>" (supports any of 3,222 US counties!)
    m_st = _COUNTY_ST_RE.search(prompt)
    if m_st:
        cname = m_st.group(1).strip().lower()
        st = m_st.group(2).strip().upper()
        if (cname, st) in built_county_st:
            row = built_county_st[(cname, st)]
            return {
                "fips": [row["fips"]],
                "name": str(row["name"]),
                "matched_alias": m_st.group(0),
                "confidence": 0.99,
                "is_multi_county": False,
                "region_defaulted": False,
            }
        if (cname, st) in geo_county_st:
            row = geo_county_st[(cname, st)]
            return {
                "fips": [row["fips"]],
                "name": f"{row['name']}, {row['state_abbr']}",
                "matched_alias": m_st.group(0),
                "confidence": 0.98,
                "is_multi_county": False,
                "region_defaulted": False,
            }

    # 5. "<Name> County" against all built states (570 counties) then US gazetteer
    for m_cnty in _COUNTY_WORD_RE.finditer(prompt):
        cand = m_cnty.group(1).strip().lower()
        parts = cand.split()
        for start in range(len(parts)):
            sub = " ".join(parts[start:])
            if sub in built_name_map:
                row = built_name_map[sub]
                return {
                    "fips": [row["fips"]],
                    "name": str(row["name"]),
                    "matched_alias": m_cnty.group(0),
                    "confidence": 0.95,
                    "is_multi_county": False,
                    "region_defaulted": False,
                }
            if sub in geo_by_name:
                row = geo_by_name[sub]
                return {
                    "fips": [row["fips"]],
                    "name": f"{row['name']}, {row['state_abbr']}",
                    "matched_alias": m_cnty.group(0),
                    "confidence": 0.93,
                    "is_multi_county": False,
                    "region_defaulted": False,
                }

    # 6. Preposition + built county name (e.g., "in Alamance", "in Travis", "in Knox")
    for cname, row in sorted(built_name_map.items(), key=lambda kv: -len(kv[0])):
        if row["fips"].endswith("000") or len(cname) < 4:
            continue
        if re.search(rf"\b(?:in|for|across|of)\s+{re.escape(cname)}\b", p_lower):
            return {
                "fips": [row["fips"]],
                "name": str(row["name"]),
                "matched_alias": cname,
                "confidence": 0.92,
                "is_multi_county": False,
                "region_defaulted": False,
            }

    # 7. Statewide built-state alias ("North Carolina", "Texas", "Tennessee", "California", "New York")
    if single_hits:
        single_hits.sort(key=lambda item: item[0], reverse=True)
        _, alias, fips_list, display_name = single_hits[0]
        return {
            "fips": list(fips_list),
            "name": display_name,
            "matched_alias": alias,
            "confidence": 0.95,
            "is_multi_county": False,
            "region_defaulted": False,
        }

    # 8. Fallback to North Carolina statewide (flagged explicitly in warnings)
    return {
        "fips": ["37000"],
        "name": "North Carolina",
        "matched_alias": "default_nc_statewide",
        "confidence": 0.30,
        "is_multi_county": False,
        "region_defaulted": True,
    }


def _detect_rpc_method(prompt_lower: str) -> RPCMethod:
    # Check 'aflq' before 'flq' so substring match never misclassifies AFLQ
    if _phrase_in_text("aflq", prompt_lower) or "augmented flq" in prompt_lower:
        return "aflq"
    if _phrase_in_text("flq", prompt_lower) or "flegg" in prompt_lower:
        return "flq"
    if _phrase_in_text("slq", prompt_lower) or "simple location quotient" in prompt_lower:
        return "slq"
    return "gravity"


def _detect_mrio(prompt_lower: str, region: dict[str, Any]) -> dict[str, Any]:
    triggers = [term for term in _MRIO_TRIGGERS if _phrase_in_text(term, prompt_lower)]
    include_mrio = bool(triggers)
    origin_fips: list[str] = list(region["fips"])
    corridor_fips: list[str] = list(region.pop("_corridor_fips", []))

    mrio_fips: list[str] = []
    if include_mrio:
        origin_set = set(origin_fips)
        if corridor_fips:
            mrio_fips = [f for f in corridor_fips if f not in origin_set]
        if not mrio_fips:
            if any(f in TRIANGLE_FIPS for f in origin_fips):
                peers = [f for f in TRIANGLE_FIPS if f not in origin_set]
                mrio_fips = peers if peers else list(TRIANGLE_FRINGE_FIPS)
            elif any(f in TRIAD_FIPS for f in origin_fips):
                mrio_fips = [f for f in TRIAD_FIPS if f not in origin_set]
            elif origin_fips == ["37119"]:
                # Charlotte metro neighboring NC counties (verified in NC macro parquet)
                mrio_fips = ["37025", "37071", "37179"]

    return {
        "include_mrio": include_mrio,
        "mrio_fips": mrio_fips,
        "trigger_terms": triggers,
    }


def _detect_suggested_preset(prompt_lower: str, top_code: str | None) -> str | None:
    if any(k in prompt_lower for k in ("data center", "datacenter", "hyperscale")):
        if any(k in prompt_lower for k in ("opex", "operating", "operations", "electricity", "carbon")):
            return "ai_datacenter_opex"
        return "ai_datacenter_capex"
    if any(k in prompt_lower for k in ("automation", "reallocation", "displace", "ai labor")):
        return "ai_automation_reallocation"
    if any(k in prompt_lower for k in ("ev battery", "battery plant", "gigafactory")):
        return "ev_battery_supply_chain"
    if top_code in ("325412", "325414") and any(
        k in prompt_lower for k in ("campus", "triangle", "biomanufacturing")
    ):
        return "triangle_biotech_campus"
    return None


def parse_nl_scenario(prompt: str) -> dict[str, Any]:
    """Deterministically parse a natural-language economic shock prompt.

    Returns an auditable dictionary containing:
      - ``parsed_ok``: bool
      - ``shock_type``: ``"output" | "employment" | "labor_income"``
      - ``amount``: signed float (negative for contractions/layoffs)
      - ``sign``: ``+1`` or ``-1``
      - ``region``: verified FIPS list, name, matched alias, confidence
      - ``sector_matches``: top-3 verified BEA 402 sector candidates with confidence
      - ``selected_sector``: top-1 BEA 402 candidate (or ``None``)
      - ``mrio``: detected MRIO intent and spillover county FIPS list
      - ``rpc_method``: ``"gravity" | "flq" | "aflq" | "slq"``
      - ``include_uncertainty``: bool
      - ``suggested_preset``: matching composite preset id if applicable
      - ``shock_request``: ready-to-run ``ShockRequest`` dict (if ``amount > 0``)
      - ``composite_scenario``: ready-to-run ``CompositeScenario`` dict (supports signed shocks)
      - ``warnings``: explicit audit notes for any defaulted or ambiguous fields
    """
    prompt_clean = prompt.strip()
    prompt_lower = prompt_clean.lower()

    mag = _parse_amount_and_type(prompt_clean)
    region = _resolve_region(prompt_clean)
    mrio = _detect_mrio(prompt_lower, region)
    rpc_method = _detect_rpc_method(prompt_lower)
    include_uncertainty = any(_phrase_in_text(t, prompt_lower) for t in _UNCERTAINTY_TRIGGERS)
    price_basis: PriceBasis = (
        "purchaser"
        if mag["shock_type"] == "output"
        and any(_phrase_in_text(t, prompt_lower) for t in _PURCHASER_PRICE_TRIGGERS)
        else "producer"
    )
    apply_crowding_out = any(_phrase_in_text(t, prompt_lower) for t in _CROWDING_OUT_TRIGGERS)

    sector_matches = search_sectors(prompt_clean, limit=3)
    selected_sector = sector_matches[0] if sector_matches else None
    top_code = selected_sector["code"] if selected_sector else None
    suggested_preset = _detect_suggested_preset(prompt_lower, top_code)

    warnings: list[str] = []
    if mag["amount_defaulted"]:
        warnings.append("No explicit dollar or job magnitude found; defaulted to $100M output.")
    if region["region_defaulted"]:
        warnings.append("No explicit county/city matched; defaulted to North Carolina (37000).")
    if selected_sector is None:
        warnings.append("Could not match a BEA 402 industry; specify an industry or BEA code.")
    elif selected_sector["confidence"] < 0.45:
        warnings.append(
            f"Low industry match confidence ({selected_sector['confidence']:.2f}) for "
            f"{selected_sector['code']} ({selected_sector['name']}); verify sector_matches."
        )
    if mag["amount"] == 0.0:
        warnings.append(
            "Zero shock magnitude parsed; single-sector ShockRequest requires amount > 0 "
            "(routed to composite_scenario with zero net impact)."
        )
    elif mag["sign"] < 0:
        warnings.append(
            "Negative shock detected; route through run_composite_scenario (signed superposition) "
            "since single-sector ShockRequest requires amount > 0."
        )

    shock_request: dict[str, Any] | None = None
    composite_scenario: dict[str, Any] | None = None

    if selected_sector is not None:
        if mag["amount"] > 0:
            shock_request = {
                "fips": list(region["fips"]),
                "sector_code": selected_sector["code"],
                "shock_type": mag["shock_type"],
                "amount": float(mag["amount"]),
                "rpc_method": rpc_method,
                "include_mrio": mrio["include_mrio"],
                "mrio_fips": list(mrio["mrio_fips"]),
                "include_uncertainty": include_uncertainty,
                "price_basis": price_basis,
                "apply_crowding_out": apply_crowding_out,
            }
        composite_scenario = {
            "id": "nl_parsed_scenario",
            "name": f"Parsed Scenario: {selected_sector['name']} in {region['name']}",
            "description": prompt_clean,
            "fips": list(region["fips"]),
            "mrio_fips": list(mrio["mrio_fips"]) if mrio["include_mrio"] else [],
            "rpc_method": rpc_method,
            "legs": [
                {
                    "sector_code": selected_sector["code"],
                    "shock_type": mag["shock_type"],
                    "amount": float(mag["amount"]),
                    "label": selected_sector["name"],
                }
            ],
        }

    return {
        "prompt": prompt_clean,
        "parsed_ok": selected_sector is not None,
        "shock_type": mag["shock_type"],
        "amount": float(mag["amount"]),
        "sign": int(mag["sign"]),
        "amount_raw": mag["amount_raw"],
        "amount_defaulted": bool(mag["amount_defaulted"]),
        "region": region,
        "sector_matches": sector_matches,
        "selected_sector": selected_sector,
        "mrio": mrio,
        "rpc_method": rpc_method,
        "include_uncertainty": include_uncertainty,
        "price_basis": price_basis,
        "apply_crowding_out": apply_crowding_out,
        "suggested_preset": suggested_preset,
        "shock_request": shock_request,
        "composite_scenario": composite_scenario,
        "warnings": warnings,
    }
