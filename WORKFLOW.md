# Development workflow

How this repo is developed: for the maintainer, collaborators and AI assistants.
For what the bot does and how to run it, see [README.md](README.md).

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
