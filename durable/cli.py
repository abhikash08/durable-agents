import argparse
import importlib
import json
import sys

from durable.store import Store
from durable.worker import Worker


def load_agent(target):
    module, _, attribute = target.partition(":")
    sys.path.insert(0, "")
    return getattr(importlib.import_module(module), attribute)()


def submit(store, args):
    print(store.submit(args.task))


def work(store, args):
    worker = Worker(store, load_agent(args.agent), lease_seconds=args.lease)
    try:
        worker.run_forever()
    except KeyboardInterrupt:
        pass


def show_runs(store, args):
    for run in store.runs():
        print(run["id"], run["status"], run["result"] or run["error"] or "", sep="\t")


def show_events(store, args):
    for event in store.events(args.run_id):
        print(event.step, event.kind, event.name, json.dumps(event.data), sep="\t")


def resolve(store, args):
    if args.retry:
        store.resolve(args.run_id, "retry")
    else:
        store.resolve(args.run_id, "completed", args.completed)


def parse_args():
    parser = argparse.ArgumentParser(prog="durable")
    parser.add_argument("--db", default="runs.db")
    commands = parser.add_subparsers(required=True)

    command = commands.add_parser("submit", help="queue a task")
    command.add_argument("task")
    command.set_defaults(handler=submit)

    command = commands.add_parser("worker", help="execute queued tasks")
    command.add_argument("agent", help="agent factory, as module:function")
    command.add_argument("--lease", type=float, default=10.0, help="lease length in seconds")
    command.set_defaults(handler=work)

    command = commands.add_parser("runs", help="list runs")
    command.set_defaults(handler=show_runs)

    command = commands.add_parser("events", help="print the event log of a run")
    command.add_argument("run_id")
    command.set_defaults(handler=show_events)

    command = commands.add_parser("resolve", help="settle a run that is waiting for review")
    command.add_argument("run_id")
    outcome = command.add_mutually_exclusive_group(required=True)
    outcome.add_argument("--retry", action="store_true", help="the call never happened")
    outcome.add_argument("--completed", metavar="OUTPUT", help="the call happened")
    command.set_defaults(handler=resolve)

    return parser.parse_args()


def main():
    args = parse_args()
    store = Store(args.db)
    try:
        args.handler(store, args)
    except ValueError as error:
        sys.exit(str(error))
    finally:
        store.close()
