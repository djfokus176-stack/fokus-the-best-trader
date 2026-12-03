# FOKU$ Strategy Intelligence PRO MAX — implementation audit 2026-12-03

Base: 7dc61f804f85c0d0a77af75179b284dbe7da84a4 (#137); code backup branch backup/pre-strategy-lab-20261203. Existing AUTO six methods, RAW, MOMENTUM, 7 QUANT BATTLE lanes, 8 QUANT ENGINE lanes, other research and existing trade history retained. A family resemblance is NOT equivalence. Prior methods have their own histories and must not be relabelled S01–S50. No exact equivalence certified.

The user-provided JSON is preserved in strategy_lab_registry.py. OHLC/session evaluators are distinct, version 1.0-sampled. Session strategies need complete RTH OHLC; the NYSE schedule is verified for 2026–2027 (https://www.nyse.com/trade/hours-calendars). Do not treat it as CFD market permission.

| ID | Name | Prior related method (not identical) | New status |
|---|---|---|---|
| S01 | Trend Following | EMA TREND / FAST TREND | Rule coded; forward only after verified data |
| S02 | EMA 9 Pullback | EMA PULLBACK / FAST TREND | Rule coded; forward only after verified data |
| S03 | EMA 21 Pullback | EMA PULLBACK | Rule coded; forward only after verified data |
| S04 | EMA 50 Pullback | EMA50 WAVE | Rule coded; forward only after verified data |
| S05 | EMA 9/21 Cross | No equivalent verified | Rule coded; forward only after verified data |
| S06 | Triple EMA | EMA TREND | Rule coded; forward only after verified data |
| S07 | Supertrend | No equivalent verified | Rule coded; forward only after verified data |
| S08 | ADX Trend | No equivalent verified | Rule coded; forward only after verified data |
| S09 | Higher High / Higher Low | No equivalent verified | Rule coded; forward only after verified data |
| S10 | Multi Timeframe Trend | MTF directional filter / MTF SOFT | Rule coded; forward only after verified data |
| S11 | Range Breakout | VOLATILITY BREAKOUT | Rule coded; forward only after verified data |
| S12 | Opening Range Breakout 5M | QUANT ENGINE ORB 5 | Rule coded; forward only after verified data |
| S13 | Opening Range Breakout 15M | QUANT ENGINE ORB 15 | Rule coded; forward only after verified data |
| S14 | Opening Range Breakout 30M | QUANT ENGINE ORB 30 | Rule coded; forward only after verified data |
| S15 | Breakout Retest | BREAKOUT RETEST | Rule coded; forward only after verified data |
| S16 | Previous Day High Breakout | No equivalent verified | Rule coded; complete RTH history required |
| S17 | Previous Day Low Breakout | No equivalent verified | Rule coded; complete RTH history required |
| S18 | Donchian Breakout | VOLATILITY BREAKOUT (related family) | Rule coded; forward only after verified data |
| S19 | Bollinger Squeeze | No equivalent verified | Rule coded; forward only after verified data |
| S20 | Momentum Candle | VOLATILITY BREAKOUT / MOMENTUM | Rule coded; forward only after verified data |
| S21 | False Breakout | QUANT ENGINE FALSE BREAKOUT / NY OPEN TRAP | Rule coded; forward only after verified data |
| S22 | Liquidity Sweep | LIQUIDITY SWEEP | Rule coded; forward only after verified data |
| S23 | Double Bottom | No equivalent verified | Rule coded; forward only after verified data |
| S24 | Double Top | No equivalent verified | Rule coded; forward only after verified data |
| S25 | RSI Divergence | No equivalent verified | Rule coded; forward only after verified data |
| S26 | MACD Divergence | No equivalent verified | Rule coded; forward only after verified data |
| S27 | Pin Bar Reversal | No equivalent verified | Rule coded; forward only after verified data |
| S28 | Engulfing Reversal | No equivalent verified | Rule coded; forward only after verified data |
| S29 | Exhaustion Move | No equivalent verified | Rule coded; forward only after verified data |
| S30 | Opening Reversal | NY OPEN TRAP (related) | Rule coded; complete RTH history required |
| S31 | VWAP Mean Reversion | No equivalent verified | DATA_MISSING external |
| S32 | VWAP Bounce | No equivalent verified | DATA_MISSING external |
| S33 | VWAP Reclaim | No equivalent verified | DATA_MISSING external |
| S34 | Bollinger Bounce | No equivalent verified | Rule coded; forward only after verified data |
| S35 | RSI Overbought/Oversold | No equivalent verified | Rule coded; forward only after verified data |
| S36 | Range Scalping | RANGE REJECTION | Rule coded; forward only after verified data |
| S37 | Z-Score Reversion | No equivalent verified | Rule coded; forward only after verified data |
| S38 | Gap Fill | No equivalent verified | Rule coded; complete RTH history required |
| S39 | Intraday Momentum | POWER HOUR (different morning-return definition) | Rule coded; complete RTH history required |
| S40 | Closing Momentum | POWER HOUR (different filter) | Rule coded; complete RTH history required |
| S41 | CPI Reaction | MACRO GUARD (blackout/post-confirmation, not event strategy) | DATA_MISSING external |
| S42 | NFP Reaction | MACRO GUARD (blackout/post-confirmation, not event strategy) | DATA_MISSING external |
| S43 | FOMC Reaction | No equivalent verified | DATA_MISSING external |
| S44 | Fed Speech Reaction | No equivalent verified | DATA_MISSING external |
| S45 | News Breakout Retest | No equivalent verified | DATA_MISSING external |
| S46 | Order Flow Imbalance | No equivalent verified | DATA_MISSING external |
| S47 | Cumulative Delta | No equivalent verified | DATA_MISSING external |
| S48 | VIX Confirmation | No equivalent verified | DATA_MISSING external |
| S49 | NASDAQ Confirmation | No equivalent verified | DATA_MISSING external |
| S50 | Market Breadth | No equivalent verified | DATA_MISSING external |

## Execution and limitations

- 37 rule evaluators; 13 external-data slots blocked. One independent PAPER position per ID, default M1 for M1/M5 specifications and M5 for M5-only. S10 checks aligned closed M5/M15. M3/M30 and alternate variants remain unimplemented.
- One quote-cache sample per successful M1 scan, not all exchange ticks. Entry uses next verified observed BID/ASK after signal detection; exit uses observed BID/ASK, conservative slippage and model grid. Do not equate to next exchange tick or intrabar stop execution. Tick grid 0.1, slippage 0.25/side, commission 0 are explicitly model parameters, not verified account fees. No money or point-value conversion.
- Baseline SL 1 ATR, TP 1.5 SL, 20 signal-timeframe bars or RTH close. S39/40 time stop at cash close. Spread <= 25% SL, per-lane daily DD 20 points (provisional). No order endpoint.
- Existing macro blackout/unknown/post-release guard retained; no trading on headline alone. S41–45 require verified actual event timestamps and a new adapter, not merely a schedule. Existing official BLS/Fed/BEA monitor retained. No full consensus/surprise dataset.
- Checkpoint max 2.5 MB. Stop new admission at 200 reserved lab positions; keep all new economic rows. Latest 240 reason-change/candidate records and counters, last 24 voice events. Not an unlimited full signal archive. Need separate durable event/position tables and a database backup before expanding.
- ENV controls: FOKUS_STRATEGY_LAB_ENABLED (default true), FOKUS_STRATEGY_LAB_DISABLED (comma-separated Sxx), FOKUS_LAB_MODEL_TICK, FOKUS_LAB_MODEL_SLIPPAGE, FOKUS_LAB_MODEL_COMMISSION_PTS. Owner UI switches use optional separate table; apply sql/fokus_strategy_lab_control.sql only in the actual FOKU$ Supabase project. Never run on unrelated project. Existing lab open positions remain managed after disabling; pending setups cancel.
- Voice: browser Polish TTS on committed PAPER events only, opt-in. Actual browser voice availability/autoplay not guaranteed; existing MP3 system unchanged.
- Historical trade exports are not historical OHLC or tick records. No actual historical backtest or OOS profit is claimed. No TOP automatic promotion, manual primary portfolio routing, paired exit variants, full missed-opportunity module or automatic parameter optimization. Ranking labels all strategies UNVERIFIED.
- Source code branch does not establish Northflank/Streamlit deployment. Verify live checkpoint strategy_lab_v1 status, heartbeat, data and actual trade IDs after deployment. No real money, no new paid service.
