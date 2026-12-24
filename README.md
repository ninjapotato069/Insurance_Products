# Life Insurance Benchmark

Indian and international life insurers on the same measures, plus the Indian market in depth.

**App:** https://ninjapotato069.github.io/Insurance_Products/ (installable on Android and iPhone: open it, then
*Add to Home screen* / *Install app*). Needs GitHub Pages on: Settings → Pages → Deploy from a branch → `main` / root.

## Benchmark
27 Indian and 65 international insurers, 245 measures in 13 dimensions: growth, new business value, profit and returns,
capital, cost and productivity, distribution, customers and claims, products, investments, market value, digital, people, scale.
Method, files and scoring rules: `docs/BENCHMARK.md`.

- Statements and prices: Yahoo Finance (`scripts/world_market.py`), daily; statements when over six days old.
- New business value, embedded value, solvency, persistency, agents, staff: each insurer's own reports
  (`data/benchmark/world_research.json`), refreshed by the weekly research run.
- Indian depth: IRDAI monthly statement, Handbook and Annual Report, insurers' L-forms, app stores, homepage audit, news.
- Build: `python3 scripts/build_benchmark.py && python3 scripts/build_world.py` → `data/benchmark.json`, `data/world.json`.
- Daily GitHub Action `daily-refresh.yml` (06:17 IST) refreshes the automatic feeds and rebuilds; `fetch-sources.yml`
  downloads source files to the `raw-sources` branch for research sessions without web access.

## The Indian market
Product and company intelligence for every Indian life insurer: LIC, all private insurers licensed by
IRDAI (including the 2024 entrants and Sahara India Life, under administration), and India Post's
Postal Life Insurance / Rural PLI.

- **Products**: individual plans on sale with eligibility, premium, benefit and category-specific specs;
  riders; group products; withdrawn products on record.
- **Companies**: new business premium and share, growth, claims settled, grievances, ombudsman
  complaints, solvency, persistency, AUM — each figure with its period and source.
- **Customers**: Play Store / App Store ratings, review-site ratings, recurring praise and complaints,
  digital servicing channels.

## Dashboard
`index.html` (GitHub Pages, if enabled: Settings → Pages → Deploy from branch `main`, folder `/`) and a
Claude artifact built from the same source (`src/dashboard.html`; `scripts/make_site.py` wraps it,
`scripts/make_icons.py` draws the app icons).

Pick *My insurer* in the header (starts on Bajaj Life Insurance) and a group to compare with: worldwide, a region, India,
the same size or sales model, look-alikes, or your own list.

- **Benchmark**: Position (scores, strengths, gaps, what closing them is worth, look-alikes), Scoreboard (everyone on every
  dimension, with your own weights), Regions, Compare (any insurers on any measures, copy as CSV), Explore (scatter),
  Valuation (multiples, return split, price lines), Results (annual and quarterly statements), Insurers.
- **India market**: Market, Products (catalogue, detail, side by side), Network, Ownership, Strategy, News, Changes.
- **Data**: Method, Sources.
- **Search** (`/` or Ctrl/Cmd-K): insurers, measures, products and pages. Choices are kept in the browser only.

## Weekly refresh
| When (IST) | What | Where |
|---|---|---|
| Mon 08:00 | Re-read each insurer's official product list for new / missing UINs; refresh app ratings; rebuild | GitHub Action `weekly-refresh.yml` |
| Mon ~10:30 | Research every flagged item, fill missing specs, rotate deep checks, monthly metric refresh; push and republish | Claude scheduled task, runbook `docs/WEEKLY_TASK.md` |

Run the Action by hand from the Actions tab (`workflow_dispatch`).

## Layout
```
data/world.json            built benchmark, all insurers (do not edit; docs/BENCHMARK.md)
data/financials.json       L-form lines of Indian insurers by quarter
data/companies.json        insurer master (names, former names, app ids)
data/products/<id>.json    one catalogue per insurer (schema: docs/SPEC.md)
data/metrics.json          company and industry metrics (docs/METRICS_SPEC.md)
data/reviews.json          ratings, review themes, digital servicing (docs/REVIEWS_SPEC.md)
data/ownership.json        FDI cap timeline, shareholders, foreign partners, ownership events (Ownership tab)
data/changelog.json        launches, withdrawals, flags, metric updates
data/refresh/              state of the automated checks
data/history/ratings.csv   app-rating history
data/dashboard.json        built file the dashboard loads (do not edit)
exports/*.csv              flat tables for Excel / Power BI (do not edit)
scripts/                   build, weekly check, helpers
src/dashboard.html         dashboard source
```

## Local use
```
python3 scripts/build.py && python3 scripts/build_benchmark.py && python3 scripts/build_world.py && python3 scripts/make_site.py
python3 -m http.server 8000      # open http://localhost:8000
python3 scripts/add_products.py <company_id> batch.json   # add or update products
python3 scripts/validate.py data/products/*.json
python3 scripts/backlog.py 25                            # products still missing specs
```

Compiled from public information (insurer product pages and brochures, IRDAI, Life Insurance Council,
Insurance Ombudsman, app stores). Product terms change: confirm against the insurer's current brochure
and policy wording before relying on any figure.
