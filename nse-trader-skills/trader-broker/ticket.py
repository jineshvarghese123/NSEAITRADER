#!/usr/bin/env python3
"""trader-broker: Upstox order TICKETS for you to review. This tool never talks to a broker.

  ticket.py show                                  every ticket, READY or not (needs a PASS from trader-risk today)
  ticket.py approve --index 1 --reply "yes"       records your yes for that ONE order, writes trader/tickets/*
  ticket.py decline --index 1 --reply "no"
  ticket.py result  --index 1 --status filled|cancelled|failed [--price P --qty N] [--note TEXT]
  ticket.py paper-fill --index 1 [--price P]      book an approved entry into the PAPER ledger (simulated fill)
  ticket.py fill --symbol X --side sell --qty N --price P    record a fill you got (paper or your own)
  ticket.py flatten --symbol X [--qty N]          builds the SELL ticket that closes a position
  ticket.py positions | log

There is no function in this pack that sends an order. Placing the ticket is your own act, in the Upstox app or web."""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nsecore as C  # noqa: E402

YES_WORDS = ("yes", "y")
BATCH_WORDS = {"all", "every", "everything", "rest", "remaining", "them", "both", "batch", "each"}
DOUBT_WORDS = {"no", "not", "dont", "don't", "wait", "cancel", "stop", "but", "maybe", "later", "unless", "if", "except", "only"}
STATE = "trader/state/broker.json"
SAFETY = ("Nothing was sent. This tool has no way to send an order: you place the ticket yourself in the Upstox app or web, "
          "after reading it.")


class TicketError(C.CoreError):
    pass


def ref_price(o):
    return C.fnum(o.get("price")) or C.fnum(o.get("ref_price")) or C.fnum((o.get("plan") or {}).get("entry"))


def max_loss(o):
    r, s, q = ref_price(o), C.fnum(o.get("stop")), C.fnum(o.get("qty"))
    if r and s and q and o.get("side", "").upper() == "BUY" and s < r:
        return round(q * (r - s), 2)
    return None


def plain(o):
    side, q, sym = o.get("side", "").upper(), o.get("qty"), o.get("symbol")
    kind = "LIMIT at %s" % C.inr(o["price"]) if o.get("order_type") == "LIMIT" else "MARKET" if o.get("order_type") == "MARKET" else o.get("order_type")
    prod = {"D": "delivery", "I": "intraday"}.get(o.get("product"), o.get("product"))
    return "%s %s %s, %s, %s, good for today" % (side, q, sym, kind, prod)


def amount_numbers(o):
    nums = [C.fnum(o.get(k)) for k in ("qty", "price", "stop", "target", "stop_limit")]
    nums.append(max_loss(o))
    return [n for n in nums if n is not None]


def parse_yes(reply, order, batch_symbols=()):
    raw = (reply or "").strip()
    if not raw:
        return False, "the reply is empty"
    if "?" in raw:
        return False, "the reply is a question, not a yes"
    words = re.findall(r"[a-z']+", raw.lower())
    if not words or words[0] not in YES_WORDS:
        return False, "only a reply that starts with \"yes\" counts (not ok, sure, go, do it)"
    if BATCH_WORDS & set(words):
        return False, "a yes covers one order at a time, not a batch"
    if DOUBT_WORDS & set(words[1:]):
        return False, "the reply has a condition or a doubt in it; ask again"
    sym = str(order.get("symbol", "")).upper()
    toks = set(re.findall(r"[A-Z][A-Z0-9&\-]{1,19}", raw.upper())) - {"YES"}
    named = toks & ({s.upper() for s in batch_symbols} - {sym})
    if named:
        return False, "the reply names %s, but this order is for %s" % (", ".join(sorted(named)), sym)
    nums = [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", raw)]
    if nums:
        want = amount_numbers(order)
        if not any(abs(n - w) < 0.005 for n in nums for w in want):
            return False, "the reply says %s, but this order is %s" % (", ".join("%g" % n for n in nums), plain(order))
    return True, "explicit yes for " + plain(order)


# ---------------------------------------------------------------- state
def load(a):
    doc = C.read_json(a.orders, None)
    if doc is None:
        raise TicketError("no %s: run /trader-budget first" % a.orders)
    orders = doc.get("orders") if isinstance(doc, dict) else doc
    cfg = C.read_config(a.config)
    risk = C.read_json(a.risk, None)
    state = C.read_json(a.state, None) or {"orders": []}
    now = C.parse_now(a.now)
    return orders, cfg, risk, state, C.to_ist(now).date().isoformat(), now


def latest(state, fp, today):
    found = None
    for r in state.get("orders", []):
        if r.get("fingerprint") == fp and r.get("date") == today:
            found = r
    return found


def status_of(o, risk, state, today):
    fp = C.fingerprint(o)
    rv = None
    if not risk:
        return False, "NOT READY: trader-risk has not checked these orders (run check.py)", None
    if risk.get("date") != today:
        return False, "NOT READY: the risk check is from %s, not today; run check.py again" % risk.get("date"), None
    for r in risk.get("results", []):
        if r.get("fingerprint") == fp:
            rv = r
    if rv is None:
        return False, "NOT READY: this exact order was not in the last risk check (it changed); run check.py again", None
    if rv.get("verdict") != "PASS":
        return False, "BLOCKED by trader-risk: " + "; ".join(rv.get("reasons", [])), rv
    rec = latest(state, fp, today)
    if rec:
        st = rec.get("status")
        if st == "approved":
            return False, "APPROVED by you at %s; ticket files written, waiting for you to place it by hand" % rec.get("at"), rv
        return False, "DONE: %s at %s" % (st, rec.get("at")), rv
    return True, "READY: trader-risk PASS, waiting for your yes", rv


# ---------------------------------------------------------------- the Upstox-shaped payloads (prepared, never sent)
def upstox_payloads(o, now_utc, instruments):
    row = instruments.get(str(o.get("symbol", "")).upper())
    token = o.get("instrument_key") or (row or {}).get("key") or "NSE_EQ|<look up the ISIN of %s>" % o.get("symbol")
    st = C.market_status(now_utc)
    amo = st["state"] != "open"
    base = {"quantity": int(C.fnum(o["qty"])), "product": o["product"], "validity": o.get("validity", "DAY"),
            "instrument_token": token, "tag": "nse-trader", "disclosed_quantity": 0, "is_amo": amo}
    out = [{"leg": "entry", **base, "order_type": o["order_type"], "transaction_type": o["side"],
            "price": C.fnum(o.get("price")) or 0, "trigger_price": 0}]
    if o["side"] == "BUY" and o.get("stop"):
        out.append({"leg": "stop-loss (place AFTER the entry fills)", **base, "is_amo": False, "order_type": "SL", "transaction_type": "SELL",
                    "trigger_price": o["stop"], "price": o.get("stop_limit") or o["stop"]})
    if o["side"] == "BUY" and o.get("target"):
        out.append({"leg": "target (place AFTER the entry fills)", **base, "is_amo": False, "order_type": "LIMIT", "transaction_type": "SELL",
                    "price": o["target"], "trigger_price": 0})
    return out, amo


def render(o, idx, total, cfg, risk, state, today, now, instruments):
    ready, label, rv = status_of(o, risk, state, today)
    ml = max_loss(o)
    L = ["ORDER %d of %d, %s ledger, Upstox ticket (prepared only)" % (idx, total, "PAPER" if cfg.get("paper", True) else "LIVE-account"),
         "  " + plain(o)]
    if o.get("stop"):
        L.append("  then a stop-loss SELL: trigger %s, limit %s" % (C.inr(o["stop"]), C.inr(o.get("stop_limit") or o["stop"])))
    if o.get("target"):
        L.append("  then a target SELL: limit %s" % C.inr(o["target"]))
    if ml is not None:
        L.append("  max loss about %s if the stop fills at %s (it can fill worse: gaps, circuit limits)" % (C.inr(ml), C.inr(o["stop"])))
    if (o.get("plan") or {}).get("exit_by"):
        L.append("  time stop: out by %s if neither level has hit" % o["plan"]["exit_by"])
    if (o.get("plan") or {}).get("flat_by") and o.get("product") == "I":
        L.append("  intraday: flat by %s IST (the broker may square off intraday positions itself around 15:15-15:20)" % o["plan"]["flat_by"])
    if o.get("why"):
        L.append("  why: " + o["why"])
    L.append("  " + label)
    if ready or label.startswith("APPROVED"):
        pays, amo = upstox_payloads(o, now, instruments)
        if amo:
            L.append("  The market is not open now, so the entry is an after-market order (is_amo true): it queues for the next session.")
        L.append("  Upstox order fields (check against Upstox's current order docs before using them anywhere):")
        for p in pays:
            L.append("    " + json.dumps(p))
    return "\n".join(L), ready


# ---------------------------------------------------------------- ledger
def apply_fill(pf_path, cfg, sym, side, qty, price, date, stop=None, target=None, exit_by=None, product="D"):
    pf = C.read_json(pf_path, None) or {"cash": float(cfg.get("budget") or 0), "start_cash": float(cfg.get("budget") or 0), "positions": []}
    pos = {p["symbol"]: p for p in pf.get("positions", [])}
    side = side.upper()
    pnl = None
    if side == "BUY":
        cost = qty * price
        pf["cash"] = round(pf["cash"] - cost, 2)
        p = pos.get(sym)
        if p:
            tot = p["qty"] + qty
            p["avg_price"] = round((p["avg_price"] * p["qty"] + cost) / tot, 4)
            p["qty"] = tot
        else:
            pos[sym] = p = {"symbol": sym, "qty": qty, "avg_price": price, "opened": date, "product": product}
        for k, v in (("stop", stop), ("target", target), ("exit_by", exit_by)):
            if v is not None:
                p[k] = v
    else:
        p = pos.get(sym)
        if not p or qty > p["qty"] + 1e-9:
            raise TicketError("you hold %s of %s; cannot record a sale of %s" % (p["qty"] if p else 0, sym, qty))
        pf["cash"] = round(pf["cash"] + qty * price, 2)
        pnl = round((price - p["avg_price"]) * qty, 2)
        p["qty"] -= qty
        pf["realized_pnl"] = round(pf.get("realized_pnl", 0.0) + pnl, 2)
        if p["qty"] <= 1e-9:
            del pos[sym]
    pf["positions"] = list(pos.values())
    C.write_json(pf_path, pf)
    return pf, pnl


def log_rec(a, state, now, today, **kw):
    rec = {"at": C.to_ist(now).strftime("%Y-%m-%d %H:%M"), "date": today}
    rec.update(kw)
    state.setdefault("orders", []).append(rec)
    C.write_json(a.state, state)
    return rec


def pick(orders, index):
    if not index or index < 1 or index > len(orders):
        raise TicketError("--index must be 1 to %d" % len(orders))
    return orders[index - 1]


def instruments_for(a):
    try:
        return C.make_source(offline="-", instruments=getattr(a, "instruments", None), universe=C.UNIVERSE_FILE).instruments
    except C.CoreError:
        return {}


def cmd_show(a):
    orders, cfg, risk, state, today, now = load(a)
    inst = instruments_for(a)
    picks = [(a.index, pick(orders, a.index))] if a.index else list(enumerate(orders, 1))
    any_ready = False
    blocks = []
    for i, o in picks:
        t, r = render(o, i, len(orders), cfg, risk, state, today, now, inst)
        blocks.append(t)
        any_ready |= r
    print("\n\n".join(blocks))
    print("\nOne order at a time: a yes covers one ticket, never the batch. " + C.DISCLAIMER)
    return 0 if any_ready else 1


def cmd_approve(a):
    orders, cfg, risk, state, today, now = load(a)
    o = pick(orders, a.index)
    ready, label, rv = status_of(o, risk, state, today)
    if not ready:
        raise TicketError("order %d is not ready: %s" % (a.index, label))
    ok, why = parse_yes(a.reply, o, [x.get("symbol", "") for x in orders])
    if not ok:
        print("Not recorded: %s. Ask the user again, showing the ticket for order %d." % (why, a.index))
        return 1
    rec = log_rec(a, state, now, today, index=a.index, fingerprint=C.fingerprint(o), symbol=o["symbol"].upper(), side=o["side"],
                  qty=o["qty"], kind=(rv or {}).get("kind", "entry"), max_loss=max_loss(o), stop=o.get("stop"), target=o.get("target"),
                  price=ref_price(o), product=o.get("product"), exit_by=(o.get("plan") or {}).get("exit_by"), plain=plain(o),
                  status="approved", reply=a.reply, paper=bool(cfg.get("paper", True)), broker="upstox")
    pays, amo = upstox_payloads(o, now, instruments_for(a))
    d = os.path.join(os.path.dirname(a.state) or ".", "..", "tickets")
    d = os.path.normpath(d)
    os.makedirs(d, exist_ok=True)
    stem = "%s-%s-%s-%d" % (today, o["symbol"].upper(), o["side"].lower(), a.index)
    C.write_json(os.path.join(d, stem + ".json"), {"approved_at": rec["at"], "reply": a.reply, "order": plain(o), "payloads": pays,
                                                   "note": "Prepared only. Check each field against Upstox's current order docs."})
    with open(os.path.join(d, stem + ".txt"), "w") as f:
        f.write("%s\n\nApproved by you: %r at %s IST\n\n" % (plain(o), a.reply, rec["at"]))
        for p in pays:
            f.write("%s\n  %s\n" % (p["leg"], json.dumps({k: v for k, v in p.items() if k != "leg"})))
        f.write("\nPlace these yourself in Upstox (entry first; stop-loss and target after the entry fills).\n")
    print("Recorded your yes for order %d: %s." % (a.index, plain(o)))
    print("Ticket files: %s/%s.json and .txt" % (d, stem))
    print(SAFETY)
    print("When you have placed it (or decided not to): ticket.py result --index %d --status filled --price P | cancelled. "
          "For a paper trade: ticket.py paper-fill --index %d." % (a.index, a.index))
    return 0


def cmd_decline(a):
    orders, cfg, risk, state, today, now = load(a)
    o = pick(orders, a.index)
    log_rec(a, state, now, today, index=a.index, fingerprint=C.fingerprint(o), symbol=o["symbol"].upper(), side=o["side"], qty=o["qty"],
            kind="entry", status="declined", reply=a.reply or "no")
    print("Recorded: you declined order %d (%s). Nothing was sent." % (a.index, plain(o)))
    return 0


def _approved(state, fp, today):
    rec = latest(state, fp, today)
    return rec if rec and rec.get("status") == "approved" else None


def cmd_result(a):
    orders, cfg, risk, state, today, now = load(a)
    o = pick(orders, a.index)
    rec = _approved(state, C.fingerprint(o), today)
    if not rec:
        raise TicketError("order %d has no approved yes today; nothing to record" % a.index)
    log_rec(a, state, now, today, index=a.index, fingerprint=rec["fingerprint"], symbol=rec["symbol"], side=rec["side"], qty=rec["qty"],
            kind=rec["kind"], max_loss=rec.get("max_loss"), stop=rec.get("stop"), status=a.status, note=a.note,
            price=a.price, filled_qty=a.qty)
    if a.status == "filled":
        if a.price is None:
            raise TicketError("--price is needed to record a fill")
        q = a.qty or float(o["qty"])
        _, pnl = apply_fill(a.portfolio, cfg, rec["symbol"], rec["side"], q, a.price, today, rec.get("stop"), rec.get("target"), rec.get("exit_by"), rec.get("product") or "D")
        print("Recorded the fill: %s %g %s at %s.%s" % (rec["side"], q, rec["symbol"], C.inr(a.price), (" Realised %s." % C.inr(pnl)) if pnl is not None else ""))
    else:
        print("Recorded: order %d %s. It no longer counts toward today's limits." % (a.index, a.status))
    return 0


def cmd_paper_fill(a):
    orders, cfg, risk, state, today, now = load(a)
    o = pick(orders, a.index)
    rec = _approved(state, C.fingerprint(o), today)
    if not rec:
        raise TicketError("order %d has no approved yes today: approve it first" % a.index)
    price = a.price or ref_price(o)
    a.status, a.qty, a.note = "filled", None, "paper fill (simulated, not a market fill)"
    a.price = price
    print("PAPER fill: simulated at %s. This is a ledger entry, not a trade." % C.inr(price))
    return cmd_result(a)


def cmd_fill(a):
    cfg = C.read_config(a.config)
    state = C.read_json(a.state, None) or {"orders": []}
    now = C.parse_now(a.now)
    today = C.to_ist(now).date().isoformat()
    sym, side = a.symbol.upper(), a.side.upper()
    stop = a.stop
    target = a.target
    if side == "BUY" and stop is None:
        prev = [r for r in state["orders"] if r.get("symbol") == sym and r.get("side") == "BUY" and r.get("status") == "approved"]
        if prev:
            stop, target = prev[-1].get("stop"), prev[-1].get("target")
    pf, pnl = apply_fill(a.portfolio, cfg, sym, side, a.qty, a.price, today, stop, target, a.exit_by)
    log_rec(a, state, now, today, symbol=sym, side=side, qty=a.qty, price=a.price, kind="entry" if side == "BUY" else "exit",
            status="filled", note="recorded by hand", max_loss=(round(a.qty * (a.price - stop), 2) if side == "BUY" and stop else None), stop=stop)
    print("Recorded: %s %g %s at %s.%s Cash now %s." % (side, a.qty, sym, C.inr(a.price), (" Realised %s." % C.inr(pnl)) if pnl is not None else "", C.inr(pf["cash"])))
    return 0


def cmd_flatten(a):
    cfg = C.read_config(a.config)
    pf = C.read_json(a.portfolio, None) or {}
    pos = {p["symbol"]: p for p in pf.get("positions", [])}
    sym = a.symbol.upper()
    if sym not in pos:
        raise TicketError("%s is not in %s; record the buy first (ticket.py fill)" % (sym, a.portfolio))
    p = pos[sym]
    q = a.qty or p["qty"]
    if q > p["qty"] + 1e-9:
        raise TicketError("you hold %g %s, not %g" % (p["qty"], sym, q))
    o = {"symbol": sym, "exchange": "NSE", "side": "SELL", "qty": int(q), "product": p.get("product", "D"), "order_type": "MARKET",
         "validity": "DAY", "ref_price": p.get("last_price") or p["avg_price"], "why": "close %s: sell %g shares you hold" % (sym, q),
         "plan": {"entry": p["avg_price"]}}
    C.write_json(a.orders, {"orders": [o]})
    print("Wrote a SELL ticket to %s. Next: /trader-risk (a sell of shares you hold is never blocked by day limits), then ticket.py show." % a.orders)
    print("Cancel the stop-loss and target SELL orders you placed for these shares first, or Upstox will reject the new sell.")
    return 0


def cmd_positions(a):
    pf = C.read_json(a.portfolio, None)
    if not pf:
        print("No paper ledger yet (%s)." % a.portfolio)
        return 1
    prices = {k.upper(): (v.get("price") if isinstance(v, dict) else v) for k, v in ((C.read_json(a.prices, {}) or {}).get("prices") or {}).items()}
    print("Cash %s, realised P&L %s (paper ledger unless you record real fills)." % (C.inr(pf.get("cash")), C.inr(pf.get("realized_pnl", 0))))
    for p in pf.get("positions", []):
        last = C.fnum(prices.get(p["symbol"]))
        pl = (" last %s, unrealised %s" % (C.inr(last), C.inr((last - p["avg_price"]) * p["qty"]))) if last else ""
        print("  %-12s %g @ %s  stop %s target %s exit by %s%s" % (p["symbol"], p["qty"], C.inr(p["avg_price"]), C.inr(p.get("stop")) if p.get("stop") else "none",
                                                                  C.inr(p.get("target")) if p.get("target") else "none", p.get("exit_by") or "-", pl))
    return 0


def cmd_log(a):
    for r in (C.read_json(a.state, None) or {"orders": []})["orders"]:
        print("%s  %-9s %-4s %s %s  %s" % (r.get("at"), r.get("status"), r.get("side"), r.get("qty"), r.get("symbol"), r.get("note") or r.get("reply") or ""))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--orders", default="trader/orders.json")
    p.add_argument("--config", default="trader/config.json")
    p.add_argument("--risk", default="trader/state/risk.json")
    p.add_argument("--state", default=STATE)
    p.add_argument("--portfolio", default="trader/portfolio.json")
    p.add_argument("--prices", default="trader/prices.json")
    p.add_argument("--instruments")
    p.add_argument("--now")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("show"); s.add_argument("--index", type=int)
    s = sub.add_parser("approve"); s.add_argument("--index", type=int, required=True); s.add_argument("--reply", required=True)
    s = sub.add_parser("decline"); s.add_argument("--index", type=int, required=True); s.add_argument("--reply")
    s = sub.add_parser("result"); s.add_argument("--index", type=int, required=True)
    s.add_argument("--status", choices=["filled", "cancelled", "failed"], required=True)
    s.add_argument("--price", type=float); s.add_argument("--qty", type=float); s.add_argument("--note")
    s = sub.add_parser("paper-fill"); s.add_argument("--index", type=int, required=True); s.add_argument("--price", type=float)
    s = sub.add_parser("fill"); s.add_argument("--symbol", required=True); s.add_argument("--side", choices=["buy", "sell", "BUY", "SELL"], required=True)
    s.add_argument("--qty", type=float, required=True); s.add_argument("--price", type=float, required=True)
    s.add_argument("--stop", type=float); s.add_argument("--target", type=float); s.add_argument("--exit-by")
    s = sub.add_parser("flatten"); s.add_argument("--symbol", required=True); s.add_argument("--qty", type=float)
    sub.add_parser("positions"); sub.add_parser("log")
    a = p.parse_args(argv)
    try:
        return {"show": cmd_show, "approve": cmd_approve, "decline": cmd_decline, "result": cmd_result, "paper-fill": cmd_paper_fill,
                "fill": cmd_fill, "flatten": cmd_flatten, "positions": cmd_positions, "log": cmd_log}[a.cmd](a)
    except C.CoreError as e:
        print(str(e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
