import pytest

from durable import (
    Agent,
    Context,
    Effect,
    NonDeterminismError,
    ScriptedModel,
    StepFailed,
    TransientError,
    Worker,
    text,
    tool_call,
)


@pytest.fixture
def lease(store):
    store.submit("task")
    return store.claim(10, 5)


def test_completed_steps_are_not_executed_again(store, lease):
    Context(store, lease).step("add", [1, 2], lambda key: 3)
    assert Context(store, lease).step("add", [1, 2], lambda key: pytest.fail("ran twice")) == 3


def test_failed_steps_replay_the_same_failure(store, lease):
    with pytest.raises(StepFailed, match="ZeroDivisionError"):
        Context(store, lease).step("divide", [1, 0], lambda key: 1 / 0)
    with pytest.raises(StepFailed, match="ZeroDivisionError"):
        Context(store, lease).step("divide", [1, 0], lambda key: pytest.fail("ran twice"))


def test_live_and_replayed_outputs_have_the_same_type(store, lease):
    live = Context(store, lease).step("pair", None, lambda key: (1, 2))
    replayed = Context(store, lease).step("pair", None, lambda key: None)
    assert live == replayed == [1, 2]


def test_changed_code_is_detected_on_replay(store, lease):
    Context(store, lease).step("refund", {"amount": 40}, lambda key: "ok")
    with pytest.raises(NonDeterminismError):
        Context(store, lease).step("refund", {"amount": 50}, lambda key: "ok")


def test_retries_reuse_one_idempotency_key(store, lease):
    keys = []

    def flaky(key):
        keys.append(key)
        if len(keys) < 3:
            raise TransientError("timeout")
        return "ok"

    assert Context(store, lease, backoff=0).step("pay", None, flaky, Effect.IDEMPOTENT) == "ok"
    assert keys == [f"{lease.run_id}:1"] * 3


TEXT_CUSTOMER = [tool_call("send_text", phone="555-0100", message="hi"), text("texted")]


def crash_while_texting(store, shop, expire):
    run_id = store.submit("text the customer")
    lease = store.claim(10, 5)
    context = Context(store, lease)
    agent = Agent(ScriptedModel(TEXT_CUSTOMER), tools=shop.tools())

    class Crash(BaseException):
        pass

    def send_then_crash(phone, message):
        shop.send_text(phone, message)
        raise Crash

    object.__setattr__(agent.tools[2], "call", send_then_crash)
    with pytest.raises(Crash):
        agent.run(context, lease.input)
    expire()
    worker = Worker(store, Agent(ScriptedModel(TEXT_CUSTOMER), tools=shop.tools()))
    worker.run_once()
    return run_id, worker


def test_unsafe_call_with_unknown_outcome_waits_for_review(store, shop, expire):
    run_id, worker = crash_while_texting(store, shop, expire)
    assert store.run(run_id)["status"] == "review"
    assert "send_text" in store.run(run_id)["error"]
    assert not worker.run_once()
    assert shop.texts() == ["hi"]


@pytest.mark.parametrize(
    ("kind", "output", "texts"), [("completed", "sent", ["hi"]), ("retry", None, ["hi", "hi"])]
)
def test_reviewed_runs_continue(store, shop, expire, kind, output, texts):
    run_id, worker = crash_while_texting(store, shop, expire)
    store.resolve(run_id, kind, output)
    worker.run_once()
    assert store.run(run_id)["status"] == "done"
    assert shop.texts() == texts


def test_unsafe_timeout_is_not_retried(store):
    calls = []

    class TextAgent:
        def run(self, context, task):
            return context.step("text", None, self.send, Effect.UNSAFE)

        def send(self, key):
            calls.append(key)
            raise TransientError("timeout")

    run_id = store.submit("text the customer")
    Worker(store, TextAgent()).run_once()
    assert store.run(run_id)["status"] == "review"
    assert len(calls) == 1
