"""Tests for the quarter search, using math functions with known answers."""

import pytest

from research.search import QuarterSearch, clamp, neighbor_check, quarters


def counting(fn, trades=100):
    """Wrap a score function as an evaluator and count real evaluations."""
    calls = []

    def evaluate(params):
        calls.append(dict(params))
        return fn(params), trades if not callable(trades) else trades(params), {}

    return evaluate, calls


# --- quarters ---------------------------------------------------------------------

@pytest.mark.parametrize(("lo", "hi"), [(10, 34), (56, 90), (5, 20), (21, 100), (0, 4)])
def test_quarters_cover_the_whole_range(lo, hi):
    qs = quarters(lo, hi)
    assert qs[0][0] == lo and qs[-1][1] == hi
    assert all(a <= b for a, b in qs)
    assert all(qs[i][1] == qs[i + 1][0] for i in range(len(qs) - 1))  # contiguous


def test_quarters_of_a_tiny_range_have_no_duplicates():
    assert len(set(quarters(3, 4))) == len(quarters(3, 4))


def test_clamp():
    assert clamp(45, 10, 34) == 34 and clamp(5, 10, 34) == 10 and clamp(20, 10, 34) == 20


# --- finding known optima ---------------------------------------------------------------

@pytest.mark.parametrize("target", [10, 11, 23, 33, 34])
def test_finds_the_peak_of_a_single_hill(target):
    evaluate, _ = counting(lambda p: -abs(p["x"] - target))
    search = QuarterSearch({"x": (10, 34)}, evaluate, min_trades=1)
    assert search.run({"x": 20})["x"] == target


def test_finds_peak_of_two_parameters():
    evaluate, _ = counting(lambda p: -(p["a"] - 23) ** 2 - (p["b"] - 61) ** 2)
    search = QuarterSearch({"a": (10, 34), "b": (21, 100)}, evaluate, min_trades=1)
    assert search.run({"a": 30, "b": 26}) == {"a": 23, "b": 61}


def test_uses_far_fewer_runs_than_trying_everything():
    evaluate, calls = counting(lambda p: -abs(p["a"] - 23) - abs(p["b"] - 61))
    QuarterSearch({"a": (10, 34), "b": (21, 100)}, evaluate, min_trades=1).run({"a": 30, "b": 26})
    assert len(calls) < 0.1 * (25 * 80)


def test_start_outside_the_range_is_clamped():
    # Your settings (rsi_down=45) lie outside 10-34; the search starts at 34.
    evaluate, calls = counting(lambda p: -abs(p["x"] - 12))
    search = QuarterSearch({"x": (10, 34)}, evaluate, min_trades=1)
    assert search.run({"x": 45})["x"] == 12
    assert calls[0] == {"x": 34}
    assert all(10 <= c["x"] <= 34 for c in calls)


def test_parameters_outside_the_space_are_left_alone():
    evaluate, _ = counting(lambda p: -abs(p["x"] - 12))
    out = QuarterSearch({"x": (10, 34)}, evaluate, min_trades=1).run({"x": 20, "sl": 5})
    assert out["sl"] == 5


# --- guardrails ------------------------------------------------------------------

def test_ineligible_results_never_win():
    # x=30 scores best but has too few trades.
    evaluate, _ = counting(lambda p: 1000 if p["x"] == 30 else -abs(p["x"] - 15),
                           trades=lambda p: 5 if p["x"] == 30 else 50)
    search = QuarterSearch({"x": (10, 34)}, evaluate, min_trades=30)
    assert search.run({"x": 20})["x"] != 30
    assert all(e.eligible for e in search.best(5))


def test_nothing_eligible_keeps_the_start_and_best_is_empty():
    evaluate, _ = counting(lambda p: p["x"], trades=3)
    search = QuarterSearch({"x": (10, 34)}, evaluate, min_trades=30)
    assert search.run({"x": 20}) == {"x": 20}
    assert search.best() == []


def test_constraints_skip_without_evaluating():
    evaluate, calls = counting(lambda p: -abs(p["short"] - 25))
    search = QuarterSearch({"short": (5, 40)}, evaluate, min_trades=1,
                           constraints=[("short < long", lambda p: p["short"] < p["long"])])
    best = search.run({"short": 10, "long": 26})
    assert all(c["short"] < 26 for c in calls)
    assert best["short"] == 25
    assert any(r["status"].startswith("skipped") for r in search.log)


def test_each_parameter_set_is_evaluated_once_but_every_request_is_logged():
    evaluate, calls = counting(lambda p: -abs(p["x"] - 20))
    search = QuarterSearch({"x": (10, 34)}, evaluate, min_trades=1, max_cycles=3)
    search.run({"x": 20})
    keys = [tuple(sorted(c.items())) for c in calls]
    assert len(keys) == len(set(keys))
    assert len(search.log) > len(calls)
    assert any(r["status"] == "cached" for r in search.log)


def test_rejects_inverted_range():
    with pytest.raises(ValueError):
        QuarterSearch({"x": (34, 10)}, lambda p: (0, 0, {}), min_trades=1)


# --- neighbor check ----------------------------------------------------------------

def test_neighbor_check_flags_a_lone_spike():
    evaluate, _ = counting(lambda p: 100 if p["x"] == 20 else 1)
    search = QuarterSearch({"x": (10, 34)}, evaluate, min_trades=1)
    report = neighbor_check(search, {"x": 20}, steps=(1, 2), spike_ratio=0.5)
    assert report["spike"] is True and report["neighbors"] == 4


def test_neighbor_check_passes_a_plateau():
    evaluate, _ = counting(lambda p: 100 - abs(p["x"] - 20))
    search = QuarterSearch({"x": (10, 34)}, evaluate, min_trades=1)
    assert neighbor_check(search, {"x": 20}, steps=(1, 2), spike_ratio=0.5)["spike"] is False


def test_neighbor_check_stays_inside_the_range():
    evaluate, calls = counting(lambda p: 1)
    search = QuarterSearch({"x": (10, 34)}, evaluate, min_trades=1)
    neighbor_check(search, {"x": 34}, steps=(1, 2), spike_ratio=0.5)
    assert max(c["x"] for c in calls) == 34


def test_quarter_with_invalid_middle_is_still_explored():
    # Range 5-40, rule short < 26. The quarter 22-31 has its middle (26)
    # invalid but contains the best value, 25.
    evaluate, _ = counting(lambda p: -abs(p["short"] - 25))
    search = QuarterSearch({"short": (5, 40)}, evaluate, min_trades=1,
                           constraints=[("short < 26", lambda p: p["short"] < 26)])
    assert search.run({"short": 10})["short"] == 25


def test_quarter_with_no_valid_value_is_skipped_and_logged():
    evaluate, calls = counting(lambda p: -abs(p["x"] - 12))
    search = QuarterSearch({"x": (10, 34)}, evaluate, min_trades=1,
                           constraints=[("x < 20", lambda p: p["x"] < 20)])
    assert search.run({"x": 15})["x"] == 12
    assert all(c["x"] < 20 for c in calls)
    assert any("no valid value" in r["status"] for r in search.log)
