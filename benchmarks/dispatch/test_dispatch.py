"""No live host invocation. Run with unittest discover in this directory."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from project import verify
from run import Queue, TASKS
from score import audit


class DispatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = json.loads(Path(__file__).with_name('results').joinpath('one/B.json').read_text())

    def test_barrier(self):
        for arm in 'BD':
            with self.subTest(arm=arm), tempfile.TemporaryDirectory() as tmp:
                q = Queue(Path(tmp),arm)
                q.identities = {0:'a',1:'b'}
                q.pending = {0:0,1:0}
                q.tick()
                self.assertEqual(q.active,{0:'dispatch',1:'volume'})
                q.sql[q.active.pop(1)] = self.record['sql']['volume']
                q.pending[1] = q.stamp()
                q.tick()
                self.assertEqual(q.active.get(1),'arrival' if arm=='D' else None)

    def test_scan(self):
        sql = dict(self.record['sql'])
        sql['traffic'] = 'SELECT action,count(*),sum(n=0),max(span) FROM dispatch JOIN coverage USING(id) GROUP BY action'
        verify(sql,'traffic',19,90)
        sql['traffic'] = 'SELECT id,id,id,id FROM jobs'
        with self.assertRaises(sqlite3.DatabaseError):
            verify(sql,'traffic',19,90)

    def test_hidden_error(self):
        sql = dict(self.record['sql'])
        sql['volume'] = 'SELECT job,1,min(stamp),max(stamp) FROM receipts GROUP BY job'
        with self.assertRaisesRegex(ValueError,'expected'):
            verify(sql,'volume',443,213)

    def test_record(self):
        self.assertEqual(len(TASKS),16)
        self.assertEqual(audit(self.record)['peak'],2)
        with self.assertRaisesRegex(ValueError,'mismatch'):
            audit(dict(self.record,matches_threads=False))
        with self.assertRaisesRegex(ValueError,'invalid dispatch'):
            audit(dict(self.record,events=[[1,'assign',0,'dashboard']]))
