---
name: trader-risk
description: >-
  NSE Risk Manager. Checks every proposed order against your limits and blocks anything over them, before a ticket
  can be shown. A stop is required; the loss at the stop must fit your max loss in rupees (measured from the higher
  of the plan entry and a fresh price); reward:risk must meet your minimum; the day's risk, trades per day, open
  positions and total open risk must fit; entries outside 9:30-15:00 IST or on NSE holidays are blocked or flagged
  as after-market orders; a stale plan, blocked symbols, size, position cap, cash buffer, margin, short sales,
  F&O and intraday-without-permission are blocked; upcoming results dates are flagged. Prints PASS or BLOCK with
  the reason and records verdicts for trader-broker. Use when the user says "check my order", "is this safe", "risk
  check", "does this break my rules", "how much have I risked", or before /trader-broker, always.
argument-hint: "[path to orders.json]"
---

# trader-risk (NSE)

The gate between a proposal and a ticket. A BLOCK is final for that order. `${CLAUDE_SKILL_DIR}` is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/check.py"                           # trader/ files; writes trader/state/risk.json
python3 "${CLAUDE_SKILL_DIR}/check.py" --json | --no-write | --now "2026-12-17 10:15"   # IST
```
Reads `trader/orders.json`, `trader/config.json`, `trader/portfolio.json` (cash and open positions with their stops), `trader/prices.json`, `trader/state/broker.json` (what was approved or filled today),
`trader/state/events.json` (results dates from `/trader-news`). Writes `trader/state/risk.json` with a fingerprint of each exact order. Exit 0 = every order passed.

## Entries and exits
An **entry** opens or adds to a position. An **exit** only sells shares you hold, so it is checked for format and asset only; every other rule becomes a warning. Getting out is never blocked by a day limit.

## The checks (entries)
| check | blocks when |
| --- | --- |
| format | bad symbol, side not BUY/SELL, qty not a positive whole number, order_type not MARKET/LIMIT/SL/SL-M, product not D or I, LIMIT without a price |
| asset | futures/options-looking symbol while `allow_fno` is false; product I while `allow_intraday` is false |
| short | a SELL of more than you hold (`allow_short` false) |
| blocked / size / position / cash | blocked list; under `min_order_inr` or over `max_order_inr`; over `max_position_pct`; leaves less than the cash buffer, or needs borrowed money |
| stop | no stop while `require_stop`; stop not below the entry |
| loss | qty x (entry minus stop) over `max_loss_per_trade_inr` |
| reward:risk | under `min_reward_risk` (default 1.5) |
| daily loss | today's committed max losses plus this one over `max_daily_loss_inr` |
| trades / positions / open risk | `max_trades_per_day`, `max_open_positions`, `max_open_risk_inr` (the sum of qty x (average minus stop) over open positions plus this order) |
| window | product I: market must be open; any entry while open: not before `no_entries_before` (09:30) or after `no_entries_after` (15:00). A delivery order while the market is closed passes with an **after-market-order warning** |
| plan | the plan's `valid_until` date has passed |
| duplicate / daily limit | same symbol and side twice, or already approved/filled today; `max_orders_per_day` |
| results | a board meeting inside the holding period is a WARNING; it blocks only if `results_block_days` is set and the date is that close |

Committed risk counts from the moment a ticket is approved (status approved, filled or placed), so approving three trades uses up a 3-trade day even before fills. Mark an abandoned ticket `ticket.py result --status cancelled` to free it.
Time is IST, worked out in the tool (no daylight saving). Weekends and NSE holidays are closed; if the holiday list is unverified the tool says so.

## Steps
1. If the price may have moved: `alerts.py quote SYMBOL --write`. 2. Run `check.py`. 3. Say the result in plain words per order: max loss, reward:risk, how much of today's limits it uses. For a BLOCK give the reason and the fix (fewer shares, a closer stop, wait for the window, skip). Never change a limit yourself.
4. If the order changes at all, run it again: `/trader-broker` matches by fingerprint, so an edited order is not ready, and yesterday's verdict does not count today (re-run it on the morning you place an after-market ticket).

## Rules / never
A PASS only means the order may be shown to the user: it is not a yes. Never edits an order to make it pass, never loosens a limit, never blocks a sell that only gets the user out.

## Safety

- Education and tooling, not investment advice. Not a SEBI-registered adviser. Most retail traders lose money.
- Paper only. **No code in this pack can place an order**: the Upstox client is GET-only, and a test fails the build if a write path appears. `/trader-broker` prepares tickets; placing one is your own act in the Upstox app or web.
- Gates for every trade: a stop is required, `/trader-risk` must PASS that exact order today, and the user must type an explicit "yes" for that one order.
- Never ask the user for an API key, token, secret or password in chat. If one is needed, tell them to put it in `trader/secrets.json` themselves (template: `trader.example/secrets.example.json`), and never read that file back or repeat its contents. If they paste a secret anyway, tell them to delete the message and regenerate it.
- No margin, short selling, F&O or intraday leverage unless the user turns it on in their own config.
