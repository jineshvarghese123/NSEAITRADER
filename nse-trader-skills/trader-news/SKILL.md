---
name: trader-news
description: >-
  NSE News Monitor. Tracks what is new on the stocks you watch: NSE corporate announcements (results and board
  meetings, dividends, bonus/splits, deals, SEBI notices, rating changes, auditor/CFO exits), upcoming results and
  board-meeting dates, Google News headlines (India edition) and how far each stock is from yesterday's close
  (Upstox). Shows only what is new, newest first, in IST, tags each item and never repeats one. Writes the results
  dates that trader-risk uses. Use when the user says "any news on RELIANCE", "why is this moving", "when are
  results", "morning briefing", "did anything break", "check announcements", or after /trader-scanner finds setups.
  Replaces the original US pack's SEC filings check.
argument-hint: "[symbols]"
---

# trader-news (NSE)

A chart can look perfect and still be about to gap on a results date, a SEBI notice or an auditor resignation. Before a setup becomes a trade, this reads what is new. `${CLAUDE_SKILL_DIR}` is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/news.py"                                   # watchlist + plan + portfolio
python3 "${CLAUDE_SKILL_DIR}/news.py" --symbols RELIANCE,TCS --hours 72
python3 "${CLAUDE_SKILL_DIR}/news.py" --no-headlines --json
```
Exit 1 = nothing new. `--all` re-shows seen items, `--dry-run` leaves state alone, `--offline DIR` reads saved files, `--no-prices` skips the Upstox price line.

## Sources (public and unofficial: they can lag, change, or block automated clients; the tool names any failure)
| feed | what |
| --- | --- |
| NSE `corporate-announcements` (nseindia.com/api) | each company's exchange filings. Needs a browser-like session cookie; may return 401/403 |
| NSE `corporate-board-meetings` | upcoming board meetings and purpose (results). Written to `trader/state/events.json` for `/trader-risk` |
| Google News RSS, India edition | headlines for the company name |
| Upstox | last price vs yesterday's close (MOVING flags 3% or more) |
BSE announcements (bseindia.com) are the manual cross-check. If NSE blocks the tool, open the company's page on nseindia.com > Corporate Filings and read it there.

## Rules
- **Headlines are leads, not facts.** Open the filing or story before saying something happened; quote and link the source; never summarise one you could not read.
- **Filings beat headlines.** `!` marks important filings (results/outcome of board meeting, auditor or CFO resignation, default or fraud, SEBI action, takeover/open offer, suspension, fire, cyber incident).
- Tags: results, dividend, corporate-action, deal, capital, insider, rating, regulatory, legal, people, risk, orders, analyst.
- A results date inside the holding period is the main swing risk: an overnight gap can jump past any stop. Say it.
- No predictions. Report what was published and how far the price is from yesterday's close.

## Steps
1. Run the check. 2. Read the `!` items, anything tagged results, regulatory, legal or risk, and every MOVING ticker. 3. Write a short brief per ticker: what happened, source and link, the move, and one line on why it matters to the setup. If there is no news, say so instead of padding.
4. If a story changes the picture (results date inside the trade, a SEBI notice), say it before `/trader-entry` and `/trader-exit`. During the session: `/loop 30m /trader-news`.

## Never
Never invents a story, quote or number; never trades on news; never hammers a server (one request per feed per symbol with a pause).

## Safety

- Education and tooling, not investment advice. Not a SEBI-registered adviser. Most retail traders lose money.
- Paper only. **No code in this pack can place an order**: the Upstox client is GET-only, and a test fails the build if a write path appears. `/trader-broker` prepares tickets; placing one is your own act in the Upstox app or web.
- Gates for every trade: a stop is required, `/trader-risk` must PASS that exact order today, and the user must type an explicit "yes" for that one order.
- Never ask the user for an API key, token, secret or password in chat. If one is needed, tell them to put it in `trader/secrets.json` themselves (template: `trader.example/secrets.example.json`), and never read that file back or repeat its contents. If they paste a secret anyway, tell them to delete the message and regenerate it.
- No margin, short selling, F&O or intraday leverage unless the user turns it on in their own config.
