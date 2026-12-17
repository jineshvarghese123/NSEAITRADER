---
name: trader-timemachine
description: >-
  NSE Time Machine. Replays a trade plan 10,000 times before you risk a rupee. Swing mode (daily plans): draws
  the stock's own daily bars (up to ~3 years) over the holding period, counting gaps through the stop at the
  worse price. Intraday mode (5-minute plans): rebuilds the rest of the 9:15-15:30 IST session from the stock's
  last 60 sessions. Prints odds of target first, stop first, or neither by the end, the average R, the same rule
  replayed on the stock's real history, and one honest verdict. Use when the user says "run the time machine",
  "what are the odds", "simulate this trade", "monte carlo", "backtest this setup", "is this a coin flip", or after
  /trader-exit writes a plan, before /trader-budget.
argument-hint: "[--hold-days N] [--seed N]"
---

# trader-timemachine (NSE)

Sits between the plan and the money. If the stock behaves like its own past, how often does this plan hit the target first, the stop first, or neither?
A simulation from the stock's own bars, not a prediction. `${CLAUDE_SKILL_DIR}` is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run                 # trader/plan.json, 10,000 replays, seed 19
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run --write --hold-days 8
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run --until 15:15   # intraday: end each replay at your flat-by time
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run --symbol RELIANCE --entry 1450 --stop 1390 --target 1570 --tf 1d
```
Flags: `--replays N`, `--seed N`, `--offline DIR`, `--json`, `--now`.

## How it works
1. **Pool.** Swing: every daily bar of the last ~760 days becomes four ratios to the previous close (open, high, low, close). Moves over 25% are left out (splits, bonuses, bad data) and counted. Needs 150+ bars. Intraday: only FULL 75-bar sessions (9:15 to 15:30), ratios by time-of-day slot, at least 20 sessions.
2. **One replay.** Start at the entry; each step draws a past bar (intraday: from the same time of day plus or minus 2 bars), scales it to the current price and checks the stop FIRST, then the target. **Gaps count**: an open at or below the stop fills at the open (worse than the stop, so R can be below -1); a bar touching both counts as the stop. Swing replays run `hold_days` sessions, then exit at the close (the time stop).
3. **Outputs**: target first, stop first, neither (still open at the time stop or flat-by), green, the median and 5 to 95 range of the exit price, average R, how many replays gapped through the stop, and the rough round-trip cost in R (`est_cost_pct_per_side`).
4. **History.** The plan's own rule re-run on real bars with the same stop % and R multiple (scale-free): swing `breakout` = every past first close above the prior 20-bar high, entered at the NEXT open; intraday `orb` = every past session's range breakout. Other setups say history cannot be replayed.
5. **Verdict** (printed by the tool, repeat it): looks only at replays that hit a side; the target needs 1 in (1 + R) of them (50% at 1R, 33% at 2R). Within 5 points of that: "Close to a coin flip" (1R) or "Close to break-even"; 5 to 15: "Leans toward ..."; over 15: "Strongly toward ...". Extra lines when over 40% hit neither, or the average R points against the lean, or gaps through the stop matter.
Seed: Python's `random.Random(seed)`, default 19: same plan, data and seed give the same numbers anywhere. Always say the seed.

## Steps
1. Make sure `trader/plan.json` is the current plan. 2. `run --write`. 3. Tell the user: the four odds, the exit-price range, average R, the history line, then the verdict and notes as printed, and the seed.
4. If it is a coin flip or break-even, say so plainly; if history and replays disagree, say that too. 5. Say once: built from past bars; earnings (check `/trader-news` for a results date inside the holding period), news, circuit halts and gaps can do things those bars never did.
6. If the user still wants it, hand off to `/trader-budget`.

## Rules / never
Every number comes from the run; never round a coin flip into an edge; never judge a 2R plan by target-first vs stop-first alone. Never places or sizes anything, never changes the plan, never prints a profit.

## Safety

- Education and tooling, not investment advice. Not a SEBI-registered adviser. Most retail traders lose money.
- Paper only. **No code in this pack can place an order**: the Upstox client is GET-only, and a test fails the build if a write path appears. `/trader-broker` prepares tickets; placing one is your own act in the Upstox app or web.
- Gates for every trade: a stop is required, `/trader-risk` must PASS that exact order today, and the user must type an explicit "yes" for that one order.
- Never ask the user for an API key, token, secret or password in chat. If one is needed, tell them to put it in `trader/secrets.json` themselves (template: `trader.example/secrets.example.json`), and never read that file back or repeat its contents. If they paste a secret anyway, tell them to delete the message and regenerate it.
- No margin, short selling, F&O or intraday leverage unless the user turns it on in their own config.
