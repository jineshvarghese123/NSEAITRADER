"""Structure and safety guards: these fail the build if a write path, a secret or a US leftover appears."""
import glob
import json
import os
import re
import unittest

from _load import ROOT

SKILLS = sorted(d for d in glob.glob(os.path.join(ROOT, "trader-*")) if os.path.isdir(d))
CODE = [f for d in SKILLS for f in glob.glob(os.path.join(d, "*.py"))] + [os.path.join(ROOT, "core", "nsecore.py")]


def text(p):
    return open(p, encoding="utf-8").read()


class TestRepo(unittest.TestCase):
    def test_ten_skills_each_with_skill_md(self):
        names = [os.path.basename(d) for d in SKILLS]
        self.assertEqual(names, sorted(["trader-alerts", "trader-broker", "trader-budget", "trader-deals", "trader-entry", "trader-exit",
                                        "trader-news", "trader-risk", "trader-scanner", "trader-timemachine"]))
        for d in SKILLS:
            t = text(os.path.join(d, "SKILL.md"))
            m = re.match(r"---\nname: (\S+)\ndescription: >-\n((?:  .*\n)+)(?:argument-hint: .*\n)?---\n", t)
            self.assertTrue(m, d)
            self.assertEqual(m.group(1), os.path.basename(d))

    def test_core_copies_in_sync(self):
        for f in ("nsecore.py", "nse_holidays.json"):
            ref = text(os.path.join(ROOT, "core", f))
            for d in SKILLS:
                self.assertEqual(text(os.path.join(d, f)), ref, "%s/%s drifted: run tools/sync_core.py" % (os.path.basename(d), f))

    def test_no_code_path_can_write_to_a_broker(self):
        bad = [r"""method\s*=\s*["'](POST|PUT|DELETE|PATCH)""", r"""["'](POST|PUT|DELETE|PATCH)["']""", r"urlopen\([^)]*data\s*=",
               r"Request\([^)]*data\s*=", r"/order/(place|modify|cancel)", r"place_order", r"place_stock_order", r"requests\.(post|put|delete)",
               r"\bhttp\.client\b", r"\bsocket\b", r"subprocess", r"os\.system"]
        for f in CODE:
            t = text(f)
            for rx in bad:
                self.assertIsNone(re.search(rx, t), "%s matches %s" % (os.path.relpath(f, ROOT), rx))

    def test_only_get_requests(self):
        for f in CODE:
            for m in re.finditer(r"method\s*=\s*([\"'A-Za-z_]+)", text(f)):
                self.assertEqual(m.group(1).strip("\"'"), "GET", f)

    def test_no_secrets_committed(self):
        rx = re.compile(r"eyJ[A-Za-z0-9_\-]{20,}|Bearer [A-Za-z0-9._\-]{25,}")
        for dp, dn, fn in os.walk(ROOT):
            dn[:] = [d for d in dn if d not in (".git", "_upstream", "__pycache__")]
            for n in fn:
                p = os.path.join(dp, n)
                if n.endswith((".py", ".md", ".json", ".txt")):
                    self.assertIsNone(rx.search(text(p)), p)
        sec = json.load(open(os.path.join(ROOT, "trader.example", "secrets.example.json")))
        self.assertTrue(sec["upstox_access_token"].startswith("PASTE"))
        self.assertIn("trader/", text(os.path.join(ROOT, ".gitignore")))

    def test_every_skill_says_never_ask_for_keys_and_paper_only(self):
        for d in SKILLS:
            t = text(os.path.join(d, "SKILL.md"))
            self.assertIn("Never ask the user for an API key", t, d)
            self.assertIn("trader/secrets.json", t, d)
            self.assertIn("No code in this pack can place an order", t, d)

    def test_no_us_market_leftovers(self):
        rx = re.compile(r"Alpaca|ALPACA|NYSE|nasdaqtrader|finance\.yahoo|query[12]\.finance|EDGAR|New York|America/New_York|place_stock_order|IBKR", re.I)
        et = re.compile(r"\bET\b(?!\.)")
        for f in CODE + [os.path.join(d, "SKILL.md") for d in SKILLS]:
            m = rx.search(text(f))
            self.assertIsNone(m, "%s: %s" % (os.path.relpath(f, ROOT), m and m.group(0)))
            self.assertIsNone(et.search(text(f)), "%s mentions ET" % os.path.relpath(f, ROOT))

    def test_configs_are_valid_json_and_paper_default(self):
        cfg = json.load(open(os.path.join(ROOT, "trader.example", "config.example.json")))
        self.assertTrue(cfg["paper"])
        self.assertFalse(cfg["allow_intraday"] or cfg["allow_margin"] or cfg["allow_short"] or cfg["allow_fno"])
        self.assertTrue(cfg["require_stop"])
        json.load(open(os.path.join(ROOT, "core", "nse_holidays.json")))
        json.load(open(os.path.join(ROOT, ".claude-plugin", "plugin.json")))

    def test_holiday_file_is_honest(self):
        cal = json.load(open(os.path.join(ROOT, "core", "nse_holidays.json")))
        self.assertFalse(cal["verified"])


if __name__ == "__main__":
    unittest.main()
