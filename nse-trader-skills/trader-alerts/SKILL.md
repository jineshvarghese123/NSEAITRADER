---
name: trader-alerts
description: >-
  NSE Price Alerts. Rings when a price, a stop, a target, a time stop or the 9:15 IST opening bell hits, each once.
  Turns the trade plan into alerts in one go (stop, target, and for swing trades the exit-by date, for intraday a
  flat-by time), plus above/below levels and percent moves from the previous close. Knows NSE hours and holidays in
  IST, reads Upstox last-traded prices, writes trader/prices.json for sizing and the risk check, and has a doctor
  command that checks your token and setup without printing it. Use when the user says "alert me when", "tell me
  if RELIANCE hits", "watch my stop", "is the market open", "get me a price", "check my Upstox setup", or right
  after /trader-exit writes a plan.
argument-hint: "[symbol] [price]"
---

# trader-alerts (NSE)

Watches the numbers so the user does not have to. An alert is information, never an order. `${CLAUDE_SKILL_DIR}` is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/alerts.py" doctor                       # token present? Upstox answering? holiday list verified?
python3 "${CLAUDE_SKILL_DIR}/alerts.py" clock                        # NSE open or closed, next open
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --from-plan              # stop, target, time stop / flat-by from trader/plan.json
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --symbol RELIANCE --below 1390
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --symbol TCS --pct 3
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --opening-bell
python3 "${CLAUDE_SKILL_DIR}/alerts.py" check                        # exit 0 = something rang
python3 "${CLAUDE_SKILL_DIR}/alerts.py" quote RELIANCE --write       # -> trader/prices.json
python3 "${CLAUDE_SKILL_DIR}/alerts.py" list | reset ID
```
`--now "2026-12-17 15:10"` pins the clock (IST); `--offline DIR` reads `<SYMBOL>.json` quote files `{price, prev_close}` instead of Upstox.

## Rules and files
`trader/alerts.json` (rules), `trader/state/alerts.json` (what rang, so each rings once), `trader/prices.json` (latest quotes with their time; `trader-risk` and `trader-budget` only use one under 15 minutes old), `trader/plan.json`.
Types: `above`/`target`, `below`/`stop`, `pct_move` (once a day), `time` (IST clock, trading days), `exit_by` (swing time stop: rings on or after the date), `opening_bell`. Plan alerts carry a `from`/`until` window (plan date to exit-by date), so a finished trade's stop never rings later.
Quotes come from Upstox's last-traded-price endpoint at the moment of the check; they are not a live feed, and a price can pass a level between two checks. Run `check` every few minutes with `/loop` during the session, or once after the close for a swing trade.

## NSE clock
Session 9:15 to 15:30 IST (pre-open 9:00 to 9:15), closed on weekends and NSE trading holidays. IST has no daylight saving. **The holiday list in `core/nse_holidays.json` is UNVERIFIED**: only rule-based 2026 holidays are loaded; the user must complete it from NSE's holiday circular (nseindia.com) and set `verified` true. Every calendar answer carries that warning until then, and years not in the file are treated as plain weekdays, with a note.

## Steps
1. Right after the plan: `add --from-plan`; confirm the alerts back (stop, target, time stop). 2. `check` while the trade is open. 3. Report each ring in one line. A stop ring means the user should look at Upstox now; the time stop or flat-by means decide today: `trader-broker flatten`, then risk, then their yes. Never act for them.

## Never
Never places, cancels or changes an order, never calls a quote live, never predicts a price. Never prints the token.

## Safety

- Education and tooling, not investment advice. Not a SEBI-registered adviser. Most retail traders lose money.
- Paper only. **No code in this pack can place an order**: the Upstox client is GET-only, and a test fails the build if a write path appears. `/trader-broker` prepares tickets; placing one is your own act in the Upstox app or web.
- Gates for every trade: a stop is required, `/trader-risk` must PASS that exact order today, and the user must type an explicit "yes" for that one order.
- Never ask the user for an API key, token, secret or password in chat. If one is needed, tell them to put it in `trader/secrets.json` themselves (template: `trader.example/secrets.example.json`), and never read that file back or repeat its contents. If they paste a secret anyway, tell them to delete the message and regenerate it.
- No margin, short selling, F&O or intraday leverage unless the user turns it on in their own config.
