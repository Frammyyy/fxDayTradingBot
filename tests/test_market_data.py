"""Tests for the candle cache (market_data.py). No network: the downloader is faked."""

import pandas as pd
import pytest

import backtest
import market_data
from market_data import drop_incomplete, load_candles, merge_candles, normalize

SYMBOL = "EUR_USD"
NOW = pd.Timestamp("2026-12-02 15:00", tz="UTC")


def candles(start, closes):
    idx = pd.date_range(start, periods=len(closes), freq="5min", tz="UTC")
    return pd.DataFrame({"Open": closes, "High": closes, "Low": closes, "Close": closes}, index=idx)


class FakeDownloader:
    def __init__(self, df):
        self.df = df
        self.calls = 0

    def __call__(self, symbol):
        self.calls += 1
        return self.df.copy()


# --- normalize / merge / drop_incomplete --------------------------------------

def test_normalize_sorts_dedupes_and_sets_utc():
    idx = pd.to_datetime(["2026-12-02 10:05", "2026-12-02 10:00", "2026-12-02 10:05"])
    df = pd.DataFrame({"Close": [2.0, 1.0, 3.0]}, index=idx)  # naive, unsorted, duplicate
    out = normalize(df)
    assert str(out.index.tz) == "UTC"
    assert list(out["Close"]) == [1.0, 3.0]  # sorted; last duplicate kept
    assert out.index.name == "time"


def test_normalize_drops_missing_closes():
    df = candles("2026-12-02 10:00", [1.0, float("nan"), 1.2])
    assert len(normalize(df)) == 2


def test_merge_appends_new_candles():
    old = candles("2026-12-02 10:00", [1.0, 1.1])
    new = candles("2026-12-02 10:10", [1.2, 1.3])
    assert list(merge_candles(old, new)["Close"]) == [1.0, 1.1, 1.2, 1.3]


def test_merge_overlap_newer_download_wins():
    old = candles("2026-12-02 10:00", [1.0, 1.1, 1.2])
    new = candles("2026-12-02 10:05", [9.9, 1.3])  # revises 10:05 and 10:10
    merged = merge_candles(old, new)
    assert list(merged["Close"]) == [1.0, 9.9, 1.3]
    assert merged.index.is_unique and merged.index.is_monotonic_increasing
    assert merged.loc["2026-12-02 10:05", "Close"] == 9.9


def test_merge_with_empty_sides():
    df = candles("2026-12-02 10:00", [1.0])
    assert merge_candles(pd.DataFrame(), df).equals(normalize(df))
    assert merge_candles(df, pd.DataFrame()).equals(normalize(df))


def test_drop_incomplete_removes_forming_candle():
    df = candles("2026-12-02 14:50", [1.0, 1.1, 1.2])  # 14:50, 14:55, 15:00
    out = drop_incomplete(df, NOW)
    # 14:55 closes exactly at 15:00 -> complete; 15:00 is still forming.
    assert list(out.index.strftime("%H:%M")) == ["14:50", "14:55"]


# --- load_candles -------------------------------------------------------------

def test_first_run_downloads_and_saves(tmp_path):
    dl = FakeDownloader(candles("2026-12-02 10:00", [1.0, 1.1]))
    out = load_candles(SYMBOL, data_dir=tmp_path, downloader=dl, now=NOW)
    assert dl.calls == 1
    assert len(out) == 2
    assert (tmp_path / "EUR_USD_5m.csv").exists()


def test_second_run_uses_cache_without_downloading(tmp_path):
    dl = FakeDownloader(candles("2026-12-02 10:00", [1.0, 1.1]))
    first = load_candles(SYMBOL, data_dir=tmp_path, downloader=dl, now=NOW)
    dl.df = candles("2026-12-02 10:00", [5.0, 5.0])  # provider data changed
    second = load_candles(SYMBOL, data_dir=tmp_path, downloader=dl, now=NOW)
    assert dl.calls == 1
    pd.testing.assert_frame_equal(first, second)


def test_cache_round_trip_preserves_values_and_timezone(tmp_path):
    dl = FakeDownloader(candles("2026-12-02 10:00", [1.08123, 1.08456]))
    first = load_candles(SYMBOL, data_dir=tmp_path, downloader=dl, now=NOW)
    reread = market_data.read_cache(tmp_path / "EUR_USD_5m.csv")
    pd.testing.assert_frame_equal(first, reread, check_freq=False)
    assert str(reread.index.tz) == "UTC"


def test_refresh_merges_history(tmp_path):
    dl = FakeDownloader(candles("2026-12-02 10:00", [1.0, 1.1]))
    load_candles(SYMBOL, data_dir=tmp_path, downloader=dl, now=NOW)
    dl.df = candles("2026-12-02 10:05", [1.1, 1.2, 1.3])  # overlaps by one
    out = load_candles(SYMBOL, refresh=True, data_dir=tmp_path, downloader=dl, now=NOW)
    assert list(out["Close"]) == [1.0, 1.1, 1.2, 1.3]


def test_refresh_never_loses_old_history(tmp_path):
    # yfinance's window moved on: the new download no longer covers old candles.
    dl = FakeDownloader(candles("2026-10-01 10:00", [1.0, 1.1]))
    load_candles(SYMBOL, data_dir=tmp_path, downloader=dl, now=NOW)
    dl.df = candles("2026-12-01 10:00", [1.2])
    out = load_candles(SYMBOL, refresh=True, data_dir=tmp_path, downloader=dl, now=NOW)
    assert len(out) == 3


def test_forming_candle_is_not_saved(tmp_path):
    dl = FakeDownloader(candles("2026-12-02 14:55", [1.0, 1.1]))  # 15:00 still forming
    out = load_candles(SYMBOL, data_dir=tmp_path, downloader=dl, now=NOW)
    assert list(out["Close"]) == [1.0]


def test_refresh_with_empty_download_keeps_cache(tmp_path):
    dl = FakeDownloader(candles("2026-12-02 10:00", [1.0]))
    load_candles(SYMBOL, data_dir=tmp_path, downloader=dl, now=NOW)
    dl.df = pd.DataFrame()
    assert len(load_candles(SYMBOL, refresh=True, data_dir=tmp_path, downloader=dl, now=NOW)) == 1


def test_no_cache_and_empty_download_raises(tmp_path):
    with pytest.raises(RuntimeError, match="EUR_USD"):
        load_candles(SYMBOL, data_dir=tmp_path, downloader=FakeDownloader(pd.DataFrame()), now=NOW)


def test_bad_symbol_never_becomes_a_path(tmp_path):
    with pytest.raises(ValueError):
        load_candles("../../etc", data_dir=tmp_path, downloader=FakeDownloader(pd.DataFrame()))


# --- backtest uses the cache ----------------------------------------------------

def test_backtest_main_caches_all_pairs_but_simulates_enabled_only(monkeypatch, tmp_path):
    from settings import PAIR_CONFIG

    loaded, simulated = [], []

    def fake_load(symbol, refresh=False):
        loaded.append((symbol, refresh))
        return candles("2026-12-02 10:00", [1.1] * 40)

    def fake_run(data):
        simulated.append(sorted(data))
        return backtest.BacktestResult([], backtest.INITIAL_BALANCE)

    monkeypatch.setattr(backtest, "load_candles", fake_load)
    monkeypatch.setattr(backtest, "run_backtest", fake_run)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(PAIR_CONFIG["EUR_USD"], "enabled", True)
    monkeypatch.setitem(PAIR_CONFIG["GBP_USD"], "enabled", False)
    monkeypatch.setitem(PAIR_CONFIG["USD_CAD"], "enabled", True)

    backtest.main([])
    backtest.main(["--refresh"])

    every_pair = list(PAIR_CONFIG)
    assert loaded == [(s, False) for s in every_pair] + [(s, True) for s in every_pair]
    assert simulated == [["EUR_USD", "USD_CAD"], ["EUR_USD", "USD_CAD"]]


def test_backtest_main_with_no_enabled_pairs_runs_nothing(monkeypatch, tmp_path):
    from settings import PAIR_CONFIG

    monkeypatch.setattr(backtest, "load_candles", lambda s, refresh=False: candles("2026-12-02 10:00", [1.1]))
    monkeypatch.setattr(backtest, "run_backtest", lambda data: pytest.fail("should not simulate"))
    monkeypatch.chdir(tmp_path)
    for sym in PAIR_CONFIG:
        monkeypatch.setitem(PAIR_CONFIG[sym], "enabled", False)
    backtest.main([])
