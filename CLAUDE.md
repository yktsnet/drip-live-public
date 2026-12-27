# drip-live

## Identity (one-sentence definition)

Generic part = the live execution layer that runs backtested strategies unattended with a broker OpenAPI and systemd timers (reference implementation, meant to be cloned).
Specific part = the real values of the strategies (config JSON) and the connection information (env files). All of it is injected from outside, through `DRIP_LIVE_DATA`, and kept out of the repo.

This repo mirrors only the mechanism of a private production repo. Make changes in the private repo; do not work directly here.

Phase: **MVP**.

## Invariants

- Do not write the real broker name or endpoint URLs in code, documents or commits. Endpoints must come from the env vars `BROKER_API_BASE` / `BROKER_AUTH_BASE` (no defaults in code).
- Do not put strategy constants (TP/SL, thresholds, instrument IDs, lots) in the repo. Inject them only through `$BT_DYNAMIC_CONFIG` and env. `examples/` contains only textbook dummy values.
- All writes to state files are atomic (`.tmp` → `os.replace`). `signal.jsonl` / `sent.jsonl` / `halt_log.jsonl` are append-only.
- Broker API calls go only through `lib/broker_client.py` (orders) and `lib/chart_client.py` (charts). Both are written with the standard library (urllib) alone.
- `ENABLE_EXEC_REQUESTS` defaults to dry_run (0). Do not change the default.

## Commands

`shell.nix` builds a reproducible environment that includes bt-dynamic from PyPI (no pip needed).

```bash
# Test
nix-shell --run "PYTHONPATH=. pytest tests -q"

# dry_run demo (no credentials needed)
nix-shell --run "
  export DRIP_LIVE_DATA=~/drip_live_data MARKET_DATA=~/market_data \
         BT_DYNAMIC_CONFIG=examples/config.json PYTHONPATH=.
  python examples/generate_bars.py && python core/orchestrator.py"
```

In environments without Nix (such as CI), `pip install -r requirements.txt pytest` is equivalent.

## Architecture essentials

- Decisions (`build_signal`, never connects to the broker) and orders (`sender_gate`, idempotent) are separate. `signal.jsonl` is the only handoff between them.
- The fail-safe has three layers: automatic OCO placement (`oco_manager`), forced EOD close (`eod_close`), and the kill switch (`halt_check` + `state/halt_flags.jsonl`).
- systemd timers (`drip-live-service.nix`) run each script as a oneshot. There is no resident process.

## Data flow

```
fetch_bars ──▶ MARKET_DATA/bars/*.jsonl (5-minute bars, one file per day)
                     │ bar_loader
build_signal ── strategy.decide (classify / resolve_entry, config injected)
                     │ signal.jsonl (append)
sender_gate ── time_utc check (idempotent) → ENABLE_EXEC_REQUESTS gate → broker_client
                     │ sent.jsonl (append) → on success, oco_manager.ensure()
halt_check / eod_close ──▶ force_close (close everything) ──▶ halt_log.jsonl / eod.jsonl
token_refresh ──▶ MARKET_DATA/state/tokens/live_current.json (shared by fetch and ordering)
```

`DRIP_LIVE_DATA` holds this app's state, logs, and env; `MARKET_DATA` is the shared root for bars and tokens. No state or secrets are kept in the repo.

## Conventions

- Put `from __future__ import annotations` at the top of every module. Type hints use the PEP 604 style such as `str | None` (Python 3.10+ assumed).
- In the docstring at the top of a module, write the design intent (the safety constraints the module upholds). Give a function a docstring only when something is non-obvious.
- Always write state files to `.tmp` first and then `os.replace`. Do not write them directly or rewrite existing lines (`signal.jsonl` / `sent.jsonl` / `eod.jsonl` / `halt_log.jsonl` are append-only).
- Idempotency comes from checking keys in the files: `time_utc` for `sender_gate`, the date key for `eod_close`, and the 5-minute slot key for `halt_check`. Always check the existing records before processing. The two that close positions count only successful records as processed.
- Path resolution is centralized in `lib/paths.py`. Do not refer to anything outside the two roots `DRIP_LIVE_DATA` (state/logs/env) and `MARKET_DATA` (bars/tokens). Hardcoded paths are prohibited.
- Settings and credentials are injected from env files (`.env.trade.base` → `.env.drip_live` in that order; process environment variables take precedence) and the config JSON of `$BT_DYNAMIC_CONFIG`. Do not put connection targets or strategy values in code as defaults.
- Only `lib/broker_client.py` (orders and positions) and `lib/chart_client.py` (charts) call the broker API. They use only urllib from the standard library. Payload field names follow the broker's REST schema (do not change them).
- Use domain-independent abstract names: `ax1` = trend strength, `ax2` = volatility, `direction` = direction oscillator (the backtest engine's convention). Do not write concrete indicator names (ADX/ATR/RSI) in the execution layer.
- Exception policy: on the order path, do not swallow exceptions; record them and return a failure. When positions or orders cannot be queried, raise an exception instead of treating them as "none". On the read path (jsonl parsing, loading flags), skip broken lines and continue.
- Tests are `tests/test_{module}.py`. Use a temporary directory and replace env with monkeypatch; tests must not depend on the network or credentials. Compare floating point values with `pytest.approx`.

## 検証手段

Before a PR, make `nix-shell --run "PYTHONPATH=. pytest tests -q"` pass (no network or credentials needed). CI (`.github/workflows/ci.yml`) runs the same thing with pip. The user verifies the live path and that systemd changes took effect.
