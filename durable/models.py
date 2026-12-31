class ClaudeModel:
    def __init__(self, model="claude-opus-5-6", effort="medium", client=None):
        import anthropic

        self.client = client or anthropic.Anthropic()
        self.model = model
        self.effort = effort

    def complete(self, system, messages, tools):
        response = self.client.beta.messages.create(
            model=self.model,
            max_tokens=16000,
            system=system,
            messages=messages,
            tools=tools,
            output_config={"effort": self.effort},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if response.stop_reason not in ("end_turn", "tool_use"):
            raise RuntimeError(f"model stopped early: {response.stop_reason}")
        return response.to_dict(mode="json")["content"]


class ScriptedModel:
    """Plays a fixed list of replies, chosen by how many turns have already happened."""

    def __init__(self, replies):
        self.replies = replies

    def complete(self, system, messages, tools):
        turn = sum(message["role"] == "assistant" for message in messages)
        return self.replies[turn]


def text(value):
    return [{"type": "text", "text": value}]


def tool_call(name, **arguments):
    call_id = "-".join([name, *map(str, arguments.values())])
    return [{"type": "tool_use", "id": call_id, "name": name, "input": arguments}]
