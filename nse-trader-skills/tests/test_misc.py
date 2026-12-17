import json
import os
import unittest

from _load import load, SYN, run, workdir, core

alerts = load("trader-alerts", "alerts")
news = load("trader-news", "news")
deals = load("trader-deals", "deals")
C = core()


class TestAlerts(unittest.TestCase):
    def setUp(self):
        self.plan = {"symbol": "DEMOUP", "date": "2026-12-17", "valid_until": "2026-12-18", "stop": 606.9, "target": 696.4,
                     "exit_by": "2027-01-04", "stop_label": "s", "target_label": "t"}

    def ev(self, quotes, now, state=None, rules=None):
        st = C.market_status(C.parse_now(now))
        return alerts.evaluate(rules or alerts.rules_from_plan(self.plan), quotes, st, state if state is not None else {}, C.parse_now(now))

    def test_plan_rules(self):
        ids = [r["id"] for r in alerts.rules_from_plan(self.plan)]
        self.assertEqual(ids, ["demoup-plan-stop", "demoup-plan-target", "demoup-time-stop"])
        intraday = dict(self.plan, flat_by="15:15")
        self.assertIn("demoup-flat-by", [r["id"] for r in alerts.rules_from_plan(intraday)])

    def test_stop_and_target_ring_once(self):
        state = {}
        rang, _ = self.ev({"DEMOUP": {"price": 600}}, "2026-12-18 10:00", state)
        self.assertEqual([r["id"] for r, _ in rang], ["demoup-plan-stop"])
        state["rang"] = {"demoup-plan-stop": "x"}
        rang, _ = self.ev({"DEMOUP": {"price": 600}}, "2026-12-18 10:05", state)
        self.assertEqual(rang, [])
        rang, _ = self.ev({"DEMOUP": {"price": 700}}, "2026-12-18 10:05", state)
        self.assertEqual([r["id"] for r, _ in rang], ["demoup-plan-target"])

    def test_between_levels_nothing(self):
        self.assertEqual(self.ev({"DEMOUP": {"price": 650}}, "2026-12-18 10:00")[0], [])

    def test_expired_window_does_not_ring(self):
        self.assertEqual(self.ev({"DEMOUP": {"price": 600}}, "2027-01-20 10:00")[0], [])
        self.assertEqual(self.ev({"DEMOUP": {"price": 600}}, "2026-12-16 10:00")[0], [])   # before the plan existed

    def test_time_stop_rings_on_the_date(self):
        rang, _ = self.ev({"DEMOUP": {"price": 650}}, "2027-01-04 10:00")
        self.assertEqual([r["id"] for r, _ in rang], ["demoup-time-stop"])

    def test_opening_bell_and_pct(self):
        rules = [{"id": "bell", "type": "opening_bell"}, {"id": "m", "type": "pct_move", "symbol": "DEMOUP", "pct": 3}]
        rang, _ = self.ev({"DEMOUP": {"price": 100, "prev_close": 95}}, "2026-12-18 09:16", rules=rules)
        self.assertEqual(sorted(r["id"] for r, _ in rang), ["bell", "m"])
        rang, _ = self.ev({"DEMOUP": {"price": 100, "prev_close": 99}}, "2026-12-18 08:00", rules=rules)
        self.assertEqual(rang, [])                                   # market not open: no bell

    def test_cli_check_offline(self):
        with workdir():
            C.write_json("trader/plan.json", self.plan)
            os.makedirs("q")
            C.write_json("q/DEMOUP.json", {"price": 600.5})
            self.assertEqual(run(alerts.main, ["--offline", "q", "--now", "2026-12-18 10:00", "add", "--from-plan"])[0], 0)
            code, out = run(alerts.main, ["--offline", "q", "--now", "2026-12-18 10:00", "check"])
            self.assertEqual(code, 0)
            self.assertIn("ALERT demoup-plan-stop", out)
            code, out = run(alerts.main, ["--offline", "q", "--now", "2026-12-18 10:05", "check"])
            self.assertEqual(code, 1)

    def test_doctor_never_prints_token(self):
        os.environ["UPSTOX_ACCESS_TOKEN"] = "SUPER-SECRET-VALUE"

        class Boom(object):                                   # tests never touch the network
            def __init__(self, token):
                self.token = token

            def ltp(self, keys):
                raise C.UpstoxError("could not reach Upstox using %s" % self.token.replace(self.token, "***"))
        real = alerts.C.Upstox
        alerts.C.Upstox = Boom
        try:
            with workdir():
                code, out = run(alerts.main, ["doctor"])
            self.assertNotIn("SUPER-SECRET", out)
            self.assertIn("found in env UPSTOX_ACCESS_TOKEN", out)
            self.assertIn("FAILED", out)
        finally:
            alerts.C.Upstox = real
            del os.environ["UPSTOX_ACCESS_TOKEN"]


class TestNews(unittest.TestCase):
    def read(self, name):
        return open(os.path.join(SYN, "news", name)).read()

    def test_parse_and_tag(self):
        a = news.parse_announcements(self.read("DEMOUP.announcements.json"), "DEMOUP")
        self.assertEqual(len(a), 3)
        self.assertIn("results", news.tags_of(a[0]))
        self.assertIn("dividend", news.tags_of(a[0]))
        self.assertTrue(news.IMPORTANT.search(a[0]["title"]))
        self.assertEqual(a[0]["when"].strftime("%H:%M"), "09:40")

    def test_rss_time_converted_to_ist(self):
        r = news.parse_rss(self.read("DEMOUP.rss.xml"), "DEMOUP")
        self.assertEqual(r[0]["when"].strftime("%Y-%m-%d %H:%M"), "2026-12-17 09:40")   # 04:10 GMT + 5:30

    def test_meetings_and_garbage_input(self):
        m = news.parse_meetings(self.read("DEMOUP.meetings.json"), "DEMOUP")
        self.assertEqual(m[0]["date"], "2026-12-24")
        with self.assertRaises(news.NewsError):
            news.parse_announcements("<html>Access Denied</html>", "X")

    def test_cli_shows_each_item_once_and_writes_events(self):
        with workdir():
            args = ["--symbols", "DEMOUP", "--offline", os.path.join(SYN, "news"), "--now", "2026-12-17 11:00"]
            code, out = run(news.main, args)
            self.assertEqual(code, 0)
            self.assertIn("Outcome of Board Meeting", out)
            self.assertNotIn("Old story", out)                       # outside the 72 hour window
            self.assertIn("EVENT 2026-12-24", out)
            self.assertEqual(C.read_json("trader/state/events.json")["by_symbol"]["DEMOUP"][0]["date"], "2026-12-24")
            code, out = run(news.main, args)
            self.assertNotIn("Outcome of Board Meeting", out)        # not repeated
            self.assertIn("EVENT 2026-12-24", out)


class TestDeals(unittest.TestCase):
    def test_parse_and_flow(self):
        txt = open(os.path.join(SYN, "deals", "bulk.csv")).read()
        rows = deals.parse_deals(txt, "bulk")
        self.assertEqual(rows[0]["qty"], 2500000)
        self.assertEqual(rows[0]["value_cr"], round(2500000 * 640.5 / 1e7, 2))
        self.assertEqual(rows[1]["side"], "SELL")
        with workdir():
            args = ["latest", "--offline", os.path.join(SYN, "deals"), "--min-cr", "5"]
            code, out = run(deals.main, args)
            self.assertEqual(code, 0)
            self.assertIn("DEMOUP", out)
            self.assertNotIn("DEMOFLAT", out)                        # under 5 crore
            code, out = run(deals.main, args)
            self.assertEqual(code, 1)                                # already shown


if __name__ == "__main__":
    unittest.main()
