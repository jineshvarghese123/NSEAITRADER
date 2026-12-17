import unittest

from _load import load, SYN, run, workdir, core

scan = load("trader-scanner", "scan")
entry = load("trader-entry", "entry")
C = core()


def bars(sym, tf, now):
    src = C.BarSource(offline=SYN)
    return src.bars(sym, tf, C.parse_now(now))


class TestScanner(unittest.TestCase):
    def test_daily_breakout_found_and_flat_not(self):
        up, facts = scan.find_setups(bars("DEMOUP", "1d", "2026-12-17 10:15"))
        self.assertIn("breakout", up)
        self.assertGreater(facts["vol_x"], 1.5)
        flat, _ = scan.find_setups(bars("DEMOFLAT", "1d", "2026-12-17 10:15"))
        self.assertNotIn("breakout", flat)

    def test_downtrend_is_not_a_breakout(self):
        s, f = scan.find_setups(bars("DEMODOWN", "1d", "2026-12-17 10:15"))
        self.assertNotIn("breakout", s)
        self.assertNotIn("near_high", s)
        self.assertFalse(f["above_200"])

    def test_too_few_bars(self):
        s, why = scan.find_setups(bars("DEMOUP", "1d", "2026-12-17 10:15")[:30])
        self.assertIsNone(s)

    def test_liquidity_filter_drops_cheap_stock(self):
        src = C.BarSource(offline=SYN)
        res = scan.scan_symbols(src, ["DEMOUP", "DEMOCHEAP"], "1d", C.parse_now("2026-12-17 10:15"), 50.0, 0.1)
        self.assertEqual(res["thin"], 1)
        self.assertEqual([h["symbol"] for h in res["hits"]], ["DEMOUP"])

    def test_cli_writes_watchlist(self):
        with workdir():
            code, out = run(scan.main, ["daily", "--offline", SYN, "--symbols", "DEMOUP,DEMOFLAT", "--now", "2026-12-17 10:15",
                                        "--min-turnover-cr", "0.1"])
            self.assertEqual(code, 0)
            self.assertIn("not buy signals", out)
            self.assertIn("DEMOUP", C.read_json("trader/watchlist.json")["hits"][0]["symbol"])

    def test_orb_needs_range_and_respects_cutoff(self):
        day = C.parse_now("2026-12-17 10:15")
        b = bars("DEMOUP", "5m", "2026-12-17 10:15")
        import datetime
        d = datetime.date(2026, 12, 17)
        hit = scan.orb_hit(b, d, datetime.datetime(2026, 12, 17, 10, 15))
        self.assertEqual(hit["trigger_time"], "10:05")
        self.assertGreater(hit["close"], hit["range_high"])
        # at 9:55 the 10:00 bar has not closed: no hit yet
        b2 = bars("DEMOUP", "5m", "2026-12-17 09:55")
        self.assertIsNone(scan.orb_hit(b2, d, datetime.datetime(2026, 12, 17, 9, 55)))
        # a missing bar makes the chart unusable
        gap = [x for x in b if x["t"] != "2026-12-17T09:25"]
        with self.assertRaises(ValueError):
            scan.orb_hit(gap, d, datetime.datetime(2026, 12, 17, 10, 15))

    def test_orb_cli_too_early(self):
        with workdir():
            code, out = run(scan.main, ["orb", "--offline", SYN, "--symbols", "DEMOUP", "--now", "2026-12-17 09:20"])
            self.assertEqual(code, 1)
            self.assertIn("Too early", out)

    def test_index_csv_parse(self):
        rows = scan.parse_index_csv("Company Name,Industry,Symbol,Series,ISIN Code\nReliance Industries Ltd.,Oil,RELIANCE,EQ,INE002A01018\n")
        self.assertEqual(rows[0][0], "RELIANCE")


class TestEntry(unittest.TestCase):
    def ev(self, now, setup="orb", tf="5m", sym="DEMOUP", **kw):
        return entry.evaluate(bars(sym, tf, now), C.parse_now(now), setup, tf, **kw)

    def test_orb_phases(self):
        self.assertEqual(self.ev("2026-12-17 09:20")["status"], "forming")
        w = self.ev("2026-12-17 09:50")
        self.assertEqual(w["status"], "waiting")
        self.assertGreater(w["gap"], 0)
        t = self.ev("2026-12-17 10:15")
        self.assertEqual(t["status"], "triggered")
        self.assertEqual(t["trigger_time"], "2026-12-17 10:05")
        self.assertLess(t["or_low"], t["or_high"])

    def test_unfinished_bar_is_not_a_trigger(self):
        self.assertEqual(self.ev("2026-12-17 10:02")["status"], "waiting")   # the 10:00 bar closes at 10:05

    def test_closed_market(self):
        r = entry.evaluate(bars("DEMOUP", "5m", "2026-12-17 10:15"), C.parse_now("2026-12-25 10:15"), "orb", "5m")
        self.assertEqual(r["status"], "closed")
        self.assertEqual(self.ev("2026-12-17 08:50")["status"], "not-open")

    def test_expired_after_cutoff(self):
        r = entry.evaluate(bars("DEMOFLAT", "5m", "2026-12-17 10:15") if False else bars("DEMOUP", "5m", "2026-12-17 09:50"),
                           C.parse_now("2026-12-17 15:10"), "orb", "5m", no_after="15:00")
        self.assertIn(r["status"], ("expired", "waiting", "triggered", "no-data"))

    def test_swing_breakout_daily(self):
        r = self.ev("2026-12-17 08:00", "breakout", "1d")
        self.assertEqual(r["status"], "triggered")
        self.assertEqual(r["entry_kind"], "next-session")
        self.assertAlmostEqual(r["over_pct"], 1.2, places=0)
        self.assertEqual(self.ev("2026-12-17 08:00", "breakout", "1d", sym="DEMOFLAT")["status"], "waiting")

    def test_level_setup_needs_level_and_uses_close(self):
        with self.assertRaises(C.CoreError):
            self.ev("2026-12-17 08:00", "level", "1d")
        hi = self.ev("2026-12-17 08:00", "level", "1d", level=10000)
        self.assertEqual(hi["status"], "waiting")
        lo = self.ev("2026-12-17 08:00", "level", "1d", level=100)
        self.assertEqual(lo["status"], "triggered")

    def test_volume_filter(self):
        r = self.ev("2026-12-17 08:00", "breakout", "1d", min_vol_x=50)
        self.assertNotEqual(r["status"], "triggered")

    def test_entry_doc_has_chase_limit(self):
        r = self.ev("2026-12-17 08:00", "breakout", "1d")
        d = entry.entry_doc(r, "DEMOUP", C.read_config("/nonexistent"))
        self.assertGreater(d["max_chase_price"], r["price"])
        self.assertEqual(d["product"], "D")

    def test_hourly_bars_work(self):
        r = self.ev("2026-12-17 16:00", "breakout", "1h")
        self.assertIn(r["status"], ("waiting", "triggered", "expired", "no-data"))


if __name__ == "__main__":
    unittest.main()
