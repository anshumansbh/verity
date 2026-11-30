"""``verity-admin``: run on the server (e.g. ``docker compose exec api verity-admin …``).

Commands that change accounts or keys are deliberately not exposed over HTTP.
"""

import argparse
import asyncio
import getpass
import sys
from collections.abc import Sequence
from typing import TextIO
from uuid import UUID

from verity.config import load_settings
from verity.container import Container
from verity.credentials import generate_key
from verity.kernel.errors import ConfigurationError, VerityError

ADMIN_ACTOR = "admin-cli"


def _read_password(args: argparse.Namespace, stdin: TextIO) -> str:
    if args.password_stdin:
        return stdin.readline().rstrip("\n")
    first = getpass.getpass("New password: ")
    if first != getpass.getpass("Repeat password: "):
        raise VerityError("Passwords do not match.")
    return first


async def _run(args: argparse.Namespace, stdin: TextIO, out: TextIO) -> int:
    container = Container.build(load_settings())
    try:
        identity = container.identity
        if args.command == "create-owner":
            user = await identity.create_owner(
                email=args.email,
                password=_read_password(args, stdin),
                display_name=args.name,
                timezone=args.timezone,
            )
            print(f"Created owner {user.email} ({user.id})", file=out)
        elif args.command == "set-password":
            revoked = await identity.set_password(
                email=args.email,
                password=_read_password(args, stdin),
                revoke_devices=args.revoke_devices,
            )
            print(f"Password changed. Devices revoked: {revoked}", file=out)
        elif args.command in ("devices", "revoke-device"):
            owner = await identity.owner()
            if owner is None:
                print("No owner account yet (run create-owner).", file=out)
                return 1
            if args.command == "devices":
                devices = await identity.list_devices(owner.id, include_revoked=args.all)
                for d in devices:
                    state = "revoked" if d.revoked_at else "active"
                    last = d.last_used_at.isoformat(timespec="seconds") if d.last_used_at else "-"
                    print(
                        f"{d.id}  {d.kind:<7} {state:<7} last={last}  ip={d.last_ip or '-'}  "
                        f"{d.name}",
                        file=out,
                    )
                if not devices:
                    print("No devices.", file=out)
            elif args.all:
                count = await identity.revoke_all_devices(owner.id, actor=ADMIN_ACTOR)
                print(f"Revoked {count} device(s).", file=out)
            else:
                await identity.revoke_device(owner.id, UUID(args.device_id), actor=ADMIN_ACTOR)
                print(f"Revoked {args.device_id}.", file=out)
        elif args.command == "audit-verify":
            async with container.db.sessions() as session:
                result = await container.audit.verify(session)
            if result.ok:
                print(f"Audit log intact ({result.entries_checked} entries).", file=out)
            else:
                print(
                    f"AUDIT LOG TAMPERED at entry {result.first_bad_id}: {result.reason} "
                    f"({result.entries_checked} entries verified before it).",
                    file=out,
                )
                return 3
        elif args.command == "rotate-kek":
            async with container.db.transaction() as session:
                count = await container.vault.rotate_kek(session, actor=ADMIN_ACTOR)
                remaining = await container.vault.count_by_key(session)
            print(f"Re-wrapped {count} credential key(s). Keys in use: {remaining}", file=out)
        return 0
    finally:
        await container.aclose()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="verity-admin", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("create-owner", help="Create the single owner account")
    p.add_argument("--email", required=True)
    p.add_argument("--name", required=True, help="Display name")
    p.add_argument("--timezone", default="Asia/Kolkata")
    p.add_argument("--password-stdin", action="store_true", help="Read password from stdin")

    p = sub.add_parser("set-password", help="Change the owner password")
    p.add_argument("--email", required=True)
    p.add_argument("--revoke-devices", action="store_true", help="Also sign out every device")
    p.add_argument("--password-stdin", action="store_true")

    p = sub.add_parser("devices", help="List signed-in devices")
    p.add_argument("--all", action="store_true", help="Include revoked devices")

    p = sub.add_parser("revoke-device", help="Sign a device out (e.g. a lost phone)")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("device_id", nargs="?")
    group.add_argument("--all", action="store_true")

    sub.add_parser("audit-verify", help="Verify the audit log hash chain")
    sub.add_parser("generate-kek", help="Print a new vault key (no database access)")
    sub.add_parser("rotate-kek", help="Re-wrap stored credentials under the active vault key")
    return parser


def main(
    argv: Sequence[str] | None = None, *, stdin: TextIO = sys.stdin, out: TextIO = sys.stdout
) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "generate-kek":
        print(generate_key(), file=out)
        return 0
    try:
        return asyncio.run(_run(args, stdin, out))
    except ConfigurationError as exc:
        print(exc.detail, file=sys.stderr)
        return 2
    except VerityError as exc:
        print(f"Error: {exc.detail}", file=sys.stderr)
        return 1


def run() -> None:  # console script entry point
    raise SystemExit(main())
