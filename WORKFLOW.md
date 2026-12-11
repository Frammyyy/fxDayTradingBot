# Development workflow

How this repo is developed, why it is built the way it is, and a check that I can still explain it.
For what the bot does and how to run it, see [README.md](README.md).

- **Process:** the rules, from [ground rules](#ground-rules) to [working with AI](#working-with-ai-assistance).
- **[Decision log](#decision-log):** every significant decision, why it was made and what it replaced.
- **[Can I explain it?](#can-i-explain-it):** questions I answer in my own words, to keep the project
  within my grasp.
- **Future plans** live in [TODO.md](TODO.md). New plans go there before work starts.

## Ground rules

- **Paper trading only.** `config.py` refuses any OANDA environment except `practice`. Changing that
  must be a deliberate code change, never a `.env` edit.
- **Secrets live only in `.env`** (git-ignored). Never in `.py` files, commits, issues or chats. If a
  token ever leaks, revoke it first; cleaning history comes second.
- **One decision engine.** Every trading decision is made in `STRATS/engine.py` (`on_bar`).
  `live.py` and `backtest.py` only fetch data and carry out decisions. Never add trading logic to a
  driver: that is how backtest and live drifted apart before.
- **One config.** Strategy values live in `settings.py`, copied per pair from `DEFAULT_STRATEGY`.
  Never duplicate them in another file.
- **Fail safely.** A broker error must never be read as "no position". On any error, log it, skip
  that pair for this loop and leave local state unchanged.

## Local setup

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1            # macOS/Linux: source .venv/bin/activate
python -m pip install -r requirements.txt
copy .env.example .env                # then fill in your own practice token and account ID
pytest
```

Create `.venv` inside the project folder. A venv copied from another folder breaks `pip.exe`;
`python -m pip` always uses the right one.

## Branches and pull requests

Nobody pushes to `main`. Every change is a branch and a pull request.

| Prefix | Use | Example |
|---|---|---|
| `feature/` | new behavior | `feature/shared-engine` |
| `fix/` | bug fix | `fix/get-position-parsing` |
| `perf/` | speed, same results | `perf/backtest-linear` |
| `refactor/` | structure, same behavior | `refactor/backtest-shared-config` |
| `ci/`, `docs/`, `chore/` | tooling, documentation, housekeeping | `docs/workflow-and-readme` |
| `experiments/` | local tries; usually never merged | `experiments/ladder-tp` |

- **One concern per PR.** Unrelated fixes found along the way get their own PR.
- **The PR description says:** why the change exists, what changed, what is worth reviewing,
  how it was tested (including deliberate breaks), and the commands to run after merging.
- **Plan first** when a change touches more than one file or changes trading logic: write the plan
  and edge cases, and agree on it before writing code.
- **Every PR adds a row to the [decision log](#decision-log)** below, so this file never falls behind
  the code.

### Reviewing a PR

```powershell
git fetch origin
git checkout <branch-name>             # shown at the top of the PR: main <- <branch-name>
python -m pip install -r requirements.txt
pytest
python backtest.py                     # or whatever the PR changes
git checkout main                      # when done
```

GitHub's checks prove the tests pass on a clean machine; running the branch yourself proves it works
with your data and setup. Merge only code you could explain to someone else. After merging, delete
the branch on GitHub.

## CI and branch protection

- `.github/workflows/tests.yml` runs `pytest` on Python **3.12 and 3.14** for every PR and every push
  to `main`. Tests need no secrets and no network.
- `main` requires both checks (`pytest (3.12)`, `pytest (3.14)`) to pass before merging.
- CI runs in a clean environment, so it catches dependencies that only happen to be installed
  locally (it found `six`, which `oandapyV20` imports without declaring). Every import belongs in
  `requirements.txt`.

## Testing standards

- **Every change ships with tests**, including edge cases: no data, a single candle, gaps, a price
  exactly at the stop, API errors, malformed responses.
- **Tests prove behavior, not just that code runs.** Before trusting new tests, break the code on
  purpose (flip a `<=`, skip a step, swap a sign) and check that a test fails. If nothing fails, the
  tests have a gap. PR descriptions list the deliberate breaks and how many tests caught each.
- **No network in tests.** Anything external is passed in (dependency injection) and faked in tests:
  `FakeBroker` (`tests/fakes.py`) for OANDA, a fake downloader for yfinance, a fake client for
  `OandaBroker`. Responses are shaped like the real API, checked against its documentation.
- **Guard tests that must stay green:**
  - `tests/test_parity.py`: live and backtest make identical trades on identical candles. It pins its
    own settings, so editing `settings.py` never breaks it.
  - `tests/test_backtest_speed.py`: the fast backtest makes the same decisions as a frozen copy of
    the original loop (`tests/reference_backtest.py`, never edited).
  - `tests/test_settings.py`: every pair's settings are present and sane.

## Releases and versions

[Semantic versioning](https://semver.org): `MAJOR.MINOR.PATCH`, `0.x` until a real `1.0.0`.
A new feature bumps MINOR (`v0.3.0`); a fix bumps PATCH (`v0.3.2`). Documentation-only changes need
no release.

Releases are annotated tags on `main`. **Always pull before tagging**, or the tag lands on an older
commit:

```powershell
git checkout main
git pull
git tag -a v0.3.2 -m "v0.3.2: fix live position reading"
git push origin v0.3.2
```

- **Tag a past release** by adding its commit ID: `git tag -a v0.2.0 -m "..." c566430`.
- **Fix a wrong tag:** `git tag -d v0.3.0`, `git push origin :refs/tags/v0.3.0`, then tag the right
  commit and push it.

## Experimenting locally

Don't edit tracked files on `main`: the next `git pull` is blocked. Experiment on a branch:

```powershell
git checkout -b experiments/rsi-40-60
# edit settings.py or research/sweep_space.py, run things
git commit -am "Try RSI 40/60"
git checkout main                      # main stays clean
```

To set local changes aside: `git stash`; to look at them: `git stash show -p`; to discard them:
`git stash drop`. If the files changed upstream, re-type the values you want rather than
`git stash pop`.

## Research workflow

1. **Data:** `python backtest.py --refresh` merges new 5-minute candles into `data/`. yfinance
   serves about 60 days at a time, so refresh every few weeks to build history.
2. **Sweep:** edit ranges and scoring in `research/sweep_space.py`, then `python -m research.sweep`.
3. **Read `summary.md` top-down:** the verdict lists warnings first. Judge results on the
   out-of-sample columns, the trade counts, the exit types and the random-entry baseline, never on
   in-sample profit.
4. **Freeze a candidate** you want to test further: write down its exact settings and the date, and
   stop tuning it. Test it only on data that arrives after that date.
5. **Keep the out-of-sample data unseen.** Choosing new ranges because of the last out-of-sample
   result quietly turns it into in-sample data. Anything found that way needs new data to confirm.
6. **Never change live settings because of one sweep.** A candidate needs to hold up on new data,
   across several periods (walk-forward, planned) and in paper trading first.

## Running the bot (paper)

- Before starting, check the OANDA practice account for open positions. The bot adopts any open
  position at OANDA's average price and manages it with the normal exit rules.
- `python live.py` loops every 5 minutes. Stop it with Ctrl+C.
- Current limits: stops are checked on 5-minute closes only (no broker-side stops yet), and ladder
  state lives in memory, so a restart rebuilds it from the current price.

## Files other programs depend on

The UI ([fxDayTradingBotView](https://github.com/Frammyyy/fxDayTradingBotView)) builds against this
bot's output files, not its code. `trade_log.csv` is **contract v0**: `timestamp, trade_type, symbol,
quantity, price, reason`, as written by `live.log_trade`. Changing its columns or formats requires a
new contract version, called out in the release notes. Other outputs (`sweep_results/`,
`backtest_results.xlsx`) are not a promised format yet.

## Working with AI assistance

Most code is drafted by an AI assistant (Claude) and reviewed, tested and merged by the maintainer.

- The maintainer decides scope and design, reviews every diff, runs the branch locally and must be
  able to explain a change before merging it.
- AI-authored commits carry a `Co-Authored-By` line, and PRs say they were generated with Claude Code.
- Mistakes the assistant made and caught are noted in the PR description, so reviewers know what
  was checked and why.

## Decision log

One row per release: what changed, why, what it replaced, and the idea behind it.

| Version | Decision | Why | Alternative rejected | Concept |
|---|---|---|---|---|
| initial | Credentials only in `.env`, read by `config.py`; stop at startup if one is missing; only the `practice` environment accepted | A token had leaked in the old repo's history | Secrets in `configs.py` | Fail fast; dependency injection (the loader takes its environment as a parameter, so tests never see real secrets) |
| v0.0.1 | The backtest reads `settings.py`; OANDA names (`EUR_USD`) everywhere, converted to yfinance names only at download; one trading-hours function | The backtest crashed on `EURUSD=X`, used different RSI values and different hours than live | Separate configs kept in sync by hand | Single source of truth; converting at the edge (adapter) |
| v0.0.2 | The ladder does nothing until the first rung; a locked stop applies from the next candle; a gap locks the highest rung reached; fixed take-profit off when the ladder is on | The ladder started with its stop at the entry price, so any dip closed the trade before the stop-loss could act | Starting the lock at 0 | State machine; floating-point tolerance for prices exactly on a rung |
| v0.0.3 | Tests run on GitHub for every PR; merging requires them to pass | Tests only helped when someone remembered to run them | Running tests manually | Continuous integration |
| v0.1.0 | One function, `on_bar()`, makes every decision; `live.py` and `backtest.py` only fetch data and act; the broker is passed in | Backtest and live implemented exits separately and had drifted apart | Two copies of the logic | Ports and adapters; dependency injection; parity test |
| v0.1.1 | Candles saved in `data/` and merged on `--refresh` | Fair comparisons need identical data; yfinance's 60-day window moves every day | Downloading on every run | Caching; merging without losing history |
| v0.1.2 | The backtest walks each pair's candles once | It re-filtered every row for every candle: 11.9 s on 17k candles, now 0.67 s with identical trades | Re-filtering per candle | O(n²) to O(n); regression test against a frozen copy |
| v0.1.3 | Per-pair `enabled` switch: off means no new trades, but an open position is still managed until it exits; every pair gets its own settings dict | Switching a pair off must never abandon an open position | Ignoring the pair (position left unmanaged) or closing it at once | Fail-safe state changes; avoiding shared mutable state (aliasing) |
| v0.2.0 | Parameter sweep: quarter search on the first 70%, then checks on the last 30%, against random entries and nearby settings | Find better settings without fooling ourselves | Trying everything and keeping the best in-sample result | Search heuristics; holdout data; baselines; overfitting |
| v0.2.1 | Spread and slippage charged on entry and exit fills; decisions still use the candle close | A flat ~$1 per trade dominated every result | One flat charge on exit | Transaction-cost modeling; keeping decisions separate from accounting (so parity holds) |
| v0.3.0 | Every parameter set runs with the fixed take-profit and with the ladder; exit types counted for both | To collect data on the ladder instead of searching the on/off switch | Treating the switch as a search parameter | Controlled comparison: same inputs, one variable changed |
| v0.3.1 | `trail_tp_start` (ladder's first rung) separate from `tp_pct` (fixed take-profit) | At 2%, no 5-minute trade ever reached the first rung | One setting doing two jobs | One meaning per configuration key |
| v0.3.2 | Positions read from OANDA's `long` and `short` sides; a broker error never means "no position"; a failing pair is skipped for that loop | The old bot read a field that doesn't exist and silently treated every position as flat | `except Exception: return 0, 0` | Fail-safe error handling; never swallow exceptions; verify against the API docs |
| docs | README for users, this file for development | Keep the project explainable without the conversation that built it | One README for everyone | Documentation for distinct audiences |

## Can I explain it?

Answer each in my own words, without looking at the code first. If I can't, that part is drifting
out of my grasp: re-read the PR, ask, then answer. Rewrite answers when the code changes.

### Architecture

1. What does `on_bar()` decide, and what are `live.py` and `backtest.py` still responsible for? Why
   split it this way?

   _My answer:_

2. What is dependency injection? Name three places this project uses it, and what each makes
   possible.

   _My answer:_

3. What does the parity test prove, and what change would make it fail?

   _My answer:_

### Trading logic

4. Walk through one long trade from entry to exit. Which rules can close it, and in what order are
   they checked?

   _My answer:_

5. How does the take-profit ladder work? Why does a stop locked on one candle only apply from the
   next one?

   _My answer:_

6. A pair has `enabled: False` but an open position. What does the bot do, and why?

   _My answer:_

### Data and performance

7. Why was the old backtest O(n²), and how did v0.1.2 make it O(n)? How do we know the trades
   didn't change?

   _My answer:_

8. Why does the backtest read candles from a saved file instead of downloading them each run?

   _My answer:_

### Research

9. What are in-sample and out-of-sample data, and why does the sweep keep them apart?

   _My answer:_

10. Why compare against random entries with the same exits? What would it mean if random entries
    scored as well as the winner?

    _My answer:_

11. The run-4 candidate won 11 of 11 trades at about +$2 each, with a stop-loss of about −$12. Why
    is that not proof of an edge?

    _My answer:_

12. Why do simulated costs matter so much for 5-minute trades?

    _My answer:_

### Reliability and security

13. What did the original `get_position` do when something went wrong, and why was that dangerous?

    _My answer:_

14. Where do secrets live? What would I do first if a token leaked?

    _My answer:_

### Process

15. Why pull before tagging? What went wrong when I didn't?

    _My answer:_

16. Why does every PR break the code on purpose before trusting the tests?

    _My answer:_
