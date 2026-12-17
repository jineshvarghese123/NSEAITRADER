#!/usr/bin/env python3
"""trader-scanner: find NSE chart setups on daily, hourly and intraday bars (Upstox data, read-only).

  scan.py universe [--index nifty500] [--instruments FILE] [--index-csv FILE]
  scan.py daily   [--symbols A,B] [--watchlist FILE] [--limit N]      swing setups on daily bars
  scan.py hourly  [...]                                               the same rules on 1-hour bars
  scan.py orb [--at 10:00] [--or-minutes 15]                          opening-range breakouts, 5-min bars

A scan is a list of charts that match a rule, not a list of stocks to buy."""
import argparse
import csv
import datetime
import io
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nsecore as C  # noqa: E402

INDEX_URL = "https://nsearchives.nseindia.com/content/indices/ind_%slist.csv"
INDEX_NAMES = {"nifty50": "nifty50", "niftynext50": "niftynext50", "nifty100": "nifty100",
               "nifty200": "nifty200", "nifty500": "nifty500", "midcap150": "niftymidcap150",
               "smallcap250": "niftysmallcap250"}
UNIVERSE = "trader/universe.txt"
INSTR_CACHE = "trader/cache/NSE.json.gz"
NOTE = "A scan is a list of charts that match a rule, not a list of stocks to buy."
SETUPS = [("breakout", "closed above the highest high of the prior 20 bars"),
          ("near_high", "within 3% of its 250-bar high, above its 200-bar average"),
          ("pullback", "uptrend that dipped to the 20-bar average and closed back above it"),
          ("bull_flag", "up >10% over 10 bars, then 5 closes inside a 5% range"),
          ("reclaim_ma20", "closed back above the 20-bar average"),
          ("oversold", "RSI 14 under 30"),
          ("oversold_bounce", "RSI 14 was under 30 on the bar before and this bar closed up")]


def browser_get(url, timeout=40):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) nse-trader-skills/1.0",
                                               "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


# ---------------------------------------------------------------- setups
def find_setups(bars):
    """Setups on the LAST bar. Needs 60+ bars. Returns (setups, facts) or (None, reason)."""
    if len(bars) < 60:
        return None, "only %d bars" % len(bars)
    c = [b["c"] for b in bars]
    h = [b["h"] for b in bars]
    l = [b["l"] for b in bars]
    v = [b["v"] for b in bars]
    out = []
    prior_hi = max(h[-21:-1])
    prev_prior_hi = max(h[-22:-2])
    fresh = c[-1] > prior_hi and c[-2] <= prev_prior_hi
    avg_v = sum(v[-21:-1]) / 20.0 or 1.0
    if fresh:
        out.append("breakout")
    ma200 = C.sma(c, 200)
    ma50 = C.sma(c, 50)
    hi250 = max(h[-250:])
    if c[-1] >= hi250 * 0.97 and (ma200 is None or c[-1] > ma200) and not fresh:
        out.append("near_high")
    e20 = C.ema(c, 20)
    up = (ma200 is not None and ma50 is not None and ma50 > ma200 and c[-1] > ma50) or \
         (ma200 is None and ma50 is not None and c[-1] > ma50)
    if up and e20 and min(l[-3:]) <= e20 * 1.005 and c[-1] > e20 and c[-1] > c[-2]:
        out.append("pullback")
    if c[-16] > 0 and c[-6] / c[-16] - 1 > 0.10 and (max(c[-5:]) - min(c[-5:])) / min(c[-5:]) <= 0.05:
        out.append("bull_flag")
    m20, m20p = C.sma(c, 20), C.sma(c[:-1], 20)
    if m20 and m20p and c[-2] < m20p and c[-1] > m20:
        out.append("reclaim_ma20")
    r, rp = C.rsi(c), C.rsi(c[:-1])
    if r is not None and r < 30:
        out.append("oversold")
    if rp is not None and rp < 30 and c[-1] > c[-2]:
        out.append("oversold_bounce")
    facts = {"close": c[-1], "t": bars[-1]["t"], "rsi": round(r, 1) if r is not None else None,
             "vol_x": round(v[-1] / avg_v, 2), "above_200": (c[-1] > ma200) if ma200 else None,
             "level": round(prior_hi, 2), "atr": round(C.atr(bars) or 0, 2)}
    return out, facts


def scan_symbols(src, symbols, tf, now_utc, min_price, min_turnover_cr, progress=None):
    hits, failed, scanned, thin = [], [], 0, 0
    per_day = 375.0 / C.TF[tf][2]
    for i, sym in enumerate(symbols, 1):
        try:
            bars = src.bars(sym, tf, now_utc, days=420 if tf == "1d" else 120)
        except C.CoreError as e:
            failed.append((sym, str(e)[:80]))
            continue
        setups, facts = find_setups(bars)
        if setups is None:
            failed.append((sym, facts))
            continue
        last20 = bars[-20:]
        turnover = sum(b["c"] * b["v"] for b in last20) / len(last20) * per_day
        facts["turnover_cr"] = round(C.crore(turnover), 1)
        if facts["close"] < min_price or C.crore(turnover) < min_turnover_cr:
            thin += 1
            continue
        scanned += 1
        if setups:
            hits.append(dict(facts, symbol=sym, setups=setups))
        if progress and i % 50 == 0:
            progress("  %d/%d charts read" % (i, len(symbols)))
    hits.sort(key=lambda x: -x["turnover_cr"])
    return {"hits": hits, "failed": failed, "scanned": scanned, "thin": thin}


# ---------------------------------------------------------------- opening range
def orb_hit(bars, day, cutoff_ist, or_minutes=15):
    """Opening-range breakout on 5-minute bars of `day`. bars: completed bars. Returns dict or None;
    raises ValueError('unusable') when a bar between the open and the cutoff is missing."""
    n_range = or_minutes // 5
    ses = C.session(day)
    day_bars = C.session_bars(bars, day)
    if len(day_bars) < n_range:
        raise ValueError("unusable")
    start = datetime.datetime.combine(day, ses[0])
    want = []
    t = start
    while t + datetime.timedelta(minutes=5) <= cutoff_ist:
        want.append(t.strftime("%Y-%m-%dT%H:%M"))
        t += datetime.timedelta(minutes=5)
    have = {b["t"]: b for b in day_bars}
    if any(w not in have for w in want):
        raise ValueError("unusable")
    rng = [have[w] for w in want[:n_range]]
    hi, lo = max(b["h"] for b in rng), min(b["l"] for b in rng)
    for w in want[n_range:]:
        b = have[w]
        if b["c"] > hi:
            return {"range_high": hi, "range_low": lo, "bar": w[11:], "close": b["c"],
                    "trigger_time": C.bar_end(b, "5m").strftime("%H:%M"),
                    "over_pct": round((b["c"] / hi - 1) * 100, 2), "vol_x": None}
    return None


# ---------------------------------------------------------------- universe
def parse_index_csv(text):
    rows = list(csv.DictReader(io.StringIO(text)))
    out = []
    for r in rows:
        r = {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
        sym = r.get("symbol")
        if sym:
            out.append((sym.upper(), r.get("company name", sym), r.get("series", "EQ")))
    return out


def read_universe(path):
    out = []
    if not os.path.exists(path):
        raise C.CoreError("no %s: run `scan.py universe` first, or pass --symbols" % path)
    for line in open(path):
        line = line.strip()
        if line and not line.startswith("#"):
            out.append(line.split("|")[0])
    return out


def cmd_universe(a):
    inst_path = a.instruments or INSTR_CACHE
    if not a.instruments:
        os.makedirs(os.path.dirname(inst_path), exist_ok=True)
        try:
            open(inst_path, "wb").write(browser_get(C.INSTRUMENTS_URL))
        except Exception as e:
            if not os.path.exists(inst_path):
                print("Could not download Upstox's NSE instrument list (%s). Download %s yourself, then run "
                      "scan.py universe --instruments FILE." % (e, C.INSTRUMENTS_URL))
                return 1
            print("Download failed (%s); using the saved copy." % e)
    inst = C.load_instruments(inst_path)
    chosen = None
    if a.index_csv or a.index:
        try:
            text = open(a.index_csv).read() if a.index_csv else browser_get(INDEX_URL % INDEX_NAMES[a.index]).decode("utf-8-sig")
            chosen = [s for s, _, ser in parse_index_csv(text) if ser in ("EQ", "")]
        except Exception as e:
            print("Could not read the %s list (%s). Use --index-csv FILE (NSE's CSV) or --index all." % (a.index, e))
            return 1
    syms = sorted(s for s in (chosen if chosen is not None else inst) if s in inst)
    if chosen is not None and len(syms) < len(chosen):
        print("%d of %d index symbols are not in Upstox's list (renamed or delisted) and were dropped."
              % (len(chosen) - len(syms), len(chosen)))
    os.makedirs(os.path.dirname(UNIVERSE) or ".", exist_ok=True)
    with open(a.out, "w") as f:
        f.write("# SYMBOL|Name|instrument_key  (%s, %s)\n" % (a.index or "all NSE EQ", datetime.date.today()))
        for s in syms:
            f.write("%s|%s|%s\n" % (s, inst[s]["name"], inst[s]["key"]))
    print("Wrote %d symbols to %s (%s)." % (len(syms), a.out, a.index or "every NSE cash-equity instrument"))
    if chosen is None and len(syms) > 1500:
        print("That is a lot of charts: each scan makes one request per symbol, and Upstox rate-limits. "
              "A liquid list (--index nifty500) is a better swing universe.")
    return 0


# ---------------------------------------------------------------- commands
def load_source(a):
    return C.make_source(a.offline, a.instruments, a.universe)


def pick_symbols(a):
    if a.symbols:
        syms = [s.strip().upper() for s in a.symbols.split(",") if s.strip()]
    elif a.watchlist:
        doc = C.read_json(a.watchlist, {}) or {}
        syms = [h["symbol"] for h in doc.get("hits", [])]
    else:
        syms = read_universe(a.universe)
    return syms[:a.limit] if a.limit else syms


def cmd_scan(a, tf):
    now = C.parse_now(a.now)
    st = C.market_status(now)
    src = load_source(a)
    syms = pick_symbols(a)
    if not syms:
        print("Nothing to scan.")
        return 1
    note = st["note"]
    res = scan_symbols(src, syms, tf, now, a.min_price, a.min_turnover_cr,
                       progress=None if a.json else lambda m: print(m, file=sys.stderr))
    last = res["hits"] and res["hits"][0]["t"] or "n/a"
    asof = C.to_ist(now).strftime("%Y-%m-%d %H:%M IST")
    doc = {"mode": "daily" if tf == "1d" else tf, "tf": tf, "as_of": asof, "universe": len(syms),
           "scanned": res["scanned"], "failed": len(res["failed"]), "thin": res["thin"],
           "hits": [dict(h) for h in res["hits"]], "note": NOTE}
    if not a.no_write:
        C.write_json(a.out, doc)
    if a.json:
        print(__import__("json").dumps(doc, indent=2))
        return 0 if res["hits"] else 1
    print("%s scan at %s on %s bars (Upstox, read-only)." % ("Daily" if tf == "1d" else tf, asof, tf))
    print("%d symbols asked, %d charts read and liquid enough (price >= %s, avg turnover >= %s crore a day), "
          "%d too thin, %d failed or too short." % (len(syms), res["scanned"], C.inr(a.min_price, 0),
                                                    a.min_turnover_cr, res["thin"], len(res["failed"])))
    if res["failed"]:
        print("  first failures: " + "; ".join("%s (%s)" % f for f in res["failed"][:3]))
    for n in src.notes[:3]:
        print("  note:", n)
    if note:
        print("  calendar:", note)
    by = {}
    for h in res["hits"]:
        for s in h["setups"]:
            by.setdefault(s, []).append(h)
    for s, why in SETUPS:
        if s in by:
            print("\n%s: %s (%d)" % (s, why, len(by[s])))
            for h in by[s][:a.show]:
                print("  %-12s %10s  RSI %-5s vol %.1fx  turnover %s cr%s" % (
                    h["symbol"], C.inr(h["close"]), h["rsi"], h["vol_x"], h["turnover_cr"],
                    "" if h["above_200"] in (None, True) else "  (below 200-bar avg)"))
    if not res["hits"]:
        print("\nNo chart matched a rule.")
        return 1
    print("\n%sThese matched a rule; they are not buy signals. Next: /trader-news SYMBOL, then /trader-entry." % ("" if a.no_write else "Wrote %s. " % a.out))
    print("Data is from the last completed %s bar; re-run before acting." % tf)
    return 0


def cmd_orb(a):
    now = C.parse_now(a.now)
    ist = C.to_ist(now)
    day = ist.date()
    ses = C.session(day)
    if ses is None:
        print("The NSE is closed today (%s)." % ("weekend" if day.weekday() >= 5 else C.holiday_name(day)))
        return 1
    at = C.parse_hhmm(a.at, "--at") if a.at else ist.time().replace(second=0, microsecond=0)
    cutoff = datetime.datetime.combine(day, min(at, ses[1]))
    first_ready = datetime.datetime.combine(day, ses[0]) + datetime.timedelta(minutes=a.or_minutes + 5)
    if cutoff < first_ready:
        print("Too early: the %d-minute opening range ends at %s, the first breakout bar closes at %s IST."
              % (a.or_minutes, C.hm((first_ready - datetime.timedelta(minutes=5)).time()), C.hm(first_ready.time())))
        return 1
    limit_t = C.parse_hhmm(C.read_config(a.config).get("no_entries_after"), "no_entries_after")
    if cutoff.time() > limit_t:
        print("Past the entry cutoff %s IST: an opening-range breakout is expired for today." % C.hm(limit_t))
        return 1
    src = load_source(a)
    syms = pick_symbols(a)
    hits, unusable, failed, thin = [], 0, 0, 0
    for sym in syms:
        try:
            bars = src.bars(sym, "5m", now, days=3, today_only=True)
            hit = orb_hit(bars, day, cutoff, a.or_minutes)
        except ValueError:
            unusable += 1
            continue
        except C.CoreError:
            failed += 1
            continue
        if hit:
            if hit["close"] < a.min_price:
                thin += 1
                continue
            hits.append(dict(hit, symbol=sym))
    hits.sort(key=lambda h: h["trigger_time"])
    doc = {"mode": "orb", "tf": "5m", "as_of": cutoff.strftime("%Y-%m-%d %H:%M IST"), "universe": len(syms),
           "scanned": len(syms) - unusable - failed, "failed": failed, "hits": hits, "note": NOTE}
    if not a.no_write and hits:
        C.write_json(a.out, doc)
    print("Opening-range breakout scan at %s IST (%d-minute range, 5-minute bars, Upstox, read-only)."
          % (cutoff.strftime("%H:%M"), a.or_minutes))
    print("%d symbols asked, %d usable charts, %d unusable (a bar missing: halted or thin), %d failed."
          % (len(syms), doc["scanned"], unusable, failed))
    for h in hits[:a.show]:
        print("  %s  %-12s %10s  range %s to %s  %+.2f%% over" % (
            h["trigger_time"], h["symbol"], C.inr(h["close"]), h["range_low"], h["range_high"], h["over_pct"]))
    if not hits:
        print("No chart has closed above its opening range yet.")
        return 1
    print("%d closed above their range by %s. A later hit is closer to the price now.%s" % (
        len(hits), cutoff.strftime("%H:%M"), "" if a.no_write else " Wrote %s." % a.out))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--symbols")
        sp.add_argument("--watchlist")
        sp.add_argument("--limit", type=int)
        sp.add_argument("--universe", default=UNIVERSE)
        sp.add_argument("--instruments", help="Upstox NSE.json(.gz) instrument list")
        sp.add_argument("--offline", help="folder of <SYMBOL>.<tf>.json candle files, or one file")
        sp.add_argument("--now", help='pin the clock, IST, e.g. "2026-12-17 10:15"')
        sp.add_argument("--min-price", type=float, default=50.0)
        sp.add_argument("--show", type=int, default=10)
        sp.add_argument("--no-write", action="store_true")
        sp.add_argument("--json", action="store_true")
        sp.add_argument("--out", default="trader/watchlist.json")
        sp.add_argument("--config", default="trader/config.json")

    u = sub.add_parser("universe")
    u.add_argument("--index", choices=sorted(INDEX_NAMES), default=None)
    u.add_argument("--index-csv")
    u.add_argument("--instruments")
    u.add_argument("--out", default=UNIVERSE)
    for name in ("daily", "hourly"):
        sp = sub.add_parser(name)
        common(sp)
        sp.add_argument("--min-turnover-cr", type=float, default=5.0, help="average traded value, rupees crore a day")
    o = sub.add_parser("orb")
    common(o)
    o.add_argument("--at")
    o.add_argument("--or-minutes", type=int, default=15)
    a = p.parse_args(argv)
    try:
        if a.cmd == "universe":
            return cmd_universe(a)
        if a.cmd == "orb":
            return cmd_orb(a)
        return cmd_scan(a, "1d" if a.cmd == "daily" else "1h")
    except C.CoreError as e:
        print(str(e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
