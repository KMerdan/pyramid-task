"""Host selection and checked dispatch for a single intent."""
import sys
from pathlib import Path

from pyramid_errors import PyramidError
from pyramid_cli_options import add_version, expected_guard
from pyramid_disclosure import DATA_CLASSES, DECISIONS, PROFILES, save_decision
from pyramid_strategy import CHOICES, assess, confirm
from pyramid_files import load_json, project_lock, project_paths
from pyramid_model_hosts import available_models, run_worker
from pyramid_model_policy import HOSTS, OPERATIONS, ROLES, model_menu, route
from pyramid_stage_runner import add_refused, direct_check, pending_checks, requested_context
from pyramid_stage_context import DEFAULT_CONTEXT_BYTES, PacketTooLarge, budget_report, pack_context
from pyramid_stage_dispatch import active_binding, dispatch_stage, publish_output
from pyramid_state import canonical_sha256


def add_commands(sub):
    parser = sub.add_parser("models", help="Select intent models and dispatch verified role workers")
    actions = parser.add_subparsers(dest="action", required=True)
    activity = actions.add_parser("activity", help="Read local stage attempts and accepted results")
    activity.add_argument("--project", required=True)
    activity.add_argument("--json", action="store_true")
    activity.add_argument("--unbound", action="store_true", help="Only requests without a confirmed plan ID")
    for action in ("catalog", "select", "reselect", "confirm", "context", "preflight", "consent", "run",
                   "pending-checks", "collect", "budget", "diagnose", "pin"):
        cmd = actions.add_parser(action)
        cmd.add_argument("--host", required=True, choices=HOSTS, help="Current coordinating host")
        cmd.add_argument("--project", required=True)
        cmd.add_argument("--json", action="store_true")
        if action == "diagnose":
            cmd.add_argument("--input", required=True, help="Local error text or host error JSON")
        if action == "pin":
            cmd.add_argument("--directory", required=True, help="New private runtime directory outside the project")
        if action == "collect":
            cmd.add_argument("--node", required=True)
            cmd.add_argument("--artifact", action="append", required=True, help="Original full helper output, repeatable")
        if action == "consent":
            cmd.add_argument("--preview", required=True, help="Local models preflight JSON")
            cmd.add_argument("--decision", choices=DECISIONS, required=True)
            cmd.add_argument("--reference", required=True, help="Opaque reference to an explicit user decision")
        if action in ("consent", "preflight", "run"):
            cmd.add_argument("--consent-file", required=action == "consent",
                             help="Local decision record outside the project, never sent to a worker")
        if action in ("select", "confirm"):
            cmd.add_argument("--input", required=action == "confirm", help="Intent brief for assessment")
        if action == "confirm":
            cmd.add_argument("--assessment", required=True)
            cmd.add_argument("--choice", required=True, choices=CHOICES)
            cmd.add_argument("--scope", action="append", default=[])
            cmd.add_argument("--install-lean", action="store_true")
        if action == "select":
            cmd.add_argument("--lean", choices=("on", "off"), help="Explicit choice bypasses strategy assessment")
            cmd.add_argument("--lean-acceptance", nargs="?", const="strict", choices=("auto", "strict"),
                             help="Require Boolean proofs or use auto for compatible outcome branches")
            cmd.add_argument("--install-lean", action="store_true",
                             help="With --lean on, explicitly authorize missing Lean 4 setup via elan")
            cmd.add_argument("--expected-catalog", help="Catalog fingerprint shown to the user")
            for role in ROLES:
                cmd.add_argument("--" + role)
        if action == "reselect":
            # --host names the new coordinating host. All four roles are restated.
            cmd.add_argument("--expected-catalog", required=True, help="Catalog fingerprint shown to the owner")
            for role in ROLES:
                cmd.add_argument("--" + role, required=True)
            cmd.add_argument("--actor", required=True)
            cmd.add_argument("--reason", required=True, help="Cite the owner's approval of the new selections")
            mode = cmd.add_mutually_exclusive_group(required=True)
            mode.add_argument("--preview", action="store_true")
            mode.add_argument("--apply", action="store_true",
                              help="Require --expected-version, --expected-context and --expected-preview")
            cmd.add_argument("--expected-preview", help="Exact preview_sha256 approved by the owner")
            add_version(cmd)
        if action in ("pending-checks", "run"):
            cmd.add_argument("--retry-denied", help="Authorize one send for a stopped --node using its current hold_sha256")
            cmd.add_argument("--approval-reference", help="Owner authorization for this specific send")
        if action in ("select", "confirm", "run"):
            cmd.add_argument("--output", required=True, help="New temporary JSON artifact outside canonical project data")
        if action in ("run", "preflight", "context", "budget"):
            cmd.add_argument("--context-profile", choices=PROFILES, default="full",
                             help="Task and minimal contexts are only for non-submittable drafts")
            cmd.add_argument("--operation", required=True, choices=OPERATIONS)
            cmd.add_argument("--policy", help="Four selected models, for initial planning only")
            cmd.add_argument("--coverage-gate", metavar="FILE|off",
                             help="Approved coverage_gate JSON fragment or off. Use coverage --collect for an approved hard gate.")
        if action in ("run", "preflight", "context", "budget", "pending-checks"):
            cmd.add_argument("--node")
            cmd.add_argument("--context-bytes", type=int, default=DEFAULT_CONTEXT_BYTES,
                             help="UTF-8 byte budget for automatic stage context (default 49152)")
        if action in ("run", "preflight"):
            cmd.add_argument("--recipient", help="Non-secret provider/account label for local scope comparison")
            cmd.add_argument("--data-class", action="append", choices=DATA_CLASSES, default=[],
                             help="Declare each category in the explicit input")
            if action == "preflight":
                cmd.add_argument("--show-prompt", action="store_true", help="Include the draft text in local preview JSON")
            if action == "run":
                cmd.add_argument("--expected-prompt-sha256", help="Require an exact local preview match")
            cmd.add_argument("--review-base", help="Prior sanitized input for a changes-only node review")
            cmd.add_argument("--review-keep", action="append", default=[], metavar="SYMBOL",
                             help="Retain all occurrences of this case or symbol and surrounding lines (repeatable)")
            cmd.add_argument("--brief", help="Original assessed brief for initial planning")
            cmd.add_argument("--input", required=True, help="UTF-8 instructions and scoped evidence for the worker")


def select_policy(menu, choices):
    models = menu["models"]
    values = {m["value"] for m in models}
    if all(v is None for v in choices.values()) and sys.stdin.isatty():
        by_number = {str(i): entry for i, entry in enumerate(models, 1)}
        numbers = {m["value"]: number for number, m in by_number.items()}
        for number, m in by_number.items():
            print(f"{number}. {m['label']} ({m['value']})", file=sys.stderr)
        defaults = [numbers[menu["suggestions"][r]] for r in ROLES]
        print("Plan / Execute / Check / Advise — model numbers (Enter accepts "
              + " / ".join(defaults) + "): ", end="", file=sys.stderr, flush=True)
        line = sys.stdin.readline()
        if not line:
            raise PyramidError("Model selection cancelled")
        indices = line.replace("/", " ").split() or defaults
        if len(indices) != 4 or any(i not in by_number for i in indices):
            raise PyramidError("Select four listed model numbers, in role order")
        choices = {r: by_number[i]["value"] for r, i in zip(ROLES, indices)}
    if any(v not in values for v in choices.values()):
        raise PyramidError("Choose all four roles from the current host catalog")
    policy = {"host": menu["host"], "roles": choices}
    if menu["host"] == "claude":
        resolved = {m["value"]: m.get("resolved") for m in models}
        if not all(resolved[v] for v in choices.values()):
            raise PyramidError("Claude did not resolve a selected alias to a verifiable model ID")
        policy["resolved"] = {role: resolved[value] for role, value in choices.items()}
    return policy


def output_path(paths, name):
    path = Path(name).expanduser().resolve()
    if path.exists() or path.is_relative_to(paths["meta"]) or path.is_relative_to(paths["docs"]):
        raise PyramidError("Use a new output file outside .pyramid and docs/tasks")
    if not path.parent.is_dir():
        raise PyramidError("Output directory does not exist")
    return path


def prepare_context(args, paths):
    initial = args.operation == "plan"
    preview = args.action in ("preflight", "budget")
    if args.context_bytes < 0:
        raise PyramidError("Context budget must be nonnegative")
    policy = None
    if args.context_profile != "full" and (not args.node or args.operation not in ("work", "review", "advise")):
        raise PyramidError("Drafts require a node and work, review or advise")
    if initial != bool(args.policy) or (initial and args.node):
        raise PyramidError("Only initial planning takes --policy and requires it; omit --node")
    gate_file = getattr(args, "coverage_gate", None)
    if gate_file is not None and not initial:
        raise PyramidError("Only initial planning accepts --coverage-gate")
    if initial:
        policy = load_json(Path(args.policy))
        selection = route(policy, "plan")
        from pyramid_coverage_planning import planning_decision
        decision = planning_decision(paths["root"], gate_file)
        from pyramid_rule_scope import planning_rules
        required = {"role": selection["role"], "operation": "plan", "node": None,
                    "plan_id": None, "revision": None, "guard": None, **decision}
        rules = planning_rules(paths)
        if rules:
            required["project_rules"] = rules
        memory = pack_context(required, [], args.context_bytes, preview=preview)
    else:
        if not paths["plan"].is_file():
            raise PyramidError("A published Pyramid plan is required for this stage")
        with project_lock(paths):
            selection, memory = active_binding(paths["root"], args.operation, args.node, args.context_bytes,
                                               profile=args.context_profile, preview=preview)
    if selection["host"] != args.host:
        raise PyramidError(f"This intent selected {selection['host']}; current host is {args.host}")
    return selection, memory, policy


def run(args):
    paths = project_paths(args.project)
    try:
        if args.action == "activity":
            from pyramid_activity import activity_summary
            from pyramid_storage import load_project
            plan = state = None
            if not args.unbound:
                paths, plan, state = load_project(paths["root"], recover=False)
            return activity_summary(paths, plan, state), 0
        if args.action == "pin":
            from pyramid_runtime_pin import pin_runtime
            return pin_runtime(paths["root"], args.directory), 0
        if args.action == "diagnose":
            from pyramid_interruptions import diagnose
            return diagnose(Path(args.input).expanduser().read_text(encoding="utf-8")), 0
        if args.action == "budget":
            return budget_report(prepare_context(args, paths)[1], args.context_bytes), 0
        if args.action == "collect":
            from pyramid_helper_results import collect
            return collect(paths, args.host, args.node, args.artifact), 0
        if args.action == "consent":
            return save_decision(paths["root"], args.host, load_json(Path(args.preview)),
                                 args.consent_file, args.decision, args.reference), 0
        if args.action == "confirm":
            output = output_path(paths, args.output)
            brief = Path(args.input).read_text(encoding="utf-8").strip()
            record = load_json(Path(args.assessment))
            policy = confirm(record, args.host, paths["root"], brief, args.choice, args.scope)
            if policy.get("lean"):
                from pyramid_lean_setup import choose
                if not choose(approved=args.install_lean):
                    policy = confirm(record, args.host, paths["root"], brief, "off", [])
            elif args.install_lean:
                raise PyramidError("Installation requires a confirmed Lean scope")
            publish_output(output, policy)
            return policy, 0
        if args.action == "reselect":
            if not args.expected_catalog.strip():
                raise PyramidError("models reselect requires a nonempty --expected-catalog from models catalog")
            if args.apply and (args.expected_version is None or not (args.expected_context or "").strip()):
                raise PyramidError("models reselect --apply requires --expected-version and --expected-context "
                                   "from the preview")
            if args.apply and not (args.expected_preview or "").strip():
                raise PyramidError("models reselect --apply requires --expected-preview from the approved preview")
        if args.action in ("select", "catalog", "reselect"):
            menu = model_menu(args.host, available_models(args.host, paths["root"]))
            menu["catalog_sha256"] = canonical_sha256([args.host, menu["models"]])
            if args.action == "catalog":
                return menu, 0
            if args.expected_catalog and args.expected_catalog != menu["catalog_sha256"]:
                raise PyramidError("The displayed model catalog changed; refresh the four-role selection")
            if args.action == "reselect":
                from pyramid_model_reselect import reselect_models
                chosen = select_policy(menu, {r: getattr(args, r) for r in ROLES})
                return reselect_models(paths["root"], chosen, menu["catalog_sha256"], args.actor, args.reason,
                                       args.apply, expected_guard(args), expected_preview=args.expected_preview), 0
            if args.install_lean and args.lean != "on":
                raise PyramidError("--install-lean requires --lean on and explicit installation consent")
            output = output_path(paths, args.output)
            policy = select_policy(menu, {r: getattr(args, r) for r in ROLES})
            lean = args.lean
            if lean is None and not args.lean_acceptance:
                if not args.input:
                    raise PyramidError("Provide --input BRIEF to assess before choosing, or specify --lean on|off")
                brief = Path(args.input).read_text(encoding="utf-8").strip()
                from pyramid_model_activity import Attempts
                with Attempts(run_worker, "assess") as worker:
                    review = assess(policy, brief, paths["root"], worker)
                publish_output(output, review)
                return review, 0
            if lean != "off":
                from pyramid_lean_setup import choose
                if choose(approved=args.install_lean):
                    policy["lean"] = True
            if args.lean_acceptance:
                if not policy.get("lean"):
                    raise PyramidError("--lean-acceptance requires Lean planning")
                policy["lean_acceptance"] = True if args.lean_acceptance == "strict" else "auto"
            publish_output(output, policy)
            return policy, 0
        if args.action == "pending-checks":
            checks = pending_checks(args.project, args.node, args.context_bytes, host=args.host,
                                    retry_denied=args.retry_denied, approval_reference=args.approval_reference)
            return {"stage_checks": checks}, int(any(c["status"] != "ready" and (
                "interruption" in c or c["status"] == "retryable") for c in checks))
        if args.action == "context":
            return prepare_context(args, paths)[1], 0
        preview = args.action == "preflight"
        if preview and args.show_prompt and args.context_profile == "full":
            raise PyramidError("--show-prompt is limited to drafts")
        output = None if preview else output_path(paths, args.output)
        if args.review_base is not None and args.context_profile != "full":
            raise PyramidError("Use a separate review for --review-base and a limited draft")
        if args.review_base is not None and (args.operation != "review" or not args.node):
            raise PyramidError("--review-base requires --operation review and --node")
        if (args.review_base is not None) != bool(args.review_keep):
            raise PyramidError("Supply --review-base and --review-keep together for a known case")
        try:
            selection, memory, policy = prepare_context(args, paths)
        except PacketTooLarge as exc:
            # The first packet can exceed the budget before direct_check gets a chance to run.
            if not preview and args.operation == "audit":
                add_refused(paths, args.node, exc)
            raise
        instructions = Path(args.input).expanduser().read_text(encoding="utf-8").strip()
        base = Path(args.review_base).expanduser().read_text(encoding="utf-8").strip() if args.review_base is not None else None
        if policy and "strategy" in policy:
            brief = Path(args.brief).read_text(encoding="utf-8").strip() if args.brief else instructions
            if canonical_sha256(brief) != policy["strategy"]["brief_sha256"]:
                raise PyramidError("Intent changed. Supply the assessed --brief or reassess")
            if args.brief:
                instructions = brief + "\n" + instructions
        dispatch = dispatch_stage
        retry = {}
        if preview and args.operation == "audit":
            # Preview exactly what the next approved request would send.
            retry = dict(requests=[requested_context(paths, selection)])
        elif args.operation == "audit":
            dispatch = direct_check
            retry = dict(retry_denied=args.retry_denied, approval_reference=args.approval_reference)
        elif not preview and (args.retry_denied is not None or args.approval_reference is not None):
            raise PyramidError("Only an audit can retry a denied Check")
        return dispatch(paths, args.operation, args.node, args.context_bytes, selection, memory,
                        instructions, output, worker=run_worker, policy=policy,
                        preflight=preview, review_base=base, review_keep=args.review_keep,
                        recipient=args.recipient, classes=args.data_class, consent_file=args.consent_file,
                        show_prompt=getattr(args, "show_prompt", False),
                        expected_prompt=getattr(args, "expected_prompt_sha256", None), **retry), 0
    except OSError as exc:
        raise PyramidError(str(exc)) from exc
