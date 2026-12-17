# NSE Trader skills (paper only)

An NSE (India) rebuild of the MIT-licensed [Day Trader skill pack](https://github.com/Jakeschincariol/day-trader-skill):
**10 Claude skills** for swing trading (daily and hourly bars) and intraday, with **Upstox** market data, rupee sizing and
IST market hours. **Paper trading only: nothing in this pack can place an order.** Standard-library Python 3.8+, nothing to pip install.

> Not investment advice, and not a SEBI-registered adviser. Most retail traders lose money. This is software that reads data and does arithmetic.

## The ten skills

| skill | job | NSE changes from the US original |
| --- | --- | --- |
| `trader-scanner` | find setups | Nifty 500 (or any NSE list) via Upstox's instrument master; **daily and hourly** swing setups (20-bar breakout, near 52-week high, pullback to the 20 EMA, bull flag, reclaim, oversold) with a trend filter and a rupee-crore turnover floor; 15-minute opening-range scan from 9:15 IST |
| `trader-news` | what is new | NSE corporate announcements and board-meeting (results) dates instead of SEC 8-Ks; Google News India; writes results dates that trader-risk reads |
| `trader-entry` | the confirming bar | orb on 5-minute bars, or a first close above the prior 20-bar high / your level on **daily or hourly** bars; a daily trigger means "next session" and carries a do-not-chase price |
| `trader-exit` | stop and target first | NSE tick (Rs 0.05) rounding; ATR / swing-low / opening-range / percent stops; swing **time stop** (default 10 trading days); intraday flat-by 15:15 |
| `trader-timemachine` | replay 10,000 outcomes | swing mode on daily bars over the holding period, **gaps through the stop fill at the worse price**; intraday mode on 75-bar 9:15-15:30 sessions; history replay of the same rule |
| `trader-budget` | size the trade | rupees, whole shares, limit-order entry, stop-limit stop leg (NSE cash equity may reject stop-market), rough round-trip cost estimate |
| `trader-risk` | the gate | adds open-position count, total open risk, plan expiry, results-date warning/block, after-market-order handling, product D/I rules |
| `trader-broker` | tickets | **Upstox tickets only, nothing sent.** Plain ticket + Upstox order fields, your word-for-word yes, ticket files, a paper ledger |
| `trader-alerts` | rings | IST/NSE calendar, Upstox last-traded price, stop / target / swing time-stop alerts, `doctor` self-check |
| `trader-deals` | smart-money data | **replaces the Pelosi tracker**: NSE bulk and block deals |

**Dropped:** `trader-analyst` (SEC XBRL earnings analyst). India has no free, structured, official equivalent of SEC company facts; NSE results arrive as per-filing XBRL/PDF. Results *dates* and announcements are covered by `trader-news`. **Replaced:** `trader-pelosi` (no Indian per-member trade disclosure exists) by `trader-deals`; SEBI insider-trading (PIT) filings are a documented manual route.

## Setup

```bash
cd nse-trader-skills
cp -r trader-* ~/.claude/skills/          # or install as a plugin: this folder has .claude-plugin/
mkdir -p trader && cp trader.example/config.example.json trader/config.json     # edit every number
cp trader.example/secrets.example.json trader/secrets.json                       # then open it in YOUR editor
```

**Your Upstox token goes in `trader/secrets.json` (`upstox_access_token`), pasted by you in your own editor, never into a chat.** The folder is git-ignored. Alternatively set the `UPSTOX_ACCESS_TOKEN` environment variable. Upstox access tokens expire daily, so refresh it each trading morning. The pack only *reads* market data with it. Generating the token (Upstox developer app login) is your step: this pack deliberately has no login or order code.

Complete the holiday list: `core/nse_holidays.json` ships **unverified** with only rule-based 2026 holidays. Copy the festival holidays from NSE's trading-holiday circular (nseindia.com), set `"verified": true`, then run `python3 tools/sync_core.py`. Until then every calendar answer carries a warning.

## How to run (swing flow, after the 3:30 PM close)

```bash
python3 trader-alerts/alerts.py doctor                             # token found? Upstox answering? (never prints the token)
python3 trader-scanner/scan.py universe --index nifty500           # weekly
python3 trader-scanner/scan.py daily                               # swing setups on daily bars
python3 trader-news/news.py --symbols RELIANCE                     # results date? announcements?
python3 trader-entry/entry.py check RELIANCE --setup breakout --tf 1d --write
python3 trader-exit/exit.py plan --write                           # 2 x ATR stop, 2R target, 10-day time stop
python3 trader-timemachine/timemachine.py run --write              # 10,000 replays + the real history
python3 trader-budget/size.py --write                              # shares for your rupee max loss
python3 trader-risk/check.py                                       # PASS / BLOCK
python3 trader-broker/ticket.py show                               # the ticket; you say yes to ONE order
python3 trader-alerts/alerts.py add --from-plan                    # stop, target, time-stop alerts
```
In Claude, use the slash commands (`/trader-scanner`, `/trader-entry`, ...). Intraday: `scan.py orb`, `entry.py check X --setup orb`, `exit.py plan --stop or-mid --product I` (needs `"allow_intraday": true`).

## A first test

**1. Offline, no token, 1 minute** (synthetic data bundled with the tests; the numbers are not real market data):

```bash
python3 -m unittest discover -s tests            # 86 tests, all offline
F=tests/fixtures/synthetic; mkdir -p /tmp/nsedemo && cd /tmp/nsedemo
S=/path/to/nse-trader-skills                      # adjust
python3 $S/trader-scanner/scan.py daily --offline $S/$F --symbols DEMOUP,DEMOFLAT --now "2026-12-17 16:00" --min-turnover-cr 0.1
python3 $S/trader-entry/entry.py check DEMOUP --setup breakout --tf 1d --offline $S/$F --now "2026-12-17 16:00" --write
python3 $S/trader-exit/exit.py plan --offline $S/$F --now "2026-12-17 16:00" --write
python3 $S/trader-budget/size.py --now "2026-12-17 16:05" --write
python3 $S/trader-risk/check.py --now "2026-12-17 16:10"
python3 $S/trader-broker/ticket.py --now 2026-12-17T16:12 show
```

**2. Live, read-only, with your token:** put the token in `trader/secrets.json`, then `alerts.py doctor`, then
`scan.py daily --symbols RELIANCE,TCS,INFY,HDFCBANK,ICICIBANK` (the first run builds `trader/cache/NSE.json.gz` through `scan.py universe`), then `entry.py check RELIANCE --setup breakout --tf 1d`. Paper-book one with `ticket.py approve` then `ticket.py paper-fill`.

## Safety gates (kept from the original)

- **Stop required** (`require_stop`): no stop, no ticket. **Risk check** before any ticket: loss at the stop, reward:risk, daily loss, trades a day, open positions, total open risk, size, cash buffer, entry window, plan expiry. A PASS is matched to the exact order by fingerprint and is only good for the day.
- **Your explicit yes per trade**: only a reply starting "yes" for that one order counts ("sure", "yes to all", a doubt, or a different amount or stock is rejected).
- **No order code at all**: the Upstox client is GET-only; `tests/test_repo.py` fails the build if a POST/PUT/DELETE, an order endpoint, a socket or a subprocess appears. Placing a ticket is your act in the Upstox app or web.
- **Secrets**: the token is read silently from the file or environment, redacted from errors, and no skill ever asks for it in chat.
- Margin, short selling, F&O and intraday are off unless you switch them on in your own config.

## What I could not verify (read this)

The build sandbox could not reach `upstox.com`, `api.upstox.com`, `nseindia.com` or the holiday sites, so:

- **Upstox endpoint paths and response shapes** (V3 historical/intraday candles, LTP, instrument master URL) are written from Upstox's public docs as I know them and live in one block at the top of `core/nsecore.py`. `alerts.py doctor` tests one quote on your machine; if it fails, adjust those constants. Upstox's rate limits apply: a 500-symbol scan makes about 500 requests.
- **NSE web endpoints** (announcements, board meetings, bulk/block CSVs, index CSVs) are unofficial and often block scripts; the tools say so and fall back to `--offline` files you save yourself.
- **The holiday list is incomplete by design** (see Setup).
- **Every test uses synthetic fixtures** (`tools/make_fixtures.py`, seeded). They prove the logic, not that today's live data parses; the first live run is the real test.
- The Upstox order fields printed on a ticket are for you to compare with Upstox's current order docs; nothing is sent.
- Not covered: Upstox token login, GTT orders, corporate-action price adjustments in history (moves over 25% are excluded from the replay pool), live portfolio sync.

## Layout

```
core/                 nsecore.py (shared) + nse_holidays.json; tools/sync_core.py copies them into every skill
trader-*/             SKILL.md + one script each (each folder is self-contained)
trader.example/       config.example.json, secrets.example.json
tests/                unittest suite + synthetic fixtures (tools/make_fixtures.py)
_upstream/            the original repo clone, for reference (git-ignored)
```
MIT. Derived from Jake Schincariol's Day Trader skill (MIT): see `LICENSE`.
