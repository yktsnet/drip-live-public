[🇬🇧 English](design-decisions.md) | [🇯🇵 日本語](design-decisions.ja.md)

# Design decisions

All the design decisions behind the execution layer. The [README](../README.md#design-decisions) has the highlights.

## Separate decisions from orders

`build_signal` (decisions) never connects to the broker; `sender_gate` (orders) never decides. The only thing between them is the append-only `signal.jsonl`. You can verify and reproduce decisions without credentials, disable only the orders (dry_run), or run only the decisions and watch them. When something goes wrong, the layer boundary helps you isolate where.

## Backtest and production share the decision logic

Strategy decisions call the same functions from the backtest engine's package with the same config JSON. The execution layer holds no copy or variation of the decision logic.

The match goes beyond code to fill conditions. The backtest is built on a one-bar shift: indicators at bar N's close, entry at bar N+1's open. That prevents lookahead bias, and it also matches live trading, where a 5-minute bar is not final the instant it ends. Because of the shift, production decides on a completed bar and fills at the start of the next one, exactly as the backtest assumes. The forced end-of-session close (EOD) cuts off the same way the engine does. If the formula you run differs from the one you validated, the validation means nothing.

## Ask the broker for the position

The first implementation kept local position state (a position file) and blocked signals while a position was open. Production taught us that computing and holding position state locally looks easy but is far too hard to get right. When do you detect the TP/SL fill and clear the state? How do you reflect partial fills and failures? Asking the broker directly is simpler and correct.

So we removed the local position state. Every signal leads to an entry, and the broker handles netting. OCO quantities are computed not from the send history but from the position the API reports.

## OCO reconciles after the fill

TP/SL orders are not placed once at entry and then forgotten. On every run, `oco_manager.ensure()` compares the working orders against the current net position: it cancels stale orders whose size no longer matches, places only the missing bracket legs, and sweeps orphan orders when there is no position. It never assumes that placed orders are still right. Each run converges on the correct state, so the next run repairs the effects of partial failures, rate limits, and manual intervention.

## No resident processes

A systemd timer starts each script as a oneshot, which runs to completion and exits. A resident daemon can die without anyone noticing; a oneshot has no such failure mode (and the timers' `Persistent=true` backfills missed runs).

Idempotency keys, not locks, guard against concurrent runs. Orders are keyed on the decision slot (`time_utc`), EOD on the date, and the kill-switch action on a 5-minute slot, and each is checked against the existing records before acting. A duplicate invocation does nothing.

## State is append-only JSONL

Signals, send records, and close records are append-only JSONL files, written atomically (`.tmp` → `os.replace`). With no database, auditing is `grep` and `tail`, and recovery takes nothing more than reading a file. Because records are never rewritten, the files double as the ledger the idempotency keys are checked against.

## Fail toward safety

- The order gate defaults to dry_run (`ENABLE_EXEC_REQUESTS=0`). If you run it and forget the switch, it places no orders
- Three independent layers close positions: the OCO right after the fill, the EOD close at session end, and the external kill switch. If any one dies, the others still close the position
- The kill switch is a one-line flag file, the smallest possible interface. The writer can be a detection system or a human with an editor at 3 a.m. Stopping is kept easy

## Continuous sizing: larger lots earlier in the trend

Lot size is `LOT_BASE × (recent mean of trend strength / current value)`: the weaker the trend reading (the earlier the move), the larger the size. The first implementation was a 3-step function, which meant carrying two boundary values and three lot values as tuning knobs; it was replaced with a knob-free continuous form. The formula is public; the base lot and decision parameters are injected.

## Keep it small enough to hold in your head

This execution layer has a predecessor: a feature-complete system with a finely decomposed multi-stage pipeline and resident monitoring. Once it no longer fit in one person's head, it became hard to fix and hard to trust. A system entrusted with real money should prioritize one person being able to read all of it, at any time, over feature coverage. You can read through the decisions, orders, closes, and failure behavior in this repository in one evening. Every decision above (the separation, oneshot, JSONL, deleting knobs) also follows from this rule.
