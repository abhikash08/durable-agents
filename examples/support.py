import sqlite3
import time

from durable import Agent, ClaudeModel, Effect, ScriptedModel, Tool, text, tool_call

SYSTEM = """You are a support agent for an online shop.
Look up each order before refunding it, and refund only the amount that was paid.
Text the customer once, after all refunds are complete."""


class Shop:
    """Stands in for the remote services an agent would call: orders, payments and SMS."""

    def __init__(self, path, latency=0.0):
        self.latency = latency
        self.db = sqlite3.connect(path, timeout=30, isolation_level=None)
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS refunds (key TEXT PRIMARY KEY, order_id, amount)"
        )
        self.db.execute("CREATE TABLE IF NOT EXISTS texts (phone, message)")

    def get_order(self, order_id):
        time.sleep(self.latency)
        return {"order_id": order_id, "paid": 40, "phone": "555-0100"}

    def refund_order(self, order_id, amount, idempotency_key):
        time.sleep(self.latency)
        self.db.execute(
            "INSERT OR IGNORE INTO refunds VALUES (?, ?, ?)", (idempotency_key, order_id, amount)
        )
        time.sleep(self.latency)
        return f"refunded {amount} for {order_id}"

    def send_text(self, phone, message):
        time.sleep(self.latency)
        self.db.execute("INSERT INTO texts VALUES (?, ?)", (phone, message))
        time.sleep(self.latency)
        return "sent"

    def refunds(self):
        return [row[0] for row in self.db.execute("SELECT order_id FROM refunds ORDER BY rowid")]

    def texts(self):
        return [row[0] for row in self.db.execute("SELECT message FROM texts")]

    def tools(self):
        string, integer = {"type": "string"}, {"type": "integer"}
        return [
            Tool(
                "get_order",
                "Look up an order, including the amount paid and the customer's phone number.",
                {"order_id": string},
                self.get_order,
                Effect.PURE,
            ),
            Tool(
                "refund_order",
                "Refund an order to the original payment method.",
                {"order_id": string, "amount": integer},
                self.refund_order,
                Effect.IDEMPOTENT,
            ),
            Tool(
                "send_text",
                "Send an SMS to a customer.",
                {"phone": string, "message": string},
                self.send_text,
                Effect.UNSAFE,
            ),
        ]


def claude():
    return Agent(ClaudeModel(), SYSTEM, Shop("shop.db").tools())


def scripted():
    replies = [
        tool_call("get_order", order_id="A1"),
        tool_call("refund_order", order_id="A1", amount=40),
        tool_call("send_text", phone="555-0100", message="Your refund is on its way."),
        text("Order A1 was refunded and the customer was told."),
    ]
    return Agent(ScriptedModel(replies), SYSTEM, Shop("shop.db", latency=2).tools())
