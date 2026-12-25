"""Eckert-Fort-Schott-Yang (EFSY) Linear Programming Unsuppression Engine.

Implements a hierarchical constrained Linear Programming (LP) solver using
SciPy HiGHS (`scipy.optimize.linprog(..., method="highs")`) to unsuppress
confidentiality-masked county industry cells in Census County Business
Patterns (CBP) and BLS Quarterly Census of Employment and Wages (QCEW).

Key features:
- Exact Census Bureau CBP `EMPSZES` employment size-class bounds (`210`..`273`),
  preventing double-counting between `260` (1,000+) and its sub-classes
  `262`, `263`, `271`, `273`.
- Global hierarchical NAICS tree adding-up constraints (6-digit -> 5-digit ->
  4-digit -> 3-digit -> 2-digit -> total) with heavily penalized slack variables
  so minor Census/BLS noise perturbation never causes infeasibility.
- Fusion of 2025 BLS QCEW (private `own_code=5` and government `own_code=1,2,3`)
  with 2023 Census CBP LP-unsuppressed priors scaled by county 2-digit growth
  ratios, plus hierarchical wage reconciliation.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
import pandas as pd
from scipy.optimize import linprog
from scipy.sparse import csc_matrix

# Exact Census Bureau CBP EMPSZES size-class employment bounds per establishment.
CBP_SIZE_CLASS_BOUNDS: dict[str, tuple[int, int]] = {
    "210": (1, 4),
    "220": (5, 9),
    "230": (10, 19),
    "241": (20, 49),
    "242": (50, 99),
    "251": (100, 249),
    "252": (250, 499),
    "254": (500, 999),
    "260": (1000, 5000),
    "262": (1000, 1499),
    "263": (1500, 2499),
    "271": (2500, 4999),
    "273": (5000, 15000),
}

CBP_BASE_SIZE_CLASSES: tuple[str, ...] = (
    "210",
    "220",
    "230",
    "241",
    "242",
    "251",
    "252",
    "254",
)
CBP_LARGE_SUBCLASSES: tuple[str, ...] = ("262", "263", "271", "273")

_COMBINED_NAICS2: dict[str, str] = {
    "31": "31-33",
    "32": "31-33",
    "33": "31-33",
    "44": "44-45",
    "45": "44-45",
    "48": "48-49",
    "49": "48-49",
}


@dataclass
class CountyUnsuppressDiagnostics:
    """Audit metrics for one county's unsuppression and reconciliation run."""

    fips: str
    mode: str
    n_total_cells: int
    n_disclosed_qcew: int
    n_disclosed_cbp: int
    n_unsuppressed_lp: int
    suppression_share_before: float
    emp_reconciliation_pct: float
    wages_reconciliation_pct: float
    target_total_emp: float
    disclosed_leaf_emp_before: float
    solved_leaf_emp_after: float
    target_total_wages: float
    solved_leaf_wages_after: float
    lp_status: str
    lp_slack_total: float
    bounds_violations: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class UnsuppressResult:
    """Solved county leaf industry table and diagnostics."""

    cells: pd.DataFrame
    diagnostics: CountyUnsuppressDiagnostics


def naics_to_naics2(naics: str) -> str:
    """Map any NAICS code (2- to 6-digit or hyphenated sector) to its 2-digit sector."""
    code = str(naics).strip()
    if code in ("00", "10"):
        return "00"
    if code in ("31-33", "44-45", "48-49"):
        return code
    prefix = code[:2]
    return _COMBINED_NAICS2.get(prefix, prefix)


def naics_level(naics: str) -> int:
    """Return hierarchy depth: 0 (total), 2 (sector), 3, 4, 5, or 6."""
    code = str(naics).strip()
    if code in ("00", "10"):
        return 0
    if code in ("31-33", "44-45", "48-49") or len(code) == 2:
        return 2
    return len(code)


def naics_parent(naics: str) -> str | None:
    """Return the immediate parent NAICS code in the CBP/QCEW hierarchy."""
    code = str(naics).strip()
    if code in ("00", "10"):
        return None
    if code in ("31-33", "44-45", "48-49") or len(code) == 2:
        return "00"
    if len(code) == 3:
        return naics_to_naics2(code)
    if len(code) in (4, 5, 6):
        return code[:-1]
    return None


def compute_size_class_bounds(
    size_counts: dict[str, int],
    total_estab: int = 0,
) -> tuple[float, float]:
    """Compute exact CBP [lb, ub] employment bounds from EMPSZES establishment counts.

    Avoids double-counting `260` (1,000+ employees) with its sub-classes
    `262`, `263`, `271`, `273`. Any residual establishments in `260` beyond
    the sum of reported `262..273` sub-classes use `260`'s `[1000, 5000]` bounds.
    Any unreported establishments (`total_estab - reported_estab > 0`) contribute
    `[1, 499]` conservatively unless no size classes were reported at all.
    """
    lb = 0.0
    ub = 0.0
    reported_estab = 0

    for code in CBP_BASE_SIZE_CLASSES:
        cnt = int(size_counts.get(code, 0))
        if cnt > 0:
            lo, hi = CBP_SIZE_CLASS_BOUNDS[code]
            lb += cnt * lo
            ub += cnt * hi
            reported_estab += cnt

    sub_large_estab = 0
    for code in CBP_LARGE_SUBCLASSES:
        cnt = int(size_counts.get(code, 0))
        if cnt > 0:
            lo, hi = CBP_SIZE_CLASS_BOUNDS[code]
            lb += cnt * lo
            ub += cnt * hi
            sub_large_estab += cnt
            reported_estab += cnt

    cnt_260 = int(size_counts.get("260", 0))
    rem_260 = max(0, cnt_260 - sub_large_estab)
    if rem_260 > 0:
        lo, hi = CBP_SIZE_CLASS_BOUNDS["260"]
        lb += rem_260 * lo
        ub += rem_260 * hi
        reported_estab += rem_260

    if total_estab > reported_estab:
        rem = total_estab - reported_estab
        # Unclassified establishments must have at least 1 employee; cap wide
        # enough not to pinch feasibility if a large firm is omitted from detail.
        lb += rem * 1.0
        ub += rem * (5000.0 if reported_estab == 0 else 500.0)

    ub = max(ub, lb)
    return float(lb), float(ub)


def solve_efsy_hierarchy_lp(
    nodes: dict[str, dict[str, Any]],
    children_map: dict[str, list[str]],
    slack_penalty: float = 1e6,
) -> tuple[dict[str, float], str, float]:
    """Solve the EFSY hierarchical minimum-deviation LP using HiGHS.

    Decision variables:
        - e_i in [lb_i, ub_i] for each node i in `nodes`
        - d_pos_i, d_neg_i >= 0 for each non-fixed node i (L1 deviation from target_i)
        - s_pos_j, s_neg_j >= 0 for each parent-child adding-up equation j

    Constraints:
        - For each parent p with children C(p):
            sum_{c in C(p)} e_c - e_p + s_pos_p - s_neg_p = 0
        - For each non-fixed node i:
            e_i - d_pos_i + d_neg_i = target_i

    Objective:
        min  slack_penalty * sum_p (s_pos_p + s_neg_p)
             + sum_{i non-fixed} (1 / max(target_i, 1.0)) * (d_pos_i + d_neg_i)
    """
    node_ids = list(nodes.keys())
    n_nodes = len(node_ids)
    if n_nodes == 0:
        return {}, "empty", 0.0

    idx_of = {nid: i for i, nid in enumerate(node_ids)}
    free_indices = [i for i, nid in enumerate(node_ids) if not nodes[nid].get("is_fixed", False)]
    parent_eqs = []
    for p, cs in children_map.items():
        if p not in idx_of:
            continue
        unique_children = list(dict.fromkeys(c for c in cs if c in idx_of and c != p))
        if unique_children:
            parent_eqs.append((p, unique_children))

    n_free = len(free_indices)
    n_eq_hier = len(parent_eqs)
    n_vars = n_nodes + 2 * n_free + 2 * n_eq_hier
    n_rows = n_eq_hier + n_free

    c = np.zeros(n_vars, dtype=np.float64)
    bounds: list[tuple[float, float | None]] = []

    for nid in node_ids:
        lb = float(nodes[nid]["lb"])
        ub = max(float(nodes[nid]["ub"]), lb)
        bounds.append((lb, ub))

    # L1 deviation variables for free (suppressed) nodes
    dev_offset = n_nodes
    for k, i in enumerate(free_indices):
        target = max(float(nodes[node_ids[i]]["target"]), 1.0)
        weight = 1.0 / target
        c[dev_offset + 2 * k] = weight
        c[dev_offset + 2 * k + 1] = weight
        bounds.append((0.0, None))
        bounds.append((0.0, None))

    # Adding-up slack variables for parent-child equations
    slack_offset = dev_offset + 2 * n_free
    for j in range(n_eq_hier):
        c[slack_offset + 2 * j] = slack_penalty
        c[slack_offset + 2 * j + 1] = slack_penalty
        bounds.append((0.0, None))
        bounds.append((0.0, None))

    if n_rows == 0:
        solved = {
            nid: float(np.clip(nodes[nid]["target"], nodes[nid]["lb"], nodes[nid]["ub"]))
            for nid in node_ids
        }
        return solved, "trivial", 0.0

    rows: list[int] = []
    cols: list[int] = []
    vals: list[float] = []
    b_eq = np.zeros(n_rows, dtype=np.float64)

    # 1. Parent-child adding-up rows
    for j, (parent_id, child_ids) in enumerate(parent_eqs):
        p_idx = idx_of[parent_id]
        rows.append(j)
        cols.append(p_idx)
        vals.append(-1.0)
        for cid in child_ids:
            rows.append(j)
            cols.append(idx_of[cid])
            vals.append(1.0)
        # + s_pos_j - s_neg_j
        rows.append(j)
        cols.append(slack_offset + 2 * j)
        vals.append(1.0)
        rows.append(j)
        cols.append(slack_offset + 2 * j + 1)
        vals.append(-1.0)
        b_eq[j] = 0.0

    # 2. L1 deviation rows for free nodes
    for k, i in enumerate(free_indices):
        r = n_eq_hier + k
        rows.append(r)
        cols.append(i)
        vals.append(1.0)
        rows.append(r)
        cols.append(dev_offset + 2 * k)
        vals.append(-1.0)
        rows.append(r)
        cols.append(dev_offset + 2 * k + 1)
        vals.append(1.0)
        b_eq[r] = float(nodes[node_ids[i]]["target"])

    a_eq = csc_matrix((vals, (rows, cols)), shape=(n_rows, n_vars))
    res = linprog(c, A_eq=a_eq, b_eq=b_eq, bounds=bounds, method="highs")

    if not res.success or res.x is None:
        # Fallback: clip targets strictly to bounds (should not trigger with slacks)
        solved = {
            nid: float(np.clip(nodes[nid]["target"], nodes[nid]["lb"], nodes[nid]["ub"]))
            for nid in node_ids
        }
        return solved, f"fallback:{res.message}", float("nan")

    x = res.x
    solved = {}
    for i, nid in enumerate(node_ids):
        lb = float(nodes[nid]["lb"])
        ub = max(float(nodes[nid]["ub"]), lb)
        solved[nid] = float(np.clip(x[i], lb, ub))

    slack_total = float(np.sum(x[slack_offset:])) if n_eq_hier > 0 else 0.0
    return solved, "optimal", slack_total


def _extract_cbp_county_nodes(
    cbp_county_df: pd.DataFrame,
) -> tuple[dict[str, dict[str, Any]], dict[str, list[str]]]:
    """Build hierarchical CBP node dict (with exact EMPSZES bounds) for one county."""
    if cbp_county_df.empty:
        return {}, {}

    df = cbp_county_df.copy()
    df["NAICS2017"] = df["NAICS2017"].astype(str).str.strip()
    df["EMPSZES"] = df["EMPSZES"].astype(str).str.strip()
    df["ESTAB"] = pd.to_numeric(df["ESTAB"], errors="coerce").fillna(0).astype(int)
    df["EMP"] = pd.to_numeric(df["EMP"], errors="coerce").fillna(0).astype(float)
    df["PAYANN"] = pd.to_numeric(df["PAYANN"], errors="coerce").fillna(0).astype(float)

    nodes: dict[str, dict[str, Any]] = {}
    for naics, grp in df.groupby("NAICS2017", sort=False):
        r001 = grp[grp["EMPSZES"] == "001"]
        sz_rows = grp[grp["EMPSZES"] != "001"]
        size_counts = {
            str(row["EMPSZES"]): int(row["ESTAB"])
            for _, row in sz_rows.iterrows()
            if int(row["ESTAB"]) > 0
        }

        if not r001.empty:
            estab = int(r001["ESTAB"].iloc[0])
            emp = float(r001["EMP"].iloc[0])
            payann_usd = float(r001["PAYANN"].iloc[0]) * 1000.0
        else:
            # Size-class rows without a 001 total row
            sub_cnt = sum(size_counts.get(k, 0) for k in CBP_BASE_SIZE_CLASSES)
            sub_lg = sum(size_counts.get(k, 0) for k in CBP_LARGE_SUBCLASSES)
            rem_260 = max(0, size_counts.get("260", 0) - sub_lg)
            estab = sub_cnt + sub_lg + rem_260
            emp = 0.0
            payann_usd = 0.0

        sz_lb, sz_ub = compute_size_class_bounds(size_counts, total_estab=estab)
        if emp > 0.0:
            lb, ub, target = emp, emp, emp
            is_fixed = True
            was_suppressed = False
        elif estab > 0:
            lb, ub = sz_lb, sz_ub
            # Skewed midpoint (0.4) matches empirical right-skewed firm-size distribution
            target = lb + 0.4 * (ub - lb)
            is_fixed = False
            was_suppressed = True
        else:
            lb, ub, target = 0.0, 0.0, 0.0
            is_fixed = True
            was_suppressed = False

        nodes[naics] = {
            "naics": naics,
            "level": naics_level(naics),
            "estab": estab,
            "emp_raw": emp,
            "payann_usd": payann_usd,
            "lb": lb,
            "ub": ub,
            "size_lb": sz_lb,
            "size_ub": sz_ub,
            "target": target,
            "is_fixed": is_fixed,
            "was_suppressed": was_suppressed,
        }

    # Build parent -> children links across existing nodes.
    # For CBP 2017+, Census omits <3-establishment child NAICS codes, leaving a
    # positive residual between parent EMP and sum(published child EMPs). We add
    # explicit unallocated residual nodes (`{parent}__resid`, level = parent_level+1)
    # whenever a parent has children so the LP strictly conserves employment.
    children_map: dict[str, list[str]] = {}
    for naics in list(nodes.keys()):
        parent = naics_parent(naics)
        if parent is not None and parent in nodes:
            children_map.setdefault(parent, []).append(naics)

    for parent, children in list(children_map.items()):
        p_node = nodes[parent]
        child_estab_sum = sum(nodes[c]["estab"] for c in children)
        child_emp_sum = sum(nodes[c]["emp_raw"] for c in children if nodes[c]["is_fixed"])
        has_sup_child = any(not nodes[c]["is_fixed"] for c in children)
        estab_gap = max(0, p_node["estab"] - child_estab_sum)
        emp_gap = max(0.0, p_node["ub"] - child_emp_sum)

        if estab_gap > 0 or (not has_sup_child and emp_gap > 0.5):
            resid_id = f"{parent}__resid"
            resid_lb = 0.0
            resid_ub = max(emp_gap, float(estab_gap) * 500.0, 1.0)
            # If all real children are fixed, residual absorbs exact gap
            resid_target = max(0.0, p_node["target"] - sum(nodes[c]["target"] for c in children))
            resid_target = float(np.clip(resid_target, resid_lb, resid_ub))
            nodes[resid_id] = {
                "naics": resid_id,
                "parent_naics": parent,
                "level": p_node["level"] + 1,
                "estab": estab_gap,
                "emp_raw": 0.0,
                "payann_usd": max(
                    0.0,
                    p_node["payann_usd"] - sum(nodes[c]["payann_usd"] for c in children),
                ),
                "lb": resid_lb,
                "ub": resid_ub,
                "size_lb": resid_lb,
                "size_ub": resid_ub,
                "target": resid_target,
                "is_fixed": False,
                "was_suppressed": True,
                "is_residual": True,
            }
            children_map[parent].append(resid_id)

    return nodes, children_map


def unsuppress_cbp_county(
    cbp_county_df: pd.DataFrame,
    fips: str,
    state_avg_pay: dict[str, float] | None = None,
) -> UnsuppressResult:
    """Run EFSY LP unsuppression on Census CBP rows for one county.

    Returns the finest-available non-overlapping leaf NAICS table (preferring
    6-digit NAICS, plus coarsest published ancestor where finer children were
    omitted by Census so total county CBP employment is 100% conserved).
    """
    nodes, children_map = _extract_cbp_county_nodes(cbp_county_df)
    solved, lp_status, slack_total = solve_efsy_hierarchy_lp(nodes, children_map)

    # Identify finest non-overlapping leaf nodes covering the entire county tree.
    # A real node is a leaf if it has no real children; if a parent has real
    # children AND a positive residual node (`__resid`), the residual is mapped
    # to the parent's NAICS code (tagged was_suppressed=True) so leaf sum == root.
    parents_with_children = set(children_map.keys())
    leaf_rows: list[dict[str, Any]] = []

    def _pay_per_emp(code: str) -> float:
        cur: str | None = code
        while cur is not None:
            nd = nodes.get(cur)
            if nd and nd["payann_usd"] > 0 and solved.get(cur, 0.0) > 0:
                return float(nd["payann_usd"]) / float(solved[cur])
            if state_avg_pay and cur in state_avg_pay and state_avg_pay[cur] > 0:
                return float(state_avg_pay[cur])
            cur = naics_parent(cur)
        return 55_000.0

    for nid, nd in nodes.items():
        if nid == "00":
            continue
        is_resid = bool(nd.get("is_residual", False))
        if not is_resid and nid in parents_with_children:
            continue

        emp_val = float(solved.get(nid, 0.0))
        if emp_val <= 1e-6 and nd["estab"] == 0:
            continue

        if is_resid:
            base_naics = str(nd["parent_naics"])
            if base_naics == "00":
                out_naics = "999999"
            else:
                out_naics = base_naics
            wages = float(nd["payann_usd"]) if nd["payann_usd"] > 0 else emp_val * _pay_per_emp(base_naics)
            was_sup = True
        else:
            out_naics = str(nd["naics"])
            if nd["payann_usd"] > 0:
                wages = float(nd["payann_usd"])
            else:
                wages = emp_val * _pay_per_emp(out_naics)
            was_sup = bool(nd["was_suppressed"])

        leaf_rows.append(
            {
                "fips": fips,
                "naics": out_naics,
                "naics2": naics_to_naics2(out_naics),
                "estab": int(nd["estab"]),
                "emp_lb": float(nd["lb"]),
                "emp_ub": float(nd["ub"]),
                "employment": emp_val,
                "wages_usd": max(0.0, wages),
                "source": "cbp_lp_unsuppressed",
                "was_suppressed": was_sup,
                "is_residual": is_resid,
            }
        )

    cells_df = pd.DataFrame(leaf_rows)
    if cells_df.empty:
        cells_df = pd.DataFrame(
            columns=[
                "fips",
                "naics",
                "naics2",
                "estab",
                "emp_lb",
                "emp_ub",
                "employment",
                "wages_usd",
                "source",
                "was_suppressed",
                "is_residual",
            ]
        )

    # Check strict bound satisfaction across ALL solved real nodes
    bounds_violations = 0
    for nid, nd in nodes.items():
        val = solved.get(nid, 0.0)
        if val < nd["lb"] - 1e-6 or val > nd["ub"] + 1e-6:
            bounds_violations += 1

    # Reconcile total wages to root '00' PAYANN if available
    root_emp = float(nodes["00"]["emp_raw"]) if "00" in nodes and nodes["00"]["emp_raw"] > 0 else float(cells_df["employment"].sum())
    root_wages = float(nodes["00"]["payann_usd"]) if "00" in nodes and nodes["00"]["payann_usd"] > 0 else float(cells_df["wages_usd"].sum())

    if not cells_df.empty and root_wages > 0:
        discl_mask = (~cells_df["was_suppressed"]) & (cells_df["wages_usd"] > 0)
        sup_mask = ~discl_mask
        discl_w = float(cells_df.loc[discl_mask, "wages_usd"].sum())
        sup_w = float(cells_df.loc[sup_mask, "wages_usd"].sum())
        rem_w = max(0.0, root_wages - discl_w)
        if sup_mask.any() and sup_w > 0 and rem_w > 0:
            cells_df.loc[sup_mask, "wages_usd"] *= rem_w / sup_w
        elif (not sup_mask.any() or rem_w == 0.0) and (discl_w + sup_w) > 0:
            cells_df["wages_usd"] *= root_wages / (discl_w + sup_w)

    discl_emp_before = float(cells_df.loc[~cells_df["was_suppressed"], "employment"].sum()) if not cells_df.empty else 0.0
    solved_emp_after = float(cells_df["employment"].sum()) if not cells_df.empty else 0.0
    solved_wages_after = float(cells_df["wages_usd"].sum()) if not cells_df.empty else 0.0

    n_total = len(cells_df)
    n_sup = int(cells_df["was_suppressed"].sum()) if not cells_df.empty else 0
    n_discl_cbp = n_total - n_sup

    diag = CountyUnsuppressDiagnostics(
        fips=fips,
        mode="cbp_lp",
        n_total_cells=n_total,
        n_disclosed_qcew=0,
        n_disclosed_cbp=n_discl_cbp,
        n_unsuppressed_lp=n_sup,
        suppression_share_before=float(1.0 - discl_emp_before / root_emp) if root_emp > 0 else 0.0,
        emp_reconciliation_pct=float(100.0 * solved_emp_after / root_emp) if root_emp > 0 else 100.0,
        wages_reconciliation_pct=float(100.0 * solved_wages_after / root_wages) if root_wages > 0 else 100.0,
        target_total_emp=root_emp,
        disclosed_leaf_emp_before=discl_emp_before,
        solved_leaf_emp_after=solved_emp_after,
        target_total_wages=root_wages,
        solved_leaf_wages_after=solved_wages_after,
        lp_status=lp_status,
        lp_slack_total=slack_total,
        bounds_violations=bounds_violations,
    )
    return UnsuppressResult(cells=cells_df, diagnostics=diag)


def _qcew_agglvl_set(is_state: bool) -> tuple[str, set[str], str]:
    """Return (total_agglvl, naics_hierarchy_agglvls, leaf_agglvl) for QCEW."""
    if is_state:
        return "51", {"51", "54", "55", "56", "57", "58"}, "58"
    return "71", {"71", "74", "75", "76", "77", "78"}, "78"


def _build_state_qcew_priors(
    state_qcew_df: pd.DataFrame | None,
) -> tuple[dict[str, float], dict[str, float]]:
    """Extract state-level average emp/estab and average annual pay by NAICS."""
    emp_per_estab: dict[str, float] = {}
    avg_pay: dict[str, float] = {}
    if state_qcew_df is None or state_qcew_df.empty:
        return emp_per_estab, avg_pay

    priv = state_qcew_df[
        (state_qcew_df["own_code"].astype(str) == "5")
        & (state_qcew_df["disclosure_code"].astype(str).str.strip() != "N")
    ]
    for _, r in priv.iterrows():
        code = str(r["industry_code"]).strip()
        if code == "10":
            code = "00"
        emp = float(r["annual_avg_emplvl"])
        estab = float(r["annual_avg_estabs"])
        pay = float(r["avg_annual_pay"])
        if emp > 0 and estab > 0:
            emp_per_estab[code] = emp / estab
        if pay > 0:
            avg_pay[code] = pay
    return emp_per_estab, avg_pay


def unsuppress_county_qcew_cbp(
    qcew_county_df: pd.DataFrame,
    cbp_county_df: pd.DataFrame | None,
    fips: str,
    state_qcew_df: pd.DataFrame | None = None,
) -> UnsuppressResult:
    """Fuse 2025 BLS QCEW with 2023 Census CBP EFSY LP unsuppression.

    - Disclosed 2025 QCEW private (`own_code=5`) and government (`own_code=1,2,3`)
      cells take precedence directly (`source='qcew_2025'`).
    - Suppressed 2025 QCEW private cells (`disclosure_code=='N'`) use LP-unsuppressed
      2023 CBP employment scaled by the county 2-digit QCEW/CBP growth ratio (or
      state QCEW avg establishment size when omitted by CBP) as targets inside a
      global HiGHS LP enforcing adding-up across the full QCEW NAICS hierarchy
      (6-digit -> 5-digit -> 4-digit -> 3-digit -> 2-digit -> private total).
    - Suppressed cell wages are estimated from finest disclosed county/state
      `avg_annual_pay` and hierarchically reconciled to disclosed QCEW parent wages.
    """
    is_state = fips.endswith("000")
    tot_agg, hier_aggs, leaf_agg = _qcew_agglvl_set(is_state)

    qdf = qcew_county_df.copy()
    qdf["own_code"] = qdf["own_code"].astype(str).str.strip()
    qdf["agglvl_code"] = qdf["agglvl_code"].astype(str).str.strip()
    qdf["industry_code"] = qdf["industry_code"].astype(str).str.strip()
    qdf["disclosure_code"] = qdf["disclosure_code"].fillna("").astype(str).str.strip()
    for col in ("annual_avg_estabs", "annual_avg_emplvl", "total_annual_wages", "avg_annual_pay"):
        qdf[col] = pd.to_numeric(qdf[col], errors="coerce").fillna(0.0)

    state_emp_per_estab, state_avg_pay = _build_state_qcew_priors(state_qcew_df)

    # Step 1: Run pure CBP EFSY LP on this county to get CBP employment & bounds
    cbp_nodes: dict[str, dict[str, Any]] = {}
    cbp_solved: dict[str, float] = {}
    if cbp_county_df is not None and not cbp_county_df.empty:
        cbp_nodes, cbp_children = _extract_cbp_county_nodes(cbp_county_df)
        cbp_solved, _, _ = solve_efsy_hierarchy_lp(cbp_nodes, cbp_children)

    # Step 2: Build private QCEW hierarchy (own_code == '5')
    priv_df = qdf[(qdf["own_code"] == "5") & (qdf["agglvl_code"].isin(hier_aggs))].copy()
    priv_df["naics"] = priv_df["industry_code"].replace({"10": "00"})

    # Compute 2-digit QCEW 2025 / CBP 2023 growth ratio for scaling CBP priors
    qcew_2d_emp: dict[str, float] = {}
    for _, r in priv_df.iterrows():
        if r["disclosure_code"] != "N" and r["annual_avg_emplvl"] > 0:
            code = str(r["naics"])
            if naics_level(code) in (0, 2):
                qcew_2d_emp[code] = float(r["annual_avg_emplvl"])

    cbp_root = cbp_solved.get("00", 0.0)
    qcew_root = qcew_2d_emp.get("00", 0.0)
    default_growth = float(np.clip(qcew_root / cbp_root, 0.6, 1.8)) if cbp_root > 0 and qcew_root > 0 else 1.04

    growth_by_naics2: dict[str, float] = {}
    for n2, q_emp in qcew_2d_emp.items():
        if n2 == "00":
            continue
        c_emp = cbp_solved.get(n2, 0.0)
        if c_emp > 0 and q_emp > 0:
            growth_by_naics2[n2] = float(np.clip(q_emp / c_emp, 0.5, 2.2))
        else:
            growth_by_naics2[n2] = default_growth

    # Collect disclosed county average pay by NAICS for wage imputation
    county_avg_pay: dict[str, float] = {}
    for _, r in priv_df.iterrows():
        if r["disclosure_code"] != "N" and r["annual_avg_emplvl"] > 0 and r["avg_annual_pay"] > 0:
            county_avg_pay[str(r["naics"])] = float(r["avg_annual_pay"])

    # Step 3: Build QCEW LP nodes
    q_nodes: dict[str, dict[str, Any]] = {}
    for _, r in priv_df.iterrows():
        code = str(r["naics"])
        estab = round(float(r["annual_avg_estabs"]))
        emp = float(r["annual_avg_emplvl"])
        wages = float(r["total_annual_wages"])
        disclosed = (r["disclosure_code"] != "N") and (emp > 0.0 or estab == 0)

        if disclosed:
            q_nodes[code] = {
                "naics": code,
                "level": naics_level(code),
                "estab": estab,
                "emp_raw": emp,
                "wages_raw": wages,
                "lb": emp,
                "ub": emp,
                "target": emp,
                "is_fixed": True,
                "was_suppressed": False,
                "has_cbp_prior": False,
            }
        else:
            n2 = naics_to_naics2(code)
            g = growth_by_naics2.get(n2, default_growth)
            has_cbp = code in cbp_solved and cbp_solved[code] > 0
            if has_cbp:
                cbp_est = cbp_solved[code] * g
                cbp_nd = cbp_nodes[code]
                # Use CBP size-class bounds scaled by growth, allowing modest
                # QCEW/CBP scope headroom (establishment definition differences).
                raw_lb = min(cbp_nd["size_lb"] * g * 0.7, cbp_est * 0.5) if cbp_nd["size_lb"] > 0 else 0.0
                raw_ub = max(cbp_nd["size_ub"] * g * 1.35, cbp_est * 1.5, max(estab, 1) * 50.0)
                target = max(cbp_est, 1.0)
            else:
                # State average establishment size fallback (climbing hierarchy)
                cur: str | None = code
                avg_sz = 12.0
                while cur is not None:
                    if cur in state_emp_per_estab:
                        avg_sz = state_emp_per_estab[cur]
                        break
                    cur = naics_parent(cur)
                target = max(float(estab) * avg_sz, 1.0) if estab > 0 else 0.0
                raw_lb = 0.0
                raw_ub = max(float(estab) * max(avg_sz * 8.0, 500.0), target * 4.0, 25.0) if estab > 0 else 0.0

            q_nodes[code] = {
                "naics": code,
                "level": naics_level(code),
                "estab": estab,
                "emp_raw": 0.0,
                "wages_raw": 0.0,
                "lb": max(0.0, raw_lb),
                "ub": max(max(0.0, raw_lb), raw_ub),
                "target": max(0.0, target),
                "is_fixed": False,
                "was_suppressed": True,
                "has_cbp_prior": has_cbp,
            }

    # Build parent -> children links across QCEW tree
    children_map: dict[str, list[str]] = {}
    for code in q_nodes:
        parent = naics_parent(code)
        if parent is not None and parent in q_nodes:
            children_map.setdefault(parent, []).append(code)

    # Tighten upper bounds & ensure lower-bound feasibility top-down against
    # disclosed parent residuals (so no suppressed child can exceed its parent
    # residual, and sum(sup_lb) never exceeds parent residual).
    for lvl in (0, 2, 3, 4, 5):
        for p_code, p_nd in q_nodes.items():
            if p_nd["level"] != lvl or p_code not in children_map:
                continue
            children = children_map[p_code]
            fixed_sum = sum(q_nodes[c]["emp_raw"] for c in children if q_nodes[c]["is_fixed"])
            sup_children = [c for c in children if not q_nodes[c]["is_fixed"]]
            if not sup_children:
                continue

            parent_cap = max(0.0, p_nd["ub"] - fixed_sum)
            for c in sup_children:
                q_nodes[c]["ub"] = min(q_nodes[c]["ub"], parent_cap)
                if q_nodes[c]["lb"] > q_nodes[c]["ub"]:
                    q_nodes[c]["lb"] = 0.0

            sup_lb_sum = sum(q_nodes[c]["lb"] for c in sup_children)
            if sup_lb_sum > parent_cap and sup_lb_sum > 0:
                scale = parent_cap / sup_lb_sum
                for c in sup_children:
                    q_nodes[c]["lb"] *= scale

            # Re-center target within [lb, ub]
            for c in sup_children:
                q_nodes[c]["target"] = float(
                    np.clip(q_nodes[c]["target"], q_nodes[c]["lb"], q_nodes[c]["ub"])
                )

    solved_priv, lp_status, slack_total = solve_efsy_hierarchy_lp(q_nodes, children_map)

    # Step 4: Hierarchical wage imputation & reconciliation for private QCEW nodes
    def _lookup_avg_pay(code: str) -> float:
        cur: str | None = code
        while cur is not None:
            if cur in county_avg_pay:
                return county_avg_pay[cur]
            cur = naics_parent(cur)
        cur = code
        while cur is not None:
            if cur in state_avg_pay:
                return state_avg_pay[cur]
            cur = naics_parent(cur)
        if code in cbp_nodes and cbp_nodes[code]["payann_usd"] > 0 and cbp_solved.get(code, 0.0) > 0:
            return cbp_nodes[code]["payann_usd"] / cbp_solved[code]
        return 60_000.0

    solved_wages: dict[str, float] = {}
    for code, nd in q_nodes.items():
        if nd["is_fixed"] and nd["wages_raw"] > 0:
            solved_wages[code] = float(nd["wages_raw"])
        else:
            solved_wages[code] = float(solved_priv.get(code, 0.0)) * _lookup_avg_pay(code)

    # Top-down wage raking: reconcile suppressed children wages to parent wages
    for lvl in (0, 2, 3, 4, 5):
        for p_code, p_nd in q_nodes.items():
            if p_nd["level"] != lvl or p_code not in children_map:
                continue
            p_wages = solved_wages.get(p_code, 0.0)
            if p_wages <= 0:
                continue
            children = children_map[p_code]
            fixed_w = sum(solved_wages[c] for c in children if q_nodes[c]["is_fixed"])
            sup_children = [c for c in children if not q_nodes[c]["is_fixed"]]
            if not sup_children:
                continue
            rem_w = max(0.0, p_wages - fixed_w)
            sup_w_sum = sum(solved_wages[c] for c in sup_children)
            if sup_w_sum > 0:
                factor = rem_w / sup_w_sum
                for c in sup_children:
                    solved_wages[c] *= factor
            else:
                sup_emp_sum = sum(solved_priv.get(c, 0.0) for c in sup_children)
                if sup_emp_sum > 0:
                    for c in sup_children:
                        solved_wages[c] = rem_w * (solved_priv.get(c, 0.0) / sup_emp_sum)

    # Collect private leaf cells (6-digit `agglvl == leaf_agg`, or finest leaf if no 6-digit child)
    parents_with_children = set(children_map.keys())
    leaf_rows: list[dict[str, Any]] = []
    for code, nd in q_nodes.items():
        if code == "00":
            continue
        if code in parents_with_children:
            continue
        emp_val = float(solved_priv.get(code, 0.0))
        if emp_val <= 1e-6 and nd["estab"] == 0:
            continue
        leaf_rows.append(
            {
                "fips": fips,
                "naics": code,
                "naics2": naics_to_naics2(code),
                "own_code": "5",
                "estab": int(nd["estab"]),
                "emp_lb": float(nd["lb"]),
                "emp_ub": float(nd["ub"]),
                "employment": emp_val,
                "wages_usd": max(0.0, float(solved_wages.get(code, 0.0))),
                "source": "qcew_2025" if not nd["was_suppressed"] else "cbp_lp_unsuppressed",
                "was_suppressed": bool(nd["was_suppressed"]),
            }
        )

    # Step 5: Extract Government QCEW cells (own_code 1=Federal, 2=State, 3=Local)
    gov_target_emp = 0.0
    gov_target_wages = 0.0
    for oc in ("1", "2", "3"):
        oc_df = qdf[qdf["own_code"] == oc]
        tot_r = oc_df[oc_df["agglvl_code"] == tot_agg]
        if tot_r.empty:
            continue
        oc_tot_emp = float(tot_r["annual_avg_emplvl"].iloc[0])
        oc_tot_wages = float(tot_r["total_annual_wages"].iloc[0])
        if oc_tot_emp <= 0:
            continue
        gov_target_emp += oc_tot_emp
        gov_target_wages += oc_tot_wages

        oc_6 = oc_df[oc_df["agglvl_code"] == leaf_agg]
        discl_6 = oc_6[(oc_6["disclosure_code"] != "N") & (oc_6["annual_avg_emplvl"] > 0)]
        sup_6 = oc_6[(oc_6["disclosure_code"] == "N") | (oc_6["annual_avg_emplvl"] <= 0)]

        discl_emp_sum = float(discl_6["annual_avg_emplvl"].sum())
        discl_wages_sum = float(discl_6["total_annual_wages"].sum())

        for _, r in discl_6.iterrows():
            code = str(r["industry_code"])
            emp_v = float(r["annual_avg_emplvl"])
            leaf_rows.append(
                {
                    "fips": fips,
                    "naics": code,
                    "naics2": naics_to_naics2(code),
                    "own_code": oc,
                    "estab": round(float(r["annual_avg_estabs"])),
                    "emp_lb": emp_v,
                    "emp_ub": emp_v,
                    "employment": emp_v,
                    "wages_usd": max(0.0, float(r["total_annual_wages"])),
                    "source": "qcew_2025",
                    "was_suppressed": False,
                }
            )

        rem_emp = max(0.0, oc_tot_emp - discl_emp_sum)
        rem_wages = max(0.0, oc_tot_wages - discl_wages_sum)
        if rem_emp > 0.5:
            sup_with_estab = sup_6[sup_6["annual_avg_estabs"] > 0]
            if not sup_with_estab.empty:
                est_sum = float(sup_with_estab["annual_avg_estabs"].sum())
                for _, r in sup_with_estab.iterrows():
                    share = float(r["annual_avg_estabs"]) / est_sum
                    code = str(r["industry_code"])
                    e_share = rem_emp * share
                    leaf_rows.append(
                        {
                            "fips": fips,
                            "naics": code,
                            "naics2": naics_to_naics2(code),
                            "own_code": oc,
                            "estab": round(float(r["annual_avg_estabs"])),
                            "emp_lb": 0.0,
                            "emp_ub": rem_emp,
                            "employment": e_share,
                            "wages_usd": max(0.0, rem_wages * share),
                            "source": "cbp_lp_unsuppressed",
                            "was_suppressed": True,
                        }
                    )
            else:
                # Fallback to generic gov NAICS code if no 6-digit suppressed row
                fallback_naics = {"1": "920001", "2": "920011", "3": "920012"}[oc]
                leaf_rows.append(
                    {
                        "fips": fips,
                        "naics": fallback_naics,
                        "naics2": "92",
                        "own_code": oc,
                        "estab": 1,
                        "emp_lb": 0.0,
                        "emp_ub": rem_emp,
                        "employment": rem_emp,
                        "wages_usd": max(0.0, rem_wages),
                        "source": "qcew_2025",
                        "was_suppressed": True,
                    }
                )

    cells_df = pd.DataFrame(leaf_rows)

    # Diagnostics (measured on total QCEW covered employment & wages)
    bounds_violations = 0
    for code, nd in q_nodes.items():
        val = solved_priv.get(code, 0.0)
        if val < nd["lb"] - 1e-6 or val > nd["ub"] + 1e-6:
            bounds_violations += 1

    priv_tot_emp = float(q_nodes["00"]["emp_raw"]) if "00" in q_nodes else 0.0
    priv_tot_wages = float(q_nodes["00"]["wages_raw"]) if "00" in q_nodes else 0.0
    target_total_emp = priv_tot_emp + gov_target_emp
    target_total_wages = priv_tot_wages + gov_target_wages

    discl_before = float(cells_df.loc[~cells_df["was_suppressed"], "employment"].sum()) if not cells_df.empty else 0.0
    solved_after = float(cells_df["employment"].sum()) if not cells_df.empty else 0.0
    wages_after = float(cells_df["wages_usd"].sum()) if not cells_df.empty else 0.0

    n_total = len(cells_df)
    n_discl_qcew = int((~cells_df["was_suppressed"]).sum()) if not cells_df.empty else 0
    n_unsup = n_total - n_discl_qcew

    diag = CountyUnsuppressDiagnostics(
        fips=fips,
        mode="qcew_2025_cbp_lp",
        n_total_cells=n_total,
        n_disclosed_qcew=n_discl_qcew,
        n_disclosed_cbp=sum(
            1 for nd in q_nodes.values() if nd["was_suppressed"] and nd.get("has_cbp_prior", False)
        ),
        n_unsuppressed_lp=n_unsup,
        suppression_share_before=float(1.0 - discl_before / target_total_emp) if target_total_emp > 0 else 0.0,
        emp_reconciliation_pct=float(100.0 * solved_after / target_total_emp) if target_total_emp > 0 else 100.0,
        wages_reconciliation_pct=float(100.0 * wages_after / target_total_wages) if target_total_wages > 0 else 100.0,
        target_total_emp=target_total_emp,
        disclosed_leaf_emp_before=discl_before,
        solved_leaf_emp_after=solved_after,
        target_total_wages=target_total_wages,
        solved_leaf_wages_after=wages_after,
        lp_status=lp_status,
        lp_slack_total=slack_total,
        bounds_violations=bounds_violations,
    )
    return UnsuppressResult(cells=cells_df, diagnostics=diag)
