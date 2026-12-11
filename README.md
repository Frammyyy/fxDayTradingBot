# fxDayTradingBot

[![tests](https://github.com/Frammyyy/fxDayTradingBot/actions/workflows/tests.yml/badge.svg)](https://github.com/Frammyyy/fxDayTradingBot/actions/workflows/tests.yml)

A Python bot that trades forex on an **OANDA practice (paper) account**, with a backtester and a
research tool that share the exact same trading logic.

> **Status:** educational project, paper trading only. No strategy here has shown a reliable edge
> after costs; research results so far are hypotheses, not evidence. This is not financial advice,
> and most retail trading strategies do not beat the market after costs.

## What it does

- **Trades EUR/USD on 5-minute candles** through the OANDA v20 API (GBP/USD and USD/CAD are
  configured but switched off).
- **Strategy:** enters long when RSI is below a threshold in an uptrend (fast EMA above slow EMA),
  and short when RSI is above a threshold in a downtrend. Exits when RSI reverses against the
  position, or at the stop-loss or take-profit.
- **Risk controls:** a stop-loss on every trade, and per pair either a fixed take-profit or a
  trailing take-profit ladder that locks in profit step by step.
- **Backtest = live:** the backtester runs the same decision engine as the live bot, with simulated
  spread and slippage on every fill. A test checks that both make identical trades on identical data.
- **Research tool:** a parameter sweep that searches strategy settings, then checks the best result
  on data the search never saw, against random entries and against nearby settings.

```
settings.py ──► STRATS/engine.py: on_bar(candles, position) ──► BUY / SELL / EXIT / HOLD
                     │  entry: strategy signal                       │
                     │  exit: signal → trailing ladder → SL / TP     ├─► live.py: OANDA orders
                     │                                               └─► backtest.py: simulated fills
```

## Requirements

- Python 3.12 or newer
- A free [OANDA practice account](https://www.oanda.com) and an API token from it

## Setup

```powershell
git clone https://github.com/Frammyyy/fxDayTradingBot.git
cd fxDayTradingBot
python -m venv .venv
.venv\Scripts\Activate.ps1            # macOS/Linux: source .venv/bin/activate
python -m pip install -r requirements.txt
copy .env.example .env                # macOS/Linux: cp .env.example .env
```

Open `.env` and fill in your practice token and account ID. The file is never committed.
The bot refuses to start if a value is missing, and only accepts the `practice` environment.

## Configuration

Strategy settings live in `settings.py`. Every pair starts from `DEFAULT_STRATEGY`:

| Setting | Default | Meaning |
|---|---|---|
| `enabled` | EUR_USD on, others off | Off = no new trades; an open position is still managed until it exits |
| `rsi_period`, `rsi_down`, `rsi_up` | 14, 45, 55 | RSI length; long below `rsi_down`, short above `rsi_up` |
| `ema_short`, `ema_long` | 12, 26 | Trend filter |
| `position_size` | 1000 | Units per trade |
| `sl_pct` | 0.01 | Stop-loss, 1% from entry |
| `tp_pct` | 0.02 | Fixed take-profit, 2%, used when the ladder is off |
| `trail_tp_enabled` | False | Use the trailing take-profit ladder instead of the fixed take-profit |
| `trail_tp_start`, `trail_tp_step` | 0.002, 0.001 | Ladder: first rung at +0.2%, then a rung every +0.1%; each rung reached becomes the new stop |
| `spread_pips`, `slippage_pips` | 1.5, 0.5 | Backtest costs per fill (live trades pay the real ones) |

Trading hours are set in `TIME` (US/Eastern, weekdays only; default all day).

## Usage

**Live (paper) trading**
```powershell
python live.py
```
Runs every 5 minutes until you press Ctrl+C. Check your OANDA practice account for open positions
before starting: the bot takes over any open position it finds and manages it.

**Backtest**
```powershell
python backtest.py             # uses saved candles (downloads them the first time)
python backtest.py --refresh   # downloads new candles and adds them to the saved ones
```
Candles come from yfinance, which serves about 60 days of 5-minute data. Refreshing every few weeks
builds a longer history in `data/`.

**Parameter sweep**
```powershell
python -m research.sweep                 # every enabled pair
python -m research.sweep --pair GBP_USD  # one pair, even if disabled
```
Ranges and scoring are in `research/sweep_space.py`. Every setting is tested with both the fixed
take-profit and the ladder. A run takes a few minutes; read `summary.md` first.

## Output files

All are created locally and never committed.

| File | Written by | Contents |
|---|---|---|
| `trade_log.csv` | `live.py` | One row per order: time (UTC), ENTRY/EXIT, pair, units, price, reason |
| `backtest_results.xlsx` | `backtest.py` | Every simulated entry and exit, with profit and balance |
| `data/<PAIR>_5m.csv` | `backtest.py` | Saved candles |
| `sweep_results/<time>_<PAIR>/` | `research.sweep` | `summary.md`, every evaluation, every out-of-sample trade, random baseline |

## Project structure

```
├── live.py              # Live driver: OANDA data and orders
├── backtest.py          # Backtest driver: historical data, simulated fills
├── settings.py          # Pairs, trading hours, strategy settings
├── config.py            # Reads credentials from .env
├── market_data.py       # Candle cache for backtests
├── symbols.py, trading_hours.py
├── STRATS/
│   ├── engine.py        # on_bar(): every trading decision, for live and backtest
│   ├── strat.py         # Entry and exit signals (RSI + EMA trend)
│   ├── dynamic_tp_sl.py # Stop-loss, fixed take-profit, trailing ladder
│   ├── rsi_strat.py, ema_strat.py
│   └── macd_strat.py    # MACD indicator (available, not used by the strategy)
├── research/            # Parameter sweep
└── tests/               # pytest suite, run on every change
```

## Limitations

- Stops are checked on 5-minute candle closes; there are no broker-side stop orders yet, so a
  position is unprotected while the bot is not running.
- Backtest costs are estimates until they are measured from real fills.
- About 12 weeks of 5-minute history so far: too short to tell skill from luck.

## Roadmap

- Broker-side stop-loss orders
- Logging real fill prices and spreads to calibrate backtest costs
- Walk-forward testing across several periods
- A desktop interface: [fxDayTradingBotView](https://github.com/Frammyyy/fxDayTradingBotView) (early, Rust)
- More indicators (ADX, Bollinger Bands, VWAP)

The detailed plan is in [TODO.md](TODO.md).

## Tech stack

Python · OANDA v20 REST API (`oandapyV20`) · pandas · NumPy · `ta` · yfinance · pytest · GitHub Actions

## Contributing

See [WORKFLOW.md](WORKFLOW.md) for how this repo is developed: branches, reviews, tests, releases
and the research process.

## License

For personal and educational use.

## Contact

**Developer:** Nasif Hyder
**Portfolio:** coming soon
