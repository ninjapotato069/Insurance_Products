#!/usr/bin/env python3
"""World market feed: prices, dividends and financial statements for every listed insurer in data/benchmark/universe.json.

    python3 scripts/world_market.py                      # refresh both files (statements at most every 6 days)
    python3 scripts/world_market.py --force              # refresh statements too
    python3 scripts/world_market.py --from-dir DIR ...    # parse files fetched by fetch-sources.yml instead of the web

Writes
  data/benchmark/auto/world_prices.json        5-year weekly closes (dividend-adjusted), dividends, FX and index series
  data/benchmark/auto/world_fundamentals.json  annual and quarterly statement lines, reporting currency

Source: Yahoo Finance chart and fundamentals-timeseries endpoints. Total revenue, EPS, market value and price ratios are not
returned by that endpoint, so scripts/build_world.py derives them: revenue = total expenses + pre-tax income; market value =
price x shares outstanding.
"""
import argparse
import datetime as dt
import json
import math
import re
import statistics as st
import sys
import time
from pathlib import Path
from urllib.parse import quote, unquote

ROOT = Path(__file__).resolve().parents[1]
AUTO = ROOT / "data" / "benchmark" / "auto"
UNI = ROOT / "data" / "benchmark" / "universe.json"
P_OUT, F_OUT = AUTO / "world_prices.json", AUTO / "world_fundamentals.json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
BASE = "https://query1.finance.yahoo.com"
ANNUAL = ["TotalExpenses", "PretaxIncome", "TaxProvision", "NetIncome", "NetIncomeCommonStockholders", "NormalizedIncome",
          "TotalPremiumsEarned", "NetPolicyholderBenefitsAndClaims", "TotalAssets", "CommonStockEquity", "StockholdersEquity",
          "TotalDebt", "OrdinarySharesNumber", "TangibleBookValue", "InvestmentsAndAdvances", "CashDividendsPaid",
          "CommonStockDividendPaid", "RepurchaseOfCapitalStock", "InterestExpense"]
QUARTERLY = ["TotalExpenses", "PretaxIncome", "NetIncome", "NetIncomeCommonStockholders", "TotalPremiumsEarned", "TotalAssets",
             "CommonStockEquity", "TotalDebt", "OrdinarySharesNumber"]
TRAILING = ["NetIncome", "NetIncomeCommonStockholders"]
TYPES = ["annual" + x for x in ANNUAL] + ["quarterly" + x for x in QUARTERLY] + ["trailing" + x for x in TRAILING]


def fin_url(s):
    return (f"{BASE}/ws/fundamentals-timeseries/v1/finance/timeseries/{quote(s)}?symbol={quote(s)}&type={','.join(TYPES)}"
            f"&period1=493590046&period2={int(time.time())}&merge=false&padTimeSeries=false&lang=en-US&region=US")


def px_url(s):
    return f"{BASE}/v8/finance/chart/{quote(s)}?range=5y&interval=1wk&events=div%2Csplit"


def sig(x, n=5):
    return None if x is None else float(f"{x:.{n}g}")


def parse_fin(js):
    out, cur = {}, None
    for r in (js.get("timeseries", {}).get("result") or []):
        t = r["meta"]["type"][0]
        rows = {}
        for x in r.get(t) or []:
            if x and x.get("reportedValue") and x["reportedValue"].get("raw") is not None:
                rows[x["asOfDate"]] = x["reportedValue"]["raw"]
                if x.get("currencyCode") and "Shares" not in t:
                    cur = x["currencyCode"]
        if rows:
            out[t] = dict(sorted(rows.items()))
    return {"currency": cur, "lines": out} if out else None


def parse_px(js):
    r = js["chart"]["result"][0]
    m, ts = r["meta"], r.get("timestamp") or []
    cl = (r.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
    adj = (r.get("indicators", {}).get("adjclose") or [{}])[0].get("adjclose") or cl
    pts = [(dt.datetime.fromtimestamp(t, dt.timezone.utc).date().isoformat(), sig(c), sig(a)) for t, c, a in zip(ts, cl, adj) if c]
    if not pts:
        return None
    div = [[dt.datetime.fromtimestamp(int(v["date"]), dt.timezone.utc).date().isoformat(), sig(v["amount"])]
           for v in ((r.get("events") or {}).get("dividends") or {}).values()]
    asof = dt.datetime.fromtimestamp(m["regularMarketTime"], dt.timezone.utc).date().isoformat() if m.get("regularMarketTime") else pts[-1][0]
    price = m.get("regularMarketPrice")
    if asof < pts[-1][0]:                                # quote header older than the last weekly bar: trust the bar
        asof, price = pts[-1][0], pts[-1][1]
    return {"cur": m.get("currency"), "price": price, "as_of": asof, "hi52": m.get("fiftyTwoWeekHigh"),
            "lo52": m.get("fiftyTwoWeekLow"), "d": [p[0] for p in pts], "a": [p[2] for p in pts], "div": sorted(div)}


def pack(series):
    """Weekly dates repeat across symbols: keep each distinct axis once."""
    axes, seen, out = [], {}, {}
    for s, r in series.items():
        k = "|".join(r["d"])
        if k not in seen:
            seen[k] = len(axes); axes.append(r["d"])
        out[s] = {**{x: y for x, y in r.items() if x != "d"}, "x": seen[k]}
    return {"axes": axes, "series": out}


def unpack(p):
    return {s: {**{k: v for k, v in r.items() if k != "x"}, "d": p["axes"][r["x"]]} for s, r in (p.get("series") or {}).items()}


def despike(a, k=6, floor=0.035, cap=0.06):
    """Replace currency prints that sit far from the median of the surrounding weeks. Yahoo's rand and Canadian dollar
    series carry single bad weekly closes of up to 30%."""
    out = list(a)
    for i, x in enumerate(a):
        w = a[max(0, i - k):i + k + 1]
        m = st.median(w)
        mad = st.median(abs(math.log(y / m)) for y in w) * 1.4826
        if abs(math.log(x / m)) > max(floor, min(4 * mad, cap)):
            out[i] = m
    return out


def rescale(a):
    """Undo single closes quoted in the major unit (rand) inside a series in the minor unit (cents)."""
    out = list(a)
    for i in range(1, len(a) - 1):
        q = (a[i - 1] * a[i + 1]) ** 0.5 / a[i]
        for f in (100, 0.01):
            if 0.7 < q / f < 1.4:
                out[i] = a[i] * f
    return out


def jload(p, default):
    return json.loads(p.read_text()) if p.exists() else default


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from-dir", nargs="*", default=[])
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    u = json.loads(UNI.read_text())
    syms = [x["symbol"] for x in u["international"] if x.get("symbol")] + [x["symbol"] for x in u["india_listed"].values()]
    extra = list(u["indices"]) + [c + "=X" for c in u["fx"]]
    P0, F = jload(P_OUT, {}), jload(F_OUT, {"companies": {}})
    P = {"updated": P0.get("updated"), "series": unpack(P0)}
    today = dt.date.today().isoformat()
    np = nf = 0
    if a.from_dir:
        for d in a.from_dir:
            for x in json.loads((Path(d) / "index.json").read_text()):
                m = re.search(r"/(chart|timeseries)/([^?]+)\?", x["url"])
                if not m or x.get("status") != 200:
                    continue
                s, js = unquote(m.group(2)), json.loads((Path(d) / x["file"]).read_text())
                if m.group(1) == "chart" and s in syms + extra:
                    P["series"][s] = parse_px(js); np += 1
                elif m.group(1) == "timeseries" and s in syms:
                    F["companies"][s] = parse_fin(js); nf += 1
        P["updated"] = F["updated"] = today
    else:
        import requests
        s = requests.Session()
        s.headers["User-Agent"] = UA

        def get(url):
            for k in range(3):
                try:
                    r = s.get(url, timeout=40)
                    if r.status_code == 200:
                        return r.json()
                except (requests.RequestException, ValueError):
                    pass
                time.sleep(2 * (k + 1))
            return None
        for y in syms + extra:
            js = get(px_url(y))
            try:
                rec = parse_px(js) if js else None
            except (KeyError, TypeError, IndexError):
                rec = None
            if rec:                                  # keep the last good series when a symbol fails
                P["series"][y] = rec; np += 1
            time.sleep(0.4)
        if np:
            P["updated"] = today
        stale = (dt.date.today() - dt.date.fromisoformat(F.get("updated") or "2000-01-01")).days >= 6
        if a.force or stale:
            for y in syms:
                js = get(fin_url(y))
                rec = parse_fin(js) if js else None
                if rec:
                    F["companies"][y] = rec; nf += 1
                time.sleep(0.4)
            if nf:
                F["updated"] = today
    P["source"] = F["source"] = "Yahoo Finance"
    AUTO.mkdir(parents=True, exist_ok=True)
    P_OUT.write_text(json.dumps({"updated": P["updated"], "source": P["source"], **pack(P["series"])}, separators=(",", ":")))
    F_OUT.write_text(json.dumps(F, separators=(",", ":")))
    print(f"world market: {np} price series, {nf} statement sets")
    old = [f"{s} ({r['as_of']})" for s, r in P["series"].items() if r and r["as_of"] < (dt.date.today() - dt.timedelta(days=12)).isoformat()]
    short = [s for s, r in P["series"].items() if s in syms and len(r["d"]) < 40]
    if old or short:                                     # usually a renamed ticker: fix it in universe.json
        print("CHECK TICKERS  no recent price:", ", ".join(old) or "none", "| short history:", ", ".join(short) or "none")


if __name__ == "__main__":
    sys.exit(main())
