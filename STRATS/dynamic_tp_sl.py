"""Trailing take-profit "ladder".

How it works (long example, trail_tp_start=0.2%, step=0.1%):
    1. Until profit first reaches trail_tp_start, the ladder does nothing; only the
       normal stop-loss applies.
    2. A close at or above +2% locks +2%: the stop moves there and the next
       rung becomes +2.5%.
    3. Each further rung moves the stop up to that rung. The stop never moves
       back down.
    4. The position exits on a close at or below the locked stop.

Shorts mirror this with profit measured as the price falling.

A stop locked on one candle only applies from the NEXT candle on. Otherwise a
close exactly on a rung would lock the rung and exit on the same candle.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Literal

logger = logging.getLogger(__name__)

Side = Literal["long", "short"]

# Tolerance for comparing profit fractions. A close exactly 2.5% above an
# entry of 1.0 computes as 0.02499999999999991 in floating point; without this,
# "exactly at the rung" would sometimes count as below it.
EPS = 1e-9

# With decay < 1 the steps shrink toward zero and the rungs converge to a
# ceiling. Stop adding rungs once a step is smaller than this, so a price
# beyond the ceiling cannot cause an endless loop.
MIN_STEP = 1e-9


@dataclass
class TrailingState:
    """Per-position ladder state.

    Attributes:
        next_target_pct: Profit fraction of the next rung (first = trail_tp_start).
        step_pct: Distance from one rung to the next.
        decay: Multiplier applied to step_pct after each rung (1.0 = constant).
        locked_pct: Profit fraction currently locked, or None before the
            first rung is reached.
    """

    next_target_pct: float
    step_pct: float
    decay: float = 1.0
    locked_pct: float | None = None


def initialize_trailing_state(config: dict[str, Any]) -> TrailingState:
    """Create a fresh ladder from a pair's settings.

    Uses ``trail_tp_start`` as the first rung, ``trail_tp_step`` as the rung
    spacing and ``trail_tp_decay`` (default 1.0) as the step multiplier.
    ``tp_pct`` is the FIXED take-profit for when the ladder is off; it is
    only used as the first rung if ``trail_tp_start`` is missing (older
    configs).

    Raises:
        ValueError: if the first rung or trail_tp_step is not positive, or decay is
            not positive.
    """
    first = float(config.get("trail_tp_start", config["tp_pct"]))
    step = float(config["trail_tp_step"])
    decay = float(config.get("trail_tp_decay", 1.0))
    if first <= 0 or step <= 0 or decay <= 0:
        raise ValueError(
            f"Trailing ladder needs trail_tp_start > 0, trail_tp_step > 0, trail_tp_decay > 0 "
            f"(got {first}, {step}, {decay})"
        )
    return TrailingState(next_target_pct=first, step_pct=step, decay=decay)


def profit_pct(close_price: float, entry_price: float, side: Side) -> float:
    """Profit as a fraction of entry: +0.01 means 1% in the position's favour."""
    move = (close_price - entry_price) / entry_price
    return move if side == "long" else -move


def stop_price(state: TrailingState, entry_price: float, side: Side) -> float | None:
    """Price of the locked stop, or None if no rung has been reached yet."""
    if state.locked_pct is None:
        return None
    if side == "long":
        return entry_price * (1 + state.locked_pct)
    return entry_price * (1 - state.locked_pct)


def update_trailing_tp(
    state: TrailingState,
    close_price: float,
    entry_price: float,
    position_type: Side,
) -> tuple[bool, str]:
    """Process one candle close. Mutates ``state``.

    Order matters:
      1. Check the close against the stop locked on EARLIER candles.
      2. Only if still open, move the stop up through every rung this close
         reached (a gap past several rungs locks the highest one).

    Returns:
        (should_exit, reason)
    """
    profit = profit_pct(close_price, entry_price, position_type)

    # 1. Exit check against the existing stop.
    if state.locked_pct is not None and profit <= state.locked_pct + EPS:
        reason = f"Trailing TP hit (locked {state.locked_pct * 100:.2f}%)"
        logger.info("%s at close %s", reason, close_price)
        return True, reason

    # 2. Ratchet up through every rung reached.
    while profit >= state.next_target_pct - EPS and state.step_pct >= MIN_STEP:
        state.locked_pct = state.next_target_pct
        state.next_target_pct += state.step_pct
        state.step_pct *= state.decay
        logger.info(
            "Trailing TP locked %.2f%%, next rung %.2f%%",
            state.locked_pct * 100, state.next_target_pct * 100,
        )

    return False, ""


def fixed_exit(
    close_price: float,
    entry_price: float,
    position_type: Side,
    config: dict[str, Any],
) -> tuple[bool, str]:
    """Fixed stop-loss and take-profit check for one candle close.

    The stop-loss (``sl_pct``) always applies. The fixed take-profit
    (``tp_pct``) applies only when ``trail_tp_enabled`` is False; with
    trailing on, the ladder (starting at ``trail_tp_start``) replaces it.

    Prices exactly at a level count as hitting it.
    """
    sl = config["sl_pct"]
    tp = config["tp_pct"]
    use_fixed_tp = not config.get("trail_tp_enabled", False)

    if position_type == "long":
        if close_price <= entry_price * (1 - sl):
            return True, "Stop Loss"
        if use_fixed_tp and close_price >= entry_price * (1 + tp):
            return True, "Take Profit"
    else:
        if close_price >= entry_price * (1 + sl):
            return True, "Stop Loss"
        if use_fixed_tp and close_price <= entry_price * (1 - tp):
            return True, "Take Profit"
    return False, ""
