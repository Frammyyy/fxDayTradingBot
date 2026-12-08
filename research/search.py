"""Quarter search: the parameter-search algorithm, independent of trading.

For one parameter with range [lo, hi]:
    1. Split [lo, hi] into 4 quarters and evaluate the middle of each,
       keeping every other parameter at its current value.
    2. Every result is recorded (the user reviews all of them).
    3. Continue inside the best-scoring quarter among ELIGIBLE results
       (enough trades). Stop when the interval is 3 or fewer values wide,
       after evaluating each of them.
    4. The parameter takes the best eligible value seen for it.
Parameters are searched one at a time, cycling until a full pass changes
nothing (or max_cycles).

The evaluate function is injected, so the algorithm is tested on simple
math functions with known answers.

Caveat: this assumes the score changes fairly smoothly with each parameter.
Backtest scores are noisy, so the result must be checked out-of-sample.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

Params = dict[str, int]
Constraint = tuple[str, Callable[[dict[str, Any]], bool]]


@dataclass(frozen=True)
class Evaluation:
    """Result of evaluating one parameter set."""

    params: tuple[tuple[str, int], ...]  # sorted items, hashable
    score: float
    n_trades: int
    eligible: bool
    extra: dict[str, Any] = field(default_factory=dict, compare=False, hash=False)

    def param_dict(self) -> Params:
        return dict(self.params)


Evaluator = Callable[[Params], tuple[float, int, dict[str, Any]]]


def quarters(lo: int, hi: int) -> list[tuple[int, int]]:
    """Split the integer range [lo, hi] into 4 contiguous sub-ranges.

    Boundaries are shared (a quarter's hi is the next one's lo), so together
    they always cover the whole range. Duplicate quarters are removed.
    """
    width = (hi - lo) / 4
    edges = [round(lo + k * width) for k in range(5)]
    edges[0], edges[-1] = lo, hi
    out: list[tuple[int, int]] = []
    for a, b in zip(edges, edges[1:]):
        if (a, b) not in out:
            out.append((a, b))
    return out


def clamp(value: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, value))


class QuarterSearch:
    """Runs the search and keeps a log of every evaluation request."""

    def __init__(
        self,
        space: dict[str, tuple[int, int]],
        evaluate: Evaluator,
        min_trades: int,
        constraints: list[Constraint] | None = None,
        max_cycles: int = 3,
    ) -> None:
        for name, (lo, hi) in space.items():
            if lo > hi:
                raise ValueError(f"{name}: low {lo} > high {hi}")
        self.space = space
        self._evaluate = evaluate
        self.min_trades = min_trades
        self.constraints = constraints or []
        self.max_cycles = max_cycles
        self.cache: dict[tuple[tuple[str, int], ...], Evaluation] = {}
        self.log: list[dict[str, Any]] = []  # every request, in order, incl. skips and cache hits

    # -- evaluation ---------------------------------------------------------

    def violated(self, params: Params) -> list[str]:
        return [name for name, rule in self.constraints if not rule(params)]

    def evaluate(self, params: Params, context: dict[str, Any]) -> Evaluation | None:
        """Evaluate once per unique parameter set; log every request."""
        broken = self.violated(params)
        if broken:
            self.log.append({**context, **params, "status": "skipped: " + ", ".join(broken)})
            return None
        key = tuple(sorted(params.items()))
        cached = key in self.cache
        if not cached:
            score, n_trades, extra = self._evaluate(dict(params))
            self.cache[key] = Evaluation(key, score, n_trades, n_trades >= self.min_trades, extra)
        ev = self.cache[key]
        self.log.append({
            **context, **params, "score": ev.score, "n_trades": ev.n_trades,
            "eligible": ev.eligible, "status": "cached" if cached else "evaluated",
            **{k: v for k, v in ev.extra.items() if isinstance(v, (int, float, str, bool))},
        })
        return ev

    # -- search -------------------------------------------------------------

    def _valid_point(self, name: str, current: Params, q_lo: int, q_hi: int) -> int | None:
        """The quarter's middle value, or the nearest one to it that obeys
        the constraints. None if no value in the quarter is valid.

        Without this, a quarter whose exact middle breaks a rule would never
        be explored, even if most of it is valid.
        """
        mid = (q_lo + q_hi) // 2
        for offset in range(0, q_hi - q_lo + 1):
            for value in (mid - offset, mid + offset):
                if q_lo <= value <= q_hi and not self.violated({**current, name: value}):
                    return value
        return None

    def search_param(self, name: str, current: Params, cycle: int) -> Params:
        """Quarter-search one parameter; return params with its best value."""
        lo, hi = self.space[name]
        best = self.evaluate(current, {"cycle": cycle, "param": name, "round": 0,
                                       "interval": f"{current[name]} (current)"})
        rnd = 0
        while True:
            rnd += 1
            interval = f"{lo}-{hi}"
            if hi - lo <= 3:
                candidates = [(v, v) for v in range(lo, hi + 1)]
            else:
                candidates = quarters(lo, hi)

            round_best: tuple[Evaluation, tuple[int, int]] | None = None
            for q_lo, q_hi in candidates:
                value = self._valid_point(name, current, q_lo, q_hi)
                if value is None:
                    self.log.append({"cycle": cycle, "param": name, "round": rnd,
                                     "interval": interval, **current, name: f"{q_lo}-{q_hi}",
                                     "status": "skipped: no valid value in quarter"})
                    continue
                ev = self.evaluate({**current, name: value},
                                   {"cycle": cycle, "param": name, "round": rnd, "interval": interval})
                if ev is None or not ev.eligible:
                    continue
                if round_best is None or ev.score > round_best[0].score:
                    round_best = (ev, (q_lo, q_hi))
                if best is None or not best.eligible or ev.score > best.score:
                    best = ev

            if round_best is None or hi - lo <= 3:
                break
            new_lo, new_hi = round_best[1]
            if (new_lo, new_hi) == (lo, hi):
                break
            lo, hi = new_lo, new_hi

        if best is None or not best.eligible:
            return current
        return {**current, name: best.param_dict()[name]}

    def run(self, start: Params) -> Params:
        """Search every parameter in turn until nothing improves.

        ``start`` values outside the space are clamped into it first.
        """
        current = {k: clamp(v, *self.space[k]) if k in self.space else v for k, v in start.items()}
        for cycle in range(1, self.max_cycles + 1):
            before = dict(current)
            for name in self.space:
                current = self.search_param(name, current, cycle)
            logger.info("Cycle %d done: %s", cycle, {k: current[k] for k in self.space})
            if current == before:
                break
        return current

    def best(self, k: int = 1) -> list[Evaluation]:
        """Top k eligible evaluations by score."""
        eligible = [e for e in self.cache.values() if e.eligible]
        return sorted(eligible, key=lambda e: e.score, reverse=True)[:k]


def neighbor_check(
    search: QuarterSearch,
    winner: Params,
    steps: tuple[int, ...],
    spike_ratio: float,
) -> dict[str, Any]:
    """Score the winner's neighbors (each parameter +/- each step, one at a time).

    A real edge should hold up nearby. Flags a "spike" when the neighbors'
    median score is below ``spike_ratio`` of the winner's (for a positive
    winner score).
    """
    winner_ev = search.evaluate(winner, {"cycle": "neighbors", "param": "-", "round": 0,
                                         "interval": "winner"})
    scores = []
    for name, (lo, hi) in search.space.items():
        for step in steps:
            for value in (winner[name] - step, winner[name] + step):
                if lo <= value <= hi:
                    ev = search.evaluate({**winner, name: value},
                                         {"cycle": "neighbors", "param": name, "round": step,
                                          "interval": f"{winner[name]}{value - winner[name]:+d}"})
                    if ev is not None:
                        scores.append(ev.score)
    scores.sort()
    median = scores[len(scores) // 2] if scores else float("nan")
    winner_score = winner_ev.score if winner_ev else float("nan")
    spike = bool(scores) and winner_score > 0 and median < spike_ratio * winner_score
    return {
        "winner_score": winner_score,
        "neighbors": len(scores),
        "neighbor_median": median,
        "neighbor_min": scores[0] if scores else float("nan"),
        "spike": spike,
    }
