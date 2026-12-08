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
from research.metrics import EXIT_TYPES, Metrics, compute_metrics, exit_breakdown, trade_rows
from research.search import QuarterSearch, clamp, neighbor_check
from settings import PAIR_CONFIG, enabled_pairs

logger = logging.getLogger(__name__)

RESULTS_DIR = Path("sweep_results")

# Every parameter set runs in both variants: (name, trail_tp_enabled).
VARIANTS: tuple[tuple[str, bool], ...] = (("fixed", False), ("ladder", True))
RANK_CHOICES = ("fixed", "ladder", "best")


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
    rank_by: str = "best"

    def __post_init__(self) -> None:
        if self.rank_by not in RANK_CHOICES:
            raise ValueError(f"rank_by must be one of {RANK_CHOICES}, got {self.rank_by!r}")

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
            rank_by=getattr(space_cfg, "RANK_BY", "best"),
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

    def config_for(self, params: dict[str, int], ladder: bool) -> dict[str, Any]:
        """The pair's settings with candidate params and the ladder forced on/off."""
        return {**self.base, **params, "trail_tp_enabled": ladder}

    def _metrics(self, result) -> Metrics:
        return compute_metrics(result, backtest.INITIAL_BALANCE,
                               self.cfg.per_trade_penalty, self.cfg.win_fee_rate)

    def backtest_in_sample(self, params: dict[str, int], ladder: bool = False):
        return backtest.run_backtest({self.symbol: self.in_sample},
                                     configs={self.symbol: self.config_for(params, ladder)})

    def backtest_out_of_sample(self, params: dict[str, int], ladder: bool = False,
                               entry_signal_fn=None):
        return backtest.run_backtest({self.symbol: self.candles},
                                     configs={self.symbol: self.config_for(params, ladder)},
                                     start_trading_at=self.split,
                                     entry_signal_fn=entry_signal_fn)

    def run_in_sample(self, params: dict[str, int], ladder: bool = False) -> Metrics:
        return self._metrics(self.backtest_in_sample(params, ladder))

    def run_out_of_sample(self, params: dict[str, int], entry_signal_fn=None,
                          ladder: bool = False) -> Metrics:
        return self._metrics(self.backtest_out_of_sample(params, ladder, entry_signal_fn))

    def _full_constraints(self):
        """Check rules against the pair's FULL settings plus the candidate.

        A rule like ema_short < ema_long must still work when only RSI
        parameters are being searched (EMA values then come from settings).
        """
        def bind(rule):
            return lambda params: rule({**self.base, **params})
        return [(name, bind(rule)) for name, rule in self.cfg.constraints]

    def _evaluate(self, params: dict[str, int]):
        """Backtest both variants in-sample; rank by cfg.rank_by.

        Returns (score, n_trades, extra) where extra holds every number for
        both variants with "fixed_" / "ladder_" prefixes, plus which variant
        the score came from.
        """
        extra: dict[str, Any] = {}
        scores: dict[str, tuple[float, int]] = {}
        for name, ladder in VARIANTS:
            result = self.backtest_in_sample(params, ladder)
            m = self._metrics(result)
            scores[name] = (m.score, m.n_trades)
            extra.update({f"{name}_{k}": v for k, v in m.as_dict().items()})
            extra.update({f"{name}_{k}": v for k, v in exit_breakdown(result).items()})
        if self.cfg.rank_by == "best":
            ranked = max(scores, key=lambda n: scores[n][0])
        else:
            ranked = self.cfg.rank_by
        extra["ranked_variant"] = ranked
        score, n_trades = scores[ranked]
        return score, n_trades, extra

    # -- the steps ------------------------------------------------------------

    def run(self) -> dict[str, Any]:
        cfg = self.cfg
        logger.info("%s: %d candles, in-sample %s to %s, out-of-sample from %s",
                    self.symbol, len(self.candles), self.candles.index[0],
                    self.in_sample.index[-1], self.split)

        search = QuarterSearch(cfg.space, self._evaluate, cfg.min_trades,
                               self._full_constraints(), cfg.max_cycles)
        d_score, d_trades, d_extra = self._evaluate(self.default_params)
        start = {k: clamp(v, *cfg.space[k]) for k, v in self.default_params.items()}
        search.run(start)

        top = search.best(cfg.top_k)
        neighbors = neighbor_check(search, top[0].param_dict(), cfg.neighbor_steps,
                                   cfg.spike_ratio) if top else None

        # Your settings are judged in the SAME variant as the winner, so the
        # headline comparison is like for like. Both variants are recorded anyway.
        winner_variant = top[0].extra["ranked_variant"] if top else d_extra["ranked_variant"]
        trades: list[dict[str, Any]] = []
        default_score = d_extra[f"{winner_variant}_score"]
        default_trades = d_extra[f"{winner_variant}_n_trades"]
        oos_rows = [self._oos_row("your settings", self.default_params, winner_variant,
                                  default_score, default_trades, trades)]
        for rank, ev in enumerate(top, start=1):
            oos_rows.append(self._oos_row(f"in-sample #{rank}", ev.param_dict(),
                                          ev.extra["ranked_variant"], ev.score, ev.n_trades,
                                          trades))

        # Random entries trade about as often as the winner, so the comparison
        # isn't skewed by trade costs (more trades = more costs).
        reference_trades = top[0].n_trades if top else default_trades
        baseline = self._random_baseline(reference_trades, ladder=winner_variant == "ladder")
        return {
            "search": search, "top": top, "neighbors": neighbors,
            "default_in": self.run_in_sample(self.default_params, ladder=winner_variant == "ladder"),
            "winner_variant": winner_variant,
            "oos": pd.DataFrame(oos_rows), "baseline": baseline,
            "trades": pd.DataFrame(trades),
        }

    def _oos_row(self, label: str, params: dict[str, int], headline: str,
                 in_score: float, in_trades: int, trades: list[dict[str, Any]]) -> dict[str, Any]:
        """Run both variants out-of-sample; collect a summary row and every trade.

        The oos_* columns are the ``headline`` variant (the one the search
        ranked by); fixed_* and ladder_* columns hold both, side by side.
        """
        row: dict[str, Any] = {"label": label, **params, "variant": headline,
                               "in_score": in_score, "in_trades": in_trades}
        for name, ladder in VARIANTS:
            result = self.backtest_out_of_sample(params, ladder)
            m = self._metrics(result)
            if name == headline:
                row.update({
                    "oos_score": m.score, "oos_trades": m.n_trades,
                    "oos_net_profit": m.net_profit, "oos_win_rate": m.win_rate,
                    "oos_profit_factor": m.profit_factor, "oos_expectancy": m.expectancy,
                    "oos_max_drawdown": m.max_drawdown,
                })
            row.update({f"{name}_score": m.score, f"{name}_trades": m.n_trades,
                        f"{name}_net_profit": m.net_profit})
            row.update({f"{name}_{k}": v for k, v in exit_breakdown(result).items()})
            for t in trade_rows(result):
                trades.append({"label": label, "variant": name, **params, **t})
        return row

    def entry_probability(self, target_trades: int) -> float:
        """Per-candle entry chance giving about ``target_trades`` entries in-sample."""
        n_bars = max(len(self.in_sample), 1)
        return min(max(target_trades, 1) / n_bars, 0.5)

    def _random_baseline(self, target_trades: int, ladder: bool = False) -> pd.DataFrame:
        """Random entries, same exits (incl. the winner's variant), out-of-sample data."""
        probability = self.entry_probability(target_trades)
        rows = []
        for seed in range(self.cfg.random_runs):
            m = self.run_out_of_sample(self.default_params, random_entry_fn(probability, seed),
                                       ladder=ladder)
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


HEADLINE_COLUMNS = ["label", "variant", "in_score", "in_trades", "oos_score", "oos_trades",
                    "oos_net_profit", "oos_win_rate", "oos_profit_factor", "oos_max_drawdown"]


def ladder_vs_fixed_table(oos: pd.DataFrame) -> pd.DataFrame:
    """Out-of-sample net profit, trades and exit counts per variant, per row."""
    def exits(row, name):
        return " / ".join(str(int(row[f"{name}_{key}_n"])) for key in EXIT_TYPES)

    return pd.DataFrame({
        "label": oos["label"],
        "fixed net": oos["fixed_net_profit"],
        "fixed trades": oos["fixed_trades"],
        "fixed exits": [exits(r, "fixed") for _, r in oos.iterrows()],
        "ladder net": oos["ladder_net_profit"],
        "ladder trades": oos["ladder_trades"],
        "ladder exits": [exits(r, "ladder") for _, r in oos.iterrows()],
    })


def ladder_lines(sweep: PairSweep, out: dict[str, Any]) -> list[str]:
    """Facts about the ladder runs, including a warning if it never fired."""
    base = sweep.base
    first_rung = base.get("trail_tp_start", base["tp_pct"])
    lines = [f"- Fixed take-profit: tp_pct = {base['tp_pct']:.2%}. Ladder: first rung at "
             f"trail_tp_start = {first_rung:.2%}, "
             f"step {base['trail_tp_step']:.2%}, decay {base['trail_tp_decay']} "
             "(from settings.py). Every parameter set ran with the fixed take-profit "
             f"and with the ladder; the search ranked by: {sweep.cfg.rank_by}."]
    in_sample_ladder = sum(int(e.extra.get("ladder_ladder_n", 0))
                           for e in out["search"].cache.values())
    oos_ladder = int(out["oos"]["ladder_ladder_n"].sum()) if len(out["oos"]) else 0
    if in_sample_ladder == 0 and oos_ladder == 0:
        lines.append(f"- **The ladder never triggered in any run.** No trade reached the first "
                     f"rung (+{first_rung:.2%}) before another exit closed it, so the ladder "
                     "results only differ from fixed by the missing take-profit. To test the "
                     "ladder, lower `trail_tp_start` in settings.py.")
    for name in ("stop_loss", "take_profit"):
        fixed_total = int(out["oos"][f"fixed_{name}_n"].sum()) if len(out["oos"]) else 0
        if fixed_total == 0:
            lines.append(f"- {EXIT_TYPES[name]} never triggered out-of-sample in the fixed "
                         "take-profit runs.")
    return lines


def write_report(symbol: str, sweep: PairSweep, out: dict[str, Any], folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    search: QuarterSearch = out["search"]
    pd.DataFrame(search.log).to_csv(folder / "evaluations.csv", index=False)
    out["oos"].to_csv(folder / "out_of_sample.csv", index=False)
    out["trades"].to_csv(folder / "out_of_sample_trades.csv", index=False)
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
        _table(out["oos"][[c for c in HEADLINE_COLUMNS[:1] + list(cfg.space) + HEADLINE_COLUMNS[1:]
                           if c in out["oos"].columns]]),
        "",
        "`variant` = which version the row's headline numbers use (fixed take-profit or ladder).",
        "",
        "## Fixed take-profit vs ladder (out-of-sample)",
        *ladder_lines(sweep, out),
        "",
        _table(ladder_vs_fixed_table(out["oos"])),
        "",
        "Exits are counted as: " + " / ".join(EXIT_TYPES.values()) + ". Net profit is in USD after "
        "simulated costs.",
        "",
        "## Files",
        "- `evaluations.csv`: every parameter set tried, with both variants' results and exit types",
        "- `out_of_sample_trades.csv`: every out-of-sample trade, for both variants: entry, exit, "
        "profit, exit type",
        "- `out_of_sample.csv`, `random_baseline.csv`",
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
