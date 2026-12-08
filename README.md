# Modular Multi-Broker Trading Bot

[![tests](https://github.com/Frammyyy/fxDayTradingBot/actions/workflows/tests.yml/badge.svg)](https://github.com/Frammyyy/fxDayTradingBot/actions/workflows/tests.yml)

A fully modular, Python-based trading bot designed for both live trading and backtesting across multiple brokers such as **OANDA**, **Interactive Brokers (IBKR)**, and **Alpaca**.
Built with a focus on **scalability**, **custom strategy integration**, and **dynamic risk management**.

---

## Setup

```bash
python -m venv venv && source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env    # then fill in your OANDA practice token and account ID
pytest                  # run the tests
python backtest.py      # backtest on cached candles (downloads them on the first run)
python backtest.py --refresh   # download new candles and merge them into the cache
python live.py          # run the bot (OANDA practice account only)
```

Backtest costs: every simulated fill is worse than the candle close by half the spread plus
slippage (`spread_pips`, `slippage_pips` per pair in `settings.py`), on entry and on exit. The
defaults (1.5 + 0.5 pips) are placeholders until measured from real OANDA fills. Stops and the
ladder use the candle close, exactly as live does.

Backtest candles are cached in `data/` (git-ignored). Every run uses the same candles until you
pass `--refresh`, which merges new candles in. yfinance only serves ~60 days of 5-minute data,
so refreshing every few weeks builds up a longer history over time.

Credentials are read from `.env`, which is git-ignored. `config.py` refuses to start
if a variable is missing, and only accepts the `practice` environment.

---

##  Features

### Core System

* One shared config (`settings.py`) and one decision engine (`STRATS/engine.py`) used by both
  live and backtest. `live.py` and `backtest.py` only fetch data and carry out decisions.
* A parity test feeds identical candles through both and fails if their trades ever differ.
* Fixed stop-loss on every trade; per-pair choice of fixed take-profit or a trailing take-profit ladder.

### 📈 Strategy Engine

* Pluggable strategies under `/strats/`:

  * EMA Crossover Strategy
  * RSI Strategy
  * MACD Strategy
  * Combined Hybrid Strategy
* Supports future additions like ADX, Bollinger Bands, and Volume Weighted MA.

###  Risk Management

* Trailing take-profit ladder (`trail_tp_enabled` per pair): reaching `trail_tp_start` locks it as
  the new stop instead of exiting, and each further `trail_tp_step` of profit moves the stop up again.
  With the ladder off, the fixed take-profit is `tp_pct`.
  The stop never moves down. Checked on 5-minute closes (broker-side stops are planned).
* Trade logging and backtest analytics.
* Per-pair settings in `settings.py`, all starting from one `DEFAULT_STRATEGY`. Each pair has an
  `enabled` switch: off means no new trades, while an already-open position is still managed until
  it exits. Candles are cached for every listed pair; only enabled pairs are traded and backtested.

###  How a bar is processed

```
settings.py ──► STRATS/engine.py: on_bar(candles, position) ──► BUY / SELL / EXIT / HOLD
                     │  entry: strategy signal                       │
                     │  exit: signal → trailing ladder → SL / TP     ├─► live.py: OANDA orders
                     │                                               └─► backtest.py: simulated fills
```

###  Code Structure

```
trading-bot/
├── live.py                # Live driver: OANDA data + orders (broker injected, testable)
├── backtest.py            # Backtest driver: historical data + simulated fills
├── STRATS/                # Strategy folder
│   ├── ema_strat.py
│   ├── macd_strat.py
│   ├── rsi_strat.py
│   ├── strat.py           # Entry/exit signals (RSI + EMA trend)
│   ├── dynamic_tp_sl.py   # Stop-loss, fixed take-profit, trailing ladder
│   ├── engine.py          # on_bar(): every trading decision, for live and backtest
├── config.py              # Loads credentials from .env (never commit secrets)
├── settings.py            # Trading hours and per-pair strategy settings
├── market_data.py         # Candle cache for backtests (data/, merged on --refresh)
├── symbols.py             # Pair-name helpers (OANDA names everywhere; yfinance at the edge)
├── trading_hours.py       # Shared trading-window rule for live and backtest
├── .env.example           # Template for your local .env
├── requirements.txt
├── research/              # Parameter sweep: sweep_space.py (ranges, scoring), search, metrics
├── tests/                 # pytest suite
└── README.md              # Project documentation
```

---

## Parameter sweep (research)

```bash
python -m research.sweep                 # every enabled pair, on cached candles
python -m research.sweep --pair GBP_USD  # one pair (works even if disabled)
```

Searches strategy settings and then tries to disprove the result:

1. **Split** the candles: search on the first 70%, check on the last 30% (never seen by the search).
2. **Quarter search** from your current settings over the ranges in `research/sweep_space.py`:
   split each range into 4 quarters, evaluate each, continue in the best one. Every evaluation is saved.
3. **Score** = net profit − $0.10 per trade − 10% of winning trades. Results with fewer than 30
   in-sample trades can't win.
4. **Checks:** out-of-sample comparison against your current settings, a neighbor (plateau) check,
   a random-entry baseline with the same exits, and a warning when the winner sits at a range edge.
5. **Fixed take-profit vs ladder:** every parameter set runs twice, with the fixed take-profit and with
   the trailing take-profit ladder (ladder values from `settings.py`). Both are recorded with their
   exit types (signal / stop-loss / take-profit / ladder); `RANK_BY` in `sweep_space.py` picks which
   one the search ranks by. `out_of_sample_trades.csv` lists every out-of-sample trade for both.

Output: `sweep_results/<time>_<PAIR>/` (git-ignored) with `summary.md` and CSVs of every run.
On ~12 weeks of data, a winner is a hypothesis to test further, not a reason to change live settings.

---

## Future Plans

* Add advanced signal systems (ADX, BBANDS, VWAP, Ichimoku)
* Integrate real-time Discord alerts
* Implement a local web dashboard for trade visualization
* Add matplotlib analytics and performance graphs

---

##  Tech Stack

* **Python 3.10+**
* **OANDA v20 REST API**
* **Pandas / NumPy**
* **Matplotlib (planned)**
* **Discord Webhooks**

---

## Example Strategy Logic

```python
if ema_fast > ema_slow and rsi < 70:
    place_buy_order()
elif ema_fast < ema_slow and rsi > 30:
    place_sell_order()
```

---

## License

This project is for **personal and educational use**.
Future monetization includes a **subscription-based trading bot** and **Discord signal bot**.

---

## 📬 Contact

**Developer:** Nasif Hyder
**Portfolio:** [coming soon]
**Discord:** (private development server for subscribers)[coming soon]
