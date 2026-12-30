"""CLI for the outbound-only connector agent.

    python -m connector_agent --server https://app.example.com pair --code XXXX-XXXX-XXXX
    python -m connector_agent --server https://app.example.com status
    python -m connector_agent --server https://app.example.com run --once
    python -m connector_agent --server https://app.example.com run

Env fallbacks: BRIDGE_SERVER_URL, BRIDGE_AGENT_STATE, BRIDGE_PAIRING_CODE.
Tokens are never printed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from .agent import AgentConfig, AgentError, ConnectorAgent


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="connector_agent")
    parser.add_argument("--server", default=os.environ.get("BRIDGE_SERVER_URL", ""))
    parser.add_argument("--state", default=os.environ.get(
        "BRIDGE_AGENT_STATE",
        os.path.join(os.path.expanduser("~"), ".bridge-ai", "agent-state.json")))
    parser.add_argument("--tally-url", default=os.environ.get(
        "BRIDGE_TALLY_URL", "http://localhost:9000"))
    sub = parser.add_subparsers(dest="command", required=True)
    pair = sub.add_parser("pair", help="Pair with a one-time code")
    pair.add_argument("--code", default=os.environ.get("BRIDGE_PAIRING_CODE", ""))
    pair.add_argument("--name", default="")
    sub.add_parser("status", help="Show pairing status (no secrets)")
    run = sub.add_parser("run", help="Heartbeat + process jobs")
    run.add_argument("--once", action="store_true")
    run.add_argument("--executor", choices=("ping", "tally"), default="ping",
                     help="ping = safe default (no Tally work); "
                          "tally = execute masters/post jobs against local TallyPrime")
    args = parser.parse_args(argv)

    try:
        executor = None
        if getattr(args, "executor", "ping") == "tally":
            from .tally_executor import make_tally_executor
            executor = make_tally_executor(tally_url=args.tally_url)
        agent = ConnectorAgent(AgentConfig(
            server_url=args.server, state_path=args.state,
            tally_url=args.tally_url), executor=executor)
        if args.command == "pair":
            print(json.dumps(agent.pair(args.code, args.name), indent=2))
        elif args.command == "status":
            print(json.dumps(agent.status(), indent=2))
        elif args.command == "run" and args.once:
            print(json.dumps(agent.run_once(), indent=2))
        elif args.command == "run":
            agent.run_forever()
    except AgentError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
