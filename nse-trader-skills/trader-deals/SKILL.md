---
name: trader-deals
description: >-
  NSE Deals Tracker. Reads NSE's public bulk-deal and block-deal files (who bought or sold big size in which stock,
  at what price, worth how many rupees crore), flags deals in stocks you hold or watch, and shows each deal once.
  Replaces the US pack's Congress (STOCK Act) tracker, which has no Indian equivalent; the nearest public data is
  bulk/block deals and SEBI insider-trading disclosures. Use when the user says "any bulk deals", "block deals
  today", "who is buying RELIANCE", "big institutional trades", "smart money", "FII DII style activity in my
  stocks", or after /trader-news.
argument-hint: "[--symbols A,B] [--min-cr N]"
---

# trader-deals (NSE)

```bash
python3 "${CLAUDE_SKILL_DIR}/deals.py" latest                       # latest published bulk + block deals, new ones only
python3 "${CLAUDE_SKILL_DIR}/deals.py" latest --symbols RELIANCE,TCS --min-cr 5
python3 "${CLAUDE_SKILL_DIR}/deals.py" latest --offline DIR         # DIR has bulk.csv and block.csv you downloaded
```
`${CLAUDE_SKILL_DIR}` is this skill's folder. Reads `nsearchives.nseindia.com/content/equities/bulk.csv` and `block.csv`, `trader/portfolio.json` (to flag holdings). Writes `trader/state/deals.json` so each deal shows once.

## Why this replaces the Pelosi tracker
India has no per-member trade-disclosure feed like the US House Clerk's PTRs, so that skill is dropped. Public data that is closest in spirit: **bulk deals** (a trade of 0.5% or more of a company's shares in a day) and **block deals** (large negotiated trades in a special window), published by NSE after the close. SEBI **insider-trading (PIT) disclosures** and **SAST** filings are the manual route: nseindia.com > Companies Listing > Corporate Filings > Insider Trading Disclosures.

## Rules
- It is fast but not early: deals are published after the close, and a client name does not tell you why they traded. There is no inside information here, only public data read quickly. Say that every time.
- Quote the file: date, kind, symbol, client, side, quantity, price, value. Never call a deal a signal, never say what a stock will do next.
- If NSE blocks the download, say so and use `--offline` with files the user saves from nseindia.com > Market Data > Bulk and Block Deals.

## Safety

- Education and tooling, not investment advice. Not a SEBI-registered adviser. Most retail traders lose money.
- Paper only. **No code in this pack can place an order**: the Upstox client is GET-only, and a test fails the build if a write path appears. `/trader-broker` prepares tickets; placing one is your own act in the Upstox app or web.
- Gates for every trade: a stop is required, `/trader-risk` must PASS that exact order today, and the user must type an explicit "yes" for that one order.
- Never ask the user for an API key, token, secret or password in chat. If one is needed, tell them to put it in `trader/secrets.json` themselves (template: `trader.example/secrets.example.json`), and never read that file back or repeat its contents. If they paste a secret anyway, tell them to delete the message and regenerate it.
- No margin, short selling, F&O or intraday leverage unless the user turns it on in their own config.
