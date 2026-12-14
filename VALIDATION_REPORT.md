# OpenSAM Scientific Validation & Reconciliation Report

- **Generated (UTC):** `2026-12-14T19:21:58.766185+00:00`
- **Overall Audit Status:** **PASS**
- **Regional SAM Solver:** `opensam.engine.sam.solve_shock`

## Gate Summary

| Gate | Status | Passed | Failed | Skipped |
| :--- | :---: | :---: | :---: | :---: |
| Gate 1: National I-O Identities | **PASS** | 6 | 0 | 0 |
| Gate 2: County LP & BEA Reconciliation | **PASS** | 5 | 0 | 0 |
| Gate 3: Multiplier & Regionalization Axioms | **PASS** | 5 | 0 | 0 |

## Detailed Audit Checks

| ID | Gate | Check | Status | Measured | Threshold |
| :---: | :--- | :--- | :---: | :--- | :--- |
| `G1.1` | Gate 1: National I-O Identities | Leontief Inverse Identity ||(I - A_dom) L_dom - I||_inf | **PASS** | 4.77e-15 | < 1.00e-08 |
| `G1.2` | Gate 1: National I-O Identities | Spectral Radius Stability rho(A_dom) | **PASS** | 0.464092 | < 1.000000 |
| `G1.3` | Gate 1: National I-O Identities | US 2025 GDP (Value Added) vs BEA 2025 Summary VA | **PASS** | $30.861T (err 0.0000%) | <= 1.00% error |
| `G1.4` | Gate 1: National I-O Identities | US 2025 Gross Output vs BEA 2025 Summary Output | **PASS** | $52.797T (err 0.00001%) | <= 1.00% error |
| `G1.5` | Gate 1: National I-O Identities | Domestic PCE Shares Sum to Unity | **PASS** | sum=1.00000000, min=0.000000 | |sum - 1.0| < 1e-6, min >= 0 |
| `G1.6` | Gate 1: National I-O Identities | Matrix Non-Negativity, Finite Entries & diag(L_dom) >= 1 | **PASS** | min(A)=0.00e+00, min(L)=0.00e+00, min(diag L)=1.000000 | A>=0, L>=0, diag(L)>=1, finite |
| `G2.1` | Gate 2: County LP & BEA Reconciliation | EFSY LP Unsuppression Bounds Violations | **PASS** | 0 violations | == 0 violations |
| `G2.2` | Gate 2: County LP & BEA Reconciliation | Spotlight Labor Income vs BEA 2025 CAINC5N (Wake, Durham, Orange, Meck, NC) | **PASS** | max err = 0.0000% | <= 2.00% |
| `G2.3` | Gate 2: County LP & BEA Reconciliation | Spotlight Employment LP Unsuppression Reconciliation | **PASS** | max err = 0.0138% | <= 2.00% |
| `G2.4` | Gate 2: County LP & BEA Reconciliation | Spotlight Sector GDP Sum vs BEA 2025 CAGDP2 Total GDP | **PASS** | max err = 0.0000% | <= 2.00% |
| `G2.5` | Gate 2: County LP & BEA Reconciliation | County Parquet Completeness, Zero NaNs & Valid LODES Retention | **PASS** | counties=100, NaNs=0, neg=0, OD=35,228, ret=[0.235, 0.954] | 100 counties, 0 NaNs, 0 neg, ret in (0, 1] |
| `G3.1` | Gate 3: Multiplier & Regionalization Axioms | Multiplier Bounds (1.0 <= Type I <= Type SAM <= 3.5) & Additivity | **PASS** | 25/25 in bounds, 0 additivity errs | 25/25 in [1.0, 3.5], 0 additivity errs |
| `G3.2` | Gate 3: Multiplier & Regionalization Axioms | Regional Scale Monotonicity (NC Statewide >= Triangle >= Orange) | **PASS** | RPC: 0.584 >= 0.581 >= 0.146 | SAM: 1.441 >= 1.271 >= 1.049 | State >= Metro >= Single County |
| `G3.3` | Gate 3: Multiplier & Regionalization Axioms | Cross-Hauling Realism (Gravity & FLQ <= Naive SLQ) | **PASS** | SAM: Grav=1.234, FLQ=1.137, SLQ=1.483 | RPC: Grav=0.490, FLQ=0.364, SLQ=0.906 | Gravity <= SLQ and FLQ <= SLQ |
| `G3.4` | Gate 3: Multiplier & Regionalization Axioms | MRIO Spillover Conservation (Origin + Spillovers >= Single County) | **PASS** | 541511: MRIO=$126.98M >= Single=$122.10M; 325412: MRIO=$111.87M >= Single=$110.01M | MRIO_total >= Single_county & spillovers >= 0 |
| `G3.5` | Gate 3: Multiplier & Regionalization Axioms | Fiscal & Carbon CO2e Sub-Total Identities (Zero NaNs) | **PASS** | fiscal_errs=0, carbon_errs=0 | 0 fiscal errs, 0 carbon errs, 0 NaNs |

## Gate 2 Spotlight: County BEA 2025 Reconciliation (NC)

| FIPS | Region | BEA 2025 GDP ($B) | Sector GDP Err | BEA Earnings ($B) | Reconciled LI Err | Reconciled Jobs | Emp LP Rec | Commute Retention | Bounds Violations |
| :---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| `37183` | Wake, NC | $139.77B | 0.000% | $81.62B | 0.0000% | 870,468 | 100.00% | 0.505 | 0 |
| `37063` | Durham, NC | $55.86B | 0.000% | $33.41B | 0.0000% | 283,653 | 100.00% | 0.271 | 0 |
| `37135` | Orange, NC | $13.63B | 0.000% | $9.62B | 0.0000% | 105,432 | 100.01% | 0.246 | 0 |
| `37119` | Mecklenburg, NC | $204.37B | 0.000% | $111.24B | 0.0000% | 1,007,498 | 100.00% | 0.461 | 0 |
| `37000` | North Carolina | $895.92B | 0.000% | $511.48B | 0.0000% | 6,357,525 | 100.00% | 0.954 | 0 |

## Gate 3 Benchmark Matrix ($100M Output Shock, Gravity RPC)

| Region | Sector | Industry Name | Sector RPC | Type I Out | Type SAM Out | Type SAM Emp | Total Output ($M) | Total Jobs | Fiscal Total ($M) | CO2e (MT) |
| :--- | :---: | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Wake County | `325412` | Pharmaceutical preparation manufacturing | 0.052 | 1.082 | 1.100 | 1.395 | $110.0M | 89 | $8.47M | 4,259 |
| Wake County | `541511` | Custom computer programming services | 0.382 | 1.094 | 1.221 | 1.235 | $122.1M | 596 | $27.56M | 8,541 |
| Wake County | `233210` | Health care structures | 0.825 | 1.098 | 1.187 | 1.128 | $118.7M | 661 | $19.60M | 20,943 |
| Wake County | `722110` | Full-service restaurants | 0.674 | 1.208 | 1.282 | 1.073 | $128.2M | 1,579 | $21.47M | 18,345 |
| Wake County | `622000` | Hospitals | 0.520 | 1.292 | 1.377 | 1.288 | $137.7M | 709 | $20.00M | 13,905 |
| Durham County | `325412` | Pharmaceutical preparation manufacturing | 0.459 | 1.051 | 1.059 | 1.258 | $105.9M | 73 | $8.17M | 4,193 |
| Durham County | `541511` | Custom computer programming services | 0.164 | 1.047 | 1.111 | 1.089 | $111.1M | 668 | $27.83M | 8,095 |
| Durham County | `233210` | Health care structures | 0.350 | 1.037 | 1.092 | 1.074 | $109.2M | 563 | $23.78M | 20,687 |
| Durham County | `722110` | Full-service restaurants | 0.519 | 1.120 | 1.152 | 1.042 | $115.2M | 1,347 | $19.30M | 18,058 |
| Durham County | `622000` | Hospitals | 0.725 | 1.156 | 1.190 | 1.174 | $119.0M | 541 | $16.30M | 13,555 |
| Orange County | `325412` | Pharmaceutical preparation manufacturing | 0.003 | 1.004 | 1.008 | 1.041 | $100.8M | 89 | $7.70M | 4,164 |
| Orange County | `541511` | Custom computer programming services | 0.045 | 1.017 | 1.043 | 1.042 | $104.3M | 595 | $25.42M | 7,867 |
| Orange County | `233210` | Health care structures | 0.266 | 1.013 | 1.031 | 1.026 | $103.1M | 654 | $17.23M | 20,467 |
| Orange County | `722110` | Full-service restaurants | 0.371 | 1.054 | 1.067 | 1.016 | $106.7M | 1,900 | $18.46M | 17,946 |
| Orange County | `622000` | Hospitals | 0.044 | 1.076 | 1.096 | 1.074 | $109.6M | 655 | $20.25M | 13,460 |
| Research Triangle | `325412` | Pharmaceutical preparation manufacturing | 0.360 | 1.091 | 1.117 | 1.544 | $111.7M | 91 | $8.92M | 4,309 |
| Research Triangle | `541511` | Custom computer programming services | 0.393 | 1.097 | 1.277 | 1.274 | $127.7M | 650 | $29.06M | 8,837 |
| Research Triangle | `233210` | Health care structures | 0.773 | 1.097 | 1.226 | 1.161 | $122.6M | 679 | $20.94M | 21,164 |
| Research Triangle | `722110` | Full-service restaurants | 0.676 | 1.218 | 1.320 | 1.084 | $132.0M | 1,596 | $21.98M | 18,501 |
| Research Triangle | `622000` | Hospitals | 0.702 | 1.300 | 1.416 | 1.347 | $141.6M | 686 | $20.20M | 14,070 |
| NC Statewide | `325412` | Pharmaceutical preparation manufacturing | 0.378 | 1.086 | 1.142 | 1.589 | $114.2M | 142 | $9.11M | 4,547 |
| NC Statewide | `541511` | Custom computer programming services | 0.304 | 1.110 | 1.485 | 1.521 | $148.5M | 748 | $29.97M | 10,401 |
| NC Statewide | `233210` | Health care structures | 0.907 | 1.147 | 1.425 | 1.330 | $142.5M | 798 | $22.48M | 22,353 |
| NC Statewide | `722110` | Full-service restaurants | 0.818 | 1.296 | 1.536 | 1.150 | $153.6M | 1,744 | $24.71M | 19,578 |
| NC Statewide | `622000` | Hospitals | 0.514 | 1.359 | 1.616 | 1.463 | $161.6M | 883 | $22.07M | 15,186 |

## Gate 3 Cross-Hauling Audit: RPC Methods Comparison (Wake County, 37183)

| Sector | Method | Sector RPC | Type I Out | Type SAM Out | Type SAM Emp | Total Output ($M) | Total Jobs |
| :---: | :---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `325412` | `GRAVITY` | 0.052 | 1.082 | 1.100 | 1.395 | $110.0M | 89 |
| `325412` | `FLQ` | 0.157 | 1.066 | 1.074 | 1.254 | $107.4M | 80 |
| `325412` | `AFLQ` | 0.157 | 1.096 | 1.106 | 1.342 | $110.6M | 85 |
| `325412` | `SLQ` | 0.529 | 1.179 | 1.219 | 1.985 | $121.9M | 126 |
| `541511` | `GRAVITY` | 0.382 | 1.094 | 1.221 | 1.235 | $122.1M | 596 |
| `541511` | `FLQ` | 0.579 | 1.066 | 1.125 | 1.130 | $112.5M | 545 |
| `541511` | `AFLQ` | 0.903 | 1.093 | 1.161 | 1.169 | $116.1M | 564 |
| `541511` | `SLQ` | 1.000 | 1.183 | 1.421 | 1.417 | $142.1M | 683 |
| `233210` | `GRAVITY` | 0.825 | 1.098 | 1.187 | 1.128 | $118.7M | 661 |
| `233210` | `FLQ` | 0.404 | 1.070 | 1.111 | 1.071 | $111.1M | 628 |
| `233210` | `AFLQ` | 0.500 | 1.085 | 1.133 | 1.086 | $113.3M | 637 |
| `233210` | `SLQ` | 1.000 | 1.233 | 1.405 | 1.265 | $140.5M | 742 |
| `722110` | `GRAVITY` | 0.674 | 1.208 | 1.282 | 1.073 | $128.2M | 1,579 |
| `722110` | `FLQ` | 0.330 | 1.123 | 1.156 | 1.039 | $115.6M | 1,528 |
| `722110` | `AFLQ` | 0.356 | 1.145 | 1.183 | 1.046 | $118.3M | 1,539 |
| `722110` | `SLQ` | 1.000 | 1.453 | 1.607 | 1.153 | $160.7M | 1,697 |
| `622000` | `GRAVITY` | 0.520 | 1.292 | 1.377 | 1.288 | $137.7M | 709 |
| `622000` | `FLQ` | 0.350 | 1.178 | 1.216 | 1.160 | $121.6M | 638 |
| `622000` | `AFLQ` | 0.392 | 1.229 | 1.275 | 1.204 | $127.5M | 662 |
| `622000` | `SLQ` | 1.000 | 1.581 | 1.763 | 1.565 | $176.3M | 861 |

## Gate 3 MRIO Spillover Conservation (Wake -> Durham + Orange)

| Sector | Industry Name | Wake Standalone ($M) | MRIO Total ($M) | Spillovers ($M) | Standalone Jobs | MRIO Jobs | Status |
| :---: | :--- | ---: | ---: | ---: | ---: | ---: | :---: |
| `541511` | Custom computer programming services | $122.10M | $126.98M | $4.08M | 596 | 619 | **PASS** |
| `325412` | Pharmaceutical preparation manufacturing | $110.01M | $111.87M | $1.64M | 89 | 95 | **PASS** |
