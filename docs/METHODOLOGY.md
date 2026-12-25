# OpenSAM Methodology & Econometric Architecture

**OpenSAM** (`v0.2.0`) is a clean-room, open-source US regional Input-Output (I-O) and Social Accounting Matrix (SAM) engine built exclusively from public federal statistical accounts. Every matrix, trade coefficient, commuting retention rate, margin share, tax parameter, and emission factor traces to a primary US government release or peer-reviewed regional science estimator — with zero proprietary data, zero black-box adjustments, and reproducible build artifacts.

---

## 1. Clean-Room Public Federal Architecture & 2025 National I-O Core

### Primary Federal Data Stack

| Account Layer | Primary Agency & Release | Coverage & Role |
|---|---|---|
| National Production Technology | BEA 2017 Benchmark Make, Use & Import Matrices (After Redefinitions, Producers' Prices) | 402 detail industries × commodities (`IOMake`, `IOUse`, `ImportMatrices`) |
| 2025 Macroeconomic Update | BEA 2017 & 2025 Annual Summary Make, Use & Import Tables (After Redefinitions) | 71 summary industries used for RAS biproportional updating to 2025 USD |
| National & County Labor | BLS QCEW 2025 Annual Averages (`US000` + county files, 2022 NAICS) | Wage-and-salary employment, total annual wages, average pay |
| County Industry Size Structure | US Census Bureau CBP 2023 (`EMPSZES` establishment size classes) | Exact establishment-count `[lb, ub]` bounds for LP unsuppression |
| County Macro Control Totals | BEA Regional Accounts `CAGDP2` (2025), `CAINC5N` (2025), `CAEMP25N` (2022) | County GDP by sector, place-of-work earnings, supplements, social insurance, proprietor ratios |
| Commuting & Wage Leakage | US Census LEHD LODES8 2024 Origin-Destination (`od_main` + `od_aux`, `JT00`) | Inter-county live-vs-work flows (35,228 NC OD pairs) & wage retention rates |
| Household Income Distribution | US Census ACS 5-Year 2024 | 9 household income brackets (`<$15k` to `$200k+`) for bracket-specific SAM closure |
| Geography & Impedance | US Census 2024 National Counties Gazetteer | 3,222 US county centroids & land area (`sq mi`) for Haversine/internal distances |
| Fiscal & Carbon Satellites | BEA NIPA Tables 1.10/2.1/3.2/3.5/3.6, IRS SOI, Tax Foundation 2025, Census State & Local Finances, US EPA Supply Chain GHG Factors v1.3.0 | 50-state + DC fiscal model & Scope 1 vs. Scope 2/3 USEEIO carbon footprint |

### Industry-Technology Derivation & 2025 Biproportional RAS Updating

From the BEA Make matrix $\mathbf{V}$ (industries × commodities), total Use matrix $\mathbf{U}$, and Import matrix $\mathbf{M}$ (all After Redefinitions in producers' prices), domestic intermediate use is $\mathbf{U}^{\text{dom}} = \max(\mathbf{U} - \mathbf{M}, \mathbf{0})$. Under the BEA industry-technology assumption:

$$\mathbf{B}^{\text{dom}} = \mathbf{U}^{\text{dom}}\,\widehat{\mathbf{x}}^{-1}, \qquad \mathbf{D} = \mathbf{V}\,\widehat{\mathbf{q}}^{-1}, \qquad \mathbf{A}^{\text{dom}} = \mathbf{D}\,\mathbf{B}^{\text{dom}}$$

where $\mathbf{x}$ is industry gross output, $\mathbf{q}$ is commodity output, and $\mathbf{L}^{\text{dom}} = (\mathbf{I} - \mathbf{A}^{\text{dom}})^{-1}$ is the 402 × 402 domestic Leontief inverse.

Because BEA releases 402-sector detail benchmarks every five years (2017) alongside 71-sector Annual Summary tables through 2025, OpenSAM updates the 402-sector 2017 benchmark to 2025 via constrained biproportional **RAS** balancing:
1. Each detail industry $j$ belonging to summary group $s(j)$ is scaled by the 2025/2017 summary ratios for gross output, value added, employee compensation, Taxes on Production and Imports (`TOPI`), Gross Operating Surplus (`GOS`), and Personal Consumption Expenditures (`PCE`).
2. Intermediate domestic transactions $\mathbf{U}^{\text{dom}}_{2017}$ are iteratively row- and column-balanced (RAS) until row totals match 2025 domestic intermediate supply and column totals match $x_j^{2025} - \text{VA}_j^{2025} - \text{Imp}_j^{2025}$.
3. National 2025 employment maps 2025 BLS QCEW (`US000`, 155,732,363 covered jobs) via an explicit 2017-to-2022 NAICS concordance; four UI-exempt or dissolved BEA industries (`454000` Nonstore retailers, `482000` Rail transportation, `813100` Religious organizations, `S00500` Federal defense) are transparently imputed from BEA 2025 compensation divided by QCEW reference average annual pay × BEA compensation-to-wage ratio (`1.2413` private, `1.2770` federal), yielding 159,942,921 mapped 402-sector jobs. Two zero-employment accounting constructs (`4200ID` customs duties, `531HSO` owner-occupied housing) retain zero direct employment.

**Verified 2025 National Core Reconciliation (`data/processed/national_io_meta.json`):**
- Total US 2025 Gross Output: **$52,797,062M** vs. BEA Summary table $52,797,059M (relative error $5.68 \times 10^{-8}$)
- Total US 2025 Value Added (GDP): **$30,861,294M** vs. BEA Summary table $30,861,294M (relative error $0.0$)
- RAS convergence: **56 iterations**, max marginal error $9.08 \times 10^{-7}\text{M}$
- Spectral radius $\rho(\mathbf{A}^{\text{dom}}_{2025}) = 0.464092 < 1$ (Hawkins-Simon stability verified); Leontief identity max residual $4.77 \times 10^{-15}$
- National Type I output multipliers: min `1.0000`, median `1.7267`, max `3.3290`.

---

## 2. EFSY-Style HiGHS Linear Programming Unsuppression & County Reconciliation

Federal county industry files (BLS QCEW and Census CBP) suppress employment and payroll in cells where disclosure could identify individual firms — reaching 39.3% of leaf employment in Durham County (`37063`) and 49.2% in Franklin County (`37069`). Naive zero-filling severely distorts regional location quotients and multipliers.

OpenSAM implements an **Eckert-Fort-Schott-Yang (EFSY, 2020)** hierarchical Linear Programming (LP) unsuppression solver (`src/opensam/engine/unsuppress.py`) powered by SciPy's **HiGHS** simplex/interior-point engine:

1. **Exact `EMPSZES` Size-Class Bounds:** Census CBP reports exact establishment counts across non-suppressed employment size brackets (`210`: 1–4, `220`: 5–9, `230`: 10–19, `241`: 20–49, `242`: 50–99, `251`: 100–249, `252`: 250–499, `254`: 500–999, plus `260`: 1,000+ and sub-brackets `262`: 1,000–1,499, `263`: 1,500–2,499, `271`: 2,500–4,999, `273`: 5,000–15,000). OpenSAM explicitly deducts reported `262..273` establishments from `260` to prevent double-counting, yielding tight per-cell bounds $[L_k, U_k]$.
2. **Global NAICS Tree Adding-Up LP:** For every county, suppressed leaf cells $e_k \in [L_k, U_k]$ are solved simultaneously across the full NAICS hierarchy (`6-digit → 5-digit → 4-digit → 3-digit → 2-digit → county total`) minimizing $L_1$ deviation from size-class midpoint priors plus heavily penalized nonnegative slack variables $(s_p^+, s_p^-)$ that guarantee feasibility under Census noise infusion:

$$\min_{\mathbf{e},\,\mathbf{d},\,\mathbf{s}^\pm} \sum_{k \in \mathcal{S}} w_k\, d_k + M \sum_{p \in \mathcal{P}} \bigl(s_p^+ + s_p^-\bigr)$$

subject to $L_k \le e_k \le U_k$, $|e_k - \hat{e}_k^{\text{prior}}| \le d_k$, and $\sum_{k \in \text{children}(p)} e_k + s_p^+ - s_p^- = E_p^{\text{obs}}$ for every disclosed parent node $p$.

3. **2025 QCEW Fusion & BEA Macro Control Reconciliation:**
   - For QCEW-fused counties (9 NC counties + statewide `37000`), disclosed 2025 BLS QCEW private (`own_code=5`) and government (`own_code=1,2,3`) cells are locked directly; suppressed cells inherit 2023 CBP LP priors scaled by county 2-digit QCEW growth and re-solved via HiGHS.
   - All 100 NC counties reconcile solved wage-and-salary employment and wages to **BEA `CAINC5N` 2025** place-of-work earnings (incorporating county-specific proprietor employment multipliers from `CAEMP25N` and employer supplements) and **BEA `CAGDP2` 2025** industry GDP controls.

**Verified North Carolina Audit Benchmark (`data/processed/county_unsuppress_report_nc.json`):**
- Coverage: **100 NC counties** (24,435 county-industry rows, 2,020 sector-GDP control rows, **0 bounds violations** across the entire state).
- Mean QCEW employment reconciliation: **99.991%**; mean CBP LP employment reconciliation: **100.001%**.
- Spotlight examples:
  - **Wake County (`37183`):** 2025 GDP $139.77B; raw suppression `6.01%` → post-LP reconciliation `100.000%` (309 cells unsuppressed, `lp_status=optimal`, 0 bounds violations); BEA labor income reconciliation `100.0%`.
  - **Durham County (`37063`):** 2025 GDP $55.86B; raw suppression `39.34%` → post-LP reconciliation `100.002%` (348 cells unsuppressed, `lp_status=optimal`, 0 bounds violations).
  - **Mecklenburg County (`37119`):** 2025 GDP $204.37B; raw suppression `7.15%` → post-LP reconciliation `100.000%` (336 cells unsuppressed).

---

## 3. Regional Purchase Coefficients (RPC): Doubly-Constrained Gravity vs. Location Quotients

Regionalizing the national domestic technology matrix $\mathbf{A}^{\text{dom}}$ requires estimating the **Regional Purchase Coefficient** $\text{RPC}_i^r \in [0, 1]$ — the fraction of regional demand for commodity $i$ supplied by producers inside region $r$:

$$a_{ij}^{rr} = \text{RPC}_i^r \cdot a_{ij}^{\text{dom}}$$

OpenSAM supports four transparent estimators side by side so analysts can audit cross-hauling sensitivity on every run:

### 3.1 Doubly-Constrained Furness / Sinkhorn Gravity Model (`gravity`, Default)
Following Lindall, Olson, & Alward (2006), Gervais & Jensen (2019), and Hillberry & Hummels (2008), OpenSAM builds an $(R + 1) \times (R + 1)$ trade system over county nodes plus a Rest-of-US (RoUS) external node (`src/opensam/engine/gravity_rpc.py`):
- **Distance Impedance:** For $r \neq s$, $d_{rs} = 1.20 \times d^{\text{Haversine}}_{rs}$ (road circuity factor `1.20`, Census 2024 Gazetteer centroids). For intra-county trade, the uniform-disk internal radius $d_{rr} = \max\!\left(3.0\text{ km},\;\tfrac{2}{3}\sqrt{\text{Area}_r/\pi}\right)$ prevents artificial self-trade singularities.
- **Sector-Calibrated Friction ($\beta_i$):** Three empirical tradability tiers:
  - High-friction local non-tradables ($\beta_i \in [1.80, 2.60]$): housing (`531HSO`/`531HST` = `2.60`), utilities, construction, retail, dining, local services.
  - Moderate-friction regional/traded services ($\beta_i \in [1.00, 1.50]$): software, finance, professional/technical services, wholesale, hospitals.
  - Low-friction nationally traded goods ($\beta_i \in [0.55, 0.95]$): agriculture, mining, manufacturing (with elevated decay for bulky/perishable goods).
- **Sinkhorn-Knopp / Furness Balancing:** Commodity trade flows $T_{rs}^i = A_r^i B_s^i S_r^i D_s^i\, d_{rs}^{-\beta_i}$ are balanced iteratively until row sums match regional commodity supply $S_r^i$ and column sums match regional commodity demand $D_s^i$. The resulting intra-regional diagonal share defines the cross-hauling-aware gravity RPC:

$$\text{RPC}_i^r = \frac{T_{rr}^i}{D_r^i}$$

Even when a county is a net exporter ($S_r^i > D_r^i$), gravity permits simultaneous imports and exports (cross-hauling), avoiding the upward multiplier bias of classical location quotients.

### 3.2 Location Quotient Benchmarks (`flq`, `aflq`, `slq`)
- **Simple Location Quotient (`slq`):** $\text{SLQ}_i^r = (e_i^r / e^r) / (e_i^{\text{US}} / e^{\text{US}})$ (using output shares for zero-employment BEA constructs `531HSO` and `4200ID`), with $\text{RPC}_i^r = \min(1, \text{SLQ}_i^r)$. Assumes zero cross-hauling — an empirical upper bound that systematically overstates regional multipliers.
- **Supply-Constrained Flegg LQ (`flq`):** Applies Flegg, Webber, & Elliott's (1995) regional size penalty $\lambda^* = \left[\log_2\!\left(1 + \min(1,\, e^r / e^{\text{US}})\right)\right]^\delta$ (default $\delta = 0.25$, user-configurable in `(0, 1)`) at the commodity-row level together with the physical supply-demand pool cap $S_i^r / D_i^r$:
  $$\text{RPC}_i^{\text{FLQ}} = \min\!\left(1,\; \lambda^* \cdot \text{SLQ}_i^r,\; \frac{S_i^r}{D_i^r}\right)$$
  Using a commodity-row RPC vector guarantees exact consistency between intermediate purchases $\mathbf{A}^{rr} = \widehat{\mathbf{RPC}}^r \mathbf{A}^{\text{dom}}$ and regionalized household consumption $\mathbf{c}_{\text{reg}} = \widehat{\mathbf{RPC}}^r \mathbf{pce}$.
- **Supply-Constrained Augmented FLQ (`aflq`):** Incorporates Flegg & Webber's (2000) specialization factor $\log_2(1 + \text{SLQ}_i^r)$ for locally specialized commodities ($\text{SLQ}_i^r > 1$), capped by $\min(1, S_i^r / D_i^r)$.
- **Classical 2D Cell-Specific FLQ / AFLQ Matrix (`compute_flq_matrix`):** For researchers conducting cell-level cross-industry sensitivity checks, `opensam.engine.regionalize.compute_flq_matrix` additionally implements the exact 2D Flegg & Webber (1997, 2000) matrix $\text{FLQ}_{ij}^r = \min(1, \text{CILQ}_{ij}^r \lambda^*)$ for $i \neq j$, $\min(1, \text{SLQ}_i^r \lambda^*)$ on the diagonal, and column specialization $\log_2(1 + \text{SLQ}_j^r)$ for $\text{SLQ}_j^r > 1$ when `augmented=True`.

---

## 4. 9-Bracket Social Accounting Matrix (SAM) Closure & LODES8 Commuting Retention

Standard Type II I-O models close households using a single representative consumer and assume 100% of workplace wages are spent inside the county where work occurs. In metropolitan labor sheds such as North Carolina's Research Triangle, that assumption fails sharply: per **Census LEHD LODES8 2024**, only **50.5%** of Wake County workplace wages and **27.1%** of Durham County workplace wages go to residents living inside the same county.

OpenSAM constructs a **Social Accounting Matrix (SAM)** household closure with three explicit leakage stages:
1. **Payroll & Social Insurance Deduction:** Gross labor income $\mathbf{w}$ is netted of county-specific employer and employee social insurance contributions using BEA `CAINC5N` `effective_social_ins_rate` (e.g., `11.39%` in Wake, `11.36%` in Durham, `11.68%` NC statewide).
2. **LODES8 Live-vs-Work Commuting Retention ($\rho_r$):** Net earnings are multiplied by the empirical residence retention rate $\rho_r = \sum_{k \in r} W_{rk} / \sum_{\forall k} W_{rk}$ computed directly from 2024 LODES8 origin-destination commuter flows (weighted across low/mid/high wage bands). Wages earned by in-commuters leak out of a single-region model — or enter neighboring counties explicitly when MRIO mode is active.
3. **ACS5 2024 9-Bracket Household Income Distribution:** Retained disposable household income is distributed across the 9 Census ACS 5-Year 2024 income brackets (`<$15k`, `$15k–30k`, `$30k–40k`, `$40k–50k`, `$50k–75k`, `$75k–100k`, `$100k–150k`, `$150k–200k`, `$200k+`), each assigned bracket-specific effective personal tax rates and marginal propensities to consume (MPC — declining monotonically with income per BLS Consumer Expenditure Survey profiles). Resulting consumption demand is allocated across the 402 commodities via domestic PCE shares and regionalized by $\text{RPC}_i^r$.

The closed Type SAM block matrix $\mathbf{A}_{\text{SAM}} = \begin{bmatrix}\mathbf{A}^{rr} & \mathbf{C}_H \\ \mathbf{V}_H & \mathbf{0}\end{bmatrix}$ is verified for Hawkins-Simon stability ($\rho(\mathbf{A}_{\text{SAM}}) < 1$ via aperiodic shifted power iteration on $\alpha\mathbf{I} + \mathbf{A}_{\text{SAM}}$ with exact eigenvalue fallback) and inverted directly as $\mathbf{M}_{\text{SAM}} = (\mathbf{I} - \mathbf{A}_{\text{SAM}})^{-1}$. Because all 9 brackets share the regionalized PCE commodity vector $\mathbf{c}_{\text{reg}} = \widehat{\mathbf{RPC}}^r\mathbf{pce}$, the $(n+9)\times(n+9)$ inverse is algebraically identical to the exact Miyazawa (1976) / Sherman-Morrison partitioned solve:

$$\mathbf{x}_{\text{total}}^{\text{SAM}} = \mathbf{L}_I\mathbf{y} + \frac{\mathbf{p}^\top (\mathbf{L}_I\mathbf{y})}{1 - \mathbf{p}^\top (\mathbf{L}_I\mathbf{c}_{\text{reg}})}\,(\mathbf{L}_I\mathbf{c}_{\text{reg}}), \qquad \sum_{b=1}^{9} h_b = \tau_{\text{comm}}\,(\mathbf{v}^\top \mathbf{x}_{\text{total}}^{\text{SAM}})$$

yielding exact non-negative decomposition:
- **Direct effect:** $\Delta \mathbf{x}_{\text{direct}} = \mathbf{y}$
- **Indirect effect (Type I supply chain):** $\Delta \mathbf{x}_{\text{indirect}} = \bigl((\mathbf{I} - \mathbf{A}^{rr})^{-1} - \mathbf{I}\bigr)\,\mathbf{y}$
- **Induced effect (Type SAM household loop):** $\Delta \mathbf{x}_{\text{induced}} = \Delta \mathbf{x}_{\text{total}}^{\text{SAM}} - \Delta \mathbf{x}_{\text{direct}} - \Delta \mathbf{x}_{\text{indirect}}$.

---

## 5. Multi-Regional Input-Output (MRIO) Coupled Trade & Commuting Solver

When `include_mrio=True` and target counties $s \in \mathcal{R}$ are specified alongside origin region $r$, OpenSAM couples two inter-county transmission channels into a multi-region block system:

1. **Inter-County Supply-Chain Trade Blocks ($\mathbf{A}^{sr}$):** Derived directly from off-diagonal Sinkhorn gravity trade shares $t_{sr}^i = T_{sr}^i / D_r^i$ so that intermediate purchases made by industries in origin $r$ from suppliers in neighboring county $s$ trigger indirect production inside $s$ (and feedback loops back to $r$):

$$\mathbf{A}^{sr} = \widehat{\mathbf{t}}^{sr}\,\mathbf{A}^{\text{dom}}$$

2. **LODES8 Inter-County Commuter Wage Transmission ($\mathbf{C}^{sr}$):** Uses the exact 2024 LODES8 origin-destination share of workers employed in $r$ who reside in $s$. Their net disposable wages enter county $s$'s 9-bracket household spending vector, stimulating induced retail, housing, healthcare, and dining output in county $s$.

Solving the coupled block system yields county-by-county `CountySpillover` totals explicitly decomposed into `via_supply_chain_output` and `via_commuting_output`, allowing policymakers to separate B2B vendor linkages from residential commuter spending.

---

## 6. Structural Path Analysis (SPA) & Monte Carlo Uncertainty Quantification

### Defourny-Thorbecke Structural Path Analysis
To open the Leontief "black box," OpenSAM extracts exact elementary supply-chain paths from $\mathbf{L} = (\mathbf{I} - \mathbf{A}^{rr})^{-1}$ following Defourny & Thorbecke (1984). For each elementary path $p = (j, \dots, i)$ across Tier 1 ($j \to i$), Tier 2 ($j \to k \to i$), and Tier 3 ($j \to k \to m \to i$), direct path transmission $I_{(j \to i)}^D$ is scaled by the exact Jacobi complementary minor path multiplier:

$$M_p = \frac{\det\bigl((\mathbf{I} - \mathbf{A}^{rr})_{\bar{p}}\bigr)}{\det(\mathbf{I} - \mathbf{A}^{rr})} = \det\bigl(\mathbf{L}[p, p]\bigr) \ge 1$$

where $M_p \ge 1$ holds unconditionally by the Koteljanskii–Fischer inequality for nonsingular M-matrices. Paths are ranked by dollar output transmitted (`output_usd`) and reported with their exact percentage share of total indirect output (`share_of_indirect_pct`).

### Monte Carlo Uncertainty Quantification
Point-estimate regional multipliers hide structural estimation variance. When `include_uncertainty=True` (`mc_draws` $\in [20, 500]$), OpenSAM draws correlated perturbations across:
- Commodity gravity distance-decay parameters $\beta_i$ (reflecting empirical trade-cost dispersion),
- County-sector employment / RPC uncertainty weighted by pre-LP suppression share, and
- Household disposable MPC parameters.

Each draw re-solves the regional SAM system via the exact Miyazawa / Sherman-Morrison 2-column solve (preserving multi-sector unmargined vectors when `price_basis="purchaser"`), producing empirical 5th, 50th, and 95th percentile (`P05`, `P50`, `P95`) 90% confidence intervals for the Type SAM output multiplier, total output, and total employment.

---

## 7. 50-State Fiscal Impact & US EPA USEEIO v1.3.0 Carbon Satellite

### 50-State + DC Fiscal Revenue Engine (`src/opensam/engine/fiscal.py`)
Tax revenues are computed across all 50 states + DC from total output, labor income, Gross Operating Surplus (GOS), BEA `V00200` Taxes on Production and Imports (`TOPI`), and induced household spending without double-counting sales taxes:
- **Federal:** Personal income tax (`11.8%` BEA NIPA Table 2.1 / IRS SOI baseline, adjusted by county-to-US median income ratio with CBO progressivity elasticity `0.35`), payroll/FICA (`92%` federal share of BEA `CAINC5N` county `effective_social_ins_rate` per NIPA Table 3.6), and corporate/excise (`2.1%` effective corporate rate on GOS + `12.0%` federal share of BEA `TOPI`).
- **State:** Enacted 2025 statutory and Census-calibrated effective state individual income tax, state general sales tax applied to taxable household PCE (`taxable_pce_share`), state corporate tax on GOS, state selective excises/other TOPI, and `8%` state share of social insurance (UI/WC).
- **Local:** Population-weighted average local option sales tax (Tax Foundation *Facts & Figures 2025*), local property and business TOPI share (Census Annual Survey of State & Local Government Finances), plus local wage taxes where applicable.
- **Exact Accounting Identities:** `grand_total == federal_total + state_total + local_total` verified to machine precision.

### US EPA USEEIO v1.3.0 Carbon Satellite (`src/opensam/engine/environment.py`)
OpenSAM maps official **US EPA Supply Chain Greenhouse Gas Emission Factors v1.3.0** (`USD2022`, producer-price without margins, mapped via `Reference USEEIO Code` across >96% of BEA 402 industries, with explicit functional proxies for non-NAICS government codes) to 2025 USD using the BEA NIPA Table 1.1.9 GDP implicit price deflator ratio (`1.085`, 2025 vs. 2022).

To guarantee **zero double-counting** between direct Scope 1 and upstream Scope 2/3 emissions:
1. EPA's cradle-to-gate multiplier vector $\mathbf{m}$ satisfies $\mathbf{m}^\top = \mathbf{b}^\top (\mathbf{I} - \mathbf{A})^{-1}$.
2. Inverting against OpenSAM's domestic technology matrix recovers direct Scope 1 emission intensity: $\mathbf{b} = \operatorname{clip}\!\bigl((\mathbf{I} - \mathbf{A}^{\text{dom}})^\top \mathbf{m},\,\mathbf{0},\,\mathbf{m}\bigr)$.
3. For any shock $(\mathbf{x}_{\text{direct}}, \mathbf{x}_{\text{indirect}}, \mathbf{x}_{\text{induced}})$:
   - **Scope 1 Direct:** $\text{CO}_2\text{e}_{\text{direct}} = (\mathbf{b}\cdot \mathbf{x}_{\text{direct}})/1000$
   - **Scope 2/3 Upstream Supply Chain & Induced:** $\text{CO}_2\text{e}_{\text{upstream}} = \bigl((\mathbf{m}-\mathbf{b})\cdot \mathbf{x}_{\text{direct}} + \mathbf{b}\cdot \mathbf{x}_{\text{induced}}\bigr)/1000$
   - **Total Footprint:** $\text{CO}_2\text{e}_{\text{total}} = \text{CO}_2\text{e}_{\text{direct}} + \text{CO}_2\text{e}_{\text{upstream}}$ (metric tons $\text{CO}_2\text{e}$).

---

## 8. v0.2.0 Extensions: BEA Margining, HEM Contribution, Lifecycle NPV & CGE-Lite

### 8.1 BEA 2017 Purchaser-to-Producer Price Margining (`src/opensam/engine/margins.py`)
When expenditures are observed in retail/delivered purchasers' prices (`price_basis="purchaser"`), OpenSAM unmargins each tangible commodity $i$ directly from BEA's 2017 Benchmark Detail Use Tables (`PUR_Detail` vs `PRO_Detail`) across final-demand channels (`F01000` PCE, `F02E00` Private Equipment, and other final demand):

$$s_i^{\text{prod}} = \frac{\text{PRO}_{i,c}}{\text{PUR}_{i,c}}, \qquad s_i^{\text{margin}} = 1 - s_i^{\text{prod}}$$

Total trade and transport margin $s_i^{\text{margin}}$ is allocated proportionally to BEA's exact channel margin pools ($\text{PRO}_{m,c} - \text{PUR}_{m,c}$) across matched BEA wholesale (`42*`), retail (`44*`/`45*`/`4B*`), and five freight modes (`481000` Air, `482000` Rail, `483000` Water, `484000` Truck, `486000` Pipeline), guaranteeing exact dollar conservation $\sum_\ell x_\ell = X_{\text{purchaser}}$. Pure services, utilities, construction, and the 24 margin-provider sectors remain unmargined ($s^{\text{prod}} = 1$).

### 8.2 Hypothetical Extraction Method (HEM) Industry Contribution (`src/opensam/engine/contribution.py`)
To measure an existing industry or multi-sector cluster $S$'s regional economic footprint without own-sector or within-cluster double-counting (Dietzenbacher & van der Linden 1997; Miller & Lahr 2001; Watson et al. 2015), OpenSAM partitions the $411 \times 411$ closed SAM into $S$ and $U = R \cup H$, zeros rows $S$ to form $\widetilde{\mathbf{A}}_{\text{SAM}}$, and solves:

$$\mathbf{z}_S = \mathbf{x}_S, \qquad \mathbf{z}_U = (\mathbf{I}_U - \mathbf{A}_{UU})^{-1}\mathbf{A}_{US}\mathbf{x}_S \ge \mathbf{0}$$

By the Schur-complement identity, this equals $\mathbf{M}_{\text{SAM}}[\mathbf{M}_{SS}^{-1}\mathbf{x}_S;\,\mathbf{0}_U]$ for any single-sector or multi-sector extraction set $S$, guaranteeing $\mathbf{z}_S = \mathbf{x}_S$ identically and non-negative backward/induced linkages alongside the exact downstream Ghosh forward extraction linkage $\text{FL}_S = \mathbf{d}_{SR}^\top(\mathbf{I}_R - \mathbf{B}_{RR})^{-1}\mathbf{1}_R$ (where $\mathbf{d}_{SR}^\top = \mathbf{x}_S^\top\mathbf{B}_{SR}$ and $(\mathbf{I}_R - \mathbf{B}_{RR})\mathbf{g}_R = \mathbf{1}_R$).

### 8.3 CGE-Lite Crowding-Out & Multi-Year Lifecycle NPV (`src/opensam/engine/dynamic.py`)
To bound static fixed-price multipliers in tight regional labor markets (Bartik 2012; Partridge & Rickman 2010), `apply_supply_constraint` computes a closed-form employment displacement factor $\phi \in [0, 0.65]$ from logistic tightness relative to NAIRU ($u \in [0.005, 0.35]$ vs $u^* = 0.042$; for reference, the BLS US seasonally adjusted unemployment rate `U-3` stood at `4.0%` in November 2026, released `2026-12-04`, [BLS `LNS14000000`](https://api.bls.gov/publicAPI/v1/timeseries/data/LNS14000000) / [FRED UNRATE](https://fred.stlouisfed.org/series/UNRATE), alongside Q3 2026 revised nonfarm productivity `+4.9%` SAAR, [BLS `PRS85006092`](https://api.bls.gov/publicAPI/v1/timeseries/data/PRS85006092); checked `2026-12-25`), shock absorption against the regional unemployed pool $U_0 = E_0 \cdot u / (1 - u)$, wage elasticity $\sigma$, and capital utilization, with real output dampening $0.88\,\phi$. Multi-year capital projects (`run_lifecycle_scenario`) evaluate annual CapEx/OpEx vector superpositions across horizon $t = 1 \dots N$, separating temporary construction job-years from steady-state permanent jobs and discounting annual flows at $\delta_t = (1 + r)^{-t}$ (default `3.5%` real; user-configurable to OMB Circular A-4's November 2023 `2.0%` real rate or `3%/7%` sensitivity bounds). The built-in AI data center presets (`ai_datacenter_capex`, `ai_datacenter_10yr`) align with the BEA Q3 2026 Third Estimate (`2026-12-23`: real US GDP `+4.3%` SAAR, [BEA 26-56](https://www.bea.gov/news/2026/gdp-third-estimate-industries-corporate-profits-state-gdp-and-state-personal-income-3rd); real Information Processing Equipment & Software CapEx `+22.57%` YoY and `$2,749.24B` / `8.31%` of nominal GDP including R&D, [BEA NIPA `NipaDataQ.txt`](https://apps.bea.gov/national/Release/TXT/NipaDataQ.txt); checked `2026-12-25`).

---

## 9. Model Risk Governance & Validation (Federal Reserve SR 26-2 Alignment)

OpenSAM is architected for institutional policy, municipal finance, and research auditability consistent with US interagency supervisory model risk management principles (**[Federal Reserve SR 26-2: Revised Guidance on Model Risk Management](https://www.federalreserve.gov/supervisionreg/srletters/SR2602.htm)**, issued `2026-04-17`, superseding SR 11-7 and SR 21-8; checked `2026-12-25`; deterministic quantitative economic models fall squarely inside SR 26-2 scope):

1. **Conceptual Soundness & Glass-Box Equations:** Every structural identity (industry-technology $\mathbf{A}^{\text{dom}} = \mathbf{D}\mathbf{B}^{\text{dom}}$, EFSY HiGHS LP bounds, Sinkhorn doubly-constrained gravity, Miyazawa/closed-SAM closure, HEM Schur complement, Ghosh forward extraction, and Defourny–Thorbecke SPA) is documented and open to line-by-line inspection with zero proprietary adjustments.
2. **Independent Algebraic & Federal Reconciliation Verification:**
   - **Offline Quantitative Invariant Suite (`tests/test_quantitative_invariants.py`, `tests/test_core_unit.py`):** Verifies matrix stability, Miyazawa closed-SAM exactness, multi-sector HEM Schur equivalence, Ghosh forward directionality, shifted spectral-radius convergence on periodic/nilpotent graphs, gravity cross-hauling conservation, MRIO decoupled-limit equivalence, margin conservation, and finite-input guards unconditionally on every checkout (`bash scripts/verify.sh`).
   - **3-Gate Federal Reconciliation Suite (`opensam validate` -> `VALIDATION_REPORT.md`):** Independently audits 16 quantitative checks spanning national I-O identities (Gate 1), county EFSY LP bounds & BEA `CAGDP2`/`CAINC5N` reconciliation (Gate 2), and multiplier bounds, regional scale monotonicity, cross-hauling realism, MRIO conservation, and fiscal/carbon identities (Gate 3).
3. **Sensitivity & Uncertainty Quantification:** Every shock reports all four RPC estimators (`gravity`, `flq`, `aflq`, `slq`) side by side, supports suppression-calibrated Monte Carlo 90% confidence intervals, and offers CGE-Lite supply-constrained bounds for tight labor markets.
4. **Provenance & Transparent Limitation Disclosure:** Every result object embeds primary federal dataset vintages (`data_vintages`) alongside explicit disclosure of fixed-price, 2017-detail RAS, and parameter-calibration boundaries below.

---

## 10. Known Limitations & Honest Comparison vs. IMPLAN, BEA RIMS II & EPA `stateior`

### Modeling Assumptions & Known Limitations
1. **Fixed Leontief Production & Stylized CGE-Lite:** Base I-O/SAM multipliers assume fixed input proportions and constant relative prices. Enabling `crowding_out=True` adds a stylized closed-form Bartik (2012) / Partridge–Rickman (2010) labor-market and capacity-utilization displacement adjustment rather than a full multi-market price-clearing dynamic CGE model.
2. **2017 Benchmark Technology Updated via 71-Sector RAS:** While 2025 output, value added, compensation, PCE, and QCEW employment are current to 2025, intra-summary technical input proportions among the 402 detail industries inherit the 2017 BEA benchmark structure until BEA publishes the 2022 Detail Benchmark.
3. **County Unsuppression Scope:** Flagship QCEW-fused counties across the 6 built jurisdictions (`CA`, `DC`, `NC`, `NY`, `TN`, `TX`, 570 counties total) use full 2025 QCEW + 2023 CBP HiGHS LP fusion; remaining counties use 2023 CBP HiGHS LP scaled to 2025 BEA `CAGDP2`/`CAINC5N` macro controls (any of 50 states + DC can be built on demand via `opensam fetch --state XX`).
4. **Gravity Distance-Decay Calibration:** Sector $\beta_i$ exponents are calibrated from published regional science and trade-cost literature rather than fitted directly to micro-level Commodity Flow Survey (CFS) shipment records (which cover only 132 CFS areas and omit most services).
5. **BEA `CAEMP25N` Proprietor Vintage:** County proprietor-to-wage-salary employment ratios use BEA `CAEMP25N` (2022 latest vintage) combined with 2025 `CAINC5N` proprietors' income.

### Honest Feature Comparison

| Capability | OpenSAM (`v0.2.0`) | Commercial IMPLAN | BEA RIMS II | US EPA `stateior` / USEEIO |
|---|---|---|---|---|
| **License & Transparency** | MIT open-source; every equation & federal file auditable | Proprietary black-box; annual commercial license | Paid regional multiplier tables; closed source | Public domain (R); open source |
| **Sector Detail** | 402 BEA Detail industries (2025 RAS-updated) | ~528–546 sectors (BEA + proprietary splits) | 372 detail / 64 aggregate industries | 71 summary (state) / ~400 detail (national) |
| **Geographic Granularity** | County & multi-county (6 flagship states / 570 counties; 3,115-county US master index; on-demand 50 states + DC) | US counties & ZIP codes | Counties & MSAs | State-level (two-region State-RoUS) |
| **Data Unsuppression** | Open HiGHS LP (EFSY) over CBP `EMPSZES` + QCEW + BEA | Proprietary RAS/Biproportional + CEW/CBP | BEA internal unsuppressed regional series | State-level BEA/QCEW |
| **Trade / RPC Model** | Doubly-constrained Gravity + FLQ / AFLQ / SLQ side-by-side | Proprietary gravity + econometric trade flows | Simple / modified location quotients | Commodity Flow Survey + FAF (goods) / LQ (services) |
| **Household SAM Closure** | 9-bracket ACS5 2024 + LODES8 2024 commuting retention | 9-bracket SAM + commuting & institutional transfers | Single-household Type II (with regional earnings adj.) | Not closed for regional household SAM (Type I focus) |
| **Multi-Regional (MRIO)** | Coupled inter-county gravity trade + LODES8 commuting | Multi-regional MRIO module (paid add-on) | Single-region only | Two-region State vs. Rest-of-US |
| **Uncertainty & SPA** | Built-in Monte Carlo 90% CI + Defourny-Thorbecke SPA | Point estimates only (no native MC CI) | Point estimates only | Point estimates (LCA focus) |
| **Carbon & Fiscal Satellites** | EPA USEEIO v1.3.0 Scope 1/2/3 + 50-state Fiscal Engine | Detailed fiscal module (no native EPA USEEIO Scope split) | None (multipliers only) | Native USEEIO environmental satellites (no fiscal) |

---

### Primary References
- **Bartik, T. J. (2012):** The Future of State and Local Economic Development Policy: What Research Is Needed. *Growth and Change*, 43(4), 545–562.
- **BEA (`2023`, `2025`, `2026-12-23`):** *Benchmark 2017 & Annual 2025 Input-Output Accounts of the United States (After Redefinitions, Producers' and Purchasers' Prices)*; *Regional Economic Accounts (`CAGDP2`, `CAINC5N`, `CAEMP25N`)*; [*Gross Domestic Product (Third Estimate), Q3 2026 (`BEA 26-56`)*](https://www.bea.gov/news/2026/gdp-third-estimate-industries-corporate-profits-state-gdp-and-state-personal-income-3rd) & [*NIPA Quarterly Tables (`NipaDataQ.txt`)*](https://apps.bea.gov/national/Release/TXT/NipaDataQ.txt) (verified `2026-12-25`).
- **Board of Governors of the Federal Reserve System, OCC, & FDIC (`2026-04-17`, SR 26-2):** [*Revised Guidance on Model Risk Management*](https://www.federalreserve.gov/supervisionreg/srletters/SR2602.htm) (superseding SR 11-7 and SR 21-8; verified `2026-12-25`).
- **Bureau of Labor Statistics / Federal Reserve Bank of St. Louis (`2026-12-04`, `2026-12-08`):** [*Unemployment Rate U-3 (`LNS14000000`)*](https://api.bls.gov/publicAPI/v1/timeseries/data/LNS14000000) / [*FRED `UNRATE`*](https://fred.stlouisfed.org/series/UNRATE) (November 2026 SA: `4.0%`) & [*Nonfarm Business Labor Productivity (`PRS85006092`)*](https://api.bls.gov/publicAPI/v1/timeseries/data/PRS85006092) (Q3 2026 revised: `+4.9%` SAAR; verified `2026-12-25`).
- **Defourny, J., & Thorbecke, E. (1984):** Structural Path Analysis and Multiplier Decomposition within a Social Accounting Matrix Framework. *The Economic Journal*, 94(373), 111–136.
- **Dietzenbacher, E., & van der Linden, J. A. (1997):** Sectoral and Spatial Linkages in the EC Production Structure. *Journal of Regional Science*, 37(2), 235–257.
- **Dynan, K. E., Skinner, J., & Zeldes, S. P. (2004):** Do the Rich Save More? *Journal of Political Economy*, 112(2), 397–444.
- **Eckert, F., Fort, T. C., Schott, P. K., & Yang, N. J. (2020):** Imputing Missing Values in the US Census Bureau's County Business Patterns. *NBER Working Paper No. 26632*.
- **Flegg, A. T., Webber, C. D., & Elliott, M. V. (1995); Flegg, A. T., & Webber, C. D. (1997, 2000):** On the Appropriate Use of Location Quotients in Generating Regional Input-Output Tables; Regional Size, Regional Specialization and the FLQ Formula. *Regional Studies*, 29(6), 31(8), & 34(6).
- **Gervais, A., & Jensen, J. B. (2019):** The Tradability of Services: Geographic Concentration and Trade Costs. *Journal of International Economics*, 118, 331–350.
- **Hillberry, R., & Hummels, D. (2008):** Trade Responses to Geographic Frictions: A Decomposition Using Micro-Data. *European Economic Review*, 52(3), 527–550.
- **Ingwersen, W., & Li, M. (2024):** *Supply Chain Greenhouse Gas Emission Factors v1.3.0 by NAICS-6*. US Environmental Protection Agency (USEEIO).
- **Lindall, S., Olson, D., & Alward, G. (2006):** Deriving Multi-Regional Models Using the IMPLAN National Trade Flows Model. *Journal of Regional Analysis & Policy*, 36(1), 76–83.
- **Miller, R. E., & Blair, P. D. (2022):** *Input-Output Analysis: Foundations and Extensions* (3rd ed.). Cambridge University Press.
- **Miller, R. E., & Lahr, M. L. (2001):** A Taxonomy of Extractions. In *Regional Science Perspectives in Economic Analysis* (pp. 407–441). Elsevier.
- **Miyazawa, K. (1976):** *Input-Output Analysis and the Structure of Income Distribution*. Springer-Verlag.
- **Partridge, M. D., & Rickman, D. S. (2010):** Computable General Equilibrium (CGE) Modelling for Regional Economic Development Analysis. *Regional Studies*, 44(10), 1311–1328.
- **Watson, P., Cooke, S., Kay, D., Alward, G., & Morales, A. (2015):** A Method for Evaluating the Economic Contribution of a Local Food System. *Journal of Regional Analysis & Policy*, 45(1), 1–11.
