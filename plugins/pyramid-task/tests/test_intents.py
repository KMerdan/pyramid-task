"""Versioned user-level inventory reads run from outside any project."""
import json
import unittest

from jsonschema import Draft202012Validator

from test_recovery_status import RecoveryCLI, PLUGIN, TASK, fixture, snapshot


class Intents(RecoveryCLI, unittest.TestCase):
    def intents(self, *args, **kwargs):
        data = self.run_cli("intents", *args, **kwargs)
        if isinstance(data, dict) and data.get("schema"):
            name = "intents" if data["schema"] == "pyramid-intents-v1" else "intent-decision"
            Draft202012Validator(fixture.load(PLUGIN / "schemas" / (name + ".schema.json")),
                                 format_checker=Draft202012Validator.FORMAT_CHECKER).validate(data)
        return data

    def test_no_writes_no_missing_root_recreation_and_degraded_empty(self):
        before = snapshot(self.box)
        self.assertFalse(self.intents("discover", "--root", self.root)["coverage"]["complete"])
        self.assertEqual(before, snapshot(self.box))
        self.assertFalse(self.root.exists())
        self.assertFalse(self.index.exists())

    def test_abc_and_verified_discovery_with_explicit_linked_permission(self):
        main = self.box / "main"
        self.git("init", "-q", main)
        self.git("-C", main, "commit", "--allow-empty", "-qm", "initial")
        self.git("-C", main, "worktree", "add", "-q", "--detach", self.root)
        self.paused()
        old = self.root
        moved = self.box / "moved"
        self.git("-C", main, "worktree", "move", old, moved)
        before = snapshot(self.box)
        self.assertEqual(0, self.intents("discover", "--root", main)["total"])
        for opts in [("--root", main, "--linked"), ("--root", self.box), ("--root", moved, "--apply")]:
            seen = self.intents("discover", *opts)
            self.assertTrue(seen["coverage"]["complete"], seen)
            self.assertEqual(0, seen["published"], "discovery cannot implicitly relink")
            row, = seen["rows"]
            self.assertEqual(("moved", str(moved), "review-relink", 1),
                             (row["location"], row["path"], row["next_action"], row["paused_count"]))
            self.assertNotIn("hidden draft", json.dumps(seen))
        self.assertFalse(old.exists())
        self.assertEqual(before, snapshot(self.box))

    def test_copies_examples_archive_reuse_and_scoped_scan(self):
        import shutil
        self.create()
        source = self.box / "live"
        source.mkdir()
        original = source / "original"
        copy = source / "exact"
        fork = source / "fork"
        self.root.rename(original)
        shutil.copytree(original, copy)
        shutil.copytree(original, source / "examples" / "sample")
        shutil.copytree(original, source / "backup")
        (source / "loop").symlink_to(source)
        (source / "alias").symlink_to(self.home)
        before = snapshot(source)
        out = self.intents("discover", "--root", source)
        self.assertEqual({"example", "backup", "copy-candidate", "project"}, {r["role"] for r in out["rows"]})
        self.assertEqual(4, len({r["selector"] for r in out["rows"]}))
        self.assertEqual(1, sum(r["active"] for r in out["rows"]))
        self.assertEqual(2, out["coverage"]["excluded"]["symlink"])
        self.assertEqual(before, snapshot(source))
        shutil.copytree(original, fork)
        self.local("take", "--node", TASK, "--actor", "other", root=fork)
        self.create(root=self.root)
        self.assertEqual(1, self.intents("discover", "--root", self.root)["total"])
        archive = self.local("archive", "--actor", "owner", "--reason", "discontinue", root=self.root)
        self.assertTrue(archive["archive_id"])
        for n in range(2):
            out = self.intents("discover", "--root", self.box)
            self.assertTrue(out["coverage"]["complete"], out)
            self.assertEqual(6, out["total"])
            self.assertEqual(1, sum(r["lifecycle"] == "archived" for r in out["rows"]))
            self.assertTrue(any("divergent-copies" in r["reasons"] for r in out["rows"]))
            keys = [row["selector"] for row in out["rows"]]
            if n:
                self.assertEqual(previous, keys)
            previous = keys
        limited = self.intents("discover", "--root", self.box, "--scan-limit", "2")
        self.assertFalse(limited["coverage"]["complete"])
        self.assertIn("scan-limit", limited["coverage"]["gaps"])

    def test_index_missing_explicit_rebuild_and_metadata_redirect_refusal(self):
        import shutil
        self.create()
        shutil.rmtree(self.index)
        before = snapshot(self.root)
        self.assertEqual(1, self.intents("discover", "--root", self.root)["total"])
        self.assertFalse(self.index.exists())
        self.assertEqual(1, self.intents("discover", "--root", self.root, "--apply")["published"])
        self.assertEqual(before, snapshot(self.root))
        record, = self.index.glob("*.json")
        previous = record.read_bytes()
        untrusted = self.box / "untrusted"
        untrusted.mkdir()
        (untrusted / ".pyramid").symlink_to(self.meta)
        data = self.intents("discover", "--root", untrusted, "--apply")
        self.assertEqual(0, data["total"])
        self.assertFalse(data["coverage"]["complete"])
        self.assertEqual(previous, record.read_bytes())

    def test_diverged_copy_unknown_to_this_inventory_stays_a_candidate(self):
        import os
        import shutil
        from unittest.mock import patch
        self.create()
        copy = shutil.copytree(self.root, self.box / "copy")
        with patch.dict(os.environ, PYRAMID_INVENTORY_DIR=str(self.box / "other-user")):
            self.local("take", "--node", TASK, "--actor", "other", root=copy)
        before = snapshot(self.index)
        scan = self.intents("discover", "--root", copy, "--apply")
        row, = scan["rows"]
        self.assertIn("divergent-copies", row["reasons"])
        self.assertEqual("copy-candidate", row["role"])
        self.assertFalse(row["active"])
        self.assertEqual(0, scan["published"])
        self.assertEqual(before, snapshot(self.index))

    def test_known_only_missing_copied_and_unreadable_are_distinct(self):
        import os
        import shutil
        self.assertIn("index-absent", self.intents()["coverage"]["gaps"])
        self.paused()
        before = snapshot(self.box)
        row, = self.intents()["rows"]
        self.assertEqual(("PLAN-001", "active", "verified", 1),
                         (row["plan_id"], row["lifecycle"], row["freshness"], row["paused_count"]))
        shown = self.intents("show", row["selector"], "--task", TASK)["rows"][0]
        task, = shown["tasks"]
        self.assertEqual("paused", task["execution"])
        self.assertEqual("worker", task["paused_by"])
        self.assertIsNone(task["owner"])
        self.assertEqual("verified", task["recovery"]["handoff"]["status"])
        self.assertEqual("available", task["recovery"]["checkpoint"]["status"])
        self.assertNotIn("hidden draft", json.dumps(shown))
        self.assertEqual(before, snapshot(self.box))
        self.meta.chmod(0o000)
        try:
            if not os.access(self.meta, os.R_OK):
                inaccessible = self.intents("doctor")
                self.assertFalse(inaccessible["coverage"]["complete"])
                self.assertFalse(inaccessible["rows"][0]["possible_orphan"])
        finally:
            self.meta.chmod(0o700)
        shutil.rmtree(self.root)
        last = self.intents("--orphans")["rows"][0]
        self.assertEqual(("absent", "last_known", True, "locate-source-or-backup"),
                         (last["location"], last["freshness"], last["possible_orphan"], last["next_action"]))
        self.assertEqual(row["unfinished_count"], last["unfinished_count"])
        self.assertTrue(all(t["recovery"]["handoff"]["status"] == "unknown" for t in last["tasks"]))
        self.assertFalse(self.root.exists())
        broken = self.index / "bad.json"
        broken.write_bytes(b"{")
        self.assertEqual(0, self.intents("--orphans")["total"])
        self.assertIn("loss-unconfirmed", self.intents("doctor")["rows"][0]["reasons"])
        broken.unlink()
        self.create()
        replaced = next(r for r in self.intents()["rows"] if r["selector"] == row["selector"])
        self.assertFalse(replaced["possible_orphan"])
        self.assertEqual("last_known", replaced["freshness"])

    def test_duplicate_labels_pages_and_limit_reporting(self):
        self.create()
        self.create(root=self.box / "second")
        before = snapshot(self.box)
        self.assertIn("ambiguous", self.intents("show", "PLAN-001", code=2)["error"])
        all_rows = self.intents("--all")["rows"]
        self.assertEqual(2, len(all_rows))
        for i in range(2):
            page = self.intents("--limit", "1", "--offset", str(i))
            self.assertEqual((2, 1, 1), (page["total"], page["returned"], page["omitted"]))
            self.assertEqual(1 if i == 0 else None, page["next_offset"])
            self.assertEqual(all_rows[i]["selector"], page["rows"][0]["selector"])
        limited = self.intents("--attention", "--check-limit", "1")
        self.assertEqual(1, limited["coverage"]["gaps"]["source-limit"])
        self.assertEqual({"last_known", "verified"}, {r["freshness"] for r in limited["rows"]})
        text = self.intents("--all", "--limit", "1", human=True)
        self.assertIn("1 of 2 intents (1 omitted)", text)
        self.assertIn(all_rows[0]["selector"], text)
        tasks = self.intents("show", all_rows[0]["selector"], "--limit", "1")["rows"][0]
        self.assertEqual(1, tasks["next_task_offset"])
        self.assertEqual(tasks["unfinished_count"] - 1, tasks["omitted_tasks"])
        self.assertEqual(before, snapshot(self.box))

    def test_closed_archived_and_historical_cycles_are_not_active(self):
        self.create()
        self.local("archive", "--actor", "owner", "--reason", "abandon")
        self.assertEqual(0, self.intents()["total"])
        archived, = self.intents("--all")["rows"]
        self.assertEqual("archived", archived["lifecycle"])
        self.assertFalse(archived["active"])
        plan = dict(fixture.load(fixture.PLAN), plan_id="PLAN-002")
        self.local("reset", "--actor", "owner", "--reason", "new",
                   "--plan", self.write("new.plan.json", plan))
        rows = self.intents("--all")["rows"]
        self.assertEqual(["historical", "active"], [r["lifecycle"] for r in rows])
        self.assertEqual(1, len(self.intents()["rows"]))
        self.assertFalse(self.intents("show", rows[0]["selector"])["rows"][0]["active"])
        self.intents("show", rows[0]["selector"], "--task", TASK, code=2)

    def test_restart_and_preview_hints_are_scoped_and_never_approve(self):
        import os
        from unittest.mock import patch
        from pyramid_intent_warnings import nearby, LIMIT
        main = self.box / "main"
        self.git("init", "-q", main)
        self.git("-C", main, "commit", "--allow-empty", "-qm", "initial")
        self.git("-C", main, "worktree", "add", "-q", "--detach", self.root)
        self.paused()
        unrelated = self.box / "independent"
        self.git("init", "-q", unrelated)
        sub = main / "other-component"
        sub.mkdir()
        before = snapshot(self.box)
        args = ["new-intent", "--plan", fixture.PLAN, "--mode", "greenfield", "--actor", "planner",
                "--reason", "independent"]
        for root in [unrelated, sub]:
            self.assertFalse(self.local("lifecycle", root=root).get("warnings"))
            self.assertFalse(self.local(*args, "--preview", root=root)["warnings"])
        preview = self.local(*args, "--preview", root=main)
        self.assertEqual("preview", preview["status"])
        self.assertEqual(["create"], preview["transition"])
        for result in [preview, self.local("lifecycle", root=main)]:
            warning, = result["warnings"]
            self.assertIn("1 paused task", warning)
            for forbidden in [str(self.root), str(unrelated), TASK, "hidden draft", "PLAN-001"]:
                self.assertNotIn(forbidden, warning)
        with patch.dict(os.environ, PYRAMID_INVENTORY_DIR=str(self.box / "absent")):
            control = self.local(*args, "--preview", root=main)
            self.assertEqual(preview["new_intent_sha256"], control["new_intent_sha256"])
            self.assertEqual([], control["warnings"])
        self.assertEqual(before, snapshot(self.box))
        group, = self.index.glob("repo-*")
        for n in range(LIMIT + 2):
            (group / str(n)).touch()
        self.assertTrue(nearby(main)[2])
        self.assertEqual("started", self.local(*args, "--apply", root=main)["status"])

    def apply_decision(self, *args):
        preview = self.intents(*args, "--preview")
        self.assertTrue(preview["can_apply"], preview)
        done = self.intents(*args, "--apply", "--expected", preview["expected"])
        self.assertTrue(done["applied"])
        return done

    def test_relink_verified_move_and_return_without_project_or_checkpoint_writes(self):
        main = self.box / "main"
        self.git("init", "-q", main)
        self.git("-C", main, "commit", "--allow-empty", "-qm", "initial")
        self.git("-C", main, "worktree", "add", "-q", "--detach", self.root)
        self.paused()
        selector = self.intents()["rows"][0]["selector"]
        moved = self.box / "moved"
        for initial, target in [(self.root, moved), (moved, self.root)]:
            self.git("-C", main, "worktree", "move", initial, target)
            before = snapshot(target)
            result = self.apply_decision("relink", selector, "--to", target)
            self.assertEqual("absent", result["previous_status"])
            self.assertEqual("verified", result["proposed_status"])
            self.assertNotEqual(result["previous_guard"], result["proposed_guard"])
            row, = self.intents("show", selector, "--task", TASK)["rows"]
            self.assertEqual(str(target), row["path"])
            self.assertEqual("paused", row["tasks"][0]["execution"])
            expected = "available" if target == self.root else "unavailable"
            local = self.local("inspect", "--continuation", TASK, root=target)["nodes"][0]
            for task in (row["tasks"][0], local):
                self.assertEqual("verified", task["recovery"]["handoff"]["status"])
                self.assertEqual(expected, task["recovery"]["checkpoint"]["status"])
            self.assertEqual(before, snapshot(target))
            self.assertFalse(initial.exists())

    def test_copied_project_and_reoccupied_path_cannot_receive_a_binding(self):
        import shutil
        self.create()
        selector = self.intents()["rows"][0]["selector"]
        moved, other = self.box / "moved", self.box / "copy"
        self.root.rename(moved)
        shutil.copytree(moved, other)
        before = snapshot(self.index)
        refusal = self.intents("relink", selector, "--to", other)
        self.assertFalse(refusal["can_apply"])
        self.assertIn("successor-unconfirmed", refusal["reasons"])
        self.local("take", "--actor", "other", "--node", TASK, root=other)
        refusal = self.intents("relink", selector, "--to", other)
        self.assertFalse(refusal["can_apply"])
        self.assertTrue(before.items() <= snapshot(self.index).items())
        args = ("relink", selector, "--to", moved)
        token = self.intents(*args)["expected"]
        self.create()
        before = snapshot(self.index)
        self.assertFalse(self.intents(*args)["can_apply"])
        self.intents(*args, "--apply", "--expected", token, code=2)
        self.assertEqual(before, snapshot(self.index))

    def test_changed_paths_interruption_and_superseded_writer_are_refused(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        import pyramid_intent_decisions as decisions
        from pyramid_errors import PyramidError

        self.create()
        selector = self.intents()["rows"][0]["selector"]
        moved, other = self.box / "moved", self.box / "other"
        self.root.rename(moved)
        args = ("relink", selector, "--to", moved)
        before = snapshot(self.index)
        token = self.intents(*args)["expected"]
        moved.rename(other)
        other.rename(moved)
        self.intents(*args, "--apply", "--expected", token, code=2)
        token = self.intents(*args)["expected"]
        self.root.mkdir()
        self.root.rmdir()
        self.intents(*args, "--apply", "--expected", token, code=2)
        token = self.intents(*args)["expected"]
        with patch("pyramid_local.os.replace", side_effect=OSError("interrupted")):
            with self.assertRaises(PyramidError):
                decisions.decide(SimpleNamespace(action="relink", selector=selector, to=moved,
                                                  apply=True, expected=token))
        self.assertEqual(before, snapshot(self.index))
        (moved / ".pyramid/lock").touch()
        self.intents(*args, "--apply", "--expected", token, code=2)
        token = self.intents(*args)["expected"]
        self.local("take", "--actor", "writer", "--node", TASK, root=moved)
        newer = snapshot(self.index)
        self.intents(*args, "--apply", "--expected", token, code=2)
        self.assertEqual(newer, snapshot(self.index))
        self.assertEqual("working", self.intents("show", selector)["rows"][0]["tasks"][0]["execution"])

    def test_dismissal_is_reversible_and_isolated_for_path_reuse(self):
        self.create()
        selector = self.intents()["rows"][0]["selector"]
        original = snapshot(self.root)
        token = self.intents("dismiss", selector)["expected"]
        before = snapshot(self.box)
        self.assertIn("Confirm with", self.intents("dismiss", selector, human=True))
        self.intents("dismiss", selector, "--apply", code=2)
        self.assertEqual(before, snapshot(self.box))
        self.apply_decision("dismiss", selector)
        marker, = self.index.glob("dismissed-*")
        Draft202012Validator(fixture.load(PLUGIN / "schemas/intent-dismissal.schema.json")).validate(
            fixture.load(marker))
        self.assertEqual(0, self.intents("--attention")["total"])
        self.assertEqual("review-undismiss", self.intents("--all")["rows"][0]["next_action"])
        self.assertFalse(self.intents("forget", selector)["can_apply"])
        self.apply_decision("undismiss", selector)
        self.intents("dismiss", selector, "--apply", "--expected", token, code=2)
        self.assertEqual(1, self.intents()["total"])
        self.apply_decision("dismiss", selector)
        self.assertEqual(original, snapshot(self.root))
        self.root.rename(self.box / "elsewhere")
        self.create()
        row, = self.intents()["rows"]
        self.assertNotEqual(selector, row["selector"])
        self.assertFalse(row["dismissed"])
        self.assertEqual(2, self.intents("--all")["total"])

    def test_forget_compared_to_missing_summary_and_guarded_rebuild(self):
        import shutil
        self.create()
        selector = self.intents()["rows"][0]["selector"]
        original = snapshot(self.root)
        self.apply_decision("forget", selector)
        self.assertEqual(0, self.intents("--all")["total"])
        self.assertEqual(original, snapshot(self.root))
        self.assertEqual(1, self.intents("discover", "--root", self.root, "--apply")["published"])
        shutil.rmtree(self.root)
        row, = self.intents("--orphans")["rows"]
        self.assertEqual("locate-source-or-backup", row["next_action"])
        self.apply_decision("dismiss", selector)
        self.assertEqual(0, self.intents("--orphans")["total"])
        self.apply_decision("undismiss", selector)
        self.apply_decision("forget", selector)
        self.assertFalse(self.root.exists())
        self.assertFalse(self.intents("discover", "--root", self.root)["coverage"]["complete"])
        self.assertEqual(0, self.intents("--all")["total"])

    def test_fixture_dismissal_only_changes_the_private_view(self):
        import shutil
        self.root = self.box / "fixtures" / "demo"
        self.create()
        shutil.rmtree(self.index)
        before = snapshot(self.root)
        fixture_row, = self.intents("discover", "--root", self.root, "--apply")["rows"]
        self.assertEqual("example", fixture_row["role"])
        self.assertFalse(fixture_row["active"])
        selector = fixture_row["selector"]
        self.apply_decision("dismiss", selector)
        self.assertFalse(self.intents()["rows"])
        self.assertTrue(self.intents("discover", "--root", self.root)["rows"][0]["dismissed"])
        self.apply_decision("undismiss", selector)
        self.assertEqual(1, self.intents()["total"])
        self.assertEqual(before, snapshot(self.root))

    def test_nested_component_move_rescopes_relink_and_ordinary_publication_hints(self):
        main = self.box / "main"
        self.git("init", "-q", main)
        self.git("-C", main, "commit", "--allow-empty", "-qm", "initial")
        tree = self.root
        self.git("-C", main, "worktree", "add", "-q", "--detach", tree)
        original, moved = tree / "original", tree / "moved"
        for path in (original, moved):
            (main / path.name).mkdir()
        self.root = original
        self.paused()
        selector = self.intents()["rows"][0]["selector"]

        def hint(place):
            return self.local("lifecycle", root=main / place.name).get("warnings")

        self.assertTrue(hint(original))
        self.assertFalse(hint(moved))
        original.rename(moved)
        self.apply_decision("relink", selector, "--to", moved)
        self.assertFalse(hint(original))
        self.assertIn("1 paused task", hint(moved)[0])
        moved.rename(original)
        self.local("resume", "--actor", "worker", "--node", TASK, root=original)
        self.assertIn("1 unfinished intent", hint(original)[0])
        self.assertFalse(hint(moved))

    def test_show_unpublished_switch_at_a_selected_root_then_refresh(self):
        import os
        from unittest.mock import patch
        self.create()
        with patch.dict(os.environ, PYRAMID_INVENTORY_DIR=str(self.box / "separate")):
            self.local("archive", "--actor", "owner", "--reason", "switch")
            plan = dict(fixture.load(fixture.PLAN), plan_id="PLAN-002")
            self.local("reset", "--actor", "owner", "--reason", "new",
                       "--plan", self.write("new.plan.json", plan))
        before = snapshot(self.box)
        rows = self.intents("--all")["rows"]
        self.assertEqual(["historical", "active"], [r["lifecycle"] for r in rows])
        for row in rows:
            self.assertIn("newer-than-index", row["reasons"])
            selector = row["selector"]
            self.assertIn("--root", self.intents("show", selector, code=2)["error"])
            result = self.intents("show", selector, "--root", self.root)
            self.assertEqual(1, result["coverage"]["paths"])
            self.assertEqual(row["plan_id"], result["rows"][0]["plan_id"])
        self.assertEqual(before, snapshot(self.box))
        self.assertEqual(1, self.intents("discover", "--root", self.root, "--apply")["published"])
        for row in rows:
            refreshed = self.intents("show", row["selector"])["rows"][0]
            self.assertEqual(row["plan_id"], refreshed["plan_id"])
            self.assertNotIn("newer-than-index", refreshed["reasons"])

    def test_linked_component_scan_never_widens_to_the_checkout(self):
        main, related = self.box / "main", self.box / "linked"
        self.git("init", "-q", main)
        self.git("-C", main, "commit", "--allow-empty", "-qm", "initial")
        self.git("-C", main, "worktree", "add", "-q", "--detach", related)
        for tree in (main, related):
            self.create(root=tree / "public")
            self.create(root=tree / "private")
        scan = self.intents("discover", "--root", main / "public", "--linked")
        self.assertTrue(scan["coverage"]["complete"])
        self.assertEqual({str(path / "public") for path in (main, related)}, {r["path"] for r in scan["rows"]})

    def test_named_backups_and_examples_do_not_hide_one_live_root_on_rebuild(self):
        import shutil
        scan = self.box / "scan"
        live = scan / "main"
        self.create(root=live)
        for location in (scan / "backup", scan / "examples/demo"):
            shutil.copytree(live, location)
        shutil.rmtree(self.index)
        before = snapshot(scan)
        result = self.intents("discover", "--root", scan, "--apply")
        self.assertEqual(3, result["published"])
        for records in (result["rows"], self.intents("--all")["rows"]):
            self.assertEqual({"example", "backup", "project"}, {row["role"] for row in records})
            current, = [row for row in records if row["active"]]
            self.assertEqual(str(live), current["path"])
            self.assertIn("matching-copy", current["reasons"])
        self.assertEqual(before, snapshot(scan))
        shutil.copytree(live, scan / "other")
        shutil.rmtree(self.index)
        records = self.intents("discover", "--root", scan)["rows"]
        self.assertFalse(any(row["active"] for row in records))
        self.assertEqual(2, sum(row["role"] == "copy-candidate" for row in records))
