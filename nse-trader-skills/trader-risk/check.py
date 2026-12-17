#!/usr/bin/env python3
"""trader-risk: check every proposed order against your limits. PASS or BLOCK, with the reason.

  check.py                      trader/orders.json + config + portfolio + prices + broker log
  check.py --json | --no-write | --now "2026-12-17 10:15"

A BLOCK is final for that order. Getting out (selling shares you hold) is never blocked by a day limit.
Verdicts go to trader/state/risk.json; trader-broker only shows an order whose exact fingerprint PASSED today."""
import argparse
import datetime
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nsecore as C  # noqa: E402

SYMBOL = re.compile(r"^[A-Z0-9][A-Z0-9&\-]{0,19}$")
DERIV = re.compile(r"(\d{2}[A-Z]{3}\d{2}|FUT$|\d+(CE|PE)$|-(FUT|OPT))")
TYPES = {"MARKET", "LIMIT", "SL", "SL-M"}
PRODUCTS = {"D", "I"}                 # MTF, CO and OCO are not part of this pack
ACTIVE = {"approved", "filled", "placed"}
CENT = 0.005
FRESH_MINUTES = 15


def window_check(now_utc, cfg, product):
    """(reasons, warnings) for an ENTRY at this moment."""
    st = C.market_status(now_utc)
    t = st["ist"].time()
    t0, t1 = C.parse_hhmm(cfg["no_entries_before"]), C.parse_hhmm(cfg["no_entries_after"])
    reasons, warns = [], []
    if st["state"] in ("weekend", "holiday"):
        warns.append("the NSE is closed today (%s): a delivery order would be an after-market order for the next session"
                     % (st["holiday"] or "weekend"))
        if product == "I":
            reasons.append("window: intraday orders cannot be placed while the market is closed")
    elif st["state"] in ("closed", "pre-open"):
        warns.append("the market is %s now: a delivery order is an after-market order (AMO) for the next session" % st["state"])
        if product == "I":
            reasons.append("window: intraday orders cannot be placed while the market is %s" % st["state"])
    else:
        if t < t0:
            reasons.append("window: no new entries before %s IST (the open is volatile)" % C.hm(t0))
        elif t > t1:
            reasons.append("window: no new entries after %s IST" % C.hm(t1))
    if st["note"]:
        warns.append("calendar: " + st["note"])
    return reasons, warns


def placed_today(state, today):
    return [r for r in (state or {}).get("orders", []) if r.get("date") == today and r.get("status") in ACTIVE]


def positions_of(portfolio):
    out = {}
    for p in (portfolio or {}).get("positions", []) or []:
        sym = str(p.get("symbol", "")).upper()
        q = C.fnum(p.get("qty")) or 0
        if sym and q > 0:
            out[sym] = {"qty": q, "avg": C.fnum(p.get("avg_price")) or 0.0, "stop": C.fnum(p.get("stop")),
                        "price": C.fnum(p.get("last_price"))}
    return out


def check(orders, cfg, portfolio=None, prices=None, state=None, events=None, now=None, price_times=None):
    c = dict(C.DEFAULTS)
    c.update(cfg or {})
    now_utc = now or C.utc_now()
    ist = C.to_ist(now_utc)
    today = ist.date()
    today_s = today.isoformat()
    prices = {str(k).upper(): float(v) for k, v in (prices or {}).items() if C.fnum(v)}
    pos = positions_of(portfolio)
    cash = C.fnum((portfolio or {}).get("cash"))
    if cash is None:
        cash = float(c.get("budget") or 0)
    values = {s: p["qty"] * (prices.get(s) or p["price"] or p["avg"]) for s, p in pos.items()}
    held = {s: p["qty"] for s, p in pos.items()}
    total = cash + sum(values.values())
    blocked = {str(b).upper() for b in c.get("blocked") or []}
    done = placed_today(state, today_s)
    entries_today = [r for r in done if r.get("kind") == "entry"]
    loss_today = sum(C.fnum(r.get("max_loss")) or 0 for r in entries_today)
    placed_keys = {(str(r.get("symbol", "")).upper(), r.get("side")) for r in done}
    open_risk = sum(max(p["avg"] - p["stop"], 0) * p["qty"] for p in pos.values() if p["stop"])
    unstopped = [s for s, p in pos.items() if not p["stop"]]
    top_warn = []
    if not c.get("paper", True):
        top_warn.append("config says \"paper\": false. This pack still never sends an order; the tickets are for you to place by hand.")
    if unstopped:
        top_warn.append("open position(s) with no stop recorded: %s (their risk is not counted)" % ", ".join(unstopped))

    def fresh(sym):
        if sym not in prices:
            return None
        if price_times is None:
            return prices[sym]
        t = price_times.get(sym)
        return prices[sym] if t and -60 <= (now_utc - t).total_seconds() <= FRESH_MINUTES * 60 else None

    results, seen = [], set()
    b_entries, b_loss, b_risk, b_pos = 0, 0.0, 0.0, 0
    for i, o in enumerate(orders, 1):
        reasons, warns, info, later = [], [], [], []
        sym = str(o.get("symbol", "")).strip().upper()
        side = str(o.get("side", "")).strip().upper()
        typ = str(o.get("order_type", "")).strip().upper()
        product = str(o.get("product", "")).strip().upper()
        q = C.fnum(o.get("qty"))
        plan = o.get("plan") if isinstance(o.get("plan"), dict) else {}
        # format
        if not SYMBOL.match(sym):
            reasons.append("format: %r is not an NSE symbol" % o.get("symbol"))
        if side not in ("BUY", "SELL"):
            reasons.append("format: side must be BUY or SELL, got %r" % o.get("side"))
        if q is None or q <= 0 or abs(q - round(q)) > 1e-9:
            reasons.append("format: qty must be a positive whole number of shares, got %r" % o.get("qty"))
        if typ not in TYPES:
            reasons.append("format: order_type must be one of %s, got %r" % (", ".join(sorted(TYPES)), o.get("order_type")))
        if product not in PRODUCTS:
            reasons.append("format: product must be D (delivery) or I (intraday), got %r (MTF/margin products are off)" % o.get("product"))
        if str(o.get("validity", "DAY")).upper() not in ("DAY", "IOC"):
            reasons.append("format: validity must be DAY or IOC")
        for k in ("price", "stop", "target", "stop_limit"):
            if o.get(k) is not None and (C.fnum(o.get(k)) is None or C.fnum(o.get(k)) <= 0):
                reasons.append("format: %s must be a positive number, got %r" % (k, o.get(k)))
        if typ in ("LIMIT", "SL") and C.fnum(o.get("price")) is None:
            reasons.append("format: a %s order needs a price" % typ)
        # asset
        if DERIV.search(sym) and not c.get("allow_fno"):
            reasons.append("asset: %s looks like a futures/options contract; F&O is off (\"allow_fno\": false)" % sym)
        if product == "I" and not c.get("allow_intraday"):
            reasons.append("asset: intraday (product I) is off; set \"allow_intraday\": true in trader/config.json yourself")
        # reference price
        plan_entry = C.fnum(plan.get("entry"))
        live = fresh(sym)
        ref, ref_from = None, None
        if typ in ("LIMIT", "SL") and C.fnum(o.get("price")):
            ref, ref_from = C.fnum(o["price"]), "limit"
        else:
            cands = [(p, w) for p, w in ((plan_entry, "plan"), (live, "price")) if p]
            if cands:
                ref, ref_from = max(cands)
            elif sym in prices:
                ref, ref_from = prices[sym], "stale price"
            elif C.fnum(o.get("ref_price")):
                ref, ref_from = C.fnum(o["ref_price"]), "plan"
        if ref and ref_from == "price" and plan_entry and live > plan_entry + CENT:
            info.append("last price %s is above the plan's entry %s: risk is measured from %s" % (C.inr(live), C.inr(plan_entry), C.inr(live)))
        value = q * ref if (q and ref) else None
        h = held.get(sym, 0.0)
        exiting = side == "SELL" and h > 0 and q is not None and q <= h + 1e-9
        kind = "exit" if exiting else "entry"
        if side == "SELL" and not exiting:
            if not c.get("allow_short"):
                reasons.append("short: selling %s share(s) of %s but you hold %s; short selling is off. Record the buy first (ticket.py fill)"
                               % (o.get("qty"), sym, "%g" % h))
        if kind == "entry" and side == "BUY" and value is None:
            later.append("price: no price for %s to size the order" % sym)
        if sym in blocked:
            later.append("blocked: %s is on your blocked list" % sym)
        if value is not None:
            if value < float(c.get("min_order_inr") or 0) - CENT:
                later.append("size: %s is under your %s minimum order" % (C.inr(value), C.inr(c["min_order_inr"])))
            if c.get("max_order_inr") and value > float(c["max_order_inr"]) + CENT:
                later.append("size: %s is over your %s max order" % (C.inr(value), C.inr(c["max_order_inr"])))
        buffer_inr = total * float(c.get("cash_buffer_pct") or 0) / 100.0
        if value is not None and side == "BUY":
            after = cash - value
            if after < -CENT and not c.get("allow_margin"):
                later.append("cash: needs %s but you have %s cash; that would be borrowed money (margin)" % (C.inr(value), C.inr(cash)))
            elif after < buffer_inr - CENT:
                later.append("cash: leaves %s, under your %g%% cash buffer of %s" % (C.inr(max(after, 0)), c["cash_buffer_pct"], C.inr(buffer_inr)))
            pos_after = values.get(sym, 0.0) + value
            lim = total * float(c.get("max_position_pct") or 100) / 100.0
            if total > 0 and pos_after > lim + CENT:
                later.append("position: %s would be %s, %.1f%% of the %s account, over your %g%% cap" % (
                    sym, C.inr(pos_after), 100.0 * pos_after / total, C.inr(total), c["max_position_pct"]))
        max_loss = risk_ps = rr = stop = target = None
        if kind == "entry" and side == "BUY":
            stop = C.fnum(o.get("stop")) or C.fnum(plan.get("stop"))
            target = C.fnum(o.get("target")) or C.fnum(plan.get("target"))
            if not stop:
                if c.get("require_stop", True):
                    later.append("stop: no stop. Every entry needs one (\"require_stop\": true): run trader-exit and trader-budget")
                else:
                    warns.append("no stop: the max loss is not capped and is not counted in the limits")
            elif ref:
                if stop >= ref - CENT:
                    later.append("stop: the stop %s must be below the entry %s" % (C.inr(stop), C.inr(ref)))
                else:
                    risk_ps = round(ref - stop, 2)
                    max_loss = round(q * risk_ps, 2) if q else None
                    cap = C.fnum(c.get("max_loss_per_trade_inr"))
                    if cap and max_loss is not None and max_loss > cap + CENT:
                        later.append("loss: %g shares x %s risk a share = %s at the stop, over your %s max loss per trade"
                                     % (q, C.inr(risk_ps), C.inr(max_loss), C.inr(cap)))
                    mrr = C.fnum(c.get("min_reward_risk"))
                    if target:
                        if target <= ref + CENT:
                            later.append("target: the target %s must be above the entry %s" % (C.inr(target), C.inr(ref)))
                        else:
                            rr = round((target - ref) / risk_ps, 2)
                            if mrr and rr < mrr - 1e-9:
                                later.append("reward:risk: %.2f (target %s, entry %s, stop %s) is under your minimum %g" % (rr, C.inr(target), C.inr(ref), C.inr(stop), mrr))
                    elif mrr:
                        later.append("reward:risk: no target to measure it against (min_reward_risk %g)" % mrr)
            daily = C.fnum(c.get("max_daily_loss_inr"))
            if daily and max_loss is not None and loss_today + b_loss + max_loss > daily + CENT:
                later.append("daily loss: %s already at risk today plus %s for this one = %s, over your %s daily limit" % (
                    C.inr(loss_today + b_loss), C.inr(max_loss), C.inr(loss_today + b_loss + max_loss), C.inr(daily)))
            cap_t = int(c.get("max_trades_per_day") or 0)
            if cap_t and len(entries_today) + b_entries >= cap_t:
                later.append("trades: %d entries already today (plus %d earlier in this batch); your limit is %d a day" % (len(entries_today), b_entries, cap_t))
            cap_p = int(c.get("max_open_positions") or 0)
            new_pos = 0 if sym in pos else 1
            if cap_p and new_pos and len(pos) + b_pos + 1 > cap_p:
                later.append("positions: you already hold %d open position(s); your limit is %d" % (len(pos) + b_pos, cap_p))
            cap_r = C.fnum(c.get("max_open_risk_inr"))
            if cap_r and max_loss is not None and open_risk + b_risk + max_loss > cap_r + CENT:
                later.append("open risk: %s already at risk in open positions plus %s = %s, over your %s total open-risk limit" % (
                    C.inr(open_risk + b_risk), C.inr(max_loss), C.inr(open_risk + b_risk + max_loss), C.inr(cap_r)))
            wr, ww = window_check(now_utc, c, product)
            later.extend(wr)
            warns.extend(ww)
            vu = plan.get("valid_until") or plan.get("date")
            if vu and today_s > vu:
                later.append("plan: the plan was valid until %s; make a new one with trader-exit" % vu)
            ev = (events or {}).get(sym) or []
            if ev:
                soon = [e for e in ev if e.get("date") and today_s <= e["date"] <= (today + datetime.timedelta(days=int(plan.get("hold_days") or c.get("hold_days") or 10) * 3 // 2)).isoformat()]
                if soon:
                    d0 = soon[0]["date"]
                    days = (datetime.date.fromisoformat(d0) - today).days
                    msg = "results/board meeting on %s (%d days away, inside this trade's holding period): an overnight gap can jump past any stop" % (d0, days)
                    blk = c.get("results_block_days")
                    if blk is not None and days <= int(blk):
                        later.append("results: " + msg)
                    else:
                        warns.append(msg)
            if stop and ref and risk_ps:
                info.append("entry %s (%s), stop %s, target %s: risk %s a share" % (C.inr(ref), {"plan": "the plan's entry", "price": "the latest price", "limit": "the limit price"}.get(ref_from, ref_from), C.inr(stop), C.inr(target) if target else "none", C.inr(risk_ps)))
                info.append("max loss %s (limit %s), reward:risk %s (min %g)" % (C.inr(max_loss), C.inr(c.get("max_loss_per_trade_inr")), "%.2f" % rr if rr is not None else "n/a", c.get("min_reward_risk") or 0))
            info.append("today before this: %d of %s trades, %s of %s daily loss; %d open position(s), %s open risk of %s" % (
                len(entries_today) + b_entries, c.get("max_trades_per_day"), C.inr(loss_today + b_loss), C.inr(c.get("max_daily_loss_inr")),
                len(pos) + b_pos, C.inr(open_risk + b_risk), C.inr(c.get("max_open_risk_inr"))))
        key = (sym, side)
        if key in seen:
            later.append("duplicate: a second %s %s in this batch" % (side, sym))
        if key in placed_keys:
            later.append("duplicate: a %s %s was already approved or filled today" % (side, sym))
        npass = sum(1 for r in results if r["verdict"] == "PASS")
        cap_n = int(c.get("max_orders_per_day") or 0)
        if cap_n and len(done) + npass >= cap_n:
            later.append("daily limit: %d orders today already; your limit is %d" % (len(done) + npass, cap_n))
        seen.add(key)
        if kind == "entry":
            reasons.extend(later)
        else:
            warns.extend("exit, not blocked: " + x for x in later)
        verdict = "BLOCK" if reasons else "PASS"
        if verdict == "PASS" and kind == "entry" and side == "BUY":
            b_entries += 1
            b_loss += max_loss or 0.0
            b_risk += max_loss or 0.0
            b_pos += 0 if sym in pos else 1
            if value is not None:
                cash -= value
                values[sym] = values.get(sym, 0.0) + value
                held[sym] = held.get(sym, 0.0) + (q or 0)
        elif verdict == "PASS" and side == "SELL" and value is not None:
            cash += value
            held[sym] = max(held.get(sym, 0.0) - (q or 0), 0)
        results.append({"index": i, "symbol": sym, "side": side, "kind": kind, "qty": o.get("qty"), "product": product,
                        "value_inr": round(value, 2) if value is not None else None, "entry_ref": ref, "stop": stop,
                        "target": target, "risk_per_share": risk_ps, "max_loss": max_loss, "reward_risk": rr,
                        "fingerprint": C.fingerprint(o), "verdict": verdict, "reasons": reasons, "warnings": warns, "info": info})
    return {"date": today_s, "now_ist": ist.strftime("%Y-%m-%d %H:%M"), "paper": bool(c.get("paper", True)), "results": results,
            "pass": sum(1 for r in results if r["verdict"] == "PASS"), "block": sum(1 for r in results if r["verdict"] == "BLOCK"),
            "warnings": top_warn, "cash_after": round(cash, 2)}


def report(res):
    L = []
    for r in res["results"]:
        L.append("%s  #%d %s %s %s%s" % (r["verdict"], r["index"], r["side"].lower(), r["symbol"], r["qty"], ", " + r["kind"]))
        for x in r["info"]:
            L.append("          " + x)
        for x in r["reasons"]:
            L.append("        - " + x)
        for x in r["warnings"]:
            L.append("        ! " + x)
        L.append("")
    for w in res["warnings"]:
        L.append("! " + w)
    L.append("%d passed, %d blocked at %s IST. Cash after the passed orders: %s (paper ledger)." % (res["pass"], res["block"], res["now_ist"], C.inr(res["cash_after"])))
    L.append("A PASS only means the order may be shown to you. It is not your yes, and nothing is ever sent from here.")
    return "\n".join(L)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--orders", default="trader/orders.json")
    p.add_argument("--config", default="trader/config.json")
    p.add_argument("--portfolio", default="trader/portfolio.json")
    p.add_argument("--prices", default="trader/prices.json")
    p.add_argument("--state", default="trader/state/broker.json")
    p.add_argument("--events", default="trader/state/events.json")
    p.add_argument("--out", default="trader/state/risk.json")
    p.add_argument("--now")
    p.add_argument("--json", action="store_true")
    p.add_argument("--no-write", action="store_true")
    a = p.parse_args(argv)
    try:
        doc = C.read_json(a.orders, None)
        if doc is None:
            print("No %s: run /trader-budget first." % a.orders)
            return 1
        orders = doc.get("orders") if isinstance(doc, dict) else doc
        now = C.parse_now(a.now)
        pdoc = C.read_json(a.prices, {}) or {}
        times = {}
        for k in (pdoc.get("prices") or {}):
            v = pdoc["prices"][k]
            t = C.parse_utc((v.get("time") if isinstance(v, dict) else None) or (pdoc.get("times") or {}).get(k) or pdoc.get("as_of"))
            if t:
                times[k.upper()] = t
        prices = {k.upper(): (v.get("price") if isinstance(v, dict) else v) for k, v in (pdoc.get("prices") or {}).items()}
        ev = C.read_json(a.events, {}) or {}
        res = check(orders, C.read_config(a.config), C.read_json(a.portfolio, None), prices, C.read_json(a.state, None),
                    ev.get("by_symbol") if isinstance(ev, dict) else None, now, times if pdoc else None)
    except C.CoreError as e:
        print("Risk check could not run: %s" % e)
        return 1
    if not a.no_write:
        C.write_json(a.out, res)
    print(json.dumps(res, indent=2) if a.json else report(res))
    return 0 if res["block"] == 0 and res["pass"] > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
