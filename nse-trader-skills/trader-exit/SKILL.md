---
name: trader-exit
description: >-
  NSE Exit Planner. Sets the stop and the target before you enter, in rupees and on NSE ticks (Rs 0.05): stop at the
  opening-range midpoint, N x ATR, the lowest low of the last N bars, a percent or your price; target at 2R, 1.5R or
  your price. For swing trades it adds a time stop (hold_days trading days); for intraday a flat-by time. Refuses a
  stop at or above the entry, a target at or below it, or a stop too tight. Writes trader/plan.json for the Time
  Machine, Budget Manager and Alerts. Long side only. Use when the user says "where's my stop", "set my stop and
  target", "plan the exit", "stop loss", "what's my R", or right after /trader-entry triggers.
argument-hint: "[--stop atr:2|swing-low:10|pct:X|price:X|or-mid|or-low] [--target 2R|price:X]"
---

# trader-exit (NSE)

Decides how a trade ends before it starts. The stop is where the setup has failed; the target is where you take what you came for;
a swing trade also gets a date by which it must be over. `${CLAUDE_SKILL_DIR}` is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan                                   # trader/entry.json: swing -> 2 x ATR stop, 2R target
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --stop swing-low:10 --target 2R --hold-days 8 --write
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --symbol RELIANCE --entry 1450 --stop price:1390 --write
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --stop or-mid --product I --write # intraday ORB (needs allow_intraday true)
python3 "${CLAUDE_SKILL_DIR}/exit.py" show
```
Flags: `--tf`, `--setup`, `--product D|I`, `--flat-by 15:15`, `--offline DIR` (bars for ATR/swing-low), `--now`, `--json`.

## Stops and targets
| stop | where |
| --- | --- |
| `atr:K` (default for swing) | K x the 14-bar ATR under the entry, on the setup's own timeframe |
| `swing-low:N` | the lowest low of the last N bars, one tick under |
| `or-mid` (default for orb) / `or-low` | opening-range midpoint / low |
| `pct:X` / `price:X` | X percent under the entry / your price |

Stops round DOWN to the tick (Rs 0.05, `tick_size`), away from the entry; targets round to the nearest tick. Target `2R` = entry + 2 x risk.
**Refused with a reason**: stop at or above the entry; target at or below it; risk under 2 ticks or 0.1% of the price (inside the spread); an entry.json that has not triggered (unless `--entry`);
intraday product while `allow_intraday` is false; an intraday entry at or after the flat-by time. A stop wider than 10% of the price gets a warning (very few shares).
**Swing plan** = product D (delivery): `valid_until` is the next session, `exit_by` = `hold_days` trading days later (default 10). **Intraday plan** = product I: `flat_by` 15:15 IST.

## Steps
1. Run right after `/trader-entry` triggers (or with `--entry` to plan ahead).
2. Use the default stop for the setup unless the user names another; a `level` setup needs a stop named.
3. `plan --write`; read back entry, stop and its rule, target and R, risk a share and %, reward:risk, time stop or flat-by, the do-not-chase price.
4. If refused, say the reason and the fix. Never loosen anything on your own. Say once: a stop is a plan, not a guarantee. NSE stocks gap overnight and can hit circuit limits (5/10/20% bands), where there may be no buyers at your price.
5. Hand off to `/trader-timemachine`, then `/trader-budget`; offer `/trader-alerts add --from-plan`.

## Rules
Stop and target are set before the entry, never after. Never move a stop further from the entry once the trade is on. Plain numbers only; no P&L predictions. Long side only.

## Safety

- Education and tooling, not investment advice. Not a SEBI-registered adviser. Most retail traders lose money.
- Paper only. **No code in this pack can place an order**: the Upstox client is GET-only, and a test fails the build if a write path appears. `/trader-broker` prepares tickets; placing one is your own act in the Upstox app or web.
- Gates for every trade: a stop is required, `/trader-risk` must PASS that exact order today, and the user must type an explicit "yes" for that one order.
- Never ask the user for an API key, token, secret or password in chat. If one is needed, tell them to put it in `trader/secrets.json` themselves (template: `trader.example/secrets.example.json`), and never read that file back or repeat its contents. If they paste a secret anyway, tell them to delete the message and regenerate it.
- No margin, short selling, F&O or intraday leverage unless the user turns it on in their own config.
