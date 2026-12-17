#!/usr/bin/env python3
"""trader-deals: NSE bulk and block deals, read from NSE's public daily files. Replaces the US pack's Congress tracker.

  deals.py latest [--symbols A,B] [--min-cr 5] [--all]     today's (latest published) bulk + block deals
  deals.py latest --offline DIR                            DIR holds bulk.csv and block.csv

A bulk deal is 0.5% or more of a company's shares traded in a day; a block deal is a large negotiated trade in a
special window. They are public and published after the close. They show WHO moved big size, not why, and not
what happens next: this is not inside information. SEBI insider-trading (PIT) disclosures are the manual route:
nseindia.com > Companies Listing > Corporate Filings > Insider Trading Disclosures."""
import argparse
import csv
import datetime
import io
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nsecore as C  # noqa: E402

URLS = {"bulk": "https://nsearchives.nseindia.com/content/equities/bulk.csv",
        "block": "https://nsearchives.nseindia.com/content/equities/block.csv"}
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"


def parse_deals(text, kind):
    out = []
    rdr = csv.reader(io.StringIO(text.lstrip("\ufeff")))
    head = None
    for row in rdr:
        row = [c.strip() for c in row]
        if not any(row):
            continue
        low = [c.lower() for c in row]
        if head is None:
            if "symbol" in low:
                head = low
            continue
        d = dict(zip(head, row))
        qty = C.fnum((d.get("quantity traded") or "").replace(",", ""))
        px = next((C.fnum(v.replace(",", "")) for k, v in d.items() if k.startswith("trade price")), None)
        side = (d.get("buy/sell") or d.get("buy / sell") or "").upper()
        if not (d.get("symbol") and qty and px and side[:1] in ("B", "S")):
            continue
        try:
            day = datetime.datetime.strptime(d.get("date", "")[:11].title(), "%d-%b-%Y").date().isoformat()
        except ValueError:
            day = d.get("date", "")
        out.append({"kind": kind, "date": day, "symbol": d["symbol"].upper(), "name": d.get("security name", ""),
                    "client": d.get("client name", ""), "side": "BUY" if side[0] == "B" else "SELL", "qty": qty, "price": px,
                    "value_cr": round(qty * px / 1e7, 2), "remarks": d.get("remarks", "")})
    return out


def fetch(kind, offline):
    if offline:
        p = os.path.join(offline, kind + ".csv")
        if not os.path.exists(p):
            raise C.CoreError("no %s" % p)
        return open(p, encoding="utf-8-sig").read()
    req = urllib.request.Request(URLS[kind], headers={"User-Agent": UA, "Referer": "https://www.nseindia.com/"}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read().decode("utf-8-sig", "replace")
    except Exception as e:
        raise C.CoreError("could not download NSE's %s deals file (%s). NSE blocks some automated clients: download it from "
                          "nseindia.com > Market Data > Bulk and Block Deals and use --offline." % (kind, e))


def held_symbols(path):
    pf = C.read_json(path, None) or {}
    return {p["symbol"].upper() for p in pf.get("positions", [])}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    l = sub.add_parser("latest")
    l.add_argument("--symbols")
    l.add_argument("--min-cr", type=float, default=0.0, help="only deals worth at least this many rupees crore")
    l.add_argument("--all", action="store_true", help="also show deals already shown")
    l.add_argument("--offline")
    l.add_argument("--portfolio", default="trader/portfolio.json")
    l.add_argument("--state", default="trader/state/deals.json")
    l.add_argument("--limit", type=int, default=30)
    l.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    deals, errs = [], []
    for kind in ("bulk", "block"):
        try:
            deals += parse_deals(fetch(kind, a.offline), kind)
        except C.CoreError as e:
            errs.append(str(e))
    if not deals:
        print("\n".join(errs) or "No deals in the files.")
        return 1
    want = {s.strip().upper() for s in a.symbols.split(",")} if a.symbols else None
    held = held_symbols(a.portfolio)
    state = C.read_json(a.state, None) or {"seen": []}
    seen = set(state["seen"])
    show = []
    for d in sorted(deals, key=lambda x: -x["value_cr"]):
        key = "%s|%s|%s|%s|%s|%s" % (d["date"], d["symbol"], d["client"], d["side"], d["qty"], d["price"])
        d["key"] = key
        if want and d["symbol"] not in want:
            continue
        if d["value_cr"] < a.min_cr or (key in seen and not a.all):
            continue
        show.append(d)
    print("NSE bulk and block deals (%d rows read, %d shown)." % (len(deals), len(show)))
    for d in show[:a.limit]:
        flag = "   <- you hold this" if d["symbol"] in held else ""
        print("  %s %-5s %-12s %-4s %12s sh @ %s = %s cr  %s%s" % (d["date"], d["kind"], d["symbol"], d["side"], "{:,.0f}".format(d["qty"]),
                                                                  C.inr(d["price"]), d["value_cr"], d["client"][:40], flag))
    for e in errs:
        print("note:", e)
    if not show:
        print("Nothing new.")
    print("Public filings, published after the close. They show who traded size, not why; they are not a buy or sell signal.")
    if not a.dry_run:
        state["seen"] = sorted(seen | {d["key"] for d in show})[-5000:]
        C.write_json(a.state, state)
    return 0 if show else 1


if __name__ == "__main__":
    sys.exit(main())
