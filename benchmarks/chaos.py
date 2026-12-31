"""Kill random workers while they process refunds, then count what went wrong."""

import argparse
import multiprocessing
import random
import sqlite3
import statistics
import tempfile
import time
import uuid
from pathlib import Path

from durable import Agent, Context, ScriptedModel, Store, Worker, text, tool_call
from examples.support import Shop

ORDERS_PER_RUN = 5
MODEL_CALLS_PER_RUN = 2 * ORDERS_PER_RUN + 1
LEASE_SECONDS = 1.0


class RestartContext(Context):
    def load_history(self):
        return {}

    def idempotency_key(self, step):
        return uuid.uuid4().hex


class CheckpointContext(Context):
    def idempotency_key(self, step):
        return uuid.uuid4().hex


MODES = {"restart": RestartContext, "checkpoint": CheckpointContext, "durable": Context}


class RefundModel:
    """Refunds a run's orders one by one, recording every call it is billed for."""

    def __init__(self, path):
        self.db = sqlite3.connect(path, timeout=30, isolation_level=None)
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS calls (id INTEGER PRIMARY KEY)")

    def complete(self, system, messages, tools):
        time.sleep(0.02)
        self.db.execute("INSERT INTO calls DEFAULT VALUES")
        return ScriptedModel(refund_script(messages[0]["content"])).complete(
            system, messages, tools
        )

    def calls(self):
        return self.db.execute("SELECT COUNT(*) FROM calls").fetchone()[0]


def order_ids(task):
    return [f"{task}-{number}" for number in range(ORDERS_PER_RUN)]


def refund_script(task):
    replies = []
    for order_id in order_ids(task):
        replies.append(tool_call("get_order", order_id=order_id))
        replies.append(tool_call("refund_order", order_id=order_id, amount=40))
    return [*replies, text("done")]


def work(folder, mode):
    shop = Shop(folder / "shop.db", latency=0.01)
    agent = Agent(RefundModel(folder / "model.db"), tools=shop.tools())
    Worker(
        Store(folder / "runs.db"),
        agent,
        context=MODES[mode],
        lease_seconds=LEASE_SECONDS,
        poll_seconds=0.05,
        max_claims=1000,
    ).run_forever()


def run_trial(mode, runs, workers, kills, seed):
    rng = random.Random(seed)
    spawn = multiprocessing.get_context("spawn")

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        folder = Path(name)
        store, shop = Store(folder / "runs.db"), Shop(folder / "shop.db")
        model = RefundModel(folder / "model.db")
        for number in range(runs):
            store.submit(f"order-{number}")

        def start():
            process = spawn.Process(target=work, args=(folder, mode), daemon=True)
            process.start()
            return process

        def unfinished():
            return any(run["status"] in ("pending", "running") for run in store.runs())

        started = time.monotonic()
        pool = [start() for _ in range(workers)]
        killed = 0
        while unfinished() and time.monotonic() - started < 120:
            time.sleep(rng.uniform(0.05, 0.15))
            if killed < kills:
                victim = rng.randrange(workers)
                pool[victim].kill()
                pool[victim].join()
                pool[victim] = start()
                killed += 1
        elapsed = time.monotonic() - started
        for process in pool:
            process.kill()
            process.join()

        refunded = shop.refunds()
        result = {
            "killed": killed,
            "completed": sum(run["status"] == "done" for run in store.runs()),
            "missing": runs * ORDERS_PER_RUN - len(set(refunded)),
            "duplicates": len(refunded) - len(set(refunded)),
            "extra_calls": model.calls() / (runs * MODEL_CALLS_PER_RUN) - 1,
            "seconds": elapsed,
        }
        for connection in (store.db, shop.db, model.db):
            connection.close()
        return result


def measure_step_overhead(steps=500):
    with tempfile.TemporaryDirectory() as name:
        store = Store(Path(name) / "runs.db")
        store.submit("overhead")
        context = Context(store, store.claim(60, 1))
        samples = []
        for _ in range(steps):
            started = time.perf_counter()
            context.step("noop", None, lambda key: None)
            samples.append((time.perf_counter() - started) * 1000)
        store.close()
    return statistics.median(samples), statistics.quantiles(samples, n=100)[98]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=100)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--kills", type=int, default=60)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()

    print(
        "| Mode | Kills | Runs completed | Missing refunds | Duplicate refunds "
        "| Extra model calls | Time |"
    )
    print("|---|--:|--:|--:|--:|--:|--:|")
    for mode in MODES:
        trial = run_trial(mode, args.runs, args.workers, args.kills, args.seed)
        print(
            f"| {mode} | {trial['killed']} | {trial['completed']}/{args.runs} "
            f"| {trial['missing']} | {trial['duplicates']} "
            f"| {trial['extra_calls']:.1%} | {trial['seconds']:.1f}s |",
            flush=True,
        )
    median, p99 = measure_step_overhead()
    print(f"\nLogging overhead per step: {median:.2f} ms median, {p99:.2f} ms p99")


if __name__ == "__main__":
    main()
