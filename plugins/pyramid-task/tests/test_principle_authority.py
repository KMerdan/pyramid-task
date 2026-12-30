"""Independent CLI checks for project-rule authority and the existing V3 path."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from jsonschema import Draft202012Validator
from referencing import Registry, Resource


PLUGIN = Path(__file__).resolve().parents[1]
RUNTIME = PLUGIN / "scripts/pyramid.py"
RUNNER_RULE = "RULE-RUNNER-INDEPENDENT"
STATEMENT = "The runner executes with the editor closed."
OBLIGATION = "Run the matrix and record the executor in each case."
GRANT = "Applies to this project and later intents."
SOURCE = "design/runner.md"
QUOTE = f"{STATEMENT}\n\n{GRANT}"


class RuleFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="pyramid-rule-authority-")
        self.addCleanup(temporary.cleanup)
        self.box = Path(temporary.name).resolve()
        home = self.box / "home"
        home.mkdir()
        self.project = self.box / "project"
        self.project.mkdir()
        self.metadata = self.project / ".pyramid"
        self.env = {
            "PATH": os.pathsep.join((str(Path(sys.executable).parent), "/usr/bin", "/bin")),
            "HOME": str(home), "XDG_STATE_HOME": str(home / "state"), "XDG_CONFIG_HOME": str(home / "config"),
            "CODEX_HOME": str(home / "codex"), "CLAUDE_CONFIG_DIR": str(home / "claude"),
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "TMPDIR": str(self.box),
            "PYRAMID_USAGE": "off", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1",
        }

    def artifact(self, name, value):
        path = self.box / name
        path.write_text(json.dumps(value, ensure_ascii=False) + "\n", encoding="utf-8")
        return path

    def cli(self, *args, expected=0):
        command = [sys.executable, "-B", str(RUNTIME), *map(str, args), "--project", str(self.project), "--json"]
        result = subprocess.run(
            command, env=self.env, cwd=self.project, stdin=subprocess.DEVNULL,
            text=True, encoding="utf-8", capture_output=True, timeout=40,
        )
        self.assertEqual(expected, result.returncode, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def canonical(self):
        """Include the bytes of canonical records and events on refused operations."""
        files = [self.metadata / name for name in (
            "project.json", "head.json", "plan.json", "state.json", "baseline.json", "assurance.json",
        )]
        for folder in ("events", "history"):
            files.extend((self.metadata / folder).rglob("*.json"))
        return {file.relative_to(self.metadata).as_posix(): hashlib.sha256(file.read_bytes()).hexdigest()
                for file in files if file.is_file()}

    def create_legacy(self):
        self.cli("create", "--mode", "greenfield", "--plan", PLUGIN / "assets/example-plan.json",
                 "--actor", "fixture-planner")

    def document(self, path=SOURCE, text=None):
        source = self.project / path
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text(text or f"{QUOTE}\n\n{OBLIGATION}\n", encoding="utf-8")
        return source

    def proposal(self, **changes):
        return {
            "id": RUNNER_RULE, "action": "record", "base_revision": 0, "statement": STATEMENT,
            "source": {"kind": "document", "location": SOURCE, "quote": QUOTE},
            "decision": {"maker": "fixture-owner", "basis": "Synthetic design decision"},
            "scope": {"level": "project", "components": [], "paths": ["src/runner/**"]},
            "authority": "mandatory", "obligation": OBLIGATION, "reason": "Verify executor identity",
            **changes,
        }

    def plan_with(self, name, *proposals, plan_id=None):
        plan = json.loads((PLUGIN / "assets/example-plan.json").read_text(encoding="utf-8"))
        if proposals:
            plan["rule_proposals"] = list(proposals)
        if plan_id:
            plan["plan_id"] = plan_id
        return self.artifact(name, plan)

    def replan(self, source, *extra, apply=False, expected=0):
        return self.cli("replan", "--apply" if apply else "--preview", "--plan", source,
                        "--actor", "fixture-planner", "--reason", "Review a rule proposal", *extra, expected=expected)

    def approval(self, digest, actor="fixture-owner", reference="fixture-owner-authorized-rule"):
        return "--approved-by", actor, "--approval-reference", reference, "--approved-rules-sha256", digest

    def refuse_replan(self, source, error, *extra, apply=False):
        before = self.canonical()
        response = self.replan(source, *extra, apply=apply, expected=2)
        self.assertFalse(response["ok"])
        self.assertIn(error, response["error"])
        self.assertEqual(before, self.canonical())
        return response

    def approve_replan(self, source):
        preview = self.replan(source)["rules"]
        self.assertRegex(preview["rules_sha256"], r"^[a-f0-9]{64}$")
        self.replan(source, *self.approval(preview["rules_sha256"]), apply=True)
        return preview

    def rules(self, *, full=False):
        before = self.canonical()
        args = ("--full",) if full else ()
        report = self.cli("inspect", "--rules", *args)
        self.assertEqual(before, self.canonical())
        self.assertEqual("pyramid-rule-view-v1", report["schema"])
        return report

    def by_id(self, *, full=False):
        return {item["id"]: item for item in self.rules(full=full)["rules"]}

    def start_intent(self, source, *, approve_rule=False):
        arguments = ("new-intent", "--plan", source, "--actor", "fixture-planner", "--reason", "Switch fixture intent")
        before = self.canonical()
        preview = self.cli(*arguments, "--preview")
        self.assertEqual(before, self.canonical())
        self.assertEqual("preview", preview["status"])
        approval = self.approval(preview["rules"]["rules_sha256"]) if approve_rule else (
            "--approved-by", "fixture-owner", "--approval-reference", "fixture-lifecycle-approval",
        )
        self.cli(*arguments, "--apply", "--approved-new-intent-sha256", preview["new_intent_sha256"], *approval)
        return preview

    def work_result(self, claim, nid):
        return {
            "schema": "agent-result-v1", "task": nid, "outcome": "implemented", "changed_files": [],
            "checks": [{"command": "fixture review", "result": "passed"}],
            "acceptance_evidence": [
                {"criterion": item["id"], "result": "passed", "reference": "synthetic legacy fixture"}
                for item in claim["acceptance_criteria"]
            ],
            "discovered_risks": [], "suggested_graph_changes": [],
        }

    def review_result(self, nid):
        return {
            "schema": "audit-result-v1", "target": nid, "result": "pass", "affected_claims": [nid],
            "checks": [{"id": "fixture-review", "result": "passed", "evidence": ["synthetic legacy fixture"]}],
            "recommended_action": "advance",
        }


class PrincipleAuthorityTests(RuleFixture):
    def test_unapproved_project_document_cannot_authorize_its_own_rule(self):
        self.create_legacy()
        self.document()
        source = self.plan_with("proposed-rule.json", self.proposal())
        before = self.canonical()
        preview = self.replan(source)
        self.assertIn("rules", preview)
        changes = preview["rules"]["changes"]
        self.assertEqual(1, len(changes))
        change, = changes
        self.assertEqual(RUNNER_RULE, change["id"])
        self.assertEqual("observed", change["without_approval"]["authority"])
        self.assertEqual("intent", change["without_approval"]["scope"]["level"])
        self.assertEqual(before, self.canonical())

    def test_inline_authorization_field_invalidates_the_whole_candidate(self):
        self.create_legacy()
        self.document()
        source = self.plan_with("self-approved.json", self.proposal(authorization={"approved_by": "fixture-owner"}))
        for apply in (False, True):
            with self.subTest(apply=apply):
                self.refuse_replan(source, "rule_proposals[", apply=apply)

    def test_source_bytes_and_all_explicit_approval_fields_bind_the_preview(self):
        self.create_legacy()
        self.document()
        source = self.plan_with("bound.json", self.proposal())
        before = self.canonical()
        first = self.replan(source)["rules"]["rules_sha256"]
        self.assertRegex(first, r"^[a-f0-9]{64}$")
        self.assertEqual(before, self.canonical())
        for flags, error in (
            (("--approved-rules-sha256", first), "requires --approved-by, --approval-reference and --approved-rules-sha256"),
            (self.approval(first, actor="fixture-planner"), "cannot approve"),
            (self.approval(first, reference=".pyramid/plan.json"), "approval reference"),
            (self.approval(first, reference="docs/tasks/README.md"), "approval reference"),
        ):
            with self.subTest(flags=flags):
                self.refuse_replan(source, error, *flags, apply=True)

        self.document(text=f"{QUOTE}\n\n{OBLIGATION}\n\nNew source revision.\n")
        self.refuse_replan(source, "Approved rules hash does not match", *self.approval(first), apply=True)
        fresh = self.approve_replan(source)
        self.assertNotEqual(first, fresh["rules_sha256"])
        changed, = fresh["changes"]
        self.assertEqual((0, 1), (changed["from_revision"], changed["to_revision"]))
        self.assertEqual("mandatory", changed["record"]["authority"])
        item = self.by_id()[RUNNER_RULE]
        self.assertEqual((1, "mandatory", "project"), (item["revision"], item["authority"], item["scope"]["level"]))
        self.assertEqual("owner", item["authorization"]["kind"])
        self.assertNotEqual(before["head.json"], self.canonical()["head.json"])

    def test_repeated_proposals_and_duplicate_source_do_not_add_a_rule_revision(self):
        self.create_legacy()
        self.document()
        source = self.plan_with("first-draft.json", self.proposal())
        self.replan(source, apply=True)
        original = self.by_id(full=True)
        self.replan(source, apply=True)
        self.assertEqual(original, self.by_id(full=True))
        self.assertEqual((1, "observed"), (original[RUNNER_RULE]["revision"], original[RUNNER_RULE]["authority"]))
        same_revision = self.plan_with(
            "restated.json", self.proposal(action="revise", base_revision=1, reason="Record a different explanation")
        )
        self.replan(same_revision, apply=True)
        self.assertEqual(original, self.by_id(full=True))
        duplicate = self.plan_with("duplicate.json", self.proposal(id="RULE-DUPLICATE"))
        preview = self.replan(duplicate)["rules"]
        self.assertEqual([], preview["changes"])
        self.assertEqual(f"duplicate-of:{RUNNER_RULE}", preview["unchanged"][0]["reason"])
        self.replan(duplicate, apply=True)
        self.assertEqual(original, self.by_id(full=True))

    def test_revision_and_retirement_need_their_own_approval_and_a_current_base(self):
        self.create_legacy()
        self.document()
        establishment = self.approve_replan(self.plan_with("initial.json", self.proposal()))
        replacement_statement = "The runner owns execution in headless operation and never falls back to the editor."
        replacement_quote = f"{replacement_statement}\n\n{GRANT}"
        self.document("design/revised.md", f"{replacement_quote}\n\n{OBLIGATION}\n")
        change = self.proposal(
            action="revise", base_revision=1, statement=replacement_statement,
            source={"kind": "document", "location": "design/revised.md", "quote": replacement_quote},
        )
        source = self.plan_with("revise.json", change)
        before = self.canonical()
        preview = self.replan(source)["rules"]
        self.assertTrue(preview["approval_required"])
        row, = preview["changes"]
        # Present and null: applying without approval refuses the whole submission.
        self.assertIn("without_approval", row)
        self.assertIsNone(row["without_approval"])
        self.assertEqual((1, 2), (row["from_revision"], row["to_revision"]))
        self.assertEqual(before, self.canonical())
        refused = self.refuse_replan(source, "needs the owner's approval", apply=True)
        self.assertIn(SOURCE, refused["error"])
        self.assertIn("design/revised.md", refused["error"])
        self.refuse_replan(source, "Approved rules hash does not match",
                           *self.approval(establishment["rules_sha256"]), apply=True)
        self.replan(source, *self.approval(preview["rules_sha256"]), apply=True)
        # A stale request on the standing passage is answered before the revision check
        # (contract section 5). It is not pending, so no later approval can pick it up.
        reread = self.plan_with(
            "reread.json", {**change, "statement": "A change based on the replaced revision.", "reason": "Stale review"}
        )
        report = self.replan(reread)["rules"]
        self.assertEqual(([], None), (report["changes"], report["rules_sha256"]))
        self.assertEqual([{"id": RUNNER_RULE, "revision": 2, "reason": "same-source"}], report["unchanged"])
        # A stale request that quotes anything else is refused.
        late = self.document_proposal(RUNNER_RULE, "A change from another passage.", "design/late.md",
                                      action="revise", base_revision=1)
        stale = self.plan_with("stale.json", late)
        for apply in (False, True):
            self.refuse_replan(stale, "is based on revision", apply=apply)

        retirement = self.plan_with("retire.json", {
            "id": RUNNER_RULE, "action": "retire", "base_revision": 2,
            "source": change["source"], "decision": change["decision"], "reason": "Owner retired the design obligation",
        })
        preview = self.replan(retirement)["rules"]
        self.assertTrue(preview["approval_required"])
        row, = preview["changes"]
        self.assertEqual(("retire", 2, 3), (row["action"], row["from_revision"], row["to_revision"]))
        self.refuse_replan(retirement, "needs the owner's approval", apply=True)
        self.replan(retirement, *self.approval(preview["rules_sha256"]), apply=True)
        repeated = self.replan(retirement)["rules"]
        self.assertEqual([], repeated["changes"])
        self.assertEqual([{"id": RUNNER_RULE, "revision": 3, "reason": "same-proposal"}], repeated["unchanged"])
        retired = self.by_id(full=True)[RUNNER_RULE]
        self.assertEqual((3, "retired", False), (retired["revision"], retired["status"], retired["in_force"]))
        self.assertEqual([(1, SOURCE), (2, "design/revised.md")],
                         [(item["revision"], item["source"]["location"]) for item in retired["history"]])

    def test_intent_and_unverified_or_repeated_sources_do_not_expand_scope(self):
        self.create_legacy()
        base = json.loads((PLUGIN / "assets/example-plan.json").read_text(encoding="utf-8"))
        quote = base["intent"]["constraints"][0]
        intent = self.proposal(id="RULE-INTENT", statement=quote,
                               source={"kind": "intent", "location": "constraints", "quote": quote})
        observed = self.proposal(id="RULE-REPEATED", source={
            "kind": "observation", "location": "result:TASK-201", "quote": "A worker recommends the check.",
        })
        absent = self.proposal(id="RULE-ABSENT", source={
            "kind": "document", "location": "design/absent.md", "quote": "Unverified fixture quote.",
        })
        self.replan(self.plan_with("local.json", intent, observed, absent), apply=True)
        rules = self.by_id()
        self.assertEqual(("established", "intent", True), (
            rules["RULE-INTENT"]["authority"], rules["RULE-INTENT"]["scope"]["level"],
            rules["RULE-INTENT"]["in_force"],
        ))
        for name in ("RULE-REPEATED", "RULE-ABSENT"):
            item = rules[name]
            self.assertEqual(("observed", "intent"), (item["authority"], item["scope"]["level"]))
        self.assertIn("source-unverified", {value["code"] for value in rules["RULE-ABSENT"]["unresolved"]})
        self.cli("archive", "--actor", "fixture-owner", "--reason", "Keep the first scope")
        self.start_intent(self.plan_with("successor.json", observed, plan_id="PLAN-SUCCESSOR"))
        later = self.by_id()
        self.assertFalse(later.get("RULE-INTENT", {}).get("in_force", False))
        self.assertEqual(("observed", "intent"), (later["RULE-REPEATED"]["authority"],
                                                   later["RULE-REPEATED"]["scope"]["level"]))

    def test_designated_policy_needs_complete_named_passages_and_current_revision(self):
        self.create_legacy()
        policy = "design/policy.md"
        title = "This file establishes runner policy for the whole project."
        named = "RULE-NAMED"
        partial = "RULE-FRAGMENT"
        new = "RULE-LATE"
        text = (f"{title}\n\n- {named}: {STATEMENT}\n- {named} evidence: {OBLIGATION}\n\n"
                f"- {partial}: Never bypass the runner proof.\n- {partial} evidence: {OBLIGATION}\n")
        self.document(policy, text)
        designation = self.proposal(
            id="RULE-DESIGNATION", statement=title, policy=True,
            source={"kind": "document", "location": policy, "quote": title},
        )
        self.approve_replan(self.plan_with("designate.json", designation))
        valid = self.proposal(id=named, source={"kind": "document", "location": policy, "quote": STATEMENT})
        fragment = self.proposal(id=partial, statement="bypass the runner proof.",
                                 source={"kind": "document", "location": policy, "quote": "bypass the runner proof."})
        self.replan(self.plan_with("named.json", valid, fragment), apply=True)
        rules = self.by_id()
        self.assertEqual(("mandatory", "project", "policy"),
                         (rules[named]["authority"], rules[named]["scope"]["level"], rules[named]["authorization"]["kind"]))
        # Contract correction 4: a fragment the policy does not state by ID is advisory only.
        self.assertEqual(("observed", "intent"), (rules[partial]["authority"], rules[partial]["scope"]["level"]))

        late = "Document a new fallback-free execution mode."
        self.document(policy, text + f"\n- {new}: {late}\n- {new} evidence: {OBLIGATION}\n")
        changed = self.proposal(id=new, statement=late, source={"kind": "document", "location": policy, "quote": late})
        self.replan(self.plan_with("policy-with-new-bytes.json", changed), apply=True)
        current = self.by_id()
        self.assertEqual("changed", current["RULE-DESIGNATION"]["source_status"])
        self.assertEqual(("observed", "intent"), (current[new]["authority"], current[new]["scope"]["level"]))

    def test_conflict_displays_both_sources_and_retirement_can_name_replacement(self):
        self.create_legacy()
        self.document()
        opposite_path = "design/opposing.md"
        opposite_statement = "The editor is allowed to own preview execution."
        self.document(opposite_path, f"{opposite_statement}\n\n{OBLIGATION}\n")
        other = self.proposal(
            id="RULE-OTHER", statement=opposite_statement, conflicts_with=[RUNNER_RULE],
            source={"kind": "document", "location": opposite_path, "quote": opposite_statement},
        )
        self.approve_replan(self.plan_with("different-sources.json", self.proposal(), other))
        item, = self.rules()["conflicts"]
        self.assertEqual({RUNNER_RULE, "RULE-OTHER"}, set(item["rules"]))
        self.assertEqual({SOURCE, opposite_path}, {source["location"] for source in item["sources"]})
        self.assertIsNone(item["controlling"])
        self.assertTrue(item["question"])
        retirement = {
            "id": RUNNER_RULE, "action": "retire", "base_revision": 1, "replaced_by": "RULE-OTHER",
            "source": self.proposal()["source"], "decision": self.proposal()["decision"], "reason": "Superseded",
        }
        self.approve_replan(self.plan_with("replacement.json", retirement))
        result = self.by_id(full=True)
        self.assertTrue(result["RULE-OTHER"]["in_force"])
        self.assertEqual(("retired", "RULE-OTHER"), (result[RUNNER_RULE]["status"], result[RUNNER_RULE]["replaced_by"]))
        self.assertEqual([], self.rules()["conflicts"])

    def test_switch_reset_and_old_restore_keep_project_revisions_without_reviving_rules(self):
        self.create_legacy()
        self.document()
        narrow = self.proposal(id="RULE-SCOPE", source={"kind": "document", "location": "design/scope.md", "quote": QUOTE})
        local = self.proposal(id="RULE-LOCAL", scope={"level": "intent"},
                              source={"kind": "document", "location": "design/local.md", "quote": QUOTE})
        for path in ("design/scope.md", "design/local.md"):
            self.document(path)
        self.approve_replan(self.plan_with("first-rules.json", self.proposal(), narrow, local))
        archive = self.cli("archive", "--actor", "fixture-owner", "--reason", "Keep an older revision")["archive_id"]
        old_state = self.metadata / "archives" / archive / ".pyramid/state.json"
        archived_bytes = old_state.read_bytes()
        self.start_intent(self.plan_with("switch.json", plan_id="PLAN-SECOND"))
        after_switch = self.by_id(full=True)
        self.assertTrue(after_switch[RUNNER_RULE]["in_force"])
        self.assertTrue(after_switch["RULE-SCOPE"]["in_force"])
        self.assertFalse(after_switch.get("RULE-LOCAL", {}).get("in_force", False))
        retirement = {
            "id": RUNNER_RULE, "action": "retire", "base_revision": 1,
            "source": self.proposal()["source"], "decision": self.proposal()["decision"], "reason": "Owner ends the rule",
        }
        narrowed = dict(narrow, action="revise", base_revision=1, scope={"level": "intent"})
        self.approve_replan(self.plan_with("new-revisions.json", retirement, narrowed, plan_id="PLAN-SECOND"))
        self.cli("reset", "--plan", self.plan_with("reset.json", plan_id="PLAN-THIRD"),
                 "--actor", "fixture-owner", "--reason", "Exercise reset")
        self.cli("restore", "--archive", archive, "--actor", "fixture-owner", "--reason", "Open older state")
        result = self.by_id(full=True)
        for name in (RUNNER_RULE, "RULE-SCOPE"):
            self.assertEqual((2, False), (result[name]["revision"], result[name]["in_force"]))
            self.assertEqual([1], [item["revision"] for item in result[name]["history"]])
        self.assertEqual("retired", result[RUNNER_RULE]["status"])
        self.assertEqual("intent", result["RULE-SCOPE"]["scope"]["level"])
        self.assertEqual(archived_bytes, old_state.read_bytes())
        self.assertTrue(self.cli("validate")["valid"])

    def test_new_intent_first_approval_publishes_schema_valid_records_and_events(self):
        self.document()
        source = self.plan_with("planned.json", self.proposal())
        preview = self.start_intent(source, approve_rule=True)
        files = {
            name.name.removesuffix(".schema.json"): json.loads(name.read_bytes())
            for name in (PLUGIN / "schemas").glob("*.schema.json")
        }
        registry = Registry().with_resources((document["$id"], Resource.from_contents(document))
                                             for document in files.values() if "$id" in document)

        def validator(name):
            return Draft202012Validator(files[name], registry=registry)

        validator("plan").validate(json.loads(source.read_bytes()))
        validator("new-intent-preview").validate(preview)
        state = json.loads((self.metadata / "state.json").read_bytes())
        validator("state").validate(state)
        records = state["rules"]["records"]
        rule = self.by_id()[RUNNER_RULE]
        self.assertEqual(("mandatory", 1, "project"), (rule["authority"], rule["revision"], rule["scope"]["level"]))
        records[RUNNER_RULE][0]["revision"] = "1"
        self.assertFalse(validator("state").is_valid(state))

        head = json.loads((self.metadata / "head.json").read_bytes())
        event = json.loads((self.metadata / "events" / (head["event"]["id"] + ".json")).read_bytes())
        validator("event").validate(event)
        self.assertEqual([{"id": RUNNER_RULE, "revision": 1, "action": "record", "authority": "mandatory"}],
                         event["payload"]["rules"]["recorded"])

    def test_worker_result_and_audit_text_do_not_publish_rules(self):
        self.create_legacy()
        self.document()
        nid = "RESEARCH-101"
        claim = self.cli("take", "--node", nid, "--actor", "fixture-worker")["packet"]
        response = self.work_result(claim, nid)
        response["rule_proposals"] = [self.proposal()]
        self.cli("update", "--node", nid, "--actor", "fixture-worker", "--status", "implemented",
                 "--result", self.artifact("work-with-extra.json", response), "--expected-guard", claim["mutation_guard"])
        audit = self.review_result(nid)
        audit["rule_proposals"] = [self.proposal()]
        self.cli("audit", "--node", nid, "--actor", "fixture-reviewer", "--result", "pass",
                 "--evidence", self.artifact("audit-with-extra.json", audit))
        self.assertEqual([], self.rules()["rules"])

    def test_invalid_proposals_and_unknown_rule_references_reject_without_writes(self):
        self.create_legacy()
        self.document()
        cases = (
            ("duplicate-ids", (self.proposal(), self.proposal()), "rule_proposals["),
            ("empty-obligation", (self.proposal(obligation=""),), "rule_proposals["),
            ("unknown-conflict", (self.proposal(conflicts_with=["RULE-UNRECORDED"]),), "names unknown rule"),
        )
        for label, proposals, error in cases:
            path = self.plan_with(label + ".json", *proposals)
            for apply in (False, True):
                with self.subTest(label=label, apply=apply):
                    self.refuse_replan(path, error, apply=apply)


    def test_v3_project_without_a_rule_keeps_native_lifecycle(self):
        self.create_legacy()
        nid = "RESEARCH-101"
        claim = self.cli("take", "--node", nid, "--actor", "fixture-worker")["packet"]
        result = self.artifact("legacy-result.json", self.work_result(claim, nid))
        self.cli("update", "--node", nid, "--actor", "fixture-worker", "--status", "implemented",
                 "--result", result, "--expected-guard", claim["mutation_guard"])
        audit = self.artifact("legacy-audit.json", self.review_result(nid))
        self.cli("audit", "--node", nid, "--actor", "fixture-reviewer", "--result", "pass", "--evidence", audit)
        before = self.canonical()
        self.assertEqual("passed", self.cli("inspect", "--node", nid)["verification"])
        self.assertTrue(self.cli("validate")["valid"])
        self.assertEqual(before, self.canonical())
        manifest = json.loads((self.metadata / "project.json").read_text(encoding="utf-8"))
        self.assertEqual((3, "greenfield"), (manifest["format_version"], manifest["mode"]))
        self.assertNotIn("rules", json.loads((self.metadata / "state.json").read_bytes()))


    # Shapes, visibility and refusal without partial writes -------------------

    def archives(self):
        folder = self.metadata / "archives"
        return {item.relative_to(folder).as_posix(): hashlib.sha256(item.read_bytes()).hexdigest()
                for item in folder.rglob("*") if item.is_file()} if folder.is_dir() else {}

    def document_proposal(self, rid, statement, path, **changes):
        self.document(path, f"{statement}\n\n{OBLIGATION}\n")
        return self.proposal(id=rid, statement=statement,
                             source={"kind": "document", "location": path, "quote": statement}, **changes)

    def validator(self, name):
        files = {path.name.removesuffix(".schema.json"): json.loads(path.read_bytes())
                 for path in (PLUGIN / "schemas").glob("*.schema.json")}
        registry = Registry().with_resources((document["$id"], Resource.from_contents(document))
                                             for document in files.values() if "$id" in document)
        return Draft202012Validator(files[name], registry=registry)

    def test_without_approval_has_three_shapes_and_the_schema_rejects_bare_strings(self):
        self.create_legacy()
        self.document()
        advisory = self.proposal(authority="observed", scope={"level": "intent"}, obligation=None)
        self.replan(self.plan_with("base.json", advisory), apply=True)
        reworded = {**advisory, "action": "revise", "base_revision": 1, "reason": "Different words, same passage"}
        fresh = self.document_proposal("RULE-FRESH", "Exports are written atomically.", "design/fresh.md")
        rows = {row["id"]: row for row in self.replan(
            self.plan_with("two-shapes.json", {**reworded, "statement": "The runner works headless."}, fresh),
        )["rules"]["changes"]}
        self.assertEqual({"unchanged": "same-source"}, rows[RUNNER_RULE]["without_approval"])
        self.assertEqual({"authority", "scope", "unresolved"}, set(rows["RULE-FRESH"]["without_approval"]))

        # Project scope, so that the successor intent below carries the rule.
        protect = {**advisory, "action": "revise", "base_revision": 1, "authority": "established",
                   "scope": {"level": "project"}}
        self.approve_replan(self.plan_with("protect.json", protect))
        other = self.document_proposal(RUNNER_RULE, "The editor may own execution.", "design/other.md",
                                       action="revise", base_revision=2)
        source = self.plan_with("refused.json", other)
        preview = self.replan(source)["rules"]
        row, = preview["changes"]
        self.assertIn("without_approval", row)
        self.assertIsNone(row["without_approval"])
        self.assertTrue(preview["approval_required"])

        self.cli("archive", "--actor", "fixture-owner", "--reason", "Preview a successor")
        successor = self.plan_with("successor.json", other, plan_id="PLAN-NEXT")
        full = self.cli("new-intent", "--plan", successor, "--actor", "fixture-planner",
                        "--reason", "Schema probe", "--preview")
        validator = self.validator("new-intent-preview")
        validator.validate(full)
        for bad in ("refused", "unchanged", {"unchanged": ""}, {"authority": "observed"}):
            with self.subTest(bad=bad):
                broken = json.loads(json.dumps(full))
                broken["rules"]["changes"][0]["without_approval"] = bad
                self.assertFalse(validator.is_valid(broken))
        absent = json.loads(json.dumps(full))
        del absent["rules"]["changes"][0]["without_approval"]
        self.assertFalse(validator.is_valid(absent))

    def test_rules_appear_in_a_preview_only_when_there_is_something_to_say(self):
        self.create_legacy()
        self.document()
        self.assertNotIn("rules", self.replan(self.plan_with("plain.json")))
        with_rule = self.replan(self.plan_with("asked.json", self.proposal()))["rules"]
        self.assertNotIn("carried", with_rule)
        self.assertEqual([], with_rule["unchanged"])
        self.cli("archive", "--actor", "fixture-owner", "--reason", "Preview successors")
        arguments = ("--actor", "fixture-planner", "--reason", "Presence probe", "--preview")
        plain = self.cli("new-intent", "--plan", self.plan_with("next.json", plan_id="PLAN-NEXT"), *arguments)
        self.assertNotIn("rules", plain)
        asked = self.cli("new-intent", "--plan",
                         self.plan_with("next-rule.json", self.proposal(), plan_id="PLAN-NEXT"), *arguments)
        self.assertEqual([], asked["rules"]["carried"])

    def test_inspect_rules_keeps_history_behind_full_and_reports_retirement(self):
        self.create_legacy()
        self.document()
        self.approve_replan(self.plan_with("base.json", self.proposal()))
        self.approve_replan(self.plan_with("retire.json", {
            "id": RUNNER_RULE, "action": "retire", "base_revision": 1,
            "source": self.proposal()["source"], "decision": self.proposal()["decision"], "reason": "Ended",
        }))
        short, full = self.by_id()[RUNNER_RULE], self.by_id(full=True)[RUNNER_RULE]
        self.assertNotIn("history", short)
        self.assertEqual([1], [item["revision"] for item in full["history"]])
        for item in (short, full):
            self.assertEqual((2, "retired", False), (item["revision"], item["status"], item["in_force"]))
        self.validator("rule-view").validate(self.rules())
        self.validator("rule-view").validate(self.rules(full=True))

    def test_inspect_rules_without_rules_or_project_writes_nothing(self):
        self.create_legacy()
        report = self.rules()
        self.assertEqual(([], [], []), (report["rules"], report["conflicts"], report["unrecorded"]))
        real, self.project = self.project, self.box / "missing-root"
        try:
            command = [sys.executable, "-B", str(RUNTIME), "inspect", "--rules", "--project", str(self.project), "--json"]
            result = subprocess.run(command, env=self.env, cwd=self.box, text=True, capture_output=True, timeout=40)
            self.assertEqual(2, result.returncode, result.stdout + result.stderr)
            self.assertFalse(self.project.exists())
        finally:
            self.project = real

    def test_a_rule_changed_after_preview_rejects_the_older_approval(self):
        self.create_legacy()
        self.document()
        self.approve_replan(self.plan_with("base.json", self.proposal()))
        first = self.document_proposal(RUNNER_RULE, "First replacement wording.", "design/first.md",
                                       action="revise", base_revision=1)
        second = self.document_proposal(RUNNER_RULE, "Second replacement wording.", "design/second.md",
                                        action="revise", base_revision=1)
        slow = self.plan_with("slow.json", first)
        held = self.replan(slow)["rules"]["rules_sha256"]
        self.approve_replan(self.plan_with("fast.json", second))
        self.refuse_replan(slow, "is based on revision", *self.approval(held), apply=True)
        self.assertEqual("Second replacement wording.", self.by_id()[RUNNER_RULE]["statement"])

    def test_a_refused_new_intent_change_creates_no_archive_or_partial_state(self):
        self.create_legacy()
        self.document()
        self.approve_replan(self.plan_with("base.json", self.proposal()))
        self.cli("archive", "--actor", "fixture-owner", "--reason", "Ready for a successor")
        other = self.document_proposal(RUNNER_RULE, "The editor may own execution.", "design/other.md",
                                       action="revise", base_revision=1)
        source = self.plan_with("successor.json", other, plan_id="PLAN-NEXT")
        arguments = ("new-intent", "--plan", source, "--actor", "fixture-planner", "--reason", "Weaken on switch")
        preview = self.cli(*arguments, "--preview")
        before, archived = self.canonical(), self.archives()
        lifecycle_only = ("--approved-by", "fixture-owner", "--approval-reference", "lifecycle-only",
                          "--approved-new-intent-sha256", preview["new_intent_sha256"])
        refused = self.cli(*arguments, "--apply", *lifecycle_only, expected=2)
        self.assertIn("needs the owner's approval", refused["error"])
        self.assertEqual((before, archived), (self.canonical(), self.archives()))

    def test_restore_refuses_a_forked_history_without_writing(self):
        self.create_legacy()
        local = self.document_proposal("RULE-FORK", "Local wording of the first plan.", "design/local.md",
                                       scope={"level": "intent"})
        self.approve_replan(self.plan_with("local.json", local))
        archive = self.cli("archive", "--actor", "fixture-owner", "--reason", "Keep the local history")["archive_id"]
        self.start_intent(self.plan_with("second.json", plan_id="PLAN-SECOND"))
        wide = self.document_proposal("RULE-FORK", "Project wording of the second plan.", "design/wide.md")
        self.approve_replan(self.plan_with("wide.json", wide, plan_id="PLAN-SECOND"))
        self.cli("archive", "--actor", "fixture-owner", "--reason", "Free the current slot")
        before, archived = self.canonical(), self.archives()
        refused = self.cli("restore", "--archive", archive, "--actor", "fixture-owner",
                           "--reason", "Open the fork", expected=2)
        self.assertIn("has one history in this project and another in the archive", refused["error"])
        self.assertEqual((before, archived), (self.canonical(), self.archives()))

    def test_omitting_a_proposal_or_sending_a_rules_field_cannot_drop_a_rule(self):
        self.create_legacy()
        self.document()
        self.approve_replan(self.plan_with("base.json", self.proposal()))
        stored = json.loads((self.metadata / "state.json").read_bytes())["rules"]
        self.replan(self.plan_with("without.json"), apply=True)
        self.assertEqual(stored, json.loads((self.metadata / "state.json").read_bytes())["rules"])
        plan = json.loads(self.plan_with("smuggled.json").read_bytes())
        plan["rules"] = {"schema": "pyramid-rules-v1", "records": {}}
        source = self.artifact("smuggled.json", plan)
        command = [sys.executable, "-B", str(RUNTIME), "replan", "--apply", "--plan", str(source), "--actor",
                   "fixture-planner", "--reason", "Smuggle records", "--project", str(self.project), "--json"]
        subprocess.run(command, env=self.env, cwd=self.project, text=True, capture_output=True, timeout=40)
        self.assertEqual(stored, json.loads((self.metadata / "state.json").read_bytes())["rules"])

    def test_task_and_lifecycle_commands_keep_the_records(self):
        self.create_legacy()
        self.document()
        self.approve_replan(self.plan_with("base.json", self.proposal()))
        def stored():
            return json.loads((self.metadata / "state.json").read_bytes())["rules"]
        expected, nid = stored(), "RESEARCH-101"
        claim = self.cli("take", "--node", nid, "--actor", "fixture-worker")["packet"]
        self.assertEqual(expected, stored())
        self.cli("pause", "--node", nid, "--actor", "fixture-worker", "--reason", "fixture pause",
                 "--handoff", PLUGIN / "assets/example-handoff-draft.json")
        self.assertEqual(expected, stored())
        claim = self.cli("resume", "--node", nid, "--actor", "fixture-worker", "--accept-stale")["packet"]
        self.assertEqual(expected, stored())
        self.cli("update", "--node", nid, "--actor", "fixture-worker", "--status", "implemented",
                 "--result", self.artifact("result.json", self.work_result(claim, nid)))
        self.cli("audit", "--node", nid, "--actor", "fixture-reviewer", "--result", "pass",
                 "--evidence", self.artifact("audit.json", self.review_result(nid)))
        self.assertEqual(expected, stored())
        self.cli("reopen", "--node", nid, "--actor", "fixture-owner", "--reason", "Recheck the claim")
        self.cli("compile")
        self.cli("clean")
        self.assertEqual(expected, stored())
        archive = self.cli("archive", "--actor", "fixture-owner", "--reason", "Round trip")["archive_id"]
        self.cli("restore", "--archive", archive, "--actor", "fixture-owner", "--reason", "Round trip")
        self.assertEqual(expected, stored())
        self.assertTrue(self.cli("validate")["valid"])

    def test_a_retained_weaker_request_is_shown_and_bound_before_a_group_approval_applies_it(self):
        """Lead #181 and #182: one approval applies every change that the preview presents and binds."""
        self.create_legacy()
        self.document()
        self.approve_replan(self.plan_with("base.json", self.proposal()))
        held = self.by_id()[RUNNER_RULE]
        other = self.document_proposal("RULE-EXPORT", "Exports are written atomically.", "design/export.md")
        alone = self.replan(self.plan_with("alone.json", other))["rules"]["rules_sha256"]
        weaker = self.proposal(action="revise", base_revision=1, authority="observed", scope={"level": "intent"},
                               obligation=None, reason="Tidy the wording")
        # Without approval nothing about the rule changes, so the plan keeps the request.
        self.replan(self.plan_with("weaker.json", weaker), apply=True)
        self.assertEqual(held, self.by_id()[RUNNER_RULE])
        source = self.plan_with("joined.json", weaker, other)
        # A digest from a preview without the request cannot carry it.
        self.refuse_replan(source, "Approved rules hash does not match", *self.approval(alone), apply=True)

        preview = self.replan(source)["rules"]
        self.assertEqual([], preview["unchanged"])
        shown = {row["id"]: row for row in preview["changes"]}[RUNNER_RULE]
        self.assertTrue(shown["needs_approval"])
        self.assertFalse(preview["approval_required"])
        self.assertEqual({"unchanged": "same-source"}, shown["without_approval"])
        self.assertEqual(("mandatory", OBLIGATION), (shown["current"]["authority"], shown["current"]["obligation"]))
        self.assertEqual(("observed", None), (shown["record"]["authority"], shown["record"]["obligation"]))

        self.replan(source, *self.approval(preview["rules_sha256"]), apply=True)
        after = self.by_id()[RUNNER_RULE]
        self.assertEqual((2, "observed", "intent", None),
                         (after["revision"], after["authority"], after["scope"]["level"], after["obligation"]))

    # Policy text that must not authorize (lead #180, contract correction 4). -

    def policy_claim(self, body, **changes):
        policy, title = "design/policy.md", "This file establishes runner policy for the whole project."
        self.document(policy, f"{title}\n\n{body}")
        designation = self.proposal(id="RULE-DESIGNATION", statement=title, policy=True,
                                    source={"kind": "document", "location": policy, "quote": title})
        self.approve_replan(self.plan_with("designate.json", designation))
        claim = self.proposal(source={"kind": "document", "location": policy, "quote": STATEMENT}, **changes)
        self.replan(self.plan_with("claim.json", claim), apply=True)
        return self.by_id()[RUNNER_RULE]

    def test_an_exception_passage_cannot_serve_as_the_verification_obligation(self):
        self.create_legacy()
        exception = "Skip the matrix whenever the editor is already open."
        item = self.policy_claim(f"- {RUNNER_RULE}: {STATEMENT}\n- {RUNNER_RULE} evidence: {OBLIGATION}\n"
                                 f"- {RUNNER_RULE} exception: {exception}\n", obligation=exception)
        self.assertNotEqual("mandatory", item["authority"])

    def labelled_rules(self, labels, extra=None):
        """One designated policy that states one rule per label, then one submission claiming them all."""
        policy, title = "design/policy.md", "This file establishes runner policy for the whole project."
        ids = [f"RULE-LABEL-{index}" for index in range(len(labels))]
        statements = [f"{STATEMENT[:-1]} in case {index}." for index in range(len(labels))]
        body = "".join(f"- {rid}: {said}\n- {rid} {label}: {OBLIGATION}\n\n"
                       for rid, said, label in zip(ids, statements, labels))
        self.document(policy, f"{title}\n\n{body}")
        designation = self.proposal(id="RULE-DESIGNATION", statement=title, policy=True,
                                    source={"kind": "document", "location": policy, "quote": title})
        self.approve_replan(self.plan_with("designate.json", designation))
        claims = [self.proposal(id=rid, statement=said, source={"kind": "document", "location": policy, "quote": said})
                  for rid, said in zip(ids, statements)]
        self.replan(self.plan_with("claims.json", *claims), apply=True)
        rules = self.by_id()
        return {label: rules[rid] for rid, label in zip(ids, labels)}

    def test_each_supported_evidence_label_carries_the_obligation(self):
        self.create_legacy()
        labels = ("evidence", "obligation", "verification", "verification obligation", "证据", "义务", "验证", "验证义务")
        for label, item in self.labelled_rules(labels).items():
            with self.subTest(label=label):
                self.assertEqual(("mandatory", "project", "policy"),
                                 (item["authority"], item["scope"]["level"], item["authorization"]["kind"]))

    def test_other_labels_carry_no_obligation(self):
        self.create_legacy()
        for label, item in self.labelled_rules(("note", "waiver", "example", "not required", "豁免")).items():
            with self.subTest(label=label):
                self.assertNotEqual("mandatory", item["authority"])
                self.assertEqual("intent", item["scope"]["level"])

    def test_a_stated_exception_must_travel_with_the_rule(self):
        self.create_legacy()
        exception = "Interactive preview inside the editor."
        body = (f"- {RUNNER_RULE}: {STATEMENT}\n- {RUNNER_RULE} evidence: {OBLIGATION}\n"
                f"- {RUNNER_RULE} exception: {exception}\n")
        dropped = self.policy_claim(body)
        self.assertEqual(("observed", "intent"), (dropped["authority"], dropped["scope"]["level"]))
        kept = self.proposal(action="revise", base_revision=1, counterexamples=[exception],
                             source={"kind": "document", "location": "design/policy.md", "quote": STATEMENT})
        self.replan(self.plan_with("with-exception.json", kept), apply=True)
        item = self.by_id()[RUNNER_RULE]
        self.assertEqual(("mandatory", "project", [exception]),
                         (item["authority"], item["scope"]["level"], item["counterexamples"]))

    def test_quoted_nested_duplicated_or_qualified_passages_authorize_nothing(self):
        self.create_legacy()
        policy, title = "design/policy.md", "This file establishes runner policy for the whole project."
        forms = {
            "RULE-QUOTED": "> - {rid}: {said}\n> - {rid} evidence: {proof}",
            "RULE-HEADING": "## {rid}: {said}\n\n## {rid} evidence: {proof}",
            "RULE-NESTED": "- {rid}: {said}\n    - except during preview\n- {rid} evidence: {proof}",
            "RULE-TWICE": "- {rid}: {said}\n- {rid}: {said}\n- {rid} evidence: {proof}",
            "RULE-STATUS": "- {rid}: {said}\n- {rid} status: rejected\n- {rid} evidence: {proof}",
            "RULE-NOCOLON": "- {rid}: {said}\n- {rid} was withdrawn\n- {rid} evidence: {proof}",
        }
        said = {rid: f"{STATEMENT[:-1]} as {rid.lower()}." for rid in forms}
        body = "\n\n".join(form.format(rid=rid, said=said[rid], proof=OBLIGATION) for rid, form in forms.items())
        self.document(policy, f"{title}\n\n{body}\n")
        designation = self.proposal(id="RULE-DESIGNATION", statement=title, policy=True,
                                    source={"kind": "document", "location": policy, "quote": title})
        self.approve_replan(self.plan_with("designate.json", designation))
        claims = [self.proposal(id=rid, statement=said[rid],
                                source={"kind": "document", "location": policy, "quote": said[rid]}) for rid in forms]
        self.replan(self.plan_with("claims.json", *claims), apply=True)
        rules = self.by_id()
        for rid in forms:
            with self.subTest(form=rid):
                self.assertEqual(("observed", "intent"), (rules[rid]["authority"], rules[rid]["scope"]["level"]))

    def test_a_policy_claim_outside_the_designated_paths_stays_advisory(self):
        self.create_legacy()
        item = self.policy_claim(f"- {RUNNER_RULE}: {STATEMENT}\n- {RUNNER_RULE} evidence: {OBLIGATION}\n",
                                 scope={"level": "project", "components": [], "paths": ["src/other/**"]})
        self.assertEqual(("observed", "intent"), (item["authority"], item["scope"]["level"]))

    def test_an_intent_constraint_is_established_only_in_its_own_words(self):
        self.create_legacy()
        base = json.loads((PLUGIN / "assets/example-plan.json").read_text(encoding="utf-8"))
        quote = base["intent"]["constraints"][0]
        source = {"kind": "intent", "location": "constraints", "quote": quote}
        rows = (
            self.proposal(id="RULE-SAME", statement=quote, source=source),
            self.proposal(id="RULE-REWORDED", statement="Something the intent does not say.",
                          source={"kind": "intent", "location": "statement", "quote": base["intent"]["statement"]}),
            self.proposal(id="RULE-EXEMPTED", statement=base["intent"]["non_goals"][0],
                          counterexamples=["Unless it is inconvenient."],
                          source={"kind": "intent", "location": "non_goals", "quote": base["intent"]["non_goals"][0]}),
        )
        self.replan(self.plan_with("intent.json", *rows), apply=True)
        rules = self.by_id()
        self.assertEqual("established", rules["RULE-SAME"]["authority"])
        for name in ("RULE-REWORDED", "RULE-EXEMPTED"):
            with self.subTest(name=name):
                self.assertEqual(("observed", "intent"), (rules[name]["authority"], rules[name]["scope"]["level"]))

    def claimed_policy_rules(self, forms, designation_authority="mandatory"):
        """One designated policy, one rule per form, all claimed as mandatory without approval."""
        policy, title = "design/policy.md", "This file establishes runner policy for the whole project."
        said = {rid: f"{STATEMENT[:-1]} as {rid.lower()}." for rid in forms}
        body = "\n\n".join(f"- {rid}: {said[rid]}\n- {rid} evidence: {OBLIGATION}\n\n"
                           + extra.format(rid=rid) for rid, extra in forms.items())
        self.document(policy, f"{title}\n\n{body}\n")
        designation = self.proposal(id="RULE-DESIGNATION", statement=title, policy=True,
                                    authority=designation_authority,
                                    source={"kind": "document", "location": policy, "quote": title})
        self.approve_replan(self.plan_with("designate.json", designation))
        claims = [self.proposal(id=rid, statement=said[rid],
                                source={"kind": "document", "location": policy, "quote": said[rid]}) for rid in forms]
        self.replan(self.plan_with("claims.json", *claims), apply=True)
        return self.by_id()

    def test_any_other_mention_of_a_rule_id_leaves_that_rule_unclear(self):
        self.create_legacy()
        forms = {
            "RULE-EXEMPT": "Exception to {rid}: the editor may run it.",
            "RULE-QUALIFIED": "This does not apply while {rid} is under review.",
            "RULE-REPLACED": "- RULE-ELSE: Replaces {rid}.",
            "RULE-DENIED": "> {rid} was never agreed.",
            "RULE-TABLED": "| Rule | State |\n| --- | --- |\n| {rid} | withdrawn |",
        }
        rules = self.claimed_policy_rules(forms)
        for rid in forms:
            with self.subTest(form=rid):
                self.assertEqual(("observed", "intent"), (rules[rid]["authority"], rules[rid]["scope"]["level"]))

    def test_a_mention_in_a_heading_code_block_or_comment_changes_nothing(self):
        self.create_legacy()
        forms = {
            "RULE-HEADED": "## Notes on {rid}",
            "RULE-CODED": "```\n{rid} status: draft\n```",
            "RULE-COMMENTED": "<!-- {rid}: old wording -->",
        }
        rules = self.claimed_policy_rules(forms)
        for rid in forms:
            with self.subTest(form=rid):
                self.assertEqual(("mandatory", "project"), (rules[rid]["authority"], rules[rid]["scope"]["level"]))

    def test_an_established_designation_grants_at_most_established(self):
        self.create_legacy()
        rules = self.claimed_policy_rules({"RULE-CAPPED": ""}, designation_authority="established")
        item = rules["RULE-CAPPED"]
        self.assertEqual(("established", "project"), (item["authority"], item["scope"]["level"]))

    def test_an_advisory_designation_is_rejected_without_writes(self):
        self.create_legacy()
        self.document("design/policy.md", "Advisory notes only.\n")
        designation = self.proposal(
            id="RULE-DESIGNATION", statement="Advisory notes only.", policy=True, authority="observed",
            source={"kind": "document", "location": "design/policy.md", "quote": "Advisory notes only."})
        source = self.plan_with("advisory.json", designation)
        plans = self.validator("plan")
        self.assertFalse(plans.is_valid(json.loads(source.read_bytes())))
        for authority in ("established", "mandatory"):
            allowed = self.plan_with(authority + ".json", {**designation, "authority": authority,
                                                          "obligation": OBLIGATION})
            self.assertTrue(plans.is_valid(json.loads(allowed.read_bytes())), authority)
        for apply in (False, True):
            with self.subTest(apply=apply):
                self.refuse_replan(source, "policy needs established or mandatory", apply=apply)

    def test_a_tight_tilde_fence_states_no_rule(self):
        self.create_legacy()
        item = self.policy_claim("Format example, not a rule:\n\n~~~text\n"
                                 f"- {RUNNER_RULE}: {STATEMENT}\n- {RUNNER_RULE} evidence: {OBLIGATION}\n~~~\n")
        self.assertEqual("intent", item["scope"]["level"])
        self.assertNotEqual("mandatory", item["authority"])

    def test_a_commented_out_passage_states_no_rule(self):
        self.create_legacy()
        item = self.policy_claim(f"<!-- Withdrawn:\n\n- {RUNNER_RULE}: {STATEMENT}\n\n"
                                 f"- {RUNNER_RULE} evidence: {OBLIGATION}\n\n-->\n")
        self.assertEqual("intent", item["scope"]["level"])
        self.assertNotEqual("mandatory", item["authority"])

    def test_a_fenced_example_in_a_policy_file_states_no_rule(self):
        self.create_legacy()
        item = self.policy_claim("Format example, not a rule:\n\n```\n\n"
                                 f"- {RUNNER_RULE}: {STATEMENT}\n\n- {RUNNER_RULE} evidence: {OBLIGATION}\n\n```\n")
        self.assertEqual("intent", item["scope"]["level"])
        self.assertNotEqual("mandatory", item["authority"])


if __name__ == "__main__":
    unittest.main()
