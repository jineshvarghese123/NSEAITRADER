#!/usr/bin/env python3
"""trader-exit: set the stop and the target BEFORE you enter. NSE ticks, rupees, swing or intraday.

  exit.py plan [--stop or-mid|or-low|atr:K|swing-low:N|pct:X|price:X] [--target 2R|1.5R|price:X] [--write]
  exit.py plan --symbol RELIANCE --entry 1250 --stop price:1210 --product D --write
  exit.py show

Long side only. A stop is a plan, not a guarantee: NSE stocks can gap overnight or hit circuit limits."""
import argparse
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nsecore as C  # noqa: E402

NOTE = ("A stop is a plan, not a guarantee: a stock can gap through it overnight, and in a circuit-limit "
        "move (5/10/20% bands) there may be no buyers at your price.")


class PlanError(C.CoreError):
    pass


def parse_stop(text):
    t = (text or "").strip().lower()
    if t in ("or-mid", "or-low"):
        return t, None
    for p in ("atr:", "swing-low:", "pct:", "price:"):
        if t.startswith(p):
            v = C.fnum(t[len(p):])
            if v is None or v <= 0:
                raise PlanError("%s needs a positive number, got %r" % (p[:-1], text))
            return p[:-1], v
    raise PlanError("unknown stop %r; use or-mid, or-low, atr:K, swing-low:N, pct:X or price:X" % text)


def parse_target(text):
    t = (text or "2R").strip().lower()
    if t.startswith("price:"):
        v = C.fnum(t[6:])
        if v is None or v <= 0:
            raise PlanError("price: needs a positive number")
        return "price", v
    if t.endswith("r"):
        v = C.fnum(t[:-1])
        if v and v > 0:
            return "r", v
    raise PlanError("unknown target %r; use 2R, 1.5R or price:X" % text)


def compute(entry, stop_rule, stop_param, target_rule, target_param, tick, or_high=None, or_low=None,
            bars=None, min_rr=None):
    """Pure. Returns a dict, or raises PlanError with the reason."""
    if entry <= 0:
        raise PlanError("the entry must be a positive price")
    if stop_rule in ("or-mid", "or-low"):
        if or_high is None or or_low is None:
            raise PlanError("%s needs an opening range (entry.json from an orb trigger)" % stop_rule)
        raw = (or_high + or_low) / 2.0 if stop_rule == "or-mid" else or_low
        label = "opening-range midpoint" if stop_rule == "or-mid" else "opening-range low"
    elif stop_rule == "price":
        raw, label = stop_param, "your price"
    elif stop_rule == "pct":
        raw, label = entry * (1 - stop_param / 100.0), "%s%% under the entry" % stop_param
    elif stop_rule == "atr":
        if not bars or len(bars) < 3:
            raise PlanError("an ATR stop needs bars (Upstox or --offline)")
        a = C.atr(bars, 14)
        raw = entry - stop_param * a
        label = "%s x 14-bar ATR (%s)" % (("%g" % stop_param), C.inr(a))
    elif stop_rule == "swing-low":
        n = int(stop_param)
        if not bars or len(bars) < n:
            raise PlanError("a swing-low stop needs %d bars" % n)
        raw = min(b["l"] for b in bars[-n:]) - tick
        label = "lowest low of the last %d bars, one tick under" % n
    else:
        raise PlanError("unknown stop rule")
    stop = C.round_tick(raw, tick, "down")        # round AWAY from the entry
    if stop >= entry:
        raise PlanError("the stop %s is at or above the entry %s: a long trade needs its stop underneath"
                        % (C.inr(stop), C.inr(entry)))
    risk = round(entry - stop, 2)
    if risk < max(2 * tick, entry * 0.001):
        raise PlanError("the stop %s is only %s (%.2f%%) from the entry: too tight, normal wiggle would stop you out. "
                        "Use a wider stop." % (C.inr(stop), C.inr(risk), risk / entry * 100))
    if target_rule == "price":
        target, tlabel = C.round_tick(target_param, tick, "nearest"), "your price"
        r_mult = (target - entry) / risk
    else:
        r_mult = target_param
        target = C.round_tick(entry + r_mult * risk, tick, "nearest")
        tlabel = "%gR (%g times the risk)" % (r_mult, r_mult)
    if target <= entry:
        raise PlanError("the target %s is at or below the entry %s" % (C.inr(target), C.inr(entry)))
    rr = round((target - entry) / risk, 2)
    out = {"entry": entry, "stop": stop, "stop_rule": stop_rule, "stop_label": label, "target": target,
           "target_label": tlabel, "target_r": round(r_mult, 2), "risk_per_share": risk,
           "risk_pct": round(risk / entry * 100, 2), "reward_risk": rr, "warnings": []}
    if risk / entry > 0.10:
        out["warnings"].append("the stop is %.1f%% below the entry: a very wide stop means very few shares" % (risk / entry * 100))
    if min_rr and rr < min_rr - 1e-9:
        out["warnings"].append("reward:risk %.2f is under your minimum %g: trader-risk will block it" % (rr, min_rr))
    return out


def build_plan(a, now):
    cfg = C.read_config(a.config)
    tick = float(cfg.get("tick_size", 0.05))
    ist = C.to_ist(now)
    ent = C.read_json(a.entry_file, None) if not (a.symbol and a.entry) else None
    entry_price = a.entry
    symbol = (a.symbol or (ent or {}).get("symbol") or "").upper()
    if not symbol:
        raise PlanError("no symbol: run /trader-entry first (trader/entry.json) or pass --symbol and --entry")
    ent = ent or {}
    if entry_price is None:
        if ent.get("status") != "triggered":
            raise PlanError("trader/entry.json has not triggered (status %s). Pass --entry PRICE to plan ahead." % ent.get("status", "missing"))
        entry_price = ent["price"]
    setup = a.setup or ent.get("setup") or "level"
    tf = a.tf or ent.get("tf") or "1d"
    product = a.product or ent.get("product") or cfg.get("product", "D")
    if product == "I" and not cfg.get("allow_intraday"):
        raise PlanError("intraday (product I, margin) is off. Set \"allow_intraday\": true in trader/config.json yourself if you want it; "
                        "swing trades use product D (delivery).")
    stop_text = a.stop or ("or-mid" if setup == "orb" else "atr:2")
    sr, sp = parse_stop(stop_text)
    tr, tp = parse_target(a.target or "2R")
    bars = None
    if sr in ("atr", "swing-low"):
        src = C.make_source(a.offline, a.instruments, a.universe)
        bars = src.bars(symbol, tf, now, days=420 if tf == "1d" else 30)
    p = compute(float(entry_price), sr, sp, tr, tp, tick, ent.get("or_high"), ent.get("or_low"), bars,
                C.fnum(cfg.get("min_reward_risk")))
    today = ist.date()
    d0 = today
    if ent.get("trigger_time"):
        d0 = datetime.datetime.strptime(ent["trigger_time"][:10], "%Y-%m-%d").date()
    first_session = C.last_trading_day_on_or_before(today) if tf != "1d" else C.next_trading_day(
        today if (C.session(today) and ist.time() < C.session(today)[1]) else today, 0 if (C.session(today) and ist.time() < C.session(today)[1]) else 1)
    plan = {"symbol": symbol, "side": "buy", "setup": setup, "tf": tf, "product": product,
            "date": today.isoformat(), "valid_until": first_session.isoformat(),
            "entry": p["entry"], "entry_time": ent.get("trigger_time"), "stop": p["stop"], "stop_rule": p["stop_rule"],
            "stop_label": p["stop_label"], "target": p["target"], "target_label": p["target_label"],
            "target_r": p["target_r"], "risk_per_share": p["risk_per_share"], "risk_pct": p["risk_pct"],
            "reward_risk": p["reward_risk"], "tick_size": tick, "note": NOTE}
    for k in ("or_high", "or_low", "max_chase_price"):
        if ent.get(k) is not None:
            plan[k] = ent[k]
    if product == "I":
        fb = a.flat_by or cfg.get("flat_by", "15:15")
        fb_t = C.parse_hhmm(fb, "flat_by")
        plan["flat_by"] = fb
        if tf != "1d" and ent.get("trigger_time") and ent["trigger_time"][:10] == today.isoformat() and \
                datetime.datetime.strptime(ent["trigger_time"][11:16], "%H:%M").time() >= fb_t:
            raise PlanError("the entry at %s is at or after your flat-by time %s: no new intraday trade" % (ent["trigger_time"][11:], fb))
    else:
        hold = int(a.hold_days or cfg.get("hold_days", 10))
        plan["hold_days"] = hold
        plan["exit_by"] = C.add_trading_days(first_session, hold).isoformat()
    plan["warnings"] = p["warnings"]
    return plan


def describe(p):
    L = ["Exit plan: %s long, %s, %s setup on %s bars, product %s (%s)" % (
        p["symbol"], p["date"], p["setup"], p["tf"], p["product"], "delivery, swing" if p["product"] == "D" else "intraday margin"),
        "  Entry         %s%s" % (C.inr(p["entry"]), "  (trigger close; the real fill is the next session)" if p["tf"] == "1d" else ""),
        "  Stop          %s  %s" % (C.inr(p["stop"]), p["stop_label"]),
        "  Target        %s  %s" % (C.inr(p["target"]), p["target_label"]),
        "  Risk a share  %s (%.2f%% of the entry)" % (C.inr(p["risk_per_share"]), p["risk_pct"]),
        "  Reward:risk   %.2f" % p["reward_risk"]]
    if p.get("exit_by"):
        L.append("  Time stop     out by %s (%d trading days) if neither level has hit" % (p["exit_by"], p["hold_days"]))
    if p.get("flat_by"):
        L.append("  Flat by       %s IST, win or lose: no overnight hold" % p["flat_by"])
    if p.get("max_chase_price"):
        L.append("  Do not chase  above %s (the setup has moved on past that)" % C.inr(p["max_chase_price"]))
    for w in p.get("warnings", []):
        L.append("  WARNING: " + w)
    L.append(NOTE)
    return "\n".join(L)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    pl = sub.add_parser("plan")
    pl.add_argument("--symbol")
    pl.add_argument("--entry", type=float)
    pl.add_argument("--stop")
    pl.add_argument("--target")
    pl.add_argument("--setup")
    pl.add_argument("--tf")
    pl.add_argument("--product", choices=["D", "I"])
    pl.add_argument("--hold-days", type=int)
    pl.add_argument("--flat-by")
    pl.add_argument("--entry-file", default="trader/entry.json")
    pl.add_argument("--config", default="trader/config.json")
    pl.add_argument("--out", default="trader/plan.json")
    pl.add_argument("--offline")
    pl.add_argument("--instruments")
    pl.add_argument("--universe", default=C.UNIVERSE_FILE)
    pl.add_argument("--now")
    pl.add_argument("--write", action="store_true")
    pl.add_argument("--json", action="store_true")
    sh = sub.add_parser("show")
    sh.add_argument("--out", default="trader/plan.json")
    a = p.parse_args(argv)
    try:
        if a.cmd == "show":
            doc = C.read_json(a.out, None)
            if not doc:
                print("No %s yet: run `exit.py plan --write`." % a.out)
                return 1
            print(describe(doc))
            return 0
        plan = build_plan(a, C.parse_now(a.now))
        if a.json:
            import json
            print(json.dumps(plan, indent=2))
        else:
            print(describe(plan))
        if a.write:
            C.write_json(a.out, plan)
            print("Wrote %s. Next: /trader-timemachine, then /trader-budget." % a.out)
        return 0
    except C.CoreError as e:
        print("No plan: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
