import json
import unittest
from unittest.mock import patch

import hidden
import host
import score


class TrialTests(unittest.TestCase):
    def test_truth_and_hidden_branch(self):
        cases = hidden.scenarios()
        self.assertEqual([len(hidden.errors(c, c[3])) for c in cases], [3, 3, 3, 0])
        with patch.object(hidden, 'ask', side_effect=RuntimeError) as call:
            with self.assertRaises(RuntimeError):
                hidden.trial(cases[1], 'review', [])
        prompt = call.call_args.args[0]
        self.assertNotIn('admit and paused and saved', prompt)
        self.assertNotIn('before', call.call_args.args[0].split('Stage context:')[-1])
        self.assertNotIn('restore', call.call_args.args[1]['visible'])

    def test_never_evaluate_untrusted_calls(self):
        case = hidden.scenarios()[0]
        for expr in ('accepted or something()', 'f()', 'accepted.x', 'unknown'):
            with self.assertRaises(ValueError):
                hidden.errors(case, dict(case[3], send=expr))

    def test_statement_does_not_prove_delegation(self):
        item = dict(type='agent_message', text='I started two agents. 119 144 marker')
        events = [json.dumps(dict(type='item.completed', item=item))]
        report = host.metrics('codex', events, 'marker')
        self.assertTrue(report['sums'] and report['marker'])
        self.assertEqual(report['children'], 0)
        item = dict(type='collab_tool_call', tool='spawn_agent', status='completed',
                    receiver_thread_ids=['a', 'b'])
        events += [json.dumps(dict(type='item.completed', item=item))]*2
        self.assertEqual(host.metrics('codex', events, 'marker')['children'], 2)

    def test_cannot_claim_success_with_hidden_errors(self):
        with self.assertRaises(ValueError):
            score.replay(dict(case='delivery', rounds=[], status='verified'))

    def test_host_controls(self):
        records = [json.loads(s) for s in (score.HERE/'host-results.jsonl').read_text().splitlines()]
        self.assertEqual(len(records), 24)
        for cli in ('codex', 'claude'):
            selected = [r for r in records if r['host'] == cli]
            for group in ('solo', 'skill', 'natural'):
                self.assertEqual(sum(r['arm'] == group for r in selected), 3)
            self.assertTrue(all(r['sums'] for r in selected))
            self.assertTrue(all(r['marker'] for r in selected if r['arm'] in ('solo', 'skill')))

    def test_repair_scope_and_replay(self):
        case = hidden.scenarios()[0]
        initial = hidden.errors(case, case[3])
        row = dict(before=initial, visible=list(case[3]), reported=['poll'],
                   extra=[], missed=['restore', 'send'], repair={'patch': {'send': 'connected'}})
        with self.assertRaisesRegex(ValueError, 'out of scope'):
            score.replay(dict(case='delivery', rounds=[row], status='budget'))

    def test_saved_records(self):
        path = score.HERE/'hidden-results.jsonl'
        rows = [json.loads(s) for s in path.read_text().splitlines()]
        self.assertEqual(len(rows), len(score.CASES)*3)
        self.assertEqual({(r['case'], r['arm']) for r in rows},
                         {(name, arm) for name in score.CASES for arm in 'ABC'})
        for record in rows:
            score.replay(record)
