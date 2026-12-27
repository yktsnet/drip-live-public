# drip-live

## Identity (One-sentence Definition)

Generic part = the live execution layer that runs backtested strategies unattended with a broker OpenAPI + systemd timers (reference implementation, meant to be cloned).
Specific part = the real values of the strategies (config JSON) and the connection information (env files). All of it is injected from outside, on the `DRIP_LIVE_DATA` side, and kept out of the repo.

This repo is a copy that reflects only the mechanism from a private production repo. Changes are made on the private side; do not work directly here.

Phase: **MVP**.

## Invariants

- Do not write the real broker name or connection URLs in code, documents or commits. The connection target must come from the env vars `BROKER_API_BASE` / `BROKER_AUTH_BASE` (defaults in code are prohibited).
- Do not put strategy constants (TP/SL, thresholds, instrument IDs, lots) in the repo. They are only injected through `$BT_DYNAMIC_CONFIG` and env. `examples/` has only textbook dummy values.
- All writes to state files are atomic (`.tmp` → `os.replace`). `signal.jsonl` / `sent.jsonl` / `halt_log.jsonl` are append-only.
- Broker API calls go only through `lib/broker_client.py` (orders) and `lib/chart_client.py` (charts). Both are written with the standard library (urllib) alone.
- The default of `ENABLE_EXEC_REQUESTS` is dry_run (0). Do not change the default.

## Commands

`shell.nix` is a reproducible environment that includes bt-dynamic from PyPI (no pip needed).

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

- Judgment (`build_signal`, not connected to the broker) and ordering (`sender_gate`, idempotent) are separated. The only thing between them is the handover of `signal.jsonl`.
- The fail-safe has three layers: automatic OCO placement (`oco_manager`), forced EOD closing (`eod_close`), and the kill switch (`halt_check` + `state/halt_flags.jsonl`).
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

`DRIP_LIVE_DATA` = state/logs/env of this app; `MARKET_DATA` = shared root of bars and tokens. No state or secrets are kept in the repo.

## Conventions

- Put `from __future__ import annotations` at the top of every module. Type hints use the PEP 604 style such as `str | None` (Python 3.10+ assumed).
- In the docstring at the top of a module, write the design intent (the safety constraints the module keeps). At function level, only when non-obvious.
- Always write state files to `.tmp` first and then `os.replace`. Direct writes and rewriting existing lines are prohibited (`signal.jsonl` / `sent.jsonl` / `eod.jsonl` / `halt_log.jsonl` are append-only).
- Idempotency is ensured by checking keys in the files: `time_utc` for `sender_gate`, the date key for `eod_close`, and the 5-minute slot key for `halt_check`. Always check the existing records before processing. The two that close positions regard only successful records as processed.
- Path resolution is centralized in `lib/paths.py`. Do not refer to anything outside the 2 roots `DRIP_LIVE_DATA` (state/logs/env) and `MARKET_DATA` (bars/tokens). Hardcoded paths are prohibited.
- Settings and credentials are injected from env files (`.env.trade.base` → `.env.drip_live` in that order; process environment variables take precedence) and the config JSON of `$BT_DYNAMIC_CONFIG`. Do not put connection targets or strategy values in code as defaults.
- Only `lib/broker_client.py` (orders and positions) and `lib/chart_client.py` (charts) call the broker API. urllib from the standard library only. The field names of the payload follow the broker's REST schema (do not change them).
- Use domain-independent abstract names: `ax1` = trend strength, `ax2` = volatility, `direction` = direction oscillator (following the convention of the backtest engine). Do not write concrete indicator names (ADX/ATR/RSI) in the execution layer.
- Exception policy: on the order path, do not swallow exceptions; record them and return a failure. When positions or orders cannot be queried, raise an exception instead of treating them as "none". On the read path (jsonl parsing, loading flags), skip broken lines and continue.
- Tests are `tests/test_{module}.py`. Write them with a temporary directory + env replacement by monkeypatch, and do not let them depend on the network or credentials. Compare floating point values with `pytest.approx`.

## 検証手段

Before a PR, make `nix-shell --run "PYTHONPATH=. pytest tests -q"` pass (no network or credentials needed). CI (`.github/workflows/ci.yml`) runs the same thing with pip. Checking the live path and that systemd changes took effect is done by the user.
