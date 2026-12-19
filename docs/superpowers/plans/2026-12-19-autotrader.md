# Autotrader Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** A standard-library Python daemon (`python -m autotrader run`) that trades ORB day trades automatically on an Alpaca **paper** account by chaining the existing trader-* skill scripts, flattens before the close, journals, reports and notifies Discord; plus a GitHub Actions failsafe that closes paper positions if the laptop is off.

**Architecture:** `autotrader/` package. Skill scripts are run as subprocesses (`sys.executable`, `--json`, UTF-8 env) so the skills stay the single source of trading logic. Broker and market data via Alpaca REST (urllib). The engine is a pure `tick(now)` state machine driven by a loop; everything external (clock, skill runner, HTTP) is injectable for offline tests.

**Tech Stack:** Python 3.8+ standard library only; unittest; GitHub Actions; Windows Task Scheduler (PowerShell).

**Spec:** `docs/superpowers/specs/2026-12-19-autotrader-design.md`

## Global Constraints

- Standard library only (no pip installs), Python 3.8+, runs on Windows (paths with spaces, cp1252 console).
- Paper only: refuse any base URL other than `https://paper-api.alpaca.markets`; refuse when config `paper` is not `true`.
- Never an order without a stop; one bracket order per symbol per day (`client_order_id = "at-<date>-<SYM>"`).
- No new entries: before `no_entries_before`, after `min(no_entries_after, close − 30 min)`, at or after daily loss limit, with `trader/STOP` present, or `autotrader.enabled` false.
- Flatten at `close − flatten_minutes_before_close` (10) using Alpaca's clock (handles early closes).
- `trader/`, `reports/`, `.env` are git-ignored (public repo).
- All times decided in New York time; Polish time only in messages.

## Review Focus

1. Engine restarted mid-session (crash, laptop wake): must not re-enter a symbol already traded today, must still flatten and report (test: state reload + duplicate client_order_id).
2. Price already ran past target or far past entry by order time: must skip, not submit an invalid/chasing bracket (test: chase guard).
3. Alpaca/Yahoo network error mid-tick: tick must not crash the loop; error goes to Discord once per kind; no entry that tick (test: runner raising).
4. Early-close day (13:00 ET): flatten at 12:50 and no entries after 12:30 (test with fake clock).
5. Live keys or live URL configured by mistake: refuse to start (test).

---

### Task 1: Settings, safety, Alpaca client
Files: `autotrader/settings.py`, `autotrader/alpaca.py`, `tests/test_autotrader_alpaca.py`
- `load_env(path) -> dict` (KEY=VALUE, quotes, comments); `Settings.load(root) -> Settings` (paths, keys, webhook, config dict merged with `AUTOTRADER_DEFAULTS`); `Settings.assert_paper()` raises `SafetyError`.
- `Alpaca(key, secret, base_url=PAPER_URL, data_url=DATA_URL, http=None)`; methods: `clock()`, `account()`, `positions()`, `orders(status, after)`, `submit_bracket(symbol, qty, take_profit, stop_loss, client_order_id)`, `cancel_all()`, `close_all()`, `latest_price(symbol)`, `most_actives(top)`, `fills(date)`, `portfolio_history(period)`. Constructor raises `SafetyError` for a non-paper base URL. `http(method, url, headers, body) -> (status, json)` injectable.
- Tests: non-paper URL refused; bracket body has `order_class=bracket`, string prices, `time_in_force=day`, stop < take-profit enforced; 422 duplicate client_order_id surfaces as `AlpacaError` with code.

### Task 2: Skill runner and candidate pipeline
Files: `autotrader/skills.py`, `autotrader/pipeline.py`, `tests/test_autotrader_pipeline.py`
- `SkillRunner(root, workdir, extra_args=None).run(skill, script, args) -> (code, json|None, stderr)` with `PYTHONIOENCODING=utf-8`, `PYTHONUTF8=1`, timeout.
- `evaluate(symbol, now_ny, runner, cfg, price) -> Decision(ok, reason, plan, sim, order)`: entry check (status triggered, minutes_since ≤ `max_trigger_age_min`) → news gate (`news_block_tags`, 8-K items `1.03,3.01,4.02`) → exit plan (`stop_rule`, `target`) → chase guard (`price ≤ entry + max_chase_r·R` and `price < target − 0.25·R`) → timemachine gate (`p_target > p_stop`, `avg_R ≥ min_avg_r`) → write prices.json → size → risk PASS.
- Tests offline on TSLA 2026-10-19 fixtures: TSLA passes with 8-shares-like bracket at 1R; chase guard rejects price 369; stale trigger rejected; risk BLOCK propagates reason.

### Task 3: Engine state machine
Files: `autotrader/engine.py`, `autotrader/state.py`, `tests/test_autotrader_engine.py`
- `DayState` JSON at `trader/state/autotrader-<date>.json`: premarket_done, entered (symbols), alerted_errors, flattened, reported, known_positions.
- `Engine(settings, alpaca, runner, notifier, clock).tick(now_utc) -> list[str]` phases: premarket (≥ 9:00 ET: daily scan → watchlist, notify plan), entries (every `scan_every_min`: most actives + watchlist → `scan.py orb --symbols` → evaluate best hits by pct_over → submit, record in broker.json as placed/entry/auto), monitor (positions diff → fill/exit notifications; daily P&L stop), flatten (cancel_all + close_all once), report (after close).
- Tests with FakeAlpaca + offline runner: full simulated day yields one order, flatten once, report once; restart doesn't re-enter; STOP file blocks entries; early close timings; daily loss stop.

### Task 4: Notifications, journal, HTML report
Files: `autotrader/notify.py`, `autotrader/journal.py`, `autotrader/report.py`, tests.
- `Discord(webhook, http).send(title, lines, color)`; no webhook → log only.
- `trades_from_fills(fills) -> list[Trade]` FIFO pairing; `append_journal(path, trades)` idempotent by fill ids.
- `render_report(date, trades, account, history) -> str` self-contained HTML (Polish).

### Task 5: CLI, failsafe, Windows setup, docs
Files: `autotrader/__main__.py`, `autotrader/failsafe.py`, `.github/workflows/failsafe-close.yml`, `setup/install_task.ps1`, `setup/start.bat`, `.env.example`, `.gitignore`, `AUTOTRADER.md`.
- CLI: `init`, `check` (keys, clock, account, paper), `run`, `tick`, `status`, `close-all`, `report`.
- `failsafe.main()` closes only when market open and 0 < minutes to close ≤ 12, paper URL hard-coded.
- Tests: failsafe acts only in window.
