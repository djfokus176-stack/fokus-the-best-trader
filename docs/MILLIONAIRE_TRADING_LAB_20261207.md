# FOKU$ MILLIONAIRE TRADING LAB — plan badań 2026-12-07

Scope: existing THE BEST TRADER only. PAPER only. Preserve S01–S50, AUTO, RAW, QUANT and all history. No broker orders, no paid services. This file is a research specification, not deployed strategies or proof of profit. Separate IDs M01+ from existing S IDs. Do not rank daily/swing/stock portfolios against minute scalps by raw points alone.

## Public methods and evidence
- Dennis/Eckhardt: Turtle Rules, Curtis Faith, original user link https://tradingblox.com/originalturtles/originalturtlerules.htm (page text unavailable in this review); corroborating https://www.theturtletrader.com/turtle-trading-rules/ and https://www.mql5.com/en/articles/23448 . Original S1: 20-day breakout, skip if preceding breakout would have won (even if not traded), 55-day failsafe, opposite 10-day exit. S2: every 55-day breakout, opposite 20-day exit. N is 20-day smoothed true range; 2N initial stop; add units at 0.5N increments up to four units, original correlated exposure limits and volatility-based sizing. No fixed TP. Full original portfolio rules require multi-market data, point value and independent sizing; no claim that a single CFD variant replicates them. Research: https://www.aqr.com/insights/research/journal-article/a-century-of-evidence-on-trend-following-investing and https://www.aqr.com/Insights/Datasets/Time-Series-Momentum-Original-Paper-Data . Long-horizon evidence does not validate intraday adaptation.
- Larry Williams: volatility expansion, previous range/open breakout family, e.g. https://www.mql5.com/en/articles/20745 . Coefficients and exits below are FOKU$ hypotheses, not certified original settings.
- Darvas: rising price boxes, original stock/volume context; a price-only intraday box is a proxy, not the original system.
- Minervini: trend template stock screen, SMA50/150/200, relative strength and proximity to 52-week high, see https://www.chartmill.com/trading-ideas/645-Mark-Minervinis-Trend-Template-TTP . Intraday contraction is a new hypothesis, not his exact stock setup.
- Simons: proprietary models unknown; use independent tests, not claim replication. https://www.institutionalinvestor.com/article/2btfwtg2jyu7f6oj3i6f4/home/the-secret-world-of-jim-simons .
- Greenblatt: stock screening, rank EBIT/EV and EBIT/(net working capital + net fixed assets), separate stock universe. https://magicformulainvesting.com/ and https://www.aaii.com/journal/article/greenblatts-magic-formula . Not minute CFD.
- Buffett/Lynch: long-horizon business quality, earnings growth, cash flows and valuation; no fabricated mechanical exact portfolio. Dalio: diversify risk across growth/inflation regimes; only a separate multi-asset portfolio or independently evaluated context, not a directional M1 trigger.

## Pre-registered candidates — NOT active
| ID | Hypothesis | Data | Entry/exit |
|---|---|---|---|
| M01 | Turtle S1 reference | D1, verified tick and multi-market context | 20-day breakout/10-day opposite exit, preceding breakout simulation filter, 55-day failsafe, N20 and 2N stop; original sizing only if metadata verified |
| M02 | Turtle S2 reference | D1, verified tick and multi-market context | 55-day breakout/20-day opposite exit, N20 and 2N stop, no previous-breakout filter |
| M03 | Turtle-inspired intraday | M5 | 20 completed bars breakout / opposite 10 bars exit; 2 ATR20 stop; one unit, no pyramiding; label adaptation |
| M04 | Turtle-inspired intraday slow | M15 | 55 completed bars breakout / opposite 20 bars exit; 2 ATR20 stop; one unit |
| M05 | Williams-inspired RTH range 0.5 | full previous RTH, current open, M1 | fixed open +/- 0.5 previous range, first completed-bar crossing; 1 ATR14 initial stop, close at RTH end |
| M06 | Williams-inspired RTH range 0.25 | same | fixed open +/- 0.25 previous range; otherwise same as M05 |
| M07 | Darvas-inspired price box | M5 | fixed prior 20-bar box width <= 3 ATR14; three completed bars without exceeding edges after box is frozen; first subsequent close crosses box +/- buffer; stop opposite edge; no volume claim |
| M08 | Minervini-inspired compression | M5 | EMA9/21/50 aligned; three non-overlapping 10-bar range widths shrinking, breakout prior 30-bar extreme; 1 ATR14 stop and 1.5R target (not VCP stock rules) |
| M09 | Quant conditional mean reversion | M5 | research whether S37 has positive net EV by pre-defined time/regime; do not duplicate S37 as new profitable history |
| M10 | Stock Magic Formula | point-in-time fundamentals and historical membership | separate stock ranking and annual rebalance hypothesis, no short CFD signal |

For M03–M08 enforce existing data, clock, market, macro, freshness and spread safeguards. Close-labelled observations only; never use the forming bar or invent missing data. Model execution on the next verified observed quote, not retroactively at a breakout level. Daily variants require a separate overnight funding/slippage model; no forced 20-minute exit. Use same-day RTH definitions as strategy_lab_rules and verify complete sessions. Every variant needs its own ledger, frozen parameter/version and reason codes. Check overlap with S11, S18, S19, S20, S37; compare incremental value rather than count duplicate rules as independent evidence.

## Order of work
1. Confirm #139 hosted signal panel and #138 runtime; resolve actual H1 and feed issues first. Never disable data validation to force a direction.
2. Dedicated persistent ledger with a verified backup, not growing the existing 2.5 MB checkpoint; store every decision and close without eviction.
3. Add offline deterministic tests and realistic historical replay with complete verified data and explicit costs. Distinguish price proxy vs real BID/ASK.
4. Chronological training/validation/test, walk-forward, costs x1.5 and x2, no future information, multiple hypothesis correction, report all experiments. Minimum 100 closes and 20 sessions is only an initial evidence threshold, not proof; no automatic promotion.
5. Forward PAPER, report net points, R, net EV, PF, drawdown, sample size, time in market, overlap, and separately the cost assumptions. No fabricated results.
6. Only after independent validation consider integration of new research lanes. Keep existing main signal UI simple. No automatic live trades.
