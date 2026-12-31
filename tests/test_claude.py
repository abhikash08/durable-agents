import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from durable import Agent, ClaudeModel, Worker

anthropic = pytest.importorskip("anthropic")


def message(stop_reason, *content):
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-6",
        "content": list(content),
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }


@pytest.fixture
def claude():
    requests, replies = [], []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            body = json.dumps(replies.pop(0)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    client = anthropic.Anthropic(
        api_key="test", base_url=f"http://127.0.0.1:{server.server_port}", max_retries=0
    )
    yield ClaudeModel(client=client), requests, replies
    server.shutdown()
    server.server_close()


def test_tool_loop_returns_thinking_blocks_unchanged(store, shop, claude):
    model, requests, replies = claude
    thinking = {"type": "thinking", "thinking": "", "signature": "signed"}
    call = {
        "type": "tool_use",
        "id": "toolu_1",
        "name": "refund_order",
        "input": {"order_id": "A1", "amount": 40},
    }
    replies += [
        message("tool_use", thinking, call),
        message("end_turn", {"type": "text", "text": "refunded"}),
    ]
    run_id = store.submit("refund A1")
    Worker(store, Agent(model, "Be careful.", shop.tools())).run_once()

    assert store.run(run_id)["result"] == "refunded"
    assert shop.refunds() == ["A1"]
    assert requests[1]["messages"][1] == {"role": "assistant", "content": [thinking, call]}
    assert requests[1]["messages"][2]["content"][0]["tool_use_id"] == "toolu_1"


def test_truncated_reply_runs_no_tools(store, shop, claude):
    model, _, replies = claude
    call = {"type": "tool_use", "id": "toolu_1", "name": "refund_order", "input": {}}
    replies.append(message("max_tokens", call))
    run_id = store.submit("refund A1")
    Worker(store, Agent(model, "Be careful.", shop.tools())).run_once()

    assert store.run(run_id)["status"] == "failed"
    assert shop.refunds() == []
