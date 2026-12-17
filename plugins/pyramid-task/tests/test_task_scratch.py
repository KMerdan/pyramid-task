import os
import sys

from test_resources import ResourceCase, PLUGIN, core

sys.path.insert(0, str(PLUGIN/"hosts"))
from task_scratch import Scratch

FLAGS = dict(authorized=True, exclusive=True, handoff=True, helpers_exited=True)


class ScratchTests(ResourceCase):
    def setUp(self):
        super().setUp()
        self.base = self.root.parent/"host"
        self.base.mkdir(mode=0o700)
        self.note = self.root/"user.orig"
        self.note.write_bytes(b"user")
        self.s = Scratch(self.root, self.base, "RESEARCH-101", "host")
        self.addCleanup(self.s.close)
        self.file = self.s.write("user.orig", b"test")

    def test_handoff(self):
        for flag in FLAGS:
            with self.assertRaises(core.PyramidError):
                self.s.retire(**dict(FLAGS, **{flag:False}))
        with self.assertRaises(FileExistsError):
            self.s.write("user.orig", b"other")
        with self.assertRaises(core.PyramidError):
            self.s.write("../user.orig", b"other")
        self.s.retire(**FLAGS)
        self.assertFalse(self.s.path.exists())
        self.assertEqual(self.note.read_bytes(), b"user")
        self.assertEqual(self.inspect()["claims"]["resources"], [])

    def test_changed_or_unknown(self):
        extra = self.s.path/"unknown"
        extra.write_bytes(b"other")
        with self.assertRaises(core.PyramidError):
            self.s.retire(**FLAGS)
        self.assertTrue(self.file.exists())
        self.assertEqual(extra.read_bytes(), b"other")
        extra.unlink()
        self.file.write_bytes(b"user")
        with self.assertRaises(core.PyramidError):
            self.s.retire(**FLAGS)
        self.assertEqual(self.file.read_bytes(), b"user")

    def test_links_and_replacement(self):
        os.link(self.file, self.base/"shared")
        with self.assertRaises(core.PyramidError):
            self.s.retire(**FLAGS)
        self.file.unlink()
        self.file.symlink_to(self.note)
        with self.assertRaises(core.PyramidError):
            self.s.retire(**FLAGS)
        self.file.unlink()
        self.file.write_bytes(b"test")
        with self.assertRaises(core.PyramidError):
            self.s.retire(**FLAGS)
        self.assertEqual(self.note.read_bytes(), b"user")

    def test_other_consumer(self):
        self.act("hold", dict(identity=self.s.identity), actor="reader", rid=self.s.rid)
        with self.assertRaises(core.PyramidError):
            self.s.retire(**FLAGS)
        self.s.expected = self.inspect()["expected"]
        with self.assertRaises(core.PyramidError):
            self.s.retire(**FLAGS)
        self.assertEqual(self.file.read_bytes(), b"test")
        self.assertEqual(self.record()["consumers"], ["reader"])

    def test_interruption(self):
        self.s.close()
        self.assertEqual(self.file.read_bytes(), b"test")
        self.assertEqual(self.record()["claim"], "held")
