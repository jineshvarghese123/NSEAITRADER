#!/usr/bin/env python3
"""trader-budget: size one trade to your rupee budget and your max loss. Proposes; never sends.

  size.py                  trader/plan.json + trader/config.json -> shows the sizing
  size.py --write          also writes trader/orders.json (one entry order + stop and target legs)
  size.py --limit 1252.50  limit price for the entry (default: the plan's entry, or a fresher higher price)
  size.py --market         a market entry (sized at the higher of plan entry and a fresh price)

Whole shares only (NSE cash equity trades in lots of 1). Long side only."""
import argparse
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nsecore as C  # noqa: E402

FRESH_MINUTES = 15
EPS = 1e-9


class SizeError(C.CoreError):
    pass


def shares_for(inr_amount, per_share):
    return int((inr_amount + EPS) // per_share) if per_share > 0 else 0


def load_prices(path, now):
    doc = C.read_json(path, None) or {}
    out, times = {}, {}
    for k, v in (doc.get("prices") or {}).items():
        p = C.fnum(v.get("price") if isinstance(v, dict) else v)
        if p:
            out[k.upper()] = p
            t = C.parse_utc((v.get("time") if isinstance(v, dict) else None) or (doc.get("times") or {}).get(k) or doc.get("as_of"))
            if t:
                times[k.upper()] = t
    return out, times


def fresh_price(prices, times, sym, now):
    t = times.get(sym)
    if sym in prices and t and -60 <= (now - t).total_seconds() <= FRESH_MINUTES * 60:
        return prices[sym]
    return None


def size_trade(plan, cfg, budget=None, limit=None, price=None, cash=None, today=None, market=False):
    """Pure: one plan + your rules -> the sizing dict (qty may be 0, refusal says why)."""
    c = dict(C.DEFAULTS)
    c.update(cfg or {})
    sym = str(plan.get("symbol") or "").upper()
    if not sym:
        raise SizeError("the plan has no symbol (run trader-exit)")
    if str(plan.get("side", "buy")).lower() != "buy":
        raise SizeError("this pack sizes long (buy) trades only")
    if today:
        last = plan.get("valid_until") or plan.get("date")
        if plan.get("date") and today < plan["date"] or (last and today > last):
            raise SizeError("the plan is for %s to %s and today is %s (IST): make a new plan with trader-exit"
                            % (plan.get("date"), last, today))
    tick = float(plan.get("tick_size") or c["tick_size"])
    entry_plan, stop, target = (C.fnum(plan.get(k)) for k in ("entry", "stop", "target"))
    for n, v in (("entry", entry_plan), ("stop", stop), ("target", target)):
        if not v or v <= 0:
            raise SizeError("the plan needs a positive %s (run trader-exit)" % n)
    if sym in {str(b).upper() for b in c.get("blocked") or []}:
        raise SizeError("%s is on your blocked list" % sym)
    budget = float(budget if budget is not None else (c.get("budget") or 0))
    if budget <= 0:
        raise SizeError("no budget: pass --budget or set \"budget\" in trader/config.json")
    buf = float(c.get("cash_buffer_pct") or 0)
    if not 0 <= buf < 100:
        raise SizeError("cash_buffer_pct must be between 0 and 100")
    if limit is not None:
        ref, ref_from = C.round_tick(limit, tick), "limit"
    else:
        hi = max(entry_plan, price or 0)
        ref, ref_from = C.round_tick(hi, tick), ("price" if price and price > entry_plan else "plan")
    stop, target = C.round_tick(stop, tick, "down"), C.round_tick(target, tick)
    if stop >= ref:
        raise SizeError("the stop %s is not below the entry %s" % (C.inr(stop), C.inr(ref)))
    if target <= ref:
        raise SizeError("the target %s is not above the entry %s: the move already happened. Skip it or re-plan." % (C.inr(target), C.inr(ref)))
    risk = round(ref - stop, 2)
    cash_buffer = round(budget * buf / 100.0, 2)
    avail = budget - cash_buffer
    cash_note = "budget %s minus the %s cash buffer" % (C.inr(budget), C.inr(cash_buffer))
    if cash is not None and cash - cash_buffer < avail - 0.005:
        avail, cash_note = cash - cash_buffer, "cash %s in trader/portfolio.json minus the %s buffer" % (C.inr(cash), C.inr(cash_buffer))
    avail = max(round(avail, 2), 0.0)
    limits = []
    ml = C.fnum(c.get("max_loss_per_trade_inr"))
    if ml:
        limits.append({"name": "max loss", "inr": ml, "shares": shares_for(ml, risk), "how": "%s max loss / %s risk a share" % (C.inr(ml), C.inr(risk))})
    cap = C.fnum(c.get("max_position_pct"))
    if cap:
        usd = round(budget * cap / 100.0, 2)
        limits.append({"name": "position cap", "inr": usd, "shares": shares_for(usd, ref), "how": "%g%% of %s = %s / %s" % (cap, C.inr(budget), C.inr(usd), C.inr(ref))})
    mo = C.fnum(c.get("max_order_inr"))
    if mo:
        limits.append({"name": "max order", "inr": mo, "shares": shares_for(mo, ref), "how": "%s / %s" % (C.inr(mo), C.inr(ref))})
    limits.append({"name": "cash", "inr": avail, "shares": shares_for(avail, ref), "how": "%s = %s / %s" % (cash_note, C.inr(avail), C.inr(ref))})
    qty = max(0, min(l["shares"] for l in limits))
    bound = next(l["name"] for l in limits if l["shares"] == qty)
    for l in limits:
        l["binds"] = l["name"] == bound
    cost = round(qty * ref, 2)
    loss = round(qty * risk, 2)
    rr = round((target - ref) / risk, 2)
    refusal = None
    min_rr = C.fnum(c.get("min_reward_risk"))
    if qty == 0:
        refusal = ("one share risks %s (entry %s minus stop %s), more than your %s max loss per trade. No order. Skip it, or plan a closer stop."
                   % (C.inr(risk), C.inr(ref), C.inr(stop), C.inr(ml))) if bound == "max loss" else \
            ("one share of %s costs %s, more than your %s limit. No order." % (sym, C.inr(ref), bound))
    elif min_rr and rr < min_rr - 1e-9:
        refusal = "reward:risk %.2f is under your minimum %g, so trader-risk would block it. No order." % (rr, min_rr)
    elif cost < float(c.get("min_order_inr") or 0):
        refusal = "%d share(s) is %s, under your %s minimum order. No order." % (qty, C.inr(cost), C.inr(c["min_order_inr"]))
    est_cost = round(2 * float(c.get("est_cost_pct_per_side") or 0) / 100.0 * cost, 2)
    sl_buf = float(c.get("stop_limit_buffer_pct", 0.5))
    stop_limit = C.round_tick(stop * (1 - sl_buf / 100.0), tick, "down")
    return {"symbol": sym, "setup": plan.get("setup", ""), "product": plan.get("product", c.get("product", "D")), "tf": plan.get("tf"),
            "entry_plan": entry_plan, "entry": ref, "entry_from": ref_from, "stop": stop, "target": target, "stop_limit": stop_limit,
            "risk_per_share": risk, "reward_risk": rr, "budget": budget, "cash_buffer": cash_buffer, "limits": limits, "qty": qty,
            "bound_by": bound, "cost": cost, "max_loss": loss, "est_costs": est_cost, "max_loss_inr": ml,
            "order_type": "MARKET" if market else "LIMIT", "refusal": refusal, "tick_size": tick,
            "flat_by": plan.get("flat_by"), "exit_by": plan.get("exit_by"), "date": plan.get("date"),
            "valid_until": plan.get("valid_until"), "instrument_key": plan.get("instrument_key")}


def make_order(s):
    """The ONE proposed order in this pack's ticket schema (Upstox field names). Never sent anywhere."""
    if s["refusal"] or s["qty"] <= 0:
        return None
    bound_words = {"max loss": "%s max loss per trade" % C.inr(s["max_loss_inr"] or 0), "position cap": "position cap",
                   "max order": "max order", "cash": "cash after the buffer"}
    o = {"symbol": s["symbol"], "exchange": "NSE", "side": "BUY", "qty": int(s["qty"]), "product": s["product"],
         "order_type": s["order_type"], "validity": "DAY"}
    if s["order_type"] == "LIMIT":
        o["price"] = s["entry"]
    else:
        o["ref_price"] = s["entry"]
    o.update({
        "stop": s["stop"], "stop_limit": s["stop_limit"], "target": s["target"],
        "why": "%s on %s: %d shares, bound by your %s (%d x %s = %s at the stop)" % (
            s["setup"] or "swing trade", s["symbol"], s["qty"], bound_words[s["bound_by"]], s["qty"], C.inr(s["risk_per_share"]), C.inr(s["max_loss"])),
        "plan": {"entry": s["entry"], "stop": s["stop"], "target": s["target"], "risk_per_share": s["risk_per_share"],
                 "max_loss": s["max_loss"], "setup": s["setup"], "date": s["date"], "valid_until": s["valid_until"],
                 "exit_by": s["exit_by"], "flat_by": s["flat_by"], "tf": s["tf"]}})
    return o


def report(s, order):
    L = ["Sizing %s (%s, product %s): entry %s (%s), stop %s, target %s, risk %s a share, reward:risk %.2f" % (
        s["symbol"], s["setup"] or "plan", s["product"], C.inr(s["entry"]), {"plan": "the plan's entry", "price": "a fresher, higher price",
                                                                           "limit": "your limit"}[s["entry_from"]],
        C.inr(s["stop"]), C.inr(s["target"]), C.inr(s["risk_per_share"]), s["reward_risk"]), ""]
    for l in s["limits"]:
        L.append("  %-13s %4d shares   %s%s" % (l["name"], l["shares"], l["how"], "   <- decides it" if l["binds"] else ""))
    L.append("")
    if s["refusal"]:
        L.append("NO ORDER: " + s["refusal"])
        return "\n".join(L)
    L.append("%d shares = %s. Max loss if the stop fills at %s: %s (%.1f%% of your budget). Rough round-trip costs: %s (edit est_cost_pct_per_side)." % (
        s["qty"], C.inr(s["cost"]), C.inr(s["stop"]), C.inr(s["max_loss"]), s["max_loss"] / s["budget"] * 100, C.inr(s["est_costs"])))
    L.append("Entry order: %s %s at %s, validity DAY. Then a stop-loss sell (trigger %s, limit %s) and a target sell at %s, placed by you after the entry fills."
             % (s["order_type"], s["product"], C.inr(s["entry"]), C.inr(s["stop"]), C.inr(s["stop_limit"]), C.inr(s["target"])))
    L.append("A stop is an order, not a promise: it can fill below the stop, or not at all in a circuit-limit move. Nothing was sent.")
    return "\n".join(L)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", default="trader/config.json")
    p.add_argument("--plan", default="trader/plan.json")
    p.add_argument("--prices", default="trader/prices.json")
    p.add_argument("--portfolio", default="trader/portfolio.json")
    p.add_argument("--out", default="trader/orders.json")
    p.add_argument("--budget", type=float)
    p.add_argument("--limit", type=float)
    p.add_argument("--market", action="store_true")
    p.add_argument("--write", action="store_true")
    p.add_argument("--json", action="store_true")
    p.add_argument("--now")
    a = p.parse_args(argv)
    try:
        now = C.parse_now(a.now)
        cfg = C.read_config(a.config)
        plan = C.read_json(a.plan, None)
        if not plan:
            raise SizeError("no %s: run /trader-exit first" % a.plan)
        prices, times = load_prices(a.prices, now)
        pf = C.read_json(a.portfolio, None)
        cash = C.fnum((pf or {}).get("cash"))
        px = fresh_price(prices, times, str(plan.get("symbol", "")).upper(), now)
        s = size_trade(plan, cfg, a.budget, a.limit, px, cash, C.to_ist(now).date().isoformat(), a.market)
        order = make_order(s)
    except C.CoreError as e:
        print("No order: %s" % e)
        return 1
    if a.json:
        import json
        print(json.dumps({"sizing": s, "order": order}, indent=2))
    else:
        print(report(s, order))
    if order and a.write:
        C.write_json(a.out, {"generated": C.iso_utc(now), "orders": [order]})
        print("Wrote %s. Next: /trader-risk." % a.out)
    return 0 if order else 1


if __name__ == "__main__":
    sys.exit(main())
