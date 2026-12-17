---
name: trader-broker
description: >-
  Upstox Ticket Desk (paper only). Shows each risk-passed order as a plain ticket with the Upstox order fields for
  the entry, the stop-loss and the target, records the user's explicit yes word for word, writes the ticket files,
  and keeps a PAPER ledger (paper-fill, fill, positions, flatten). It NEVER sends an order: it has no broker
  connection and no write code; the user places the ticket themselves in the Upstox app or web. Builds the SELL
  ticket that closes a position. Use when the user says "place the order", "buy it", "execute", "send it to
  Upstox", "close my position", "flatten", "get me out", "show my positions", or after /trader-risk passes.
argument-hint: "[order number]"
---

# trader-broker (Upstox tickets, paper only)

Three gates stand between a proposal and a ticket you could place:
1. **trader-risk passed this exact order today** (matched by fingerprint).
2. **The user typed an explicit yes for this one order** in the chat.
3. **The user places it by hand** in Upstox. Nothing in this pack can send it.
`${CLAUDE_SKILL_DIR}` is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/ticket.py" show                                   # every ticket, READY or not
python3 "${CLAUDE_SKILL_DIR}/ticket.py" approve --index 1 --reply "yes"        # records the yes, writes trader/tickets/
python3 "${CLAUDE_SKILL_DIR}/ticket.py" paper-fill --index 1 [--price 1451.2]  # book the approved entry in the PAPER ledger
python3 "${CLAUDE_SKILL_DIR}/ticket.py" result --index 1 --status filled --price 1451.2   # or cancelled | failed
python3 "${CLAUDE_SKILL_DIR}/ticket.py" fill --symbol RELIANCE --side sell --qty 33 --price 1570   # a stop/target fill you got
python3 "${CLAUDE_SKILL_DIR}/ticket.py" flatten --symbol RELIANCE              # SELL ticket for what the ledger holds
python3 "${CLAUDE_SKILL_DIR}/ticket.py" positions | log | decline --index 1
```
`ticket.py` never talks to a broker. Files: `trader/orders.json` (proposals), `trader/state/risk.json` (verdicts), `trader/state/broker.json` (every yes, no and fill, with each entry's max loss), `trader/portfolio.json` (paper ledger: cash and positions with stop, target, exit_by), `trader/tickets/*.json|.txt` (what the user reads when placing by hand).

## Setup: Upstox keys (the user's job, never the chat's)
The scanner, entry timer, alerts and news use Upstox's read-only market-data API. The user creates an Upstox developer app, then puts the access token in `trader/secrets.json`
(template `trader.example/secrets.example.json`) with their own editor; it is git-ignored. Tokens expire daily (around 3:30 AM IST) and must be refreshed by the user. `alerts.py doctor` reports whether a token is present (never its value) and tests a quote.
Never ask for, read back, store or repeat a key. This pack has no order-placing code, so no order-capable scope is ever needed: if the user generates one, say it is not required.

## Steps: the entry
1. `ticket.py show`. Only READY tickets go to the user; NOT READY or BLOCKED goes back to `/trader-risk`.
2. Show ONE ticket and ask: "Record your yes for this order? Reply yes or no." One order per question; never "yes to all".
3. `ticket.py approve --index N --reply "<their reply, word for word>"`. If it prints "Not recorded" (sure, ok, a doubt, a different amount or stock), ask again. Never turn a reply into a yes yourself.
4. After "Recorded your yes", tell the user: nothing was sent; the ticket files are in `trader/tickets/`; to trade it they enter the shown fields in Upstox (the entry first, the stop-loss and target after it fills; an after-market order if the market is closed). For a paper trade: `paper-fill`.
5. Record what happened: `result --status filled --price P` (real or paper) / `cancelled` / `failed`. A cancelled ticket stops counting toward today's limits. A failed one is not retried without a new check and a new yes.

## Steps: while open, and out
- `/trader-alerts` watches the stop, the target and the time stop. When a stop or target fills (or the user exits), record it with `fill --side sell`.
- At the time stop (`exit_by`) or flat-by time: `flatten --symbol X` writes a SELL ticket, then `/trader-risk` (a sell of shares you hold is never blocked by day limits), `show`, the user's yes, and the user cancels the open stop-loss/target orders in Upstox before placing it.
- Upstox payload fields are written from memory of its public docs and are marked for checking; GTT (good-till-triggered) orders, if the user prefers them for stop and target, are the user's own choice in the app.

## Never
Never place, schedule or offer to place an order; never two orders on one yes; never act from a scheduled or background task; never switch `paper` to false on the user's behalf; never promise a fill price (limit and stop-limit orders may not fill).

## Safety

- Education and tooling, not investment advice. Not a SEBI-registered adviser. Most retail traders lose money.
- Paper only. **No code in this pack can place an order**: the Upstox client is GET-only, and a test fails the build if a write path appears. `/trader-broker` prepares tickets; placing one is your own act in the Upstox app or web.
- Gates for every trade: a stop is required, `/trader-risk` must PASS that exact order today, and the user must type an explicit "yes" for that one order.
- Never ask the user for an API key, token, secret or password in chat. If one is needed, tell them to put it in `trader/secrets.json` themselves (template: `trader.example/secrets.example.json`), and never read that file back or repeat its contents. If they paste a secret anyway, tell them to delete the message and regenerate it.
- No margin, short selling, F&O or intraday leverage unless the user turns it on in their own config.
