---
name: trader-budget
description: >-
  NSE Budget Manager. Sizes a trade in whole shares to your rupee budget and your max loss per trade. Reads
  trader/plan.json (entry, stop, target), finds the shares that fit four limits (max loss in rupees, position cap,
  max order, cash after the buffer), says which limit decided it, shows rough round-trip costs, and writes ONE
  entry order (plus stop-loss and target legs) to trader/orders.json in Upstox field names. A stop too far for your
  max loss is a plain refusal, not a smaller order. Nothing is placed. Use when the user says "how many shares",
  "size this trade", "I have 2 lakh", "I only want to risk 2000 a trade", "set my rules", or after /trader-exit.
argument-hint: "[--budget INR] [--limit PRICE | --market]"
---

# trader-budget (NSE)

Turns a plan ("buy RELIANCE near 1450, stop 1390") into an exact order ("buy 33 shares"), inside rules the user sets once. The stop decides the size.
It writes a proposal only; `/trader-risk` checks it and `/trader-broker` asks for the user's yes. `${CLAUDE_SKILL_DIR}` is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/size.py"                    # trader/plan.json + trader/config.json
python3 "${CLAUDE_SKILL_DIR}/size.py" --write            # writes trader/orders.json
python3 "${CLAUDE_SKILL_DIR}/size.py" --limit 1452.50    # a LIMIT entry at your price (default: the plan's entry)
python3 "${CLAUDE_SKILL_DIR}/size.py" --market --write   # MARKET entry, sized at the higher of plan entry and a fresh price
```
Reads `trader/config.json`, `trader/plan.json`, optional `trader/prices.json` (a fresh higher price means more risk, so fewer shares), optional `trader/portfolio.json` (its cash caps the size). Needs `--now` only for tests.

## Step 1: rules once
If `trader/config.json` is missing, copy `trader.example/config.example.json` and ask for each value in plain words (all rupees):
`budget`, `cash_buffer_pct` (10), `max_loss_per_trade_inr` (2,000), `max_position_pct` (30), `max_order_inr`, `min_order_inr`, `max_daily_loss_inr` (5,000),
`max_trades_per_day` (3), `max_open_positions` (5), `max_open_risk_inr` (8,000), `min_reward_risk` (1.5), `hold_days` (10), `blocked`, `est_cost_pct_per_side`. Keep `paper` true.
Never invent a budget or a max loss for the user.

## Step 2: size
The size is the smallest of: max loss / risk a share; budget x position cap / entry; max order / entry; (budget minus buffer, or the portfolio cash) / entry. Whole shares (NSE cash equity lot is 1).
Default entry order is a **LIMIT at the plan's entry** (a daily breakout is known after the close; if the stock opens above your limit it simply will not fill, which is the point). The stop leg is a stop-limit SELL (trigger = stop, limit `stop_limit_buffer_pct` below, default 0.5%) because NSE cash equity may not accept stop-market orders; the target leg is a LIMIT SELL. Those legs are placed by the user after the entry fills.
**Refuses, writes no order** when: zero shares fit, reward:risk is under the minimum, the order is under the minimum, stop not below entry, target not above it, the plan is outside its validity dates (`date` to `valid_until`), the symbol is blocked.

## Step 3: show
The four limits, which decided, shares, rupees, max loss at the stop, rough round-trip costs (an estimate: STT, brokerage, GST, stamp duty and exchange fees vary; edit the percentage). Say a stop is an order, not a promise (gap risk, circuit limits). Then `/trader-risk`.

## Rules / never
Proposals only: never calls a broker, never raises a limit, never shrinks a stop to fit more shares, never sizes F&O, margin or shorts. Every number comes from config, plan or prices. No profit projections. Upstox prices are the broker's data and can differ from the fill.

## Safety

- Education and tooling, not investment advice. Not a SEBI-registered adviser. Most retail traders lose money.
- Paper only. **No code in this pack can place an order**: the Upstox client is GET-only, and a test fails the build if a write path appears. `/trader-broker` prepares tickets; placing one is your own act in the Upstox app or web.
- Gates for every trade: a stop is required, `/trader-risk` must PASS that exact order today, and the user must type an explicit "yes" for that one order.
- Never ask the user for an API key, token, secret or password in chat. If one is needed, tell them to put it in `trader/secrets.json` themselves (template: `trader.example/secrets.example.json`), and never read that file back or repeat its contents. If they paste a secret anyway, tell them to delete the message and regenerate it.
- No margin, short selling, F&O or intraday leverage unless the user turns it on in their own config.
