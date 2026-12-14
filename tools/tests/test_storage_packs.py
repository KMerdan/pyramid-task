"""Actual byte round trips and interruption seams on independent generated snapshots."""
from base64 import b64decode
import random
import subprocess
import sys
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import jsonschema

from test_storage_plan import cli, core, fx, PLUGIN, storage
import pyramid_pack_io as codec
import pyramid_packing as writer


class Packs(unittest.TestCase):
    def setUp(self):
        ctx = fx.basic()
        case = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.root = case.root.resolve()
        fx.external_evidence(self.root)
        self.a, self.b = fx.successive(case)
        self.source = self.root / ".pyramid/archives" / self.a
        self.package = codec.package(self.root, self.a)
        self.temp = self.root / storage.LOCAL / "staging"

    def write(self):
        return writer.pack(self.root, self.a)

    def test_verified_members_and_sparse_reads(self):
        extras = self.source / "attachments"
        extras.mkdir()
        (extras / "zero").touch()
        (extras / "日本語.bin").write_bytes(bytes(range(256)))
        big = random.Random(46).randbytes(1100000)
        (extras / "big").write_bytes(big)
        with ZipFile(extras / "compressed.zip", "w") as sample:
            sample.writestr("payload", big[:3000])
        before = fx.digest(self.source)
        self.assertEqual("packed", cli(self.root, "storage", "maintain", "--apply")["status"])
        self.assertEqual("already-packed", self.write()["status"])
        self.assertIsNone(cli(self.root, "storage", "plan")["candidate"])
        self.assertEqual(before, fx.digest(self.source))
        self.assertFalse(any(self.temp.iterdir()))
        for part in ("manifest", "catalog"):
            jsonschema.validate(core.load_json(self.package / (part + ".json")),
                                core.load_json(PLUGIN / "schemas" / f"pack-{part}.schema.json"))
        opened = []
        real_open = ZipFile.open

        def watch(obj, name, *args, **kwargs):
            opened.append(name)
            return real_open(obj, name, *args, **kwargs)

        with patch.object(ZipFile, "open", watch):
            result = cli(self.root, "storage", "read", "--archive", self.a, "--member", "attachments/日本語.bin")
        self.assertEqual(["attachments/日本語.bin"], opened)
        self.assertEqual(bytes(range(256)), b64decode(result["base64"]))
        output = self.root.parent / "member.bin"
        codec.read_or_verify(self.root, self.a, "attachments/big", output)
        self.assertEqual(big, output.read_bytes())
        with self.assertRaises(core.PyramidError):
            codec.read_or_verify(self.root, self.a, "attachments/big", output)
        self.assertEqual("verified", cli(self.root, "storage", "verify", "--archive", self.a)["status"])

    def test_tampered_package_never_publishes_output(self):
        self.write()
        path = self.package / "members.zip"
        path.write_bytes(path.read_bytes()[:-1])
        output = self.root.parent / "must-not-exist"
        with self.assertRaises(core.PyramidError):
            codec.read_or_verify(self.root, self.a, "manifest.json", output)
        self.assertFalse(output.exists())
        self.assertTrue(core.validate_project(self.source)["valid"])

    def test_unsafe_member_metadata_and_links(self):
        first = dict(path="file", size=1, directory=False, sha256="0"*64, mode=0o600)
        for rel in ("../file", "/etc", "a\\b", "C:x", "FILE", "a/./b", "unknown/file"):
            with self.assertRaises(core.PyramidError):
                codec.validate_entries([first, {**first, "path": rel}])
        for change in ({"size": codec.MAX_BYTES + 1}, {"mode": 0o7777}, {"directory": True}):
            with self.assertRaises(core.PyramidError):
                codec.validate_entries([{**first, **change}])
        with self.assertRaises(core.PyramidError):
            codec.validate_entries([{**first, "path": key} for key in ("é", "e\u0301")])
        (self.source / "alias").symlink_to(self.root / "evidence")
        with self.assertRaises(core.PyramidError):
            self.write()
        self.assertFalse(self.package.exists())

    def test_mutation_low_space_and_foreground_yield(self):
        with patch.object(writer, "encode", side_effect=OSError("out of space")), self.assertRaises(OSError):
            self.write()
        self.assertFalse(any(self.temp.iterdir()))
        with storage.pin(self.root), self.assertRaises(core.PyramidError):
            self.write()

        def change(phase):
            if phase == "verified":
                (self.source / "changed-source").write_bytes(b"concurrent change")

        with patch.object(writer, "boundary", change), self.assertRaises(core.PyramidError):
            self.write()
        self.assertFalse(self.package.exists())
        self.assertTrue(core.validate_project(self.source)["valid"])

    def test_process_exit_and_exact_job_recovery(self):
        before = fx.digest(self.source)
        for step in ("zip", "catalog", "verified", "published"):
            script = ("import os,sys; import pyramid_packing as p; "
                      "p.boundary=lambda step: os._exit(88) if step==sys.argv[3] else None; "
                      "p.pack(sys.argv[1],sys.argv[2])")
            result = subprocess.run([sys.executable, "-B", "-c", script, self.root, self.a, step],
                                    cwd=PLUGIN / "scripts")
            self.assertEqual(88, result.returncode)
            self.assertEqual(before, fx.digest(self.source))
            self.assertEqual(step == "published", self.package.exists())
        unrelated = self.temp / "other-job"
        unrelated.mkdir()
        self.assertEqual("already-packed", self.write()["status"])
        self.assertEqual([unrelated], list(self.temp.iterdir()))
        self.assertEqual(before, fx.digest(self.source))
