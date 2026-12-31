# durable-agents

A crash-safe runtime for LLM agents. Kill a worker at any moment and another one picks up the run
where it stopped, without repeating model calls it already paid for or refunding a customer twice.

## Results

`benchmarks/chaos.py` runs 8 worker processes over 100 agent runs (500 refunds) and kills 60 random
workers along the way. Totals over three seeds, so 180 kills and 1,500 refunds per row:

| Recovery strategy | Runs completed | Duplicate refunds | Extra model calls |
|---|--:|--:|--:|
| Restart from the beginning | 300/300 | 284 | 17–25% |
| Checkpoint completed steps | 300/300 | 20 | 0.1–0.2% |
| **durable-agents** | **300/300** | **0** | **0.2%** |

Logging adds about 0.7 ms per step (median), measured on an i7-13700HX laptop.
The benchmark uses a scripted model and a simulated payment service with 10–20 ms latencies,
so it measures recovery and not model quality.

## How it works

```mermaid
flowchart LR
    CLI[submit] --> DB[(SQLite<br/>runs + event log)]
    DB -- claim with fence --> W[Worker]
    W -- heartbeat --> DB
    W --> A[Agent loop]
    A -- every model and tool call --> C[Context.step]
    C -- started / completed --> DB
    C -- idempotency key --> S[External services]
```

**Replay.** Every model call and tool call goes through `Context.step`, which logs `started` before
the call and `completed` after it. A new worker runs the agent from the top, and finished steps
return their logged output instead of executing.

**Fenced leases.** A worker holds a run through a short lease that a heartbeat renews. Each claim
increments a fence number, and every write checks it, so a worker that stalls and wakes up later
cannot corrupt a run that has moved on.

**Side effects.** A crash can land after a payment goes through but before it is logged. No log can
tell whether the call happened, so each tool declares how it recovers:

| Effect | Example | After a crash mid-call |
|---|---|---|
| `PURE` | look up an order | run it again |
| `IDEMPOTENT` | refund through an API that accepts idempotency keys | run it again with the same key |
| `UNSAFE` | send an SMS | stop and wait for a person to review it |

## Usage

```
python -m venv .venv
.venv\Scripts\activate          # source .venv/bin/activate on macOS and Linux
pip install -e ".[dev]"

durable submit "Refund order A1 and text the customer"
durable worker examples.support:scripted
```

Stop the worker partway, start it again, then inspect the run from another terminal:

```
durable runs
durable events <run_id>
durable resolve <run_id> --retry              # the unsafe call never happened
durable resolve <run_id> --completed "sent"   # it did happen
```

`examples.support:claude` runs the same agent on Claude. It needs credentials:
`ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart`

```
pytest
python -m benchmarks.chaos
```

The tests crash a run before and after every write to the log and check that each order is refunded
exactly once.

## Limits

- Exactly-once effects depend on the external service honouring idempotency keys.
- SQLite allows one writer at a time and leases use the local clock, so workers share one machine.
- Parallel tool calls run one after another to keep replay deterministic.
- Changing an agent's tools or flow can stop its in-flight runs with a `NonDeterminismError`.
- The heartbeat runs in its own thread, so a tool that hangs forever keeps its lease.
