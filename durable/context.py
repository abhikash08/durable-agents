import hashlib
import json
import time
from enum import StrEnum

from durable.errors import NonDeterminismError, StepFailed, TransientError, UncertainOutcome


class Effect(StrEnum):
    PURE = "pure"
    IDEMPOTENT = "idempotent"
    UNSAFE = "unsafe"


class Context:
    def __init__(self, store, lease, attempts=3, backoff=0.2):
        self.store = store
        self.lease = lease
        self.attempts = attempts
        self.backoff = backoff
        self.position = 0
        self.history = self.load_history()

    def load_history(self):
        return self.store.history(self.lease.run_id)

    def idempotency_key(self, step):
        return f"{self.lease.run_id}:{step}"

    def step(self, name, payload, call, effect=Effect.PURE):
        self.position += 1
        step = self.position
        fingerprint = _digest([name, payload])
        previous = self.history.get(step)

        if previous:
            if previous.fingerprint != fingerprint:
                raise NonDeterminismError(f"step {step}: log has {previous.name}, code ran {name}")
            if previous.kind == "completed":
                return previous.data
            if previous.kind == "failed":
                raise StepFailed(previous.data)
            if previous.kind == "started" and effect is Effect.UNSAFE:
                raise UncertainOutcome(f"step {step}: {name} {json.dumps(payload)}")

        self.store.append(self.lease, step, "started", name, fingerprint)
        try:
            output = self._attempt(call, self.idempotency_key(step), effect)
        except UncertainOutcome as error:
            raise UncertainOutcome(f"step {step}: {name} {json.dumps(payload)}") from error
        except Exception as error:
            message = f"{type(error).__name__}: {error}"
            self.store.append(self.lease, step, "failed", name, fingerprint, message)
            raise StepFailed(message) from error
        self.store.append(self.lease, step, "completed", name, fingerprint, output)
        return output

    def _attempt(self, call, key, effect):
        for attempt in range(1, self.attempts + 1):
            try:
                return json.loads(json.dumps(call(key)))
            except TransientError as error:
                if effect is Effect.UNSAFE:
                    raise UncertainOutcome from error
                if attempt == self.attempts:
                    raise
                time.sleep(self.backoff * 2 ** (attempt - 1))


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
