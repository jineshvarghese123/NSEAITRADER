---
name: trader-entry
description: >-
  NSE Entry Timer. Watches a setup on completed bars and says the moment it confirms: an opening-range breakout
  on 5-minute bars (range 9:15-9:30 IST), or a first close above the prior 20-bar high (or above a level you give)
  on daily or hourly bars for swing trades. Waiting and how far, triggered with time and price, expired, or not open;
  writes trader/entry.json for /trader-exit with a do-not-chase limit. Long side only, never places an order. Use when
  the user says "tell me when to get in", "watch RELIANCE", "has it broken out", "entry signal", "check my watchlist",
  or after /trader-scanner and /trader-news, before /trader-exit.
argument-hint: "[SYMBOL] [--setup orb|breakout|level] [--tf 5m|1h|1d]"
---

# trader-entry (NSE)

Turns a setup into one moment: the completed bar that confirms it. A price poking above the level mid-bar is not an entry; a bar that
CLOSES above it is. It then says the time and price, writes them down, and stops. `${CLAUDE_SKILL_DIR}` is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/entry.py" check RELIANCE --setup breakout --tf 1d --write   # swing, after the 3:30 PM close
python3 "${CLAUDE_SKILL_DIR}/entry.py" check RELIANCE --setup breakout --tf 1h           # hourly
python3 "${CLAUDE_SKILL_DIR}/entry.py" check RELIANCE --setup level --level 1450 --tf 1d
python3 "${CLAUDE_SKILL_DIR}/entry.py" check RELIANCE --setup orb --write                # 15-minute range, 5-minute bars
python3 "${CLAUDE_SKILL_DIR}/entry.py" watch RELIANCE --setup orb --until 15:00          # one line per closed bar
python3 "${CLAUDE_SKILL_DIR}/entry.py" watchlist --setup breakout --tf 1d                # every hit in trader/watchlist.json
```
Flags: `--lookback 20`, `--within N` (how many latest bars may hold the trigger), `--min-volume-x 1.5`, `--or-minutes 15`, `--json`,
`--offline DIR`, `--now "2026-12-17 10:15"` (IST). `watch` with `--now`/`--offline` replays on a simulated clock.

## The rules
- **orb**: range = high/low of the 9:15, 9:20, 9:25 bars (ready at 9:30 IST). Trigger = first completed 5-minute bar after it that closes above the range high; time = that bar's close time.
- **breakout**: level = highest high of the prior N bars (20). Trigger = the latest completed bar closes above it, and the bar before did not (a continuation is "expired", not a fresh entry).
- **level**: your price, same close rule. A close exactly at the level is not above it.
- Only completed bars count. Daily bars complete at 15:30 IST, hourly bars on the hour from 9:15 (the last is 15:15 to 15:30).
- Intraday triggers are limited to `no_entries_before` 09:30 / `no_entries_after` 15:00 (config). Weekends and NSE holidays: market closed.
- **Swing note**: a daily trigger is known after the close, so the entry is the NEXT session. `entry.json` carries `max_chase_price` (trigger close plus `max_chase_pct`, default 2%): if the stock opens above it the setup has moved on; do not chase.
- Writes `trader/entry.json`: symbol, setup, tf, status, trigger time, price, level, opening range, product, chase limit.

## Steps
1. Get the symbol from the user (or `watchlist` after the scanner). Check `/trader-news` first (results date inside the trade?).
2. Run `check`; give the status in one line: waiting and how far, triggered at what time and price, or expired.
3. If triggered more than a bar ago, say so: a late entry is a different trade.
4. Hand off to `/trader-exit` to set stop and target BEFORE anything is bought.

## Rules / never
Bar by bar, Upstox data, not tick by tick. A signal is information, not an order and not a promise. Long side only. Never counts an unfinished bar,
never moves the level after the fact, never sizes or places anything.

## Safety

- Education and tooling, not investment advice. Not a SEBI-registered adviser. Most retail traders lose money.
- Paper only. **No code in this pack can place an order**: the Upstox client is GET-only, and a test fails the build if a write path appears. `/trader-broker` prepares tickets; placing one is your own act in the Upstox app or web.
- Gates for every trade: a stop is required, `/trader-risk` must PASS that exact order today, and the user must type an explicit "yes" for that one order.
- Never ask the user for an API key, token, secret or password in chat. If one is needed, tell them to put it in `trader/secrets.json` themselves (template: `trader.example/secrets.example.json`), and never read that file back or repeat its contents. If they paste a secret anyway, tell them to delete the message and regenerate it.
- No margin, short selling, F&O or intraday leverage unless the user turns it on in their own config.
