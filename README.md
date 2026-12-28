[🇬🇧 English](README.md) | [🇯🇵 日本語](README.ja.md)

# drip-live

[![CI](https://github.com/yktsnet/drip-live-public/actions/workflows/ci.yml/badge.svg)](https://github.com/yktsnet/drip-live-public/actions/workflows/ci.yml)

A live execution layer that connects a backtest-validated strategy to a broker's OpenAPI **with the same decision code and the same config**. The decision step never talks to the broker, and the execution layer adds only lot sizing and safety mechanisms (an idempotent order gate, OCO reconciliation, an EOD close, and a kill switch). The formula you validated is the formula that runs, unattended, on systemd timers.

> **Disclaimer**: This repository is a reference implementation showing how to design automated trading operations, not investment advice. Use with real money at your own risk. The default mode is dry_run (no orders are sent); live trading requires an explicit switch.

![demo](examples/demo.gif)

(The demo runs on synthetic data with illustrative placeholder settings. Regenerate with `nix-shell --run 'vhs examples/demo.tape'`.)

## Quick start

You can run the whole pipeline on synthetic data, with no credentials or network access.

```bash
pip install -r requirements.txt   # on Nix: nix-shell

export DRIP_LIVE_DATA=~/drip_live_data
export MARKET_DATA=~/market_data
export BT_DYNAMIC_CONFIG=examples/config.json
export PYTHONPATH=.

python examples/generate_bars.py   # generate synthetic 5-minute bars
python core/orchestrator.py        # decision -> order gate (dry_run by default)

cat $DRIP_LIVE_DATA/state/signal.jsonl   # strategy decisions
cat $DRIP_LIVE_DATA/state/sent.jsonl     # send records with dry_run=true
```

## Architecture

Signal generation (`build_signal`) and order sending (`sender_gate`) are deliberately separated. `build_signal` never talks to the broker, so you can verify it without credentials. The only link between the two stages is the append-only `signal.jsonl`.

The diagram below shows the main path up to order submission. The halt and force-close paths are in the diagram under [Safety design](#safety-design).

```mermaid
flowchart TD
    subgraph offline["runs without credentials"]
        BARS[("📈 bars/*.jsonl")] --> BS["🧠 build_signal<br/>decide()"]
    end

    BS --> SIG[/"📝 signal.jsonl<br/>append-only, the only link"/]

    subgraph online["talks to the broker"]
        SG{"🚦 sender_gate"} --> SENT[("📒 sent.jsonl")]
    end

    SIG --> SG
    SG -->|"slot already sent / dry_run"| SKIP(["⏸️ no order"])
    SG -->|"unsent and live trading ON"| BROKER[("🏦 Broker OpenAPI")]
```

Each stage is driven by a systemd oneshot timer (`fetch_bars` every 5 min, `orchestrator` every 30 min, `token_refresh` every 5 min). `fetch_bars` keeps `bars/*.jsonl` current and `token_refresh` maintains `tokens/`.

## Safety design

This is the core of the repository. A correct strategy can't protect your money if the execution layer is broken. The invariants that protect real funds are published as they are, with the code and tests that enforce them.

Three independent paths can close an open position. If any one of them fails, the others still close it.

```mermaid
flowchart TD
    POS(["💼 open position"])
    POS --> OCO{{"🎯 oco_manager<br/>TP/SL right after entry"}}
    POS --> EOD{{"🌙 eod_close<br/>at session end"}}
    POS --> HC{{"⏱️ halt_check<br/>every 5 min"}}
    HALT[/"🛑 append one line to halt_flags.jsonl"/] -.->|"halt flag"| HC
    HALT -.->|"signal generation stops too"| BS["🧠 build_signal"]
    OCO --> CLOSED[("✅ position closed")]
    EOD --> FC["🚨 force_close"]
    HC --> FC
    FC --> CLOSED
```

- **Idempotency**: `sender_gate` checks the decision slot (`time_utc`) against the send log (`sent.jsonl`) and never sends the same slot twice. Overlapping timer runs and manual reruns are safe
- **dry_run by default**: `ENABLE_EXEC_REQUESTS=0` is the default. Switching to live is one line in an env file, no restart required. If you forget to switch, no orders are sent
- **Layered fail-safes**: an OCO (TP/SL) bracket placed right after entry, a forced end-of-day close at the session cutoff, and an external kill switch. If any one layer dies, the others still flatten the position
- **Kill switch**: append one line to `state/halt_flags.jsonl` and signal generation stops and open positions are force-closed within 5 minutes. The writer can be an anomaly detector or a human with a text editor; the interface is that minimal on purpose
- **Never report failure as success**: when positions cannot be queried, that is a failure, not "no positions", and existing stop orders are left alone. A failed forced close is retried every 5 minutes (the EOD close for an hour from session end, the kill switch for as long as the halt flag is active), and a stop order that cannot be placed is a failure
- **Signals expire**: a signal is not sent once 30 minutes have passed since its decision slot
- **Operational discipline**: every state file is written atomically (`.tmp` → `os.replace`) and append-only. The EOD close and the kill-switch check are also idempotent, using date keys and slot keys

## Tech stack

| Layer | Technology | Reason |
|---|---|---|
| Strategy decisions | The backtest engine's package (the reference implementation uses [bt-dynamic](https://pypi.org/project/bt-dynamic/) from PyPI) | Production decisions run the same code and config as the backtest, which structurally closes the gap between research and production |
| Data processing | Python + pandas | Same foundation as the backtest engine's indicators; the execution layer adds no numerical code of its own |
| Broker API | Standard library only (urllib) | Minimal dependencies on the order path; third-party HTTP libraries are a failure point and a supply-chain risk |
| Scheduling | systemd timers (oneshot) | No resident process: there is no "the process is dead" state, and all state lives in files |
| Service definition | Nix (`drip-live-service.nix`) | Timers, environment variables, and the Python environment are pinned declaratively and deployed to the host reproducibly |
| State | JSONL (append-only) | Auditable with grep/tail; having no database keeps recovery and debugging simple |

## Design decisions

Highlights only; the full log is in [docs/design-decisions.md](docs/design-decisions.md).

- **Backtest and production share the decision logic**: decisions call the backtest engine's own functions with the same config. The engine's one-bar shift (indicators at bar close, entry at the next bar's open) prevents lookahead bias and also matches live trading, where a 5-minute bar is not final the instant it ends. The fill conditions you validated are therefore the ones you trade under
- **Ask the broker for the position**: production taught us that computing and holding position state locally looks easy but is too hard to get right. Enter on every signal, let the broker net the positions, and size the OCO from the position the API reports
- **OCO reconciles after the fill**: never trust that brackets are placed; every run compares them against the current position, cancels stale orders, and places only what is missing. Partial failures and rate limits are repaired on the next run
- **No resident processes**: every script runs oneshot to completion. There is no "dead but unnoticed" state, and concurrency is handled by idempotency keys, not locks
- **Keep it small enough to hold in your head**: in a system trusted with real money, one person being able to read all of it matters more than feature completeness. You can read through the decisions, orders, closes, and failure behavior in one evening

## Scope

**Focus**

- Unattended live execution of a validated strategy, and its safety design (idempotency, dry_run, fail-safes)
- Single instrument, single position, bracket (OCO) orders
- Declarative scheduling with systemd + Nix

**Out of scope**

- Production strategy values, results, or instruments (externally injected; never in the repo or docs)
- Identifying information about the actual broker (name, URLs, defaults)
- Monitoring dashboards and P/L analytics (the predecessor had them; they are not the execution layer's concern)
- Multiple instruments, multiple positions, partial closes

## Configuration

Put connection settings in `$DRIP_LIVE_DATA/env/.env.trade.base` (**all values below are dummies**):

```
ACCOUNT_KEY=xxxx
CLIENT_KEY=xxxx
BROKER_CLIENT_ID=xxxx
BROKER_AUTH_BASE=https://auth.example-broker.com
BROKER_REDIRECT_URI=http://localhost:8080/callback
BROKER_API_BASE=https://api.example-broker.com/openapi
INSTRUMENT_ID=999
ASSET_TYPE=FxSpot
LOT_SIZE=10000
PIP_SIZE=0.01
TICK_SIZE=0.001
RR_PIPS_TP=20
RR_PIPS_SL=10
BT_DYNAMIC_CONFIG=/path/to/your/config.json
```

There are no default URLs in the code: if the env files don't provide them, nothing runs.

Order sending is controlled by `$DRIP_LIVE_DATA/env/.env.drip_live`:

```
ENABLE_EXEC_REQUESTS=0   # dry_run (default). Set to 1 for live orders
LOT_BASE=0.1
```

Strategy parameters (thresholds, TP/SL, decision interval, session hours) live in the config JSON pointed to by `$BT_DYNAMIC_CONFIG`, in the same format the backtest engine reads. [examples/config.json](examples/config.json) shows textbook placeholder values.

### Kill switch

Append to `$DRIP_LIVE_DATA/state/halt_flags.jsonl`:

```
{"ts": "2026-01-05T09:00:00Z"}                                    # halt that whole UTC day
{"start": "2026-01-05T12:00:00Z", "end": "2026-01-05T14:00:00Z"}  # halt a window
{"start": "2026-01-05T12:00:00Z"}                                 # halt from then on
```

### systemd (NixOS / home-manager)

```nix
services.drip-live = {
  enable = true;
  user = "youruser";
  appRoot = "/home/youruser/drip-live";
  dataRoot = "/home/youruser/drip_live_data";
  marketDataRoot = "/home/youruser/market_data";
  orchestrator = true;   # Mon-Fri, every 30 min during the session
  haltCheck = true;      # Mon-Fri, every 5 min
  eodClose = true;       # Mon-Fri, every 5 min for an hour from session end, until it succeeds
  tokenRefresh = true;   # every 5 min, always
  fetchBars = true;      # every 5 min, always
};
```

## Development

```bash
nix-shell --run "PYTHONPATH=. pytest tests -q"   # without Nix: pip install -r requirements.txt pytest
```

The tests cover the idempotent send gate, forced close, stop placement, kill-switch evaluation, bar loading, and the strategy's decision gates. They use only temporary directories and synthetic data (no network, no credentials). CI runs the same suite.
