"""Parameter sweep: search for better strategy settings, then try to disprove them.

    python -m research.sweep                 # every enabled pair
    python -m research.sweep --pair GBP_USD  # one pair (works even if disabled)
    python -m research.sweep --min-trades 20

Steps, per pair:
  1. Split the cached candles: first 70% in-sample, last 30% out-of-sample.
  2. Quarter-search the parameters in research/sweep_space.py on in-sample.
     Every evaluation is saved.
  3. Neighbor check: does the winner's score hold up at nearby values?
  4. Out-of-sample: re-run the top results AND your current settings on data
     the search never saw (indicators warmed up on the in-sample candles).
  5. Random-entry baseline: random entries with the same exit rules on the
     out-of-sample data. If random entries do as well, the entries aren't
     adding anything.

Results go to sweep_results/<time>_<PAIR>/ (git-ignored): evaluations.csv
(every request), out_of_sample.csv, random_baseline.csv and summary.md.

This is research on a short history. A winner here is a hypothesis to test
further (walk-forward, paper trading), not a reason to change live settings.
"""

from __future__ import annotations

import argparse
import logging
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import backtest
from market_data import load_candles
from research import sweep_space as space_cfg
from research.metrics import Metrics, compute_metrics
from research.search import QuarterSearch, clamp, neighbor_check
from settings import PAIR_CONFIG, enabled_pairs

logger = logging.getLogger(__name__)

RESULTS_DIR = Path("sweep_results")


@dataclass
class SweepConfig:
    """Everything the sweep needs, defaulting to research/sweep_space.py."""

    space: dict[str, tuple[int, int]]
    constraints: list
    per_trade_penalty: float
    win_fee_rate: float
    in_sample_fraction: float
    min_trades: int
    min_oos_trades: int
    top_k: int
    max_cycles: int
    neighbor_steps: tuple[int, ...]
    spike_ratio: float
    random_runs: int

    @classmethod
    def from_module(cls, **overrides: Any) -> SweepConfig:
        values = dict(
            space=space_cfg.SEARCH_SPACE,
            constraints=space_cfg.CONSTRAINTS,
            per_trade_penalty=space_cfg.PER_TRADE_PENALTY,
            win_fee_rate=space_cfg.WIN_FEE_RATE,
            in_sample_fraction=space_cfg.IN_SAMPLE_FRACTION,
            min_trades=space_cfg.MIN_TRADES,
            min_oos_trades=space_cfg.MIN_OOS_TRADES,
            top_k=space_cfg.TOP_K_OUT_OF_SAMPLE,
            max_cycles=space_cfg.MAX_CYCLES,
            neighbor_steps=space_cfg.NEIGHBOR_STEPS,
            spike_ratio=space_cfg.SPIKE_RATIO,
            random_runs=space_cfg.RANDOM_BASELINE_RUNS,
        )
        values.update({k: v for k, v in overrides.items() if v is not None})
        return cls(**values)


def split_point(df: pd.DataFrame, fraction: float) -> pd.Timestamp:
    """Timestamp of the first out-of-sample candle."""
    if not 0 < fraction < 1:
        raise ValueError(f"in-sample fraction must be between 0 and 1, got {fraction}")
    if len(df) < 2:
        raise ValueError("need at least 2 candles to split")
    return df.index[int(len(df) * fraction)]


def random_entry_fn(probability: float, seed: int):
    """Entry signal that randomly goes long or short with the given probability per bar."""
    rng = np.random.default_rng(seed)

    def entry(df, index, symbol, config):
        if rng.random() < probability:
            return "BUY" if rng.random() < 0.5 else "SELL"
        return "HOLD"

    return entry


class PairSweep:
    """Runs the full sweep for one pair."""

    def __init__(self, symbol: str, candles: pd.DataFrame, cfg: SweepConfig) -> None:
        self.symbol = symbol
        self.cfg = cfg
        self.candles = candles
        self.split = split_point(candles, cfg.in_sample_fraction)
        self.in_sample = candles[candles.index < self.split]
        # Sweep the pair even if it is disabled in settings (a disabled pair
        # opens no trades, which would make every result zero).
        self.base = {**PAIR_CONFIG[symbol], "enabled": True}
        self.default_params = {k: self.base[k] for k in cfg.space}

    # -- running backtests ----------------------------------------------------

    def _metrics(self, result) -> Metrics:
        return compute_metrics(result, backtest.INITIAL_BALANCE,
                               self.cfg.per_trade_penalty, self.cfg.win_fee_rate)

    def run_in_sample(self, params: dict[str, int]) -> Metrics:
        result = backtest.run_backtest({self.symbol: self.in_sample},
                                       configs={self.symbol: {**self.base, **params}})
        return self._metrics(result)

    def run_out_of_sample(self, params: dict[str, int], entry_signal_fn=None) -> Metrics:
        result = backtest.run_backtest({self.symbol: self.candles},
                                       configs={self.symbol: {**self.base, **params}},
                                       start_trading_at=self.split,
                                       entry_signal_fn=entry_signal_fn)
        return self._metrics(result)

    def _full_constraints(self):
        """Check rules against the pair's FULL settings plus the candidate.

        A rule like ema_short < ema_long must still work when only RSI
        parameters are being searched (EMA values then come from settings).
        """
        def bind(rule):
            return lambda params: rule({**self.base, **params})
        return [(name, bind(rule)) for name, rule in self.cfg.constraints]

    def _evaluate(self, params: dict[str, int]):
        m = self.run_in_sample(params)
        return m.score, m.n_trades, m.as_dict()

    # -- the steps ------------------------------------------------------------

    def run(self) -> dict[str, Any]:
        cfg = self.cfg
        logger.info("%s: %d candles, in-sample %s to %s, out-of-sample from %s",
                    self.symbol, len(self.candles), self.candles.index[0],
                    self.in_sample.index[-1], self.split)

        search = QuarterSearch(cfg.space, self._evaluate, cfg.min_trades,
                               self._full_constraints(), cfg.max_cycles)
        default_in = self.run_in_sample(self.default_params)
        start = {k: clamp(v, *cfg.space[k]) for k, v in self.default_params.items()}
        search.run(start)

        top = search.best(cfg.top_k)
        neighbors = neighbor_check(search, top[0].param_dict(), cfg.neighbor_steps,
                                   cfg.spike_ratio) if top else None

        oos_rows = [self._oos_row("your settings", self.default_params, default_in)]
        for rank, ev in enumerate(top, start=1):
            oos_rows.append(self._oos_row(f"in-sample #{rank}", ev.param_dict(),
                                          Metrics(**ev.extra)))

        # Random entries trade about as often as the winner, so the comparison
        # isn't skewed by trade costs (more trades = more costs).
        reference_trades = top[0].n_trades if top else default_in.n_trades
        baseline = self._random_baseline(reference_trades)
        return {
            "search": search, "top": top, "neighbors": neighbors,
            "default_in": default_in, "oos": pd.DataFrame(oos_rows), "baseline": baseline,
        }

    def _oos_row(self, label: str, params: dict[str, int], in_sample: Metrics) -> dict[str, Any]:
        out = self.run_out_of_sample(params)
        return {
            "label": label, **params,
            "in_score": in_sample.score, "in_trades": in_sample.n_trades,
            "oos_score": out.score, "oos_trades": out.n_trades,
            "oos_net_profit": out.net_profit, "oos_win_rate": out.win_rate,
            "oos_profit_factor": out.profit_factor, "oos_expectancy": out.expectancy,
            "oos_max_drawdown": out.max_drawdown,
        }

    def entry_probability(self, target_trades: int) -> float:
        """Per-candle entry chance giving about ``target_trades`` entries in-sample."""
        n_bars = max(len(self.in_sample), 1)
        return min(max(target_trades, 1) / n_bars, 0.5)

    def _random_baseline(self, target_trades: int) -> pd.DataFrame:
        """Random entries, same exits, default settings, out-of-sample data."""
        probability = self.entry_probability(target_trades)
        rows = []
        for seed in range(self.cfg.random_runs):
            m = self.run_out_of_sample(self.default_params, random_entry_fn(probability, seed))
            rows.append({"seed": seed, "oos_score": m.score, "oos_trades": m.n_trades,
                         "oos_net_profit": m.net_profit})
        return pd.DataFrame(rows)


# --- reporting -----------------------------------------------------------------

def _fmt(x: Any) -> str:
    if isinstance(x, float):
        if math.isnan(x):
            return "n/a"
        if math.isinf(x):
            return "inf"
        return f"{x:.2f}"
    return str(x)


def _table(df: pd.DataFrame) -> str:
    cols = list(df.columns)
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, row in df.iterrows():
        lines.append("| " + " | ".join(_fmt(row[c]) for c in cols) + " |")
    return "\n".join(lines)


def verdict_lines(oos: pd.DataFrame, baseline: pd.DataFrame, neighbors, cfg: SweepConfig,
                  n_evaluated: int, any_eligible: bool) -> list[str]:
    """Plain-language conclusions, written to be hard to over-read.

    Warnings come first; good news is only stated when nothing contradicts it.
    """
    lines = [f"- {n_evaluated} parameter sets evaluated. The best of many tries looks "
             "good partly by luck; judge it on the out-of-sample columns."]
    if not any_eligible:
        lines.append(f"- **No parameter set reached {cfg.min_trades} in-sample trades.** "
                     "Nothing is eligible to win; results are listed but cannot be trusted. "
                     "More data (run `python backtest.py --refresh` regularly) or wider "
                     "ranges would be needed.")
        return lines

    default, winner = oos.iloc[0], oos.iloc[1]
    problems = []

    if winner["oos_trades"] < cfg.min_oos_trades or default["oos_trades"] < cfg.min_oos_trades:
        problems.append(f"**Too few out-of-sample trades to judge** (winner "
                        f"{winner['oos_trades']}, your settings {default['oos_trades']}; "
                        f"need {cfg.min_oos_trades}).")
    if winner["oos_score"] <= 0:
        problems.append(f"**The winner lost money out-of-sample** (score "
                        f"{_fmt(winner['oos_score'])}). Not usable as it stands.")
    if winner["oos_score"] <= default["oos_score"]:
        problems.append(f"**The winner did NOT beat your settings out-of-sample** "
                        f"({_fmt(winner['oos_score'])} vs {_fmt(default['oos_score'])}): "
                        "its in-sample edge was most likely luck.")

    beat_share = float((baseline["oos_score"] >= winner["oos_score"]).mean()) if len(baseline) else 0.0
    if len(baseline) and beat_share >= 0.5:
        problems.append(f"**Random entries did as well or better in {beat_share:.0%} of "
                        f"{len(baseline)} runs** (same exits). No evidence the entry rules "
                        "add value over chance.")

    if neighbors and neighbors["spike"]:
        problems.append(f"**Spike warning:** the winner's neighbors score a median of "
                        f"{_fmt(neighbors['neighbor_median'])} vs its "
                        f"{_fmt(neighbors['winner_score'])}. A real edge usually holds up nearby.")
    neighbor_line = None
    if neighbors and not neighbors["spike"]:
        if neighbors["winner_score"] > 0:
            neighbor_line = (f"- Neighbor check: {neighbors['neighbors']} nearby settings score a "
                             f"median of {_fmt(neighbors['neighbor_median'])} vs the winner's "
                             f"{_fmt(neighbors['winner_score'])} (no spike).")
        else:
            neighbor_line = ("- Neighbor check not meaningful: the winner's in-sample score "
                             "is not positive.")

    at_edge = [f"{k} ({winner[k]})" for k, (lo, hi) in cfg.space.items()
               if k in winner and winner[k] in (lo, hi)]
    if at_edge:
        problems.append("Winner sits at the edge of its range for: " + ", ".join(at_edge)
                        + ". The best value may lie outside the range you allowed.")

    lines += [f"- {p}" for p in problems]
    if not problems:
        lines.append(f"- The winner beat your settings out-of-sample "
                     f"({_fmt(winner['oos_score'])} vs {_fmt(default['oos_score'])}), held up "
                     f"at nearby values, and beat {1 - beat_share:.0%} of random-entry runs. "
                     "Worth testing further (walk-forward, paper trading); not yet a reason "
                     "to change live settings.")
    if neighbor_line:
        lines.append(neighbor_line)
    if len(baseline):
        lines.append(f"- Random-entry baseline (trading about as often as the winner): median "
                     f"out-of-sample score {_fmt(float(baseline['oos_score'].median()))} over "
                     f"{len(baseline)} runs.")
    return lines


def write_report(symbol: str, sweep: PairSweep, out: dict[str, Any], folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    search: QuarterSearch = out["search"]
    pd.DataFrame(search.log).to_csv(folder / "evaluations.csv", index=False)
    out["oos"].to_csv(folder / "out_of_sample.csv", index=False)
    out["baseline"].to_csv(folder / "random_baseline.csv", index=False)

    cfg = sweep.cfg
    lines = [
        f"# Parameter sweep: {symbol}",
        "",
        f"- Candles: {len(sweep.candles)} ({sweep.candles.index[0]} to {sweep.candles.index[-1]})",
        f"- In-sample: before {sweep.split} ({len(sweep.in_sample)} candles); out-of-sample: after",
        f"- Score = net profit - ${cfg.per_trade_penalty:.2f} per trade - "
        f"{cfg.win_fee_rate:.0%} of winning trades. Eligible: >= {cfg.min_trades} in-sample trades.",
        f"- Searched: " + ", ".join(f"{k} {lo}-{hi}" for k, (lo, hi) in cfg.space.items()),
        f"- Simulated costs per fill: half of {sweep.base.get('spread_pips', 0)} pips spread + "
        f"{sweep.base.get('slippage_pips', 0)} pips slippage (placeholders until measured "
        "from real fills).",
        "",
        "## Verdict",
        *verdict_lines(out["oos"], out["baseline"], out["neighbors"], cfg,
                       len(search.cache), bool(out["top"])),
        "",
        "## Your settings vs the top in-sample results",
        _table(out["oos"]),
        "",
        "All evaluations (including skipped and ineligible ones): `evaluations.csv`.",
        "",
        "_Research on a short history. A winner is a hypothesis to test further "
        "(walk-forward, paper trading), not a reason to change live settings._",
    ]
    path = folder / "summary.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Search strategy parameters (research only)")
    parser.add_argument("--pair", help="sweep one pair (default: all enabled pairs)")
    parser.add_argument("--min-trades", type=int, help="override MIN_TRADES")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("backtest").setLevel(logging.ERROR)  # hide per-run "still open" notes

    pairs = [args.pair] if args.pair else enabled_pairs()
    unknown = [p for p in pairs if p not in PAIR_CONFIG]
    if unknown:
        parser.error(f"not in settings.PAIR_CONFIG: {unknown}")

    cfg = SweepConfig.from_module(min_trades=args.min_trades)
    stamp = pd.Timestamp.now().strftime("%Y%m%d_%H%M%S")
    for symbol in pairs:
        sweep = PairSweep(symbol, load_candles(symbol), cfg)
        out = sweep.run()
        path = write_report(symbol, sweep, out, RESULTS_DIR / f"{stamp}_{symbol}")
        print(path.read_text(encoding="utf-8"))
        print(f"\nFull results: {path.parent}")


if __name__ == "__main__":
    main()
