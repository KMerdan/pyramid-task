"""Explicit and bounded local maintenance entry points."""
from pyramid_errors import PyramidError
from pyramid_storage_plan import plan_storage, status


def add_commands(sub):
    group = sub.add_parser("storage", help="Inspect local storage and plan verified archive maintenance")
    actions = group.add_subparsers(dest="action", required=True)
    for name in ("status", "plan", "maintain"):
        cmd = actions.add_parser(name)
        cmd.add_argument("--project", required=True)
        cmd.add_argument("--json", action="store_true")
        if name == "status":
            cmd.add_argument("--limit", type=int, default=10000)
            cmd.add_argument("--prior-event-bytes", type=int)
        if name == "maintain":
            cmd.add_argument("--idle", action="store_true", help="Only when no foreground work is ready")
            cmd.add_argument("--apply", action="store_true")


def run(args):
    try:
        if args.action == "status":
            return status(args.project, args.limit, args.prior_event_bytes), 0
        plan = plan_storage(args.project, idle=getattr(args, "idle", False))
        if args.action == "maintain" and args.apply and plan["candidate"]:
            raise PyramidError("Archive writer unavailable. Source retained")
        return plan, 0
    except (OSError, ValueError, KeyError) as error:
        raise PyramidError("Storage unavailable. Check local consistency") from error
