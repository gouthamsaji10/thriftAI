"""Admin commands.

  python -m thrift_ai.cli create-key --name "Support bot" --project support-bot --team customer-success
  python -m thrift_ai.cli list-keys
  python -m thrift_ai.cli revoke-key 3
  python -m thrift_ai.cli list-task-types
  python -m thrift_ai.cli set-task-model translation claude-sonnet-5-5
  python -m thrift_ai.cli lock-project support-bot claude-opus-5-5
  python -m thrift_ai.cli unlock-project support-bot
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from sqlalchemy import select

from thrift_ai.config import get_settings
from thrift_ai.db import Database
from thrift_ai.keys import create_key, revoke_key
from thrift_ai.models import ApiKey, TaskType
from thrift_ai.routing import admin_ops
from thrift_ai.routing.router import seed_builtin_task_types


async def _run(args: argparse.Namespace) -> int:
    db = Database(get_settings().database_url)
    try:
        await seed_builtin_task_types(db)
        async with db.sessionmaker() as session:
            if args.command == "create-key":
                row, raw_key = await create_key(
                    session, name=args.name, project=args.project, team=args.team
                )
                print(f"Created key #{row.id} for project '{row.project}' (team '{row.team}').")
                print("Copy it now. It won't be shown again:\n")
                print(f"  {raw_key}\n")
            elif args.command == "list-keys":
                rows = (await session.execute(select(ApiKey).order_by(ApiKey.id))).scalars().all()
                if not rows:
                    print("No keys yet. Create one with: python -m thrift_ai.cli create-key ...")
                for r in rows:
                    status = "revoked" if r.revoked_at else "active"
                    print(f"#{r.id:<4} {r.key_prefix}…  {status:<8} project={r.project}  team={r.team}  name={r.name}")
            elif args.command == "revoke-key":
                if not await revoke_key(session, args.key_id):
                    print(f"No active key #{args.key_id}.", file=sys.stderr)
                    return 1
                print(f"Revoked key #{args.key_id}.")
            elif args.command == "list-task-types":
                rows = (await session.execute(select(TaskType).order_by(TaskType.source, TaskType.slug))).scalars().all()
                for t in rows:
                    print(f"{t.slug:<22} {t.model:<20} {t.source:<10} {t.name}")
            elif args.command == "set-task-model":
                try:
                    row = await admin_ops.set_task_type(session, args.slug, model=args.model)
                except admin_ops.SettingsError as exc:
                    print(exc, file=sys.stderr)
                    return 1
                print(f"{row.name} now goes to {row.model}. (The running proxy picks this up within 5 seconds.)")
            elif args.command in ("lock-project", "unlock-project"):
                locking = args.command == "lock-project"
                try:
                    result = await admin_ops.set_lock(
                        session, args.project, enabled=locking, model=args.model if locking else None
                    )
                except admin_ops.SettingsError as exc:
                    print(exc, file=sys.stderr)
                    return 1
                if locking:
                    print(f"WARNING: {result.warning}")
                    print(f"Last 30 days for this project: ${result.estimated_30d_cost_now_usd:.4f} as routed, "
                          f"about ${result.estimated_30d_cost_locked_usd:.4f} if it had been locked.")
                    print(f"Project '{args.project}' is now locked to {result.locked_model}.")
                else:
                    print(f"Project '{args.project}' is unlocked. Automatic routing is back on.")
    finally:
        await db.dispose()
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m thrift_ai.cli", description="Thrift AI admin commands")
    sub = parser.add_subparsers(dest="command", required=True)

    create = sub.add_parser("create-key", help="Create an API key for an app")
    create.add_argument("--name", required=True, help="What the key is for, e.g. 'Support bot'")
    create.add_argument("--project", required=True)
    create.add_argument("--team", required=True)

    sub.add_parser("list-keys", help="List all keys")

    revoke = sub.add_parser("revoke-key", help="Revoke a key so it stops working")
    revoke.add_argument("key_id", type=int)

    sub.add_parser("list-task-types", help="Show task types and their models")

    task_model = sub.add_parser("set-task-model", help="Change which model a task type goes to")
    task_model.add_argument("slug")
    task_model.add_argument("model")

    lock = sub.add_parser("lock-project", help="Send every request from a project to one model (not recommended)")
    lock.add_argument("project")
    lock.add_argument("model")

    unlock = sub.add_parser("unlock-project", help="Turn automatic routing back on for a project")
    unlock.add_argument("project")

    sys.exit(asyncio.run(_run(parser.parse_args())))


if __name__ == "__main__":
    main()
