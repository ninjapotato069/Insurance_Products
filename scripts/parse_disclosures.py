#!/usr/bin/env python3
"""Parse an insurer's quarterly public disclosure (IRDAI forms L-1 to L-45) into comparable numbers.

Usage:
  python3 scripts/parse_disclosures.py <file.txt|file.pdf> [--debug FORM]   print parsed JSON
  python3 scripts/parse_disclosures.py --build                              rebuild data/benchmark/financials.json
                                                                            from data/benchmark/sources/disclosures.json

The text is `pdftotext -layout` output. Every L-form schedule (L-4 premium, L-5 commission, L-6 opex, L-7 benefits,
L-2 P&L, L-3 balance sheet, L-22 ratios, L-37/38 channels, L-40 claims, L-45 offices) reports the same rows, so rows
are found by label and columns are mapped to periods from the header dates ("For the quarter ended September 30, 2026",
"Up to the period ended ..."). Amounts are converted to Rs crore. A value the parser cannot place is left out, never
guessed.
"""
import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
QEND = {3: (31, "Q4"), 6: (30, "Q1"), 9: (30, "Q2"), 12: (31, "Q3")}

NUM = re.compile(r"^\(?-?[\d,]*\d(?:\.\d+)?%?\)?\*?$")
DATE_PATTERNS = [
    re.compile(r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s*(\d{1,2})(?:st|nd|rd|th)?,?\s*(20\d\d)", re.I),
    re.compile(r"(\d{1,2})(?:st|nd|rd|th)?[\s-]*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?[\s-]*(20\d\d)", re.I),
    re.compile(r"(\d{1,2})[./-](\d{1,2})[./-](20\d\d)"),
    re.compile(r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*['’\s-]*(\d\d)\b(?![\d,])", re.I),
]
Q_WORDS = re.compile(r"quarter|qtr|three months|q[1-4]\b", re.I)
Y_WORDS = re.compile(r"up\s*to|upto|period|year|six months|nine months|ytd|h1|9m|half", re.I)


def fy_label(y, m):
    """Quarter-end (y, m) -> ('Q2 FY27', 'H1 FY27')."""
    fy = y + 1 if m > 3 else y
    q = QEND[m][1]
    ytd = {"Q1": "Q1", "Q2": "H1", "Q3": "9M", "Q4": "FY"}[q]
    return f"{q} FY{fy % 100:02d}", (f"FY{fy % 100:02d}" if ytd == "FY" else f"{ytd} FY{fy % 100:02d}")


def parse_num(tok):
    t = tok.strip().rstrip("*").replace("₹", "")
    if t in ("-", "–", "—", "0", "0.0", "0.00", "(0)", "Nil", "NIL", "nil"):
        return 0.0
    if t.upper() in ("NA", "N.A.", "N/A", "N.A"):
        return None
    neg = t.startswith("(") and t.endswith(")") or t.startswith("-") and len(t) > 1
    t = t.strip("()").lstrip("-").replace(",", "").rstrip("%")
    try:
        v = float(t)
    except ValueError:
        return None
    return -v if neg else v


def tokens(s):
    out = []
    for tok in re.split(r"\s+", s.strip()):
        if not tok:
            continue
        if NUM.match(tok) or tok in ("-", "–", "—") or tok.upper() in ("NA", "N.A.", "NIL", "N/A"):
            out.append(tok)
        elif out:
            # text after numbers (e.g. a footnote marker) ends the numeric run only if it is a word
            if re.search(r"[A-Za-z]{3,}", tok):
                out = []
    return out


def find_dates(line):
    hits = []
    for i, p in enumerate(DATE_PATTERNS):
        for m in p.finditer(line):
            g = m.groups()
            try:
                if i == 0:
                    mo, y = MONTHS[g[0][:3].lower()], int(g[2])
                elif i == 1:
                    mo, y = MONTHS[g[1][:3].lower()], int(g[2])
                elif i == 2:
                    mo, y = int(g[1]), int(g[2])
                else:
                    mo, y = MONTHS[g[0][:3].lower()], 2000 + int(g[1])
            except (KeyError, ValueError):
                continue
            if mo in QEND and 2020 <= y <= 2030:
                if not any(abs(h[0] - m.start()) < 6 for h in hits):
                    hits.append((m.start(), (y, mo)))
    return sorted(hits)


MD = re.compile(r"(?:(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*\d{1,2}(?:st|nd|rd|th)?,?|\d{1,2}(?:st|nd|rd|th)?\s*(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*,?)(?!\s*,?\s*20\d\d)", re.I)


def merge_years(lines):
    """Header dates split over two lines ('SEPTEMBER 30,' / '2026') are joined so columns can be dated."""
    out = list(lines)
    for i in range(len(out) - 1):
        a, b = out[i], out[i + 1]
        ys = list(re.finditer(r"\b20\d\d\b", b))
        if len(ys) < 2 or re.search(r"[A-Za-z]{3,}", b):
            continue
        mds = list(MD.finditer(a))
        if len(mds) != len(ys):
            continue
        for md, y in sorted(zip(mds, ys), key=lambda t: -t[0].start()):
            a = a[:md.end()] + " " + y.group() + a[md.end():]
        out[i], out[i + 1] = a, ""
    for i in range(len(out) - 1):
        a, b = out[i], out[i + 1]
        dys = list(re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)?,?\s*(20\d\d)\b", b))
        if len(dys) < 2 or re.search(r"[A-Za-z]{4,}", re.sub(r"\d", "", b)):
            continue
        mos = list(re.finditer(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b(?!\s*\d)", a, re.I))
        if len(mos) != len(dys):
            continue
        for mo, dy in sorted(zip(mos, dys), key=lambda t: -t[0].start()):
            a = a[:mo.end()] + " " + dy.group(1) + ", " + dy.group(2) + a[mo.end():]
        out[i], out[i + 1] = a, ""
    return out


class Doc:
    def __init__(self, text):
        self.text = text
        self.lines = merge_years(text.splitlines())
        self.sections = self._split()
        self.unit_default = self._unit(text[:200000]) or "lakh"
        self.qend = self._qend()

    def _split(self):
        secs = {}
        cur, start = None, 0
        pat = re.compile(r"^\s*(?:FORM|Form)\s*(?:NO\.?\s*)?L\s*[-–]?\s*(\d{1,2})\s*([A-Z])?(?![\d])", re.I)
        pat2 = re.compile(r"(?:FORM|Form)\s*(?:NO\.?\s*)?L\s*[-–]?\s*(\d{1,2})\s*([A-Z])?(?![\d])")
        for i, ln in enumerate(self.lines):
            m = pat.match(ln) or (pat2.search(ln) if not tokens(ln) and len(ln.strip()) < 260 else None) or (re.match(r"^\s*L\s*[-–]\s*(\d{1,2})\s*([A-Z])?\s*[:\-–]?\s*[A-Z][A-Za-z&' ]{6,}", ln.rstrip()) if not tokens(ln) else None)
            if m:
                key = f"L{int(m.group(1))}" + (m.group(2).upper() if m.group(2) and m.group(2).upper() in "AB" and int(m.group(1)) in (6, 9, 14) else "")
                if cur:
                    secs.setdefault(cur, []).append((start, i))
                cur, start = key, i
        if cur:
            secs.setdefault(cur, []).append((start, len(self.lines)))
        return secs

    def _unit(self, s):
        s = s.lower()
        c = {"lakh": len(re.findall(r"lakh|lacs|lac\b", s)), "thousand": len(re.findall(r"'000|’000|‘000|in thousands|thousand", s)),
             "crore": len(re.findall(r"crore|\bcr\b", s))}
        k = max(c, key=c.get)
        return k if c[k] else None

    def _qend(self):
        cnt = {}
        for key in ("L4", "L2", "L22", "L3"):
            for a, b in self.sections.get(key, [])[:2]:
                for ln in self.lines[a:a + 25]:
                    for _, d in find_dates(ln):
                        cnt[d] = cnt.get(d, 0) + 1
        for ln in self.lines[:4000]:
            if re.search(r"ended|as at|as on", ln, re.I) and not tokens(ln):
                for _, d in find_dates(ln):
                    cnt[d] = cnt.get(d, 0) + 1
        if not cnt:
            for ln in self.lines[:400]:
                for _, d in find_dates(ln):
                    cnt[d] = cnt.get(d, 0) + 1
        today = date.today()
        cap = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
        cnt = {d: c for d, c in cnt.items() if d <= cap}
        if not cnt:
            return None
        top = max(cnt.values())
        return max(d for d, c in cnt.items() if c >= 0.5 * top)

    def block(self, key, idx=None):
        rs = self.sections.get(key, [])
        if not rs:
            return []
        if idx is None:
            out = []
            for a, b in rs:
                out.extend(self.lines[a:b])
            return out
        a, b = rs[idx]
        return self.lines[a:b]

    def scale(self, lines):
        u = self._unit("\n".join(lines[:30])) or self.unit_default
        return {"lakh": 0.01, "thousand": 0.0001, "crore": 1.0}[u]

    def columns(self, lines, n):
        """Return a list of period labels for the n value columns, using header dates and keywords."""
        if not self.qend:
            return None
        y, m = self.qend
        cq, cy = fy_label(y, m)
        pq, py = fy_label(y - 1, m)
        if n == 2:
            for ln in lines[:40]:
                ds = [d for _, d in find_dates(ln) if d in ((y, m), (y - 1, m), (y, 3), (y - 1, 3))]
                if len(ds) >= 2:
                    return ["cur" if d == (y, m) else "prev" if d == (y - 1, m) else ("mar_prev" if d[0] == (y if m > 3 else y - 1) else None) for d in ds[:2]]
        hdr = []
        for ln in lines[:40]:
            if len(tokens(ln)) >= 2 and not find_dates(ln):
                if hdr:
                    break
                continue
            for pos, d in find_dates(ln):
                kw = None
                best = 999
                for rx, k in ((Q_WORDS, "Q"), (Y_WORDS, "Y")):
                    for scan in lines[max(0, lines.index(ln) - 3):lines.index(ln) + 1]:
                        for mm in rx.finditer(scan):
                            dist = abs(mm.start() - pos)
                            if dist < best:
                                best, kw = dist, k
                hdr.append((pos, d, kw if best < 40 else None))
        # dedupe by position across lines
        seen = []
        for h in sorted(hdr):
            if not any(abs(h[0] - s[0]) < 8 and h[1] == s[1] for s in seen):
                seen.append(h)
        seen = [s for s in seen if s[1] in ((y, m), (y - 1, m))]
        if n == 2 and len(seen) >= 2:
            cols = []
            for _, d, k in seen[:2]:
                cols.append("cur" if d == (y, m) else "prev")
            return cols
        if len(seen) >= n:
            cols = []
            for _, d, k in seen[:n]:
                cur = d == (y, m)
                if k == "Q":
                    cols.append(cq if cur else pq)
                elif k == "Y":
                    cols.append(cy if cur else py)
                else:
                    cols.append(None)
            if None not in cols and len(set(cols)) == n:
                return cols
            if m == 6 and len(set(cols) - {None}) >= 1:
                return [cq if s[1] == (y, m) else pq for s in seen[:n]]
        if n == 4:
            return [cq, cy, pq, py]
        if n == 2:
            return [cq, pq] if m == 6 else ["cur", "prev"]
        return None


def row(lines, label, n, start=0, skip=None):
    """Find the first line matching label; return (index, last n numeric tokens) looking up to 3 lines ahead."""
    rx = re.compile(label, re.I)
    for i in range(start, len(lines)):
        ln = lines[i]
        m = rx.search(ln)
        if not m or (skip and re.search(skip, ln, re.I)):
            continue
        if i > 0 and len(tokens(ln[m.end():])) < n and not re.search(r"[A-Za-z]{4,}", lines[i - 1]) and re.search(r"[^\x00-\x7f]", lines[i - 1]):
            t = tokens(re.sub(r"^\s*\d{1,2}\s+", " ", lines[i - 1]))
            if len(t) >= n:
                return i, [parse_num(x) for x in t[-n:]]
        for j in range(i, min(i + 4, len(lines))):
            seg = lines[j][m.end():] if j == i else lines[j]
            if j > i and re.search(r"[^\x00-\x7f]{3,}", lines[j]) and not re.search(r"[A-Za-z]{4,}", lines[j]):
                break
            if j > i and re.search(r"[A-Za-z]{4,}", lines[j][:40]) and not re.match(r"^\s*\(?[A-Za-z ]{0,30}\)?\s*$", lines[j][:60]):
                # next line starts a new labelled row
                if len(tokens(seg)) < n:
                    break
            t = tokens(seg)
            if len(t) >= n:
                return i, [parse_num(x) for x in t[-n:]]
        # bilingual filings: numbers sit on the Hindi line just above the English label
        if i > 0 and not re.search(r"[A-Za-z]{4,}", lines[i - 1]):
            t = tokens(re.sub(r"^\s*\d{1,2}\s+", " ", lines[i - 1]))
            if len(t) >= n:
                return i, [parse_num(x) for x in t[-n:]]
    return None, None


def target_dates(doc):
    y, m = doc.qend
    return (y, m), (y - 1, m)


def ncols(doc, lines):
    """Number of period columns in a columnar schedule: max target dates found on one header line (or 2 lines)."""
    cur, prev = target_dates(doc)
    best = 0
    tot = 0
    for ln in lines[:40]:
        if len(tokens(ln)) >= 3 and not find_dates(ln):
            break
        k = sum(1 for _, d in find_dates(ln) if d in (cur, prev))
        best = max(best, k)
        tot += k
    return best, tot


def period_blocks(doc, lines):
    """Block layout: each period has its own sub-table headed 'For the quarter ended <date>' (segment-wise columns)."""
    cur, prev = target_dates(doc)
    cq, cy = fy_label(*cur)
    pq, py = fy_label(*prev)
    heads = []
    for i, ln in enumerate(lines):
        ds = [d for _, d in find_dates(ln) if d in (cur, prev)]
        if len(ds) == 1 and len(tokens(ln)) < 2:
            q = bool(Q_WORDS.search(ln)) and not re.search(r"up\s*to|upto|period|year|six|nine|half", ln, re.I)
            yy = bool(Y_WORDS.search(ln))
            if not (q or yy):
                continue
            lab = (cq if ds[0] == cur else pq) if q else (cy if ds[0] == cur else py)
            if doc.qend[1] == 6:
                lab = cq if ds[0] == cur else pq
            if heads and heads[-1][1] == lab and i - heads[-1][0] < 6:
                continue
            heads.append((i, lab))
    if len(heads) < 2:
        return None
    out = []
    for k, (i, lab) in enumerate(heads):
        j = heads[k + 1][0] if k + 1 < len(heads) else len(lines)
        out.append((lab, lines[i:j]))
    return out


def grab(doc, key, spec, n=4, idx=None, out=None, amount=True):
    lines = doc.block(key, idx)
    if not lines or not doc.qend:
        return out
    sc = doc.scale(lines) if amount else 1.0
    best, tot = ncols(doc, lines)
    if best >= 2 or (tot >= 2 and best == 1 and not period_blocks(doc, lines)):
        n = 2 if (doc.qend[1] == 6 and best <= 2) else n
        cols = doc.columns(lines, n)
        if n == 2 and cols and cols[0] in ("cur", "prev"):
            cq, _ = fy_label(*doc.qend)
            pq, _ = fy_label(doc.qend[0] - 1, doc.qend[1])
            cols = [cq if c == "cur" else pq for c in cols]
        if not cols:
            return out
        for name, label, *rest in spec:
            skip = rest[0] if rest else None
            _, vals = row(lines, label, n, skip=skip)
            if vals is None:
                continue
            for c, v in zip(cols, vals):
                if v is None or c is None:
                    continue
                out.setdefault(c, {}).setdefault(name, round(v * sc, 4) if amount else v)
        return out
    blocks = period_blocks(doc, lines)
    if not blocks:
        # undated header: infer from how many numbers the data rows carry
        counts = [len(tokens(l)) for l in lines[:60] if len(tokens(l)) >= 2]
        if not counts:
            return out
        k = max(set(counts), key=counts.count)
        cq, cy = fy_label(*doc.qend)
        pq, py = fy_label(doc.qend[0] - 1, doc.qend[1])
        cols = [cq, pq] if (k == 2 and doc.qend[1] == 6) else [cq, cy, pq, py] if k == 4 else None
        if not cols:
            return out
        for name, label, *rest in spec:
            _, vals = row(lines, label, len(cols), skip=rest[0] if rest else None)
            if vals:
                for c, v in zip(cols, vals):
                    if v is not None:
                        out.setdefault(c, {}).setdefault(name, round(v * sc, 4) if amount else v)
        return out
    for lab, sub in blocks:
        for name, label, *rest in spec:
            skip = rest[0] if rest else None
            _, vals = row(sub, label, 1, skip=skip)
            if vals and vals[0] is not None:
                out.setdefault(lab, {}).setdefault(name, round(vals[0] * sc, 4) if amount else vals[0])
    return out


SPEC = {
    "L4": [("fyp", r"first\s*year\s*premium"), ("renewal_prem", r"renewal\s*premium"), ("single_prem", r"single\s*premium"),
           ("gwp", r"^\s*total\s*premium|total\s+premiums?\s*(?:\(|$|\s{2})")],
    "L5": [("commission", r"gross\s*commission|net\s*commission|^\s*total\s*(?:\s{2}|$)"), ("comm_fy", r"first\s*year\s*premiums?", r"rewards"),
           ("comm_agents", r"individual\s*agents"), ("comm_banks", r"corporate\s*agents?\s*[-–]?\s*banks"),
           ("comm_other_ca", r"corporate\s*agents?\s*[-–]?\s*others"), ("comm_brokers", r"^\s*brokers"),
           ("comm_total", r"^\s*total\s*(?:\s{2}|$)")],
    "L6": [("opex", r"^\s*total\s*(?:\s{2}|$)"), ("emp_cost", r"employees?['’]?\s*remuneration"),
           ("advt", r"advertisement"), ("bdsp", r"business\s*development"), ("it_exp", r"information\s*technology"),
           ("brand_fee", r"brand"), ("stamp_duty", r"stamp\s*duty"), ("gst_exp", r"goods\s*and\s*services|\bgst\b")],
    "L7": [("death_claims", r"claims?\s*by\s*death"), ("maturity_claims", r"claims?\s*by\s*maturity"),
           ("annuity_paid", r"annuities?\s*/?\s*pension"), ("surrenders", r"surrenders?"),
           ("benefits_gross", r"sub\s*total\s*\(?a\)?|benefits\s*paid\s*\(gross\)|^\s*in\s*india|^\s*total\s*(?:\s{2}|$)")],
    "L2": [("sh_inv_income", r"interest,?\s*dividends?\s*(?:&|and)\s*rent"), ("pbt", r"profit\s*/?\s*\(?loss\)?\s*before\s*tax"),
           ("tax", r"provision\s*for\s*tax"), ("pat", r"profit\s*/?\s*\(?loss\)?\s*after\s*tax"),
           ("ph_transfer", r"amounts?\s*transferred\s*from\s*(?:the\s*)?policyholders")],
}
BS = [("share_capital", r"^\s*share\s*capital"), ("reserves", r"reserves\s*(?:and|&)\s*surplus"),
      ("net_worth", r"sub[\s-]*total", None), ("borrowings", r"^\s*borrowings"),
      ("policy_liab", r"policy\s*liabilities"), ("linked_liab", r"provision\s*for\s*linked\s*liabilities"),
      ("disc_funds", r"discontinued\s*on\s*account"),
      ("ffa_par", r"non[\s-]*linked\s*\(?par|participating"), ("bs_total", r"^\s*total\s*(?:\s{2}|$)"),
      ("inv_sh", r"shareholders['’]?\s*(?:\s{2}|L-12|$)"), ("inv_ph", r"policyholders['’]?\s*(?:\s{2}|L-13|$)"),
      ("inv_linked", r"assets\s*held\s*to\s*cover\s*linked"), ("loans", r"^\s*loans"), ("fixed_assets", r"fixed\s*assets"),
      ("cash", r"cash\s*and\s*bank")]

L22 = [("nb_single_share_pct", r"percentage\s*of\s*single\s*premium"), ("nb_linked_share_pct", r"percentage\s*of\s*linked\s*new\s*business"),
       ("net_retention_pct", r"net\s*retention"), ("eom_ratio_pct", r"expenses?\s*of\s*management\s*to\s*gross"),
       ("comm_ratio_pct", r"commission\s*ratio"), ("bdsp_nbp_pct", r"business\s*development\s*and\s*sales\s*promotion\s*expenses\s*to"),
       ("brand_nbp_pct", r"brand\s*/?\s*trade\s*mark"), ("ph_to_sh_fund_pct", r"ratio\s*of\s*policyholders['’]?\s*funds?\s*to\s*shareholders"),
       ("nw_growth_pct", r"growth\s*in\s*net\s*worth"), ("surplus_to_ph_pct", r"ratio\s*of\s*surplus\s*to\s*policyholders"),
       ("pat_to_income_pct", r"profit\s*after\s*tax\s*/\s*total\s*income"), ("realestate_loans_pct", r"real\s*estate\s*\+?\s*loans"),
       ("inv_to_networth_x", r"total\s*investments?\s*/\s*\(?capital"), ("affiliated_inv_x", r"affiliated\s*investments?"),
       ("solvency_ratio", r"solvency\s*ratio"), ("debt_equity", r"debt\s*equity"), ("dscr", r"debt\s*service\s*coverage"),
       ("ticket_ind_inr", r"average\s*ticket\s*size"), ("eps_basic", r"basic\s*eps\s*before"), ("bvps", r"book\s*value\s*per\s*share"),
       ("foreign_holding_pct", r"^\s*foreign\b")]


def parse_l22(doc, out):
    lines = doc.block("L22")
    if not lines or not doc.qend:
        return
    best, _ = ncols(doc, lines)
    N = 2 if (doc.qend[1] == 6 and best <= 2) else 4
    cols = doc.columns(lines, N)
    if cols and cols[0] in ("cur", "prev"):
        cols = [fy_label(*doc.qend)[0] if c == "cur" else fy_label(doc.qend[0] - 1, doc.qend[1])[0] for c in cols]
    if not cols:
        return
    for name, label in L22:
        _, vals = row(lines, label, N)
        if vals:
            for c, v in zip(cols, vals):
                if v is not None:
                    out.setdefault(c, {})[name] = v
    # persistency: track section headers
    ctx = None
    for i, ln in enumerate(lines):
        low = ln.lower()
        if "persistency" in low:
            nxt = (low + " " + (lines[i + 1].lower() if i + 1 < len(lines) else ""))
            basis = "pol" if ("number of polic" in nxt or "policy basis" in nxt or "no. of polic" in nxt) else "prem"
            kind = "single" if ("single premium" in nxt and "regular" not in nxt) or "fully paid" in nxt else "reg"
            ctx = f"{basis}_{kind}"
        m = re.search(r"\b(13|25|37|49|61)\s*(?:st|th|nd|rd)?\s*month", low)
        if m and ctx and ctx.endswith("reg"):
            t = tokens(ln[m.end():])
            if len(t) >= N:
                for c, v in zip(cols, [parse_num(x) for x in t[-N:]]):
                    if v is not None:
                        out.setdefault(c, {})[f"persist{m.group(1)}_{ctx.split('_')[0]}"] = v
    # yields: first occurrence of each fund type under "without unrealised"
    try:
        i0 = next(i for i, l in enumerate(lines) if re.search(r"without\s*unreali", l, re.I))
        i1 = next((i for i, l in enumerate(lines) if i > i0 and re.search(r"with\s*unreali", l, re.I)), i0 + 20)
        sub = lines[i0:i1]
        for name, lab in (("yield_sh_pct", r"shareholders['’]?\s*funds?"), ("yield_par_pct", r"^\s*(?:non[\s-]*linked\s*)?participating|^\s*par\b"),
                          ("yield_nonpar_pct", r"^\s*(?:non[\s-]*linked\s*)?non[\s-]*participating|^\s*non[\s-]*par\b"),):
            _, vals = row(sub, lab, N)
            if vals:
                for c, v in zip(cols, vals):
                    if v is not None:
                        out.setdefault(c, {})[name] = v
    except StopIteration:
        pass


CHANNELS = [("agents", r"individual\s*agents?"), ("banks", r"corporate\s*agents?\s*[-–]?\s*banks"),
            ("other_ca", r"corporate\s*agents?\s*[-–]?\s*others"), ("brokers", r"^\s*\d*\s*brokers"),
            ("online", r"online"), ("direct_other", r"^\s*[-–]?\s*others\b(?!.*specify)"),             ("imf", r"\bimf\b|insurance\s*marketing"), ("posp", r"point\s*of\s*sales?|\bpos\b"), ("web_agg", r"web\s*aggregator"),
            ("total", r"grand\s*total|^\s*total\s*(?:\(a\))?(?:\s{2}|$)")]


def parse_channels(doc, out):
    lines = doc.block("L38")
    if lines:
        cols = channel_cols(doc, lines, 2)
        if cols:
            for name, lab in CHANNELS:
                _, vals = row(lines, lab, 8)
                if not vals:
                    continue
                for k, c in enumerate(cols):
                    if c is None:
                        continue
                    pol, prem = vals[2 * k], vals[2 * k + 1]
                    if pol is not None:
                        out.setdefault(c, {})[f"ind_pol_{name}"] = pol
                    if prem is not None:
                        out.setdefault(c, {})[f"ind_prem_{name}"] = round(prem * doc.scale(lines), 4)
    lines = doc.block("L37")
    if lines:
        cols = channel_cols(doc, lines, 3)
        if cols:
            for name, lab in CHANNELS:
                _, vals = row(lines, lab, 12)
                if not vals:
                    continue
                for k, c in enumerate(cols):
                    if c is None:
                        continue
                    lives, prem = vals[3 * k + 1], vals[3 * k + 2]
                    if lives is not None:
                        out.setdefault(c, {})[f"grp_lives_{name}"] = lives
                    if prem is not None:
                        out.setdefault(c, {})[f"grp_prem_{name}"] = round(prem * doc.scale(lines), 4)


def channel_cols(doc, lines, width):
    if not doc.qend:
        return None
    y, m = doc.qend
    cq, cy = fy_label(y, m)
    pq, py = fy_label(y - 1, m)
    hdr = []
    for ln in lines[:20]:
        for pos, d in find_dates(ln):
            if d in ((y, m), (y - 1, m)):
                hdr.append((pos, d))
    hdr = sorted(set(hdr))
    ded = []
    for h in hdr:
        if not ded or abs(h[0] - ded[-1][0]) > 10:
            ded.append(h)
    words = []
    for ln in lines[:20]:
        for mm in re.finditer(r"for the quarter|quarter ended|up\s*to|upto|period ended|year ended", ln, re.I):
            words.append((mm.start(), "Q" if "quarter" in mm.group(0).lower() else "Y"))
    if len(ded) == 4:
        cols = []
        for pos, d in ded:
            k = min(words, key=lambda w: abs(w[0] - pos))[1] if words else None
            cur = d == (y, m)
            cols.append((cq if cur else pq) if k == "Q" else (cy if cur else py))
        if len(set(cols)) == 4:
            return cols
        return [cq, pq, cy, py]
    if len(ded) == 2:
        return [cq if d == (y, m) else pq for _, d in ded]
    return [cq, pq, cy, py]


def parse_l45(doc, out):
    lines = doc.block("L45")
    if not lines or not doc.qend:
        return
    c = fy_label(*doc.qend)[0]
    txt = "\n".join(lines)

    def num_after(rx):
        m = re.search(rx, txt, re.I | re.S)
        if not m:
            return None
        t = re.search(r"([\d,]+)", txt[m.end():m.end() + 160])
        return parse_num(t.group(1)) if t else None
    d = out.setdefault(c, {})
    for name, rx in (("offices", r"no\.?\s*of\s*branches\s*at\s*the\s*end"), ("employees", r"\(c\)\s*total[^\n]*?\(c\)"),
                     ("agents", r"\(a\)\s*individual\s*agents?,?[^\n]*?\(a\)"), ("ca_banks", r"\(b\)\s*corporate\s*agents?\s*-?\s*banks[^\n]*?\(b\)"),
                     ("brokers_count", r"\(d\)\s*insurance\s*brokers[^\n]*?\(d\)")):
        v = num_after(rx)
        if v is not None:
            d[name] = v
    if "employees" not in d:
        v = num_after(r"on[\s-]*roll[^\n]*?\(a\)")
        if v is not None:
            d["employees"] = v
    m = re.search(r"attrition during the quarter\s+([\d,]+)\s+([\d,]+)", txt, re.I)
    if m:
        d["emp_attrition_q"], d["agent_attrition_q"] = parse_num(m.group(1)), parse_num(m.group(2))
    m = re.search(r"number at the beginning of the quarter\s+([\d,]+)\s+([\d,]+)", txt, re.I)
    if m:
        d["emp_open_q"], d["agent_open_q"] = parse_num(m.group(1)), parse_num(m.group(2))


def parse_l40(doc, out):
    """Claims data: individual death claims intimated, settled, repudiated, pending (count) for the quarter / YTD."""
    for idx, (a, b) in enumerate(doc.sections.get("L40", [])[:2]):
        lines = doc.lines[a:b]
        head = " ".join(lines[:12]).lower()
        if not doc.qend:
            return
        cq, cy = fy_label(*doc.qend)
        c = cy if re.search(r"up\s*to|upto|year to date|period", head) and not re.search(r"for the quarter", head) else cq
        if idx == 1 and c == cq:
            c = cy
        for name, lab in (("death_claims_settled", r"claims?\s*settled"), ("death_claims_repudiated", r"claims?\s*repudiated"),
                          ("death_claims_rejected", r"claims?\s*rejected"), ("death_claims_intimated", r"claims?\s*intimated|claims?\s*reported"),
                          ("death_claims_pending_end", r"claims?\s*(?:o/s|outstanding|pending)\s*at\s*(?:the\s*)?end")):
            i, _ = row(lines, lab, 1)
            if i is None:
                continue
            t = tokens(lines[i][re.search(lab, lines[i], re.I).end():])
            if len(t) >= 2:
                # first count column is individual, second group (count, amount) layouts vary; take first count
                v = parse_num(t[0])
                if v is not None:
                    out.setdefault(c, {})[name] = v




# ---------------------------------------------------------------- SEBI results format (listed insurers)
RES_ROWS = [("fyp", r"\(a\)\s*first\s*year\s*premium"), ("renewal_prem", r"\(b\)\s*renewal\s*premium"), ("single_prem", r"\(c\)\s*single\s*premium"),
            ("net_premium", r"net\s*premium\s*income"), ("commission", r"net\s*commission"), ("opex", r"operating\s*expenses\s*related"),
            ("emp_cost", r"employees?\s*remuneration"), ("eom_amt", r"expenses\s*of\s*management\s*(?:\(|\s{2})|total\s*expenses\s*of\s*management"), ("benefits_net", r"benefits\s*paid"), ("surplus", r"surplus\s*/?\s*\(?deficit\)?\s*\(?6"),
            ("ph_transfer", r"transfer(?:red)?\s*(?:from|to)\s*(?:the\s*)?(?:policyholders|shareholders)\s*a"), ("pbt", r"profit\s*/?\s*\(?loss\)?\s*before\s*tax"),
            ("pat", r"profit\s*/?\s*\(?loss\)?\s*after\s*tax\s*and\s*extraordinary|profit\s*/?\s*\(?loss\)?\s*after\s*tax"),
            ("bs_share_capital", r"paid\s*up\s*equity\s*share\s*capital"), ("bs_reserves", r"reserves?\s*(?:&|and)\s*surplus"),
            ("bs_fvca", r"fair\s*value\s*change\s*account"), ("bs_inv_sh", r"^\s*shareholders\s*['’]?\s*(?:\s{2}|$)"),
            ("bs_inv_ph", r"policyholders\s*fund\s*excluding\s*linked"), ("bs_inv_linked", r"assets\s*held\s*to\s*cover\s*linked"),
            ("solvency_ratio", r"solvency\s*ratio"), ("eom_ratio_pct", r"expenses?\s*(?:of\s*)?management\s*ratio"),
            ("ph_to_sh_fund_pct", r"policyholder['’]?s?\s*liabilities\s*to\s*shareholders"), ("eps_basic", r"basic\s*eps")]


def result_cols(doc, lines):
    hdr = []
    for ln in lines[:40]:
        ds = find_dates(ln)
        if len(ds) >= 3:
            hdr = [d for _, d in ds]
            break
    if not hdr:
        return None
    cols, seen, ytd = [], set(), False
    for k, d in enumerate(hdr):
        if d in seen or (ytd and d != hdr[-1]):
            ytd = True
        if k == len(hdr) - 1 and d[1] == 3 and len(hdr) >= 5 and d in seen:
            cols.append(fy_label(*d)[1])
        elif not ytd:
            cols.append(fy_label(*d)[0])
        else:
            cols.append(fy_label(*d)[1])
        seen.add(d)
    if len(hdr) == 6 and hdr[-1][1] == 3:
        cols[-1] = fy_label(*hdr[-1])[1]
    return cols


def parse_results(doc, out):
    i0 = next((i for i, l in enumerate(doc.lines) if re.search(r"statement\s*of\s*(?:standalone\s*)?(?:un)?audited\s*(?:standalone\s*)?(?:financial\s*)?results", l, re.I)
               and any(re.search(r"first\s*year\s*premium", x, re.I) for x in doc.lines[i:i + 40])), None)
    if i0 is None:
        return False
    lines = doc.lines[i0:i0 + 400]
    fyl = next((l for l in lines if re.search(r"first\s*year\s*premium", l, re.I)), "")
    k = len(tokens(re.split(r"premium", fyl, flags=re.I)[-1]))
    y, m = doc.qend
    Q, Y = fy_label(y, m)
    pQ, pY = fy_label(y - 1, m)
    prevq = (y, m - 3) if m > 3 else (y - 1, 12)
    std = {6: [Q, fy_label(*prevq)[0], pQ, Y, pY, fy_label(y if m > 3 else y - 1, 3)[1]], 5: [Q, fy_label(*prevq)[0], pQ, Y, pY], 4: [Q, Y, pQ, pY]}
    if m == 3:
        std[5] = [Q, fy_label(*prevq)[0], pQ, Y, pY]
    if m == 6:
        std[4] = [Q, fy_label(*prevq)[0], pQ, fy_label(y, 3)[1]]
    cols = std.get(k) or result_cols(doc, lines)
    if not cols:
        return False
    n = len(cols)
    sc = doc.scale(lines)
    done = False
    for name, lab in RES_ROWS:
        _, vals = row(lines, lab, n)
        if not vals:
            continue
        amount = not (name in ("solvency_ratio", "eom_ratio_pct", "ph_to_sh_fund_pct", "eps_basic"))
        for c, v in zip(cols, vals):
            if v is not None:
                out.setdefault(c, {}).setdefault(name, round(v * sc, 4) if amount else v)
                done = True
    # persistency + yields within the analytical ratios block
    try:
        a = next(i for i, l in enumerate(lines) if re.search(r"analytical\s*ratios", l, re.I))
    except StopIteration:
        a = None
    if a is not None:
        sub = lines[a:a + 160]
        basis = "prem"
        for ln in sub:
            if re.search(r"number\s*of\s*polic", ln, re.I):
                basis = "pol"
            elif re.search(r"premium\s*basis", ln, re.I):
                basis = "prem"
            m = re.search(r"\b(13|25|37|49|61)\s*(?:st|th|nd|rd)?\s*month", ln, re.I)
            if m:
                t = tokens(ln[m.end():])
                if len(t) >= n:
                    for c, v in zip(cols, [parse_num(x) for x in t[-n:]]):
                        if v is not None:
                            out.setdefault(c, {}).setdefault(f"persist{m.group(1)}_{basis}", v)
        try:
            y0 = next(i for i, l in enumerate(sub) if re.search(r"without\s*unreali", l, re.I))
            ysub = sub[y0:y0 + 12]
            for name, lab in (("yield_par_pct", r"^\s*par\b"), ("yield_nonpar_pct", r"^\s*non\s*par\b")):
                _, vals = row(ysub, lab, n)
                if vals:
                    for c, v in zip(cols, vals):
                        if v is not None:
                            out.setdefault(c, {}).setdefault(name, v)
        except StopIteration:
            pass
        _, vals = row(sub, r"shareholders['’]?\s*fund\)?\s*$|on\s*shareholders", 0) if False else (None, None)
    for c, d in out.items():
        if d.get("fyp") is not None and d.get("renewal_prem") is not None and d.get("single_prem") is not None and "gwp" not in d:
            d["gwp"] = round(d["fyp"] + d["renewal_prem"] + d["single_prem"], 2)
        if all(d.get(k) is not None for k in ("bs_share_capital", "bs_reserves")) and "bs_net_worth" not in d:
            d["bs_net_worth"] = round(d["bs_share_capital"] + d["bs_reserves"] + (d.get("bs_fvca") or 0), 2)
        if d.get("benefits_net") is not None and "benefits_gross" not in d:
            d["benefits_gross"] = d["benefits_net"]
        if d.get("eom_amt") is not None and d.get("commission") is not None:
            d["opex"] = round(d["eom_amt"] - d["commission"], 4)
    return done


def parse_ixbrl(doc, out):
    """NSE integrated filing (XBRL rendered as HTML): 'Current Quarter' and 'Year to Date' columns, Rs lakh."""
    fy_i = next((i for i, l in enumerate(doc.lines) if re.search(r"first\s*year\s*premium", l, re.I)), None)
    if fy_i is None:
        return False
    i0 = next((i for i in range(fy_i, max(0, fy_i - 40), -1) if "Date of end of reporting period" in doc.lines[i]), None)
    if i0 is None:
        return False
    end = next((i for i in range(i0 + 1, len(doc.lines)) if "Segment Income" in doc.lines[i]), i0 + 300)
    lines = doc.lines[i0:end]
    m = next((re.search(r"(\d\d)-(\d\d)-(20\d\d)", l) for l in lines if "Date of end of reporting period" in l), None)
    if not m:
        return False
    y, mo = int(m.group(3)), int(m.group(2))
    doc.qend = (y, mo)
    cq, cy = fy_label(y, mo)
    cols = [cq, cy] if cq != cy else [cq]
    sc = 0.01 if re.search(r"lakh", " ".join(lines[:12]), re.I) else doc.scale(lines)
    stock = {"bs_share_capital": r"paid\s*up\s*equity\s*share\s*capital", "bs_reserves": r"reserves?\s*(?:&|and)\s*surplus",
             "bs_fvca": r"fair\s*value\s*change\s*account", "bs_inv_sh": r"^\(a\)\s+shareholders\b", "bs_inv_ph": r"policyholders\s*fund\s*excluding\s*linked",
             "bs_inv_linked": r"assets\s*held\s*to\s*cover\s*linked"}
    for name, lab in stock.items():
        for ln in lines:
            mm = re.search(lab, ln, re.I)
            if mm:
                t = tokens(ln[mm.end():])
                if t and parse_num(t[0]) is not None:
                    for c in cols:
                        out.setdefault(c, {})[name] = round(parse_num(t[0]) * sc, 4)
                break
    for ln in lines:
        mm = re.search(r"\b(13|25|37|49|61)\s*(?:st|th|nd|rd)?\s*month", ln, re.I)
        if mm:
            t = tokens(ln[mm.end():])
            if len(t) >= len(cols):
                for c, v in zip(cols, [parse_num(x) for x in t[-len(cols):]]):
                    if v is not None:
                        out.setdefault(c, {}).setdefault(f"persist{mm.group(1)}_prem", v)
    rows = [("opex", r"total\s*operating\s*expenses\s*related"), ("gwp", r"^\s*gross\s*premium\s*income\s{2}")] + \
        [r for r in RES_ROWS if not r[0].startswith("bs_") and r[0] != "opex"]
    for name, lab in rows:
        _, vals = row(lines, lab, len(cols))
        if not vals:
            continue
        amount = name not in ("solvency_ratio", "eom_ratio_pct", "ph_to_sh_fund_pct", "eps_basic")
        for c, v in zip(cols, vals):
            if v is not None:
                out.setdefault(c, {}).setdefault(name, round(v * sc, 4) if amount else v)
    for c, d in out.items():
        if all(d.get(k) is not None for k in ("bs_share_capital", "bs_reserves")) and "bs_net_worth" not in d:
            d["bs_net_worth"] = round(d["bs_share_capital"] + d["bs_reserves"] + (d.get("bs_fvca") or 0), 2)
        if d.get("benefits_net") is not None and "benefits_gross" not in d:
            d["benefits_gross"] = d["benefits_net"]
        if d.get("eom_amt") is not None and d.get("commission") is not None:
            d["opex"] = round(d["eom_amt"] - d["commission"], 4)
    return True


def parse(text):
    doc = Doc(text)
    out = {}
    if "Date of end of reporting period" in text and "Format for financial results by life insurance" in text:
        parse_ixbrl(doc, out)
    elif len(doc.sections) < 6:
        parse_results(doc, out)
    for key, spec in SPEC.items():
        idx = 0 if key == "L2" else None
        grab(doc, key, spec, 4, idx=idx if key != "L2" else None, out=out)
    lines = doc.block("L3", 0) if doc.sections.get("L3") else []
    if lines:
        cols = doc.columns(lines, 2)
        if cols:
            sc = doc.scale(lines)
            y, m = doc.qend
            lab_cur = fy_label(y, m)[0]
            lab_prev = fy_label(y - 1, m)[0]
            for name, label, *rest in BS:
                start = 0
                if name in ("inv_sh", "inv_ph"):
                    start = next((i for i, l in enumerate(lines) if re.search(r"application\s*of\s*funds|^\s*investments", l, re.I)), 0)
                _, vals = row(lines, label, 2, start=start)
                if vals:
                    for cc, v in zip(cols, vals):
                        if v is None:
                            continue
                        if cc not in ("cur", "prev"):
                            continue
                        lab = lab_cur if cc == "cur" else lab_prev
                        out.setdefault(lab, {})["bs_" + name] = round(v * sc, 4)
    parse_l22(doc, out)
    parse_channels(doc, out)
    parse_l45(doc, out)
    parse_l40(doc, out)
    for p, d in out.items():
        x = d.get("inv_to_networth_x")
        if x is not None and x > 200:
            d["inv_to_networth_x"] = round(x / 100, 2)
        if d.get("debt_equity") is not None and abs(d["debt_equity"]) > 5:
            del d["debt_equity"]
        sr = d.get("solvency_ratio")
        if sr is not None and 0 < sr < 10:
            d["solvency_ratio"] = round(sr * 100, 1)
        for k in list(d):
            if k.startswith("persist") and d[k] is not None and 0 < d[k] <= 1:
                d[k] = round(d[k] * 100, 2)
            if k.startswith("persist") and d[k] == 0:
                d[k] = None
    return {"quarter_end": f"{doc.qend[0]}-{doc.qend[1]:02d}" if doc.qend else None, "unit": doc.unit_default,
            "forms": sorted(doc.sections), "periods": out}


def html_tables_to_text(s):
    import html as _h
    out = []
    for r in re.findall(r"<tr[^>]*>(.*?)</tr>", s, re.S | re.I):
        cells = [_h.unescape(re.sub(r"\s+", " ", re.sub("<[^>]+>", " ", c))).strip() for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, re.S | re.I)]
        out.append("    ".join(c for c in cells if c))
    return "\n".join(out)


def to_text(p):
    p = Path(p)
    if p.suffix.lower() in (".html", ".htm"):
        return html_tables_to_text(p.read_text(errors="ignore"))
    if p.suffix.lower() == ".pdf":
        return subprocess.run(["pdftotext", "-layout", str(p), "-"], capture_output=True, text=True).stdout
    return p.read_text(errors="ignore")


def main():
    if len(sys.argv) > 1 and sys.argv[1] != "--build":
        text = to_text(sys.argv[1])
        if "--debug" in sys.argv:
            d = Doc(text)
            key = sys.argv[sys.argv.index("--debug") + 1]
            print(d.qend, d.unit_default, {k: len(v) for k, v in d.sections.items()})
            print("\n".join(d.block(key)[:80]))
            return
        print(json.dumps(parse(text), indent=1))


if __name__ == "__main__":
    main()


# ---------------------------------------------------------------- build financials.json
MANIFEST = ROOT / "data" / "benchmark" / "sources" / "disclosures.json"
OUTFILE = ROOT / "data" / "financials.json"
PERIOD_MONTHS = {"Q": 3, "H1": 6, "9M": 9, "FY": 12}


def months_of(label):
    if label.startswith("Q"):
        return 3
    return PERIOD_MONTHS.get(label.split()[0], 12)


def period_sort_key(label):
    """'Q2 FY27' -> (27, 2, 0); 'H1 FY27' -> (27, 2, 1); 'FY26' -> (26, 4, 1)."""
    m = re.match(r"(?:(Q[1-4]|H1|9M)\s+)?FY(\d\d)", label)
    if not m:
        return (0, 0, 0)
    kind, fy = m.group(1) or "FY", int(m.group(2))
    q = {"Q1": 1, "Q2": 2, "Q3": 3, "Q4": 4, "H1": 2, "9M": 3, "FY": 4}[kind]
    return (fy, q, 0 if kind.startswith("Q") else 1)


def prior_label(label):
    m = re.match(r"(?:(Q[1-4]|H1|9M)\s+)?FY(\d\d)", label)
    kind, fy = m.group(1), int(m.group(2))
    return (f"{kind} FY{fy - 1:02d}" if kind else f"FY{fy - 1:02d}")


def derive(per):
    """Add ratios and growth to each period's raw numbers."""
    for lab, d in per.items():
        if d.get("gwp") is None and all(d.get(k) is not None for k in ("fyp", "renewal_prem", "single_prem")):
            d["gwp"] = round(d["fyp"] + d["renewal_prem"] + d["single_prem"], 2)
        g = d.get("gwp")
        mo = months_of(lab)

        def r(a, b, k=100):
            return round(a / b * k, 2) if a is not None and b not in (None, 0) else None
        if g:
            d["nbp"] = round((d.get("fyp") or 0) + (d.get("single_prem") or 0), 2) if d.get("fyp") is not None else None
            d["ape"] = round((d.get("fyp") or 0) + 0.1 * (d.get("single_prem") or 0), 2) if d.get("fyp") is not None else None
            d["renewal_share_pct"] = r(d.get("renewal_prem"), g)
            d["single_share_pct"] = r(d.get("single_prem"), g)
            d["opex_ratio_pct"] = r(d.get("opex"), g)
            d["commission_ratio_pct"] = d["comm_ratio_pct"] if d.get("comm_ratio_pct") is not None else r(d.get("commission"), g)
            if d.get("opex") is not None and d.get("commission") is not None:
                d["cost_ratio_pct"] = r(d["opex"] + d["commission"], g)
            d["benefits_ratio_pct"] = r(d.get("benefits_gross"), g)
            d["surrender_ratio_pct"] = r(d.get("surrenders"), g)
            d["pat_margin_pct"] = r(d.get("pat"), g)
            d["emp_cost_ratio_pct"] = r(d.get("emp_cost"), g)
            d["advt_ratio_pct"] = r(d.get("advt"), g)
        if all(d.get(k) is not None for k in ("bs_inv_sh", "bs_inv_ph", "bs_inv_linked")):
            d["aum"] = round(d["bs_inv_sh"] + d["bs_inv_ph"] + d["bs_inv_linked"], 2)
            d["linked_aum_share_pct"] = r(d["bs_inv_linked"], d["aum"])
        t = d.get("ind_prem_total")
        if t:
            for ch in ("agents", "banks", "other_ca", "brokers", "online", "direct_other", "imf", "posp", "web_agg"):
                if d.get(f"ind_prem_{ch}") is not None:
                    d[f"mix_{ch}_pct"] = r(d[f"ind_prem_{ch}"], t)
            if d.get("ind_prem_online") is not None or d.get("ind_prem_direct_other") is not None:
                d["mix_direct_pct"] = r((d.get("ind_prem_online") or 0) + (d.get("ind_prem_direct_other") or 0), t)
            if d.get("ind_pol_total"):
                d["ind_ticket_nb_inr"] = round(t * 1e7 / d["ind_pol_total"])
        if d.get("death_claims_settled") is not None and d.get("death_claims_repudiated") is not None:
            den = d["death_claims_settled"] + d["death_claims_repudiated"] + (d.get("death_claims_rejected") or 0)
            if den:
                d["death_csr_count_pct"] = round(d["death_claims_settled"] / den * 100, 2)
    # stock items (balance sheet, headcount) are reported at quarter end: copy them to the YTD label of the same date
    for lab in list(per):
        if lab.startswith("Q"):
            m = re.match(r"Q([1-4]) FY(\d\d)", lab)
            ytd = {"1": None, "2": f"H1 FY{m.group(2)}", "3": f"9M FY{m.group(2)}", "4": f"FY{m.group(2)}"}[m.group(1)]
            if ytd and ytd in per:
                for k, v in per[lab].items():
                    if (k.startswith("bs_") or k in ("aum", "linked_aum_share_pct", "employees", "offices", "agents", "ca_banks", "brokers_count")) and k not in per[ytd]:
                        per[ytd][k] = v
    for lab, d in per.items():
        mo = months_of(lab)
        nw, pnw = d.get("bs_net_worth"), (per.get(prior_label(lab)) or {}).get("bs_net_worth")
        if d.get("pat") is not None and nw:
            avg = (nw + pnw) / 2 if pnw else nw
            d["roe_pct"] = round(d["pat"] * 12 / mo / avg * 100, 2)
        if d.get("gwp") and d.get("employees"):
            d["gwp_per_employee_lakh"] = round(d["gwp"] * 100 / d["employees"] * 12 / mo, 2)
        if d.get("ind_prem_agents") and d.get("agents"):
            d["nbp_per_agent_inr"] = round(d["ind_prem_agents"] * 1e7 / d["agents"])
        if d.get("emp_attrition_q") and d.get("emp_open_q"):
            d["emp_attrition_annual_pct"] = round(d["emp_attrition_q"] / d["emp_open_q"] * 400, 1)
        if d.get("agent_attrition_q") and d.get("agent_open_q"):
            d["agent_attrition_annual_pct"] = round(d["agent_attrition_q"] / d["agent_open_q"] * 400, 1)
        prev = per.get(prior_label(lab))
        if prev:
            for k in ("gwp", "fyp", "renewal_prem", "single_prem", "nbp", "ape", "pat", "opex", "commission", "benefits_gross",
                      "aum", "bs_net_worth", "ind_prem_total", "grp_prem_total", "ind_pol_total", "employees", "agents", "surrenders"):
                a, b = d.get(k), prev.get(k)
                if a is not None and b not in (None, 0) and (b > 0 or k == "pat"):
                    d[f"{k}_yoy_pct"] = round((a - b) / abs(b) * 100, 1)
    return per


def build():
    man = json.loads(MANIFEST.read_text())
    tmp = Path("/tmp") / "disc_build"
    tmp.mkdir(exist_ok=True)
    comp = {}
    for doc in sorted(man["documents"], key=lambda d: d["qend"]):
        texts = []
        for f in doc["files"]:
            local = tmp / Path(f).name
            if not local.exists():
                blob = subprocess.run(["git", "-C", str(ROOT), "show", f"origin/raw-sources:{f}"], capture_output=True).stdout
                local.write_bytes(blob)
            texts.append(to_text(local))
        res = parse("\n".join(texts))
        if res["quarter_end"] != doc["qend"]:
            print(f"WARN {doc['company']} {doc['qend']}: parsed quarter {res['quarter_end']}", file=sys.stderr)
        c = comp.setdefault(doc["company"], {"periods": {}, "sources": {}})
        for lab, vals in res["periods"].items():
            # newer filings restate older periods: later documents overwrite
            c["periods"].setdefault(lab, {}).update(vals)
            c["sources"][lab] = doc.get("url") or doc["files"][0]
    for cid, c in comp.items():
        derive(c["periods"])
        # keep the last two years: FY25, Q4 FY25 and everything from FY26 on (older columns only feed growth rates)
        for lab in list(c["periods"]):
            if period_sort_key(lab)[0] < 26 and lab not in ("FY25", "Q4 FY25"):
                del c["periods"][lab]
                c["sources"].pop(lab, None)
        c["periods"] = dict(sorted(c["periods"].items(), key=lambda kv: period_sort_key(kv[0])))
    labels = sorted({l for c in comp.values() for l in c["periods"]}, key=period_sort_key)
    out = {"built_at": date.today().isoformat(), "unit": "Rs crore unless stated", "periods": labels,
           "metrics": METRIC_META, "companies": comp}
    OUTFILE.write_text(json.dumps(out, separators=(",", ":"), ensure_ascii=False))
    print(f"wrote {OUTFILE.relative_to(ROOT)}: {len(comp)} insurers, {len(labels)} periods ({', '.join(labels)})")
    for cid, c in sorted(comp.items()):
        print(f"  {cid:16s} " + " ".join(f"{l}:{len(v)}" for l, v in c["periods"].items()))


# id: [label, group, unit, direction(+1 higher better, -1 lower better, 0 neutral), definition]
METRIC_META = {
    "gwp": ["Gross written premium", "Premium", "cr", 1, "Total premium income (first year + renewal + single), form L-4."],
    "gwp_yoy_pct": ["GWP growth", "Premium", "%", 1, "Change in gross premium against the same period last year."],
    "fyp": ["First-year premium", "Premium", "cr", 1, "Regular-premium new business in its first year (L-4)."],
    "single_prem": ["Single premium", "Premium", "cr", 0, "One-time premiums, individual and group (L-4)."],
    "renewal_prem": ["Renewal premium", "Premium", "cr", 1, "Premiums from policies sold in earlier years (L-4)."],
    "nbp": ["New business premium", "Premium", "cr", 1, "First-year plus single premium."],
    "nbp_yoy_pct": ["New business growth", "Premium", "%", 1, "Change in first-year + single premium against the same period last year."],
    "ape": ["APE (approx.)", "Premium", "cr", 1, "First-year premium + 10% of single premium. Approximation from L-4, includes group; insurers' own APE may differ."],
    "ape_yoy_pct": ["APE growth (approx.)", "Premium", "%", 1, "Change in approximate APE against the same period last year."],
    "renewal_prem_yoy_pct": ["Renewal growth", "Premium", "%", 1, "Change in renewal premium against last year."],
    "renewal_share_pct": ["Renewal share of premium", "Premium", "%", 1, "Renewal premium as a share of gross premium; higher means a more stable book."],
    "single_share_pct": ["Single-premium share", "Premium", "%", 0, "Single premium as a share of gross premium."],
    "nb_linked_share_pct": ["ULIP share of individual NB", "Premium", "%", 0, "Linked new business premium as a share of individual new business (L-22)."],
    "nb_single_share_pct": ["Single share of individual NB", "Premium", "%", 0, "Single premium share of individual new business (L-22)."],
    "ticket_ind_inr": ["Average ticket size (Rs)", "Premium", "inr", 0, "Average individual non-single premium per policy (L-22)."],
    "ind_prem_total": ["Individual new business premium", "Channels", "cr", 1, "Individual premium acquired in the period, all channels (L-38)."],
    "ind_prem_total_yoy_pct": ["Individual NB growth", "Channels", "%", 1, "Change in individual new business premium against last year (L-38)."],
    "ind_pol_total": ["Individual policies sold", "Channels", "num", 1, "Number of individual policies sold (L-38)."],
    "ind_pol_total_yoy_pct": ["Policies sold growth", "Channels", "%", 1, "Change in individual policies sold against last year."],
    "mix_agents_pct": ["Agency share of individual NB", "Channels", "%", 0, "Share of individual new business premium from individual agents (L-38)."],
    "mix_banks_pct": ["Bancassurance share", "Channels", "%", 0, "Share from corporate agents that are banks (L-38)."],
    "mix_other_ca_pct": ["Other corporate agents share", "Channels", "%", 0, "Share from non-bank corporate agents (L-38)."],
    "mix_brokers_pct": ["Broker share", "Channels", "%", 0, "Share from insurance brokers (L-38)."],
    "mix_direct_pct": ["Direct share (online + own sales)", "Channels", "%", 0, "Share from direct business, online and the insurer's own sales force (L-38)."],
    "mix_online_pct": ["Online direct share", "Channels", "%", 0, "Share bought on the insurer's own website (L-38)."],
    "grp_prem_total": ["Group new business premium", "Channels", "cr", 1, "Group premium acquired in the period (L-37)."],
    "grp_lives_total": ["Group lives covered", "Channels", "num", 1, "Lives covered under group schemes sold in the period (L-37)."],
    "pat": ["Profit after tax", "Profitability", "cr", 1, "Shareholders' profit after tax (L-2)."],
    "pat_yoy_pct": ["PAT growth", "Profitability", "%", 1, "Change in profit after tax against last year."],
    "pbt": ["Profit before tax", "Profitability", "cr", 1, "Shareholders' profit before tax (L-2)."],
    "pat_margin_pct": ["PAT / premium", "Profitability", "%", 1, "Profit after tax as a share of gross premium."],
    "pat_to_income_pct": ["PAT / total income", "Profitability", "%", 1, "Profit after tax over total income (L-22)."],
    "roe_pct": ["Return on equity (annualised)", "Profitability", "%", 1, "Annualised profit after tax over average net worth (opening a year earlier and closing)."],
    "ph_transfer": ["Surplus transferred from policyholders", "Profitability", "cr", 1, "Amount moved from the policyholders' account to shareholders (L-2)."],
    "eps_basic": ["EPS, basic (Rs, not annualised)", "Profitability", "inr", 1, "Earnings per share for the period (L-22)."],
    "commission": ["Commission", "Costs", "cr", -1, "Gross commission and rewards paid (L-5)."],
    "commission_ratio_pct": ["Commission ratio", "Costs", "%", -1, "Commission as a share of gross premium."],
    "opex": ["Operating expenses", "Costs", "cr", -1, "Operating expenses related to insurance business (L-6)."],
    "opex_ratio_pct": ["Opex ratio", "Costs", "%", -1, "Operating expenses as a share of gross premium."],
    "cost_ratio_pct": ["Total cost ratio", "Costs", "%", -1, "Commission plus operating expenses over gross premium."],
    "eom_ratio_pct": ["Expense of management ratio", "Costs", "%", -1, "Expenses of management to gross direct premium, as reported in L-22 (the IRDAI EoM measure)."],
    "emp_cost": ["Employee cost", "Costs", "cr", 0, "Employees' remuneration and welfare (L-6)."],
    "emp_cost_ratio_pct": ["Employee cost / premium", "Costs", "%", -1, "Employee cost as a share of gross premium."],
    "advt": ["Advertisement & publicity", "Costs", "cr", 0, "Advertising spend (L-6)."],
    "advt_ratio_pct": ["Advertising / premium", "Costs", "%", 0, "Advertising as a share of gross premium."],
    "bdsp_nbp_pct": ["Sales promotion / NB premium", "Costs", "%", -1, "Business development and sales promotion expenses over new business premium (L-22)."],
    "it_exp": ["IT expenses", "Costs", "cr", 0, "Information technology expenses (L-6)."],
    "benefits_gross": ["Benefits paid (gross)", "Claims & benefits", "cr", 0, "All benefits paid before reinsurance: death, maturity, annuity, surrender and others (L-7)."],
    "benefits_ratio_pct": ["Benefits / premium", "Claims & benefits", "%", 0, "Gross benefits paid as a share of gross premium."],
    "death_claims": ["Death claims paid", "Claims & benefits", "cr", 0, "Claims by death, gross (L-7)."],
    "maturity_claims": ["Maturity claims paid", "Claims & benefits", "cr", 0, "Claims by maturity (L-7)."],
    "surrenders": ["Surrenders paid", "Claims & benefits", "cr", -1, "Surrender value paid (L-7)."],
    "surrender_ratio_pct": ["Surrenders / premium", "Claims & benefits", "%", -1, "Surrenders paid as a share of gross premium."],
    "death_claims_intimated": ["Death claims reported (count)", "Claims & benefits", "num", 0, "Individual death claims intimated in the period (L-40)."],
    "death_claims_repudiated": ["Death claims repudiated (count)", "Claims & benefits", "num", -1, "Individual death claims repudiated (L-40)."],
    "death_csr_count_pct": ["Death claims settled (by count)", "Claims & benefits", "%", 1, "Settled over settled + repudiated + rejected, individual death claims (L-40)."],
    "bs_net_worth": ["Net worth", "Balance sheet", "cr", 1, "Shareholders' funds: capital, reserves and fair value change (L-3)."],
    "bs_net_worth_yoy_pct": ["Net worth growth", "Balance sheet", "%", 1, "Change in net worth over a year."],
    "aum": ["Assets under management", "Balance sheet", "cr", 1, "Shareholders' + policyholders' investments + assets held for linked liabilities (L-3)."],
    "aum_yoy_pct": ["AUM growth", "Balance sheet", "%", 1, "Change in AUM over a year."],
    "linked_aum_share_pct": ["Linked share of AUM", "Balance sheet", "%", 0, "Assets held for unit-linked liabilities as a share of AUM."],
    "bs_policy_liab": ["Policy liabilities (non-linked)", "Balance sheet", "cr", 0, "Actuarial liabilities for non-linked policies (L-3)."],
    "bs_borrowings": ["Borrowings", "Balance sheet", "cr", 0, "Subordinated debt and other borrowings (L-3)."],
    "bs_bs_total": ["Balance sheet size", "Balance sheet", "cr", 0, "Total of the balance sheet (L-3)."],
    "solvency_ratio": ["Solvency ratio", "Balance sheet", "%", 1, "Available over required solvency margin; IRDAI minimum is 150% (L-22/L-32)."],
    "debt_equity": ["Debt / equity", "Balance sheet", "x", -1, "Debt to equity (L-22)."],
    "bvps": ["Book value per share (Rs)", "Balance sheet", "inr", 1, "Book value per share (L-22)."],
    "foreign_holding_pct": ["Foreign shareholding", "Balance sheet", "%", 0, "Share of equity held by foreign shareholders (L-22)."],
    "yield_sh_pct": ["Yield: shareholders' funds", "Investments", "%", 1, "Investment yield on shareholders' funds, without unrealised gains, not annualised (L-22)."],
    "yield_par_pct": ["Yield: par fund", "Investments", "%", 1, "Yield on participating policyholders' funds, without unrealised gains, not annualised (L-22)."],
    "yield_nonpar_pct": ["Yield: non-par fund", "Investments", "%", 1, "Yield on non-participating policyholders' funds, without unrealised gains, not annualised (L-22)."],
    "inv_to_networth_x": ["Investments / net worth", "Investments", "x", 0, "Total investments over capital + reserves (L-22)."],
    "net_retention_pct": ["Net retention", "Investments", "%", 0, "Premium kept after reinsurance (L-22)."],
    "persist13_prem": ["13th month persistency (premium)", "Persistency", "%", 1, "Share of regular premium still paying in month 13, individual business (L-22)."],
    "persist25_prem": ["25th month persistency (premium)", "Persistency", "%", 1, "Month 25, premium basis (L-22)."],
    "persist37_prem": ["37th month persistency (premium)", "Persistency", "%", 1, "Month 37, premium basis (L-22)."],
    "persist49_prem": ["49th month persistency (premium)", "Persistency", "%", 1, "Month 49, premium basis (L-22)."],
    "persist61_prem": ["61st month persistency (premium)", "Persistency", "%", 1, "Month 61, premium basis (L-22)."],
    "persist13_pol": ["13th month persistency (policies)", "Persistency", "%", 1, "Share of policies still in force in month 13 (L-22)."],
    "persist61_pol": ["61st month persistency (policies)", "Persistency", "%", 1, "Month 61, number-of-policies basis (L-22)."],
    "employees": ["Employees", "People & network", "num", 0, "On-roll employees at quarter end (L-45)."],
    "gwp_per_employee_lakh": ["Premium per employee (Rs lakh, annualised)", "People & network", "lakh", 1, "Gross premium per employee, annualised."],
    "emp_attrition_annual_pct": ["Employee attrition (annualised)", "People & network", "%", -1, "Employees who left in the quarter over opening headcount, x4 (L-45)."],
    "agents": ["Individual agents", "People & network", "num", 1, "Individual agents at quarter end (L-45)."],
    "agent_attrition_annual_pct": ["Agent & intermediary attrition (annualised)", "People & network", "%", -1, "Agents and intermediaries who left in the quarter over opening count, x4 (L-45)."],
    "nbp_per_agent_inr": ["Individual NB per agent (Rs)", "People & network", "inr", 1, "Agency individual new business premium over agents at period end."],
    "offices": ["Offices", "People & network", "num", 0, "Branches at period end (L-45)."],
}

if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "--build":
    build()
