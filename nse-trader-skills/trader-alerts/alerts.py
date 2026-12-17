#!/usr/bin/env python3
"""trader-alerts: rings when a price, a stop, a time-stop or the opening bell hits. Information only.

  alerts.py clock                          is the NSE open? next open, holidays
  alerts.py add --from-plan                stop, target and a time stop (swing) or flat-by (intraday) from trader/plan.json
  alerts.py add --symbol X --stop 1210 | --target 1330 | --above P | --below P | --pct 3
  alerts.py add --opening-bell | --at 15:10 --label "look at the stop"
  alerts.py check                          exit 0 = something rang (each rings once)
  alerts.py quote SYMBOL... [--write]      latest prices -> trader/prices.json
  alerts.py list | reset ID | doctor"""
import argparse
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nsecore as C  # noqa: E402

RULES = "trader/alerts.json"
STATE = "trader/state/alerts.json"
PRICE_TYPES = {"above", "below", "stop", "target", "pct_move"}


def active(rule, today):
    d = today.isoformat()
    if rule.get("date") and rule["date"] != d:
        return False
    if rule.get("from") and d < rule["from"]:
        return False
    if rule.get("until") and d > rule["until"]:
        return False
    return True


def evaluate(rules, quotes, status, state, now_utc):
    """Pure. Returns (rang, notes). quotes: {SYM: {"price","prev_close"}}."""
    ist = C.to_ist(now_utc)
    today = ist.date()
    rang, notes = [], []
    done = state.setdefault("rang", {})
    for r in rules:
        rid, typ = r["id"], r["type"]
        if not active(r, today):
            continue
        stamp = done.get(rid)
        once_per_day = typ in ("pct_move", "opening_bell", "time")
        if stamp and (not once_per_day or stamp[:10] == today.isoformat()) and not r.get("rearm"):
            continue
        if typ == "opening_bell":
            if status["state"] == "open":
                rang.append((r, "The NSE is open (%s IST)." % ist.strftime("%H:%M")))
            continue
        if typ == "time":
            t = C.parse_hhmm(r["at"])
            if status["session"] and ist.time() >= t and status["state"] in ("open", "closed") and ist.time() < datetime.time(23, 59):
                rang.append((r, "It is %s IST (set for %s). %s" % (ist.strftime("%H:%M"), r["at"], r.get("note", ""))))
            continue
        if typ == "exit_by":
            if today.isoformat() >= r["on"] and status["state"] in ("open", "closed") and status["session"]:
                rang.append((r, "Time stop: your plan says be out of %s by %s. Decide today: trader-broker flatten --symbol %s." % (r["symbol"], r["on"], r["symbol"])))
            continue
        q = quotes.get(r["symbol"])
        if not q or q.get("price") is None:
            notes.append("no quote for %s" % r["symbol"])
            continue
        px = q["price"]
        if typ in ("above", "target") and px >= r["price"]:
            rang.append((r, "%s is %s, at or above %s (%s)." % (r["symbol"], C.inr(px), C.inr(r["price"]), r.get("note", typ))))
        elif typ in ("below", "stop") and px <= r["price"]:
            rang.append((r, "%s is %s, at or below %s (%s). If you hold it, your stop level has been reached: check Upstox now." % (r["symbol"], C.inr(px), C.inr(r["price"]), r.get("note", typ))))
        elif typ == "pct_move":
            ref = r.get("ref") or q.get("prev_close")
            if ref:
                chg = (px / ref - 1) * 100
                d = r.get("direction")
                if abs(chg) >= r["pct"] and (not d or (d == "up") == (chg > 0)):
                    rang.append((r, "%s is %s, %+.2f%% from %s." % (r["symbol"], C.inr(px), chg, C.inr(ref))))
    return rang, notes


def rules_from_plan(plan):
    sym = plan["symbol"].upper()
    frm, until = plan.get("date"), plan.get("exit_by") or plan.get("valid_until") or plan.get("date")
    base = {"symbol": sym, "from": frm, "until": until}
    out = [dict(base, id=sym.lower() + "-plan-stop", type="stop", price=plan["stop"], note="plan stop: " + plan.get("stop_label", "")),
           dict(base, id=sym.lower() + "-plan-target", type="target", price=plan["target"], note="plan target: " + plan.get("target_label", ""))]
    if plan.get("exit_by"):
        out.append({"id": sym.lower() + "-time-stop", "type": "exit_by", "symbol": sym, "on": plan["exit_by"], "from": frm, "until": plan["exit_by"]})
    if plan.get("flat_by"):
        out.append({"id": sym.lower() + "-flat-by", "type": "time", "symbol": sym, "at": plan["flat_by"], "date": plan.get("valid_until") or plan.get("date"),
                    "note": "Flat by close: if %s is still open, close it (trader-broker flatten)." % sym})
    return out


# ---------------------------------------------------------------- quotes
def get_quotes(symbols, a, now):
    out = {}
    if a.offline:
        for s in symbols:
            doc = C.read_json(os.path.join(a.offline, s + ".json"), None)
            if doc:
                out[s] = {"price": C.fnum(doc.get("price")), "prev_close": C.fnum(doc.get("prev_close")), "time": doc.get("time")}
        return out
    src = C.make_source(None, a.instruments, C.UNIVERSE_FILE)
    keys = {s: src.key_of(s) for s in symbols}
    ltp = src.client.ltp(list(keys.values()))
    for s, k in keys.items():
        px = ltp.get(k)
        if px is None:
            alt = [v for kk, v in ltp.items() if kk.endswith(k.split("|")[-1])]
            px = alt[0] if alt else None
        out[s] = {"price": px, "time": C.iso_utc(now), "prev_close": None}
    return out


def with_prev_close(quotes, rules, a, now):
    need = {r["symbol"] for r in rules if r["type"] == "pct_move" and not r.get("ref")}
    if not need or a.offline:
        return
    src = C.make_source(None, a.instruments, C.UNIVERSE_FILE)
    for s in need:
        try:
            b = src.bars(s, "1d", now, days=10)
            today = C.to_ist(now).date().isoformat()
            prior = [x for x in b if x["t"][:10] < today]
            if prior and s in quotes:
                quotes[s]["prev_close"] = prior[-1]["c"]
        except C.CoreError:
            pass


def write_prices(path, quotes, now):
    doc = C.read_json(path, None) or {"prices": {}}
    doc["as_of"] = C.iso_utc(now)
    for s, q in quotes.items():
        if q.get("price") is not None:
            doc["prices"][s] = {"price": q["price"], "time": q.get("time") or C.iso_utc(now)}
    C.write_json(path, doc)


# ---------------------------------------------------------------- commands
def load_rules(a):
    return (C.read_json(a.rules, None) or {"rules": []})["rules"]


def cmd_clock(a):
    st = C.market_status(C.parse_now(a.now))
    ist = st["ist"]
    print("NSE %s (%s IST, %s)." % (st["state"].upper().replace("-", " "), ist.strftime("%Y-%m-%d %H:%M"), ist.strftime("%A")))
    if st["holiday"]:
        print("Holiday: %s." % st["holiday"])
    if st["session"]:
        print("Today's session: %s to %s IST (pre-open from 09:00)." % (C.hm(st["session"][0]), C.hm(st["session"][1])))
    if st["next_open"]:
        print("Next open: %s IST." % st["next_open"].strftime("%a %Y-%m-%d %H:%M"))
    if st["note"]:
        print("Warning: " + st["note"])
    return 0


def cmd_add(a):
    rules = load_rules(a)
    new = []
    if a.from_plan:
        plan = C.read_json(a.plan, None)
        if not plan:
            print("No %s: run /trader-exit first." % a.plan)
            return 1
        new += rules_from_plan(plan)
    if a.opening_bell:
        new.append({"id": "opening-bell", "type": "opening_bell"})
    if a.at:
        C.parse_hhmm(a.at)
        new.append({"id": "time-" + a.at.replace(":", ""), "type": "time", "at": a.at, "note": a.label or ""})
    if a.symbol:
        s = a.symbol.upper()
        for typ, v in (("stop", a.stop), ("target", a.target), ("above", a.above), ("below", a.below)):
            if v is not None:
                new.append({"id": "%s-%s-%g" % (s.lower(), typ, v), "type": typ, "symbol": s, "price": v})
        if a.pct is not None:
            new.append({"id": "%s-move-%g" % (s.lower(), a.pct), "type": "pct_move", "symbol": s, "pct": a.pct})
    if not new:
        print("Nothing to add: use --from-plan, --opening-bell, --at, or --symbol with --stop/--target/--above/--below/--pct.")
        return 1
    ids = {r["id"] for r in rules}
    for r in new:
        if r["id"] in ids:
            rules = [x for x in rules if x["id"] != r["id"]]
        rules.append(r)
        print("Alert set: %s" % describe(r))
    C.write_json(a.rules, {"rules": rules})
    return 0


def describe(r):
    t = r["type"]
    span = (" (%s to %s)" % (r.get("from"), r.get("until"))) if r.get("from") else (" on %s" % r["date"] if r.get("date") else "")
    if t in PRICE_TYPES and t != "pct_move":
        return "%s %s %s %s%s [%s]" % (r["symbol"], t, "at or above" if t in ("above", "target") else "at or below", C.inr(r["price"]), span, r["id"])
    if t == "pct_move":
        return "%s moves %g%% from the previous close [%s]" % (r["symbol"], r["pct"], r["id"])
    if t == "time":
        return "clock passes %s IST%s [%s]" % (r["at"], span, r["id"])
    if t == "exit_by":
        return "%s time stop on %s [%s]" % (r["symbol"], r["on"], r["id"])
    return "NSE opening bell [%s]" % r["id"]


def cmd_check(a):
    now = C.parse_now(a.now)
    rules = load_rules(a)
    st = C.market_status(now)
    today = C.to_ist(now).date()
    watch = [r for r in rules if active(r, today)]
    syms = sorted({r["symbol"] for r in watch if r["type"] in PRICE_TYPES})
    quotes = {}
    if syms:
        try:
            quotes = get_quotes(syms, a, now)
            with_prev_close(quotes, watch, a, now)
        except C.CoreError as e:
            print("Could not get quotes: %s" % e)
            if all(r["type"] not in ("time", "opening_bell", "exit_by") for r in watch):
                return 1
    state = C.read_json(a.state, None) or {}
    rang, notes = evaluate(rules, quotes, st, state, now)
    print("NSE %s (%s IST)." % (st["state"].upper(), C.to_ist(now).strftime("%Y-%m-%d %H:%M")))
    for r, msg in rang:
        state.setdefault("rang", {})[r["id"]] = C.iso_utc(now)
        print("ALERT %s: %s" % (r["id"], msg))
    if not rang:
        print("Nothing hit. %d rule(s) watched today%s." % (len(watch), (", " + ", ".join("%s %s" % (s, C.inr(q["price"])) for s, q in quotes.items() if q.get("price"))) if quotes else ""))
    for n in notes:
        print("note:", n)
    if syms and not a.offline:
        print("Quotes are Upstox last-traded prices at the moment of the check, not a live feed: a price can pass a level between two checks.")
    C.write_json(a.state, state)
    return 0 if rang else 1


def cmd_quote(a):
    now = C.parse_now(a.now)
    syms = [s.upper() for s in a.symbols]
    if a.holdings:
        pf = C.read_json("trader/portfolio.json", {}) or {}
        syms += [p["symbol"] for p in pf.get("positions", [])]
        plan = C.read_json("trader/plan.json", None)
        if plan:
            syms.append(plan["symbol"])
    syms = sorted(set(syms))
    if not syms:
        print("Give a symbol, or --holdings.")
        return 1
    q = get_quotes(syms, a, now)
    for s in syms:
        print("%-12s %s" % (s, C.inr(q.get(s, {}).get("price")) if q.get(s, {}).get("price") else "no quote"))
    if a.write:
        write_prices(a.prices, q, now)
        print("Wrote %s." % a.prices)
    return 0


def cmd_list(a):
    for r in load_rules(a):
        print(" ", describe(r))
    return 0


def cmd_reset(a):
    st = C.read_json(a.state, None) or {}
    st.get("rang", {}).pop(a.id, None)
    C.write_json(a.state, st)
    print("Reset %s: it can ring again." % a.id)
    return 0


def cmd_doctor(a):
    ts = C.token_status()
    print("Upstox token: %s" % ("found in %s (%d characters; the value is never printed)" % (ts["where"], ts["length"]) if ts["present"] else
                                "NOT FOUND. Put it in trader/secrets.json (copy trader.example/secrets.example.json) yourself. Upstox access tokens expire daily."))
    cal = C.market_status(C.utc_now())
    print("Holiday list: %s" % (cal["note"] or "verified"))
    print("Config: %s" % ("trader/config.json found" if os.path.exists("trader/config.json") else "none: defaults in use (copy trader.example/config.example.json)"))
    if not ts["present"]:
        return 1
    try:
        c = C.Upstox(C.load_token())
        px = c.ltp(["NSE_EQ|INE002A01018"])
        print("Upstox quote test: %s" % ("OK" if px else "answered but no price (check the endpoint constants in nsecore.py)"))
        return 0 if px else 1
    except C.CoreError as e:
        print("Upstox quote test FAILED: %s" % e)
        return 1


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--rules", default=RULES)
    p.add_argument("--state", default=STATE)
    p.add_argument("--plan", default="trader/plan.json")
    p.add_argument("--prices", default="trader/prices.json")
    p.add_argument("--instruments")
    p.add_argument("--offline", help="folder of <SYMBOL>.json quote files {price, prev_close}")
    p.add_argument("--now")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("clock")
    ad = sub.add_parser("add")
    ad.add_argument("--from-plan", action="store_true")
    ad.add_argument("--opening-bell", action="store_true")
    ad.add_argument("--symbol")
    for k in ("stop", "target", "above", "below", "pct"):
        ad.add_argument("--" + k, type=float)
    ad.add_argument("--at")
    ad.add_argument("--label")
    sub.add_parser("check")
    q = sub.add_parser("quote")
    q.add_argument("symbols", nargs="*")
    q.add_argument("--holdings", action="store_true")
    q.add_argument("--write", action="store_true")
    sub.add_parser("list")
    rs = sub.add_parser("reset")
    rs.add_argument("id")
    sub.add_parser("doctor")
    a = p.parse_args(argv)
    try:
        return {"clock": cmd_clock, "add": cmd_add, "check": cmd_check, "quote": cmd_quote, "list": cmd_list, "reset": cmd_reset, "doctor": cmd_doctor}[a.cmd](a)
    except C.CoreError as e:
        print(str(e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
