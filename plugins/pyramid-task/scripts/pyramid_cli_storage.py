"""Explicit and bounded local maintenance entry points."""
from pathlib import Path
from zipfile import BadZipFile
import zlib

from pyramid_errors import PyramidError
from pyramid_storage_plan import plan_storage, status


def add_commands(sub):
    group = sub.add_parser("storage", help="Inspect local storage and plan verified archive maintenance")
    actions = group.add_subparsers(dest="action", required=True)
    for name in ("status", "plan", "maintain", "pack", "read", "verify",
                 "offload", "materialize", "recover"):
        cmd = actions.add_parser(name)
        cmd.add_argument("--project", required=True)
        cmd.add_argument("--json", action="store_true")
        if name in ("pack", "read", "verify", "offload", "materialize"):
            cmd.add_argument("--archive", required=True)
        if name in ("offload", "recover"):
            cmd.add_argument("--apply", action="store_true")
            cmd.add_argument("--expected", help="Guard returned by the exact preview")
        if name == "offload":
            cmd.add_argument("--backup", required=True, help="Independent verified package directory")
            cmd.add_argument("--exclusive", action="store_true", help="Confirm exclusive 4.6 access")
        if name == "read":
            cmd.add_argument("--member", required=True)
            cmd.add_argument("--output")
        if name == "status":
            cmd.add_argument("--limit", type=int, default=10000)
            cmd.add_argument("--prior-event-bytes", type=int)
        if name == "maintain":
            cmd.add_argument("--idle", action="store_true", help="Only when no foreground work is ready")
            cmd.add_argument("--apply", action="store_true")


def run(args):
    try:
        if args.action == "recover":
            from pyramid_storage_transaction import recover
            return recover(args.project, apply=args.apply, expected=args.expected), 0
        if args.action == "materialize":
            from pyramid_cold import materialize
            return materialize(args.project, args.archive), 0
        if args.action == "offload":
            from pyramid_cold import offload
            return offload(args.project, args.archive, args.backup, apply=args.apply,
                           expected=args.expected, exclusive=args.exclusive), 0
        if args.action == "status":
            return status(args.project, args.limit, args.prior_event_bytes), 0
        if args.action in ("read", "verify"):
            from pyramid_pack_io import read_or_verify
            return read_or_verify(Path(args.project).expanduser().resolve(), args.archive,
                                  getattr(args, "member", None), getattr(args, "output", None)), 0
        if args.action == "pack":
            from pyramid_packing import pack
            return pack(args.project, args.archive), 0
        plan = plan_storage(args.project, idle=getattr(args, "idle", False))
        if args.action == "maintain" and args.apply and plan["candidate"]:
            from pyramid_packing import pack
            return pack(args.project, plan["candidate"], idle=args.idle), 0
        return plan, 0
    except (OSError, ValueError, KeyError, TypeError, EOFError, BadZipFile, zlib.error) as error:
        raise PyramidError("Storage unavailable. Check local consistency") from error
