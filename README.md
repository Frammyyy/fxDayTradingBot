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
python live.py          # run the bot (OANDA practice account only)
```

Credentials are read from `.env`, which is git-ignored. `config.py` refuses to start
if a variable is missing, and only accepts the `practice` environment.

---

##  Features

### Core System

* One shared config (`settings.py`) and strategy code path used by both live and backtest.
* Supports live and backtest environments.
* Fixed stop-loss on every trade; per-pair choice of fixed take-profit or a trailing take-profit ladder.

### 📈 Strategy Engine

* Pluggable strategies under `/strats/`:

  * EMA Crossover Strategy
  * RSI Strategy
  * MACD Strategy
  * Combined Hybrid Strategy
* Supports future additions like ADX, Bollinger Bands, and Volume Weighted MA.

###  Risk Management

* Trailing take-profit ladder (`trail_tp_enabled` per pair): reaching `tp_pct` locks it as the new
  stop instead of exiting, and each further `trail_tp_step` of profit moves the stop up again.
  The stop never moves down. Checked on 5-minute closes (broker-side stops are planned).
* Trade logging and backtest analytics.
* Symbol-specific configurations (EUR/USD, GBP/USD, USD/CAD, etc.).

###  Code Structure

```
trading-bot/
├── live.py                # Live trading engine
├── backtest.py            # Backtesting engine
├── STRATS/                # Strategy folder
│   ├── ema_strat.py
│   ├── macd_strat.py
│   ├── rsi_strat.py
│   ├── strat.py
│   ├── dynamic_tp_sl.py
├── config.py              # Loads credentials from .env (never commit secrets)
├── settings.py            # Trading hours and per-pair strategy settings
├── symbols.py             # Pair-name helpers (OANDA names everywhere; yfinance at the edge)
├── trading_hours.py       # Shared trading-window rule for live and backtest
├── .env.example           # Template for your local .env
├── requirements.txt
├── tests/                 # pytest suite
└── README.md              # Project documentation
```

---

## Future Plans

* Add advanced signal systems (ADX, BBANDS, VWAP, Ichimoku)
* Integrate real-time Discord alerts
* Implement a local web dashboard for trade visualization
* Add matplotlib analytics and performance graphs

---

##  Tech Stack

* **Python 3.10+**
* **ib_insync** (Interactive Brokers API)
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
