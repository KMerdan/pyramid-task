"""Maintainer tests for the repeatable #60 inventory baseline harness."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

TOOLS_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = TOOLS_DIR.parent
sys.path.insert(0, str(TOOLS_DIR))
import inventory_60_baseline as baseline  # noqa: E402


GIT = shutil.which("git")


def _has_pinned_ref() -> bool:
    if GIT is None:
        return False
    proc = subprocess.run(
        [GIT, "-C", str(REPO_ROOT), "rev-parse", "--verify", f"{baseline.PINNED_BASELINE_REF}^{{commit}}"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    return proc.returncode == 0


class Inventory60BaselineTests(unittest.TestCase):
    def test_redaction_and_snapshot_diff_helpers(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pyramid-60-unit-") as tmp:
            root = Path(tmp).resolve()
            replacements = baseline._build_replacements(
                root,
                sandbox_token="<SANDBOX:unit>",
                plugin_root=baseline.DEFAULT_CANDIDATE_PLUGIN,
                plugin_token="<PLUGIN:candidate>",
            )
            payload = {
                "path": str(root / "work" / "A"),
                "nested": [str(baseline.DEFAULT_CANDIDATE_PLUGIN / "scripts" / "pyramid.py")],
                str(root / "key"): "ok",
            }
            redacted = baseline.redact(payload, replacements)
            serialized = json.dumps(redacted)
            self.assertNotIn(str(root), serialized)
            self.assertNotIn(str(baseline.DEFAULT_CANDIDATE_PLUGIN), serialized)
            self.assertIn("<SANDBOX:unit>/work/A", serialized)
            self.assertIn("<PLUGIN:candidate>/scripts/pyramid.py", serialized)

            # Even when caller runs with an isolated HOME, known interpreter prefixes and
            # synthetic user-home paths in tracebacks must be redacted without reading account databases.
            isolated_home = root / "isolated-home"
            isolated_home.mkdir()
            with mock.patch.dict(os.environ, {"HOME": str(isolated_home)}):
                iso_replacements = baseline._build_replacements(
                    root,
                    sandbox_token="<SANDBOX:unit>",
                    plugin_root=baseline.DEFAULT_CANDIDATE_PLUGIN,
                    plugin_token="<PLUGIN:candidate>",
                )
            traceback_sample = (
                f'Traceback (most recent call last):\n'
                f'  File "{Path(os.__file__).resolve()}", line 1\n'
                f'  File "/Users/synthetic-dev/.local/share/python/3.12/lib/python3.12/pathlib.py", line 860\n'
                f'  File "/home/synthetic-ci/.pyenv/versions/3.12/lib/python3.12/pathlib.py", line 840\n'
                f'  File "C:\\Users\\synthetic-win\\AppData\\Local\\Programs\\Python\\pathlib.py", line 840\n'
            )
            redacted_tb = baseline.redact(traceback_sample, iso_replacements)
            self.assertNotIn(str(Path(sys.base_prefix).resolve()), redacted_tb)
            self.assertNotIn(str(Path(os.__file__).resolve()), redacted_tb)
            self.assertNotIn("synthetic-dev", redacted_tb)
            self.assertNotIn("synthetic-ci", redacted_tb)
            self.assertNotIn("synthetic-win", redacted_tb)
            self.assertIn("<PYTHON_PREFIX>", redacted_tb)
            self.assertIn("<USER_HOME>/.local/share/python/3.12/lib/python3.12/pathlib.py", redacted_tb)
            self.assertIn("<USER_HOME>/.pyenv/versions/3.12/lib/python3.12/pathlib.py", redacted_tb)
            self.assertIn("<USER_HOME>\\AppData\\Local\\Programs\\Python\\pathlib.py", redacted_tb)

            work = root / "work"
            work.mkdir()
            (work / "empty-dir").mkdir()
            (work / "sample.txt").write_text("alpha", encoding="utf-8")
            listing_a, hashes_a = baseline._snapshot_tree(work)
            snap_a = {
                "directory_listing": listing_a,
                "content_hashes": hashes_a,
                "git_registered_roots": [],
                "task_states": {"p": {"root_status": "absent"}},
            }
            # No-op diff must be clean.
            self.assertFalse(baseline._diff_snapshots(snap_a, snap_a)["changed"])

            # Mutating file + adding lock file must be detected.
            (work / "sample.txt").write_text("beta", encoding="utf-8")
            (work / ".pyramid").mkdir()
            (work / ".pyramid" / "lock").write_text("", encoding="utf-8")
            listing_b, hashes_b = baseline._snapshot_tree(work)
            snap_b = {
                "directory_listing": listing_b,
                "content_hashes": hashes_b,
                "git_registered_roots": [],
                "task_states": {"p": {"root_status": "no_project"}},
            }
            diff = baseline._diff_snapshots(snap_a, snap_b)
            self.assertTrue(diff["changed"])
            self.assertIn(".pyramid/lock", diff["directory_added"])
            self.assertIn("sample.txt", diff["hashes_changed"])
            self.assertTrue(diff["task_states_changed"])

    def test_candidate_matrix_and_journal_samples_cli(self) -> None:
        if GIT is None:
            self.skipTest("git executable is required for #60 baseline CLI harness")
        with tempfile.TemporaryDirectory(prefix="pyramid-60-cli-") as tmp:
            out_dir = Path(tmp).resolve()
            matrix_path = out_dir / "matrix.json"
            samples_path = out_dir / "journal-samples.json"
            isolated_caller_home = out_dir / "caller-home"
            isolated_caller_home.mkdir()
            env = {
                **os.environ,
                "HOME": str(isolated_caller_home),
                "PYRAMID_USAGE": "off",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            proc = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(TOOLS_DIR / "inventory_60_baseline.py"),
                    "--skip-baseline",
                    "--git-trials",
                    "1",
                    "--non-git-trials",
                    "1",
                    "--output",
                    str(matrix_path),
                    "--journal-samples",
                    str(samples_path),
                ],
                cwd=REPO_ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=300,
            )
            self.assertEqual(0, proc.returncode, proc.stdout + proc.stderr)
            self.assertEqual("", proc.stderr.strip(), f"Unexpected warnings on stderr: {proc.stderr}")

            matrix_text = matrix_path.read_text(encoding="utf-8")
            samples_text = samples_path.read_text(encoding="utf-8")
            sensitive_roots = [str(REPO_ROOT), str(isolated_caller_home)]
            for candidate_root in (
                os.environ.get("HOME", ""),
                str(Path(sys.base_prefix).resolve()),
                str(Path(sys.prefix).resolve()),
                str(Path(os.__file__).resolve().parent),
            ):
                if candidate_root and len(candidate_root) > 1:
                    sensitive_roots.append(candidate_root)
            for blob_name, blob in (("matrix", matrix_text), ("samples", samples_text)):
                for needle in sensitive_roots:
                    self.assertNotIn(needle, blob, f"Unredacted sensitive path {needle} leaked in {blob_name}")
                self.assertNotRegex(blob, r"/Users/[^/\s'\"<>]+", f"Unredacted macOS user path in {blob_name}")
                self.assertNotRegex(blob, r"/home/[^/\s'\"<>]+", f"Unredacted Linux user path in {blob_name}")

            matrix = json.loads(matrix_text)
            samples = json.loads(samples_text)
            self.assertEqual(baseline.SCHEMA_MATRIX, matrix["schema"])
            self.assertEqual(baseline.SCHEMA_JOURNAL_SAMPLES, samples["schema"])
            self.assertEqual("skipped_by_flag", matrix["baseline_status"])
            self.assertNotIn("v5_3_0_baseline", matrix["runs"])
            self.assertTrue(matrix["separation_contract"]["baseline_reproduction_is_not_candidate_pass"])
            self.assertTrue(matrix["separation_contract"]["baseline_omission_asserted_only_on_v5_3_0"])
            self.assertTrue(matrix["separation_contract"]["issue_58_missing_root_history_kept_separate"])
            self.assertFalse(matrix["separation_contract"]["discovery_and_inventory_writer_implemented_here"])

            cand = matrix["runs"]["candidate"]
            summary = cand["summary"]
            # Candidate tests assert invariants and observation recording without freezing
            # old-version omission (which is asserted only against pinned v5.3.0).
            self.assertIsInstance(summary["abc_b_revealed_a"], bool)
            self.assertTrue(summary["abc_c_retained_same_handoff"])
            self.assertTrue(summary["abc_c_accepted_resume"])
            self.assertTrue(summary["abc_a_still_absent"])
            self.assertTrue(summary["git_trials_b_revealed_a"].endswith("/1"))
            self.assertTrue(summary["git_trials_b_warned"].endswith("/1"))
            self.assertTrue(summary["git_reused_path_rejected_old_handoff"])
            self.assertEqual("1/1", summary["non_git_exact_copy_accepted_handoff"])
            self.assertEqual(
                {"live": 6, "historical": 2, "uncertain": 3, "outside_scope": 2},
                summary["inventory_expected_counts"],
            )
            self.assertEqual(0, summary["inventory_readonly_mutations"])
            self.assertEqual(0, summary["inventory_private_state_mutations"])
            self.assertIn("create", cand["abc_core"]["b_without_supplying_a"]["observed_preview_transition"])
            self.assertIsInstance(summary["permission_enforced_for_unavailable_root"], bool)
            self.assertEqual(13, len(samples["samples"]))
            by_id = {item["fixture_id"]: item for item in samples["samples"]}
            self.assertEqual(0, by_id["linked-worktree-moved-c"]["chronicle_count"])
            self.assertEqual(1, by_id["linked-worktree-moved-c"]["ledger_record_count"])
            self.assertEqual(1, by_id["incomplete-archive"]["chronicle_count"])
            self.assertEqual(2, by_id["incomplete-archive"]["ledger_record_count"])
            self.assertEqual(2, by_id["completed-repeated-closure"]["chronicle_count"])
            self.assertEqual(3, by_id["completed-repeated-closure"]["ledger_record_count"])
            self.assertEqual("live_verified", by_id["linked-worktree-moved-c"]["observation_freshness_state"])
            self.assertEqual("not_a_project", by_id["main-worktree-b"]["observation_freshness_state"])
            self.assertEqual("snapshot_only", by_id["incomplete-archive-snapshot"]["observation_freshness_state"])
            self.assertEqual("historical_verified", by_id["incomplete-archive"]["observation_freshness_state"])
            self.assertEqual("historical_verified", by_id["completed-repeated-closure"]["observation_freshness_state"])
            self.assertEqual("last_known", by_id["removed-root"]["observation_freshness_state"])
            self.assertEqual("last_known", by_id["unavailable-root"]["observation_freshness_state"])
            self.assertEqual(
                "reachable_unconfirmed",
                by_id["non-git-exact-copy-after-original-removed"]["observation_freshness_state"],
            )
            for item in samples["samples"]:
                self.assertEqual("last_known", item["journal_cache_freshness_policy"])
                self.assertEqual("reference_only", item["journal_cache_authority_policy"])

    def test_pinned_v530_export_and_abc_parity(self) -> None:
        if not _has_pinned_ref():
            self.skipTest(f"pinned baseline ref {baseline.PINNED_BASELINE_REF} not available in this checkout")
        with baseline.export_git_ref_plugin(REPO_ROOT, baseline.PINNED_BASELINE_REF) as (v530_plugin, commit_sha):
            self.assertEqual(baseline.PINNED_BASELINE_REF, commit_sha)
            v530_abc = baseline._run_abc_core(v530_plugin, "<PLUGIN:v5.3.0>")
            cand_abc = baseline._run_abc_core(baseline.DEFAULT_CANDIDATE_PLUGIN, "<PLUGIN:candidate>")

            # Assert old-version omission strictly on pinned v5.3.0.
            self.assertFalse(v530_abc["b_without_supplying_a"]["revealed_a"])
            self.assertIsNone(v530_abc["b_without_supplying_a"]["observed_current"])
            self.assertEqual(["create"], v530_abc["b_without_supplying_a"]["observed_preview_transition"])
            self.assertEqual([], v530_abc["b_without_supplying_a"]["observed_preview_warnings"])
            self.assertIsNone(v530_abc["after_move_a_to_c"]["c_identity_decision"])

            # Assert cross-version invariants on both v5.3.0 and candidate.
            for label, result in (("v5.3.0", v530_abc), ("candidate", cand_abc)):
                self.assertTrue(result["after_move_a_to_c"]["c_retained_same_handoff"], label)
                self.assertTrue(result["after_move_a_to_c"]["a_still_absent"], label)
                self.assertTrue(result["isolated_resume_validation_at_c"]["accepted"], label)

            self.assertIsInstance(cand_abc["b_without_supplying_a"]["revealed_a"], bool)
            self.assertEqual("continuous", cand_abc["after_move_a_to_c"]["c_identity_decision"]["json"]["relation"])

            v530_reused = baseline._run_git_reused_path_control(v530_plugin, "<PLUGIN:v5.3.0>")
            self.assertTrue(v530_reused["all_rejected_old_handoff"])
            v530_non_git = baseline._run_non_git_trials(v530_plugin, "<PLUGIN:v5.3.0>", 1)
            self.assertEqual(1, v530_non_git["exact_copy_accepted_handoff_count"])


if __name__ == "__main__":
    unittest.main()
