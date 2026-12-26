"""operator-agent check | docs | serve | relay | resume | forget <person>"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging

from operator_agent.config import ROOT, Config
from operator_agent.engine import Engine, only_one
from operator_agent.registry import Registry


def main() -> None:
    parser = argparse.ArgumentParser(prog="operator-agent")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="check every registry entry against its schema")
    serve = commands.add_parser("serve", help="the HTTPS front door (put TLS in front of it)")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8090)
    commands.add_parser("relay", help="connect out to Sim Hours; needs no public address")
    commands.add_parser("docs", help="write OFFER.md and RULES.md from the registries")
    commands.add_parser("resume", help="the owner lifts the kill switch; restart the agent afterwards")
    commands.add_parser("notices", help="what the agents did alone and the owner wants to know")
    forget = commands.add_parser("forget", help="erase what is remembered about a person")
    forget.add_argument("person")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    config = Config.from_env()

    if args.command in ("serve", "relay"):
        try:
            lock = only_one(config.state_dir)  # noqa: F841  (held until this process ends)
        except RuntimeError as exc:
            raise SystemExit(str(exc)) from None

    if args.command == "check":
        registry = Registry(config.registry_dir)
        print(json.dumps({"owner": registry.owner.id, "products": list(registry.products), "agents": {a.id: f"v{a.version}, {a.model}" for a in registry.agents.values()}}, indent=1))
    elif args.command == "notices":
        path = config.state_dir / "owner_notices.jsonl"
        print(path.read_text(encoding="utf-8") if path.exists() else "nothing yet")
    elif args.command == "docs":
        from operator_agent.docs import write_docs
        print("wrote", *write_docs(Registry(config.registry_dir), ROOT))
    elif args.command == "serve":
        import uvicorn

        from operator_agent.server import create_app
        uvicorn.run(create_app(Engine(config)), host=args.host, port=args.port, log_level="warning")
    elif args.command == "relay":
        from operator_agent.relay import Relay

        async def relay() -> None:
            engine = Engine(config)
            try:
                await Relay(engine).run()
            finally:
                await engine.close()
        try:
            asyncio.run(relay())
        except KeyboardInterrupt:
            pass
    else:
        engine = Engine(config)
        if args.command == "resume":
            print("resumed" if asyncio.run(engine.resume()) else "nothing to resume")
        else:
            found = [(r["run_id"], who) for r in engine.store.rows("SELECT run_id FROM runs") if (who := engine.store.known(r["run_id"], args.person))]  # in every run
            print(f"erased {sum(engine.store.forget(*one) for one in found)} entries. Copies outside the database, such as the trace and exported memory, are yours to delete" if found else "nobody by that name")


if __name__ == "__main__":
    main()
