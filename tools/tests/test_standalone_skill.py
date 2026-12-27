"""Exercise the standalone installer and bundled CLI in disposable user directories."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from standalone_fixture import CHECKPOINTS, PLUGIN, RESEARCH, StandaloneProject, load


ROOT = PLUGIN.parents[1]
NAME = "pyramid-task-standalone"
ENTRY = Path("scripts/pyramid_skill.py")
SCHEMA = Path("schemas/install.schema.json")
SOURCE = ROOT / "compat" / NAME


class StandaloneSkillTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="pyramid-skill-")
        self.addCleanup(temporary.cleanup)
        self.box = Path(temporary.name).resolve()
        self.env = {
            "HOME": str(self.box / "home"), "CODEX_HOME": str(self.box / "codex"),
            "CLAUDE_CONFIG_DIR": str(self.box / "claude"), "PATH": str(self.box / "empty-bin"),
            "PYRAMID_USAGE": "off", "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.skills = self.box / "skills"
        self.installed = self.skills / NAME

    def process(self, source, *args, exit_code=0):
        result = subprocess.run(
            [sys.executable, "-E", "-s", "-S", "-B", source / ENTRY, *args],
            cwd=self.box, env=self.env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(exit_code, result.returncode, result.stdout + result.stderr)
        return result

    def cli(self, source, *args, exit_code=0):
        result = self.process(source, *args, "--json", exit_code=exit_code)
        data = json.loads(result.stdout)
        self.assertIs(data["ok"], exit_code == 0)
        return data

    def build(self, source=SOURCE, *, output="distribution"):
        bundle = self.cli(source, "build", "--output", self.box / output)
        self.assertEqual("built", bundle["action"])
        return Path(bundle["path"])

    def manage(self, bundle, command, *args, exit_code=0):
        return self.cli(bundle, command, "--skills-dir", self.skills, *args, exit_code=exit_code)

    def snapshot(self, directory):
        contents = {}
        for path in directory.rglob("*"):
            if path.is_symlink():
                contents[path.relative_to(directory)] = path.readlink()
            elif path.is_file():
                contents[path.relative_to(directory)] = path.read_bytes()
        return contents

    def export_source(self, directory):
        shutil.copytree(PLUGIN, directory / "plugins/pyramid-task")
        source = directory / "compat" / NAME
        shutil.copytree(SOURCE, source)
        return source

    def next_bundle(self, installed_version):
        newer = self.box / "synthetic-next"
        source = self.export_source(newer)
        core_version = installed_version.split("+", 1)[0].split("-", 1)[0]
        major, minor, patch_number = map(int, core_version.split("."))
        version = f"{major}.{minor}.{patch_number + 1}"
        for rel in (".codex-plugin/plugin.json", ".claude-plugin/plugin.json", "scripts/pyramid_assurance_contracts.py"):
            file = newer / "plugins/pyramid-task" / rel
            file.write_text(file.read_text().replace(f'"{installed_version}"', f'"{version}"'), encoding="utf-8")
        bundle = self.build(source, output="next-distribution")
        shutil.rmtree(newer)
        return bundle, version

    def test_schema_and_inventory_of_built_and_installed_artifacts(self):
        checkout = self.box / "checkout"
        source = self.export_source(checkout)
        git = shutil.which("git")
        self.assertIsNotNone(git, "Git is required to verify checkout provenance")
        with patch.dict(self.env, {
            "PATH": str(Path(git).parent), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
        }):
            exported = self.build(source, output="built-from-export")
            subprocess.run([git, "init", "--quiet"], cwd=checkout, env=self.env, check=True)
            subprocess.run([git, "add", "compat", "plugins"], cwd=checkout, env=self.env, check=True)
            subprocess.run(
                [git, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "--quiet", "-m", "Fixture checkout"],
                cwd=checkout, env=self.env, check=True,
            )
            head = subprocess.check_output([git, "rev-parse", "HEAD"], cwd=checkout, env=self.env, text=True).strip()
            built = self.build(source, output="built-from-checkout")
        shutil.rmtree(checkout)

        schema = load(SOURCE / SCHEMA)
        self.assertEqual("https://json-schema.org/draft/2020-12/schema", schema["$schema"])
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema)
        for name, bundle, origin in (
            ("export", exported, None), ("checkout", built, {"commit": head, "uncommitted_changes": False}),
        ):
            with self.subTest(origin=name):
                self.skills = self.box / f"installed-{name}"
                installed = Path(self.manage(bundle, "install")["path"])
                for directory in (bundle, installed):
                    manifest = load(directory / "install.json")
                    validator.validate(manifest)
                    self.assertEqual(origin, manifest["source"])
                    self.assertEqual((SOURCE / SCHEMA).read_bytes(), (directory / SCHEMA).read_bytes())
                    files = {file.relative_to(directory).as_posix(): hashlib.sha256(file.read_bytes()).hexdigest()
                             for file in directory.rglob("*")
                             if file.is_file() and file != directory / "install.json"}
                    self.assertEqual(files, manifest["files"])
                self.assertEqual((bundle / "install.json").read_bytes(), (installed / "install.json").read_bytes())

    def test_unowned_residue_is_preserved(self):
        bundle = self.build()
        newer, _ = self.next_bundle(load(bundle / "install.json")["runtime_version"])
        for command in ("install", "rollback", "uninstall"):
            with self.subTest(command=command):
                self.skills = self.box / f"skills-{command}"
                self.manage(bundle, "install")
                self.manage(newer, "install")
                for suffix, has_marker in (("staging", False), ("old", False), ("removing", False),
                                           ("removing", True)):
                    with self.subTest(suffix=suffix, has_marker=has_marker):
                        unowned = self.skills / f".{NAME}.{suffix}"
                        if has_marker:
                            shutil.copytree(self.skills / NAME, unowned)
                        else:
                            unowned.mkdir()
                        (unowned / "notes.txt").write_text("Unrelated fixture data", encoding="utf-8")
                        before = self.snapshot(self.skills)
                        for flags in (("--force", "--dry-run"), ("--force",)):
                            result = self.manage(newer, command, *flags, exit_code=2)
                            self.assertIn(unowned.name, result["error"])
                            self.assertEqual(before, self.snapshot(self.skills))
                        shutil.rmtree(unowned)

    def test_invalid_manifest_has_json_diagnostics_and_prevents_maintenance_writes(self):
        bundle = self.build()
        self.manage(bundle, "install")
        marker = self.installed / "install.json"
        original = load(marker)
        validator = Draft202012Validator(load(self.installed / SCHEMA))
        cases = {
            f"missing {field}": {key: value for key, value in original.items() if key != field}
            for field in original
        }
        cases.update({
            "unknown field": dict(original, extra="fixture"),
            "non-string version": dict(original, runtime_version=530),
            "version with trailing newline": dict(original, runtime_version=original["runtime_version"] + "\n"),
            "fractional project format": dict(original, project_format=3.5),
            "boolean project format": dict(original, project_format=True),
            "zero project format": dict(original, project_format=0),
            "text project format": dict(original, project_format="3"),
            "non-string digest": dict(original, content_sha256=123),
            "digest with trailing newline": dict(original, content_sha256=original["content_sha256"] + "\n"),
            "non-object file inventory": dict(original, files=[]),
            "empty file inventory": dict(original, files={}),
            "absolute file path": dict(original, files={"/fixture.txt": "a" * 64}),
            "parent file path": dict(original, files={"../fixture.txt": "a" * 64}),
            "file path with trailing newline": dict(original, files={"fixture.txt\n": "a" * 64}),
            "file digest with trailing newline": dict(original, files={"fixture.txt": "a" * 64 + "\n"}),
            "non-object source": dict(original, source="checkout"),
            "unknown source field": dict(original, source={"commit": None, "uncommitted_changes": True, "extra": 1}),
            "commit with trailing newline": dict(
                original, source={"commit": "a" * 40 + "\n", "uncommitted_changes": False},
            ),
        })
        for case, data in cases.items():
            with self.subTest(case=case):
                self.assertFalse(validator.is_valid(data))
                marker.write_text(json.dumps(data), encoding="utf-8")
                before = self.snapshot(self.skills)
                refused = self.cli(self.installed, "verify", exit_code=2)
                self.assertIn("install", refused["error"].lower())
                self.assertEqual(before, self.snapshot(self.skills))
                for command in ("install", "rollback", "uninstall"):
                    self.manage(bundle, command, "--force", exit_code=2)
                    self.assertEqual(before, self.snapshot(self.skills))

    def test_integer_valued_json_float_is_refused_by_installer(self):
        bundle = self.build()
        self.manage(bundle, "install")
        marker = self.installed / "install.json"
        manifest = load(marker)
        validator = Draft202012Validator(load(self.installed / SCHEMA))
        self.assertEqual(3, manifest["project_format"])
        self.assertTrue(validator.is_valid(manifest))
        self.cli(self.installed, "verify")
        manifest["project_format"] = 3.0
        self.assertTrue(validator.is_valid(manifest))
        marker.write_text(json.dumps(manifest), encoding="utf-8")
        before = self.snapshot(self.skills)
        self.cli(self.installed, "verify", exit_code=2)
        self.assertEqual(before, self.snapshot(self.skills))
        for command in ("install", "rollback", "uninstall"):
            self.manage(bundle, command, "--force", exit_code=2)
            self.assertEqual(before, self.snapshot(self.skills))

    def test_unowned_previous_is_kept_by_maintenance_and_repeat_install(self):
        bundle = self.build()
        next_bundle, _ = self.next_bundle(load(bundle / "install.json")["runtime_version"])
        outside = self.box / "other"
        outside.mkdir()
        notes = outside / "note.txt"
        notes.write_text("Unrelated fixture data", encoding="utf-8")
        for kind in ("directory", "file", "symlink"):
            with self.subTest(kind=kind):
                self.skills = self.box / f"previous-{kind}"
                self.manage(bundle, "install")
                previous = self.skills / NAME / ".previous"
                if kind == "directory":
                    previous.mkdir()
                    (previous / "note.txt").write_bytes(notes.read_bytes())
                elif kind == "file":
                    previous.write_bytes(notes.read_bytes())
                else:
                    previous.symlink_to(outside, target_is_directory=True)
                before = self.snapshot(self.skills)
                for command in ("install", "rollback", "uninstall"):
                    for flags in (("--force",), ("--force", "--dry-run")):
                        refused = self.manage(next_bundle, command, *flags, exit_code=2)
                        self.assertIn(".previous", refused["error"])
                        self.assertEqual(before, self.snapshot(self.skills))
                        self.assertEqual("Unrelated fixture data", notes.read_text())
                for flags in ((), ("--force",), ("--dry-run",), ("--force", "--dry-run")):
                    if kind == "directory":
                        self.assertEqual("unchanged", self.manage(bundle, "install", *flags)["action"])
                    else:
                        refused = self.manage(bundle, "install", *flags, exit_code=2)
                        self.assertIn(".previous", refused["error"])
                    self.assertEqual(before, self.snapshot(self.skills))
                    self.assertEqual("Unrelated fixture data", notes.read_text())

    def test_verify_reports_missing_runtime_and_incompatible_project(self):
        bare = self.box / "bare-skill"
        shutil.copytree(SOURCE, bare)
        self.assertIn("without a runtime", self.cli(bare, "verify", exit_code=2)["error"])
        bundle = self.build()
        self.manage(bundle, "install")
        incompatible = self.box / "different-format"
        meta = incompatible / ".pyramid"
        meta.mkdir(parents=True)
        manifest = meta / "project.json"
        manifest.write_text('{"format_version": 2}', encoding="utf-8")
        before = manifest.read_bytes()
        refused = self.cli(self.installed, "verify", "--project", incompatible, exit_code=2)
        self.assertIn("format", refused["error"].lower())
        self.assertEqual(before, manifest.read_bytes())

    def test_isolated_installed_lifecycle_matches_the_plugin(self):
        built = self.build()
        preview = self.cli(built, "install", "--host", "codex", "--dry-run")
        self.assertTrue(preview["dry_run"])
        self.assertFalse(Path(self.env["HOME"]).exists())
        for host, parent in (
            ("codex", Path(self.env["HOME"]) / ".agents/skills"),
            ("claude", Path(self.env["CLAUDE_CONFIG_DIR"]) / "skills"),
        ):
            with self.subTest(host=host):
                installed = self.cli(built, "install", "--host", host)
                self.assertEqual(parent / NAME, Path(installed["path"]))
                self.assertEqual("installed", installed["action"])
                self.assertEqual("unchanged", self.cli(built, "install", "--host", host)["action"])
        self.assertFalse(Path(self.env["CODEX_HOME"]).exists())

        installed_root = Path(preview["path"])
        standalone = StandaloneProject(self.box / "installed-project", runtime=installed_root / ".runtime")
        plugin = StandaloneProject(self.box / "plugin-project")
        stages = zip(CHECKPOINTS, standalone.checkpoints(), plugin.checkpoints(), strict=True)
        for wanted, (standalone_stage, _), (plugin_stage, _) in stages:
            with self.subTest(stage=wanted):
                self.assertEqual(wanted, standalone_stage)
                self.assertEqual(wanted, plugin_stage)
                status = standalone.cli("inspect", "--status")
                expected = plugin.cli("inspect", "--status")
                for key in ("progress", "lifecycle", "ready"):
                    self.assertEqual(expected[key], status[key])
                for key in ("plan_id", "plan_revision", "graph_version"):
                    self.assertEqual(expected["context"][key], status["context"][key])
                for project, context in ((standalone, status["context"]), (plugin, expected["context"])):
                    self.assertEqual(context, load(project.meta / "head.json")["context"])
                    self.assertEqual(context, load(project.meta / "graph.json")["context"])
                self.assertTrue(standalone.cli("validate")["valid"])
        for filename in ("plan.json", "project.json"):
            actual, expected = load(standalone.meta / filename), load(plugin.meta / filename)
            fields = ("schema_version", "plan_id", "revision", "nodes", "edges")
            if filename == "project.json":
                fields = ("format_version", "mode")
            for key in fields:
                self.assertEqual(expected[key], actual[key])
        chains = []
        for project in (standalone, plugin):
            events = sorted((load(file) for file in (project.meta / "events").glob("*.json")),
                            key=lambda event: event["graph_version"])
            chains.append([(event["type"], event["node"], event["graph_version"]) for event in events])
        self.assertEqual(chains[0], chains[1])
        manifest = self.cli(installed_root, "verify", "--project", standalone.root)
        pin = plugin.cli("models", "pin", "--host", "codex", "--directory", self.box / "pin")
        self.assertEqual(pin["content_sha256"], manifest["content_sha256"])
        self.assertEqual(3, manifest["project_format"])
        self.assertEqual("completed", standalone.cli("history")["chronicles"][0]["outcome"])
        report = standalone.cli("visualize")
        self.assertIn("history", report["views"])
        self.assertIn(load(standalone.meta / "plan.json")["title"], Path(report["output"]).read_text())

    def test_existing_v3_handoff_resumes_using_the_installed_cli(self):
        bundle = self.build()
        self.manage(bundle, "install")
        project = StandaloneProject(self.box / "existing")
        stages = project.checkpoints()
        self.assertEqual("active", next(stages)[0])
        name, paused = next(stages)
        self.assertEqual("paused", name)
        head = (project.meta / "head.json").read_bytes()
        verify = self.cli(self.installed, "verify", "--project", project.root)
        self.assertEqual(str(project.root), verify["project"])
        self.assertEqual(head, (project.meta / "head.json").read_bytes())
        project.use_runtime(self.installed / ".runtime")
        self.assertEqual([RESEARCH], [node["id"] for node in project.cli("inspect", "--paused")["nodes"]])
        project.cli("resume", "--node", RESEARCH, "--actor", "worker")
        self.assertEqual("working", load(project.meta / "state.json")["nodes"][RESEARCH]["execution"])
        self.assertTrue(Path(paused["handoff"]["markdown"]).is_file())

    def test_rollback_swaps_intact_versions_and_discards_a_damaged_current_version(self):
        bundle = self.build()
        installed = self.manage(bundle, "install")
        old = installed["runtime_version"]
        newer, new = self.next_bundle(old)
        upgraded = self.manage(newer, "install")
        self.assertEqual(("upgraded", new, old), (upgraded["action"], upgraded["runtime_version"],
                                                  upgraded["previous"]["runtime_version"]))
        self.assertEqual("unchanged", self.manage(newer, "install")["action"])
        before = (self.installed / "install.json").read_bytes()
        dry = self.manage(bundle, "rollback", "--dry-run")
        self.assertTrue(dry["dry_run"])
        self.assertEqual(before, (self.installed / "install.json").read_bytes())
        for active, previous in ((old, new), (new, old)):
            result = self.manage(bundle, "rollback")
            self.assertEqual((active, previous), (result["runtime_version"], result["previous"]["runtime_version"]))
        missing = ".runtime/schemas/plan.schema.json"
        (self.installed / missing).unlink()
        damaged = self.cli(self.installed, "verify", exit_code=2)
        self.assertIn(missing, damaged["missing"])
        restored = self.manage(bundle, "rollback")
        self.assertEqual(old, restored["runtime_version"])
        self.assertIsNone(restored["previous"])
        self.assertFalse((self.installed / ".previous").exists())
        self.assertIn("No intact previous version", self.manage(bundle, "rollback", exit_code=2)["error"])

    def test_recovers_recognized_interrupted_install_and_uninstall(self):
        bundle = self.build()
        self.manage(bundle, "install")
        old = self.skills / f".{NAME}.old"
        staging = self.skills / f".{NAME}.staging"
        self.installed.rename(old)
        staging.mkdir()
        self.manage(bundle, "install", "--dry-run")
        self.assertTrue(old.is_dir())
        self.assertTrue(staging.is_dir())
        restored = self.manage(bundle, "install")
        self.assertEqual("unchanged", restored["action"])
        self.assertFalse(old.exists())
        self.assertFalse(staging.exists())
        shutil.copytree(self.installed, staging)
        shortened = staging / ".runtime/schemas/plan.schema.json"
        shortened.write_bytes(shortened.read_bytes()[:12])
        before = self.snapshot(self.skills)
        self.manage(bundle, "install", "--dry-run")
        self.assertEqual(before, self.snapshot(self.skills))
        self.assertEqual("unchanged", self.manage(bundle, "install")["action"])
        self.assertFalse(staging.exists())
        removing = self.skills / f".{NAME}.removing"
        self.installed.rename(removing)
        self.manage(bundle, "uninstall", "--dry-run")
        self.assertTrue(removing.is_dir())
        cleaned = self.manage(bundle, "uninstall")
        self.assertEqual("not-installed", cleaned["action"])
        self.assertFalse(removing.exists())

    def test_uninstall_and_repair_preserve_other_skills_and_existing_project(self):
        bundle = self.build()
        self.manage(bundle, "install")
        neighbour = self.skills / "other-skill"
        neighbour.mkdir()
        (neighbour / "SKILL.md").write_text("Other skill", encoding="utf-8")
        project = StandaloneProject(self.box / "user-project", runtime=self.installed / ".runtime")
        steps = project.checkpoints()
        next(steps)
        next(steps)
        before = self.snapshot(project.meta)
        cli = self.installed / ".runtime/scripts/pyramid.py"
        cli.unlink()
        result = self.manage(bundle, "install")
        self.assertEqual("repaired", result["action"])
        self.assertTrue(cli.is_file())
        extra = self.installed / "notes.txt"
        extra.write_text("Local edits", encoding="utf-8")
        refused = self.manage(bundle, "uninstall", exit_code=2)
        self.assertEqual(["notes.txt"], refused["extra"])
        self.assertEqual("Local edits", extra.read_text())
        self.assertTrue(self.manage(bundle, "uninstall", "--force", "--dry-run")["dry_run"])
        self.assertTrue(extra.is_file())
        self.assertEqual("uninstalled", self.manage(bundle, "uninstall", "--force")["action"])
        self.assertFalse(self.installed.exists())
        self.assertEqual("not-installed", self.manage(bundle, "uninstall")["action"])
        self.assertEqual("Other skill", (neighbour / "SKILL.md").read_text())
        self.assertEqual(before, self.snapshot(project.meta))

    def test_help_and_parser_errors_are_usage_text(self):
        help_text = self.process(SOURCE, "--help")
        self.assertIn("usage:", help_text.stdout)
        invalid = self.process(SOURCE, "rollback", "--json", exit_code=2)
        self.assertIn("usage:", invalid.stderr)
        self.assertEqual("", invalid.stdout)


if __name__ == "__main__":
    unittest.main()
