#!/usr/bin/env python3
"""trader-timemachine: replay a trade plan 10,000 times from the stock's own bars, plus the real history.

  timemachine.py run                      plan from trader/plan.json (swing: daily bars; intraday: 5-minute bars)
  timemachine.py run --write --seed 19
  timemachine.py run --symbol X --entry 1250 --stop 1210 --target 1330 --tf 1d --hold-days 10

A simulation built from the stock's own past bars, not a prediction."""
import argparse
import datetime
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nsecore as C  # noqa: E402

COIN_FLIP, STRONG, MANY_NEITHER = 0.05, 0.15, 0.40
MIN_DAILY, MIN_SESSIONS = 150, 20
SESSION_BARS = 75
BAD_MOVE = 0.25            # a daily bar that moved more than 25% is a split/bonus/data error: left out


class TMError(C.CoreError):
    pass


# ---------------------------------------------------------------- pools
def daily_pool(bars):
    """Ratios (o,h,l,c over the previous close) from clean daily bars; returns (pool, skipped)."""
    pool, skipped = [], 0
    for p, b in zip(bars, bars[1:]):
        pc = p["c"]
        if pc <= 0 or abs(b["c"] / pc - 1) > BAD_MOVE or abs(b["o"] / pc - 1) > BAD_MOVE:
            skipped += 1
            continue
        pool.append((b["o"] / pc, b["h"] / pc, b["l"] / pc, b["c"] / pc))
    return pool, skipped


def full_sessions(bars, before_day):
    by = {}
    for b in bars:
        by.setdefault(b["t"][:10], []).append(b)
    out = []
    for d in sorted(by):
        if d >= before_day.isoformat():
            continue
        day = by[d]
        starts = [(datetime.datetime.combine(datetime.date.fromisoformat(d), C.OPEN) + datetime.timedelta(minutes=5 * i)
                   ).strftime("%Y-%m-%dT%H:%M") for i in range(SESSION_BARS)]
        if [x["t"] for x in day] == starts:
            out.append(day)
    return out


def slot_pool(sessions):
    pool = [[] for _ in range(SESSION_BARS)]
    for day in sessions:
        pc = day[0]["o"]
        for i, b in enumerate(day):
            pool[i].append((b["o"] / pc, b["h"] / pc, b["l"] / pc, b["c"] / pc))
            pc = b["c"]
    return pool


# ---------------------------------------------------------------- one step, shared by simulation and history
def step(px, ratios, stop, target):
    """One bar from price px. Returns (new_px, outcome, fill). outcome None|'target'|'stop'.
    Gaps count: an open at/below the stop fills at the open (worse than the stop); the stop is
    checked before the target (a bar touching both counts as the stop)."""
    o, h, l, c = (px * r for r in ratios)
    if o <= stop:
        return c, "stop", o
    if l <= stop:
        return c, "stop", stop
    if o >= target:
        return c, "target", o
    if h >= target:
        return c, "target", target
    return c, None, None


def simulate(pool, entry, stop, target, steps, first_slot=0, replays=10000, seed=19, window=2, intraday=False,
             keep_paths=120):
    rng = random.Random(seed)
    risk = entry - stop
    n_t = n_s = n_n = green = gaps = 0
    rs, closes, paths = [], [], []
    for k in range(replays):
        px, out, fill = entry, None, None
        path = [entry]
        for j in range(steps):
            if intraday:
                s = first_slot + j
                lo, hi = max(0, s - window), min(SESSION_BARS, s + window + 1)
                cand = [r for q in range(lo, hi) for r in pool[q]]
                ratios = cand[rng.randrange(len(cand))]
            else:
                ratios = pool[rng.randrange(len(pool))]
            px, out, fill = step(px, ratios, stop, target)
            path.append(px)
            if out:
                break
        if out == "target":
            n_t += 1
            r = (fill - entry) / risk
            green += 1
        elif out == "stop":
            n_s += 1
            r = (fill - entry) / risk
            if fill < stop - 1e-9:
                gaps += 1
        else:
            n_n += 1
            r = (px - entry) / risk
            green += px > entry
        rs.append(r)
        closes.append(px if not out else (fill or px))
        if k < keep_paths:
            paths.append([round(x, 2) for x in path])
    closes.sort()
    q = lambda f: closes[min(len(closes) - 1, int(f * len(closes)))]
    return {"replays": replays, "seed": seed, "steps": steps, "target": n_t / replays, "stop": n_s / replays,
            "neither": n_n / replays, "green": green / replays, "avg_r": sum(rs) / len(rs),
            "gap_stops": gaps / replays, "median": q(0.5), "p5": q(0.05), "p95": q(0.95), "paths": paths[:60]}


# ---------------------------------------------------------------- history: the plan's own rule on real bars
def run_trade(bars, i0, entry, stop, target, steps):
    """Walk real bars from index i0 (entry at its open price `entry`). Returns (outcome, R)."""
    risk = entry - stop
    last = None
    for b in bars[i0:i0 + steps]:
        last = b
        if b["o"] <= stop:
            return "stop", (b["o"] - entry) / risk
        if b["l"] <= stop:
            return "stop", (stop - entry) / risk
        if b["o"] >= target:
            return "target", (b["o"] - entry) / risk
        if b["h"] >= target:
            return "target", (target - entry) / risk
    return "neither", ((last["c"] if last else entry) - entry) / risk


def history_swing(bars, plan, lookback=20):
    """Every past first close above the prior `lookback`-bar high; enter at the next open with the plan's
    stop % and R multiple (scale-free, like for like)."""
    out = []
    risk_pct, rr = plan["risk_pct"] / 100.0, plan["target_r"]
    steps = int(plan.get("hold_days") or 10)
    for i in range(lookback + 1, len(bars) - 1):
        lv = max(b["h"] for b in bars[i - lookback:i])
        lvp = max(b["h"] for b in bars[i - lookback - 1:i - 1])
        if not (bars[i]["c"] > lv and bars[i - 1]["c"] <= lvp):
            continue
        e = bars[i + 1]["o"]
        stop = C.round_tick(e * (1 - risk_pct), plan.get("tick_size", 0.05), "down")
        tgt = e + rr * (e - stop)
        o, r = run_trade(bars, i + 1, e, stop, tgt, steps)
        out.append((bars[i]["t"][:10], o, r))
    return out


def history_orb(sessions, plan, or_bars=3):
    out = []
    rr = plan["target_r"]
    for day in sessions:
        hi, lo = max(b["h"] for b in day[:or_bars]), min(b["l"] for b in day[:or_bars])
        trig = next((i for i in range(or_bars, SESSION_BARS - 1) if day[i]["c"] > hi), None)
        if trig is None:
            continue
        e = day[trig]["c"]
        stop = (hi + lo) / 2.0 if plan.get("stop_rule") == "or-mid" else lo if plan.get("stop_rule") == "or-low" else e * (1 - plan["risk_pct"] / 100.0)
        stop = C.round_tick(stop, plan.get("tick_size", 0.05), "down")
        if stop >= e:
            continue
        tgt = e + rr * (e - stop)
        o, r = run_trade(day, trig + 1, e, stop, tgt, SESSION_BARS)
        out.append((day[0]["t"][:10], o, r))
    return out


# ---------------------------------------------------------------- verdict
def lean(mc):
    hit = mc["target"] + mc["stop"]
    return None if hit <= 0 else mc["target"] / hit


def verdict(mc, r_mult):
    p = lean(mc)
    if p is None:
        return "No replay hit the target or the stop: the answer is the price at the end."
    be = 1.0 / (1.0 + r_mult)
    diff = p - be
    shown = "target first %.1f%% vs stop first %.1f%%" % (mc["target"] * 100, mc["stop"] * 100)
    if abs(diff) < COIN_FLIP:
        head = "Close to a coin flip" if abs(r_mult - 1) < 0.05 else "Close to break-even"
    elif abs(diff) < STRONG:
        head = "Leans toward the target" if diff > 0 else "Leans toward the stop"
    else:
        head = "Strongly toward the target" if diff > 0 else "Strongly toward the stop"
    return "%s: %s (the target needs %.0f%% of the replays that hit a side; it got %.0f%%)." % (head, shown, be * 100, p * 100)


def notes(mc, until_label):
    out = []
    if mc["neither"] > MANY_NEITHER:
        out.append("%.1f%% of the replays hit neither level by %s; the price then decides those." % (mc["neither"] * 100, until_label))
    p = lean(mc)
    if p is not None and ((mc["avg_r"] < 0) != (p < 0.5)) and abs(mc["avg_r"]) > 0.02:
        out.append("The average R (%+.3f) points the other way, because of the replays that hit neither." % mc["avg_r"])
    if mc.get("gap_stops", 0) > 0.01:
        out.append("%.1f%% of replays gapped through the stop and filled below it (counted at the worse price)." % (mc["gap_stops"] * 100))
    return out


# ---------------------------------------------------------------- orchestration
def load_plan(a, now):
    raw = C.read_json(a.plan, None) if not (a.symbol and a.entry and a.stop and a.target) else None
    if raw is None and not (a.symbol and a.entry and a.stop and a.target):
        raise TMError("no %s: run /trader-exit first, or pass --symbol --entry --stop --target" % a.plan)
    p = dict(raw or {})
    for k in ("symbol", "entry", "stop", "target"):
        v = getattr(a, k)
        if v is not None:
            p[k] = v.upper() if k == "symbol" else float(v)
    p.setdefault("tf", a.tf or "1d")
    if a.tf:
        p["tf"] = a.tf
    risk = p["entry"] - p["stop"]
    if risk <= 0 or p["target"] <= p["entry"]:
        raise TMError("the plan does not make sense: stop %s, entry %s, target %s" % (p["stop"], p["entry"], p["target"]))
    p.setdefault("risk_pct", round(risk / p["entry"] * 100, 2))
    p.setdefault("target_r", round((p["target"] - p["entry"]) / risk, 2))
    p.setdefault("stop_rule", "price")
    if a.hold_days:
        p["hold_days"] = a.hold_days
    return p


def run(a):
    now = C.parse_now(a.now)
    plan = load_plan(a, now)
    cfg = C.read_config(a.config)
    src = C.make_source(a.offline, a.instruments, a.universe)
    sym, tf = plan["symbol"], plan["tf"]
    entry, stop, target = plan["entry"], plan["stop"], plan["target"]
    risk = entry - stop
    if tf == "1d":
        bars = src.bars(sym, "1d", now, days=760)
        if len(bars) < MIN_DAILY:
            raise TMError("only %d daily bars for %s; need %d (about 7 months). Too little history to replay." % (len(bars), sym, MIN_DAILY))
        pool, skipped = daily_pool(bars)
        steps = int(plan.get("hold_days") or cfg.get("hold_days", 10))
        mc = simulate(pool, entry, stop, target, steps, replays=a.replays, seed=a.seed, intraday=False)
        hist = history_swing(bars, plan)
        until = "day %d (the time stop)" % steps
        basis = "%d daily bars, %s to %s%s" % (len(bars), bars[0]["t"][:10], bars[-1]["t"][:10],
                                              (" (%d split/bonus-sized moves left out)" % skipped) if skipped else "")
        horizon = "%d trading days" % steps
    else:
        if tf != "5m":
            raise TMError("intraday replay uses 5-minute bars (tf 5m); the plan says %s" % tf)
        bars = src.bars(sym, "5m", now, days=90)
        day = C.to_ist(now).date()
        if plan.get("entry_time"):
            day = datetime.date.fromisoformat(plan["entry_time"][:10])
        sessions = full_sessions(bars, day)[-60:]
        if len(sessions) < MIN_SESSIONS:
            raise TMError("only %d full sessions of 5-minute bars; need %d" % (len(sessions), MIN_SESSIONS))
        pool = slot_pool(sessions)
        et = plan.get("entry_time") or "%s 10:00" % day
        slot = max(0, (int(et[11:13]) * 60 + int(et[14:16]) - (9 * 60 + 15)) // 5)
        end_t = C.parse_hhmm(a.until or plan.get("flat_by") or "15:30")
        end_slot = min(SESSION_BARS, (end_t.hour * 60 + end_t.minute - (9 * 60 + 15)) // 5)
        steps = max(1, end_slot - slot)
        mc = simulate(pool, entry, stop, target, steps, first_slot=slot, replays=a.replays, seed=a.seed, intraday=True)
        hist = history_orb(sessions, plan) if plan.get("setup") == "orb" else []
        until = C.hm(end_t) + " IST"
        basis = "%d full 5-minute sessions" % len(sessions)
        horizon = "%d five-minute bars to %s" % (steps, until)
    doc = {"plan": plan, "mc": mc, "history": [{"date": d, "outcome": o, "r": round(r, 3)} for d, o, r in hist],
           "verdict": verdict(mc, plan["target_r"]), "notes": notes(mc, until), "basis": basis, "horizon": horizon}
    est = float(cfg.get("est_cost_pct_per_side", 0.0))
    doc["cost_r"] = round(2 * est / 100.0 * entry / risk, 3) if plan.get("product", "D") == "D" else None
    return doc


def report(doc):
    mc, p = doc["mc"], doc["plan"]
    L = ["%s: %d replays of %s, from %s. Seed %d." % (p["symbol"], mc["replays"], doc["horizon"], doc["basis"], mc["seed"]),
         "  entry %s, stop %s, target %s (%gR)" % (C.inr(p["entry"]), C.inr(p["stop"]), C.inr(p["target"]), p["target_r"]),
         "  target first   %5.1f %%" % (mc["target"] * 100),
         "  stop first     %5.1f %%" % (mc["stop"] * 100),
         "  neither        %5.1f %%   still open at the end" % (mc["neither"] * 100),
         "  green          %5.1f %%   target first, or above the entry at the end" % (mc["green"] * 100),
         "  Price at the end: median %s, 90%% of replays between %s and %s." % (C.inr(mc["median"]), C.inr(mc["p5"]), C.inr(mc["p95"])),
         "  Average R: %+.3f (before costs)%s" % (mc["avg_r"], (", costs are about %.2f R a round trip" % doc["cost_r"]) if doc.get("cost_r") else "")]
    h = doc["history"]
    if h:
        t = sum(1 for x in h if x["outcome"] == "target")
        s = sum(1 for x in h if x["outcome"] == "stop")
        n = len(h) - t - s
        L.append("History: the same rule on the stock's real past fired %d times: %d target, %d stop, %d neither. Average R %+.3f." % (
            len(h), t, s, n, sum(x["r"] for x in h) / len(h)))
        if len(h) < 10:
            L.append("  Only %d past signals: too few to say anything." % len(h))
    else:
        L.append("History: this setup's rule cannot be replayed on past bars (or it never fired): only the simulation above.")
    L.append(doc["verdict"])
    L.extend(doc["notes"])
    L.append("Built from the stock's own past bars. Results, earnings, news or a circuit halt can do things those bars never did. Not a prediction.")
    return "\n".join(L)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--plan", default="trader/plan.json")
    r.add_argument("--symbol")
    r.add_argument("--entry", type=float)
    r.add_argument("--stop", type=float)
    r.add_argument("--target", type=float)
    r.add_argument("--tf", choices=["1d", "5m"])
    r.add_argument("--hold-days", type=int)
    r.add_argument("--until")
    r.add_argument("--replays", type=int, default=10000)
    r.add_argument("--seed", type=int, default=19)
    r.add_argument("--offline")
    r.add_argument("--instruments")
    r.add_argument("--universe", default=C.UNIVERSE_FILE)
    r.add_argument("--config", default="trader/config.json")
    r.add_argument("--now")
    r.add_argument("--write", action="store_true")
    r.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    try:
        doc = run(a)
    except C.CoreError as e:
        print("Cannot run: %s" % e)
        return 1
    if a.write:
        C.write_json("trader/timemachine.json", doc)
    print(json.dumps(doc, indent=2) if a.json else report(doc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
