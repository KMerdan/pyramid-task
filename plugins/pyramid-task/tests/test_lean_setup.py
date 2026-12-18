"""No network access or changes to a developer's elan installation."""
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "scripts"))
import pyramid
import pyramid_cli_models as models
import pyramid_lean_setup as setup
from pyramid_errors import PyramidError


class SetupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.policy = self.root / "policy.json"

    def select(self, *flags):
        args = ["models", "select", "--project", str(self.root), "--host", "codex", "--output", str(self.policy)]
        for role in models.ROLES:
            args += ["--" + role, "m"]
        with patch.object(models, "available_models", return_value=[dict(label="M", value="m")]):
            return pyramid.run(pyramid.build_parser().parse_args(args + list(flags)))[0]

    @patch.object(setup, "install")
    @patch.object(setup, "executable", side_effect=PyramidError("missing"))
    def test_no_implicit_install_or_silent_downgrade(self, probe, install):
        with patch.object(sys, "stdin", io.StringIO("")):
            with self.assertRaisesRegex(PyramidError, "missing"):
                self.select("--lean", "on")
            with self.assertRaisesRegex(PyramidError, "requires"):
                self.select("--lean", "off", "--install-lean")
            self.assertFalse(self.policy.exists())
            self.assertNotIn("lean", self.select("--lean", "off"))
        probe.assert_called_once()
        install.assert_not_called()

    @patch.object(setup, "install")
    def test_explicit_install_verifies_before_policy(self, install):
        with patch.object(setup, "executable", side_effect=[PyramidError("missing"), "lean"]) as probe:
            self.assertTrue(self.select("--lean", "on", "--install-lean")["lean"])
            self.assertEqual(2, probe.call_count)
            self.assertTrue(json.loads(self.policy.read_text())["lean"])
        install.assert_called_once()

    @patch.object(setup, "install")
    def test_manual_retry_and_cancel(self, install):
        with patch.object(sys, "stderr", io.StringIO()), patch.object(sys, "stdin", Mock()) as tty:
            tty.readline.side_effect = ["r\n", "", "q\n"]
            with patch.object(setup, "executable", side_effect=[PyramidError("missing"), "lean"]):
                self.assertTrue(setup.choose())
            with patch.object(setup, "executable", side_effect=PyramidError("missing")):
                for _ in range(2):
                    with self.assertRaisesRegex(PyramidError, "cancelled"):
                        self.select("--lean", "on")
        self.assertFalse(self.policy.exists())
        install.assert_not_called()

    @patch.object(setup, "install", side_effect=PyramidError("offline"))
    @patch.object(setup, "executable", side_effect=PyramidError("missing"))
    def test_failed_install_can_skip(self, probe, install):
        with patch.object(sys, "stderr", io.StringIO()) as stderr, patch.object(sys, "stdin", Mock()) as tty:
            tty.readline.side_effect = ["i\n", "s\n"]
            self.assertNotIn("lean", self.select("--lean", "on"))
            self.assertIn("offline", stderr.getvalue())
        install.assert_called_once()

    def test_probe_rejects_lean3_and_broken_lean4(self):
        with patch.object(setup, "_candidates", return_value=["bad"]), patch.object(setup, "_run") as run:
            run.return_value = "Lean (version 3.51.1)"
            with self.assertRaisesRegex(PyramidError, "Expected Lean 4"):
                setup.executable()
            run.side_effect = ["Lean (version 4.8.0)", ""]
            with self.assertRaisesRegex(PyramidError, "proof probe"):
                setup.executable()

    def test_elan_proxy_never_runs_and_installed_toolchain_is_found(self):
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        lean = bin_dir / ("lean" + setup.SUFFIX)
        elan = bin_dir / ("elan" + setup.SUFFIX)
        elan.touch()
        os.link(elan, lean)
        real = self.root / "toolchains/leanprover--lean4---v4.8.0/bin" / lean.name
        real.parent.mkdir(parents=True)
        real.touch()
        with patch.object(setup, "_which", side_effect=[lean, elan]), patch.object(
                setup, "homes", return_value=(self.root, self.root / "other")):
            self.assertEqual([real], list(setup._candidates()))

    def test_existing_elan_only_installs_versioned_toolchain(self):
        with patch.object(setup, "_manager", return_value=(Path("elan"), self.root)), patch.object(
                setup, "_bootstrap") as bootstrap, patch.object(setup, "_run") as run:
            setup.install()
        bootstrap.assert_not_called()
        self.assertEqual(["elan", "toolchain", "install", setup.TOOLCHAIN], run.call_args.args[0])
        self.assertEqual(str(self.root), run.call_args.args[3]["ELAN_HOME"])

    def test_bad_download_never_executed(self):
        with patch.object(setup.urllib.request, "urlopen", return_value=io.BytesIO(b"bad")), patch.object(
                setup, "_asset", return_value=next(iter(setup.ASSETS))), patch.object(setup, "_run") as run:
            with self.assertRaisesRegex(PyramidError, "checksum"):
                setup._bootstrap(self.root, {})
        run.assert_not_called()

    def test_supported_assets(self):
        for system, machine in (("Darwin", "arm64"), ("Darwin", "x86_64"), ("Linux", "aarch64"),
                                ("Linux", "x86_64"), ("Windows", "AMD64")):
            with patch.object(setup.platform, "system", return_value=system), patch.object(
                    setup.platform, "machine", return_value=machine):
                self.assertEqual(64, len(setup.ASSETS[setup._asset()]))
