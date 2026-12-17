---
name: trader-scanner
description: >-
  NSE Chart Scanner. Scans NSE stocks (Nifty 500 by default) for swing setups on daily and hourly bars (20-bar
  breakout, near 52-week high, pullback to the 20-bar average, bull flag, reclaim, oversold, oversold bounce) and
  for intraday opening-range breakouts on 5-minute bars (9:15 IST open), using Upstox candle data, then writes
  trader/watchlist.json for trader-news and trader-entry. Use when the user says "scan the market", "find me
  swing setups", "what is breaking out on NSE", "Nifty 500 scan", "opening range breakouts", "oversold stocks",
  "build my watchlist", "what should I look at today", or at the start of a trading day before /trader-news.
argument-hint: "[universe | daily | hourly | orb] [--at HH:MM]"
---

# trader-scanner (NSE)

Lists charts that match a rule. A scan is not a list of stocks to buy, and a setup is not a prediction.
`${CLAUDE_SKILL_DIR}` is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/scan.py" universe --index nifty500          # once a week -> trader/universe.txt
python3 "${CLAUDE_SKILL_DIR}/scan.py" daily                              # swing: daily bars, after 3:30 PM IST or before the open
python3 "${CLAUDE_SKILL_DIR}/scan.py" daily --symbols RELIANCE,TCS,INFY  # or --watchlist FILE, --limit N
python3 "${CLAUDE_SKILL_DIR}/scan.py" hourly                             # the same rules on 1-hour bars
python3 "${CLAUDE_SKILL_DIR}/scan.py" orb --at 09:45                     # intraday: 15-minute opening range, 5-minute bars
```
Flags: `--min-price 50`, `--min-turnover-cr 5` (average traded value, rupees crore a day), `--now "2026-12-17 10:15"` (IST),
`--offline DIR`, `--no-write`, `--show N`, `--json`. Exit 0 when something matched, 1 when nothing did or it could not run.

## Reads and writes
| file | what |
| --- | --- |
| `trader/secrets.json` / env `UPSTOX_ACCESS_TOKEN` | Upstox token (read silently; never print it) |
| `trader/cache/NSE.json.gz` | Upstox's public NSE instrument list (symbol to instrument key), downloaded by `universe` |
| `trader/universe.txt` | `SYMBOL|Name|instrument_key`, one per line |
| `trader/watchlist.json` | `mode`, `tf`, `as_of`, counts, `hits[]` (setups, close, RSI, volume multiple, turnover, breakout level, ATR) |

## Universe
`universe --index nifty500` keeps the NSE Nifty 500 constituents (NSE's public CSV) that exist in Upstox's list. Other choices: `nifty50`,
`nifty100`, `nifty200`, `midcap150`, `smallcap250`, or no `--index` for every NSE cash-equity instrument (about 2,000 names; one request
each, slow, and Upstox rate-limits). If NSE's CSV is blocked, pass `--index-csv FILE` from nseindia.com. Say how many symbols were
asked, read, too thin (price under Rs 50 or turnover under 5 crore a day) and failed. Never round a partial scan up to "the market".

## Setups (computed on the last COMPLETED bar)
| setup | rule |
| --- | --- |
| breakout | first close above the highest high of the prior 20 bars |
| near_high | within 3% of the 250-bar high and above the 200-bar average |
| pullback | 50-bar average above 200-bar, dipped to the 20-bar EMA in the last 3 bars, closed back above it and up |
| bull_flag | up more than 10% over 10 bars, then 5 closes inside a 5% range |
| reclaim_ma20 | closed back above the 20-bar average |
| oversold / oversold_bounce | RSI 14 under 30 / was under 30 and closed up |

Hits are ranked by turnover. The opening-range scan needs every 5-minute bar from 9:15 to the cutoff (a gap means halt or a thin stock),
fires on the first completed 5-minute bar that CLOSES above the 9:15-9:30 high, and stops at `no_entries_after` (15:00).

## Steps
1. Weekly: `universe`. Swing days: `daily` after 3:30 PM IST (today's bar then counts) or before the 9:15 open. Tell the user the counts and the top few per setup.
2. The user picks a chart. Hand it on: `/trader-news SYMBOL` (results date, announcements), then `/trader-entry SYMBOL`. Never pick for them.
3. If the calendar warning appears (holiday list unverified), say so once.

## Rules
Say "matched a rule", never "a buy" or "a winner". Never print a P&L or promise. A hit is stale once the price moves on: re-run before acting.
Upstox data is whatever the API returns; say if the token was missing or refused (tokens expire daily).

## Safety

- Education and tooling, not investment advice. Not a SEBI-registered adviser. Most retail traders lose money.
- Paper only. **No code in this pack can place an order**: the Upstox client is GET-only, and a test fails the build if a write path appears. `/trader-broker` prepares tickets; placing one is your own act in the Upstox app or web.
- Gates for every trade: a stop is required, `/trader-risk` must PASS that exact order today, and the user must type an explicit "yes" for that one order.
- Never ask the user for an API key, token, secret or password in chat. If one is needed, tell them to put it in `trader/secrets.json` themselves (template: `trader.example/secrets.example.json`), and never read that file back or repeat its contents. If they paste a secret anyway, tell them to delete the message and regenerate it.
- No margin, short selling, F&O or intraday leverage unless the user turns it on in their own config.
