import datetime
import unittest

from _load import core, SYN
import os

C = core()


class TestCore(unittest.TestCase):
    def test_inr_indian_grouping(self):
        self.assertEqual(C.inr(1234567.5), "\u20b912,34,567.50")
        self.assertEqual(C.inr(999), "\u20b9999.00")
        self.assertEqual(C.inr(100000, 0), "\u20b91,00,000")
        self.assertEqual(C.inr(-950), "-\u20b9950.00")
        self.assertEqual(C.inr(None), "n/a")

    def test_tick_rounding(self):
        self.assertEqual(C.round_tick(358.32, 0.05, "down"), 358.30)
        self.assertEqual(C.round_tick(358.32, 0.05, "up"), 358.35)
        self.assertEqual(C.round_tick(358.325, 0.05, "nearest"), 358.35)
        self.assertEqual(C.round_tick(100.0, 0.05, "down"), 100.0)

    def test_ist_clock_and_session(self):
        now = C.parse_now("2026-12-17 10:15")           # a Thursday
        self.assertEqual(C.to_ist(now).strftime("%H:%M"), "10:15")
        self.assertEqual(now.strftime("%H:%M"), "04:45")  # IST = UTC + 5:30
        st = C.market_status(now)
        self.assertEqual(st["state"], "open")
        self.assertEqual(C.market_status(C.parse_now("2026-12-17 09:05"))["state"], "pre-open")
        self.assertEqual(C.market_status(C.parse_now("2026-12-17 15:30"))["state"], "closed")
        self.assertEqual(C.market_status(C.parse_now("2026-12-19 11:00"))["state"], "weekend")
        self.assertEqual(C.market_status(C.parse_now("2026-12-25 11:00"))["state"], "holiday")
        self.assertEqual(C.session(datetime.date(2026, 12, 17)), (datetime.time(9, 15), datetime.time(15, 30)))

    def test_holiday_list_is_flagged_unverified(self):
        self.assertIn("UNVERIFIED", C.calendar_note(datetime.date(2026, 12, 17)))
        self.assertIn("not in this pack", C.calendar_note(datetime.date(2030, 1, 7)))

    def test_trading_days(self):
        d = datetime.date(2026, 12, 24)                  # Thursday; 25th is a holiday
        self.assertEqual(C.next_trading_day(d), datetime.date(2026, 12, 28))
        self.assertEqual(C.add_trading_days(datetime.date(2026, 12, 17), 3), datetime.date(2026, 12, 22))

    def test_parse_candles_upstox_shape_newest_first(self):
        doc = {"status": "success", "data": {"candles": [
            ["2026-12-17T09:20:00+05:30", 11, 12, 10, 11.5, 100, 0],
            ["2026-12-17T09:15:00+05:30", 10, 11, 9, 10.5, 90, 0]]}}
        bars = C.parse_candles(doc)
        self.assertEqual([b["t"] for b in bars], ["2026-12-17T09:15", "2026-12-17T09:20"])
        self.assertEqual(bars[0]["c"], 10.5)

    def test_parse_candles_drops_bad_rows_and_errors(self):
        bars = C.parse_candles({"data": {"candles": [["2026-12-17T09:15:00+05:30", 1, 2, 0.5, None, 1, 0]]}})
        self.assertEqual(bars, [])
        with self.assertRaises(C.CoreError):
            C.parse_candles({"status": "error", "errors": [{"message": "bad"}]})

    def test_only_completed_bars(self):
        bars = [{"t": "2026-12-17T10:00", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1},
                {"t": "2026-12-17T10:05", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}]
        got = C.complete_only(bars, "5m", C.parse_now("2026-12-17 10:07"))
        self.assertEqual([b["t"] for b in got], ["2026-12-17T10:00"])
        day = [{"t": "2026-12-17T00:00", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}]
        self.assertEqual(C.complete_only(day, "1d", C.parse_now("2026-12-17 15:00")), [])
        self.assertEqual(len(C.complete_only(day, "1d", C.parse_now("2026-12-17 15:31"))), 1)
        # the 15:15 hourly bar ends at the 15:30 close, not 16:15
        h = [{"t": "2026-12-17T15:15", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}]
        self.assertEqual(len(C.complete_only(h, "1h", C.parse_now("2026-12-17 15:31"))), 1)

    def test_indicators(self):
        self.assertAlmostEqual(C.sma([1, 2, 3, 4], 2), 3.5)
        self.assertEqual(C.rsi(list(range(1, 40))), 100.0)
        self.assertLess(C.rsi(list(range(40, 1, -1))), 1)

    def test_token_never_in_status(self):
        os.environ["UPSTOX_ACCESS_TOKEN"] = "SECRET-TOKEN-VALUE"
        try:
            st = C.token_status()
            self.assertTrue(st["present"])
            self.assertNotIn("SECRET", str(st))
        finally:
            del os.environ["UPSTOX_ACCESS_TOKEN"]

    def test_client_redacts_token_and_is_get_only(self):
        c = C.Upstox("SECRET-TOKEN-VALUE")
        self.assertNotIn("SECRET", c._redact("failed with SECRET-TOKEN-VALUE inside"))
        self.assertFalse(any(hasattr(c, n) for n in ("post", "place_order", "put", "delete")))


if __name__ == "__main__":
    unittest.main()
