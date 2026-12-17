#!/usr/bin/env python3
"""trader-news: what is new on the stocks you watch: NSE corporate announcements, board-meeting (results) dates,
headlines, and how far the price is from yesterday's close. Read-only; shows each item once.

  news.py                              watchlist + plan + portfolio
  news.py --symbols RELIANCE,TCS --hours 72
  news.py --all | --json | --no-announcements | --offline DIR

Sources (all public, unofficial, can change or block automated clients; the tool says so when they fail):
  NSE corporate announcements and board meetings  nseindia.com/api/... (needs a browser-like session cookie)
  Google News RSS (India edition)                 news.google.com/rss/search
Writes trader/state/events.json (upcoming results / board-meeting dates) that trader-risk reads."""
import argparse
import datetime
import hashlib
import http.cookiejar
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as XML
from email.utils import parsedate_to_datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nsecore as C  # noqa: E402

NSE_HOME = "https://www.nseindia.com/"
ANN_URL = "https://www.nseindia.com/api/corporate-announcements?index=equities&symbol=%s"
BM_URL = "https://www.nseindia.com/api/corporate-board-meetings?index=equities&symbol=%s"
RSS_URL = "https://news.google.com/rss/search?q=%s&hl=en-IN&gl=IN&ceid=IN:en"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
KEEP_DAYS = 30
MOVE_PCT = 3.0

TAGS = [
    ("results", r"financial results|outcome of board meeting|quarterly results|earnings|audited|unaudited"),
    ("dividend", r"dividend|record date"),
    ("corporate-action", r"bonus|stock split|sub-division|buyback|buy-back|rights issue"),
    ("deal", r"acquisition|acquire|merger|amalgamation|demerger|scheme of arrangement|takeover|open offer|stake"),
    ("capital", r"preferential|qip|fund ?raising|ncd|debenture|warrants|allotment"),
    ("insider", r"insider trading|sast|substantial acquisition|disposal of shares|pledge"),
    ("rating", r"credit rating|rating"),
    ("regulatory", r"sebi|show cause|penalty|adjudication|stock exchange.*(notice|clarification)|surveillance|asm|gsm"),
    ("legal", r"litigation|court|tribunal|nclt|arbitration|income tax|gst (notice|demand)"),
    ("people", r"cessation|appointment|resignation|key managerial|director|ceo|cfo|auditor"),
    ("risk", r"default|fraud|fire|disruption|insolvency|resolution plan|delay|suspension|cyber"),
    ("orders", r"order(s)? (received|win)|bagging|awarded|contract"),
    ("analyst", r"analyst|investor meet|conference call|concall|presentation"),
]
IMPORTANT = re.compile(r"outcome of board meeting|financial results|resignation of (the )?(auditor|cfo|ceo|statutory)|default|fraud|"
                       r"sebi|show cause|takeover|open offer|insolvency|suspension|fire|cyber|delisting", re.I)


class NewsError(C.CoreError):
    pass


class Fetcher(object):
    """GET-only, polite, with a browser-like cookie session for nseindia.com."""

    def __init__(self, pause=0.8, offline=None):
        self.pause, self.offline, self.last = pause, offline, 0.0
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.warm = False

    def get(self, url, nse=False):
        wait = self.pause - (time.time() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.time()
        hdr = {"User-Agent": UA, "Accept": "application/json, text/plain, */*", "Accept-Language": "en-IN,en;q=0.9"}
        if nse:
            hdr["Referer"] = NSE_HOME
            if not self.warm:
                self.op.open(urllib.request.Request(NSE_HOME, headers=hdr), timeout=20).read()
                self.warm = True
        req = urllib.request.Request(url, headers=hdr, method="GET")
        try:
            with self.op.open(req, timeout=25) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:
            raise NewsError("%s: %s" % (urllib.parse.urlsplit(url).netloc, e))

    def offline_text(self, name):
        p = os.path.join(self.offline, name)
        if not os.path.exists(p):
            raise NewsError("no offline file %s" % name)
        return open(p, encoding="utf-8").read()


def parse_when(text):
    """NSE/RSS time -> naive IST datetime, or None."""
    s = str(text or "").strip()
    for fmt in ("%d-%b-%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d-%b-%Y", "%Y-%m-%dT%H:%M:%S", "%d-%m-%Y %H:%M:%S"):
        try:
            return datetime.datetime.strptime(s[:19] if "%S" in fmt else s[:11], fmt)
        except ValueError:
            pass
    try:
        dt = parsedate_to_datetime(s)
        if dt.tzinfo:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None) + C.IST
        return dt
    except (TypeError, ValueError):
        return None


def parse_announcements(text, symbol):
    try:
        doc = json.loads(text)
    except ValueError:
        raise NewsError("NSE announcements for %s did not come back as JSON (blocked or changed)" % symbol)
    rows = doc if isinstance(doc, list) else doc.get("data", [])
    out = []
    for r in rows:
        when = parse_when(r.get("an_dt") or r.get("sort_date") or r.get("dt"))
        desc = (r.get("desc") or "").strip()
        body = (r.get("attchmntText") or "").strip()
        if when and desc:
            out.append({"source": "NSE announcement", "symbol": symbol, "when": when, "title": desc, "text": body,
                        "link": r.get("attchmntFile") or "", "kind": "announcement"})
    return out


def parse_meetings(text, symbol):
    try:
        doc = json.loads(text)
    except ValueError:
        raise NewsError("NSE board meetings for %s did not come back as JSON" % symbol)
    rows = doc if isinstance(doc, list) else doc.get("data", [])
    out = []
    for r in rows:
        when = parse_when(r.get("bm_date"))
        if when:
            out.append({"date": when.date().isoformat(), "purpose": (r.get("bm_purpose") or "").strip(),
                        "detail": (r.get("bm_desc") or "").strip()})
    return out


def parse_rss(text, symbol):
    try:
        root = XML.fromstring(text)
    except XML.ParseError:
        raise NewsError("the headline feed for %s was not valid XML" % symbol)
    out = []
    for it in root.iter("item"):
        when = parse_when((it.findtext("pubDate") or ""))
        title = (it.findtext("title") or "").strip()
        if when and title:
            src = it.findtext("source") or ""
            out.append({"source": "News" + (": " + src if src else ""), "symbol": symbol, "when": when, "title": title,
                        "text": "", "link": (it.findtext("link") or "").strip(), "kind": "headline"})
    return out


def tags_of(item):
    blob = (item["title"] + " " + item.get("text", "")).lower()
    return [t for t, rx in TAGS if re.search(rx, blob)]


def fp(item):
    return hashlib.sha1(("%s|%s|%s" % (item["symbol"], item["when"], item["title"][:80])).encode()).hexdigest()[:14]


def collect(f, symbols, names, a, errors):
    items, meetings = [], {}
    for s in symbols:
        steps = []
        if not a.no_announcements:
            steps.append(("ann", lambda s=s: parse_announcements(f.offline_text(s + ".announcements.json") if f.offline else f.get(ANN_URL % s, nse=True), s)))
            steps.append(("bm", lambda s=s: parse_meetings(f.offline_text(s + ".meetings.json") if f.offline else f.get(BM_URL % s, nse=True), s)))
        if not a.no_headlines:
            q = urllib.parse.quote_plus('%s NSE stock' % (names.get(s) or s))
            steps.append(("rss", lambda s=s, q=q: parse_rss(f.offline_text(s + ".rss.xml") if f.offline else f.get(RSS_URL % q), s)))
        for kind, fn in steps:
            try:
                got = fn()
            except NewsError as e:
                errors.append(str(e))
                continue
            if kind == "bm":
                meetings[s] = got
            else:
                items.extend(got)
    return items, meetings


def moves(src, symbols, now, errors, offline=None):
    out = {}
    for s in symbols:
        try:
            if offline:
                doc = C.read_json(os.path.join(offline, s + ".quote.json"), None)
                if doc:
                    out[s] = (doc["price"], doc["prev_close"])
                continue
            bars = src.bars(s, "1d", now, days=10)
            if not bars:
                continue
            ltp = src.client.ltp([src.key_of(s)])
            px = next(iter(ltp.values()), None)
            if px:
                out[s] = (px, bars[-1]["c"])
        except C.CoreError as e:
            errors.append("price for %s: %s" % (s, str(e)[:80]))
    return out


def watch_list(a):
    syms = []
    if a.symbols:
        syms = [s.strip().upper() for s in a.symbols.split(",") if s.strip()]
    for path, key in ((a.watchlist, "hits"), (a.plan, None), (a.portfolio, "positions")):
        doc = C.read_json(path, None)
        if not doc:
            continue
        if key is None:
            syms.append(doc.get("symbol", ""))
        else:
            syms += [x.get("symbol", "") for x in doc.get(key, [])]
        if a.symbols:
            break
    out = []
    for s in syms:
        if s and s.upper() not in out:
            out.append(s.upper())
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--symbols")
    p.add_argument("--watchlist", default="trader/watchlist.json")
    p.add_argument("--plan", default="trader/plan.json")
    p.add_argument("--portfolio", default="trader/portfolio.json")
    p.add_argument("--hours", type=int, default=72)
    p.add_argument("--move-pct", type=float, default=MOVE_PCT)
    p.add_argument("--all", action="store_true", help="also show items already shown")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--json", action="store_true")
    p.add_argument("--no-announcements", action="store_true")
    p.add_argument("--no-headlines", action="store_true")
    p.add_argument("--no-prices", action="store_true")
    p.add_argument("--offline")
    p.add_argument("--instruments")
    p.add_argument("--state", default="trader/state/news.json")
    p.add_argument("--events", default="trader/state/events.json")
    p.add_argument("--now")
    a = p.parse_args(argv)
    now = C.parse_now(a.now)
    ist = C.to_ist(now)
    syms = watch_list(a)
    if not syms:
        print("Nothing to watch: pass --symbols, or run /trader-scanner or /trader-exit first.")
        return 1
    inst = {}
    try:
        src = C.make_source(offline="-" if a.offline or a.no_prices else None, instruments=a.instruments)
        inst = src.instruments
    except C.CoreError:
        src = None
    names = {s: (inst.get(s) or {}).get("name") for s in syms}
    errors = []
    f = Fetcher(offline=a.offline)
    items, meetings = collect(f, syms, names, a, errors)
    mv = {} if a.no_prices else moves(src, syms, now, errors, a.offline) if (a.offline or (src and src.client)) else {}
    state = C.read_json(a.state, None) or {"seen": {}}
    cut = ist - datetime.timedelta(hours=a.hours)
    fresh = []
    for it in sorted((i for i in items if i["when"] >= cut), key=lambda x: x["when"], reverse=True):
        key = fp(it)
        if a.all or key not in state["seen"]:
            it["tags"] = tags_of(it)
            it["important"] = bool(IMPORTANT.search(it["title"] + " " + it.get("text", "")))
            it["fp"] = key
            fresh.append(it)
    # upcoming events for trader-risk
    ev = {"as_of": C.iso_utc(now), "by_symbol": {}}
    for s, ms in meetings.items():
        up = [m for m in ms if m["date"] >= ist.date().isoformat()]
        if up:
            ev["by_symbol"][s] = sorted(up, key=lambda m: m["date"])
    if meetings and not a.dry_run:
        old = C.read_json(a.events, None) or {"by_symbol": {}}
        merged = dict(old.get("by_symbol", {}))
        for s in meetings:
            merged.pop(s, None)
        merged.update(ev["by_symbol"])
        C.write_json(a.events, {"as_of": ev["as_of"], "by_symbol": merged})
    if a.json:
        print(json.dumps({"items": [dict(i, when=str(i["when"])) for i in fresh], "events": ev["by_symbol"],
                          "moves": {k: list(v) for k, v in mv.items()}, "errors": errors}, indent=2))
    else:
        print("News check %s IST for %s (last %d hours)." % (ist.strftime("%Y-%m-%d %H:%M"), ", ".join(syms), a.hours))
        for s in syms:
            lines = []
            if s in mv:
                px, pc = mv[s]
                chg = (px / pc - 1) * 100
                lines.append("  price %s, %+.2f%% vs yesterday's close %s%s" % (C.inr(px), chg, C.inr(pc), "   MOVING" if abs(chg) >= a.move_pct else ""))
            for m in ev["by_symbol"].get(s, [])[:2]:
                lines.append("  EVENT %s: board meeting - %s%s" % (m["date"], m["purpose"] or "purpose not stated", " (results are likely: an overnight gap can jump past any stop)" if re.search("result", m["purpose"], re.I) else ""))
            mine = [i for i in fresh if i["symbol"] == s]
            for i in mine:
                lines.append("  %s%s  [%s]  %s%s" % ("! " if i["important"] else "  ", i["when"].strftime("%d %b %H:%M"), ", ".join(i["tags"]) or "-",
                                                    i["title"][:140], ("\n        " + i["link"]) if i["link"] else ""))
            print("\n%s" % s if lines else "\n%s: nothing new" % s)
            for l in lines:
                print(l)
        if errors:
            print("\nCould not read (unofficial sources can block or change): " + "; ".join(sorted(set(errors))[:4]))
        print("\nHeadlines and announcements are leads, not facts: open the filing before you act. This is not a recommendation.")
    if not a.dry_run:
        for i in fresh:
            state["seen"][i["fp"]] = C.iso_utc(now)
        state["seen"] = {k: v for k, v in state["seen"].items() if (C.parse_utc(v) or now) > now - datetime.timedelta(days=KEEP_DAYS)}
        C.write_json(a.state, state)
    return 0 if fresh or ev["by_symbol"] else 1


if __name__ == "__main__":
    sys.exit(main())
