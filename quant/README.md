# quant: strategies + backtest harness

Pure Python (no dependencies). The **same strategy classes** run in the backtester (`quant.backtest`) and live on the
Windows worker (`quant.live`), so what you test is what trades.

```bash
cd quant && pip install -e .
python -m quant recommend --data bars.csv --symbol EURUSD --tf M15   # which strategy, if any, held up on YOUR data
python -m quant list                         # every strategy, its parameters and where its logic comes from
python -m quant demo                         # all strategies on SYNTHETIC data: checks the machinery, says nothing about profit
python -m quant export-mt5 --symbol EURUSD --tf M15 --from 2023-01-01 --to 2025-01-01 --out bars.csv --server-utc-offset-hours 3   # Windows, MT5 running
python -m quant run --strategy ema_cross --data bars.csv --symbol EURUSD --tf M15 --spread 12 --commission 3.5
python -m quant sweep --strategy ema_cross --data bars.csv --grid "fast=8,10,12;sl_atr=1.5,2,2.5" --metric calmar
python -m quant walkforward --strategy ema_cross --data bars.csv --grid "fast=8,10,12" --windows 4
python -m quant signals --strategy ema_ma_cross --data bars.csv --out out    # compare with the arrows on TradingView
python -m quant study --strategy smart_ema --data bars.csv --tp-pct 0.5 --max-wait 20
```
`run` writes `report.html` (equity, drawdown, statistics, monthly returns, Monte Carlo), `trades.csv`, `equity.csv`, `report.json`.
For order flow, add `--ticks ticks.csv` (export with `export-mt5 --ticks`).

## Strategies
| Name | What it is | Provenance |
|---|---|---|
| `ema_cross` | **Buy & Sell Backtest.** EMA 10 crosses EMA 20: long on the cross up, short on the cross down, always in the market | **Port** of the TradingView strategy "Backtest single EMA cross" (same signal rule) |
| `ema_ma_cross` | **EMA & MA Crossover.** SMA 10 against its own EMA 10: buy while the average is above its EMA | **Port** of HPotter's "EMA & MA Crossover". Items 5 and 7 of the request are the identical script, so it exists once |
| `smart_ema` | **Smart EMA Signals.** Price crosses the daily EMA 10 (timeframe and length configurable) | **Port** of CrazedJEW's script. Its hindsight "winning signal" overlay is not tradable: it is `quant study` |
| `ema_ribbon` | **EMA 20/50/100/200.** Enters once when all four are stacked in order (price beyond EMA 20), exits when the order breaks | **Interpretation.** The TradingView script only draws the four lines and has no buy/sell rule |

Every trade carries an ATR stop (the originals have none and this platform refuses stopless trades). The first three are stop-and-reverse by
default, like the originals; turn `reverse` off to close and wait instead.

## Choosing a strategy: yourself, or let the engine recommend
In the dashboard each account has two modes: **I choose the strategy** (pick one and set its parameters) or **Recommend for me**.

`recommend` backtests every strategy above on your data, costs included. The first 70% is in-sample and the last 30% is untouched.
A strategy is recommended only if it made money in **both** halves, had at least 10 out-of-sample trades, and an out-of-sample profit factor of
at least 1.2. The best out-of-sample expectancy wins. **If nothing passes, the answer is "stay out"** and the live bot does not trade.
```bash
python -m quant recommend --data bars.csv --symbol EURUSD --tf M15 --spread 12 --commission 3.5
```
In "Recommend for me" on a live account the worker does the same on the last 4,000 bars from MT5 once per start, then runs its pick with default
settings (it tunes nothing). The choice and every candidate's out-of-sample numbers go to the worker log. Trying several strategies and keeping the
best is partly luck, and past results do not predict the future: demo first.

**Ports are not diffed against the Pine source.** Run `python -m quant signals` and compare with the arrows on a TradingView chart (same symbol,
timeframe, settings). If they differ, paste the Pine script and I'll match it exactly.

## What the backtester guarantees (and tests prove)
- Signals made at a bar's close execute at the **next open**. A test appends future bars and proves earlier trades never change (every strategy).
- Bars are bid prices: longs pay the ask, shorts buy back at the ask, so **spread is paid** on every trade. Slippage and commission are modelled.
- Stop and target in the same bar: the **stop wins**. A gap through a stop fills at the gap.
- Position size = risk % ÷ stop distance, rounded **down**; if the minimum lot would over-risk, the trade is **skipped and counted**.
- Daily-loss and max-drawdown limits behave as they do live.

## Doing research without fooling yourself
`sweep` ranks parameters on the first 70% only and reports the untouched last 30%; picks that don't hold up are flagged, and the number of
combinations tried is printed (more tries = more luck). `walkforward` re-optimises on a rolling window and trades only unseen data.
`run` includes a Monte Carlo reshuffle of your trades. Few trades means mostly luck. A strategy needs a convincing out-of-sample result,
then **weeks on a demo account**, before it touches real money.

## Limits you should know
- Bar-based: intrabar order is unknown (hence the pessimistic rule). No swap/rollover, no news spreads, no requotes, no partial fills.
- One position at a time per strategy. Tick value is fixed (presets are USD-account approximations; live trading reads the real spec from MT5).
- MT5 timestamps are broker-server time: export with the right `--server-utc-offset-hours`.
- `quant/live.py` and `mt5_export.py` call the real MT5 API, which only exists on Windows. They are tested against a fake MT5 (including parity
  with the backtest logic), **not against a live terminal**: verify on a demo account first. Tick fetching for order flow is the least-verified part.
- Strategies are risk-gated twice: the account's own limits (`max_lot`, daily loss, drawdown, stop required) apply on top of the strategy's sizing.
