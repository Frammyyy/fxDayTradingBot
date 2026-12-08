"""End-to-end tests for research.sweep, plus the backtest/strategy hooks it relies on."""

import numpy as np
import pandas as pd
import pytest

import backtest
from research import sweep
from research.sweep import PairSweep, SweepConfig, random_entry_fn, split_point, verdict_lines
from settings import PAIR_CONFIG
from STRATS import engine, strat

SYMBOL = "EUR_USD"


def walk(seed=0, n=3000, vol=0.0015):
    rng = np.random.default_rng(seed)
    prices = 1.10 * np.exp(np.cumsum(rng.normal(0, vol, n)))
    idx = pd.date_range("2026-11-02 00:00", periods=n, freq="5min", tz="UTC")
    return pd.DataFrame({"Close": prices}, index=idx)


def small_cfg(**overrides):
    base = dict(space={"rsi_down": (30, 44), "rsi_up": (56, 70)}, min_trades=5, min_oos_trades=3,
                top_k=3, max_cycles=1, random_runs=4)
    base.update(overrides)
    return SweepConfig.from_module(**base)


# --- strategy and backtest hooks ------------------------------------------------------

def test_strategy_uses_passed_config_not_settings():
    df = walk(n=200)
    a = strat.calculate_indicators(df.copy(), SYMBOL, {**PAIR_CONFIG[SYMBOL], "rsi_period": 7})
    b = strat.calculate_indicators(df.copy(), SYMBOL, {**PAIR_CONFIG[SYMBOL], "rsi_period": 28})
    assert not a["RSI"].equals(b["RSI"])


def test_strategy_without_config_still_reads_settings():
    df = walk(n=200)
    implicit = strat.calculate_indicators(df.copy(), SYMBOL)
    explicit = strat.calculate_indicators(df.copy(), SYMBOL, PAIR_CONFIG[SYMBOL])
    pd.testing.assert_frame_equal(implicit, explicit)


def test_backtest_config_override_changes_trades():
    df = walk(1)
    normal = backtest.run_backtest({SYMBOL: df})
    strict = backtest.run_backtest({SYMBOL: df},
                                   configs={SYMBOL: {**PAIR_CONFIG[SYMBOL], "rsi_down": 15, "rsi_up": 85}})
    assert len(strict.trades) < len(normal.trades)


def test_backtest_config_override_does_not_touch_settings():
    before = dict(PAIR_CONFIG[SYMBOL])
    backtest.run_backtest({SYMBOL: walk(n=300)}, configs={SYMBOL: {**before, "rsi_up": 80}})
    assert PAIR_CONFIG[SYMBOL] == before


def test_start_trading_at_makes_no_trades_before_it():
    df = walk(1)
    start = df.index[2000]
    trades = backtest.run_backtest({SYMBOL: df}, start_trading_at=start).trades
    assert trades and all(t["Date"] >= start for t in trades)


def test_entry_signal_override_is_used_but_exits_are_not_replaced(monkeypatch):
    calls = []

    def always_buy(df, i, s, config):
        calls.append(i)
        return "BUY"

    cfg = {**PAIR_CONFIG[SYMBOL], "sl_pct": 0.001, "tp_pct": 0.001}
    result = backtest.run_backtest({SYMBOL: walk(n=400)}, configs={SYMBOL: cfg},
                                   entry_signal_fn=always_buy)
    assert calls
    reasons = {t["Reason"] for t in result.trades if "Profit" in t}
    assert reasons <= {"Stop Loss", "Take Profit", "RSI Reversal"}


def test_random_entries_are_reproducible_per_seed():
    df = walk(n=200)

    def signals(seed):
        fn = random_entry_fn(0.3, seed)  # one generator per run, not per candle
        return [fn(df, i, SYMBOL, {}) for i in range(200)]

    a, b, c = signals(7), signals(7), signals(8)
    assert a == b and a != c
    assert 0.15 < sum(x != "HOLD" for x in a) / len(a) < 0.45  # ~30% entries


# --- split -----------------------------------------------------------------------------

def test_split_point_is_at_the_fraction():
    df = walk(n=1000)
    assert split_point(df, 0.7) == df.index[700]


@pytest.mark.parametrize("fraction", [0, 1, -0.1, 1.5])
def test_split_point_rejects_bad_fractions(fraction):
    with pytest.raises(ValueError):
        split_point(walk(n=100), fraction)


def test_in_sample_never_sees_out_of_sample_candles():
    sw = PairSweep(SYMBOL, walk(), small_cfg())
    assert sw.in_sample.index.max() < sw.split
    assert len(sw.in_sample) == int(len(sw.candles) * 0.7)


# --- full run --------------------------------------------------------------------------

def test_full_sweep_writes_all_outputs(tmp_path):
    sw = PairSweep(SYMBOL, walk(), small_cfg())
    out = sw.run()
    path = sweep.write_report(SYMBOL, sw, out, tmp_path)

    for name in ("evaluations.csv", "out_of_sample.csv", "random_baseline.csv", "summary.md"):
        assert (tmp_path / name).exists()
    oos = pd.read_csv(tmp_path / "out_of_sample.csv")
    assert oos["label"].iloc[0] == "your settings"
    assert oos["rsi_down"].iloc[0] == PAIR_CONFIG[SYMBOL]["rsi_down"]  # default, not clamped
    assert len(pd.read_csv(tmp_path / "random_baseline.csv")) == 4
    assert "## Verdict" in path.read_text(encoding="utf-8")


def test_sweep_never_changes_settings():
    before = {k: dict(v) for k, v in PAIR_CONFIG.items()}
    PairSweep(SYMBOL, walk(), small_cfg()).run()
    assert {k: dict(v) for k, v in PAIR_CONFIG.items()} == before


def test_disabled_pair_can_still_be_swept(monkeypatch):
    monkeypatch.setitem(PAIR_CONFIG[SYMBOL], "enabled", False)
    out = PairSweep(SYMBOL, walk(), small_cfg()).run()
    assert out["default_in"].n_trades > 0


def test_every_evaluated_point_respects_the_ranges(tmp_path):
    out = PairSweep(SYMBOL, walk(), small_cfg()).run()
    log = pd.DataFrame(out["search"].log)
    searched = log[log["cycle"] != "neighbors"]
    assert searched["rsi_down"].between(30, 44).all()
    assert searched["rsi_up"].between(56, 70).all()


# --- verdict wording ----------------------------------------------------------------

def oos_frame(default_score, winner_score, trades=50, winner=None):
    return pd.DataFrame([
        {"label": "your settings", "rsi_down": 45, "rsi_up": 55,
         "oos_score": default_score, "oos_trades": trades},
        {"label": "in-sample #1", "rsi_down": (winner or {}).get("rsi_down", 25),
         "rsi_up": (winner or {}).get("rsi_up", 70), "oos_score": winner_score, "oos_trades": trades},
    ])


def text(lines):
    return "\n".join(lines)


CFG = small_cfg(space={"rsi_down": (10, 34), "rsi_up": (56, 90)})
CALM_BASELINE = pd.DataFrame({"oos_score": [-50.0] * 10})
NO_SPIKE = {"spike": False, "neighbors": 4, "neighbor_median": 9.0, "winner_score": 10.0}


def test_losing_winner_is_never_reported_as_good_news():
    # The smoke-run case: winner "beats" your settings, but both lose money.
    lines = verdict_lines(oos_frame(-131.6, -85.4), CALM_BASELINE, NO_SPIKE, CFG, 47, True)
    assert "lost money out-of-sample" in text(lines)
    assert "Worth testing further" not in text(lines)


def test_random_entries_matching_the_winner_are_flagged():
    random_beats = pd.DataFrame({"oos_score": [20.0] * 7 + [-5.0] * 3})
    lines = verdict_lines(oos_frame(5, 10), random_beats, NO_SPIKE, CFG, 47, True)
    assert "Random entries did as well or better in 70%" in text(lines)
    assert "Worth testing further" not in text(lines)


def test_winner_at_range_edge_is_flagged():
    lines = verdict_lines(oos_frame(5, 10, winner={"rsi_down": 34, "rsi_up": 56}),
                          CALM_BASELINE, NO_SPIKE, CFG, 47, True)
    assert "edge of its range for: rsi_down (34), rsi_up (56)" in text(lines)


def test_good_news_only_when_nothing_contradicts_it():
    lines = verdict_lines(oos_frame(5, 10), CALM_BASELINE, NO_SPIKE, CFG, 47, True)
    assert "Worth testing further" in text(lines)
    assert "**" not in text(lines)  # no bold warnings


def test_too_few_out_of_sample_trades_is_flagged():
    lines = verdict_lines(oos_frame(5, 10, trades=2), CALM_BASELINE, NO_SPIKE, CFG, 47, True)
    assert "Too few out-of-sample trades" in text(lines)


def test_nothing_eligible_says_so():
    lines = verdict_lines(oos_frame(5, 10).iloc[:1], CALM_BASELINE, None, CFG, 47, False)
    assert "No parameter set reached" in text(lines)


def test_constraint_on_an_unsearched_parameter_uses_settings_values():
    # Searching only RSI: "ema_short < ema_long" must read EMA from settings
    # instead of crashing with KeyError.
    sw = PairSweep(SYMBOL, walk(), small_cfg())
    rules = sw._full_constraints()
    assert all(rule({"rsi_down": 30, "rsi_up": 60}) for _, rule in rules)


def test_out_of_sample_check_only_trades_after_the_split():
    # Guards the most important leak: if the "unseen data" check also traded
    # on in-sample candles, its results would look better than they are.
    sw = PairSweep(SYMBOL, walk(1), small_cfg())
    params = sw.default_params
    full = backtest.run_backtest({SYMBOL: sw.candles}, configs={SYMBOL: {**sw.base, **params}})
    after = backtest.run_backtest({SYMBOL: sw.candles}, configs={SYMBOL: {**sw.base, **params}},
                                  start_trading_at=sw.split)
    closed_after = sum("Profit" in t for t in after.trades)
    closed_full = sum("Profit" in t for t in full.trades)
    assert closed_after < closed_full  # the scenario has trades on both sides of the split
    assert sw.run_out_of_sample(params).n_trades == closed_after


def test_in_sample_search_only_sees_in_sample_candles(monkeypatch):
    sw = PairSweep(SYMBOL, walk(1), small_cfg())
    seen = []
    real = backtest.run_backtest

    def spy(data, **kwargs):
        seen.append(data[SYMBOL].index.max())
        return real(data, **kwargs)

    monkeypatch.setattr(backtest, "run_backtest", spy)
    sw.run_in_sample(sw.default_params)
    assert seen and all(t < sw.split for t in seen)



def test_neighbor_result_is_always_shown():
    lines = verdict_lines(oos_frame(5, 10), CALM_BASELINE, NO_SPIKE, CFG, 47, True)
    assert "Neighbor check: 4 nearby settings" in text(lines)


def test_neighbor_check_on_a_losing_winner_says_not_meaningful():
    losing = {"spike": False, "neighbors": 4, "neighbor_median": -9.0, "winner_score": -3.0}
    lines = verdict_lines(oos_frame(-5, -1), CALM_BASELINE, losing, CFG, 47, True)
    assert "Neighbor check not meaningful" in text(lines)


def test_random_baseline_trades_about_as_often_as_the_winner(monkeypatch):
    sw = PairSweep(SYMBOL, walk(), small_cfg())
    seen = []
    real = sw._random_baseline
    monkeypatch.setattr(sw, "_random_baseline", lambda n, **kw: seen.append(n) or real(n, **kw))
    out = sw.run()
    assert out["top"], "scenario should have an eligible winner"
    assert seen == [out["top"][0].n_trades]
    assert sw.entry_probability(out["top"][0].n_trades) == pytest.approx(
        out["top"][0].n_trades / len(sw.in_sample))


def test_summary_states_the_cost_assumptions(tmp_path):
    sw = PairSweep(SYMBOL, walk(), small_cfg())
    path = sweep.write_report(SYMBOL, sw, sw.run(), tmp_path)
    assert "pips spread" in path.read_text(encoding="utf-8")


# --- fixed take-profit vs ladder ------------------------------------------------------

@pytest.fixture
def reachable_ladder(monkeypatch):
    """A first rung low enough that this random walk reaches it."""
    monkeypatch.setitem(PAIR_CONFIG[SYMBOL], "trail_tp_start", 0.002)
    monkeypatch.setitem(PAIR_CONFIG[SYMBOL], "trail_tp_step", 0.001)


def test_config_forces_the_variant_regardless_of_settings(monkeypatch):
    monkeypatch.setitem(PAIR_CONFIG[SYMBOL], "trail_tp_enabled", True)
    sw = PairSweep(SYMBOL, walk(), small_cfg())
    assert sw.config_for({}, ladder=False)["trail_tp_enabled"] is False
    assert sw.config_for({}, ladder=True)["trail_tp_enabled"] is True


def test_every_evaluation_records_both_variants(reachable_ladder):
    out = PairSweep(SYMBOL, walk(), small_cfg()).run()
    log = pd.DataFrame(out["search"].log)
    done = log[log["status"] == "evaluated"]
    for col in ("fixed_score", "ladder_score", "fixed_n_trades", "ladder_n_trades",
                "fixed_take_profit_n", "ladder_ladder_n", "ranked_variant"):
        assert done[col].notna().all(), col
    # The ladder replaces the fixed take-profit: it never has take-profit exits.
    assert (done["ladder_take_profit_n"] == 0).all()
    assert done["ladder_ladder_n"].sum() > 0


@pytest.mark.parametrize("rank_by", ["fixed", "ladder", "best"])
def test_rank_by_chooses_the_score(reachable_ladder, rank_by):
    sw = PairSweep(SYMBOL, walk(), small_cfg(rank_by=rank_by))
    score, n_trades, extra = sw._evaluate(sw.default_params)
    expected = (max(("fixed", "ladder"), key=lambda v: extra[f"{v}_score"])
                if rank_by == "best" else rank_by)
    assert extra["ranked_variant"] == expected
    assert score == extra[f"{expected}_score"]
    assert n_trades == extra[f"{expected}_n_trades"]


def test_rank_by_rejects_unknown_value():
    with pytest.raises(ValueError):
        small_cfg(rank_by="ladderr")


def test_out_of_sample_trades_add_up_to_each_rows_net_profit(reachable_ladder, tmp_path):
    sw = PairSweep(SYMBOL, walk(), small_cfg())
    out = sw.run()
    trades, oos = out["trades"], out["oos"]
    assert set(trades["variant"]) == {"fixed", "ladder"}
    for _, row in oos.iterrows():
        for variant in ("fixed", "ladder"):
            mine = trades[(trades["label"] == row["label"]) & (trades["variant"] == variant)]
            assert len(mine) == row[f"{variant}_trades"]
            assert mine["profit"].sum() == pytest.approx(row[f"{variant}_net_profit"])
    sweep.write_report(SYMBOL, sw, out, tmp_path)
    saved = pd.read_csv(tmp_path / "out_of_sample_trades.csv")
    assert {"entry_time", "exit_time", "profit", "exit_type", "variant"} <= set(saved.columns)


def test_your_settings_are_judged_in_the_winners_variant(reachable_ladder):
    out = PairSweep(SYMBOL, walk(), small_cfg()).run()
    oos = out["oos"]
    assert oos.iloc[0]["variant"] == out["winner_variant"] == oos.iloc[1]["variant"]
    v = out["winner_variant"]
    assert oos.iloc[0]["oos_score"] == oos.iloc[0][f"{v}_score"]


def test_report_warns_when_the_ladder_never_triggers(monkeypatch, tmp_path):
    monkeypatch.setitem(PAIR_CONFIG[SYMBOL], "trail_tp_start", 0.5)  # 50%: never reached
    sw = PairSweep(SYMBOL, walk(), small_cfg())
    text_ = sweep.write_report(SYMBOL, sw, sw.run(), tmp_path).read_text(encoding="utf-8")
    assert "The ladder never triggered in any run" in text_
    assert "## Fixed take-profit vs ladder" in text_


def test_report_has_no_never_triggered_warning_when_it_did(reachable_ladder, tmp_path):
    sw = PairSweep(SYMBOL, walk(), small_cfg())
    text_ = sweep.write_report(SYMBOL, sw, sw.run(), tmp_path).read_text(encoding="utf-8")
    assert "never triggered in any run" not in text_
