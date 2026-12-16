"""Negative controls on ephemeral workspaces, plus replay on the saved queries."""
import json
import tempfile
import unittest
from time import perf_counter
from trial import Delivery, HERE, X, Y, GATE, OUTCOME, FILE, inspect_project, execute
from pyramid_core import PyramidError, load_project
from score import validate, refresh_report


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.job = Delivery(tmp.name,'balanced',43)
        self.job.start = perf_counter()
        self.root = self.job.root

    def test_inflight_source_change_rejected(self):
        job = self.job
        job.claim(X)
        source = self.root/FILE[X]
        source.write_text((HERE/FILE[X]).read_text())
        proof = job.fresh(X,False)
        source.write_text("SELECT id, 'send' FROM jobs")
        with self.assertRaisesRegex(PyramidError,'inputs changed'):
            job.submit(X,proof)
        self.assertFalse(inspect_project(self.root)['closure_ready'])

    def test_candidate_or_environment_change(self):
        job = self.job
        job.branches(True,False)
        job.join()
        gate = load_project(self.root)[2]['nodes'][GATE]['last_audit']['proofs'][0]['run']
        old = next(p for p in inspect_project(self.root,harness=OUTCOME)['reusable_proofs']
                   if p['reuse_run']==gate['id'])
        guard = job.review_guard(OUTCOME)
        for path in ['route.sql','receipt.sql','export.py','environment.json']:
            with self.subTest(path=path):
                candidate = self.root/path
                saved = candidate.read_bytes()
                candidate.write_bytes(saved+b'\n')
                self.assertFalse(inspect_project(self.root,harness=OUTCOME)['reusable_proofs'])
                with self.assertRaises(PyramidError):
                    job.accept(OUTCOME,old,guard)
                if path=='route.sql':
                    self.assertTrue(inspect_project(self.root,harness=Y)['reusable_proofs'])
                    self.assertFalse(inspect_project(self.root,harness=X)['reusable_proofs'])
                candidate.write_bytes(saved)
        self.assertIn(old,inspect_project(self.root,harness=OUTCOME)['reusable_proofs'])

    def test_faults_are_detected(self):
        self.job.branches(True,False)
        self.job.join()
        for filename,old,new in [('route.sql',"duplicate = 0","duplicate = 1"),
                                  ('receipt.sql','seq DESC','seq ASC'),
                                  ('export.py',"job, action, payload","job, action, ''")]:
            with self.subTest(filename=filename):
                path = self.root/filename
                original = path.read_text()
                self.assertIn(old,original)
                path.write_text(original.replace(old,new))
                with self.assertRaisesRegex(ValueError,'incorrect row'):
                    execute(self.root,'csv',200,109)
                self.assertFalse(inspect_project(self.root,harness=OUTCOME)['reusable_proofs'])
                path.write_text(original)

    def test_refresh_outcomes(self):
        rows = [json.loads(line) for line in (HERE/'refresh.jsonl').read_text().splitlines()]
        refresh_report(rows)
        rows[0]['selective']['reused'].append(GATE)
        with self.assertRaisesRegex(ValueError, 'incorrect reuse'):
            refresh_report(rows)

    def test_replay(self):
        for name in ('fixed','live'):
            rows = [json.loads(s) for s in (HERE/(name+'.jsonl')).read_text().splitlines()]
            validate(rows,name=='live')
            for r in rows:
                if r['status']!='verified':
                    continue
                for nid in (X,Y):
                    sql = r['models'][nid]['sql'] if r['live'] else (HERE/FILE[nid]).read_text()
                    (self.root/FILE[nid]).write_text(sql)
                (self.root/'export.py').write_text((HERE/'export.py').read_text())
                held = execute(self.root,'csv',3107,r['seed']+10007)
                self.assertEqual(held['sha256'],r['held'])
