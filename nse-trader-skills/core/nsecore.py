"""nsecore: shared plumbing for the NSE swing/day trader skills (standard library only).

Every skill folder carries an identical copy of this file (tools/sync_core.py keeps them in
step, and a test fails if they drift), so each skill can be copied on its own.

What lives here: IST time and the NSE calendar, the Upstox READ-ONLY client (GET requests only,
there is no order code anywhere in this pack), candle parsing, indicators, tick rounding,
INR formatting, JSON helpers and the local secrets loader.
"""
import datetime
import gzip
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

IST = datetime.timedelta(hours=5, minutes=30)   # India has no daylight saving time
OPEN = datetime.time(9, 15)
CLOSE = datetime.time(15, 30)
PRE_OPEN = datetime.time(9, 0)
EPOCH = datetime.datetime(1970, 1, 1)
HERE = os.path.dirname(os.path.abspath(__file__))
HHMM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")

# ---- Upstox endpoints. All of them live here so a docs change is a one-line fix. ----------
# Written from Upstox's public docs as remembered; this sandbox could not reach upstox.com to
# re-check them. Run `python3 trader-alerts/alerts.py doctor` on your machine to test them.
UPSTOX_BASE = "https://api.upstox.com"
HIST_PATH = "/v3/historical-candle/{key}/{unit}/{interval}/{to}/{frm}"
INTRA_PATH = "/v3/historical-candle/intraday/{key}/{unit}/{interval}"
LTP_PATH = "/v2/market-quote/ltp"
INSTRUMENTS_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
TF = {"1m": ("minutes", 1, 1), "5m": ("minutes", 5, 5), "15m": ("minutes", 15, 15),
      "30m": ("minutes", 30, 30), "1h": ("hours", 1, 60), "1d": ("days", 1, 375)}
CHUNK_DAYS = {"1m": 28, "5m": 28, "15m": 28, "30m": 85, "1h": 85, "1d": 3000}   # per request

DISCLAIMER = ("Education and tooling, not investment advice. Not a SEBI-registered adviser. "
              "Most retail traders lose money.")

DEFAULTS = {
    "budget": 200000, "cash_buffer_pct": 10, "max_position_pct": 30, "max_order_inr": 60000,
    "min_order_inr": 1000, "max_loss_per_trade_inr": 2000, "max_daily_loss_inr": 5000,
    "max_trades_per_day": 3, "max_orders_per_day": 10, "max_open_positions": 5,
    "max_open_risk_inr": 8000, "min_reward_risk": 1.5, "require_stop": True,
    "product": "D", "hold_days": 10, "allow_intraday": False,
    "no_entries_before": "09:30", "no_entries_after": "15:00", "flat_by": "15:15",
    "tick_size": 0.05, "stop_limit_buffer_pct": 0.5, "est_cost_pct_per_side": 0.15,
    "results_block_days": None, "blocked": [], "paper": True, "allow_margin": False,
    "allow_short": False, "allow_fno": False, "broker": "upstox",
}


class CoreError(Exception):
    pass


# ---------------------------------------------------------------- time (IST)
def utc_now():
    return datetime.datetime.utcnow()


def to_ist(utc):
    return utc + IST


def ist_to_utc(local):
    return local - IST


def parse_now(text):
    """'2026-12-17 10:15' (IST) -> naive UTC; None -> the real clock."""
    if not text:
        return utc_now()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return ist_to_utc(datetime.datetime.strptime(text.strip(), fmt))
        except ValueError:
            pass
    raise CoreError("could not read the time %r; use IST like \"2026-12-17 10:15\"" % text)


def parse_hhmm(text, what="a time"):
    m = HHMM.match(str(text or "").strip())
    if not m:
        raise CoreError("%s must look like 09:30 (IST), got %r" % (what, text))
    return datetime.time(int(m.group(1)), int(m.group(2)))


def hm(t):
    return "%02d:%02d" % (t.hour, t.minute)


def ampm(t):
    h = t.hour % 12 or 12
    return "%d:%02d %s" % (h, t.minute, "AM" if t.hour < 12 else "PM")


def iso_utc(utc):
    return utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc(text):
    try:
        return datetime.datetime.strptime(str(text).replace("Z", "")[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return None


# ---------------------------------------------------------------- calendar
_CAL = {}


def calendar():
    if not _CAL:
        try:
            with open(os.path.join(HERE, "nse_holidays.json")) as f:
                _CAL.update(json.load(f))
        except (OSError, ValueError):
            _CAL.update({"verified": False, "years": [], "dates": {}, "special_sessions": {}})
    return _CAL


def calendar_note(day):
    cal = calendar()
    if day.year not in (cal.get("years") or []):
        return "the NSE holiday list for %d is not in this pack: weekdays are treated as trading days" % day.year
    if not cal.get("verified"):
        return ("the NSE holiday list is UNVERIFIED (only rule-based holidays are loaded): check "
                "nseindia.com and complete core/nse_holidays.json")
    return None


def holiday_name(d):
    return (calendar().get("dates") or {}).get(d.isoformat())


def trading_day(d):
    if d.weekday() >= 5 and d.isoformat() not in (calendar().get("special_sessions") or {}):
        return False
    return holiday_name(d) is None


def session(d):
    """(open, close) as datetime.time for a trading day, else None."""
    sp = (calendar().get("special_sessions") or {}).get(d.isoformat())
    if sp:
        return parse_hhmm(sp[0]), parse_hhmm(sp[1])
    return (OPEN, CLOSE) if trading_day(d) else None


def next_trading_day(d, n=1):
    step = 1 if n >= 0 else -1
    left = abs(n)
    while left:
        d += datetime.timedelta(days=step)
        if trading_day(d):
            left -= 1
    return d


def add_trading_days(d, n):
    return next_trading_day(d, n)


def last_trading_day_on_or_before(d):
    while not trading_day(d):
        d -= datetime.timedelta(days=1)
    return d


def market_status(now_utc):
    """dict: state in open|pre-open|closed|holiday|weekend, plus the next open (IST datetime)."""
    t = to_ist(now_utc)
    d = t.date()
    ses = session(d)
    state = None
    if ses is None:
        state = "weekend" if d.weekday() >= 5 else "holiday"
    elif t.time() < PRE_OPEN:
        state = "closed"
    elif t.time() < ses[0]:
        state = "pre-open"
    elif t.time() < ses[1]:
        state = "open"
    else:
        state = "closed"
    nxt = None
    probe = d
    for _ in range(20):
        s = session(probe)
        if s and datetime.datetime.combine(probe, s[0]) > t:
            nxt = datetime.datetime.combine(probe, s[0])
            break
        probe += datetime.timedelta(days=1)
    return {"state": state, "ist": t, "session": ses, "next_open": nxt,
            "holiday": holiday_name(d), "note": calendar_note(d)}


def last_closed_session_day(now_utc):
    """The latest trading day whose session has finished at now."""
    t = to_ist(now_utc)
    d = t.date()
    ses = session(d)
    if ses and t.time() >= ses[1]:
        return d
    return last_trading_day_on_or_before(d - datetime.timedelta(days=1))


# ---------------------------------------------------------------- numbers, money
def fnum(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) != float("inf") else None


def round_tick(x, tick=0.05, mode="nearest"):
    """Round a price to the exchange tick. mode: down | up | nearest."""
    from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING, ROUND_HALF_UP
    t = Decimal(str(tick))
    q = Decimal(str(x)) / t
    rule = {"down": ROUND_FLOOR, "up": ROUND_CEILING}.get(mode, ROUND_HALF_UP)
    return float((q.to_integral_value(rounding=rule) * t).quantize(Decimal("0.01")))


def inr(x, dec=2):
    """Rupees with Indian digit grouping: 1234567.5 -> Rs 12,34,567.50 (shown with the rupee sign)."""
    v = fnum(x)
    if v is None:
        return "n/a"
    neg = v < 0
    s = "%.*f" % (dec, abs(v))
    whole, _, frac = s.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts + [tail])
    return "%s\u20b9%s%s" % ("-" if neg else "", whole, ("." + frac) if dec else "")


def pct_s(x, dec=2):
    return "%+.*f%%" % (dec, x)


# ---------------------------------------------------------------- JSON files, secrets
def read_json(path, default=None):
    if not path or not os.path.exists(path):
        return default
    opener = gzip.open if path.endswith(".gz") else open
    try:
        with opener(path, "rt") as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        raise CoreError("could not read %s: %s" % (path, e))


def write_json(path, doc):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(doc, f, indent=2, sort_keys=False)
        f.write("\n")
    os.replace(tmp, path)


def read_config(path="trader/config.json"):
    cfg = dict(DEFAULTS)
    user = read_json(path, {})
    if not isinstance(user, dict):
        raise CoreError("%s must be a JSON object" % path)
    cfg.update({k: v for k, v in user.items() if not k.startswith("_")})
    return cfg


SECRETS_PATH = "trader/secrets.json"


def load_token(path=SECRETS_PATH):
    """The Upstox access token, from env UPSTOX_ACCESS_TOKEN or trader/secrets.json. Never printed."""
    tok = os.environ.get("UPSTOX_ACCESS_TOKEN")
    if tok:
        return tok.strip()
    doc = read_json(path, {}) or {}
    tok = str(doc.get("upstox_access_token") or "").strip()
    if not tok or tok.upper().startswith("PASTE"):
        return None
    return tok


def token_status(path=SECRETS_PATH):
    """What a doctor may say about the token WITHOUT showing it."""
    tok = load_token(path)
    if tok is None:
        return {"present": False, "where": None}
    return {"present": True, "length": len(tok),
            "where": "env UPSTOX_ACCESS_TOKEN" if os.environ.get("UPSTOX_ACCESS_TOKEN") else path}


def fingerprint(order, fields=("symbol", "side", "qty", "product", "order_type", "price",
                               "trigger_price", "stop", "target")):
    blob = json.dumps({k: str(order.get(k)) for k in fields}, sort_keys=True)
    return hashlib.sha1(blob.encode()).hexdigest()[:16]


# ---------------------------------------------------------------- Upstox read-only client
class UpstoxError(CoreError):
    pass


class Upstox(object):
    """GET-only client. There is deliberately no method that sends an order, and no POST."""

    def __init__(self, token, base=UPSTOX_BASE, pause=0.15, opener=None, sleep=time.sleep):
        self.token, self.base, self.pause, self.sleep = token, base, pause, sleep
        self.opener = opener or urllib.request.urlopen
        self.last = 0.0

    def _redact(self, text):
        return str(text).replace(self.token, "***") if self.token else str(text)

    def get(self, path, params=None, timeout=25):
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params, safe=",|")
        req = urllib.request.Request(url, method="GET", headers={
            "Accept": "application/json", "Authorization": "Bearer " + (self.token or ""),
            "User-Agent": "nse-trader-skills/1.0"})
        for attempt in range(3):
            wait = self.pause - (time.time() - self.last)
            if wait > 0:
                self.sleep(wait)
            self.last = time.time()
            try:
                with self.opener(req, timeout=timeout) as r:
                    return json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503) and attempt < 2:
                    self.sleep(2.0 * (attempt + 1))
                    continue
                if e.code in (401, 403):
                    raise UpstoxError("Upstox refused the request (HTTP %d): the access token is missing, "
                                      "expired (they expire every day) or not allowed for this data. Refresh "
                                      "it in trader/secrets.json yourself." % e.code)
                raise UpstoxError("Upstox answered HTTP %d for %s" % (e.code, self._redact(path)))
            except (urllib.error.URLError, OSError, ValueError) as e:
                if attempt < 2:
                    self.sleep(1.0)
                    continue
                raise UpstoxError("could not reach Upstox: %s" % self._redact(e))
        raise UpstoxError("Upstox request failed")

    def ltp(self, keys):
        """{instrument_key: last_price} for up to 500 keys."""
        out = {}
        keys = list(keys)
        for i in range(0, len(keys), 100):
            part = keys[i:i + 100]
            doc = self.get(LTP_PATH, {"instrument_key": ",".join(part)})
            for k, v in (doc.get("data") or {}).items():
                tok = (v or {}).get("instrument_token") or k
                lp = fnum((v or {}).get("last_price"))
                if lp is not None:
                    out[tok] = lp
        return out

    def candles(self, key, tf, frm, to, intraday=False):
        unit, interval, _ = TF[tf]
        k = urllib.parse.quote(key, safe="")
        if intraday:
            path = INTRA_PATH.format(key=k, unit=unit, interval=interval)
        else:
            path = HIST_PATH.format(key=k, unit=unit, interval=interval, to=to, frm=frm)
        return parse_candles(self.get(path))


# ---------------------------------------------------------------- candles
def parse_ts(s):
    """Upstox candle time ('2026-12-16T09:15:00+05:30') -> naive IST datetime."""
    s = str(s)
    m = re.match(r"(\d{4}-\d{2}-\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?(Z|[+-]\d{2}:?\d{2})?$", s)
    if not m:
        raise CoreError("unreadable candle time %r" % s)
    dt = datetime.datetime.strptime("%s %s:%s" % (m.group(1), m.group(2), m.group(3)), "%Y-%m-%d %H:%M")
    tz = m.group(5)
    if tz == "Z":
        dt += IST
    elif tz and tz[1:].replace(":", "") != "0530":
        sign = 1 if tz[0] == "+" else -1
        digits = tz[1:].replace(":", "")
        off = datetime.timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
        dt = dt - sign * off + IST
    return dt


def parse_candles(doc):
    """Upstox candle JSON (or an already-normalised list) -> ascending list of bar dicts."""
    if isinstance(doc, str):
        doc = json.loads(doc)
    rows = doc
    if isinstance(doc, dict):
        if doc.get("status") == "error":
            raise UpstoxError("Upstox error: %s" % json.dumps(doc.get("errors") or doc)[:200])
        rows = (doc.get("data") or {}).get("candles")
        if rows is None:
            rows = doc.get("candles") or []
    out = {}
    for r in rows or []:
        if isinstance(r, dict):
            t, o, h, l, c, v = r["t"], r["o"], r["h"], r["l"], r["c"], r.get("v", 0)
            ts = t if isinstance(t, datetime.datetime) else parse_ts(t)
        else:
            ts = parse_ts(r[0])
            o, h, l, c, v = r[1], r[2], r[3], r[4], r[5] if len(r) > 5 else 0
        vals = [fnum(x) for x in (o, h, l, c)]
        if None in vals or vals[3] <= 0:
            continue
        out[ts] = {"t": ts.strftime("%Y-%m-%dT%H:%M"), "o": vals[0], "h": vals[1], "l": vals[2],
                   "c": vals[3], "v": fnum(v) or 0.0}
    return [out[k] for k in sorted(out)]


def bar_dt(b):
    return datetime.datetime.strptime(b["t"], "%Y-%m-%dT%H:%M")


def bar_end(b, tf):
    """IST datetime when a bar is complete (clipped to the session close)."""
    s = bar_dt(b)
    if tf == "1d":
        ses = session(s.date())
        return datetime.datetime.combine(s.date(), ses[1] if ses else CLOSE)
    end = s + datetime.timedelta(minutes=TF[tf][2])
    ses = session(s.date())
    close = datetime.datetime.combine(s.date(), ses[1] if ses else CLOSE)
    return min(end, close)


def complete_only(bars, tf, now_utc):
    now = to_ist(now_utc)
    return [b for b in bars if bar_end(b, tf) <= now]


def merge_bars(*lists):
    d = {}
    for lst in lists:
        for b in lst:
            d[b["t"]] = b
    return [d[k] for k in sorted(d)]


def session_bars(bars, day):
    p = day.isoformat()
    return [b for b in bars if b["t"].startswith(p)]


class BarSource(object):
    """Bars for a symbol. Live (Upstox, read-only) or offline files; optional on-disk cache.

    offline: a folder holding <SYMBOL>.<tf>.json (Upstox candle JSON or a normalised list), or one
    file used for every symbol."""

    def __init__(self, client=None, offline=None, cache_dir=None, instruments=None):
        self.client, self.offline, self.cache_dir = client, offline, cache_dir
        self.instruments = instruments or {}
        self.notes = []

    def key_of(self, sym):
        if "|" in sym:
            return sym
        row = self.instruments.get(sym.upper())
        if not row:
            raise CoreError("%s is not in the instrument list (run scan.py universe first), or give "
                            "the key like NSE_EQ|INE002A01018" % sym)
        return row["key"]

    def _offline(self, sym, tf):
        p = self.offline
        if os.path.isdir(p):
            for name in ("%s.%s.json" % (sym, tf), "%s.%s.json.gz" % (sym, tf)):
                f = os.path.join(p, name)
                if os.path.exists(f):
                    return parse_candles(read_json(f))
            raise CoreError("no offline file %s.%s.json in %s" % (sym, tf, p))
        return parse_candles(read_json(p))

    def _cache_file(self, sym, tf):
        return os.path.join(self.cache_dir, "%s.%s.json" % (sym.replace("|", "_"), tf)) if self.cache_dir else None

    def bars(self, sym, tf, now_utc, days=400, today_only=False):
        """Completed bars only, ascending, covering about `days` calendar days back.
        today_only: just today's session (one intraday request): used by the opening-range scan."""
        if tf not in TF:
            raise CoreError("unknown timeframe %r (use %s)" % (tf, ", ".join(sorted(TF))))
        if self.offline:
            return complete_only(self._offline(sym, tf), tf, now_utc)
        if self.client is None:
            raise CoreError("no Upstox token: put it in trader/secrets.json (see trader.example/secrets.example.json)")
        today = to_ist(now_utc).date()
        start = today - datetime.timedelta(days=days)
        cf = self._cache_file(sym, tf)
        if cf and tf == "1d" and not today_only:
            doc = read_json(cf, None)
            if doc and doc.get("start") and doc["start"] <= start.isoformat():
                cached = doc.get("bars") or []
                if cached and bar_dt(cached[-1]).date() >= last_closed_session_day(now_utc):
                    return complete_only(cached, tf, now_utc)
        key = self.key_of(sym)
        got = []
        if not today_only:
            d = start
            step = CHUNK_DAYS[tf]
            while d <= today:
                e = min(d + datetime.timedelta(days=step - 1), today)
                got.extend(self.client.candles(key, tf, d.isoformat(), e.isoformat()))
                d = e + datetime.timedelta(days=1)
        ses = session(today)
        try:
            if ses and tf != "1d":
                got.extend(self.client.candles(key, tf, None, None, intraday=True))
            elif ses and to_ist(now_utc).time() >= ses[1] and not any(b["t"].startswith(today.isoformat()) for b in got):
                # after the close, today's daily bar = today's 30-minute bars rolled up
                got.extend(day_bar_from(self.client.candles(key, "30m", None, None, intraday=True)))
        except CoreError as e:
            self.notes.append("%s: today's bars unavailable (%s)" % (sym, e))
        out = merge_bars(got)
        if cf and tf == "1d" and out and not today_only:
            write_json(cf, {"start": start.isoformat(), "fetched": iso_utc(now_utc), "bars": out})
        return complete_only(out, tf, now_utc)


def day_bar_from(bars):
    """Roll one session's intraday bars into a single daily bar (empty list if none)."""
    if not bars:
        return []
    day = bars[0]["t"][:10]
    bs = [b for b in bars if b["t"].startswith(day)]
    return [{"t": day + "T00:00", "o": bs[0]["o"], "h": max(b["h"] for b in bs),
             "l": min(b["l"] for b in bs), "c": bs[-1]["c"], "v": sum(b["v"] for b in bs)}]


# ---------------------------------------------------------------- instruments
def load_instruments(path):
    """Upstox NSE instrument master (json or json.gz) -> {SYMBOL: {key, name, isin, tick, lot}} (cash equity)."""
    rows = read_json(path, None)
    if rows is None:
        raise CoreError("no instrument list at %s: run scan.py universe" % path)
    out = {}
    for r in rows:
        if r.get("segment") != "NSE_EQ" or str(r.get("instrument_type", "EQ")).upper() != "EQ":
            continue
        sym = str(r.get("trading_symbol") or r.get("symbol") or "").upper()
        key = r.get("instrument_key")
        if sym and key:
            out[sym] = {"key": key, "name": r.get("name") or r.get("short_name") or sym,
                        "isin": r.get("isin"), "tick": fnum(r.get("tick_size")) or 0.05,
                        "lot": int(fnum(r.get("lot_size")) or 1)}
    return out


# ---------------------------------------------------------------- indicators (lists of floats)
def sma(xs, n):
    return sum(xs[-n:]) / n if len(xs) >= n else None


def ema_series(xs, n):
    if len(xs) < n:
        return []
    k = 2.0 / (n + 1)
    e = sum(xs[:n]) / n
    out = [e]
    for x in xs[n:]:
        e = x * k + e * (1 - k)
        out.append(e)
    return out


def ema(xs, n):
    s = ema_series(xs, n)
    return s[-1] if s else None


def rsi(closes, n=14):
    if len(closes) < n + 1:
        return None
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    ag, al = gains / n, losses / n
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
    return 100.0 if al == 0 else 100.0 - 100.0 / (1 + ag / al)


def true_ranges(bars):
    out = []
    for i, b in enumerate(bars):
        pc = bars[i - 1]["c"] if i else b["c"]
        out.append(max(b["h"] - b["l"], abs(b["h"] - pc), abs(b["l"] - pc)))
    return out


def atr(bars, n=14):
    tr = true_ranges(bars)
    if not tr:
        return None
    use = tr[-n:]
    return sum(use) / len(use)


def crore(x):
    return x / 1e7


# ---------------------------------------------------------------- building a bar source
INSTR_CACHE = "trader/cache/NSE.json.gz"
UNIVERSE_FILE = "trader/universe.txt"


def make_source(offline=None, instruments=None, universe=UNIVERSE_FILE):
    """A BarSource from the usual flags. Live mode needs the token (never printed)."""
    inst = {}
    for p in (instruments, INSTR_CACHE):
        if p and os.path.exists(p):
            inst = load_instruments(p)
            break
    if universe and os.path.exists(universe):
        for line in open(universe):
            parts = line.strip().split("|")
            if len(parts) >= 3 and not line.startswith("#"):
                inst.setdefault(parts[0].upper(), {"key": parts[2], "name": parts[1], "tick": 0.05, "lot": 1})
    client = None
    if not offline:
        tok = load_token()
        if not tok:
            raise CoreError("no Upstox token. Put it in trader/secrets.json (copy trader.example/secrets.example.json) "
                            "or set UPSTOX_ACCESS_TOKEN yourself. Never paste it in the chat. Or use --offline.")
        client = Upstox(tok)
    return BarSource(client=client, offline=offline, cache_dir=None if offline else "trader/cache/bars",
                     instruments=inst)
