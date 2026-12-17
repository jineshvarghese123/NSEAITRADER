"""Build SYNTHETIC, Upstox-shaped candle fixtures for the offline tests (deterministic, seed-based).

These are NOT real market data. They exist so the tests can run with no network and no token.
Output: tests/fixtures/synthetic/<SYMBOL>.<tf>.json in Upstox's response shape (newest candle first)."""
import datetime
import json
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "core"))
import nsecore as C  # noqa: E402

OUT = os.path.join(ROOT, "tests", "fixtures", "synthetic")
TODAY = datetime.date(2026, 12, 17)


def days_back(n, end):
    out, d = [], end
    while len(out) < n:
        if C.trading_day(d):
            out.append(d)
        d -= datetime.timedelta(days=1)
    return out[::-1]


def row(dt, o, h, l, c, v):
    return [dt.strftime("%Y-%m-%dT%H:%M:00+05:30"), round(o, 2), round(h, 2), round(l, 2), round(c, 2), int(v), 0]


def save(sym, tf, rows):
    os.makedirs(OUT, exist_ok=True)
    doc = {"_synthetic": True, "status": "success", "data": {"candles": rows[::-1]}}
    with open(os.path.join(OUT, "%s.%s.json" % (sym, tf)), "w") as f:
        json.dump(doc, f)


def daily(sym, seed, start_px, drift, vol, end, n=320, last="none"):
    r = random.Random(seed)
    px, rows = start_px, []
    ds = days_back(n, end)
    for d in ds:
        o = px * (1 + r.gauss(0, vol / 3))
        c = o * (1 + r.gauss(drift, vol))
        h = max(o, c) * (1 + abs(r.gauss(0, vol / 2)))
        l = min(o, c) * (1 - abs(r.gauss(0, vol / 2)))
        rows.append([d, o, h, l, c, 1_000_000 * (1 + r.random())])
        px = c
    if last == "breakout":
        d, o, h, l, c, v = rows[-1]
        hi = max(x[2] for x in rows[-21:-1])
        rows[-2][4] = min(rows[-2][4], hi * 0.995)
        rows[-2][2] = min(rows[-2][2], hi * 0.997)
        c = hi * 1.012
        rows[-1] = [d, hi * 0.998, c * 1.003, hi * 0.995, c, v * 2.2]
    out = [row(datetime.datetime.combine(d, datetime.time(0, 0)), o, h, l, c, v) for d, o, h, l, c, v in rows]
    save(sym, "1d", out)
    return rows


def intraday(sym, seed, daily_rows, end, tf_min, breakout_today=False):
    """5-minute (or 60-minute) bars for each daily row; today (`end`) breaks its range if asked."""
    r = random.Random(seed)
    rows = []
    for d, o, h, l, c, v in daily_rows:
        if tf_min == 5:
            starts = [datetime.datetime.combine(d, C.OPEN) + datetime.timedelta(minutes=5 * i) for i in range(75)]
        else:
            starts = [datetime.datetime.combine(d, C.OPEN) + datetime.timedelta(minutes=60 * i) for i in range(7)]
        n = len(starts)
        px = o
        for i, s in enumerate(starts):
            target = o + (c - o) * (i + 1) / n
            bo = px
            bc = target * (1 + r.gauss(0, 0.0012 * (tf_min / 5) ** 0.5))
            bh = max(bo, bc) * (1 + abs(r.gauss(0, 0.0006)))
            bl = min(bo, bc) * (1 - abs(r.gauss(0, 0.0006)))
            rows.append([s, bo, bh, bl, bc, v / n * (1.6 if i < 3 else 1)])
            px = bc
    if breakout_today and tf_min == 5:
        day = [x for x in rows if x[0].date() == end]
        base = day[0][1]
        for i, x in enumerate(day):
            if i < 3:      # opening range 9:15-9:30: tight
                x[1:5] = [base * (1 + 0.0004 * i), base * (1 + 0.0030), base * (1 - 0.0020), base * (1 + 0.0010)]
            elif i < 9:
                x[1:5] = [base * 1.0010, base * 1.0028, base * 0.9990, base * 1.0012]
            else:      # 10:00 bar (index 9) closes above the range high
                p = base * (1.0060 + 0.0004 * (i - 9))
                x[1:5] = [p * 0.9995, p * 1.0008, p * 0.9990, p]
    out = [row(x[0], *x[1:]) for x in rows]
    save(sym, "%dm" % tf_min if tf_min == 5 else "1h", out)


def main():
    up = daily("DEMOUP", 7, 400.0, 0.0009, 0.011, TODAY - datetime.timedelta(days=1), last="breakout")
    d_up_today = up[-1]
    # intraday files hold 60 sessions up to and including TODAY
    base = daily("DEMOUP_I", 7, 400.0, 0.0009, 0.011, TODAY, n=60)
    for f in os.listdir(OUT):
        if f.startswith("DEMOUP_I."):
            os.remove(os.path.join(OUT, f))
    intraday("DEMOUP", 11, base, TODAY, 5, breakout_today=True)
    intraday("DEMOUP", 12, base, TODAY, 60)
    # a swing-test copy of the daily series that INCLUDES today's bar for time-machine / exit tests
    down = daily("DEMODOWN", 3, 900.0, -0.0025, 0.012, TODAY - datetime.timedelta(days=1))
    daily("DEMOCHEAP", 5, 20.0, 0.0005, 0.02, TODAY - datetime.timedelta(days=1))
    flat = daily("DEMOFLAT", 9, 250.0, 0.0, 0.008, TODAY - datetime.timedelta(days=1))
    print("synthetic fixtures written to", OUT)


if __name__ == "__main__":
    main()
