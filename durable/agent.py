from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from durable.context import Effect
from durable.errors import StepFailed


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    call: Callable[..., Any]
    effect: Effect

    @property
    def schema(self):
        return {
            "name": self.name,
            "description": self.description,
            "strict": True,
            "input_schema": {
                "type": "object",
                "properties": self.parameters,
                "required": list(self.parameters),
                "additionalProperties": False,
            },
        }

    def invoke(self, arguments, key):
        if self.effect is Effect.IDEMPOTENT:
            return self.call(**arguments, idempotency_key=key)
        return self.call(**arguments)


@dataclass
class Agent:
    model: Any
    system: str = ""
    tools: list[Tool] = field(default_factory=list)
    max_turns: int = 50

    def run(self, context, task):
        messages = [{"role": "user", "content": task}]
        for _ in range(self.max_turns):
            content = context.step("model", messages, lambda key: self._ask(messages))
            messages.append({"role": "assistant", "content": content})
            calls = [block for block in content if block["type"] == "tool_use"]
            if not calls:
                return "".join(block["text"] for block in content if block["type"] == "text")
            results = [self._use_tool(context, call) for call in calls]
            messages.append({"role": "user", "content": results})
        raise RuntimeError(f"no answer after {self.max_turns} turns")

    def _ask(self, messages):
        return self.model.complete(self.system, messages, [tool.schema for tool in self.tools])

    def _use_tool(self, context, call):
        result = {"type": "tool_result", "tool_use_id": call["id"]}
        tool = next((tool for tool in self.tools if tool.name == call["name"]), None)
        if tool is None:
            return {**result, "content": f"unknown tool {call['name']}", "is_error": True}
        try:
            output = context.step(
                f"tool:{tool.name}",
                call["input"],
                lambda key: tool.invoke(call["input"], key),
                tool.effect,
            )
        except StepFailed as error:
            return {**result, "content": str(error), "is_error": True}
        return {**result, "content": str(output)}
