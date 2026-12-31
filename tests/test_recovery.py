import multiprocessing
import time

import pytest

from durable import Agent, ScriptedModel, Store, Worker, text, tool_call
from examples.support import Shop

REFUND_TWO = [
    tool_call("get_order", order_id="A1") + tool_call("get_order", order_id="B2"),
    tool_call("refund_order", order_id="A1", amount=40)
    + tool_call("refund_order", order_id="B2", amount=40),
    text("both refunded"),
]
WRITES_PER_RUN = 14


class Crash(BaseException):
    pass


class CrashingStore(Store):
    """Dies immediately before or after the nth event is written."""

    def __init__(self, path, nth, moment):
        super().__init__(path)
        self.remaining = nth
        self.moment = moment

    def append(self, *args):
        self.remaining -= 1
        if self.remaining == 0 and self.moment == "before":
            raise Crash
        super().append(*args)
        if self.remaining == 0:
            raise Crash


def refund_agent(shop):
    return Agent(ScriptedModel(REFUND_TWO), tools=shop.tools())


def test_run_writes_the_expected_number_of_events(store, shop):
    run_id = store.submit("refund A1 and B2")
    Worker(store, refund_agent(shop)).run_once()
    assert len(store.events(run_id)) == WRITES_PER_RUN


@pytest.mark.parametrize("moment", ["before", "after"])
@pytest.mark.parametrize("nth", range(1, WRITES_PER_RUN + 1))
def test_crash_at_every_write_refunds_each_order_once(store, shop, expire, nth, moment):
    run_id = store.submit("refund A1 and B2")
    crashing = CrashingStore(store.path, nth, moment)
    with pytest.raises(Crash):
        Worker(crashing, refund_agent(shop)).run_once()
    crashing.close()
    expire()

    assert Worker(store, refund_agent(shop)).run_once()
    assert store.run(run_id)["status"] == "done"
    assert store.run(run_id)["result"] == "both refunded"
    assert shop.refunds() == ["A1", "B2"]


def run_slow_worker(runs_path, shop_path):
    agent = refund_agent(Shop(shop_path, latency=0.3))
    Worker(Store(runs_path), agent, lease_seconds=0.5).run_once()


def test_killed_process_is_replaced_after_its_lease_expires(store, shop, tmp_path):
    run_id = store.submit("refund A1 and B2")
    process = multiprocessing.get_context("spawn").Process(
        target=run_slow_worker, args=(store.path, tmp_path / "shop.db")
    )
    process.start()
    deadline = time.monotonic() + 20
    while not shop.refunds() and time.monotonic() < deadline:
        time.sleep(0.01)
    process.kill()
    process.join()
    assert store.run(run_id)["status"] == "running"

    worker = Worker(store, refund_agent(shop))
    while not worker.run_once() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert store.run(run_id)["status"] == "done"
    assert shop.refunds() == ["A1", "B2"]
