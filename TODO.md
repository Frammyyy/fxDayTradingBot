# To do

Plans so far, grouped by area. Tick items off with the version that delivered them, and move them to
[Done](#done). New plans get added here before work starts, so nothing lives only in a chat.
Decisions behind finished work go in the decision log in [WORKFLOW.md](WORKFLOW.md#decision-log).

## Next up

- [ ] Tag v0.3.2 (`git tag -a v0.3.2 -m "v0.3.2: fix live position reading" 78109b5`)
- [ ] Run `python live.py` on v0.3.2 against the practice account; check OANDA for positions left
      over from the old bot first
- [ ] Check the frozen ladder candidate's trades and its in-sample stop-loss count
- [ ] Answer the "Can I explain it?" questions in WORKFLOW.md

## Reliability (before running the bot unattended)

- [ ] Log to a rotating file (`logs/live.log`) as well as the terminal
- [ ] Clean shutdown on Ctrl+C, logged
- [ ] Broker-side stop-loss orders (`stopLossOnFill`), so positions stay protected while the bot is off
- [ ] Keep the ladder's state across restarts
- [ ] Run unattended: Windows Task Scheduler first, a small cloud server later

## Costs and data

- [ ] Log real fills: decision price, OANDA fill price, spread, slippage (new file and contract version)
- [ ] Replace the 1.5 + 0.5 pip cost placeholders with measured values
- [ ] Compare yfinance candles with OANDA's for the same period
- [ ] Refresh candles every few weeks to build history (`python backtest.py --refresh`)

## Research

- [ ] Walk-forward testing: search, test, slide forward, repeat across several periods
- [ ] Test the frozen candidate only on data after 2026-12-07: RSI 15, `rsi_down` 34, `rsi_up` 56,
      EMA 12/26, ladder from 0.2% in 0.1% steps
- [ ] Measure how far each trade moves in its favor before exiting (maximum favorable excursion), to
      choose `tp_pct` and `trail_tp_start` from data
- [ ] Sweep: decimal ranges and on/off switches (to search `tp_pct`, `trail_tp_start`, step), and a
      `--grid` mode for small ranges
- [ ] Decide whether to widen the RSI ranges (`rsi_down` to 10–40, `rsi_up` to 55–90)
- [ ] More metrics: Sharpe ratio, and results per period
- [ ] Speed: strategy code reads NumPy arrays instead of one pandas lookup per candle

## Strategy

- [ ] Revisit the entry logic: the EMA trend filter, and entries that so far do no better than random
- [ ] More indicators: ADX, Bollinger Bands, VWAP
- [ ] Enable GBP/USD or USD/CAD only after evidence on their own data

## UI and integration

- [ ] `INTERFACE.md` describing every file other programs read, plus contract tests
- [ ] Describe how the bot is launched (command, folder, `.env`, log output) for the UI's built-in terminal
- [ ] fxDayTradingBotView: v0.1 read-only activity view, then a GUI that runs `live.py`, trade
      management last (separate repo and session)

## Housekeeping

- [ ] Pin exact versions in `requirements.txt`
- [ ] `.gitattributes` for consistent line endings on Windows

## Long term

- [ ] AI-assisted strategy suggestions, once the evaluation pipeline (out-of-sample, walk-forward,
      baselines, real costs) is trusted
- [ ] Bring in a collaborator for the UI (task brief written)

## What v1.0.0 means

v1.0.0 is the first version that could run unattended on a paper account and be trusted to report
honestly on itself:

- [x] Live and backtest share one decision engine, proven by a parity test (v0.1.0)
- [x] API errors are handled per pair and never read as "no position" (v0.3.2)
- [ ] Logging to file and clean shutdown
- [ ] Broker-side stop-loss orders
- [ ] Backtest costs based on measured fills
- [ ] An honest walk-forward result, whatever it shows

More plans and strategy work to be added when v1.0.0 is in sight.

## Done

See the decision log in [WORKFLOW.md](WORKFLOW.md#decision-log) for everything up to v0.3.2.
