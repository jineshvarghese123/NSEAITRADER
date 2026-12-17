#!/usr/bin/env python3
"""trader-entry: tell the moment a setup confirms, on completed NSE bars (Upstox data, read-only).

  entry.py check SYMBOL --setup orb                       15-minute opening range on 5-minute bars
  entry.py check SYMBOL --setup breakout --tf 1d          close above the prior 20-bar high (swing)
  entry.py check SYMBOL --setup breakout --tf 1h          the same on hourly bars
  entry.py check SYMBOL --setup level --level 1250 --tf 1d
  entry.py watch SYMBOL --setup orb [--until 15:00]       one line per closed bar, stops on the trigger
  entry.py watchlist                                      check every hit in trader/watchlist.json

Never places an order. Long side only."""
import argparse
import datetime
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nsecore as C  # noqa: E402

NO_ORDER = "Nothing was placed."


def r2(x):
    return round(x + 1e-9, 2)


def _bar_closes_on(b, tf):
    return C.bar_end(b, tf)


def evaluate(bars, now_utc, setup="orb", tf="5m", level=None, or_minutes=15, lookback=20, within=None,
             min_vol_x=None, no_before="09:30", no_after="15:00"):
    """Pure. `bars` = completed bars, ascending. Returns a result dict (see describe())."""
    ist = C.to_ist(now_utc)
    day = ist.date()
    res = {"setup": setup, "tf": tf, "date": day.isoformat(), "now_ist": ist.strftime("%Y-%m-%d %H:%M")}
    ses = C.session(day)
    intraday = tf != "1d"
    if intraday and ses is None:
        res.update(status="closed", phase="closed", why="the NSE is closed today (%s)" %
                   ("weekend" if day.weekday() >= 5 else C.holiday_name(day)))
        return res
    if intraday and ist.time() < ses[0]:
        res.update(status="not-open", phase="pre-open", why="the market opens at %s IST" % C.hm(ses[0]))
        return res
    if not bars:
        res.update(status="no-data", why="no completed bars came back")
        return res

    if setup == "orb":
        n_range = or_minutes // C.TF[tf][2]
        if tf != "5m" and tf != "1m":
            res.update(status="no-data", why="the opening range is built on 1- or 5-minute bars")
            return res
        today = C.session_bars(bars, day)
        range_end = datetime.datetime.combine(day, ses[0]) + datetime.timedelta(minutes=or_minutes)
        if ist < range_end:
            res.update(status="forming", phase="forming", why="the %d-minute range runs until %s IST" % (or_minutes, C.hm(range_end.time())))
            return res
        if len(today) < n_range or any(today[i]["t"] != (datetime.datetime.combine(day, ses[0]) + datetime.timedelta(
                minutes=i * C.TF[tf][2])).strftime("%Y-%m-%dT%H:%M") for i in range(n_range)):
            res.update(status="no-data", why="a bar of the opening range is missing (halt, thin stock, or Upstox lag)")
            return res
        rng = today[:n_range]
        hi, lo = max(b["h"] for b in rng), min(b["l"] for b in rng)
        res.update(level=hi, or_high=hi, or_low=lo, range_bars=n_range)
        after = today[n_range:]
        rv = sum(b["v"] for b in rng) / float(n_range)
    else:
        lb = lookback
        if len(bars) < lb + 2:
            res.update(status="no-data", why="need %d bars, have %d" % (lb + 2, len(bars)))
            return res
        within = within or 1
        after = bars[-within:]
        rv = sum(b["v"] for b in bars[-lb - 1:-1]) / float(lb)
        if setup == "level":
            if level is None:
                raise C.CoreError("--setup level needs --level PRICE")
            hi = level
            res.update(level=hi)
        else:
            hi = max(b["h"] for b in bars[-lb - 1:-1])
            res.update(level=hi, lookback=lb)

    t_before, t_after = C.parse_hhmm(no_before), C.parse_hhmm(no_after)
    trig = None
    prev_above = False
    seq = after
    for i, b in enumerate(seq):
        lv = hi
        if setup == "breakout":
            j = len(bars) - len(seq) + i
            lv = max(x["h"] for x in bars[j - lookback:j])
        above = b["c"] > lv
        if above and not prev_above:
            end = C.bar_end(b, tf)
            if intraday and not (t_before <= end.time() <= max(t_after, t_before)):
                prev_above = above
                continue
            if min_vol_x and rv and b["v"] / rv < min_vol_x:
                prev_above = above
                continue
            trig = (b, lv, i)
            break
        prev_above = above
    last = bars[-1]
    if trig:
        b, lv, i = trig
        end = C.bar_end(b, tf)
        age = len(seq) - 1 - i
        res.update(status="triggered", trigger_time=end.strftime("%Y-%m-%d %H:%M"), bar=b["t"], price=b["c"],
                   level=lv, over_pct=round((b["c"] / lv - 1) * 100, 2), bars_ago=age,
                   vol_x=round(b["v"] / rv, 2) if rv else None, entry_kind="next-session" if tf == "1d" else "now")
        if setup == "breakout" and not intraday and len(bars) > lookback + 2:
            pass
        if age > 0:
            res["stale"] = True
        return res
    if setup == "breakout" and within and len(seq) and all(b["c"] > hi for b in seq[-1:]) and prev_above:
        res.update(status="expired", why="it closed above the level earlier in the window: this is a continuation, not a first close")
        return res
    if intraday and ist.time() > t_after:
        res.update(status="expired", why="no close above the level before the %s IST entry cutoff" % no_after)
        return res
    gap = hi - last["c"]
    res.update(status="waiting", last_close=last["c"], last_bar=last["t"], gap=r2(gap), gap_pct=round(gap / hi * 100, 2))
    return res


def describe(res, symbol):
    tfname = {"1d": "daily", "1h": "hourly"}.get(res["tf"], res["tf"])
    head = "%s  %s IST  %s on %s bars (Upstox, read-only)" % (symbol, res["now_ist"], res["setup"], tfname)
    st = res["status"]
    if st in ("closed", "not-open", "forming", "no-data"):
        return head + "\n" + {"closed": "MARKET CLOSED", "not-open": "NOT OPEN YET", "forming": "RANGE FORMING",
                              "no-data": "NO DATA"}[st] + ": " + res["why"] + ". " + NO_ORDER
    lines = [head]
    if res["setup"] == "orb":
        lines.append("Opening range: high %s, low %s." % (C.inr(res["or_high"]), C.inr(res["or_low"])))
    else:
        lines.append("Level to beat: %s (%s)." % (C.inr(res["level"]), "your level" if res["setup"] == "level"
                                                  else "highest high of the prior %d bars" % res.get("lookback", 20)))
    if st == "triggered":
        lines.append("TRIGGERED at %s IST at %s: the %s bar closed above %s (%+.2f%%)%s." % (
            res["trigger_time"][11:] if res["trigger_time"][:10] == res["date"] else res["trigger_time"],
            C.inr(res["price"]), res["bar"][11:] if res["tf"] != "1d" else "daily",
            C.inr(res["level"]), res["over_pct"], ", volume %.1fx its recent average" % res["vol_x"] if res.get("vol_x") else ""))
        if res.get("stale"):
            lines.append("That was %d bar(s) ago: a late entry is a different trade. Check the price now." % res["bars_ago"])
        if res["tf"] == "1d":
            lines.append("A daily bar closes at 15:30, so the earliest entry is the next session. Gap risk: if it opens well "
                         "above %s, do not chase (limit shown in entry.json)." % C.inr(res["price"]))
        lines.append("Next: set the stop and target BEFORE you buy: /trader-exit. " + NO_ORDER)
    elif st == "waiting":
        lines.append("WAITING: last close %s (%s bar), %s under the level (%.2f%%)." % (
            C.inr(res["last_close"]), res["last_bar"][5:].replace("T", " "), C.inr(res["gap"]), res["gap_pct"]))
        lines.append("A wick above the level is not a trigger; only a completed bar that closes above it. " + NO_ORDER)
    elif st == "expired":
        lines.append("EXPIRED: " + res["why"] + ". " + NO_ORDER)
    return "\n".join(lines)


def entry_doc(res, symbol, cfg):
    d = {"symbol": symbol, "setup": res["setup"], "tf": res["tf"], "status": res["status"], "date": res["date"],
         "as_of_ist": res["now_ist"], "product": "I" if res["tf"] not in ("1d", "1h") and cfg.get("allow_intraday") else cfg.get("product", "D")}
    for k in ("trigger_time", "bar", "price", "level", "or_high", "or_low", "over_pct", "entry_kind", "vol_x"):
        if k in res:
            d[k] = res[k]
    if res["status"] == "triggered":
        pct = float(cfg.get("max_chase_pct", 2.0))
        d["max_chase_price"] = C.round_tick(res["price"] * (1 + pct / 100.0), cfg.get("tick_size", 0.05), "down")
        d["chase_note"] = "do not buy above this on the next open: the setup has moved on (max_chase_pct %.1f)" % pct
    return d


# ---------------------------------------------------------------- commands
def _run(a, symbol, now):
    cfg = C.read_config(a.config)
    src = C.make_source(a.offline, a.instruments, a.universe)
    tf = a.tf or ("5m" if a.setup == "orb" else "1d")
    days = 5 if tf in ("1m", "5m", "15m") else (420 if tf == "1d" else 120)
    bars = src.bars(symbol, tf, now, days=days, today_only=(tf in ("1m", "5m", "15m") and not a.offline))
    res = evaluate(bars, now, a.setup, tf, a.level, a.or_minutes, a.lookback, a.within, a.min_volume_x,
                   cfg.get("no_entries_before", "09:30"), cfg.get("no_entries_after", "15:00"))
    return res, cfg, src


def cmd_check(a):
    now = C.parse_now(a.now)
    symbol = a.symbol.upper()
    res, cfg, src = _run(a, symbol, now)
    if a.json:
        print(json.dumps(res, indent=2))
    else:
        print(describe(res, symbol))
        note = C.calendar_note(C.to_ist(now).date())
        if note and res["status"] not in ("closed",):
            print("(calendar: %s)" % note)
    if a.write and res["status"] in ("triggered", "waiting", "expired"):
        C.write_json(a.out, entry_doc(res, symbol, cfg))
        if not a.json:
            print("Wrote %s." % a.out)
    return 0 if res["status"] == "triggered" else 1


def cmd_watch(a):
    sim = bool(a.now or a.offline)
    now = C.parse_now(a.now)
    symbol = a.symbol.upper()
    tf = a.tf or ("5m" if a.setup == "orb" else "5m")
    a.tf = tf
    until = C.parse_hhmm(a.until or "15:00")
    step = datetime.timedelta(minutes=C.TF[tf][2])
    seen = None
    while True:
        res, cfg, _ = _run(a, symbol, now)
        stamp = res.get("last_bar") or res.get("bar")
        if res["status"] in ("triggered", "expired") or stamp != seen:
            seen = stamp
            short = {"waiting": lambda r: "last close %s, %.2f%% under %s" % (C.inr(r["last_close"]), r["gap_pct"], C.inr(r["level"])),
                     "triggered": lambda r: "closed above %s at %s" % (C.inr(r["level"]), C.inr(r["price"]))}
            print("%s IST  %-9s %s" % (C.to_ist(now).strftime("%H:%M"), res["status"].upper(),
                                       short.get(res["status"], lambda r: r.get("why", ""))(res)))
        if res["status"] == "triggered":
            C.write_json(a.out, entry_doc(res, symbol, cfg))
            print("TRIGGERED at %s IST at %s. Wrote %s. %s" % (res["trigger_time"][11:], C.inr(res["price"]), a.out, NO_ORDER))
            return 0
        if res["status"] in ("expired", "closed") or C.to_ist(now).time() >= until:
            print("Stopped: %s." % (res.get("why") or "reached %s IST" % C.hm(until)))
            return 1
        if sim:
            now += step
        else:
            time.sleep(max(20, a.every))
            now = C.utc_now()


def cmd_watchlist(a):
    doc = C.read_json(a.watchlist, None)
    if not doc or not doc.get("hits"):
        print("No hits in %s: run /trader-scanner first." % a.watchlist)
        return 1
    now = C.parse_now(a.now)
    any_trig = False
    for h in doc["hits"][:a.limit]:
        try:
            a.symbol = h["symbol"]
            res, _, _ = _run(a, h["symbol"], now)
        except C.CoreError as e:
            print("%-12s error: %s" % (h["symbol"], str(e)[:70]))
            continue
        extra = ("triggered %s at %s" % (res["trigger_time"][11:], C.inr(res["price"]))) if res["status"] == "triggered" else \
            ("waiting, %.2f%% under %s" % (res["gap_pct"], C.inr(res["level"]))) if res["status"] == "waiting" else res.get("why", "")
        print("%-12s %-9s %s" % (h["symbol"], res["status"].upper(), extra))
        any_trig |= res["status"] == "triggered"
    return 0 if any_trig else 1


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--setup", choices=["orb", "breakout", "level"], default="breakout")
        sp.add_argument("--tf", choices=["1m", "5m", "15m", "30m", "1h", "1d"])
        sp.add_argument("--level", type=float)
        sp.add_argument("--or-minutes", type=int, default=15)
        sp.add_argument("--lookback", type=int, default=20, help="bars for the breakout high")
        sp.add_argument("--within", type=int, help="how many latest bars may hold the trigger (default 1)")
        sp.add_argument("--min-volume-x", type=float)
        sp.add_argument("--offline")
        sp.add_argument("--instruments")
        sp.add_argument("--universe", default=C.UNIVERSE_FILE)
        sp.add_argument("--now", help='IST, e.g. "2026-12-17 10:15"')
        sp.add_argument("--config", default="trader/config.json")
        sp.add_argument("--out", default="trader/entry.json")
        sp.add_argument("--json", action="store_true")

    c = sub.add_parser("check")
    c.add_argument("symbol")
    c.add_argument("--write", action="store_true")
    common(c)
    w = sub.add_parser("watch")
    w.add_argument("symbol")
    w.add_argument("--until")
    w.add_argument("--every", type=int, default=60)
    common(w)
    l = sub.add_parser("watchlist")
    l.add_argument("--watchlist", default="trader/watchlist.json")
    l.add_argument("--limit", type=int, default=20)
    common(l)
    a = p.parse_args(argv)
    try:
        return {"check": cmd_check, "watch": cmd_watch, "watchlist": cmd_watchlist}[a.cmd](a)
    except C.CoreError as e:
        print(str(e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
