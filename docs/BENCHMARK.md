# The benchmark: Indian and international life insurers on the same measures

27 Indian insurers and 65 international ones, 245 measures in 13 dimensions, built into `data/world.json` by
`scripts/build_world.py`. The page (`src/dashboard.html`) does the scoring in the browser, so any peer group works.

## Files
| File | What it holds | Changed by |
|---|---|---|
| `data/benchmark/universe.json` | The international insurers: ticker, country, type, India link. `notes` = exceptions (mergers, bonus issues, tickers) | hand |
| `data/benchmark/dimensions.json` | Dimensions, every measure's definition, comparability letter and scoring flag | hand |
| `data/benchmark/world_research.json` | Company-reported life metrics (NBV, margin, EV, ROEV, APE, CSM, operating profit, solvency, persistency, agents, staff), each `[value, period, source key, note]` | weekly research |
| `data/benchmark/macro.json` | 10-year yields, inflation, GDP per head, by country | twice a year |
| `data/benchmark/auto/world_prices.json` | Five years of weekly prices, dividends, exchange rates, indices | daily Action |
| `data/benchmark/auto/world_fundamentals.json` | Annual and quarterly statement lines | daily Action, when over six days old |
| `data/financials.json` | 87 lines from the L-forms of 17 Indian insurers, FY25 to Q2 FY27 | `scripts/parse_disclosures.py` |
| `exports/world_values.csv` | Every value with period, source and note, one row each | build |

## Comparability letter
- **A** one formula applied here to every insurer's statements and prices
- **B** the insurer's own published figure for the same concept
- **C** depends on home-market rules or accounting; shown, never scored
- **I** Indian insurers only

## Scoring flag (`sc` in dimensions.json)
`b` scored in every group, `w` only in groups that span countries, `i` only when all insurers are Indian, empty = context.
Two measures of the same thing must not both be scored in the same group.
Score = percentile within the group; dimension = average of its measures, pulled towards 50 in proportion to what is not
published; overall = weighted average of dimensions (a dimension with one measure counts half). Needs four dimensions in a
mixed group, six in an Indian one. A measure needs five insurers.

## Same-footing rules
- US dollars at the balance-sheet date, or the year's average rate for flows. `ir` stores rupees per dollar for the same date.
- Asset growth after home inflation. Return on equity over the latest twelve months, less the 10-year yield of the reporting currency.
- Profit and assets per employee divided by home GDP per head in mixed groups.
- Return on equity is dropped where equity is under 0.5% of assets (Legal & General, Standard Life plc).
- Growth is dropped for mergers and disposals (`skip` in universe.json notes).

## Checks worth repeating
- `world_market.py` prints `CHECK TICKERS` when a symbol has no price for 12 days. It is usually a rename: ICICIPRULI became
  ICICILIFE on 23 Oct 2026. Change it in `universe.json` and `data/benchmark/listed.json`.
- Yahoo returns no revenue, EPS or price ratios; the builder derives them (revenue = expenses + pre-tax profit).
- Quarterly summaries on aggregator sites have been wrong (Discovery's embedded value). Take figures from the insurer's own
  results release or report; mark anything else in the note.
- `build_world.py` refuses to overwrite `data/world.json` if insurers or values fall sharply.
- Swiss Re sigma forbids electronic reuse: do not copy its tables.
