"""What the parameter sweep searches, and how it judges results. Edit freely.

Any key from settings.DEFAULT_STRATEGY can be swept: add it to SEARCH_SPACE
with an integer (low, high) range. A new indicator only needs its settings
listed here.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

# --- Search space: parameter -> (lowest, highest), both inclusive ----------
SEARCH_SPACE: dict[str, tuple[int, int]] = {
    "rsi_period": (7, 28),
    "rsi_down": (10, 34),   # long entry when RSI < rsi_down (kept below 35)
    "rsi_up": (56, 90),     # short entry when RSI > rsi_up (kept above 55)
    "ema_short": (5, 20),
    "ema_long": (21, 100),
}

# --- Rules every candidate must satisfy (others are skipped, not run) ------
CONSTRAINTS: list[tuple[str, Callable[[dict[str, Any]], bool]]] = [
    ("rsi_down < rsi_up", lambda p: p["rsi_down"] < p["rsi_up"]),
    ("ema_short < ema_long", lambda p: p["ema_short"] < p["ema_long"]),
]

# --- Score: how results are ranked -----------------------------------------
# score = net profit - PER_TRADE_PENALTY * trades - WIN_FEE_RATE * (sum of winning trades)
# Net profit already includes the backtest's slippage and commission.
PER_TRADE_PENALTY = 0.10   # USD per closed trade (~1 pip at 1,000 units EUR/USD)
WIN_FEE_RATE = 0.10        # share of each WINNING trade's profit; never applied to losses

# --- Fixed take-profit vs ladder ----------------------------------------------
# Every parameter set is backtested twice: with the fixed take-profit and with
# the trailing take-profit ladder (tp_pct, trail_tp_step and trail_tp_decay come
# from settings.py). Both results are always recorded. RANK_BY decides which
# one the SEARCH uses to pick a direction:
#   "fixed"  - rank by the fixed take-profit result
#   "ladder" - rank by the ladder result
#   "best"   - rank by whichever of the two scored higher
# "best" gives every parameter set two chances, which adds a little to the
# luck in the in-sample winner; the out-of-sample check still judges it.
RANK_BY = "best"

# --- Guardrails against fooling ourselves -----------------------------------
IN_SAMPLE_FRACTION = 0.70  # search on the first 70% of candles, check on the last 30%
MIN_TRADES = 30            # in-sample trades needed for a result to be eligible to win
MIN_OOS_TRADES = 10        # fewer than this out-of-sample: "too few trades to judge"
TOP_K_OUT_OF_SAMPLE = 5    # how many top in-sample results get the out-of-sample check
MAX_CYCLES = 3             # passes over all parameters (stops early if nothing improves)
NEIGHBOR_STEPS = (1, 2)    # plateau check: the winner's values +/- these steps
SPIKE_RATIO = 0.5          # neighbors' median below this share of the winner's score = spike
RANDOM_BASELINE_RUNS = 30  # random-entry runs with the same exits, on the out-of-sample data
