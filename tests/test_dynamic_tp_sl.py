"""Tests for the trailing take-profit ladder and the fixed SL/TP check."""

import pytest

from STRATS.dynamic_tp_sl import (
    TrailingState,
    fixed_exit,
    initialize_trailing_state,
    stop_price,
    update_trailing_tp,
)

ENTRY = 1.0000
CFG = {"tp_pct": 0.02, "sl_pct": 0.01, "trail_tp_step": 0.005, "trail_tp_decay": 1.0}


def ladder(**overrides):
    return initialize_trailing_state({**CFG, **overrides})


def feed(state, closes, side="long", entry=ENTRY):
    """Feed closes one by one; return the index and reason of the first exit."""
    for i, close in enumerate(closes):
        exit_now, reason = update_trailing_tp(state, close, entry, side)
        if exit_now:
            return i, reason
    return None, ""


# --- The original bug ---------------------------------------------------------

def test_does_not_exit_just_below_entry_before_first_rung():
    # Old code: locked_profit_pct started at 0, so this exited immediately.
    state = ladder()
    assert feed(state, [0.9999, 0.995, 0.991]) == (None, "")
    assert state.locked_pct is None


def test_no_stop_before_first_rung():
    state = ladder()
    feed(state, [1.019])
    assert stop_price(state, ENTRY, "long") is None


# --- Locking rungs (long) -----------------------------------------------------

def test_first_rung_is_tp_pct():
    state = ladder()
    feed(state, [1.021])
    assert state.locked_pct == pytest.approx(0.02)
    assert state.next_target_pct == pytest.approx(0.025)
    assert stop_price(state, ENTRY, "long") == pytest.approx(1.02)


def test_close_exactly_on_rung_locks_it_despite_float_rounding():
    # (1.0 * 1.025 - 1.0) / 1.0 == 0.02499999999999991, just under 0.025.
    state = ladder()
    feed(state, [1.021, ENTRY * 1.025])
    assert state.locked_pct == pytest.approx(0.025)


def test_short_close_exactly_on_rung_locks_it_despite_float_rounding():
    # For a short entered at 1.0845, the 2% rung computes as 0.019999999999999987.
    entry = 1.0845
    state = ladder()
    feed(state, [entry * (1 - 0.02)], side="short", entry=entry)
    assert state.locked_pct == pytest.approx(0.02)


def test_close_exactly_on_rung_does_not_exit_on_the_same_candle():
    state = ladder()
    assert feed(state, [ENTRY * 1.02]) == (None, "")


def test_ladder_climbs_one_rung_at_a_time():
    state = ladder()
    feed(state, [1.021, 1.026, 1.031])
    assert state.locked_pct == pytest.approx(0.03)
    assert state.next_target_pct == pytest.approx(0.035)


def test_gap_past_several_rungs_locks_the_highest_reached():
    state = ladder()
    feed(state, [1.008, 1.034])  # +0.8% then +3.4% in one candle
    assert state.locked_pct == pytest.approx(0.03)  # rungs 2.0, 2.5, 3.0
    assert state.next_target_pct == pytest.approx(0.035)


def test_stop_never_moves_down():
    state = ladder()
    feed(state, [1.031, 1.025, 1.021])  # lock 3%, then pull back (exit)
    assert state.locked_pct == pytest.approx(0.03)


# --- Exits (long) -------------------------------------------------------------

def test_exits_when_price_falls_back_to_locked_stop():
    state = ladder()
    i, reason = feed(state, [1.021, 1.023, 1.019])
    assert i == 2
    assert "2.00%" in reason


def test_exits_exactly_at_the_locked_stop():
    state = ladder()
    i, _ = feed(state, [1.026, ENTRY * 1.025])
    assert i == 1


def test_holds_while_above_the_locked_stop():
    state = ladder()
    assert feed(state, [1.026, 1.0251, 1.0255]) == (None, "")


# --- Shorts mirror longs ------------------------------------------------------

def test_short_locks_when_price_falls():
    state = ladder()
    feed(state, [0.979], side="short")
    assert state.locked_pct == pytest.approx(0.02)
    assert stop_price(state, ENTRY, "short") == pytest.approx(0.98)


def test_short_exits_when_price_rises_back_to_stop():
    state = ladder()
    i, _ = feed(state, [0.974, 0.9745, 0.9751], side="short")  # lock 2.5%, stop 0.975
    assert i == 2


def test_short_ignores_price_rising_before_first_rung():
    state = ladder()
    assert feed(state, [1.005, 1.009], side="short") == (None, "")


# --- Decay --------------------------------------------------------------------

def test_decay_shrinks_the_step():
    state = ladder(trail_tp_decay=0.5)
    feed(state, [1.021])
    assert state.step_pct == pytest.approx(0.0025)
    feed(state, [1.026])
    assert state.next_target_pct == pytest.approx(0.0275)


def test_decay_below_one_terminates_far_beyond_its_ceiling():
    # Ceiling = 2% + 0.5% / (1 - 0.5) = 3%. A +50% close must not loop forever.
    state = ladder(trail_tp_decay=0.5)
    feed(state, [1.5])
    assert state.locked_pct == pytest.approx(0.03, abs=1e-6)


# --- Validation ---------------------------------------------------------------

@pytest.mark.parametrize(
    "bad", [{"tp_pct": 0}, {"trail_tp_step": 0}, {"trail_tp_step": -0.01}, {"trail_tp_decay": 0}]
)
def test_rejects_non_positive_settings(bad):
    with pytest.raises(ValueError):
        ladder(**bad)


def test_decay_defaults_to_constant_steps():
    cfg = {k: v for k, v in CFG.items() if k != "trail_tp_decay"}
    assert initialize_trailing_state(cfg).decay == 1.0


def test_state_is_independent_per_position():
    a, b = ladder(), ladder()
    feed(a, [1.031])
    assert b == TrailingState(next_target_pct=0.02, step_pct=0.005, decay=1.0)


# --- fixed_exit ---------------------------------------------------------------

@pytest.mark.parametrize(
    ("side", "close", "expected"),
    [
        ("long", 0.99, (True, "Stop Loss")),       # exactly at stop
        ("long", 0.995, (False, "")),
        ("long", 1.02, (True, "Take Profit")),     # exactly at TP
        ("short", 1.01, (True, "Stop Loss")),
        ("short", 0.98, (True, "Take Profit")),
        ("short", 1.005, (False, "")),
    ],
)
def test_fixed_exit_with_trailing_off(side, close, expected):
    assert fixed_exit(close, ENTRY, side, {**CFG, "trail_tp_enabled": False}) == expected


@pytest.mark.parametrize("side,close", [("long", 1.05), ("short", 0.95)])
def test_fixed_tp_disabled_when_trailing_on(side, close):
    # Far past tp_pct: with trailing on, the ladder decides, not the fixed TP.
    assert fixed_exit(close, ENTRY, side, {**CFG, "trail_tp_enabled": True}) == (False, "")


@pytest.mark.parametrize("side,close", [("long", 0.99), ("short", 1.01)])
def test_stop_loss_still_applies_when_trailing_on(side, close):
    assert fixed_exit(close, ENTRY, side, {**CFG, "trail_tp_enabled": True}) == (True, "Stop Loss")


# --- separate first rung (trail_tp_start) vs fixed take-profit (tp_pct) ---------------

SPLIT = {"tp_pct": 0.02, "trail_tp_start": 0.002, "trail_tp_step": 0.001,
         "trail_tp_decay": 1.0, "sl_pct": 0.01}


def test_ladder_first_rung_is_trail_tp_start_not_tp_pct():
    state = initialize_trailing_state(SPLIT)
    assert state.next_target_pct == pytest.approx(0.002)
    feed(state, [1.0025])  # +0.25%: past the 0.2% rung, far below the 2% fixed TP
    assert state.locked_pct == pytest.approx(0.002)
    assert state.next_target_pct == pytest.approx(0.003)


def test_ladder_climbs_in_trail_tp_steps_from_its_start():
    state = initialize_trailing_state(SPLIT)
    feed(state, [1.0021, 1.0031, 1.0042])
    assert state.locked_pct == pytest.approx(0.004)


def test_fixed_take_profit_still_uses_tp_pct_when_ladder_off():
    off = {**SPLIT, "trail_tp_enabled": False}
    assert fixed_exit(1.0025, ENTRY, "long", off) == (False, "")      # 0.25%: not 2%
    assert fixed_exit(1.02, ENTRY, "long", off) == (True, "Take Profit")


def test_config_without_trail_tp_start_falls_back_to_tp_pct():
    old = {k: v for k, v in SPLIT.items() if k != "trail_tp_start"}
    assert initialize_trailing_state(old).next_target_pct == pytest.approx(0.02)


@pytest.mark.parametrize("bad", [0, -0.001])
def test_rejects_non_positive_trail_tp_start(bad):
    with pytest.raises(ValueError, match="trail_tp_start"):
        initialize_trailing_state({**SPLIT, "trail_tp_start": bad})
