# Planner assumptions

**Status:** signed off by the user on 2026-12-21, taking the cautious option wherever a choice
was open (see §7 for the resolutions). **As of:** 2026-12-21.

The planner is a Monte Carlo simulation in **today's pounds** (real terms, household base
currency). Its market assumptions are **hand-set presets** (decision 44): informed by long-run
history and published forward-looking assumptions, cited below, and signed off by the user.
They are *not* financial advice and not a prediction.

Sources were checked on 2026-12-21. Web search was unavailable from the dev machine that day, so
only sources that could be fetched directly are cited; gaps are listed at the end. Numbers for
uncited classes (marked △) are judgement calls from the fetched sources; the user accepted them
as they stand. Re-check them against the named publications at the next yearly review.

---

## 1. Conventions

- All returns are **real** (above CPI), annual, in **GBP**. The engine's monthly step is derived
  from them. `docs/assumptions.md` and the engine's `presets.py` are the single source of truth.
- Each asset class has:
  - **geometric** real return `g`: the compound rate the *deterministic* projection uses, and
    what people see as "the average return";
  - **arithmetic** real return `μ`: the mean of one-year simple returns fed to the simulation.
    For a given volatility `σ`, `μ = g + σ²/2` (log-normal approximation; the engine recomputes
    `μ` from `g` and `σ` using the full correlation matrix where relevant).
  - **volatility** `σ`: standard deviation of annual real returns.
- **Presets:** `cautious`, `average`, `optimistic` shift each class's geometric return by
  ∓1.0 pp around `average` (a 2 pp cautious–optimistic band). Volatility and correlations are
  the same across presets.
- **Draws:** multivariate **Student-t** with **ν = 5** degrees of freedom, scaled to unit variance
  (variance = ν/(ν−2) = 5/3, rescaled by √(ν−2)/ν). One shared χ²(ν) factor per year per path
  gives joint fat tails (crashes together). Sampled per year (annual draws) and applied with a
  monthly return derived from the annual figure.
- **Correlations** do not differ by preset. The matrix must be positive semi-definite (checked in
  `engine/tests/test_presets.py`).
- **Rebalancing:** assumed annually to the target/slid weights (decision 22); the engine applies
  each year's asset-class returns to the pot's allocation fixed at the start of the year.

---

## 2. Source survey

### Fetched on 2026-12-21

| Source | Edition / as of | Figures captured | URL |
|---|---|---|---|
| J.P. Morgan Asset Management, Long-Term Capital Market Assumptions | 31st edition, **2027** LTCMA, data as of 30 Sep 2026 | US large-cap equity **7.5 %** nominal USD (up 0.8 pp); global aggregate bonds **5.3 %** (highest in two decades); global 60/40 portfolio **7.0 %**; global core real estate **7.9 %**; global infrastructure **7.1 %**; global transportation **8.1 %**; assumed neutral inflation not captured in the public summary. Published in USD; a GBP matrix exists in the interactive tool. | https://am.jpmorgan.com/gb/en/asset-management/adv/insights/portfolio-insights/ltcma/ |
| Bank of England, Monetary Policy Committee | Decision 17 Dec 2026 | Bank Rate **4.00 %**; CPI **3.6 %** (expected to rise to ~4 % mid-2027, then return to the 2 % target). | https://www.bankofengland.co.uk/monetary-policy/the-interest-rate-bank-rate |
| OBR Economic and Fiscal Outlook | Oct 2026 (via HMRC/Budget 2026 cross-check, see §3) | CPI returns to 2.0 % by Q3 2028 and 2.0 % from 2030. | https://obr.uk/efo/economic-and-fiscal-outlook-october-2026 |
| OBR, Fiscal risks and sustainability | July 2026, Annex A | Long-run CPI **2.0 %**; GDP deflator 2.2 %; nominal earnings ~3.7 %. | https://obr.uk/frs/fiscal-risks-and-sustainability-july-2026 |

### Named but not fetched (confirm before sign-off)

| Source | Why it matters | URL to check |
|---|---|---|
| UBS / Dimson–Marsh–Staunton, Global Investment Returns Yearbook (latest) | Long-run UK/world real returns and volatility: equities since 1900 roughly 5 % real, UK gilts ~1.5 % real, equity σ ~18–20 % | https://www.ubs.com/global/en/investment-bank/in-focus/2025/global-investment-returns-yearbook.html |
| Barclays Equity Gilt Study | Long-run UK real equity/gilt/bill returns | https://www.barclayscorporate.com/insights/equity-gilt-study/ |
| Vanguard UK VCMM (10-year annualised real returns, GBP) | Forward-looking UK/global equity and bond returns | https://www.vanguard.co.uk/professional/insights/economic-market-outlook |
| BlackRock Capital Market Assumptions (GBP) | Cross-check equity/bond real returns | https://www.blackrock.com/gb/institutional/en/literature/whitepaper/bii-capital-market-assumptions.pdf |
| Research Affiliates / Syzygy, Asset Allocation Interactive | Cross-check EM/developed equity and bonds | https://www.syzygyassetmanagement.com |
| FCA COBS 13 Annex 2 / AS TM1 v5 | Regulatory projection rates (2/5/8 % nominal) and volatility groups as a sanity check | https://www.handbook.fca.org.uk/handbook/COBS/13/Annex2.html |

### Working conversion used below

JPM's 7.5 % US large-cap and 5.3 % global aggregate figures are nominal USD. Converting at
~2.5 % US/global inflation and a neutral long-run GBP/USD basis gives roughly:
- developed equity: **~4.7–5.0 % real** GBP,
- global aggregate bonds (GBP-hedged): **~2.5–2.8 % real** GBP,
- a 60/40 global portfolio: **~4.3–4.5 % real** GBP.

Long-run UK history (UBS Yearbook, not refetched) sits near 5 % real for equities, ~1.5–2 % real
for gilts and ~1 % real for cash over 1900–2024, with UK equity volatility ~18–20 %.

---

## 3. Proposed presets

**Geometric real annual return (%)** and **volatility (%)**. Arithmetic means are derived by the
engine (`μ = g + σ²/2` roughly, exact with correlations for the portfolio; per-class arithmetic
shown for reference).

| Asset class | Cautious g | **Average g** | Optimistic g | σ (all presets) | Average arithmetic μ |
|---|---:|---:|---:|---:|---:|
| `uk_equity` | 3.75 | **4.75** | 5.75 | 17.0 | 6.20 |
| `global_equity` (DM, ex-UK incl. US) | 4.00 | **5.00** | 6.00 | 16.0 | 6.28 |
| `em_equity` | 4.25 | **5.25** | 6.25 | 22.0 | 7.67 |
| `uk_gilts` (conventional, intermediate) | 1.00 | **2.00** △ | 3.00 | 8.0 | 2.32 |
| `uk_index_linked_gilts` | 0.75 | **1.75** △ | 2.75 | 7.0 | 2.00 |
| `global_bonds` (GBP-hedged aggregate) | 1.00 | **2.00** △ | 3.00 | 7.0 | 2.25 |
| `corporate_bonds` (GBP IG) | 1.25 | **2.25** △ | 3.25 | 8.0 | 2.57 |
| `cash` | -0.25 | **0.75** △ | 1.75 | 1.0 | 0.76 |
| `property` (listed REITs / property funds) | 2.00 | **3.00** △ | 4.00 | 15.0 | 4.13 |
| `commodities` | -1.00 | **0.00** △ | 1.00 | 20.0 | 2.00 |
| `other` (fallback: 60/40-like blend) | 2.00 | **3.00** △ | 4.00 | 12.0 | 3.72 |

△ provisional: derived by judgement from the fetched sources (JPM 5.3 % nominal global bonds ⇒
~2.7 % real; BoE Bank Rate 4 % with 2 % target ⇒ cash ~0.5–1 % real long-run; gilts ≈ index-linked
+ breakeven; equities from JPM 7.5 % US nominal ⇒ ~4.7–5 % real) rather than read off a fetched
table. Accepted at sign-off; re-check against Vanguard/BlackRock/JPM GBP matrices at the next
yearly review.

**Preset spreads:** ±1.0 pp around average for every class. The band is deliberately narrower than
the historical dispersion of equity returns: it expresses uncertainty about the *long-run mean*,
not year-to-year noise (the Student-t draws do that).

**`us_equity` open question (backlog):** there is no `us_equity` class; S&P 500 ETFs are catalogued
as `global_equity`. Recommendation: **keep it that way for v1**. `global_equity` is a developed-
markets total-market bucket (US ~70 %, ex-US ~30 %), and the US-vs-ex-US valuation gap is partly
mean-reverting over a 30-year horizon; the JPM 2027 edition explicitly lifts US large-cap returns
due to AI-driven productivity. Adding a class would require seeded allocations for every existing
US fund and another column in every correlation matrix, while the practical difference in a 30–50
year projection is below the preset spread. Revisit if the user's actual S&P 500 share is large
and the pessimistic US case is a concern (could be added as a v2 class).

---

## 4. Correlation matrix (to verify PSD)

Order: uk_equity, global_equity, em_equity, uk_gilts, uk_index_linked_gilts, global_bonds,
corporate_bonds, cash, property, commodities, other.

| | uk_eq | gl_eq | em_eq | gilts | il_gilts | gl_bonds | corp | cash | prop | comm | other |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| uk_equity | 1.00 | 0.80 | 0.60 | 0.15 | 0.15 | 0.15 | 0.20 | 0.00 | 0.65 | 0.15 | 0.85 |
| global_equity | 0.80 | 1.00 | 0.70 | 0.15 | 0.15 | 0.15 | 0.15 | 0.00 | 0.55 | 0.10 | 0.90 |
| em_equity | 0.60 | 0.70 | 1.00 | 0.15 | 0.15 | 0.15 | 0.10 | -0.05 | 0.40 | 0.20 | 0.65 |
| uk_gilts | 0.15 | 0.15 | 0.15 | 1.00 | 0.85 | 0.75 | 0.70 | 0.10 | 0.20 | -0.15 | 0.15 |
| uk_index_linked_gilts | 0.15 | 0.15 | 0.15 | 0.85 | 1.00 | 0.70 | 0.65 | 0.05 | 0.15 | 0.00 | 0.15 |
| global_bonds | 0.15 | 0.15 | 0.15 | 0.75 | 0.70 | 1.00 | 0.75 | 0.20 | 0.15 | -0.10 | 0.15 |
| corporate_bonds | 0.20 | 0.15 | 0.10 | 0.70 | 0.65 | 0.75 | 1.00 | 0.20 | 0.25 | 0.00 | 0.15 |
| cash | 0.00 | 0.00 | -0.05 | 0.10 | 0.05 | 0.20 | 0.20 | 1.00 | 0.00 | 0.00 | 0.00 |
| property | 0.65 | 0.55 | 0.40 | 0.20 | 0.15 | 0.15 | 0.25 | 0.00 | 1.00 | 0.15 | 0.55 |
| commodities | 0.15 | 0.10 | 0.20 | -0.15 | 0.00 | -0.10 | 0.00 | 0.00 | 0.15 | 1.00 | 0.15 |
| other | 0.85 | 0.90 | 0.65 | 0.15 | 0.15 | 0.15 | 0.15 | 0.00 | 0.55 | 0.15 | 1.00 |

Notes: equity–equity correlations high (global integration); UK gilts and index-linked gilts
highly correlated (0.85); equities (and the `other` blend) vs gilts, index-linked gilts and
global bonds at **+0.15**: JPM's 2027 edition notes stock-bond correlation is "more positive and
unstable", and assuming less diversification is the cautious choice (open question 4, resolved).
Commodities weakly correlated. A stressed +0.3 scenario could be offered as a v2 sensitivity.

**Student-t degrees of freedom:** ν = 5. Gives finite variance, kurtosis 6 (excess 3? ν>4 ⇒
excess kurtosis 6/(ν−4) = 6), and plausible crash clustering; ν = 4 is heavier tailed but has
infinite fourth moment; ν = 6 is milder. Single global ν for all classes.

---

## 5. Inflation, fees and other default assumptions

| Assumption | Default | Source / rationale |
|---|---|---|
| CPI (nominal thresholds, deflator) | **2.5 %** | BoE target 2 %; OBR long-run 2.0 %; recent outturn 3.6 % (Nov 2026) — 2.5 % is a conservative long-run planning figure. Editable per scenario ("CPI") |
| Tax thresholds | nominal £ frozen to the year stated in `jurisdiction/uk.py`; CPI-linked afterwards (fiscal drag) | gov.uk / FA 2026 s10 etc.; see §6 |
| State pension real growth | **0 %** default (triple-lock option: +0.5 %/yr, editable) | Triple lock is policy, not law; OBR long-run assumption 2 % CPI; conservative default)
| Platform fee | **0.25 %/yr** of pot | Typical UK flat-fee/percentage SIPPs/ISAs (AJ Bell, ii, Vanguard, HL capped) |
| Fund OCF | **0.15 %/yr** for index ETFs/funds | Typical all-world/S&P index ETF OCF (Vanguard/Fidelity/iShares) |
| Fees as modelled | **0.40 %/yr** on every non-cash pot (platform + OCF) | One editable "Annual fees" setting per scenario; cash pots pay none |
| Drawdown / care bump | none by default; go-go/slow-go/no-go ratios 1.0 / 0.8 / 0.7 at 75 / 85 | Editable spending profile |

---

## 6. UK rules in effect (engine parameters)

Verified against gov.uk / legislation.gov.uk on 2026-12-21. Full detail and sources are in
`engine/src/fireplan_engine/jurisdiction/uk.py` (`UK_2026_27`).

- **rUK income tax 2026/27:** PA £12,570, basic band £37,700 on taxable income (20 %), 40 % £50,270–£125,140, 45 % above. PA taper £1 per £2 over £100,000 (effective 60 % marginal rate £100,000–£125,140). PA and basic-rate limit frozen through 2030-31, then CPI.
- **Scottish income tax 2026/27** (non-savings/non-dividend only): 19 % to £3,967, 20 % to £16,956, 21 % to £31,092, 42 % to £62,430, 45 % to £125,140, 48 % above (taxable income). Starter/basic limits CPI-linked; higher/advanced frozen to 2028-29. Pension savings/dividends reserved (rUK bands).
- **Dividends:** £500 allowance, 10.75 % / 35.75 % / 39.35 % from Apr 2026. **Savings:** PSA £1,000/£500/£0; starting rate £5,000; 20/40/45 %. (GIA income is out of scope for now; these are noted for the dashboard.)
- **CGT:** annual exempt £3,000; 18 % within the basic-rate band, 24 % above. (Simplified: applied to GIA sales using pooled book cost.)
- **Class 1 employee NI 2026/27:** 8 % £12,570–£50,270, 2 % above; stops at State Pension age. No NI on pension income. **Salary sacrifice above £2,000/yr** becomes NI-able from April 2029 (not modelled; salary streams are pre-sacrifice).
- **Pensions:** Lump Sum Allowance £268,275 (fixed cash, not indexed); 25 % tax-free — UFPLS: 25 % of each withdrawal tax-free until the LSA is used, or upfront PCLS at retirement. Annual allowance £60k / MPAA £10k / taper (not needed for the cash-flow engine).
- **Normal minimum pension age:** 55 before 6 Apr 2028, 57 from 6 Apr 2028 (date-based). People born 6 Apr 1971 – 5 Apr 1973 turn 55 before the change but are under 57 on it; draft transitional regulations are not final, so the engine conservatively uses **57** for them (born on/after 6 Apr 1971 ⇒ 57th birthday; before ⇒ 55th birthday).
- **State Pension:** full new State Pension **£241.30/week** (£12,547.60/yr) 2026/27, uprated by CPI in this model (not the 2026 real increase). **SPA**: 66 for those born 6 Oct 1954 – 5 Apr 1960; 66 + N months for 6 Apr 1960 – 5 Mar 1961 (Table 3); 67 for 6 Mar 1961 – 5 Apr 1977; fixed dates for 6 Apr 1977 – 5 Apr 1978 (Table 4); 68 for born on/after 6 Apr 1978. Third SPA review outcome not known (due Mar 2029) — not modelled.
- **LISA:** access at 60, 25 % charge before (first home £450k / terminal illness aside). Budget 2026 announced the LISA is replaced for *new* savers by a First Time Buyer ISA from Apr 2029 — existing LISAs keep age-60 access.
- **Pensions in IHT (Apr 2027):** deferred/out of v1 scope (legacy is liquid assets only).

---

## 7. Sign-off (2026-12-21)

The user accepted the assumptions and asked for the cautious option wherever a choice was open.

1. **Average preset returns** in §3, including the △ rows: accepted as drafted.
2. **±1.0 pp** cautious/optimistic band and **ν = 5** Student-t draws: accepted.
3. **0 % real** State Pension growth (triple lock not assumed) and **2.5 % CPI**: accepted. Both
   are the cautious options (a higher CPI with frozen nominal thresholds means more fiscal drag).
4. **Equity–bond correlation: +0.15** instead of ~0 (less diversification is the cautious choice).
5. **S&P 500 ETFs stay in `global_equity`.** A separate `us_equity` class wouldn't be more
   cautious: the forward-looking US large-cap return is higher than the global one.
6. **Fees: 0.40 %/yr** (0.25 % platform + 0.15 % OCF) as the default, editable per scenario.
   The draft engine default had been 0.30 %.

---

## 8. References

- J.P. Morgan Asset Management, *2027 Long-Term Capital Market Assumptions* (data as of 30 Sep 2026): https://am.jpmorgan.com/gb/en/asset-management/adv/insights/portfolio-insights/ltcma/
- Bank of England, Monetary Policy Committee decision, 17 Dec 2026: https://www.bankofengland.co.uk/monetary-policy/the-interest-rate-bank-rate
- OBR, *Economic and Fiscal Outlook*, October 2026: https://obr.uk/efo/economic-and-fiscal-outlook-october-2026
- OBR, *Fiscal risks and sustainability*, July 2026 (long-run CPI 2.0 %): https://obr.uk/frs/fiscal-risks-and-sustainability-july-2026
- UBS, *Global Investment Returns Yearbook* (annual; not refetched): https://www.ubs.com/global/en/investment-bank/in-focus/2025/global-investment-returns-yearbook.html
- Vanguard, *Economic and market outlook* (not refetched): https://www.vanguard.co.uk/professional/insights/economic-market-outlook
- FCA Handbook COBS 13 Annex 2 (projection rates): https://www.handbook.fca.org.uk/handbook/COBS/13/Annex2.html
