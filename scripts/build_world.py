#!/usr/bin/env python3
"""Build data/world.json: Indian and international life insurers on one ledger.

Inputs
  data/benchmark/universe.json                  international universe, tickers, notes
  data/benchmark/dimensions.json                dimensions and KPI definitions; India KPI -> dimension map
  data/benchmark/auto/world_prices.json         weekly prices, dividends, FX, indices   (scripts/world_market.py)
  data/benchmark/auto/world_fundamentals.json   annual and quarterly statements          (scripts/world_market.py)
  data/benchmark/world_research.json            company-reported life metrics, collected by hand, each with a source
  data/benchmark/macro.json                     bond yields, inflation, income per head
  data/financials.json                          Indian public disclosures, L-forms        (scripts/parse_disclosures.py)
  data/benchmark/sources/irdai_handbook_*.json  ten-year Indian series
  data/benchmark.json, data/dashboard.json, data/metrics.json, data/ownership.json

Three tiers of comparability travel with every KPI:
  A  one formula applied by this script to every insurer's statements and prices
  B  the insurer's own published figure for the same concept (NBV margin, return on embedded value ...)
  C  a home-market rule (solvency) or an accounting-dependent line; shown, never scored
  I  Indian insurers only
"""
import csv
import datetime as dt
import json
import math
import statistics as st
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
B = ROOT / "data" / "benchmark"
sys.path.insert(0, str(ROOT / "scripts"))
from world_market import despike, rescale, unpack  # noqa: E402

OUT = ROOT / "data" / "world.json"
MIN_SOLV = {"IRDAI": 150.0}      # regulator's minimum, % (every other regime here intervenes at 100%)


def jload(p, d=None):
    return json.loads(Path(p).read_text(encoding="utf-8")) if Path(p).exists() else d


def sg(x, n=5):
    if x is None or isinstance(x, bool) or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return None
    if isinstance(x, int) and abs(x) < 10 ** 7:
        return x
    v = float(f"{x:.{n}g}")
    return int(v) if v == int(v) and abs(v) < 1e15 else v


def period(d, months=12):
    y, m = int(d[:4]), int(d[5:7])
    if months == 12:
        return f"FY{y}" if m == 12 else (f"FY{y-1}-{str(y)[2:]}" if m == 3 else f"FY to {dt.date(y, m, 1):%b %Y}")
    return f"{dt.date(y, m, 1):%b %Y}"


def dlabel(d):
    return f"{int(d[8:10])} {dt.date.fromisoformat(d):%b %Y}"


def main():
    U, D = jload(B / "universe.json"), jload(B / "dimensions.json")
    P = unpack(jload(B / "auto" / "world_prices.json"))
    F = jload(B / "auto" / "world_fundamentals.json")["companies"]
    R, M = jload(B / "world_research.json"), jload(B / "macro.json")
    LF = (jload(ROOT / "data" / "financials.json") or {"companies": {}})["companies"]
    hbf = sorted((B / "sources").glob("irdai_handbook_*.json"))
    HB = (jload(hbf[-1]) if hbf else {"companies": {}})["companies"]
    IND, DASH = jload(ROOT / "data" / "benchmark.json"), jload(ROOT / "data" / "dashboard.json")
    MET, OWN = jload(ROOT / "data" / "metrics.json")["companies"], jload(ROOT / "data" / "ownership.json")["companies"]
    today = dt.date.today()

    # ---------- sources ----------
    SRC, SIX = [], {}

    def src(title, url=None):
        k = (title, url)
        if k not in SIX:
            SIX[k] = len(SRC)
            SRC.append([title, url])
        return SIX[k]

    def rsrc(key):
        s = R["sources"][key]
        return src(s["title"], s["url"])
    S_STAT = src("Company statements via Yahoo Finance; ratios computed by this project", "https://finance.yahoo.com/")
    S_PX = src("Exchange prices via Yahoo Finance; returns computed by this project", "https://finance.yahoo.com/")
    S_HB = src("IRDAI Handbook on Indian Insurance Statistics", "https://irdai.gov.in/handbook-of-indian-insurance")
    S_LF = src("Insurer public disclosures, IRDAI L-forms", "https://www.lifeinscouncil.org/industry%20information/Public_Disclosures.aspx")

    # ---------- currency ----------
    fx = {"USD": [("2000-01-01", 1.0)]}
    for c in U["fx"]:
        r = P.get(c + "=X")
        if r:
            fx[c] = list(zip(r["d"], despike(r["a"])))
    for r in P.values():
        r["a"] = rescale(r["a"])

    def major(cur):
        return {"GBp": "GBP", "ZAc": "ZAR"}.get(cur, cur)

    def rate(cur, date="2999"):
        s = fx[major(cur)]
        v = s[0][1]
        for d, x in s:
            if d > date:
                break
            v = x
        return v

    def avg_rate(cur, end, months=12):
        s = fx[major(cur)]
        if len(s) == 1:
            return s[0][1]
        e = dt.date.fromisoformat(end)
        b = (e - dt.timedelta(days=int(30.44 * months))).isoformat()
        w = [x for d, x in s if b < d <= end]
        return sum(w) / len(w) if w else rate(cur, end)

    V, IR = {}, {}       # values; rupees per US dollar on the same date or over the same year, so rupee figures match the filings

    def put(k, cid, v, p, s, note=None, nd=5, ir=None):
        v = sg(v, nd)
        if v is None or k in (U["notes"].get(cid) or {}).get("skip", ()):       # mergers and disposals: not like for like
            return
        if ir:
            IR.setdefault(k, {})[cid] = sg(ir, 4)
        rec = [v, p, s]
        if note:
            rec.append(note)
        V.setdefault(k, {})[cid] = rec

    def cagr(a, b, n):
        return ((b / a) ** (1 / n) - 1) * 100 if a and b and a > 0 and b > 0 and n else None

    # ---------- companies ----------
    cos, bcos = [], {c["id"]: c for c in IND["companies"]}
    for x in U["international"]:
        cos.append({"id": x["id"], "n": x["name"], "s": x["short"], "cc": x["iso3"], "r": x["region"], "hq": x["hq"], "k": x["kind"],
                    "o": x["own"], "sym": x["symbol"], "ix": x["index"], "il": x["india_link"],
                    "ev": (U["notes"].get(x["id"]) or {}).get("event")})
    for c in DASH["companies"]:
        il = U["india_listed"].get(c["id"])
        b = bcos.get(c["id"], {})
        cos.append({"id": c["id"], "n": c.get("name"), "s": c.get("short") or c.get("name"), "cc": "IND", "r": "India", "hq": c.get("hq_city"),
                    "k": "life", "o": "listed" if il else ("state" if c["id"] == "indiapost" else "unlisted"), "sym": il and il["symbol"],
                    "ix": il and il["index"], "via": il and il["via"], "tier": b.get("tier"), "model": b.get("model"), "sec": b.get("sector")})
    BY = {c["id"]: c for c in cos}
    for cid, nt in U["notes"].items():                  # bonus issues Yahoo has not carried back through prices and share counts
        b, sym = nt.get("bonus"), BY[cid].get("sym") if cid in BY else None
        if b and sym in P:
            f, r = b["factor"], P[sym]
            r["a"] = [a / f if d < b["before"] else a for d, a in zip(r["d"], r["a"])]
            r["div"] = [[d, a / f if d < b["before"] else a] for d, a in r["div"]]
            for k in ("annualOrdinarySharesNumber", "quarterlyOrdinarySharesNumber"):
                ln = F[sym]["lines"].get(k, {})
                F[sym]["lines"][k] = {d: v * f if d < b["before"] else v for d, v in ln.items()}
        if nt.get("skip_score") and cid in BY:
            BY[cid]["ns"] = nt["why"]
    skip_prod = {k for k, v in U["notes"].items() if v.get("skip_productivity")}
    res = R["companies"]

    def rv(cid, k):
        return ((res.get(cid) or {}).get("values") or {}).get(k)

    FIN, LAT = {}, {}      # statement series for the page; latest equity, profit and shares per insurer

    # ---------- statements: listed insurers ----------
    for c in cos:
        cid, sym = c["id"], c["sym"]
        f = F.get(sym) if sym else None
        if not f or (c["cc"] == "IND" and c.get("via")):
            continue
        cur, L = f["currency"], f["lines"]
        nf = (U["notes"].get(cid) or {}).get("ni_field", "NetIncomeCommonStockholders")
        A = {"assets": L.get("annualTotalAssets", {}), "equity": L.get("annualCommonStockEquity") or L.get("annualStockholdersEquity", {}),
             "ni": L.get("annual" + nf, {}), "pbt": L.get("annualPretaxIncome", {}), "exp": L.get("annualTotalExpenses", {}),
             "debt": L.get("annualTotalDebt", {}), "sh": L.get("annualOrdinarySharesNumber", {}), "prem": L.get("annualTotalPremiumsEarned", {}),
             "ben": L.get("annualNetPolicyholderBenefitsAndClaims", {}), "div": L.get("annualCashDividendsPaid", {}), "bb": L.get("annualRepurchaseOfCapitalStock", {})}
        A["rev"] = {d: A["exp"][d] + A["pbt"][d] for d in A["exp"] if d in A["pbt"]}
        Q = {"assets": L.get("quarterlyTotalAssets", {}), "equity": L.get("quarterlyCommonStockEquity", {}), "ni": L.get("quarterly" + nf, {}),
             "pbt": L.get("quarterlyPretaxIncome", {}), "exp": L.get("quarterlyTotalExpenses", {}), "prem": L.get("quarterlyTotalPremiumsEarned", {}),
             "sh": L.get("quarterlyOrdinarySharesNumber", {})}
        Q["rev"] = {d: Q["exp"][d] + Q["pbt"][d] for d in Q["exp"] if d in Q["pbt"]}
        ys = sorted(d for d in A["assets"] if d in A["equity"])
        if not ys:
            continue
        y0 = ys[-1]
        yb = [d for d in ys if d <= y0]
        prev = yb[-2] if len(yb) > 1 else None
        p3 = next((d for d in yb if d[:4] == str(int(y0[:4]) - 3) and d[5:] == y0[5:]), None)
        per = period(y0)
        ps = f"{period(p3)} to {per}" if p3 else per
        put("w_assets", cid, A["assets"][y0] / rate(cur, y0) / 1e6, dlabel(y0), S_STAT, ir=rate("INR", y0))
        put("w_equity", cid, A["equity"][y0] / rate(cur, y0) / 1e6, dlabel(y0), S_STAT, ir=rate("INR", y0))
        if y0 in A["rev"] and A["rev"][y0] > 0:
            put("w_rev", cid, A["rev"][y0] / avg_rate(cur, y0) / 1e6, per, S_STAT, ir=avg_rate("INR", y0))
        # latest twelve months of profit
        qn, ttm, ttm_p = sorted(Q["ni"]), None, None
        last4 = qn[-4:]
        if len(last4) == 4 and (dt.date.fromisoformat(last4[-1]) - dt.date.fromisoformat(last4[0])).days < 290 and last4[-1] >= y0:
            ttm, ttm_p = sum(Q["ni"][d] for d in last4), last4[-1]
        else:
            tr = L.get("trailing" + nf, {})
            if tr and max(tr) > y0:
                ttm_p = max(tr)
                ttm = tr[ttm_p]
        if ttm is None and y0 in A["ni"]:
            ttm, ttm_p = A["ni"][y0], y0
        eq = {**A["equity"], **Q["equity"]}
        eqd = max(eq)
        shd = {**A["sh"], **Q["sh"]}
        LAT[cid] = {"cur": cur, "eq": eq[eqd], "eqd": eqd, "ttm": ttm, "ttm_p": ttm_p, "sh": shd[max(shd)] if shd else None, "A": A, "y0": y0, "p3": p3, "eqs": eq, "shs": shd}
        if ttm is not None:
            put("w_ni", cid, ttm / avg_rate(cur, ttm_p) / 1e6, f"12 months to {period(ttm_p, 0)}", S_STAT, ir=avg_rate("INR", ttm_p))
        if qn:
            d1 = qn[-1]
            d0 = f"{int(d1[:4]) - 1}{d1[4:]}"
            if Q["ni"].get(d0) and Q["ni"][d0] > 0:
                g = (Q["ni"][d1] / Q["ni"][d0] - 1) * 100
                put("w_ni_q", cid, max(min(g, 300), -300), f"quarter to {period(d1, 0)}", S_STAT, "capped at 300%" if abs(g) > 300 else None, 4)

        def roe_y(d):
            i = yb.index(d)
            if i == 0 or d not in A["ni"]:
                return None
            e0, e1 = A["equity"][yb[i - 1]], A["equity"][d]
            return A["ni"][d] / ((e0 + e1) / 2) * 100 if e0 > 0 and e1 > 0 else None
        roes = [x for x in (roe_y(d) for d in yb[1:]) if x is not None]
        r0 = roe_y(y0)
        thin = A["equity"][y0] / A["assets"][y0] < 0.005
        nt = None
        if r0 is not None and abs(r0) < 100 and not thin:                     # equity under 0.5% of assets makes the ratio meaningless
            put("w_roe", cid, r0, per, S_STAT, nt, 4)
            if len(roes) >= 3:
                put("w_roe_min", cid, min(roes), f"3 years to {per}", S_STAT, None, 4)
        e1y = (dt.date.fromisoformat(eqd) - dt.timedelta(days=330)).isoformat()
        old = [d for d in eq if d <= e1y]
        if ttm is not None and old and eq[max(old)] > 0 and eq[eqd] > 0:
            rt = ttm / ((eq[eqd] + eq[max(old)]) / 2) * 100
            if abs(rt) < 100 and not thin:
                put("w_roe_ttm", cid, rt, f"12 months to {period(ttm_p, 0)}", S_STAT, nt, 4)
        if prev and y0 in A["ni"]:
            aa, ae = (A["assets"][y0] + A["assets"][prev]) / 2, (A["equity"][y0] + A["equity"][prev]) / 2
            put("w_roa", cid, A["ni"][y0] / aa * 100, per, S_STAT, None, 3)
            if ae > 0 and y0 in A["rev"] and A["rev"][y0] > 0:
                put("w_npm", cid, A["ni"][y0] / A["rev"][y0] * 100, per, S_STAT, None, 4)
                put("w_turn", cid, A["rev"][y0] / aa * 100, per, S_STAT, None, 4)
                put("w_lev", cid, aa / ae, per, S_STAT, None, 4)
            if A["ni"].get(prev) and A["ni"][prev] > 0:
                g = (A["ni"][y0] / A["ni"][prev] - 1) * 100
                put("w_ni_g", cid, max(min(g, 300), -300), per, S_STAT, "capped at 300%" if abs(g) > 300 else None, 4)
        if p3:
            g = cagr(A["assets"][p3], A["assets"][y0], 3)
            put("w_assets_g", cid, g, ps, S_STAT, "in reporting currency", 4)
            cpi = M["countries"].get(c["cc"], {}).get("cpi")
            if g is not None and cpi:
                put("w_assets_rg", cid, ((1 + g / 100) / (1 + cpi[0] / 100) - 1) * 100, ps, S_STAT, f"after {cpi[1]} inflation of {cpi[0]}%", 4)
            put("w_ni_g3", cid, cagr(A["ni"].get(p3), A["ni"].get(y0), 3), ps, S_STAT, "in reporting currency", 4)
        put("w_eqa", cid, A["equity"][y0] / A["assets"][y0] * 100, dlabel(y0), S_STAT, None, 4)
        if y0 in A["debt"] and A["equity"][y0] > 0:
            put("w_debt", cid, A["debt"][y0] / (A["debt"][y0] + A["equity"][y0]) * 100, dlabel(y0), S_STAT, None, 4)
        n3 = [d for d in yb[-3:] if d in A["ni"]]
        ret = sum(-(A["div"].get(d, 0) or 0) - (A["bb"].get(d, 0) or 0) for d in n3)
        if len(n3) == 3 and all(d in A["div"] for d in n3) and sum(A["ni"][d] for d in n3) > 0:
            put("w_payout", cid, ret / sum(A["ni"][d] for d in n3) * 100, f"3 years to {per}", S_STAT, None, 4)
        FIN[cid] = {"cur": cur, "u": 1e6, "y": yb, "a": {k: [sg(A[k].get(d) / 1e6) if A[k].get(d) is not None else None for d in yb] for k in ("rev", "prem", "ben", "pbt", "ni", "assets", "equity", "debt", "div", "bb")}}
        qd = sorted(set(Q["ni"]) | set(Q["equity"]))
        if len(qd) >= 2:
            FIN[cid]["q"] = qd
            FIN[cid]["b"] = {k: [sg(Q[k].get(d) / 1e6) if Q[k].get(d) is not None else None for d in qd] for k in ("rev", "prem", "pbt", "ni", "assets", "equity")}

    # ---------- statements: insurers without a listing ----------
    for cid, s in R["statements"].items():
        cur, y0, sr, nt = s["cur"], s["fy"], rsrc(s["src"]), s.get("eq_note")
        if s.get("assets"):
            put("w_assets", cid, s["assets"] / rate(cur, y0), dlabel(y0), sr, ir=rate("INR", y0))
        if s.get("equity"):
            put("w_equity", cid, s["equity"] / rate(cur, y0), dlabel(y0), sr, nt, ir=rate("INR", y0))
        if s.get("assets") and s.get("equity"):
            put("w_eqa", cid, s["equity"] / s["assets"] * 100, dlabel(y0), sr, nt, 4)
        if s.get("ni"):
            put("w_ni", cid, s["ni"] / avg_rate(cur, y0), period(y0), sr, ir=avg_rate("INR", y0))
        if s.get("ni") and s.get("equity") and s.get("equity_p") and BY[cid]["o"] != "mutual":
            r0 = s["ni"] / ((s["equity"] + s["equity_p"]) / 2) * 100
            put("w_roe", cid, r0, period(y0), sr, None, 4)

    # ---------- statements: Indian insurers from L-forms and the IRDAI Handbook (Rs crore) ----------
    icr = 10.0                                             # Rs crore -> Rs million
    icpi = M["countries"]["IND"]["cpi"]
    for c in cos:
        cid = c["id"]
        if c["cc"] != "IND" or cid in FIN:
            continue
        h, lf = HB.get(cid, {}), (LF.get(cid) or {}).get("periods", {})
        lsrc = (LF.get(cid) or {}).get("sources", {})
        nw = {f"{y}-03-31": v / 100 for y, v in (h.get("net_worth_lakh") or {}).items()}
        ni = {f"{int(y[:4]) + 1}-03-31": v / 100 for y, v in (h.get("pat_lakh") or {}).items()}
        aum = {f"{y}-03-31": v for y, v in (h.get("aum_cr") or {}).items()}
        prem = {f"{int(y[:4]) + 1}-03-31": v for y, v in (h.get("total_premium_cr") or {}).items()}
        sh_, sl = S_HB, src("Public disclosure, FY2025-26 (IRDAI L-forms)", lsrc.get("FY26") or lsrc.get("Q4 FY26")) if lf.get("FY26") else S_LF
        x = lf.get("FY26") or {}
        y26 = "2026-03-31"
        for dst, k in ((nw, "bs_net_worth"), (ni, "pat"), (prem, "gwp"), (aum, "aum")):
            if x.get(k) is not None and not (cid == "indusindnippon" and k == "pat"):
                dst[y26] = x[k]
        ys = sorted(set(nw) & set(ni))
        if not ys:
            continue
        y0 = ys[-1]
        s0 = sl if y0 == y26 else sh_
        prev = f"{int(y0[:4]) - 1}-03-31"
        p3 = f"{int(y0[:4]) - 3}-03-31"
        per = period(y0)
        tot = x.get("bs_bs_total") if y0 == y26 and x.get("bs_bs_total") and x["bs_bs_total"] > 0.9 * (x.get("aum") or 0) else None
        asv, an = (tot, None) if tot else (aum.get(y0), "assets under management used for total assets")
        if asv:
            put("w_assets", cid, asv * icr / rate("INR", y0), dlabel(y0), s0, an, ir=rate("INR", y0))
            put("w_eqa", cid, nw[y0] / asv * 100, dlabel(y0), s0, an, 4)
        put("w_equity", cid, nw[y0] * icr / rate("INR", y0), dlabel(y0), s0, ir=rate("INR", y0))
        q = lf.get("H1 FY27") or {}
        ttm, tp = ni[y0], y0
        if y0 == y26 and q.get("pat") is not None and (lf.get("H1 FY26") or {}).get("pat") is not None:
            ttm, tp = ni[y0] + q["pat"] - lf["H1 FY26"]["pat"], "2026-09-30"
        put("w_ni", cid, ttm * icr / avg_rate("INR", tp), f"12 months to {period(tp, 0)}", s0, ir=avg_rate("INR", tp))
        if prev in nw and nw[prev] + nw[y0] > 0:
            r0 = ni[y0] / ((nw[prev] + nw[y0]) / 2) * 100
            put("w_roe", cid, r0, per, s0, None, 4)
            rs = [ni[d] / ((nw[d] + nw[f"{int(d[:4]) - 1}-03-31"]) / 2) * 100 for d in ys[-3:] if f"{int(d[:4]) - 1}-03-31" in nw]
            if len(rs) >= 3:
                put("w_roe_min", cid, min(rs), f"3 years to {per}", s0, None, 4)
        if asv and aum.get(prev):
            put("w_roa", cid, ni[y0] / ((asv + aum[prev]) / 2) * 100, per, s0, None, 3)
        if ni.get(prev) and ni[prev] > 0:
            g = (ni[y0] / ni[prev] - 1) * 100
            put("w_ni_g", cid, max(min(g, 300), -300), per, s0, None, 4)
        if aum.get(p3) and aum.get(y0) and cid not in ("lic", "icici"):
            g = cagr(aum[p3], aum[y0], 3)
            if g is not None and g < 150:
                put("w_assets_g", cid, g, f"{period(p3)} to {per}", s0, "assets under management", 4)
                put("w_assets_rg", cid, ((1 + g / 100) / (1 + icpi[0] / 100) - 1) * 100, f"{period(p3)} to {per}", s0, f"after {icpi[1]} inflation of {icpi[0]}%", 4)
        put("w_ni_g3", cid, cagr(ni.get(p3), ni.get(y0), 3), f"{period(p3)} to {per}", s0, None, 4)
        if x.get("bs_borrowings") is not None and nw[y0] > 0 and y0 == y26:
            put("w_debt", cid, x["bs_borrowings"] / (x["bs_borrowings"] + nw[y0]) * 100, dlabel(y0), s0, None, 4)
        yy = [d for d in ys if d >= f"{int(y0[:4]) - 4}-03-31"]
        FIN[cid] = {"cur": "INR", "u": 1e6, "y": yy, "a": {"prem": [sg(prem[d] * icr) if d in prem else None for d in yy], "ni": [sg(ni[d] * icr) for d in yy],
                    "assets": [sg(aum[d] * icr) if d in aum else None for d in yy], "equity": [sg(nw[d] * icr) for d in yy]}, "n": "Premium is gross written premium; assets are assets under management."}
        LAT[cid] = {"cur": "INR"}

    for cid, x in LF.items():
        a1, a0 = (x["periods"].get(q, {}).get("pat") for q in ("H1 FY27", "H1 FY26"))
        if a1 is not None and a0 and a0 > 0 and cid in BY and cid not in V.get("w_ni_q", {}):
            g = (a1 / a0 - 1) * 100
            put("w_ni_q", cid, max(min(g, 300), -300), "half year to Sep 2026", src("Public disclosure, H1 FY27 (IRDAI L-forms)", x["sources"].get("H1 FY27") or x["sources"].get("Q2 FY27")),
                "capped at 300%" if abs(g) > 300 else None, 4)

    # ---------- return on equity over the latest twelve months, and its margin over the government bond ----------
    for cid, x in LF.items():
        if cid not in BY or cid in V["w_roe_ttm"]:
            continue
        g = lambda q, k: (x["periods"].get(q) or {}).get(k)                                    # noqa: E731
        e1, e0, f, h1, h0 = g("Q2 FY27", "bs_net_worth"), g("Q2 FY26", "bs_net_worth"), g("FY26", "pat"), g("H1 FY27", "pat"), g("H1 FY26", "pat")
        if None not in (e1, e0, f, h1, h0) and e1 > 0 and e0 > 0 and cid != "indusindnippon":
            put("w_roe_ttm", cid, (f + h1 - h0) / ((e1 + e0) / 2) * 100, "12 months to Sep 2026",
                src("Public disclosure, H1 FY27 (IRDAI L-forms)", x["sources"].get("H1 FY27") or x["sources"].get("Q2 FY27")), None, 4)
    for cid, r in V["w_roe"].items():
        V["w_roe_ttm"].setdefault(cid, list(r))                                                # nothing newer than the last year
    for cid, r in V["w_roe_ttm"].items():
        cur = "INR" if BY[cid]["cc"] == "IND" else major(LAT[cid]["cur"]) if cid in LAT else R["statements"][cid]["cur"]
        cc = M["yield_by_currency"][cur]
        y10 = M["countries"][cc]["y10"][0]
        put("w_spread", cid, r[0] - y10, r[1], r[2], f"10-year yield used: {y10}% ({cc})", 4)

    # ---------- company-reported life metrics ----------
    fyrate = {}
    MAPR = {"nbv_g": "w_nbv_g", "nbv_m": "w_nbv_m", "nbv_mpv": "w_nbv_mpv", "nbv_ytd_g": "w_nbv_ytd", "ev_g": "w_ev_g", "roev": "w_roev", "op_g": "w_op_g",
            "op_roe": "w_op_roe", "p13": "w_p13", "p25": "w_p25", "agents": "w_agents", "cust_m": "w_cust"}
    for cid, r in res.items():
        if cid not in BY:
            continue
        cur = r.get("cur")
        unit, cur = (10.0, "INR") if cur == "INRcr" else (1.0, cur)

        def end_of(p):
            """'FY2025' | 'FY2025-26' | 'FY to Mar 2026' | '31 Dec 2025' -> ISO date"""
            for fm in ("%d %b %Y",):
                try:
                    return dt.datetime.strptime(p, fm).date().isoformat()
                except ValueError:
                    pass
            if p.startswith("FY to "):
                d = dt.datetime.strptime(p[6:], "%b %Y")
                return (dt.date(d.year + (d.month == 12), d.month % 12 + 1, 1) - dt.timedelta(days=1)).isoformat()
            if p.startswith("FY") and "-" in p:
                return f"{int(p[2:6]) + 1}-03-31"
            if p.startswith("FY"):
                return f"{p[2:6]}-12-31"
            return y_last
        y_last = "2025-12-31"
        for k, x in r["values"].items():
            v, p, s, n = x[0], x[1], rsrc(x[2]), x[3]
            if k in MAPR:
                put(MAPR[k], cid, v, p, s, n)
            elif k == "nbv":
                put("w_nbv", cid, v * unit / avg_rate(cur, end_of(p)), p, s, n, ir=avg_rate("INR", end_of(p)))
            elif k == "ev":
                put("w_ev", cid, v * unit / rate(cur, end_of(p)), p, s, n, ir=rate("INR", end_of(p)))
            elif k == "ape":
                put("w_ape", cid, v * unit / avg_rate(cur, end_of(p)), p, s, n, ir=avg_rate("INR", end_of(p)))
            elif k == "op":
                put("w_op", cid, v * unit / avg_rate(cur, end_of(p)), p, s, n, ir=avg_rate("INR", end_of(p)))
            elif k == "csm":
                put("w_csm", cid, v * unit / rate(cur, end_of(p)), p, s, n, ir=rate("INR", end_of(p)))
            elif k == "emp":
                put("w_emp", cid, v, p, s, n)
            elif k == "solv":
                reg = "IRDAI" if BY[cid]["cc"] == "IND" else (n or "")
                put("w_solv", cid, v, p, s, n)
                if "RBC" not in reg:                       # US RBC multiples follow a different scale
                    put("w_cover", cid, v / MIN_SOLV.get(reg, 100.0), p, s, f"{n}; regulator's minimum {int(MIN_SOLV.get(reg, 100))}%", 3)
        nb, ev, eg = r["values"].get("nbv"), r["values"].get("ev"), r["values"].get("ev_g")
        if nb and ev and eg:
            put("w_nbv_ev", cid, nb[0] / (ev[0] / (1 + eg[0] / 100)) * 100, nb[1], rsrc(nb[2]), "computed: NBV / opening EV", 3)
        ag = r["values"].get("agents")
    # Indian insurers: solvency, persistency and agents from the newest official source
    for c in cos:
        cid = c["id"]
        if c["cc"] != "IND":
            continue
        lf, ls = (LF.get(cid) or {}).get("periods", {}), (LF.get(cid) or {}).get("sources", {})
        for q, lab in (("Q2 FY27", "30 Sep 2026"), ("Q1 FY27", "30 Jun 2026"), ("Q4 FY26", "31 Mar 2026")):
            v = (lf.get(q) or {}).get("solvency_ratio")
            if v and cid not in V.get("w_solv", {}):
                s = src(f"Public disclosure, {lab} (IRDAI L-forms)", ls.get(q))
                put("w_solv", cid, v, lab, s, "IRDAI")
                put("w_cover", cid, v / 150, lab, s, "IRDAI; regulator's minimum 150%", 3)
        if cid not in V.get("w_solv", {}):
            so = HB.get(cid, {}).get("solvency") or {}
            if so:
                k = list(so)[-1]
                put("w_solv", cid, so[k] * 100, k, S_HB, "IRDAI")
                put("w_cover", cid, so[k] / 1.5, k, S_HB, "IRDAI; regulator's minimum 150%", 3)
        m = (MET.get(cid) or {}).get("metrics", {})
        fy, small = lf.get("FY26") or {}, cid in ("acko", "creditaccess")      # first books are too young to compare
        for fk, k in (("persist13_prem", "w_p13"), ("persist25_prem", "w_p25"), ("persist61_prem", "w_p61")):
            if fy.get(fk) and not small:
                put(k, cid, fy[fk], "FY2025-26", src("Public disclosure, FY2025-26 (IRDAI L-forms)", ls.get("FY26")), "by premium")
        for mk, k in (("persistency_13m_pct", "w_p13"), ("persistency_61m_pct", "w_p61")):
            x = m.get(mk)
            if x and x.get("value") is not None and not fy.get({"w_p13": "persist13_prem", "w_p61": "persist61_prem"}[k]):
                put(k, cid, x["value"], x["period"], src("Persistency, FY2025-26 disclosures", x.get("source")), "by premium")
        if (HB.get(cid, {}).get("individual_agents") or {}).get("2025"):
            put("w_agents", cid, int(HB[cid]["individual_agents"]["2025"]), "31 Mar 2025", S_HB)
    ag_ok = {"pingan", "chinalife", "cpic", "nci", "taiping", "aia", "fwd"}
    for cid, x in V.get("w_agents", {}).items():
        n = V.get("w_nbv", {}).get(cid)
        if n and x[0] > 1000 and (cid in ag_ok or BY[cid]["cc"] == "IND"):
            put("w_nbv_agent", cid, n[0] * 1e6 / x[0], n[1], n[2], "total NBV over agents; bank and other sales are in the numerator", 4, ir=IR["w_nbv"][cid])

    # ---------- productivity ----------
    for cid, x in list(V.get("w_emp", {}).items()):
        if cid in skip_prod:
            continue
        n, note = x[0], None
        ft = rv(cid, "emp_ft")
        if ft:
            n, note = ft[0], "full-time staff basis (30 Sep 2025)"
        if n < 200:
            continue
        ni, ass = V["w_ni"].get(cid), V["w_assets"].get(cid)
        if ni:
            put("w_ni_emp", cid, ni[0] * 1000 / n, ni[1], ni[2], note, 4, ir=IR["w_ni"][cid])
        if ass:
            put("w_as_emp", cid, ass[0] / n, ass[1], ass[2], note, 4, ir=IR["w_assets"][cid])
        inc = M["countries"].get(BY[cid]["cc"], {}).get("gdppc")             # wage levels differ 40-fold across this list
        if inc:
            n2 = "; ".join(x for x in (note, (U["notes"].get(cid) or {}).get("income_note")) if x) or None
            if ni:
                put("w_ni_emp_a", cid, ni[0] * 1e6 / n / inc[0], ni[1], ni[2], n2, 4)
            if ass:
                put("w_as_emp_a", cid, ass[0] * 1e6 / n / inc[0], ass[1], ass[2], n2, 4)

    # ---------- market ----------
    PX, MODEL = {}, {}
    base_d = P["^GSPC"]["d"]
    asof = max(P[c["sym"]]["as_of"] for c in cos if c["sym"] in P)

    def at(series, date):
        v = None
        for d, x in zip(series["d"], series["a"]):
            if d > date:
                break
            v = x
        return v
    for c in cos:
        cid, sym = c["id"], c["sym"]
        r = P.get(sym) if sym else None
        if not r or not r.get("price"):
            continue
        k = 100 if r["cur"] in ("GBp", "ZAc") else 1
        cur, via = major(r["cur"]), c.get("via")
        nt = f"via {via.split(',')[0]}" if via else None
        lf = F.get(sym, {}).get("lines", {}) if via else None
        lat = LAT.get(cid) if not via else None
        if via:
            shd = {**lf.get("annualOrdinarySharesNumber", {}), **lf.get("quarterlyOrdinarySharesNumber", {})}
            shares = shd[max(shd)]
        else:
            shares = lat and lat.get("sh")
        price, pd_ = r["price"] / k, dlabel(r["as_of"])
        if shares:
            mc = price * shares / rate(cur) / 1e6
            put("w_mcap", cid, mc, pd_, S_PX, nt or ("all shares valued at the Hong Kong price" if cid in ("pingan", "chinalife", "cpic", "nci") else None), ir=rate("INR"))
            c["mc"] = sg(mc)
            if lat:
                eqv = lat["eq"] / rate(lat["cur"]) / 1e6
                if eqv > 0:
                    pb = mc / eqv
                    put("w_pb", cid, pb, pd_, S_PX, "not meaningful: very thin equity" if pb > 12 else None, 3)
                if lat["ttm"] and lat["ttm"] > 0:
                    pe = mc / (lat["ttm"] / rate(lat["cur"]) / 1e6)
                    if pe < 150:
                        put("w_pe", cid, pe, pd_, S_PX, None, 3)
            ev = rv(cid, "ev")
            if ev and BY[cid]["k"] == "life":
                own = 0.80 if cid == "axismax" else 1.0
                evu = V["w_ev"][cid][0]
                put("w_pev", cid, mc / (evu * own), pd_, S_PX, "Max Financial Services' market value over its 80% share of embedded value" if cid == "axismax" else f"embedded value at {ev[1]}", 3)
        yr = (dt.date.fromisoformat(r["as_of"]) - dt.timedelta(days=365)).isoformat()
        dps = sum(a for d, a in r["div"] if d > yr)
        dy = dps / r["price"] * 100
        put("w_dy", cid, dy, pd_, S_PX, nt, 3)
        if lat and shares:
            A = lat["A"]
            bb = -(A["bb"].get(lat["y0"]) or 0) / rate(lat["cur"], lat["y0"]) / 1e6
            put("w_shy", cid, dy + max(bb, 0) / c["mc"] * 100, pd_, S_PX, f"dividends over 12 months plus {period(lat['y0'])} buybacks", 3)
        # returns, risk
        n = len(r["a"])
        us = [a / k / rate(cur, d) for d, a in zip(r["d"], r["a"])]
        end = dt.date.fromisoformat(r["as_of"])
        for yrs, key in ((1, "w_tsr1"), (3, "w_tsr3"), (5, "w_tsr5")):
            t = (end - dt.timedelta(days=int(365.25 * yrs) - (10 if yrs == 5 else 0))).isoformat()
            i = next((j for j, d in enumerate(r["d"]) if d >= t), None)
            if i is None or (i == 0 and r["d"][0] > (dt.date.fromisoformat(t) + dt.timedelta(days=16)).isoformat()):
                continue
            tot = us[-1] / us[i]
            put(key, cid, (tot ** (1 / yrs) - 1) * 100, f"to {pd_}", S_PX, nt, 4)
        nt = nt or (U["notes"].get(cid) or {}).get("thin_trading")
        ret = [math.log(r["a"][i] / r["a"][i - 1]) for i in range(max(1, n - 104), n) if r["a"][i - 1] > 0]
        if len(ret) >= 50:
            put("w_vol", cid, st.pstdev(ret) * math.sqrt(52) * 100, "2 years, weekly", S_PX, nt, 3)
        ix = P.get(c["ix"]) if c["ix"] else None
        if ix:
            pairs = []
            idx = dict(zip([d[:7] + str(dt.date.fromisoformat(d).isocalendar()[1]) for d in ix["d"]], ix["a"]))
            pr = [(idx.get(d[:7] + str(dt.date.fromisoformat(d).isocalendar()[1])), a) for d, a in zip(r["d"], r["a"])][-157:]
            pr = [x for x in pr if x[0]]
            for (i0, a0), (i1, a1) in zip(pr, pr[1:]):
                pairs.append((math.log(i1 / i0), math.log(a1 / a0)))
            if len(pairs) >= 80:
                mx, my = st.mean(p[0] for p in pairs), st.mean(p[1] for p in pairs)
                vx = sum((p[0] - mx) ** 2 for p in pairs)
                if vx:
                    put("w_beta", cid, sum((p[0] - mx) * (p[1] - my) for p in pairs) / vx, "3 years, weekly", S_PX, f"against {U['indices'][c['ix']]}", 3)
        w = r["a"][-157:]
        if len(w) >= 100:
            pk, dd = w[0], 0
            for a in w:
                pk = max(pk, a)
                dd = min(dd, a / pk - 1)
            put("w_dd", cid, dd * 100, "3 years", S_PX, nt, 3)
        # chart series: US$ total-return index on the common weekly axis
        ser, j = [], 0
        for d in base_d:
            while j + 1 < n and r["d"][j + 1] <= (dt.date.fromisoformat(d) + dt.timedelta(days=4)).isoformat():
                j += 1
            ser.append(None if r["d"][0] > (dt.date.fromisoformat(d) + dt.timedelta(days=4)).isoformat() else us[j])
        f0 = next((x for x in ser if x), None)
        PX[cid] = [None if x is None else round(x / f0 * 100, 1) for x in ser]
        # three-year return, split into book growth, re-rating, dividends and currency
        if lat and lat.get("p3") and V.get("w_tsr3", {}).get(cid) and lat["shs"]:
            t = (end - dt.timedelta(days=1096)).isoformat()
            i = next((q for q, d in enumerate(r["d"]) if d >= t), None)
            fac = 1.0
            for d, a in sorted(r["div"], reverse=True):
                if d <= r["d"][i]:
                    break
                jj = max(q for q, x in enumerate(r["d"]) if x <= d)
                cp = r["a"][jj] / fac + a
                fac *= 1 - a / cp
            p0, p1 = r["a"][i] / fac, r["price"]

            def near(dct, date):
                return min(dct, key=lambda q: abs((dt.date.fromisoformat(q) - dt.date.fromisoformat(date)).days))
            e0, s0 = near(lat["eqs"], r["d"][i]), near(lat["shs"], r["d"][i])
            b0, b1 = lat["eqs"][e0] / lat["shs"][s0], lat["eq"] / lat["sh"]
            gap = abs((dt.date.fromisoformat(e0) - dt.date.fromisoformat(r["d"][i])).days)
            same = lat["cur"] == cur
            thick = lat["A"]["equity"][lat["y0"]] / lat["A"]["assets"][lat["y0"]] >= 0.015
            if b0 > 0 and b1 > 0 and gap < 200 and thick:
                fxl = rate(cur, r["d"][i]) / rate(cur)                        # local currency against the dollar
                bk = b1 / b0 if same else (b1 / rate(lat["cur"])) / (b0 / rate(lat["cur"], e0)) / fxl
                dv = (r["a"][-1] / r["a"][i]) / (p1 / p0)
                MODEL.setdefault("tsr", {})[cid] = [round(math.log(x) * 100, 1) for x in (bk, (p1 / p0) / bk, dv, fxl)]

    # ---------- India-only depth, regrouped by dimension ----------
    ind_map = D["india"]
    iv = IND["values"]
    isrc = IND["framework"]["sources"]

    def isr(rec):
        s = isrc.get(rec.get("src"), {})
        return src(s.get("name") or rec.get("src") or "Desk research", rec.get("url") or s.get("url"))
    for k in ind_map:
        for cid, rec in (iv.get(k) or {}).items():
            if rec.get("v") is not None and cid in BY:
                v = rec["v"]
                V.setdefault(k, {})[cid] = [v if isinstance(v, bool) else sg(v, 6), rec.get("p"), isr(rec)] + ([rec["note"]] if rec.get("note") else [])
    # FY2025-26 public disclosures extend the FY2024-25 Handbook where both use the same formula (checked on FY2024-25)
    over = {"gwp_cr": "gwp", "gwp_growth_pct": "gwp_yoy_pct", "opex_ratio_pct": "opex_ratio_pct", "commission_ratio_pct": "commission_ratio_pct",
            "total_cost_ratio_pct": "cost_ratio_pct", "pat_cr": "pat", "net_worth_cr": "bs_net_worth", "net_worth_growth_pct": "bs_net_worth_yoy_pct",
            "aum_cr": "aum", "aum_growth_pct": "aum_yoy_pct", "renewal_premium_cr": "renewal_prem", "renewal_growth_pct": "renewal_prem_yoy_pct",
            "renewal_share_pct": "renewal_share_pct", "pat_margin_pct": "pat_margin_pct"}
    for cid, x in LF.items():
        fy, s = x["periods"].get("FY26") or {}, src("Public disclosure, FY2025-26 (IRDAI L-forms)", x["sources"].get("FY26") or x["sources"].get("Q4 FY26"))
        for k, f in over.items():
            if fy.get(f) is not None and k in ind_map and not (cid == "indusindnippon" and f.startswith("pat")):
                put(k, cid, fy[f], "FY2025-26" if k not in ("net_worth_cr", "aum_cr") else "31 Mar 2026", s, None, 6)
        for k, f in D["india_quarterly"].items():
            for per in ("H1 FY27", "Q2 FY27", "9M FY26", "FY26"):
                v = (x["periods"].get(per) or {}).get(f)
                if v is not None:
                    put(k, cid, v, per.replace("FY27", "FY2026-27").replace("FY26", "FY2025-26"), src(f"Public disclosure, {per} (IRDAI L-forms)", x["sources"].get(per)), None, 5)
                    break
        for q, lab in (("Q2 FY27", "Sep 2026"), ("Q1 FY27", "Jun 2026"), ("Q4 FY26", "Mar 2026")):
            v = (x["periods"].get(q) or {}).get("solvency_ratio")
            if v and "solvency_ratio" in ind_map:
                put("solvency_ratio", cid, v / 100, lab, src(f"Public disclosure, {lab} (IRDAI L-forms)", x["sources"].get(q)), None, 4)
                break
        for q1, q0, lab in (("Q2 FY27", "Q2 FY26", "Sep 2025 to Sep 2026"), ("Q4 FY26", "Q4 FY25", "Mar 2025 to Mar 2026")):
            a1, a0 = ((x["periods"].get(q) or {}).get("solvency_ratio") for q in (q1, q0))
            if a1 and a0 and "solvency_change" in ind_map:
                put("solvency_change", cid, (a1 - a0) / 100, lab, src(f"Public disclosure, {lab.split(' to ')[1]} (IRDAI L-forms)", x["sources"].get(q1)), None, 4)
                break
    for cid in list(V.get("roe_pct", {})):
        if V["w_roe"].get(cid):
            V["roe_pct"][cid] = V["w_roe"][cid]
    if res["lic"]:
        put("aum_cr", "lic", 5729396, "31 Mar 2026", rsrc("lic_fy"), "as reported by LIC", 7)

    # ---------- closest peers ----------
    # Distance over standardised features. Two feature sets: what is published worldwide, and the richer Indian set used
    # when both insurers are Indian (channel mix, unit-linked and group share, cost).
    WORLD_F = [("w_assets", 2.5, True), ("w_eqa", 1.5, True), ("w_roe_ttm", 1, False), ("w_nbv_m", 1.5, False), ("w_nbv_g", .5, False),
               ("w_roev", 1, False), ("w_assets_rg", 1, False), ("w_p13", .75, False), ("w_nbv_ev", 1, False), ("w_debt", .5, False)]
    IND_F = [("w_assets", 2.5, True), ("ch_agency_pct", 1.5, False), ("ch_banca_pct", 1.5, False), ("ch_direct_pct", 1, False),
             ("linked_nb_share_pct", 1.5, False), ("group_share_of_nbp_pct", 1, False), ("total_cost_ratio_pct", 1, False),
             ("w_nbv_m", 1, False), ("w_p13", .75, False), ("w_roe_ttm", .75, False), ("gwp_growth_pct", .5, False), ("ind_ticket_inr", .75, True)]

    def zed(feats, ids):
        Z = {}
        for k, wt, lg in feats:
            d = {c: (math.log(x[0]) if lg else x[0]) for c, x in V.get(k, {}).items() if c in ids and (not lg or x[0] > 0)}
            if len(d) < 6:
                continue
            md = st.median(d.values())
            mad = st.median(abs(x - md) for x in d.values()) * 1.4826 or 1
            Z[k] = ({c: max(min((x - md) / mad, 3), -3) for c, x in d.items()}, wt)
        return Z
    indians = {c["id"] for c in cos if c["cc"] == "IND" and not c.get("ns")}
    ZW, ZI = zed(WORLD_F, {c["id"] for c in cos if not c.get("ns")}), zed(IND_F, indians)
    near_ = {}
    for a in cos:
        got = {"w": [], "i": []}
        for b in cos:
            if a["id"] == b["id"] or b.get("ns"):
                continue
            both = a["id"] in indians and b["id"] in indians
            Z = ZI if both else ZW
            sh = [(abs(z[a["id"]] - z[b["id"]]), w, k) for k, (z, w) in Z.items() if a["id"] in z and b["id"] in z]
            tot = sum(w for _, w, _ in sh)
            if len(sh) >= (7 if both else 5):
                dist = math.sqrt(sum(w * x * x for x, w, _ in sh) / tot) + (0.5 if a["k"] != b["k"] else 0)
                like = [k for x, w, k in sorted(sh, key=lambda q: q[0] / q[1]) if x < 0.6][:3]
                diff = [k for x, w, k in sorted(sh, key=lambda q: -q[0] * q[1]) if x > 1.0][:2]
                got["i" if b["cc"] == "IND" else "w"].append((round(dist, 2), b["id"], like, diff))
        near_[a["id"]] = {s: [[i, d, l, f] for d, i, l, f in sorted(v, key=lambda q: q[0])[:5]] for s, v in got.items()}
    MODEL["near"] = near_

    # ---------- KPI list and output ----------
    kp = []
    for k in D["world"] + [dict(v, id=i) for i, v in D["india"].items()]:
        n = len(V.get(k["id"], {}))
        if n:
            kp.append({**k, "c": n})
    keep = {k["id"] for k in kp}
    V = {k: v for k, v in V.items() if k in keep}
    for c in cos:
        for k in [k for k, v in c.items() if v is None]:
            del c[k]
    live = [c for c in cos if any(c["id"] in v for v in V.values())]
    used = sorted({x[2] for v in V.values() for x in v.values()})
    rem = {o: i for i, o in enumerate(used)}
    for v in V.values():
        for x in v.values():
            x[2] = rem[x[2]]
    doc = {"meta": {"built": dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).isoformat(timespec="minutes"), "prices": asof,
                    "statements": jload(B / "auto" / "world_fundamentals.json").get("updated"), "research": R["updated"],
                    "fx": {c: sg(rate(c)) for c in fx}, "yc": M["yield_by_currency"], "macro": M["countries"], "macro_src": M["sources"], "indices": U["indices"]},
           "dims": D["dims"], "kpis": kp, "cos": live, "vals": V, "src": [SRC[i] for i in used], "ir": {k: v for k, v in IR.items() if k in V}, "fin": FIN, "px": {"d": base_d, "s": PX}, "model": MODEL}
    n_val, ni = sum(len(v) for v in V.values()), sum(1 for c in live if c["cc"] == "IND")
    prev = jload(OUT)
    if len(live) < 80 or (prev and n_val < 0.85 * sum(len(v) for v in prev["vals"].values())):
        print(f"REFUSED: only {len(live)} insurers and {n_val} values; data/world.json left as it was", file=sys.stderr)
        return 1
    OUT.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    export(doc)
    old = [f"{c['s']} ({V['w_mcap'][c['id']][1]})" for c in live if c["id"] in V.get("w_mcap", {}) and dt.datetime.strptime(V["w_mcap"][c["id"]][1], "%d %b %Y").date() < today - dt.timedelta(days=12)]
    if old:
        print("CHECK prices older than 12 days:", ", ".join(old))
    print(f"built data/world.json: {len(live)} insurers ({ni} Indian, {len(live) - ni} international), {len(kp)} KPIs, "
          f"{n_val} values, {OUT.stat().st_size // 1024} KB")
    return 0


def export(doc):
    """exports/world_values.csv: one row per insurer and measure, for Excel or Power BI."""
    K, C = {k["id"]: k for k in doc["kpis"]}, {c["id"]: c for c in doc["cos"]}
    dim = {d["id"]: d["name"] for d in doc["dims"]}
    with open(ROOT / "exports" / "world_values.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["insurer", "country", "region", "dimension", "measure", "comparability", "better", "value", "unit", "period", "source", "source_url", "note"])
        for k, m in doc["vals"].items():
            for cid, x in m.items():
                s = doc["src"][x[2]]
                w.writerow([C[cid]["s"], C[cid]["cc"], C[cid]["r"], dim[K[k]["dim"]], K[k]["name"], K[k]["tier"], K[k]["better"], x[0], K[k]["unit"], x[1], s[0], s[1], x[3] if len(x) > 3 else ""])


if __name__ == "__main__":
    sys.exit(main())
