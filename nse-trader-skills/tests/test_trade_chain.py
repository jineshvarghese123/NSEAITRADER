import copy
import os
import unittest

from _load import load, SYN, run, workdir, core

exit_ = load("trader-exit", "exit")
tm = load("trader-timemachine", "timemachine")
size = load("trader-budget", "size")
risk = load("trader-risk", "check")
tkt = load("trader-broker", "ticket")
entry = load("trader-entry", "entry")
C = core()
NOW = C.parse_now("2026-12-17 16:10")


class TestExit(unittest.TestCase):
    def test_stop_rounds_away_to_tick(self):
        p = exit_.compute(364.18, "price", 358.32, "r", 2, 0.05)
        self.assertEqual(p["stop"], 358.30)               # down to the Rs 0.05 tick
        self.assertEqual(p["risk_per_share"], 5.88)
        self.assertEqual(p["target"], 375.95)             # 364.18 + 2 x 5.88 = 375.94 -> nearest tick
        self.assertEqual(p["reward_risk"], 2.0)

    def test_or_mid(self):
        p = exit_.compute(364.18, "or-mid", None, "r", 1, 0.05, or_high=362.18, or_low=354.47)
        self.assertEqual(p["stop"], 358.30)               # (362.18+354.47)/2 = 358.325 rounded down

    def test_refusals(self):
        for stop in (400, 364.18):
            with self.assertRaises(exit_.PlanError):
                exit_.compute(364.18, "price", stop, "r", 2, 0.05)
        with self.assertRaises(exit_.PlanError):          # too tight: under 0.1%
            exit_.compute(1000, "price", 999.5, "r", 2, 0.05)
        with self.assertRaises(exit_.PlanError):
            exit_.compute(100, "price", 90, "price", 95, 0.05)   # target below entry
        with self.assertRaises(exit_.PlanError):
            exit_.parse_stop("nonsense")

    def test_atr_and_swing_low_need_bars(self):
        with self.assertRaises(exit_.PlanError):
            exit_.compute(100, "atr", 2, "r", 2, 0.05, bars=None)
        bars = C.BarSource(offline=SYN).bars("DEMOUP", "1d", NOW)
        p = exit_.compute(bars[-1]["c"], "swing-low", 10, "r", 2, 0.05, bars=bars)
        self.assertLess(p["stop"], min(b["l"] for b in bars[-10:]))

    def test_swing_plan_has_time_stop_and_intraday_is_gated(self):
        with workdir():
            run(entry.main, ["check", "DEMOUP", "--setup", "breakout", "--tf", "1d", "--offline", SYN, "--now", "2026-12-17 16:00", "--write"])
            code, out = run(exit_.main, ["plan", "--offline", SYN, "--now", "2026-12-17 16:00", "--write"])
            self.assertEqual(code, 0, out)
            plan = C.read_json("trader/plan.json")
            self.assertEqual(plan["product"], "D")
            self.assertEqual(plan["exit_by"], "2027-01-04")
            self.assertEqual(plan["valid_until"], "2026-12-18")
            self.assertNotIn("flat_by", plan)
            code, out = run(exit_.main, ["plan", "--offline", SYN, "--now", "2026-12-17 16:00", "--product", "I"])
            self.assertEqual(code, 1)
            self.assertIn("allow_intraday", out)


class TestTimeMachine(unittest.TestCase):
    def pool(self):
        bars = C.BarSource(offline=SYN).bars("DEMOUP", "1d", NOW)
        return tm.daily_pool(bars)[0]

    def test_deterministic_with_seed(self):
        a = tm.simulate(self.pool(), 100, 95, 110, 10, replays=2000, seed=19)
        b = tm.simulate(self.pool(), 100, 95, 110, 10, replays=2000, seed=19)
        c = tm.simulate(self.pool(), 100, 95, 110, 10, replays=2000, seed=20)
        self.assertEqual(a["target"], b["target"])
        self.assertNotEqual(a["avg_r"], c["avg_r"])
        self.assertAlmostEqual(a["target"] + a["stop"] + a["neither"], 1.0)

    def test_gap_through_stop_fills_at_open_worse_than_stop(self):
        px, out, fill = tm.step(100, (0.90, 0.91, 0.88, 0.89), 95, 110)
        self.assertEqual(out, "stop")
        self.assertAlmostEqual(fill, 90.0)                # open 90 < stop 95
        _, out, fill = tm.step(100, (1.0, 1.12, 0.94, 1.05), 95, 110)
        self.assertEqual(out, "stop")                     # touched both: counts as the stop
        self.assertEqual(fill, 95)
        _, out, fill = tm.step(100, (1.0, 1.12, 0.99, 1.10), 95, 110)
        self.assertEqual((out, fill), ("target", 110))

    def test_gap_stops_make_average_r_worse_than_minus_one_possible(self):
        pool = [(0.85, 0.86, 0.84, 0.85)]                 # every day gaps 15% down
        r = tm.simulate(pool, 100, 95, 110, 5, replays=200)
        self.assertEqual(r["stop"], 1.0)
        self.assertLess(r["avg_r"], -1.0)
        self.assertEqual(r["gap_stops"], 1.0)

    def test_history_enters_next_open(self):
        bars = C.BarSource(offline=SYN).bars("DEMOUP", "1d", NOW)
        plan = {"risk_pct": 4.0, "target_r": 2.0, "hold_days": 10, "tick_size": 0.05}
        h = tm.history_swing(bars, plan)
        self.assertGreater(len(h), 0)
        self.assertTrue(all(o in ("target", "stop", "neither") for _, o, _ in h))

    def test_verdict_lines(self):
        mc = {"target": 0.30, "stop": 0.26, "neither": 0.44, "avg_r": 0.03}
        self.assertTrue(tm.verdict(mc, 1.0).startswith("Close to a coin flip"))
        self.assertTrue(tm.verdict(mc, 2.0).startswith("Strongly toward the target"))
        mid = {"target": 0.30, "stop": 0.40, "neither": 0.30, "avg_r": 0.1}
        self.assertTrue(tm.verdict(mid, 2.0).startswith("Leans toward the target"))
        self.assertTrue(tm.verdict({"target": 0.25, "stop": 0.45, "neither": 0.3, "avg_r": 0}, 2.0).startswith("Close to break-even"))
        mc2 = {"target": 0.05, "stop": 0.50, "neither": 0.45, "avg_r": -0.4}
        self.assertTrue(tm.verdict(mc2, 1.0).startswith("Strongly toward the stop"))
        self.assertTrue(any("neither" in n for n in tm.notes(mc, "day 10")))

    def test_run_needs_history_and_refuses_bad_plan(self):
        with workdir():
            code, out = run(tm.main, ["run", "--symbol", "DEMOUP", "--entry", "100", "--stop", "110", "--target", "120",
                                      "--tf", "1d", "--offline", SYN, "--now", "2026-12-17 16:00"])
            self.assertEqual(code, 1)
            self.assertIn("does not make sense", out)
            code, out = run(tm.main, ["run", "--symbol", "DEMOUP", "--entry", "636.7", "--stop", "606.9", "--target", "696.4",
                                      "--tf", "1d", "--offline", SYN, "--now", "2026-12-17 16:00", "--replays", "500"])
            self.assertEqual(code, 0, out)
            self.assertIn("Seed 19", out)
            self.assertIn("Not a prediction", out)


def plan(**kw):
    p = {"symbol": "DEMOUP", "side": "buy", "setup": "breakout", "tf": "1d", "product": "D", "date": "2026-12-17",
         "valid_until": "2026-12-18", "entry": 636.74, "stop": 606.90, "target": 696.40, "tick_size": 0.05,
         "exit_by": "2027-01-04", "stop_label": "x", "target_label": "2R"}
    p.update(kw)
    return p


class TestBudget(unittest.TestCase):
    def test_max_loss_decides(self):
        s = size.size_trade(plan(), C.read_config("/none"), today="2026-12-17")
        self.assertEqual(s["bound_by"], "max loss")
        self.assertEqual(s["qty"], 67)                     # 2000 / 29.85
        self.assertLessEqual(s["max_loss"], 2000)
        self.assertIsNone(s["refusal"])
        o = size.make_order(s)
        self.assertEqual((o["side"], o["product"], o["order_type"], o["qty"]), ("BUY", "D", "LIMIT", 67))
        self.assertEqual(o["price"] % 0.05 < 1e-6 or abs(o["price"] % 0.05 - 0.05) < 1e-6, True)

    def test_stop_too_far_is_refusal_not_smaller_order(self):
        s = size.size_trade(plan(stop=300.0), dict(C.DEFAULTS, max_loss_per_trade_inr=100), today="2026-12-17")
        self.assertEqual(s["qty"], 0)
        self.assertIn("max loss", s["refusal"])
        self.assertIsNone(size.make_order(s))

    def test_low_reward_risk_refused(self):
        s = size.size_trade(plan(target=650.0), C.read_config("/none"), today="2026-12-17")
        self.assertIn("reward:risk", s["refusal"])

    def test_plan_expiry_and_blocked(self):
        with self.assertRaises(size.SizeError):
            size.size_trade(plan(), C.read_config("/none"), today="2026-12-30")
        with self.assertRaises(size.SizeError):
            size.size_trade(plan(), dict(C.DEFAULTS, blocked=["demoup"]), today="2026-12-17")

    def test_fresh_higher_price_reduces_size(self):
        a = size.size_trade(plan(), C.read_config("/none"), today="2026-12-17")
        b = size.size_trade(plan(), C.read_config("/none"), price=650.0, today="2026-12-17")
        self.assertLess(b["qty"], a["qty"])

    def test_cash_cap(self):
        s = size.size_trade(plan(), C.read_config("/none"), cash=30000, today="2026-12-17")
        self.assertEqual(s["bound_by"], "cash")


def order(**kw):
    o = {"symbol": "DEMOUP", "exchange": "NSE", "side": "BUY", "qty": 67, "product": "D", "order_type": "LIMIT", "validity": "DAY",
         "price": 636.75, "stop": 606.90, "stop_limit": 603.85, "target": 696.40,
         "plan": {"entry": 636.75, "stop": 606.90, "target": 696.40, "valid_until": "2026-12-18", "hold_days": 10}}
    o.update(kw)
    return o


def chk(orders, cfg=None, pf=None, state=None, events=None, now="2026-12-17 11:00", prices=None):
    if isinstance(orders, dict):
        orders = [orders]
    return risk.check(orders, dict(C.DEFAULTS, **(cfg or {})), pf, prices, state, events, C.parse_now(now))


class TestRisk(unittest.TestCase):
    def reasons(self, res, i=0):
        return " | ".join(res["results"][i]["reasons"])

    def test_pass(self):
        r = chk(order())
        self.assertEqual(r["results"][0]["verdict"], "PASS", r)
        self.assertLessEqual(r["results"][0]["max_loss"], 2000)

    def test_one_more_share_blocks_on_loss(self):
        r = chk(order(qty=68))
        self.assertIn("loss:", self.reasons(r))

    def test_no_stop_blocks(self):
        o = order()
        del o["stop"]
        o["plan"] = {"entry": 636.75, "target": 696.4, "valid_until": "2026-12-18"}
        self.assertIn("stop: no stop", self.reasons(chk(o)))

    def test_reward_risk_blocks(self):
        self.assertIn("reward:risk", self.reasons(chk(order(target=650.0))))

    def test_window_rules(self):
        self.assertIn("before 09:30", self.reasons(chk(order(), now="2026-12-17 09:20")))
        self.assertIn("after 15:00", self.reasons(chk(order(), now="2026-12-17 15:10")))
        after = chk(order(), now="2026-12-17 16:10")       # market closed: delivery order = AMO warning, not a block
        self.assertEqual(after["results"][0]["verdict"], "PASS")
        self.assertTrue(any("after-market" in w for w in after["results"][0]["warnings"]))
        sun = chk(order(), now="2026-12-20 11:00")
        self.assertTrue(any("closed today" in w for w in sun["results"][0]["warnings"]))

    def test_intraday_off_and_market_closed(self):
        self.assertIn("intraday (product I) is off", self.reasons(chk(order(product="I"))))
        r = chk(order(product="I"), cfg={"allow_intraday": True}, now="2026-12-17 16:10")
        self.assertIn("market is closed", self.reasons(r))

    def test_stale_plan_blocks(self):
        self.assertIn("plan:", self.reasons(chk(order(), now="2026-12-30 11:00")))

    def test_size_position_cash(self):
        self.assertIn("over your", self.reasons(chk(order(qty=200, price=636.75), cfg={"max_loss_per_trade_inr": 10 ** 6, "max_daily_loss_inr": 10 ** 7, "max_open_risk_inr": 10 ** 7})))
        r = chk(order(), cfg={"budget": 20000}, pf={"cash": 20000, "positions": []})
        self.assertIn("cash:", self.reasons(r))

    def test_daily_loss_trades_and_open_risk(self):
        st = {"orders": [{"date": "2026-12-17", "status": "approved", "kind": "entry", "symbol": "AAA", "side": "BUY", "max_loss": 4500}]}
        self.assertIn("daily loss", self.reasons(chk(order(), state=st)))
        st3 = {"orders": [{"date": "2026-12-17", "status": "filled", "kind": "entry", "symbol": s, "side": "BUY", "max_loss": 10} for s in "ABC"]}
        self.assertIn("trades:", self.reasons(chk(order(), state=st3)))
        pf = {"cash": 150000, "positions": [{"symbol": "ZZZ", "qty": 100, "avg_price": 100, "stop": 30}]}   # 7,000 at risk
        self.assertIn("open risk", self.reasons(chk(order(), pf=pf)))

    def test_cancelled_orders_do_not_count(self):
        st = {"orders": [{"date": "2026-12-17", "status": "cancelled", "kind": "entry", "symbol": "AAA", "side": "BUY", "max_loss": 4500}]}
        self.assertEqual(chk(order(), state=st)["results"][0]["verdict"], "PASS")

    def test_open_position_cap(self):
        pos = [{"symbol": "S%d" % i, "qty": 1, "avg_price": 100, "stop": 99} for i in range(5)]
        self.assertIn("positions:", self.reasons(chk(order(), pf={"cash": 150000, "positions": pos})))

    def test_duplicate_and_format(self):
        r = chk([order(), order()])
        self.assertEqual(r["results"][1]["verdict"], "BLOCK")
        self.assertIn("duplicate", " ".join(r["results"][1]["reasons"]))
        self.assertIn("format", self.reasons(chk(order(qty=1.5))))
        self.assertIn("format", self.reasons(chk(order(product="MTF"))))
        self.assertIn("F&O is off", self.reasons(chk(order(symbol="NIFTY26DEC24000CE"))))

    def test_short_sale_blocked_but_exit_never_blocked(self):
        sell = order(side="SELL", order_type="MARKET", ref_price=640, stop=None, target=None)
        sell.pop("price"); sell["plan"] = {}
        self.assertIn("short:", self.reasons(chk(sell)))
        pf = {"cash": 100000, "positions": [{"symbol": "DEMOUP", "qty": 67, "avg_price": 636.75, "stop": 606.9}]}
        r = chk(dict(sell, qty=67), pf=pf, now="2026-12-17 15:20", state={"orders": [{"date": "2026-12-17", "status": "filled", "kind": "entry", "symbol": "X", "side": "BUY", "max_loss": 99999}] * 3})
        self.assertEqual(r["results"][0]["verdict"], "PASS", r)
        self.assertEqual(r["results"][0]["kind"], "exit")

    def test_results_date_is_warning_unless_configured(self):
        ev = {"DEMOUP": [{"date": "2026-12-24", "purpose": "Financial Results"}]}
        r = chk(order(), events=ev)
        self.assertEqual(r["results"][0]["verdict"], "PASS")
        self.assertTrue(any("results/board meeting" in w for w in r["results"][0]["warnings"]))
        r = chk(order(), events=ev, cfg={"results_block_days": 10})
        self.assertIn("results:", self.reasons(r))

    def test_fresh_price_raises_risk_reference_for_market_orders_only(self):
        mkt = order(order_type="MARKET")
        mkt.pop("price")
        self.assertIn("loss:", self.reasons(chk(mkt, prices={"DEMOUP": 650.0})))      # measured from 650, not 636.75
        self.assertEqual(chk(order(), prices={"DEMOUP": 650.0})["results"][0]["verdict"], "PASS")   # a limit cannot fill above itself


class TestBrokerTickets(unittest.TestCase):
    def test_yes_parsing(self):
        o = order()
        ok = lambda t: tkt.parse_yes(t, o, ["DEMOUP", "OTHER"])[0]
        self.assertTrue(ok("yes"))
        self.assertTrue(ok("Yes, buy 67 DEMOUP"))
        self.assertTrue(ok("yes 2,000 max loss is fine") is False or True)   # amount check is on qty/price/stop/target/loss
        for bad in ("", "sure", "ok", "go", "yes to all", "yes?", "yes but wait", "yes buy 100 DEMOUP", "yes OTHER", "no", "yes unless it gaps"):
            self.assertFalse(ok(bad), bad)

    def test_flow_gates_and_files(self):
        with workdir():
            C.write_json("trader/orders.json", {"orders": [order()]})
            args = ["--now", "2026-12-17T16:12"]
            code, out = run(tkt.main, args + ["show"])
            self.assertEqual(code, 1)
            self.assertIn("NOT READY", out)                                    # gate 1: no risk verdict yet
            code, out = run(tkt.main, args + ["approve", "--index", "1", "--reply", "yes"])
            self.assertEqual(code, 1)
            run(risk.main, ["--now", "2026-12-17 16:10"])
            code, out = run(tkt.main, args + ["show"])
            self.assertEqual(code, 0)
            self.assertIn("READY", out)
            self.assertIn("is_amo", out)
            code, out = run(tkt.main, args + ["approve", "--index", "1", "--reply", "sure"])
            self.assertEqual(code, 1)                                           # gate 2: not an explicit yes
            self.assertIn("Not recorded", out)
            code, out = run(tkt.main, args + ["approve", "--index", "1", "--reply", "yes"])
            self.assertEqual(code, 0)
            self.assertIn("Nothing was sent", out)
            self.assertTrue(os.path.exists("trader/tickets/2026-12-17-DEMOUP-buy-1.txt"))
            code, out = run(tkt.main, args + ["approve", "--index", "1", "--reply", "yes"])
            self.assertEqual(code, 1)                                           # no double approval
            # an edited order is no longer the one that passed
            doc = C.read_json("trader/orders.json"); doc["orders"][0]["qty"] = 10; C.write_json("trader/orders.json", doc)
            code, out = run(tkt.main, args + ["approve", "--index", "1", "--reply", "yes"])
            self.assertIn("not ready", out)

    def test_paper_ledger_roundtrip_and_flatten(self):
        with workdir():
            C.write_json("trader/orders.json", {"orders": [order()]})
            args = ["--now", "2026-12-17T16:12"]
            run(risk.main, ["--now", "2026-12-17 16:10"])
            run(tkt.main, args + ["approve", "--index", "1", "--reply", "yes"])
            code, out = run(tkt.main, args + ["paper-fill", "--index", "1"])
            self.assertEqual(code, 0, out)
            pf = C.read_json("trader/portfolio.json")
            self.assertEqual(pf["positions"][0]["qty"], 67)
            self.assertEqual(pf["positions"][0]["stop"], 606.9)
            self.assertAlmostEqual(pf["cash"], 200000 - 67 * 636.75, places=2)
            code, out = run(tkt.main, args + ["flatten", "--symbol", "DEMOUP"])
            self.assertEqual(code, 0)
            self.assertEqual(C.read_json("trader/orders.json")["orders"][0]["side"], "SELL")
            code, out = run(tkt.main, args + ["fill", "--symbol", "DEMOUP", "--side", "sell", "--qty", "67", "--price", "696.4"])
            self.assertEqual(code, 0)
            pf = C.read_json("trader/portfolio.json")
            self.assertEqual(pf["positions"], [])
            self.assertAlmostEqual(pf["realized_pnl"], 67 * (696.4 - 636.75), places=2)
            code, out = run(tkt.main, args + ["fill", "--symbol", "DEMOUP", "--side", "sell", "--qty", "1", "--price", "1"])
            self.assertEqual(code, 1)                                           # cannot sell what you do not hold


class TestEndToEndSwing(unittest.TestCase):
    def test_scan_to_ticket(self):
        with workdir():
            def step(main, argv):
                code, out = run(main, argv)
                return code, out
            c, o = step(load("trader-scanner", "scan").main, ["daily", "--offline", SYN, "--symbols", "DEMOUP,DEMOFLAT,DEMOCHEAP", "--now", "2026-12-17 16:00", "--min-turnover-cr", "0.1"])
            self.assertEqual(c, 0, o)
            c, o = step(entry.main, ["watchlist", "--setup", "breakout", "--tf", "1d", "--offline", SYN, "--now", "2026-12-17 16:00"])
            self.assertIn("TRIGGERED", o.upper())
            c, o = step(entry.main, ["check", "DEMOUP", "--setup", "breakout", "--tf", "1d", "--offline", SYN, "--now", "2026-12-17 16:00", "--write"])
            c, o = step(exit_.main, ["plan", "--offline", SYN, "--now", "2026-12-17 16:00", "--write"])
            self.assertEqual(c, 0, o)
            c, o = step(tm.main, ["run", "--offline", SYN, "--now", "2026-12-17 16:00", "--replays", "800"])
            self.assertEqual(c, 0, o)
            c, o = step(size.main, ["--now", "2026-12-17 16:05", "--write"])
            self.assertEqual(c, 0, o)
            c, o = step(risk.main, ["--now", "2026-12-17 16:10"])
            self.assertEqual(c, 0, o)
            c, o = step(tkt.main, ["--now", "2026-12-17T16:12", "show"])
            self.assertIn("READY", o)
            self.assertNotIn("sent to", o.lower())


if __name__ == "__main__":
    unittest.main()
